"""Binary sensor platform of the Tapo / Kasa integration.

A binary sensor shows one detection of a mains powered camera or doorbell,
as the device sends it through its ONVIF events: motion, a person, a
vehicle, a pet, a line crossed, an intrusion, tampering, and a package
delivered or picked up. The sensors listen to the event manager of the
entry, which only exists when the entry has the camera account. The
manager holds its subscription while at least one sensor of the entry is
enabled: disabling them all stops it.

A device gets the sensors of the detections it supports, which the reads of
its detection settings tell, or the components it negotiated for the
detections that have no such read. The setting itself does not matter: a
detection turned off in the Tapo app simply never fires.

A sensor is on while one of the properties of its detection is: a device
reports a detection once per lens and per rule. Most detections are reported
with their end. The ones that are instantaneous by nature, a line crossed or
a package, are turned off after a delay unless the device reports their end
first, and the state the device resends at each subscription or renewal
never counts as a new one. A sensor is unavailable while the subscription
does not work, and its detections are forgotten meanwhile, since the device
sends them again with the next subscription, before the sensor is available
again.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Final, override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .client import TapoKasaOnvifDetection, catalog
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator
from .entity import TapoKasaEntity, TapoKasaEntityDescription, async_track_entities
from .events import (
    TapoKasaDetectionSource,
    TapoKasaDetectionUpdate,
    TapoKasaEventManager,
)

# The sensors only follow the events the device pushes; nothing is polled.
PARALLEL_UPDATES = 0

# Time a detection the device reports without its end stays on, extended by
# each new detection.
_PULSE: Final = timedelta(seconds=30)


@dataclass(frozen=True, kw_only=True)
class TapoKasaBinarySensorEntityDescription(
    TapoKasaEntityDescription, BinarySensorEntityDescription
):
    """Describe the sensor of one ONVIF detection.

    The key is the value of the detection in the topic table of the client. The
    read and the component tell whether the device supports the detection.
    With an off delay, the detection is instantaneous: the sensor turns off
    once the delay has passed since the last detection.
    """

    off_delay: timedelta | None = None


# Detection sensors, each for the devices that support the detection. The
# detections that rarely fire are disabled by default.
BINARY_SENSORS: Final = (
    TapoKasaBinarySensorEntityDescription(
        key="motion",
        translation_key="motion",
        device_class=BinarySensorDeviceClass.MOTION,
        query=catalog.MOTION_DETECTION,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="person",
        translation_key="person",
        device_class=BinarySensorDeviceClass.MOTION,
        query=catalog.PERSON_DETECTION,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="vehicle",
        translation_key="vehicle",
        device_class=BinarySensorDeviceClass.MOTION,
        query=catalog.VEHICLE_DETECTION,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="pet",
        translation_key="pet",
        device_class=BinarySensorDeviceClass.MOTION,
        query=catalog.PET_DETECTION,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="line_crossing",
        translation_key="line_crossing",
        device_class=BinarySensorDeviceClass.MOTION,
        entity_registry_enabled_default=False,
        query=catalog.LINE_CROSSING_DETECTION,
        off_delay=_PULSE,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="intrusion",
        translation_key="intrusion",
        device_class=BinarySensorDeviceClass.OCCUPANCY,
        entity_registry_enabled_default=False,
        query=catalog.DEVICE_INFO,
        component="intrusionDetection",
    ),
    TapoKasaBinarySensorEntityDescription(
        key="tamper",
        translation_key="tamper",
        device_class=BinarySensorDeviceClass.TAMPER,
        entity_registry_enabled_default=False,
        query=catalog.TAMPER_DETECTION,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="package_delivery",
        translation_key="package_delivery",
        query=catalog.DEVICE_INFO,
        component="packageDetection",
        off_delay=_PULSE,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="package_pickup",
        translation_key="package_pickup",
        entity_registry_enabled_default=False,
        query=catalog.DEVICE_INFO,
        component="packageDetection",
        off_delay=_PULSE,
    ),
)


class TapoKasaBinarySensor(TapoKasaEntity, BinarySensorEntity):
    """Sensor of one detection, driven by the events of the device."""

    entity_description: TapoKasaBinarySensorEntityDescription

    _attr_is_on = False

    def __init__(
        self,
        coordinator: TapoKasaCoordinator,
        description: TapoKasaBinarySensorEntityDescription,
        member: str | None = None,
        *,
        events: TapoKasaEventManager,
    ) -> None:
        """Initialize the sensor of a detection, fed by the event manager."""
        super().__init__(coordinator, description, member)
        self._events = events
        # Property of the detection -> whether it is detecting.
        self._detections: dict[TapoKasaDetectionSource, bool] = {}
        self._clear_later: CALLBACK_TYPE | None = None

    @property
    @override
    def available(self) -> bool:
        """Return True while the subscription to the events works.

        The events do not depend on the control channel, so the sensor stays
        available while the readings of the device fail.
        """
        return self._events.available

    @override
    async def async_added_to_hass(self) -> None:
        """Listen to the detection and to the availability of the events."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._events.async_listen(
                TapoKasaOnvifDetection(self.entity_description.key),
                self._async_handle_update,
            )
        )
        self.async_on_remove(
            self._events.async_listen_availability(self._async_handle_availability)
        )
        self.async_on_remove(self._async_cancel_clear)

    @callback
    def _async_handle_update(self, update: TapoKasaDetectionUpdate) -> None:
        """Apply what one message tells about the detection.

        A detection without a reported end turns on at each new detection,
        which restarts its delay, and the state resent at a subscription or a
        renewal does not turn it on.
        """
        if (delay := self.entity_description.off_delay) is None or not (
            update.detected
        ):
            self._detections[update.source] = update.detected
        elif update.initial:
            return
        else:
            self._detections[update.source] = True
            self._async_cancel_clear()
            self._clear_later = async_call_later(
                self.hass, delay, HassJob(self._async_clear, cancel_on_shutdown=True)
            )
        self._async_publish()

    @callback
    def _async_handle_availability(self) -> None:
        """Publish a change of availability, forgetting the detections on a loss."""
        if not self._events.available:
            self._detections.clear()
        self._async_publish()

    @callback
    def _async_clear(self, _now: datetime) -> None:
        """Turn the detection off once its delay has passed."""
        self._clear_later = None
        self._detections.clear()
        self._async_publish()

    @callback
    def _async_publish(self) -> None:
        """Publish the state, on while a property of the detection is on."""
        if not (is_on := any(self._detections.values())):
            self._async_cancel_clear()
        self._attr_is_on = is_on
        self.async_write_ha_state()

    @callback
    def _async_cancel_clear(self) -> None:
        """Cancel the delay planned to turn the detection off, if any."""
        if self._clear_later is not None:
            self._clear_later()
            self._clear_later = None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of the detections the events of the entry report."""
    if (events := entry.runtime_data.events) is not None:
        async_track_entities(
            entry,
            async_add_entities,
            partial(TapoKasaBinarySensor, events=events),
            BINARY_SENSORS,
        )
