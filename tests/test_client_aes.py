"""Tests for the AES transport of the Tapo / Kasa client.

The transport runs unchanged against AesWire, which plays a SMART device of
the older firmware on the HTTP mock: the RSA key exchange, the login, then
the encrypted requests in front of a FakeDevice. Known answers computed
apart from both sides pin the cipher and the login parameters, and a real
socket shows the length of the handshake as it travels.
"""

import asyncio
from base64 import b64encode
from collections.abc import AsyncGenerator, Generator
from dataclasses import replace
import hashlib
from json import dumps, loads
import logging
import threading
from typing import Any, Final
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import ClientConnectionError, ClientSession, web
from aiohttp.test_utils import TestServer
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from custom_components.tapo_kasa.client import aes, transport as transport_module
from custom_components.tapo_kasa.client.aes import TapoKasaAesTransport
from custom_components.tapo_kasa.client.const import (
    CODE_UNKNOWN_CREDENTIALS,
    LOCKOUT_DELAY,
    RETRY_PAUSE,
)
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.models import (
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaPriority,
    TapoKasaRequest,
)
from custom_components.tapo_kasa.client.protocol import TapoKasaProtocol
from custom_components.tapo_kasa.client.transport import create_transport
from hypothesis import example, given, strategies as st
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from .fake_device import FakeDevice
from .wire_aes import (
    CODE_SESSION,
    HANDSHAKE,
    HOST,
    LOGIN,
    PASSWORD,
    REQUEST,
    USERNAME,
    AesFault,
    AesSealed,
    AesWire,
    login_params,
)

# Logger of the client, whose records the tests inspect.
LOGGER: Final = "custom_components.tapo_kasa"

# A read of the simulated device and its answer.
INFO: Final = {"method": "get_device_info"}
INFO_ANSWER: Final = {"error_code": 0, "result": {"model": "H100"}}

# Exchanges of a first request: handshake, login, request.
OPENING: Final = [HANDSHAKE, LOGIN, REQUEST]

# Key and vector a device hands out in the known answers, and the request
# above encrypted under them with AES-128-CBC, as base64.
MATERIAL: Final = bytes(range(32))
INFO_SEALED: Final = "AoTU/alSJog6QIUAiFg+poqOeIoym5tr6MEsEcHy66o="

# Login parameters computed apart for an account and a password.
VECTOR_USERNAME: Final = "user@example.com"
VECTOR_PASSWORD: Final = "secret"
VECTOR_NAME_DIGEST: Final = "NjNhNzEwNTY5MjYxYTI0YjM3NjYyNzViNzAwMGNlOGQ3YjMyZTJmNw=="
VECTOR_PASSWORD_DIGEST: Final = (
    "ZTVlOWZhMWJhMzFlY2QxYWU4NGY3NWNhYWE0NzRmM2E2NjNmMDVmNA=="
)
VECTOR_PASSWORD_CLEAR: Final = "c2VjcmV0"

# Digest of the account built into the firmware, as a login would name it.
DEFAULT_ACCOUNT_DIGEST: Final = b64encode(
    hashlib.sha1(b"test@tp-link.net", usedforsecurity=False).hexdigest().encode()
).decode()

# Fixtures of the devices that speak this scheme.
AES_FIXTURES: Final = ("hub_h100", "hub_h100_empty", "hub_h100_legacy", "hub_kh100")

# Length in bytes of the handshake body with a 1024-bit key, written compact.
HANDSHAKE_LENGTH: Final = 314

# Connection to a device of the second login version.
CONNECTION: Final = TapoKasaConnection(
    host=HOST,
    port=80,
    encryption=TapoKasaEncryption.AES,
    dialect=TapoKasaDialect.SMART,
    https=False,
    login_version=2,
)


class Clock:
    """Monotonic clock the tests set by hand."""

    def __init__(self) -> None:
        """Start at an arbitrary time."""
        self.now = 5000.0

    def __call__(self) -> float:
        """Return the time set."""
        return self.now


@pytest.fixture
def device() -> FakeDevice:
    """Return the device behind the channel."""
    return FakeDevice(
        TapoKasaDialect.SMART,
        {"get_device_info": {"model": "H100"}, "set_device_info": 0},
    )


@pytest.fixture
def wire(aioclient_mock: AiohttpClientMocker, device: FakeDevice) -> AesWire:
    """Return the device side of the transport, of the second login version."""
    return AesWire(aioclient_mock, device)


@pytest.fixture
def transport(session: ClientSession, wire: AesWire) -> TapoKasaAesTransport:
    """Return the transport under test, without any session yet."""
    return TapoKasaAesTransport(session, wire.connection, wire.credentials)


@pytest.fixture
def clock() -> Generator[Clock]:
    """Replace the clock of the transport by one the test sets."""
    with patch.object(aes, "monotonic", fake := Clock()):
        yield fake


def session_of(transport: TapoKasaAesTransport) -> aes._AesSession:
    """Return the session of a transport that has one."""
    assert (session := transport._aes) is not None
    return session


def inner_of(wire: AesWire, kind: str) -> list[Any]:
    """Return the inner requests of the exchanges of a kind."""
    return [exchange.inner for exchange in wire.exchanges if exchange.kind == kind]


async def test_transport_is_registered(session: ClientSession, wire: AesWire) -> None:
    """Test that the scheme of the connection selects the transport."""
    assert isinstance(
        create_transport(session, wire.connection, wire.credentials, timeout=3.0),
        TapoKasaAesTransport,
    )


async def test_session_is_opened_once(
    transport: TapoKasaAesTransport,
    wire: AesWire,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test that nothing is sent before the first request, then one session."""
    assert aioclient_mock.call_count == 0

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.kinds() == OPENING
    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.kinds() == [*OPENING, REQUEST]
    assert wire.device.wire == [INFO, INFO]


async def test_handshake_as_the_device_expects_it(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test the body of the handshake: compact, bytes, a one-line 1024-bit key."""
    await transport.async_send(INFO)

    handshake = wire.exchanges[0]
    assert str(handshake.url) == f"http://{HOST}/app"
    assert isinstance(handshake.body, bytes)
    assert len(handshake.body) == HANDSHAKE_LENGTH
    assert (
        handshake.body == dumps(loads(handshake.body), separators=(",", ":")).encode()
    )
    assert list(loads(handshake.body)) == ["method", "params"]
    assert loads(handshake.body)["method"] == "handshake"
    assert list(loads(handshake.body)["params"]) == ["key"]
    pem = loads(handshake.body)["params"]["key"]
    lines = pem.split("\n")
    assert lines[0] == "-----BEGIN PUBLIC KEY-----"
    assert lines[2:] == ["-----END PUBLIC KEY-----", ""]
    assert len(lines[1]) == 216
    key = load_pem_public_key(pem.encode())
    assert isinstance(key, RSAPublicKey)
    assert (key.key_size, key.public_numbers().e) == (1024, 65537)
    assert handshake.cookie is None
    assert handshake.headers == {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "requestByApp": "true",
    }


async def test_addresses_cookies_and_token(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test that the login and the requests carry the cookie, the requests the token."""
    await transport.async_send(INFO)
    await transport.async_send(INFO)

    cookie = wire.exchanges[1].cookie
    assert cookie is not None
    assert [
        (str(exchange.url), exchange.cookie, exchange.headers.get("Cookie"))
        for exchange in wire.exchanges
    ] == [
        (f"http://{HOST}/app", None, None),
        (f"http://{HOST}/app", cookie, f"TP_SESSIONID={cookie}"),
        (f"http://{HOST}/app?token=token0001", cookie, f"TP_SESSIONID={cookie}"),
        (f"http://{HOST}/app?token=token0001", cookie, f"TP_SESSIONID={cookie}"),
    ]
    assert all(
        exchange.headers["Content-Type"] == "application/json"
        for exchange in wire.exchanges
    )


async def test_known_answer_of_the_cipher(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test a request encrypted under a known key and vector, byte for byte."""
    wire.material = MATERIAL

    assert await transport.async_send(INFO) == INFO_ANSWER

    request = loads(wire.exchanges[2].body)
    assert request == {
        "method": "securePassthrough",
        "params": {"request": INFO_SEALED},
    }
    assert wire.exchanges[2].body == (
        b'{"method":"securePassthrough","params":{"request":"'
        + INFO_SEALED.encode()
        + b'"}}'
    )


@pytest.mark.parametrize(
    ("login_version", "secret"),
    [
        (2, {"password2": VECTOR_PASSWORD_DIGEST}),
        (3, {"password2": VECTOR_PASSWORD_DIGEST}),
        (1, {"password": VECTOR_PASSWORD_CLEAR}),
        (None, {"password": VECTOR_PASSWORD_CLEAR}),
    ],
    ids=["second", "later", "first", "unknown"],
)
async def test_known_answers_of_the_login(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    login_version: int | None,
    secret: dict[str, str],
) -> None:
    """Test the login parameters of each login version, computed apart."""
    credentials = TapoKasaCredentials(
        username=VECTOR_USERNAME, password=VECTOR_PASSWORD
    )
    wire = AesWire(aioclient_mock, device, credentials, login_version=login_version)
    transport = TapoKasaAesTransport(session, wire.connection, credentials)

    with patch.object(aes, "time", return_value=1700000000.1234):
        assert await transport.async_send(INFO) == INFO_ANSWER

    assert inner_of(wire, LOGIN) == [
        {
            "method": "login_device",
            "params": {"username": VECTOR_NAME_DIGEST} | secret,
            "request_time_milis": 1700000000123,
        }
    ]
    assert login_params(credentials, login_version or 1) == (
        {"username": VECTOR_NAME_DIGEST} | secret
    )


@pytest.mark.parametrize(
    ("timeout", "separate", "renewal"),
    [
        ("86400", False, 85200),
        ("86400", True, 85200),
        ("1440", False, 720),
        ("3600", True, 2400),
        ("2401", False, 1201),
        ("2400", False, 1200),
        (None, False, 85200),
        ("", True, 85200),
        ("0", False, 85200),
        ("-5", False, 85200),
        ("soon", True, 85200),
        ("172800", False, 85200),
        ("9" * 5000, False, 85200),
    ],
    ids=[
        "day",
        "day_cookie",
        "short",
        "hour_cookie",
        "above_twice_the_margin",
        "twice_the_margin",
        "absent",
        "empty",
        "zero",
        "negative",
        "text",
        "two_days",
        "too_long",
    ],
)
async def test_session_lifetime(
    transport: TapoKasaAesTransport,
    wire: AesWire,
    clock: Clock,
    timeout: str | None,
    separate: bool,
    renewal: float,
) -> None:
    """Test that a session is replaced once its lifetime, less a margin, is over."""
    wire.timeout, wire.timeout_cookie = timeout, separate

    await transport.async_send(INFO)
    assert session_of(transport).expiry == clock.now + renewal

    clock.now += renewal - 0.001
    await transport.async_send(INFO)
    assert wire.kinds() == [*OPENING, REQUEST]

    clock.now += 0.001
    await transport.async_send(INFO)
    assert wire.kinds() == [*OPENING, REQUEST, *OPENING]
    assert wire.handshakes == wire.logins == 2


@pytest.mark.parametrize(
    ("name", "kept"),
    [
        ("TP_SESSIONID", True),
        ("SESSIONID", True),
        ("tp_sessionid", True),
        ("PHPSESSIONID", True),
        ("SESSION", False),
    ],
)
async def test_session_cookie_names(
    transport: TapoKasaAesTransport, wire: AesWire, name: str, kept: bool
) -> None:
    """Test that only cookies named after the session are sent back."""
    wire.session_cookie = name
    wire.timeout_cookie = True

    if kept:
        assert await transport.async_send(INFO) == INFO_ANSWER
        assert set(session_of(transport).cookies) == {name}
    else:
        with pytest.raises(TapoKasaRetryableError):
            await transport.async_send(INFO)
    assert all(
        "TIMEOUT" not in exchange.headers.get("Cookie", "")
        for exchange in wire.exchanges
    )


async def test_device_without_session_cookie(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test that a handshake without cookie opens a session nothing names."""
    wire.session_cookie = "OTHER"

    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport.async_send(INFO)

    assert raised.value.code == CODE_SESSION
    assert wire.kinds() == [HANDSHAKE, LOGIN]
    assert transport._aes is None


@pytest.mark.parametrize("separate", [False, True])
async def test_lifetime_from_either_cookie_form(
    transport: TapoKasaAesTransport, wire: AesWire, clock: Clock, separate: bool
) -> None:
    """Test that the lifetime is read from its own cookie and from the session one."""
    wire.timeout, wire.timeout_cookie = "1800", separate

    await transport.async_send(INFO)

    assert session_of(transport).expiry == clock.now + 900
    assert session_of(transport).cookies == {"TP_SESSIONID": wire.exchanges[1].cookie}


async def test_wrong_password(transport: TapoKasaAesTransport, wire: AesWire) -> None:
    """Test that refused credentials cost one login and no other account.

    Every later attempt of the transport fails at once with the same
    refusal, without any exchange: another login would count towards a
    lockout of the device.
    """
    wire.credentials = replace(wire.credentials, password="other-password")

    for _ in range(3):
        with pytest.raises(TapoKasaAuthError) as raised:
            await transport.async_send(INFO)
        assert type(raised.value) is TapoKasaAuthError
        assert (raised.value.code, raised.value.method) == (-1501, "login_device")
        assert wire.kinds() == [HANDSHAKE, LOGIN]
        assert transport._aes is None

    assert {login["params"]["username"] for login in inner_of(wire, LOGIN)} == {
        login_params(transport._credentials, 2)["username"]
    }
    # The account built into the firmware is never tried.
    assert DEFAULT_ACCOUNT_DIGEST not in str(wire.exchanges)
    assert not any(
        exchange.answer == b'{"error_code":9999}' for exchange in wire.exchanges
    )


async def test_device_takes_no_second_login_on_a_session(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test the reason for a handshake per attempt: a refused login spoils a session."""
    bound = wire.credentials
    wire.credentials = replace(bound, password="other-password")
    opened = await transport._async_handshake()
    with pytest.raises(TapoKasaAuthError):
        await transport._async_login(opened, USERNAME)

    wire.credentials = bound
    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport._async_login(opened, USERNAME)

    assert (raised.value.code, raised.value.method) == (CODE_SESSION, "login_device")


@pytest.mark.parametrize(
    ("typed", "tried"),
    [
        ("  User@Example.COM ", 2),
        ("user@example.com", 1),
    ],
    ids=["typed_otherwise", "as_bound"],
)
async def test_user_name_forms(
    session: ClientSession,
    wire: AesWire,
    clock: Clock,
    typed: str,
    tried: int,
) -> None:
    """Test that the trimmed lower-case user name is tried once, then kept."""
    transport = TapoKasaAesTransport(
        session,
        wire.connection,
        TapoKasaCredentials(username=typed, password=PASSWORD),
    )

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.kinds() == [HANDSHAKE, LOGIN] * tried + [REQUEST]
    assert transport._usernames == ("user@example.com",)

    clock.now += 86400
    await transport.async_send(INFO)
    assert wire.kinds()[-3:] == OPENING
    assert wire.handshakes == tried + 1


async def test_both_user_name_forms_refused(
    session: ClientSession, wire: AesWire
) -> None:
    """Test that the credentials are refused once every user name form was."""
    transport = TapoKasaAesTransport(
        session,
        wire.connection,
        TapoKasaCredentials(username="Someone@Example.com", password=PASSWORD),
    )

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(INFO)

    assert raised.value.code == -1501
    assert wire.kinds() == [HANDSHAKE, LOGIN, HANDSHAKE, LOGIN]
    assert transport._usernames == ("Someone@Example.com", "someone@example.com")


async def test_answer_in_clear_text(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test that firmware answering in clear JSON inside the envelope is read."""
    wire.clear = True

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.kinds() == [*OPENING, REQUEST]


@pytest.mark.parametrize(
    "reply",
    [
        {"error_code": 0, "result": {"response": "%%% not base64"}},
        {"error_code": 0, "result": {"response": "AAAAAAAAAAAAAAAAAAAAAA=="}},
        {"error_code": 0, "result": {"response": "[1, 2]"}},
        {"error_code": 0, "result": {"response": ""}},
    ],
    ids=["garbage", "wrong_padding", "json_array", "empty"],
)
async def test_unreadable_answer_forgets_the_session(
    transport: TapoKasaAesTransport, wire: AesWire, reply: AesFault
) -> None:
    """Test that an answer that neither decrypts nor reads as JSON is refused."""
    await transport.async_send(INFO)
    wire.fail(REQUEST, reply)

    with pytest.raises(TapoKasaResponseError):
        await transport.async_send(INFO)

    assert transport._aes is None
    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.kinds() == [*OPENING, REQUEST, *OPENING]


@pytest.mark.parametrize(
    "reply",
    [
        {"error_code": -1003},
        {"error_code": 0, "result": {}},
        {"error_code": 0, "result": "text"},
        {"error_code": -1002, "result": {"response": 7}},
    ],
)
async def test_envelope_without_answer_is_returned(
    transport: TapoKasaAesTransport, wire: AesWire, reply: AesFault
) -> None:
    """Test that an envelope without an answer goes to the caller as it is."""
    await transport.async_send(INFO)
    wire.fail(REQUEST, reply)

    assert await transport.async_send(INFO) == reply
    assert transport._aes is not None


@pytest.mark.parametrize("code", [9999, -40401, 1003, -1501, 1111, -1005])
async def test_lost_session_is_forgotten(
    transport: TapoKasaAesTransport, wire: AesWire, code: int
) -> None:
    """Test that a lost session, or credentials it lost, open a new one next time.

    The envelope refused the request before the device ran it, which the
    error tells.
    """
    await transport.async_send(INFO)
    wire.fail(REQUEST, {"error_code": code})

    with pytest.raises(TapoKasaSessionLostError) as raised:
        await transport.async_send(INFO)

    assert (raised.value.code, raised.value.method) == (code, "get_device_info")
    assert transport._aes is None
    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.kinds() == [*OPENING, REQUEST, *OPENING]


async def test_write_refused_by_its_envelope_sent_again_once(
    transport: TapoKasaAesTransport, wire: AesWire, device: FakeDevice
) -> None:
    """Test that a write whose envelope the device refused goes again on a new session.

    The device ran nothing: the write is sent once more after a new login,
    and runs once. A second refusal ends the write.
    """
    protocol = TapoKasaProtocol(
        transport, TapoKasaDialect.SMART, pause=(pause := AsyncMock())
    )
    await protocol.async_call("get_device_info")
    wire.fail(REQUEST, {"error_code": 9999})

    assert (
        await protocol.async_call(
            "set_device_info", {"device_on": True}, priority=TapoKasaPriority.WRITE
        )
        == {}
    )
    assert wire.kinds() == [*OPENING, REQUEST, *OPENING]
    pause.assert_awaited_once_with(RETRY_PAUSE)

    wire.fail(REQUEST, {"error_code": -40401}, {"error_code": -40401})

    with pytest.raises(TapoKasaSessionLostError):
        await protocol.async_call(
            "set_device_info", {"device_on": True}, priority=TapoKasaPriority.WRITE
        )

    assert wire.kinds() == [*OPENING, REQUEST, *OPENING, REQUEST, *OPENING]
    assert len(device.requests("set_device_info")) == 1


async def test_session_forgotten_by_the_device(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test that the request layer repeats a read once on a new session."""
    protocol = TapoKasaProtocol(
        transport, TapoKasaDialect.SMART, pause=(pause := AsyncMock())
    )
    requests = [TapoKasaRequest(method="get_device_info")]

    assert await protocol.async_query(requests) == [{"model": "H100"}]
    wire.expire()
    assert await protocol.async_query(requests) == [{"model": "H100"}]

    assert wire.kinds() == [*OPENING, REQUEST, *OPENING]
    assert wire.exchanges[3].answer == b'{"error_code":9999}'
    pause.assert_awaited_once_with(RETRY_PAUSE)


async def test_scheme_moved_when_session_lost(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test a device that restarts on firmware of the SPAKE2+ login while in use.

    The request layer opens a new session for the read the device no longer
    knows, and the handshake of that session names the new scheme, which
    ends the read instead of another attempt.
    """
    protocol = TapoKasaProtocol(
        transport, TapoKasaDialect.SMART, pause=(pause := AsyncMock())
    )
    requests = [TapoKasaRequest(method="get_device_info")]
    assert await protocol.async_query(requests) == [{"model": "H100"}]
    wire.expire()
    wire.spake_only = True

    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await protocol.async_query(requests)

    assert raised.value.scheme is TapoKasaEncryption.TPAP
    assert wire.kinds() == [*OPENING, REQUEST, HANDSHAKE]
    pause.assert_awaited_once_with(RETRY_PAUSE)


async def test_scheme_moved_to_spake2p(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test that firmware turning the first handshake down names the SPAKE2+ scheme."""
    wire.spake_only = True

    for _ in range(2):
        with pytest.raises(TapoKasaUnsupportedError) as raised:
            await transport.async_send(INFO)
        assert raised.value.scheme is TapoKasaEncryption.TPAP

    assert wire.kinds() == [HANDSHAKE, HANDSHAKE]


async def test_scheme_moved_while_in_use(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test a device updated to the SPAKE2+ login after sessions went through.

    The code of unknown credentials in the answer to a handshake names the
    new scheme whenever it comes, so the device is identified again rather
    than handshaken with on every request.
    """
    await transport.async_send(INFO)
    transport.reset()
    assert await transport.async_send(INFO) == INFO_ANSWER
    wire.spake_only = True
    transport.reset()

    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await transport.async_send(INFO)

    assert raised.value.scheme is TapoKasaEncryption.TPAP
    assert wire.kinds() == [*OPENING, *OPENING, HANDSHAKE]
    assert transport._aes is None


async def test_unknown_credentials_at_a_later_login(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test that the code of unknown credentials at a login tells a lost session."""
    await transport.async_send(INFO)
    transport.reset()
    wire.fail(LOGIN, {"error_code": CODE_UNKNOWN_CREDENTIALS})

    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport.async_send(INFO)

    assert type(raised.value) is TapoKasaRetryableError
    assert (raised.value.code, raised.value.method) == (
        CODE_UNKNOWN_CREDENTIALS,
        "login_device",
    )
    assert transport._aes is None


async def test_unknown_credentials_at_the_first_login(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test that the handshake that just succeeded makes the code a lost session."""
    wire.fail(LOGIN, {"error_code": CODE_UNKNOWN_CREDENTIALS})

    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport.async_send(INFO)

    assert (raised.value.code, raised.value.method) == (
        CODE_UNKNOWN_CREDENTIALS,
        "login_device",
    )


@pytest.mark.parametrize(
    ("fault", "error", "code"),
    [
        (500, TapoKasaConnectionError, None),
        (503, TapoKasaConnectionError, None),
        (403, TapoKasaResponseError, None),
        (404, TapoKasaResponseError, None),
        (204, TapoKasaResponseError, None),
        (b"", TapoKasaResponseError, None),
        (b"<html><body>200 OK</body></html>", TapoKasaResponseError, None),
        (b"[]", TapoKasaResponseError, None),
        ({"error_code": 0}, TapoKasaResponseError, None),
        ({"error_code": "0", "result": {"key": "x"}}, TapoKasaResponseError, None),
        ({"result": "text"}, TapoKasaResponseError, None),
        ({"error_code": 0, "result": {}}, TapoKasaResponseError, None),
        ({"error_code": 0, "result": {"key": 7}}, TapoKasaResponseError, None),
        ({"error_code": 0, "result": {"key": "%%%"}}, TapoKasaResponseError, None),
        (
            {"error_code": 0, "result": {"key": b64encode(bytes(127)).decode()}},
            TapoKasaResponseError,
            None,
        ),
        # A key as long as the RSA key of the client but beyond its modulus,
        # which never decrypts. A key of zeros would not do: its wrong padding
        # decrypts to random bytes, 32 of them for about one client key in a
        # hundred, which then pass for an AES key and its vector.
        (
            {"error_code": 0, "result": {"key": b64encode(b"\xff" * 128).decode()}},
            TapoKasaResponseError,
            None,
        ),
        ({"error_code": 9999}, TapoKasaRetryableError, 9999),
        ({"error_code": -1501}, TapoKasaAuthError, -1501),
        ({"error_code": -1010}, TapoKasaDeviceError, -1010),
        (TimeoutError(), TapoKasaTimeoutError, None),
        (ClientConnectionError(), TapoKasaConnectionError, None),
    ],
)
async def test_handshake_failures(
    transport: TapoKasaAesTransport,
    wire: AesWire,
    fault: AesFault,
    error: type[TapoKasaError],
    code: int | None,
) -> None:
    """Test every way a handshake can fail, and the recovery that follows.

    Refused credentials allow no recovery on the transport.
    """
    wire.fail(HANDSHAKE, fault)

    with pytest.raises(TapoKasaError) as raised:
        await transport.async_send(INFO)

    assert type(raised.value) is error
    assert getattr(raised.value, "code", None) == code
    assert wire.kinds() == [HANDSHAKE]
    assert transport._aes is None
    await _assert_recovery(transport, wire, error, [HANDSHAKE])


async def test_handshake_key_of_another_length(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test that a key that decrypts to anything but 32 bytes is unusable."""
    wire.material = bytes(16)

    with pytest.raises(TapoKasaResponseError):
        await transport.async_send(INFO)

    assert wire.kinds() == [HANDSHAKE]


@pytest.mark.parametrize(
    ("fault", "error", "code"),
    [
        (500, TapoKasaConnectionError, None),
        (404, TapoKasaResponseError, None),
        (b"not json", TapoKasaResponseError, None),
        ({"error_code": 9999}, TapoKasaRetryableError, 9999),
        ({"error_code": -40401}, TapoKasaRetryableError, -40401),
        ({"error_code": -1501}, TapoKasaAuthError, -1501),
        ({"error_code": 1111}, TapoKasaAuthError, 1111),
        ({"error_code": -1005}, TapoKasaAuthError, -1005),
        ({"error_code": -40209}, TapoKasaDeviceError, -40209),
        ({"error_code": 0}, TapoKasaResponseError, None),
        ({"error_code": 0, "result": {}}, TapoKasaResponseError, None),
        ({"error_code": 0, "result": {"response": "%%%"}}, TapoKasaResponseError, None),
        (AesSealed(b'{"error_code":-1501}'), TapoKasaAuthError, -1501),
        (AesSealed(b'{"error_code":0,"result":{}}'), TapoKasaResponseError, None),
        (
            AesSealed(b'{"error_code":0,"result":{"token":""}}'),
            TapoKasaResponseError,
            None,
        ),
        (
            AesSealed(b'{"error_code":0,"result":{"token":7}}'),
            TapoKasaResponseError,
            None,
        ),
        (AesSealed(b'{"error_code":"bad"}'), TapoKasaResponseError, None),
        (TimeoutError(), TapoKasaTimeoutError, None),
        (ClientConnectionError(), TapoKasaConnectionError, None),
    ],
)
async def test_login_failures(
    transport: TapoKasaAesTransport,
    wire: AesWire,
    fault: AesFault,
    error: type[TapoKasaError],
    code: int | None,
) -> None:
    """Test every way a login can fail, and the recovery that follows.

    Refused credentials allow no recovery on the transport.
    """
    wire.fail(LOGIN, fault)

    with pytest.raises(TapoKasaError) as raised:
        await transport.async_send(INFO)

    assert type(raised.value) is error
    assert getattr(raised.value, "code", None) == code
    assert wire.kinds() == [HANDSHAKE, LOGIN]
    assert transport._aes is None
    await _assert_recovery(transport, wire, error, [HANDSHAKE, LOGIN])


async def _assert_recovery(
    transport: TapoKasaAesTransport,
    wire: AesWire,
    error: type[TapoKasaError],
    before: list[str],
) -> None:
    """Check the attempt that follows a failure of the opening of a session.

    After refused credentials it fails at once without any exchange, and
    any other failure leaves the next attempt free to open a session.
    """
    if issubclass(error, TapoKasaAuthError):
        with pytest.raises(TapoKasaAuthError):
            await transport.async_send(INFO)
        assert wire.kinds() == before
    else:
        assert await transport.async_send(INFO) == INFO_ANSWER
        assert wire.kinds() == [*before, *OPENING]


@pytest.mark.parametrize(
    ("kind", "fault", "seconds", "code"),
    [
        (LOGIN, {"error_code": -40404}, 0, -40404),
        (
            LOGIN,
            AesSealed(b'{"error_code":-2101,"error_info":{"lockedMinute":2}}'),
            120,
            -2101,
        ),
        (LOGIN, {"error_code": -1501, "data": {"sec_left": 45}}, 45, -40404),
        (HANDSHAKE, {"error_code": -2101}, 0, -2101),
    ],
    ids=["untold", "minutes", "seconds", "handshake"],
)
async def test_lockout(
    session: ClientSession,
    wire: AesWire,
    kind: str,
    fault: AesFault,
    seconds: int,
    code: int,
) -> None:
    """Test a lockout announced to a session, and the silence kept meanwhile.

    It ends the opening at once, whatever form of the user name is left to
    try, and no exchange reaches the device while it lasts, whatever
    transport would send it. One of unknown length is raised with the delay
    the client assumes, which it lasts.
    """
    transport = TapoKasaAesTransport(
        session,
        wire.connection,
        TapoKasaCredentials(username="  User@Example.COM ", password=PASSWORD),
    )
    wire.fail(kind, fault)

    with patch.object(transport_module, "monotonic", return_value=500.0) as clock:
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport.async_send(INFO)
        assert (raised.value.seconds, raised.value.code, raised.value.method) == (
            seconds or LOCKOUT_DELAY,
            code,
            "handshake" if kind == HANDSHAKE else "login_device",
        )
        exchanged = wire.kinds()
        assert exchanged == ([HANDSHAKE] if kind == HANDSHAKE else [HANDSHAKE, LOGIN])

        clock.return_value += (seconds or LOCKOUT_DELAY) - 1
        for attempt in (
            transport,
            TapoKasaAesTransport(session, wire.connection, wire.credentials),
        ):
            with pytest.raises(TapoKasaLockoutError) as raised:
                await attempt.async_send(INFO)
            assert (raised.value.seconds, raised.value.code) == (1, code)
        with pytest.raises(TapoKasaLockoutError):
            await transport.async_handshake()
        assert wire.kinds() == exchanged

        clock.return_value += 1
        assert await transport.async_send(INFO) == INFO_ANSWER


async def test_login_answer_in_clear_text(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test that a token granted in clear JSON inside the envelope is taken."""
    wire.fail(
        LOGIN,
        {"error_code": 0, "result": {"response": '{"result":{"token":"clear"}}'}},
    )

    with pytest.raises(TapoKasaRetryableError):
        await transport.async_send(INFO)

    assert wire.exchanges[2].url.query["token"] == "clear"


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        (500, TapoKasaConnectionError),
        (404, TapoKasaResponseError),
        (b"", TapoKasaResponseError),
        (b"<html></html>", TapoKasaResponseError),
        (TimeoutError(), TapoKasaTimeoutError),
        (ClientConnectionError(), TapoKasaConnectionError),
    ],
)
async def test_request_failures_keep_the_session(
    transport: TapoKasaAesTransport,
    wire: AesWire,
    fault: AesFault,
    error: type[TapoKasaError],
) -> None:
    """Test that a failure of the exchange of a request leaves the session in place.

    The device identifies the session by its cookie and its token, so the
    next request goes out under it without a new handshake.
    """
    await transport.async_send(INFO)
    wire.fail(REQUEST, fault)

    with pytest.raises(error):
        await transport.async_send(INFO)

    assert transport._aes is not None
    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.kinds() == [*OPENING, REQUEST, REQUEST]


async def test_child_out_of_reach_times_out(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a hub that never answers a relayed write times the request out."""
    hub = FakeDevice.load("hub_h100")
    wire = AesWire(aioclient_mock, hub)
    transport = TapoKasaAesTransport(session, wire.connection, wire.credentials)
    child_id = next(iter(hub.children))
    hub.offline(child_id)

    with pytest.raises(TapoKasaTimeoutError):
        await transport.async_send(
            {
                "method": "control_child",
                "params": {
                    "device_id": child_id,
                    "requestData": {"method": "set_device_info", "params": {}},
                },
            }
        )

    assert transport._aes is not None
    assert wire.kinds() == OPENING
    assert wire.exchanges[-1].status == 0
    assert (await transport.async_send(INFO))["error_code"] == 0
    assert wire.kinds() == [*OPENING, REQUEST]


async def test_requests_never_overlap(
    transport: TapoKasaAesTransport, wire: AesWire
) -> None:
    """Test that concurrent requests share one session, one exchange at a time."""
    answers = await asyncio.gather(*(transport.async_send(INFO) for _ in range(3)))

    assert answers == [INFO_ANSWER] * 3
    assert wire.kinds() == [*OPENING, REQUEST, REQUEST]


async def test_reset_and_close(transport: TapoKasaAesTransport, wire: AesWire) -> None:
    """Test that a reset or a close forgets the session without any traffic."""
    await transport.async_send(INFO)
    transport.reset()
    transport.reset()
    assert transport._aes is None
    assert wire.kinds() == OPENING

    await transport.async_send(INFO)
    await transport.async_close()
    assert transport._aes is None
    assert wire.kinds() == [*OPENING, *OPENING]
    assert transport.media_hash is None


async def test_time_limit_is_handed_to_every_exchange(
    session: ClientSession, wire: AesWire
) -> None:
    """Test that every exchange runs under the time limit of the transport."""
    transport = TapoKasaAesTransport(
        session, wire.connection, wire.credentials, timeout=2.5
    )

    with patch.object(aes, "async_post", wraps=aes.async_post) as post:
        await transport.async_send(INFO)

    assert [call.kwargs["timeout"] for call in post.call_args_list] == [2.5] * 3


async def test_key_pair_is_made_once_outside_the_event_loop(
    session: ClientSession, wire: AesWire
) -> None:
    """Test that the RSA key is generated once, in a worker thread."""
    threads: list[threading.Thread] = []
    make = aes.rsa_private_key

    def recorded(bits: int) -> Any:
        """Record the thread that generates a key and generate it."""
        threads.append(threading.current_thread())
        return make(bits)

    aes._client_key.cache_clear()
    try:
        with patch.object(aes, "rsa_private_key", recorded):
            for _ in range(2):
                transport = TapoKasaAesTransport(
                    session, wire.connection, wire.credentials
                )
                await transport.async_send(INFO)
                await transport.async_close()
    finally:
        aes._client_key.cache_clear()

    assert len(threads) == 1
    assert threads[0] is not threading.main_thread()
    assert wire.exchanges[0].body == wire.exchanges[3].body


async def test_secrets_stay_out_of_logs_and_representations(
    transport: TapoKasaAesTransport,
    wire: AesWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that no secret of a session shows in the log or in a representation."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)

    await transport.async_send(INFO)
    wire.expire()
    with pytest.raises(TapoKasaRetryableError):
        await transport.async_send(INFO)
    await transport.async_send(INFO)

    session_state = session_of(transport)
    secrets = [
        PASSWORD,
        b64encode(PASSWORD.encode()).decode(),
        login_params(wire.credentials, 2)["password2"],
        session_state.token or "",
        *session_state.cookies.values(),
        session_state.cipher.key.hex(),
        b64encode(session_state.cipher.key).decode(),
    ]
    texts = [
        caplog.text,
        repr(transport),
        repr(session_state),
        repr(session_state.cipher),
        repr(aes._client_key()),
    ]
    assert "AES session opened with 192.0.2.30" in caplog.text
    for secret in secrets:
        assert secret
        for text in texts:
            assert secret not in text


@given(
    st.text(min_size=1, max_size=40),
    st.text(max_size=40),
    st.sampled_from([None, 0, 1, 2, 3]),
)
@example("user@example.com", "secret", 2)
def test_login_parameters_agree_with_the_device(
    username: str, password: str, version: int | None
) -> None:
    """Test that the client sends what an independent device model expects."""
    credentials = TapoKasaCredentials(username=username, password=password)
    transport = TapoKasaAesTransport(
        MagicMock(spec=ClientSession),
        replace(CONNECTION, login_version=version),
        credentials,
    )

    assert {
        "username": aes._encoded(aes.sha1_hex(transport._usernames[0]))
    } | transport._secret == login_params(credentials, version or 1)


@pytest.fixture
async def real_session(socket_enabled: None) -> AsyncGenerator[ClientSession]:
    """Return a session on real sockets."""
    async with ClientSession() as client_session:
        yield client_session


async def test_handshake_length_on_a_real_socket(
    real_session: ClientSession,
) -> None:
    """Test that the handshake travels with its exact length, not in chunks."""
    received: list[tuple[str | None, str | None, int]] = []

    async def handler(request: web.Request) -> web.Response:
        """Record how the handshake was sent and fail it as a server error."""
        received.append(
            (
                request.headers.get("Content-Length"),
                request.headers.get("Transfer-Encoding"),
                len(await request.read()),
            )
        )
        return web.Response(status=500)

    app = web.Application()
    app.router.add_post("/app", handler)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    try:
        assert server.port is not None
        transport = TapoKasaAesTransport(
            real_session,
            replace(CONNECTION, host="127.0.0.1", port=server.port),
            TapoKasaCredentials(username=USERNAME, password=PASSWORD),
        )
        with pytest.raises(TapoKasaConnectionError):
            await transport.async_send(INFO)
    finally:
        await server.close()

    assert received == [(str(HANDSHAKE_LENGTH), None, HANDSHAKE_LENGTH)]


@pytest.mark.parametrize("fixture", AES_FIXTURES)
async def test_hub_fixtures_on_the_wire(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, fixture: str
) -> None:
    """Test that every hub fixture of the scheme answers through a real session."""
    hub = FakeDevice.load(fixture)
    wire = AesWire(aioclient_mock, hub, login_version=hub.login_version)
    transport = TapoKasaAesTransport(session, wire.connection, wire.credentials)

    assert hub.encryption == "aes"
    assert await transport.async_send({"method": "get_device_info"}) == {
        "error_code": 0,
        "result": hub.identity,
    }
    assert wire.kinds() == OPENING
