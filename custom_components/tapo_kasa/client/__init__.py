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
to it.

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
catch, the data types to build and read, the ports and time limits that apply
unless the user decides otherwise, the probe, the device layer, the request
layer and the transports, then the recordings listing, the media session and
its audio helpers, the ONVIF client with its events and topic table, the
stream addresses and the ring listener. The catalogue is used through its own
module.
Importing the transport classes here is also what registers them: the
transport of any supported scheme can be created as soon as the package is
imported.
"""

from .const import (
    CAMERA_PORT,
    DEFAULT_TIMEOUT,
    KLAP_HTTPS_PORT,
    KLAP_PORT,
    MEDIA_PORT,
    ONVIF_PORT,
)
from .device import TapoKasaDevice, async_connect, decode_text, device_kind
from .errors import (
    TapoKasaAuthError,
    TapoKasaChildOfflineError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
)
from .klap import TapoKasaKlapTransport
from .media import TapoKasaMediaSession
from .models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    as_object,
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
from .probe import TapoKasaProbe, async_probe
from .protocol import TapoKasaProtocol
from .recordings import TapoKasaRecording, TapoKasaRecordings
from .ring import RING_DEBOUNCE, RING_PORT, TapoKasaRingCallback, TapoKasaRingListener
from .stream import RTSP_PORT, TapoKasaStream, rtsp_url
from .tpap import TapoKasaTpapTransport
from .transport import TapoKasaTransport, create_transport

__all__ = [
    "CAMERA_PORT",
    "DEFAULT_TIMEOUT",
    "KLAP_HTTPS_PORT",
    "KLAP_PORT",
    "MEDIA_PORT",
    "ONVIF_PORT",
    "ONVIF_TOPICS",
    "PULL_TIMEOUT",
    "RING_DEBOUNCE",
    "RING_PORT",
    "RTSP_PORT",
    "SUBSCRIPTION_LIFETIME",
    "TALK_SAMPLE_RATE",
    "JsonObject",
    "TapoKasaAudioChunk",
    "TapoKasaAudioCodec",
    "TapoKasaAudioExtractor",
    "TapoKasaAuthError",
    "TapoKasaChildOfflineError",
    "TapoKasaConnection",
    "TapoKasaConnectionError",
    "TapoKasaCredentials",
    "TapoKasaDevice",
    "TapoKasaDeviceError",
    "TapoKasaDeviceInfo",
    "TapoKasaDeviceKind",
    "TapoKasaDialect",
    "TapoKasaEncryption",
    "TapoKasaError",
    "TapoKasaKlapTransport",
    "TapoKasaLockoutError",
    "TapoKasaMediaSession",
    "TapoKasaOnvifClient",
    "TapoKasaOnvifDetection",
    "TapoKasaOnvifEvent",
    "TapoKasaOnvifSubscriptionError",
    "TapoKasaPassthroughTransport",
    "TapoKasaProbe",
    "TapoKasaProtocol",
    "TapoKasaQuery",
    "TapoKasaRecording",
    "TapoKasaRecordings",
    "TapoKasaRequest",
    "TapoKasaResponseError",
    "TapoKasaRetryableError",
    "TapoKasaRingCallback",
    "TapoKasaRingListener",
    "TapoKasaSnapshot",
    "TapoKasaStream",
    "TapoKasaTimeoutError",
    "TapoKasaTpapTransport",
    "TapoKasaTransport",
    "TapoKasaUnsupportedError",
    "as_object",
    "async_connect",
    "async_probe",
    "create_transport",
    "decode_text",
    "device_kind",
    "rtsp_url",
]
