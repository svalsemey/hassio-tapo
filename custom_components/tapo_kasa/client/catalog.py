"""Read catalogue of the Tapo / Kasa client.

Every read the client can send to a device is declared here once, as a
constant that names the wire method, its parameters and the conditions under
which a device is asked: the kinds of device it applies to, the component the
device must have negotiated, and whether it goes to devices reached directly,
to the children of a hub, or to both. The result of a read is stored in a
snapshot under the key of its constant, which is what the rest of the
integration refers to instead of method names.

A component gate is only set where the presence of the component is known to
predict the answer exactly. A gate may accept any of several components, and
may leave out the kinds of device that answer the read without listing a
component for it. A read without a gate is simply tried: the device layer
stops sending the ones a device keeps refusing.

Several reads share a wire method and differ by their parameters, since on
these devices the parameters, far more than the method name, decide what is
answered. They carry distinct keys. The reads of the image module are the
opposite case: a camera reached directly answers each of them with the whole
section, while the child of a hub only answers the field the method is named
after, so each setting is read through the method that owns it. A read may
also have a second form of its parameters, under its one key, for firmware
that refuses the first form or answers it with nothing: the device layer
then sends the second form instead.

Reads of the SMART vocabulary are named after the vocabulary when they ask
what any device speaking it answers, and after the chime when they ask what
only a chime has, the doorbells paired with it and the ringtone of each, or
what a chime is asked at a pace of its own: its clock, whose time is shown
as it reads, whereas a hub only shows how far its clock is from the one of
Home Assistant. The SMART vocabulary also serves the hubs of that family and
the sub-GHz devices they pair: such a device reports most of its state in
the entry its hub lists it with, which the device layer publishes under the
key of a read that is never sent, and answers a few reads of its own relayed
by its hub. A camera hub may list some cameras apart from its child list,
with an entry the device layer publishes the same way; it relays nothing to
them. A read that changes rarely carries the interval after which it is due
again, and is not sent before.

A few reads are kept out of the refresh, and one mapping tells when each of
them is sent instead: the component negotiations when a device is
connected, the categories a hub can pair when a pairing starts, and the
entries a hub lists devices with never. Two sets name the reads the
integration needs beside the values its entities show, and the reads kept
for diagnostics alone, so that every read of the catalogue has a use. The
members and the components other modules read or test by name are spelled
here once as well.

The module also holds the small builders of write requests, which nest a value
under a path the same way the reads select it, and the accessors that read a
snapshot the way the device layer stores it. The SMART hubs add encoders of
their own: the volume of the siren and the request that sounds it, settings
written back as the whole object read with some members changed, the
settings of a radiator valve and its child lock, the clock, the pages of the
trigger log of a paired device with the parser of their answer, and the
requests that pair and unpair devices in either dialect. The cameras a
camera hub lists apart have a parser of their own.
"""

from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any, Final

from .const import MAX_CHILDREN
from .models import (
    BUTTON_KINDS,
    CHIME_KINDS,
    HUB_KINDS,
    LENSED_KINDS,
    SUB_GHZ_KINDS,
    SWITCH_KINDS,
    THERMOSTAT_KINDS,
    JsonObject,
    TapoKasaAlarmVolume,
    TapoKasaChildList,
    TapoKasaDialect,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    TapoKasaTriggerLog,
    TapoKasaTriggerPage,
    as_integer,
    as_object,
    as_objects,
    as_text,
    collect_entries,
)


class TapoKasaReadMoment(StrEnum):
    """When a read kept out of the refresh is sent."""

    # When the device is connected: at the setup of its entry and whenever
    # the entry is loaded again, never in between, whatever the firmware the
    # device reports meanwhile.
    CONNECTION = "connection"
    # When a pairing of new devices starts.
    PAIRING = "pairing"
    # Never: the device layer fills its result from another read.
    NEVER = "never"


# Kinds of the devices of the SMART vocabulary reached directly.
_SMART_ROOTS: Final = HUB_KINDS | CHIME_KINDS

# Kinds of every device of the SMART vocabulary.
_SMART_DEVICES: Final = _SMART_ROOTS | SUB_GHZ_KINDS

# Seconds between two reads of a setting that changes only when the user
# changes it, or of a state that is shown for diagnostics.
_HOURLY: Final = 3600.0

# Seconds between two reads of what changes once in days, such as a list of
# sounds or the firmware the vendor offers.
_DAILY: Final = 86400.0

# Seconds between two reads relayed to a paired device for a value that
# changes slowly, the interval at which a battery device is refreshed.
_SLOW: Final = 600.0

# Suffix a multi-lens device adds to the name of a section it answers once per
# lens, keyed by lens number.
LENS_SUFFIX: Final = "_chn"

# Member of the parameters that lists the lenses a read or a write is about.
LENS_KEY: Final = "chn_id"

# Member that holds the MAC address of a device: in the identity a device or
# its hub reports and in the answer to the discovery, and in the parameters
# and the answers of the ringtone settings of a chime, which name a paired
# doorbell by it.
MAC_ADDRESS: Final = "mac"

# Member of the result of the child list of a hub that holds the list itself.
CHILD_LIST_KEY: Final = "child_device_list"

# Member of the result of the pair list of a chime that holds the list
# itself, the MAC addresses of the doorbells paired with it.
PAIR_LIST_KEY: Final = "mac_list"

# Members of the entry of a paired device that hold the temperature and the
# humidity it measures.
CURRENT_TEMPERATURE: Final = "current_temp"
CURRENT_HUMIDITY: Final = "current_humidity"

# Members of the entry of a paired device that hold how far its temperature
# and its humidity are beyond their comfort range, 0 inside it, and the
# components of the devices that report them.
TEMPERATURE_DEVIATION: Final = "current_temp_exception"
HUMIDITY_DEVIATION: Final = "current_humidity_exception"
TEMPERATURE_COMFORT_COMPONENT: Final = "comfort_temperature"
HUMIDITY_COMFORT_COMPONENT: Final = "comfort_humidity"

# Member of the entry of a paired device that names the unit of the
# temperatures it reports and takes.
TEMPERATURE_UNIT: Final = "temp_unit"

# Member of the entry of a leak sensor that tells whether it detects water.
LEAK_STATUS: Final = "water_leak_status"

# Members of the results of the sound lists that hold the lists themselves:
# the one of a camera or a hub of the camera vocabulary, and the one of a
# SMART hub or chime.
SIREN_TYPE_LIST: Final = "siren_type_list"
ALARM_TYPE_LIST: Final = "alarm_type_list"

# Member of the entry of a radiator valve that lists the states it is in.
VALVE_STATES: Final = "trv_states"

# Member of the entry of a radiator valve that holds its target, in its unit.
VALVE_TARGET: Final = "target_temp"

# Member of the entry of a radiator valve that tells whether frost protection,
# the off mode of the valve, is on.
VALVE_FROST_PROTECTION: Final = "frost_protection_on"

# Members of the entry of a radiator valve that hold the lowest and the
# highest target it takes, in its unit.
VALVE_LOWEST_TARGET: Final = "min_control_temp"
VALVE_HIGHEST_TARGET: Final = "max_control_temp"

# Component of a paired device that measures the humidity of the room. A
# radiator valve without it may still list a humidity of 0.
HUMIDITY_COMPONENT: Final = "humidity"

# Components of a radiator valve that has a boost mode and a hold mode.
BOOST_COMPONENT: Final = "boost_mode"
HOLD_COMPONENT: Final = "holdon_mode"

# Members of the identity of a battery powered device that hold its battery
# level in percent: in the basic information of a camera, and in the entry
# of a paired device.
BATTERY_PERCENT: Final = "battery_percent"
BATTERY_PERCENTAGE: Final = "battery_percentage"

# Member of the entry of a sensor or a button paired with a hub that tells
# its battery is low.
LOW_BATTERY: Final = "at_low_battery"

# Components of a hub that pairs new devices, in the camera vocabulary and in
# the SMART vocabulary.
QUICK_SETUP_COMPONENT: Final = "childQuickSetup"
SMART_QUICK_SETUP_COMPONENT: Final = "child_quick_setup"

# Component of a device of the SMART vocabulary that updates its firmware
# from the vendor.
FIRMWARE_COMPONENT: Final = "firmware"

# Components of a SMART hub that sounds a siren, and of one that keeps a
# clock it can be told.
ALARM_COMPONENT: Final = "alarm"
TIME_COMPONENT: Final = "time"

# Component of a camera that has a pan and tilt motor.
PTZ_COMPONENT: Final = "ptz"

# Members that name the sound of an alarm, its volume and its duration in
# seconds: in the alarm settings of a camera, and in the parameters of the
# request that sounds the siren of a SMART hub or plays a ringtone of a chime.
ALARM_TYPE: Final = "alarm_type"
ALARM_VOLUME: Final = "alarm_volume"
ALARM_DURATION: Final = "alarm_duration"

# Latest Unix time in seconds a device is taken to report, the last second of
# the year 9999, the last one a date of Python holds. A later one is corrupt,
# and one with hundreds of digits could not even be turned into a float to be
# compared with a clock.
LATEST_TIMESTAMP: Final = 253402300799

# Paths of the Unix seconds of a clock inside its reads: the clock status of
# the camera vocabulary, and the time read of the SMART vocabulary, which a
# hub and a chime answer alike.
CLOCK_SECONDS: Final = ("system", "clock_status", "seconds_from_1970")
TIME_SECONDS: Final = ("timestamp",)

# Paths of the sound, the volume and the duration in seconds of an alarm
# inside the alarm settings of the SMART vocabulary: the siren settings a
# SMART hub stores, which it takes back whole, and the ringtone settings a
# chime stores for each paired doorbell, which it takes back member by
# member. Path of the flag that makes the chime ring for a doorbell, 1 or 0,
# which only the settings of a doorbell hold.
ALARM_SETTING_SOUND: Final = ("type",)
ALARM_SETTING_VOLUME: Final = ("volume",)
ALARM_SETTING_DURATION: Final = ("duration",)
ALARM_SETTING_RING: Final = ("on_off",)

# Path of the module of the camera vocabulary that holds the siren of a hub
# in the parameters of the requests that write it.
SIREN_SECTION: Final = ("siren",)

# Paths of the sound, the volume and the duration in seconds of the siren of
# a hub of the camera vocabulary inside the siren settings it reports, which
# it takes back member by member, each at the same path inside the module of
# its siren.
SIREN_SETTING_SOUND: Final = ("siren_type",)
SIREN_SETTING_VOLUME: Final = ("volume",)
SIREN_SETTING_DURATION: Final = ("duration",)

# Identity of the device: model, versions, addresses, name, and the battery
# state of a battery powered device.
DEVICE_INFO: Final = TapoKasaQuery(
    key="device_info",
    method="getDeviceInfo",
    params={"device_info": {"name": ["basic_info"]}},
)

# Components of the device with their versions, which gate the other reads.
# Kept out of the refresh, as UNREFRESHED_QUERIES tells.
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
# sounds recorded by the user. The children of a hub give their alarm
# settings through the flat read instead and do not answer this one, so they
# are not asked: the read would cost them a relayed request of its own each
# time, since it shares its method with the read below.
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
    children=False,
)

# Same alarm settings without the ranges, for firmware that refuses the read
# when the ranges are asked, kept away from the children of a hub as well.
ALERT_CONFIG_BASIC: Final = TapoKasaQuery(
    key="alert_config_basic",
    method="getAlertConfig",
    params={"msg_alarm": {"name": ["chn1_msg_alarm_info"], "table": ["usr_def_audio"]}},
    kinds=LENSED_KINDS,
    children=False,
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
    kinds=HUB_KINDS,
)

# Siren settings of a hub: sound, volume and duration.
HUB_SIREN_CONFIG: Final = TapoKasaQuery(
    key="hub_siren_config",
    method="getSirenConfig",
    params={"siren": {}},
    component="siren",
    kinds=HUB_KINDS,
)

# Siren sounds of a hub.
HUB_SIREN_TYPES: Final = TapoKasaQuery(
    key="hub_siren_types",
    method="getSirenTypeList",
    params={"siren": {}},
    component="siren",
    kinds=HUB_KINDS,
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
    component=PTZ_COMPONENT,
    kinds=LENSED_KINDS,
)

# Path of the presets inside the answer of their read, which holds them as
# parallel lists of identifiers and names.
PRESET_LIST: Final = ("preset", "preset")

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

# Messages a doorbell can play to a visitor, asked for by the table that
# lists them, as the Tapo app asks: some firmware answers the bare section
# with nothing in it. A device that refuses the table, or answers it with
# nothing, is asked for the bare section instead, which other firmware
# answers with the messages.
QUICK_RESPONSES: Final = TapoKasaQuery(
    key="quick_responses",
    method="getQuickRespList",
    params={"quick_response": {"table": ["quick_resp_audio"]}},
    fallback_params={"quick_response": {}},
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
    kinds=HUB_KINDS,
    children=False,
)

# Components of the devices paired with a hub, served in pages as well.
CHILD_COMPONENTS: Final = TapoKasaQuery(
    key="child_components",
    method="getChildDeviceComponentList",
    params={"childControl": {"start_index": 0}},
    component="childControl",
    kinds=HUB_KINDS,
    children=False,
)

# Categories a camera hub can pair. Kept out of the refresh, as
# UNREFRESHED_QUERIES tells.
CHILD_CATEGORIES: Final = TapoKasaQuery(
    key="child_categories",
    method="getSupportChildDeviceCategory",
    params={"childControl": {}},
    component=QUICK_SETUP_COMPONENT,
    kinds=HUB_KINDS,
    children=False,
)

# Section of the answers of a camera hub about the cameras it lists apart from
# its child list, and the member of that section that lists them.
_GENERAL_SECTION: Final = "general_camera_manage"
_GENERAL_LIST: Final = "paired_general_device_list"

# Path of the list of the cameras a camera hub lists apart, in the answer of
# the read of that list.
GENERAL_LIST_PATH: Final = (_GENERAL_SECTION, _GENERAL_LIST)

# Cameras and doorbells a camera hub keeps the recordings of without pairing
# them as children: an H500 lists them here, its child list staying empty,
# and so does an H200 from firmware 1.6. The answer is taken to hold one
# object per device with its identity and a few settings the hub keeps for
# it. The shape of the answer, the firmware that answers it and the refusal
# of every request relayed to such a device all come from a single report
# and are unconfirmed.
GENERAL_CAMERAS: Final = TapoKasaQuery(
    key="general_cameras",
    method="getGeneralDeviceList",
    params={_GENERAL_SECTION: {_GENERAL_LIST: {}}},
    component="generalCameraManage",
    kinds=HUB_KINDS,
    children=False,
)

# Entry a camera hub lists a camera with apart from its child list, which the
# device layer keeps under this key from the list of the hub. Kept out of the
# refresh, as UNREFRESHED_QUERIES tells.
GENERAL_ENTRY: Final = TapoKasaQuery(
    key="general_entry",
    method=GENERAL_CAMERAS.method,
    kinds=LENSED_KINDS,
    root=False,
)

# Identity and state of a device of the SMART vocabulary reached directly:
# model, versions, addresses, name and signal, the status LED of a chime,
# the siren state and the overheating of a hub. A paired device is described
# by the entry its hub lists it with instead.
SMART_INFO: Final = TapoKasaQuery(
    key="smart_info", method="get_device_info", kinds=_SMART_ROOTS, children=False
)

# Components of a device of the SMART vocabulary with their versions, which
# gate the other reads. Kept out of the refresh, as UNREFRESHED_QUERIES tells.
SMART_COMPONENTS: Final = TapoKasaQuery(
    key="smart_components", method="component_nego", children=False
)

# Devices paired with a SMART hub, each with its identity and its current
# state, which is all most of them report. The list is served in pages.
SMART_CHILD_DEVICES: Final = TapoKasaQuery(
    key="smart_child_devices",
    method="get_child_device_list",
    params={"start_index": 0},
    kinds=HUB_KINDS,
    children=False,
)

# Components of the devices paired with a SMART hub, served in pages as well
# and in another order than the devices.
SMART_CHILD_COMPONENTS: Final = TapoKasaQuery(
    key="smart_child_components",
    method="get_child_device_component_list",
    params={"start_index": 0},
    kinds=HUB_KINDS,
    children=False,
)

# Entry a hub lists a sub-GHz device with: its identity, battery, signal and
# every reading it reports, which the device layer keeps under this key from
# the list of the hub. Kept out of the refresh, as UNREFRESHED_QUERIES tells.
CHILD_ENTRY: Final = TapoKasaQuery(
    key="child_entry",
    method="get_child_device_list",
    kinds=SUB_GHZ_KINDS,
    root=False,
)

# Categories a SMART hub can pair. Kept out of the refresh, as
# UNREFRESHED_QUERIES tells.
SMART_CHILD_CATEGORIES: Final = TapoKasaQuery(
    key="smart_child_categories",
    method="get_support_child_device_category",
    component=SMART_QUICK_SETUP_COMPONENT,
    kinds=HUB_KINDS,
    children=False,
)

# Doorbells paired with a chime, as a list of MAC addresses.
CHIME_PAIRS: Final = TapoKasaQuery(
    key="chime_pairs", method="get_pair_list", kinds=CHIME_KINDS
)

# Siren settings of a SMART hub: sound, volume and duration of an alarm.
SMART_ALARM_CONFIG: Final = TapoKasaQuery(
    key="smart_alarm_config",
    method="get_alarm_configure",
    component=ALARM_COMPONENT,
    kinds=HUB_KINDS,
    children=False,
    interval=_HOURLY,
)

# Alarm sounds a device of the SMART vocabulary can play: the sounds of the
# siren of a hub, the ringtones of a chime. A chime lists no component for
# them.
SMART_ALARM_TYPES: Final = TapoKasaQuery(
    key="smart_alarm_types",
    method="get_support_alarm_type_list",
    component=ALARM_COMPONENT,
    ungated=CHIME_KINDS,
    kinds=_SMART_ROOTS,
    children=False,
    interval=_DAILY,
)

# Status LED of a SMART hub: its rule, always on, always off or off at
# night, with the night period.
SMART_LED: Final = TapoKasaQuery(
    key="smart_led",
    method="get_led_info",
    component="led",
    kinds=HUB_KINDS,
    children=False,
    interval=_HOURLY,
)

# Connection of a device of the SMART vocabulary to the vendor cloud.
SMART_CLOUD: Final = TapoKasaQuery(
    key="smart_cloud",
    method="get_connect_cloud_state",
    component="cloud_connect",
    kinds=_SMART_DEVICES,
    interval=_HOURLY,
)

# Clock of a SMART hub, with its offset from UTC and its time zone, asked
# once an hour: what a hub shows of it is how far it is from the clock of
# Home Assistant, which an older reading tells as well. Paired devices refuse
# it: their times are UTC.
SMART_TIME: Final = TapoKasaQuery(
    key="smart_time",
    method="get_device_time",
    kinds=HUB_KINDS,
    children=False,
    interval=_HOURLY,
)

# Clock of a chime, asked at every refresh since its time is shown as it
# reads: a reading an hour old would show a clock an hour behind.
CHIME_TIME: Final = TapoKasaQuery(
    key="chime_time", method="get_device_time", kinds=CHIME_KINDS, children=False
)

# Places of the clock of a hub, each with the path of its Unix seconds inside
# its read: the time read of a SMART hub, then the clock status of a camera
# hub.
HUB_CLOCKS: Final = ((SMART_TIME, TIME_SECONDS), (CLOCK, CLOCK_SECONDS))

# Firmware the vendor offers for a device of the SMART vocabulary, with
# whether the device should install it. A chime answers it even when its
# component list cannot be read.
SMART_LATEST_FW: Final = TapoKasaQuery(
    key="smart_latest_fw",
    method="get_latest_fw",
    component=FIRMWARE_COMPONENT,
    ungated=CHIME_KINDS,
    kinds=_SMART_DEVICES,
    interval=_DAILY,
)

# Download and installation state of a firmware update of a SMART hub or of
# a device it pairs, asked once an hour: an installation started here has it
# read at every refresh while it runs.
SMART_FW_DOWNLOAD: Final = TapoKasaQuery(
    key="smart_fw_download",
    method="get_fw_download_state",
    component=FIRMWARE_COMPONENT,
    kinds=HUB_KINDS | SUB_GHZ_KINDS,
    interval=_HOURLY,
)

# Download state of a firmware update of a chime, asked at every refresh: a
# chime installs new firmware by itself, and a reading an hour old would
# show its download long after it ended, or not at all.
CHIME_FW_DOWNLOAD: Final = TapoKasaQuery(
    key="chime_fw_download",
    method="get_fw_download_state",
    kinds=CHIME_KINDS,
    children=False,
)

# Automatic firmware update of a device of the SMART vocabulary reached
# directly: whether it is enabled, at what time and within what random range.
SMART_AUTO_UPDATE: Final = TapoKasaQuery(
    key="smart_auto_update",
    method="get_auto_update_info",
    component=FIRMWARE_COMPONENT,
    kinds=_SMART_ROOTS,
    children=False,
    interval=_HOURLY,
)

# Load of a SMART hub: paired devices against the most it takes, and memory.
SMART_DEVICE_LOAD: Final = TapoKasaQuery(
    key="smart_device_load",
    method="get_device_load_info",
    component="device_load",
    kinds=HUB_KINDS,
    children=False,
    interval=_HOURLY,
)

# Whether a button reports a double press as an event of its own.
SMART_DOUBLE_CLICK: Final = TapoKasaQuery(
    key="smart_double_click",
    method="get_double_click_info",
    component="double_click",
    kinds=BUTTON_KINDS,
    root=False,
    interval=_HOURLY,
)

# Minutes a battery light switch was on today and over the past 7 and 30
# days.
SMART_USAGE: Final = TapoKasaQuery(
    key="smart_usage",
    method="get_device_usage",
    kinds=SWITCH_KINDS,
    root=False,
    interval=_SLOW,
)

# State of a radiator valve beyond what its entry in the list of its hub
# holds: the settings and ends of its boost and hold modes, and when its
# schedule next changes its set point. A valve reports that instant in this
# read alone, a KE100 from its firmware 2.15.0 on, so the read goes to every
# valve with a boost mode, a hold mode or a schedule. Once it answered, it
# is sent again only while an enabled entity shows one of these values.
SMART_CHILD_INFO: Final = TapoKasaQuery(
    key="smart_child_info",
    method="get_device_info",
    component=BOOST_COMPONENT,
    alternatives=frozenset({HOLD_COMPONENT, "smart_control_schedule"}),
    kinds=THERMOSTAT_KINDS,
    root=False,
    interval=_SLOW,
)

# Temperature source of a radiator valve: its own sensor with an offset, or
# another sensor paired with the same hub.
SMART_TEMP_CORRECTION: Final = TapoKasaQuery(
    key="smart_temp_correction",
    method="get_temperature_correction",
    component="temperature_correction",
    kinds=THERMOSTAT_KINDS,
    root=False,
    interval=_DAILY,
)

# Ringtone settings of a chime, read once per paired doorbell with the MAC
# address of the doorbell as parameter. Its result maps each MAC address, as
# the chime lists it, to the settings of that doorbell.
CHIME_ALARMS: Final = TapoKasaQuery(
    key="chime_alarms", method="get_chime_alarm_configure", kinds=CHIME_KINDS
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
    GENERAL_CAMERAS,
)

# Reads of a refresh in the SMART vocabulary.
SMART_QUERIES: Final = (
    SMART_INFO,
    SMART_CHILD_DEVICES,
    SMART_CHILD_COMPONENTS,
    CHIME_PAIRS,
    SMART_ALARM_CONFIG,
    SMART_ALARM_TYPES,
    SMART_LED,
    SMART_CLOUD,
    SMART_TIME,
    CHIME_TIME,
    SMART_LATEST_FW,
    SMART_FW_DOWNLOAD,
    CHIME_FW_DOWNLOAD,
    SMART_AUTO_UPDATE,
    SMART_DEVICE_LOAD,
    SMART_DOUBLE_CLICK,
    SMART_USAGE,
    SMART_CHILD_INFO,
    SMART_TEMP_CORRECTION,
    CHIME_ALARMS,
)

# Reads kept out of the refresh, each with when it is sent instead: the
# component negotiations when the device is connected, the categories a hub
# can pair when a pairing starts, and the entry a hub lists a device with
# never, since it comes with each list of the hub. This is the one place that
# tells when they are sent: they carry no interval, which only spaces the
# reads of a refresh.
UNREFRESHED_QUERIES: Final = {
    COMPONENTS: TapoKasaReadMoment.CONNECTION,
    SMART_COMPONENTS: TapoKasaReadMoment.CONNECTION,
    CHILD_CATEGORIES: TapoKasaReadMoment.PAIRING,
    SMART_CHILD_CATEGORIES: TapoKasaReadMoment.PAIRING,
    CHILD_ENTRY: TapoKasaReadMoment.NEVER,
    GENERAL_ENTRY: TapoKasaReadMoment.NEVER,
}

# Reads the integration uses beside the values its entities show, whatever
# entity listens: the identity and the components of a device, which decide
# what it is offered and whether it is reachable, the lenses of a camera,
# which its writes address, the devices a hub pairs or lists apart and the
# categories it can pair, the doorbells of a chime, which its entities exist
# for, and the time zone of a camera, in which its recordings are listed.
INTERNAL_QUERIES: Final = frozenset(
    {
        DEVICE_INFO,
        COMPONENTS,
        LENSES,
        TIMEZONE,
        CHILD_DEVICES,
        CHILD_COMPONENTS,
        CHILD_CATEGORIES,
        GENERAL_CAMERAS,
        GENERAL_ENTRY,
        SMART_INFO,
        SMART_COMPONENTS,
        SMART_CHILD_DEVICES,
        SMART_CHILD_COMPONENTS,
        SMART_CHILD_CATEGORIES,
        CHILD_ENTRY,
        CHIME_PAIRS,
    }
)

# Reads kept for diagnostics alone: the daylight saving rule of a camera,
# which explains a clock one hour off.
DIAGNOSTIC_QUERIES: Final = frozenset({DST})

# Reads that list the devices a hub stands for, each with the path of its list
# in the snapshot: the child list of either dialect and the cameras a camera
# hub lists apart from it.
LISTED_DEVICES: Final = (
    (CHILD_DEVICES, (CHILD_LIST_KEY,)),
    (SMART_CHILD_DEVICES, (CHILD_LIST_KEY,)),
    (GENERAL_CAMERAS, GENERAL_LIST_PATH),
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


def child_ids(
    snapshot: TapoKasaSnapshot, *, general: bool | None = None
) -> frozenset[str] | None:
    """Return the identifiers of the devices a hub currently lists.

    The devices are those of the child list of either dialect and the
    cameras a camera hub lists apart from it, as the latest lists read in
    full hold them; with general, those of the list of the cameras listed
    apart alone when it is true, and those of the child list alone when it
    is false. The result is None when the snapshot holds none of these
    lists, which is the case of every device that is not a hub and of a hub
    whose lists could not be read, so that a failed read is never taken for
    a hub without children.
    """
    lists = [
        entries
        for query, path in LISTED_DEVICES
        if (general is None or (query is GENERAL_CAMERAS) is general)
        and isinstance(entries := snapshot.get(query, *path), list)
    ]
    return (
        frozenset(
            device_id
            for entries in lists
            for entry in entries
            if isinstance(entry, dict)
            and isinstance(device_id := entry.get("device_id"), str)
        )
        if lists
        else None
    )


def general_list(result: JsonObject) -> TapoKasaChildList | None:
    """Return the cameras a camera hub lists apart from its child list.

    A section of these cameras that leaves the list out stands for an empty
    list read in full: a hub that lists no camera apart omits the empty
    list, next to the counters it keeps there, as an H200 on firmware 1.6.5
    does. The result is None when the answer holds no such section, or a
    list member that is no list, which tells nothing of the cameras, not
    even that there are none. The entries are gathered as those of the
    child list are, from the first MAX_CHILDREN elements, so that no answer
    makes the client keep any number of them: the first entry of a device
    listed twice stands for it, an object that names no device by a text is
    kept, for the client to log it as malformed, and the list is complete
    only when each of its elements names a device of its own.
    """
    if not isinstance(section := result.get(_GENERAL_SECTION), dict) or not isinstance(
        items := section.get(_GENERAL_LIST, []), list
    ):
        return None
    entries = list[JsonObject]()
    complete = (
        collect_entries(items[:MAX_CHILDREN], entries, set())
        and len(items) <= MAX_CHILDREN
    )
    return TapoKasaChildList(entries=tuple(entries), complete=complete)


# Volume levels of the siren of a SMART hub above mute, each with the highest
# level it stands for on the scale of Home Assistant, from 0 to 1: the scale
# is cut in thirds above zero.
_VOLUME_BOUNDS: Final = (
    (1 / 3, TapoKasaAlarmVolume.LOW),
    (2 / 3, TapoKasaAlarmVolume.NORMAL),
)

# Volume of the siren of a SMART hub that does not tell its settings.
ALARM_DEFAULT_VOLUME: Final = TapoKasaAlarmVolume.NORMAL

# Duration in seconds of an alarm of a SMART hub that does not tell its
# settings, the one these hubs store when set up.
ALARM_DEFAULT_DURATION: Final = 300

# Shortest and longest durations in seconds of an alarm a SMART hub stores.
ALARM_MIN_DURATION: Final = 1
ALARM_MAX_DURATION: Final = 600

# Method that sounds the siren of a SMART hub and plays a ringtone of a chime,
# each with parameters of its own.
PLAY_ALARM: Final = "play_alarm"

# Request that stops the siren of a SMART hub.
STOP_ALARM: Final = TapoKasaRequest(method="stop_alarm")

# Method that sets the siren of a SMART hub, from the whole settings object.
SET_ALARM_CONFIG: Final = "set_alarm_configure"

# Method that sets the siren of a hub of the camera vocabulary, from the
# members of its siren settings given inside the module of its siren.
SET_SIREN_CONFIG: Final = "setSirenConfig"

# Method that sets one member of the ringtone settings of a doorbell paired
# with a chime, next to the MAC address of the doorbell.
SET_CHIME_ALARM_CONFIG: Final = "set_chime_alarm_configure"

# Method that sets the status LED of a SMART hub, from the whole object read.
SET_LED_INFO: Final = "set_led_info"

# Method that switches the status LED of a chime off or on, from the flag that
# tells it is off.
SET_LED_OFF: Final = "set_led_off"

# Method that sets the automatic firmware update of a SMART device, from the
# whole object read.
SET_AUTO_UPDATE: Final = "set_auto_update_info"

# Request that makes a device of the SMART vocabulary download the firmware
# it is offered and install it, a paired device through its hub. The client
# follows the installation it starts.
SMART_INSTALL: Final = TapoKasaRequest(method="fw_download")

# Method that restarts a device of the SMART vocabulary, a paired device
# through its hub, after the delay in seconds its parameters give.
SMART_REBOOT: Final = "device_reboot"

# Method that changes settings of a device of the SMART vocabulary, a paired
# device included.
SET_DEVICE_INFO: Final = "set_device_info"

# Method that sets the unit a paired temperature and humidity sensor shows on
# its screen and reports, under the member of its entry that names it.
SET_TEMPERATURE_UNIT: Final = "set_temperature_unit"

# Categories a SMART hub searches when it does not tell the ones it supports:
# radiator valves, sensors and buttons, and battery light switches.
SCAN_CATEGORIES: Final = ("subg.trv", "subg.trigger", "subg.plugswitch")

# Member of the parameters of the camera dialect that holds those of the
# requests about the devices a hub pairs.
_CHILD_CONTROL: Final = "childControl"

# Category a camera hub may answer among those it can pair -> the name its
# search takes for it: such a hub lists the cameras it can pair as ipcamera
# and is asked to search for them as camera.
_SCAN_NAMES: Final = {"ipcamera": "camera"}


def alarm_volume(level: float) -> TapoKasaAlarmVolume:
    """Return the volume of the siren of a SMART hub a level from 0 to 1 stands for.

    0 is mute, and each third of the rest of the scale is one level, a bound
    belonging to the lower level. A level of 0 or less, or one that is not a
    number, is mute, so that a wrong value never sounds the siren at full
    volume; a level above 1 is high.
    """
    if not level > 0:
        return TapoKasaAlarmVolume.MUTE
    return next(
        (volume for bound, volume in _VOLUME_BOUNDS if level <= bound),
        TapoKasaAlarmVolume.HIGH,
    )


def play_alarm(
    *, volume: TapoKasaAlarmVolume, duration: int, tone: str | None
) -> TapoKasaRequest:
    """Return the request that sounds the siren of a SMART hub.

    The volume and the duration are always sent: without a duration the
    hub sounds until it is told to stop, so that a lost stop request would
    leave it sounding. A duration of 0 plays the sound once. The tone is
    left out only when it is None, for a hub that has no listed sound to
    name, which then plays the one it stores.
    """
    return TapoKasaRequest(
        method=PLAY_ALARM,
        params={ALARM_VOLUME: volume, ALARM_DURATION: duration}
        | ({} if tone is None else {ALARM_TYPE: tone}),
    )


def chime_text(value: object) -> str | None:
    """Return a ringtone or a volume of a chime as the text it takes back, else None.

    A chime numbers its ringtones and its volumes, as texts on the firmware
    known, and takes them back as texts: a whole number is taken as its
    text. An empty text and a boolean, which is a JSON true or false rather
    than a number, give None like any other value.
    """
    return str(value) if type(value) is int else as_text(value)


def chime_ringtone(snapshot: TapoKasaSnapshot, mac: str) -> JsonObject | None:
    """Return the parameters that play the ringtone a chime stores for a doorbell.

    The doorbell is named by its MAC address as the chime lists it. The
    settings need a sound and a volume that chime_text reads and a duration
    in whole seconds; settings that lack one, or hold one of another type,
    give None. The chime takes the sound and the volume back as texts.
    """
    sound, volume, duration = (
        snapshot.get(CHIME_ALARMS, mac, *path)
        for path in (ALARM_SETTING_SOUND, ALARM_SETTING_VOLUME, ALARM_SETTING_DURATION)
    )
    return (
        {ALARM_DURATION: duration, ALARM_TYPE: tone, ALARM_VOLUME: level}
        if (tone := chime_text(sound)) is not None
        and (level := chime_text(volume)) is not None
        and type(duration) is int
        else None
    )


def rewrite(method: str, current: Mapping[str, Any], **changes: Any) -> TapoKasaRequest:
    """Return the request that writes a settings object with some members changed.

    Some settings are written as the whole object the device answered, the
    members not changed included, since the device resets those left out.
    """
    return TapoKasaRequest(method=method, params={**current, **changes})


def device_settings(**values: Any) -> TapoKasaRequest:
    """Return the request that changes settings of a device of the SMART vocabulary."""
    return TapoKasaRequest(method=SET_DEVICE_INFO, params=values)


def valve_settings(
    *, target: float | None = None, heating: bool | None = None
) -> TapoKasaRequest:
    """Return the request that sets the target temperature or the mode of a valve.

    Heating off is the frost protection mode of the valve, which only keeps
    the room from freezing. A target given without a mode leaves the mode as
    it is; both given are sent in one request.
    """
    return device_settings(
        **({} if target is None else {VALVE_TARGET: target})
        | ({} if heating is None else {VALVE_FROST_PROTECTION: not heating})
    )


def child_lock(enabled: bool) -> TapoKasaRequest:
    """Return the request of its own that locks or unlocks the controls of a valve.

    A radiator valve takes the setting through the request of every other
    setting; this one is sent instead to a valve that refuses that request.
    """
    return TapoKasaRequest(method="set_child_protection", params={"enable": enabled})


def set_clock(timestamp: int, current: Mapping[str, Any]) -> TapoKasaRequest:
    """Return the request that sets the clock of a SMART device to Unix seconds.

    Only the time changes: the offset from UTC and the time zone the device
    last answered are sent back as they were, and left out when it did not
    answer them.
    """
    return TapoKasaRequest(
        method="set_device_time",
        params={"timestamp": timestamp}
        | {key: current[key] for key in ("time_diff", "region") if key in current},
    )


def trigger_logs(start_id: int, page_size: int) -> TapoKasaRequest:
    """Return the request of a page of the trigger log of a paired device.

    The page holds at most page_size entries, newest first, from the one
    whose identifier is start_id; 0 asks for the newest ones.
    """
    return TapoKasaRequest(
        method="get_trigger_logs",
        params={"start_id": start_id, "page_size": page_size},
    )


def _trigger_log(item: object) -> TapoKasaTriggerLog | None:
    """Return an entry of a trigger log, None for one that cannot be used.

    An entry needs a positive identifier, Unix seconds up to
    LATEST_TIMESTAMP and the name of its event; its parameters are optional.
    """
    if (
        not isinstance(item, dict)
        or (log_id := as_integer(item.get("id"), 1)) is None
        or (timestamp := as_integer(item.get("timestamp"), 0, LATEST_TIMESTAMP)) is None
        or not isinstance(event := item.get("event"), str)
        or not event
    ):
        return None
    return TapoKasaTriggerLog(
        log_id=log_id,
        event=event,
        timestamp=timestamp,
        params=as_object(item.get("params")),
    )


def trigger_page(result: object) -> TapoKasaTriggerPage | None:
    """Return a page of a trigger log from its answer, None for one that cannot be used.

    The page needs its list of entries, the identifier of the newest entry
    and the number of entries. An entry that cannot be used is left out,
    without the rest of the page; an identifier listed twice keeps its first
    entry. The entries come newest first, whatever their order in the answer.
    """
    if (
        not isinstance(result, dict)
        or (newest := as_integer(result.get("start_id"), 0)) is None
        or (total := as_integer(result.get("sum"), 0)) is None
        or not isinstance(items := result.get("logs"), list)
    ):
        return None
    parsed = [log for log in map(_trigger_log, items) if log is not None]
    logs = {log.log_id: log for log in reversed(parsed)}
    return TapoKasaTriggerPage(
        logs=tuple(logs[log_id] for log_id in sorted(logs, reverse=True)),
        newest=newest,
        total=total,
    )


def scan_categories(result: object, dialect: TapoKasaDialect) -> tuple[str, ...]:
    """Return the categories a hub can pair from its answer, as its search takes them.

    The categories keep the order of the answer. A camera hub has the name
    of the cameras it answers replaced by the one its search takes, so that
    it searches for camera where it answered ipcamera; a SMART hub keeps
    every name. A category listed twice, under either name of a camera hub,
    is kept once, where it first appears, and an entry without a category is
    skipped; an answer that lists none gives an empty tuple.
    """
    names = _SCAN_NAMES if dialect is TapoKasaDialect.CAMERA else {}
    return tuple(
        dict.fromkeys(
            names.get(category, category)
            for entry in as_objects(as_object(result).get("device_category_list"))
            if (category := as_text(entry.get("category")))
        )
    )


def _child_control(dialect: TapoKasaDialect, params: JsonObject) -> JsonObject:
    """Return parameters about paired devices in the form of a dialect.

    The camera dialect nests them in a member of their own.
    """
    return params if dialect is TapoKasaDialect.SMART else {_CHILD_CONTROL: params}


def scan_start(dialect: TapoKasaDialect, categories: Sequence[str]) -> TapoKasaRequest:
    """Return the request that makes a hub search for devices in pairing mode.

    A SMART hub searches every category it supports, a camera hub the
    categories it is given.
    """
    return (
        TapoKasaRequest(method="begin_scanning_child_device")
        if dialect is TapoKasaDialect.SMART
        else TapoKasaRequest(
            method="startScanChildDevice",
            params=_child_control(dialect, {"category": [*categories]}),
        )
    )


def scan_poll(dialect: TapoKasaDialect, categories: Sequence[str]) -> TapoKasaRequest:
    """Return the request of the devices a hub found so far in a search.

    A SMART hub takes each category as an entry of its own list, a camera
    hub takes the categories as a list of names.
    """
    return (
        TapoKasaRequest(
            method="get_scan_child_device_list",
            params={"scan_list": [{"category": category} for category in categories]},
        )
        if dialect is TapoKasaDialect.SMART
        else TapoKasaRequest(
            method="getScanChildDeviceList",
            params=_child_control(dialect, {"category": [*categories]}),
        )
    )


def scan_add(
    dialect: TapoKasaDialect, found: Sequence[JsonObject], answer: Mapping[str, Any]
) -> TapoKasaRequest:
    """Return the request that pairs the devices a hub found in a search.

    The entries are sent back as the hub listed them. A SMART hub takes them
    in the latest answer of its search, sent back whole with the entries
    given in place of its list: its other members, such as the state of the
    search and its duration, go back as the hub answered them, whatever that
    state. A camera hub takes the list alone, whatever the answer.
    """
    return (
        TapoKasaRequest(
            method="add_child_device_list",
            params={**answer, CHILD_LIST_KEY: [*found]},
        )
        if dialect is TapoKasaDialect.SMART
        else TapoKasaRequest(
            method="addScanChildDeviceList",
            params=_child_control(dialect, {CHILD_LIST_KEY: [*found]}),
        )
    )


def unpair(dialect: TapoKasaDialect, device_id: str) -> TapoKasaRequest:
    """Return the request that makes a hub forget a paired device."""
    return TapoKasaRequest(
        method="remove_child_device_list"
        if dialect is TapoKasaDialect.SMART
        else "removeChildDeviceList",
        params=_child_control(dialect, {CHILD_LIST_KEY: [{"device_id": device_id}]}),
    )
