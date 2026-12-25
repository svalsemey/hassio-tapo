# Locks

This document describes the Tapo smart door locks: the DL100, the DL105, the
DL110 and the DL130. It covers what the locks do, how a client reaches each
of them, the requests and answer members known, their behaviours, the
entities a Home Assistant implementation would expose, and what the
integration does with them today.

**Status: Not supported.** Version 0.0.1 of the integration has no lock
support and refuses or cannot reach every lock (see
[What the integration does today](#what-the-integration-does-today)).

**How much is known.** The locks use two transports, depending on the model
and the firmware:

- the **DL100** on firmware 1.0.17 is driven end to end on the local
  network over its cloud-keyed channel on HTTP port 80 (scheme `DLKLAP`):
  discovery answer, components, identity, state reads, lock and unlock;
- the **DL130** is reached the same way, with the same requests;
- the **DL110** is known from one answer set on firmware 1.0.9, reached with
  KLAP version 2 and the account on HTTP port 80 (family, components,
  identity and battery, but not a single request of its lock functions),
  and from a lock on firmware 1.0.26 driven over the cloud-keyed channel of
  the DL100 (state reads, lock and unlock);
- the **DL105** is known by name only; Unconfirmed: that it uses the
  cloud-keyed channel as well.

Every lock seen on recent firmware therefore needs, for every local
session, a control key that the vendor cloud hands out; only the DL110 on
firmware 1.0.9 is reached with the account alone. Every point that still
needs a lock is marked "Unconfirmed:" and gathered in
[Unconfirmed points](#unconfirmed-points).

## Contents

- [Models](#models)
- [What a smart lock does](#what-a-smart-lock-does)
- [DL100](#dl100)
- [DL110](#dl110)
- [DL130](#dl130)
- [Events and history](#events-and-history)
- [Entities a Home Assistant implementation would expose](#entities-a-home-assistant-implementation-would-expose)
- [What the integration does today](#what-the-integration-does-today)
- [What an implementation needs](#what-an-implementation-needs)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Models

| Model | Family (`device_type`) | Dialect | Transport | Hardware and firmware seen | Data known | Status |
|---|---|---|---|---|---|---|
| DL100 | `SMART.TAPOLOCK` | camel-case methods in `multipleRequest` batches; the snake-case general methods answer as well | cloud-keyed local channel (`DLKLAP`) on HTTP port 80 (see [below](#reaching-the-lock)) | `DL100(US)`, hw 1.0, firmware 1.0.17 | discovery, components, identity, state reads, lock and unlock | Not supported |
| DL105 | not known | not known | Unconfirmed: the cloud-keyed channel on HTTP port 80 | not known | name only | Not supported |
| DL110 | `SMART.TAPOLOCK` | smart (firmware 1.0.9); the requests of the DL100 (firmware 1.0.26) | KLAP version 2 with the account on HTTP port 80 (firmware 1.0.9); the cloud-keyed channel (`DLKLAP`) on HTTP port 80 (firmware 1.0.26) | hw 1.0, firmware 1.0.9 and 1.0.26, region not known | one answer set, reads only (1.0.9); state reads, lock and unlock (1.0.26) | Not supported |
| DL130 | `SMART.TAPOLOCK` | as the DL100 | the cloud-keyed channel (`DLKLAP`) on HTTP port 80 | `DL130(US)` | state reads, lock and unlock | Not supported |

- The locks are standalone Wi-Fi devices on battery power. None is the child
  of a hub, and none has children (the DL110 nevertheless lists
  `child_device` and `control_child` in its quick-setup components, see
  [DL110](#dl110)).
- The DL100 and the DL130 have the family `SMART.TAPOLOCK` of the DL110;
  their discovery answers carry the model with its region (`DL100(US)`,
  `DL130(US)`).
- The transport follows the firmware, not the model: a DL110 moves from
  KLAP with the account (1.0.9) to the cloud-keyed channel (1.0.26). A
  client follows the discovery answer after every firmware update.

## What a smart lock does

The functions below are those the components of the DL110 announce and the
Tapo app offers for its locks. The request behind each one is known only
where the last column says so; "cloud-keyed locks" names the DL100, the
DL130 and the DL110 on firmware 1.0.26.

| Function | Component (DL110) | Request known |
|---|---|---|
| Lock and unlock remotely | `lock` | cloud-keyed locks: `setLockStatus`; DL110 on firmware 1.0.9: Unconfirmed |
| Report locked or unlocked | `lock_status` | cloud-keyed locks: `getLockStatus.lock_status`, also in `getDeviceRunningInfo` and, on the DL100, in `getDeviceInfo`; DL110 on firmware 1.0.9: `get_device_info.lock_status` (meaning of the values Unconfirmed) |
| Battery level and low-battery warning | `battery` | cloud-keyed locks: `getLockStatus`, `getDeviceRunningInfo`, and `getDeviceInfo` on the DL100; DL110 on firmware 1.0.9: `getBatteryInfo`, `get_device_info` |
| Door open or closed | none announced | `getDeviceRunningInfo.door_status` (meaning of the values Unconfirmed) |
| Keypad codes | `digital_code` | Unconfirmed |
| Fingerprints | `finger` | Unconfirmed |
| Emergency (one-off or temporary) code | `emergency_code` | Unconfirmed |
| Users of the lock and their credentials | `user_management` | Unconfirmed |
| History of openings | `record` | Unconfirmed |
| Doorbell button on the keypad | `doorbell` | Unconfirmed |
| Prompts and volume | `speaker` | Unconfirmed |
| Calibration of the bolt travel | `calibration` | Unconfirmed |
| Security settings (auto-lock, wrong-code lockout and the like) | `security_settings` | Unconfirmed |
| Firmware update | `firmware` version 2 | DL110: `get_latest_fw`, `get_fw_download_state` |
| Clock | `time` | DL110: `get_device_time`; DL100: `get_device_time` |
| Wi-Fi | `wireless` | DL110: `get_wireless_scan_info` |

## DL100

### Reaching the lock

The DL100 is reached on the local network, on HTTP port 80, but the key of
each session is derived from a **control key that only the vendor cloud
hands out**, for one session at a time. A client therefore needs the Tapo
account (e-mail and password) and a working Internet connection to open
every session; the requests themselves then travel on the local network
only. The DL130 and the DL110 on firmware 1.0.26 are reached the same way.

| Step | Where | Request | Answer |
|---|---|---|---|
| 1. Cloud login | `POST https://wap.tplinkcloud.com/` | `{"method":"login","params":{"appType":"Tapo_Android","cloudUserName":"<e-mail>","cloudPassword":"<password>","terminalUUID":"<UUID of the client>","refreshTokenNeeded":false}}` | `result.token`, `result.accountId` |
| 2. Device lookup | `POST https://wap.tplinkcloud.com/?token=<token>` | `{"method":"getDeviceList"}` | `result.deviceList[]`; the locks are the items whose `deviceModel` starts with `DL`, told apart by `alias` (name) and identified by `deviceId` |
| 3. First local exchange | `POST http://<lock>:80/app/handshake0` | a 33-byte body: the raw SHA-256 digest (32 bytes) of the text made of the 4 random bytes in hexadecimal followed by `accountId`, the whole text in upper case, then one byte for the role of the user, 0 for the owner | a `secret` of 236 base64 characters |
| 4. Control key | `POST https://use1-app-server.iot.i.tplinknbu.com/v1/things/<deviceId>/control-key`, header `Authorization: ut|<token>` and the headers of the Tapo Android app | `{"secret":"<secret of step 3>","random":"<the 4 random bytes, upper-case hexadecimal>"}` | `controlKey`, 64 hexadecimal characters; code `10000` means that the token expired (log in again once), code `15033` that the challenge of step 3 was superseded by another `handshake0` or does not match the owner account |
| 5. Second local exchange | `POST http://<lock>:80/app/handshake1` | 48 bytes: 16 random bytes `local`, then SHA-256(`local` + `controlKey` in upper-case ASCII) | 48 bytes: 16 random bytes `remote`, then a proof SHA-256(`local` + `remote` + SHA-256(`controlKey`)); cookie `TP_SESSIONID` |
| 6. Third local exchange | `POST http://<lock>:80/app/handshake2`, with the cookie | SHA-256(`remote` + `local` + `lmk`), where `lmk` = SHA-256(`controlKey`) | HTTP 200 |
| 7. Requests | `POST http://<lock>:80/app/request?seq=<seq>`, with the cookie and the header `requestByApp: true` | SHA-256(`ldk` + `seq` + ciphertext) followed by the ciphertext | the same layout: 32 bytes of signature, then the ciphertext of the JSON answer |

- Keys of step 7, all from SHA-256 over a label followed by `local`,
  `remote` and `lmk`: the AES key `lsk` is the first 16 bytes of
  SHA-256(`"lsk"` + ...), the signature key `ldk` the first 28 bytes of
  SHA-256(`"ldk"` + ...), the initialisation vector prefix the first 12
  bytes of SHA-256(`"iv"` + ...), and the initial sequence number the last
  4 bytes of that same hash, read as a big-endian integer and masked to 31
  bits.
- Each request is encrypted with AES-128-CBC and PKCS#7 padding, the
  initialisation vector being the 12-byte prefix followed by `seq` as 4
  big-endian bytes. This is the framing of KLAP version 2 (see
  [protocols/transports.md](../protocols/transports.md)), with `lmk` in the
  place of the hash of the account. `seq` is incremented before each
  request, as in KLAP: the first request uses the initial sequence number
  plus 1, and the number in the query and in the signature must match and
  grow within the session. The lock answers HTTP 403 to a request whose
  `seq` is stale, such as a number kept from an earlier run of the client.
- The decrypted answer carries a short prefix, of about 4 bytes, before its
  JSON: a client parses the answer from its first `{`.
- Unconfirmed: the region of the control-key server (`use1` names a United
  States region) for accounts registered elsewhere.
- The control-key server presents a certificate of a private TP-Link
  certificate authority that the public roots do not trust. A client pins
  that authority, and refuses to go on when the chain does not lead to it;
  it never turns certificate verification off for that request, which
  carries the cloud token of the account (`Authorization: ut|<token>`) and
  whose answer is the control key of the lock: anyone in the middle would
  read both. The cloud login of steps 1 and 2 is checked against the public
  roots, as any HTTPS request.
- The session is rebuilt on failure: a new control key is needed for each
  new session, so a client that loses the session asks the cloud again.
  A client gives up after two attempts per operation.

Session rules:

- **One `handshake0` per session.** A second `handshake0` supersedes the
  challenge of the first, and the cloud then refuses the control key of
  the first with code `15033`. A client never repeats `handshake0` within
  the setup of a session, and serialises the setups: only one of them runs
  `handshake0` at a time, so that two polls or two flows do not invalidate
  each other's control key.
- **Radio wake.** The radio of the lock sleeps between operations and wakes
  on a TCP connection to port 80; the first connections may be refused
  while it wakes. A client opens a connection first, retrying a refused one
  after a short pause, and only then sends `handshake0`; it wakes the lock
  this way, never by sending `handshake0` again. Unconfirmed: that
  `handshake0` answers within about 1.1 s of a cold wake.
- **Reuse.** Once set up, the session (keys, `seq` and cookie) serves every
  following operation; a new session is set up only after a failure.
- Unconfirmed: that the cloud answers `15051` when the `secret` sent is not
  the one `handshake0` gave, and that the lock answers HTTP 403 to
  `handshake1` or `handshake2` without the cookie or after a second
  `handshake0`, and to a request whose signature is wrong.

### Requests

All requests travel in a `multipleRequest` batch,
`{"method":"multipleRequest","params":{"requests":[...]}}`, with camel-case
method names.

| Purpose | Request | Answer members |
|---|---|---|
| State | `{"method":"getDeviceInfo"}` | `lock_status` (integer: `0` locked, `1` unlocked), `battery_percentage` (integer, %), `at_low_battery` (boolean) |
| State and battery | `{"method":"getLockStatus"}` | `lock_status`, `status`, `prompt`, `err_status`, `battery_percentage`, `at_low_battery`, `last_lock_status`, `last_onoff_time`, `dst_last_update` (members seen on the DL110 on firmware 1.0.26) |
| Running state | `{"method":"getDeviceRunningInfo"}` | `lock_status`, `battery_percentage`, `at_low_battery`, `door_status`, `last_onoff_time`, `switch_appkey`, `switch_appkey_confirm`, `switch_record_tocloud`, `proxy_time_sync_result`, `cloud_proxy` (members seen on the DL110 on firmware 1.0.26) |
| Lock or unlock | `{"method":"setLockStatus","params":{"lock_status":0,"sa_user_id":"local_1"}}` (0 to lock, 1 to unlock) | success code |

- `getDeviceInfo` takes no parameters. On firmware 1.0.17 the identity read
  `get_device_info` also carries `type` (`SMART.TAPOLOCK`), `model`,
  `hw_ver`, `fw_ver`, `device_id`, `fw_id`, `hw_id`, `oem_id`, `mac`, `ip`,
  `nickname` and `ssid` (base64), `rssi`, `signal_level`, `region`,
  `time_diff`, `lang`, `wifi_mode_status` and `overheated`. Unconfirmed:
  that `getDeviceInfo` carries all of them as well.
- Unconfirmed: the values 2 (not calibrated), 3 (jammed while unlocking)
  and 4 (jammed while locking) of `lock_status`, which no lock has been
  seen to answer.
- `getLockStatus` and `getDeviceRunningInfo` answer on every cloud-keyed
  lock in use; the state of the bolt is read from `getLockStatus`.
  Unconfirmed: the meaning of `status`, `prompt`, `err_status`,
  `last_lock_status`, `door_status` and of the `switch_*`, `proxy_*` and
  `cloud_proxy` members.
- The snake-case general methods answer on the same channel:
  `component_nego`, `get_device_info`, `get_device_time` (`timestamp`,
  `time_diff`, `region`) and `get_connect_cloud_state` (`status` 0).
- `component_nego` lists six components on firmware 1.0.17: `device`
  version 2, and `device_local_time`, `time`, `firmware`, `wireless` and
  `cloud_connect` version 1. It lists no `lock`, `lock_status` or `battery`
  component, while the camel-case `getComponentList` of the same lock lists
  `lock`, `lock_status`, `digital_code`, `security_settings` and `iot_cloud`
  among its components. A client therefore cannot gate the lock functions
  on the components `component_nego` answers.
- The lock may acknowledge `setLockStatus` before the bolt has moved. A
  client confirms the result by reading `getDeviceInfo` again, up to 3 times
  0.5 s apart, until `lock_status` matches the request.
- `sa_user_id` `local_1` names the user on whose behalf the request is made.
  Unconfirmed: what other values mean and whether the lock records them in
  its history.
- The DL100 answers the UDP discovery of the smart dialect: `device_type`
  `SMART.TAPOLOCK`, `device_model` `DL100(US)`, `protocol_version` 1, and
  `mgt_encrypt_schm` with `encrypt_type` `DLKLAP`, `http_port` 80 and
  `is_support_https` false (`lv` 2 in one answer, absent in another).

### Not known about the DL100

No method is known that returns the history of the lock (who opened it, and
how: keypad, key, fingerprint, app, automatic locking), the users and codes,
the auto-lock setting, or a jam or tamper alarm. The door position has a
member, `getDeviceRunningInfo.door_status`, whose values are not known. A
capture of the Tapo app talking to the lock would give them.

## DL110

### Identification

On firmware 1.0.9 the DL110 answers in the smart dialect, as plugs and hubs
do: snake-case general methods (`component_nego`, `get_device_info`,
`get_device_time`...), and a camel-case `getBatteryInfo`.

- `get_device_info.type` is `SMART.TAPOLOCK`, `model` `DL110`, `hw_ver`
  `1.0`, firmware `1.0.9 Build <yymmdd> Rel.<hhmmss>`, `specs` empty.
- The transport follows the firmware. On firmware 1.0.9 the DL110 speaks
  KLAP version 2 with the account on HTTP port 80. On firmware 1.0.26 its
  discovery announces `encrypt_type` `DLKLAP` on HTTP port 80 without
  HTTPS, and it takes the cloud-keyed channel of the DL100, on which
  `get_device_info` and `getDeviceInfo` both answer. Unconfirmed: the
  discovery answer of firmware 1.0.9.
- Unconfirmed: the sales region (the answer set carries none).

### Components

`component_nego` answers 18 components on firmware 1.0.9:

| Component | Version | Function |
|---|---|---|
| `device` | 1 | identity (`get_device_info`) |
| `firmware` | 2 | firmware update (`get_latest_fw`, `get_fw_download_state`) |
| `quick_setup` | 1 | setup by the app |
| `iot_cloud` | 1 | cloud binding |
| `time` | 1 | clock (`get_device_time`) |
| `wireless` | 1 | Wi-Fi (`get_wireless_scan_info`) |
| `battery` | 1 | battery (`getBatteryInfo`) |
| `lock` | 1 | lock and unlock |
| `lock_status` | 1 | state of the lock |
| `user_management` | 1 | users |
| `digital_code` | 1 | keypad codes |
| `finger` | 1 | fingerprints |
| `emergency_code` | 1 | emergency code |
| `record` | 1 | history of openings |
| `doorbell` | 1 | doorbell button |
| `speaker` | 1 | prompts and volume |
| `calibration` | 1 | calibration of the bolt |
| `security_settings` | 1 | security settings |

`qs_component_nego` (no parameters) answers 7 components with versions 1 to
3: `child_device`, `control_child`, `firmware`, `inherit`, `iot_cloud`,
`quick_setup`, `sunrise_sunset`, and `extra_info.device_model` `DL110`,
`extra_info.device_type` `SMART.TAPOLOCK`. Unconfirmed: why a lock lists
`child_device` and `control_child` at setup (a paired keypad or bridge would
explain it).

### get_device_info

The members common to the smart dialect (`device_id`, `fw_ver`, `hw_ver`,
`fw_id`, `hw_id`, `oem_id`, `mac`, `ip`, `nickname` in base64, `ssid` in
base64, `rssi` -23, `signal_level` 3, `region`, `time_diff` -360, `latitude`,
`longitude`, `has_set_location_info` false, `lang`, `avatar`, `specs`,
`model`, `type`; see
[reference/smart-components.md](../reference/smart-components.md#get_device_info-component-device)),
plus:

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `lock_status` | integer | `1` | state of the lock: on firmware 1.0.26, 0 = locked and 1 = unlocked, as on the DL100. Unconfirmed: the meaning on firmware 1.0.9 |
| `battery_percentage` | integer, % | 42 | battery level |
| `at_low_battery` | boolean | `false` | low-battery warning |
| `wifi_mode_status` | integer | `1` | Unconfirmed: Wi-Fi power mode (a battery lock keeps its radio asleep between requests) |
| `dst_last_update` | integer, epoch seconds | | Unconfirmed: last daylight-saving update of the clock |

The answer has no `device_on`, no `on_time` and no `overheated`.

### Other reads

On firmware 1.0.9:

| Request | Parameters | Answer |
|---|---|---|
| `getBatteryInfo` | none | `battery_percentage` (integer, %), `at_low_battery` (boolean) |
| `get_device_time` | none | `timestamp` (epoch seconds), `time_diff` (minutes), `region` (IANA zone) |
| `get_latest_fw` | none | `type` 0, `need_to_upgrade` false, `fw_ver`, `fw_size`, `release_date`, `release_note`, `hw_id`, `oem_id` |
| `get_fw_download_state` | none | `status` 0, `download_progress` 0, `reboot_time` 5, `upgrade_time` 5, `auto_upgrade` false, and `upgrade_begin_time` (integer, 0), which other smart devices do not send |
| `get_wireless_scan_info` | `{"start_index": 0}` | `ap_list[]` of `{ssid (base64), key_type ("none" or "wpa2_psk"), signal_level (1 to 3)}`, `wep_supported` false, `start_index`, `sum` |

On firmware 1.0.26, over the cloud-keyed channel, `getLockStatus` and
`getDeviceRunningInfo` answer the members listed under
[Requests](#requests), `get_device_info` and `getDeviceInfo` both answer
with `device_id`, `model` and `mac`, and `getBasicInfo` answers `-1002`
(unknown method).

### Not known about the DL110

On firmware 1.0.9, every method of the components `lock`,
`user_management`, `digital_code`, `finger`, `emergency_code`, `record`,
`doorbell`, `speaker`, `calibration` and `security_settings` is unknown,
and so are the write requests; on firmware 1.0.26 the lock is read and
driven as the DL100, and the other components are unknown. The answer set
of firmware 1.0.9 holds no general method beyond those above (no
`get_device_usage`, no `get_auto_update_info`, no schedules).

## DL130

The DL130 is a lock of the family `SMART.TAPOLOCK` whose discovery answer
carries the model `DL130(US)`. It is reached exactly as the DL100: the
cloud-keyed channel on HTTP port 80, with the same handshake, the reads
`getLockStatus` and `getDeviceRunningInfo`, the same `lock_status` values
and `setLockStatus`. Unconfirmed: its components; a `component_nego` answer
would give them.

## Events and history

No lock is known to push anything to a local client. A client polls the
lock state and reports a change it did not cause as a change made at the
lock (keypad, key, fingerprint, automatic locking) or from the app, without
knowing which. The `record` component of the DL110 holds the history of the
lock; reading it is the way to name the source of each change, once its
method is known.

The locks run on batteries, which frequent polling may wear down faster.
Unconfirmed: the interval the
locks tolerate; a few minutes, with a read right after each command, is a
reasonable start.

## Entities a Home Assistant implementation would expose

None of these entities exists in version 0.0.1: the integration has no
`lock` platform. The translation keys are proposals.

| Platform | Proposed translation key | Source | Notes |
|---|---|---|---|
| `lock` | none (main entity, `_attr_name = None`) | `getLockStatus.lock_status`; `setLockStatus` | locked (0), unlocked (1), and locking or unlocking while the read-back is pending; jammed for the values 3 and 4 (Unconfirmed) |
| `sensor` (battery) | device class battery | `battery_percentage` | % |
| `binary_sensor` (battery low) | device class battery | `at_low_battery` | |
| `binary_sensor` | `door` | `getDeviceRunningInfo.door_status` | device class door, once the values are known |
| `event` | `lock_activity` | history of the `record` component | source of each change (keypad, fingerprint, key, app, automatic), once the method is known |
| `event` | `doorbell` | component `doorbell` | event type `ring`, once the method or push is known |
| `update` | `firmware` | `get_latest_fw`, `get_fw_download_state` | |
| `sensor` (diagnostic) | `signal_strength` | `rssi` | disabled by default |

## What the integration does today

- **DL100, DL130 and DL110 on firmware 1.0.26.** They answer the UDP
  discovery with `encrypt_type` `DLKLAP` on HTTP port 80: `_identify` in
  `custom_components/tapo_kasa/client/probe.py` does not speak that scheme
  and raises `TapoKasaUnsupportedError` with the scheme `dlklap`, so the
  flow stops with `unsupported_device` before any account is asked for.
  Only when the discovery stays silent does `async_probe` try, in order,
  the discover request of the SPAKE2+ login, the first KLAP exchange
  (`/app/handshake1`) and the AES handshake on port 80, then the camera
  login on HTTPS port 443. The lock serves `/app/handshake1` on port 80,
  but expects the 48-byte body of its own scheme. Unconfirmed: how it
  answers a bare 16-byte seed; if it answered with 48 bytes the flow would
  ask for an account and fail at login, since the lock's proof is built
  from a key the cloud hands out, never from the account hash.
- **DL110 on firmware 1.0.9, answering the UDP discovery.** Unconfirmed:
  its discovery answer. If it announces KLAP, AES or TPAP, `_identify`
  accepts it as any `SMART.*` family announcing one of `_SMART_SCHEMES`;
  `_async_identify` of `custom_components/tapo_kasa/config_flow.py` then
  calls `device_kind` of `client/device.py`, which raises
  `TapoKasaUnsupportedError` for any family of the smart dialect that
  neither ends with `HUB` nor contains `CHIME`. The flow stops with
  `unsupported_device` before any account is asked for. Any other scheme is
  refused by `_identify`.
- **DL110 on firmware 1.0.9, without a UDP answer** (another subnet, or a
  blocked port 20002). `_async_probe_klap` sends the first KLAP exchange to
  port 80 and accepts any HTTP 200 answer of 48 bytes, which this firmware
  gives. The connection carries no family, so `_async_identify` skips
  `device_kind`: the flow asks for the account and logs in, and
  `device_kind`, given the family of the identity read at login, raises
  `TapoKasaUnsupportedError` without a scheme, which `_error` of
  `config_flow.py` maps to `unsupported_device`. The user therefore types an account before being
  told that the lock is not supported. Unconfirmed: how the lock answers
  the SPAKE2+ discover request sent before the KLAP exchange.
- `TapoKasaDeviceKind` in `client/models.py` has no lock kind, and the
  integration has no `lock` platform.
- The integration never contacts the vendor cloud, while the cloud-keyed
  locks cannot be reached without it.
- `custom_components/tapo_kasa/manifest.json` has DHCP matchers for host
  names starting with `d` and three digits (`d[0-9][0-9][0-9]*_*`), meant
  for doorbells and chimes. Unconfirmed: whether the locks send such a host
  name (`dl100_...` would not match, since the second character is a
  letter). The locks seen use MAC addresses of the vendor blocks
  `50:3D:D1` (DL100) and `D8:44:89` (DL110 on firmware 1.0.9); the manifest
  has no matcher for them, and since plugs and cameras share such blocks, a
  matcher on them would need the UDP identification to confirm the family
  `SMART.TAPOLOCK` before a lock is offered.

Every feature of this document is **Not implemented**.

## What an implementation needs

1. **DL110 on firmware 1.0.9.** Add a lock kind to `TapoKasaDeviceKind`,
   accept `SMART.TAPOLOCK` in `device_kind`, add the reads to
   `client/catalog.py`, and a `lock` platform; capture the requests of the
   `lock`, `lock_status` and `record` components of that firmware from the
   Tapo app, or leave it to the cloud-keyed path once the lock is updated.
2. **Cloud-keyed locks** (the DL100, the DL130 and the DL110 on firmware
   1.0.26). Decide first whether a cloud login fits the integration,
   which is local only today: the account password would be sent to the
   vendor cloud, and a control key fetched from it, for every new session.
   If it does, add the cloud login, the device lookup, the control-key
   request and the three local exchanges as a new transport for the scheme
   `DLKLAP`, with repairs for an unreachable cloud. Pin the certificate
   authority of the control-key server and never turn verification off
   (see [Reaching the lock](#reaching-the-lock)).
3. **Session rules.** Send one `handshake0` per session, serialise the
   session setups, wake the radio with a TCP connection rather than a
   second `handshake0`, reuse the session, increment `seq` before each
   request, parse each answer from its first `{`, and set up a new session
   once after an HTTP 403 or a `15033` before reporting a failure.
4. **Reads.** Read the state with `getLockStatus`, which every cloud-keyed
   lock answers, and do not gate the lock functions on the components of
   `component_nego`, which lists no lock and no battery on the DL100.
5. **All locks.** Confirm each command by reading the state back, as the
   DL100 requires, and follow the discovery answer after each firmware
   update.

## Unconfirmed points

- Family, transport and components of the DL105, and components of the
  DL130.
- Discovery answer of the DL110 on firmware 1.0.9, and the sales region of
  the DL110.
- Meaning of `lock_status` on the DL110 on firmware 1.0.9 (1 seen), and the
  values 2, 3 and 4 of `lock_status`.
- Every method of the lock functions of the DL110 on firmware 1.0.9, and of
  `user_management`, `digital_code`, `finger`, `emergency_code`, `record`,
  `doorbell`, `speaker`, `calibration` and `security_settings` on every
  lock.
- The members `getDeviceInfo` carries beyond the state, the meaning of
  `sa_user_id`, and the meaning of `status`, `prompt`, `err_status`,
  `last_lock_status`, `door_status` and the `switch_*`, `proxy_*` and
  `cloud_proxy` members.
- The code `15051` of the cloud, the HTTP 403 answers of `handshake1` and
  `handshake2`, and the wake time of the radio.
- Region of the control-key server for accounts outside the United States.
- Any method that returns the history of a lock, its users or a jam state.
- Meaning of `wifi_mode_status` and `dst_last_update`, and why the DL110
  lists `child_device` and `control_child` at setup.
- How the locks answer the probes of the integration, and the DHCP host
  names of the locks.
- Polling interval the locks tolerate without draining their battery.

## Related documents

- [Device catalogue](README.md)
- [doorbells.md](doorbells.md) and [chimes.md](chimes.md): the doorbell
  products, for comparison with the doorbell button of the DL110
- [protocols/discovery.md](../protocols/discovery.md): UDP discovery
- [protocols/transports.md](../protocols/transports.md): KLAP, whose framing
  the cloud-keyed channel reuses
- [protocols/requests.md](../protocols/requests.md): smart dialect and batches
- [reference/smart-components.md](../reference/smart-components.md): components and general methods
- [reference/smart-api-schema.json](../reference/smart-api-schema.json): observed answer schema of the DL110
