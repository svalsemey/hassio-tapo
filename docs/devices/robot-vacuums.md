# Robot vacuums

This document describes the Tapo robot vacuums and vacuum-mop combinations:
the RV20 Max Plus, the RV20 Mop Plus, the RV30, the RV30 Plus, the RV30 Max,
the RV30 Max Plus and its second generation, the RV30C and RV30C Mop, and
the RV50 Pro Omni. It covers what the robots do, how a client finds them,
the three transports they use depending on firmware, the components they
announce, every request and answer member known with its type and observed
values, the write requests, the quirks, the entities a Home Assistant
implementation would expose, and what the integration does with them today.

**Status: Not supported.** Version 0.0.1 of the integration refuses every
robot vacuum as soon as it identifies one (see
[What the integration does today](#what-the-integration-does-today)).

**How much is known.** The read side is known from complete answer sets of
four firmware versions, RV20 Max Plus EU hardware 1.0 on firmware 1.0.7 and
1.3.0, RV30 Max US hardware 1.0 on firmware 1.2.0 and RV30 UN hardware 1.0
on firmware 1.2.2, and from partial answer sets of the RV30 Plus US on
firmware 1.2.2 and the RV30 Max Plus EU on firmware 1.1.8, all captured
while the robot was docked. The state numbers, the suction and water levels,
the consumable lifetimes and the write requests (start, pause, resume,
return to the dock, room cleaning, go to a point, remote drive, settings,
schedules, consumable reset, emptying, locate) are known from robots driven
end to end by a client of the local network, among them an RV30 Max and an
RV30 Max Plus on firmware 1.3.3. The RV50 Pro Omni is known from its
transport and a few reads, the RV30 Max Plus second generation, the RV30C
and the RV30C Mop only by name and by the transport they announce, and the
RV20 Mop Plus by name and firmware only. The numbers that still need a
device are marked "Unconfirmed:" and gathered in
[Unconfirmed points](#unconfirmed-points).

**Requests that can wipe the maps.** Reading every method of a robot in one
go has deleted its maps and cleaning records on several firmware versions,
and setup and backup reads sent during a cleaning have deleted the maps, the
records and the backups of the Tapo app. A client sends only the reads of
[Refresh strategy](#refresh-strategy) and the writes a user asks for (see
[Quirks](#quirks)).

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
| RV20 Mop Plus | vacuum and mop | `SMART.TAPOROBOVAC` | EU, hw 1.0 | 1.1.3 | not known | not known | model and firmware only | Not supported |
| RV30 | vacuum and mop | `SMART.TAPOROBOVAC` | UN, hw 1.0 | 1.2.2 | plain JSON over TLS, port 4433 (`AES`) | no | complete answer set, with a map | Not supported |
| RV30 Plus | vacuum and mop, self-emptying dock | `SMART.TAPOROBOVAC` | US, hw 1.0 | 1.2.2 | plain JSON over TLS, port 4433 (`AES`) | no | partial answer set (no cleaning state or settings) | Not supported |
| RV30 Max | vacuum and mop | `SMART.TAPOROBOVAC` | US, hw 1.0 | 1.2.0 | KLAP over HTTPS, port 4433 | no | complete answer set | Not supported |
| RV30 Max | same | same | UN, hw 1.0 | 1.3.0, 1.3.3 | TPAP over TLS, port 4433 (`tls` 2) | not known | discovery (1.3.0); reads and writes driven end to end (1.3.3) | Not supported |
| RV30 Max Plus | vacuum and mop, self-emptying dock | `SMART.TAPOROBOVAC` | EU, hw 1.0 | 1.1.8 | plain JSON over TLS, port 4433 (`AES`) | no | partial answer set (no cleaning state or settings) | Not supported |
| RV30 Max Plus | same | same | EU | 1.3.0, 1.3.3 | TPAP over TLS, port 4433 (`tls` 2 on 1.3.0) | yes (pairing described for this model) | discovery and TLS (1.3.0); reads and writes driven end to end (1.3.3) | Not supported |
| RV30 Max Plus, second generation | same | `SMART.TAPOROBOVAC` | not known | 1.3.5 | TPAP over TLS, port 4433 (in-band answer `tls` 0, `dac` 1) | not known | transport only | Not supported |
| RV30C, RV30C Mop | vacuum; vacuum and mop | `SMART.TAPOROBOVAC` | not known | not known | plain JSON over TLS, port 4433 | not known | transport only | Not supported |
| RV50 Pro Omni | vacuum and mop, multi-function dock | `SMART.TAPOROBOVAC` | EU, hw 1.0 | 1.2.8 | TPAP over TLS, port 4433 (`tls` 2) | not known | discovery, a few reads | Not supported |

- The discovery answer carries the model with its sales region in
  parentheses (`RV20 Max Plus(EU)`, `RV30 Max(US)`, `RV30(UN)`);
  `get_device_info` gives the bare model (`RV20 Max Plus`, `RV30 Max`,
  `RV30`).
- `get_device_info.product_id` is `"1793"` on the RV20 Max Plus firmware
  1.3.0 and `"1794"` on the RV30 Max; the RV20 Max Plus firmware 1.0.7, the
  RV30 Max Plus firmware 1.1.8 and the RV30 and RV30 Plus firmware 1.2.2 do
  not send the member.
- "Plus" models come with a dock that empties the dust bin of the robot
  (component `dust_bucket`, seen on the RV20 Max Plus, the RV30 Plus and the
  RV30 Max Plus). "Omni" names a dock that also washes and dries the mop.
  Unconfirmed: the components the RV50 Pro Omni announces for its dock; on
  firmware 1.2.8 it answers `getAutoDustCollection` with `-1002` (unknown
  method). A `component_nego` answer of that model would confirm them.
- The snake-case `get_matter_setup_info` answers `-1002` (unknown method)
  on the RV30 Max on firmware 1.3.3 and on the RV50 Pro Omni on firmware
  1.2.8.
- Every model is a standalone Wi-Fi device: it is never the child of a hub
  and has no children.

## What a robot vacuum does

The functions below are those of the Tapo app for these robots. The sections
that follow give the request and member behind each one where it is known.

| Function | What the user does in the app | Component | Request known |
|---|---|---|---|
| Whole-home cleaning | start, pause, resume, stop, send back to the dock | `clean` | read: `getVacStatus`, `getCleanStatus`, `getCleanInfo`; write: `setSwitchClean`, `setRobotPause`, `setSwitchCharge` |
| Suction power | choose among quiet, standard, turbo, max (and ultra on some models) | `clean` | `getCleanAttr.suction`; write: `setCleanAttr` |
| Water level of the mop | choose the flow of water to the mop cloth, or none | `mop`, `clean` | `getCleanAttr.cistern`; write: `setCleanAttr` |
| Number of passes | clean each area once or several times | `clean` | `getCleanAttr.clean_number`; write: `setCleanAttr` |
| Carpet boost | raise the suction on carpets | `carpet_area` | `getCarpetClean.carpet_clean_prefer`; write: `setCarpetClean` |
| Room cleaning | clean chosen rooms, in a chosen order, with settings per room | `map`, `clean` | rooms in `getMapData.area_list[]`; write: `setSwitchClean` with `clean_mode` 3 |
| Zone cleaning and go to a point | clean a drawn rectangle, send the robot to a spot | `goto_point`, `map` | go to a point: `gotoPoint`; zone cleaning: Unconfirmed |
| No-go zones and virtual walls | draw areas and lines the robot avoids | `map` | `getMapData.area_list[]` of type `forbid` and `virtual_wall`; write: `setAreaInfo` |
| Several maps (floors) | keep up to several maps and switch automatically | `map`, `auto_change_map` | `getMapInfo`, `getAutoChangeMap`; write: `setMapInfo`, `setAutoChangeMap` |
| Map lock | freeze a map so that the robot does not edit it | `map_lock` | `getMapInfo.map_list[].map_locked`; write: `setMapInfo` |
| Cleaning direction | choose the direction of the passes in each room | `clean_angle` | `getMapData.area_list[].floor_texture`; write: `setAreaInfo` |
| Furniture | place furniture on the map | `furniture` | `getMapData.furniture_list[]` |
| Self-emptying | empty the robot's bin into the dock after cleaning, or on demand | `dust_bucket` | `getDustCollectionInfo`, `getAutoDustCollection`; write: `setDustCollectionInfo`, `setSwitchDustCollection` |
| Mop detection | know whether the mop plate is fitted | `mop` | `getMopState.mop_state` |
| Consumables | follow the wear of brushes, filter, sensors, contacts, mop cloth, and reset after a change | `consumables` | `getConsumablesInfo`; write: `resetConsumablesTime` |
| Battery | charge level, return to charge and resume | `battery`, `continue_breakpoint_sweep` | `getBatteryInfo` |
| Cleaning history | last cleanings and totals | `clean` | `getCleanRecords` |
| Schedules | start cleanings at set times with their own settings | `schedule` | `get_schedule_rules`; write: `addScheduleRule`, `editScheduleRule`, `removeScheduleRules` |
| Do not disturb | quiet period during which the robot does not start or speak | `do_not_disturb` | `getDoNotDisturb`; write: `setDoNotDisturb` |
| Voice and volume | voice pack, prompt volume, find my robot | `speaker` | `getVolume`, `getCurrentVoiceLanguage`; write: `setVolume`, `playSelectAudio` |
| Child lock | disable the buttons on the robot | `button_and_led` | `getChildLockInfo`; write: `setChildLockInfo` |
| Remote drive | steer the robot by hand | `direction_control` | write: `directionControl` |
| Area unit | square metres, square feet or ping in the app | `clean` | `getAreaUnit`; write: `setAreaUnit` |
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
its scheme; none announces a control channel on plain HTTP port 80. The
answers of the RV30 Max Plus on firmware 1.1.8 and of the RV30 and RV30 Plus
on firmware 1.2.2 have the shape of the RV20 Max Plus 1.0.7 answer (`AES`,
no `protocol_version`, no `lv`, no `tpap`); those of the RV30 Max on
firmware 1.3.0 and 1.3.3, of the RV30 Max Plus on firmware 1.3.0 and of the
RV50 Pro Omni on firmware 1.2.8 carry the `mgt_encrypt_schm` and `tpap`
members of the RV20 Max Plus 1.3.0 answer, with the same values.

### DHCP

The robots seen use MAC addresses of several vendor blocks: `B0:19:21`
(RV20 Max Plus), `7C:F1:7E` (RV30 Max), `60:83:E7` and `BC:07:1D` (RV30 Max
Plus), `AC:15:A2` (RV30 and RV30 Plus) and `E0:D3:62`. Plugs, bulbs and
cameras share such blocks, so a MAC address alone does not tell a robot: a
client that is offered an address by DHCP confirms the family through the
UDP identification (`device_type` `SMART.TAPOROBOVAC`) before it offers the
device as a robot. Unconfirmed: the DHCP host name the robots send; a DHCP
request of a robot would confirm whether a host name pattern can be matched
as well.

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
| `AES` | `is_support_https` true, no `lv` | plain JSON over TLS with a login token | RV20 Max Plus 1.0.7, RV30 1.2.2, RV30 Plus 1.2.2, RV30 Max Plus 1.1.8, RV30C, RV30C Mop | [below](#plain-json-over-tls) |
| `KLAP` | `is_support_https` true, no `lv` | KLAP version 2 over HTTPS | RV30 Max 1.2.0 | [protocols/transports.md](../protocols/transports.md) |
| `TPAP` | `lv` 2, `tpap.tls` 2, `tpap.port` 4433, `tpap.pake` `[2]`, `tpap.dac` 1, `tpap.noc` 1 | TPAP (SPAKE2+ login, then AES-CCM frames) over TLS | RV20 Max Plus 1.3.0, RV30 Max 1.3.0 and 1.3.3, RV30 Max Plus 1.3.0 and 1.3.3, RV30 Max Plus second generation 1.3.5, RV50 Pro Omni 1.2.8 | [below](#tpap-over-tls) and [protocols/tpap.md](../protocols/tpap.md) |

`encrypt_type` `AES` does not mean the RSA and AES secure passthrough of
plugs here: on a vacuum it names the plain TLS channel below. A client must
decide by family and by `is_support_https`, not by the scheme alone.

A firmware update moves a robot from one transport to another (see
[Firmware differences](#firmware-differences)): on an RV30 Max on firmware
1.3.0, a KLAP login over HTTPS on port 4433 fails.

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

The TPAP firmware of the robots announces `tls` 2 in the UDP discovery
answer, which means that the TPAP exchange runs inside TLS on port 4433
(`tls` 0 is plain HTTP on port 80 for plugs and switches, `tls` 1 is HTTPS on
port 443 for cameras), with `dac` 1 and `noc` 1, two flags that some plug and
switch firmware also sets (KP125M 1.4.1, P110M FR 1.4.1, S505D 1.4.0) and
other plug firmware leaves at 0. The SPAKE2+ login with `pake` suite 2 uses
the account password; the exchange is described in
[protocols/tpap.md](../protocols/tpap.md).

- **TLS.** With `tls` 2 a robot serves TLS 1.2 only (TLS 1.3 is refused),
  with ECDHE-ECDSA suites, asks for no client certificate, and presents a
  certificate named after its model with region, signed by a
  `SMART.TAPOROBOVAC CA` intermediate under the
  `TP-LINK SYSTEMS DEVICE ROOT CA`. A client can therefore check the chain of
  the robot against that root.
- **`dac` and `noc`.** `dac` 1 means that the device can prove its identity
  with a device attestation certificate: a client that adds a random
  `dac_nonce` to `pake_share` gets back `dac_ca` and `dac_ica` (the device
  and intermediate certificates, base64 of PEM text) and `dac_proof`, an
  ECDSA SHA-256 signature over the SPAKE2+ shared key followed by the nonce;
  the chain leads to a TP-Link device root. The client presents no
  certificate: the SPAKE2+ login with suite 2 and the account password
  succeeds on devices announcing `dac` 1 and `noc` 1, the RV30 Max on
  firmware 1.3.3 and the RV50 Pro Omni on firmware 1.2.8 among them.
  Unconfirmed: what `noc` 1 offers a client.
- **In-band `tls`.** The robot also answers the in-band `discover` request,
  sent over HTTPS to port 4433, and that answer may carry another `tls` than
  the UDP answer: an RV50 Pro Omni on firmware 1.2.8 announces `tls` 2 over
  UDP and answers `tls` 0 in band, and an RV30 Max Plus of the second
  generation on firmware 1.3.5 answers `tls` 0 with `dac` 1 and port 4433 in
  band. Both accept only TLS on port 4433: a plain HTTP request to that port
  is dropped, the robot closing the connection without an answer. The
  in-band value never weakens a channel already on TLS: a client keeps TLS,
  and keeps checking the chain against the TP-Link device root, whatever
  `tls` the in-band answer gives.
- **Failed logins.** After failed logins, `pake_register` answers `-2402`
  with `error_info` `{"lockedMinute": <minutes>, "failedAttempts": <n>,
  "remainAttempts": <n>}` (seen: 0, 4 and 11 on an RV30 Max Plus on firmware
  1.3.0): the count of failed logins and of the attempts left. A client that
  gets it does not retry the login at once. Unconfirmed: that logins are
  suspended for `lockedMinute` minutes once no attempt is left, after about
  15 failures (4 + 11).

### Credentials

The robots use the Tapo account e-mail and password the robot was bound
with in the Tapo app. The factory account `test@tp-link.net` / `test`
applies to the plain TLS channel of unbound robots only. Unconfirmed:
whether the "Third-Party Compatibility" setting of the Tapo app changes what
a TPAP firmware offers to local clients. Unconfirmed: that a robot accepts
only the account that set it up and refuses an account it was shared with,
even with the right password.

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
  (`getVacStatus`, `getCleanInfo`, `getMapInfo`...); the writes have names
  of their own, listed in [Write requests](#write-requests).

The robots have no children: there is no `control_child` relay.

`get_inherit_info` and `qs_component_nego` are setup methods: a client never
sends them, nor any other setup, inherit, commissioning or backup method (see
[Quirks](#quirks)).

## Components

`component_nego` (no parameters) answers `component_list[]`, each item
being `{id: string, ver_code: integer}`. The general components are
described in [reference/smart-components.md](../reference/smart-components.md);
this table lists what each one means on a robot, with the versions seen.

| Component | RV20 Max Plus 1.0.7 | RV20 Max Plus 1.3.0 | RV30 Max 1.2.0 | RV30 Max Plus 1.1.8 | RV30, RV30 Plus 1.2.2 | Function on a robot | Read requests |
|---|---|---|---|---|---|---|---|
| `device` | 1 | 1 | 1 | 1 | 1 | identity | `get_device_info` |
| `firmware` | 1 | 1 | 1 | 1 | 1 | firmware update | `get_latest_fw`, `get_fw_download_state` |
| `quick_setup` | 1 | 1 | 1 | 1 | 1 | setup by the app | `qs_component_nego`, never sent by a client (see [Quirks](#quirks)) |
| `inherit` | 1 | 1 | 1 | 1 | 1 | settings carried over after a reset | `get_inherit_info`, never sent by a client (see [Quirks](#quirks)) |
| `iot_cloud` | 1 | 1 | 1 | 1 | 1 | cloud binding | none |
| `time` | 1 | 1 | 1 | 1 | 1 | clock | `get_device_time` |
| `device_local_time` | 1 | 1 | 1 | 1 | 1 | local time of the robot | none (Unconfirmed) |
| `wireless` | 1 | 1 | 1 | 1 | 1 | Wi-Fi | `get_wireless_scan_info` |
| `ble_whole_setup` | 1 | 1 | 1 | 1 | 1 | setup over Bluetooth | none |
| `schedule` | 3 | 3 | 3 | 3 | 3 | cleaning schedules with cleaning settings per rule | `get_schedule_rules`, `get_next_event` |
| `clean` | 3 | 3 | 3 | 3 | 2 | cleaning state, settings, records | `getVacStatus`, `getCleanStatus`, `getCleanInfo`, `getCleanAttr`, `getCleanRecords`, `getAreaUnit` |
| `clean_percent` | 1 | 1 | 1 | 1 | absent | cleaning progress | `getCleanInfo.clean_percent`, absent without the component |
| `clean_angle` | 1 | 1 | 1 | 1 | absent | cleaning direction of each room | `getMapData.area_list[].floor_texture` |
| `carpet_area` | 1 | 1 | 1 | 1 | absent | carpet detection and carpet boost | `getCarpetClean` |
| `charge_pose_clean` | 1 | 1 | 1 | 1 | 1 | Unconfirmed: cleaning around the dock | none known |
| `continue_breakpoint_sweep` | 1 | 1 | 1 | 1 | 1 | recharge and resume where the cleaning stopped | none known |
| `battery` | 1 | 1 | 1 | 1 | 1 | charge level | `getBatteryInfo` |
| `consumables` | 2 | 2 | 2 | 2 | 2 | wear of the consumables | `getConsumablesInfo` |
| `dust_bucket` | 1 | 1 | absent | 1 | RV30: absent; RV30 Plus: 1 | self-emptying dock | `getDustCollectionInfo`, `getAutoDustCollection` |
| `mop` | 1 | 1 | 1 | 1 | 1 | mop plate | `getMopState` |
| `map` | 2 | 2 | 2 | 2 | 3 | maps, rooms, zones | `getMapInfo`, `getMapData` |
| `auto_change_map` | -1 | -1 | 2 | 2 | 2 | switch maps automatically (several floors) | `getAutoChangeMap` |
| `map_lock` | 1 | 1 | 1 | 1 | absent | lock a map against edits | `getMapInfo.map_list[].map_locked` |
| `map_cloud_backup` | 1 | 1 | 1 | 1 | 1 | map backup in the cloud | none |
| `furniture` | 1 | 1 | 1 | 1 | 1 | furniture on the map | `getMapData.furniture_list` |
| `goto_point` | 1 | 1 | 1 | 1 | 1 | send the robot to a point | none (write: `gotoPoint`) |
| `direction_control` | 1 | 1 | 1 | 1 | 1 | manual drive | none (write: `directionControl`) |
| `no_pose_config` | 1 | 1 | 1 | 1 | absent | Unconfirmed | none known |
| `do_not_disturb` | 1 | 1 | 1 | 1 | 1 | quiet hours | `getDoNotDisturb` |
| `speaker` | 3 | 3 | 3 | 3 | 3 | voice prompts, volume, locate | `getVolume`, `getCurrentVoiceLanguage` |
| `button_and_led` | 1 | 1 | 1 | 1 | 1 | buttons of the robot (child lock) | `getChildLockInfo` |
| `dev_log` | 1 | 1 | 1 | 1 | 1 | device log upload | none |
| `matter` | absent | 3 | absent | absent | absent | Matter | not captured |

- The RV20 Max Plus announces 32 components on firmware 1.0.7 and 33 on
  firmware 1.3.0 (`matter` added); the RV30 Max announces 31 (no
  `dust_bucket`, no `matter`); the RV30 Max Plus announces 32 on firmware
  1.1.8 (those of the RV20 Max Plus 1.0.7, with `auto_change_map` at
  version 2). The RV30 announces 26 and the RV30 Plus 27 on firmware 1.2.2:
  `clean` at version 2 and `map` at version 3, no `carpet_area`,
  `clean_angle`, `clean_percent`, `map_lock` or `no_pose_config`, and
  `dust_bucket` on the RV30 Plus only. The RV50 Pro Omni on firmware 1.2.8
  lists `goto_point` and `direction_control` at version 1.
- Members follow the components and the firmware: the RV30 on firmware 1.2.2
  answers `getCleanStatus` without `is_relocating`, `getCleanInfo` without
  `clean_percent` and `getMapData` without `map_locked`, while it still
  answers `getCarpetClean`. A client accepts the absence of any member and
  decides each entity from the components and from the members present.
- `auto_change_map` has `ver_code` -1 on the RV20 Max Plus, while
  `getAutoChangeMap` still answers. Unconfirmed: whether -1 means that the
  feature is present but switched off by the firmware (the RV20 Max Plus
  answers `auto_change_map: false`, the RV30 Max with version 2 answers
  `true`); a robot with several maps would confirm it.
- `qs_component_nego` (no parameters) answers the components needed before
  the robot is bound: `ble_whole_setup`, `firmware`, `inherit`, `iot_cloud`,
  `quick_setup`, all at version 1, and `extra_info.device_model` (bare model)
  and `extra_info.device_type` (`SMART.TAPOROBOVAC`). It is a setup method,
  which a client does not send (see [Quirks](#quirks)).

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
| `status` | integer | `5` (RV20 Max Plus 1.0.7 and RV30 1.2.2, docked, battery 75 % on the RV20 Max Plus), `6` (RV20 Max Plus 1.3.0, RV30 Max and RV30 Max Plus 1.1.8, docked at 100 %); `1`, `3`, `4`, `7`, `11` on robots at work | state of the robot, see below |
| `err_status` | list of integers | `[0]` | current errors; `[0]` means no error (see [Errors](#errors)) |
| `errorCode_id` | list of integers | one item: `0`, or a large integer of the size of a time stamp | identifier of the error occurrence (Unconfirmed) |
| `prompt` | list of integers | empty | notice codes, empty when there is none, see below |
| `promptCode_id` | list of integers | empty | one identifier per item of `prompt`, new each time a notice is raised |

The numbers of `getVacStatus.status`: 0 idle (standby), 1 cleaning, 2
building a map, 3 under remote control, 4 going home, 5 charging, 6 charged,
7 paused, 11 going to a point; seen on a robot after a start (1), a pause
(7), a return to the dock (4, then 5 and 6), a remote drive (3) and a
go-to-point request (11). An error is not a status number: it shows in
`err_status`. Unconfirmed: 8 (sleeping, or stopped away from the dock), 9
emptying the bin, 10 map building paused, 12 going to a point paused, 13
exploring, 14 exploring paused, and 15 to 19 the mop washing, drying,
fitting and removal and the hair cutting of an Omni dock.

`prompt` lists the notices the Tapo app shows and the robot speaks. A new
identifier in `promptCode_id` marks a new notice, so a client reports each
notice once even while its code stays in the list. Codes: 1 and 2 battery
too low to start, 3 mop fitted, 4 mop removed, 5 emptying the bin, 6
cleaning finished, 7 low battery, returning to charge, 9 charged, resuming,
11 dust bag full, 12 dust bag missing, 13 dust duct blocked, 18 recharged,
returning to where it stopped, 20 bin emptied, 21 part of the area
unreachable, 22 relocation failed, building a new map, 23 started in a no-go
zone, 30 stuck for too long, 33 water tank empty. Unconfirmed: the codes not
seen on a robot.

### getCleanStatus

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `clean_status` | integer | `0`, `3` | the kind of the current or last task, numbered as `clean_mode`: 0 whole home, 1 whole home with per-room settings, 2 spot, 3 rooms, 4 zones, 5 saved preset (Unconfirmed: 0 and 3 only seen) |
| `is_working` | boolean | `false` | a cleaning task is running |
| `is_mapping` | boolean | `false` | the robot is building a map |
| `is_relocating` | boolean | `false` | the robot is locating itself on the map; absent on the RV30 on firmware 1.2.2 |

On firmware 1.0.7 of the RV20 Max Plus the four members are nested one level
deeper, under a member named `getCleanStatus`:
`{"getCleanStatus": {"clean_status": 0, "is_working": false, ...}}`. A client
must accept both shapes.

### getCleanInfo

The current or last cleaning task:

| Member | Type | Values seen | Unit |
|---|---|---|---|
| `clean_time` | integer | 0, 5, 56 | minutes |
| `clean_area` | integer | 0, 5, 59 | the unit of `getAreaUnit` |
| `clean_percent` | integer | 1, 100 | percent of the task done (component `clean_percent`; absent on the RV30 on firmware 1.2.2, which lacks the component) |

## Cleaning settings

### getCleanAttr

The settings the next whole-home cleaning uses. No parameters, or
`{"type": "global"}`, which answers the same members.

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `suction` | integer | `1`, `2` | suction level |
| `cistern` | integer | `0`, `1`, `2` | water flow to the mop |
| `clean_number` | integer | `1`, `3` | number of passes |

- Suction levels: 1 quiet, 2 standard, 3 turbo, 4 max, 5 ultra (ultra on the
  models that offer it); 1 and 2 seen.
- Water levels: 0 off, 1 low, 2 medium, 3 high; 0, 1 and 2 seen.
- Number of passes: 1 to 3; 1 and 3 seen.
- The settings are written with `setCleanAttr` and the changed members with
  `"type": "global"`, for example `{"suction": 3, "type": "global"}` (see
  [Write requests](#write-requests)).
- Rooms of a map carry their own `suction`, `cistern` and `clean_number`
  (see [Maps, rooms and zones](#maps-rooms-and-zones)), and so does each
  schedule rule (see [Schedules](#schedules)); the value `-1` in a room means
  "use the general setting".

### getCarpetClean

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `carpet_clean_prefer` | string | `boost`, `normal` | behaviour on carpets: `boost` raises the suction, `normal` keeps it; both seen, and both written with `setCarpetClean`. Unconfirmed: a carpet-avoiding value on mop robots |

### getAreaUnit

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `area_unit` | integer | `0` (EU and UN robots), `1` (US robot) | unit of the areas the robot reports: 0 = square metres, 1 = square feet, 2 = ping (the Taiwanese unit of about 3.3 square metres); set with `setAreaUnit` |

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
Plus, RV30 Plus, RV30 Max Plus). Two reads, without parameters:

| Request | Member | Type | Values seen | Meaning |
|---|---|---|---|---|
| `getDustCollectionInfo` | `auto_dust_collection` | boolean | `true` | the dock empties the robot after each cleaning |
| `getDustCollectionInfo` | `dust_collection_mode` | integer | `0` | how often the dock empties the robot: 0 smart, 1 light, 2 balanced, 3 max; written with `setDustCollectionInfo` and the whole object of the read |
| `getAutoDustCollection` | `auto_dust_collection` | integer | `1` | same setting as an integer (1 = on) |

- Both settings are written together: `setDustCollectionInfo` takes the
  whole object `getDustCollectionInfo` answered, with the changed member,
  for example `{"auto_dust_collection": true, "dust_collection_mode": 2}`.
- The cleaning records say whether the dock emptied the robot after each
  task (`record_list[].dust_collection`). The dock empties the robot at once
  on `setSwitchDustCollection` with `{"switch_dust_collection": true}`.
- The RV50 Pro Omni on firmware 1.2.8 answers `getAutoDustCollection` with
  `-1002` (unknown method).

## Mop

`getMopState` (no parameters) answers `mop_state` (boolean): whether the mop
plate is fitted (`true` on the RV30 on firmware 1.2.2, `false` on the other
robots seen). The water flow is `getCleanAttr.cistern`; mop cloth wear is
`getConsumablesInfo.rag_time`. Unconfirmed: whether a robot with the mop
fitted refuses to clean carpets or changes its route by itself.

## Consumables

`getConsumablesInfo` (no parameters, component `consumables` version 2)
answers one counter per consumable part. All are integers that grow with use
and go back to 0 when the part is replaced and its counter is reset.

| Member | Part | Values seen (RV30 Max) | Lifetime | Name in `reset_list` |
|---|---|---|---|---|
| `roll_brush_time` | main (roller) brush | 2719 | 400 hours | `roll_brush` |
| `edge_brush_time` | side brush | 2743 | 200 hours | `edge_brush` |
| `main_brush_lid_time` | cover of the main brush | 2462 | Unconfirmed | Unconfirmed |
| `filter_time` | dust bin filter | 287 | 200 hours | `filter` |
| `sensor_time` | cliff and obstacle sensors (cleaning) | 935 | 30 hours | `sensor` |
| `charge_contact_time` | charging contacts (cleaning) | 660 | 30 hours | `charge_contact` |
| `rag_time` | mop cloth | 0 | Unconfirmed | `rag` |

- The counters are minutes of use.
- Lifetimes used for the remaining life: main brush 400 hours, side brush
  200 hours, filter 200 hours, sensors 30 hours, charging contacts 30 hours.
  The remaining life is the lifetime minus the counter. Unconfirmed: a
  lifetime for the cover of the main brush and the mop cloth.
- Resetting a counter is `resetConsumablesTime` with
  `{"reset_list": [<part>]}`, the part being the member name without `_time`
  (`roll_brush`, `edge_brush`, `filter`, `sensor`, `charge_contact`, `rag`).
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
| `map_list[].map_locked` | integer | `0` | 0 unlocked, 1 locked from the app, 2 locked by the robot itself (component `map_lock`); set with `setMapInfo` and one `map_list` item holding `map_id` and `map_locked` (true or false) |
| `map_list[].auto_area_flag` | boolean | `false`, `true` | rooms were split automatically |
| `map_list[].global_cleaned` | integer | `-1` | Unconfirmed |
| `map_list[].rotate_angle` | integer, degrees | 0, 270 | rotation of the map in the app display |
| `map_list[].update_time` | integer, epoch seconds | | last change |

- The members of an item follow the map and the components: the RV30 on
  firmware 1.2.2, whose only map was not saved yet (`is_saved` false), sends
  no `map_name`, `map_locked` or `global_cleaned`.
- The robot switches to another stored map on `setMapInfo` with
  `{"current_map_id": <map_id>}`, and the automatic switch is written with
  `setAutoChangeMap` and `{"auto_change_map": <boolean>}`.

### getMapData

The request takes the map identifier, `{"map_id": <id>}` (with `"type": 0`
accepted alongside), to read any stored map; without parameters it
describes the current map. A map identifier the robot does not hold answers
`-3016`. Unconfirmed: that a robot without any map answers `-3016` as well.
The members below were seen on the RV30 Max on firmware 1.2.0, which had
three maps, and on the RV30 on firmware 1.2.2, whose map had no rooms.

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `map_id` | integer, epoch seconds | | map described |
| `map_name` | string, base64 | | name; absent for a map not saved yet |
| `map_hash` | string, 32 hex characters | | changes when the map changes (Unconfirmed: MD5 of the map) |
| `map_locked` | integer | `0` | locked flag, as in `getMapInfo`; absent on the RV30 on firmware 1.2.2, which lacks the component `map_lock` |
| `version` | string | `LDS` | |
| `width`, `height` | integer, pixels | 220 and 303, 245 and 214 | size of the pixel grid |
| `resolution` | integer | `50` | size of a pixel |
| `resolution_unit` | string | `mm` | unit of `resolution`: one pixel is 50 mm |
| `bitnum` | integer | `8` | bits per pixel |
| `pix_len` | integer | 66 660, 52 430 | number of pixels (`width` × `height`) |
| `pix_lz4len` | integer | 6 826, 6 387 | length of the compressed pixel data |
| `map_data` | string | | pixel grid: base64 of the LZ4 block-compressed grid of `pix_len` bytes, one byte per pixel, compressed to `pix_lz4len` bytes; the pixels of a room hold the room `id` |
| `bit_list.clean` | integer | `255` | pixel value of cleaned floor |
| `bit_list.none` | integer | `127` | pixel value of unknown space |
| `bit_list.barrier` | integer | `0` | pixel value of walls and obstacles |
| `bit_list.auto_area` | list of 2 integers | 0 to 100 | range of the pixel values that number the rooms (Unconfirmed) |
| `auto_area_flag` | boolean | `false`, `true` | rooms split automatically |
| `real_origin_coor`, `real_vac_coor`, `real_charge_coor` | list of 3 integers | -9563 to 1599 | origin of the map, robot and dock, as x and y in millimetres, then a third item |
| `origin_coor`, `vac_coor`, `charge_coor` | list of 3 integers | -191 to 359 | the same in pixels: for the robot and the dock, (millimetres − `real_origin_coor`) / `resolution`, truncated; for the origin, `real_origin_coor` / `resolution`, truncated towards zero. The third item is the one of the millimetre list (0 to 359 seen; Unconfirmed: a heading in degrees) |
| `goto_point` | list of 2 integers | `[-836, 2780]` | target of a go-to-point request, in millimetres (Unconfirmed: that it is the last `gotoPoint` target); absent on the RV30 Max on firmware 1.2.0 |
| `path_id` | integer | 112, 122 | identifier of the last cleaning path (Unconfirmed) |
| `furniture_list` | list | empty | furniture placed on the map (component `furniture`; item shape unknown) |
| `area_list[]` | list of objects | 0 and 13 items | rooms, zones and lines of the map, see below |

`area_list[]` items:

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `id` | integer | 2 to 501 | identifier within the map |
| `type` | string | `room`, `area`, `forbid`, `virtual_wall`, `carpet_rectangle` | room; zone; no-go zone; virtual wall; carpet drawn by the user |
| `name` | string, base64 | | room name |
| `vertexs` | list of `[x, y]` integer pairs | 2 or 4 points, -4122 to 6816 | outline: 4 corners for rectangles, 2 ends for a virtual wall, in millimetres in the frame of `real_vac_coor` and `real_origin_coor` |
| `color` | integer | 1 to 5 | colour index of the room in the app |
| `suction` | integer | `-1`, `2` | suction level for the room; `-1` = general setting |
| `cistern` | integer | `-1`, `1` | water level for the room; `-1` = general setting |
| `clean_number` | integer | `1` | passes for the room |
| `floor_texture` | integer | `-1`, `0`, `90` | cleaning direction of the room (component `clean_angle`): -1 the robot's own pattern, 0 or 90 one of the two directions of the map frame |
| `carpet_strategy` | integer | `11` | behaviour on this carpet (Unconfirmed) |

- Rooms are cleaned with `setSwitchClean` and `{"clean_mode": 3,
  "clean_on": true, "clean_order": true, "force_clean": false, "map_id":
  <id>, "room_list": [<room id>, ...], "start_type": 1}`, the rooms in their
  cleaning order. Unconfirmed: the parameters of a zone cleaning
  (`clean_mode` 4 with an `area_list` of rectangles in millimetres).
- The robot goes to a point with `gotoPoint` and `{"switch": true, "point":
  [x, y]}` in millimetres (`switch` false cancels), during which its status
  is 11.
- Rooms, no-go zones, virtual walls and carpets are written with
  `setAreaInfo` and `{"map_id": <id>, "type_list": [<types>], "area_list":
  [...]}`: the robot replaces every area of the types listed with the items
  of `area_list` (an empty list clears them), and may renumber their `id`.
  The cleaning direction of a room is written the same way, with
  `type_list` `["room"]` and every room of the map, since the call replaces
  all rooms.

## Cleaning records

`getCleanRecords` (no parameters):

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `total_time` | integer | 77, 2510, 13 843 | total cleaning time, minutes |
| `total_area` | integer | 47, 2304, 10 739 | total cleaned area, in the unit of `getAreaUnit` |
| `total_number` | integer | 3, 85, 687 | number of cleanings |
| `lastest_day_record` | list of 4 integers | `[0, 0, 0, 0]`, `[1772315795, 40, 29, 12]` | the latest day with cleanings: start time stamp of its last cleaning, total minutes and total area of that day, and the number of cleanings that day (the spelling `lastest` is the device's); a robot without records answers `[0, 0, 0, 0]` |
| `record_list_num` | integer | 0, 3, 15 | number of records in `record_list` |
| `record_list[]` | list of objects | at most 15 | recent cleanings, see below |

`record_list[]` items:

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `record_index` | integer | 0 to 14 | position of the record in a ring of at most 15 |
| `timestamp` | integer, epoch seconds | | start of the cleaning |
| `clean_time` | integer | 1 to 78 | duration, minutes |
| `clean_area` | integer | 1 to 68 | area, in the unit of `getAreaUnit` |
| `map_id` | integer | | map used |
| `dust_collection` | boolean | `false`, `true` | the dock emptied the robot afterwards |
| `error` | integer | 0 to 3 | how the cleaning ended: 0 without an error (Unconfirmed: the meaning of 1 to 3) |
| `start_type` | integer | 0, 1, 4 | what started it: 0 the button of the robot, 1 the app, 4 a schedule; other values exist |
| `task_type` | integer | 0 to 4 | kind of cleaning (Unconfirmed: whole home, rooms, zone, spot) |
| `info_num` | integer | 0 to 3 | Unconfirmed |
| `message` | integer | 0, 1 | Unconfirmed |

- `record_list` is a ring: each new record takes the next index and the
  index wraps after 14, so the list is not in time order. The newest record
  is the one with the greatest `timestamp` (index 7 of 15 on the RV30 Max on
  firmware 1.2.0, index 11 of 15 on the RV30 on firmware 1.2.2, the last of
  3 on the RV20 Max Plus on firmware 1.0.7).
- `lastest_day_record` describes a day, not a cleaning: after 12 cleanings in
  one day the RV30 on firmware 1.2.2 answers `[1772315795, 40, 29, 12]`,
  where 1772315795 is the start of its newest record and 40, 29 and 12 are
  the sums of `clean_time` and `clean_area` and the count of the 12 records
  of that day. It matches the newest record only on a day with a single
  cleaning. The last cleaning is read from the newest record.

## Schedules

`get_schedule_rules` (component `schedule` version 3) takes
`{"start_index": 0}` and answers a page of rules (see the paging rules in
[protocols/requests.md](../protocols/requests.md)). A robot also takes
`{"start_index": 0, "schedule_mode": ""}` and answers the same page.

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `enable` | boolean | `false`, `true` | schedules enabled as a whole |
| `schedule_rule_max_count` | integer | `32` | most rules the robot keeps |
| `start_index` | integer | `0` | first rule of the page |
| `sum` | integer | 0, 1 | number of rules |
| `rule_list[].id` | string | `S1` | rule identifier |
| `rule_list[].enable` | boolean | `true` | rule enabled |
| `rule_list[].mode` | string | `repeat` | repeating rule; a one-off rule has the mode `once` with its `year`, `month` and `day`, which a robot was seen to store on another date than the one sent |
| `rule_list[].week_day` | integer, bit field | `62` | days: bit 0 Sunday to bit 6 Saturday (62 = Monday to Friday) |
| `rule_list[].s_min` | integer, minutes after midnight | `515` (08:35) | start time, counted in the time zone of the robot |
| `rule_list[].day`, `month`, `year` | integer | 21, 1, 2025 | date of a one-off rule, or of the creation of a repeating one (Unconfirmed) |
| `rule_list[].alarm_min` | integer | `0` | Unconfirmed |
| `rule_list[].start_remind` | boolean | `true` | the app is notified when the rule starts (Unconfirmed) |
| `rule_list[].cancel` | boolean | `false` | the next run is skipped (Unconfirmed) |
| `rule_list[].invalid` | integer | `0` | the rule no longer applies, for example after a map change (Unconfirmed) |
| `rule_list[].clean_attr.suction` | integer | `2` | suction level for this rule |
| `rule_list[].clean_attr.cistern` | integer | `2` | water level |
| `rule_list[].clean_attr.clean_number` | integer | `1` | passes |
| `rule_list[].clean_attr.clean_mode` | integer | `0` | what the rule cleans, numbered as for `setSwitchClean`: 0 whole home, 3 rooms (with `room_list` and `map_id`), 5 a saved preset (with `custom_rule_id`) |
| `rule_list[].clean_attr.clean_order` | boolean | `false` | rooms cleaned in the user's order |

- Rules are written with `addScheduleRule` and the rule without `id`
  (`enable`, `mode`, `week_day`, `s_min`, `start_remind`, `alarm_min`,
  `clean_attr`), which answers `{"id": "S1"}`; `editScheduleRule` takes the
  whole rule with its `id` and refuses a partial one with `-1008`;
  `removeScheduleRules` takes `{"remove_all": <boolean>, "rule_list":
  [<id>, ...]}`.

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

A schedule rule whose start falls inside the period is accepted and stored,
but the robot does not start it. The period is written with
`setDoNotDisturb` and the whole object of the read, with the changed
members. Unconfirmed: what else the period changes (voice prompts,
automatic resume after charging, emptying by the dock).

## Voice, volume and locate

| Request | Member | Type | Values seen | Meaning |
|---|---|---|---|---|
| `getVolume` | `volume` | integer, percent | 60, 84, 85 | prompt volume, 0 to 100 |
| `getCurrentVoiceLanguage` | `name` | string, hexadecimal | | identifier of the voice pack in use |
| `getCurrentVoiceLanguage` | `version` | integer | 1, 2 | version of the voice pack |

The volume is written with `setVolume` and `{"volume": <0 to 100>}`. "Find my
robot" makes the robot speak (component `speaker`): it is `playSelectAudio`
with `{"audio_type": "seek_me"}`; the only other value accepted is `test`.

## Child lock

`getChildLockInfo` (no parameters, component `button_and_led`) answers
`child_lock_status` (boolean): the buttons of the robot are disabled. It is
written with `setChildLockInfo` and `{"child_lock_status": <boolean>}`.

## Firmware, clock, Wi-Fi and other general methods

These snake-case methods behave as on every smart device; their members are
in [reference/smart-components.md](../reference/smart-components.md). The
last two are setup reads: they are listed for completeness, and a client
never sends them, nor any other setup, inherit, commissioning, Matter setup
or map backup method (see [Quirks](#quirks)).

| Request | Parameters | Robot specifics |
|---|---|---|
| `get_device_time` | none | `timestamp` (epoch seconds), `time_diff` (minutes), `region` (IANA zone) |
| `get_latest_fw` | none | `type` 0, `need_to_upgrade` false on the robots seen; `fw_size`, `fw_ver`, `release_date`, `release_note`, `hw_id`, `oem_id` |
| `get_fw_download_state` | none | `status` 0, `download_progress` 0, `reboot_time` 5, `upgrade_time` 5, `auto_upgrade` false |
| `get_wireless_scan_info` | `{"start_index": 0}` | `ap_list[]` of `{ssid (base64), key_type ("wpa2_psk"), signal_level (1 to 3)}`, `wep_supported` true, `start_index`, `sum` |
| `get_inherit_info` | none | `{"inherit_status": true}` on the RV30 Max; success without `result` on the RV20 Max Plus. Never sent by a client |
| `qs_component_nego` | none | see [Components](#components). Never sent by a client |

## Write requests

The writes below are those of the Tapo app, sent by clients of the local
network to robots in use. Several of them do not follow the naming of the
reads: pause, return to the dock, locate, consumable reset and emptying have
names of their own. A client reads the state back after a write: the status
numbers of [getVacStatus](#getvacstatus) show the effect of the motion
requests.

| Function | Request | Parameters | Status on a robot |
|---|---|---|---|
| Start a whole-home cleaning | `setSwitchClean` | `{"clean_mode": 0, "clean_on": true, "clean_order": true, "force_clean": false}` | seen (status 1) |
| Stop the cleaning | `setSwitchClean` | `{"clean_on": false}` | in use |
| Pause, resume | `setRobotPause` | `{"pause": true}`, `{"pause": false}` | seen (status 7, then 1) |
| Return to the dock, or pause the return | `setSwitchCharge` | `{"switch_charge": true}`, `{"switch_charge": false}` | seen (status 4, then 5 and 6) |
| Clean rooms (ids from `getMapData.area_list[]`) | `setSwitchClean` | `{"clean_mode": 3, "clean_on": true, "clean_order": true, "force_clean": false, "map_id": <id>, "room_list": [<room id>, ...], "start_type": 1}` | in use |
| Clean a zone | `setSwitchClean` (Unconfirmed) | `clean_mode` 4 with an `area_list` of rectangles in millimetres (Unconfirmed) | not seen |
| Go to a point, or cancel | `gotoPoint` | `{"switch": true, "point": [x, y]}` in millimetres; `{"switch": false, ...}` cancels | seen (status 11) |
| Remote drive | `directionControl` | `{"direction": 0, "control": true}` enters (the answer carries `away_sta_ms`, the milliseconds the robot takes to leave the dock); `{"direction": <n>}` drives, 0 forward, 1 backward, 2 left, 3 right, 4 stop, the direction being sent again 300 ms after each answer while the move lasts; `{"direction": 4, "control": false}` leaves | seen (status 3) |
| Suction, water level, passes | `setCleanAttr` | the changed members with `"type": "global"`, for example `{"cistern": 0, "type": "global"}` | seen, each changed and restored |
| Carpet boost | `setCarpetClean` | `{"carpet_clean_prefer": "boost"}` or `"normal"` | seen, changed and restored |
| Area unit | `setAreaUnit` | `{"area_unit": <0, 1 or 2>}` | known to an RV30 Max Plus on firmware 1.3.3 |
| Volume | `setVolume` | `{"volume": <0 to 100>}` | in use |
| Do not disturb | `setDoNotDisturb` | the whole object of `getDoNotDisturb` with the changed members | in use |
| Child lock | `setChildLockInfo` | `{"child_lock_status": <boolean>}` | in use |
| Automatic emptying and its mode | `setDustCollectionInfo` | the whole object of `getDustCollectionInfo` with the changed members | in use |
| Empty the bin now | `setSwitchDustCollection` | `{"switch_dust_collection": true}` | in use |
| Reset a consumable counter | `resetConsumablesTime` | `{"reset_list": [<part>]}` (see [Consumables](#consumables)) | in use |
| Find my robot | `playSelectAudio` | `{"audio_type": "seek_me"}` | in use |
| Switch to another map | `setMapInfo` | `{"current_map_id": <map_id>}` | in use |
| Lock or unlock a map | `setMapInfo` | `{"map_list": [{"map_id": <map_id>, "map_locked": <boolean>}]}` | seen |
| Automatic map change | `setAutoChangeMap` | `{"auto_change_map": <boolean>}` | in use |
| Rooms, no-go zones, virtual walls, carpets, cleaning direction | `setAreaInfo` | `{"map_id": <id>, "type_list": [<types>], "area_list": [...]}` (see [Maps, rooms and zones](#maps-rooms-and-zones)) | seen |
| Schedules | `addScheduleRule`, `editScheduleRule`, `removeScheduleRules` | see [Schedules](#schedules) | seen |
| Firmware update | `fw_download`, as on other smart devices (Unconfirmed on a robot) | | not seen |
| Reboot | `device_reboot`, as on other smart devices (Unconfirmed on a robot) | | not seen; a client does not send it (see [Quirks](#quirks)) |

- Pausing a robot that is going home is `setSwitchCharge` with
  `{"switch_charge": false}`, and resuming a paused robot is `setRobotPause`
  with `{"pause": false}`.
- Unconfirmed: that `force_clean` true starts the new task over one that is
  already running, instead of being refused.
- `getCleanAttr` also answers `{"type": "pose"}`, the levels of spot cleaning
  and go-to-point. Unconfirmed: the `type` values `pose` and `running` (the
  task in progress) of `setCleanAttr`. The per-room shape `"type": "custom"`
  is refused with `-1001` by an RV30 Max Plus on firmware 1.3.3.
- "Seen" marks a write whose effect was read back on a robot, "in use" a
  write that clients of the local network send to robots in use, and "known
  to" a method present in the firmware of a robot whose effect has not been
  read back.

## Errors

- `getVacStatus.err_status` lists the current error numbers; `[0]` is no
  error.
- The numbers of the errors in `err_status`: 2 side brush stuck, 3 main
  brush stuck, 6 trapped, 14 dust bin removed, 16 laser distance sensor
  blocked, 21 dock not found, 22 battery low, returning to charge.
  Unconfirmed: 1, 4, 7 and 15, read either as wheel stuck, wheel blocked or
  lifted, trapped at a cliff or cliff sensor blocked, and unable to move or
  tilted, and the numbers up to 45 of the other faults (motors, laser, mop,
  water tanks and the Omni dock); no robot in error has been captured.
- Answer codes of the robot:

  | Code | Meaning | What a client does |
  |---|---|---|
  | `-3001` | battery too low (see [Battery](#battery)) | reports it; the session stays good |
  | `-3002` | the robot is busy with a task | reports it, retries once the task is over |
  | `-3016` | no such map: a `map_id` the robot does not hold (Unconfirmed: also `getMapData` on a robot without a map) | reads `getMapInfo` again |
  | `-3022`, `-3023` | another precondition of the request is not met | reports it |
  | `-1001` | the method is known, but its parameters or the state of the robot are refused | reports it |
  | `-1002` | unknown method, for example `getAutoDustCollection` on the RV50 Pro Omni on firmware 1.2.8 | stops sending that method |
  | `-1008` | wrong parameters, for example a partial `editScheduleRule` | reports it |

  None of these codes means that the transport or the session failed: a
  client does not reconnect on them. The other general codes of
  [protocols/requests.md](../protocols/requests.md) apply as on every smart
  device, and `pake_register` answers `-2402` after failed logins (see
  [TPAP over TLS](#tpap-over-tls)).

## Events

The robots push nothing to a local client: no notification channel is known
on the local network. A client polls. Changes worth reporting as events
(cleaning finished, error raised, bin emptied) are derived from successive
reads of `getVacStatus`, `getCleanStatus` and `getCleanRecords`:

- a cleaning finished when `getCleanRecords.total_number` grows, or when a
  record with a greater `timestamp` than any seen before appears (the index
  of a new record says nothing, since `record_list` is a ring; see
  [Cleaning records](#cleaning-records));
- an error was raised when `getVacStatus.err_status` leaves `[0]`;
- a notice was raised when `getVacStatus.promptCode_id` carries an
  identifier not seen before, its code in `prompt` telling which (6
  cleaning finished, 20 bin emptied, and the others of
  [getVacStatus](#getvacstatus)).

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
- A client reads only the methods of these cycles. It never dumps the whole
  method set of a robot, never sends the quick-setup, inherit,
  commissioning, Matter setup, map backup or recovery, reboot, factory or
  debug methods, and while the robot is cleaning, returning or paused
  (status 1, 4, 7 and the others of a task in progress) it sends only the
  cycle reads and the writes a user asks for: other requests have deleted
  the maps of robots (see [Quirks](#quirks)).
- Unconfirmed: how many requests one `multipleRequest` of a robot accepts.
  The smart dialect rules of the integration (`_RULES` in
  `custom_components/tapo_kasa/client/protocol.py`) send at most 5 requests
  per batch and fall back to single requests when a batch is refused, which
  would suit a robot as well.

## Firmware differences

| Point | RV20 Max Plus 1.0.7 | RV20 Max Plus 1.3.0 | RV30 Max 1.2.0 | RV30 Max Plus 1.1.8 | RV30, RV30 Plus 1.2.2 |
|---|---|---|---|---|---|
| Transport | plain JSON over TLS | TPAP over TLS | KLAP over HTTPS | plain JSON over TLS | plain JSON over TLS |
| `protocol_version` in discovery | absent | 1 | 1 | absent | absent |
| Components | 32 | 33 (`matter` added) | 31 | 32 | 26 (RV30), 27 (RV30 Plus) |
| `getCleanStatus` shape | nested under `getCleanStatus` | flat | flat | not captured | flat, without `is_relocating` (RV30) |
| `getCleanInfo.clean_percent` | present | present | present | not captured | absent (RV30) |
| `get_device_info.cd`, `product_id` | absent | present | present | absent | absent |
| `get_device_info.vendor_id` | absent | present | absent | absent | absent |
| `getMapData` | not captured | not captured | answered | not captured | answered (RV30) |
| `get_inherit_info` | success without `result` | success without `result` | `{"inherit_status": true}` | success without `result` | success without `result` |

The later firmware of the same models moves to TPAP over TLS: the RV20 Max
Plus on 1.3.0, the RV30 Max on 1.3.0 and 1.3.3 (from KLAP on 1.2.0), and the
RV30 Max Plus on 1.3.0 and 1.3.3 (from plain TLS on 1.1.8). A client
therefore cannot store a transport for good: it must follow the discovery
answer after every firmware update.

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
- Reading every method of a robot in one go deletes its maps: an RV20 Mop
  Plus on firmware 1.1.3 loses them at every full dump, and an RV20 Max Plus
  on firmware 1.3.0 lost them as well. On an RV30 Max Plus, a batch of setup,
  inherit, commissioning and map backup reads sent during a cleaning deleted
  the maps, the cleaning records and the backups kept by the Tapo app.
  Unconfirmed: which request, or whether the size of the batch, does it. A
  client therefore never sends the quick-setup methods (`qs_component_nego`
  and the like), the inherit methods (`get_inherit_info`), the commissioning
  and Matter setup methods, the map backup and recovery methods, nor any
  reboot, factory reset or debug method; it never reads the whole method
  set, and while the robot is cleaning, returning or paused it sends only
  the reads of [Refresh strategy](#refresh-strategy) and the writes a user
  asks for.
- The in-band `discover` answer may give `tls` 0 to a robot that accepts
  only TLS on port 4433 (see [TPAP over TLS](#tpap-over-tls)).
- `record_list` is a ring of at most 15 records, not a list with the newest
  first: the newest record is the one with the greatest `timestamp`.
- `lastest_day_record` sums up the latest day with cleanings; it is not the
  last cleaning (see [Cleaning records](#cleaning-records)).
- Unconfirmed: that a robot refuses an account it was shared with, even with
  the right password; only the account that set it up logs in.
- Unconfirmed: that some firmware updates of the RV30 Max and the RV30 Max
  Plus leave port 4433 closed (connection refused, or a failed TLS
  handshake) until the robot is switched off and on again; a power cycle of
  the robot is the remedy to try when it stays unreachable after an update.

## Entities a Home Assistant implementation would expose

None of these entities exists in version 0.0.1. The integration has no
`vacuum`, `image` or `time` platform today; its platforms are listed in
[integration/architecture.md](../integration/architecture.md). The
translation keys below are proposals that follow the naming of the
integration.

| Platform | Proposed translation key | Source | Notes |
|---|---|---|---|
| `vacuum` | none (main entity, `_attr_name = None`) | `getVacStatus.status`, `getVacStatus.err_status`, `getCleanStatus` | activity: cleaning (1, 2, 3, 11), docked (5, 6), returning (4), paused (7), idle (0), error (an `err_status` other than `[0]`); start (`setSwitchClean`), pause (`setRobotPause`, or `setSwitchCharge` false while going home), stop (`setSwitchClean` false), return to base (`setSwitchCharge`), fan speed from `getCleanAttr.suction` with the levels quiet, standard, turbo, max and ultra as translated fan speeds, locate (`playSelectAudio` `seek_me`, component `speaker`); room cleaning as an action of the integration taking room names or ids from `getMapData.area_list[]` (`setSwitchClean` with `clean_mode` 3) |
| `sensor` (battery) | device class battery | `getBatteryInfo.battery_percentage` | % |
| `sensor` | `cleaning_time` | `getCleanInfo.clean_time` | duration, minutes |
| `sensor` | `cleaning_area` | `getCleanInfo.clean_area` | area in the unit of `getAreaUnit`: square metres, square feet, or ping converted to square metres, Home Assistant having no ping unit |
| `sensor` | `cleaning_progress` | `getCleanInfo.clean_percent` | %, only with `clean_percent` |
| `sensor` | `vacuum_error` | `getVacStatus.err_status[0]` | enum with translated states, `ok` for 0 |
| `sensor` (diagnostic) | `vacuum_status` | `getVacStatus.status` | enum, for the states the vacuum activity merges: building a map (2), remote control (3), charging (5), charged (6), going to a point (11) |
| `sensor` | `last_cleaning_start`, `last_cleaning_time`, `last_cleaning_area` | the item of `getCleanRecords.record_list[]` with the greatest `timestamp` | timestamp, duration, area |
| `sensor` | `today_cleaning_time`, `today_cleaning_area`, `today_cleanings` | `getCleanRecords.lastest_day_record` | totals of the current day, only when the day of its first item is today, else 0 |
| `sensor` | `total_cleaning_time`, `total_cleaning_area`, `total_cleanings` | `getCleanRecords.total_*` | state class `total_increasing` |
| `sensor` (one per part) | `main_brush_remaining`, `side_brush_remaining`, `filter_remaining`, `sensors_remaining`, `charging_contacts_remaining` | `getConsumablesInfo` | duration: the lifetime of [Consumables](#consumables) minus the counter |
| `sensor` (one per part) | `main_brush_cover_used`, `mop_cloth_used` | `getConsumablesInfo` | duration of use, the lifetime of these parts being Unconfirmed |
| `button` (one per part) | `reset_main_brush` and the like | `resetConsumablesTime` | `reset_list` with the name of the part |
| `button` | `empty_dust_bin` | `setSwitchDustCollection` | only with `dust_bucket` |
| `binary_sensor` | `mop_attached` | `getMopState.mop_state` | only with `mop` |
| `binary_sensor` (diagnostic) | `overheated` | `get_device_info.overheated` | device class heat |
| `select` | `water_level` | `getCleanAttr.cistern` | only with `mop`; options off, low, medium, high; written with `setCleanAttr` |
| `switch` | `carpet_boost` | `getCarpetClean.carpet_clean_prefer` | on for `boost`, off for `normal`; written with `setCarpetClean`; a select instead if a mop robot shows a third value (Unconfirmed) |
| `select` | `dust_collection_mode` | `getDustCollectionInfo.dust_collection_mode` | only with `dust_bucket`; options smart, light, balanced, max; written with `setDustCollectionInfo` |
| `select` | `current_map` | `getMapInfo` | options from `map_list[].map_name`; written with `setMapInfo` |
| `number` | `cleaning_passes` | `getCleanAttr.clean_number` | 1 to 3; written with `setCleanAttr` |
| `number` | `volume` | `getVolume.volume` | 0 to 100 %; written with `setVolume` |
| `switch` | `auto_dust_collection` | `getDustCollectionInfo.auto_dust_collection` | only with `dust_bucket`; written with `setDustCollectionInfo` |
| `switch` | `auto_change_map` | `getAutoChangeMap.auto_change_map` | written with `setAutoChangeMap` |
| `switch` | `do_not_disturb` | `getDoNotDisturb.do_not_disturb` | written with `setDoNotDisturb` |
| `time` | `do_not_disturb_start`, `do_not_disturb_end` | `getDoNotDisturb.s_min`, `e_min` | written with `setDoNotDisturb` |
| `switch` | `child_lock` | `getChildLockInfo.child_lock_status` | written with `setChildLockInfo` |
| `image` | `map` | `getMapData` | rendered from the pixel grid, rooms, dock and robot positions |
| `event` | `cleaning` | derived from successive reads (see [Events](#events)) | event types such as `finished` and `error` |
| `update` | `firmware` | `get_latest_fw`, `get_fw_download_state`, `fw_download` | reads as the chime firmware entity of `custom_components/tapo_kasa/update.py` does; installing with `fw_download` is Unconfirmed on a robot |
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
  the vendor blocks of the robots (see [DHCP](#dhcp)) or for their host
  names, so a robot is never offered by DHCP discovery.
- `custom_components/tapo_kasa/client/tpap.py` would not take the TPAP
  offer that a robot announces in its answer to the discovery datagram
  either: `_TLS_MODES` holds only the `tls` values 0 and 1, where the robots
  announce `tls` 2 there. The `dac` and `noc` members take no part in the choice
  (`offered_channel` ignores them, as the client asks for no certificate),
  so the `dac` 1 that the RV30 Max on firmware 1.3.3, the RV50 Pro Omni on
  firmware 1.2.8 and the RV30 Max Plus of the second generation announce
  does not stop it.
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
   smart dialect with `tls` 2 on port 4433 (the offers that carry `dac` 1
   are already taken: the SPAKE2+ login with suite 2 needs no certificate
   from the client), and never let the `tls` of the in-band `discover` answer weaken
   a channel already on TLS (see [TPAP over TLS](#tpap-over-tls)). Follow
   the discovery answer after every firmware update, since an update moves
   a robot to another transport. Do not retry a login that `pake_register`
   refuses with `-2402`.
3. **Device kind.** Add a vacuum kind to `TapoKasaDeviceKind` and accept
   `SMART.TAPOROBOVAC` in `device_kind`.
4. **Negotiation.** Send `component_nego` (`SMART_COMPONENTS`, whose
   `id`/`ver_code` items the device layer already parses for hubs and
   chimes); decide each entity from the components.
5. **Catalogue of queries.** Add the reads of this document to
   `client/catalog.py`, grouped into the cycles of
   [Refresh strategy](#refresh-strategy); accept the nested shape of
   `getCleanStatus` of firmware 1.0.7.
6. **Writes.** Send the requests of [Write requests](#write-requests)
   with their parameters, read the state back after each of them, and leave
   out the zone cleaning, the firmware update and the reboot until a robot
   confirms them.
7. **Safe requests.** Send only the reads of
   [Refresh strategy](#refresh-strategy) and the writes a user asks for:
   never the setup, inherit, commissioning, Matter setup, map backup or
   recovery, reboot, factory or debug methods, and no dump of the whole
   method set, including in diagnostics (see [Quirks](#quirks)).
8. **Platforms.** Add `vacuum`, and `image` and `time` if the map and the
   quiet hours are exposed; extend `strings.json`, `icons.json` and the
   translations.
9. **Discovery.** Add DHCP matchers for the vendor blocks of the robots
   (see [DHCP](#dhcp)), each hit being confirmed by the UDP identification
   before a robot is offered, since plugs and cameras share these blocks.
10. **Tests.** Build anonymised answer sets of the firmware versions
    described here under `tests/fixtures`, including the answers without
    `is_relocating`, `clean_percent` or `map_locked`, a ring of 15 records
    and a full `lastest_day_record`.

## Unconfirmed points

- The numbers 8 to 10 and 12 to 19 of `getVacStatus.status`, and the
  numbers 1, 2, 4 and 5 of `getCleanStatus.clean_status` (0 and 3 seen).
- The error numbers 1, 4, 7, 15 and those above 22 in `err_status`, the
  meaning of `errorCode_id`, and the `prompt` codes not seen on a robot.
- A carpet-avoiding value of `carpet_clean_prefer` on mop robots.
- The zone cleaning request, the firmware update and the reboot of a robot,
  the effect of `force_clean`, and the `type` values `pose` and `running` of
  `setCleanAttr`.
- The lifetimes of the cover of the main brush and of the mop cloth, and the
  reset name of the cover.
- Which requests answer `-3001`, and whether `getMapData` answers `-3016` on
  a robot without any map.
- Meaning of `auto_change_map` with `ver_code` -1, and of the components
  `device_local_time`, `charge_pose_clean` and `no_pose_config`.
- The members of the dock components of the RV50 Pro Omni, and the
  transport of the RV20 Mop Plus, the RV30C and the RV30C Mop beyond what
  they announce.
- The third item of the coordinate lists (heading), whether `goto_point` is
  the last `gotoPoint` target, and the meaning of `map_hash`,
  `bit_list.auto_area`, `global_cleaned`, `carpet_strategy` and `path_id`.
- The `error` values 1 to 3, `task_type`, `info_num` and `message` of the
  records.
- The `day`, `month` and `year` of a repeating rule, `alarm_min`,
  `start_remind`, `cancel` and `invalid` of the schedules, the members of
  `get_next_event` with an enabled rule, and what the do-not-disturb period
  changes besides the start of schedules.
- What `noc` 1 offers a client, and the suspension of logins once
  `remainAttempts` reaches 0.
- Which robots accept the factory account and the empty login on the plain
  TLS channel, and whether a TPAP firmware still answers the KLAP first
  exchange.
- Whether a robot refuses an account it was shared with, and whether some
  firmware updates leave port 4433 closed until a power cycle.
- Whether the "Third-Party Compatibility" setting of the Tapo app changes
  what a TPAP firmware offers.
- Which request, or which size of batch, deletes the maps of a robot.
- How many requests one `multipleRequest` of a robot accepts.
- Whether a robot with the mop fitted changes its route by itself.
- Some members of `get_device_info`: the range of `signal_level`, the scale
  of `latitude` and `longitude`, `location`, `sub_ver`, `auto_pack_ver` and
  `cd`.
- DHCP host names of the robots.
- How a robot answers the camera login request of the HTTP probe.
- Whether a local push channel exists.

## Related documents

- [Device catalogue](README.md)
- [protocols/discovery.md](../protocols/discovery.md): UDP discovery and its answer
- [protocols/transports.md](../protocols/transports.md): KLAP
- [protocols/tpap.md](../protocols/tpap.md): TPAP
- [protocols/requests.md](../protocols/requests.md): smart dialect, batches, paging, error codes
- [reference/smart-components.md](../reference/smart-components.md): components and general methods
- [reference/smart-api-schema.json](../reference/smart-api-schema.json): observed answer schemas of the RV20 Max Plus (firmware 1.0.7 and 1.3.0) and the RV30 Max (firmware 1.2.0)
- [integration/architecture.md](../integration/architecture.md): code organisation
