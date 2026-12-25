"""Tests for the doorbell ring listener of the Tapo / Kasa client."""

import asyncio
from collections.abc import Callable, Generator
import logging
import socket
import sys
from typing import Any, Final
from unittest.mock import MagicMock, patch

from custom_components.tapo_kasa.client import TapoKasaConnectionError
from custom_components.tapo_kasa.client.ring import (
    RING_DEBOUNCE,
    RING_PORT,
    TapoKasaRingListener,
)
import pytest

# Synthetic addresses of two doorbells and of a host that is not one.
DOORBELL: Final = "192.0.2.41"
OTHER_DOORBELL: Final = "192.0.2.42"
STRANGER: Final = "192.0.2.99"

# Payload of a ring datagram, made up: the listener never reads it.
PAYLOAD: Final = b"synthetic-ring-payload"

# Options the listener opens its socket with on a system that offers
# SO_REUSEPORT, which every system the tests run on does.
SHARED_PORT: Final = {"local_addr": ("0.0.0.0", RING_PORT), "reuse_port": True}

# Limited broadcast of the loopback interface, which a datagram reaches every
# socket of the port through, as the ring announcements of a real network do
# through 255.255.255.255.
LOOPBACK_BROADCAST: Final = "127.255.255.255"


class FakeEndpoint:
    """Datagram endpoints of the event loop, without any socket.

    Each endpoint the listener opens is recorded with the protocol it got,
    so a test can deliver datagrams to it. Closing an endpoint reports the
    loss to its protocol in a later turn of the loop, as a real one does.
    error, when set, is raised by the next opening instead.
    """

    def __init__(self) -> None:
        """Start without any endpoint."""
        self.opened: list[dict[str, Any]] = []
        self.transports: list[MagicMock] = []
        self.protocols: list[asyncio.DatagramProtocol] = []
        self.error: Exception | None = None

    async def create(
        self, factory: Callable[[], asyncio.DatagramProtocol], **options: Any
    ) -> tuple[MagicMock, asyncio.DatagramProtocol]:
        """Open an endpoint the way the event loop does."""
        if (error := self.error) is not None:
            self.error = None
            raise error
        self.opened.append(options)
        protocol = factory()
        transport = MagicMock(spec=asyncio.DatagramTransport)
        transport.close.side_effect = lambda: asyncio.get_running_loop().call_soon(
            protocol.connection_lost, None
        )
        protocol.connection_made(transport)
        self.transports.append(transport)
        self.protocols.append(protocol)
        return transport, protocol

    def send(self, source: str, payload: bytes = PAYLOAD) -> None:
        """Deliver a datagram from an address to the last endpoint opened."""
        self.protocols[-1].datagram_received(payload, (source, 51234))


@pytest.fixture
def endpoint() -> Generator[FakeEndpoint]:
    """Replace the datagram endpoints of the running loop by fake ones."""
    fake = FakeEndpoint()
    with patch.object(
        asyncio.BaseEventLoop,
        "create_datagram_endpoint",
        lambda _loop, factory, **options: fake.create(factory, **options),
    ):
        yield fake


@pytest.fixture
def now() -> list[float]:
    """Return the time the listener reads, as a list of one value to set."""
    return [100.0]


@pytest.fixture
def listener(now: list[float]) -> TapoKasaRingListener:
    """Return a listener whose clock the test sets."""
    return TapoKasaRingListener(clock=lambda: now[0])


async def _turn() -> None:
    """Let the callbacks scheduled by a datagram run."""
    await asyncio.sleep(0)


async def test_ring_dispatched_by_source(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that a ring reaches the callbacks of its source address only."""
    first, second, other = MagicMock(), MagicMock(), MagicMock()

    assert not listener.listening
    await listener.async_register(DOORBELL, first)
    await listener.async_register(DOORBELL, second)
    await listener.async_register(OTHER_DOORBELL, other)

    assert listener.listening
    assert endpoint.opened == [SHARED_PORT]
    endpoint.send(STRANGER)
    endpoint.send(DOORBELL)
    first.assert_not_called()
    await _turn()

    first.assert_called_once_with()
    second.assert_called_once_with()
    other.assert_not_called()


async def test_repeated_datagrams_make_one_ring(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener, now: list[float]
) -> None:
    """Test that datagrams closer than the debounce extend a single ring."""
    rings, other = MagicMock(), MagicMock()
    await listener.async_register(DOORBELL, rings)
    await listener.async_register(OTHER_DOORBELL, other)

    for moment in (100.0, 100.4, 101.9, 103.5):
        now[0] = moment
        endpoint.send(DOORBELL)
    now[0] = 103.6
    endpoint.send(OTHER_DOORBELL)
    await _turn()

    assert rings.call_count == 1
    assert other.call_count == 1

    now[0] = 103.5 + RING_DEBOUNCE
    endpoint.send(DOORBELL)
    await _turn()

    assert rings.call_count == 2


async def test_failing_callback_spares_the_others(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that a callback which raises does not keep the next one from running."""
    errors: list[dict[str, Any]] = []
    asyncio.get_running_loop().set_exception_handler(
        lambda _loop, context: errors.append(context)
    )
    broken, rings = MagicMock(side_effect=RuntimeError), MagicMock()
    await listener.async_register(DOORBELL, broken)
    await listener.async_register(DOORBELL, rings)

    endpoint.send(DOORBELL)
    await _turn()

    rings.assert_called_once_with()
    assert [type(context["exception"]) for context in errors] == [RuntimeError]
    asyncio.get_running_loop().set_exception_handler(None)


async def test_last_unregistration_closes_the_socket(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener, now: list[float]
) -> None:
    """Test that the socket lives as long as one registration does."""
    first, second = MagicMock(), MagicMock()
    unregister_first = await listener.async_register(DOORBELL, first)
    unregister_second = await listener.async_register(OTHER_DOORBELL, second)

    unregister_first()
    unregister_first()
    endpoint.send(DOORBELL)
    await _turn()

    first.assert_not_called()
    assert listener.listening
    endpoint.transports[0].close.assert_not_called()

    unregister_second()
    await _turn()

    assert not listener.listening
    endpoint.transports[0].close.assert_called_once_with()

    unregister_second()
    await listener.async_register(DOORBELL, first)
    endpoint.send(DOORBELL)
    await _turn()

    assert len(endpoint.opened) == 2
    first.assert_called_once_with()


async def test_unregistration_forgets_the_debounce(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that a new registration of an address starts without a ring in progress."""
    rings = MagicMock()
    keep = await listener.async_register(OTHER_DOORBELL, MagicMock())
    unregister = await listener.async_register(DOORBELL, MagicMock())
    endpoint.send(DOORBELL)
    unregister()
    await listener.async_register(DOORBELL, rings)
    endpoint.send(DOORBELL)
    await _turn()

    rings.assert_called_once_with()
    keep()


async def test_stop_withdraws_everything(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that stopping closes the socket and drops every registration."""
    rings = MagicMock()
    unregister = await listener.async_register(DOORBELL, rings)

    await listener.async_stop()
    await _turn()

    assert not listener.listening
    endpoint.transports[0].close.assert_called_once_with()
    endpoint.send(DOORBELL)
    unregister()
    await listener.async_stop()
    await _turn()

    rings.assert_not_called()
    endpoint.transports[0].close.assert_called_once_with()


async def test_bind_failure(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that a port that cannot be bound fails the registration as a whole."""
    endpoint.error = OSError(98, "Address in use")

    with pytest.raises(TapoKasaConnectionError) as err:
        await listener.async_register(DOORBELL, MagicMock())

    assert isinstance(err.value.__cause__, OSError)
    assert not listener.listening

    rings = MagicMock()
    await listener.async_register(DOORBELL, rings)
    endpoint.send(DOORBELL)
    await _turn()

    rings.assert_called_once_with()


async def test_port_bound_alone_without_reuse(
    endpoint: FakeEndpoint,
    listener: TapoKasaRingListener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that a system without SO_REUSEPORT has the port bound alone."""
    monkeypatch.delattr(socket, "SO_REUSEPORT", raising=False)
    rings = MagicMock()

    await listener.async_register(DOORBELL, rings)
    endpoint.send(DOORBELL)
    await _turn()

    assert endpoint.opened == [SHARED_PORT | {"reuse_port": False}]
    rings.assert_called_once_with()


async def test_reuse_refused_by_the_system(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that a system refusing SO_REUSEPORT on the socket fails the registration.

    The event loop reports that refusal as a ValueError, which fails like a
    port that cannot be bound, and the next registration tries again.
    """
    endpoint.error = ValueError("reuse_port not supported by socket module")

    with pytest.raises(TapoKasaConnectionError) as err:
        await listener.async_register(DOORBELL, MagicMock())

    assert isinstance(err.value.__cause__, ValueError)
    assert not listener.listening
    await listener.async_register(DOORBELL, MagicMock())
    assert listener.listening


async def test_socket_lost_to_an_error(
    endpoint: FakeEndpoint,
    listener: TapoKasaRingListener,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a socket closed by an error is opened again by the next registration."""
    rings, more = MagicMock(), MagicMock()
    await listener.async_register(DOORBELL, rings)

    endpoint.protocols[0].error_received(OSError(111, "Refused"))
    assert listener.listening
    endpoint.protocols[0].connection_lost(OSError(9, "Bad descriptor"))

    assert not listener.listening
    assert "lost its socket" in caplog.text

    await listener.async_register(OTHER_DOORBELL, more)
    endpoint.protocols[0].connection_lost(None)

    assert listener.listening
    endpoint.send(DOORBELL)
    await _turn()

    rings.assert_called_once_with()


async def test_closed_socket_replaced_before_its_loss(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that the late report of a socket closed on purpose spares its successor."""
    rings = MagicMock()
    unregister = await listener.async_register(DOORBELL, MagicMock())
    unregister()
    await listener.async_register(DOORBELL, rings)
    await _turn()

    assert listener.listening
    endpoint.send(DOORBELL)
    await _turn()

    rings.assert_called_once_with()


async def test_host_given_by_name(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that a name is resolved to the IPv4 addresses the rings come from."""
    rings = MagicMock()
    infos = [
        (socket.AF_INET, socket.SOCK_DGRAM, 17, "", (DOORBELL, 0)),
        (socket.AF_INET, socket.SOCK_DGRAM, 17, "", (OTHER_DOORBELL, 0)),
    ]
    with patch.object(
        asyncio.BaseEventLoop,
        "getaddrinfo",
        autospec=True,
        return_value=infos,
    ) as resolve:
        unregister = await listener.async_register("doorbell.example", rings)

    assert resolve.call_args.args[1:3] == ("doorbell.example", None)
    assert resolve.call_args.kwargs == {
        "family": socket.AF_INET,
        "type": socket.SOCK_DGRAM,
    }
    endpoint.send(OTHER_DOORBELL)
    await _turn()
    rings.assert_called_once_with()

    unregister()
    await _turn()
    assert not listener.listening


@pytest.mark.parametrize("outcome", [socket.gaierror(-2, "Unknown name"), []])
async def test_unresolvable_name(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener, outcome: object
) -> None:
    """Test that a name without an IPv4 address fails before anything is opened."""
    with (
        patch.object(
            asyncio.BaseEventLoop,
            "getaddrinfo",
            autospec=True,
            **(
                {"side_effect": outcome}
                if isinstance(outcome, Exception)
                else {"return_value": outcome}
            ),
        ),
        pytest.raises(TapoKasaConnectionError),
    ):
        await listener.async_register("doorbell.example", MagicMock())

    assert not endpoint.opened


async def test_name_that_cannot_be_encoded(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that a name the IDNA codec refuses fails like an unresolvable one.

    The resolver encodes the name before any lookup, and the codec refuses a
    label beyond 63 characters.
    """

    async def encode(loop: object, host: str, *args: object, **kwargs: object) -> list:
        """Encode the name as the resolver does, which fails first."""
        return [host.encode("idna")]

    with (
        patch.object(
            asyncio.BaseEventLoop, "getaddrinfo", autospec=True, side_effect=encode
        ),
        pytest.raises(TapoKasaConnectionError) as raised,
    ):
        await listener.async_register("a" * 64 + ".invalid", MagicMock())

    assert isinstance(raised.value.__cause__, UnicodeError)
    assert not endpoint.opened


async def test_address_written_in_another_form(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that an address is compared in the form the socket reports."""
    rings = MagicMock()
    await listener.async_register("2001:DB8:0:0::41", rings)

    endpoint.send("2001:db8::41")
    await _turn()

    rings.assert_called_once_with()


async def test_nothing_of_a_datagram_logged(
    endpoint: FakeEndpoint,
    listener: TapoKasaRingListener,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that neither the payload nor the sender of a ring reaches the log."""
    with caplog.at_level(logging.DEBUG):
        unregister = await listener.async_register(DOORBELL, MagicMock())
        endpoint.send(DOORBELL)
        endpoint.send(STRANGER)
        await _turn()
        unregister()

    assert "synthetic-ring-payload" not in caplog.text
    assert DOORBELL not in caplog.text
    assert STRANGER not in caplog.text


@pytest.mark.usefixtures("socket_enabled")
async def test_loopback_ring(unused_udp_port: int) -> None:
    """Test a ring sent through a real socket on the loopback interface."""
    rang = asyncio.Event()
    listener = TapoKasaRingListener(port=unused_udp_port)
    unregister = await listener.async_register("127.0.0.1", rang.set)
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        asyncio.DatagramProtocol, remote_addr=("127.0.0.1", unused_udp_port)
    )
    try:
        transport.sendto(PAYLOAD)
        async with asyncio.timeout(5):
            await rang.wait()
    finally:
        transport.close()
        unregister()
        await asyncio.sleep(0)

    assert not listener.listening


@pytest.mark.usefixtures("socket_enabled")
async def test_loopback_port_taken(unused_udp_port: int) -> None:
    """Test that a port another socket holds alone fails the registration."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as taken:
        taken.bind(("0.0.0.0", unused_udp_port))
        listener = TapoKasaRingListener(port=unused_udp_port)

        with pytest.raises(TapoKasaConnectionError):
            await listener.async_register("127.0.0.1", MagicMock())

    assert not listener.listening


@pytest.mark.skipif(
    sys.platform != "linux", reason="loopback broadcast as Linux routes it"
)
@pytest.mark.usefixtures("socket_enabled")
async def test_loopback_port_shared(unused_udp_port: int) -> None:
    """Test that the ring port is shared with another listener of the host.

    The other socket is bound first, sharing the port as other programs
    waiting for the rings do, and a broadcast from the address of the
    doorbell reaches both sockets.
    """
    rang = asyncio.Event()
    loop = asyncio.get_running_loop()
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
    ):
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        other.bind(("0.0.0.0", unused_udp_port))
        other.setblocking(False)
        listener = TapoKasaRingListener(port=unused_udp_port)
        unregister = await listener.async_register("127.0.0.1", rang.set)
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sender.bind(("127.0.0.1", 0))
        try:
            sender.sendto(PAYLOAD, (LOOPBACK_BROADCAST, unused_udp_port))
            async with asyncio.timeout(5):
                await rang.wait()
                received, _ = await loop.sock_recvfrom(other, len(PAYLOAD))
        finally:
            unregister()
            await asyncio.sleep(0)

    assert received == PAYLOAD
    assert not listener.listening


async def test_unregistration_spares_other_callbacks_of_the_address(
    endpoint: FakeEndpoint, listener: TapoKasaRingListener
) -> None:
    """Test that withdrawing one callback of an address leaves the others."""
    gone, rings = MagicMock(), MagicMock()
    unregister = await listener.async_register(DOORBELL, gone)
    await listener.async_register(DOORBELL, rings)

    unregister()
    endpoint.send(DOORBELL)
    await _turn()

    gone.assert_not_called()
    rings.assert_called_once_with()


async def test_socket_closed_without_error(
    endpoint: FakeEndpoint,
    listener: TapoKasaRingListener,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a socket the system closes quietly is forgotten without a warning."""
    await listener.async_register(DOORBELL, MagicMock())

    endpoint.protocols[0].connection_lost(None)

    assert not listener.listening
    assert "lost its socket" not in caplog.text
