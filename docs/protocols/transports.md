# Transports

This document describes the transports that protect the control channel of
the Tapo and Kasa devices of the smart and legacy dialects: the legacy XOR
obfuscation of the first Kasa generation on TCP port 9999, KLAP versions 1
and 2 over HTTP (and HTTPS on a few devices), and the AES secure passthrough
with its RSA key exchange over plain HTTP that older smart-dialect firmware
speaks. For each one it gives the framing, the handshake, the key
derivation, the encryption, the sequence numbers, the session lifetime and
its renewal, the HTTP details, the reactions of the devices to errors, the
accounts and default credentials, which device families use it, test vectors,
and how the integration implements and selects it. Two minor transports of
the same product range, the plain JSON over TLS of older robot vacuum
firmware and the HTTPS settings and video endpoints of the first-generation
Kasa cameras, are described briefly.

It covers the Tapo plugs, power strips, switches, bulbs, light strips, smart
hubs (H100, KH100, H110), the Tapo chime (D100C), the robot vacuums, the
newer Kasa plugs, switches and hub (KH100), and the first-generation Kasa
plugs, strips, switches, dimmers, bulbs and cameras. The HTTPS control
channel of Tapo cameras, doorbells and camera hubs is described in
[camera-channel.md](camera-channel.md), and the SPAKE2+ login (TPAP) that
recent firmware of every line moves to in [tpap.md](tpap.md). How a client
learns which transport a device speaks is in [discovery.md](discovery.md);
the requests carried inside a transport (dialects, batches, child relay,
error codes) are in [requests.md](requests.md).

## Contents

- [Overview](#overview)
- [Conventions shared by the HTTP transports](#conventions-shared-by-the-http-transports)
- [Accounts and default credentials](#accounts-and-default-credentials)
- [Legacy XOR transport](#legacy-xor-transport)
- [KLAP](#klap)
- [AES secure passthrough over HTTP](#aes-secure-passthrough-over-http)
- [Other transports of the product range](#other-transports-of-the-product-range)
- [Failures, retries and lockouts](#failures-retries-and-lockouts)
- [How the integration implements the transports](#how-the-integration-implements-the-transports)
- [Unconfirmed points](#unconfirmed-points)

## Overview

| Transport | Carrier, default port | Authentication | Protection of the messages | Families | Integration |
|---|---|---|---|---|---|
| Legacy XOR | TCP 9999, length-prefixed messages | none | Autokey XOR obfuscation (no secret) | `IOT.SMARTPLUGSWITCH`, `IOT.SMARTBULB` on original firmware; the system information of the EC70 and EC71 cameras | Not implemented |
| KLAP version 1 | HTTP 80 | Proof of knowledge of `MD5(MD5(user) ‖ MD5(password))` | AES-128-CBC with a counter in the vector, SHA-256 signature | `IOT.SMARTPLUGSWITCH` on firmware of 2020-2021 (HS100 UK hardware 4.1) | Implemented |
| KLAP version 2 | HTTP 80; HTTPS 4433 when announced | Proof of knowledge of `SHA-256(SHA-1(user) ‖ SHA-1(password))` | Same as version 1 | Every smart-dialect device announcing `KLAP` (plugs, strips, switches, bulbs, smart hubs, chime, some robot vacuums), and legacy-dialect devices announcing `lv` 2 | Implemented; only the smart hubs and the chime are then driven |
| AES secure passthrough | HTTP 80 | RSA key exchange, then a login with hashed account | AES-128-CBC under a session key and vector, base64 inside JSON | Older firmware of the smart-dialect plugs, switches and hubs (H100 EU up to 1.5.10, KH100 up to 1.5.6) | Implemented for the smart hubs and the chime |
| Plain JSON over TLS with a token | HTTPS 4433 | Login with the upper-case hexadecimal MD5 of the password | TLS only | Robot vacuums on older firmware | Not implemented |
| Kasa camera endpoint (LINKIE) | HTTPS 10443 | HTTP Basic: the Kasa account with the MD5 of its password, or the fixed account `admin` | Base64 of XOR obfuscation | `IOT.IPCAMERA` (EC60; KC100, KC110, KC200) | Not implemented |
| Kasa camera video endpoint | HTTPS 19443 | HTTP Basic with the Kasa account | TLS only | First-generation Kasa cameras (EC60, EC70, EC71, KC100, KC110, KC200) | Not implemented |
| Camera HTTPS channel | HTTPS 443 | Challenge and digest login, or plain-hash login | AES-128-CBC envelope inside TLS | Cameras, doorbells, camera hubs | Implemented, see [camera-channel.md](camera-channel.md) |
| TPAP | HTTP 80, HTTPS 443 or 4433 | SPAKE2+ | AES-128-CCM frames | Newest firmware of every line | Implemented for the camera dialect, the smart hubs and the chime, see [tpap.md](tpap.md) |

The transport carries opaque JSON text: it does not care about the request
dialect. KLAP carries the smart dialect as well as the legacy one; XOR
carries the legacy dialect only; the AES secure passthrough carries the
smart dialect.

The same model can move from one transport to another with a firmware update
(`AES` to `KLAP`, then `KLAP` to `TPAP`), and the "Third-Party Compatibility"
setting of the vendor app changes what some firmware accepts. A transport
that suddenly fails with a password that did not change is the first sign of
such a move; see [discovery.md](discovery.md#when-stored-parameters-go-stale).

## Conventions shared by the HTTP transports

### Requests

- Every exchange is an HTTP/1.1 `POST`. There is no `GET`, no logout and no
  keep-alive request.
- Bodies are sent whole, with a `Content-Length` header; chunked transfer
  encoding is never used. The AES key exchange is refused with HTTP 500 when
  `Content-Length` is missing.
- Devices answer uncompressed and do not look at `Accept`, `Accept-Encoding`
  or `User-Agent` on these transports. Unconfirmed: that no firmware checks
  them; no failure has been tied to them.
- The `Host` header carries the address, with the port when it is not the
  default port of the scheme.
- No request is redirected; a client does not follow redirects, since the
  request may carry credentials.

### Cookies

The session cookie of KLAP and of the AES secure passthrough arrives in one
non-standard `Set-Cookie` header that holds two pairs separated by a
semicolon, without attributes:

```
Set-Cookie: TP_SESSIONID=<opaque token>;TIMEOUT=86400
```

- `TP_SESSIONID` identifies the session. It is sent back byte for byte,
  without quoting, as the only cookie of every later request:
  `Cookie: TP_SESSIONID=<token>`.
- `TIMEOUT` is the announced lifetime of the session. Devices do not tolerate
  receiving it back as a cookie.
- Under the cookie rules of RFC 6265, `TIMEOUT=...` is an unknown attribute
  of `TP_SESSIONID`, not a second cookie: a strict cookie parser drops it.
  A client reads the raw `Set-Cookie` values instead: split each value on
  `;`, trim, split each part on the first `=`, and keep both names, whether
  `TIMEOUT` sits in the same header value or in a header of its own.
- A shared cookie store gets in the way: a default store ignores cookies set
  by hosts addressed by IP address (the session would never be sent back), a
  permissive store may send `TIMEOUT` or a stale `TP_SESSIONID` with the
  first exchange of the next handshake, and a quoting store may alter the
  value. The `Cookie` header is written by hand and the store is kept out.

### TLS

Only the HTTPS variants are concerned (KLAP on port 4433, the Kasa camera
endpoints on ports 10443 and 19443, and the camera channel described
elsewhere).

- The certificates are self-signed and match no host name; they are not
  verified.
- Old firmware only negotiates cipher suites that current TLS stacks leave
  out of their defaults. A client appends these suites to its default list:
  `AES256-GCM-SHA384`, `AES256-SHA256`, `AES128-GCM-SHA256`,
  `AES128-SHA256`, `AES256-SHA`, `AES128-SHA`, `ECDHE-RSA-AES128-SHA`,
  `ECDHE-RSA-AES256-SHA`.
- The first-generation Kasa cameras have a self-signed certificate with a
  weak key, and a client allows TLS versions down to 1.0 to reach them.
  Unconfirmed: the highest version each model offers.
- The transport protocol inside TLS is unchanged.

### Connections

- Some firmware closes the TCP connection after each answer without
  announcing it: the P100, and camera hubs such as an H200 (hardware 1.0,
  firmware 1.7.5), whose answers even carry `Connection: keep-alive`. The
  next request written on a pooled connection then fails with "server
  disconnected", even when it follows the previous answer by a fraction of
  a millisecond, as the first request after a login does. The session
  survives: it is identified by its cookie or its token, not by the
  connection, so the request can be sent again at once on a new
  connection. A new connection for every request avoids the failure: an
  H200 answered every exchange that way, and almost none on pooled
  connections. The integration sends every request of the camera dialect
  (the camera channel, its logins and TPAP frames of cameras and camera
  hubs) on a connection of its own, with `Connection: close`, and closes
  that connection once the answer is read whatever the answer announces;
  the SMART dialect keeps its connections open for the next request (see
  [HTTP exchanges](#http-exchanges)).
- Some cameras reset a connection after a while of use and then refuse new
  connections for several seconds (see
  [What the devices do](#what-the-devices-do)): nothing reaches the device
  during that time, so a request refused that way can be sent again, a
  write included.
- One exchange at a time per device: the counters and keys of a session
  only make sense in the order the device receives the requests, and two
  handshakes at once cancel each other.
- Several clients (the vendor app, another home automation system) can hold
  sessions on one device at once, but a device keeps only a few and may
  evict one at any time; the only symptom is the loss of the session.
  Unconfirmed: how many sessions each device keeps; opening sessions from
  several clients until the first one is refused would tell.

### Time limits

A device answers a request within a second or two. A hub answering for many
children can take longer: a KH100 with 15 children needed 5.8 s for one
batch. A time limit of 10 s per HTTP exchange (connection, request and
complete answer) leaves room for such answers; 5 s is too short for a busy
hub.

## Accounts and default credentials

### The account of the owner

KLAP and the AES secure passthrough authenticate with the TP-Link cloud
account of the owner: the e-mail address as user name and the account
password. The cloud is never contacted: the device holds a hash of the pair,
pushed by the cloud when the device was bound to the account.

- Both texts are hashed exactly as the account holds them: UTF-8,
  case-sensitive, no trimming, no Unicode normalisation.
- The e-mail address keeps the capitalisation used at sign-up
  (`Owner@Example.com` is not `owner@example.com`). A user who types it in
  another case gets a proof mismatch; this is a frequent cause of "wrong
  credentials".
- A proof mismatch with correct credentials, or an HTTP 403 on the first
  KLAP exchange (seen on an H100 with firmware 1.7.10), has been cured by
  turning the "Third-Party Compatibility" setting of the vendor app off and
  on again and accepting the terms it then shows, presumably because the
  cloud pushes the hash to the device again. The setting appeared with
  recent firmware; it can be turned off when two-factor authentication is
  enabled on the account.
- The camera channel uses another account scheme (fixed user name `admin`
  and the cloud password, or a camera account): see
  [camera-channel.md](camera-channel.md).
- The first-generation Kasa cameras take the account in HTTP Basic
  authentication: on the `/data/LINKIE.json` variant of the
  [Kasa camera endpoint](#kasa-camera-endpoint), the e-mail address and the
  lower-case hexadecimal MD5 of the password; on the
  [video endpoint](#kasa-camera-video-endpoint), the e-mail address and a
  form of the password that is Unconfirmed.

### Default credentials

These pairs are built into the firmware or the vendor apps. They are given
as they are because a client needs them.

| User name | Password | Where it applies |
|---|---|---|
| `kasa@tp-link.net` | `kasaSetup` | Kasa devices on KLAP. A Kasa device bound to an account answers, apparently at random, with the hash of this pair instead of the hash of the account of its owner |
| *e-mail of the owner* | `kasaSetup` | Kasa devices on KLAP bound to an account: switches and plugs (KP303 hardware 2.0 firmware 1.1.2, HS210 hardware 2.0 and 2.1 firmware 1.1.0 and 1.1.5, HS220 hardware 2.0 firmware 1.0.8) accept the e-mail of the owner with `kasaSetup` in place of the account password. Unconfirmed: which form of the e-mail the device holds (as typed, or trimmed and in lower case), and that the Kasa app chooses this pair when the discovery answer carries `ANS` |
| `admin` | `21232f297a57a5a743894a0e4a801fc3` | First-generation Kasa cameras (Basic authentication of the `/data/LINKIE2.json` variant of the Kasa camera endpoint). The password is the lower-case hexadecimal MD5 of `admin`, used as a literal text |
| `test@tp-link.net` | `test` | Tapo devices that were never bound to an account, on the AES secure passthrough and on the plain JSON over TLS |
| `admin` | `admin` | Tapo cameras not yet set up, login generation other than 3 |
| `admin` | `TPL075526460603` | Tapo cameras not yet set up, login generation 3 |
| *empty* | *empty* | KLAP devices never bound to an account: they answer with the hash of the empty pair |

Because a KLAP device proves which hash it holds in its first answer, a
client can check any number of these pairs against one answer without
another request and without any risk of lockout (see
[Checking the proof](#checking-the-proof)). A match on a built-in pair must
not be stored as the credentials of the device: the next handshake of a
bound Kasa device may match the account of the owner again.

## Legacy XOR transport

The first generation of Kasa plugs, power strips, wall switches, dimmers,
bulbs and light strips take their requests on TCP port 9999, obfuscated with
an autokey XOR. Nothing is secret: the obfuscation has a fixed key and no
login exists. Every device on the network can be controlled by anyone who
reaches the port. The EC70 and EC71 Kasa cameras answer their system
information read on the same port, and nothing else is known of them there.

### Framing

```
message = length ‖ obfuscated
length  = 4 bytes, unsigned big-endian: number of bytes of `obfuscated`
```

Obfuscation of the UTF-8 JSON text `p[0..n-1]`:

```
k[0]   = 0xAB            (decimal 171)
c[i]   = p[i] XOR k[i]
k[i+1] = c[i]
```

Reversal of `c[0..n-1]`:

```
k[0]   = 0xAB
p[i]   = c[i] XOR k[i]
k[i+1] = c[i]
```

Each byte of the stream is the key of the next one: the obfuscation restarts
at `0xAB` with every message. The answer has the same framing: the client
reads 4 bytes, then exactly that many bytes, and reverses the obfuscation.

The UDP form of the same obfuscation, on UDP port 9999, carries no length
prefix; it is used for discovery (see
[discovery.md](discovery.md#legacy-kasa-discovery-on-udp-9999)).

### Exchange

- The client opens a TCP connection to port 9999, writes one message and
  reads one answer.
- The request is a legacy-dialect object, for example
  `{"system":{"get_sysinfo":{}}}`; several modules and commands can be merged
  into one object and are answered together (see
  [requests.md](requests.md)). There is no envelope, no session and no
  sequence number.
- The first request sent to a device is `{"system":{"get_sysinfo":{}}}`
  alone: some devices crash when they are asked for modules they do not
  have.
- Devices cannot build large answers. Clients keep the expected size of an
  answer under a budget: about 16 384 bytes in general and 4 096 bytes for
  bulbs and light strips, splitting their reads into several requests
  beyond it (estimates: 1 024 bytes for `system.get_sysinfo`, 256 per
  additional module, 2 048 for usage statistics). Unconfirmed: the exact
  size at which each device fails, and how it fails (truncated answer,
  closed connection or silence).

### Connection handling

- Unconfirmed: whether a device keeps the connection open for several
  requests; clients open one per exchange or keep it until an error.
- Unconfirmed: port 9999 serves one connection at a time and refuses the
  others while it is busy; a client then tries again two seconds later, up
  to three times. Opening two connections at once to a plug would confirm
  it.
- A refused connection, a host that is down and an unreachable network are
  failures that another attempt does not cure at once; any other error while
  connecting or exchanging is worth another attempt.
- Unconfirmed: some devices that fail KLAP still answer on port 9999 without
  authentication.

### Devices

| Family | Models on XOR (firmware) |
|---|---|
| `IOT.SMARTPLUGSWITCH` | Plugs HS100, HS103, HS105, HS110, KP100, KP105, KP115, KP125, KP401, EP10; strips HS107, HS300, KP200, KP303, KP400, EP40; switches HS200, HS210, KS200, KS200M; dimmers HS220, ES20M, KP405, KS220, KS220M, KS230, on their original firmware |
| `IOT.SMARTBULB` | Bulbs KL50, KL60, KL110, KL110B, KL120, KL125, KL130, KL135, LB100, LB110, LB120, LB130, LB230; light strips KL400L5, KL400L10, KL420L5, KL430 |
| `IOT.IPCAMERA` (Unconfirmed for these models) | Cameras EC70 and EC71: `{"system":{"get_sysinfo":{}}}` only, read for the Wi-Fi signal and the MAC address; no setting is written (see [../devices/cameras/README.md](../devices/cameras/README.md#system-information-of-the-ec70-and-ec71)) |

Later firmware of several of these models moved to KLAP (see
[KLAP](#klap)), and some hardware revisions moved to the smart dialect
entirely (HS200 hardware 5, HS220 hardware 3, EP25).

### Test vectors

`{"system":{"get_sysinfo":{}}}` (29 bytes) gives the TCP message

```
0000001dd0f281f88bff9af7d5ef94b6d1b4c09fec95e68fe187e8caf08bf68bf6
```

and `{"system":{"get_sysinfo":{"err_code":0}}}` (41 bytes) gives

```
00000029d0f281f88bff9af7d5ef94b6d1b4c09fec95e68fe187e8caf08ba9ccbecc93f09ffb9ebc86b6cbb6cb
```

### In the integration

Not implemented. `TapoKasaEncryption` in
`custom_components/tapo_kasa/client/models.py` has no value for this
transport and no transport class is registered for it. The probe sends the
legacy `get_sysinfo` datagram to UDP port 9999 alongside the current probe,
only to recognise a first-generation device, which it refuses with
`TapoKasaUnsupportedError` carrying the scheme `xor`; nothing is sent to TCP
port 9999. A device that announces `XOR` in an answer to the current probe
is refused the same way (see
[discovery.md](discovery.md#udp-part-_async_discover)).
Implementing it needs a new `TapoKasaEncryption` value, a transport class
registered for it with a TCP exchange of its own (the HTTP helper does not
apply), the legacy dialect in the request layer, the legacy probe in
discovery, and the legacy device kinds.

## KLAP

KLAP carries JSON text between a client and a device over HTTP. A session is
opened by two exchanges in which each side proves that it knows the same
authentication hash, derived from the account; the password itself never
travels. Both seeds and the hash then give an AES-128 key, the prefix of the
initialisation vectors, a signed 32-bit counter and the prefix of the
signatures. Every request advances the counter, is encrypted with a vector
ending with the counter and travels behind a SHA-256 signature.

The two versions differ in two places only: the formula of the
authentication hash and what the two handshake proofs cover. Paths, cookies,
key derivation, framing and cipher are the same, and nothing on the wire
names the version.

Notation: `A ‖ B` is the concatenation of byte strings; `MD5`, `SHA1`,
`SHA256` are raw binary digests (16, 20 and 32 bytes); `X[a:b]` is bytes `a`
to `b-1` of `X`; `i32be(n)` is the 4-byte big-endian two's complement form
of the signed 32-bit integer `n`; `"lsk"` is the ASCII bytes of the text.
`C` is the client seed, `D` the device seed, `A` the authentication hash.

### Endpoint

| Element | Value |
|---|---|
| Scheme | `http`; `https` when the device announces `is_support_https: true` |
| Port | a port given by the user; else `mgt_encrypt_schm.http_port` of discovery; else 80 for `http`, 4433 for `https` |
| First exchange | `POST <scheme>://<host>:<port>/app/handshake1` |
| Second exchange | `POST <scheme>://<host>:<port>/app/handshake2` |
| Requests | `POST <scheme>://<host>:<port>/app/request?seq=<n>` |
| Content type | `Content-Type: application/octet-stream` on every exchange, the encrypted JSON included; it is the only type devices are known to accept |
| Bodies | raw binary, with `Content-Length` |

Every known KLAP device over plain HTTP listens on port 80. The only HTTPS
case seen is a robot vacuum (RV30 Max) on port 4433; inside TLS the protocol
is unchanged.

Request heads as they reach a device (values in angle brackets vary; the
other headers are the defaults of the HTTP stack and are not examined):

```
POST /app/handshake1 HTTP/1.1
Host: 192.0.2.20
Content-Length: 16
Content-Type: application/octet-stream

POST /app/handshake2 HTTP/1.1
Host: 192.0.2.20
Cookie: TP_SESSIONID=<token>
Content-Length: 32
Content-Type: application/octet-stream

POST /app/request?seq=-1845326871 HTTP/1.1
Host: 192.0.2.20
Cookie: TP_SESSIONID=<token>
Content-Length: <32 + 16 k>
Content-Type: application/octet-stream
```

### Authentication hash

Version 1:

```
A = MD5( MD5(utf8(user)) ‖ MD5(utf8(password)) )             16 bytes
```

Version 2:

```
A = SHA256( SHA1(utf8(user)) ‖ SHA1(utf8(password)) )        32 bytes
```

The user is the e-mail address of the account, the password the account
password, both exactly as the account holds them (see
[Accounts and default credentials](#accounts-and-default-credentials)). The
device holds `A` for the account it is bound to.

### First exchange: handshake1

Request: `POST /app/handshake1`, no cookie, body `C`: 16 bytes from a
cryptographically secure generator.

Answer on success: HTTP 200, a body of exactly 48 bytes, and the session
cookie:

```
body[0:16]   D       device seed
body[16:48]  P1      device proof

version 1:   P1 = SHA256( C ‖ A )
version 2:   P1 = SHA256( C ‖ D ‖ A )

Set-Cookie: TP_SESSIONID=<token>;TIMEOUT=86400
```

`A` is the hash the device holds. The device answers any client seed this
way, whoever asks: the first exchange is also a credential-free way to tell
that a device speaks KLAP (see
[discovery.md](discovery.md#identification-without-udp)).

Other answers seen:

| Answer | Meaning |
|---|---|
| HTTP 200 with a body of another size: the 6-byte body `200 OK`, or the HTML page `<html><body><center>200 OK</center></body></html>` | The firmware does not serve KLAP on this port any more: it moved to the SPAKE2+ login (TPAP), as the HS200 (US, hardware 5.26 and 6.6) on firmware 1.4.0 Build 260910 did; its `discover` request then gets an offer, or `tpap_preferred: false` without one while Third-Party Compatibility is on, and the login runs with the usual settings (see [tpap.md](tpap.md#discover-request)). Not a credential problem |
| HTTP 403 | The device refuses the logins of local applications: seen on an H100 with firmware 1.7.10 until "Third-Party Compatibility" was turned off and on again, and on camera hubs (H200), which do not speak KLAP. Unconfirmed: a D100C chime on firmware 1.3.1, or after some time of use, answers it too, cured by a reset or by turning "Third-Party Compatibility" off and on and restarting the chime (see [chimes.md](../devices/chimes.md#quirks)). Not a credential problem: the remedy is the setting of the vendor app |
| HTTP 500 or above | The device is too busy to open a session; the exchange can be tried again later |
| HTTP 404 | Unconfirmed: a firmware that moved to another scheme |

How the integration classifies these answers (`_async_handshake` and
`_handshake_failure` in `custom_components/tapo_kasa/client/klap.py`):

| Answer to `handshake1` or `handshake2` | Error raised | What follows |
|---|---|---|
| 403 | `TapoKasaCompatibilityError` | The `third_party_compatibility` error or repair issue; the setup is tried again after 30 s at the earliest, and the device is asked the TPAP `discover` request first (see [discovery.md](discovery.md#identification-again-after-a-firmware-update)) |
| 500 or above | `TapoKasaConnectionError` | Handled as a failure to reach the device |
| Any other error status | `TapoKasaResponseError` | Handled as an unusable answer |
| 200 to `handshake1` with a body that is not 48 bytes long | `TapoKasaUnsupportedError` naming TPAP | The device is identified again, the SPAKE2+ login first |
| 200 to `handshake1` with a proof no account matches | `TapoKasaAuthError` | The credentials are reported refused; `handshake2` is not sent |

### Checking the proof

The client recomputes `P1` from `C`, `D` and the hash of the account it
believes the device holds, and compares in constant time. Since the device
computes `P1` from its own hash, the client can check any number of
candidate accounts, and both versions, against one answer, without another
request:

- a match gives the version and the account at once (no collision between
  the two forms exists in practice);
- no match is the only sign of wrong credentials a KLAP device ever gives:
  it answers no status code for a wrong account, and the client simply never
  sends the second exchange. The device sees nothing, and no lockout after
  failed KLAP handshakes is known.

The candidates worth checking are, in order: the account typed by the user;
the same with its e-mail trimmed and in lower case; the e-mail as typed and
then trimmed and in lower case with the password `kasaSetup`; the built-in
pairs of [Default credentials](#default-credentials); and the empty pair.
The pair that matched is the `A` of the session.

### Second exchange: handshake2

```
POST /app/handshake2
Cookie: TP_SESSIONID=<token from handshake1>
body = P2                 32 bytes

version 1:   P2 = SHA256( D ‖ A )
version 2:   P2 = SHA256( D ‖ C ‖ A )
```

In version 2 the device seed comes first, the reverse of `P1`. The expected
answer is HTTP 200 with an empty body. Any other status is a protocol failure,
not a credential failure: the hash was already proven by `P1`. A 403 is read
as for `handshake1`, a refusal of local applications. Unconfirmed: that a
device answers 403 to `handshake2` after it answered `handshake1`, which is
not expected in normal operation.

When the device sets no `TP_SESSIONID` cookie, the handshake goes on and no
cookie is sent afterwards. Unconfirmed: which firmware does so.

### Session keys

Identical in both versions; only the length of `A` differs.

```
K     = SHA256( "lsk" ‖ C ‖ D ‖ A )[0:16]      AES-128 key
F     = SHA256( "iv"  ‖ C ‖ D ‖ A )            32 bytes
IVP   = F[0:12]                                 prefix of every vector
seq0  = signed 32-bit big-endian integer of F[28:32]
S     = SHA256( "ldk" ‖ C ‖ D ‖ A )[0:28]      prefix of every signature
```

- The labels are the ASCII bytes `lsk`, `iv` and `ldk`, without terminator.
- `seq0` comes from the last four bytes of `F`, not from the bytes that
  follow the vector prefix.
- The counter is a signed 32-bit integer, from -2147483648 to 2147483647:
  as likely to be negative as positive.

### Requests

```
seq        = previous seq + 1          (the first request uses seq0 + 1)
IV         = IVP ‖ i32be(seq)          16 bytes
plaintext  = UTF-8 JSON text of the request
ciphertext = AES-128-CBC( K, IV, PKCS#7(plaintext) )     1 to 16 padding bytes
signature  = SHA256( S ‖ i32be(seq) ‖ ciphertext )       32 bytes
body       = signature ‖ ciphertext

POST /app/request?seq=<seq>
Cookie: TP_SESSIONID=<token>
```

- The counter is advanced before each request; each value is used once.
- The query value is the signed decimal form of the counter, with a minus
  sign when negative and no padding: `?seq=271635495`, `?seq=-692953613`.
- The signature is a plain hash over the prefix, the counter and the
  ciphertext (not an HMAC, not over the plaintext).
- A body is always `32 + 16 k` bytes long, `k ≥ 1`.

### Answers

HTTP 200 and a body with the same framing, for the counter of the request it
answers:

```
body[0:32]   signature = SHA256( S ‖ i32be(seq) ‖ body[32:] )
body[32:]    AES-128-CBC( K, IVP ‖ i32be(seq), PKCS#7(answer) )
```

The device keeps no counter of its own: the answer uses the same vector and
counter as the request. A client checks, in this order: the length (at least
48 bytes, `length − 32` a multiple of 16), the signature in constant time,
the decryption and its padding, then the JSON. The decrypted text is the
answer of the dialect, for example
`{"error_code":0,"result":{"model":"D100C"}}`.

| HTTP status | Meaning | Reaction |
|---|---|---|
| 200 | Answer present | Check and decrypt as above |
| 403 | The device no longer knows the session (lifetime over, evicted, restarted); empty body | Forget the session, open a new one and send the request again: an ordinary renewal, not an error worth reporting. The request did not reach the device, yet the integration only repeats reads (see [requests.md](requests.md#retries)) |
| 500 or above | The device is too busy to serve the request | Keep the session, which the device still knows, and report a failure to reach the device |
| other | Unexpected | Protocol failure: forget the session |

Some firmware answers a request it cannot serve with the short HTML page
`<html><body><center>200 OK</center></body></html>` instead of a message,
sometimes with status 200 and sometimes without any HTTP status line (which
an HTTP parser rejects as a malformed answer). It is seen on legacy-dialect
devices when the answer would exceed about 4 KiB, or when the request names a
module the firmware rejects. It is not a session problem: a new handshake
does not help, fewer methods per request does. Legacy-dialect devices over
KLAP are therefore asked for about 2 048 bytes of answer per request at most.

An expired session can also show as a valid KLAP message whose decrypted
JSON is `{"error_code": 9999}` (session timed out); see
[requests.md](requests.md) for the codes inside an answer.

### Session lifetime and renewal

- The lifetime is the `TIMEOUT` pair of the `handshake1` cookie, in seconds.
  KLAP devices announce 86 400 (24 hours). Unconfirmed: that no device
  announces another value; a client uses 86 400 when nothing is announced.
- It runs from the answer to `handshake1`. A client renews the session some
  time before its end, because device clocks drift and a renewed session
  costs less than a refused request: 1 200 s (20 minutes) earlier is usual,
  which renews a 24-hour session every 23 h 40 min.
- There is no way to extend a session: renewal is a complete new handshake
  (new seeds, new cookie, new keys, new counter). The old session is not
  closed on the device.
- The announced lifetime is not always honoured. One Kasa switch (HS200 US,
  hardware 5.0, firmware 1.1.2, not bound to an account) announces
  `TIMEOUT=86400` and answers 403 exactly 300 s after each handshake. A new
  handshake and the same request then succeed every time: a 403 is an
  ordinary, silent renewal trigger.
- Unconfirmed: whether a device rejects a counter that skips values, repeats
  one or goes backwards; clients keep strict increments.
- The counter can start anywhere in its range. Unconfirmed: whether a device
  wraps from 2147483647 to -2147483648; a client opens a new session instead
  of going past the last value.

### Version 1 or version 2

| Family | `mgt_encrypt_schm` | Version |
|---|---|---|
| `SMART.*` | `KLAP`, any `lv` or none, HTTP or HTTPS | 2 |
| `IOT.*` | `KLAP`, `lv` absent or 1, HTTP | 1 |
| `IOT.*` | `KLAP`, `lv` 2 or more (often with `new_klap: 1`), HTTP | 2 |
| `IOT.*` | `KLAP` with HTTPS | not seen |

Version 1 has only been seen on legacy-dialect devices; every smart-dialect
device uses version 2. When discovery gave no login version, one
`handshake1` answer is enough to find it by checking both forms of `P1`.

Devices seen on KLAP (plain HTTP, port 80, unless noted):

| Family | Models (hardware / firmware) | Version | Dialect |
|---|---|---|---|
| `SMART.TAPOCHIME` | D100C US 1.0 / 1.1.3 | 2 | smart |
| `SMART.TAPOHUB` (smart hub) | H100 AU 1.0 / 1.5.23 | 2 | smart |
| `SMART.KASAHUB` | KH100 / 1.5.12 and 1.7.5 | 2 | smart |
| `SMART.TAPOBULB` | L510E 3.0 / 1.1.2, L530E 3.0 / 1.1.0 and 1.1.6, L535 / 1.1.8, L630 1.0 / 1.1.2, L430C / 1.0.4, L430P / 1.0.9, L900-5 1.0 / 1.1.0, L920-5 1.0 / 1.1.0 and 1.1.3, L930-5 1.0 / 1.1.2 and 1.2.5 | 2 | smart |
| `SMART.TAPOPLUG` | P100 / 1.4.0, P105 / 1.2.5, P110 / 1.3.0 and 1.3.1, P110M / 1.2.3, P115 / 1.1.3, P116M / 1.4.4, P125M / 1.1.0, P135 / 1.2.0, P210M / 1.0.3, P300 / 1.0.13 and 1.0.15, P304M / 1.0.3, P306 / 1.1.2, P316M 1.6 / 1.0.5, TP10 / 1.2.5 | 2 | smart |
| `SMART.TAPOSWITCH` | S500 / 1.2.0, S505D / 1.1.0, S515D 1.6 / 1.0.4, TS15 / 1.2.2 | 2 | smart |
| `SMART.KASAPLUG`, `SMART.KASASWITCH` | EP25 2.6 / 1.0.3, EP40M / 1.1.0, KP125M / 1.2.3, HS200 5.26 / 1.0.3, KS205 / 1.1.0, KS225 / 1.1.0 and 1.1.1, KS240 / 1.0.7 | 2 | smart |
| `SMART.TAPOROBOVAC` | RV30 Max US 1.0 / 1.2.0, HTTPS port 4433, no `lv` | 2 | smart |
| `IOT.SMARTPLUGSWITCH`, recent firmware | KS230 US 2.0 / 1.1.4, HS300 US 2.0 / 1.1.6, HS200 US 5.0 / 1.1.2, KP400 3.0 / 1.1.0, HS103, KP200, KP303, EP10 | 2 | legacy |
| `IOT.SMARTPLUGSWITCH`, firmware of 2020-2021 | HS100 UK 4.1 / 1.0.6 and 1.1.0 | 1 | legacy |

Cameras, doorbells and camera hubs never use KLAP. Several plugs and
switches moved on from KLAP to TPAP with firmware 1.4.x (P110 EU 1.4.0,
P110M FR 1.4.1, EP25 2.6 / 1.4.1, KP125M 1.4.1, HS200 5.26 / 1.4.0,
S505D 1.4.0).

Unconfirmed: some legacy-dialect devices answer `handshake1` with a proof
that matches neither version for the account of the owner, apparently
because their secret was provisioned by the cloud; a capture of such a
device would tell which hash it holds.

### What travels inside

The transport takes a JSON text and returns a JSON object.

- Legacy dialect: the bare legacy object, compact, for example
  `{"system":{"get_sysinfo":{}}}`, without envelope.
- Smart dialect: `{"method":"<name>","request_time_milis":<Unix time in
  ms>,"terminal_uuid":"<24 base64 characters>","params":{...}}`, several
  methods batched under `multipleRequest`. The chime also accepts requests
  without `request_time_milis` and `terminal_uuid`, and JSON with blanks
  after separators. See [requests.md](requests.md).

### Test vectors

Inputs common to both versions:

```
user       alice@example.com
password   correct horse battery staple
C          000102030405060708090a0b0c0d0e0f
D          f0e1d2c3b4a5968778695a4b3c2d1e0f
request    {"method":"get_device_info"}                      (28 bytes)
answer     {"error_code":0,"result":{"model":"D100C"}}       (43 bytes)
```

Version 1:

```
A          cc321ece547df16616cfe91b4cc44a88
P1         10a0c8f63e8af29ac31c64827871d8464aacca61b1055b7fefc7770e23344c42
P2         e2ad85b4219021810fee80cd165ab88c66960c23c9a909fb3ef75533572f2e50
K          fe16853cb6979a60d272291762edb432
IVP        c8ab13a776f13aa60f340b17
seq0       271635494        (1030d426)
S          796d223e466b7441fc3c0dde551e4194d108182b86c0fe61a192708c

first request: seq = 271635495 (1030d427)
IV         c8ab13a776f13aa60f340b171030d427
URL        /app/request?seq=271635495
body       f70927982a5ade23d3a09f5b6dd25ac672184817e45ecc4cdcd0aab3d86fda38   (signature)
           f9cdf79f80d5c597677099934a34378929689629dc198cacdfbeffef13f5a64e   (ciphertext)

answer body for seq = 271635495
           360dd3a545d507415ef992a3d1d4855d8310faf4ac93eaaaf84f1e45b3b0a4c6
           9d69e3f30b249ddc3f772ac312b73c3255cfd579b2f4fe51c8c7e9d794bc9192
           29945b72294b50f3b498dafda843c3a5
```

Version 2:

```
A          f51ae4710e6ef35dcf47ba0848742ad524f1422a26f96325bbe6fa661a045d71
P1         342036b9a71dfb16d060b49c54e77e3eac7ddd53f08410712c1e1cdbb15f61f6
P2         e94d1437a8723394ad7f9eb3df71b6eb28fa6fe426338c9a01879a0982c8565f
K          76148bd4a0787452b1a7c796e37d51df
IVP        19b326baa4da1bf74990283a
seq0       -692953614       (d6b25df2)
S          063dbd96b600f171a3a46b13a9ac5bb9b418e9a197caca0ba56d8cbd

first request: seq = -692953613 (d6b25df3)
IV         19b326baa4da1bf74990283ad6b25df3
URL        /app/request?seq=-692953613
body       46790c5ea27a37f4c8ff77f5b5bdea10449d7b738bd25faf33a2e18a3d2b2203   (signature)
           cccc56bdcbe015bc2ce28a5af4227e8a020c47e9b24eec004226ad8aa7c0a474   (ciphertext)

answer body for seq = -692953613
           b765e841837af602ad8b2eff9f8453ce908197cf89ca35aecf96013954c4abe2
           ce78ceeef30d7fbde7141747fa91f69d6f1ea415205e41dce0a28363fe57412f
           7ae2473639bee73a7ab6274d95b1862d
```

Authentication hashes of the candidate pairs (user name typed as
` Alice@Example.com`, with a leading blank and capitals, for the first two
rows):

| Pair | Version 1 `A` | Version 2 `A` |
|---|---|---|
| ` Alice@Example.com` / `kasaSetup` | `4c7ede2f20c7cbdf9b3d628f83115715` | `b17ef9dae48b0035780f0c725b568dccfd80aa365163181be7019fdd48d8ee7e` |
| `alice@example.com` / `kasaSetup` | `15ad911ffd31c0bd5f81c8c336fe3abd` | `92aa8bb511becffc610417a20ce72b79227e16d28f238a5736441a480ec4677c` |
| `kasa@tp-link.net` / `kasaSetup` | `74b751bdd208bc155ae2a6d4167cc44d` | `49fc4839a2733ffbf464337648f65dc411778d4c03ec82c5e4cccc682163fa64` |
| `admin` / `21232f297a57a5a743894a0e4a801fc3` | `1a96f0ae7f6afebd5581d4b3bbc779c6` | `38a683df4da56f99ad4dc5d1bf1d034073874bfa3111a2496db63cb4aff921d6` |
| `test@tp-link.net` / `test` | `a7317ea07dd83e3393fb702d9bf309a7` | `7d5ae9ac18f5bb37843a4577867dd4348d8dff26c4b261ebff1b74d88adc063b` |
| `admin` / `admin` | `8a8a1be8f0812b28de1e5f93e56b1ab2` | `0582c1b461af01ecc2529c83601a6782bc265d07b8b6a82ab5bf17659203642c` |
| `admin` / `TPL075526460603` | `09d5fb8956c706a5670dee59c089fb2f` | `0bbc86e253d6ec408779409e61556a363e3d36c1ab8ecd30d1a5513fc8e363da` |
| empty / empty | `5873dd45edd01f09c1ef2e7819369e8e` | `b8628ab91c74f531603f6d5b45e730e54c123a7247b8978272c03f1e13560cea` |

Base64 of the hash of the account of the vectors, the form a client can
store instead of the password: `zDIezlR98WYWz+kbTMRKiA==` (version 1),
`9RrkcQ5u813PR7oISHQq1STxQiom+WMlu+b6ZhoEXXE=` (version 2).

### Constants

| Constant | Value |
|---|---|
| Default port, HTTP / HTTPS | 80 / 4433 |
| Paths | `/app/handshake1`, `/app/handshake2`, `/app/request` |
| Query parameter | `seq` (signed decimal) |
| Session cookie, lifetime pair | `TP_SESSIONID`, `TIMEOUT` (seconds) |
| Announced lifetime | 86 400 s |
| Seeds | 16 bytes each |
| Proofs, signatures | 32 bytes (SHA-256) |
| `handshake1` answer | exactly 48 bytes |
| Key | label `lsk`, 16 bytes |
| Vector prefix | label `iv`, 12 bytes |
| Counter | signed 32-bit big-endian, from digest bytes 28 to 31, advanced before use |
| Signature prefix | label `ldk`, 28 bytes |
| Cipher | AES-128-CBC, PKCS#7 |
| Smallest message | 48 bytes, `(length − 32) mod 16 = 0` |
| Setup password | `kasaSetup` |

## AES secure passthrough over HTTP

Older firmware of the smart-dialect plugs, switches, bulbs and smart hubs
protects its channel with an RSA key exchange followed by AES. The client
sends an RSA public key; the device answers with an AES key and vector
encrypted for it; every later request is encrypted with that key and vector,
wrapped in a `securePassthrough` request. A login request inside the
envelope exchanges the hashed account for a token, which every later request
carries in its address.

### Endpoint and headers

| Element | Value |
|---|---|
| Key exchange and login | `POST http://<host>:<port>/app` |
| Requests after login | `POST http://<host>:<port>/app?token=<token>` |
| Port | a port given by the user; else `mgt_encrypt_schm.http_port` (80); else 80 |
| Headers | `Content-Type: application/json`, `requestByApp: true`, `Accept: application/json` |
| Body | compact JSON, with `Content-Length` (the device answers HTTP 500 to a key exchange without it) |

### RSA key exchange

The client generates an RSA key pair: 1024-bit modulus, public exponent
65537. It may keep the pair for the life of its configuration, or draw a new
one for each key exchange. This pair has nothing to do with the 2048-bit key
of the discovery probe.

Request:

```json
{"method":"handshake","params":{"key":"-----BEGIN PUBLIC KEY-----\n<base64 of the DER, on one line>\n-----END PUBLIC KEY-----\n"}}
```

The key is the X.509 SubjectPublicKeyInfo form, PEM armoured with the base64
of its DER encoding on a single line, each line followed by a line feed
(written `\n` inside the JSON string). With a 1024-bit key the DER is 162
bytes, the PEM 269 characters and the compact body 314 bytes; the same body
with blanks after the separators is 318 bytes. Unconfirmed: whether a device
also accepts the PEM wrapped at 64 characters per line (compact body of 320
bytes) or a body with blanks; capturing the answer of a P100 on AES firmware
to both would tell.

Answer:

```json
{"error_code":0,"result":{"key":"<base64>"}}
```

```
K   = RSA-PKCS#1-v1.5-decrypt(private key, base64-decode(result.key))     32 bytes
key = K[0:16]        AES-128 key of the session
iv  = K[16:32]       initialisation vector of the session
```

The answer also sets the session cookie, in the form described in
[Cookies](#cookies): `TP_SESSIONID=<token>;TIMEOUT=<lifetime>`. Devices on
this transport announce `TIMEOUT=1440`. Unconfirmed: the unit of that value
(1 440 seconds is 24 minutes, 1 440 minutes is 24 hours); a session kept
idle past 24 minutes, then used, would tell. Reading it as seconds is the
safe choice: the session is only renewed more often than needed. Clients
that find no `TIMEOUT` take 86 400 seconds.

`error_code` values of the key exchange: `0` success; `-1010` invalid public
key (Unconfirmed: its exact meaning; a device that answers it is not
reachable over this transport with that key); `1003` on firmware that moved
to TPAP but still announces this transport while Third-Party Compatibility
is on (HS200 US, hardware 5.26 and 6.6, firmware 1.4.0 Build 260910), at the
first key exchange, before any credential is sent, or at any later one once
the firmware was updated; such firmware takes the SPAKE2+ login with the
usual settings (plain HTTP, port 80). A code of the retryable set means
another key exchange is needed (see [requests.md](requests.md)).

### Envelope

Every request after the key exchange, the login included, travels inside:

```json
{"method":"securePassthrough","params":{"request":"<base64 of AES-128-CBC(key, iv, PKCS#7(JSON of the inner request))>"}}
```

and is answered by:

```json
{"error_code":0,"result":{"response":"<base64 of AES-128-CBC(key, iv, PKCS#7(JSON of the inner answer))>"}}
```

- The key and the vector are the same for every message of the session, in
  both directions: there is no counter and no signature.
- The outer `error_code` concerns the envelope: a code of the retryable set
  (`9999` session timed out, `1002`, `1112`, `-1001`) means the session is
  gone and a new key exchange and login are needed; a code of the
  authentication set (`-1501`, `1111`, `1100`, `1003`, `-1005`) means the
  account is refused, and a new key exchange is needed before any other
  attempt.
- The inner answer carries its own `error_code` and `result`, the business
  of the request layer (see [requests.md](requests.md)).
- Unconfirmed: some firmware puts plain JSON instead of encrypted base64 in
  `result.response`; a client then tries to decrypt and, failing that,
  reads the text as JSON.
- An envelope refused at the top without `result.response` carries no inner
  answer: its code is the one to read.

### Login

The inner request:

```json
{"method":"login_device","params":{"username":"<U>","password2":"<P2>"},"request_time_milis":<Unix time in ms>}
```

| Member | Value |
|---|---|
| `params.username` | `U = base64( lower-case hexadecimal SHA-1 of the e-mail address )` |
| `params.password2` | login version 2 (`lv: 2` in discovery): `P2 = base64( lower-case hexadecimal SHA-1 of the password )` |
| `params.password` | instead of `password2` when the device announces no login version or another one: `base64( password )`, the password itself, merely encoded |
| `request_time_milis` | current Unix time in milliseconds, integer (spelt this way) |

The inner answer is `{"error_code":0,"result":{"token":"<token>"}}`. The token
goes into the query of every later request: `/app?token=<token>`.

- After a refused login, the device requires a new key exchange: a second
  login on the same key exchange is answered `9999`.
- The device holds the hash of the e-mail address exactly as the account was
  created. When the address typed differs from its trimmed lower-case form,
  both forms are worth a login, each after a key exchange of its own; the
  form the device accepted is the one to keep.
- `1003` answered to the login, after a key exchange that went through, only
  means the session is lost; answered to the key exchange it means the
  firmware moved to TPAP (see above).
- `-1501` (login error, account not accepted) is the usual answer to a wrong
  account. A device that was never bound to an account accepts the vendor
  default `test@tp-link.net` / `test`; that pair must not be tried in place
  of the account of a configured device, since it would hide a changed
  password.
- Unconfirmed: whether devices on this transport lock logins after a number
  of failures, as TPAP firmware does; none is known.

### Session lifetime

The session (key, vector, cookie and token) lasts until the `TIMEOUT` the
key exchange announced; clients renew it some time before the end with a
new key exchange and login (20 minutes earlier is usual, half the lifetime
for a lifetime shorter than 40 minutes). A `9999` at the top of an answer
means the device dropped it sooner, and leads to the same renewal. A failed
connection does not end the session: the device identifies it by its cookie
and token, not by the connection.

### Devices

| Family | Models on AES (firmware; `lv` 2 unless noted) |
|---|---|
| `SMART.TAPOPLUG` | P100 1.1.3 (no `lv`) and 1.3.7, P110 1.0.7 (no `lv`) and 1.2.3, P115 1.2.3, P135 1.0.5, P300 1.0.7 |
| `SMART.TAPOBULB` | L510 1.0.5, L530 1.0.6, L900 1.0.11 (no `lv`) and 1.0.17, L920 1.0.7 (no `lv`) |
| `SMART.KASAPLUG` | EP25 1.0.1 and 1.0.2, KP125M 1.1.3 |
| `SMART.KASASWITCH` | HS220 hardware 3.26 1.0.1, KS205 1.0.2, KS225 1.0.2, KS240 1.0.4 and 1.0.5 |
| `SMART.TAPOHUB` (smart hub) | H100 EU 1.2.3, 1.5.5, 1.5.10 |
| `SMART.KASAHUB` | KH100 1.2.3, 1.5.6 |

Every one of these models moved to KLAP with a later firmware. Unconfirmed:
whether current firmware of the H110 still accepts it, and that H110
firmware 1.5.4 refuses both the KLAP and the AES key exchange and only
speaks TPAP.

### Test vectors

AES-128-CBC with key `000102030405060708090a0b0c0d0e0f` and vector
`101112131415161718191a1b1c1d1e1f`:

```
inner request  {"method":"get_device_info"}                      (28 bytes, padded to 32)
envelope       {"method":"securePassthrough","params":{"request":"AoTU/alSJog6QIUAiFg+poqOeIoym5tr6MEsEcHy66o="}}
```

Login parameters for the account `user@example.com` / `secret`:

```
SHA-1 of the e-mail, hex     63a710569261a24b3766275b7000ce8d7b32e2f7
username                     NjNhNzEwNTY5MjYxYTI0YjM3NjYyNzViNzAwMGNlOGQ3YjMyZTJmNw==
SHA-1 of the password, hex   e5e9fa1ba31ecd1ae84f75caaa474f3a663f05f4
password2 (login version 2)  ZTVlOWZhMWJhMzFlY2QxYWU4NGY3NWNhYWE0NzRmM2E2NjNmMDVmNA==
password (other versions)    c2VjcmV0
```

The login of version 2 at Unix time 1 700 000 000 000 ms, with the same key
and vector:

```
inner request  {"method":"login_device","params":{"password2":"ZTVlOWZhMWJhMzFlY2QxYWU4NGY3NWNhYWE0NzRmM2E2NjNmMDVmNA==","username":"NjNhNzEwNTY5MjYxYTI0YjM3NjYyNzViNzAwMGNlOGQ3YjMyZTJmNw=="},"request_time_milis":1700000000000}
envelope       {"method":"securePassthrough","params":{"request":"sbme+DTuHHZx6iqk4H9wbDERjvlFv4XRkrk5eyuNb2O69tAKQs2CRJcpUlW01M4clrHqqrkNs2Zt8bPHefIacrcBQMlXbGaR03rXOBIfUkCpdAq1fuwfSlzZQBlhBJDQyMTiSF/3gxaCVO3Uy9tXiqOC8BEGzq/fuWHXBpV2SedU6X9stqszC78Y5v3t39gXoFu1kEXbd8vry8Caq5N5Xy7xGJ6TWUogKLgFGrdzfNbQCSgV03VNr1Qhgduu6HfAnBDaSMq6qiDvknZTMavsrZIdWWAD05PReenDLV9tG+E="}}
inner answer   {"error_code":0,"result":{"token":"0123456789ABCDEF0123456789ABCDEF"}}
outer answer   {"error_code":0,"result":{"response":"zVpiBWC9O8TJqYNXL091l/FxWyyUukvdCfCBIwzdpCU1f5b/U9Poj4sBJT830PgFP9gJm7Hpv0kpGkMHxFexhvBV6I9qlqJxLO1RnGsxK0E="}}
```

The RSA key exchange has no fixed vector: PKCS#1 v1.5 encryption is
randomised. A fake device encrypts 32 known bytes (for example the key and
vector above) for the public key it received.

### In the integration

Implemented by `TapoKasaAesTransport` in
`custom_components/tapo_kasa/client/aes.py`, registered for the stored
scheme value `aes` (`TapoKasaEncryption.AES`). The smart hubs and the chime
are driven over it; the other families that use it are refused by
`device_kind` after identification.

| Item | Value in the code |
|---|---|
| Address | `_PATH = "/app"` on the origin of the connection; the requests of a logged-in session add `?token=<token>` |
| Headers | `_HEADERS`: `Content-Type: application/json`, `Accept: application/json`, `requestByApp: true` |
| Methods | `_HANDSHAKE = "handshake"`, `_LOGIN = "login_device"` |
| RSA key | `_RSA_BITS = 1024`, exponent 65537, generated once per process in the executor (`_client_key`, cached), with the compact handshake body built once and sent as bytes so that its length is exact |
| Key material | `_KEY_BYTES = 16`: the 32 decrypted bytes are the key then the vector; any other length is an unusable answer |
| Session cookie | Every cookie of the key exchange answer whose name holds `SESSIONID` (`_SESSION_MARK`), whatever its letter case, is sent back with the requests of the session, and no other cookie |
| Lifetime | `session_renewal` of `client/transport.py`: the `TIMEOUT` cookie (`LIFETIME_COOKIE`) read as whole seconds from 1 to `DEFAULT_SESSION_LIFETIME = 86400`, else 86 400; the session is replaced `SESSION_RENEWAL_MARGIN = 1200` s before its end when the lifetime exceeds 2 400 s, at half its lifetime otherwise. A device announcing `TIMEOUT=1440` therefore gets a new key exchange and login every 720 s |
| Password form | `password2` (`base64` of the hexadecimal SHA-1) when the stored login version is at least `_DIGEST_VERSION = 2`, else `password` (`base64` of the password). The identification over HTTP stores version 2; the UDP identification stores the announced `lv`, none when absent |
| User name forms | The user name as typed, then trimmed and in lower case when that differs (the device holds the e-mail address exactly as the account was created). Each form gets a key exchange of its own, since a device only accepts a new login after a new key exchange; the form accepted is the only one tried afterwards. The credentials are reported refused (`TapoKasaAuthError`) only when every form was refused. No other account is ever tried |
| Envelope | `TapoKasaEnvelopeCipher` of `client/transport.py`: `securePassthrough` with `params.request`; the answer text of `result.response` is decrypted, or read as JSON when it does not decrypt (firmware answering in clear) |

Classification of the replies:

| Reply | Error raised | Session |
|---|---|---|
| Any exchange answered with HTTP 500 or above (a device too busy, or a body whose length it cannot tell) | `TapoKasaConnectionError` | Kept |
| Any exchange answered with another HTTP status than 200 | `TapoKasaResponseError` | Kept by the transport; the request layer forgets it before raising |
| Key exchange refused with `1003` (`CODE_UNKNOWN_CREDENTIALS`) | `TapoKasaUnsupportedError` naming TPAP, at the first key exchange or any later one, since firmware can be updated while in use | Forgotten |
| Login refused with `1003` | `TapoKasaRetryableError`: the key exchange just went through, so the code only tells a lost session | Forgotten |
| Key exchange or login refused with a code of `RETRYABLE_CODES` | `TapoKasaRetryableError` | Forgotten |
| Key exchange or login reply that announces a lockout, by a code of `LOCKOUT_CODES` or by a duration (`lockout_of`) | `TapoKasaLockoutError`, remembered as a suspension of the logins of the device (see [Login guard and suspended logins](#login-guard-and-suspended-logins)); no other user name form is tried | Forgotten |
| Key exchange or login refused with a code of `AUTH_CODES` | `TapoKasaAuthError` (the next user name form is tried first); once every form was refused, the transport sends no other login | Forgotten |
| Key exchange or login refused with any other code, `-1010` included | `TapoKasaDeviceError` with the code | Forgotten |
| Reply without a code, or with a success code but no usable result, key or token | `TapoKasaResponseError` | Forgotten |
| Request whose envelope carries a code of `SESSION_CODES` or `AUTH_CODES` (`_LOST_CODES`) | `TapoKasaRetryableError` with the code and method | Forgotten, so that the next attempt opens a new one |
| Request whose answer text cannot be read | `TapoKasaResponseError` | Forgotten |
| Envelope without `result.response` | Returned as it is, so that the request layer reads its code | Kept |
| Connection failure or time limit | Raised as it is | Kept: the device identifies the session by its cookie and token |

The transport never repeats a request: the request layer decides what is
sent again (see [requests.md](requests.md#retries)). `async_handshake()`
runs a key exchange alone, with nothing derived from the credentials; the
identification over HTTP uses it (see
[discovery.md](discovery.md#http-part-_async_probe_http)), and the session
it opens is not kept. It goes through the login guard as well: nothing is
sent to a device whose logins are suspended, and a suspension the exchange
meets is remembered.

Unconfirmed: that the firmware identified by its key exchange expects login
version 2; a device announcing no login version over UDP is sent the
`password` form.

## Other transports of the product range

### Camera HTTPS channel and TPAP

Cameras, doorbells and camera hubs speak their own HTTPS channel on port 443,
with a challenge and digest login (or the plain-hash login on old firmware)
and an AES-128-CBC envelope signed by a tag: see
[camera-channel.md](camera-channel.md). Recent firmware of every line offers
or requires the SPAKE2+ login with AES-128-CCM frames: see
[tpap.md](tpap.md).

### Plain JSON over TLS with a token

Robot vacuums on older firmware (`SMART.TAPOROBOVAC` announcing `AES` with
`is_support_https: true`, for example RV20 Max Plus EU 1.0.7) take plain JSON
over TLS. There is no payload encryption, nonce or tag: TLS is the only
protection.

| Element | Value |
|---|---|
| Port | 4433 by default (`mgt_encrypt_schm.http_port` or a port given by the user replace it) |
| TLS | as in [TLS](#tls) |
| Login | `POST https://<host>:<port>/app`, header `Content-Type: application/json`, body `{"method":"login","params":{"password":"<upper-case hexadecimal MD5 of the password>","username":"<e-mail in clear>"}}` |
| Login answer | `{"error_code":0,"result":{"token":"<token>"}}` |
| Requests | `POST https://<host>:<port>/app?token=<token>` with the plain smart-dialect JSON; the answer is the plain `{"error_code":0,"result":{...}}` |
| Status | anything else than HTTP 200 is a failure |
| Wrong account | `-1501`; a device never bound to an account accepts `test@tp-link.net` / `test` |
| Session | clients consider a login valid for 86 400 s and log in again 1 200 s before the end; an authentication code drops the token |

Example: the password `secret` is sent as `5EBE2294ECD0E0F08EAB7690D2A6EE69`;
an empty password as `D41D8CD98F00B204E9800998ECF8427E`.

Integration: Not implemented. Robot vacuums are refused by the probe
(`_UNDRIVEN_FAMILIES` in `custom_components/tapo_kasa/client/probe.py`)
whatever scheme they announce. The products are described in
[../devices/robot-vacuums.md](../devices/robot-vacuums.md).

### Kasa camera endpoint

The Kasa cameras of the first generation (`IOT.IPCAMERA`: EC60, and the
KC100, KC110 and KC200) answer the legacy dialect on an HTTPS endpoint of
TCP port 10443, called LINKIE. Two variants are known; they differ by path
and by account:

| Path | Basic user name | Basic password | Known on |
|---|---|---|---|
| `/data/LINKIE.json` | E-mail address of the Kasa account | Lower-case hexadecimal MD5 of the account password | KC100, KC110, KC200 |
| `/data/LINKIE2.json` | `admin` | `21232f297a57a5a743894a0e4a801fc3` | Unconfirmed: which models and firmware |

| Element | Value |
|---|---|
| Address | `POST https://<host>:10443/data/LINKIE.json` or `POST https://<host>:10443/data/LINKIE2.json` |
| Authentication | `Authorization: Basic <base64 of "<user name>:<password>">`; for the fixed pair, `Basic YWRtaW46MjEyMzJmMjk3YTU3YTVhNzQzODk0YTBlNGE4MDFmYzM=` |
| Content type | `application/x-www-form-urlencoded` |
| Body | `content=<V>`, where `V` is the base64 of the XOR-obfuscated request (obfuscation of the [legacy XOR transport](#legacy-xor-transport), without length prefix), percent-encoded (`+`, `/` and `=` included) |
| Answer | the body is the base64 of the XOR-obfuscated JSON answer; an error comes back as plain JSON |
| Request JSON | namespaces and methods of the legacy dialect; requests that work also carry a top-level `"context": {"source": "<uuid>"}` (Unconfirmed: whether it is required) |
| Login version | `stream_version` of the system information (Unconfirmed: what it changes) |
| TLS | self-signed certificate with a weak key; TLS versions down to 1.0 allowed |

Example: the body that asks `{"system":{"get_sysinfo":{}}}` is
`content=0PKB%2BIv%2FmvfV75S20bTAn%2ByV5o%2Fhh%2BjK8Iv2i%2FY%3D`.

The namespaces the cameras answer on this endpoint are listed in
[../devices/cameras/README.md](../devices/cameras/README.md#settings-over-linkie).

Integration: Not implemented; `IOT.IPCAMERA` is refused by the probe.

### Kasa camera video endpoint

Every Kasa camera of the first generation (EC60, EC70, EC71, KC100, KC110,
KC200) streams its video on HTTPS port 19443.

| Element | Value |
|---|---|
| Address | `https://<host>:19443/https/stream/mixed?video=h264&audio=g711&resolution=hd` |
| Authentication | HTTP Basic; the user name is the e-mail address of the Kasa account, the password is derived from the account password (Unconfirmed: its Base64, the password as typed, or its lower-case hexadecimal MD5) |
| Answer | a multipart body of indefinite length, H.264 video and G.711 audio, with an `X-Timestamp` header in each part; some cameras send it with chunked transfer encoding |
| TLS | self-signed certificate with a weak key; TLS versions down to 1.0 allowed |

The KC300, its KH300 hub and the KD110 doorbell also listen on port 19443.
Unconfirmed: what they serve there; a capture of the Kasa app would confirm
it. See
[../devices/cameras/README.md](../devices/cameras/README.md#video-on-port-19443).

Integration: Not implemented.

### Locks

Unconfirmed: the DL-series smart locks use a KLAP-like local channel on HTTP
port 80 (`/app/handshake0`, then `/app/request`) whose key is fetched from
the TP-Link cloud, so that no local-only client can open it. A capture of the
vendor app opening a lock on the local network would confirm it. See
[../devices/locks.md](../devices/locks.md).

## Failures, retries and lockouts

### What the devices do

| Situation | Transport | Device behaviour |
|---|---|---|
| Wrong account | KLAP | Nothing visible: the proof of `handshake1` matches no candidate; no lockout reported |
| Wrong account | AES | `-1501` (or `1111`, `1100`) at login; the next login needs a new key exchange |
| Wrong account | Camera channel, TPAP | Refusal codes, and a lockout after a few failures (`-40404` with `sec_left`, about 30 minutes on cameras; `-2101` on TPAP): see [camera-channel.md](camera-channel.md) and [tpap.md](tpap.md) |
| Session lifetime over or session evicted | KLAP | HTTP 403 on a request, or a valid message holding `error_code` 9999 |
| Session lifetime over or session evicted | AES | `error_code` 9999 at the top of the answer |
| Firmware moved to another scheme | KLAP | `handshake1` answered by the `200 OK` page (a move to TPAP, as on HS200 firmware 1.4.0) or HTTP 404 (Unconfirmed) |
| Firmware moved to another scheme | AES | `1003` at the key exchange (a move to TPAP); `1003` at the login only means a lost session |
| Third-party compatibility off | KLAP | HTTP 403 to `handshake1` or `handshake2` |
| Device too busy | KLAP, AES | HTTP 500 or above; the session is intact |
| Answer too large or module refused | KLAP (legacy dialect) | HTML `200 OK` page, with or without a status line |
| Connection closed after each answer | KLAP, AES (P100 and others); camera channel (H200 on firmware 1.7.5, whose answers announce `Connection: keep-alive`) | The next request on the same TCP connection fails; the session is intact |
| Connection reset after some time of use, then new connections refused for 8 to 9 s | Camera channel (C220 hardware 2.0, firmware 1.3.1, after 36 to 99 s of requests every few seconds) | Every connection attempt in that window is refused at once; nothing reached the device. Unconfirmed: whether the age of the connection or the pace of the requests causes the reset |
| Device busy | XOR | Unconfirmed: connection refused while another connection is open |
| Same request twice within one second | Camera channel | `-40109` |

### What a client does

A transport never repeats a request on its own beyond what its handshake
needs; the layer above it decides. A write is the request worth protecting:
once it reached the device, sending it again runs it twice, which is
harmless for absolute values and not for toggles or relative moves, and a
client cannot tell whether a lost write reached the device. The integration
therefore repeats reads once at most and sends a write again only after an
answer that proves the device ran nothing of it: a refusal of a request
that came too soon, a refusal for a session the device no longer knows, or
a connection the device refused to open:

| Failure | New session | Pause before the next attempt | Read attempted again | Write attempted again |
|---|---|---|---|---|
| Connection refused by the device (TCP connection turned down before anything was written), once a query of the connection succeeded | no | 1 s, then 2 s, then 4 s, each only when it ends within the time limit of the query | up to three times, apart from the other attempts | up to three times |
| Connection refused before the device ever answered on the connection | no | — | no: the refusal is reported at once | no |
| Other connection failure (reset, closed), server error of a busy device | no: the session is identified by its cookie, not by the connection | 0.25 s | yes | no |
| Time limit reached | yes, except for a request relayed to a child, whose hub was only waiting for the child | 1 s | yes, except a relayed request | no |
| Session refused before the request ran (see the list below) | yes | 1 s | yes, when no session opened for another attempt is still unused | once, on a new session |
| Other lost session (passthrough HTTP 500 of a session displaced by a newer login, an answer the keys of the session cannot read, a code of the session set that is also the answer of a method the device lacks) | yes | 1 s | yes, when no session opened for another attempt is still unused | no |
| Same request within one second (`-40109`) | no | 1 s | once | once |
| Credentials refused (no proof match, authentication codes) | yes | — | no: another attempt is pointless and, on the camera channel and TPAP, counts towards the lockout; no further login is sent on the connection until the credentials change | no |
| Refusal of local applications (KLAP 403 to a handshake) | yes | at least 30 s before the next setup | no | no |
| Firmware moved to another scheme | yes | — | no: the device is identified again | no |
| Lockout | — | until the announced end, or 30 minutes when the device tells none; no login is sent meanwhile, by any connection or identification | no | no |
| Any other failure (unexpected status, bad framing, bad signature, undecryptable body) | yes | — | no | no |

A session is refused before the request ran when the device answers, in
place of the request:

- at the top of the answer, one of the codes that can only tell a lost
  session: `9999`, `1112`, `1002`, `-40401`, `-40413`, `-1`, `-40421` and
  `-2402`;
- on KLAP, HTTP 403 to a request, or a session whose counter is used up,
  for which nothing was sent;
- on AES, a session or authentication code at the top of the envelope, in
  place of the encrypted answer;
- on the camera channel, HTTP 401, a session code at the top of an
  encrypted envelope, and in a session without encryption only `-40401`,
  since the other codes at the top are then the answer of the request
  itself;
- on TPAP, HTTP 401 to a frame or a frame refused in clear text with a
  session code, `-40418` and `-2101` without lockout details included (see
  [tpap.md](tpap.md#lockout)).

A write is never sent again after HTTP 500 without a code, an answer that
cannot be read, a time limit reached or a connection that broke once the
request was written: the device may have run it.

## How the integration implements the transports

### Selection

| Element | Code | Behaviour |
|---|---|---|
| Schemes | `custom_components/tapo_kasa/client/models.py`, `TapoKasaEncryption` | `passthrough` (camera channel), `tpap` (SPAKE2+), `klap` (KLAP versions 1 and 2), `aes` (AES secure passthrough). The values are stored in the configuration entries and never change |
| Connection parameters | `TapoKasaConnection` | `host`, `port`, `encryption`, `dialect`, `https`, `login_version`; `as_dict()` and `from_dict()` convert them to and from the entry data |
| Registry | `custom_components/tapo_kasa/client/transport.py`, `register_transport`, `create_transport`, `_REGISTRY` | Each transport class registers itself for its scheme when its module is imported (`custom_components/tapo_kasa/client/__init__.py` imports them all). `create_transport(session, connection, credentials, *, timeout)` builds the class of `connection.encryption`; a scheme without a class raises `TapoKasaUnsupportedError(scheme=...)` |
| Base class | `TapoKasaTransport` | Holds the session, the connection, the credentials, the time limit, the authority (`host:port`, an IPv6 address between brackets, the port always written), the origin (`http://` or `https://` from `connection.https`) and the lock of the exchanges. Abstract `async_send(request) -> JsonObject` and `reset()`; `async_close()` calls `reset()`; `media_hash` is `None` except for the camera transports. It also holds the guard every login of a scheme goes through (`_async_logged_in`, `note_refusal`, see [Login guard and suspended logins](#login-guard-and-suspended-logins)), the login requests posted to the root of a device (`_async_login_step`, `async_login_request`, `login_result`, `login_codes`, `lockout_of`) and the shared helpers of the KLAP and AES sessions (`session_renewal`, `TapoKasaEnvelopeCipher`) |
| Caller | `custom_components/tapo_kasa/client/device.py`, `async_connect` | Builds the transport with `create_transport` and wraps it in `TapoKasaProtocol` with the dialect of the connection |

Which transport a device gets is decided by the probe (see
[discovery.md](discovery.md#decision-rules-of-the-integration)) and stored in
the entry. The transports of this document that the integration implements
are `klap` and `aes`; the smart-dialect devices that reach them are the
smart hubs and the chimes, because `device_kind` refuses every other smart
family. A device that refuses its stored scheme is identified again (see
[discovery.md](discovery.md#identification-again-after-a-firmware-update)).

### Login guard and suspended logins

Every refused login counts towards a lockout of the device, and a device
that suspends its logins may prolong the suspension at each new login
request. `TapoKasaTransport` (`custom_components/tapo_kasa/client/transport.py`)
therefore keeps two memories that every scheme shares: KLAP `handshake1`
and `handshake2`, the AES key exchange and login (and the key exchange the
probe sends), the camera login and the TPAP login all run through
`_async_logged_in`.

| Memory | Scope | Set by | Effect | Ends |
|---|---|---|---|---|
| Refused credentials (`_refusal`) | One transport: the connection of a device, shared by the device, the devices its hub relays for and every reader of them (refreshes, trigger logs, slow reads, rings, writes) | The first `TapoKasaAuthError` that is not a lockout, met by a login of the scheme or handed over by the request layer from an answer to a request (`note_refusal`, called by `_async_attempts` in `client/protocol.py`); logged once at debug level ("Device at %s refused the credentials, no login is sent to it until they change") | Every later login of the transport raises a new `TapoKasaAuthError` with the same code and method at once, without any traffic | When another transport is built: at each load of the entry, such as the reload that follows a reauthentication or a reconfiguration with new credentials; the configuration flow builds its own |
| Suspended logins (`_SUSPENSIONS`, `suspend`, `suspension`) | One device, by the origin its logins are posted to (`http://` or `https://`, host and port), for each HTTP session of the client. Home Assistant shares one session (`async_get_clientsession`) between every entry and flow of the integration, so the memory covers every transport, every identification (`async_probe`, `async_probe_spake`) and the configuration flow | A `TapoKasaLockoutError`: a login reply announcing a lockout by code or by duration (`lockout_of`, `async_login_request`), the AES key exchange or login refusing with a lockout code (`_failure` in `client/aes.py`), a TPAP frame refused in clear text with a lockout code, a lockout code at the top of an answer of the device itself (`_guard` in `client/protocol.py`) | No login request reaches the device: `async_login_request` and `_async_logged_in` raise the lockout with the seconds left, rounded up, and the code the device told | At the end of the suspension: the time the device told (largest `sec_left` or `lockedMinute` found, at most 86 400 s, `_MAX_LOCKOUT`), or `LOCKOUT_DELAY` (1800 s, `client/const.py`) when it told none |

- A device that does not tell how long it suspends logins is left alone for
  `LOCKOUT_DELAY`, and the log tells it once at warning level ("Device at
  %s suspended its logins without telling for how long, no login is sent
  to it for %s minutes"). An untold lockout met while a suspension is
  remembered, as when one refusal is reported twice or when a request
  already on its way meets the suspension another one announced, leaves
  the remembered one as it is. Either way the lockout raised is not the
  untold one: `suspend` hands back a lockout with the seconds left of the
  suspension, the one it starts or the one already running, its code, and
  the method of the lockout met, which the login guard and the request
  layer raise in its place (`note_refusal`), so that every lockout the
  client raises tells how long it keeps the logins back. The Home
  Assistant layer also takes the constant `LOCKOUT_DELAY` for a
  lockout that tells no duration, which only a caller of the client can
  build (`_lockout_seconds` in
  `custom_components/tapo_kasa/coordinator.py`): it retries the setup and
  the refresh after the seconds of the lockout, and its repair issue tells
  the same minutes.
- A lockout code at the top of a relay, or of a batch of relays, is the
  verdict of the parent on the relays: it stays the refusal of the relayed
  methods and suspends nothing.
- The TPAP `discover` request takes no credential and does not count
  towards a lockout, but a device that suspended its logins answers it with
  the suspension: it goes through `async_login_request` and waits for the
  end of a suspension like the other login requests.
- The result, for a device that refuses the credentials for good while
  every poller of the entry runs: one refused login reaches it, every
  coordinator of the entry fails with a translated error and raises
  `ConfigEntryAuthFailed`, and Home Assistant starts one reauthentication
  flow for the entry.

Implemented.

### HTTP exchanges

`custom_components/tapo_kasa/client/http.py`, `async_post(session, url, *,
data=None, json=None, headers=None, cookies=None, timeout=DEFAULT_TIMEOUT,
pooled=True) -> TapoKasaHttpResponse` is the only place of the client that touches the
HTTP session, which belongs to the caller (the shared session of Home
Assistant, created without certificate verification).

| Concern | Behaviour |
|---|---|
| Body | `data` as given, or `json` written by `encode_json` (compact, separators `,` and `:`) with `Content-Type: application/json` unless the headers name one; sent whole, so `Content-Length` is exact |
| Cookies | The cookie store of the session is emptied for the host before each request (`cookie_jar.clear_domain`), and the cookies to send are written to the `Cookie` header as given. The cookies an answer sets are returned in `TapoKasaHttpResponse.cookies`: the parsed cookies completed by a parse of the raw `Set-Cookie` headers that keeps every `name=value` pair whose name is not a cookie attribute (`_COOKIE_ATTRIBUTES`), so `TIMEOUT` is read |
| TLS | `_tls_context()`: built once in memory, no hostname check, no verification, the platform default suites plus `_LEGACY_CIPHERS` |
| Time limit | `asyncio.timeout(timeout)` around the whole exchange, body included; the HTTP stack limits are off (`_NO_LIMITS`) |
| Size | The answer is read completely, up to `_MAX_BODY` = 4 MiB, beyond which `TapoKasaResponseError` is raised |
| Redirects | Not followed |
| Connection | With `pooled=True`, the request takes a connection the session kept from an earlier answer and leaves its own to the session. With `pooled=False`, the request carries `Connection: close` and goes through a middleware of its own (`_unpooled`) whose answer class, `_ClosingResponse`, marks the connection to be closed before the head of the answer is read, so that it is closed once the answer is read even when the device announces `Connection: keep-alive`; the other middlewares of the session are left out for that request. Every transport and login request of the camera dialect, TPAP frames of cameras and camera hubs included, is sent with `pooled=False` (`TapoKasaTransport._pooled`); the SMART dialect pools |
| Status | Never a failure here; returned in `TapoKasaHttpResponse.status` |
| Failures | Timeout: `TapoKasaTimeoutError`; connection the host refused to open (`ConnectionRefusedError`, alone or as the `os_error` of a `ClientConnectorError`): `TapoKasaRefusedError`; any other connection failure, unusable URL or header: `TapoKasaConnectionError`, both chaining the error of the HTTP client as their cause; malformed answer: `TapoKasaResponseError` (when the HTTP stack reports a bad answer, its error, whose text quotes the address and therefore a session token, is not chained) |
| Logging | One debug record per answer: host, first path segment cut at its first `=`, status and duration. No path, body or cookie is ever logged |

`decode_json` refuses a text that is not a JSON object, or is nested too
deeply, with `TapoKasaResponseError`. The hash and cipher primitives are in
`custom_components/tapo_kasa/client/crypto.py`: `digest` (MD5 and SHA-1
declared as not used for security), `sha256_digest`, `md5_hex`, `sha1_hex`,
`sha256_hex`, `aes_cbc_encrypt` and `aes_cbc_decrypt` (AES-128-CBC with
PKCS#7; a wrong key shows as a padding error, `ValueError`).

### KLAP: `TapoKasaKlapTransport`

`custom_components/tapo_kasa/client/klap.py`, registered for
`TapoKasaEncryption.KLAP`. Status: Implemented, versions 1 and 2, HTTP and
HTTPS.

| Constant | Value | Role |
|---|---|---|
| `_HEADERS` | `{"Content-Type": "application/octet-stream"}` | Headers of every exchange |
| `_SESSION_COOKIE` | `TP_SESSIONID` | Session cookie name |
| `LIFETIME_COOKIE`, `DEFAULT_SESSION_LIFETIME`, `SESSION_RENEWAL_MARGIN` (`client/const.py`) | `TIMEOUT`, 86 400, 1 200 | Lifetime cookie, lifetime when none is announced and longest lifetime accepted, seconds taken off the lifetime |
| `_SEED_SIZE`, `_DIGEST_SIZE` | 16, 32 | Seed, proof and signature sizes |
| `_KEY_SIZE`, `_IV_PREFIX_SIZE`, `_COUNTER_SIZE`, `_SIGNING_PREFIX_SIZE` | 16, 12, 4, 28 | Parts of the session material |
| `_SEQUENCE_END` | 2³¹ | First value the counter cannot take |
| `_VERSIONS` | (2, 1) | Versions checked when the login version is unknown |
| `_AUTH_DIGESTS` | `{1: ("md5", "md5"), 2: ("sha1", "sha256")}` | Inner and outer digests of the authentication hash |
| `_SETUP_PASSWORD` | `kasaSetup` | Setup password of Kasa devices |
| `_BUILTIN_ACCOUNTS` | `kasa@tp-link.net` / `kasaSetup`, `admin` / MD5 of `admin`, `test@tp-link.net` / `test`, `admin` / `admin`, `admin` / `TPL075526460603`, empty / empty | Built-in pairs, checked after the configured account |

Behaviour:

- **Versions.** `__init__` checks version 2 alone when the stored login
  version is 2 or more, version 1 alone when it is 1 or less, and both
  (version 2 first) when none is stored. The probe stores `max(lv, 2)` for
  every smart-dialect device that announces a login version, and none when
  the device was identified over HTTP.
- **Candidates.** `_accounts(credentials)`: the configured account as typed;
  the same with its user name trimmed and in lower case; the user name in
  both forms with `kasaSetup` (only when it is not empty); then
  `_BUILTIN_ACCOUNTS`; duplicates removed. `_auth_hash(version, user,
  password)` hashes them. A match on any of them opens the session; nothing
  is remembered between handshakes.
- **Handshake.** `_async_handshake()` forgets the previous session first and
  posts 16 random bytes to `handshake1`. A status other than 200 raises the
  failure of `_handshake_failure`: 403 `TapoKasaCompatibilityError`, 500 or
  above `TapoKasaConnectionError`, any other `TapoKasaResponseError`. A body
  of 200 that is not exactly 48 bytes long raises
  `TapoKasaUnsupportedError` naming TPAP. The proof is compared with every
  candidate under every version to check (`compare_digest`), and
  `TapoKasaAuthError` is raised without a second exchange when nothing
  matches. The session is derived (`_KlapSession.derive`) from the first
  answer, so that the lifetime runs from it, then the client proof is
  posted to `handshake2` with the session cookie; a status other than 200
  raises the failure of `_handshake_failure` again. It logs the host and the
  version at debug level.
- **Session.** `_KlapSession` (frozen, secrets left out of its
  representation): `cookies` (only `TP_SESSIONID`, or none when the device
  set none), `key`, `iv_prefix`, `signing_prefix`, `sequence` (an iterator
  over `seq0 + 1` to 2³¹ − 1) and `expiry` (monotonic clock, now plus
  `session_renewal(cookies)`: the announced lifetime, a whole number of
  seconds from 1 to 86 400, else 86 400, less 1 200 s when it exceeds
  2 400 s, halved otherwise).
- **Requests.** `async_send(request)` holds the transport lock for the whole
  exchange. It opens a session when there is none, when the expiry is
  reached or when the counter is used up; a new session whose counter
  starts at its last value raises `TapoKasaRetryableError`. It posts
  `seal(sequence, request)` to `request?seq=<sequence>` with the cookie, then
  `open(sequence, answer)`: HTTP 403 raises `TapoKasaRetryableError`; 500 or
  above raises `TapoKasaConnectionError`; any other status than 200, a
  signature that does not match (which also refuses the HTML page), a body
  that does not decrypt and a text that is not a JSON object raise
  `TapoKasaResponseError`. The session is forgotten before any failure is
  raised, except a failure of the connection or a server error, which leave
  it in place; the counter value used is not used again.
- **Reset and close.** `reset()` forgets the session without traffic;
  `async_close()` does the same.

Not implemented for KLAP: the size budget of the legacy dialect (the legacy
dialect is not implemented).

### Request layer and retries

`custom_components/tapo_kasa/client/protocol.py`, `TapoKasaProtocol`, runs
each query through the priority gate of the device (shared with the
children it relays for) and `_async_attempts`, with `DEFAULT_RETRIES = 1`
more attempt for a read (`custom_components/tapo_kasa/client/const.py`) and
none for a write:

| Failure | Handling |
|---|---|
| `TapoKasaRateError` (`-40109`) | Sent again once, read or write, after `RETRY_PAUSE = 1.0` s, on the same session |
| `TapoKasaRefusedError` (connection refused) | Read or write, sent again after each pause of `_REFUSED_PAUSES = (1.0, 2.0, 4.0)` s in turn, on the same session, once a query of the protocol succeeded (`_answered`) and as long as the pause ends before the deadline of the query (the time of the event loop its time limit runs out at); these attempts count apart from the retries, and the refusal is raised once they are used up. A protocol that never got an answer raises it at once. Each pause is logged at debug level |
| `TapoKasaConnectionError` | A read is attempted again after `CONNECTION_PAUSE = 0.25` s, on the same session; a write is raised |
| `TapoKasaTimeoutError` | A relayed request is raised on the same session. Otherwise the session is reset and a read is attempted again on a new one after `RETRY_PAUSE` |
| `TapoKasaSessionLostError` (subclass of `TapoKasaRetryableError`) | As `TapoKasaRetryableError` for a read. A write gets one attempt of its own: it is sent again once, on a new session, after `RETRY_PAUSE` |
| `TapoKasaRetryableError` | The session is reset; a read is attempted again on a new one after `RETRY_PAUSE`, unless a session opened for another attempt has not served a query yet; a write is raised |
| `TapoKasaAuthError` (credentials refused) and `TapoKasaLockoutError` | Handed to the transport (`note_refusal`), see [Login guard and suspended logins](#login-guard-and-suspended-logins); session reset, raised at once |
| Any other `TapoKasaError` (compatibility, scheme moved, unusable answer, device error) | Session reset, raised at once |

Codes read at the top of an answer decide between these classes (see
[requests.md](requests.md#classification-of-codes)). The configuration flow
logs in with `retries=0`, so that a refused account is presented once.

### AES: `TapoKasaAesTransport`

Described under "In the integration" in
[AES secure passthrough over HTTP](#aes-secure-passthrough-over-http).

### Errors

`custom_components/tapo_kasa/client/errors.py`:

| Class | Raised for |
|---|---|
| `TapoKasaConnectionError` | A device that cannot be reached, resets the connection or answers a server error |
| `TapoKasaRefusedError` (subclass of `TapoKasaConnectionError`) | A connection the device refused to open: nothing of the request reached it |
| `TapoKasaTimeoutError` (subclass of `TapoKasaConnectionError` and of `TimeoutError`) | No answer within the time limit |
| `TapoKasaResponseError` | An unexpected HTTP status or an answer that cannot be decoded |
| `TapoKasaDeviceError` with `code` and `method` | A request refused with an error code |
| `TapoKasaRetryableError` (subclass of `TapoKasaDeviceError`) | A lost session |
| `TapoKasaSessionLostError` (subclass of `TapoKasaRetryableError`) | A request the device turned down, before running it, for a session it no longer knows (see [What a client does](#what-a-client-does)) |
| `TapoKasaRateError` (subclass of `TapoKasaRetryableError`) | A request repeated less than a second after the same one |
| `TapoKasaMethodError`, `TapoKasaInvalidParamsError`, `TapoKasaChildFailureError` (subclasses of `TapoKasaDeviceError`) | A method the device does not have, parameters it refuses, a method that failed on a paired device this time only |
| `TapoKasaAuthError` (subclass of `TapoKasaDeviceError`), and its subclass `TapoKasaLockoutError` with `seconds` | Refused credentials, suspended logins |
| `TapoKasaChildOfflineError` (subclass of `TapoKasaDeviceError`) | A write refused because the hub reports the paired device offline |
| `TapoKasaDroppedError` | A slow read dropped by the priority gate without any traffic |
| `TapoKasaCompatibilityError` | A device whose third-party compatibility setting turns local applications away |
| `TapoKasaUnsupportedError` with `scheme` | A family or a scheme the client cannot drive, or a device that announces another scheme |

The text of an exception never contains anything a device sent or a user
typed. The Home Assistant layer turns a `TapoKasaAuthError` that is not a
lockout into a reauthentication (`custom_components/tapo_kasa/coordinator.py`,
`credentials_refused`), a lockout into a message with the minutes left, and
every class into a translated message (`error_translation`; see
[requests.md](requests.md#error-codes)).

### Tests

`tests/wire_klap.py`, `KlapWire`, registers the three exchanges of a device
on the HTTP mock and computes the protocol a second time, apart from the
client: it refuses a `handshake1` that carries a cookie or anything else
than 16 bytes (400), a `handshake2` or a request under an unknown cookie
(403), a client proof or a signature that does not match, and a counter that
is not above the last one (400). It answers with sorted JSON keys (error code
first), sets `TP_SESSIONID` and `TIMEOUT` in one header, can be bound to
either version and to any account, can leave out the cookie or the lifetime,
can forget every session (`expire()`), and can inject faults (statuses,
bodies, exceptions, forged or replaced answers such as the HTML page).
`tests/wire_aes.py`, `AesWire`, plays a device of the AES secure
passthrough in the same way: key exchange, login with either user name
form, envelope, token and session cookie, with faults. The decoded request
is answered by `tests/fake_device.py`, `FakeDevice.handle`, shared by every
wire fake. `tests/test_client_klap.py` and `tests/test_client_aes.py` check
the vectors of this document on the formulas and on the wire.

### Status by transport

| Transport | Status |
|---|---|
| Legacy XOR (TCP 9999) | Not implemented |
| KLAP version 1 and version 2, HTTP and HTTPS | Implemented (reached by the smart hubs and the chimes, see [discovery.md](discovery.md#after-the-probe)) |
| AES secure passthrough over HTTP | Implemented (reached by the smart hubs and the chimes) |
| Plain JSON over TLS with a token | Not implemented |
| Kasa camera endpoint (LINKIE, HTTPS 10443) | Not implemented |
| Kasa camera video endpoint (HTTPS 19443) | Not implemented |
| Camera HTTPS channel | Implemented, see [camera-channel.md](camera-channel.md) |
| TPAP | Implemented for the camera dialect, the smart hubs and the chimes, see [tpap.md](tpap.md) |

## Unconfirmed points

- Whether any firmware checks `Accept`, `Accept-Encoding` or `User-Agent` on
  KLAP or the AES secure passthrough.
- How many sessions each device keeps at once.
- Whether port 9999 serves one connection at a time, whether a device keeps
  a connection open for several requests, the size at which a legacy answer
  fails and how; and whether devices that fail KLAP still answer on port
  9999.
- That KLAP devices only ever announce `TIMEOUT=86400`; whether a device
  answers 403 to `handshake2` after it answered `handshake1`; which firmware
  sets no session cookie; HTTP 404 on `handshake1` after a scheme change.
- That every firmware which answers `handshake1` with HTTP 200 and a body
  that is not 48 bytes long moved to the SPAKE2+ login, as the HS200 on
  firmware 1.4.0 did.
- That a device identified by its answer to the AES key exchange, which
  tells no login version, expects login version 2.
- Whether a KLAP device rejects a counter that skips, repeats or goes back,
  and whether it wraps past 2147483647.
- Legacy-dialect devices whose `handshake1` proof matches neither version for
  the account of the owner (secret provisioned by the cloud).
- Which form of the e-mail of the owner a Kasa device holds for the pair
  with `kasaSetup` (as typed, or trimmed and in lower case), and that the
  Kasa app chooses that pair when discovery carries `ANS`.
- The unit of `TIMEOUT=1440` on the AES secure passthrough.
- Whether the AES key exchange accepts a PEM wrapped at 64 characters or a
  body with blanks.
- The meaning of `-1010` at the AES key exchange; which firmware other than
  the HS200 on 1.4.0 answers `1003` to it; which firmware puts plain JSON in
  `result.response`.
- Whether devices on the AES secure passthrough lock logins after failures.
- Whether the H110 accepts the AES key exchange on any firmware.
- What `stream_version` changes on the Kasa camera endpoint; which LINKIE
  variant each Kasa camera model and firmware answers; whether the
  `context` member is required.
- The form of the password in the Basic credentials of the Kasa camera
  video endpoint, and what the KC300, KH300 and KD110 serve on port 19443.
- The highest TLS version each first-generation Kasa camera offers.
- The cloud-keyed local channel of the DL-series locks.
