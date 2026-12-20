"""Select platform of the Tapo / Kasa integration.

A select shows one setting of a device that takes one of a few values, and
writes the option picked by the user. Its description tells which options a
device offers and what the write of each option carries: most settings are
a small set of wire values, each shown as an option key translated by the
integration, while presets, sounds, quick responses, ringtones and time zones
are lists the device names itself and are offered under those names. The
value read is turned back into the option it stands for; a value no option
stands for leaves the select without a current option, never on another one.

Some selects act rather than set: going to a preset, patrolling and playing a
quick response change nothing the device reports, so they show no current
option and are not followed by a read of the device.

The alarm of a camera is kept in one of four places, depending on the
firmware: a flat set of settings on battery powered cameras and cameras
paired with a hub, a section that current firmware reads with or without the
ranges it accepts, and the same section read through the only method older
firmware has, which also writes it through a native verb. The first place
that holds the settings decides how its mode and sound are read and written;
a section is written whole, as the devices are only known to accept it so.

A setting a multi-lens camera keeps per lens is written for its main lens,
which stands for the device, except the light frequency, which the camera
applies to both lenses when it is written without a lens.

A chime has one ringtone per paired doorbell, and keeps a ring tone that is
not a device setting but the tone of the ring it plays on demand: that
select keeps the option set by the user across restarts, for the button
that plays the ring, and sends nothing.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import timedelta
from enum import StrEnum
from functools import cache, partial
from typing import Any, Final, override
from zoneinfo import ZoneInfo, available_timezones

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .client import (
    JsonObject,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    catalog,
)
from .const import TapoKasaParameter
from .coordinator import TapoKasaConfigEntry
from .entity import (
    MEMBER,
    TapoKasaEntity,
    TapoKasaEntityDescription,
    TapoKasaParameterEntity,
    TapoKasaWriteEntity,
    TapoKasaWriteEntityDescription,
    async_track_entities,
    chime_doorbells,
    main_lens,
    presets,
    privacy_off,
    whole_number,
)

# Writes go through the single connection of a device, one at a time.
PARALLEL_UPDATES = 1


class TapoKasaDayNightMode(StrEnum):
    """Switching between the day and the night image."""

    AUTO = "auto"
    DAY = "day"
    NIGHT = "night"


class TapoKasaNightVisionMode(StrEnum):
    """Lighting of the image at night."""

    INFRARED = "infrared"
    FULL_COLOR = "full_color"
    SMART = "smart"
    DOORBELL = "doorbell"
    SCHEDULED = "scheduled"


class TapoKasaLightFrequency(StrEnum):
    """Mains frequency the exposure is matched to."""

    AUTO = "auto"
    HZ_50 = "50_hz"
    HZ_60 = "60_hz"


class TapoKasaAlarmMode(StrEnum):
    """What the alarm of a camera does on a detection."""

    OFF = "off"
    SOUND = "sound"
    LIGHT = "light"
    SOUND_AND_LIGHT = "sound_and_light"


class TapoKasaAlarmSound(StrEnum):
    """Alarm sounds of cameras that do not list theirs."""

    SIREN = "siren"
    TONE = "tone"


class TapoKasaSensitivity(StrEnum):
    """Level of sensitivity of a detection."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TapoKasaPatrol(StrEnum):
    """Sweep of the pan and tilt motor."""

    OFF = "off"
    HORIZONTAL = "horizontal"
    VERTICAL = "vertical"


class TapoKasaWhiteLampDuration(StrEnum):
    """Time the white lamp stays lit once switched on by hand."""

    MINUTES_5 = "5_minutes"
    MINUTES_10 = "10_minutes"
    MINUTES_15 = "15_minutes"
    MINUTES_30 = "30_minutes"


class TapoKasaLensLinkage(StrEnum):
    """How the moving lens of a dual-lens camera follows the fixed one."""

    OFF = "off"
    CONTINUOUS = "continuous"
    FIXED_VIEW = "fixed_view"


# Day and night image switching -> its wire value, which names whether the
# infrared cut filter is engaged: on at night, off by day.
_DAY_NIGHT_MODES: Final = {
    TapoKasaDayNightMode.AUTO: "auto",
    TapoKasaDayNightMode.DAY: "off",
    TapoKasaDayNightMode.NIGHT: "on",
}

# Night vision mode -> its wire value.
_NIGHT_VISION_MODES: Final = {
    TapoKasaNightVisionMode.INFRARED: "inf_night_vision",
    TapoKasaNightVisionMode.FULL_COLOR: "wtl_night_vision",
    TapoKasaNightVisionMode.SMART: "md_night_vision",
    TapoKasaNightVisionMode.DOORBELL: "dbl_night_vision",
    TapoKasaNightVisionMode.SCHEDULED: "shed_night_vision",
}

# Light frequency -> its wire value, in hertz apart from automatic.
_LIGHT_FREQUENCIES: Final = {
    TapoKasaLightFrequency.AUTO: "auto",
    TapoKasaLightFrequency.HZ_50: "50",
    TapoKasaLightFrequency.HZ_60: "60",
}

# White lamp duration -> its wire value, in seconds.
_WHITE_LAMP_DURATIONS: Final = {
    TapoKasaWhiteLampDuration.MINUTES_5: "300",
    TapoKasaWhiteLampDuration.MINUTES_10: "600",
    TapoKasaWhiteLampDuration.MINUTES_15: "900",
    TapoKasaWhiteLampDuration.MINUTES_30: "1800",
}

# Sensitivity level -> the word that spells it on the wire.
_SENSITIVITY_WORDS: Final = {level: str(level) for level in TapoKasaSensitivity}

# Sensitivity level -> the number between 0 and 100 written for it, the middle
# of the third of the scale the level stands for.
_SENSITIVITY_NUMBERS: Final = {
    TapoKasaSensitivity.LOW: "20",
    TapoKasaSensitivity.MEDIUM: "50",
    TapoKasaSensitivity.HIGH: "80",
}

# Sensitivity level -> the members of a motion detection that set it. Cameras
# paired with a hub only take the level as a word along with its number.
_MOTION_SENSITIVITIES: Final = {
    level: {"sensitivity": word, "digital_sensitivity": _SENSITIVITY_NUMBERS[level]}
    for level, word in _SENSITIVITY_WORDS.items()
}

# Highest numeric sensitivity of the low and medium levels: the scale from 0
# to 100 is cut into thirds.
_LOW_SENSITIVITY: Final = 33
_MEDIUM_SENSITIVITY: Final = 66
_HIGHEST_SENSITIVITY: Final = 100

# Request that ends the patrol of the motor.
_STOP_PATROL: Final = TapoKasaRequest(
    method="cruiseStop", params={"motor": {"cruise_stop": {}}}
)

# Patrol -> what its write carries: the request that stops the motor, or the
# axis the motor sweeps.
_PATROLS: Final = {
    TapoKasaPatrol.OFF: _STOP_PATROL,
    TapoKasaPatrol.HORIZONTAL: "x",
    TapoKasaPatrol.VERTICAL: "y",
}

# Link between the lenses -> the settings that select it. The kind of link is
# a number when written; the camera may report it as a text.
_LENS_LINKAGES: Final = {
    TapoKasaLensLinkage.OFF: {"enabled": "off"},
    TapoKasaLensLinkage.CONTINUOUS: {"enabled": "on", "linkage_type": 0},
    TapoKasaLensLinkage.FIXED_VIEW: {"enabled": "on", "linkage_type": 1},
}

# Start times of the automatic reboot offered, every half hour of the day.
_REBOOT_TIMES: Final = tuple(
    f"{minutes // 60:02}:{minutes % 60:02}" for minutes in range(0, 24 * 60, 30)
)

# Member of the reboot schedule that only reports the last reboot.
_LAST_REBOOT: Final = "last_reboot_time"

# Path of the alarm section of current cameras inside the reads that hold it.
_ALARM_SECTION: Final = ("msg_alarm", "chn1_msg_alarm_info")

# Places of the alarm settings of a camera, each with the path of the settings
# inside its read, by precedence: the flat settings of battery powered cameras
# and of cameras paired with a hub, then the section of current firmware read
# with and without its ranges, then the one older firmware reads.
_ALARM_SOURCES: Final = (
    (catalog.ALARM_CONFIG, ()),
    (catalog.ALERT_CONFIG, _ALARM_SECTION),
    (catalog.ALERT_CONFIG_BASIC, _ALARM_SECTION),
    (catalog.ALARM_INFO, _ALARM_SECTION),
)

# Alarm mode -> the functions of the alarm it uses.
_ALARM_FUNCTIONS: Final = {
    TapoKasaAlarmMode.OFF: (),
    TapoKasaAlarmMode.SOUND: ("sound",),
    TapoKasaAlarmMode.LIGHT: ("light",),
    TapoKasaAlarmMode.SOUND_AND_LIGHT: ("sound", "light"),
}

# Function of the alarm -> the flag of the alarm section that also tells
# whether the alarm uses it, which some firmware keeps next to the mode.
_ALARM_FLAGS: Final = {"sound": "sound_alarm_enabled", "light": "light_alarm_enabled"}

# Codes of the alarm sounds of cameras that do not list theirs.
_LEGACY_ALARM_SOUNDS: Final = (
    ("0", TapoKasaAlarmSound.SIREN),
    ("1", TapoKasaAlarmSound.TONE),
)

# Code of a sound some cameras that list their sounds report -> the code it
# stands for: the second legacy sound stands for the second sound listed.
_ALARM_SOUND_ALIASES: Final = {"1": "3"}

# Shift between the position of a sound in the list of a camera and its code,
# for every sound but the first, which is 0: the codes 1 and 2 are left to the
# legacy sounds.
_ALARM_SOUND_SHIFT: Final = 2


@dataclass(frozen=True, kw_only=True)
class TapoKasaBaseSelectEntityDescription(
    TapoKasaEntityDescription, SelectEntityDescription
):
    """Describe a select and the options it offers.

    choices_fn gives, from the snapshot and the value read, the options a
    device offers, each with what its write carries; without it, the options
    are those of wire, each carrying its wire value. The option shown is the
    one value_fn turns the value read into or, without value_fn, the option
    whose wire value is read.

    read_fn, when given, reads the value in place of the query and the path,
    for a setting that can be in several places. available_fn, when given,
    tells whether the setting can be used, beyond being reported.
    """

    wire: Mapping[Any, Any] | None = None
    choices_fn: Callable[[TapoKasaSnapshot, Any], Mapping[str, Any]] | None = None
    read_fn: Callable[[TapoKasaSnapshot], Any] | None = None
    available_fn: Callable[[TapoKasaSnapshot], bool] | None = None

    @override
    def read(self, snapshot: TapoKasaSnapshot, member: str | None = None) -> Any:
        """Return the raw value of the select in a snapshot, None when not reported."""
        if self.read_fn is None:
            return super().read(snapshot, member)
        return self.read_fn(snapshot)

    @override
    def value(self, snapshot: TapoKasaSnapshot, member: str | None = None) -> Any:
        """Return the option the value read stands for, None when there is none."""
        value = super().value(snapshot, member)
        if self.value_fn is not None or self.wire is None:
            return value
        return _option_of(self.wire, value)

    def choices(
        self, snapshot: TapoKasaSnapshot, member: str | None = None
    ) -> Mapping[str, Any]:
        """Return the options a device offers, each with what its write carries."""
        if self.choices_fn is None:
            return {str(option): choice for option, choice in (self.wire or {}).items()}
        return self.choices_fn(snapshot, self.read(snapshot, member))


@dataclass(frozen=True, kw_only=True)
class TapoKasaSelectEntityDescription(
    TapoKasaWriteEntityDescription, TapoKasaBaseSelectEntityDescription
):
    """Describe a select that writes the option picked to the device.

    The method writes what an option carries the way the write description
    tells, unless the option carries a whole request, which is sent as it
    is. native_fn, when given, tells from the snapshot whether the request is
    a native verb. With per_lens, a multi-lens camera is written the setting
    of its main lens.
    """

    native_fn: Callable[[TapoKasaSnapshot], bool] | None = None
    per_lens: bool = False

    def option_request(
        self, choice: Any, member: str | None, lens: int | None
    ) -> TapoKasaRequest:
        """Return the request that writes what an option carries.

        The lens is the main lens of a multi-lens camera, None otherwise.
        """
        if isinstance(choice, TapoKasaRequest):
            return choice
        request = self.request(choice, member)
        if not self.per_lens or lens is None:
            return request
        ((module, sections),) = (request.params or {}).items()
        ((section, values),) = sections.items()
        return TapoKasaRequest(
            method=request.method,
            params=catalog.lens_params(module, section, values, lens),
        )

    def is_native(self, snapshot: TapoKasaSnapshot) -> bool:
        """Tell whether the write is a native verb for a device."""
        return self.native if self.native_fn is None else self.native_fn(snapshot)


@dataclass(frozen=True, slots=True, kw_only=True)
class _AlarmSettings:
    """Alarm settings of a camera, as found in the first place that holds them."""

    # Read the settings come from.
    source: TapoKasaQuery
    # Settings, flat or as a section.
    section: JsonObject
    # Label of each sound the alarm can play -> its name or code on the wire.
    sounds: Mapping[str, str]


def _option_of[OptionT: StrEnum](
    table: Mapping[OptionT, Any], wire: Any
) -> OptionT | None:
    """Return the option whose wire value is read, None when there is none."""
    return next((option for option, value in table.items() if value == wire), None)


def _no_option(_value: Any) -> None:
    """Return no option, for a select that acts rather than sets."""


def _level_of_word(word: Any) -> str | None:
    """Return the sensitivity level a word spells, None for any other value."""
    return _option_of(_SENSITIVITY_WORDS, word)


def _level_of_number(number: Any) -> str | None:
    """Return the third of the scale from 0 to 100 a sensitivity falls into.

    The sensitivity comes as decimal digits in a text; anything else, or a
    number beyond the scale, stands for no level.
    """
    if (
        not isinstance(number, str)
        or (value := whole_number(number)) is None
        or value > _HIGHEST_SENSITIVITY
    ):
        return None
    if value <= _LOW_SENSITIVITY:
        return TapoKasaSensitivity.LOW
    if value <= _MEDIUM_SENSITIVITY:
        return TapoKasaSensitivity.MEDIUM
    return TapoKasaSensitivity.HIGH


def _labelled(items: Iterable[tuple[Any, Any]]) -> dict[str, Any]:
    """Return items a device names, by the label each is offered under.

    Each item comes as its identifier and its name. An item without a name is
    labelled by its identifier, and one whose label is already taken gets its
    identifier after it, so that every item can be picked.
    """
    labelled: dict[str, Any] = {}
    for identifier, name in items:
        label = name if isinstance(name, str) and name else str(identifier)
        labelled[f"{label} ({identifier})" if label in labelled else label] = identifier
    return labelled


def _table_items(table: Any) -> list[JsonObject]:
    """Return the items of a table a camera answers, each as an object with an id.

    A camera lists each item either as it is or wrapped in an object of its
    own.
    """
    return [
        entry
        for item in (table if isinstance(table, list) else ())
        if isinstance(item, dict)
        for entry in (item, *item.values())
        if isinstance(entry, dict) and "id" in entry
    ]


def _listed(
    query: TapoKasaQuery, key: str, snapshot: TapoKasaSnapshot, _value: Any = None
) -> dict[str, str]:
    """Return the names a device lists in a read, each offered as it is."""
    names = snapshot.get(query, key)
    return {
        name: name
        for name in (names if isinstance(names, list) else ())
        if isinstance(name, str)
    }


def _lists(query: TapoKasaQuery, key: str, snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device lists at least one name in a read."""
    return bool(_listed(query, key, snapshot))


def _presets_usable(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a camera has a preset its motor can go to now."""
    return privacy_off(snapshot) and bool(presets(snapshot))


def _preset_choices(snapshot: TapoKasaSnapshot, _value: Any) -> dict[str, Any]:
    """Return the presets of a camera by label, each with its identifier."""
    return _labelled(presets(snapshot).items())


def _quick_responses(snapshot: TapoKasaSnapshot) -> list[JsonObject] | None:
    """Return the messages a doorbell can play, None when it has none.

    Doorbells list them in a section or at the top of the answer.
    """
    table = snapshot.get(catalog.QUICK_RESPONSES, "quick_response", "quick_resp_audio")
    if table is None:
        table = snapshot.get(catalog.QUICK_RESPONSES, "quick_resp_audio")
    return _table_items(table) or None


def _quick_response_choices(
    _snapshot: TapoKasaSnapshot, messages: list[JsonObject]
) -> dict[str, Any]:
    """Return the messages of a doorbell by label, each with its identifier."""
    return _labelled((message["id"], message.get("name")) for message in messages)


def _quick_response_play(identifier: Any) -> JsonObject:
    """Return the parameters that play a message now, whatever plays already."""
    return {"id": identifier, "force": "force"}


def _night_vision_choices(
    snapshot: TapoKasaSnapshot, _value: Any = None
) -> dict[str, Any]:
    """Return the night vision modes a camera offers, in its order, with their wire value."""
    offered = snapshot.get(
        catalog.NIGHT_VISION_CAPABILITY,
        "image_capability",
        "supplement_lamp",
        "night_vision_mode_range",
    )
    return {
        option: wire
        for wire in (offered if isinstance(offered, list) else ())
        if (option := _option_of(_NIGHT_VISION_MODES, wire)) is not None
    }


def _offers_night_vision(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a camera lists a night vision mode it offers."""
    return bool(_night_vision_choices(snapshot))


def _has_white_lamp(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a camera has a white lamp.

    Cameras without one report its settings too. One model has the lamp
    without announcing the component, but lists it among its lamps.
    """
    lamps = snapshot.get(
        catalog.NIGHT_VISION_CAPABILITY,
        "image_capability",
        "supplement_lamp",
        "supplement_lamp_type",
    )
    return "whiteLamp" in snapshot.info.components or (
        isinstance(lamps, list) and "white_lamp" in lamps
    )


def _reboot_option(time: Any) -> str | None:
    """Return the start time a reboot time read stands for, on the half hour."""
    return (
        option
        if isinstance(time, str) and (option := time[:5]) in _REBOOT_TIMES
        else None
    )


def _reboot_choices(snapshot: TapoKasaSnapshot, _value: Any) -> dict[str, Any]:
    """Return the start times of the automatic reboot, each with its schedule.

    The schedule is written whole, as read, apart from its time and from the
    member that only reports the last reboot.
    """
    schedule = snapshot.get(catalog.REBOOT_SCHEDULE, "timing_reboot", "reboot") or {}
    kept = {key: value for key, value in schedule.items() if key != _LAST_REBOOT}
    return {time: kept | {"time": f"{time}:00"} for time in _REBOOT_TIMES}


def _linkage_option(state: JsonObject) -> str | None:
    """Return the link between the lenses a linkage state stands for.

    The kind of link may be reported as a number or as digits in a text.
    """
    if state.get("enabled") == "off":
        return TapoKasaLensLinkage.OFF
    return _option_of(
        _LENS_LINKAGES,
        {"enabled": "on", "linkage_type": whole_number(state.get("linkage_type"))},
    )


def _reports_linkage(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a camera reports whether its lenses are linked."""
    return isinstance(
        snapshot.get(
            catalog.LENS_LINKAGE, "dual_cam_linkage", "linkage_state", "enabled"
        ),
        str,
    )


def _sound_code(value: Any) -> str | None:
    """Return the code of an alarm sound as decimal digits, None when it is not one."""
    return None if (number := whole_number(value)) is None else str(number)


def _alarm_sounds(snapshot: TapoKasaSnapshot, source: TapoKasaQuery) -> dict[str, str]:
    """Return the sounds the alarm of a camera can play, by label, with their wire form.

    Flat settings name their sound from the siren list of the camera. A
    section codes it: the sounds the camera lists are numbered 0, then from
    3 on, a camera that lists none has the two legacy sounds, and the sounds
    recorded by the user follow under their own identifier.
    """
    if source is catalog.ALARM_CONFIG:
        return _listed(catalog.SIREN_TYPES, "siren_type_list", snapshot)
    listed = snapshot.get(
        catalog.ALERT_TYPES, "msg_alarm", "alert_type", "alert_type_list"
    )
    names = [
        name
        for name in (listed if isinstance(listed, list) else ())
        if isinstance(name, str)
    ]
    return _labelled(
        (
            *(
                (str(index + _ALARM_SOUND_SHIFT) if index else "0", name)
                for index, name in enumerate(names)
            ),
            *(() if names else _LEGACY_ALARM_SOUNDS),
            *(
                (str(item["id"]), item.get("name"))
                for item in _table_items(
                    snapshot.get(source, "msg_alarm", "usr_def_audio")
                )
            ),
        )
    )


def _alarm(snapshot: TapoKasaSnapshot) -> _AlarmSettings | None:
    """Return the alarm settings of a camera, from the first place that holds them.

    Flat settings hold them when they list the functions of the alarm, a
    section as soon as it is answered.
    """
    return next(
        (
            _AlarmSettings(
                source=source, section=section, sounds=_alarm_sounds(snapshot, source)
            )
            for source, path in _ALARM_SOURCES
            if isinstance(section := snapshot.get(source, *path), dict)
            and (path or isinstance(section.get("alarm_mode"), list))
        ),
        None,
    )


def _alarm_mode_settings(snapshot: TapoKasaSnapshot) -> _AlarmSettings | None:
    """Return the alarm settings of a camera when they tell the mode of the alarm."""
    return (
        alarm
        if (alarm := _alarm(snapshot)) is not None
        and "enabled" in alarm.section
        and isinstance(alarm.section.get("alarm_mode"), list)
        else None
    )


def _alarm_sound_settings(snapshot: TapoKasaSnapshot) -> _AlarmSettings | None:
    """Return the alarm settings of a camera when they tell the sound of the alarm.

    Flat settings name the sound and need the siren list of the camera, a
    section codes it.
    """
    return (
        alarm
        if (alarm := _alarm(snapshot)) is not None
        and alarm.sounds
        and _alarm_sound_member(alarm) in alarm.section
        else None
    )


def _alarm_sound_member(alarm: _AlarmSettings) -> str:
    """Return the member of the alarm settings that holds the sound."""
    return "siren_type" if alarm.source is catalog.ALARM_CONFIG else "alarm_type"


def _alarm_write(alarm: _AlarmSettings, changes: JsonObject) -> Any:
    """Return what the write of changes to the alarm settings of a camera carries.

    Flat settings are written member by member. A section is written whole
    with the changes, through the method of the description for current
    firmware, and through the native verb for older firmware.
    """
    if alarm.source is catalog.ALARM_CONFIG:
        return TapoKasaRequest(method="setAlarmConfig", params={"msg_alarm": changes})
    section = alarm.section | changes
    if alarm.source is catalog.ALARM_INFO:
        return TapoKasaRequest(
            method="set", params=catalog.nest(*_ALARM_SECTION, value=section)
        )
    return section


def _legacy_alarm(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether the alarm settings of a camera are written through a native verb."""
    return (
        alarm := _alarm(snapshot)
    ) is not None and alarm.source is catalog.ALARM_INFO


def _alarm_mode_option(alarm: _AlarmSettings) -> str | None:
    """Return the alarm mode the settings of a camera stand for.

    Flat settings call the sound function siren. A mode that names no known
    function stands for no option.
    """
    if alarm.section.get("enabled") == "off":
        return TapoKasaAlarmMode.OFF
    used = {
        "light" if function == "light" else "sound"
        for function in alarm.section["alarm_mode"]
        if function in ("sound", "siren", "light")
    }
    return next(
        (
            option
            for option, functions in _ALARM_FUNCTIONS.items()
            if used and set(functions) == used
        ),
        None,
    )


def _alarm_mode_changes(section: JsonObject, functions: tuple[str, ...]) -> JsonObject:
    """Return the changes to the alarm settings of a camera that select its functions.

    The sound function keeps the name the camera gives it, siren on cameras
    that have a siren. The flags some firmware keeps next to the mode follow
    it. Switching the alarm off keeps the functions it uses, or names both
    when it uses none, since the devices drop a mode that names no function.
    """
    named = section.get("alarm_mode") or ()
    sound = (
        "sound"
        if "sound" in named or ("siren" not in named and "siren_type" not in section)
        else "siren"
    )
    if not functions:
        return {"enabled": "off"} | ({} if named else {"alarm_mode": [sound, "light"]})
    return {
        "enabled": "on",
        "alarm_mode": [
            sound if function == "sound" else function for function in functions
        ],
        **{
            flag: catalog.on_off(function in functions)
            for function, flag in _ALARM_FLAGS.items()
            if flag in section
        },
    }


def _alarm_mode_choices(
    snapshot: TapoKasaSnapshot, alarm: _AlarmSettings
) -> dict[str, Any]:
    """Return the alarm modes a camera offers, each with its write.

    Current firmware that lists the functions of its alarm offers the modes
    that use them only.
    """
    supported = (
        snapshot.get(catalog.ALERT_CONFIG, "msg_alarm", "capability", "alarm_func")
        if alarm.source is catalog.ALERT_CONFIG
        else None
    )
    return {
        option: _alarm_write(alarm, _alarm_mode_changes(alarm.section, functions))
        for option, functions in _ALARM_FUNCTIONS.items()
        if not isinstance(supported, list)
        or all(function in supported for function in functions)
    }


def _alarm_sound_option(alarm: _AlarmSettings) -> str | None:
    """Return the label of the sound the alarm settings of a camera select."""
    if alarm.source is catalog.ALARM_CONFIG:
        wanted: tuple[Any, ...] = (alarm.section.get("siren_type"),)
    else:
        code = _sound_code(alarm.section.get("alarm_type"))
        wanted = (code, _ALARM_SOUND_ALIASES.get(code or ""))
    return next(
        (
            label
            for value in wanted
            if value is not None
            for label, sound in alarm.sounds.items()
            if sound == value
        ),
        None,
    )


def _alarm_sound_choices(
    _snapshot: TapoKasaSnapshot, alarm: _AlarmSettings
) -> dict[str, Any]:
    """Return the sounds the alarm of a camera can play, each with its write."""
    member = _alarm_sound_member(alarm)
    return {
        label: _alarm_write(alarm, {member: sound})
        for label, sound in alarm.sounds.items()
    }


@cache
def _time_zone_names() -> tuple[str, ...]:
    """Return the names of the time zones known here, in alphabetical order.

    The zone database is read from disk, once: the call belongs in the
    executor.
    """
    return tuple(sorted(available_timezones()))


def _time_zone_choices(
    zones: tuple[str, ...], _snapshot: TapoKasaSnapshot, zone: Any
) -> dict[str, str]:
    """Return the time zones offered to a device, each offered as it is.

    A device may report a zone unknown here, which is offered too so that
    the device shows it.
    """
    extra = (zone,) if isinstance(zone, str) and zone not in zones else ()
    return {name: name for name in (*zones, *extra)}


def _time_zone_setting(
    snapshot: TapoKasaSnapshot, name: str, zone: ZoneInfo | None
) -> JsonObject:
    """Return the settings that select a time zone.

    Devices keep the standard offset of their zone, which daylight saving
    time does not change: the offset the zone has now, less the daylight
    saving time in force. The zone of the device, when unknown here, is
    written with the offset the device reports.
    """
    if zone is None:
        return {
            "timezone": snapshot.get(catalog.TIMEZONE, "system", "basic", "timezone"),
            "zone_id": name,
        }
    now = dt_util.utcnow().astimezone(zone)
    seconds = (
        (now.utcoffset() or timedelta()) - (now.dst() or timedelta())
    ).total_seconds()
    hours, minutes = divmod(int(abs(seconds)) // 60, 60)
    sign = "-" if seconds < 0 else "+"
    return {"timezone": f"UTC{sign}{hours:02}:{minutes:02}", "zone_id": name}


# Selects of a device, each created when the device reports its setting.
SELECTS: Final = (
    TapoKasaSelectEntityDescription(
        key="reboot_time",
        translation_key="reboot_time",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.REBOOT_SCHEDULE,
        path=("timing_reboot", "reboot", "time"),
        value_fn=_reboot_option,
        choices_fn=_reboot_choices,
        method="setReboot",
        write_path=("timing_reboot", "reboot"),
    ),
    TapoKasaSelectEntityDescription(
        key="day_night_mode",
        translation_key="day_night_mode",
        entity_category=EntityCategory.CONFIG,
        query=catalog.LIGHT_FREQUENCY,
        path=("image", "common", "inf_type"),
        wire=_DAY_NIGHT_MODES,
        method="setDayNightModeConfig",
        per_lens=True,
    ),
    TapoKasaSelectEntityDescription(
        key="night_vision_mode",
        translation_key="night_vision_mode",
        entity_category=EntityCategory.CONFIG,
        query=catalog.NIGHT_VISION,
        path=("image", "switch", "night_vision_mode"),
        exists_fn=_offers_night_vision,
        wire=_NIGHT_VISION_MODES,
        choices_fn=_night_vision_choices,
        method="setNightVisionModeConfig",
        per_lens=True,
    ),
    # Setting the frequency of the first lens of a multi-lens camera sets
    # both, and the camera ignores it for the other lens.
    TapoKasaSelectEntityDescription(
        key="light_frequency",
        translation_key="light_frequency",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.LIGHT_FREQUENCY,
        path=("image", "common", "light_freq_mode"),
        wire=_LIGHT_FREQUENCIES,
        method="setLightFrequencyInfo",
    ),
    # The alarm settings are read from the first of four places that holds
    # them; the query names the one of current firmware.
    TapoKasaSelectEntityDescription(
        key="alarm_mode",
        translation_key="alarm_mode",
        entity_category=EntityCategory.CONFIG,
        query=catalog.ALERT_CONFIG,
        read_fn=_alarm_mode_settings,
        value_fn=_alarm_mode_option,
        choices_fn=_alarm_mode_choices,
        method="setAlertConfig",
        write_path=_ALARM_SECTION,
        native_fn=_legacy_alarm,
    ),
    TapoKasaSelectEntityDescription(
        key="alarm_sound",
        translation_key="alarm_sound",
        entity_category=EntityCategory.CONFIG,
        query=catalog.ALERT_CONFIG,
        read_fn=_alarm_sound_settings,
        value_fn=_alarm_sound_option,
        choices_fn=_alarm_sound_choices,
        method="setAlertConfig",
        write_path=_ALARM_SECTION,
        native_fn=_legacy_alarm,
    ),
    TapoKasaSelectEntityDescription(
        key="siren_sound",
        translation_key="siren_sound",
        entity_category=EntityCategory.CONFIG,
        query=catalog.HUB_SIREN_CONFIG,
        path=("siren_type",),
        exists_fn=partial(_lists, catalog.HUB_SIREN_TYPES, "siren_type_list"),
        choices_fn=partial(_listed, catalog.HUB_SIREN_TYPES, "siren_type_list"),
        method="setSirenConfig",
        write_path=("siren", "siren_type"),
    ),
    # The level of each detection, written apart from whether the detection
    # is enabled. The motion detection takes it both as a word and as the
    # number the word stands for.
    TapoKasaSelectEntityDescription(
        key="motion_detection_sensitivity",
        translation_key="motion_detection_sensitivity",
        entity_category=EntityCategory.CONFIG,
        query=catalog.MOTION_DETECTION,
        path=("motion_detection", "motion_det", "sensitivity"),
        value_fn=_level_of_word,
        wire=_MOTION_SENSITIVITIES,
        method="setDetectionConfig",
        write_path=("motion_detection", "motion_det"),
        per_lens=True,
    ),
    TapoKasaSelectEntityDescription(
        key="person_detection_sensitivity",
        translation_key="person_detection_sensitivity",
        entity_category=EntityCategory.CONFIG,
        query=catalog.PERSON_DETECTION,
        path=("people_detection", "detection", "sensitivity"),
        value_fn=_level_of_number,
        wire=_SENSITIVITY_NUMBERS,
        method="setPersonDetectionConfig",
        per_lens=True,
    ),
    TapoKasaSelectEntityDescription(
        key="vehicle_detection_sensitivity",
        translation_key="vehicle_detection_sensitivity",
        entity_category=EntityCategory.CONFIG,
        query=catalog.VEHICLE_DETECTION,
        path=("vehicle_detection", "detection", "sensitivity"),
        value_fn=_level_of_number,
        wire=_SENSITIVITY_NUMBERS,
        method="setVehicleDetectionConfig",
        per_lens=True,
    ),
    TapoKasaSelectEntityDescription(
        key="pet_detection_sensitivity",
        translation_key="pet_detection_sensitivity",
        entity_category=EntityCategory.CONFIG,
        query=catalog.PET_DETECTION,
        path=("pet_detection", "detection", "sensitivity"),
        value_fn=_level_of_number,
        wire=_SENSITIVITY_NUMBERS,
        method="setPetDetectionConfig",
        per_lens=True,
    ),
    TapoKasaSelectEntityDescription(
        key="baby_cry_detection_sensitivity",
        translation_key="baby_cry_detection_sensitivity",
        entity_category=EntityCategory.CONFIG,
        query=catalog.BABY_CRY_DETECTION,
        path=("sound_detection", "bcd", "sensitivity"),
        wire=_SENSITIVITY_WORDS,
        method="setBCDConfig",
    ),
    TapoKasaSelectEntityDescription(
        key="bark_detection_sensitivity",
        translation_key="bark_detection_sensitivity",
        entity_category=EntityCategory.CONFIG,
        query=catalog.BARK_DETECTION,
        path=("bark_detection", "detection", "sensitivity"),
        value_fn=_level_of_number,
        wire=_SENSITIVITY_NUMBERS,
        method="setBarkDetectionConfig",
    ),
    TapoKasaSelectEntityDescription(
        key="meow_detection_sensitivity",
        translation_key="meow_detection_sensitivity",
        entity_category=EntityCategory.CONFIG,
        query=catalog.MEOW_DETECTION,
        path=("meow_detection", "detection", "sensitivity"),
        value_fn=_level_of_number,
        wire=_SENSITIVITY_NUMBERS,
        method="setMeowDetectionConfig",
    ),
    TapoKasaSelectEntityDescription(
        key="glass_break_detection_sensitivity",
        translation_key="glass_break_detection_sensitivity",
        entity_category=EntityCategory.CONFIG,
        query=catalog.GLASS_DETECTION,
        path=("glass_detection", "detection", "sensitivity"),
        value_fn=_level_of_number,
        wire=_SENSITIVITY_NUMBERS,
        method="setGlassDetectionConfig",
    ),
    # Models that do not announce tamper detection answer its read too.
    TapoKasaSelectEntityDescription(
        key="tamper_detection_sensitivity",
        translation_key="tamper_detection_sensitivity",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.TAMPER_DETECTION,
        path=("tamper_detection", "tamper_det", "sensitivity"),
        wire=_SENSITIVITY_WORDS,
        method="setTamperDetectionConfig",
        per_lens=True,
    ),
    # Going to a preset, patrolling and playing a message act at once and
    # change nothing the device reports.
    TapoKasaSelectEntityDescription(
        key="preset",
        translation_key="preset",
        query=catalog.PRESETS,
        path=("preset", "preset"),
        value_fn=_no_option,
        choices_fn=_preset_choices,
        available_fn=_presets_usable,
        method="motorMoveToPreset",
        write_path=("preset", "goto_preset", "id"),
        refresh=False,
    ),
    TapoKasaSelectEntityDescription(
        key="patrol",
        translation_key="patrol",
        query=catalog.PRESETS,
        path=("preset", "preset"),
        value_fn=_no_option,
        wire=_PATROLS,
        available_fn=privacy_off,
        method="cruiseMove",
        write_path=("motor", "cruise", "coord"),
        refresh=False,
    ),
    TapoKasaSelectEntityDescription(
        key="spotlight_duration",
        translation_key="spotlight_duration",
        entity_category=EntityCategory.CONFIG,
        query=catalog.WHITE_LAMP_CONFIG,
        path=("image", "switch", "wtl_force_time"),
        exists_fn=_has_white_lamp,
        wire=_WHITE_LAMP_DURATIONS,
        method="setWhitelampConfig",
        per_lens=True,
    ),
    TapoKasaSelectEntityDescription(
        key="quick_response",
        translation_key="quick_response",
        query=catalog.QUICK_RESPONSES,
        read_fn=_quick_responses,
        value_fn=_no_option,
        choices_fn=_quick_response_choices,
        method="playQuickResp",
        write_path=("quick_response", "play_quick_resp_audio"),
        encode_fn=_quick_response_play,
        refresh=False,
    ),
    TapoKasaSelectEntityDescription(
        key="lens_linkage",
        translation_key="lens_linkage",
        entity_category=EntityCategory.CONFIG,
        query=catalog.LENS_LINKAGE,
        path=("dual_cam_linkage", "linkage_state"),
        exists_fn=_reports_linkage,
        value_fn=_linkage_option,
        wire=_LENS_LINKAGES,
        method="setDualCamLinkage",
    ),
    # A chime plays a ringtone of its own for each paired doorbell. The
    # settings of each doorbell are written with its MAC address.
    TapoKasaSelectEntityDescription(
        key="doorbell_ringtone",
        translation_key="doorbell_ringtone",
        entity_category=EntityCategory.CONFIG,
        query=catalog.CHIME_ALARMS,
        path=(MEMBER, "type"),
        members_fn=chime_doorbells,
        exists_fn=partial(_lists, catalog.CHIME_ALARM_TYPES, "alarm_type_list"),
        choices_fn=partial(_listed, catalog.CHIME_ALARM_TYPES, "alarm_type_list"),
        method="set_chime_alarm_configure",
        write_path=("type",),
        member_key="mac",
    ),
)

# Time zone of a device. The zones offered are those known here, given when
# the platform is set up, as reading them takes the executor.
TIME_ZONE: Final = TapoKasaSelectEntityDescription(
    key="time_zone",
    translation_key="time_zone",
    entity_category=EntityCategory.CONFIG,
    entity_registry_enabled_default=False,
    query=catalog.TIMEZONE,
    path=("system", "basic", "zone_id"),
    method="setTimezone",
    write_path=("system", "basic"),
)

# Parameters of the actions of other entities, each created when the device
# has these actions: the tone of the ring a chime plays on demand.
PARAMETERS: Final = (
    TapoKasaBaseSelectEntityDescription(
        key=TapoKasaParameter.RING_TONE,
        translation_key="ring_tone",
        entity_category=EntityCategory.CONFIG,
        query=catalog.CHIME_ALARMS,
        exists_fn=partial(_lists, catalog.CHIME_ALARM_TYPES, "alarm_type_list"),
        choices_fn=partial(_listed, catalog.CHIME_ALARM_TYPES, "alarm_type_list"),
    ),
)


class TapoKasaBaseSelect(TapoKasaEntity, SelectEntity):
    """Select showing one setting of a device among the options it offers."""

    entity_description: TapoKasaBaseSelectEntityDescription

    # Option -> what its write carries, as last read from the device.
    _choices: Mapping[str, Any]

    @property
    @override
    def available(self) -> bool:
        """Return False when the setting is out of reach or cannot be used now."""
        return super().available and (
            (usable := self.entity_description.available_fn) is None
            or usable(self.coordinator.data)
        )

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read the options the device offers and the one it uses."""
        self._apply_options(snapshot)
        self._attr_current_option = (
            None if (option := self._value(snapshot)) is None else str(option)
        )

    def _apply_options(self, snapshot: TapoKasaSnapshot) -> None:
        """Read the options the device offers."""
        self._choices = self.entity_description.choices(snapshot, self.member)
        self._attr_options = list(map(str, self._choices))


class TapoKasaSelect(TapoKasaWriteEntity, TapoKasaBaseSelect):
    """Select showing and writing one setting of a device."""

    entity_description: TapoKasaSelectEntityDescription

    @override
    async def async_select_option(self, option: str) -> None:
        """Write the option picked."""
        description = self.entity_description
        await self._async_send(
            description.option_request(
                self._choices[option],
                self.member,
                main_lens(self.coordinator.device.lenses),
            ),
            native=description.is_native(self.coordinator.data),
            refresh=description.refresh,
            refresh_delay=description.refresh_delay,
        )


class TapoKasaTimeZoneSelect(TapoKasaSelect):
    """Select of the time zone of a device, written with the offset it has now."""

    @override
    async def async_select_option(self, option: str) -> None:
        """Write a time zone with its standard offset."""
        await self._async_set(
            _time_zone_setting(
                self.coordinator.data, option, await dt_util.async_get_time_zone(option)
            )
        )


class TapoKasaParameterSelect(
    TapoKasaParameterEntity, TapoKasaBaseSelect, RestoreEntity
):
    """Select keeping a parameter of the actions of other entities."""

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the option set by the user, when the device still offers it."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None and (
            last.state in self._choices
        ):
            self._attr_current_option = last.state
            self._async_keep(last.state)

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read the options the device offers, keeping the one set by the user."""
        self._apply_options(snapshot)

    @override
    async def async_select_option(self, option: str) -> None:
        """Keep the option picked."""
        self._attr_current_option = option
        self._async_keep(option)
        self.async_write_ha_state()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the selects of a device and of the cameras paired with it."""
    zones = await hass.async_add_executor_job(_time_zone_names)
    async_track_entities(entry, async_add_entities, TapoKasaSelect, SELECTS)
    async_track_entities(
        entry,
        async_add_entities,
        TapoKasaTimeZoneSelect,
        (replace(TIME_ZONE, choices_fn=partial(_time_zone_choices, zones)),),
    )
    async_track_entities(entry, async_add_entities, TapoKasaParameterSelect, PARAMETERS)
