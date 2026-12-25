"""KLAP transport of the Tapo / Kasa client, versions 1 and 2.

KLAP carries JSON requests over plain HTTP posts, or over HTTPS on the few
devices that announce it. A session is opened by two exchanges. In the first
one the client sends a random seed and the device answers with a seed of its
own, a proof that it knows the hash of the account it is bound to, and a
session cookie. In the second one the client proves that it knows the same
hash. The password itself never travels, and the device gives no other sign
of a wrong account than a proof the client cannot reproduce.

Both seeds and the hash then yield an AES-128 key, the prefix of the
initialisation vectors, the prefix of the signatures and a signed 32-bit
counter. Every request advances the counter by one, is encrypted with a vector
ending with the counter and travels behind a SHA-256 signature. The device
answers with the vector and the counter of the request it answers.

The two versions only differ by the digests behind the account hash and by
what the two proofs cover, and nothing on the wire tells them apart. Because
the device computes its proof from the hash it holds, the client checks any
number of accounts and both versions against a single answer, without further
traffic: the version announced for the device narrows the check, and an
unknown version is found that way. A handshake whose proof matches none of
them goes through the guard of every login: no other handshake is sent until
the credentials change.

The session is opened by the first request and replaced, never extended, when
its lifetime is over, when its counter is used up or when the device stops
recognising it. A request is never repeated here: a lost session is reported
as a failure worth another attempt, which opens a new one. A device that no
longer recognises the session turns the request down before it decrypts it,
and a session opened without any number left sends nothing, which both
failures tell, so that even a write can be sent again on a new session.

Two answers to the handshake tell something other than a wrong account. A
device whose third-party compatibility setting is off turns either exchange
down with the forbidden status: the credentials are not known to be wrong,
and the setting is what the user has to change. Firmware that replaced KLAP
by the SPAKE2+ login answers the first exchange with a web page instead of
a seed and a proof, which is reported as the scheme to use instead.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from hmac import compare_digest
from http import HTTPStatus
import logging
from secrets import token_bytes
from time import monotonic
from typing import Final, Self, override

from aiohttp import ClientSession

from .const import DEFAULT_TIMEOUT, FIRMWARE_SECRET
from .crypto import aes_cbc_decrypt, aes_cbc_encrypt, digest, md5_hex, sha256_digest
from .errors import (
    TapoKasaAuthError,
    TapoKasaCompatibilityError,
    TapoKasaConnectionError,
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
    TapoKasaEncryption,
)
from .transport import TapoKasaTransport, register_transport, session_renewal

_LOGGER = logging.getLogger(__name__)

# Headers of every exchange. The bodies are binary, the encrypted JSON
# included, and devices are only known to accept this content type.
_HEADERS: Final = {"Content-Type": "application/octet-stream"}

# Cookie that identifies the session. It is the only one a device tolerates
# in a request.
_SESSION_COOKIE: Final = "TP_SESSIONID"

# Size in bytes of the seed each side draws for a session.
_SEED_SIZE: Final = 16

# Size in bytes of a SHA-256 digest, which a proof and a signature are.
_DIGEST_SIZE: Final = 32

# Sizes in bytes of the parts kept from the digests a session is derived
# from: the AES-128 key, the prefix of the initialisation vectors, the counter
# that completes a vector and the prefix of the signatures.
_KEY_SIZE: Final = 16
_IV_PREFIX_SIZE: Final = 12
_COUNTER_SIZE: Final = 4
_SIGNING_PREFIX_SIZE: Final = 28

# First value the signed 32-bit counter of a session cannot take. Whether a
# device wraps around is unknown, so a session ends with its last value.
_SEQUENCE_END: Final = 2**31

# Login versions checked against the proof of a device that announces none,
# the one every current device family uses first.
_VERSIONS: Final = (2, 1)

# Digest algorithms of the account hash of each login version: the one applied
# to the user name and to the password, then the one applied to both digests
# joined.
_AUTH_DIGESTS: Final = {1: ("md5", "md5"), 2: ("sha1", "sha256")}

# Password of the setup account of Kasa devices, which their firmware also
# accepts with the e-mail address of the owner as the user name.
_SETUP_PASSWORD: Final = "kasaSetup"

# Accounts built into the firmware, in the order they are checked after the
# configured one. A device that was never bound to an account answers with
# the blank one, and a bound Kasa device answers at times with the first one
# instead of the account of its owner.
_BUILTIN_ACCOUNTS: Final = (
    ("kasa@tp-link.net", _SETUP_PASSWORD),
    ("admin", md5_hex("admin")),
    ("test@tp-link.net", "test"),
    ("admin", "admin"),
    ("admin", FIRMWARE_SECRET),
    ("", ""),
)


def _auth_hash(version: int, username: str, password: str) -> bytes:
    """Return the hash a device of a login version holds for an account.

    Both texts are hashed as they are, since the device received the hash of
    the exact e-mail address and password of the account.
    """
    inner, outer = _AUTH_DIGESTS[version]
    return digest(
        outer, digest(inner, username.encode()), digest(inner, password.encode())
    )


def _proof(version: int, first: bytes, second: bytes, auth: bytes) -> bytes:
    """Return the proof that one side of a handshake knows an account hash.

    The device proves it with the client seed first and the client with the
    device seed first. Version 1 leaves the second seed out of the proof.
    """
    return sha256_digest(first, second if version > 1 else b"", auth)


def _accounts(credentials: TapoKasaCredentials) -> tuple[tuple[str, str], ...]:
    """Return the accounts a device may be bound to, in the order to check them.

    The configured account comes first, as typed and then with its user name
    trimmed and in lower case, because the device holds the e-mail address
    exactly as the account was created. The setup password follows with both
    forms of a user name that is not empty, then the built-in accounts.
    Duplicates are dropped.
    """
    names = credentials.username, credentials.username.strip().lower()
    return tuple(
        dict.fromkeys(
            (
                *((name, credentials.password) for name in names),
                *((name, _SETUP_PASSWORD) for name in names if credentials.username),
                *_BUILTIN_ACCOUNTS,
            )
        )
    )


def _handshake_failure(status: int) -> TapoKasaError:
    """Return the failure a handshake exchange answered with an error status tells.

    The forbidden status is how a device whose third-party compatibility is
    off turns a handshake down, and a server error how a device too busy to
    open a session does, a failure of the connection as for any other
    request. Any other status is an unexpected answer.
    """
    if status == HTTPStatus.FORBIDDEN:
        return TapoKasaCompatibilityError()
    if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return TapoKasaConnectionError()
    return TapoKasaResponseError()


def _counter(sequence: int) -> bytes:
    """Return a sequence number as the signed big-endian counter of a message."""
    return sequence.to_bytes(_COUNTER_SIZE, "big", signed=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class _KlapSession:
    """Secrets and state of one session with a device.

    None of the secrets shows in the representation of the session.
    """

    # Cookies sent with every request of the session: the session cookie, or
    # nothing for a device that handed none.
    cookies: Mapping[str, str] = field(repr=False)
    key: bytes = field(repr=False)
    iv_prefix: bytes = field(repr=False)
    signing_prefix: bytes = field(repr=False)
    # Sequence numbers left for the requests of the session, each used once.
    sequence: Iterator[int] = field(repr=False)
    # Reading of the monotonic clock from which the session is not used.
    expiry: float

    @classmethod
    def derive(
        cls,
        client_seed: bytes,
        device_seed: bytes,
        auth: bytes,
        cookies: Mapping[str, str],
    ) -> Self:
        """Build the session both seeds and the account hash stand for.

        The counter starts at the integer held by the last bytes of the
        digest that also gives the vector prefix, and the first request uses
        the value after it. The lifetime runs from now and comes from the
        cookies of the answer that carried the device seed.
        """
        material = client_seed + device_seed + auth
        vector = sha256_digest(b"iv", material)
        return cls(
            cookies={_SESSION_COOKIE: value}
            if (value := cookies.get(_SESSION_COOKIE))
            else {},
            key=sha256_digest(b"lsk", material)[:_KEY_SIZE],
            iv_prefix=vector[:_IV_PREFIX_SIZE],
            signing_prefix=sha256_digest(b"ldk", material)[:_SIGNING_PREFIX_SIZE],
            sequence=iter(
                range(
                    int.from_bytes(vector[-_COUNTER_SIZE:], "big", signed=True) + 1,
                    _SEQUENCE_END,
                )
            ),
            expiry=monotonic() + session_renewal(cookies),
        )

    def _signature(self, counter: bytes, ciphertext: bytes) -> bytes:
        """Return the signature of an encrypted message of the session."""
        return sha256_digest(self.signing_prefix, counter, ciphertext)

    def seal(self, sequence: int, request: JsonObject) -> bytes:
        """Return a request encrypted and signed under a sequence number."""
        ciphertext = aes_cbc_encrypt(
            self.key,
            self.iv_prefix + (counter := _counter(sequence)),
            encode_json(request),
        )
        return self._signature(counter, ciphertext) + ciphertext

    def open(self, sequence: int, answer: TapoKasaHttpResponse) -> JsonObject:
        """Return the object a device answered to the request of a sequence number.

        A device that no longer recognises the session answers with the
        forbidden status, before it runs anything, which raises
        TapoKasaSessionLostError, and a device
        too busy to serve the request with a server error, which raises
        TapoKasaConnectionError. Any other status than a success, a
        signature that does not match, a body that cannot be decrypted and a
        text that is not a JSON object raise TapoKasaResponseError. The
        signature check also refuses the short HTML page some firmware
        answers instead of a message.
        """
        if answer.status == HTTPStatus.FORBIDDEN:
            raise TapoKasaSessionLostError
        if answer.status >= HTTPStatus.INTERNAL_SERVER_ERROR:
            raise TapoKasaConnectionError
        if answer.status != HTTPStatus.OK or not compare_digest(
            self._signature(
                counter := _counter(sequence),
                ciphertext := answer.body[_DIGEST_SIZE:],
            ),
            answer.body[:_DIGEST_SIZE],
        ):
            raise TapoKasaResponseError
        try:
            return decode_json(
                aes_cbc_decrypt(self.key, self.iv_prefix + counter, ciphertext)
            )
        except ValueError as err:
            raise TapoKasaResponseError from err


@register_transport(TapoKasaEncryption.KLAP)
class TapoKasaKlapTransport(TapoKasaTransport):
    """Session with a device that speaks KLAP, of either login version."""

    def __init__(
        self,
        session: ClientSession,
        connection: TapoKasaConnection,
        credentials: TapoKasaCredentials,
        *,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Prepare the accounts and the login versions to check, without traffic.

        A device announcing login version 2 or above speaks version 2, one
        announcing a lower version speaks version 1, and both are checked for
        a device that announces none.
        """
        super().__init__(session, connection, credentials, timeout=timeout)
        self._accounts = _accounts(credentials)
        self._versions = (
            _VERSIONS
            if connection.login_version is None
            else (min(max(connection.login_version, 1), 2),)
        )
        self._klap: _KlapSession | None = None

    @override
    async def async_send(self, request: JsonObject) -> JsonObject:
        """Send one request under the session, opening one when needed.

        Exchanges never overlap: a message can only be checked and decrypted
        with the counter of its request, and the counter must reach the
        device in order. A session that is missing, past its lifetime or out
        of sequence numbers is replaced first. One the device no longer
        recognises, and one whose answer cannot be used, is forgotten before
        the failure is raised, whereas a failure of the connection leaves it
        in place, a server error of a device too busy to serve the request
        included: the device identifies it by its cookie, not by the
        connection.
        """
        async with self._lock:
            if (
                (session := self._klap) is None
                or monotonic() >= session.expiry
                or (sequence := next(session.sequence, None)) is None
            ):
                session = await self._async_logged_in(self._async_handshake)
                # A counter drawn at its last value leaves no number for a
                # request: only another handshake gives a usable session, and
                # the request was not sent.
                if (sequence := next(session.sequence, None)) is None:
                    raise TapoKasaSessionLostError
            answer = await self._async_post(
                f"request?seq={sequence}",
                session.seal(sequence, request),
                session.cookies,
            )
            try:
                return session.open(sequence, answer)
            except TapoKasaConnectionError:
                raise
            except TapoKasaError:
                self.reset()
                raise

    @override
    def reset(self) -> None:
        """Forget the session, so that the next request opens a new one."""
        self._klap = None

    async def _async_post(
        self, path: str, body: bytes, cookies: Mapping[str, str] | None = None
    ) -> TapoKasaHttpResponse:
        """Post a binary body to one of the three exchanges of the device."""
        return await async_post(
            self._session,
            f"{self._origin}/app/{path}",
            data=body,
            headers=_HEADERS,
            cookies=cookies,
            timeout=self._timeout,
        )

    async def _async_handshake(self) -> _KlapSession:
        """Open a session with the device and return it.

        The previous session is forgotten first, so that a handshake failing
        half-way leaves nothing usable. The proof of the device is compared
        with the one every account gives under every version to check, and
        the first match decides both for the session. No match raises
        TapoKasaAuthError without a second exchange. The forbidden status on
        either exchange raises TapoKasaCompatibilityError, a server error
        TapoKasaConnectionError and any other error status
        TapoKasaResponseError, as none tells anything about the account. A
        first answer of the wrong size with a success status is the web page
        of firmware that moved to the SPAKE2+ login, which raises
        TapoKasaUnsupportedError naming that scheme.
        """
        self.reset()
        first = await self._async_post(
            "handshake1", client_seed := token_bytes(_SEED_SIZE)
        )
        if first.status != HTTPStatus.OK:
            raise _handshake_failure(first.status)
        if len(first.body) != _SEED_SIZE + _DIGEST_SIZE:
            raise TapoKasaUnsupportedError(scheme=TapoKasaEncryption.TPAP)
        device_seed, proof = first.body[:_SEED_SIZE], first.body[_SEED_SIZE:]
        if (
            match := next(
                (
                    (version, auth)
                    for version in self._versions
                    for auth in (
                        _auth_hash(version, *account) for account in self._accounts
                    )
                    if compare_digest(
                        _proof(version, client_seed, device_seed, auth), proof
                    )
                ),
                None,
            )
        ) is None:
            raise TapoKasaAuthError
        version, auth = match
        # The lifetime runs from the answer that carried the device seed, so
        # the session is derived before the second exchange.
        session = _KlapSession.derive(client_seed, device_seed, auth, first.cookies)
        if (
            status := (
                await self._async_post(
                    "handshake2",
                    _proof(version, device_seed, client_seed, auth),
                    session.cookies,
                )
            ).status
        ) != HTTPStatus.OK:
            raise _handshake_failure(status)
        _LOGGER.debug(
            "KLAP session opened with %s under login version %s",
            self._connection.host,
            version,
        )
        self._klap = session
        return session
