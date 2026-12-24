# Locks

This document describes the Tapo smart door locks: the DL100, the DL110 and
the DL130. It covers what the locks do, how a client reaches each of them,
the requests and answer members known, their behaviours, the entities a
Home Assistant implementation would expose, and what the integration does
with them today.

**Status: Not supported.** Version 0.0.1 of the integration has no lock
support and refuses or cannot reach every lock (see
[What the integration does today](#what-the-integration-does-today)).

**How much is known.** The knowledge of the locks is thin and of two
unrelated kinds:

- the **DL100** is known from the description of its local channel, whose
  session key comes from the vendor cloud, and of two requests (read the
  state, lock or unlock); no answer of the lock has been captured, and no
  discovery answer is known;
- the **DL110** is known from one captured answer set on firmware 1.0.9: its
  family, components, identity and battery, but no discovery answer, no
  transport, and not a single request of its lock functions;
- the **DL130** is known by name only.

Every point that still needs a lock is marked "Unconfirmed:" and gathered in
[Unconfirmed points](#unconfirmed-points). Nothing in this document comes
from a lock driven end to end by a client of the local network on the
smart dialect alone.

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
| DL100 | not known | camel-case methods in `multipleRequest` batches | cloud-keyed local channel on HTTP port 80 (see [below](#reaching-the-lock)) | not known | channel and two requests, from descriptions | Not supported |
| DL110 | `SMART.TAPOLOCK` | smart | not known | hw 1.0, firmware 1.0.9, region not known | one answer set, reads only | Not supported |
| DL130 | not known | not known | not known | not known | name only | Not supported |

- The locks are standalone Wi-Fi devices on battery power. None is the child
  of a hub, and none has children (the DL110 nevertheless lists
  `child_device` and `control_child` in its quick-setup components, see
  [DL110](#dl110)).
- Unconfirmed: whether the DL100 and the DL130 use the family
  `SMART.TAPOLOCK` of the DL110; their `get_device_info` or discovery answer
  would confirm it.

## What a smart lock does

The functions below are those the components of the DL110 announce and the
Tapo app offers for its locks. The request behind each one is known only
where the last column says so.

| Function | Component (DL110) | Request known |
|---|---|---|
| Lock and unlock remotely | `lock` | DL100: `setLockStatus`; DL110: Unconfirmed |
| Report locked or unlocked | `lock_status` | DL100: `getDeviceInfo.lock_status`; DL110: `get_device_info.lock_status` (meaning of the values Unconfirmed) |
| Battery level and low-battery warning | `battery` | DL110: `getBatteryInfo`, `get_device_info`; DL100: `getDeviceInfo` |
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
| Clock | `time` | DL110: `get_device_time` |
| Wi-Fi | `wireless` | DL110: `get_wireless_scan_info` |

## DL100

### Reaching the lock

The DL100 is reached on the local network, on HTTP port 80, but the key of
each session is derived from a **control key that only the vendor cloud
issues**, for one session at a time. A client therefore needs the Tapo
account (e-mail and password) and a working Internet connection to open
every session; the requests themselves then travel on the local network
only.

| Step | Where | Request | Answer |
|---|---|---|---|
| 1. Cloud login | `POST https://wap.tplinkcloud.com/` | `{"method":"login","params":{"appType":"Tapo_Android","cloudUserName":"<e-mail>","cloudPassword":"<password>","terminalUUID":"<UUID of the client>","refreshTokenNeeded":false}}` | `result.token`, `result.accountId` |
| 2. Device lookup | `POST https://wap.tplinkcloud.com/?token=<token>` | `{"method":"getDeviceList"}` | `result.deviceList[]`; the locks are the items whose `deviceModel` starts with `DL`, told apart by `alias` (name) and identified by `deviceId` |
| 3. First local exchange | `POST http://<lock>:80/app/handshake0` | a 33-byte body: 32 bytes derived from SHA-256 over the text of 4 random bytes in upper-case hexadecimal followed by `accountId`, then one NUL byte | a text `secret` |
| 4. Control key | `POST https://use1-app-server.iot.i.tplinknbu.com/v1/things/<deviceId>/control-key`, header `Authorization: ut|<token>` and the headers of the Tapo Android app | `{"secret":"<secret of step 3>","random":"<the 4 random bytes, upper-case hexadecimal>"}` | `controlKey`; code `10000` means that the token expired (log in again once) |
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
  place of the hash of the account. Unconfirmed: whether `seq` is
  incremented before each request as in KLAP.
- Unconfirmed: whether the 32 bytes of step 3 are the raw SHA-256 digest or
  the first 32 characters of its hexadecimal form; a capture of the Tapo app
  would settle it.
- Unconfirmed: the region of the control-key server (`use1` names a United
  States region) for accounts registered elsewhere.
- The session is rebuilt on failure: a new control key is needed for each
  new session, so a client that loses the session asks the cloud again.
  A client gives up after two attempts per operation.

### Requests

All requests travel in a `multipleRequest` batch,
`{"method":"multipleRequest","params":{"requests":[...]}}`, with camel-case
method names.

| Purpose | Request | Answer members |
|---|---|---|
| State | `{"method":"getDeviceInfo"}` | `lock_status` (integer: `0` locked, `1` unlocked), `battery_percentage` (integer, %), `at_low_battery` (boolean) |
| Lock or unlock | `{"method":"setLockStatus","params":{"lock_status":0,"sa_user_id":"local_1"}}` (0 to lock, 1 to unlock) | success code |

- The lock may acknowledge `setLockStatus` before the bolt has moved. A
  client confirms the result by reading `getDeviceInfo` again, up to 3 times
  0.5 s apart, until `lock_status` matches the request.
- `sa_user_id` `local_1` names the user on whose behalf the request is made.
  Unconfirmed: what other values mean and whether the lock records them in
  its history.
- Unconfirmed: the parameters `getDeviceInfo` takes (none are sent in the
  description), and the other members of its answer.
- Unconfirmed: whether the DL100 answers the UDP discovery of the smart
  dialect.

### Not known about the DL100

No method is known that returns the history of the lock (who opened it, and
how: keypad, key, fingerprint, app, automatic locking), the users and codes,
the auto-lock setting, a jam or tamper alarm, or the door position. A capture
of the Tapo app talking to the lock would give them.

## DL110

### Identification

The DL110 answers in the smart dialect, as plugs and hubs do: snake-case
general methods (`component_nego`, `get_device_info`, `get_device_time`...),
and a camel-case `getBatteryInfo`.

- `get_device_info.type` is `SMART.TAPOLOCK`, `model` `DL110`, `hw_ver`
  `1.0`, firmware `1.0.9 Build <yymmdd> Rel.<hhmmss>`, `specs` empty.
- Unconfirmed: the discovery answer and the transport (port, KLAP, TPAP or
  another scheme); a UDP discovery answer of a DL110 would confirm them.
- Unconfirmed: the sales region (the answer set carries none).

### Components

`component_nego` answers 18 components:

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
| `lock_status` | integer | `1` | state of the lock. Unconfirmed: whether 1 means unlocked, as on the DL100, or locked |
| `battery_percentage` | integer, % | 42 | battery level |
| `at_low_battery` | boolean | `false` | low-battery warning |
| `wifi_mode_status` | integer | `1` | Unconfirmed: Wi-Fi power mode (a battery lock keeps its radio asleep between requests) |
| `dst_last_update` | integer, epoch seconds | | Unconfirmed: last daylight-saving update of the clock |

The answer has no `device_on`, no `on_time` and no `overheated`.

### Other reads

| Request | Parameters | Answer |
|---|---|---|
| `getBatteryInfo` | none | `battery_percentage` (integer, %), `at_low_battery` (boolean) |
| `get_device_time` | none | `timestamp` (epoch seconds), `time_diff` (minutes), `region` (IANA zone) |
| `get_latest_fw` | none | `type` 0, `need_to_upgrade` false, `fw_ver`, `fw_size`, `release_date`, `release_note`, `hw_id`, `oem_id` |
| `get_fw_download_state` | none | `status` 0, `download_progress` 0, `reboot_time` 5, `upgrade_time` 5, `auto_upgrade` false, and `upgrade_begin_time` (integer, 0), which other smart devices do not send |
| `get_wireless_scan_info` | `{"start_index": 0}` | `ap_list[]` of `{ssid (base64), key_type ("none" or "wpa2_psk"), signal_level (1 to 3)}`, `wep_supported` false, `start_index`, `sum` |

### Not known about the DL110

Every method of the components `lock`, `user_management`, `digital_code`,
`finger`, `emergency_code`, `record`, `doorbell`, `speaker`, `calibration`
and `security_settings` is unknown, and so are the write requests. The answer
set holds no general method beyond those above (no `get_device_usage`, no
`get_auto_update_info`, no schedules).

## DL130

Known by name only, as a Tapo lock. Unconfirmed: everything; a discovery
answer and a `component_nego` answer would place it.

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
| `lock` | none (main entity, `_attr_name = None`) | `lock_status`; `setLockStatus` on the DL100 | locked, unlocked, and locking or unlocking while the read-back is pending; jammed once a jam state is known |
| `sensor` (battery) | device class battery | `battery_percentage` | % |
| `binary_sensor` (battery low) | device class battery | `at_low_battery` | |
| `event` | `lock_activity` | history of the `record` component | source of each change (keypad, fingerprint, key, app, automatic), once the method is known |
| `event` | `doorbell` | component `doorbell` | event type `ring`, once the method or push is known |
| `update` | `firmware` | `get_latest_fw`, `get_fw_download_state` | |
| `sensor` (diagnostic) | `signal_strength` | `rssi` | disabled by default |

## What the integration does today

- **DL110 announcing KLAP over HTTP.** `_identify` in
  `custom_components/tapo_kasa/client/probe.py` accepts any `SMART.*` family
  that announces KLAP, AES or TPAP (`_SMART_SCHEMES`); `_async_identify` of
  `custom_components/tapo_kasa/config_flow.py` then calls `device_kind` of
  `client/device.py`, which raises `TapoKasaUnsupportedError` for any family
  of the smart dialect that neither ends with `HUB` nor contains `CHIME`.
  The flow stops with `unsupported_device` before any account is asked for.
- **DL110 announcing AES or TPAP.** Same path and same
  `unsupported_device`; any other scheme is refused by `_identify`.
- **DL100.** Unconfirmed: whether it answers the UDP discovery. If it does
  not, `async_probe` tries, in order, the discover request of the SPAKE2+
  login, the first KLAP exchange (`/app/handshake1`) and the AES handshake
  on port 80, then the camera login on HTTPS port 443. The lock serves
  `/app/handshake1` on port 80, but expects the 48-byte body of its own
  scheme. Unconfirmed: how it answers a bare 16-byte seed; if it answered
  with 48 bytes the flow would ask for an account and fail at login, since
  the lock's proof is built from a cloud-issued key, never from the account
  hash.
- `TapoKasaDeviceKind` in `client/models.py` has no lock kind, and the
  integration has no `lock` platform.
- The integration never contacts the vendor cloud, while the DL100 cannot
  be reached without it.
- `custom_components/tapo_kasa/manifest.json` has DHCP matchers for host
  names starting with `d` and three digits (`d[0-9][0-9][0-9]*_*`), meant
  for doorbells and chimes. Unconfirmed: whether the locks send such a host
  name (`dl100_...` would not match, since the second character is a
  letter).

Every feature of this document is **Not implemented**.

## What an implementation needs

1. **DL110.** Capture its discovery answer to learn the transport, then the
   requests of the `lock`, `lock_status` and `record` components from the
   Tapo app. Add a lock kind to `TapoKasaDeviceKind`, accept
   `SMART.TAPOLOCK` in `device_kind`, add the reads to
   `client/catalog.py`, and a `lock` platform.
2. **DL100.** Decide first whether a cloud login fits the integration, which
   is local only today: the account password would be sent to the vendor
   cloud for every new session. If it does, add the cloud login, the device
   lookup, the control-key request and the three local exchanges as a new
   transport, with repairs for an unreachable cloud.
3. **Both.** Confirm each command by reading the state back, as the DL100
   requires.

## Unconfirmed points

- Family, discovery answer and transport of the DL100 and the DL130.
- Discovery answer, transport and sales region of the DL110.
- Meaning of `lock_status` on the DL110 (1 seen).
- Every method of the lock functions of the DL110 (`lock`,
  `user_management`, `digital_code`, `finger`, `emergency_code`, `record`,
  `doorbell`, `speaker`, `calibration`, `security_settings`).
- Byte layout of the `handshake0` body of the DL100, the increment of
  `seq`, the parameters of `getDeviceInfo`, and the meaning of `sa_user_id`.
- Region of the control-key server for accounts outside the United States.
- Any method that returns the history of a lock, its users or a jam state.
- Meaning of `wifi_mode_status` and `dst_last_update`, and why the DL110
  lists `child_device` and `control_child` at setup.
- How the DL100 answers the probes of the integration, and the DHCP host
  names of the locks.
- Polling interval the locks tolerate without draining their battery.

## Related documents

- [Device catalogue](README.md)
- [doorbells.md](doorbells.md) and [chimes.md](chimes.md): the doorbell
  products, for comparison with the doorbell button of the DL110
- [protocols/discovery.md](../protocols/discovery.md): UDP discovery
- [protocols/transports.md](../protocols/transports.md): KLAP, whose framing
  the DL100 reuses
- [protocols/requests.md](../protocols/requests.md): smart dialect and batches
- [reference/smart-components.md](../reference/smart-components.md): components and general methods
- [reference/smart-api-schema.json](../reference/smart-api-schema.json): observed answer schema of the DL110
