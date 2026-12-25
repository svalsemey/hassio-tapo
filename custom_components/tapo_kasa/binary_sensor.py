"""Binary sensor platform of the Tapo / Kasa integration.

A binary sensor shows one state of a device that is either on or off. Most
of them are read by the coordinator of the device: the overheating of a hub
and the connection of a device to the vendor cloud, and for the devices a
hub pairs over its sub-GHz radio a low battery, the motion, the opening or
the water a sensor detects, whether a reading is outside its comfort range,
the state of a radiator valve and the settings of a button or a valve that
only the Tapo app changes. Most readings of a paired device come from the
entry its hub lists it with, which the hub refreshes every few seconds. A
camera a camera hub lists apart from its child list gets the settings the
hub keeps for it, from the entry the hub lists it with: recording to the
storage of the hub, continuous recording and a backup Wi-Fi network.

A device spells a state as a JSON boolean, a value of a closed list or a
number, and a sensor reads anything else as an unknown state rather than a
wrong one. A device gets a sensor when it has the component of the state,
or reports the member that holds it, never because of its model.

The other sensors show one detection of a mains powered camera or doorbell,
as the device sends it through its ONVIF events: motion, a person, a
vehicle, a pet, a line crossed, an intrusion, tampering, and a package
delivered or picked up. They listen to the event manager of the entry,
which only exists when the entry has the camera account. The manager holds
its subscription while at least one sensor of the entry is enabled:
disabling them all stops it.

A device gets the sensors of the detections it supports, which the reads of
its detection settings tell, or the components it negotiated for the
detections that have no such read. The setting itself does not matter: a
detection turned off in the Tapo app simply never fires.

A detection sensor is on while one of the properties of its detection is: a
device reports a detection once per lens and per rule. Most detections are
reported with their end. The ones that are instantaneous by nature, a line
crossed or a package, are turned off after a delay unless the device reports
their end first, and the state the device resends at each subscription or
renewal never counts as a new one. The end of a vehicle or a pet is never
reported by some firmware: those sensors turn off once a minute has passed
since the last detection without any end, which is logged, unless the
device reports the end first. A detection sensor is unavailable while the
subscription does not work, and its detections are forgotten meanwhile,
since the device sends them again with the next subscription, before the
sensor is available again.

A detection sensor keeps only the properties that are detecting, and at
most a fixed number of them: beyond it, the property reported the longest
ago is forgotten and a warning tells it once, so that a device that names a
new property in each message neither fills the memory nor slows each
update.
"""

from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
import logging
from typing import Any, Final, override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .client import (
    CONTACT_SENSOR_KINDS,
    LEAK_SENSOR_KINDS,
    MOTION_SENSOR_KINDS,
    THERMOSTAT_KINDS,
    TapoKasaLeakStatus,
    TapoKasaOnvifDetection,
    TapoKasaSnapshot,
    TapoKasaTrvState,
    as_object,
    catalog,
    log_unknown,
)
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator
from .entity import (
    TapoKasaEntity,
    TapoKasaEntityDescription,
    async_track_entities,
    integer,
    measurement,
    valve_states,
)
from .events import (
    TapoKasaDetectionSource,
    TapoKasaDetectionUpdate,
    TapoKasaEventManager,
)

_LOGGER = logging.getLogger(__name__)

# Read-only entities fed by the coordinator or by the events the device
# pushes: nothing is sent per entity.
PARALLEL_UPDATES = 0

# Time a detection the device reports without its end stays on, extended by
# each new detection.
_PULSE: Final = timedelta(seconds=30)

# Time a detection whose end some firmware never reports stays on after the
# last detection without any end, longer than a vehicle or a pet usually
# stays in view.
_SAFETY_END: Final = timedelta(seconds=60)

# Properties of one detection a sensor keeps while they detect, far more than
# the lenses and rules of a camera: the source items of a message come from
# the device, so that their number is bounded here.
_PROPERTY_LIMIT: Final = 16

# Code of the connection of a device to the vendor cloud when it works. Any
# other code is an error of the connection.
_CLOUD_CONNECTED: Final = 0

# Members of the entry of a paired device that tell its battery is low,
# spelled by sensors and buttons, then by battery light switches.
_BATTERY_LOW: Final = (catalog.LOW_BATTERY, "is_low")

# Members of the entry of a contact sensor that tell it is open, as current
# firmware spells it, then as some earlier firmware did.
_OPEN: Final = ("open", "is_open")

# Texts by which the camera dialect spells a setting turned on and off.
_POSITIONS: Final = {catalog.on_off(True): True, catalog.on_off(False): False}

# State of a water leak sensor -> whether water is there.
_WATER: Final = {
    TapoKasaLeakStatus.NORMAL: False,
    TapoKasaLeakStatus.WATER_LEAK: True,
    TapoKasaLeakStatus.WATER_DRY: False,
}


def _flag(value: Any) -> bool | None:
    """Return a JSON boolean, None for anything else.

    A number is no boolean, even though Python and some firmware count 0
    and 1 as one.
    """
    return value if type(value) is bool else None


def _setting(value: Any) -> bool | None:
    """Return a setting spelled as a JSON boolean or as on or off.

    Anything else gives None.
    """
    return _POSITIONS.get(value) if isinstance(value, str) else _flag(value)


def _first_flag(members: tuple[str, ...], entry: Any) -> bool | None:
    """Return the first boolean among members of an entry, None without any."""
    return next(
        (
            value
            for member in members
            if (value := _flag(as_object(entry).get(member))) is not None
        ),
        None,
    )


def _lists_any(members: tuple[str, ...], snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether the entry of a paired device holds one of some members."""
    return any(
        snapshot.get(catalog.CHILD_ENTRY, member) is not None for member in members
    )


def _cloud_connected(status: Any) -> bool | None:
    """Tell whether a device reaches the vendor cloud, from the code it reports."""
    return None if (code := integer(status)) is None else code == _CLOUD_CONNECTED


def _water(status: Any) -> bool | None:
    """Tell whether a leak sensor detects water, None for a state not known."""
    with suppress(ValueError):
        return _WATER.get(TapoKasaLeakStatus(status))
    return None


def _uncomfortable(deviation: Any) -> bool | None:
    """Tell whether a reading is outside its comfort range, from its deviation.

    A sensor reports how far the reading is beyond the range, and 0 inside
    it. A value that is no measurement is no deviation.
    """
    return None if (number := measurement(deviation)) is None else number != 0


def _listed(state: TapoKasaTrvState, states: Any) -> bool | None:
    """Tell whether a radiator valve lists a state, None without a list."""
    return None if (known := valve_states(states)) is None else state in known


@dataclass(frozen=True, kw_only=True)
class TapoKasaBinarySensorEntityDescription(
    TapoKasaEntityDescription, BinarySensorEntityDescription
):
    """Describe a binary sensor and how its state is read from the wire."""


@dataclass(frozen=True, kw_only=True)
class TapoKasaDetectionEntityDescription(TapoKasaBinarySensorEntityDescription):
    """Describe the sensor of one ONVIF detection.

    The key is the value of the detection in the topic table of the client. The
    read and the component tell whether the device supports the detection.
    With an off delay, the detection is instantaneous: the sensor turns off
    once the delay has passed since the last detection. With an end timeout,
    the end of the detection may never come: the sensor turns off once the
    timeout has passed since the last detection without any end.
    """

    off_delay: timedelta | None = None
    end_timeout: timedelta | None = None


# Binary sensors polled with the device, each created when the device
# reports its state. The main state of a sensor paired with a hub is the
# device itself, hence its name.
BINARY_SENSORS: Final = (
    TapoKasaBinarySensorEntityDescription(
        key="overheated",
        translation_key="overheated",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.SMART_INFO,
        path=("overheated",),
        value_fn=_flag,
    ),
    # Whether a device reaches the vendor cloud, which the Tapo app, the
    # voice assistants and the firmware updates need.
    TapoKasaBinarySensorEntityDescription(
        key="cloud_connection",
        translation_key="cloud_connection",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.SMART_CLOUD,
        path=("status",),
        value_fn=_cloud_connected,
    ),
    # Low battery of a paired device, which tells the battery to change
    # before the device drops out.
    TapoKasaBinarySensorEntityDescription(
        key="battery_low",
        translation_key="battery_low",
        device_class=BinarySensorDeviceClass.BATTERY,
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.CHILD_ENTRY,
        exists_fn=partial(_lists_any, _BATTERY_LOW),
        value_fn=partial(_first_flag, _BATTERY_LOW),
    ),
    TapoKasaBinarySensorEntityDescription(
        key="motion",
        name=None,
        device_class=BinarySensorDeviceClass.MOTION,
        query=catalog.CHILD_ENTRY,
        path=("detected",),
        kinds=MOTION_SENSOR_KINDS,
        value_fn=_flag,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="contact",
        name=None,
        device_class=BinarySensorDeviceClass.DOOR,
        query=catalog.CHILD_ENTRY,
        kinds=CONTACT_SENSOR_KINDS,
        exists_fn=partial(_lists_any, _OPEN),
        value_fn=partial(_first_flag, _OPEN),
    ),
    TapoKasaBinarySensorEntityDescription(
        key="moisture",
        name=None,
        device_class=BinarySensorDeviceClass.MOISTURE,
        query=catalog.CHILD_ENTRY,
        path=(catalog.LEAK_STATUS,),
        kinds=LEAK_SENSOR_KINDS,
        value_fn=_water,
    ),
    # Whether the leak sensor sounds its alarm, which the Tapo app stops.
    TapoKasaBinarySensorEntityDescription(
        key="leak_alarm",
        translation_key="leak_alarm",
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=("in_alarm",),
        kinds=LEAK_SENSOR_KINDS,
        value_fn=_flag,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="temperature_warning",
        translation_key="temperature_warning",
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=(catalog.TEMPERATURE_DEVIATION,),
        component=catalog.TEMPERATURE_COMFORT_COMPONENT,
        value_fn=_uncomfortable,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="humidity_warning",
        translation_key="humidity_warning",
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=(catalog.HUMIDITY_DEVIATION,),
        component=catalog.HUMIDITY_COMFORT_COMPONENT,
        value_fn=_uncomfortable,
    ),
    # Whether a button tells a double press apart, set in the Tapo app.
    TapoKasaBinarySensorEntityDescription(
        key="double_press",
        translation_key="double_press",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.SMART_DOUBLE_CLICK,
        path=("enable",),
        value_fn=_flag,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="valve_error",
        translation_key="valve_error",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.CHILD_ENTRY,
        path=(catalog.VALVE_STATES,),
        kinds=THERMOSTAT_KINDS,
        value_fn=partial(_listed, TapoKasaTrvState.ERROR),
    ),
    TapoKasaBinarySensorEntityDescription(
        key="summer_mode",
        translation_key="summer_mode",
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=(catalog.VALVE_STATES,),
        kinds=THERMOSTAT_KINDS,
        component="shutdown_mode",
        value_fn=partial(_listed, TapoKasaTrvState.SUMMER_MODE),
    ),
    # Whether a radiator valve regulates on another sensor paired with the
    # same hub rather than on its own.
    TapoKasaBinarySensorEntityDescription(
        key="external_sensor",
        translation_key="external_sensor",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        query=catalog.SMART_TEMP_CORRECTION,
        path=("using_other_temp_sensor",),
        value_fn=_flag,
    ),
    TapoKasaBinarySensorEntityDescription(
        key="boost",
        translation_key="boost",
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=("boost",),
        component=catalog.BOOST_COMPONENT,
        value_fn=_flag,
    ),
    # The hold mode is read from its own member, which the valve reports
    # whether or not it repeats the mode among its states.
    TapoKasaBinarySensorEntityDescription(
        key="hold",
        translation_key="hold",
        entity_registry_enabled_default=False,
        query=catalog.CHILD_ENTRY,
        path=("hold_on",),
        component=catalog.HOLD_COMPONENT,
        value_fn=_flag,
    ),
    # Settings a camera hub keeps for a camera it lists apart from its child
    # list: whether the camera records to the storage of the hub, whether it
    # records around the clock, and whether it may fall back on a backup
    # Wi-Fi network. Their meaning and the spelling of their values come
    # from a single report and are unconfirmed, so the sensors are disabled
    # by default.
    *(
        TapoKasaBinarySensorEntityDescription(
            key=key,
            translation_key=key,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            query=catalog.GENERAL_ENTRY,
            path=(member,),
            value_fn=_setting,
        )
        for key, member in (
            ("hub_recording", "hub_storage_enabled"),
            ("continuous_recording", "plan_24h_record"),
            ("backup_wifi", "wifi_backup_enabled"),
        )
    ),
)

# Detection sensors, each for the devices that support the detection. The
# detections that rarely fire are disabled by default.
DETECTIONS: Final = (
    TapoKasaDetectionEntityDescription(
        key="motion",
        translation_key="motion",
        device_class=BinarySensorDeviceClass.MOTION,
        query=catalog.MOTION_DETECTION,
    ),
    TapoKasaDetectionEntityDescription(
        key="person",
        translation_key="person",
        device_class=BinarySensorDeviceClass.MOTION,
        query=catalog.PERSON_DETECTION,
    ),
    TapoKasaDetectionEntityDescription(
        key="vehicle",
        translation_key="vehicle",
        device_class=BinarySensorDeviceClass.MOTION,
        query=catalog.VEHICLE_DETECTION,
        end_timeout=_SAFETY_END,
    ),
    TapoKasaDetectionEntityDescription(
        key="pet",
        translation_key="pet",
        device_class=BinarySensorDeviceClass.MOTION,
        query=catalog.PET_DETECTION,
        end_timeout=_SAFETY_END,
    ),
    TapoKasaDetectionEntityDescription(
        key="line_crossing",
        translation_key="line_crossing",
        device_class=BinarySensorDeviceClass.MOTION,
        entity_registry_enabled_default=False,
        query=catalog.LINE_CROSSING_DETECTION,
        off_delay=_PULSE,
    ),
    TapoKasaDetectionEntityDescription(
        key="intrusion",
        translation_key="intrusion",
        device_class=BinarySensorDeviceClass.OCCUPANCY,
        entity_registry_enabled_default=False,
        query=catalog.DEVICE_INFO,
        component="intrusionDetection",
    ),
    TapoKasaDetectionEntityDescription(
        key="tamper",
        translation_key="tamper",
        device_class=BinarySensorDeviceClass.TAMPER,
        entity_registry_enabled_default=False,
        query=catalog.TAMPER_DETECTION,
    ),
    TapoKasaDetectionEntityDescription(
        key="package_delivery",
        translation_key="package_delivery",
        query=catalog.DEVICE_INFO,
        component="packageDetection",
        off_delay=_PULSE,
    ),
    TapoKasaDetectionEntityDescription(
        key="package_pickup",
        translation_key="package_pickup",
        entity_registry_enabled_default=False,
        query=catalog.DEVICE_INFO,
        component="packageDetection",
        off_delay=_PULSE,
    ),
)


class TapoKasaBinarySensor(TapoKasaEntity, BinarySensorEntity):
    """Binary sensor showing one state a device reports."""

    entity_description: TapoKasaBinarySensorEntityDescription

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read whether the sensor is on, None for a state it cannot read."""
        self._attr_is_on = self._value(snapshot)


class TapoKasaDetectionBinarySensor(TapoKasaEntity, BinarySensorEntity):
    """Sensor of one detection, driven by the events of the device."""

    entity_description: TapoKasaDetectionEntityDescription

    _attr_is_on = False

    def __init__(
        self,
        coordinator: TapoKasaCoordinator,
        description: TapoKasaDetectionEntityDescription,
        member: str | None = None,
        *,
        events: TapoKasaEventManager,
    ) -> None:
        """Initialize the sensor of a detection, fed by the event manager."""
        super().__init__(coordinator, description, member)
        self._events = events
        # Properties of the detection that are detecting, the one reported
        # the longest ago first.
        self._detecting: dict[TapoKasaDetectionSource, None] = {}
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

        An instantaneous detection turns on at each new detection, which
        restarts its delay, and the state resent at a subscription or a
        renewal does not turn it on. A detection whose end may never come
        restarts its timeout at each detection, the resent state included.
        """
        description = self.entity_description
        if update.detected and update.resent and description.off_delay is not None:
            return
        self._async_record(update)
        if update.detected and (
            delay := description.off_delay or description.end_timeout
        ):
            self._async_cancel_clear()
            self._clear_later = async_call_later(
                self.hass, delay, HassJob(self._async_clear, cancel_on_shutdown=True)
            )
        self._async_publish()

    @callback
    def _async_record(self, update: TapoKasaDetectionUpdate) -> None:
        """Record whether a property of the detection is detecting.

        A property that stops detecting is forgotten, and one that detects
        moves to the end of the order. Beyond the limit, the property
        reported the longest ago is forgotten, which is logged once.
        """
        self._detecting.pop(update.source, None)
        if not update.detected:
            return
        self._detecting[update.source] = None
        if len(self._detecting) > _PROPERTY_LIMIT:
            del self._detecting[next(iter(self._detecting))]
            log_unknown(
                _LOGGER,
                "%s reports detection %s by more than %s properties at once, "
                "the oldest forgotten",
                self.coordinator.name,
                self.entity_description.key,
                _PROPERTY_LIMIT,
                level=logging.WARNING,
            )

    @callback
    def _async_handle_availability(self) -> None:
        """Publish a change of availability, forgetting the detections on a loss."""
        if not self._events.available:
            self._detecting.clear()
        self._async_publish()

    @callback
    def _async_clear(self, _now: datetime) -> None:
        """Turn the detection off once its delay or its timeout has passed.

        A detection ended by its timeout is logged, since the device did not
        report the end.
        """
        self._clear_later = None
        if self.entity_description.off_delay is None:
            _LOGGER.debug(
                "%s reported no end of detection %s, turning it off",
                self.coordinator.name,
                self.entity_description.key,
            )
        self._detecting.clear()
        self._async_publish()

    @callback
    def _async_publish(self) -> None:
        """Publish the state, on while a property of the detection is on."""
        if not (is_on := bool(self._detecting)):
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
    """Set up the binary sensors of a device and of the devices paired with it.

    The detection sensors only exist with the event manager of the entry.
    """
    async_track_entities(
        entry, async_add_entities, TapoKasaBinarySensor, BINARY_SENSORS
    )
    if (events := entry.runtime_data.events) is not None:
        async_track_entities(
            entry,
            async_add_entities,
            partial(TapoKasaDetectionBinarySensor, events=events),
            DETECTIONS,
        )
