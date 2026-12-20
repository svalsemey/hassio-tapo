"""TPAP transport of the Tapo / Kasa client: SPAKE2+ login, AES-CCM channel.

Recent camera firmware replaces the digest login by a password-authenticated
key exchange. Before its first login the transport asks the device once in
which hash form it expects the account name. The login itself takes two
requests on the same address. The first one registers the exchange: the
client sends a random number and receives the salt, the share and the random
number of the device, with the form in which the device keeps the password.
The second one carries the share and the confirmation of the client, and the
device answers with its own confirmation, a session token, the first sequence
number and the lifetime of the session. The cryptography of the exchange
lives in the spake2p module.

Every later request is a binary frame posted to an address that holds the
session token: a sequence number on four bytes, then the request encrypted
and authenticated with AES-128-CCM under a nonce made of a prefix fixed by the
login and of that number. The answer is a frame of the same form, under the
number of the request it answers. Both directions share the key and the
prefix, so an answer under another number, such as an earlier answer of the
session played back, and the frame of the request sent back as it is are
refused as unusable answers. The channel only carries batches, so a request
made of a single method travels as a batch of one and its answer is taken
back out of the batch. A batch that succeeds without that answer leaves the
method unanswered, which is what the caller is told.

A device holds one of two hashes of the account password, and nothing tells
which before a login succeeds. The first login tries both, and the one that
worked is the only one tried afterwards, because every refused proof counts
towards the lockout of the device. A lockout is remembered for the time the
device announced, during which nothing is sent to it.

The transport logs in on the first request and again once the lifetime is
over. It never repeats a request: a session the device no longer accepts is
forgotten and reported as lost, which leaves the decision to the caller. A
failed or cancelled exchange also forgets the session, since the sequence
number the device expects next is then unknown.
"""

import asyncio
from base64 import b64decode, b64encode
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from http import HTTPStatus
from itertools import count
import logging
from secrets import token_bytes
from time import monotonic
from typing import Final, override

from aiohttp import ClientSession, hdrs
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
from cryptography.hazmat.primitives.constant_time import bytes_eq

from .const import (
    APP_HEADERS,
    AUTH_CODES,
    CODE_NOT_QUERIED,
    CODE_SESSION_EXPIRED,
    DEFAULT_TIMEOUT,
    KEY_ERROR_CODE,
    METHOD_BATCH,
    METHOD_LOGIN,
    RETRYABLE_CODES,
    USERNAME_CODES,
)
from .crypto import md5_hex, sha256_hex
from .errors import (
    TapoKasaAuthError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaUnsupportedError,
)
from .http import TapoKasaHttpResponse, async_post, decode_json, encode_json
from .models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaEncryption,
)
from .spake2p import (
    TapoKasaSpake2pKeys,
    channel_keys,
    derive_verifiers,
    login_context,
    scalar_from_seed,
    shadow_credential,
    spake2p_prove,
)
from .transport import TapoKasaTransport, login_codes, login_result, register_transport

_LOGGER = logging.getLogger(__name__)

# Account of the local login. The devices know no other one, whatever the
# name of the account the password belongs to.
_USERNAME: Final = "admin"

# Forms of the account password a device may hold, in the order they are
# tried at the first login.
_PASSCODE_FORMS: Final = (md5_hex, partial(sha256_hex, upper=True))

# What the client offers when it registers an exchange: SPAKE2+ on P-256 with
# SHA-256, AES-128-CCM for the channel, and the account password as secret.
_CIPHER_SUITES: Final = (1,)
_CHANNEL_CIPHERS: Final = ("aes_128_ccm",)
_PASSCODE_TYPE: Final = "userpw"

# Bytes of the random number of the client, which enters the transcript.
_RANDOM_BYTES: Final = 32

# Random bytes the secret scalar of an exchange is reduced from, eight more
# than the order of the curve needs so that the reduction is uniform.
_SEED_BYTES: Final = 40

# Most PBKDF2 iterations computed. The number comes from the device before
# it has proved anything, and each iteration costs time here.
_MAX_ITERATIONS: Final = 1_000_000

# Bytes of the sequence number that starts a frame and ends its nonce, and
# of the authentication tag that ends a frame.
_SEQUENCE_BYTES: Final = 4
_TAG_BYTES: Final = 16

# Largest sequence number, after which the numbers start again from zero.
_SEQUENCE_MASK: Final = 0xFFFFFFFF

# Bytes of the base nonce of a session that start the nonce of every frame.
_NONCE_PREFIX_BYTES: Final = 8

# Lifetime in seconds of a session whose device does not tell it, and the
# longest one taken from a device. Any other announcement counts as none.
_DEFAULT_LIFETIME: Final = 3600
_MAX_LIFETIME: Final = 86400

# Pause in seconds before the second attempt of a new login with the passcode
# form that worked before. Some firmware refuses the first proof that follows
# the end of a session and accepts the same one a moment later.
_RELOGIN_PAUSE: Final = 2.0

# Codes by which a device refuses the proof of the client: the session code
# that the login reuses for it, and the authentication failure of this login.
_PROOF_CODES: Final = frozenset({CODE_SESSION_EXPIRED, -40418})

# Codes of a login answer that put the credentials in question.
_CREDENTIAL_CODES: Final = _PROOF_CODES | AUTH_CODES | USERNAME_CODES

# Codes of a refused frame that a new session can clear: the general ones and
# the authentication tag the device could not verify.
_SESSION_CODES: Final = RETRYABLE_CODES | {-40420}

# Content types of the login requests and of the frames.
_JSON_TYPE: Final = "application/json"
_FRAME_TYPE: Final = "application/octet-stream"


def _login_result(reply: JsonObject) -> JsonObject:
    """Return the result of a login step, or raise what its refusal amounts to.

    A detail code takes precedence over the code at the top, which is the
    less specific of the two. A reply with neither a result nor a code
    raises TapoKasaResponseError.
    """
    if (result := login_result(reply)) is not None:
        return result
    codes = login_codes(reply)
    if (
        refused := next((code for code in codes if code in _CREDENTIAL_CODES), None)
    ) is not None:
        raise TapoKasaAuthError(code=refused, method=METHOD_LOGIN)
    if code := next(filter(None, reversed(codes)), 0):
        raise TapoKasaDeviceError(code=code, method=METHOD_LOGIN)
    raise TapoKasaResponseError


def _iterations(value: object) -> int:
    """Return the number of PBKDF2 iterations a device asks for.

    Anything else than a positive integer within the limit raises ValueError.
    """
    if type(value) is not int or not 0 < value <= _MAX_ITERATIONS:
        raise ValueError("Unusable number of iterations")
    return value


def _prove(
    passcode: str, user_random: bytes, seed: bytes, register: JsonObject
) -> TapoKasaSpake2pKeys | None:
    """Compute the client side of an exchange from the answer that registers it.

    The credential is the passcode in the form the device keeps it, and None
    is returned when the device names a form the client does not know. An
    answer that lacks a value, or holds one that cannot be used, raises
    TapoKasaResponseError. The computation takes tens of milliseconds and is
    meant to run outside the event loop.
    """
    try:
        if (
            credential := shadow_credential(passcode, register.get("extra_crypt"))
        ) is None:
            return None
        w0, w1 = derive_verifiers(
            credential,
            b64decode(register["dev_salt"]),
            _iterations(register.get("iterations")),
        )
        return spake2p_prove(
            w0=w0,
            w1=w1,
            scalar=scalar_from_seed(seed),
            verifier_share=b64decode(register["dev_share"]),
            context=login_context(user_random, b64decode(register["dev_random"])),
        )
    except (KeyError, TypeError, ValueError) as err:
        raise TapoKasaResponseError from err


def _refusal_code(response: TapoKasaHttpResponse) -> int | None:
    """Return the error code of an answer sent in clear text, None for a frame.

    A device that refuses a frame answers with a JSON object instead of a
    frame. A frame may start with the same byte as such an object, so only a
    body that really is an object with an error code counts as a refusal.
    """
    with suppress(TapoKasaResponseError):
        if (
            response.body[:1] == b"{"
            and type(code := response.json().get(KEY_ERROR_CODE)) is int
            and code
        ):
            return code
    return None


@dataclass(frozen=True, slots=True, kw_only=True)
class _Channel:
    """Encrypted channel a login opened.

    None of the secrets shows in the representation of the channel.
    """

    # Address the frames are posted to, session token included.
    url: str = field(repr=False)
    # Cipher of the session key.
    cipher: AESCCM = field(repr=False)
    # Bytes that start the nonce of every frame.
    nonce_prefix: bytes = field(repr=False)
    # Sequence numbers of the frames to come.
    sequence: Iterator[int] = field(repr=False)
    # Monotonic time from which the device no longer knows the session.
    deadline: float

    def seal(self, payload: bytes) -> bytes:
        """Return the frame of a request, under the next sequence number."""
        number = (next(self.sequence) & _SEQUENCE_MASK).to_bytes(_SEQUENCE_BYTES)
        return number + self.cipher.encrypt(self.nonce_prefix + number, payload, None)

    def open(self, response: TapoKasaHttpResponse, frame: bytes) -> JsonObject:
        """Return the answer a device sent to the frame of a request.

        A refusal in clear text raises TapoKasaRetryableError when its code,
        or the HTTP status, tells that a new session can clear it, and
        TapoKasaDeviceError otherwise. A frame that does not carry the
        sequence number of the request, that is the request itself, that
        fails its authentication or that does not hold a JSON object raises
        TapoKasaResponseError. An answer sealed under the key and the nonce of
        the request repeats its frame only when it repeats its plain text.
        """
        code = _refusal_code(response)
        if response.status == HTTPStatus.UNAUTHORIZED or code in _SESSION_CODES:
            raise TapoKasaRetryableError(code=code or 0)
        if code is not None:
            raise TapoKasaDeviceError(code=code)
        if (
            response.body == frame
            or response.body[:_SEQUENCE_BYTES] != frame[:_SEQUENCE_BYTES]
        ):
            raise TapoKasaResponseError
        try:
            return decode_json(
                self.cipher.decrypt(
                    self.nonce_prefix + frame[:_SEQUENCE_BYTES],
                    response.body[_SEQUENCE_BYTES:],
                    None,
                )
            )
        except InvalidTag as err:
            raise TapoKasaResponseError from err


@register_transport(TapoKasaEncryption.TPAP)
class TapoKasaTpapTransport(TapoKasaTransport):
    """Session with a device that logs in with SPAKE2+ and encrypts with AES-CCM.

    The password of the credentials is the one of the account the device is
    bound to. Their user name takes no part in the login.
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
        super().__init__(session, connection, credentials, timeout=timeout)
        self._headers = APP_HEADERS | {hdrs.REFERER: self._origin}
        self._channel: _Channel | None = None
        # Account name in the hash form the device expects, once it is known.
        self._username: str | None = None
        # Index of the passcode form the device accepted, once one was.
        self._passcode_form: int | None = None

    @override
    async def async_send(self, request: JsonObject) -> JsonObject:
        """Send one request and return the decoded answer of the device.

        A request that is not a batch travels as a batch of one, and the
        answer returned is then the one the batch holds for it. A batch that
        comes back without it is returned whole when it carries an error
        code, so that the caller sees it. One that reports a success is
        replaced by the code of a method left unanswered: its own code would
        pass for the success of the method.
        """
        payload = encode_json(
            {"method": METHOD_BATCH, "params": {"requests": [request]}}
            if (single := request.get("method") != METHOD_BATCH)
            else request
        )
        async with self._lock:
            try:
                if (
                    channel := self._channel
                ) is None or monotonic() >= channel.deadline:
                    channel = self._channel = await self._async_login()
                answer = channel.open(
                    await async_post(
                        self._session,
                        channel.url,
                        data=(frame := channel.seal(payload)),
                        headers=self._headers
                        | {hdrs.CONTENT_TYPE: _FRAME_TYPE, hdrs.ACCEPT: _FRAME_TYPE},
                        timeout=self._timeout,
                    ),
                    frame,
                )
            except TapoKasaError, asyncio.CancelledError:
                self.reset()
                raise
        match answer:
            case {"result": {"responses": [dict() as response, *_]}} if single:
                return response
        return (
            answer
            if not single or answer.get(KEY_ERROR_CODE)
            else {KEY_ERROR_CODE: CODE_NOT_QUERIED}
        )

    @override
    def reset(self) -> None:
        """Forget the session, so that the next request opens a new one.

        What was learned about the device, such as the passcode form it
        accepts, is kept.
        """
        self._channel = None

    @property
    @override
    def media_hash(self) -> str | None:
        """Return the upper-case SHA-256 hash of the password after a login.

        The media service of these devices takes that form whichever
        passcode form their login accepted.
        """
        return (
            None
            if self._passcode_form is None
            else sha256_hex(self._credentials.password, upper=True)
        )

    async def _async_ask(self, sub_method: str, **params: object) -> JsonObject:
        """Send one login request and return the reply of the device."""
        return await self._async_login_step(
            {"sub_method": sub_method, **params},
            self._headers | {hdrs.ACCEPT: _JSON_TYPE},
        )

    async def _async_step(self, sub_method: str, **params: object) -> JsonObject:
        """Run one step of the exchange and return its result.

        A refusal is raised as the error it amounts to.
        """
        return _login_result(await self._async_ask(sub_method, **params))

    async def _async_login(self) -> _Channel:
        """Open a session and return its channel.

        An empty password is refused without any traffic. The first login
        asks the device how it expects the account name, then tries the
        passcode forms in turn. A later one tries the form that worked
        before, twice at most and with a pause in between. The credentials
        are reported as refused once every attempt had its proof refused.
        """
        if not (password := self._credentials.password):
            raise TapoKasaAuthError(method=METHOD_LOGIN)
        if self._username is None:
            # A device announces the hash type 1 when it expects the account
            # name as an upper-case SHA-256 digest, and nothing, or another
            # type, when it expects an MD5 digest.
            match await self._async_ask("discover"):
                case {"result": {"tpap": {"user_hash_type": 1}}}:
                    self._username = sha256_hex(_USERNAME, upper=True)
                case _:
                    self._username = md5_hex(_USERNAME)
        for attempt, form in enumerate(
            range(len(_PASSCODE_FORMS))
            if (known := self._passcode_form) is None
            else (known, known)
        ):
            if attempt and known is not None:
                await asyncio.sleep(_RELOGIN_PAUSE)
            if not isinstance(
                outcome := await self._async_handshake(_PASSCODE_FORMS[form](password)),
                TapoKasaAuthError,
            ):
                self._passcode_form = form
                return outcome
            refusal = outcome
            _LOGGER.debug("Proof of passcode form %s refused by the device", form)
        raise refusal

    async def _async_handshake(self, passcode: str) -> _Channel | TapoKasaAuthError:
        """Run one exchange with a passcode and return the channel it opens.

        A proof the device refuses is returned as the error it amounts to,
        since another passcode form may still be accepted. Every other
        failure is raised: nothing can be concluded from it about the
        passcode. A device that accepts the proof but fails its own
        confirmation does not hold the password either, which is reported as
        refused credentials. The exchange is computed in a worker thread.
        """
        register = await self._async_step(
            "pake_register",
            username=self._username,
            user_random=b64encode(user_random := token_bytes(_RANDOM_BYTES)).decode(),
            cipher_suites=list(_CIPHER_SUITES),
            encryption=list(_CHANNEL_CIPHERS),
            passcode_type=_PASSCODE_TYPE,
        )
        if (
            keys := await asyncio.to_thread(
                _prove, passcode, user_random, token_bytes(_SEED_BYTES), register
            )
        ) is None:
            raise TapoKasaUnsupportedError(scheme=TapoKasaEncryption.TPAP)
        try:
            share = await self._async_step(
                "pake_share",
                user_share=b64encode(keys.share).decode(),
                user_confirm=b64encode(keys.confirmation).decode(),
            )
        except TapoKasaAuthError as err:
            # A lockout derives from the same class and is raised with the
            # other refusals that say nothing about the passcode form.
            if err.code not in _PROOF_CODES:
                raise
            return err
        try:
            confirmation = b64decode(share["dev_confirm"])
        except (KeyError, TypeError, ValueError) as err:
            raise TapoKasaResponseError from err
        if not (
            isinstance(token := share.get("stok"), str)
            and token
            and type(start := share.get("start_seq")) is int
        ):
            raise TapoKasaResponseError
        if not bytes_eq(confirmation, keys.expected):
            raise TapoKasaAuthError(method=METHOD_LOGIN)
        lifetime = (
            expired
            if type(expired := share.get("expired")) is int
            and 0 < expired <= _MAX_LIFETIME
            else _DEFAULT_LIFETIME
        )
        key, nonce = channel_keys(keys.shared_key)
        _LOGGER.debug("Login accepted by the device, session valid for %s s", lifetime)
        return _Channel(
            url=f"{self._origin}/stok={token}/ds",
            cipher=AESCCM(key, tag_length=_TAG_BYTES),
            nonce_prefix=nonce[:_NONCE_PREFIX_BYTES],
            sequence=count(start),
            deadline=monotonic() + lifetime,
        )
