"""Device side of the TPAP transport for the Tapo / Kasa tests.

TpapWire answers on the HTTP mock like a device that logs in with SPAKE2+ and
encrypts its channel with AES-128-CCM. It plays the verifier of the exchange,
keeps the session a login opens, decrypts the frames it receives, hands the
request they carry to a FakeDevice and encrypts the answer. The transport
under test runs unchanged against it.

The device speaks the camera dialect by default: HTTPS on port 443, a
passcode derived from the password, batches only on the channel. In the
SMART dialect it is reached over plain HTTP on port 80, derives its
credential from the password itself, or from the account name and the
password when it names no shadow form, takes any request on the channel and
answers the codes of that dialect: -2203 to a proof it refuses and -2402 to
a frame of a session it does not know.

The key schedule is written here with the standard library alone, so that it
does not share a mistake with the client. The point arithmetic and the
shadow forms of the cameras are the ones of the client, which have
known-answer tests of their own; the forms only SMART devices use are
written here a second time.

Everything the device draws at random on a real login is an attribute with a
fixed default, which makes a login reproducible down to the last byte once
the random numbers of the client are fixed as well.

A test changes what the device does in three ways. Attributes describe the
device: the passcode it holds, the shadow form it keeps, what it answers to
discovery, the numbers of the session it grants. script() queues answers
served in place of the next answers of one step, for anything a device may
say that the model does not produce by itself. refuse counts correct proofs
the device turns down anyway, and expire() ends the session behind the back
of the client.

Every request is logged: exchanges holds the login steps with their
parameters and answers, bodies the raw bodies of the login requests, frames
the raw frames, replies the raw answers to the frames, proofs whether each
proof received was the right one, and sessions every session granted, with
its key, also once it ended.

A write the FakeDevice relays to a child out of reach raises TimeoutError in
place of the answer, which the client reports as the time limit of the
exchange, as for a device that never answers. A frame whose request carries
a name the FakeDevice gates waits for its gate once it was decrypted, before
the device answers it, and its answer is sealed under the session that
received it.
"""

from base64 import b64decode, b64encode
from collections import defaultdict, deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
import hashlib
import hmac
from http import HTTPStatus
from itertools import count
from json import dumps, loads
import re
from typing import Any, Final, NamedTuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
)
from custom_components.tapo_kasa.client.spake2p import (
    GENERATOR,
    ORDER,
    POINT_M,
    POINT_N,
    decode_point,
    encode_point,
    point_add,
    point_multiply,
    point_negate,
    shadow_credential,
)
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from .fake_device import BAD_REQUEST, BATCH, FakeDevice

# Address and account password of the simulated device.
HOST: Final = "192.0.2.1"
PASSWORD: Final = "synthetic-password"

# Steps of a session, as names for script(): the three login requests by
# their sub-method, and the encrypted exchange.
DISCOVER: Final = "discover"
REGISTER: Final = "pake_register"
SHARE: Final = "pake_share"
FRAME: Final = "ds"

# Account name of a SMART device, the e-mail address of the account.
SMART_USERNAME: Final = "user@example.com"

# What a device that offers this login answers to discovery: a camera, and a
# device of the SMART dialect whose third-party compatibility is off, which
# holds an attestation certificate the client never asks for.
DISCOVERY: Final = {
    "error_code": 0,
    "result": {"tpap": {"noc": 1, "pake": [2], "port": 443, "tls": 1}},
}
SMART_DISCOVERY: Final = {
    "error_code": 0,
    "result": {
        "mac": "02-00-00-00-00-30",
        "sub_method": "discover",
        "tpap": {"dac": 1, "noc": 1, "pake": [2], "port": 80, "tls": 0},
    },
}

# Codes a device answers in clear text: to a proof it refuses and to a frame
# of a session it does not know, to a frame whose tag it cannot verify, and
# to a login request it cannot use. A SMART device refuses a proof and a
# frame of an unknown session with codes of its own.
CODE_REFUSED: Final = -40401
CODE_BAD_TAG: Final = -40420
CODE_BAD_LOGIN: Final = -40210
CODE_SMART_REFUSED: Final = -2203
CODE_SMART_SESSION: Final = -2402

# Bytes of the sequence number that starts a frame.
SEQUENCE_BYTES: Final = 4

# Path of the encrypted exchange, which holds the session token.
_FRAME_PATH: Final = re.compile(r"/stok=([^/]*)/ds")


def md5_passcode(password: str) -> str:
    """Return the first form of a password a device may hold."""
    return hashlib.md5(password.encode(), usedforsecurity=False).hexdigest()


def sha256_passcode(password: str) -> str:
    """Return the second form of a password a device may hold."""
    return hashlib.sha256(password.encode()).hexdigest().upper()


def _hkdf(key: bytes, info: bytes, length: int, salt: bytes = bytes(32)) -> bytes:
    """Derive key material with HKDF-SHA-256 as RFC 5869 defines it."""
    pseudo_random = hmac.digest(salt, key, "sha256")
    block = output = b""
    for number in count(1):
        if len(output) >= length:
            break
        block = hmac.digest(pseudo_random, block + info + bytes([number]), "sha256")
        output += block
    return output[:length]


@dataclass(frozen=True, slots=True)
class Sealed:
    """Scripted answer to a frame: a plain text the device encrypts as it is."""

    plaintext: bytes


class Status(NamedTuple):
    """Scripted answer made of an HTTP status and a raw body."""

    status: int
    body: bytes = b""


# Scripted answer of one step: a JSON object or a raw body sent with the
# status 200, a status with its body, a plain text to encrypt, an exception
# raised in place of the answer, or a callable that returns one of those when
# the request arrives.
type Scripted = (
    JsonObject | bytes | Status | Sealed | BaseException | Callable[[], Scripted]
)


class Exchange(NamedTuple):
    """One login step: its sub-method, its parameters and the answer given."""

    step: str
    params: JsonObject
    answer: Any


@dataclass(frozen=True, slots=True, kw_only=True)
class _Pending:
    """Exchange a device registered and whose proof it waits for."""

    w0: int
    w1: int
    scalar: int
    share: bytes
    context: bytes


@dataclass(slots=True, kw_only=True)
class _Session:
    """Session a device granted: token, key, cipher and the number it expects."""

    token: str
    key: bytes
    cipher: AESCCM
    nonce_prefix: bytes
    sequence: int


class TpapWire:
    """Device that speaks TPAP on the HTTP mock, in front of a FakeDevice."""

    def __init__(
        self,
        aioclient_mock: AiohttpClientMocker,
        device: FakeDevice | None = None,
        *,
        host: str = HOST,
        password: str = PASSWORD,
        passcode: Callable[[str], str] = sha256_passcode,
        extra_crypt: JsonObject | None = None,
        dialect: TapoKasaDialect = TapoKasaDialect.CAMERA,
        username: str = SMART_USERNAME,
    ) -> None:
        """Register the device on the HTTP mock, for both URL schemes.

        The passcode form only applies to a camera, and the account name to
        a device of the SMART dialect.
        """
        self.device = device or FakeDevice(dialect)
        self.host = host
        self.password = password
        self.passcode = passcode(password)
        self.extra_crypt = extra_crypt
        self.dialect = dialect
        self.username = username
        smart = dialect is TapoKasaDialect.SMART
        self.discovery: JsonObject = SMART_DISCOVERY if smart else DISCOVERY
        # What a real device draws at random for each login.
        self.salt = bytes(range(16))
        self.device_random = bytes(range(0x40, 0x60))
        self.seed = bytes(range(0x80, 0xA0))
        self.tokens: Iterator[str] = (f"stok{number:04d}" for number in count(1))
        # Numbers of the exchange and of the session it grants.
        self.iterations = 5000
        self.start_seq = 7
        self.lifetime: int | None = 3600
        # Whether the share is sent in compressed form.
        self.compressed = False
        # Members merged into the result of a step; None removes a member.
        self.register_extra: JsonObject = {}
        self.share_extra: JsonObject = {}
        # Misbehaviour: correct proofs still to refuse, the code of a refusal
        # and a confirmation that does not match the exchange.
        self.refuse = 0
        self.refusal_code = CODE_SMART_REFUSED if smart else CODE_REFUSED
        self.session_code = CODE_SMART_SESSION if smart else CODE_REFUSED
        self.forge_confirmation = False
        # Logs.
        self.exchanges: list[Exchange] = []
        self.bodies: list[bytes] = []
        self.frames: list[bytes] = []
        self.replies: list[bytes] = []
        self.urls: list[URL] = []
        self.proofs: list[bool] = []
        self.sessions: list[_Session] = []
        self.logins = 0
        self._scripts: defaultdict[str, deque[Scripted]] = defaultdict(deque)
        self._pending: _Pending | None = None
        self._session: _Session | None = None
        aioclient_mock.post(
            re.compile(rf"^https?://{re.escape(host)}(?:[:/]|$)"),
            side_effect=self._handle,
        )

    @property
    def connection(self) -> TapoKasaConnection:
        """Return the connection parameters of the device."""
        smart = self.dialect is TapoKasaDialect.SMART
        return TapoKasaConnection(
            host=self.host,
            port=80 if smart else 443,
            encryption=TapoKasaEncryption.TPAP,
            dialect=self.dialect,
            https=not smart,
            login_version=2 if smart else None,
        )

    @property
    def credentials(self) -> TapoKasaCredentials:
        """Return the credentials of the account the device is bound to."""
        return TapoKasaCredentials(
            username=self.username
            if self.dialect is TapoKasaDialect.SMART
            else "admin",
            password=self.password,
        )

    def credential(self) -> str:
        """Return the credential the verifiers of the device derive from.

        A camera starts from the passcode form it holds, a SMART device from
        the password itself, or from the account name and the password when
        it names no shadow form.
        """
        if self.dialect is TapoKasaDialect.CAMERA:
            return shadow_credential(self.passcode, self.extra_crypt) or ""
        match self.extra_crypt:
            case None:
                return f"{self.username}/{self.password}"
            case {"params": {"passwd_id": 4 | "4"}}:
                return self.password
            case {"params": {"passwd_id": 2 | "2"}}:
                return hashlib.sha1(
                    self.password.encode(), usedforsecurity=False
                ).hexdigest()
        return shadow_credential(self.password, self.extra_crypt) or ""

    @property
    def refusals(self) -> int:
        """Return the number of proofs the device refused."""
        return len(self.proofs) - self.logins

    @property
    def token(self) -> str | None:
        """Return the token of the session in progress, None without one."""
        return None if self._session is None else self._session.token

    def steps(self, step: str | None = None) -> list[Exchange]:
        """Return the login steps received, all of them or those of one kind."""
        return [
            exchange for exchange in self.exchanges if step in (None, exchange.step)
        ]

    def script(self, step: str, *answers: Scripted) -> None:
        """Queue answers served in place of the next answers of a step."""
        self._scripts[step].extend(answers)

    def expire(self) -> None:
        """End the session in progress, as a device does when its lifetime is over."""
        self._session = None

    async def _handle(
        self, method: str, url: URL, data: bytes
    ) -> AiohttpClientMockResponse:
        """Answer one HTTP request: a login step or a frame."""
        self.urls.append(url)
        if (match := _FRAME_PATH.fullmatch(url.path)) is not None:
            self.frames.append(data)
            step, answer = FRAME, await self._frame(match[1], data)
        elif url.path == "/":
            self.bodies.append(data)
            step = (params := loads(data)["params"])["sub_method"]
            answer = self._login(step, params)
        else:
            return AiohttpClientMockResponse(method, url, status=HTTPStatus.NOT_FOUND)
        if self._scripts[step]:
            answer = self._scripts[step].popleft()
        while callable(answer):
            answer = answer()
        if step != FRAME:
            self.exchanges.append(Exchange(step, params, answer))
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, Sealed):
            answer = self._seal(data[:SEQUENCE_BYTES], answer.plaintext)
        if isinstance(answer, Status):
            return AiohttpClientMockResponse(
                method, url, status=answer.status, response=answer.body
            )
        if not isinstance(answer, bytes):
            answer = dumps(answer, separators=(",", ":")).encode()
        if step == FRAME:
            self.replies.append(answer)
        return AiohttpClientMockResponse(method, url, response=answer)

    def _login(self, step: str, params: JsonObject) -> JsonObject:
        """Answer one login request."""
        match step:
            case "discover":
                return self.discovery
            case "pake_register":
                return self._register(params)
            case "pake_share" if self._pending is not None:
                return self._share(params, self._pending)
        return {"error_code": CODE_BAD_LOGIN}

    def _register(self, params: JsonObject) -> JsonObject:
        """Register an exchange and answer with the share of the device."""
        material = hashlib.pbkdf2_hmac(
            "sha256",
            self.credential().encode(),
            self.salt,
            self.iterations,
            80,
        )
        w0, w1 = (
            int.from_bytes(half) % ORDER for half in (material[:40], material[40:])
        )
        scalar = int.from_bytes(self.seed) % (ORDER - 1) + 1
        point = point_add(
            point_multiply(scalar, GENERATOR), point_multiply(w0, POINT_N)
        )
        self._pending = _Pending(
            w0=w0,
            w1=w1,
            scalar=scalar,
            share=(share := encode_point(point)),
            context=hashlib.sha256(
                b"PAKE V1" + b64decode(params["user_random"]) + self.device_random
            ).digest(),
        )
        return {
            "error_code": 0,
            "result": self._merged(
                {
                    "dev_salt": b64encode(self.salt).decode(),
                    "dev_share": b64encode(
                        bytes([2 + (share[-1] & 1)]) + share[1:33]
                        if self.compressed
                        else share
                    ).decode(),
                    "dev_random": b64encode(self.device_random).decode(),
                    "iterations": self.iterations,
                    "cipher_suites": 1,
                    "encryption": "aes_128_ccm",
                    "extra_crypt": self.extra_crypt,
                },
                self.register_extra,
            ),
        }

    def _share(self, params: JsonObject, pending: _Pending) -> JsonObject:
        """Check the proof of the client and grant a session when it holds.

        A granted session replaces the previous one, and an exchange is
        registered for a single proof.
        """
        self._pending = None
        point = decode_point(share := b64decode(params["user_share"]))
        base = point_add(point, point_negate(point_multiply(pending.w0, POINT_M)))
        main_key = hashlib.sha256(
            b"".join(
                len(element).to_bytes(8, "little") + element
                for element in (
                    pending.context,
                    b"",
                    b"",
                    encode_point(POINT_M),
                    encode_point(POINT_N),
                    encode_point(point),
                    pending.share,
                    encode_point(point_multiply(pending.scalar, base)),
                    encode_point(
                        point_multiply(pending.scalar * pending.w1, GENERATOR)
                    ),
                    pending.w0.to_bytes(32),
                )
            )
        ).digest()
        confirmation_keys = _hkdf(main_key, b"ConfirmationKeys", 64)
        self.proofs.append(
            proved := hmac.compare_digest(
                b64decode(params["user_confirm"]),
                hmac.digest(confirmation_keys[:32], pending.share, "sha256"),
            )
        )
        if not proved or self.refuse:
            self.refuse = max(self.refuse - proved, 0)
            return {"error_code": self.refusal_code}
        self.logins += 1
        shared_key = _hkdf(main_key, b"SharedKey", 32)
        key = _hkdf(
            shared_key, b"tp-kdf-info-aes128-key", 16, b"tp-kdf-salt-aes128-key"
        )
        self._session = _Session(
            token=next(self.tokens),
            key=key,
            cipher=AESCCM(key, tag_length=16),
            nonce_prefix=_hkdf(
                shared_key, b"tp-kdf-info-aes128-iv", 12, b"tp-kdf-salt-aes128-iv"
            )[:8],
            sequence=self.start_seq,
        )
        self.sessions.append(self._session)
        return {
            "error_code": 0,
            "result": self._merged(
                {
                    "dev_confirm": b64encode(
                        bytes(32)
                        if self.forge_confirmation
                        else hmac.digest(confirmation_keys[32:], share, "sha256")
                    ).decode(),
                    "stok": self._session.token,
                    "start_seq": self.start_seq,
                    "expired": self.lifetime,
                },
                self.share_extra,
            ),
        }

    @staticmethod
    def _merged(result: JsonObject, extra: JsonObject) -> JsonObject:
        """Return a result with extra members merged in and None members removed."""
        return {
            key: value for key, value in (result | extra).items() if value is not None
        }

    def _refused(self, code: int) -> JsonObject:
        """End the session and return the refusal of a frame in clear text."""
        self._session = None
        return {"error_code": code}

    async def _frame(self, token: str, frame: bytes) -> JsonObject | bytes:
        """Answer one frame: decrypt it, let the device answer, encrypt the answer.

        A frame of another session, or out of sequence, is refused in clear
        text like a frame whose tag does not verify, and the refusal ends the
        session. Only batches are accepted on the channel of a camera.
        """
        if (
            (session := self._session) is None
            or token != session.token
            or int.from_bytes(number := frame[:SEQUENCE_BYTES]) != session.sequence
        ):
            return self._refused(self.session_code)
        try:
            request = loads(
                session.cipher.decrypt(
                    session.nonce_prefix + number, frame[SEQUENCE_BYTES:], None
                )
            )
        except InvalidTag:
            return self._refused(CODE_BAD_TAG)
        session.sequence = (session.sequence + 1) % 2 ** (8 * SEQUENCE_BYTES)
        return self._seal(
            number,
            dumps(
                await self.device.async_handle(request)
                if request.get("method") == BATCH
                or self.dialect is TapoKasaDialect.SMART
                else {"error_code": BAD_REQUEST[self.device.dialect]},
                separators=(",", ":"),
            ).encode(),
            session,
        )

    def _seal(
        self, number: bytes, plaintext: bytes, session: _Session | None = None
    ) -> bytes:
        """Return the frame of an answer, under the sequence number of its request.

        The answer is sealed under the session given, or else under the one in
        progress, which a device must then have.
        """
        assert (session := session or self._session) is not None
        return number + session.cipher.encrypt(
            session.nonce_prefix + number, plaintext, None
        )
