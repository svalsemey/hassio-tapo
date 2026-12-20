"""Button platform of the Tapo / Kasa integration.

A button sends one request to a device when it is pressed: a restart, the
format of the memory card, a step of the pan and tilt motor in one of four
directions, the calibration of that motor, or a ring of a chime. Its
description names the read whose answer tells that the device can do it, the
method of the request and the value the request carries, written under its
path the way the other platforms write a setting.

A button has no state of its own beyond the time of its last press, and the
device is only read again after a press that changes a value another entity
shows, such as the use of the memory card after a format. A button is
unavailable while the device cannot do what it asks for: the format while no
card is inserted, the moves of the motor while privacy mode masks the lens.

A restart takes the device down as it handles the request, so the request is
sent once and never again: a device that stops answering is taken as
restarting, and the next refresh logs in afresh.

Some presses take parameters the user sets on entities of other platforms of
the same device, which keep them without sending anything: the step of a
move of the pan and tilt motor, and the tone, volume and duration of the
ring a chime plays on demand. A press reads them from the coordinator of the
device, where these entities keep them. A parameter whose entity is disabled
or holds no value falls back on its default: the default step for the moves
and, for the ring, the setting the chime stores for the first paired
doorbell that reports a complete ringtone, since the chime plays a ringtone
on demand without naming any doorbell.

The buttons are the same for a device reached directly and for a camera
paired with a hub, except for the restart and the format, which only the
device reached directly offers.

The clock button stands apart: it sets the clock of a mains powered camera
or doorbell to the time of Home Assistant through ONVIF, the only channel on
which these devices take a time, so it only exists for an entry that has the
camera account. A refusal of that account is reported as such, since the
account of the control channel is not the one at fault.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
import logging
from typing import Any, Final, override

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import (
    JsonObject,
    TapoKasaAuthError,
    TapoKasaError,
    TapoKasaOnvifClient,
    TapoKasaProtocol,
    TapoKasaRequest,
    TapoKasaRetryableError,
    TapoKasaSnapshot,
    TapoKasaTimeoutError,
    catalog,
)
from .clock import async_set_clock
from .const import DEFAULT_MOVE_STEP, DOMAIN, TapoKasaParameter
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator, error_translation
from .entity import (
    TapoKasaEntity,
    TapoKasaEntityDescription,
    TapoKasaWriteEntity,
    TapoKasaWriteEntityDescription,
    async_execute,
    async_track_entities,
    chime_doorbells,
    is_root,
    privacy_off,
)

_LOGGER = logging.getLogger(__name__)

# Presses go through the single connection of a device and move its motor or
# restart it, one at a time.
PARALLEL_UPDATES = 1

# Path of the presets of a pan and tilt camera inside their read, which only
# such a camera answers.
_PRESET_LIST: Final = ("preset", "preset")

# Parameters of the actions of a device, as the user set them, by parameter.
type _Parameters = Mapping[TapoKasaParameter, int | str]


@dataclass(frozen=True, kw_only=True)
class TapoKasaButtonEntityDescription(
    TapoKasaWriteEntityDescription, ButtonEntityDescription
):
    """Describe a button and the request its press sends.

    A press writes press_value under the write path, in the form encode_fn
    gives it, unless params_fn is given: it then builds the whole parameters
    of the method from the latest snapshot and from the parameters the user
    set, a parameter without a value left out. With restarts, the request takes the device down: it is sent
    once and a device that stops answering is taken as restarting.

    The button is unavailable while available_fn, when given, tells that the
    device cannot do what the button asks for. The device is only read again
    after a press with refresh.
    """

    press_value: Any = None
    params_fn: Callable[[TapoKasaSnapshot, _Parameters], JsonObject | None] | None = (
        None
    )
    available_fn: Callable[[TapoKasaSnapshot], bool] | None = None
    restarts: bool = False
    refresh: bool = False

    def press_request(
        self, snapshot: TapoKasaSnapshot, parameters: _Parameters
    ) -> TapoKasaRequest:
        """Return the request a press sends, with the parameters the user set."""
        if self.params_fn is None:
            return self.request(self.press_value)
        return TapoKasaRequest(
            method=self.method, params=self.params_fn(snapshot, parameters)
        )


def _card_inserted(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a memory card sits in the slot, formatted or not.

    The device lists its disks, each wrapped in an object of its own, and
    reports the one of an empty slot offline.
    """
    disks = snapshot.get(catalog.STORAGE, "harddisk_manage", "hd_info")
    return any(
        isinstance(disk, dict) and disk.get("status") != "offline"
        for item in (disks if isinstance(disks, list) else ())
        if isinstance(item, dict)
        for disk in item.values()
    )


def _move(
    direction: tuple[int, int], _snapshot: TapoKasaSnapshot, parameters: _Parameters
) -> JsonObject:
    """Return the parameters that move the motor one step in a direction.

    Both coordinates are texts holding whole numbers: a positive one pans
    right or tilts up, a negative one pans left or tilts down.
    """
    step = int(parameters.get(TapoKasaParameter.MOVE_STEP, DEFAULT_MOVE_STEP))
    x, y = direction
    return catalog.nest(
        "motor", "move", value={"x_coord": str(x * step), "y_coord": str(y * step)}
    )


def _ringtone(snapshot: TapoKasaSnapshot) -> JsonObject | None:
    """Return the parameters that play the ringtone of the first paired doorbell.

    Doorbells come in the order of the pair list of the chime, and the first
    one whose ringtone settings are complete is played: its type and volume
    as texts, its duration in seconds as a number.
    """
    alarms = snapshot.get(catalog.CHIME_ALARMS) or {}
    return next(
        (
            {
                "alarm_duration": duration,
                "alarm_type": kind,
                "alarm_volume": str(volume),
            }
            for mac in chime_doorbells(snapshot)
            if isinstance(settings := alarms[mac], dict)
            and isinstance(kind := settings.get("type"), str)
            and (
                isinstance(volume := settings.get("volume"), str) or type(volume) is int
            )
            and type(duration := settings.get("duration")) is int
        ),
        None,
    )


def _has_ringtone(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a chime reports a ringtone it can play."""
    return _ringtone(snapshot) is not None


# Parameters of the ring a chime plays on demand, each with the member of the
# request that carries it and the form the chime expects it in.
_RING_MEMBERS: Final = (
    (TapoKasaParameter.RING_TONE, "alarm_type", str),
    (TapoKasaParameter.RING_VOLUME, "alarm_volume", str),
    (TapoKasaParameter.RING_DURATION, "alarm_duration", int),
)


def _ring(snapshot: TapoKasaSnapshot, parameters: _Parameters) -> JsonObject | None:
    """Return the parameters that play a ring with the tone, volume and duration set.

    A parameter without a value keeps the setting the chime stores for its
    first paired doorbell.
    """
    return (
        None
        if (ringtone := _ringtone(snapshot)) is None
        else ringtone
        | {
            member: encode(value)
            for parameter, member, encode in _RING_MEMBERS
            if (value := parameters.get(parameter)) is not None
        }
    )


# Buttons of a device, each created when the device answers the read that
# tells it can do what the button asks for.
BUTTONS: Final = (
    TapoKasaButtonEntityDescription(
        key="restart",
        device_class=ButtonDeviceClass.RESTART,
        entity_category=EntityCategory.CONFIG,
        query=catalog.DEVICE_INFO,
        path=("device_info", "basic_info"),
        exists_fn=is_root,
        method="rebootDevice",
        write_path=("system", "reboot"),
        press_value="null",
        restarts=True,
    ),
    # A chime restarts after the delay it is given, in seconds. No device
    # answers both this read and the one above, hence the shared key.
    TapoKasaButtonEntityDescription(
        key="restart",
        device_class=ButtonDeviceClass.RESTART,
        entity_category=EntityCategory.CONFIG,
        query=catalog.CHIME_INFO,
        method="device_reboot",
        write_path=("delay",),
        press_value=1,
        restarts=True,
    ),
    # The format changes the use of the card, which the device is read again
    # for.
    TapoKasaButtonEntityDescription(
        key="format_sd_card",
        translation_key="format_sd_card",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.STORAGE,
        path=("harddisk_manage", "hd_info"),
        component="sdCard",
        exists_fn=is_root,
        available_fn=_card_inserted,
        method="formatSdCard",
        write_path=("harddisk_manage", "format_hd"),
        press_value="1",
        refresh=True,
    ),
    TapoKasaButtonEntityDescription(
        key="ptz_calibrate",
        translation_key="ptz_calibrate",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.PRESETS,
        path=_PRESET_LIST,
        available_fn=privacy_off,
        method="manualCalibrate",
        write_path=("motor", "manual_cali"),
        press_value="",
    ),
    *(
        TapoKasaButtonEntityDescription(
            key=key,
            translation_key=key,
            query=catalog.PRESETS,
            path=_PRESET_LIST,
            available_fn=privacy_off,
            method="motorMove",
            params_fn=partial(_move, direction),
        )
        for key, direction in (
            ("pan_left", (-1, 0)),
            ("pan_right", (1, 0)),
            ("tilt_up", (0, 1)),
            ("tilt_down", (0, -1)),
        )
    ),
    TapoKasaButtonEntityDescription(
        key="play_chime",
        translation_key="play_chime",
        query=catalog.CHIME_ALARMS,
        exists_fn=_has_ringtone,
        available_fn=_has_ringtone,
        method="play_alarm",
        params_fn=_ring,
    ),
)


@dataclass(frozen=True, kw_only=True)
class TapoKasaClockButtonEntityDescription(
    TapoKasaEntityDescription, ButtonEntityDescription
):
    """Describe the button that sets the clock of a device through ONVIF."""


# Clock of the device reached directly, which follows the clock read. It is
# only added for an entry with ONVIF access, and is disabled by default since
# the time_sync option keeps the clock in step by itself.
CLOCK_BUTTONS: Final = (
    TapoKasaClockButtonEntityDescription(
        key="sync_clock",
        translation_key="sync_clock",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.CLOCK,
        exists_fn=is_root,
    ),
)


async def _async_restart(protocol: TapoKasaProtocol, request: TapoKasaRequest) -> None:
    """Send a request that restarts a device reached directly.

    The device may go down before it answers, and a request sent again would
    restart it twice or fail against a device that is starting: a device
    that stops answering is taken as restarting. A session the device
    refused is the only failure sent again, once, since the device then did
    nothing. The session is forgotten in the end, as the device forgets it
    when it restarts.
    """
    try:
        try:
            await protocol.async_call(request.method, request.params, retries=0)
        except TapoKasaRetryableError:
            await protocol.async_call(request.method, request.params, retries=0)
    except TapoKasaTimeoutError:
        _LOGGER.debug("Restart requested, the device stopped answering")
    protocol.reset()


class TapoKasaButton(TapoKasaWriteEntity, ButtonEntity):
    """Button sending one request to a device."""

    entity_description: TapoKasaButtonEntityDescription

    @property
    @override
    def available(self) -> bool:
        """Return False while the device cannot do what the button asks for."""
        return super().available and (
            (available_fn := self.entity_description.available_fn) is None
            or available_fn(self.coordinator.data)
        )

    @override
    async def async_press(self) -> None:
        """Send the request of the button, then read the device again if needed."""
        description = self.entity_description
        request = description.press_request(
            self.coordinator.data, self.coordinator.parameters
        )
        if description.restarts:
            await async_execute(
                self.coordinator,
                _async_restart(self.coordinator.device.protocol, request),
            )
            return
        await self._async_send(
            request,
            native=description.native,
            refresh=description.refresh,
            refresh_delay=description.refresh_delay,
        )


class TapoKasaClockButton(TapoKasaEntity, ButtonEntity):
    """Button setting the clock of a device to the time of Home Assistant."""

    entity_description: TapoKasaClockButtonEntityDescription

    def __init__(
        self,
        coordinator: TapoKasaCoordinator,
        description: TapoKasaClockButtonEntityDescription,
        member: str | None = None,
        *,
        onvif: Callable[[], TapoKasaOnvifClient],
    ) -> None:
        """Initialize the button with what creates an ONVIF client of the device."""
        super().__init__(coordinator, description, member)
        self._onvif = onvif

    @override
    async def async_press(self) -> None:
        """Set the clock of the device, then read the device again."""
        try:
            await async_set_clock(self._onvif())
        except TapoKasaAuthError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="camera_account_refused"
            ) from err
        except TapoKasaError as err:
            raise HomeAssistantError(**error_translation(err)) from err
        await self.coordinator.async_request_refresh()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons of a device and of the cameras paired with it."""
    async_track_entities(entry, async_add_entities, TapoKasaButton, BUTTONS)
    if (onvif := entry.runtime_data.onvif) is not None:
        async_track_entities(
            entry,
            async_add_entities,
            partial(TapoKasaClockButton, onvif=onvif),
            CLOCK_BUTTONS,
        )
