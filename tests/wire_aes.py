"""Device side of the AES transport for the tests of the Tapo / Kasa client.

AesWire answers on the HTTP mock like a SMART device of the older firmware:
a single address takes the handshake, the login and the requests of a
session. The handshake reads the RSA key of the client, draws an AES key and
its vector, encrypts both under that key and opens a session named by a
cookie. The login checks the digests of the account, and grants a token that
every later request names. The requests are decrypted, handed to a
FakeDevice, and their answers encrypted back. The transport under test runs
unchanged against it.

The cipher and the key exchange are written here with the cryptography
package alone, apart from the helpers of the client, so that a mistake in
one of them cannot hide in the other.

The attributes describe the device and apply from the next exchange on:

- credentials and login_version: the account the device is bound to and the
  login version it speaks, the first one taking the password in clear;
- timeout: the lifetime it announces, None for none, and timeout_cookie:
  whether it announces it as a cookie of its own rather than as a member of
  the header that sets the session cookie;
- session_cookie: the name of the session cookie;
- material: the 32 bytes of the key and the vector, random when None;
- clear: whether it answers inside the envelope in clear JSON text;
- spake_only: firmware that moved to the SPAKE2+ login and turns every
  handshake down with the code of unknown credentials.

The root of the device answers the discover request of the SPAKE2+ login:
with the code of unknown credentials, or, on firmware that moved to that
login, with a result telling that the device does not expect it. The first
exchange of a KLAP handshake finds no such address.

A device that refuses a login keeps the session but answers any further
login on it with the code of a lost session, as a real one requires a new
handshake. expire() makes the device forget every session. fail() queues
what the next exchanges of a kind are answered with instead of being
handled: a status, raw bytes, an exception raised in place of the answer, a
JSON object answered as it is, or AesSealed, a plain text the device
encrypts under the session as an answer.

A write the FakeDevice relays to a child out of reach raises TimeoutError in
place of an answer, which the HTTP layer of the client reports as the time
limit of the exchange, as for a device that never answers. A request of a
logged-in session that carries a name the FakeDevice gates waits for its
gate once it was decrypted, before the device answers it.

exchanges logs every exchange with what the client sent, its inner request
once decrypted, and the answer, and sessions every session the device
opened, with its cookie, its cipher and its token, also once it forgot it.
"""

from base64 import b64decode, b64encode
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
import hashlib
from http import HTTPStatus
from json import dumps, loads
import re
from secrets import token_bytes, token_hex
from typing import Any, Final, NamedTuple

from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
)
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from .fake_device import FakeDevice

# Address and account of the simulated device.
HOST: Final = "192.0.2.30"
USERNAME: Final = "user@example.com"
PASSWORD: Final = "Sample-Passw0rd!"

# Kinds of exchange, as names for fail(): the handshake, the login and the
# requests of a logged-in session.
HANDSHAKE: Final = "handshake"
LOGIN: Final = "login"
REQUEST: Final = "request"

# Codes the device answers: a session it does not know, credentials it
# refuses, credentials it does not know, a request it cannot read and a key
# it cannot use.
CODE_SESSION: Final = 9999
CODE_LOGIN: Final = -1501
CODE_UNKNOWN: Final = 1003
CODE_BAD_REQUEST: Final = -1003
CODE_BAD_KEY: Final = -1010

# Size in bits and public exponent of the only RSA key the device takes.
KEY_BITS: Final = 1024
KEY_EXPONENT: Final = 65537


class AesSealed(NamedTuple):
    """Scripted answer: a plain text the device encrypts under the session."""

    plaintext: bytes


# What happens to one exchange instead of its normal handling: a status with
# an empty body, raw bytes with a success status, an exception, a JSON
# object answered as it is, a plain text to encrypt, or a callable that
# returns one of those when the exchange arrives.
type AesFault = (
    int | bytes | BaseException | JsonObject | AesSealed | Callable[[], "AesFault"]
)


class AesExchange(NamedTuple):
    """One exchange the device received, with its answer.

    The inner request is the decrypted request an envelope carried, None
    for the handshake and for an envelope that could not be read. The answer
    is the body sent back, empty when an exception replaced it.
    """

    kind: str
    url: URL
    headers: dict[str, str]
    cookie: str | None
    body: Any
    inner: JsonObject | None
    status: int
    answer: bytes


@dataclass(slots=True)
class _Session:
    """Session the device opened: its cookie, cipher, token and login state."""

    cookie: str
    key: bytes
    vector: bytes
    token: str | None = None
    # Whether a login failed on the session, which then takes no other one.
    spoiled: bool = False


def _encrypt(key: bytes, vector: bytes, data: bytes) -> bytes:
    """Encrypt data with AES-128-CBC under PKCS#7 padding."""
    padder = PKCS7(128).padder()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(vector)).encryptor()
    return (
        encryptor.update(padder.update(data) + padder.finalize()) + encryptor.finalize()
    )


def _decrypt(key: bytes, vector: bytes, data: bytes) -> bytes:
    """Decrypt AES-128-CBC data and remove its PKCS#7 padding."""
    unpadder = PKCS7(128).unpadder()
    decryptor = Cipher(algorithms.AES(key), modes.CBC(vector)).decryptor()
    return (
        unpadder.update(decryptor.update(data) + decryptor.finalize())
        + unpadder.finalize()
    )


def _dump(value: JsonObject) -> bytes:
    """Return the compact JSON text of an object, as bytes."""
    return dumps(value, separators=(",", ":")).encode()


def _sealed(session: _Session, plaintext: bytes) -> JsonObject:
    """Return the envelope that carries a plain text encrypted for a session."""
    return {
        "error_code": 0,
        "result": {
            "response": b64encode(
                _encrypt(session.key, session.vector, plaintext)
            ).decode()
        },
    }


def login_params(credentials: TapoKasaCredentials, version: int) -> JsonObject:
    """Return the login parameters a device of a login version expects."""
    digest = hashlib.sha1(
        credentials.username.encode(), usedforsecurity=False
    ).hexdigest()
    password = (
        hashlib.sha1(credentials.password.encode(), usedforsecurity=False).hexdigest()
        if version >= 2
        else credentials.password
    )
    return {
        "username": b64encode(digest.encode()).decode(),
        "password2" if version >= 2 else "password": b64encode(
            password.encode()
        ).decode(),
    }


class AesWire:
    """Device that speaks the AES passthrough on the HTTP mock, before a FakeDevice."""

    def __init__(
        self,
        aioclient_mock: AiohttpClientMocker,
        device: FakeDevice | None = None,
        credentials: TapoKasaCredentials | None = None,
        *,
        host: str = HOST,
        port: int = 80,
        login_version: int | None = 2,
    ) -> None:
        """Register the device on the HTTP mock, bound to an account."""
        self.device = device or FakeDevice(TapoKasaDialect.SMART)
        self.host = host
        self.port = port
        self.credentials = credentials or TapoKasaCredentials(
            username=USERNAME, password=PASSWORD
        )
        self.login_version = login_version
        self.timeout: str | None = "86400"
        self.timeout_cookie = False
        self.session_cookie = "TP_SESSIONID"
        self.material: bytes | None = None
        self.clear = False
        self.spake_only = False
        self.exchanges: list[AesExchange] = []
        self.sessions: list[_Session] = []
        self.handshakes = 0
        self.logins = 0
        self._mock = aioclient_mock
        self._sessions: dict[str, _Session] = {}
        self._faults: defaultdict[str, deque[AesFault]] = defaultdict(deque)
        aioclient_mock.post(
            re.compile(rf"^{re.escape(str(URL(f'http://{host}:{port}/app')))}(?:\?|$)"),
            side_effect=self._handle,
        )
        aioclient_mock.post(f"http://{host}:{port}/", side_effect=self._discover)
        aioclient_mock.post(
            f"http://{host}:{port}/app/handshake1", status=HTTPStatus.NOT_FOUND
        )

    @property
    def connection(self) -> TapoKasaConnection:
        """Return the connection parameters of the device."""
        return TapoKasaConnection(
            host=self.host,
            port=self.port,
            encryption=TapoKasaEncryption.AES,
            dialect=TapoKasaDialect.SMART,
            https=False,
            login_version=self.login_version,
        )

    def fail(self, kind: str, *faults: AesFault) -> None:
        """Queue what the next exchanges of a kind are answered with."""
        self._faults[kind].extend(faults)

    def expire(self) -> None:
        """Forget every session, as the device does when it restarts."""
        self._sessions.clear()

    def kinds(self) -> list[str]:
        """Return the kinds of the exchanges received, in order."""
        return [exchange.kind for exchange in self.exchanges]

    def sealed(self, cookie: str, plaintext: bytes) -> JsonObject:
        """Return the envelope that carries a plain text encrypted for a session."""
        return _sealed(self._sessions[cookie], plaintext)

    def _cookie(self, headers: dict[str, str]) -> str | None:
        """Return the value of the session cookie a request carries, None without."""
        return next(
            (
                value
                for part in headers.get("Cookie", "").split(";")
                if (pair := part.strip().partition("="))[0] == self.session_cookie
                and (value := pair[2])
            ),
            None,
        )

    async def _handle(
        self, method: str, url: URL, data: Any
    ) -> AiohttpClientMockResponse:
        """Answer one exchange, as faults queued or as the device would."""
        headers = dict(self._mock.mock_calls[-1][3] or {})
        cookie = self._cookie(headers)
        kind, inner = self._classify(url, data, cookie)
        fault = self._faults[kind].popleft() if self._faults[kind] else None
        while callable(fault):
            fault = fault()
        log = partial(AesExchange, kind, url, headers, cookie, data, inner)
        if isinstance(fault, BaseException):
            self.exchanges.append(log(0, b""))
            raise fault
        set_cookies: list[str] = []
        status = 200
        if isinstance(fault, int):
            status, answer = fault, b""
        elif isinstance(fault, bytes):
            answer = fault
        elif isinstance(fault, AesSealed):
            assert cookie is not None
            answer = _dump(self.sealed(cookie, fault.plaintext))
        elif isinstance(fault, dict):
            answer = _dump(fault)
        elif kind == HANDSHAKE:
            status, answer, set_cookies = self._handshake(data)
        elif kind == LOGIN:
            answer = _dump(self._login(cookie, inner))
        else:
            try:
                answer = _dump(await self._request(url, cookie, inner))
            except TimeoutError:
                self.exchanges.append(log(0, b""))
                raise
        self.exchanges.append(log(status, answer))
        return AiohttpClientMockResponse(
            method,
            url,
            status=status,
            response=answer,
            headers=[("Set-Cookie", value) for value in set_cookies] or None,
        )

    async def _discover(
        self, method: str, url: URL, data: Any
    ) -> AiohttpClientMockResponse:
        """Answer the discover request of the SPAKE2+ login.

        Firmware without that login does not know the request. Firmware that
        moved to it while its third-party compatibility setting keeps the
        older scheme tells that it does not expect it.
        """
        return AiohttpClientMockResponse(
            method,
            url,
            response=_dump(
                {
                    "error_code": 0,
                    "result": {"sub_method": "discover", "tpap_preferred": False},
                }
                if self.spake_only
                else {"error_code": CODE_UNKNOWN}
            ),
        )

    def _classify(
        self, url: URL, data: Any, cookie: str | None
    ) -> tuple[str, JsonObject | None]:
        """Return the kind of an exchange and the inner request it carries."""
        if "token" in url.query:
            return REQUEST, self._inner(data, cookie)
        try:
            outer = loads(data)
        except TypeError, ValueError:
            return HANDSHAKE, None
        if outer.get("method") == "handshake":
            return HANDSHAKE, None
        return LOGIN, self._inner(data, cookie)

    def _inner(self, data: Any, cookie: str | None) -> JsonObject | None:
        """Return the request an envelope carries, None when it cannot be read."""
        if (session := self._sessions.get(cookie or "")) is None:
            return None
        try:
            envelope = loads(data)
            assert envelope["method"] == "securePassthrough"
            request: JsonObject = loads(
                _decrypt(
                    session.key,
                    session.vector,
                    b64decode(envelope["params"]["request"], validate=True),
                )
            )
        except AssertionError, KeyError, TypeError, ValueError:
            return None
        return request

    def _handshake(self, data: Any) -> tuple[int, bytes, list[str]]:
        """Open a session for the key of the client and hand out its cipher.

        A body that is not bytes travels without a length the device can
        read, which it answers with a server error.
        """
        if not isinstance(data, bytes):
            return 500, b"", []
        if self.spake_only:
            return 200, _dump({"error_code": CODE_UNKNOWN}), []
        try:
            key = load_pem_public_key(loads(data)["params"]["key"].encode())
        except KeyError, TypeError, ValueError:
            return 200, _dump({"error_code": CODE_BAD_KEY}), []
        if (
            not isinstance(key, RSAPublicKey)
            or key.key_size != KEY_BITS
            or key.public_numbers().e != KEY_EXPONENT
        ):
            return 200, _dump({"error_code": CODE_BAD_KEY}), []
        material = self.material or token_bytes(32)
        session = _Session(
            cookie=token_hex(16).upper(), key=material[:16], vector=material[16:]
        )
        self._sessions[session.cookie] = session
        self.sessions.append(session)
        self.handshakes += 1
        lifetime = [] if self.timeout is None else [f"TIMEOUT={self.timeout}"]
        session_cookie = f"{self.session_cookie}={session.cookie}"
        return (
            200,
            _dump(
                {
                    "error_code": 0,
                    "result": {
                        "key": b64encode(key.encrypt(material, PKCS1v15())).decode()
                    },
                }
            ),
            [session_cookie, *lifetime]
            if self.timeout_cookie
            else [";".join([session_cookie, *lifetime])],
        )

    def _login(self, cookie: str | None, inner: JsonObject | None) -> JsonObject:
        """Check the account of a login and grant a token when it matches."""
        if (session := self._sessions.get(cookie or "")) is None or session.spoiled:
            return {"error_code": CODE_SESSION}
        if inner is None:
            return {"error_code": CODE_BAD_REQUEST}
        assert cookie is not None
        if inner.get("method") != "login_device" or inner.get("params") != login_params(
            self.credentials, self.login_version or 1
        ):
            session.spoiled = True
            return self.sealed(cookie, _dump({"error_code": CODE_LOGIN}))
        self.logins += 1
        session.token = f"token{self.logins:04d}"
        return self.sealed(
            cookie, _dump({"error_code": 0, "result": {"token": session.token}})
        )

    async def _request(
        self, url: URL, cookie: str | None, inner: JsonObject | None
    ) -> JsonObject:
        """Let the device answer a request of a logged-in session.

        The answer is sealed with the keys of the session the request came
        in, which a request held by a gate keeps even when the device forgets
        its sessions meanwhile.
        """
        if (
            (session := self._sessions.get(cookie or "")) is None
            or session.token is None
            or url.query.get("token") != session.token
        ):
            return {"error_code": CODE_SESSION}
        if inner is None:
            return {"error_code": CODE_BAD_REQUEST}
        answer = await self.device.async_handle(inner)
        if self.clear:
            return {"error_code": 0, "result": {"response": dumps(answer)}}
        return _sealed(session, _dump(answer))
