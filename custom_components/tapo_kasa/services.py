"""Actions of the Tapo / Kasa integration.

The actions act on the device behind a camera entity: saving the current
position of the pan and tilt motor as a preset, deleting a preset, and
writing the recording schedule of the memory card. They are registered once,
when the integration is set up, as entity actions of the camera platform of
the integration, and a camera entity carries them out through the methods
this module names. A device can have several camera entities, one per
stream, so an action that targets a device, an area or several cameras of
one device is carried out once per device, by one of its cameras.

Each action is checked in two stages. The schema of the action checks the
shape of the data, as Home Assistant does before any entity is involved.
The request builders of this module then check what the shape cannot tell,
against the latest snapshot of the device: whether the device has presets
or a recording schedule at all, which preset a name designates, and whether
the time ranges of a day are whole minutes, in order and apart. A failed
check raises a translated ServiceValidationError, before anything is sent;
a device that refuses the request raises the translated HomeAssistantError
of the entity layer.

The recording schedule of a camera is a weekly plan. Each day holds a list
of time ranges, each recording either continuously or on motion, and the
time outside the ranges is not recorded. The camera keeps each day as the
text of a JSON list of "HHMM-HHMM:mode" items, the end of the day being
written 2400, and expects the whole week in a write that changes a day: the
days an action leaves out are read from the camera just before and written
back as they are, so that a change made meanwhile in the Tapo app is kept.
"""

import asyncio
from collections.abc import Mapping, Sequence
from datetime import time
from enum import StrEnum
from functools import partial
from itertools import pairwise
from json import dumps
from typing import Any, Final

import probatio

from homeassistant.const import ATTR_NAME, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.service import async_register_batched_platform_entity_service

from .client import TapoKasaRequest, TapoKasaSnapshot, catalog
from .const import DOMAIN
from .coordinator import TapoKasaCoordinator
from .entity import TapoKasaEntity, async_execute, presets

# Names of the actions.
SERVICE_SAVE_PRESET: Final = "save_preset"
SERVICE_DELETE_PRESET: Final = "delete_preset"
SERVICE_SET_RECORD_PLAN: Final = "set_record_plan"

# Field of the delete_preset action that designates the preset, by its
# identifier or by its name.
ATTR_PRESET: Final = "preset"

# Field of the set_record_plan action that switches recording on or off.
ATTR_ENABLED: Final = "enabled"

# Fields of a time range of the recording schedule.
ATTR_START: Final = "start"
ATTR_END: Final = "end"
ATTR_MODE: Final = "mode"

# Days of the recording schedule, which are both the fields of the action
# and the keys of the schedule on the wire.
WEEKDAYS: Final = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)


class TapoKasaRecordMode(StrEnum):
    """What a camera records during a time range of its schedule."""

    CONTINUOUS = "continuous"
    MOTION = "motion"


# Digit by which the wire spells each recording mode.
_RECORD_MODE_CODES: Final = {
    TapoKasaRecordMode.CONTINUOUS: 1,
    TapoKasaRecordMode.MOTION: 2,
}

# Minutes in a day: the end of the last range of a day, which the wire writes
# 2400 and the action takes as 00:00, since a range never ends before it
# starts.
_DAY_MINUTES: Final = 24 * 60

# Path of the recording schedule inside its read and its write.
_RECORD_PLAN: Final = ("record_plan", "chn1_channel")

# Path of a new preset inside its write. The method name keeps the spelling
# of the firmware.
_SAVE_PRESET: Final = ("preset", "set_preset")
_SAVE_PRESET_METHOD: Final = "addMotorPostion"

# Path of the identifiers of the presets to delete inside the write.
_DELETE_PRESET: Final = ("preset", "remove_preset", "id")

# Schema of the save_preset action: the name of the new preset.
SAVE_PRESET_SCHEMA: Final = cv.make_entity_service_schema(
    {
        probatio.Required(ATTR_NAME): probatio.All(
            cv.string, probatio.Strip, probatio.Length(min=1)
        )
    }
)

# Schema of the delete_preset action: the identifier or the name of a preset.
DELETE_PRESET_SCHEMA: Final = cv.make_entity_service_schema(
    {
        probatio.Required(ATTR_PRESET): probatio.All(
            cv.string, probatio.Strip, probatio.Length(min=1)
        )
    }
)

# Schema of a time range of the recording schedule.
_RECORD_RANGE_SCHEMA: Final = probatio.Schema(
    {
        probatio.Required(ATTR_START): cv.time,
        probatio.Required(ATTR_END): cv.time,
        probatio.Required(ATTR_MODE): probatio.Coerce(TapoKasaRecordMode),
    }
)

# Schema of the set_record_plan action: the switch, and the time ranges of
# each day to change, an empty list clearing a day.
SET_RECORD_PLAN_SCHEMA: Final = cv.make_entity_service_schema(
    {
        probatio.Required(ATTR_ENABLED): cv.boolean,
        **dict.fromkeys(
            map(probatio.Optional, WEEKDAYS),
            probatio.All(probatio.EnsureList(), [_RECORD_RANGE_SCHEMA]),
        ),
    }
)


def _invalid(key: str, **placeholders: str) -> ServiceValidationError:
    """Return the translated error of an action whose data cannot be used."""
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def save_preset_request(snapshot: TapoKasaSnapshot, name: str) -> TapoKasaRequest:
    """Return the request that saves the current motor position as a preset.

    A name made of digits only is refused: delete_preset takes such a text
    for the identifier of a preset, so the preset could not be deleted by
    its name.
    """
    if snapshot.get(catalog.PRESETS) is None:
        raise _invalid("service_presets_unsupported")
    if name.isascii() and name.isdigit():
        raise _invalid("service_preset_name_digits", name=name)
    return catalog.write_request(
        _SAVE_PRESET_METHOD, *_SAVE_PRESET, value={"name": name, "save_ptz": "1"}
    )


def delete_preset_request(snapshot: TapoKasaSnapshot, preset: str) -> TapoKasaRequest:
    """Return the request that deletes a preset, given by identifier or by name.

    An identifier takes precedence over a name. A name that several presets
    share designates none of them.
    """
    if snapshot.get(catalog.PRESETS) is None:
        raise _invalid("service_presets_unsupported")
    identifiers = (
        [preset]
        if preset in (saved := presets(snapshot))
        else [identifier for identifier, name in saved.items() if name == preset]
    )
    if len(identifiers) != 1:
        raise _invalid(
            "service_preset_ambiguous" if identifiers else "service_preset_unknown",
            preset=preset,
        )
    return catalog.write_request("deletePreset", *_DELETE_PRESET, value=identifiers)


def _minutes(moment: time) -> int:
    """Return the minutes from the start of the day to a time."""
    return moment.hour * 60 + moment.minute


def _span(record_range: Mapping[str, Any]) -> tuple[int, int, TapoKasaRecordMode]:
    """Return a time range as its first and last minute of the day and its mode.

    The schedule counts in whole minutes, and an end at 00:00 stands for the
    end of the day.
    """
    start: time = record_range[ATTR_START]
    end: time = record_range[ATTR_END]
    if any(moment.second or moment.microsecond for moment in (start, end)):
        raise _invalid("service_record_range_minutes", range=f"{start}-{end}")
    if (last := _minutes(end) or _DAY_MINUTES) <= (first := _minutes(start)):
        raise _invalid("service_record_range_order", range=_range_text(first, last))
    return first, last, record_range[ATTR_MODE]


def _clock(minutes: int, separator: str = "") -> str:
    """Return a minute of the day as hours and minutes, HHMM as the wire writes it."""
    return f"{minutes // 60:02}{separator}{minutes % 60:02}"


def _range_text(first: int, last: int) -> str:
    """Return a time range as the errors show it, HH:MM-HH:MM."""
    return f"{_clock(first, ':')}-{_clock(last, ':')}"


def _day_schedule(ranges: Sequence[Mapping[str, Any]]) -> str:
    """Return the schedule of one day as the camera keeps it.

    The ranges are written in the order of the day, and may touch but not
    overlap.
    """
    spans = sorted(map(_span, ranges))
    for (_, previous_end, _), (start, end, _) in pairwise(spans):
        if start < previous_end:
            raise _invalid(
                "service_record_range_overlap", range=_range_text(start, end)
            )
    return dumps(
        [
            f"{_clock(start)}-{_clock(end)}:{_RECORD_MODE_CODES[mode]}"
            for start, end, mode in spans
        ],
        separators=(",", ":"),
    )


async def async_record_plan_request(
    coordinator: TapoKasaCoordinator,
    enabled: bool,
    days: Mapping[str, Sequence[Mapping[str, Any]]],
) -> TapoKasaRequest:
    """Return the request that writes the recording schedule of a camera.

    Without any day, only the switch is written. Otherwise the camera is
    written the whole week: the days given, and the others as the camera
    reports them when asked just before the write, since the latest
    snapshot can be minutes old. The days given are checked before the
    camera is asked anything.
    """
    if not isinstance(coordinator.data.get(catalog.RECORD_PLAN, *_RECORD_PLAN), dict):
        raise _invalid("service_record_plan_unsupported")
    plan = {"enabled": catalog.on_off(enabled)} | {
        day: _day_schedule(ranges) for day, ranges in days.items()
    }
    if days and (kept := [day for day in WEEKDAYS if day not in days]):
        current = TapoKasaSnapshot(
            info=coordinator.data.info,
            values={
                catalog.RECORD_PLAN.key: await async_execute(
                    coordinator,
                    coordinator.device.async_call(
                        catalog.RECORD_PLAN.method, catalog.RECORD_PLAN.params
                    ),
                )
            },
        ).get(catalog.RECORD_PLAN, *_RECORD_PLAN)
        plan |= {
            day: schedule
            for day in kept
            if isinstance(current, dict)
            and isinstance(schedule := current.get(day), str)
        }
    return catalog.write_request("setRecordPlan", *_RECORD_PLAN, value=plan)


async def _async_carry_out(
    method: str, entities: list[Entity], call: ServiceCall
) -> None:
    """Carry out an action once for each device among the cameras it targets.

    Every camera of a device acts on the whole device, so each device is
    reached through a single one of its cameras. Each camera waits for its
    turn among the writes of its platform, and the first failure is raised
    once every device is done.
    """
    cameras = {
        entity.coordinator: entity
        for entity in entities
        if isinstance(entity, TapoKasaEntity)
    }
    for outcome in await asyncio.gather(
        *(
            camera.async_request_call(getattr(camera, method)(**call.data))
            for camera in cameras.values()
        ),
        return_exceptions=True,
    ):
        if isinstance(outcome, BaseException):
            raise outcome


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration on its camera entities."""
    for service, schema, method in (
        (SERVICE_SAVE_PRESET, SAVE_PRESET_SCHEMA, "async_save_preset"),
        (SERVICE_DELETE_PRESET, DELETE_PRESET_SCHEMA, "async_delete_preset"),
        (SERVICE_SET_RECORD_PLAN, SET_RECORD_PLAN_SCHEMA, "async_set_record_plan"),
    ):
        async_register_batched_platform_entity_service(
            hass,
            DOMAIN,
            service,
            entity_domain=Platform.CAMERA,
            func=partial(_async_carry_out, method),
            schema=schema,
        )
