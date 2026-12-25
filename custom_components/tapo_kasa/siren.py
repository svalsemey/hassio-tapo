"""Siren platform of the Tapo / Kasa integration.

A siren sounds and stops the alarm of a device: the siren of a hub, or the
alarm a camera or a doorbell sounds on a detection, which can also be
triggered by hand.

The siren of a SMART hub follows the alarm flag of the identity of the hub.
Turning it on plays the alarm with the sound, volume and duration given,
which the hub plays once without storing them; those not given are the ones
the hub stores, sent as well rather than left to the hub. The defaults stand
in, as logged, for a volume or a duration the hub does not tell; a hub that
lists no sounds, or stores none it lists, is sent none and plays the one it
picks. The duration is always sent: a hub told none sounds until it is told
to stop, so that a lost stop request would leave it sounding. A duration of
0 plays the sound once.

The siren of a camera hub reports whether it sounds and for how long still.
The sound, volume and duration given to its turn on become its stored
settings, written in a request of their own before the request that starts
the siren, as the hub takes them.

A camera reports its alarm settings through one of several reads, depending
on its firmware, and the siren exists as soon as one of them answers. Its
turn on takes no parameter: the select and number platforms show the
settings of the alarm. Only some cameras, and the cameras paired with a hub,
report whether their alarm sounds and accept it being switched by its
status; the others report nothing while it sounds, so their siren shows an
unknown, assumed state, and take one of several orders depending on their
firmware: a manual alarm order in one of two forms, then the status, then
the preview of the alarm sound. An order the camera refuses as unsupported
is not sent again until its firmware changes or the entry is reloaded. Some
firmware answers the order that starts the alarm with the seconds it sounds:
the siren then shows on, as an assumed state still, until they have passed
with a margin, then off, and an order that stops the alarm after such a
start shows it off at once.

A sounding siren stops by itself once its duration has passed: the device is
read again at that moment, so the siren does not show an alarm that has
already ended until the next refresh.
"""

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
import logging
from math import ceil
from typing import Any, Final, override

from homeassistant.components.siren import (
    SirenEntity,
    SirenEntityDescription,
    SirenEntityFeature,
    SirenServiceArgument,
)
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .client import (
    HUB_KINDS,
    JsonObject,
    TapoKasaAlarmVolume,
    TapoKasaDevice,
    TapoKasaDeviceError,
    TapoKasaInvalidParamsError,
    TapoKasaMethodError,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    as_integer,
    catalog,
)
from .const import DOMAIN
from .coordinator import TapoKasaConfigEntry
from .entity import (
    TapoKasaEntity,
    TapoKasaEntityDescription,
    TapoKasaWriteEntity,
    TapoKasaWriteEntityDescription,
    async_execute,
    async_track_entities,
    whole_number,
)

_LOGGER = logging.getLogger(__name__)

# Writes go through the single connection of a device, one at a time.
PARALLEL_UPDATES = 1

# Member of a siren status read that tells whether the siren sounds.
_STATUS: Final = "status"

# Value of the status of a siren while it is silent; any other means it sounds.
_SILENT: Final = "off"

# Member of a siren status read that holds the seconds the siren still sounds.
_TIME_LEFT: Final = "time_left"

# Method that switches a siren by its status.
_STATUS_METHOD: Final = "setSirenStatus"

# Loudest volume of the siren of a camera hub, on its scale from 1.
_HUB_LOUDEST: Final = 10

# Longest duration in seconds of the siren of a camera hub.
_HUB_LONGEST: Final = 6000

# Native verb of the manual alarm orders of a camera, and the forms of the
# order, the one of some firmware first.
_MANUAL_VERB: Final = "do"
_MANUAL_FORMS: Final = ("manual_alarm", "manual_msg_alarm")

# Method that plays an alarm sound of a camera as a preview.
_PREVIEW_METHOD: Final = "testUsrDefAudio"

# Code of the alarm sound previewed when a camera tells none: the first
# built-in sound, which every camera has.
_FIRST_SOUND: Final = "0"

# Orders that start or stop the alarm of a camera without a status, in the
# order they are tried: the manual alarm in both forms, the status of the
# siren, then the preview of the alarm sound.
_ORDERS: Final = (*_MANUAL_FORMS, _STATUS_METHOD, _PREVIEW_METHOD)

# Classes of the plain refusals of an order, by which a device tells that it
# does not take it rather than that the connection, the credentials or a hub
# failed. A device that relays the order and fails to complete it, or that
# does not answer in time, has not refused it.
_REFUSALS: Final = (
    TapoKasaDeviceError,
    TapoKasaMethodError,
    TapoKasaInvalidParamsError,
)

# Classes of the refusals by which a device tells that it does not take an
# order at all, whatever the moment: the order is not sent again.
_UNSUPPORTED: Final = (TapoKasaMethodError, TapoKasaInvalidParamsError)

# Seconds added to the time a siren still sounds before the device is read
# again, so that the read comes after the device stopped the siren.
_END_MARGIN: Final = 1

# Member of the answer to an order that starts the alarm of a camera that
# holds the seconds the alarm sounds, on the firmware that tells them. A
# longer time than any siren sounds is not believed, so that a wrong answer
# cannot show the siren sounding for hours.
_TIMER: Final = "timer"
_LONGEST_TIMER: Final = _HUB_LONGEST


@dataclass(frozen=True, kw_only=True)
class TapoKasaSirenEntityDescription(TapoKasaEntityDescription, SirenEntityDescription):
    """Describe a siren and the parameters its turn on takes.

    The value of the siren tells whether it sounds. tones names the read and
    the member that list the sounds of the siren, None for a siren that
    takes no sound. durations holds the durations in seconds the turn on
    takes, and is empty for a siren whose turn on takes neither a duration
    nor a volume.
    """

    tones: tuple[TapoKasaQuery, str] | None = None
    durations: range = range(0)

    def sounding(self, snapshot: TapoKasaSnapshot) -> bool | None:
        """Tell whether the siren sounds, None when the device does not report it."""
        return None if (value := self.read(snapshot)) is None else value is True

    def sounds(self, snapshot: TapoKasaSnapshot) -> list[str]:
        """Return the sounds the device lists for the siren, as it names them."""
        names = None if self.tones is None else snapshot.get(*self.tones)
        return [
            name
            for name in (names if isinstance(names, list) else ())
            if isinstance(name, str)
        ]


@dataclass(frozen=True, kw_only=True)
class TapoKasaCameraSirenEntityDescription(
    TapoKasaWriteEntityDescription, TapoKasaSirenEntityDescription
):
    """Describe a siren of the camera dialect, switched by its status.

    The siren exists as soon as its query, or one of the fallbacks after it,
    reports a value; the first one that does is the value the siren follows
    for its availability. The status query tells whether the siren sounds and
    for how long still. The siren is switched by writing its status in the
    form encode_fn gives it.
    """

    fallbacks: tuple[tuple[TapoKasaQuery, tuple[str, ...]], ...] = ()
    status_query: TapoKasaQuery
    encode_fn: Callable[[Any], Any] | None = catalog.on_off

    @override
    def read(self, snapshot: TapoKasaSnapshot, member: str | None = None) -> Any:
        """Return the value of the first read that reports one, None if none does."""
        return next(
            (
                value
                for query, path in ((self.query, self.path), *self.fallbacks)
                if (value := snapshot.get(query, *path)) is not None
            ),
            None,
        )

    @override
    def sounding(self, snapshot: TapoKasaSnapshot) -> bool | None:
        """Tell whether the siren sounds, None when the device does not report it."""
        if (status := snapshot.get(self.status_query, _STATUS)) is None:
            return None
        return bool(status != _SILENT)

    def time_left(self, snapshot: TapoKasaSnapshot) -> int:
        """Return the seconds the siren still sounds, 0 when not reported."""
        return as_integer(snapshot.get(self.status_query, _TIME_LEFT), 1) or 0


def hub_volume(level: float) -> int:
    """Return the volume of the siren of a camera hub a level from 0 to 1 stands for.

    The scale of the hub runs from 1 to 10, each step standing for a tenth of
    the levels: a level is rounded up to the step of the tenth it falls in, a
    bound belonging to the lower step, so that the level n / 10 gives the
    step n back. The level is rounded to nine decimals first, which keeps a
    product such as 0.3 * 10 from rounding up to the next step. A level of 0
    has no step: the hub sounds at 1 at least, so the caller refuses it.
    """
    return max(1, min(_HUB_LOUDEST, ceil(round(level * _HUB_LOUDEST, 9))))


def _alarm_sound(snapshot: TapoKasaSnapshot) -> str:
    """Return the code of the alarm sound a camera stores, the first sound if none.

    Current cameras store the code of their sound in their alarm section.
    The flat settings of older cameras name their sound instead, which the
    preview does not take: the first sound stands for it.
    """
    return next(
        (
            str(code)
            for query, path in catalog.ALARM_SOURCES[1:]
            if (code := whole_number(snapshot.get(query, *path, catalog.ALARM_TYPE)))
            is not None
        ),
        _FIRST_SOUND,
    )


def _order(
    name: str,
    description: TapoKasaCameraSirenEntityDescription,
    snapshot: TapoKasaSnapshot,
    sound: bool,
) -> TapoKasaRequest:
    """Return the order of a name that starts or stops the alarm of a camera.

    The preview of the alarm sound is played even while another sound is.
    """
    if name == _STATUS_METHOD:
        return description.request(sound)
    if name == _PREVIEW_METHOD:
        return TapoKasaRequest(
            method=_PREVIEW_METHOD,
            params=catalog.nest(
                "msg_alarm",
                "test_usr_def_audio",
                value={"force": "1", "id": _alarm_sound(snapshot)}
                if sound
                else {"action": "stop"},
            ),
        )
    return TapoKasaRequest(
        method=_MANUAL_VERB,
        params=catalog.nest(
            "msg_alarm", name, "action", value="start" if sound else "stop"
        ),
    )


def stored_settings(
    snapshot: TapoKasaSnapshot, sounds: Collection[int | str]
) -> tuple[str | None, TapoKasaAlarmVolume | None, int | None]:
    """Return the sound, the volume and the duration of the siren a SMART hub stores.

    Each is None when the hub does not tell it, or tells one it could not
    have stored: a sound must be among the sounds the hub lists.
    """
    sound, volume, duration = (
        snapshot.get(catalog.SMART_ALARM_CONFIG, *path)
        for path in (
            catalog.ALARM_SETTING_SOUND,
            catalog.ALARM_SETTING_VOLUME,
            catalog.ALARM_SETTING_DURATION,
        )
    )
    return (
        sound if isinstance(sound, str) and sound in sounds else None,
        next((level for level in TapoKasaAlarmVolume if level == volume), None),
        seconds
        if (seconds := whole_number(duration)) is not None
        and catalog.ALARM_MIN_DURATION <= seconds <= catalog.ALARM_MAX_DURATION
        else None,
    )


async def _async_request(
    device: TapoKasaDevice, request: TapoKasaRequest, tone: str | None
) -> None:
    """Send a request, a refusal of its values naming the sound the caller gave.

    The other values given with a sound are checked before the request is
    sent, so a device that refuses its values does not know the sound. A
    sound the device stores, sent without the caller choosing it, is not
    named: the refusal is raised as it is.
    """
    try:
        await device.async_call(request.method, request.params)
    except TapoKasaInvalidParamsError as err:
        if tone is None:
            raise
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_tone",
            translation_placeholders={"tone": tone},
        ) from err


# Siren of a SMART hub, which plays its alarm with one-off parameters. The
# duration 0 plays the sound once.
SMART_SIRENS: Final = (
    TapoKasaSirenEntityDescription(
        key="siren",
        translation_key="siren",
        query=catalog.SMART_INFO,
        path=("in_alarm",),
        kinds=HUB_KINDS,
        component=catalog.ALARM_COMPONENT,
        tones=(catalog.SMART_ALARM_TYPES, catalog.ALARM_TYPE_LIST),
        durations=range(catalog.ALARM_MAX_DURATION + 1),
    ),
)

# Sirens of the camera dialect. No device answers the reads of both, nor
# those of a SMART hub, hence the shared key.
CAMERA_SIRENS: Final = (
    TapoKasaCameraSirenEntityDescription(
        key="siren",
        translation_key="siren",
        query=catalog.HUB_SIREN_STATUS,
        path=(_STATUS,),
        status_query=catalog.HUB_SIREN_STATUS,
        method=_STATUS_METHOD,
        write_path=(*catalog.SIREN_SECTION, _STATUS),
        tones=(catalog.HUB_SIREN_TYPES, catalog.SIREN_TYPE_LIST),
        durations=range(1, _HUB_LONGEST + 1),
    ),
    # The alarm of a camera, from the flat read of battery powered cameras and
    # of those paired with a hub, then from the reads of current firmware,
    # with and without the ranges, then from the read of older firmware.
    TapoKasaCameraSirenEntityDescription(
        key="siren",
        translation_key="siren",
        query=catalog.ALARM_CONFIG,
        path=("enabled",),
        fallbacks=tuple(
            (query, (*path, "enabled")) for query, path in catalog.ALARM_SOURCES[1:]
        ),
        status_query=catalog.SIREN_STATUS,
        method=_STATUS_METHOD,
        write_path=("msg_alarm", _STATUS),
    ),
)


class TapoKasaSiren(TapoKasaEntity, SirenEntity):
    """Siren that sounds and stops the alarm of a device."""

    entity_description: TapoKasaSirenEntityDescription

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read whether the siren sounds, assumed when the device does not tell.

        The turn on takes a sound when the device lists some, among as many
        as the siren offers, and a duration and a volume when the siren takes
        them.
        """
        description = self.entity_description
        self._attr_is_on = description.sounding(snapshot)
        self._attr_assumed_state = self._attr_is_on is None
        self._attr_available_tones = [
            *self._offered(description.sounds(snapshot))
        ] or None
        self._attr_supported_features = (
            SirenEntityFeature.TURN_ON
            | SirenEntityFeature.TURN_OFF
            | (
                SirenEntityFeature.TONES
                if self._attr_available_tones
                else SirenEntityFeature(0)
            )
            | (
                SirenEntityFeature.VOLUME_SET | SirenEntityFeature.DURATION
                if description.durations
                else SirenEntityFeature(0)
            )
        )

    def _duration(self, kwargs: Mapping[str, Any]) -> int | None:
        """Return the duration a turn on gives, None when it gives none.

        A duration the siren does not take is refused.
        """
        if (duration := kwargs.get(SirenServiceArgument.DURATION)) is None:
            return None
        if duration not in (durations := self.entity_description.durations):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="siren_duration_range",
                translation_placeholders={
                    "min": str(durations.start),
                    "max": str(durations.stop - 1),
                },
            )
        return int(duration)

    async def _async_call(self, request: TapoKasaRequest, tone: str | None) -> None:
        """Send a request that may carry a sound, without reading the device again."""
        await async_execute(
            self.coordinator, _async_request(self.coordinator.device, request, tone)
        )


class TapoKasaSmartSiren(TapoKasaSiren):
    """Siren of a SMART hub, played with one-off parameters."""

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Play the alarm with the parameters given, then read the hub again.

        A sound, a volume or a duration not given is the one the hub stores,
        the default standing in, as logged, for a volume or a duration it
        does not tell or could not have stored. A hub that stores no sound
        it lists is sent none, as logged, and plays the one it picks. The hub
        is read again once the duration has passed. A sound played once ends
        without the alarm flag following it, so no read is planned for it.
        """
        stored_tone, stored_volume, stored_duration = stored_settings(
            self.coordinator.data, self.available_tones or ()
        )
        volume = (
            stored_volume
            if (level := kwargs.get(SirenServiceArgument.VOLUME_LEVEL)) is None
            else catalog.alarm_volume(level)
        )
        if (duration := self._duration(kwargs)) is None:
            duration = stored_duration
        if volume is None or duration is None:
            _LOGGER.debug(
                "%s stores no usable siren settings, the defaults stand in for them",
                self.coordinator.device.info.name,
            )
            volume = volume or catalog.ALARM_DEFAULT_VOLUME
            duration = catalog.ALARM_DEFAULT_DURATION if duration is None else duration
        tone = kwargs.get(SirenServiceArgument.TONE)
        if tone is None and stored_tone is None and self.available_tones:
            _LOGGER.debug(
                "%s stores no siren sound it lists, it plays the one it picks",
                self.coordinator.device.info.name,
            )
        await self._async_call(
            catalog.play_alarm(
                volume=volume,
                duration=duration,
                tone=stored_tone if tone is None else tone,
            ),
            tone,
        )
        await self.coordinator.async_refresh()
        if duration:
            self._async_refresh_in(duration + _END_MARGIN)
        else:
            self._async_cancel_refresh()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop the alarm, then read the hub again."""
        await self._async_send(catalog.STOP_ALARM)
        self._async_cancel_refresh()


class TapoKasaCameraSiren(TapoKasaWriteEntity, TapoKasaSiren):
    """Siren of the camera dialect, switched by its status or by an order."""

    entity_description: TapoKasaCameraSirenEntityDescription

    # Names of the orders the camera refused as unsupported, and the firmware
    # it ran when it did: a new firmware may take them.
    _refused: frozenset[str] = frozenset()
    _firmware: str | None = None

    # Whether the alarm of a camera that does not report it sounds, as the
    # latest order that told its duration left it, None while no order told,
    # and the removal of the callback that ends the duration told.
    _assumed: bool | None = None
    _assumed_end: CALLBACK_TYPE | None = None

    @override
    async def async_added_to_hass(self) -> None:
        """Plan a read of the device for the end of an alarm already sounding."""
        await super().async_added_to_hass()
        self._async_plan_end()

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Cancel the end of the duration an order told, if it is still due."""
        self._async_cancel_assumed_end()
        await super().async_will_remove_from_hass()

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read whether the siren sounds, from the latest timed order if unreported.

        The state stays assumed while the device does not report it.
        """
        super()._apply(snapshot)
        if self._attr_is_on is None:
            self._attr_is_on = self._assumed

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Apply the latest snapshot, then plan a read for the end of the alarm."""
        super()._handle_coordinator_update()
        self._async_plan_end()

    @callback
    def _async_plan_end(self) -> None:
        """Read the device again once a sounding siren is due to stop by itself.

        The latest snapshot decides: a new one replaces the read planned
        after the previous one. A failed refresh plans nothing, since the
        snapshot it leaves is the previous one, even when kept.
        """
        description = self.entity_description
        if (
            not self.coordinator.failures
            and description.sounding(snapshot := self.coordinator.data)
            and (seconds := description.time_left(snapshot))
        ):
            self._async_refresh_in(seconds + _END_MARGIN)
        else:
            self._async_cancel_refresh()

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Store the parameters given as the settings of the siren, then sound it."""
        if settings := self._settings(kwargs):
            await self._async_call(
                TapoKasaRequest(
                    method=catalog.SET_SIREN_CONFIG,
                    params=catalog.nest(*catalog.SIREN_SECTION, value=settings),
                ),
                kwargs.get(SirenServiceArgument.TONE),
            )
        await self._async_sound(True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop the siren."""
        await self._async_sound(False)

    def _settings(self, kwargs: Mapping[str, Any]) -> dict[str, Any]:
        """Return the settings of a camera hub a turn on gives, as the hub writes them.

        The volume is written in the type the hub reports it in, as a text
        when the hub has not told it yet, which is how camera hubs report
        it. A level of 0 has no volume on the scale of the hub and is
        refused.
        """
        duration = self._duration(kwargs)
        volume: int | str | None = None
        if (level := kwargs.get(SirenServiceArgument.VOLUME_LEVEL)) is not None:
            if not level > 0:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="siren_volume_zero"
                )
            volume = hub_volume(level)
            if (
                type(
                    self.coordinator.data.get(
                        catalog.HUB_SIREN_CONFIG, *catalog.SIREN_SETTING_VOLUME
                    )
                )
                is not int
            ):
                volume = str(volume)
        return {
            member: value
            for (member,), value in (
                (catalog.SIREN_SETTING_SOUND, kwargs.get(SirenServiceArgument.TONE)),
                (catalog.SIREN_SETTING_VOLUME, volume),
                (catalog.SIREN_SETTING_DURATION, duration),
            )
            if value is not None
        }

    async def _async_sound(self, sound: bool) -> None:
        """Start or stop the siren, then read the device again.

        A device that reports whether its siren sounds, and a camera paired
        with a hub, which relays no manual order, are switched by the status
        of their siren; any other camera is given an order.
        """
        snapshot = self.coordinator.data
        if (
            self.entity_description.sounding(snapshot) is not None
            or snapshot.info.parent_id
        ):
            await self._async_set(sound)
            return
        self._async_follow_order(
            sound, await async_execute(self.coordinator, self._async_order(sound))
        )
        await self.coordinator.async_refresh()

    @callback
    def _async_follow_order(self, sound: bool, answer: JsonObject) -> None:
        """Show what an order accepted tells of an alarm the camera does not report.

        A start answered with the seconds the alarm sounds shows the siren on
        until they have passed with a margin, then off; a start answered
        without them shows an unknown state again. A stop shows the siren
        off, unless no start ever told its duration, which leaves the state
        unknown.
        """
        self._async_cancel_assumed_end()
        if not sound:
            self._assumed = None if self._assumed is None else False
        elif (seconds := as_integer(answer.get(_TIMER), 1, _LONGEST_TIMER)) is None:
            self._assumed = None
        else:
            self._assumed = True
            self._assumed_end = async_call_later(
                self.hass,
                seconds + _END_MARGIN,
                HassJob(self._async_assumed_over, cancel_on_shutdown=True),
            )
        self._apply(self.coordinator.data)
        self.async_write_ha_state()

    @callback
    def _async_assumed_over(self, _now: datetime) -> None:
        """Show the siren off once the duration an order told has passed."""
        self._assumed_end = None
        self._async_follow_order(False, {})

    @callback
    def _async_cancel_assumed_end(self) -> None:
        """Cancel the end of the duration an order told, if it is still due."""
        if self._assumed_end is not None:
            self._assumed_end()
            self._assumed_end = None

    async def _async_order(self, sound: bool) -> JsonObject:
        """Start or stop the alarm of a camera by the first order it takes.

        The answer of the order taken is returned. A plain refusal of an
        order leads to the next one: a failure of the connection, of the
        credentials or of a hub that relays the order would fail the next
        one just as well, and is raised at once. When every order is
        refused, the first refusal is raised; when the camera refused every
        order as unsupported before, none is sent.
        """
        device = self.coordinator.device
        if (firmware := device.info.sw_version) != self._firmware:
            self._firmware, self._refused = firmware, frozenset()
        description, snapshot = self.entity_description, self.coordinator.data
        first: TapoKasaDeviceError | None = None
        for name in _ORDERS:
            if name in self._refused:
                continue
            request = _order(name, description, snapshot, sound)
            try:
                return await (
                    device.async_native(request.method, request.params or {})
                    if name in _MANUAL_FORMS
                    else device.async_call(request.method, request.params)
                )
            except TapoKasaDeviceError as err:
                if type(err) not in _REFUSALS:
                    raise
                if isinstance(err, _UNSUPPORTED):
                    self._refused |= {name}
                first = first or err
        if first is not None:
            raise first
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="unsupported_setting"
        )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sirens of a device and of the cameras paired with it."""
    async_track_entities(entry, async_add_entities, TapoKasaSmartSiren, SMART_SIRENS)
    async_track_entities(entry, async_add_entities, TapoKasaCameraSiren, CAMERA_SIRENS)
