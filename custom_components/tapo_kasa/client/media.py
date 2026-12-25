"""Media session of a camera on its media port.

Cameras, doorbells and camera hubs serve their recordings, snapshots, live
preview and speaker over a service of their own, on a TCP port apart from the
control channel. A session opens with an HTTP request on /stream that the
device challenges with an HTTP digest. The secret of the digest is a
hexadecimal hash of the password of the TP-Link account in upper case: the
SHA-256 form when the challenge announces it, otherwise the MD5 form, and
some firmware announces the SHA-256 form yet only takes the MD5 one on a new
connection. The answer that accepts the login carries a key exchange from
which both sides derive the AES-128-CBC key and vector of the payloads. A
key exchange that names the account none announces media whose key comes
from the secret every firmware shares, in place of the hashed password.

The connection then carries multipart parts both ways, each with a head and
a body whose length the head gives. The client sends JSON requests and, for
the speaker, MPEG transport stream audio; the device answers a request with
a JSON response that opens a stream, then sends the parts of that stream
tagged with its id, and ends a finite stream with a notification. Requests
carry a sequence number that the response repeats, which routes it, and a
window after which the client acknowledges the data parts it received.

TapoKasaMediaSession is an async context manager that owns at most two such
connections at a time: one that stills, thumbnails, recordings and the live
preview share, and one of the speaker. The operations of the shared
connection run under a lock, so they never mix on it; an iterator holds the
lock until it ends or is closed. The first of them opens the connection,
because the request line of a child of a hub names the kind of stream
wanted, and a later operation of another kind replaces it, because the
firmware binds a connection to the media type of its first request. A
connection the device left in a known state is kept for the next operation
of the same kind; one abandoned in the middle of a stream, or after a
failure, is aborted.

The speaker runs under a lock of its own, on a connection opened for each
playback and closed at its end, as the device keeps the speaker until then:
it never waits for a recording being downloaded nor for the live preview.
A device that cannot serve it next to its other streams refuses it with a
busy code, which is raised at once. Leaving the context closes both
connections: no task of the session survives it, as the only one, which
reads the device while the speaker plays, belongs to that playback.

Everything read from the device is bounded: heads, the bytes skipped before
a part and the bodies of parts, JSON messages in particular. Failures are
the exceptions of the client: a refused password raises TapoKasaAuthError, a
request the device refuses TapoKasaDeviceError with its code, a device that
stays silent TapoKasaTimeoutError and a connection that breaks
TapoKasaConnectionError. Nothing received from the device, no hash, nonce
nor key is ever logged.
"""

import asyncio
from collections.abc import (
    AsyncGenerator,
    AsyncIterable,
    AsyncIterator,
    Iterable,
    Mapping,
)
from contextlib import aclosing, asynccontextmanager, suppress
from dataclasses import dataclass
import logging
import re
from secrets import randbelow, token_hex
import time
from typing import Final, Self
from urllib.parse import urlencode
from uuid import UUID, uuid4

from .const import (
    CODE_MISSING,
    DEFAULT_TIMEOUT,
    FIRMWARE_SECRET,
    KEY_ERROR_CODE,
    MEDIA_BUSY_CODES,
    MEDIA_PORT,
)
from .crypto import aes_cbc_decrypt, digest, md5_hex, sha256_hex
from .errors import (
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaResponseError,
    TapoKasaTimeoutError,
)
from .http import decode_json, encode_json
from .models import JsonObject, as_object
from .mpegts import TALK_SAMPLE_RATE, talk_header, talk_packets

_LOGGER = logging.getLogger(__name__)

# Account the media service of every device expects in the digest.
_USERNAME: Final = "admin"

# Account a key exchange names for media encrypted with the secret of the
# firmware rather than with the password.
_NO_ACCOUNT: Final = "none"

# Path of the media service, which the digest covers as well.
_PATH: Final = "/stream"

# Boundary of the parts the client sends, and the one of the device unless
# its answer to the login names another.
_CLIENT_BOUNDARY: Final = "--client-stream-boundary--"
_DEVICE_BOUNDARY: Final = b"--device-stream-boundary--"

# End of an HTTP head and of the head of a part.
_HEAD_END: Final = b"\r\n\r\n"

# Most bytes read in search of a boundary or of the end of a head. It is also
# the limit of the stream reader, which bounds what it buffers ahead.
_HEAD_LIMIT: Final = 64 * 1024

# Largest body of a part, far above the largest video frame of a camera.
_MAX_PART: Final = 8 * 1024 * 1024

# Largest JSON message, far above any control message of a device.
_MAX_MESSAGE: Final = 64 * 1024

# Most digits of a number in a header.
_MAX_DIGITS: Final = 10

# Value of encrypt_type in a challenge that asks for the SHA-256 form.
_SHA256_CHALLENGE: Final = "3"

# Counter of the digest, which the client sends once per nonce.
_NONCE_COUNT: Final = "00000001"

# Range of the request sequence numbers: high enough to never be mistaken for
# the data sequence of a stream, within the 15 bits the devices handle.
_FIRST_SEQ: Final = 1000
_SEQ_SPAN: Final = 0x8000 - _FIRST_SEQ

# Content types of the parts.
_JSON: Final = "application/json"
_MPEG_TS: Final = "video/mp2t"
_JPEG: Final = "image/jpeg"
_SPEAKER: Final = "audio/mp2t"

# Media types of a download request: recording, recording thumbnail and live
# snapshot.
_MEDIA_RECORDING: Final = 0
_MEDIA_THUMBNAIL: Final = 2
_MEDIA_SNAPSHOT: Final = 3

# Bytes of speaker audio per packetised frame: 40 ms at 8 kHz, as the vendor
# application sends.
_TALK_FRAME: Final = 320

# Seconds of speaker audio sent ahead of real time, so that the device buffer
# rides over small delays; a stall of the source is caught up by at most as
# much, then playback restarts from the time it resumes.
_TALK_LEAD: Final = 0.2

# Seconds the connection stays open once the last audio has played, so that
# the device does not cut the end of it.
_TALK_DRAIN: Final = 1.0

# Notification that acknowledges the data parts received.
_ACK: Final = b'{"type":"notification","params":{"event_type":"stream_sequence"}}'

# Longest value of an authentication or key exchange header, far above what
# a device writes there.
_MAX_PAIRS: Final = 2048

# Pairs of an authentication header, quoted or not, separated by commas or
# spaces. A key starts where no other key character precedes it, so that a
# long run of such characters is scanned once instead of from each of them.
_PAIR: Final = re.compile(r'(?<![\w-])([\w-]+)=(?:"([^"]*)"|([^\s,"]*))')

# Boundary parameter of a content type.
_BOUNDARY_PARAMETER: Final = re.compile(r'boundary="?([^";\s]+)')


@dataclass(frozen=True, slots=True, kw_only=True)
class _Channel:
    """Kind of stream a connection serves.

    The method is the member of the request that names the operation, the
    stream the type a hub expects in the request line of a child and the
    window the number of data parts after which the client acknowledges.
    """

    name: str
    method: str
    stream: str
    window: int


# Kinds of stream: live snapshot, recording thumbnail, recording, live
# preview and speaker. The windows are those of the vendor application.
_SNAPSHOT: Final = _Channel(
    name="snapshot", method="download", stream="sdvod", window=50
)
_THUMBNAIL: Final = _Channel(
    name="thumbnail", method="download", stream="sdvod", window=50
)
_DOWNLOAD: Final = _Channel(
    name="recording", method="download", stream="sdvod", window=200
)
_LIVE: Final = _Channel(name="live view", method="preview", stream="video", window=50)
_TALK: Final = _Channel(name="speaker", method="talk", stream="video", window=500)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Link:
    """Open connection of a session.

    The cipher holds the key and the vector of the payloads.
    """

    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    channel: _Channel
    boundary: bytes
    cipher: tuple[bytes, bytes]


@dataclass(frozen=True, slots=True, kw_only=True)
class _Part:
    """Part received from the device, decrypted, its JSON body parsed.

    The session is the stream the part belongs to, None when it names none,
    and the sequence the data sequence number it carries, if any.
    """

    kind: str
    session: str | None
    sequence: int | None
    body: bytes
    message: JsonObject | None


@dataclass(slots=True, kw_only=True)
class _Exchange:
    """Request sent on a connection and the stream it opened."""

    seq: int
    method: str
    window: int
    session: str | None = None


def _media_cipher(username: str, nonce: str, secret: str) -> tuple[bytes, bytes]:
    """Return the key and the vector of the payloads of a connection.

    The key comes from the nonce of the key exchange and the secret of the
    account it names, the vector from that account and the same nonce.
    """
    return digest("md5", f"{nonce}:{secret}".encode()), digest(
        "md5", f"{username}:{nonce}".encode()
    )


def _authorization(challenge: Mapping[str, str], hashed: str, cnonce: str) -> str:
    """Return the digest Authorization header answering a challenge.

    The password is replaced by its hashed form, and the covered URI is the
    path alone even when the request line carries a query.
    """
    realm, nonce = challenge["realm"], challenge["nonce"]
    response = md5_hex(
        ":".join(
            (
                md5_hex(f"{_USERNAME}:{realm}:{hashed}"),
                nonce,
                _NONCE_COUNT,
                cnonce,
                "auth",
                md5_hex(f"POST:{_PATH}"),
            )
        )
    )
    return (
        f'Digest username="{_USERNAME}",realm="{realm}",uri="{_PATH}",'
        f'algorithm=MD5,nonce="{nonce}",nc={_NONCE_COUNT},cnonce="{cnonce}",'
        f'qop=auth,response="{response}"'
        + (f',opaque="{challenge["opaque"]}"' if "opaque" in challenge else "")
    )


def _pairs(text: str) -> dict[str, str]:
    """Return the key and value pairs of an authentication header.

    A header longer than any device writes raises TapoKasaResponseError.
    """
    if len(text) > _MAX_PAIRS:
        raise TapoKasaResponseError
    return {
        match[1]: match[2] if match[3] is None else match[3]
        for match in _PAIR.finditer(text)
    }


def _challenge(text: str) -> dict[str, str] | None:
    """Return the pairs of a digest challenge, or None when it cannot be answered.

    The values are written back in the answer, so a value that is not
    printable ASCII text is refused.
    """
    pairs = _pairs(text)
    if {"realm", "nonce"} <= pairs.keys() and all(
        value.isascii() and value.isprintable() for value in pairs.values()
    ):
        return pairs
    return None


def _fields(block: bytes) -> dict[str, str]:
    """Return the header fields of a head by lower-case name."""
    return {
        name.strip().lower(): value.strip()
        for name, separator, value in (
            line.partition(":") for line in block.decode("latin-1").split("\r\n")
        )
        if separator
    }


def _status(block: bytes) -> tuple[int, dict[str, str]]:
    """Return the status and the header fields of an HTTP answer head.

    Some firmware sends the body of its challenge without announcing it,
    which then precedes the next status line: everything before the HTTP
    version is skipped.
    """
    if (start := block.find(b"HTTP/")) != -1:
        match block[start:].split(b"\r\n", 1)[0].split(maxsplit=2):
            case [_, code, *_] if len(code) == 3 and code.isdigit():
                return int(code), _fields(block[start:])
    raise TapoKasaResponseError


def _number(text: str | None) -> int | None:
    """Return the decimal number a header value holds, or None.

    The digits are bounded, far above any length or sequence of a device,
    so that a crafted value cannot make the conversion costly.
    """
    return (
        int(text)
        if text and len(text) <= _MAX_DIGITS and text.isascii() and text.isdecimal()
        else None
    )


def _session(value: object) -> str | None:
    """Return the stream id a header or a message holds, as text, or None."""
    return str(value) if type(value) in {int, str} and str(value) else None


def _part(headers: Iterable[tuple[str, object]], body: bytes, *, closed: bool) -> bytes:
    """Return a part for the device, with its delimiter, head and body.

    JSON requests end with a line break that the parts carrying audio or an
    acknowledgement do not have, as the device expects.
    """
    return b"\r\n".join(
        (
            f"--{_CLIENT_BOUNDARY}".encode(),
            *(f"{name}: {value}".encode() for name, value in headers),
            b"",
            body + (b"\r\n" if closed else b""),
        )
    )


def _check(message: JsonObject, method: str) -> None:
    """Raise TapoKasaDeviceError when a response carries an error code.

    The code is read in the parameters first, then at the top; a code that
    is not an integer is reported as missing.
    """
    code = as_object(message.get("params")).get(
        KEY_ERROR_CODE, message.get(KEY_ERROR_CODE)
    )
    if code not in (0, None):
        raise TapoKasaDeviceError(
            code=code if type(code) is int else CODE_MISSING, method=method
        )


def _finished(message: JsonObject) -> bool:
    """Tell whether a message is the notification that ends a stream."""
    params = as_object(message.get("params"))
    return (
        message.get("type") == "notification"
        and params.get("event_type") == "stream_status"
        and params.get("status") == "finished"
    )


def _decrypt(cipher: tuple[bytes, bytes], body: bytes) -> bytes:
    """Return the plaintext of an encrypted body.

    A padding that does not check out once decrypted means that the key,
    derived from the password or from the secret of the firmware, is not
    the one of the device, which raises TapoKasaAuthError.
    """
    if not body or len(body) % 16:
        raise TapoKasaResponseError
    try:
        return aes_cbc_decrypt(*cipher, body)
    except ValueError as err:
        raise TapoKasaAuthError from err


def _message(body: bytes) -> JsonObject:
    """Return the JSON object of a message body.

    A body longer than any control message, or that decode_json refuses as
    the answer of any device, raises TapoKasaResponseError.
    """
    if len(body) > _MAX_MESSAGE:
        raise TapoKasaResponseError
    return decode_json(body)


@asynccontextmanager
async def _guard(timeout: float | None) -> AsyncIterator[None]:
    """Bound socket work in time and turn its failures into client errors.

    A time limit of None leaves the work unbounded. The end of the stream in
    the middle of a read and a broken socket raise TapoKasaConnectionError,
    a head or a run of bytes beyond the reading limit TapoKasaResponseError.
    """
    try:
        async with asyncio.timeout(timeout):
            yield
    except TapoKasaError:
        raise
    except TimeoutError as err:
        raise TapoKasaTimeoutError from err
    except asyncio.LimitOverrunError as err:
        raise TapoKasaResponseError from err
    except (EOFError, OSError) as err:
        raise TapoKasaConnectionError from err


async def _async_send(link: _Link, data: bytes) -> None:
    """Write bytes to the device and wait until the socket accepted them."""
    link.writer.write(data)
    await link.writer.drain()


async def _async_closed(link: _Link) -> None:
    """Wait until a connection being closed is, a reset by the device included."""
    with suppress(OSError):
        await link.writer.wait_closed()


async def _async_read(link: _Link) -> _Part:
    """Read, decrypt and parse the next part the device sends.

    Whatever precedes the boundary is skipped, within the reading limit. A
    part without a usable length, or longer than the limit, raises
    TapoKasaResponseError.
    """
    await link.reader.readuntil(link.boundary)
    fields = _fields(await link.reader.readuntil(_HEAD_END))
    if (size := _number(fields.get("content-length"))) is None or size > _MAX_PART:
        raise TapoKasaResponseError
    body = await link.reader.readexactly(size)
    if fields.get("x-if-encrypt") == "1":
        body = _decrypt(link.cipher, body)
    kind = fields.get("content-type", "").partition(";")[0].strip().lower()
    message = _message(body) if kind == _JSON else None
    params = as_object(message.get("params")) if message else {}
    return _Part(
        kind=kind,
        session=_session(params.get("session_id"))
        or _session(fields.get("x-session-id")),
        sequence=_number(fields.get("x-data-sequence")),
        body=body,
        message=message,
    )


class TapoKasaMediaSession:
    """Session with the media service of a camera, a doorbell or a camera hub.

    The session is used as an async context manager; each operation opens
    or reuses the connection it needs. The operations of the shared
    connection wait for each other, so an iterator must be closed, or run to
    its end, before another of them can start; the speaker has a connection
    of its own and only waits for a playback still running.
    """

    def __init__(
        self,
        host: str,
        password: str,
        *,
        port: int = MEDIA_PORT,
        child_id: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Prepare a session with the password of the TP-Link account.

        Only the two hashed forms of the password are kept. A child of a hub
        is reached through the hub, at the host of the hub, by its device
        id. The time limit bounds each step of a login and each wait for
        the device during an operation.
        """
        self._host = host
        self._port = port
        self._child_id = child_id
        self._timeout = timeout
        # Hashed forms of the password, in the order a challenge that asks
        # for the SHA-256 form has them tried.
        self._forms = (sha256_hex(password, upper=True), md5_hex(password, upper=True))
        # Random identity of this client, by which a hub tells its players apart.
        self._player = str(uuid4())
        # Held by the operations of the shared connection, and by a playback
        # of the speaker on its own connection.
        self._lock = asyncio.Lock()
        self._talk_lock = asyncio.Lock()
        self._active = False
        self._link: _Link | None = None
        self._talk: _Link | None = None
        self._seq = _FIRST_SEQ + randbelow(_SEQ_SPAN)

    @property
    def player(self) -> UUID:
        """Return the random identity of this client, which its requests carry."""
        return UUID(self._player)

    async def __aenter__(self) -> Self:
        """Accept operations; a connection is opened by the first one needing it."""
        self._active = True
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        """Close the connections and refuse any further operation."""
        self._active = False
        links = [link for link in (self._link, self._talk) if link is not None]
        self._link = self._talk = None
        for link in links:
            link.writer.close()
        try:
            with suppress(TimeoutError):
                async with asyncio.timeout(self._timeout):
                    await asyncio.gather(*map(_async_closed, links))
        finally:
            for link in links:
                link.writer.transport.abort()

    async def async_snapshot(self, *, user_id: int) -> bytes:
        """Return a JPEG of what the camera sees.

        The user id is the one the control channel reports for the account.
        A device that ends the stream without an image raises
        TapoKasaResponseError.
        """
        async with self._lock:
            image = await self._async_image(
                _SNAPSHOT,
                {
                    "client_id": user_id,
                    "channels": [0],
                    "media_type": _MEDIA_SNAPSHOT,
                    "start_time": str(int(time.time())),
                    "player_id": self._player,
                },
                quiet=False,
            )
        if image is None:
            raise TapoKasaResponseError
        return image

    async def async_thumbnail(self, start: int, *, user_id: int) -> bytes | None:
        """Return the JPEG the device keeps for the recording starting at a time.

        The start is the one the device lists for the recording, in seconds
        since the epoch, and the user id is the one the control channel
        reports for the account. Devices keep an image for detection
        recordings only: for any other one they accept the request and stay
        silent, which gives None once the time limit has passed, and so does
        a request the device refuses for a reason other than being busy. A
        refused password still raises TapoKasaAuthError.
        """
        async with self._lock:
            return await self._async_image(
                _THUMBNAIL,
                {
                    "client_id": user_id,
                    "channels": [0],
                    "media_type": _MEDIA_THUMBNAIL,
                    "start_time": str(start),
                    "player_id": self._player,
                },
                quiet=True,
            )

    def async_download(
        self, start: int, end: int, *, user_id: int
    ) -> AsyncGenerator[bytes]:
        """Yield the decrypted MPEG-TS of a recording until the device ends it.

        The start and the end are those the device lists for the recording,
        in seconds since the epoch, and the user id is the one the control
        channel reports for the account. The device sends the recording as
        fast as the network allows.
        """
        return self._async_stream(
            _DOWNLOAD,
            {
                "client_id": user_id,
                "channels": [0],
                "media_type": _MEDIA_RECORDING,
                "start_time": str(start),
                "end_time": str(end),
                "player_id": self._player,
            },
        )

    def async_live(self, *, hd: bool = True) -> AsyncGenerator[bytes]:
        """Yield the decrypted MPEG-TS of the live preview until the consumer stops.

        Every lens of a camera comes as a video stream of its own in the
        same transport stream, next to the audio of the microphone.
        """
        return self._async_stream(
            _LIVE,
            {
                "audio": ["default"],
                "channels": [0],
                "resolutions": ["HD" if hd else "VGA"],
            },
        )

    async def async_talk(self, frames: AsyncIterable[bytes]) -> None:
        """Play 8 kHz A-law audio on the speaker of the device, in real time.

        The playback opens a connection of its own, next to the shared one,
        and closes it once the device has had the time to play everything,
        as the device keeps the speaker until then. The chunks are first
        asked for once the device accepted the playback, so that a refusal,
        such as the busy code of a device that cannot serve it next to its
        other streams, is raised before any audio is read. They may have any
        size: they are gathered and cut into frames of 40 ms, the last one
        shorter when the audio ends inside it, and sent ahead of real time by
        a small margin only. The device is read meanwhile, so that a refusal
        or a closed connection interrupts the playback.
        """
        async with self._talk_lock:
            self._check_active()
            link = self._talk = await self._async_connect(_TALK)
            try:
                exchange = await self._async_start(link, {"mode": "aec"})
                async with _guard(self._timeout):
                    await _async_send(link, self._speaker_part(exchange, talk_header()))
                await self._async_talk(link, exchange, frames)
            finally:
                self._drop(link)

    async def _async_talk(
        self, link: _Link, exchange: _Exchange, frames: AsyncIterable[bytes]
    ) -> None:
        """Play the frames while the device is watched, and stop both together.

        A stream the device ends during the playback raises
        TapoKasaConnectionError.
        """
        watcher = asyncio.create_task(self._async_watch(link, exchange))
        player = asyncio.create_task(self._async_play(link, exchange, frames))
        try:
            await asyncio.wait((watcher, player), return_when=asyncio.FIRST_COMPLETED)
            if player.done():
                return player.result()
            watcher.result()
            raise TapoKasaConnectionError
        finally:
            for task in (watcher, player):
                task.cancel()
            await asyncio.wait((watcher, player))
            for task in (watcher, player):
                if not task.cancelled():
                    task.exception()

    async def _async_watch(self, link: _Link, exchange: _Exchange) -> None:
        """Read the device during a playback until it ends the stream."""
        while await self._async_receive(link, exchange, timeout=None) is not None:
            pass

    async def _async_play(
        self, link: _Link, exchange: _Exchange, frames: AsyncIterable[bytes]
    ) -> None:
        """Send the frames at the pace of their playback, then wait for its end.

        The end is the time at which the audio sent so far finishes playing.
        """
        loop = asyncio.get_running_loop()
        counter = samples = 0
        end: float | None = None
        async with aclosing(_talk_frames(frames)) as talk:
            async for frame in talk:
                end = max(end or 0.0, loop.time())
                await asyncio.sleep(end - _TALK_LEAD - loop.time())
                packets, counter = talk_packets(frame, samples=samples, counter=counter)
                async with _guard(self._timeout):
                    await _async_send(link, self._speaker_part(exchange, packets))
                samples += len(frame)
                end += len(frame) / TALK_SAMPLE_RATE
        if end is not None:
            await asyncio.sleep(end - loop.time() + _TALK_DRAIN)

    @staticmethod
    def _speaker_part(exchange: _Exchange, packets: bytes) -> bytes:
        """Return the part that carries speaker packets of a stream."""
        return _part(
            (
                ("Content-Type", _SPEAKER),
                ("X-If-Encrypt", 0),
                ("X-Session-Id", exchange.session),
                ("Content-Length", len(packets)),
            ),
            packets,
            closed=False,
        )

    async def _async_image(
        self, channel: _Channel, values: JsonObject, *, quiet: bool
    ) -> bytes | None:
        """Request one image on the connection of its kind, aborted on a failure."""
        link = await self._async_link(channel)
        try:
            image = await self._async_image_on(link, values, quiet=quiet)
        except BaseException:
            self._drop(link)
            raise
        return image

    async def _async_image_on(
        self, link: _Link, values: JsonObject, *, quiet: bool
    ) -> bytes | None:
        """Request one image and return the last the device sends before the end.

        When quiet, a device that stays silent once it accepted the request
        and a refusal for any reason but being busy give None, and leave the
        connection open for the next request.
        """
        try:
            exchange = await self._async_start(link, values)
        except TapoKasaDeviceError as err:
            # A refused password reads as a device error too, and is never
            # a refusal of the image.
            if (
                not quiet
                or err.code in MEDIA_BUSY_CODES
                or isinstance(err, TapoKasaAuthError)
            ):
                raise
            return None
        image: bytes | None = None
        try:
            while (
                part := await self._async_receive(link, exchange, timeout=self._timeout)
            ) is not None:
                if part.kind == _JPEG:
                    image = part.body
        except TapoKasaTimeoutError:
            if not quiet:
                raise
        return image

    async def _async_stream(
        self, channel: _Channel, values: JsonObject
    ) -> AsyncGenerator[bytes]:
        """Yield the MPEG-TS payloads of a stream until the device ends it.

        The lock is held from the first payload asked to the end of the
        stream. A stream left before its end, by the consumer or by a
        failure, aborts the connection, which the device would otherwise go
        on filling.
        """
        async with self._lock:
            link = await self._async_link(channel)
            complete = False
            try:
                exchange = await self._async_start(link, values)
                while (
                    part := await self._async_receive(
                        link, exchange, timeout=self._timeout
                    )
                ) is not None:
                    if part.kind == _MPEG_TS:
                        yield part.body
                complete = True
            finally:
                if not complete:
                    self._drop(link)

    async def _async_link(self, channel: _Channel) -> _Link:
        """Return the connection for a kind of stream, opening it when needed.

        The current shared connection is kept only for the same kind of
        stream and while the device has not closed it.
        """
        self._check_active()
        if (link := self._link) is not None and (
            link.channel is not channel
            or link.reader.at_eof()
            or link.writer.is_closing()
        ):
            self._drop(link)
            link = None
        if link is None:
            link = self._link = await self._async_connect(channel)
        return link

    def _check_active(self) -> None:
        """Raise TapoKasaConnectionError outside the context of the session."""
        if not self._active:
            raise TapoKasaConnectionError

    def _drop(self, link: _Link) -> None:
        """Abort a connection and forget it if the session holds it."""
        if self._link is link:
            self._link = None
        if self._talk is link:
            self._talk = None
        link.writer.transport.abort()

    async def _async_connect(self, channel: _Channel) -> _Link:
        """Open a connection and log in, trying the hashed forms in turn.

        A refused form is followed by the next on a new connection; the
        last refusal raises TapoKasaAuthError. An answer that is not a
        digest challenge, then not an acceptance with a key exchange, raises
        TapoKasaResponseError. A session left while the connection opened
        aborts it and raises TapoKasaConnectionError, so that no connection
        outlives the context.
        """
        request = f"POST {_PATH}{self._query(channel)} HTTP/1.1"
        headers = [
            ("Content-Type", f"multipart/mixed;boundary={_CLIENT_BOUNDARY}"),
            ("Connection", "keep-alive"),
            ("Content-Length", "-1"),
            *([("X-Client-UUID", self._player)] if self._child_id else []),
        ]
        forms: tuple[str, ...] | None = None
        while True:
            async with _guard(self._timeout):
                reader, writer = await asyncio.open_connection(
                    self._host, self._port, limit=_HEAD_LIMIT
                )
            try:
                async with _guard(self._timeout):
                    forms, fields = await self._async_login(
                        reader, writer, request, headers, forms
                    )
                link = (
                    None
                    if fields is None
                    else _Link(
                        reader=reader,
                        writer=writer,
                        channel=channel,
                        boundary=_boundary(fields),
                        cipher=_key_exchange(fields, forms[0]),
                    )
                )
                # The context may have been left while the connection opened.
                self._check_active()
            except BaseException:
                writer.transport.abort()
                raise
            if link is not None:
                _LOGGER.debug(
                    "Media connection opened for a %s with the %s password form",
                    channel.name,
                    "SHA-256" if forms[0] == self._forms[0] else "MD5",
                )
                return link
            writer.transport.abort()
            forms = forms[1:]
            _LOGGER.debug("Media login refused the SHA-256 password form, trying MD5")

    async def _async_login(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        request: str,
        headers: list[tuple[str, str]],
        forms: tuple[str, ...] | None,
    ) -> tuple[tuple[str, ...], dict[str, str] | None]:
        """Answer the challenge of a new connection with the first form left.

        Without forms yet, the challenge decides which ones to try. Return
        the forms tried from this one on, with the header fields of the
        acceptance, or None when the device refused a form that is not the
        last one.
        """
        writer.write(_head(request, headers))
        await writer.drain()
        status, fields = _status(await reader.readuntil(_HEAD_END))
        if (
            status != 401
            or (challenge := _challenge(fields.get("www-authenticate", ""))) is None
        ):
            raise TapoKasaResponseError
        if forms is None:
            forms = (
                self._forms
                if challenge.get("encrypt_type") == _SHA256_CHALLENGE
                else self._forms[1:]
            )
        writer.write(
            _head(
                request,
                [
                    *headers,
                    (
                        "Authorization",
                        _authorization(challenge, forms[0], token_hex(24)),
                    ),
                ],
            )
        )
        await writer.drain()
        status, fields = _status(await reader.readuntil(_HEAD_END))
        if status == 200:
            return forms, fields
        if status != 401:
            raise TapoKasaResponseError
        if len(forms) == 1:
            raise TapoKasaAuthError
        return forms, None

    def _query(self, channel: _Channel) -> str:
        """Return the query of the request line, which only a hub child needs."""
        if self._child_id is None:
            return ""
        return "?" + urlencode(
            {
                "deviceId": self._child_id,
                "playerId": self._player,
                "type": channel.stream,
                **({"start_time": ""} if channel.stream == "sdvod" else {}),
            }
        )

    async def _async_start(self, link: _Link, values: JsonObject) -> _Exchange:
        """Send a request and wait for the response that opens its stream.

        Parts that precede the response are skipped. A refusal raises
        TapoKasaDeviceError, a response without stream id
        TapoKasaResponseError.
        """
        self._seq = _FIRST_SEQ + (self._seq - _FIRST_SEQ + 1) % _SEQ_SPAN
        method = link.channel.method
        exchange = _Exchange(seq=self._seq, method=method, window=link.channel.window)
        body = encode_json(
            {
                "type": "request",
                "seq": exchange.seq,
                "params": {method: values, "method": "get"},
            }
        )
        async with _guard(self._timeout):
            await _async_send(
                link,
                _part(
                    (
                        ("Content-Type", _JSON),
                        ("Content-Length", len(body)),
                        ("X-Data-Window-Size", exchange.window),
                    ),
                    body,
                    closed=True,
                ),
            )
            while exchange.session is None:
                part = await _async_read(link)
                if (
                    (message := part.message) is None
                    or message.get("type") != "response"
                    or message.get("seq") != exchange.seq
                ):
                    _LOGGER.debug("Skipped a media part received before the response")
                    continue
                _check(message, method)
                if part.session is None:
                    raise TapoKasaResponseError
                exchange.session = part.session
        return exchange

    async def _async_receive(
        self, link: _Link, exchange: _Exchange, *, timeout: float | None
    ) -> _Part | None:
        """Return the next part of a stream, or None once the device ended it.

        Parts of other streams are skipped, and every data part whose
        sequence completes a window is acknowledged. The time limit covers
        the wait for the part, skipped ones included. A response that
        reports an error for the stream raises TapoKasaDeviceError.
        """
        async with _guard(timeout):
            while True:
                part = await _async_read(link)
                if (message := part.message) is not None:
                    if message.get("type") == "response" and (
                        message.get("seq") == exchange.seq
                        or part.session == exchange.session
                    ):
                        _check(message, exchange.method)
                    if _finished(message) and part.session in {None, exchange.session}:
                        return None
                if part.session != exchange.session:
                    _LOGGER.debug("Skipped a media part of another stream")
                    continue
                if part.sequence is not None and not part.sequence % exchange.window:
                    await _async_send(
                        link,
                        _part(
                            (
                                ("X-Session-Id", exchange.session),
                                ("X-Data-Received", part.sequence),
                                ("Content-Length", len(_ACK)),
                            ),
                            _ACK,
                            closed=False,
                        ),
                    )
                return part


async def _talk_frames(chunks: AsyncIterable[bytes]) -> AsyncGenerator[bytes]:
    """Yield the audio of chunks of any size as frames of 40 ms.

    The audio that does not fill a frame waits for the next chunk; what is
    left once the chunks end makes a last, shorter frame.
    """
    pending = bytearray()
    async for chunk in chunks:
        pending += chunk
        while len(pending) >= _TALK_FRAME:
            yield bytes(pending[:_TALK_FRAME])
            del pending[:_TALK_FRAME]
    if pending:
        yield bytes(pending)


def _head(request: str, headers: Iterable[tuple[str, str]]) -> bytes:
    """Return the head of the request that opens a connection."""
    return "".join(
        (f"{request}\r\n", *(f"{name}: {value}\r\n" for name, value in headers), "\r\n")
    ).encode()


def _boundary(fields: Mapping[str, str]) -> bytes:
    """Return the boundary of the parts of the device, named in its content type."""
    return (
        match[1].encode()
        if (match := _BOUNDARY_PARAMETER.search(fields.get("content-type", "")))
        else _DEVICE_BOUNDARY
    )


def _key_exchange(fields: Mapping[str, str], hashed: str) -> tuple[bytes, bytes]:
    """Return the cipher of the payloads from the key exchange of the login.

    The hashed password accepted by the login is the secret of the account
    the key exchange names, except for the account none, by which a device
    announces media encrypted with the secret every firmware shares.
    """
    pairs = _pairs(fields.get("key-exchange", ""))
    if not (nonce := pairs.get("nonce")) or "username" not in pairs:
        raise TapoKasaResponseError
    return _media_cipher(
        username := pairs["username"],
        nonce,
        FIRMWARE_SECRET if username == _NO_ACCOUNT else hashed,
    )
