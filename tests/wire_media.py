"""Device side of the media service for the tests of the Tapo / Kasa client.

MediaWire plays the media port of a camera. Used as an async context manager, it
replaces asyncio.open_connection with an in-memory pair of streams whose far
end it serves; serve() serves real loopback sockets instead, with the same
device. Each connection answers the digest login, derives the key of the
payloads, reads the multipart parts the client sends and records them, and
answers each JSON request by running the script registered for its method.
The formulas are written here a second time, apart from the client, so that
a mistake in one of them cannot hide in the other.

A script receives the connection and the request and yields what the device
does, in order: bytes are written as they are, a float is a pause in
seconds and None closes the connection. MediaConnection builds the parts a
script sends: the response that opens a stream, parts of that stream
encrypted with the key of the connection, and the notification that ends it.
The scripts in place answer as a camera does: a snapshot or a thumbnail is
one image, a recording a few transport stream parts, the live preview
streams until the client leaves, and the speaker accepts and listens.

Everything the device received is kept per connection: the heads of the
login, the request line, every part with its arrival time.

device_clock answers the read of the device clock on the control channel,
by which recordings that may still be written are told apart: it follows
the time of the test, frozen or not, ahead of it or behind by a shift.
"""

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine, Iterable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import hashlib
from json import dumps, loads
import re
import time
from typing import Any, Final, Protocol, Self, override
from unittest.mock import patch

from custom_components.tapo_kasa.client.crypto import aes_cbc_encrypt
from custom_components.tapo_kasa.client.models import JsonObject

# Address of the simulated device and the password of its TP-Link account.
HOST: Final = "192.0.2.40"
PASSWORD: Final = "synthetic cloud password"

# Device id of a child of a simulated hub.
CHILD_ID: Final = "0200000000000000000000000000000000C0FFEE"

# Values of the digest challenge and of the key exchange.
REALM: Final = "TP-LINK IP-Camera"
NONCE: Final = "a1b2c3d4e5f60718a1b2c3d4e5f60718"
OPAQUE: Final = "64943214654649846565646421"
KEY_NONCE: Final = "c0ffee00c0ffee00c0ffee00c0ffee00"

# Boundaries of the parts of the client and of the device.
CLIENT_BOUNDARY: Final = b"----client-stream-boundary--"
DEVICE_BOUNDARY: Final = b"--device-stream-boundary--"

# Image and transport stream payloads the default scripts send.
JPEG: Final = b"\xff\xd8\xff\xe0synthetic jpeg\xff\xd9"
TS_PAYLOADS: Final = tuple(bytes([0x47, index]) + bytes(186) for index in range(5))

# Answer of the device to an unauthenticated request, before its body.
_CHALLENGE_HEAD: Final = "HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: {}\r\n\r\n"

# Body some firmware appends to its challenge without announcing it.
GLUED_BODY: Final = b"HTTP ERROR 401"

# Account a key exchange names for media keyed with the secret the firmware
# shares, and that secret, which stands for the hashed password in the key.
NO_ACCOUNT: Final = "none"
SHARED_SECRET: Final = "TPL075526460603"

# Pairs of an Authorization header.
_PAIR: Final = re.compile(r'([\w-]+)=(?:"([^"]*)"|([^\s,"]*))')

# What a script does: write bytes, pause for a float of seconds or until an
# event is set, or close.
type MediaAction = bytes | float | asyncio.Event | None


class _Sink(Protocol):
    """Writing end of the device on a connection."""

    def write(self, data: bytes) -> None:
        """Send bytes to the client."""

    def is_closing(self) -> bool:
        """Tell whether the connection is closed."""

    def close(self) -> None:
        """Close the connection."""


@dataclass(frozen=True, slots=True, kw_only=True)
class MediaPart:
    """Part the device received: header fields by lower-case name and body."""

    headers: dict[str, str]
    body: bytes
    time: float

    @property
    def kind(self) -> str | None:
        """Return the content type of the part."""
        return self.headers.get("content-type")

    @property
    def message(self) -> JsonObject:
        """Return the JSON body of the part."""
        message: JsonObject = loads(self.body)
        return message


def _fields(block: bytes) -> dict[str, str]:
    """Return the header fields of a head by lower-case name."""
    return {
        name.strip().lower(): value.strip()
        for name, _, value in (
            line.partition(":") for line in block.decode().split("\r\n") if ":" in line
        )
    }


def _md5(text: str) -> str:
    """Return the lower-case MD5 of a text."""
    return hashlib.md5(text.encode()).hexdigest()


def device_clock(shift: float = 0.0) -> Callable[[object], JsonObject]:
    """Return the answer of a device clock that runs ahead of the test by a shift.

    A negative shift puts the device clock behind. The answer is computed
    at each read, so that the offset of the device clock is the shift alone.
    """
    return lambda _params: {
        "system": {"clock_status": {"seconds_from_1970": int(time.time() + shift)}}
    }


def hashed(password: str, form: str) -> str:
    """Return the upper-case hexadecimal hash of a password in a form."""
    return hashlib.new(form, password.encode()).hexdigest().upper()


@dataclass(kw_only=True)
class MediaConnection:
    """One connection served by the device, with what it received.

    The form is the password form the login accepted, None until then.
    """

    wire: MediaWire
    lines: list[str] = field(default_factory=list)
    heads: list[dict[str, str]] = field(default_factory=list)
    parts: list[MediaPart] = field(default_factory=list)
    form: str | None = None
    sessions: int = 0
    closed: bool = False

    @property
    def requests(self) -> list[JsonObject]:
        """Return the JSON requests received, in order."""
        return [part.message for part in self.parts if part.kind == "application/json"]

    @property
    def speaker(self) -> list[MediaPart]:
        """Return the speaker parts received, in order."""
        return [part for part in self.parts if part.kind == "audio/mp2t"]

    @property
    def acks(self) -> list[MediaPart]:
        """Return the acknowledgements received, in order."""
        return [part for part in self.parts if "x-data-received" in part.headers]

    def key(self) -> tuple[bytes, bytes]:
        """Return the key and the vector of the payloads of the connection.

        The key of media announced without an account comes from the secret
        the firmware shares instead of the password.
        """
        assert self.form is not None
        secret = (
            SHARED_SECRET
            if self.wire.key_user == NO_ACCOUNT
            else hashed(self.wire.password, self.form)
        )
        return (
            hashlib.md5(f"{self.wire.key_nonce}:{secret}".encode()).digest(),
            hashlib.md5(
                f"{self.wire.key_user}:{self.wire.key_nonce}".encode()
            ).digest(),
        )

    def part(
        self,
        body: bytes,
        *,
        kind: str = "video/mp2t",
        session: str | None = None,
        sequence: int | None = None,
        encrypt: bool = True,
    ) -> bytes:
        """Return a part of the device, encrypted with the key unless asked not.

        The part belongs to the last stream opened unless a session is given;
        an empty session leaves the part without any.
        """
        if encrypt:
            body = aes_cbc_encrypt(*self.key(), body)
        stream = str(self.sessions) if session is None else session
        headers = {
            "Content-Type": kind,
            "Content-Length": len(body),
            "X-If-Encrypt": int(encrypt),
            **({"X-Session-Id": stream} if stream else {}),
            **({} if sequence is None else {"X-Data-Sequence": sequence}),
        }
        return (
            self.wire.boundary
            + b"\r\n"
            + "".join(
                f"{name}: {value}\r\n" for name, value in headers.items()
            ).encode()
            + b"\r\n"
            + body
            + b"\r\n"
        )

    def message(
        self, message: JsonObject, *, session: str | None = None, encrypt: bool = False
    ) -> bytes:
        """Return a JSON part, in clear unless asked otherwise."""
        return self.part(
            dumps(message).encode(),
            kind="application/json",
            session=session,
            encrypt=encrypt,
        )

    def response(self, request: JsonObject, *, code: int = 0) -> bytes:
        """Return the response to a request: a new stream, or a refusal."""
        if code:
            return self.message(
                {
                    "type": "response",
                    "seq": request["seq"],
                    "params": {"error_code": code},
                }
            )
        self.sessions += 1
        return self.message(
            {
                "type": "response",
                "seq": request["seq"],
                "params": {"error_code": 0, "session_id": str(self.sessions)},
            }
        )

    def finished(self, *, session: str | None = None) -> bytes:
        """Return the notification that ends the last stream opened."""
        return self.message(
            {
                "type": "notification",
                "params": {"event_type": "stream_status", "status": "finished"},
            },
            session=session,
        )


type MediaScript = Callable[[MediaConnection, JsonObject], Iterable[MediaAction]]


def image_script(
    connection: MediaConnection, request: JsonObject
) -> Iterator[MediaAction]:
    """Answer a snapshot or a thumbnail request with one image."""
    yield connection.response(request)
    yield connection.part(JPEG, kind="image/jpeg", sequence=1)
    yield connection.finished()


def download_script(
    connection: MediaConnection, request: JsonObject
) -> Iterator[MediaAction]:
    """Answer a download request: snapshots, thumbnails and recordings."""
    if request["params"]["download"]["media_type"] != 0:
        yield from image_script(connection, request)
        return
    yield connection.response(request)
    for index, payload in enumerate(TS_PAYLOADS, start=1):
        yield connection.part(payload, sequence=index)
    yield connection.finished()


def preview_script(
    connection: MediaConnection, request: JsonObject
) -> Iterator[MediaAction]:
    """Answer a live preview request with parts until the client leaves."""
    yield connection.response(request)
    index = 0
    while True:
        yield connection.part(TS_PAYLOADS[index % len(TS_PAYLOADS)])
        yield 0.001
        index += 1


def talk_script(
    connection: MediaConnection, request: JsonObject
) -> Iterator[MediaAction]:
    """Accept a speaker request and listen."""
    yield connection.response(request)


class _Pipe(asyncio.Transport):
    """Client end of an in-memory connection, feeding the reader of the device."""

    def __init__(
        self, protocol: asyncio.StreamReaderProtocol, peer: asyncio.StreamReader
    ) -> None:
        """Connect the protocol of the client to the reader of the device."""
        super().__init__()
        self._protocol = protocol
        self._peer = peer
        self._closing = False

    @override
    def write(self, data: bytes | bytearray | memoryview) -> None:
        """Hand bytes of the client to the device."""
        if not self._closing:
            self._peer.feed_data(bytes(data))

    @override
    def is_closing(self) -> bool:
        """Tell whether either end closed the connection."""
        return self._closing

    @override
    def close(self) -> None:
        """Close both directions, as a socket does."""
        if self._closing:
            return
        self._closing = True
        self._peer.feed_eof()
        asyncio.get_running_loop().call_soon(self._protocol.connection_lost, None)

    @override
    def abort(self) -> None:
        """Close at once, which the pipe does anyway."""
        self.close()

    @override
    def pause_reading(self) -> None:
        """Ignore flow control: the device writes whatever its script holds."""

    @override
    def resume_reading(self) -> None:
        """Ignore flow control: the device writes whatever its script holds."""


class _DeviceEnd:
    """Device end of an in-memory connection, feeding the reader of the client."""

    def __init__(self, reader: asyncio.StreamReader, pipe: _Pipe) -> None:
        """Bind the reader of the client and the shared pipe."""
        self._reader = reader
        self._pipe = pipe

    def write(self, data: bytes) -> None:
        """Hand bytes of the device to the client."""
        if not self._pipe.is_closing():
            self._reader.feed_data(data)

    def is_closing(self) -> bool:
        """Tell whether either end closed the connection."""
        return self._pipe.is_closing()

    def close(self) -> None:
        """Close the connection from the device side."""
        self._pipe.close()


class MediaWire:
    """Media service of a simulated device.

    The forms are the password forms the device accepts, offer the
    encrypt_type value of its challenge (None to leave it out) and glue
    whether it sends the body of its challenge unannounced. The key user is
    the account named by the key exchange. Heads replaces the answers of the
    login by raw bytes: the first item answers the first head, the second the
    head with the digest; an empty first item closes the connection instead.

    Used as an async context manager, the wire answers the connections the
    client opens in memory; dials records them, refuse makes them fail with
    an OSError and hang never completes them, hanging counting the dials
    that hang until they are cancelled.
    """

    def __init__(
        self,
        *,
        password: str = PASSWORD,
        forms: tuple[str, ...] = ("sha256",),
        offer: str | None = "3",
        glue: bool = True,
        key_user: str = "admin",
        key_nonce: str = KEY_NONCE,
        boundary: bytes = DEVICE_BOUNDARY,
        announce_boundary: bool = True,
        nonce: str = NONCE,
    ) -> None:
        """Prepare the device and the default scripts."""
        self.password = password
        self.forms = forms
        self.offer = offer
        self.glue = glue
        self.key_user = key_user
        self.key_nonce = key_nonce
        self.boundary = boundary
        self.announce_boundary = announce_boundary
        self.nonce = nonce
        self.heads: list[bytes | None] = [None, None]
        self.scripts: dict[str, MediaScript] = {
            "download": download_script,
            "preview": preview_script,
            "talk": talk_script,
        }
        self.connections: list[MediaConnection] = []
        self.dials: list[tuple[str, int, int]] = []
        self.refuse: OSError | None = None
        self.hang = False
        self.hanging = 0
        self.errors: list[BaseException] = []
        self._tasks: set[asyncio.Task[None]] = set()
        self._patch = patch.object(asyncio, "open_connection", self._open_connection)

    async def __aenter__(self) -> Self:
        """Answer the connections of the client in memory."""
        self._patch.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        """Stop answering, then cancel and await what the device still runs."""
        self._patch.stop()
        for task in (tasks := set(self._tasks)):
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    @property
    def last(self) -> MediaConnection:
        """Return the last connection opened."""
        return self.connections[-1]

    async def settle(self) -> None:
        """Let the device handle what the client sent, and check it raised nothing."""
        for _ in range(20):
            await asyncio.sleep(0)
        assert not self.errors

    async def _open_connection(
        self, host: str, port: int, *, limit: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Open an in-memory connection whose far end the device serves."""
        self.dials.append((host, port, limit))
        if self.refuse is not None:
            raise self.refuse
        if self.hang:
            self.hanging += 1
            try:
                await asyncio.Event().wait()
            finally:
                self.hanging -= 1
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader(limit=limit, loop=loop)
        protocol = asyncio.StreamReaderProtocol(reader, loop=loop)
        device = asyncio.StreamReader()
        pipe = _Pipe(protocol, device)
        protocol.connection_made(pipe)
        self._track(self.serve_connection(device, _DeviceEnd(reader, pipe)))
        return reader, asyncio.StreamWriter(pipe, protocol, reader, loop)

    @asynccontextmanager
    async def serve(self) -> AsyncIterator[int]:
        """Serve real sockets on the loopback interface and yield the port."""

        async def handle(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            """Serve one connection on its socket and close it afterwards."""
            try:
                await self.serve_connection(reader, writer)
            finally:
                writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        try:
            yield server.sockets[0].getsockname()[1]
        finally:
            server.close()
            await server.wait_closed()

    def _track(self, coroutine: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        """Run a coroutine of the device as a task it cancels at the end."""
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def serve_connection(self, reader: asyncio.StreamReader, sink: _Sink) -> None:
        """Serve one connection: login, then the parts of the client."""
        connection = MediaConnection(wire=self)
        self.connections.append(connection)
        scripts: set[asyncio.Task[None]] = set()
        try:
            if await self._login(connection, reader, sink):
                while (part := await self._read_part(reader)) is not None:
                    connection.parts.append(part)
                    if part.kind == "application/json":
                        request = part.message
                        method = next(iter(request["params"]))
                        scripts.add(
                            self._track(
                                self._play(
                                    sink, self.scripts[method](connection, request)
                                )
                            )
                        )
        except asyncio.IncompleteReadError:
            pass
        except Exception as err:
            self.errors.append(err)
            raise
        finally:
            connection.closed = True
            for task in scripts:
                task.cancel()

    async def _play(self, sink: _Sink, actions: Iterable[MediaAction]) -> None:
        """Carry out the actions of a script until the connection closes."""
        for action in actions:
            if sink.is_closing():
                return
            if action is None:
                sink.close()
                return
            if isinstance(action, asyncio.Event):
                await action.wait()
            elif isinstance(action, float):
                await asyncio.sleep(action)
            else:
                sink.write(action)

    async def _login(
        self, connection: MediaConnection, reader: asyncio.StreamReader, sink: _Sink
    ) -> bool:
        """Answer the login of a connection; tell whether the device accepted it."""
        line, _, rest = (await reader.readuntil(b"\r\n\r\n")).partition(b"\r\n")
        connection.lines.append(line.decode())
        connection.heads.append(_fields(rest))
        challenge = (
            f'Digest realm="{REALM}", qop="auth", nonce="{self.nonce}", '
            f'opaque="{OPAQUE}"'
            + (f', encrypt_type="{self.offer}"' if self.offer else "")
        )
        if self.heads[0] == b"":
            sink.close()
            return False
        sink.write(
            self.heads[0]
            or _CHALLENGE_HEAD.format(challenge).encode()
            + (GLUED_BODY if self.glue else b"")
        )
        line, _, rest = (await reader.readuntil(b"\r\n\r\n")).partition(b"\r\n")
        connection.lines.append(line.decode())
        connection.heads.append(fields := _fields(rest))
        connection.form = self._accepted(fields.get("authorization", ""))
        if self.heads[1] is not None:
            sink.write(self.heads[1])
            return connection.form is not None
        if connection.form is None:
            sink.write(_CHALLENGE_HEAD.format(challenge).encode())
            return False
        sink.write(
            b"HTTP/1.0 200 OK\r\n"
            + (
                b"Content-Type: multipart/mixed;boundary=" + self.boundary + b"\r\n"
                if self.announce_boundary
                else b""
            )
            + f'Key-Exchange: username="{self.key_user}" nonce="{self.key_nonce}"\r\n'.encode()
            + b"Connection: close\r\n\r\n"
        )
        return True

    def _accepted(self, authorization: str) -> str | None:
        """Return the password form the digest proves, among the accepted ones."""
        pairs = {
            match[1]: match[2] if match[3] is None else match[3]
            for match in _PAIR.finditer(authorization)
        }
        if (
            pairs.get("username") != "admin"
            or pairs.get("realm") != REALM
            or pairs.get("uri") != "/stream"
            or pairs.get("nonce") != self.nonce
            or pairs.get("opaque") != OPAQUE
            or pairs.get("qop") != "auth"
            or pairs.get("nc") != "00000001"
            or len(pairs.get("cnonce", "")) != 48
        ):
            return None
        return next(
            (
                form
                for form in self.forms
                if pairs.get("response")
                == _md5(
                    ":".join(
                        (
                            _md5(f"admin:{REALM}:{hashed(self.password, form)}"),
                            self.nonce,
                            "00000001",
                            pairs["cnonce"],
                            "auth",
                            _md5("POST:/stream"),
                        )
                    )
                )
            ),
            None,
        )

    @staticmethod
    async def _read_part(reader: asyncio.StreamReader) -> MediaPart | None:
        """Read the next part of the client, or None once it closed."""
        try:
            skipped = await reader.readuntil(CLIENT_BOUNDARY)
        except asyncio.IncompleteReadError as err:
            if not err.partial.strip():
                return None
            skipped = err.partial
        assert skipped in {CLIENT_BOUNDARY, b"\r\n" + CLIENT_BOUNDARY}
        fields = _fields(await reader.readuntil(b"\r\n\r\n"))
        return MediaPart(
            headers=fields,
            body=await reader.readexactly(int(fields["content-length"])),
            time=asyncio.get_running_loop().time(),
        )
