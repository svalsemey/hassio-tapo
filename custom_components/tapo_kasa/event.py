"""Event platform of the Tapo / Kasa integration.

A doorbell gets one event entity, of the doorbell device class, which fires a
ring each time its button is pressed. This holds for a doorbell reached
directly and for one paired with a camera hub, whose entity belongs to the
device of the doorbell.

A ring is learned in two ways. When its button is pressed, a doorbell
announces it by a datagram, which the ring listener the entry setup
registers with hands to the entity. The doorbells are also read at each
refresh of their coordinator, and the last alarm a doorbell reports tells a
ring the announcement did not bring, such as one sent while the socket could
not be opened.

A ring is fired once. The last alarm a doorbell reports when its entity is
created, after a restart included, is history: only a change of it is a new
alarm. A ring already fired on its announcement is not fired again when the
next change of the last alarm reports it, and an announcement that arrives
just after the last alarm reported a ring is that same ring.

The announcement of a hub tells that one of its doorbells rang, not which
one. When the hub has a single doorbell, the ring is fired on it at once.
With several, each of them is read at once, and the ring is fired on the one
whose last alarm reports it; a doorbell whose firmware does not report its
rings in its last alarm therefore loses the rings it announces through a hub
it shares with another doorbell.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
import re
from typing import Any, Final, NamedTuple, override

from homeassistant.components.event import (
    DoorbellEventType,
    EventDeviceClass,
    EventEntity,
    EventEntityDescription,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .client import RING_DEBOUNCE, TapoKasaDeviceKind, TapoKasaSnapshot, catalog
from .coordinator import TapoKasaConfigEntry
from .entity import TapoKasaEntity, TapoKasaEntityDescription, async_track_entities
from .rings import ring_signal

# Read-only entities: a ring is received, nothing is sent to the device.
PARALLEL_UPDATES = 0

# Types of the last alarm of a doorbell that stand for a press of its button,
# compared in lower case. A doorbell that reports its rings under another
# type, or not at all, rings on its announcements only.
_RING_ALARM_TYPES: Final = frozenset({"ring", "doorbell"})

# Unix seconds written as a text, as the devices send them. Only ASCII
# digits, and few enough of them to stay below the length of text int()
# refuses to convert.
_SECONDS: Final = re.compile(r"[0-9]{1,18}")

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

    Devices send the seconds as a text, empty before any alarm. A boolean is
    a JSON true or false, not a number, even though Python counts it as one.
    """
    if value == "":
        return 0
    if isinstance(value, str):
        return int(value) if _SECONDS.fullmatch(value) else None
    return value if type(value) is int and value >= 0 else None


def _last_alarm(snapshot: TapoKasaSnapshot) -> _LastAlarm | None:
    """Return the last alarm a snapshot reports, None without a readable one."""
    info = snapshot.get(catalog.LAST_ALARM, "system", "last_alarm_info")
    if (
        not isinstance(info, dict)
        or (time := _seconds(info.get("last_alarm_time"))) is None
    ):
        return None
    return _LastAlarm(
        time=time,
        ring=isinstance(kind := info.get("last_alarm_type"), str)
        and kind.lower() in _RING_ALARM_TYPES,
    )


def _is_doorbell(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a snapshot is the one of a doorbell."""
    return snapshot.info.kind is TapoKasaDeviceKind.DOORBELL


@dataclass(frozen=True, kw_only=True)
class TapoKasaEventEntityDescription(TapoKasaEntityDescription, EventEntityDescription):
    """Describe an event entity of a device."""


# Ring of a doorbell. The entity follows the identity read, which every
# device answers, so that a doorbell that does not report its last alarm
# still gets the rings it announces.
EVENTS: Final = (
    TapoKasaEventEntityDescription(
        key="doorbell",
        translation_key="doorbell",
        device_class=EventDeviceClass.DOORBELL,
        event_types=[DoorbellEventType.RING],
        query=catalog.DEVICE_INFO,
        exists_fn=_is_doorbell,
    ),
)


class TapoKasaEvent(TapoKasaEntity, EventEntity):
    """Ring of a doorbell, announced by datagram or reported as its last alarm."""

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
            async_dispatcher_connect(
                self.hass, ring_signal(self.coordinator), self._async_announced
            )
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
        either way the announcement is settled.
        """
        if (alarm := _last_alarm(snapshot)) is None or alarm.time == self._alarm_time:
            return
        known, self._alarm_time = self._alarm_time, alarm.time
        announced, self._announced = self._announced, False
        if known is not None and alarm.ring and not announced:
            self._polled = dt_util.utcnow()
            self._trigger_event(DoorbellEventType.RING)

    @callback
    def _async_announced(self) -> None:
        """Fire the ring the device announced, unless the last alarm just did."""
        if self._polled is not None and dt_util.utcnow() - self._polled < _SAME_RING:
            return
        self._announced = True
        self._trigger_event(DoorbellEventType.RING)
        self.async_write_ha_state()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the rings of a doorbell, or of the doorbells paired with a hub."""
    async_track_entities(entry, async_add_entities, TapoKasaEvent, EVENTS)
