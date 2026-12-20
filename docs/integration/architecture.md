# Integration architecture

This document describes how the Tapo / Kasa integration (domain `tapo_kasa`, version 0.0.1) is built, so that a developer can fix it or extend it without reading the code first. It covers the Python package `custom_components/tapo_kasa` as a whole: the client package `custom_components/tapo_kasa/client`, which talks to the products and imports nothing from Home Assistant, the Home Assistant layer above it, and the test harness under `tests/`. It applies to every model the integration handles (Tapo cameras, doorbells, chimes, camera hubs and the cameras paired with them); the products themselves are described in the [device documents](../devices/README.md) and their protocols in the [protocol documents](../protocols/transports.md).

Everything stated here is read from the code of version 0.0.1 (`custom_components/tapo_kasa/manifest.json`). Symbols are cited by repository-relative module path and name; a module path such as `client/device.py` is relative to `custom_components/tapo_kasa/`.

## Overview

The integration is a local-polling hub integration (`"iot_class": "local_polling"`, `"integration_type": "hub"`). One config entry stands for one device reached directly over the network, the *root device*. When the root device is a camera hub, the entry also covers the cameras and doorbells paired with it, the *children*, which are reached through the hub's connection.

The code is split in two layers that never mix:

| Layer | Location | Depends on | Role |
| --- | --- | --- | --- |
| Client | `custom_components/tapo_kasa/client/` | asyncio, aiohttp, cryptography, defusedxml | Identifies a device, logs in, sends requests in the device's dialect, refreshes its readings, speaks the media port, ONVIF and the ring datagrams. Imports nothing from Home Assistant, so it can be tested alone. |
| Home Assistant | `custom_components/tapo_kasa/*.py` | Home Assistant and the client package | Config flow, coordinators, entities, events, actions, repairs, diagnostics, media source. Translates client failures into translated Home Assistant exceptions. |

The flow of control is always the same:

```text
config entry ──► async_setup_entry (__init__.py)
                    │  async_connect (client/device.py) ── transport (KLAP / passthrough / TPAP)
                    ▼
              TapoKasaDevice (root) ── children (TapoKasaDevice per paired camera)
                    │                       │
        TapoKasaCoordinator (root)   TapoKasaCoordinator (child, follows the root)
                    │  async_refresh → TapoKasaSnapshot(info, values{query.key → result})
                    ▼
   entities (one TapoKasaEntityDescription per value, bound to a TapoKasaQuery + path)
                    │  write: TapoKasaRequest → device.async_call / async_native → refresh
```

Beside the coordinators, an entry may run up to four background services: the ONVIF event manager (`events.py`), the clock synchronisation (`clock.py`), the registration with the process-wide ring listener (`rings.py`) and the media service shared by the camera, media player and media source (`TapoKasaMedia` in `coordinator.py`).

### Device kinds and what the integration supports

The client classifies every device into a `TapoKasaDeviceKind` (`client/models.py`): `camera`, `doorbell`, `hub` and `chime`. The kind decides which reads of the catalogue are sent and therefore which entities exist. The kinds come from two dialects (`TapoKasaDialect`): the *camera* dialect, spoken by cameras, doorbells and camera hubs over HTTPS, and the *smart* dialect, of which only the chime vocabulary is driven.

| Device type | Dialect | Transport (`TapoKasaEncryption`) | Kind | Status |
| --- | --- | --- | --- | --- |
| Tapo cameras (pan/tilt, fixed, battery, floodlight, dual-lens, baby monitors) | camera | `passthrough` or `tpap` | `camera` | Supported ([cameras](../devices/cameras/README.md)) |
| Tapo doorbells | camera | `passthrough` or `tpap` | `doorbell` | Supported ([doorbells](../devices/doorbells.md)) |
| Camera hubs (H200 family) and the cameras/doorbells paired with them | camera | `passthrough` or `tpap` | `hub`, children `camera` / `doorbell` | Supported ([camera hubs](../devices/camera-hubs.md)) |
| Chimes (D100C) | smart | `klap` | `chime` | Supported ([chimes](../devices/chimes.md)) |
| Smart hubs (H100, KH100) and their sensors | smart | `klap` | none: `device_kind` raises `TapoKasaUnsupportedError` | Not supported ([hubs](../devices/hubs.md), [hub children](../devices/hub-children.md)) |
| Plugs, switches, strips, bulbs and light strips | smart | `klap` or AES with RSA key exchange | none | Not supported ([plugs and switches](../devices/plugs-and-switches.md), [lighting](../devices/lighting.md)) |
| Smart locks | not driven | none | none | Not supported: refused by the probe (scheme other than KLAP) or by `device_kind` (smart-dialect family without `CHIME`) ([locks](../devices/locks.md)) |
| Infrared hubs | not driven | none | none | Not supported: same reason ([IR hubs](../devices/ir-hubs.md)) |
| First-generation Kasa devices (IOT family) | none | none | none | Not supported: a device that answers discovery with a family not starting with `SMART` is refused by the probe; the XOR protocol is never spoken |
| Robot vacuums (`SMART.TAPOROBOVAC`) | none | none | none | Not supported: listed in `_UNDRIVEN_FAMILIES` of `client/probe.py` ([robot vacuums](../devices/robot-vacuums.md)) |

The children a camera hub lists under any category other than `camera` (sensors, buttons, and so on) are ignored (`_CAMERA_CATEGORY` in `client/device.py`).

## Package layout

| Path | Role |
| --- | --- |
| `manifest.json` | Domain `tapo_kasa`, name "Tapo / Kasa", version `0.0.1`, `config_flow: true`, dependencies `ffmpeg`, `http`, `media_source`, `stream`, requirement `defusedxml>=0.7.1`, DHCP matchers (host names `c[0-9][0-9][0-9]*_*`, `d[0-9][0-9][0-9]*_*`, `tc[0-9][0-9]*_*`, `h[2-9][0-9][0-9]*_*`, and `registered_devices: true`). |
| `__init__.py` | Entry setup, unload, removal, device registration, platform list `_PLATFORMS`, action registration through `async_setup`. |
| `const.py` | Domain, entry data keys, options and their enums, action parameters, sensitivity table, polling intervals, default lockout delay. Imports only from the client package. |
| `coordinator.py` | `TapoKasaCoordinator`, `TapoKasaRuntimeData`, `TapoKasaConfigEntry`, `TapoKasaMedia` (media sessions), device registry helpers, error translation helpers. |
| `entity.py` | Base entity `TapoKasaEntity`, descriptions `TapoKasaEntityDescription` and `TapoKasaWriteEntityDescription`, `async_track_entities`, snapshot helpers shared by platforms, `async_execute`, `async_read`. |
| `binary_sensor.py`, `button.py`, `camera.py`, `event.py`, `light.py`, `media_player.py`, `number.py`, `select.py`, `sensor.py`, `siren.py`, `switch.py`, `update.py` | One entity platform each, all listed in `_PLATFORMS`. |
| `config_flow.py` | User, DHCP, reauth and reconfigure steps, options flow. |
| `events.py` | ONVIF event manager `TapoKasaEventManager`, its repair issue, `onvif_factory`. |
| `rings.py` | Registration of an entry's doorbells with the process-wide ring listener, ring dispatch signal. |
| `clock.py` | Hourly clock synchronisation through ONVIF (`time_sync` option), helper used by the clock button. |
| `services.py`, `services.yaml` | Actions `save_preset`, `delete_preset`, `set_record_plan` (entity actions of the camera platform). |
| `media_source.py` | Media source that browses the recordings of the memory cards. |
| `media_view.py` | Authenticated HTTP view that downloads, remuxes to MP4 and caches recordings and thumbnails. |
| `diagnostics.py` | Config entry diagnostics with redaction. |
| `strings.json`, `translations/*.json` | Translations: config and options flows, entity names and states, exceptions, issues, actions, selectors. `translations/en.json` is identical to `strings.json`; 27 languages are shipped. |
| `icons.json` | Icons per entity translation key (with `state` variants) and per action. |
| `quality_scale.yaml` | Status of every quality scale rule; every rule is `done` except `docs-conditions` and `docs-triggers` (exempt). |
| `brand/` | `icon.png`, `icon@2x.png`, `logo.png`, `logo@2x.png`. |
| `client/__init__.py` | Public names of the client package. Importing it imports the three transport modules, which registers them. |
| `client/const.py` | Ports, time limits, error codes and the code sets the client reacts to. |
| `client/errors.py` | Exception hierarchy rooted at `TapoKasaError`. |
| `client/models.py` | Enumerations and frozen dataclasses passed between layers (`TapoKasaConnection`, `TapoKasaDeviceInfo`, `TapoKasaQuery`, `TapoKasaRequest`, `TapoKasaSnapshot`...). |
| `client/crypto.py` | Digest and AES-128-CBC helpers. |
| `client/http.py` | `async_post`, the only place that touches the aiohttp session; JSON encoding and decoding. |
| `client/transport.py` | Abstract `TapoKasaTransport`, transport registry, `create_transport`, login lockout handling. |
| `client/klap.py` | KLAP transport (versions 1 and 2). |
| `client/passthrough.py` | Camera HTTPS control channel: digest login with `securePassthrough` envelope, or plain-hash login. |
| `client/tpap.py`, `client/spake2p.py` | TPAP transport: SPAKE2+ (P-256, RFC 9383 prover role) login and AES-128-CCM frames. |
| `client/probe.py` | Credential-free identification of a host and choice of its `TapoKasaConnection`. |
| `client/protocol.py` | Request layer `TapoKasaProtocol`: dialect rules, batches, child relay, retries, paged lists, native verbs. |
| `client/catalog.py` | Read catalogue (every `TapoKasaQuery`), write request builders, snapshot accessors. |
| `client/device.py` | Device layer: `async_connect`, `TapoKasaDevice`, `device_kind`, refresh with backoff, children of hubs. |
| `client/recordings.py` | Listing of the days and recordings of a memory card (`TapoKasaRecordings`). |
| `client/media.py` | Media session on TCP 8800 (`TapoKasaMediaSession`): snapshot, thumbnail, download, live, talk. |
| `client/mpegts.py` | MPEG-TS helpers: G.711 audio extraction, talk stream packetisation. |
| `client/stream.py` | RTSP stream paths (`TapoKasaStream`) and `rtsp_url`. |
| `client/onvif.py` | ONVIF client: device clock, pull-point events, topic table `ONVIF_TOPICS`. |
| `client/ring.py` | Process-wide UDP listener on port 20005 (`TapoKasaRingListener`). |

The protocols are documented on the wire in [discovery](../protocols/discovery.md), [transports](../protocols/transports.md), [camera channel](../protocols/camera-channel.md), [TPAP](../protocols/tpap.md), [requests](../protocols/requests.md), [media](../protocols/media.md) and [events](../protocols/events.md). This document only describes how the code is organised around them.

## Client package

### Design rules

- No Home Assistant import anywhere under `client/`. The HTTP session is always handed in (`ClientSession` parameters); the client never creates, configures or closes one.
- Every exception derives from `TapoKasaError` and renders a fixed text chosen by its class; nothing received from a device or typed by the user is ever placed in an exception text. Data a caller needs is carried in attributes (`code`, `method`, `seconds`, `scheme`).
- Nothing secret is logged: `client/http.py` logs only the host, the first path segment cut at its first `=` (camera session tokens live in the path), the HTTP status and the duration.
- All dataclasses are frozen with slots and keyword-only fields. `TapoKasaRequest` and `TapoKasaQuery` use `eq=False`, so they compare by identity and serve as dictionary keys even though they hold a parameter object.
- Device answers are read defensively: `as_object` turns anything that is not a JSON object into `{}`, `TapoKasaSnapshot.get` returns `None` as soon as a path step is missing.

### Constants and error codes

`client/const.py` holds the values shared by the client modules:

| Constant | Value | Use |
| --- | --- | --- |
| `DEFAULT_TIMEOUT` | `10.0` s | Limit of one HTTP exchange, body included. |
| `DEFAULT_RETRIES` | `3` | Attempts added to the first one by the request layer. |
| `RETRY_PAUSE` | `1.0` s | Pause before a retry on a new session. |
| `CAMERA_PORT` | `443` | HTTPS control channel of cameras, doorbells, camera hubs. |
| `KLAP_PORT`, `KLAP_HTTPS_PORT` | `80`, `4433` | KLAP over HTTP and HTTPS. |
| `ONVIF_PORT` | `2020` | ONVIF service. |
| `MEDIA_PORT` | `8800` | Media service. |
| `SECURE_GENERATION` | `3` | First camera login generation that speaks the challenge/digest login. |
| `METHOD_BATCH`, `METHOD_LOGIN` | `multipleRequest`, `login` | Batch envelope and login method. |
| `APP_HEADERS` | `requestByApp: true`, `User-Agent: Tapo CameraClient Android` | Headers some camera firmware insists on. |
| `CODE_MISSING`, `CODE_NOT_QUERIED` | `-100000`, `-100001` | Client-side codes for an answer without an integer code and for a method left unanswered. |
| `RETRYABLE_CODES` | `9999, 1112, 1002, -1001, -40401, -40413, -1, -40421, -40210` | Failures a new session can clear. |
| `UNSUPPORTED_CODES` | `-1008, -1002, -1001, -40106, -40210` | Codes a device answers for a method or parameter it lacks. |
| `SESSION_CODES` | `RETRYABLE_CODES - UNSUPPORTED_CODES` | Codes that can only mean a lost session. |
| `AUTH_CODES` | `-1501, 1111, 1100, 1003, -1005, -40412` | Refused credentials: never retried. |
| `USERNAME_CODES` | `-40411, -60502` | User name refused by the camera login. |
| Named codes | `CODE_SESSION_TIMEOUT 9999`, `CODE_SESSION_EXPIRED -40401`, `CODE_INVALID_NONCE -40413`, `CODE_MISSING_PARAMS -40211`, `CODE_COMMON_FAILED -1`, `CODE_TOKEN_INVALID -40421`, `CODE_JSON_DECODE_FAILED -1003`, `CODE_DEVICE_BLOCKED -40404`, `CODE_REPEATED_REQUEST -40109`, `CODE_DEVICE_TIMEOUT 40108`, `CODE_MOTOR_BUSY -64303` | Codes the client reacts to by name. |

The full code list with meanings is in [requests](../protocols/requests.md).

### Data model

`client/models.py` defines the values passed between layers.

| Type | Kind | Content |
| --- | --- | --- |
| `JsonObject` | type alias | `dict[str, Any]`. |
| `TapoKasaEncryption` | `StrEnum` | `passthrough`, `tpap`, `klap`. Stored in the config entry, never renamed. |
| `TapoKasaDialect` | `StrEnum` | `camera`, `smart`. Stored in the config entry. |
| `TapoKasaDeviceKind` | `StrEnum` | `camera`, `doorbell`, `hub`, `chime`. |
| `LENSED_KINDS` | `frozenset` | `{camera, doorbell}`: kinds that have image, sound, detection, recording, streams and events. |
| `TapoKasaCredentials` | dataclass | `username`, `password` (excluded from `repr`). |
| `TapoKasaConnection` | dataclass | `host`, `port`, `encryption`, `dialect`, `https`, `login_version` (`int` or `None`). `as_dict()` and `from_dict()` convert to and from the JSON stored in the entry. |
| `TapoKasaDeviceInfo` | dataclass | `device_id`, `mac` (lower case, colon separated or empty), `model`, `name`, `device_type` (family such as `SMART.IPCAMERA`), `kind`, `hw_version`, `sw_version`, `parent_id` (hub id for a child), `battery_powered`, `components` (name → negotiated version). Properties `lensed` (kind in `LENSED_KINDS`) and `streams` (lensed and not battery powered: serves RTSP and ONVIF). |
| `TapoKasaRequest` | dataclass, identity equality | `method`, `params`. |
| `TapoKasaQuery` | dataclass, identity equality | One read of the catalogue: `key`, `method`, `params`, `component`, `kinds`, `children`, `root`. |
| `TapoKasaSnapshot` | dataclass | `info` (`TapoKasaDeviceInfo`) and `values` (query key → normalised result). `get(query, *path)` walks the result. |

### Exception hierarchy

`client/errors.py`:

```text
TapoKasaError                         "Request to the device failed"
├── TapoKasaConnectionError           unreachable, refused or reset connection
│   └── TapoKasaTimeoutError          also a built-in TimeoutError
├── TapoKasaResponseError             unexpected HTTP status, undecodable answer
│   └── TapoKasaOnvifSubscriptionError (client/onvif.py) subscription no longer served
├── TapoKasaDeviceError(code, method) request refused with an error code
│   ├── TapoKasaRetryableError        lost session: a new session and another attempt may help
│   ├── TapoKasaAuthError             credentials refused
│   │   └── TapoKasaLockoutError(seconds) logins suspended by the device
│   └── TapoKasaChildOfflineError     write to a hub child the hub reports offline
└── TapoKasaUnsupportedError(scheme)  family or encryption scheme not handled
```

The Home Assistant layer maps them to translation keys in `error_translation` (`coordinator.py`), see [Error translation](#error-translation).

### HTTP helper

`async_post` in `client/http.py` is the single function that posts to a device; every transport, the probe and the ONVIF client use it. It:

- sends either raw bytes or a JSON object encoded by `encode_json` (compact separators, the exact bytes over which signatures are computed);
- uses a TLS context built once by `_tls_context`: no certificate or host name verification (devices present self-signed certificates), default ciphers plus `_LEGACY_CIPHERS` (static RSA and SHA-1 suites some firmware needs);
- bypasses the session cookie jar: it clears the jar for the host, writes the `Cookie` header itself and returns the cookies an answer sets, parsed from the raw `Set-Cookie` headers (`_cookies`);
- enforces `DEFAULT_TIMEOUT` around the whole exchange with `asyncio.timeout`, the session's own limits being switched off (`_NO_LIMITS`) because aiohttp's timeout errors quote the URL, which contains session tokens;
- refuses bodies larger than `_MAX_BODY` (4 MiB) and never follows redirects;
- maps failures: `TimeoutError` → `TapoKasaTimeoutError`, connection or `OSError`/`ValueError` → `TapoKasaConnectionError`, `ClientResponseError` → `TapoKasaResponseError` without chaining (its text quotes the URL), other `ClientError` → `TapoKasaResponseError`;
- returns a `TapoKasaHttpResponse` (`status`, `body`, `cookies`, `json()`); an HTTP status is never an error at this level.

`decode_json` raises `TapoKasaResponseError` for invalid JSON, excessive nesting or a non-object.

### Cryptographic primitives

`client/crypto.py` provides `digest`, `sha256_digest`, `md5_hex`, `sha1_hex`, `sha256_hex` (with an `upper` flag) and `aes_cbc_encrypt` / `aes_cbc_decrypt` (AES-128-CBC with PKCS#7). MD5 and SHA-1 are created with `usedforsecurity=False` because the devices impose them as identifiers. `client/spake2p.py` implements P-256 point arithmetic and the RFC 9383 prover side of SPAKE2+, plus the device-specific derivations (`shadow_credential`, `derive_verifiers`, `login_context`, `channel_keys`, `sha256_crypt`).

### Transports

`TapoKasaTransport` (`client/transport.py`) is the abstract session with one device. Its contract:

| Member | Contract |
| --- | --- |
| `async_send(request)` | Send one JSON request, open the session first when needed, return the decoded answer untouched (its `error_code` is for the caller). Only an envelope failure raises. |
| `reset()` | Forget the session without traffic; the next request logs in again. |
| `async_close()` | Forget the session for good (the HTTP session stays open). |
| `media_hash` | Upper-case password hash accepted at login, which the media service needs; `None` for KLAP and before any login. |
| `_async_login_step(params, headers)` | Shared by the camera transports: posts `{"method": "login", "params": ...}` to the HTTPS root, detects a lockout (`CODE_DEVICE_BLOCKED` among `login_codes(reply)` or a positive `sec_left`, capped at `_MAX_LOCKOUT` 86400 s), remembers its end and refuses every later login with `TapoKasaLockoutError` until it is over. |
| `_lock` | `asyncio.Lock` held by subclasses around each exchange: counters and keys only make sense in order. |

Each transport class registers itself with `@register_transport(TapoKasaEncryption.X)`; `create_transport(session, connection, credentials)` picks the class from `connection.encryption` and raises `TapoKasaUnsupportedError` for an unregistered scheme. Importing `client/__init__.py` imports the three modules and so fills the registry.

| Class | Module | Scheme | Used by | Summary |
| --- | --- | --- | --- | --- |
| `TapoKasaKlapTransport` | `client/klap.py` | `klap` | Chimes | Two-step handshake (`/app/handshake1`, `/app/handshake2`); the device's proof is checked against every candidate account (`_accounts`: configured account as typed and lower-cased, the Kasa setup password, `_BUILTIN_ACCOUNTS`) and both login versions (`_AUTH_DIGESTS`: v1 MD5/MD5, v2 SHA-1/SHA-256) without further traffic; session derived by `_KlapSession.derive` (AES-128 key, IV prefix, signature prefix, signed 32-bit counter; the session ends before the counter reaches 2^31, `_SEQUENCE_END`); requests posted to `/app/request?seq=N`, signed with SHA-256; lifetime from the `TIMEOUT` cookie minus `_RENEWAL_MARGIN` (1200 s), at most 86400 s; HTTP 403 → `TapoKasaRetryableError`. |
| `TapoKasaPassthroughTransport` | `client/passthrough.py` | `passthrough` | Cameras, doorbells, camera hubs on firmware with the digest or plain-hash login | Always HTTPS. First login request with `cnonce`, `encrypt_type: "3"`, `username`; a `-40413` challenge with `nonce` and `device_confirm` leads to `_async_secure_login` (checks the device proof against the SHA-256 then MD5 form before sending `digest_passwd`; derives key and vector with labels `lsk`/`ivb`, tag key, sequence from `start_seq`; every request is wrapped in `securePassthrough` and signed with `Seq` and `Tapo_tag` headers); a `-40401` refusal from firmware below generation 3 that does not list `"3"` leads to the plain login with the upper-case MD5 hash (no envelope). `-40211` raises `TapoKasaUnsupportedError(scheme=tpap)`. Requests go to `/stok=<token>/ds`; HTTP 401/500, a `SESSION_CODES` code or an unreadable envelope forget the session (`TapoKasaRetryableError`). A session granted to a non-`root` `user_group` is refused. |
| `TapoKasaTpapTransport` | `client/tpap.py` | `tpap` | Cameras and hubs whose firmware only accepts the SPAKE2+ login | Once per transport, `discover` tells the user name hash form (`user_hash_type` 1 → upper-case SHA-256 of `admin`, else MD5). Login is `pake_register` then `pake_share` (computation in a worker thread); the passcode form (MD5, then upper-case SHA-256 of the password) that worked is remembered, and later logins retry it twice with `_RELOGIN_PAUSE` (2 s). Frames are a 4-byte sequence number followed by AES-128-CCM ciphertext; every request travels as a `multipleRequest` batch of one; a frame that echoes the request or carries another sequence number is refused. Lifetime from `expired`, default 3600 s. `media_hash` is always the upper-case SHA-256 of the password. |

Not implemented: the legacy XOR protocol of the first Kasa generation and the AES transport with RSA key exchange over plain HTTP spoken by older smart-dialect devices. A device that announces one of them through UDP discovery is refused by the probe with `TapoKasaUnsupportedError` carrying the announced scheme in lower case (`aes` for the RSA transport); the XOR protocol itself is never sent. See [transports](../protocols/transports.md), [camera channel](../protocols/camera-channel.md) and [TPAP](../protocols/tpap.md).

### Probe and transport selection

`async_probe(session, host, port=None)` in `client/probe.py` identifies a host without any credential and returns a `TapoKasaProbe` (`connection`, `mac`, `model`, `device_type`). It is used by the config flow and by `_async_connect` in `__init__.py` when a device announces another login scheme.

1. **UDP discovery** (`_async_discover`): one datagram (`_frame`: header `>BBHHBBII`, version 2, operation 1, flags `0x11`, CRC-32 over the datagram with the seed `0x5A6B7C8D` in the checksum field, payload carrying a 2048-bit RSA public key generated once in the executor by `_payload`) is sent to the host only, never broadcast, on UDP 20002 and 20004, repeated every 0.7 s within a 2 s window. The first answer whose JSON after the 16-byte header holds a `result` object wins.
2. **Interpretation** (`_identify`): requires `device_type` (family) and `mgt_encrypt_schm`. The scheme is `mgt_encrypt_schm.encrypt_type`, else `encrypt_info.sym_schm`, else `AES` for an HTTPS device at generation 3, else `TPAP` when `tpap.pake` contains 2. A device is a camera-dialect device when its family is `SMART.IPCAMERA` or `SMART.TAPODOORBELL`, or when it announces HTTPS with an `AES`/`TPAP` scheme (this is how a camera hub differs from a sensor hub of the same `SMART.TAPOHUB` family). Families not starting with `SMART`, `SMART.TAPOROBOVAC`, and smart-dialect devices whose scheme is not `KLAP` raise `TapoKasaUnsupportedError(scheme=...)`. Encryption is `klap` for the smart dialect, `tpap` when SPAKE2+ is offered, else `passthrough`. Port: the caller's, else `tpap.port` for TPAP, else `mgt_encrypt_schm.http_port`, else 80 / 443 / 4433. For the smart dialect the login version is raised to at least 2.
3. **HTTP fallback** (`_async_probe_http`) when UDP stays silent: `_async_probe_camera` sends the first camera login request (user `admin`, no password) to HTTPS 443 and recognises `-40211` or `tpap.pake` containing 2 (TPAP), `-40413` or `-40401` (passthrough, generation read from `result.data.encrypt_type`); then `_async_probe_klap` posts 16 random bytes to `/app/handshake1` on port 80 and accepts a 48-byte 200 answer (KLAP, version left open). MAC, model and family stay `None`. A host none of them reaches raises `TapoKasaConnectionError`; a host that answers unrecognisably raises `TapoKasaUnsupportedError`.

The wire details are in [discovery](../protocols/discovery.md).

### Request layer

`TapoKasaProtocol` (`client/protocol.py`) turns method calls into requests for one connection, shared by the root device and its children. Every public operation is one logical query run under `_lock`, attempts and pauses included.

| Operation | Use |
| --- | --- |
| `async_query(requests, child_id=None, retries=3)` | Several methods; returns one outcome per request, in order: the result object, or the `TapoKasaDeviceError` the device answered for that method. Used by refreshes and the negotiation. |
| `async_call(method, params, child_id=None)` | One method; raises the error it reports. Used by every write. |
| `async_native(verb, payload, child_id=None)` | Camera-dialect `get`/`set`/`do` request (`{"method": verb, **payload}`); a `get` whose answer lacks or empties a requested module is an error (`CODE_NOT_QUERIED`). |
| `async_list(method, params, key, child_id=None)` | Paged list: asks pages with `start_index` until `sum` is reached, an empty page, a page starting elsewhere, or `_MAX_PAGES` (50). |

Dialect differences live in one `_Rules` table (`_RULES`):

| Rule | Camera dialect | Smart dialect |
| --- | --- | --- |
| `batch_size` | unlimited | 5 |
| `batch_single` (one method still in a batch) | yes | no |
| `batch_fallback` (give up batches after a decode failure or a timeout) | no | yes (`_unbatch` sets the size to 1) |
| Child relay | `multipleRequest` → `controlChild` with `childControl: {device_id, request_data}`, answer in `responses[0].result.response_data` | `control_child` with `{device_id, requestData}`, answer in `result.responseData` |
| Relay stamped with `request_time_milis` and `terminal_uuid` | no | yes (`_stamp`) |
| Paging parameter | `start_index` inside the first module of the params | `start_index` at the top of the params |

Batches (`_batches`) never contain the same method twice, so answers are paired with requests by method name, whatever order the device answers in; methods in `_UNBATCHED` (`connectAp`, `getConnectStatus`, `scanApList`) always travel alone; a method a batch leaves unanswered is sent again alone. Codes at the top of an answer are checked by `_guard`: at the top of a batch every `RETRYABLE_CODES` member means a lost session, at the top of a single method only `SESSION_CODES`, so that a method the device lacks never costs a new session; `AUTH_CODES` raise `TapoKasaAuthError`. A failure the parent reports for a relay becomes the error of every relayed method and never puts the parent session in question.

Retries (`_async_run`): a broken connection is retried at once on the same session; a timeout or a lost session resets the transport and retries after `RETRY_PAUSE`; any other failure resets the transport and ends the query. After `retries` extra attempts the last failure is raised. See [requests](../protocols/requests.md).

### Query catalogue

`client/catalog.py` declares, once, every read the client sends during a negotiation or a refresh, as a module-level `TapoKasaQuery` constant. The rest of the integration refers to reads by these constants, never by method name; the result of a read is stored in the snapshot under `query.key`.

A query declares:

| Field | Meaning |
| --- | --- |
| `key` | Unique name; the key of the result in `TapoKasaSnapshot.values`. Several queries share a wire method and differ by their parameters (`getAlertConfig` twice, `getLastAlarmInfo` twice, `getSirenStatus` and `getSirenTypeList` for camera and hub), so the key, not the method, identifies a read. |
| `method`, `params` | The wire method and its parameters. In the camera dialect the parameters select what is answered far more than the method name (for example `getLdc` with `{"image": {"name": ["switch", "common"]}}`). |
| `component` | Component the device must have negotiated (from `getAppComponentList`, or from the hub's child component list for a child). Set only where the component predicts the answer exactly; `None` sends the read anyway. |
| `kinds` | Kinds of device the read applies to; `None` for all. |
| `children` / `root` | Whether the read is sent to hub children and to devices reached directly. |

`_applies(query, info)` in `client/device.py` combines the three conditions when a `TapoKasaDevice` is built: `(query.children if info.parent_id else query.root) and (kinds is None or info.kind in kinds) and (component is None or component in info.components)`. A read that passes but that the device keeps refusing is held back and finally dropped by the device layer (see [Refresh](#refresh-plan-backoff-and-normalisation)), so an ungated read costs at most a few refusals.

Every read of the catalogue, generated from the constants of `client/catalog.py` ("Sent to" combines `root` and `children`). The reads also sent at connection are listed under [Connection and negotiation](#connection-and-negotiation); `COMPONENTS` is only sent at connection, never during a refresh, and the `CHIME_*` reads only concern the smart dialect.

| Constant | Key | Method | Params | Component | Kinds | Sent to |
| --- | --- | --- | --- | --- | --- | --- |
| `DEVICE_INFO` | `device_info` | `getDeviceInfo` | `{"device_info":{"name":["basic_info"]}}` | none | all | root and children |
| `COMPONENTS` | `components` | `getAppComponentList` | `{"app_component":{"name":"app_component_list"}}` | none | all | root and children |
| `LENSES` | `lenses` | `getAllChnInfo` | `{"system":{"table":"chn_info"}}` | none | camera, doorbell | root and children |
| `CONNECTION` | `connection` | `getConnectionType` | `{"network":{"get_connection_type":[]}}` | none | all | root only |
| `IP_ADDRESS` | `ip_address` | `getDeviceIpAddress` | `{"network":{"name":["wan"]}}` | none | all | root only |
| `TIMEZONE` | `timezone` | `getTimezone` | `{"system":{"name":["basic"]}}` | none | all | root and children |
| `CLOCK` | `clock` | `getClockStatus` | `{"system":{"name":"clock_status"}}` | none | all | root and children |
| `DST` | `dst` | `getDstRule` | `{"system":{"name":"dst"}}` | none | all | root only |
| `DIAGNOSE_MODE` | `diagnose_mode` | `getDiagnoseMode` | `{"system":{"name":"sys"}}` | none | all | root only |
| `FIRMWARE_STATUS` | `firmware_status` | `getFirmwareUpdateStatus` | `{"cloud_config":{"name":"upgrade_status"}}` | none | all | root and children |
| `FIRMWARE_LATEST` | `firmware_latest` | `getCloudConfig` | `{"cloud_config":{"name":["upgrade_info"]}}` | none | all | root and children |
| `AUTO_UPGRADE` | `auto_upgrade` | `getFirmwareAutoUpgradeConfig` | `{"auto_upgrade":{"name":["common"]}}` | none | all | root only |
| `REBOOT_SCHEDULE` | `reboot_schedule` | `getReboot` | `{"timing_reboot":{"name":["reboot"]}}` | none | all | root only |
| `LED` | `led` | `getLedStatus` | `{"led":{"name":["config"]}}` | `led` | all | root and children |
| `STORAGE` | `storage` | `getSdCardStatus` | `{"harddisk_manage":{"table":["hd_info"]}}` | none | all | root and children |
| `LENS_MASK` | `lens_mask` | `getLensMaskConfig` | `{"lens_mask":{"name":["lens_mask_info"]}}` | `lensMask` | camera, doorbell | root and children |
| `PRIVACY_ZONES` | `privacy_zones` | `getCoverConfig` | `{"cover":{"name":["cover"]}}` | none | camera, doorbell | root and children |
| `NOTIFICATIONS` | `notifications` | `getMsgPushConfig` | `{"msg_push":{"name":["chn1_msg_push_info"]}}` | none | camera, doorbell | root and children |
| `MOTION_DETECTION` | `motion_detection` | `getDetectionConfig` | `{"motion_detection":{"name":["motion_det"]}}` | `detection` | camera, doorbell | root and children |
| `PERSON_DETECTION` | `person_detection` | `getPersonDetectionConfig` | `{"people_detection":{"name":["detection"]}}` | `personDetection` | camera, doorbell | root and children |
| `VEHICLE_DETECTION` | `vehicle_detection` | `getVehicleDetectionConfig` | `{"vehicle_detection":{"name":["detection"]}}` | `vehicleDetection` | camera, doorbell | root and children |
| `PET_DETECTION` | `pet_detection` | `getPetDetectionConfig` | `{"pet_detection":{"name":["detection"]}}` | `petDetection` | camera, doorbell | root and children |
| `BABY_CRY_DETECTION` | `baby_cry_detection` | `getBCDConfig` | `{"sound_detection":{"name":["bcd"]}}` | `babyCryDetection` | camera, doorbell | root and children |
| `BARK_DETECTION` | `bark_detection` | `getBarkDetectionConfig` | `{"bark_detection":{"name":["detection"]}}` | `barkDetection` | camera, doorbell | root and children |
| `MEOW_DETECTION` | `meow_detection` | `getMeowDetectionConfig` | `{"meow_detection":{"name":["detection"]}}` | `meowDetection` | camera, doorbell | root and children |
| `GLASS_DETECTION` | `glass_detection` | `getGlassDetectionConfig` | `{"glass_detection":{"name":["detection"]}}` | `glassDetection` | camera, doorbell | root and children |
| `TAMPER_DETECTION` | `tamper_detection` | `getTamperDetectionConfig` | `{"tamper_detection":{"name":["tamper_det"]}}` | none | camera, doorbell | root and children |
| `LINE_CROSSING_DETECTION` | `line_crossing_detection` | `getLinecrossingDetectionConfig` | `{"linecrossing_detection":{"name":["detection","arming_schedule"]}}` | `linecrossingDetection` | camera, doorbell | root and children |
| `IMAGE` | `image` | `getLdc` | `{"image":{"name":["switch","common"]}}` | none | camera, doorbell | root and children |
| `LIGHT_FREQUENCY` | `light_frequency` | `getLightFrequencyInfo` | `{"image":{"name":["common"]}}` | none | camera, doorbell | root and children |
| `ROTATION` | `rotation` | `getRotationStatus` | `{"image":{"name":["switch"]}}` | none | camera, doorbell | root and children |
| `NIGHT_VISION` | `night_vision` | `getNightVisionModeConfig` | `{"image":{"name":["switch"]}}` | none | camera, doorbell | root and children |
| `NIGHT_VISION_CAPABILITY` | `night_vision_capability` | `getNightVisionCapability` | `{"image_capability":{"name":["supplement_lamp"]}}` | none | camera, doorbell | root and children |
| `WHITE_LAMP_STATUS` | `white_lamp_status` | `getWhitelampStatus` | `{"image":{"get_wtl_status":["null"]}}` | none | camera, doorbell | root and children |
| `WHITE_LAMP_CONFIG` | `white_lamp_config` | `getWhitelampConfig` | `{"image":{"name":["switch"]}}` | none | camera, doorbell | root and children |
| `WHITE_LAMP_CAPABILITY` | `white_lamp_capability` | `getWhitelampCapability` | `{"image_capability":{"name":"white_lamp"}}` | none | camera, doorbell | root and children |
| `FLOODLIGHT_STATUS` | `floodlight_status` | `getFloodlightStatus` | `{"floodlight":{"get_floodlight_status":""}}` | none | camera, doorbell | root and children |
| `FLOODLIGHT_CONFIG` | `floodlight_config` | `getFloodlightConfig` | `{"floodlight":{"name":"config"}}` | none | camera, doorbell | root and children |
| `FLOODLIGHT_CAPABILITY` | `floodlight_capability` | `getFloodlightCapability` | `{"floodlight":{"name":"capability"}}` | none | camera, doorbell | root and children |
| `NIGHT_LIGHT` | `night_light` | `getNightlightStatus` | `{"nightlight":{"get_nightlight_status":0}}` | none | camera, doorbell | root and children |
| `ALARM_CONFIG` | `alarm_config` | `getAlarmConfig` | `{"msg_alarm":{}}` | none | camera, doorbell | root and children |
| `ALERT_CONFIG` | `alert_config` | `getAlertConfig` | `{"msg_alarm":{"name":["chn1_msg_alarm_info","capability"],"table":["usr_def_audio"]}}` | none | camera, doorbell | root and children |
| `ALERT_CONFIG_BASIC` | `alert_config_basic` | `getAlertConfig` | `{"msg_alarm":{"name":["chn1_msg_alarm_info"],"table":["usr_def_audio"]}}` | none | camera, doorbell | root and children |
| `ALARM_INFO` | `alarm_info` | `getLastAlarmInfo` | `{"msg_alarm":{"name":["chn1_msg_alarm_info"]}}` | none | camera, doorbell | root only |
| `LAST_ALARM` | `last_alarm` | `getLastAlarmInfo` | `{"system":{"name":["last_alarm_info"]}}` | `detection` | camera, doorbell | root and children |
| `ALERT_TYPES` | `alert_types` | `getAlertTypeList` | `{"msg_alarm":{"name":"alert_type"}}` | none | camera, doorbell | root and children |
| `ALERT_EVENT_TYPES` | `alert_event_types` | `getAlertEventType` | `{"msg_alarm":{"table":"msg_alarm_type"}}` | none | camera, doorbell | root and children |
| `SIREN_STATUS` | `siren_status` | `getSirenStatus` | `{"msg_alarm":{}}` | none | camera, doorbell | root and children |
| `SIREN_TYPES` | `siren_types` | `getSirenTypeList` | `{"msg_alarm":{}}` | none | camera, doorbell | root and children |
| `HUB_SIREN_STATUS` | `hub_siren_status` | `getSirenStatus` | `{"siren":{}}` | `siren` | hub | root and children |
| `HUB_SIREN_CONFIG` | `hub_siren_config` | `getSirenConfig` | `{"siren":{}}` | `siren` | hub | root and children |
| `HUB_SIREN_TYPES` | `hub_siren_types` | `getSirenTypeList` | `{"siren":{}}` | `siren` | hub | root and children |
| `AUDIO` | `audio` | `getAudioConfig` | `{"audio_config":{"name":["speaker","microphone","record_audio"]}}` | none | camera, doorbell | root and children |
| `VIDEO_QUALITIES` | `video_qualities` | `getVideoQualities` | `{"video":{"name":["main"]}}` | none | camera, doorbell | root and children |
| `VIDEO_CAPABILITY` | `video_capability` | `getVideoCapability` | `{"video_capability":{"name":["main","minor"]}}` | none | camera, doorbell | root and children |
| `RECORD_PLAN` | `record_plan` | `getRecordPlan` | `{"record_plan":{"name":["chn1_channel"]}}` | none | camera, doorbell | root and children |
| `PRESETS` | `presets` | `getPresetConfig` | `{"preset":{"name":["preset"]}}` | `ptz` | camera, doorbell | root and children |
| `TARGET_TRACK` | `target_track` | `getTargetTrackConfig` | `{"target_track":{"name":["target_track_info"]}}` | `targetTrack` | camera, doorbell | root and children |
| `SMART_TRACK` | `smart_track` | `getSmartTrackConfig` | `{"smart_track":{"name":"smart_track_info"}}` | none | camera, doorbell | root and children |
| `PATROL` | `patrol` | `getPatrolAction` | `{"patrol":{"get_patrol_action":{}}}` | none | camera, doorbell | root and children |
| `MUSIC_CONFIG` | `music_config` | `getMusicConfig` | `{"music":{"get_music_config":0}}` | none | camera, doorbell | root and children |
| `MUSIC_LIST` | `music_list` | `getMusicList` | `{"music":{"get_music_list":0}}` | none | camera, doorbell | root and children |
| `QUICK_RESPONSES` | `quick_responses` | `getQuickRespList` | `{"quick_response":{}}` | none | camera, doorbell | root and children |
| `LENS_LINKAGE` | `lens_linkage` | `getDualCamLinkage` | `{"dual_cam_linkage":{"name":"linkage_state"}}` | none | camera, doorbell | root and children |
| `LINKAGE_TARGETS` | `linkage_targets` | `readLinkageTargetSetting` | `{"dual_cam_linkage":{"read_linkage_target_setting":{}}}` | none | camera, doorbell | root and children |
| `LINKAGE_CAPABILITY` | `linkage_capability` | `getLinkageTargetCapability` | `{"dual_cam_linkage":{"name":"linkage_target_capability"}}` | none | camera, doorbell | root and children |
| `CHILD_DEVICES` | `child_devices` | `getChildDeviceList` | `{"childControl":{"start_index":0}}` | `childControl` | hub | root only |
| `CHILD_COMPONENTS` | `child_components` | `getChildDeviceComponentList` | `{"childControl":{"start_index":0}}` | `childControl` | hub | root only |
| `CHIME_INFO` | `chime_info` | `get_device_info` | `none` | none | chime | root and children |
| `CHIME_PAIRS` | `chime_pairs` | `get_pair_list` | `none` | none | chime | root and children |
| `CHIME_ALARM_TYPES` | `chime_alarm_types` | `get_support_alarm_type_list` | `none` | none | chime | root and children |
| `CHIME_TIME` | `chime_time` | `get_device_time` | `none` | none | chime | root and children |
| `CHIME_LATEST_FW` | `chime_latest_fw` | `get_latest_fw` | `none` | none | chime | root and children |
| `CHIME_FW_DOWNLOAD` | `chime_fw_download` | `get_fw_download_state` | `none` | none | chime | root and children |
| `CHIME_ALARMS` | `chime_alarms` | `get_chime_alarm_configure` | `none` | none | chime | root and children |

The refresh tuples are `CAMERA_QUERIES` (every camera-dialect read above except `COMPONENTS`, in the order listed) and `CHIME_QUERIES` (the seven `CHIME_*` reads). `LENS_QUERIES` names the reads a multi-lens camera answers once per lens when the lenses are listed in the parameters: `MOTION_DETECTION`, `PERSON_DETECTION`, `VEHICLE_DETECTION`, `PET_DETECTION`, `TAMPER_DETECTION`, `LINE_CROSSING_DETECTION`, `IMAGE`, `LIGHT_FREQUENCY`, `NIGHT_VISION`, `WHITE_LAMP_CONFIG`.

The module also holds:

| Symbol | Role |
| --- | --- |
| `ALARM_SECTION` | `("msg_alarm", "chn1_msg_alarm_info")`, path of the alarm section of current cameras. |
| `ALARM_SOURCES` | The four places of the alarm settings by precedence: `ALARM_CONFIG` (flat), `ALERT_CONFIG`, `ALERT_CONFIG_BASIC`, `ALARM_INFO` (each with the path of the settings inside it). Used by the select, number and siren platforms. |
| `MAIN_LENS` | `1`: lens whose settings stand for a multi-lens camera. |
| `LENS_SUFFIX`, `LENS_KEY` | `_chn` and `chn_id`: per-lens section suffix and lens list member. |
| `CHILD_LIST_KEY` | `child_device_list`. |
| `STOP_PATROL` | `TapoKasaRequest` `cruiseStop` with `{"motor": {"cruise_stop": {}}}`. |
| `on_off(enabled)` | `"on"` / `"off"`. |
| `nest(*path, value=)` | Builds `{"a": {"b": {"c": value}}}`, the shape of nearly every camera write. |
| `write_request(method, *path, value=)` | `TapoKasaRequest` with `nest` parameters. |
| `lens_params(module, section, values, lens)`, `section_params(...)` | Per-lens write form `{module: {"chn_id": [lens], "<section>_chn": {"<lens>": values}}}`, or the plain section without a lens. |
| `child_ids(snapshot)` | Identifiers of the cameras a hub lists, `None` when the list was not read (never mistaken for an empty hub). |

### Device layer

`client/device.py` turns a connection into device objects.

#### Connection and negotiation

`async_connect(session, connection, credentials, retries=3)`:

1. builds the transport with `create_transport` and a `TapoKasaProtocol` for the dialect;
2. sends the negotiation of the dialect as one query (`_NEGOTIATIONS`): camera dialect `DEVICE_INFO`, `COMPONENTS`, `LENSES`, `CHILD_DEVICES`, `CHILD_COMPONENTS`; smart dialect `CHIME_INFO`, `CHIME_PAIRS`. A refusal of a read in `_REQUIRED` (`DEVICE_INFO`, `COMPONENTS`, `CHIME_INFO`) fails the connection; the others are optional;
3. builds the `TapoKasaDeviceInfo` with `_info` from `device_info.basic_info` (camera) or the top-level answer (chime), the components from `components.app_component.app_component_list` (`_components` keeps entries with a string `name` and an integer `version`), the lenses from `_lenses`, and for a chime the paired doorbell MAC addresses (`_paired`);
4. for a hub, reads the whole child lists (`_async_child_lists`, paging with `async_list` when `sum` exceeds the first page), keeps the children of category `camera` that also appear in the component list (`_camera_children`), and creates one child `TapoKasaDevice` per camera, sharing the hub's protocol, with `parent_id` set to the hub's `device_id` and its own components.

The first request of the negotiation opens the session, so `retries=0` presents the credentials exactly once (the config flow relies on this).

`device_kind(device_type, dialect)` decides the kind: in the smart dialect only a family containing `CHIME` is accepted (anything else raises `TapoKasaUnsupportedError` with no scheme); in the camera dialect a family ending with `HUB` is a hub, one containing `DOORBELL` a doorbell, anything else a camera. `_info` also sets `battery_powered` when the device has the `battery` component, reports `battery_percent`, or reports `power` equal to `BATTERY`; it decodes a Base64 `nickname` (chimes) with `decode_text`, and keeps the identifier, kind and parent of a known device across refreshes.

#### Refresh plan, backoff and normalisation

`TapoKasaDevice.__init__` selects the refresh plan once: the vocabulary of the dialect (`_VOCABULARIES`: `CAMERA_QUERIES` with identity `DEVICE_INFO` at `device_info.basic_info`, or `CHIME_QUERIES` with identity `CHIME_INFO` at the top) filtered by `_applies`. The resulting plan per kind is:

| Kind | Reads sent at each refresh (before backoff) |
| --- | --- |
| `camera`, `doorbell` reached directly | Every `CAMERA_QUERIES` read whose kinds include lensed devices or all kinds, minus those gated by a component the device lacks; the hub-only reads (`HUB_SIREN_*`, `CHILD_*`) are excluded. |
| `camera`, `doorbell` paired with a hub | The same, minus the reads with `children=False`: `CONNECTION`, `IP_ADDRESS`, `DST`, `DIAGNOSE_MODE`, `AUTO_UPGRADE`, `REBOOT_SCHEDULE`, `ALARM_INFO`. Relayed by the hub in one query. |
| `hub` | The all-kinds reads (`DEVICE_INFO`, `CONNECTION`, `IP_ADDRESS`, `TIMEZONE`, `CLOCK`, `DST`, `DIAGNOSE_MODE`, `FIRMWARE_STATUS`, `FIRMWARE_LATEST`, `AUTO_UPGRADE`, `REBOOT_SCHEDULE`, `LED` if the `led` component is present, `STORAGE`), the hub siren reads when the `siren` component is present, and `CHILD_DEVICES` / `CHILD_COMPONENTS` when `childControl` is present. |
| `chime` | `CHIME_INFO`, `CHIME_PAIRS`, `CHIME_ALARM_TYPES`, `CHIME_TIME`, `CHIME_LATEST_FW`, `CHIME_FW_DOWNLOAD`, and `CHIME_ALARMS` once per paired doorbell. |

`async_refresh()`:

- builds one request per read not held back, with the parameters given by `_variants`: `CHIME_ALARMS` takes `{"mac": <mac>}` once per paired doorbell (none without a doorbell); a `LENS_QUERIES` read on a camera with two or more lenses gets `"chn_id": [<all lenses>]` added to each module of its parameters;
- sends them in one `async_query`, relayed by the hub for a child (`child_id`);
- stores each answered read under its key after `_normalise`, which drops every member whose name starts with `.` and collapses a per-lens section `<name>_chn: {"1": {...}, "2": {...}}` to `<name>: {...}` of lens `MAIN_LENS` (or the only lens answered);
- files each `CHIME_ALARMS` answer under the MAC address it belongs to (`_alarm_owner`), so `values["chime_alarms"]` maps MAC address → settings;
- raises the error of the identity read when it is refused; any other refused read is simply absent from the snapshot;
- counts consecutive refusals per read (`_record`): a refused read is held back for `_BACKOFF × failures` seconds (30 s, 60 s, ...) and removed from the plan after `_MAX_FAILURES` (10) refusals in a row; an answer clears the count;
- for a hub, reads the whole child lists again, stores the complete list under `child_devices.child_device_list`, sets `online` on each child from its `online` member (absent counts as online, a child missing from the list as offline), and drops `child_components` from the snapshot;
- returns `TapoKasaSnapshot(info, values)` with the identity rebuilt from the answer.

The set of children of a hub is fixed when the hub is connected; a change of the listed cameras is detected by the coordinator, which reloads the entry.

#### Writes

| Method | Behaviour |
| --- | --- |
| `async_call(method, params)` | Runs one method through `TapoKasaProtocol.async_call` (relayed for a child) and returns its result. |
| `async_native(verb, payload)` | Runs a `get`/`set`/`do` request. |
| Offline child guard | A request whose method does not start with `get` raises `TapoKasaChildOfflineError` without traffic while the hub reports the child offline (`online is False`). |
| Motor busy | A motor method (`_MOTOR_METHODS`: `motorMove`, `motorMoveToPreset`, `relativeMove`, `cruiseMove`, `manualCalibrate`, or a native `do` with a `motor` module) refused with `-64303` is retried once after `STOP_PATROL`. |
| `async_close()` | Closes the protocol of a device reached directly; a no-op for a child. |

### Recordings listing

`TapoKasaRecordings(device, time_zone)` in `client/recordings.py` lists what the memory card holds, through the device layer (so a child is relayed by its hub):

- `async_user_id(refresh=False)`: playback client identifier from `getUserID` (`{"system": {"get_user_id": "null"}}`), read once and kept, asked twice when all identifiers are in use (`-71101`);
- `async_days(first, last)` / `async_month_days(month)`: `searchDateWithVideo` with `playback.search_year_utility` (`channel: [0]`, dates as `YYYYMMDD`);
- `async_recordings(day)`: `searchVideoOfDay` with `search_video_utility` (`channel: 0`, `date`) for a device reached directly, `searchVideoWithUTC` with `search_video_with_utc` (`start_time`, `end_time` of the day in the device time zone) for a hub child; windows of 1000 indexes (`start_index`/`end_index`), at most 20 pages; codes `-71103`/`-71105` renew the identifier once; `-71105` on a later window or after renewal means the end of the list.

Each entry becomes a `TapoKasaRecording(start, end, video_type)` with datetimes in the device time zone; `span` gives back the Unix times the media session needs. A day search also selects the day for the media session, which sends nothing of a day not searched last. A result without a `playback` module raises `TapoKasaUnsupportedError`.

### Media session

`TapoKasaMediaSession(host, password, port=8800, child_id=None)` in `client/media.py` is an async context manager owning at most one TCP connection to the media port. Login is an HTTP digest on `POST /stream` with user `admin` and, as secret, the upper-case SHA-256 hash of the TP-Link account password when the challenge announces `encrypt_type="3"`, else (or after a refusal, on a new connection) the upper-case MD5 hash. The acceptance carries a key exchange from which the AES-128-CBC key and vector of the payloads derive. A hub child is reached at the hub's host with `?deviceId=...&playerId=...&type=<sdvod|video>` and an `X-Client-UUID` header.

| Operation | Request | Used by the integration |
| --- | --- | --- |
| `async_snapshot(user_id=)` | `download`, media type 3 (live JPEG) | Yes: stills of `camera.py` (`_async_media_still`). |
| `async_thumbnail(start, user_id=)` | `download`, media type 2 | Yes: thumbnails served by `media_view.py`. |
| `async_download(start, end, user_id=)` | `download`, media type 0, yields decrypted MPEG-TS | Yes: recordings remuxed by `media_view.py`. |
| `async_live(hd=True)` | `preview`, yields decrypted MPEG-TS | No: live video is played over RTSP. |
| `async_talk(frames)` | `talk` with `mode: "aec"`, sends 8 kHz A-law in MPEG-TS packets (40 ms frames, 0.2 s lead) | Yes: speaker of `media_player.py`. |

Operations are serialised by a lock; a connection is kept for the next operation of the same kind and replaced for another kind; leaving the context closes it. Busy codes `-52405`, `-52407`, `-52417`, `-52435` mark a device serving other streams. `client/mpegts.py` provides `TapoKasaAudioExtractor` (follows PAT/PMT and reassembles G.711 A-law/mu-law PES of private stream types, used by `media_view.py`), `talk_header` and `talk_packets` (speaker stream on PIDs `0x1000`/`0x100`, stream type `0x90`). The wire protocol is in [media](../protocols/media.md).

### Video streams

`client/stream.py` is the only place that knows RTSP paths: `TapoKasaStream.HD` (`stream1`), `SD` (`stream2`), `SECOND_HD` (`stream6`), `SECOND_SD` (`stream7`) on port `RTSP_PORT` 554. `rtsp_url(host, account, stream)` percent-encodes the camera account and brackets an IPv6 host. Addresses are built on demand and never logged. RTSP is served only by a mains powered camera or doorbell (`TapoKasaDeviceInfo.streams`) that has a camera account.

### ONVIF client

`TapoKasaOnvifClient(session, host, credentials, port=2020)` in `client/onvif.py` speaks the part of ONVIF the integration needs, with hand-written SOAP 1.2 envelopes posted through `async_post` and answers parsed by `defusedxml`:

| Method | ONVIF operation | Used by |
| --- | --- | --- |
| `async_get_time()` | `GetSystemDateAndTime` (unauthenticated first, then with a token) | Clock offset of every token; `clock.py`. |
| `async_set_time(now)` | `SetSystemDateAndTime` (UTC, time zone and DST flag left as they are) | `clock.py`, clock button. |
| `async_subscribe(lifetime=600)` | `GetCapabilities` / `GetServices` to find the event service, then `CreatePullPointSubscription` | `events.py`. |
| `async_pull(...)` | `PullMessages` (60 s, up to 100 messages) | `events.py`. |
| `async_renew(lifetime=600)` | `Renew` | `events.py`. |
| `async_unsubscribe()` | `Unsubscribe` | `events.py`. |

Every request but the first clock reading carries a WS-Security UsernameToken with a password digest dated by the device clock (offset kept in `offset`). Addresses announced by the device keep only their path and query (`rebase_address`), so credentials never leave for another host. Each data item of a notification becomes a `TapoKasaOnvifEvent` (`topic`, `key`, `name`, `value`, `state`, `operation`, `time`, `source`); `key` is a `TapoKasaOnvifDetection` (`motion`, `person`, `vehicle`, `pet`, `line_crossing`, `intrusion`, `tamper`, `package_delivery`, `package_pickup`) looked up in `ONVIF_TOPICS` by normalised topic and data item name (`*` matches any item). A pull or renewal fault raises `TapoKasaOnvifSubscriptionError` and forgets the subscription; refused credentials raise `TapoKasaAuthError`. See [events](../protocols/events.md).

### Ring listener

`TapoKasaRingListener` in `client/ring.py` is the single UDP socket bound to `0.0.0.0:20005` for the whole process. `async_register(host, callback)` resolves a host name once to its IPv4 addresses, opens the socket on the first registration and returns an unregister function; the socket closes with the last registration or `async_stop()`. A datagram is dispatched only to the callbacks of its source address, each in its own event loop turn; its payload is never read. Datagrams from one address less than `RING_DEBOUNCE` (2 s) apart count as one ring. Failure to resolve or bind raises `TapoKasaConnectionError`.

## Home Assistant layer

The Home Assistant layer turns a `TapoKasaDevice` into a config entry, devices of the device registry and entities. It never builds a request by hand for a read: every value an entity shows comes from a snapshot the coordinator publishes, and every write goes through one helper of `entity.py`.

### Constants

`const.py` imports nothing from Home Assistant (only port constants of the client package), so any module can import it without loading Home Assistant.

| Constant | Value | Role |
| --- | --- | --- |
| `DOMAIN` | `tapo_kasa` | Integration domain. |
| `MANUFACTURER` | `TP-Link` | Manufacturer of every registered device. |
| `CONF_CONNECTION` | `connection` | Entry data key of the serialised `TapoKasaConnection` (port, encryption, dialect, HTTPS flag, login version), stored without the host. |
| `AUTOMATIC_PORTS` | `{443, 80, 4433}` | Ports the probe finds by itself; a stored port in this set is not passed back to the probe, so the probe searches again. |
| `CONF_STREAM_USERNAME`, `CONF_STREAM_PASSWORD` | `stream_username`, `stream_password` | Optional camera account (RTSP and ONVIF). |
| `CONF_RTSP_TRANSPORT`, `TapoKasaRtspTransport` | `tcp`, `udp`, `udp_multicast`, `http`; default `tcp` | Option: RTSP transport handed to the stream component. |
| `CONF_TIME_SYNC`, `DEFAULT_TIME_SYNC` | `time_sync`, `False` | Option: keep the device clock on Home Assistant time over ONVIF. |
| `TapoKasaParameter` | `move_step`, `ring_tone`, `ring_volume`, `ring_duration` | Parameters kept by parameter entities for the actions of other entities. |
| `TapoKasaSensitivity`, `SENSITIVITY_NUMBERS` | `low`/`medium`/`high` ↔ `"20"`/`"50"`/`"80"` | Word scale of detection sensitivities and the digits some detections take instead. |
| `DEFAULT_MOVE_STEP`, `DEFAULT_RING_VOLUME`, `DEFAULT_RING_DURATION` | 15, 15, 0 | Initial values of the parameters. |
| `UPDATE_INTERVAL`, `BATTERY_UPDATE_INTERVAL` | 30 s, 600 s | Refresh period of a mains powered and of a battery powered device. |
| `DEFAULT_LOCKOUT_DELAY` | 1800 s | Retry delay after a login suspension whose length the device did not give. |

### Setup, unload and removal

`async_setup` (`__init__.py`) only registers the entity services (`services.async_setup_services`); `CONFIG_SCHEMA` declares a config-entry-only integration. `async_setup_entry` then runs, in this order:

1. **Connect** (`_async_connect`): the shared session `async_get_clientsession(hass, verify_ssl=False)` (devices present self-signed certificates), the `TapoKasaConnection` rebuilt from `entry.data[CONF_CONNECTION]` and the host, and `async_connect` with the stored account. When the device refuses with `TapoKasaUnsupportedError` carrying a scheme (it changed login scheme after a firmware update), the device is probed again (`async_probe`, with the stored port only when it is not an automatic one), the result merged by `renewed_connection` (which never lowers the login version), the entry data updated and the connection tried once more. A refused account raises `ConfigEntryAuthFailed` (reauthentication starts); every other failure raises `ConfigEntryNotReady` with the translated reason and, for a suspended login, `retry_after` set to the suspension (`lockout_delay`).
2. **Close on unload**: `entry.async_on_unload(device.async_close)`.
3. **Shared device warning** (`_async_warn_shared_device`): when the same device (same host, or same MAC address as unique id) is also set up by a config entry outside this integration, a warning is logged, since the device serves only a few sessions and two clients logging in displace each other.
4. **Coordinators**: a `TapoKasaCoordinator` for the root device, then one per child of a hub (each with `hub=` the root coordinator).
5. **First refresh**: `async_config_entry_first_refresh` of the root coordinator (failures propagate as above), then of each child with `ConfigEntryNotReady` suppressed: a sleeping battery camera must not hold the hub back.
6. **Runtime data**: `TapoKasaRuntimeData(device, coordinators, onvif=onvif_factory(...), events=...)`; the event manager exists only when an ONVIF factory does. `entry.async_on_unload(entry.runtime_data.media.async_close)` closes media sessions and refuses any later request for one.
7. **Device registry** (`_async_register_devices`): see [Device registry](#device-registry).
8. **Platforms**: `async_forward_entry_setups(entry, _PLATFORMS)`.
9. **Background services**: `events.async_start()` when there is an event manager, otherwise the `onvif_unavailable` repair issue of the entry is deleted; `async_start_clock` (time sync option); `async_start_rings` (doorbells).

`async_unload_entry` returns `None` after `async_unload_platforms_or_raise`; everything else was registered with `async_on_unload`. `async_remove_entry` deletes the repair issue of the entry and the converted recordings it cached (`async_remove_recordings`). `async_remove_config_entry_device` allows the removal of a device when the entry is not loaded or when the device is no longer reported (a camera unpaired from its hub).

### Runtime data

`TapoKasaRuntimeData` (`coordinator.py`, frozen dataclass) is `entry.runtime_data` for `type TapoKasaConfigEntry = ConfigEntry[TapoKasaRuntimeData]`:

| Field | Content |
| --- | --- |
| `device` | The `TapoKasaDevice` reached directly; owns the transport. |
| `coordinators` | Device identifier → `TapoKasaCoordinator`, the root first, then the children of a hub. |
| `media` | `TapoKasaMedia`: media sessions and recording listings per device, created on first use (`async_get(entry, coordinator)`) under an `AsyncExitStack`; after `async_close` any use raises the translated `media_closed` error. The media session logs in with the entry password and relays through the hub for a child (`child_id`); the recordings listing uses the device time zone (`TIMEZONE` zone id, else the Home Assistant one). |
| `onvif` | Factory of `TapoKasaOnvifClient` for the device reached directly, `None` unless it streams (`info.streams`) and the entry has a camera account. |
| `events` | `TapoKasaEventManager`, `None` without ONVIF. |

Helpers next to it: `device_identifier(entry_id, info)` (the entry id for the root, `f"{entry_id}_{device_id}"` for a child), `build_device_info`, `renewed_connection`, `credentials_refused(err)`, `lockout_delay(err)` and `error_translation(err)`.

### Config flow

`TapoKasaConfigFlow` (`config_flow.py`, `VERSION = 1`) stores in `entry.data` the host, the account (`username`, `password`), the serialised connection and, optionally, the camera account. Schemas are probatio constants (`_ADDRESS_SCHEMA` with host and optional port, `_CLOUD_PASSWORD_SCHEMA`, `_ACCOUNT_SCHEMA`, `_STREAM_SCHEMA`, `_OPTIONS_SCHEMA`); every field has a `data_description`.

| Step | Shown when | What happens |
| --- | --- | --- |
| `user` | Manual setup. | Host and optional port; an invalid host gives `invalid_host`. |
| `probe` (progress) | After an address. | `_async_identify` runs `async_probe` as a progress task ("Identifying the device at {host}"). A family the client does not drive (`device_kind` raises) gives `unsupported_device`; no answer gives `cannot_connect`. A failure goes back to the address form with the error. |
| `identified` | After a successful probe. | `_async_claim`: when the probe revealed the MAC address, it becomes the unique id (`format_mac`) and an existing entry aborts with `already_configured` (its host updated); without a MAC, an entry with the same host and port aborts. A reconfiguration logs in with the stored account instead of asking. |
| `cloud_password` | Camera dialect. | Password of the TP-Link account, user name fixed to `admin`. |
| `account` | Smart dialect (chimes, KLAP). | E-mail address and password of the TP-Link account. |
| login (both) | | `_async_login`: `async_connect(..., retries=0)`; if the device refuses by announcing another scheme (`_announced_scheme`), one more attempt with that scheme, without spending another attempt on the account. Error keys: `account_locked` (placeholder `minutes`), `invalid_auth`, `unsupported_device`, `cannot_connect`. Without a MAC from the probe, the MAC of the identity read at login becomes the unique id; a device without MAC gives `unsupported_device`. |
| `stream` | New device whose `info.streams` is true. | Optional camera account. Both fields or none (`incomplete_stream_account`); checked with `async_check_stream_client_error` on the SD RTSP address (`invalid_stream_auth`, `cannot_connect_stream`). Then the entry is created with `title = info.name` (or the host). |
| `dhcp` | DHCP matchers of `manifest.json`. | Binds the announced MAC at once (`raise_on_progress`), so a known device only has its host updated without any request; otherwise identifies the device, claims it and shows `discovery_confirm` with the model (or the upper-cased host name prefix) and host as title placeholders. Identification errors abort with their key. |
| `discovery_confirm` | After a DHCP discovery. | Confirmation, then `cloud_password` or `account`. |
| `reauth` / `reauth_confirm` | Started by `ConfigEntryAuthFailed` or by a refused account during a write. | Same login form with the stored user name suggested; a different device aborts with `unique_id_mismatch`; success updates and reloads the entry (`async_update_reload_and_abort`). |
| `reconfigure` | Menu when the entry can take a camera account (`_takes_camera_account`: it has one, or it is loaded and its device streams); otherwise goes straight to `reconfigure_host`. | `reconfigure_host`: new address, probe, stored account login, `unique_id_mismatch` for another device. `reconfigure_stream`: change or remove the camera account; options are dropped from an entry left without one. |

Options (`TapoKasaOptionsFlow`, an `OptionsFlowWithReload`, step `init`) exist only for an entry with a camera account: `rtsp_transport` (selector with translation key `rtsp_transport`) and `time_sync` (boolean).

### Coordinator

`TapoKasaCoordinator` (`coordinator.py`) is a `DataUpdateCoordinator[TapoKasaSnapshot]`, one per device (root and each hub child):

- **Interval**: `BATTERY_UPDATE_INTERVAL` (600 s) for a battery powered device, `UPDATE_INTERVAL` (30 s) otherwise; `always_update=False`, so an unchanged snapshot notifies nobody.
- **Initial data**: a snapshot holding only the identity read at connection, so entities can be built before the first refresh ends.
- **Update** (`_async_update_data`): `device.async_refresh()`, whose content per device kind is the [refresh plan](#refresh-plan-backoff-and-normalisation) of the client. A refused account raises `ConfigEntryAuthFailed`; any other `TapoKasaError` goes through `async_handle_failure` (a `TapoKasaUnsupportedError`, meaning the device changed its login scheme, schedules a reload of the entry) and raises `UpdateFailed` with the translated reason and `retry_after` for a suspended login.
- **Hub children**: when the hub's child list (`catalog.child_ids`) differs from the children of the device, the entry is reloaded (a camera was paired or unpaired). A child coordinator listens to the hub coordinator (`_async_follow_hub`) and notifies its own entities when `online` changes.
- **`online`**: `device.online` (the hub reports the child reachable) and, for a child, the hub coordinator's `last_update_success`.
- **Registry follow-up**: when the name, model, hardware or firmware version (`_REGISTERED_IDENTITY`) changes, the device registry entry is updated (`_async_update_device`).
- **`parameters`**: dictionary `TapoKasaParameter` → value kept by parameter entities.

### Error translation

`error_translation(err)` maps every client exception to the arguments of a translated Home Assistant exception (`translation_domain`, `translation_key`, `translation_placeholders`). It is used by the coordinator, by `async_execute` for every write, by the media source and by the clock. Placeholders never carry anything the device sent or the user typed, only an error code, a method name or minutes.

| Client failure | Translation key | Placeholders |
| --- | --- | --- |
| `TapoKasaLockoutError` | `login_suspended` | `minutes` (rounded up; 30 when the device gives no duration) |
| `TapoKasaAuthError` | `invalid_auth` | |
| `TapoKasaChildOfflineError` | `child_offline` | |
| `TapoKasaDeviceError` code -64303 | `motor_busy` | |
| code -64304 | `motor_end_stop` | |
| code -64336 | `motor_masked_area` | |
| codes -64302, -64321 | `preset_not_found` | |
| code -64306 | `presets_full` | |
| code -64324 | `privacy_mode_on` | |
| codes -52409, -71114 | `sd_card_missing` | |
| code -71115 | `sd_card_loading` | |
| other `TapoKasaDeviceError` with a method | `method_refused` | `method`, `code` |
| other `TapoKasaDeviceError` | `request_refused` | `code` |
| `TapoKasaConnectionError` | `cannot_connect` | |
| `TapoKasaResponseError` | `invalid_response` | |
| `TapoKasaUnsupportedError` | `unsupported_device` | |
| any other `TapoKasaError` | `request_failed` | |

Other exception keys of `strings.json` are raised directly by the module that owns the feature: `media_closed`, `camera_account_refused` (clock), `camera_setting_unsupported` (camera), `number_invalid_chime_duration`, `update_install_*` and `update_low_battery`, `media_player_*`, `recordings_*` and `service_*`.

### Device registry

`_async_register_devices` registers the root first and every child with `via_device_id` set to the root's registry id, then removes any device of the entry that is no longer reported. `build_device_info` fills identifiers `(DOMAIN, device_identifier(entry_id, info))`, the MAC address as a network connection when the device gave one, manufacturer `TP-Link`, model, name, hardware and firmware version. A child keeps its identifier for life since it embeds the child's device id; entities of a child use the child's device info.

### Base entity

`entity.py` holds everything platforms share.

**Descriptions bind a query to an entity.** `TapoKasaEntityDescription` (frozen, `kw_only`) adds to `EntityDescription`:

| Field | Meaning |
| --- | --- |
| `query` | The `TapoKasaQuery` whose result holds the value. |
| `path` | Keys leading to the value inside the result; may contain the `MEMBER` marker `"{member}"`. |
| `component` | Component the device must have for the entity to exist (in addition to the gate of the query). |
| `exists_fn` | Capability test on the snapshot (for example `is_root`, `is_child`, `has_white_lamp`). |
| `value_fn` | Conversion of the raw value (for example `integer`, `whole_number`, decoding of a word). |
| `members_fn` | Members the entity exists for (paired doorbells of a chime, presets, alarm event types…), identifier → name. |
| `available_fn` | Condition under which the device can use the value now (for example `privacy_off` for motor actions). |

`TapoKasaWriteEntityDescription` adds how a value is written:

| Field | Meaning |
| --- | --- |
| `method` | Wire method of the write (`setLensMaskConfig`, `set_led_off`…), or a native verb `get`/`set`/`do` when `native`. |
| `write_path` | Where the value goes in the parameters; defaults to the read `path`. |
| `encode_fn` | Conversion of the Home Assistant value to the wire value. |
| `member_key` | Name of the member in the parameters (for example the doorbell MAC address of a chime setting). |
| `native` | The method is a camera dialect native verb (`client` `async_native`). |
| `refresh` | Read the device after the write (`False` for motor moves, preset recalls, quick responses). |
| `refresh_delay` | Read the device once more after a delay, for settings applied late. |
| `per_lens` | Write for the main lens of a multi-lens camera (`main_lens`): the request carries the section name with the lens suffix. |

`request(value, member, lens)` builds the `(method, params)` pair from these fields.

**Entities.** `TapoKasaEntity` (`CoordinatorEntity`) sets `_attr_has_entity_name = True`, `_attr_device_info` from `build_device_info`, `_attr_unique_id = "_".join((device_identifier, key[, member]))`, and for a member the translation placeholders of the member name. `_handle_coordinator_update` copies the snapshot into `_attr_*` attributes through `_apply`, the single hook a platform overrides; a snapshot without the value leaves the attributes as they are.

**Availability** (`available`): coordinator `last_update_success`, `coordinator.online` (the hub reports the child reachable and the hub answers), the value (and member) still reported by the latest snapshot, and `available_fn` when set.

**Entity creation.** `async_track_entities(entry, async_add_entities, entity_class, descriptions)` builds, for each coordinator of the entry, the entities whose description applies (`applies`: component, `exists_fn`) and whose value is reported, and keeps listening after each refresh for the others. A battery camera that sleeps through setup, a doorbell paired to a chime later or a new preset therefore gets its entity once the value appears, each exactly once.

**Writes.** `TapoKasaWriteEntity._async_set(value, member=None)` calls `_async_write`, which sends `description.request(...)` through `_async_send`: `device.async_call(method, params)` or `device.async_native(verb, params)`, wrapped by `async_execute`. `async_execute` translates a `TapoKasaError` into `HomeAssistantError(**error_translation(err))`, starts reauthentication when the account was refused (`credentials_refused`) and schedules a reload on `TapoKasaUnsupportedError`. After the write the coordinator refreshes (`async_refresh`), unless `refresh=False`; `refresh_delay` (or `_async_refresh_in`) plans one more read, the latest write deciding when. `_async_move` sends motor moves without a refresh; the device layer stops a patrol and retries once when the motor is busy. Nothing is assumed after a write: the entity shows what the device reports. `async_read(coordinator, query)` reads one query on demand for a write that depends on the latest state (the spotlight toggle, for example).

**Parameter entities.** `TapoKasaParameterEntity` keeps a value in `coordinator.parameters` and sends nothing: `move_step` (pan and tilt buttons), `ring_tone`, `ring_volume`, `ring_duration` (chime `play_chime` button). The value is restored at start (`RestoreEntity` / `RestoreNumber`) and removed when the entity is removed.

**Shared helpers.** `integer`, `whole_number`, `is_child`, `is_root`, `privacy_off`, `has_white_lamp`, `main_lens`, `chime_doorbells` (MAC address of each paired doorbell, as the chime writes it → its position in the pair list, from 1), `secondary_lenses`, `presets`, `async_execute`, `async_read`.

### Platforms

Every platform module declares `PARALLEL_UPDATES` (0 for read-only platforms: `binary_sensor`, `event`, `sensor`, `update`; 1 for platforms that send requests), a description dataclass derived from `TapoKasaEntityDescription` or `TapoKasaWriteEntityDescription`, `Final` tuples of descriptions and an `async_setup_entry` that calls `async_track_entities`. The full list of entities with their reads and writes is the [entity map](#entity-map) at the end of this document; this section gives what is specific to each platform.

| Platform | Module | Specific behaviour |
| --- | --- | --- |
| Binary sensor | `binary_sensor.py` | One sensor per ONVIF detection (`TapoKasaOnvifDetection`), only when the entry has an event manager. A device gets the sensors of the detections its reads (detection settings) or components report. Each sensor listens to the event manager while enabled; state is on while any source (lens, rule) reports the detection. Line crossing and package events are pulses turned off after 30 s unless an end arrives; initial state messages resent at each subscription are ignored for them. Unavailable while the subscription does not work. |
| Button | `button.py` | `restart` (root only; sent once with `retries=0`, a timeout is taken as the device restarting and the session is reset), `format_sd_card` (root only, available with a card inserted; also deletes cached recordings), motor moves (`motorMove` with `move_step` × direction, available with privacy off), `ptz_calibrate`, `play_chime` (chime; tone, volume and duration from the parameter entities, defaulting to the first doorbell's settings), `sync_clock` (`TapoKasaClockButton`, ONVIF, only with a camera account). |
| Camera | `camera.py` | With a camera account and a streaming device: `camera` (main entity, HD stream `stream1`), `sd_stream` (disabled), `second_lens` (`stream6`) and `second_lens_sd_stream` (disabled) for dual-lens cameras; RTSP transport and `use_wallclock_as_timestamps` passed to the stream component. Without a camera account (or for a battery or hub child camera): one still-only camera. Stills come from the media session (`async_snapshot`), fall back on a stream frame, and are shared between concurrent requests; a battery device is asked no more often than it is refreshed, and a failed still is not retried for a minute. Turn on/off writes privacy mode, enable/disable motion detection writes the motion detection switch description. The entity actions are registered on this platform (see [Actions](#actions)). |
| Event | `event.py` | `doorbell` event entity (device class doorbell, event type `ring`) for each doorbell, root or hub child. See [Rings](#rings-and-the-doorbell-event). |
| Light | `light.py` | `spotlight` (white lamp on demand: the only request inverts the lamp, so its state is read with `async_read` just before and the request is sent only when needed), `forced_spotlight`, `floodlight` and `night_light` with brightness scaled from the device level range (from a capability read when there is one). |
| Media player | `media_player.py` | `speaker`: plays any media through ffmpeg converted to 8 kHz mono A-law, sent on the talk channel of the media session after one second of silence; background task of the entry; only `http`/`https` URLs reach ffmpeg; volume is the speaker volume setting. `music_player` (baby monitors): play state, track index, volume and repeat mode; tracks from `MUSIC_LIST` offered as sources. |
| Number | `number.py` | Writes the number in the JSON type it was read in. Siren volume and duration have one description per place the alarm settings live (hub siren config, flat camera alarm config, alert config section with or without ranges), with mutually exclusive `exists_fn`. Chime `doorbell_duration` refuses 1 to 4 s (`number_invalid_chime_duration`). Parameters `move_step`, `ring_volume`, `ring_duration` restore their value. |
| Select | `select.py` | Options are translated keys for fixed wire values, or names the device gives (presets, siren types, quick responses, chime ringtones, time zones). `preset`, `patrol` and `quick_response` act and show no current option. Alarm mode and sound read the first of `ALARM_SOURCES` that reports them and write with `setAlertConfig` (whole section), `setAlarmConfig` (flat) or a native `set` (oldest firmware). `time_zone` (`TapoKasaTimeZoneSelect`, disabled) writes the zone and its UTC offset. `ring_tone` is a parameter. |
| Sensor | `sensor.py` | Read-only conversions (`_dbm`, `_level`, `_network_name` from Base64, sizes with binary units, Unix instants); values meaning "nothing yet" read as unknown. Signal and SSID sensors share their key across the connection read (root camera, doorbell, hub), the identity of a hub child and the identity of a chime. Memory card sensors check the field they show. |
| Siren | `siren.py` | Hub siren: `setSirenStatus` on/off. Camera alarm: `setSirenStatus` with `msg_alarm.status` when the status is reported, otherwise the native `do` `manual_msg_alarm` start/stop with assumed state (falling back on the status write on a plain refusal). A read is planned when the alarm duration ends. |
| Switch | `switch.py` | Most settings `on`/`off` written where read; some digits, reversed flags or other paths. Per-lens writes for the main lens; hub children get the motion sensitivity next to the switch and flip through `setRotationStatus`. Members: `alarm_trigger` per alarm event type (whole list written), `doorbell_ring` per paired doorbell of a chime. |
| Update | `update.py` | Camera dialect: latest version from `FIRMWARE_LATEST`, check by the cloud once a day (first 5 min after start), install with the native `do` `fw_download`, progress polled every 15 s with a 60 s grace period and a 30 min timeout. Chime: offered version and download progress only, no install. |

### ONVIF events and repairs

`TapoKasaEventManager` (`events.py`) holds one ONVIF pull-point subscription per entry while at least one binary sensor listens and the manager is started:

- **Subscribe and pull**: `async_subscribe(lifetime=600)`, then `async_pull` in a loop; renewal at half the lifetime (300 s); a pull that brings nothing is followed by a 1 s idle pause (`_IDLE_PAUSE`).
- **Dispatch**: each `TapoKasaOnvifEvent` goes to the listeners of its detection key; `available` tells the binary sensors whether the subscription works.
- **Failures**: retry delays grow from 10 s to 600 s; the first refused authentication is retried at once (token clock offset); after 5 consecutive failures a repair issue `onvif_unavailable_<entry_id>` is created (`async_create_issue`, severity warning, not fixable) with translation key `onvif_auth`, `onvif_unsupported`, `onvif_unreachable` or `onvif_failed` and placeholder `name`. The issue is deleted on success, when the last listener leaves, when the entry has no camera account and when the entry is removed.
- **Credentials**: `stream_credentials(entry.data)` returns the camera account as `TapoKasaCredentials`; `onvif_factory(hass, entry, info)` returns a client factory only for a streaming device with a camera account.

### Rings and the doorbell event

`rings.py` keeps one process-wide `TapoKasaRingListener` under the `_RINGS` `HassKey`, stopped on `EVENT_HOMEASSISTANT_STOP`. `async_start_rings(hass, entry)` registers the host of the root device when the entry has a doorbell coordinator (the doorbell itself or a hub with doorbells). When the entry has a single doorbell (a doorbell reached directly, or a hub with one doorbell), a datagram sends the dispatcher signal `ring_signal(coordinator)` of that doorbell at once; with several doorbells behind a hub, the datagram does not tell which one rang, so each doorbell coordinator is refreshed in turn (`async_request_refresh`, in a background task of the entry) and the doorbell whose last alarm reports a ring fires. A datagram received while the entry is not loaded is dropped. A port that cannot be bound is logged once as a warning; rings are then learned from refreshes only.

The `doorbell` event entity fires `ring` on the signal, and on a change of the last alarm reported by `LAST_ALARM` (alarm types of a ring); the last alarm present when the entity is created is history, and a ring already fired by its datagram is not fired again by the next refresh (debounce `RING_DEBOUNCE`).

### Actions

`services.py` registers three entity services on the camera platform with `async_register_batched_platform_entity_service`, so a call targeting several entities of one device sends one request per device (`_async_carry_out`). Schemas are probatio; `services.yaml` declares the fields (object selectors with translation key `record_range`, a select with translation key `record_mode`); `icons.json` has an icon per service.

| Service | Fields | Request | Validation keys |
| --- | --- | --- | --- |
| `save_preset` | `name` | `addMotorPostion` with `{"preset": {"set_preset": {"name": ..., "save_ptz": "1"}}}` | `service_presets_unsupported`, `service_preset_name_digits` (a name of digits only would be taken for an identifier) |
| `delete_preset` | `preset` (name or identifier) | `deletePreset` with `{"preset": {"remove_preset": {"id": [...]}}}` | `service_presets_unsupported`, `service_preset_unknown`, `service_preset_ambiguous` |
| `set_record_plan` | `enabled`, `monday` … `sunday` (time ranges with a mode) | `setRecordPlan` with `record_plan.chn1_channel`: `enabled` and one JSON list per day of `"HHMM-HHMM:mode"` (`continuous` 1, `motion` 2) | `service_record_plan_unsupported`, `service_record_range_minutes`, `service_record_range_order`, `service_record_range_overlap` |

Each call refreshes the coordinator after the write; device refusals go through `async_execute`.

### Diagnostics

`diagnostics.py` returns the entry (data and options redacted), and per device the identity, the coordinator state (`last_update_success`, `last_exception` as a type name only, `update_interval`) and the snapshot. `TO_REDACT` covers the host, both accounts, discovery keys, title and unique id; names given by the user (aliases, nicknames, lens and preset names); device, hardware, firmware and OEM identifiers, bar code and setup codes; MAC, IP, gateway, netmask and radio addresses; SSID and BSSID; the bound account, e-mail, owner, nonces, keys, `stok` and tokens; latitude, longitude, region, time zone, zone id, local time, UTC offset and the `start`/`end` of the daylight saving rule. `_mask_address_names` replaces object member names that are MAC addresses (a chime keys its doorbell settings by MAC) by `**REDACTED**_<rank>`, so the structure stays readable without the address.

### Clock synchronisation

`clock.py`: `async_set_clock(hass, entry)` sets the device clock to Home Assistant UTC time through ONVIF `SetSystemDateAndTime` (time zone and DST flag untouched). With the `time_sync` option, `async_start_clock` sets it at setup and every hour (`_async_keep_clock`, 3600 s); without an ONVIF factory it logs a warning and does nothing. The `sync_clock` button calls the same helper; refused credentials raise `camera_account_refused`, since the camera account, not the TP-Link account, is at fault.

### Media source and recording view

`media_source.py` exposes the recordings of the memory cards in the media browser (`TapoKasaMediaSource`, name "Tapo / Kasa"). `async_get_media_source` also registers the view. Identifiers are `entry_id[/device_registry_id[/YYYYMMDD[/start/end]]]`, matched by `_IDENTIFIER`; no device identifier or address ever appears in them.

| Level | Content |
| --- | --- |
| Root | Loaded entries that have a device with recordings (`has_recordings`: lensed and `playback` component). |
| Entry | Days of the root device, or the hub's children that record. |
| Device | Days with recordings, newest first (`TapoKasaRecordingView.async_days`, from 2000-01-01 to the device's today). |
| Day | Recordings, newest first, titled by local start and end time, with a thumbnail URL for detection recordings (`has_thumbnail`: not continuous type 1). |

`async_resolve_media` returns the view URL of the MP4 file; a recording ending less than 60 s ago (`_RECORDING_MARGIN`) is refused as `recordings_in_progress`. Browse errors are `recordings_invalid_identifier`, `recordings_unavailable`, `recordings_none`, `recordings_unknown`, `recordings_unsupported`, or the translated client error.

`TapoKasaRecordingView` (`media_view.py`, `requires_auth = True`, name `api:tapo_kasa:recordings`) serves `/api/tapo_kasa/recordings/{entry_id}/{device_id}/{day}/{start}/{end}.{mp4|jpg}`. Patterns are strict (`[0-9A-Za-z]{1,64}`, `[0-9a-f]{32}`, 8 digits, 1 to 10 digits); the entry must be loaded and the device registered to it with recordings (`locate_device`). Status codes: 404 for unknown identifiers, 409 for a recording still written, 502 for a device failure, 503 for a thumbnail asked while the device is busy or an entry unloading, 500 for a failed conversion.

- **Turns**: a device serves one media connection and sends recordings only of the day searched last, so listings, downloads and thumbnails of a device take turns; a thumbnail never delays a listing or a download (refused with 503 instead); the listing of a day is reused for 60 s (`_LISTING_LIFETIME`).
- **Conversion**: `async_download` streams the MPEG-TS; video is spooled to `video.ts`, G.711 audio extracted by `TapoKasaAudioExtractor` to `audio.g711` (8 or 16 kHz from the microphone sampling rate, else by codec); the ffmpeg binary that Home Assistant provides (its `ffmpeg` component) remuxes them (video copied, audio to AAC, `faststart`) within 600 s; at most 2 GiB downloaded.
- **Cache**: files in the Home Assistant cache folder per entry, written atomically, served with range support; after each addition, items unused for 3 days and then the least recently used beyond 1 GiB are deleted. The folder of an entry is deleted with the entry and after a memory card format.
- **Lifetime**: production runs as a background task of the entry, cancelled with the request or the entry unload; file operations run in the executor.

### Translations, icons and quality scale

`strings.json` holds every user-visible text: config flow steps, errors, aborts and progress, options, entity names (per platform, including member placeholders), entity state names, exceptions, repair issues, services and selectors. `translations/en.json` is identical, and 27 language files are kept in step. `icons.json` gives an icon per entity translation key (with state icons where states differ) and per service. `quality_scale.yaml` lists every rule as done except `docs-conditions` and `docs-triggers`, exempt because the integration provides no conditions or triggers.

## Data flows

### Refresh to entity state

```text
coordinator timer (30 s, or 600 s on battery)
  └─ TapoKasaCoordinator._async_update_data
       └─ TapoKasaDevice.async_refresh                    client/device.py
            ├─ plan: catalogue reads that apply, minus reads in backoff
            ├─ TapoKasaProtocol.async_query (batched multipleRequest,
            │    relayed through the hub for a child)       client/protocol.py
            ├─ transport.async_send (KLAP / passthrough / TPAP)
            ├─ _normalise: drop members starting with ".", collapse per-lens sections
            └─ TapoKasaSnapshot(info, values{query.key: result})
       ├─ reload if the hub's child list changed
       └─ device registry update if the identity changed
  └─ listeners: async_track_entities (new entities when a value appears)
               TapoKasaEntity._handle_coordinator_update
                 └─ _apply: description.value(snapshot, member) → _attr_*
```

A refused read is held back by the client (30 s × consecutive failures) and dropped after 10 failures; the corresponding entity is never created, or becomes unavailable because its value is no longer reported. A failed refresh marks every entity of the device unavailable (and every entity of the hub's children, through `online`).

### Entity action to device request

```text
service call (switch.turn_on, select.select_option, number.set_value, ...)
  └─ platform entity method
       └─ TapoKasaWriteEntity._async_set(value, member)
            └─ description.request(value, member, main_lens) → (method, params)
            └─ _async_send
                 ├─ async_execute(device.async_call(method, params))
                 │     or device.async_native(verb, params)
                 │   client: offline child guard, motor busy → STOP_PATROL
                 │   and retry, refusal → TapoKasaDeviceError
                 │   failure → HomeAssistantError(error_translation)
                 │            + reauth (account refused) / reload (scheme)
                 ├─ coordinator.async_refresh()   (unless refresh=False)
                 └─ planned read after refresh_delay (if any)
```

Writes that depend on the current state (whole alarm section, record plan, reboot schedule, alarm trigger list, chime ring settings) are built from the latest snapshot; the spotlight toggle reads its state with `async_read` first. Parameter entities stop at `coordinator.parameters` and send nothing.

### Other flows

| Flow | Path |
| --- | --- |
| Detection | Device → ONVIF `PullMessages` → `TapoKasaEventManager` → listeners per detection key → binary sensor state. |
| Ring | Doorbell → UDP 20005 → `TapoKasaRingListener` → `rings.py` dispatcher signal (or refresh of every doorbell of a hub) → `doorbell` event entity; also a change of `LAST_ALARM` seen at refresh. |
| Still | Camera entity → `TapoKasaMedia.async_get` → `TapoKasaMediaSession.async_snapshot` (media port 8800) → JPEG; fallback frame from the RTSP stream. |
| Live video | Stream component → RTSP URL from `client/stream.py` with the camera account; never through the media session. |
| Recording | Media browser → `TapoKasaMediaSource` → `TapoKasaRecordingView` → `TapoKasaRecordings` listing + `async_download` → spooled MPEG-TS → ffmpeg remux → cached MP4. |
| Speaker | `media_player.play_media` → ffmpeg to A-law → `async_talk` on the media session. |
| Clock | Option or button → `TapoKasaOnvifClient.async_set_time`. |
| Firmware | Update entity → `checkFirmwareVersionByCloud` daily → `FIRMWARE_LATEST` read at refresh → install with native `do` → status polled. |

## Extending the integration

### A new setting of an existing device

1. **Read**: if the value is not in a result already read, add a `TapoKasaQuery` constant to `client/catalog.py` with its method, parameters, `kinds`, `component` (only when that component predicts the answer exactly), `children`/`root`, and append it to `CAMERA_QUERIES` (or `CHIME_QUERIES`). If the section is per lens, add it to `LENS_QUERIES`. Add a test to `tests/test_client_catalog.py` if the query has a helper.
2. **Description**: add an entry to the description tuple of the platform (`SWITCHES`, `SELECTS`, `NUMBERS`…) with `key`, `translation_key`, `query`, `path`, and for a write `method` (plus `write_path`, `encode_fn`, `per_lens`, `refresh_delay` when needed). Capability tests go in `exists_fn`, transient conditions in `available_fn`. Nothing else is needed: `async_track_entities` creates the entity when the value appears.
3. **Texts**: entity name (and states) under `entity.<platform>.<translation_key>` in `strings.json`, copied to `translations/en.json`, and the 27 language files updated together. An icon under the same key in `icons.json` (with `state` icons when relevant).
4. **Fake device**: add the read (and the write) to the fixture of every model in `tests/fixtures` that has the feature, with anonymised values; a write handled by a callable or selection when the device answers by parameters.
5. **Tests and snapshots**: extend the platform test (state, write request asserted through `fake_device.writes()`, refusal translated), then update the snapshots (`pytest --snapshot-update`) and review the diff. Diagnostics snapshots change too when a fixture gains a read.
6. **Quality scale and docs**: update `quality_scale.yaml` if a rule is affected, and the device document of the feature.

### A new device family

1. **Identification**: teach `_identify` in `client/probe.py` the family name and encryption scheme the device announces (or the HTTP fallback), and `device_kind` in `client/device.py` the kind it maps to (add a `TapoKasaDeviceKind` member if needed). Families the client must not drive stay in `_UNDRIVEN_FAMILIES` or are refused by `device_kind`.
2. **Transport**: when the device uses a scheme not yet spoken, implement a `TapoKasaTransport` subclass in its own module registered with `@register_transport` for a new `TapoKasaEncryption` member, keep the rule that nothing secret is logged, and add a wire fake in `tests/wire_<scheme>.py`.
3. **Dialect**: a new request envelope needs a `TapoKasaDialect` member, its batch and relay rules in `client/protocol.py`, an entry in `_VOCABULARIES` (queries, identity read, identity path) and `_NEGOTIATIONS` (reads at connection) in `client/device.py`, and its unknown-method code in `tests/fake_device.py`.
4. **Reads and entities**: queries with `kinds` set to the new kind, then descriptions as above. Identity parsing (`_info`) must yield name, model, MAC, firmware and hardware versions.
5. **Config flow**: the login form depends on the dialect (`_LOGIN_SCHEMAS`); the DHCP matchers of `manifest.json` may need the new host name or OUI.
6. **Tests**: a fixture `tests/fixtures/<kind>_<model>.json` with anonymised answers, setup and platform tests through the conftest `fixture_name` fixture, and the device document under `docs/devices/`.

## Test harness

The tests run against devices simulated on the wire, so the real client code runs unchanged from the socket or HTTP request up to the entity.

| File | Role |
| --- | --- |
| `tests/conftest.py` | Shared fixtures. Every Home Assistant test is isolated (`isolated_client`): no network, no real waits, streams and ffmpeg version mocked, event manager disabled unless the test asks for `onvif`. `fixture_name` (default `camera_c225`) selects the device, `fake_device` loads it, `encryption` follows its dialect (passthrough or KLAP; TPAP on request), `wire` registers it behind the matching wire fake, `platforms` limits `_PLATFORMS`, `stream_account` and `options` shape the `MockConfigEntry` (fixed `ENTRY_ID`, unique id = formatted MAC of the fixture), `init_integration` sets it up, `advance` moves time and runs scheduled refreshes, `mock_setup_entry` stops setup in flow tests. |
| `tests/fake_device.py` | `FakeDevice`: the device side once the channel protection is removed. A table `responses` maps a method to a result object, an error code, a callable of the parameters, a `FakeSelection` choosing by parameter pattern, or a list served one per call. It handles batches (`multipleRequest`) with misbehaviours (`drop`, `unnamed`, `reverse`, `halt`), relays to `children`, native verbs, paging (`start_index`, `page_size`), and logs `wire` and `calls`; `writes()` lists the calls that may change something. `FakeTransport` is a cipherless transport for the layers above transports. |
| `tests/wire_passthrough.py` | `PassthroughWire`: camera HTTPS channel (digest login, encrypted session, secure and insecure firmware, login suspension, session expiry and displacement). |
| `tests/wire_klap.py` | `KlapWire`: KLAP handshakes and encrypted requests, with independent formulas, fault injection and session expiry. |
| `tests/wire_tpap.py` | `TpapWire`: SPAKE2+ login and AES-128-CCM frames, reproducible to the byte. |
| `tests/wire_discovery.py` | `DiscoveryWire`: UDP discovery ports, validating header, checksum and RSA key of each probe and answering like a device. |
| `tests/wire_media.py` | `MediaWire`: media port with digest login, multipart parts and scripted snapshots, thumbnails, recordings, live preview and talk. |
| `tests/wire_onvif.py` | `OnvifWire`: ONVIF SOAP device and event services with WS-Security checks, a device clock and pull-point subscriptions. |
| `tests/wire_ring.py` | `RingWire`: the ring port socket, to deliver ring datagrams from an address. |

Device fixtures in `tests/fixtures` (one JSON file per model, `{"dialect", "responses", "page_size", "children"}`, with `by_params` selections) are anonymised answers:

| Fixture | Device | Dialect |
| --- | --- | --- |
| `camera_c100.json` | Fixed indoor camera (C100) | camera |
| `camera_c225.json` | Pan and tilt indoor camera (C225) with most features; the default fixture | camera |
| `camera_c246d.json` | Dual-lens camera (C246D) | camera |
| `doorbell_d225.json` | Doorbell (D225) | camera |
| `hub_h200.json` | Camera hub with two children: a battery camera (driven) and a temperature and humidity sensor (non-camera category, ignored) | camera |
| `chime_d100c.json` | Chime (D100C) | smart (KLAP) |

Test modules come in two groups: `test_client_*.py` exercise the client package alone (crypto, HTTP, each transport, probe, protocol, catalogue, device, media, MPEG-TS, ONVIF, recordings, ring, stream, models, errors, package boundaries), and the others exercise the Home Assistant layer (`test_init`, `test_config_flow`, `test_coordinator`, `test_entity`, one module per platform, `test_events`, `test_clock`, `test_services`, `test_diagnostics`, `test_media_source`, `test_media_view`). `tests/test_fake_device.py` tests the fake itself. Each platform test renders its entities with `snapshot_platform` into `tests/snapshots/test_<platform>.ambr` (syrupy), as do diagnostics and the device registry (`test_init.ambr`) and the media browser (`test_media_source.ambr`). Coverage is measured with branches (`pyproject.toml`); mypy runs in strict mode over the package.

## Entity map

Every entity of the integration, with the read that brings its value and the request it sends. Conventions:

- **Key**: the description key; the translation key is the same unless noted. Entities without a translation key take their name from their device class (`battery`, `signal_strength`, `restart`, `firmware`) or are the main entity of the device (`camera`).
- **Kinds**: camera, doorbell, camera hub, chime. "(root)" means only a device reached directly, "(child)" only a camera or doorbell paired with a camera hub; otherwise both. The entity is still created only when the device reports the value (and passes the `exists_fn`, `component` and query gates).
- **Reads**: catalogue constant of `client/catalog.py`, its wire method, and the path of the value when useful.
- **Sends**: wire method and where the value goes in its parameters; "per lens" means the parameters name the main lens of a multi-lens camera (`per_lens`); "none" means the entity is read-only or only keeps a parameter.
- Disabled by default: `line_crossing`, `intrusion`, `tamper`, `package_pickup` (binary sensors), `format_sd_card`, `ptz_calibrate`, `sync_clock`, `sd_stream`, `second_lens_sd_stream`, `signal_strength`, `ssid`, `sd_card_total_space`, `sd_card_free_space`, `oldest_recording`, `diagnose_mode`, `rich_notifications`, `alarm_trigger`, `reboot_time`, `light_frequency`, `tamper_detection_sensitivity`, `time_zone`.

### Binary sensors

All binary sensors take their state from ONVIF events, not from a read; the read only tells whether the device has the detection. They exist for a camera or doorbell reached directly that streams and whose entry has a camera account, and send nothing to the device (the event manager holds an ONVIF pull-point subscription).

| Key | Kinds | Reads (existence) | Sends | Device document |
| --- | --- | --- | --- | --- |
| `motion` | camera, doorbell (root) | `MOTION_DETECTION` (`getDetectionConfig`) | none | [Detection](../devices/cameras/detection.md) |
| `person` | camera, doorbell (root) | `PERSON_DETECTION` (`getPersonDetectionConfig`) | none | [Detection](../devices/cameras/detection.md) |
| `vehicle` | camera, doorbell (root) | `VEHICLE_DETECTION` (`getVehicleDetectionConfig`) | none | [Detection](../devices/cameras/detection.md) |
| `pet` | camera, doorbell (root) | `PET_DETECTION` (`getPetDetectionConfig`) | none | [Detection](../devices/cameras/detection.md) |
| `line_crossing` | camera, doorbell (root) | `LINE_CROSSING_DETECTION` (`getLinecrossingDetectionConfig`) | none | [Detection](../devices/cameras/detection.md) |
| `intrusion` | camera, doorbell (root) | `DEVICE_INFO` with component `intrusionDetection` | none | [Detection](../devices/cameras/detection.md) |
| `tamper` | camera, doorbell (root) | `TAMPER_DETECTION` (`getTamperDetectionConfig`) | none | [Detection](../devices/cameras/detection.md) |
| `package_delivery` | camera, doorbell (root) | `DEVICE_INFO` with component `packageDetection` | none | [Detection](../devices/cameras/detection.md) |
| `package_pickup` | camera, doorbell (root) | `DEVICE_INFO` with component `packageDetection` | none | [Detection](../devices/cameras/detection.md) |

### Buttons

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `restart` (device class) | camera, doorbell, camera hub (root) | `DEVICE_INFO` (`getDeviceInfo`) | `rebootDevice` `{"system": {"reboot": "null"}}`, once, no refresh | [System](../devices/cameras/system.md) |
| `restart` (device class) | chime | `CHIME_INFO` (`get_device_info`) | `device_reboot` `{"delay": 1}` | [Chimes](../devices/chimes.md) |
| `format_sd_card` | camera, doorbell, camera hub (root), component `sdCard`, card inserted | `STORAGE` (`getSdCardStatus`) | `formatSdCard` `harddisk_manage.format_hd = "1"`, then cached recordings deleted | [Storage and recordings](../devices/cameras/storage-and-recordings.md) |
| `ptz_calibrate` | camera, doorbell (component `ptz`), privacy mode off | `PRESETS` (`getPresetConfig`) | `manualCalibrate` `motor.manual_cali` | [Pan and tilt](../devices/cameras/ptz.md) |
| `pan_left`, `pan_right`, `tilt_up`, `tilt_down` | camera, doorbell (component `ptz`), privacy mode off | `PRESETS` (`getPresetConfig`) | `motorMove` `motor.move = {x_coord, y_coord}` (± `move_step`), no refresh | [Pan and tilt](../devices/cameras/ptz.md) |
| `play_chime` | chime with a ringtone | `CHIME_ALARMS` (`get_chime_alarm_configure`) | `play_alarm` `{alarm_type, alarm_volume, alarm_duration}` from `ring_tone`, `ring_volume`, `ring_duration` | [Chimes](../devices/chimes.md) |
| `sync_clock` | camera, doorbell (root, streaming, camera account) | `CLOCK` (`getClockStatus`) | ONVIF `SetSystemDateAndTime` | [System](../devices/cameras/system.md) |

### Cameras

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `camera` (main entity, no name) | camera, doorbell | `DEVICE_INFO` (`getDeviceInfo`); `LENS_MASK` for on/off; `MOTION_DETECTION` for motion detection | RTSP `stream1` (streaming device with camera account) or media `download` snapshot (stills); turn on/off: `setLensMaskConfig`; motion detection: `setDetectionConfig` (per lens); actions: see [Actions](#actions) | [Cameras](../devices/cameras/README.md) |
| `sd_stream` | camera, doorbell (root, streaming, camera account) | `DEVICE_INFO` | RTSP `stream2` | [Cameras](../devices/cameras/README.md) |
| `second_lens` | dual-lens camera (root, streaming, camera account) | `DEVICE_INFO`, `LENSES` (`getAllChnInfo`) | RTSP `stream6` | [Cameras](../devices/cameras/README.md) |
| `second_lens_sd_stream` | dual-lens camera (root, streaming, camera account) | `DEVICE_INFO`, `LENSES` | RTSP `stream7` | [Cameras](../devices/cameras/README.md) |

### Events

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `doorbell` | doorbell | `DEVICE_INFO`; `LAST_ALARM` (`getLastAlarmInfo`, `system.last_alarm_info`) for rings missed by the listener | none (ring datagrams on UDP 20005) | [Doorbells](../devices/doorbells.md) |

### Lights

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `spotlight` | camera, doorbell with a white lamp | `WHITE_LAMP_STATUS` (`getWhitelampStatus`, `status`), read again before switching | `reverseWhitelampStatus` `image.reverse_wtl_status = ["null"]` when the state differs | [Image and light](../devices/cameras/image-and-light.md) |
| `forced_spotlight` | camera, doorbell with a white lamp | `IMAGE` (`getLdc`, `image.switch.force_wtl_state`) | `setLdc` `image.switch.force_wtl_state` (per lens) | [Image and light](../devices/cameras/image-and-light.md) |
| `floodlight` | camera, doorbell | `FLOODLIGHT_STATUS` (`getFloodlightStatus`); level `FLOODLIGHT_CONFIG` (`getFloodlightConfig`), range `FLOODLIGHT_CAPABILITY` | `manualFloodlightOp` `floodlight.manual_floodlight_op.action = start/stop`; `setFloodlightConfig` `floodlight.config.intensity_level` (digits) | [Image and light](../devices/cameras/image-and-light.md) |
| `night_light` | camera, doorbell | `NIGHT_LIGHT` (`getNightlightStatus`, `state`, `intensity`) | `manualNightlightOp` `nightlight.manual_nightlight_op.state`; `setNightlightConfig` `nightlight.config.intensity` | [Image and light](../devices/cameras/image-and-light.md) |

### Media players

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `speaker` | camera, doorbell | `AUDIO` (`getAudioConfig`, `audio_config.speaker.volume`) | media `talk` (8 kHz A-law); volume `setSpeakerVolume` `audio_config.speaker.volume` | [System](../devices/cameras/system.md), [Media](../protocols/media.md) |
| `music_player` | camera with music (baby monitors) | `MUSIC_CONFIG` (`getMusicConfig`), `MUSIC_LIST` (`getMusicList`) | `setMusicState` `music.set_music_play_state = {state, songindex}`; `setMusicConfig` `music.config.volume` / `music.config.playmode` | [Cameras](../devices/cameras/README.md) |

### Numbers

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `speaker_volume` | camera, doorbell | `AUDIO` (`audio_config.speaker.volume`) | `setSpeakerVolume` `audio_config.speaker.volume` | [System](../devices/cameras/system.md) |
| `microphone_volume` | camera, doorbell | `AUDIO` (`audio_config.microphone.volume`) | `setMicrophoneVolume` `audio_config.microphone.volume` | [System](../devices/cameras/system.md) |
| `motion_detection_sensitivity` | camera, doorbell | `MOTION_DETECTION` (`motion_detection.motion_det.digital_sensitivity`) | `setDetectionConfig` same path (per lens) | [Detection](../devices/cameras/detection.md) |
| `spotlight_intensity` | camera, doorbell with a white lamp | `WHITE_LAMP_CONFIG` (`getWhitelampConfig`, `image.switch.wtl_intensity_level`), maximum from `WHITE_LAMP_CAPABILITY` | `setWhitelampConfig` same path (per lens) | [Image and light](../devices/cameras/image-and-light.md) |
| `siren_volume` | camera hub | `HUB_SIREN_CONFIG` (`getSirenConfig`, `volume`) | `setSirenConfig` `siren.volume` | [Camera hubs](../devices/camera-hubs.md) |
| `siren_volume` | camera, doorbell with flat alarm settings (battery, hub child) | `ALARM_CONFIG` (`getAlarmConfig`, `siren_volume` or `alarm_volume`) | `setAlarmConfig` `msg_alarm.siren_volume` / `msg_alarm.alarm_volume` | [Alarm](../devices/cameras/alarm.md) |
| `siren_volume` | camera, doorbell with an alarm section | `ALERT_CONFIG` / `ALERT_CONFIG_BASIC` (`getAlertConfig`, `msg_alarm.chn1_msg_alarm_info.alarm_volume`) | `setAlertConfig` whole `msg_alarm.chn1_msg_alarm_info` section | [Alarm](../devices/cameras/alarm.md) |
| `siren_duration` | camera hub | `HUB_SIREN_CONFIG` (`duration`) | `setSirenConfig` `siren.duration` | [Camera hubs](../devices/camera-hubs.md) |
| `siren_duration` | camera, doorbell with flat alarm settings | `ALARM_CONFIG` (`siren_duration` or `alarm_duration`) | `setAlarmConfig` `msg_alarm.siren_duration` / `msg_alarm.alarm_duration` | [Alarm](../devices/cameras/alarm.md) |
| `siren_duration` | camera, doorbell with an alarm section | `ALERT_CONFIG` / `ALERT_CONFIG_BASIC` (`alarm_duration`) | `setAlertConfig` whole section | [Alarm](../devices/cameras/alarm.md) |
| `doorbell_volume` (per paired doorbell) | chime | `CHIME_ALARMS` (`get_chime_alarm_configure`, `<mac>.volume`) | `set_chime_alarm_configure` `{mac, volume}` | [Chimes](../devices/chimes.md) |
| `doorbell_duration` (per paired doorbell) | chime | `CHIME_ALARMS` (`<mac>.duration`) | `set_chime_alarm_configure` `{mac, duration}` (1 to 4 s refused before sending) | [Chimes](../devices/chimes.md) |
| `move_step` (parameter) | camera, doorbell (component `ptz`) | `PRESETS` | none | [Pan and tilt](../devices/cameras/ptz.md) |
| `ring_volume` (parameter) | chime with a ringtone | `CHIME_ALARMS` | none | [Chimes](../devices/chimes.md) |
| `ring_duration` (parameter) | chime with a ringtone | `CHIME_ALARMS` | none | [Chimes](../devices/chimes.md) |

### Selects

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `reboot_time` | camera, doorbell, camera hub (root) | `REBOOT_SCHEDULE` (`getReboot`, `timing_reboot.reboot.time`) | `setReboot` `timing_reboot.reboot` (schedule kept) | [System](../devices/cameras/system.md) |
| `day_night_mode` | camera, doorbell | `LIGHT_FREQUENCY` (`getLightFrequencyInfo`, `image.common.inf_type`) | `setDayNightModeConfig` same path (per lens) | [Image and light](../devices/cameras/image-and-light.md) |
| `night_vision_mode` | camera, doorbell offering night vision modes | `NIGHT_VISION` (`getNightVisionModeConfig`, `image.switch.night_vision_mode`), options from `NIGHT_VISION_CAPABILITY` | `setNightVisionModeConfig` same path (per lens) | [Image and light](../devices/cameras/image-and-light.md) |
| `light_frequency` | camera, doorbell | `LIGHT_FREQUENCY` (`image.common.light_freq_mode`) | `setLightFrequencyInfo` same path (no lens) | [Image and light](../devices/cameras/image-and-light.md) |
| `alarm_mode` | camera, doorbell | first of `ALARM_SOURCES`: `ALERT_CONFIG`, `ALERT_CONFIG_BASIC`, `ALARM_CONFIG`, `ALARM_INFO` | `setAlertConfig` whole section, `setAlarmConfig` flat, or native `set` of the section (oldest firmware) | [Alarm](../devices/cameras/alarm.md) |
| `alarm_sound` | camera, doorbell | same as `alarm_mode`, sound list from the same source | same as `alarm_mode` | [Alarm](../devices/cameras/alarm.md) |
| `siren_sound` | camera hub | `HUB_SIREN_CONFIG` (`siren_type`), options `HUB_SIREN_TYPES` (`getSirenTypeList`) | `setSirenConfig` `siren.siren_type` | [Camera hubs](../devices/camera-hubs.md) |
| `motion_detection_sensitivity` | camera, doorbell | `MOTION_DETECTION` (`motion_detection.motion_det.sensitivity`) | `setDetectionConfig` `motion_detection.motion_det` with word and digital sensitivity (per lens) | [Detection](../devices/cameras/detection.md) |
| `person_detection_sensitivity` | camera, doorbell | `PERSON_DETECTION` (`people_detection.detection.sensitivity`) | `setPersonDetectionConfig` same path, digits 20/50/80 (per lens) | [Detection](../devices/cameras/detection.md) |
| `vehicle_detection_sensitivity` | camera, doorbell | `VEHICLE_DETECTION` | `setVehicleDetectionConfig` (per lens) | [Detection](../devices/cameras/detection.md) |
| `pet_detection_sensitivity` | camera, doorbell | `PET_DETECTION` | `setPetDetectionConfig` (per lens) | [Detection](../devices/cameras/detection.md) |
| `baby_cry_detection_sensitivity` | camera, doorbell | `BABY_CRY_DETECTION` (`getBCDConfig`, `sound_detection.bcd.sensitivity`) | `setBCDConfig` same path (words) | [Detection](../devices/cameras/detection.md) |
| `bark_detection_sensitivity` | camera, doorbell | `BARK_DETECTION` | `setBarkDetectionConfig` | [Detection](../devices/cameras/detection.md) |
| `meow_detection_sensitivity` | camera, doorbell | `MEOW_DETECTION` | `setMeowDetectionConfig` | [Detection](../devices/cameras/detection.md) |
| `glass_break_detection_sensitivity` | camera, doorbell | `GLASS_DETECTION` (`getGlassDetectionConfig`) | `setGlassDetectionConfig` | [Detection](../devices/cameras/detection.md) |
| `tamper_detection_sensitivity` | camera, doorbell | `TAMPER_DETECTION` (`tamper_detection.tamper_det.sensitivity`) | `setTamperDetectionConfig` same path, words (per lens) | [Detection](../devices/cameras/detection.md) |
| `preset` | camera, doorbell (component `ptz`), presets listed, privacy off | `PRESETS` (`getPresetConfig`, `preset.preset`) | `motorMoveToPreset` `preset.goto_preset.id`, no refresh | [Pan and tilt](../devices/cameras/ptz.md) |
| `patrol` | camera, doorbell (component `ptz`), privacy off | `PRESETS` | `cruiseMove` `motor.cruise.coord` or `cruiseStop` `motor.cruise_stop`, no refresh | [Pan and tilt](../devices/cameras/ptz.md) |
| `spotlight_duration` | camera, doorbell with a white lamp | `WHITE_LAMP_CONFIG` (`image.switch.wtl_force_time`) | `setWhitelampConfig` same path (per lens) | [Image and light](../devices/cameras/image-and-light.md) |
| `quick_response` | camera, doorbell with quick responses | `QUICK_RESPONSES` (`getQuickRespList`) | `playQuickResp` `quick_response.play_quick_resp_audio = {id, force}`, no refresh | [Doorbells](../devices/doorbells.md) |
| `lens_linkage` | dual-lens camera | `LENS_LINKAGE` (`getDualCamLinkage`, `dual_cam_linkage.linkage_state`) | `setDualCamLinkage` same path | [Pan and tilt](../devices/cameras/ptz.md) |
| `doorbell_ringtone` (per paired doorbell) | chime | `CHIME_ALARMS` (`<mac>.type`), options `CHIME_ALARM_TYPES` (`get_support_alarm_type_list`) | `set_chime_alarm_configure` `{mac, type}` | [Chimes](../devices/chimes.md) |
| `time_zone` | camera, doorbell, camera hub | `TIMEZONE` (`getTimezone`, `system.basic.zone_id`) | `setTimezone` `system.basic = {timezone: "UTC±hh:mm", zone_id}` | [System](../devices/cameras/system.md) |
| `ring_tone` (parameter) | chime with a ringtone | `CHIME_ALARMS`, options `CHIME_ALARM_TYPES` | none | [Chimes](../devices/chimes.md) |

### Sensors

All sensors are read-only.

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `battery` (device class) | battery powered camera, doorbell | `DEVICE_INFO` (`device_info.basic_info.battery_percent`) | none | [Power](../devices/cameras/power.md) |
| `signal_strength` (device class) | camera, doorbell, camera hub (root) | `CONNECTION` (`getConnectionType`, `rssiValue`) | none | [System](../devices/cameras/system.md) |
| `signal_strength` (device class) | camera, doorbell (child) | `DEVICE_INFO` (`device_info.basic_info.rssi`) | none | [Camera hubs](../devices/camera-hubs.md) |
| `signal_strength` (device class) | chime | `CHIME_INFO` (`rssi`) | none | [Chimes](../devices/chimes.md) |
| `signal_level` | camera, doorbell, camera hub (root) | `CONNECTION` (`rssi`) | none | [System](../devices/cameras/system.md) |
| `signal_level` | chime | `CHIME_INFO` (`signal_level`) | none | [Chimes](../devices/chimes.md) |
| `link_type` | camera, doorbell, camera hub (root) | `CONNECTION` (`link_type`) | none | [System](../devices/cameras/system.md) |
| `ssid` | camera, doorbell, camera hub (root) | `CONNECTION` (`ssid`, Base64) | none | [System](../devices/cameras/system.md) |
| `ssid` | chime | `CHIME_INFO` (`ssid`, Base64) | none | [Chimes](../devices/chimes.md) |
| `sd_card_status` | camera, doorbell, camera hub | `STORAGE` (`getSdCardStatus`, `harddisk_manage.hd_info`) | none | [Storage and recordings](../devices/cameras/storage-and-recordings.md) |
| `sd_card_total_space` | camera, doorbell, camera hub reporting sizes | `STORAGE` | none | [Storage and recordings](../devices/cameras/storage-and-recordings.md) |
| `sd_card_free_space` | same | `STORAGE` | none | [Storage and recordings](../devices/cameras/storage-and-recordings.md) |
| `sd_card_usage` | same | `STORAGE` | none | [Storage and recordings](../devices/cameras/storage-and-recordings.md) |
| `oldest_recording` | camera, doorbell reporting `record_start_time` | `STORAGE` | none | [Storage and recordings](../devices/cameras/storage-and-recordings.md) |
| `last_automatic_reboot` | camera, doorbell, camera hub (root) | `REBOOT_SCHEDULE` (`timing_reboot.reboot.last_reboot_time`) | none | [System](../devices/cameras/system.md) |
| `last_alert` | camera, doorbell | `LAST_ALARM` (`system.last_alarm_info.last_alarm_time`) | none | [Detection](../devices/cameras/detection.md) |

### Sirens

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `siren` | camera hub | `HUB_SIREN_STATUS` (`getSirenStatus` with `{"siren": {}}`, `status`) | `setSirenStatus` `siren.status = on/off`; read again when the duration ends | [Camera hubs](../devices/camera-hubs.md) |
| `siren` | camera, doorbell | `ALARM_CONFIG` or the other `ALARM_SOURCES` (existence), `SIREN_STATUS` (`getSirenStatus` with `{"msg_alarm": {}}`) | `setSirenStatus` `msg_alarm.status`, or native `do` `msg_alarm.manual_msg_alarm.action = start/stop` (assumed state) | [Alarm](../devices/cameras/alarm.md) |

### Switches

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `privacy_mode` | camera, doorbell | `LENS_MASK` (`getLensMaskConfig`, `lens_mask.lens_mask_info.enabled`) | `setLensMaskConfig` same path | [Image and light](../devices/cameras/image-and-light.md) |
| `led` | camera, doorbell, camera hub (component `led`) | `LED` (`getLedStatus`, `led.config.enabled`) | `setLedStatus` same path | [Image and light](../devices/cameras/image-and-light.md) |
| `led` | chime | `CHIME_INFO` (`led_off`, reversed) | `set_led_off` | [Chimes](../devices/chimes.md) |
| `hdr` | camera, doorbell offering HDR (`VIDEO_CAPABILITY`) | `VIDEO_QUALITIES` (`getVideoQualities`, `video.main.hdr`) | `setHDR` `video.set_hdr = {hdr, secname: main}` | [Image and light](../devices/cameras/image-and-light.md) |
| `diagnose_mode` | camera, doorbell, camera hub (root) | `DIAGNOSE_MODE` (`getDiagnoseMode`, `system.sys.diagnose_mode`) | `setDiagnoseMode` same path | [System](../devices/cameras/system.md) |
| `privacy_zones` | camera, doorbell | `PRIVACY_ZONES` (`getCoverConfig`, `cover.cover.enabled`) | `setCoverConfig` same path | [Image and light](../devices/cameras/image-and-light.md) |
| `notifications` | camera, doorbell | `NOTIFICATIONS` (`getMsgPushConfig`, `msg_push.chn1_msg_push_info.notification_enabled`) | `setMsgPushConfig` same path | [System](../devices/cameras/system.md) |
| `rich_notifications` | camera, doorbell | `NOTIFICATIONS` (`rich_notification_enabled`) | `setMsgPushConfig` same path | [System](../devices/cameras/system.md) |
| `motion_detection` | camera, doorbell (root) | `MOTION_DETECTION` (`motion_detection.motion_det.enabled`) | `setDetectionConfig` same path (per lens) | [Detection](../devices/cameras/detection.md) |
| `motion_detection` | camera, doorbell (child) | `MOTION_DETECTION` | `setDetectionConfig` with the sensitivity next to the position | [Detection](../devices/cameras/detection.md) |
| `person_detection` | camera, doorbell | `PERSON_DETECTION` (`people_detection.detection.enabled`) | `setPersonDetectionConfig` (per lens) | [Detection](../devices/cameras/detection.md) |
| `vehicle_detection` | camera, doorbell | `VEHICLE_DETECTION` | `setVehicleDetectionConfig` (per lens) | [Detection](../devices/cameras/detection.md) |
| `pet_detection` | camera, doorbell | `PET_DETECTION` | `setPetDetectionConfig` (per lens) | [Detection](../devices/cameras/detection.md) |
| `baby_cry_detection` | camera, doorbell | `BABY_CRY_DETECTION` (`sound_detection.bcd.enabled`) | `setBCDConfig` | [Detection](../devices/cameras/detection.md) |
| `bark_detection` | camera, doorbell | `BARK_DETECTION` | `setBarkDetectionConfig` | [Detection](../devices/cameras/detection.md) |
| `meow_detection` | camera, doorbell | `MEOW_DETECTION` | `setMeowDetectionConfig` | [Detection](../devices/cameras/detection.md) |
| `glass_break_detection` | camera, doorbell | `GLASS_DETECTION` | `setGlassDetectionConfig` | [Detection](../devices/cameras/detection.md) |
| `tamper_detection` | camera, doorbell | `TAMPER_DETECTION` (`tamper_detection.tamper_det.enabled`) | `setTamperDetectionConfig` (per lens) | [Detection](../devices/cameras/detection.md) |
| `line_crossing_detection` | camera, doorbell | `LINE_CROSSING_DETECTION` (`linecrossing_detection.detection.enabled`) | `setLinecrossingDetectionConfig` (per lens) | [Detection](../devices/cameras/detection.md) |
| `lens_distortion_correction` | camera, doorbell | `IMAGE` (`getLdc`, `image.switch.ldc`) | `setLdc` same path (per lens) | [Image and light](../devices/cameras/image-and-light.md) |
| `flip` | camera, doorbell (root) | `IMAGE` (`image.switch.flip_type`) | `setLdc` `image.switch.flip_type` (per lens) | [Image and light](../devices/cameras/image-and-light.md) |
| `flip` | camera, doorbell (child) | `ROTATION` (`getRotationStatus`, `image.switch.flip_type`) | `setRotationStatus` same path | [Image and light](../devices/cameras/image-and-light.md) |
| `recording` | camera, doorbell | `RECORD_PLAN` (`getRecordPlan`, `record_plan.chn1_channel.enabled`) | `setRecordPlan` same path | [Storage and recordings](../devices/cameras/storage-and-recordings.md) |
| `record_audio` | camera, doorbell | `AUDIO` (`audio_config.record_audio.enabled`) | `setRecordAudio` same path | [System](../devices/cameras/system.md) |
| `microphone` | camera, doorbell | `AUDIO` (`audio_config.microphone.mute`, reversed) | `setMicrophoneVolume` `audio_config.microphone.mute` | [System](../devices/cameras/system.md) |
| `noise_cancellation` | camera, doorbell | `AUDIO` (`audio_config.microphone.noise_cancelling`) | `setMicrophoneVolume` same path | [System](../devices/cameras/system.md) |
| `motion_tracking` | camera, doorbell (component `targetTrack`) | `TARGET_TRACK` (`getTargetTrackConfig`, `target_track.target_track_info.enabled`) | `setTargetTrackConfig` same path | [Pan and tilt](../devices/cameras/ptz.md) |
| `track_people`, `track_vehicles`, `track_pets` | camera, doorbell | `SMART_TRACK` (`getSmartTrackConfig`, `smart_track.smart_track_info.<people/vehicle/pet>_enabled`) | `setSmartTrackConfig` same path | [Pan and tilt](../devices/cameras/ptz.md) |
| `linked_tracking_people`, `linked_tracking_vehicles`, `linked_tracking_pets` | dual-lens camera whose `LINKAGE_CAPABILITY` lists the target | `LINKAGE_TARGETS` (`readLinkageTargetSetting`, `dual_cam_linkage.<target>_enabled`) | `modifyLinkageTargetSetting` `dual_cam_linkage.modify_linkage_target_setting.<target>_enabled` | [Pan and tilt](../devices/cameras/ptz.md) |
| `preset_patrol` | camera, doorbell (component `ptz`) | `PATROL` (`getPatrolAction`, `patrol.patrol.action`) | `setPatrolStatus` `patrol.set_patrol_status.value` | [Pan and tilt](../devices/cameras/ptz.md) |
| `auto_update` | camera, doorbell, camera hub (root) | `AUTO_UPGRADE` (`getFirmwareAutoUpgradeConfig`, `auto_upgrade.common.enabled`) | `setFirmwareAutoUpgradeConfig` `auto_upgrade.common = {enabled, random_range: 120}` | [System](../devices/cameras/system.md) |
| `auto_reboot` | camera, doorbell, camera hub (root) | `REBOOT_SCHEDULE` (`timing_reboot.reboot.enabled`) | `setReboot` with the schedule kept | [System](../devices/cameras/system.md) |
| `alarm_trigger` (per alarm event type; `alarm_trigger_motion`, `alarm_trigger_person` for known types) | camera, doorbell | `ALERT_EVENT_TYPES` (`getAlertEventType`, `msg_alarm.msg_alarm_type`) | `setAlertEventType` with the whole list | [Alarm](../devices/cameras/alarm.md) |
| `doorbell_ring` (per paired doorbell) | chime | `CHIME_ALARMS` (`<mac>.on_off`) | `set_chime_alarm_configure` `{mac, on_off}` | [Chimes](../devices/chimes.md) |

### Updates

| Key | Kinds | Reads | Sends | Device document |
| --- | --- | --- | --- | --- |
| `firmware` (device class) | camera, doorbell, camera hub | `FIRMWARE_LATEST` (`getCloudConfig`, `cloud_config.upgrade_info`), `FIRMWARE_STATUS` (`getFirmwareUpdateStatus`) | `checkFirmwareVersionByCloud` `cloud_config.check_fw_version = "null"` daily; install: native `do` `cloud_config.fw_download = "null"` | [System](../devices/cameras/system.md) |
| `firmware` (device class) | chime | `CHIME_LATEST_FW` (`get_latest_fw`), `CHIME_FW_DOWNLOAD` (`get_fw_download_state`) | none | [Chimes](../devices/chimes.md) |

## Feature status

| Feature | Status |
| --- | --- |
| KLAP transport | Implemented |
| Camera passthrough transport (digest login and plain-hash login) | Implemented |
| TPAP transport (SPAKE2+, AES-128-CCM) | Implemented |
| XOR protocol of the first Kasa generation | Not implemented |
| AES transport with RSA key exchange of older smart-dialect devices | Not implemented |
| UDP discovery probe with HTTP fallback, scheme change detection and re-probe | Implemented |
| Batched requests, hub relay, paged lists, refusal backoff | Implemented |
| Media session: snapshot, thumbnail, recording download, talk | Implemented |
| Media session live preview (`async_live`) | Partially implemented: present in the client, not used by the Home Assistant layer, which plays live video over RTSP |
| Recording listing and playback through the media browser | Implemented |
| ONVIF clock reading and setting | Implemented |
| ONVIF pull-point detection events | Implemented |
| Ring announcements on UDP 20005 | Implemented |
| Config flow: manual, DHCP discovery, reauthentication, reconfiguration, options | Implemented |
| Camera hub children (cameras and doorbells) | Implemented |
| Smart hubs (H100, KH100) and their children, and non-camera children of camera hubs | Not implemented |
| Firmware installation | Partially implemented: installed on camera-dialect devices; a chime only reports the offered version and download progress |
| Entity actions `save_preset`, `delete_preset`, `set_record_plan` | Implemented |
| Clock synchronisation option and button | Implemented |
| Repair issue for ONVIF failures | Implemented |
| Diagnostics with redaction | Implemented |
| Automation conditions and triggers of its own | Not implemented (none are needed; `quality_scale.yaml` marks `docs-conditions` and `docs-triggers` exempt) |

## Unconfirmed points

- Unconfirmed: which ONVIF topics each firmware actually sends. `ONVIF_TOPICS` in `client/onvif.py` also maps `tns1:RuleEngine/MyRuleDetector/*` and `tns1:UserAlarm/IVA/HumanShapeDetect`, which no Tapo firmware is established to send. A capture of `PullMessages` answers from cameras with each detection enabled would confirm or remove them.
- Unconfirmed: whether a KLAP device wraps its signed 32-bit request counter around at 2^31. The client ends the session before; a long-running session capture would tell.
- Unconfirmed: how the probe classifies smart locks and infrared hubs (family name and encryption scheme announced at discovery). They are refused either way (scheme other than KLAP, or `device_kind` without `CHIME`); a discovery answer from each would confirm which refusal applies.
- Unconfirmed: that every smart hub of the H100 family announces KLAP. The refusal of these hubs relies on `device_kind` in the smart dialect, which applies whatever the scheme.
