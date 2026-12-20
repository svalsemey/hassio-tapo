"""Sensor platform of the Tapo / Kasa integration.

A sensor shows one reading of a device: its battery level, how it reaches the
network, the state and the space of its memory card, and when it last
rebooted on schedule or last detected something. Nothing is written: every
value comes from the reads the coordinator of the device already makes.

Devices spell the same notion differently from one family or firmware to the
next: numbers arrive as JSON integers or as texts, sizes as texts with a
binary unit, instants as Unix seconds, and the name of the wireless network
in Base64. The named functions of this module turn each of these into the
native value of its sensor, and give None for anything they cannot read, so
that the sensor shows an unknown state rather than a wrong one. A value that
means "nothing yet", such as 0 dBm on a device that is not associated or an
instant of 0, reads the same way: the device answered, there is no value.

Some sensors read the same notion from reads that no device answers
together, the connection of a camera, the identity of a camera paired with a
hub and the identity of a chime, and therefore share their key.

The memory card is described in a list that the paths of the snapshot cannot
step into, so its sensors read the whole list and check the field they show
with a capability test: a hub reports the state of its card but not its size.
"""

from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from functools import partial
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
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfInformation,
    UnitOfRatio,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .client import JsonObject, TapoKasaSnapshot, as_object, catalog, decode_text
from .coordinator import TapoKasaConfigEntry
from .entity import (
    TapoKasaEntity,
    TapoKasaEntityDescription,
    async_track_entities,
    integer,
    is_child,
)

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


# Path of the list of memory cards inside the answer of the storage read.
_DISKS: Final = ("harddisk_manage", "hd_info")

# Size as the devices write it, a decimal number followed by its unit. The
# digits are bounded so that the number of bytes stays a finite float.
_SIZE: Final = re.compile(r"([0-9]{1,18}(?:\.[0-9]{1,18})?)([KMGT]?B)")

# Unit of a size -> bytes it stands for. Devices use binary multiples under
# the decimal names: 59.4GB is 59.4 times 1024 to the power of 3 bytes, each
# step of the unit being a shift by 10 bits.
_SIZE_FACTORS: Final = {
    unit: 1 << 10 * power for power, unit in enumerate(("B", "KB", "MB", "GB", "TB"))
}

# State of a memory card on the wire -> state of the sensor.
_SD_CARD_STATES: Final = {
    "normal": TapoKasaSdCardState.NORMAL,
    "offline": TapoKasaSdCardState.NO_CARD,
}


def _integer_in(minimum: float, maximum: float, value: Any) -> int | None:
    """Return a whole number within bounds, None outside them."""
    return (
        number
        if (number := integer(value)) is not None and minimum <= number <= maximum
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
    """Return the instant of a number of Unix seconds.

    Devices report 0, or an empty text, while nothing happened yet, and a
    number of seconds that no date can hold means nothing either.
    """
    if (seconds := integer(value)) is not None and seconds > 0:
        with suppress(OverflowError, OSError, ValueError):
            return dt_util.utc_from_timestamp(seconds)
    return None


def _network_name(value: Any) -> str | None:
    """Return the name of a wireless network, None when the device has none."""
    return decode_text(value) if isinstance(value, str) and value else None


def _link_type(value: Any) -> TapoKasaLinkType | None:
    """Return how a device reaches the network, None for an unknown way."""
    return TapoKasaLinkType(value) if value in TapoKasaLinkType else None


def _disk(disks: Any) -> JsonObject:
    """Return the description of the memory card of a device.

    A device lists its single card as the only member of the first item of
    the list, whatever the name of that member.
    """
    first = disks[0] if isinstance(disks, list) and disks else None
    return as_object(next(iter(as_object(first).values()), None))


def _disk_status(disks: Any) -> TapoKasaSdCardState | None:
    """Return the state of the memory card, None for a state not known."""
    return _SD_CARD_STATES.get(str(_disk(disks).get("status")))


def _bytes(value: Any) -> int | None:
    """Return the bytes of a size written with its unit, None when unreadable."""
    if isinstance(value, str) and (size := _SIZE.fullmatch(value)):
        return round(float(size[1]) * _SIZE_FACTORS[size[2]])
    return None


def _card_size(disk: JsonObject, field: str) -> int | None:
    """Return a size of a memory card, exact when the device reports it so.

    Current firmware adds the exact number of bytes next to the rounded
    size, under the same name followed by _accurate.
    """
    return _bytes(disk.get(f"{field}_accurate", disk.get(field)))


def _disk_space(field: str, disks: Any) -> int | None:
    """Return a size of the memory card, None without a card.

    A device without a card reports a total size of 0 bytes.
    """
    disk = _disk(disks)
    return _card_size(disk, field) if _card_size(disk, "total_space") else None


def _disk_usage(disks: Any) -> float | None:
    """Return the share of the memory card in use, in percent.

    The percentage the device reports next to the sizes is not the space in
    use, so the share is computed from the total and free sizes.
    """
    total, free = (_disk_space(field, disks) for field in ("total_space", "free_space"))
    return None if total is None or free is None else 100 * (total - free) / total


def _disk_instant(field: str, disks: Any) -> datetime | None:
    """Return an instant the memory card reports."""
    return _instant(_disk(disks).get(field))


def _reports_disk(field: str, snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device describes its memory card with a field."""
    return field in _disk(snapshot.get(catalog.STORAGE, *_DISKS))


@dataclass(frozen=True, kw_only=True)
class TapoKasaSensorEntityDescription(
    TapoKasaEntityDescription, SensorEntityDescription
):
    """Describe a sensor and how its native value is read from the wire."""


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

# Sensors of a device, each created when the device reports its value.
SENSORS: Final = (
    TapoKasaSensorEntityDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.DEVICE_INFO,
        path=("device_info", "basic_info", "battery_percent"),
        value_fn=_percentage,
    ),
    # The connection is not read from a camera paired with a hub, which
    # reports its signal with its identity, nor from a chime, whose identity
    # is read from no other device: no device answers two of these reads,
    # hence the shared keys.
    _SIGNAL_STRENGTH,
    replace(
        _SIGNAL_STRENGTH,
        query=catalog.DEVICE_INFO,
        path=("device_info", "basic_info", "rssi"),
        exists_fn=is_child,
    ),
    replace(_SIGNAL_STRENGTH, query=catalog.CHIME_INFO, path=("rssi",)),
    _SIGNAL_LEVEL,
    replace(_SIGNAL_LEVEL, query=catalog.CHIME_INFO, path=("signal_level",)),
    TapoKasaSensorEntityDescription(
        key="link_type",
        translation_key="link_type",
        device_class=SensorDeviceClass.ENUM,
        options=list(TapoKasaLinkType),
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.CONNECTION,
        path=("link_type",),
        value_fn=_link_type,
    ),
    _SSID,
    replace(_SSID, query=catalog.CHIME_INFO),
    TapoKasaSensorEntityDescription(
        key="sd_card_status",
        translation_key="sd_card_status",
        device_class=SensorDeviceClass.ENUM,
        options=list(TapoKasaSdCardState),
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.STORAGE,
        path=_DISKS,
        exists_fn=partial(_reports_disk, "status"),
        value_fn=_disk_status,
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
        path=_DISKS,
        exists_fn=partial(_reports_disk, "total_space"),
        value_fn=partial(_disk_space, "total_space"),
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
        path=_DISKS,
        exists_fn=partial(_reports_disk, "free_space"),
        value_fn=partial(_disk_space, "free_space"),
    ),
    TapoKasaSensorEntityDescription(
        key="sd_card_usage",
        translation_key="sd_card_usage",
        native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.STORAGE,
        path=_DISKS,
        exists_fn=partial(_reports_disk, "total_space"),
        value_fn=_disk_usage,
    ),
    TapoKasaSensorEntityDescription(
        key="oldest_recording",
        translation_key="oldest_recording",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.STORAGE,
        path=_DISKS,
        exists_fn=partial(_reports_disk, "record_start_time"),
        value_fn=partial(_disk_instant, "record_start_time"),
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
)


class TapoKasaSensor(TapoKasaEntity, SensorEntity):
    """Sensor showing one reading of a device."""

    entity_description: TapoKasaSensorEntityDescription

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read the native value of the sensor."""
        self._attr_native_value = self._value(snapshot)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of a device and of the cameras paired with it."""
    async_track_entities(entry, async_add_entities, TapoKasaSensor, SENSORS)
