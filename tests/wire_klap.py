"""Device side of the KLAP transport for the tests of the Tapo / Kasa client.

KlapWire registers the three exchanges of a KLAP device on the HTTP mock:
handshake1, handshake2 and request. It keeps the sessions it opened, checks
what the client sends the way a device depends on it, removes the cipher and
hands the inner request to FakeDevice.handle, then encrypts and signs the
answer. The formulas are written here a second time, apart from the client,
so that a mistake in one of them cannot hide in the other.

The device is bound to the account and speaks the login version given at
creation. Both can be changed at any time through the credentials and version
attributes, and apply from the next handshake on.

What the fake refuses: a first exchange that carries a cookie or anything
else than a seed (400), a second exchange or a request under a cookie it does
not know (403), a client proof or a signature that does not match, and a
sequence number that is not above the last one of the session (400).

fail() queues faults for the next calls of one exchange, one per call:

- an integer is answered as the HTTP status, with an empty body;
- bytes are answered as the body, with a success status;
- an exception is raised in place of the answer;
- KlapForged, for a request only, replaces the answer of the device by a
  plaintext, or by a ciphertext, that is then signed like a real one;
- a callable, for a request only, receives the genuine answer body and
  returns the one to send.

The first three leave the exchange unprocessed: the device never saw it.
expire() makes the device forget every session, as after a restart.

refusal makes every first exchange answer alike until it is set back to
None: an integer as the HTTP status, such as the forbidden one of a device
whose third-party compatibility is off, or bytes with a success status, such
as the web page of firmware that moved to the SPAKE2+ login.

A write the FakeDevice relays to a child out of reach raises TimeoutError in
place of the answer, which the client reports as the time limit of the
exchange, as for a device that never answers. A request that carries a name
the FakeDevice gates waits for its gate once its signature and its sequence
number were checked and it was decrypted, before the device answers it.

The root of the device answers the short page of an address it does not
route, which is how a KLAP device answers the discover request of the
SPAKE2+ login.

exchanges logs every call, faulty ones included, with what the client sent
and what it received; names() reads the order of the exchanges from it.
sessions holds every session the device opened, also once it forgot it.
"""

import asyncio
from collections import defaultdict, deque
from collections.abc import Callable
from functools import partial
import hashlib
from json import dumps, loads
from secrets import token_bytes, token_hex
from typing import Final, NamedTuple

from custom_components.tapo_kasa.client.crypto import aes_cbc_decrypt, aes_cbc_encrypt
from custom_components.tapo_kasa.client.models import TapoKasaCredentials
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from .fake_device import FakeDevice

# Names of the three exchanges, which are also the last segment of their path.
HANDSHAKE1: Final = "handshake1"
HANDSHAKE2: Final = "handshake2"
REQUEST: Final = "request"

# Page some firmware answers instead of a message it cannot build.
HTML_PAGE: Final = b"<html><body><center>200 OK</center></body></html>"


class KlapForged(NamedTuple):
    """Answer of a request forged in place of the one of the device.

    The data is a plaintext, encrypted and signed like an answer, unless
    encrypted is set: it is then a ciphertext, signed as it is.
    """

    data: bytes
    encrypted: bool = False


# What happens to one call of an exchange instead of its normal handling.
type KlapFault = int | bytes | Exception | KlapForged | Callable[[bytes], bytes]


class KlapExchange(NamedTuple):
    """One call the device received, with its answer.

    The sequence number is the one of the query string, the cookie the whole
    Cookie header and the content type the header of that name, each None
    when the request has none. The status is 0 when an exception replaced
    the answer.
    """

    name: str
    url: URL
    sequence: int | None
    cookie: str | None
    content_type: str | None
    body: bytes
    status: int
    answer: bytes


class KlapDeviceSession:
    """Session the device opened: both seeds, the account hash and the state.

    The session id is the one its cookie names, None for a session opened
    without a cookie.
    """

    def __init__(
        self,
        client_seed: bytes,
        device_seed: bytes,
        auth: bytes,
        *,
        session_id: str | None = None,
    ) -> None:
        """Derive the key, the vector prefix, the counter and the signing prefix."""
        self.session_id = session_id
        self.client_seed = client_seed
        self.device_seed = device_seed
        self.auth = auth
        self.established = False
        material = client_seed + device_seed + auth
        self.key = hashlib.sha256(b"lsk" + material).digest()[:16]
        self.iv_prefix = (vector := hashlib.sha256(b"iv" + material).digest())[:12]
        self.last = int.from_bytes(vector[28:], "big", signed=True)
        self.signing_prefix = hashlib.sha256(b"ldk" + material).digest()[:28]

    def proof(self, version: int, *, client: bool) -> bytes:
        """Return the proof of the device, or the one expected from the client."""
        seeds = (
            (self.device_seed, self.client_seed)
            if client
            else (self.client_seed, self.device_seed)
        )
        return hashlib.sha256(
            b"".join(seeds[: 2 if version > 1 else 1]) + self.auth
        ).digest()

    def sign(self, counter: bytes, ciphertext: bytes) -> bytes:
        """Return the signature of a ciphertext under a counter."""
        return hashlib.sha256(self.signing_prefix + counter + ciphertext).digest()


def auth_hash(version: int, credentials: TapoKasaCredentials) -> bytes:
    """Return the hash a device of a login version holds for an account."""
    username, password = credentials.username.encode(), credentials.password.encode()
    if version == 1:
        return hashlib.md5(
            hashlib.md5(username, usedforsecurity=False).digest()
            + hashlib.md5(password, usedforsecurity=False).digest(),
            usedforsecurity=False,
        ).digest()
    return hashlib.sha256(
        hashlib.sha1(username, usedforsecurity=False).digest()
        + hashlib.sha1(password, usedforsecurity=False).digest()
    ).digest()


class KlapWire:
    """KLAP endpoints of one device, registered on the HTTP mock.

    seed fixes the device seed of every handshake instead of a random one,
    cookie tells whether the device hands a session cookie, and timeout is
    the text of the lifetime it announces, None to announce nothing.
    """

    def __init__(
        self,
        aioclient_mock: AiohttpClientMocker,
        device: FakeDevice,
        credentials: TapoKasaCredentials,
        *,
        version: int = 2,
        base: str = "http://192.0.2.20",
        seed: bytes | None = None,
        cookie: bool = True,
        timeout: str | None = "86400",
    ) -> None:
        """Register the exchanges of a device bound to an account."""
        self.device = device
        self.credentials = credentials
        self.version = version
        self.seed = seed
        self.cookie = cookie
        self.timeout = timeout
        self.refusal: int | bytes | None = None
        self.exchanges: list[KlapExchange] = []
        self.sessions: list[KlapDeviceSession] = []
        self._mock = aioclient_mock
        # Sessions by the Cookie header that names them, None for the one
        # opened without a cookie.
        self._sessions: dict[str | None, KlapDeviceSession] = {}
        self._faults: defaultdict[str, deque[KlapFault]] = defaultdict(deque)
        for name in (HANDSHAKE1, HANDSHAKE2, REQUEST):
            aioclient_mock.post(
                f"{base}/app/{name}", side_effect=partial(self._exchange, name)
            )
        # Like many servers, a KLAP device answers a request it does not route,
        # such as the discover request of the SPAKE2+ login, with a short page.
        aioclient_mock.post(f"{base}/", content=HTML_PAGE)

    def fail(self, name: str, *faults: KlapFault) -> None:
        """Queue faults for the next calls of an exchange, one per call."""
        self._faults[name].extend(faults)

    def expire(self) -> None:
        """Forget every session, so that the next request is refused."""
        self._sessions.clear()

    def names(self) -> list[str]:
        """Return the names of the exchanges received, in order."""
        return [exchange.name for exchange in self.exchanges]

    async def _exchange(
        self, name: str, method: str, url: URL, data: bytes | None
    ) -> AiohttpClientMockResponse:
        """Answer one call of an exchange and log it.

        The control is given back to the event loop first, like a real
        exchange does, so that exchanges which are not serialised by their
        sender show up interleaved in the log. The headers of the call are
        read before it yields: the last call the HTTP mock recorded may
        belong to another request afterwards.
        """
        headers = self._mock.mock_calls[-1][3] or {}
        await asyncio.sleep(0)
        body = data or b""
        fault = self._faults[name].popleft() if self._faults[name] else None
        log = partial(
            KlapExchange,
            name,
            url,
            int(url.query["seq"]) if "seq" in url.query else None,
            cookie := headers.get("Cookie"),
            headers.get("Content-Type"),
            body,
        )
        if isinstance(fault, Exception):
            self.exchanges.append(log(0, b""))
            raise fault
        set_cookie: str | None = None
        if isinstance(fault, int):
            status, answer = fault, b""
        elif isinstance(fault, bytes):
            status, answer = 200, fault
        elif name == HANDSHAKE1:
            status, answer, set_cookie = self._handshake1(body, cookie)
        elif name == HANDSHAKE2:
            status, answer = self._handshake2(body, cookie), b""
        else:
            try:
                status, answer = await self._request(url, body, cookie, fault)
            except TimeoutError:
                self.exchanges.append(log(0, b""))
                raise
        self.exchanges.append(log(status, answer))
        return AiohttpClientMockResponse(
            method,
            url,
            status=status,
            response=answer,
            headers={"Set-Cookie": set_cookie} if set_cookie else None,
        )

    def _handshake1(
        self, body: bytes, cookie: str | None
    ) -> tuple[int, bytes, str | None]:
        """Open a session for a client seed and answer the seed and the proof."""
        if isinstance(self.refusal, int):
            return self.refusal, b"", None
        if self.refusal is not None:
            return 200, self.refusal, None
        if cookie is not None or len(body) != 16:
            return 400, b"", None
        session_id = token_hex(16).upper() if self.cookie else None
        session = KlapDeviceSession(
            body,
            self.seed or token_bytes(16),
            auth_hash(self.version, self.credentials),
            session_id=session_id,
        )
        self._sessions[session_id and f"TP_SESSIONID={session_id}"] = session
        self.sessions.append(session)
        return (
            200,
            session.device_seed + session.proof(self.version, client=False),
            ";".join(
                f"{key}={value}"
                for key, value in (
                    ("TP_SESSIONID", session_id),
                    ("TIMEOUT", self.timeout),
                )
                if value is not None
            ),
        )

    def _handshake2(self, body: bytes, cookie: str | None) -> int:
        """Establish the session of a cookie when the client proof matches."""
        if (session := self._sessions.get(cookie)) is None:
            return 403
        if body != session.proof(self.version, client=True):
            return 400
        session.established = True
        return 200

    async def _request(
        self, url: URL, body: bytes, cookie: str | None, fault: KlapFault | None
    ) -> tuple[int, bytes]:
        """Check and decrypt a request, let the device answer and seal the answer."""
        if (session := self._sessions.get(cookie)) is None or not session.established:
            return 403, b""
        counter = (sequence := int(url.query["seq"])).to_bytes(4, "big", signed=True)
        if (
            session.sign(counter, ciphertext := body[32:]) != body[:32]
            or sequence <= session.last
        ):
            return 400, b""
        session.last = sequence
        cipher = session.key, session.iv_prefix + counter
        answer = await self.device.async_handle(
            loads(aes_cbc_decrypt(*cipher, ciphertext))
        )
        if isinstance(fault, KlapForged) and fault.encrypted:
            ciphertext = fault.data
        else:
            ciphertext = aes_cbc_encrypt(
                *cipher,
                fault.data
                if isinstance(fault, KlapForged)
                # Sorted keys put the error code first, like a device does.
                else dumps(answer, separators=(",", ":"), sort_keys=True).encode(),
            )
        sealed = session.sign(counter, ciphertext) + ciphertext
        return 200, fault(sealed) if callable(fault) else sealed
