"""Tests for the HTTP exchange helper of the Tapo / Kasa client.

The helper is exercised in two ways. On the HTTP mock of Home Assistant, the
tests see what the helper hands to the session and how it reads the answer
objects of the mock. Against servers on the loopback interface, they see what
reaches a device once aiohttp, its cookie store and TLS take part.
"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from itertools import count
from json import dumps, loads
import logging
from pathlib import Path
import ssl
from traceback import format_exception
from typing import Any, Final
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import (
    ClientConnectionError,
    ClientConnectorDNSError,
    ClientConnectorError,
    ClientConnectorSSLError,
    ClientError,
    ClientPayloadError,
    ClientResponse,
    ClientSession,
    ClientTimeout,
    CookieJar,
    ServerDisconnectedError,
    ServerTimeoutError,
    web,
)
from aiohttp.client_reqrep import ConnectionKey
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from custom_components.tapo_kasa.client import http
from custom_components.tapo_kasa.client.errors import (
    TapoKasaConnectionError,
    TapoKasaError,
    TapoKasaRefusedError,
    TapoKasaResponseError,
    TapoKasaTimeoutError,
)
from custom_components.tapo_kasa.client.http import (
    TapoKasaHttpResponse,
    async_post,
    decode_json,
    encode_json,
)
from hypothesis import example, given, strategies as st
import pytest
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from .conftest import logged_text
from .strategies import JSON_OBJECTS

# Logger of the helper, whose records the tests inspect.
LOGGER: Final = "custom_components.tapo_kasa.client.http"

# Session token of a camera, as it appears in the path of its requests.
TOKEN: Final = "0123456789abcdef0123456789abcdef"

# Addresses of the simulated devices: login and session of a camera, data
# exchange of a chime.
LOGIN_URL: Final = "https://192.0.2.10:443"
SESSION_URL: Final = f"https://192.0.2.10:443/stok={TOKEN}/ds"
KLAP_URL: Final = "http://192.0.2.20/app/request?seq=-1845326871"

# Cipher suites the helper adds to the defaults of the platform, in order.
LEGACY_CIPHERS: Final = [
    "AES256-GCM-SHA384",
    "AES256-SHA256",
    "AES128-GCM-SHA256",
    "AES128-SHA256",
    "AES256-SHA",
    "AES128-SHA",
    "ECDHE-RSA-AES128-SHA",
    "ECDHE-RSA-AES256-SHA",
]

# Connection of the HTTP library to the simulated camera.
CONNECTION_KEY: Final = ConnectionKey(
    host="192.0.2.10",
    port=443,
    is_ssl=True,
    ssl=True,
    proxy=None,
    proxy_auth=None,
    proxy_headers_hash=None,
    server_hostname=None,
)

type Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


async def test_post_bytes(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that bytes and headers are handed over as given."""
    aioclient_mock.post(KLAP_URL, content=b"\x01\x02")

    answer = await async_post(
        session,
        KLAP_URL,
        data=b"\x00\xff",
        headers={"Content-Type": "application/octet-stream"},
    )

    assert answer == TapoKasaHttpResponse(status=200, body=b"\x01\x02", cookies={})
    method, url, data, headers = aioclient_mock.mock_calls[-1]
    assert (method, url, data) == ("POST", URL(KLAP_URL), b"\x00\xff")
    assert dict(headers) == {"Content-Type": "application/octet-stream"}


async def test_post_json(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a JSON object is sent as compact text with its content type."""
    aioclient_mock.post(LOGIN_URL, json={"error_code": 0})

    answer = await async_post(
        session,
        LOGIN_URL,
        data=b"replaced",
        json={"method": "login", "params": {"username": "admin", "cnonce": "é"}},
    )

    assert answer.json() == {"error_code": 0}
    _, _, data, headers = aioclient_mock.mock_calls[-1]
    assert data == (
        b'{"method":"login","params":{"username":"admin","cnonce":"\\u00e9"}}'
    )
    assert dict(headers) == {"Content-Type": "application/json"}


async def test_post_json_keeps_content_type_of_caller(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that the content type named by the caller is not replaced."""
    aioclient_mock.post(LOGIN_URL)

    await async_post(
        session,
        LOGIN_URL,
        json={},
        headers={"content-type": "application/json; charset=UTF-8", "Seq": "100"},
    )

    headers = aioclient_mock.mock_calls[-1][3]
    assert headers.getall("Content-Type") == ["application/json; charset=UTF-8"]
    assert headers["Seq"] == "100"


async def test_post_without_body(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test a request without body, headers or cookies."""
    aioclient_mock.post(LOGIN_URL)

    answer = await async_post(session, LOGIN_URL)

    assert answer == TapoKasaHttpResponse(status=200, body=b"", cookies={})
    assert aioclient_mock.mock_calls[-1][2] is None
    assert not aioclient_mock.mock_calls[-1][3]


async def test_cookies_are_sent_in_the_header(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that cookies are written to the Cookie header as given."""
    aioclient_mock.post(KLAP_URL)

    await async_post(
        session,
        KLAP_URL,
        cookies={"TP_SESSIONID": "A1B2+C3/D4==", "other": "value"},
        headers={"Cookie": "stale=1"},
    )
    assert aioclient_mock.mock_calls[-1][3].getall("Cookie") == [
        "TP_SESSIONID=A1B2+C3/D4==; other=value"
    ]

    await async_post(session, KLAP_URL, cookies={})
    assert "Cookie" not in aioclient_mock.mock_calls[-1][3]


@pytest.mark.parametrize(
    ("cookies", "headers", "expected"),
    [
        (None, [], {}),
        ({"TP_SESSIONID": "abc"}, [], {"TP_SESSIONID": "abc"}),
        (
            None,
            [("Set-Cookie", "TP_SESSIONID=abc;TIMEOUT=86400")],
            {"TP_SESSIONID": "abc", "TIMEOUT": "86400"},
        ),
        (
            {"TP_SESSIONID": "abc"},
            [("Set-Cookie", "TP_SESSIONID=abc"), ("set-cookie", "TIMEOUT=1440")],
            {"TP_SESSIONID": "abc", "TIMEOUT": "1440"},
        ),
        (
            None,
            [
                (
                    "Set-Cookie",
                    "TP_SESSIONID=abc; Path=/; Max-Age=60; Domain=device.test; "
                    "Expires=Wed, 01 Jan 2031 00:00:00 GMT; SameSite=Lax; "
                    "Priority=High; HttpOnly; Secure",
                )
            ],
            {"TP_SESSIONID": "abc"},
        ),
        (
            {"TP_SESSIONID": "quoted value"},
            [("Set-Cookie", 'TP_SESSIONID="quoted value"')],
            {"TP_SESSIONID": '"quoted value"'},
        ),
        (
            None,
            [("Set-Cookie", "=orphan; ;  TP_SESSIONID = abc== ; TIMEOUT= 5 ")],
            {"TP_SESSIONID": "abc==", "TIMEOUT": "5"},
        ),
    ],
    ids=[
        "none",
        "parsed_only",
        "two_pairs_in_one_header",
        "two_headers",
        "attributes_skipped",
        "raw_value_preferred",
        "blanks_and_nameless_parts",
    ],
)
async def test_cookies_of_the_answer(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    cookies: dict[str, str] | None,
    headers: list[tuple[str, str]],
    expected: dict[str, str],
) -> None:
    """Test the cookies read from the cookie objects and from the raw headers."""
    aioclient_mock.post(KLAP_URL, cookies=cookies, headers=headers)

    assert (await async_post(session, KLAP_URL)).cookies == expected


@pytest.mark.parametrize("status", [200, 302, 401, 403, 500])
async def test_status_is_left_to_the_caller(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, status: int
) -> None:
    """Test that no HTTP status is treated as a failure."""
    aioclient_mock.post(SESSION_URL, status=status, content=b'{"error_code":-1}')

    answer = await async_post(session, SESSION_URL)

    assert (answer.status, answer.json()) == (status, {"error_code": -1})


async def test_answer_computed_from_the_request(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test an answer a fake device derives from the request it receives."""

    async def answer(method: str, url: URL, data: bytes) -> AiohttpClientMockResponse:
        """Answer with the reversed body and the sequence number as a cookie."""
        return AiohttpClientMockResponse(
            method,
            url,
            status=403,
            response=data[::-1],
            headers={"Set-Cookie": "TIMEOUT=86400"},
            cookies={"TP_SESSIONID": url.query["seq"]},
        )

    aioclient_mock.post(KLAP_URL, side_effect=answer)

    assert await async_post(session, KLAP_URL, data=b"abc") == TapoKasaHttpResponse(
        status=403,
        body=b"cba",
        cookies={"TP_SESSIONID": "-1845326871", "TIMEOUT": "86400"},
    )


async def test_time_limit(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a device which stays silent is reported as a timeout."""

    async def never(method: str, url: URL, data: bytes) -> AiohttpClientMockResponse:
        """Stay silent for longer than any time limit."""
        await asyncio.sleep(3600)
        return AiohttpClientMockResponse(method, url)

    aioclient_mock.post(SESSION_URL, side_effect=never)

    with pytest.raises(TapoKasaTimeoutError) as raised:
        await async_post(session, SESSION_URL, timeout=0.01)

    assert isinstance(raised.value, TimeoutError)
    assert isinstance(raised.value.__cause__, TimeoutError)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (TimeoutError(), TapoKasaTimeoutError),
        (ServerTimeoutError("read"), TapoKasaTimeoutError),
        (ClientConnectionError("refused"), TapoKasaConnectionError),
        (ServerDisconnectedError(), TapoKasaConnectionError),
        (ConnectionResetError(), TapoKasaConnectionError),
        (OSError("unreachable"), TapoKasaConnectionError),
        (ssl.SSLError("handshake"), TapoKasaConnectionError),
        (ValueError("header"), TapoKasaConnectionError),
        (ClientPayloadError("truncated"), TapoKasaResponseError),
        (ClientError("other"), TapoKasaResponseError),
        (ConnectionRefusedError(111, "Connect call failed"), TapoKasaRefusedError),
        (
            ClientConnectorError(
                CONNECTION_KEY, ConnectionRefusedError(111, "Connect call failed")
            ),
            TapoKasaRefusedError,
        ),
        (
            ClientConnectorError(CONNECTION_KEY, OSError(113, "No route to host")),
            TapoKasaConnectionError,
        ),
        (
            ClientConnectorDNSError(CONNECTION_KEY, OSError(-2, "Name unknown")),
            TapoKasaConnectionError,
        ),
        (
            ClientConnectorSSLError(CONNECTION_KEY, ssl.SSLError(1, "handshake")),
            TapoKasaConnectionError,
        ),
    ],
    ids=[
        "timeout",
        "read_timeout",
        "connection",
        "disconnected",
        "reset",
        "os",
        "tls",
        "unwritable",
        "payload",
        "other",
        "refused",
        "connect_refused",
        "connect_unreachable",
        "connect_name_unknown",
        "connect_tls",
    ],
)
async def test_failures_of_the_exchange(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    failure: Exception,
    expected: type[TapoKasaError],
) -> None:
    """Test the mapping of the failures of the session, without any leak."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    aioclient_mock.post(SESSION_URL, exc=failure)

    with pytest.raises(TapoKasaError) as raised:
        await async_post(session, SESSION_URL)

    assert type(raised.value) is expected
    assert raised.value.__cause__ is failure
    assert TOKEN not in str(raised.value)
    assert TOKEN not in caplog.text


async def test_connection_lost_while_reading(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a body cut by the device is reported as a connection failure."""
    aioclient_mock.post(SESSION_URL, content=b"{", closing=True)

    with pytest.raises(TapoKasaConnectionError):
        await async_post(session, SESSION_URL)


async def test_size_limit(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that an answer is accepted up to the size limit and not beyond."""
    aioclient_mock.post(LOGIN_URL, content=bytes(http._MAX_BODY))
    aioclient_mock.post(SESSION_URL, content=bytes(http._MAX_BODY + 1))

    assert len((await async_post(session, LOGIN_URL)).body) == http._MAX_BODY
    with pytest.raises(TapoKasaResponseError):
        await async_post(session, SESSION_URL)


@pytest.mark.parametrize("url", ["https://:443/app", "https://::1:443", "http://[::1"])
async def test_address_that_is_not_a_url(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, url: str
) -> None:
    """Test that a malformed address fails like an unreachable device."""
    with pytest.raises(TapoKasaConnectionError):
        await async_post(session, url)

    assert not aioclient_mock.mock_calls


async def test_address_without_host() -> None:
    """Test that a real session refusing a relative address is reported alike."""
    async with ClientSession() as real_session:
        with pytest.raises(TapoKasaConnectionError):
            await async_post(real_session, "app/request")


@pytest.mark.parametrize(
    ("url", "endpoint"),
    [
        (LOGIN_URL, "192.0.2.10/"),
        (SESSION_URL, "192.0.2.10/stok"),
        (KLAP_URL, "192.0.2.20/app"),
        (f"https://192.0.2.30:4433/app?token={TOKEN}", "192.0.2.30/app"),
        (f"http://device.test/{TOKEN[:8]}={TOKEN}", f"device.test/{TOKEN[:8]}"),
    ],
    ids=["login", "camera_session", "klap", "token_in_query", "token_as_value"],
)
async def test_debug_record(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    url: str,
    endpoint: str,
) -> None:
    """Test the single debug record, which never shows a token or a payload."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    aioclient_mock.post(url, status=401, content=b"answer-s3cret")

    await async_post(
        session,
        url,
        data=b"request-s3cret",
        headers={"Tapo_tag": "tag-s3cret"},
        cookies={"TP_SESSIONID": "cookie-s3cret"},
    )

    (record,) = [record for record in caplog.records if record.name == LOGGER]
    assert record.levelno == logging.DEBUG
    assert record.getMessage().startswith(f"POST to {endpoint} answered HTTP 401 in ")
    assert record.getMessage().endswith(" s")
    assert TOKEN not in logged_text(caplog)
    assert "s3cret" not in logged_text(caplog)
    assert "seq" not in logged_text(caplog)


async def test_cookie_store_is_emptied_for_the_host(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that only the cookies stored for the device are dropped."""
    aioclient_mock.post("http://device.test/app/handshake1")
    session.cookie_jar.update_cookies(
        {"TP_SESSIONID": "stale"}, URL("http://device.test/app")
    )
    session.cookie_jar.update_cookies({"kept": "1"}, URL("http://other.test/"))

    await async_post(session, "http://device.test/app/handshake1")

    assert [cookie.key for cookie in session.cookie_jar] == ["kept"]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b'{"error_code": 0, "result": {"stok": "token"}}', {"stok": "token"}),
        ('\n {"error_code":0,"result":"é"} '.encode(), "é"),
        (b'{"result": null}', None),
    ],
    ids=["spaced", "utf8", "null_member"],
)
def test_json(body: bytes, expected: Any) -> None:
    """Test the decoding of a JSON object."""
    answer = TapoKasaHttpResponse(status=200, body=body, cookies={})

    assert answer.json()["result"] == expected


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"<html></html>",
        b'{"error_code":',
        b"[1, 2]",
        b'"text"',
        b"12",
        b"null",
        b"\xff\xfe\xfa",
        b"[" * 100_000,
    ],
    ids=[
        "empty",
        "html",
        "truncated",
        "array",
        "text",
        "number",
        "null",
        "not_utf8",
        "nested_too_deep",
    ],
)
def test_json_rejects(body: bytes) -> None:
    """Test that anything but a JSON object is reported as a wrong answer."""
    answer = TapoKasaHttpResponse(status=200, body=body, cookies={})

    with pytest.raises(TapoKasaResponseError):
        answer.json()
    with pytest.raises(TapoKasaResponseError):
        decode_json(body)


def test_encode_json_is_compact() -> None:
    """Test the one form of the bodies: no blank, order kept, ASCII only."""
    assert (
        encode_json({"method": "set", "b": {"name": ["é", 1, None, True]}, "a": 1.5})
        == b'{"method":"set","b":{"name":["\\u00e9",1,null,true]},"a":1.5}'
    )
    assert encode_json({}) == b"{}"


@pytest.mark.parametrize(
    "text",
    ['{"error_code": 0, "result": {"a": [1]}}', b'{"error_code":0,"result":{"a":[1]}}'],
)
def test_decode_json_reads_text_and_bytes(text: str | bytes) -> None:
    """Test the decoding of an object from either form of its text."""
    assert decode_json(text) == {"error_code": 0, "result": {"a": [1]}}
    assert decode_json(encode_json(decode_json(text))) == decode_json(text)


def _nested(depth: int) -> str:
    """Return the JSON text of an object whose objects and arrays nest some levels deep.

    Objects and arrays alternate from the outer object inwards, and the
    innermost one holds a number.
    """
    return "".join(
        (
            *('{"a":' if level % 2 == 0 else "[" for level in range(depth)),
            "1",
            *("}" if level % 2 == 0 else "]" for level in reversed(range(depth))),
        )
    )


@pytest.mark.parametrize(
    ("depth", "accepted"),
    [(http._MAX_DEPTH, True), (http._MAX_DEPTH + 1, False), (3000, False)],
    ids=["deepest", "one_level_more", "thousands_of_levels"],
)
def test_decode_json_bounds_the_nesting(depth: int, accepted: bool) -> None:
    """Test that an object nested deeper than any answer is a wrong answer.

    The decoder of the platform accepts thousands of levels in a text far
    smaller than the largest answer, and the code that walks answers would
    run out of stack on them.
    """
    text = _nested(depth)
    assert isinstance(loads(text), dict)

    if accepted:
        assert decode_json(text) == loads(text)
        return
    with pytest.raises(TapoKasaResponseError):
        decode_json(text)
    with pytest.raises(TapoKasaResponseError):
        TapoKasaHttpResponse(status=200, body=text.encode(), cookies={}).json()


@pytest.mark.parametrize("text", ["", "[1]", "{", '"text"', "null"])
def test_decode_json_rejects_text(text: str) -> None:
    """Test that a text which is not an object is reported as a wrong answer."""
    with pytest.raises(TapoKasaResponseError) as raised:
        decode_json(text)

    assert str(raised.value) == "Unexpected answer from the device"


@pytest.fixture
def fresh_tls_context() -> Generator[None]:
    """Make the test build the TLS context, and the next tests build theirs."""
    http._tls_context.cache_clear()
    yield
    http._tls_context.cache_clear()


def test_tls_context_is_built_once() -> None:
    """Test that every exchange shares one TLS context."""
    assert http._tls_context() is http._tls_context()


def test_tls_context_settings() -> None:
    """Test the absence of verification and the suites added to the defaults."""
    context = http._tls_context()
    default = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    assert context.verify_mode is ssl.CERT_NONE
    assert context.check_hostname is False
    assert [cipher["name"] for cipher in context.get_ciphers()] == [
        *(cipher["name"] for cipher in default.get_ciphers()),
        *LEGACY_CIPHERS,
    ]
    assert context.minimum_version is default.minimum_version
    assert context.security_level == default.security_level


@pytest.mark.usefixtures("fresh_tls_context")
def test_tls_context_reads_no_file() -> None:
    """Test that building the TLS context loads nothing from disk."""
    with (
        patch.object(ssl.SSLContext, "load_default_certs") as load_default_certs,
        patch.object(ssl.SSLContext, "load_verify_locations") as load_locations,
        patch.object(ssl.SSLContext, "set_default_verify_paths") as set_paths,
        patch.object(ssl.SSLContext, "load_cert_chain") as load_cert_chain,
    ):
        context = http._tls_context()

    for loader in (load_default_certs, load_locations, set_paths, load_cert_chain):
        loader.assert_not_called()
    assert context.cert_store_stats() == {"x509": 0, "crl": 0, "x509_ca": 0}


@pytest.fixture
async def real_session(socket_enabled: None) -> AsyncGenerator[ClientSession]:
    """Return a session on real sockets whose store keeps cookies of IP hosts.

    Such a store is the unfavourable case: it would send the cookies of a
    device back on its own if the helper left them to it.
    """
    async with ClientSession(cookie_jar=CookieJar(unsafe=True)) as client_session:
        yield client_session


@asynccontextmanager
async def serve(
    handler: Handler, *, tls: ssl.SSLContext | None = None
) -> AsyncGenerator[URL]:
    """Serve every POST on the loopback interface and yield the root URL."""
    app = web.Application()
    app.router.add_post("/{path:.*}", handler)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server(ssl=tls)
    try:
        yield server.make_url("/")
    finally:
        await server.close()


@asynccontextmanager
async def serve_raw(answer: bytes) -> AsyncGenerator[str]:
    """Answer the head of any request with fixed bytes, then hang up."""

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Read the head of a request, answer the fixed bytes and hang up."""
        await reader.readuntil(b"\r\n\r\n")
        writer.write(answer)
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/app"
    finally:
        server.close()
        await server.wait_closed()


async def test_wire_cookies(real_session: ClientSession) -> None:
    """Test that a device only receives the cookies given for the request."""
    received: list[list[str]] = []

    async def handler(request: web.Request) -> web.Response:
        """Record the cookies received and set a new session cookie."""
        received.append(request.headers.getall("Cookie", []))
        return web.Response(
            headers={"Set-Cookie": f"TP_SESSIONID=ID{len(received)};TIMEOUT=86400"}
        )

    async with serve(handler) as url:
        first = await async_post(real_session, str(url / "app/handshake1"))
        stored = {cookie.key: cookie.value for cookie in real_session.cookie_jar}
        second = await async_post(
            real_session,
            str(url / "app/handshake2"),
            cookies={"TP_SESSIONID": "A1B2+C3/D4=="},
        )
        await async_post(real_session, str(url / "app/handshake1"))

    assert first.cookies == {"TP_SESSIONID": "ID1", "TIMEOUT": "86400"}
    assert second.cookies == {"TP_SESSIONID": "ID2", "TIMEOUT": "86400"}
    assert stored == {"TP_SESSIONID": "ID1"}
    assert received == [[], ["TP_SESSIONID=A1B2+C3/D4=="], []]


async def test_wire_binary_body(real_session: ClientSession) -> None:
    """Test that bytes travel as a binary body of known length."""
    received: list[tuple[str, str | None, str | None, bytes]] = []

    async def handler(request: web.Request) -> web.Response:
        """Record how the body was sent and answer two bytes."""
        received.append(
            (
                request.content_type,
                request.headers.get("Content-Length"),
                request.headers.get("Transfer-Encoding"),
                await request.read(),
            )
        )
        return web.Response(body=b"\x00\x01")

    async with serve(handler) as url:
        answer = await async_post(
            real_session, str(url / "app/request"), data=bytes(16)
        )

    assert (answer.status, answer.body) == (200, b"\x00\x01")
    assert received == [("application/octet-stream", "16", None, bytes(16))]


async def test_wire_json_body_and_headers(real_session: ClientSession) -> None:
    """Test that the headers of the caller reach the device with a JSON body."""
    received: list[tuple[dict[str, str | None], bytes]] = []
    headers = {
        "Content-Type": "application/json; charset=UTF-8",
        "requestByApp": "true",
        "Accept": "application/json",
        "User-Agent": "Tapo CameraClient Android",
        "Seq": "100",
        "Tapo_tag": "A20CF3E8D32678D8",
    }

    async def handler(request: web.Request) -> web.Response:
        """Record the headers and the body received and answer a success."""
        received.append(
            (
                {name: request.headers.get(name) for name in headers},
                await request.read(),
            )
        )
        return web.json_response({"error_code": 0})

    async with serve(handler) as url:
        answer = await async_post(
            real_session, str(url), json={"method": "get"}, headers=headers
        )

    assert answer.json() == {"error_code": 0}
    assert received == [(headers, b'{"method":"get"}')]


@pytest.fixture
def device_tls(tmp_path: Path) -> ssl.SSLContext:
    """Return the TLS settings of an old device.

    The certificate is self-signed and names no host, and the only cipher
    suite offered is one the platform leaves out of its defaults.
    """
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic device")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    (pem := tmp_path / "device.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers("AES256-SHA")
    return context


async def test_wire_tls_of_an_old_device(
    real_session: ClientSession, device_tls: ssl.SSLContext
) -> None:
    """Test an exchange with a self-signed device limited to a legacy suite."""

    async def handler(request: web.Request) -> web.Response:
        """Answer the name of the cipher the TLS handshake settled on."""
        assert request.transport is not None
        return web.Response(text=request.transport.get_extra_info("cipher")[0])

    async with serve(handler, tls=device_tls) as url:
        answer = await async_post(real_session, str(url))

    assert (answer.status, answer.body) == (200, b"AES256-SHA")


async def test_wire_redirect_is_not_followed(real_session: ClientSession) -> None:
    """Test that a redirect is returned to the caller instead of followed."""
    received: list[str] = []

    async def handler(request: web.Request) -> web.Response:
        """Record the path received and redirect elsewhere."""
        received.append(request.path)
        return web.Response(status=302, headers={"Location": "/elsewhere"})

    async with serve(handler) as url:
        answer = await async_post(real_session, str(url / "app"), data=b"s3cret")

    assert answer.status == 302
    assert received == ["/app"]


async def test_wire_time_limit(real_session: ClientSession) -> None:
    """Test the time limit on a device that accepts the request and stalls."""
    release = asyncio.Event()

    async def handler(request: web.Request) -> web.Response:
        """Accept the request and answer only once released."""
        await release.wait()
        return web.Response()

    async with serve(handler) as url:
        with pytest.raises(TapoKasaTimeoutError):
            await async_post(real_session, str(url), timeout=0.05)
        release.set()


async def test_wire_time_limits_of_the_session_are_not_applied(
    socket_enabled: None,
) -> None:
    """Test that only the limit given to the helper bounds an exchange.

    A limit of the session would raise an error of the HTTP library whose
    text holds the whole address.
    """

    async def handler(request: web.Request) -> web.Response:
        """Answer after a delay longer than the limits of the session."""
        await asyncio.sleep(0.05)
        return web.Response(body=b"late")

    async with (
        ClientSession(timeout=ClientTimeout(total=0.01, sock_read=0.01)) as hasty,
        serve(handler) as url,
    ):
        answer = await async_post(hasty, str(url / f"stok={TOKEN}" / "ds"), timeout=5)

    assert (answer.status, answer.body) == (200, b"late")


async def test_wire_connection_refused(
    real_session: ClientSession, unused_tcp_port: int
) -> None:
    """Test a port on which nothing listens, which refuses the connection.

    The error of the HTTP library stays the cause, so that a caller can tell
    what happened to the connection.
    """
    with pytest.raises(TapoKasaRefusedError) as raised:
        await async_post(real_session, f"http://127.0.0.1:{unused_tcp_port}/app")

    assert isinstance(cause := raised.value.__cause__, ClientConnectorError)
    assert isinstance(cause.os_error, ConnectionRefusedError)


@asynccontextmanager
async def serve_once_per_connection(
    replies: list[bytes],
) -> AsyncGenerator[tuple[str, list[tuple[int, bytes]]]]:
    """Serve one request per connection, as a camera hub does, and yield its URL.

    The server announces that it keeps the connection, then never answers
    another request on it: it closes the connection once the next request
    arrives, as a hub that closed it after its answer leaves it to the
    client. Each request is recorded with the number of the connection it
    came on and its head, and answered with the next of the replies.
    """
    received: list[tuple[int, bytes]] = []
    numbers = count()

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Answer the first request of a connection, then hang up on the next."""
        number = next(numbers)
        with suppress(asyncio.IncompleteReadError, ConnectionError):
            head = await reader.readuntil(b"\r\n\r\n")
            length = next(
                (
                    int(line.partition(b":")[2])
                    for line in head.split(b"\r\n")
                    if line.lower().startswith(b"content-length:")
                ),
                0,
            )
            await reader.readexactly(length)
            received.append((number, head))
            body = replies[len(received) - 1]
            writer.write(
                b"HTTP/1.1 200 OK\r\nConnection: keep-alive\r\n"
                b"Content-Type: application/json\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode()
                + body
            )
            await writer.drain()
            await reader.readuntil(b"\r\n\r\n")
        writer.close()
        with suppress(ConnectionError):
            await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", received
    finally:
        server.close()
        await server.wait_closed()


# Replies of a camera hub to a login in two steps and to a write.
HUB_REPLIES: Final = [
    b'{"error_code":-40413,"result":{"data":{"nonce":"N"}}}',
    b'{"error_code":0,"result":{"stok":"T"}}',
    b'{"error_code":0,"result":{}}',
]


async def test_wire_request_on_a_connection_of_its_own(
    real_session: ClientSession,
) -> None:
    """Test requests that never take a connection back from the session.

    Each one opens a connection, asks the device to close it and leaves
    nothing behind, even though the device announces that it keeps it: the
    write that follows the login reaches a hub that answers once per
    connection.
    """
    async with serve_once_per_connection(HUB_REPLIES) as (url, received):
        answers = [
            await async_post(real_session, f"{url}/{path}", json={}, pooled=False)
            for path in ("", "", "stok=T/ds")
        ]
        connector = real_session.connector
        assert connector is not None
        idle = sum(len(kept) for kept in connector._conns.values())

    assert [answer.body for answer in answers] == HUB_REPLIES
    assert [number for number, _ in received] == [0, 1, 2]
    assert all(b"\r\nConnection: close\r\n" in head for _, head in received)
    assert idle == 0


async def test_wire_pooled_requests_share_a_connection(
    real_session: ClientSession,
) -> None:
    """Test that requests reuse the connection a device keeps, by default.

    A device that serves several requests on a connection gets them all on
    the first one. The same hub that answers once per connection then turns
    the second request away, which shows what a request of its own avoids.
    """
    peers: list[int] = []

    async def handler(request: web.Request) -> web.Response:
        """Record the port of the client and answer a success."""
        assert request.transport is not None
        peers.append(request.transport.get_extra_info("peername")[1])
        assert "Connection" not in request.headers
        return web.json_response({"error_code": 0})

    async with serve(handler) as url:
        for _ in range(3):
            await async_post(real_session, str(url / "app/request"), data=b"\x00")

    assert len(peers) == 3
    assert len(set(peers)) == 1

    async with serve_once_per_connection(HUB_REPLIES) as (url, received):
        await async_post(real_session, url, json={})
        with pytest.raises(TapoKasaConnectionError) as raised:
            await async_post(real_session, url, json={})

    assert type(raised.value) is TapoKasaConnectionError
    assert [number for number, _ in received] == [0]


@pytest.mark.parametrize("held", [True, False], ids=["open", "handed_back"])
async def test_answer_of_its_own_marks_its_connection(held: bool) -> None:
    """Test that an answer of its own marks its connection to close before it reads.

    A connection already handed back holds no protocol: nothing is marked,
    and the answer is read the way the session reads any other.
    """
    protocol = Mock()
    connection = Mock(protocol=protocol if held else None)
    response = http._ClosingResponse.__new__(http._ClosingResponse)

    with patch.object(
        ClientResponse, "start", AsyncMock(return_value=response)
    ) as start:
        assert await response.start(connection) is response

    start.assert_awaited_once_with(connection)
    assert protocol.force_close.call_count == held


async def test_session_mock_ignores_the_middleware(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a request of its own reaches a session double with its header.

    The header that asks the device to close the connection replaces any
    the caller gave, and the request is otherwise sent as a pooled one.
    """
    aioclient_mock.post(LOGIN_URL, json={"error_code": 0})

    answer = await async_post(
        session,
        LOGIN_URL,
        json={},
        headers={"Connection": "keep-alive"},
        pooled=False,
    )

    assert answer.json() == {"error_code": 0}
    assert aioclient_mock.mock_calls[-1][3].getall("Connection") == ["close"]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (b"", TapoKasaConnectionError),
        (b"\x00garbage\r\n\r\n", TapoKasaResponseError),
        (b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc", TapoKasaResponseError),
        (
            b"HTTP/1.1 200 OK\r\n\r\n" + bytes(http._MAX_BODY + 1),
            TapoKasaResponseError,
        ),
    ],
    ids=["hangs_up", "not_http", "truncated_body", "endless_body"],
)
async def test_wire_broken_answers(
    real_session: ClientSession, answer: bytes, expected: type[TapoKasaError]
) -> None:
    """Test devices that hang up or answer with something else than HTTP.

    The address holds a session token, which no part of the failure may
    show, the errors it chains included.
    """
    async with serve_raw(answer) as url:
        with pytest.raises(TapoKasaError) as raised:
            await async_post(real_session, f"{url}/stok={TOKEN}/ds")

    assert type(raised.value) is expected
    assert TOKEN not in "".join(format_exception(raised.value))


@given(JSON_OBJECTS)
def test_json_round_trip(value: dict[str, Any]) -> None:
    """Test that every object comes back from its compact text, which is ASCII."""
    text = encode_json(value)

    assert text.isascii()
    assert len(text) <= len(dumps(value))
    assert decode_json(text) == value
    assert decode_json(text.decode()) == value


@given(st.binary(max_size=64) | st.text(max_size=64))
@example(b"[]")
@example("null")
@example(b"\xff")
@example("[" * 2000)
def test_decode_json_is_total(data: bytes | str) -> None:
    """Test that any input decodes to an object or raises the response error."""
    with suppress(TapoKasaResponseError):
        assert isinstance(decode_json(data), dict)


@given(
    st.text(alphabet="0123456789abcdefABCDEF", min_size=1, max_size=40),
    st.sampled_from(["/stok={}/ds", "/stok={}", "/app/request?seq={}"]),
)
def test_endpoint_never_shows_a_token(token: str, path: str) -> None:
    """Test that the logged endpoint keeps no part of a session token."""
    endpoint = http._endpoint(URL(f"https://192.0.2.10:443{path.format(token)}"))

    assert endpoint.startswith("192.0.2.10/")
    assert len(token) < 3 or token not in endpoint.removeprefix("192.0.2.10/")
