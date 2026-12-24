"""Number platform of the Tapo / Kasa integration.

A number shows one numeric setting of a device: a volume, a sensitivity, an
intensity or a duration. Devices report most of them as decimal digits in a
text and some as integers, and expect them back in the form they report
them, so a number is written in the JSON type it was read in unless its
description says otherwise. A value that is not a number, such as the word
some cameras store their alarm volume as, is not shown by a number, except
for that alarm volume, whose three words stand for three points of its
scale.

Some settings live in different places depending on the device. The alarm of
a battery powered camera, or of a camera paired with a hub, is a flat set of
settings; current cameras keep it in a section that their firmware reads
with or without the ranges it accepts. Each place has its own description
under the key of the setting, and the capability tests of these descriptions
exclude each other, so that a device gets one entity per setting. The two
reads of the section share one description, which takes the setting from
the read without the ranges while the other one does not report it: a
camera that answers only one of them now and then keeps a single entity. A
setting kept in such a section is written with the whole section, as the
devices are only known to accept it whole. A setting a multi-lens camera
keeps per lens is written for its main lens, which stands for the device.

A chime has one volume and one duration per paired doorbell, which it plays
when that doorbell rings, and refuses ring durations under five seconds
other than zero, which a number checks before anything is sent. The siren
of a SMART hub keeps its duration in a settings object it only takes back
whole, which is read again just before the write.

A radiator valve paired with a hub reports its settings in the entry the
hub lists it with, in the temperature unit it works in, which the numbers
take as theirs: the offset of its sensor and the two ends of the range of
its set point. The lowest end can be set up to the highest one and the
highest down to the lowest, both within the widest range of the valve.

Three numbers are not device settings but parameters of the actions of other
entities: the step of the pan and tilt moves, and the volume and duration of
the ring a chime plays on demand. They keep the value set by the user across
restarts and send nothing to the device. The step has a default; the volume
and the duration of the ring have none, and the ring then plays at the
settings the chime stores.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, Final, override

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
    RestoreNumber,
)
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import (
    THERMOSTAT_KINDS,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    catalog,
)
from .const import DEFAULT_MOVE_STEP, DOMAIN, TapoKasaParameter
from .coordinator import TapoKasaConfigEntry
from .entity import (
    MEMBER,
    TapoKasaEntityDescription,
    TapoKasaParameterEntity,
    TapoKasaWriteEntity,
    TapoKasaWriteEntityDescription,
    async_track_entities,
    chime_doorbells,
    has_temperature_unit,
    integer,
    main_lens,
    temperature_unit,
    whole_number,
)

# Writes go through the single connection of a device, one at a time.
PARALLEL_UPDATES = 1

# Words some cameras store their alarm volume as -> point of the 1 to 10
# scale each of them stands for.
_ALARM_VOLUME_WORDS: Final = {"low": 1, "normal": 5, "high": 10}

# Highest point of the scale each word but the loudest is written for, from
# the quietest: the words split the scale in three.
_ALARM_VOLUME_LIMITS: Final = ((3, "low"), (7, "normal"))

# Word written for the points above the last limit.
_LOUDEST_ALARM_VOLUME: Final = "high"

# Shortest ring a chime accepts, in seconds, zero apart.
_SHORTEST_RING: Final = 5

# Flat settings of a camera alarm that hold its volume, the name used by most
# firmware first.
_FLAT_ALARM_VOLUME: Final = ("siren_volume", catalog.ALARM_VOLUME)

# Flat settings of a camera alarm that hold its duration, in the same order.
_FLAT_ALARM_DURATION: Final = ("siren_duration", catalog.ALARM_DURATION)

# Path of the flags telling which settings of that section the firmware
# supports, inside the read that asks for the ranges.
_ALERT_CAPABILITY: Final = ("msg_alarm", "capability")

# Path of the scale of the white lamp intensity inside its read.
_LAMP_SCALE: Final = ("image_capability", "white_lamp", "wtl_intensity_range")

# Widest range of the set point of a valve, as its lowest and highest end, by
# the unit it works in: the range the valves report when they are set up,
# within which the ends set here are kept.
_SET_POINT_RANGES: Final = {
    UnitOfTemperature.CELSIUS: (5, 30),
    UnitOfTemperature.FAHRENHEIT: (41, 86),
}

# Lowest and highest offset of the sensor of a valve, in the unit it works in.
_LOWEST_OFFSET: Final = -10
_HIGHEST_OFFSET: Final = 10


def _alarm_volume(value: Any) -> int | None:
    """Return the point of the scale of an alarm volume, reported as a word or not."""
    return (
        _ALARM_VOLUME_WORDS[value]
        if isinstance(value, str) and value in _ALARM_VOLUME_WORDS
        else whole_number(value)
    )


def _wire_like(wire: Any, number: int) -> int | str:
    """Return a number in the JSON type the device reported the setting in."""
    return str(number) if isinstance(wire, str) else number


def _integer(_wire: Any, number: int) -> int:
    """Return a number as a JSON integer, whatever the type it is read in."""
    return number


def _alarm_volume_wire(wire: Any, number: int) -> int | str:
    """Return an alarm volume in the form the device reported it in.

    A volume reported as a word is written as the word of the third of the
    scale the number falls in.
    """
    if isinstance(wire, str) and wire in _ALARM_VOLUME_WORDS:
        return next(
            (word for limit, word in _ALARM_VOLUME_LIMITS if number <= limit),
            _LOUDEST_ALARM_VOLUME,
        )
    return _wire_like(wire, number)


def _lamp_scale(snapshot: TapoKasaSnapshot) -> int | None:
    """Return the highest intensity of the white lamp, None without a lamp.

    Cameras without a white lamp report its intensity too: only the scale
    the camera gives for it tells that the lamp is there.
    """
    return (
        whole_number(snapshot.get(catalog.WHITE_LAMP_CAPABILITY, *_LAMP_SCALE)) or None
    )


def _has_lamp(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a camera has a white lamp."""
    return _lamp_scale(snapshot) is not None


def _has_doorbells(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a chime has a paired doorbell whose settings it reported."""
    return bool(chime_doorbells(snapshot))


def _set_point_limit(
    end: int, other: str | None, snapshot: TapoKasaSnapshot
) -> int | None:
    """Return a limit of an end of the set point range of a valve.

    end is 0 for the lowest limit and 1 for the highest. The limit is the
    other end of the range, which other names, while the valve reports it,
    and otherwise the end of the widest range of the valve on that side.
    Without a known unit there is no limit, hence None.
    """
    unit = temperature_unit(snapshot)
    if (
        limits := next(
            (limits for known, limits in _SET_POINT_RANGES.items() if known == unit),
            None,
        )
    ) is None:
        return None
    if (
        other is not None
        and (bound := integer(snapshot.get(catalog.CHILD_ENTRY, other))) is not None
    ):
        return bound
    return limits[end]


def _flat_absent(fields: tuple[str, ...], snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a camera reports none of these flat alarm settings."""
    return all(snapshot.get(catalog.ALARM_CONFIG, field) is None for field in fields)


def _alert_applies(
    fields: tuple[str, ...], support: str, snapshot: TapoKasaSnapshot
) -> bool:
    """Tell whether an alarm setting is kept in the alarm section of the camera.

    The flat settings take precedence. A firmware that does not list the
    flag of the setting among its capabilities supports it.
    """
    return (
        _flat_absent(fields, snapshot)
        and snapshot.get(catalog.ALERT_CONFIG, *_ALERT_CAPABILITY, support) != "0"
    )


@dataclass(frozen=True, kw_only=True)
class TapoKasaBaseNumberEntityDescription(
    TapoKasaEntityDescription, NumberEntityDescription
):
    """Describe a number, kept by the device or by Home Assistant.

    A value set by the user is taken to the closest point of the step of the
    number. A ring duration of a chime is zero or at least five seconds.
    """

    ring_duration: bool = False


@dataclass(frozen=True, kw_only=True)
class TapoKasaNumberEntityDescription(
    TapoKasaWriteEntityDescription, TapoKasaBaseNumberEntityDescription
):
    """Describe a numeric setting of a device and its wire form.

    decode_fn turns the value read into the number shown, None when the value
    is not one, and wire_fn turns a number back into its wire form, given
    the value read. With section, the setting is written with the whole
    section holding it. min_fn and max_fn give the lowest and the highest
    value of a setting whose range depends on what the device reports, None
    leaving the one of the description. The fallback read, which only serves
    descriptions without members, stands in for the main one while the main
    one does not report the setting.
    """

    decode_fn: Callable[[Any], int | None] = whole_number
    wire_fn: Callable[[Any, int], Any] = _wire_like
    min_fn: Callable[[TapoKasaSnapshot], int | None] | None = None
    max_fn: Callable[[TapoKasaSnapshot], int | None] | None = None
    fallback: TapoKasaQuery | None = None
    section: bool = False

    def source(self, snapshot: TapoKasaSnapshot) -> TapoKasaQuery:
        """Return the read a snapshot reports the setting in."""
        return (
            self.fallback
            if self.fallback is not None
            and snapshot.get(self.query, *self.path) is None
            else self.query
        )

    def raw(self, snapshot: TapoKasaSnapshot, member: str | None = None) -> Any:
        """Return the setting in the form the device reports it, None when absent."""
        return (
            super().read(snapshot, member)
            if (query := self.source(snapshot)) is self.query
            else snapshot.get(query, *self.path)
        )

    @override
    def read(self, snapshot: TapoKasaSnapshot, member: str | None = None) -> Any:
        """Return the number a snapshot reports, None when it reports none."""
        return (
            None
            if (value := self.raw(snapshot, member)) is None
            else self.decode_fn(value)
        )

    def number_request(
        self,
        snapshot: TapoKasaSnapshot,
        number: int,
        member: str | None,
        lens: int | None,
    ) -> TapoKasaRequest:
        """Return the request that writes a number for a member of a device.

        The lens is the main lens of a multi-lens camera, None otherwise.
        """
        wire = self.wire_fn(self.raw(snapshot, member), number)
        *section, field = self.path
        if self.section:
            return TapoKasaRequest(
                method=self.method,
                params=catalog.nest(
                    *section,
                    value={
                        **snapshot.get(self.source(snapshot), *section),
                        field: wire,
                    },
                ),
            )
        return self.request(wire, member, lens)


@dataclass(frozen=True, kw_only=True)
class TapoKasaParameterEntityDescription(TapoKasaBaseNumberEntityDescription):
    """Describe a parameter of the actions of other entities of a device.

    The read of the description only tells whether the device has these
    actions. The parameter takes its default until the user sets it, and
    stays unset without one.
    """

    default: int | None


def _alarm_numbers(
    template: TapoKasaNumberEntityDescription,
    fields: tuple[str, ...],
    field: str,
    support: str,
    lowest: int,
) -> tuple[TapoKasaNumberEntityDescription, ...]:
    """Return the descriptions of one alarm setting of a camera, by precedence.

    The template describes the setting as a flat alarm setting. One
    description follows for each of its flat names, each applying while the
    names before it are not reported, then one for the alarm section of
    current cameras, read with the capabilities or, when that read does not
    report it, without them. In that section the setting is called field, the
    flag telling whether the firmware supports it is called support, and its
    lowest value is lowest.
    """
    return (
        *(
            replace(
                template,
                path=(name,),
                write_path=("msg_alarm", name),
                exists_fn=partial(_flat_absent, fields[:index]),
            )
            for index, name in enumerate(fields)
        ),
        replace(
            template,
            query=catalog.ALERT_CONFIG,
            fallback=catalog.ALERT_CONFIG_BASIC,
            path=(*catalog.ALARM_SECTION, field),
            exists_fn=partial(_alert_applies, fields, support),
            method="setAlertConfig",
            section=True,
            native_min_value=lowest,
        ),
    )


# Numeric settings of a device, each created when the device reports it.
NUMBERS: Final = (
    TapoKasaNumberEntityDescription(
        key="speaker_volume",
        translation_key="speaker_volume",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        query=catalog.AUDIO,
        path=("audio_config", "speaker", "volume"),
        method="setSpeakerVolume",
        wire_fn=_integer,
    ),
    TapoKasaNumberEntityDescription(
        key="microphone_volume",
        translation_key="microphone_volume",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        query=catalog.AUDIO,
        path=("audio_config", "microphone", "volume"),
        method="setMicrophoneVolume",
        wire_fn=_integer,
    ),
    # The camera does not derive the word of its motion sensitivity from
    # this number, which is the one the detection uses.
    TapoKasaNumberEntityDescription(
        key="motion_detection_digital_sensitivity",
        translation_key="motion_detection_sensitivity",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        native_min_value=1,
        native_max_value=100,
        native_step=1,
        query=catalog.MOTION_DETECTION,
        path=("motion_detection", "motion_det", "digital_sensitivity"),
        method="setDetectionConfig",
        per_lens=True,
    ),
    # The intensity applies the next time the white lamp lights; its scale
    # depends on the model.
    TapoKasaNumberEntityDescription(
        key="spotlight_intensity",
        translation_key="spotlight_intensity",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        native_min_value=1,
        native_step=1,
        query=catalog.WHITE_LAMP_CONFIG,
        path=("image", "switch", "wtl_intensity_level"),
        exists_fn=_has_lamp,
        method="setWhitelampConfig",
        max_fn=_lamp_scale,
        per_lens=True,
    ),
    TapoKasaNumberEntityDescription(
        key="siren_volume",
        translation_key="siren_volume",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        native_min_value=1,
        native_max_value=10,
        native_step=1,
        query=catalog.HUB_SIREN_CONFIG,
        path=catalog.SIREN_SETTING_VOLUME,
        method=catalog.SET_SIREN_CONFIG,
        write_path=(*catalog.SIREN_SECTION, *catalog.SIREN_SETTING_VOLUME),
    ),
    # A camera has no siren read of its own: its alarm stands for it. No
    # camera answers the siren read of a hub, hence the shared key.
    *_alarm_numbers(
        TapoKasaNumberEntityDescription(
            key="siren_volume",
            translation_key="siren_volume",
            entity_category=EntityCategory.CONFIG,
            mode=NumberMode.SLIDER,
            native_min_value=1,
            native_max_value=10,
            native_step=1,
            query=catalog.ALARM_CONFIG,
            method="setAlarmConfig",
            decode_fn=_alarm_volume,
            wire_fn=_alarm_volume_wire,
        ),
        _FLAT_ALARM_VOLUME,
        catalog.ALARM_VOLUME,
        "alarm_volume_support",
        1,
    ),
    TapoKasaNumberEntityDescription(
        key="siren_duration",
        translation_key="siren_duration",
        entity_category=EntityCategory.CONFIG,
        device_class=NumberDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        mode=NumberMode.BOX,
        native_min_value=1,
        native_max_value=6000,
        native_step=1,
        query=catalog.HUB_SIREN_CONFIG,
        path=catalog.SIREN_SETTING_DURATION,
        method=catalog.SET_SIREN_CONFIG,
        write_path=(*catalog.SIREN_SECTION, *catalog.SIREN_SETTING_DURATION),
    ),
    # A SMART hub keeps the duration of its siren in the settings object it
    # takes back whole. No device answers this read and the one above.
    TapoKasaNumberEntityDescription(
        key="siren_duration",
        translation_key="siren_duration",
        entity_category=EntityCategory.CONFIG,
        device_class=NumberDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        mode=NumberMode.BOX,
        native_min_value=catalog.ALARM_MIN_DURATION,
        native_max_value=catalog.ALARM_MAX_DURATION,
        native_step=1,
        query=catalog.SMART_ALARM_CONFIG,
        path=catalog.ALARM_SETTING_DURATION,
        method=catalog.SET_ALARM_CONFIG,
        wire_fn=_integer,
        rewrite=True,
    ),
    # Current cameras store an alarm duration of zero unless told otherwise,
    # so zero stays a value of their alarm section.
    *_alarm_numbers(
        TapoKasaNumberEntityDescription(
            key="siren_duration",
            translation_key="siren_duration",
            entity_category=EntityCategory.CONFIG,
            device_class=NumberDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.SECONDS,
            mode=NumberMode.BOX,
            native_min_value=1,
            native_max_value=300,
            native_step=1,
            query=catalog.ALARM_CONFIG,
            method="setAlarmConfig",
        ),
        _FLAT_ALARM_DURATION,
        catalog.ALARM_DURATION,
        "alarm_duration_support",
        0,
    ),
    # A chime plays each paired doorbell at its own volume and for its own
    # duration. The settings of a doorbell are written with its MAC address.
    TapoKasaNumberEntityDescription(
        key="doorbell_volume",
        translation_key="doorbell_volume",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        native_min_value=1,
        native_max_value=15,
        native_step=1,
        query=catalog.CHIME_ALARMS,
        path=(MEMBER, *catalog.ALARM_SETTING_VOLUME),
        members_fn=chime_doorbells,
        method=catalog.SET_CHIME_ALARM_CONFIG,
        write_path=catalog.ALARM_SETTING_VOLUME,
        member_key=catalog.MAC_ADDRESS,
    ),
    TapoKasaNumberEntityDescription(
        key="doorbell_duration",
        translation_key="doorbell_duration",
        entity_category=EntityCategory.CONFIG,
        device_class=NumberDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        mode=NumberMode.BOX,
        native_min_value=0,
        native_max_value=30,
        native_step=1,
        ring_duration=True,
        query=catalog.CHIME_ALARMS,
        path=(MEMBER, *catalog.ALARM_SETTING_DURATION),
        members_fn=chime_doorbells,
        method=catalog.SET_CHIME_ALARM_CONFIG,
        write_path=catalog.ALARM_SETTING_DURATION,
        member_key=catalog.MAC_ADDRESS,
    ),
    # The settings of a radiator valve are whole numbers in the unit it works
    # in, typed rather than slid: a write relayed while the hub still handles
    # the previous one may be refused.
    TapoKasaNumberEntityDescription(
        key="temperature_offset",
        translation_key="temperature_offset",
        entity_category=EntityCategory.CONFIG,
        device_class=NumberDeviceClass.TEMPERATURE_DELTA,
        mode=NumberMode.BOX,
        native_min_value=_LOWEST_OFFSET,
        native_max_value=_HIGHEST_OFFSET,
        native_step=1,
        query=catalog.CHILD_ENTRY,
        path=("temp_offset",),
        kinds=THERMOSTAT_KINDS,
        available_fn=has_temperature_unit,
        unit_fn=temperature_unit,
        method=catalog.SET_DEVICE_INFO,
        decode_fn=integer,
        wire_fn=_integer,
    ),
    # Each end of the set point range stops at the other one. The writes of
    # these ends are not known from any capture, hence disabled by default.
    TapoKasaNumberEntityDescription(
        key="minimum_temperature",
        translation_key="minimum_temperature",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        device_class=NumberDeviceClass.TEMPERATURE,
        mode=NumberMode.BOX,
        native_step=1,
        query=catalog.CHILD_ENTRY,
        path=(catalog.VALVE_LOWEST_TARGET,),
        kinds=THERMOSTAT_KINDS,
        available_fn=has_temperature_unit,
        unit_fn=temperature_unit,
        method=catalog.SET_DEVICE_INFO,
        decode_fn=integer,
        wire_fn=_integer,
        min_fn=partial(_set_point_limit, 0, None),
        max_fn=partial(_set_point_limit, 1, catalog.VALVE_HIGHEST_TARGET),
    ),
    TapoKasaNumberEntityDescription(
        key="maximum_temperature",
        translation_key="maximum_temperature",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        device_class=NumberDeviceClass.TEMPERATURE,
        mode=NumberMode.BOX,
        native_step=1,
        query=catalog.CHILD_ENTRY,
        path=(catalog.VALVE_HIGHEST_TARGET,),
        kinds=THERMOSTAT_KINDS,
        available_fn=has_temperature_unit,
        unit_fn=temperature_unit,
        method=catalog.SET_DEVICE_INFO,
        decode_fn=integer,
        wire_fn=_integer,
        min_fn=partial(_set_point_limit, 0, catalog.VALVE_LOWEST_TARGET),
        max_fn=partial(_set_point_limit, 1, None),
    ),
)

# Parameters of the actions of other entities, each created when the device
# has these actions.
PARAMETERS: Final = (
    # Step of each move of the pan and tilt buttons, for both axes.
    TapoKasaParameterEntityDescription(
        key=TapoKasaParameter.MOVE_STEP,
        translation_key="move_step",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        native_min_value=5,
        native_max_value=120,
        native_step=5,
        default=DEFAULT_MOVE_STEP,
        query=catalog.PRESETS,
        path=catalog.PRESET_LIST,
    ),
    # Volume and duration of the ring a chime plays on demand, unset until
    # the user sets them.
    TapoKasaParameterEntityDescription(
        key=TapoKasaParameter.RING_VOLUME,
        translation_key="ring_volume",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        native_min_value=1,
        native_max_value=15,
        native_step=1,
        default=None,
        query=catalog.CHIME_ALARMS,
        exists_fn=_has_doorbells,
    ),
    TapoKasaParameterEntityDescription(
        key=TapoKasaParameter.RING_DURATION,
        translation_key="ring_duration",
        entity_category=EntityCategory.CONFIG,
        device_class=NumberDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        mode=NumberMode.BOX,
        native_min_value=0,
        native_max_value=30,
        native_step=1,
        ring_duration=True,
        default=None,
        query=catalog.CHIME_ALARMS,
        exists_fn=_has_doorbells,
    ),
)


def _on_step(description: TapoKasaBaseNumberEntityDescription, value: float) -> int:
    """Return the point of the step of a number closest to a value."""
    step = description.native_step or 1
    return int(round(value / step) * step)


def _accepted(description: TapoKasaBaseNumberEntityDescription, number: int) -> bool:
    """Tell whether a number on the step of its description is one it accepts."""
    return not (description.ring_duration and 0 < number < _SHORTEST_RING)


def _number(description: TapoKasaBaseNumberEntityDescription, value: float) -> int:
    """Return the number a value set by the user stands for.

    Home Assistant already refused a value out of the range of the number.
    """
    if not _accepted(description, number := _on_step(description, value)):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="number_invalid_chime_duration",
        )
    return number


class TapoKasaNumber(TapoKasaWriteEntity, NumberEntity):
    """Number showing and writing one numeric setting of a device."""

    entity_description: TapoKasaNumberEntityDescription

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read the setting, with its unit and range when they depend on the device."""
        description = self.entity_description
        self._attr_native_value = self._value(snapshot)
        if (unit := description.unit(snapshot)) is not None:
            self._attr_native_unit_of_measurement = unit
        if (
            description.min_fn is not None
            and (minimum := description.min_fn(snapshot)) is not None
        ):
            self._attr_native_min_value = minimum
        if (
            description.max_fn is not None
            and (maximum := description.max_fn(snapshot)) is not None
        ):
            self._attr_native_max_value = maximum

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Write the setting."""
        description = self.entity_description
        await self._async_write(
            description,
            description.number_request(
                self.coordinator.data,
                _number(description, value),
                self.member,
                main_lens(self.coordinator.device.lenses),
            ),
        )


class TapoKasaParameterNumber(TapoKasaParameterEntity, RestoreNumber):
    """Number keeping a parameter of the actions of other entities."""

    entity_description: TapoKasaParameterEntityDescription

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the parameter, or take its default when nothing valid is stored.

        A parameter without a default stays unset until the user sets it.
        """
        await super().async_added_to_hass()
        description = self.entity_description
        last = await self.async_get_last_number_data()
        self._attr_native_value = (
            int(value)
            if last is not None
            and (value := last.native_value) is not None
            and self.native_min_value <= value <= self.native_max_value
            and _on_step(description, value) == value
            and _accepted(description, int(value))
            else description.default
        )
        self._async_keep(self._attr_native_value)

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Keep a new value of the parameter."""
        self._attr_native_value = _number(self.entity_description, value)
        self._async_keep(self._attr_native_value)
        self.async_write_ha_state()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the numbers of a device and of the devices paired with it."""
    async_track_entities(entry, async_add_entities, TapoKasaNumber, NUMBERS)
    async_track_entities(entry, async_add_entities, TapoKasaParameterNumber, PARAMETERS)
