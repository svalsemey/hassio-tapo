"""Asynchronous client for TP-Link Tapo and Kasa devices on the local network.

The package depends on nothing but asyncio, aiohttp, cryptography and
defusedxml, and in particular on no part of Home Assistant, so it can be used
and tested alone. The HTTP session is always handed in by the caller.

The modules are layered. Constants, exceptions, data types and the hash and
cipher primitives depend on nothing else in the package. The HTTP helper
performs the single exchanges on top of them, and everything that talks to a
device goes through it. A transport owns the session with a device under one
protection scheme, and the request layer turns the methods of a caller into
requests sent through a transport. Probing identifies a device without any
credential and selects its connection parameters, the catalogue declares what
can be read from a device, and the device layer logs in, negotiates the
capabilities and refreshes the readings of a device and of the devices paired
to it. The tracker of a trigger log tells, from the pages of the log of a
paired device, which entries are new. The values a device sends that are
not known are logged once each through one bounded helper.

Beside the control channel, a camera serves other channels that the device
layer does not drive. The recordings listing reads what the memory card
holds through the device layer, and gives the times by which the media
session asks for a recording. The media session speaks to the media port of
the device on a socket of its own: snapshots, recording thumbnails and
downloads, the live preview and the speaker, with the transport stream
helpers that extract audio and packetise talk frames. The ONVIF client reads
and sets the device clock and pulls the detections of the camera through the
HTTP helper. The video streams have RTSP addresses built in one place. The
ring listener is the single UDP socket on which doorbells and hubs announce
a press, shared by every device of the process.

The names a user of the package needs are exported here: the exceptions to
catch, the data types to build and read with the kind table of the devices a
hub pairs, the ports and time limits that apply unless the user decides
otherwise, the probe, the device layer, the request layer, the transports,
the tracker of trigger logs and the log of unknown values, then the
recordings listing, the media session and its audio helpers, the ONVIF
client with its events and topic table, the stream addresses and the ring
listener. The catalogue is used through its own module. Importing the
transport classes here is also what registers them: the transport of any
supported scheme can be created as soon as the package is imported.
"""

from .aes import TapoKasaAesTransport
from .const import (
    AUTOMATIC_PORTS,
    CAMERA_PORT,
    DEFAULT_TIMEOUT,
    HIGHEST_PORT,
    KLAP_HTTPS_PORT,
    KLAP_PORT,
    MEDIA_PORT,
    ONVIF_PORT,
    SLOW_READ_TIMEOUT,
)
from .device import TapoKasaDevice, async_connect, decode_text, device_kind
from .errors import (
    TapoKasaAuthError,
    TapoKasaChildFailureError,
    TapoKasaChildOfflineError,
    TapoKasaCompatibilityError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaDroppedError,
    TapoKasaError,
    TapoKasaInvalidParamsError,
    TapoKasaLockoutError,
    TapoKasaMethodError,
    TapoKasaRateError,
    TapoKasaRefusedError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
    refusal,
)
from .klap import TapoKasaKlapTransport
from .media import TapoKasaMediaSession
from .models import (
    BUTTON_KINDS,
    CAMERA_CATEGORIES,
    CHIME_KINDS,
    CLIMATE_SENSOR_KINDS,
    CONTACT_SENSOR_KINDS,
    HUB_KINDS,
    LEAK_SENSOR_KINDS,
    LENSED_KINDS,
    MOTION_SENSOR_KINDS,
    SUB_GHZ_KINDS,
    SWITCH_KINDS,
    THERMOSTAT_KINDS,
    JsonObject,
    TapoKasaAlarmVolume,
    TapoKasaBackoff,
    TapoKasaCardStatus,
    TapoKasaChildChanges,
    TapoKasaChildList,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaLeakStatus,
    TapoKasaListState,
    TapoKasaPriority,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    TapoKasaTemperatureUnit,
    TapoKasaTriggerFeed,
    TapoKasaTriggerLog,
    TapoKasaTriggerPage,
    TapoKasaTrvState,
    as_integer,
    as_label,
    as_object,
    as_objects,
    as_text,
    category_kind,
)
from .mpegts import (
    TALK_SAMPLE_RATE,
    TapoKasaAudioChunk,
    TapoKasaAudioCodec,
    TapoKasaAudioExtractor,
)
from .onvif import (
    ONVIF_TOPICS,
    PULL_TIMEOUT,
    SUBSCRIPTION_LIFETIME,
    TapoKasaOnvifClient,
    TapoKasaOnvifDetection,
    TapoKasaOnvifEvent,
    TapoKasaOnvifSubscriptionError,
)
from .passthrough import TapoKasaPassthroughTransport
from .probe import TapoKasaProbe, async_probe, async_probe_spake
from .protocol import TapoKasaProtocol
from .recordings import TapoKasaRecording, TapoKasaRecordings
from .ring import RING_DEBOUNCE, RING_PORT, TapoKasaRingCallback, TapoKasaRingListener
from .stream import RTSP_PORT, TapoKasaStream, rtsp_url
from .tpap import TapoKasaTpapTransport
from .transport import TapoKasaTransport, create_transport
from .triggers import TapoKasaTriggerTracker
from .unknown import log_unknown

__all__ = [
    "AUTOMATIC_PORTS",
    "BUTTON_KINDS",
    "CAMERA_CATEGORIES",
    "CAMERA_PORT",
    "CHIME_KINDS",
    "CLIMATE_SENSOR_KINDS",
    "CONTACT_SENSOR_KINDS",
    "DEFAULT_TIMEOUT",
    "HIGHEST_PORT",
    "HUB_KINDS",
    "KLAP_HTTPS_PORT",
    "KLAP_PORT",
    "LEAK_SENSOR_KINDS",
    "LENSED_KINDS",
    "MEDIA_PORT",
    "MOTION_SENSOR_KINDS",
    "ONVIF_PORT",
    "ONVIF_TOPICS",
    "PULL_TIMEOUT",
    "RING_DEBOUNCE",
    "RING_PORT",
    "RTSP_PORT",
    "SLOW_READ_TIMEOUT",
    "SUBSCRIPTION_LIFETIME",
    "SUB_GHZ_KINDS",
    "SWITCH_KINDS",
    "TALK_SAMPLE_RATE",
    "THERMOSTAT_KINDS",
    "JsonObject",
    "TapoKasaAesTransport",
    "TapoKasaAlarmVolume",
    "TapoKasaAudioChunk",
    "TapoKasaAudioCodec",
    "TapoKasaAudioExtractor",
    "TapoKasaAuthError",
    "TapoKasaBackoff",
    "TapoKasaCardStatus",
    "TapoKasaChildChanges",
    "TapoKasaChildFailureError",
    "TapoKasaChildList",
    "TapoKasaChildOfflineError",
    "TapoKasaCompatibilityError",
    "TapoKasaConnection",
    "TapoKasaConnectionError",
    "TapoKasaCredentials",
    "TapoKasaDevice",
    "TapoKasaDeviceError",
    "TapoKasaDeviceInfo",
    "TapoKasaDeviceKind",
    "TapoKasaDialect",
    "TapoKasaDroppedError",
    "TapoKasaEncryption",
    "TapoKasaError",
    "TapoKasaInvalidParamsError",
    "TapoKasaKlapTransport",
    "TapoKasaLeakStatus",
    "TapoKasaListState",
    "TapoKasaLockoutError",
    "TapoKasaMediaSession",
    "TapoKasaMethodError",
    "TapoKasaOnvifClient",
    "TapoKasaOnvifDetection",
    "TapoKasaOnvifEvent",
    "TapoKasaOnvifSubscriptionError",
    "TapoKasaPassthroughTransport",
    "TapoKasaPriority",
    "TapoKasaProbe",
    "TapoKasaProtocol",
    "TapoKasaQuery",
    "TapoKasaRateError",
    "TapoKasaRecording",
    "TapoKasaRecordings",
    "TapoKasaRefusedError",
    "TapoKasaRequest",
    "TapoKasaResponseError",
    "TapoKasaRetryableError",
    "TapoKasaRingCallback",
    "TapoKasaRingListener",
    "TapoKasaSessionLostError",
    "TapoKasaSnapshot",
    "TapoKasaStream",
    "TapoKasaTemperatureUnit",
    "TapoKasaTimeoutError",
    "TapoKasaTpapTransport",
    "TapoKasaTransport",
    "TapoKasaTriggerFeed",
    "TapoKasaTriggerLog",
    "TapoKasaTriggerPage",
    "TapoKasaTriggerTracker",
    "TapoKasaTrvState",
    "TapoKasaUnsupportedError",
    "as_integer",
    "as_label",
    "as_object",
    "as_objects",
    "as_text",
    "async_connect",
    "async_probe",
    "async_probe_spake",
    "category_kind",
    "create_transport",
    "decode_text",
    "device_kind",
    "log_unknown",
    "refusal",
    "rtsp_url",
]
