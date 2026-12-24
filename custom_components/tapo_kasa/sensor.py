"""Sensor platform of the Tapo / Kasa integration.

A sensor shows one reading of a device: its battery level, how it reaches the
network and how well, its address and its clock, the state and the space of
its memory card, and when it last rebooted on schedule or last detected
something. A hub adds the share of its memory in use, what set its siren off
and how far its clock is from the one of Home Assistant. The devices a hub
pairs over its sub-GHz radio add what they measure: a temperature and a
humidity with where each stands against the comfort range set in the Tapo
app, when water was last detected and the state of the leak, the state of a
radiator valve with the end of its boost and hold modes and its next
schedule, and how long a battery light switch was on. Nothing is written:
every value comes from the reads the coordinator of the device already makes,
most readings of a paired device from the entry its hub lists it with.

Devices spell the same notion differently from one family or firmware to the
next: numbers arrive as JSON integers, decimals or texts, sizes as texts with
a binary unit, instants as Unix seconds, and the name of the wireless network
in Base64. The named functions of this module turn each of these into the
native value of its sensor, and give None for anything they cannot read, so
that the sensor shows an unknown state rather than a wrong one. A value that
means "nothing yet", such as 0 dBm on a device that is not associated or an
instant of 0, reads the same way: the device answered, there is no value. So
does the end of a mode or a schedule that is already past: a valve keeps the
instant its boost ended at, and nothing is running. Since the readings do not
change when that instant passes, its sensor plans to turn unknown at it. A
paired device reports its instants in UTC, whatever the time zone of its hub.
A value from a closed list, such as the state of a leak, that the list does
not hold reads as unknown too, and is logged once at debug level, since a
later firmware may send one no earlier firmware knew. A radiator valve lists
several states at once: one unknown here is logged the same way and left
out, and a valve that lists only states unknown here reads as idle.

A paired device reports its temperatures in the unit it is set to, which its
entry tells: the sensors follow that unit, and are unavailable while it is
unknown, since a temperature means nothing without it.

Some sensors read the same notion from reads that no device answers
together, the connection of a camera, the identity of a camera paired with a
hub, the identity of a device of the SMART vocabulary and the entry of a
sub-GHz device, and therefore share their key.

The memory card is described in a list that the paths of the snapshot cannot
step into, so its sensors read the card the coordinator finds in the snapshot
and check the field they show with a capability test: a hub reports the
state of its card but not its size.

The clock of a camera or a chime is read at every refresh and shown as the
instant it gives. The clock of a SMART hub is only read once an hour, so it
is shown as its offset from the clock of Home Assistant instead, measured
when a new reading arrives, against the time of Home Assistant at that
moment, and kept until the next reading, so that the time that passes
between two readings never counts as a drift.
"""

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from functools import partial
from ipaddress import ip_address
import logging
from math import inf
import re
from typing import Any, Final, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    MAX_LENGTH_STATE_STATE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfInformation,
    UnitOfRatio,
    UnitOfTime,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .client import (
    LEAK_SENSOR_KINDS,
    THERMOSTAT_KINDS,
    JsonObject,
    TapoKasaCardStatus,
    TapoKasaLeakStatus,
    TapoKasaSnapshot,
    TapoKasaTrvState,
    as_object,
    as_text,
    catalog,
    decode_text,
    log_unknown,
)
from .coordinator import MEMORY_CARDS, TapoKasaConfigEntry, memory_card
from .entity import (
    TapoKasaEntity,
    TapoKasaEntityDescription,
    async_track_entities,
    has_temperature_unit,
    integer,
    is_child,
    measurement,
    temperature_unit,
    unix_seconds,
    valve_states,
)

_LOGGER = logging.getLogger(__name__)

# Read-only entities fed by the coordinator: nothing is sent per entity.
PARALLEL_UPDATES = 0


class TapoKasaLinkType(StrEnum):
    """Way a device reaches the network, spelled as on the wire."""

    WIFI = "wifi"
    ETHERNET = "ethernet"


class TapoKasaSdCardState(StrEnum):
    """State of the memory card of a device."""

    NORMAL = "normal"
    NO_CARD = "no_card"


class TapoKasaTemperatureComfort(StrEnum):
    """Where a temperature stands against the comfort range set for it."""

    TOO_COLD = "too_cold"
    COMFORTABLE = "comfortable"
    TOO_HOT = "too_hot"


class TapoKasaHumidityComfort(StrEnum):
    """Where a humidity stands against the comfort range set for it."""

    TOO_DRY = "too_dry"
    COMFORTABLE = "comfortable"
    TOO_HUMID = "too_humid"


class TapoKasaValveState(StrEnum):
    """What a radiator valve is doing, in the words the sensor shows."""

    ERROR = "error"
    CALIBRATING = "calibrating"
    SUMMER_MODE = "summer_mode"
    HOLD = "hold"
    HEATING = "heating"
    IDLE = "idle"


# Minutes in a day, the most a switch can be on in one.
_DAY_MINUTES: Final = 1440

# Widest humidity offset in percent a sensor can be set to, and more.
_HUMIDITY_OFFSET: Final = 100

# Size as the devices write it, a decimal number followed by its unit: cameras
# join them (21.7GB) while hubs put a space between them (812.40 GB). The
# digits are bounded so that the number of bytes stays a finite float.
_SIZE: Final = re.compile(r"([0-9]{1,18}(?:\.[0-9]{1,18})?) ?([KMGT]?B)")

# Unit of a size -> bytes it stands for. Devices use binary multiples under
# the decimal names: 59.4GB is 59.4 times 1024 to the power of 3 bytes, each
# step of the unit being a shift by 10 bits.
_SIZE_FACTORS: Final = {
    unit: 1 << 10 * power for power, unit in enumerate(("B", "KB", "MB", "GB", "TB"))
}

# State a radiator valve lists -> what the sensor shows, by precedence: an
# error hides what the valve would do, a calibration or the summer mode stops
# it, a hold keeps its set point whether it heats or not. The battery state
# has an entity of its own.
_VALVE_STATES: Final = {
    TapoKasaTrvState.ERROR: TapoKasaValveState.ERROR,
    TapoKasaTrvState.CALIBRATING: TapoKasaValveState.CALIBRATING,
    TapoKasaTrvState.SUMMER_MODE: TapoKasaValveState.SUMMER_MODE,
    TapoKasaTrvState.HOLD: TapoKasaValveState.HOLD,
    TapoKasaTrvState.HEATING: TapoKasaValveState.HEATING,
}


def _known[StateT: StrEnum](states: type[StateT], value: Any) -> StateT | None:
    """Return the state a device reports, None for a value the states do not hold.

    A value no state stands for is logged once, in a form that tells its type.
    """
    if value in states:
        return states(value)
    log_unknown(_LOGGER, "Unknown %s reported: %s", states.__name__, repr(value))
    return None


def _integer_in(minimum: float, maximum: float, value: Any) -> int | None:
    """Return a whole number within bounds, None outside them."""
    return (
        number
        if (number := integer(value)) is not None and minimum <= number <= maximum
        else None
    )


def _measure_in(minimum: float, maximum: float, value: Any) -> float | None:
    """Return a measurement within bounds, None outside them."""
    return (
        number
        if (number := measurement(value)) is not None and minimum <= number <= maximum
        else None
    )


def _percentage(value: Any) -> int | None:
    """Return a battery level, None outside 0 to 100 %."""
    return _integer_in(0, 100, value)


def _dbm(value: Any) -> int | None:
    """Return a signal strength in dBm.

    A device that is not associated with a network reports 0 dBm, which no
    radio receives, so only negative values are kept.
    """
    return _integer_in(-inf, -1, value)


def _level(value: Any) -> int | None:
    """Return a signal level in bars, None for the -1 of a device not associated."""
    return _integer_in(0, inf, value)


def _instant(value: Any) -> datetime | None:
    """Return the instant of a time in Unix seconds, None when the device tells none."""
    return (
        None
        if (seconds := unix_seconds(value)) is None
        else dt_util.utc_from_timestamp(seconds)
    )


def _coming(value: Any) -> datetime | None:
    """Return an instant of Unix seconds still to come, None once it has passed.

    A valve keeps the instant a mode or a schedule ended at, or would have:
    once past, nothing is running.
    """
    return (
        instant
        if (instant := _instant(value)) is not None and instant > dt_util.utcnow()
        else None
    )


def _text(value: Any) -> str | None:
    """Return a text a device reports, None when empty or too long for a state."""
    return (
        value
        if isinstance(value, str) and 0 < len(value) <= MAX_LENGTH_STATE_STATE
        else None
    )


def _network_name(value: Any) -> str | None:
    """Return the name of a wireless network, None when the device has none."""
    return decode_text(text) if (text := as_text(value)) else None


def _address(value: Any) -> str | None:
    """Return a network address in its usual form, None when it is no address.

    A device without an address reports the unspecified one.
    """
    if isinstance(value, str):
        with suppress(ValueError):
            if not (address := ip_address(value)).is_unspecified:
                return str(address)
    return None


def _comfort[ComfortT: StrEnum](states: type[ComfortT], value: Any) -> ComfortT | None:
    """Return where a reading stands against its comfort range, from its deviation.

    A sensor reports how far the reading is beyond the bound of the range it
    crossed, negative below the range and positive above it, and 0 inside
    it. The states are listed from below the range to above it.
    """
    if (deviation := measurement(value)) is None:
        return None
    below, inside, above = states
    return below if deviation < 0 else above if deviation > 0 else inside


def _valve_state(states: Any) -> TapoKasaValveState | None:
    """Return what a radiator valve is doing, from the states it lists.

    The state of highest precedence wins, and a valve that lists none it is
    known to do is idle, whatever states unknown here it lists.
    """
    return (
        None
        if (known := valve_states(states)) is None
        else next(
            (shown for listed, shown in _VALVE_STATES.items() if listed in known),
            TapoKasaValveState.IDLE,
        )
    )


def _memory_usage(load: Any) -> float | None:
    """Return the share of the memory of a hub in use, in percent."""
    used, total = (
        integer(as_object(load).get(field)) for field in ("used_memory", "total_memory")
    )
    if used is None or total is None or not 0 <= used <= total > 0:
        return None
    return 100 * used / total


def _card_status(card: JsonObject) -> TapoKasaSdCardState | None:
    """Return the state of a memory card, None for a state the sensor does not show.

    A card being formatted, full or recording is in no state of the sensor,
    and its health is followed by a repair issue instead.
    """
    match card.get("status"):
        case TapoKasaCardStatus.NORMAL:
            return TapoKasaSdCardState.NORMAL
        case TapoKasaCardStatus.NO_CARD:
            return TapoKasaSdCardState.NO_CARD
    return None


def _bytes(value: Any) -> int | None:
    """Return the bytes of a size written with its unit, None when unreadable."""
    if isinstance(value, str) and (size := _SIZE.fullmatch(value)):
        return round(float(size[1]) * _SIZE_FACTORS[size[2]])
    return None


def _card_size(card: JsonObject, field: str) -> int | None:
    """Return a size of a memory card, exact when the device reports it so.

    Current firmware adds the exact number of bytes next to the rounded
    size, under the same name followed by _accurate.
    """
    return _bytes(card.get(f"{field}_accurate", card.get(field)))


def _card_space(field: str, card: JsonObject) -> int | None:
    """Return a size of a memory card, None without a card.

    A device without a card reports a total size of 0 bytes.
    """
    return _card_size(card, field) if _card_size(card, "total_space") else None


def _card_usage(card: JsonObject) -> float | None:
    """Return the share of a memory card in use, in percent.

    The percentage the device reports next to the sizes is not the space in
    use, so the share is computed from the total and free sizes.
    """
    total, free = (_card_space(field, card) for field in ("total_space", "free_space"))
    return None if total is None or free is None else 100 * (total - free) / total


def _card_instant(field: str, card: JsonObject) -> datetime | None:
    """Return an instant a memory card reports."""
    return _instant(card.get(field))


def _on_card[ValueT](
    read: Callable[[JsonObject], ValueT], snapshot: TapoKasaSnapshot
) -> ValueT:
    """Return what a function reads on the memory card a snapshot describes."""
    return read(memory_card(snapshot))


def _reports_card(field: str, snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device describes its memory card with a field."""
    return field in memory_card(snapshot)


@dataclass(frozen=True, kw_only=True)
class TapoKasaSensorEntityDescription(
    TapoKasaEntityDescription, SensorEntityDescription
):
    """Describe a sensor and how its native value is read from the wire.

    snapshot_fn, when given, reads the native value from the whole snapshot
    in place of value_fn, for a value that the path cannot reach, such as
    the description of a memory card inside a list.
    """

    snapshot_fn: Callable[[TapoKasaSnapshot], Any] | None = None


# Battery level in percent, from the identity of a battery powered camera.
_BATTERY: Final = TapoKasaSensorEntityDescription(
    key="battery",
    device_class=SensorDeviceClass.BATTERY,
    native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
    state_class=SensorStateClass.MEASUREMENT,
    entity_category=EntityCategory.DIAGNOSTIC,
    query=catalog.DEVICE_INFO,
    path=("device_info", "basic_info", catalog.BATTERY_PERCENT),
    value_fn=_percentage,
)

# Strength of the signal in dBm, from the connection of a camera, a doorbell
# or a hub. The other readings of the same notion differ only in their read.
_SIGNAL_STRENGTH: Final = TapoKasaSensorEntityDescription(
    key="signal_strength",
    device_class=SensorDeviceClass.SIGNAL_STRENGTH,
    native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    state_class=SensorStateClass.MEASUREMENT,
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
    query=catalog.CONNECTION,
    path=("rssiValue",),
    value_fn=_dbm,
)

# Level of the signal in bars, which a camera reports as a text under the
# name a chime gives to its strength in dBm.
_SIGNAL_LEVEL: Final = TapoKasaSensorEntityDescription(
    key="signal_level",
    translation_key="signal_level",
    state_class=SensorStateClass.MEASUREMENT,
    entity_category=EntityCategory.DIAGNOSTIC,
    query=catalog.CONNECTION,
    path=("rssi",),
    value_fn=_level,
)

# Name of the network of the user, kept out of sight unless asked for.
_SSID: Final = TapoKasaSensorEntityDescription(
    key="ssid",
    translation_key="ssid",
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
    query=catalog.CONNECTION,
    path=("ssid",),
    value_fn=_network_name,
)

# Address of the device on the network of the user, kept out of sight
# unless asked for.
_IP_ADDRESS: Final = TapoKasaSensorEntityDescription(
    key="ip_address",
    translation_key="ip_address",
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
    query=catalog.IP_ADDRESS,
    path=("network", "wan", "ipaddr"),
    value_fn=_address,
)

# Clock of a camera, a doorbell, a camera hub or a chime, as the device keeps
# it.
_DEVICE_TIME: Final = TapoKasaSensorEntityDescription(
    key="device_time",
    translation_key="device_time",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
    query=catalog.CLOCK,
    path=catalog.CLOCK_SECONDS,
    value_fn=_instant,
)

# Temperature a paired sensor or valve measures, in the unit it is set to.
_TEMPERATURE: Final = TapoKasaSensorEntityDescription(
    key="temperature",
    device_class=SensorDeviceClass.TEMPERATURE,
    state_class=SensorStateClass.MEASUREMENT,
    suggested_display_precision=1,
    query=catalog.CHILD_ENTRY,
    path=(catalog.CURRENT_TEMPERATURE,),
    component="temperature",
    value_fn=measurement,
    available_fn=has_temperature_unit,
    unit_fn=temperature_unit,
)

# Minutes a battery light switch was on today, which starts again from 0 at
# midnight.
_USAGE_TODAY: Final = TapoKasaSensorEntityDescription(
    key="usage_today",
    translation_key="usage_today",
    device_class=SensorDeviceClass.DURATION,
    native_unit_of_measurement=UnitOfTime.MINUTES,
    state_class=SensorStateClass.TOTAL_INCREASING,
    entity_registry_enabled_default=False,
    query=catalog.SMART_USAGE,
    path=("time_usage", "today"),
    value_fn=partial(_integer_in, 0, _DAY_MINUTES),
)

# Instant a radiator valve ends its boost mode at, as the device names a
# remaining time: an absolute instant all the same.
_BOOST_END: Final = TapoKasaSensorEntityDescription(
    key="boost_end",
    translation_key="boost_end",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_registry_enabled_default=False,
    query=catalog.SMART_CHILD_INFO,
    path=("boost_remain_time",),
    value_fn=_coming,
)

# Sensors of a device, each created when the device reports its value.
SENSORS: Final = (
    _BATTERY,
    replace(_BATTERY, query=catalog.CHILD_ENTRY, path=(catalog.BATTERY_PERCENTAGE,)),
    # The connection is not read from a camera paired with a hub, which
    # reports its signal with its identity, nor from a device of the SMART
    # vocabulary, whose identity is read from no other device, nor from a
    # sub-GHz device, listed by its hub: no device answers two of these
    # reads, hence the shared keys.
    _SIGNAL_STRENGTH,
    replace(
        _SIGNAL_STRENGTH,
        query=catalog.DEVICE_INFO,
        path=("device_info", "basic_info", "rssi"),
        exists_fn=is_child,
    ),
    replace(_SIGNAL_STRENGTH, query=catalog.SMART_INFO, path=("rssi",)),
    replace(_SIGNAL_STRENGTH, query=catalog.CHILD_ENTRY, path=("rssi",)),
    _SIGNAL_LEVEL,
    replace(_SIGNAL_LEVEL, query=catalog.SMART_INFO, path=("signal_level",)),
    replace(_SIGNAL_LEVEL, query=catalog.CHILD_ENTRY, path=("signal_level",)),
    # Noise the sub-GHz radio of a paired device hears, which explains a
    # device that drops out although its signal is strong.
    TapoKasaSensorEntityDescription(
        key="jamming_signal_strength",
        translation_key="jamming_signal_strength",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=("jamming_rssi",),
        value_fn=_dbm,
    ),
    TapoKasaSensorEntityDescription(
        key="report_interval",
        translation_key="report_interval",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=("report_interval",),
        value_fn=partial(_integer_in, 1, inf),
    ),
    TapoKasaSensorEntityDescription(
        key="link_type",
        translation_key="link_type",
        device_class=SensorDeviceClass.ENUM,
        options=list(TapoKasaLinkType),
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.CONNECTION,
        path=("link_type",),
        value_fn=partial(_known, TapoKasaLinkType),
    ),
    _SSID,
    replace(_SSID, query=catalog.SMART_INFO),
    _IP_ADDRESS,
    replace(_IP_ADDRESS, query=catalog.SMART_INFO, path=("ip",)),
    # A chime reads its clock at every refresh, as cameras do. A hub of the
    # SMART vocabulary, whose clock is read once an hour, shows its offset
    # instead.
    _DEVICE_TIME,
    replace(_DEVICE_TIME, query=catalog.CHIME_TIME, path=catalog.TIME_SECONDS),
    TapoKasaSensorEntityDescription(
        key="alarm_source",
        translation_key="alarm_source",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.SMART_INFO,
        path=("in_alarm_source",),
        value_fn=_text,
    ),
    TapoKasaSensorEntityDescription(
        key="memory_usage",
        translation_key="memory_usage",
        native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.SMART_DEVICE_LOAD,
        value_fn=_memory_usage,
    ),
    TapoKasaSensorEntityDescription(
        key="sd_card_status",
        translation_key="sd_card_status",
        device_class=SensorDeviceClass.ENUM,
        options=list(TapoKasaSdCardState),
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.STORAGE,
        path=MEMORY_CARDS,
        exists_fn=partial(_reports_card, "status"),
        snapshot_fn=partial(_on_card, _card_status),
    ),
    TapoKasaSensorEntityDescription(
        key="sd_card_total_space",
        translation_key="sd_card_total_space",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.STORAGE,
        path=MEMORY_CARDS,
        exists_fn=partial(_reports_card, "total_space"),
        snapshot_fn=partial(_on_card, partial(_card_space, "total_space")),
    ),
    TapoKasaSensorEntityDescription(
        key="sd_card_free_space",
        translation_key="sd_card_free_space",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.STORAGE,
        path=MEMORY_CARDS,
        exists_fn=partial(_reports_card, "free_space"),
        snapshot_fn=partial(_on_card, partial(_card_space, "free_space")),
    ),
    TapoKasaSensorEntityDescription(
        key="sd_card_usage",
        translation_key="sd_card_usage",
        native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.STORAGE,
        path=MEMORY_CARDS,
        exists_fn=partial(_reports_card, "total_space"),
        snapshot_fn=partial(_on_card, _card_usage),
    ),
    TapoKasaSensorEntityDescription(
        key="oldest_recording",
        translation_key="oldest_recording",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.STORAGE,
        path=MEMORY_CARDS,
        exists_fn=partial(_reports_card, "record_start_time"),
        snapshot_fn=partial(_on_card, partial(_card_instant, "record_start_time")),
    ),
    # Only a reboot the schedule of the device starts moves this instant.
    TapoKasaSensorEntityDescription(
        key="last_automatic_reboot",
        translation_key="last_automatic_reboot",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.REBOOT_SCHEDULE,
        path=("timing_reboot", "reboot", "last_reboot_time"),
        value_fn=_instant,
    ),
    # The device keeps the instant of its last detection up to date while
    # something moves; the sensor follows it at each refresh.
    TapoKasaSensorEntityDescription(
        key="last_alert",
        translation_key="last_alert",
        device_class=SensorDeviceClass.TIMESTAMP,
        query=catalog.LAST_ALARM,
        path=("system", "last_alarm_info", "last_alarm_time"),
        value_fn=_instant,
    ),
    _TEMPERATURE,
    # A valve without humidity sensor may still list a humidity of 0, so
    # only the component tells that the humidity is measured.
    TapoKasaSensorEntityDescription(
        key="humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        query=catalog.CHILD_ENTRY,
        path=(catalog.CURRENT_HUMIDITY,),
        component=catalog.HUMIDITY_COMPONENT,
        value_fn=partial(_measure_in, 0, 100),
    ),
    # Which side of the comfort range a reading is on comes from the sign of
    # its deviation, which no capture confirms yet: disabled by default.
    TapoKasaSensorEntityDescription(
        key="temperature_comfort",
        translation_key="temperature_comfort",
        device_class=SensorDeviceClass.ENUM,
        options=list(TapoKasaTemperatureComfort),
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=(catalog.TEMPERATURE_DEVIATION,),
        component=catalog.TEMPERATURE_COMFORT_COMPONENT,
        value_fn=partial(_comfort, TapoKasaTemperatureComfort),
    ),
    TapoKasaSensorEntityDescription(
        key="humidity_comfort",
        translation_key="humidity_comfort",
        device_class=SensorDeviceClass.ENUM,
        options=list(TapoKasaHumidityComfort),
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=(catalog.HUMIDITY_DEVIATION,),
        component=catalog.HUMIDITY_COMFORT_COMPONENT,
        value_fn=partial(_comfort, TapoKasaHumidityComfort),
    ),
    replace(
        _TEMPERATURE,
        key="temperature_comfort_deviation",
        translation_key="temperature_comfort_deviation",
        device_class=SensorDeviceClass.TEMPERATURE_DELTA,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        path=(catalog.TEMPERATURE_DEVIATION,),
        component=catalog.TEMPERATURE_COMFORT_COMPONENT,
    ),
    TapoKasaSensorEntityDescription(
        key="leak_status",
        translation_key="leak_status",
        device_class=SensorDeviceClass.ENUM,
        options=list(TapoKasaLeakStatus),
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=(catalog.LEAK_STATUS,),
        kinds=LEAK_SENSOR_KINDS,
        value_fn=partial(_known, TapoKasaLeakStatus),
    ),
    TapoKasaSensorEntityDescription(
        key="last_leak",
        translation_key="last_leak",
        device_class=SensorDeviceClass.TIMESTAMP,
        query=catalog.CHILD_ENTRY,
        path=("trigger_timestamp",),
        kinds=LEAK_SENSOR_KINDS,
        value_fn=_instant,
    ),
    TapoKasaSensorEntityDescription(
        key="valve_state",
        translation_key="valve_state",
        device_class=SensorDeviceClass.ENUM,
        options=list(TapoKasaValveState),
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=(catalog.VALVE_STATES,),
        kinds=THERMOSTAT_KINDS,
        value_fn=_valve_state,
    ),
    # Nothing is known to write the humidity offset, so it is only shown.
    TapoKasaSensorEntityDescription(
        key="humidity_offset",
        translation_key="humidity_offset",
        native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.SMART_CHILD_INFO,
        path=("humidity_offset",),
        value_fn=partial(_integer_in, -_HUMIDITY_OFFSET, _HUMIDITY_OFFSET),
    ),
    _USAGE_TODAY,
    # The past days are a sliding window, which goes down as well as up.
    replace(
        _USAGE_TODAY,
        key="usage_past_7_days",
        translation_key="usage_past_7_days",
        state_class=None,
        path=("time_usage", "past7"),
        value_fn=partial(_integer_in, 0, 7 * _DAY_MINUTES),
    ),
    replace(
        _USAGE_TODAY,
        key="usage_past_30_days",
        translation_key="usage_past_30_days",
        state_class=None,
        path=("time_usage", "past30"),
        value_fn=partial(_integer_in, 0, 30 * _DAY_MINUTES),
    ),
)

# Ends of the modes of a radiator valve and its next schedule, each unknown
# once it has passed.
ENDS: Final = (
    _BOOST_END,
    replace(
        _BOOST_END,
        key="hold_end",
        translation_key="hold_end",
        path=("hold_on_remain_time",),
    ),
    # When the schedule of a valve next changes its set point, as far as a
    # value of 0 on every capture tells: disabled by default.
    replace(
        _BOOST_END,
        key="next_schedule",
        translation_key="next_schedule",
        path=("next_schedule_time",),
    ),
)

# Offset of the clock of a hub from the clock of Home Assistant, positive
# when the hub is ahead. A wrong clock breaks the schedules of the hub and
# the age of the events of its devices.
CLOCK_OFFSETS: Final = (
    TapoKasaSensorEntityDescription(
        key="clock_offset",
        translation_key="clock_offset",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.SMART_TIME,
        path=catalog.TIME_SECONDS,
        value_fn=_instant,
    ),
)


class TapoKasaSensor(TapoKasaEntity, SensorEntity):
    """Sensor showing one reading of a device."""

    entity_description: TapoKasaSensorEntityDescription

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read the native value of the sensor, and its unit if the device tells it."""
        description = self.entity_description
        if (unit := description.unit(snapshot)) is not None:
            self._attr_native_unit_of_measurement = unit
        self._attr_native_value = (
            self._value(snapshot)
            if description.snapshot_fn is None
            else description.snapshot_fn(snapshot)
        )


class TapoKasaEndSensor(TapoKasaSensor):
    """Sensor of an instant still to come, which turns unknown once it has passed.

    The device keeps reporting an end that is over, so the readings do not
    change when it passes: the sensor plans its own update at that instant.
    """

    # Cancellation of the update planned at the instant shown, if any.
    _expiry: CALLBACK_TYPE | None = None

    @override
    async def async_added_to_hass(self) -> None:
        """Plan the end of the instant shown, and cancel it on removal."""
        await super().async_added_to_hass()
        self._async_plan_expiry()
        self.async_on_remove(self._async_cancel_expiry)

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Publish the latest reading, and plan the end of the instant it shows."""
        super()._handle_coordinator_update()
        self._async_plan_expiry()

    @callback
    def _async_plan_expiry(self) -> None:
        """Plan the sensor to turn unknown at the instant it shows, if any."""
        self._async_cancel_expiry()
        if isinstance(instant := self._attr_native_value, datetime):
            self._expiry = async_track_point_in_utc_time(
                self.hass, self._async_expire, instant
            )

    @callback
    def _async_expire(self, _now: datetime) -> None:
        """Turn the sensor unknown, its instant having passed."""
        self._expiry = None
        self._attr_native_value = None
        self.async_write_ha_state()

    @callback
    def _async_cancel_expiry(self) -> None:
        """Cancel the planned end of the instant shown, if any."""
        if self._expiry is not None:
            self._expiry()
            self._expiry = None


class TapoKasaClockOffsetSensor(TapoKasaSensor):
    """Sensor of how far the clock of a device is from the clock of Home Assistant.

    The offset is measured when a new reading of the clock arrives, which is
    a new result of its read in the snapshot: a read that is not due keeps
    its result, and the time that passes until the next one does not count.
    """

    # Result of the clock read the offset was measured on.
    _measured: object = None

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Measure the offset on a new reading of the clock, keep it otherwise."""
        if (reading := snapshot.values.get(self.entity_description.query.key)) is (
            self._measured
        ):
            return
        self._measured = reading
        clock = self._value(snapshot)
        self._attr_native_value = (
            None if clock is None else round((clock - dt_util.utcnow()).total_seconds())
        )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of a device and of the devices paired with it."""
    async_track_entities(entry, async_add_entities, TapoKasaSensor, SENSORS)
    async_track_entities(entry, async_add_entities, TapoKasaEndSensor, ENDS)
    async_track_entities(
        entry, async_add_entities, TapoKasaClockOffsetSensor, CLOCK_OFFSETS
    )
