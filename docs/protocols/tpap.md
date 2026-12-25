# TPAP: SPAKE2+ login and AES-CCM channel

This document describes TPAP, the transport of recent Tapo and Kasa firmware
that replaces the older logins with a password-authenticated key exchange:
a SPAKE2+ login as defined by RFC 9383 (P-256, SHA-256, HKDF-SHA-256,
HMAC-SHA-256), with device-specific password forms, followed by a channel of
binary frames encrypted and authenticated with AES-CCM. It covers the
discovery of the offer, the `discover`, `pake_register` and `pake_share`
login requests, the password forms (`extra_crypt`), the key schedule, the
session cipher, sequence numbers, session lifetime, failure codes and
lockout, and gives known-answer vectors.

Devices concerned: cameras, doorbells and camera hubs whose firmware
announces login generation 4 or a `tpap` offer on port 443 (for example a
C101 hardware 5.0 on firmware 1.4.3, a C510W on firmware 1.3.4), and plugs,
switches, hubs and robot vacuums of the SMART family on recent firmware (for
example P110 EU 1.4.0, P100 UK 1.4.0, EP25 1.4.1, KP125M 1.4.1, HS200 1.4.0,
S505D 1.4.0, RV20 1.3.0, H110 1.5.4, KH100 1.8.0). The integration
(`custom_components/tapo_kasa`, version 0.0.1) implements TPAP for the camera
dialect and for the devices of the SMART dialect it drives (smart hubs and
chimes), with the password forms and the channel cipher listed below; the
other forms and ciphers are refused as unsupported.

The older camera logins on the same port are described in
[Camera HTTPS control channel](camera-channel.md); the JSON requests carried
inside a session are described in [Request dialects](requests.md).

Related documents: [Discovery](discovery.md), [Transports](transports.md),
[Camera HTTPS control channel](camera-channel.md),
[Request dialects](requests.md), [Media](media.md),
[Cameras](../devices/cameras/README.md),
[Plugs and switches](../devices/plugs-and-switches.md),
[Hubs](../devices/hubs.md), [Architecture](../integration/architecture.md).

## Conventions

| Notation | Meaning |
|---|---|
| `a ‖ b` | Concatenation of byte strings (texts are UTF-8 encoded first). |
| `B64(b)` | Standard Base64 (RFC 4648 section 4 alphabet, `=` padding). Every binary value of the login travels in this form. |
| `hex(b)` | Lower-case hexadecimal text of bytes. |
| `HEX(b)` | Upper-case hexadecimal text of bytes. |
| `LE64(n)` | Unsigned integer `n` on 8 bytes, least significant byte first. |
| `BE32(n)` | Unsigned integer `n` on 4 bytes, most significant byte first. |
| `SEC1u(P)` | Uncompressed SEC 1 encoding of a point: `04 ‖ x (32 bytes) ‖ y (32 bytes)`, 65 bytes. |
| `G` | Generator of P-256. |
| `n` | Order of P-256: `FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551`. |
| `HKDF(ikm, salt, info, L)` | HKDF with SHA-256 (RFC 5869); no salt means a salt of 32 zero bytes. |
| `HMAC(k, m)` | HMAC-SHA-256. |

Scalars are big-endian unsigned integers.

## Where TPAP applies

| Device type | How it announces TPAP | Port and URL scheme | Status in the integration |
|---|---|---|---|
| `SMART.IPCAMERA`, `SMART.TAPODOORBELL`, camera hubs (`SMART.TAPOHUB` with `is_support_https: true`) | Discovery: top-level `encrypt_type: ["4"]` with `tpap: {"noc":1,"pake":[2],"port":443,"tls":1}`, or management scheme `TPAP`. HTTP: the first request of the older login answered `{"error_code":-40211}` | 443, `https` | Supported (`TapoKasaEncryption.TPAP`, `TapoKasaDialect.CAMERA`) |
| `SMART.TAPOPLUG`, `SMART.KASAPLUG`, `SMART.KASASWITCH`, `SMART.TAPOSWITCH` on recent firmware | Discovery: `tpap` with `tls: 0`, `port: 80`, `pake: [2]` (or `[2, 5]`), `dac` and `noc` both 0 or both 1, and `tpap_preferred: true` | 80, `http` | The login is implemented for the SMART dialect, but these families are not supported as devices: `device_kind` refuses them after the identification. |
| `SMART.TAPOHUB` (H100, H110), `SMART.KASAHUB` (KH100), `SMART.TAPOCHIME` | Discovery: management scheme `TPAP`, or a `tpap` offer holding `pake` `2`. KH100 1.7.5 lists the component `tpap` and announces `tpap_preferred: false` while it speaks KLAP. An H110 on firmware 1.5.4 answers `discover` on port 80 with an offer and asks the `passwd_id` 4 form, which is the password unchanged. An H100 on firmware 1.7.10 announces TPAP and takes the SPAKE2+ login with the account password. A KH100 on firmware 1.8.0 announces `tpap` `{"tls":0,"dac":1,"noc":1,"pake":[2],"port":80}`, `tpap_preferred: true` and the management scheme `TPAP` with `lv` 2, and takes the login on port 80. Unconfirmed: which `passwd_id` and channel ciphers the H100 and the KH100 ask for | 80, `http` | Supported (`TapoKasaEncryption.TPAP`, `TapoKasaDialect.SMART`); see [Hubs](../devices/hubs.md). |
| `SMART.TAPOROBOVAC` (RV20 1.3.0) | `tpap` with `tls: 2`, `port: 4433`, `dac: 1` | 4433, `https` with a certificate of the vendor authority | Not supported. |

A firmware update can move a device from one transport to another (AES or
KLAP to TPAP), so a stored scheme can become wrong; see
[How the integration follows a change of scheme](#how-the-integration-follows-a-change-of-scheme).

## The TPAP offer

The `tpap` object appears in the UDP discovery answer (see
[Discovery](discovery.md)) and in the answer to the `discover` login request
(see [Discover request](#discover-request)).

| Member | JSON type | Meaning |
|---|---|---|
| `pake` | array of integers | Login secrets the device accepts: `2` the account password (`passcode_type` `userpw`); `0` the default passcode (setup mode, before the device is bound to an account); `1` a setup code; `3` a shared token; `5` seen as the account password on some devices of the IoT range. A device in normal operation lists `[2]`; `[0]` means setup mode. |
| `port` | integer | Port of the TPAP login and channel. |
| `tls` | integer | `0`: plain HTTP; `1`: HTTPS with a certificate nobody can verify; `2`: HTTPS with a certificate signed by the vendor authority. |
| `dac` | integer | `0` or `1`: whether the device holds a device attestation certificate, of which a client may ask a proof in `pake_share`. The proof is optional: devices that announce `dac` 1 (a KH100 on 1.8.0, plugs on 1.4.x) take the login without it. The integration never asks for it and never sends `dac_nonce`: the confirmation of the SPAKE2+ exchange already proves that the device holds the password, so `dac` takes no part in the choice of the channel. `1` is seen with `tls` 2 on a robot vacuum and with `tls` 0 on plugs, switches and hubs. Unconfirmed: the exchange itself, a random `dac_nonce` (B64 of 32 bytes) sent in `pake_share` and answered with the certificate chain (`dac_ca`, `dac_ica`) and `dac_proof`, an ECDSA P-256 signature over the shared key followed by the nonce. |
| `noc` | integer | `0` or `1`: whether the device takes a login with an operational certificate issued to the account; the vendor application tries that login first when it holds such a certificate, and falls back to SPAKE2+. `1` on cameras (C101 5.0 1.4.3, C510W 1.3.4, which send no `dac`), on robot vacuums, and on plugs, switches and hubs that send `dac` 1. Nothing requires it for the SPAKE2+ login. Unconfirmed: the certificate exchange itself. |
| `user_hash_type` | integer | Present in the `discover` answer of some cameras: `1` when the device expects the account name as `HEX(SHA256("admin"))`; absent or another value for `hex(MD5("admin"))`. |
| `tpap_preferred` (top level of the discovery answer, next to `tpap`) | boolean | `true` when the device prefers TPAP; `false` when the firmware knows TPAP while *Third-Party Compatibility* is on. The older scheme may then still work (KH100 on 1.7.5, chimes), or refuse its first exchange: an HS200 on firmware 1.4.0 announces AES, answers its key exchange with `1003` and takes the SPAKE2+ login with the usual settings. |

### How the integration chooses TPAP

Implemented in `client/probe.py` (see [Discovery](discovery.md) for the
whole identification):

- `_identify` (UDP discovery), camera dialect: a camera, doorbell or camera
  hub uses `TapoKasaEncryption.TPAP` when `tpap.pake` holds `2`
  (`_SPAKE_SUITE`) or the management scheme is `TPAP`. The port is the port
  the user typed, else `tpap.port`, else `mgt_encrypt_schm.http_port`, else
  443. The connection is HTTPS when `mgt_encrypt_schm.is_support_https` is
  `true` or `tpap.tls` is a positive integer. The login generation is left
  as announced (4 in `encrypt_type`).
- `_identify`, SMART dialect: the device uses the scheme its management
  block announces (`AES`, `KLAP` or `TPAP`, `_SMART_SCHEMES`); a scheme
  missing from the block is taken as `TPAP` when `tpap.pake` holds `2`. A
  device that announces `KLAP` or `AES` with a `tpap` offer next to it, as
  it does while *Third-Party Compatibility* keeps the older scheme, speaks
  the older scheme; `tpap_preferred: false` without a `tpap` object selects
  nothing. For `TPAP`, the channel comes from the offer (`offered_channel` in
  `client/tpap.py`): settings the offer leaves out are those of
  `_SMART_OFFER` (`tls` 0, port 80, `pake` `[2]`); an offer whose `pake` lacks
  `2` or holds `0` (setup mode), whose `tls` is neither 0 nor 1 or that
  names no usable port (a TCP port from 1 to 65535) is refused with
  `TapoKasaUnsupportedError(scheme="tpap")`. The `dac` and `noc` members
  take no part in the choice: a KH100 on firmware 1.8.0 offering
  `{"tls":0,"dac":1,"noc":1,"pake":[2],"port":80}` is driven over SPAKE2+
  on port 80. A port the user typed wins over the offered one. Plugs,
  switches and lights that announce `dac` 1 are refused all the same, as
  every device of those families, by `device_kind` after the
  identification.
- `_async_probe_tpap` (HTTP identification, first request): the `discover`
  request on plain HTTP, port 80 unless the user typed one. A `tpap` offer,
  or `tpap_preferred: true` without one, selects TPAP for the SMART dialect
  with the offered (or usual) settings. Any other answer passes to the next
  request.
- `_async_probe_aes`: an AES key exchange answered `1003` selects TPAP for
  the SMART dialect, on the probed port, with the usual settings. A switch
  whose TPAP firmware keeps the older scheme through *Third-Party
  Compatibility* (HS200 hardware 5.26 and 6.6, firmware 1.4.0 Build 260910)
  answers the AES key exchange with `{"error_code":1003}` before any login,
  and takes the TPAP login with the usual settings.
- `_async_probe_camera` (HTTP identification, last request): the first
  request of the older camera login (account `admin`, no password) answered
  `-40211` is followed by `discover` on the same HTTPS port, for the
  settings the camera offers: an offer selects TPAP for the camera dialect
  with those settings, and an answer without an offer or a refusal (a C510W
  on firmware 1.3.4 answers `-40209`) selects it with the usual settings of
  the cameras (HTTPS, the typed port or 443, `pake` `[2]`). Nothing in these
  answers tells whether the third-party compatibility setting turns the
  client away: the SPAKE2+ login tells it (see
  [Third-party compatibility](#third-party-compatibility)). A first answer
  with a `result.tpap.pake` list holding `2` selects TPAP at once. The
  connection is HTTPS unless the offer names `tls` 0; the port is the typed
  one, else the offered one, else 443 (80 over plain HTTP). Every request
  of the camera dialect goes out on a connection of its own, closed once
  its answer is read (see
  [transports.md](transports.md#connections)).
- `async_probe_spake`: a device already configured that refuses its stored
  scheme is asked `discover` alone, on the channel of its dialect. A camera
  that refuses it with an error code takes the usual settings of the
  cameras; a camera that grants it without an offer, a SMART device that
  refuses it and an answer that is not the one of a device give nothing;
  see
  [How the integration follows a change of scheme](#how-the-integration-follows-a-change-of-scheme).

### Third-party compatibility

The Tapo app switch *Me > Third-Party Services > Third-Party Compatibility*
decides whether a device keeps its older login next to TPAP. Cameras with the
switch off, or whose switch was not applied to them, answer the older login
with `-40211`, as cameras whose firmware only takes the SPAKE2+ login from
local applications do: that answer alone does not tell the two apart, and
the integration takes the SPAKE2+ login either way. At the SPAKE2+ login,
a camera whose switch is off may take `pake_register` and refuse
`pake_share` for every passcode form as it refuses a wrong password (a C230
on firmware 1.9.1 answers `-40401` to both forms), which the integration
reports as refused credentials: the reauthentication form names the switch.
A camera that refuses `pake_register` itself, with `-40211` or `-40209`,
is reported as the switch (`TapoKasaCompatibilityError`, configuration flow
error and repair issue `third_party_compatibility`), since such a refusal
comes before any proof and says nothing about the password. Unconfirmed:
which cameras refuse `pake_register` with `-40211` while the switch is off;
`-40209` to `pake_register` is also what a C510W on firmware 1.3.4 answers
for an account name it does not know. Plugs and hubs with the
switch on announce `tpap_preferred: false` and keep KLAP or AES, or, as an
HS200 on firmware 1.4.0 does, announce AES and refuse its key exchange with
`1003` while they take the SPAKE2+ login. A SMART
device whose switch is off answers the KLAP `handshake1` and `handshake2`
with HTTP 403. See
[Camera HTTPS control channel](camera-channel.md#third-party-compatibility-in-the-tapo-app)
and [Transports](transports.md#first-exchange-handshake1).

## Endpoints and HTTP conventions

| Item | Value |
|---|---|
| Login URL | `<scheme>://<host>:<port>/` (request target `/`). The three login requests go there. |
| Session URL | `<scheme>://<host>:<port>/stok=<stok>/ds`. Every frame goes there. |
| Method | `POST`, HTTP/1.1. |
| Login bodies | JSON, `Content-Type: application/json`; answers are JSON. |
| Frames | Binary, `Content-Type: application/octet-stream`; answers are binary frames or, for a refusal, JSON. |
| TLS (`tls` 1) | Self-signed certificate matching no host name. |

Integration (`TapoKasaTpapTransport` in `client/tpap.py`):

- Every request carries `requestByApp: true`, `User-Agent: Tapo CameraClient
  Android` (`APP_HEADERS`) and `Referer: <scheme>://<host>:<port>`. Login
  requests add `Accept: application/json` and the JSON content type; frames
  add `Content-Type` and `Accept` `application/octet-stream`. The `Host`
  header is the one the HTTP client writes. Implemented.
- The URL scheme is `https` when the connection is HTTPS
  (`TapoKasaConnection.https`), without certificate verification and with
  the extra cipher suites of `client/http.py` (see
  [Camera HTTPS control channel](camera-channel.md#tls)). `tls` 2 (vendor
  authority) is not checked against that authority. Implemented for `tls` 1;
  `tls` 2 Not implemented (no device of that kind is supported).
- One exchange is limited to `DEFAULT_TIMEOUT` (10 s). Bodies and paths are
  never logged. Implemented.

## Login at a glance

| Step | Direction | Body |
|---|---|---|
| 1 | Client → login URL, once per device | `{"method":"login","params":{"sub_method":"discover"}}` |
| 2 | Device → client | `{"error_code":0,"result":{"tpap":{…,"user_hash_type":1}}}` or a refusal |
| 3 | Client → login URL | `{"method":"login","params":{"sub_method":"pake_register","username":U,"user_random":B64(r_u),"cipher_suites":[1],"encryption":["aes_128_ccm"],"passcode_type":"userpw"}}` |
| 4 | Device → client | `{"error_code":0,"result":{"dev_salt":B64(s),"dev_share":B64(Y),"dev_random":B64(r_d),"iterations":i,"cipher_suites":1,"encryption":"aes_128_ccm","extra_crypt":{…}}}` |
| 5 | Client, no traffic | Credential from the password and `extra_crypt`; `w0`, `w1` by PBKDF2; share `X`; transcript; keys; confirmations. |
| 6 | Client → login URL | `{"method":"login","params":{"sub_method":"pake_share","user_share":B64(X),"user_confirm":B64(cP)}}` |
| 7 | Device → client | `{"error_code":0,"result":{"dev_confirm":B64(cV),"stok":S,"start_seq":q,"expired":t}}` |
| 8 | Client, no traffic | Checks `dev_confirm`; derives the channel key and base nonce. |
| 9 | Client → session URL | `BE32(seq) ‖ AES-128-CCM(request)` |
| 10 | Device → client | `BE32(seq) ‖ AES-128-CCM(answer)`, same `seq` |

The device plays the verifier of RFC 9383, the client the prover.

## Discover request

```json
{"method":"login","params":{"sub_method":"discover"}}
```

Posted to the login URL, without any credential.

| Device | Reply | Meaning |
|---|---|---|
| Camera offering TPAP | `{"error_code":0,"result":{"tpap":{"noc":1,"pake":[2],"port":443,"tls":1}}}`, possibly with `user_hash_type` | Offer, and form of the account name. |
| Camera with firmware that refuses discover (C510W 1.3.4) | `{"error_code":-40209}` | No information; the older login answers `-40211` while the SPAKE2+ login works with the usual camera settings (HTTPS, port 443). |
| Camera without TPAP firmware, speaking the older secure login (C460 1.2.2) | `{"error_code":-40413,"result":{"data":{"code":-40401,"encrypt_type":["3"],"time":10,"max_time":10}}}` | No offer: the older login answers the request as one it does not know. The request counts towards the lockout of the older login. |
| SMART device without TPAP firmware (a bulb, L530) | `{"error_code":1003}` | TPAP not available. |
| SMART device, compatibility off | `{"error_code":0,"result":{"mac":"00005E005301","sub_method":"discover","tpap":{"dac":1,"noc":1,"pake":[2],"port":80,"tls":0},"tpap_preferred":true}}` | Offer and MAC address, 12 hexadecimal digits without separators (P110M 1.4.3). |
| SMART device, compatibility on | `result.tpap_preferred: false` without `tpap` | Older scheme kept. |
| SMART device locked after failed logins | `{"error_code":-2101,…}` | See [Lockout](#lockout). |

A camera of the older secure login counts `discover` like any login
request: a C460 on firmware 1.2.2 lowers its counter of 10 attempts with it,
and suspends its logins for 1800 s at zero. A SMART device whose logins are
suspended answers `discover` with the lockout too. Unconfirmed: whether
`discover` counts on SMART devices and on cameras that offer TPAP.

Integration (`_async_login` in `client/tpap.py`): the transport sends
`discover` once, before its first login (`_username` still `None`), through
`_async_login_step`, so a lockout announced in the reply is honoured, and
nothing is sent while a suspension of the device is known. A
SMART device must grant the request and offer the login the connection
holds (`_check_offer`): no result, an offer `offered_channel` refuses, a
transport security other than the connection's, or another port while the
connection uses one of the usual ports (`AUTOMATIC_PORTS`) raise
`TapoKasaUnsupportedError(scheme="tpap")`, so that the device is identified
again; a port the user chose (a forwarded one) is not compared. A reply
matching `{"result":{"tpap":{"user_hash_type":1}}}` sets the account name to
`HEX(SHA256("admin"))`; any other reply, refusals included, sets
`hex(MD5("admin"))`. The result is kept for the life of the transport (until
the config entry is reloaded). Implemented. The identification sends
`discover` as well (`_async_probe_tpap`, `_async_probe_camera`,
`async_probe_spake` in `client/probe.py`); the `mac` of a SMART reply is not
read.

## Register request

```json
{"method":"login","params":{"sub_method":"pake_register","username":"21232f297a57a5a743894a0e4a801fc3","user_random":"ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8=","cipher_suites":[1],"encryption":["aes_128_ccm"],"passcode_type":"userpw"}}
```

| Member | JSON type | Value |
|---|---|---|
| `sub_method` | string | `pake_register`. |
| `username` | string | Account name in hash form: `hex(MD5("admin"))` = `21232f297a57a5a743894a0e4a801fc3`, or `HEX(SHA256("admin"))` = `8C6976E5B5410415BDE908BD4DEE15DFB167A9C873FC4BB8A81F6F2AB448A918` when `discover` announced `user_hash_type` 1. Cameras know no other account than `admin`, whatever the account the password belongs to. The integration sends the same name to SMART devices, which expect it too: an H110 on firmware 1.5.4 and plugs on 1.4.x firmware log in with `hex(MD5("admin"))`. |
| `user_random` | string | `B64` of 32 random bytes `r_u` drawn for this login. |
| `cipher_suites` | array of integers | `[1]`: SPAKE2+ on P-256 with SHA-256, HKDF-SHA-256 and HMAC-SHA-256. |
| `encryption` | array of strings | Channel ciphers the client accepts: `aes_128_ccm`; devices also know `aes_256_ccm` and `chacha20_poly1305`. |
| `passcode_type` | string | `userpw`: the account password is the secret. |

Integration: `_async_handshake` (`_CIPHER_SUITES`, `_CHANNEL_CIPHERS`,
`_PASSCODE_TYPE`, `_RANDOM_BYTES`); the members are written in the order
above. Implemented, with `aes_128_ccm` only: `aes_256_ccm` and
`chacha20_poly1305` are Not implemented.

### Register reply

```json
{"error_code":0,"result":{"dev_salt":"AAECAwQFBgcICQoLDA0ODw==","dev_share":"BL4G3Ukv…9QY=","dev_random":"QEFCQ0RFRkdISUpLTE1OT1BRUlNUVVZXWFlaW1xdXl8=","iterations":5000,"cipher_suites":1,"encryption":"aes_128_ccm","extra_crypt":{"type":"password_shadow","params":{"passwd_id":5,"passwd_prefix":"$5$x1hYMevsEYq2APg+$","passwd_rounds":5000}}}}
```

| Member | JSON type | Meaning |
|---|---|---|
| `dev_salt` | string (Base64) | PBKDF2 salt `s` (16 bytes in the examples). |
| `dev_share` | string (Base64) | Share `Y` of the device, a P-256 point in SEC 1 form (uncompressed, 65 bytes, or compressed, 33 bytes). |
| `dev_random` | string (Base64) | 32 random bytes `r_d` of the device. |
| `iterations` | integer | PBKDF2 iteration count: 3000 on plugs, switches and bulbs of the SMART dialect, 5000 on cameras; the value the device sends is the one to use. Unconfirmed: the count of the smart hubs. |
| `cipher_suites` | integer | Suite chosen, `1`. |
| `encryption` | string | Channel cipher chosen: `aes_128_ccm` (16-byte key), `aes_256_ccm` or `chacha20_poly1305` (32-byte keys). |
| `extra_crypt` | object, optional | Form in which the device keeps the password; see [Password forms](#password-forms). Absent when the passcode is used as it is. |

Integration (`_prove`, run in a worker thread with `asyncio.to_thread`
because PBKDF2 and the point arithmetic take tens of milliseconds):

- A missing member, a member that cannot be Base64-decoded, a `dev_random`
  of another size than 32 bytes, an iteration count that is not an integer
  between 1 and 100 000 (`_MAX_ITERATIONS`, a bound on the work a device
  that has proved nothing yet can impose; no device was seen to ask for
  more than a few thousand), or a `dev_share` that is not a point of the
  curve raise `TapoKasaResponseError`. Implemented.
- `cipher_suites` and `encryption` are checked, for cameras and SMART
  devices alike, before anything is proved (`_offered`): each must be absent
  or name the client's choice (`1`, `aes_128_ccm`), alone or as a list of
  one. Any other choice, such as `aes_256_ccm` or `chacha20_poly1305`, raises
  `TapoKasaUnsupportedError(scheme="tpap")` before `pake_share`, so no
  proof is spent and no attempt counts towards the lockout. Implemented.
- An `extra_crypt` the client does not know raises
  `TapoKasaUnsupportedError(scheme="tpap")` before `pake_share` as well.
  Implemented.
- A register refused with `-2201` or `-2202` (`_UNSUPPORTED_CODES`: the
  device takes none of the suites, or not the passcode type, the client
  offers) raises `TapoKasaUnsupportedError(scheme="tpap")`. Implemented.

## Password forms

The secret of the exchange is derived in two stages: the **passcode**, a
hash form of the account password chosen by the device family, then the
**credential**, the passcode transformed as `extra_crypt` says.

### Passcode

| Device family | Passcode | Status in the integration |
|---|---|---|
| Cameras, doorbells, camera hubs | `hex(MD5(P))`, 32 lower-case characters | Implemented (first form tried). |
| Cameras, doorbells, camera hubs | `HEX(SHA256(P))`, 64 upper-case characters | Implemented (second form tried). A C200 hardware 5.0 on firmware 1.4.6 holds this form, of the password itself: it asks for `passwd_id` 5 and refuses the MD5 form with `-40401`. A C510W on firmware 1.3.4, which asks for no `extra_crypt`, holds the MD5 form. Unconfirmed: the form held by other firmware. |
| SMART devices (plugs, switches, hubs, chimes) | The account password `P` itself | Implemented (`_smart_credential`). |
| Any device with `pake` `[0]` (setup mode) | The default passcode (see [Default passcode](#default-passcode)) | Not implemented. |

Nothing tells the client which camera form the device holds before a proof
succeeds. The integration tries the forms in the order of `_PASSCODE_FORMS`
on the first login of a transport, then only the form that worked
(`_passcode_form`); see [Login attempts](#login-attempts).

### `extra_crypt`

| `type` | `params` | Credential fed to PBKDF2 | Status in the integration |
|---|---|---|---|
| absent, `null` or empty | — | The passcode unchanged (cameras). SMART devices: the text `<username>/<password>`, the e-mail address of the account as typed, a slash, and the password. Unconfirmed: that SMART devices without `extra_crypt` use that text. | Implemented. |
| `password_shadow` | `passwd_id` 1 | MD5-crypt (`$1$`) text of the passcode | Not implemented: `TapoKasaUnsupportedError`. |
| `password_shadow` | `passwd_id` 2 | `hex(SHA1(passcode))`, 40 characters | Implemented. Seen on P100 1.4.0. An H110 on firmware 1.5.4 asks for `passwd_id` 4; plugs, switches and bulbs on 1.4.x firmware ask for `passwd_id` 2. Unconfirmed: what the H100 and the KH100 ask for. |
| `password_shadow` | `passwd_id` 3 | `hex(SHA1(hex(MD5(username)) ‖ "_" ‖ MAC))`, MAC in upper case with colons. Unconfirmed: whether the password really takes no part in this form. | Not implemented. |
| `password_shadow` | `passwd_id` 4 | The passcode unchanged. An H110 on firmware 1.5.4 asks for it. | Implemented for SMART devices (`_PLAIN_SHADOW`). |
| `password_shadow` | `passwd_id` 5 | SHA-256-crypt (`$5$`) text of the passcode under `passwd_prefix` (and `passwd_rounds`) | Implemented, see below. |
| `password_authkey` | `authkey_tmpkey`, `authkey_dictionary` | The password masked by exclusive or with the temporary key over the dictionary | Not implemented. Unconfirmed: exact algorithm. |
| `password_sha_with_salt` | `sha_name` (0 → `admin`, otherwise `user`), `sha_salt` (Base64) | `hex(SHA256(name ‖ salt ‖ password))` | Not implemented. |

Integration: `shadow_credential` in `client/spake2p.py`, preceded for SMART
devices by `_smart_credential` in `client/tpap.py` (no `extra_crypt`: the
user name and password text; `passwd_id` 4: the password; anything else:
`shadow_credential` applied to the password). The `type` is compared without
regard to case (`SHADOW_TYPE`); `passwd_id` is accepted as an integer or as
its decimal text. Anything else (`passwd_id` 1 and 3, `password_authkey`,
`password_sha_with_salt`) returns `None`, which `_async_handshake` turns into
`TapoKasaUnsupportedError(scheme="tpap")`.

### SHA-256-crypt (`passwd_id` 5)

The credential is the complete text of the SHA-256-crypt scheme of Unix
password hashing (`$5$`), computed over the passcode:

```
$5$[rounds=<R>$]<salt>$<43 characters>
```

- `passwd_prefix` is the salt specification: `$5$`, an optional
  `rounds=<R>$`, then the salt, of which at most 16 characters count;
  anything from the next `$` on is ignored. Example: `$5$x1hYMevsEYq2APg+$`.
- Rounds: 5000 when the specification names none; a named count is raised to
  at least 1000. The `rounds=` part appears in the result only when the
  specification names it.
- The result is the credential, `$5$` and salt included.

Integration: `sha256_crypt` in `client/spake2p.py`, written out from the
algorithm (no platform `crypt` routine), with at most 100 000 rounds
(`_CRYPT_MAX_ROUNDS`; more raises `ValueError`, reported as
`TapoKasaResponseError`). The separate `passwd_rounds` member is not read:
the rounds come from `passwd_prefix` only. Partially implemented.
Unconfirmed: whether a device ever announces a `passwd_rounds` that differs
from the rounds of its prefix (5000 by default); all examples agree.

## SPAKE2+ computation

The exchange follows RFC 9383 with the cipher suite
`P256-SHA256-HKDF-SHA256-HMAC-SHA256`. The device-specific parts are the
derivation of `w0` and `w1`, the context, and the empty identities.

### Constants

| Name | Value (compressed SEC 1) |
|---|---|
| `M` | `02886e2f97ace46e55ba9dd7242579f2993b64e16ef3dcab95afd497333d8fa12f` |
| `N` | `03d8bbd6c639c62937b04d997f38c3770719c629d7014d49a24b4f98baa1292b49` |

These are the points RFC 9383 gives for P-256; nobody knows their discrete
logarithms.

### Verifier scalars

```
material = PBKDF2-HMAC-SHA256(credential, dev_salt, iterations, 80 bytes)
w0 = int(material[0:40])  mod n
w1 = int(material[40:80]) mod n
```

The credential is the text of [Password forms](#password-forms), UTF-8
encoded. 40 bytes per scalar (8 more than the order needs) make the
reduction practically uniform. The device holds `w0` and `L = w1·G`.

### Shares and shared points

```
x  = random scalar, 1 ≤ x < n
X  = x·G + w0·M                      (user_share, sent uncompressed)
Y  = dev_share                       (must be a point of the curve)
Z  = x·(Y − w0·N)
V  = w1·(Y − w0·N)
```

Integration: `scalar_from_seed` draws `x` as
`int(40 random bytes) mod (n − 1) + 1` (`_SEED_BYTES`), so `x` is never 0;
`decode_point` accepts the uncompressed and compressed forms and refuses a
point off the curve; `spake2p_prove` computes the rest. The point arithmetic
is written out in `client/spake2p.py` (`point_add`, `point_multiply`) because
the cryptography package does not add arbitrary points. Implemented.

Unconfirmed: whether a device answers a `user_share` sent in compressed
form; the integration always sends 65 bytes.

### Context and transcript

```
context = SHA256("PAKE V1" ‖ r_u ‖ r_d)                   (32 bytes)
TT = LE64(32) ‖ context
   ‖ LE64(0)  ‖ idProver   (empty)
   ‖ LE64(0)  ‖ idVerifier (empty)
   ‖ LE64(65) ‖ SEC1u(M)
   ‖ LE64(65) ‖ SEC1u(N)
   ‖ LE64(65) ‖ SEC1u(X)
   ‖ LE64(65) ‖ SEC1u(Y)
   ‖ LE64(65) ‖ SEC1u(Z)
   ‖ LE64(65) ‖ SEC1u(V)
   ‖ LE64(32) ‖ w0 (32 bytes, big-endian)
```

`r_u` and `r_d` are the raw 32 bytes behind `user_random` and `dev_random`.
Every point enters the transcript uncompressed, whatever form it travelled
in. With empty identities the transcript is 534 bytes long.

### Key schedule and confirmations

```
K_main                    = SHA256(TT)
K_confirmP ‖ K_confirmV   = HKDF(K_main, no salt, "ConfirmationKeys", 64)
user_confirm (cP)         = HMAC(K_confirmP, SEC1u(Y))
expected dev_confirm (cV) = HMAC(K_confirmV, SEC1u(X))
K_shared                  = HKDF(K_main, no salt, "SharedKey", 32)
```

Each side confirms with the share of the **other** side, as RFC 9383
prescribes.

Integration: `spake2p_prove` returns `TapoKasaSpake2pKeys` (`share`,
`confirmation`, `expected`, `shared_key`); `login_context` builds the
context. Implemented.

## Share request

```json
{"method":"login","params":{"sub_method":"pake_share","user_share":"BPJMpUe0…TxB4=","user_confirm":"2MXbfrpb1sdu/lTvou/t+7cGlZK+mT3Jiq5gU3zZnEM="}}
```

| Member | JSON type | Value |
|---|---|---|
| `sub_method` | string | `pake_share`. |
| `user_share` | string | `B64(SEC1u(X))`, 88 characters. |
| `user_confirm` | string | `B64(cP)`, 44 characters. |

### Share reply

```json
{"error_code":0,"result":{"dev_confirm":"Px9BtS3ujSYitFnCPVNLH+Yz3NMhhcN4rU0cKtD3rII=","stok":"<S>","start_seq":7,"expired":3600}}
```

| Member | JSON type | Meaning |
|---|---|---|
| `dev_confirm` | string (Base64) | Confirmation `cV` of the device, 32 bytes. |
| `stok` | string | Session token (some firmware is said to name it `sessionId`; Unconfirmed). Bearer secret. |
| `start_seq` | integer | Sequence number of the first frame. |
| `expired` | integer | Lifetime of the session in seconds. |

A wrong credential is answered with a refusal instead (see
[Error codes](#error-codes)).

Integration (`_async_handshake`):

- A `dev_confirm` that is missing or not Base64, a missing or empty `stok`,
  or a `start_seq` that is not an integer raise `TapoKasaResponseError`.
- `dev_confirm` is compared with the expected value in constant time
  (`bytes_eq`). A mismatch means a device that accepted the proof without
  holding the password: `TapoKasaAuthError` is raised and no other passcode
  form is tried.
- The lifetime is `expired` when it is an integer between 1 and 86 400
  (`_MAX_LIFETIME`), else 3600 s (`_DEFAULT_LIFETIME`).
- Other members of the reply are ignored. Implemented.

## Session cipher

```
key        = HKDF(K_shared, salt "tp-kdf-salt-aes128-key", info "tp-kdf-info-aes128-key", 16)
base_nonce = HKDF(K_shared, salt "tp-kdf-salt-aes128-iv",  info "tp-kdf-info-aes128-iv",  12)
nonce(seq) = base_nonce[0:8] ‖ BE32(seq)
frame      = BE32(seq) ‖ AES-128-CCM(key, nonce(seq), plaintext, no associated data) ‖ tag (16 bytes)
```

- AES-CCM with a 12-byte nonce and a 16-byte tag; the ciphertext has the
  length of the plaintext, so a frame is 20 bytes longer than its JSON text.
- Both directions use the same key and the same nonce construction. The
  answer to a frame carries the sequence number of that frame.
- The plaintext of a request and of an answer is UTF-8 JSON.
- For `aes_256_ccm` and `chacha20_poly1305` the key is 32 bytes.
  Unconfirmed: the HKDF labels of those ciphers.

Integration: `channel_keys` in `client/spake2p.py`; `_Channel.seal` and
`_Channel.open` in `client/tpap.py` with `AESCCM(key, tag_length=16)` and
`nonce_prefix = base_nonce[0:8]` (`_NONCE_PREFIX_BYTES`). Implemented for
`aes_128_ccm`; `aes_256_ccm` and `chacha20_poly1305` Not implemented.

### Sequence numbers

- The first frame carries `start_seq`; every later frame of the session
  carries the next integer, one per frame sent, whatever its outcome.
- A device answers a frame under the same number. An answer under another
  number is not an answer to that frame.
- The number is a 32-bit unsigned value. Unconfirmed: what a device does
  after `0xFFFFFFFF`; the integration wraps to 0 (`_SEQUENCE_MASK`).

Integration (`_Channel.open`): an answer whose first four bytes differ from
those of the request, or that is byte for byte the request frame (a
reflection: with the same key and nonce in both directions, only an
identical plaintext gives an identical frame), raises
`TapoKasaResponseError`; so does an answer whose tag does not verify
(`InvalidTag`) or whose plaintext is not a JSON object. Implemented.

### Answers in clear text

A device that refuses a frame (session unknown, tag not verified) answers
with a JSON object in clear text, for example `{"error_code":-40401}`, or
with HTTP status 401. A frame can start with the byte `{` (`0x7B`) when the
first byte of its sequence number has that value, so the body is read as a
refusal only when it parses as a JSON object with a non-zero integer
`error_code`.

Integration (`_refusal_code`, `_Channel.open`): a refusal code of
`LOCKOUT_CODES` (`-40404`, `-2101`) raises `TapoKasaLockoutError` with the
duration the refusal tells, which the request layer hands to the transport
so that the suspension is remembered (see [Lockout](#lockout)); HTTP 401,
or a refusal code in `RETRYABLE_CODES` or `-40420` (`_SESSION_CODES` of
`client/tpap.py`, `-2402` included), raises `TapoKasaRetryableError` with
that code; any other refusal code raises `TapoKasaDeviceError`. A server error (HTTP 500 or
above) without a refusal code comes from a device too busy to serve the
frame and raises `TapoKasaConnectionError`. Implemented.

## Request wrapping

Camera firmware takes only batches on this channel:

```json
{"method":"multipleRequest","params":{"requests":[{"method":"getDeviceInfo","params":{"device_info":{"name":["basic_info"]}}}]}}
```

and answers

```json
{"error_code":0,"result":{"responses":[{"method":"getDeviceInfo","result":{…},"error_code":0}]}}
```

SMART devices on TPAP take a request as it is (a single method or a batch
the caller built) and answer `{"error_code":…,"result":…}`.

Integration (`TapoKasaTpapTransport.async_send`): a request whose `method`
is not `multipleRequest` is sent as a batch of one, and the first element of
`result.responses` is returned in its place. A batch answer without that
element is returned whole when it carries a non-zero `error_code`, and
replaced by `{"error_code":-100001}` (`CODE_NOT_QUERIED`, "method left
unanswered") when it reports a success. A batch request is sent and answered
as it is. A request to a device of the SMART dialect is sent as it is, and
its answer returned as it is. Implemented.

## Session lifetime and renewal

- The session lasts `expired` seconds from the login. Unconfirmed: whether
  activity extends it.
- A device that no longer knows a session answers its frames with HTTP 401
  or a clear refusal (`-40401`, `-40421` token invalid, `-40420` tag check
  failed, `-2402` on SMART devices).

Integration:

- The transport logs in again before a frame when no session exists or the
  lifetime is over (`_Channel.deadline` on the monotonic clock, no margin).
  Implemented.
- A refusal, an answer that cannot be used (wrong sequence number,
  reflection, tag not verified, no JSON object) and a failed login forget the
  session (`reset`). A device refuses a frame in clear text before it opens
  it, so a frame refused for its session (HTTP 401, or a code of
  `_SESSION_CODES`: `RETRYABLE_CODES`, `-40420`, `-40418` and `-2101`
  without lockout details) ran nothing: it is reported as
  `TapoKasaSessionLostError`, the request layer forgets the session as well
  and sends the request again on a new session after 1 s, a read with
  attempts left and a write once (see
  [Request dialects](requests.md#retries)). Implemented.
- A frame whose exchange fails on the way (connection refused or reset, time
  limit reached), that is cancelled, or that a busy device answers with a
  server error leaves the session in place: the device binds a session to
  its token, not to the connection, and a hub that answers late was waiting
  for a paired device. The next frame takes the next sequence number; a
  device that refuses it reports the session lost like any other refusal.
  Implemented.
- The transport itself never repeats a frame.
- `reset` keeps what was learned about the device: the account name form
  and the passcode form. Implemented.

## Login attempts

| Login | Requests | Integration |
|---|---|---|
| First login of a transport | `discover`, then for each passcode form in turn `pake_register` + `pake_share` until one is accepted | Up to 5 requests when both forms are refused. |
| Later logins | `pake_register` + `pake_share` with the form that worked; once more after a pause of 2 s (`_RELOGIN_PAUSE`) if that proof is refused | Some firmware refuses the first proof that follows the end of a session and accepts the same proof a moment later. |

A proof refusal is a `pake_share` answered with `-40401` or `-40418`
(`_PROOF_CODES`). When every attempt is refused, the last refusal is raised
as `TapoKasaAuthError`, and the transport then lets no other login out
until the credentials change (see
[Transports](transports.md#login-guard-and-suspended-logins)). Any other
failure (lockout, connection, other code) ends the login at once, since it
says nothing about the passcode form. An empty password is refused with
`TapoKasaAuthError` without any traffic. Implemented.

## Error codes

| Code | Where | Meaning | Integration reaction |
|---|---|---|---|
| `-40211` | Older camera login | Firmware that only takes TPAP from local applications, or *Third-Party Compatibility* off or not applied to the device. | The camera is driven over TPAP: a stored entry is identified again for it, and the identification sends `discover` for the offered settings, the usual ones of the cameras when it offers none or refuses it (see [Camera HTTPS control channel](camera-channel.md#login-error-codes)). |
| `-40211` | `pake_register` of a camera | The camera refuses the login before any proof. | `TapoKasaCompatibilityError`: configuration flow error and repair issue `third_party_compatibility`, raised at once. |
| `-40209` | `discover` on some cameras | Discover refused; the camera may still take the SPAKE2+ login (C510W 1.3.4). | Account name `hex(MD5("admin"))` assumed; the usual settings of the cameras. |
| `-40209` | `pake_register` of a camera | Account name the camera does not know (a C510W on firmware 1.3.4 answers it to the account e-mail). | `TapoKasaCompatibilityError`, as `-40211` at `pake_register`. On a SMART device: `TapoKasaDeviceError`. |
| `-40401` | `pake_share` | Proof refused: wrong password or wrong passcode form. | Next passcode form, then `TapoKasaAuthError` (translation key `invalid_auth`, reauthentication). |
| `-40401` | Frame | Session unknown. | `TapoKasaSessionLostError`, new login; the request is sent again once, a write included. |
| `-40418` | `pake_share` | TPAP authentication failed. | As `-40401` at `pake_share`. |
| `-40418` | Frame | Token expired. | `TapoKasaSessionLostError`, new login; the request is sent again once, a write included. |
| `-40420` | Frame | TPAP tag signature check failed. | `TapoKasaSessionLostError`, new login; the request is sent again once, a write included. |
| `-40421` | Frame | TPAP session token invalid. | `TapoKasaSessionLostError`, new login; the request is sent again once, a write included. |
| `-40210` | Login request | Protocol format error (request the device cannot use). | `TapoKasaDeviceError` during a login; `TapoKasaSessionLostError` on a frame. |
| `-40404` with `sec_left` | Any login request, or a frame refused in clear text | Logins suspended (cameras). | `TapoKasaLockoutError`, always; see [Lockout](#lockout). |
| `-2101` | Any login request, `discover` included (SMART devices) | Attempt limit reached: logins suspended. `lockedMinute` (minutes) and `remainAttempts` under `error_info`. | `TapoKasaLockoutError`; see [Lockout](#lockout). |
| `-2101` | Frame refused in clear text | With `error_info.lockedMinute` above 0 or `error_info.remainAttempts` 0, logins suspended; without them, a session the device dropped, which the vendor applications answer by logging in again. Unconfirmed: that a device answers a frame with `-2101`. | With those details, `TapoKasaLockoutError`; otherwise `TapoKasaSessionLostError`, new login, the request sent again once, a write included. A device that suspended its logins refuses the next login with `-2101` and `lockedMinute`, which then raises the lockout. |
| `-1501`, `1111`, `1100`, `1003`, `-1005`, `-40412`, `-2203`, `-40411`, `-60502` | Login request | Credentials or account refused (`-2203`: wrong credentials on SMART devices). | `TapoKasaAuthError` (`_CREDENTIAL_CODES`), raised at once; no other passcode form is tried. |
| `1003` | `discover` on SMART devices | TPAP not available on this firmware. | No offer: the transport raises `TapoKasaUnsupportedError(scheme="tpap")` (`_check_offer`), the identification passes to the next request. |
| `-2201` | `pake_register` | Cipher suites not supported. | `TapoKasaUnsupportedError(scheme="tpap")`. |
| `-2202` | `pake_register` | Passcode type not supported. | `TapoKasaUnsupportedError(scheme="tpap")`. |
| `-2402` | Frame | Session invalid (SMART devices). | `TapoKasaSessionLostError`, new login; the request is sent again once, a write included. |
| HTTP 401 | Frame | Session unknown. | `TapoKasaSessionLostError`, new login; the request is sent again once, a write included. |
| Other non-zero | Login request | — | `TapoKasaDeviceError` with the top-level code (or the last detail code when the top level has none); `TapoKasaResponseError` when the reply has neither a result nor a code. |
| Other non-zero | Frame | — | `TapoKasaSessionLostError` for codes of `RETRYABLE_CODES`, `TapoKasaDeviceError` otherwise. A server error without any code is a device too busy to serve the frame: `TapoKasaConnectionError`, the session kept. A server error whose body carries a session code is a lost session. |

Reading order of a login reply: a lockout first (`lockout_of` in
`client/transport.py`, see [Lockout](#lockout)); then (`_login_result`) a
`result` object with `error_code` 0 or absent is a success; otherwise the
detail codes (`error_info.code`, `data.code`, `result.code`,
`result.data.code`) and the top-level code are searched for `-2201` or
`-2202`, then for a code of `_CREDENTIAL_CODES`; otherwise the top-level
code, else the last detail code, makes a `TapoKasaDeviceError`.

## Lockout

- Cameras: the lockout of the older camera login applies to TPAP login
  requests as well (`-40404` with `sec_left`, or `sec_left` in `result.data`;
  see [Camera HTTPS control channel](camera-channel.md#lockout)). TPAP
  cameras announce a lockout with the code of the older camera login: a
  C120 or a C121 on firmware 1.9.4 answers `pake_register` with
  `{"error_code":-40404,"result":{"sec_left":166}}` while it is locked.
  Unconfirmed: whether any camera uses `-2101`.
- SMART devices: `-2101` with `error_info.lockedMinute` and
  `error_info.remainAttempts`, also in answer to `discover`. A KH100 locks
  after 15 wrong passwords. Unconfirmed: lock duration when `lockedMinute`
  is absent.

Integration: every TPAP login request, `discover` included, goes through
`_async_login_step` and `async_login_request` of `client/transport.py`, and
every login of the transport through the guard `_async_logged_in`. A reply
that grants nothing and carries a code of `LOCKOUT_CODES` (`-40404`,
`-2101`) anywhere, or a duration, raises `TapoKasaLockoutError`. A frame
refused in clear text raises it for `-40404`, and for `-2101` only when
`error_info` tells `lockedMinute` above 0 or `remainAttempts` 0
(`_suspends` in `client/tpap.py`); any other `-2101` on a frame is a lost
session. The duration is the
largest of `sec_left` (seconds) and `lockedMinute` (minutes) found under
`error_info`, `data`, `result` or `result.data`, capped at 86 400 s
(`_MAX_LOCKOUT`); a lockout told without a duration is remembered for
`LOCKOUT_DELAY` (1800 s), which the log tells once at warning level, and
raised with those seconds, or with the seconds left of a suspension
already remembered, which it leaves as it is. `remainAttempts` is only read
on a frame, to tell a suspension from a lost session. The suspension is remembered for the device, by the origin of its
logins, for every transport
and identification that share the HTTP session of the client, the
configuration flow included: no login request reaches the device until it
ends, and the lockout is raised again with the seconds left (see
[Transports](transports.md#login-guard-and-suspended-logins)). The Home
Assistant layer raises the repair issue `device_locked` with the minutes
left (1 800 s, `LOCKOUT_DELAY` in `custom_components/tapo_kasa/client/const.py`,
when the device told no duration),
translates the failure as `login_suspended` and retries the setup after the
lockout. Implemented.

## Default passcode

Before a device is bound to an account (`pake` `[0]`), its passcode is
derived from its MAC address:

```
seed     = "GqY5o136oa4i6VprTlMW2DpVXxmfW8" ‖ MAC[3:6] ‖ MAC[0:3]     (raw MAC bytes)
passcode = HEX(HKDF(seed, salt "tp-kdf-salt-default-passcode", info "tp-kdf-info-default-passcode", 32))
```

Integration: Not implemented, on purpose: only devices bound to an account
are supported.

## Concurrency

One exchange at a time per device: the transport holds `_lock` around the
login and around each frame, since the sequence numbers only make sense in
the order the device receives them and two logins would cancel each other.
The request layer serialises whole queries behind its priority gate, and
the devices paired with a hub share the session of the hub. A frame of a
camera or a camera hub goes out on a connection of its own, closed once its
answer is read, since camera hubs close their connection after each answer
while they announce that they keep it; a frame of a SMART device reuses the
connection of the previous one (see [transports.md](transports.md#connections)).
Implemented.

## How the integration follows a change of scheme

A firmware update can move a device from AES or KLAP to TPAP, or turn
*Third-Party Compatibility* off, while the device is configured. The
integration notices it by the login, never by a timer:

- At a refresh, a device that refuses its stored scheme raises
  `TapoKasaUnsupportedError` with a scheme (KLAP `handshake1` answered by a
  web page, AES key exchange answered `1003`, an offer the SMART transport
  can no longer take, a camera that answers its stored older login with
  `-40211`) or `TapoKasaCompatibilityError` (KLAP 403, a camera that refuses
  `pake_register` with `-40211` or `-40209`). The coordinator schedules one
  reload of the
  entry (`async_handle_failure`, info record "Reloading %s because it no
  longer accepts its login scheme"). Implemented.
- At setup, `_async_connect` in `__init__.py` meets the same failure and
  identifies the device again (info record "Identifying %s again because it
  refuses its stored login scheme"). A device not yet stored with TPAP that
  named TPAP, or that turned the client away, is first asked `discover`
  alone on the channel of its dialect (`async_probe_spake`): its UDP
  announcement may still name the older scheme. When that gives nothing, or
  the login it gives is refused as well, the full identification follows
  (`async_probe`), unless that login reports the third-party compatibility
  setting (`TapoKasaCompatibilityError`), which settles the cause: the
  repair issue is then raised at once and the stored parameters stay.
  Implemented.
- The parameters found go through `renewed_connection` (`coordinator.py`):
  another dialect, or a scheme weaker than the stored one (SMART: AES, then
  KLAP, then TPAP; camera: passthrough, then TPAP; `_STRENGTHS`), is refused
  with `TapoKasaUnsupportedError`, since whatever answers in place of the
  device could announce a weaker scheme to learn the password; the higher of
  the stored and found login generations is kept. The new parameters are
  stored in the entry only after a successful login with them. Implemented.
- A device that still refuses raises a repair issue: `third_party_compatibility`
  at once for a compatibility refusal, with a setup retry after 30 s at
  least (`_COMPATIBILITY_RETRY`); `login_scheme` once the identification
  ended so at `_SCHEME_FAILURES` (2) setup attempts, counted as described
  under
  [Identification again after a firmware update](discovery.md#identification-again-after-a-firmware-update).
  Both are deleted at the next successful login. Implemented.
- The configuration flow tries the login once more with the scheme a
  refusal announces (`_announced_scheme` in `config_flow.py`), and otherwise
  shows `third_party_compatibility` or `login_scheme`. Implemented.
- The upper-case SHA-256 form of the password is exposed as `media_hash`
  after a successful TPAP login of a camera, whichever passcode form the
  login used, since the media service of these devices takes that form: the
  media service of a C510W on firmware 1.3.4 takes it while its login takes
  the MD5 form. Nothing reads it (see [Media](media.md)). A SMART device
  has no `media_hash`.

## Logging and redaction

- The password, the passcode, the credential, `w0`, `w1`, the scalars, the
  keys, the token and the URL of the session never appear in logs: the
  channel object excludes them from its representation, `async_post` logs
  only the host and the first path segment cut at `=`, and the transport logs
  only "Login accepted by the device, session valid for %s s" and the index
  of a refused passcode form. Implemented.
- Diagnostics redact `stok`, `token`, `nonce`, `key`, `password`,
  `username` among others (`TO_REDACT` in `diagnostics.py`). Implemented.

## Implementation status

| Feature | Status | Where |
|---|---|---|
| TPAP selection for cameras, doorbells and camera hubs (discovery, HTTP probe, `-40211` with `discover` for the settings, the usual ones when `discover` offers nothing or is refused) | Implemented | `client/probe.py`, `client/passthrough.py` (`_async_exchange`), `config_flow.py`, `__init__.py` |
| Offers with `dac` 1 or `noc` 1 (KH100 1.8.0), without any certificate exchange | Implemented | `offered_channel` |
| TPAP for SMART devices (smart hubs, chimes) | Partially implemented: `passwd_id` 1 and 3, `password_authkey`, `password_sha_with_salt`, `aes_256_ccm` and `chacha20_poly1305` are refused as unsupported | `client/probe.py`, `client/tpap.py` |
| `discover` and account name form (`user_hash_type`) | Implemented | `TapoKasaTpapTransport._async_login` |
| Check of the SMART offer against the connection | Implemented | `_check_offer`, `offered_channel` |
| Register request, `aes_128_ccm` offer | Implemented | `_async_handshake` |
| Check of `cipher_suites`, `encryption`, `dev_random` length and iteration cap (100 000) in the register reply | Implemented | `_prove`, `_offered`, `_random`, `_iterations` |
| Camera passcode forms (MD5 lower case, SHA-256 upper case) and memory of the form | Implemented | `_PASSCODE_FORMS`, `_passcode_form` |
| SMART credential: `<username>/<password>` without `extra_crypt`, password for `passwd_id` 4 | Implemented | `_smart_credential` |
| `extra_crypt` none, `password_shadow` 2 and 5 | Implemented | `shadow_credential`, `sha256_crypt` |
| `passwd_rounds` member | Not implemented | Rounds taken from `passwd_prefix`. |
| `password_shadow` 1, 3, `password_authkey`, `password_sha_with_salt` | Not implemented | Unknown forms raise `TapoKasaUnsupportedError`. |
| SPAKE2+ prover (RFC 9383), point validation | Implemented | `client/spake2p.py` |
| Constant-time check of `dev_confirm` | Implemented | `_async_handshake` (`bytes_eq`) |
| AES-128-CCM channel, sequence numbers, reflection and replay refusal | Implemented | `_Channel` |
| `aes_256_ccm`, `chacha20_poly1305` | Not implemented | Refused before any proof. |
| Session lifetime from `expired` | Implemented | `_Channel.deadline` |
| Lost session detection and new login, a write sent again once on a new session; session kept across connection failures | Implemented | `_Channel.open`, `TapoKasaProtocol._async_attempts` |
| Third-party compatibility told by a camera that refuses `pake_register` (`-40211`, `-40209`) | Implemented | `_async_handshake` (`_TURNED_AWAY_CODES`) |
| Camera lockout (`-40404`, `sec_left`) | Implemented | `_async_login_step` |
| SMART lockout `-2101` (`lockedMinute`, 1800 s when untold), at a login, and on a frame only with `lockedMinute` above 0 or `remainAttempts` 0 | Implemented | `lockout_of`, `suspend`, `_Channel.open`, `_suspends` |
| `remainAttempts` | Partially implemented: read on a frame refused with `-2101` only, to tell a suspension from a lost session | `_suspends` |
| `-2203` as refused credentials, `-2402`, `-40418` and `-40420` on a frame as a lost session | Implemented | `AUTH_CODES`, `RETRYABLE_CODES`, `_SESSION_CODES` |
| `-2201`, `-2202` as an unsupported login | Implemented | `_UNSUPPORTED_CODES` |
| Change of scheme followed after a firmware update | Implemented | `__init__.py` (`_async_connect`), `async_probe_spake` |
| Default passcode (`pake` 0), setup code, shared token | Not implemented | On purpose. |
| `tls` 2 with the vendor certificate authority | Not implemented | Offers asking for it are refused. |

## Known-answer vectors

Every value below was computed from the formulas of this document and agrees
with the integration: `tests/test_client_spake2p.py` checks the RFC 9383
vector, `tests/test_client_tpap.py` replays vectors A, B and C and the
zero-key frame byte for byte. Lower-case hexadecimal stands for raw bytes.

### RFC 9383 test vector (key schedule check)

With the context `SPAKE2+-P256-SHA256-HKDF-SHA256-HMAC-SHA256 Test Vectors`,
`idProver` `client` and `idVerifier` `server`, the transcript is 570 bytes
long and:

| Value | Result |
|---|---|
| `w0` | `bb8e1bbcf3c48f62c08db243652ae55d3e5586053fca77102994f23ad95491b3` |
| `w1` | `7e945f34d78785b8a3ef44d0df5a1a97d6b3b460409a345ca7830387a74b1dba` |
| `x` | `d1232c8e8693d02368976c174e2088851b8365d0d79a9eee709c6a05a2fad539` |
| `y` | `717a72348a182085109c8d3917d6c43d59b224dc6a7fc4f0483232fa6516d8b3` |
| `X` | `04ef3bd051bf78a2234ec0df197f7828060fe9856503579bb1733009042c15c0c1de127727f418b5966afadfdd95a6e4591d171056b333dab97a79c7193e341727` |
| `Y` | `04c0f65da0d11927bdf5d560c69e1d7d939a05b0e88291887d679fcadea75810fb5cc1ca7494db39e82ff2f50665255d76173e09986ab46742c798a9a68437b048` |
| `K_main` | `4c59e1ccf2cfb961aa31bd9434478a1089b56cd11542f53d3576fb6c2a438a29` |
| `K_confirmP` | `871ae3f7b78445e34438fb284504240239031c39d80ac23eb5ab9be5ad6db58a` |
| `K_confirmV` | `ccd53c7c1fa37b64a462b40db8be101cedcf838950162902054e644b400f1680` |
| `cP` | `926cc713504b9b4d76c9162ded04b5493e89109f6d89462cd33adc46fda27527` |
| `cV` | `9747bcc4f8fe9f63defee53ac9b07876d907d55047e6ff2def2e7529089d3e68` |
| `K_shared` | `0c5f8ccd1413423a54f6c1fb26ff01534a87f893779c6e68666d772bfd91f3e7` |

### Vector A: SHA-256 passcode, `password_shadow` 5

Inputs:

| Input | Value |
|---|---|
| Password | `secret pw` |
| Passcode (`HEX(SHA256(P))`) | `7320FF2D9FBC4EDA5FF8AE496978B392AED3F0B8508D3BBD9C060EC6C98389AE` |
| `extra_crypt` | `{"type":"password_shadow","params":{"passwd_id":5,"passwd_prefix":"$5$x1hYMevsEYq2APg+$","passwd_rounds":5000}}` |
| `dev_salt` | `000102030405060708090a0b0c0d0e0f` (`AAECAwQFBgcICQoLDA0ODw==`) |
| `iterations` | 5000 |
| `r_u` | `202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f` (`ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8=`) |
| `r_d` | `404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f` (`QEFCQ0RFRkdISUpLTE1OT1BRUlNUVVZXWFlaW1xdXl8=`) |
| `x` | `606162636465666768696a6b6c6d6e6f707172737475767778797a7b7c7d7e80` |
| `y` (device scalar) | `808182838485868788898a8b8c8d8e8f909192939495969798999a9b9c9d9ea0` |
| Account name | `21232f297a57a5a743894a0e4a801fc3` |

Results:

| Value | Result |
|---|---|
| Credential | `$5$x1hYMevsEYq2APg+$v.G13h2HfzM.IDWh6ZlyvXaZZ8b.8zW0OWnYh9w2aU1` |
| PBKDF2 output (80 bytes) | `9e14cd1bf403a3d8499341aebec245862b6e695321e6c4d59cbceaa56e72555c1bc979c297f1280081abcd7b446e9b4cee2a35bd73a854f93459cc440025c4734f0f857f1a4fdd2f5ef7e6329e8fbc75` |
| `w0` | `3d96e5862ca9d49254dd4e52e57f565758015e0a886d0abe67b8c30ef78626cc` |
| `w1` | `3298d109ad8dec3156566f84872906ad0bfcd79e766472c9add02b7bb9b7ad2d` |
| `L = w1·G` | `0498d5abf8bb8f554a02f0a1a7ed5cbb5ae5f32a548acaf06b7b355d6157a9c230c3230cbd6bf40cabb363a25f980dc7aca955b57f795b83c4fe091414e8bd9c93` |
| `Y` (`dev_share`) | `04be06dd492fd69c12caa6259a80070646350216a97409240acb5ef7e5d4916fb4957e0a7692f94395911c0d215d157b118892c5db9bfa5b6fd386630522caf506` |
| `X` (`user_share`) | `04f24ca547b41fb98f6ca997efa45596e9ccf641e29e012ba05bbdd0441284b1529319727dd6cd32f8b28acd38708c5c2d4e9d7eb9c2c67162d7ce4a540853c41e` |
| `Z` | `046b69af1000c47cd3677fe37d9da7a90ec6a37676bf5e09642afacd76010778740a97aeaafabae64d1b184db8f87233fe135a06bfd85b8f50436d7330c455dfc5` |
| `V` | `04043cba0d79597afdd045cf2aa3d7ee6a96c446e000f349a5da65034879ad1d885f0405085f3159812b34b92f434477facf68f26658834cd5a852189c75a37cac` |
| `context` | `541dbe166eda1ea04745df1a70a11d5a173e947a7dfbe98379d6c349085f1e99` |
| Transcript length | 534 bytes |
| `K_main` | `faa44dc820ff60b3979232c38b4b7b6deb758eab2f17316e030ead42ba1869ba` |
| `K_confirmP` | `a8d667d63cfb40e53c7f00781d787742f14802e81daa108f22563d4f3cc10cf9` |
| `K_confirmV` | `1dc1854660df11af6bc623a9421959541f2d26319abfefc291c9c2b3091e9f4f` |
| `user_confirm` | `d8c5db7eba5bd6c76efe54efa2efedfbb7069592be993dc98aae60537cd99c43` (`2MXbfrpb1sdu/lTvou/t+7cGlZK+mT3Jiq5gU3zZnEM=`) |
| `dev_confirm` | `3f1f41b52dee8d2622b459c23d534b1fe633dcd32185c378ad4d1c2ad0f7ac82` (`Px9BtS3ujSYitFnCPVNLH+Yz3NMhhcN4rU0cKtD3rII=`) |
| `K_shared` | `5061275fe6211dffa4e86f22178edaf25e4fdb25906980e92224e083c2973d1a` |
| Channel key | `1e787fce9fcbe40857d1d3ff10f4397a` |
| Base nonce | `89dbebb7e41a1e7a20ba0ee7` |
| Nonce for `seq` 7 | `89dbebb7e41a1e7a00000007` |

Wire bodies of vector A:

```
pake_register request:
{"method":"login","params":{"sub_method":"pake_register","username":"21232f297a57a5a743894a0e4a801fc3","user_random":"ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8=","cipher_suites":[1],"encryption":["aes_128_ccm"],"passcode_type":"userpw"}}

pake_register reply:
{"error_code":0,"result":{"dev_salt":"AAECAwQFBgcICQoLDA0ODw==","dev_share":"BL4G3Ukv1pwSyqYlmoAHBkY1AhapdAkkCste9+XUkW+0lX4KdpL5Q5WRHA0hXRV7EYiSxdub+ltv04ZjBSLK9QY=","dev_random":"QEFCQ0RFRkdISUpLTE1OT1BRUlNUVVZXWFlaW1xdXl8=","iterations":5000,"cipher_suites":1,"encryption":"aes_128_ccm","extra_crypt":{"type":"password_shadow","params":{"passwd_id":5,"passwd_prefix":"$5$x1hYMevsEYq2APg+$","passwd_rounds":5000}}}}

pake_share request:
{"method":"login","params":{"sub_method":"pake_share","user_share":"BPJMpUe0H7mPbKmX76RVlunM9kHingEroFu90EQShLFSkxlyfdbNMviyis04cIxcLU6dfrnCxnFi185KVAhTxB4=","user_confirm":"2MXbfrpb1sdu/lTvou/t+7cGlZK+mT3Jiq5gU3zZnEM="}}

pake_share reply:
{"error_code":0,"result":{"dev_confirm":"Px9BtS3ujSYitFnCPVNLH+Yz3NMhhcN4rU0cKtD3rII=","stok":"fakestok","start_seq":7,"expired":3600}}
```

Frames of vector A (session URL `https://192.0.2.1:443/stok=fakestok/ds`):

Request, `seq` 7, plaintext (128 bytes)
`{"method":"multipleRequest","params":{"requests":[{"method":"getDeviceInfo","params":{"device_info":{"name":["basic_info"]}}}]}}`,
frame (148 bytes, tag `209262d95a5e7d63ff4785136a3948bd`):

```
00000007d098c22422e85b631c4e6633e96837d43539b9e02faa12fb3616a0b8fdc976573f7712980efcab014ce580905b4c4bc4439d65679706546e6371573241e538daa710c1a7baa969eb46ea59c9bf8d7037a4a3d038d3db0ff3a3a828e277baca646dc489a1ca147bd7904357f7822292acfdb9db7bd27538c09d66d5219052bf45209262d95a5e7d63ff4785136a3948bd
```

Answer, `seq` 7, plaintext (153 bytes)
`{"error_code": 0, "result": {"responses": [{"method": "getDeviceInfo", "result": {"echo": {"device_info": {"name": ["basic_info"]}}}, "error_code": 0}]}}`,
frame (173 bytes, tag `adf2efbcac0ed6c048d7f5b2a6431c77`):

```
00000007d098ca3324ef46585d1b203bbe3e638d6975fec02fa812f23140b8b4a49b65402d6a0ed447e2fa5113b4ae8e0a555d9211a97a67c04302616961316d15eb3ecbaa1bd1a1fbe000a752e00890f189337fe5b5817f8ac842b5fcfe3aa37680d56368cef4f2df507a94c7060eefb7619da8acea987f99793fdcd658f7358369ad1ad7512ee89ff206238990942a888c367b96d64d81e5515b5cf2adf2efbcac0ed6c048d7f5b2a6431c77
```

Request, `seq` 8, plaintext
`{"method":"multipleRequest","params":{"requests":[{"method":"a","params":{}},{"method":"b","params":{}}]}}`,
frame (tag `bdc17455cb5b2c6f8afeb52dd07f1886`):

```
0000000833102862d057cc85dd2f3daa3d6a4fdcbdc97a8abae3589ad0ee4abc7412a77a9fcfc9e1017bea8cae101acd3daff22038aa0da221f8306e1bc371ae23977cd5d5f34f8a988bf6cbe9d91402f6710ea9ca68072d13ba681bb833e188c227fe81bb66f8f828c15cb1813cbdc17455cb5b2c6f8afeb52dd07f1886
```

Answer, `seq` 8, plaintext
`{"error_code": 0, "result": {"responses": [{"method": "a", "result": {"echo": {}}, "error_code": 0}, {"method": "b", "result": {"echo": {}}, "error_code": 0}]}}`,
frame (tag `158ef4b7340574facc13ac022ce93177`):

```
0000000833102075d650d1be9c7a7ba26a3c1b85e1853daabae15893d7b852b02d40b46d8dd2d5ad4865bbdcf14134d36cb6e4766a9e12a276bd6667568b73b673932d8c9bf70cc2d99da78cb0ca065de02a57b9d2304f6012ea2056a84eaec5d623aedaf625a7ee73c703819935049a4331a65d643ee090bc8a0c9c9d4d64610f239441ee96ce8393738bcb80db1ce1548e99b55df7fb998938efa78c29654f5204c9bc158ef4b7340574facc13ac022ce93177
```

### Vector B: MD5 passcode, no `extra_crypt`

| Input | Value |
|---|---|
| Password | `secret pw` |
| Passcode = credential (`hex(MD5(P))`) | `7124c008ca67e047512f8120c47bb854` |
| `dev_salt` | `f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff` (`8PHy8/T19vf4+fr7/P3+/w==`) |
| `iterations` | 5000 |
| `r_u` | 32 bytes `a5` (`paWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaU=`) |
| `r_d` | 32 bytes `5a` (`WlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlo=`) |
| `x` | `00000000ffffffff00000000000000004319055258e8617b0c46353d039cdab0` (32 bytes `ff` reduced modulo `n − 1`, plus 1) |
| `y` | `0101010101010101010101010101010101010101010101010101010101010102` |

| Value | Result |
|---|---|
| `w0` | `06effa793351a19ef0e257a74a01a0c5764e4a0dc4abb87fc92857aaf27b022c` |
| `w1` | `acfb4ffba11a43ea9882fc622e886b5435d238267d47aab809d921ce09256e23` |
| `dev_share` | `BM3ph/8w972hYoMXcDK4QLEsEYmN68QsVJ+IdIngIko9fXvhrbeMdVXYFP9Epw3VBA0RneztY+qudGWm0JKS9tY=` |
| `user_share` | `BHSmO6fRM3svwxBIU4t8rpDm9ItsRHvrNXMfBDrFaLZUnJ0EmFEt2zYBqLTIHkGZkJhL/Ow5ggkUg5bo8eJLm0U=` |
| `context` | `b538002ec3ce6ca00314d82713e524d977932bef0b0192eaf34b0ed87ed62f57` |
| `K_main` | `53916ec2e6b65680679a20a1f7f84071204a4222998f3e73b0581a3e25598eea` |
| `user_confirm` | `rhGyNs3AUrhux8Vov7HRQ8GxsZ7YHuwEOG9xtuA45io=` |
| `dev_confirm` | `+7E2Lb9KaftHu2qh2WkMpzyMUF35MPdKCzrQDEP+z3o=` |
| `K_shared` | `535c8f604755b563583bf19d734f414565121251ee8b4dba170078e29fc782de` |
| Channel key | `34aa17279c81eab3f935d6ad5b2a77f1` |
| Base nonce | `198edcf4c3383215ff5eb5c3` |

Request `seq` 7, same 128-byte plaintext as vector A:

```
000000072ba645574faeec6f1e195a522a7c04d2a7c44b31a951ff91cbac6745ce6dda6878e9c7e0a999eea42f1e252cdaebe5be7a049c284e0e8966fcfc310a3b057e076ad8dc882b2ab6bc739b8ecc4f7585c2441ef2f712760761bbccea76f7a2b6353209b589aa392ac708375b4b0fac20f6e98625c137217fecb3bc7f1101951a173ef4200385fbfb65683a23168a99726e
```

### Vector C: SHA-256 passcode, `password_shadow` 2

Same inputs as vector A, `extra_crypt`
`{"type":"password_shadow","params":{"passwd_id":2}}`.

| Value | Result |
|---|---|
| Credential (`hex(SHA1(passcode))`) | `375a87012c3087dcb9c96f687dc353e18f567aad` |
| `w0` | `d530eccd441e497d91feb84c94535ecad44cb734ac07f7758df1cd440f619878` |
| `w1` | `7e3f6d664bba7a57ff9a75c65207dbcd95c1e5c7753ac0d97fd37ceef642f5e2` |
| `dev_share` | `BH/8PD0cVzAr9EYCcYEVrkEMLZa0iIBTUoIzfmWFR43dj3xSMKuc1XHZT9ZMokFGYAEVOG4Jo/2/rFhYYdofxK4=` |
| `user_share` | `BDO1/wjlSGcOZjFTx7n2fOOrSNGNuVtBRWLHgrBzwXOJ+JnwGBpt70Yn2OSb46rr6tJR0I49qUCZ0aCQgdPaaIk=` |
| `user_confirm` | `Kn+VksF6YvKoHgnEbKTKxFj5QpgYhe6IgboE5lqzrp8=` |
| `dev_confirm` | `qkMbfxfjd7EtdyDEMhrfBCU9ye+U4PSYVTHCKzOjzYw=` |
| `K_shared` | `2161d3b743728653b2c72d9ec26b6b9db6a36feb52d36d152592d441307e21b2` |
| Channel key | `0c5e37f46f7e0a78cfe460865571b2f6` |
| Base nonce | `26fe341b71eee8253e50ca9f` |

### Channel-only vectors

| Inputs | Frame |
|---|---|
| Key 16 zero bytes, base nonce 12 zero bytes, `seq` 1, plaintext `{"method":"multipleRequest","params":{"requests":[]}}` (53 bytes) | `00000001095d9dd9b3d2ce62864ca5033b29ec888ca837c0fb21abea557e402d013fc0b32ccba5f8313e77f2a96a759bb08da50e664759faccb7ce7392ebd839f03e029ae6fedb748d` (73 bytes) |
| `K_shared` = bytes `00` to `1f`, giving key `1f477a8c3d031511dcfd57aa01895887` and base nonce `4240c38bb08a77faaae56105`; `seq` `0x01020304`, plaintext `{"method":"get_device_info"}` | `01020304c0331c1c36a5df4ce0c68e5a27b2667ebf842dc994a3fd24b9e860a60fab76d4b66b9b669d95cca10c012f13` (48 bytes) |

Answers the client must refuse (under the vector A session, answering the
second frame):

| Answer body (hexadecimal) | Why |
|---|---|
| `7b6e6f74206a736f6e` (`{not json`) | Starts like JSON but is neither a refusal nor a frame. |
| `0000000873686f7274` | Too short to hold a tag. |
| `00000008` followed by 40 zero bytes | Right shape, tag does not verify. |

### Password form vectors

| Input | Result |
|---|---|
| `hex(MD5("admin"))` | `21232f297a57a5a743894a0e4a801fc3` |
| `HEX(SHA256("admin"))` | `8C6976E5B5410415BDE908BD4DEE15DFB167A9C873FC4BB8A81F6F2AB448A918` |
| `hex(MD5("secret pw"))` | `7124c008ca67e047512f8120c47bb854` |
| `HEX(SHA256("secret pw"))` | `7320FF2D9FBC4EDA5FF8AE496978B392AED3F0B8508D3BBD9C060EC6C98389AE` |
| `hex(SHA1("abc"))` | `a9993e364706816aba3e25717850c26c9cd0d89d` |
| `hex(SHA1("7124c008ca67e047512f8120c47bb854"))` | `79445b79b29fa946cb8790783f44d46ce715a479` |
| SHA-256-crypt of `x`, prefix `$5$x1hYMevsEYq2APg+$` (or without the final `$`) | `$5$x1hYMevsEYq2APg+$WuWU9OpY6mEesHZD5oBFDJexbnXc2FDd.SjdPWiaKF3` |
| SHA-256-crypt of `7124c008ca67e047512f8120c47bb854`, prefix `$5$x1hYMevsEYq2APg+$` | `$5$x1hYMevsEYq2APg+$tMV7KRN.oYqPVx01B2UVSyx2hE1FmBFgE54lk4JlXqC` |
| SHA-256-crypt of the SHA-256 passcode, prefix `$5$rounds=5000$x1hYMevsEYq2APg+$` | `$5$rounds=5000$x1hYMevsEYq2APg+$v.G13h2HfzM.IDWh6ZlyvXaZZ8b.8zW0OWnYh9w2aU1` |
| Same, prefix `$5$rounds=10$x1hYMevsEYq2APg+$` (raised to 1000 rounds) | `$5$rounds=1000$x1hYMevsEYq2APg+$rnAqJ7BTWf6O8LVZ32mKHWj2zvmzNkjZVUH9de.aph3` |
| Same, prefix `$5$AbCdEfGhIjKlMnOpQrStUv$` (salt cut to 16 characters) | `$5$AbCdEfGhIjKlMnOp$h11csMvOdDXdD5q7KDmS5.1FPFB3BJdn6qba9cwu5f9` |
| Default passcode of MAC `00:00:5E:00:53:01` (formula of [Default passcode](#default-passcode)) | `19CC511EF00702B10545602453DC5229C514CB80088161D709F279E145DB1D06` |

## Unconfirmed points

- The certificate exchanges announced by `dac` (a device attestation
  certificate, of which a client may ask a proof in `pake_share`, which no
  device requires and the integration never asks for) and `noc` (a login
  with an operational certificate, which falls back to SPAKE2+).
- Whether cameras that offer TPAP count `discover` towards their lockout;
  cameras of the older secure login do (C460 1.2.2).
- Which camera firmware other than the C200 hardware 5.0 on 1.4.6 (the
  upper-case SHA-256 form of the password itself) and the C510W on 1.3.4
  (the MD5 form) holds each passcode form.
- The SMART credential when `extra_crypt` is absent (`<username>/<password>`
  or the password alone).
- The `passwd_id` 3 formula (it involves no password as described) and the
  exact `password_authkey` algorithm.
- Whether a device announces a `passwd_rounds` that differs from the rounds of
  `passwd_prefix`.
- Whether a device accepts a compressed `user_share`.
- The alternative name `sessionId` of the token.
- The HKDF labels for `aes_256_ccm` and `chacha20_poly1305`.
- What happens after sequence number `0xFFFFFFFF`.
- Whether activity extends a session beyond `expired`.
- Whether any camera uses `-2101` and its `lockedMinute` (TPAP cameras
  announce a lockout with `-40404` and `result.sec_left`, as the C120 and the
  C121 on 1.9.4 do), and the lock duration of SMART devices when
  `lockedMinute` is absent.
- Whether a device answers a frame with `-2101`: the integration takes it
  as a lost session unless its `error_info` tells minutes left or no
  attempt left.
- Which cameras refuse `pake_register` with `-40211` while their
  third-party compatibility setting is off, and which take it and refuse
  every proof, as a C230 on firmware 1.9.1 does.
- Whether the media service of every TPAP camera takes the upper-case
  SHA-256 form of the password whatever its login passcode form, as the
  C510W on 1.3.4 does.
- The default passcode formula has not been checked against a device in
  setup mode.
- Which `passwd_id` values other than 2 an H100 on firmware 1.7.10 asks
  for, and whether it chooses another channel cipher than `aes_128_ccm`
  (that firmware speaks TPAP).
- The PBKDF2 iteration count of the smart hubs.
