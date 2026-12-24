"""Ledger of the facts the fixtures hold and the integration leaves aside.

A fixture describes what a device answers: the components it negotiates and
the members of every read. The integration uses some of them and leaves the
others aside; this module tells which, so that a test fails when a fixture,
ours or a device dump replayed by the conformance job, holds a fact nobody
decided about.

A component is handled when a read of the catalogue, an entity description
or a module of the integration tests it by name, which the syntax of the
modules tells. A member is handled when a handled read leads to it, found
twice and united: statically, from the catalogue, the entity descriptions of
every platform, the reads the modules write with constant paths and the
members the client parses itself (identities, lists, pages, components,
categories, trigger logs), and dynamically, by recording what the
integration reads from its snapshots while it runs, which HandledRecorder
does during a setup.

A fact the integration leaves aside on purpose is listed in IGNORED_COMPONENTS
or IGNORED_MEMBERS with the kind of its reason and the reason itself. Those
only the replayed dumps hold, none of our fixtures, come from CORPUS_COMPONENTS
and CORPUS_MEMBERS, kept apart since our fixtures cannot show that they hide
a fact, while each other entry must hide one of them. A member is written as
a path: the method of its read, then each member down to it, LIST for the
elements of a list, a lens section under the name it has on a single-lens
camera, as the client reads it. An entry covers every path it starts.
Members whose name starts with a dot are meta members, which the client
drops from every answer, and are no facts.

Nothing here holds a value of a fixture: only member and component names.
"""

import ast
from collections.abc import Callable, Iterable, Iterator, Mapping
from enum import StrEnum
from functools import cache
import importlib
from itertools import chain
from pathlib import Path
from types import ModuleType
from typing import Any, Final, NamedTuple, Self, override
from unittest.mock import patch

from custom_components.tapo_kasa import _PLATFORMS
from custom_components.tapo_kasa.client import (
    TapoKasaDialect,
    TapoKasaQuery,
    TapoKasaSnapshot,
    catalog,
    device as client_device,
    recordings,
)
from custom_components.tapo_kasa.client.models import JsonObject, as_object
from custom_components.tapo_kasa.entity import MEMBER, TapoKasaEntityDescription

# Path of a member: the method of its read, then each member down to it.
type FactPath = tuple[str, ...]

# Step of a path that stands for the elements of a list.
LIST: Final = "[]"

# Step of a handled path that stands for any member at its level.
ANY: Final = "*"

# Separator of the steps of a path written as text, as the ledger writes it.
SEPARATOR: Final = "/"

# Directory of the integration, whose modules are scanned for the reads and
# the components they name.
INTEGRATION: Final = Path(__file__).parents[1] / "custom_components" / "tapo_kasa"

# Module of the integration that shows every member of every read, whatever
# its use, and is therefore no consumer.
DIAGNOSTICS: Final = "diagnostics.py"

# Method of a snapshot that reads a value of a read, called with the read and
# the path of the value.
SNAPSHOT_READ: Final = "get"

# Name under which the modules of the integration hold the components of a
# device.
COMPONENTS: Final = "components"

# Start of the name of a meta member, which the client drops from every answer.
META_PREFIX: Final = "."

# Suffix of a section a multi-lens camera answers once per lens, which the
# client reads under the name the section has on a single-lens camera.
LENS_SUFFIX: Final = catalog.LENS_SUFFIX

# Start of the name of every method that reads, in both dialects, and the
# negotiation of the SMART dialect, which reads without that prefix.
READ_PREFIX: Final = "get"
NEGOTIATION: Final = catalog.SMART_COMPONENTS.method

# Every read of the catalogue, those of a refresh and those kept out of it.
ALL_QUERIES: Final = (
    *catalog.CAMERA_QUERIES,
    *catalog.SMART_QUERIES,
    *catalog.UNREFRESHED_QUERIES,
)

# Where the facts of a read are found: the result of its method, except the
# entry a hub lists a paired device with, which is an element of the child
# list of either dialect, and the entry a camera hub lists a camera with
# apart from its child list, which is an element of the list of such cameras.
ENTRY_ROOTS: Final = tuple(
    (query.method, catalog.CHILD_LIST_KEY, LIST)
    for query in (catalog.SMART_CHILD_DEVICES, catalog.CHILD_DEVICES)
)
GENERAL_ROOTS: Final = (
    (catalog.GENERAL_CAMERAS.method, *catalog.GENERAL_LIST_PATH, LIST),
)
QUERY_ROOTS: Final = {
    query.key: ENTRY_ROOTS
    if query is catalog.CHILD_ENTRY
    else GENERAL_ROOTS
    if query is catalog.GENERAL_ENTRY
    else ((query.method,),)
    for query in ALL_QUERIES
}

# Objects that carry the identity of a device: the identity read of either
# dialect, an entry of the child list of either dialect and an entry of the
# cameras a camera hub lists apart.
IDENTITY_HOLDERS: Final = (
    (catalog.DEVICE_INFO.method, "device_info", "basic_info"),
    (catalog.SMART_INFO.method,),
    *ENTRY_ROOTS,
    *GENERAL_ROOTS,
)

# Members the client reads from an identity: identifier, model, family, MAC
# address, name, versions, power source and battery, and for a paired device
# its category and whether its hub reaches it.
IDENTITY_MEMBERS: Final = (
    "dev_id",
    "device_id",
    "device_model",
    "model",
    "device_type",
    "type",
    "mac",
    "device_alias",
    "alias",
    "nickname",
    "hw_version",
    "hw_ver",
    "sw_version",
    "sw_ver",
    "fw_ver",
    "power",
    *sorted(client_device._BATTERY_MEMBERS),
    "category",
    "online",
    "status",
)

# Paths the client parses itself, beyond the identities: the pages of the
# lists of a hub, the components of every device, the lenses of a camera,
# the doorbells of a chime, the categories a hub pairs, the devices a search
# of a hub finds, which go back to the hub as it listed them, the playback
# client of a camera and the pages of a trigger log.
CLIENT_PATHS: Final = (
    *(
        (query.method, member)
        for query in (
            catalog.CHILD_DEVICES,
            catalog.CHILD_COMPONENTS,
            catalog.SMART_CHILD_DEVICES,
            catalog.SMART_CHILD_COMPONENTS,
        )
        for member in ("start_index", "sum")
    ),
    *(
        (query.method, "child_component_list", LIST, member)
        for query in (catalog.CHILD_COMPONENTS, catalog.SMART_CHILD_COMPONENTS)
        for member in ("device_id", "component_list")
    ),
    (catalog.COMPONENTS.method, "app_component", "app_component_list"),
    (catalog.SMART_COMPONENTS.method, "component_list"),
    (catalog.LENSES.method, "system", "chn_info", LIST, ANY, catalog.LENS_KEY),
    (catalog.LENSES.method, "system", "chn_info", LIST, catalog.LENS_KEY),
    (catalog.CHIME_PAIRS.method, "mac_list"),
    *(
        (query.method, "device_category_list", LIST, "category")
        for query in (catalog.CHILD_CATEGORIES, catalog.SMART_CHILD_CATEGORIES)
    ),
    *(
        (catalog.scan_poll(dialect, ()).method, *path)
        for dialect in TapoKasaDialect
        for path in (
            ("scan_status",),
            ("scan_wait_time",),
            (catalog.CHILD_LIST_KEY, LIST),
        )
    ),
    (recordings._METHOD_USER_ID, "user_id"),
    *(
        (catalog.trigger_logs(0, 1).method, *path)
        for path in (
            ("logs", LIST, "id"),
            ("logs", LIST, "timestamp"),
            ("logs", LIST, "event"),
            ("logs", LIST, "params"),
            ("start_id",),
            ("sum",),
        )
    ),
)


class IgnoreKind(StrEnum):
    """Kind of the reason why the integration leaves a fact aside."""

    CLOUD = "cloud-only feature"
    WRITE_ONLY = "write-only setting"
    DUPLICATE = "duplicate of another member"
    MEANINGLESS = "value without meaning for Home Assistant"
    PRIVATE = "data kept out of Home Assistant"
    SERVED = "feature served without testing this component"
    LEFT_OUT = "feature left out by design"
    PLANNED = "planned feature"


class Ignored(NamedTuple):
    """Why the integration leaves a fact aside: a kind and a sentence."""

    kind: IgnoreKind
    reason: str


# Reason of the internal services of the vendor app.
_VENDOR_SERVICE: Final = Ignored(
    IgnoreKind.MEANINGLESS,
    "Internal service of the vendor app with no counterpart in Home Assistant",
)

# Reason of the histories of the readings a device keeps.
_HISTORY: Final = Ignored(
    IgnoreKind.MEANINGLESS,
    "History of the readings, which Home Assistant records itself",
)

# Reason of the audio formats a device announces.
_AUDIO_FORMATS: Final = Ignored(
    IgnoreKind.MEANINGLESS,
    "Audio formats of the device, whose speaker the integration feeds in the one "
    "format of the talk channel",
)

# Reason of the audio processing switches of a camera.
_AUDIO_PROCESSING: Final = Ignored(
    IgnoreKind.LEFT_OUT, "Audio processing switches are left to the vendor app"
)

# Reason of the stills a camera takes.
_STILLS: Final = Ignored(
    IgnoreKind.SERVED,
    "Stills are asked from the media service of every camera, the video stream "
    "standing in when it gives none",
)

# Reason of the recording of the cameras a hub pairs on its storage.
_HUB_STORAGE: Final = Ignored(
    IgnoreKind.LEFT_OUT,
    "Recording of paired cameras on the storage of a hub is left to the vendor app",
)

# Reason of the timers and schedules a device runs itself.
_TIMERS: Final = Ignored(
    IgnoreKind.LEFT_OUT,
    "Timers and schedules of the vendor app, which Home Assistant automations replace",
)

# Reason of the away mode of a switch, which turns it on and off at random.
_AWAY_MODE: Final = Ignored(
    IgnoreKind.LEFT_OUT,
    "Away mode of the vendor app, which Home Assistant automations replace",
)

# Reason of the Matter pairing code of a device.
_MATTER_CODE: Final = Ignored(
    IgnoreKind.PRIVATE,
    "The Matter pairing code is a secret, typed into the Matter integration when "
    "the user pairs the device",
)

# Reason of the components whose read no capture of a device shows.
_NO_READ_KNOWN: Final = Ignored(
    IgnoreKind.LEFT_OUT,
    "No capture of a device shows a read of the setting this component stands for",
)

# Components only the device dumps replayed by the conformance job negotiate,
# none of our fixtures, by component name.
CORPUS_COMPONENTS: Final = {
    **dict.fromkeys(
        (
            "aov",
            "aovSupportHub",
            "darkLightNightVision",
            "doorbellNightVision",
            "imageStyle",
            "lightsensor",
            "pirDetection",
            "smartAutoExposure",
            "timeFormat",
        ),
        _NO_READ_KNOWN,
    ),
    **dict.fromkeys(("audioCapability", "audioSourceCapability"), _AUDIO_FORMATS),
    **dict.fromkeys(
        ("cipcPassthroughRelayCompress", "relayPreConnection"),
        Ignored(
            IgnoreKind.CLOUD,
            "Relays of the vendor cloud that reach the device from outside the "
            "local network",
        ),
    ),
    "hubManage": _HUB_STORAGE,
    "localCtrl": _VENDOR_SERVICE,
    "manualAlarm": Ignored(
        IgnoreKind.SERVED,
        "The alarm of a camera is started by hand with orders tried in turn, which "
        "the camera takes or refuses",
    ),
    "noHubBatteryCam": Ignored(
        IgnoreKind.DUPLICATE,
        "Whether a camera runs on battery is told by its identity and its battery "
        "components",
    ),
    "snapshot": _STILLS,
    "streamCapability": Ignored(
        IgnoreKind.LEFT_OUT,
        "Ranges of the stream settings, which are left to the vendor app",
    ),
    **dict.fromkeys(
        ("webrtc", "webrtcBypassDtls", "webrtcCapability"),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "WebRTC sessions of the vendor app, where Home Assistant plays the RTSP "
            "stream",
        ),
    ),
}

# Members only the device dumps replayed by the conformance job hold, none of
# our fixtures, by path.
CORPUS_MEMBERS: Final = {
    "get/audio_config": Ignored(
        IgnoreKind.DUPLICATE,
        "Copy of the audio settings, which the integration reads through the audio "
        "read",
    ),
    "getAlertPlan": Ignored(
        IgnoreKind.LEFT_OUT,
        "The arming schedule of the camera alarm is left to the vendor app",
    ),
    "getAudioConfig/audio_config/microphone/factory_noise_cancelling": (
        _AUDIO_PROCESSING
    ),
    "getConnectionType/channel": Ignored(
        IgnoreKind.MEANINGLESS, "Wi-Fi channel, which the access point chooses"
    ),
    "getMediaEncrypt": Ignored(
        IgnoreKind.LEFT_OUT,
        "Encryption of the recordings is left to the vendor app",
    ),
    "get_antitheft_rules": _AWAY_MODE,
    **dict.fromkeys(
        (
            "get_countdown_rules",
            "get_next_event",
            "get_sc_schedule_info",
            "get_sc_schedule_rules",
            "get_schedule_rules",
        ),
        _TIMERS,
    ),
    "get_inherit_info": _VENDOR_SERVICE,
    "get_matter_setup_info": _MATTER_CODE,
    **dict.fromkeys(("get_temp_humidity_records", "get_temperature_records"), _HISTORY),
    "get_trigger_logs/logs/[]/eventId": Ignored(
        IgnoreKind.DUPLICATE, "The events of a trigger log are told apart by their id"
    ),
    "get_wireless_scan_info": Ignored(
        IgnoreKind.PRIVATE,
        "Networks around the device, which the integration never scans for",
    ),
}


# Components the fixtures or the replayed dumps negotiate that no read, entity
# or module tests, by component name.
IGNORED_COMPONENTS: Final = {
    "account": Ignored(
        IgnoreKind.CLOUD, "Binding of the device to an account of the vendor cloud"
    ),
    **dict.fromkeys(
        ("iotCloud", "iot_cloud"),
        Ignored(
            IgnoreKind.CLOUD,
            "Services of the vendor cloud, whose connection state the integration "
            "reads through its own component",
        ),
    ),
    "deviceShare": Ignored(
        IgnoreKind.CLOUD, "Sharing of the device with other accounts of the vendor"
    ),
    **dict.fromkeys(
        ("clips", "needSubscriptionServiceList", "tapoCare"),
        Ignored(
            IgnoreKind.CLOUD,
            "Subscription services of the vendor cloud, such as cloud recordings",
        ),
    ),
    "upnpc": Ignored(
        IgnoreKind.CLOUD,
        "Port mapping that opens the device to the vendor app outside the local "
        "network",
    ),
    **dict.fromkeys(
        ("bleOnboarding", "quickSetup", "quick_setup"),
        Ignored(IgnoreKind.MEANINGLESS, "Onboarding of the device by the vendor app"),
    ),
    "synchronize": Ignored(
        IgnoreKind.MEANINGLESS, "Synchronisation of the device with the vendor app"
    ),
    **dict.fromkeys(
        (
            "batCamNodeRelay",
            "batCamOsd",
            "batCamP2p",
            "batCamPreRelay",
            "batCamRelay",
            "batCamRtsp",
            "batCamStatistics",
            "batCamSystem",
            "preWakeUp",
            "wakeUp",
        ),
        Ignored(
            IgnoreKind.MEANINGLESS,
            "Relays, wake-ups and statistics a hub runs for the battery cameras it "
            "pairs, for the vendor app",
        ),
    ),
    "homekit": Ignored(
        IgnoreKind.MEANINGLESS, "Pairing with Apple Home, a platform of its own"
    ),
    **dict.fromkeys(
        ("matter", "noc"),
        Ignored(
            IgnoreKind.MEANINGLESS,
            "Matter pairing, which the Matter integration of Home Assistant handles",
        ),
    ),
    **dict.fromkeys(
        (
            "alarmDetection",
            "childInherit",
            "child_inherit",
            "inherit",
            "migrate",
            "nvmp",
        ),
        _VENDOR_SERVICE,
    ),
    **dict.fromkeys(
        ("testChildSignal", "testSignal"),
        Ignored(
            IgnoreKind.MEANINGLESS,
            "Signal test the vendor app runs while a device is being placed",
        ),
    ),
    "supportRE": Ignored(
        IgnoreKind.MEANINGLESS,
        "Support of range extenders, which relay the network without the "
        "integration knowing",
    ),
    **dict.fromkeys(("temp_humidity_record", "temp_record"), _HISTORY),
    **dict.fromkeys(
        ("encryption", "tpap"),
        Ignored(
            IgnoreKind.DUPLICATE,
            "The login scheme is told by discovery and by the login itself",
        ),
    ),
    "subg": Ignored(
        IgnoreKind.DUPLICATE,
        "A sub-GHz device is told by its category in the list of its hub",
    ),
    "streamGrab": _STILLS,
    "device": Ignored(
        IgnoreKind.SERVED,
        "Every device of the SMART vocabulary answers the reads of its identity "
        "and settings",
    ),
    "system": Ignored(
        IgnoreKind.SERVED, "Every camera answers the reads of its system module"
    ),
    **dict.fromkeys(
        ("child_device", "control_child"),
        Ignored(
            IgnoreKind.SERVED,
            "Every hub lists the devices it pairs and relays requests to them",
        ),
    ),
    **dict.fromkeys(
        (
            "alert",
            "audio",
            "dayNightMode",
            "diagnose",
            "hdr",
            "infLamp",
            "ldc",
            "lightFrequency",
            "msgPush",
            "nightVisionMode",
            "patrol",
            "record",
            "smartTrack",
            "tamperDetection",
            "video",
            "videoRotation",
        ),
        Ignored(
            IgnoreKind.SERVED,
            "The read of the feature is sent to every camera, which answers it or "
            "refuses it",
        ),
    ),
    **dict.fromkeys(
        ("chimeCtrl", "quickResponse", "ring", "ringLog"),
        Ignored(
            IgnoreKind.SERVED,
            "Rings and quick responses are read from every doorbell that answers them",
        ),
    ),
    **dict.fromkeys(
        ("dateTime", "device_local_time", "timezone"),
        Ignored(
            IgnoreKind.SERVED,
            "The clock and the time zone are read from every device that answers them",
        ),
    ),
    "pir": Ignored(
        IgnoreKind.SERVED,
        "Motion of a battery camera is read through its detection settings and events",
    ),
    "recordDownload": Ignored(
        IgnoreKind.SERVED, "Recordings are fetched from every camera that plays back"
    ),
    "hardDisk": Ignored(
        IgnoreKind.SERVED, "The storage state is read from every device that answers it"
    ),
    "frost_protection": Ignored(
        IgnoreKind.SERVED,
        "Frost protection is read from the entry of a valve in the list of its hub",
    ),
    **dict.fromkeys(
        ("dataDownload", "hubPlayback", "hubRecord"),
        _HUB_STORAGE,
    ),
    **dict.fromkeys(
        ("blockZone", "detectionRegion"),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "Areas of the image that a detection watches or skips are drawn in the "
            "vendor app",
        ),
    ),
    **dict.fromkeys(
        ("markerBox", "osd"),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "Text and boxes drawn into the image are left to the vendor app",
        ),
    ),
    "panoramicView": Ignored(
        IgnoreKind.LEFT_OUT,
        "Panoramic views of a pan and tilt camera are left to the vendor app",
    ),
    "antiTheft": Ignored(
        IgnoreKind.LEFT_OUT,
        "The anti-theft alarm of a camera is left to the vendor app",
    ),
    "antitheft": _AWAY_MODE,
    "alarm_logs": Ignored(
        IgnoreKind.LEFT_OUT, "The alarm history of a hub is left to the vendor app"
    ),
    "chime": Ignored(
        IgnoreKind.LEFT_OUT, "The chime service of a hub is left to the vendor app"
    ),
    "deviceLoad": Ignored(
        IgnoreKind.LEFT_OUT,
        "The load of a camera hub is left out; the load of a SMART hub is read",
    ),
    **dict.fromkeys(
        ("staticIp", "wireless"),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "Network settings of the device are left to the vendor app",
        ),
    ),
    "localSmart": Ignored(
        IgnoreKind.LEFT_OUT,
        "Automations the vendor app stores on the device, which Home Assistant "
        "replaces",
    ),
    "default_states": Ignored(
        IgnoreKind.LEFT_OUT,
        "The state a device takes when its power comes back is left to the vendor app",
    ),
    **dict.fromkeys(
        ("countdown", "delay_action", "schedule", "sunrise_sunset"), _TIMERS
    ),
    **dict.fromkeys(
        (
            "early_start",
            "night_mode",
            "progress_calibration",
            "remove_scale",
            "screen_setting",
            "trv_multi_mode",
            "window_open_detect",
        ),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "Settings of a radiator valve left to the vendor app: early start, "
            "screen, calibration, descaling, valve modes and window detection",
        ),
    ),
    "report_mode": Ignored(
        IgnoreKind.LEFT_OUT, "How often a sensor reports is left to the vendor app"
    ),
    **dict.fromkeys(
        ("sensitivity", "sensor_alarm", "smoke_alarm", "support_presence_sensor"),
        _NO_READ_KNOWN,
    ),
    **CORPUS_COMPONENTS,
}

# Members the fixtures or the replayed dumps hold that no read, entity or parser
# of the client uses, by path.
IGNORED_MEMBERS: Final = {
    "get/audio_capability": _AUDIO_FORMATS,
    "get/cet": Ignored(
        IgnoreKind.MEANINGLESS,
        "Port of a web server of the device that the integration never reaches",
    ),
    "get/function": Ignored(
        IgnoreKind.DUPLICATE,
        "Capabilities of the vendor app, which the components of the device tell",
    ),
    "get/motor": Ignored(
        IgnoreKind.MEANINGLESS,
        "Ranges of the pan and tilt motor, which the integration moves by steps "
        "and presets",
    ),
    **dict.fromkeys(
        ("getAlarmConfig/light_type", "getLightTypeList"),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "The light pattern of the alarm of a hub is left to the vendor app",
        ),
    ),
    **dict.fromkeys(
        (
            f"getAudioConfig/audio_config/microphone/{member}"
            for member in (
                "bitrate",
                "channels",
                "encode_type",
                "input_device_type",
            )
        ),
        Ignored(
            IgnoreKind.MEANINGLESS,
            "Encoding of the audio track, which the stream itself describes",
        ),
    ),
    **dict.fromkeys(
        (
            "getAudioConfig/audio_config/microphone/echo_cancelling",
            "getAudioConfig/audio_config/microphone_algo",
            "getAudioConfig/audio_config/speaker_algo",
        ),
        _AUDIO_PROCESSING,
    ),
    "getAudioConfig/audio_config/speaker/mute": Ignored(
        IgnoreKind.DUPLICATE,
        "The speaker is silenced through its volume, which the integration shows",
    ),
    "getAudioConfig/audio_config/speaker/output_device_type": Ignored(
        IgnoreKind.MEANINGLESS, "Kind of the built-in speaker, fixed by the hardware"
    ),
    "getBCDConfig/sound_detection/bcd/digital_sensitivity": Ignored(
        IgnoreKind.DUPLICATE,
        "The baby cry sensitivity is read from its level, of which this is a "
        "finer copy",
    ),
    "getChimeCtrlList": Ignored(
        IgnoreKind.DUPLICATE,
        "A doorbell and its chimes are matched through the pair list of each chime",
    ),
    "getCircularRecordingConfig": Ignored(
        IgnoreKind.LEFT_OUT,
        "Loop recording on the storage of a hub is left to the vendor app",
    ),
    "getConnectStatus": Ignored(
        IgnoreKind.MEANINGLESS,
        "State of the Wi-Fi onboarding, which matters only while the device joins "
        "a network",
    ),
    **dict.fromkeys(
        (
            f"getDeviceIpAddress/network/wan/{member}"
            for member in ("gateway", "netmask", "proto")
        ),
        Ignored(
            IgnoreKind.MEANINGLESS,
            "Settings of the local network, which Home Assistant does not manage",
        ),
    ),
    "getDstRule": Ignored(
        IgnoreKind.DUPLICATE,
        "Daylight saving rules, which the time zone of the device already tells",
    ),
    "getDualCamCapability": Ignored(
        IgnoreKind.DUPLICATE, "The lenses of a camera are counted from its channel list"
    ),
    **dict.fromkeys(
        (
            "getFirmwareAutoUpgradeConfig/auto_upgrade/common/random_range",
            "getFirmwareAutoUpgradeConfig/auto_upgrade/common/time",
            "get_auto_update_info/random_range",
            "get_auto_update_info/time",
        ),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "The time window of automatic updates is left to the vendor app",
        ),
    ),
    "get_fw_download_state/auto_upgrade": Ignored(
        IgnoreKind.DUPLICATE,
        "Whether updates install on their own is read from the automatic update "
        "settings",
    ),
    **dict.fromkeys(
        (
            "get_fw_download_state/cloud_cache_seconds",
            "get_fw_download_state/reboot_time",
            "get_fw_download_state/upgrade_time",
        ),
        Ignored(
            IgnoreKind.MEANINGLESS,
            "Durations the device announces for an installation, whose progress "
            "the update entity shows",
        ),
    ),
    **dict.fromkeys(
        (
            "getFloodlightCapability/floodlight/capability/manual_duration_range",
            *(
                f"getFloodlightConfig/floodlight/config/{member}"
                for member in (
                    "enabled",
                    "manual_duration",
                    "min_intensity",
                    "motion_trigger_duration",
                    "motion_trigger_enabled",
                )
            ),
        ),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "Timings and motion trigger of a floodlight are left to the vendor app",
        ),
    ),
    **dict.fromkeys(
        (
            "getFloodlightStatus/rest_time",
            "getSirenStatus/time_left",
            "getWhitelampStatus/rest_time",
        ),
        Ignored(
            IgnoreKind.MEANINGLESS,
            "Countdown of a running light or siren, which changes faster than a "
            "refresh",
        ),
    ),
    **dict.fromkeys(
        (
            f"getGeneralDeviceList/general_camera_manage/paired_general_device_list/"
            f"[]/{member}"
            for member in (
                "AI_enhance_enabled",
                "ai_camera_support",
                "ai_enhance",
                "ai_hub_support",
            )
        ),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "The image enhancement a hub offers its cameras is left to the vendor app",
        ),
    ),
    "getGeneralDeviceList/general_camera_manage/paired_general_device_list/[]/"
    "backup_wifi": Ignored(
        IgnoreKind.PRIVATE,
        "Backup network a hub keeps for a camera, which names a network of the home",
    ),
    "getGeneralDeviceList/general_camera_manage/paired_general_device_list/[]/"
    "network_mode": Ignored(
        IgnoreKind.MEANINGLESS,
        "Way a camera listed apart by a hub reaches the network, whose values are "
        "not known",
    ),
    "getGeneralDeviceList/general_camera_manage/paired_general_device_list/[]/"
    "parent_device_id": Ignored(
        IgnoreKind.DUPLICATE,
        "Identifier of the hub that lists the camera, which the integration knows",
    ),
    "getLastAlarmInfo/msg_alarm": Ignored(
        IgnoreKind.DUPLICATE,
        "Alarm settings of older firmware, read only when no newer read holds them",
    ),
    "getLdc/image": Ignored(
        IgnoreKind.DUPLICATE,
        "This read answers the whole image module: the lens correction is taken "
        "from it, the other members under the light frequency and night vision "
        "reads",
    ),
    "getRotationStatus/image": Ignored(
        IgnoreKind.DUPLICATE,
        "This read answers the whole image module: the flip is taken from it, the "
        "other members under the light frequency and night vision reads",
    ),
    "getWhitelampConfig/image": Ignored(
        IgnoreKind.DUPLICATE,
        "This read answers the whole image module: the white lamp settings are "
        "taken from it, the other members under the light frequency and night "
        "vision reads",
    ),
    "getLightFrequencyInfo/image/common": Ignored(
        IgnoreKind.LEFT_OUT,
        "Exposure, white balance, infrared and image tuning are left to the vendor "
        "app, but for the light frequency",
    ),
    **dict.fromkeys(
        (
            f"getNightVisionModeConfig/image/switch/{member}"
            for member in ("flip_type", "ldc", "wtl_force_time", "wtl_intensity_level")
        ),
        Ignored(
            IgnoreKind.DUPLICATE,
            "Read through the image read it belongs to: rotation, lens correction "
            "or white lamp",
        ),
    ),
    **dict.fromkeys(
        (
            f"getNightVisionModeConfig/image/switch/{member}"
            for member in ("force_wtl_state", "wtl_manual_start_flag")
        ),
        Ignored(
            IgnoreKind.DUPLICATE,
            "Whether the white lamp is lit is read from the white lamp status",
        ),
    ),
    **dict.fromkeys(
        (
            f"getNightVisionModeConfig/image/switch/{member}"
            for member in (
                "best_view_distance",
                "clear_licence_plate_mode",
                "full_color_min_keep_time",
                "full_color_people_enhance",
                "image_scene_mode",
                "image_scene_mode_autoday",
                "image_scene_mode_autonight",
                "image_scene_mode_common",
                "image_scene_mode_shedday",
                "image_scene_mode_shednight",
                "overexposure_people_suppression",
                "rotate_type",
            )
        ),
        Ignored(
            IgnoreKind.LEFT_OUT, "Image enhancement presets are left to the vendor app"
        ),
    ),
    **dict.fromkeys(
        (
            f"getNightVisionModeConfig/image/switch/{member}"
            for member in ("schedule_end_time", "schedule_start_time", "switch_mode")
        ),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "The schedule that switches between day and night images is left to "
            "the vendor app",
        ),
    ),
    "getMatterSetupInfo": _MATTER_CODE,
    "getRingStatus": Ignored(
        IgnoreKind.LEFT_OUT, "The ring switch of a doorbell is left to the vendor app"
    ),
    **dict.fromkeys(
        (
            f"getTargetTrackConfig/target_track/target_track_info/{member}"
            for member in ("back_time", "track_mode", "track_time")
        ),
        Ignored(
            IgnoreKind.LEFT_OUT,
            "Timings of the tracking of a target are left to the vendor app",
        ),
    ),
    "getTimezone/system/basic/timing_mode": Ignored(
        IgnoreKind.MEANINGLESS,
        "How the device sets its clock, whose effect the clock offset shows",
    ),
    "getVideoCapability/video_capability": Ignored(
        IgnoreKind.LEFT_OUT,
        "Ranges of the encoder settings, which are left to the vendor app but for "
        "high dynamic range",
    ),
    "getVideoQualities/video/main": Ignored(
        IgnoreKind.LEFT_OUT,
        "Encoder settings of the main stream are left to the vendor app but for "
        "high dynamic range",
    ),
    "get_led_info/bri_config": Ignored(
        IgnoreKind.LEFT_OUT,
        "The brightness of the status light is left to the vendor app",
    ),
    "get_led_info/led_status": Ignored(
        IgnoreKind.DUPLICATE, "Whether the status light is lit follows from its rule"
    ),
    "get_led_info/night_mode": Ignored(
        IgnoreKind.LEFT_OUT,
        "The night period of the status light is left to the vendor app",
    ),
    "get_temperature_correction/offset": Ignored(
        IgnoreKind.LEFT_OUT,
        "The temperature offset of a radiator valve is left to the vendor app",
    ),
    "get_temperature_correction/temp_sensor_device_id": Ignored(
        IgnoreKind.LEFT_OUT,
        "The sensor a radiator valve regulates on is chosen in the vendor app",
    ),
    "get_temperature_correction/use_other_temp_sensor": Ignored(
        IgnoreKind.DUPLICATE,
        "The setting matches the state that the external sensor entity shows",
    ),
    **CORPUS_MEMBERS,
}


def text(path: FactPath) -> str:
    """Return a path written as the ledger writes it."""
    return SEPARATOR.join(path)


def split(path: str) -> FactPath:
    """Return the steps of a path written as text."""
    return tuple(path.split(SEPARATOR))


def is_read(method: str) -> bool:
    """Tell whether a method of a response table reads facts of a device."""
    return method.startswith(READ_PREFIX) or method == NEGOTIATION


def _results(response: object) -> Iterator[JsonObject]:
    """Yield the objects a response of a fixture can answer.

    A list is served one element per call, and a selection answers one case
    per request, so each of them is a result of its own; an error code holds
    no fact.
    """
    if isinstance(response, list):
        for item in response:
            yield from _results(item)
    elif isinstance(response, dict) and "by_params" in response:
        for case in _objects(response["by_params"]):
            yield from _results(case.get("response"))
    elif isinstance(response, dict):
        yield response


def _leaves(value: object, path: FactPath) -> Iterator[FactPath]:
    """Yield the path of every value at the end of a branch of an answer.

    An empty object or list ends its branch, and a lens section is read
    under the name it has on a single-lens camera, the content of every lens
    alike.
    """
    if isinstance(value, dict) and value:
        for key, item in value.items():
            if key.startswith(META_PREFIX):
                continue
            if key.endswith(LENS_SUFFIX) and isinstance(item, dict):
                for lens in item.values():
                    yield from _leaves(lens, (*path, key.removesuffix(LENS_SUFFIX)))
            else:
                yield from _leaves(item, (*path, key))
    elif isinstance(value, list) and value:
        for item in value:
            yield from _leaves(item, (*path, LIST))
    else:
        yield path if not isinstance(value, list) else (*path, LIST)


def _devices(content: JsonObject) -> Iterator[JsonObject]:
    """Yield the content of a fixture and of every device paired in it."""
    yield content
    for child in as_object(content.get("children")).values():
        yield from _devices(as_object(child))


def facts(content: JsonObject) -> frozenset[FactPath]:
    """Return the path of every member the reads of a fixture answer."""
    return frozenset(
        path
        for device in _devices(content)
        for method, response in as_object(device.get("responses")).items()
        if is_read(method)
        for result in _results(response)
        for path in _leaves(result, (method,))
    )


def _component_names(items: object) -> Iterator[str]:
    """Yield the names of the components of a component list of either shape."""
    for item in _objects(items):
        if isinstance(name := item.get("name", item.get("id")), str):
            yield name


def _objects(value: object) -> Iterator[JsonObject]:
    """Yield the objects of a list, nothing when the value is no list."""
    for item in value if isinstance(value, list) else ():
        if isinstance(item, dict):
            yield item


def _component_lists(responses: JsonObject) -> Iterator[object]:
    """Yield the component lists a response table answers, of either dialect."""
    for result in _results(responses.get(catalog.COMPONENTS.method)):
        yield as_object(result.get("app_component")).get("app_component_list")
    for result in _results(responses.get(catalog.SMART_COMPONENTS.method)):
        yield result.get("component_list")
    for query in (catalog.CHILD_COMPONENTS, catalog.SMART_CHILD_COMPONENTS):
        for result in _results(responses.get(query.method)):
            for entry in _objects(result.get("child_component_list")):
                yield entry.get("component_list")


def components(content: JsonObject) -> frozenset[str]:
    """Return every component a fixture negotiates, for the device or its children."""
    return frozenset(
        name
        for device in _devices(content)
        for items in _component_lists(as_object(device.get("responses")))
        for name in _component_names(items)
    )


@cache
def descriptions() -> tuple[TapoKasaEntityDescription, ...]:
    """Return every entity description the platforms declare at module level."""
    found: list[TapoKasaEntityDescription] = []

    def collect(value: object) -> None:
        """Collect the descriptions a value is or holds."""
        if isinstance(value, TapoKasaEntityDescription):
            found.append(value)
        elif isinstance(value, (tuple, list, frozenset, set)):
            for item in value:
                collect(item)
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)

    for platform in _PLATFORMS:
        for value in vars(
            importlib.import_module(f"custom_components.tapo_kasa.{platform}")
        ).values():
            collect(value)
    return tuple({id(item): item for item in found}.values())


def _modules() -> Iterator[tuple[ModuleType, ast.AST]]:
    """Yield every module of the integration with its syntax tree, but the diagnostics."""
    for path in sorted(INTEGRATION.rglob("*.py")):
        if path.name == DIAGNOSTICS:
            continue
        parts = path.relative_to(INTEGRATION).with_suffix("").parts
        yield (
            importlib.import_module(
                ".".join(
                    (
                        *INTEGRATION.parts[-2:],
                        *(part for part in parts if part != "__init__"),
                    )
                )
            ),
            ast.parse(path.read_text(encoding="utf-8")),
        )


def _resolve(node: ast.expr, module: ModuleType) -> object:
    """Return what a name or an attribute stands for in a module, None when unknown."""
    match node:
        case ast.Name(id=name):
            return getattr(module, name, None)
        case ast.Attribute(value=owner, attr=name):
            return getattr(_resolve(owner, module), name, None)
    return None


def _constant(node: ast.expr, module: ModuleType) -> object:
    """Return the value of a literal or of a constant a module names, None when unknown."""
    return node.value if isinstance(node, ast.Constant) else _resolve(node, module)


def _steps(node: ast.expr, module: ModuleType) -> tuple[str, ...] | None:
    """Return the steps an argument of a read names, None when they are not constant.

    A step is a string, written as it is or named by a constant of the
    module; a tuple of strings named by a constant is unpacked into steps.
    """
    if isinstance(node, ast.Starred):
        value = _constant(node.value, module)
        return (
            value
            if isinstance(value, tuple) and all(isinstance(step, str) for step in value)
            else None
        )
    return (value,) if isinstance(value := _constant(node, module), str) else None


def _holds_components(node: ast.expr) -> bool:
    """Tell whether an expression is the components of a device, by its name."""
    return COMPONENTS in _names(node) and isinstance(node, (ast.Name, ast.Attribute))


def _tested_component(node: ast.AST) -> ast.expr | None:
    """Return the expression of the component a node tests by name, if any.

    A module tests a component as name in components, or reads its version
    as components.get(name).
    """
    match node:
        case ast.Compare(
            left=name, ops=[ast.In() | ast.NotIn()], comparators=[holder]
        ) if _holds_components(holder):
            return name
        case ast.Call(
            func=ast.Attribute(attr=method, value=holder), args=[name, *_]
        ) if method == SNAPSHOT_READ and _holds_components(holder):
            return name
    return None


def components_in(module: ModuleType, tree: ast.AST) -> Iterator[str]:
    """Yield the components a module tests by a constant name."""
    for node in ast.walk(tree):
        if (expression := _tested_component(node)) is not None and isinstance(
            name := _constant(expression, module), str
        ):
            yield name


def reads_in(module: ModuleType, tree: ast.AST) -> Iterator[FactPath]:
    """Yield the paths a module reads from snapshots with constant steps.

    A module reads a value as snapshot.get(query, *steps): a call whose read
    and steps are all constants gives the path of what it reads, under every
    root of its read. A call with a step known only at run time is left to
    HandledRecorder.
    """
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == SNAPSHOT_READ
            and node.args
            and isinstance(query := _resolve(node.args[0], module), TapoKasaQuery)
            and None not in (steps := [_steps(arg, module) for arg in node.args[1:]])
        ):
            path = tuple(chain.from_iterable(step for step in steps if step))
            for root in QUERY_ROOTS.get(query.key, ((query.method,),)):
                yield (*root, *path)


@cache
def named_components() -> frozenset[str]:
    """Return the components the modules of the integration test by a constant name."""
    return frozenset(
        name for module, tree in _modules() for name in components_in(module, tree)
    )


@cache
def named_reads() -> frozenset[FactPath]:
    """Return the paths the modules of the integration read with constant steps."""
    return frozenset(
        path for module, tree in _modules() for path in reads_in(module, tree)
    )


@cache
def consumed_queries() -> frozenset[TapoKasaQuery]:
    """Return the reads of the catalogue something besides the client consumes.

    These are the reads of the entity descriptions and the reads any module
    of the Home Assistant layer names, but the diagnostics, which show every
    read whatever its use.
    """
    names = {
        name
        for module, tree in _modules()
        if module.__name__.count(".") <= len(INTEGRATION.parts[-2:])
        for node in ast.walk(tree)
        for name in _names(node)
    }
    return frozenset(
        {description.query for description in descriptions()}
        | {
            query
            for name, query in vars(catalog).items()
            if isinstance(query, TapoKasaQuery) and name in names
        }
    )


def _names(node: ast.AST) -> Iterator[str]:
    """Yield the name a node of a syntax tree uses, if any."""
    match node:
        case ast.Attribute(attr=name) | ast.Name(id=name):
            yield name
        case ast.alias(name=name, asname=alias):
            yield alias or name


@cache
def static_paths() -> frozenset[FactPath]:
    """Return the paths the entity descriptions, the modules and the client read."""
    return frozenset(
        {
            (*root, *(ANY if step == MEMBER else step for step in description.path))
            for description in descriptions()
            for root in QUERY_ROOTS[description.query.key]
        }
        | named_reads()
        | {
            (*holder, member)
            for holder in IDENTITY_HOLDERS
            for member in IDENTITY_MEMBERS
        }
        | set(CLIENT_PATHS)
    )


@cache
def static_components() -> frozenset[str]:
    """Return the components the catalogue, the descriptions and the modules name.

    The modules test a few by name as well, and the client reads the
    components of battery powered devices from its own constants.
    """
    return frozenset(
        {
            component
            for query in ALL_QUERIES
            if query.component is not None
            for component in (query.component, *query.alternatives)
        }
        | named_components()
        | {
            description.component
            for description in descriptions()
            if description.component is not None
        }
        | client_device._BATTERY_COMPONENTS
    )


def reaches(handled: FactPath, path: FactPath) -> bool:
    """Tell whether a handled path leads to a path or goes through it.

    ANY stands for any member. A handled path goes through a path that ends
    at an empty object or list, or at a value where the integration expects
    an object: the integration reads that member either way.
    """
    return all(
        step in (ANY, member) for step, member in zip(handled, path, strict=False)
    )


def covers(prefix: FactPath, path: FactPath) -> bool:
    """Tell whether a path starts with a prefix, ANY standing for any member."""
    return len(prefix) <= len(path) and reaches(prefix, path)


def ignored_member(path: FactPath) -> str | None:
    """Return the entry of the ledger that covers a path, None when none does."""
    return next(
        (entry for entry in IGNORED_MEMBERS if covers(split(entry), path)), None
    )


def unhandled(
    paths: Iterable[FactPath], handled: Iterable[FactPath]
) -> frozenset[FactPath]:
    """Return the paths no handled path reaches."""
    prefixes = tuple(handled)
    return frozenset(
        path for path in paths if not any(reaches(prefix, path) for prefix in prefixes)
    )


class _RecordingDict(dict[str, Any]):
    """Object of an answer that records the members read from it."""

    def __init__(
        self,
        data: Mapping[str, Any],
        record: Callable[[FactPath], None],
        path: FactPath,
    ) -> None:
        """Copy an object, recording reads under its path."""
        super().__init__(data)
        self._record = record
        self._path = path

    def _read(self, key: str, value: Any) -> Any:
        """Record the read of a member and return its value, wrapped when a container."""
        return _wrap(value, self._record, (*self._path, key))

    @override
    def __getitem__(self, key: str) -> Any:
        """Return a member, recording its read."""
        return self._read(key, super().__getitem__(key))

    @override
    def get(self, key: str, default: Any = None) -> Any:
        """Return a member or a default, recording the read of a member present."""
        return self._read(key, super().__getitem__(key)) if key in self else default

    @override
    def __contains__(self, key: object) -> bool:
        """Tell whether a member is present, a read of it when it is a value."""
        present = super().__contains__(key)
        if present and isinstance(key, str):
            _wrap(super().__getitem__(key), self._record, (*self._path, key))
        return present

    @override
    def items(self) -> Any:
        """Return the members with their values, each one read."""
        return [(key, self._read(key, value)) for key, value in super().items()]

    @override
    def values(self) -> Any:
        """Return the values of the members, each one read."""
        return [value for _, value in self.items()]


class _RecordingList(list[Any]):
    """List of an answer that records the elements read from it."""

    def __init__(
        self, data: Iterable[Any], record: Callable[[FactPath], None], path: FactPath
    ) -> None:
        """Copy a list, recording reads under its path."""
        super().__init__(data)
        self._record = record
        self._path = path

    @override
    def __getitem__(self, index: Any) -> Any:
        """Return an element, recording its read."""
        value = super().__getitem__(index)
        return (
            _wrap(value, self._record, (*self._path, LIST))
            if not isinstance(index, slice)
            else [_wrap(item, self._record, (*self._path, LIST)) for item in value]
        )

    @override
    def __iter__(self) -> Iterator[Any]:
        """Iterate over the elements, recording each read."""
        return (
            _wrap(item, self._record, (*self._path, LIST))
            for item in super().__iter__()
        )


def _wrap(value: Any, record: Callable[[FactPath], None], path: FactPath) -> Any:
    """Return a value whose reads are recorded under its path.

    A value that is no container, or an empty one, is read at once and its
    path recorded; so is a list of values, whose elements are leaves alike.
    """
    if isinstance(value, dict) and value:
        return _RecordingDict(value, record, path)
    if isinstance(value, list) and any(
        isinstance(item, (dict, list)) for item in value
    ):
        return _RecordingList(value, record, path)
    record((*path, LIST) if isinstance(value, list) else path)
    return value


class HandledRecorder:
    """Records what the integration reads from its snapshots while it runs.

    Used as a context manager around a setup, it records each member read
    from a snapshot, at its path in the answer of its read, and the key of
    each read consulted. The diagnostics read every member and are not to
    run inside it.
    """

    def __init__(self) -> None:
        """Start with nothing read."""
        self.paths: set[FactPath] = set()
        self.queries: set[str] = set()
        original = TapoKasaSnapshot.get

        def get(snapshot: TapoKasaSnapshot, query: TapoKasaQuery, *path: str) -> Any:
            """Return a value of a snapshot, recording its read under every root."""
            if (value := original(snapshot, query, *path)) is None:
                return None
            self.queries.add(query.key)
            roots = QUERY_ROOTS.get(query.key, ((query.method,),))
            return _wrap(
                value,
                lambda read: self.paths.update((*root, *read) for root in roots),
                path,
            )

        self._patch = patch.object(TapoKasaSnapshot, "get", get)

    def __enter__(self) -> Self:
        """Start recording."""
        self._patch.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Stop recording."""
        self._patch.stop()
