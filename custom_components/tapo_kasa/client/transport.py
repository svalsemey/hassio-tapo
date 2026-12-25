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
the lock that keeps the exchanges of a session in order, the login requests
posted to the root of the device, which cameras take on their HTTPS port and
SPAKE2+ devices of the SMART dialect on plain HTTP, and the guard every login
of a scheme goes through. So does the choice of the connections: every
exchange of the camera dialect goes out on a connection of its own, closed
once its answer is read, since camera hubs close a connection after each
answer while they announce that they keep it, and the next request would be
written on a connection already closed. The SMART dialect reuses them.

Every refused login counts towards a lockout of the device, so the guard
lets no login out once the credentials were refused, whether a login or the
answer to a request refused them. A transport serves one connection to a
device, shared by the device, the devices it relays for and everything that
reads them, so a single refusal stops the logins of all of them: each later
login raises the refusal again at once, without any traffic, until the
credentials change, which takes another transport. The request layer hands
the refusals it reads in the answers to requests over to the transport.

A device that suspends logins tells it by a lockout code, with or without
the time left in seconds or in minutes, in the reply to a login request or
in the answer to a request of a session. The suspension is remembered for
the device, by the origin its logins are posted to, for every transport and
every identification that shares the HTTP session, so that a transport
created for a new attempt, such as the one of a config flow, sends nothing
either. No login request reaches the device while the suspension lasts. A
device that does not tell for how long is left alone for the delay after
which the integration tries it again, which the log tells once, since the
client assumes it. A lockout that tells no duration is raised with the
seconds left and the code of the suspension remembered, the one it starts
or the one already running, so that the client has a single source for
how long the logins of a device stay suspended.

One of the login requests takes no credential and does not count: the
discover request, by which a device tells whether it offers the SPAKE2+
login. A device that suspended its logins answers it with the suspension
all the same, so it waits for the end of a suspension like the others.

Two more pieces serve several schemes, which therefore behave alike. The
envelope cipher seals a request in the securePassthrough envelope under an
AES-128-CBC key and opens the answer, which cameras and the SMART devices of
the older firmware wrap the same way. The renewal delay turns the lifetime a
SMART device announces in a cookie into the time after which a KLAP or an
AES session is replaced.
"""

from abc import ABC, abstractmethod
import asyncio
from base64 import b64decode, b64encode
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
import logging
from math import ceil
from time import monotonic
from typing import Final
from weakref import WeakKeyDictionary

from aiohttp import ClientSession

from .const import (
    CODE_DEVICE_BLOCKED,
    DEFAULT_SESSION_LIFETIME,
    DEFAULT_TIMEOUT,
    KEY_ERROR_CODE,
    LIFETIME_COOKIE,
    LOCKOUT_CODES,
    LOCKOUT_DELAY,
    METHOD_LOGIN,
    MINUTE,
    SESSION_RENEWAL_MARGIN,
)
from .crypto import aes_cbc_decrypt, aes_cbc_encrypt
from .errors import (
    TapoKasaAuthError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaUnsupportedError,
)
from .http import async_post, decode_json, encode_json
from .models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
    as_object,
)

_LOGGER = logging.getLogger(__name__)

# Longest lockout in seconds taken from a device, which suspends logins for
# half an hour or so.
_MAX_LOCKOUT: Final = 86400

# Parameters of the login request by which a device tells, without any
# credential and without counting the request towards a lockout, whether it
# offers the SPAKE2+ login and with which settings.
DISCOVER_PARAMS: Final = {"sub_method": "discover"}

# Method of the envelope that carries an encrypted request.
_ENVELOPE: Final = "securePassthrough"


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaEnvelopeCipher:
    """AES-128-CBC key and vector of a session whose requests travel in an envelope.

    The same vector serves every message in both directions, each message
    being encrypted on its own. Both secrets stay out of the representation.
    """

    key: bytes = field(repr=False)
    vector: bytes = field(repr=False)

    def seal(self, request: bytes) -> bytes:
        """Return the body of the envelope that carries an encrypted request."""
        return encode_json(
            {
                "method": _ENVELOPE,
                "params": {
                    "request": b64encode(
                        aes_cbc_encrypt(self.key, self.vector, request)
                    ).decode()
                },
            }
        )

    def open(self, text: str) -> JsonObject | None:
        """Return the answer an envelope carries, None when it cannot be read.

        Some firmware puts the answer in the envelope without encrypting it,
        so a text that does not decrypt is read as the answer itself.
        """
        for decode in (self._decrypt, str.encode):
            with suppress(ValueError, TapoKasaResponseError):
                return decode_json(decode(text))
        return None

    def _decrypt(self, text: str) -> bytes:
        """Return the bytes an encrypted text holds; raise ValueError if none."""
        return aes_cbc_decrypt(self.key, self.vector, b64decode(text, validate=True))


def session_renewal(cookies: Mapping[str, str]) -> float:
    """Return the seconds after which a session is replaced, from its cookies.

    The lifetime is the positive whole number of seconds, up to the default
    one, that the cookies of the answer which opened the session announce;
    anything else gives the default. The margin is taken off a lifetime long
    enough for it, and a shorter lifetime is halved, so that a session is
    always replaced before its end and always serves for a while.
    """
    lifetime = DEFAULT_SESSION_LIFETIME
    with suppress(ValueError):
        if (
            0
            < (seconds := int(cookies.get(LIFETIME_COOKIE) or ""))
            <= DEFAULT_SESSION_LIFETIME
        ):
            lifetime = seconds
    return (
        lifetime - SESSION_RENEWAL_MARGIN
        if lifetime > 2 * SESSION_RENEWAL_MARGIN
        else lifetime / 2
    )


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

    Cameras tell the seconds left and SPAKE2+ devices the minutes. The
    longest announcement counts, within a limit no device comes near.
    """
    return min(
        max(
            (
                left * scale
                for detail in _details(reply)
                for member, scale in (("sec_left", 1), ("lockedMinute", MINUTE))
                if type(left := detail.get(member)) is int and left > 0
            ),
            default=0,
        ),
        _MAX_LOCKOUT,
    )


def lockout_error(
    reply: JsonObject, code: int, method: str | None = None
) -> TapoKasaLockoutError:
    """Return the lockout an answer refused with a lockout code announces.

    The answer is the one of a request of a session, or the refusal of a
    device that no longer accepts the request; the method is the one the
    request ran, None when it is not known. The seconds left are those the
    answer tells, 0 when it tells none.
    """
    return TapoKasaLockoutError(seconds=_seconds_left(reply), code=code, method=method)


def lockout_of(
    reply: JsonObject, method: str = METHOD_LOGIN
) -> TapoKasaLockoutError | None:
    """Return the lockout a login reply announces, None when it announces none.

    A reply announces one by a lockout code or by a duration, and only when
    it grants nothing. The code is the one the reply names, or the one of
    cameras for a reply that only tells a duration. The seconds left are 0
    when the reply does not tell them. The method is the one of the login
    step the reply answers.
    """
    if login_result(reply) is not None:
        return None
    code = next((code for code in login_codes(reply) if code in LOCKOUT_CODES), None)
    if not (seconds := _seconds_left(reply)) and code is None:
        return None
    return TapoKasaLockoutError(
        seconds=seconds, code=code or CODE_DEVICE_BLOCKED, method=method
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class _Suspension:
    """Logins a device suspended, and the code it told it with."""

    # Reading of the monotonic clock from which the device takes logins again.
    until: float
    code: int


# Logins the devices suspended, by the origin the logins of each device are
# posted to, for each HTTP session of the client. Home Assistant shares one
# session between every entry and every flow of the integration, so that a
# suspension met by any of them holds for all of them, and it goes with the
# session.
_SUSPENSIONS: Final = WeakKeyDictionary[ClientSession, dict[str, _Suspension]]()


def suspension(session: ClientSession, origin: str) -> TapoKasaLockoutError | None:
    """Return the lockout of a device that suspends its logins, None when it does not.

    The lockout carries the seconds left, rounded up, and the code the
    device told it with. A suspension that ended is forgotten.
    """
    if (known := _SUSPENSIONS.get(session, {}).get(origin)) is None:
        return None
    if (left := ceil(known.until - monotonic())) > 0:
        return TapoKasaLockoutError(seconds=left, code=known.code, method=METHOD_LOGIN)
    del _SUSPENSIONS[session][origin]
    return None


def suspend(
    session: ClientSession, origin: str, lockout: TapoKasaLockoutError
) -> TapoKasaLockoutError:
    """Remember that a device suspended its logins, and return the lockout to raise.

    A device that tells no duration is left alone for LOCKOUT_DELAY, which
    the log tells at warning level since the client assumes it. Such a
    lockout met while a suspension is remembered, as when one refusal is
    reported twice or when a request already on its way meets the
    suspension another one announced, leaves the remembered one as it is.

    The lockout to raise is the one met when it tells its duration. One
    that tells none gives way to a lockout made of the seconds left and
    the code of the suspension remembered, the one it starts or the one
    already running, and of the method of the lockout met, so that whoever
    reports a lockout tells how long the client keeps its logins back.
    That lockout, handed back once raised, renews the suspension with the
    same code and with its seconds left, rounded up to the second.
    """
    if not lockout.seconds:
        if (known := suspension(session, origin)) is not None:
            return TapoKasaLockoutError(
                seconds=known.seconds, code=known.code, method=lockout.method
            )
        _LOGGER.warning(
            "Device at %s suspended its logins without telling for how long, "
            "no login is sent to it for %s minutes",
            origin,
            LOCKOUT_DELAY // MINUTE,
        )
        lockout = TapoKasaLockoutError(
            seconds=LOCKOUT_DELAY, code=lockout.code, method=lockout.method
        )
    _SUSPENSIONS.setdefault(session, {})[origin] = _Suspension(
        until=monotonic() + lockout.seconds, code=lockout.code
    )
    return lockout


def spake_offer(reply: JsonObject) -> JsonObject | None:
    """Return the SPAKE2+ settings a discover reply offers, None without any.

    A device that offers the login lists them in a tpap object of its
    result; any other reply, a refusal included, offers nothing.
    """
    return (
        offer
        if isinstance(offer := as_object(login_result(reply)).get("tpap"), dict)
        else None
    )


class TapoKasaTransport(ABC):
    """Session with one device, protecting the requests exchanged with it.

    The HTTP session, the connection parameters, the credentials and the time
    limit of one exchange are kept for the subclasses as _session,
    _connection, _credentials and _timeout, next to the address of the device
    as _authority and _origin, to the lock of its exchanges as _lock and to
    whether its exchanges may reuse a connection as _pooled.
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
        # Camera hubs close the connection after each answer while they
        # announce that they keep it, so no request of the camera dialect
        # goes out on a connection that served another one.
        self._pooled = connection.dialect is not TapoKasaDialect.CAMERA
        # The counters and the keys of a session only make sense in the order
        # the device receives the requests, and two logins at once would
        # cancel each other: a subclass holds the lock around each exchange.
        self._lock = asyncio.Lock()
        # First refusal of the credentials, after which no login is sent.
        self._refusal: TapoKasaAuthError | None = None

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

    def note_refusal(self, err: TapoKasaAuthError) -> TapoKasaAuthError:
        """Take note of a refusal of the credentials or of a lockout.

        A lockout is remembered for the device while it lasts, for every
        transport sharing the HTTP session. Any other refusal keeps every
        later login of the transport from being sent: the first one is kept
        and told in the log, the next ones change nothing.

        The error returned is the one to raise: the refusal itself, and for
        a lockout the one suspend gives, which tells the suspension
        remembered when the lockout met tells no duration.
        """
        if isinstance(err, TapoKasaLockoutError):
            return suspend(self._session, self._origin, err)
        if self._refusal is None:
            self._refusal = err
            _LOGGER.debug(
                "Device at %s refused the credentials, no login is sent to it "
                "until they change",
                self._origin,
            )
        return err

    async def _async_logged_in[T](self, login: Callable[[], Awaitable[T]]) -> T:
        """Run a login of the scheme through the guard and return what it gives.

        Once the credentials were refused, a new error of the same refusal is
        raised without any traffic, and while the device suspends its logins
        the lockout is raised with the seconds left. A refusal or a lockout
        the login meets is noted, then raised as note_refusal returns it.
        """
        if (refusal := self._refusal) is not None:
            raise TapoKasaAuthError(code=refusal.code, method=refusal.method)
        if (lockout := suspension(self._session, self._origin)) is not None:
            raise lockout
        try:
            return await login()
        except TapoKasaAuthError as err:
            if (noted := self.note_refusal(err)) is err:
                raise
            raise noted from err

    async def _async_login_step(
        self, params: JsonObject, headers: Mapping[str, str]
    ) -> JsonObject:
        """Send one login request to the root of the device and return its reply."""
        return await async_login_request(
            self._session,
            self._origin,
            params,
            headers=headers,
            timeout=self._timeout,
            pooled=self._pooled,
        )


async def async_login_request(
    session: ClientSession,
    origin: str,
    params: JsonObject,
    *,
    headers: Mapping[str, str],
    timeout: float,
    pooled: bool = True,
) -> JsonObject:
    """Send one login request to the root of a device and return its reply.

    While the device suspends its logins, nothing is sent and the lockout is
    raised with the seconds left, since every login request may prolong it.
    A reply that refuses the login is searched for a lockout, told by its
    code or by its duration, which is remembered and raised as
    TapoKasaLockoutError as suspend returns it. Any other reply is returned
    as it is. The identification of a device sends its requests this way,
    before any transport exists. Without pooled, the request goes out on a
    connection of its own, closed once the reply is read, as a request of
    the camera dialect does.
    """
    if (lockout := suspension(session, origin)) is not None:
        raise lockout
    reply = (
        await async_post(
            session,
            origin,
            json={"method": METHOD_LOGIN, "params": params},
            headers=headers,
            timeout=timeout,
            pooled=pooled,
        )
    ).json()
    if (lockout := lockout_of(reply)) is not None:
        raise suspend(session, origin, lockout)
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
