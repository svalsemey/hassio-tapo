"""Coordinators and runtime data of the Tapo / Kasa integration.

A config entry stands for one device reached directly, the root, together
with the devices paired with it when it is a hub: cameras, and the buttons,
sensors, switches and valves a hub pairs over its sub-GHz radio. Each of
these devices has its own coordinator, so that a battery powered device is
read at its own slow pace while the hub that relays for it is read often. The
coordinators of the children share the connection of the root: the client
serialises what they send. A scheduled refresh of a camera paired with a hub
gives way to another slow read of the hub, while a refresh asked for, after
a write or a ring, waits for its turn.

A coordinator publishes the snapshot of its device, from the start: before
the first answer it publishes what the connection learned, so that a child
that sleeps through the setup has a device and gets its entities later, when
its reads start answering, and a sub-GHz device publishes at once the entry
its hub lists it with, which holds its readings. A sub-GHz device sends
nothing at its first refresh, so the setup of a hub costs the reads of the
hub whatever the number of its children.

A hub of the SMART family is always read every few seconds, and a camera hub
once it relays for sub-GHz devices, whose state only the hub reports; any
other camera hub is read like any mains powered device. After each of its
refreshes the coordinators of its children follow it: each one publishes at
once the entry the hub lists its device with, that the hub reports the
device out of reach or back, and that the hub itself stops or starts
answering, since a child is only reached through its hub. This is pushed
without touching the refresh timer of the child, so that the reads of the
child keep their own pace. The coordinator of the hub also follows the
children the client keeps for it: a device newly paired gets its
coordinator, its registry entry and its entities without a reload, and one
the client removed, after enough complete child lists without it, loses
them. Registry devices the entry no longer stands for, such as a device the
hub stopped listing while Home Assistant was stopped, are removed after as
many complete child lists as the client waits for before it removes a child,
so that a device the first list of a hub misses for a moment keeps its
registry entry, and what the user set on it, until it is listed again. The
entry keeps a record of the cameras its hub lists apart from its child list
in the storage of Home Assistant, so that one the hub stopped listing while
Home Assistant was stopped is known as such after a restart: it is removed
after as many complete lists of these cameras, whatever the child list,
which some hubs never answer in full, while any other device waits for the
child list. A registry device that several devices of the entry share only
loses the identifier and the entities of the device gone while another
stays. A child the user removes is let go at once, and comes back with a new
coordinator, registry entry and entities only once a list read in full
after the removal holds it again, before the client removes it: the user
may remove it while the latest complete list misses it, and while the
latest read of the list did not get the list in full, as from a camera hub
that answers without any list once its last device is unpaired, since the
list read in full before, which the client keeps, may still hold it. Home
Assistant keeps a record of every device it removes from its registry for as
long as the entry exists, so a hub whose list keeps naming new devices would
grow it without bound: the devices without a registry entry get one at a
bounded pace per entry, at setup as later and whatever the reloads in
between, and the others wait for their turn, with a warning in the log. A
camera a hub listed apart that its child list adopts loses its coordinator,
registry entry and entities, and gets them back at the next refresh of the
hub, under the same identifiers, for the device the hub now relays to.

A product is one device in Home Assistant, however it is reached. A camera
or a doorbell that a hub lists and that has an entry of its own is held by
that entry, whether it is set up, waiting for its setup or failed: a
disabled entry and an ignored one hold nothing. The entry is recognised by
the MAC address the hub lists the device with, or by the identifier it
lists the device under, which the entry keeps from the login of its device:
some camera hub firmware may list a camera with the MAC address of the hub.
The hub keeps listing a device another entry holds, but gives it no
coordinator, no registry entry and no entity, and removes the ones it had,
so that its own entry alone reads it and shows its stream, controls and
events. Once that entry is disabled or removed, the hub relays for the
device again under the identifiers it had, and the registries give back its
device and entities with their settings, and their entity ids unless the
entities of a disabled entry still hold them; a camera listed apart is
named in the record of the entry again as soon as it is back, so that a
restart that follows keeps its device. The coordinator of a hub follows the
changes Home Assistant signals for every config entry, so that a device
changes hands as soon as an entry for it is added, set up, unloaded,
disabled, enabled, updated or removed, without a reload of the hub.

A device reads what its entities need: a read, once it answered, is only
sent again while an enabled entity listens to it, or while something else
uses it, such as the privacy mode that makes entities unavailable or the
memory card of its repair issue, since each read costs the device a request
and wakes it when it runs on battery. The entities listen with their read as
context, which tells the coordinator what they need, and the other reads an
entity shows besides its own are read together with it. The reads the client
needs itself, such as the identity of the device, go whatever listens.

Failures of the client are turned into translated Home Assistant exceptions
here, by the helpers the entry setup and the entities reuse. A single failed
refresh started shortly after a successful one keeps the last snapshot, so
that a transient failure does not make the entities unavailable; the next
one in a row does. Refused credentials start the reauthentication of the
entry, suspended logins are not tried again before the device accepts them
and raise a repair issue meanwhile, which only a successful refresh of the
device reached directly deletes, since the refresh of a child may send
nothing at all, and a device that no longer accepts its login scheme has its
entry reloaded, once, which identifies it again. A mains powered device
reached directly that stays unreachable for hours, met by its refreshes or
by the setup attempts of its entry, and an unhealthy memory card, raise
their repair issue too, each deleted on recovery. The repair issues of a
device paired with a hub leave with its registry device, however it goes,
and a refresh of the device still waiting for its answer as it goes takes
nothing from that answer.

A device identified again, after it announced another login scheme, keeps
the strength of the login already known of it: the helper of this module
that renews the connection parameters never takes a weaker login scheme or
another dialect, nor lowers the login generation, on the word of a device
that was not logged in to.

The devices are described to the device registry by the helpers of this
module, and each coordinator keeps the registry entry of its device in step
with the identity the device reports: a firmware update or a new name shows
on the device page at the next refresh, and a name the user gave is kept.
The registry is only written when that identity changed. A device reached
directly that runs another firmware than the one the setup of its entry read
has the entry reloaded, once, outside its setup and its unload: the client
reads the components of a device, which decide its reads and entities, only
when it connects, and a new firmware may bring some. The devices a hub pairs
need no reload, since the hub reads the components of a device again once it
lists it with another firmware.

The media service of the devices, which serves stills, recordings, the live
preview and the speaker on a port apart from the control channel, is started
by the coordinator of the root and shared by the runtime data as well. A
device serves one media connection at a time, so each device has a single
media session, created on first use together with the listing of its
recordings, which keeps the playback client identifier the operations of the
session take. The session of a child is left as its coordinator shuts down,
so that a device the hub lets go keeps no connection of the hub open, and
every session is left when the entry unloads, which the entry setup arranges.

The runtime data also holds the ONVIF access of a mains powered camera or
doorbell whose entry has the camera account: what creates a client of its
ONVIF service, which sets its clock, and the manager of the subscription to
its events, which the binary sensors listen to. For a hub it holds the
poller of the trigger logs of its children, which the event entities listen
to.
"""

import asyncio
from collections import defaultdict, deque
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, tzinfo
from itertools import repeat
import logging
from math import ceil
from operator import attrgetter
from typing import Final, Protocol, TypedDict, override

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_DEVICE_ID, CONF_HOST, CONF_PASSWORD
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .client import (
    SUB_GHZ_KINDS,
    JsonObject,
    TapoKasaAuthError,
    TapoKasaCardStatus,
    TapoKasaChildFailureError,
    TapoKasaChildOfflineError,
    TapoKasaCompatibilityError,
    TapoKasaConnection,
    TapoKasaConnectionError,
    TapoKasaDevice,
    TapoKasaDeviceError,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaDroppedError,
    TapoKasaEncryption,
    TapoKasaError,
    TapoKasaInvalidParamsError,
    TapoKasaLockoutError,
    TapoKasaMediaSession,
    TapoKasaMethodError,
    TapoKasaOnvifClient,
    TapoKasaQuery,
    TapoKasaRecordings,
    TapoKasaResponseError,
    TapoKasaSnapshot,
    TapoKasaTriggerLog,
    TapoKasaUnsupportedError,
    as_object,
    catalog,
)
from .client.const import LOCKOUT_DELAY, MINUTE
from .const import (
    BATTERY_UPDATE_INTERVAL,
    CHILD_ADOPTION_WINDOW,
    CHILD_ADOPTIONS,
    CHILD_REMOVAL_LISTS,
    DOMAIN,
    HUB_UPDATE_INTERVAL,
    MANUFACTURER,
    SIGNAL_NEW_DEVICE,
    UPDATE_INTERVAL,
    TapoKasaParameter,
)
from .events import TapoKasaEventManager
from .issues import (
    TapoKasaIssue,
    async_clear_device_issues,
    async_clear_issue,
    async_raise_issue,
)

_LOGGER = logging.getLogger(__name__)

# Facts of the identity of a device that its registry entry shows and that a
# device can change while it runs: its name, and its model, hardware and
# firmware versions.
_REGISTERED_IDENTITY: Final = attrgetter("name", "model", "hw_version", "sw_version")

# Translation key of the failure of a doorbell asked to play a quick response
# it no longer has, which the select of the quick responses follows.
QUICK_RESPONSE_UNKNOWN: Final = "quick_response_unknown"

# Error code of a refused request -> translation key of the reason the code
# gives, whatever the method: the pan and tilt motor still busy, at its end
# stop or facing a masked area, a preset that no longer exists, no room for
# another preset, a request that privacy mode forbids, a memory card that is
# missing or still loading, and a quick response a doorbell no longer has,
# whose code is positive unlike the others.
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
    72102: QUICK_RESPONSE_UNKNOWN,
}

# Refresh intervals the last successful refresh may date back, when a
# refresh starts, for a single failure of that refresh to keep the snapshot
# the successful one brought: beyond that, the readings are too old to be
# shown as current.
_KEPT_INTERVALS: Final = 2

# Time a mains powered device reached directly must stay unreachable before
# its repair issue is raised: long enough for a reboot or a firmware update
# to pass without one. An outage whose latest failure dates back further
# starts over, since nothing tried the device in between.
_UNREACHABLE_AFTER: Final = timedelta(hours=2)

# Login scheme of a device -> its strength within its dialect, from the
# weakest: the AES passthrough hands whatever answers the password or its
# SHA-1 digest, without any proof that it is the device, and the SPAKE2+
# login gives it nothing to test passwords against. A scheme learned without
# credentials never takes the place of a stronger one already known, since
# whatever answers in place of the device could announce a weaker one.
_STRENGTHS: Final = {
    (dialect, scheme): strength
    for dialect, schemes in (
        (
            TapoKasaDialect.SMART,
            (TapoKasaEncryption.AES, TapoKasaEncryption.KLAP, TapoKasaEncryption.TPAP),
        ),
        (
            TapoKasaDialect.CAMERA,
            (TapoKasaEncryption.PASSTHROUGH, TapoKasaEncryption.TPAP),
        ),
    )
    for strength, scheme in enumerate(schemes)
}

# Dialect and login scheme of connection parameters, the key of their
# strength.
_SCHEME: Final = attrgetter("dialect", "encryption")

# Path of the list of memory cards inside the answer of the storage read.
MEMORY_CARDS: Final = ("harddisk_manage", "hd_info")

# Reads something besides the entities listening to them uses, sent whenever
# due whatever listens: the privacy mode that makes entities unavailable, the
# capabilities, sounds and settings that decide which entities exist, what
# they offer and what their writes carry, the last alarm that announces a
# ring, the memory card of its repair issue, the presets and recording plan
# of the actions, the microphone settings the recordings are converted with,
# and the clock of a hub, which dates the trigger logs of its children.
SHARED_QUERIES: Final = frozenset(
    {
        catalog.LENS_MASK,
        catalog.NIGHT_VISION_CAPABILITY,
        catalog.WHITE_LAMP_CAPABILITY,
        catalog.FLOODLIGHT_CAPABILITY,
        catalog.FLOODLIGHT_CONFIG,
        catalog.VIDEO_CAPABILITY,
        catalog.LINKAGE_CAPABILITY,
        catalog.ALARM_CONFIG,
        catalog.ALERT_CONFIG,
        catalog.ALERT_CONFIG_BASIC,
        catalog.ALARM_INFO,
        catalog.ALERT_TYPES,
        catalog.SIREN_TYPES,
        catalog.SIREN_STATUS,
        catalog.HUB_SIREN_TYPES,
        catalog.HUB_SIREN_CONFIG,
        catalog.SMART_ALARM_TYPES,
        catalog.SMART_ALARM_CONFIG,
        catalog.CHIME_ALARMS,
        catalog.LAST_ALARM,
        catalog.STORAGE,
        catalog.PRESETS,
        catalog.RECORD_PLAN,
        catalog.AUDIO,
        catalog.CLOCK,
        catalog.SMART_TIME,
    }
)

# Read an entity listens to -> reads the same entity shows as well: the
# firmware offer comes with the progress of its installation, read one way
# by hubs and the devices they pair and another by chimes, and with the
# automatic update setting, and the music of a baby monitor with its tracks.
COMPANION_QUERIES: Final = {
    catalog.FIRMWARE_LATEST: frozenset({catalog.FIRMWARE_STATUS, catalog.AUTO_UPGRADE}),
    catalog.SMART_LATEST_FW: frozenset(
        {
            catalog.SMART_FW_DOWNLOAD,
            catalog.CHIME_FW_DOWNLOAD,
            catalog.SMART_AUTO_UPDATE,
        }
    ),
    catalog.MUSIC_CONFIG: frozenset({catalog.MUSIC_LIST}),
}


class TapoKasaTranslation(TypedDict):
    """Arguments that make a Home Assistant exception translated."""

    translation_domain: str
    translation_key: str
    translation_placeholders: dict[str, str]


@dataclass(frozen=True, slots=True, kw_only=True)
class _TapoKasaOutage:
    """Failures in a row to reach the device reached directly of an entry."""

    # When the first and the latest of these failures happened.
    since: datetime
    latest: datetime


# Key of the outages in the data of Home Assistant, by config entry id. They
# are kept apart from the runtime data, which an entry whose setup fails has
# none of, so that an outage spans the setup attempts and the reloads of its
# entry.
_OUTAGES: Final = HassKey[dict[str, _TapoKasaOutage]](f"{DOMAIN}_outages")

# Key in the data of Home Assistant of when each device paired with a hub got
# a registry entry it did not have, by config entry id, within the latest
# CHILD_ADOPTION_WINDOW. They are kept apart from the runtime data, so that a
# reload does not start the count over.
_ADOPTIONS: Final = HassKey[dict[str, deque[datetime]]](f"{DOMAIN}_adoptions")

# Key in the data of Home Assistant of the storage of the record each entry
# keeps of the cameras its hub lists apart from its child list, by config
# entry id: one storage object serves every setup of the entry, so that its
# writes keep their order across reloads.
_RECORDS: Final = HassKey[dict[str, Store[list[str]]]](f"{DOMAIN}_records")

# Version of the format of that record in the storage of Home Assistant.
_RECORD_VERSION: Final = 1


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
    is returned afterwards, until the device is let go: its session is then
    left, and the next use creates another. A session opens no connection
    before its first operation, and every session is left when the entry
    unloads; nothing is created after that.
    """

    def __init__(self) -> None:
        """Start without the media service of any device."""
        # Device identifier -> media service of the device.
        self._devices: dict[str, TapoKasaDeviceMedia] = {}
        # Device identifier -> what leaves the session of the device, one
        # each, so that the session of a device let go is left on its own.
        self._exits: dict[str, AsyncExitStack] = {}
        # Held while a media service is created or a session is left, so
        # that concurrent first calls create one media service per device
        # and none is created for a device whose session is being left.
        self._lock = asyncio.Lock()
        self._closed = False

    async def async_get(
        self, entry: TapoKasaConfigEntry, coordinator: TapoKasaCoordinator
    ) -> TapoKasaDeviceMedia:
        """Return the media service of the device of a coordinator.

        A camera paired with a hub is reached through the hub, at the host
        of the entry, by its device identifier. The day searches of the
        recordings carry the identity of the client the media session holds,
        and their time zone follows the latest snapshot of the device. A call
        once the entry unloaded raises a translated HomeAssistantError instead
        of creating a session that nobody would leave: the entry setup
        registers the closing of the media service with the unload of the
        entry.
        """
        time_zone = await _async_time_zone(coordinator.data)
        info = coordinator.device.info
        async with self._lock:
            if self._closed:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="media_closed"
                )
            if (media := self._devices.get(info.device_id)) is None:
                exits = self._exits[info.device_id] = AsyncExitStack()
                session = await exits.enter_async_context(
                    TapoKasaMediaSession(
                        entry.data[CONF_HOST],
                        entry.data[CONF_PASSWORD],
                        child_id=info.device_id if info.parent_id else None,
                    )
                )
                media = self._devices[info.device_id] = TapoKasaDeviceMedia(
                    session=session,
                    recordings=TapoKasaRecordings(
                        coordinator.device, time_zone, player=session.player
                    ),
                )
        media.recordings.time_zone = time_zone
        return media

    async def async_forget(self, device_id: str) -> None:
        """Leave the session of a device let go, which closes its connection.

        A device whose media service was never used has nothing to leave.
        """
        async with self._lock:
            await self._async_leave(device_id)

    async def async_close(self) -> None:
        """Leave every session, which closes its connection, and refuse new ones."""
        async with self._lock:
            self._closed = True
            for device_id in [*self._exits]:
                await self._async_leave(device_id)

    async def _async_leave(self, device_id: str) -> None:
        """Forget the media service of a device and leave its session, if any.

        The caller holds the lock. A failure while the connection closes is
        not raised, since the connection is gone either way.
        """
        self._devices.pop(device_id, None)
        if (exits := self._exits.pop(device_id, None)) is not None:
            with suppress(TapoKasaError):
                await exits.aclose()


# Callback of a listener of a trigger log, called with the new entries of a
# read, oldest first.
type TapoKasaTriggerCallback = Callable[[Sequence[TapoKasaTriggerLog]], None]


class TapoKasaTriggerPoller(Protocol):
    """Poller of the trigger logs of the devices paired with a hub.

    The entry setup creates it for a hub, starts it once the platforms are
    set up and stops it when the entry unloads. The event entities register
    the devices they listen to, and the diagnostics read its state.
    """

    @property
    def delay(self) -> float:
        """Return the seconds between two cycles, as currently paced."""

    @property
    def last_cycle(self) -> float | None:
        """Return the seconds the latest cycle took, None before the first."""

    @property
    def batching(self) -> bool | None:
        """Return whether the pages travel together, None while untried."""

    def armed(self, child_id: str, /) -> bool:
        """Tell whether the log of a device is followed from a known entry."""

    def register(
        self, child_id: str, listener: TapoKasaTriggerCallback, /
    ) -> CALLBACK_TYPE:
        """Hand the new entries of the log of a device to a callback.

        The returned callable ends the registration.
        """

    def async_start(self) -> None:
        """Start the cycles in a background task of the entry."""

    async def async_stop(self) -> None:
        """Cancel the cycles and wait for them to end."""


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaRuntimeData:
    """Objects shared by the platforms of one config entry."""

    # Device reached directly, which owns the connection.
    device: TapoKasaDevice
    # Device identifier -> coordinator, the one of the root first: the
    # mapping the coordinator of the root starts, to which the coordinator of
    # a hub adds and from which it removes those of its children as the hub
    # pairs and forgets devices.
    coordinators: dict[str, TapoKasaCoordinator]
    # Media service of the devices, created on first use: the one the
    # coordinator of the root starts, which the coordinators of the children
    # share to leave their sessions as they shut down.
    media: TapoKasaMedia
    # Creates an ONVIF client of the device reached directly, under the
    # camera account; None unless the device serves ONVIF and the entry has
    # that account.
    onvif: Callable[[], TapoKasaOnvifClient] | None = None
    # Subscription to the ONVIF events of the device, None without ONVIF.
    events: TapoKasaEventManager | None = None
    # Poller of the trigger logs of the devices paired with a hub, None for
    # any other device.
    triggers: TapoKasaTriggerPoller | None = None


type TapoKasaConfigEntry = ConfigEntry[TapoKasaRuntimeData]


def device_identifier(entry_id: str, info: TapoKasaDeviceInfo) -> str:
    """Return what identifies a device of a config entry.

    The root device is identified by the entry alone, a device paired with
    a hub by the entry and its own identifier, so that two entries never
    share a device. The unique ids of the entities of a device start with
    the same text.
    """
    return f"{entry_id}_{info.device_id}" if info.parent_id else entry_id


def mac_identifier(mac: str) -> str:
    """Return a MAC address in the form Home Assistant identifies devices by.

    Devices write an address with dashes, with colons or without separator,
    in either case, depending on the answer it appears in. Every identifier
    built from an address takes it in lower case with colons, so that one
    address always gives one identifier: the unique id of an entry, the
    connection of a registry device and the unique id of an entity whose
    member is a device known by its address. A text that is no address is
    returned as it is.
    """
    return format_mac(mac)


def build_device_info(
    entry_id: str,
    info: TapoKasaDeviceInfo,
    *,
    via_device_id: str | None = None,
    claimed: Collection[str] = (),
) -> DeviceInfo:
    """Create the device information of a root device or of a hub child.

    A child is linked to its hub by the registry id of the hub. A device
    whose MAC address could not be read is registered without connection,
    and so is a sub-GHz device: what it reports as its MAC address is no
    network address, and the registry takes the devices of an entry that
    share a connection for one. The MAC address identifiers in claimed are
    those other devices of the entry are known by: a device that reports one
    of them, in whichever form, is registered without connection too, as a
    camera that some camera hub firmware may list with the MAC address of the
    hub, which the registry would take for the hub and refuse to link to
    itself, or two cameras a hub lists with one address, which the registry
    would merge.
    """
    return DeviceInfo(
        identifiers={(DOMAIN, device_identifier(entry_id, info))},
        connections={(CONNECTION_NETWORK_MAC, mac)}
        if info.mac
        and info.kind not in SUB_GHZ_KINDS
        and (mac := mac_identifier(info.mac)) not in claimed
        else set(),
        manufacturer=MANUFACTURER,
        model=info.model,
        name=info.name,
        hw_version=info.hw_version,
        sw_version=info.sw_version,
        via_device_id=via_device_id,
    )


def shown_name(device_entry: dr.AnyDeviceEntry | None, default: str) -> str:
    """Return the name a registry device shows, the default without any.

    A name the user gave the device comes first, as on its page, then the
    name the registry keeps for it.
    """
    return (
        default
        if device_entry is None
        else device_entry.name_by_user or device_entry.name or default
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaHeldProducts:
    """Products the other entries of the integration hold, as a hub may list them.

    Each entry stands for its product by the MAC address identifier that is
    its unique id, and by the identifier its device reported at login, which
    the entry keeps in its data.
    """

    macs: frozenset[str] = frozenset()
    device_ids: frozenset[str] = frozenset()

    def holds(self, info: TapoKasaDeviceInfo) -> bool:
        """Tell whether one of the entries holds a device a hub lists.

        The device is held when its MAC address or its identifier is one of
        an entry. Some camera hub firmware may list a camera with the MAC
        address of the hub, which only the identifier then tells apart. That
        a hub lists a camera under the identifier the camera reports itself
        is unconfirmed: a camera listed under another one is not recognised
        by it.
        """
        return self.holds_known(info.device_id, (mac_identifier(info.mac),))

    def holds_known(self, device_id: str, macs: Collection[str]) -> bool:
        """Tell whether an entry holds a device known by its identifier and addresses.

        The addresses are MAC address identifiers, such as the connections
        of the registry device of a camera the hub does not list on this
        connection, which with its identifier is all that is known of it
        then.
        """
        return device_id in self.device_ids or not self.macs.isdisjoint(macs)


@callback
def async_held_products(
    hass: HomeAssistant, entry: TapoKasaConfigEntry
) -> TapoKasaHeldProducts:
    """Return the products other entries hold.

    An entry of the integration holds the product it was created for,
    whatever its state: set up, waiting for its setup or failed. A disabled
    entry and an ignored one hold nothing.
    """
    others = [
        other
        for other in hass.config_entries.async_entries(
            DOMAIN, include_ignore=False, include_disabled=False
        )
        if other is not entry
    ]
    return TapoKasaHeldProducts(
        # The config flow gives every entry it creates a unique id: the
        # filter only narrows the type Home Assistant gives the member.
        macs=frozenset(filter(None, (other.unique_id for other in others))),
        device_ids=frozenset(other.data[CONF_DEVICE_ID] for other in others),
    )


def _lockout_seconds(err: TapoKasaLockoutError) -> int:
    """Return the seconds to wait before logins are tried again.

    The client tells them for every lockout it raises. A lockout that tells
    none, which only a caller of the client can build, waits LOCKOUT_DELAY,
    the delay the client assumes for a device that does not tell it.
    """
    return err.seconds or LOCKOUT_DELAY


def _lockout_minutes(err: TapoKasaLockoutError) -> str:
    """Return the minutes to wait before logins are tried again, rounded up."""
    return str(ceil(_lockout_seconds(err) / MINUTE))


def lockout_delay(err: TapoKasaError) -> int | None:
    """Return the seconds to wait after a failure, None unless logins are suspended.

    A device that does not tell how long it suspends logins is given the
    usual duration of a suspension.
    """
    return _lockout_seconds(err) if isinstance(err, TapoKasaLockoutError) else None


@callback
def async_raise_lockout_issue(
    hass: HomeAssistant, entry: TapoKasaConfigEntry, err: TapoKasaLockoutError
) -> None:
    """Raise the repair issue of suspended logins, with the minutes they last.

    Logins are those of the device reached directly, whichever device of
    the entry the suspension was met through.
    """
    async_raise_issue(
        hass,
        TapoKasaIssue.DEVICE_LOCKED,
        entry_id=entry.entry_id,
        identifier=entry.entry_id,
        name=entry.title,
        minutes=_lockout_minutes(err),
    )


def renewed_connection(
    known: TapoKasaConnection, found: TapoKasaConnection
) -> TapoKasaConnection:
    """Return the parameters found for a device at the login generation known of it.

    What is learned without credentials never weakens the login already
    known, since whatever answers in place of the device could announce a
    weaker one to learn the password: another dialect, or a login scheme
    weaker than the known one, raises TapoKasaUnsupportedError rather than
    being taken, and a lower login generation gives way to the known one.
    Below the secure generation, a camera is sent the MD5 form of the
    password, which can be replayed.
    """
    if found.dialect is not known.dialect or _STRENGTHS.get(
        _SCHEME(found), -1
    ) < _STRENGTHS.get(_SCHEME(known), -1):
        raise TapoKasaUnsupportedError
    return replace(
        found,
        login_version=max(found.login_version or 0, known.login_version or 0) or None,
    )


@callback
def async_follow_reachability(
    hass: HomeAssistant, entry: TapoKasaConfigEntry, err: TapoKasaError | None
) -> None:
    """Follow whether the device reached directly of an entry answers.

    A failure to reach the device, met by a setup attempt or a refresh,
    extends its outage, and an outage that lasts raises the repair issue of
    an unreachable device. Any answer, a refusal included, ends the outage,
    and a success, given as None, deletes the issue as well. An outage whose
    latest failure dates back too far starts over: nothing tried the device
    in between, as while its entry was disabled.
    """
    outages = hass.data.setdefault(_OUTAGES, {})
    if not isinstance(err, TapoKasaConnectionError):
        outages.pop(entry.entry_id, None)
        if err is None:
            async_clear_issue(hass, TapoKasaIssue.DEVICE_UNREACHABLE, entry.entry_id)
        return
    now = dt_util.utcnow()
    outage = outages[entry.entry_id] = _TapoKasaOutage(
        since=now
        if (previous := outages.get(entry.entry_id)) is None
        or now - previous.latest > _UNREACHABLE_AFTER
        else previous.since,
        latest=now,
    )
    if now - outage.since >= _UNREACHABLE_AFTER:
        async_raise_issue(
            hass,
            TapoKasaIssue.DEVICE_UNREACHABLE,
            entry_id=entry.entry_id,
            identifier=entry.entry_id,
            name=entry.title,
        )


@callback
def _apart_record(hass: HomeAssistant, entry_id: str) -> Store[list[str]]:
    """Return where an entry records the cameras its hub lists apart.

    The record holds the registry identifiers of these cameras. Its storage
    is created on first use and shared by every setup of the entry.
    """
    records = hass.data.setdefault(_RECORDS, {})
    if (record := records.get(entry_id)) is None:
        record = records[entry_id] = Store(
            hass, _RECORD_VERSION, f"{DOMAIN}.{entry_id}"
        )
    return record


async def async_forget_children(
    hass: HomeAssistant, entry: TapoKasaConfigEntry
) -> None:
    """Forget what an entry keeps of the devices paired with its hub.

    That is when they got their registry entry, which outlives reloads, and
    the record of the cameras the hub lists apart, which outlives restarts,
    so both go only once the entry is removed.
    """
    hass.data.get(_ADOPTIONS, {}).pop(entry.entry_id, None)
    await _apart_record(hass, entry.entry_id).async_remove()
    del hass.data[_RECORDS][entry.entry_id]


def credentials_refused(err: TapoKasaError) -> bool:
    """Tell whether a failure calls for new credentials.

    Suspended logins do not: the device refuses every login for a while,
    whatever the credentials.
    """
    return isinstance(err, TapoKasaAuthError) and not isinstance(
        err, TapoKasaLockoutError
    )


def _transient(err: TapoKasaError) -> bool:
    """Tell whether a failure may clear by itself at the next refresh.

    A device that cannot be reached, answers something unusable or refuses
    a request may do better next time; refused logins, a login scheme the
    client cannot use and a family it does not drive stay as they are.
    """
    return isinstance(
        err, (TapoKasaConnectionError, TapoKasaResponseError, TapoKasaDeviceError)
    ) and not isinstance(err, TapoKasaAuthError)


def translation(key: str, **placeholders: str) -> TapoKasaTranslation:
    """Return the arguments of a translated error of the integration."""
    return TapoKasaTranslation(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def error_translation(err: TapoKasaError) -> TapoKasaTranslation:
    """Return the arguments that translate a failure of the client.

    A refusal whose code tells its reason is translated by that reason, and
    a method the device does not have, values it refuses and a request its
    hub could not complete by their class. The placeholders are limited to
    the error code and the method name of a refused request and to the
    minutes of a suspension: nothing a device sent or the user typed.
    """
    placeholders: dict[str, str] = {}
    match err:
        case TapoKasaLockoutError():
            key = "login_suspended"
            placeholders = {"minutes": _lockout_minutes(err)}
        case TapoKasaAuthError():
            key = "invalid_auth"
        case TapoKasaChildOfflineError():
            key = "child_offline"
        case TapoKasaDeviceError(code=code) if code in _REFUSAL_KEYS:
            key = _REFUSAL_KEYS[code]
        case TapoKasaMethodError():
            key = "unsupported_setting"
        case TapoKasaInvalidParamsError(method=str() as method):
            key = "invalid_params"
            placeholders = {"method": method}
        case TapoKasaChildFailureError(method=str() as method):
            key = "child_failure"
            placeholders = {"method": method}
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
        case TapoKasaCompatibilityError():
            key = "third_party_compatibility"
        case TapoKasaUnsupportedError():
            key = "unsupported_device"
        case _:
            key = "request_failed"
    return translation(key, **placeholders)


def memory_card(snapshot: TapoKasaSnapshot) -> JsonObject:
    """Return the description of the memory card of a device, empty without any.

    A device lists its single card as the only member of the first item of
    the list of cards, whatever the name of that member.
    """
    disks = snapshot.get(catalog.STORAGE, *MEMORY_CARDS)
    first = disks[0] if isinstance(disks, list) and disks else None
    return as_object(next(iter(as_object(first).values()), None))


def card_inserted(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a memory card sits in the slot of a device, formatted or not.

    A device describes the card of an empty slot as offline, and one that
    describes no card has none either.
    """
    return (
        bool(card := memory_card(snapshot))
        and card.get("status") != TapoKasaCardStatus.NO_CARD
    )


def _read_in_full(hub: TapoKasaDevice, *, general: bool) -> bool:
    """Tell whether the latest read of a list of a hub got the list in full.

    The list is the child list, or with general the list of the cameras the
    hub lists apart from it. A device that does not read the list never
    gets it in full.
    """
    return (
        state := hub.general_state if general else hub.list_state
    ) is not None and state.complete


def _interval(device: TapoKasaDevice) -> timedelta:
    """Return the refresh interval of a device.

    A battery powered device is read rarely, since each read wakes it, and
    so is a sub-GHz device, whose state its hub reports, and a camera a hub
    lists apart from its child list, which reads nothing itself. A hub that
    relays for sub-GHz devices is read often, since it alone reports their
    state, and a hub of the SMART family always does.
    """
    info = device.info
    if info.battery_powered or info.kind in SUB_GHZ_KINDS or device.general:
        return BATTERY_UPDATE_INTERVAL
    if info.kind is TapoKasaDeviceKind.HUB and (
        info.dialect is TapoKasaDialect.SMART
        or any(child.info.kind in SUB_GHZ_KINDS for child in device.children)
    ):
        return HUB_UPDATE_INTERVAL
    return UPDATE_INTERVAL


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
        None for a device reached directly, whose coordinator starts the
        mapping of the coordinators of the entry.

        The base class is given the entry of the device reached directly
        only: given that of a child, it would have the entry shut the
        coordinator down as it unloads, and so keep every coordinator of a
        child the hub let go until then. The coordinator of the root shuts
        down those of the children it still holds with its own instead.
        """
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry if hub is None else None,
            name=device.info.name,
            update_interval=_interval(device),
            # Snapshots compare by content, so a refresh that brings nothing
            # new leaves the entities alone.
            always_update=False,
        )
        # The coordinator of a child acts for the entry all the same: its
        # refreshes run as tasks of the entry and start its reauthentication.
        self.config_entry = config_entry
        self.device = device
        # What identifies the device within the entry, in the registry, the
        # unique ids of its entities and its repair issues.
        self.identifier = device_identifier(config_entry.entry_id, device.info)
        # Parameters of the actions of the entities of the device, as the user
        # set them on the entities that keep them, which send nothing.
        self.parameters: dict[TapoKasaParameter, int | str] = {}
        # Read of a settings object the device takes back only whole -> lock
        # an entity holds from the read of the object to the end of its write,
        # so that two entities writing members of one object at once do not
        # set back each other's member.
        self.rewrites: defaultdict[TapoKasaQuery, asyncio.Lock] = defaultdict(
            asyncio.Lock
        )
        # Refreshes that failed in a row since the latest successful one.
        self.failures = 0
        # What the connection learned stands in until the device answers, so
        # that the data is a snapshot from the start.
        self.data = device.snapshot
        # Coordinator of the hub that relays for the device, None for the
        # device reached directly.
        self.hub = hub
        # Device identifier -> coordinator of every device of the entry, the
        # one of the root first. The runtime data holds the same mapping,
        # which a refresh still running when the entry unloads finds here.
        self.coordinators: dict[str, TapoKasaCoordinator] = (
            {device.info.device_id: self} if hub is None else hub.coordinators
        )
        # Media service of the devices of the entry, the one of the root,
        # which the runtime data holds as well.
        self.media: TapoKasaMedia = TapoKasaMedia() if hub is None else hub.media
        # Device identifiers of the children the user removed, the set of the
        # root, which every coordinator of the entry shares: none of them
        # gets a coordinator again before a read of its list on the hub gets
        # the list in full, since the list the client keeps from before the
        # removal may still hold it.
        self.forgotten: set[str] = set() if hub is None else hub.forgotten
        # Whether the hub listed the device within reach at its latest
        # refresh, and whether the listeners last saw the device and its hub
        # reachable.
        self._listed = device.online
        self._published = self._reach
        # When the latest refresh succeeded.
        self._succeeded_at: datetime | None = None
        # Whether a refresh was asked for since the latest one started.
        self._asked = False
        # Root only: whether the reload of the entry is scheduled, the
        # complete child lists still to read before the registry devices the
        # entry lost are removed, 0 once they are, the complete lists of the
        # cameras the hub lists apart still to read before those of them the
        # entry lost are removed, 0 once they are, and whether devices the
        # hub lists wait for their registry entry.
        self._reloading = False
        self._unpruned_lists = CHILD_REMOVAL_LISTS
        self._unpruned_apart = CHILD_REMOVAL_LISTS
        self._deferring = False
        # Root only: the registry identifiers of the record of the cameras
        # the hub lists apart, as last read or written.
        self._listed_apart: frozenset[str] = frozenset()
        # Root only: the products other entries held when the children were
        # last brought in line.
        self._holders = TapoKasaHeldProducts()
        # Root only: the firmware version the running setup read last, at
        # the connection, which read the components, or at a refresh of the
        # setup, and whether the device then ran on its battery.
        self._firmware = device.info.sw_version
        self._battery_powered = device.info.battery_powered

    @property
    def online(self) -> bool:
        """Tell whether the device can be reached.

        A child of a hub is only reached while its hub answers and reports
        it reachable.
        """
        return self.device.online and (self.hub is None or self.hub.last_update_success)

    @property
    def unlisted(self) -> bool:
        """Tell whether the latest complete list of the device on its hub misses it.

        The list is the child list of the hub, or the list of the cameras it
        lists apart for a camera it lists so. The client keeps such a device,
        out of reach, until enough lists in a row miss it, even when the
        other list of the hub holds it: a camera moving from one list to the
        other is another device of the client in each. A device reached
        directly, and a child of a hub whose list was never read in full,
        whose read was given up after refusals in a row or that refused the
        list for good, are never missed.
        """
        return (
            self.hub is not None
            and (
                listed := catalog.child_ids(
                    self.hub.device.snapshot, general=self.device.general
                )
            )
            is not None
            and self.device.info.device_id not in listed
        )

    @property
    def reloading(self) -> bool:
        """Tell whether the entry is due to reload, which reads every device again."""
        return self._reloading if self.hub is None else self.hub.reloading

    @property
    def _kept(self) -> bool:
        """Tell whether the entry still stands for the device with this coordinator.

        The entry lets the coordinator of a child go as the hub stops listing
        the child or as the user removes it. The coordinator of a device the
        client puts in its place under the same identifier then takes over
        its entry in the mapping.
        """
        return self.coordinators.get(self.device.info.device_id) is self

    def removal_refusal(self, device: str, hub: str) -> TapoKasaTranslation | None:
        """Return the error with which the hub refuses the deletion of the device.

        The hub refuses it only while it can tell that it still lists the
        device: its latest read of the list of the device, the child list or
        the list of the cameras it lists apart, got the list in full, which
        holds the device. The error tells so, with the names given for the
        device and its hub, and what to do instead: a device the hub lists
        is unpaired first, with the Unpair device button of a sub-GHz device
        or in the Tapo app for a camera or a doorbell, which have no such
        button, and a camera the hub lists apart from its child list is
        removed from the hub in the Tapo app. None stands for no refusal:
        the list read in full misses the device, the latest read did not get
        the list in full, as from a camera hub that answers without any list
        once its last device is unpaired or that refuses the read, which
        tells nothing of the device, or the device has no hub, being the
        device reached directly, which the entry stands for.
        """
        if (
            self.hub is None
            or self.unlisted
            or not _read_in_full(self.hub.device, general=self.device.general)
        ):
            return None
        return translation(
            "remove_listed_camera"
            if self.device.general
            else "remove_paired_device"
            if self.device.info.kind in SUB_GHZ_KINDS
            else "remove_paired_camera",
            device=device,
            hub=hub,
        )

    def held(self, device: TapoKasaDevice) -> bool:
        """Tell whether another entry holds a device the hub lists.

        The hub then leaves the device to that entry. The answer is the one
        of the last time the children were brought in line.
        """
        return self._holders.holds(device.info)

    def failure_translation(self, err: TapoKasaError) -> TapoKasaTranslation:
        """Return the arguments that translate a failure of the client on the device.

        A request refused because the hub lists the device out of reach is
        translated as a device no longer paired while the latest complete
        child list of the hub misses it, since the hub then does not list
        the device at all.
        """
        return (
            translation("child_removed")
            if isinstance(err, TapoKasaChildOfflineError) and self.unlisted
            else error_translation(err)
        )

    @property
    def _reach(self) -> tuple[bool, bool]:
        """Return whether the device can be reached, and whether its hub answers.

        The hub counts on its own for the entities that act through it, such
        as the button that unpairs a device the hub lists out of reach.
        """
        return self.online, self.hub is None or self.hub.last_update_success

    @override
    async def async_refresh(self) -> None:
        """Refresh the device at once, as an entity or a ring asks.

        A refresh asked for reads a camera paired with a hub even behind
        other slow reads of the hub, unlike a scheduled refresh, which
        leaves the camera for its next turn when its turn at the hub comes
        late: its caller needs the state at once, to show what a write
        changed or to tell which doorbell rang.
        """
        self._asked = True
        await super().async_refresh()

    @override
    async def async_request_refresh(self) -> None:
        """Request a refresh, which reads the device as any refresh asked for does."""
        self._asked = True
        await super().async_request_refresh()

    @override
    async def _async_setup(self) -> None:
        """Read the record of the cameras a hub lists apart, before its first refresh.

        Only the coordinator of a hub reached directly keeps one, which an
        earlier run of the entry may have written.
        """
        if self.hub is None and self.device.list_state is not None:
            self._listed_apart = frozenset(
                await _apart_record(self.hass, self.config_entry.entry_id).async_load()
                or ()
            )

    @override
    async def _async_update_data(self) -> TapoKasaSnapshot:
        """Read the device and return its snapshot.

        The device is only asked for the reads its enabled entities need,
        beyond those something else uses, those the client needs itself and
        those that never answered. A refresh asked for since the latest one
        started reads a camera paired with a hub even behind other slow
        reads of the hub, and so does a refresh after a failed one. Any
        other refresh of such a camera whose turn at the hub does not come
        in time reads nothing: it keeps the data as they are and counts
        neither as a success nor as a failure, so that the entities never
        become available again without an answer of the camera.
        """
        started, asked, self._asked = dt_util.utcnow(), self._asked, False
        try:
            snapshot = await self.device.async_refresh(
                self._wanted(), wait=asked or not self.last_update_success
            )
        except TapoKasaDroppedError:
            _LOGGER.debug(
                "Nothing read from %s, its turn at the hub came late", self.name
            )
            return self.data
        except TapoKasaError as err:
            return self._async_failed(err, started)
        await self._async_succeeded(snapshot)
        return snapshot

    def _wanted(self) -> frozenset[TapoKasaQuery]:
        """Return the reads the device is to be asked for when they are due.

        These are the reads of the enabled entities, which listen with their
        read as context, those their entities show besides, and the reads
        something else uses as well. A read nobody wants is still sent until
        it answered once, so that the entities it brings get created.
        """
        listened = {
            context
            for context in self.async_contexts()
            if isinstance(context, TapoKasaQuery)
        }
        return SHARED_QUERIES.union(
            listened, *(COMPANION_QUERIES.get(query, ()) for query in listened)
        )

    async def _async_succeeded(self, snapshot: TapoKasaSnapshot) -> None:
        """Take what a successful refresh tells beyond its snapshot.

        The repair issue of the memory card follows its state, and the
        registry entry the identity of the device. The device reached
        directly answered its identity read, which every one of its
        refreshes sends, so the repair issues of suspended logins and of an
        unreachable device are deleted, its coordinator follows the children
        the client keeps for it, then the firmware the device runs and its
        power source. The refresh of a child proves nothing of the logins of
        its hub: a sub-GHz device sends nothing at all while none of its
        reads is due. A child is read at the interval its power source calls
        for, which a hybrid doorbell can change.

        A coordinator the entry no longer holds, as that of a child the hub
        let go while the refresh waited for its answer, takes nothing from
        it: the repair issues and the registry entry of the device left with
        it, and an answer that comes afterwards brings neither back.
        """
        if not self._kept:
            return
        self.failures, self._succeeded_at = 0, dt_util.utcnow()
        self._async_follow_card(snapshot)
        if _REGISTERED_IDENTITY(snapshot.info) != _REGISTERED_IDENTITY(self.data.info):
            self._async_update_device(snapshot.info)
        if self.hub is None:
            async_clear_issue(
                self.hass, TapoKasaIssue.DEVICE_LOCKED, self.config_entry.entry_id
            )
            async_follow_reachability(self.hass, self.config_entry, None)
            await self._async_follow_children()
            self._async_follow_firmware(snapshot.info.sw_version)
            self._async_follow_power(snapshot.info.battery_powered)
        else:
            self.update_interval = _interval(self.device)

    @callback
    def _async_follow_firmware(self, version: str | None) -> None:
        """Reload the entry once the device reached directly runs another firmware.

        The client reads the components of the device, which select its
        reads and its entities, only when it connects, so a firmware that
        brings one, whether Home Assistant, the Tapo app or the device
        itself installed it, gates nothing until the entry is set up again:
        the reload connects anew, which reads them and starts over whatever
        the client keeps per firmware. The devices paired with a hub need no
        reload, since the hub reads the components of each one again once
        it lists it with a new firmware.

        The version compared is the one the running setup read last, as
        _async_taken_by_setup tells; the first version of a device that
        reported none is taken without a reload, and a read without a version
        changes nothing.
        """
        if version is None or version == self._firmware:
            return
        if self._firmware is None or self._async_taken_by_setup(
            f"its firmware changed from {self._firmware} to {version}"
        ):
            self._firmware = version

    @callback
    def _async_follow_power(self, battery_powered: bool) -> None:
        """Reload the entry once the device reached directly changes its power source.

        A hybrid doorbell runs on its battery or is kept awake on its wiring,
        which can change while it runs, and the entry sets up the stream, the
        events and the interval of the device by that source: the reload sets
        them up again. The source compared is the one the running setup read
        last, as _async_taken_by_setup tells.
        """
        if battery_powered is not self._battery_powered and self._async_taken_by_setup(
            "it runs on its battery" if battery_powered else "it runs on its wiring"
        ):
            self._battery_powered = battery_powered

    @callback
    def _async_taken_by_setup(self, reason: str) -> bool:
        """Tell whether the setup under way takes a change, else reload for it.

        A change read while the entry is set up, at the connection or at the
        first refresh, is the setup's own, so that the reloaded entry starts
        equal and a change leads to a single reload. A change read once the
        entry is loaded schedules its reload, for the reason given, and one
        met while the entry is unloaded is left to the next setup.
        """
        if self.config_entry.state is ConfigEntryState.SETUP_IN_PROGRESS:
            return True
        if self.config_entry.state is ConfigEntryState.LOADED:
            self.async_schedule_reload(reason)
        return False

    @callback
    def _async_failed(self, err: TapoKasaError, started: datetime) -> TapoKasaSnapshot:
        """Return the snapshot kept through a failed refresh, or raise the failure.

        Refused credentials start the reauthentication. The first failure
        that may clear by itself, of a refresh started while the latest
        successful one was recent, keeps the last snapshot, so that the
        entities stay available, and is only logged at debug level; any
        other failure is raised, and Home Assistant logs that the device
        became unavailable, once. The age is taken when the refresh started,
        since one that runs out of time ends well after the interval of a
        device read every few seconds. A mains powered device reached
        directly that has not answered at all for hours raises its repair
        issue; a battery powered one sleeps most of the time, which is no
        problem.
        """
        self.async_handle_failure(err)
        self.failures += 1
        if self.hub is None and not self.device.info.battery_powered:
            async_follow_reachability(self.hass, self.config_entry, err)
        if credentials_refused(err):
            raise ConfigEntryAuthFailed(**error_translation(err)) from err
        if (
            self.failures == 1
            and _transient(err)
            and self._succeeded_at is not None
            and started - self._succeeded_at <= _KEPT_INTERVALS * _interval(self.device)
        ):
            _LOGGER.debug("Keeping the last readings of %s through: %s", self.name, err)
            self.last_exception = err
            return self.data
        raise UpdateFailed(
            **error_translation(err), retry_after=lockout_delay(err)
        ) from err

    @callback
    def _async_follow_card(self, snapshot: TapoKasaSnapshot) -> None:
        """Raise the repair issue of an unhealthy memory card, or delete it.

        A card in any state the client knows works, and a device without a
        card has no problem with it either, since many run without one by
        design. Any other state is a card in trouble, and a state that is
        not reported leaves the issue as it is.
        """
        if not isinstance(state := memory_card(snapshot).get("status"), str):
            return
        if state in TapoKasaCardStatus:
            async_clear_issue(self.hass, TapoKasaIssue.SD_CARD, self.identifier)
            return
        async_raise_issue(
            self.hass,
            TapoKasaIssue.SD_CARD,
            entry_id=self.config_entry.entry_id,
            identifier=self.identifier,
            name=self.config_entry.title if self.hub is None else snapshot.info.name,
        )

    async def _async_follow_children(self) -> None:
        """Follow the children the client keeps, then the registry devices gone.

        The registry devices the entry no longer stands for are removed once,
        at the complete child list after which the client would have removed
        a child missing from every one of them: a list cut short says nothing
        about the devices it misses. Such a list only counts while the list of
        the cameras the hub lists apart, when it reads one, is complete as
        well, or failed and held back, since a firmware may keep refusing it,
        or refused for good by a hub that does not have it. A device that is
        not a hub has no list to wait for.

        The cameras the record of the entry holds as listed apart, from this
        run or an earlier one, are removed once, after as many complete lists
        of these cameras, whatever the child list, which some hubs never
        answer in full: a device that only the child list may hold stays
        until that list tells it is gone. The removal at the child list
        spares them until then, whether the hub answered a few of their lists,
        failed every read of them or refused the list for good, after which
        they wait for a new connection, for another entry to hold them or for
        the user to delete them; only a hub that reads no such list leaves
        them to the child list. The record, which the relay brought in line,
        then loses the cameras these removals took away.
        """
        await self._async_relay()
        lists, apart = self.device.list_state, self.device.general_state
        recorded = {(DOMAIN, identifier) for identifier in self._listed_apart}
        if self._unpruned_apart and apart is not None and apart.complete:
            self._unpruned_apart -= 1
            if not self._unpruned_apart:
                self._async_prune_devices(among=recorded)
        if (
            self._unpruned_lists
            and (lists is None or lists.complete)
            and (
                apart is None
                or apart.complete
                or catalog.GENERAL_CAMERAS.key in self.device.backoff
                or self.device.general_refused
            )
        ):
            self._unpruned_lists = 0 if lists is None else self._unpruned_lists - 1
            if not self._unpruned_lists:
                self._async_prune_devices(
                    spared=recorded
                    if apart is not None and self._unpruned_apart
                    else ()
                )
        await self._async_record_apart()
        self.update_interval = _interval(self.device)

    async def _async_record_apart(self) -> None:
        """Bring the record of the cameras the hub lists apart in line, and keep it.

        The record holds the cameras listed apart the entry stands for, and
        those it stood for that keep their registry device: one that the
        child list now holds, or that left the registry, leaves the record.
        It follows every relay, and the removals of the registry devices
        after the refreshes of the hub. The record is written only when it
        changed, and so never for a device that is not a hub.
        """
        standing = {
            coordinator.identifier: coordinator.device.general
            for coordinator in self.coordinators.values()
        }
        if (
            record := frozenset(
                identifier
                for identifier in self._listed_apart.union(
                    identifier for identifier, general in standing.items() if general
                )
                if (
                    standing[identifier]
                    if identifier in standing
                    else self._async_registered(identifier) is not None
                )
            )
        ) != self._listed_apart:
            self._listed_apart = record
            await _apart_record(self.hass, self.config_entry.entry_id).async_save(
                sorted(record)
            )

    @callback
    def async_follow_entries(self, *_: object) -> None:
        """Bring the children in line once the products other entries hold change.

        Home Assistant signals every change of a config entry, of any
        integration, with what changed and the entry, which the comparison
        of the products held makes needless. The relay brings the record of
        the cameras listed apart in line as well, without waiting for the
        next successful refresh of the hub.
        """
        if async_held_products(self.hass, self.config_entry) != self._holders:
            self.config_entry.async_create_background_task(
                self.hass, self._async_relay(), f"{DOMAIN} relay of {self.name}"
            )

    async def _async_relay(self) -> None:
        """Bring the coordinators of the children in line with the client.

        A device the client added gets its coordinator and its registry entry,
        and is read at once unless the entry is being set up, which reads it
        itself; so does a device the user removed while the client still kept
        it, once the latest read of the list it comes from, the child list or
        the list of the cameras listed apart, got the list in full and the
        list holds it again: until then the list read in full that the client
        keeps may be one from before the removal. One the client removed loses
        them, with its media session and its repair issues, and so does one
        that another entry holds, whose registry device is removed even when
        no coordinator stands for it, whatever left that device there: a
        device the hub no longer lists, as one it stopped listing while Home
        Assistant was stopped, whose registry device waits for the complete
        lists that remove it, or one it does not list on this connection, as
        a camera of a child list not read in full since the connection, or of
        the record of the cameras listed apart while the hub refuses or holds
        back their list. So does a device the client replaced under the same
        identifier, as a camera a hub listed apart that its child list adopts:
        the device that replaces it gets its own at the next relay, once the
        entities of the former one, which share their unique ids, are gone.
        The platforms are told so that the entities follow. A device whose
        registry entry has to wait gets nothing yet. Every change is made
        before the coordinators let go are shut down, so that the relays the
        refreshes and the config entries start never meet one half made. The
        record of the cameras listed apart then follows the relay, whichever
        started it, so that a camera another entry gives back to the hub is
        recorded at once rather than at the next successful refresh of the
        hub, which a restart or a reload of the entry may come before.
        """
        entry, coordinators = self.config_entry, self.coordinators
        self._holders = async_held_products(self.hass, entry)
        self.forgotten.intersection_update(
            child.info.device_id
            for child in self.device.children
            if not _read_in_full(self.device, general=child.general)
        )
        children = {
            child.info.device_id: child
            for child in self.device.children
            if not self.held(child)
        }
        lists = {
            general: catalog.child_ids(self.device.snapshot, general=general)
            for general in (False, True)
        }
        pending = {
            device_id: child
            for device_id, child in children.items()
            if device_id not in coordinators
            and device_id not in self.forgotten
            and ((listed := lists[child.general]) is None or device_id in listed)
        }
        deferred = self._async_deferred(pending)
        added = [
            TapoKasaCoordinator(self.hass, entry, child, hub=self)
            for device_id, child in pending.items()
            if device_id not in deferred
        ]
        gone = [
            coordinator
            for device_id, coordinator in coordinators.items()
            if coordinator.hub is self
            and children.get(device_id) is not coordinator.device
        ]
        for coordinator in gone:
            del coordinators[coordinator.device.info.device_id]
        coordinators.update(
            (coordinator.device.info.device_id, coordinator) for coordinator in added
        )
        for coordinator in added:
            coordinator.async_register_device()
            if entry.state is ConfigEntryState.LOADED:
                # Home Assistant logs the name of a task that does not end in
                # time, so the task is named after the name of the device,
                # which the logs already show, rather than after its
                # identifier, which stays out of them.
                entry.async_create_background_task(
                    self.hass,
                    coordinator.async_refresh(),
                    f"{DOMAIN} first refresh of {coordinator.name}",
                )
        for coordinator in gone:
            if self.held(coordinator.device):
                _LOGGER.info(
                    "Leaving %s to its own entry, %s no longer relays for it",
                    coordinator.name,
                    self.name,
                )
            elif coordinator.device.info.device_id in children:
                _LOGGER.info(
                    "Setting %s up again, which %s now lists another way",
                    coordinator.name,
                    self.name,
                )
            else:
                _LOGGER.info(
                    "Removing %s, which %s no longer lists", coordinator.name, self.name
                )
        for identifier in {
            *(coordinator.identifier for coordinator in gone),
            *(
                device_identifier(entry.entry_id, child.info)
                for child in self.device.children
                if self.held(child)
            ),
            *self._async_held_devices(),
        }:
            self._async_unregister(identifier)
        if added or gone:
            async_dispatcher_send(self.hass, SIGNAL_NEW_DEVICE.format(entry.entry_id))
        await asyncio.gather(*(coordinator.async_shutdown() for coordinator in gone))
        await self._async_record_apart()

    @callback
    def _async_held_devices(self) -> set[str]:
        """Return the devices of the entry another entry holds that have no coordinator.

        Their registry devices alone tell them, by the identifier of the
        device that follows the entry in its registry identifier and by the
        MAC address of its connection, whether the hub lists them on this
        connection or not. Every registry device of the entry that no
        coordinator stands for is looked at, whatever left it there, and the
        devices the client keeps no child for are found here alone: one that
        a list read in full no longer holds, as a device the hub stopped
        listing while Home Assistant was stopped, whose registry device waits
        for the complete lists that remove it, a camera of a child list not
        read in full since the connection was made, or one of the record of
        the cameras listed apart while the hub refuses their list for good or
        holds the read back. A device a coordinator stands for is left to the
        relay, which tells by what the hub lists it with whether another entry
        holds it, rather than by the connection it was first registered with.
        The root device of the entry is never one of them.
        """
        entry_id, standing = self.config_entry.entry_id, self._registered()
        prefix = f"{entry_id}_"
        return {
            identifier
            for device_entry in dr.async_entries_for_config_entry(
                dr.async_get(self.hass), entry_id
            )
            for domain, identifier in device_entry.identifiers - standing
            if domain == DOMAIN
            and identifier.startswith(prefix)
            and self._holders.holds_known(
                identifier.removeprefix(prefix),
                [
                    address
                    for kind, address in device_entry.connections
                    if kind == CONNECTION_NETWORK_MAC
                ],
            )
        }

    @callback
    def _async_deferred(self, pending: Mapping[str, TapoKasaDevice]) -> frozenset[str]:
        """Return the devices to add whose registry entry has to wait.

        Only a device without a registry entry counts, since one that has an
        entry, as each device a reload sets up again does, grows nothing. At
        most CHILD_ADOPTIONS of them get one within CHILD_ADOPTION_WINDOW, at
        setup as later, in the order of the child list; the others wait until
        earlier ones leave the window. The wait is logged as a warning when it
        starts and at info level when it ends.
        """
        entry_id = self.config_entry.entry_id
        new = [
            device_id
            for device_id, child in pending.items()
            if self._async_registered(device_identifier(entry_id, child.info)) is None
        ]
        deferred: frozenset[str] = frozenset()
        if new:
            adoptions = self.hass.data.setdefault(_ADOPTIONS, {}).setdefault(
                entry_id, deque(maxlen=CHILD_ADOPTIONS)
            )
            now = dt_util.utcnow()
            # The record holds the latest CHILD_ADOPTIONS registrations only,
            # which include every one within the window, since no more are let
            # in.
            room = CHILD_ADOPTIONS - sum(
                when > now - CHILD_ADOPTION_WINDOW for when in adoptions
            )
            adoptions.extend(repeat(now, min(room, len(new))))
            deferred = frozenset(new[room:])
        if deferred and not self._deferring:
            _LOGGER.warning(
                "Devices %s lists wait to be added, since at most %s devices new "
                "to Home Assistant are added within %s hours: they are added as "
                "earlier ones get older",
                self.name,
                CHILD_ADOPTIONS,
                CHILD_ADOPTION_WINDOW // timedelta(hours=1),
            )
        elif self._deferring and not deferred:
            _LOGGER.info("No device %s lists waits to be added any more", self.name)
        self._deferring = bool(deferred)
        return deferred

    @override
    @callback
    def _async_refresh_finished(self) -> None:
        """Let the coordinators of the children follow the refresh of their hub."""
        for coordinator in self.coordinators.values():
            if coordinator.hub is self:
                coordinator.async_follow(self)

    @override
    async def async_shutdown(self) -> None:
        """Stop the refreshes of the device, and those of every child for the root.

        The entry shuts down only the coordinator of the root as it unloads,
        which shuts down the coordinators of the children it still holds:
        the entry does not keep those, so that the coordinator of a child
        the hub lets go, shut down at that moment, can be collected. A child
        leaves its media session as well, which closes the connection the
        hub keeps for it: a device the hub lists again gets a new one.
        """
        await super().async_shutdown()
        if self.hub is None:
            await asyncio.gather(
                *(
                    coordinator.async_shutdown()
                    for coordinator in self.coordinators.values()
                    if coordinator is not self
                )
            )
        else:
            await self.media.async_forget(self.device.info.device_id)

    @callback
    def async_follow(self, hub: TapoKasaCoordinator) -> None:
        """Publish what the latest refresh of the hub tells about the device.

        The hub lists the device within reach or out of it, with the entry
        a sub-GHz device takes its readings from, and the hub itself may
        stop answering, which matters even for a device out of reach. A
        change is published without touching the refresh timer of the
        device, so that its own reads keep their pace, and a change in
        whether the hub lists the device within reach is logged once.
        """
        if (listed := self.device.online) is not self._listed:
            self._listed = listed
            if listed:
                _LOGGER.info("%s is within reach of %s again", self.name, hub.name)
            else:
                _LOGGER.info("%s is out of reach of %s", self.name, hub.name)
        snapshot, reach = self.device.snapshot, self._reach
        if snapshot == self.data and reach == self._published:
            return
        if _REGISTERED_IDENTITY(snapshot.info) != _REGISTERED_IDENTITY(self.data.info):
            self._async_update_device(snapshot.info)
        self.data, self._published = snapshot, reach
        self.async_update_listeners()

    @callback
    def async_handle_failure(self, err: TapoKasaError) -> None:
        """Start what a failure of the client calls for, beyond reporting it.

        Suspended logins raise their repair issue. A device that no longer
        accepts its login scheme, or refuses the logins of local
        applications, has its entry reloaded, which identifies it again.
        Refused credentials are left to the caller, which starts the
        reauthentication the way its context requires.
        """
        match err:
            case TapoKasaLockoutError():
                async_raise_lockout_issue(self.hass, self.config_entry, err)
            case TapoKasaUnsupportedError() | TapoKasaCompatibilityError():
                self.async_schedule_reload("it no longer accepts its login scheme")

    @callback
    def async_schedule_reload(self, reason: str) -> None:
        """Schedule the reload of the entry, which connects the device again.

        The coordinator of the root schedules it once, whichever device of
        the entry asks for it and however often: the entry gets new
        coordinators with it.
        """
        if self.hub is not None:
            self.hub.async_schedule_reload(reason)
            return
        if self._reloading:
            return
        self._reloading = True
        _LOGGER.info("Reloading %s because %s", self.config_entry.title, reason)
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    @callback
    def async_device_entry(self) -> dr.DeviceEntry | None:
        """Return the registry entry of the device, None while it has none."""
        return self._async_registered(self.identifier)

    @callback
    def _async_registered(self, identifier: str) -> dr.DeviceEntry | None:
        """Return the registry device of the entry known by an identifier, if any.

        Only the devices of this entry are looked up: another entry may give
        the same product a device of its own.
        """
        return dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, identifier), self.config_entry.entry_id
        )

    @callback
    def async_register_device(self) -> None:
        """Register the device, a child linked to the registry entry of its hub.

        The device is known by its MAC address unless another device of the
        entry reports the same one, the hub included.
        """
        hub = None if self.hub is None else self.hub.async_device_entry()
        dr.async_get(self.hass).async_get_or_create_from_info(
            config_entry_id=self.config_entry.entry_id,
            device_info=build_device_info(
                self.config_entry.entry_id,
                self.device.info,
                via_device_id=None if hub is None else hub.id,
                claimed={
                    mac_identifier(coordinator.device.info.mac)
                    for coordinator in self.coordinators.values()
                    if coordinator is not self
                },
            ),
        )

    @callback
    def _async_unregister(self, identifier: str) -> None:
        """Remove a device of the entry from the registry, with its entities and issues.

        Only the registry device of this entry is looked up: the device that
        another entry gives the same product, known by the same MAC address,
        keeps its entities, and so does another device of this entry that
        shares the registry device. A device the user already removed by
        hand, or that was never registered, has nothing left in the registry
        but its repair issues.
        """
        if (device_entry := self._async_registered(identifier)) is None:
            async_clear_device_issues(self.hass, identifier)
        else:
            self._async_release(device_entry, {(DOMAIN, identifier)})

    async def async_forget(self) -> None:
        """Let go of a child the user removed, until its hub lists it again.

        Its reads stop, its media session is left and the platforms are told,
        so that they stop watching it; the caller deletes its repair issues
        with its registry device. The client keeps the device until enough
        complete lists miss it, and the list read in full that the client
        keeps may still hold it: a list read in full after the removal that
        holds it again gives it a new coordinator, registry entry and
        entities.

        A child the hub already let go, as one whose turn comes while the
        removal waits for another device sharing its registry device, is
        left as it is: its coordinator was shut down as it left, and the
        platforms were told.
        """
        if not self._kept:
            return
        del self.coordinators[self.device.info.device_id]
        self.forgotten.add(self.device.info.device_id)
        await self.async_shutdown()
        async_dispatcher_send(
            self.hass, SIGNAL_NEW_DEVICE.format(self.config_entry.entry_id)
        )

    @callback
    def _async_prune_devices(
        self,
        *,
        among: Collection[tuple[str, str]] | None = None,
        spared: Collection[tuple[str, str]] = (),
    ) -> None:
        """Remove the registry devices no coordinator stands for, with their issues.

        Only the registry devices of this entry are looked at: those of other
        entries, even when known by the MAC address of one of them, stay.
        Given registry identifiers, only the devices known by one of them go,
        and the devices known by a spared one stay.
        """
        known = self._registered().union(spared)
        for device_entry in dr.async_entries_for_config_entry(
            dr.async_get(self.hass), self.config_entry.entry_id
        ):
            if gone := {
                registered
                for registered in device_entry.identifiers - known
                if among is None or registered in among
            }:
                self._async_release(device_entry, gone)

    def _registered(self) -> set[tuple[str, str]]:
        """Return the registry identifiers of the devices the entry stands for."""
        return {
            (DOMAIN, coordinator.identifier)
            for coordinator in self.coordinators.values()
        }

    @callback
    def _async_release(
        self, device_entry: dr.DeviceEntry, gone: set[tuple[str, str]]
    ) -> None:
        """Take devices the entry no longer stands for off a registry device.

        The repair issues of the devices gone are deleted with them. The
        registry takes the devices of an entry that share a connection for
        one, such as two cameras a hub lists with the same MAC address,
        which then share a registry device. One that another device of the
        entry still stands for only loses the identifiers of the devices
        gone, with their entities, whose unique ids start with these
        identifiers, so that the entities of the device that stays are left
        alone. Any other registry device is removed, with its entities.
        """
        for _, identifier in gone:
            async_clear_device_issues(self.hass, identifier)
        registry = dr.async_get(self.hass)
        if (kept := device_entry.identifiers - gone).isdisjoint(self._registered()):
            registry.async_remove_device(device_entry.id)
            return
        entities = er.async_get(self.hass)
        prefixes = tuple(f"{identifier}_" for _, identifier in gone)
        for entity in er.async_entries_for_device(
            entities, device_entry.id, include_disabled_entities=True
        ):
            if entity.unique_id.startswith(prefixes):
                entities.async_remove(entity.entity_id)
        registry.async_update_device(device_entry.id, new_identifiers=kept)

    @callback
    def _async_update_device(self, info: TapoKasaDeviceInfo) -> None:
        """Show a new identity of the device on its registry entry.

        Nothing is written before the device is registered. A name the user
        gave the device stays, since it is kept apart from this one.
        """
        if (device_entry := self.async_device_entry()) is not None:
            dr.async_get(self.hass).async_update_device(
                device_entry.id,
                name=info.name,
                model=info.model,
                hw_version=info.hw_version,
                sw_version=info.sw_version,
            )
