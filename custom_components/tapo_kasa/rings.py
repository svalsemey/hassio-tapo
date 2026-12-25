"""Ring announcements of the doorbells of the Tapo / Kasa integration.

When its button is pressed, a doorbell sends a datagram to UDP port 20005,
and a hub sends one for the doorbells paired with it. A single socket of the
client receives these announcements for every config entry of the
integration: it is kept in the data of Home Assistant, opened by the first
entry that registers the address of its device, and closed when the last one
withdraws it, or when Home Assistant stops. The announcement is a limited
broadcast, which the system hands to every socket bound to the port with
SO_REUSEPORT, and the socket is bound that way: the port is shared with the
other listeners of the host, another program waiting for the same rings
included, and each of them receives every announcement.

An entry registers the device reached directly while the entry holds a
doorbell: that device itself, or a doorbell paired with the hub. A doorbell
a hub lists apart from its child list does not count, since the hub relays
nothing to it: it has no ring to fire and no alarm to read. Nor does a
doorbell that another entry sets up on its own, which the entry of the hub
leaves to that entry, whose refreshes and announcements fire its rings. A
hub pairs and unpairs devices while the entry runs, and leaves devices to
their own entries or takes them back, so the registration follows the
devices of the entry: it is made when the first doorbell comes, and
withdrawn when the last one leaves or the entry unloads. A port that cannot
be opened, or an address that cannot be resolved, does not fail the setup:
the rings are then only learned from the last alarm the doorbells report at
each refresh, the next change of the devices of the entry tries again, and
the warning is logged once, however many entries meet the same failure.

An announcement reaches the event entity of the doorbell that rang by a
signal named after the device. The announcement of a hub tells that one of
its doorbells rang, not which one. The ring goes at once to the doorbell the
entry holds only when the device is or pairs no other doorbell, not even one
another entry holds. Otherwise the doorbells the entry holds are read at
once, and each fires the ring its last alarm reports, which its entity tells
back by another signal named after the device. The ring of a doorbell
another entry holds fires none of them, and that entry learns it from the
last alarm of its doorbell at its next refresh, unless the doorbell
announces it itself. Only the ring entity of a doorbell fires the ring its
last alarm reports, so each ring entity is known to receive the rings of
its doorbell while it exists. When every doorbell the device is or pairs
was read by a refresh that succeeded, each with its ring entity, and none
fired, the ring is lost, since the last alarm of the doorbell that rang
does not report it: that is warned about once per entry, with the names and
models of the device and of its doorbells. When a read failed or a doorbell
has no ring entity, as when the user disabled it, nothing tells that the
ring is lost, which is only logged at debug level. One read runs at a time
per entry, and the announcements that come during it have the doorbells
read once more when it ends. An announcement is a hint, not a proof:
anything on the local network can send a datagram from the address of a
device.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
import logging
from typing import Final

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.util.hass_dict import HassKey
from homeassistant.util.signal_type import SignalType, SignalTypeFormat

from .client import (
    RING_PORT,
    TapoKasaConnectionError,
    TapoKasaDevice,
    TapoKasaDeviceKind,
    TapoKasaRingListener,
)
from .const import DOMAIN, SIGNAL_NEW_DEVICE
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator

_LOGGER = logging.getLogger(__name__)

# Signal by which a ring announced for a device reaches its entity, formatted
# with the identifier of the device within its config entry.
_RING_SIGNAL: Final = SignalTypeFormat[()](f"{DOMAIN}_ring_{{}}")

# Signal by which the entity of a doorbell tells that it fired a ring its last
# alarm reported, formatted like the one of the announced rings.
_RING_FIRED_SIGNAL: Final = SignalTypeFormat[()](f"{DOMAIN}_ring_fired_{{}}")


@dataclass(slots=True, kw_only=True)
class _TapoKasaRings:
    """Ring listener shared by every config entry of the integration."""

    # Single socket on the ring port, open while a device is registered.
    listener: TapoKasaRingListener
    # Identifiers of the doorbells whose ring entity receives their rings.
    receivers: set[str] = field(default_factory=set)
    # Whether the warning about a ring port that cannot be opened was logged.
    warned: bool = False


@dataclass(slots=True, kw_only=True)
class _TapoKasaRegistration:
    """Registration of the device of a config entry with the ring listener."""

    # Lock under which the registration changes: one change at a time, so
    # that two changes that overlap never register the device twice.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Function that withdraws the registration, None while there is none.
    unregister: Callable[[], None] | None = None
    # Task that reads the doorbells to learn which of them rang, None before
    # the first announcement that needs it.
    reads: asyncio.Task[None] | None = None
    # Whether an announcement waits for the doorbells to be read.
    pending: bool = False
    # Whether the warning about an announcement no doorbell fired was logged.
    warned: bool = False


# Key of the ring listener in the data of Home Assistant. It is a resource of
# the integration rather than of a config entry, since every doorbell needs
# the same socket.
_RINGS: Final = HassKey[_TapoKasaRings](f"{DOMAIN}_rings")


def ring_signal(coordinator: TapoKasaCoordinator) -> SignalType[()]:
    """Return the signal of the rings announced for the device of a coordinator."""
    return _RING_SIGNAL.format(coordinator.identifier)


def ring_fired_signal(coordinator: TapoKasaCoordinator) -> SignalType[()]:
    """Return the signal of the rings the last alarm of a device fired."""
    return _RING_FIRED_SIGNAL.format(coordinator.identifier)


@callback
def async_receive_rings(
    hass: HomeAssistant, coordinator: TapoKasaCoordinator, target: Callable[[], None]
) -> Callable[[], None]:
    """Hand the rings announced for the device of a coordinator to a target.

    Return the function that stops it. The ring entity of a doorbell
    receives its rings this way, which tells the reads that follow an
    announcement of a hub that the doorbell can fire the ring its last
    alarm reports.
    """
    receivers = _rings(hass).receivers
    receivers.add(identifier := coordinator.identifier)
    return partial(
        _async_stop_receiving,
        receivers,
        identifier,
        async_dispatcher_connect(hass, ring_signal(coordinator), target),
    )


@callback
def _async_stop_receiving(
    receivers: set[str], identifier: str, disconnect: Callable[[], None]
) -> None:
    """Stop handing the rings of a device to the target that received them."""
    receivers.discard(identifier)
    disconnect()


def _announced(device: TapoKasaDevice) -> bool:
    """Tell whether a device is a doorbell whose rings can be announced.

    A doorbell a hub lists apart from its child list is not, since the hub
    relays nothing to it.
    """
    return device.info.kind is TapoKasaDeviceKind.DOORBELL and not device.general


def _doorbells(entry: TapoKasaConfigEntry) -> list[TapoKasaCoordinator]:
    """Return the coordinators of the doorbells a config entry holds now.

    A doorbell another entry sets up on its own has no coordinator in the
    entry of the hub.
    """
    return [
        coordinator
        for coordinator in entry.runtime_data.coordinators.values()
        if _announced(coordinator.device)
    ]


def _paired(entry: TapoKasaConfigEntry) -> list[TapoKasaDevice]:
    """Return the doorbells the device of a config entry is or pairs now.

    A doorbell paired with the hub counts whichever entry holds it, since
    the announcements of the hub tell none of them apart.
    """
    device = entry.runtime_data.device
    return [doorbell for doorbell in (device, *device.children) if _announced(doorbell)]


def _label(device: TapoKasaDevice) -> str:
    """Return the name and the model of a device, as the log tells them."""
    return f"{device.info.name} ({device.info.model})"


@callback
def _async_fired(fired: set[str], coordinator: TapoKasaCoordinator) -> None:
    """Note that the entity of a doorbell fired the ring its last alarm reported."""
    fired.add(coordinator.identifier)


async def _async_attribute(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    registration: _TapoKasaRegistration,
) -> None:
    """Read the doorbells a config entry holds at once, to learn which of them rang.

    They share the connection of their hub, so they are read one after the
    other. Each read starts at once, even within the cooldown of a refresh
    asked for just before, so that it follows the announcement. When none
    fired a ring and every doorbell the device is or pairs was read, the
    warning is logged, once per entry: otherwise a doorbell another entry
    holds, or one that has no coordinator yet, may be the one that rang. A
    doorbell whose refresh failed, even one that kept its last snapshot,
    and one whose ring entity did not receive its rings when the reads
    started cannot fire the ring either: the ring is then only logged at
    debug level as not found, and the warning stays to be logged.
    """
    if not (doorbells := _doorbells(entry)):
        return
    receiving = _rings(hass).receivers.intersection(
        coordinator.identifier for coordinator in doorbells
    )
    fired: set[str] = set()
    disconnects = [
        async_dispatcher_connect(
            hass,
            ring_fired_signal(coordinator),
            partial(_async_fired, fired, coordinator),
        )
        for coordinator in doorbells
    ]
    try:
        for coordinator in doorbells:
            await coordinator.async_refresh()
    finally:
        for disconnect in disconnects:
            disconnect()
    if (
        fired
        or registration.warned
        or not {doorbell.info.device_id for doorbell in _paired(entry)}
        <= {coordinator.device.info.device_id for coordinator in doorbells}
    ):
        return
    if unread := [
        coordinator.device
        for coordinator in doorbells
        if coordinator.failures or coordinator.identifier not in receiving
    ]:
        _LOGGER.debug(
            "Ring announced by %s not found: %s could not report it",
            _label(entry.runtime_data.device),
            ", ".join(map(_label, unread)),
        )
        return
    registration.warned = True
    _LOGGER.warning(
        "Ring announced by %s is lost: none of its doorbells (%s) reports it as"
        " its last alarm",
        _label(entry.runtime_data.device),
        ", ".join(_label(coordinator.device) for coordinator in doorbells),
    )


async def _async_read(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    registration: _TapoKasaRegistration,
) -> None:
    """Read the doorbells of a config entry for each announcement that waits."""
    while registration.pending:
        registration.pending = False
        await _async_attribute(hass, entry, registration)


@callback
def _async_ring(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    registration: _TapoKasaRegistration,
) -> None:
    """Handle a ring announced by the device of a config entry.

    The ring goes at once to the doorbell the entry holds when it is the
    only doorbell the device is or pairs. Otherwise the doorbells the entry
    holds are read instead, each firing the ring its last alarm reports, so
    that the ring of a doorbell another entry holds fires none of them. The
    doorbells the device pairs are those the client keeps now, which a
    coordinator may not follow yet while the hub is read: a doorbell that
    has no coordinator yet counts as another one, and the coordinator of a
    doorbell the client no longer keeps is read. An announcement that
    arrives while the doorbells are read for an earlier one waits for the
    end of that read. An announcement that arrives while the entry unloads,
    or once its last doorbell left and before the registration is withdrawn,
    is dropped.
    """
    if entry.state is not ConfigEntryState.LOADED or not (
        doorbells := _doorbells(entry)
    ):
        return
    if len(paired := _paired(entry)) == 1 and paired[0] is doorbells[0].device:
        async_dispatcher_send(hass, ring_signal(doorbells[0]))
        return
    registration.pending = True
    if registration.reads is None or registration.reads.done():
        registration.reads = entry.async_create_background_task(
            hass, _async_read(hass, entry, registration), f"{DOMAIN} doorbell ring"
        )


async def _async_stop(listener: TapoKasaRingListener, _event: Event) -> None:
    """Close the ring socket when Home Assistant stops."""
    await listener.async_stop()


def _rings(hass: HomeAssistant) -> _TapoKasaRings:
    """Return the ring listener of the integration, created on first use.

    The listener is stopped when Home Assistant stops, which withdraws every
    registration and closes its socket.
    """
    if (rings := hass.data.get(_RINGS)) is None:
        rings = hass.data[_RINGS] = _TapoKasaRings(listener=TapoKasaRingListener())
        hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, partial(_async_stop, rings.listener)
        )
    return rings


async def _async_register(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    registration: _TapoKasaRegistration,
) -> Callable[[], None] | None:
    """Register the device of a config entry with the ring listener.

    Return the function that withdraws the registration, or None when the
    port cannot be opened or the address of the device cannot be resolved:
    that is logged once, until a registration succeeds again.
    """
    rings = _rings(hass)
    try:
        unregister = await rings.listener.async_register(
            entry.runtime_data.device.connection.host,
            partial(_async_ring, hass, entry, registration),
        )
    except TapoKasaConnectionError:
        if not rings.warned:
            rings.warned = True
            _LOGGER.warning(
                "Doorbell rings cannot be received on UDP port %s, they are only"
                " learned when the doorbells are read",
                RING_PORT,
            )
        return None
    rings.warned = False
    return unregister


@callback
def _async_withdraw(registration: _TapoKasaRegistration) -> None:
    """Withdraw the registration of a config entry with the ring listener, if any."""
    if (unregister := registration.unregister) is not None:
        registration.unregister = None
        unregister()


async def _async_follow(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    registration: _TapoKasaRegistration,
) -> None:
    """Keep the device of a config entry registered while the entry holds a doorbell.

    The changes are made one at a time, each from the doorbells the entry
    holds when its turn comes.
    """
    async with registration.lock:
        if not _doorbells(entry):
            _async_withdraw(registration)
        elif registration.unregister is None:
            registration.unregister = await _async_register(hass, entry, registration)


@callback
def _async_devices_changed(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    registration: _TapoKasaRegistration,
) -> None:
    """Follow a change of the devices of a config entry, as a background task of it.

    The task ends with the entry, so that nothing is registered once it
    unloads.
    """
    entry.async_create_background_task(
        hass,
        _async_follow(hass, entry, registration),
        f"{DOMAIN} doorbell ring registration",
    )


async def async_start_rings(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Receive the rings announced for the doorbells of a loaded config entry.

    The device is registered now if the entry holds a doorbell, and the
    registration follows each change of the devices of the entry: a doorbell
    paired later rings at once, and the registration is withdrawn once the
    last doorbell left. It is withdrawn when the entry unloads.
    """
    registration = _TapoKasaRegistration()
    entry.async_on_unload(partial(_async_withdraw, registration))
    await _async_follow(hass, entry, registration)
    entry.async_on_unload(
        async_dispatcher_connect(
            hass,
            SIGNAL_NEW_DEVICE.format(entry.entry_id),
            partial(_async_devices_changed, hass, entry, registration),
        )
    )
