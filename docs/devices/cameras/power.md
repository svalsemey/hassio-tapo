# Battery and solar power

This document covers the Tapo cameras and doorbells that run on a battery,
recharged by USB or by a solar panel, and the hybrid doorbells that run
either on their battery or on the doorbell wiring. It describes how such a
device tells its power source and its battery state, how it sleeps and
what wakes it up, which requests set its power behaviour, and what the
integration does for it. The doorbell features of battery doorbells (the
press, quick responses, wake-up trigger) are described in
[../doorbells.md](../doorbells.md), and the cameras paired with an H200
camera hub in [../camera-hubs.md](../camera-hubs.md) and
[../hub-children.md](../hub-children.md).

## Models

| Model | Kind | Power | Reached | Status |
|---|---|---|---|---|
| C410, C411 | Camera | Battery (the C411 is also sold as a solar kit) | Directly | Supported, as a battery device |
| C420, C425, C420S | Camera | Battery | Directly, or through an H200 hub | Supported, as a battery device |
| C400 | Camera | Battery | Through the H200 hub of its kit | Supported, as a battery device |
| C235WB | Camera | Battery | Directly | Supported, as a battery device |
| C460 | Camera | Battery with solar charging | Directly | Supported, as a battery device |
| C610, C615F | Camera | Battery | Directly | Supported, as a battery device |
| TC82 | Camera | Battery | Directly | Supported, as a battery device |
| TC90 | Camera | Battery with solar charging | Directly | Supported, as a battery device |
| TD21, D210 | Doorbell | Battery | Directly | Supported, as a battery device |
| D230 | Doorbell | Battery | Through an H200 hub | Supported, as a battery device |
| D235, D260 | Doorbell | Hybrid: battery or doorbell wiring | Directly | Supported, as a mains powered device while it is wired and kept awake (`power` or `power_mode` containing `ALWAYS`), whatever battery it reports, and as a battery device otherwise (see [Hybrid devices](#hybrid-devices)) |

"Supported, as a battery device" means that the integration reads the
device slowly, serves no live stream and no ONVIF for it, and shows still
images (see [Integration behaviour](#integration-behaviour)).

Several of these cameras are sold with, or accept, a solar panel that
charges their battery. Unconfirmed: which models beyond the C460 and the
TC90, and the power source the C235WB, C400, C411, C610, C615F and TC82
report on the wire; a `getDeviceInfo` and a `getPowerMode` answer of each
would confirm the members below. None of the C235WB, C400, C411, C615F, TC90
and D210 has been tested with the integration.

Model facts known for these devices, each to be confirmed:

- Unconfirmed: the Tapo app shows a daily solar charge of a TC90, as a
  percentage ("Solar Charge Data"); `getBatteryStatistic` is the closest
  known read, and its answer on a TC90 would confirm it.
- Unconfirmed: a live view through the media service shows the picture of a
  TC90 5 to 10 seconds late.
- Unconfirmed: a TC82 stays out of reach most of the time, its port 443
  timing out while it sleeps, and wakes 10 minutes to 2 hours later; a log of
  connection attempts to a sleeping TC82 would confirm it.
- Unconfirmed: the hub of a C400 kit (version 2) reported `child_num` 2
  with an empty child list; a child list read of such a kit would confirm it
  (see [../camera-hubs.md](../camera-hubs.md)).

## Power source

A device tells its power source in several members, which differ by model
and firmware:

| Member | Where | Values seen | Meaning |
|---|---|---|---|
| `power` | `getDeviceInfo` `device_info.basic_info`; the child list of a hub; the discovery answer on UDP port 20004 | `BATTERY` | The device runs on its battery |
| `power`, `power_mode` | `basic_info` of hybrid doorbells | `wired_always_on`; `W-ALWAYS-ON` on a D235 (firmware 1.2.2), which still reports `battery_percent` (90) and lists the `battery` component | A hybrid doorbell on the wiring, kept awake |
| `power_mode` | `getPowerMode` (`{"battery":{"name":"power"}}`) | `SOLAR` on a C460 (firmware 1.2.2) | The device is charged by its solar panel |
| `battery_installed` | Child list of a hub | `1` | A battery is fitted |
| `battery` component | `getAppComponentList` | version 3 on a C460 | The device has the battery requests below |

Member names vary between firmware versions: the battery level has been
reported as `battery_percent`, `percent`, `power_percent` or `electricity`,
the charging state as `battery_charging`, `charging`, `is_charging`,
`charge_status` or `charging_status`, and the source as `power`,
`power_mode`, `power_source` or `mode`. Unconfirmed: which firmware uses
which name; `getDeviceInfo`, `getBatteryStatus` and `getPowerMode` answers
of several firmware versions would confirm it.

A mains powered camera is not known to report any of these members.

Battery devices also announce components of their own in
`getAppComponentList` (see [README.md](README.md#components-getappcomponentlist)):

| Component | Models (version) | Meaning |
|---|---|---|
| `battery` | C460 (3), D230, TD21 | The battery requests below |
| `noHubBatteryCam` | C460, TD21 (1), reached directly; not listed by the D230 behind an H200 | Unconfirmed: a battery camera that runs without a hub, as its name suggests |
| `batCamStatistics` | D230 (1) | Battery statistics, read with `getBatteryStatistic` |
| `batCamOsd` | D230 (1) | Unconfirmed: the on-screen display of a battery camera, likely its battery level |
| `aov`, `aovSupportHub` | C460 (1 each) | Unconfirmed: meaning (the name suggests always-on video, a continuous recording at a low frame rate, and its support behind a hub) |
| `clips` | C460 (2), D230 (1), TD21 (2) | Clip settings (see [storage-and-recordings.md](storage-and-recordings.md)) |
| `pir`, `wakeUp` | `pir`: C460, D230, TD21; `wakeUp`: D230, TD21 | PIR sensitivity and wake-up trigger (see [detection.md](detection.md#pir-sensor-battery-devices)) |
| `antiTheft` | C460, D230, TD21 (3) | Unconfirmed: anti-theft alarm; `anti_theft_status` of `basic_info` reports its state |

A `getAppComponentList` answer with and without a hub, and a capture of the
Tapo app around each feature, would confirm the meanings marked
Unconfirmed. The integration reads none of these components but `battery`.

## Battery state

The battery state is reported in `basic_info` (`getDeviceInfo` with
`{"device_info":{"name":["basic_info"]}}`), in the entry of a hub child, in
the answer of `getBatteryStatus`, and, without waking the device, in the
discovery answer on UDP port 20004 (see [Sleep and wake-up](#sleep-and-wake-up)).

| Member | JSON type | Values | Meaning | Reported in |
|---|---|---|---|---|
| `battery_percent` | number | 0 to 100 | Battery level in percent | `basic_info`, hub child list, port 20004 |
| `battery_charging` | text, or boolean | `NO` in `basic_info` and the hub child list; `false` in a TD21 discovery answer; `NORMAL` from `getBatteryStatus` on a C460 (firmware 1.2.2) | Whether the battery is charging | `basic_info`, hub child list, port 20004, `getBatteryStatus` |
| `low_battery` | boolean | `true` seen at 7 % | The level is below the low battery threshold of the device | `basic_info`, hub child list, port 20004 |
| `battery_overheated` | boolean | `false` | The battery is overheated | `basic_info`, hub child list |
| `battery_temperature` | number (or numeric text) | °C, for example `12` or `3` | Temperature of the battery | Hub child list only (D230, C420 behind an H200) |
| `battery_voltage` | number | millivolts, for example `3985` or `4022` | Voltage of the battery | Hub child list only |
| `power_save_mode` | text | `on`, `off`, `auto` (a C420 on 1.2.17 behind an H200) | Whether power saving is set; `auto` is the value `setBatteryPowerSave` writes to turn it on | `basic_info`, hub child list |
| `power_save_status` | text | `on`, `off` | Whether power saving is active now | `basic_info`, hub child list, port 20004 |

Charging values: only `NO`, `false` and `NORMAL` have been observed. `NO`
and `false` mean not charging. Unconfirmed: the values a charging device
reports (`YES`, `true` or a word such as `CHARGING` are expected), and what
`NORMAL` means (charging normally, or a normal battery state); a
`getBatteryStatus` and a `getDeviceInfo` answer of a camera on its charger,
then off it, would confirm them.

Example `basic_info` of a battery camera (members that matter here only):

```json
{
  "device_type": "SMART.IPCAMERA",
  "device_model": "C460",
  "power": "BATTERY",
  "battery_percent": 82,
  "battery_charging": "NO",
  "battery_overheated": false,
  "low_battery": false,
  "power_save_mode": "off",
  "power_save_status": "off"
}
```

Other members of a battery device that relate to its power:

| Member | Meaning |
|---|---|
| `cam_uptime` next to `uptime` | Running time of the camera part, next to the running time of the device |
| `last_activity_timestamp` | Unix time of the last activity of the device |
| `camera_switch` | `on` while the camera part is on |
| `anti_theft_status` | State of the anti-theft alarm (`antiTheft` component) |

Unconfirmed: the exact meaning of `cam_uptime` (whether it restarts at each
wake-up) and of `last_activity_timestamp`. A C420 on 1.2.17 behind an H200
reported `cam_uptime` 9036 next to `uptime` 751607; two `getDeviceInfo`
answers around a wake-up would confirm it.

## Battery requests

A device with the `battery` component answers a family of requests on the
`battery` module of the camera dialect (see
[../../protocols/requests.md](../../protocols/requests.md)):

| Request | Parameters | Answer or effect |
|---|---|---|
| `getBatteryStatus` | `{"battery":{"name":"status"}}` | `battery.status`: the battery level and `battery_charging`, with more members per firmware |
| `getPowerMode` | `{"battery":{"name":"power"}}` | `battery.power`: the power source, `power_mode` `SOLAR` on a C460 |
| `getBatteryPowerSave` | `{"battery":{"name":"power_save"}}` | `battery.power_save.enabled`: `auto` (power saving on) or `off` |
| `setBatteryPowerSave` | `{"battery":{"power_save":{"enabled":"auto"\|"off"}}}` | Turns power saving on (`auto`, not `on`) or off |
| `getBatteryOperatingMode` | `{"battery":{"name":"operating"}}` | `battery.operating`: the operating mode in use |
| `getBatteryOperatingModeParam` | `{"battery":{"name":"operating_mode_param"}}` | `battery.operating_mode_param.config_array`: the operating modes offered, each with its `mode` name and its settings |
| `setBatteryOperatingMode` | `{"battery":{"operating":{"follow_config":false,"mode":"<mode>"}}}` | Selects an operating mode; `mode` must be one of the `mode` names of `config_array` |
| `getChargingMode` | `{"battery":{"name":"charging_mode"}}` | `battery.charging_mode.charging_privacy_mode` |
| `setChargingMode` | `{"battery":{"charging_mode":{"charging_privacy_mode":<value>}}}` | Privacy while charging |
| `getBatteryConfig` | `{"battery":{"name":"config"}}` | `battery.config` with `show_on_liveview` and `show_percentage` |
| `setBatteryConfig` | `{"battery":{"config":{"show_on_liveview":..,"show_percentage":..}}}` | Whether the battery level is shown on the live view of the app, and as a percentage |
| `getBatteryCapability` | `{"battery":{"name":"capability"}}` | `battery.capability`: the battery functions and ranges the device supports |
| `getBatteryStatistic` | `{"battery":{"statistic":{"days":30}}}` | Figures per day over the number of days asked for |

The operating modes are expected to be the "power modes" of the Tapo app
(best video, balanced, battery saver, custom), each of which sets the clip
length, the wake-up sensitivity and the other power settings together.

Unconfirmed points of this family, which answers of a C460 or a C420 to
each read would confirm:

- the members of `battery.status`, `battery.power`, `battery.operating`
  and of an entry of `config_array`, the wire names of the operating modes,
  and that they stand for the power modes of the Tapo app;
- the meaning of `charging_privacy_mode` (privacy mode while the camera is
  on its charger is expected) and its values;
- the JSON type of `show_on_liveview` and `show_percentage`;
- the members of `getBatteryStatistic` (the Tapo app shows a daily solar
  charge, as a percentage, and a daily battery use);
- whether a hub child answers the same requests through the hub.

## Low battery and overheating

- `low_battery` turns true when the level falls below the threshold of the
  device (seen at 7 %). Unconfirmed: the threshold of each model.
- A firmware upgrade is refused while the battery is low: the device
  answers error code -90404 to the upgrade request.
- `battery_overheated` turns true when the battery is too hot. Unconfirmed:
  whether charging stops then, and at which temperature.
- A D230 behind its hub reported battery temperatures of 3 °C and 12 °C.
  Unconfirmed: whether a device refuses to charge below a temperature.

## Power saving

`power_save_mode` tells whether power saving is set (`on` or `auto`),
`power_save_status` whether it is active now: a C420 on 1.2.17 behind an
H200 reported `power_save_mode` `auto` with `power_save_status` `off`. Power
saving is set by `setBatteryPowerSave` (`auto` for on). Unconfirmed: what
power saving changes exactly (fewer wake-ups for detections and shorter
clips are expected), how it combines with the operating mode, and whether
`power_save_status` turns on by itself on a low battery when
`power_save_mode` is `off`; `getDeviceInfo` and `getBatteryPowerSave`
answers of a device on a low battery would confirm it.

## Sleep and wake-up

A battery device sleeps between events. What it does while it sleeps:

| Channel | While asleep |
|---|---|
| TCP port 443 (control channel, camera dialect) | Not answered; a TCP connection attempt (the SYN itself) wakes the device up, which then answers |
| TCP port 8800 (media service: stills, live view, recordings, talk-back) | Every use wakes the device up. Unconfirmed: whether a connection to this port wakes it by itself, or only once port 443 did |
| RTSP (554) and ONVIF (2020) | Never served by a battery device, awake or not |
| UDP port 20002 (discovery) | Closed |
| UDP port 20004 (discovery) | Answered without waking the device |

What wakes it up:

- a press of the doorbell button (doorbells);
- a detection of its passive infrared sensor, when its settings let it
  wake for detections (see the wake-up trigger of
  [../doorbells.md](../doorbells.md));
- any connection to TCP port 443 or 8800: every refresh, setting change,
  still image, live view, recording download or talk-back wakes it up and
  costs battery;
- the Tapo app, through the vendor cloud.

A device reached through an H200 hub is reached through the hub, which
relays each request to it (see [../camera-hubs.md](../camera-hubs.md)). The
hub reports the battery members of its children in its child list.
Unconfirmed: whether a relayed request wakes the child up, and whether the
battery members of the child list are kept by the hub between wake-ups;
child list answers taken while a child sleeps would confirm it.

### Discovery while asleep

A sleeping battery camera answers the discovery datagram on UDP port 20004
in plain JSON, without waking (see
[../../protocols/discovery.md](../../protocols/discovery.md)). Confirmed on
a C460 (firmware 1.2.2) and on five C425 (firmware 1.2.27). The answer
carries:

| Member | Meaning |
|---|---|
| `sleep` | `true` while the device sleeps |
| `battery_percent`, `battery_charging`, `low_battery`, `power`, `power_save_status` | Battery state, as above |
| `lens_mask` | Privacy mode |
| `last_alarm_time` | Unix time of the last alarm, as a number |
| `sd_status` | State of the memory card |
| `firmware_version`, `hardware_version`, `device_model`, `mac` | Identity |
| `encrypt_type`, `mgt_encrypt_schm.is_support_https`, `protocol_version`, `factory_default` | Login scheme and setup state |

`sleep` flips to `false` for about 0.1 seconds every 4 seconds while the
device sleeps: two answers in a row with `sleep` `false` are needed before
the device can be taken as awake. When a doorbell wakes for a press or a
detection, `sleep` turns false; the answer does not tell why it woke.

This channel gives the battery level, the charging state and the time of
the last alarm without the cost of a wake-up.

### Network quirks of sleeping devices

- A camera ignores a TCP SYN whose source address is its own default
  gateway. Home Assistant on another VLAN, behind a router that rewrites
  the source address (NAT) to the address of the gateway, therefore cannot
  wake it up nor reach it.
- Every login-phase request counts, including the `discover` request that
  precedes the SPAKE2+ login (see [../../protocols/tpap.md](../../protocols/tpap.md))
  and a first login step without a password: a C460 (firmware 1.2.2) reports the
  attempts left (`time`, out of `max_time` 10) in its answers, and locks
  logins for 1800 seconds when they run out, without recovering earlier.
  Only a successful login resets the count. A wrong password, repeated by
  automatic retries, thus locks the device for about 30 minutes.
  Unconfirmed: whether the discovery datagram on UDP counts as an attempt.
- Battery devices have no camera account: the control channel takes the
  user `admin` and the password of the TP-Link account, and the
  third-party compatibility option of the Tapo app must be on.

## Detections of battery devices

A battery device serves no ONVIF, so its detections are not pushed to the
local network. Two local sources tell about them:

- the last alarm (`getLastAlarmInfo`, see [../doorbells.md](../doorbells.md)):
  the type and time of the latest alarm only. Unconfirmed: a D210 updates
  it neither there nor in its discovery answer;
- the recording index of the memory card, read with `searchDetectionList`
  (see [storage-and-recordings.md](storage-and-recordings.md)):

  ```json
  {"method": "searchDetectionList", "params": {"playback": {"search_detection_list": {"start_index": 0, "end_index": 999, "channel": 0, "start_time": 1766150000, "end_time": 1766153600}}}}
  ```

  Each item has `start_time`, `end_time`, `alarm_type` (2 motion, 6 person,
  8 seen with a vehicle) and `events_1`, a bit field where bit *i* stands
  for event type *i* + 1 (the event types of the playback, see
  [storage-and-recordings.md](storage-and-recordings.md)): 2 motion, 32
  person, 128 vehicle (34 person while moving, 130 vehicle while moving).

A detection only appears in the index once its clip is written: a read 6
to 7 seconds after a detection found nothing, the next one, 1 minute 47
seconds later, found it. Without a memory card no detection can be read.
Unconfirmed: whether a camera paired with an H200, whose clips are stored
on the hub, answers this read.

Implemented: the `last_alert` timestamp sensor ("Last alert"), read at each
refresh, for devices that list the `detection` component. Not implemented:
detections of battery devices as binary sensors or events, and the reading
of `searchDetectionList` for that purpose. Unconfirmed: the bit of a pet
detection in `events_1` (256, event type 9, by the numbering above).

## Hybrid devices

The D235 and D260 doorbells run either on their battery or on the doorbell
wiring. On the wiring they can be kept awake (`power` or `power_mode`
`wired_always_on`, or `W-ALWAYS-ON`). On battery they serve neither RTSP nor
ONVIF, and on battery, or on the wiring without "always on", they sleep like
any battery device. Wired and always on, a D235 still reports its battery
(`battery_percent`, `battery_charging`, the `battery` component) and serves
RTSP (from firmware 1.1.14 on).

Unconfirmed: whether a hybrid doorbell wired and always on serves ONVIF (a
D235 on firmware 1.2.3 was found without any ONVIF service), and why a D235
in the "always on" mode stopped setting off automations until the mode was
turned off; a check of port 2020 in each mode would confirm it.

## Integration behaviour

### Classification

`_info` in `custom_components/tapo_kasa/client/device.py` classes a device
as battery powered (`TapoKasaDeviceInfo.battery_powered`) when any of these
holds:

- it lists the `battery` component;
- its identity answer has a `battery_percent` member;
- its `power` member is `BATTERY` (any case);

unless its `power` or its `power_mode` member contains `ALWAYS` in any case
(`W-ALWAYS-ON`, `wired_always_on`, `_ALWAYS_ON`): a hybrid doorbell kept
awake on its wiring is not battery powered, whatever battery it reports
(`_battery_powered`). It keeps its battery sensors.

`TapoKasaDeviceInfo.streams` (in `custom_components/tapo_kasa/client/models.py`)
is true only for a camera or doorbell that is not battery powered: it
decides whether the device gets RTSP streams, ONVIF events and its clock
set. A camera paired with an H200 hub serves no stream through the
integration either.

Partially implemented, with these limits:

- a device that reports its source only as `power_mode` `SOLAR`, without
  the component nor `battery_percent`, would be taken as mains powered;
- the `noHubBatteryCam` component is not considered.

A hybrid doorbell wired and always on gets the RTSP streams, the ONVIF
events, the clock setting and the 30-second refresh of a mains powered
device. The stream, the events and the interval are set up with the entry,
so a device reached directly whose power source changes while the entry
runs has the entry reloaded once ("Reloading %s because it runs on its
wiring", or "on its battery"; `_async_follow_power` in
`custom_components/tapo_kasa/coordinator.py`); a change read while the
entry is set up is that setup's own and reloads nothing. A device paired
with a hub only changes its refresh interval.

### Setup

The config flow (`custom_components/tapo_kasa/config_flow.py`) asks a
battery device for the password of the TP-Link account only (logged in as
`admin`), and never for a camera account, since the device serves no
stream. Each submitted form logs in exactly once, so that a mistyped
password costs a single login attempt of the device.

### Refresh

- A battery powered device is read every 10 minutes
  (`BATTERY_UPDATE_INTERVAL`, 600 seconds, in
  `custom_components/tapo_kasa/const.py`), against 30 seconds
  (`UPDATE_INTERVAL`) for a mains powered device, so that it can sleep
  between two reads. A refresh is one wake-up of the device: in the camera
  dialect the reads of a refresh travel together in one `multipleRequest`
  (see [../../protocols/requests.md](../../protocols/requests.md)).
- A read that times out, or whose session is lost, is tried once more
  (`DEFAULT_RETRIES` 1) on a new session, after a pause of 1 second
  (`RETRY_PAUSE`), within the same refresh; a write is sent again only
  when the device is known to have run nothing (see
  [../../protocols/requests.md](../../protocols/requests.md#retries)). A
  first failure within two intervals of the last success keeps the last
  readings; a refresh that still fails makes the device unavailable until
  the next one, 10 minutes later: there is no faster retry. A battery
  device raises no `device_unreachable` repair issue, since it sleeps by
  design. A device that suspended logins is not asked again
  before the end of the suspension (1800 seconds when it does not tell).
- A read the device refuses is held back for 30 seconds times the number
  of refusals in a row, and given up after 10, then tried again after an
  hour, doubling up to a day (see
  [../../integration/architecture.md](../../integration/architecture.md)).
- A child of an H200 hub has its own coordinator at the battery pace, and
  follows the state the hub reports at each refresh of the hub: it is shown
  out of reach, or back, at once.
- Entities are created on demand (`async_track_entities` in
  `custom_components/tapo_kasa/entity.py`): a device that sleeps through
  the setup gets its entities when its reads start answering.

### Camera entity

`custom_components/tapo_kasa/camera.py` gives a battery device a single
camera entity, the main entity of the device (`_STILL_CAMERA`), which shows
still images from the media service:

- a still is taken no more often than every 10 minutes
  (`_BATTERY_STILL_INTERVAL`, equal to the refresh interval), since each
  still wakes the device up while the frontend asks a shown camera for a
  still every few seconds; the latest still is shown in between;
- after a failed still, the device is not asked again before the longer
  of that interval and `_STILL_RETRY` (1 minute), so 10 minutes;
- the entity is on while privacy mode leaves the lens unmasked, and turning
  it off turns privacy mode on.

### Entities

| Feature | Platform and key | Source | Status |
|---|---|---|---|
| Battery level | `sensor` `battery` (device class battery, %, measurement, diagnostic) | `device_info.basic_info.battery_percent`; values outside 0 to 100 are ignored (`_percentage`) | Implemented |
| Time of the last alarm | `sensor` `last_alert` (timestamp) | `system.last_alarm_info.last_alarm_time` | Implemented, read every 10 minutes |
| Still images | `camera` `camera` | Media service | Implemented, at most one still per 10 minutes |
| Firmware | `update` `firmware` | Firmware reads | Implemented; an upgrade refused for a low battery (-90404, `_CODE_LOW_ENERGY`) raises "The battery is too low to update the firmware" (`update_low_battery`) |
| Talk-back speaker | `media_player` `speaker` | Media service | Implemented; each playback wakes the device |
| Charging state | – | `battery_charging` | Not implemented |
| Low battery | – | `low_battery` | Not implemented |
| Battery overheated | – | `battery_overheated` | Not implemented |
| Battery temperature and voltage | – | Hub child list | Not implemented |
| Power source (battery, solar, wiring) | – | `power`, `getPowerMode` | Not implemented |
| Power saving | – | `power_save_mode`, `power_save_status`, `getBatteryPowerSave` | Not implemented |
| Operating mode | – | `getBatteryOperatingMode`, `getBatteryOperatingModeParam` | Not implemented |
| Privacy while charging | – | `getChargingMode` | Not implemented |
| Battery display in the app | – | `getBatteryConfig` | Not implemented |
| Daily statistics (solar charge, battery use) | – | `getBatteryStatistic` | Not implemented |
| PIR sensitivity, clip settings, wake-up trigger | – | `pir`, `clips`, `wake_up` modules | Not implemented |
| Sleep state, and battery state without waking the device | – | Discovery answer on UDP port 20004 | Not implemented: the integration sends the discovery datagram to ports 20002 and 20004 only to identify a device (`_DISCOVERY_PORTS` in `custom_components/tapo_kasa/client/probe.py`) |
| Detections as binary sensors or events | – | `searchDetectionList` | Not implemented |
| Live video | – | Media service live view | Not implemented for battery devices |
| Clock set from Home Assistant | – | ONVIF only | Not implemented for battery devices (no ONVIF) |

### What wakes a battery device in Home Assistant

| Action | Wakes the device |
|---|---|
| A refresh | Every 10 minutes |
| A still image | At most every 10 minutes, while a camera card or a camera view is shown |
| A setting changed from Home Assistant | At each change, followed by a read |
| A button press (restart, format, moves) | At each press |
| A firmware check | Once a day while the update entity is enabled |
| A speaker playback | At each playback |
| Browsing or playing recordings | At each listing and download |

## Quirks

- Battery and charging member names and types differ between models and
  firmware versions (`battery_charging` as `NO`, `false` or `NORMAL`).
- `battery_temperature` and `battery_voltage` are only in the child list
  of a hub, not in `basic_info`.
- The power saving write takes `auto` for on, not `on`.
- A sleeping device answers UDP port 20004 but not port 20002, and its
  `sleep` flag blips to `false` every 4 seconds.
- A camera ignores connections whose source is its default gateway.
- Login attempts are counted, the `discover` request of the login
  included, and run out after 10.
- Battery devices refuse a firmware upgrade on a low battery (-90404).

## Unconfirmed points

- Which models are charged by a solar panel, the power source members of
  the C610, C615F and TC82, and which firmware uses which member name.
- The values `battery_charging` takes while charging, and the meaning of
  `NORMAL`.
- The members of the `battery` module answers (`status`, `power`,
  `operating`, `operating_mode_param`, `charging_mode`, `config`,
  `capability`, `statistic`) and the wire names of the operating modes.
- The low battery threshold of each model, and whether a device stops
  charging when overheated or too cold.
- What power saving changes, and whether it turns on by itself on a low
  battery.
- Whether a connection to the media service port wakes a device by itself.
- Whether a request relayed by a hub wakes its child, and whether the hub
  keeps the battery members of a sleeping child.
- Whether the UDP discovery datagram counts as a login attempt.
- The `events_1` bit of a pet detection, and whether a camera paired with a
  hub answers `searchDetectionList`.
- The meaning of `noHubBatteryCam`, `batCamOsd`, `aov` and `aovSupportHub`.
- The power source members of the C235WB, C400, C411 and TC90; the daily
  solar charge of the TC90 on the wire; whether a D210 updates its last
  alarm.
- The members a hybrid doorbell reports while wired and always on.
- The meaning of `cam_uptime` and `last_activity_timestamp`.
