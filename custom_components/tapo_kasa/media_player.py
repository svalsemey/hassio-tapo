"""Media player platform of the Tapo / Kasa integration.

Two kinds of media players exist. The speaker of a camera or a doorbell
plays any audio Home Assistant can reach: a media source item, a text to
speech message or a plain HTTP address. The music player drives the tracks a
baby monitor holds and plays by itself.

The speaker plays through the talk channel of the media service of the
device, which the runtime data of the config entry shares, on a connection
of its own next to the stills, recordings and live preview of the device.
The audio is converted by the ffmpeg of the ffmpeg integration into the
8 kHz mono A-law the device takes, read from its output pipe and handed to
the talk channel, preceded by a second of silence that gives the device the
time to wake its speaker up. The playback runs as a background task of the
config entry, and the action returns as soon as the device accepted it; a
new playback, the stop action and the removal of the entity end it,
together with its ffmpeg process. Anything that fails before the device
accepted the playback raises a translated error, a device busy with other
streams included. A playback that fails later is reported by a warning in
the log. Neither reloads the config entry nor starts its
reauthentication, since the media service answers apart from the
connection the coordinator checks. Only addresses of a host served over HTTP
or HTTPS reach ffmpeg, which is limited to the network protocols, and its
error output is discarded, as it may repeat the signed address of the media.
The speaker is idle or playing, and its volume is the speaker volume setting
of the device.

The music player shows what the device reports of its music: whether it
plays, which track, at what volume and how it repeats. A track is known to
the device by an index of its own, which the list of tracks pairs with its
name; the tracks are offered as sources, in the order of their indexes, as
many as an entity offers from a list a device sends, and the next and
previous tracks follow that order around the whole list. The device
always repeats, either the current track or the whole list, so turning repeat
off repeats the list.

Nothing is assumed after an action: the request is sent, then the device is
read again and the entity shows what the device answers.
"""

import asyncio
from asyncio.subprocess import DEVNULL, PIPE, Process
from collections.abc import AsyncGenerator
from dataclasses import dataclass
import logging
from typing import Any, Final, override

from yarl import URL

from homeassistant.components import media_source
from homeassistant.components.ffmpeg import get_ffmpeg_manager
from homeassistant.components.media_player import (
    ATTR_MEDIA_ENQUEUE,
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEnqueue,
    MediaPlayerEntity,
    MediaPlayerEntityDescription,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    RepeatMode,
    async_process_play_media_url,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import (
    TALK_SAMPLE_RATE,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaMediaSession,
    TapoKasaRequest,
    TapoKasaSnapshot,
    catalog,
)
from .client.const import MEDIA_BUSY_CODES
from .const import DOMAIN
from .coordinator import TapoKasaConfigEntry, error_translation
from .entity import (
    TapoKasaWriteEntity,
    TapoKasaWriteEntityDescription,
    async_track_entities,
    integer,
    whole_number,
)
from .media_view import async_end_process

_LOGGER = logging.getLogger(__name__)

# Writes go through the single connection of a device, one at a time.
PARALLEL_UPDATES = 1

# Highest volume of a device, which stands for the full level of a media
# player.
_MAX_VOLUME: Final = 100

# Schemes of the addresses the speaker plays. Anything else would let ffmpeg
# open files or devices of the host.
_SCHEMES: Final = frozenset({"http", "https"})

# Options of ffmpeg before its input: no console, no log, network protocols
# only, including those a playlist served over HTTP refers to, and ten
# seconds, in microseconds, before a silent server ends the conversion.
_INPUT_OPTIONS: Final = (
    "-nostdin",
    "-hide_banner",
    "-loglevel",
    "quiet",
    "-protocol_whitelist",
    "http,https,tcp,tls,crypto",
    "-rw_timeout",
    "10000000",
)

# Options of ffmpeg after its input: the audio alone, as raw 8 kHz mono A-law
# on its standard output, the format of the talk channel.
_OUTPUT_OPTIONS: Final = (
    "-vn",
    "-sn",
    "-dn",
    "-ac",
    "1",
    "-ar",
    str(TALK_SAMPLE_RATE),
    "-c:a",
    "pcm_alaw",
    "-f",
    "alaw",
    "pipe:1",
)

# Most bytes read from ffmpeg at a time: half a second of audio.
_CHUNK: Final = TALK_SAMPLE_RATE // 2

# One second of A-law silence, whose code is 0xD5, sent before the audio:
# the device needs it to wake its speaker up, and would cut the start of the
# audio otherwise.
_LEAD_IN: Final = b"\xd5" * TALK_SAMPLE_RATE

# Play state of the music of a device -> state of the music player.
_PLAY_STATES: Final = {
    "Playing": MediaPlayerState.PLAYING,
    "Pause": MediaPlayerState.PAUSED,
}

# Values of the play state the device takes: play, then pause.
_PLAY: Final = 1
_PAUSE: Final = 2

# Repeat mode of the music of a device -> repeat mode of the music player:
# the current track, or the whole list.
_REPEAT_MODES: Final = {0: RepeatMode.ONE, 1: RepeatMode.ALL}

# Repeat mode of the music player -> repeat mode written to the device, which
# has no mode without repeat and repeats the list instead.
_DEVICE_REPEAT_MODES: Final = {RepeatMode.ONE: 0, RepeatMode.ALL: 1, RepeatMode.OFF: 1}


def _volume_level(value: Any) -> float | None:
    """Return a volume of the device as a level of 0 to 1, None when it is not one."""
    return (
        None
        if (volume := whole_number(value)) is None or volume > _MAX_VOLUME
        else volume / _MAX_VOLUME
    )


def _device_volume(level: float) -> int:
    """Return the volume of the device for a level of 0 to 1."""
    return round(level * _MAX_VOLUME)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Music:
    """What a device reports of its music, None where it reports nothing usable."""

    state: MediaPlayerState | None
    track: int | None
    volume: float | None
    repeat: RepeatMode | None


def _music(config: Any) -> _Music:
    """Return what a device reports of its music.

    The index of the current track and the repeat mode are sent as numbers,
    which some firmware spells as digits.
    """
    settings = config if isinstance(config, dict) else {}
    return _Music(
        state=_PLAY_STATES.get(state)
        if isinstance(state := settings.get("play_state"), str)
        else None,
        track=integer(settings.get("songindex")),
        volume=_volume_level(settings.get("volume")),
        repeat=None
        if (mode := integer(settings.get("playmode"))) is None
        else _REPEAT_MODES.get(mode),
    )


def _has_music(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device reports the play state of its music."""
    return isinstance(snapshot.get(catalog.MUSIC_CONFIG, "play_state"), str)


def _track(item: Any) -> tuple[int, str] | None:
    """Return the index and the name of a listed track, None when it lacks one."""
    if (
        isinstance(item, dict)
        and (index := integer(item.get("index"))) is not None
        and isinstance(name := item.get("music_name"), str)
    ):
        return index, name
    return None


def _tracks(snapshot: TapoKasaSnapshot) -> dict[str, int]:
    """Return the music tracks of a device, name -> index, in the order of indexes."""
    listed = snapshot.get(catalog.MUSIC_LIST, "music_list")
    return {
        name: index
        for index, name in sorted(
            filter(None, map(_track, listed if isinstance(listed, list) else ()))
        )
    }


def _play_request(play: bool, track: int | None = None) -> TapoKasaRequest:
    """Return the request that plays or pauses the music, on a track if given."""
    return catalog.write_request(
        "setMusicState",
        "music",
        "set_music_play_state",
        value={"state": _PLAY if play else _PAUSE}
        | ({} if track is None else {"songindex": track}),
    )


def _repeat_request(repeat: RepeatMode) -> TapoKasaRequest:
    """Return the request that sets the repeat mode of the music."""
    return catalog.write_request(
        "setMusicConfig",
        "music",
        "config",
        "playmode",
        value=_DEVICE_REPEAT_MODES[repeat],
    )


def _media_url(hass: HomeAssistant, media_id: str) -> str:
    """Return the address ffmpeg reads a media from.

    A path is made an address of Home Assistant, and an address Home
    Assistant serves is signed. Anything that is not the address of a host
    over HTTP or HTTPS, an empty or malformed one included, raises a
    translated ServiceValidationError, since ffmpeg could otherwise open
    files or devices of the host.
    """
    try:
        url = async_process_play_media_url(hass, media_id) if media_id else ""
        parsed = URL(url)
    except ValueError as err:
        raise _unsupported_url() from err
    if parsed.scheme not in _SCHEMES or not parsed.host:
        raise _unsupported_url()
    return url


def _unsupported_url() -> ServiceValidationError:
    """Return the error of a media the speaker cannot play from its address."""
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key="media_player_unsupported_url"
    )


def _refusal(err: TapoKasaError) -> HomeAssistantError:
    """Return the translated error of a playback the device did not accept.

    A device busy with other streams tells so by a code of its own.
    """
    return (
        HomeAssistantError(
            translation_domain=DOMAIN, translation_key="media_player_busy"
        )
        if isinstance(err, TapoKasaDeviceError) and err.code in MEDIA_BUSY_CODES
        else HomeAssistantError(**error_translation(err))
    )


def _is_audio(item: BrowseMedia) -> bool:
    """Tell whether a media source item is audio, which the speaker plays."""
    return item.media_content_type.startswith("audio/")


async def _async_start_ffmpeg(binary: str, url: str) -> Process:
    """Start ffmpeg converting the audio of an address for the talk channel."""
    try:
        return await asyncio.create_subprocess_exec(
            binary,
            *_INPUT_OPTIONS,
            "-i",
            url,
            *_OUTPUT_OPTIONS,
            stdin=DEVNULL,
            stdout=PIPE,
            stderr=DEVNULL,
        )
    except OSError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="media_player_ffmpeg_failed"
        ) from err


async def _async_audio(
    process: Process, started: asyncio.Future[TapoKasaError | None]
) -> AsyncGenerator[bytes]:
    """Yield the audio ffmpeg converts, the lead-in of silence first.

    The talk channel first asks for audio once the device accepted the
    playback, which the future of the start learns then. The lead-in only
    comes with the first audio, so that it is not played long before the
    audio when ffmpeg takes time to reach its input. An ffmpeg that ends
    without audio, or with a failure, raises a translated HomeAssistantError
    once the audio it gave was yielded.
    """
    assert process.stdout is not None
    started.set_result(None)
    lead_in = _LEAD_IN
    while chunk := await process.stdout.read(_CHUNK):
        yield lead_in + chunk
        lead_in = b""
    if lead_in or await process.wait():
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="media_player_unreadable_media"
        )


@dataclass(frozen=True, kw_only=True)
class TapoKasaMediaPlayerEntityDescription(
    TapoKasaWriteEntityDescription, MediaPlayerEntityDescription
):
    """Describe a media player whose volume is a setting of the device.

    The volume is written as a level of 0 to 1, which encode_fn turns into
    the volume of the device.
    """


# Speaker of a camera or a doorbell, which exists when the device reports its
# speaker volume.
SPEAKERS: Final = (
    TapoKasaMediaPlayerEntityDescription(
        key="speaker",
        translation_key="speaker",
        device_class=MediaPlayerDeviceClass.SPEAKER,
        query=catalog.AUDIO,
        path=("audio_config", "speaker", "volume"),
        value_fn=_volume_level,
        method="setSpeakerVolume",
        encode_fn=_device_volume,
    ),
)

# Music of a baby monitor, which exists when the device reports its play
# state.
MUSIC_PLAYERS: Final = (
    TapoKasaMediaPlayerEntityDescription(
        key="music_player",
        translation_key="music_player",
        device_class=MediaPlayerDeviceClass.SPEAKER,
        query=catalog.MUSIC_CONFIG,
        exists_fn=_has_music,
        value_fn=_music,
        method="setMusicConfig",
        write_path=("music", "config", "volume"),
        encode_fn=_device_volume,
    ),
)


class TapoKasaMediaPlayer(TapoKasaWriteEntity, MediaPlayerEntity):
    """Media player of a device, whose volume is a setting of the device."""

    entity_description: TapoKasaMediaPlayerEntityDescription

    @override
    async def async_set_volume_level(self, volume: float) -> None:
        """Write the volume, then read the device again."""
        await self._async_set(volume)


class TapoKasaSpeaker(TapoKasaMediaPlayer):
    """Speaker of a camera or a doorbell, which plays audio through the talk channel."""

    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
        | MediaPlayerEntityFeature.BROWSE_MEDIA
        | MediaPlayerEntityFeature.STOP
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_STEP
    )
    _attr_state = MediaPlayerState.IDLE
    _playback: asyncio.Task[None] | None = None
    _removed = False

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read the volume of the speaker."""
        self._attr_volume_level = self._value(snapshot)

    @override
    async def async_browse_media(
        self,
        media_content_type: MediaType | str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        """Browse the audio of the media sources."""
        return await media_source.async_browse_media(
            self.hass, media_content_id, content_filter=_is_audio
        )

    @override
    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, **kwargs: Any
    ) -> None:
        """Play audio on the speaker, in place of any audio still playing.

        An announcement plays the same way, as nothing else plays on the
        speaker that would have to resume after it. Audio cannot be queued.
        An entity removed while the playback starts ends its ffmpeg and
        raises a translated error, since nothing would stop the playback
        afterwards. The action returns once the device accepted the
        playback, or once the playback was stopped before; a playback the
        device refused raises its translated error once it ended.
        """
        if kwargs.get(ATTR_MEDIA_ENQUEUE) in (
            MediaPlayerEnqueue.ADD,
            MediaPlayerEnqueue.NEXT,
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="media_player_enqueue"
            )
        if media_source.is_media_source_id(media_id):
            media_id = (
                await media_source.async_resolve_media(
                    self.hass, media_id, self.entity_id
                )
            ).url
        url = _media_url(self.hass, media_id)
        await self.async_media_stop()
        entry = self.coordinator.config_entry
        media = await entry.runtime_data.media.async_get(entry, self.coordinator)
        process = await _async_start_ffmpeg(get_ffmpeg_manager(self.hass).binary, url)
        if self._removed:
            await async_end_process(process)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="media_player_removed"
            )
        started: asyncio.Future[TapoKasaError | None] = self.hass.loop.create_future()
        self._playback = playback = entry.async_create_background_task(
            self.hass,
            self._async_play(media.session, process, started),
            f"Playback of {self.entity_id}",
        )
        playback.add_done_callback(self._async_playback_done)
        self._attr_state = MediaPlayerState.PLAYING
        self.async_write_ha_state()
        await asyncio.wait((started, playback), return_when=asyncio.FIRST_COMPLETED)
        if started.done() and (err := started.result()) is not None:
            await asyncio.wait((playback,))
            raise _refusal(err) from err

    @override
    async def async_media_stop(self) -> None:
        """Stop the audio playing on the speaker and show the speaker idle."""
        await self._async_stop_playback()
        self._async_idle()

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Stop the audio playing on the speaker, and any playback still starting.

        No state is written, as the entity may be removed because it was
        disabled.
        """
        self._removed = True
        await self._async_stop_playback()
        await super().async_will_remove_from_hass()

    async def _async_play(
        self,
        session: TapoKasaMediaSession,
        process: Process,
        started: asyncio.Future[TapoKasaError | None],
    ) -> None:
        """Play what ffmpeg converts on the speaker, then end ffmpeg.

        A failure before the device accepted the playback is handed to the
        action through the future of the start. A later one is reported in
        the log, since nobody waits for the playback then. Neither a refused
        password nor media the client cannot decrypt starts the
        reauthentication or the reload of the config entry: the media
        service answers apart from the connection the coordinator checks.
        """
        try:
            await session.async_talk(_async_audio(process, started))
        except (TapoKasaError, HomeAssistantError) as err:
            if started.done() or not isinstance(err, TapoKasaError):
                _LOGGER.warning(
                    "%s stopped playing on its speaker: %s",
                    self.coordinator.device.info.name,
                    err,
                )
            else:
                started.set_result(err)
        finally:
            await async_end_process(process)

    async def _async_stop_playback(self) -> None:
        """End the playback in progress, if any, and wait for its end.

        The playback is forgotten first, so that its end changes nothing,
        and waited for, so that its ffmpeg has exited and the talk channel
        is free once this returns.
        """
        if (playback := self._playback) is not None:
            self._playback = None
            playback.cancel()
            await asyncio.wait((playback,))

    @callback
    def _async_playback_done(self, playback: asyncio.Task[None]) -> None:
        """Show the speaker idle once the playback in progress ended by itself.

        A playback that was stopped or replaced is no longer the one in
        progress, and changes nothing.
        """
        if playback is self._playback:
            self._playback = None
            self._async_idle()

    @callback
    def _async_idle(self) -> None:
        """Show the speaker idle, unless the entity is being removed.

        A removed entity has no state to write, and a disabled one must not
        write any.
        """
        self._attr_state = MediaPlayerState.IDLE
        if not self._removed:
            self.async_write_ha_state()


class TapoKasaMusicPlayer(TapoKasaMediaPlayer):
    """Music player of a baby monitor, which plays the tracks the device holds."""

    _attr_media_content_type = MediaType.MUSIC
    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.NEXT_TRACK
        | MediaPlayerEntityFeature.PREVIOUS_TRACK
        | MediaPlayerEntityFeature.SELECT_SOURCE
        | MediaPlayerEntityFeature.REPEAT_SET
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_STEP
    )

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read the state, track, volume and repeat mode of the music."""
        music: _Music = self._value(snapshot)
        tracks = _tracks(snapshot)
        self._attr_state = music.state
        self._attr_volume_level = music.volume
        self._attr_repeat = music.repeat
        self._attr_source_list = self._offered(tracks) or None
        self._attr_source = self._attr_media_title = next(
            (name for name, index in tracks.items() if index == music.track), None
        )

    @override
    async def async_media_play(self) -> None:
        """Play the music."""
        await self._async_send(_play_request(True))

    @override
    async def async_media_pause(self) -> None:
        """Pause the music."""
        await self._async_send(_play_request(False))

    @override
    async def async_media_next_track(self) -> None:
        """Play the next track, the first one after the last."""
        await self._async_skip(1)

    @override
    async def async_media_previous_track(self) -> None:
        """Play the previous track, the last one before the first."""
        await self._async_skip(-1)

    @override
    async def async_select_source(self, source: str) -> None:
        """Play a track, by its name."""
        if (track := _tracks(self.coordinator.data).get(source)) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="media_player_unknown_track",
                translation_placeholders={"source": source},
            )
        await self._async_send(_play_request(True, track))

    @override
    async def async_set_repeat(self, repeat: RepeatMode) -> None:
        """Repeat the current track or the whole list."""
        await self._async_send(_repeat_request(repeat))

    async def _async_skip(self, step: int) -> None:
        """Play the track a number of places away from the current one, around the list.

        Without a current track among those listed, the first track comes
        next and the last one before.
        """
        snapshot = self.coordinator.data
        if not (indexes := list(_tracks(snapshot).values())):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="media_player_no_track"
            )
        current = self._value(snapshot).track
        position = (
            indexes.index(current) if current in indexes else (-1 if step > 0 else 0)
        )
        await self._async_send(
            _play_request(True, indexes[(position + step) % len(indexes)])
        )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the speakers and the music players of the devices of an entry."""
    async_track_entities(entry, async_add_entities, TapoKasaSpeaker, SPEAKERS)
    async_track_entities(entry, async_add_entities, TapoKasaMusicPlayer, MUSIC_PLAYERS)
