# Smart hubs

This document describes the hubs that speak the smart dialect and relay for
battery powered sub-GHz children: the Tapo H100 and the Kasa KH100, with
their regional variants. It covers how a client finds and logs into them,
what the hub itself exposes (identity, siren, status LED, clock, firmware,
Wi-Fi, Matter, local rules), how its children are listed, paired, addressed
and refreshed, how events are read back from the trigger logs, the refresh
plan the hubs tolerate, their quirks and failure modes, and what the
integration does with all of this today.

The children themselves (T100, T110, T300, T310, T315, S200B, S200D, S210,
S220, KE100, KE110) are described member by member in
[hub-children.md](hub-children.md). The H200 and H500 hubs share the family
name `SMART.TAPOHUB` with the H100 but speak the camera dialect; they are
described in [camera-hubs.md](camera-hubs.md), and this document only points
out where they differ when a child of the smart dialect is paired with them.
The Tapo H110 IR hub is described in [ir-hubs.md](ir-hubs.md).

**Status: Not supported.** Version 0.0.1 of the integration refuses every hub
of the smart dialect during the configuration flow (see
[What the integration does today](#what-the-integration-does-today)). This
document is written so that support can be implemented from it alone.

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
- [What an implementation needs](#what-an-implementation-needs)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Models

| Model | Brand and app | Family (`device_type`) | Dialect | Region codes seen | Children | Siren | Status |
|---|---|---|---|---|---|---|---|
| H100 | Tapo Smart Hub with chime, Tapo app | `SMART.TAPOHUB` | smart | `EU`, `AU` | sub-GHz sensors, buttons, switches, valves | yes (component `alarm`) | Not supported |
| KH100 | Kasa Smart Hub, sold with the KE100 radiator valve kit; Kasa app | `SMART.KASAHUB` | smart | `EU`, `UK` | same radio and categories as the H100 | yes (component `alarm`) | Not supported |
| H200 | Tapo hub with local storage for battery cameras | `SMART.TAPOHUB` | camera | none in the model name | cameras, doorbells and sub-GHz sensors | yes (`siren` component of the camera dialect) | see [camera-hubs.md](camera-hubs.md) |
| H500 | Tapo "Smart HomeBase" | `SMART.TAPOHUB` | camera | none in the model name | as the H200 | as the H200 | see [camera-hubs.md](camera-hubs.md) |

The H110 IR hub is a separate product line: see [ir-hubs.md](ir-hubs.md).

- The discovery answer carries the sales region in parentheses after the
  model (`H100(EU)`, `H100(AU)`, `KH100(EU)`, `KH100(UK)`); `get_device_info`
  gives the bare model (`H100`, `KH100`) in `model` and the region in `specs`.
  Other region codes are likely to exist (Unconfirmed: a discovery answer of
  an H100 sold outside Europe and Australia would confirm them).
- Hardware revision `hw_ver` is `1.0` on every H100 and KH100 seen.
- Firmware versions seen: H100 1.2.3, 1.5.5, 1.5.10, 1.5.23, 1.6.1, 1.7.10;
  KH100 1.2.3, 1.5.6, 1.5.12, 1.7.5.
- The children of a smart hub use a sub-GHz radio of the hub: their
  categories start with `subg.` and the KH100 1.7.5 reports a short
  `subg_phyid` text. The radio frequency follows the sales region and plays
  no role in the local API.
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
| H100 1.7.10 (newest firmware seen) | `KLAP`, with a TPAP block where announced | KLAP version 2 on port 80; TPAP on port 80 without TLS (`tls` 0) where announced |
| H110 (sensor and IR hub), most firmware | not known (Unconfirmed) | KLAP version 2 on port 80 |
| H110 1.5.4 | not known (Unconfirmed) | TPAP on port 80; its login asks for the account password unchanged (`passwd_id` 4, see [../protocols/tpap.md](../protocols/tpap.md)) |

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
KLAP when the "Third-Party Compatibility" setting of the Tapo app is off,
which also happens when two-factor authentication is switched on for the
account. Switching the setting off and on again in the app restored local
access. A client should translate HTTP 403 on `handshake1` into a message
that names this setting.

On firmware that has TPAP, the setting decides which schemes the hub
accepts. The unauthenticated TPAP request
`{"method":"login","params":{"sub_method":"discover"}}` sent to `/` on port
80 tells them apart (shapes in [../protocols/tpap.md](../protocols/tpap.md)):

| Setting | Discover answer | Schemes the hub accepts |
|---|---|---|
| Off | `result.sub_method` `discover`, a `result.tpap` object (`tls` 0, `port` 80, `pake` [2]) and `result.mac` | TPAP only: KLAP is refused with HTTP 403 on `handshake1` or `handshake2`, and the AES key exchange is refused as well. |
| On | `result.tpap_preferred` false, without a `tpap` object | The scheme the hub announces at discovery (AES or KLAP). A hub that announces AES may still refuse the AES key exchange with `1003`; it then accepts a TPAP login with `tls` 0, port 80 and `pake` [2], although the discover answer did not offer it. |
| Firmware without TPAP | `{"error_code": 1003}` | AES or KLAP, as announced. |

Other signs that the scheme of a hub changed:

- A KLAP `handshake1` answered with status 200 and a body that is not the
  48 bytes of the KLAP answer (an HTML page): the firmware no longer speaks
  KLAP.
- An AES key exchange answered `1003` before any login: the firmware moved to
  TPAP (or to KLAP). After a successful key exchange, `1003` is a refusal of
  the session or of the credentials instead (see
  [../protocols/transports.md](../protocols/transports.md)).
- HTTP 403 on a KLAP request of an established session is a lost session,
  not a compatibility refusal: a new handshake follows.

Unconfirmed: the details of the TPAP login of an H100 on firmware 1.7.10
(the `pake` list and the password form it asks for); its discover answer
and a TPAP login would confirm them.

### Network paths

A hub on another VLAN completed the KLAP handshake and then timed out on
every request, because its answers took another path. Nothing in the
protocol tells this apart from an offline hub.

## Hub identity: get_device_info

`get_device_info` takes no parameters. Every H100 and KH100 answers the
members below (KH100 1.7.5 adds `subg_phyid`).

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
| `has_set_location_info` | boolean | | `true` | Whether the location below was set. |
| `latitude`, `longitude` | integer | degrees × 10 000 | | Location set in the app; sensitive. |
| `in_alarm` | boolean | | `false`, `true` | The siren sounds (see [Siren](#siren)). |
| `in_alarm_source` | string | | `""` when idle; `ring` seen after `play_alarm` | What started the siren. Other values Unconfirmed. |
| `overheated` | boolean | | `false` | Overheating protection. |
| `subg_phyid` | string | short text | | KH100 1.7.5 only; identity of the sub-GHz radio. Meaning Unconfirmed. |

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
| `get_connect_cloud_state` | `cloud_connect` | `status` (integer): 0 connected to the vendor cloud, 1 not connected. |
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
| `set_device_info` | writable members of `get_device_info`, such as `{"nickname": "<Base64 name>"}` | Renames the hub. Unconfirmed: a rename followed by `get_device_info` would confirm it. |
| `set_device_time` | `{"timestamp": <epoch s>, "time_diff": <minutes>, "region": "<IANA zone>"}` (`region` optional) | Sets the clock. To set the time only, send `time_diff` and `region` as last read. Unconfirmed: that a hub applies it; a write followed by `get_device_time` would confirm it. |
| `set_led_info` | the whole object read with `get_led_info`, with `led_rule` changed (`always`, `never` or `night_mode`) | LED rule. Sending only `led_rule` is not known to work; always send the whole object. |
| `set_auto_update_info` | the whole object read with `get_auto_update_info`, with `enable` changed | Automatic updates. |
| `device_reboot` | `{"delay": 1}` | Restarts the hub after the delay in seconds. Every child is unreachable until the hub is back, and child reads may fail for minutes (see [Quirks](#quirks-and-failure-modes)). |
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

- `alarm_duration` absent: the siren plays until `stop_alarm`. `0`: the tone
  plays once. `n`: the siren plays for `n` seconds. Unconfirmed: whether an
  absent duration really means "until stopped" or "the stored duration" on
  every firmware; sending the duration explicitly avoids the question. An
  absent duration combined with a lost `stop_alarm` leaves the siren
  sounding, so a client always sends one.
- `alarm_duration` `0` plays the tone once, as a preview: `in_alarm` does
  not stay true for the length of the tone, and with `alarm_volume` `mute`
  nothing at all can be observed. Unconfirmed: this behaviour is documented
  but no capture of a `play_alarm` with duration 0 is known; a
  `get_device_info` read during such a tone would confirm it.
- `alarm_volume` `mute` sets `in_alarm` true without any sound: a silent
  alarm that rules and the app can still see.
- An unknown tone name is refused with −1008 (invalid parameters).
- A setting written with `set_alarm_configure` just before `play_alarm` may
  not be applied yet when the siren starts. Pass the tone, volume and
  duration in `play_alarm` itself instead of writing them first.
- After `play_alarm`, `in_alarm_source` was seen as `ring`. Other values
  (likely the source of a rule or of a child alarm) are Unconfirmed.

Example (placeholders):

```json
{"method": "play_alarm", "params": {"alarm_type": "Alarm 1", "alarm_volume": "high", "alarm_duration": 30}}
{"error_code": 0}
{"method": "stop_alarm"}
{"error_code": 0}
```

Ranges for a client:

- Duration: 1 to 600 seconds is the range used for the H100 and KH100; the
  hub was seen storing 300. For the H200 a range of 0 to 6000 seconds is
  used. Unconfirmed: the true maximum of the H100; a `set_alarm_configure`
  above 600 would show it.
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
  in the same batch: on a busy hub with many children the batch is slow
  (5.8 s seen for one batch on a KH100 with 15 children) and a time-out of
  the batch loses both.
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
- an error on any page, including −1001 and `INTERNAL_QUERY_ERROR`, which
  hubs answer for minutes after a reboot;
- more pages than the most a hub can need (7 pages for 64 children; a cap
  such as 50 pages also protects against a hub that keeps announcing more).

A child must be removed only when a complete list omits it, ideally on two
consecutive complete reads, or when the user unpairs it. A child missing
from an incomplete read stays, unavailable.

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
| `camera` | `SMART.IPCAMERA`, `SMART.TAPODOORBELL` | battery cameras and doorbells | Camera hubs only: [camera-hubs.md](camera-hubs.md). The H500 names this category `ipcamera` in its list of categories it can pair; whether its child list says `camera` or `ipcamera` is Unconfirmed. |
| `ir.remote` | `SMART.TAPOREMOTE` | IR remotes stored by the H110 | H110 only: [ir-hubs.md](ir-hubs.md); the H110 also lists an internal virtual child for its infrared side |

The family `SMART.KASAENERGY` of the radiator valves names the Kasa brand
even when the valve is paired with a Tapo H100. A child whose category is
unknown must be skipped (and logged once), never allowed to break the hub or
its other children. A `subg.` category the client does not know still
carries the members common to every child, so a
client can show its availability, battery, signal and firmware without
knowing the type.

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
- Requests to several children always travel as separate `control_child`
  requests. Unconfirmed: whether a hub accepts several `control_child`
  entries (or a `control_child` next to its own reads) inside one outer
  `multipleRequest`; a capture of such a batch on an H100 would confirm it.
  Until then, one relay per child and per refresh is the safe form.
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

The hub answers a write to a child whose `status` is `offline` only after a
long delay, which holds the hub lock for that time. A client must refuse such
writes locally, without sending them, and say that the child is offline.
Reads may still be sent; they fail or return the last known state.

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
| 5 | `add_child_device_list` with **the whole answer of step 3** as params | The hub binds the accessories found. Unconfirmed: whether the hub needs the whole answer or only its `child_device_list` member; a pairing captured from the Tapo app would confirm it. |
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

A sensor already bound to another hub is refused with −40203.

### Unpairing

`remove_child_device_list` with `{"child_device_list": [{"device_id": "<child id>"}]}`,
then a full read of the child list. The child then has to be paired again
to be used.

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
them. See [camera-hubs.md](camera-hubs.md).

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
| `page_size` | integer | Most entries returned. Without it the hub returns 5. Unconfirmed: that a hub accepts 10 and the maximum it accepts; a read with `page_size` 10 would confirm the first. A client that asks for 10 should fall back to 5 if the hub answers −1008. |

### Answer

| Member | JSON type | Meaning |
|---|---|---|
| `logs` | list | Entries, **newest first**, with strictly decreasing `id`. |
| `logs[].id` | integer | Sequence number. The hub numbers the entries of all its children from one counter, so ids of one child are increasing but not contiguous (gaps of 2 to 16 between consecutive entries of one sensor are usual). A gap does not mean a lost event. |
| `logs[].eventId` | string | Identifier of the event, UUID-like. Unique per event. |
| `logs[].timestamp` | integer | Epoch seconds (UTC), 1 second resolution. |
| `logs[].event` | string | Event name (table below). |
| `logs[].params` | object | Present for some events only (rotation angle, new switch state). |
| `start_id` | integer | Id of the newest entry returned, 0 when the log is empty. |
| `sum` | integer | Number of entries the hub still stores for this child (older entries are pruned: a T300 showed `start_id` 114 with `sum` 14). |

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
| T110 contact sensor | `open`, `close`, `keepOpen` (still open after about one minute) | none |
| T300 water leak sensor | `waterLeak`, `waterDry` | none |
| T310, T315 temperature and humidity sensors | `tooDry` seen; `tooHumid`, `tooHot`, `tooCold` likely (Unconfirmed: a log of a sensor outside its comfort range would confirm the names) | none seen |
| S200B button, S200D remote dimmer | `singleClick`, `doubleClick` (only when the double-click setting of the button is on), `rotation` (S200D), `lowBattery` | `rotation`: `rotate_deg` (integer, degrees, positive clockwise, negative anticlockwise, multiples of 30 in practice) |
| S210, S220 battery light switches | `singleClick` | `on_off` (boolean, the new state of the switch) |

A long press of an S200 is logged as `singleClick` on release. An unknown
event name must be ignored (and logged once), never break the read.

Unconfirmed: no captured trigger log holds a `rotation` entry; its shape
(`params.rotate_deg`, signed, in steps of 30 degrees) is known from the
local rules, whose predicates use `rotate_deg`, and from documentation. A
log read after a turn of an S200D dial would confirm it.

### Reading the log without losing or repeating events

1. Keep, per child, the highest `id` already delivered (the watermark).
2. The first read after a start, a reload or a reconnection only sets the
   watermark: entries already in the log are history, never fired.
3. Each later read asks `{"start_id": 0, "page_size": 10}`. Entries with an
   `id` above the watermark are new; deliver them **oldest first**, then
   raise the watermark to the highest `id` read.
4. When every entry of the page is new, page back with `start_id` set to the
   smallest `id` read, dropping any `id` already seen (whether `start_id` is
   inclusive is Unconfirmed), until an entry at or below the watermark is
   reached or a cap (for example 50 entries) is hit; log that events were
   lost when the cap is hit.
5. When the newest `id` falls below the watermark and `sum` dropped as well
   (hub reset, child paired again), set the watermark to the newest `id`
   without firing anything.
6. Never fire from a failed or partial read, nor while the child is offline.
   A session lost and renewed must not reset the watermark: the watermark
   belongs to the child, not to the session.
7. Do not synthesise a double click from two single clicks: timestamps have
   a one second resolution and the hub logs `doubleClick` itself when the
   setting is on.

### Cost and limits

- A trigger log read is one relayed request per child. The hub appears to
  answer it from its own store without waking the child (Unconfirmed: a
  measurement of the battery of a child read every second would confirm
  it), so reading it often costs hub time, not child battery.
- Polls of the whole hub under about 3 seconds made an H100 drop requests
  (children reported unavailable); about 4 seconds was reliable. Trigger
  log reads of a few buttons every 1 to 2 seconds work on an H100 when they
  are the only fast traffic and are serialised with the hub's other reads.
- Entries age out: about 250 days, and some T310 logs only return the last
  24 hours. A request for a very large page returned fewer entries than
  `sum`.
- Rotation of an S200D: the entries of a turn may only become readable when
  the turn ends, as a burst of steps.
- An S200B paired with an H200 (firmware 1.6.1, button 1.13.0) answered
  `sum` 0 whatever the presses; on that combination button events are not
  available locally. T100 and T110 on the same H200 work through their
  state members.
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
child events pushed locally. It was verified only on an H100 with firmware
1.7.10 and an S200D with firmware 1.12.0, needs the client to listen on the
network, and is undocumented by the vendor: Unconfirmed on any other hub or
firmware.

Matter is the other route to instant child events: an H100 with Matter
firmware bridges contact and motion sensors with immediate updates, but
exposes an S200 as an on/off switch and drops the valve action and the
battery levels.

## Firmware of the hub and of its children

| Method | Sent to | Answer |
|---|---|---|
| `get_latest_fw` | hub, or child through `control_child` | `fw_ver` (string, offered version), `fw_size` (integer, bytes; absent or 0 when nothing is offered), `need_to_upgrade` (boolean), `type` (integer: 0 nothing new, 1 or 2 an update exists), `release_date` (string `YYYY-MM-DD` or empty), `release_note` (string, may be long), `hw_id`, `oem_id` (strings, may be empty) |
| `get_fw_download_state` | hub | `status` (integer, below), `download_progress` (integer, percent), `reboot_time` (integer, seconds: 5), `upgrade_time` (integer, seconds: 5), `auto_upgrade` (boolean) |
| `get_fw_download_state` | child | the same members without `auto_upgrade`, plus `cloud_cache_seconds` (integer, 1) |
| `fw_download` | hub or child | Starts the download and installation of the offered firmware; no params. |
| `get_auto_update_info`, `set_auto_update_info` | hub only | See [Hub methods](#hub-methods). Children answer −1001: only the hub updates itself automatically. |

Values of `get_fw_download_state.status`:

| `status` | Meaning |
|---|---|
| 0 | Idle, or done. |
| 1, 2 | Downloading; `download_progress` gives the percentage. |
| 3 | Downloaded: the device installs it and restarts next (`upgrade_time` and `reboot_time` give the seconds each step takes). An update fetched by the automatic updates stays at 3 until it is installed. For a hub child, the hub may still report 3 while the child already runs the new firmware: compare `fw_ver` with the version offered. |
| 4 | Awaiting transfer: the hub holds the child's image and sends it when the child is next reachable, so a sleeping child, or one with a flat battery, stays at 4 for hours. Seen on a T110 with `download_progress` 30 while an update was pending. |
| −1001 | Download failed. |
| −1002 | Installation check failed. |
| −1003 | Transfer from the hub to the child failed. |
| −1004 | Battery too low to update. |
| other negative | Failed, with that code. |
| any other value | Unknown: to be treated as such, never as progress. |

`upgrade_time` and `reboot_time` are optional: an H100 that picks up a
pending update of a child (seen with a T100 and a T110) reports it
downloading for a moment without them.

- `get_latest_fw` asks the vendor cloud and may take about 10 seconds; read
  it rarely (every few hours) and never in the fast refresh.
- −1401 means no update information is available (hub offline from the
  cloud); −1402 was also seen. Neither is a failure of the device.
- A parser must not require `auto_upgrade` in the answer of a child.
- The Tapo app updates the hub before its children when both have an update.
- The device restarts after an installation, so it is unreachable for a
  while and its session is lost; its new `fw_ver` shows once it answers
  again.
- Unconfirmed: how long the update of a sleeping child takes once the hub
  holds its image; following `get_fw_download_state` of a child during an
  update would show it.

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
  state members. The T100 `detected` member stays true about one minute
  after the last motion, so motion is not lost at a refresh of a few
  seconds, but its start time is only as precise as the refresh. The
  trigger log keeps these transitions, with their timestamps.
- **Button presses leave no state at all**: only the trigger log has them.
- **Ordering.** Within one child, trigger log ids increase with time. Across
  children, ids come from one counter of the hub, so they also order events
  of different children, to the second of their timestamps.
- **Reachability changes slowly.** A child's `status` becomes `offline` only
  after the hub has missed its reports for a long time: a sensor whose
  battery was removed stayed `online` for hours. A child that is `offline`
  keeps its last values in the list; they must not be shown as current.
- **Settings change rarely.** Components change only with a child firmware
  update; double-click, comfort ranges, valve schedules and the like change
  only when the user edits them in the app.

## Refresh strategy

The hubs are slow, single-threaded servers. The plan below keeps them
responsive while giving prompt events:

| Read | Cadence | Notes |
|---|---|---|
| Hub `get_device_info` and every page of `get_child_device_list` | every 5 to 30 seconds, never under 4 seconds | Siren state, hub identity and the state of every child. Under about 3 seconds an H100 started dropping requests. |
| `get_child_device_component_list` (every page) | at start, whenever the child list shows a `device_id` not known yet, and about hourly | Never in the same batch as the child list. |
| `get_trigger_logs` of buttons (S200B, S200D) and switches (S210, S220) whose events are wanted | every 1 to 5 seconds, one child after the other, on the hub lock | Events of presses and turns. Stop polling a child whose events nobody listens to. |
| `get_trigger_logs` of sensors (T100, T110, T300, T31x) | every 30 to 60 seconds, or only when the list shows a change | Recovers transitions that happened between two reads of the list. |
| `get_alarm_configure`, `get_led_info`, `get_auto_update_info`, `get_connect_cloud_state` | hourly, and after a write | Settings and diagnostics. |
| `get_support_alarm_type_list`, `get_support_child_device_category`, `component_nego` | once per connection | Static. |
| `get_latest_fw` of the hub and of each child | every few hours, spread over time | Each answer may take about 10 seconds. |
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
  child reads may fail for minutes: keep the children, mark them
  unavailable, try again.
- Hub children cost no battery when read from the hub: a battery powered
  child must not slow down the hub refresh.

## Quirks and failure modes

| Situation | What happens | What a client should do |
|---|---|---|
| Busy hub | One request at a time; a batch of the two child lists of a KH100 with 15 children took 5.8 seconds; refreshes under about 3 seconds made the hub drop requests. | Serialise per hub, keep the two lists in separate requests, keep refreshes at 4 seconds or more. |
| Second local client | Two clients polling the same hub (for example two home automation systems) led to HTTP 403 after login and `INTERNAL_QUERY_ERROR` answers, then to replayed events in a client that re-read the log after a new session. | Tolerate session loss without resetting event watermarks; tell the user when HTTP 403 repeats. |
| Reboot of the hub | Child list and child reads answer −1001 or `INTERNAL_QUERY_ERROR` for minutes; the list can come back short or empty. | Treat as a failed read: keep children, mark them unavailable. |
| Incomplete list | A client that stopped after the first page saw only 10 children and deleted the others. | Page until `sum`; treat every shorter list as failed (see [Paging](#paging)). |
| Answer without list member | `{"start_index": 0, "sum": 0}` without `child_device_list`, or a component answer without `child_component_list`. | "Nothing learned": keep the known children and their known components. |
| Offline child | `status` `offline`; a write is answered only after a long delay; the list keeps the last values. | Children unavailable; refuse writes locally with a clear error. |
| Slow offline detection | A sensor without battery stayed `online` for hours. | Nothing to do; say so in the documentation of the entities. |
| Repeated request | −40109 when the same request is sent twice within one second (camera hubs; Unconfirmed on an H100 or KH100). | Do not resend a request at once; debounce sliders; space identical reads by at least one second. |
| Firmware drift | After an update, an AES hub answers `1003` to the key exchange, or a KLAP hub answers `handshake1` with an HTML page. | Identify the hub again and use the scheme it now offers. |
| Write through the hub | A write can answer −1001 (or fail to decrypt) and still be applied, typically with rapid writes to a valve. | Read the state back before reporting a failure; do not blindly retry non-idempotent writes. |
| Unknown child category or member | New firmware adds categories and renames members (T110 `is_open` became `open`). | Parse each child on its own; skip and log unknown categories; accept both names of a renamed member. |
| Bare firmware text | A T310 reported `fw_ver` `1.5.0` without the build part. | Parse the version from the leading `x.y.z`. |
| Unknown valve states | `trv_states` gained values such as `device_error` and `shutdown`; a low battery appears as `low_battery` in the same list. | Map known values, ignore and log unknown ones; never make the valve unavailable because of its state list. |
| Battery members | `at_low_battery` on most sensors, `is_low` on S210 and S220, `battery_percentage` only on T300, T315, KE100, KE110, S210, S220, and missing at times from the list on KH100 1.5.6 for a KE100. | Create a battery entity only for the members the child reports. |
| HTTP 403 on KLAP `handshake1` | "Third-Party Compatibility" off in the Tapo app (H100 1.7.10), or switched off by two-factor authentication. | Translate into a message that names the setting. |
| Old firmware | AES secure passthrough over HTTP before KLAP. | Support both transports, chosen from the discovery answer and kept with the configuration. |
| Matter firmware | `matter` 3 listed; a hub also bridged to Matter keeps answering the local API. | Nothing; do not expose `get_matter_setup_info` outside diagnostics, masked. |

## Error codes

Codes specific to hubs and their children; the generic codes are in
[../protocols/requests.md](../protocols/requests.md).

| Code | Where | Meaning |
|---|---|---|
| 0 | anywhere | Success. |
| −1001 | child methods | Unspecific error: method not handled by this child (`get_device_time`, `get_device_usage`, `get_auto_update_info`, `qs_component_nego`; through an H200 also `get_double_click_info`), hub just rebooted, or a rapid write that may still have been applied. A refused child read concerns that read only, never the child or the session. |
| −1002 | hub or child | Unknown method. |
| −1003 | hub or child | JSON not understood (a batch the device could not read). |
| −1008 | hub or child | Invalid parameters: unknown siren tone, a summer mode write of a valve without both `enable` and `mode`, and so on. |
| −1301 | relay | Device error that the hub returns for a child or for one of its methods; it concerns that child or method only. Whether another attempt helps is Unconfirmed. |
| −1401 | `get_latest_fw` | No firmware information available (cloud unreachable). |
| −1402 | `get_latest_fw` | Seen; meaning Unconfirmed. |
| −40106 | camera hub | Method not supported: `control_child` sent to an H200 or H500. |
| −40109 | camera hub | The same request was received within one second (H200, H500, and cameras). Unconfirmed on an H100 or KH100. |
| −40203 | pairing | The sensor is already bound to a hub. |
| −40210, 40210 | camera hub relay | Protocol format error, with either sign: a smart-format request refused by an H200 or H500 for a child (`err_code` of a `controlChild` element); it concerns that child's method only. |
| −50021 | camera hub relay | The hub does not support this child model (`err_code` of a `controlChild` element). |
| 9999 | hub | Session timed out: log in again. |
| `1003` (positive) | AES key exchange before login; TPAP `discover` | The firmware moved away from AES (key exchange) or has no TPAP (`discover`). See [Third-Party Compatibility](#third-party-compatibility). |
| `INTERNAL_QUERY_ERROR` | hub, after a reboot | Known by this name only; its numeric code is Unconfirmed. Transient. |
| HTTP 403 | KLAP `handshake1` or `handshake2` | Local access refused (see [Third-Party Compatibility](#third-party-compatibility)). On a request of an established session, a lost session instead. |
| HTTP 200 with an HTML page | KLAP `handshake1` | The firmware no longer speaks KLAP. |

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
| Button trigger logs | work | `sum` 0 on H200 1.6.1 with S200B 1.13.0; `get_double_click_info` and other guesses answered −1001 |
| Child count in identity | none | `getDeviceInfo` `child_num` counts cameras only and may disagree with the list |
| Empty answers | a present, empty list with `sum` 0 means no children | an H500 answered both child lists with `start_index` 0 and `sum` 0, without the list member (EU firmware 1.3.20) or with an empty list (US firmware 1.3.18), while its `child_num` was 2 and 6: on a camera hub neither shape proves that the hub has no children |
| Components of the children | `{"id", "ver_code"}` | `{"id", "ver_code"}` for smart children and `{"name", "version"}` for cameras, mixed in one answer |
| Reads refused by every child | `get_device_time`, `get_device_usage` (except S210 and S220), `get_auto_update_info`, `qs_component_nego` answer −1001 | the same four answer −1001 |
| Connections | | Unconfirmed: an H200 on firmware 1.7.5 closes idle HTTP keep-alive connections from its side; see [camera-hubs.md](camera-hubs.md) |

Unconfirmed: whether an H200 answers `get_temp_humidity_records`,
`set_device_info`, `set_temperature_unit` and `get_trigger_logs` with
`page_size` for its smart children as an H100 does; a capture on an H200
with sensors would confirm it. Unconfirmed: whether a camera hub that
answers an empty child list while `child_num` is not 0 still relays to its
children by `device_id`; a relayed read sent to such a hub would confirm it.

## What the integration does today

**Status of the H100 and KH100: Not supported.** Each step below was checked
in the code of version 0.0.1.

| Step | Where | Behaviour with an H100 or KH100 |
|---|---|---|
| DHCP discovery | `custom_components/tapo_kasa/manifest.json`, `dhcp` | The host name matchers cover `c…`, `d…`, `tc…` and `h2…` to `h9…` names (and registered devices); a host name starting with `h1` or `kh1` is not matched. |
| Identification | `custom_components/tapo_kasa/client/probe.py`, `_identify` | A smart-dialect family is accepted only with the scheme `KLAP` (`_SCHEME_KLAP`) or a camera scheme over HTTPS (`_CAMERA_SCHEMES`). An AES hub (`is_support_https` false, `encrypt_type` `AES`) raises `TapoKasaUnsupportedError` with the scheme `aes`; a hub announcing `TPAP` without HTTPS is refused the same way. A KLAP hub is identified as `TapoKasaDialect.SMART` with `TapoKasaEncryption.KLAP`. |
| Kind | `custom_components/tapo_kasa/client/device.py`, `device_kind` | In `TapoKasaDialect.SMART` only a family containing `CHIME` is accepted; `SMART.TAPOHUB` and `SMART.KASAHUB` raise `TapoKasaUnsupportedError`. In the camera dialect a family ending in `HUB` is `TapoKasaDeviceKind.HUB`: that kind is the H200 and H500 only. |
| Configuration flow | `custom_components/tapo_kasa/config_flow.py` | The identification step calls `device_kind` on the family discovery revealed and shows the form error `unsupported_device` ("The device or its login scheme is not supported"). A hub reached only over HTTP (no discovery answer) gets the same error at login, when `_info` calls `device_kind` on `get_device_info.type`. |
| Transports | `custom_components/tapo_kasa/client/models.py`, `TapoKasaEncryption` | `PASSTHROUGH` (camera login over HTTPS, `custom_components/tapo_kasa/client/passthrough.py`), `TPAP` (`custom_components/tapo_kasa/client/tpap.py`) and `KLAP` (`custom_components/tapo_kasa/client/klap.py`). There is no transport for the AES secure passthrough over HTTP with `handshake` and `login_device`. |
| KLAP refusals | `custom_components/tapo_kasa/client/klap.py`, `TapoKasaKlapTransport._async_handshake`, `_KlapSession.open` | Any status other than 200 on `handshake1` or `handshake2`, and a first answer that is not 48 bytes long, raise `TapoKasaResponseError`: HTTP 403 of a hub whose Third-Party Compatibility is off and the HTML page of a firmware that left KLAP are not told apart, and no message names the setting (the setup texts of `custom_components/tapo_kasa/strings.json` mention it for cameras, doorbells and hubs). HTTP 403 on a request of an established session raises `TapoKasaRetryableError` and opens a new session. |
| TPAP on plain HTTP | `custom_components/tapo_kasa/client/tpap.py`, `TapoKasaTpapTransport`; `custom_components/tapo_kasa/client/probe.py`, `_identify` | The TPAP transport is only used for the camera dialect: a smart family announcing TPAP is refused at identification, and the `discover` answers of smart devices (`tpap` offer, `tpap_preferred`, `1003`) are not used. |
| Request rules | `custom_components/tapo_kasa/client/protocol.py`, `_RULES[TapoKasaDialect.SMART]` | Ready but never exercised against a hub: batches of at most 5 methods (`batch_size`), a single method sent alone (`batch_single` false), fallback to one method per request when batches are refused (`batch_fallback`), relay `_smart_relay` (`control_child` with `requestData`, answer under `responseData`, stamped with `request_time_milis` and `terminal_uuid`), paging `_smart_page` (`start_index` at the top of the params). |
| Paging | `custom_components/tapo_kasa/client/protocol.py`, `TapoKasaProtocol.async_list`, `_async_pages`, `_MAX_PAGES` (50) | Pages until `sum` is reached, but returns the entries read so far, as a success, when a page is empty, when `sum` is missing, when a page starts elsewhere than asked and when the page cap is hit. Trigger logs (paged by `start_id`, newest first) are not handled. |
| Child lists | `custom_components/tapo_kasa/client/catalog.py`, `CHILD_DEVICES`, `CHILD_COMPONENTS`; `custom_components/tapo_kasa/client/device.py`, `_async_child_lists`, `_async_whole_list`, `_camera_children` | Only the camera-dialect reads (`getChildDeviceList` and `getChildDeviceComponentList` with `childControl`, gated on the component `childControl`). `_camera_children` keeps only entries whose `category` is `camera`: smart children of an H200 are ignored. |
| Components of children | `custom_components/tapo_kasa/client/device.py`, `_components` | Reads `{"name", "version"}` entries only; the smart form `{"id", "ver_code"}` gives no component. |
| Availability of children | `custom_components/tapo_kasa/client/device.py`, `TapoKasaDevice.async_refresh`, `async_connect`; `custom_components/tapo_kasa/client/errors.py`, `TapoKasaChildOfflineError` | A child is online when its entry has no `online` member set to false. Smart children report `status` instead, so they would always look online. Writes to an offline child are refused locally with `TapoKasaChildOfflineError` (`TapoKasaDevice._async_send`). |
| Child set | `custom_components/tapo_kasa/client/device.py`, `TapoKasaDevice`; `custom_components/tapo_kasa/coordinator.py`, `async_schedule_reload`; `custom_components/tapo_kasa/client/catalog.py`, `child_ids` | Children are fixed when the hub is connected; a change of the listed cameras reloads the entry ("its paired cameras changed"). |
| Siren | `custom_components/tapo_kasa/client/catalog.py`, `HUB_SIREN_STATUS`, `HUB_SIREN_CONFIG`, `HUB_SIREN_TYPES`; `custom_components/tapo_kasa/siren.py`, `SIRENS` | Camera-dialect hub siren only (`getSirenStatus`, `getSirenConfig`, `getSirenTypeList`, `setSirenStatus` under `siren`). No read or write of the `alarm` component (`get_alarm_configure`, `play_alarm`, `stop_alarm`). |
| Refresh | `custom_components/tapo_kasa/const.py`, `UPDATE_INTERVAL` (30 s), `BATTERY_UPDATE_INTERVAL` (600 s) | Not applied to smart hubs, which never get that far. |
| Platforms | `custom_components/tapo_kasa/__init__.py`, `_PLATFORMS` | Binary sensor, button, camera, event, light, media player, number, select, sensor, siren, switch, update. No climate platform (needed for the KE100 and KE110). |
| Diagnostics | `custom_components/tapo_kasa/diagnostics.py`, `TO_REDACT`, `_mask_address_names` | Masks among others `device_id`, `parent_device_id`, `mac`, `hw_id`, `fw_id`, `oem_id`, `nickname`, `name`, `latitude`, `longitude`, `ssid`, `bssid`, `ip`, `region`, `time_diff`, `setup_code` and `setup_payload`. Not masked yet: `original_device_id` (S210, S220), `temp_sensor_device_id` (KE100), `location` (room name of a valve), `lastOnboardingTimestamp` and `eventId`. |

Every feature of this document is **Not implemented**.

## What an implementation needs

### Client

1. A transport for the AES secure passthrough over HTTP (RSA-1024
   `handshake`, `login_device` with `password2` for `lv` 2, `?token=` and the
   `TP_SESSIONID` cookie), a new `TapoKasaEncryption` member, and its
   selection in `custom_components/tapo_kasa/client/probe.py`, `_identify`, for a smart family with
   `encrypt_type` `AES` and no HTTPS. TPAP on plain HTTP for hubs that
   announce it.
2. `device_kind` returning `TapoKasaDeviceKind.HUB` for a smart family
   containing `HUB`, and kinds (or categories) for the children (see
   [hub-children.md](hub-children.md#what-an-implementation-needs)).
3. Smart-dialect catalogue reads for the hub (`get_device_info`,
   `get_child_device_list`, `get_child_device_component_list`,
   `get_alarm_configure`, `get_support_alarm_type_list`, `get_led_info`,
   `get_auto_update_info`, `get_connect_cloud_state`, `get_latest_fw`,
   `get_fw_download_state`, `get_support_child_device_category`), each gated
   on its component, with the cadences of [Refresh strategy](#refresh-strategy).
4. `_components` reading both `{"name", "version"}` and `{"id", "ver_code"}`.
5. Child lists split by `category`: `subg.*` to the smart-child path,
   `camera` to the camera path (H200), anything else skipped and logged once.
6. Availability from `status` for smart children and from `online` for
   cameras.
7. Paging that fails on any incomplete read (see [Paging](#paging)), and a
   child set that changes only on complete reads (two in a row before a
   removal), with new children added without losing the others.
8. A relay to smart children of camera hubs: one `controlChild` element per
   method, matched by position, `err_code` read as the error.
9. A trigger log reader per child (watermark, oldest first, paging back on
   `start_id`), on its own cadence, serialised on the hub lock.
10. Masking of `original_device_id`, `temp_sensor_device_id`, `location`,
    `lastOnboardingTimestamp` and `eventId` in diagnostics.
11. DHCP matchers for the host names of the H100 and KH100 (Unconfirmed: the
    host names they use; a DHCP capture would confirm them).
12. A new identification when the stored scheme stops answering (AES key
    exchange answered `1003`, KLAP `handshake1` answered by an HTML page),
    and a message naming Third-Party Compatibility on HTTP 403 at a KLAP
    handshake (see [Third-Party Compatibility](#third-party-compatibility)).
13. `play_alarm` always sent with an explicit `alarm_duration`, and the tone
    checked against `alarm_type_list` before sending.
14. Firmware progress read with the table of
    [Firmware](#firmware-of-the-hub-and-of-its-children): status 4 is a wait
    for the child, not progress, and status 3 with the offered `fw_ver`
    already running is done.

### Hub entities

All **Not implemented**. Translation keys marked "existing" are already in
`custom_components/tapo_kasa/strings.json` for cameras and can be reused.

| Entity | Platform | Source | Write | Translation key |
|---|---|---|---|---|
| Siren with tones, volume and duration | siren | `in_alarm`; tones from `get_support_alarm_type_list` | `play_alarm` with `alarm_type`, `alarm_volume`, `alarm_duration`; `stop_alarm` | `siren` (existing) |
| Default siren tone | select | `get_alarm_configure.type` | `set_alarm_configure` (whole object) | `siren_sound` (existing) |
| Default siren volume | select (`mute`, `low`, `normal`, `high`) | `get_alarm_configure.volume` | `set_alarm_configure` | new key, with state translations |
| Default siren duration | number, seconds, 1 to 600 | `get_alarm_configure.duration` | `set_alarm_configure` | `siren_duration` (existing) |
| Siren source | sensor, diagnostic | `in_alarm_source` | | new key |
| Status LED | switch (`always` / `never`), or select with `night_mode` | `get_led_info.led_rule` | `set_led_info` (whole object) | `led` (existing) |
| Automatic updates | switch, configuration | `get_auto_update_info.enable` | `set_auto_update_info` (whole object) | `auto_update` (existing) |
| Firmware | update, with progress | `get_latest_fw`, `get_fw_download_state` | `fw_download` | device class |
| Restart | button, diagnostic | | `device_reboot` `{"delay": 1}` | device class |
| Pair new device | button, configuration | | pairing sequence | new key |
| Cloud connection | binary sensor, connectivity, diagnostic | `get_connect_cloud_state.status` | | new key |
| Overheated | binary sensor, problem, diagnostic | `overheated` | | new key |
| Signal level | sensor, diagnostic | `signal_level` | | `signal_level` (existing) |
| Wi-Fi signal | sensor, dBm, diagnostic, disabled by default | `rssi` | | device class |
| Wi-Fi network | sensor, diagnostic, disabled by default | `ssid` (Base64) | | `ssid` (existing) |

Device registry entry of the hub: identifier from `device_id`, MAC
connection from `mac`, `model` from `model`, `sw_version` from `fw_ver`,
`hw_version` from `hw_ver`, name from `nickname` (decoded from Base64).
Children are linked to it through `via_device` (as `custom_components/tapo_kasa/coordinator.py` already does for the cameras of an H200, with `via_device_id`).

## Unconfirmed points

- Region codes other than `EU`, `UK` and `AU`.
- Whether an H100 1.7.10 announcing TPAP still accepts KLAP in every case,
  and the details of its TPAP login.
- Renaming the hub with `set_device_info` `{"nickname"}`, and setting its
  clock with `set_device_time`.
- `play_alarm` without `alarm_duration`: until stopped, or the stored
  duration; `play_alarm` with `alarm_duration` 0 (the tone played once).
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
- Whether `get_trigger_logs` accepts a `page_size` of 10, its maximum, and
  whether `start_id` is inclusive when paging back.
- The shape of a `rotation` entry in a captured trigger log.
- Whether trigger log reads are answered from the hub's store without waking
  the child.
- The full list of comfort events of the T310 and T315 (`tooHumid`,
  `tooHot`, `tooCold`).
- What a hub answers to `control_child` for an offline child (code or long
  silence only).
- Meaning of −1301 and −1402, and the numeric code of
  `INTERNAL_QUERY_ERROR`.
- How long a child stays at download `status` 4 once the hub holds its
  image.
- Pairing: whether `add_child_device_list` needs the whole scan answer or
  its list only, and the categories and answers of the scan on camera hubs.
- The local push through rules on any hub or firmware other than an H100
  1.7.10 with an S200D 1.12.0.
- H200 parity for smart children (`get_temp_humidity_records`,
  `set_device_info`, `set_temperature_unit`, `get_trigger_logs` with
  `page_size`).
- Whether a camera hub that answers an empty child list while `child_num`
  is not 0 still relays to its children, and the child list shapes of H500
  firmware other than 1.3.18 and 1.3.20.
- The sub-GHz children of the H110 on every firmware.
- Whether −40109 also exists on the H100 and KH100.
- The DHCP host names of the H100 and KH100.

## Related documents

- [hub-children.md](hub-children.md): every child type, member by member.
- [camera-hubs.md](camera-hubs.md): the H200 and H500 hubs.
- [ir-hubs.md](ir-hubs.md): the H110 IR hub.
- [chimes.md](chimes.md): the chimes of the smart dialect, the only smart
  devices the integration drives today.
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
