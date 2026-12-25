"""Authenticated view that serves the recordings of the memory cards.

A camera keeps its recordings on its memory card and sends one over its
media service as an MPEG transport stream, whose audio comes in G.711 under
a stream type that browsers and ffmpeg ignore. TapoKasaRecordingView turns
such a recording into an MP4 file a browser plays: the stream is downloaded
over the media session the config entry shares for the device, the video
and the extracted audio are spooled to a work folder, and the ffmpeg binary
of the ffmpeg integration remuxes them, the video copied and the audio
encoded in AAC, with the index at the start so that playback starts before
the end of the file arrives. The same view serves the image a camera keeps
for a detection recording, as a thumbnail of the media browser.

The view is registered once and answers authenticated requests only: the
media source hands out its relative URL, which Home Assistant signs for the
player that resolves it. The URL holds identifiers only, the config entry,
the registry id of the device, the day of the device and the two Unix times
of the recording, so that no identifier of the device itself reaches the
state of a media player that plays it. The view checks them strictly before
anything is read: the entry must be loaded, and the device registered for
it, one of its cameras with a playback service. A file is only produced for
a recording the device lists for that day, which also selects the day on
the device, as a camera sends nothing of a day it was not asked about.

A device lists a recording before it closes it, by times of its own clock,
which may run ahead of or behind the clock of Home Assistant. A recording
whose end, moved to the clock of Home Assistant by the offset of the device
clock, is too recent may still be written, and is not converted: the offset
is measured by a read of the device clock, kept for a few minutes, and taken
as zero, once logged, from a device whose clock cannot be read.

Converted files and thumbnails are kept in the cache folder of Home
Assistant, per config entry, so that a recording played again is served at
once, with support for range requests, without asking the device again.
The cache is bounded: after each addition, the files unused for a few days
and then the least recently used ones beyond a total size are deleted,
together with the work folders an interrupted conversion left behind. The
folder of a config entry is deleted with the entry, and when the memory
card of its device is formatted, so that nothing erased from the card is
served any more.

A device serves one media connection at a time, and it sends a recording
only of the day searched last, so everything that reads its memory card
takes turns: the requests of the view and the listings of the media source,
which goes through the view for them. A thumbnail never delays a recording
or a listing that waits for the device: it is refused instead, and the
browser asks for it again later. The thumbnails of a day reuse the listing
the media source has just read, so that they do not search the day again,
while a recording always searches its day right before its download.

The file of a request is produced by a background task of its config entry,
which the request waits for: cancelling the request cancels the production,
and unloading the entry cancels it as well, so that no download nor remuxer
outlives the entry. Every file operation runs in the executor, and the
remuxer runs as an asyncio subprocess, bounded in time.
"""

import asyncio
from asyncio.subprocess import DEVNULL, PIPE, Process
from collections import defaultdict
from collections.abc import AsyncIterator, Iterator
from contextlib import aclosing, asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum
from functools import partial
import logging
import os
from pathlib import Path
import shutil
import tempfile
import time
from typing import Final

from aiohttp import hdrs, web

from homeassistant.components.ffmpeg import get_ffmpeg_manager
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from .client import (
    TapoKasaAudioCodec,
    TapoKasaAudioExtractor,
    TapoKasaDeviceInfo,
    TapoKasaError,
    TapoKasaRecording,
    TapoKasaResponseError,
    TapoKasaSnapshot,
    catalog,
)
from .const import DOMAIN
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator, TapoKasaDeviceMedia
from .entity import unix_seconds

_LOGGER = logging.getLogger(__name__)

# Patterns of the identifiers a recording URL and a media identifier hold:
# a config entry id, the device registry id of a device, 32 lowercase
# hexadecimal digits, a day of the device written as eight digits, and a
# Unix time of the device, which fits ten digits.
ENTRY_ID_PATTERN: Final = "[0-9A-Za-z]{1,64}"
DEVICE_ID_PATTERN: Final = "[0-9a-f]{32}"
DAY_PATTERN: Final = "[0-9]{8}"
TIME_PATTERN: Final = "[0-9]{1,10}"

# Component a device announces when it plays its recordings back.
_PLAYBACK_COMPONENT: Final = "playback"

# Type by which a device classes a continuous recording, for which it keeps
# no image; every other type is a detection, which has one.
_CONTINUOUS_RECORDING: Final = 1

# Seconds after its end during which a recording is taken to be still
# written, since a device lists a recording before it closes it.
_RECORDING_MARGIN: Final = 60

# Seconds during which the offset of the clock of a device, once measured,
# stands for it: a recording resolved for a player and then asked for by it
# is judged on one read of the clock, which drifts by far less meanwhile.
_OFFSET_LIFETIME: Final = 300

# First day searched for recordings, earlier than any device.
_FIRST_DAY: Final = date(2000, 1, 1)

# Seconds during which the listing of the day searched last stands for the
# device, so that the thumbnails of a day do not search it again each.
_LISTING_LIFETIME: Final = 60

# Rates of the G.711 audio of the recordings, in samples per second, by the
# sampling rate in kHz a device gives for its microphone.
_SAMPLING_RATES: Final = {"8": 8000, "16": 16000}

# Rate of the G.711 audio of a device that gives no usable sampling rate:
# A-law is recorded at 8 kHz, mu-law at 16 kHz by the firmware that uses it.
_CODEC_RATES: Final = {
    TapoKasaAudioCodec.ALAW: 8000,
    TapoKasaAudioCodec.MULAW: 16000,
}

# File of a work folder that holds the transport stream as downloaded.
_VIDEO_FILE: Final = "video.ts"

# File of a work folder that holds the G.711 audio extracted from the stream.
_AUDIO_FILE: Final = "audio.g711"

# File of a work folder into which ffmpeg writes the MP4 file.
_OUTPUT_FILE: Final = "output.mp4"

# Bytes gathered before a spooled file is written, so that the executor is
# called once per batch rather than once per part of the stream.
_SPOOL_BATCH: Final = 1024 * 1024

# Most bytes accepted for one recording, far beyond what a camera records in
# an hour; a device that sends more is not followed further.
_MAX_DOWNLOAD: Final = 2 * 1024**3

# Longest time a conversion may take, in seconds. Remuxing copies the video,
# so even a long recording takes a small part of it.
_CONVERSION_TIMEOUT: Final = 600

# Last bytes of the error output of ffmpeg kept for the log.
_ERROR_TAIL: Final = 2048

# Most bytes of the error output of ffmpeg read at a time, of which only the
# last ones are kept.
_ERROR_READ: Final = 64 * 1024

# Files of the cache unused for longer than this are deleted.
_CACHE_MAX_AGE: Final = timedelta(days=3)

# Total size of the cache beyond which the least recently used files are
# deleted.
_CACHE_MAX_SIZE: Final = 1024**3


class TapoKasaRecordingFormat(StrEnum):
    """File the view serves for a recording, valued by its extension."""

    VIDEO = "mp4"
    THUMBNAIL = "jpg"

    @property
    def content_type(self) -> str:
        """Return the content type of the file."""
        return _CONTENT_TYPES[self]


# Content type of each file the view serves.
_CONTENT_TYPES: Final = {
    TapoKasaRecordingFormat.VIDEO: "video/mp4",
    TapoKasaRecordingFormat.THUMBNAIL: "image/jpeg",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaRecordingKey:
    """Recording of a device of a config entry, named by identifiers only.

    The device is named by its device registry id. The day is the day of
    the device the recording is listed under, start and end the Unix times
    the device gives for it.
    """

    entry_id: str
    device_id: str
    day: date
    start: int
    end: int

    @property
    def span(self) -> tuple[int, int]:
        """Return the Unix times of the start and the end."""
        return self.start, self.end

    def url(self, kind: TapoKasaRecordingFormat) -> str:
        """Return the relative URL of the view that serves a file of the recording."""
        return (
            f"/api/{DOMAIN}/recordings/{self.entry_id}/{self.device_id}"
            f"/{self.day:%Y%m%d}/{self.start}/{self.end}.{kind}"
        )


def parse_day(text: str) -> date | None:
    """Return the day written as eight digits, year, month and day, None if invalid."""
    with suppress(ValueError):
        return date(int(text[:4]), int(text[4:6]), int(text[6:]))
    return None


def recording_key(
    entry_id: str, device_id: str, day: str, start: str, end: str
) -> TapoKasaRecordingKey | None:
    """Return the key of a recording from its identifiers, None if they are not valid.

    The texts are the ones the patterns of this module matched; the day must
    exist and the recording must not end before it starts.
    """
    if (parsed := parse_day(day)) is None or int(start) > int(end):
        return None
    return TapoKasaRecordingKey(
        entry_id=entry_id,
        device_id=device_id,
        day=parsed,
        start=int(start),
        end=int(end),
    )


def has_recordings(info: TapoKasaDeviceInfo) -> bool:
    """Tell whether a device records on its own memory card and plays it back."""
    return info.lensed and _PLAYBACK_COMPONENT in info.components


def has_thumbnail(recording: TapoKasaRecording) -> bool:
    """Tell whether the device keeps an image for a recording.

    Devices keep one for detection recordings only; a recording of unknown
    type is not asked for one, as a device stays silent until the time
    limit on a recording without image.
    """
    return recording.video_type not in {None, _CONTINUOUS_RECORDING}


def recording_in_progress(end: int, offset: float) -> bool:
    """Tell whether a recording that ends at a Unix time of its device may be written.

    The offset is the clock of the device minus the one of Home Assistant,
    in seconds, which the end is moved back by.
    """
    return end - offset > dt_util.utcnow().timestamp() - _RECORDING_MARGIN


@callback
def loaded_entry(hass: HomeAssistant, entry_id: str) -> TapoKasaConfigEntry | None:
    """Return a loaded config entry of the integration, None for any other entry."""
    entry: TapoKasaConfigEntry | None = hass.config_entries.async_get_entry(entry_id)
    return (
        entry
        if entry is not None
        and entry.domain == DOMAIN
        and entry.state is ConfigEntryState.LOADED
        else None
    )


@callback
def locate_device(
    hass: HomeAssistant, entry_id: str, device_id: str
) -> tuple[TapoKasaConfigEntry, TapoKasaCoordinator] | None:
    """Return the loaded config entry and the coordinator of a recording device.

    The device is named by its device registry id. None is returned for an
    entry that is not a loaded one of the integration, and for a device
    the entry does not hold or that keeps no recordings.
    """
    if (
        (entry := loaded_entry(hass, entry_id)) is None
        or (
            device := dr.async_get(hass).async_get(
                device_id,
                include_child_devices=False,
                include_composite_devices=False,
            )
        )
        is None
        or device.config_entry_id != entry_id
        or (
            coordinator := next(
                (
                    coordinator
                    for coordinator in entry.runtime_data.coordinators.values()
                    if (DOMAIN, coordinator.identifier) in device.identifiers
                ),
                None,
            )
        )
        is None
        or not has_recordings(coordinator.device.info)
    ):
        return None
    return entry, coordinator


def _cache_folder(hass: HomeAssistant, *path: str) -> Path:
    """Return a folder of the cache of the integration."""
    return Path(hass.config.cache_path(DOMAIN, *path))


async def async_remove_recordings(
    hass: HomeAssistant, entry: TapoKasaConfigEntry
) -> None:
    """Delete the converted recordings and thumbnails of a config entry."""
    await hass.async_add_executor_job(
        partial(shutil.rmtree, _cache_folder(hass, entry.entry_id), ignore_errors=True)
    )


def _use(path: Path) -> bool:
    """Mark a cached file as used now and tell whether it exists."""
    with suppress(FileNotFoundError):
        os.utime(path)
        return True
    return False


def _store(path: Path, data: bytes) -> None:
    """Write a file of the cache whole, so that no reader sees it partly written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".", delete=False) as file:
        file.write(data)
    Path(file.name).replace(path)


def _work_folder(folder: Path) -> Path:
    """Create a work folder for a conversion in the folder of a config entry.

    Its name starts with a dot, which keeps it apart from the cached files.
    """
    folder.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=".", dir=folder))


def _cache_items(root: Path) -> list[Path]:
    """Return the files and work folders of the config entries the cache holds."""
    try:
        return [
            item
            for folder in root.iterdir()
            if folder.is_dir(follow_symlinks=False)
            for item in folder.iterdir()
        ]
    except OSError:
        return []


def _clean(root: Path, keep: Path) -> None:
    """Delete what the cache holds beyond its age and size limits.

    Work folders and files unused for longer than the age limit are
    deleted, then the least recently used files until the cache fits its
    size, the file just stored excepted. A file that vanishes meanwhile is
    skipped.
    """
    limit = time.time() - _CACHE_MAX_AGE.total_seconds()
    kept: list[tuple[float, int, Path]] = []
    for item in _cache_items(root):
        with suppress(OSError):
            stat = item.stat(follow_symlinks=False)
            if item.is_dir(follow_symlinks=False):
                if stat.st_mtime < limit:
                    shutil.rmtree(item)
            elif stat.st_mtime < limit and item != keep:
                item.unlink()
            else:
                kept.append((stat.st_mtime, stat.st_size, item))
    total = sum(size for _, size, _ in kept)
    for _, size, item in sorted(kept):
        if total <= _CACHE_MAX_SIZE:
            break
        if item != keep:
            with suppress(OSError):
                item.unlink()
                total -= size


def _append(path: Path, data: bytes) -> None:
    """Append bytes to a file, created when missing."""
    with path.open("ab") as file:
        file.write(data)


class _Spool:
    """File filled from the event loop, by batches written in the executor."""

    def __init__(self, hass: HomeAssistant, path: Path) -> None:
        """Prepare the spool of a file that is created by its first batch."""
        self.hass = hass
        self.path = path
        self._buffer = bytearray()

    async def async_write(self, data: bytes) -> None:
        """Add bytes, written once a batch is complete."""
        self._buffer += data
        if len(self._buffer) >= _SPOOL_BATCH:
            await self.async_flush()

    async def async_flush(self) -> None:
        """Write the bytes not written yet."""
        if self._buffer:
            data = bytes(self._buffer)
            self._buffer.clear()
            await self.hass.async_add_executor_job(_append, self.path, data)


def _audio_rate(snapshot: TapoKasaSnapshot, codec: TapoKasaAudioCodec) -> int:
    """Return the rate of the G.711 audio a device records, in samples per second.

    The device gives the sampling rate of its microphone in kHz, as text; a
    rate that is missing or unknown here gives the usual rate of the codec.
    """
    return _SAMPLING_RATES.get(
        str(snapshot.get(catalog.AUDIO, "audio_config", "microphone", "sampling_rate")),
        _CODEC_RATES[codec],
    )


def _remux_command(
    binary: str, work: Path, audio: tuple[TapoKasaAudioCodec, int] | None
) -> list[str]:
    """Return the ffmpeg command that remuxes the recording of a work folder into MP4.

    The video is copied and the audio encoded in AAC: the G.711 audio
    extracted from the stream, given with its codec and rate, when there is
    some, otherwise any audio stream ffmpeg reads in the transport stream
    itself. Inputs are limited to local files, whatever the device put in
    the stream.
    """
    inputs = [
        "-protocol_whitelist",
        "file",
        "-f",
        "mpegts",
        "-i",
        str(work / _VIDEO_FILE),
    ]
    if audio is not None:
        inputs += [
            "-protocol_whitelist",
            "file",
            "-f",
            audio[0],
            "-ar",
            str(audio[1]),
            "-i",
            str(work / _AUDIO_FILE),
        ]
    return [
        binary,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        *inputs,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?" if audio is None else "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        "-y",
        str(work / _OUTPUT_FILE),
    ]


async def async_end_process(process: Process) -> None:
    """End a process that still runs, and wait for its exit.

    A process that exits by itself right before it is killed is not an
    error.
    """
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.kill()
    await process.wait()


async def _async_run(command: list[str]) -> str | None:
    """Run a command and return why it failed, None when it succeeded.

    A binary that cannot be started is a failure as well. Only the end of
    the error output is kept, read as it comes: a corrupt recording can make
    ffmpeg report an error for each frame. The process is stopped when it
    takes longer than a conversion may, and when the task that started it
    is cancelled.
    """
    try:
        process = await asyncio.create_subprocess_exec(
            *command, stdin=DEVNULL, stdout=DEVNULL, stderr=PIPE
        )
    except OSError as err:
        return f"cannot start ffmpeg: {err.strerror}"
    assert process.stderr is not None
    tail = b""
    try:
        async with asyncio.timeout(_CONVERSION_TIMEOUT):
            while chunk := await process.stderr.read(_ERROR_READ):
                tail = (tail + chunk)[-_ERROR_TAIL:]
            await process.wait()
    except TimeoutError:
        return f"no result within {_CONVERSION_TIMEOUT} s"
    finally:
        await async_end_process(process)
    return (
        f"exit code {process.returncode}: {tail.decode(errors='replace').strip()}"
        if process.returncode
        else None
    )


@contextmanager
def _failures(entry: TapoKasaConfigEntry, *, quiet: bool) -> Iterator[None]:
    """Turn a failure to read a device into an HTTP error, logged unless quiet.

    A failure of the client means the device could not serve the request; a
    Home Assistant error comes from the media service of a config entry
    that unloaded meanwhile.
    """
    try:
        yield
    except TapoKasaError as err:
        if not quiet:
            _LOGGER.warning("Could not read a recording of %s: %s", entry.title, err)
        raise web.HTTPBadGateway from err
    except HomeAssistantError as err:
        raise web.HTTPServiceUnavailable from err


async def _async_wait(job: asyncio.Task[None]) -> None:
    """Wait for the production of a file, 503 when its config entry unloads meanwhile.

    A request that is cancelled cancels the production, whose task ends on
    its own, still owned by the config entry.
    """
    try:
        await asyncio.wait((job,))
    finally:
        job.cancel()
    if job.cancelled():
        raise web.HTTPServiceUnavailable
    job.result()


@dataclass(slots=True, kw_only=True)
class _DeviceState:
    """Turns of one device for its media service, and the listing it searched last."""

    # Held while the memory card of the device is read.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Recordings and listings waiting for the device, which thumbnails give
    # way to.
    urgent: int = 0
    # Day the device searched last, None when unknown, with its recordings
    # by their Unix times and the monotonic time of the search.
    day: date | None = None
    listing: dict[tuple[int, int], TapoKasaRecording] = field(default_factory=dict)
    listed_at: float = 0.0
    # Clock of the device minus the one of Home Assistant, in seconds, None
    # before it was measured, with the monotonic time of the measure.
    offset: float | None = None
    offset_at: float = 0.0


class TapoKasaRecordingView(HomeAssistantView):
    """Serve the recordings of the memory cards and their thumbnails.

    The view also lists the days and the recordings of a device for the
    media source, in turn with the requests it serves.
    """

    requires_auth = True
    url = (
        f"/api/{DOMAIN}/recordings/{{entry_id:{ENTRY_ID_PATTERN}}}"
        f"/{{device_id:{DEVICE_ID_PATTERN}}}/{{day:{DAY_PATTERN}}}"
        f"/{{start:{TIME_PATTERN}}}/{{end:{TIME_PATTERN}}}"
        f".{{extension:{'|'.join(TapoKasaRecordingFormat)}}}"
    )
    name = f"api:{DOMAIN}:recordings"

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the view, without any request waiting."""
        self.hass = hass
        # (entry id, device id) -> turns and listing of the device.
        self._devices: defaultdict[tuple[str, str], _DeviceState] = defaultdict(
            _DeviceState
        )
        # Entries whose device clock could not be read, which was logged.
        self._offsetless: set[str] = set()

    async def get(
        self,
        request: web.Request,
        entry_id: str,
        device_id: str,
        day: str,
        start: str,
        end: str,
        extension: str,
    ) -> web.FileResponse:
        """Serve the MP4 file or the thumbnail of a recording.

        Unknown identifiers give 404 Not Found, a recording that may still
        be written and is not cached 409 Conflict, a device that fails 502
        Bad Gateway, a thumbnail asked while a recording or a listing waits
        for the device, or a config entry that unloads meanwhile, 503
        Service Unavailable, and a failed conversion 500 Internal Server
        Error.
        """
        if (key := recording_key(entry_id, device_id, day, start, end)) is None or (
            located := locate_device(self.hass, entry_id, device_id)
        ) is None:
            raise web.HTTPNotFound
        kind = TapoKasaRecordingFormat(extension)
        path = (
            _cache_folder(self.hass, key.entry_id)
            / f"{key.device_id}-{key.start}-{key.end}.{kind}"
        )
        if not await self.hass.async_add_executor_job(_use, path):
            if kind is TapoKasaRecordingFormat.VIDEO and await self.async_in_progress(
                *located, key.end
            ):
                raise web.HTTPConflict
            await _async_wait(
                located[0].async_create_background_task(
                    self.hass,
                    self._async_produce(*located, key, kind, path),
                    f"{DOMAIN} recording {kind}",
                )
            )
        return web.FileResponse(path, headers={hdrs.CONTENT_TYPE: kind.content_type})

    async def async_in_progress(
        self, entry: TapoKasaConfigEntry, coordinator: TapoKasaCoordinator, end: int
    ) -> bool:
        """Tell whether a recording of a device that ends at a Unix time may be written.

        The end is read on the clock of the device, moved to the clock of
        Home Assistant by the offset of the device clock.
        """
        return recording_in_progress(end, await self._async_offset(entry, coordinator))

    async def _async_offset(
        self, entry: TapoKasaConfigEntry, coordinator: TapoKasaCoordinator
    ) -> float:
        """Return the clock of a device minus the one of Home Assistant, in seconds.

        The offset measured last stands for a few minutes, after which the
        device clock is read again, at once. A device whose clock cannot be
        read is given none, which is logged once for its entry.
        """
        state = self._devices[entry.entry_id, coordinator.device.info.device_id]
        if (
            state.offset is not None
            and time.monotonic() - state.offset_at < _OFFSET_LIFETIME
        ):
            return state.offset
        try:
            await coordinator.device.async_read_now(catalog.CLOCK)
        except TapoKasaError as err:
            return self._no_offset(entry, err)
        if (
            seconds := unix_seconds(
                coordinator.device.snapshot.get(catalog.CLOCK, *catalog.CLOCK_SECONDS)
            )
        ) is None:
            return self._no_offset(entry, "no time in its answer")
        state.offset_at = time.monotonic()
        state.offset = seconds - dt_util.utcnow().timestamp()
        return state.offset

    def _no_offset(self, entry: TapoKasaConfigEntry, reason: object) -> float:
        """Return the offset of a device clock that could not be read, logged once."""
        if entry.entry_id not in self._offsetless:
            self._offsetless.add(entry.entry_id)
            _LOGGER.debug(
                "Clock of %s not read (%s), its recordings are judged by the clock"
                " of Home Assistant",
                entry.title,
                reason,
            )
        return 0.0

    async def async_days(
        self, entry: TapoKasaConfigEntry, coordinator: TapoKasaCoordinator
    ) -> tuple[date, ...]:
        """Return the days that have recordings on the memory card of a device.

        The days are those of the device up to its own today, the oldest
        first. Client errors are raised as they are, and the translated
        HomeAssistantError of a media service closed meanwhile as well.
        """
        async with self._async_device(entry, coordinator, urgent=True) as (_, media):
            return await media.recordings.async_days(
                _FIRST_DAY, dt_util.now(media.recordings.time_zone).date()
            )

    async def async_recordings(
        self, entry: TapoKasaConfigEntry, coordinator: TapoKasaCoordinator, day: date
    ) -> tuple[TapoKasaRecording, ...]:
        """Return the recordings of a day of a device, in the order of their start.

        The search also selects the day on the device, and its listing
        serves the thumbnails asked for shortly after. Errors are raised as
        by async_days.
        """
        async with self._async_device(entry, coordinator, urgent=True) as (
            state,
            media,
        ):
            return tuple((await self._async_search(state, media, day)).values())

    @asynccontextmanager
    async def _async_device(
        self,
        entry: TapoKasaConfigEntry,
        coordinator: TapoKasaCoordinator,
        *,
        urgent: bool,
    ) -> AsyncIterator[tuple[_DeviceState, TapoKasaDeviceMedia]]:
        """Wait for the turn of a device and yield its state and media service.

        A request that is not urgent is refused with 503 when its turn
        comes while an urgent one waits. The media service of the entry is
        taken before the wait, while the entry is known to be loaded: once
        the entry unloaded, it raises a translated HomeAssistantError
        instead of opening a session.
        """
        state = self._devices[entry.entry_id, coordinator.device.info.device_id]
        media = entry.runtime_data.media
        state.urgent += urgent
        try:
            async with state.lock:
                if state.urgent and not urgent:
                    raise web.HTTPServiceUnavailable
                yield state, await media.async_get(entry, coordinator)
        finally:
            state.urgent -= urgent

    @staticmethod
    async def _async_search(
        state: _DeviceState, media: TapoKasaDeviceMedia, day: date
    ) -> dict[tuple[int, int], TapoKasaRecording]:
        """Search a day on the device and keep its listing as the one searched last.

        The day the device has selected is unknown while the search runs,
        and stays so when it fails.
        """
        state.day = None
        state.listing = {
            recording.span: recording
            for recording in await media.recordings.async_recordings(day)
        }
        state.day, state.listed_at = day, time.monotonic()
        return state.listing

    async def _async_listed(
        self,
        state: _DeviceState,
        media: TapoKasaDeviceMedia,
        key: TapoKasaRecordingKey,
        *,
        reuse: bool,
    ) -> TapoKasaRecording:
        """Return the recording of a key as the device lists it, 404 when it does not.

        The listing of the day searched last is reused, when allowed and
        recent enough; otherwise the day is searched, which also selects it
        on the device, as a device sends nothing of a day it was not asked
        about.
        """
        listing = (
            state.listing
            if reuse
            and state.day == key.day
            and time.monotonic() - state.listed_at < _LISTING_LIFETIME
            else await self._async_search(state, media, key.day)
        )
        if (recording := listing.get(key.span)) is None:
            raise web.HTTPNotFound
        return recording

    async def _async_produce(
        self,
        entry: TapoKasaConfigEntry,
        coordinator: TapoKasaCoordinator,
        key: TapoKasaRecordingKey,
        kind: TapoKasaRecordingFormat,
        path: Path,
    ) -> None:
        """Produce the cached file of a recording, unless a request did meanwhile.

        The recording must be one the device lists for its day. A recording
        searches its day again; a thumbnail reuses a recent listing and
        gives way to the recordings and listings that wait for the device.
        """
        video = kind is TapoKasaRecordingFormat.VIDEO
        with _failures(entry, quiet=not video):
            async with self._async_device(entry, coordinator, urgent=video) as (
                state,
                media,
            ):
                if await self.hass.async_add_executor_job(_use, path):
                    return
                recording = await self._async_listed(state, media, key, reuse=not video)
                await (
                    self._async_convert(entry, coordinator, media, key, path)
                    if video
                    else self._async_capture(media, recording, path)
                )
        await self.hass.async_add_executor_job(_clean, _cache_folder(self.hass), path)

    async def _async_capture(
        self, media: TapoKasaDeviceMedia, recording: TapoKasaRecording, path: Path
    ) -> None:
        """Store the image the device keeps for a recording, 404 when it has none."""
        if (
            not has_thumbnail(recording)
            or (
                image := await media.session.async_thumbnail(
                    recording.span[0], user_id=await media.recordings.async_user_id()
                )
            )
            is None
        ):
            raise web.HTTPNotFound
        await self.hass.async_add_executor_job(_store, path, image)

    async def _async_convert(
        self,
        entry: TapoKasaConfigEntry,
        coordinator: TapoKasaCoordinator,
        media: TapoKasaDeviceMedia,
        key: TapoKasaRecordingKey,
        path: Path,
    ) -> None:
        """Download a recording, remux it and store the MP4 file.

        A device that sends nothing, or more than any recording holds,
        raises TapoKasaResponseError. The work folder is deleted whatever
        happens.
        """
        work = await self.hass.async_add_executor_job(_work_folder, path.parent)
        try:
            video = _Spool(self.hass, work / _VIDEO_FILE)
            audio = _Spool(self.hass, work / _AUDIO_FILE)
            extractor = TapoKasaAudioExtractor()
            codec: TapoKasaAudioCodec | None = None
            size = 0
            async with aclosing(
                media.session.async_download(
                    *key.span, user_id=await media.recordings.async_user_id()
                )
            ) as stream:
                async for data in stream:
                    if (size := size + len(data)) > _MAX_DOWNLOAD:
                        raise TapoKasaResponseError
                    await video.async_write(data)
                    for chunk in extractor.feed(data):
                        codec = codec or chunk.codec
                        await audio.async_write(chunk.data)
            if not size:
                raise TapoKasaResponseError
            await video.async_flush()
            await audio.async_flush()
            if (
                failure := await _async_run(
                    _remux_command(
                        get_ffmpeg_manager(self.hass).binary,
                        work,
                        None
                        if codec is None
                        else (codec, _audio_rate(coordinator.data, codec)),
                    )
                )
            ) is not None:
                _LOGGER.warning(
                    "Could not convert a recording of %s: %s", entry.title, failure
                )
                raise web.HTTPInternalServerError
            await self.hass.async_add_executor_job((work / _OUTPUT_FILE).replace, path)
        finally:
            await self.hass.async_add_executor_job(
                partial(shutil.rmtree, work, ignore_errors=True)
            )
