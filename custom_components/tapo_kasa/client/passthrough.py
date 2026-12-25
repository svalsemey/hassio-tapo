"""Camera HTTPS control channel of the Tapo / Kasa client.

Cameras, doorbells and camera hubs take their requests on an HTTPS port with
two addresses: the root, where a session is opened, and a path made of the
session token, where every request then goes. The transport opens the session
when the first request needs one, and again after the session was forgotten.

A login starts with a request that names the account and carries a nonce of
the client. Recent firmware answers with a challenge: a nonce of its own and
a proof that it knows the password. The proof is checked here against the
SHA-256 form of the password and then against its MD5 form, before anything
derived from the password is sent: a wrong password costs a single request
and nothing leaves the client. The form that matches gives the digest that
completes the login, the AES key and vector of the session and the key of
the request tags. Older firmware answers that it takes the MD5 form itself;
the session it grants is not encrypted and its requests travel as they are,
protected by TLS alone. Which of the two a device speaks is decided at every
login, from its first answer, so a login never takes more than two requests.
That matters because a device counts them and suspends logins after too many.

In an encrypted session a request is wrapped in an envelope, numbered by a
counter that starts where the device said, and signed by a tag computed over
the very bytes of the body. The answer comes back encrypted inside a similar
envelope, or in clear when the device did not wrap it.

The failures of a login are told apart because their remedies differ: logins
suspended for a while, firmware that only accepts the SPAKE2+ login, which
another transport speaks, an account name or a password the device refuses.
A login request refused as one that misses parameters comes from firmware
that only takes the SPAKE2+ login from local applications, whatever it
answers to the discover request, which some cameras refuse as well: the
device is identified again for that login, which tells whether its
third-party compatibility setting turns the client away. Once the device
refused the account name or the password, the guard of every login lets no
other one out until the credentials change.

Once a session is open, an answer telling that the device no longer knows it
drops the session before the failure is raised, so that the next request
logs in again. The expired status, and in an encrypted session a session
code at the top of the envelope, come before the device opens the request,
which the failure tells; in a session without encryption the code at the
top is the answer of the request itself, and only the code of an expired
session tells that much. Every request goes out on a connection of its own,
closed once its answer is read, as camera hubs close theirs after each
answer while they announce that they keep it.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from http import HTTPStatus
from itertools import count
import logging
from secrets import token_hex
from typing import Final, override

from aiohttp import ClientSession

from .const import (
    APP_HEADERS,
    AUTH_CODES,
    CODE_INVALID_NONCE,
    CODE_MISSING_PARAMS,
    CODE_SESSION_EXPIRED,
    DEFAULT_TIMEOUT,
    KEY_ERROR_CODE,
    METHOD_LOGIN,
    RETRYABLE_CODES,
    SECURE_GENERATION,
    SESSION_CODES,
    USERNAME_CODES,
)
from .crypto import md5_hex, sha256_hex
from .errors import (
    TapoKasaAuthError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaUnsupportedError,
)
from .http import async_post, encode_json
from .models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaEncryption,
    as_object,
    as_text,
)
from .transport import (
    TapoKasaEnvelopeCipher,
    TapoKasaTransport,
    login_codes,
    login_result,
    register_transport,
)

_LOGGER = logging.getLogger(__name__)

# Login scheme asked for in the first request of a login, and listed by the
# firmware that speaks it: the challenge and digest login.
_SECURE_LOGIN: Final = str(SECURE_GENERATION)

# Size in bytes of the nonce of the client, sent as 16 hexadecimal characters.
_NONCE_BYTES: Final = 8

# Size in bytes of the AES key and of the vector, cut from SHA-256 digests.
_KEY_BYTES: Final = 16

# Labels that tell the digest of the AES key from the digest of the vector.
_KEY_LABEL: Final = "lsk"
_VECTOR_LABEL: Final = "ivb"

# Hash forms of the password a device may hold, in the order they are tried.
_HASH_FORMS: Final = (sha256_hex, md5_hex)

# Group of the administrator account, the only one whose session can control
# the device.
_ADMIN_GROUP: Final = "root"

# Headers every request carries, next to the two that name the device. They
# are the ones of the vendor application.
_HEADERS: Final = APP_HEADERS | {
    "Content-Type": "application/json; charset=UTF-8",
    "Accept": "application/json",
    "Accept-Encoding": "gzip, deflate",
}

# HTTP statuses that answer a request of a session the device dropped: 401
# for an expired one, which the device answers before it opens the request,
# and 500 for one displaced by a newer login, which may follow a request it
# ran.
_LOST_STATUSES: Final = frozenset(
    {HTTPStatus.UNAUTHORIZED, HTTPStatus.INTERNAL_SERVER_ERROR}
)

# Codes of a login reply that refuse the credentials. The two codes of a lost
# session mean something else during a login, where no session exists yet:
# the device does not let the account in.
_REFUSED_CODES: Final = AUTH_CODES | {CODE_SESSION_EXPIRED, CODE_INVALID_NONCE}


def _verdict(reply: JsonObject) -> TapoKasaError | None:
    """Return the failure a login reply tells whatever its step, None without one.

    It is read before anything else, because its reply looks like the
    invitation of older firmware to send the MD5 form of the password: an
    account name the device does not accept.
    """
    return next(
        (
            TapoKasaAuthError(code=code, method=METHOD_LOGIN)
            for code in login_codes(reply)
            if code in USERNAME_CODES
        ),
        None,
    )


def _failure(reply: JsonObject) -> TapoKasaError:
    """Return the failure of a login reply that neither challenges nor lets in.

    A reply without a code, or with the code of a success but nothing of
    what a success brings, cannot be used at all.
    """
    if type(code := reply.get(KEY_ERROR_CODE)) is not int or not code:
        return TapoKasaResponseError()
    return (
        TapoKasaAuthError
        if code in _REFUSED_CODES
        else TapoKasaRetryableError
        if code in RETRYABLE_CODES
        else TapoKasaDeviceError
    )(code=code, method=METHOD_LOGIN)


def _granted(reply: JsonObject) -> JsonObject:
    """Return the result of the login reply that opens a session.

    A reply that grants a token is a success with the code of one or, as
    some firmware leaves it out, without any code. Any other reply raises the
    failure it tells. So does a session granted to an account that is not the
    administrator: the device lets such an account in but leaves it without
    control.
    """
    if (result := login_result(reply)) is None or as_text(result.get("stok")) is None:
        raise _failure(reply)
    if result.get("user_group", _ADMIN_GROUP) != _ADMIN_GROUP:
        raise TapoKasaAuthError(method=METHOD_LOGIN)
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class _Cipher(TapoKasaEnvelopeCipher):
    """Keys of an encrypted session and the counter of its requests.

    The device derives the key and the vector once, at the login. None of
    the secrets shows in the representation of the cipher.
    """

    # Upper-case digest of the password hash and the client nonce, which
    # starts the text every request tag is computed over.
    tag_key: str = field(repr=False)
    # Number of the next request, counted from the one the device gave.
    numbers: Iterator[int] = field(repr=False)

    def sign(self, body: bytes) -> dict[str, str]:
        """Return the headers that number a body and prove where it comes from.

        The number is used up whatever becomes of the request, as the device
        counts the requests it receives.
        """
        number = str(next(self.numbers))
        return {
            "Seq": number,
            "Tapo_tag": sha256_hex(
                self.tag_key.encode() + body + number.encode(), upper=True
            ),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class _Channel:
    """Session a device granted: its token and, when encrypted, its cipher.

    The token stays out of the representation of the session.
    """

    stok: str = field(repr=False)
    cipher: _Cipher | None


@register_transport(TapoKasaEncryption.PASSTHROUGH)
class TapoKasaPassthroughTransport(TapoKasaTransport):
    """Session with a camera, a doorbell or a camera hub over HTTPS.

    Requests are sent one at a time, under the lock of the transport: the
    counter and the tag of a request only make sense in the order the device
    receives them, and a login replaces the session before.
    """

    def __init__(
        self,
        session: ClientSession,
        connection: TapoKasaConnection,
        credentials: TapoKasaCredentials,
        *,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Prepare the address and the headers of the device, without traffic.

        The channel only exists over HTTPS, whatever the connection
        parameters say: a password hash never travels in clear.
        """
        super().__init__(session, connection, credentials, timeout=timeout)
        self._origin = f"https://{self._authority}"
        self._headers = _HEADERS | {"Host": self._authority, "Referer": self._origin}
        self._channel: _Channel | None = None
        self._media_hash: str | None = None

    @property
    @override
    def media_hash(self) -> str | None:
        """Return the upper-case password hash the device accepted at login.

        The hash of the last successful login is kept when the session is
        forgotten, since the device still holds the same one.
        """
        return self._media_hash

    @override
    def reset(self) -> None:
        """Forget the session, so that the next request logs in again."""
        self._channel = None

    @override
    async def async_send(self, request: JsonObject) -> JsonObject:
        """Send one request and return the decoded answer of the device.

        The tag is computed over the body handed to the HTTP helper, which
        sends bytes untouched. A session the device no longer knows is
        forgotten and reported as retryable: by its HTTP status, by a code
        that can mean nothing else, or by an answer its keys cannot read.
        The expired status, a session code at the top of an encrypted
        envelope and the code of an expired session raise
        TapoKasaSessionLostError, since the device then ran nothing of the
        request. Any other reply without an encrypted answer is the answer
        itself.
        """
        async with self._lock:
            if (channel := self._channel) is None:
                channel = self._channel = await self._async_logged_in(self._async_login)
            body, headers = encode_json(request), self._headers
            if (cipher := channel.cipher) is not None:
                body = cipher.seal(body)
                headers = headers | cipher.sign(body)
            response = await async_post(
                self._session,
                f"{self._origin}/stok={channel.stok}/ds",
                data=body,
                headers=headers,
                timeout=self._timeout,
                pooled=self._pooled,
            )
            if response.status in _LOST_STATUSES:
                raise self._lost(
                    request, unrun=response.status == HTTPStatus.UNAUTHORIZED
                )
            if (
                type(code := (reply := response.json()).get(KEY_ERROR_CODE)) is int
                and code in SESSION_CODES
            ):
                raise self._lost(
                    request,
                    code,
                    unrun=cipher is not None or code == CODE_SESSION_EXPIRED,
                )
            if cipher is None or not isinstance(
                text := as_object(reply.get("result")).get("response"), str
            ):
                return reply
            if (answer := cipher.open(text)) is None:
                raise self._lost(request)
            return answer

    def _lost(
        self, request: JsonObject, code: int = 0, *, unrun: bool = False
    ) -> TapoKasaRetryableError:
        """Forget the session and return the failure that reports it lost.

        With unrun, the device turned the request down before running it,
        which TapoKasaSessionLostError tells.
        """
        self.reset()
        return (TapoKasaSessionLostError if unrun else TapoKasaRetryableError)(
            code=code, method=request.get("method")
        )

    async def _async_exchange(self, params: JsonObject) -> JsonObject:
        """Send one login request and return its reply.

        A reply that tells a failure whatever the step raises it, a lockout
        first. A request refused as missing parameters raises
        TapoKasaUnsupportedError naming the SPAKE2+ scheme, without any
        further request: firmware that turns the login down that way takes
        that login, and some refuse the discover request that would offer
        it. The HTTP status is not looked at: firmware does not agree on the
        status of a refusal, and the body always tells it.
        """
        reply = await self._async_login_step(params, self._headers)
        if reply.get(KEY_ERROR_CODE) == CODE_MISSING_PARAMS:
            raise TapoKasaUnsupportedError(scheme=TapoKasaEncryption.TPAP)
        if (error := _verdict(reply)) is not None:
            raise error
        return reply

    async def _async_login(self) -> _Channel:
        """Open a session with the login the device speaks, and return it.

        The first reply is a challenge on firmware with the secure login and
        an invitation to send the MD5 form of the password on older firmware.
        That form can be replayed, so it is never sent to a device known to
        speak the secure login, by the generation recorded when the device
        was identified or by the schemes its reply lists.
        """
        username, password = self._credentials.username, self._credentials.password
        account: JsonObject = {
            "cnonce": (cnonce := token_hex(_NONCE_BYTES).upper()),
            "encrypt_type": _SECURE_LOGIN,
            "username": username,
        }
        data = as_object(
            as_object((reply := await self._async_exchange(account)).get("result")).get(
                "data"
            )
        )
        if (
            (code := reply.get(KEY_ERROR_CODE)) == CODE_INVALID_NONCE
            and isinstance(nonce := data.get("nonce"), str)
            and isinstance(confirm := data.get("device_confirm"), str)
        ):
            return await self._async_secure_login(account, cnonce, nonce, confirm)
        if (
            code == CODE_SESSION_EXPIRED
            and (self._connection.login_version or 0) < SECURE_GENERATION
            and _SECURE_LOGIN
            not in (
                schemes if isinstance(schemes := data.get("encrypt_type"), list) else ()
            )
        ):
            stok = _granted(
                await self._async_exchange(
                    {
                        "hashed": True,
                        "password": (hashed := md5_hex(password, upper=True)),
                        "username": username,
                    }
                )
            )["stok"]
            return self._opened(_Channel(stok=stok, cipher=None), hashed)
        raise _failure(reply)

    async def _async_secure_login(
        self, account: JsonObject, cnonce: str, nonce: str, confirm: str
    ) -> _Channel:
        """Answer the challenge of a device and return the encrypted session.

        The proof of the device is its digest of both nonces around the
        password hash, followed by the nonces. A proof that matches no form
        of the password refuses the credentials without another request.
        """
        password = self._credentials.password
        if (
            match := next(
                (
                    (hashed, proof)
                    for form in _HASH_FORMS
                    if (
                        proof := sha256_hex(
                            cnonce + (hashed := form(password, upper=True)) + nonce,
                            upper=True,
                        )
                    )
                    + nonce
                    + cnonce
                    == confirm
                ),
                None,
            )
        ) is None:
            raise TapoKasaAuthError(method=METHOD_LOGIN)
        hashed, proof = match
        result = _granted(
            await self._async_exchange(
                account
                | {
                    "digest_passwd": sha256_hex(hashed + cnonce + nonce, upper=True)
                    + cnonce
                    + nonce
                }
            )
        )
        if type(start := result.get("start_seq")) is not int:
            raise TapoKasaResponseError
        key, vector = (
            bytes.fromhex(sha256_hex(label + cnonce + nonce + proof))[:_KEY_BYTES]
            for label in (_KEY_LABEL, _VECTOR_LABEL)
        )
        return self._opened(
            _Channel(
                stok=result["stok"],
                cipher=_Cipher(
                    key=key,
                    vector=vector,
                    tag_key=sha256_hex(hashed + cnonce, upper=True),
                    numbers=count(start),
                ),
            ),
            hashed,
        )

    def _opened(self, channel: _Channel, hashed: str) -> _Channel:
        """Record the password hash a login was granted with and return its session."""
        self._media_hash = hashed
        _LOGGER.debug(
            "Session opened, %s",
            "not encrypted" if channel.cipher is None else "encrypted",
        )
        return channel
