"""Coordinators and runtime data of the Tapo / Kasa integration.

A config entry stands for one device reached directly, the root, together
with the cameras paired with it when it is a hub. Each of these devices has
its own coordinator, so that a battery powered camera is read at its own slow
pace while the hub that relays for it is read often. The coordinators of the
children share the connection of the root: the client serialises what they
send.

A coordinator publishes the snapshot of its device. Before the first answer it
publishes a snapshot that holds the identity learned at connection and no
reading, so that a child that sleeps through the setup has a device and gets
its entities later, when its reads start answering.

Failures of the client are turned into translated Home Assistant exceptions
here, by the helpers the entry setup and the entities reuse. Refused
credentials start the reauthentication of the entry, suspended logins are not
tried again before the device accepts them, and a device that changed its
login scheme, or a hub whose paired cameras changed, has its entry reloaded,
since both are only settled when the device is connected again.

A hub tells at each of its refreshes which children it reaches. The
coordinator of a child follows the one of its hub and publishes at once,
without waiting for its own slow refresh, that the hub reports the child out
of reach or back, and that the hub itself stops or starts answering again: a
child is only reached through its hub.

A device identified again, after it announced another login scheme, keeps
the login generation already known of it: the helper of this module that
renews the connection parameters never lowers it on the word of a device
that was not logged in to.

The devices are described to the device registry by the helpers of this
module, and each coordinator keeps the registry entry of its device in step
with the identity the device reports: a firmware update or a new name shows
on the device page at the next refresh, without a reload. The registry is
only written when that identity changed.

The media service of the devices, which serves stills, recordings, the live
preview and the speaker on a port apart from the control channel, is shared
by the runtime data as well. A device serves one media connection at a time,
so each device has a single media session, created on first use and left
when the entry unloads, which the entry setup arranges, together with the listing of its recordings, which
keeps the playback client identifier the operations of the session take.

The runtime data also holds the ONVIF access of a mains powered camera or
doorbell whose entry has the camera account: what creates a client of its
ONVIF service, which sets its clock, and the manager of the subscription to
its events, which the binary sensors listen to.
"""

import asyncio
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field, replace
from datetime import tzinfo
import logging
from math import ceil
from operator import attrgetter
from typing import Final, TypedDict, override

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .client import (
    TapoKasaAuthError,
    TapoKasaChildOfflineError,
    TapoKasaConnection,
    TapoKasaConnectionError,
    TapoKasaDevice,
    TapoKasaDeviceError,
    TapoKasaDeviceInfo,
    TapoKasaEncryption,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaMediaSession,
    TapoKasaOnvifClient,
    TapoKasaRecordings,
    TapoKasaResponseError,
    TapoKasaSnapshot,
    TapoKasaUnsupportedError,
    catalog,
)
from .client.const import SECURE_GENERATION
from .const import (
    BATTERY_UPDATE_INTERVAL,
    DEFAULT_LOCKOUT_DELAY,
    DOMAIN,
    MANUFACTURER,
    UPDATE_INTERVAL,
    TapoKasaParameter,
)
from .events import TapoKasaEventManager

_LOGGER = logging.getLogger(__name__)

# Facts of the identity of a device that its registry entry shows and that a
# device can change while it runs: its name, and its model, hardware and
# firmware versions.
_REGISTERED_IDENTITY: Final = attrgetter("name", "model", "hw_version", "sw_version")

# Error code of a refused request -> translation key of the reason the code
# gives, whatever the method: the pan and tilt motor still busy, at its end
# stop or facing a masked area, a preset that no longer exists, no room for
# another preset, a request that privacy mode forbids, and a memory card that
# is missing or still loading.
_REFUSAL_KEYS: Final = {
    -64303: "motor_busy",
    -64304: "motor_end_stop",
    -64336: "motor_masked_area",
    -64302: "preset_not_found",
    -64321: "preset_not_found",
    -64306: "presets_full",
    -64324: "privacy_mode_on",
    -52409: "sd_card_missing",
    -71114: "sd_card_missing",
    -71115: "sd_card_loading",
}


class TapoKasaTranslation(TypedDict):
    """Arguments that make a Home Assistant exception translated."""

    translation_domain: str
    translation_key: str
    translation_placeholders: dict[str, str]


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaDeviceMedia:
    """Media service of one device."""

    # Session with the media port of the device, which every user of the
    # media service of the device shares.
    session: TapoKasaMediaSession
    # Listing of the recordings of the device, which also keeps the playback
    # client identifier that stills and downloads take.
    recordings: TapoKasaRecordings


async def _async_time_zone(snapshot: TapoKasaSnapshot) -> tzinfo:
    """Return the time zone a device is set to.

    A device that tells no time zone, or one unknown here, is taken to be
    in the time zone of Home Assistant.
    """
    return (
        isinstance(
            name := snapshot.get(catalog.TIMEZONE, "system", "basic", "zone_id"), str
        )
        and await dt_util.async_get_time_zone(name)
    ) or dt_util.get_default_time_zone()


class TapoKasaMedia:
    """Media service of the devices of one config entry.

    The media service of a device is created on first use and the same one
    is returned afterwards. Its session opens no connection before its
    first operation, and every session is left when the entry unloads;
    nothing is created after that.
    """

    def __init__(self) -> None:
        """Start without the media service of any device."""
        # Device identifier -> media service of the device.
        self._devices: dict[str, TapoKasaDeviceMedia] = {}
        # Sessions entered, left together when the entry unloads.
        self._sessions = AsyncExitStack()
        # Held while a media service is created or the sessions are left, so
        # that concurrent first calls create one media service per device.
        self._lock = asyncio.Lock()
        self._closed = False

    async def async_get(
        self, entry: TapoKasaConfigEntry, coordinator: TapoKasaCoordinator
    ) -> TapoKasaDeviceMedia:
        """Return the media service of the device of a coordinator.

        A camera paired with a hub is reached through the hub, at the host
        of the entry, by its device identifier. The time zone of the
        recordings follows the latest snapshot of the device. A call once
        the entry unloaded raises a translated HomeAssistantError instead of
        creating a session that nobody would leave: the entry setup registers
        the closing of the media service with the unload of the entry.
        """
        time_zone = await _async_time_zone(coordinator.data)
        info = coordinator.device.info
        async with self._lock:
            if self._closed:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="media_closed"
                )
            if (media := self._devices.get(info.device_id)) is None:
                media = self._devices[info.device_id] = TapoKasaDeviceMedia(
                    session=await self._sessions.enter_async_context(
                        TapoKasaMediaSession(
                            entry.data[CONF_HOST],
                            entry.data[CONF_PASSWORD],
                            child_id=info.device_id if info.parent_id else None,
                        )
                    ),
                    recordings=TapoKasaRecordings(coordinator.device, time_zone),
                )
        media.recordings.time_zone = time_zone
        return media

    async def async_close(self) -> None:
        """Leave every session, which closes its connection, and refuse new ones.

        A failure while a connection closes is not raised, since the
        connection is gone either way.
        """
        async with self._lock:
            self._closed = True
            self._devices.clear()
            with suppress(TapoKasaError):
                await self._sessions.aclose()


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaRuntimeData:
    """Objects shared by the platforms of one config entry."""

    # Device reached directly, which owns the connection.
    device: TapoKasaDevice
    # Device identifier -> coordinator, the one of the root first.
    coordinators: Mapping[str, TapoKasaCoordinator]
    # Media service of the devices, created on first use.
    media: TapoKasaMedia = field(default_factory=TapoKasaMedia)
    # Creates an ONVIF client of the device reached directly, under the
    # camera account; None unless the device serves ONVIF and the entry has
    # that account.
    onvif: Callable[[], TapoKasaOnvifClient] | None = None
    # Subscription to the ONVIF events of the device, None without ONVIF.
    events: TapoKasaEventManager | None = None


type TapoKasaConfigEntry = ConfigEntry[TapoKasaRuntimeData]


def device_identifier(entry_id: str, info: TapoKasaDeviceInfo) -> str:
    """Return what identifies a device of a config entry.

    The root device is identified by the entry alone, a camera paired with a
    hub by the entry and its own identifier. The unique ids of the entities
    of a device start with the same text.
    """
    return f"{entry_id}_{info.device_id}" if info.parent_id else entry_id


def build_device_info(
    entry_id: str, info: TapoKasaDeviceInfo, *, via_device_id: str | None = None
) -> DeviceInfo:
    """Create the device information of a root device or of a hub child.

    A child is linked to its hub by the registry id of the hub. A device
    whose MAC address could not be read is registered without connection.
    """
    return DeviceInfo(
        identifiers={(DOMAIN, device_identifier(entry_id, info))},
        connections={(CONNECTION_NETWORK_MAC, info.mac)} if info.mac else set(),
        manufacturer=MANUFACTURER,
        model=info.model,
        name=info.name,
        hw_version=info.hw_version,
        sw_version=info.sw_version,
        via_device_id=via_device_id,
    )


def _lockout_seconds(err: TapoKasaLockoutError) -> int:
    """Return the seconds to wait before logins are tried again."""
    return err.seconds or DEFAULT_LOCKOUT_DELAY


def lockout_delay(err: TapoKasaError) -> int | None:
    """Return the seconds to wait after a failure, None unless logins are suspended.

    A device that does not tell how long it suspends logins is given the
    usual duration of a suspension.
    """
    return _lockout_seconds(err) if isinstance(err, TapoKasaLockoutError) else None


def renewed_connection(
    known: TapoKasaConnection, found: TapoKasaConnection
) -> TapoKasaConnection:
    """Return the parameters found for a device at the login generation known of it.

    A generation learned without credentials never lowers the one already
    known: below the secure generation, a camera is sent the MD5 form of the
    password, which can be replayed, and whatever answers in place of the
    device could ask for it. A device known to speak the SPAKE2+ login counts
    as speaking the secure generation at least.
    """
    return replace(
        found,
        login_version=max(
            found.login_version or 0,
            known.login_version or 0,
            SECURE_GENERATION if known.encryption is TapoKasaEncryption.TPAP else 0,
        )
        or None,
    )


def credentials_refused(err: TapoKasaError) -> bool:
    """Tell whether a failure calls for new credentials.

    Suspended logins do not: the device refuses every login for a while,
    whatever the credentials.
    """
    return isinstance(err, TapoKasaAuthError) and not isinstance(
        err, TapoKasaLockoutError
    )


def error_translation(err: TapoKasaError) -> TapoKasaTranslation:
    """Return the arguments that translate a failure of the client.

    A refusal whose code tells its reason is translated by that reason. The
    placeholders are limited to the error code and the method name of any
    other refused request and to the minutes of a suspension: nothing a
    device sent or the user typed.
    """
    placeholders: dict[str, str] = {}
    match err:
        case TapoKasaLockoutError():
            key = "login_suspended"
            placeholders = {"minutes": str(ceil(_lockout_seconds(err) / 60))}
        case TapoKasaAuthError():
            key = "invalid_auth"
        case TapoKasaChildOfflineError():
            key = "child_offline"
        case TapoKasaDeviceError(code=code) if code in _REFUSAL_KEYS:
            key = _REFUSAL_KEYS[code]
        case TapoKasaDeviceError(method=str() as method, code=code):
            key = "method_refused"
            placeholders = {"method": method, "code": str(code)}
        case TapoKasaDeviceError(code=code):
            key = "request_refused"
            placeholders = {"code": str(code)}
        case TapoKasaConnectionError():
            key = "cannot_connect"
        case TapoKasaResponseError():
            key = "invalid_response"
        case TapoKasaUnsupportedError():
            key = "unsupported_device"
        case _:
            key = "request_failed"
    return TapoKasaTranslation(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


class TapoKasaCoordinator(DataUpdateCoordinator[TapoKasaSnapshot]):
    """Publish the snapshots of one device, root or child of a hub."""

    config_entry: TapoKasaConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: TapoKasaConfigEntry,
        device: TapoKasaDevice,
        *,
        hub: TapoKasaCoordinator | None = None,
    ) -> None:
        """Initialize the coordinator of a device.

        The hub is the coordinator of the device that relays for a child,
        None for a device reached directly.
        """
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=device.info.name,
            update_interval=BATTERY_UPDATE_INTERVAL
            if device.info.battery_powered
            else UPDATE_INTERVAL,
            # Snapshots compare by content, so a refresh that brings nothing
            # new leaves the entities alone.
            always_update=False,
        )
        self.device = device
        # Parameters of the actions of the entities of the device, as the user
        # set them on the entities that keep them, which send nothing.
        self.parameters: dict[TapoKasaParameter, int | str] = {}
        # The identity known from the connection stands in until the device
        # answers, so that the data is a snapshot from the start.
        self.data = TapoKasaSnapshot(info=device.info, values={})
        self._hub = hub
        self._online = self.online
        if hub is not None:
            config_entry.async_on_unload(hub.async_add_listener(self._async_follow_hub))

    @property
    def online(self) -> bool:
        """Tell whether the device can be reached.

        A child of a hub is only reached while its hub answers and reports
        it reachable.
        """
        return self.device.online and (
            self._hub is None or self._hub.last_update_success
        )

    @override
    async def _async_update_data(self) -> TapoKasaSnapshot:
        """Read the device and return its snapshot."""
        try:
            snapshot = await self.device.async_refresh()
        except TapoKasaError as err:
            self.async_handle_failure(err)
            if credentials_refused(err):
                raise ConfigEntryAuthFailed(**error_translation(err)) from err
            raise UpdateFailed(
                **error_translation(err), retry_after=lockout_delay(err)
            ) from err
        # A hub that failed to list its children says nothing about them.
        if (listed := catalog.child_ids(snapshot)) is not None and listed != {
            child.info.device_id for child in self.device.children
        }:
            self.async_schedule_reload("its paired cameras changed")
        if _REGISTERED_IDENTITY(snapshot.info) != _REGISTERED_IDENTITY(self.data.info):
            self._async_update_device(snapshot.info)
        return snapshot

    @callback
    def async_handle_failure(self, err: TapoKasaError) -> None:
        """Start what a failure of the client calls for, beyond reporting it.

        A device that changed its login scheme has its entry reloaded, which
        identifies it again. Refused credentials are left to the caller,
        which starts the reauthentication the way its context requires.
        """
        if isinstance(err, TapoKasaUnsupportedError):
            self.async_schedule_reload("its login scheme changed")

    @callback
    def async_schedule_reload(self, reason: str) -> None:
        """Schedule the reload of the entry, which connects the device again."""
        _LOGGER.info("Reloading %s because %s", self.config_entry.title, reason)
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    @callback
    def _async_update_device(self, info: TapoKasaDeviceInfo) -> None:
        """Show a new identity of the device on its registry entry.

        Nothing is written before the entry setup registered the device.
        """
        registry = dr.async_get(self.hass)
        if device_entry := registry.async_get_device_by_identifier(
            (DOMAIN, device_identifier(self.config_entry.entry_id, info)),
            self.config_entry.entry_id,
        ):
            registry.async_update_device(
                device_entry.id,
                name=info.name,
                model=info.model,
                hw_version=info.hw_version,
                sw_version=info.sw_version,
            )

    @callback
    def _async_follow_hub(self) -> None:
        """Publish a change in whether the device can be reached through its hub.

        The hub changes it by reporting the device out of reach or back, and
        by failing to answer or answering again.
        """
        if self._online is not (online := self.online):
            self._online = online
            self.async_update_listeners()
