"""Tests for the transport base class and the transport registry of the client."""

import asyncio
from collections.abc import Generator
from dataclasses import replace
import inspect
from json import dumps, loads
from typing import Final, override
from unittest.mock import patch

from aiohttp import ClientSession
from custom_components.tapo_kasa.client import transport as transport_module
from custom_components.tapo_kasa.client.const import DEFAULT_TIMEOUT
from custom_components.tapo_kasa.client.errors import (
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
)
from custom_components.tapo_kasa.client.transport import (
    TapoKasaTransport,
    create_transport,
    login_codes,
    login_result,
    register_transport,
)
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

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
    """Test one login request: its address, its body, its headers and its reply."""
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

    assert post.call_args.kwargs["timeout"] == 3.5
    ((method, url, body, headers),) = aioclient_mock.mock_calls
    assert (method, str(url)) == ("POST", "https://192.0.2.10")
    assert loads(body) == {"method": "login", "params": {"username": "admin"}}
    assert b" " not in body
    assert headers["Accept"] == "application/json"
    assert headers["Content-Type"] == "application/json"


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
    reply: JsonObject,
    seconds: int,
) -> None:
    """Test a lockout wherever a reply tells it, then the silence kept meanwhile."""
    aioclient_mock.post("https://192.0.2.10:443", text=dumps(reply))
    transport = EchoTransport(session, CONNECTION, CREDENTIALS)

    with patch.object(transport_module, "monotonic", return_value=500.0) as clock:
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport._async_login_step({}, {})

        assert (raised.value.seconds, raised.value.code, raised.value.method) == (
            seconds,
            -40404,
            "login",
        )
        assert str(raised.value) == "login failed with code -40404"
        assert aioclient_mock.call_count == 1

        # A lockout of unknown length is not remembered: the next request
        # goes out and learns where the device stands.
        clock.return_value += max(seconds - 0.5, 0)
        transport.reset()
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport._async_login_step({}, {})
        assert raised.value.seconds == (1 if seconds else 0)
        assert aioclient_mock.call_count == (1 if seconds else 2)

        aioclient_mock.clear_requests()
        aioclient_mock.post("https://192.0.2.10:443", json={"result": {"stok": "t"}})
        clock.return_value += 0.5
        assert await transport._async_login_step({}, {}) == {"result": {"stok": "t"}}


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
