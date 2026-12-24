# Robot vacuums

This document describes the Tapo robot vacuums and vacuum-mop combinations:
the RV20 Max Plus, the RV30 Max, the RV30 Max Plus, the RV30C and RV30C Mop,
and the RV50 Pro Omni. It covers what the robots do, how a client finds them,
the three transports they use depending on firmware, the components they
announce, every request and answer member known with its type and observed
values, the quirks, the entities a Home Assistant implementation would
expose, and what the integration does with them today.

**Status: Not supported.** Version 0.0.1 of the integration refuses every
robot vacuum as soon as it identifies one (see
[What the integration does today](#what-the-integration-does-today)).

**How much is known.** The read side is known from complete answer sets of
three firmware versions: RV20 Max Plus EU hardware 1.0 on firmware 1.0.7 and
1.3.0, and RV30 Max US hardware 1.0 on firmware 1.2.0. Every one of them was
captured while the robot was docked and idle, so the values of the cleaning
states, error codes and suction and water levels are known only for that
situation. No write request (start, pause, return to the dock, settings) has
been captured on the wire: the names of the write methods are unconfirmed.
The RV30 Max Plus, RV30C, RV30C Mop and RV50 Pro Omni are known only by name
and by the transport they announce. The numbers that still need a device are
marked "Unconfirmed:" and gathered in [Unconfirmed points](#unconfirmed-points).

## Contents

- [Models](#models)
- [What a robot vacuum does](#what-a-robot-vacuum-does)
- [Identification and discovery](#identification-and-discovery)
- [Transports](#transports)
- [Request dialect](#request-dialect)
- [Components](#components)
- [Identity: get_device_info](#identity-get_device_info)
- [Cleaning state](#cleaning-state)
- [Cleaning settings](#cleaning-settings)
- [Battery](#battery)
- [Dock and dust collection](#dock-and-dust-collection)
- [Mop](#mop)
- [Consumables](#consumables)
- [Maps, rooms and zones](#maps-rooms-and-zones)
- [Cleaning records](#cleaning-records)
- [Schedules](#schedules)
- [Do not disturb](#do-not-disturb)
- [Voice, volume and locate](#voice-volume-and-locate)
- [Child lock](#child-lock)
- [Firmware, clock, Wi-Fi and other general methods](#firmware-clock-wi-fi-and-other-general-methods)
- [Write requests](#write-requests)
- [Errors](#errors)
- [Events](#events)
- [Refresh strategy](#refresh-strategy)
- [Firmware differences](#firmware-differences)
- [Quirks](#quirks)
- [Entities a Home Assistant implementation would expose](#entities-a-home-assistant-implementation-would-expose)
- [What the integration does today](#what-the-integration-does-today)
- [What an implementation needs](#what-an-implementation-needs)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Models

| Model | Kind | Family (`device_type`) | Region and hardware seen | Firmware seen | Transport announced | Matter | Data known | Status |
|---|---|---|---|---|---|---|---|---|
| RV20 Max Plus | vacuum and mop, self-emptying dock | `SMART.TAPOROBOVAC` | EU, hw 1.0 | 1.0.7 | plain JSON over TLS, port 4433 (`encrypt_type` `AES`) | no | complete answer set | Not supported |
| RV20 Max Plus | same | same | EU, hw 1.0 | 1.3.0 | TPAP over TLS, port 4433 (`tls` 2) | yes (component `matter` 3) | complete answer set | Not supported |
| RV30 Max | vacuum and mop | `SMART.TAPOROBOVAC` | US, hw 1.0 | 1.2.0 | KLAP over HTTPS, port 4433 | no | complete answer set | Not supported |
| RV30 Max Plus | vacuum and mop, self-emptying dock | `SMART.TAPOROBOVAC` | EU, hardware not known | 1.3.3 | TPAP, port 4433 | yes (pairing described for this model) | transport only | Not supported |
| RV30C, RV30C Mop | vacuum; vacuum and mop | `SMART.TAPOROBOVAC` | not known | not known | plain JSON over TLS, port 4433 | not known | transport only | Not supported |
| RV50 Pro Omni | vacuum and mop, multi-function dock | `SMART.TAPOROBOVAC` | not known | not known | TPAP, port 4433 | not known | transport only | Not supported |

- The discovery answer carries the model with its sales region in
  parentheses (`RV20 Max Plus(EU)`, `RV30 Max(US)`); `get_device_info`
  gives the bare model (`RV20 Max Plus`, `RV30 Max`).
- `get_device_info.product_id` is `"1793"` on the RV20 Max Plus firmware
  1.3.0 and `"1794"` on the RV30 Max; the RV20 Max Plus firmware 1.0.7 does
  not send the member.
- "Plus" models come with a dock that empties the dust bin of the robot
  (component `dust_bucket`, seen on the RV20 Max Plus only). "Omni" names a
  dock that also washes and dries the mop. Unconfirmed: the components of
  the RV50 Pro Omni dock; a `component_nego` answer of that model would
  confirm them.
- Every model is a standalone Wi-Fi device: it is never the child of a hub
  and has no children.

## What a robot vacuum does

The functions below are those of the Tapo app for these robots. The sections
that follow give the request and member behind each one where it is known.

| Function | What the user does in the app | Component | Request known |
|---|---|---|---|
| Whole-home cleaning | start, pause, resume, stop, send back to the dock | `clean` | read: `getVacStatus`, `getCleanStatus`, `getCleanInfo`; write: Unconfirmed |
| Suction power | choose among quiet, standard, turbo, max (and ultra on some models) | `clean` | `getCleanAttr.suction` |
| Water level of the mop | choose the flow of water to the mop cloth | `mop`, `clean` | `getCleanAttr.cistern` |
| Number of passes | clean each area once or several times | `clean` | `getCleanAttr.clean_number` |
| Carpet boost | raise the suction on carpets | `carpet_area` | `getCarpetClean.carpet_clean_prefer` |
| Room cleaning | clean chosen rooms, in a chosen order, with settings per room | `map`, `clean` | rooms in `getMapData.area_list[]`; write: Unconfirmed |
| Zone cleaning and go to a point | clean a drawn rectangle, send the robot to a spot | `goto_point`, `map` | write: Unconfirmed |
| No-go zones and virtual walls | draw areas and lines the robot avoids | `map` | `getMapData.area_list[]` of type `forbid` and `virtual_wall` |
| Several maps (floors) | keep up to several maps and switch automatically | `map`, `auto_change_map` | `getMapInfo`, `getAutoChangeMap` |
| Map lock | freeze a map so that the robot does not edit it | `map_lock` | `getMapInfo.map_list[].map_locked` |
| Furniture | place furniture on the map | `furniture` | `getMapData.furniture_list[]` |
| Self-emptying | empty the robot's bin into the dock after cleaning, or on demand | `dust_bucket` | `getDustCollectionInfo`, `getAutoDustCollection` |
| Mop detection | know whether the mop plate is fitted | `mop` | `getMopState.mop_state` |
| Consumables | follow the wear of brushes, filter, sensors, contacts, mop cloth, and reset after a change | `consumables` | `getConsumablesInfo` |
| Battery | charge level, return to charge and resume | `battery`, `continue_breakpoint_sweep` | `getBatteryInfo` |
| Cleaning history | last cleanings and totals | `clean` | `getCleanRecords` |
| Schedules | start cleanings at set times with their own settings | `schedule` | `get_schedule_rules` |
| Do not disturb | quiet period during which the robot does not start or speak | `do_not_disturb` | `getDoNotDisturb` |
| Voice and volume | voice pack, prompt volume, find my robot | `speaker` | `getVolume`, `getCurrentVoiceLanguage` |
| Child lock | disable the buttons on the robot | `button_and_led` | `getChildLockInfo` |
| Remote drive | steer the robot by hand | `direction_control` | write: Unconfirmed |
| Area unit | square metres or square feet in the app | `clean` | `getAreaUnit` |
| Firmware | check, download, install | `firmware` | `get_latest_fw`, `get_fw_download_state` |
| Matter | pair with a Matter controller (recent firmware) | `matter` | not captured |

## Identification and discovery

### UDP discovery

A robot vacuum answers the UDP discovery of the smart dialect on port 20002
like every other Tapo device; the request and the encryption of the answer
are described in [protocols/discovery.md](../protocols/discovery.md). The
`result` members seen on the three answer sets:

| Member | Type | RV20 Max Plus 1.0.7 | RV20 Max Plus 1.3.0 | RV30 Max 1.2.0 |
|---|---|---|---|---|
| `device_type` | string | `SMART.TAPOROBOVAC` | `SMART.TAPOROBOVAC` | `SMART.TAPOROBOVAC` |
| `device_model` | string | `RV20 Max Plus(EU)` | `RV20 Max Plus(EU)` | `RV30 Max(US)` |
| `device_id` | string, 32 hex characters | present | present | present |
| `ip` | string, IPv4 | present | present | present |
| `mac` | string, hexadecimal pairs joined by `-` (`00-00-5E-00-53-01`) | present | present | present |
| `owner` | string, 32 hex characters | present | present | present |
| `factory_default` | boolean | `false` | `false` | `false` |
| `is_support_iot_cloud` | boolean | `true` | `true` | `true` |
| `obd_src` | string | `tplink` | `tplink` | `tplink` |
| `protocol_version` | integer | absent | `1` | `1` |
| `mgt_encrypt_schm.encrypt_type` | string | `AES` | `TPAP` | `KLAP` |
| `mgt_encrypt_schm.http_port` | integer | `4433` | `4433` | `4433` |
| `mgt_encrypt_schm.is_support_https` | boolean | `true` | `true` | `true` |
| `mgt_encrypt_schm.lv` | integer | absent | `2` | absent |
| `tpap.tls` | integer | absent | `2` | absent |
| `tpap.port` | integer | absent | `4433` | absent |
| `tpap.pake` | list of integers | absent | `[2]` | absent |
| `tpap.dac` | integer | absent | `1` | absent |
| `tpap.noc` | integer | absent | `1` | absent |

Every robot seen announces `is_support_https` true and port 4433, whatever
its scheme; none announces a control channel on plain HTTP port 80.

### DHCP

The vacuums seen use MAC addresses of the vendor block `E0:D3:62`.
Unconfirmed: the DHCP host name the robots send; a DHCP request of a robot
would confirm whether a host name pattern can be matched as well.

### Direct probing

Without a discovery answer, a client can only try the transports of
[Transports](#transports) on port 4433 one after the other: the TPAP
`discover` request, the KLAP first exchange over HTTPS, then the login of the
plain TLS channel. Unconfirmed: whether a TPAP firmware still answers the
KLAP first exchange; a probe of an RV20 Max Plus on firmware 1.3.0 would
confirm it.

## Transports

The transport follows `mgt_encrypt_schm.encrypt_type` of the discovery
answer. All three run on TCP port 4433 over TLS.

| `encrypt_type` | Other markers | Transport | Models and firmware | Described in |
|---|---|---|---|---|
| `AES` | `is_support_https` true, no `lv` | plain JSON over TLS with a login token | RV20 Max Plus 1.0.7, RV30C, RV30C Mop | [below](#plain-json-over-tls) |
| `KLAP` | `is_support_https` true, no `lv` | KLAP version 2 over HTTPS | RV30 Max 1.2.0 | [protocols/transports.md](../protocols/transports.md) |
| `TPAP` | `lv` 2, `tpap.tls` 2, `tpap.port` 4433, `tpap.pake` `[2]`, `tpap.dac` 1, `tpap.noc` 1 | TPAP (SPAKE2+ login, then AES-CCM frames) over TLS | RV20 Max Plus 1.3.0, RV30 Max Plus, RV50 Pro Omni | [protocols/tpap.md](../protocols/tpap.md) |

`encrypt_type` `AES` does not mean the RSA and AES secure passthrough of
plugs here: on a vacuum it names the plain TLS channel below. A client must
decide by family and by `is_support_https`, not by the scheme alone.

### Plain JSON over TLS

The older firmware protects its channel with TLS only: the JSON is neither
encrypted nor signed inside it.

| Step | Request | Answer |
|---|---|---|
| TLS | connect to `https://<host>:4433` without verifying the certificate | |
| Login | `POST https://<host>:4433/app`, header `Content-Type: application/json`, body `{"method":"login","params":{"password":"<MD5 of the password, upper-case hexadecimal>","username":"<account e-mail>"}}` | `{"error_code":0,"result":{"token":"<token>"}}` |
| Request | `POST https://<host>:4433/app?token=<token>`, same header, body = the application request as it is (`{"method":...,"params":...}` or a `multipleRequest` batch) | `{"error_code":0,"result":{...}}`, or a non-zero `error_code` |

- The token is valid for 86 400 s (24 h). A client renews it by logging in
  again before that, for example 1 200 s early.
- When the login answers `-1501` (wrong credentials), the factory account
  `test@tp-link.net` with password `test` can be tried once, after a pause of
  about 1 s. Any other code, or a second refusal, is final. Unconfirmed:
  which robots accept the factory account (robots never bound to an account,
  or some firmware whatever the binding); a login attempt on a bound robot
  would confirm it.
- A login with an empty user name and the MD5 of an empty password is the
  natural first attempt when no account is known. Unconfirmed: whether any
  robot accepts it.
- Codes that mean the credentials or the token are no longer good: `-1501`,
  `1111`, `-1005`, `1100`, `1003`, `-40412`. On any of them a client drops
  the token and logs in again once before reporting a failure.
- Any HTTP status other than 200 is a failure of the exchange.
- Some firmware negotiates only TLS cipher suites with a static RSA key
  exchange or a SHA-1 authentication code (`AES256-GCM-SHA384`,
  `AES256-SHA256`, `AES128-GCM-SHA256`, `AES128-SHA256`, `AES256-SHA`,
  `AES128-SHA`, `ECDHE-RSA-AES128-SHA`, `ECDHE-RSA-AES256-SHA`): the client
  must enable them, as `custom_components/tapo_kasa/client/http.py` does for
  every exchange with `_LEGACY_CIPHERS` in `_tls_context`.

### KLAP over HTTPS

The RV30 Max firmware 1.2.0 speaks KLAP version 2 (SHA-256 based) exactly as
plugs and hubs do, but inside TLS on port 4433 instead of plain HTTP on port
80: `https://<host>:4433/app/handshake1`, `/app/handshake2`, then
`/app/request?seq=<n>`. The discovery answer carries no `lv`; version 2 is
the one every device of the smart dialect speaks. The handshake and the
framing are described in [protocols/transports.md](../protocols/transports.md).
The KLAP transport of the integration already supports HTTPS and port 4433:
`custom_components/tapo_kasa/client/klap.py` and the constant
`KLAP_HTTPS_PORT` of `client/const.py`.

### TPAP over TLS

The RV20 Max Plus firmware 1.3.0 announces TPAP with `tls` 2, which means
that the TPAP exchange runs inside TLS on port 4433 (`tls` 0 is plain HTTP on
port 80 for plugs and switches, `tls` 1 is HTTPS on port 443 for cameras),
and with `dac` 1 and `noc` 1, two flags that some plug and switch firmware
also sets (KP125M 1.4.1, P110M FR 1.4.1, S505D 1.4.0) and other plug firmware
leaves at 0. The SPAKE2+ login with `pake` suite 2 uses the account password;
the exchange is described in [protocols/tpap.md](../protocols/tpap.md).
Unconfirmed: the meaning of `dac` 1 and `noc` 1 and what they require from a
client (their names suggest a device attestation certificate and a node
operational certificate, as in Matter), and whether the certificate of the
robot chains to a vendor certificate authority with `tls` 2; a login trace of
the Tapo app with an RV20 Max Plus on firmware 1.3.0 would confirm it.

### Credentials

The robots use the Tapo account e-mail and password the robot was bound
with in the Tapo app. The factory account `test@tp-link.net` / `test`
applies to the plain TLS channel of unbound robots only. Unconfirmed: whether
the "Third-Party Compatibility" setting of the Tapo app changes what a
TPAP firmware offers to local clients.

## Request dialect

The robots speak the smart dialect described in
[protocols/requests.md](../protocols/requests.md): every request is
`{"method": <name>, "params": <object or absent>}`, several requests travel
in one `multipleRequest` batch, and every answer carries `error_code` and,
on success, `result`. Two families of method names coexist on the same
robot:

- the general methods of the smart dialect in snake case (`get_device_info`,
  `component_nego`, `get_device_time`, `get_latest_fw`,
  `get_fw_download_state`, `get_schedule_rules`, `get_next_event`,
  `get_inherit_info`, `get_wireless_scan_info`, `qs_component_nego`);
- the vacuum methods in camel case, prefixed with `get` for reads
  (`getVacStatus`, `getCleanInfo`, `getMapInfo`...).

The robots have no children: there is no `control_child` relay.

## Components

`component_nego` (no parameters) answers `component_list[]`, each item
being `{id: string, ver_code: integer}`. The general components are
described in [reference/smart-components.md](../reference/smart-components.md);
this table lists what each one means on a robot, with the versions seen.

| Component | RV20 Max Plus 1.0.7 | RV20 Max Plus 1.3.0 | RV30 Max 1.2.0 | Function on a robot | Read requests |
|---|---|---|---|---|---|
| `device` | 1 | 1 | 1 | identity | `get_device_info` |
| `firmware` | 1 | 1 | 1 | firmware update | `get_latest_fw`, `get_fw_download_state` |
| `quick_setup` | 1 | 1 | 1 | setup by the app | `qs_component_nego` |
| `inherit` | 1 | 1 | 1 | settings carried over after a reset | `get_inherit_info` |
| `iot_cloud` | 1 | 1 | 1 | cloud binding | none |
| `time` | 1 | 1 | 1 | clock | `get_device_time` |
| `device_local_time` | 1 | 1 | 1 | local time of the robot | none (Unconfirmed) |
| `wireless` | 1 | 1 | 1 | Wi-Fi | `get_wireless_scan_info` |
| `ble_whole_setup` | 1 | 1 | 1 | setup over Bluetooth | none |
| `schedule` | 3 | 3 | 3 | cleaning schedules with cleaning settings per rule | `get_schedule_rules`, `get_next_event` |
| `clean` | 3 | 3 | 3 | cleaning state, settings, records | `getVacStatus`, `getCleanStatus`, `getCleanInfo`, `getCleanAttr`, `getCleanRecords`, `getAreaUnit` |
| `clean_percent` | 1 | 1 | 1 | cleaning progress | `getCleanInfo.clean_percent` |
| `clean_angle` | 1 | 1 | 1 | Unconfirmed: cleaning direction relative to the map | none known |
| `carpet_area` | 1 | 1 | 1 | carpet detection and carpet boost | `getCarpetClean` |
| `charge_pose_clean` | 1 | 1 | 1 | Unconfirmed: cleaning around the dock | none known |
| `continue_breakpoint_sweep` | 1 | 1 | 1 | recharge and resume where the cleaning stopped | none known |
| `battery` | 1 | 1 | 1 | charge level | `getBatteryInfo` |
| `consumables` | 2 | 2 | 2 | wear of the consumables | `getConsumablesInfo` |
| `dust_bucket` | 1 | 1 | absent | self-emptying dock | `getDustCollectionInfo`, `getAutoDustCollection` |
| `mop` | 1 | 1 | 1 | mop plate | `getMopState` |
| `map` | 2 | 2 | 2 | maps, rooms, zones | `getMapInfo`, `getMapData` |
| `auto_change_map` | -1 | -1 | 2 | switch maps automatically (several floors) | `getAutoChangeMap` |
| `map_lock` | 1 | 1 | 1 | lock a map against edits | `getMapInfo.map_list[].map_locked` |
| `map_cloud_backup` | 1 | 1 | 1 | map backup in the cloud | none |
| `furniture` | 1 | 1 | 1 | furniture on the map | `getMapData.furniture_list` |
| `goto_point` | 1 | 1 | 1 | send the robot to a point | none |
| `direction_control` | 1 | 1 | 1 | manual drive | none |
| `no_pose_config` | 1 | 1 | 1 | Unconfirmed | none known |
| `do_not_disturb` | 1 | 1 | 1 | quiet hours | `getDoNotDisturb` |
| `speaker` | 3 | 3 | 3 | voice prompts, volume, locate | `getVolume`, `getCurrentVoiceLanguage` |
| `button_and_led` | 1 | 1 | 1 | buttons of the robot (child lock) | `getChildLockInfo` |
| `dev_log` | 1 | 1 | 1 | device log upload | none |
| `matter` | absent | 3 | absent | Matter | not captured |

- The RV20 Max Plus announces 32 components on firmware 1.0.7 and 33 on
  firmware 1.3.0 (`matter` added); the RV30 Max announces 31 (no
  `dust_bucket`, no `matter`).
- `auto_change_map` has `ver_code` -1 on the RV20 Max Plus, while
  `getAutoChangeMap` still answers. Unconfirmed: whether -1 means that the
  feature is present but switched off by the firmware (the RV20 Max Plus
  answers `auto_change_map: false`, the RV30 Max with version 2 answers
  `true`); a robot with several maps would confirm it.
- `qs_component_nego` (no parameters) answers the components needed before
  the robot is bound: `ble_whole_setup`, `firmware`, `inherit`, `iot_cloud`,
  `quick_setup`, all at version 1, and `extra_info.device_model` (bare model)
  and `extra_info.device_type` (`SMART.TAPOROBOVAC`).

## Identity: get_device_info

`get_device_info` (no parameters) answers the usual identity of the smart
dialect (see [reference/smart-components.md](../reference/smart-components.md#get_device_info-component-device))
with these members on a robot. A robot sends no `device_on`, no
`on_time` and no `default_states`.

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `type` | string | `SMART.TAPOROBOVAC` | family |
| `model` | string | `RV20 Max Plus`, `RV30 Max` | model without region |
| `hw_ver` | string | `1.0` | hardware version |
| `fw_ver` | string | `1.0.7 Build <yymmdd> Rel.<hhmmss>` | firmware version and build |
| `device_id` | string, 40 hex characters | | device identifier |
| `hw_id`, `fw_id`, `oem_id` | string, 32 hex characters | | hardware, firmware and OEM identifiers |
| `mac` | string, pairs joined by `-` | | MAC address |
| `ip` | string, IPv4 | | address |
| `nickname` | string, base64 of UTF-8 | | name given in the app |
| `ssid` | string, base64 of UTF-8 | | Wi-Fi network |
| `rssi` | integer, dBm | -59 to -31 | Wi-Fi signal |
| `signal_level` | integer | 2, 3 | signal bars (Unconfirmed: 0 to 3) |
| `region` | string, IANA time zone | | time zone |
| `time_diff` | integer, minutes | 60, -360 | offset from UTC |
| `latitude`, `longitude` | integer | | location set in the app, in units of 1/10 000 degree (Unconfirmed: scale) |
| `has_set_location_info` | boolean | `true` | location set |
| `lang` | string | empty | |
| `avatar` | string | empty | icon chosen in the app |
| `specs` | string | empty | |
| `overheated` | boolean | `false` | the robot is too hot |
| `location` | string | empty | room name set in the app (Unconfirmed) |
| `mcu_ver` | string | `1.1.2563` to `1.1.2724` | firmware of the motion controller |
| `linux_ver` | string | | version of the main system |
| `sub_ver`, `auto_pack_ver` | string | `0.0.1`, `0.0.27`, `0.0.131` | Unconfirmed: versions of sub-packages |
| `total_ver` | string | `1.1.34`, `1.2.41`, `1.4.40` | overall software version |
| `board_sn`, `custom_sn` | string, 12 characters | | serial numbers of the board and of the product |
| `product_id` | string | `"1793"` (RV20 Max Plus 1.3.0), `"1794"` (RV30 Max) | product number; absent on firmware 1.0.7 |
| `vendor_id` | string | `"5010"` | RV20 Max Plus 1.3.0 only |
| `cd` | string, base64 | | Unconfirmed: opaque data; absent on firmware 1.0.7 |

## Cleaning state

Three requests describe what the robot is doing. None takes parameters.

### getVacStatus

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `status` | integer | `5` (RV20 Max Plus 1.0.7, battery 75 %), `6` (RV20 Max Plus 1.3.0 and RV30 Max, both docked at 100 %) | state of the robot |
| `err_status` | list of integers | `[0]` | current errors; `[0]` means no error |
| `errorCode_id` | list of integers | one item: `0`, or a large integer of the size of a time stamp | identifier of the error occurrence (Unconfirmed) |
| `prompt` | list | empty | pending prompts of the app (Unconfirmed: item shape) |
| `promptCode_id` | list | empty | identifiers of the prompts (Unconfirmed) |

The states known are: idle, undocked (stopped away from the dock),
cleaning, going home, charging, charged (docked and full), paused and error;
mapping is reported apart, by `getCleanStatus.is_mapping`. Unconfirmed: the
number of each state. The observations fit
`6` = charged (both robots docked at 100 %) and `5` = charging (docked at
75 %, not working); captures of a robot cleaning, paused, returning and in
error would give the others.

### getCleanStatus

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `clean_status` | integer | `0`, `3` | phase of the cleaning task (Unconfirmed: values) |
| `is_working` | boolean | `false` | a cleaning task is running |
| `is_mapping` | boolean | `false` | the robot is building a map |
| `is_relocating` | boolean | `false` | the robot is locating itself on the map |

On firmware 1.0.7 of the RV20 Max Plus the four members are nested one level
deeper, under a member named `getCleanStatus`:
`{"getCleanStatus": {"clean_status": 0, "is_working": false, ...}}`. A client
must accept both shapes.

### getCleanInfo

The current or last cleaning task:

| Member | Type | Values seen | Unit |
|---|---|---|---|
| `clean_time` | integer | 0, 5, 56 | minutes (Unconfirmed) |
| `clean_area` | integer | 0, 5, 59 | square metres, or square feet when `area_unit` is 1 (Unconfirmed) |
| `clean_percent` | integer | 1, 100 | percent of the task done (component `clean_percent`) |

## Cleaning settings

### getCleanAttr

The settings the next whole-home cleaning uses. No parameters.

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `suction` | integer | `2` | suction level |
| `cistern` | integer | `1`, `2` | water flow to the mop |
| `clean_number` | integer | `1` | number of passes |

- Suction levels shown by the app: quiet, standard, turbo, max, and ultra on
  some models. Unconfirmed: the number of each level (the value `2` was
  seen on three robots left at their default, which fits standard if the
  scale starts at 1 with quiet); captures after changing the level in the
  app would confirm the scale.
- Water levels: Unconfirmed: the scale (`1` and `2` seen; the app offers
  low, medium and high, and some robots an off position).
- Number of passes: Unconfirmed: the range (the app offers 1 to 3).
- Rooms of a map carry their own `suction`, `cistern` and `clean_number`
  (see [Maps, rooms and zones](#maps-rooms-and-zones)), and so does each
  schedule rule (see [Schedules](#schedules)); the value `-1` in a room means
  "use the general setting".

### getCarpetClean

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `carpet_clean_prefer` | string | `boost` | behaviour on carpets: `boost` raises the suction. Unconfirmed: the other values (the app offers a normal mode and, on mop robots, avoiding carpets) |

### getAreaUnit

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `area_unit` | integer | `0` (EU robots), `1` (US robot) | unit of areas in the app: Unconfirmed: 0 = square metres, 1 = square feet |

## Battery

`getBatteryInfo` (no parameters) answers `battery_percentage` (integer, 0 to
100; 75 and 100 seen). The robot sends no charging flag: charging is a value
of `getVacStatus.status`. Component `continue_breakpoint_sweep` lets the
robot go back to its dock when the battery runs low during a cleaning and
resume where it stopped after charging. The error code `-3001` in an
answer means that the battery is too low. Unconfirmed: which requests answer
it; a start request sent with a low battery would confirm it.

## Dock and dust collection

Only robots sold with a self-emptying dock announce `dust_bucket` (RV20 Max
Plus). Two reads, without parameters:

| Request | Member | Type | Values seen | Meaning |
|---|---|---|---|---|
| `getDustCollectionInfo` | `auto_dust_collection` | boolean | `true` | the dock empties the robot after each cleaning |
| `getDustCollectionInfo` | `dust_collection_mode` | integer | `0` | emptying strength or length (Unconfirmed: values; the app offers several modes) |
| `getAutoDustCollection` | `auto_dust_collection` | integer | `1` | same setting as an integer (1 = on) |

The cleaning records say whether the dock emptied the robot after each task
(`record_list[].dust_collection`). An "empty now" action exists in the app.
Unconfirmed: its method.

## Mop

`getMopState` (no parameters) answers `mop_state` (boolean): whether the mop
plate is fitted (`false` on the three robots seen). The water flow is `getCleanAttr.cistern`; mop cloth wear is
`getConsumablesInfo.rag_time`. Unconfirmed: whether a robot with the mop
fitted refuses to clean carpets or changes its route by itself.

## Consumables

`getConsumablesInfo` (no parameters, component `consumables` version 2)
answers one counter per consumable part. All are integers that grow with use
and go back to 0 when the part is replaced and its counter is reset in the
app.

| Member | Part | Values seen (RV30 Max) |
|---|---|---|
| `roll_brush_time` | main (roller) brush | 2719 |
| `edge_brush_time` | side brush | 2743 |
| `main_brush_lid_time` | cover of the main brush | 2462 |
| `filter_time` | dust bin filter | 287 |
| `sensor_time` | cliff and obstacle sensors (cleaning) | 935 |
| `charge_contact_time` | charging contacts (cleaning) | 660 |
| `rag_time` | mop cloth | 0 |

- Unconfirmed: the unit. The counters of the RV30 Max are close to its
  total cleaning time (`getCleanRecords.total_time` 2510, which fits minutes
  given its 85 cleanings), which suggests minutes of use.
- Unconfirmed: the lifetime of each part, which a client needs to show a
  remaining life; the vendor's maintenance guide of each model would give
  it.
- Resetting a counter is a write request. Unconfirmed: its method and
  parameters.
- Both RV20 Max Plus answer sets have every counter at 0 (new robot).

## Maps, rooms and zones

The robots build their maps with a laser distance sensor (`version` `LDS`
in the map answers) and keep several maps, one per floor.

### getMapInfo

No parameters. The list of stored maps:

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `map_num` | integer | 0, 3 | number of stored maps |
| `current_map_id` | integer | 0 without a map; otherwise a time stamp | identifier of the map in use |
| `auto_change_map` | boolean | `false`, `true` | the robot recognises the floor and switches maps |
| `version` | string | `LDS` | kind of map |
| `map_list[].map_id` | integer, epoch seconds | | identifier of the map (its creation time) |
| `map_list[].map_name` | string, base64 of UTF-8 | | name given in the app |
| `map_list[].is_saved` | boolean | `true` | map saved |
| `map_list[].map_locked` | integer | `0` | 1 when the map is locked against edits (component `map_lock`, Unconfirmed: value when locked) |
| `map_list[].auto_area_flag` | boolean | `true` | rooms were split automatically |
| `map_list[].global_cleaned` | integer | `-1` | Unconfirmed |
| `map_list[].rotate_angle` | integer, degrees | 0, 270 | rotation of the map in the app display |
| `map_list[].update_time` | integer, epoch seconds | | last change |

### getMapData

Seen on the RV30 Max only, which had three maps. The answer describes the
current map. Unconfirmed: whether the request takes the map identifier as a
parameter (`{"map_id": <id>}`) to read another map; the capture shows the
current map with no parameters recorded.

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `map_id` | integer, epoch seconds | | map described |
| `map_name` | string, base64 | | name |
| `map_hash` | string, 32 hex characters | | changes when the map changes (Unconfirmed: MD5 of the map) |
| `map_locked` | integer | `0` | locked flag |
| `version` | string | `LDS` | |
| `width`, `height` | integer, pixels | 220, 303 | size of the pixel grid |
| `resolution` | integer | `50` | size of a pixel |
| `resolution_unit` | string | `mm` | unit of `resolution`: one pixel is 50 mm |
| `bitnum` | integer | `8` | bits per pixel |
| `pix_len` | integer | 66 660 | number of pixels (`width` × `height`) |
| `pix_lz4len` | integer | 6 826 | length of the compressed pixel data |
| `map_data` | string | | pixel grid. Unconfirmed: base64 of the LZ4 block-compressed grid of `pix_len` bytes, compressed to `pix_lz4len` bytes |
| `bit_list.clean` | integer | `255` | pixel value of cleaned floor |
| `bit_list.none` | integer | `127` | pixel value of unknown space |
| `bit_list.barrier` | integer | `0` | pixel value of walls and obstacles |
| `bit_list.auto_area` | list of 2 integers | 0 to 100 | range of the pixel values that number the rooms (Unconfirmed) |
| `auto_area_flag` | boolean | `true` | rooms split automatically |
| `origin_coor`, `vac_coor`, `charge_coor` | list of 3 integers | -108 to 272 | origin of the map, robot and dock, as pixel x, pixel y and heading (Unconfirmed: third item) |
| `real_origin_coor`, `real_vac_coor`, `real_charge_coor` | list of 3 integers | -5424 to 1599 | the same in millimetres (Unconfirmed) |
| `path_id` | integer | 122 | identifier of the last cleaning path (Unconfirmed) |
| `furniture_list` | list | empty | furniture placed on the map (component `furniture`; item shape unknown) |
| `area_list[]` | list of objects | 13 items | rooms, zones and lines of the map, see below |

`area_list[]` items:

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `id` | integer | 2 to 501 | identifier within the map |
| `type` | string | `room`, `area`, `forbid`, `virtual_wall`, `carpet_rectangle` | room; zone; no-go zone; virtual wall; carpet drawn by the user |
| `name` | string, base64 | | room name |
| `vertexs` | list of `[x, y]` integer pairs | 2 or 4 points, -4122 to 6816 | outline: 4 corners for rectangles, 2 ends for a virtual wall (Unconfirmed: millimetres in the frame of `real_origin_coor`) |
| `color` | integer | 1 to 5 | colour index of the room in the app |
| `suction` | integer | `-1`, `2` | suction level for the room; `-1` = general setting |
| `cistern` | integer | `-1`, `1` | water level for the room; `-1` = general setting |
| `clean_number` | integer | `1` | passes for the room |
| `floor_texture` | integer | `-1`, `0`, `90` | floor kind or direction of the floor boards in degrees (Unconfirmed) |
| `carpet_strategy` | integer | `11` | behaviour on this carpet (Unconfirmed) |

Room cleaning, zone cleaning and "go to point" send room identifiers,
rectangles or points of this frame. Unconfirmed: their methods and
parameters.

## Cleaning records

`getCleanRecords` (no parameters):

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `total_time` | integer | 77, 2510 | total cleaning time (Unconfirmed: minutes) |
| `total_area` | integer | 47, 2304 | total cleaned area (square metres or feet) |
| `total_number` | integer | 3, 85 | number of cleanings |
| `lastest_day_record` | list of 4 integers | | the last cleaning: Unconfirmed: start time stamp, duration, area and a fourth value (the spelling `lastest` is the device's) |
| `record_list_num` | integer | 0, 3, 15 | number of records in `record_list` |
| `record_list[]` | list of objects | at most 15 seen | recent cleanings, see below |

`record_list[]` items:

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `record_index` | integer | 0 to 14 | position of the record |
| `timestamp` | integer, epoch seconds | | start of the cleaning |
| `clean_time` | integer | 3 to 78 | duration (Unconfirmed: minutes) |
| `clean_area` | integer | 1 to 68 | area |
| `map_id` | integer | | map used |
| `dust_collection` | boolean | `false`, `true` | the dock emptied the robot afterwards |
| `error` | integer | 0, 1 | the cleaning ended on an error |
| `start_type` | integer | 1, 4 | what started it (Unconfirmed: 1 = app, 4 = schedule) |
| `task_type` | integer | 0, 1, 3, 4 | kind of cleaning (Unconfirmed: whole home, rooms, zone, spot) |
| `info_num` | integer | 0 to 3 | Unconfirmed |
| `message` | integer | 0, 1 | Unconfirmed |

## Schedules

`get_schedule_rules` (component `schedule` version 3) takes
`{"start_index": 0}` and answers a page of rules (see the paging rules in
[protocols/requests.md](../protocols/requests.md)). Unconfirmed: whether a
robot also takes the `schedule_mode` parameter that other smart devices
accept.

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `enable` | boolean | `false`, `true` | schedules enabled as a whole |
| `schedule_rule_max_count` | integer | `32` | most rules the robot keeps |
| `start_index` | integer | `0` | first rule of the page |
| `sum` | integer | 0, 1 | number of rules |
| `rule_list[].id` | string | `S1` | rule identifier |
| `rule_list[].enable` | boolean | `true` | rule enabled |
| `rule_list[].mode` | string | `repeat` | repeating rule (Unconfirmed: the value of a one-off rule) |
| `rule_list[].week_day` | integer, bit field | `62` | days: bit 0 Sunday to bit 6 Saturday (62 = Monday to Friday; Unconfirmed: bit order) |
| `rule_list[].s_min` | integer, minutes after midnight | `515` (08:35) | start time |
| `rule_list[].day`, `month`, `year` | integer | 21, 1, 2025 | date of a one-off rule, or of the creation of a repeating one (Unconfirmed) |
| `rule_list[].alarm_min` | integer | `0` | Unconfirmed |
| `rule_list[].start_remind` | boolean | `true` | the app is notified when the rule starts (Unconfirmed) |
| `rule_list[].cancel` | boolean | `false` | the next run is skipped (Unconfirmed) |
| `rule_list[].invalid` | integer | `0` | the rule no longer applies, for example after a map change (Unconfirmed) |
| `rule_list[].clean_attr.suction` | integer | `2` | suction level for this rule |
| `rule_list[].clean_attr.cistern` | integer | `2` | water level |
| `rule_list[].clean_attr.clean_number` | integer | `1` | passes |
| `rule_list[].clean_attr.clean_mode` | integer | `0` | Unconfirmed: whole home (0) or rooms |
| `rule_list[].clean_attr.clean_order` | boolean | `false` | rooms cleaned in the user's order |

`get_next_event` takes `{"start_index": 0}` and answers an empty object on
the RV20 Max Plus, which had no rule; it was not captured on the RV30 Max.
Unconfirmed: its members when a rule is enabled.

## Do not disturb

`getDoNotDisturb` (no parameters):

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `do_not_disturb` | boolean | `true` | quiet period enabled |
| `s_min` | integer, minutes after midnight | `1320` (22:00) | start |
| `e_min` | integer, minutes after midnight | `480` (08:00) | end, on the next day when smaller than the start |

Unconfirmed: what the period changes exactly (no voice prompts, no
automatic resume after charging, no emptying by the dock); the app
description of each model would confirm it.

## Voice, volume and locate

| Request | Member | Type | Values seen | Meaning |
|---|---|---|---|---|
| `getVolume` | `volume` | integer, percent | 60, 84, 85 | prompt volume, 0 to 100 |
| `getCurrentVoiceLanguage` | `name` | string, hexadecimal | | identifier of the voice pack in use |
| `getCurrentVoiceLanguage` | `version` | integer | 1, 2 | version of the voice pack |

"Find my robot" makes the robot speak (component `speaker`). Unconfirmed:
its method.

## Child lock

`getChildLockInfo` (no parameters, component `button_and_led`) answers
`child_lock_status` (boolean): the buttons of the robot are disabled.

## Firmware, clock, Wi-Fi and other general methods

These snake-case methods behave as on every smart device; their members are
in [reference/smart-components.md](../reference/smart-components.md).

| Request | Parameters | Robot specifics |
|---|---|---|
| `get_device_time` | none | `timestamp` (epoch seconds), `time_diff` (minutes), `region` (IANA zone) |
| `get_latest_fw` | none | `type` 0, `need_to_upgrade` false on the three robots; `fw_size`, `fw_ver`, `release_date`, `release_note`, `hw_id`, `oem_id` |
| `get_fw_download_state` | none | `status` 0, `download_progress` 0, `reboot_time` 5, `upgrade_time` 5, `auto_upgrade` false |
| `get_wireless_scan_info` | `{"start_index": 0}` | `ap_list[]` of `{ssid (base64), key_type ("wpa2_psk"), signal_level (1 to 3)}`, `wep_supported` true, `start_index`, `sum` |
| `get_inherit_info` | none | `{"inherit_status": true}` on the RV30 Max; success without `result` on the RV20 Max Plus |
| `qs_component_nego` | none | see [Components](#components) |

## Write requests

No write request of a robot vacuum has been captured on the wire. The
functions below exist in the Tapo app; a client needs their method names and
parameters, which a capture of the app would give.

| Function | Probable request | Status |
|---|---|---|
| Start a whole-home cleaning | Unconfirmed | not captured |
| Pause, resume | Unconfirmed | not captured |
| Return to the dock | Unconfirmed | not captured |
| Clean rooms (ids from `getMapData.area_list[]`) | Unconfirmed | not captured |
| Change suction, water level, passes | the `set` counterpart of `getCleanAttr` with the same members (Unconfirmed) | not captured |
| Carpet boost | the `set` counterpart of `getCarpetClean` (Unconfirmed) | not captured |
| Volume | the `set` counterpart of `getVolume` (Unconfirmed) | not captured |
| Do not disturb | the `set` counterpart of `getDoNotDisturb` (Unconfirmed) | not captured |
| Child lock | the `set` counterpart of `getChildLockInfo` (Unconfirmed) | not captured |
| Automatic emptying | the `set` counterpart of `getDustCollectionInfo` (Unconfirmed) | not captured |
| Empty the bin now | Unconfirmed | not captured |
| Reset a consumable counter | Unconfirmed | not captured |
| Find my robot | Unconfirmed | not captured |
| Firmware update | `fw_download`, as on other smart devices (Unconfirmed on a robot) | not captured |
| Reboot | `device_reboot`, as on other smart devices (Unconfirmed on a robot) | not captured |

The "set counterpart" column follows the naming of the camel-case reads
(`getX` read, `setX` write with the members of the read); it is a guess
until a capture confirms it.

## Errors

- `getVacStatus.err_status` lists the current error numbers; `[0]` is no
  error.
- The errors the app reports are: side brush stuck, main brush stuck, wheel
  blocked, robot trapped, trapped at a cliff (drop), dust bin removed,
  unable to move, laser distance sensor blocked, unable to find the dock,
  battery low, and internal errors. Unconfirmed: the number of each; captures
  of each situation would confirm them.
- Answer codes: `-3001` battery too low (see [Battery](#battery)); the
  general codes of [protocols/requests.md](../protocols/requests.md) (`-1002`
  unknown method, `-1008` wrong parameters...) apply as on every smart
  device.

## Events

The robots push nothing to a local client: no notification channel is known
on the local network. A client polls. Changes worth reporting as events
(cleaning finished, error raised, bin emptied) are derived from successive
reads of `getVacStatus`, `getCleanStatus` and `getCleanRecords` (a new
`record_list[]` item at index 0 means a cleaning finished).

## Refresh strategy

- Fast cycle (every 5 to 10 s while cleaning, 30 to 60 s when docked):
  `getVacStatus`, `getCleanStatus`, `getCleanInfo`, `getBatteryInfo`, in one
  `multipleRequest`.
- Slow cycle (every few minutes): `getCleanAttr`, `getCarpetClean`,
  `getMopState`, `getDustCollectionInfo`, `getConsumablesInfo`,
  `getCleanRecords`, `getDoNotDisturb`, `getVolume`, `getChildLockInfo`,
  `getMapInfo`, `get_device_info`.
- Rare (every few hours): `get_latest_fw`, `get_fw_download_state` (more
  often during an update), `get_device_time`.
- `getMapData` is large (the pixel grid); a client reads it only when
  `getMapInfo` or `map_hash` show a change, or when a map is displayed.
- Unconfirmed: how many requests one `multipleRequest` of a robot accepts.
  The smart dialect rules of the integration (`_RULES` in
  `custom_components/tapo_kasa/client/protocol.py`) send at most 5 requests
  per batch and fall back to single requests when a batch is refused, which
  would suit a robot as well.

## Firmware differences

| Point | RV20 Max Plus 1.0.7 | RV20 Max Plus 1.3.0 | RV30 Max 1.2.0 |
|---|---|---|---|
| Transport | plain JSON over TLS | TPAP over TLS | KLAP over HTTPS |
| `protocol_version` in discovery | absent | 1 | 1 |
| Components | 32 | 33 (`matter` added) | 31 |
| `getCleanStatus` shape | nested under `getCleanStatus` | flat | flat |
| `get_device_info.cd`, `product_id` | absent | present | present |
| `get_device_info.vendor_id` | absent | present | absent |
| `getMapData` | not captured | not captured | answered |
| `get_inherit_info` | success without `result` | success without `result` | `{"inherit_status": true}` |

The move from plain TLS to TPAP between firmware 1.0.7 and 1.3.0 of the same
robot means that a client cannot store a transport for good: it must follow
the discovery answer after every firmware update.

## Quirks

- `encrypt_type` `AES` names the plain TLS channel on a robot, not the RSA
  key exchange of plugs.
- `getCleanStatus` is nested one level deeper on firmware 1.0.7.
- `lastest_day_record` is spelt that way.
- `vertexs` is spelt that way.
- `auto_change_map` is announced with `ver_code` -1 on the RV20 Max Plus,
  yet `getAutoChangeMap` answers.
- `getAutoDustCollection` answers the same setting as
  `getDustCollectionInfo.auto_dust_collection`, as an integer instead of a
  boolean.
- `get_inherit_info` answers success without `result` on the RV20 Max Plus.
- Names (`nickname`, `map_name`, room `name`) are base64 of UTF-8.

## Entities a Home Assistant implementation would expose

None of these entities exists in version 0.0.1. The integration has no
`vacuum`, `image` or `time` platform today; its platforms are listed in
[integration/architecture.md](../integration/architecture.md). The
translation keys below are proposals that follow the naming of the
integration.

| Platform | Proposed translation key | Source | Notes |
|---|---|---|---|
| `vacuum` | none (main entity, `_attr_name = None`) | `getVacStatus.status`, `getCleanStatus` | activity (cleaning, docked, returning, paused, idle, error); start, pause, stop, return to base, fan speed from `getCleanAttr.suction` with the level names as translated fan speeds, locate (component `speaker`); room cleaning as an action of the integration taking room names or ids from `getMapData.area_list[]` |
| `sensor` (battery) | device class battery | `getBatteryInfo.battery_percentage` | % |
| `sensor` | `cleaning_time` | `getCleanInfo.clean_time` | duration, minutes |
| `sensor` | `cleaning_area` | `getCleanInfo.clean_area` | area, unit from `getAreaUnit` |
| `sensor` | `cleaning_progress` | `getCleanInfo.clean_percent` | % |
| `sensor` | `vacuum_error` | `getVacStatus.err_status[0]` | enum with translated states, `ok` for 0 |
| `sensor` (diagnostic) | `vacuum_status` | `getVacStatus.status` | enum, for the states the vacuum activity merges |
| `sensor` | `last_cleaning_start`, `last_cleaning_time`, `last_cleaning_area` | `getCleanRecords.record_list[0]` | timestamp, duration, area |
| `sensor` | `total_cleaning_time`, `total_cleaning_area`, `total_cleanings` | `getCleanRecords.total_*` | state class `total_increasing` |
| `sensor` (one per part) | `main_brush_used`, `side_brush_used`, `main_brush_cover_used`, `filter_used`, `sensors_used`, `charging_contacts_used`, `mop_cloth_used` | `getConsumablesInfo` | duration; a remaining-life variant needs the lifetimes (Unconfirmed) |
| `button` (one per part) | `reset_main_brush` and the like | consumable reset | write method Unconfirmed |
| `button` | `empty_dust_bin` | dock | write method Unconfirmed; only with `dust_bucket` |
| `binary_sensor` | `mop_attached` | `getMopState.mop_state` | only with `mop` |
| `binary_sensor` (diagnostic) | `overheated` | `get_device_info.overheated` | device class heat |
| `select` | `water_level` | `getCleanAttr.cistern` | only with `mop`; options from the scale (Unconfirmed) |
| `select` | `carpet_mode` | `getCarpetClean.carpet_clean_prefer` | options Unconfirmed; a switch `carpet_boost` if only two values exist |
| `select` | `dust_collection_mode` | `getDustCollectionInfo.dust_collection_mode` | only with `dust_bucket` |
| `select` | `current_map` | `getMapInfo` | options from `map_list[].map_name` |
| `number` | `cleaning_passes` | `getCleanAttr.clean_number` | 1 to 3 (Unconfirmed) |
| `number` | `volume` | `getVolume.volume` | 0 to 100 % |
| `switch` | `auto_dust_collection` | `getDustCollectionInfo.auto_dust_collection` | only with `dust_bucket` |
| `switch` | `auto_change_map` | `getAutoChangeMap.auto_change_map` | |
| `switch` | `do_not_disturb` | `getDoNotDisturb.do_not_disturb` | |
| `time` | `do_not_disturb_start`, `do_not_disturb_end` | `getDoNotDisturb.s_min`, `e_min` | |
| `switch` | `child_lock` | `getChildLockInfo.child_lock_status` | |
| `image` | `map` | `getMapData` | rendered from the pixel grid, rooms, dock and robot positions |
| `event` | `cleaning` | derived from successive reads | event types such as `finished` and `error` |
| `update` | `firmware` | `get_latest_fw`, `get_fw_download_state`, `fw_download` | reads as the chime firmware entity of `custom_components/tapo_kasa/update.py` does, plus `fw_download` to install |
| `sensor` (diagnostic) | `signal_strength` | `get_device_info.rssi` | dBm, disabled by default |

## What the integration does today

Every robot vacuum that answers the UDP discovery is refused during
identification, before any account is asked for.

- `custom_components/tapo_kasa/client/probe.py`: `_identify` raises
  `TapoKasaUnsupportedError`, with the announced scheme in lower case in its
  `scheme` attribute, for any family in `_UNDRIVEN_FAMILIES`, whose only
  member is `SMART.TAPOROBOVAC`. Without that set, a robot announcing `AES`
  or `TPAP` with `is_support_https` true would match the camera rule of
  `_identify` (`https and scheme in _CAMERA_SCHEMES`) and be driven in the
  camera dialect, which it does not speak.
- `custom_components/tapo_kasa/config_flow.py`: `_async_identify` turns the
  error into the form error or abort reason `unsupported_device` ("The device
  or its login scheme is not supported", `strings.json`).
- When the UDP discovery stays silent, `async_probe` falls back to
  `_async_probe_http`, which sends the requests of `_HTTP_PROBES` in order:
  the discover request of the SPAKE2+ login, the first KLAP exchange and the
  AES handshake over plain HTTP on port 80, then the first request of the
  camera login over HTTPS on port 443. A robot listens on neither port, so
  the flow ends in `cannot_connect`. With port 4433 typed by the user, the
  camera login request reaches the robot over HTTPS and the plain HTTP
  requests are sent to a TLS port. Unconfirmed: how
  a robot answers the camera login request; unless it answers one of the
  codes in `_CAMERA_CODES` (`-40413`, `-40401`) or `-40211`, the flow ends in
  `unsupported_device`.
- If a robot ever reached the login step, `device_kind` of
  `custom_components/tapo_kasa/client/device.py` would refuse it: in the
  smart dialect only a family ending with `HUB` or containing `CHIME` has a
  kind.
- `custom_components/tapo_kasa/manifest.json` declares no DHCP matcher for
  the `E0:D3:62` vendor block or for the host names of the robots, so a
  robot is never offered by DHCP discovery.
- `TapoKasaEncryption` (`client/models.py`) has no member for the plain TLS
  channel of older firmware; its `PASSTHROUGH` member is the secure
  passthrough of the camera dialect.

Every feature of this document is **Not implemented**.

## What an implementation needs

1. **Identification.** Remove `SMART.TAPOROBOVAC` from `_UNDRIVEN_FAMILIES`
   only together with a rule that keeps robots in the smart dialect whatever
   scheme they announce over HTTPS (the camera rule must not catch them), and
   that picks port 4433 (`KLAP_HTTPS_PORT`) for them.
2. **Transports.** Add the plain TLS channel (login with the MD5 of the
   password, token in the query, factory-account fallback) as a new
   `TapoKasaEncryption` member and transport module; use the existing KLAP
   transport over HTTPS for KLAP firmware; extend `client/tpap.py` to the
   smart dialect with `tls` 2 on port 4433, and settle the meaning of `dac`
   and `noc`.
3. **Device kind.** Add a vacuum kind to `TapoKasaDeviceKind` and accept
   `SMART.TAPOROBOVAC` in `device_kind`.
4. **Negotiation.** Send `component_nego` (`SMART_COMPONENTS`, whose
   `id`/`ver_code` items the device layer already parses for hubs and
   chimes); decide each entity from the components.
5. **Catalogue of queries.** Add the reads of this document to
   `client/catalog.py`, grouped into the cycles of
   [Refresh strategy](#refresh-strategy); accept the nested shape of
   `getCleanStatus` of firmware 1.0.7.
6. **Writes.** Capture the write requests of the Tapo app first (see
   [Write requests](#write-requests)).
7. **Platforms.** Add `vacuum`, and `image` and `time` if the map and the
   quiet hours are exposed; extend `strings.json`, `icons.json` and the
   translations.
8. **Discovery.** Add a DHCP matcher for the robots once their host names
   are known, or for the `E0:D3:62` block with a model check.
9. **Tests.** Build anonymised answer sets of the three firmware versions
   described here under `tests/fixtures`.

## Unconfirmed points

- Numbers of `getVacStatus.status` (only 5 and 6 seen, docked) and of
  `getCleanStatus.clean_status` (0 and 3 seen).
- Numbers of the errors in `err_status`, and the meaning of `errorCode_id`,
  `prompt` and `promptCode_id`.
- Scales of `suction`, `cistern` and `clean_number`, and the values of
  `carpet_clean_prefer` and `dust_collection_mode`.
- Every write method: start, pause, resume, return to the dock, room, zone
  and point cleaning, settings, consumable reset, bin emptying, locate,
  manual drive.
- Unit of the consumable counters, of `clean_time` and `total_time`
  (minutes suspected), and of `clean_area` with `area_unit` 1.
- Meaning of `auto_change_map` with `ver_code` -1.
- Parameters of `getMapData` and the encoding of `map_data` (LZ4 suspected),
  the third item of the coordinate lists, the frame of `vertexs`,
  `floor_texture`, `carpet_strategy`, `global_cleaned`, `path_id`.
- Meaning of `lastest_day_record`, `start_type`, `task_type`, `info_num` and
  `message` in the records.
- Bit order of `week_day`, value of `mode` for a one-off rule, meaning of
  `alarm_min`, `cancel`, `invalid`, `clean_mode`, and whether the robot
  takes `schedule_mode`.
- Meaning of `dac` 1 and `noc` 1 in the TPAP announcement, and the
  certificate chain with `tls` 2.
- Which robots accept the factory account and the empty login on the plain
  TLS channel.
- Transport and components of the RV30 Max Plus, RV30C, RV30C Mop and RV50
  Pro Omni beyond what they announce.
- DHCP host names of the robots.
- How a robot answers the camera login request of the HTTP probe.
- Members of `get_next_event` with an enabled rule.
- Whether a local push channel exists.

## Related documents

- [Device catalogue](README.md)
- [protocols/discovery.md](../protocols/discovery.md): UDP discovery and its answer
- [protocols/transports.md](../protocols/transports.md): KLAP
- [protocols/tpap.md](../protocols/tpap.md): TPAP
- [protocols/requests.md](../protocols/requests.md): smart dialect, batches, paging, error codes
- [reference/smart-components.md](../reference/smart-components.md): components and general methods
- [reference/smart-api-schema.json](../reference/smart-api-schema.json): observed answer schemas of the three robots
- [integration/architecture.md](../integration/architecture.md): code organisation
