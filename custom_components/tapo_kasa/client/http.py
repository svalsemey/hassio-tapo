"""HTTP exchange helper of the Tapo / Kasa client.

Every transport and the ONVIF client reach a device through async_post, the
only place of the client that touches the HTTP session. The session is the
one handed in by the caller and is never created, configured or closed here.
The JSON text of the bodies is written and read here as well, so that every
module sends the same compact form and refuses the same malformed answers.

The devices present self-signed certificates that match no host name, and
some firmware only negotiates cipher suites the platform leaves out of its
defaults. Each request therefore carries a TLS context without verification
that adds those suites to the defaults. The context is built once, in memory,
since it loads no certificate.

Cookies never go through the cookie store of the session: a shared store
ignores the cookies of hosts addressed by IP address, may send back more than
the device tolerates and may quote the values. The cookies to send are written
to the Cookie header as given, the store is emptied for the host beforehand,
and the cookies an answer sets are returned with it.

An HTTP status is never a failure here, because its meaning depends on the
protocol spoken over the exchange. Failures of the exchange itself are mapped
to the exceptions of the client, and one debug record per answer names the
host, the first path segment, the status and the duration. Paths and bodies
are never logged, since they carry session tokens and credentials, and a
failure never chains an error of the HTTP library whose text quotes them. A
connection the host refused has an error of its own, since nothing was
written: the request can be sent again, whatever it does.

The session keeps the connection of an answer for the next request to the
same host, which is how most devices are reached. Camera hubs close their
connection after each answer while they announce that they keep it, and a
request written on such a connection fails without reaching the device. The
requests that must not take that risk ask for a connection of their own:
the session marks it to be closed before it reads the head of the answer,
whatever the device announces there, and the request asks the device to
close it as well.

An answer is read completely, within the time limit and up to a size no
device comes near, so that a host posing as a device cannot exhaust the
memory. Its JSON text is refused beyond a nesting no device comes near
either, so that such a host cannot exhaust the stack of the code that walks
answers.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from json import dumps, loads
import logging
import ssl
from time import monotonic
from typing import Any, Final, override

from aiohttp import (
    ClientConnectionError,
    ClientConnectorError,
    ClientError,
    ClientHandlerType,
    ClientRequest,
    ClientResponse,
    ClientResponseError,
    ClientSession,
    ClientTimeout,
    hdrs,
)
from aiohttp.connector import Connection
from multidict import CIMultiDict
from yarl import URL

from .const import DEFAULT_TIMEOUT
from .errors import (
    TapoKasaConnectionError,
    TapoKasaRefusedError,
    TapoKasaResponseError,
    TapoKasaTimeoutError,
)
from .models import JsonObject

_LOGGER = logging.getLogger(__name__)

# Cipher suites added to the defaults of the platform, which hold neither a
# static RSA key exchange nor a SHA-1 authentication code although some
# firmware negotiates nothing else.
_LEGACY_CIPHERS: Final = (
    "AES256-GCM-SHA384",
    "AES256-SHA256",
    "AES128-GCM-SHA256",
    "AES128-SHA256",
    "AES256-SHA",
    "AES128-SHA",
    "ECDHE-RSA-AES128-SHA",
    "ECDHE-RSA-AES256-SHA",
)

# Time limits of the session, all switched off. The limit of an exchange is
# enforced around it as a whole, and the error the HTTP library raises for a
# limit of its own quotes the complete address, session token included.
_NO_LIMITS: Final = ClientTimeout(
    total=None, connect=None, sock_connect=None, sock_read=None
)

# Largest answer accepted, in bytes. Device answers stay far below it, even
# for a batch of reads or a list of events.
_MAX_BODY: Final = 4 * 1024 * 1024

# Deepest nesting of arrays and objects accepted in a JSON text. Answers nest
# about ten levels, twice that when a hub relays them in its own envelope.
# The code that tidies, stores and redacts answers walks them one call per
# level, and the decoder of the platform accepts thousands of levels well
# within the largest answer, so a deeper answer would exhaust the stack of
# the interpreter there instead of being refused here.
_MAX_DEPTH: Final = 64

# Attributes of a Set-Cookie header that take a value, in lower case. Any
# other name=value part of such a header is a cookie: some devices send
# several cookies in one header, separated like attributes.
_COOKIE_ATTRIBUTES: Final = frozenset(
    {"domain", "expires", "max-age", "path", "priority", "samesite"}
)


def encode_json(value: JsonObject) -> bytes:
    """Return the compact JSON text of an object, as the bytes to send.

    Every body the client writes has this one form, which matters where a
    signature is computed over the bytes of a request.
    """
    return dumps(value, separators=(",", ":")).encode()


def _shallow(value: JsonObject) -> bool:
    """Tell whether arrays and objects nest at most _MAX_DEPTH levels deep in an object.

    The object is walked one level at a time rather than recursively, so
    that the check holds whatever the depth.
    """
    level: list[JsonObject | list[Any]] = [value]
    for _ in range(_MAX_DEPTH):
        if not (
            level := [
                child
                for item in level
                for child in (item.values() if isinstance(item, dict) else item)
                if isinstance(child, dict | list)
            ]
        ):
            return True
    return False


def decode_json(data: bytes | str) -> JsonObject:
    """Decode JSON text that must hold an object.

    A text that is not valid JSON, nests arrays and objects deeper than any
    device answer does or holds anything else than an object raises
    TapoKasaResponseError.
    """
    try:
        value = loads(data)
    except (ValueError, RecursionError) as err:
        raise TapoKasaResponseError from err
    if isinstance(value, dict) and _shallow(value):
        return value
    raise TapoKasaResponseError


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaHttpResponse:
    """Complete answer of a device to one HTTP request."""

    status: int
    body: bytes
    # Name -> value of the cookies set by the answer.
    cookies: Mapping[str, str]

    def json(self) -> JsonObject:
        """Decode the body as a JSON object, or raise TapoKasaResponseError."""
        return decode_json(self.body)


@cache
def _tls_context() -> ssl.SSLContext:
    """Return the TLS context shared by every exchange.

    The suites are appended to the enabled ones by name, because the default
    cipher string of the platform excludes whole families for good and cannot
    simply be extended. Nothing is read from disk: without verification the
    context needs no certificate authority.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.set_ciphers(
        ":".join(
            (*(cipher["name"] for cipher in context.get_ciphers()), *_LEGACY_CIPHERS)
        )
    )
    return context


def _cookies(response: ClientResponse) -> dict[str, str]:
    """Return the cookies an answer sets, by name.

    The raw headers complete the parsed cookies and take precedence over
    them: they keep the pairs a strict parser drops as unknown attributes,
    and the values exactly as the device wrote them.
    """
    return {name: morsel.value for name, morsel in response.cookies.items()} | {
        name: pair[2].strip()
        for header in response.headers.getall(hdrs.SET_COOKIE, ())
        for part in header.split(";")
        if (pair := part.partition("="))[1]
        and (name := pair[0].strip())
        and name.lower() not in _COOKIE_ATTRIBUTES
    }


async def _body(response: ClientResponse) -> bytes:
    """Return the body of an answer, refusing one beyond the size limit."""
    body = bytearray()
    async for chunk in response.content.iter_chunked(_MAX_BODY):
        body += chunk
        if len(body) > _MAX_BODY:
            raise TapoKasaResponseError
    return bytes(body)


class _ClosingResponse(ClientResponse):
    """Answer whose connection is closed once it is read, never kept for another."""

    @override
    async def start(self, connection: Connection) -> ClientResponse:
        """Mark the connection to be closed, then read the head of the answer.

        The session hands the connection back as soon as the whole answer
        has arrived, which for a short answer happens while its head is
        read: the mark has to come first, so that the connection is closed
        then rather than kept, whatever the answer announces.
        """
        if (protocol := connection.protocol) is not None:
            protocol.force_close()
        return await super().start(connection)


async def _unpooled(
    request: ClientRequest, handler: ClientHandlerType
) -> ClientResponse:
    """Send a request whose connection is closed once its answer is read."""
    request.response_class = _ClosingResponse
    return await handler(request)


def _refused(err: Exception) -> bool:
    """Tell whether a failure of the exchange is a connection the host refused.

    The HTTP library reports it with the error of the socket, and a failure
    may also be that error itself. A name that does not resolve, a host out
    of reach and a failed TLS handshake are other failures.
    """
    return isinstance(
        err.os_error if isinstance(err, ClientConnectorError) else err,
        ConnectionRefusedError,
    )


def _endpoint(url: URL) -> str:
    """Return the host and the first path segment of a URL, for the log.

    The segment is cut at its first equals sign, because the session token of
    a camera is the value of the first segment of its request path.
    """
    return f"{url.host}/{url.path.lstrip('/').partition('/')[0].partition('=')[0]}"


async def async_post(
    session: ClientSession,
    url: str,
    *,
    data: bytes | None = None,
    json: JsonObject | None = None,
    headers: Mapping[str, str] | None = None,
    cookies: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    pooled: bool = True,
) -> TapoKasaHttpResponse:
    """Post a body to a device and return its complete answer.

    A JSON object, when given, is sent instead of data as compact UTF-8 text,
    with a JSON content type unless the headers already name one. The time
    limit covers the whole exchange, body included. Redirects are not
    followed, as no device sends any and the request may carry credentials.

    A pooled request takes a connection the session kept from an earlier
    answer, and leaves its own to the session. Without pooled, the request
    goes out on a new connection, with the header that asks the device to
    close it, and through a middleware of the session that replaces the
    class of the answer by one that marks the connection to be closed
    before the head of the answer is read: the session then closes it once
    the answer is read, even when the device announces that it keeps it,
    which the header alone would not achieve. The middlewares of the session
    are left out for that request.

    A device that does not answer in time raises TapoKasaTimeoutError and an
    answer that is not valid HTTP or exceeds the size limit raises
    TapoKasaResponseError. A connection the host refused to open raises
    TapoKasaRefusedError, and one that cannot be opened otherwise or breaks
    raises TapoKasaConnectionError, as does a request that cannot be written
    at all, because the address does not make a URL or a header value is
    not allowed on the wire. Both keep the error of the HTTP library as
    their cause.
    """
    request_headers = CIMultiDict(headers or {})
    if json is not None:
        data = encode_json(json)
        request_headers.setdefault(hdrs.CONTENT_TYPE, "application/json")
    if not pooled:
        request_headers[hdrs.CONNECTION] = "close"
    if cookies:
        request_headers[hdrs.COOKIE] = "; ".join(
            f"{name}={value}" for name, value in cookies.items()
        )
    start = monotonic()
    try:
        # The store would otherwise add its cookies for the host to the
        # request and override the ones of the header.
        if host := (target := URL(url)).host:
            session.cookie_jar.clear_domain(host)
        async with (
            asyncio.timeout(timeout),
            session.post(
                target,
                data=data,
                headers=request_headers,
                ssl=_tls_context(),
                allow_redirects=False,
                timeout=_NO_LIMITS,
                middlewares=None if pooled else (_unpooled,),
            ) as response,
        ):
            answer = TapoKasaHttpResponse(
                status=response.status,
                body=await _body(response),
                cookies=_cookies(response),
            )
    except TimeoutError as err:
        raise TapoKasaTimeoutError from err
    except (ClientConnectionError, OSError, ValueError) as err:
        raise (
            TapoKasaRefusedError if _refused(err) else TapoKasaConnectionError
        ) from err
    except ClientResponseError:
        # The text of this error quotes the complete address, and the address
        # of a session holds its token: the cause is left out of the failure.
        raise TapoKasaResponseError from None
    except ClientError as err:
        raise TapoKasaResponseError from err
    _LOGGER.debug(
        "POST to %s answered HTTP %s in %.3f s",
        _endpoint(target),
        answer.status,
        monotonic() - start,
    )
    return answer
