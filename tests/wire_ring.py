"""Ring port of the doorbells for the tests of the Tapo / Kasa integration.

RingWire stands for the UDP socket on which the ring listener of the client
receives the announcements of the doorbells. It takes the place of the
datagram endpoints of the event loop for the ring port only, and hands any
other endpoint, such as the ones of the discovery, to the endpoints it
replaced. A test delivers a ring datagram from an address to the socket the
listener opened, which shares the port with the other listeners of the host
wherever the system can.
"""

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
import socket
from typing import Any, Final
from unittest.mock import MagicMock

from custom_components.tapo_kasa.client import RING_PORT

from .wire_passthrough import HOST

# Local address on which the ring listener opens its socket.
RING_ADDRESS: Final = ("0.0.0.0", RING_PORT)

# Payload of a ring datagram, made up: nothing reads it.
PAYLOAD: Final = b"synthetic-ring-payload"

# Source port of the ring datagrams, made up.
SOURCE_PORT: Final = 51234

# Function that opens a datagram endpoint, as the event loop offers it.
type EndpointFactory = Callable[..., Awaitable[tuple[Any, asyncio.DatagramProtocol]]]


class RingWire:
    """Datagram endpoints of the event loop, standing in for the ring socket.

    Each endpoint opened on the ring port is recorded with its protocol, so
    that a test can deliver datagrams to it. Closing an endpoint reports the
    loss to its protocol in a later turn of the loop, as a real one does.
    error, when set, is raised by every opening of the ring port instead.
    """

    def __init__(self, fallback: EndpointFactory) -> None:
        """Start without any endpoint, other endpoints left to fallback."""
        self.transports: list[MagicMock] = []
        self.protocols: list[asyncio.DatagramProtocol] = []
        self.error: OSError | None = None
        self._fallback = fallback

    async def create(
        self, factory: Callable[[], asyncio.DatagramProtocol], **options: Any
    ) -> tuple[Any, asyncio.DatagramProtocol]:
        """Open an endpoint the way the event loop does."""
        if options.get("local_addr") != RING_ADDRESS:
            return await self._fallback(factory, **options)
        assert options == {
            "local_addr": RING_ADDRESS,
            "reuse_port": hasattr(socket, "SO_REUSEPORT"),
        }
        if self.error is not None:
            raise self.error
        protocol = factory()
        transport = MagicMock(spec=asyncio.DatagramTransport)
        transport.close.side_effect = partial(
            asyncio.get_running_loop().call_soon, protocol.connection_lost, None
        )
        protocol.connection_made(transport)
        self.transports.append(transport)
        self.protocols.append(protocol)
        return transport, protocol

    @property
    def listening(self) -> bool:
        """Return whether the last endpoint opened is still open."""
        return bool(self.transports) and not self.transports[-1].close.called

    def ring(self, source: str = HOST) -> None:
        """Deliver a ring datagram from an address to the last endpoint opened."""
        self.protocols[-1].datagram_received(PAYLOAD, (source, SOURCE_PORT))
