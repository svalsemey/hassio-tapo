# Camera HTTPS control channel

This document describes the local HTTPS control channel of Tapo cameras
(`SMART.IPCAMERA`), Tapo doorbells (`SMART.TAPODOORBELL`) and camera hubs
(`SMART.TAPOHUB` with HTTPS management, such as the H200 and the H500) on TCP
port 443: TLS, HTTP conventions, the account the device expects, the two login
schemes of this channel (the challenge-and-digest login, also called the
"secure" or "encrypt_type 3" login, and the older plain-hash login), the
`securePassthrough` encrypted request channel with its `Seq` and `Tapo_tag`
headers, session tokens, expiry, lockout and error codes. For every step it
states how the integration (`custom_components/tapo_kasa`, version 0.0.1)
implements it.

The SPAKE2+ login that recent camera firmware uses on the same port is a
different transport, described in [TPAP](tpap.md). The JSON requests carried
inside a session (method names, batches, relays to hub children, error codes
of methods) are described in [Request dialects](requests.md). Chimes
(`SMART.TAPOCHIME`, D100C) do not use this channel: they speak KLAP on port 80
(see [Transports](transports.md)).

Related documents: [Discovery](discovery.md), [Transports](transports.md),
[TPAP](tpap.md), [Request dialects](requests.md), [Media](media.md),
[Events](events.md), [Cameras](../devices/cameras/README.md),
[Doorbells](../devices/doorbells.md), [Camera hubs](../devices/camera-hubs.md),
[Architecture](../integration/architecture.md).

## Conventions

| Notation | Meaning |
|---|---|
| `a ‖ b` | Concatenation of two texts. Every hash input of this channel is text, hashed after UTF-8 encoding. |
| `SHA256(x)`, `MD5(x)` | Raw digest bytes of the UTF-8 encoding of the text `x`. |
| `HEX(b)` | Hexadecimal text of bytes `b`, two characters per byte, **upper case** (`0-9A-F`). Every hash that is re-hashed or sent on this channel is upper-case hexadecimal. |
| `B64(b)` | Standard Base64 (RFC 4648 section 4 alphabet, `=` padding, no line break). |
| `dec(n)` | Decimal text of an integer, no sign, no padding. |
| `C` | Client nonce of a login. |
| `N` | Device nonce of a login. |
| `P` | Password of the account. |
| `H` | Hash form of the password the device holds: `H256` or `HMD5`. |

No binary integer travels on this channel, so no byte order question arises.

## Where the channel applies

| Discovery `device_type` | What the device announces | Channel | Status in the integration |
|---|---|---|---|
| `SMART.IPCAMERA` | `mgt_encrypt_schm.is_support_https: true`, `encrypt_info.sym_schm: "AES"`, top-level `encrypt_type: ["3"]` (secure login) or a list of lower generations (plain-hash login), no `tpap` offer | This channel | Supported (`TapoKasaEncryption.PASSTHROUGH`) |
| `SMART.TAPODOORBELL` | Same as cameras | This channel | Supported (`TapoKasaEncryption.PASSTHROUGH`) |
| `SMART.TAPOHUB` with `is_support_https: true` and scheme AES (H200, H500) | Same as cameras; the hub relays requests to the cameras paired with it | This channel, camera dialect | Supported (`TapoKasaEncryption.PASSTHROUGH`, `TapoKasaDialect.CAMERA`) |
| `SMART.IPCAMERA`, `SMART.TAPODOORBELL`, camera hubs | Top-level `encrypt_type: ["4"]` with a `tpap` object whose `pake` list holds `2` (for example a C101 hardware 5.0 on firmware 1.4.3: `{"noc":1,"pake":[2],"port":443,"tls":1}`), or scheme `TPAP` | [TPAP](tpap.md) on the same port | Supported (`TapoKasaEncryption.TPAP`) |
| `SMART.TAPOCHIME` | KLAP | Not this channel | See [Transports](transports.md) |
| `SMART.TAPOHUB` with `is_support_https: false` (H100), `SMART.KASAHUB` (KH100) | AES over plain HTTP, KLAP or TPAP | Not this channel | See [Hubs](../devices/hubs.md) |

Discovery members that matter here (see [Discovery](discovery.md) for the
whole answer):

| Member | JSON type | Meaning |
|---|---|---|
| `mgt_encrypt_schm.is_support_https` | boolean | `true` when the management channel is HTTPS. |
| `mgt_encrypt_schm.encrypt_type` | string | Scheme of the management channel (`AES`, `KLAP`, `TPAP`); absent on cameras. |
| `mgt_encrypt_schm.http_port` | integer | Port of the management channel when not the usual one; absent on cameras. |
| `mgt_encrypt_schm.lv` | integer | Login version; absent on cameras. |
| `encrypt_info.sym_schm` | string | `AES` on cameras, doorbells and camera hubs (H200, H500). |
| `encrypt_type` (top level) | array of strings | Login generations the HTTPS port offers, as decimal text: `["3"]` for the secure login, `["1","2"]` style lists for the plain-hash login, `["4"]` for the SPAKE2+ login. |
| `tpap` (top level) | object | Offer of the SPAKE2+ login (`pake`, `port`, `tls`, `noc`); see [TPAP](tpap.md). |

### How the integration chooses this channel

Implemented in `client/probe.py`, function `_identify` (UDP discovery answer)
and function `_async_probe_camera` (HTTP fallback when the device does not
answer the UDP datagram):

- The scheme is `mgt_encrypt_schm.encrypt_type`, else
  `encrypt_info.sym_schm`, else `AES` when the device is HTTPS and announces
  login generation 3, else `TPAP` when `tpap.pake` holds `2`.
- The device speaks the camera dialect when its family is `SMART.IPCAMERA` or
  `SMART.TAPODOORBELL`, or when it is HTTPS and its scheme is `AES` or `TPAP`
  (this is how an H200 differs from an H100 of the same family).
- A camera-dialect device uses `TapoKasaEncryption.TPAP` as soon as `pake`
  holds `2` or the scheme is `TPAP`, and `TapoKasaEncryption.PASSTHROUGH`
  (this channel) otherwise.
- The login generation (`TapoKasaConnection.login_version`) is
  `mgt_encrypt_schm.lv` when it is a positive integer, else the highest
  decimal element of the top-level `encrypt_type` list.
- The port is, in this order: the port the user typed, `tpap.port` for TPAP,
  `mgt_encrypt_schm.http_port`, then 443 (`CAMERA_PORT` in `client/const.py`).
  Ports chosen automatically (443, 80, 4433) are listed in
  `AUTOMATIC_PORTS` of `client/const.py`; any other stored port is the
  user's.

The HTTP fallback sends the first request of a login (see
[First login request](#first-login-request)) with the account `admin`, a fresh
client nonce and no password, to `https://<host>:<port>` (port 443 unless the
user typed one). It is the last request of the HTTP identification, after
the TPAP `discover` request, the KLAP `handshake1` and the AES key exchange
on the plain HTTP port (see
[discovery.md](discovery.md#http-part-_async_probe_http)), since it counts
towards the login lockout of the device like any other login request. A
`result.tpap.pake` list holding `2` selects TPAP. Reply `error_code`
`-40211` sends the `discover` request to the same port and selects TPAP,
with the settings it offers, or with the usual settings of the cameras
(HTTPS, the typed port or 443, `pake` `[2]`) when it offers none or refuses
the request. `-40413` or `-40401` select
this channel, with the generation read from `result.data.encrypt_type`;
anything else means "not a camera". Both requests are sent through
`async_login_request`, like every login request: a camera whose logins are
suspended is not asked anything while the suspension is known, and one that
announces a suspension in its reply raises `TapoKasaLockoutError` instead of
being identified (see [Lockout](#lockout)).

## Endpoint and URLs

- Scheme `https`, HTTP/1.1, every request is a `POST`.
- TCP port 443 by default; see above for the other sources of the port.
- **Login URL**: `https://<host>:<port>` with an empty path (request target
  `/`). Every login request goes there.
- **Session URL**: `https://<host>:<port>/stok=<stok>/ds`. Every request of an
  open session goes there.
- `<stok>` is the session token of the last successful login, inserted as it
  was received and treated as opaque. It is a bearer secret: a session URL
  must never be logged unredacted.
- The port is always written out, including `:443`, as the vendor application
  does. An IPv6 address is written between brackets.

Integration: `client/transport.py` (`TapoKasaTransport.__init__` builds
`_authority` and `_origin`), `client/passthrough.py`
(`TapoKasaPassthroughTransport.async_send` posts to
`f"{self._origin}/stok={channel.stok}/ds"`). Implemented.

## TLS

| Item | Device behaviour | Integration (`client/http.py`) |
|---|---|---|
| Certificate | Self-signed, matching no host name; it cannot be verified. Subject and key depend on the model: `CN=TPRI-DEVICE, O=TPRI, C=US` with an RSA key of 1 024 bits on a C260 (hardware 1.0, firmware 1.1.3), which a client that verifies the certificate at the OpenSSL security level 2 refuses for its size; `CN=TAPO-DEVICE, O=TP, C=US` with an ECDSA key on the P-256 curve on a D235 (firmware 1.2.1). | Verification off: `ssl.CERT_NONE`, `check_hostname = False` (`_tls_context`). |
| Protocol versions | TLS 1.2 is negotiated by every firmware examined. A C260 (hardware 1.0, firmware 1.1.3) offered TLS 1.3 answers with TLS 1.2 and `ECDHE-RSA-AES128-GCM-SHA256` over X25519; a D235 on firmware 1.2.1 negotiates `ECDHE-ECDSA-AES128-GCM-SHA256`; both support secure renegotiation, and the C260 closes connections without a TLS close alert. Unconfirmed: the other recent firmware (C120 1.9.2, C200 hardware 3.0 1.9.1, C210 hardware 2.0 1.5.2, C220 1.5.4, C225 version 2 1.3.1, C230 1.4.2, C320WS 1.6.3, and recent C201, C530WS and TC70) offers no TLS 1.3 and only the ECDHE suites `ECDHE-RSA-AES128-GCM-SHA256` and `ECDHE-RSA-AES256-GCM-SHA384`, while older firmware offers only static-RSA suites; a TLS handshake with each would confirm it. Unconfirmed: whether any firmware still needs TLS 1.0 or 1.1. | Platform defaults of `ssl.PROTOCOL_TLS_CLIENT` (TLS 1.2 minimum, TLS 1.3 allowed). |
| Cipher suites | Some firmware, old and recent, negotiates only static-RSA key exchange suites or SHA-1 MAC suites, which the platform defaults leave out. | The enabled default suites, followed by the eight suites of `_LEGACY_CIPHERS`: `AES256-GCM-SHA384`, `AES256-SHA256`, `AES128-GCM-SHA256`, `AES128-SHA256`, `AES256-SHA`, `AES128-SHA`, `ECDHE-RSA-AES128-SHA`, `ECDHE-RSA-AES256-SHA`. They are appended, never substituted, so that suites newer firmware relies on stay available. The security level is unchanged. |
| Context | — | One context for the whole process, built once in memory (`functools.cache`); it loads no certificate, so building it does no blocking I/O. It is passed as `ssl=` on every request, whatever the configuration of the shared HTTP session (`async_get_clientsession(hass, verify_ssl=False)`). |

On the secure login TLS is not what protects the account: the password never
travels (only a nonce-bound digest does) and every request is encrypted and
tagged at application level. The plain-hash login is weaker: it sends a
replayable MD5 form of the password and requests in clear inside a TLS
session that nobody authenticates. See
[Downgrade protection](#downgrade-protection).

The devices examined need nothing beyond the platform defaults and these
eight suites: a C260 on firmware 1.1.3 and a D235 on firmware 1.2.1
negotiate ECDHE suites of the defaults, and the security level does not
refuse the 1 024-bit key of a certificate that is not verified. Unconfirmed:
whether any device needs more (security level 0, other suites, smaller
Diffie-Hellman groups).

## HTTP conventions

### Headers

Every request of the channel, login and session alike, carries these headers
(`_HEADERS` in `client/passthrough.py`, built on `APP_HEADERS` of
`client/const.py`):

| Header | Value | Notes |
|---|---|---|
| `requestByApp` | `true` | Some firmware insists on the headers of the vendor application. |
| `User-Agent` | `Tapo CameraClient Android` | Idem. |
| `Content-Type` | `application/json; charset=UTF-8` | |
| `Accept` | `application/json` | |
| `Accept-Encoding` | `gzip, deflate` | |
| `Host` | `<host>:<port>` | Port always explicit, also `:443`. |
| `Referer` | `https://<host>:<port>` | The login URL, never the session URL. Devices also accept it without the default port. |
| `Seq` | `dec(seq)` | Encrypted session requests only; see [Seq header](#seq-header). |
| `Tapo_tag` | 64 upper-case hexadecimal characters | Encrypted session requests only; see [Tapo_tag header](#tapo_tag-header). The underscore is part of the name. |

The probe of `client/probe.py` (`_async_probe_camera`) sends a smaller set:
`requestByApp`, `User-Agent`, `Accept: application/json`, `Referer`, and the
`Content-Type: application/json` and `Host` the HTTP helper writes.

Every request of this channel, login requests and probes included, carries
`Connection: close` and goes out on a connection of its own, which the
integration closes once the answer is read, whatever the answer announces:
camera hubs close the connection after each answer while they announce
`Connection: keep-alive` (see
[Concurrency and connection reuse](#concurrency-and-connection-reuse)).

### Bodies

- Bodies are JSON text in UTF-8. Every body the integration writes is compact
  (separators `,` and `:`, no white space), members in insertion order
  (`encode_json` in `client/http.py`).
- Login bodies: white space and member order do not matter to the device.
- Encrypted request bodies: the **exact bytes sent** matter, because the
  request tag is computed over them. The integration computes the tag over the
  bytes it hands to the HTTP helper, which sends them untouched.
- Answers are JSON. Their HTTP status does not say whether they succeeded:
  the body does (see [HTTP statuses](#http-statuses)).
- An answer that is not valid JSON, or not a JSON object, raises
  `TapoKasaResponseError` (`decode_json`). An answer larger than 4 MiB is
  refused the same way (`_MAX_BODY`).

### Cookies and redirects

No cookie takes part in this channel. The integration clears the cookie store
of the shared HTTP session for the host before each request, so that no cookie
left by other users of that session is sent (`async_post`). Redirects are not followed
(`allow_redirects=False`); no device sends any.

### Time limit

One limit covers a whole exchange (connection, TLS handshake, request and
complete answer): `DEFAULT_TIMEOUT` = 10 s (`client/const.py`), enforced with
`asyncio.timeout` around the exchange (`async_post`). A device that does not
answer in time raises `TapoKasaTimeoutError`; a connection that cannot be
opened or breaks raises `TapoKasaConnectionError`. Implemented.

### HTTP statuses

| Phase | Status | Device meaning | Integration |
|---|---|---|---|
| Login | 200 | Usual status of every login reply, refusals included. | The status is not looked at; the body decides (`_async_exchange`). |
| Login | 401 | Some plain-hash firmware answers rejected credentials with 401 and `result.data.code` `-40411`. | Body decides: `-40411` raises `TapoKasaAuthError`. |
| Login | 500 | Some secure-login firmware answers the challenge with 500. | Body decides. |
| Session request | 200 | Normal answer, or a clear refusal such as `{"error_code":-40401}`. | Body decides. |
| Session request | 401 | The session expired. | Session forgotten, `TapoKasaRetryableError` (`_LOST_STATUSES`). |
| Session request | 500 | The session was displaced by a newer login (another client, or this one) or the tag does not match; the body may be encrypted with keys the client no longer has, for example `{"error_code":-1,"msg":"Check tapo tag failed"}`. | Session forgotten, `TapoKasaRetryableError`. |
| Any | Other | — | Body decides; a body that is not a JSON object raises `TapoKasaResponseError`. |

## Account the device expects

| Account | What it is | Use on this channel |
|---|---|---|
| Local administrator, name `admin` | The device binds its administrator to the TP-Link account it is registered to in the Tapo app. The password of `admin` is the **password of that TP-Link (cloud) account**; the e-mail address of the account is not the login name. | The only account whose session controls the device: the login reply names it `user_group: "root"`. |
| TP-Link account e-mail address | Name of the cloud account. | Not accepted as login name by secure-login firmware: the first login request is answered under an outer `-40401`, with `result.data.code` `-40411` and `encrypt_type: ["1","2"]` (C200 hardware 3.0, firmware 1.3.15) or with `result.data.code` `-60502` and no `encrypt_type` (H200, H500). Neither code tells the login generation of the firmware. Unconfirmed: a D235 on firmware 1.2.2 accepted the e-mail address and refused `admin`; a first login request with each name would confirm it. |
| Camera account | A local account created in the Tapo app, under the settings of the device, *Advanced settings > Camera account*. It serves RTSP and ONVIF (see [Media](media.md), [Events](events.md)). | Not the account of this channel: a secure-login device (C200 on firmware 1.3.9) grants it a session with `user_group` `third_account`, on which every request is refused with `error_code` `-1` and the message `Check tapo tag failed`, at the top of the answer and in each element of `result.responses`. |
| Factory account | A device that is not bound to any TP-Link account accepts `admin` with the password `TPL075526460603` on login generation 3 and `admin` on older generations. Hash forms: `HEX(MD5("TPL075526460603"))` = `A47A311F06A938E1A3D057A2F9D56A1C`, `HEX(SHA256("TPL075526460603"))` = `8A18A1FB002968D780C4ABBF8C5D7CEF07AD2834D3B76D41A40E7DAEA0DA4B62`. Unconfirmed: firmware range. | Only before the device is set up in the Tapo app. |

Integration:

- The config flow asks only the password of the TP-Link account for a device
  of the camera dialect (step `cloud_password`, schema `_LOGIN_SCHEMAS`) and
  logs in under the fixed name `admin` (`_ADMIN` in `config_flow.py`); a
  device of the SMART dialect asks the e-mail address and the password (step
  `account`). The name and the password are stored in the entry
  (`CONF_USERNAME`, `CONF_PASSWORD`) and given to the transport as
  `TapoKasaCredentials`. Implemented.
- The camera account is asked by a separate step (`stream`,
  `CONF_STREAM_USERNAME`, `CONF_STREAM_PASSWORD`) for streams and ONVIF only;
  it never reaches this channel. Implemented.
- A session granted to an account whose `user_group` is not `root` is refused
  with `TapoKasaAuthError` (`_granted`, `_ADMIN_GROUP`). A reply without
  `user_group` counts as `root`. Implemented.
- The account name is never changed automatically (no fallback from an e-mail
  address to `admin`), and factory passwords are never tried. Not implemented
  on purpose: a device that is not bound to an account is not supported.

### Third-party compatibility in the Tapo app

The Tapo app has a switch named *Third-Party Compatibility*, under *Me >
Third-Party Services > Third-Party Compatibility* (*Me > Tapo Lab* on older
app versions). With it on, devices keep offering the local logins that other
clients than the vendor application use: on cameras, the challenge-and-digest
login of this channel. With it off, recent firmware only offers the SPAKE2+
login and answers the first request of this channel's login with
`{"error_code":-40211}` (missing necessary parameters). On plugs and hubs the
same switch keeps the KLAP or AES scheme available next to TPAP
(`tpap_preferred: false` in discovery; see [TPAP](tpap.md)).

`-40211` has two other causes: a first request without `cnonce`, and
firmware that only accepts SPAKE2+ whatever the switch. The switch can also
be left unapplied on one device: of two identical C121 cameras on firmware
1.9.4 under the same account, one answers the challenge (`-40413`) and the
other `-40211`, which a restart does not change; turning the switch off and
on in the Tapo app while the camera is online makes it answer the challenge
at once. Unconfirmed: that the device missed the switch because it was
offline when the switch was turned on.

Unconfirmed: Mercusys cameras (MC510, MC210) speak the protocol of this
channel, but their app has no such switch: `device_confirm` never matches the
password of the account, and a few attempts bring the 1800 s suspension (see
[Lockout](#lockout)). A login on such a camera would confirm it.

A C121 on firmware 1.9.4 that answered `-40211` offers the
challenge-and-digest login immediately once the switch is applied.
Unconfirmed: whether every firmware that answers `-40211` does so, and
whether the switch changes anything for the SPAKE2+ login itself.

Integration: a `-40211` reply to any login request raises
`TapoKasaUnsupportedError(scheme="tpap")` at once, without any other request
(`_async_exchange` in `client/passthrough.py`): firmware that refuses the
login that way only takes the SPAKE2+ login from local applications, while
its switch is off as well as when it moved to that login, and some of it
refuses the `discover` request that would offer it. The flow then logs in
once more with TPAP (`_announced_scheme`, `_async_login` in
`config_flow.py`), and a loaded entry is reloaded and identified again, the
SPAKE2+ login first (`TapoKasaCoordinator.async_handle_failure`,
`_async_connect` in `__init__.py`; see
[Identification again after a firmware update](discovery.md#identification-again-after-a-firmware-update)).
The SPAKE2+ login tells whether the switch turns the client away: a camera
that refuses `pake_register` itself with `-40211` or `-40209` raises
`TapoKasaCompatibilityError`, and a camera that takes the register and
refuses every proof, as a C230 on firmware 1.9.1 does while its switch is
off, is reported as refused credentials (see
[TPAP](tpap.md#third-party-compatibility)). On `TapoKasaCompatibilityError`
the flow shows the `third_party_compatibility` error, which names the
switch, and a loaded entry gets the `third_party_compatibility` repair
issue at once, its setup being tried again after 30 s at the earliest
(`_COMPATIBILITY_RETRY`), then at the growing pace of Home Assistant. The
identification of a device without UDP takes the SPAKE2+ login after a
`-40211` the same way (`_async_probe_camera` in `client/probe.py`). The
first request of the integration always carries a `cnonce`
(`_async_login` in `client/passthrough.py`, `_async_probe_camera` in
`client/probe.py`). The switch is also named in the description of the
`cloud_password` and `reauth_confirm` steps and in the `invalid_auth` error
of the config flow (`strings.json`). Implemented.

A camera whose firmware has no SPAKE2+ login answers the `discover` request
like the older secure login, without any offer (a C460 on firmware 1.2.2:
see [The discover sub-method on port 443](#the-discover-sub-method-on-port-443));
such a camera answers the first request with its challenge, not `-40211`,
so the integration only sends it `discover` when it identifies the device
for the SPAKE2+ login.

## Login at a glance

Every login starts with the same request. The first reply tells which of the
two logins the firmware speaks, and the integration decides from it alone: a
login never takes more than two requests, which matters because the device
counts login requests and suspends logins after too many
(see [Lockout](#lockout)).

Secure login (login generation 3, `encrypt_type` `"3"`):

| Step | Direction | Body |
|---|---|---|
| 1 | Client → device, login URL | `{"method":"login","params":{"cnonce":C,"encrypt_type":"3","username":"admin"}}` |
| 2 | Device → client | `{"error_code":-40413,"result":{"data":{"code":-40413,"encrypt_type":["3"],"key":"…","nonce":N,"device_confirm":K‖N‖C}}}` |
| 3 | Client, no traffic | Checks `device_confirm` against the SHA-256 form, then the MD5 form of the password. No match: the password is wrong and nothing else is sent. |
| 4 | Client → device, login URL | `{"method":"login","params":{"cnonce":C,"encrypt_type":"3","username":"admin","digest_passwd":G}}` |
| 5 | Device → client | `{"error_code":0,"result":{"stok":S,"user_group":"root","start_seq":Q}}` |
| 6 | Client → device, session URL | `{"method":"securePassthrough","params":{"request":B64(AES(inner))}}` with headers `Seq` and `Tapo_tag` |

Plain-hash login (older firmware, login generations 1 and 2):

| Step | Direction | Body |
|---|---|---|
| 1 | Client → device, login URL | Same as above. |
| 2 | Device → client | `{"error_code":-40401,"result":{"data":{"code":-40401,"time":9,"max_time":10,"sec_left":0,"encrypt_type":["1","2"],"key":"…","nonce":"…"}}}` |
| 3 | Client → device, login URL | `{"method":"login","params":{"hashed":true,"password":HMD5,"username":"admin"}}` |
| 4 | Device → client | `{"error_code":0,"result":{"stok":S,"user_group":"root"}}` |
| 5 | Client → device, session URL | The request itself, in clear, without `Seq` or `Tapo_tag` |

The integration logs in lazily: the first request of a session triggers the
login, and so does the first request after the session was forgotten
(`TapoKasaPassthroughTransport.async_send`, `_async_login`). Implemented.

## First login request

```json
{"method":"login","params":{"cnonce":"0123456789ABCDEF","encrypt_type":"3","username":"admin"}}
```

| Member | JSON type | Value |
|---|---|---|
| `method` | string | `login` (`METHOD_LOGIN`). |
| `params.cnonce` | string | Client nonce `C`: 8 bytes from a cryptographically secure source, written as 16 upper-case hexadecimal characters. A fresh nonce for every login. |
| `params.encrypt_type` | string | `"3"`: the client asks for the secure login. It is a JSON string, not a number. |
| `params.username` | string | Account name, `admin` for the administrator (see [Account the device expects](#account-the-device-expects)). |

The body is posted to the login URL. It carries no password and no hash of it.

Integration: `_async_login` in `client/passthrough.py` builds the members in
that order (`token_hex(_NONCE_BYTES).upper()`, `_SECURE_LOGIN`), and
`_async_login_step` in `client/transport.py` wraps them as
`{"method":"login","params":…}` and posts them. Implemented.

### Replies to the first request

Member names and nesting are exact. `result.data.key` (Base64 text) and the
mixed-case `nonce` of the replies that list generations 1 and 2 are not used by
any step of the login.

| Case | Reply | Meaning |
|---|---|---|
| (a) Challenge | `{"error_code":-40413,"result":{"data":{"code":<int>,"encrypt_type":["3"],"key":"<base64>","nonce":"<N>","device_confirm":"<D>"}}}` | Secure login offered. `N` is the device nonce (16 upper-case hexadecimal characters on the devices examined; treated as opaque text). `result.data.code` is `-40413` or `-40401` depending on the firmware and carries no meaning. `time` and `max_time` may be present. |
| (b) Name refused by a secure-login device | `{"error_code":-40401,"result":{"data":{"code":-40411,"encrypt_type":["1","2"],"key":"<base64>","nonce":"<text>"}}}` (C200 hardware 3.0, firmware 1.3.15) or `{"error_code":-40401,"result":{"data":{"code":-60502}}}` (H200, H500) | The account name is not accepted for the secure login, for example an e-mail address given instead of `admin`, which gets the challenge (a). Although the first form lists generations 1 and 2, the device does not grant a plain-hash login. Unconfirmed: a C200 hardware 1.0 on firmware 1.3.17 answers `-60502` with `encrypt_type: ["1","2"]`, `key` and `nonce`. |
| (c) Plain-hash firmware | `{"error_code":-40401,"result":{"data":{"code":-40401,"time":9,"max_time":10,"sec_left":0,"encrypt_type":["1","2"],"key":"<base64>","nonce":"<text>"}}}` | The firmware expects the plain-hash login. |
| (d) Plain-hash firmware, name refused | Same as (c) with `result.data.code` `-40411` and without the counters; some firmware sends it with HTTP status 401. | The account name (or the credentials) is refused. As the first form of (b) shows, `-40411` does not tell the login generation of the firmware. |
| (e) Logins suspended | `{"error_code":-40401,"data":{"code":-40404,"sec_left":1685}}` | Too many failed logins. Note the `data` object at the **root** of the reply, not under `result`. `sec_left` is the number of seconds left. The SPAKE2+ login of a C120 or a C121 on firmware 1.9.4 answers `{"error_code":-40404,"result":{"sec_left":166}}` instead, with the code at the top and `sec_left` under `result` (see [Lockout](#lockout)). Unconfirmed: that the first request of this login answers in that form on some firmware. |
| (f) Login scheme withdrawn | `{"error_code":-40211}` | Missing necessary parameters. Three causes: the firmware only offers the SPAKE2+ login (see [TPAP](tpap.md)); Third-Party Compatibility is off, or was not applied to this device (see [Third-party compatibility](#third-party-compatibility-in-the-tapo-app)); the request carried no `cnonce`. |

Members of `result.data` (JSON types): `code` integer, `encrypt_type` array of
strings, `key` string, `nonce` string, `device_confirm` string, `time`
integer, `max_time` integer, `sec_left` integer (seconds).

### How the integration classifies the first reply

The checks run in this order (`_async_login_step` in `client/transport.py`,
then `_verdict`, `_async_login` and `_failure` in `client/passthrough.py`):

1. **Lockout.** A reply that is not a success and announces seconds left
   (`sec_left` greater than 0 in `error_info`, root `data`, `result` or
   `result.data`, the largest value counting, capped at 86 400 s by
   `_MAX_LOCKOUT`) or carries code `-40404` anywhere raises
   `TapoKasaLockoutError(seconds=…)`, 0 when no duration is told, and the
   suspension is remembered (see [Lockout](#lockout)). Case (e).
2. **Scheme withdrawn or client turned away.** Top-level `error_code`
   `-40211` raises `TapoKasaUnsupportedError(scheme="tpap")` without any
   other request (`_async_exchange`): the device is driven over SPAKE2+
   from then on, and that login tells whether the switch turns the client
   away. Case (f).
3. **Name refused.** Any code of the reply (detail codes first, then the top
   code; `login_codes`) in `USERNAME_CODES` (`-40411`, `-60502`) raises
   `TapoKasaAuthError` with that code. Cases (b) and (d), whatever the HTTP
   status.
4. **Challenge.** Top-level `-40413` with `result.data.nonce` and
   `result.data.device_confirm` both strings: secure login. Case (a).
5. **Plain-hash invitation.** Top-level `-40401`, the login generation known
   of the device lower than 3 (or unknown), and `"3"` not an element of
   `result.data.encrypt_type`: plain-hash login. Case (c). See
   [Downgrade protection](#downgrade-protection).
6. **Anything else** (`_failure`): no integer `error_code`, or `0` without a
   session, raises `TapoKasaResponseError`; `-40401`, `-40413` and the codes
   of `AUTH_CODES` raise `TapoKasaAuthError`; another code of
   `RETRYABLE_CODES` raises `TapoKasaRetryableError`; any other code raises
   `TapoKasaDeviceError`.

Implemented.

## Secure login

### Password hash forms

The device holds one of two hash forms of the password and does not say which:

```
H256 = HEX(SHA256(P))      64 characters
HMD5 = HEX(MD5(P))         32 characters
```

The form is found by trying both against the challenge, never assumed.
Unconfirmed: whether the form follows the login generation (`H256` on
generation 3, `HMD5` below it), which the devices examined suggest.

### Device confirmation

With `C` the client nonce of the first request and `N` the device nonce of the
challenge:

```
K              = HEX(SHA256(C ‖ H ‖ N))
device_confirm = K ‖ N ‖ C
```

With 16-character nonces `device_confirm` is 96 characters long. Comparison is
exact text equality (case matters).

- A match proves that the device knows the hash of the password and fixes the
  form `H` of the session.
- No match with either form means a wrong password (or another account): the
  digest is not sent, so no second request is spent on a wrong password.

Integration: `_async_secure_login` computes `K` for `H256` then `HMD5`
(`_HASH_FORMS`) and raises `TapoKasaAuthError` (code 0) when neither matches.
Implemented.

### Digest login request

```json
{"method":"login","params":{"cnonce":"<C>","encrypt_type":"3","username":"admin","digest_passwd":"<G>"}}
```

```
G = HEX(SHA256(H ‖ C ‖ N)) ‖ C ‖ N
```

Mind the order: `H`, `C`, `N` inside the hash with `C`, `N` appended, whereas
the confirmation uses `C`, `H`, `N` inside with `N`, `C` appended. `C` and the
account name are those of the first request. The digest is sent right after the
challenge. The device has a code for an expired nonce (`-40409`), so a
challenge does not stay valid indefinitely; Unconfirmed: how long it stays
valid.

Integration: the digest request repeats the members of the first request and
adds `digest_passwd` (`account | {"digest_passwd": …}`). Implemented.

### Replies to the digest login

| Case | Reply | Integration |
|---|---|---|
| Success | `{"error_code":0,"result":{"stok":"<S>","user_group":"root","start_seq":<Q>}}` | Session opened. Some firmware leaves `error_code` out of a success: a `result` object without code counts as a success (`login_result`). |
| Digest rejected | `{"error_code":-40413,"result":{"data":{"code":-40401,"encrypt_type":["3"],"key":"<base64>","nonce":"<text>","device_confirm":""}}}` | `TapoKasaAuthError` (`_failure`). Only reached if the device rejects a digest whose confirmation matched. |
| Logins suspended | Shape (e) above | `TapoKasaLockoutError`. |
| Other code | — | As step 6 of the classification. |

Members of a successful `result`:

| Member | JSON type | Meaning | Integration (`_granted`, `_async_secure_login`) |
|---|---|---|---|
| `stok` | string | Session token, opaque (see [Session token](#session-token-expiry-and-renewal)). | Required, non-empty; otherwise the reply is a failure. |
| `user_group` | string | `root` for the administrator. | Any other value raises `TapoKasaAuthError` (the session would not control the device). Missing counts as `root`. |
| `start_seq` | integer | Number of the first encrypted request; arbitrary (100 on several devices). | Required; otherwise `TapoKasaResponseError`. |

### Key and IV derivation

```
K   = HEX(SHA256(C ‖ H ‖ N))                 (the text of the confirmation)
lsk = SHA256("lsk" ‖ C ‖ N ‖ K)[0:16]        AES-128 key, 16 bytes
ivb = SHA256("ivb" ‖ C ‖ N ‖ K)[0:16]        CBC initialisation vector, 16 bytes
T   = HEX(SHA256(H ‖ C))                     key of the request tags
```

`"lsk"` and `"ivb"` are literal three-letter ASCII prefixes. The 16 bytes are
the first half of the **binary** digest, not of its hexadecimal text. After a
successful digest login the client holds `stok`, the counter (`start_seq`),
`lsk`, `ivb` and `T`.

Integration: `_async_secure_login` (`_KEY_LABEL`, `_VECTOR_LABEL`,
`_KEY_BYTES`) builds a `_Cipher` with `key`, `vector`, `tag_key` and
`numbers = itertools.count(start_seq)`; none of them appears in the
representation of the object. Implemented.

## Plain-hash login

```json
{"method":"login","params":{"hashed":true,"password":"<HMD5>","username":"admin"}}
```

| Member | JSON type | Value |
|---|---|---|
| `params.hashed` | boolean | `true`. |
| `params.password` | string | `HEX(MD5(P))`, 32 upper-case hexadecimal characters. |
| `params.username` | string | Account name, `admin`. |

Success:

```json
{"error_code":0,"result":{"stok":"<S>","user_group":"root"}}
```

There is no `start_seq`, no key and no tag: the session is
[unencrypted](#unencrypted-sessions). A rejected password is answered with the
shape of reply (c) or (d), possibly with HTTP status 401.

The MD5 form travels as it is: anyone who sees it can replay it, and the TLS
session around it authenticates nobody. That is why the integration only sends
it under the conditions below.

Integration: `_async_login` sends the request, `_granted` checks the reply
(non-empty `stok`, `user_group` `root`), and `_opened` records the session
without cipher. Implemented.

### Downgrade protection

A device that once offered the secure login could be impersonated by a host
that answers with the plain-hash invitation to collect a replayable hash. The
integration therefore sends the plain-hash login only when **all** of these
hold:

- the top-level code of the first reply is `-40401`;
- the login generation known of the device
  (`TapoKasaConnection.login_version`, stored in the config entry) is lower
  than 3, or unknown;
- `"3"` is not an element of `result.data.encrypt_type` of that reply.

Otherwise the reply is a failure (`TapoKasaAuthError` for `-40401`). The known
generation never goes down on its own: when a device is identified again
(after a `TapoKasaUnsupportedError` with a scheme or a
`TapoKasaCompatibilityError`), `renewed_connection` in `coordinator.py`
keeps the higher of the stored generation and the generation found, and
refuses parameters that would move a device known on TPAP back to this
channel, a weaker scheme. Implemented.

## Login generations and password forms

| `encrypt_type` element | Login | Password form the device works with | Status in the integration |
|---|---|---|---|
| `"1"`, `"2"` | Plain-hash login | `HEX(MD5(P))` sent as `password` | Implemented (with [downgrade protection](#downgrade-protection)). Unconfirmed: what tells generation 1 from 2; both are listed together on the devices examined. |
| `"3"` | Secure login of this document | `H256` or `HMD5`, proven by `device_confirm` | Implemented. |
| `"4"` | SPAKE2+ login (TPAP) | MD5 lower-case hexadecimal or SHA-256 upper-case hexadecimal of `P`, optionally transformed by `extra_crypt` (`password_shadow`: SHA-1 for `passwd_id` 2, SHA-256-crypt with `passwd_prefix` and `passwd_rounds` for `passwd_id` 5) | See [TPAP](tpap.md). |

The camera services beside this channel use the same password with their own
forms: the media service on port 8800 takes the upper-case SHA-256 or MD5
hexadecimal form in an HTTP digest exchange (see [Media](media.md)), RTSP and
ONVIF take the camera account in clear inside their own authentication
schemes.

Integration: the passthrough and TPAP transports expose the upper-case form
accepted at the last successful login as `media_hash`
(`TapoKasaTransport.media_hash`; MD5 after a plain-hash login, the matching
form after a secure login, the upper-case SHA-256 form after a TPAP login).
The value survives a forgotten session. Partially implemented: nothing reads
it yet; the media service (`client/media.py`) tries both upper-case forms on
its own.

## Encrypted request channel

### Cipher

AES-128 in CBC mode, key `lsk`, initialisation vector `ivb`, PKCS#7 padding
to the 16-byte block. The **same vector serves every message in both
directions**; each message is encrypted on its own, with no chaining between
messages.

Integration: `aes_cbc_encrypt` and `aes_cbc_decrypt` of `client/crypto.py`,
called by `_Cipher.seal` and `_Cipher._decrypt`. Implemented.

### Envelope

`POST` to the session URL:

```json
{"method":"securePassthrough","params":{"request":"<B64(AES-CBC(lsk, ivb, PKCS7(utf8(inner))))>"}}
```

`inner` is the JSON text of the real request, for the integration always a
`multipleRequest` of the camera dialect (see [Request dialects](requests.md)).
The envelope may be written with or without white space; the tag covers
whichever bytes are sent.

Integration: `_Cipher.seal` (`_ENVELOPE`) writes the compact form. Implemented.

### Seq header

`Seq: dec(seq)`. The first encrypted request after a login carries
`start_seq`. The counter goes up by exactly 1 for every encrypted request
**sent**, whether it succeeds, fails, times out or is refused; it is never
rolled back. A new login replaces it.

Integration: `_Cipher.sign` takes the next value of `numbers` for each body.
Implemented.

### Tapo_tag header

```
T        = HEX(SHA256(H ‖ C))
Tapo_tag = HEX(SHA256(T ‖ body ‖ dec(seq)))
```

- `H` is the hash form of the session (64 or 32 upper-case hexadecimal
  characters), `C` the client nonce of the login.
- `body` is the **exact text of the HTTP body**, the envelope as serialised
  and sent, and `seq` the value of the `Seq` header of the same request.
- The result is 64 upper-case hexadecimal characters.

Because the counter and the tag belong to one request, the requests of a
session must be sent one at a time, in the order of their numbers. A request
with a wrong tag is answered HTTP 500, possibly with
`{"error_code":-1,"msg":"Check tapo tag failed"}` encrypted inside.

Integration: `_Cipher.sign` computes the tag over the body bytes that
`async_post` then sends untouched; `TapoKasaPassthroughTransport` holds its
lock (`_lock`) around login, numbering, sending and decoding. Implemented.

### Reply decoding

Normal reply:

```json
{"result":{"response":"<B64>"},"error_code":0}
```

1. HTTP status 401 or 500: the session is lost (see
   [Session token, expiry and renewal](#session-token-expiry-and-renewal)).
   The device answers 401, an expired session, before it opens the request;
   500, a session displaced by a newer login, may follow a request it ran.
2. A top-level `error_code` of `SESSION_CODES` (`9999`, `1112`, `1002`,
   `-40401`, `-40413`, `-1`, `-40421`, `-2402`): the session is lost. In an
   encrypted session, the code takes the place of the encrypted answer, so
   the device ran nothing of the request; in a session without encryption
   the code at the top is the answer of the request itself, and only
   `-40401` (session expired) tells that much.
3. `result.response` present and a string: Base64-decode it, decrypt it with
   `lsk` and `ivb`, remove the PKCS#7 padding, decode UTF-8, parse JSON. That
   object is the answer to `inner`. Some firmware puts the clear JSON answer
   in `result.response` without encrypting it: a text that does not decrypt
   but parses as a JSON object is taken as the answer.
4. No `result.response`: the reply itself is the answer, in clear. Cameras
   answer some requests this way, and plain refusals such as
   `{"error_code":-40210}` take this path.
5. A `result.response` that neither decrypts nor parses means keys the device
   no longer shares: the session is lost.

Integration: `async_send` and `_Cipher.open` in `client/passthrough.py`.
A lost session is forgotten (`reset`) and reported with the code (0 for a
status or an unreadable answer) and the method of the request: as
`TapoKasaSessionLostError` for HTTP 401, a code of `SESSION_CODES` in an
encrypted session and `-40401` in a session without encryption, and as
`TapoKasaRetryableError` for HTTP 500, an answer the keys cannot read and
the other codes of a session without encryption. The request layer then
logs in again and repeats a read once; it sends a write again once, on the
new session, only after `TapoKasaSessionLostError` (see
[Retries](requests.md#retries)). The answer is
otherwise returned untouched: its `error_code` and the codes of the batch
elements are the business of the request layer. Implemented.

## Unencrypted sessions

After a plain-hash login, requests are the JSON of the request itself,
`POST`ed to the session URL with the headers of [Headers](#headers) only (no
`Seq`, no `Tapo_tag`, no envelope). The reply is the answer. Statuses 401 and
500 and the codes of `SESSION_CODES` mean a lost session as on an encrypted
session.

Integration: `async_send` with `_Channel.cipher` `None`. Implemented.

## Session token, expiry and renewal

- The token `stok` is opaque text inserted into the session URL. Its lifetime
  is not announced and not documented; no timer applies to it.
- Expiry and loss are detected from the answers only:
  - HTTP status 401 on a session request (expired session);
  - HTTP status 500 on a session request (session displaced by a newer login,
    or a tag the device rejects);
  - a top-level `error_code` of `SESSION_CODES` in the outer reply: `-40401`
    (invalid `stok`), `-40413`, `-1` (for example a failed tag check),
    `-40421`, `-2402`, `9999`, `1112`, `1002`;
  - an encrypted answer that neither decrypts nor parses.
- **A login replaces the previous session of the device.** Two clients that
  log in to the same device in turn displace each other's sessions: each sees
  HTTP 500 or `-40401` and logs in again. Every component that talks to a
  device must therefore share one session with it, including the cameras
  paired with a hub, which are reached through the session of the hub (see
  [Request dialects](requests.md)).
- Closing a session sends nothing to the device: there is no logout request
  in use.

Integration:

- One transport, hence one session, per device; the transport of a hub serves
  the cameras paired with it (`client/device.py`). Implemented.
- On a lost session the transport forgets it (`reset`) and raises
  `TapoKasaRetryableError`. The request layer (`TapoKasaProtocol._async_attempts`
  in `client/protocol.py`) waits `RETRY_PAUSE` (1 s), which lets the device
  drop the old session, and repeats a read once on a new session
  (`DEFAULT_RETRIES` = 1), unless a session opened to repeat an earlier
  query has not served one yet; the next request logs in again. A write is
  repeated once, on a new session, only when the device turned it down for
  its session before running it (`TapoKasaSessionLostError`, see
  [Reply decoding](#reply-decoding)), since otherwise the device may have
  run it. A read that ran out of
  time is handled the same way, except a read relayed to a paired device,
  whose hub was only waiting for it: it fails on the session it used, which
  is kept. A broken connection is retried once for a read, after
  `CONNECTION_PAUSE` (0.25 s), on the same session with the next `Seq`. A
  connection the camera refused to open is opened again after 1, 2 and 4 s,
  for a read and a write alike, once the camera answered on the connection
  and while the time limit of the query allows it. A
  request refused with `-40109` (the same request less than a second after
  it) is sent once more after 1 s, read or write. Any other failure forgets
  the session and ends the query. Implemented.
- `_async_warn_shared_device` in `__init__.py` logs a warning at setup when
  another config entry of Home Assistant with its own client manages the same
  host or MAC address, since the two would keep displacing each other's
  sessions. Implemented.
- `async_close` forgets the session without traffic. Implemented.

## Lockout

The device counts login requests and suspends logins after too many failures.
On some cameras every login request counts, including the first request of a
login that never sends a digest.

| Members | Location | Meaning |
|---|---|---|
| `time`, `max_time` | `result.data` | Attempt counter and its maximum: `time` counts the attempts left, going down with failed logins (values seen: 10 of 10 on a first contact, 9 after a failure, then 4, 2 and 0 before the logins are suspended). |
| `sec_left` | `result.data` | Seconds of suspension left, 0 when logins are not suspended. |
| `code` `-40404`, `sec_left` | Root `data` | Logins suspended, seconds left. Values seen: 1685 and 1799, that is about half an hour. |

While suspended, the device answers every login request with reply (e),
whatever the credentials. Unconfirmed: the number of failures that triggers
the suspension, whether requests sent during a suspension prolong it, and
whether the counter resets after a successful login.

A C460 on firmware 1.2.2 lowers `time` (shown with `max_time` 10) with every
login-phase request, the `discover` sub-method and a first request without
password included, and at zero suspends logins for 1800 seconds. A client
that sends several requests per login attempt can thus suspend the camera
during its own setup. Unconfirmed: that only a successful login resets the
counter, and that the camera does not recover within 10 minutes.

The suspension can come with the code at the top of the reply and
`sec_left` under `result`: the TPAP step `pake_register` of a C120 and a C121
on firmware 1.9.4 answers `{"error_code":-40404,"result":{"sec_left":166}}`
while the camera is locked (see [TPAP](tpap.md#lockout)). A client that looks
for `sec_left` under `data` or `error_info` only takes such a reply for an
unknown error. Unconfirmed: that the login of this channel answers in that
form on some firmware.

Integration (`_async_login_step`, `_seconds_left` in `client/transport.py`):

- A reply that is not a success and announces seconds left in any of
  `error_info`, root `data`, `result` or `result.data`, or carries `-40404`
  anywhere, raises `TapoKasaLockoutError` with the largest announced value
  (capped at 86 400 s, `_MAX_LOCKOUT`). The suspension is remembered for
  the device, by the origin its logins are posted to, for every transport
  and identification that share the HTTP session of the client, the
  configuration flow included, until the announced end, or for
  `LOCKOUT_DELAY` (1800 s) when the device told no duration, which the log
  tells once at warning level; a reply that carries only the code raises
  the lockout with those 1800 seconds, or with the seconds left of a
  suspension already remembered, which it leaves as it is. Until then no login
  request is sent at all, and the same error is raised with the seconds
  left (see
  [Transports](transports.md#login-guard-and-suspended-logins)).
  `-40404` at the top of the answer to a request of a session is
  remembered the same way. Implemented.
- The identification of a camera sends its first login request the same
  way (`_async_probe_camera` in `client/probe.py`): a camera whose logins
  are suspended raises `TapoKasaLockoutError` during the identification,
  without any request while the suspension is known, instead of being
  identified. Implemented.
- `TapoKasaLockoutError` derives from `TapoKasaAuthError` but does not call
  for new credentials (`credentials_refused` in `coordinator.py`): the
  coordinator raises `UpdateFailed` and the setup raises
  `ConfigEntryNotReady`, both with translation key `login_suspended`
  (placeholder `minutes`) and `retry_after` set to the announced seconds, or
  `LOCKOUT_DELAY` (1800 s, `custom_components/tapo_kasa/client/const.py`)
  when the device gave none (`lockout_delay`).
  An entity action raises `HomeAssistantError` with the same key. The config
  flow shows the form error `account_locked` with the minutes (30 when the
  device told no duration); a form sent again while the suspension is known
  sends no login and shows the minutes left, and a login goes out once the
  suspension ended. Implemented.
- The request layer never repeats a query after an authentication failure,
  and the transport lets no other login out once the credentials were
  refused, whichever device, relay or poller of the entry asks (see
  [Transports](transports.md#login-guard-and-suspended-logins)): one
  refused password costs one login request (or two on plain-hash
  firmware), and the coordinator starts a reauthentication flow instead of
  trying again every 30 s. A new login goes out only from the transport of
  a reloaded entry. Implemented.

## Login error codes

| Code | Where | Meaning | Integration reaction |
|---|---|---|---|
| `-40413` | Top level, first reply | Challenge of the secure login (with `result.data.nonce` and `device_confirm`). | Secure login. |
| `-40413` | Top level, digest reply or reply without challenge | Digest or nonce refused. | `TapoKasaAuthError`: translation key `invalid_auth`, reauthentication. |
| `-40401` | Top level, first reply | Invitation to the plain-hash login (generations 1 and 2 listed). | Plain-hash login when allowed by [downgrade protection](#downgrade-protection), else `TapoKasaAuthError`. |
| `-40401` | Top level, session request | Invalid `stok`: session expired. | Session forgotten, `TapoKasaSessionLostError`, new login; the request is sent again once, a write included. |
| `-40404` | Root `data.code`, `result.data.code`, or top level with `result.sec_left` | Logins suspended; `sec_left` seconds left. | `TapoKasaLockoutError`, no login sent until the end (1800 s when no `sec_left` is told). |
| `-40411` | `result.data.code` under a top-level `-40401` (HTTP 200 or 401) | Account name or credentials refused: a name other than `admin` on secure-login firmware (C200 hardware 3.0, firmware 1.3.15, with `encrypt_type` `["1","2"]`), or refused credentials on plain-hash firmware. | `TapoKasaAuthError`. |
| `-60502` | `result.data.code` under a top-level `-40401`, without `encrypt_type` | Account name not accepted for the secure login (an e-mail address given instead of `admin`; H200, H500). | `TapoKasaAuthError`. |
| `-40211` | Top level | Missing necessary parameters: the firmware only takes the SPAKE2+ login from local applications, Third-Party Compatibility is off or was not applied to the device, or the request carried no `cnonce`. | `TapoKasaUnsupportedError(scheme="tpap")` without any other request: the config flow logs in again with TPAP, a loaded entry is reloaded and its device identified again for the SPAKE2+ login, which tells whether the switch turns the client away (see [TPAP](tpap.md#third-party-compatibility)). |
| `-40209` | Top level | Login refused ("invalid login credentials"); also how some SPAKE2+ firmware refuses the discover request. | `TapoKasaDeviceError` during a login: translation key `method_refused`. Answered to the `discover` request that follows a `-40211` during the identification, it is read as an absence of offer: the camera takes the SPAKE2+ login with the usual settings. |
| `-40405` | Detail code | Device in factory state (not set up). | `TapoKasaDeviceError`. Not handled specifically. |
| `-40406` | Detail code | Out of limit. | `TapoKasaDeviceError`. Not handled specifically. |
| `-40407` | Detail code | Other error. | `TapoKasaDeviceError`. Not handled specifically. |
| `-40408` | Detail code | System blocked. | `TapoKasaDeviceError`. Not handled specifically. |
| `-40409` | Detail code | Nonce expired. | `TapoKasaDeviceError`. Not handled specifically (a new login would clear it). |
| `-40412` | Top level | HomeKit login failed. | `TapoKasaAuthError` (`AUTH_CODES`). |
| `-40414` | Detail code | Login needs the local password. | `TapoKasaDeviceError`. Not handled specifically. |
| `-60506` | Detail code | Old password of the local account. | `TapoKasaDeviceError`. Not handled specifically. |
| `-90000`, `-90001` | Detail code | No password set on the device. | `TapoKasaDeviceError`. Not handled specifically. |
| `-1501`, `1111`, `1100`, `1003`, `-1005` | Top level | Credentials refused (codes shared with the other transports). | `TapoKasaAuthError`. |
| `9999`, `1112`, `1002`, `-1`, `-40421`, `-1001`, `-40210` | Top level | Transient or session failure. | `TapoKasaRetryableError` during a login; see [Reply decoding](#reply-decoding) and [Request dialects](requests.md#retries) for session requests. |

How the reactions reach the user: in the config flow (`_error` in
`config_flow.py`) a lockout shows the form error `account_locked`, a
`TapoKasaAuthError` `invalid_auth`, a `TapoKasaCompatibilityError`
`third_party_compatibility`, a `TapoKasaUnsupportedError` naming a scheme
that the second attempt with that scheme does not clear `login_scheme`,
another `TapoKasaUnsupportedError` `unsupported_device`, anything else
`cannot_connect`. On a loaded entry the coordinator and the entity actions
use the translation keys of `error_translation` in `coordinator.py`:
`login_suspended`, `invalid_auth` (and a reauthentication flow),
`method_refused` with the method `login` and the code, `cannot_connect`,
`invalid_response`, `third_party_compatibility`, `unsupported_device`; the
setup raises the repair issues `device_locked`, `third_party_compatibility`
and `login_scheme` (see
[discovery.md](discovery.md#identification-again-after-a-firmware-update)).

The detail codes `-40405` to `-40409`, `-40414`, `-60506`, `-90000` and
`-90001` are known product codes whose replies were not examined. Unconfirmed:
where they sit in the reply (top level or `result.data.code`) and what the
top-level code of such a reply is; the integration reads every detail code
before the top-level code, so their classification above holds wherever they
sit, except that a top-level `-40401` or `-40413` beside them makes the reply
an authentication failure.

## The discover sub-method on port 443

```json
{"method":"login","params":{"sub_method":"discover"}}
```

posted to the login URL without credentials. Replies:

| Reply | Meaning |
|---|---|
| `{"error_code":-40413,"result":{"data":{"code":-40401,"encrypt_type":["3"],"time":10,"max_time":10}}}` | The secure login of this document is offered. This reply belongs to the login phase and counts towards the lockout. |
| `{"error_code":0,"result":{"tpap":{"pake":[2],…}}}` | The SPAKE2+ login is offered (see [TPAP](tpap.md)). |
| `{"error_code":-40209}` | Discover refused; seen on a C510W with firmware 1.3.4, which answers the first request of this channel's login with `-40211` and still takes the SPAKE2+ login on port 443: the refusal does not mean that the camera turns the client away. |

Integration: the passthrough transport never sends it: a `-40211` reply
moves the device to the SPAKE2+ login at once. The TPAP transport sends it
once before its first login (see [TPAP](tpap.md)). The probe of
`client/probe.py` sends it after a `-40211` reply to the first request of
the login (`_async_probe_camera`), for the settings the camera offers, the
usual settings of the cameras being taken when it offers none or refuses
it, and `async_probe_spake` sends it alone when a known camera refuses its
stored login, with the usual settings taken when the camera refuses it with
an error code (see
[How the integration chooses this channel](#how-the-integration-chooses-this-channel)).
A camera without the SPAKE2+ login answers it with the first reply of the
table (a C460 on firmware 1.2.2), and the request counts towards its
lockout.

## Concurrency and connection reuse

- One request at a time per device. The transport holds `_lock` around
  login, numbering, sending and decoding; the request layer passes each
  query, with its retries, through the priority gate of the device, which
  lets one query through at a time, writes first (see
  [Priority gate](requests.md#priority-gate)), and the cameras paired with a
  hub share the protocol object, hence the gate, of the hub. Implemented.
- No connection serves two requests: every request of this channel, login
  requests, TPAP frames of cameras and camera hubs and the probes included,
  carries `Connection: close` and goes out on a connection of its own, which
  the integration closes once the answer is read, even when the answer
  announces `Connection: keep-alive` (`async_post` with `pooled=False` in
  `client/http.py`, `TapoKasaTransport._pooled`). A session is bound to its
  token, not to a connection, so a new connection needs no new login. The
  SMART dialect, which cameras do not speak, keeps its connections.
  Implemented.
- Devices do not all keep a connection open. A camera hub (H200, hardware
  1.0, firmware 1.7.5) answers with `Connection: keep-alive` and closes the
  connection after each answer anyway: a request written on that pooled
  connection, even a fraction of a millisecond after the previous answer,
  fails as a broken connection, and a new connection for each request
  avoids the failure (see [Transports](transports.md#connections)). A C220
  (hardware 2.0, firmware 1.3.1) polled every few seconds resets its
  connection after 36 to 99 s and then refuses every new TCP connection for
  8 to 9 s; a request in that window never reaches the camera. Unconfirmed:
  whether the age of the connection or the pace of the requests causes that
  reset. In the integration, a broken connection is a
  `TapoKasaConnectionError`: a read is sent once more after 0.25 s, a write
  is raised. A refused connection is a `TapoKasaRefusedError`: once the
  camera answered on the connection, the request, read or write, is sent
  again after 1 s, 2 s and 4 s in turn, as long as each pause ends within
  the time limit of the query, which covers the window of the C220 (see
  [Session token, expiry and renewal](#session-token-expiry-and-renewal)).
- Each exchange is limited to 10 s (`DEFAULT_TIMEOUT`); the integration sends
  no request faster than the previous one completes, and adds no pacing
  between requests. Implemented.

## Logging and redaction

- Login bodies, session URLs and request bodies hold secrets: the password
  hash or digest, the nonces, the token, the keys derived from them. The
  integration never logs a body or a path: `async_post` in `client/http.py`
  writes one debug record per exchange with the host, the first path segment
  cut at its first `=` (so `stok`, never its value), the HTTP status and the
  duration, and drops the cause of an HTTP client error (`ClientResponseError`)
  whose text would quote the URL. Implemented.
- `_LOGGER.debug("Session opened, %s", …)` tells only whether the session is
  encrypted. Implemented.
- The texts of the client exceptions are fixed and never contain device data
  (`client/errors.py`); translation placeholders are limited to a code, a
  method name or minutes (`error_translation`). Implemented.
- The secrets held in memory (`_Cipher`, `_Channel`) are excluded from the
  representation of their objects. Diagnostics redact `stok`, `cnonce`,
  `nonce`, `key`, `password`, `username`, `token` among others (`TO_REDACT` in
  `diagnostics.py`) and report the last exception by its type name only.
  Implemented.

## Known-answer vectors

All values below were computed from the formulas of this document and checked
against the integration (`tests/test_client_passthrough.py` uses the same
inputs). Hexadecimal text in upper case is part of the protocol; lower-case
hexadecimal stands for raw bytes.

Common inputs: `C = 0123456789ABCDEF`, `N = FEDCBA9876543210`.

Compact inner request (128 bytes):

```
{"method":"multipleRequest","params":{"requests":[{"method":"getDeviceInfo","params":{"device_info":{"name":["basic_info"]}}}]}}
```

Spaced inner request (137 bytes, separators `", "` and `": "`):

```
{"method": "multipleRequest", "params": {"requests": [{"method": "getDeviceInfo", "params": {"device_info": {"name": ["basic_info"]}}}]}}
```

### Vector 1: SHA-256 form, compact envelope, seq 100

Password `Sample-Passw0rd!`, compact inner request, compact envelope.

| Value | Result |
|---|---|
| `H` = `H256` | `C23E32F763E76DD77039F5ADDC6A95A4A0EAEEE124E6681D1E5253A7008255CA` |
| `K` | `4A1A773F56D5704B86AAF6FB5C743DDFF7A33A57CA571C60E92F9819A4D43ED0` |
| `device_confirm` | `4A1A773F56D5704B86AAF6FB5C743DDFF7A33A57CA571C60E92F9819A4D43ED0FEDCBA98765432100123456789ABCDEF` |
| `digest_passwd` | `889FDAAD833C235D59BD648B27C4173ADA74F72BCDAF27B924FF115151B1459C0123456789ABCDEFFEDCBA9876543210` |
| `lsk` | `65c0401253c2753c6e1092ccd70c4e2c` |
| `ivb` | `d7cf15f0780b79244768c9a223070fd8` |
| `params.request` | `bvA+EecTc0f9dV93lt0eHxp4Yug4iBiKS5Cc04URGu4Xek3vVAkHUH/LoQ6scjSALlgUKB8Y7JAYT+JNmBGI0G2SipTrXln12AU87ACrNSm7D/acWoGPDsXzSti1ANSIl60xcO+Q2Aac+G/MxyvUvb+PhNnGXk1LTa99MNPSY0vRms9aNFau+Qyx333UhtlT` |
| `T` | `F9C0973D41BEE4BB4A33A0E82E1B3BEE0BB428B8323EE8C292EF8CAE586A2B0B` |
| `Seq` | `100` |
| `Tapo_tag` | `A20CF3E8D32678D83E6A8E778F851E578F938343743D5EAF1A402F2793EE4463` |

Body the tag covers:

```
{"method":"securePassthrough","params":{"request":"bvA+EecTc0f9dV93lt0eHxp4Yug4iBiKS5Cc04URGu4Xek3vVAkHUH/LoQ6scjSALlgUKB8Y7JAYT+JNmBGI0G2SipTrXln12AU87ACrNSm7D/acWoGPDsXzSti1ANSIl60xcO+Q2Aac+G/MxyvUvb+PhNnGXk1LTa99MNPSY0vRms9aNFau+Qyx333UhtlT"}}
```

Answer: `result.response` =

```
pCdwoIGniNnI/vubz5Nm+A3yTly93txfKunx6xM+hjdoVVXcShV4KdPbkRg6A4as9jF8803g4pDs/mz2nK3c62nTAQ+BllLMbLU9KYYsnJeGq95N6MwwmGwyi1VxCDP/U3m2d0JjTdBOXSAxytKYReOHRUWQrADjhQgbyMQTec5VxAwTV25sOB/J1yGS43je26PftOp8JGho7V5x/XJULA==
```

decrypts to

```
{"result":{"responses":[{"method":"getDeviceInfo","result":{"device_info":{"basic_info":{"device_model":"C200"}}},"error_code":0}]},"error_code":0}
```

### Vector 2: MD5 form, spaced envelope, seq 7341

Password `Sample-Passw0rd!`, compact inner request, envelope written
`{"method": "securePassthrough", "params": {"request": "…"}}`.

| Value | Result |
|---|---|
| `H` = `HMD5` | `CC88E84CDEC09B0EC8C52C958077C7AC` |
| `K` | `FBC6E66E9B5AE71215CD6C5B7E8E47397ECC467C3F804C6E45F613E2DAC8BB87` |
| `digest_passwd` | `4D0E44BDE50D2208D70C520FC70A5C5E5FB03460ACFCE55A0FF845B7ADD377160123456789ABCDEFFEDCBA9876543210` |
| `lsk` | `1c4d66c645bbc8ddac1bf7f48880b69c` |
| `ivb` | `5a9da98e529c7adfd90a0ba47037f11a` |
| `params.request` | `tnl0vVT6X6jTJeoQwVtRRG2nNx3syobmGHZcBCshvsrm7Esmd/YkyYNbKNXo55egxfNCW0LfRs/aaGEH1XVAdc9Ajyu5UmNi508mED/TUyC59Cv33lPftX3xhm2TCjdrVICssda4YrTV/EYvND9dWm+Jxl8OKJiqdosFNeRtWynt8iXZmT4AQx4oVG50XKJf` |
| `T` | `E196AAA502063330BEE73A5F3537BF86A19593AA5C3CFB97863EF739332C2EDC` |
| `Seq` | `7341` |
| `Tapo_tag` | `8D4A2FFE1E127665EE022D6F3A83DE80ED35627D4FCAC97C7DCEB600D0C8F0AE` |

### Vector 3: SHA-256 form, spaced texts, seq 100

Password `secret pw`, spaced inner request, spaced envelope.

| Value | Result |
|---|---|
| `H` = `H256` | `7320FF2D9FBC4EDA5FF8AE496978B392AED3F0B8508D3BBD9C060EC6C98389AE` |
| `K` | `1EA9660E834E63CABF658A0A13B93C7FDC702FAB7735C31F1F8C63B53E585823` |
| `digest_passwd` | `06B9E5BE18979C857CAD06AAD89711C7E3F289240A7AFFFC7D207797A3A0735B0123456789ABCDEFFEDCBA9876543210` |
| `lsk` | `3e7b675af74edf1db1a0c3c24752aae2` |
| `ivb` | `118d94ecec7d0a1c3ef8b038ed04a4e5` |
| `params.request` | `5ekbrvVMRD7nqcxQqxUyoKf+cl8sFA1oJonvlgP7bKvKpSFZKsnYN1LuCW2U51NuWLHf2JuBRBERSxztnoCIPsRF4E5QFhBpp0oEjFvqu6K9GkZpoZ/NZvrbENCC+DriPEIMWu7mevwkwaj0b4Faauc36aZB5WIDdxm98vxtvxti4LrNpLtRDkxk42AjJCdo` |
| `T` | `D11509F732CE55CDC71EF9D11E2981FA6EE7C1F41C3A373BE11BFEC1CDDD2382` |
| `Tapo_tag` | `A16367C0635388B9117C65443969B8556467BDA601ED14390ACAC5969C11163E` |

Answer body:

```
{"result": {"response": "3TCpeEwel66BAAlE8J59o8Ubh46WbvKzjY8PY4nr7FNiIWdIFF87dM9wWC29WCwFSW64pj/BTKASoNEJ261Nmq1DGSLxw3NNsUFgavcszCOALeSosmhiOxQHJMP+7fE+iSqhJ3M8u4daU5dYeSt53lc9TexUHALuhYEMwroZTyDGB9/mkkm81wjhaLwaXVIFAEoAHqKictFDLWIUgMom7extirhIa5d2nT/aZp4u9mg="}, "error_code": 0}
```

whose `result.response` decrypts to

```
{"result": {"responses": [{"method": "getDeviceInfo", "result": {"device_info": {"basic_info": {"device_type": "SMART.IPCAMERA"}}}, "error_code": 0}]}, "error_code": 0}
```

### Vector 4: MD5 form, spaced texts, seq 100

Password `secret pw`, spaced inner request, spaced envelope.

| Value | Result |
|---|---|
| `H` = `HMD5` | `7124C008CA67E047512F8120C47BB854` |
| `K` | `D322C13681C491D7F12449FF353E75417476ED50CF7960DC4A7428A07496F407` |
| `digest_passwd` | `8D36EDB544A0C0B791C6D7CBB242226DFCD9D46D49E736B0E9410F4FC5670F490123456789ABCDEFFEDCBA9876543210` |
| `lsk` | `df297410e1bf7568d821dc7d3741c679` |
| `ivb` | `3cf927fcc60bbf590fc52a58b5b37ca3` |
| `params.request` | `kfHN1P0rAyK1qbMmAgboAY6gBGw2LR43gDNwE0e0JpNIBuyBsxmxXVcDy1UutWRp57YNmXt/VTZOYmIWwT2jF1J2FN33iiowqqZnKX91wT94N7qcR2RPrbdlv3RXar0wYVR7BucWkYs6SwjOuIhST4crtg8p4f9Qg6dPzN6lHkUh0EBV1T6O2YBneY0dX5GV` |
| `T` | `2E2CE3123FBB0D81B1D03989AC7F728D1453B3C95F027E12A83600F3E40A50F3` |
| `Tapo_tag` | `E411088D185A43A682BE3F272312C2D2C2ED4EC414F371FB5BF9D4C3AD8597D8` |

Answer `result.response` =

```
c6jFtzS2mQi5VPp4W1C/MHY6N4lMbirwBVp2sP9xuwAwl6tYTHRXWzYvVgzpoAt+8JjurBNAKj+/dXvnhsSn42uq6U2QzZEC6l5zcMKwQSE2oe6mJlPQVCklFHsLJKEhmHA5QlaTNU4F+wu8cpgqg1xcj0aODhFdiCUIdMKSEgxbBDjZoTiUcIb5qkJ9Jo3/+kG21agQlAS/wjrSI2tSZtLW9C9F4+pvTPGMjRckBxg=
```

which decrypts to the same answer as vector 3.

### Hash constants

| Text | `HEX(MD5(text))` | `HEX(SHA256(text))` |
|---|---|---|
| `admin` | `21232F297A57A5A743894A0E4A801FC3` | `8C6976E5B5410415BDE908BD4DEE15DFB167A9C873FC4BB8A81F6F2AB448A918` |
| `TPL075526460603` | `A47A311F06A938E1A3D057A2F9D56A1C` | `8A18A1FB002968D780C4ABBF8C5D7CEF07AD2834D3B76D41A40E7DAEA0DA4B62` |
| (empty) | `D41D8CD98F00B204E9800998ECF8427E` | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `secret pw` | `7124C008CA67E047512F8120C47BB854` | `7320FF2D9FBC4EDA5FF8AE496978B392AED3F0B8508D3BBD9C060EC6C98389AE` |
| `Sample-Passw0rd!` | `CC88E84CDEC09B0EC8C52C958077C7AC` | `C23E32F763E76DD77039F5ADDC6A95A4A0EAEEE124E6681D1E5253A7008255CA` |

The plain-hash login of password `secret pw` therefore sends
`{"method":"login","params":{"hashed":true,"password":"7124C008CA67E047512F8120C47BB854","username":"admin"}}`.

## Implementation status

| Feature | Status | Where |
|---|---|---|
| Channel selection from discovery and HTTP probe | Implemented | `client/probe.py` (`_identify`, `_async_probe_camera`) |
| TLS without verification, extra cipher suites | Implemented | `client/http.py` (`_tls_context`, `_LEGACY_CIPHERS`) |
| Vendor application headers, explicit `Host` and `Referer` | Implemented | `client/passthrough.py` (`_HEADERS`), `client/const.py` (`APP_HEADERS`) |
| First login request and reply classification | Implemented | `client/passthrough.py` (`_async_login`, `_verdict`, `_failure`) |
| Secure login with local check of `device_confirm`, both hash forms | Implemented | `_async_secure_login`, `_HASH_FORMS` |
| Refusal of sessions whose `user_group` is not `root` | Implemented | `_granted`, `_ADMIN_GROUP` |
| Plain-hash login | Implemented | `_async_login` |
| Downgrade protection | Implemented | `_async_login`, `renewed_connection` in `coordinator.py` |
| Key and IV derivation, AES-128-CBC envelope | Implemented | `_Cipher`, `client/crypto.py` |
| `Seq` and `Tapo_tag` | Implemented | `_Cipher.sign` |
| Clear answers inside and outside the envelope | Implemented | `async_send`, `_Cipher.open` |
| Unencrypted session | Implemented | `async_send` |
| Lost session detection (401, 500, session codes, unreadable answer) and new login | Implemented | `async_send`, `_lost`, `TapoKasaProtocol._async_attempts` |
| Lockout reading, memory and back-off | Implemented | `client/transport.py` (`lockout_of`, `_seconds_left`, `suspend`, `suspension`), `lockout_delay` in `coordinator.py` |
| No login after refused credentials | Implemented | `TapoKasaTransport._async_logged_in`, `note_refusal` |
| `-40211` switch to TPAP, with the offered settings or the usual ones when `discover` offers none or is refused | Implemented | `_async_exchange`, `client/probe.py`, `config_flow.py` (`_announced_scheme`), `__init__.py` (`_async_connect`) |
| Third-party compatibility told by a camera that refuses the SPAKE2+ register: remedy named, logins spaced | Implemented | `TapoKasaCompatibilityError`, `third_party_compatibility` form error and repair issue, `_COMPATIBILITY_RETRY` in `__init__.py` |
| One connection per request, closed once the answer is read | Implemented | `async_post` (`pooled=False`), `TapoKasaTransport._pooled` |
| Factory credentials, account name fallback | Not implemented | On purpose: only a device bound to an account is supported. |
| Specific handling of `-40405` to `-40409`, `-40414`, `-60506`, `-90000`, `-90001` | Not implemented | Reported as a refused request. |
| Logout | Not implemented | No logout request is known to be in use. |
| Use of `media_hash` by the media service | Not implemented | The media service tries both forms itself. |

## Unconfirmed points

- Whether any firmware still needs TLS 1.0 or 1.1, or cipher suites beyond the
  eight added ones (security level 0, small Diffie-Hellman groups).
- The firmware range on which the factory password `TPL075526460603` applies.
- Whether every firmware that answers `-40211` offers the secure login again
  once *Third-Party Compatibility* is on, and whether the switch stays
  unapplied on a device that was offline when it was turned on. The
  integration takes the SPAKE2+ login after any `-40211`, so this only
  decides which login a camera ends on.
- Whether cameras other than the C460 on 1.2.2 answer the `discover` request
  like the older secure login when their firmware has no SPAKE2+ login.
- The TLS versions and suites of recent firmware other than the C260 on
  1.1.3 and the D235 on 1.2.1 (TLS 1.2 with ECDHE only, no TLS 1.3).
- The D235 1.2.2 that accepts the e-mail address, the C200 1.3.17 that
  answers `-60502` with `encrypt_type` `["1","2"]`, and the Mercusys cameras
  without the switch.
- Whether only a successful login resets the counter of a C460 on 1.2.2,
  and whether the login of this channel places `sec_left` under `result`, as
  the SPAKE2+ login of a C120 and a C121 on 1.9.4 does.
- Whether the password hash form follows the login generation.
- What tells login generation 1 from generation 2.
- How long a challenge stays valid before `-40409`.
- The failure count that triggers a suspension, whether requests during a
  suspension prolong it, and whether a success resets the counter.
- The location and the top-level code of the replies carrying `-40405` to
  `-40409`, `-40414`, `-60506`, `-90000` and `-90001`.
- The lifetime of `stok` when the session is used regularly, and whether an
  idle session expires.
- The number of sessions a device holds at once (the devices examined behave
  as if they held one per account).
