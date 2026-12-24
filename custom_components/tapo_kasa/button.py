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
Formatting the memory card also deletes the converted recordings and
thumbnails Home Assistant cached for the entry, so that nothing erased is
served any more.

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
device reached directly offers. A sub-GHz device paired with a hub restarts
through the hub, which stays up, so that request is relayed like any other.

The clock buttons stand apart. A mains powered camera or doorbell takes a
time through ONVIF only, so its button only exists for an entry that has the
camera account; a refusal of that account is reported as such, since the
account of the control channel is not the one at fault. A SMART hub takes
the time through its control channel, then is read again.

The pairing buttons act on a hub. Pairing makes the hub search for devices
in pairing mode for about half a minute, then pair those it found, which
then appear with their entities without a reload. The press starts the
search, so that a hub that does not start it fails the press with its
error. The rest runs as a background task of the config entry rather than
within the press, which would hold every other button of the entry
meanwhile: its outcome is logged, and a press while it runs is refused.
Unpairing makes the hub forget the sub-GHz device the button belongs to,
whose device is removed once the hub no longer lists it. A device the hub
already forgot, which the latest complete child list misses, is reported as
no longer paired instead of being unpaired again.
"""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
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
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import (
    DEFAULT_TIMEOUT,
    HUB_KINDS,
    JsonObject,
    TapoKasaAuthError,
    TapoKasaError,
    TapoKasaOnvifClient,
    TapoKasaPriority,
    TapoKasaProtocol,
    TapoKasaRequest,
    TapoKasaRetryableError,
    TapoKasaSnapshot,
    TapoKasaTimeoutError,
    catalog,
)
from .clock import async_set_clock, async_set_hub_clock
from .const import DEFAULT_MOVE_STEP, DOMAIN, TapoKasaParameter
from .coordinator import (
    MEMORY_CARDS,
    TapoKasaConfigEntry,
    TapoKasaCoordinator,
    card_inserted,
    error_translation,
    translation,
)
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
from .media_view import async_remove_recordings

_LOGGER = logging.getLogger(__name__)

# Presses go through the single connection of a device and start what it does
# one at a time, such as a restart, a move of its motor or the search of a hub
# for devices to pair, so they run one after the other.
PARALLEL_UPDATES = 1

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
    set, a parameter without a value left out.

    With restarts, the request takes the device down: it is sent once and a
    device that stops answering is taken as restarting. With
    erases_recordings, the press erases the recordings of the memory card,
    whose copies cached by Home Assistant are deleted once the device took
    the request.

    The device is only read again after a press with refresh.
    """

    press_value: Any = None
    params_fn: Callable[[TapoKasaSnapshot, _Parameters], JsonObject | None] | None = (
        None
    )
    restarts: bool = False
    erases_recordings: bool = False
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
    return next(
        filter(
            None,
            map(partial(catalog.chime_ringtone, snapshot), chime_doorbells(snapshot)),
        ),
        None,
    )


def _has_ringtone(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a chime reports a ringtone it can play."""
    return _ringtone(snapshot) is not None


# Parameters of the ring a chime plays on demand, each with the member of the
# request that carries it and the form the chime expects it in.
_RING_MEMBERS: Final = (
    (TapoKasaParameter.RING_TONE, catalog.ALARM_TYPE, str),
    (TapoKasaParameter.RING_VOLUME, catalog.ALARM_VOLUME, str),
    (TapoKasaParameter.RING_DURATION, catalog.ALARM_DURATION, int),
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


# Restart of a SMART hub or chime, which waits the delay it is given, one
# second, before it restarts.
_SMART_RESTART: Final = TapoKasaButtonEntityDescription(
    key="restart",
    device_class=ButtonDeviceClass.RESTART,
    entity_category=EntityCategory.CONFIG,
    query=catalog.SMART_INFO,
    method=catalog.SMART_REBOOT,
    write_path=("delay",),
    press_value=1,
    restarts=True,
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
    # No device answers both the read of a SMART hub or chime and the one
    # above, hence the shared key.
    _SMART_RESTART,
    # A sub-GHz device paired with a hub restarts through the hub, which
    # stays up and relays the request like any other write. No capture shows
    # one taking the request, hence disabled by default; no device is both
    # listed by a hub and reached directly, hence the shared key.
    replace(
        _SMART_RESTART,
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        restarts=False,
    ),
    # The format changes the use of the card, which the device is read again
    # for.
    TapoKasaButtonEntityDescription(
        key="format_sd_card",
        translation_key="format_sd_card",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.STORAGE,
        path=MEMORY_CARDS,
        component="sdCard",
        exists_fn=is_root,
        available_fn=card_inserted,
        method="formatSdCard",
        write_path=("harddisk_manage", "format_hd"),
        press_value="1",
        erases_recordings=True,
        refresh=True,
    ),
    TapoKasaButtonEntityDescription(
        key="ptz_calibrate",
        translation_key="ptz_calibrate",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.PRESETS,
        path=catalog.PRESET_LIST,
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
            path=catalog.PRESET_LIST,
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
        method=catalog.PLAY_ALARM,
        params_fn=_ring,
    ),
)


@dataclass(frozen=True, kw_only=True)
class TapoKasaActionButtonEntityDescription(
    TapoKasaEntityDescription, ButtonEntityDescription
):
    """Describe a button whose press is the action of its entity class.

    The read of the description only tells that the device can do it.
    """


# Clock of a camera reached directly, which follows the clock read. It is
# only added for an entry with ONVIF access, and is disabled by default since
# the time_sync option keeps the clock in step by itself.
CLOCK_BUTTONS: Final = (
    TapoKasaActionButtonEntityDescription(
        key="sync_clock",
        translation_key="sync_clock",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.CLOCK,
        exists_fn=is_root,
    ),
)

# Clock of a SMART hub, which follows the clock read, disabled by default for
# the same reason.
HUB_CLOCK_BUTTONS: Final = (
    TapoKasaActionButtonEntityDescription(
        key="sync_clock",
        translation_key="sync_clock",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.SMART_TIME,
        kinds=HUB_KINDS,
        component=catalog.TIME_COMPONENT,
    ),
)

# Pairing of new devices with a hub, in either vocabulary, each telling it
# can pair by the component of the quick setup of its children.
PAIR_BUTTONS: Final = (
    TapoKasaActionButtonEntityDescription(
        key="pair",
        translation_key="pair",
        entity_category=EntityCategory.CONFIG,
        query=catalog.SMART_INFO,
        kinds=HUB_KINDS,
        component=catalog.SMART_QUICK_SETUP_COMPONENT,
    ),
    TapoKasaActionButtonEntityDescription(
        key="pair",
        translation_key="pair",
        entity_category=EntityCategory.CONFIG,
        query=catalog.DEVICE_INFO,
        kinds=HUB_KINDS,
        component=catalog.QUICK_SETUP_COMPONENT,
    ),
)

# Unpairing of a sub-GHz device from its hub, disabled by default since it
# cannot be undone from Home Assistant.
UNPAIR_BUTTONS: Final = (
    TapoKasaActionButtonEntityDescription(
        key="unpair",
        translation_key="unpair",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
    ),
)


async def _async_restart(protocol: TapoKasaProtocol, request: TapoKasaRequest) -> None:
    """Send a request that restarts a device reached directly.

    The request is an action: it goes before the reads waiting for the
    connection, within the time limit of writes. The device may go down
    before it answers, and a request sent again would restart it twice or
    fail against a device that is starting: a device that stops answering
    is taken as restarting. A session the device refused is the only
    failure sent again, once, since the device then did nothing. The
    session is forgotten in the end, as the device forgets it when it
    restarts.
    """
    send = partial(
        protocol.async_call,
        request.method,
        request.params,
        retries=0,
        priority=TapoKasaPriority.WRITE,
        timeout=DEFAULT_TIMEOUT,
    )
    try:
        try:
            await send()
        except TapoKasaRetryableError:
            await send()
    except TapoKasaTimeoutError:
        _LOGGER.debug("Restart requested, the device stopped answering")
    protocol.reset()


class TapoKasaButton(TapoKasaWriteEntity, ButtonEntity):
    """Button sending one request to a device."""

    entity_description: TapoKasaButtonEntityDescription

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
        await self._async_write(description, request)
        if description.erases_recordings:
            await async_remove_recordings(self.hass, self.coordinator.config_entry)


class TapoKasaClockButton(TapoKasaEntity, ButtonEntity):
    """Button setting the clock of a camera to the time of Home Assistant."""

    entity_description: TapoKasaActionButtonEntityDescription

    def __init__(
        self,
        coordinator: TapoKasaCoordinator,
        description: TapoKasaActionButtonEntityDescription,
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


class TapoKasaHubClockButton(TapoKasaEntity, ButtonEntity):
    """Button setting the clock of a SMART hub to the time of Home Assistant."""

    entity_description: TapoKasaActionButtonEntityDescription

    @override
    async def async_press(self) -> None:
        """Set the clock of the hub, then read the hub again."""
        await async_execute(self.coordinator, async_set_hub_clock(self.coordinator))
        await self.coordinator.async_refresh()


class TapoKasaPairButton(TapoKasaEntity, ButtonEntity):
    """Button making a hub search for devices in pairing mode and pair them."""

    entity_description: TapoKasaActionButtonEntityDescription

    # Search started by the latest press, None before the first one.
    _search: asyncio.Task[None] | None = None

    @override
    async def async_press(self) -> None:
        """Start the search, then follow it in the background, unless one still runs.

        Raises ServiceValidationError while a search runs, since the hub
        searches one at a time, and the translated error of the hub when it
        does not start the search.
        """
        if self._search is not None and not self._search.done():
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="pairing_in_progress"
            )
        coordinator = self.coordinator
        categories = await async_execute(
            coordinator, coordinator.device.async_start_scan()
        )
        # Home Assistant logs the name of a task that does not end in time, so
        # the task is named after the hub as the logs already name it.
        self._search = coordinator.config_entry.async_create_background_task(
            self.hass,
            self._async_pair(categories),
            f"{DOMAIN} pairing with {coordinator.name}",
        )

    async def _async_pair(self, categories: Sequence[str]) -> None:
        """Follow the search in some categories, pair those found, then read the hub.

        The outcome is logged with the number of devices paired, never their
        identifiers, and a failure as a warning.
        """
        coordinator = self.coordinator
        device = coordinator.device
        try:
            found = await async_execute(
                coordinator, device.async_scan_children(categories)
            )
            await async_execute(coordinator, device.async_add_children(found))
        except HomeAssistantError as err:
            _LOGGER.warning("Pairing with %s failed: %s", coordinator.name, err)
            return
        if not found:
            _LOGGER.info("%s found no device in pairing mode", coordinator.name)
            return
        _LOGGER.info("Devices paired with %s: %s", coordinator.name, len(found))
        await coordinator.async_refresh()

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Stop a search still running."""
        if self._search is not None:
            self._search.cancel()
        await super().async_will_remove_from_hass()


class TapoKasaUnpairButton(TapoKasaEntity, ButtonEntity):
    """Button making the hub of a sub-GHz device forget it.

    The button reads the entry the hub lists the device with, so that the
    coordinator that lists the device, the one of the hub, also sends the
    request and is read again after it.
    """

    entity_description: TapoKasaActionButtonEntityDescription

    @property
    @override
    def available(self) -> bool:
        """Return False while the hub is out of reach or holds no entry for the device.

        The device itself may be out of reach: one that no longer answers,
        such as one whose battery ran out, is the one most often unpaired.
        A device the latest complete list of the hub misses keeps the button,
        whose press then tells that the device is no longer paired.
        """
        return (
            (hub := self._lister).last_update_success
            and hub.online
            and self.entity_description.reported(self.coordinator.data)
        )

    @override
    async def async_press(self) -> None:
        """Make the hub forget the device, then read the list of the hub again.

        Raises ServiceValidationError, without sending anything, when the
        latest complete list of the hub misses the device, which is then no
        longer paired with it. A request the hub refuses has the list read
        again as well, so that a device the hub forgot since the previous
        list is reported as no longer paired rather than by the error of the
        hub.
        """
        coordinator, hub = self.coordinator, self._lister
        if coordinator.unlisted:
            raise ServiceValidationError(**translation("child_removed"))
        try:
            await async_execute(
                hub, hub.device.async_remove_child(coordinator.device.info.device_id)
            )
        except HomeAssistantError as err:
            await hub.async_refresh()
            if coordinator.unlisted:
                raise HomeAssistantError(**translation("child_removed")) from err
            raise
        await hub.async_refresh()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons of a device and of the devices paired with it."""
    async_track_entities(entry, async_add_entities, TapoKasaButton, BUTTONS)
    async_track_entities(
        entry, async_add_entities, TapoKasaHubClockButton, HUB_CLOCK_BUTTONS
    )
    async_track_entities(entry, async_add_entities, TapoKasaPairButton, PAIR_BUTTONS)
    async_track_entities(
        entry, async_add_entities, TapoKasaUnpairButton, UNPAIR_BUTTONS
    )
    if (onvif := entry.runtime_data.onvif) is not None:
        async_track_entities(
            entry,
            async_add_entities,
            partial(TapoKasaClockButton, onvif=onvif),
            CLOCK_BUTTONS,
        )
