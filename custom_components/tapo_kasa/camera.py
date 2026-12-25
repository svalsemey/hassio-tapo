"""Camera platform of the Tapo / Kasa integration.

A mains powered camera or doorbell whose config entry holds a camera account
serves its video over RTSP, under that account. It gets one camera entity
per stream it serves: the high definition stream of its main lens, which is
the main entity of the device, the standard definition one, and the same two
for the second lens of a dual-lens camera. The streams are played by the
stream integration of Home Assistant, which also offers them to the WebRTC
provider when one is set up, with the transport the options of the entry
select.

A device without a camera account serves no stream: a battery powered
camera, a camera paired with a hub, or a mains camera configured without
one. It gets a single camera entity that shows stills.

Stills come from the media service of the device, shared by the runtime
data of the entry, which takes them with the main lens. A streaming entity
falls back on a still of its stream when the media service does not answer,
and the entities of the second lens always take their stills from their
stream. A still is taken by a task of the config entry, so that a request
that stops waiting for it does not cut the exchange with the device short;
a request made while a still is being taken waits for that one instead of
asking for another. A camera that has something else to show, the still of
its stream or its latest still, waits for the device a few seconds only,
since the media service may be busy with a recording being downloaded. A
battery powered device is asked for a still no more often than it is read,
the latest still standing in between, since every still wakes it up, and a
device that failed to take one is not asked again for a while. A streaming
entity whose device failed to deliver a still in time several times in a
row takes its stills from its stream for an hour, then asks the device
again: some firmware never answers in time, which would hold every request
for the whole wait.

The camera is on while privacy mode leaves its lens unmasked, and switching
the camera on or off switches privacy mode. Motion detection is the setting
of the device. Both are written the way the switches of the same settings
write them, and read with the reads of those switches, which the camera
listens to besides its own, so that the device is asked for them while the
camera is enabled, whatever other entity of the settings is disabled. The
camera entities also carry the actions of the integration, whose requests
the services module builds.
"""

import asyncio
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import timedelta
import logging
from typing import Any, Final, override

from homeassistant.components import stream
from homeassistant.components.camera import (
    Camera,
    CameraEntityDescription,
    CameraEntityFeature,
)
from homeassistant.components.camera.helper import async_get_stream_image
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .client import TapoKasaError, TapoKasaSnapshot, TapoKasaStream, catalog, rtsp_url
from .const import (
    BATTERY_UPDATE_INTERVAL,
    CONF_RTSP_TRANSPORT,
    CONF_STREAM_USERNAME,
    DEFAULT_RTSP_TRANSPORT,
    DOMAIN,
    MANUFACTURER,
)
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator, TapoKasaDeviceMedia
from .entity import (
    TapoKasaEntity,
    TapoKasaEntityDescription,
    async_track_entities,
    is_root,
    main_lens,
    privacy_off,
    secondary_lenses,
)
from .events import stream_credentials
from .services import (
    async_record_plan_request,
    delete_preset_request,
    save_preset_request,
)
from .switch import SWITCHES, TapoKasaSwitchEntityDescription

_LOGGER = logging.getLogger(__name__)

# Privacy mode, motion detection and the actions are written through the
# single connection of a device, one at a time.
PARALLEL_UPDATES = 1

# Keys of the switch descriptions whose settings the camera shows and writes.
_PRIVACY_MODE: Final = "privacy_mode"
_MOTION_DETECTION: Final = "motion_detection"

# Reads of those settings, which the camera listens to besides its own read:
# a read that answered once is only sent again while an enabled entity
# listens to it, and the camera shows both settings.
_SETTING_READS: Final = frozenset(
    description.query
    for description in SWITCHES
    if description.key in {_PRIVACY_MODE, _MOTION_DETECTION}
)

# Shortest time between two stills of a battery powered device. Each still
# wakes the device up, while the frontend asks a shown camera for a still
# every few seconds: the stills are kept to the pace at which the device is
# read, which is the one its battery is sized for.
_BATTERY_STILL_INTERVAL: Final = BATTERY_UPDATE_INTERVAL

# Shortest time between two stills of a mains powered device: none, a still
# being taken is the only one asked for at a time.
_MAINS_STILL_INTERVAL: Final = timedelta(0)

# Shortest time before a device that failed to take a still is asked again.
# The frontend asks a shown camera for a still every few seconds, each of
# which would otherwise log in to the media service again, even with a
# password the device refuses.
_STILL_RETRY: Final = timedelta(minutes=1)

# Seconds a camera that has something else to show waits for a still of the
# device. Home Assistant gives a still ten seconds, which leaves the stream
# most of them, while a still of the device waits behind any other use of
# its media service, such as a recording being downloaded.
_STILL_WAIT: Final = 4

# Stills of the device a streaming camera asked for and did not get in time,
# in a row, after which its stills come from its stream for a while.
_STILL_FAILURES: Final = 3

# Time during which a streaming camera takes its stills from its stream once
# its device failed to deliver them, before the device is asked again.
_STREAM_STILLS: Final = timedelta(hours=1)


@dataclass(frozen=True, kw_only=True)
class TapoKasaCameraEntityDescription(
    TapoKasaEntityDescription, CameraEntityDescription
):
    """Describe a camera and the stream it plays.

    stream is the RTSP stream of the camera, None for a camera that only
    shows stills. device_still tells whether the stills the device takes
    with its main lens stand for the camera.
    """

    stream: TapoKasaStream | None = None
    device_still: bool = True


def _lensed(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device is a camera or a doorbell."""
    return snapshot.info.lensed


def _streams(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device serves RTSP streams, given a camera account.

    Only a mains powered camera or doorbell reached directly does: a battery
    powered device sleeps between events, and a camera paired with a hub is
    reached through the hub.
    """
    return snapshot.info.streams and is_root(snapshot)


def _streams_second_lens(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device serves the streams of a second lens."""
    return _streams(snapshot) and bool(secondary_lenses(snapshot))


def _shows_stills(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a camera or doorbell serves no stream, given a camera account."""
    return _lensed(snapshot) and not _streams(snapshot)


# Camera of a device that serves no stream, the main entity of the device.
_STILL_CAMERA: Final = TapoKasaCameraEntityDescription(
    key="camera", name=None, query=catalog.DEVICE_INFO, exists_fn=_shows_stills
)

# Cameras of the devices of an entry that holds a camera account. The
# standard definition streams are disabled by default: each one repeats the
# view of a high definition stream, and every enabled camera is shown, and
# asked for stills, on the default dashboard. The second lens shows a view of
# its own, so its high definition stream is enabled. A device that serves no
# stream gets the same camera as without the account, under the same key.
_ACCOUNT_CAMERAS: Final = (
    TapoKasaCameraEntityDescription(
        key="camera",
        name=None,
        query=catalog.DEVICE_INFO,
        exists_fn=_streams,
        stream=TapoKasaStream.HD,
    ),
    TapoKasaCameraEntityDescription(
        key="sd_stream",
        translation_key="sd_stream",
        entity_registry_enabled_default=False,
        query=catalog.DEVICE_INFO,
        exists_fn=_streams,
        stream=TapoKasaStream.SD,
    ),
    TapoKasaCameraEntityDescription(
        key="second_lens",
        translation_key="second_lens",
        query=catalog.DEVICE_INFO,
        exists_fn=_streams_second_lens,
        stream=TapoKasaStream.SECOND_HD,
        device_still=False,
    ),
    TapoKasaCameraEntityDescription(
        key="second_lens_sd_stream",
        translation_key="second_lens_sd_stream",
        entity_registry_enabled_default=False,
        query=catalog.DEVICE_INFO,
        exists_fn=_streams_second_lens,
        stream=TapoKasaStream.SECOND_SD,
        device_still=False,
    ),
    _STILL_CAMERA,
)

# Camera of the devices of an entry without a camera account.
_CAMERAS: Final = (replace(_STILL_CAMERA, exists_fn=_lensed),)


def _setting(
    snapshot: TapoKasaSnapshot, key: str
) -> TapoKasaSwitchEntityDescription | None:
    """Return the switch description of a setting a device reports, if any."""
    return next(
        (
            description
            for description in SWITCHES
            if description.key == key
            and description.applies(snapshot)
            and description.reported(snapshot)
        ),
        None,
    )


@callback
def _async_applied_elsewhere() -> None:
    """Leave an update to the listener of the camera, which applies every update."""


async def _async_take_still(media: TapoKasaDeviceMedia) -> bytes:
    """Take a still with the media service of a device."""
    return await media.session.async_snapshot(
        user_id=await media.recordings.async_user_id()
    )


class TapoKasaCamera(TapoKasaEntity, Camera):
    """Camera showing the stream or the stills of a device."""

    entity_description: TapoKasaCameraEntityDescription

    _attr_brand = MANUFACTURER

    def __init__(
        self,
        coordinator: TapoKasaCoordinator,
        description: TapoKasaEntityDescription,
        member: str | None = None,
    ) -> None:
        """Initialize the camera and the options of its stream.

        The firmware stamps its RTSP packets with times that jump, which the
        stream worker cannot put in order, so the packets are stamped with
        their arrival time instead.
        """
        super().__init__(coordinator, description, member)
        Camera.__init__(self)
        self.stream_options = {
            stream.CONF_RTSP_TRANSPORT: coordinator.config_entry.options.get(
                CONF_RTSP_TRANSPORT, DEFAULT_RTSP_TRANSPORT
            ),
            stream.CONF_USE_WALLCLOCK_AS_TIMESTAMPS: True,
        }
        # Latest still of the device, None before the first or after a failure.
        self._still: bytes | None = None
        # When the device may be asked for the next still, and the shortest
        # time between the end of a still and the next one.
        self._still_due = dt_util.utcnow()
        self._still_interval = (
            _BATTERY_STILL_INTERVAL
            if coordinator.device.info.battery_powered
            else _MAINS_STILL_INTERVAL
        )
        # Task of the config entry taking the latest still, None before any.
        self._still_task: asyncio.Task[None] | None = None
        # Stills asked for and not delivered in time, in a row, and until
        # when the stills come from the stream instead.
        self._still_failures = 0
        self._stream_stills_until = dt_util.utcnow()

    @property
    @override
    def available(self) -> bool:
        """Return False when the device or the stream of the camera is out of reach."""
        return super().available and (self.stream is None or self.stream.available)

    @override
    async def async_added_to_hass(self) -> None:
        """Listen to the reads of the settings the camera shows as well.

        These listeners only tell the coordinator which reads the camera
        needs: every update reaches the camera through its own listener.
        """
        await super().async_added_to_hass()
        for query in _SETTING_READS:
            self.async_on_remove(
                self.coordinator.async_add_listener(_async_applied_elsewhere, query)
            )

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read privacy mode, motion detection and the model of the device.

        The camera can be switched on and off once the device reports its
        privacy mode.
        """
        motion = _setting(snapshot, _MOTION_DETECTION)
        self._attr_is_on = privacy_off(snapshot)
        self._attr_model = snapshot.info.model
        self._attr_motion_detection_enabled = (
            motion is not None and motion.value(snapshot) == motion.on_value
        )
        self._attr_supported_features = (
            CameraEntityFeature.STREAM
            if self.entity_description.stream is not None
            else CameraEntityFeature(0)
        ) | (
            CameraEntityFeature.ON_OFF
            if _setting(snapshot, _PRIVACY_MODE) is not None
            else CameraEntityFeature(0)
        )

    @override
    async def stream_source(self) -> str | None:
        """Return the RTSP address of the stream, camera account included."""
        if (path := self.entity_description.stream) is None or (
            account := stream_credentials(data := self.coordinator.config_entry.data)
        ) is None:
            return None
        return rtsp_url(data[CONF_HOST], account, path)

    @override
    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return a still of the camera, from the device or from the stream.

        A streaming camera whose device failed to deliver its stills lately
        takes them from its stream without asking the device.
        """
        description = self.entity_description
        image = (
            await self._async_device_still()
            if description.device_still
            and dt_util.utcnow() >= self._stream_stills_until
            else None
        )
        if image is None and description.stream is not None:
            return await async_get_stream_image(self, width=width, height=height)
        return image

    async def _async_device_still(self) -> bytes | None:
        """Return the latest still of the device, taking a new one when due.

        A still being taken is waited for rather than asked for again. The
        wait is shielded: a request that stops waiting leaves the still to
        be taken for the next one. A streaming camera stops waiting after a
        few seconds and gives no still, so that its stream stands in, and
        so does a camera that has an older still, which it gives instead.
        The request that asked a streaming camera for a still counts whether
        it got it in time.
        """
        if asked := (task := self._still_task) is None or (
            task.done() and dt_util.utcnow() >= self._still_due
        ):
            task = self._still_task = (
                self.coordinator.config_entry.async_create_background_task(
                    self.hass,
                    self._async_refresh_still(),
                    f"{DOMAIN} still {self.entity_id}",
                )
            )
        if self.entity_description.stream is None:
            with suppress(TimeoutError):
                async with asyncio.timeout(
                    None if self._still is None else _STILL_WAIT
                ):
                    await asyncio.shield(task)
            return self._still
        image: bytes | None = None
        with suppress(TimeoutError):
            async with asyncio.timeout(_STILL_WAIT):
                await asyncio.shield(task)
                image = self._still
        if asked:
            self._count_still(image is not None)
        return image

    def _count_still(self, delivered: bool) -> None:
        """Count a still of the device a streaming camera asked for, got in time or not.

        A still delivered clears the count. The failures reaching the limit
        have the stills taken from the stream for a while, after which a
        single failure more starts that while again, until a still is
        delivered.
        """
        self._still_failures = 0 if delivered else self._still_failures + 1
        if self._still_failures >= _STILL_FAILURES:
            self._stream_stills_until = dt_util.utcnow() + _STREAM_STILLS
            _LOGGER.debug(
                "The device of %s did not deliver %s stills in a row in time, the"
                " stills of the camera come from its stream until %s",
                self.entity_id,
                self._still_failures,
                self._stream_stills_until,
            )

    async def _async_refresh_still(self) -> None:
        """Take a still with the media service of the device and keep it.

        A failure leaves no still, so that a streaming camera falls back on
        its stream rather than on an older still, and the device is not
        asked again before the retry delay. A refused password does not
        start the reauthentication of the entry: the media service answers
        apart from the connection the coordinator checks.
        """
        entry = self.coordinator.config_entry
        try:
            self._still = await _async_take_still(
                await entry.runtime_data.media.async_get(entry, self.coordinator)
            )
        except (TapoKasaError, HomeAssistantError) as err:
            _LOGGER.debug(
                "No still from the media service of %s: %s", self.entity_id, err
            )
            self._still = None
            self._still_due = dt_util.utcnow() + max(self._still_interval, _STILL_RETRY)
        else:
            self._still_due = dt_util.utcnow() + self._still_interval

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Stop taking a still once the camera is gone."""
        if self._still_task is not None:
            self._still_task.cancel()
        await super().async_will_remove_from_hass()

    @override
    async def async_turn_on(self) -> None:
        """Switch privacy mode off, which unmasks the lens."""
        await self._async_switch(_PRIVACY_MODE, False)

    @override
    async def async_turn_off(self) -> None:
        """Switch privacy mode on, which masks the lens."""
        await self._async_switch(_PRIVACY_MODE, True)

    @override
    async def async_enable_motion_detection(self) -> None:
        """Switch motion detection on."""
        await self._async_switch(_MOTION_DETECTION, True)

    @override
    async def async_disable_motion_detection(self) -> None:
        """Switch motion detection off."""
        await self._async_switch(_MOTION_DETECTION, False)

    async def _async_switch(self, key: str, enabled: bool) -> None:
        """Write a setting the way its switch writes it, then read the device again."""
        if (setting := _setting(snapshot := self.coordinator.data, key)) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="camera_setting_unsupported",
            )
        await self._async_write(
            setting,
            setting.switch_request(
                enabled, snapshot, None, main_lens(self.coordinator.device.lenses)
            ),
        )

    async def async_save_preset(self, name: str) -> None:
        """Save the current position of the motor as a preset."""
        await self._async_send(save_preset_request(self.coordinator.data, name))

    async def async_delete_preset(self, preset: str) -> None:
        """Delete a preset, given by identifier or by name."""
        await self._async_send(delete_preset_request(self.coordinator.data, preset))

    async def async_set_record_plan(
        self, enabled: bool, **days: Sequence[Mapping[str, Any]]
    ) -> None:
        """Write the recording schedule, changing the days given."""
        await self._async_send(
            await async_record_plan_request(self.coordinator, enabled, days)
        )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the cameras of a device and of the cameras paired with it."""
    async_track_entities(
        entry,
        async_add_entities,
        TapoKasaCamera,
        _ACCOUNT_CAMERAS if CONF_STREAM_USERNAME in entry.data else _CAMERAS,
    )
