# Camera hubs

This document covers the Tapo camera hubs, the H200 (Tapo Smart Hub) and
the H500 (Tapo Smart HomeBase), and the devices paired with them: battery cameras
(C420 and the other battery models a hub accepts), battery doorbells (D230)
and the sensors and buttons of the sub-GHz range (S200B, T110, T310, T315).
It describes what the hub itself exposes, how a paired camera or doorbell is
reached through the hub, the limits and refresh constraints this imposes,
the events, and how the integration models the hub and its children.

The camera dialect itself (identity, components, answer shapes, value
encodings) is described in [cameras/README.md](cameras/README.md); the sensor
hubs of the smart dialect (H100, KH100) are in [hubs.md](hubs.md) and their
children in [hub-children.md](hub-children.md). The H110 infrared gateway,
which shares the `SMART.TAPOHUB` family string, has nothing to do with
camera hubs and is documented in [ir-hubs.md](ir-hubs.md). The KH300, the
Kasa hub of the KC300 battery cameras, is not a Tapo camera hub: no family,
dialect or control channel is known for it, and it is Not supported (see
[cameras/README.md](cameras/README.md#related-kasa-devices-on-port-19443)).

## Models and identification

| Model | Name | Family | Transport | Firmware seen | Children | Status |
|---|---|---|---|---|---|---|
| H200 | Tapo Smart Hub | `SMART.TAPOHUB` | Camera dialect over HTTPS, TCP 443, secure password login (`encrypt_type` `["3"]`); TPAP on later firmware | 1.3.2, 1.3.6 (EU and US, hardware 1.0) | Battery cameras (C420), battery doorbells (D230), sub-GHz sensors and buttons (S200B, T110, T310, T315) | Supported |
| H500 | Tapo Smart HomeBase | `SMART.TAPOHUB` | Camera dialect over HTTPS, TCP 443, secure password login (`encrypt_type` `["3"]`) on the firmware seen; TPAP when announced | 1.3.18 (US), 1.3.20 (EU), hardware 1.0 | Battery cameras and doorbells, sub-GHz sensors, buttons and switches | Supported |

A camera hub reports the same family string as the sensor hubs
(`SMART.TAPOHUB`). What tells them apart is the transport announced at
discovery (`mgt_encrypt_schm`): a camera hub announces HTTPS
(`is_support_https` true) with the camera login (`encrypt_type` `["3"]`) or
TPAP, while a sensor hub announces KLAP or the older AES scheme over HTTP 80.
After login, the kind follows the camera dialect rule: a `device_type` that
ends with `HUB` is a hub.

The hub is mains powered and connects to the LAN by Ethernet or Wi-Fi. It
talks to its children over two radio links: a sub-GHz link (component
`subg`; the child list reports its signal as `subg_cam_rssi` and
`subg_hub_rssi`) and a private Wi-Fi network of its own, on which each
camera has an address (`ipaddr`). Unconfirmed: which link carries which
traffic; the battery cameras are believed to be woken over the sub-GHz link
and to send their video over the private Wi-Fi network. The hub records the
video of its cameras on its own SD card (`hubRecord`, `hubPlayback`), rings
for its doorbells, and sounds a siren.

## What the hub exposes

### Identity

`getDeviceInfo` (`{"device_info": {"name": ["basic_info"]}}`) answers the
common members of [cameras/README.md](cameras/README.md#identity-getdeviceinfo)
plus members of its own, and repeats the whole object under an `info`
sibling of `basic_info`:

```json
{
  "device_info": {
    "basic_info": {
      "device_type": "SMART.TAPOHUB",
      "device_model": "H200",
      "device_info": "H200 1.0",
      "device_name": "Hallway hub",
      "device_alias": "Hallway hub",
      "hw_version": "1.0",
      "sw_version": "1.3.6 Build 240829 Rel.71119n",
      "mac": "00-00-5E-00-53-20",
      "dev_id": "89ABCDEF0123456789ABCDEF0123456789ABCDEF",
      "oem_id": "00112233445566778899AABBCCDDEEFF",
      "hw_id": "FFEEDDCCBBAA99887766554433221100",
      "avatar": "hub_h200",
      "has_set_location_info": 0,
      "latitude": 0,
      "longitude": 0,
      "region": "EU",
      "product_name": "Tapo Smart Hub",
      "status": "configured",
      "bind_status": true,
      "child_num": 1,
      "need_sync_sha1_password": 0,
      "local_ip": "192.0.2.20"
    },
    "info": {"device_type": "SMART.TAPOHUB", "…": "same members as basic_info"}
  }
}
```

| Member | Type | Meaning |
|---|---|---|
| `product_name` | string | Commercial name, `Tapo Smart Hub` on the H200. |
| `status` | string | Setup state, `configured` once set up. |
| `bind_status` | boolean | Bound to a TP-Link account. |
| `child_num` | integer | Number of paired *cameras and doorbells*; the sensors and buttons are not counted. |
| `need_sync_sha1_password` | integer | Unconfirmed: believed to tell whether the hub waits for a password hash to hand to its children; its value after a password change would confirm it. |
| `local_ip` | string | Address of the hub on the LAN. |

The `info` sibling carries the same members; a client reads `basic_info`.

### Components

Components of an H200 on firmware 1.3.6:

| Component | Function |
|---|---|
| `childControl` | Child list and child relay (`getChildDeviceList`, `getChildDeviceComponentList`, `controlChild`) |
| `childInherit` | Unconfirmed: believed to let children inherit settings of the hub (time zone, account) |
| `childQuickSetup` | Pairing of new children |
| `subg` (version 2) | Sub-GHz radio |
| `siren` (version 2) | Siren of the hub |
| `ringLog` | History of doorbell rings |
| `hubRecord`, `hubPlayback` | Recording on the SD card of the hub, for its paired cameras and for the Wi-Fi cameras that store on it (see [Wi-Fi cameras stored on the hub](#wi-fi-cameras-stored-on-the-hub-getgeneraldevicelist)), and playback of those recordings. `hubRecord` is listed from firmware 1.3.2, `hubPlayback` from 1.3.6 |
| `sdCard` (version 2), `dataDownload`, `playback` (version 6) | SD card and download of recordings |
| `matter` | Matter support (setup code and payload). Unconfirmed: which children it bridges |
| `localSmart` | Unconfirmed: believed to run automations between children locally |
| `preWakeUp` | Unconfirmed: waking a child ahead of a request |
| `dateTime` | Date and time |
| `deviceLoad` | Unconfirmed: load of the hub (number of children it carries) |
| `supportRE` | Unconfirmed: believed to allow the hub to work through a range extender |
| `testSignal`, `testChildSignal` | Signal test of the hub and of a child |
| `generalCameraManage` | Wi-Fi cameras that use the hub as storage, listed by `getGeneralDeviceList` (see [Wi-Fi cameras stored on the hub](#wi-fi-cameras-stored-on-the-hub-getgeneraldevicelist)) |
| `led` | Status LED |
| `firmware` (version 2), `system` (version 4), `diagnose`, `account`, `deviceShare`, `iotCloud`, `quickSetup` | Common functions, as on cameras |

### Common reads the hub answers

The hub answers the common reads of the camera dialect with the shapes of
[cameras/README.md](cameras/README.md#answers-of-the-common-reads), with
these differences:

| Read | Answer of the hub |
|---|---|
| `getConnectionType` | `{"link_type": "ethernet"}` when wired: no Wi-Fi member at all. |
| `getDeviceIpAddress` | `{"network": {"wan": {"ipaddr": "192.0.2.20", "netmask": "255.255.255.0", "gateway": "192.0.2.1", "proto": "dhcp"}}}` |
| `getTimezone` | `{"system": {"basic": {"timezone": "UTC+01:00", "zone_id": "Europe/Paris"}}}`: no `timing_mode`. |
| `getClockStatus`, `getDstRule`, `getDiagnoseMode` | Same as a camera. |
| `getFirmwareUpdateStatus`, `getCloudConfig`, `getFirmwareAutoUpgradeConfig` | Same as a camera; `random_range` is an integer. |
| `getReboot` | Same as a camera. |
| `getLedStatus` | `{"led": {"config": {".name": "config", ".type": "led", "enabled": "on"}}}`: meta keys present. |
| `getAlertConfig` | `{}`: the hub has no alarm on detection. |
| `getUserID` | `{"user_id": 1}` (identifier of a playback client). |
| Detection, image, audio, video, motor reads | Not answered (the hub has no lens). |

### Storage

The SD card of the hub holds the recordings of its cameras.

```json
{"method": "getSdCardStatus", "params": {"harddisk_manage": {"table": ["hd_info"]}}}
```

Answer of a hub without card:

```json
{"harddisk_manage": {"hd_info": [{"hd_info_1": {"disk_name": "1", "status": "offline",
                                                "detect_status": "offline", "loop_record_status": "1"}}]}}
```

The hub reports four members only: the name and state of the card
(`disk_name`, `status`, `detect_status`) and `loop_record_status` (`"1"`
on a hub without card; see
[cameras/storage-and-recordings.md](cameras/storage-and-recordings.md#memory-card)
for its meaning); it does not report the sizes that a camera reports
(`total_space`, `free_space`…). Unconfirmed: an H200 with a card was seen
reporting its capacity as text with a space before the unit (`221.2 GB`,
where cameras write `221.2GB`); an answer with a card inserted would confirm
the members and their format. The integration reads sizes with a pattern
that does not accept the space (`_SIZE` in
`custom_components/tapo_kasa/sensor.py`), so such a size would give no
value.

Besides the recordings of its paired cameras, the card of an H200 on
firmware 1.6 or later holds those of the Wi-Fi cameras that store on it
(see [Wi-Fi cameras stored on the hub](#wi-fi-cameras-stored-on-the-hub-getgeneraldevicelist)).

Circular recording (overwrite the oldest recordings when the card is full)
is read with `getCircularRecordingConfig` and
`{"harddisk_manage": {"name": "harddisk"}}`, which answers
`{"harddisk_manage": {"harddisk": {"loop": "on"}}}`, and written with
`setCircularRecordingConfig` and
`{"harddisk_manage": {"harddisk": {"loop": "off"}}}` (or `"on"`), as on a
camera (see
[cameras/storage-and-recordings.md](cameras/storage-and-recordings.md#loop-recording)).

Formatting the card is `formatSdCard` with
`{"harddisk_manage": {"format_hd": "1"}}`; a hub without card refuses it with
`-52409`. Recording search and download are described in
[cameras/storage-and-recordings.md](cameras/storage-and-recordings.md).

### Siren

The siren reads of a hub take `{"siren": {}}` as parameters and answer flat:

| Read | Answer |
|---|---|
| `getSirenStatus` | `{"status": "off", "time_left": 0}`: whether the siren sounds, and the seconds left. |
| `getSirenConfig` | `{"siren_type": "Alarm 2", "volume": "4", "duration": 120}`: sound, volume (a number as text), duration in seconds (integer). Unconfirmed: a volume from 0 to 10 and a duration up to 6000 seconds, and what volume 0 does (mute, lowest level or refusal); a write of volume `"0"` followed by a siren start would confirm it. |
| `getSirenTypeList` | `{"siren_type_list": ["Doorbell Ring 1", …, "Doorbell Ring 10", "Phone Ring", "Alarm 1", "Alarm 2", "Alarm 3", "Alarm 4", "Dripping Tap", "Alarm 5", "Connection 1", "Connection 2"]}`: 19 sounds on the H200. |

| Write | Parameters |
|---|---|
| `setSirenStatus` | `{"siren": {"status": "on"}}` or `"off"`: sound or stop the siren. |
| `setSirenConfig` | `{"siren": {"siren_type": "Alarm 1"}}`, `{"siren": {"volume": "6"}}`, `{"siren": {"duration": 60}}`: one setting at a time, each value with the type it is read with. |

A sounding siren stops by itself once its duration has passed. Details of
alarms in [cameras/alarm.md](cameras/alarm.md).

### Chime functions

The hub rings for the doorbells paired with it, and its sound list holds
ten doorbell tones (`Doorbell Ring 1` to `Doorbell Ring 10`). When a paired
doorbell is pressed, the hub sends a ring announcement to UDP port 20005
(see [events](#events)) and keeps a ring history (`ringLog`). Unconfirmed:
the read of the ring history, and how the tone and volume the hub plays are
chosen per doorbell; the requests of the Tapo app would confirm them. The
D100C chime is a separate device, see [chimes.md](chimes.md).

### Matter

The H200 supports Matter (`matter` component). Its setup information is
read with `getMatterSetupInfo` and the parameters `{"matter": {}}`, which
answers flat:

```json
{"setup_code": "00000000000", "setup_payload": "MT:0000000000000000000"}
```

`setup_code` is the 11-digit manual pairing code, `setup_payload` the QR
code payload. Both are secrets that let anyone pair the hub with a Matter
controller: never log them nor expose them. The read may fail: an H200
capture lists the component without any answer to the read. Unconfirmed:
the error code of a hub that lists `matter` but is not provisioned; the
answer of such a hub would confirm it.

### H500

The H500 answers like the H200, with these differences (firmware 1.3.18 and
1.3.20, hardware 1.0):

| Aspect | H500 | H200 |
|---|---|---|
| Discovery | `encrypt_type` `["3"]`, `encrypt_info.sym_schm` `AES`, `mgt_encrypt_schm.is_support_https` true, `http_port` 443, `connect_type` `wired`; adds `sv` 1 and has no `firmware_version` | Same, with `firmware_version` and without `sv` |
| Identity | `product_name` `Smart HomeBase`, `avatar` `hub_h500`, `device_info` `H500 1.0`; adds `matter_controller_occupation` (`leader`), `matter_controller_leader_dev_id` (40 characters; an identifier, to be masked) and `subg_phyid` (short text) | `product_name` `Tapo Smart Hub`, `avatar` `hub_h200` |
| `child_num` | 2 and 6 seen | 0 and 1 seen |
| Child lists | Both lists answered with `start_index` 0 and `sum` 0, without the list member (1.3.20) or with an empty list (1.3.18), although `child_num` was not 0 | Complete lists |
| Categories it can pair | `getSupportChildDeviceCategory` (1.3.18): `ipcamera`, `subg.plugswitch`, `subg.trigger` | No answer known |
| Storage | Component `hardDisk` 1 instead of `sdCard` 2: a built-in disk, described by `getSdCardStatus` with the members of a camera card (see [cameras/storage-and-recordings.md](cameras/storage-and-recordings.md#memory-card)) | Four members (see [Storage](#storage)) |
| Siren | `getSirenConfig`: `duration` an integer (300 seen), `siren_type` one of the same 19 sounds, `volume` a number written as text (`"6"`) | Same shapes |
| Firmware | `getFirmwareAutoUpgradeConfig`: `auto_upgrade.common` with `enabled` `on`, `random_range` an integer (30 or 120), `time` as `HH:MM`; `getFirmwareUpdateStatus`: `cloud_config.upgrade_status` with `state` `normal` and `lastUpgradingSuccess` a boolean | Same |
| Other reads answered | `getAlertConfig` (`{}`), `getCircularRecordingConfig` (`harddisk_manage.harddisk.loop` `on`), `getConnectionType` (`link_type` `ethernet`), `getLedStatus`, `getMediaEncrypt`, `getMatterSetupInfo`, `getTimezone`, `getClockStatus`; on 1.3.20 also `getConnectStatus` and `scanApList` | Same family of reads |
| Components | Adds `AIEnhance`, `aovStorage`, `audioSourceCapability`, `chime` 2, `eventCenter` 2, `faceDetection`, `faceTracking`, `hardDisk`, `matterControl`, `migrate`, `mirrorscreen`, `multiLensCamMgmt`, `playbackDelete`, `recordDownload` 2, `setDetailLanguage`, `snapshot` 2, `tssDeviceManage`, `usbsharemanage`, `usrDefAudio`, and `support_presence_sensor` on 1.3.20; `hubRecord` and `localSmart` at version 2; no `sdCard` | See [Components](#components) |

The empty child lists matter most: an H500 that has cameras may answer as
if it had none, so neither an answer without the list member nor an empty
list proves that a camera hub has no children. Unconfirmed: whether such a
hub still relays requests to its children by `device_id`, and whether its
child list names cameras `camera` or `ipcamera` when it does list them; a
relayed read sent to such a hub, and a complete child list of an H500,
would confirm them.

Integration (version 0.0.1): a page without the list member counts as an
empty page (`TapoKasaProtocol._async_pages` in
`custom_components/tapo_kasa/client/protocol.py`), so both shapes give an
empty child list and the H500 gets no camera device. On a hub that had
cameras, the next refresh reloads the entry ("its paired cameras changed",
`custom_components/tapo_kasa/coordinator.py`) and the setup then removes the
registry devices of the cameras (`_async_register_devices` in
`custom_components/tapo_kasa/__init__.py`). `_camera_children` in
`custom_components/tapo_kasa/client/device.py` keeps only entries of
category `camera`, so entries listed as `ipcamera` would also be dropped.

## Paired devices

### Child list: `getChildDeviceList`

```json
{"method": "getChildDeviceList", "params": {"childControl": {"start_index": 0}}}
```

Flat answer, paged:

```json
{
  "start_index": 0,
  "sum": 2,
  "child_device_list": [
    {"device_id": "0123456789ABCDEF0123456789ABCDEF01234567", "category": "camera", "…": "…"},
    {"device_id": "FEDCBA9876543210FEDCBA9876543210FEDCBA98", "category": "subg.trigger.temp-hmdt-sensor", "…": "…"}
  ]
}
```

- `start_index` is the index of the first entry of the page, `sum` the total
  number of children. A page holds up to 10 entries; the next page is asked
  with `start_index` set to the number of entries read so far. A firmware
  that ignores `start_index` answers the first page again: a page whose
  `start_index` is not the one asked ends the list.
- Cameras and doorbells, sensors and buttons all appear in the same list,
  with two different member sets. `category` tells them apart: `camera` for
  cameras and doorbells (a doorbell has `device_type`
  `SMART.TAPODOORBELL`), a dotted sub-GHz category for the others (for
  example `subg.trigger.temp-hmdt-sensor` for a T315).
- On firmware 1.6 and later, Wi-Fi cameras that only use the hub as storage
  are listed by another read, `getGeneralDeviceList` (see
  [Wi-Fi cameras stored on the hub](#wi-fi-cameras-stored-on-the-hub-getgeneraldevicelist)),
  not by this one.
- A list that ends before `sum` (an empty page, a page whose `start_index`
  is not the one asked, or a client's page cap) is incomplete, not shorter:
  the children beyond it are unknown, not gone. Unconfirmed: the hub of a
  C400 version 2 kit reported `child_num` 2 with an empty child list, and an
  H200 on firmware 1.7.7 answered both lists empty while two C420 were
  paired; the same reads repeated on those hubs would show whether the
  lists come back.
- While a child is being paired, a page can come without its
  `child_device_list` member. Unconfirmed: how long this lasts.

Members of a camera or doorbell entry (placeholder values):

```json
{
  "device_id": "0123456789ABCDEF0123456789ABCDEF01234567",
  "parent_device_id": "89ABCDEF0123456789ABCDEF0123456789ABCDEF",
  "category": "camera",
  "device_type": "SMART.IPCAMERA",
  "device_model": "C420",
  "device_name": "C420 1.0",
  "alias": "Garden camera",
  "dev_name": "Tapo Smart Wire-Free Camera",
  "avatar": "camera c420",
  "hw_ver": "1.0",
  "sw_ver": "1.2.9 Build 20250310 rel.48211",
  "hw_id": "00112233445566778899AABBCCDDEEFF",
  "oem_id": "FFEEDDCCBBAA99887766554433221100",
  "mac": "00:00:5E:00:53:42",
  "ext_addr": "0000000000000001",
  "short_addr": 0,
  "ipaddr": "192.0.2.41",
  "region": "EU",
  "status": "configured",
  "online": true,
  "updating": false,
  "firmware_status": "OK",
  "led_status": "on",
  "power": "BATTERY",
  "battery_percent": 64,
  "battery_charging": "NO",
  "battery_installed": 1,
  "battery_temperature": 12,
  "battery_voltage": 3985,
  "low_battery": false,
  "power_save_mode": "off",
  "power_save_status": "off",
  "anti_theft_status": 0,
  "rssi": -52,
  "subg_cam_rssi": 0,
  "subg_hub_rssi": 0,
  "uptime": 912345,
  "cam_uptime": 4310,
  "system_time": 1766239255,
  "onboarding_timestamp": 1751200000
}
```

| Member | Type | Meaning |
|---|---|---|
| `device_id` | string, 40 hex digits | Identifier of the child; the `dev_id` it reports itself, and the id the relay takes. |
| `parent_device_id` | string | `dev_id` of the hub. |
| `category` | string | `camera` for cameras and doorbells. |
| `device_type` | string | `SMART.IPCAMERA` or `SMART.TAPODOORBELL`. |
| `device_model` | string | Model. |
| `device_name` | string | Model and hardware version. |
| `alias` | string | Name given in the Tapo app, in clear text. |
| `dev_name` | string | Commercial name of the product, such as `Tapo Smart Wire-Free Camera`. |
| `avatar` | string | Icon chosen in the app. |
| `hw_ver`, `sw_ver` | string | Hardware and firmware versions (named `hw_version` and `sw_version` in the child's own identity). |
| `hw_id`, `oem_id` | string | As on a camera. |
| `mac` | string | MAC address, upper case with *colons* (the camera's own identity uses dashes). |
| `ext_addr`, `short_addr` | string, integer | Unconfirmed: believed to be the address of the child on the sub-GHz link. |
| `ipaddr` | string | Address of the child on the private Wi-Fi network of the hub. This network is internal to the hub (a private range such as 172.16.0.0/12); the address is not reachable from the LAN. Shown here as a placeholder. |
| `region` | string | Market region. |
| `status` | string | `configured` once paired. |
| `online` | boolean | Whether the hub currently reaches the child. |
| `updating` | boolean | A firmware update is under way. |
| `firmware_status` | string | `OK` when idle. |
| `led_status` | string | Status LED, `on` or `off`. |
| `power` | string | `BATTERY`. |
| `battery_percent` | integer | Battery level, percent. |
| `battery_charging` | string | `NO` or a charging state. |
| `battery_installed` | integer | `1` when a battery is in place. |
| `battery_temperature` | integer | Battery temperature, °C. |
| `battery_voltage` | integer | Battery voltage, mV. |
| `low_battery` | boolean | Battery low. |
| `power_save_mode`, `power_save_status` | string | Power saving set and in effect. |
| `anti_theft_status` | integer | Anti-theft alarm state. |
| `rssi` | integer | Wi-Fi signal of the child on the hub network, dBm. |
| `subg_cam_rssi`, `subg_hub_rssi` | integer | Sub-GHz signal as received by the camera and by the hub; `0` when not measured. |
| `uptime`, `cam_uptime` | integer | Seconds since the hub link and since the camera started. Unconfirmed: which is which. |
| `system_time` | integer | Unix time of the child clock. |
| `onboarding_timestamp` | integer | Unix time of the pairing. |

A sensor or button entry uses the smart dialect members instead:
`type` (for example `SMART.TAPOSENSOR`), `model`, `nickname`
(Base64), `fw_ver`, `mac` without separators, `specs` (region), `region` (an
IANA zone name), `status` (`online` or `offline`), `rssi`, `signal_level`,
battery and measurement members. They are described in
[hub-children.md](hub-children.md).

### Child components: `getChildDeviceComponentList`

```json
{"method": "getChildDeviceComponentList", "params": {"childControl": {"start_index": 0}}}
```

Flat answer, paged like the child list:

```json
{
  "start_index": 0,
  "child_component_list": [
    {"device_id": "0123456789ABCDEF0123456789ABCDEF01234567",
     "component_list": [{"name": "battery", "version": 3}, {"name": "batCamSystem", "version": 1}]},
    {"device_id": "FEDCBA9876543210FEDCBA9876543210FEDCBA98",
     "component_list": [{"id": "device", "ver_code": 2}, {"id": "temperature", "ver_code": 1}]}
  ]
}
```

A camera child lists its components as `name` and `version`, like
`getAppComponentList`; a sensor child lists them as `id` and `ver_code`, like
the smart dialect. Some firmware now and then answers without the
`child_component_list` member at all.

Components found only on cameras paired with a hub: `batCamSystem`,
`batCamOsd`, `batCamP2p`, `batCamRelay`, `batCamPreRelay`, `batCamNodeRelay`,
`batCamRtsp`, `batCamStatistics`. A paired camera also lists `battery` and
`wakeUp`, and the feature components of a camera
(`detection`, `personDetection`, `lensMask`, `whiteLamp`, `nightVisionMode`,
`audio`, `video`, `record`, `playback`…). Unconfirmed: the role of each
`batCam…` component; none of them maps to a read known so far.

### Wi-Fi cameras stored on the hub: `getGeneralDeviceList`

From firmware 1.6, an H200 can keep the recordings of mains-powered Wi-Fi
cameras (a C210 and a C410 were seen) on its card. Such a camera stays on the
LAN with its own address and is reached directly; it is not a child of the
hub and does not appear in `getChildDeviceList`. The hub lists these cameras
with a read of its own (component `generalCameraManage`):

```json
{"method": "getGeneralDeviceList", "params": {"general_camera_manage": {"paired_general_device_list": {}}}}
```

```json
{
  "general_camera_manage": {
    "paired_general_device_list": [
      {"device_id": "0123456789ABCDEF0123456789ABCDEF01234567",
       "parent_device_id": "89ABCDEF0123456789ABCDEF0123456789ABCDEF",
       "device_model": "C210", "alias": "Porch camera", "ai_camera_support": 1,
       "…": "…"}
    ],
    "current_bound": 1,
    "max_bound": 4,
    "cur_24h_record_dev": 0,
    "max_24h_record_dev": 4
  }
}
```

| Member | Meaning |
|---|---|
| `paired_general_device_list[].device_id` | Identifier of the camera, the `child_device_id` of the recording searches. |
| `paired_general_device_list[].parent_device_id` | `dev_id` of the hub. |
| `paired_general_device_list[].alias`, `device_model`, `device_type`, `category`, `mac` | Name, model, family, category and MAC address of the camera. |
| `paired_general_device_list[].ai_camera_support` | Bit mask of the smart detections the camera offers: 1 person, 2 pet, 4 vehicle, 8 face. |
| `paired_general_device_list[].hub_storage_enabled` | Whether the camera records on the hub. |
| `paired_general_device_list[].plan_24h_record` | Whether the camera records continuously on the hub. |
| `paired_general_device_list[].network_mode`, `backup_wifi`, `wifi_backup_enabled` | Unconfirmed: believed to describe how the camera reaches the hub and a backup Wi-Fi link through it. |
| `current_bound`, `max_bound` | Cameras bound to the hub storage, and their maximum (4). |
| `cur_24h_record_dev`, `max_24h_record_dev` | Cameras recording continuously on the hub, and their maximum (4). |

- An H200 on firmware 1.6.5 leaves the list member out when no camera is
  bound: an answer without it is an empty list, not an error.
- A camera listed here and absent from `getChildDeviceList` (or the
  reverse) is not gone: each read lists its own kind of camera.
- The recordings are searched through the hub with `child_device_id`, by
  pages of 100 (see
  [cameras/storage-and-recordings.md](cameras/storage-and-recordings.md#wi-fi-cameras-stored-on-an-h200)),
  and downloaded from the media service of the hub (see
  [media.md](../protocols/media.md#recordings-stored-on-a-camera-hub)).
- The cameras that can store on a hub list the `hubManage` component
  (C101, C210, C325WB, C460, TD21).
- Unconfirmed: the types of the members other than `ai_camera_support` and
  the four counters, whether the read exists on an H200 below 1.6 and on an
  H500, and whether a camera of each list can also appear in the other; the
  answer of a hub with cameras bound, on each of those firmware, would
  confirm them.

Integration (version 0.0.1): the read is never sent; a Wi-Fi camera that
stores on a hub is set up as a camera of its own, reached directly, and the
recordings the hub keeps for it are not offered (**Not implemented**).

### Pairing and unpairing

| Method | Parameters | Purpose |
|---|---|---|
| `getSupportChildDeviceCategory` | `{"childControl": {}}` | Categories of children the hub accepts: `device_category_list`, a list of `{"category"}`. An H500 (1.3.18) answered `ipcamera`, `subg.plugswitch` and `subg.trigger`, where the smart hubs answer `subg.trv`, `subg.trigger` and `subg.plugswitch`. |
| `startScanChildDevice` | `{"childControl": {"category": [<categories>]}}` | Start looking for children in pairing mode. |
| `getScanChildDeviceList` | `{"childControl": {"category": [<categories>]}}` | Children found by the scan, polled until the scan ends. |
| `addScanChildDeviceList` | `{"childControl": {"child_device_list": [<entries found>]}}` | Pair the children found. |
| `removeChildDeviceList` | `{"childControl": {"child_device_list": [{"device_id": "<child id>"}]}}` | Unpair children. |

Unconfirmed, as none of these exchanges was captured on a camera hub: the
categories the scan requests expect (those of
`getSupportChildDeviceCategory` as answered, or with `ipcamera` rewritten
`camera`), and the answer of the scan, believed to be
`{"child_device_list": [{"device_id": "<40 hex digits>", "category": "camera", "device_model": "C420", "name": "<Base64>"}], "scan_wait_time": 55, "scan_status": "scanning"}`,
where `scan_wait_time` would be the seconds the hub keeps scanning and an
empty list would mean that nothing in pairing mode was found; the requests
of the Tapo app during a pairing would confirm them. The smart-dialect pairing of the same accessories is in
[hubs.md](hubs.md#pairing-and-unpairing).

### Limits

- Child lists are paged by 10.
- `child_num` in the identity counts cameras and doorbells only.
- The child component list may be missing from an answer; the child list
  may come without its list member while a child is being paired, and an
  H500 answered both lists without children while `child_num` was 2 or 6
  (see [H500](#h500)).
- A hub accepts new media sessions slowly, and serves the media of its
  children one session at a time per client. Unconfirmed: two to four
  recordings opened in a row were seen to lock the media service of an
  H200 for minutes, and a pause of about 3 seconds between sessions to
  avoid it.
- An H200 stores the recordings of at most 4 Wi-Fi cameras (`max_bound`),
  4 of them recording continuously (`max_24h_record_dev`).
- Unconfirmed: the maximum number of children of each kind; the product
  documentation states it per model.

## Reaching a paired camera or doorbell

### Child relay

A request for a child travels inside a request to the hub. The hub takes a
`multipleRequest` batch whose single entry is `controlChild`:

```json
{
  "method": "multipleRequest",
  "params": {
    "requests": [
      {
        "method": "controlChild",
        "params": {
          "childControl": {
            "device_id": "0123456789ABCDEF0123456789ABCDEF01234567",
            "request_data": {
              "method": "multipleRequest",
              "params": {"requests": [
                {"method": "getDeviceInfo", "params": {"device_info": {"name": ["basic_info"]}}},
                {"method": "getLensMaskConfig", "params": {"lens_mask": {"name": ["lens_mask_info"]}}}
              ]}
            }
          }
        }
      }
    ]
  }
}
```

The answer of the child sits in `result.responses[0].result.response_data`:

```json
{
  "error_code": 0,
  "result": {"responses": [{
    "method": "controlChild",
    "error_code": 0,
    "result": {"response_data": {
      "error_code": 0,
      "result": {"responses": [
        {"method": "getDeviceInfo", "result": {"device_info": {"basic_info": {"…": "…"}}}, "error_code": 0},
        {"method": "getLensMaskConfig", "result": {"lens_mask": {"lens_mask_info": {"enabled": "off"}}}, "error_code": 0}
      ]}
    }}
  }]}
}
```

- `device_id` is the 40-digit identifier of the child list.
- `request_data` is any request the child takes: a single method, a batch,
  or a native verb (`get`, `set`, `do`). A relayed request always carries a
  `params` member, `null` when it has none.
- Errors come at three levels: the hub's own `error_code` (session, login),
  the `error_code` of the `controlChild` entry (the hub could not relay, for
  example because the child is out of reach), and the codes inside
  `response_data` (the child refused a method). A relay failure is the
  failure of every method it carried; it says nothing about the session with
  the hub. Unconfirmed: the code the hub answers for a child out of reach.
- Unconfirmed: when an H200 refuses to relay, the `result` of the
  `controlChild` entry carries `err_code` in place of `response_data`
  (`-50021` for a child model the hub does not relay); a relayed request to
  an unsupported child would confirm it. The integration does not read
  `err_code`: such an answer counts as a child answer without any code
  (`TapoKasaProtocol._async_relay` in
  `custom_components/tapo_kasa/client/protocol.py`).
- The relay of the smart dialect (`control_child`) is not a method of a
  camera hub. Unconfirmed: an H200 refuses it with `-40106` (method not
  supported); the answer to such a request would confirm the code.
- Relayed requests share the session of the hub: they are not stamped with
  their own request time or terminal identifier.

The general rules of relays are in [requests.md](../protocols/requests.md).

### Identifiers and addresses of a child

| Identifier | Where | Use |
|---|---|---|
| `device_id` (40 hex digits) | Child list, `dev_id` of the child identity | Relay (`controlChild`), media service (`deviceId`) |
| `parent_device_id` | Child list and child identity | `dev_id` of the hub |
| `mac` | Child list (colons), child identity (dashes) | Display only; the child is not reachable at an address of its own |
| `ipaddr` | Child list | Address on the private network of the hub; not reachable from the LAN |

A paired camera has no address on the LAN: every request goes to the hub.

### What a child answers through the hub

The identity of a paired camera (`getDeviceInfo` relayed) adds the members of
its parent link to the members of a camera:

```json
{"device_info": {"basic_info": {
  "device_type": "SMART.IPCAMERA", "device_model": "C420", "device_name": "C420 1.0",
  "device_alias": "Garden camera", "hw_version": "1.0", "sw_version": "1.2.9 Build 20250310 rel.48211",
  "mac": "00-00-5E-00-53-42", "dev_id": "0123456789ABCDEF0123456789ABCDEF01234567",
  "parent_device_id": "89ABCDEF0123456789ABCDEF0123456789ABCDEF", "parent_link_type": "ethernet",
  "status": "configured", "online": true, "updating": false, "firmware_status": "OK",
  "camera_switch": "on", "led_status": "on", "resolution": "2560*1440", "rssi": -52,
  "system_time": 1766239255, "last_activity_timestamp": 1766239201, "anti_theft_status": 0,
  "power": "BATTERY", "battery_percent": 64, "battery_charging": "NO",
  "battery_overheated": false, "low_battery": false, "power_save_mode": "off"
}}}
```

`parent_link_type` is how the hub reaches the LAN; `rssi` the signal of the
child on the hub network (dBm); `camera_switch` whether the camera is on;
`resolution` its video resolution; `last_activity_timestamp` the Unix time of
its last event. Unconfirmed: the meaning of `a_type` and `c_opt`, which some
children also report.

What is available through the hub and what is not:

| Area | Through the hub | Notes |
|---|---|---|
| Identity, components | Yes | Components come from the hub's component list, not from a relayed `getAppComponentList`. |
| Time zone, clock | Yes | Same shapes as a camera. |
| Firmware state and offer | Yes | Unconfirmed: that a paired camera installs firmware on a relayed `do` request. |
| LED, privacy mode, notifications, record plan, audio, video | Yes | Same shapes as a camera. |
| Detections (motion, person, vehicle, pet) | Yes | The motion detection switch is written with its sensitivity in the same request. |
| Image settings (flip, night vision, light frequency, lens distortion correction, spotlight) | Yes, one field per read | Each image read answers only the field it is named after: `getRotationStatus` → `{"image": {"switch": {"flip_type": "off"}}}`, `getNightVisionModeConfig` → `{"image": {"switch": {"night_vision_mode": "wtl_night_vision"}}}`, `getLdc` → `{"image": {"switch": {"ldc": "off"}}}`, `getLightFrequencyInfo` → `{"image": {"common": {"light_freq_mode": "50"}}}`, `getWhitelampConfig` → `{"image": {"switch": {"wtl_force_time": "300", "wtl_intensity_level": "5"}}}`. |
| Alarm | Yes, flat | `getAlarmConfig` `{"msg_alarm": {}}` → `{"enabled": "off", "alarm_mode": ["siren", "light"], "light_type": "0", "siren_type": "Alarm 1", "siren_duration": 30, "siren_volume": "5"}`; `getSirenStatus` → `{"status": "off", "time_left": 0}`; `getSirenTypeList`, `getLightTypeList` flat lists. Unconfirmed: a C420 refused an alarm write that used the mode `sound` (code 66507), where it reports its modes as `siren` and `light`. |
| Last alarm | Yes | `getLastAlarmInfo` with `{"system": {"name": ["last_alarm_info"]}}`. |
| SD card state | Yes | Unconfirmed: whether it describes the camera's own card or the hub's. |
| Recordings | Yes | Searched by Unix times only (not by date); see [cameras/storage-and-recordings.md](cameras/storage-and-recordings.md). Unconfirmed: whether the recordings sit on the hub's card or the camera's. |
| Stills, live view, recordings, speaker | Yes, through the media service of the hub | The hub's media port (8800) with `deviceId` in the request line; see [media](#media-of-a-child). |
| Connection (`getConnectionType`), IP address, daylight saving rule, diagnose mode, automatic firmware upgrade, scheduled reboot | No | The child does not answer them; its signal is in its identity. |
| `getAlertConfig`, tamper detection | No | The flat alarm read stands in. |
| Restart, SD card format | Not through the relay | Unconfirmed: whether a paired camera accepts `rebootDevice` relayed. |
| RTSP, ONVIF | No | A paired camera has neither; it has no LAN address. |

### Media of a child

The hub serves the media of its children on its own media port (TCP 8800),
with the protocol of the media service of a camera
([media.md](../protocols/media.md)) and these differences:

- The request line names the child and the kind of stream:
  `POST /stream?deviceId=<child device_id>&playerId=<client id>&type=<kind> HTTP/1.1`,
  where `type` is `sdvod` for stills and recordings (with an empty
  `start_time`) and `video` for the live view and the speaker.
- The header `X-Client-UUID` carries the same client identifier.
- The login is the digest login of the media service, with the TP-Link
  account of the hub.
- A connection is bound to the kind of stream of its first request.

An H200 on firmware 1.7.5 serves the recordings on its card with a newer
request shape: `type=download`, `media_type=0`, a digest login with
SHA-256 over the whole request target, and a `download` control part
naming the camera by `dev_id`; see
[media.md](../protocols/media.md#recordings-stored-on-a-camera-hub). The
integration sends the shape above to every hub (`_query` and
`_authorization` of `TapoKasaMediaSession` in
`custom_components/tapo_kasa/client/media.py`).

Unconfirmed: on an H200 with firmware 1.7.7, the media session of a paired
C420 connects but no byte arrives (live view and stills), or stills time
out, and a recording opened with `download` sends nothing while one opened
with `playback` streams at real-time speed; captures on that firmware would
confirm both.

## Refresh constraints of children

- A paired camera sleeps like any battery camera. A relayed request wakes
  it, which costs battery and takes time: a child
  should be read at the pace of a battery camera (every 10 minutes at most),
  while the hub itself is read every 30 seconds.
- The hub tells at each of its refreshes which children it reaches
  (`online` of the child list). A child the hub reports offline will not
  answer a relay; a client avoids sending it writes.
- Requests to the hub and to its children share one session and one
  connection: they must not interleave, and a slow relay to a sleeping child
  delays the reads of the hub.
- Child lists are paged by 10; a hub with many children costs one request
  per page.
- Media sessions to children go through the hub, which accepts new sessions
  slowly; stills of a child wake it like any request.
- The hub refuses the same request received twice within one second
  (−40109): identical reads must be at least one second apart.
- Unconfirmed: an H200 on firmware 1.7.5 closes idle HTTP keep-alive
  connections from its side, so a request sent on a pooled connection fails
  before it reaches the hub; a capture of a request after an idle period
  would confirm it. The integration sends a request that failed on a broken
  connection again at once on the same session (`TapoKasaProtocol._async_run`
  in `custom_components/tapo_kasa/client/protocol.py`).

## Events

- **No ONVIF.** Neither the hub nor its children serve ONVIF, so no
  detection is pushed. Unconfirmed: a connection to port 2020 of an H200 is
  not refused but times out, so a client that waits on it (when it stops,
  for example) hangs; a connection attempt would confirm it. The integration
  opens no ONVIF session to a hub or its children.
- **Last alarm.** The detections of a paired camera are only known from its
  `getLastAlarmInfo` at each refresh, from `last_activity_timestamp` in
  its identity, and from the detection list of its recordings
  (`searchDetectionList`, see
  [events.md](../protocols/events.md#detection-list-of-the-memory-card)).
  Unconfirmed: that the detection list answers through the hub; a relayed
  search would confirm it.
- **Rings.** When a paired doorbell is pressed, the hub sends a datagram to
  UDP port 20005 (see [events.md](../protocols/events.md)). The datagram tells
  that one of the hub's doorbells rang, not which one: with a single doorbell
  the ring is that doorbell's; with several, each doorbell's last alarm tells
  which one rang. Some battery doorbells do not record the ring in their
  last alarm. The hub also keeps the rings in its ring history (`ringLog`).
- **Siren.** The siren state is polled (`getSirenStatus`); a siren started
  from the Tapo app or by an automation of the hub shows at the next read.

## How the integration models a camera hub

This section describes version 0.0.1 of the integration.

### One entry for the hub and its cameras

A config entry stands for the hub, reached directly, together with the
cameras and doorbells paired with it. The hub is identified like a camera
(`async_probe` in `custom_components/tapo_kasa/client/probe.py`: HTTPS with
the AES or TPAP scheme means the camera dialect) and connected by
`async_connect` (`custom_components/tapo_kasa/client/device.py`), whose
negotiation batch includes `getChildDeviceList` and
`getChildDeviceComponentList`. For a device of the `hub` kind it then builds
one `TapoKasaDevice` per child:

- A child is kept when its entry has `category` `camera` and an entry in the
  child component list (`_camera_children`). When the hub gave no component
  list at all, the children already known stand in for it.
- Its `TapoKasaDeviceInfo` comes from the child list entry (`alias`,
  `device_model`, `hw_ver`, `sw_ver`, `mac`), its components from its entry
  of the component list (`name` and `version`), its `parent_id` is the
  hub's identifier, and its `online` flag is the `online` member of the
  entry.
- A child shares the request layer (session and connection) of the hub, and
  every request it sends is relayed (`controlChild`) with its `device_id`.
- Sensors and buttons paired with an H200 (other categories) get no device
  and no entity.

The list of children is fixed when the hub is connected. At each refresh of
the hub, the child lists are read again (all pages when `sum` exceeds the
first page), and:

- each child's `online` flag is set from its entry (`online` not `false`), or
  to false when the hub no longer lists it; a list that ends before `sum`
  (empty page, `start_index` mismatch, page cap) is read as far as it got
  and taken as complete, so the children beyond it count as no longer
  listed;
- when the identifiers of the listed cameras differ from the known ones, the
  entry is reloaded ("its paired cameras changed"), which connects the hub
  again and creates or removes the child devices. A failed read of the child
  list is never taken for an empty hub (`child_ids` in
  `custom_components/tapo_kasa/client/catalog.py` returns `None`).

### Reads of the hub and of its children

The reads come from `CAMERA_QUERIES` and are filtered per device by kind,
component and attachment:

| Device | Reads |
|---|---|
| Hub | Identity, components, connection, IP address, time zone, clock, daylight saving rule, diagnose mode, firmware state, firmware offer, automatic upgrade, scheduled reboot, LED, SD card, siren status, siren configuration, siren sounds, child list, child components |
| Paired camera or doorbell | Identity, lenses, time zone, clock, firmware state and offer, LED, SD card, privacy mode, privacy zones, notifications, detections, image reads (each through the method that owns its field), alarm reads (the flat `getAlarmConfig` first), last alarm, audio, video, record plan, and the motor and extra reads its components allow |

The reads the catalogue sends only to a device reached directly
(connection, IP address, daylight saving rule, diagnose mode, automatic
upgrade, scheduled reboot, the older alarm read, the child lists) are never
relayed. The child component list only serves to select the children and is
not kept in the snapshot.

### Coordinators

The hub and each child have their own `TapoKasaCoordinator`
(`custom_components/tapo_kasa/coordinator.py`):

- The hub is read every 30 seconds (`UPDATE_INTERVAL`); a battery powered
  child every 600 seconds (`BATTERY_UPDATE_INTERVAL`).
- At setup, the hub is read first and must answer; the children are then
  read one after the other (they share the connection), and a child that
  does not answer does not hold the setup back (its `ConfigEntryNotReady` is
  suppressed in `async_setup_entry` of `custom_components/tapo_kasa/__init__.py`).
  Until it answers, its coordinator publishes the identity learned from the
  child list, so the device exists and gets its entities later.
- The coordinator of a child follows the one of the hub
  (`_async_follow_hub`): as soon as the hub reports the child out of reach
  or back, or stops or starts answering, the child's entities change
  availability, without waiting for the child's own slow refresh.

### Device registry

`_async_register_devices` (`custom_components/tapo_kasa/__init__.py`)
registers the hub first, then each child, with `build_device_info`:

| Registry field | Hub | Paired camera or doorbell |
|---|---|---|
| Identifiers | `(tapo_kasa, <entry id>)` | `(tapo_kasa, <entry id>_<child device id>)` |
| Connections | MAC address of the hub | MAC address of the child |
| Manufacturer | `TP-Link` | `TP-Link` |
| Model | `H200` or `H500` | `device_model` of the child |
| Name | `device_alias` of the hub | `alias` of the child entry, then `device_alias` of its identity |
| Hardware and software versions | of the hub | of the child |
| Via device | none | the hub |

Devices the entry no longer has are removed from the registry; a device of
an unloaded entry can be removed by hand (`async_remove_config_entry_device`).

### Availability

| Device | Available when |
|---|---|
| Hub | Its last refresh succeeded. |
| Paired camera or doorbell | Its last refresh succeeded, the hub's last refresh succeeded, and the hub lists it `online`. |
| An entity of either | The above, and its value is present in the latest snapshot. |

A write to a child the hub reports out of reach is refused without any
traffic (`TapoKasaChildOfflineError`, raised by `TapoKasaDevice` for any
method that does not start with `get`).

### Entities

| Device | Entities |
|---|---|
| Hub | Siren (`siren`); siren sound (`select`); siren volume and duration (`number`); LED and diagnose mode (`switch`); scheduled reboot time and time zone (`select`, time zone disabled by default); restart and SD card format (`button`, format disabled by default and available only with a card); link type, Wi-Fi signal and network name when on Wi-Fi, SD card state, last automatic reboot (`sensor`); firmware (`update`) |
| Paired camera | Still camera (`camera`, no stream); battery, signal strength, last alert, SD card sensors when answered (`sensor`); privacy mode, LED, notifications, detections, flip, lens distortion correction, recording and audio switches (`switch`); sensitivities, night vision, light frequency, spotlight and alarm settings (`select`, `number`); spotlight (`light`); alarm (`siren`); speaker (`media_player`); firmware (`update`); each when its read answers |
| Paired doorbell | The entities of a paired camera, plus the doorbell ring (`event`) |

Not created for a hub or its children: RTSP streams, ONVIF detection
sensors and the clock button (they need ONVIF, which these devices lack);
restart and SD card format for a child (they are offered on the hub only).

The recordings of the children are offered in the media browser, the hub
listing its cameras, each with its days (`custom_components/tapo_kasa/media_source.py`).
Stills, recordings and the speaker of a child go through the media service
of the hub with the child's `device_id` (`TapoKasaMediaSession` in
`custom_components/tapo_kasa/client/media.py`).

### Rings

The entry setup registers the hub with the ring listener when it has
doorbells (`custom_components/tapo_kasa/rings.py`). A ring announcement from
the hub is handed to its only doorbell at once; with several doorbells, each
is read at once and the ring is fired on the one whose last alarm reports
it. A doorbell that does not record its rings in its last alarm loses the
rings it announces through a hub it shares with another doorbell
(`custom_components/tapo_kasa/event.py`).

### Status

| Device type or feature | Status |
|---|---|
| H200 | Supported |
| H500 | Supported: identified and driven like the H200; an H500 that answers its child lists without children gets no camera device (see [H500](#h500)) |
| Cameras and doorbells paired with a camera hub | Supported |
| Sensors and buttons paired with an H200 | Not supported: no device, no entity |
| Hub identity, connection, firmware, LED, diagnose mode, time zone, scheduled reboot, restart | Implemented |
| Siren of the hub (state, sound, volume, duration) | Partially implemented: the siren entity only turns on and off (no sound, volume or duration given at start, `custom_components/tapo_kasa/siren.py`), and the volume number runs from 1 to 10, so a volume of 0 cannot be written (`custom_components/tapo_kasa/number.py`) |
| SD card of the hub (state, format) | Implemented |
| Circular recording of the hub | Not implemented |
| Matter setup information | Not implemented |
| Ring history (`ringLog`) | Not implemented |
| Pairing and unpairing of children | Not implemented: done in the Tapo app |
| Wi-Fi cameras using the hub as storage (`getGeneralDeviceList`), and the recordings the hub keeps for them | Not implemented |
| Newer media request shape of hub firmware 1.7.5 (`type=download`, SHA-256 digest) | Not implemented |
| Child list, paging, children added or removed | Partially implemented: a change reloads the entry. A list that ends before `sum` (an empty page, a `start_index` mismatch, or the 50-page cap `_MAX_PAGES` of `TapoKasaProtocol._async_pages` in `custom_components/tapo_kasa/client/protocol.py`) is taken as complete: the children beyond it go offline at once (`online` from `reachable.get` in `custom_components/tapo_kasa/client/device.py`), the entry reloads and the setup removes their registry devices. A list answered without its list member counts as a hub without cameras, with the same result |
| Relay refusal carried as `err_code` | Not implemented: read as a child answer without code |
| Availability of children following the hub | Implemented |
| Settings, detections, alarm, spotlight, speaker and firmware of children | Implemented, when the child answers the read |
| Stills of children | Implemented |
| Live view of children | Not implemented: the media session supports it (`async_live`), but no entity uses it |
| Recordings of children | Implemented |
| Battery level of children | Implemented |
| Battery details of children (temperature, voltage, charging, low battery, power saving) and sub-GHz signal | Not implemented |
| Ring announcements of the hub | Implemented |
| Detections of children | Partially implemented: only the last alert sensor, refreshed at the child's pace; no binary sensor |

## Unconfirmed points

- Whether an H500 that answers empty child lists while `child_num` is not 0
  still relays to its children, whether its child list names cameras
  `camera` or `ipcamera`, and its child list shapes on other firmware.
- Whether hubs other than an H200 on firmware 1.7.5 close idle keep-alive
  connections.
- The meaning of `need_sync_sha1_password`, and of the `childInherit`,
  `localSmart`, `preWakeUp`, `deviceLoad`, `supportRE` and `batCam…`
  components; which children the Matter function bridges.
- Which radio link carries which traffic, and how children are woken.
- The size members of a hub with a card and their format (`221.2 GB`, with
  a space, was seen on an H200).
- The error code of
  `getMatterSetupInfo` on a hub that is not provisioned, and the scan
  categories and answers of the pairing methods (`startScanChildDevice`,
  `getScanChildDeviceList`).
- The member types of `getGeneralDeviceList`, and whether it and the hub
  storage search exist on an H200 below 1.6 and on an H500.
- The ranges of the siren volume (0 to 10) and duration (up to 6000
  seconds), and what volume 0 does.
- The empty child lists of a C400 version 2 kit hub (`child_num` 2) and of
  an H200 on 1.7.7 with two C420 paired.
- The `err_code` refusal of a relay and its codes (`-50021`), and the
  `-40106` refusal of `control_child`.
- The lock of the hub media service after two to four recordings in a row.
- The read of the ring history and how the tone the hub plays is chosen per
  doorbell.
- How long a child list comes without its list member during a pairing.
- The maximum number of children per model.
- The code the hub answers for a child out of reach.
- The meaning of `ext_addr`, `short_addr`, `uptime` and `cam_uptime`, and of
  `a_type` and `c_opt` in a child identity.
- Whether the SD card state and the recordings of a paired camera are those
  of the hub's card or of the camera's own card.
- Whether a paired camera accepts a relayed restart or firmware
  installation.
- The media stalls of hub firmware 1.7.7, and which hub firmware still
  serves the older media request shape.
