"""Event platform of the Tapo / Kasa integration.

A doorbell gets one event entity, of the doorbell device class, which fires a
ring each time its button is pressed. This holds for a doorbell reached
directly and for one paired with a camera hub, whose entity belongs to the
device of the doorbell.

A ring is learned in two ways. When its button is pressed, a doorbell
announces it by a datagram, which the ring listener the entry registers
with hands to the entity. The doorbells are also read at each refresh of
their coordinator, and the last alarm a doorbell reports tells a ring the
announcement did not bring, such as one sent while the socket could not be
opened.

A ring is fired once. The last alarm a doorbell reports when its entity is
created, after a restart included, is history: only a change of it is a new
alarm. A ring already fired on its announcement is not fired again when the
next change of the last alarm reports it, and an announcement that arrives
just after the last alarm reported a ring is that same ring.

Each ring carries the time of the press, in ISO 8601: the time the
announcement arrived, or the time of the last alarm that reported the ring.
A ring learned from the last alarm may be minutes old, from a doorbell read
only every few minutes or read late after failed reads, and its time tells
so.

The announcement of a hub tells that one of its doorbells rang, not which
one. When the hub has a single doorbell, the ring is fired on it at once.
With several, each of them is read at once, and the ring is fired on the one
whose last alarm reports it, which its entity tells back to the ring
announcements. A doorbell whose firmware does not report its rings in its
last alarm therefore loses the rings it announces through a hub it shares
with another doorbell, and that loss is warned about once, when every
doorbell was read without a failure.

A device a hub pairs over its sub-GHz radio gets one event entity per
function whose events the hub keeps in its trigger log, with one event type
per kind of entry: the presses and the turns of the dial of a button, which
is named after its device, the detections of a motion sensor, the openings
of a contact sensor, the leaks of a leak sensor, the comfort alerts of a
temperature and humidity sensor, and the presses on a battery light switch
with the state they set. A turn carries its angle. Only the buttons are
enabled by default: the state of a sensor already comes with every refresh
of its hub, and every enabled event entity costs reads of its log.

These entities register their device with the poller of the trigger logs of
the hub when they are added, so that a disabled entity costs no read, and
the poller hands them the new entries of the log, oldest first. Each entry
the entity knows fires its event; an entry of another name, or one whose
parameters make no event, fires nothing and is logged once at debug level.
What the log held before the entity registered is never fired.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from functools import partial
import logging
from typing import Any, Final, NamedTuple, override

from homeassistant.components.event import (
    DoorbellEventType,
    EventDeviceClass,
    EventEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .client import (
    BUTTON_KINDS,
    CLIMATE_SENSOR_KINDS,
    CONTACT_SENSOR_KINDS,
    LEAK_SENSOR_KINDS,
    MOTION_SENSOR_KINDS,
    RING_DEBOUNCE,
    SWITCH_KINDS,
    TapoKasaDeviceKind,
    TapoKasaQuery,
    TapoKasaSnapshot,
    TapoKasaTriggerLog,
    catalog,
    log_unknown,
)
from .const import ATTR_ALARM_TIME, ATTR_DEGREES
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator, TapoKasaTriggerPoller
from .entity import (
    TapoKasaEntity,
    TapoKasaEventEntityDescription,
    async_track_entities,
    integer,
    unix_seconds,
)
from .rings import async_receive_rings, ring_fired_signal

_LOGGER = logging.getLogger(__name__)

# Read-only entities fed by the ring announcements, by the coordinator and by
# the poller of the trigger logs of a hub: nothing is sent per entity.
PARALLEL_UPDATES = 0

# Types of the last alarm of a doorbell that stand for a press of its button,
# compared in lower case. A doorbell that reports its rings under another
# type, or not at all, rings on its announcements only.
_RING_ALARM_TYPES: Final = frozenset({"ring", "doorbell"})

# Time after a ring learned from the last alarm during which an announcement
# of the device is that same ring: the device records the alarm and sends
# the announcement at once, so a read can answer the ring before its
# datagram arrives. It is the time within which the ring listener merges the
# datagrams of a device into one ring.
_SAME_RING: Final = timedelta(seconds=RING_DEBOUNCE)


class _LastAlarm(NamedTuple):
    """Last alarm a device reports."""

    # Unix seconds of the alarm, 0 before the first one.
    time: int
    # Whether the alarm is a press of the doorbell button.
    ring: bool


def _seconds(value: Any) -> int | None:
    """Return the Unix seconds of an alarm, 0 when there was none yet.

    Devices send the seconds as a text, which is empty before any alarm. A
    negative time, or one past any date, is unreadable.
    """
    return 0 if value == "" or integer(value) == 0 else unix_seconds(value)


def _last_alarm(snapshot: TapoKasaSnapshot) -> _LastAlarm | None:
    """Return the last alarm a snapshot reports, None without a readable one.

    An alarm without a time, which a device reports before its first one,
    is no ring whatever its type.
    """
    info = snapshot.get(catalog.LAST_ALARM, "system", "last_alarm_info")
    if (
        not isinstance(info, dict)
        or (time := _seconds(info.get("last_alarm_time"))) is None
    ):
        return None
    return _LastAlarm(
        time=time,
        ring=time > 0
        and isinstance(kind := info.get("last_alarm_type"), str)
        and kind.lower() in _RING_ALARM_TYPES,
    )


def _is_doorbell(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a snapshot is the one of a doorbell."""
    return snapshot.info.kind is TapoKasaDeviceKind.DOORBELL


# Ring of a doorbell. The entity follows the identity read, which every
# device answers, so that a doorbell that does not report its last alarm
# still gets the rings it announces.
RINGS: Final = (
    TapoKasaEventEntityDescription(
        key="doorbell",
        translation_key="doorbell",
        device_class=EventDeviceClass.DOORBELL,
        event_types=[DoorbellEventType.RING],
        query=catalog.DEVICE_INFO,
        exists_fn=_is_doorbell,
    ),
)


class TapoKasaRingEvent(TapoKasaEntity, EventEntity):
    """Ring of a doorbell, announced by datagram or reported as its last alarm.

    Each ring carries the time of the press as an attribute.
    """

    entity_description: TapoKasaEventEntityDescription

    # Unix seconds of the last alarm the device reported, None until it
    # reports one.
    _alarm_time: int | None = None
    # Whether a ring was fired on its announcement since the last alarm of
    # the device last changed.
    _announced: bool = False
    # When the last ring learned from the last alarm was fired, None before
    # the first one.
    _polled: datetime | None = None

    @override
    async def async_added_to_hass(self) -> None:
        """Receive the rings announced for the device of the entity."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_receive_rings(self.hass, self.coordinator, self._async_announced)
        )

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Fire a ring when the last alarm of the device changes to a ring.

        The first last alarm known is history and fires nothing, nor does
        the alarm already known, which a device that failed to answer its
        last alarm for a while reports again. Any other time is a new alarm,
        an earlier one included: a camera kept off the internet sets its
        clock back after a power cut, and its alarms would otherwise stay
        older than the one known until the clock catches up. The first change
        after an announced ring is that ring, or an alarm that followed it:
        either way the announcement is settled. The ring carries the time of
        the alarm, however old, and is told to the ring announcements, which
        learn from it which doorbell of a hub rang.
        """
        if (alarm := _last_alarm(snapshot)) is None or alarm.time == self._alarm_time:
            return
        known, self._alarm_time = self._alarm_time, alarm.time
        announced, self._announced = self._announced, False
        if known is not None and alarm.ring and not announced:
            self._polled = dt_util.utcnow()
            self._fire(dt_util.utc_from_timestamp(alarm.time))
            async_dispatcher_send(self.hass, ring_fired_signal(self.coordinator))

    @callback
    def _async_announced(self) -> None:
        """Fire the ring the device announced, unless the last alarm just did.

        The ring carries the time the announcement arrived.
        """
        now = dt_util.utcnow()
        if self._polled is not None and now - self._polled < _SAME_RING:
            return
        self._announced = True
        self._fire(now)
        self.async_write_ha_state()

    def _fire(self, pressed: datetime) -> None:
        """Fire a ring pressed at a time."""
        self._trigger_event(
            DoorbellEventType.RING,
            {ATTR_ALARM_TIME: pressed.isoformat(timespec="seconds")},
        )


class TapoKasaTriggerEventType(StrEnum):
    """Event type fired by an entry of the trigger log of a paired device."""

    MOTION = "motion"
    OPENED = "opened"
    CLOSED = "closed"
    LEFT_OPEN = "left_open"
    LEAK_DETECTED = "leak_detected"
    LEAK_CLEARED = "leak_cleared"
    TOO_DRY = "too_dry"
    TOO_HUMID = "too_humid"
    TOO_HOT = "too_hot"
    TOO_COLD = "too_cold"
    SINGLE_PRESS = "single_press"
    DOUBLE_PRESS = "double_press"
    ROTATE_CLOCKWISE = "rotate_clockwise"
    ROTATE_COUNTERCLOCKWISE = "rotate_counterclockwise"
    TURNED_ON = "turned_on"
    TURNED_OFF = "turned_off"


# Component a paired device lists when its hub keeps a trigger log for it.
_TRIGGER_LOG: Final = "trigger_log"

# Name of the entry a button writes for a turn of its dial.
_ROTATION: Final = "rotation"

# Name of the entry of a single press, which a battery light switch also
# writes for a press on its rocker, with the state the press set.
_SINGLE_CLICK: Final = "singleClick"


def _angle(log: TapoKasaTriggerLog) -> int | None:
    """Return the signed angle of a turn of the dial, None for any other entry.

    A turn reports a positive angle clockwise and a negative one the other
    way. A turn without an angle, or of no angle, turned nothing.
    """
    if log.event != _ROTATION:
        return None
    return integer(log.params.get("rotate_deg")) or None


def _turn(log: TapoKasaTriggerLog) -> str | None:
    """Return the event type of a turn of the dial, None for any other entry."""
    if (angle := _angle(log)) is None:
        return None
    return (
        TapoKasaTriggerEventType.ROTATE_CLOCKWISE
        if angle > 0
        else TapoKasaTriggerEventType.ROTATE_COUNTERCLOCKWISE
    )


def _turn_attributes(log: TapoKasaTriggerLog) -> Mapping[str, Any]:
    """Return the angle of a turn of the dial, nothing for any other entry."""
    return {} if (angle := _angle(log)) is None else {ATTR_DEGREES: abs(angle)}


def _press(log: TapoKasaTriggerLog) -> str | None:
    """Return the event type of a press on a battery light switch.

    The entry tells the state the press set; one that does not tell it
    makes no event.
    """
    if log.event != _SINGLE_CLICK or not isinstance(
        on_off := log.params.get("on_off"), bool
    ):
        return None
    return (
        TapoKasaTriggerEventType.TURNED_ON
        if on_off
        else TapoKasaTriggerEventType.TURNED_OFF
    )


@dataclass(frozen=True, kw_only=True)
class TapoKasaTriggerEventEntityDescription(TapoKasaEventEntityDescription):
    """Describe the events of one function of the devices a hub pairs.

    The entity follows the entry the hub lists the device with, so that it
    is created as soon as the device is paired, and only for a device whose
    hub keeps a trigger log.
    """

    query: TapoKasaQuery = catalog.CHILD_ENTRY
    component: str | None = _TRIGGER_LOG


# Events of the devices a hub pairs, one entity per function. Only the
# buttons, which report their presses nowhere else, are enabled by default.
# The keys of the motion and contact events differ from those of the binary
# sensors of the same devices, so that no two entities of an entry share a
# unique id.
TRIGGER_EVENTS: Final = (
    TapoKasaTriggerEventEntityDescription(
        key="motion_event",
        translation_key="motion",
        device_class=EventDeviceClass.MOTION,
        entity_registry_enabled_default=False,
        kinds=MOTION_SENSOR_KINDS,
        event_types=[TapoKasaTriggerEventType.MOTION],
        event_map={"motion": TapoKasaTriggerEventType.MOTION},
    ),
    TapoKasaTriggerEventEntityDescription(
        key="contact_event",
        translation_key="contact",
        entity_registry_enabled_default=False,
        kinds=CONTACT_SENSOR_KINDS,
        event_types=[
            TapoKasaTriggerEventType.OPENED,
            TapoKasaTriggerEventType.CLOSED,
            TapoKasaTriggerEventType.LEFT_OPEN,
        ],
        event_map={
            "open": TapoKasaTriggerEventType.OPENED,
            "close": TapoKasaTriggerEventType.CLOSED,
            "keepOpen": TapoKasaTriggerEventType.LEFT_OPEN,
        },
    ),
    TapoKasaTriggerEventEntityDescription(
        key="leak",
        translation_key="leak",
        entity_registry_enabled_default=False,
        kinds=LEAK_SENSOR_KINDS,
        event_types=[
            TapoKasaTriggerEventType.LEAK_DETECTED,
            TapoKasaTriggerEventType.LEAK_CLEARED,
        ],
        event_map={
            "waterLeak": TapoKasaTriggerEventType.LEAK_DETECTED,
            "waterDry": TapoKasaTriggerEventType.LEAK_CLEARED,
        },
    ),
    TapoKasaTriggerEventEntityDescription(
        key="comfort",
        translation_key="comfort",
        entity_registry_enabled_default=False,
        kinds=CLIMATE_SENSOR_KINDS,
        event_types=[
            TapoKasaTriggerEventType.TOO_DRY,
            TapoKasaTriggerEventType.TOO_HUMID,
            TapoKasaTriggerEventType.TOO_HOT,
            TapoKasaTriggerEventType.TOO_COLD,
        ],
        # A humidity above the range is taken under either name its alert
        # may carry.
        event_map={
            "tooDry": TapoKasaTriggerEventType.TOO_DRY,
            "tooWet": TapoKasaTriggerEventType.TOO_HUMID,
            "tooHumid": TapoKasaTriggerEventType.TOO_HUMID,
            "tooHot": TapoKasaTriggerEventType.TOO_HOT,
            "tooCold": TapoKasaTriggerEventType.TOO_COLD,
        },
    ),
    # The button is the main function of its device and takes the name of the
    # device. Its translation gives the texts of its event types and no name,
    # which Home Assistant would prefer to the name of the description.
    TapoKasaTriggerEventEntityDescription(
        key="button",
        translation_key="button",
        name=None,
        device_class=EventDeviceClass.BUTTON,
        kinds=BUTTON_KINDS,
        event_types=[
            TapoKasaTriggerEventType.SINGLE_PRESS,
            TapoKasaTriggerEventType.DOUBLE_PRESS,
            TapoKasaTriggerEventType.ROTATE_CLOCKWISE,
            TapoKasaTriggerEventType.ROTATE_COUNTERCLOCKWISE,
        ],
        event_map={
            _SINGLE_CLICK: TapoKasaTriggerEventType.SINGLE_PRESS,
            "doubleClick": TapoKasaTriggerEventType.DOUBLE_PRESS,
        },
        event_fn=_turn,
        attributes_fn=_turn_attributes,
    ),
    TapoKasaTriggerEventEntityDescription(
        key="press",
        translation_key="press",
        entity_registry_enabled_default=False,
        kinds=SWITCH_KINDS,
        event_types=[
            TapoKasaTriggerEventType.TURNED_ON,
            TapoKasaTriggerEventType.TURNED_OFF,
        ],
        event_fn=_press,
    ),
)


class TapoKasaTriggerEvent(TapoKasaEntity, EventEntity):
    """Events of one function of a paired device, read from its trigger log."""

    entity_description: TapoKasaEventEntityDescription

    def __init__(
        self,
        coordinator: TapoKasaCoordinator,
        description: TapoKasaEventEntityDescription,
        member: str | None = None,
        *,
        triggers: TapoKasaTriggerPoller,
    ) -> None:
        """Initialize the events of a paired device, fed by the poller of its hub."""
        super().__init__(coordinator, description, member)
        self._triggers = triggers

    @override
    async def async_added_to_hass(self) -> None:
        """Receive the new entries of the trigger log of the device."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._triggers.register(
                self.coordinator.device.info.device_id, self._async_logged
            )
        )

    @callback
    def _async_logged(self, logs: Sequence[TapoKasaTriggerLog]) -> None:
        """Fire the event of each new entry of the log, oldest first."""
        description = self.entity_description
        for log in logs:
            if (event_type := description.event_type(log)) in self.event_types:
                self._trigger_event(event_type, {**description.attributes(log)})
                self.async_write_ha_state()
            else:
                log_unknown(
                    _LOGGER,
                    "Trigger log entry %s of %s fires no %s event",
                    log.event,
                    self.coordinator.name,
                    description.key,
                )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the rings of the doorbells, and the events of the devices of a hub.

    The events read from trigger logs only exist under a hub, whose entry
    has the poller of these logs.
    """
    async_track_entities(entry, async_add_entities, TapoKasaRingEvent, RINGS)
    if (triggers := entry.runtime_data.triggers) is not None:
        async_track_entities(
            entry,
            async_add_entities,
            partial(TapoKasaTriggerEvent, triggers=triggers),
            TRIGGER_EVENTS,
        )
