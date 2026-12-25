"""Listener for the ring announcements of Tapo doorbells.

When its button is pressed, a doorbell sends a datagram to UDP port 20005,
and a camera hub does the same for the doorbells paired with it. The
datagram comes from the address of the device that sends it, the doorbell
itself or the hub, and that address is all a ring carries that can be relied
on: what the payload holds is not documented, so it is never read, kept nor
logged. A hub therefore tells that one of its doorbells rang, not which one.

The announcement is a limited broadcast, sent to 255.255.255.255, which the
system hands to every socket bound to the port with SO_REUSEPORT. The socket
is bound that way, so that the port is shared with the other listeners of
the host, such as another program waiting for the same rings: each of them
receives every announcement. A datagram sent to the host alone would reach
only one socket of such a group, so the process keeps a single socket for
all its devices. TapoKasaRingListener is that socket. It is meant to be
created once for the whole process, and any number of devices register with
it a callback under the address of the device that announces their rings. A
datagram is dispatched to the callbacks of its source address only, anything
from another address is dropped without a look.

The socket is opened by the first registration and closed when the last one
is withdrawn or when the listener is stopped, so a process without any
doorbell keeps the port free. Several datagrams that make up one press are
merged into a single ring by a short debounce per source address.

A datagram can be forged by any host of the local network, as can anything
on UDP: a ring is a hint for automations, never a proof that someone is at
the door.
"""

import asyncio
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from ipaddress import ip_address
import logging
import socket
from time import monotonic
from typing import Any, Final, override

from .errors import TapoKasaConnectionError

_LOGGER = logging.getLogger(__name__)

# UDP port to which doorbells and camera hubs send their ring announcements.
RING_PORT: Final = 20005

# Quiet time in seconds that must separate two datagrams of one device for
# the second one to count as a new ring. Datagrams that repeat one
# announcement follow each other closely, and a visitor who presses again
# within two seconds is still the same visitor, whose first ring the chime is
# still playing, while a new visitor never comes that fast.
RING_DEBOUNCE: Final = 2.0

# Address the socket listens on: every IPv4 interface, since doorbells and
# hubs only speak IPv4.
_BIND_ADDRESS: Final = "0.0.0.0"

# Function a device registers, called without argument for each ring.
type TapoKasaRingCallback = Callable[[], None]


class _TapoKasaRingProtocol(asyncio.DatagramProtocol):
    """Protocol of one socket opened by the listener, which it reports to."""

    def __init__(self, listener: TapoKasaRingListener) -> None:
        """Bind the protocol to the listener that opens the socket."""
        self._listener = listener

    @override
    def connection_lost(self, exc: Exception | None) -> None:
        """Tell the listener that the socket is closed."""
        self._listener.lost(self, exc)

    @override
    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        """Hand the source address of a datagram to the listener, not its payload."""
        self._listener.received(str(addr[0]))

    @override
    def error_received(self, exc: Exception) -> None:
        """Ignore an error reported by the socket, which stays open.

        On an unconnected datagram socket such an error is a leftover of
        traffic the listener never sent, and it says nothing about a ring.
        """


class TapoKasaRingListener:
    """Single socket on the ring port that dispatches rings by source address.

    The time source is the monotonic clock unless another one is handed in,
    which only the debounce reads.
    """

    def __init__(
        self,
        *,
        port: int = RING_PORT,
        debounce: float = RING_DEBOUNCE,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        """Prepare a listener of a port; nothing is opened before a registration."""
        self._port = port
        self._debounce = debounce
        self._clock = clock
        self._lock = asyncio.Lock()
        self._transport: asyncio.DatagramTransport | None = None
        self._protocol: _TapoKasaRingProtocol | None = None
        # Callbacks per source address, each under the token of its registration.
        self._callbacks: dict[str, dict[object, TapoKasaRingCallback]] = {}
        # Time of the last datagram received from each registered address.
        self._heard: dict[str, float] = {}

    @property
    def listening(self) -> bool:
        """Return whether the socket is open."""
        return self._transport is not None

    async def async_register(
        self, host: str, callback: TapoKasaRingCallback
    ) -> Callable[[], None]:
        """Call a function for each ring announced by a host until unregistered.

        A host given by name is resolved once, here, to its IPv4 addresses.
        The socket is opened if it is not yet. The function returned withdraws
        the registration and can be called any number of times; the socket
        is closed when no registration is left.

        Raises TapoKasaConnectionError when the name cannot be resolved or the
        port cannot be bound, in which case nothing is registered.
        """
        addresses = await _async_addresses(host)
        async with self._lock:
            if self._transport is None:
                await self._async_open()
            token = object()
            for address in addresses:
                self._callbacks.setdefault(address, {})[token] = callback
        return partial(self._unregister, token, addresses)

    async def async_stop(self) -> None:
        """Withdraw every registration and close the socket."""
        async with self._lock:
            self._callbacks.clear()
            self._heard.clear()
            self._close()

    def received(self, source: str) -> None:
        """Dispatch a ring to the callbacks of the address a datagram comes from.

        A datagram that comes less than the debounce after the previous one
        of the same address belongs to the same ring and only extends it.
        Each callback runs in its own turn of the event loop, so that one
        which fails does not keep the others from running.
        """
        if not (callbacks := self._callbacks.get(source)):
            return
        previous, self._heard[source] = self._heard.get(source), (now := self._clock())
        if previous is not None and now - previous < self._debounce:
            return
        loop = asyncio.get_running_loop()
        for callback in callbacks.values():
            loop.call_soon(callback)

    def lost(self, protocol: _TapoKasaRingProtocol, exc: Exception | None) -> None:
        """Forget a socket closed by an error.

        The registrations stay in place and the next one opens a new socket.
        A socket the listener closed itself is already forgotten, and may
        have been replaced since.
        """
        if protocol is not self._protocol:
            return
        self._transport = self._protocol = None
        if exc is not None:
            _LOGGER.warning("Doorbell ring listener lost its socket")

    async def _async_open(self) -> None:
        """Open the socket on the ring port, which other listeners of the host share.

        A system without SO_REUSEPORT binds the port alone, and one that
        names the option without implementing it fails the opening, as does
        a port another socket holds alone.
        """
        try:
            (
                self._transport,
                self._protocol,
            ) = await asyncio.get_running_loop().create_datagram_endpoint(
                partial(_TapoKasaRingProtocol, self),
                local_addr=(_BIND_ADDRESS, self._port),
                reuse_port=hasattr(socket, "SO_REUSEPORT"),
            )
        except (OSError, ValueError) as err:
            # The event loop raises ValueError when the system refuses
            # SO_REUSEPORT on the socket.
            raise TapoKasaConnectionError from err
        _LOGGER.debug("Doorbell ring listener open on UDP port %s", self._port)

    def _unregister(self, token: object, addresses: frozenset[str]) -> None:
        """Withdraw one registration, and close the socket if it was the last."""
        for address in addresses:
            if (callbacks := self._callbacks.get(address)) is None:
                continue
            callbacks.pop(token, None)
            if not callbacks:
                del self._callbacks[address]
                self._heard.pop(address, None)
        if not self._callbacks:
            self._close()

    def _close(self) -> None:
        """Close the socket if it is open."""
        if (transport := self._transport) is None:
            return
        self._transport = self._protocol = None
        transport.close()
        _LOGGER.debug("Doorbell ring listener closed")


async def _async_addresses(host: str) -> frozenset[str]:
    """Return the IPv4 addresses a host sends from, as the socket reports them."""
    with suppress(ValueError):
        return frozenset({str(ip_address(host))})
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, None, family=socket.AF_INET, type=socket.SOCK_DGRAM
        )
    except (OSError, UnicodeError) as err:
        # A name the IDNA codec cannot encode, such as one with a label
        # beyond 63 characters, cannot be resolved either.
        raise TapoKasaConnectionError from err
    if not infos:
        raise TapoKasaConnectionError
    return frozenset(str(info[4][0]) for info in infos)
