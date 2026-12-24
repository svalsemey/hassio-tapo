"""Ring announcements of the doorbells of the Tapo / Kasa integration.

When its button is pressed, a doorbell sends a datagram to UDP port 20005,
and a hub sends one for the doorbells paired with it. A single socket of the
client receives these announcements for every config entry of the
integration, since sockets that share a port each receive only part of the
datagrams: it is kept in the data of Home Assistant, opened by the first
entry that registers the address of its device, and closed when the last one
withdraws it, or when Home Assistant stops.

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
another entry holds. Otherwise the doorbells the entry holds when it arrives
are read at once, and each fires the ring its last alarm reports: the ring
of a doorbell another entry holds fires none of them, and that entry learns
it from the last alarm of its doorbell at its next refresh, unless the
doorbell announces it itself. An announcement is a hint, not a proof:
anything on the local network can send a datagram from the address of a
device.
"""

import asyncio
from collections.abc import Callable, Sequence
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


@dataclass(slots=True, kw_only=True)
class _TapoKasaRings:
    """Ring listener shared by every config entry of the integration."""

    # Single socket on the ring port, open while a device is registered.
    listener: TapoKasaRingListener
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


# Key of the ring listener in the data of Home Assistant. It is a resource of
# the integration rather than of a config entry, since every doorbell needs
# the same socket.
_RINGS: Final = HassKey[_TapoKasaRings](f"{DOMAIN}_rings")


def ring_signal(coordinator: TapoKasaCoordinator) -> SignalType[()]:
    """Return the signal of the rings announced for the device of a coordinator."""
    return _RING_SIGNAL.format(coordinator.identifier)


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


async def _async_read(doorbells: Sequence[TapoKasaCoordinator]) -> None:
    """Read doorbells at once, to learn which of them rang.

    They share the connection of their hub, so they are read one after the
    other.
    """
    for coordinator in doorbells:
        await coordinator.async_request_refresh()


@callback
def _async_ring(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Handle a ring announced by the device of a config entry.

    The ring goes at once to the doorbell the entry holds when it is the
    only doorbell the device is or pairs. Otherwise the doorbells the entry
    holds when it arrives are read instead, each firing the ring its last
    alarm reports, so that the ring of a doorbell another entry holds fires
    none of them. The doorbells the device pairs are those the client keeps
    now, which a coordinator may not follow yet while the hub is read: a
    doorbell that has no coordinator yet counts as another one, and the
    coordinator of a doorbell the client no longer keeps is read. An
    announcement that arrives while the entry unloads, or once its last
    doorbell left and before the registration is withdrawn, is dropped.
    """
    if entry.state is not ConfigEntryState.LOADED or not (
        doorbells := _doorbells(entry)
    ):
        return
    if len(paired := _paired(entry)) == 1 and paired[0] is doorbells[0].device:
        async_dispatcher_send(hass, ring_signal(doorbells[0]))
        return
    entry.async_create_background_task(
        hass, _async_read(doorbells), f"{DOMAIN} doorbell ring"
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
    hass: HomeAssistant, entry: TapoKasaConfigEntry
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
            partial(_async_ring, hass, entry),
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
            registration.unregister = await _async_register(hass, entry)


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
