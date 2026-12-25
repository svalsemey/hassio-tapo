# Plugs, power strips, wall switches, dimmers and fan controls

This document describes the mains-powered Tapo and Kasa devices that switch a
load: smart plugs (P100, P105, P110, P110M, P115, P116M, P125, P125M, P410M,
TP10, TP15, EP25, KP125M and the first-generation Kasa plugs EP10, HS100, HS103,
HS105, HS110, KP100, KP105, KP115, KP125, KP401), power strips and their
sockets (P210M, P300, P304, P304M, P306, P316, P316M, TP25, EP40M and the
first-generation EP40, HS107, HS300, KP200, KP303, KP400), in-wall switches
(S500, S505, TS15, HS200, KS205 and the first-generation HS200, HS210, KS200,
KS200M), dimmers (S500D, S505D, S515D, P135, HS220, KS225 and the
first-generation HS220, KS220, KS220M, KS230, KP405, ES20M) and the KS240 fan
and light control.

For each type it gives the models, how they are found and reached, the
requests of the two dialects they speak (the smart dialect of the current
Tapo and Kasa lines, and the legacy IOT dialect of the first-generation Kasa
line), every member those requests answer with its JSON type, unit, range and
enumeration, how parents relay for their sockets and children, the refresh
cost, the quirks seen across firmware, and the entities a Home Assistant
implementation would create.

The battery-free S210 and S220 wall switches are children of a sub-GHz hub
and are described in [hub-children.md](hub-children.md); their hub is in
[hubs.md](hubs.md). Bulbs, light strips, the P306 lamp socket seen as a bulb
and the dimmer outputs seen as lights are described from the lighting side in
[lighting.md](lighting.md).

**Status: Not supported.** Version 0.0.1 of the integration refuses every
device of this document that is reached directly, during the configuration
flow (see [What the integration does today](#what-the-integration-does-today)).
No feature listed here is implemented: every feature status below is "Not
implemented" unless stated otherwise. The S210 and S220, paired with a hub,
are Supported through it (see [hub-children.md](hub-children.md)). This document is written so that
support can be implemented from it alone.

## Contents

- [Models](#models)
- [Identification and transport](#identification-and-transport)
- [Smart dialect: requests every device answers](#smart-dialect-requests-every-device-answers)
- [Components](#components)
- [On and off](#on-and-off)
- [Energy and power monitoring](#energy-and-power-monitoring)
- [Protections](#protections)
- [Auto-off](#auto-off)
- [Countdown](#countdown)
- [Schedules and next event](#schedules-and-next-event)
- [Away mode](#away-mode)
- [Status LED](#status-led)
- [Power-on state after an outage](#power-on-state-after-an-outage)
- [Child protection](#child-protection)
- [Firmware, Wi-Fi, cloud, Matter and HomeKit](#firmware-wi-fi-cloud-matter-and-homekit)
- [Power strips and their sockets](#power-strips-and-their-sockets)
- [Wall switches](#wall-switches)
- [Dimmers](#dimmers)
- [KS240 fan and light control](#ks240-fan-and-light-control)
- [Legacy IOT dialect](#legacy-iot-dialect)
- [Refresh plan and cost](#refresh-plan-and-cost)
- [Quirks and firmware differences](#quirks-and-firmware-differences)
- [Error codes](#error-codes)
- [What the integration does today](#what-the-integration-does-today)
- [Home Assistant entities an implementation would expose](#home-assistant-entities-an-implementation-would-expose)
- [Implementation checklist](#implementation-checklist)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Models

Conventions of the tables:

- *Family* is the `device_type` of the discovery answer and the `type` of
  `get_device_info` (smart dialect), or the `mic_type`/`type` of
  `get_sysinfo` (IOT dialect).
- *Transports* lists what each observed firmware announced; the transports
  themselves are described in [../protocols/transports.md](../protocols/transports.md)
  and [../protocols/tpap.md](../protocols/tpap.md). `AES` is the RSA and
  AES-128-CBC `securePassthrough` exchange over plain HTTP, `KLAP` is KLAP
  version 2 unless marked v1, `TPAP` is the SPAKE2+ login over plain HTTP on
  port 80, `XOR` is the obfuscated TCP channel on port 9999.
- A region in parentheses after the model (`P110(EU)`) is part of the model
  string the device announces.
- *Status* is the status of the integration, version 0.0.1.

### Smart dialect: plugs

| Model | Brand, app | Family | Region and hardware seen | Energy | Matter | Transports (firmware) | Status |
|---|---|---|---|---|---|---|---|
| P100 | Tapo, Tapo app | `SMART.TAPOPLUG` | US, hw 1.0.0; UK, hw 2.0 | no | no | US: AES without `lv` (1.1.3); AES lv 2 (1.3.7); KLAP (1.4.0). UK hw 2.0: TPAP, with the compatibility mode on, and 5000 iterations (1.4.0) | Not supported |
| P105 | Tapo | `SMART.TAPOPLUG` | US, hw 1.0 | no | no | KLAP (1.2.5) | Not supported |
| P110 | Tapo | `SMART.TAPOPLUG` | AU, EU, UK, hw 1.0 | yes | no | EU: AES without `lv` (1.0.7), AES (1.2.3), TPAP (1.4.0); UK: KLAP (1.3.0, and 1.3.1 in setup mode), TPAP (1.4.0), KLAP with `tpap_preferred: false` or TPAP (1.4.8), TPAP with `pake` [0] in setup mode (1.4.8); AU: KLAP (1.3.1) | Not supported |
| P110M | Tapo | `SMART.TAPOPLUG` | AU, EU, FR, US, hw 1.0 | yes | yes | AU, EU: KLAP (1.2.3); FR: TPAP with `pake` [2, 5] and `dac` 1 (1.4.1); US: TPAP with `dac` 1 (1.4.4) | Not supported |
| P115 | Tapo | `SMART.TAPOPLUG` | EU, US, hw 1.0 | yes | no | EU: AES (1.2.3); US: KLAP (1.1.3) | Not supported |
| P116M | Tapo | `SMART.TAPOPLUG` | IN, hw 1.0 | yes, with `realtime_emeter` and `energy_unit` | yes | KLAP (1.4.4) | Not supported |
| P125 | Tapo | `SMART.TAPOPLUG` | none observed | no | no | KLAP expected; no answer observed | Not supported |
| P125M | Tapo | `SMART.TAPOPLUG` | US, hw 1.0 | no | yes | KLAP (1.1.0); KLAP with `tpap_preferred: false` (1.4.4) | Not supported |
| P410M | Tapo | `SMART.TAPOPLUG` | EU, hw 1.0 | yes, `energy_monitoring` version 3 with `energy_unit`; signed power | yes | KLAP with `tpap_preferred: false` (1.4.4) | Not supported |
| TP10 | Tapo | `SMART.TAPOPLUG` | IT, hw 1.0 | no | no | KLAP (1.2.5) | Not supported |
| TP15 | Tapo | `SMART.TAPOPLUG` | US, hw 1.0 | no | yes | AES (1.0.3) | Not supported |
| EP25 (hw 2.6) | Kasa, Kasa app | `SMART.KASAPLUG` | US, hw 2.6 | yes, with `realtime_emeter` and `energy_unit` | no (HomeKit instead) | AES (1.0.1, 1.0.2); KLAP (1.0.3); TPAP (1.4.1) | Not supported |
| KP125M | Kasa | `SMART.KASAPLUG` | US, hw 1.0 | yes, with `energy_unit` | yes | AES (1.1.3); KLAP (1.2.3); TPAP (1.4.1) | Not supported |

The P135 plug-in dimmer has the family `SMART.TAPOPLUG` but behaves as a
dimmer; it is listed with the dimmers.

### Smart dialect: power strips

| Model | Brand | Family of the strip and of its sockets | Sockets | Energy per socket | Matter | Transports (firmware) | Status |
|---|---|---|---|---|---|---|---|
| P210M | Tapo | `SMART.TAPOPLUG` | 2 | yes | yes | KLAP (1.0.3) | Not supported |
| P300 | Tapo | `SMART.TAPOPLUG` | 3 | no | no (HomeKit) | AES (1.0.7); KLAP (1.0.13, 1.0.15) | Not supported |
| P304 | Tapo | `SMART.TAPOPLUG` | 4 (expected) | unknown | unknown | KLAP expected; no answer observed | Not supported |
| P304M | Tapo | `SMART.TAPOPLUG` | 4 | yes | yes | UK: KLAP (1.0.3); TPAP with `dac` 1 (1.4.2) | Not supported |
| P306 | Tapo | `SMART.TAPOPLUG`; sockets `SMART.TAPOPLUG`, lamp output `SMART.TAPOBULB` | 4 sockets (one or more of them USB) and 1 dimmable lamp output | no | no (HomeKit) | KLAP (1.1.2) | Not supported |
| P316 | Tapo | `SMART.TAPOPLUG` | 6 (expected) | unknown | unknown | KLAP expected; no answer observed | Not supported |
| P316M | Tapo | `SMART.TAPOPLUG` | 6, hw 1.6 | yes, plus totals on the strip | yes | KLAP (1.0.5) | Not supported |
| TP25 | Tapo | `SMART.TAPOPLUG` | 2 (outdoor) | no | yes | AES (1.0.2) | Not supported |
| EP40M | Kasa | `SMART.KASAPLUG` | 2 (outdoor) | no | yes | KLAP (1.1.0) | Not supported |

### Smart dialect: wall switches, dimmers and fan control

| Model | Brand | Family | Kind | Region and hardware seen | Matter | Transports (firmware) | Status |
|---|---|---|---|---|---|---|---|
| S500 | Tapo | `SMART.TAPOSWITCH` | on/off switch | US, hw 1.0 | no | KLAP (1.2.0) | Not supported |
| S505 | Tapo | `SMART.TAPOSWITCH` | on/off switch | US, hw 1.0 | yes | AES (1.0.2) | Not supported |
| TS15 | Tapo | `SMART.TAPOSWITCH` | on/off switch | US, hw 1.0 | yes | KLAP (1.2.2) | Not supported |
| HS200 (hw 5.26, 6.6) | Kasa | `SMART.KASASWITCH` | on/off switch | US, hw 5.26, 6.6 | no | KLAP (1.0.3); TPAP, or AES with the compatibility mode on (1.4.0; see [Firmware that moves to TPAP](#firmware-that-moves-to-tpap)) | Not supported |
| KS205 | Kasa | `SMART.KASASWITCH` | on/off switch | US, hw 1.0 | yes | AES (1.0.2); KLAP (1.1.0) | Not supported |
| S500D | Tapo | `SMART.TAPOSWITCH` | dimmer | US, hw 1.0 | no | AES (1.0.5) | Not supported |
| S505D | Tapo | `SMART.TAPOSWITCH` | dimmer | US, hw 1.0 | yes | KLAP (1.1.0); TPAP (1.4.0) | Not supported |
| S515D | Tapo | `SMART.TAPOSWITCH` | dimmer with energy monitoring | US, hw 1.6 | yes | KLAP (1.0.4) | Not supported |
| P135 | Tapo | `SMART.TAPOPLUG` | plug-in dimmer | US, hw 1.0 | yes | AES (1.0.5); KLAP (1.2.0) | Not supported |
| HS220 (hw 3.26) | Kasa | `SMART.KASASWITCH` | dimmer | US, hw 3.26 | no | AES (1.0.1) | Not supported |
| KS225 | Kasa | `SMART.KASASWITCH` | dimmer | US, hw 1.0 | yes | AES (1.0.2); KLAP (1.1.0, 1.1.1) | Not supported |
| KS240 | Kasa | `SMART.KASASWITCH`, children `SMART.KASASWITCH` | fan speed control and dimmer in one wall plate, as two children | US, hw 1.0 | no (HomeKit) | AES (1.0.4, 1.0.5); KLAP (1.0.7) | Not supported |
| S210, S220 | Tapo | `SMART.TAPOSWITCH` | battery-free hub children | EU | no | through the hub | Supported through the hub, see [hub-children.md](hub-children.md) |

### Legacy IOT dialect (first-generation Kasa)

Every model below has the family `IOT.SMARTPLUGSWITCH`. Unless stated
otherwise, it answered the legacy probe without announcing a TDP description
and was read over the XOR channel on TCP port 9999.

| Model | Kind | Hardware seen (firmware) | Particularities | Status |
|---|---|---|---|---|
| EP10 | plug | US 1.0 (1.0.2) | | Not supported |
| EP25 (hw 1.0) | plug with energy meter | US 1.0 (1.0.14) | `feature` `TIM:ENE`; HomeKit module | Not supported |
| HS100 | plug | UK/US 1.0, 2.0 (1.2.5, 1.2.6, 1.5.6); 4.1 (1.1.0) | hardware 4.1 firmware 1.1.0 announces KLAP version 1 on HTTP port 80 and needs the account | Not supported |
| HS103 | plug | US 1.0, 2.1, 5.0 (1.0.3, 1.1.2, 1.1.4, 1.5.7) | | Not supported |
| HS105 | plug | US 1.0 (1.5.6) | | Not supported |
| HS110 | plug with energy meter | EU/US 1.0, 4.0 (1.0.4, 1.2.5, 1.2.6) | `feature` `TIM:ENE` | Not supported |
| KP100 | plug | US 3.0 (1.0.1) | | Not supported |
| KP105 | plug | UK 1.0 (1.0.5, 1.0.7) | | Not supported |
| KP115 | plug with energy meter | EU/UK/US 1.0 (1.0.16, 1.0.17, 1.0.20, 1.0.21, 1.1.1) | `feature` `TIM:ENE`; countdown module `count_down` (UK 1.0.20) | Not supported |
| KP125 | plug with energy meter | US 1.0 (1.0.6) | `feature` `TIM:ENE` | Not supported |
| KP401 | outdoor plug | US 1.0 (1.0.0) | | Not supported |
| EP40 | outdoor strip, 2 sockets | US 1.0 (1.0.2) | | Not supported |
| HS107 | strip, 2 sockets | US 1.0 (1.0.8) | | Not supported |
| HS300 | strip, 6 sockets, energy meter per socket | US 1.0, 2.0 (1.0.3, 1.0.10, 1.0.12, 1.0.21) | `feature` `TIM:ENE` | Not supported |
| KP200 | in-wall double socket | US 3.0 (1.0.3) | | Not supported |
| KP303 | strip, 3 sockets | UK/US 1.0, 2.0 (1.0.3, 1.0.9) | | Not supported |
| KP400 | outdoor strip, 2 sockets | US 1.0, 2.0, 3.0 (1.0.3, 1.0.4, 1.0.6, 1.0.10) | | Not supported |
| HS200 (hw 1 to 5) | wall switch | US 1.0, 2.0, 3.0, 5.0 (1.0.2 to 1.5.7) | | Not supported |
| HS210 | three-way wall switch | US 1.0, 2.0, 3.0 (1.0.10, 1.1.0, 1.1.5, 1.5.8) | | Not supported |
| KS200 | wall switch | US 1.0 (1.0.8) | | Not supported |
| KS200M | wall switch with motion and light sensor | US 1.0 (1.0.8 to 1.0.12) | PIR and ambient light modules | Not supported |
| HS220 (hw 1, 2) | dimmer | US 1.0, 2.0 (1.0.3, 1.5.7) | dimmer module | Not supported |
| KS220 | dimmer | US 1.0 (1.0.13) | dimmer module | Not supported |
| KS220M | dimmer with motion and light sensor | US 1.0 (1.0.4) | dimmer, PIR and ambient light modules | Not supported |
| KS230 | three-way dimmer kit | US 1.0 (1.0.14), 2.0 (1.0.11; 1.1.4 over KLAP with `lv` 2 and `new_klap` 1) | dimmer module | Not supported |
| KP405 | outdoor plug-in dimmer | US 1.0 (1.0.5, 1.0.6) | dimmer module | Not supported |
| ES20M | in-wall dimmer with motion and light sensor | US 1.0 (1.0.8, 1.0.11) | dimmer, PIR and ambient light modules | Not supported |

Models named without any observed answer: P125 (plug), P304 and P316 (strips
without Matter). Unconfirmed: their behaviour matches P125M, P304M and
P316M; a discovery answer and a `component_nego` answer of each would confirm
it.

## Identification and transport

### How the device answers discovery

A device of the smart dialect answers the TDP probe on UDP port 20002 (see
[../protocols/discovery.md](../protocols/discovery.md)). The members that
matter here, with placeholder values:

```json
{
  "error_code": 0,
  "result": {
    "device_id": "0123456789ABCDEF0123456789ABCDEF",
    "owner": "00112233445566778899AABBCCDDEEFF",
    "device_type": "SMART.TAPOPLUG",
    "device_model": "P110(EU)",
    "ip": "192.0.2.21",
    "mac": "00-00-5E-00-53-21",
    "is_support_iot_cloud": true,
    "obd_src": "tplink",
    "factory_default": false,
    "mgt_encrypt_schm": {
      "is_support_https": false,
      "encrypt_type": "KLAP",
      "http_port": 80,
      "lv": 2
    }
  }
}
```

- `device_model` carries the region in parentheses; the model without it is
  what `get_device_info.model` reports.
- `mgt_encrypt_schm.encrypt_type` is `AES`, `KLAP` or `TPAP` on the devices of
  this document; `is_support_https` is always false and `http_port` always 80.
- `lv` is 2 on every recent firmware and absent on old AES firmware (P100
  1.1.3, P110 EU 1.0.7, light strips); absence means login version 1.
- A firmware that offers the SPAKE2+ login adds `tpap` and `tpap_preferred`:
  `{"tpap":{"port":80,"tls":0,"pake":[2],"dac":0,"noc":0},"tpap_preferred":true}`.
  Values seen: `pake` [2] on EP25 1.4.1, KP125M 1.4.1, P100 UK hardware 2.0
  1.4.0, P110 EU 1.4.0, P110 UK 1.4.0 and 1.4.8, P110M US 1.4.4, P304M UK
  1.4.2, HS200 1.4.0, S505D 1.4.0; [2, 5] on P110M FR 1.4.1; [0] on P110 UK
  1.4.8 in setup mode (`factory_default` true, empty `owner`); `dac` and
  `noc` 1 on KP125M 1.4.1, P110M FR 1.4.1, P110M US 1.4.4, P304M UK 1.4.2
  and S505D 1.4.0, 0 elsewhere. A P125M on 1.4.4 and a P110 UK on 1.4.8
  announce `tpap_preferred: false` with KLAP.
- `dac` 1 announces that the device holds a device attestation certificate.
  The password login over HTTP does not involve it: P110M US 1.4.4 and P304M
  UK 1.4.2, which announce `dac` 1 and `noc` 1, answer `pake_register` and
  `pake_share` over HTTP port 80 like the devices that announce 0, and then
  answer every read.
- `owner` is a 32-character hexadecimal value tied to the account the device
  is bound to. Unconfirmed: it is the lower-case hexadecimal MD5 of the user
  name of that account.
- `obd_src` (where the device was set up) was seen as `tplink`, `apple` (EP25
  1.0.3), `matter` (EP40M, KS225 1.1.1, P110M EU, S505D 1.1.0) and `tss`
  (P110M FR 1.4.1); P100 and P110 EU 1.0.7 do not send it. Unconfirmed: the
  meaning of each value.

A first-generation Kasa device answers the legacy probe on UDP port 9999: the
datagram is `{"system":{"get_sysinfo":{}}}` obfuscated with the autokey XOR
(initial key 171, `0xAB`), without the length prefix the TCP form carries
(hex `d0f281f88bff9af7d5ef94b6d1b4c09fec95e68fe187e8caf08bf68bf6`). The answer
is the whole `get_sysinfo` object described in
[Legacy IOT dialect](#legacy-iot-dialect), obfuscated the same way, so an IOT
device is identified without credentials.
IOT devices whose firmware moved to
KLAP (HS100 hardware 4.1, KS230 hardware 2.0 firmware 1.1.4) answer the TDP
probe instead, with `device_type` `IOT.SMARTPLUGSWITCH` and
`encrypt_type` `KLAP`; `new_klap: 1` or `lv` 2 selects KLAP version 2. Some
IOT devices that announce KLAP (KS200M, HS210) still answer the XOR channel
on TCP port 9999 without authentication.

### Transports and accounts

| Transport | Port and path | Account | Notes |
|---|---|---|---|
| KLAP v2 | HTTP 80, `/app/handshake1`, `/app/handshake2`, `/app/request` | Tapo or Kasa cloud account (user name and password) | most current firmware |
| KLAP v1 | same paths | same | IOT firmware without `lv` (HS100 hardware 4.1 1.1.0) |
| AES `securePassthrough` | HTTP 80, `POST /app`, then `/app?token=<token>` | same; `login_device` with `username` = Base64 of the lower-case hexadecimal SHA-1 of the user name and `password2` = Base64 of the lower-case hexadecimal SHA-1 of the password (`lv` 2) or `password` = Base64 of the password (no `lv`) | RSA-1024 handshake; `TP_SESSIONID` cookie; session lifetime from the `TIMEOUT` cookie. Unconfirmed: the session lasts 86400 s when the cookie is absent; Unconfirmed: the handshake must carry `Content-Length` (HTTP 500 otherwise) |
| TPAP | HTTP 80 (`tls` 0) | same. Bound P110 (UK 1.4.0, 1.4.8), P110M (US 1.4.4) and P304M (UK 1.4.2) answer `pake_register` with `extra_crypt` `password_shadow`, `passwd_id` 2, `aes_128_ccm`, cipher suite 1 and 3000 iterations (5000 on a P100 UK hardware 2.0 1.4.0); the SPAKE2+ user is the lower-case hexadecimal MD5 of `admin` and the credential is the lower-case hexadecimal SHA-1 of the account password; a wrong password is refused at `pake_share` with −2203. A device in setup mode offers `pake` `[0]` and sends no `extra_crypt`; Unconfirmed: its credential. The integration, which logs in to smart hubs this way, derives the same credential for `passwd_id` 2, the account name and the password joined by `/` when the device asks for no extra derivation, and the password itself for `passwd_id` 4 | requests of the smart dialect travel unwrapped; see [../protocols/tpap.md](../protocols/tpap.md) |
| XOR | TCP 9999, 4-byte big-endian length then obfuscated JSON | none | Unconfirmed: the device serves one connection at a time, and a refused connection means it is busy (three attempts two seconds apart) |

Some IOT devices on KLAP version 2 (KP303 hardware 2.0 firmware 1.1.2,
HS200 hardware 5.0 1.1.2, HS210 hardware 3.0 1.1.0, HS220 hardware 3.0
1.1.4) accept the account e-mail, trimmed and in lower case, with the
password `kasaSetup` instead of the account password. HS220 hardware 3.0 and
KP401 announce `"ANS": true` in `mgt_encrypt_schm`, and the vendor app logs
in to a device that announces it with that pair (Unconfirmed: that every
device accepting the pair announces `ANS`). See also
[../protocols/discovery.md](../protocols/discovery.md).

Unconfirmed: factory accounts. A device that was never bound to an account
is expected to accept a blank account, a bound Kasa KLAP device at times
`kasa@tp-link.net` / `kasaSetup`, and a Tapo device `test@tp-link.net` /
`test`.

### Kind of a device

Smart dialect, from `device_type` and the components, first match wins:

| # | Condition | Kind |
|---|---|---|
| 1 | family contains `HUB` | hub (see [hubs.md](hubs.md)) |
| 2 | family contains `PLUG` and the device has the `child_device` component | power strip |
| 3 | family contains `PLUG` | plug (P135 is a plug-in dimmer: it also has `brightness`) |
| 4 | component `light_strip` | light strip (see [lighting.md](lighting.md)) |
| 5 | family contains `SWITCH` and the device has `child_device` | wall switch with children (KS240) |
| 6 | component `dimmer_calibration` | dimmer |
| 7 | component `brightness` | bulb (see [lighting.md](lighting.md)) |
| 8 | family contains `SWITCH` | wall switch |

A more useful rule for an implementation is to decide per feature from the
components, not per kind: a P135 (`SMART.TAPOPLUG` with `brightness` and
`dimmer_calibration`) is a dimmer, and a KS240 is a parent of a fan and a
dimmer.

Children, from the `category` member of their list entry:

| Category | Kind | Parent |
|---|---|---|
| `plug.powerstrip.sub-plug` | socket | every smart strip |
| `plug.powerstrip.sub-bulb` | dimmable lamp output | P306 |
| `kasa.switch.outlet.sub-fan` | fan | KS240 |
| `kasa.switch.outlet.sub-dimmer` | dimmer | KS240 |
| `subg.plugswitch.switch` | battery-free wall switch | H100, KH100 (see [hub-children.md](hub-children.md)) |

IOT dialect, from the `get_sysinfo` answer, first match wins:

| # | Condition | Kind |
|---|---|---|
| 1 | `get_sysinfo` holds an object member `system` | camera (EC60, out of scope) |
| 2 | `dev_name` contains `Dimmer` (case-sensitive) | dimmer |
| 3 | family contains `smartplug` (any case) and `children` is present | strip |
| 4 | family contains `smartplug` and `dev_name` contains `light` (any case) | wall switch |
| 5 | family contains `smartplug` | plug |
| 6 | family contains `smartbulb` and `length` is present | light strip |
| 7 | family contains `smartbulb` | bulb |

### Firmware that moves to TPAP

Firmware 1.4.x of several devices replaces the AES or KLAP login by TPAP:
EP25 1.4.1, KP125M 1.4.1, P100 UK hardware 2.0 1.4.0, P110 EU 1.4.0, P110 UK
1.4.0 and 1.4.8, P110M FR 1.4.1, P110M US 1.4.4, P304M UK 1.4.2, HS200 1.4.0
and S505D 1.4.0 were observed announcing `TPAP`. HS200 firmware 1.4.0
(hardware 5.26 and 6.6) keeps a compatibility mode (Third-Party Compatibility
in the vendor app): with it on, the device announces `AES` (`lv` 2) but
refuses the AES handshake with error 1003 before any credential is sent, and
answers the KLAP `handshake1` with a plain `200 OK` HTML page; with it off,
it announces `TPAP`. P100 hardware 2.0 firmware 1.4.0 announces `TPAP` with
the compatibility mode on. A client must therefore read the scheme from every
discovery answer, not only at setup, and must be able to move an existing
device from AES or KLAP to TPAP. Bulbs and light strips make the same move
(see [lighting.md](lighting.md#identification-and-transport)). Unconfirmed:
the same move on P115 (login refusals with HTTP 403 after firmware 1.4.x); a
discovery answer on 1.4.x would confirm it.

An unauthenticated `POST http://<host>:80/` with
`{"method":"login","params":{"sub_method":"discover"}}` tells a TPAP firmware
apart: a TPAP firmware answers `result.tpap` and `result.mac`, with
`tpap_preferred` true. Firmware without TPAP answers `{"error_code":1003}`
(L530 1.3.1); a P110 UK 1.4.8 running the KLAP login answers
`{"sub_method":"discover","tpap_preferred":false}` without `tpap`.
Unconfirmed: this request does not count towards the lockout, and a locked
device answers `-2101`.

## Smart dialect: requests every device answers

### Envelope, batches and paging

The smart dialect is described in full in
[../protocols/requests.md](../protocols/requests.md). In short:

- A request is `{"method":<name>,"request_time_milis":<ms since 1970>,"terminal_uuid":<id>,"params":{...}}`;
  `params` is left out when empty, and an optional parameter is left out
  rather than sent as null. `terminal_uuid` identifies the client and stays
  the same for its whole life; the integration sends the Base64 of 16 random
  bytes (24 characters ending in `==`). Unconfirmed: whether the device checks
  its form.
- An answer is `{"error_code":0,"result":{...}}`; most writes answer
  `{"error_code":0}` without `result`.
- Several reads travel in one `multipleRequest`; the integration puts at
  most five sub-requests in one (Unconfirmed: the largest batch each device
  accepts). Sub-responses are matched by their echoed `method`, not by
  position, and each carries its own `error_code`. Unconfirmed: a method the
  device does not know comes back as a sub-response with `-1002`, and `-1001`
  or `-1008` on some firmware.
- Lists come in pages: the result holds `start_index`, `sum` and the list,
  and the next page is asked with `{"start_index": <elements received>}`.
  Paged methods of this document: `get_child_device_list`
  (`child_device_list`), `get_child_device_component_list`
  (`child_component_list`), `get_schedule_rules` (`rule_list`),
  `get_preset_rules` (`states`, on the devices that page it) and
  `get_wireless_scan_info` (`ap_list`).
- A request for a child (strip socket, KS240 output) is relayed by the parent
  with `control_child` (see [Power strips and their sockets](#power-strips-and-their-sockets)).

Example: the reads of one refresh of an energy plug, with placeholders.

```json
{"method":"multipleRequest","request_time_milis":1797638400123,"terminal_uuid":"ASNFZ4mrze8BI0VniavN7w==","params":{"requests":[{"method":"get_device_info"},{"method":"get_energy_usage"},{"method":"get_current_power"},{"method":"get_emeter_data"},{"method":"get_device_usage"}]}}
```

```json
{"error_code":0,"result":{"responses":[
  {"method":"get_device_info","error_code":0,"result":{"device_on":true,"on_time":3600,"model":"P110","type":"SMART.TAPOPLUG","overheat_status":"normal","power_protection_status":"normal","overcurrent_status":"normal","charging_status":"normal"}},
  {"method":"get_energy_usage","error_code":0,"result":{"today_runtime":60,"month_runtime":1200,"today_energy":20,"month_energy":512,"local_time":"2026-12-20 12:00:00","electricity_charge":[0,0,0],"current_power":8962}},
  {"method":"get_current_power","error_code":0,"result":{"current_power":9}},
  {"method":"get_emeter_data","error_code":0,"result":{"power_mw":8962,"voltage_mv":230105,"current_ma":61,"energy_wh":562}},
  {"method":"get_device_usage","error_code":0,"result":{"time_usage":{"today":60,"past7":420,"past30":1800},"power_usage":{"today":20,"past7":140,"past30":512},"saved_power":{"today":40,"past7":280,"past30":1288}}}
]}}
```

### Negotiation: component_nego

`component_nego` (no params) answers the features of the device as a list
of `{"id":<component>,"ver_code":<int>}`. Each feature of this document is
gated by a component; the version tells which members to expect. The full
vocabulary is in [../reference/smart-components.md](../reference/smart-components.md).
`qs_component_nego` answers the components used during setup (`bccp`,
`ble_whole_setup`, `firmware`, `inherit`, `iot_cloud`, `matter`,
`quick_setup`, `sunrise_sunset`) and `extra_info`
`{device_model, device_type, is_klap}`; it is not needed after setup.

### Identity and state: get_device_info

`get_device_info` (no params) is the main read. Members seen on plugs,
switches and dimmers:

| Member | JSON type | Unit, range, enumeration | Meaning | Models |
|---|---|---|---|---|
| `device_id` | string | 40 hexadecimal digits | stable identifier of the device | all |
| `model` | string | base model without region (`P110`, `KS225`) | model | all |
| `type` | string | `SMART.TAPOPLUG`, `SMART.KASAPLUG`, `SMART.TAPOSWITCH`, `SMART.KASASWITCH` | family | all |
| `hw_ver`, `fw_ver` | string | `1.0`, `2.6`, `5.26`; `1.2.3 Build 230425 Rel.142542` | hardware revision; firmware version then build | all |
| `hw_id`, `fw_id`, `oem_id` | string | 32 hexadecimal digits | hardware, firmware and OEM identifiers | all |
| `mac` | string | `00-00-5E-00-53-21` (dash separated, upper case) | MAC address | all |
| `ip` | string | dotted IPv4 | current address | all |
| `nickname` | string | Base64 of the UTF-8 name given in the app | name | all |
| `ssid` | string | Base64 of the network name | Wi-Fi network | all |
| `rssi` | integer | dBm, −66 to −23 seen | Wi-Fi signal | all but P100 1.1.3 |
| `signal_level` | integer | 1 to 3 | Wi-Fi signal in bars | all |
| `region` | string | IANA time zone (`Europe/Paris`) | time zone | all but P100 1.1.3 |
| `time_diff` | integer | minutes, −600 to 720 seen | offset of the time zone from UTC | all but P100 1.1.3 |
| `lang` | string | `en_US`, `de_DE`, `it_IT`, `zh_TW`, or empty | language of the app | all but P100 1.1.3 |
| `specs` | string | `""`, `IN`, `IT`, `US` | regional hardware variant | all |
| `latitude`, `longitude` | integer | Unconfirmed: degrees × 10000 | location set in the app, used for sunrise and sunset | all |
| `has_set_location_info` | boolean | | the location was set | all |
| `avatar` | string | plugs: `""`, `coffee_maker`, `egg_boiler`, `fan`, `house`, `plug`, `table_lamp`, `wall_lamp`; switches: `hang_lamp_1`, `switch_s500`, `switch`, `switch_s500d`, `table_lamp_5`, `switch_ks240`, `ceiling_fan` | icon chosen in the app | all |
| `device_on` | boolean | | relay closed (load powered) | plugs, switches, dimmers, sockets; absent on strips and on the KS240 parent |
| `on_time` | integer | seconds, 0 to 936394 seen | time since the relay was last closed, 0 while off | same as `device_on` |
| `auto_off_status` | string | `off` seen; `on` while a timer runs (Unconfirmed) | state of the auto-off timer | all with `auto_off` |
| `auto_off_remain_time` | integer | seconds | time left before auto-off | all with `auto_off` |
| `default_states` | object | see [Power-on state after an outage](#power-on-state-after-an-outage) | behaviour after an outage | all but P100 1.1.3, the KS240 parent and the strips' top level |
| `overheated` | boolean | | overheat protection tripped (older firmware) | P100, P105, P110, P115, P125M, TP10, TP15, EP25, KP125M, KS205, S500, S505 |
| `overheat_status` | string | `normal`, `cool_down`, `overheated`; see [Protections](#protections) | overheat protection state (newer firmware) | P110 AU 1.3.1, P110M 1.2.3, P115 US, EP25 1.0.3, KP125M 1.2.3, HS200 1.0.3, HS220, KS205 1.1.0, KS225, P135, S500D, S505D, TS15, strip sockets |
| `power_protection_status` | string | `normal`, `overloaded` | overload protection state | energy models |
| `overcurrent_status` | string | `normal`, `lifted` | over-current protection state | energy models, S515D |
| `charging_status` | string | `normal`, `finished` | charging protection state | energy models |
| `brightness` | integer | %, 5 to 100 seen (Unconfirmed: 1 is the lowest accepted value) | dimmer level | dimmers |
| `smart_switch_state` | boolean | | Unconfirmed meaning (component `smart_switch`) | HS200 hw 5.26 firmware 1.0.3, HS220 hw 3.26 |
| `accessory_at_low_battery` | boolean | | battery of a paired accessory remote is low (Unconfirmed) | P135 |
| `dc_state` | integer | 0 seen | Unconfirmed meaning | S515D |
| `cloud_proxy` | boolean | | Unconfirmed meaning | P116M |
| `time_usage_today`, `time_usage_past7`, `time_usage_past30` | integer | minutes | on-time statistics inside the identity read | P100 1.1.3 only |
| `location` | string | | free text | P100 only |

The P100 uses the earliest member set: no `auto_off_*` and no `*_status`
members on any firmware seen (1.1.3, 1.3.7, 1.4.0), and a `fw_ver` without a
build part. Firmware 1.1.3 also lacks `region`, `time_diff`, `rssi`, `lang`
and `default_states`, and is the only one that puts the usage statistics
inside `get_device_info`.

Several firmware report neither `overheated` nor `overheat_status`: EP25
1.4.1, HS200 1.4.0, KP125M 1.4.1, P110 EU 1.4.0, P110M FR 1.4.1, P116M 1.4.4,
P125M 1.4.4, S515D, KS240 and the strips at their top level.

### Clock: get_device_time

`get_device_time` answers `timestamp` (integer, seconds since 1970 in UTC),
`time_diff` (minutes) and `region` (IANA zone). The device keeps time for its
schedules; the client never has to set it unless the device lost it. The
write is `set_device_time` with `timestamp` and `time_diff`, and `region`
when known.

### Usage statistics: get_device_usage

`get_device_usage` (no params) answers rolling totals. Every device has
`time_usage`; energy models add `power_usage` and `saved_power`.

| Member | JSON type | Unit | Meaning |
|---|---|---|---|
| `time_usage.today`, `.past7`, `.past30` | integer | minutes | time the relay was closed today, over the last 7 days and the last 30 days |
| `power_usage.today`, `.past7`, `.past30` | integer | Wh | energy drawn over the same periods |
| `saved_power.today`, `.past7`, `.past30` | integer | Wh | energy saved compared with an always-on load, as the app counts it (Unconfirmed: how it is computed) |
| `power_usage.*_mwh`, `saved_power.*_mwh` | integer | mWh | the same values in milliwatt-hours, seen on EP25 1.4.1, KP125M 1.4.1 and P116M 1.4.4 |

"Today" follows the local day of the device (`region`, `time_diff`). `past7`
and `past30` are rolling windows ending now, not calendar weeks or months.
These counters move backwards when a day leaves the window, so they are
neither totals nor `total_increasing` values.

### Restart

The smart dialect restarts a device with `device_reboot` and params
`{"delay": <seconds>}`; the device answers `{"error_code":0}` then goes
offline for the delay plus its boot time. This is how the integration already
restarts a SMART hub and a chime (a restart button that sends a delay of one
second), and a hub child through its hub (a button disabled by default).
Unconfirmed on plugs and switches, where the same method is expected.

## Components

The tables give the component versions each model negotiates (`—` absent,
`1,2` two observed firmware differing).

### Plugs

| Component | EP25 | KP125M | P100 | P105 | P110 | P110M | P115 | P116M | P125M | TP10 | TP15 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `account` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `antitheft` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `auto_off` | 2 | 2 | — | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `bccp` | — | — | — | — | — | — | — | 1 | — | — | — |
| `charging_protection` | 2 | 2 | — | — | 2 | 2 | 2 | 2 | — | — | — |
| `cloud_connect` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `countdown` | 2 | 2 | 1,2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `current_protection` | 1 | 1 | — | — | 1 | 1 | 1 | 1 | — | — | — |
| `default_states` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `device` | 2 | 2 | 1,2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `device_local_time` | 1 | 1 | — | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `energy_monitoring` | 2 | 2 | — | — | 1,2 | 2 | 2 | 2 | — | — | — |
| `energy_unit` | 1 | 1 | — | — | — | — | — | 1 | — | — | — |
| `firmware` | 2 | 2 | 1 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `homekit` | 2 | — | — | — | — | — | — | — | — | — | — |
| `iot_cloud` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `led` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `localSmart` | — | — | — | 1 | 1 | 1 | 1 | 1 | 1 | 1 | — |
| `matter` | — | 2,3 | — | — | — | 2,3 | — | 3 | 2,3 | — | 1 |
| `noc` | — | 1 | — | — | — | 1 | — | — | 1 | — | — |
| `overheat_protection` | — | — | — | — | — | — | 1 | — | — | — | — |
| `power_protection` | 1 | 1 | — | — | 1 | 1 | 1 | 1 | — | — | — |
| `quick_setup` | 3 | 3 | 1,3 | 3 | 3 | 3 | 3 | 3 | 3 | 3 | 3 |
| `realtime_emeter` | 1 | — | — | — | — | — | — | 1 | — | — | — |
| `schedule` | 2 | 2 | 1,2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `sunrise_sunset` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `synchronize` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `time` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `tpap` | 1 | 1 | — | — | 1 | 1 | — | — | 1 | — | — |
| `wireless` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |

### Power strips (the strip itself)

| Component | EP40M | P210M | P300 | P304M | P306 | P316M | TP25 |
|---|---|---|---|---|---|---|---|
| `account` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `antitheft` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `auto_light_control` | — | — | — | — | 1 | — | — |
| `auto_off` | — | 2 | 2 | 2 | 2 | 2 | — |
| `charging_protection` | — | 2 | — | 2 | — | 2 | — |
| `child_device` | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `cloud_connect` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `control_child` | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `countdown` | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `current_protection` | — | 1 | — | 1 | — | 1 | — |
| `default_states` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `device` | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `device_local_time` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `energy_monitoring` | — | 2 | — | 2 | — | 2 | — |
| `firmware` | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `homekit` | — | — | 1,2 | — | 2 | — | — |
| `iot_cloud` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `led` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `localSmart` | — | 1 | — | 1 | 1 | 1 | — |
| `matter` | 2 | 2 | — | 2 | — | 3 | 1 |
| `overheat_protection` | 1 | — | 1 | 1 | 1 | — | 1 |
| `power_protection` | — | 1 | — | 1 | — | 1 | — |
| `quick_setup` | 3 | 3 | 3 | 3 | 3 | 3 | 3 |
| `schedule` | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `sunrise_sunset` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `synchronize` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `time` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `wireless` | 1 | 1 | 1 | 1 | 1 | 1 | 1 |

The components of the sockets are listed in
[Power strips and their sockets](#power-strips-and-their-sockets).

### Wall switches, dimmers and fan control

| Component | HS200 | KS205 | S500 | S505 | TS15 | HS220 | KS225 | P135 | S500D | S505D | S515D | KS240 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `account` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `antitheft` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `auto_off` | 2 | 2 | 2 | 2 | 2 | — | — | — | — | — | — | — |
| `brightness` | — | — | — | — | — | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `child_device`, `control_child` | — | — | — | — | — | — | — | — | — | — | — | 2 |
| `cloud_connect` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `countdown` | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `current_protection` | — | — | — | — | — | — | — | — | — | — | 1 | — |
| `default_states` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `delay_action` | 2 | 1 | 1 | 1 | 1 | — | — | — | — | — | — | — |
| `device` | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `device_local_time` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `dimmer_calibration` | — | — | — | — | — | 1 | 1 | 1 | 1 | 1,2 | 1 | 1 |
| `dimmer_custom_action` | — | — | — | — | — | 1 | — | — | — | — | 1 | — |
| `energy_monitoring` | — | — | — | — | — | — | — | — | — | — | 2 | — |
| `fan_control` | — | — | — | — | — | — | — | — | — | — | — | 1 |
| `firmware` | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `homekit` | — | — | — | — | — | — | — | — | — | — | — | 2 |
| `inherit` | — | — | — | — | — | 1 | 1 | 1 | 1 | 1 | 1 | — |
| `iot_cloud` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `led` | 3 | 1 | 1 | 1 | 1 | 3 | 1 | 1 | 1 | 1 | 1 | 2 |
| `localSmart` | — | — | 1 | — | 1 | — | — | 1 | — | 1 | 1 | 1 |
| `matter` | — | 2 | — | 1 | 2 | — | 2 | 2 | — | 2,3 | 2 | — |
| `noc` | — | — | — | — | — | — | — | — | — | 1 | — | — |
| `on_off_gradually` | — | — | — | — | — | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `overheat_protection` | — | — | — | — | — | 1 | 1 | 1 | 1 | 1 | — | 1 |
| `preset` | — | — | — | — | — | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `quick_setup` | 3 | 3 | 3 | 3 | 3 | 3 | 3 | 3 | 3 | 3 | 3 | 3 |
| `satellite_check` | — | — | — | — | — | — | — | — | — | — | 1 | — |
| `schedule` | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `smart_switch` | 1 | — | — | — | — | 1 | — | — | — | — | — | — |
| `sunrise_sunset` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `synchronize` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `time` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `tpap` | 1 | — | — | — | — | — | — | — | — | 1 | — | — |
| `wireless` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |

### Component to request

| Component | Read | Write (see the section of the feature) |
|---|---|---|
| `device` | `get_device_info`, `get_device_usage` | `set_device_info` |
| `time`, `device_local_time` | `get_device_time` | `set_device_time` |
| `energy_monitoring` | `get_energy_usage`, `get_current_power`, `get_emeter_data`, `get_energy_data`, `get_power_data` (version 2), `get_emeter_vgain_igain`, `get_electricity_price_config` | Unconfirmed: `set_electricity_price_config` |
| `power_protection` | `get_protection_power`, `get_max_power` | `set_protection_power` |
| `current_protection`, `charging_protection`, `overheat_protection` | none: state in `get_device_info` | none known |
| `auto_off` | `get_auto_off_config` | `set_auto_off_config` |
| `countdown` | `get_countdown_rules` | `add_countdown_rule`, `remove_countdown_rules`; Unconfirmed: `edit_countdown_rule` |
| `schedule` | `get_schedule_rules`, `get_next_event` | `add_schedule_rule`, `edit_schedule_rule`, `remove_schedule_rules` |
| `antitheft` | `get_antitheft_rules` | Unconfirmed: `add_antitheft_rule`, `edit_antitheft_rule`, `remove_antitheft_rules` |
| `led` | `get_led_info` | `set_led_info` |
| `default_states` | none: state in `get_device_info` | `set_device_info` |
| `brightness`, `dimmer_calibration` | none: state in `get_device_info` | `set_device_info` |
| `on_off_gradually` | `get_on_off_gradually_info` | `set_on_off_gradually_info` |
| `preset` | `get_preset_rules` | `set_preset_rules` with the whole `brightness` list where presets hold a brightness only; `edit_preset_rules` with `index` and `state` where they hold a colour |
| `inherit` | `get_inherit_info` | none needed |
| `fan_control` | none: state in the child's `get_device_info` | `set_device_info` on the child |
| `firmware` | `get_latest_fw`, `get_fw_download_state`, `get_auto_update_info` | `fw_download`, `set_auto_update_info` |
| `wireless` | `get_wireless_scan_info` | none needed |
| `cloud_connect` | `get_connect_cloud_state` | none needed |
| `matter` | `get_matter_setup_info` | none |
| `homekit` | `get_homekit_info` | none |
| `child_device` | `get_child_device_list`, `get_child_device_component_list` | none |
| `control_child` | none | `control_child` relay |

A setting read with `get_<name>` is written with `set_<name>`
(`set_device_time`, `set_protection_power`, `set_auto_off_config`,
`set_on_off_gradually_info`, `set_auto_update_info`, `set_led_info`); rules
are written with `add_`, `edit_` and `remove_` methods (countdown,
schedules), and presets with `set_preset_rules` or `edit_preset_rules`. The
write methods above marked Unconfirmed were not observed on these devices;
each needs one captured exchange with the vendor app to be confirmed.

## On and off

| Item | Fact |
|---|---|
| State | `get_device_info.device_on` (boolean) |
| On since | `get_device_info.on_time`, seconds since the relay closed; the moment it closed is the time of the read minus `on_time` |
| Write | `set_device_info` with `{"device_on": true}` or `{"device_on": false}`; answer `{"error_code":0}` |
| Socket or KS240 output | the same write relayed with `control_child` (see [Power strips and their sockets](#power-strips-and-their-sockets)) |
| Physical button | pressing the button of the device changes `device_on`. Unconfirmed: nothing is pushed to the client, so the change is seen at the next read |
| Strip as a whole | the strip has no `device_on`, so each socket is written in turn. Unconfirmed: no request switches all sockets at once |

Status in the integration: Not implemented.

## Energy and power monitoring

Energy is measured by the devices with the `energy_monitoring` component:
P110, P110M, P115, P116M, P410M, EP25 (hardware 2.6), KP125M, every socket of
the P210M, P304M and P316M strips (plus totals on the P316M itself) and the
S515D dimmer. Version 1 of the component (P110 EU firmware 1.0.7) differs
from version 2 as described below; that firmware does not answer
`get_current_power` either. The P410M negotiates version 3 and reports power
flowing back into the mains (solar feed-in) as a negative `current_power`
(−19 W in `get_current_power`, −19231 mW in `get_energy_usage`).
Unconfirmed: what else version 3 changes.

### Reads

`get_current_power` (no params):

| Member | JSON type | Unit and range | Meaning |
|---|---|---|---|
| `current_power` | integer | W, whole watts, 0 to 124 seen (negative on a P410M feeding power back) | instantaneous power |

`get_energy_usage` (no params):

| Member | JSON type | Unit and range | Meaning | Version |
|---|---|---|---|---|
| `current_power` | integer | **mW**, 0 to 124261 seen | instantaneous power (note the unit differs from `get_current_power`) | 1, 2 |
| `today_energy` | integer | Wh | energy since local midnight | 1, 2 |
| `month_energy` | integer | Wh | energy since the first day of the local month | 1, 2 |
| `today_runtime` | integer | minutes | time on since local midnight | 1, 2 |
| `month_runtime` | integer | minutes | time on since the first day of the month | 1, 2 |
| `local_time` | string | `YYYY-MM-DD HH:MM:SS`, local time of the device | moment of the reading | 1, 2 |
| `electricity_charge` | array of 3 integers | Unconfirmed: hundredths of the currency set in the app | cost computed with the tariff set in the app; the third element is the charge of the current month. Unconfirmed: the meaning of the first two elements | 2 |
| `today_energy_mwh`, `month_energy_mwh` | integer | mWh | the same counters in milliwatt-hours | 2, on EP25 1.4.1, KP125M 1.4.1, P110 EU 1.4.0 and P116M 1.4.4 (not on P110M FR 1.4.1) |
| `past24h` | array of 24 integers | Wh | energy of each of the last 24 hours | 1 only |
| `past7d` | array of 7 arrays of 24 integers | Wh | hourly energy of each of the last 7 days | 1 only |
| `past30d` | array of 30 integers | Wh | energy of each of the last 30 days | 1 only |
| `past1y` | array of 12 integers | Wh | energy of each of the last 12 months | 1 only |

`get_emeter_data` (no params), the real-time meter:

| Member | JSON type | Unit and range | Meaning |
|---|---|---|---|
| `power_mw` | integer | mW, 0 to 124261 seen | active power |
| `voltage_mv` | integer | mV, 117232 to 238609 seen | RMS voltage |
| `current_ma` | integer | mA, 0 to 589 seen | RMS current |
| `energy_wh` | integer | Wh | energy used since the device last restarted (P110 1.4.8, P110M 1.4.4, P304M sockets 1.4.2); it is neither a daily nor a monthly counter |
| `energy_mwh` | integer | mWh | the same in milliwatt-hours, on firmware 1.4.x |

`get_emeter_data` was answered on P110 AU 1.3.1, P110 EU 1.4.0, P110M EU 1.2.3
and FR 1.4.1, P115 US 1.1.3, P116M, EP25 1.0.3 and later, KP125M 1.2.3 and
later, P316M, P210M sockets, P304M sockets on 1.4.2 and S515D. P304M
sockets on 1.0.3 did not answer it: their power comes from
`get_current_power`. Older observed firmware did not answer
it (P110 EU 1.0.7 and 1.2.3, P110 UK 1.3.0, P110M AU 1.2.3, P115 EU 1.2.3, EP25
1.0.1 and 1.0.2, KP125M 1.1.3). Unconfirmed: whether those firmware refuse it
or were simply not asked; one request to each would tell. Voltage and current
are therefore only available where `get_emeter_data` answers.

`get_emeter_vgain_igain` answers the calibration of the meter: `vgain` and
`igain` (integers) on a plug; on a strip `data`, a list of
`{"slot_id":0..5,"vgain":<int>,"igain":<int>}`, one per socket. Not useful to
a user.

### History: get_energy_data and get_power_data

Energy monitoring version 2 replaces the history arrays of version 1
(`past24h`, `past7d`, `past30d`, `past1y`) with two paged-by-time reads,
answered by P110 UK 1.4.8, P110M US 1.4.4 and the sockets of P304M UK 1.4.2
(through `control_child`), and used on the P115 as well.

`get_energy_data` with params
`{"start_timestamp": <s>, "end_timestamp": <s>, "interval": <minutes>}`
(timestamps in seconds since 1970, UTC) answers the energy of each interval:

| Member | JSON type | Unit and range | Meaning |
|---|---|---|---|
| `local_time` | string | `YYYY-MM-DD HH:MM:SS` | local time of the device at the read |
| `data` | array of integers | Wh | energy of each interval, in order; an interval that has not started yet reads 0 |
| `start_timestamp`, `end_timestamp` | integer | seconds since 1970 | the span answered |
| `interval` | integer | 60, 1440 or 43200 | the interval asked, in minutes |

| `interval` | Span asked | Answer |
|---|---|---|
| 60 (hourly) | from a start inside a local day to the last second of a later local day, at most 8 days | 24 entries per local day from local midnight of the start's date, whatever the length of the day: the hour the clocks go back over is one entry, and the hour they jump forward over still has one. The device covers as many whole 24-hour days as `end_timestamp − start_timestamp` needs, so a span of 8 days that holds a 25-hour day counts one day too many and is refused with −1008; starting such a span as many hours later as its days run over 24 hours keeps it within the limit |
| 1440 (daily) | `start_timestamp` = `end_timestamp` = local midnight of the first day of a quarter | one entry per day from that date (Unconfirmed: up to the end of the quarter) |
| 43200 (monthly) | `start_timestamp` = `end_timestamp` = local midnight of 1 January | one entry per month from that date (Unconfirmed: up to December) |

Entries are dated in the time zone of the device (`region`), not in UTC.
Unconfirmed: what the device answers to a daily or monthly start that is not
the first day of a quarter or of a year (the entries may then be dated
wrong).

`get_power_data` with params
`{"start_timestamp": <s>, "end_timestamp": <s>, "interval": 5 | 60}`
answers the power of each 5-minute or hourly interval: `data` (array of
integers in W, −1 or null when the device has no reading for the interval),
`start_timestamp`, `end_timestamp` and `interval`. The timestamps are aligned
to 5 minutes or to an hour; a span of one hour at 5 minutes answers 12
entries. Unconfirmed: at most 144 entries are answered (12 hours at 5
minutes, 6 days hourly).

`get_electricity_price_config` answers the tariff set in the app:

| Member | JSON type | Meaning |
|---|---|---|
| `type` | string | `constant` seen; Unconfirmed: `time_of_use` for the other mode |
| `constant_price` | integer | price per kWh in hundredths of the currency (0, 150, 9000 seen; Unconfirmed scale) |
| `time_of_use_config.summer`, `.winter` | object | `onpeak`, `midpeak`, `offpeak` (integer prices), `period` (4 integers: Unconfirmed month and day bounds of the season), `weekday_config` and `weekend_config` (24 integers each: tariff of each hour) |

The S515D answers `get_energy_usage`, `get_emeter_data` and
`get_electricity_price_config` but not `get_current_power`: power comes
from `get_emeter_data.power_mw`.

### Choosing the reads

- Power: `get_emeter_data.power_mw` when answered, else
  `get_energy_usage.current_power` (mW), else `get_current_power.current_power`
  (W, coarser).
- Voltage and current: `get_emeter_data` only.
- Energy today and this month: `get_energy_usage.today_energy` and
  `month_energy` (prefer the `_mwh` members when present: they keep the
  fractions of a watt-hour).
- Energy since the last restart: `get_emeter_data.energy_mwh` (or
  `energy_wh`). It only grows while the device runs and starts again from 0
  when the device restarts (a power cut included): a `total_increasing`
  value, whose drop to 0 Home Assistant takes as a new meter cycle.
- Hourly, daily and monthly history (version 2): `get_energy_data`, the
  source for importing past energy as statistics.
- `get_device_usage.power_usage` gives the same energy over rolling 7-day and
  30-day windows; it is a statistic, not a meter.
- None of these devices reports a lifetime total that survives a restart.
  Unconfirmed: `today_energy` and `month_energy` reset at local midnight and
  on the first day of the month, as their names say. A Home Assistant energy
  sensor built on them must therefore be `total` with a `last_reset`, or
  `total_increasing` with the reset accepted, never a lifetime meter.

### Units and conversions

| Value | Device unit | Home Assistant unit | Conversion |
|---|---|---|---|
| power | mW (or W) | W | ÷ 1000 |
| voltage | mV | V | ÷ 1000 |
| current | mA | A | ÷ 1000 |
| energy | Wh (or mWh) | kWh | ÷ 1000 (or ÷ 1000000) |
| runtime | minutes | min | none |

Status in the integration: Not implemented.

## Protections

| Protection | Component | State | Settings | Models |
|---|---|---|---|---|
| Overheat | `overheat_protection` (some models report the state without the component) | `overheated` (boolean, older firmware) or `overheat_status` (string) in `get_device_info` | none | most plugs, sockets, switches and dimmers report one of the two; firmware 1.4.x of several plugs, S515D, KS240 and the strips' top level report neither (see [get_device_info](#identity-and-state-get_device_info)) |
| Overload (power protection) | `power_protection` | `power_protection_status` in `get_device_info` | `get_protection_power`: `enabled` (boolean), `protection_power` (integer, W, 0 to 2960 seen); `get_max_power`: `max_power` (integer, W, 1363 to 3981 seen) | P110, P110M, P115, P116M, EP25, KP125M, sockets of P210M, P304M, P316M |
| Over-current | `current_protection` | `overcurrent_status` in `get_device_info` | none known | same as overload, plus S515D |
| Charging protection | `charging_protection` | `charging_status` in `get_device_info` | none known | same as overload |

- Only `normal` was captured for the four status members. The other values
  are `overloaded` for `power_protection_status`, `cool_down` and
  `overheated` for `overheat_status`, `lifted` for `overcurrent_status` and
  `finished` for `charging_status`. An implementation treats any value other
  than `normal` as a problem and keeps the raw value for diagnostics.
  Unconfirmed: `finished` reports a charge that ended rather than a fault.
- When overload protection trips, `power_protection_status` reads
  `overloaded` until the device is switched on again. Unconfirmed: the device
  opens its relay, and it may refuse to close it again until the load is
  reduced or until the user acknowledges it in the app.
- `max_power` is the highest threshold the device accepts for
  `protection_power` (Unconfirmed); a threshold of 0 with `enabled` false
  means off, and a protection that was never set up answers no
  `protection_power`.
- Sockets of P210M and P304M also report `protection_enabled` and
  `protection_power` in their child list entry. The `get_protection_power`
  answer of a socket holds `enabled` and `protection_power` on P210M and
  P304M, but `protection_enabled` and `protection_power` on P316M. The
  P210M, P304M and P316M strips also answer `get_protection_power` at their
  top level, and the P316M `get_max_power`.
- Write: `set_protection_power` with the whole object read, its enable
  member changed (`enabled`, or `protection_enabled` where the answer holds
  that name, as on P316M sockets) and `protection_power` in W, from 0 to
  `max_power`.
- Charging protection (`charging_protection`, version 2) is expected to cut
  a charger once the battery is full, by watching the power fall
  (Unconfirmed); no setting is readable.

Status in the integration: Not implemented.

## Auto-off

The `auto_off` component turns the relay off a fixed time after it was turned
on, every time.

| Item | Fact |
|---|---|
| Read | `get_auto_off_config` (params `{"start_index":0}` accepted): `enable` (boolean), `delay_min` (integer, minutes; 120 seen everywhere except 20 on the TS15) |
| State while running | `get_device_info.auto_off_status` (`off` when idle) and `auto_off_remain_time` (seconds left) |
| Write | `set_auto_off_config` with `{"enable": <bool>, "delay_min": <minutes>}` |
| Models | every smart plug except the P100 and the P135, sockets of P210M, P300, P304M, P306 and P316M (not the EP40M or the P306 lamp output), the on/off wall switches (HS200, KS205, S500, S505, TS15); not the dimmers or the KS240 |
| Time left | the moment the relay will open is the time of the read plus `auto_off_remain_time` |

Status in the integration: Not implemented.

## Countdown

A countdown is a one-shot timer that sets the relay to a given state after a
delay.

| Item | Fact |
|---|---|
| Read | `get_countdown_rules` with params `{}` (`{"start_index":0}` is accepted too); a P110 refuses `null` params with −1008 |
| Members | `countdown_rule_max_count` (integer, always 1), `enable` (boolean), `rule_list` (array of at most one rule) |
| Rule | `id` (`C1`), `enable` (boolean), `delay` (integer, seconds, 1 to 86400 accepted: 300 seen on a P110, 120 on a bulb), `remain` (integer, seconds left; 0 seen on a rule that was not running), `desired_states` (`{"on": <bool>}`; Unconfirmed: also `brightness` on dimmers and lamp outputs) |
| Write | `add_countdown_rule` with `{"enable": true, "delay": <s>, "desired_states": {"on": <bool>}}`, answered with the `id` of the rule; `remove_countdown_rules` with `{"remove_all": true}`. Only one rule can be armed at a time and a second `add_countdown_rule` is refused while one is armed, so a new timer is set by removing the armed one first. Unconfirmed: `edit_countdown_rule` with the whole rule; errors −1901 to −1903 belong to this feature |
| Models | every device of this document, and each socket and child. Unconfirmed: the strips at their top level, which list the component but whose answer was never seen |

Status in the integration: Not implemented.

## Schedules and next event

| Item | Fact |
|---|---|
| Read | `get_schedule_rules` with params `{"start_index":0,"schedule_mode":""}` accepted; paged |
| List members | `enable` (boolean, all schedules on or off), `schedule_rule_max_count` (integer: 20 or 32 on plugs, 16, 24 or 32 on other devices), `start_index`, `sum`, `rule_list` |
| Rule | `id` (`S1`, `S2`, …), `enable` (boolean), `mode` (`repeat`, or `once` for a one-off rule), `week_day` (integer bit mask, bit 0 Sunday to bit 6 Saturday, 127 every day, 0 with `once`), `day`, `month`, `year` (integers: creation date, or the date of a one-off rule; a P110 ignores them in a write, so a write may send 1970-01-01), `s_type` (`normal` at a clock time, `sunrise` or `sunset` with `time_offset`; `normal` is the only value seen on plugs and switches, `sunset` on a bulb), `s_min` (integer, minutes after local midnight, 0 to 1439; 0 with `sunrise` or `sunset`), `time_offset` (integer, minutes relative to sunrise or sunset: 0 on plugs and switches, −30 seen on a bulb), `e_type` (`normal`), `e_min`, `e_action` (`none`: no end action), `desired_states` (`{"on": <bool>}`; Unconfirmed: plus `brightness` on dimmers) |
| Next event | `get_next_event` (params `{"start_index":0}` accepted): `id` (rule id), `type` (0 none, 1 scheduled), `s_time` (epoch seconds of the next action), `e_time`, `action` (−1 when none), `desired_states`. Most firmware answer an empty object `{}` when nothing is planned; a P100 answers `id` `"0"`, `type` 0 and `action` −1. Unconfirmed: error −1302 means the device could not compute it |
| Sun times | the `sunrise_sunset` component uses `latitude`, `longitude` and the time zone of `get_device_info` |
| Write | `add_schedule_rule` with the whole rule without `id`, answered with the `id` the device assigns; `edit_schedule_rule` with the whole rule and its `id`; `remove_schedule_rules` with `{"remove_all": true}`, or `{"remove_all": false, "rule_list": [{"id": "S1"}]}` for chosen rules. Errors −1802 (list full), −1803 (conflict) and −1805 (index error). Unconfirmed: `set_schedule_all_enable`, and errors −1801 (schedule error) and −1804 (not saved) |
| Models | every device, socket and child of this document. Unconfirmed: the strips at their top level, which list the component but whose answer was never seen |

Status in the integration: Not implemented.

## Away mode

The `antitheft` component switches the load on and off at random times
inside a window, to simulate presence.

| Item | Fact |
|---|---|
| Read | `get_antitheft_rules` (params `{"start_index":0}` accepted): `antitheft_rule_max_count` (1), `enable` (boolean), `rule_list` (empty on every observed device) |
| Rule | Unconfirmed: a start and end time of the same form as a schedule rule; no capture holds one |
| Write | Unconfirmed: `add_antitheft_rule`, `edit_antitheft_rule`, `remove_antitheft_rules`; errors −2001 to −2003 |
| Models | every device, socket and child of this document except the KS240 fan output. Unconfirmed: the strips at their top level, which list the component but whose answer was never seen |

Status in the integration: Not implemented.

## Status LED

| Item | Fact |
|---|---|
| Read | `get_led_info` (params `{}`) |
| `led_rule` | string: `always` (on), `never` (off), `night_mode` (off during the night window), `toggle` (seen on HS200 and HS220; Unconfirmed: the LED is lit while the load is off, as a locator), `auto` (KS240; Unconfirmed meaning) |
| `led_status` | boolean: the LED is lit now |
| `night_mode` | object: `night_mode_type` (`custom` or `sunrise_sunset`), `start_time` and `end_time` (integers, minutes after local midnight; Unconfirmed: for `sunrise_sunset` the computed sunset and sunrise), `sunrise_offset` and `sunset_offset` (integers, minutes; 0 to 62 and 0 seen) |
| `bri_config` | object on newer firmware: `bri_type` (`overall`), `overall_bri` (integer, %, 50 seen) |
| Write | `set_led_info` with the whole object read and `led_rule` changed, so that `night_mode` and `bri_config` are kept. Unconfirmed: whether a partial object holding `led_rule` alone is accepted |
| Models | every device of this document (component `led` version 1, 2 on KS240, 3 on HS200 and HS220) |

For a Home Assistant switch, on means `always` and off means `never`; a
device in `night_mode` or `toggle` reads as on, and switching it on again
should not erase that choice: an implementation keeps the last non-`never`
rule and writes it back.

Status in the integration: Not implemented.

## Power-on state after an outage

The `default_states` component decides the state of the relay when power
returns. It is reported inside `get_device_info.default_states` and written
with `set_device_info`.

| Form | Members | Values | Models |
|---|---|---|---|
| Plugs, switches, sockets | `type`, `state.on` | `type`: `last_states` (restore) or `custom`; with `custom`, `state.on` gives the state. Firmware 1.4.x of EP25, KP125M, P110 EU, P116M and P125M send `type` alone with `last_states`, and so does the S500D | plugs, on/off switches, strip sockets |
| Dimmers, KS240 children | `type`, `re_power_type`, `re_power_type_capability` | `type`: `last_states`; `re_power_type`: `always_off`, `always_on` or `last_states`; `re_power_type_capability` lists the three accepted values | HS220 hw 3.26, KS225, P135, S505D, S515D, KS240 outputs |
| KS240 fan | adds `re_power_fan_speed` | integer, 1 seen; Unconfirmed: 1 to 4, the speed restored with `always_on` | KS240 fan, firmware 1.0.7 only |
| P306 lamp output | `re_power_type`, `brightness.type`, `brightness.value` | `last_states`; brightness 100 seen (Unconfirmed: 1 to 100) | P306 sub-bulb |

Write: `set_device_info` with `{"default_states": {"type": "custom", "state": {"on": false}}}`
(plugs) or `{"default_states": {"re_power_type": "always_on"}}` (dimmers).
Unconfirmed: whether the device accepts a partial `default_states` object or
needs the whole one.

Status in the integration: Not implemented.

## Child protection

No plug, strip, switch or dimmer of this document negotiates the
`child_protection` component or reports a `child_protection` member: their
buttons cannot be locked from the network. Physical lock is a feature of the
KE100 and KE110 valves (see [hub-children.md](hub-children.md)).

Status in the integration: Not implemented (no device of this document has
the feature).

## Firmware, Wi-Fi, cloud, Matter and HomeKit

| Read | Members | Notes |
|---|---|---|
| `get_latest_fw` | `need_to_upgrade` (boolean), `fw_ver` (string), `fw_size` (integer, bytes), `release_date` (string, date of the release), `release_note` (string, may be empty), `type` (integer 0 to 3: Unconfirmed urgency), `hw_id`, `oem_id` | firmware offered by the cloud; an implementation compares `fw_ver` with `get_device_info.fw_ver` |
| `get_fw_download_state` | `status` (integer: 0 idle, 1 or 2 downloading, 3 downloaded and installing, a negative value when the update failed), `download_progress` (integer, %, 0 to 100), `reboot_time` (integer, seconds: 5 or 10), `upgrade_time` (integer, seconds the install takes), `auto_upgrade` (boolean) | progress of an upgrade |
| `get_auto_update_info` | `enable` (boolean), `time` (integer, minutes after midnight: 180 or 300), `random_range` (integer, minutes: 120) | automatic night upgrade |
| `get_wireless_scan_info` | `ap_list[]` of `{ssid (Base64), bssid, channel, cipher_type (0 to 2), key_type (none, wpa_psk, wpa2_psk, wpa3_sae), signal_level (1 to 3)}`, `wep_supported`, `start_index`, `sum` | networks seen; paged; only useful during setup |
| `get_connect_cloud_state` | `status` (integer: 0 on most devices; 1 on P110 EU 1.2.3, P110M 1.2.3, P115 EU, P300 1.0.7 and S505D 1.1.0; 2 on P300 1.0.13; −1001 on P100 1.1.3. Unconfirmed: 0 means connected, and the meaning of the others) | cloud connection; not answered by KP125M 1.1.3 |
| `get_matter_setup_info` | `setup_code` (11 digits), `setup_payload` (Unconfirmed: the `MT:` text of the QR code) | Matter models (EP40M, KP125M, KS205, KS225, P110M, P116M, P125M, P135, P210M, P304M, P316M, S505D, S515D, TS15); secret: never logged or shown in diagnostics |
| `get_homekit_info` | `mfi_setup_code`, `mfi_setup_id`, `mfi_token_token`, `mfi_token_uuid` | EP25, P300, P306, KS240; secret |
| `get_inherit_info` | `inherit_status` (boolean), or success without `result` | dimmers; settings inherited from a replaced device (Unconfirmed) |

Firmware install: `fw_download` with no params starts the download and
install of the firmware `get_latest_fw` offers; the device then reports
progress in `get_fw_download_state`, installs and restarts by itself, and
does not answer while it restarts. Auto-update write: `set_auto_update_info`
with the whole object read and `enable` changed.

Status in the integration: Not implemented for these devices. The update
entity of the integration (`update.py`) serves cameras, chimes, SMART hubs
and the devices paired with a hub; for a hub and its children it reads
`get_latest_fw`, `get_fw_download_state` and `get_auto_update_info` and
installs with `fw_download`, the same requests a plug is expected to
answer.

## Power strips and their sockets

A smart power strip is a parent device with the `child_device` and
`control_child` components. Each socket is a child with its own
`device_id`, name, state, timers, schedules and, on P210M, P304M and P316M,
its own energy meter. The strip itself has no relay state.

### Listing the sockets

`get_child_device_list` (params `{"start_index":0}`) answers
`child_device_list`, `start_index` and `sum` (2 to 6). Each entry carries the
whole state of the socket, so one read of the list refreshes every socket's
on/off state:

| Member | JSON type | Unit, range, enumeration | Meaning |
|---|---|---|---|
| `device_id` | string | opaque, 40 or more characters | address of the socket in `control_child` |
| `original_device_id` | string | 40 hexadecimal digits | `device_id` of the strip |
| `category` | string | `plug.powerstrip.sub-plug`, `plug.powerstrip.sub-bulb` | kind of output |
| `type` | string | `SMART.TAPOPLUG`, `SMART.KASAPLUG`, `SMART.TAPOBULB` | family of the output |
| `model`, `hw_ver`, `fw_ver`, `hw_id`, `fw_id`, `oem_id` | string | same as the strip | identity, shared with the strip |
| `mac` | string | 12 hexadecimal digits, no separator | Unconfirmed: the MAC of the strip |
| `position` | integer | 1 to 6 (5 for the P306 lamp output) | physical position on the strip |
| `slot_number` | integer | 2 to 6 | number of outputs of the strip |
| `nickname` | string | Base64 | name of the socket |
| `avatar` | string | `""`, `house`, `plug`, `tape_lights`, `usb`, `bedside_lamp_1` | icon |
| `device_on` | boolean | | socket powered |
| `on_time` | integer | seconds | time since the socket was switched on |
| `is_usb` | boolean | `false`, and `true` on one P306 socket | the output is a USB port (EP40M, P210M, P304M, P306, P316M) |
| `on_off` | integer | 0 or 1 | Unconfirmed: same as `device_on`; seen on the P316M |
| `default_states` | object | `type` `last_states` or `custom`, `state.on` (P300) | power-on state |
| `auto_off_status`, `auto_off_remain_time` | string, integer | `off`; seconds | auto-off timer (P210M, P300, P304M, P306, P316M) |
| `overheat_status` | string | `normal` seen; the other values are in [Protections](#protections) | (EP40M, P210M, P300, P304M, P306, TP25) |
| `overcurrent_status`, `power_protection_status`, `charging_status` | string | `normal` seen; the other values are in [Protections](#protections) | (P210M, P304M, P316M) |
| `protection_enabled`, `protection_power` | boolean, integer | W | overload protection of the socket (P210M, P304M) |
| `status_follow_edge` | boolean | `true` | Unconfirmed meaning |
| `bind_count` | integer | 1 | Unconfirmed meaning |
| `region`, `latitude`, `longitude`, `has_set_location_info` | | | copied from the strip |
| `brightness` | integer | %, 100 seen (Unconfirmed: 1 to 100) | P306 lamp output only |

`get_child_device_component_list` (params `{"start_index":0}`) answers
`child_component_list`: one `{"device_id":..., "component_list":[{"id":...,"ver_code":...}]}`
per socket. Join the two lists by `device_id`, never by position.

Socket components:

| Component | EP40M | P210M | P300 | P304M | P306 sockets | P306 lamp output | P316M | TP25 |
|---|---|---|---|---|---|---|---|---|
| `antitheft`, `countdown`, `schedule`, `default_states`, `device`, `time`, `device_local_time`, `firmware`, `cloud_connect`, `iot_cloud`, `quick_setup`, `sunrise_sunset`, `synchronize`, `account` | yes | yes | yes | yes | yes | yes | yes | yes |
| `auto_off` | — | yes | firmware 1.0.15 only | yes | yes | — | yes | — |
| `energy_monitoring`, `power_protection`, `charging_protection`, `current_protection` | — | yes | — | yes | — | — | yes | — |
| `overheat_protection` | yes | — | yes | yes | yes | yes | — | yes |
| `auto_light_control` | — | — | — | — | yes | yes | — | — |
| `brightness` | — | — | — | — | — | yes | — | — |
| `localSmart` | — | yes | — | yes | yes | yes | yes | — |

### Addressing a socket

Every per-socket read and write is relayed by the strip:

```json
{"method":"control_child","request_time_milis":1797638400123,"terminal_uuid":"ASNFZ4mrze8BI0VniavN7w==","params":{"device_id":"0123456789ABCDEF0123456789ABCDEF0123456701","requestData":{"method":"set_device_info","params":{"device_on":true}}}}
```

```json
{"error_code":0,"result":{"responseData":{"error_code":0}}}
```

- Several reads for one socket travel as one inner `multipleRequest`:
  `"requestData":{"method":"multipleRequest","params":{"requests":[{"method":"get_energy_usage"},{"method":"get_emeter_data"}]}}`;
  the answer is under `result.responseData.result.responses`, matched by
  `method`.
- One `control_child` addresses one socket; sockets cannot be combined in one
  relay, but several `control_child` requests can travel in one outer
  `multipleRequest` of the strip (Unconfirmed: the outer batch then holds
  several sub-requests with the same method name `control_child`, which a
  client cannot match by name; send them one by one).
- Unconfirmed: a paged list asked through the relay is not continued; ask
  the socket for small lists only.
- Methods answered by each socket through the relay: `component_nego`,
  `get_device_info`, `get_device_usage`, `get_countdown_rules`,
  `get_schedule_rules`, `get_next_event`, `get_antitheft_rules`,
  `get_connect_cloud_state`, and where the components allow
  `get_auto_off_config`, `get_energy_usage`, `get_current_power`,
  `get_emeter_data`, `get_emeter_vgain_igain`, `get_electricity_price_config`,
  `get_protection_power`, `get_max_power`. P304M sockets on firmware 1.0.3
  answer neither `get_emeter_data` nor `get_emeter_vgain_igain`; on 1.4.2
  they answer `get_emeter_data`, `get_energy_data` and `get_power_data`
  (Unconfirmed: `get_emeter_vgain_igain`).

### Per-socket energy

On P210M, P304M and P316M each socket answers the energy reads of
[Energy and power monitoring](#energy-and-power-monitoring). Observed:
`get_energy_usage` without `current_power` on sockets (power comes from
`get_emeter_data.power_mw` or `get_current_power`), `get_emeter_data` with
voltage around 120 V on US strips, `get_max_power` 1644 to 3252 W per socket.
The P316M strip itself also answers `get_energy_usage`, `get_current_power`,
`get_emeter_data` and `get_max_power`, which give totals of the strip
(Unconfirmed: that they are the sum of the sockets).

### P306 lamp output and USB sockets

The P306 has four sockets (`plug.powerstrip.sub-plug`, one of them reported
with `is_usb: true` and `avatar` `usb`) and a fifth output of category
`plug.powerstrip.sub-bulb` and type `SMART.TAPOBULB`, at position 5, with
`brightness` (100 seen; Unconfirmed: 1 to 100), `default_states.brightness`
and the `auto_light_control` component. Unconfirmed: the physical role of that output
(a built-in night light or a dimmable socket); it is best exposed as a light
with brightness only. See [lighting.md](lighting.md).

### Strip-level features

The strip answers `get_device_info` (identity, Wi-Fi, no `device_on`),
`get_led_info`, `get_device_time`, `get_latest_fw` (not P300 1.0.7 and
1.0.13), `get_fw_download_state`, `get_auto_update_info`,
`get_wireless_scan_info`, `get_connect_cloud_state`, `get_matter_setup_info`
(EP40M, P210M, P304M, P316M), `get_homekit_info` (P300 1.0.15, P306) and
`get_device_usage` (time only; energy on P210M and P304M; not answered by the
P316M). The P210M, P304M and P316M strips also answer
`get_electricity_price_config` and `get_protection_power`, the P210M and
P316M `get_emeter_vgain_igain`. Unconfirmed: the strip answers its own
`get_schedule_rules`, `get_countdown_rules` and `get_antitheft_rules`; it
lists the components, but no answer of the strip itself was seen. The LED,
the firmware and the Wi-Fi belong to the strip, not to the sockets.

Status in the integration: Not implemented.

## Wall switches

### Smart dialect

The S500, S505, TS15, KS205 and HS200 hardware 5.26 are on/off in-wall
switches. They answer the plug requests (on/off, auto-off with `delay_min`
20 to 120 minutes, countdown, schedules, away mode, LED, power-on state) with
these differences:

| Item | Fact |
|---|---|
| Energy | none |
| Overheat | `overheated` (KS205 1.0.2, S500, S505) or `overheat_status` (HS200 1.0.3, KS205 1.1.0, TS15); neither on HS200 1.4.0 |
| LED rules | `always`, `never`, `night_mode`; `toggle` seen on HS200 (Unconfirmed: lit while the load is off) |
| `delay_action` | version 1 (version 2 on HS200): Unconfirmed: a delayed action triggered from the paddle; no read was observed |
| `smart_switch` | HS200 only, with `get_device_info.smart_switch_state` (boolean, `false` seen). Unconfirmed: a mode where the paddle only sends an event and keeps the load powered (for smart bulbs) |
| Matter | KS205, S505, TS15 |

The paddle changes `device_on`. Unconfirmed: nothing is pushed to the
client, and wall switches may ignore the paddle briefly while answering a
request; a refresh interval of 30 seconds or more keeps that unnoticeable.

### Battery-free wall switches (hub children)

The S210 (one gang) and S220 (two gangs) are sub-GHz children of an H100 or
KH100 hub, category `subg.plugswitch.switch`. They are described in
[hub-children.md](hub-children.md).

### Legacy IOT dialect

HS200 hardware 1 to 5, HS210 (three-way) and KS200 are on/off switches;
KS200M adds a motion sensor and an ambient light sensor. See
[Legacy IOT dialect](#legacy-iot-dialect).

Status in the integration: Not implemented.

## Dimmers

### Smart dialect

S500D, S505D, S515D (in-wall), P135 (plug-in), KS225 and HS220 hardware 3.26
(in-wall) are dimmers. Besides the plug requests (on/off, countdown,
schedules, away mode, LED, power-on state; no `auto_off`) they expose:

| Feature | Component | Read | Members | Write |
|---|---|---|---|---|
| Brightness | `brightness` | `get_device_info` | `brightness` (integer, %, 5 to 100 seen; 1 to 100 accepted per presets) | `set_device_info` `{"brightness": 1..100}`; Unconfirmed: whether setting a level also turns the load on, or whether `device_on: true` must be sent with it |
| Gentle on and off | `on_off_gradually` version 2 | `get_on_off_gradually_info` (params `{}`) | `on_state` and `off_state`, each `{enable (boolean), duration (integer, seconds: 1 to 3 seen, 1 to 5 on KS240), max_duration (integer, 60; absent on S500D)}` | `set_on_off_gradually_info` with `{"on_state": {"enable": <bool>, "duration": <s>}}` and, in a separate request, `{"off_state": {...}}`; Unconfirmed: both in one request |
| Presets | `preset` version 1 | `get_preset_rules` | `brightness`: array of 5 integers (1 to 100), the levels of the five preset buttons of the app | `set_preset_rules` with `{"brightness": [...]}`, the whole array with one level changed |
| Power-on state | `default_states` | `get_device_info` | `re_power_type` (`always_off`, `always_on`, `last_states`), `re_power_type_capability`, `type` (`last_states`) | `set_device_info` |
| Calibration | `dimmer_calibration` version 1 (2 on S505D) | none observed | Unconfirmed: minimum level and bulb type set during calibration in the app | none known |
| Custom action | `dimmer_custom_action` (HS220 hw 3.26, S515D) | none observed | Unconfirmed: action of a double press or long press | none known |
| Inherited settings | `inherit` | `get_inherit_info` | `inherit_status` (boolean) or success without result | none |
| Satellite | `satellite_check` (S515D) | none observed | Unconfirmed: presence of a companion remote switch | none known |
| Energy | `energy_monitoring` (S515D) | `get_energy_usage`, `get_emeter_data`, `get_electricity_price_config`, `get_emeter_vgain_igain` | as plugs (no `get_current_power`) | none |
| Over-current | `current_protection` (S515D) | `get_device_info.overcurrent_status` | `normal` | none |
| Accessory battery | none (P135) | `get_device_info.accessory_at_low_battery` | boolean | none |

Notes:

- A dimmer is a light for Home Assistant: on/off plus brightness, with a
  transition equal to the gentle on/off duration when enabled. The smart
  dialect has no per-request transition for dimmers (Unconfirmed: a
  `transition` member in `set_device_info` as on bulbs).
- Observed durations stay between 1 and 5 seconds. Unconfirmed: `max_duration`
  60 means the device accepts up to 60 seconds of fade.

### Legacy IOT dialect

HS220 hardware 1 and 2, KS220, KS220M, KS230, KP405 and ES20M speak the IOT
dialect; see [Legacy IOT dialect](#legacy-iot-dialect).

Status in the integration: Not implemented.

## KS240 fan and light control

The KS240 is one wall plate with two outputs: a ceiling fan speed control and
a light dimmer. On the network it is one device of family
`SMART.KASASWITCH` with `child_device` and `control_child`, whose
`get_child_device_list` answers two children (`sum` 2). The parent has no
`device_on`; its `get_device_info` carries identity and Wi-Fi only. Its LED
rule is `auto`. It negotiates `homekit`.

### Fan output (`kasa.switch.outlet.sub-fan`)

| Member | JSON type | Unit, range, enumeration | Meaning |
|---|---|---|---|
| `device_on` | boolean | | fan running |
| `fan_speed_level` | integer | 1 to 4 (1, 3 and 4 seen) | speed, 1 slowest |
| `fan_sleep_mode_on` | boolean | | sleep mode: Unconfirmed behaviour (expected: lowest speed, LED off) |
| `default_states` | object | `re_power_type` (`last_states` seen; capability `always_off`, `always_on`, `last_states`), `re_power_fan_speed` (1 seen); firmware 1.0.7 only | power-on state and speed |
| `overheat_status` | string | `normal` | |
| `avatar` | string | `ceiling_fan`, `switch_ks240` | |
| `gc`, `la`, `lo` | integer | `gc` 1 (firmware 1.0.5 and 1.0.7); Unconfirmed: `la` and `lo` location | Unconfirmed meaning of `gc` |

Components: `fan_control`, `countdown`, `schedule`, `overheat_protection`,
`default_states`, `device`, `firmware`, `time`, `cloud_connect` and the
setup components; no `antitheft`. Writes: `set_device_info` relayed to the
fan child with `{"device_on": false}` to stop it,
`{"device_on": true, "fan_speed_level": 1..4}` to run it at a speed, and
`{"fan_sleep_mode_on": <bool>}`. Unconfirmed: whether `fan_speed_level` 0 is
accepted as off, and whether `fan_speed_level` alone turns the fan on.

### Light output (`kasa.switch.outlet.sub-dimmer`)

| Member | JSON type | Unit, range, enumeration | Meaning |
|---|---|---|---|
| `device_on` | boolean | | light on |
| `brightness` | integer | %, 1 to 100 | level |
| `fade_on_time`, `fade_off_time` | integer | seconds, 1 to 5 seen | fade durations |
| `max_fade_on_time`, `max_fade_off_time` | integer | seconds, 60 | upper bounds |
| `gradually_on_mode`, `gradually_off_mode` | integer | 0 or 1 | fade enabled |
| `preset_state` | array of 5 `{brightness}` | 1 to 100 (1, 25, 50, 75, 100 seen) | the five presets |
| `led_off` | integer | 0 | Unconfirmed meaning |
| `on_off` | integer | 0 or 1 | Unconfirmed: same as `device_on` |
| `default_states` | object | `re_power_type` (`always_off` seen), `re_power_type_capability`, `type` `last_states` | power-on state |

Components: `brightness`, `dimmer_calibration`, `on_off_gradually`
(`get_on_off_gradually_info`: `on_state` and `off_state` with `duration` 1
to 5 and `max_duration` 60), `preset` (`get_preset_rules`: `brightness`
array of 5), `countdown`, `schedule`, `antitheft`, `overheat_protection`.
Writes: `set_device_info` relayed to the dimmer child with `device_on` and
`brightness`.

Status in the integration: Not implemented.

## Legacy IOT dialect

The first-generation Kasa plugs, strips, switches and dimmers speak the IOT
dialect, over the XOR channel on TCP port 9999 or, on firmware that moved to
it, over KLAP on HTTP port 80 (version 1 without `lv`, version 2 with `lv` 2
or `new_klap: 1`). The dialect itself is described in
[../protocols/requests.md](../protocols/requests.md); this section gives what
these devices answer.

### Request and answer

- A request is one JSON object `{"<module>":{"<command>":<arguments>}}`, with
  `{}` when there are no arguments: `{"system":{"get_sysinfo":{}}}`.
- Several modules and commands can be merged into one object and are answered
  together: `{"system":{"get_sysinfo":{}},"emeter":{"get_realtime":{}}}`.
- The answer mirrors the request:
  `{"system":{"get_sysinfo":{...,"err_code":0}}}`. A non-zero `err_code`
  (with `err_msg`) can appear at command or at module level; a module the
  device does not have answers
  `{"<module>":{"err_code":-1,"err_msg":"module not support"}}` (HS100,
  HS103, HS105, HS107, HS200, HS210, HS220, HS300, KP400).
- A socket of a strip is addressed by adding a top-level member next to the
  module:
  `{"context":{"child_ids":["<socket id>"]},"system":{"set_relay_state":{"state":1}}}`
  (the write `set_relay_state` with `state` 1 or 0 is described below).
- There is no envelope, no batch method and no paging.

### Limits

| Limit | Value |
|---|---|
| Answer size | Unconfirmed: devices cannot build large answers, and some answer an HTML page instead of the result when the answer would pass about 4 KiB. Keep a merged query under an estimated 16384 bytes in general, and under 2048 bytes over KLAP. Estimates: 1024 bytes for `get_sysinfo`, 256 per additional module, 2048 for usage statistics |
| First contact | send `{"system":{"get_sysinfo":{}}}` alone: some devices crash when asked for a module they do not have |
| Optional modules | Unconfirmed: probe each once without retry; a timeout means the module is absent |
| Retries | three, with a one-second pause after a timeout only |
| XOR channel | Unconfirmed: one connection at a time; a refused connection means busy; try three times, two seconds apart |
| Concurrent requests | Unconfirmed: a strip with an energy meter per socket (HS300) needs one request per socket and copes badly with several at once; refresh the sockets in sequence, every 60 seconds or slower |
| Motion switches | Unconfirmed: KS200M, KS220M and ES20M lock up when polled too often, below a threshold that is not known; 30 seconds or slower is advised |

### get_sysinfo

`{"system":{"get_sysinfo":{}}}` answers the whole identity and state of the
device; it needs no account on the XOR channel.

Members seen in device answers (65 answers of this family): all the members
of the table below; `latitude` and `longitude` replace `latitude_i` and
`longitude_i` on a few older plugs, and `type` replaces `mic_type` on seven
of them.

| Member | JSON type | Meaning |
|---|---|---|
| `mic_type` or `type` | string | family, `IOT.SMARTPLUGSWITCH` (most firmware use `mic_type`, some older plugs `type`) |
| `model` | string | model with region, `HS110(EU)` |
| `mac` | string | MAC, colon separated |
| `deviceId` | string | 40 hexadecimal digits, stable identifier |
| `hwId`, `oemId`, `fwId` | string | 32 hexadecimal digits |
| `sw_ver` | string | firmware: version, then build after the first space (`1.2.5 Build 171213 Rel.101523`) |
| `hw_ver` | string | hardware revision |
| `alias` | string | name given in the app (plain text, not Base64) |
| `dev_name` | string | product description (`Smart Wi-Fi Plug`, `Smart Wi-Fi Dimmer`, `Wi-Fi Smart Light Switch`) |
| `feature` | string | colon-separated capabilities: `TIM` (timers), `ENE` (energy meter) |
| `relay_state` | integer | 1 on, 0 off (plugs and switches) |
| `on_time` | integer | seconds since the relay closed |
| `brightness` | integer | %, dimmers |
| `led_off` | integer | 1 when the LED is turned off |
| `rssi` | integer | dBm |
| `status` | string | `new` (not set up) or `configured` |
| `obd_src` | string | `tplink` or `apple` (set up through HomeKit) |
| `updating` | integer | firmware update in progress |
| `active_mode` | string | active timer kind: `none`, `schedule` or `count_down` seen |
| `next_action` | object | next scheduled action: `{"type": -1}` when none; otherwise `type` (1 schedule, 2 countdown), `action` (1 seen: switch on), `id` (rule id) and `schd_sec` (integer; Unconfirmed: seconds after local midnight) |
| `ntc_state` | integer | Unconfirmed meaning |
| `icon_hash` | string | icon |
| `latitude_i`, `longitude_i` (or `latitude`, `longitude`) | integer (or number) | location; sensitive |
| `children` | array | strips only: one `{id, alias, state, on_time, next_action}` per socket, `state` 1 on and 0 off |
| `child_num` | integer | number of sockets |
| `err_code` | integer | 0 |

### Modules these devices answer

| Module | Command | Answer | Devices |
|---|---|---|---|
| `system` | `get_sysinfo` | above | all |
| `emeter` | `get_realtime` | instantaneous power, voltage, current and total energy. Unconfirmed member names: either `power`, `voltage`, `current` (W, V, A, floats) and `total` (kWh), or `power_mw`, `voltage_mv`, `current_ma` and `total_wh` depending on hardware | HS110, KP115, KP125, EP25 hw 1 (`feature` `TIM:ENE`); each HS300 socket, with `context` |
| `schedule` | `get_rules`, `get_next_action` | schedule rules (`enable`, `rule_list`, `version`) and the next action (`{"type": -1}` when none) | all |
| `cnCloud` | `get_info` | cloud binding: `binded`, `cld_connection`, `server`, `username`, `fwDlPage`, `fwNotifyType`, `illegalType`, `stopConnect`, `tcspInfo`, `tcspStatus` | all |
| `homekit` | `setup_info_get` | HomeKit setup data | EP25 hw 1 |
| `smartlife.iot.dimmer` | `get_dimmer_parameters`, `get_default_behavior` (recent firmware) | dimmer tuning and power-on behaviour | HS220, KS220, KS220M, KS230, KP405, ES20M |
| `smartlife.iot.PIR` | `get_config`; `get_adc_value` | motion sensor settings and raw reading | ES20M, KS200M, KS220M (`get_adc_value` on ES20M and KS200M) |
| `smartlife.iot.LAS` | `get_config`; `get_current_brt`, `get_dark_status` | ambient light sensor settings, level and darkness flag | ES20M, KS200M, KS220M (the last two commands on ES20M and KS200M) |

Writes and statistics of the IOT dialect:

| Feature | Request |
|---|---|
| On/off | `{"system":{"set_relay_state":{"state":1}}}` (0 for off); with `context` for a socket |
| LED | `{"system":{"set_led_off":{"off":1}}}` |
| Restart | `{"system":{"reboot":{"delay":1}}}` |
| Dimmer level | `{"smartlife.iot.dimmer":{"set_brightness":{"brightness":50}}}` |
| Energy per day and month | `{"emeter":{"get_daystat":{"year":2026,"month":12}}}`, `{"emeter":{"get_monthstat":{"year":2026}}}` |
| Countdown | module `count_down` (a KP115 answers `countdown` with `module not support`): `get_rules` answers `rule_list` of `{id, name, enable, delay, act, remain}` (seconds); `add_rule` and `delete_all_rules`; delays of 1 to 86400 s accepted |
| Away mode | module `anti_theft`, command `get_rules` |

### Dimmer tuning (IOT)

`smartlife.iot.dimmer.get_dimmer_parameters` reports the settings the Kasa
app exposes for its dimmers:

| Member | Unit and range | Meaning | Write |
|---|---|---|---|
| `minThreshold` | %, 0 to 51 on a KS220 | lowest level the dimmer goes to, to avoid flicker | `calibrate_brightness` with `{"minThreshold": <n>}` |
| `fadeOnTime`, `fadeOffTime` | milliseconds | fade when switched from the app | `set_fade_on_time`, `set_fade_off_time` with `{"fadeTime": <ms>}` |
| `gentleOnTime`, `gentleOffTime` | milliseconds | fade when switched from the paddle | `set_gentle_on_time`, `set_gentle_off_time` with `{"duration": <ms>}` |
| `rampRate` | 10 to 50 on a KS220 (Unconfirmed unit) | speed of the level change while the paddle is held | `set_button_ramp_rate` with `{"rampRate": <n>}` |
| `bulb_type` | integer, 1 seen; absent on HS220 hardware 2.0 | Unconfirmed: the kind of bulb chosen during calibration | none known |

Every write goes to the module `smartlife.iot.dimmer`. Some firmware also
report `calibration_type` (0 or 1: KP405, KS220, KS230 hardware 2.0) and
`maxThreshold` (100 on KS230 1.1.4); Unconfirmed: their meaning.

`get_default_behavior` reports what the dimmer does when switched on by a
soft press (`soft_on`), a hard press (`hard_on`), a double press
(`double_click`) and a long press (`long_press`), each `{"mode": ...}`
(`last_status`, `gentle_on_off`, `instant_on_off`, `unknown`, and `none` on
the KS230). The ES20M reports `double_click` and `long_press` only.

### Motion and ambient light (IOT)

KS200M, KS220M and ES20M carry a passive infrared motion sensor and an ambient
light sensor. They control the load locally (motion turns the light on when it
is dark); a client reads:

| Value | Source | Unit and range | Write |
|---|---|---|---|
| Motion sensor enabled | `smartlife.iot.PIR.get_config.enable` | 0 or 1 | `set_enable` with `{"enable": 0 or 1}` |
| Motion range | `get_config.trigger_index` | 0 far, 1 mid, 2 near, 3 custom | `set_trigger_sens` with `{"index": 0, 1 or 2}` |
| Motion threshold | `get_config.array`, at `trigger_index` | the threshold of each range, `[80, 50, 20, 0]` seen; the fourth is the custom one | `set_trigger_sens` with `{"index": 3, "value": <0 to 100>}` |
| Inactivity timeout | `get_config.cold_time` | milliseconds, 15000 to 600000 seen | `set_cold_time` with `{"cold_time": <ms>}` |
| Raw sensor reading | `get_adc_value` | `value` only (the PIR module); `min_adc` and `max_adc` come from `get_config` (0 and 4095 seen) | none |
| Motion detected | computed from the raw reading, as below; no member holds it | boolean | none |
| Ambient light enabled | `smartlife.iot.LAS.get_config.devs[0].enable` | 0 or 1 | `set_enable` with `{"enable": 0 or 1}` |
| Ambient light level | `get_current_brt.value` | %, 0 to 100 | none |
| Dark | `get_dark_status.bDark` | 0 or 1 | none |

Each write goes to the module of its row (`smartlife.iot.PIR` or
`smartlife.iot.LAS`). Motion is computed from the raw reading: with
`mid` = ⌊|`max_adc` − `min_adc`| ÷ 2⌋ and `pir` = `mid` − `value`, the
percentage is `pir` ÷ (`mid` − `min_adc`) × 100 when `pir` is negative and
`pir` ÷ (`max_adc` − `mid`) × 100 otherwise; motion is seen while the sensor
is enabled and the absolute percentage passes 100 minus the threshold of the
selected range. Unconfirmed: that this matches the decision the device takes
to switch its load.

The motion state is only known by polling: no push is known on these
devices. Unconfirmed: they lock up when polled too often, which makes
motion a slow signal (one read every 30 seconds or more), unsuited to fast
automations.

Status in the integration: Not implemented (the IOT dialect is absent from
the client: `TapoKasaDialect` has no IOT member).

## Refresh plan and cost

Unconfirmed: nothing is pushed by these devices, so every state change,
including one made at the device or in the vendor app, is seen at the next
read. The plan below
keeps the number of requests low while giving a responsive switch.

| Data | Requests | Interval | Notes |
|---|---|---|---|
| On/off, on time, protections, brightness, Wi-Fi signal | `get_device_info` | 30 s (smart), 30 s (IOT, `get_sysinfo`) | the main read; one request |
| Power, voltage, current | `get_emeter_data` (or `get_current_power`), `get_energy_usage` | 30 s | same batch as `get_device_info`; one `multipleRequest` of up to five reads. No `get_emeter_data` on a P410M (see [Quirks and firmware differences](#quirks-and-firmware-differences)) |
| Usage statistics, price | `get_device_usage`, `get_electricity_price_config` | 15 min | slow-moving |
| Strip sockets | `get_child_device_list` | 30 s | one read covers every socket's state |
| Socket energy | one `control_child` per socket, inner `multipleRequest` of `get_emeter_data` where the socket answers it (`get_current_power` on P304M 1.0.3) and `get_energy_usage` | 60 s | 2 to 6 requests per cycle |
| Auto-off, countdown, schedules, next event, away mode | `get_auto_off_config`, `get_countdown_rules`, `get_schedule_rules`, `get_next_event`, `get_antitheft_rules` | 5 min, and right after a write | rarely change |
| Gentle on/off, presets, power-on state | `get_on_off_gradually_info`, `get_preset_rules` | 5 min, and right after a write | settings |
| LED | `get_led_info` | 1 h, and right after a write | LED queries can make a P100 crash |
| Firmware | `get_latest_fw`, `get_auto_update_info`, `get_fw_download_state` | 6 h; `get_fw_download_state` every 5 s during an install | `get_latest_fw` asks the cloud |
| Cloud state | `get_connect_cloud_state` | 15 min | |
| Components | `component_nego`, `get_child_device_component_list` | at setup and after a firmware change | |

After a write, read the written value back in the next cycle rather than
assuming it: the device may clamp or adjust a value it accepts (Unconfirmed
for each setting), and the state must match what the device reports.

## Quirks and firmware differences

- **Two units for power.** `get_current_power.current_power` is in watts,
  `get_energy_usage.current_power` in milliwatts, and `get_emeter_data.power_mw`
  in milliwatts.
- **`_mwh` members** appear on firmware 1.4.x (EP25 1.4.1, KP125M 1.4.1, P110
  EU 1.4.0, P116M 1.4.4) beside the Wh members, and on `get_device_usage` of
  EP25 1.4.1, KP125M 1.4.1 and P116M 1.4.4. P110M FR 1.4.1 has none.
- **Energy monitoring version 1** (P110 EU 1.0.7) carries hourly, daily and
  monthly history inside `get_energy_usage` (`past24h`, `past7d`, `past30d`,
  `past1y`), has no `electricity_charge` and does not answer
  `get_current_power`; version 2 moves the history to `get_energy_data` and
  `get_power_data` (see
  [History: get_energy_data and get_power_data](#history-get_energy_data-and-get_power_data)).
- **Overheat member.** Older firmware report `overheated` (boolean), newer
  `overheat_status` (string); no firmware reports both, and several 1.4.x
  firmware, the S515D, the KS240 and the strips' top level report neither.
- **P100.** No firmware seen has `auto_off` or `device_local_time`. Firmware
  1.1.3 has `countdown`, `device`, `firmware`, `quick_setup` and `schedule`
  version 1, no `default_states` and no `iot_cloud`, and puts usage
  statistics inside `get_device_info`.
- **P300 batches.** Unconfirmed: a P300 never answers a `multipleRequest`
  that holds both `get_child_device_component_list` and
  `get_child_device_list`, while each succeeds alone; asking them in separate
  requests avoids it.
- **Join by `device_id`.** Socket lists and component lists must be joined by
  `device_id`, never by position.
- **Incomplete pages.** `get_wireless_scan_info` can answer a page holding
  fewer elements than `sum` announces (1 of 19 seen on KS225 1.1.1 and P300
  1.0.15); a client
  must stop when a page is empty and keep what it has.
- **Methods that succeed without result.** Dimmers answer `get_inherit_info`
  with `error_code` 0 and no `result` (HS220, KS225, P135, S500D, S505D 1.1.0,
  S515D); S505D 1.4.0 answers `inherit_status`. `get_next_event` answers an
  empty object `{}` on most firmware when nothing is planned.
- **Base64 texts.** `nickname` and `ssid` are Base64 in the smart dialect;
  `alias` is plain text in the IOT dialect.
- **`model` without region.** `get_device_info.model` has no region; only the
  discovery answer carries it.
- **TPAP firmware.** See [Firmware that moves to TPAP](#firmware-that-moves-to-tpap).
- **IOT on KLAP.** HS100 hardware 4.1 and KS230 hardware 2.0 firmware 1.1.4
  speak the IOT dialect over KLAP and need the account. Some IOT devices on
  KLAP version 2 (KP303 hardware 2.0, HS200 hardware 5.0, HS210 hardware 3.0,
  HS220 hardware 3.0) answer the handshake with a proof built from the
  account e-mail, trimmed and in lower case, and the password `kasaSetup`
  rather than the account password. Some IOT devices that announce KLAP
  (KS200M, HS210) still answer the XOR channel without authentication.
- **P410M feeding power back.** Four P410M plugs measuring a solar feed-in
  answered `get_emeter_data` with JSON that cannot be parsed: `energy_mwh`
  held text that is not a number (`/.0*./-`) beside a negative `power_mw`
  (−507062) and a negative `energy_wh` (−1206). On the same plugs
  `get_energy_usage` and `get_current_power` stay valid and carry the signed
  power (−19231 mW and −19 W on P410M EU hardware 1.0 firmware 1.4.4). A
  client reads power from those two on a P410M and does not ask it
  `get_emeter_data`, or treats a parse failure of that answer as the absence
  of voltage and current rather than of the whole batch. Unconfirmed: the
  firmware of the plugs whose answer broke, and whether it breaks while the
  power flows the usual way.
- **LED reads on the P100.** LED queries can make a P100 crash, so
  `get_led_info` is read at most hourly and after a write to the LED.
- **Session lifetime shorter than announced.** Unconfirmed: an HS200 US
  hardware 5.0 firmware 1.1.2 (KLAP, not bound to an account and used with a
  blank account) ends its KLAP session 300 seconds after the handshake,
  although its answer to `handshake1` announces `TIMEOUT=86400`; the next
  request gets HTTP 403 with an empty body, and a new handshake succeeds. A
  client treats a
  403 on an open session as an expired session (new handshake, then repeat
  the request) and not as refused credentials.
- **Periodic clock timeouts on P110M 1.4.3.** Unconfirmed: on P110M
  firmware 1.4.3 (and on an S505 on firmware 1.4.1), every 612 seconds the
  batch that holds `get_device_time` times out, then `get_device_time` asked
  alone times out while the other reads answer. P110M firmware 1.4.1 does
  not. A client keeps the other values of the cycle and marks only the clock
  as unavailable.
- **`200 OK` page after a brightness change (IOT on KLAP).** Unconfirmed: a
  KS230 US hardware 2.0 firmware 1.1.4 often answers the read that follows a
  brightness change with the 49-byte page
  `<html><body><center>200 OK</center></body></html>` instead of a KLAP
  message; the change itself is applied and the next read succeeds a few
  seconds later. A client retries that read after a short pause rather than
  reporting the device unavailable.
- **Offline socket or child.** Unconfirmed: a parent answers a write to an
  offline child only after a long delay; checking the child list before
  writing avoids the wait.

## Error codes

The full table is in [../protocols/requests.md](../protocols/requests.md).
The codes specific to the features of this document:

| Code | Meaning | Feature |
|---|---|---|
| 0 | success | all |
| −1001 | unspecified error (Unconfirmed: also used for a method the device does not have) | all |
| −1002 | unknown method | all |
| −1003 | JSON could not be decoded | all |
| −1008 | invalid parameters | all |
| −1301 | device error | device |
| −1302 | next event could not be computed | `get_next_event` |
| −1401, −1402 | firmware error, firmware version error | firmware |
| −1501 | login refused (AES transport) | login |
| −1601 to −1603 | time error, system time error, time not saved | clock |
| −1701, −1702 | Wi-Fi error, Wi-Fi operation not supported | Wi-Fi |
| −1801 to −1805 | schedule error, list full, conflict, not saved, index error | schedules |
| −1901 to −1903 | countdown error, conflict, not saved | countdown |
| −2001 to −2003 | away mode error, conflict, not saved | away mode |
| −2201, −2202 | statistics error, statistics not saved | usage and energy |
| −2301, −2302 | daylight-saving error, not saved | clock |
| 1003 | the transport does not know the credentials or the scheme; an HS200 1.4.0 announcing AES refuses the AES handshake with it, and firmware without TPAP answers the discover request of the TPAP login with it (L530 1.3.1) | login |
| 9999 | session expired: open a new session and repeat | transport |
| −2101 | locked after too many failed logins (TPAP; `error_info.lockedMinute`, `remainAttempts`) | login |
| −2203 | wrong credentials (TPAP) | login |
| −2402 | session invalid (TPAP) | transport |
| −1 with `module not support` | IOT module absent | IOT |

## What the integration does today

Version 0.0.1 refuses every device of this document that is reached
directly; the S210 and S220, paired with a hub, are served through the hub
(see [hub-children.md](hub-children.md)). The refusal is deliberate and
happens at identification, before any account is asked whenever the device
answers discovery.

| Step | Code | What happens to a plug, strip, switch, dimmer or fan control |
|---|---|---|
| Discovery | `client/probe.py`, `async_probe` and `_async_discover` | sends the TDP probe to the host on UDP 20002 and 20004 and the legacy datagram (`get_sysinfo` obfuscated with the autokey XOR) on UDP 9999, again at intervals until a description arrives. A host that answered only the legacy datagram at the end of an interval raises `TapoKasaUnsupportedError(scheme="xor")` at once; a device that answers both is taken from its TDP description |
| Family check | `client/probe.py`, `_identify` with `_FAMILY_PREFIX` | a family not starting with `SMART` (`IOT.SMARTPLUGSWITCH` of HS100 hardware 4.1 and KS230 hardware 2.0 on KLAP) raises `TapoKasaUnsupportedError` with the announced scheme |
| Scheme check | `client/probe.py`, `_identify` | a device outside `_CAMERA_FAMILIES` is accepted with the AES, KLAP or TPAP scheme (`_SMART_SCHEMES`); a TPAP offer the client cannot take (`offered_channel` in `client/tpap.py`: `pake` without 2, `pake` holding 0, a `tls` other than 0 and 1, or no usable port) raises `TapoKasaUnsupportedError(scheme="tpap")`, before the kind check. The `dac` and `noc` members take no part in the choice, as the client asks for no certificate: KP125M 1.4.1, P110M FR 1.4.1 and S505D 1.4.0 announce `dac` 1 and `noc` 1, their offer is taken at this step and they are refused at the kind check |
| Kind check | `client/device.py`, `device_kind` | a device of the smart dialect passes `_identify` with `TapoKasaDialect.SMART` whatever its scheme; `device_kind` accepts only a family ending in `HUB` or containing `CHIME` in that dialect and raises `TapoKasaUnsupportedError` for `SMART.TAPOPLUG`, `SMART.KASAPLUG`, `SMART.TAPOSWITCH` and `SMART.KASASWITCH` |
| Config flow | `config_flow.py`, `_async_identify` | calls `device_kind` right after the probe when the family is known, so the user step shows the error `unsupported_device` ("The device or its login scheme is not supported") and a DHCP discovery aborts with the same reason |
| Silent device | `client/probe.py`, `_async_probe_http` with `_async_probe_tpap`, `_async_probe_klap`, `_async_probe_aes` and `_async_probe_camera` | without a TDP answer the host is tried, in that order, with the discover request of the TPAP login on HTTP 80, the first KLAP exchange on HTTP 80 (`/app/handshake1`, 48-byte answer expected), the RSA key exchange of the AES passthrough on HTTP 80, and a camera login on HTTPS 443. A device of the smart dialect is then accepted with an unknown family, and refused at login: `async_connect` in `client/device.py` reads `_NEGOTIATIONS[TapoKasaDialect.SMART]` (`SMART_INFO`, which is `get_device_info`, `SMART_COMPONENTS`, which is `component_nego`, and `CHIME_PAIRS`, which is `get_pair_list`), `_info` calls `device_kind`, and `_error` in `config_flow.py` turns the error into `unsupported_device`. That path costs one login on the device. A host that answers none of the requests gives `cannot_connect`; a host that answers without being recognised gives `unsupported_device` |
| XOR-only IOT device | `client/probe.py`, `_async_discover` | never answers TDP; once it answers the legacy datagram on UDP 9999 (see [How the device answers discovery](#how-the-device-answers-discovery)), it is refused at discovery with `unsupported_device`, before any account. Only when the UDP answer does not reach Home Assistant (a routed network) are the HTTP requests above tried: nothing reachable gives `cannot_connect`, an answer that is not recognised gives `unsupported_device`. Unconfirmed: whether such a device listens on HTTP 80 or HTTPS 443 |
| DHCP | `manifest.json` | the host name matchers (`c[0-9][0-9][0-9]*_*`, `d[0-9][0-9][0-9]*_*`, `tc[0-9][0-9]*_*`, `td[0-9][0-9]*_*`, `h[2-9][0-9][0-9]*_*`, and `h1*` and `kh1*` bound to the MAC ranges of the smart hubs) target cameras, doorbells, the chime and hubs; none is meant for plugs, switches or dimmers, and none matches their host names: these devices announce host names that start with their model in lower case (`hs`, `kp`, `ks`, `ep`, `es`, `p1`, `p3`, `s5`, `tp` for plugs and switches; `kl`, `lb`, `l5`, `l9` for lights). Unconfirmed: what follows the model |
| Models | `client/models.py` | `TapoKasaDeviceKind` has `CAMERA`, `DOORBELL`, `HUB`, `CHIME` and the kinds of the sub-GHz devices paired with a hub (`MOTION_SENSOR`, `CONTACT_SENSOR`, `LEAK_SENSOR`, `CLIMATE_SENSOR`, `BUTTON`, `SWITCH`, `THERMOSTAT`, `ACCESSORY`); `TapoKasaDialect` has `CAMERA` and `SMART`; `TapoKasaEncryption` has `PASSTHROUGH`, `TPAP`, `KLAP`, `AES` |
| Platforms | `binary_sensor.py`, `button.py`, `camera.py`, `climate.py`, `event.py`, `light.py`, `media_player.py`, `number.py`, `select.py`, `sensor.py`, `siren.py`, `switch.py`, `update.py` | serve cameras, doorbells, chimes, hubs and the sub-GHz devices paired with a hub (the S210 and S220 switches included); `light.py` serves the lamps of cameras and doorbells only; there is no `fan` platform |

What already exists and can be reused:

- The smart dialect request layer (`client/protocol.py`, rules of
  `TapoKasaDialect.SMART`: batches of five, matching by method, fallback to
  single requests, `control_child` relay with `responseData`, paging by
  `start_index`).
- The KLAP transport, versions 1 and 2 (`client/klap.py`), and the AES
  secure passthrough of older firmware (`client/aes.py`).
- The TPAP transport and SPAKE2+ (`client/tpap.py`, `client/spake2p.py`),
  used by the camera dialect and by the smart hubs and the chime.
- The use the hubs and the chime make of `get_device_info`,
  `get_device_time`, `get_latest_fw`, `get_fw_download_state`, `fw_download`,
  `get_auto_update_info` and `device_reboot` (`client/catalog.py`,
  `button.py`, `update.py`, `switch.py`), which plugs are expected to answer
  the same way. Unconfirmed: that a plug answers these reads with the same
  members.

## Home Assistant entities an implementation would expose

Device registry layout:

- One device per plug, switch, dimmer or strip, identified by the MAC
  address (connection) and the `device_id`.
- One device per strip socket and per KS240 output, linked to its parent
  with `via_device`, named from the socket's `nickname`, identified by its
  `device_id`. The model and firmware are those of the parent.
- Unique ids derived from the config entry and the `device_id` plus a key,
  so that a firmware change or an address change keeps them.

### Main entities

| Platform | Key / translation key | Device types | Source | Write | Notes |
|---|---|---|---|---|---|
| switch | main entity (`_attr_name = None`) | plugs, sockets, on/off switches | `device_on` (`relay_state` or `state` on IOT) | `set_device_info {device_on}` | device class `outlet` for plugs and sockets, `switch` for wall switches |
| light | main entity | dimmers, KS240 light output, P306 lamp output | `device_on`, `brightness` | `set_device_info {device_on, brightness}` | colour mode `brightness`; brightness 1 to 100 % mapped to 1 to 255 |
| fan | main entity | KS240 fan output | `device_on`, `fan_speed_level` | `set_device_info` | `speed_count` 4; percentage = level × 25; preset mode `sleep` from `fan_sleep_mode_on` (or a separate switch) |
| binary_sensor | `motion` | KS200M, KS220M, ES20M | PIR state | none | device class `motion`; slow polling |

### Energy

| Platform | Translation key | Device class, state class, unit | Source | Category | Enabled |
|---|---|---|---|---|---|
| sensor | `power` | power, measurement, W | `power_mw` ÷ 1000, else `get_energy_usage.current_power` ÷ 1000, else `get_current_power` | none | yes |
| sensor | `voltage` | voltage, measurement, V | `voltage_mv` ÷ 1000 | none | yes |
| sensor | `current` | current, measurement, A | `current_ma` ÷ 1000 | none | yes |
| sensor | `energy_today` | energy, total, kWh, `last_reset` at local midnight | `today_energy_mwh` ÷ 10⁶ or `today_energy` ÷ 1000 | none | yes |
| sensor | `energy_this_month` | energy, total, kWh, `last_reset` at the first of the month | `month_energy_mwh` or `month_energy` | none | yes |
| sensor | `energy_since_restart` | energy, total_increasing, kWh | `get_emeter_data.energy_mwh` ÷ 10⁶ or `energy_wh` ÷ 1000 | diagnostic | no |
| sensor | `runtime_today` | duration, measurement, min | `today_runtime` | diagnostic | no |
| sensor | `runtime_this_month` | duration, measurement, min | `month_runtime` | diagnostic | no |
| sensor | `ambient_light` | none, measurement, % | `get_current_brt` | none | yes (IOT motion models) |

The daily and monthly counters reset; a `total_increasing` sensor would see
a decrease every midnight. Using `total` with `last_reset`, or importing the
history (`get_energy_data` on version 2, `past30d` and `past1y` on version
1, `get_device_usage`) as external statistics, keeps the energy dashboard
correct. `get_emeter_data.energy_mwh` only drops when the device restarts,
which a `total_increasing` sensor takes as a new meter cycle.

### Protections and state

| Platform | Translation key | Device class | Source | Category |
|---|---|---|---|---|
| binary_sensor | `overheated` | problem | `overheated` or `overheat_status` ≠ `normal` | diagnostic |
| binary_sensor | `overloaded` | problem | `power_protection_status` ≠ `normal` | diagnostic |
| binary_sensor | `overcurrent` | problem | `overcurrent_status` ≠ `normal` | diagnostic |
| binary_sensor | `charging_protection` | problem (the other value is `finished`; Unconfirmed: whether it marks a problem or a full battery) | `charging_status` | diagnostic |
| binary_sensor | `cloud_connection` | connectivity | `get_connect_cloud_state.status` = 0 | diagnostic |
| binary_sensor | `accessory_battery_low` | battery | `accessory_at_low_battery` (P135) | diagnostic |
| sensor | `on_since` | timestamp | read time − `on_time`; unknown while off | diagnostic, disabled |
| sensor | `auto_off_at` | timestamp | read time + `auto_off_remain_time` while running | diagnostic |
| sensor | `next_event` | timestamp | `get_next_event.s_time` | diagnostic, disabled |
| sensor | `signal_strength` | signal_strength, dBm | `rssi` | diagnostic, disabled |
| sensor | `signal_level` | none, 1 to 3 | `signal_level` | diagnostic |
| sensor | `ssid` | none | Base64-decoded `ssid` | diagnostic, disabled |

### Settings

| Platform | Translation key | Source | Write | Range | Category |
|---|---|---|---|---|---|
| switch | `led` | `led_rule` ≠ `never` | `set_led_info` (whole object) | | config |
| select | `led_mode` | `led_rule` | `set_led_info` | `always`, `never`, `night_mode`, `toggle`, `auto` as the device offers (translated states) | config |
| switch | `auto_off` | `get_auto_off_config.enable` | `set_auto_off_config` | | config |
| number | `auto_off_delay` | `delay_min` | same | 1 to 1440 min (Unconfirmed bounds) | config |
| switch | `power_protection` | `get_protection_power.enabled` | `set_protection_power` | | config |
| number | `power_protection_threshold` | `protection_power` | same | 1 to `max_power` W | config |
| select | `power_on_behavior` | `default_states` | `set_device_info` | `last_states`, `always_on`, `always_off` (from `re_power_type_capability` or from `type`/`state.on`) | config |
| switch | `gentle_on`, `gentle_off` | `on_state.enable`, `off_state.enable` | `set_on_off_gradually_info` with `on_state` or `off_state`, one per request | | config |
| number | `gentle_on_duration`, `gentle_off_duration` | `on_state.duration`, `off_state.duration` | same | 1 to `max_duration` s | config |
| select | `brightness_preset` | `get_preset_rules.brightness` | `set_device_info {brightness}` | the five levels | none |
| switch | `fan_sleep_mode` | `fan_sleep_mode_on` | `set_device_info` | | config |
| switch | `auto_update` | `get_auto_update_info.enable` | `set_auto_update_info` | | config |
| switch | `motion_sensor` | PIR enabled (IOT) | `smartlife.iot.PIR` `set_enable` | | config |
| select | `motion_range` | PIR range (IOT) | `smartlife.iot.PIR` `set_trigger_sens` with `{"index": 0}` (far), 1 (mid) or 2 (near) | `far`, `mid`, `near` | config |
| switch | `ambient_light_sensor` | LAS enabled (IOT) | `smartlife.iot.LAS` `set_enable` | | config |
| update | firmware | `get_latest_fw`, `get_fw_download_state` | `fw_download` | | config |
| button | restart | | `device_reboot {delay: 1}` | | config |

Not exposed as entities: schedules, countdown and away mode (lists of rules
that the vendor app edits; at most a diagnostic `next_event` sensor and a
switch for `get_schedule_rules.enable`), Matter and HomeKit setup codes
(secrets), the price settings, the meter calibration.

`PARALLEL_UPDATES`: 0 for the read-only platforms, 1 for the platforms that
write, since a device and its sockets share one connection.

## Implementation checklist

1. Client models (`client/models.py`): add the kinds (plug, strip, socket,
   switch, dimmer, fan) to `TapoKasaDeviceKind`; `TapoKasaEncryption`
   already has `AES`, `KLAP` and `TPAP`. Later, an `XOR` member with an
   `IOT` dialect for the first generation.
2. Transports: the KLAP, AES `securePassthrough` and TPAP transports exist
   (see [../protocols/transports.md](../protocols/transports.md) and
   [../protocols/tpap.md](../protocols/tpap.md)); later the XOR transport and
   the IOT request builder with its size budget.
3. Identification (`client/probe.py`, `_identify`): accept the families of
   this document with KLAP, AES and TPAP; keep refusing `IOT` until the IOT
   dialect exists; read `tpap` and `tpap_preferred` to prefer TPAP. A TPAP
   offer with `dac` 1 is already taken, and such plugs take the password
   login without device attestation (P110M US 1.4.4, P304M UK 1.4.2).
4. Kinds (`client/device.py`, `device_kind`): map the families and
   components to the new kinds; decide per feature from the components.
5. Negotiation (`_NEGOTIATIONS`): for the smart dialect read
   `component_nego` and `get_device_info`, and for a parent
   `get_child_device_list` and `get_child_device_component_list` in separate
   requests (Unconfirmed P300 quirk).
6. Catalogue (`client/catalog.py`): one query per read of this document,
   gated by component; relayed queries for sockets and KS240 outputs.
7. Platforms: main switch, light and a new fan platform; the energy, state
   and setting entities above with translation keys in `strings.json`,
   icons in `icons.json`, and the translations updated together.
8. Refresh: the plan of [Refresh plan and cost](#refresh-plan-and-cost), with
   per-read intervals.
9. DHCP: matchers for the host name prefixes of these devices (see
   [What the integration does today](#what-the-integration-does-today)).
10. Diagnostics: redact `ssid`, `nickname`, `latitude`, `longitude`, `ip`,
    `mac`, `device_id`, Matter and HomeKit codes.
11. Tests: hand-written answers of each kind (anonymised as in this
    document), one per firmware family difference listed in
    [Quirks and firmware differences](#quirks-and-firmware-differences).

## Unconfirmed points

Each point says what would confirm it.

- Models P125, P304 and P316: no answer observed; a discovery answer and a
  `component_nego` answer of each.
- The write methods still marked Unconfirmed (`edit_countdown_rule`,
  `set_schedule_all_enable`, the away-mode writes,
  `set_electricity_price_config`), and whether `set_on_off_gradually_info`
  takes `on_state` and `off_state` in one request: one captured exchange of
  the vendor app for each.
- `device_reboot` on plugs and switches: one request to a plug.
- Whether these devices ever need `set_device_time`.
- Meaning of `charging_status` `finished`, and the values of
  `auto_off_status` other than `off`: reads taken while each protection or
  timer is active.
- Whether overload protection keeps the relay open until the load drops or
  until the user acknowledges it in the app.
- Unit of `electricity_charge` and meaning of its first two elements, scale
  of `constant_price`, meaning of
  `period` and of the `time_of_use_config` arrays: reads after setting a
  known tariff in the app.
- Whether firmware that did not answer `get_emeter_data` in the observed
  answers refuse it: one request to each.
- `max_power` as the upper bound of `protection_power`: a write above it.
- Meaning of `saved_power`.
- Form of an away-mode rule: a rule created in the app.
- Whether `set_led_info` accepts a partial object.
- Whether `default_states` can be written partially.
- Meaning of `smart_switch` and `smart_switch_state`, `delay_action`,
  `dimmer_calibration`, `dimmer_custom_action`, `satellite_check`, `dc_state`,
  `cloud_proxy`, `bccp`, `status_follow_edge`, `bind_count`, `gc`, `led_off`
  and `on_off` on KS240 and P316M children, `inherit_status`.
- `get_connect_cloud_state.status` values 0, 1, 2 and −1001 (whether 0 means
  connected); `get_latest_fw.type`.
- Physical role of the P306 `plug.powerstrip.sub-bulb` output.
- Whether several `control_child` requests can share one outer
  `multipleRequest`.
- Whether setting `brightness` on a dimmer that is off turns it on; whether a
  per-request transition exists for dimmers.
- KS240 fan: whether `fan_speed_level` 0 is accepted as off, whether
  `fan_speed_level` alone turns the fan on, what sleep mode does.
- Charging protection behaviour.
- Firmware 1.4.x moving the P115 and other models to TPAP: discovery
  answers on those firmware.
- XOR-only IOT devices listening on HTTP 80 or HTTPS 443 (matters only when
  the legacy datagram does not reach Home Assistant: the flow then reports
  `cannot_connect` or `unsupported_device`).
- The answer of the discover request on a locked device (−2101), and
  whether that request counts towards the lockout: one exchange with each
  firmware.
- The SPAKE2+ credential of a device in setup mode (`pake` `[0]`).
- Factory accounts (blank, `kasa@tp-link.net`, `test@tp-link.net`): a login
  to a device never bound and to a bound one. Whether every device that
  accepts the account e-mail with `kasaSetup` announces `ANS`.
- `owner` as the MD5 of the user name; meaning of each `obd_src` value; AES
  session lifetime without `TIMEOUT`; whether a device checks
  `terminal_uuid`; the largest `multipleRequest` a device accepts; the error
  code of an unknown method (−1002, −1001 or −1008).
- The scale of `latitude` and `longitude`, the lowest accepted
  `brightness`: reads in those states.
- Meaning of the LED rules `toggle` and `auto`, and of the `sunrise_sunset`
  night window times.
- Whether a strip answers `get_schedule_rules`, `get_countdown_rules` and
  `get_antitheft_rules` at its top level; whether a socket `mac` is the
  strip's MAC; whether a paged list continues through the relay; whether a
  parent delays a write to an offline child; the P300 batch of both child
  lists.
- Whether any change is pushed to the client (a change at the device seen
  before the next read).
- The XOR channel limits of IOT devices.
- What follows the model in the host names these devices announce over
  DHCP.
- IOT dialect: member names of `emeter.get_realtime`, the unit of `rampRate`,
  the meaning of `ntc_state`, of `schd_sec` and of `bulb_type`: one capture
  of each answer on a real device.
- The session and clock quirks of HS200 hardware 5.0 1.1.2, P110M 1.4.3 and
  KS230 hardware 2.0 1.1.4 (see
  [Quirks and firmware differences](#quirks-and-firmware-differences)): a
  capture of the exchange on each.
- IOT motion switches: the polling interval below which they lock up.
- Wall switches ignoring the paddle while answering a request.

## Related documents

- [README.md](README.md) and [catalogue.json](catalogue.json): every model
  and its status.
- [lighting.md](lighting.md): bulbs, light strips, the P306 lamp output.
- [hubs.md](hubs.md) and [hub-children.md](hub-children.md): S210 and S220
  battery-free switches and their hub.
- [chimes.md](chimes.md): with the smart hubs, the smart-dialect devices the
  integration drives today.
- [../protocols/discovery.md](../protocols/discovery.md): TDP and legacy
  probes.
- [../protocols/transports.md](../protocols/transports.md): XOR, KLAP, AES.
- [../protocols/tpap.md](../protocols/tpap.md): SPAKE2+ login.
- [../protocols/requests.md](../protocols/requests.md): dialects, batches,
  child relay, error codes.
- [../reference/smart-components.md](../reference/smart-components.md):
  every smart component.
- [../integration/architecture.md](../integration/architecture.md): how the
  integration is built.
