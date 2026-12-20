"""Read catalogue of the Tapo / Kasa client.

Every read the client can send to a device is declared here once, as a
constant that names the wire method, its parameters and the conditions under
which a device is asked: the kinds of device it applies to, the component the
device must have negotiated, and whether it goes to devices reached directly,
to the children of a hub, or to both. The result of a read is stored in a
snapshot under the key of its constant, which is what the rest of the
integration refers to instead of method names.

A component gate is only set where the presence of the component is known to
predict the answer exactly. A read without a gate is simply tried: the device
layer stops sending the ones a device keeps refusing.

Several reads share a wire method and differ by their parameters, since on
these devices the parameters, far more than the method name, decide what is
answered. They carry distinct keys. The reads of the image module are the
opposite case: a camera reached directly answers each of them with the whole
section, while the child of a hub only answers the field the method is named
after, so each setting is read through the method that owns it.

The module also holds the small builders of write requests, which nest a value
under a path the same way the reads select it, and the accessors that read a
snapshot the way the device layer stores it.
"""

from typing import Any, Final

from .models import (
    LENSED_KINDS,
    JsonObject,
    TapoKasaDeviceKind,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
)

# Kind of the only device that lists children.
_HUB: Final = frozenset({TapoKasaDeviceKind.HUB})

# Kind of the devices that speak the chime vocabulary.
_CHIME: Final = frozenset({TapoKasaDeviceKind.CHIME})

# Suffix a multi-lens device adds to the name of a section it answers once per
# lens, keyed by lens number.
LENS_SUFFIX: Final = "_chn"

# Member of the parameters that lists the lenses a read or a write is about.
LENS_KEY: Final = "chn_id"

# Member of the result of the child list of a hub that holds the list itself.
CHILD_LIST_KEY: Final = "child_device_list"

# Identity of the device: model, versions, addresses, name, and the battery
# state of a battery powered device.
DEVICE_INFO: Final = TapoKasaQuery(
    key="device_info",
    method="getDeviceInfo",
    params={"device_info": {"name": ["basic_info"]}},
)

# Components of the device with their versions, which gate the other reads.
# Asked once when the device is connected, never during a refresh.
COMPONENTS: Final = TapoKasaQuery(
    key="components",
    method="getAppComponentList",
    params={"app_component": {"name": "app_component_list"}},
)

# Lenses of a multi-lens camera, each with its number and its name.
LENSES: Final = TapoKasaQuery(
    key="lenses",
    method="getAllChnInfo",
    params={"system": {"table": "chn_info"}},
    kinds=LENSED_KINDS,
)

# Network link: wired or wireless, network name and signal strength. A child
# is linked to its hub, not to the network.
CONNECTION: Final = TapoKasaQuery(
    key="connection",
    method="getConnectionType",
    params={"network": {"get_connection_type": []}},
    children=False,
)

# Network address the device currently holds.
IP_ADDRESS: Final = TapoKasaQuery(
    key="ip_address",
    method="getDeviceIpAddress",
    params={"network": {"name": ["wan"]}},
    children=False,
)

# Time zone of the device, as an offset and as a zone name.
TIMEZONE: Final = TapoKasaQuery(
    key="timezone", method="getTimezone", params={"system": {"name": ["basic"]}}
)

# Clock of the device, as Unix time and as local wall-clock text.
CLOCK: Final = TapoKasaQuery(
    key="clock", method="getClockStatus", params={"system": {"name": "clock_status"}}
)

# Daylight saving rule the device applies to its clock.
DST: Final = TapoKasaQuery(
    key="dst",
    method="getDstRule",
    params={"system": {"name": "dst"}},
    children=False,
)

# Diagnose mode, in which the device sends logs to the vendor.
DIAGNOSE_MODE: Final = TapoKasaQuery(
    key="diagnose_mode",
    method="getDiagnoseMode",
    params={"system": {"name": "sys"}},
    children=False,
)

# State of the firmware update machinery of the device.
FIRMWARE_STATUS: Final = TapoKasaQuery(
    key="firmware_status",
    method="getFirmwareUpdateStatus",
    params={"cloud_config": {"name": "upgrade_status"}},
)

# Firmware the vendor offers for the device, as the device kept it from its
# last check: version, date and release notes, all empty when nothing is
# offered. The device answers from what it holds, without asking the vendor.
FIRMWARE_LATEST: Final = TapoKasaQuery(
    key="firmware_latest",
    method="getCloudConfig",
    params={"cloud_config": {"name": ["upgrade_info"]}},
)

# Automatic firmware update: whether it is enabled and at what time it runs.
AUTO_UPGRADE: Final = TapoKasaQuery(
    key="auto_upgrade",
    method="getFirmwareAutoUpgradeConfig",
    params={"auto_upgrade": {"name": ["common"]}},
    children=False,
)

# Scheduled restart of the device.
REBOOT_SCHEDULE: Final = TapoKasaQuery(
    key="reboot_schedule",
    method="getReboot",
    params={"timing_reboot": {"name": ["reboot"]}},
    children=False,
)

# Status LED of the device.
LED: Final = TapoKasaQuery(
    key="led",
    method="getLedStatus",
    params={"led": {"name": ["config"]}},
    component="led",
)

# Memory card: presence, state and space.
STORAGE: Final = TapoKasaQuery(
    key="storage",
    method="getSdCardStatus",
    params={"harddisk_manage": {"table": ["hd_info"]}},
)

# Privacy mode, which masks the lens.
LENS_MASK: Final = TapoKasaQuery(
    key="lens_mask",
    method="getLensMaskConfig",
    params={"lens_mask": {"name": ["lens_mask_info"]}},
    component="lensMask",
    kinds=LENSED_KINDS,
)

# Privacy zones, the areas blacked out in the image.
PRIVACY_ZONES: Final = TapoKasaQuery(
    key="privacy_zones",
    method="getCoverConfig",
    params={"cover": {"name": ["cover"]}},
    kinds=LENSED_KINDS,
)

# Push notifications sent by the device, plain and with a picture.
NOTIFICATIONS: Final = TapoKasaQuery(
    key="notifications",
    method="getMsgPushConfig",
    params={"msg_push": {"name": ["chn1_msg_push_info"]}},
    kinds=LENSED_KINDS,
)

# Motion detection: switch and sensitivity.
MOTION_DETECTION: Final = TapoKasaQuery(
    key="motion_detection",
    method="getDetectionConfig",
    params={"motion_detection": {"name": ["motion_det"]}},
    component="detection",
    kinds=LENSED_KINDS,
)

# Person detection. The module is spelled people_detection on the wire.
PERSON_DETECTION: Final = TapoKasaQuery(
    key="person_detection",
    method="getPersonDetectionConfig",
    params={"people_detection": {"name": ["detection"]}},
    component="personDetection",
    kinds=LENSED_KINDS,
)

# Vehicle detection.
VEHICLE_DETECTION: Final = TapoKasaQuery(
    key="vehicle_detection",
    method="getVehicleDetectionConfig",
    params={"vehicle_detection": {"name": ["detection"]}},
    component="vehicleDetection",
    kinds=LENSED_KINDS,
)

# Pet detection.
PET_DETECTION: Final = TapoKasaQuery(
    key="pet_detection",
    method="getPetDetectionConfig",
    params={"pet_detection": {"name": ["detection"]}},
    component="petDetection",
    kinds=LENSED_KINDS,
)

# Baby cry detection, which the wire abbreviates to BCD.
BABY_CRY_DETECTION: Final = TapoKasaQuery(
    key="baby_cry_detection",
    method="getBCDConfig",
    params={"sound_detection": {"name": ["bcd"]}},
    component="babyCryDetection",
    kinds=LENSED_KINDS,
)

# Dog bark detection.
BARK_DETECTION: Final = TapoKasaQuery(
    key="bark_detection",
    method="getBarkDetectionConfig",
    params={"bark_detection": {"name": ["detection"]}},
    component="barkDetection",
    kinds=LENSED_KINDS,
)

# Cat meow detection.
MEOW_DETECTION: Final = TapoKasaQuery(
    key="meow_detection",
    method="getMeowDetectionConfig",
    params={"meow_detection": {"name": ["detection"]}},
    component="meowDetection",
    kinds=LENSED_KINDS,
)

# Glass break detection.
GLASS_DETECTION: Final = TapoKasaQuery(
    key="glass_detection",
    method="getGlassDetectionConfig",
    params={"glass_detection": {"name": ["detection"]}},
    component="glassDetection",
    kinds=LENSED_KINDS,
)

# Tamper detection. Older firmware answers it without listing the component,
# so the read has no gate.
TAMPER_DETECTION: Final = TapoKasaQuery(
    key="tamper_detection",
    method="getTamperDetectionConfig",
    params={"tamper_detection": {"name": ["tamper_det"]}},
    kinds=LENSED_KINDS,
)

# Line crossing detection, with its arming schedule.
LINE_CROSSING_DETECTION: Final = TapoKasaQuery(
    key="line_crossing_detection",
    method="getLinecrossingDetectionConfig",
    params={"linecrossing_detection": {"name": ["detection", "arming_schedule"]}},
    component="linecrossingDetection",
    kinds=LENSED_KINDS,
)

# Image settings: both sections of the image module on a camera reached
# directly, the lens distortion correction alone on the child of a hub.
IMAGE: Final = TapoKasaQuery(
    key="image",
    method="getLdc",
    params={"image": {"name": ["switch", "common"]}},
    kinds=LENSED_KINDS,
)

# Mains frequency the exposure is matched to.
LIGHT_FREQUENCY: Final = TapoKasaQuery(
    key="light_frequency",
    method="getLightFrequencyInfo",
    params={"image": {"name": ["common"]}},
    kinds=LENSED_KINDS,
)

# Image flip.
ROTATION: Final = TapoKasaQuery(
    key="rotation",
    method="getRotationStatus",
    params={"image": {"name": ["switch"]}},
    kinds=LENSED_KINDS,
)

# Night vision mode currently selected.
NIGHT_VISION: Final = TapoKasaQuery(
    key="night_vision",
    method="getNightVisionModeConfig",
    params={"image": {"name": ["switch"]}},
    kinds=LENSED_KINDS,
)

# Lamps of the device and the night vision modes it offers.
NIGHT_VISION_CAPABILITY: Final = TapoKasaQuery(
    key="night_vision_capability",
    method="getNightVisionCapability",
    params={"image_capability": {"name": ["supplement_lamp"]}},
    kinds=LENSED_KINDS,
)

# White lamp: whether it is forced on and for how long it stays so. Cameras
# without a white lamp answer it too, and one model has the lamp without the
# component, so the read has no gate.
WHITE_LAMP_STATUS: Final = TapoKasaQuery(
    key="white_lamp_status",
    method="getWhitelampStatus",
    params={"image": {"get_wtl_status": ["null"]}},
    kinds=LENSED_KINDS,
)

# White lamp settings: intensity and duration of a forced lighting.
WHITE_LAMP_CONFIG: Final = TapoKasaQuery(
    key="white_lamp_config",
    method="getWhitelampConfig",
    params={"image": {"name": ["switch"]}},
    kinds=LENSED_KINDS,
)

# Scale of the white lamp intensity, which depends on the model.
WHITE_LAMP_CAPABILITY: Final = TapoKasaQuery(
    key="white_lamp_capability",
    method="getWhitelampCapability",
    params={"image_capability": {"name": "white_lamp"}},
    kinds=LENSED_KINDS,
)

# Floodlight: whether it is lit.
FLOODLIGHT_STATUS: Final = TapoKasaQuery(
    key="floodlight_status",
    method="getFloodlightStatus",
    params={"floodlight": {"get_floodlight_status": ""}},
    kinds=LENSED_KINDS,
)

# Floodlight settings.
FLOODLIGHT_CONFIG: Final = TapoKasaQuery(
    key="floodlight_config",
    method="getFloodlightConfig",
    params={"floodlight": {"name": "config"}},
    kinds=LENSED_KINDS,
)

# Ranges of the floodlight settings.
FLOODLIGHT_CAPABILITY: Final = TapoKasaQuery(
    key="floodlight_capability",
    method="getFloodlightCapability",
    params={"floodlight": {"name": "capability"}},
    kinds=LENSED_KINDS,
)

# Night light of a baby monitor: state and intensity.
NIGHT_LIGHT: Final = TapoKasaQuery(
    key="night_light",
    method="getNightlightStatus",
    params={"nightlight": {"get_nightlight_status": 0}},
    kinds=LENSED_KINDS,
)

# Alarm settings of battery powered and older devices, answered flat. A hub
# has no alarm of its own and never answers it.
ALARM_CONFIG: Final = TapoKasaQuery(
    key="alarm_config",
    method="getAlarmConfig",
    params={"msg_alarm": {}},
    kinds=LENSED_KINDS,
)

# Alarm settings of current cameras, with the ranges they accept and the
# sounds recorded by the user.
ALERT_CONFIG: Final = TapoKasaQuery(
    key="alert_config",
    method="getAlertConfig",
    params={
        "msg_alarm": {
            "name": ["chn1_msg_alarm_info", "capability"],
            "table": ["usr_def_audio"],
        }
    },
    kinds=LENSED_KINDS,
)

# Same alarm settings without the ranges, for firmware that refuses the read
# when the ranges are asked.
ALERT_CONFIG_BASIC: Final = TapoKasaQuery(
    key="alert_config_basic",
    method="getAlertConfig",
    params={"msg_alarm": {"name": ["chn1_msg_alarm_info"], "table": ["usr_def_audio"]}},
    kinds=LENSED_KINDS,
)

# Alarm settings again, through the only method older firmware reads them by.
# The children of a hub give their alarm settings through the flat read
# instead, so they are not asked: the read would cost them a second relayed
# request, since it shares its method with the last detection.
ALARM_INFO: Final = TapoKasaQuery(
    key="alarm_info",
    method="getLastAlarmInfo",
    params={"msg_alarm": {"name": ["chn1_msg_alarm_info"]}},
    kinds=LENSED_KINDS,
    children=False,
)

# Time and type of the last detection, which is the only trace of a detection
# a battery powered child of a hub leaves between two refreshes.
LAST_ALARM: Final = TapoKasaQuery(
    key="last_alarm",
    method="getLastAlarmInfo",
    params={"system": {"name": ["last_alarm_info"]}},
    component="detection",
    kinds=LENSED_KINDS,
)

# Alarm sounds built into a camera.
ALERT_TYPES: Final = TapoKasaQuery(
    key="alert_types",
    method="getAlertTypeList",
    params={"msg_alarm": {"name": "alert_type"}},
    kinds=LENSED_KINDS,
)

# Kinds of detection that trigger the alarm.
ALERT_EVENT_TYPES: Final = TapoKasaQuery(
    key="alert_event_types",
    method="getAlertEventType",
    params={"msg_alarm": {"table": "msg_alarm_type"}},
    kinds=LENSED_KINDS,
)

# Siren of a camera: whether it sounds.
SIREN_STATUS: Final = TapoKasaQuery(
    key="siren_status",
    method="getSirenStatus",
    params={"msg_alarm": {}},
    kinds=LENSED_KINDS,
)

# Siren sounds of a camera.
SIREN_TYPES: Final = TapoKasaQuery(
    key="siren_types",
    method="getSirenTypeList",
    params={"msg_alarm": {}},
    kinds=LENSED_KINDS,
)

# Siren of a hub: whether it sounds and for how long still.
HUB_SIREN_STATUS: Final = TapoKasaQuery(
    key="hub_siren_status",
    method="getSirenStatus",
    params={"siren": {}},
    component="siren",
    kinds=_HUB,
)

# Siren settings of a hub: sound, volume and duration.
HUB_SIREN_CONFIG: Final = TapoKasaQuery(
    key="hub_siren_config",
    method="getSirenConfig",
    params={"siren": {}},
    component="siren",
    kinds=_HUB,
)

# Siren sounds of a hub.
HUB_SIREN_TYPES: Final = TapoKasaQuery(
    key="hub_siren_types",
    method="getSirenTypeList",
    params={"siren": {}},
    component="siren",
    kinds=_HUB,
)

# Speaker and microphone settings, and whether recordings carry sound. The
# read is kept away from hubs, some of which answer it with a broken batch.
AUDIO: Final = TapoKasaQuery(
    key="audio",
    method="getAudioConfig",
    params={"audio_config": {"name": ["speaker", "microphone", "record_audio"]}},
    kinds=LENSED_KINDS,
)

# Settings of the main video stream.
VIDEO_QUALITIES: Final = TapoKasaQuery(
    key="video_qualities",
    method="getVideoQualities",
    params={"video": {"name": ["main"]}},
    kinds=LENSED_KINDS,
)

# Resolutions, codecs and rates the video streams accept.
VIDEO_CAPABILITY: Final = TapoKasaQuery(
    key="video_capability",
    method="getVideoCapability",
    params={"video_capability": {"name": ["main", "minor"]}},
    kinds=LENSED_KINDS,
)

# Recording schedule of the first lens.
RECORD_PLAN: Final = TapoKasaQuery(
    key="record_plan",
    method="getRecordPlan",
    params={"record_plan": {"name": ["chn1_channel"]}},
    kinds=LENSED_KINDS,
)

# Positions saved for the pan and tilt motor, as parallel lists.
PRESETS: Final = TapoKasaQuery(
    key="presets",
    method="getPresetConfig",
    params={"preset": {"name": ["preset"]}},
    component="ptz",
    kinds=LENSED_KINDS,
)

# Automatic tracking of a moving target.
TARGET_TRACK: Final = TapoKasaQuery(
    key="target_track",
    method="getTargetTrackConfig",
    params={"target_track": {"name": ["target_track_info"]}},
    component="targetTrack",
    kinds=LENSED_KINDS,
)

# Tracking restricted to some kinds of target.
SMART_TRACK: Final = TapoKasaQuery(
    key="smart_track",
    method="getSmartTrackConfig",
    params={"smart_track": {"name": "smart_track_info"}},
    kinds=LENSED_KINDS,
)

# Patrol the motor currently runs, if any.
PATROL: Final = TapoKasaQuery(
    key="patrol",
    method="getPatrolAction",
    params={"patrol": {"get_patrol_action": {}}},
    kinds=LENSED_KINDS,
)

# Lullaby player of a baby monitor: state, track and volume.
MUSIC_CONFIG: Final = TapoKasaQuery(
    key="music_config",
    method="getMusicConfig",
    params={"music": {"get_music_config": 0}},
    kinds=LENSED_KINDS,
)

# Tracks the lullaby player holds.
MUSIC_LIST: Final = TapoKasaQuery(
    key="music_list",
    method="getMusicList",
    params={"music": {"get_music_list": 0}},
    kinds=LENSED_KINDS,
)

# Messages a doorbell can play to a visitor.
QUICK_RESPONSES: Final = TapoKasaQuery(
    key="quick_responses",
    method="getQuickRespList",
    params={"quick_response": {}},
    kinds=LENSED_KINDS,
)

# Link between the two lenses of a dual-lens camera: switch and mode.
LENS_LINKAGE: Final = TapoKasaQuery(
    key="lens_linkage",
    method="getDualCamLinkage",
    params={"dual_cam_linkage": {"name": "linkage_state"}},
    kinds=LENSED_KINDS,
)

# Kinds of target the moving lens follows for the fixed one.
LINKAGE_TARGETS: Final = TapoKasaQuery(
    key="linkage_targets",
    method="readLinkageTargetSetting",
    params={"dual_cam_linkage": {"read_linkage_target_setting": {}}},
    kinds=LENSED_KINDS,
)

# Kinds of target the link between the lenses supports.
LINKAGE_CAPABILITY: Final = TapoKasaQuery(
    key="linkage_capability",
    method="getLinkageTargetCapability",
    params={"dual_cam_linkage": {"name": "linkage_target_capability"}},
    kinds=LENSED_KINDS,
)

# Devices paired with a hub, each with its identity and current state. The
# list is served in pages.
CHILD_DEVICES: Final = TapoKasaQuery(
    key="child_devices",
    method="getChildDeviceList",
    params={"childControl": {"start_index": 0}},
    component="childControl",
    kinds=_HUB,
    children=False,
)

# Components of the devices paired with a hub, served in pages as well.
CHILD_COMPONENTS: Final = TapoKasaQuery(
    key="child_components",
    method="getChildDeviceComponentList",
    params={"childControl": {"start_index": 0}},
    component="childControl",
    kinds=_HUB,
    children=False,
)

# Identity and state of a chime: model, versions, addresses, name, signal and
# status LED.
CHIME_INFO: Final = TapoKasaQuery(
    key="chime_info", method="get_device_info", kinds=_CHIME
)

# Doorbells paired with a chime, as a list of MAC addresses.
CHIME_PAIRS: Final = TapoKasaQuery(
    key="chime_pairs", method="get_pair_list", kinds=_CHIME
)

# Ringtones a chime can play.
CHIME_ALARM_TYPES: Final = TapoKasaQuery(
    key="chime_alarm_types", method="get_support_alarm_type_list", kinds=_CHIME
)

# Clock of a chime.
CHIME_TIME: Final = TapoKasaQuery(
    key="chime_time", method="get_device_time", kinds=_CHIME
)

# Firmware the vendor offers for a chime, with whether the chime should
# install it.
CHIME_LATEST_FW: Final = TapoKasaQuery(
    key="chime_latest_fw", method="get_latest_fw", kinds=_CHIME
)

# Download and installation state of a firmware update of a chime.
CHIME_FW_DOWNLOAD: Final = TapoKasaQuery(
    key="chime_fw_download", method="get_fw_download_state", kinds=_CHIME
)

# Ringtone settings of a chime, read once per paired doorbell with the MAC
# address of the doorbell as parameter. Its result maps each MAC address, as
# the chime lists it, to the settings of that doorbell.
CHIME_ALARMS: Final = TapoKasaQuery(
    key="chime_alarms", method="get_chime_alarm_configure", kinds=_CHIME
)

# Reads of a refresh in the vocabulary of cameras, doorbells and their hubs.
CAMERA_QUERIES: Final = (
    DEVICE_INFO,
    LENSES,
    CONNECTION,
    IP_ADDRESS,
    TIMEZONE,
    CLOCK,
    DST,
    DIAGNOSE_MODE,
    FIRMWARE_STATUS,
    FIRMWARE_LATEST,
    AUTO_UPGRADE,
    REBOOT_SCHEDULE,
    LED,
    STORAGE,
    LENS_MASK,
    PRIVACY_ZONES,
    NOTIFICATIONS,
    MOTION_DETECTION,
    PERSON_DETECTION,
    VEHICLE_DETECTION,
    PET_DETECTION,
    BABY_CRY_DETECTION,
    BARK_DETECTION,
    MEOW_DETECTION,
    GLASS_DETECTION,
    TAMPER_DETECTION,
    LINE_CROSSING_DETECTION,
    IMAGE,
    LIGHT_FREQUENCY,
    ROTATION,
    NIGHT_VISION,
    NIGHT_VISION_CAPABILITY,
    WHITE_LAMP_STATUS,
    WHITE_LAMP_CONFIG,
    WHITE_LAMP_CAPABILITY,
    FLOODLIGHT_STATUS,
    FLOODLIGHT_CONFIG,
    FLOODLIGHT_CAPABILITY,
    NIGHT_LIGHT,
    ALARM_CONFIG,
    ALERT_CONFIG,
    ALERT_CONFIG_BASIC,
    ALARM_INFO,
    LAST_ALARM,
    ALERT_TYPES,
    ALERT_EVENT_TYPES,
    SIREN_STATUS,
    SIREN_TYPES,
    HUB_SIREN_STATUS,
    HUB_SIREN_CONFIG,
    HUB_SIREN_TYPES,
    AUDIO,
    VIDEO_QUALITIES,
    VIDEO_CAPABILITY,
    RECORD_PLAN,
    PRESETS,
    TARGET_TRACK,
    SMART_TRACK,
    PATROL,
    MUSIC_CONFIG,
    MUSIC_LIST,
    QUICK_RESPONSES,
    LENS_LINKAGE,
    LINKAGE_TARGETS,
    LINKAGE_CAPABILITY,
    CHILD_DEVICES,
    CHILD_COMPONENTS,
)

# Reads of a refresh in the vocabulary of chimes.
CHIME_QUERIES: Final = (
    CHIME_INFO,
    CHIME_PAIRS,
    CHIME_ALARM_TYPES,
    CHIME_TIME,
    CHIME_LATEST_FW,
    CHIME_FW_DOWNLOAD,
    CHIME_ALARMS,
)

# Path of the alarm section of current cameras inside the reads that hold it.
ALARM_SECTION: Final = ("msg_alarm", "chn1_msg_alarm_info")

# Places of the alarm settings of a camera, each with the path of the settings
# inside its read, by precedence: the flat settings of battery powered cameras
# and of cameras paired with a hub, then the section of current firmware read
# with and without its ranges, then the one older firmware reads.
ALARM_SOURCES: Final = (
    (ALARM_CONFIG, ()),
    (ALERT_CONFIG, ALARM_SECTION),
    (ALERT_CONFIG_BASIC, ALARM_SECTION),
    (ALARM_INFO, ALARM_SECTION),
)

# Lens whose settings stand for a multi-lens camera when the camera lists it:
# the settings of the device are read from it and written for it.
MAIN_LENS: Final = 1

# Request that ends the patrol of the motor of a pan and tilt camera.
STOP_PATROL: Final = TapoKasaRequest(
    method="cruiseStop", params={"motor": {"cruise_stop": {}}}
)

# Reads a multi-lens camera answers once per lens when the lenses are named
# in the parameters.
LENS_QUERIES: Final = frozenset(
    {
        MOTION_DETECTION,
        PERSON_DETECTION,
        VEHICLE_DETECTION,
        PET_DETECTION,
        TAMPER_DETECTION,
        LINE_CROSSING_DETECTION,
        IMAGE,
        LIGHT_FREQUENCY,
        NIGHT_VISION,
        WHITE_LAMP_CONFIG,
    }
)


def on_off(enabled: bool) -> str:
    """Return the text by which the devices spell a switch position."""
    return "on" if enabled else "off"


def nest(*path: str, value: Any) -> JsonObject:
    """Return the object that holds a value under a path of nested members.

    A path of a, b and c gives {"a": {"b": {"c": value}}}, the shape of the
    parameters of nearly every write: a module, a section and a setting.
    """
    *parents, last = path
    result: JsonObject = {last: value}
    for name in reversed(parents):
        result = {name: result}
    return result


def write_request(method: str, *path: str, value: Any) -> TapoKasaRequest:
    """Return the request of a method that sets a value under a path."""
    return TapoKasaRequest(method=method, params=nest(*path, value=value))


def lens_params(module: str, section: str, values: JsonObject, lens: int) -> JsonObject:
    """Return the parameters that set a section for one lens of a multi-lens camera.

    The section is renamed with the per-lens suffix and keyed by the lens
    number as text, next to the list that names the lens.
    """
    return {module: {LENS_KEY: [lens], f"{section}{LENS_SUFFIX}": {str(lens): values}}}


def section_params(
    module: str, section: str, values: JsonObject, lens: int | None
) -> JsonObject:
    """Return the parameters that set a section, for one lens when one is given.

    Without a lens, the section is written as it is, the form of a camera
    with a single lens; with one, in the per-lens form of a multi-lens
    camera.
    """
    return (
        nest(module, section, value=values)
        if lens is None
        else lens_params(module, section, values, lens)
    )


def child_ids(snapshot: TapoKasaSnapshot) -> frozenset[str] | None:
    """Return the identifiers of the cameras a hub currently lists.

    The result is None when the snapshot holds no child list, which is the
    case of every device that is not a hub and of a hub whose list could not
    be read, so that a failed read is never taken for a hub without cameras.
    """
    return (
        frozenset(
            device_id
            for entry in entries
            if isinstance(entry, dict)
            and isinstance(device_id := entry.get("device_id"), str)
        )
        if isinstance(entries := snapshot.get(CHILD_DEVICES, CHILD_LIST_KEY), list)
        else None
    )
