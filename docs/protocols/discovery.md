# Discovery and identification

This document describes how a client finds a Tapo or Kasa device on the local
network and learns, before it holds any credential, which transport protects
the control channel of the device, which request dialect it speaks, which
login version it expects and on which TCP port it listens. It covers every
product line that answers on the local network: Tapo cameras, doorbells and
camera hubs (H200 family), the Tapo chime (D100C), the smart hubs (H100,
KH100, H110), Tapo and Kasa plugs, power strips, switches, dimmers, bulbs and
light strips, robot vacuums, and the first generation of Kasa devices that
still answer the legacy probe on UDP 9999. It describes the UDP discovery
protocol (request, answer, encryption of the answer, every member of the
answer), the legacy Kasa probe, how the connection parameters follow from an
answer, how a device is identified over TCP when UDP gets no answer, what a
client keeps once a device is set up, the DHCP host names, and how the
integration does each step today.

The transports chosen here are described in [transports.md](transports.md)
(legacy XOR, KLAP, AES secure passthrough over HTTP),
[camera-channel.md](camera-channel.md) (HTTPS control channel of cameras,
doorbells and camera hubs) and [tpap.md](tpap.md) (SPAKE2+ login). The
request dialects are described in [requests.md](requests.md). The
per-product consequences are in the [device catalogue](../devices/README.md).

## Contents

- [Overview](#overview)
- [UDP discovery on ports 20002 and 20004](#udp-discovery-on-ports-20002-and-20004)
- [From an answer to connection parameters](#from-an-answer-to-connection-parameters)
- [Legacy Kasa discovery on UDP 9999](#legacy-kasa-discovery-on-udp-9999)
- [Identification without UDP](#identification-without-udp)
- [What a client keeps after setup](#what-a-client-keeps-after-setup)
- [DHCP host names](#dhcp-host-names)
- [Sensitive members](#sensitive-members)
- [How the integration does it](#how-the-integration-does-it)
- [Test vectors](#test-vectors)
- [Unconfirmed points](#unconfirmed-points)

## Overview

Two UDP mechanisms exist, and neither needs any credential: a device answers
whoever asks. Credentials are only used later, by the first request sent over
the transport that discovery selected.

| | Legacy probe | Current probe |
|---|---|---|
| Destination UDP port | 9999 | 20002 and 20004 |
| Devices that answer | First generation of Kasa devices that still speak the legacy (IOT) dialect with XOR obfuscation: plugs, power strips, wall switches, dimmers, bulbs, light strips, Kasa cameras | Every Tapo device, the Kasa devices of the newer generations (smart dialect), and the first-generation Kasa devices whose firmware moved to KLAP |
| Request | 29 bytes of XOR-obfuscated JSON | 16-byte binary header followed by JSON carrying an RSA public key (501 bytes with a 2048-bit key) |
| Answer | XOR-obfuscated JSON holding the complete system information | 16-byte header followed by a JSON envelope |
| What the answer tells | Family, model, MAC address, alias, device id, firmware, current state | Family, model, MAC address, IP address, hashed identifiers, the scheme block of the management channel; cameras add firmware and hardware versions, name, login generations and an encrypted block |

Three ways lead to the connection parameters of a device:

1. UDP discovery, broadcast to find every device of a network segment, or
   sent to one address.
2. Identification over TCP, when UDP gets no answer: a few requests that
   need no credential tell the schemes apart, or, failing that, each known
   combination is tried with the credentials until one completes a first
   request.
3. Parameters stored when the device was set up, reused without sending
   anything over UDP.

```
                ┌──────────────────── UDP, no credential ────────────────────┐
 client ────────┤ legacy probe  -> host:9999  (first-generation Kasa)          │
                │ current probe -> host:20002 and host:20004 (all the others)  │
                └──────────────────────────────────────────────────────────────┘
 answers come back unicast, from the port the probe reached
        │
        ▼
 family, scheme, HTTPS flag, login version, port
        │
        ▼
 transport + dialect + TCP port  ──>  first request with credentials
```

### Status in the integration

| Feature | Status |
|---|---|
| Current probe sent to one host (ports 20002 and 20004) | Implemented |
| Current probe broadcast to a whole network | Not implemented: the integration only identifies the address the user typed or DHCP reported |
| Decryption of the encrypted block of camera answers | Not implemented: nothing in it is needed to choose the connection parameters |
| Legacy probe on UDP 9999 | Partially implemented: sent alongside the current probe, only to tell a first-generation Kasa device from a silent one, which is then refused as unsupported |
| Identification over TCP | Implemented: the TPAP `discover` request, the first exchange of a KLAP handshake, the AES key exchange and the first request of a camera login, in that order; the legacy XOR port is not tried |
| DHCP discovery of new devices and of address changes | Implemented, for cameras, doorbells, camera hubs, chimes and smart hubs by host name, and for every device already set up by MAC address |
| Storage of the connection parameters, and identification again when the device refuses its stored login scheme | Implemented |

The details are in [How the integration does it](#how-the-integration-does-it).

## UDP discovery on ports 20002 and 20004

### Addressing

- The probe is sent to UDP port 20002 and to UDP port 20004 of the target.
  Most devices answer on 20002. Battery cameras and doorbells keep 20004
  open while they sleep and answer there without waking up (see
  [Battery devices asleep](#battery-devices-asleep)).
- The target is either one IPv4 address, or a broadcast address
  (`255.255.255.255`, or a directed broadcast such as `192.0.2.255`) to
  reach every device of a segment. Devices answer a unicast probe and a
  broadcast probe alike.
- The answer is sent unicast to the source address and port of the probe,
  from the port the probe reached (20002 or 20004). A client can therefore
  use one socket bound to an ephemeral port for every probe and tell the
  answers apart by their source address and port.
- IPv4 only. No device is known to answer discovery over IPv6.
- Routers do not forward a broadcast, and firewalls between VLANs often drop
  UDP: across a routed network a device usually stays silent even to a
  unicast probe, while its TCP ports remain reachable. This is why
  [identification without UDP](#identification-without-udp) exists.
- Devices do not always answer on a congested Wi-Fi network; a client sends
  the probe several times.

### Datagram layout

A datagram is a 16-byte header followed by a payload. All integers are
unsigned and big-endian.

| Offset | Size | Field | Value in a probe | Value in an answer |
|---|---|---|---|---|
| 0 | 1 | Framing version | `0x02` | `0x02` |
| 1 | 1 | Message type | `0x00` | `0x00` |
| 2 | 2 | Operation | `0x0001` (probe) | `0x0001` |
| 4 | 2 | Length of the payload in bytes | `N` | length of the JSON that follows |
| 6 | 1 | Flags | `0x11` (decimal 17) for a probe that carries a key | `0x00` in captured answers |
| 7 | 1 | Reserved | `0x00` | `0x00` |
| 8 | 4 | Serial number | 4 random bytes, drawn anew for each discovery run | `0x00000000` in captured answers |
| 12 | 4 | Checksum | CRC-32, see below | CRC-32 |
| 16 | N | Payload | compact JSON, UTF-8 | JSON, UTF-8 |

Example of an answer header seen on a device: `02 00 00 01 01 5b 00 00 00 00
00 00 57 ce 76 f8` (version 2, type 0, operation 1, payload of 347 bytes,
flags 0, serial 0).

### Checksum

1. Build the header and the payload with the checksum field set to the
   placeholder `0x5A6B7C8D`.
2. Compute the CRC-32 of the whole datagram (16 + N bytes). It is the common
   reflected CRC-32: polynomial `0xEDB88320`, initial value `0xFFFFFFFF`,
   final XOR `0xFFFFFFFF` (the CRC of the ASCII text `123456789` is
   `0xCBF43926`).
3. Write the CRC, big-endian, over bytes 12 to 15.

Unconfirmed: whether a device stays silent when the checksum or the flags of
a probe are wrong. A capture of the answers to deliberately corrupted probes
would confirm it; until then a client sends exactly the frame above.

### Payload of the probe: an RSA public key

```json
{"params":{"rsa_key":"-----BEGIN PUBLIC KEY-----\n<base64, 64 characters per line>\n...\n-----END PUBLIC KEY-----\n"}}
```

- `params.rsa_key` (string) is the RSA public key of the client in X.509
  SubjectPublicKeyInfo form, PEM armoured: a header line, the base64 of the
  DER encoding wrapped at 64 characters per line, a footer line, each line
  followed by a line feed, the last one included. Inside the JSON string a
  line feed is written `\n` and `/` is not escaped.
- The key is RSA with a 2048-bit modulus and the public exponent 65537, as
  the vendor app sends it.
- Sizes with a 2048-bit key: DER 294 bytes; PEM text 451 characters, 9 of
  which are line feeds; JSON payload 485 bytes (length field `0x01E5`);
  datagram 501 bytes.
- The device encrypts part of its answer with this key (cameras, doorbells
  and camera hubs only, see [Encrypted block](#encrypted-block-encrypt_info)).
  A client that wants to read that block keeps the private key for as long
  as answers may arrive; an answer to a probe sent by another process cannot
  be decrypted. A client that does not need the block may drop the private
  key at once.

### Probe without a key

Before the key-carrying probe, the probe was the bare 16-byte header with a
payload length of 0, flags 0 and serial 0:

```
020000010000000000000000463cb5d3
```

It is a useful checksum test vector. Unconfirmed: whether current firmware
still answers it, and whether cameras then leave the encrypted block out. A
capture of the answers of a camera and of a plug to this datagram would
confirm it.

### Answer envelope

```json
{"error_code": 0, "result": { ... }}
```

| Member | JSON type | Meaning |
|---|---|---|
| `error_code` | integer | `0` in every captured answer |
| `result` | object | Description of the device, members below. An answer without it carries no description |

The header of an answer can be skipped: everything from offset 16 to the end
of the datagram is the JSON envelope.

### Members of `result`

Members not listed are ignored by a client. "Always" means present in every
answer of a smart-home device seen so far.

| Member | JSON type | Presence | Meaning, format, values |
|---|---|---|---|
| `device_type` | string | always | Family of the device: `SMART.IPCAMERA`, `SMART.TAPOPLUG`, `IOT.SMARTPLUGSWITCH`, ... (see [Families](#families)) |
| `device_model` | string | always | Model. Most non-camera devices add the region between brackets: `P110(EU)`, `H100(EU)`, `D100C(US)`, `RV20 Max Plus(EU)`. Cameras and camera hubs usually carry no region: `C210`, `H200`. The short model is the text before the first `(`, trimmed |
| `device_id` | string | always | 32 hexadecimal digits. A hashed identifier: it is not the 40-digit `device_id` that authenticated requests return, so it cannot be used to match a device already known |
| `ip` | string | always | IPv4 address the device believes it has. Informative: the address to use is the source address of the datagram |
| `mac` | string | always | MAC address, upper-case hexadecimal pairs separated by hyphens: `00-00-5E-00-53-01` |
| `mgt_encrypt_schm` | object | every smart-home device; absent from non-smart-home products | Scheme block of the management channel, see [`mgt_encrypt_schm`](#scheme-block-mgt_encrypt_schm) |
| `encrypt_info` | object | cameras, doorbells, camera hubs; omitted by some firmware | Block encrypted for the key of the probe, see [Encrypted block](#encrypted-block-encrypt_info) |
| `encrypt_type` | array of strings | cameras, doorbells, camera hubs | Login generations the camera login accepts, as decimal text: `["3"]` (challenge and digest login), `["4"]` (firmware that also offers the SPAKE2+ login), `["1","2"]` (older firmware with the plain-hash login). Not the same member as `mgt_encrypt_schm.encrypt_type` |
| `device_name` | string | cameras, doorbells, camera hubs | Name of the device in the Tapo app |
| `firmware_version` | string | cameras, doorbells, camera hubs | `1.4.7 Build 250625 Rel.58841n`; some firmware appends a build counter between brackets: `1.3.11 Build 231121 Rel.39429n(4555)` |
| `hardware_version` | string | cameras, doorbells, camera hubs | `1.0`, `2.0`, ... |
| `hw_ver` | string | first-generation Kasa devices answering this probe | Hardware revision: `4.1`, `2.0` |
| `owner` | string | most non-camera devices; cameras and camera hubs carry it in the encrypted block instead | 32 upper-case hexadecimal digits, or an empty string on a device not bound to an account. Identifies the account the device is bound to. Unconfirmed: that it is the MD5 of the account e-mail address; comparing it with the MD5 of the e-mail of a known account would confirm it |
| `factory_default` | boolean | most devices | `true` on a device that was never set up |
| `is_support_iot_cloud` | boolean | most devices | `true` whenever present |
| `obd_src` | string | most non-camera devices | Onboarding source: `tplink`, `apple`, `matter`, `tss` |
| `isResetWiFi` | boolean | cameras, doorbells, camera hubs | `false` in every capture; spelt with capital `R`, `W` and `F` |
| `protocol_version` | integer | some devices | `1` |
| `sv` | integer | recent camera firmware | `1`. Unconfirmed: its meaning |
| `tpap` | object | firmware that offers the TPAP (SPAKE2+) login | Parameters of that login, see [`tpap`](#tpap-and-tpap_preferred) |
| `tpap_preferred` | boolean | plugs, switches and hubs of recent firmware | `true` when the device expects the TPAP login, `false` when it still announces KLAP while TPAP is available |
| `battery_percent`, `battery_charging`, `low_battery`, `power`, `power_save_status`, `sleep`, `lens_mask`, `sd_status`, `last_alarm_time` | mixed | battery cameras and doorbells | Clear-text status, see [Battery devices asleep](#battery-devices-asleep) |

### Scheme block `mgt_encrypt_schm`

| Member | JSON type | Presence | Meaning, values |
|---|---|---|---|
| `is_support_https` | boolean | always in the block | `true` when the management channel is served over TLS (cameras, doorbells, camera hubs, robot vacuums), `false` for plain HTTP |
| `encrypt_type` | string | every device except cameras, doorbells and camera hubs | Scheme of the management channel: `KLAP`, `AES` (RSA key exchange then AES over plain HTTP, or plain TLS with a token on robot vacuums), `TPAP` (SPAKE2+). Never `XOR`: the legacy scheme is only implied by an answer to the legacy probe |
| `http_port` | integer | every device except cameras, doorbells and camera hubs | TCP port of the management channel, HTTP or HTTPS alike: `80` (plain HTTP), `4433` (robot vacuums over HTTPS). `0` or absent means the default port of the transport |
| `lv` | integer | current firmware | Login version: `2` on current firmware, absent on older firmware |
| `new_klap` | integer | some first-generation Kasa devices moved to KLAP | `1` next to `lv: 2`. Tells the second version of KLAP |
| `ANS` | boolean | some first-generation Kasa devices | `false` in captures. Unconfirmed: that the Kasa app then logs in with the account e-mail, trimmed and in lower case, and the setup password `kasaSetup`; a capture of the Kasa app logging in to such a device would confirm it |

### Login generations `encrypt_type`

The top-level `encrypt_type` array is only sent by devices of the camera
dialect, which carry no `lv` in their scheme block. Each element is a login
generation written as decimal text; the highest one is the login version of
the device.

| Value | Login of the camera HTTPS channel | Details |
|---|---|---|
| `["1","2"]` | The plain-hash login: the camera accepts the MD5 form of the password | [camera-channel.md](camera-channel.md) |
| `["3"]` | The challenge and digest login ("secure" login) | [camera-channel.md](camera-channel.md) |
| `["4"]` | The firmware also offers the SPAKE2+ login, announced by a `tpap` block | [tpap.md](tpap.md) |

### `tpap` and `tpap_preferred`

| Member of `tpap` | JSON type | Meaning, values |
|---|---|---|
| `port` | integer | TCP port of the TPAP endpoint: `80` on plugs and switches, `443` on cameras, `4433` on robot vacuums |
| `tls` | integer | `0` plain HTTP, `1` HTTPS without certificate check (cameras, port 443), `2` HTTPS checked against the vendor certificate authority (robot vacuums, port 4433) |
| `pake` | array of integers | Key-exchange suites offered: `2` is the login with the user password; `5` is seen next to `2` on some plugs; `[0]` means setup mode |
| `dac`, `noc` | integer | `0` or `1`. `dac`: the device holds a device attestation certificate, which it presents only to a client that asks for a proof in `pake_share`; devices announcing 1 take the login without it, and the integration never asks for it. `noc`: the device takes a login with an operational certificate of the account, before SPAKE2+. Neither takes part in the choice of the login. Unconfirmed: the certificate exchanges themselves |

Values seen:

| Device class | `mgt_encrypt_schm` | `tpap` | `tpap_preferred` |
|---|---|---|---|
| Plugs and wall switches on firmware 1.4.x | `{"is_support_https":false,"encrypt_type":"TPAP","http_port":80,"lv":2}` | `{"dac":0,"noc":0,"pake":[2],"port":80,"tls":0}`, `{"dac":1,"noc":1,"pake":[2],"port":80,"tls":0}` or `{"dac":1,"noc":1,"pake":[2,5],"port":80,"tls":0}` | `true` |
| Robot vacuum on firmware 1.3.x | `{"is_support_https":true,"encrypt_type":"TPAP","http_port":4433,"lv":2}` | `{"dac":1,"noc":1,"pake":[2],"port":4433,"tls":2}` | absent |
| Camera on firmware 1.4.x | `{"is_support_https":true}` with top-level `encrypt_type: ["4"]` and `encrypt_info.sym_schm: "AES"` | `{"noc":1,"pake":[2],"port":443,"tls":1}` | absent |
| Smart hub KH100 on firmware 1.8.0 | `{"is_support_https":false,"http_port":80,"encrypt_type":"TPAP","lv":2}` | `{"tls":0,"dac":1,"noc":1,"pake":[2],"port":80}` | `true` |
| Hub, bulb or plug still on KLAP with TPAP available | `{"encrypt_type":"KLAP","lv":2, ...}` | absent | `false` |
| Wall switch on TPAP firmware with "Third-Party Compatibility" on (HS200 US 1.4.0 Build 260910) | `{"encrypt_type":"AES","http_port":80,"lv":2, ...}` | absent | `false`: the AES key exchange is refused with `1003`, and the SPAKE2+ login works with the usual settings |

The TPAP login itself is described in [tpap.md](tpap.md).

### Encrypted block `encrypt_info`

Cameras, doorbells and camera hubs add a block encrypted for the public key
of the probe. Some firmware leaves it out even when the probe carried a key
(seen on a camera model and on a battery doorbell).

| Member | JSON type | Meaning |
|---|---|---|
| `sym_schm` | string | Symmetric scheme of the block. Only `AES` is known |
| `key` | string | Base64 of the RSA-encrypted key material: 256 bytes with a 2048-bit key, 344 base64 characters |
| `data` | string | Base64 of the encrypted JSON document |

Decryption:

```
K        = RSA-OAEP-decrypt(private key of the probe, base64-decode(key))
             OAEP hash SHA-1, mask generation MGF1 with SHA-1, empty label
aes_key  = K[0:16]
iv       = K[16:32]                (K is 32 bytes long)
P        = AES-128-CBC-decrypt(aes_key, iv, base64-decode(data))
document = JSON of P once its PKCS#7 padding (block size 16) is removed
```

Members of the decrypted document:

| Member | JSON type | Values seen | Meaning |
|---|---|---|---|
| `device_id` | string | 40 hexadecimal digits | The real device identifier, the one authenticated requests return |
| `owner` | string | 32 hexadecimal digits, or empty | Account the device is bound to |
| `http_port` | integer | `443` | HTTPS port of the camera channel |
| `connect_type` | string | `wireless`, `wired` | Network attachment |
| `connect_ssid` | string | network name, empty when wired | Wi-Fi network name |
| `sd_status` | string | `offline`, `normal` | State of the storage card |
| `last_alarm_time` | string | decimal Unix time, `"0"` when none; absent on camera hubs and some cameras | Time of the last detection |
| `last_alarm_type` | string | `""`, `motion`; absent on camera hubs and some cameras | Type of the last detection |

Nothing in this block is needed to choose the connection parameters: the
`http_port` it holds is the default port 443 of the camera channel, which
the clear-text part of the answer does not announce.

### Battery devices asleep

Battery cameras and doorbells close UDP 20002 while they sleep and keep
answering the probe on UDP 20004 without waking up. Their answer then carries
clear-text status members next to the usual ones:

| Member | JSON type | Meaning |
|---|---|---|
| `sleep` | boolean | `true` while the device sleeps |
| `battery_percent` | integer | Battery level, 0 to 100 % |
| `battery_charging` | string or boolean | Charging state |
| `low_battery` | boolean | Low battery warning |
| `power` | string | `BATTERY` |
| `power_save_status` | string | Power saving mode |
| `lens_mask` | string | Privacy mode state |
| `sd_status` | string | Storage card state |
| `last_alarm_time` | string | Time of the last detection |
| `firmware_version` | string | Firmware |

A TCP connection attempt to port 443 wakes the device. Unconfirmed: the
exact JSON types of `battery_charging`, `power_save_status` and `lens_mask`,
the short `"sleep": false` blips of about 0.1 s every 4 s seen on some
models (two consecutive answers are then needed before trusting a wake), and
that a device ignores a connection attempt coming from its own gateway
address; captures of a C425 or C460 answer while asleep and awake would
confirm them. The power behaviour of these devices is described in
[../devices/cameras/power.md](../devices/cameras/power.md).

### Answers of products that are not smart-home devices

Other TP-Link products answer the same probe. A mesh Wi-Fi unit answers with
`device_type: "HOMEWIFISYSTEM"`, members such as `role`, `group_id`,
`group_name`, `master_device_id`, `channel_2g`, `channel_5g`,
`need_account_digest`, `tmp_port`, and no `mgt_encrypt_schm`. Such an answer
describes no smart-home device and is ignored.

### Example answers

Placeholders replace every identifier.

Tapo plug on current firmware:

```json
{"error_code":0,"result":{"device_id":"0123456789ABCDEF0123456789ABCDEF",
 "owner":"FEDCBA9876543210FEDCBA9876543210","device_type":"SMART.TAPOPLUG",
 "device_model":"P110(EU)","ip":"192.0.2.10","mac":"00-00-5E-00-53-10",
 "is_support_iot_cloud":true,"obd_src":"tplink","factory_default":false,
 "mgt_encrypt_schm":{"is_support_https":false,"encrypt_type":"KLAP","http_port":80,"lv":2}}}
```

Tapo camera with the challenge and digest login:

```json
{"error_code":0,"result":{"device_id":"0123456789ABCDEF0123456789ABCDEF",
 "device_type":"SMART.IPCAMERA","device_model":"C210","device_name":"Front camera",
 "ip":"192.0.2.11","mac":"00-00-5E-00-53-11","factory_default":false,
 "firmware_version":"1.4.7 Build 250625 Rel.58841n","hardware_version":"1.0",
 "is_support_iot_cloud":true,"isResetWiFi":false,"protocol_version":1,
 "encrypt_type":["3"],"mgt_encrypt_schm":{"is_support_https":true},
 "encrypt_info":{"sym_schm":"AES","key":"<344 base64 characters>","data":"<base64>"}}}
```

Tapo camera that also offers the SPAKE2+ login:

```json
{"error_code":0,"result":{"device_type":"SMART.IPCAMERA","device_model":"C210",
 "encrypt_type":["4"],"sv":1,"mgt_encrypt_schm":{"is_support_https":true},
 "tpap":{"noc":1,"pake":[2],"port":443,"tls":1},
 "encrypt_info":{"sym_schm":"AES","key":"...","data":"..."}, "...":"..."}}
```

Tapo chime: `device_type: "SMART.TAPOCHIME"`, `device_model: "D100C(US)"`,
`owner` present, `mgt_encrypt_schm: {"is_support_https":false,"encrypt_type":"KLAP","http_port":80,"lv":2}`.

Camera hub: `device_type: "SMART.TAPOHUB"`, `device_model: "H200"`,
`mgt_encrypt_schm: {"is_support_https":true}`, `encrypt_type: ["3"]`,
`encrypt_info.sym_schm: "AES"`; decrypted `connect_type: "wired"`.

Smart hub: `device_type: "SMART.TAPOHUB"` (H100) or `"SMART.KASAHUB"` (KH100),
`mgt_encrypt_schm: {"is_support_https":false,"encrypt_type":"KLAP" or "AES","http_port":80,"lv":2}`;
recent KH100 firmware adds `protocol_version: 1` and `tpap_preferred: false`.

First-generation Kasa plug moved to KLAP: `device_type: "IOT.SMARTPLUGSWITCH"`,
`device_model: "HS100(UK)"`, `hw_ver: "4.1"`,
`mgt_encrypt_schm: {"is_support_https":false,"encrypt_type":"KLAP","http_port":80}` (no `lv`).

### Timing

Sending the probe three times over a few seconds, to both ports each time,
absorbs the datagrams lost on a busy wireless network. A device answers
within a fraction of a second when it answers at all. A device answers each
probe it receives, so a client that sends several probes gets several
answers and keeps the first one per source address.

Unconfirmed: whether devices echo the serial number of the probe in their
answer (captured answers carry 0); a capture of an answer to a probe with a
non-zero serial would confirm it.

## From an answer to connection parameters

The connection parameters of a device are five values: its family, the
scheme of its management channel, whether that channel runs over TLS, its
login version and its TCP port. Together they select a transport, a request
dialect and a port.

### Families

The family is `result.device_type`. Its first component (`IOT` or `SMART`)
names the generation of the request dialect.

| Family | Brand | Dialect | Products | Example models |
|---|---|---|---|---|
| `IOT.SMARTPLUGSWITCH` | Kasa | legacy | Plugs, power strips, wall switches and dimmers of the first Kasa generation | HS100, HS103, HS110, KP115, HS300, KP303, HS200, HS210, HS220, KS230 |
| `IOT.SMARTBULB` | Kasa | legacy | Bulbs and light strips of the first Kasa generation | LB130, KL110, KL130, KL430 |
| `IOT.IPCAMERA` | Kasa | legacy | Kasa cameras of the first generation | EC60; expected for the EC70, EC71, KC100, KC110, KC200 (Unconfirmed) |
| `SMART.KASAPLUG` | Kasa | smart | Newer Kasa plugs and strips | EP25, EP40M, KP125M |
| `SMART.KASASWITCH` | Kasa | smart | Newer Kasa wall switches, dimmers, fan controllers | HS200 (hardware 5), HS220 (hardware 3), KS205, KS225, KS240 |
| `SMART.KASAHUB` | Kasa | smart | Kasa hub | KH100 |
| `SMART.TAPOPLUG` | Tapo | smart | Plugs and power strips | P100, P105, P110, P115, P300, P304M, TP15 |
| `SMART.TAPOBULB` | Tapo | smart | Bulbs and light strips | L510, L530, L630, L900, L920, L930 |
| `SMART.TAPOSWITCH` | Tapo | smart | Wall switches and dimmers | S500, S500D, S505, S505D, S515D, TS15 |
| `SMART.TAPOHUB` | Tapo | smart or camera | Two different products share this family: the smart hubs (H100, H110: plain HTTP, smart dialect) and the camera hubs (H200, H500: HTTPS, camera dialect). `is_support_https` tells them apart | H100, H110, H200, H500 |
| `SMART.IPCAMERA` | Tapo | camera | Cameras | C100, C110, C200, C210, C220, C225, C325WB, C460, C520WS, C720, TC40, TC65, TC70 |
| `SMART.TAPODOORBELL` | Tapo | camera | Video doorbells | D130, D230, TD21 |
| `SMART.TAPOCHIME` | Tapo | smart | Doorbell chime | D100C |
| `SMART.TAPOROBOVAC` | Tapo | smart | Robot vacuums | RV20 Max Plus, RV30 Max |

Hub children never answer discovery: they have no IP address and are listed
by their hub (see [../devices/hub-children.md](../devices/hub-children.md)).
Their own `type`, read through the hub, can be a family that never appears in
discovery, such as `SMART.TAPOSENSOR` or `SMART.KASAENERGY`.

### Schemes

| Scheme | Announced as | Transport | Document |
|---|---|---|---|
| Legacy XOR | never announced by this probe; implied by an answer to the [legacy probe](#legacy-kasa-discovery-on-udp-9999) | XOR-obfuscated JSON on TCP 9999 | [transports.md](transports.md#legacy-xor-transport) |
| KLAP | `mgt_encrypt_schm.encrypt_type: "KLAP"` | KLAP over HTTP (port 80) or HTTPS (port 4433) | [transports.md](transports.md#klap) |
| AES, plain HTTP | `mgt_encrypt_schm.encrypt_type: "AES"` with `is_support_https: false` | RSA key exchange then AES secure passthrough over HTTP | [transports.md](transports.md#aes-secure-passthrough-over-http) |
| AES, HTTPS, robot vacuum | `encrypt_type: "AES"` with `is_support_https: true` on `SMART.TAPOROBOVAC` | Plain JSON over TLS with a token | [transports.md](transports.md#plain-json-over-tls-with-a-token) |
| Camera login | no `mgt_encrypt_schm.encrypt_type`; `encrypt_info.sym_schm: "AES"`, or only `encrypt_type: ["3"]` and `is_support_https: true` | Camera HTTPS channel | [camera-channel.md](camera-channel.md) |
| TPAP | `mgt_encrypt_schm.encrypt_type: "TPAP"`, or a `tpap` block whose `pake` holds 2 | SPAKE2+ login then AES-CCM frames | [tpap.md](tpap.md) |

### Derivation

The steps below turn an answer into parameters. They describe what the
products announce; the exact rules of the integration are in
[Decision rules of the integration](#decision-rules-of-the-integration).

1. An answer without `mgt_encrypt_schm` describes no smart-home device.
2. The scheme is `mgt_encrypt_schm.encrypt_type`. When it is absent or empty
   and `encrypt_info` is present, the scheme is `encrypt_info.sym_schm`
   (`AES` on cameras, doorbells and camera hubs).
3. The login version is `mgt_encrypt_schm.lv`. When it is absent or zero and
   the top-level `encrypt_type` array is present, it is the largest element
   of that array read as a decimal integer (`["1","2"]` gives 2, `["3"]`
   gives 3, `["4"]` gives 4).
4. Some camera and doorbell firmware sends neither
   `mgt_encrypt_schm.encrypt_type` nor `encrypt_info`, only
   `encrypt_type: ["3"]` with `is_support_https: true`: the scheme is then
   the camera login.
5. A `tpap` block whose `pake` holds 2 offers the SPAKE2+ login, which the
   device may prefer (`tpap_preferred: true`, or `mgt_encrypt_schm.encrypt_type: "TPAP"`).
6. The HTTPS flag is `mgt_encrypt_schm.is_support_https`; a camera whose
   SPAKE2+ login runs over TLS also tells it with `tpap.tls`.
7. The port follows [Port](#port).

### Selection

The first matching row decides.

| Family | Scheme | HTTPS | Dialect | Transport | Default port |
|---|---|---|---|---|---|
| `SMART.IPCAMERA`, `SMART.TAPODOORBELL` | any | any | camera | Camera HTTPS channel, or TPAP when offered | 443 |
| `IOT.IPCAMERA` | any | any | legacy | Kasa camera HTTPS endpoint (LINKIE) with Basic authentication: `/data/LINKIE.json` with the Kasa account, or `/data/LINKIE2.json` with `admin`; on the EC70 and EC71, legacy XOR over TCP for the system information only. Video on HTTPS 19443 | 10443 (9999 for the EC70 and EC71) |
| `SMART.TAPOROBOVAC` | `AES` | any | smart | Plain JSON over TLS with a token | 4433 |
| `SMART.TAPOROBOVAC` | `TPAP` | yes | smart | TPAP over TLS checked against the vendor certificate authority (`tls` 2) | 4433 |
| any other `SMART.*` | `AES` or `TPAP` | yes | camera | Camera HTTPS channel, or TPAP when offered (this is how the camera hubs, family `SMART.TAPOHUB`, are told apart from the smart hubs) | 443 |
| any `SMART.*` | `AES` | no | smart | AES secure passthrough over HTTP | 80 |
| any `SMART.*` | `KLAP` | no | smart | KLAP, version 2 | 80 |
| any `SMART.*` | `KLAP` | yes | smart | KLAP, version 2, inside TLS | 4433 |
| any `SMART.*` | `TPAP` | no | smart | TPAP over plain HTTP | `tpap.port`, 80 |
| any `IOT.*` | `XOR` (legacy probe) | no | legacy | Legacy XOR over TCP | 9999 |
| any `IOT.*` | `KLAP` | no | legacy | KLAP version 1, or version 2 when `lv` is 2 or more (or `new_klap: 1`) | 80 |
| any other combination | | | | none known | |

### What the login version changes

| Transport | Effect of the login version |
|---|---|
| KLAP, legacy dialect | Absent, 0 or 1: KLAP version 1 (MD5-based hashes). 2 or more: KLAP version 2 (SHA-1 and SHA-256 hashes). See [transports.md](transports.md#authentication-hash) |
| KLAP, smart dialect | None: every smart-dialect device speaks KLAP version 2 |
| AES secure passthrough | 2: the login carries `password2`, the base64 of the hexadecimal SHA-1 of the password. Otherwise: `password`, the base64 of the password. See [transports.md](transports.md#login) |
| Camera HTTPS channel | 1 or 2: the plain-hash login. 3: the challenge and digest login; the factory account of a device not yet set up is `admin` / `TPL075526460603`. 4: SPAKE2+ offered as well. See [camera-channel.md](camera-channel.md) |
| XOR, plain TLS with a token, Kasa camera endpoint | None |

### Combinations announced by real devices

| Family | `mgt_encrypt_schm.encrypt_type` | HTTPS | `http_port` | `lv` | Other markers | Dialect, transport, port |
|---|---|---|---|---|---|---|
| `IOT.SMARTPLUGSWITCH` (firmware of 2020-2021, HS100 UK 4.1) | `KLAP` | false | 80 | absent | `hw_ver` | legacy, KLAP v1, 80 |
| `IOT.SMARTPLUGSWITCH` (recent firmware: KS230, HS300, HS200 hardware 5.0, KP400, HS103, KP200, KP303, EP10) | `KLAP` | false | 80 | 2 | `new_klap: 1`, `ANS: false` | legacy, KLAP v2, 80 |
| `SMART.TAPOPLUG`, `SMART.TAPOBULB`, `SMART.TAPOSWITCH`, `SMART.KASAPLUG`, `SMART.KASASWITCH`, `SMART.TAPOHUB` (H100), `SMART.KASAHUB`, `SMART.TAPOCHIME` | `KLAP` | false | 80 | 2 | | smart, KLAP v2, 80 |
| Same families, older firmware (H100 EU up to 1.5.10, KH100 up to 1.5.6, P110 EU 1.0.7, EP25 1.0.1 and 1.0.2, HS220 hardware 3 1.0.1) | `AES` | false | 80 | 2, or absent on very old firmware | | smart, AES secure passthrough, 80 |
| `SMART.TAPOPLUG`, `SMART.KASAPLUG`, `SMART.KASASWITCH`, `SMART.TAPOSWITCH` on firmware 1.4.x (P110 EU 1.4.0, P110M FR 1.4.1, EP25 hardware 2.6 1.4.1, KP125M 1.4.1, HS200 hardware 5.26 1.4.0, S505D 1.4.0) | `TPAP` | false | 80 | 2 | `tpap`, `tpap_preferred: true` | smart, TPAP, 80 |
| `SMART.TAPOROBOVAC`, older firmware | `AES` | true | 4433 | absent | | smart, plain JSON over TLS, 4433 |
| `SMART.TAPOROBOVAC` (RV30 Max US 1.2.0) | `KLAP` | true | 4433 | absent | | smart, KLAP v2 over HTTPS, 4433 |
| `SMART.TAPOROBOVAC` (RV20 Max Plus EU 1.3.0) | `TPAP` | true | 4433 | 2 | `tpap` with `tls: 2` | smart, TPAP over checked TLS, 4433 |
| `SMART.IPCAMERA` | absent | true | absent | absent | `encrypt_type: ["3"]`, `encrypt_info.sym_schm: "AES"` | camera, camera channel, 443, login version 3 |
| `SMART.IPCAMERA` | absent | true | absent | absent | `encrypt_type: ["3"]`, no `encrypt_info` | camera, camera channel, 443, login version 3 |
| `SMART.IPCAMERA` | absent | true | absent | absent | `encrypt_type: ["4"]`, `encrypt_info.sym_schm: "AES"`, `tpap`, `sv: 1` | camera, TPAP on 443 (the challenge and digest login may still be accepted), login version 4 |
| `SMART.TAPODOORBELL` | absent | true | absent | absent | `encrypt_type: ["3"]`, with or without `encrypt_info` | camera, camera channel, 443, login version 3 |
| `SMART.TAPOHUB` (H200) | absent | true | absent | absent | `encrypt_type: ["3"]`, `encrypt_info.sym_schm: "AES"` | camera, camera channel, 443, login version 3 |
| `SMART.KASAHUB` (KH100 UK 1.7.5) | `KLAP` | false | 80 | 2 | `protocol_version: 1`, `tpap_preferred: false`; the hub lists the `tpap` component | smart, KLAP v2, 80 |

The same model moves from one row to another with a firmware update, from
`AES` to `KLAP` and then from `KLAP` to `TPAP`, without notice when automatic
updates are on. Turning the "Third-Party Compatibility" setting of the
vendor app on or off can also change what a device announces and accepts.
Stored parameters can therefore become wrong; see
[When stored parameters go stale](#when-stored-parameters-go-stale).

A TPAP firmware in compatibility mode announces `AES` with `lv` 2 and
`tpap_preferred: false`, refuses the AES key exchange with code `1003`,
answers a KLAP `handshake1` with the `200 OK` page, and takes TPAP on port 80
with `tls` 0 (HS200 hardware 5.26 on firmware 1.4.0 Build 260910).

### Port

Highest precedence first:

1. A port the user gives explicitly.
2. For TPAP, `tpap.port`.
3. `mgt_encrypt_schm.http_port`, for every transport except legacy XOR.
4. The default of the transport: 80 for KLAP and AES over plain HTTP, 4433
   for KLAP and plain JSON over HTTPS, 443 for the camera channel, 9999 for
   XOR, 10443 for the Kasa camera endpoint, 19443 for the video of the Kasa
   cameras of the first generation.

### Kind of device

Before a login, only a coarse kind follows from the family: camera, doorbell,
hub (camera hub when the HTTPS flag is set, smart hub otherwise), chime,
plug, bulb, switch, robot vacuum. A smart-dialect plug family may be a single
plug or a power strip, a switch family may be a switch, a dimmer or a fan
controller: the exact kind needs the identity and the component list read
after login (see [requests.md](requests.md) and the device documents).

## Legacy Kasa discovery on UDP 9999

The first generation of Kasa devices (families `IOT.SMARTPLUGSWITCH`,
`IOT.SMARTBULB`, `IOT.IPCAMERA`) answer a probe on UDP port 9999 with their
complete system information. No credential is involved, ever. Devices whose
firmware moved to KLAP stop answering it and answer the current probe
instead.

### Request

The plaintext is the 29-byte compact JSON `{"system":{"get_sysinfo":{}}}`.
It is obfuscated with the autokey XOR of the legacy protocol:

```
k[0]   = 0xAB            (decimal 171)
c[i]   = p[i] XOR k[i]
k[i+1] = c[i]
```

The UDP payload is exactly `c[0..n-1]`: unlike the TCP form of the same
protocol ([transports.md](transports.md#legacy-xor-transport)), the UDP form
carries no length prefix. The datagram is:

```
d0f281f88bff9af7d5ef94b6d1b4c09fec95e68fe187e8caf08bf68bf6
```

It can be sent unicast or broadcast; the device answers unicast from port
9999 to the source port of the probe.

### Answer

The whole payload is obfuscated the same way. Reversing it:

```
k[0]   = 0xAB
p[i]   = c[i] XOR k[i]
k[i+1] = c[i]
```

gives UTF-8 JSON of the shape `{"system":{"get_sysinfo":{ ... }}}`. Kasa
cameras nest the information one level deeper:
`{"system":{"get_sysinfo":{"err_code":0,"system":{"type":"IOT.IPCAMERA","model":"EC60(US)", ...}}}}`.
When `system.get_sysinfo` holds a member `system` that is an object with more
members than `get_sysinfo` itself, the system information is that inner
object.

### Members used for identification

| Member | JSON type | Format, values | Meaning |
|---|---|---|---|
| `mic_type` or `type` | string | `IOT.SMARTPLUGSWITCH`, `IOT.SMARTBULB`, `IOT.IPCAMERA` | Family. Most firmware uses `mic_type`; some older plugs and the cameras use `type` |
| `model` | string | `HS110(EU)` | Model with its region between brackets |
| `mac` | string | `00:00:5E:00:53:20` | MAC address of plugs, strips, switches and dimmers, colon separated |
| `mic_mac` | string | `00005E005321` or colon separated | MAC address of bulbs and light strips, usually 12 hexadecimal digits without separator. Cameras carry `mic_mac`, colon separated. Unconfirmed: whether they carry `mac` as well |
| `deviceId` | string | 40 hexadecimal digits | Stable device identifier |
| `hwId`, `oemId`, `fwId` | string | 32 hexadecimal digits | Hardware, OEM and (older firmware) firmware identifiers |
| `sw_ver` | string | `1.2.5 Build 171213 Rel.101523` | Firmware: version before the first space, build after it |
| `hw_ver` | string | `1.0` | Hardware revision |
| `alias` | string | | Name given by the user |
| `dev_name` | string | `Smart Wi-Fi Dimmer`, `Wi-Fi Smart Light Switch` | Product description of plugs, switches, dimmers |
| `description` | string | | Product description of bulbs and light strips |
| `feature` | string | `TIM`, `TIM:ENE` | Capability tokens separated by colons; `ENE` means energy metering |
| `children`, `child_num` | array, integer | | Outlets of a power strip; each child has `id`, `alias`, `state`, `on_time`, `next_action` |
| `length` | integer | | Present on light strips only |
| `stream_version` | integer | `2` | Cameras only; the login version of the Kasa camera endpoint |
| `err_code` | integer | `0` | Success |
| `rssi`, `status` (`new`, `configured`), `obd_src` (`tplink`, `apple`), `updating`, `led_off`, `relay_state`, `on_time`, `active_mode`, `icon_hash`, `next_action`, `ntc_state`, `brightness` | mixed | | State and provisioning |
| `latitude_i`, `longitude_i` (integers, degrees × 10000) or `latitude`, `longitude` | mixed | | Location of the device |
| `is_color`, `is_dimmable`, `is_variable_color_temp`, `light_state`, `preferred_state`, `ctrl_protocols`, `dev_state`, `disco_ver`, `heapsize`, `is_factory`, `lighting_effect_state`, `LEF` | mixed | | Bulbs: capabilities and light state |
| `camera_switch`, `led_status`, `resolution`, `system_time`, `a_type`, `c_opt`, `f_list`, `new_feature`, `bind_status`, `is_cal`, `last_activity_timestamp` | mixed | | Cameras; see [../devices/cameras/README.md](../devices/cameras/README.md#discovery-and-system-information) |
| `signal_level` | number | | Wi-Fi signal of an EC70 when `rssi` is absent. Unconfirmed: which firmware sends it, and its unit |

`latitude_i` and `longitude_i` are degrees multiplied by 10000.

Because the answer is the full system information, a legacy device is
identified completely by discovery alone.

### Kind of a legacy device

The first matching row wins, evaluated on the system information:

| # | Condition | Kind |
|---|---|---|
| 1 | `system.get_sysinfo` holds a member `system` (nested layout) | camera |
| 2 | neither `type` nor `mic_type` | not a device |
| 3 | `dev_name` contains `Dimmer` | dimmer |
| 4 | family contains `smartplug` (any case) and `children` is present | power strip |
| 5 | family contains `smartplug` and `dev_name` contains `light` (any case) | wall switch |
| 6 | family contains `smartplug` | plug |
| 7 | family contains `smartbulb` (any case) and `length` is present | light strip |
| 8 | family contains `smartbulb` | bulb |
| 9 | anything else | plug |

### Parameters of a legacy device

| Parameter | Value |
|---|---|
| Family | `mic_type`, else `type` |
| Scheme | legacy XOR |
| HTTPS | only for `IOT.IPCAMERA` |
| Login version | `stream_version` for `IOT.IPCAMERA`, none otherwise |
| Port | 9999 for plugs, strips, switches, dimmers and bulbs (TCP); 10443 for cameras (the LINKIE endpoint; its path and account are not announced, see [transports.md](transports.md#kasa-camera-endpoint)); 9999 (TCP) for the system information of the EC70 and EC71; 19443 for the video of every camera |

A device could answer both the legacy probe and the current one. Unconfirmed:
whether any firmware does; if so, the current answer is the one to trust,
since it names the scheme explicitly. A capture of both probes sent to a
first-generation plug on KLAP firmware would settle it.

## Identification without UDP

When neither probe gets an answer (UDP filtered, another broadcast domain,
routed network, VPN) but the TCP ports of the device are reachable, the
scheme can still be told from the first exchange of each transport, none of
which needs a credential. None of them reveals the family or the model:
those are only learned after a login. Only the answer of a SMART device to
the TPAP `discover` request carries its MAC address.

### Requests that need no credential

The rows are in the order a client sends them. The order matters: the
`discover` request settles the firmware whose answers to the other requests
may mislead (a TPAP firmware in compatibility mode answers a KLAP
`handshake1` with the HTML `200 OK` page and the AES key exchange with code
`1003`, HS200 5.26 on 1.4.0 Build 260910), and the first request of a camera
login comes last because some cameras count it towards their lockout.
Unconfirmed: that `discover` costs no login attempt on SMART devices.

| Request | Sent to | Answer that identifies the scheme | Document |
|---|---|---|---|
| TPAP `discover`: `{"method":"login","params":{"sub_method":"discover"}}` | `POST http://<host>:80/` | A result holding a `tpap` object: the SPAKE2+ login, with the settings it offers. A result holding `tpap_preferred: true` without an offer: the SPAKE2+ login with the usual settings (plain HTTP, port 80, account password). A result holding `tpap_preferred: false`: firmware that knows the SPAKE2+ login while "Third-Party Compatibility" is on; its older scheme may still work (KH100 on 1.7.5, chimes), which the next requests find, or refuse its first exchange (the AES key exchange answered `1003` on an HS200 on 1.4.0), in which case the SPAKE2+ login with the usual settings is the one to use. A refusal such as `{"error_code":1003}`: firmware without TPAP. `-2101`, or `-40404` with a duration: logins locked | [tpap.md](tpap.md#discover-request) |
| KLAP `handshake1`: 16 random bytes | `POST http://<host>:80/app/handshake1` | HTTP 200 with a 48-byte body (device seed and proof) and a `TP_SESSIONID` cookie: KLAP. The version is learned only when the proof is checked against an account. HTTP 200 with any other body, such as the page `<html><body><center>200 OK</center></body></html>`: not KLAP. A firmware that moved to TPAP answers this way while its third-party compatibility keeps the older scheme (HS200 5.26 on 1.4.0 Build 260910). HTTP 403: a KLAP firmware whose third-party compatibility setting is off, which refuses every local application | [transports.md](transports.md#first-exchange-handshake1) |
| AES key exchange: `{"method":"handshake","params":{"key":"<PEM>"}}` | `POST http://<host>:80/app` | `{"error_code":0,"result":{"key":"<base64>"}}`: AES secure passthrough; the login version is not told. Code `1003`: a TPAP firmware in compatibility mode, which takes the SPAKE2+ login with the usual settings (HS200 5.26 on 1.4.0 Build 260910). Any other refusal: not AES | [transports.md](transports.md#rsa-key-exchange) |
| First request of a camera login: `{"method":"login","params":{"cnonce":"<16 hexadecimal digits>","encrypt_type":"3","username":"admin"}}` | `POST https://<host>:443/` | Error `-40413` with a nonce: challenge and digest login. Error `-40401` with `result.data.encrypt_type` listing the generations: older firmware (plain-hash login) or a suspended login. `result.tpap.pake` holding 2: the SPAKE2+ login. Error `-40211` (missing parameters): either a firmware that only accepts the SPAKE2+ login or a camera whose third-party compatibility setting is off. The `discover` request, sent then to the same HTTPS port, gives the settings of the SPAKE2+ login when it holds an offer; a refusal settles nothing, since a C510W on 1.3.4 refuses `discover` with `-40209` and still takes the SPAKE2+ login on port 443. Either way the SPAKE2+ login comes next, and only it tells whether the setting turns the client away | [camera-channel.md](camera-channel.md#third-party-compatibility-in-the-tapo-app) |
| Legacy `get_sysinfo` | TCP 9999, length-prefixed XOR | The system information, without any login | [transports.md](transports.md#legacy-xor-transport) |

A camera whose firmware has no SPAKE2+ login answers the `discover` request
like the older secure login:
`{"error_code":-40413,"result":{"data":{"code":-40401,"encrypt_type":["3"],"time":10,"max_time":10}}}`
on a C460 on 1.2.2, and the request counts towards its lockout. A camera
with the SPAKE2+ login may refuse the request too: a C510W on 1.3.4 answers
`{"error_code":-40209}` and still takes that login on port 443.

Unconfirmed: that every firmware identified by its AES key exchange expects
login version 2 (the `password2` form of the login); a device that answers
the key exchange tells nothing of its login version, and version 2 is the
one of every firmware of that scheme still in use.

The first request of a camera login carries no password, but some cameras
(the C460 among them) count every request of the login phase towards their
lockout, this one included; their replies carry the counters `time` and
`max_time` (for example 9 of 10). A credential-free identification of a
camera therefore costs one attempt on those models, and a client sends it
once, not in a loop. A C460 on firmware 1.2.2 counts it, like every request
of the login phase, against 10 attempts. Unconfirmed: which models do not
count it.

Several KLAP servers answer anything they do not route with the short HTML
page quoted above, which is why a plain `GET /` that returns a body
containing `200 OK` is a weak hint of KLAP, not a proof.

### Trial with the credentials

Without any of the requests above, the only way left is to try each known
combination of scheme, dialect and login version with the credentials until
one completes a first request. That costs much more:

- every combination aimed at a port that drops packets waits for the full
  time limit of each attempt;
- a wrong password is indistinguishable from an unreachable device;
- a camera counts every failed login towards its lockout (see
  [camera-channel.md](camera-channel.md)), so cycling through accounts on a
  camera can lock it for half an hour;
- the family stored after such a trial is the one of the combination that
  worked, not the real one: it must not be used to infer the kind of device.

The credential-free requests are therefore always tried first, and a
combination that reaches the login step and is refused has identified the
transport: the failure is then a wrong password, not an unknown device.

## What a client keeps after setup

Discovery is only needed once per device. Afterwards a client reconnects
from stored parameters without sending anything over UDP.

| Item | Why |
|---|---|
| Host | IP address or host name the device answers on |
| Transport (scheme) | KLAP, AES, XOR, camera channel or TPAP |
| Dialect | Smart, camera or legacy; it cannot always be deduced from the scheme, since the camera hubs share their family with the smart hubs |
| HTTPS flag | Whether the channel runs over TLS |
| Login version | Picks the KLAP version, the AES login form and the camera login generation |
| Port | Only needed when it differs from the default of the transport, or when the user chose it |
| Credentials | User name and password, or a transport-specific digest when the clear password must not be kept |
| MAC address | The stable identity of the device: it matches discovery answers (`mac`, or `mac` / `mic_mac` of the legacy answer), DHCP leases and the identity read after login. The `device_id` of a current discovery answer is hashed and differs from the real one, so it cannot serve |

A digest instead of the password:

| Transport | Digest that is enough to log in again |
|---|---|
| KLAP version 1 | the 16-byte `MD5(MD5(user) ‖ MD5(password))`, base64: 24 characters |
| KLAP version 2 | the 32-byte `SHA-256(SHA-1(user) ‖ SHA-1(password))`, base64: 44 characters |
| AES secure passthrough | the login parameters: `username` and `password2` (login version 2) or `password`, for the user-name form the device accepted (see [transports.md](transports.md#login)) |
| Camera channel, TPAP | no one-way digest works: the logins need the password itself (or its MD5 and SHA-256 forms) |

A digest is tied to its transport and to its login version: after a scheme
change only a stored clear password still works.

### When stored parameters go stale

| Change | Symptom | Remedy |
|---|---|---|
| Firmware update moved the device to another scheme (`AES` to `KLAP`, `KLAP` or `AES` to `TPAP`) | Connection refused or reset, unexpected HTTP status, KLAP `handshake1` answered by the `200 OK` page, code `1003` to the AES key exchange, a camera answering `-40211`, or a proof mismatch with a password that did not change | Identify the device again, store the new parameters once a login with them succeeded, then go on. Do it before declaring the password wrong. A device that names TPAP in its refusal is asked the `discover` request directly first, since its UDP answer may still announce the older scheme |
| "Third-Party Compatibility" turned off in the vendor app | KLAP `handshake1` or `handshake2` answered with HTTP 403; a camera answering `-40211` to its older login, as firmware that only takes the SPAKE2+ login does, then refusing `pake_register` with `-40211` or `-40209`, or refusing every proof of the SPAKE2+ login as a wrong password (a C230 on 1.9.1). A camera that refuses `discover` itself, as a C510W on 1.3.4 does with `-40209`, may still take the SPAKE2+ login: a refusal of `discover` settles nothing | Nothing a client sends gets in: the user turns the setting on again. Logins are spaced while the device refuses them, so that the handshakes do not pile up |
| Address change | The stored host no longer answers | Find the device again by its MAC address (DHCP or a broadcast probe) and store the new address, only when the MAC address found there is the one of the entry |
| Lower login generation announced after a reset or downgrade | A camera announces `["1","2"]` where `["3"]` was known | Keep the higher generation known: below generation 3 a camera is sent a replayable form of the password, and whatever answers at that address could ask for it |
| Weaker scheme or another dialect announced | A device known on TPAP announces KLAP or AES; a camera known on TPAP announces the digest login; a camera address answers as a SMART device | Refuse the parameters rather than log in with them: whatever answers at that address could announce a weaker login to learn the password. The device is reported as no longer accepting its login scheme |

## DHCP host names

Tapo cameras, doorbells, camera hubs and chimes request their DHCP lease
under a host name made of their model in lower case, an underscore and a
suffix: for example `c210_<suffix>`, `d230_<suffix>`, `tc70_<suffix>`,
`td25_<suffix>`, `h200_<suffix>`. The model before the underscore,
upper-cased, is a readable name for a device found that way. Unconfirmed:
that the suffix is the end of the MAC address.

The smart hubs do not follow that pattern in a way that tells them from
other products: their host name is expected to start with `h1` (H100,
H110) or `kh1` (KH100), which plugs and other lines may share. Hubs use
several address ranges of the vendor: the H100 `3C:52:A1` (EU, firmware
1.2.3 to 1.5.10) and `9C:A2:F4` (AU, 1.5.23), the KH100 `A8:42:A1` (EU, 1.2.3
and 1.5.12), `F0:A7:31` (UK, 1.5.6) and `0C:EF:15` (UK, 1.7.5). The same
ranges serve cameras and plugs (`F0:A7:31` on a C100, a C325WB and a
C520WS, `3C:52:A1` on a C325WB). An H110 (EU, firmware 1.4.4) uses
`18:69:45`. The vendor holds many more address ranges, so a hub in a range
not seen yet is only found by its address. Unconfirmed: the host names,
expected to start with `h1` (`h100`, `h110`) and `kh1`; DHCP captures of a
few hubs of each model would confirm them.

Unconfirmed: which other lines (plugs, bulbs) follow the model-and-suffix
pattern.

## Sensitive members

These members identify a person, a home or an account. They never appear in
logs or diagnostics as they are.

| Source | Members |
|---|---|
| Current discovery answer | `device_id`, `owner`, `mac`, `ip`, `device_name`, `encrypt_info.key`, `encrypt_info.data`, and on mesh products `master_device_id`, `group_id`, `group_name` |
| Decrypted camera block | `connect_ssid`, `device_id`, `owner` |
| Legacy system information | `latitude`, `longitude`, `latitude_i`, `longitude_i`, `deviceId`, `hwId`, `oemId`, `alias`, `mac`, `mic_mac`, `ssid`, `username`, children `id` and `alias`, HomeKit `setup_code` and `setup_payload` |
| Stored parameters | Password, digest, private keys |

## How the integration does it

### Entry points

| Situation | Code | What happens |
|---|---|---|
| The user adds a device by address (optional port) | `custom_components/tapo_kasa/config_flow.py`, `TapoKasaConfigFlow.async_step_user`, `async_step_probe`, `_async_identify`, `async_step_identified` | `async_probe` runs in a task behind a progress screen (`async_step_probe`); the family it found, when it found one, is checked with `device_kind`; a failure returns to the address form with the error key of `_error`: `account_locked` (with the minutes left), `third_party_compatibility`, `unsupported_device` or `cannot_connect`. `async_step_identified` then claims the device (`_async_claim`) and asks for the account: `account` step for the smart dialect (e-mail and password), `cloud_password` step for the camera dialect (password only, user name `admin`) |
| DHCP reports a device | `TapoKasaConfigFlow.async_step_dhcp` | The MAC address of the lease is taken as the unique id first (`_async_bind`): a device that has an entry is recognised before anything is sent to it, and its entry follows it to the new address; a second DHCP flow for a device already being set up stops there. Any other device is identified with `async_probe`; a failure aborts the flow with the error key as its reason (`account_locked`, `invalid_auth`, `third_party_compatibility`, `unsupported_device`, `cannot_connect`), each translated. A device identified over HTTP keeps the MAC address of the lease. The device is offered for setup (`discovery_confirm` step) under the model the probe revealed, else the host name before its first underscore, upper-cased. A device whose MAC address the hub of a loaded entry lists, as a camera an H500 lists, is offered with the step `discovery_confirm_hub` instead, which names the hub and tells that the device will then be reached directly and that the hub no longer shows it. A device no hub lists by its MAC address is looked for again, once the account is accepted, by the identifier it reported at login, as some camera hub firmware may list a camera with the MAC address of the hub (Unconfirmed): a hub that lists that identifier is named in the step `hub_confirm` before the device is added (see [camera-hubs.md](../devices/camera-hubs.md#one-device-per-product)) |
| The user moves an entry to another address | `TapoKasaConfigFlow.async_step_reconfigure`, `async_step_reconfigure_host` | Same identification; the device must have the MAC address of the entry; the parameters found go through `renewed_connection`, which keeps the higher login generation and refuses another dialect or a weaker scheme as `unsupported_device`; `async_step_identified` then logs in with the stored account to make sure the device at the new address is the one of the entry |
| An entry is set up and its device refuses its stored login scheme | `custom_components/tapo_kasa/__init__.py`, `_async_connect` | See [Identification again after a firmware update](#identification-again-after-a-firmware-update) |

The DHCP matchers of `custom_components/tapo_kasa/manifest.json`:

| Matcher | Devices meant |
|---|---|
| `hostname: c[0-9][0-9][0-9]*_*` | Cameras |
| `hostname: d[0-9][0-9][0-9]*_*` | Doorbells and chimes |
| `hostname: tc[0-9][0-9]*_*` | Cameras of the TC line |
| `hostname: td[0-9][0-9]*_*` | Doorbells of the TD line |
| `hostname: h[2-9][0-9][0-9]*_*` | Camera hubs (H200, H500) |
| `hostname: h1*` with `macaddress: 3C52A1*`, `9CA2F4*` or `186945*` | Tapo smart hubs (H100, H110) of those ranges: `3C:52:A1` (H100 EU), `9C:A2:F4` (H100 AU), `18:69:45` (H110 EU). Unconfirmed: host name |
| `hostname: kh1*` with `macaddress: F0A731*`, `A842A1*` or `0CEF15*` | Kasa smart hubs (KH100) of those ranges: `F0:A7:31` (UK 1.5.6), `A8:42:A1` (EU), `0C:EF:15` (UK 1.7.5). Unconfirmed: host name |
| `registered_devices: true` | Any device that already has an entry, matched by MAC address, whatever its host name |

The smart hubs are matched by host name and address range together, since
their host name alone does not tell them from other products; a hub whose
MAC address lies in another range of the vendor is only found when it has
an entry. A plug or another device the integration does not drive that
matches a pattern is identified, then dropped with `unsupported_device`.

### The probe: `async_probe`

`custom_components/tapo_kasa/client/probe.py`, `async_probe(session, host,
*, port=None, timeout=DEFAULT_TIMEOUT) -> TapoKasaProbe`. Nothing it sends
carries a credential.

1. `_async_discover(host)` sends the current probe over UDP to the host
   alone, and the legacy probe alongside.
2. With an answer, `_identify(host, port, result)` derives the parameters
   and returns them with the MAC address, the model and the family.
3. Without one, `_async_probe_http` tries the HTTP requests of
   `_HTTP_PROBES` in turn; the result carries no MAC address, model or
   family (all three `None`).

`TapoKasaProbe` (frozen dataclass): `connection` (`TapoKasaConnection`),
`mac` (lower case, colon separated, or `None`), `model` (without its region,
or `None`), `device_type` (the announced family, or `None`).

Failures:

- a host that none of the HTTP requests reaches raises
  `TapoKasaConnectionError`;
- a description the client cannot drive, a first-generation Kasa device and
  a host that answers HTTP without being recognised raise
  `TapoKasaUnsupportedError`, whose `scheme` attribute holds the scheme the
  device announced, in lower case (`klap`, `aes`, `tpap`, `xor`), or `None`;
- a device whose logins are suspended, met by a `discover` request, the
  AES key exchange or the first request of a camera login, or already
  known as such, raises `TapoKasaLockoutError` with the seconds left;
- a camera that answers `-40211` gets the SPAKE2+ login, with the settings
  it offers to the `discover` request, or with the usual settings of the
  cameras when it offers none or refuses the request: the identification
  never tells whether the third-party compatibility setting turns the
  client away, which only the login may tell (see
  [tpap.md](tpap.md#third-party-compatibility));
- a SPAKE2+ offer the client cannot take raises `TapoKasaUnsupportedError`
  with the scheme `tpap`.

`async_probe_spake(session, known, *, port=None, timeout=DEFAULT_TIMEOUT)`
asks a known device for the SPAKE2+ login alone, through the `discover`
request on the channel of its dialect (plain HTTP on port 80 for the SMART
dialect, HTTPS on port 443 for the camera dialect, or the port given). A
SMART device whose reply grants the request gets the TPAP parameters of its
offer, or the usual ones when it offers none (a device whose third-party
compatibility keeps the older scheme answers `tpap_preferred: false`, yet
takes the login once it refused the older scheme); a camera gets the
parameters it offers, or the usual ones of the cameras when it refuses the
request with an error code, as firmware that only takes the SPAKE2+ login
may. A SMART device that refuses the request, a camera that grants it
without an offer and an answer that is not the one of a device give
`None`.

### UDP part: `_async_discover`

| Item | Value in the code |
|---|---|
| Ports | `_DISCOVERY_PORTS = (20002, 20004)` for the current probe; `_LEGACY_PORT = 9999` for the legacy one |
| Sockets | One datagram endpoint per port, created with `loop.create_datagram_endpoint(remote_addr=(host, port), family=AF_INET)`: each socket is connected to the host, so only datagrams from that host and port are received. No broadcast, no `SO_BROADCAST` |
| Sending | The current probe to both of its ports and the legacy probe to its port, all at once, again every `_DISCOVERY_INTERVAL = 0.7` s, within `_DISCOVERY_WINDOW = 2.0` s: at most three times per port |
| Current datagram | `_frame(payload, serial)`: header `_HEADER = Struct(">BBHHBBII")` with version `_FRAMING_VERSION = 2`, type `_MESSAGE_TYPE = 0`, operation `_OPERATION_PROBE = 1`, flags `_PROBE_FLAGS = 0x11`, reserved 0, a random 32-bit serial per call (`randbits(32)`), checksum computed over the datagram with `_CHECKSUM_SEED = 0x5A6B7C8D` at `_CHECKSUM_OFFSET = 12` |
| Payload | `_payload()`: `{"params":{"rsa_key":"<PEM>"}}` with a fresh RSA key of `_RSA_BITS = 2048` bits and exponent `_RSA_EXPONENT = 65537`, generated once per process (`functools.cache`) in the executor, outside the event loop. The private key is dropped at once: the encrypted block of camera answers is never decrypted |
| Legacy datagram | `_LEGACY_QUERY`, `{"system":{"get_sysinfo":{}}}`, obfuscated with the autokey XOR of first key `_LEGACY_KEY = 0xAB` (`_obfuscate`), without the length prefix of the TCP transport |
| Receiving | `_DiscoveryProtocol.datagram_received`: for the current probe, the 16-byte header is skipped without being checked and bytes 16 onwards are decoded as a JSON object, the first answer whose `result` member is an object being kept; for the legacy probe, the answer is de-obfuscated (`_clarify`) and kept when its `system.get_sysinfo` (or the `system` object nested in it, as cameras answer) names a family in `mic_type` or `type` (`_LEGACY_FAMILY_MEMBERS`). A datagram that is not JSON or holds nothing of that is ignored, and so is every datagram after the first one kept |
| Decision | A description ends the wait at once and is used, even when the legacy probe was answered too. A legacy answer with no description by the end of an interval raises `TapoKasaUnsupportedError(scheme="xor")` (`_LEGACY_SCHEME`): first-generation Kasa devices are not driven |
| Failures | A host name that does not resolve to an IPv4 address, an IPv6 address, a network that refuses the sockets and the end of the window all count as silence (`OSError`, which includes the timeout). The sockets are closed in every case |

### Decision rules of the integration

`_identify(host, port, result)` applies these rules to the `result` member
of the answer. Every member is read with its type checked: a member of
another type counts as absent.

| Step | Rule | Code |
|---|---|---|
| 1 | `device_type` must be a string and `mgt_encrypt_schm` an object, else `TapoKasaUnsupportedError()` (no scheme) | |
| 2 | `https` = `mgt_encrypt_schm.is_support_https is true` | |
| 3 | Login version = `mgt_encrypt_schm.lv` when it is a positive integer, else the highest element of the top-level `encrypt_type` array that reads as a decimal number of at most four digits (text or integer), else none | `as_integer(..., 1)` (`client/models.py`), `_generation`, `_GENERATION_DIGITS = 4` |
| 4 | SPAKE2+ offered when the array `tpap.pake` holds the integer 2 | `_SPAKE_SUITE = 2` |
| 5 | Scheme = `mgt_encrypt_schm.encrypt_type` when it is a non-empty string, else `encrypt_info.sym_schm` when it is a non-empty string, else `AES` when HTTPS is announced and the login version is 3 (`SECURE_GENERATION`), else `TPAP` when SPAKE2+ is offered, else none | `_SCHEME_AES`, `_SCHEME_KLAP`, `_SCHEME_TPAP` |
| 6 | Camera dialect when the family is `SMART.IPCAMERA` or `SMART.TAPODOORBELL` (`_CAMERA_FAMILIES`), or when HTTPS is announced and the scheme is `AES` or `TPAP` (`_CAMERA_SCHEMES`): the latter is how a camera hub (H200, H500) is told from a smart hub of the same family | |
| 7 | Transport (`TapoKasaEncryption`): in the camera dialect, `TPAP` when SPAKE2+ is offered or the scheme is `TPAP`, else `PASSTHROUGH`; in the SMART dialect, the transport of the scheme in `_SMART_SCHEMES` (`AES`, `KLAP` or `TPAP`), none for any other scheme | `_SMART_SCHEMES` |
| 8 | HTTPS flag and announced port: in the camera dialect, HTTPS when announced, for `PASSTHROUGH`, and for `TPAP` when `tpap.tls` is a positive integer, with `tpap.port` (TPAP only) else `mgt_encrypt_schm.http_port`; for a SMART device on `TPAP`, the TLS setting and port of its offer, read by `offered_channel` (the usual settings for what it leaves out: `tls` 0, port 80, suite 2); otherwise the announced HTTPS flag and `mgt_encrypt_schm.http_port`. A port is kept when it is an integer from 1 to 65535 | `offered_channel` in `client/tpap.py` |
| 9 | Refused with `TapoKasaUnsupportedError(scheme=<scheme in lower case>)` when the family does not start with `SMART` (`_FAMILY_PREFIX`), when it is `SMART.TAPOROBOVAC` (`_UNDRIVEN_FAMILIES`), when no transport was found, or when a SMART device offers a SPAKE2+ login the client cannot take (setup mode `pake` 0, no suite 2, `tls` other than 0 or 1, a port out of range); `dac` and `noc` are not looked at | |
| 10 | Port = the port given by the caller, else the announced one, else `KLAP_PORT = 80` without HTTPS, `CAMERA_PORT = 443` in the camera dialect, `KLAP_HTTPS_PORT = 4433` otherwise | |
| 11 | Dialect (`TapoKasaDialect`): `CAMERA` or `SMART` | |
| 12 | Login version stored: for `KLAP`, `max(lv, 2)` when a version was found (every smart-dialect device speaks KLAP version 2), else none, in which case the KLAP transport checks both versions; for every other transport, as found | |
| 13 | MAC address: `mac` with hyphens or colons removed must be 6 bytes of hexadecimal, stored lower case and colon separated (`_mac`); model: `device_model` before the first `(`, trimmed (`_model`) | |

The `tpap_preferred` member of a UDP answer is not read: a device that
announces `KLAP` or `AES` is driven with that scheme, and only its refusal
of that scheme leads to the SPAKE2+ login (see
[Identification again after a firmware update](#identification-again-after-a-firmware-update)).

Only the choice made is logged, in the words of the client (for example
"Discovery answered by a device of the klap scheme"); nothing the device
announced is logged as it is.

Results of these rules for typical answers (from the cases of
`tests/test_client_probe.py`):

| Answer | Stored connection |
|---|---|
| Camera, `encrypt_type: ["3"]`, `{"is_support_https": true}` (with or without `encrypt_info`) | `passthrough`, camera, HTTPS, port 443, login version 3 |
| Camera, `encrypt_type: ["1","2"]` and `encrypt_info.sym_schm: "AES"` | `passthrough`, camera, HTTPS, port 443, login version 2 |
| Camera with an empty scheme block | `passthrough`, camera, HTTPS, port 443, login version 3 |
| Camera announcing `http_port: 8443` | `passthrough`, port 8443 |
| Doorbell (`SMART.TAPODOORBELL`), camera hubs H200 and H500 (`SMART.TAPOHUB` with HTTPS and `["3"]`) | `passthrough`, camera, HTTPS, port 443, login version 3 |
| Camera or camera hub with `encrypt_type: ["4"]` and `tpap: {"pake": [2], "port": 443, "tls": 1}` | `tpap`, camera, HTTPS, port 443, login version 4 |
| Same with `encrypt_type: ["3"]` | `tpap`, login version 3: SPAKE2+ is preferred as soon as it is offered |
| Camera with `mgt_encrypt_schm.encrypt_type: "TPAP"`, `http_port: 4443`, `lv: 2` | `tpap`, port 4443, login version 2 |
| Camera with `tpap: {"pake": [2,5], "port": 0, "tls": 0}` and no HTTPS | `tpap`, camera, plain HTTP, port 80, login version 4 |
| Chime D100C, `KLAP`, `lv: 2`, `http_port: 80` | `klap`, smart, HTTP, port 80, login version 2 |
| Smart hub H100, H110 or KH100 announcing `KLAP` | `klap`, smart, HTTP, port 80, login version 2 |
| Smart hub H100 or chime announcing `AES`, `lv: 2` | `aes`, smart, HTTP, port 80, login version 2 |
| Smart hub announcing `AES` without `lv` | `aes`, smart, HTTP, port 80, no login version |
| Smart hub or chime announcing `TPAP` with `tpap: {"dac":0,"noc":0,"pake":[2],"port":80,"tls":0}` | `tpap`, smart, HTTP, port 80, login version 2 |
| Same offer with `port: 8080`, or `tls: 1` and `port: 443` | `tpap`, port 8080; or `tpap`, HTTPS, port 443 |
| Smart hub announcing `TPAP` without a `tpap` block | `tpap`, smart, HTTP, port 80 (usual settings) |
| Smart hub without a scheme in its block but with a `tpap` offer | `tpap`, smart, HTTP, port 80 |
| Chime or KH100 with `tpap_preferred: false` and a `tpap` block, announcing `KLAP` | `klap`: a device that still announces KLAP is driven with KLAP |
| KLAP without `lv` | `klap`, no login version: both KLAP versions are checked |
| KLAP with `lv: 1` | `klap`, login version 2 |
| KLAP with `is_support_https: true` | `klap`, HTTPS, port 4433 |
| Plug announcing `TPAP` (`tpap_preferred: true`) or `AES` | `tpap` or `aes`, smart: identified, then refused by `device_kind` (see below) |
| `HOMEWIFISYSTEM` without scheme block; empty answer; `device_type` that is not a string; scheme block that is not an object | refused, `scheme` `None` |
| `HOMEWIFISYSTEM` with a KLAP scheme block | refused, `scheme` `klap` (the family has no `SMART` prefix) |
| `IOT.SMARTPLUGSWITCH` on KLAP; `IOT.SMARTBULB` announcing `XOR`; `IOT.IPCAMERA` with HTTPS only | refused, `scheme` `klap`, `xor`, `None` |
| `SMART.TAPOROBOVAC` on AES, KLAP or TPAP | refused, `scheme` `aes`, `klap` or `tpap` |
| Smart hub KH100 on 1.8.0 announcing `TPAP` with `tpap: {"tls":0,"dac":1,"noc":1,"pake":[2],"port":80}` | `tpap`, smart, HTTP, port 80, login version 2 |
| Smart hub offering TPAP with `tls: 2`, `pake: [0]`, `pake: [5]` or a port that is not an integer | refused, `scheme` `tpap` |
| Smart hub announcing an unknown scheme | refused, with that scheme in lower case |
| `SMART.TAPOHUB` with HTTPS but an `encrypt_type` array whose highest generation is not 3 and no `tpap` | refused, no scheme |

### HTTP part: `_async_probe_http`

The requests of `_HTTP_PROBES` are tried in this order; the first one
answered by a device of its scheme wins. The port given by the caller, when
there is one, is used by every request. The `discover` request and the
camera login request carry the headers of the vendor application
(`APP_HEADERS`: `requestByApp: true`, `User-Agent: Tapo CameraClient
Android`; with `Accept: application/json` and `Referer: <origin>`); the
KLAP and AES requests carry those of their transports.

| Order | Function | Request | Classification |
|---|---|---|---|
| 1 | `_async_probe_tpap` | `discover` login request to `http://<host>:<port or 80>/` (`DISCOVER_PARAMS`, sent by `async_login_request`) | A granted reply with a `tpap` offer, or with `tpap_preferred: true` (`_SPAKE_PREFERENCE`): `tpap`, smart dialect, with the settings of the offer or the usual ones (`_smart_spake`); an offer the client cannot take raises `TapoKasaUnsupportedError(scheme="tpap")`. A lockout raises `TapoKasaLockoutError`. Anything else, `tpap_preferred: false` included: not decided, next request |
| 2 | `_async_probe_klap` | `POST http://<host>:<port or 80>/app/handshake1` with 16 random bytes and `Content-Type: application/octet-stream` | HTTP 200 and exactly 48 bytes: `klap`, smart dialect, plain HTTP, no login version (found later from the proof). Any other answer, the `200 OK` page and a 403 included: not KLAP |
| 3 | `_async_probe_aes` | RSA key exchange of `TapoKasaAesTransport.async_handshake` to `http://<host>:<port or 80>/app`, with an empty account that is never sent | Key handed out: `aes`, smart dialect, plain HTTP, login version 2 (`_AES_LOGIN_VERSION`; every AES firmware that announces a login version announces 2; Unconfirmed: for one found without its UDP answer). Refusal with `1003` (the transport raises `TapoKasaUnsupportedError` naming TPAP): `tpap`, smart dialect, with the usual settings (as a firmware that moved to TPAP answers while its third-party compatibility is on). A lockout, announced by the reply or already known for the device, raises `TapoKasaLockoutError`. Any other refusal (`TapoKasaDeviceError`): not AES |
| 4 | `_async_probe_camera` | `POST https://<host>:<port or 443>` with `{"method":"login","params":{"cnonce":"<8 random bytes as 16 upper-case hexadecimal digits>","encrypt_type":"3","username":"admin"}}`, on a connection of its own closed once the answer is read, as every request of the camera dialect | `error_code` equal to `CODE_MISSING_PARAMS` (`-40211`): the `discover` request is sent to the same origin; `tpap` (`_camera_spake`) with the settings it offers, or with the usual ones of the cameras (HTTPS, the typed port or 443, `pake` `[2]`) when it offers none or refuses the request. `result.tpap.pake` holding 2: `tpap`. `error_code` equal to `CODE_INVALID_NONCE` (`-40413`) or `CODE_SESSION_EXPIRED` (`-40401`): `passthrough`, login version from `result.data.encrypt_type` (none when the generations are absent, as in a suspension announced at the root). A lockout, announced by the reply or already known for the device, raises `TapoKasaLockoutError`. Anything else: not a camera |

A camera reached through `_camera_spake` takes HTTPS unless its offer names
`tls` 0, and the port given, else the offered one, else 443 (80 over plain
HTTP).

The login requests among these, the `discover` requests, the AES key
exchange and the first request of a camera login, go through the memory of
suspended logins that the transports share (`async_login_request` and the
guard of `TapoKasaAesTransport`, see
[Transports](transports.md#login-guard-and-suspended-logins)): while a
device suspends its logins, none of them is sent to it and the
identification ends with `TapoKasaLockoutError` and the seconds left, and a
suspension one of them meets is remembered for the transports that follow,
the one of the configuration flow included. A camera whose logins are
suspended is therefore never identified as a camera while the suspension
lasts. The KLAP `handshake1` is not a login request and is sent
regardless.

The HTTP status of a JSON reply is not examined: only its JSON is. A reply
that is not JSON or not a device answer (`TapoKasaResponseError`, logged
"Answer of the host is not the one of a device") and a request that cannot
connect move on to the next request. When every request failed to connect,
`TapoKasaConnectionError` is raised (chained to the last failure); when at
least one port answered but nothing was recognised,
`TapoKasaUnsupportedError` without a scheme. The time limit of each exchange
is `DEFAULT_TIMEOUT = 10.0` s. None of the requests opens a session: the
KLAP handshake is never completed and the AES key is never used for a
login.

Not implemented: the legacy XOR request on TCP 9999. A first-generation Kasa
device that stays silent over UDP is reported unsupported (or unreachable).

### After the probe

| Step | Code | Behaviour |
|---|---|---|
| Family check | `custom_components/tapo_kasa/client/device.py`, `device_kind` | Run by the config flow when the probe revealed a family. A family ending in `HUB` is a hub in both dialects (smart hubs H100, H110, KH100; camera hubs H200, H500). Otherwise, in the smart dialect only a family containing `CHIME` is accepted; every other smart family (plugs, switches, bulbs) raises `TapoKasaUnsupportedError`, shown as `unsupported_device`. In the camera dialect a family containing `DOORBELL` is a doorbell, anything else a camera. A device identified over HTTP is checked the same way once its identity is read after login |
| Login | `TapoKasaConfigFlow._async_login` | One login, with `retries=0`, so that a refused account is presented once. A device that refuses the login by announcing another scheme (`TapoKasaUnsupportedError` with a scheme the client speaks, `_announced_scheme`) is tried once more with that scheme, through `renewed_connection`, without any further attempt on the account. A login still refused that way gives `login_scheme`; a compatibility refusal gives `third_party_compatibility` |
| Identity | `TapoKasaConfigFlow._async_bind`, `_async_claim` | The MAC address revealed by the probe is the unique id of the entry (`format_mac`). A device identified over HTTP gets the MAC address read at login; a device without a usable MAC address is refused. Before the login, a device without a known MAC address is matched with the entries by host and port |
| Storage | `TapoKasaConfigFlow._async_login` | Entry data: `host`, `username`, `password`, `connection`, `kind` and `device_id`. `connection` holds `TapoKasaConnection.as_dict()` without the host: `port`, `encryption` (`passthrough`, `tpap`, `klap` or `aes`), `dialect` (`camera` or `smart`), `https`, `login_version`. `kind` is the kind of the device read at login and `device_id` the identifier it reported then. Every flow that logs in stores both: the addition of a device by hand or from its discovery, a reauthentication and a new address; the reconfiguration of the camera account alone does not log in and keeps them, and the setup of the entry never writes them |
| Parameters found again | `custom_components/tapo_kasa/coordinator.py`, `renewed_connection` | Parameters found again (reconfigure, identification at setup, scheme change at login) must keep the dialect and must not name a weaker scheme (`_STRENGTHS`: `aes` below `klap` below `tpap` in the SMART dialect, `passthrough` below `tpap` in the camera dialect), else `TapoKasaUnsupportedError` without a scheme. They keep the highest login generation known: the one found or the one stored |
| Automatic ports | `custom_components/tapo_kasa/client/const.py`, `AUTOMATIC_PORTS` | 443, 80 and 4433 are the ports the probe chooses by itself. Any other stored port was chosen by the user: it is passed again to `async_probe` and `async_probe_spake` when the device is identified anew, and offered back by the address form of a reconfiguration |

### Identification again after a firmware update

A firmware update can move a device to another login scheme (KLAP to TPAP on
the smart hubs and chimes, the digest login to TPAP on cameras), and the
third-party compatibility setting can turn local applications away. The
integration speaks every login scheme the current firmware of the supported
devices announces, the SPAKE2+ login of TPAP included (see
[tpap.md](tpap.md)), and learns the scheme of a device again by itself when
a firmware update changes it. It handles both cases at setup, in
`_async_connect` of `custom_components/tapo_kasa/__init__.py`.

| Step | Behaviour |
|---|---|
| Trigger at setup | `async_connect` with the stored parameters raises `TapoKasaUnsupportedError` naming a scheme, or `TapoKasaCompatibilityError`. An unsupported error without a scheme (a family the client does not drive) is raised as it is. Logged at info level: "Identifying %s again because it refuses its stored login scheme" |
| Trigger while running | A refresh that meets either error calls `TapoKasaCoordinator.async_handle_failure`, which schedules one reload of the entry ("Reloading %s because it no longer accepts its login scheme"); the setup that follows goes through the steps below. A paired device asks the coordinator of its hub, so the entry is reloaded once |
| New firmware without a new scheme | A successful refresh of the device reached directly that reports another firmware than the one the running setup read schedules one reload of the entry too ("Reloading %s because its firmware changed from %s to %s", `_async_follow_firmware` in `custom_components/tapo_kasa/coordinator.py`), outside the setup and the unload, so that the components the new firmware lists are read; the stored parameters are kept, and a refusal at the setup that follows goes through the steps below. A device paired with a hub needs no reload: the hub reads its components again |
| Port | The stored port is passed on only when it is not one of `AUTOMATIC_PORTS` |
| SPAKE2+ first | When the stored scheme is not TPAP and the refusal is a compatibility refusal or names TPAP, `async_probe_spake` asks the device for the SPAKE2+ login alone, since its UDP answer may still announce the older scheme. Parameters found that way are opened at once; a device that refuses them in turn with `TapoKasaUnsupportedError` is logged ("%s refuses the SPAKE2+ login it offers, identifying it in full") and identified in full. A `TapoKasaCompatibilityError` of that login (a camera that refuses `pake_register`, see [tpap.md](tpap.md#third-party-compatibility)) settles the cause: the full identification is skipped and the failure row below applies, with the stored parameters kept. A camera that takes `pake_register` and refuses the proof raises `TapoKasaAuthError`, which starts the reauthentication |
| Full identification | `async_probe` with the port above |
| Check | `renewed_connection(known, found)`: another dialect or a weaker scheme is refused, the higher login generation is kept |
| Login and storage | The device is opened with the parameters found; the entry data are updated only once that login succeeded, so that a transient or forged answer never replaces the parameters of the latest successful login |
| Failure | A compatibility refusal raises the `third_party_compatibility` repair issue at once and is not counted. Any other unsupported answer of these steps (`TapoKasaUnsupportedError`, with or without a scheme, from `async_probe_spake`, `async_probe`, `renewed_connection` or the login with the parameters found) adds one to the count of the entry in `_SCHEME_REFUSALS`, a counter by entry id kept in the data of Home Assistant, and the `login_scheme` repair issue is raised once the count reaches `_SCHEME_FAILURES` (2), since a device still starting after its update may offer nothing usable at first. The count is kept in memory only, so a restart of Home Assistant starts it over; a setup that fails for another reason (a device out of reach, refused credentials, a lockout, a compatibility refusal) leaves it as it is, so the two attempts need not follow each other; only a successful setup and the removal of the entry clear it. The setup raises `ConfigEntryNotReady`, retried after `_COMPATIBILITY_RETRY = 30` s for a compatibility refusal; a lockout met on the way raises the `device_locked` repair issue and is retried after the time the device announced, or after `LOCKOUT_DELAY` (1800 s, `custom_components/tapo_kasa/client/const.py`) when it announced none |
| Success | The count of refused attempts and the repair issues of `_LOGIN_ISSUES` (`login_scheme`, `third_party_compatibility`, `device_locked`) are cleared |

An H100 announces TPAP from firmware 1.7.10 on. Unconfirmed: that its
SPAKE2+ login then carries `passwd_id` 2 and the cipher `aes_128_ccm`; see
[tpap.md](tpap.md#unconfirmed-points).

### Tests

`tests/wire_discovery.py`, `DiscoveryWire`, replaces
`loop.create_datagram_endpoint` and plays the device: it checks each probe
the way a device depends on it (header fields, payload length, checksum, a
2048-bit RSA key with exponent 65537, a payload holding only
`params.rsa_key`; the obfuscated system information request for the legacy
probe) and fails the test at once when a probe is wrong, since a real device
would only stay silent. It answers from the port it listens on with a framed
`{"error_code":0,"result":{...}}`, or with obfuscated system information,
and, for a camera, builds a real `encrypt_info` block (RSA-OAEP with SHA-1,
AES-128-CBC) for the key of the probe. It can lose probes, send noise before
the answer and refuse endpoints. Its descriptions `CAMERA`, `CAMERA_SPAKE`,
`CAMERA_HUB`, `STORAGE_HUB`, `CHIME`, `CHIME_SPAKE`, `CHIME_KEY_EXCHANGE`,
`HUB`, `HUB_KLAP`, `HUB_SPAKE`, `KASA_HUB` and `IR_HUB` are typical
answers. `tests/test_client_probe.py` holds the decision cases summarised
above, the frame vectors below, the legacy cases, the HTTP identification
cases (each scheme, the `discover` offers, the camera that turns the client
away, locked devices) and the cases of `async_probe_spake`.

### Status by feature

| Feature | Status |
|---|---|
| Current probe, unicast to one host, ports 20002 and 20004, three sendings | Implemented |
| Broadcast discovery of every device of a network | Not implemented |
| Decryption of `encrypt_info` | Not implemented (not needed for the parameters) |
| Reading of the sleep and battery members of the 20004 answer of battery devices | Not implemented |
| Legacy probe on UDP 9999 | Partially implemented: sent alongside the current probe to recognise a first-generation Kasa device, which is refused |
| Parameters of cameras, doorbells and camera hubs (camera channel and TPAP) | Implemented |
| Parameters of SMART devices on KLAP, AES and TPAP over plain HTTP or TLS without certificate check | Implemented (only smart hubs and chimes then pass the family check) |
| Parameters of robot vacuums, first-generation Kasa devices and TPAP offers with a checked certificate | Not implemented: refused with their scheme |
| Identification over HTTP | Implemented: `discover`, KLAP `handshake1`, AES key exchange, camera login request, in that order |
| Legacy XOR request on TCP 9999 | Not implemented |
| DHCP discovery | Implemented (host name patterns of cameras, doorbells, chimes and camera hubs; host names with address ranges of the smart hubs; registered devices) |
| Storage of the parameters, and identification again when the device refuses its stored scheme, SPAKE2+ first | Implemented |
| Repair issues of a refused login scheme and of the third-party compatibility setting | Implemented |

## Test vectors

Every value was computed for this document and checked again with a
standard CRC-32 and AES implementation.

**Legacy autokey XOR.** `{"system":{"get_sysinfo":{}}}` (29 bytes) gives

```
d0f281f88bff9af7d5ef94b6d1b4c09fec95e68fe187e8caf08bf68bf6
```

and `{"system":{"get_sysinfo":{"err_code":0}}}` (41 bytes) gives

```
d0f281f88bff9af7d5ef94b6d1b4c09fec95e68fe187e8caf08ba9ccbecc93f09ffb9ebc86b6cbb6cb
```

Reversing either gives the plaintext back.

**CRC-32.** The CRC of the ASCII text `123456789` is `cbf43926`.

**Header without payload.** Version 2, type 0, operation 1, length 0,
flags 0, reserved 0, serial 0; with the placeholder `5a6b7c8d` the CRC is
`463cb5d3`:

```
020000010000000000000000463cb5d3
```

**Probe with a payload.** Flags `0x11`, serial `0x01020304`, payload
`{"params":{"rsa_key":"X"}}` (26 bytes, length field `001a`); CRC
`cce1d1f9`:

```
02000001001a110001020304cce1d1f97b22706172616d73223a7b227273615f6b6579223a2258227d7d
```

**Minimal answer.** Flags 0, serial 0, payload `{"error_code":0,"result":{}}`
(28 bytes); CRC `680e7088`:

```
02000001001c000000000000680e70887b226572726f725f636f6465223a302c22726573756c74223a7b7d7d
```

It is a well-formed answer describing no device.

**Sizes of a real probe.** RSA 2048: DER 294 bytes; PEM 451 characters;
payload 485 bytes (length field `01e5`); datagram 501 bytes. The RSA-OAEP
ciphertext of `encrypt_info.key` is 256 bytes, 344 base64 characters.

**AES-128-CBC with PKCS#7 (decrypted camera block).** Key
`000102030405060708090a0b0c0d0e0f`, vector
`101112131415161718191a1b1c1d1e1f`, plaintext
`{"connect_type":"wireless","http_port":443}` (43 bytes) gives the base64
ciphertext

```
7kGmQAn8wQLtMnpur9QYqziXnoLsz6ifpZBJQ7l8/sfbsCcij53Fk6XlRxdT8i9q
```

## Unconfirmed points

- Whether a device stays silent when the checksum or the flags of a probe
  are wrong; captures of answers to corrupted probes would confirm it.
- Whether current firmware still answers the probe without a key, and
  whether cameras then leave `encrypt_info` out.
- Whether devices echo the serial number of the probe in their answer.
- Which devices answer only on UDP 20004 when awake.
- The JSON types of `battery_charging`, `power_save_status` and `lens_mask`
  in the 20004 answer of a sleeping battery device; the short
  `"sleep": false` blips; that a device ignores a connection attempt from its
  own gateway address.
- That `owner` is the MD5 of the account e-mail address, and whether the
  e-mail is hashed as stored or in lower case.
- The meaning of `sv` and of `new_klap` beyond telling KLAP version 2, and
  that `ANS` is what makes the Kasa app log in with the trimmed, lower-case
  e-mail and `kasaSetup`; the certificate exchanges that `dac` and `noc`
  announce (device attestation, operational certificate), which the
  SPAKE2+ login does not need.
- Whether a camera announcing `["4"]` and a `tpap` block accepts the
  challenge and digest login on every firmware; it may, depending on its
  third-party compatibility (C101 5.0 on 1.4.3, C121 on 1.9.4, C510W on
  1.3.4 once the setting was on).
- Whether the TPAP `discover` request counts towards the lockout of SMART
  devices and of cameras that offer TPAP; it counts on cameras of the older
  secure login (C460 1.2.2).
- Which camera models do not count the first request of a login towards
  their lockout; a C460 on firmware 1.2.2 counts every request of the login
  phase.
- Whether any firmware answers both the legacy and the current probe.
- That the suffix of the DHCP host names of cameras (`c` and three digits),
  doorbells and chimes (`d` and three digits), cameras of the TC line (`tc`
  and two or three digits) and camera hubs (`h` and three digits) is taken
  from the MAC address, and which other lines use the model-and-suffix form.
- The host names of the smart hubs; the H100 uses the address ranges
  `3C:52:A1` and `9C:A2:F4`, the H110 `18:69:45`, the KH100 `A8:42:A1`,
  `F0:A7:31` and `0C:EF:15`.
- That a device identified by its answer to the AES key exchange alone
  expects login version 2; every AES firmware that announces a version
  announces 2.
- Whether a smart hub (H100, firmware 1.7.10) finds the target devices of its
  local actions by sending the current probe to UDP 20002 and accepts their
  announcements on UDP 21112; a capture of the vendor app creating a local
  action on such a hub would confirm it.
