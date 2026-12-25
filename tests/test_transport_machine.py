"""Random histories of the session each transport keeps with a device, on the wire.

Each transport of the client runs unchanged against the wire fake of its
login scheme, through a client session of the HTTP mock that the machine
builds on an event loop of its own. A history sends requests and, between
them, makes the device forget its sessions as their lifetime ends, lets
another client open a session of its own, garbles the next answer the device
sends to a request, or restarts the device, which then forgets its sessions
and breaks the connection of the next request. The device may also be bound
to another account, after which it refuses the credentials of the transport,
until the user enters those of that account, which builds a new transport.

The machine keeps a model of its own: whether the transport holds a
session, whether the device still knows it, and the misbehaviours queued for
the next requests. It tells from it the outcome of each request: the answer
of the device, or the failure the transport documents for a broken
connection, an answer it cannot read or a session the device lost. A
transport forgets its session on the last two and keeps it on the first, so
that it opens a new session for a request only when it holds none: at the
first request, after a failure that made it forget its session, and never
for a request that follows an answer. Once the device refused its
credentials, a transport sends no login any more: every request fails at
once with the refusal, without any traffic.

After every step the device received the handshakes and the logins of the
model, one per session a transport opened, one per refusal of the
credentials and one per other client, so that no failure costs more than one
handshake; a request that opened a session names a session no request named
before, and any other request the session of the request before it; the
requests of a session carry strictly increasing sequence numbers; and the
representations of the transport and of the session it holds show none of
the secrets of the test, the wire fake or the session: the password in any
form a login carries it, the session token, the cookie and the keys.

The requests of the AES scheme carry no sequence number: its machine checks
instead that each request names the token its session was granted. The
cameras of the HTTPS channel and the devices of the SPAKE2+ login keep one
session at a time, so another client that opens one makes the device lose
the session of the transport; the devices of the KLAP and AES schemes keep
both.
"""

import asyncio
from base64 import b64encode
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import ExitStack
from dataclasses import fields, is_dataclass
from enum import StrEnum
from functools import lru_cache
from http import HTTPStatus
import logging
from typing import Any, ClassVar, Final, override
from unittest.mock import patch

from aiohttp import ClientConnectionError, ClientSession
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDialect,
    TapoKasaEncryption,
    spake2p,
)
from custom_components.tapo_kasa.client.crypto import md5_hex, sha256_hex
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
)
from custom_components.tapo_kasa.client.models import TapoKasaCredentials
from custom_components.tapo_kasa.client.spake2p import point_multiply
from custom_components.tapo_kasa.client.transport import (
    TapoKasaTransport,
    create_transport,
)
from hypothesis import settings
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from . import wire_tpap
from .conftest import Wire, connection_of, log_leaks, wire_of
from .fake_device import FakeDevice
from .wire_aes import LOGIN as AES_LOGIN, REQUEST as AES_REQUEST, AesWire
from .wire_klap import HANDSHAKE1, REQUEST as KLAP_REQUEST, KlapWire
from .wire_passthrough import PassthroughWire
from .wire_tpap import FRAME, REGISTER, SEQUENCE_BYTES, TpapWire, sha256_passcode

# Read sent by every request of the histories, and what the devices of each
# dialect answer to it.
SMART_REQUEST: Final = {"method": "get_device_info"}
SMART_RESULT: Final = {"model": "H100"}
CAMERA_REQUEST: Final = {"method": "getDeviceInfo"}
CAMERA_RESULT: Final = {"device_info": {"basic_info": {"device_model": "C200"}}}

# Answers a device garbles: bytes that are neither a signed nor a sealed
# message, and an envelope whose answer is neither encrypted under a key nor
# JSON text.
GARBLED_BYTES: Final = b"garbled answer"
GARBLED_ENVELOPE: Final = {
    "error_code": 0,
    "result": {"response": b64encode(b"garbled").decode()},
}

# Start of the password of each account the device is bound to instead of
# the one of the transport, which the number of the transport ends.
OTHER_PASSWORD: Final = "password-of-another-account-"

# Steps of a history, and seconds a test of a transport may take under the
# nightly profile, whose thousands of histories take about a quarter of an
# hour on a shared runner for the slowest transport.
STEPS: Final = 20
MACHINE_TIMEOUT: Final = 3600

# Logger under which the representations are hunted like records.
LOGGER: Final = __name__

# Product of a point by a scalar, memoized for the logins of the SPAKE2+
# machine. The device draws the same secret at every login and the password
# stays the same, so that only the products by the secret the client draws
# change from one login to the next; the least recently used products, those
# of the earlier secrets of the client, are the first to go.
MULTIPLY: Final = lru_cache(maxsize=64)(point_multiply)


class Misbehaviour(StrEnum):
    """What the device does to the next request instead of answering it."""

    # The answer is garbled.
    GARBLE = "garble"
    # The connection breaks, as the device restarts.
    BREAK = "break"


def _held(value: object) -> Iterator[str]:
    """Yield every secret a session holds, as a representation would show it.

    A text shows as it is, and bytes as their hexadecimal digits, their
    Base64 text and the inside of their own representation. The members of a
    dataclass and the values of a mapping are followed; anything else, such
    as the time a session ends, its counter or its cipher object, shows
    nothing it holds.
    """
    if isinstance(value, str):
        yield value
    elif isinstance(value, bytes):
        yield from (value.hex(), b64encode(value).decode(), repr(value)[2:-1])
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _held(item)
    elif is_dataclass(value) and not isinstance(value, type):
        for member in fields(value):
            yield from _held(getattr(value, member.name))


class TransportMachine[W: Wire](RuleBasedStateMachine):
    """Random history of the session of one transport, checked against a model.

    A subclass names the login scheme and the dialect of the device, the
    error the transport raises for a garbled answer, whether the device
    keeps one session at a time and where the transport keeps its session.
    It also tells the handshakes and the logins the device received and the
    session and sequence number of each request, queues a garbled answer or
    a broken connection for the next request, and binds the device to
    another account, through the wire fake of its scheme. The handshakes a
    refused login costs, as the device counts them, are told as well.
    """

    encryption: ClassVar[TapoKasaEncryption]
    dialect: ClassVar[TapoKasaDialect] = TapoKasaDialect.SMART
    request: ClassVar[JsonObject] = SMART_REQUEST
    result: ClassVar[JsonObject] = SMART_RESULT
    garbled_error: ClassVar[type[TapoKasaError]] = TapoKasaResponseError
    single_session: ClassVar[bool] = False
    session_attribute: ClassVar[str]
    refused_handshakes: ClassVar[int] = 1

    def __init__(self) -> None:
        """Register the device on the HTTP mock and build the transport, without traffic."""
        super().__init__()
        self.loop = asyncio.new_event_loop()
        self.mock = AiohttpClientMocker()
        self.connection = connection_of(self.encryption, self.dialect)
        self.device = FakeDevice(
            self.dialect,
            {self.request["method"]: self.result},
            login_version=self.connection.login_version,
        )
        self.wire = self._wire(wire_of(self.mock, self.device, self.encryption))
        self.session = self.loop.run_until_complete(self._async_session())
        self.transport = self._transport()
        self.answer = {"error_code": 0, "result": self.result}
        # Model: whether the transport holds a session and whether the device
        # still knows it, the misbehaviours queued for the next requests, the
        # handshakes and the logins of every client, the handshakes of the
        # others, the failures that made the transport forget its session,
        # the transports built, the session the last request named, whether
        # the device is bound to the account of the transport and whether
        # the transport met a refusal of its credentials.
        self.holding = False
        self.known = False
        self.queued: deque[Misbehaviour] = deque()
        self.handshakes = 0
        self.logins = 0
        self.others = 0
        self.forgetting = 0
        self.transports = 1
        self.current: str | None = None
        self.bound = True
        self.refused = False

    @override
    def teardown(self) -> None:
        """Close the transport, the client session, then the event loop of the machine.

        The worker threads of the event loop, which compute the keys of the
        logins, are stopped first.
        """
        self.loop.run_until_complete(self._async_close())
        self.loop.run_until_complete(self.loop.shutdown_default_executor())
        self.loop.close()

    async def _async_session(self) -> ClientSession:
        """Return a client session whose requests the HTTP mock of the machine answers."""
        return self.mock.create_session(asyncio.get_running_loop())

    async def _async_close(self) -> None:
        """Close the transport and the client session."""
        await self.transport.async_close()
        await self.session.close()

    def _transport(self) -> TapoKasaTransport:
        """Return a new transport of the scheme to the device, without a session."""
        return create_transport(self.session, self.connection, self.wire.credentials)

    def _wire(self, wire: Wire) -> W:
        """Return the wire fake of the scheme as its own type."""
        raise NotImplementedError

    def _handshakes(self) -> int:
        """Return the number of handshakes the device received."""
        raise NotImplementedError

    def _logins(self) -> int:
        """Return the number of logins the device received, refused ones included."""
        raise NotImplementedError

    def _rebind(self, password: str) -> None:
        """Bind the device to the account of another password."""
        raise NotImplementedError

    def _requests(self) -> list[tuple[str, int | None]]:
        """Return the session and the sequence number of each request received, in order.

        A request of a scheme without sequence numbers has None.
        """
        raise NotImplementedError

    def _garble(self) -> None:
        """Make the device garble its next answer to a request."""
        raise NotImplementedError

    def _break(self) -> None:
        """Make the connection of the next request break."""
        raise NotImplementedError

    def _outcome(self) -> type[TapoKasaError] | None:
        """Return the failure the next request meets in the model, None for an answer.

        The model learns what the request does: a misbehaviour queued is
        used up, and a garbled answer or a session the device lost makes the
        transport forget its session. The device turns a request of a
        session it lost down before running it, which the failure tells.
        """
        misbehaviour = self.queued.popleft() if self.queued else None
        if misbehaviour is Misbehaviour.BREAK:
            return TapoKasaConnectionError
        if misbehaviour is Misbehaviour.GARBLE or not self.known:
            self.holding = False
            self.forgetting += 1
            return self.garbled_error if misbehaviour else TapoKasaSessionLostError
        return None

    @rule()
    def send(self) -> None:
        """Send a request, whose outcome and session the model tells.

        A transport that holds no session and whose credentials the device
        refuses fails with the refusal: the first time on the refused login,
        then at once.
        """
        before = [session for session, _ in self._requests()]
        if not self.holding and not (self.bound and not self.refused):
            if not self.refused:
                self.handshakes += self.refused_handshakes
                self.logins += 1
                self.refused = True
            with pytest.raises(TapoKasaAuthError) as refused:
                self.loop.run_until_complete(self.transport.async_send(self.request))
            assert type(refused.value) is TapoKasaAuthError
            assert [session for session, _ in self._requests()] == before
            return
        if opening := not self.holding:
            self.logins += 1
            self.handshakes += 1
            self.holding = self.known = True
        sent = self.transport.async_send(self.request)
        if (expected := self._outcome()) is None:
            assert self.loop.run_until_complete(sent) == self.answer
        else:
            with pytest.raises(expected) as caught:
                self.loop.run_until_complete(sent)
            assert type(caught.value) is expected
        after = [session for session, _ in self._requests()]
        assert after[:-1] == before
        if opening:
            assert after[-1] not in before
        else:
            assert after[-1] == self.current
        self.current = after[-1]

    @rule()
    def expire(self) -> None:
        """Make the device forget its sessions, as their lifetime ends."""
        self.wire.expire()
        self.known = False

    @rule()
    def garble(self) -> None:
        """Make the device garble its next answer to a request."""
        self._garble()
        self.queued.append(Misbehaviour.GARBLE)

    @rule()
    def restart(self) -> None:
        """Restart the device, which forgets its sessions and breaks the next request."""
        self.wire.expire()
        self._break()
        self.known = False
        self.queued.append(Misbehaviour.BREAK)

    @precondition(lambda machine: machine.bound)
    @rule()
    def rebind(self) -> None:
        """Bind the device to another account, which forgets its sessions."""
        self.wire.expire()
        self._rebind(f"{OTHER_PASSWORD}{self.transports}")
        self.bound = self.known = False

    @precondition(lambda machine: not machine.bound)
    @rule()
    def reauthenticate(self) -> None:
        """Replace the transport by one with the credentials the device is bound to."""
        self.loop.run_until_complete(self.transport.async_close())
        self.transport = self._transport()
        self.transports += 1
        self.holding = self.refused = False
        self.bound = True

    @precondition(lambda machine: not machine.queued)
    @rule()
    def displace(self) -> None:
        """Let another client open a session of its own and send a request.

        A device that keeps one session at a time loses the session of the
        transport. Nothing is queued then, so that the request of the other
        client meets no misbehaviour meant for the transport.
        """
        other = self._transport()
        try:
            assert (
                self.loop.run_until_complete(other.async_send(self.request))
                == self.answer
            )
        finally:
            self.loop.run_until_complete(other.async_close())
        self.handshakes += 1
        self.logins += 1
        self.others += 1
        if self.single_session:
            self.known = False

    @invariant()
    def handshakes_follow_failures(self) -> None:
        """Check the handshakes and the logins: those of the model, at most one per failure.

        A transport sends its first login and one per failure that made it
        forget its session, a refused one included, after which it sends
        none.
        """
        assert self._handshakes() == self.handshakes
        assert self._logins() == self.logins
        assert self.logins - self.others <= self.transports + self.forgetting

    @invariant()
    def sequence_numbers_increase(self) -> None:
        """Check that the requests of each session carry strictly increasing numbers."""
        last: dict[str, int] = {}
        for session, number in self._requests():
            if number is not None:
                assert session not in last or number > last[session]
                last[session] = number

    @invariant()
    def secrets_stay_out_of_representations(self) -> None:
        """Check that the transport and its session show no secret when represented.

        The representations are hunted like records of the log, against the
        wire fake, and searched for what the session holds.
        """
        session = getattr(self.transport, self.session_attribute)
        texts = (repr(self.transport), repr(session))
        assert not log_leaks(
            [logging.makeLogRecord({"name": LOGGER, "msg": text}) for text in texts],
            wire=self.wire,
        )
        assert not [
            secret for secret in _held(session) for text in texts if secret in text
        ]


class AesMachine(TransportMachine[AesWire]):
    """Random history of the session of the AES transport."""

    encryption = TapoKasaEncryption.AES
    session_attribute = "_aes"

    @override
    def _wire(self, wire: Wire) -> AesWire:
        """Return the wire fake of the AES scheme."""
        assert isinstance(wire, AesWire)
        return wire

    @override
    def _handshakes(self) -> int:
        """Return the number of sessions the device opened through a handshake."""
        return self.wire.handshakes

    @override
    def _logins(self) -> int:
        """Return the number of login requests the device received."""
        return self.wire.kinds().count(AES_LOGIN)

    @override
    def _rebind(self, password: str) -> None:
        """Bind the device to the account of another password."""
        self.wire.credentials = TapoKasaCredentials(
            username=self.wire.credentials.username, password=password
        )

    @override
    def _requests(self) -> list[tuple[str, int | None]]:
        """Return the cookie of each secure request, with no sequence number."""
        return [
            (exchange.cookie or "", None)
            for exchange in self.wire.exchanges
            if exchange.kind == AES_REQUEST
        ]

    @override
    def _garble(self) -> None:
        """Make the next secure request answer an envelope no key decrypts."""
        self.wire.fail(AES_REQUEST, GARBLED_ENVELOPE)

    @override
    def _break(self) -> None:
        """Make the connection of the next secure request break."""
        self.wire.fail(AES_REQUEST, ClientConnectionError())

    @invariant()
    def requests_name_the_token_of_their_session(self) -> None:
        """Check that each request names the token its session was granted."""
        tokens = {session.cookie: session.token for session in self.wire.sessions}
        assert all(
            exchange.url.query.get("token") == tokens[exchange.cookie or ""]
            for exchange in self.wire.exchanges
            if exchange.kind == AES_REQUEST
        )


class KlapMachine(TransportMachine[KlapWire]):
    """Random history of the session of the KLAP transport."""

    encryption = TapoKasaEncryption.KLAP
    session_attribute = "_klap"

    @override
    def _wire(self, wire: Wire) -> KlapWire:
        """Return the wire fake of the KLAP scheme."""
        assert isinstance(wire, KlapWire)
        return wire

    @override
    def _handshakes(self) -> int:
        """Return the number of first handshakes the device received."""
        return self.wire.names().count(HANDSHAKE1)

    @override
    def _logins(self) -> int:
        """Return the number of first handshakes, as each starts a login."""
        return self._handshakes()

    @override
    def _rebind(self, password: str) -> None:
        """Bind the device to the account of another password."""
        self.wire.credentials = TapoKasaCredentials(
            username=self.wire.credentials.username, password=password
        )

    @override
    def _requests(self) -> list[tuple[str, int | None]]:
        """Return the cookie and the sequence number of each request."""
        return [
            (exchange.cookie or "", exchange.sequence)
            for exchange in self.wire.exchanges
            if exchange.name == KLAP_REQUEST
        ]

    @override
    def _garble(self) -> None:
        """Make the next request answer bytes that carry no valid signature."""
        self.wire.fail(KLAP_REQUEST, GARBLED_BYTES)

    @override
    def _break(self) -> None:
        """Make the connection of the next request break."""
        self.wire.fail(KLAP_REQUEST, ClientConnectionError())


class PassthroughMachine(TransportMachine[PassthroughWire]):
    """Random history of the session of the camera HTTPS channel."""

    encryption = TapoKasaEncryption.PASSTHROUGH
    dialect = TapoKasaDialect.CAMERA
    request = CAMERA_REQUEST
    result = CAMERA_RESULT
    # An answer its keys cannot read tells the camera lost the session.
    garbled_error = TapoKasaRetryableError
    single_session = True
    session_attribute = "_channel"
    # The camera only counts the sessions it grants.
    refused_handshakes = 0

    @override
    def _wire(self, wire: Wire) -> PassthroughWire:
        """Return the wire fake of the camera HTTPS channel."""
        assert isinstance(wire, PassthroughWire)
        return wire

    @override
    def _handshakes(self) -> int:
        """Return the number of session tokens the camera granted."""
        return self.wire.granted

    @override
    def _logins(self) -> int:
        """Return the number of first requests of a login the camera received."""
        return sum("digest_passwd" not in login for login in self.wire.logins)

    @override
    def _rebind(self, password: str) -> None:
        """Bind the camera to the account of another password, in both its forms."""
        self.wire.credentials = TapoKasaCredentials(
            username=self.wire.credentials.username, password=password
        )
        self.wire.hashed = sha256_hex(password, upper=True)
        self.wire._md5 = md5_hex(password, upper=True)

    @override
    def _requests(self) -> list[tuple[str, int | None]]:
        """Return the session token and the sequence number of each request.

        A request of a clear session carries no sequence number and has None.
        """
        return [
            (request.stok, None if request.seq is None else int(request.seq))
            for request in self.wire.requests
        ]

    @override
    def _garble(self) -> None:
        """Make the next request answer an envelope its keys cannot read."""
        self.wire.fail((HTTPStatus.OK, GARBLED_ENVELOPE))

    @override
    def _break(self) -> None:
        """Make the connection of the next request break."""
        self.wire.fail(ClientConnectionError())


class TpapMachine(TransportMachine[TpapWire]):
    """Random history of the session of the SPAKE2+ transport of a SMART device.

    Both sides of a login compute the products of points of SPAKE2+ in pure
    Python. While the machine runs they take them from a memoized product,
    so that a login only computes those by the secret the client draws for
    it.
    """

    encryption = TapoKasaEncryption.TPAP
    single_session = True
    session_attribute = "_channel"

    def __init__(self) -> None:
        """Build the machine, then memoize the products of points of both sides."""
        super().__init__()
        self.memoized = ExitStack()
        for module in (spake2p, wire_tpap):
            self.memoized.enter_context(
                patch.object(module, "point_multiply", MULTIPLY)
            )

    @override
    def teardown(self) -> None:
        """Tear the machine down, then restore the products of points."""
        try:
            super().teardown()
        finally:
            self.memoized.close()

    @override
    def _wire(self, wire: Wire) -> TpapWire:
        """Return the wire fake of the SPAKE2+ login."""
        assert isinstance(wire, TpapWire)
        return wire

    @override
    def _handshakes(self) -> int:
        """Return the number of logins the device registered."""
        return len(self.wire.steps(REGISTER))

    @override
    def _logins(self) -> int:
        """Return the number of logins the device registered, as each starts one."""
        return self._handshakes()

    @override
    def _rebind(self, password: str) -> None:
        """Bind the device to the account of another password."""
        self.wire.password = password
        self.wire.passcode = sha256_passcode(password)

    @override
    def _requests(self) -> list[tuple[str, int | None]]:
        """Return the session token and the sequence number of each sealed frame.

        The token comes from the path of the request and the number from
        the first bytes of the frame it carried.
        """
        tokens = [
            url.path.removeprefix("/stok=").removesuffix("/ds")
            for url in self.wire.urls
            if url.path.endswith("/ds")
        ]
        return [
            (token, int.from_bytes(frame[:SEQUENCE_BYTES]))
            for token, frame in zip(tokens, self.wire.frames, strict=True)
        ]

    @override
    def _garble(self) -> None:
        """Make the next request answer bytes that are no sealed frame."""
        self.wire.script(FRAME, GARBLED_BYTES)

    @override
    def _break(self) -> None:
        """Make the connection of the next request break."""
        self.wire.script(FRAME, ClientConnectionError())


@pytest.mark.hypothesis
@pytest.mark.timeout(MACHINE_TIMEOUT)
@pytest.mark.parametrize(
    "machine",
    [AesMachine, KlapMachine, PassthroughMachine, TpapMachine],
    ids=["aes", "klap", "passthrough", "tpap"],
)
def test_random_histories_of_a_session(machine: type[TransportMachine[Any]]) -> None:
    """Test each transport over random histories of its session with a device."""
    run_state_machine_as_test(machine, settings=settings(stateful_step_count=STEPS))
