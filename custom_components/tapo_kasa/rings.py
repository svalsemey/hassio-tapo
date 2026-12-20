"""Ring announcements of the doorbells of the Tapo / Kasa integration.

When its button is pressed, a doorbell sends a datagram to UDP port 20005,
and a hub sends one for the doorbells paired with it. A single socket of the
client receives these announcements for every config entry of the
integration, since sockets that share a port each receive only part of the
datagrams: it is kept in the data of Home Assistant, opened by the first
entry that registers the address of its device, and closed when the last one
withdraws it at the unload of the entry, or when Home Assistant stops.

The entry setup registers the device reached directly when it is a doorbell
or a hub with doorbells. A port that cannot be opened, or an address that
cannot be resolved, does not fail the setup: the rings are then only learned
from the last alarm the doorbells report at each refresh, and the warning is
logged once, however many entries meet the same failure.

An announcement reaches the event entity of the doorbell that rang by a
signal named after the device. The announcement of a hub tells that one of
its doorbells rang, not which one: when the hub has a single doorbell, the
ring goes to it at once; with several, each of them is read at once, and
fires the ring its last alarm reports. An announcement is a hint, not a
proof: anything on the local network can send a datagram from the address of
a device.
"""

from dataclasses import dataclass
from functools import partial
import logging
from typing import Final

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util.hass_dict import HassKey
from homeassistant.util.signal_type import SignalType, SignalTypeFormat

from .client import (
    RING_PORT,
    TapoKasaConnectionError,
    TapoKasaDeviceKind,
    TapoKasaRingListener,
)
from .const import DOMAIN
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator, device_identifier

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


# Key of the ring listener in the data of Home Assistant. It is a resource of
# the integration rather than of a config entry, since every doorbell needs
# the same socket.
_RINGS: Final = HassKey[_TapoKasaRings](f"{DOMAIN}_rings")


def ring_signal(coordinator: TapoKasaCoordinator) -> SignalType[()]:
    """Return the signal of the rings announced for the device of a coordinator."""
    return _RING_SIGNAL.format(
        device_identifier(coordinator.config_entry.entry_id, coordinator.device.info)
    )


async def _async_read(doorbells: tuple[TapoKasaCoordinator, ...]) -> None:
    """Read doorbells at once, to learn which of them rang.

    They share the connection of their hub, so they are read one after the
    other.
    """
    for coordinator in doorbells:
        await coordinator.async_request_refresh()


@callback
def _async_ring(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    doorbells: tuple[TapoKasaCoordinator, ...],
) -> None:
    """Handle a ring announced by the device of a config entry.

    The ring goes to the only doorbell of the entry. A hub with several
    doorbells has them read instead, each firing the ring its last alarm
    reports. An announcement that arrives while the entry unloads is
    dropped.
    """
    if entry.state is not ConfigEntryState.LOADED:
        return
    if len(doorbells) == 1:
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


async def async_start_rings(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Receive the rings the device of a config entry announces while it is loaded.

    Nothing is registered for an entry without doorbell. The registration is
    withdrawn when the entry unloads.
    """
    if not (
        doorbells := tuple(
            coordinator
            for coordinator in entry.runtime_data.coordinators.values()
            if coordinator.device.info.kind is TapoKasaDeviceKind.DOORBELL
        )
    ):
        return
    rings = _rings(hass)
    try:
        unregister = await rings.listener.async_register(
            entry.runtime_data.device.connection.host,
            partial(_async_ring, hass, entry, doorbells),
        )
    except TapoKasaConnectionError:
        if not rings.warned:
            rings.warned = True
            _LOGGER.warning(
                "Doorbell rings cannot be received on UDP port %s, they are only"
                " learned when the doorbells are read",
                RING_PORT,
            )
        return
    rings.warned = False
    entry.async_on_unload(unregister)
