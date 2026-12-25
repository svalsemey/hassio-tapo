# Smart hubs

This document describes the hubs that speak the smart dialect and relay for
battery powered sub-GHz children: the Tapo H100 and the Kasa KH100, with
their regional variants. It covers how a client finds and logs into them,
what the hub itself exposes (identity, siren, status LED, clock, firmware,
Wi-Fi, Matter, local rules), how its children are listed, paired, addressed
and refreshed, how events are read back from the trigger logs, the refresh
plan the hubs tolerate, their quirks and failure modes, and what the
integration does with all of this.

The children themselves (T100, T110, T300, T310, T315, S200B, S200D, S210,
S220, KE100, KE110) are described member by member in
[hub-children.md](hub-children.md). The H200 and H500 hubs share the family
name `SMART.TAPOHUB` with the H100 but speak the camera dialect; they are
described in [camera-hubs.md](camera-hubs.md), and this document only points
out where they differ when a child of the smart dialect is paired with them.
The Tapo H110 IR hub is described in [ir-hubs.md](ir-hubs.md).

**Status: Supported.** Version 0.0.1 of the integration sets up an H100, a
KH100 or the sub-GHz side of an H110 from its address, whichever of AES,
KLAP or TPAP its firmware uses, and gives the hub and every sub-GHz child it
relays for entities of their own (see
[What the integration does today](#what-the-integration-does-today) and
[Hub entities](#hub-entities)). This document describes the product and the
integration closely enough for both to be implemented again from it alone.

## Contents

- [Models](#models)
- [Identification and transport](#identification-and-transport)
- [Hub identity: get_device_info](#hub-identity-get_device_info)
- [Hub components](#hub-components)
- [Hub methods](#hub-methods)
- [Siren](#siren)
- [Child list](#child-list)
- [Addressing a child](#addressing-a-child)
- [Pairing and unpairing](#pairing-and-unpairing)
- [Trigger logs and event history](#trigger-logs-and-event-history)
- [Local rules and push](#local-rules-and-push)
- [Firmware of the hub and of its children](#firmware-of-the-hub-and-of-its-children)
- [How child states change](#how-child-states-change)
- [Refresh strategy](#refresh-strategy)
- [Quirks and failure modes](#quirks-and-failure-modes)
- [Error codes](#error-codes)
- [Hubs of the camera dialect with smart children](#hubs-of-the-camera-dialect-with-smart-children)
- [What the integration does today](#what-the-integration-does-today)
- [How the integration drives a hub](#how-the-integration-drives-a-hub)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Models

| Model | Brand and app | Family (`device_type`) | Dialect | Region codes seen | Children | Siren | Status |
|---|---|---|---|---|---|---|---|
| H100 | Tapo Smart Hub with chime, Tapo app | `SMART.TAPOHUB` | smart | `EU`, `AU` | sub-GHz sensors, buttons, switches, valves | yes (component `alarm`) | Supported |
| KH100 | Kasa Smart Hub, sold with the KE100 radiator valve kit; Kasa app | `SMART.KASAHUB` | smart | `EU`, `UK` | same radio and categories as the H100 | yes (component `alarm`) | Supported |
| H200 | Tapo hub with local storage for battery cameras | `SMART.TAPOHUB` | camera | none in the model name | cameras, doorbells and sub-GHz sensors | yes (`siren` component of the camera dialect) | Supported, see [camera-hubs.md](camera-hubs.md) |
| H500 | Tapo "Smart HomeBase" | `SMART.TAPOHUB` | camera | none in the model name | as the H200 | as the H200 | Supported, see [camera-hubs.md](camera-hubs.md) |

The H110 IR hub is a separate product line: see [ir-hubs.md](ir-hubs.md).
The integration drives its sub-GHz side and its siren as described here, and
leaves its infrared remotes alone.

- The discovery answer carries the sales region in parentheses after the
  model (`H100(EU)`, `H100(AU)`, `KH100(EU)`, `KH100(UK)`); `get_device_info`
  gives the bare model (`H100`, `KH100`) in `model` and the region in `specs`.
  Other region codes are likely to exist (Unconfirmed: a discovery answer of
  an H100 sold outside Europe and Australia would confirm them).
- Hardware revision `hw_ver` is `1.0` on every H100 and KH100 seen.
- Firmware versions seen: H100 1.2.3, 1.3.9, 1.5.5, 1.5.10, 1.5.23, 1.6.1,
  1.7.10; KH100 1.2.3, 1.5.6, 1.5.12, 1.7.5, 1.8.0; H110 1.4.4 and 1.5.4
  (see [ir-hubs.md](ir-hubs.md)).
- The children of a smart hub use a sub-GHz radio of the hub: their
  categories start with `subg.`, and the KH100 1.7.5 and the H110 report a
  short `subg_phyid` text, the same on all of them. The radio frequency
  follows the sales region and plays no role in the local API.
- The KE100 radiator valve was removed from the Tapo app; it is managed in
  the Kasa app, whether it is paired with a KH100 or an H100.

## Identification and transport

### Discovery answer

A hub answers the discovery datagram on UDP 20002 (see
[../protocols/discovery.md](../protocols/discovery.md)). The members that
matter for a hub are:

| Member | JSON type | Values on H100 and KH100 | Meaning |
|---|---|---|---|
| `device_type` | string | `SMART.TAPOHUB` (H100), `SMART.KASAHUB` (KH100) | Family. A family containing `HUB` is a hub. |
| `device_model` | string | `H100(EU)`, `H100(AU)`, `KH100(EU)`, `KH100(UK)` | Model, then sales region in parentheses. |
| `device_id` | string | 40 hexadecimal characters | Same value as `get_device_info.device_id`. |
| `mac` | string | `00-00-5E-00-53-01` | Dash separated, upper case. |
| `ip` | string | `192.0.2.10` | |
| `mgt_encrypt_schm.encrypt_type` | string | `AES` or `KLAP` | Transport of the control channel (table below). |
| `mgt_encrypt_schm.http_port` | integer | `80` | Port of the control channel. |
| `mgt_encrypt_schm.is_support_https` | boolean | `false` | Always false on H100 and KH100. |
| `mgt_encrypt_schm.lv` | integer | `2` | Login version: selects the newer password hash of the AES login. |
| `protocol_version` | integer | `1` | Only on the newest firmware (H100(AU) 1.5.23, KH100(UK) 1.7.5). |
| `tpap_preferred` | boolean | `false` | Only on KH100(UK) 1.7.5, whose components also list `tpap` 1, `noc` 1 and `migrate` 1. |
| `factory_default` | boolean | `false` | True on a hub that was never set up. |
| `is_support_iot_cloud` | boolean | `true` | Informational. |
| `obd_src` | string | `tplink` | Onboarding source, informational. |

Transport by firmware, as announced in `mgt_encrypt_schm.encrypt_type`:

| Hub and firmware | `encrypt_type` | Transport |
|---|---|---|
| H100 1.2.3, 1.5.5, 1.5.10 (EU) | `AES` | AES secure passthrough over HTTP on port 80 |
| KH100 1.2.3 (EU), 1.5.6 (UK) | `AES` | AES secure passthrough over HTTP on port 80 |
| H100 1.5.23 (AU), 1.6.1 | `KLAP` | KLAP version 2 on port 80 |
| KH100 1.5.12 (EU), 1.7.5 (UK) | `KLAP` | KLAP version 2 on port 80 |
| H100 1.7.10 (newest firmware seen) | `KLAP`, with a TPAP block where announced | KLAP version 2 on port 80; TPAP on port 80 without TLS (`tls` 0) where announced (Unconfirmed: that this firmware speaks TPAP) |
| H110 (sensor and IR hub), most firmware | not known (Unconfirmed) | KLAP version 2 on port 80 |
| H110 1.5.4 | not known (Unconfirmed) | Unconfirmed: TPAP on port 80, whose login asks for the account password unchanged (`passwd_id` 4, see [../protocols/tpap.md](../protocols/tpap.md)) |

A firmware update can move a hub from AES to KLAP or TPAP: the transport
stored with a configuration must be identified again when the stored one
stops answering (see [Third-Party Compatibility](#third-party-compatibility)
for the signs of each move). The H110 is described in
[ir-hubs.md](ir-hubs.md); its sub-GHz side behaves as described here.

The transports are described in
[../protocols/transports.md](../protocols/transports.md) (AES secure
passthrough over HTTP and KLAP) and [../protocols/tpap.md](../protocols/tpap.md)
(TPAP). In short:

- **AES secure passthrough over HTTP** (port 80, path `/app`): an RSA-1024
  key exchange (`handshake` with the client public key) gives an AES-128-CBC
  key and vector; the client then sends `login_device` with the account e-mail
  and password. With login version 2 (`lv` 2) the password is sent as
  `password2`, the Base64 text of the hexadecimal SHA-1 of the password. The
  session continues with `?token=<token>` in the URL and the `TP_SESSIONID`
  cookie of the handshake; every request is wrapped in a `securePassthrough`
  envelope.
- **KLAP version 2** (port 80, paths `/app/handshake1`, `/app/handshake2`,
  `/app/request`): the version 2 credential hash, as for every device of the
  smart dialect.
- **TPAP** (port 80 without TLS on the hubs that announce it): the SPAKE2+
  login.

The account is the Tapo or Kasa cloud account (e-mail address and password).
There is no hub-specific login and no local user such as the `admin` account
of the camera dialect. Unconfirmed: whether an H100 1.7.10 that announces a
TPAP block still accepts KLAP in every case; a discovery answer and a KLAP
handshake of such a hub would confirm it.

### Telling the H100 from the H200

`SMART.TAPOHUB` names both dialects: the H100 speaks the smart dialect, the
H200 and H500 speak the camera dialect. The family alone does not decide; the
management block does:

| `mgt_encrypt_schm` | Dialect | Port | Account |
|---|---|---|---|
| `is_support_https` false, `encrypt_type` `AES`, `KLAP` or `TPAP` | smart | 80 | cloud e-mail and password |
| `is_support_https` true (H200 and H500 announce only this member, plus `encrypt_info.sym_schm` `AES` and a top-level `encrypt_type` `["3"]`) | camera | 443 | `admin` and the cloud password |

The H500 adds `sv` 1, `connect_type` `wired` and `product_name`
`Smart HomeBase` to the H200 answer.

### Third-Party Compatibility

Recent firmware (seen on H100 1.7.10) answers HTTP 403 to `handshake1` of
KLAP when the "Third-Party Compatibility" setting of the Tapo app is off.
Unconfirmed: that switching on two-factor authentication for the account
turns the setting off as well, and that switching the setting off and on
again in the app restores local access; a hub observed through both changes
would confirm them. A client should translate HTTP 403 on `handshake1` into
a message that names this setting.

The integration does so. HTTP 403 on `handshake1` or `handshake2` of a new
session is the compatibility refusal: the configuration flow shows the error
`third_party_compatibility`, and an entry already set up raises the repair
issue `third_party_compatibility` and retries the setup after 30 seconds.
The repair issue is deleted as soon as the hub logs in again.

On firmware that has TPAP, the setting decides which schemes the hub
accepts. The unauthenticated TPAP request
`{"method":"login","params":{"sub_method":"discover"}}` sent to `/` on port
80 tells them apart (shapes in [../protocols/tpap.md](../protocols/tpap.md)):

| Setting | Discover answer | Schemes the hub accepts |
|---|---|---|
| Off | `result.sub_method` `discover`, a `result.tpap` object (`tls` 0, `port` 80, `pake` [2]) and `result.mac` | TPAP only: KLAP is refused with HTTP 403 on `handshake1` or `handshake2`, and the AES key exchange is refused as well. |
| On | `result.tpap_preferred` false, without a `tpap` object | The scheme the hub announces at discovery (AES or KLAP). Unconfirmed: that a hub announcing AES may still refuse the AES key exchange with `1003` and then accept a TPAP login with `tls` 0, port 80 and `pake` [2], although the discover answer did not offer it; the integration acts on it (below). |
| Firmware without TPAP | Unconfirmed: `{"error_code": 1003}` | AES or KLAP, as announced. |

Other signs that the scheme of a hub changed:

- A KLAP `handshake1` answered with status 200 and a body that is not the
  48 bytes of the KLAP answer (an HTML page): the firmware no longer speaks
  KLAP. Unconfirmed: no capture of such an answer is known; the integration
  takes it as a move to TPAP.
- An AES key exchange answered `1003` before any login. Unconfirmed: that
  the firmware then moved to TPAP (or to KLAP), as for the setting above;
  the integration takes it as a move to TPAP. After a successful key
  exchange, `1003` is a refusal of the session or of the credentials
  instead (see [../protocols/transports.md](../protocols/transports.md)).
- HTTP 403 on a KLAP request of an established session is a lost session,
  not a compatibility refusal: a new handshake follows.

Unconfirmed: the details of the TPAP login of an H100 on firmware 1.7.10
(the `pake` list and the password form it asks for); its discover answer
and a TPAP login would confirm them.

How the integration identifies the scheme of a hub, before it asks for the
account and again whenever the stored scheme stops working (after a
firmware update, for example):

- The UDP discovery answer gives the scheme when the hub answers it: `AES`,
  `KLAP` or `TPAP` in `mgt_encrypt_schm.encrypt_type`, or a `tpap` object
  whose `pake` list holds 2. A `tpap_preferred` false without a `tpap`
  object does not select TPAP.
- A hub silent over UDP is asked over HTTP, without credentials: the TPAP
  discover request first (Unconfirmed: that it does not count towards a
  lockout), then the first KLAP handshake, then the AES key exchange, all
  on port 80. A port the user gave wins over the announced one.
- An AES key exchange refused with `1003` before any login, or a KLAP
  `handshake1` answered with an HTML page, sends the integration to the TPAP
  discover request; a hub that offers nothing there gets the usual TPAP
  settings (plain HTTP, port 80, `pake` [2]). Unconfirmed: that a hub moved
  to TPAP answers the older exchanges in either of these ways.
- AES over HTTP is stored with login version 2 (Unconfirmed: that every hub
  identified by its key exchange expects that version). The AES login is
  tried with the account e-mail as typed, then, when it is refused, once
  more with the e-mail trimmed and in lower case if that differs from what
  was typed (the hub keeps the address as the account was created).
- TPAP of the smart dialect is driven with `pake` 2 (the account password)
  only, the cipher suite 1 and the channel cipher `aes_128_ccm`; an offer
  that asks for anything else (setup mode passcode only, another suite, a
  TLS mode other than 0 or 1) is refused as unsupported. The `dac` and
  `noc` flags of an offer take no part in the choice: a KH100 on firmware
  1.8.0 offers `{"tls":0,"dac":1,"noc":1,"pake":[2],"port":80}` and is
  driven over SPAKE2+ with the account password. The password form `passwd_id`
  4 is taken (Unconfirmed: that an H110 on 1.5.4 asks for it); the other
  forms follow
  [../protocols/tpap.md](../protocols/tpap.md).
- An entry whose hub refuses its stored scheme, or announces another, is
  identified again at setup (a hub that names TPAP, or turns local
  applications away, is asked the TPAP discover request alone first), and
  the parameters found are stored once the hub logged in with them. They
  never replace a stronger scheme already stored for the same hub (AES,
  then KLAP, then TPAP, from the weakest), since whatever answers in place
  of the hub could announce a weaker one. When identification ends on a
  scheme the integration cannot use, or a weaker one, at two setup
  attempts, the repair issue `login_scheme` is raised; setup attempts that
  fail for another reason neither count nor clear the count, which a
  successful setup, the removal of the entry or a restart of Home Assistant
  starts over (see
  [README.md](README.md#what-happens-to-an-unsupported-device)). A
  successful login deletes the issue.

### Network paths

Unconfirmed: a hub on another VLAN completes the KLAP handshake and then
times out on every request, because its answers take another path; a hub
observed across two VLANs would confirm it. Nothing in
the protocol tells this apart from an offline hub.

## Hub identity: get_device_info

`get_device_info` takes no parameters. Every H100 and KH100 answers the
members below, and so does the H110 (the KH100 1.7.5 and the H110 add
`subg_phyid`).

| Member | JSON type | Unit or encoding | Values seen | Use |
|---|---|---|---|---|
| `device_id` | string | 40 hexadecimal characters | `0123456789ABCDEF0123456789ABCDEF01234567` | Stable identity of the hub; every child repeats it in `parent_device_id`. |
| `model` | string | | `H100`, `KH100` | Model without region. |
| `type` | string | | `SMART.TAPOHUB`, `SMART.KASAHUB` | Family. |
| `specs` | string | sales region | `EU`, `UK`, `AU` | |
| `hw_ver` | string | | `1.0` | Hardware revision. |
| `fw_ver` | string | `x.y.z Build yymmdd Rel.hhmmss` | `1.5.10 Build 240207 Rel.175759` | Firmware. Keep the text as it is for display; compare versions on the `x.y.z` part. |
| `hw_id`, `fw_id`, `oem_id` | string | 32 hexadecimal characters | | Build identifiers; sensitive, to be masked in diagnostics. |
| `mac` | string | dash separated, upper case | `00-00-5E-00-53-01` | |
| `ip` | string | IPv4 | `192.0.2.10` | |
| `ssid` | string | Base64 of the UTF-8 Wi-Fi name | | Sensitive. |
| `rssi` | integer | dBm | −30 to −62 | Wi-Fi signal of the hub. |
| `signal_level` | integer | bars, 0 to 3 | 2, 3 | |
| `nickname` | string | Base64 of the UTF-8 name given in the app | | Device name. |
| `avatar` | string | icon of the app | `hub`, `kasa_hub`, empty | |
| `lang` | string | locale | `en_US`, `de_DE`, empty | Language of the app at setup. |
| `region` | string | IANA zone | `Europe/London`, `Pacific/Auckland`, empty when never set | Time zone of the hub, used for every child too. |
| `time_diff` | integer | minutes east of UTC | 0, 60, 720 | |
| `has_set_location_info` | boolean | | `true`, `false` | Whether the location below was set. |
| `latitude`, `longitude` | integer | degrees × 10 000 | −1879048193 when `has_set_location_info` is false | Location set in the app; sensitive. −1879048193 is no coordinate: it stands for no location. |
| `in_alarm` | boolean | | `false`, `true` | The siren sounds (see [Siren](#siren)). |
| `in_alarm_source` | string | | `""` when idle; `ring` seen after `play_alarm` | What started the siren. Other values Unconfirmed. |
| `overheated` | boolean | | `false` | Overheating protection. |
| `subg_phyid` | string | short text | `f863p35` | Seen on a KH100 1.7.5 and on H110 1.4.4 and 1.5.4, with the same value on different hubs and models: it names a profile of the sub-GHz radio, not one hub. Meaning Unconfirmed. |

Example (placeholders):

```json
{
  "method": "get_device_info",
  "result": {
    "avatar": "hub",
    "device_id": "0123456789ABCDEF0123456789ABCDEF01234567",
    "fw_id": "00000000000000000000000000000000",
    "fw_ver": "1.5.10 Build 240207 Rel.175759",
    "has_set_location_info": true,
    "hw_id": "00000000000000000000000000000000",
    "hw_ver": "1.0",
    "in_alarm": false,
    "in_alarm_source": "",
    "ip": "192.0.2.10",
    "lang": "en_US",
    "latitude": 0,
    "longitude": 0,
    "mac": "00-00-5E-00-53-01",
    "model": "H100",
    "nickname": "SHViIGR1IHNhbG9u",
    "oem_id": "00000000000000000000000000000000",
    "overheated": false,
    "region": "Europe/Paris",
    "rssi": -45,
    "signal_level": 3,
    "specs": "EU",
    "ssid": "TmV0d29yaw==",
    "time_diff": 60,
    "type": "SMART.TAPOHUB"
  },
  "error_code": 0
}
```

The hub answers `get_device_usage` with an empty object: it has no usage
counters, and the read is wasted traffic on a hub.

## Hub components

`component_nego` (no parameters) answers `result.component_list`, a list of
`{"id": "<name>", "ver_code": <integer>}` entries. The hub components, by
firmware:

| Component | Version | H100 1.2.3 | H100 1.5.5 | H100 1.5.10 | H100 1.5.23 | KH100 1.2.3 | KH100 1.5.6 | KH100 1.5.12 | KH100 1.7.5 | What it gives |
|---|---|---|---|---|---|---|---|---|---|---|
| `device` | 2 | yes | yes | yes | yes | yes | yes | yes | yes | `get_device_info`, `set_device_info`, `get_device_usage` (empty on a hub) |
| `firmware` | 2 | yes | yes | yes | yes | yes | yes | yes | yes | `get_latest_fw`, `get_fw_download_state`, `fw_download`; version 2 adds `get_auto_update_info` and `set_auto_update_info` |
| `quick_setup` | 3 | yes | yes | yes | yes | yes | yes | yes | yes | Wi-Fi onboarding, `qs_component_nego` |
| `inherit` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | `get_inherit_info` (settings carried over from a replaced hub) |
| `time` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | `get_device_time`, `set_device_time` |
| `device_local_time` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | Local time handling; no read of its own is known |
| `wireless` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | `get_wireless_scan_info` |
| `account` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | Cloud account binding |
| `synchronize` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | Cloud synchronisation |
| `sunrise_sunset` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | Sunrise and sunset times for the LED night mode and rules |
| `led` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | `get_led_info`, `set_led_info` |
| `cloud_connect` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | `get_connect_cloud_state` |
| `iot_cloud` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | Cloud service |
| `child_device` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | `get_child_device_list`, `get_child_device_component_list` |
| `child_quick_setup` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | Pairing: `get_support_child_device_category`, `begin_scanning_child_device`, `get_scan_child_device_list`, `add_child_device_list`, `remove_child_device_list` |
| `child_inherit` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | Settings carried over to a replaced child |
| `control_child` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | `control_child` relay |
| `alarm` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | Siren: `get_alarm_configure`, `set_alarm_configure`, `get_support_alarm_type_list`, `play_alarm`, `stop_alarm` |
| `alarm_logs` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | Siren history; its read is unknown (see [Unconfirmed points](#unconfirmed-points)) |
| `device_load` | 1 | yes | yes | yes | yes | yes | yes | yes | yes | `get_device_load_info` |
| `localSmart` | 1 or 2 | no | 1 | 1 | 2 | no | 1 | 1 | 2 | Local rules run by the hub (see [Local rules and push](#local-rules-and-push)) |
| `matter` | 3 | no | yes | yes | yes | no | no | no | yes | Matter bridge, `get_matter_setup_info` |
| `chime` | 1 or 2 | no | no | 1 | 1 | no | no | no | 2 | Presumably the hub ringing for a doorbell; no read is known |
| `support_presence_sensor` | 1 | no | no | no | no | no | no | no | yes | Presence sensors; no read is known |
| `migrate` | 1 | no | no | no | no | no | no | no | yes | Presumably the migration of the hub's settings; no read is known |
| `tpap` | 1 | no | no | no | no | no | no | no | yes | The TPAP login is available |
| `noc` | 1 | no | no | no | no | no | no | no | yes | Presumably the Matter node operational certificate; no read is known |

`qs_component_nego` (quick setup negotiation) answers a short list
(`quick_setup`, `sunrise_sunset`, `iot_cloud`, `inherit`, `firmware`,
`matter`) and `extra_info` = `{"device_model", "device_type", "is_klap"}`;
`is_klap` is `false` on an AES hub, `true` on a KLAP hub and absent on H100
1.2.3. It is of no use once the transport is known.

A read must be sent only when its component is listed: an unlisted read is
answered −1002 (unknown method) or −1001 and costs a round trip.

## Hub methods

All methods below are sent to the hub itself (not relayed) and take no
parameters unless stated. Batches of at most five methods in a
`multipleRequest` are accepted (see
[../protocols/requests.md](../protocols/requests.md)).

### Reads

| Method | Component | Answer members (JSON type, unit, values) |
|---|---|---|
| `get_device_info` | `device` | See [Hub identity](#hub-identity-get_device_info). |
| `get_device_usage` | `device` 2 | `{}` on every hub. |
| `get_device_time` | `time` | `region` (string, IANA zone), `time_diff` (integer, minutes east of UTC), `timestamp` (integer, epoch seconds). A hub never set up answers `region` `""` and a timestamp in January 2000. |
| `get_connect_cloud_state` | `cloud_connect` | `status` (integer): 0 on hubs set up in the app and 1 on hubs never set up (no time zone, no location), so 0 means connected to the vendor cloud and 1 not connected. Unconfirmed: 2 for a hub trying to reach the cloud (such as one that lost its internet access) and 3 for one disconnecting. The integration shows 0 as connected and any other value as not connected. |
| `get_device_load_info` | `device_load` | `cur_load_num` (integer, 0 to 24 seen; a load figure, not the number of children), `max_load_num` (integer, 64; read as the most children a hub takes, Unconfirmed), `load_level` (string, `light`), `total_memory` (integer, 4352), `used_memory` (integer, 1451 to 1712). |
| `get_led_info` | `led` | `led_rule` (string: `always`, `never`, `night_mode`), `led_status` (boolean, LED lit now), `night_mode` (object: `night_mode_type` string `sunrise_sunset`, `start_time` and `end_time` integers in minutes after midnight such as 1259 and 358, `sunrise_offset` and `sunset_offset` integers in minutes), `bri_config` (object: `bri_type` `overall`, `overall_bri` integer 50; H100 1.5.23 only). |
| `get_auto_update_info` | `firmware` 2 | `enable` (boolean), `time` (integer, minutes after midnight: 180 or 900), `random_range` (integer, minutes: 120). The hub installs updates at `time` plus a random delay up to `random_range`. |
| `get_latest_fw` | `firmware` | See [Firmware](#firmware-of-the-hub-and-of-its-children). |
| `get_fw_download_state` | `firmware` | See [Firmware](#firmware-of-the-hub-and-of-its-children). |
| `get_inherit_info` | `inherit` | `null`, or `{"inherit_status": false}`. |
| `get_wireless_scan_info` | `wireless` | `ap_list` (list of `{bssid, channel, cipher_type, key_type, signal_level, ssid}`; `key_type` `none`, `wpa2_psk` or `wpa3_sae`; `ssid` in Base64), `start_index`, `sum`, `wep_supported` (boolean). Paged with `{"start_index": n}` like the child list, except on 1.2.3, which returns the whole list. Sensitive: it lists the neighbouring networks. |
| `get_matter_setup_info` | `matter` | `setup_code` (string, 11 digits), `setup_payload` (string, `MT:` text of the QR code). Sensitive: whoever has them can pair the hub with a Matter controller. |
| `get_alarm_configure` | `alarm` | See [Siren](#siren). |
| `get_support_alarm_type_list` | `alarm` | See [Siren](#siren). |
| `get_child_device_list` | `child_device` | See [Child list](#child-list). |
| `get_child_device_component_list` | `child_device` | See [Child list](#child-list). |
| `get_support_child_device_category` | `child_quick_setup` | See [Pairing and unpairing](#pairing-and-unpairing). |
| `component_nego` | | See [Hub components](#hub-components). |

### Writes

| Method | Params | Effect |
|---|---|---|
| `set_device_info` | writable members of `get_device_info`, such as `{"nickname": "<Base64 name>"}` | Renames the hub: a `get_device_info` read afterwards returns the new name. |
| `set_device_time` | `{"timestamp": <epoch s>, "time_diff": <minutes>, "region": "<IANA zone>"}` (`region` optional) | Sets the clock. To set the time only, send `time_diff` and `region` as last read. Unconfirmed: that a hub applies it; a write followed by `get_device_time` would confirm it. |
| `set_led_info` | the whole object read with `get_led_info`, with `led_rule` changed (`always`, `never` or `night_mode`) | LED rule. Sending only `led_rule` is not known to work; always send the whole object. |
| `set_auto_update_info` | the whole object read with `get_auto_update_info`, with `enable` changed | Automatic updates. |
| `device_reboot` | `{"delay": 1}` | Restarts the hub after the delay in seconds. Every child is unreachable until the hub is back. Unconfirmed: that child reads keep failing for minutes after the restart (see [Quirks](#quirks-and-failure-modes)). |
| `fw_download` | none | Starts the installation of the firmware `get_latest_fw` offers. |
| `set_alarm_configure`, `play_alarm`, `stop_alarm` | | See [Siren](#siren). |
| `control_child` | | See [Addressing a child](#addressing-a-child). |
| pairing methods | | See [Pairing and unpairing](#pairing-and-unpairing). |
| `debug_nbus` | | See [Local rules and push](#local-rules-and-push). |

## Siren

The H100 and the KH100 have a loudspeaker that serves as a siren and as a
chime. It is driven by the component `alarm` (version 1 on
every firmware seen).

### Reads

| Method | Answer members | Values |
|---|---|---|
| `get_alarm_configure` | `type` (string), `volume` (string), `duration` (integer, seconds) | `type` is one of the tone names below; `volume` is `mute`, `low`, `normal` or `high` (`low` and `high` seen); `duration` 10 and 300 seen |
| `get_support_alarm_type_list` | `alarm_type_list` (list of strings) | The 19 tone names below, in this order, identical on every hub and firmware seen |
| `get_device_info` | `in_alarm` (boolean), `in_alarm_source` (string) | `in_alarm` true while the siren sounds; `in_alarm_source` empty when idle |

Tone names (`alarm_type_list`): `Doorbell Ring 1`, `Doorbell Ring 2`,
`Doorbell Ring 3`, `Doorbell Ring 4`, `Doorbell Ring 5`, `Doorbell Ring 6`,
`Doorbell Ring 7`, `Doorbell Ring 8`, `Doorbell Ring 9`, `Doorbell Ring 10`,
`Phone Ring`, `Alarm 1`, `Alarm 2`, `Alarm 3`, `Alarm 4`, `Dripping Tap`,
`Alarm 5`, `Connection 1`, `Connection 2`. The H200 siren offers the same
names in the same order. The list is static: read it once per connection.

### Writes

| Method | Params | Effect |
|---|---|---|
| `set_alarm_configure` | the whole object `{"type", "volume", "duration"}` as read, with the member to change replaced | Stores the default tone, volume and duration |
| `play_alarm` | optional `alarm_type` (tone name), `alarm_volume` (`mute`, `low`, `normal`, `high`), `alarm_duration` (integer, seconds) | Starts the siren. A member left out takes the stored value, except the duration (below). |
| `stop_alarm` | none (`params` absent or `null`) | Stops the siren |

Behaviour of `play_alarm`:

- `alarm_duration` absent: the siren plays until `stop_alarm`, whatever
  duration is stored. `n` (above 0): the siren plays for `n` seconds at
  least. An absent duration combined with a lost `stop_alarm` leaves the
  siren sounding, so a client always sends one.
- `alarm_duration` `0` plays the tone once: `in_alarm` turns false again
  almost at once while the tone is still sounding (about 4 seconds for
  `Doorbell Ring 1` and `Phone Ring`, 6 for `Alarm 1`, 10 for `Alarm 2`
  and 16 for `Alarm 3`), and with `alarm_volume` `mute` nothing at all can
  be observed.
- `alarm_volume` `mute` sets `in_alarm` true, with `in_alarm_source`
  `ring`, without any sound: a silent alarm that rules and the app can
  still see. A volume word the hub does not know is not refused: the hub
  plays at its stored volume.
- An unknown tone name is refused with −1008 (invalid parameters).
- Unconfirmed: a setting written with `set_alarm_configure` just before
  `play_alarm` may not be applied yet when the siren starts. Passing the
  tone, volume and duration in `play_alarm` itself avoids the question.
- After `play_alarm`, `in_alarm_source` was seen as `ring`. Other values
  (likely the source of a rule or of a child alarm) are Unconfirmed.

Example (placeholders):

```json
{"method": "play_alarm", "params": {"alarm_type": "Alarm 1", "alarm_volume": "high", "alarm_duration": 30}}
{"error_code": 0}
{"method": "stop_alarm"}
{"error_code": 0}
```

How the integration sounds the siren: `play_alarm` always carries
`alarm_volume` and `alarm_duration`, and `alarm_type` only when a tone is
known. A tone, volume or duration the user does not give is the one
`get_alarm_configure` stores; a volume or duration the hub does not tell
(or that cannot be stored, such as a duration out of range) is replaced by
the defaults `normal` and 300 seconds, which is logged at debug level. A hub
that stores no tone of its list is sent no `alarm_type` and plays the tone
it picks. A duration of 0 is sent as given, and the hub plays the tone
once; any other duration makes the integration read the hub again once it
has passed, so that the siren entity follows `in_alarm` back to off.
`stop_alarm` turns it off.

Ranges for a client:

- Duration: 1 to 600 seconds is the range used for the H100 and KH100
  (the siren entity also takes 0, sent as given); the hub was seen
  storing 300. For the H200 and H500 the integration uses 1 to 6000
  seconds. Unconfirmed: the true maximum of the H100; a
  `set_alarm_configure` above 600 would show it.
- Volume words: `mute`, `low`, `normal`, `high`. From a 0 to 1 level (as the
  siren platform of Home Assistant gives it): 0 → `mute`, above 0 up to 1/3
  → `low`, up to 2/3 → `normal`, above → `high`; back to a level: `mute` 0,
  `low` 1/3, `normal` 2/3, `high` 1. The hub takes the words: never send a
  number as `alarm_volume`.
- A tone must be one of `alarm_type_list`; a client checks it before
  sending, since the hub answers −1008 to any other name.
- The H200 and H500 have their own siren methods (`getSirenConfig`,
  `setSirenConfig`, `getSirenTypeList`, `getSirenStatus`, `setSirenStatus`)
  with the volume as a number written as text (`"1"` to `"10"`; `"6"` seen
  on an H500); see [camera-hubs.md](camera-hubs.md).

### Hubs without the siren reads

An H100 on firmware 1.2.3 lists the component `alarm` (version 1), but no
answer of `get_alarm_configure` or `get_support_alarm_type_list` is known
from that firmware (nor of `get_device_load_info`, although it lists
`device_load`). Unconfirmed: whether that firmware answers these reads; a
read of each would confirm it. A client therefore builds the siren from the
component and `in_alarm` alone, sends no `alarm_type` when it has no tone
list, and takes the defaults (volume `normal`, duration 300 seconds, the
stored value seen on a KH100 1.2.3) when the configuration is absent,
refused, `null` or `{}`.

## Child list

### Requests

| Method | Params | Answer |
|---|---|---|
| `get_child_device_list` | none on the first page, then `{"start_index": n}` | `child_device_list` (list of child entries), `start_index` (integer, index of the first entry of this page), `sum` (integer, number of children) |
| `get_child_device_component_list` | none on the first page, then `{"start_index": n}` | `child_component_list` (list of `{"device_id", "component_list": [{"id", "ver_code"}]}`), `start_index`, `sum` |

Each entry of `child_device_list` is the full state of one child, the same
object the child would answer to `get_device_info` minus a few members (see
[hub-children.md](hub-children.md#list-entry-and-get_device_info)). It is the
source of every reading of every child: temperature, humidity, contact,
motion, leak, battery, signal, valve state, switch state.

### Paging

- The hub serves **10 entries per page**. The second page is asked with
  `{"start_index": 10}`, the third with `{"start_index": 20}`, and so on: the
  index is the number of entries already received, not the page number and
  not the last index plus one (asking for 11 loses one child).
- `get_device_load_info.max_load_num` is 64, read as the most children a
  hub takes. Unconfirmed: `cur_load_num` is not the number of children, so
  both may count load units rather than children.
- Each list is paged on its own: the device list and the component list may
  need a different number of pages, and **their entries come in different
  orders**. Join them on `device_id`, never by position.
- Never send `get_child_device_list` and `get_child_device_component_list`
  in the same batch: on a busy hub with many children the batch is slow and
  a time-out of the batch loses both. A KH100 on firmware 1.8.0 with 15
  children left such a batch unanswered for about 5.8 seconds, until the
  client gave up.
- An empty hub answers `{"child_device_list": [], "start_index": 0, "sum": 0}`.

A read of the list is **complete** only when the number of entries received
equals `sum`. Anything else is a failed read, to be treated as "nothing
learned" and never as "fewer children":

- a page that is empty, or that holds fewer entries than expected, before
  `sum` is reached;
- a page whose `start_index` is not the index asked for (the hub ignored
  the index and served the first page again);
- an answer without the list member, such as `{"start_index": 0, "sum": 0}`
  (seen on camera hubs that do have children);
- a list in which a `device_id` appears twice;
- a component list answer without `child_component_list`;
- an error on any page, including −1001 and `INTERNAL_QUERY_ERROR`
  (Unconfirmed: that hubs answer these for minutes after a reboot);
- more pages than the most a hub can need (7 pages for 64 children; a cap
  such as 50 pages also protects against a hub that keeps announcing more).

A child must be removed only when a complete list omits it, on several
consecutive complete reads, or when the user unpairs it. A child missing
from an incomplete read stays.

As built, the integration reads both lists in pages within one query of
the hub, asking each page from the number of entries already received. A
list is complete when it reaches its `sum`; a list without `sum` is complete
when a page comes empty or shorter than the one before. A first page that
fails fails the read; any later fault, a page that comes empty or short
before `sum`, announces another `sum`, starts elsewhere than asked, lacks
its list member, repeats a `device_id` or holds an entry without one, and
reaching 50 pages, end the list as incomplete with the entries read so far.
A page that would take the list beyond 256 children (`MAX_CHILDREN`), or
its size beyond what 256 children take in compact JSON, is left out and ends
the list. Then:

- every child the list holds gets its entry and its reachability, complete
  list or not, unless its entry is malformed: an entry whose `device_id` is
  not a text of 1 to 64 hexadecimal digits is left out of the list, and an
  entry in which a member that tells what the child is or whether it is
  within reach is not of its type (a text, or a boolean for `online`) is
  skipped for that list, the child keeping what it had and going out of
  reach after 3 such lists in a row; both are logged once at warning level
  (see
  [hub-children.md](hub-children.md#availability));
- new children are added only from a complete list and a well-formed
  entry, at most 256, and their components are read first (a child left
  out of a component list that holds others is asked again later, without
  blocking the others);
- a child missing from a complete list is marked out of reach at once and
  removed after 3 complete lists without it (`CHILD_REMOVAL_LISTS`), or at
  the first complete list without it when it was unpaired from Home
  Assistant and no list held it since;
- a list cut short never removes anything.

### Example (placeholders)

```json
{"method": "get_child_device_list"}
{
  "result": {
    "child_device_list": [
      {
        "at_low_battery": false,
        "avatar": "sensor_t110",
        "bind_count": 1,
        "category": "subg.trigger.contact-sensor",
        "device_id": "0123456789ABCDEF0123456789ABCDEF0123456A",
        "fw_ver": "1.9.0 Build 230704 Rel.154531",
        "hw_id": "00000000000000000000000000000000",
        "hw_ver": "1.0",
        "jamming_rssi": -113,
        "jamming_signal_level": 1,
        "lastOnboardingTimestamp": 1700000000,
        "mac": "00005E005302",
        "model": "T110",
        "nickname": "UG9ydGUgZCdlbnRyw6ll",
        "oem_id": "00000000000000000000000000000000",
        "open": false,
        "parent_device_id": "0123456789ABCDEF0123456789ABCDEF01234567",
        "region": "Europe/Paris",
        "report_interval": 16,
        "rssi": -56,
        "signal_level": 3,
        "specs": "EU",
        "status": "online",
        "status_follow_edge": false,
        "type": "SMART.TAPOSENSOR"
      }
    ],
    "start_index": 0,
    "sum": 1
  },
  "error_code": 0
}
{"method": "get_child_device_component_list"}
{
  "result": {
    "child_component_list": [
      {
        "device_id": "0123456789ABCDEF0123456789ABCDEF0123456A",
        "component_list": [
          {"id": "device", "ver_code": 2},
          {"id": "quick_setup", "ver_code": 3},
          {"id": "trigger_log", "ver_code": 1},
          {"id": "time", "ver_code": 1},
          {"id": "device_local_time", "ver_code": 1},
          {"id": "account", "ver_code": 1},
          {"id": "synchronize", "ver_code": 1},
          {"id": "cloud_connect", "ver_code": 1},
          {"id": "iot_cloud", "ver_code": 1},
          {"id": "firmware", "ver_code": 1},
          {"id": "localSmart", "ver_code": 1},
          {"id": "battery_detect", "ver_code": 1}
        ]
      }
    ],
    "start_index": 0,
    "sum": 1
  },
  "error_code": 0
}
```

### Categories

| `category` | Family (`type`) | Models | Details |
|---|---|---|---|
| `subg.trigger.motion-sensor` | `SMART.TAPOSENSOR` | T100 | [hub-children.md](hub-children.md#t100-motion-sensor) |
| `subg.trigger.contact-sensor` | `SMART.TAPOSENSOR` | T110 | [hub-children.md](hub-children.md#t110-contact-sensor) |
| `subg.trigger.water-leak-sensor` | `SMART.TAPOSENSOR` | T300 | [hub-children.md](hub-children.md#t300-water-leak-sensor) |
| `subg.trigger.temp-hmdt-sensor` | `SMART.TAPOSENSOR` | T310, T315 | [hub-children.md](hub-children.md#t310-and-t315-temperature-and-humidity-sensors) |
| `subg.trigger.button` | `SMART.TAPOSENSOR` | S200B, S200D | [hub-children.md](hub-children.md#s200b-button-and-s200d-remote-dimmer) |
| `subg.plugswitch.switch` | `SMART.TAPOSWITCH` | S210, S220 | [hub-children.md](hub-children.md#s210-and-s220-battery-light-switches) |
| `subg.trv` | `SMART.KASAENERGY` | KE100, KE110 | [hub-children.md](hub-children.md#ke100-thermostatic-radiator-valve) |
| `camera` | `SMART.IPCAMERA`, `SMART.TAPODOORBELL` | battery cameras and doorbells | Camera hubs only: [camera-hubs.md](camera-hubs.md). The H500 names this category `ipcamera` in its list of categories it can pair; whether its child list says `camera` or `ipcamera` is Unconfirmed, and the integration takes either. |
| `ir.remote` | `SMART.TAPOREMOTE` | IR remotes stored by the H110 | H110 only: [ir-hubs.md](ir-hubs.md). An entry of this category can carry a `device_id` derived from the hub's: the hub's 40 characters followed by `030B0001` (48 characters in all). Unconfirmed: whether such an entry is an internal child of the infrared side or a stored remote, and the identifiers of further remotes. The integration skips every entry of this category, with no device and no entity. |

The family `SMART.KASAENERGY` of the radiator valves names the Kasa brand
even when the valve is paired with a Tapo H100. A child whose category is
unknown must be skipped (and logged once), never allowed to break the hub or
its other children. A `subg.` category the client does not know still
carries the members common to every child, so a
client can show its availability, battery, signal and firmware without
knowing the type.

The integration gives each category a device kind: the seven categories
above become a motion sensor, contact sensor, leak sensor, climate sensor,
button, switch and thermostat; any other `subg.` category becomes an
accessory with the entities common to every child (see
[hub-children.md](hub-children.md#entities-common-to-every-child)); `camera`
and `ipcamera` are taken from a camera hub only. Every other entry
(`ir.remote`, an entry without category) is left to the hub, which is
logged once at debug level, and listed by category and model under
`skipped` in the diagnostics.

## Addressing a child

Children have no network address and no login: every request to a child
travels inside a request to its hub, on the hub's session, with the hub's
account. A child never asks for credentials of its own.

### The control_child relay

```json
{
  "method": "control_child",
  "params": {
    "device_id": "0123456789ABCDEF0123456789ABCDEF0123456A",
    "requestData": {"method": "get_device_info", "params": null}
  }
}
```

- `requestData` is the inner request. It always carries `params`, `null`
  when the method has none.
- The answer of the child is under `result.responseData`, in the usual form
  `{"result": {...}, "error_code": n}`.
- Several methods for one child go in one inner `multipleRequest`; their
  answers come in `result.responseData.result.responses`, each with its
  `method`, `result` and `error_code`, and are matched by method name:

```json
{
  "method": "control_child",
  "params": {
    "device_id": "0123456789ABCDEF0123456789ABCDEF0123456A",
    "requestData": {
      "method": "multipleRequest",
      "params": {"requests": [
        {"method": "get_connect_cloud_state"},
        {"method": "get_trigger_logs", "params": {"page_size": 5, "start_id": 0}}
      ]}
    }
  }
}
{
  "result": {"responseData": {"result": {"responses": [
    {"method": "get_connect_cloud_state", "result": {"status": 0}, "error_code": 0},
    {"method": "get_trigger_logs", "result": {"logs": [], "start_id": 0, "sum": 0}, "error_code": 0}
  ]}}},
  "error_code": 0
}
```

- The outer `control_child` carries the usual `request_time_milis` and
  `terminal_uuid` members of a smart request.
- One method can travel bare (`requestData` = the request) or as an inner
  `multipleRequest` of one; hubs accept both forms. An inner batch is not
  limited to five methods by the client, but a hub may answer fewer inner
  responses than it was sent: every method left unanswered must be sent
  again, alone.
- Unconfirmed: whether a hub accepts several `control_child` entries (or a
  `control_child` next to its own reads) inside one outer
  `multipleRequest`; a capture of such a batch on an H100 would confirm it.
  The integration tries it when it relays one method to each of several
  children (the trigger logs): up to five relays per outer batch, answers
  paired by position. A batch the hub refuses as a whole, a relay refused
  inside it, or answers that cannot be paired, make it send one
  `control_child` per child from that batch on. It tries a shared batch
  again after 10 queries without one or after one hour, both multiplied by
  two at each new refusal in a row up to 24 times (240 queries or 24
  hours). When the batched read of the trigger
  logs times out, the same cycle asks each child alone.
- An inner batch the child does not understand, or one answered with
  nothing at all, is sent again method by method; a top-level `1200` from
  the hub makes it re-send the methods alone as well.
- Every relay is one wire request to the hub. The hub serves one request at
  a time: relays and the hub's own reads must be serialised on one lock per
  hub.
- An error of the relay itself (child unknown, child unreachable) comes as
  the `error_code` of the outer answer, or of the `control_child` entry of an
  outer batch, and concerns that child only: it must never be taken as a
  loss of the hub session.
- A paged list asked from a child (trigger logs, schedule rules) is paged
  by the client through further relays; the hub does not continue it.

### What children answer

Children answer the methods of their own components (see
[hub-children.md](hub-children.md)). They answer −1001 to the methods of the
hub's own clock, usage and update settings, even though some list the
components: `get_device_time`, `get_device_usage` (except S210 and S220),
`get_auto_update_info` and `qs_component_nego`. Time-related values of a
child use the hub's `region` and `time_diff`.

### Writes to an offline child

Unconfirmed: the hub answers a write to a child whose `status` is `offline`
only after a long delay, which would hold the hub lock for that time. The
integration refuses such writes locally, without sending them, with the
error `child_offline`. Reads may still be sent; they fail or return the
last known state.

### Camera hubs

An H200 or H500 relays with `controlChild` instead (see
[Hubs of the camera dialect with smart children](#hubs-of-the-camera-dialect-with-smart-children));
`control_child` sent to them is refused with −40106.

## Pairing and unpairing

Pairing is driven by the component `child_quick_setup`.

### Categories the hub can pair

`get_support_child_device_category` answers, on every H100 and KH100:

```json
{"device_category_list": [{"category": "subg.trv"}, {"category": "subg.trigger"}, {"category": "subg.plugswitch"}]}
```

These are category prefixes: `subg.trigger` covers every sensor and button.
The list is static; read it once when a pairing starts.

### Pairing sequence

| Step | Request | Answer and notes |
|---|---|---|
| 1 | `begin_scanning_child_device`, no params | The accessory must be in pairing mode (button held until its LED blinks). |
| 2 | wait | About 10 seconds, or poll step 3 every few seconds until `scan_status` is `idle`, giving up some seconds after `scan_wait_time` (28 seconds) has passed. |
| 3 | `get_scan_child_device_list` with `{"scan_list": <device_category_list of the step above>}` | `child_device_list` (list of `{"device_id", "category", "device_model", "name"}`, `name` in Base64), `scan_status` (`scanning` or `idle`), `scan_wait_time` (integer, seconds the hub keeps scanning: 28 seen). |
| 4 | stop when the list is empty | Nothing was found. |
| 5 | `add_child_device_list` with the latest answer of step 3, its `child_device_list` holding the entries found | The hub binds the accessories found. A hub pairs them when it is sent back the whole answer of step 3 (the list with `scan_status` and `scan_wait_time`); the integration sends that answer back whole, its other members as the hub answered them whatever the state of the search, with only the devices found in its list (`scan_add`). Unconfirmed: that a hub pairs from the list alone. |
| 6 | read the child list again | A found `device_id` that is now listed is paired. Read the component list again as well: a new child is only usable once its components are known. |

Example of step 3 (placeholders):

```json
{"method": "get_scan_child_device_list", "params": {"scan_list": [{"category": "subg.trv"}, {"category": "subg.trigger"}, {"category": "subg.plugswitch"}]}}
{
  "result": {
    "child_device_list": [
      {"device_id": "0123456789ABCDEF0123456789ABCDEF0123456B", "category": "subg.trigger.button", "device_model": "S200D", "name": "UzIwMEQ="}
    ],
    "scan_status": "idle",
    "scan_wait_time": 28
  },
  "error_code": 0
}
```

Unconfirmed: a sensor already bound to another hub is refused with
−40203; a pairing attempt with such a sensor would confirm it.

As built, the **Pair** button of a hub (key `pair`, shown when the hub
lists `child_quick_setup`, or `childQuickSetup` on a camera hub) starts the
search during the press and follows it as a background task, so that the
press returns once the hub searches:

1. The press reads the categories the hub can pair; when the read fails or
   gives nothing, it uses `subg.trv`, `subg.trigger` and `subg.plugswitch`
   (`SCAN_CATEGORIES`, plus `camera` and `ipcamera` on a camera hub). It
   then starts the scan; a hub that refuses to start it makes the press
   fail with the translated error of the hub.
2. The background task polls the findings every 3 seconds until
   `scan_status` is `idle` or the announced `scan_wait_time` (28 seconds
   when not announced, at most 120) has passed with a 10 second margin.
   Each device found is kept once, as the hub listed it last, up to 256;
   an entry whose `device_id` is not a text of 1 to 64 hexadecimal digits
   is dropped, which is logged once at warning level without the
   identifier.
3. It sends `add_child_device_list` with the latest answer of the search
   holding the devices found, or nothing when none were found (logged at
   info level), then reads the hub again. A failure of the poll or of the
   pairing is logged as a warning.
4. The new children appear through the next complete child list, without a
   reload.

A second press while a search runs raises the error `pairing_in_progress`.

### Unpairing

`remove_child_device_list` with `{"child_device_list": [{"device_id": "<child id>"}]}`,
then a full read of the child list. The child then has to be paired again
to be used.

As built, every sub-GHz child has an **Unpair** button (key `unpair`,
disabled by default, available while the hub is). It sends the request
above and reads the hub again at once. The child leaves Home Assistant at
the first complete list without it, unless a list read in between still
held it (the hub ignored the request or the device was paired again), in
which case it leaves after 3 lists without it like any other. A press on a
child the hub no longer lists raises the error `child_removed`.

### Camera hubs

An H200 or H500 pairs and unpairs with the methods of the camera dialect,
each with its parameters under `childControl`:

| Step | Request |
|---|---|
| Categories | `getSupportChildDeviceCategory` `{"childControl": {}}` → `device_category_list` `[{"category"}]`; an H500 on firmware 1.3.18 answered `ipcamera`, `subg.plugswitch` and `subg.trigger` (no `subg.trv`); no answer of an H200 is known |
| Start | `startScanChildDevice` `{"childControl": {"category": [<categories>]}}` |
| Poll | `getScanChildDeviceList` `{"childControl": {"category": [<categories>]}}` |
| Add | `addScanChildDeviceList` `{"childControl": {"child_device_list": [<entries found>]}}` |
| Unpair | `removeChildDeviceList` `{"childControl": {"child_device_list": [{"device_id": "<child id>"}]}}` |

Unconfirmed: the categories a camera hub expects in the scan requests and
the answers of the scan; a pairing captured from the Tapo app would confirm
them. The integration runs the same background sequence as above with
these methods. See [camera-hubs.md](camera-hubs.md).

## Trigger logs and event history

Events that leave no lasting state (a button press, a dial turn, a door
opened and closed between two reads, a leak that dried) only exist in the
**trigger log** the hub keeps for each child that has the component
`trigger_log` (T100, T110, T300, T310, T315, S200B, S200D, S210, S220; not
the KE100 and KE110). The hub pushes nothing to a local client: the log has
to be read.

### Request

`get_trigger_logs`, relayed to the child with `control_child`:

| Param | JSON type | Meaning |
|---|---|---|
| `start_id` | integer | Id from which entries are returned, going back in time. `0` returns the newest entries. |
| `page_size` | integer | Most entries returned. Without it the hub returns 5. Pages of 10 are answered, and much larger ones too (a page of 5000 was answered with 907 entries); no maximum is known. A client that asks for 10 should still fall back to 5 if the hub answers −1008. |

### Answer

| Member | JSON type | Meaning |
|---|---|---|
| `logs` | list | Entries, **newest first**, with strictly decreasing `id`. |
| `logs[].id` | integer | Sequence number, increasing within one child. The ids of one child may run without gaps (a motion sensor through an H110 1.4.4 logged 1 to 7) or leave gaps between consecutive entries (2 to 16 on a motion sensor of another hub). A gap does not mean a lost event, and ids of different children cannot be compared. Unconfirmed: that the gaps come from one counter the hub shares between its children. |
| `logs[].eventId` | string | Identifier of the event, UUID-like. Unique per event. |
| `logs[].timestamp` | integer | Epoch seconds (UTC), 1 second resolution. |
| `logs[].event` | string | Event name (table below). |
| `logs[].params` | object | Present for some events only (rotation angle, new switch state). |
| `start_id` | integer | Id of the newest entry returned, 0 when the log is empty. |
| `sum` | integer | Number of entries the hub still stores for this child, which can be far below the newest `id` (`start_id` 114 with `sum` 14 on a leak sensor). Older entries are pruned (see [Cost and limits](#cost-and-limits)). |

Example (placeholders):

```json
{"method": "get_trigger_logs", "params": {"page_size": 5, "start_id": 0}}
{
  "result": {
    "logs": [
      {"id": 2048, "eventId": "00000000-0000-4000-8000-000000000003", "timestamp": 1700000300, "event": "rotation", "params": {"rotate_deg": -60}},
      {"id": 2041, "eventId": "00000000-0000-4000-8000-000000000002", "timestamp": 1700000200, "event": "doubleClick"},
      {"id": 2035, "eventId": "00000000-0000-4000-8000-000000000001", "timestamp": 1700000100, "event": "singleClick"}
    ],
    "start_id": 2048,
    "sum": 3
  },
  "error_code": 0
}
```

### Event names

| Child | Events | `params` |
|---|---|---|
| T100 motion sensor | `motion` | none |
| T110 contact sensor | `open`, `close`, `keepOpen` (still open one minute after `open`) | none |
| T300 water leak sensor | `waterLeak`, `waterDry` | none |
| T310, T315 temperature and humidity sensors | `tooDry` seen; `tooHumid`, `tooHot`, `tooCold` likely (Unconfirmed: a log of a sensor outside its comfort range would confirm the names) | none seen |
| S200B button, S200D remote dimmer | `singleClick`, `doubleClick` (only when the double-click setting of the button is on), `rotation` (S200B and S200D), `lowBattery` | `rotation`: `rotate_deg` (integer, degrees, a multiple of 30, positive clockwise, negative anticlockwise, such as −60, −30, 60 and 90) |
| S210, S220 battery light switches | `singleClick` | `on_off` (boolean, the new state of the switch) |

Unconfirmed: a long press of an S200 is logged as `singleClick` on
release; a log read after a long press would confirm it. An unknown event
name must be ignored (and logged once), never break the read.

The log of an S200B holds `rotation` entries with `params.rotate_deg`,
signed and in steps of 30 degrees (−60, −30, 60 and 90 seen), several of
them stamped in the same second when the dial moves quickly; the local
rules use the same `rotate_deg` in their predicates.

### Reading the log without losing or repeating events

1. Keep, per child, the highest `id` already delivered (the watermark).
2. The first read after a start, a reload or a reconnection only sets the
   watermark: entries already in the log are history, never fired.
3. Each later read asks `{"start_id": 0, "page_size": 10}`. Entries with an
   `id` above the watermark are new; deliver them **oldest first**, then
   raise the watermark to the highest `id` read.
4. When every entry of the page is new, page back with `start_id` set to the
   smallest `id` read, dropping any `id` already seen (the page starts with
   the entry whose `id` is `start_id` itself), until an entry at or below
   the watermark is reached or a cap (for example 50 entries) is hit; log
   that events were lost when the cap is hit.
5. When the newest `id` falls below the watermark and `sum` dropped as well
   (hub reset, child paired again), set the watermark to the newest `id`
   without firing anything.
6. Never fire from a failed or partial read, nor while the child is offline.
   A session lost and renewed must not reset the watermark: the watermark
   belongs to the child, not to the session.
7. Do not synthesise a double click from two single clicks: timestamps have
   a one second resolution and the hub logs `doubleClick` itself when the
   setting is on.

As built, the integration reads the logs only for the children whose event
entity is enabled (see
[hub-children.md](hub-children.md#what-the-integration-does-today)), with a
tracker per child that follows the steps above:

- It asks `{"start_id": 0, "page_size": 10}` (`EVENT_PAGE_SIZE`); a read
  whose parameters are refused (−1008 or −40209, `TapoKasaInvalidParamsError`)
  makes the poller ask every child of that hub for pages of 5 for one hour
  (`_SMALL_PAGE`, `_SMALL_PAGE_PERIOD` in
  `custom_components/tapo_kasa/hub_events.py`), logged once as a warning.
  The first good page of a child only arms its tracker, which keeps the highest `id` seen (the larger of
  `start_id` and the highest `id` of the page).
- Entries above that mark fire once, oldest first, and are never replayed:
  a failed read, such as one that renews the session of the hub, changes
  nothing, and a reload, a newly registered child or a hub that starts
  numbering a log again only arms a new tracker, which fires nothing of the
  history the log already holds. When every entry
  of a page is new, it pages back from the oldest `id` until it reaches the
  mark, an empty page, an entry too old (below) or the bound. A hub that
  answers the same `start_id` again needs at least two pages before the
  tracker trusts it.
- At most 50 entries fire per child and per cycle when the reads go back
  page after page (`EVENT_MAX_ENTRIES`); older new entries are dropped,
  with a warning.
- An entry older than 120 seconds (`EVENT_STALE_SECONDS`) by the hub clock
  is dropped: the hub clock is `timestamp` of `get_device_time` on a smart
  hub and the clock read of a camera hub, and it is read again when a new
  entry looks stale and the clock was read more than a minute ago. Without
  a hub clock, entries fire whatever their age.
- When the newest `id` falls below the mark and the log looks cleared, the
  old mark is kept aside and the tracker arms again, firing nothing.
- A page read while the hub lists the child out of reach is set aside.

The cycle runs every 1 to 5 seconds (`EVENT_MIN_DELAY`, `EVENT_MAX_DELAY`):
about three times the duration of the previous cycle, within these
bounds. All tracked children of a hub share one batched query while the hub
takes batches of relays (see
[The control_child relay](#the-control_child-relay)); when the hub only
takes one relay per child, the logs of children other than buttons are
read every 15 seconds. A camera-hub button whose log stayed empty 10 times
is read every 30 seconds until its log holds an entry. A cycle that fails
as a whole doubles the pause, up to 30 seconds (`EVENT_FAILURE_DELAY`), and
the next cycle that reads a log sets it back; the first failure in a row is
logged at debug level, the second as a warning, and the recovery that
follows a warning at info level. A child that refuses
its read waits 2 seconds before the next, doubling up to 30 seconds.

### Cost and limits

- A trigger log read is one relayed request per child. The hub appears to
  answer it from its own store without waking the child (Unconfirmed: a
  measurement of the battery of a child read every second would confirm
  it), so reading it often costs hub time, not child battery.
- Unconfirmed: polls of the whole hub under about 3 seconds make an H100
  drop requests (children shown unavailable), and about 4 seconds is
  reliable; timing the polls of an H100 with several children would confirm
  both figures.
- Trigger log reads of a few buttons every second or two work on an H100
  when they are serialised with the hub's other reads; a relayed read is
  answered in about 50 to 60 ms when one button is read, and in about
  100 ms (median) when two are.
- Entries age out: they disappear after about 250 days, and new entries
  push the oldest out (a motion sensor triggered every few seconds kept
  ids 1029 to 1904 only). A request for a page of 5000 is answered with
  what the hub still stores. Unconfirmed: some T310 logs only return the
  last 24 hours.
- Unconfirmed: the entries of a turn of an S200D dial only become readable
  when the turn ends, as a burst of steps.
- An S200B paired with an H200 (firmware 1.6.1, button 1.13.0) answers
  `sum` 0 whatever the presses, so that on that combination button events
  are not available locally; T100 and T110 on the same H200 work through
  their state members.
- A camera hub refuses the same request received twice within one second
  (−40109): reads of a log through an H200 or H500 must be at least one
  second apart.

## Local rules and push

The component `localSmart` (version 1 or 2) means the hub runs rules of the
Tapo app ("Smart Actions") locally: a child event can switch another device
without the cloud.

The rules are read and written through the hub method `debug_nbus`, with
`{"obj": "action_manager", "method": <name>, "params": <params>}`:

| `method` | Params | Answer or effect |
|---|---|---|
| `get_local_device_list` | none | `device_list`: the devices the rules can target, each with `device_id` |
| `debug` | `{"method": "rule_content", "index": 0}` | `rule_content_list` (rules) and `sum` |
| `update_rule` | rule in the write format below | Creates or changes a rule; `version` is incremented at each change |
| `delete_rule` | `{"delete_list": [{"id": "<rule id>"}]}` | Deletes rules |

A rule read back holds `id` (text such as `R` followed by 7 hexadecimal
characters), `version`, `condition`, `condition_type`, `enabled`,
`trigger_team_list` (`[{team, team_type, event_list: [{device_id, event_id,
param_list}]}]`, `event_id` being a trigger log event name),
`action_setting_list` (`[{device_id, trigger_time, type, delay_seconds,
future_type, service: {id, params}}]`) and `effective_periods`
(`[{period_type, days_of_week, start_time, end_time, start_type, end_type}]`,
`days_of_week` 127 = every day). The write format of `update_rule` is
camelCase instead:

```json
{
  "smartPk": {"id": "R0000001"},
  "version": 2,
  "enabled": true,
  "effectivePeriod": {"periodType": "ALL_DAY", "daysOfWeek": 127},
  "triggerSetting": {"condition": 0, "things": [
    {"thingName": "0123456789ABCDEF0123456789ABCDEF0123456B", "event": {"name": "rotation", "paramList": [
      {"key": "rotate_deg", "dataType": "INT", "op": "GT", "value": {"data": "0"}}
    ]}}
  ]},
  "actionSetting": {"things": [
    {"thingName": "0123456789ABCDEF0123456789ABCDEF0123456C", "service": {"serviceId": "increaseBrightness", "inputParams": {}}}
  ]}
}
```

Read back, a rotation predicate appears in `param_list` as text such as
`"rotate_deg":  __GT[0]`, and the services as `reverseStatus`,
`increaseBrightness` and `decreaseBrightness`.

**Push to a local peer.** A rule can target a device of the local network
that the hub reaches with KLAP version 2 and the account credentials. A peer
that answers the discovery datagram on UDP 20002 as a Tapo light, announces
itself to the hub on UDP 21112 (an `IPv4:port` address in its discovery
answer is honoured, so its TCP port is free) and accepts `reverse_status`,
`increase_brightness` and `decrease_brightness` (`{"delta": 0..100}`) then
receives a command from the hub at each event of the rule: `reverse_status`
for a click, `increase_brightness` or `decrease_brightness` for a clockwise
or anticlockwise turn, with `delta` = ceil(|degrees| × 100 / 360) (30° → 9,
60° → 17, 90° → 25, 180° → 50, 360° → 100). Each command carries an opaque
action id whose last five characters are those of the rule id, which tells
which rule, and so which button, fired. This is the only known way to get
child events pushed locally. It needs the client to listen on the network
and is undocumented by the vendor. Unconfirmed: the whole mechanism; it is
described for an H100 with firmware 1.7.10 and an S200D with firmware
1.12.0 only, and a capture of such a push would confirm it.

Unconfirmed: Matter is the other route to instant child events: an H100
with Matter firmware bridges contact and motion sensors with immediate
updates, but exposes an S200 as an on/off switch and drops the valve
action and the battery levels.

Status: **Not implemented.** The integration neither reads nor writes
rules, and does not listen for pushes; child events come from the trigger
logs only.

## Firmware of the hub and of its children

| Method | Sent to | Answer |
|---|---|---|
| `get_latest_fw` | hub, or child through `control_child` | `fw_ver` (string, offered version), `fw_size` (integer, bytes; absent or 0 when nothing is offered), `need_to_upgrade` (boolean), `type` (integer: 0 nothing new, 1 or 2 an update exists), `release_date` (string `YYYY-MM-DD` or empty), `release_note` (string, may be long), `hw_id`, `oem_id` (strings, may be empty) |
| `get_fw_download_state` | hub | `status` (integer, below), `download_progress` (integer, percent), `reboot_time` (integer, seconds: 5), `upgrade_time` (integer, seconds: 5), `auto_upgrade` (boolean) |
| `get_fw_download_state` | child | the same members without `auto_upgrade`, plus `cloud_cache_seconds` (integer, 1) |
| `fw_download` | hub or child | Starts the download and installation of the offered firmware; no params. |
| `get_auto_update_info`, `set_auto_update_info` | hub only | See [Hub methods](#hub-methods). Children answer −1001. Unconfirmed: that only the hub updates itself automatically, children having no setting of their own; the integration does not read it from a child. |

Values of `get_fw_download_state.status`:

| `status` | Meaning |
|---|---|
| 0 | Idle, or done. |
| 1, 2 | Downloading; `download_progress` gives the percentage. |
| 3 | Downloaded and held: the device installs it and restarts when it is told to (`fw_download`), or in its update window for an update fetched by the automatic updates, which may be days later; `upgrade_time` and `reboot_time` give the seconds each step takes. For a hub child the hub may still report 3 while the child already runs the new firmware, which comparing `fw_ver` with the version offered tells. Unconfirmed on a hub: an update fetched by the automatic updates stays at 3 until it is installed, for days if need be, while the device answers normally, as seen on a smart plug of the same dialect. |
| 4 | Awaiting transfer: the hub holds the child's image and sends it when the child is next reachable. Seen on a T110 with `download_progress` 30 while an update was pending; a child with a flat battery stays at 4 until it is powered again, then finishes the update on its own. |
| −1001 | Download failed. |
| −1002 | Installation check failed. |
| −1003 | Transfer from the hub to the child failed. |
| −1004 | Battery too low to update. |
| other negative | Failed, with that code. |
| any other value | Unknown: to be treated as such, never as progress. |

`upgrade_time` and `reboot_time` are optional: an H100 that picks up a
pending update of a child (seen with a T100 and a T110) reports it
downloading for a moment without them.

As built, the update entity of the hub or of a child
(`custom_components/tapo_kasa/update.py`) reads status 3 this way:

- a device that runs the version offered is done with the update, whatever
  status the hub still reports for it;
- otherwise the update counts as in progress while an installation started
  from Home Assistant runs, and for `upgrade_time` plus `reboot_time` plus
  one minute (`_HELD_MARGIN`) from when the device is first seen at 3, in
  case something else told it to install the firmware; a time the device
  does not report as a whole number of seconds counts as none, which is
  logged;
- after that time the update is shown available and can be installed from
  Home Assistant, which sends `fw_download`;
- a device no longer at 3 forgets that time.

- `get_latest_fw` asks the vendor cloud; read it rarely (every few hours)
  and never in the fast refresh. Unconfirmed: that it may take about 10
  seconds to answer.
- −1401 means no update information is available (hub offline from the
  cloud); −1402 was also seen. Neither is a failure of the device.
- A parser must not require `auto_upgrade` in the answer of a child.
- Unconfirmed: the Tapo app updates the hub before its children when both
  have an update.
- The device restarts after an installation, so it is unreachable for a
  while and its session is lost; its new `fw_ver` shows once it answers
  again.
- Unconfirmed: how long the transfer of its image takes once a child is
  reachable again; following `get_fw_download_state` of a child during an
  update would show it.

As built (status **Implemented**), the hub and every sub-GHz child that
lists `firmware` get a firmware entity (update platform, device class
firmware, entity category config):

- `get_latest_fw` (`SMART_LATEST_FW`) is read once a day, alone in its
  request and with a time limit of its own, so that it never holds up the
  state poll for long. Its `fw_ver`, cut to 128 characters, is offered
  only when `need_to_upgrade` is true and it is newer than the installed
  version; otherwise the installed version shows. The release
  note of the offer is shown as its release notes.
- `get_fw_download_state` (`SMART_FW_DOWNLOAD`) is read every hour, and at
  every refresh for 30 minutes after an installation starts. Status 1 or 2
  shows as in progress, with the percentage when `download_progress` is
  above 0 and at most 100; 3 shows as installing until `fw_ver` equals the
  version offered; 4 as waiting for the hub to transfer the image; any
  other non-negative value as unknown. −1001, −1002, −1003 and −1004 raise
  the errors `firmware_download_failed`, `firmware_check_failed`,
  `firmware_transfer_failed` and `update_low_battery`, and any other
  negative status `firmware_failed` with its code.
- `get_auto_update_info` (`SMART_AUTO_UPDATE`) is read every hour for the
  hub only, and shown by the **Automatic updates** switch (key
  `auto_update`), which writes `set_auto_update_info` with the whole
  object. Children are not asked: they answer −1001.
- Installing sends `fw_download` and follows the state every 15 seconds,
  keeping the entity available while the device restarts, for at most 30
  minutes. A sleeping child that only gets its image later ends the wait
  without an error. A hub reached directly is read every 5 seconds, so a
  planned refresh usually sees its new firmware first and reloads the
  entry, which removes the entity: the wait then ends successfully, since
  the device was last read with another firmware. An entity removed before
  the device was read with another firmware ends the wait with the error
  `update_install_interrupted`.
- The `update_entity` action asks for the offer at once, ahead of the other
  requests; a check the user asks for fails with its reason, a planned one
  leaves the offer as it was, and a planned check is skipped while the
  entry is due to reload.
- The checks of the devices of one config entry, which share the
  connection of the hub, take turns, planned or asked for: the check for
  updates of Home Assistant asks for the check of the hub and of every
  device paired with it at once, and the hub and the cameras of a camera
  hub plan their daily checks at the same time, while each check goes
  ahead of the other reads and may last as long as a write. Before each
  check, the cycle of the trigger logs and the state poll of the hub that
  wait for the connection go first, so that however many checks wait, the
  states and the events of the devices of the hub are held up by one check
  at most, and a press or an alert is not lost for being read too late
  (`_async_send_check` of `TapoKasaUpdate`, with the lock the entities of
  one entry share, in `custom_components/tapo_kasa/update.py`).
- A refresh of the hub that reports another firmware than the one the setup
  of the entry read reloads the entry, once, outside the setup and the
  unload, which reads the components of the hub again (logged at info
  level: "Reloading <entry title> because its firmware changed from <old>
  to <new>"). A child needs no reload: the hub reads the components of a
  child again once it lists it with another `fw_ver`.

## How child states change

- **Nothing is pushed.** A local client learns about a child only by reading
  the hub. The hub learns about a sensor when the sensor reports: each
  sensor has a `report_interval` (8, 16 or 60 seconds seen) and also reports
  at once on a trigger (motion, contact, leak, press). The values of the
  child list are as old as the last report, whatever the polling rate.
- **One read gives every child.** `get_child_device_list` returns the state
  of every child in pages of 10: a hub with 15 children costs two requests
  per refresh, whatever the number of readings. Relaying `get_device_info`
  to each child instead costs one request per child and brings no fresher
  reading (the list entry is the same object, except for a few valve
  settings, see
  [hub-children.md](hub-children.md#list-entry-and-get_device_info)).
- **Short transitions are lost between reads.** A door opened and closed
  between two reads of the list, or a leak that dried, leaves nothing in the
  state members. The T100 `detected` member stays true for a while after
  the last motion (Unconfirmed: about one minute), so motion is not lost at
  a refresh of a few seconds, but its start time is only as precise as the
  refresh. The
  trigger log keeps these transitions, with their timestamps.
- **Button presses leave no state at all**: only the trigger log has them.
- **Ordering.** Within one child, trigger log ids increase with time.
  Across children, ids cannot be relied on: only the timestamps order
  events of different children, to the second.
- **Reachability changes slowly.** Unconfirmed: a child's `status` becomes
  `offline` only after the hub has missed its reports for a long time, and a
  sensor whose battery was removed stays `online` for hours (an H100 kept a
  T100 without its battery `online` for at least 13 hours, answering reads
  from its stored copy); how soon a hub reports a child offline is not
  measured. A child that is `offline` keeps
  its last values in the list; they must not be shown as current.
- **Settings change rarely.** Components change only with a child firmware
  update; double-click, comfort ranges, valve schedules and the like change
  only when the user edits them in the app.

## Refresh strategy

The hubs are slow, single-threaded servers. The plan below keeps them
responsive while giving prompt events:

| Read | Cadence | Notes |
|---|---|---|
| Hub `get_device_info` and every page of `get_child_device_list` | every 5 to 30 seconds, never under 4 seconds | Siren state, hub identity and the state of every child. Unconfirmed: that under about 3 seconds an H100 starts dropping requests. |
| `get_child_device_component_list` (every page) | at start, whenever the child list shows a `device_id` not known yet, and about hourly | Never in the same batch as the child list. |
| `get_trigger_logs` of buttons (S200B, S200D) and switches (S210, S220) whose events are wanted | every 1 to 5 seconds, one child after the other, on the hub lock | Events of presses and turns. Stop polling a child whose events nobody listens to. |
| `get_trigger_logs` of sensors (T100, T110, T300, T31x) | every 30 to 60 seconds, or only when the list shows a change | Recovers transitions that happened between two reads of the list. |
| `get_alarm_configure`, `get_led_info`, `get_auto_update_info`, `get_connect_cloud_state` | hourly, and after a write | Settings and diagnostics. |
| `get_support_alarm_type_list`, `get_support_child_device_category`, `component_nego` | once per connection | Static. As built, `component_nego` is read at each connection only (setup and reload of the entry, a new firmware of the hub reloading the entry once), the tones daily, and the categories when a pairing starts. |
| `get_latest_fw` of the hub and of each child | every few hours, spread over time | Unconfirmed: each answer may take about 10 seconds. As built, the daily read waits 4 seconds at most, like every read with an interval on the connection of a hub; only the check asked from the update entity waits longer. |
| Settings of children (double click, comfort ranges, valve schedules, temperature correction) | hourly, and after a write | |
| `get_temp_humidity_records`, `get_temperature_records` | on demand only | 96 slots of 15 minutes; no live value needs them. |
| `get_device_usage` of the hub, `get_device_time` of a child | never | Empty, or refused with −1001. |

Rules that go with the plan:

- One request at a time per hub: the hub's own reads, the relays to its
  children and the writes share one lock.
- A read refused with an "unsupported" code (−1002, −1001, −1008, −40106) is
  re-read no sooner than 30 seconds × the number of consecutive refusals,
  and dropped after 10 refusals in a row.
- A time-out or a lost connection must not switch the connection into a
  degraded mode (one method per request, extra pauses) for good: any such
  fallback must expire and be logged.
- After a reboot of the hub (including the nightly one of automatic updates,
  at `get_auto_update_info.time`, 180 minutes after midnight by default),
  keep the children, mark them unavailable, try again. Unconfirmed: that
  child reads may fail for minutes after such a reboot.
- Hub children cost no battery when read from the hub: a battery powered
  child must not slow down the hub refresh.

As built, the integration follows this plan with these values:

| Read | Constant | Cadence |
|---|---|---|
| `get_device_info` of the hub, `get_child_device_list` (every page) | `SMART_INFO`, `SMART_CHILD_DEVICES` | every 5 seconds (`HUB_UPDATE_INTERVAL`) |
| `get_child_device_component_list` | `SMART_CHILD_COMPONENTS` | at the first list, for each new child and for a child whose `fw_ver` changed; a child the list leaves out is asked for again at the next refresh when it is new, otherwise after a hold that grows each time |
| `get_alarm_configure`, `get_led_info`, `get_connect_cloud_state` (hub and each child), `get_device_time`, `get_fw_download_state` (hub and each child), `get_auto_update_info` (hub), `get_device_load_info`, `get_double_click_info` (buttons) | `SMART_ALARM_CONFIG`, `SMART_LED`, `SMART_CLOUD`, `SMART_TIME`, `SMART_FW_DOWNLOAD`, `SMART_AUTO_UPDATE`, `SMART_DEVICE_LOAD`, `SMART_DOUBLE_CLICK` | hourly, each only when its component is listed |
| `get_support_alarm_type_list`, `get_latest_fw` (hub and each child), `get_temperature_correction` (valves) | `SMART_ALARM_TYPES`, `SMART_LATEST_FW`, `SMART_TEMP_CORRECTION` | daily |
| `get_device_usage` (S210, S220), `get_device_info` relayed to a valve with `boost_mode`, `holdon_mode` or `smart_control_schedule` | `SMART_USAGE`, `SMART_CHILD_INFO` | every 10 minutes |
| `get_trigger_logs` | | every 1 to 5 seconds while an event entity listens (see [Reading the log](#reading-the-log-without-losing-or-repeating-events)) |

- A read is sent only while an enabled entity needs it, once its first
  answer is known; the reads that decide which entities exist or what their
  writes carry (siren settings and tones, the hub clock) are sent whatever
  listens. A child sends nothing at the first refresh of its hub, and
  nothing while the hub fails.
- Every request of a hub goes through one gate per connection, served by
  priority: writes first, then the trigger logs, then the state poll, last
  the slow reads. The hourly and daily reads of the hub and of its children
  are slow reads: each device sends its due reads in one query, the reads
  that wait for the vendor cloud (`get_latest_fw`) in a query of their own,
  each query bounded to 4 seconds (`SLOW_READ_TIMEOUT`). The slow reads of
  the devices of one hub take turns, the device served longest ago first; a
  slow read that does not get its turn within 4 seconds is dropped without
  any traffic, and its device comes first at its next refresh. The state
  poll therefore never waits long behind them.
- A read the hub refuses is asked again after 30 seconds times the number
  of refusals in a row; after 10 refusals it waits one hour, then twice as
  long at each further refusal, up to one day.
- A read that failed is attempted once more (after a short pause, or on a
  new session when the session is in doubt). A write is sent again only
  when the hub is known to have run nothing: once after `−40109` (same
  request within one second), and once on a new session when the hub
  turned the session down before running the request (see
  [../protocols/transports.md](../protocols/transports.md#what-a-client-does));
  a write that may have run is never sent again. Every write is followed by a read of the device. A write to a
  child that fails makes the integration read the child again at once, and
  the failure is only raised when the value read does not show what the
  write set: the hub may have applied it anyway.
- A single failed refresh shortly after a successful one keeps the last
  readings; the entities become unavailable from the second.

## Quirks and failure modes

| Situation | What happens | What a client should do |
|---|---|---|
| Busy hub | One request at a time. A batch of the two child lists of a KH100 on firmware 1.8.0 with 15 children went unanswered for about 5.8 seconds. Unconfirmed: refreshes under about 3 seconds make the hub drop requests. | Serialise per hub, keep the two lists in separate requests, keep refreshes at 4 seconds or more. |
| Second local client | Unconfirmed: two clients polling the same hub (for example two home automation systems) lead to HTTP 403 after login and `INTERNAL_QUERY_ERROR` answers, then to replayed events in a client that re-reads the log after a new session. | Tolerate session loss without resetting event watermarks; tell the user when HTTP 403 repeats. |
| Reboot of the hub | Unconfirmed: child list and child reads answer −1001 or `INTERNAL_QUERY_ERROR` for minutes; the list can come back short or empty. | Treat as a failed read: keep children, mark them unavailable. |
| Incomplete list | A client that stopped after the first page saw only 10 children and deleted the others. | Page until `sum`; treat every shorter list as failed (see [Paging](#paging)). |
| Answer without list member | `{"start_index": 0, "sum": 0}` without `child_device_list`, or a component answer without `child_component_list`. | "Nothing learned": keep the known children and their known components. |
| Offline child | `status` `offline`; the list keeps the last values. Unconfirmed: a write is answered only after a long delay. | Children unavailable; refuse writes locally with a clear error. |
| Slow offline detection | Unconfirmed: a sensor without battery stays `online` for hours. | Nothing to do; say so in the documentation of the entities. |
| Repeated request | −40109 when the same request is sent twice within one second (camera hubs; Unconfirmed on an H100 or KH100). | Do not resend a request at once; debounce sliders; space identical reads by at least one second. |
| Firmware drift | After an update, (Unconfirmed) an AES hub answers `1003` to the key exchange, or a KLAP hub answers `handshake1` with an HTML page. | Identify the hub again and use the scheme it now offers. |
| Write through the hub | Unconfirmed: a write can answer −1001 (or fail to decrypt) and still be applied, typically with rapid writes to a valve. | Read the state back before reporting a failure; do not blindly retry non-idempotent writes. |
| Unknown child category or member | New firmware adds categories and may rename members (Unconfirmed: that the `open` member of the T110 was named `is_open` on older firmware). | Parse each child on its own; skip and log unknown categories; accept both names of a renamed member. |
| Bare firmware text | A T310 reported `fw_ver` `1.5.0` without the build part. | Parse the version from the leading `x.y.z`. |
| Unknown valve states | `trv_states` gained values such as `device_error` and `shutdown`; a low battery appears as `low_battery` in the same list. | Map known values, ignore and log unknown ones; never make the valve unavailable because of its state list. |
| Battery members | `at_low_battery` on most sensors, `is_low` on S210 and S220, `battery_percentage` only on T300, T315, KE100, KE110, S210, S220, and missing at times from the list on KH100 1.5.6 for a KE100. | Create a battery entity only for the members the child reports. |
| HTTP 403 on KLAP `handshake1` | "Third-Party Compatibility" off in the Tapo app (H100 1.7.10), or (Unconfirmed) switched off by two-factor authentication. | Translate into a message that names the setting. |
| Old firmware | AES secure passthrough over HTTP before KLAP. | Support both transports, chosen from the discovery answer and kept with the configuration. |
| Matter firmware | `matter` 3 listed. Unconfirmed: a hub also bridged to Matter keeps answering the local API. | Nothing; do not expose `get_matter_setup_info` outside diagnostics, masked. |

## Error codes

Codes specific to hubs and their children; the generic codes are in
[../protocols/requests.md](../protocols/requests.md).

| Code | Where | Meaning |
|---|---|---|
| 0 | anywhere | Success. |
| −1001 | child methods | Unspecific error: method not handled by this child (`get_device_time`, `get_device_usage`, `get_auto_update_info`, `qs_component_nego`; through an H200 also `get_double_click_info`), hub just rebooted, or a rapid write that may still have been applied. A refused child read concerns that read only, never the child or the session. |
| −1002 | hub or child | Unknown method. |
| −1003 | hub or child | JSON not understood (a batch the device could not read). |
| −1008 | hub or child | Invalid parameters: unknown siren tone, and so on; Unconfirmed: a summer mode write of a valve without both `enable` and `mode`. |
| −1301 | relay | Device error that the hub returns for a child or for one of its methods; it concerns that child or method only. Whether another attempt helps is Unconfirmed. |
| −1401 | `get_latest_fw` | No firmware information available (cloud unreachable). |
| −1402 | `get_latest_fw` | Seen; meaning Unconfirmed. |
| −40106 | camera hub | Method not supported: `control_child` sent to an H200 or H500. |
| −40109 | camera hub | The same request was received within one second (H200, H500, and cameras). Unconfirmed on an H100 or KH100. |
| −40203 | pairing | Unconfirmed: the sensor is already bound to a hub. |
| −40210, 40210 | camera hub relay | Protocol format error, with either sign: a smart-format request refused by an H200 or H500 for a child (`err_code` of a `controlChild` element); it concerns that child's method only. |
| −50021 | camera hub relay | The hub does not support this child model (`err_code` of a `controlChild` element). |
| 9999 | hub | Session timed out: log in again. |
| `1003` (positive) | AES key exchange before login; TPAP `discover` | Unconfirmed: the firmware moved away from AES (key exchange) or has no TPAP (`discover`). See [Third-Party Compatibility](#third-party-compatibility). |
| `INTERNAL_QUERY_ERROR` | hub, after a reboot | Known by this name only; its numeric code is Unconfirmed. Transient. |
| HTTP 403 | KLAP `handshake1` or `handshake2` | Local access refused (see [Third-Party Compatibility](#third-party-compatibility)). On a request of an established session, a lost session instead. |
| HTTP 200 with an HTML page | KLAP `handshake1` | Unconfirmed: the firmware no longer speaks KLAP. |

As built, the integration classifies the codes of a hub and of the relays
it carries as follows; a code that concerns one method or one child never
ends the session of the hub:

| Codes | Taken as | Error shown for a user action |
|---|---|---|
| −1002, −1001, −40106, −50021, ±40210 (relay) | The method or the relay is not supported: the read is held back, then given up (see [Refresh strategy](#refresh-strategy)). | `unsupported_setting` |
| −1008, −40209 (and −40210 sent directly) | Invalid parameters. | `invalid_params` |
| −1301, 40108 | The child failed or did not answer in time. | `child_failure` |
| −40109 | Same request within one second: the request is sent again once after a pause. | `method_refused` when it repeats |
| any other code | Refusal of that method only. | `method_refused` (method and code), or `request_refused` (code) when no method is known |
| −1501, 1111, 1100, −1005, −40412, −2203 in the reply to a login, and these codes or 1003 at the top of the answer to a request of a KLAP or TPAP session | Credentials refused: the entry asks for reauthentication, and no login follows on the connection until it is set up again. | `invalid_auth` |
| 1003 in the reply to the AES login, and any of the codes above on the envelope of an AES request | Session lost: the next attempt of a read starts a new key exchange and login, which then tells whether the credentials are refused (see [../protocols/transports.md](../protocols/transports.md#in-the-integration-1)). | — |
| −40404, −2101 | Logins suspended: the repair issue `device_locked` gives the minutes left (30 minutes when the hub does not tell, which is logged as a warning), and no login is sent to the hub before they end, by the entry or by an identification of the same address in the configuration flow. | `login_suspended` |
| HTTP 403 on a KLAP handshake | Third-Party Compatibility off. | `third_party_compatibility` |

The negative values of `get_fw_download_state.status` (−1001 to −1004) are
states of a firmware update, not error codes of the request; see
[Firmware](#firmware-of-the-hub-and-of-its-children).

## Hubs of the camera dialect with smart children

The H200 and H500 speak the camera dialect for themselves (see
[camera-hubs.md](camera-hubs.md)), but the sub-GHz sensors paired with them
are the same smart children as on an H100. What differs for those children:

| Aspect | H100, KH100 | H200, H500 |
|---|---|---|
| Child list | `get_child_device_list` `{"start_index": n}` | `getChildDeviceList` `{"childControl": {"start_index": n}}`; same answer members, 10 per page |
| Component list | `get_child_device_component_list` `{"start_index": n}` | `getChildDeviceComponentList` `{"childControl": {"start_index": n}}` |
| Entries listed | sub-GHz children only | sub-GHz children (`status` `online`/`offline`, no `online` member) and cameras (`category` `camera`, `status` `configured`, availability in `online` true/false) |
| Relay | `control_child` `{"device_id", "requestData": {...}}`, answer under `responseData`, inner batch matched by method | one `controlChild` element `{"childControl": {"device_id", "request_data": {"method", "params"}}}` per method inside the outer `multipleRequest`, answers matched **by position**, each under `result.response_data`; a refusal comes as `result.err_code` instead |
| Inner methods for a sensor | smart names (`get_trigger_logs`, `set_device_info`, ...) | the same smart names |
| Button trigger logs | work | `sum` 0 on H200 1.6.1 with S200B 1.13.0 whatever the presses; `get_double_click_info` and other guesses answered −1001 (the double-press entity of a button only appears once `get_double_click_info` answers) |
| Child count in identity | none | `getDeviceInfo` `child_num`, which disagrees with the list both ways; Unconfirmed: it counts cameras and doorbells only (see [camera-hubs.md](camera-hubs.md#child-list-and-count)). As built, it is used nowhere and never compared with the list |
| Empty answers | a present, empty list with `sum` 0 means no children | a present, empty list with `sum` 0 means no children too; an answer with `start_index` 0 and `sum` 0 and no list member, which every H500 gives whatever is attached and an H200 without children gives on firmware 1.7.5 and 1.7.7, tells nothing of the children (see [camera-hubs.md](camera-hubs.md#answers-without-a-list)) |
| Components of the children | `{"id", "ver_code"}` | `{"id", "ver_code"}` for smart children and `{"name", "version"}` for cameras, mixed in one answer |
| Reads refused by every child | `get_device_time`, `get_device_usage` (except S210 and S220), `get_auto_update_info`, `qs_component_nego` answer −1001 | the same four answer −1001 |
| Connections | | An H200 on firmware 1.7.5 closes its HTTP connection right after each answer, although the answer announces `Connection: keep-alive`; every request of the camera dialect goes on a connection of its own, closed once the answer is read (see [camera-hubs.md](camera-hubs.md#refresh-constraints-of-children)) |

As built, the integration drives the sub-GHz children of an H200 or H500
exactly as those of an H100, through these camera-dialect requests: same
kinds, entities, events, pairing, unpairing and firmware entity (see
[camera-hubs.md](camera-hubs.md)). A camera-hub child the hub lists without
a component entry is adopted with no component (a camera) or asked again
later (a sub-GHz child). Unconfirmed: whether an H200 answers
`get_temp_humidity_records`, `set_device_info`, `set_temperature_unit` and
`get_trigger_logs` with `page_size` for its smart children as an H100 does; a capture on an H200
with sensors would confirm it. Unconfirmed: whether a camera hub that
answers its child list without any list member while devices are attached
still relays to its children by `device_id`; a relayed read sent to such a
hub would confirm it.
As built, a child list answered without its list member adds and removes no
child, and a list present and empty is read in full, whatever `child_num`
says: sub-GHz children an H500 might list are adopted from the first list
read in full that holds them.

## What the integration does today

**Status of the H100 and KH100: Supported**, and of the sub-GHz side of the
H110 (its infrared side is described in [ir-hubs.md](ir-hubs.md)). Each
line below was checked in the code of version 0.0.1.

| Feature | Status | Where | Behaviour |
|---|---|---|---|
| DHCP discovery | Implemented | `custom_components/tapo_kasa/manifest.json`, `dhcp` | Six matchers: host name `h1*` with a MAC address starting `3C52A1`, `9CA2F4` or `186945` (H100, H110), and host name `kh1*` with a MAC address starting `F0A731`, `A842A1` or `0CEF15` (KH100). A hub in another address range is only found by its address. Unconfirmed: the host names these hubs announce; a DHCP capture of each would confirm them. A hub announced over DHCP that suspended its logins, turns local applications away or is not supported ends the flow at once. |
| Identification | Implemented | `custom_components/tapo_kasa/client/probe.py` | AES, KLAP and TPAP, from UDP discovery or over HTTP, before the account is asked and again when the stored scheme fails (see [Third-Party Compatibility](#third-party-compatibility)). |
| AES secure passthrough | Implemented | `custom_components/tapo_kasa/client/aes.py` | RSA-1024 key exchange, `login_device` with `password2`, `?token=` and the `TP_SESSIONID` cookie; `1003` at the key exchange is taken as a move to TPAP (Unconfirmed, see [Third-Party Compatibility](#third-party-compatibility)). |
| KLAP version 2 | Implemented | `custom_components/tapo_kasa/client/klap.py` | HTTP 403 on `handshake1` or `handshake2` is the compatibility refusal; an HTML page on `handshake1` is taken as a move to TPAP (Unconfirmed, see [Third-Party Compatibility](#third-party-compatibility)). |
| TPAP of the smart dialect | Partially implemented | `custom_components/tapo_kasa/client/tpap.py` | `pake` 2 (account password) only, cipher suite 1 and `aes_128_ccm` only; of the password forms of [../protocols/tpap.md](../protocols/tpap.md), the one without `extra_crypt` and `password_shadow` with `passwd_id` 2, 4 and 5 are taken, the others (`passwd_id` 1 and 3, `password_authkey`, `password_sha_with_salt`) are refused as unsupported. |
| Configuration flow | Implemented | `custom_components/tapo_kasa/config_flow.py` | Address, then the account. Errors: `invalid_auth`, `account_locked` (with the minutes left), `third_party_compatibility`, `login_scheme`, `unsupported_device`, `cannot_connect`. When only the HTTP requests identified the hub, the account step does not show the model, which is unknown until the login. |
| Kind | Implemented | `custom_components/tapo_kasa/client/device.py`, `device_kind` | A family ending in `HUB` is `TapoKasaDeviceKind.HUB` in either dialect. |
| Children | Implemented | `custom_components/tapo_kasa/client/device.py`, `async_read_children`; `custom_components/tapo_kasa/coordinator.py` | Paged lists, children added and removed while the entry runs (see [Paging](#paging)); each child is a device of its own, linked to the hub with `via_device`. At most 64 children without a registry entry get one per entry within one day, in the order of the list; the others wait until earlier ones leave that window, which is logged as a warning when the wait starts and at info level when it ends. |
| Availability of children | Implemented | `custom_components/tapo_kasa/client/device.py`, `_reachable` | A boolean `online` member wins; otherwise a child is out of reach when its `status` is `offline`, and an unknown `status` counts as within reach (logged once). Each change is logged at info level. The entities of a child out of reach are unavailable; a child whose hub fails is unavailable too. |
| Siren | Implemented | `custom_components/tapo_kasa/siren.py`, `SMART_SIRENS` | See [Siren](#siren). |
| Status LED | Implemented | `custom_components/tapo_kasa/select.py` | Select `led_mode` (`always`, `never`, `night_mode`); the whole object is read again right before `set_led_info`. |
| Clock | Implemented | `custom_components/tapo_kasa/clock.py`; `custom_components/tapo_kasa/sensor.py`, `CLOCK_OFFSETS` | See [Hub entities](#hub-entities). With the option `time_sync` (off by default), the hub clock is set at setup and every hour with `set_device_time`, sending back `time_diff` and `region` as last read; a failure is logged as a warning, then at debug level while it lasts. Unconfirmed: that a hub applies `set_device_time`. |
| Pairing and unpairing | Implemented | `custom_components/tapo_kasa/button.py`; `custom_components/tapo_kasa/client/device.py` | See [Pairing and unpairing](#pairing-and-unpairing). |
| Events of the children | Implemented | `custom_components/tapo_kasa/hub_events.py`; `custom_components/tapo_kasa/client/triggers.py`; `custom_components/tapo_kasa/event.py` | See [Reading the log](#reading-the-log-without-losing-or-repeating-events). |
| Firmware | Implemented | `custom_components/tapo_kasa/update.py` | See [Firmware](#firmware-of-the-hub-and-of-its-children). |
| Restart | Implemented | `custom_components/tapo_kasa/button.py` | `device_reboot` `{"delay": 1}`, sent once. |
| Repair issues | Implemented | `custom_components/tapo_kasa/issues.py` | `third_party_compatibility`, `login_scheme`, `device_locked` (with the minutes left) and `device_unreachable` (the hub unreachable for two hours, not raised for its children), each with the id `<issue>_<entry id>` and deleted with the entry. |
| Diagnostics | Implemented | `custom_components/tapo_kasa/diagnostics.py` | Per device: identity, components, coordinator state (`online`, `last_update_success`, `last_exception` as a class name, failures, interval), held-back reads (`backoff`, with `retry_in` rounded), the last answers masked; for a hub, the state of the child list, the `skipped` entries (category and model only) and the trigger poller (pause, last cycle, batching); for a child, its list entry masked and whether its log is armed. Masked among others: `device_id`, `parent_device_id`, `original_device_id`, `temp_sensor_device_id`, `eventId`, `mac`, `subg_phyid`, `ssid`, `ip`, `nickname`, `lastOnboardingTimestamp`, `setup_code`, `setup_payload`, the location and the time zone. |
| Rename | Not implemented | | `set_device_info` `{"nickname"}` is not sent. |
| Siren history (`alarm_logs`) | Not implemented | | Its read is not known. |
| Wi-Fi scan, Matter setup codes | Not implemented | | `get_wireless_scan_info` and `get_matter_setup_info` are never sent. |
| Local rules and push | Not implemented | | See [Local rules and push](#local-rules-and-push). |

## How the integration drives a hub

### Device registry

The hub is a device of its own, identified by its config entry (each
child by the entry and its `device_id`, so that two entries never share
a device): MAC connection from `mac`, `model` from `model`, `sw_version`
from `fw_ver`, `hw_version` from `hw_ver`, and its name from the decoded `nickname` (the
model when there is none), cut to 128 characters. A change of name, model or
version while the entry runs updates the registry. Each sub-GHz child is a
device linked to the hub through `via_device`, registered without a MAC
connection: what a child reports as `mac` is no network address. A
registry device that the hub no longer lists is removed after 3 complete
lists without it.

### Hub entities

Every entity of the hub (as built, in the order of the platforms). A
component in brackets must be listed for the entity to exist.

| Key | Platform | Class, unit | Category | Enabled by default | Source | Write |
|---|---|---|---|---|---|---|
| `siren` | siren (tones, volume, duration) | | | yes | `in_alarm`; tones from `get_support_alarm_type_list` [`alarm`] | `play_alarm`, `stop_alarm` (see [Siren](#siren)) |
| `siren_sound` | select, options from `alarm_type_list` | | config | yes | `get_alarm_configure.type` | `set_alarm_configure`, whole object |
| `siren_volume` | select: `mute`, `low`, `normal`, `high` | | config | yes | `get_alarm_configure.volume` | `set_alarm_configure`, whole object |
| `siren_duration` | number, box, 1 to 600 | duration, s | config | yes | `get_alarm_configure.duration` | `set_alarm_configure`, whole object |
| `led_mode` | select: `always`, `never`, `night_mode` | | config | yes | `get_led_info.led_rule` [`led`] | `set_led_info`, whole object |
| `auto_update` | switch | | config | yes | `get_auto_update_info.enable` [`firmware`] | `set_auto_update_info`, whole object |
| `firmware` | update | firmware | config | yes | `get_latest_fw`, `get_fw_download_state` | `fw_download` |
| `restart` | button | restart | config | yes | | `device_reboot` `{"delay": 1}` |
| `pair` | button | | config | yes | [`child_quick_setup`] | pairing sequence |
| `sync_clock` | button | | config | no | [`time`] | `set_device_time` |
| `cloud_connection` | binary sensor | connectivity | diagnostic | yes | `get_connect_cloud_state.status` is 0 [`cloud_connect`] | |
| `overheated` | binary sensor | problem | diagnostic | yes | `overheated` | |
| `signal_level` | sensor | | diagnostic | yes | `signal_level` | |
| `signal_strength` | sensor | signal strength, dBm | diagnostic | no | `rssi` | |
| `ssid` | sensor | | diagnostic | no | `ssid`, decoded from Base64 | |
| `ip_address` | sensor | | diagnostic | no | `ip` | |
| `alarm_source` | sensor | | diagnostic | no | `in_alarm_source` | |
| `memory_usage` | sensor | %, measurement | diagnostic | no | `used_memory` / `total_memory` of `get_device_load_info` [`device_load`] | |
| `clock_offset` | sensor | duration, s, measurement | diagnostic | no | `get_device_time.timestamp` minus the time of Home Assistant, positive when the hub is ahead [`time`] | |

The siren settings entities only exist when the hub answers
`get_alarm_configure`: an H100 on firmware 1.2.3 gets the siren alone (see
[Hubs without the siren reads](#hubs-without-the-siren-reads)), and no
memory usage. The siren tones and the options of `siren_sound` are the
names of `alarm_type_list` in the order the hub gives them; since the hub
sends that list, at most the first 64 names are offered, and any name longer than 255 characters (the longest state Home Assistant keeps) is left out; a list cut either way is logged once at debug level (`_offered` in `custom_components/tapo_kasa/entity.py`). A write of a whole object reads the object again right before
it and sends it back with one member changed; two such writes of the same
object wait for each other, so that neither sets back what the other
changed.

### Options

The option `time_sync` (off by default) sets the hub clock at setup and
every hour (see
[What the integration does today](#what-the-integration-does-today)); the
`sync_clock` button sets it once, whatever the option says.

## Unconfirmed points

- Region codes other than `EU`, `UK` and `AU`.
- Whether an H100 1.7.10 announcing TPAP still accepts KLAP in every case,
  and the details of its TPAP login.
- Setting the clock of the hub with `set_device_time`.
- Whether an H100 1.2.3 answers `get_alarm_configure`,
  `get_support_alarm_type_list` and `get_device_load_info`.
- Values of `in_alarm_source` other than `""` and `ring`.
- The highest siren duration an H100 accepts.
- The read of the component `alarm_logs` (`get_alarm_triggers` and similar
  names are not answered), and of `chime`, `support_presence_sensor`,
  `migrate` and `noc`.
- Meaning of `subg_phyid` and of `cur_load_num`.
- Whether several `control_child` requests can share one outer
  `multipleRequest`.
- Whether `get_trigger_logs` has a largest `page_size`.
- Whether the ids of the trigger log come from one counter shared between
  the children of a hub.
- Whether trigger log reads are answered from the hub's store without waking
  the child.
- The full list of comfort events of the T310 and T315 (`tooHumid`,
  `tooHot`, `tooCold`).
- What a hub answers to `control_child` for an offline child (code or long
  silence only).
- Meaning of −1301 and −1402, and the numeric code of
  `INTERNAL_QUERY_ERROR`.
- How long the transfer of an image to a child takes once the child is
  reachable again.
- Pairing: whether a hub also pairs from the `child_device_list` member of
  the scan answer alone, and the categories and answers of the scan on
  camera hubs.
- The local push through rules on any hub or firmware other than an H100
  1.7.10 with an S200D 1.12.0.
- H200 parity for smart children (`get_temp_humidity_records`,
  `set_device_info`, `set_temperature_unit`, `get_trigger_logs` with
  `page_size`).
- Whether a camera hub that answers its child list without any list still
  relays to its children, and whether an H500 ever lists sub-GHz children
  there.
- The sub-GHz children of the H110 on firmware other than 1.4.4.
- Whether −40109 also exists on the H100 and KH100.
- The DHCP host names of the H100, H110 and KH100 (`h1…`, `kh1…`); the
  address ranges seen are `3C:52:A1`, `9C:A2:F4` and `18:69:45` (H100,
  H110) and `F0:A7:31`, `A8:42:A1` and `0C:EF:15` (KH100), and a hub in
  another range is only found by its address.
- How soon a hub reports a child `offline`, and how long a sensor without
  battery stays `online`.
- Whether `set_device_time` is applied by a hub, and whether `device_reboot`
  relayed to a child restarts it.
- The login identification signs: an HTML page on KLAP `handshake1`, and
  login version 2 for AES over HTTP when discovery does not tell it.
- The TPAP login of an H100 on firmware 1.7.10.
- The polling limits: requests dropped under about 3 seconds.
- The two-factor authentication link with Third-Party Compatibility, and
  the restoring of local access by switching it off and on.
- The order of `set_alarm_configure` followed at once by `play_alarm`.

## Related documents

- [hub-children.md](hub-children.md): every child type, member by member.
- [camera-hubs.md](camera-hubs.md): the H200 and H500 hubs.
- [ir-hubs.md](ir-hubs.md): the H110 IR hub.
- [chimes.md](chimes.md): the chimes of the smart dialect, the other smart
  devices the integration drives.
- [README.md](README.md) and [catalogue.json](catalogue.json): the device
  catalogue.
- [../protocols/discovery.md](../protocols/discovery.md): the discovery
  datagram and its answer.
- [../protocols/transports.md](../protocols/transports.md): KLAP and the AES
  secure passthrough.
- [../protocols/tpap.md](../protocols/tpap.md): the TPAP login.
- [../protocols/requests.md](../protocols/requests.md): dialects, batches,
  the child relay and error codes.
- [../protocols/events.md](../protocols/events.md): events of every device
  family.
- [../reference/smart-components.md](../reference/smart-components.md): the
  components of the smart dialect.
- [../integration/architecture.md](../integration/architecture.md): how the
  integration is organised.
