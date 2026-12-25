"""Tests for the transport base class and the transport registry of the client."""

import asyncio
from collections.abc import Generator
from dataclasses import replace
from functools import partial
import inspect
from json import dumps, loads
import logging
from math import ceil
from typing import Any, Final, cast, override
from unittest.mock import AsyncMock, patch

from aiohttp import ClientSession
from custom_components.tapo_kasa.client import transport as transport_module
from custom_components.tapo_kasa.client.const import (
    DEFAULT_SESSION_LIFETIME,
    DEFAULT_TIMEOUT,
    LIFETIME_COOKIE,
    LOCKOUT_CODES,
    LOCKOUT_DELAY,
)
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.http import encode_json
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
)
from custom_components.tapo_kasa.client.transport import (
    DISCOVER_PARAMS,
    TapoKasaEnvelopeCipher,
    TapoKasaTransport,
    async_login_request,
    create_transport,
    lockout_of,
    login_codes,
    login_result,
    register_transport,
    session_renewal,
    spake_offer,
    suspend,
    suspension,
)
from hypothesis import example, given, strategies as st
import pytest
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from .conftest import logged
from .strategies import DECODED_VALUES

# Connection and account of the synthetic device the transports are built for.
CONNECTION: Final = TapoKasaConnection(
    host="192.0.2.10",
    port=443,
    encryption=TapoKasaEncryption.PASSTHROUGH,
    dialect=TapoKasaDialect.CAMERA,
    https=True,
)
CREDENTIALS: Final = TapoKasaCredentials(
    username="admin", password="synthetic-password"
)

# Key and vector of the known answer of the envelope, the request it seals
# and the base64 of that request encrypted under them with AES-128-CBC,
# computed apart from the client.
ENVELOPE_KEY: Final = bytes(range(16))
ENVELOPE_VECTOR: Final = bytes(range(16, 32))
ENVELOPE_REQUEST: Final = {"method": "get_device_info"}
ENVELOPE_SEALED: Final = "AoTU/alSJog6QIUAiFg+poqOeIoym5tr6MEsEcHy66o="

# Login replies made of the members where firmware puts the details of a
# refusal.
DETAILS: Final = st.dictionaries(
    st.sampled_from(["code", "sec_left", "lockedMinute", "remainAttempts", "stok"]),
    st.integers(-(10**12), 10**12) | DECODED_VALUES,
    max_size=4,
)
REPLIES: Final = st.fixed_dictionaries(
    {},
    optional={
        "error_code": st.sampled_from([0, -1, -2101, -40401, -40404, 1003])
        | DECODED_VALUES,
        "error_info": DETAILS | DECODED_VALUES,
        "data": DETAILS,
        "result": st.fixed_dictionaries({}, optional={"data": DETAILS, "tpap": DETAILS})
        | DECODED_VALUES,
    },
)


class EchoTransport(TapoKasaTransport):
    """Transport that answers every request with itself and counts its resets."""

    resets = 0

    @override
    async def async_send(self, request: JsonObject) -> JsonObject:
        """Return the request as the answer."""
        return request

    @override
    def reset(self) -> None:
        """Count the reset."""
        self.resets += 1


@pytest.fixture(autouse=True)
def registry() -> Generator[dict[TapoKasaEncryption, type[TapoKasaTransport]]]:
    """Run each test on an empty registry and restore the real one afterwards."""
    with patch.dict(transport_module._REGISTRY, clear=True) as patched:
        yield patched


def test_base_class_is_abstract() -> None:
    """Test that the base class leaves its two operations to the transports.

    An abstract class cannot be instantiated until both are defined.
    """
    assert inspect.isabstract(TapoKasaTransport)
    assert TapoKasaTransport.__abstractmethods__ == {"async_send", "reset"}


async def test_defaults(session: ClientSession) -> None:
    """Test what a transport inherits: stored parameters, close and media hash."""
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)

    assert transport._session is session
    assert transport._connection is CONNECTION
    assert transport._credentials is CREDENTIALS
    assert transport._timeout == DEFAULT_TIMEOUT
    assert isinstance(transport._lock, asyncio.Lock)
    assert transport.media_hash is None
    assert await transport.async_send({"method": "getDeviceInfo"}) == {
        "method": "getDeviceInfo"
    }

    await transport.async_close()
    await transport.async_close()

    assert transport.resets == 2
    assert not session.closed


def test_register_returns_the_class(
    registry: dict[TapoKasaEncryption, type[TapoKasaTransport]],
) -> None:
    """Test that the decorator registers the class and leaves it unchanged."""
    assert register_transport(TapoKasaEncryption.KLAP)(EchoTransport) is EchoTransport
    assert registry == {TapoKasaEncryption.KLAP: EchoTransport}


def test_create_transport(session: ClientSession) -> None:
    """Test that the factory builds the class registered for the encryption."""
    register_transport(TapoKasaEncryption.PASSTHROUGH)(EchoTransport)

    transport = create_transport(session, CONNECTION, CREDENTIALS, timeout=3.5)

    assert type(transport) is EchoTransport
    assert transport._session is session
    assert transport._connection is CONNECTION
    assert transport._credentials is CREDENTIALS
    assert transport._timeout == 3.5
    assert (
        create_transport(session, CONNECTION, CREDENTIALS)._timeout == DEFAULT_TIMEOUT
    )


def test_create_transport_unregistered(session: ClientSession) -> None:
    """Test that an encryption without a transport is reported as unsupported."""
    register_transport(TapoKasaEncryption.KLAP)(EchoTransport)

    with pytest.raises(TapoKasaUnsupportedError) as raised:
        create_transport(session, CONNECTION, CREDENTIALS)

    assert raised.value.scheme == "passthrough"
    assert "passthrough" not in str(raised.value)


@pytest.mark.parametrize(
    ("connection", "authority", "origin"),
    [
        (CONNECTION, "192.0.2.10:443", "https://192.0.2.10:443"),
        (
            replace(CONNECTION, port=80, https=False),
            "192.0.2.10:80",
            "http://192.0.2.10:80",
        ),
        (
            replace(CONNECTION, host="2001:db8::10", port=4433),
            "[2001:db8::10]:4433",
            "https://[2001:db8::10]:4433",
        ),
        (
            replace(CONNECTION, host="camera.example", https=False),
            "camera.example:443",
            "http://camera.example:443",
        ),
    ],
    ids=["https", "http", "ipv6", "host_name"],
)
def test_address(
    session: ClientSession, connection: TapoKasaConnection, authority: str, origin: str
) -> None:
    """Test the address of a device: port written out, IPv6 between brackets."""
    transport = EchoTransport(session, connection, CREDENTIALS)

    assert (transport._authority, transport._origin) == (authority, origin)


@pytest.mark.parametrize(
    ("reply", "result", "codes"),
    [
        ({"error_code": 0, "result": {"stok": "t"}}, {"stok": "t"}, (0,)),
        ({"result": {}}, {}, ()),
        ({"error_code": None, "result": {"a": 1}}, {"a": 1}, ()),
        ({"error_code": 0}, None, (0,)),
        ({"error_code": 0, "result": "text"}, None, (0,)),
        (
            {"error_code": -40413, "result": {"data": {"code": -40401}}},
            None,
            (-40401, -40413),
        ),
        ({}, None, ()),
        (
            {
                "error_code": -40401,
                "error_info": {"code": -1},
                "data": {"code": -40404},
                "result": {"code": -2, "data": {"code": -60502}},
            },
            None,
            (-1, -40404, -2, -60502, -40401),
        ),
        (
            {
                "error_code": "-1",
                "data": {"code": True},
                "result": {"code": 1.5, "data": "text"},
            },
            None,
            (),
        ),
    ],
)
def test_login_reply_readers(
    reply: JsonObject, result: JsonObject | None, codes: tuple[int, ...]
) -> None:
    """Test the result of a granting reply and the codes of any reply, in order."""
    assert login_result(reply) == result
    assert login_codes(reply) == codes


async def test_login_step(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test one login request: its address, its body, its headers and its reply.

    A device of the camera dialect gets it on a connection of its own.
    """
    reply = {"error_code": -40413, "result": {"data": {"sec_left": 0, "time": 9}}}
    aioclient_mock.post("https://192.0.2.10:443", json=reply)
    transport = EchoTransport(session, CONNECTION, CREDENTIALS, timeout=3.5)

    with patch.object(
        transport_module, "async_post", wraps=transport_module.async_post
    ) as post:
        assert (
            await transport._async_login_step(
                {"username": "admin"}, {"Accept": "application/json"}
            )
            == reply
        )

    assert (post.call_args.kwargs["timeout"], post.call_args.kwargs["pooled"]) == (
        3.5,
        False,
    )
    ((method, url, body, headers),) = aioclient_mock.mock_calls
    assert (method, str(url)) == ("POST", "https://192.0.2.10")
    assert loads(body) == {"method": "login", "params": {"username": "admin"}}
    assert b" " not in body
    assert headers["Accept"] == "application/json"
    assert headers["Content-Type"] == "application/json"
    assert headers.getall("Connection") == ["close"]


async def test_login_step_of_the_smart_dialect(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a login request of the SMART dialect leaves its connection open."""
    aioclient_mock.post("http://192.0.2.10:80", json={"error_code": 0, "result": {}})
    transport = EchoTransport(
        session,
        replace(
            CONNECTION,
            port=80,
            https=False,
            encryption=TapoKasaEncryption.TPAP,
            dialect=TapoKasaDialect.SMART,
        ),
        CREDENTIALS,
    )

    assert await transport._async_login_step({}, {}) == {"error_code": 0, "result": {}}
    assert await async_login_request(
        session, "http://192.0.2.10:80", DISCOVER_PARAMS, headers={}, timeout=1
    ) == {"error_code": 0, "result": {}}

    assert [
        headers.getall("Connection", []) for *_, headers in aioclient_mock.mock_calls
    ] == [[], []]


async def test_login_step_reply_that_cannot_be_used(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a login reply which is not a JSON object is a wrong answer."""
    aioclient_mock.post("https://192.0.2.10:443", text="<html></html>")

    with pytest.raises(TapoKasaResponseError):
        await EchoTransport(session, CONNECTION, CREDENTIALS)._async_login_step({}, {})


@pytest.mark.parametrize(
    ("reply", "seconds"),
    [
        ({"error_code": -40401, "data": {"code": -40404, "sec_left": 1685}}, 1685),
        ({"data": {"code": -40404, "sec_left": 20}}, 20),
        ({"error_code": -40404}, 0),
        ({"error_code": -40401, "result": {"data": {"code": -40404}}}, 0),
        ({"error_code": -40404, "data": {"sec_left": -5}}, 0),
        ({"error_code": -40404, "data": {"sec_left": "1799"}}, 0),
        ({"error_code": -40404, "data": {"sec_left": True}}, 0),
        ({"error_code": -1, "result": {"sec_left": 12}}, 12),
        ({"error_code": -40404, "error_info": {"sec_left": 30}}, 30),
        (
            {
                "error_code": -40401,
                "data": {"sec_left": 7},
                "result": {"sec_left": 3, "data": {"sec_left": 90}},
            },
            90,
        ),
        ({"error_code": -40404, "data": {"sec_left": 10**400}}, 86400),
        ({"error_code": 0, "result": "text", "data": {"sec_left": 5}}, 5),
    ],
)
async def test_login_step_lockout(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    reply: JsonObject,
    seconds: int,
) -> None:
    """Test a lockout wherever a reply tells it, then the silence kept meanwhile.

    A lockout of unknown length is raised with the delay the client assumes
    then, which the silence lasts and the log tells once.
    """
    aioclient_mock.post("https://192.0.2.10:443", text=dumps(reply))
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)

    with patch.object(transport_module, "monotonic", return_value=500.0) as clock:
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport._async_login_step({}, {})

        assert (raised.value.seconds, raised.value.code, raised.value.method) == (
            seconds or LOCKOUT_DELAY,
            -40404,
            "login",
        )
        assert str(raised.value) == "login failed with code -40404"
        assert aioclient_mock.call_count == 1

        clock.return_value += (seconds or LOCKOUT_DELAY) - 0.5
        transport.reset()
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport._async_login_step({}, {})
        assert (raised.value.seconds, raised.value.code, raised.value.method) == (
            1,
            -40404,
            "login",
        )
        assert aioclient_mock.call_count == 1

        aioclient_mock.clear_requests()
        aioclient_mock.post("https://192.0.2.10:443", json={"result": {"stok": "t"}})
        clock.return_value += 0.5
        assert await transport._async_login_step({}, {}) == {"result": {"stok": "t"}}

    assert [
        record.getMessage()
        for record in caplog.records
        if record.name == transport_module.__name__
    ] == (
        []
        if seconds
        else [
            "Device at https://192.0.2.10:443 suspended its logins without telling "
            "for how long, no login is sent to it for 30 minutes"
        ]
    )


@pytest.mark.parametrize(
    "reply",
    [
        {"error_code": 0, "result": {"sec_left": 60, "data": {"code": -40404}}},
        {"result": {"data": {"sec_left": 60}}, "data": {"code": -40404}},
        {"error_code": -40413, "result": {"data": {"sec_left": 0, "code": -40413}}},
        {"error_code": -40401, "data": {"code": -40411}},
    ],
)
async def test_login_step_without_lockout(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, reply: JsonObject
) -> None:
    """Test that a granting reply and a refusal of another kind are handed back."""
    aioclient_mock.post("https://192.0.2.10:443", json=reply)
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)

    assert await transport._async_login_step({}, {}) == reply
    assert await transport._async_login_step({}, {}) == reply
    assert aioclient_mock.call_count == 2


@pytest.mark.parametrize(
    ("reply", "seconds", "code"),
    [
        (
            {
                "error_code": -2101,
                "error_info": {"lockedMinute": 3, "remainAttempts": 0},
            },
            180,
            -2101,
        ),
        ({"error_code": -2101}, 0, -2101),
        ({"error_code": -2101, "error_info": {"lockedMinute": 0}}, 0, -2101),
        ({"error_code": -2101, "error_info": {"lockedMinute": "5"}}, 0, -2101),
        (
            {"error_code": -40401, "error_info": {"code": -2101, "lockedMinute": 2}},
            120,
            -2101,
        ),
        ({"error_code": -2101, "error_info": {"lockedMinute": 10**10}}, 86400, -2101),
        ({"error_code": -1501, "error_info": {"lockedMinute": 1}}, 60, -40404),
        (
            {
                "error_code": -40404,
                "data": {"sec_left": 30},
                "error_info": {"lockedMinute": 1},
            },
            60,
            -40404,
        ),
        ({"error_code": -40404, "error_info": {"code": -2101}}, 0, -2101),
    ],
)
async def test_login_step_attempts_lockout(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    reply: JsonObject,
    seconds: int,
    code: int,
) -> None:
    """Test a lockout told in minutes or not at all, and the code kept with it.

    A lockout of unknown length is raised with the delay the client assumes,
    for which the device is left silent.
    """
    aioclient_mock.post("https://192.0.2.10:443", json=reply)
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)

    with patch.object(transport_module, "monotonic", return_value=500.0) as clock:
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport._async_login_step(DISCOVER_PARAMS, {})
        assert (raised.value.seconds, raised.value.code) == (
            seconds or LOCKOUT_DELAY,
            code,
        )

        clock.return_value += (seconds or LOCKOUT_DELAY) - 1
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport._async_login_step(DISCOVER_PARAMS, {})
        assert (raised.value.seconds, raised.value.code) == (1, code)
        assert aioclient_mock.call_count == 1

        clock.return_value += 1
        aioclient_mock.clear_requests()
        aioclient_mock.post("https://192.0.2.10:443", json={"result": {}})
        assert await transport._async_login_step(DISCOVER_PARAMS, {}) == {"result": {}}

    ((_, _, body, _),) = aioclient_mock.mock_calls
    assert loads(body) == {"method": "login", "params": {"sub_method": "discover"}}


async def test_suspension_shared_by_the_session(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a suspension holds for every transport and request of the session.

    A new transport for the same origin, such as the one of a new attempt,
    and the requests of the identification send nothing while it lasts.
    Another origin, and another HTTP session, are not concerned.
    """
    aioclient_mock.post("https://192.0.2.10:443", json={"error_code": -40404})
    aioclient_mock.post("http://192.0.2.10:80", json={"result": {}})
    other_session = aioclient_mock.create_session(asyncio.get_running_loop())

    with pytest.raises(TapoKasaLockoutError):
        await EchoTransport(session, CONNECTION, CREDENTIALS)._async_login_step({}, {})
    with pytest.raises(TapoKasaLockoutError) as raised:
        await EchoTransport(session, CONNECTION, CREDENTIALS)._async_login_step({}, {})
    assert (raised.value.seconds, raised.value.code) == (LOCKOUT_DELAY, -40404)
    with pytest.raises(TapoKasaLockoutError):
        await async_login_request(
            session, "https://192.0.2.10:443", DISCOVER_PARAMS, headers={}, timeout=1
        )
    assert aioclient_mock.call_count == 1

    assert await EchoTransport(
        session, replace(CONNECTION, port=80, https=False), CREDENTIALS
    )._async_login_step({}, {}) == {"result": {}}
    with pytest.raises(TapoKasaLockoutError):
        await EchoTransport(other_session, CONNECTION, CREDENTIALS)._async_login_step(
            {}, {}
        )
    assert aioclient_mock.call_count == 3
    await other_session.close()


@pytest.mark.parametrize(
    ("first", "second", "left"),
    [(0, 0, 1800), (0, 60, 60), (60, 0, 60), (60, 120, 120), (120, 60, 60)],
    ids=["unknown_twice", "told_later", "unknown_later", "longer", "shorter"],
)
def test_suspend_again(
    session: ClientSession,
    caplog: pytest.LogCaptureFixture,
    first: int,
    second: int,
    left: int,
) -> None:
    """Test a second lockout of a device that already suspends its logins.

    A told duration replaces what was remembered, and a lockout of unknown
    length leaves a remembered suspension as it is, without another warning.
    A lockout that tells its duration is returned as it is, and one that
    tells none with the seconds left and the code of the suspension
    remembered, its method kept.
    """
    origin = "https://192.0.2.10:443"
    met = (
        TapoKasaLockoutError(seconds=first, code=-40404, method="login"),
        TapoKasaLockoutError(seconds=second, code=-2101, method="getDeviceInfo"),
    )
    with patch.object(transport_module, "monotonic", return_value=500.0):
        raised = [suspend(session, origin, lockout) for lockout in met]
        lockout = suspension(session, origin)

    assert lockout is not None
    assert (lockout.seconds, lockout.code, lockout.method) == (
        left,
        -2101 if second else -40404,
        "login",
    )
    assert [(err.seconds, err.code, err.method) for err in raised] == [
        (first or LOCKOUT_DELAY, -40404, "login"),
        (left, lockout.code, "getDeviceInfo"),
    ]
    assert [err is told for err, told in zip(raised, met, strict=True)] == [
        bool(first),
        bool(second),
    ]
    assert len(logged(caplog)) == (not first)


def test_suspension_forgotten_once_over(session: ClientSession) -> None:
    """Test that a suspension ends at the second announced and is then forgotten."""
    origin = "https://192.0.2.10:443"
    assert suspension(session, origin) is None
    with patch.object(transport_module, "monotonic", return_value=500.0) as clock:
        suspend(session, origin, TapoKasaLockoutError(seconds=10, code=-40404))
        clock.return_value += 9.9
        assert (lockout := suspension(session, origin)) is not None
        assert lockout.seconds == 1
        clock.return_value += 0.1
        assert suspension(session, origin) is None

    assert transport_module._SUSPENSIONS[session] == {}


@given(
    st.lists(
        st.tuples(
            st.floats(0, 4000, allow_nan=False),
            st.integers(0, 86400) | st.none(),
        ),
        max_size=12,
    )
)
def test_suspension_memory(steps: list[tuple[float, int | None]]) -> None:
    """Test the memory of suspensions against a model, whatever happens to it.

    Each step lets some time pass, then either a lockout of some length, 0
    for an unknown one, or a look at the memory. A told length always counts
    from its lockout; an unknown one starts the assumed delay unless a
    suspension is running. Every lockout is returned with the seconds left
    of the suspension remembered once it is met.
    """
    session = cast(ClientSession, object())
    origin = "http://192.0.2.10:80"
    now, until = 0.0, None
    with (
        patch.object(transport_module, "_SUSPENSIONS", {}),
        patch.object(transport_module, "monotonic") as clock,
        patch.object(transport_module, "_LOGGER"),
    ):
        for elapsed, seconds in steps:
            now += elapsed
            clock.return_value = now
            running = until is not None and until > now
            if seconds is not None:
                met = suspend(session, origin, TapoKasaLockoutError(seconds=seconds))
                if seconds or not running:
                    until = now + (seconds or LOCKOUT_DELAY)
                    assert met.seconds == (seconds or LOCKOUT_DELAY)
                else:
                    assert until is not None
                    assert met.seconds == ceil(until - now)
                continue
            lockout = suspension(session, origin)
            if running:
                assert until is not None
                assert lockout is not None
                assert lockout.seconds == ceil(until - now)
                assert 0 < lockout.seconds <= max(LOCKOUT_DELAY, 86400)
            else:
                assert lockout is None


async def test_refusal_latch(
    session: ClientSession, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a refusal of the credentials stops every later login of a transport.

    The first refusal is the one raised again, a new error each time and
    without running the login, and the log tells it once without anything
    of the credentials. Another transport logs in again.
    """
    caplog.set_level(logging.DEBUG, logger=transport_module.__name__)
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)
    login = AsyncMock(side_effect=TapoKasaAuthError(code=-1501, method="login"))

    with pytest.raises(TapoKasaAuthError) as first:
        await transport._async_logged_in(login)
    transport.note_refusal(TapoKasaAuthError(code=1111, method="getDeviceInfo"))
    login.side_effect = None
    with pytest.raises(TapoKasaAuthError) as second:
        await transport._async_logged_in(login)
    with pytest.raises(TapoKasaAuthError) as third:
        await transport._async_logged_in(login)

    assert login.await_count == 1
    assert type(second.value) is TapoKasaAuthError
    assert (second.value.code, second.value.method) == (-1501, "login")
    assert len({id(first.value), id(second.value), id(third.value)}) == 3
    assert [
        record.getMessage()
        for record in caplog.records
        if record.name == transport_module.__name__
    ] == [
        "Device at https://192.0.2.10:443 refused the credentials, no login is "
        "sent to it until they change"
    ]
    assert CREDENTIALS.password not in caplog.text
    login.return_value = "session"
    assert (
        await EchoTransport(session, CONNECTION, CREDENTIALS)._async_logged_in(login)
        == "session"
    )


async def test_refusal_from_a_request(session: ClientSession) -> None:
    """Test that a refusal the request layer hands over stops the logins too.

    The refusal is handed back as the error to raise.
    """
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)
    login = AsyncMock(return_value="session")
    refusal = TapoKasaAuthError(code=-1005, method="get_device_info")

    assert transport.note_refusal(refusal) is refusal

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport._async_logged_in(login)
    assert (raised.value.code, raised.value.method) == (-1005, "get_device_info")
    login.assert_not_awaited()


@pytest.mark.parametrize(
    "failure",
    [TapoKasaResponseError(), TapoKasaUnsupportedError(), TapoKasaDeviceError(code=-1)],
)
async def test_other_failures_leave_the_logins(
    session: ClientSession, failure: TapoKasaError
) -> None:
    """Test that a login failing for another reason than credentials stops nothing."""
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)
    login = AsyncMock(side_effect=[failure, "session"])

    with pytest.raises(type(failure)):
        await transport._async_logged_in(login)
    assert await transport._async_logged_in(login) == "session"


async def test_lockout_met_by_a_login(session: ClientSession) -> None:
    """Test that a lockout a login meets holds for a while, not until a new transport.

    The lockout, which tells its duration, is raised as it was met. It is
    remembered for every transport of the device, and logins go out again
    once it ends, whatever transport sends them.
    """
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)
    met = TapoKasaLockoutError(seconds=60, code=-40404)
    login = AsyncMock(side_effect=[met, "session"])

    with patch.object(transport_module, "monotonic", return_value=500.0) as clock:
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport._async_logged_in(login)
        assert raised.value is met
        clock.return_value += 30
        with pytest.raises(TapoKasaLockoutError) as raised:
            await EchoTransport(session, CONNECTION, CREDENTIALS)._async_logged_in(
                login
            )
        assert (raised.value.seconds, raised.value.code) == (30, -40404)
        assert login.await_count == 1

        clock.return_value += 30
        assert await transport._async_logged_in(login) == "session"


async def test_lockout_from_a_request(session: ClientSession) -> None:
    """Test that a lockout the request layer hands over is remembered for the device.

    The lockout, which tells no duration, is handed back with the delay the
    client assumes, its code and its method kept.
    """
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)
    login = AsyncMock(return_value="session")

    with patch.object(transport_module, "monotonic", return_value=500.0) as clock:
        noted = transport.note_refusal(
            TapoKasaLockoutError(code=-40404, method="multipleRequest")
        )
        assert isinstance(noted, TapoKasaLockoutError)
        assert (noted.seconds, noted.code, noted.method) == (
            LOCKOUT_DELAY,
            -40404,
            "multipleRequest",
        )
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport._async_logged_in(login)
        assert raised.value.seconds == LOCKOUT_DELAY
        login.assert_not_awaited()

        clock.return_value += LOCKOUT_DELAY
        assert await transport._async_logged_in(login) == "session"


@pytest.mark.parametrize(
    ("running", "seconds"),
    [(False, LOCKOUT_DELAY), (True, 280)],
    ids=["alone", "during_a_suspension"],
)
async def test_lockout_of_unknown_length_met_by_a_login(
    session: ClientSession, running: bool, seconds: int
) -> None:
    """Test a lockout without a duration that a login meets.

    Another login of the device was told a lockout of five minutes while
    this one was on its way, 20 seconds before it met its own, or none was.
    The lockout is raised from the one met, with its method and with the
    seconds left and the code of the suspension remembered, the running one
    or the one of the delay the client assumes, which stays as it is.
    """
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)
    met = TapoKasaLockoutError(code=-40404, method="handshake")

    async def login() -> None:
        """Meet the lockout, once the other login was told its own."""
        if running:
            suspend(
                session,
                transport._origin,
                TapoKasaLockoutError(seconds=300, code=-2101),
            )
            clock.return_value += 20
        raise met

    with patch.object(transport_module, "monotonic", return_value=500.0) as clock:
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport._async_logged_in(login)
        remembered = suspension(session, transport._origin)

    code = -2101 if running else -40404
    assert (raised.value.seconds, raised.value.code, raised.value.method) == (
        seconds,
        code,
        "handshake",
    )
    assert raised.value.__cause__ is met
    assert remembered is not None
    assert (remembered.seconds, remembered.code) == (seconds, code)


async def test_lockout_of_unknown_length_during_a_suspension(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test a login on its way when another login of the device is told a lockout.

    The login of a flow is told a lockout of five minutes while the login
    of the entry waits for its reply, which comes 20 seconds later and tells
    a lockout without a duration. Both are raised as the one suspension
    remembered tells it, which the second leaves as it is, so that whoever
    reports a lockout tells how long no login reaches the device, and the
    delay the client assumes for a lockout of unknown length is neither
    started nor logged.
    """
    entry = EchoTransport(session, CONNECTION, CREDENTIALS)
    flow = EchoTransport(session, CONNECTION, CREDENTIALS)
    flow_lockouts: list[TapoKasaLockoutError] = []

    with patch.object(transport_module, "monotonic", return_value=500.0) as clock:

        async def reply(
            method: str, url: URL, data: bytes
        ) -> AiohttpClientMockResponse:
            """Answer the login of the entry once the flow was told the lockout."""
            if len(aioclient_mock.mock_calls) > 1:
                return AiohttpClientMockResponse(
                    method,
                    url,
                    json={"error_code": -2101, "error_info": {"lockedMinute": 5}},
                )
            with pytest.raises(TapoKasaLockoutError) as raised:
                await flow._async_logged_in(partial(flow._async_login_step, {}, {}))
            flow_lockouts.append(raised.value)
            clock.return_value += 20
            return AiohttpClientMockResponse(method, url, json={"error_code": -40404})

        aioclient_mock.post("https://192.0.2.10:443", side_effect=reply)
        with pytest.raises(TapoKasaLockoutError) as raised:
            await entry._async_logged_in(partial(entry._async_login_step, {}, {}))
        remembered = suspension(session, entry._origin)

    assert [
        (lockout.seconds, lockout.code)
        for lockout in (*flow_lockouts, raised.value, remembered)
        if lockout is not None
    ] == [(300, -2101), (280, -2101), (280, -2101)]
    assert aioclient_mock.call_count == 2
    assert not [
        record for record in caplog.records if record.name == transport_module.__name__
    ]


@pytest.mark.parametrize(
    ("reply", "offer"),
    [
        (
            {"error_code": 0, "result": {"tpap": {"pake": [2], "port": 80, "tls": 0}}},
            {"pake": [2], "port": 80, "tls": 0},
        ),
        ({"result": {"tpap": {}}}, {}),
        ({"error_code": 0, "result": {"tpap_preferred": False}}, None),
        ({"error_code": 0, "result": {"tpap": [2]}}, None),
        ({"error_code": 0, "result": {"tpap": None}}, None),
        ({"error_code": 1003}, None),
        ({"error_code": -40211, "result": {"tpap": {"pake": [2]}}}, None),
        ({"error_code": 0, "result": "tpap"}, None),
        ({}, None),
    ],
)
def test_spake_offer(reply: JsonObject, offer: JsonObject | None) -> None:
    """Test that only a granting discover reply with a tpap object offers SPAKE2+."""
    assert spake_offer(reply) == offer


@given(REPLIES)
def test_login_reply_readers_are_total(reply: JsonObject) -> None:
    """Test that any reply reads without error into values of the expected kinds."""
    lockout = lockout_of(reply, "login_device")
    offer = spake_offer(reply)

    assert all(type(code) is int for code in login_codes(reply))
    assert 0 <= transport_module._seconds_left(reply) <= 86400
    assert offer is None or isinstance(offer, dict)
    assert lockout is None or (
        0 <= lockout.seconds <= 86400
        and lockout.code in LOCKOUT_CODES
        and lockout.method == "login_device"
    )
    if login_result(reply) is not None:
        assert lockout is None
    else:
        assert offer is None


def test_envelope_known_answer() -> None:
    """Test the envelope of a request sealed under a known key, byte for byte."""
    cipher = TapoKasaEnvelopeCipher(key=ENVELOPE_KEY, vector=ENVELOPE_VECTOR)

    assert cipher.seal(encode_json(ENVELOPE_REQUEST)) == (
        b'{"method":"securePassthrough","params":{"request":"'
        + ENVELOPE_SEALED.encode()
        + b'"}}'
    )
    assert cipher.open(ENVELOPE_SEALED) == ENVELOPE_REQUEST
    assert repr(cipher) == "TapoKasaEnvelopeCipher()"


@given(
    st.recursive(
        st.none() | st.booleans() | st.integers() | st.text(),
        lambda children: st.lists(children) | st.dictionaries(st.text(), children),
        max_leaves=10,
    ),
    st.binary(min_size=16, max_size=16),
    st.binary(min_size=16, max_size=16),
)
def test_envelope_round_trip(value: Any, key: bytes, vector: bytes) -> None:
    """Test that a sealed request opens under the same key, whatever it holds.

    The answer some firmware leaves in clear inside the envelope opens too.
    """
    cipher = TapoKasaEnvelopeCipher(key=key, vector=vector)
    request = {"method": "any", "params": value}

    envelope = loads(cipher.seal(encode_json(request)))

    assert list(envelope) == ["method", "params"]
    assert envelope["method"] == "securePassthrough"
    assert cipher.open(envelope["params"]["request"]) == request
    assert cipher.open(dumps(request)) == request


@given(st.text())
@example("")
@example("AAAAAAAAAAAAAAAAAAAAAA==")
@example("{}")
@example("[]")
def test_envelope_open_is_total(text: str) -> None:
    """Test that any text opens to an object or to None, never to an error."""
    opened = TapoKasaEnvelopeCipher(key=bytes(16), vector=bytes(16)).open(text)

    assert opened is None or isinstance(opened, dict)


@pytest.mark.parametrize(
    ("cookies", "renewal"),
    [
        ({LIFETIME_COOKIE: "86400"}, 85200),
        ({LIFETIME_COOKIE: "3600"}, 2400),
        ({LIFETIME_COOKIE: " 7200 "}, 6000),
        ({LIFETIME_COOKIE: "2401"}, 1201),
        ({LIFETIME_COOKIE: "2400"}, 1200),
        ({LIFETIME_COOKIE: "1200"}, 600),
        ({LIFETIME_COOKIE: "600"}, 300),
        ({LIFETIME_COOKIE: "1"}, 0.5),
        ({}, 85200),
        ({"TP_SESSIONID": "1800"}, 85200),
        ({LIFETIME_COOKIE: ""}, 85200),
        ({LIFETIME_COOKIE: "0"}, 85200),
        ({LIFETIME_COOKIE: "-5"}, 85200),
        ({LIFETIME_COOKIE: "soon"}, 85200),
        ({LIFETIME_COOKIE: "1e3"}, 85200),
        ({LIFETIME_COOKIE: "172800"}, 85200),
        ({LIFETIME_COOKIE: "9" * 400}, 85200),
        ({LIFETIME_COOKIE: "9" * 5000}, 85200),
    ],
    ids=[
        "day",
        "hour",
        "blanks",
        "above_twice_the_margin",
        "twice_the_margin",
        "margin",
        "ten_minutes",
        "one_second",
        "absent",
        "other_cookie",
        "empty",
        "zero",
        "negative",
        "text",
        "exponent",
        "two_days",
        "beyond_float",
        "too_long",
    ],
)
def test_session_renewal(cookies: dict[str, str], renewal: float) -> None:
    """Test the time after which a session is replaced, for what a device announces.

    A short lifetime is halved rather than cut by the margin, so that the
    session serves for a while instead of being born expired.
    """
    assert session_renewal(cookies) == renewal


@given(st.dictionaries(st.sampled_from([LIFETIME_COOKIE, "TP_SESSIONID"]), st.text()))
def test_session_renewal_is_total(cookies: dict[str, str]) -> None:
    """Test that any cookies give a session that serves and ends within a day."""
    assert 0 < session_renewal(cookies) < DEFAULT_SESSION_LIFETIME
