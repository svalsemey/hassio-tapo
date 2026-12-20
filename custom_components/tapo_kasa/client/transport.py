"""Base class of the transports of the Tapo / Kasa client and their registry.

A transport owns the session with one device: it logs in or shakes hands when
needed, protects each request, exchanges it over HTTP and hands back the
decoded answer. It knows nothing about the meaning of a request, which
belongs to the request layer above it, and it never repeats a request on its
own beyond what its handshake needs.

Every protection scheme has its transport class, written in its own module.
Each class registers itself here under the scheme it implements, so that the
transport of a device is built from its connection parameters alone, without
this module knowing the classes.

What the schemes share lives in the base class: the address of the device,
the lock that keeps the exchanges of a session in order, and the login
requests of the HTTPS port of cameras. Those requests count towards a
lockout of the device, whichever scheme sends them, so the base class reads
the lockout a reply announces, remembers it and sends nothing while it lasts.
"""

from abc import ABC, abstractmethod
import asyncio
from collections.abc import Callable, Mapping
from math import ceil
from time import monotonic
from typing import Final

from aiohttp import ClientSession

from .const import CODE_DEVICE_BLOCKED, DEFAULT_TIMEOUT, KEY_ERROR_CODE, METHOD_LOGIN
from .errors import TapoKasaLockoutError, TapoKasaUnsupportedError
from .http import async_post
from .models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaEncryption,
    as_object,
)

# Longest lockout in seconds taken from a device, which suspends logins for
# half an hour or so.
_MAX_LOCKOUT: Final = 86400


def _details(reply: JsonObject) -> tuple[JsonObject, ...]:
    """Return the places where a login reply holds the details of a refusal.

    Their location depends on the firmware and on the step of the login.
    """
    return (
        as_object(reply.get("error_info")),
        as_object(reply.get("data")),
        result := as_object(reply.get("result")),
        as_object(result.get("data")),
    )


def login_result(reply: JsonObject) -> JsonObject | None:
    """Return the result of a login reply that grants what was asked.

    Such a reply carries a result with the code of a success or, as some
    firmware leaves it out, without any code. Any other reply gives None.
    """
    return (
        result
        if isinstance(result := reply.get("result"), dict)
        and reply.get(KEY_ERROR_CODE) in (None, 0)
        else None
    )


def login_codes(reply: JsonObject) -> tuple[int, ...]:
    """Return the error codes of a login reply, the most specific ones first.

    The detail codes come before the code at the top of the reply, which
    firmware reuses for refusals of different kinds.
    """
    return tuple(
        code
        for code in (
            *(detail.get("code") for detail in _details(reply)),
            reply.get(KEY_ERROR_CODE),
        )
        if type(code) is int
    )


def _seconds_left(reply: JsonObject) -> int:
    """Return the seconds a login reply says a lockout still lasts, 0 for none.

    The longest announcement counts, within a limit no device comes near.
    """
    return min(
        max(
            (
                left
                for detail in _details(reply)
                if type(left := detail.get("sec_left")) is int and left > 0
            ),
            default=0,
        ),
        _MAX_LOCKOUT,
    )


class TapoKasaTransport(ABC):
    """Session with one device, protecting the requests exchanged with it.

    The HTTP session, the connection parameters, the credentials and the time
    limit of one exchange are kept for the subclasses as _session,
    _connection, _credentials and _timeout, next to the address of the device
    as _authority and _origin and to the lock of its exchanges as _lock.
    """

    def __init__(
        self,
        session: ClientSession,
        connection: TapoKasaConnection,
        credentials: TapoKasaCredentials,
        *,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Store what is needed to reach the device, without any traffic."""
        self._session = session
        self._connection = connection
        self._credentials = credentials
        self._timeout = timeout
        # An IPv6 address only makes a URL between brackets, and the port is
        # always written out, as the vendor application does.
        self._authority = (
            f"{f'[{host}]' if ':' in (host := connection.host) else host}"
            f":{connection.port}"
        )
        self._origin = f"{'https' if connection.https else 'http'}://{self._authority}"
        # The counters and the keys of a session only make sense in the order
        # the device receives the requests, and two logins at once would
        # cancel each other: a subclass holds the lock around each exchange.
        self._lock = asyncio.Lock()
        # Reading of the monotonic clock until which the device refuses logins.
        self._locked_until = 0.0

    @abstractmethod
    async def async_send(self, request: JsonObject) -> JsonObject:
        """Send one request and return the decoded answer of the device.

        The session is opened on the first request and again after a reset.
        The answer is returned untouched: its error code is the business of
        the caller. Only a failure of the envelope around it raises here.
        """

    @abstractmethod
    def reset(self) -> None:
        """Forget the session, so that the next request opens a new one.

        Nothing is sent to the device, and repeating the call is harmless.
        """

    async def async_close(self) -> None:
        """Forget the session for good.

        The HTTP session belongs to the caller and stays open.
        """
        self.reset()

    @property
    def media_hash(self) -> str | None:
        """Return the upper-case password hash the device accepted at login.

        The media service authenticates with that form of the password. The
        value is None for a scheme without such a hash, and as long as no
        login succeeded.
        """
        return None

    async def _async_login_step(
        self, params: JsonObject, headers: Mapping[str, str]
    ) -> JsonObject:
        """Send one login request to the HTTPS port of a camera and return its reply.

        While a lockout the device announced lasts, nothing is sent and the
        lockout is raised again with the seconds left, since every request
        of a login may prolong it. A reply that refuses the login is searched
        for a lockout, told by its code or by seconds left: its end is
        remembered and it is raised as TapoKasaLockoutError. Any other reply
        is returned as it is.
        """
        if (left := ceil(self._locked_until - monotonic())) > 0:
            raise TapoKasaLockoutError(
                seconds=left, code=CODE_DEVICE_BLOCKED, method=METHOD_LOGIN
            )
        reply = (
            await async_post(
                self._session,
                self._origin,
                json={"method": METHOD_LOGIN, "params": params},
                headers=headers,
                timeout=self._timeout,
            )
        ).json()
        if login_result(reply) is None and (
            (seconds := _seconds_left(reply))
            or CODE_DEVICE_BLOCKED in login_codes(reply)
        ):
            self._locked_until = monotonic() + seconds
            raise TapoKasaLockoutError(
                seconds=seconds, code=CODE_DEVICE_BLOCKED, method=METHOD_LOGIN
            )
        return reply


# Transport class of each protection scheme, filled by the transport modules
# when they are imported.
_REGISTRY: Final = dict[TapoKasaEncryption, type[TapoKasaTransport]]()


def register_transport[T: type[TapoKasaTransport]](
    encryption: TapoKasaEncryption,
) -> Callable[[T], T]:
    """Return a class decorator that registers the transport of a scheme."""

    def register(transport: T) -> T:
        """Register the class and return it unchanged."""
        _REGISTRY[encryption] = transport
        return transport

    return register


def create_transport(
    session: ClientSession,
    connection: TapoKasaConnection,
    credentials: TapoKasaCredentials,
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> TapoKasaTransport:
    """Build the transport of the protection scheme a connection names.

    A scheme without a registered transport raises TapoKasaUnsupportedError.
    """
    if (transport := _REGISTRY.get(connection.encryption)) is None:
        raise TapoKasaUnsupportedError(scheme=connection.encryption)
    return transport(session, connection, credentials, timeout=timeout)
