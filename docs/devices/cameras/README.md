# Tapo cameras

This document covers the Tapo cameras: the mains powered indoor and outdoor
cameras (C100, C101, C110, C120, C200, C201, C206, C210, C211, C216, C220,
C225, C236, C246D, C250, C260, C310, C320WS, C325WB, C500, C510W, C520WS,
C530WS, C560WS, C575D, C610, C710, C720, C840, TC40, TC55, TC60, TC65, TC70,
TC72, TC82, TC85), the battery and solar cameras (C401, C402, C403, C410,
C420, C420S2, C425, C460), and what they share with the doorbells (D130,
D205, D225, D230, D235, TD21) and the camera hubs (H200, H500), which speak
the same camera dialect. It describes what such a device is, the models and
their capabilities, the device model (identity, components, lenses), how
capabilities are detected, the refresh cycle, the shape of the answers of the
common reads, the
[Kasa cameras of the first generation](#kasa-cameras-of-the-first-generation)
(EC60, not supported), and how the integration models a camera. Each feature
(detection, alarm, image and light, pan and tilt, system, storage and
recordings, power) has its own document, listed in the
[feature index](#feature-index); the doorbells, the chime and the camera
hubs have theirs too.

## What a Tapo camera is

### Families and dialect

Every Tapo camera reports a family string in `device_type`. Three families
speak the *camera dialect*, a JSON request vocabulary with camelCase methods
(`getDeviceInfo`, `setLensMaskConfig`, `motorMove`) whose parameters name a
module and a section of the device configuration (`{"lens_mask":
{"name": ["lens_mask_info"]}}`):

| Family (`device_type`) | Devices | Dialect | Control channel |
|---|---|---|---|
| `SMART.IPCAMERA` | Every Tapo camera, mains, battery or solar, reached directly or paired with a camera hub | camera | HTTPS, TCP 443 |
| `SMART.TAPODOORBELL` | Every Tapo doorbell, reached directly or paired with a camera hub | camera | HTTPS, TCP 443 |
| `SMART.TAPOHUB` reached over HTTPS | Camera hubs H200 and H500 | camera | HTTPS, TCP 443 |
| `SMART.TAPOCHIME` | D100C chime | smart (snake_case methods such as `get_device_info`) | KLAP over HTTP, TCP 80 |
| `IOT.IPCAMERA` | Kasa EC60 and the other [Kasa cameras of the first generation](#kasa-cameras-of-the-first-generation) | IOT camera dialect | LINKIE over HTTPS, TCP 10443 |

The `SMART.TAPOHUB` family string is shared by several kinds of hub: the
camera hubs (H200, H500) speak the camera dialect over HTTPS 443, while the
sensor hubs (H100, KH100) and the H110 infrared gateway speak the smart
dialect over HTTP 80. Only the transport announced at discovery tells a
camera hub apart; see [camera-hubs.md](../camera-hubs.md) and, for the
sensor hubs, [hubs.md](../hubs.md). The infrared gateway has nothing to do
with cameras and is documented in [ir-hubs.md](../ir-hubs.md).

The chime is part of the camera range (it rings for the doorbells) but does
not speak the camera dialect: see [chimes.md](../chimes.md).

The control channel is an HTTPS server with a self-signed certificate. Its
login (secure password exchange, then an AES session; or TPAP on recent
firmware) is described in [camera-channel.md](../../protocols/camera-channel.md)
and [tpap.md](../../protocols/tpap.md); the request envelope, batching,
paging and child relay in [requests.md](../../protocols/requests.md). A
camera also serves other services beside the control channel:

| Service | Port | Content | Account | Details |
|---|---|---|---|---|
| Control channel | TCP 443 | Settings, actions, identity, child relay | TP-Link account (cloud password) or the local `admin` account | [camera-channel.md](../../protocols/camera-channel.md) |
| Media service | TCP 8800 | Snapshots, live preview, recordings, speaker | TP-Link account (digest of the cloud password) | [media.md](../../protocols/media.md) |
| RTSP | TCP 554 | Live H.264 or H.265 video and audio, two streams per lens | Camera account created in the Tapo app | [media.md](../../protocols/media.md) |
| ONVIF | TCP 2020 | Detection events, clock, PTZ | Camera account created in the Tapo app | [events.md](../../protocols/events.md) |
| Discovery | UDP 20002 and 20004 | Identity and login scheme, without login | none | [discovery.md](../../protocols/discovery.md) |
| Ring announcements | UDP 20005 (sent by the device) | A doorbell button was pressed | none | [events.md](../../protocols/events.md) |

RTSP and ONVIF exist only on mains powered cameras and doorbells, and only
once the user created a camera account in the Tapo app (Camera settings,
Advanced settings, Camera account). Battery cameras and every device paired
with a camera hub serve neither: their video and stills come only from the
media service, and their events only from the control channel.

### Power types

| Power type | How it shows | Behaviour |
|---|---|---|
| Mains | No `battery` component, no `battery_percent` member | Always awake: answers the control channel, RTSP and ONVIF at any time. |
| Battery | `battery` component; `power` is `BATTERY`; `battery_percent`, `low_battery`, `battery_charging`, `power_save_mode` members in `getDeviceInfo` | Sleeps between events. A sleeping camera does not answer on TCP 443 until it wakes (see [refresh cycle](#refresh-cycle)). No RTSP, no ONVIF. |
| Solar | Battery camera with a solar panel (C460, and the solar bundles such as C420S2); the same members as a battery camera | Same protocol behaviour as a battery camera; the panel only changes `battery_charging`. Unconfirmed: whether a solar camera reports its panel input anywhere; a device answering a read with a solar member would confirm it. |
| Hybrid doorbell | Doorbells that run on battery or on the doorbell wiring | Reports the battery members; whether it then stays awake when wired is Unconfirmed: the value of `power` on a wired hybrid doorbell would confirm it. |

A battery camera exists in two attachments:

- **Standalone (Wi-Fi):** it joins the Wi-Fi network and is reached
  directly on TCP 443 when awake. Such cameras list the `noHubBatteryCam`
  component besides `battery`.
- **Paired with a camera hub:** it talks to an H200 or H500 over a sub-GHz
  radio link and a private Wi-Fi link of the hub, and is reached only
  through the hub (child relay). See [camera-hubs.md](../camera-hubs.md).

The C420 exists in both attachments. The D230 doorbell is only seen paired
with a hub.

### Lens layouts

Most cameras have one lens. Dual-lens cameras (C246D, and the C575D and
other "D" models) have two, each with its own two video streams, detection
settings and image settings, listed by `getAllChnInfo` (see
[multi-lens model](#multi-lens-model)). Unconfirmed: which models besides the
C246D answer `getAllChnInfo` with two lenses; the read on a C575D would
confirm it.

### Physical kinds

| Kind | What it adds | Components that reveal it |
|---|---|---|
| Fixed indoor or outdoor | Nothing beyond the common set | none in particular |
| Pan and tilt (PTZ) | Motor, presets, patrol, tracking, calibration | `ptz`, `targetTrack`, optionally `patrol`, `panoramicView`, `smartTrack` |
| Spotlight | White light used for colour night vision and as an alarm light | `whiteLamp` |
| Floodlight | Bright floodlight with its own schedule and motion trigger (C720) | `floodlight` |
| Night light, music | Night light and lullabies (C840 and baby cameras) | Unconfirmed: the component names; reads `getNightlightStatus` and `getMusicConfig` answer on such models |
| Doorbell | Ring button, chime, quick responses | `ring`, `chimeCtrl`, `quickResponse`, `doorbellNightVision` |
| Camera hub | Child devices, siren, storage for children | `childControl`, `siren`, `subg`, `hubRecord`, `hubPlayback` |

## Camera models

The table lists every camera-dialect model with what is known of it. The
*capabilities* column only names what a recorded component list or answer
shows; "not recorded" means no answer of that model has been examined, and
its capabilities are only known at run time, from the components it lists
(see [capability detection](#capability-detection)). The integration never
relies on the model name: two models with the same name but different
hardware or firmware can differ, and the same feature is detected the same
way on every model. The status is the one of the integration, version 0.0.1.

### Cameras

| Model | Power and attachment | Capabilities seen | Firmware and login facts | Status |
|---|---|---|---|---|
| C100 | Mains | Motion, person and baby-cry detection, privacy mode, LED, SD card; tamper read answered without the `tamperDetection` component | hw 4.0, firmware 1.3.14: older 1.3.x layout (no `hw_id`, no `region`, `.name`/`.type` meta keys, `features` as a string) | Supported |
| C101 | Mains | not recorded | hw 5.0, firmware 1.4.3 announces TPAP (`encrypt_type` `["4"]`, `tpap.pake` `[2]`, port 443, `tls` 1) | Supported |
| C110 | Mains | not recorded | hw 2.0, firmware 1.4.3, secure password login | Supported |
| C120 | Mains, indoor or outdoor | not recorded | | Supported |
| C200 | Mains, pan and tilt | `ptz`, `patrol`, `smartTrack` | hw 1.0 firmware 1.3.17 secure password login; hw 5.0 firmware 1.4.6 announces TPAP | Supported |
| C201 | Mains | not recorded | | Supported |
| C206 | Mains | not recorded | | Supported |
| C210 | Mains, pan and tilt | `ptz`, `patrol`, `smartTrack`; tamper read answered without its component on 1.3.11 | hw 1.0 and 2.0, firmware 1.3.11 to 1.4.7 | Supported |
| C211 | Mains | not recorded | | Supported |
| C216 | Mains | not recorded | | Supported |
| C220 | Mains, pan and tilt | `ptz`, `patrol`, `smartTrack` | hw 1.0, firmware 1.2.2 and 1.2.5 | Supported |
| C225 | Mains, pan and tilt | `ptz`, `patrol`, `smartTrack` | hw 2.0, firmware 1.0.11 | Supported |
| C236 | Mains | not recorded | | Supported |
| C246D | Mains, dual lens (fixed wide-angle lens and moving telephoto lens) | Two lenses in `getAllChnInfo`, lens linkage (`getDualCamLinkage`), pan and tilt of the moving lens | hw 1.0 | Supported |
| C250 | Mains | not recorded | | Supported |
| C260 | Mains | not recorded | | Supported |
| C310 | Mains, outdoor | not recorded | | Supported |
| C320WS | Mains, outdoor | not recorded | | Supported |
| C325WB | Mains, outdoor | `whiteLamp` (spotlight) | hw 1.0, firmware 1.1.17 and 1.4.4 | Supported |
| C401 | Battery | not recorded | Unconfirmed: battery model by product line; a `battery` component would confirm it | Supported |
| C402 | Battery | not recorded | same as C401 | Supported |
| C403 | Battery | not recorded | same as C401 | Supported |
| C410 | Battery | not recorded | same as C401 | Supported |
| C420 | Battery; standalone or paired with an H200 | As a hub child: flat alarm read with siren and light, per-field image reads | | Supported |
| C420S2 | Battery | not recorded | Unconfirmed: whether this kit name is also the model a camera reports; its `device_model` would confirm it | Supported |
| C425 | Battery | not recorded | same as C401 | Supported |
| C460 | Battery or solar | `battery`, `whiteLamp` | hw 1.0, firmware 1.2.0. Serves neither RTSP nor ONVIF; reached on TCP 443 and 8800 only | Supported |
| C500 | Mains, outdoor | not recorded | | Supported |
| C510W | Mains, outdoor | not recorded | firmware 1.3.4 announces TPAP | Supported |
| C520WS | Mains, outdoor, pan and tilt | `ptz`, `patrol`, `smartTrack`, `whiteLamp` | hw 1.0, firmware 1.2.8 | Supported |
| C530WS | Mains, outdoor | not recorded | | Supported |
| C560WS | Mains, outdoor | not recorded | | Supported |
| C575D | Mains, outdoor | not recorded | | Supported |
| C610 | Mains | not recorded | | Supported |
| C710 | Mains | not recorded | | Supported |
| C720 | Mains, outdoor floodlight | `floodlight` | hw 1.0, firmware 1.2.3 | Supported |
| C840 | Mains | not recorded | | Supported |
| TC40 | Mains, pan and tilt | `ptz`, `patrol`, `smartTrack`, `whiteLamp` | hw 2.0, firmware 1.0.4 | Supported |
| TC55 | Mains | not recorded | | Supported |
| TC60 | Mains | not recorded | | Supported |
| TC65 | Mains | not recorded | hw 1.0, firmware 1.3.9 | Supported |
| TC70 | Mains, pan and tilt | `ptz`, `patrol`, `smartTrack`; tamper read answered without its component | hw 3.0, firmware 1.3.11 | Supported |
| TC72 | Mains | not recorded | | Supported |
| TC82 | Mains | not recorded | | Supported |
| TC85 | Mains | not recorded | | Supported |

Baby-cry, tamper and line-crossing detection are present on most recorded
indoor and outdoor models.

### Doorbells, hubs and chime

These devices share the camera dialect (except the chime) and are detailed in
their own documents.

| Model | Family | Power and attachment | Facts | Document | Status |
|---|---|---|---|---|---|
| D130 | `SMART.TAPODOORBELL` | Mains (wired) | hw 1.0, firmware 1.1.9; `led` version 2 (LED value `auto`) | [doorbells.md](../doorbells.md) | Supported |
| D205 | `SMART.TAPODOORBELL` | not recorded | | [doorbells.md](../doorbells.md) | Supported |
| D225 | `SMART.TAPODOORBELL` | not recorded | | [doorbells.md](../doorbells.md) | Supported |
| D230 | `SMART.TAPODOORBELL` | Battery, paired with an H200 | hw 1.20, firmware 1.1.19 | [doorbells.md](../doorbells.md), [camera-hubs.md](../camera-hubs.md) | Supported |
| D235 | `SMART.TAPODOORBELL` | not recorded | | [doorbells.md](../doorbells.md) | Supported |
| TD21 | `SMART.TAPODOORBELL` | Battery | hw 2.0, firmware 1.1.5; `led` version 2; announces power, battery and sleep state in clear at discovery | [doorbells.md](../doorbells.md) | Supported |
| H200 | `SMART.TAPOHUB` | Mains, Ethernet or Wi-Fi | hw 1.0, firmware 1.3.2 and 1.3.6; secure password login, TPAP announced on later firmware | [camera-hubs.md](../camera-hubs.md) | Supported |
| H500 | `SMART.TAPOHUB` | Mains | TPAP announced; Unconfirmed: the port, which a discovery answer would confirm | [camera-hubs.md](../camera-hubs.md) | Supported |
| D100C | `SMART.TAPOCHIME` | Mains (plug-in chime) | smart dialect over KLAP, TCP 80, firmware 1.1.3 | [chimes.md](../chimes.md) | Supported |

The full list of every model of every family, with its transport, is the
[device catalogue](../README.md) and its machine-readable form
[catalogue.json](../catalogue.json).

## Device model

A camera is described by four things: its identity (`getDeviceInfo`), the
list of its components (`getAppComponentList`), its lenses (`getAllChnInfo`)
and, for a hub, its children (`getChildDeviceList`,
`getChildDeviceComponentList`). Everything else is a setting or a state read
from a module of its configuration.

### Identity: `getDeviceInfo`

Request (inside a `multipleRequest` batch, see
[requests.md](../../protocols/requests.md)):

```json
{"method": "getDeviceInfo", "params": {"device_info": {"name": ["basic_info"]}}}
```

Answer of a mains camera on current firmware (placeholder values):

```json
{
  "device_info": {
    "basic_info": {
      "device_type": "SMART.IPCAMERA",
      "device_model": "C246D",
      "device_info": "C246D 1.0 IPC",
      "device_name": "Driveway camera",
      "device_alias": "Driveway camera",
      "hw_version": "1.0",
      "sw_version": "1.1.2 Build 250311 Rel.38541n",
      "mac": "00-00-5E-00-53-01",
      "dev_id": "0123456789ABCDEF0123456789ABCDEF01234567",
      "oem_id": "00112233445566778899AABBCCDDEEFF",
      "hw_id": "FFEEDDCCBBAA99887766554433221100",
      "hw_desc": "0F1E2D3C4B5A69788796A5B4C3D2E1F0",
      "avatar": "camera c246d",
      "has_set_location_info": 0,
      "latitude": 0,
      "longitude": 0,
      "barcode": "",
      "features": 3,
      "ffs": false,
      "is_cal": true,
      "region": "EU",
      "manufacturer_name": "TP-LINK",
      "mobile_access": "0"
    }
  }
}
```

Members of `device_info.basic_info`:

| Member | Type | Example | Meaning |
|---|---|---|---|
| `device_type` | string | `SMART.IPCAMERA` | Family: `SMART.IPCAMERA`, `SMART.TAPODOORBELL` or `SMART.TAPOHUB`. Decides the kind of device (camera, doorbell, hub). |
| `device_model` | string | `C246D` | Model, without region or hardware version. |
| `device_info` | string | `C246D 1.0 IPC` | Model, hardware version and product class in one text. |
| `device_name` | string | `C420 1.0` | Name of the device as stored on it, often the model and hardware version. Unconfirmed: whether it follows the alias after a rename in the Tapo app; reading both after a rename would confirm it. |
| `device_alias` | string | `Driveway camera` | Name the user gave in the Tapo app, in clear text (the smart dialect encodes names in Base64; the camera dialect does not). |
| `hw_version` | string | `1.0` | Hardware version. |
| `sw_version` | string | `1.1.2 Build 250311 Rel.38541n` | Firmware version: dotted numbers, build date (six or eight digits), release tag. |
| `mac` | string | `00-00-5E-00-53-01` | MAC address of the Wi-Fi or Ethernet interface, upper case, separated by dashes. |
| `dev_id` | string, 40 hex digits | `0123…4567` | Cloud identifier of the device. A hub addresses its children by it (`device_id` of the child list). It differs from the 32-digit `device_id` announced at discovery. |
| `oem_id` | string, 32 hex digits | | Vendor variant identifier. |
| `hw_id` | string, 32 hex digits | | Hardware identifier. Absent on the older 1.3.x firmware layout. |
| `hw_desc` | string, 32 hex digits | | Hardware descriptor. |
| `avatar` | string | `camera c246d` | Icon chosen in the Tapo app. |
| `region` | string | `EU`, `US` | Market region. Absent on the older 1.3.x layout. |
| `latitude`, `longitude` | integer | `0` | Location set in the Tapo app, in ten-thousandths of a degree; `0` when unset. Personal data: never log or expose it. |
| `has_set_location_info` | integer | `0` or `1` | Whether a location was set. |
| `barcode` | string | `""` | Usually empty. |
| `features` | integer or string | `3` or `"3"` | Feature bit field; a string on the older layout. Unconfirmed: the meaning of its bits. |
| `ffs` | boolean | `false` | Unconfirmed: believed to tell whether the device was set up with a frustration-free setup flow. |
| `is_cal` | boolean | `true` | Unconfirmed: believed to tell whether the clock has been set. |
| `manufacturer_name` | string | `TP-LINK` | Manufacturer. |
| `mobile_access` | string | `"0"` | Unconfirmed: meaning. |
| `no_rtsp_constrain` | integer | | Present on some firmware. Unconfirmed: meaning. |
| `tss` | | | Present on some firmware. Unconfirmed: meaning. |

Additional members of a battery camera or doorbell:

| Member | Type | Example | Meaning |
|---|---|---|---|
| `power` | string | `BATTERY` | Power source. |
| `battery_percent` | integer | `87` | Battery level, percent. |
| `battery_charging` | string | `NO` | Whether the battery charges (from a USB cable or a solar panel). |
| `battery_overheated` | boolean | `false` | Battery too hot to charge. |
| `low_battery` | boolean | `false` | Battery low according to the device. |
| `power_save_mode` | string | `on`, `off` | Power-saving mode set in the Tapo app. |
| `power_save_status` | string | | Whether the power-saving mode is in effect. |
| `channel_plan_code` | | | Radio channel plan. Unconfirmed: meaning of its values. |

A camera hub adds its own members (`product_name`, `status`, `bind_status`,
`child_num`, `need_sync_sha1_password`, `local_ip`) and repeats the whole
object under an `info` sibling of `basic_info`; a camera reached through a
hub adds the members of its parent link (`parent_device_id`,
`parent_link_type`, `online`, `rssi`…). Both are described in
[camera-hubs.md](../camera-hubs.md).

On the older 1.3.x firmware layout (for example C100 firmware 1.3.14), the
answer has no `hw_id` nor `region`, `features` is a string, and sections of
other reads carry meta keys whose name starts with a dot (`.name`, `.type`).
These keys describe the configuration file of the firmware and are not
settings: a client ignores every key that starts with a dot.

### Identity announced at discovery

Before any login, a camera answers the discovery probe on UDP 20002 with a
JSON object that carries part of its identity and the login scheme it wants
(see [discovery.md](../../protocols/discovery.md)):

| Member | Example | Meaning |
|---|---|---|
| `device_id` | `FEDCBA9876543210FEDCBA9876543210` | 32 hex digits; not the `dev_id` of `getDeviceInfo`. |
| `device_type` | `SMART.IPCAMERA` | Family. |
| `device_model` | `C210` | Model, sometimes with its region (`C210(EU)`). |
| `ip`, `mac` | `192.0.2.20`, `00-00-5E-00-53-02` | Address of the device. |
| `mgt_encrypt_schm.is_support_https` | `true` | The control channel is HTTPS. |
| `mgt_encrypt_schm.encrypt_type` | `["3"]` or `["4"]` | `3`: secure password login on the camera channel; `4`: TPAP. |
| `mgt_encrypt_schm.http_port` | `443` | Port of the control channel. |
| `tpap` | `{"noc": …, "pake": [2], "port": 443, "tls": 1}` | Present when TPAP is offered; `pake` `2` is the SPAKE2+ variant. |
| `encrypt_info` | `{"sym_schm": …, "key": …, "data": …}` | Encrypted block that, once decrypted, holds `owner`, `http_port`, `connect_type`, `connect_ssid`, `sd_status`, `last_alarm_time`, `last_alarm_type`. |

A battery doorbell such as the TD21 also announces in clear its power source,
battery level, sleep state, privacy mode (`lens_mask`), SD card state and last
alarm time. A sleeping battery camera answers on UDP 20004 without waking up,
with a sleep flag; UDP 20002 is closed while it sleeps.

### Components: `getAppComponentList`

Request:

```json
{"method": "getAppComponentList", "params": {"app_component": {"name": "app_component_list"}}}
```

Answer:

```json
{
  "app_component": {
    "app_component_list": [
      {"name": "account", "version": 2},
      {"name": "detection", "version": 3},
      {"name": "lensMask", "version": 2},
      {"name": "ptz", "version": 1}
    ]
  }
}
```

Each entry names a firmware function and the version of its interface. A
component tells which feature exists, and its version which shape the
answers of that feature take. The list is complete at once (no paging) and
does not change while the firmware stays the same.

A camera paired with a hub returns the same kind of list through the hub
(`getChildDeviceComponentList`, entries `name` and `version`); a sensor paired
with an H200 uses the smart dialect form (entries `id` and `ver_code`). See
[camera-hubs.md](../camera-hubs.md).

Components of the camera dialect and what they unlock (the list of every
component of every dialect is [smart-components.md](../../reference/smart-components.md)):

| Component | Feature | Reads and writes | Version notes | Document |
|---|---|---|---|---|
| `account` | Local accounts of the device | none used | | |
| `alarmDetection` | Alarm triggered by a detection | | Unconfirmed: what it adds to `alert` | [alarm.md](alarm.md) |
| `alert` | Siren and alarm light on detection | `getAlertConfig`, `setAlertConfig`, `getAlertTypeList`, `getAlertEventType` | Version 1 (older firmware): `getAlertConfig` gives no answer; the older `getLastAlarmInfo` `msg_alarm` read stands in | [alarm.md](alarm.md) |
| `audio` | Speaker, microphone, audio recording | `getAudioConfig`, `setSpeakerVolume`, `setMicrophoneVolume`, `setRecordAudio` | | [image-and-light.md](image-and-light.md) |
| `babyCryDetection` | Baby crying detection | `getBCDConfig`, `setBCDConfig` | | [detection.md](detection.md) |
| `barkDetection` | Dog bark detection | `getBarkDetectionConfig` | | [detection.md](detection.md) |
| `battery` | Battery power | members of `getDeviceInfo` | | [power.md](power.md) |
| `bleOnboarding` | Setup over Bluetooth | none | | |
| `blockZone` | Zones excluded from detection | Unconfirmed: the read | | [detection.md](detection.md) |
| `chimeCtrl` | Mechanical or electronic chime wired to a doorbell | | | [doorbells.md](../doorbells.md) |
| `dataDownload` | Download of stored data (hubs) | | | [storage-and-recordings.md](storage-and-recordings.md) |
| `dayNightMode` | Day and night switching | `setDayNightModeConfig` (values read with the image module) | | [image-and-light.md](image-and-light.md) |
| `detection` | Motion detection | `getDetectionConfig`, `setDetectionConfig`, `getLastAlarmInfo` (`system`) | Version 3: the motion section carries `people_enabled`, `vehicle_enabled`, `non_vehicle_enabled` | [detection.md](detection.md) |
| `detectionRegion` | Detection regions | | | [detection.md](detection.md) |
| `deviceShare` | Sharing with other Tapo accounts | none | | |
| `diagnose` | Diagnose mode | `getDiagnoseMode`, `setDiagnoseMode` | | [system.md](system.md) |
| `doorbellNightVision` | Night vision of a doorbell | | | [doorbells.md](../doorbells.md) |
| `encryption` | Unconfirmed: meaning | | | |
| `firmware` | Firmware update | `getFirmwareUpdateStatus`, `getCloudConfig`, `checkFirmwareVersionByCloud`, `getFirmwareAutoUpgradeConfig` | | [system.md](system.md) |
| `floodlight` | Floodlight (C720) | `getFloodlightStatus`, `getFloodlightConfig`, `getFloodlightCapability` | | [image-and-light.md](image-and-light.md) |
| `glassDetection` | Glass break detection | `getGlassDetectionConfig` | | [detection.md](detection.md) |
| `hdr` | HDR video | `getVideoQualities` (`hdr` member) | | [image-and-light.md](image-and-light.md) |
| `homekit` | Apple Home pairing | none | | |
| `infLamp` | Infrared lamp | | Unconfirmed: dedicated reads | [image-and-light.md](image-and-light.md) |
| `intrusionDetection` | Area intrusion detection | | | [detection.md](detection.md) |
| `iotCloud` | Cloud connection | none | | |
| `ldc` | Lens distortion correction | `getLdc`, `setLdc` | Read answered without the component on many cameras | [image-and-light.md](image-and-light.md) |
| `led` | Status LED | `getLedStatus`, `setLedStatus` | Version 2 (D130, TD21): the LED also takes `auto` | [system.md](system.md) |
| `lensMask` | Privacy mode (lens masked) | `getLensMaskConfig`, `setLensMaskConfig` | | [system.md](system.md) |
| `lightFrequency` | Anti-flicker 50 or 60 Hz | `getLightFrequencyInfo`, `setLightFrequencyInfo` | | [image-and-light.md](image-and-light.md) |
| `linecrossingDetection` | Line crossing detection | `getLinecrossingDetectionConfig` | | [detection.md](detection.md) |
| `markerBox` | Boxes drawn around detected objects | | | [detection.md](detection.md) |
| `meowDetection` | Cat meow detection | `getMeowDetectionConfig` | | [detection.md](detection.md) |
| `msgPush` | Notifications to the Tapo app | `getMsgPushConfig`, `setMsgPushConfig` | | [system.md](system.md) |
| `needSubscriptionServiceList` | Cloud subscription services | none | | |
| `nightVisionMode` | Night vision modes (infrared, full colour, smart) | `getNightVisionModeConfig`, `getNightVisionCapability` | Read answered without the component on many cameras | [image-and-light.md](image-and-light.md) |
| `noHubBatteryCam` | Battery camera usable without a hub | none | | [power.md](power.md) |
| `nvmp` | Unconfirmed: meaning | | | |
| `osd` | On-screen display text | | | [image-and-light.md](image-and-light.md) |
| `packageDetection` | Parcel delivered or picked up (doorbells) | | | [detection.md](detection.md) |
| `panoramicView` | Panoramic picture of a pan and tilt camera | | | [ptz.md](ptz.md) |
| `patrol` | Patrol along presets | `getPatrolAction`, `setPatrolStatus`, `cruiseMove`, `cruiseStop` | | [ptz.md](ptz.md) |
| `personDetection` | Person detection | `getPersonDetectionConfig` | Version 1: no sensitivity member | [detection.md](detection.md) |
| `petDetection` | Pet detection | `getPetDetectionConfig` | | [detection.md](detection.md) |
| `playback` | Search and playback of recordings | `searchDateWithVideo`, `searchVideoOfDay` and the media service | Version 6: searches need a `player_id` | [storage-and-recordings.md](storage-and-recordings.md) |
| `ptz` | Pan and tilt motor, presets | `getPresetConfig`, `motorMove`, `motorMoveToPreset`, `relativeMove`, `manualCalibrate` | | [ptz.md](ptz.md) |
| `quickResponse` | Recorded answers of a doorbell | `getQuickRespList` | | [doorbells.md](../doorbells.md) |
| `quickSetup` | Initial setup | none | | |
| `record` | Recording to the SD card | `getRecordPlan`, `setRecordPlan` | | [storage-and-recordings.md](storage-and-recordings.md) |
| `recordDownload` | Download of recordings | media service | | [storage-and-recordings.md](storage-and-recordings.md) |
| `ring` | Doorbell button | | | [doorbells.md](../doorbells.md) |
| `sdCard` | SD card | `getSdCardStatus`, `formatSdCard` | | [storage-and-recordings.md](storage-and-recordings.md) |
| `smartTrack` | Smart tracking | `getSmartTrackConfig` | | [ptz.md](ptz.md) |
| `staticIp` | Static IP configuration | none | | |
| `system` | System functions | `rebootDevice`, `getReboot`, `setDeviceAlias` | | [system.md](system.md) |
| `tamperDetection` | Camera tampering detection | `getTamperDetectionConfig` | Read answered without the component on older firmware | [detection.md](detection.md) |
| `tapoCare` | Cloud recording subscription | none | | |
| `targetTrack` | Motion tracking of a pan and tilt camera | `getTargetTrackConfig`, `setTargetTrackConfig` | Comes with `ptz` | [ptz.md](ptz.md) |
| `timezone` | Time zone | `getTimezone`, `setTimezone` | | [system.md](system.md) |
| `upnpc` | UPnP port mapping | none | | |
| `vehicleDetection` | Vehicle detection | `getVehicleDetectionConfig` | | [detection.md](detection.md) |
| `video` | Video quality, resolution, codec | `getVideoQualities`, `getVideoCapability` | Version 1: older answer shape | [image-and-light.md](image-and-light.md) |
| `videoRotation` | Image flip | `getRotationStatus`, `setRotationStatus` | Read answered without the component on many cameras | [image-and-light.md](image-and-light.md) |
| `whiteLamp` | Spotlight | `getWhitelampStatus`, `getWhitelampConfig`, `getWhitelampCapability`, `reverseWhitelampStatus` | Reads answered by more cameras than list the component | [image-and-light.md](image-and-light.md) |

Components of a camera hub (`childControl`, `childInherit`,
`childQuickSetup`, `siren`, `subg`, `hubRecord`, `hubPlayback`, `ringLog`,
`matter`, `localSmart`, `dateTime`, `deviceLoad`, `preWakeUp`, `supportRE`,
`testSignal`, `testChildSignal`, `generalCameraManage`) and of a camera
paired with a hub (`batCamSystem`, `batCamOsd`, `batCamP2p`, `batCamRelay`,
`batCamPreRelay`, `batCamNodeRelay`, `batCamRtsp`, `batCamStatistics`) are
described in [camera-hubs.md](../camera-hubs.md).

The verb-style read `get` with `{"function": {"name": ["module_spec"]}}`
returns a `function.module_spec` object with flags such as `ptz`, `motor`,
`network`, `led`, `lens_mask`, `stream_max_sessions` and lists such as
`video_codec` and `events`. These flags are not reliable: they disagree with
the component list on several models, so capability detection never relies
on them.

### Multi-lens model

Request:

```json
{"method": "getAllChnInfo", "params": {"system": {"table": "chn_info"}}}
```

Answer of a dual-lens camera:

```json
{
  "system": {
    "chn_info": [
      {"chn_id": 1, "chn_alias": "Fixed lens", "chn_name": "Wide angle"},
      {"chn_id": 2, "chn_alias": "Moving lens", "chn_name": "Telephoto"}
    ]
  }
}
```

A single-lens camera answers with one entry or refuses the read. Lens `1` is
the main lens.

Settings that exist once per lens (motion, person, vehicle and pet
detection, tamper and line crossing detection, image settings, light
frequency, night vision, spotlight configuration) are read by adding
`chn_id`, with the lens numbers, inside the module of the parameters:

```json
{"method": "getDetectionConfig",
 "params": {"motion_detection": {"name": ["motion_det"], "chn_id": [1, 2]}}}
```

The answer then names each section with a `_chn` suffix, keyed by the lens
number as a string:

```json
{"motion_detection": {"motion_det_chn": {"1": {"enabled": "on", "sensitivity": "medium"},
                                         "2": {"enabled": "off", "sensitivity": "high"}}}}
```

A write to one lens uses the same form, with the lens number in `chn_id` and
the section under its `_chn` name:

```json
{"method": "setDetectionConfig",
 "params": {"motion_detection": {"chn_id": [2], "motion_det_chn": {"2": {"enabled": "on"}}}}}
```

The RTSP streams of the second lens are `stream6` (high definition) and
`stream7` (standard definition), beside `stream1` and `stream2` of the main
lens. The link between the lenses (the moving lens follows what the fixed
lens detects) is read with `getDualCamLinkage` and configured with
`readLinkageTargetSetting` / `modifyLinkageTargetSetting`; see
[ptz.md](ptz.md).

## Capability detection

What a camera can do is learned from the device itself, in this order:

1. **Family and kind.** `device_type` from discovery or `getDeviceInfo`
   gives the kind: in the camera dialect, a family whose upper-cased name
   ends with `HUB` is a hub, one that contains `DOORBELL` is a doorbell, any
   other is a camera. The kind decides which groups of reads apply: the
   camera and doorbell reads (lenses, detections, image, alarm, audio, video,
   motor) do not apply to a hub, and the hub reads (children, siren of the
   hub) only apply to a hub.
2. **Components.** `getAppComponentList` gives the functions the firmware
   has. A component gates a read only where its presence predicts the answer
   exactly; its version tells which shape the answer takes (table above).
3. **Lenses.** `getAllChnInfo` gives the number of lenses, which decides
   whether per-lens reads name the lenses (see
   [multi-lens model](#multi-lens-model)).
4. **Answers.** A read without a reliable component is simply sent. The
   device answers it, refuses it with an error code (typically `-40106`
   unknown method or `-40210` bad request, sometimes a module-specific
   code), or answers an empty object. What the device answers is what it
   supports.
5. **Members.** Inside an answer, the presence of a member tells which
   variant of a setting the firmware has (for example a `sensitivity`
   member as a word or as a number, a `capability` section that lists the
   allowed values, a list of supported alarm sounds).

The component list and the actual answers disagree in known ways, which is
why answers are the final word:

| Read | Disagreement |
|---|---|
| `getTamperDetectionConfig` | Answered on older firmware (C100, C210 1.3.11, TC70) that does not list `tamperDetection`. |
| `getWhitelampStatus`, `getWhitelampConfig` | Answered by many more cameras than list `whiteLamp` (on cameras without a spotlight they describe the infrared lamp). A spotlight exists only when `getWhitelampCapability` or the component says so. |
| `getNightVisionModeConfig` | Answered by cameras that do not list `nightVisionMode`. |
| `getRotationStatus` | Answered by cameras that do not list `videoRotation`. |
| `getLdc` | Answered by cameras that do not list `ldc`. |
| `getAlertConfig` | Not answered by older firmware that lists `alert` version 1; answered `{}` by a hub. |
| `function.module_spec` | Its `ptz`, `motor` and `network` flags contradict the component list on several models. |

Alarm settings live in a different read depending on the firmware; the first
one that answers wins:

| Precedence | Read | Where the settings are | Devices |
|---|---|---|---|
| 1 | `getAlarmConfig` `{"msg_alarm": {}}` | flat at the top of the answer | Battery cameras and cameras paired with a hub |
| 2 | `getAlertConfig` with `chn1_msg_alarm_info`, `capability` and `usr_def_audio` | `msg_alarm.chn1_msg_alarm_info` | Current firmware |
| 3 | `getAlertConfig` with `chn1_msg_alarm_info` and `usr_def_audio` only | `msg_alarm.chn1_msg_alarm_info` | Firmware that refuses the `capability` section |
| 4 | `getLastAlarmInfo` `{"msg_alarm": {"name": ["chn1_msg_alarm_info"]}}` | `msg_alarm.chn1_msg_alarm_info` | Older firmware |

A read that a device refuses is not an error of the device: it means the
feature is missing. Sending it again at every refresh wastes requests, so a
client holds a refused read back for a while, longer after each refusal in a
row, and stops sending it after enough refusals. The integration holds it
back 30 seconds times the number of consecutive refusals and gives it up
after 10 (`_BACKOFF` and `_MAX_FAILURES` in
`custom_components/tapo_kasa/client/device.py`). A single answer resets the
count. Only the identity read is mandatory: its refusal fails the whole
refresh.

## Refresh cycle

### What a refresh reads

A refresh is one `multipleRequest` batch that carries every applicable read.
The camera dialect has no practical limit on the number of requests in a
batch, and a camera refuses most methods sent alone (error `-40210` or
`-100001`), so even a single read is wrapped in a batch. Each request of a
batch succeeds or fails on its own; the batch fails as a whole only on a
transport or session error. A camera paired with a hub is read through the
hub with the same batch, wrapped in a `controlChild` request (see
[camera-hubs.md](../camera-hubs.md)). A method name appears only once in a
batch, so two reads that share a method (for example the two
`getLastAlarmInfo` reads) travel in separate batches.

### Cost of the reads

| Cost | Reads | Why |
|---|---|---|
| Cheap | Every configuration read of the control channel: identity, components, lenses, connection, IP address, time zone, clock, daylight saving rule, LED, privacy mode, detections, image, alarm, audio, video, presets, record plan, SD card state, firmware state | Answered from the configuration in memory; a whole batch of them takes one HTTPS exchange. |
| Moderate | `getChildDeviceList`, `getChildDeviceComponentList` | Paged by 10 children: a hub with many children takes one more request per page. |
| Expensive | `checkFirmwareVersionByCloud` | Makes the device contact the vendor cloud. Once a day is enough. |
| Expensive | Stills, live view, recordings (media service on TCP 8800) | One media session per device; a still or a recording ties up the session, and a hub accepts new media sessions slowly. |
| Expensive | RTSP streams | A camera serves only a few sessions at a time (`stream_max_sessions` in `module_spec`), and drops a session about every 10 minutes. |
| Expensive on battery | Any request to a battery camera | Every request wakes the camera, and each wake costs battery. |

### How often to read

| Device | Suggested pace | Reason |
|---|---|---|
| Mains camera or doorbell | Every 30 seconds for the configuration reads | Cheap; settings changed in the Tapo app show quickly. |
| Battery camera or doorbell, directly or through a hub | Every 10 minutes at most | Each read wakes the camera; reading more often drains the battery in days. |
| Camera hub | Every 30 seconds | Mains powered; its child list tells which children are online. |
| Firmware check with the cloud | Once a day | Contacts the vendor cloud. |
| Detections | Not polled: ONVIF events on mains cameras; on battery and hub cameras only `getLastAlarmInfo` at each refresh | See [detection.md](detection.md) and [events.md](../../protocols/events.md). |

### Battery and sleep constraints

- A battery camera reached directly sleeps between events. While asleep it
  does not answer on TCP 443, and a request simply times out. It answers the
  discovery probe on UDP 20004 with a sleep flag, without waking. A TCP
  connection attempt to port 443 wakes it; it then answers for a short while.
  Unconfirmed: how long it stays awake after a request; timing the answers
  of successive reads would confirm it.
- Every login-phase request that fails counts toward the login lockout of
  the camera: after 10 failed attempts the camera refuses logins for 1800
  seconds. A client must not retry logins in a loop against a camera that
  does not answer, and must wait out the lockout it reports.
- A camera paired with a hub is woken by the hub when a relayed request
  arrives. Unconfirmed: the exact role of the `preWakeUp` component of the
  hub, and how long a relayed read to a sleeping camera takes; timing relayed
  reads would confirm it.
- A battery camera serves no RTSP and no ONVIF; stills come from the media
  service and each still wakes the camera, so stills should not be taken
  more often than the device is read.

### Sessions

- Concurrent clients that log in with the same account invalidate each
  other's control sessions: the Tapo app, another controller and a client
  that logs in again all compete. A client renews its session when the
  device answers a session error (`-40401` session expired, `-40421` token
  invalid, `9999` session timeout), and does not log in more often than
  needed.
- The media service accepts one connection per client identity, bound to the
  kind of stream of its first request (still, recording, live view,
  speaker).

## Answers of the common reads

This section gives the request and the answer of every read that all kinds
of camera share. The answers of the feature reads are in the feature
documents ([feature index](#feature-index)). Values are placeholders.

### Envelope

Each read travels in a `multipleRequest` batch; the batch answer lists one
entry per request, in order, each with its own `error_code`:

```json
{
  "error_code": 0,
  "result": {
    "responses": [
      {"method": "getLedStatus", "result": {"led": {"config": {"enabled": "on"}}}, "error_code": 0},
      {"method": "getFloodlightStatus", "error_code": -40106}
    ]
  }
}
```

A refused request has a non-zero `error_code` and usually no `result`. The
envelope, the session codes and the relay through a hub are in
[requests.md](../../protocols/requests.md).

### Two answer layouts

- **Nested.** Most reads answer the module and the section asked for:
  `{"led": {"config": {...}}}` for `{"led": {"name": ["config"]}}`. A section
  asked by `name` comes back as an object; a section asked by `table` comes
  back as a list.
- **Flat.** A few reads answer their members at the top of the result,
  without module: `getConnectionType`, `getWhitelampStatus`, `getAlarmConfig`,
  `getLightTypeList`, the siren reads of a hub (`getSirenStatus`,
  `getSirenConfig`, `getSirenTypeList`), `getChildDeviceList`,
  `getChildDeviceComponentList` and `getMatterSetupInfo`.

### Native verbs

Besides the named methods, the firmware accepts three generic verbs whose
module sits at the top level of the request, beside `method`, without
`params`:

```json
{"method": "get", "function": {"name": ["module_spec"]}}
{"method": "set", "msg_alarm": {"chn1_msg_alarm_info": {"enabled": "on"}}}
{"method": "do", "cloud_config": {"fw_download": "null"}}
```

They reach sections no named method covers. A `get` of a section the
firmware does not have answers an empty module (`{"function": {}}`) rather
than an error. A hub omits `error_code` in the answers of these verbs.

### Value encodings

| Kind of value | Encoding | Example |
|---|---|---|
| Switch | Text `on` / `off` | `"enabled": "on"` |
| Small number | Text on most reads, integer on some; the same member can be either across firmware | `"random_range": "30"`, `"random_range": 120` |
| Flag of a rule | Text `"1"` / `"0"` | `"enabled": "1"` |
| Instant | Unix seconds, as text or integer; `"0"` or `""` when none | `"last_alarm_time": "1766150000"` |
| Size | Text with a binary unit; `_accurate` variants in bytes with a `B` suffix | `"total_space": "59.4GB"`, `"total_space_accurate": "63803752448B"` |
| Wi-Fi name | Base64 of the UTF-8 name | `"ssid": "RXhhbXBsZU5ldA=="` ("ExampleNet") |
| Time zone | `UTC±HH:MM`, standard time (not adjusted for daylight saving); `UTC-00:00` occurs | `"timezone": "UTC+01:00"` |
| Zone name | IANA time zone name | `"zone_id": "Europe/Paris"` |
| Daylight saving rule | POSIX TZ rule fields | `"start": "M3.5.0/1"` |
| Weekly schedule | JSON-encoded list in a text, `HHMM-HHMM:type` | `"monday": "[\"0000-2400:2\"]"` |
| Meta keys | Keys that start with a dot, on older firmware and on hub sections | `".name": "config"`, `".type": "led"` |

### Connection: `getConnectionType`

Request: `{"network": {"get_connection_type": []}}`. Flat answer of a Wi-Fi
camera:

```json
{"link_type": "wifi", "ssid": "RXhhbXBsZU5ldA==", "rssi": "3", "rssiValue": -57}
```

| Member | Meaning |
|---|---|
| `link_type` | `wifi` or `ethernet`. |
| `ssid` | Base64 of the Wi-Fi network name. |
| `rssi` | Signal level as text, `"0"` (none) to `"4"` (excellent); `"-1"` when not associated. |
| `rssiValue` | Signal strength in dBm, integer. |
| `channel` | Wi-Fi channel; present on some firmware (TD21). |

A wired device answers only `{"link_type": "ethernet"}`. A camera paired
with a hub does not answer this read; its radio strength is in its identity
(`rssi`) and in the child list of the hub.

### Address: `getDeviceIpAddress`

Request: `{"network": {"name": ["wan"]}}`. Answer:

```json
{"network": {"wan": {"ipaddr": "192.0.2.10", "netmask": "255.255.255.0",
                     "gateway": "192.0.2.1", "proto": "dhcp"}}}
```

`proto` is `dhcp` or `static`. A camera paired with a hub does not answer it.

### Time zone: `getTimezone`

Request: `{"system": {"name": ["basic"]}}`. Answer:

```json
{"system": {"basic": {"timezone": "UTC+01:00", "zone_id": "Europe/Paris", "timing_mode": "ntp"}}}
```

`timezone` is the standard offset, `zone_id` the IANA zone, `timing_mode`
how the clock is set (`ntp`; absent on a hub). Written with `setTimezone` and
the same section.

### Clock: `getClockStatus`

Request: `{"system": {"name": "clock_status"}}`. Answer:

```json
{"system": {"clock_status": {"seconds_from_1970": 1766239255, "local_time": "2025-12-20 15:00:55"}}}
```

`seconds_from_1970` is the Unix time of the device clock; `local_time` the
same instant in the time zone of the device. The control channel cannot set
the clock: only ONVIF `SetSystemDateAndTime` does, on mains cameras.

### Daylight saving rule: `getDstRule`

Request: `{"system": {"name": "dst"}}`. Answer:

```json
{"system": {"dst": {"enabled": "1", "synced": "1", "has_rule": "1",
                    "dst_offset": "60", "start": "M3.5.0/1", "end": "M10.5.0/1"}}}
```

`dst_offset` is in minutes; `start` and `end` follow the POSIX TZ rule
format (month, week, weekday / hour). A camera paired with a hub does not
answer it.

### Diagnose mode: `getDiagnoseMode`

Request: `{"system": {"name": "sys"}}`. Answer:
`{"system": {"sys": {"diagnose_mode": "off"}}}`. See [system.md](system.md).

### Firmware: `getFirmwareUpdateStatus`, `getCloudConfig`, `getFirmwareAutoUpgradeConfig`

```json
{"cloud_config": {"upgrade_status": {"state": "normal", "lastUpgradingSuccess": true}}}
{"cloud_config": {"upgrade_info": {"type": 0, "version": "", "release_date": "", "release_log": ""}}}
{"auto_upgrade": {"common": {"enabled": "on", "time": "03:00", "random_range": "120"}}}
```

`upgrade_status.state` is `normal` when idle, another value during an
upgrade; `upgrade_info` holds the offer the device received at its last
cloud check (`checkFirmwareVersionByCloud`): an empty `version` means no
offer. Unconfirmed: the meaning of each `type` value (0 when nothing is
offered); answers with an offer would confirm it. The installation is the
native `do` verb with `{"cloud_config": {"fw_download": "null"}}` (the text
`null`, not a JSON null); a battery camera whose battery is too low refuses
it with `-90404`. Details in [system.md](system.md).

### Scheduled reboot: `getReboot`

Request: `{"timing_reboot": {"name": ["reboot"]}}`. Answer:

```json
{"timing_reboot": {"reboot": {"enabled": "off", "day": "7", "time": "03:00:00",
                              "random_range": "30", "last_reboot_time": "0"}}}
```

`day` is the weekday (`7` every day; Unconfirmed: the numbering of the other
days), `last_reboot_time` the Unix time of the last scheduled reboot (`"0"`
when none). Not answered by a camera paired with a hub.

### LED: `getLedStatus`

Request: `{"led": {"name": ["config"]}}`. Answer:
`{"led": {"config": {"enabled": "on"}}}` (`auto` also possible with `led`
version 2). On older firmware and on hubs the section also carries
`".name": "config"` and `".type": "led"`.

### Privacy mode: `getLensMaskConfig`

Request: `{"lens_mask": {"name": ["lens_mask_info"]}}`. Answer:
`{"lens_mask": {"lens_mask_info": {"enabled": "off"}}}`. `on` masks the
lens: no video, no detection. See [system.md](system.md).

### Privacy zones: `getCoverConfig`

Request: `{"cover": {"name": ["cover"]}}`. Answer:
`{"cover": {"cover": {"enabled": "off"}}}`. See [system.md](system.md).

### Notifications: `getMsgPushConfig`

Request: `{"msg_push": {"name": ["chn1_msg_push_info"]}}`. Answer:

```json
{"msg_push": {"chn1_msg_push_info": {"notification_enabled": "on", "rich_notification_enabled": "off"}}}
```

### Last alarm: `getLastAlarmInfo`

Request: `{"system": {"name": ["last_alarm_info"]}}`. Answer:

```json
{"system": {"last_alarm_info": {"last_alarm_type": "motion", "last_alarm_time": "1766150000"}}}
```

`last_alarm_type` names the detection (`motion`, `person`, `ring` on a
doorbell…), `last_alarm_time` its Unix time; both empty when nothing was
detected yet. It is the only way to learn of detections on a battery
camera or a camera paired with a hub. Some battery doorbells do not update
it on a ring. See [detection.md](detection.md).

### All reads at a glance

Every read of the camera dialect, with its parameters, its layout and the
document that describes its answer. "Children" tells whether a camera paired
with a hub answers it through the relay.

| Read | Parameters | Layout | Children | Document |
|---|---|---|---|---|
| `getDeviceInfo` | `{"device_info": {"name": ["basic_info"]}}` | nested | yes | this document |
| `getAppComponentList` | `{"app_component": {"name": "app_component_list"}}` | nested | yes (through the hub component list) | this document |
| `getAllChnInfo` | `{"system": {"table": "chn_info"}}` | nested | yes | this document |
| `getConnectionType` | `{"network": {"get_connection_type": []}}` | flat | no | this document |
| `getDeviceIpAddress` | `{"network": {"name": ["wan"]}}` | nested | no | this document |
| `getTimezone` | `{"system": {"name": ["basic"]}}` | nested | yes | this document |
| `getClockStatus` | `{"system": {"name": "clock_status"}}` | nested | yes | this document |
| `getDstRule` | `{"system": {"name": "dst"}}` | nested | no | this document |
| `getDiagnoseMode` | `{"system": {"name": "sys"}}` | nested | no | [system.md](system.md) |
| `getFirmwareUpdateStatus` | `{"cloud_config": {"name": "upgrade_status"}}` | nested | yes | [system.md](system.md) |
| `getCloudConfig` | `{"cloud_config": {"name": ["upgrade_info"]}}` | nested | yes | [system.md](system.md) |
| `getFirmwareAutoUpgradeConfig` | `{"auto_upgrade": {"name": ["common"]}}` | nested | no | [system.md](system.md) |
| `getReboot` | `{"timing_reboot": {"name": ["reboot"]}}` | nested | no | [system.md](system.md) |
| `getLedStatus` | `{"led": {"name": ["config"]}}` | nested | yes | [system.md](system.md) |
| `getSdCardStatus` | `{"harddisk_manage": {"table": ["hd_info"]}}` | nested (list) | yes | [storage-and-recordings.md](storage-and-recordings.md) |
| `getLensMaskConfig` | `{"lens_mask": {"name": ["lens_mask_info"]}}` | nested | yes | [system.md](system.md) |
| `getCoverConfig` | `{"cover": {"name": ["cover"]}}` | nested | Unconfirmed | [system.md](system.md) |
| `getMsgPushConfig` | `{"msg_push": {"name": ["chn1_msg_push_info"]}}` | nested | yes | [system.md](system.md) |
| `getDetectionConfig` | `{"motion_detection": {"name": ["motion_det"]}}` | nested, per lens | yes | [detection.md](detection.md) |
| `getPersonDetectionConfig` | `{"people_detection": {"name": ["detection"]}}` | nested, per lens | yes | [detection.md](detection.md) |
| `getVehicleDetectionConfig` | `{"vehicle_detection": {"name": ["detection"]}}` | nested, per lens | yes | [detection.md](detection.md) |
| `getPetDetectionConfig` | `{"pet_detection": {"name": ["detection"]}}` | nested, per lens | yes | [detection.md](detection.md) |
| `getBCDConfig` | `{"sound_detection": {"name": ["bcd"]}}` | nested | Unconfirmed | [detection.md](detection.md) |
| `getBarkDetectionConfig` | `{"bark_detection": {"name": ["detection"]}}` | nested | Unconfirmed | [detection.md](detection.md) |
| `getMeowDetectionConfig` | `{"meow_detection": {"name": ["detection"]}}` | nested | Unconfirmed | [detection.md](detection.md) |
| `getGlassDetectionConfig` | `{"glass_detection": {"name": ["detection"]}}` | nested | Unconfirmed | [detection.md](detection.md) |
| `getTamperDetectionConfig` | `{"tamper_detection": {"name": ["tamper_det"]}}` | nested, per lens | Unconfirmed | [detection.md](detection.md) |
| `getLinecrossingDetectionConfig` | `{"linecrossing_detection": {"name": ["detection", "arming_schedule"]}}` | nested, per lens | Unconfirmed | [detection.md](detection.md) |
| `getLastAlarmInfo` | `{"system": {"name": ["last_alarm_info"]}}` | nested | yes | [detection.md](detection.md) |
| `getLdc` | `{"image": {"name": ["switch", "common"]}}` | nested, per lens | yes (one field) | [image-and-light.md](image-and-light.md) |
| `getLightFrequencyInfo` | `{"image": {"name": ["common"]}}` | nested, per lens | yes (one field) | [image-and-light.md](image-and-light.md) |
| `getRotationStatus` | `{"image": {"name": ["switch"]}}` | nested | yes (one field) | [image-and-light.md](image-and-light.md) |
| `getNightVisionModeConfig` | `{"image": {"name": ["switch"]}}` | nested, per lens | yes (one field) | [image-and-light.md](image-and-light.md) |
| `getNightVisionCapability` | `{"image_capability": {"name": ["supplement_lamp"]}}` | nested | yes | [image-and-light.md](image-and-light.md) |
| `getWhitelampStatus` | `{"image": {"get_wtl_status": ["null"]}}` | flat | yes | [image-and-light.md](image-and-light.md) |
| `getWhitelampConfig` | `{"image": {"name": ["switch"]}}` | nested, per lens | yes (its fields) | [image-and-light.md](image-and-light.md) |
| `getWhitelampCapability` | `{"image_capability": {"name": "white_lamp"}}` | nested | yes | [image-and-light.md](image-and-light.md) |
| `getFloodlightStatus`, `getFloodlightConfig`, `getFloodlightCapability` | `{"floodlight": …}` | nested | Unconfirmed | [image-and-light.md](image-and-light.md) |
| `getNightlightStatus` | `{"nightlight": {"get_nightlight_status": 0}}` | nested | Unconfirmed | [image-and-light.md](image-and-light.md) |
| `getAlarmConfig` | `{"msg_alarm": {}}` | flat | yes | [alarm.md](alarm.md) |
| `getAlertConfig` | `{"msg_alarm": {"name": ["chn1_msg_alarm_info", "capability"], "table": ["usr_def_audio"]}}` | nested | no | [alarm.md](alarm.md) |
| `getLastAlarmInfo` (alarm settings) | `{"msg_alarm": {"name": ["chn1_msg_alarm_info"]}}` | nested | no | [alarm.md](alarm.md) |
| `getAlertTypeList`, `getAlertEventType` | `{"msg_alarm": …}` | nested | Unconfirmed | [alarm.md](alarm.md) |
| `getSirenStatus`, `getSirenTypeList`, `getLightTypeList` | `{"msg_alarm": {}}` | flat | yes | [alarm.md](alarm.md) |
| `getAudioConfig` | `{"audio_config": {"name": ["speaker", "microphone", "record_audio"]}}` | nested | yes | [image-and-light.md](image-and-light.md) |
| `getVideoQualities` | `{"video": {"name": ["main"]}}` | nested | yes | [image-and-light.md](image-and-light.md) |
| `getVideoCapability` | `{"video_capability": {"name": ["main", "minor"]}}` | nested | yes | [image-and-light.md](image-and-light.md) |
| `getRecordPlan` | `{"record_plan": {"name": ["chn1_channel"]}}` | nested | yes | [storage-and-recordings.md](storage-and-recordings.md) |
| `getPresetConfig` | `{"preset": {"name": ["preset"]}}` | nested | Unconfirmed: no paired camera with a motor is known | [ptz.md](ptz.md) |
| `getTargetTrackConfig` | `{"target_track": {"name": ["target_track_info"]}}` | nested | Unconfirmed | [ptz.md](ptz.md) |
| `getSmartTrackConfig` | `{"smart_track": {"name": "smart_track_info"}}` | nested | Unconfirmed | [ptz.md](ptz.md) |
| `getPatrolAction` | `{"patrol": {"get_patrol_action": {}}}` | nested | Unconfirmed | [ptz.md](ptz.md) |
| `getDualCamLinkage`, `readLinkageTargetSetting`, `getLinkageTargetCapability` | `{"dual_cam_linkage": …}` | nested | no | [ptz.md](ptz.md) |
| `getMusicConfig`, `getMusicList` | `{"music": {"get_music_config": 0}}`, `{"music": {"get_music_list": 0}}` | nested | Unconfirmed | [image-and-light.md](image-and-light.md) |
| `getQuickRespList` | `{"quick_response": {}}` | nested | Unconfirmed | [doorbells.md](../doorbells.md) |
| `getChildDeviceList`, `getChildDeviceComponentList` | `{"childControl": {"start_index": 0}}` | flat, paged | hub only | [camera-hubs.md](../camera-hubs.md) |
| `getSirenStatus`, `getSirenConfig`, `getSirenTypeList` (hub) | `{"siren": {}}` | flat | hub only | [camera-hubs.md](../camera-hubs.md) |
| `get` | `{"function": {"name": ["module_spec"]}}` and others | nested | yes | this document |

The image reads of a camera reached directly answer the whole section they
name (`image.switch` holds the flip, the night vision mode, the lens
distortion correction and the spotlight settings together), while a camera
paired with a hub answers only the field the method is named after: a client
therefore reads each image setting through the method that owns it.

### Errors specific to cameras

| Code | Meaning |
|---|---|
| `-40106` | Unknown method (feature missing). |
| `-40210` | Bad request; also the answer to most methods sent outside a batch. |
| `-100001` | Method not handled when sent alone. |
| `-64302`, `-64321` | Preset not found. |
| `-64303` | Motor busy (often a patrol is running); stopping the patrol (`cruiseStop`) and retrying once works. |
| `-64304` | Motor at its end stop. |
| `-64306` | No room for another preset. |
| `-64324` | Privacy mode is on: motor and image actions are refused. |
| `-64336` | Target inside a masked area. |
| `-52409`, `-71114` | No SD card. |
| `-71115` | SD card still loading. |
| `-40401`, `-40421`, `9999` | Session expired, token invalid, session timeout: log in again. |
| `-40404` | Device blocked after too many failed logins (lockout). |

The login codes are in [camera-channel.md](../../protocols/camera-channel.md).

## Kasa cameras of the first generation

The Kasa cameras of the first generation (the Kasa Cam and Kasa Spot line:
EC60, and the KC models such as KC100, KC110 and KC200) belong to the IOT
line of Kasa devices, not to the Tapo camera range. They share nothing with
the camera dialect described above. Only answers of the EC60 (hardware 4.0,
firmware 2.3.22) have been examined; Unconfirmed: that every KC model speaks
the same channel, which a discovery answer of each would confirm.

### What is known

- **Family and identity.** The family is `IOT.IPCAMERA`. Unlike the other IOT
  devices, whose system information sits in `system.get_sysinfo`, a camera
  nests it one level deeper, in `system.get_sysinfo.system`.
- **Discovery.** The IOT discovery datagram on UDP 9999 (XOR-obfuscated
  JSON, see [discovery.md](../../protocols/discovery.md)). The answer
  carries `stream_version`, which tells which login generation the camera
  expects.
- **Control channel.** HTTPS on TCP 10443, self-signed certificate, the
  *LINKIE* transport: `POST https://<host>:10443/data/LINKIE2.json` (or
  `/data/LINKIE.json` on some models), HTTP Basic authentication, body
  `content=<value>` where the value is the URL-quoted Base64 of the request
  JSON obfuscated with the IOT XOR autokey cipher (initial key 171), without
  the 4-byte length prefix the IOT TCP transport uses. The answer is
  obfuscated the same way. The Basic password is the MD5 digest, in
  hexadecimal, of the password: either the Kasa account (e-mail address and
  password) or the local default account `admin` with password `admin`.
  Unconfirmed: which of the two a camera bound to a Kasa account accepts;
  a login with each would confirm it. See [transports.md](../../protocols/transports.md).
- **Modules.** Settings are grouped under `smartlife.cam.ipcamera.<name>`
  namespaces: `switch` (camera on or off), `led`, `videoControl`
  (resolution, flip), `dayNight` (night vision), `motionDetect`,
  `soundDetect`, `delivery` (cloud upload). Each namespace takes `get_…` and
  `set_…` methods in the IOT style:
  `{"smartlife.cam.ipcamera.led": {"get_status": {}}}`. A namespace the
  camera does not have answers `{"err_code": -10008}`.
- **Video.** A mixed audio and video stream at
  `https://<host>:19443/https/stream/mixed`, under the same Basic
  authentication.
- **No RTSP, no ONVIF** on these models.

System information of an EC60 (hardware 4.0, firmware 2.3.22), limited to
the members known to be there; values are placeholders:

```json
{
  "system": {
    "get_sysinfo": {
      "system": {
        "type": "IOT.IPCAMERA",
        "camera_switch": "on",
        "led_status": "on",
        "resolution": "720P",
        "rssi": -50,
        "stream_version": 2,
        "mic_mac": "00:00:5E:00:53:61",
        "bind_status": true,
        "status": "new",
        "updating": false,
        "is_cal": 1,
        "last_activity_timestamp": 0,
        "system_time": 1766239255,
        "a_type": 0,
        "c_opt": [],
        "f_list": [],
        "new_feature": [],
        "latitude": 0,
        "longitude": 0
      }
    }
  }
}
```

| Member | Meaning |
|---|---|
| `type` | Family, `IOT.IPCAMERA`. |
| `camera_switch` | Camera on or off (`on`, `off`). |
| `led_status` | Status LED (`on`, `off`). |
| `resolution` | Video resolution (`720P`, `1080P`). |
| `rssi` | Wi-Fi signal strength, dBm. |
| `stream_version` | Login generation of the video stream. |
| `mic_mac` | MAC address of a second interface. Unconfirmed: which one. |
| `bind_status` | Whether the camera is bound to a Kasa account. |
| `status` | Setup state (`new` seen). |
| `updating` | Firmware update in progress. |
| `is_cal` | Unconfirmed: believed to tell whether the clock is set. |
| `last_activity_timestamp` | Unix time of the last detection. |
| `system_time` | Unix time of the camera clock. |
| `latitude`, `longitude` | Location set in the Kasa app; personal data. |
| `a_type`, `c_opt`, `f_list`, `new_feature` | Unconfirmed: feature lists of the firmware. |

The identity members (model, hardware and firmware versions, identifiers,
MAC address, name) are also present. Unconfirmed: their exact names in the
camera variant of the system information; a full answer of a second model
would confirm them.

Related devices outside this line:

- The KC300 battery camera works behind the KH300 Kasa hub; its port 19443
  answers something other than JSON, and nothing more is known of its
  protocol.
- The KD110 Kasa doorbell uses port 19443 as well and is not a Tapo
  device.

### Status

**Not supported.** The integration does not drive any IOT camera. Its
identification (`async_probe` in `custom_components/tapo_kasa/client/probe.py`)
asks only UDP 20002 and 20004, then the camera login on TCP 443 and the KLAP
handshake on TCP 80, none of which an IOT camera is known to answer, so such
a camera is reported as unreachable; a device that announces a family
outside `SMART.` is reported as unsupported (`TapoKasaUnsupportedError`).
Unconfirmed: whether an EC60 answers the discovery probe on UDP 20002; an
answer would confirm it.

## Feature index

| Feature | What it covers | Document |
|---|---|---|
| Detection | Motion, person, vehicle, pet, baby cry, bark, meow, glass break, tamper, line crossing, intrusion, package; sensitivity, regions, ONVIF events, last alarm | [detection.md](detection.md) |
| Alarm | Siren and alarm light on detection, manual alarm, sounds, volume, duration | [alarm.md](alarm.md) |
| Image and light | Flip, lens distortion correction, anti-flicker, day and night, night vision modes, spotlight, floodlight, night light, HDR, video quality, audio | [image-and-light.md](image-and-light.md) |
| Pan and tilt | Motor moves, presets, patrol, motion tracking, calibration, dual-lens linkage | [ptz.md](ptz.md) |
| System | Name, LED, privacy mode, privacy zones, notifications, time zone, clock, daylight saving, diagnose mode, scheduled reboot, restart, firmware | [system.md](system.md) |
| Storage and recordings | SD card state and format, record plan, circular recording, search, download and playback of recordings | [storage-and-recordings.md](storage-and-recordings.md) |
| Power | Battery level and state, charging, power saving, sleep and wake | [power.md](power.md) |
| Doorbells | Ring button, ring events, chime control, quick responses | [doorbells.md](../doorbells.md) |
| Chime | D100C chime, ringtones per doorbell | [chimes.md](../chimes.md) |
| Camera hubs | H200 and H500, paired cameras and doorbells | [camera-hubs.md](../camera-hubs.md) |
| Components | Every component of every dialect | [smart-components.md](../../reference/smart-components.md) |
| Discovery | UDP 20002 and 20004, announced members, sleep flag | [discovery.md](../../protocols/discovery.md) |
| Login | Camera channel login, TPAP | [camera-channel.md](../../protocols/camera-channel.md), [tpap.md](../../protocols/tpap.md) |
| Transports | HTTPS, KLAP, LINKIE | [transports.md](../../protocols/transports.md) |
| Requests | Batches, paging, child relay, error codes | [requests.md](../../protocols/requests.md) |
| Media | Media service, RTSP, stills, recordings, speaker | [media.md](../../protocols/media.md) |
| Events | ONVIF events, ring announcements | [events.md](../../protocols/events.md) |
| Integration | Code organisation, entity map | [architecture.md](../../integration/architecture.md) |

## How the integration models a camera

This section describes version 0.0.1 of the integration. The code organisation
and the map of every entity to its read and write are in
[architecture.md](../../integration/architecture.md).

### Identification and connection

- `async_probe` in `custom_components/tapo_kasa/client/probe.py` identifies a
  host without credentials: it sends the discovery datagram to the host
  alone on UDP 20002 and 20004 (never broadcast), and falls back on HTTP
  probes when nothing answers. A device is driven in the camera dialect
  when its family is `SMART.IPCAMERA` or `SMART.TAPODOORBELL`, or when it
  announces HTTPS with the AES or TPAP scheme (which is how a camera hub is
  told from a sensor hub). TPAP is chosen when `tpap.pake` contains `2`.
  The port is the one the user gave, else `tpap.port`, else `http_port`,
  else 443.
- The result is a `TapoKasaConnection` (`host`, `port`, `encryption`,
  `dialect`, `https`, `login_version`, in
  `custom_components/tapo_kasa/client/models.py`), stored in the config
  entry so that later setups log in at once. A device that announces another
  login scheme after a firmware update is identified again once, at a login
  generation never lower than the one known (`_async_connect` in
  `custom_components/tapo_kasa/__init__.py`, `renewed_connection` in
  `custom_components/tapo_kasa/coordinator.py`).
- `async_connect` in `custom_components/tapo_kasa/client/device.py` logs in
  and sends the negotiation batch: `getDeviceInfo`, `getAppComponentList`,
  `getAllChnInfo`, and for a hub `getChildDeviceList` and
  `getChildDeviceComponentList`. The identity and the component list are
  required; the rest may be refused. It returns a `TapoKasaDevice`.

### Device kind and identity

`device_kind` in `custom_components/tapo_kasa/client/device.py` gives the
`TapoKasaDeviceKind` (`camera`, `doorbell`, `hub`, `chime`) with the rule of
[capability detection](#capability-detection). `TapoKasaDeviceInfo` holds
what the rest of the integration needs from the identity:

| Field | Source |
|---|---|
| `device_id` | `dev_id` (or `device_id` of a hub child entry) |
| `mac` | `mac`, normalised to lower case with colons |
| `model` | `device_model` |
| `name` | `device_alias`, else the model |
| `device_type` | `device_type` |
| `kind` | `device_kind` |
| `hw_version`, `sw_version` | `hw_version`, `sw_version` |
| `parent_id` | Identifier of the hub, for a camera paired with a hub |
| `battery_powered` | `battery` component, or a `battery_percent` member, or `power` equal to `BATTERY` |
| `components` | Component name to version, from `getAppComponentList` |

Two properties derive from it: `lensed` (camera or doorbell) and `streams`
(lensed and not battery powered), which decides whether the device gets RTSP
streams.

### Reads and snapshot

- Every read is declared once in `custom_components/tapo_kasa/client/catalog.py`
  as a `TapoKasaQuery` (key, method, parameters, component gate, kinds,
  whether it goes to devices reached directly and to hub children).
  `CAMERA_QUERIES` lists the reads of the camera dialect; a device keeps the
  ones that apply to its kind, components and attachment.
- `TapoKasaDevice.async_refresh` sends all of them in one batch (relayed by
  the hub for a child), holds back refused reads (30 seconds times the
  consecutive refusals, dropped after 10), and returns a `TapoKasaSnapshot`:
  the identity and the answered reads keyed by query key. Only a refused
  identity read fails the refresh.
- Answers are tidied before they are stored: keys starting with a dot are
  dropped, and a per-lens section (`<section>_chn`) is replaced by the
  section of lens `1` (`MAIN_LENS`), or of the first lens listed. The main
  lens therefore stands for the device in every setting.
- A write to a motor method refused with `-64303` (motor busy) stops the
  patrol (`STOP_PATROL`, `cruiseStop`) and is sent once more.

### Coordinator

Each device has its own `TapoKasaCoordinator`
(`custom_components/tapo_kasa/coordinator.py`):

- Pace: `UPDATE_INTERVAL` (30 seconds) for a mains device,
  `BATTERY_UPDATE_INTERVAL` (600 seconds) for a battery powered one
  (`custom_components/tapo_kasa/const.py`).
- Before the first answer it publishes a snapshot that holds the identity
  learned at connection and no value, so the device exists in the registry
  even while it sleeps.
- Failures become translated `UpdateFailed` errors; refused credentials start
  the reauthentication (`ConfigEntryAuthFailed`); a login lockout is waited
  out (`retry_after` from `lockout_delay`, 1800 seconds by default); a
  changed login scheme reloads the entry.
- When the identity changes (name, model, versions), the registry entry is
  updated without a reload.
- `always_update` is off: a refresh that brings nothing new does not touch
  the entities.

### Device registry

`build_device_info` registers each device with:

| Registry field | Value |
|---|---|
| Identifiers | `(tapo_kasa, <entry id>)` for the device reached directly; `(tapo_kasa, <entry id>_<device id>)` for a camera paired with a hub |
| Connections | `("mac", <MAC address>)` when the MAC address is known |
| Manufacturer | `TP-Link` |
| Model | `device_model` |
| Name | `device_alias` |
| Hardware version | `hw_version` |
| Software version | `sw_version` |
| Via device | the hub, for a paired camera |

`_async_register_devices` in `custom_components/tapo_kasa/__init__.py`
registers them at setup and removes the devices the entry no longer has.

### Base entity and availability

`TapoKasaEntity` (`custom_components/tapo_kasa/entity.py`) is the base of
every entity:

- `_attr_has_entity_name` is set; the main camera entity has no name of its
  own, the others take their name from their translation key.
- The unique id is the device identifier, the description key and, for an
  entity that exists once per member of a list, the member, joined by `_`.
- An entity is created only once its read answers with the value it shows
  (`async_track_entities`): a feature the camera does not have creates no
  entity, and a camera that sleeps through the setup gets its entities when
  it first answers.
- An entity is available while the last refresh succeeded, the device is
  reachable (for a paired camera: its hub answers and lists it online), its
  value is present in the latest snapshot, and its own condition holds (for
  example the motor buttons are unavailable while privacy mode is on).
- Writes go through `TapoKasaWriteEntityDescription` (method, path, value
  encoding, native verb, per-lens form); the device is read again after every
  write, and no state is assumed before it answers.

### What a camera gets

| Platform | Entities of a camera | Condition |
|---|---|---|
| `camera` | High and standard definition streams of the main lens (and of the second lens), or a single still camera | Streams for a mains camera reached directly whose entry has a camera account; stills otherwise |
| `binary_sensor` | Motion, person, vehicle, pet, line crossing, intrusion, tamper, package delivered and picked up | Mains camera with a camera account (ONVIF events) |
| `switch` | Privacy mode, LED, HDR, diagnose mode, privacy zones, notifications, rich notifications, each detection, lens distortion correction, flip, recording, record audio, microphone, noise cancellation, motion tracking, tracking of people, vehicles and pets, linked tracking | When the read answers |
| `select` | Detection sensitivities, day and night mode, night vision mode, light frequency, alarm mode and sound, preset, patrol, spotlight duration, quick response, lens linkage, reboot time, time zone | When the read answers |
| `number` | Speaker and microphone volume, motion sensitivity, spotlight intensity, alarm volume and duration, move step | When the read answers |
| `button` | Restart, format SD card, calibrate, pan left and right, tilt up and down, clock synchronisation | When the read answers; clock only with a camera account |
| `light` | Spotlight, forced spotlight, floodlight, night light | When the read answers |
| `siren` | Alarm | When an alarm read answers |
| `media_player` | Speaker, music player | Speaker when the audio read answers (it plays through the media service, also on battery and paired cameras); music player on cameras that hold lullabies |
| `sensor` | Battery, signal strength, signal level, Wi-Fi name, link type, SD card state, total and free space, usage, oldest recording, last automatic reboot, last alert | When the read answers |
| `update` | Firmware | Always |
| `event` | Doorbell ring | Doorbells only |

Recordings are offered in the media browser (`media_source.py`); see
[storage-and-recordings.md](storage-and-recordings.md).

### Status

| Device type or feature | Status |
|---|---|
| Tapo cameras (`SMART.IPCAMERA`), mains, battery and solar, reached directly | Supported |
| Tapo cameras paired with a camera hub | Supported (see [camera-hubs.md](../camera-hubs.md)) |
| Kasa IOT cameras (`IOT.IPCAMERA`: EC60, KC models) | Not supported |
| Identification without credentials | Implemented |
| Login scheme change after a firmware update | Implemented |
| Identity, components, lenses | Implemented |
| Capability detection from components and answers | Implemented |
| Refused reads held back and given up | Implemented |
| Battery pace (600 seconds) | Implemented |
| Sleep-aware reads (checking the sleep flag on UDP 20004 before reading, waking the camera on purpose) | Not implemented: a sleeping camera simply fails the refresh until it wakes |
| Second lens of a dual-lens camera | Partially implemented: its streams and the lens linkage are exposed; its detection and image settings are not (the main lens stands for the device) |
| Connection sensors (signal strength and level, Wi-Fi name, link type) | Implemented |
| IP address, daylight saving rule | Partially implemented: read and shown in diagnostics, no entity |
| Clock | Partially implemented: set through ONVIF (option and button) on mains cameras with a camera account; no entity shows the device time |
| Battery level | Implemented |
| Battery details (low battery, charging, overheated, power-saving mode) | Not implemented |
| Device registry and identity updates | Implemented |
| Availability of paired cameras following their hub | Implemented |

## Unconfirmed points

- Which models besides the C246D report two lenses in `getAllChnInfo` (a
  C575D answer would confirm it).
- Whether `device_name` follows the alias after a rename.
- The meaning of `features`, `ffs`, `is_cal`, `mobile_access`,
  `no_rtsp_constrain`, `tss` and `channel_plan_code`.
- Whether a solar camera reports its panel input, and whether a wired hybrid
  doorbell reports another `power` value and stays awake.
- How long a battery camera stays awake after a request.
- The component names of the night light and music features (C840 and baby
  cameras).
- The meaning of the `alarmDetection`, `encryption`, `nvmp` and `infLamp`
  components, and the read behind `blockZone`.
- The meaning of each `type` value of `upgrade_info`, and the numbering of
  the days of `getReboot` other than `7`.
- Whether `getCoverConfig`, the sound detections, tamper, line crossing,
  floodlight, night light, music, quick responses and the motor reads are
  answered by a camera paired with a hub.
- The battery models among C401, C402, C403, C410 and C425, the model a C420S2
  camera reports, and the port of the H500.
- For the Kasa IOT cameras: which Basic credentials a camera bound to an
  account accepts, the exact names of the identity members, the meaning of
  `a_type`, `c_opt`, `f_list`, `new_feature` and `mic_mac`, and whether an
  EC60 answers UDP 20002.
