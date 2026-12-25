"""AES transport of the Tapo / Kasa client: RSA key exchange, AES-128-CBC channel.

Older firmware of the SMART dialect, such as that of the first sensor hubs,
protects its requests with a passthrough over plain HTTP. Every exchange is
a JSON post to the same address. The first one, the handshake, carries a
public RSA key of the client; the device answers with an AES-128 key and
vector encrypted under it, and with a session cookie whose lifetime it may
tell in seconds. Every later request travels encrypted in an envelope, and
the answer comes back in a similar envelope, encrypted or, on some firmware,
as JSON text in clear. The first request of a session logs in: it names the
account by the SHA-1 digest of its user name and proves the password by its
SHA-1 digest, or by the password itself on firmware of the first login
version. The device then grants a token that every later request names in
its address.

The RSA key pair is the same for every device and every session of the
process. It is generated once, in a worker thread, the first time a session
is opened, and the body of the handshake is built with it once for all: the
device needs to know the length of that body, which is only exact for a
body sent as bytes.

A device that refuses the credentials, or that no longer knows the session,
only accepts a new login after a new handshake, so either failure forgets
the whole session. The login is never tried with an account other than the
one configured: the account built into the firmware only lets in a device
never bound to an account, and trying it would hide a password that no
longer matches. Only the user name is tried a second time, trimmed and in
lower case, when it differs from what was typed, since the device holds the
e-mail address of the account as it was created. Once every form was
refused, the guard of every login lets no other one out until the
credentials change. A lockout the device announces to a login ends it at
once, whatever form is left to try.

Firmware that replaced this scheme by the SPAKE2+ login still announces it
but turns the handshake down with the code of unknown credentials, which is
reported as the scheme to use instead: a device can take such an update
while it is in use, so the code means it at every handshake, the first one
or a later one. The same code in the answer to a login or to a request only
tells a session to open again, since the handshake of that session went
through.

A request is never repeated here: a lost session is reported as a failure
worth another attempt, which opens a new one. The device tells it by a code
at the top of the envelope, in place of the encrypted answer, which shows
that it ran nothing of the request: the failure says so, and even a write
can be sent again on a new session. A failure of the connection leaves the
session in place, as the device identifies it by its cookie and its token,
not by the connection.
"""

import asyncio
from base64 import b64decode, b64encode
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import cache
from http import HTTPStatus
import logging
from time import monotonic, time
from typing import Final, override

from aiohttp import ClientSession, hdrs
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from .const import (
    AUTH_CODES,
    CODE_UNKNOWN_CREDENTIALS,
    DEFAULT_TIMEOUT,
    KEY_ERROR_CODE,
    RETRYABLE_CODES,
    SESSION_CODES,
)
from .crypto import rsa_decrypt, rsa_private_key, rsa_public_pem, sha1_hex
from .errors import (
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaUnsupportedError,
)
from .http import TapoKasaHttpResponse, async_post, encode_json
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
    lockout_of,
    login_result,
    register_transport,
    session_renewal,
)

_LOGGER = logging.getLogger(__name__)

# Path of every exchange; the requests of a logged-in session add the token
# to its query.
_PATH: Final = "/app"

# Headers of every exchange, the ones of the vendor application.
_HEADERS: Final = {
    hdrs.CONTENT_TYPE: "application/json",
    hdrs.ACCEPT: "application/json",
    "requestByApp": "true",
}

# Methods of the handshake and of the login.
_HANDSHAKE: Final = "handshake"
_LOGIN: Final = "login_device"

# Size in bits of the RSA key of the client, the one devices expect.
_RSA_BITS: Final = 1024

# Size in bytes of the AES key and of the vector, which a device hands out
# one after the other.
_KEY_BYTES: Final = 16

# Text a session cookie has in its name. Firmware names it TP_SESSIONID;
# any cookie whose name holds this text, whatever its letter case, is sent
# back with the requests of the session, and no other one.
_SESSION_MARK: Final = "SESSIONID"

# First login version whose firmware takes the SHA-1 digest of the password
# instead of the password itself.
_DIGEST_VERSION: Final = 2

# Codes at the top of the envelope of a request that tell the session is no
# longer usable: a lost session, or credentials the device no longer accepts
# for it, which a new login settles one way or the other.
_LOST_CODES: Final = SESSION_CODES | AUTH_CODES


@dataclass(frozen=True, slots=True, kw_only=True)
class _ClientKey:
    """RSA key pair of the client with the handshake body that carries it.

    The key stays out of the representation.
    """

    private: RSAPrivateKey = field(repr=False)
    # Compact JSON body of the handshake, sent as bytes so that its length
    # travels exactly.
    handshake: bytes = field(repr=False)


@cache
def _client_key() -> _ClientKey:
    """Return the RSA key pair of the process and its handshake body.

    Generating the key takes milliseconds, so this runs in a worker thread,
    and only once.
    """
    private = rsa_private_key(_RSA_BITS)
    return _ClientKey(
        private=private,
        handshake=encode_json(
            {"method": _HANDSHAKE, "params": {"key": rsa_public_pem(private)}}
        ),
    )


def _encoded(text: str) -> str:
    """Return a text as the base64 of its UTF-8 bytes."""
    return b64encode(text.encode()).decode()


@dataclass(frozen=True, slots=True, kw_only=True)
class _AesSession:
    """Session a handshake opened, logged in once it holds a token.

    The cookies and the token stay out of the representation.
    """

    # AES-128-CBC key and vector the handshake handed out.
    cipher: TapoKasaEnvelopeCipher
    # Session cookie to send back with every request of the session.
    cookies: Mapping[str, str] = field(repr=False)
    # Reading of the monotonic clock from which the session is not used.
    expiry: float
    token: str | None = field(default=None, repr=False)


@register_transport(TapoKasaEncryption.AES)
class TapoKasaAesTransport(TapoKasaTransport):
    """Session with a device that hands out its AES key by an RSA exchange.

    The credentials are the ones of the account the device is bound to: the
    e-mail address and the password.
    """

    def __init__(
        self,
        session: ClientSession,
        connection: TapoKasaConnection,
        credentials: TapoKasaCredentials,
        *,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Prepare the address and the login parameters, without any traffic.

        The device takes the SHA-1 digest of the password from the second
        login version on and the password itself before; a device that
        announces no version is of the first one.
        """
        super().__init__(session, connection, credentials, timeout=timeout)
        self._url = f"{self._origin}{_PATH}"
        self._secret = (
            {"password2": _encoded(sha1_hex(credentials.password))}
            if (connection.login_version or 0) >= _DIGEST_VERSION
            else {"password": _encoded(credentials.password)}
        )
        # Forms of the user name to log in with, in the order they are
        # tried, until one is accepted.
        self._usernames = tuple(
            dict.fromkeys((name := credentials.username, name.strip().lower()))
        )
        self._aes: _AesSession | None = None

    @override
    async def async_send(self, request: JsonObject) -> JsonObject:
        """Send one request under the session, opening one when needed.

        A session that is missing or past its lifetime is replaced first.
        One the device no longer knows, told by the code of its envelope,
        which raises TapoKasaSessionLostError, and one whose answer cannot
        be read, are forgotten before the failure is raised. An envelope
        that carries no answer is returned as it is, so that the caller
        reads its code.
        """
        async with self._lock:
            if (session := self._aes) is None or monotonic() >= session.expiry:
                session = self._aes = await self._async_logged_in(self._async_open)
            reply = await self._async_exchange(
                f"{self._url}?token={session.token}",
                session.cipher.seal(encode_json(request)),
                session.cookies,
            )
            if type(code := reply.get(KEY_ERROR_CODE)) is int and code in _LOST_CODES:
                self.reset()
                raise TapoKasaSessionLostError(code=code, method=request.get("method"))
            if not isinstance(
                text := as_object(reply.get("result")).get("response"), str
            ):
                return reply
            if (answer := session.cipher.open(text)) is None:
                self.reset()
                raise TapoKasaResponseError
            return answer

    @override
    def reset(self) -> None:
        """Forget the session, so that the next request opens a new one."""
        self._aes = None

    async def async_handshake(self) -> None:
        """Exchange keys with the device without logging in.

        Nothing derived from the credentials is sent, so the exchange only
        tells whether the device speaks the scheme, which is how a device is
        identified without UDP. It raises what the handshake of a session
        raises, and the session it opens is not kept. It goes through the
        guard of the logins it starts, so that nothing is sent to a device
        that suspends them, and a suspension it meets is remembered.
        """
        async with self._lock:
            await self._async_logged_in(self._async_handshake)

    async def _async_exchange(
        self, url: str, body: bytes, cookies: Mapping[str, str]
    ) -> JsonObject:
        """Post a body to the device and return its decoded reply."""
        return (await self._async_post(url, body, cookies)).json()

    async def _async_post(
        self, url: str, body: bytes, cookies: Mapping[str, str] | None = None
    ) -> TapoKasaHttpResponse:
        """Post a body to the device and return its answer, checked for success.

        A server error of the device, such as the one it answers a request
        whose length it cannot tell, raises TapoKasaConnectionError; any
        other status than a success raises TapoKasaResponseError.
        """
        response = await async_post(
            self._session,
            url,
            data=body,
            headers=_HEADERS,
            cookies=cookies,
            timeout=self._timeout,
        )
        if response.status >= HTTPStatus.INTERNAL_SERVER_ERROR:
            raise TapoKasaConnectionError
        if response.status != HTTPStatus.OK:
            raise TapoKasaResponseError
        return response

    def _failure(self, reply: JsonObject, method: str) -> TapoKasaError:
        """Return the failure a handshake or login reply that grants nothing tells.

        A reply without a code, or with the code of a success, is unusable.
        The code of unknown credentials is told by where it comes: in the
        answer to the handshake, it names the SPAKE2+ scheme, however many
        handshakes succeeded before; in the answer to the login, it tells
        a lost session, since the handshake just went through.
        """
        if (lockout := lockout_of(reply, method)) is not None:
            return lockout
        if type(code := reply.get(KEY_ERROR_CODE)) is not int or not code:
            return TapoKasaResponseError()
        if code == CODE_UNKNOWN_CREDENTIALS:
            return (
                TapoKasaUnsupportedError(scheme=TapoKasaEncryption.TPAP)
                if method == _HANDSHAKE
                else TapoKasaRetryableError(code=code, method=method)
            )
        return (
            TapoKasaRetryableError
            if code in RETRYABLE_CODES
            else TapoKasaAuthError
            if code in AUTH_CODES
            else TapoKasaDeviceError
        )(code=code, method=method)

    async def _async_open(self) -> _AesSession:
        """Open a session and log in, then return the session.

        The previous session is forgotten first. Each form of the user name
        still worth trying gets a handshake of its own, since a device only
        accepts a new login after a new handshake; once a form was accepted,
        it is the only one tried. The credentials are reported refused when
        every form was.
        """
        self.reset()
        refusal = TapoKasaAuthError(method=_LOGIN)
        for username in self._usernames:
            session = await self._async_handshake()
            try:
                token = await self._async_login(session, username)
            except TapoKasaLockoutError:
                raise
            except TapoKasaAuthError as err:
                refusal = err
                _LOGGER.debug("Login refused by the device for one user name form")
                continue
            self._usernames = (username,)
            return replace(session, token=token)
        raise refusal

    async def _async_handshake(self) -> _AesSession:
        """Exchange keys with the device and return the session it opens.

        The key of the client comes from a worker thread. A reply that names
        no usable key, or a key that does not decrypt to an AES key and its
        vector, is an unusable answer.
        """
        client = await asyncio.get_running_loop().run_in_executor(None, _client_key)
        response = await self._async_post(self._url, client.handshake)
        if (result := login_result(reply := response.json())) is None:
            raise self._failure(reply, _HANDSHAKE)
        try:
            material = rsa_decrypt(
                client.private, b64decode(result["key"], validate=True)
            )
        except (KeyError, TypeError, ValueError) as err:
            raise TapoKasaResponseError from err
        if len(material) != 2 * _KEY_BYTES:
            raise TapoKasaResponseError
        cookies = response.cookies
        return _AesSession(
            cipher=TapoKasaEnvelopeCipher(
                key=material[:_KEY_BYTES], vector=material[_KEY_BYTES:]
            ),
            cookies={
                name: value
                for name, value in cookies.items()
                if _SESSION_MARK in name.upper()
            },
            expiry=monotonic() + session_renewal(cookies),
        )

    async def _async_login(self, session: _AesSession, username: str) -> str:
        """Log in under a fresh session and return the token the device grants.

        A refusal at the top of the envelope or inside the answer raises the
        failure its code tells, and an answer without a token is unusable.
        """
        reply = await self._async_exchange(
            self._url,
            session.cipher.seal(
                encode_json(
                    {
                        "method": _LOGIN,
                        "params": {"username": _encoded(sha1_hex(username))}
                        | self._secret,
                        "request_time_milis": round(time() * 1000),
                    }
                )
            ),
            session.cookies,
        )
        if isinstance(text := as_object(reply.get("result")).get("response"), str):
            if (answer := session.cipher.open(text)) is None:
                raise TapoKasaResponseError
            reply = answer
        if (result := login_result(reply)) is None:
            raise self._failure(reply, _LOGIN)
        if (token := as_text(result.get("token"))) is None:
            raise TapoKasaResponseError
        _LOGGER.debug("AES session opened with %s", self._connection.host)
        return token
