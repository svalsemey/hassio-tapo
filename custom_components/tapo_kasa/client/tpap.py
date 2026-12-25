"""TPAP transport of the Tapo / Kasa client: SPAKE2+ login, AES-CCM channel.

Recent camera firmware replaces the digest login by a password-authenticated
key exchange, and so does recent firmware of the SMART dialect, such as that
of the sensor hubs, on plain HTTP. Before its first login the transport asks
the device once in which hash form it expects the account name. The login
itself takes two requests on the same address. The first one registers the
exchange: the client sends a random number and receives the salt, the share
and the random number of the device, with the form in which the device keeps
the password. The second one carries the share and the confirmation of the
client, and the device answers with its own confirmation, a session token,
the first sequence number and the lifetime of the session. The cryptography
of the exchange lives in the spake2p module.

Every later request is a binary frame posted to an address that holds the
session token: a sequence number on four bytes, then the request encrypted
and authenticated with AES-128-CCM under a nonce made of a prefix fixed by the
login and of that number. The answer is a frame of the same form, under the
number of the request it answers. Both directions share the key and the
prefix, so an answer under another number, such as an earlier answer of the
session played back, and the frame of the request sent back as it is are
refused as unusable answers. The channel of a camera only carries batches,
so a request made of a single method travels as a batch of one and its
answer is taken back out of the batch. A batch that succeeds without that
answer leaves the method unanswered, which is what the caller is told. A
device of the SMART dialect takes every request as it is.

A camera holds one of two hashes of the account password, and nothing tells
which before a login succeeds. The first login tries both, and the one that
worked is the only one tried afterwards, because every refused proof counts
towards the lockout of the device. A device of the SMART dialect starts from
the password itself, or from the account name and the password when it asks
for no other form. Once every form was refused, the guard of every login
lets no other one out until the credentials change. A lockout, announced at
the login or in the refusal of a frame, is remembered for the time the
device tells, during which nothing is sent to it.

A camera whose third-party compatibility setting is off takes the register,
then refuses the proof of every passcode form as it refuses a wrong
password. Nothing in its answers tells the two apart, so the login reports
refused credentials, which the integration tells along with that setting.
Only a camera that refuses the register itself, with the code of missing
parameters by which cameras turn the older login down while that setting
is not applied to them or with the one of invalid arguments, is reported as
that setting: such a refusal comes before any proof and says nothing about
the password.

The answer of a SMART device to the discover request is checked before any
login: it has to offer the login with the account password, with the
transport security of the connection and without a certificate check the
client cannot make. Its port has to be the one of the connection as well,
unless the connection goes through a port the user chose, such as a
forwarded one, of which the device knows nothing. A device that offers
nothing in particular, as it does while its third-party compatibility is
on, takes the usual settings. A device may also announce that it holds an
attestation certificate, which it presents only to a client that asks for
it with a nonce of its own: the client never asks, since the confirmation
of the exchange already proves that the device holds the password, and
such a device takes the login like any other. The cipher suite, the
channel cipher and the form of the password a device asks for are checked
as well before the client proves anything, so that a login the client
cannot finish never counts towards a lockout.

The transport logs in on the first request and again once the lifetime is
over. It never repeats a request: a session the device no longer accepts is
forgotten and reported as lost, which leaves the decision to the caller. A
device turns a frame down in clear text before it opens it, so a frame
refused for its session ran nothing, which the error raised tells. The code
of too many attempts is one of those refusals: the vendor applications log
in again on it, and it only tells that the device suspended its logins when
it comes with minutes left or no attempt left, the device then refusing the
next login all the same. A frame whose exchange fails or is cancelled on
its way, or that a device too busy to serve it turns down with a server
error, leaves the session in place: the device binds a session to its
token, not to the connection, and a hub that answers late was waiting for a
paired device. The next frame takes the next number, and a device that
refuses it reports the session lost, like any other refusal.

The camera dialect sends every request on a connection of its own, closed
once its answer is read, as camera hubs close theirs after each answer even
when they announce otherwise. The SMART dialect keeps its connections.
"""

import asyncio
from base64 import b64decode, b64encode
from collections.abc import Callable, Iterator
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
    AUTOMATIC_PORTS,
    CODE_ATTEMPTS_EXCEEDED,
    CODE_DEVICE_BLOCKED,
    CODE_INVALID_ARGUMENTS,
    CODE_MISSING_PARAMS,
    CODE_NOT_QUERIED,
    CODE_SESSION_EXPIRED,
    DEFAULT_TIMEOUT,
    HIGHEST_PORT,
    KEY_ERROR_CODE,
    METHOD_BATCH,
    METHOD_LOGIN,
    RETRYABLE_CODES,
    SHADOW_TYPE,
    USERNAME_CODES,
)
from .crypto import md5_hex, sha256_hex
from .errors import (
    TapoKasaAuthError,
    TapoKasaCompatibilityError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaResponseError,
    TapoKasaSessionLostError,
    TapoKasaUnsupportedError,
)
from .http import TapoKasaHttpResponse, async_post, decode_json, encode_json
from .models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
    as_integer,
    as_object,
    as_text,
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
from .transport import (
    TapoKasaTransport,
    lockout_error,
    login_codes,
    login_result,
    register_transport,
    spake_offer,
)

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
# it has proved anything, each iteration costs time here, and no device was
# seen to ask for more than a few thousand.
_MAX_ITERATIONS: Final = 100_000

# Settings of the login a SMART device takes when its discover answer offers
# none, as it does while its third-party compatibility is on: plain HTTP on
# port 80, with the account password.
_SMART_OFFER: Final = {"tls": 0, "port": 80, "pake": [2]}

# Passcode kinds a device offers: the default passcode of a device in setup
# mode, which the client cannot log in with, and the account password.
_PAKE_DEFAULT: Final = 0
_PAKE_PASSWORD: Final = 2

# Transport security a device offers, by its tls value: plain HTTP, and
# HTTPS without a certificate check. Any other value asks for a certificate
# signed by the vendor, which the client does not check.
_TLS_MODES: Final = {0: False, 1: True}

# Number of the shadow form of the password of a SMART device that keeps the
# password unchanged.
_PLAIN_SHADOW: Final = 4

# Codes of a register the device turns down because it takes none of the
# cipher suites, or not the passcode type, the client offers.
_UNSUPPORTED_CODES: Final = frozenset({-2201, -2202})

# Codes of a register a camera refuses before any proof, reported as its
# third-party compatibility setting: missing parameters, by which cameras
# turn the older login down while that setting is not applied to them, and
# invalid arguments. A camera whose setting is off takes the register.
_TURNED_AWAY_CODES: Final = frozenset({CODE_MISSING_PARAMS, CODE_INVALID_ARGUMENTS})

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

# Codes of a frame the device refused for its session, which a new session
# clears: the general ones, the authentication tag the device could not
# verify, the expired token and the code of too many attempts, which only
# tells a suspension of the logins with the details that _suspends reads.
_SESSION_CODES: Final = RETRYABLE_CODES | {-40420, -40418, CODE_ATTEMPTS_EXCEEDED}

# Content types of the login requests and of the frames.
_JSON_TYPE: Final = "application/json"
_FRAME_TYPE: Final = "application/octet-stream"


def _login_result(reply: JsonObject) -> JsonObject:
    """Return the result of a login step, or raise what its refusal amounts to.

    A detail code takes precedence over the code at the top, which is the
    less specific of the two. A device that takes none of the settings the
    client offers raises TapoKasaUnsupportedError. A reply with neither a
    result nor a code raises TapoKasaResponseError.
    """
    if (result := login_result(reply)) is not None:
        return result
    codes = login_codes(reply)
    if _UNSUPPORTED_CODES.intersection(codes):
        raise TapoKasaUnsupportedError(scheme=TapoKasaEncryption.TPAP)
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
    if (iterations := as_integer(value, 1, _MAX_ITERATIONS)) is None:
        raise ValueError("Unusable number of iterations")
    return iterations


def _random(value: str) -> bytes:
    """Return the random number of a device from its base64 text.

    A text that is not base64, or that holds a number of another size than
    the one of the client, raises ValueError; anything else than a text
    raises TypeError.
    """
    if len(number := b64decode(value)) != _RANDOM_BYTES:
        raise ValueError("Random number of the wrong size")
    return number


def _offered(value: object, choice: object) -> bool:
    """Return whether a device that names a choice, alone or as a list, names one.

    A device that names nothing takes the choice of the client.
    """
    return value is None or value in (choice, [choice])


def _smart_credential(
    credentials: TapoKasaCredentials, extra_crypt: object
) -> str | None:
    """Return the credential a SMART device derived its verifiers from.

    Such a device starts from the password itself. One that asks for no
    extra derivation joins the account name and the password, and one of
    the shadow form that keeps the password unchanged, whose number it may
    write as text, takes the password. The other forms are the ones of the
    cameras, applied to the password.
    """
    if not extra_crypt:
        return f"{credentials.username}/{credentials.password}"
    match extra_crypt:
        case {"type": str(kind), "params": {"passwd_id": int() | str() as form}} if (
            kind.lower() == SHADOW_TYPE and str(form) == str(_PLAIN_SHADOW)
        ):
            return credentials.password
    return shadow_credential(credentials.password, extra_crypt)


def _prove(
    credential: Callable[[object], str | None],
    user_random: bytes,
    seed: bytes,
    register: JsonObject,
) -> TapoKasaSpake2pKeys | None:
    """Compute the client side of an exchange from the answer that registers it.

    The credential function turns the extra derivation the device names into
    the credential it keeps. None is returned when the device names a cipher
    suite, a channel cipher or a form of the credential the client does not
    know. An answer that lacks a value, or holds one that cannot be used,
    such as a random number of the wrong size, raises TapoKasaResponseError.
    The computation takes tens of milliseconds and is meant to run outside
    the event loop.
    """
    if not (
        _offered(register.get("cipher_suites"), _CIPHER_SUITES[0])
        and _offered(register.get("encryption"), _CHANNEL_CIPHERS[0])
    ):
        return None
    try:
        if (secret := credential(register.get("extra_crypt"))) is None:
            return None
        w0, w1 = derive_verifiers(
            secret,
            b64decode(register["dev_salt"]),
            _iterations(register.get("iterations")),
        )
        return spake2p_prove(
            w0=w0,
            w1=w1,
            scalar=scalar_from_seed(seed),
            verifier_share=b64decode(register["dev_share"]),
            context=login_context(user_random, _random(register["dev_random"])),
        )
    except (KeyError, TypeError, ValueError) as err:
        raise TapoKasaResponseError from err


def offered_channel(offer: object) -> tuple[bool, int] | None:
    """Return whether a SMART device offers the login over TLS, and on which port.

    The offer is the tpap object a device announces, in its answer to the
    discovery datagram or to the discover request. The settings it leaves
    out are the usual ones, which a device that offers nothing in particular
    takes. None is returned for an offer the client cannot take: a device in
    setup mode, one without the account password among its passcode kinds,
    one whose transport security asks for a certificate check the client
    cannot make and one without a usable port, which is a TCP port number
    from 1 to 65535.

    The dac and noc members only tell which certificates the device holds,
    which it presents to a client that asks for them: the client asks for
    none, so they take no part in the choice.
    """
    settings = _SMART_OFFER | as_object(offer)
    if (
        not isinstance(pake := settings.get("pake"), list)
        or _PAKE_PASSWORD not in pake
        or _PAKE_DEFAULT in pake
        or type(tls := settings.get("tls")) is not int
        or tls not in _TLS_MODES
        or (port := as_integer(settings.get("port"), 1, HIGHEST_PORT)) is None
    ):
        return None
    return _TLS_MODES[tls], port


def _check_offer(reply: JsonObject, connection: TapoKasaConnection) -> None:
    """Check the discover answer of a SMART device against the connection.

    A device that grants nothing does not offer the login, and one that
    offers it with another transport security than the connection, or on
    another port while the connection uses a usual one, changed its
    settings: both raise TapoKasaUnsupportedError naming the scheme, so that
    the device is identified again. An offer the client cannot take raises
    it as well.

    A connection on any other port reaches the device through a port the
    user chose, such as one forwarded to it. The device only knows and
    offers its own port, so the port is not compared.
    """
    if (
        login_result(reply) is None
        or (channel := offered_channel(spake_offer(reply))) is None
        or channel[0] is not connection.https
        or (connection.port in AUTOMATIC_PORTS and channel[1] != connection.port)
    ):
        raise TapoKasaUnsupportedError(scheme=TapoKasaEncryption.TPAP)


def _suspends(reply: JsonObject, code: int) -> bool:
    """Tell whether the refusal of a frame tells that the device suspended its logins.

    The code of a blocked device always tells it. The code of too many
    attempts only tells it when its details tell minutes left or no attempt
    left: without them it reports a session the device dropped.
    """
    info = as_object(reply.get("error_info"))
    return code == CODE_DEVICE_BLOCKED or (
        code == CODE_ATTEMPTS_EXCEEDED
        and (
            as_integer(info.get("lockedMinute"), 1) is not None
            or as_integer(info.get("remainAttempts"), 0, 0) is not None
        )
    )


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

        A refusal in clear text raises TapoKasaLockoutError when it tells
        that the device suspended its logins, TapoKasaSessionLostError when
        its code, or the HTTP status, tells that the device no longer knows
        the session, and TapoKasaDeviceError otherwise: the device opened
        nothing of the frame in any case. A server error without any code
        comes from a device too busy to serve the frame, which raises
        TapoKasaConnectionError. A frame that does not carry the sequence
        number of the request, that is the request itself, that fails its
        authentication or that does not hold a JSON object raises
        TapoKasaResponseError. An answer sealed under the key and the nonce
        of the request repeats its frame only when it repeats its plain text.
        """
        if (code := _refusal_code(response)) is not None and _suspends(
            reply := response.json(), code
        ):
            raise lockout_error(reply, code)
        if response.status == HTTPStatus.UNAUTHORIZED or code in _SESSION_CODES:
            raise TapoKasaSessionLostError(code=code or 0)
        if code is not None:
            raise TapoKasaDeviceError(code=code)
        if response.status >= HTTPStatus.INTERNAL_SERVER_ERROR:
            raise TapoKasaConnectionError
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
    bound to. Their user name takes no part in the login of a camera, and is
    the e-mail address of the account for a device of the SMART dialect.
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
        self._smart = connection.dialect is TapoKasaDialect.SMART
        # Credential functions of the passcode forms to try, in order.
        self._forms: tuple[Callable[[object], str | None], ...] = (
            (partial(_smart_credential, credentials),)
            if self._smart
            else tuple(
                partial(shadow_credential, form(credentials.password))
                for form in _PASSCODE_FORMS
            )
        )
        self._channel: _Channel | None = None
        # Account name in the hash form the device expects, once it is known.
        self._username: str | None = None
        # Index of the passcode form the device accepted, once one was.
        self._passcode_form: int | None = None

    @override
    async def async_send(self, request: JsonObject) -> JsonObject:
        """Send one request and return the decoded answer of the device.

        A camera request that is not a batch travels as a batch of one, and
        the answer returned is then the one the batch holds for it. A batch
        that comes back without it is returned whole when it carries an
        error code, so that the caller sees it. One that reports a success
        is replaced by the code of a method left unanswered: its own code
        would pass for the success of the method. A request to a device of
        the SMART dialect travels as it is, and so does its answer.

        A session is forgotten once an answer cannot be used, a refusal
        included. A frame whose exchange fails, runs out of time or is
        cancelled leaves it in place, under the next sequence number, and so
        does a server error of a device too busy to serve it.
        """
        payload = encode_json(
            {"method": METHOD_BATCH, "params": {"requests": [request]}}
            if (single := not self._smart and request.get("method") != METHOD_BATCH)
            else request
        )
        async with self._lock:
            if (channel := self._channel) is None or monotonic() >= channel.deadline:
                channel = self._channel = await self._async_logged_in(self._async_login)
            reply = await async_post(
                self._session,
                channel.url,
                data=(frame := channel.seal(payload)),
                headers=self._headers
                | {hdrs.CONTENT_TYPE: _FRAME_TYPE, hdrs.ACCEPT: _FRAME_TYPE},
                timeout=self._timeout,
                pooled=self._pooled,
            )
            try:
                answer = channel.open(reply, frame)
            except TapoKasaConnectionError:
                raise
            except TapoKasaError:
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

        The media service of the cameras takes that form whichever passcode
        form their login accepted. A device of the SMART dialect has no such
        service.
        """
        return (
            None
            if self._passcode_form is None or self._smart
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
        asks the device how it expects the account name, and a device of
        the SMART dialect has its answer checked, then tries the passcode
        forms in turn. A later one tries the form that worked before, twice
        at most and with a pause in between. The credentials are reported as
        refused once every attempt had its proof refused.
        """
        if not self._credentials.password:
            raise TapoKasaAuthError(method=METHOD_LOGIN)
        if self._username is None:
            reply = await self._async_ask("discover")
            if self._smart:
                _check_offer(reply, self._connection)
            # A device announces the hash type 1 when it expects the account
            # name as an upper-case SHA-256 digest, and nothing, or another
            # type, when it expects an MD5 digest.
            match reply:
                case {"result": {"tpap": {"user_hash_type": 1}}}:
                    self._username = sha256_hex(_USERNAME, upper=True)
                case _:
                    self._username = md5_hex(_USERNAME)
        for attempt, form in enumerate(
            range(len(self._forms))
            if (known := self._passcode_form) is None
            else (known, known)
        ):
            if attempt and known is not None:
                await asyncio.sleep(_RELOGIN_PAUSE)
            if not isinstance(
                outcome := await self._async_handshake(self._forms[form]),
                TapoKasaAuthError,
            ):
                self._passcode_form = form
                return outcome
            refusal = outcome
            _LOGGER.debug("Proof of passcode form %s refused by the device", form)
        raise refusal

    async def _async_handshake(
        self, credential: Callable[[object], str | None]
    ) -> _Channel | TapoKasaAuthError:
        """Run one exchange with a passcode form and return the channel it opens.

        A proof the device refuses is returned as the error it amounts to,
        since another passcode form may still be accepted. Every other
        failure is raised: nothing can be concluded from it about the
        passcode. A device that accepts the proof but fails its own
        confirmation does not hold the password either, which is reported as
        refused credentials. A register answer that names settings the
        client does not know ends the login before any proof. A camera that
        refuses the register itself as missing parameters, the code by which
        cameras turn the older login down while their third-party
        compatibility setting is not applied to them, or as invalid
        arguments, raises TapoKasaCompatibilityError, which points to that
        setting. A camera whose setting is off takes the register and
        refuses the proof, as it refuses a wrong password, so that refusal
        is returned like any other. The exchange is computed in a worker
        thread.
        """
        try:
            register = await self._async_step(
                "pake_register",
                username=self._username,
                user_random=b64encode(
                    user_random := token_bytes(_RANDOM_BYTES)
                ).decode(),
                cipher_suites=list(_CIPHER_SUITES),
                encryption=list(_CHANNEL_CIPHERS),
                passcode_type=_PASSCODE_TYPE,
            )
        except TapoKasaDeviceError as err:
            if self._smart or err.code not in _TURNED_AWAY_CODES:
                raise
            raise TapoKasaCompatibilityError from err
        if (
            keys := await asyncio.to_thread(
                _prove, credential, user_random, token_bytes(_SEED_BYTES), register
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
            (token := as_text(share.get("stok")))
            and type(start := share.get("start_seq")) is int
        ):
            raise TapoKasaResponseError
        if not bytes_eq(confirmation, keys.expected):
            raise TapoKasaAuthError(method=METHOD_LOGIN)
        lifetime = (
            as_integer(share.get("expired"), 1, _MAX_LIFETIME) or _DEFAULT_LIFETIME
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
