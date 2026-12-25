"""Constants of the Tapo / Kasa integration.

The module holds what several modules of the Home Assistant layer share: the
domain, the keys under which a config entry stores what the core constants do
not already name, the options with their defaults, the parameters of the
actions of entities with their defaults, the levels of sensitivity of
detections, the polling intervals, and the names of the attributes that
events carry for automations.

It imports nothing from Home Assistant nor from the client package, so the
tools that only need a key or a default can use it alone.

Every constant is declared with a bare Final, its type being inferred from
its value.
"""

from datetime import timedelta
from enum import StrEnum
from typing import Final

# Domain of the integration, which also namespaces its translations.
DOMAIN: Final = "tapo_kasa"

# Manufacturer shown for every device of the integration.
MANUFACTURER: Final = "TP-Link"

# Key of the entry data that holds the connection parameters selected when the
# device was identified, without the host, which has its own key.
CONF_CONNECTION: Final = "connection"

# Key of the entry data that holds the kind of the device, stored at login,
# which tells the options the entry takes before the device is reached.
CONF_KIND: Final = "kind"

# Keys of the entry data that hold the optional camera account, used for the
# video streams and the event service of a mains powered camera or doorbell.
CONF_STREAM_USERNAME: Final = "stream_username"
CONF_STREAM_PASSWORD: Final = "stream_password"

# Key of the option that selects how the video streams are carried.
CONF_RTSP_TRANSPORT: Final = "rtsp_transport"

# Key of the option that keeps the clock of the device aligned with the one of
# Home Assistant, for devices that are kept off the internet.
CONF_TIME_SYNC: Final = "time_sync"


class TapoKasaRtspTransport(StrEnum):
    """Transport of the video streams, as the stream options name it."""

    TCP = "tcp"
    UDP = "udp"
    UDP_MULTICAST = "udp_multicast"
    HTTP = "http"


# Transport of the video streams unless the option says otherwise: the only
# one that crosses every network without losing packets.
DEFAULT_RTSP_TRANSPORT: Final = TapoKasaRtspTransport.TCP

# The clock of a device is left alone unless the option asks for it.
DEFAULT_TIME_SYNC: Final = False


class TapoKasaParameter(StrEnum):
    """Parameter of the actions of entities, which the user sets on an entity.

    Each value is also the key of the entity that keeps the parameter.
    """

    MOVE_STEP = "move_step"
    RING_TONE = "ring_tone"
    RING_VOLUME = "ring_volume"
    RING_DURATION = "ring_duration"


class TapoKasaSensitivity(StrEnum):
    """Level of sensitivity of a detection."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# Sensitivity level -> the number between 0 and 100 written for it, the middle
# of the third of the scale the level stands for. The word of a level is the
# one whose number a numeric sensitivity does not exceed.
SENSITIVITY_NUMBERS: Final = {
    TapoKasaSensitivity.LOW: "20",
    TapoKasaSensitivity.MEDIUM: "50",
    TapoKasaSensitivity.HIGH: "80",
}


# Step of each move of the pan and tilt motor, in the unit of the device,
# until the user sets another one.
DEFAULT_MOVE_STEP: Final = 15

# Interval between two refreshes of a mains powered device.
UPDATE_INTERVAL: Final = timedelta(seconds=30)

# Interval between two refreshes of a battery powered device, long enough to
# let the device sleep between them.
BATTERY_UPDATE_INTERVAL: Final = timedelta(seconds=600)

# Interval between two state polls of a SMART hub, and of a camera hub with
# sub-GHz devices paired: their sensors only show what the hub last heard, and
# report to it every 8 to 60 seconds.
HUB_UPDATE_INTERVAL: Final = timedelta(seconds=5)

# Complete child lists in a row a device must be missing from before it is
# removed, so that a list the hub cut short never removes a device.
CHILD_REMOVAL_LISTS: Final = 3

# Most devices paired with a hub that get a registry entry they did not have
# within CHILD_ADOPTION_WINDOW, as many as a hub pairs. Home Assistant keeps a
# record of every device and entity removed from its registries for as long
# as their config entry exists, so a hub whose list keeps naming new devices
# would grow them without bound: the devices beyond wait until earlier ones
# leave the window.
CHILD_ADOPTIONS: Final = 64
CHILD_ADOPTION_WINDOW: Final = timedelta(days=1)

# Entries asked for in one page of the trigger log of a paired device; a hub
# answers 5 when the page size is left out.
EVENT_PAGE_SIZE: Final = 10

# Most entries of the trigger log of one device fired in one cycle when the
# reads go back page after page; older new entries are dropped.
EVENT_MAX_ENTRIES: Final = 50

# Bounds in seconds of the pause between two cycles of reads of the trigger
# logs, which follows three times the duration of the last cycle. The lower
# bound also keeps a camera hub from refusing the same request repeated
# within a second.
EVENT_MIN_DELAY: Final = 1.0
EVENT_MAX_DELAY: Final = 5.0

# Longest pause in seconds between two cycles of reads of the trigger logs
# while they fail, the pause doubling at each failed cycle.
EVENT_FAILURE_DELAY: Final = 30.0

# Age in seconds, by the clock of the hub, beyond which an entry of a trigger
# log is no longer fired: a press seen late, after an outage, must not start
# an automation.
EVENT_STALE_SECONDS: Final = 120

# Attribute of the event of a turn of the dial of a remote dimmer that holds
# the angle of the turn, in whole degrees, for automations to scale with.
ATTR_DEGREES: Final = "degrees"

# Attribute of a ring that holds the time of the press, in ISO 8601, for
# automations to tell a ring read late from one that is happening.
ATTR_ALARM_TIME: Final = "alarm_time"

# Dispatcher signal sent once devices paired with a hub at run time have
# their coordinators, formatted with the entry identifier: the platforms then
# add the entities of these devices.
SIGNAL_NEW_DEVICE: Final = f"{DOMAIN}_{{}}_new_device"
