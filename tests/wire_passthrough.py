"""Device side of the camera HTTPS channel for the Tapo / Kasa tests.

PassthroughWire registers the two addresses of a camera on the HTTP mock: the
root, which answers the requests of a login, and the path of a session token,
which answers the requests of a session. It holds the account of the device
and the hash form in which the device keeps the password, checks the digest
of a login and the tag of every encrypted request from the bytes received,
and hands the decrypted request to a FakeDevice. The transport under test
runs unchanged against it.

The attributes describe the device and can be changed at any time:

- secure: firmware with the challenge and digest login when True, which
  refuses the MD5 form of the password as missing parameters, firmware that
  takes the MD5 form of the password and opens a clear session when False;
- nonce, start_seq, user_group: what the device puts in its login replies, the
  group being left out when None;
- blocked: seconds of suspended logins left, reported at the root of the reply
  or, when blocked_at_root is False, next to the attempt counters;
- spake_only: firmware that only accepts the SPAKE2+ login, which refuses
  every login request as missing parameters and offers the SPAKE2+ login in
  its answer to the discover request;
- turned_away: a device that refuses every login request as missing
  parameters, the registration of the SPAKE2+ login included, and offers
  nothing to the discover request, which the client reports as its
  third-party compatibility setting;
- mode: how the answer of an encrypted session travels, see WireMode.

The plain HTTP port of the host is closed, as on a camera. The discover
request is answered before anything else; a device that speaks
this login does not know it.

expire() makes the device forget the session, and displace() gives it other
keys, as a login from elsewhere does. fail() and fail_login() queue what the
next requests of a session, or of a login, are answered with instead of being
handled: a (status, body) pair, an exception raised in place of the exchange,
or None to handle the request normally. sealed() builds the reply that
carries any bytes encrypted with the keys of the session.

Everything received is kept for the assertions: logins holds the parameters
of the login requests and login_replies what they were answered, requests
holds the requests of the sessions and replies the bodies they were answered.
sessions holds every session the device granted, with its token and the
keys it derived, also once it forgot it, and granted counts them.

A write the FakeDevice relays to a child out of reach raises TimeoutError in
place of the answer, which the client reports as the time limit of the
exchange, as for a device that never answers. A request of a session that
carries a name the FakeDevice gates waits for its gate once its token and
its tag were checked and it was decrypted, before the device answers it.
"""

from base64 import b64decode, b64encode
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import partial
from json import dumps, loads
import re
from typing import Final, NamedTuple

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa.client.const import CAMERA_PORT
from custom_components.tapo_kasa.client.crypto import (
    aes_cbc_decrypt,
    aes_cbc_encrypt,
    md5_hex,
    sha256_hex,
)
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

# Synthetic address and account of the simulated camera.
HOST: Final = "192.0.2.10"
USERNAME: Final = "admin"
PASSWORD: Final = "Sample-Passw0rd!"

# Nonce the device puts in its challenges unless a test sets another one.
NONCE: Final = "FEDCBA9876543210"

# Members firmware adds to its login replies and no client uses.
_UNUSED: Final = {"key": "c3ludGhldGljLWtleQ==", "nonce": "SyntheticNonce01"}

# Answers to the discover request: the SPAKE2+ login a camera offers once it
# moved to it, and the refusal of one that does not know the request.
SPAKE_OFFER: Final = {
    "error_code": 0,
    "result": {"tpap": {"noc": 1, "pake": [2], "port": 443, "tls": 1}},
}
NO_DISCOVER: Final = {"error_code": -40210}

# Code of a login request the device takes as missing parameters.
CODE_MISSING_PARAMS: Final = -40211

# What a queued item answers a request with: a status and a body, an
# exception raised in place of the exchange, or None to handle the request.
type WireReply = tuple[int, JsonObject | bytes] | Exception | None


class WireMode(StrEnum):
    """How the device returns the answer of an encrypted session."""

    # Encrypted inside the envelope, the normal case.
    SEALED = "sealed"
    # Alone, without envelope nor encryption.
    CLEAR = "clear"
    # Inside the envelope, as JSON text that is not encrypted.
    INLINE = "inline"
    # Inside the envelope, encrypted with a key the client does not have.
    GARBLED = "garbled"


class WireRequest(NamedTuple):
    """One request received on the path of a session."""

    stok: str
    seq: str | None
    tag: str | None
    body: bytes
    headers: dict[str, str]


@dataclass(frozen=True, slots=True, kw_only=True)
class WireKeys:
    """Keys of an encrypted session, as the device derived them."""

    key: bytes
    vector: bytes
    tag_key: str


@dataclass(frozen=True, slots=True, kw_only=True)
class WireSession:
    """Session the device granted: its token, and its keys when it is encrypted."""

    stok: str
    keys: WireKeys | None


def _dump(value: JsonObject) -> bytes:
    """Return the compact JSON text of an object, as bytes."""
    return dumps(value, separators=(",", ":")).encode()


def _sealed(keys: WireKeys, data: bytes, *, key: bytes | None = None) -> JsonObject:
    """Return the reply that carries bytes encrypted with the keys of a session.

    Another key, when given, replaces that of the session.
    """
    return {
        "result": {
            "response": b64encode(
                aes_cbc_encrypt(key or keys.key, keys.vector, data)
            ).decode()
        },
        "error_code": 0,
    }


class PassthroughWire:
    """Camera that speaks the HTTPS channel on the HTTP mock."""

    def __init__(
        self,
        mock: AiohttpClientMocker,
        device: FakeDevice | None = None,
        *,
        host: str = HOST,
        port: int = CAMERA_PORT,
        username: str = USERNAME,
        password: str = PASSWORD,
        password_form: Callable[..., str] = sha256_hex,
        secure: bool = True,
    ) -> None:
        """Register a camera with its account and the hash form it stores."""
        self.device = device or FakeDevice()
        self.username = username
        self.hashed: str = password_form(password, upper=True)
        self.secure = secure
        self.nonce = NONCE
        self.start_seq = 100
        self.user_group: str | None = "root"
        self.blocked = 0
        self.blocked_at_root = True
        self.spake_only = False
        self.turned_away = False
        self.mode = WireMode.SEALED
        self.connection = TapoKasaConnection(
            host=host,
            port=port,
            encryption=TapoKasaEncryption.PASSTHROUGH,
            dialect=TapoKasaDialect.CAMERA,
            https=True,
        )
        self.credentials = TapoKasaCredentials(username=username, password=password)
        self.logins: list[JsonObject] = []
        self.login_headers: list[dict[str, str]] = []
        self.login_replies: list[JsonObject] = []
        self.requests: list[WireRequest] = []
        self.replies: list[bytes] = []
        self.sessions: list[WireSession] = []
        self._mock = mock
        self._md5 = md5_hex(password, upper=True)
        self._login_script = deque[WireReply]()
        self._script = deque[WireReply]()
        self._cnonce: str | None = None
        self._stok: str | None = None
        self._keys: WireKeys | None = None
        origin = f"https://{(authority := f'[{host}]' if ':' in host else host)}:{port}"
        mock.post(origin, side_effect=self._login)
        mock.post(
            re.compile(rf"^{re.escape(str(URL(f'{origin}/stok=')))}[^/]*/ds$"),
            side_effect=self._request,
        )
        # A camera listens on HTTPS only: the requests that identify a device
        # of the SMART dialect find its plain HTTP port closed.
        mock.post(
            re.compile(rf"^http://{re.escape(authority)}(?:[:/]|$)"),
            exc=ClientConnectionError(),
        )

    @property
    def granted(self) -> int:
        """Return the number of sessions the device granted."""
        return len(self.sessions)

    def fail(self, *replies: WireReply) -> None:
        """Queue what the next requests of a session are answered with."""
        self._script.extend(replies)

    def fail_login(self, *replies: WireReply) -> None:
        """Queue what the next requests of a login are answered with."""
        self._login_script.extend(replies)

    def expire(self) -> None:
        """Make the device forget the session it granted."""
        self._stok = None

    def displace(self) -> None:
        """Give the session other keys, as a login from elsewhere does."""
        assert self._keys is not None
        self._keys = replace(
            self._keys, key=self._keys.key[::-1], tag_key=self._keys.tag_key[::-1]
        )

    def sealed(self, data: bytes, *, key: bytes | None = None) -> JsonObject:
        """Return the reply that carries bytes encrypted with the session keys."""
        assert self._keys is not None
        return _sealed(self._keys, data, key=key)

    async def _respond(
        self, url: URL, reply: WireReply, handle: Callable[[], Awaitable[WireReply]]
    ) -> AiohttpClientMockResponse:
        """Return the HTTP answer of a queued reply, or of the device without one."""
        if isinstance(reply := await handle() if reply is None else reply, Exception):
            raise reply
        assert reply is not None
        return AiohttpClientMockResponse(
            "post",
            url,
            status=reply[0],
            response=reply[1] if isinstance(reply[1], bytes) else _dump(reply[1]),
        )

    async def _login(
        self, method: str, url: URL, data: bytes
    ) -> AiohttpClientMockResponse:
        """Answer one request of a login."""
        self.logins.append(params := loads(data)["params"])
        self.login_headers.append(dict(self._mock.mock_calls[-1][3]))

        async def handle() -> WireReply:
            """Let the device answer and keep its reply."""
            self.login_replies.append(reply := self._login_reply(params))
            return 200, reply

        return await self._respond(
            url,
            self._login_script.popleft() if self._login_script else None,
            handle,
        )

    def _refusal(self, detail: int, **members: object) -> JsonObject:
        """Return the reply of firmware that does not let a login go on."""
        return {
            "error_code": -40401,
            "result": {
                "data": {"code": detail, **members, "encrypt_type": ["1", "2"]}
                | _UNUSED
            },
        }

    def _login_reply(self, params: JsonObject) -> JsonObject:
        """Return what the device answers to one request of a login."""
        if params.get("sub_method") == "discover":
            return SPAKE_OFFER if self.spake_only else NO_DISCOVER
        if self.spake_only or self.turned_away:
            return {"error_code": CODE_MISSING_PARAMS}
        if self.blocked:
            return (
                {
                    "error_code": -40401,
                    "data": {"code": -40404, "sec_left": self.blocked},
                }
                if self.blocked_at_root
                else self._refusal(-40401, time=0, max_time=10, sec_left=self.blocked)
            )
        if params["username"] != self.username:
            return self._refusal(-60502 if self.secure else -40411)
        if not self.secure:
            return (
                self._grant()
                if params.get("password") == self._md5 and params.get("hashed") is True
                else self._refusal(-40401, time=9, max_time=10, sec_left=0)
            )
        if (digest := params.get("digest_passwd")) is None:
            # The first request of the secure login carries the nonce of the
            # client: the MD5 form of the password older firmware asks for
            # carries none, and lacks a parameter this firmware needs.
            if (cnonce := params.get("cnonce")) is None:
                return {"error_code": CODE_MISSING_PARAMS}
            self._cnonce = cnonce
            return {
                "error_code": -40413,
                "result": {
                    "data": {
                        "code": -40413,
                        "encrypt_type": ["3"],
                        "key": _UNUSED["key"],
                        "nonce": self.nonce,
                        "device_confirm": sha256_hex(
                            cnonce + self.hashed + self.nonce, upper=True
                        )
                        + self.nonce
                        + cnonce,
                    }
                },
            }
        cnonce, self._cnonce = params["cnonce"], None
        if (
            digest
            != sha256_hex(self.hashed + cnonce + self.nonce, upper=True)
            + cnonce
            + self.nonce
        ):
            return {
                "error_code": -40413,
                "result": {
                    "data": {
                        "code": -40401,
                        "encrypt_type": ["3"],
                        "device_confirm": "",
                    }
                    | _UNUSED
                },
            }
        proof = sha256_hex(cnonce + self.hashed + self.nonce, upper=True)
        key, vector = (
            bytes.fromhex(sha256_hex(label + cnonce + self.nonce + proof))[:16]
            for label in ("lsk", "ivb")
        )
        return self._grant(
            WireKeys(
                key=key,
                vector=vector,
                tag_key=sha256_hex(self.hashed + cnonce, upper=True),
            )
        )

    def _grant(self, keys: WireKeys | None = None) -> JsonObject:
        """Open a session, which replaces the one before, and return its reply."""
        self.sessions.append(
            session := WireSession(stok=f"{self.granted + 1:032x}", keys=keys)
        )
        self._stok, self._keys = session.stok, keys
        return {
            "error_code": 0,
            "result": {"stok": self._stok}
            | ({} if self.user_group is None else {"user_group": self.user_group})
            | ({} if keys is None else {"start_seq": self.start_seq}),
        }

    async def _request(
        self, method: str, url: URL, data: bytes
    ) -> AiohttpClientMockResponse:
        """Answer one request of a session."""
        headers = dict(self._mock.mock_calls[-1][3])
        self.requests.append(
            request := WireRequest(
                stok=url.path.removeprefix("/stok=").removesuffix("/ds"),
                seq=headers.get("Seq"),
                tag=headers.get("Tapo_tag"),
                body=data,
                headers=headers,
            )
        )
        response = await self._respond(
            url,
            self._script.popleft() if self._script else None,
            partial(self._reply, request),
        )
        self.replies.append(response.response)
        return response

    async def _reply(self, request: WireRequest) -> WireReply:
        """Return what the device answers to one request of a session.

        A token the device does not know is refused in clear. A tag that does
        not match the bytes received is refused with HTTP 500 and an answer
        encrypted with the keys the device holds. An answer is encrypted with
        the keys of the session the request came in, which a request held by
        a gate keeps even when another login replaces them meanwhile.
        """
        if self._stok is None or request.stok != self._stok:
            return 200, {"error_code": -40401}
        if (keys := self._keys) is None:
            return 200, await self.device.async_handle(loads(request.body))
        if request.tag != sha256_hex(
            keys.tag_key.encode() + request.body + (request.seq or "").encode(),
            upper=True,
        ):
            return 500, self.sealed(
                _dump({"error_code": -1, "msg": "Check tapo tag failed"})
            )
        answer = await self.device.async_handle(
            loads(
                aes_cbc_decrypt(
                    keys.key,
                    keys.vector,
                    b64decode(loads(request.body)["params"]["request"]),
                )
            )
        )
        if self.mode is WireMode.CLEAR:
            return 200, answer
        if self.mode is WireMode.INLINE:
            return 200, {"result": {"response": dumps(answer)}, "error_code": 0}
        return 200, _sealed(
            keys,
            _dump(answer),
            key=keys.key[::-1] if self.mode is WireMode.GARBLED else None,
        )
