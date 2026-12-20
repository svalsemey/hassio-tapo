"""Constants of the Tapo / Kasa integration.

The module holds what several modules of the Home Assistant layer share: the
domain, the keys under which a config entry stores what the core constants do
not already name, the ports the identification of a device selects by
itself, the options with their defaults, the parameters of the actions of
entities with their defaults, the levels of sensitivity of detections, and
the polling intervals.
It imports nothing from Home Assistant, only from the client package, so the
tools that only need a key or a default can use it alone.

Every constant is declared with a bare Final, its type being inferred from
its value.
"""

from datetime import timedelta
from enum import StrEnum
from typing import Final

from .client import CAMERA_PORT, KLAP_HTTPS_PORT, KLAP_PORT

# Domain of the integration, which also namespaces its translations.
DOMAIN: Final = "tapo_kasa"

# Manufacturer shown for every device of the integration.
MANUFACTURER: Final = "TP-Link"

# Key of the entry data that holds the connection parameters selected when the
# device was identified, without the host, which has its own key.
CONF_CONNECTION: Final = "connection"

# Ports the identification of a device selects by itself. Any other stored
# port was chosen by the user: it is kept when the device is identified again
# and offered back by the address form of a reconfiguration.
AUTOMATIC_PORTS: Final = frozenset({CAMERA_PORT, KLAP_PORT, KLAP_HTTPS_PORT})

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

# Volume of the ring a chime plays on demand, the loudest of its 1 to 15
# scale, until the user sets another one.
DEFAULT_RING_VOLUME: Final = 15

# Duration of the ring a chime plays on demand, in seconds, until the user
# sets another one.
DEFAULT_RING_DURATION: Final = 0

# Interval between two refreshes of a mains powered device.
UPDATE_INTERVAL: Final = timedelta(seconds=30)

# Interval between two refreshes of a battery powered device, long enough to
# let the device sleep between them.
BATTERY_UPDATE_INTERVAL: Final = timedelta(seconds=600)

# Seconds to wait before logging in again when a device suspended logins
# without telling for how long. Devices suspend them for about half an hour.
DEFAULT_LOCKOUT_DELAY: Final = 1800
