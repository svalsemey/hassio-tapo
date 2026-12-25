"""Tests of the media player platform of the Tapo / Kasa integration."""

import asyncio
from collections.abc import AsyncGenerator, Iterator
import logging
from typing import Any, Final
from unittest.mock import AsyncMock, patch

from custom_components.tapo_kasa import entity, media_player
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaAudioExtractor,
    media as client_media,
)
from custom_components.tapo_kasa.const import DOMAIN
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.media_player import (
    ATTR_INPUT_SOURCE,
    ATTR_INPUT_SOURCE_LIST,
    ATTR_MEDIA_ANNOUNCE,
    ATTR_MEDIA_CONTENT_ID,
    ATTR_MEDIA_CONTENT_TYPE,
    ATTR_MEDIA_ENQUEUE,
    ATTR_MEDIA_REPEAT,
    ATTR_MEDIA_TITLE,
    ATTR_MEDIA_VOLUME_LEVEL,
    DOMAIN as MEDIA_PLAYER_DOMAIN,
    SERVICE_BROWSE_MEDIA,
    SERVICE_MEDIA_NEXT_TRACK,
    SERVICE_MEDIA_PAUSE,
    SERVICE_MEDIA_PLAY,
    SERVICE_MEDIA_PREVIOUS_TRACK,
    SERVICE_MEDIA_STOP,
    SERVICE_PLAY_MEDIA,
    SERVICE_REPEAT_SET,
    SERVICE_SELECT_SOURCE,
    SERVICE_VOLUME_SET,
    SERVICE_VOLUME_UP,
    BrowseMedia,
    MediaClass,
    MediaPlayerEnqueue,
    MediaPlayerState,
    MediaType,
    RepeatMode,
)
from homeassistant.components.media_source import PlayMedia
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    MAX_LENGTH_STATE_STATE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .conftest import (
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    INTEGRATION_LOGGER,
    REFUSED,
    advance,
    fixtures_to_set_up,
    flow_sources,
    setup_integration,
)
from .fake_device import LENSED_FIXTURES, FakeCall, FakeDevice
from .platform_layers import assert_state_follows_device
from .wire_media import MediaAction, MediaConnection, MediaScript, MediaWire

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Speaker and music player of the camera reached directly.
SPEAKER: Final = "media_player.living_room_camera_speaker"
MUSIC: Final = "media_player.living_room_camera_music_player"

# Message by which the music player tells that it offers only part of the
# tracks of the camera.
TRACKS_CUT: Final = (
    "Options of music_player of Living room camera cut, the device sends too many"
    " or too long ones"
)

# Speaker of the camera paired with the hub.
CHILD_SPEAKER: Final = "media_player.garden_camera_speaker"

# Fixtures of the devices without a lens, which have no speaker.
WITHOUT_ENTITIES: Final = frozenset(fixtures_to_set_up()).difference(LENSED_FIXTURES)

# Address of an audio file served by a host of the documentation network.
MEDIA_URL: Final = "http://192.0.2.80/clip.mp3"

# Internal address of Home Assistant, to which a relative media address is
# made absolute.
INTERNAL_URL: Final = "http://192.0.2.10:8123"

# Audio ffmpeg writes in the tests: a few frames of A-law.
AUDIO: Final = bytes(range(64)) * 25

# Lead-in of silence of the tests, one frame long instead of a second.
LEAD_IN: Final = b"\xd5" * 320

# Error codes of a media service busy with too many requests and of a
# speaker busy with another client, and a code of no known reason.
MEDIA_BUSY: Final = -52405
SPEAKER_BUSY: Final = -52407
UNKNOWN_REFUSAL: Final = -52499

# Start of the warning of a playback that failed after the device accepted it.
STOPPED: Final = "Living room camera stopped playing on its speaker"

# Warning of a playback whose media ffmpeg could not convert.
UNREADABLE: Final = "FFmpeg could not convert the media for the speaker"

# Music settings of the camera of the fixture, as it reports them.
MUSIC_CONFIG: Final = {"play_state": "Pause", "songindex": 1, "volume": 40}


class FakeFfmpeg:
    """ffmpeg process that writes fixed audio, then exits with a fixed code.

    An endless process writes its audio and keeps running until it is
    killed.
    """

    def __init__(self, audio: bytes = AUDIO, *, code: int = 0, endless: bool = False):
        """Prepare the output of the process."""
        self.stdout = asyncio.StreamReader()
        self.stdout.feed_data(audio)
        if not endless:
            self.stdout.feed_eof()
        self.returncode: int | None = None
        self.killed = False
        self._code = code
        self._exit = asyncio.Event()
        if not endless:
            self._exit.set()
        # Cleared by a test to hold the end of the process after its exit.
        self.reaped = asyncio.Event()
        self.reaped.set()

    async def wait(self) -> int:
        """Wait for the exit of the process and return its code."""
        await self._exit.wait()
        await self.reaped.wait()
        self.returncode = -9 if self.killed else self._code
        return self.returncode

    def kill(self) -> None:
        """Kill the process."""
        self.killed = True
        self.stdout.feed_eof()
        self._exit.set()


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the media player platform."""
    return [Platform.MEDIA_PLAYER]


@pytest.fixture(name="media_wire")
def media_wire_fixture(
    media_wire: MediaWire, monkeypatch: pytest.MonkeyPatch
) -> MediaWire:
    """Return the media service of the simulated device, answering in memory.

    The lead-in of silence is one frame long and the device is not given
    time to play the end of the audio, so that a playback lasts a few
    frames of real time.
    """
    monkeypatch.setattr(client_media, "_TALK_DRAIN", 0)
    monkeypatch.setattr(media_player, "_LEAD_IN", LEAD_IN)
    return media_wire


@pytest.fixture(name="spawn")
async def spawn_fixture() -> AsyncGenerator[AsyncMock]:
    """Replace the start of ffmpeg, which writes AUDIO unless a test says otherwise."""
    with patch.object(
        media_player.asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=FakeFfmpeg()),
    ) as spawn:
        yield spawn


async def _call(hass: HomeAssistant, service: str, entity_id: str, **data: Any) -> None:
    """Call a media player action on an entity."""
    await hass.services.async_call(
        MEDIA_PLAYER_DOMAIN,
        service,
        {ATTR_ENTITY_ID: entity_id, **data},
        blocking=True,
    )


async def _play(
    hass: HomeAssistant,
    media_id: str = MEDIA_URL,
    entity_id: str = SPEAKER,
    **data: Any,
) -> None:
    """Play media on a speaker."""
    await _call(
        hass,
        SERVICE_PLAY_MEDIA,
        entity_id,
        **{ATTR_MEDIA_CONTENT_TYPE: MediaType.MUSIC, ATTR_MEDIA_CONTENT_ID: media_id},
        **data,
    )


def _state(hass: HomeAssistant, entity_id: str = SPEAKER) -> str:
    """Return the state of an entity."""
    assert (state := hass.states.get(entity_id)) is not None
    return state.state


def _attributes(hass: HomeAssistant, entity_id: str = MUSIC) -> dict[str, Any]:
    """Return the attributes of an entity."""
    assert (state := hass.states.get(entity_id)) is not None
    return dict(state.attributes)


def _played(connection: MediaConnection) -> bytes:
    """Return the audio the device received on its speaker."""
    return b"".join(
        chunk.data
        for chunk in TapoKasaAudioExtractor().feed(
            b"".join(part.body for part in connection.speaker)
        )
    )


def _refused_talk(code: int) -> MediaScript:
    """Return a script that refuses the speaker with a code."""
    return lambda connection, request: [connection.response(request, code=code)]


def _silent_talk(connection: MediaConnection, request: JsonObject) -> list[MediaAction]:
    """Leave a speaker request unanswered for an hour."""
    return [3600.0]


def _music_follows_writes(device: FakeDevice) -> None:
    """Make a device report the music state and track it was last given."""

    def store(params: JsonObject) -> int:
        """Accept the play state and report it from now on."""
        order = params["music"]["set_music_play_state"]
        device.set(
            "getMusicConfig",
            MUSIC_CONFIG
            | {
                "play_state": "Playing" if order["state"] == 1 else "Pause",
                "songindex": order.get("songindex", MUSIC_CONFIG["songindex"]),
            },
        )
        return 0

    device.set("setMusicState", store)


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up(LENSED_FIXTURES))
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the speakers of cameras and doorbells, and the music of a camera."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize("fixture_name", sorted(WITHOUT_ENTITIES))
async def test_no_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that a chime, or a hub without a camera paired, has no speaker, enabled or not."""
    assert init_integration.state is ConfigEntryState.LOADED
    assert not er.async_entries_for_config_entry(
        entity_registry, init_integration.entry_id
    )
    assert not hass.states.async_entity_ids(MEDIA_PLAYER_DOMAIN)


@pytest.mark.usefixtures("init_integration")
async def test_play_media(
    hass: HomeAssistant, media_wire: MediaWire, spawn: AsyncMock
) -> None:
    """Test that audio converted by ffmpeg plays on the talk channel of the device.

    ffmpeg reads the address itself, limited to network protocols, and
    writes raw 8 kHz mono A-law, which reaches the speaker after the
    lead-in of silence.
    """
    await _play(hass, **{ATTR_MEDIA_ANNOUNCE: True})

    assert _state(hass) == MediaPlayerState.PLAYING
    await hass.async_block_till_done(wait_background_tasks=True)
    await media_wire.settle()

    assert _state(hass) == MediaPlayerState.IDLE
    assert spawn.call_args.args == (
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "quiet",
        "-protocol_whitelist",
        "http,https,tcp,tls,crypto",
        "-rw_timeout",
        "10000000",
        "-i",
        MEDIA_URL,
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        "8000",
        "-c:a",
        "pcm_alaw",
        "-f",
        "alaw",
        "pipe:1",
    )
    assert spawn.call_args.kwargs == {
        "stdin": asyncio.subprocess.DEVNULL,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.DEVNULL,
    }
    connection = media_wire.last
    assert [request["params"] for request in connection.requests] == [
        {"talk": {"mode": "aec"}, "method": "get"}
    ]
    assert _played(connection) == LEAD_IN + AUDIO
    assert connection.closed
    assert spawn.return_value.returncode == 0
    assert not spawn.return_value.killed


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("init_integration", "spawn")
async def test_play_media_on_hub_camera(
    hass: HomeAssistant, media_wire: MediaWire
) -> None:
    """Test that a camera paired with a hub plays through the hub."""
    await _play(hass, entity_id=CHILD_SPEAKER)
    await hass.async_block_till_done(wait_background_tasks=True)
    await media_wire.settle()

    assert f"deviceId={HUB_CAMERA_ID}" in media_wire.last.lines[0]
    assert _played(media_wire.last) == LEAD_IN + AUDIO


@pytest.mark.usefixtures("init_integration", "media_wire")
async def test_play_media_source(hass: HomeAssistant, spawn: AsyncMock) -> None:
    """Test that a media source item is resolved and its local address signed."""
    hass.config.internal_url = INTERNAL_URL
    with patch(
        "homeassistant.components.media_source.async_resolve_media",
        return_value=PlayMedia("/media/local/clip.mp3", "audio/mpeg"),
    ) as resolve:
        await _play(hass, "media-source://media_source/local/clip.mp3")
        await hass.async_block_till_done(wait_background_tasks=True)

    assert resolve.call_args.args == (
        hass,
        "media-source://media_source/local/clip.mp3",
        SPEAKER,
    )
    url = spawn.call_args.args[spawn.call_args.args.index("-i") + 1]
    assert url.startswith(f"{INTERNAL_URL}/media/local/clip.mp3?authSig=")


@pytest.mark.parametrize(
    "media_id",
    [
        "file:///config/secrets.yaml",
        "rtsp://192.0.2.80/stream",
        "-version",
        "",
        "http:///clip.mp3",
        "http://[192.0.2.80/clip.mp3",
        "http://192.0.2.80:99999/clip.mp3",
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_play_media_refuses_other_addresses(
    hass: HomeAssistant, spawn: AsyncMock, media_id: str
) -> None:
    """Test that only addresses of a host served over HTTP reach ffmpeg."""
    with pytest.raises(ServiceValidationError) as raised:
        await _play(hass, media_id)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "media_player_unsupported_url"
    assert not spawn.called
    assert _state(hass) == MediaPlayerState.IDLE


@pytest.mark.parametrize("enqueue", [MediaPlayerEnqueue.ADD, MediaPlayerEnqueue.NEXT])
@pytest.mark.usefixtures("init_integration")
async def test_play_media_cannot_queue(
    hass: HomeAssistant, spawn: AsyncMock, enqueue: MediaPlayerEnqueue
) -> None:
    """Test that media cannot be queued after the audio playing."""
    with pytest.raises(ServiceValidationError) as raised:
        await _play(hass, **{ATTR_MEDIA_ENQUEUE: enqueue})

    assert raised.value.translation_key == "media_player_enqueue"
    assert not spawn.called


@pytest.mark.usefixtures("init_integration")
async def test_play_media_replaces_playback(
    hass: HomeAssistant, media_wire: MediaWire, spawn: AsyncMock
) -> None:
    """Test that new media ends the audio still playing, and its ffmpeg."""
    first = spawn.return_value = FakeFfmpeg(endless=True)
    await _play(hass)
    await media_wire.settle()
    second = spawn.return_value = FakeFfmpeg()
    await _play(hass, **{ATTR_MEDIA_ENQUEUE: MediaPlayerEnqueue.REPLACE})

    assert first.killed
    assert _state(hass) == MediaPlayerState.PLAYING
    await hass.async_block_till_done(wait_background_tasks=True)
    await media_wire.settle()

    assert spawn.call_count == 2
    assert not second.killed
    assert [connection.closed for connection in media_wire.connections] == [
        True,
        True,
    ]
    assert _played(media_wire.last) == LEAD_IN + AUDIO
    assert _state(hass) == MediaPlayerState.IDLE


@pytest.mark.usefixtures("init_integration")
async def test_media_stop(
    hass: HomeAssistant, media_wire: MediaWire, spawn: AsyncMock
) -> None:
    """Test that stop ends the audio playing, its ffmpeg and its connection."""
    process = spawn.return_value = FakeFfmpeg(endless=True)
    await _play(hass)
    await media_wire.settle()

    await _call(hass, SERVICE_MEDIA_STOP, SPEAKER)

    assert process.killed
    assert _state(hass) == MediaPlayerState.IDLE
    await media_wire.settle()
    assert media_wire.last.closed

    await _call(hass, SERVICE_MEDIA_STOP, SPEAKER)
    assert _state(hass) == MediaPlayerState.IDLE


async def test_unload_stops_playback(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    media_wire: MediaWire,
    spawn: AsyncMock,
) -> None:
    """Test that the unload of the entry ends the audio playing and its ffmpeg."""
    process = spawn.return_value = FakeFfmpeg(endless=True)
    await _play(hass)
    await media_wire.settle()

    await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()

    assert process.killed
    await media_wire.settle()
    assert media_wire.last.closed


async def test_disable_stops_playback(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    media_wire: MediaWire,
    spawn: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that disabling the speaker ends the audio playing, without a state written."""
    process = spawn.return_value = FakeFfmpeg(endless=True)
    await _play(hass)
    await media_wire.settle()

    entity_registry.async_update_entity(
        SPEAKER, disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()

    assert process.killed
    assert hass.states.get(SPEAKER) is None
    assert "incorrectly being triggered" not in caplog.text
    await media_wire.settle()
    assert media_wire.last.closed
    await hass.config_entries.async_unload(init_integration.entry_id)


async def test_disable_while_stopping(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    media_wire: MediaWire,
    spawn: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a speaker disabled while its playback stops writes no state."""
    process = spawn.return_value = FakeFfmpeg(endless=True)
    await _play(hass)
    await media_wire.settle()
    process.reaped.clear()

    stop = hass.async_create_task(_call(hass, SERVICE_MEDIA_STOP, SPEAKER))
    await media_wire.settle()
    assert process.killed
    entity_registry.async_update_entity(
        SPEAKER, disabled_by=er.RegistryEntryDisabler.USER
    )
    await media_wire.settle()
    process.reaped.set()
    await stop

    assert hass.states.get(SPEAKER) is None
    assert "incorrectly being triggered" not in caplog.text
    await hass.config_entries.async_unload(init_integration.entry_id)


async def test_removed_while_starting(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    media_wire: MediaWire,
    spawn: AsyncMock,
) -> None:
    """Test that a speaker removed while its playback starts ends its ffmpeg."""
    process = FakeFfmpeg(endless=True)

    async def start(*_args: Any, **_kwargs: Any) -> FakeFfmpeg:
        """Unload the entry while ffmpeg starts."""
        await hass.config_entries.async_unload(init_integration.entry_id)
        return process

    spawn.side_effect = start

    with pytest.raises(HomeAssistantError) as raised:
        await _play(hass)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "media_player_removed"
    assert process.killed
    assert process.returncode is not None
    assert not media_wire.connections


@pytest.mark.parametrize(
    ("audio", "code"),
    [(b"", 1), (b"", 0), (AUDIO, 1)],
    ids=["failure", "no_audio", "failure_after_audio"],
)
@pytest.mark.usefixtures("init_integration", "media_wire")
async def test_unreadable_media(
    hass: HomeAssistant,
    spawn: AsyncMock,
    caplog: pytest.LogCaptureFixture,
    audio: bytes,
    code: int,
) -> None:
    """Test that media ffmpeg cannot convert ends the playback with a warning."""
    process = spawn.return_value = FakeFfmpeg(audio, code=code)
    await _play(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _state(hass) == MediaPlayerState.IDLE
    assert [
        (record.levelno, record.message)
        for record in caplog.records
        if record.name == media_player.__name__
    ] == [
        (
            logging.WARNING,
            f"Living room camera stopped playing on its speaker: {UNREADABLE}",
        )
    ]
    assert not any(
        MEDIA_URL in record.getMessage()
        for record in caplog.records
        if record.name.startswith(INTEGRATION_LOGGER)
    )
    assert process.returncode is not None


@pytest.mark.parametrize("code", [MEDIA_BUSY, SPEAKER_BUSY])
@pytest.mark.usefixtures("init_integration")
async def test_talk_busy(
    hass: HomeAssistant,
    media_wire: MediaWire,
    spawn: AsyncMock,
    caplog: pytest.LogCaptureFixture,
    code: int,
) -> None:
    """Test that a device busy with other streams refuses the playback at once.

    The action raises the translated error of a busy device, the speaker is
    idle and ffmpeg is ended, without a warning in the log.
    """
    media_wire.scripts["talk"] = _refused_talk(code)

    with pytest.raises(HomeAssistantError) as raised:
        await _play(hass)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "media_player_busy"
    assert _state(hass) == MediaPlayerState.IDLE
    assert spawn.return_value.killed
    assert STOPPED not in caplog.text
    await media_wire.settle()
    assert media_wire.last.closed


@pytest.mark.usefixtures("init_integration")
async def test_talk_refused(
    hass: HomeAssistant, media_wire: MediaWire, spawn: AsyncMock
) -> None:
    """Test that a playback refused for another reason raises the code and the method."""
    media_wire.scripts["talk"] = _refused_talk(UNKNOWN_REFUSAL)

    with pytest.raises(HomeAssistantError) as raised:
        await _play(hass)

    assert raised.value.translation_key == "method_refused"
    assert raised.value.translation_placeholders == {
        "method": "talk",
        "code": str(UNKNOWN_REFUSAL),
    }
    assert _state(hass) == MediaPlayerState.IDLE
    assert spawn.return_value.killed


@pytest.mark.usefixtures("init_integration")
async def test_talk_interrupted(
    hass: HomeAssistant,
    media_wire: MediaWire,
    spawn: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a playback the device ends after accepting it is logged only."""

    def script(
        connection: MediaConnection, request: JsonObject
    ) -> Iterator[MediaAction]:
        """Accept the speaker request, then close the connection."""
        yield connection.response(request)
        yield 0.05
        yield None

    process = spawn.return_value = FakeFfmpeg(endless=True)
    media_wire.scripts["talk"] = script
    await _play(hass)

    assert _state(hass) == MediaPlayerState.PLAYING
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _state(hass) == MediaPlayerState.IDLE
    assert f"{STOPPED}: Connection to the device failed" in caplog.text
    assert process.killed


async def test_unload_while_starting(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    media_wire: MediaWire,
    spawn: AsyncMock,
) -> None:
    """Test that a playback ended before the device accepted it returns quietly."""
    process = spawn.return_value = FakeFfmpeg(endless=True)
    media_wire.scripts["talk"] = _silent_talk
    play = hass.async_create_task(_play(hass))
    async with asyncio.timeout(5):
        while not media_wire.connections or not media_wire.last.requests:
            await asyncio.sleep(0.01)

    await hass.config_entries.async_unload(init_integration.entry_id)
    await play

    assert process.killed
    await media_wire.settle()
    assert media_wire.last.closed


@pytest.mark.usefixtures("spawn")
async def test_talk_credentials_refused(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
    wires: list[object],
) -> None:
    """Test that a refused password raises a translated error only.

    The media service answers apart from the connection the reauthentication
    checks, so that no reauthentication starts. Its wire fake joins those of
    the test, so that the log hunt covers its nonces, digests and password.
    """
    async with MediaWire(password="another password") as media_wire:
        wires.append(media_wire)
        with pytest.raises(HomeAssistantError) as raised:
            await _play(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert raised.value.translation_key == "invalid_auth"
    assert _state(hass) == MediaPlayerState.IDLE
    assert not flow_sources(hass)
    assert STOPPED not in caplog.text
    assert init_integration.state is ConfigEntryState.LOADED


@pytest.mark.usefixtures("spawn")
async def test_talk_without_account(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    media_wire: MediaWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test a device that announces its media without an account.

    Its encrypted messages are keyed with the secret the firmware shares,
    which the client derives: the audio plays to its end, without a warning,
    a reload or a reauthentication.
    """

    def script(
        connection: MediaConnection, request: JsonObject
    ) -> Iterator[MediaAction]:
        """Accept the speaker request, then send an encrypted message."""
        yield connection.response(request)
        yield connection.message({"type": "notification"}, encrypt=True)

    media_wire.key_user = "none"
    media_wire.scripts["talk"] = script
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await _play(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    await media_wire.settle()

    assert _state(hass) == MediaPlayerState.IDLE
    assert _played(media_wire.last) == LEAD_IN + AUDIO
    assert STOPPED not in caplog.text
    assert init_integration.state is ConfigEntryState.LOADED
    reload.assert_not_called()
    assert not flow_sources(hass)


@pytest.mark.usefixtures("init_integration")
async def test_ffmpeg_does_not_start(hass: HomeAssistant, spawn: AsyncMock) -> None:
    """Test that an ffmpeg that cannot be started raises a translated error."""
    spawn.side_effect = FileNotFoundError

    with pytest.raises(HomeAssistantError) as raised:
        await _play(hass)

    assert raised.value.translation_key == "media_player_ffmpeg_failed"
    assert _state(hass) == MediaPlayerState.IDLE


async def test_play_media_after_close(
    hass: HomeAssistant, init_integration: MockConfigEntry, spawn: AsyncMock
) -> None:
    """Test that the speaker refuses to play once the media service is closed."""
    await init_integration.runtime_data.media.async_close()

    with pytest.raises(HomeAssistantError) as raised:
        await _play(hass)

    assert raised.value.translation_key == "media_closed"
    assert not spawn.called


async def test_lead_in() -> None:
    """Test that the first audio comes after a second of silence, and only the first."""
    audio = bytes(range(256)) * 20
    started: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
    chunks = [
        chunk async for chunk in media_player._async_audio(FakeFfmpeg(audio), started)
    ]

    assert chunks == [b"\xd5" * 8000 + audio[:4000], audio[4000:]]
    assert started.result() is None


@pytest.mark.usefixtures("init_integration")
async def test_browse_media(hass: HomeAssistant) -> None:
    """Test that browsing offers the audio of the media sources only."""
    audio, video = (
        BrowseMedia(
            media_class=MediaClass.MUSIC,
            media_content_id=f"media-source://media_source/local/{name}",
            media_content_type=content_type,
            title=name,
            can_play=True,
            can_expand=False,
        )
        for name, content_type in (
            ("clip.mp3", "audio/mpeg"),
            ("clip.mp4", "video/mp4"),
        )
    )
    with patch(
        "homeassistant.components.media_source.async_browse_media",
        return_value=audio,
    ) as browse:
        result = await hass.services.async_call(
            MEDIA_PLAYER_DOMAIN,
            SERVICE_BROWSE_MEDIA,
            {ATTR_ENTITY_ID: SPEAKER},
            blocking=True,
            return_response=True,
        )

    assert result == {SPEAKER: audio}
    content_filter = browse.call_args.kwargs["content_filter"]
    assert (content_filter(audio), content_filter(video)) == (True, False)


@pytest.mark.parametrize(
    ("service", "data", "volume"),
    [
        (SERVICE_VOLUME_SET, {ATTR_MEDIA_VOLUME_LEVEL: 0.4}, 40),
        (SERVICE_VOLUME_UP, {}, 80),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_speaker_volume(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    service: str,
    data: dict[str, Any],
    volume: int,
) -> None:
    """Test that the volume of the speaker writes the speaker volume of the device."""
    assert _attributes(hass, SPEAKER)[ATTR_MEDIA_VOLUME_LEVEL] == 0.7

    await _call(hass, service, SPEAKER, **data)

    assert fake_device.requests("setSpeakerVolume") == [
        FakeCall("setSpeakerVolume", {"audio_config": {"speaker": {"volume": volume}}})
    ]


@pytest.mark.parametrize("volume", ["loud", "150"])
async def test_speaker_volume_unusable(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    volume: str,
) -> None:
    """Test that a speaker volume that is no volume is not shown."""
    fake_device.responses["getAudioConfig"]["audio_config"]["speaker"]["volume"] = (
        volume
    )
    await setup_integration(hass, mock_config_entry)

    assert ATTR_MEDIA_VOLUME_LEVEL not in _attributes(hass, SPEAKER)
    assert _state(hass) == MediaPlayerState.IDLE


@pytest.mark.usefixtures("init_integration")
async def test_music_state(hass: HomeAssistant) -> None:
    """Test the music the camera reports: paused on a track, at a volume."""
    assert _state(hass, MUSIC) == MediaPlayerState.PAUSED
    attributes = _attributes(hass)
    assert attributes[ATTR_INPUT_SOURCE_LIST] == ["Lullaby", "Ocean waves"]
    assert attributes[ATTR_INPUT_SOURCE] == "Lullaby"
    assert attributes[ATTR_MEDIA_TITLE] == "Lullaby"
    assert attributes[ATTR_MEDIA_VOLUME_LEVEL] == 0.4
    assert ATTR_MEDIA_REPEAT not in attributes


@pytest.mark.parametrize(
    ("config", "state", "source", "repeat"),
    [
        (
            {
                "play_state": "Playing",
                "songindex": "2",
                "volume": "60",
                "playmode": "0",
            },
            MediaPlayerState.PLAYING,
            "Ocean waves",
            RepeatMode.ONE,
        ),
        (
            {"play_state": "Stopped", "songindex": 7, "volume": 60, "playmode": 1},
            STATE_UNKNOWN,
            None,
            RepeatMode.ALL,
        ),
    ],
)
async def test_music_reported(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    config: JsonObject,
    state: str,
    source: str | None,
    repeat: RepeatMode,
) -> None:
    """Test the music read from numbers spelled as digits, and unknown values."""
    fake_device.set("getMusicConfig", config)
    await setup_integration(hass, mock_config_entry)

    assert _state(hass, MUSIC) == state
    attributes = _attributes(hass)
    assert attributes.get(ATTR_INPUT_SOURCE) == source
    assert attributes[ATTR_MEDIA_REPEAT] is repeat
    assert attributes[ATTR_MEDIA_VOLUME_LEVEL] == 0.6


@pytest.mark.parametrize(
    "music_list",
    [
        {"music_list": [{"index": 1, "music_name": None}, "Lullaby", {"index": "x"}]},
        {"music_list": {"index": 1}},
    ],
)
async def test_music_without_tracks(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    music_list: JsonObject,
) -> None:
    """Test that tracks without an index and a name are not offered or skipped to."""
    fake_device.set("getMusicList", music_list)
    await setup_integration(hass, mock_config_entry)

    assert ATTR_INPUT_SOURCE_LIST not in _attributes(hass)
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, SERVICE_MEDIA_NEXT_TRACK, MUSIC)

    assert raised.value.translation_key == "media_player_no_track"
    assert not fake_device.requests("setMusicState")


async def test_music_tracks_bounded(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the tracks offered from a list longer than a music player offers.

    A name longer than a state holds is left out and the first 64 of the
    others are offered. The cut is logged once, though every read of the
    list brings it again.
    """
    caplog.set_level(logging.DEBUG, logger=entity.__name__)
    names = [
        "x" * (MAX_LENGTH_STATE_STATE + 1),
        *(f"Track {index}" for index in range(1, 101)),
    ]
    fake_device.set(
        "getMusicList",
        {
            "music_list": [
                {"index": index, "music_name": name}
                for index, name in enumerate(names, 1)
            ]
        },
    )
    await setup_integration(hass, mock_config_entry)
    await advance(hass, freezer)
    await advance(hass, freezer)

    assert _attributes(hass)[ATTR_INPUT_SOURCE_LIST] == names[1:65]
    assert caplog.text.count(TRACKS_CUT) == 1


@pytest.mark.parametrize("config", [{"songindex": 1}, ["Playing"]])
async def test_no_music(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    config: Any,
) -> None:
    """Test that a camera that reports no play state gets no music player."""
    fake_device.set("getMusicConfig", config)
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(MUSIC) is None
    assert hass.states.get(SPEAKER) is not None


@pytest.mark.parametrize(
    ("service", "data", "order", "state", "source"),
    [
        (SERVICE_MEDIA_PLAY, {}, {"state": 1}, MediaPlayerState.PLAYING, "Lullaby"),
        (SERVICE_MEDIA_PAUSE, {}, {"state": 2}, MediaPlayerState.PAUSED, "Lullaby"),
        (
            SERVICE_MEDIA_NEXT_TRACK,
            {},
            {"state": 1, "songindex": 2},
            MediaPlayerState.PLAYING,
            "Ocean waves",
        ),
        (
            SERVICE_MEDIA_PREVIOUS_TRACK,
            {},
            {"state": 1, "songindex": 2},
            MediaPlayerState.PLAYING,
            "Ocean waves",
        ),
        (
            SERVICE_SELECT_SOURCE,
            {ATTR_INPUT_SOURCE: "Ocean waves"},
            {"state": 1, "songindex": 2},
            MediaPlayerState.PLAYING,
            "Ocean waves",
        ),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_music_play_state(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    service: str,
    data: dict[str, Any],
    order: JsonObject,
    state: MediaPlayerState,
    source: str,
) -> None:
    """Test the play, pause and track orders, and the state the device reports then."""
    _music_follows_writes(fake_device)

    await _call(hass, service, MUSIC, **data)

    assert fake_device.requests("setMusicState") == [
        FakeCall("setMusicState", {"music": {"set_music_play_state": order}})
    ]
    assert _state(hass, MUSIC) == state
    assert _attributes(hass)[ATTR_INPUT_SOURCE] == source


@pytest.mark.parametrize(
    ("service", "track"),
    [(SERVICE_MEDIA_NEXT_TRACK, 1), (SERVICE_MEDIA_PREVIOUS_TRACK, 2)],
)
async def test_music_skip_from_unlisted_track(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    service: str,
    track: int,
) -> None:
    """Test that skipping from an unlisted track goes to the first or the last one."""
    fake_device.set("getMusicConfig", MUSIC_CONFIG | {"songindex": 9})
    await setup_integration(hass, mock_config_entry)

    await _call(hass, service, MUSIC)

    assert fake_device.requests("setMusicState") == [
        FakeCall(
            "setMusicState",
            {"music": {"set_music_play_state": {"state": 1, "songindex": track}}},
        )
    ]


@pytest.mark.usefixtures("init_integration")
async def test_music_unknown_source(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test that a track the device does not hold is refused before anything is sent."""
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, SERVICE_SELECT_SOURCE, MUSIC, **{ATTR_INPUT_SOURCE: "Rain"})

    assert raised.value.translation_key == "media_player_unknown_track"
    assert raised.value.translation_placeholders == {"source": "Rain"}
    assert not fake_device.requests("setMusicState")


@pytest.mark.usefixtures("init_integration")
async def test_music_write_refused(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test the translated error of a music order the device refuses."""
    fake_device.set("setMusicState", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, SERVICE_MEDIA_PLAY, MUSIC)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": "setMusicState"}
    assert _state(hass, MUSIC) == MediaPlayerState.PAUSED


@pytest.mark.parametrize(
    ("repeat", "mode"),
    [(RepeatMode.ONE, 0), (RepeatMode.ALL, 1), (RepeatMode.OFF, 1)],
)
@pytest.mark.usefixtures("init_integration")
async def test_music_repeat(
    hass: HomeAssistant, fake_device: FakeDevice, repeat: RepeatMode, mode: int
) -> None:
    """Test that the repeat mode is written as the device knows it."""
    await _call(hass, SERVICE_REPEAT_SET, MUSIC, **{ATTR_MEDIA_REPEAT: repeat})

    assert fake_device.requests("setMusicConfig") == [
        FakeCall("setMusicConfig", {"music": {"config": {"playmode": mode}}})
    ]


@pytest.mark.usefixtures("init_integration")
async def test_music_volume(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test that the volume of the music player writes the music volume."""
    fake_device.set("getMusicConfig", MUSIC_CONFIG | {"volume": 55})

    await _call(hass, SERVICE_VOLUME_SET, MUSIC, **{ATTR_MEDIA_VOLUME_LEVEL: 0.55})

    assert fake_device.requests("setMusicConfig") == [
        FakeCall("setMusicConfig", {"music": {"config": {"volume": 55}}})
    ]
    assert _attributes(hass)[ATTR_MEDIA_VOLUME_LEVEL] == 0.55


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up(LENSED_FIXTURES))
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every speaker and music player follows the device, and its outage.

    A speaker shows its volume from the device; whether it plays is its own
    playback, nothing the device reports.
    """
    await assert_state_follows_device(
        hass,
        freezer,
        init_integration,
        fake_device,
        Platform.MEDIA_PLAYER,
        (media_player.TapoKasaSpeaker, media_player.TapoKasaMusicPlayer),
    )
