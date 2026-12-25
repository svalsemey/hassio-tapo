# Media: RTSP streams, media session and recordings

This document describes how Tapo cameras, doorbells and camera hubs deliver
video, audio, snapshots and recordings, and how the integration uses each
path. It covers every lensed device of the camera dialect: the C1xx, C2xx,
C3xx, C4xx, C5xx and C6xx cameras (single and dual lens, mains and battery
powered), the D1xx and D2xx doorbells, the TC and TD series, and the H200
family camera hubs with the cameras and doorbells paired with them. Kasa
cameras of the legacy IOT family (KC and EC series) use another protocol and
are out of scope; see [the device catalogue](../devices/README.md).

The control channel that carries the recordings search is described in
[camera-channel.md](camera-channel.md) and [requests.md](requests.md); the
ONVIF service on port 2020, used for detections, in [events.md](events.md).
The device-side settings around recordings (memory card, recording plan) are
in [storage-and-recordings.md](../devices/cameras/storage-and-recordings.md),
and the code organisation in [architecture.md](../integration/architecture.md).

## Overview of the media paths

| Path | Transport and port | Credentials | Served by | Carries |
|---|---|---|---|---|
| RTSP | RTSP over TCP 554 (RTP over TCP or UDP) | Camera account created in the Tapo app | Mains powered cameras and doorbells reached directly | Live video and microphone, high and standard definition, per lens |
| Media session | Plain TCP 8800, HTTP-like multipart, AES-128-CBC payloads | User `admin` with the TP-Link account password | Every camera and doorbell (mains and battery), and camera hubs for their children | Snapshots, recording thumbnails, recording download, playback, live preview, speaker (talk) |
| Recordings search | Control channel, HTTPS 443 | Control login | Devices with the `playback` component and a memory card | Days with recordings, recordings of a day |
| ONVIF | HTTP 2020 | Camera account | Mains powered cameras and doorbells | Detections, clock (see [events.md](events.md)) |

### Which device offers which path

| Device | RTSP | ONVIF | Media session | Recordings search | Integration status |
|---|---|---|---|---|---|
| Mains camera or doorbell reached directly (C100, C200, C210, C220, C520WS, D130…) | Yes | Yes | Yes | Yes, with a memory card | Supported |
| Dual-lens camera (C246D…) | Yes, four paths | Yes | Yes | Yes | Supported |
| Battery camera or doorbell reached directly (C410, C425, C460, D210, D230…) | No | No | Yes, wakes the device | Yes | Supported (stills, recordings, speaker; no live video) |
| Hybrid doorbell (D235, D260) | On battery, no; wired and always on, yes on a D235 from firmware 1.1.14 (Unconfirmed: the D260) | No on battery; Unconfirmed when wired and always on (a D235 on 1.2.3 was found without it) | Yes | Yes | Supported: as a battery device on battery, as a mains device wired and always on |
| Camera or doorbell paired with a camera hub | No | No | Yes, through the hub | Yes, through the hub | Supported (stills, recordings, speaker; no live video) |
| Camera hub (H200 family) | No video of its own | No | Relays for its children | Relays for its children | Supported |

A device is classed as battery powered when it lists the `battery` component,
reports `battery_percent`, or reports `power` as `BATTERY`, unless its
`power` or `power_mode` contains `ALWAYS` (a hybrid doorbell kept awake on
its wiring, `W-ALWAYS-ON` or `wired_always_on`)
(`custom_components/tapo_kasa/client/device.py`, `_battery_powered`). The property
`TapoKasaDeviceInfo.streams` in `custom_components/tapo_kasa/client/models.py`
is true only for a lensed device (camera or doorbell) that is not battery
powered; the camera platform adds the condition that the device is reached
directly, not through a hub (`custom_components/tapo_kasa/camera.py`,
`_streams`).

A D235 wired and always on serves RTSP from firmware 1.1.14 on. Unconfirmed:
whether a D260 does, and whether a hybrid doorbell wired and always on
serves ONVIF; a diagnostics file of such a doorbell with the camera account
set, and a test of ports 554 and 2020 on it, would confirm it.

## RTSP

### Address and paths

The address is `rtsp://<user>:<password>@<host>:554/<path>`. There is no
RTSPS. The paths are the same on every model:

| Path | Stream | `TapoKasaStream` member | Camera entity key | Enabled by default |
|---|---|---|---|---|
| `stream1` | Main lens, high definition (main stream) | `HD` | `camera` (main entity, `name=None`) | Yes |
| `stream2` | Main lens, standard definition (sub stream) | `SD` | `sd_stream` | No |
| `stream6` | Second lens, high definition | `SECOND_HD` | `second_lens` | Yes |
| `stream7` | Second lens, standard definition | `SECOND_SD` | `second_lens_sd_stream` | No |

The second lens is the fixed (wide) or telephoto lens of a dual-lens camera.
A single-lens camera serves only `stream1` and `stream2`. The members live in
`custom_components/tapo_kasa/client/stream.py` (`TapoKasaStream`, `RTSP_PORT`
= 554).

### Account

RTSP takes the camera account the user creates per device in the Tapo app
(Device settings, Advanced settings, Camera account). It is neither the
TP-Link cloud account nor the administrator the control channel logs in as.
A device without a camera account refuses every RTSP session. The user name
is case-sensitive. The same account serves ONVIF.

The integration keeps the account in the config entry data as
`CONF_STREAM_USERNAME` and `CONF_STREAM_PASSWORD`
(`custom_components/tapo_kasa/const.py`), and reads it with
`stream_credentials` (`custom_components/tapo_kasa/events.py`), which returns
`None` unless both are set.

### URL encoding of the account

`rtsp_url` (`custom_components/tapo_kasa/client/stream.py`) percent-encodes
the user name and the password in full (`quote(..., safe='')`): every byte
outside letters, digits and `_.-~` becomes `%XX`, a space becomes `%20`, and
`:`, `@` and `/` cannot break the address. An IPv6 host is written between
brackets.

Unconfirmed: some firmware decodes form encoding only, where a space is
`+`. Whether every firmware decodes `%20` the same way would be
confirmed by an RTSP session with a camera account whose password contains a
space, on several firmware versions.

### Codecs and resolutions

| Element | Observed values |
|---|---|
| Video codec | H.264 on most models; H.265 (HEVC) on the 4K models such as the C560WS |
| Main stream resolution | The sensor resolution: 1920x1080 on the 1080p models, 2560x1440 on the 2K models (seen on a C320WS V2 1.6.5), 3840x2160 on the 4K models |
| Sub stream resolution | Reduced resolution. Unconfirmed: the exact size per model (640x360 and 1280x720 are the likely values); an RTSP probe of `stream2` on each model would confirm it |
| Audio | G.711 A-law, 8 kHz mono, in 20 ms bursts whose timing is irregular |
| Timestamps | RTP timestamps jump; a player that trusts them stalls or drifts |

The stream settings are read on the control channel: `getVideoQualities`
with `{"video":{"name":["main"]}}` gives the settings of the main stream
(`video.main`, including `hdr`), and `getVideoCapability` with
`{"video_capability":{"name":["main","minor"]}}` the resolutions, codecs and
rates the main and sub streams accept (`hdrs` lists whether HDR exists).
The integration reads both (`VIDEO_QUALITIES`, `VIDEO_CAPABILITY` in
`custom_components/tapo_kasa/client/catalog.py`) for its `hdr` switch only;
see [system.md](../devices/cameras/system.md) and
[image-and-light.md](../devices/cameras/image-and-light.md).

The quality of the main stream can be changed on some firmware through the
generic `set` method with `{"video": {"main": {"quality": "5"}}}` (values
`"1"` to `"5"`, listed by `getVideoCapability` as `qualitys`); see
[system.md](../devices/cameras/system.md). RTSP keeps working at the same
resolution afterwards. Unconfirmed: seen on a C320WS V2 on 1.6.5 only;
the same write on other models would confirm it. The integration does not
change the stream quality.

### Sessions, limits and transport

- A device serves a few RTSP sessions at a time. Viewers beyond that are
  refused with `401 Unauthorized` or `500 Internal Server Error`, or receive
  an almost empty image (a 26-byte body was seen).
- `SETUP` is answered `406 Not Acceptable` when the same client already
  holds a session on the device.
- The camera account must be the one of the device; a camera whose `stream2`
  kept answering `400 Bad Request` worked again once the account was created
  anew in the Tapo app.
- Some cameras drop frames over RTP/TCP; others lose packets over UDP. The
  transport is a matter of the network between the device and the player.

Unconfirmed: the exact number of sessions per model. Opening sessions one by
one with a plain RTSP client until the refusal would confirm it.

### Devices without RTSP

Battery cameras and doorbells sleep between detections and never open port
554, even when they list a `video` component. Cameras and doorbells paired
with a camera hub are reached through the hub and have no RTSP either. Their
live video only exists through the media session (`preview`, see below).

### How the integration uses RTSP

`custom_components/tapo_kasa/camera.py`, `TapoKasaCamera`
(`PARALLEL_UPDATES` = 1):

- An entry that holds a camera account uses `_ACCOUNT_CAMERAS`: the four
  streaming cameras of the table above, created for a mains device reached
  directly (`_streams`, `_streams_second_lens`), plus `_STILL_CAMERA` (key
  `camera`, stills only) for a lensed device that serves no stream. An entry
  without a camera account uses `_CAMERAS`: the still-only camera for every
  lensed device.
- `stream_source` returns `rtsp_url(host, account, path)`; it is built on
  demand and never logged nor kept.
- `stream_options` set the RTSP transport from the entry option
  `CONF_RTSP_TRANSPORT` (`tcp`, `udp`, `udp_multicast` or `http`,
  `TapoKasaRtspTransport`, default `DEFAULT_RTSP_TRANSPORT` = `tcp`) and
  `CONF_USE_WALLCLOCK_AS_TIMESTAMPS` = `True` against the jumping
  timestamps.
- Supported features: `CameraEntityFeature.STREAM` for the streaming
  cameras, and `ON_OFF` when the privacy mode setting is reported (on means
  the lens is not masked).
- The stream integration of Home Assistant plays the source, and offers it to
  a WebRTC provider when one is set up. No transcoding is done by the
  integration.

Status: live video over RTSP is **Implemented** for mains cameras and
doorbells reached directly. Live video for battery devices and hub children
is **Not implemented** (it would need the media session `preview`).

## Media session on TCP 8800

The media service runs on TCP port 8800 (`MEDIA_PORT` in
`custom_components/tapo_kasa/client/const.py`) of every camera, doorbell and
camera hub. It is plain TCP without TLS; the payloads are encrypted with
AES-128-CBC under a key derived from the account password. One TCP
connection carries one login and then a sequence of multipart parts in both
directions. The client is `TapoKasaMediaSession` in
`custom_components/tapo_kasa/client/media.py`.

### Opening the connection

The client writes an HTTP/1.1 request head and no body:

```http
POST /stream HTTP/1.1
Content-Type: multipart/mixed;boundary=--client-stream-boundary--
Connection: keep-alive
Content-Length: -1

```

- The path is always `/stream`.
- `Content-Length: -1` announces an unbounded body: the multipart parts
  follow on the same connection for as long as it stays open.
- For a camera or doorbell paired with a camera hub, the request goes to the
  hub and the request line carries a query, and the head an extra header
  (see [Hub children](#hub-children)).

### Login: HTTP digest with a hashed password

**Round 1.** The device answers the head with a challenge:

```http
HTTP/1.1 401 Unauthorized
WWW-Authenticate: Digest realm="TP-LINK IP-Camera", qop="auth", nonce="a1b2c3d4e5f60718a1b2c3d4e5f60718", opaque="64943214654649846565646421", encrypt_type="3"

```

| Parameter | Meaning |
|---|---|
| `realm` | `TP-LINK IP-Camera` on most devices, `TP-Link IP-Camera` on a C500 on 1.3.5; a client echoes it as received (`_authorization` does) |
| `algorithm` | `MD5` on cameras (a C500 on 1.3.5 names it); `SHA-256` on a camera hub that serves the request shape of [Recordings stored on a camera hub](#recordings-stored-on-a-camera-hub) (an H200 on 1.7.5). The integration does not read it and always answers with MD5 |
| `qop` | `auth` |
| `nonce` | 32 hexadecimal characters, new per connection |
| `opaque` | Echoed back when present |
| `encrypt_type` | `3` announces that the secret is the SHA-256 form of the password; absent otherwise |

The status lines are not always HTTP/1.1: a C500 on 1.3.5 answers
`HTTP/1.0 401 Unauthorized`, with a `Server: Streamd` header. Some firmware
sends a body `HTTP ERROR 401` after the head without announcing it with
`Content-Length`; those bytes then precede the next status line. The
integration's `_status` skips everything before `HTTP/` when it reads a
status line, and accepts any HTTP version there.

**Hashed password.** The secret is a hash of the **TP-Link account
password** (the cloud account the device is bound to), written in upper-case
hexadecimal:

| Challenge | Secret |
|---|---|
| `encrypt_type="3"` | `upper(hex(SHA-256(password)))`, 64 characters |
| no `encrypt_type` | `upper(hex(MD5(password)))`, 32 characters |

The media port always takes the account password, whatever user and password
the control channel was given; the user name of the digest is always
`admin` (`_USERNAME`).

Some firmware (a C410 on 1.3.5) announces `encrypt_type="3"` yet only accepts
the MD5 form. A refused secret cannot be retried on the same connection, so
the integration (`_async_connect`, `_async_login`) tries the SHA-256 form,
and after a `401` opens a new connection and answers its new challenge with
the MD5 form. The last refusal raises `TapoKasaAuthError`.

**Round 2.** The client sends the same head again on the same connection,
with an `Authorization` header computed as in RFC 2617 with `qop=auth`:

```text
HA1      = MD5("admin:" realm ":" secret)            lower-case hex
HA2      = MD5("POST:/stream")                       lower-case hex
response = MD5(HA1 ":" nonce ":00000001:" cnonce ":auth:" HA2)
```

```http
Authorization: Digest username="admin",realm="TP-LINK IP-Camera",uri="/stream",algorithm=MD5,nonce="a1b2c3d4e5f60718a1b2c3d4e5f60718",nc=00000001,cnonce="<48 hexadecimal characters>",qop=auth,response="<32 hexadecimal characters>",opaque="64943214654649846565646421"
```

- `uri` is `/stream`, without the query a hub child's request line
  carries; `HA2` covers the same text. The newer request shape of camera
  hubs differs: its challenge names `algorithm="SHA-256"` and its `uri`
  covers the query (see
  [Recordings stored on a camera hub](#recordings-stored-on-a-camera-hub)).
- `nc` is always `00000001`: each connection logs in once.
- The integration draws `cnonce` as 24 random bytes in hexadecimal
  (`token_hex(24)`).
- `opaque` is appended only when the challenge had one.
- A challenge value that is not printable ASCII is refused
  (`_challenge`), as it would be written back into the header.

**Acceptance.** The device answers:

```http
HTTP/1.1 200 OK
Content-Type: multipart/mixed;boundary=--device-stream-boundary--
Key-Exchange: username="admin" nonce="c0ffee00c0ffee00c0ffee00c0ffee00"

```

| Header | Content |
|---|---|
| `Key-Exchange` | Mandatory. `username` is the account name used to derive the vector; `nonce` (32 hexadecimal characters) is the key nonce, different from the digest nonce |
| `Content-Type` | Names the boundary of the device's parts; `--device-stream-boundary--` when absent |

| Answer to round 2 | Meaning | Integration |
|---|---|---|
| `200` with `Key-Exchange` | Logged in | Connection kept |
| `401` | Secret refused | Next password form on a new connection, `TapoKasaAuthError` after the last |
| Any other status, or `200` without a usable `Key-Exchange` | Unexpected | `TapoKasaResponseError` |
| Round 1 answered `200` without a challenge | Seen on a C101 on 1.5.7 provisioned without a cloud account | `TapoKasaResponseError` (not handled) |

Unconfirmed: the C101 case was seen on one device only. Whether such a device
then sends unencrypted parts, and how a client should log in to it, would be
confirmed by a capture of a device set up without a cloud account.

### Payload encryption

Once logged in, both sides derive:

```text
key = MD5(key_nonce ":" secret)        16 raw bytes
iv  = MD5(username ":" key_nonce)      16 raw bytes
```

`secret` is the hashed password form the login accepted, `key_nonce` and
`username` come from `Key-Exchange` (`_media_cipher`, `_key_exchange`). The
body of every part marked `X-If-Encrypt: 1` is AES-128-CBC with PKCS#7
padding, each body encrypted on its own with the same key and the same
vector (the chaining restarts at every part). The integration decrypts with
`aes_cbc_decrypt` (`custom_components/tapo_kasa/client/crypto.py`):

- a body that is empty or whose length is not a multiple of 16 raises
  `TapoKasaResponseError`;
- a padding that does not check out means the key is wrong, that is, the
  password does not match: `TapoKasaAuthError`.

**Encryption with a device secret.** A `Key-Exchange` with
`username="none"` announces media encrypted with a fixed secret of the
firmware instead of the password. The firmware secret is the text
`TPL075526460603`: `key = MD5(key_nonce ":TPL075526460603")` and
`iv = MD5("none:" key_nonce)`. The integration derives this key:
`_key_exchange` in `custom_components/tapo_kasa/client/media.py` takes the
secret `FIRMWARE_SECRET` (`client/const.py`) in place of the hashed password
when the key exchange names the account `none` (`_NO_ACCOUNT`), and the
hashed password accepted at login for any other account; the key and the
vector come from `_media_cipher` either way. A padding that does not check
out raises `TapoKasaAuthError` with either secret. Status: **Implemented**.

Unconfirmed: which firmware and settings make a device announce `none`; a
capture of such a key exchange would tell.

### Multipart framing

After the login, the connection carries parts. A part is a delimiter line, a
head of header lines, an empty line, then a body whose exact length the
`Content-Length` header gives.

**Parts sent by the client** (`_part`). The delimiter is `--` followed by the
client boundary, that is `----client-stream-boundary--`. Lines end with CRLF.

| Part | Headers, in order | Body | Trailing CRLF after the body |
|---|---|---|---|
| Request | `Content-Type: application/json`, `Content-Length`, `X-Data-Window-Size` | Compact JSON request | Yes |
| Speaker audio | `Content-Type: audio/mp2t`, `X-If-Encrypt: 0`, `X-Session-Id`, `Content-Length` | MPEG-TS packets, unencrypted | No |
| Acknowledgement | `X-Session-Id`, `X-Data-Received`, `Content-Length` | `{"type":"notification","params":{"event_type":"stream_sequence"}}` | No |

Example of a request part (CRLF line ends, the body on one line):

```text
----client-stream-boundary--
Content-Type: application/json
Content-Length: 189
X-Data-Window-Size: 50

{"type":"request","seq":1001,"params":{"download":{"client_id":5,"channels":[0],"media_type":3,"start_time":"1767225600","player_id":"0f1e2d3c-4b5a-4968-8776-655443322110"},"method":"get"}}
```

An acknowledgement part is, byte for byte (CRLF line ends, no CRLF after the
body, `7` being the stream id and `50` the sequence acknowledged):

```text
----client-stream-boundary--
X-Session-Id: 7
X-Data-Received: 50
Content-Length: 65

{"type":"notification","params":{"event_type":"stream_sequence"}}
```

**Parts sent by the device.** The device writes a delimiter line, `--`
followed by its boundary, then a head ended by an empty line, then the body:

| Header | Values | Meaning |
|---|---|---|
| `Content-Type` | `application/json`, `video/mp2t`, `image/jpeg` | Kind of body |
| `Content-Length` | Decimal | Exact length of the body |
| `X-If-Encrypt` | `0` or `1` | Whether the body is encrypted |
| `X-Session-Id` | Text or number | Stream the part belongs to; may be absent on JSON parts, whose `params.session_id` then names it |
| `X-Data-Sequence` | Decimal | Sequence number of a data part, used for acknowledgements |

The integration (`_async_read`) skips whatever precedes the boundary,
reads the head up to the empty line, reads exactly `Content-Length` bytes,
decrypts when `X-If-Encrypt` is `1`, and parses a JSON body. The stream id is
taken from `params.session_id` of a JSON body first, then from
`X-Session-Id`.

The device's delimiter line is the boundary prefixed with `--`, that is
`----device-stream-boundary--`, as for the parts of the client. The
integration searches for the boundary text inside the line, which matches
it.

### Requests, responses and notifications

A request is a JSON object written without spaces:

```json
{"type":"request","seq":1001,"params":{"<method>":{...},"method":"get"}}
```

- `<method>` names the operation: `download`, `playback`, `preview` or
  `talk`. `params.method` is always `"get"`.
- `seq` is chosen by the client and repeated in the response, which routes
  it. The integration starts at a random value in 1000–32767 and increments
  it, wrapping inside that range (`_FIRST_SEQ`, `_SEQ_SPAN`).
- `X-Data-Window-Size` of the request part sets the acknowledgement window
  of the stream it opens.

The device answers with a JSON part:

```json
{"type":"response","seq":1001,"params":{"error_code":0,"session_id":"7"}}
```

A refusal carries a non-zero `params.error_code` (or, on some firmware, a
top-level `error_code`); the integration raises `TapoKasaDeviceError` with
that code (`_check`). A response without a stream id raises
`TapoKasaResponseError`. Parts that arrive before the response, for example
the tail of an earlier stream, are skipped.

The data of the stream follows as parts tagged with the stream id. A finite
stream (snapshot, thumbnail, download) ends with a notification, which may
carry no stream id:

```json
{"type":"notification","params":{"event_type":"stream_status","status":"finished"}}
```

**Acknowledgements.** The device numbers its data parts in
`X-Data-Sequence`. When a sequence number is a multiple of the window
(`0` included), the client sends an acknowledgement part with
`X-Data-Received: <sequence>`. Unconfirmed: that a device stops sending
once a whole window is left unacknowledged; a download run without
acknowledgements would confirm it.

**Codes.**

| Code | Meaning | Integration |
|---|---|---|
| `-52405` | Too many requests | Busy: always raised, also for a thumbnail |
| `-52407` | Too many clients on the media port | Busy, as above |
| `-52417` | Playback session occupied | Busy, as above |
| `-52435` | Playback sessions full | Busy, as above |
| any other | Refused request (a thumbnail that does not exist, an invalid time) | Raised, except for a thumbnail, which gives no image |

The busy codes are `MEDIA_BUSY_CODES` in
`custom_components/tapo_kasa/client/const.py`. A refused password is never
taken as a refusal of an image: it is raised for a thumbnail as well. The
speaker media player turns a busy code into the translated error
`media_player_busy` (a device that cannot serve the speaker next to its
other streams).

### Channels

A connection is bound to the media type of its first request: a later
request of another media type on the same connection is not served. The integration
keeps one `_Channel` per kind of stream and opens a new connection when the
kind changes (`_async_link`).

| Channel (`_Channel`) | Request member | Hub child `type` | Window | Ends with `finished` |
|---|---|---|---|---|
| `_SNAPSHOT` | `download`, `media_type` 3 | `sdvod` | 50 | Yes |
| `_THUMBNAIL` | `download`, `media_type` 2 | `sdvod` | 50 | Yes |
| `_DOWNLOAD` | `download`, `media_type` 0 | `sdvod` | 200 | Yes |
| `_LIVE` | `preview` | `video` | 50 | No |
| `_TALK` | `talk` | `video` | 500 | No |

The windows are those the Tapo app uses.

The `client_id` of the `download` requests is the playback client
identifier the control channel gives (`getUserID`, see
[Recordings search](#recordings-search)); `player_id` is a random UUID the
integration draws once per session (`TapoKasaMediaSession._player`).

### Snapshot

```json
{"type":"request","seq":1002,"params":{"download":{"client_id":5,"channels":[0],"media_type":3,"start_time":"1767225600","player_id":"0f1e2d3c-4b5a-4968-8776-655443322110"},"method":"get"}}
```

| Member | JSON type | Value |
|---|---|---|
| `client_id` | integer | Playback client identifier from `getUserID` |
| `channels` | array of integers | `[0]`: the main lens |
| `media_type` | integer | `3`: live snapshot |
| `start_time` | string | Current Unix time in seconds; the device ignores it |
| `player_id` | string | Client identity, a UUID |

The device answers with a response, one `image/jpeg` part (encrypted or not
as `X-If-Encrypt` says), then `finished`. The image is 640x360 whatever the
streams are set to (seen on a C246D and a C510W), and takes about 0.1 to
0.2 s on a mains camera. A battery device wakes up for it, which takes
longer and costs battery.

Integration: `TapoKasaMediaSession.async_snapshot(user_id=...)` returns the
last JPEG received before `finished`; no image raises
`TapoKasaResponseError`. Status: **Implemented** (camera stills, see
[Camera stills](#camera-stills)).

Unconfirmed: whether `channels` `[1]` gives a still of the second lens of a
dual-lens camera. The integration always asks `[0]` and lets the second-lens
cameras take their stills from their RTSP stream.

Unconfirmed: a C200 on 1.3.17 does not answer the snapshot request within
4 s, while a frame of its RTSP stream comes in about 0.3 s; repeated
snapshot requests to such a device would confirm it.

### Recording thumbnail

```json
{"download":{"client_id":5,"channels":[0],"media_type":2,"start_time":"1797681600","player_id":"0f1e2d3c-4b5a-4968-8776-655443322110"},"method":"get"}
```

`media_type` 2 with `start_time` set to the start of a recording, as the
recordings search lists it (a string of Unix seconds). The device keeps an
image (640x360, about 0.2 s) for **detection recordings only**. For a
continuous recording (`video_type` 1) the device accepts the request and
then stays silent until the client gives up.

Integration: `async_thumbnail(start, user_id=...)` returns the JPEG, or
`None` when the device stays silent for the time limit or refuses the
request for a reason other than being busy; a busy code and a refused
password are raised. The recording view only asks for a thumbnail when
`has_thumbnail` is true (`video_type` known and not 1). Status:
**Implemented**.

### Recording download

```json
{"download":{"client_id":5,"channels":[0],"media_type":0,"start_time":"1797681600","end_time":"1797681671","player_id":"0f1e2d3c-4b5a-4968-8776-655443322110"},"method":"get"}
```

| Member | JSON type | Value |
|---|---|---|
| `media_type` | integer | `0`: recording |
| `start_time`, `end_time` | string | Unix seconds of the recording, exactly as the search listed them |

The device sends the recording as encrypted `video/mp2t` parts as fast as
the network allows (a 71 s clip arrived in about 9 s), then `finished`. It
only sends recordings of the day that was searched last on the control
channel: a download of a recording whose day was not searched just before
sends nothing. A device lists a recording before it has closed it, so the
last recording of the day may still be growing; the integration refuses to
download a recording that ended less than 60 s ago (`_RECORDING_MARGIN`).

Integration: `async_download(start, end, user_id=...)` yields the decrypted
transport stream payloads until `finished`; leaving the iterator early
aborts the connection, which the device would otherwise keep filling. The
recording view searches the day right before every download. Status:
**Implemented**.

Some devices do not serve `download`:

- On an H200 hub (firmware 1.7.7) `download` is accepted for a paired
  camera but never sends data, while `playback` works.
- A C100 V2 on 1.3.17 accepts both and never sends data (its recordings are
  only reachable through the vendor's peer-to-peer service).

### Playback (real time)

```json
{"playback":{"client_id":5,"channels":[0,1],"scale":"1/1","start_time":"1797681600","end_time":"1797681671","event_type":[1,2]},"method":"get"}
```

| Member | JSON type | Value |
|---|---|---|
| `channels` | array of integers | `[0, 1]`: both lenses where present |
| `scale` | string | `"1/1"`: real time |
| `start_time`, `end_time` | string | Unix seconds |
| `event_type` | array of integers | Recording types to include (1 continuous, 2 motion) |

`playback` streams the recording in real time and does not stop at
`end_time`: it goes on with the following recordings until the client
closes the connection, so a client cuts it by measuring the duration it
received. It is the only way to read the recordings of some hubs (see
above). Status: **Not implemented**; the integration only uses `download`.

Newer camera hub firmware takes another request shape for the recordings it
stores; see
[Recordings stored on a camera hub](#recordings-stored-on-a-camera-hub).

### Live preview

```json
{"preview":{"audio":["default"],"channels":[0],"resolutions":["HD"]},"method":"get"}
```

| Member | JSON type | Value |
|---|---|---|
| `audio` | array of strings | `["default"]`: include the microphone |
| `channels` | array of integers | `[0]` |
| `resolutions` | array of strings | `["HD"]` or `["VGA"]` |

The device streams encrypted `video/mp2t` parts without end. Every lens of
a dual-lens camera comes as its own video stream inside the same transport
stream, next to the microphone audio; the video is H.264 (H.265 on 4K
models) and the audio G.711. This is the only live video of battery devices
and of cameras paired with a hub. Unconfirmed: a battery C425 on 1.2.4
streams 2560x1440 for `HD` and 1280x720 for `VGA`, both H.264 next to 8 kHz
A-law audio, and wakes up for it; a capture of both resolutions would
confirm it.

Integration: `async_live(hd=True)` builds the request and yields the
decrypted payloads, but nothing calls it. Status: **Not implemented** in
entities (live view of battery devices and hub children is missing).

### Talk (two-way audio, speaker)

```json
{"talk":{"mode":"aec"},"method":"get"}
```

`mode` `aec` asks for full-duplex talk with acoustic echo cancellation.
Unconfirmed: the other modes the firmware accepts (a half-duplex mode is
likely); a capture of the Tapo app switching its talk mode would confirm
them.

After the response, the client sends speaker parts (`audio/mp2t`,
`X-If-Encrypt: 0`, the stream id): first one part with the program
association table and the program map table, then parts of 8 kHz mono
G.711 A-law in packetised elementary streams (see
[The speaker stream](#the-speaker-stream)). The device plays what it
receives and keeps its speaker until the connection is closed.

Integration: `async_talk(frames)` runs under a lock of its own (`_talk_lock`),
on a connection of its own (`_talk`) opened for each playback and closed at
its end, next to the connection the other operations share, so that it never
waits for a recording being downloaded, a still or a thumbnail:

1. sends the request on the `_TALK` channel and waits for the response; a
   refusal, such as a busy code, is raised then, before any audio is asked
   for, since the audio iterator is first read once the device accepted the
   playback; then sends the tables from `talk_header()`;
2. regroups the audio into frames of 320 bytes (40 ms, `_TALK_FRAME`), the
   last one shorter;
3. sends each frame as one PES when its playback time is less than 0.2 s
   ahead (`_TALK_LEAD`), so the device's buffer never holds more than that;
4. meanwhile reads and discards whatever the device sends, so that a refusal
   or a closed connection stops the playback (`TapoKasaConnectionError` when
   the device ends the stream);
5. waits until the audio has been played plus 1 s (`_TALK_DRAIN`), then
   closes the connection.

Status: **Implemented** (speaker media player). Two-way audio from a
browser is **Not implemented**.

Unconfirmed: whether the device sends its microphone audio on the talk
session in `aec` mode; the integration ignores any part it receives there.

### Hub children

A camera or doorbell paired with a camera hub is reached at the hub's
address, port 8800. The request line names the child and the kind of
stream:

```http
POST /stream?deviceId=0123456789ABCDEF0123456789ABCDEF01234567&playerId=0f1e2d3c-4b5a-4968-8776-655443322110&type=sdvod&start_time= HTTP/1.1
Content-Type: multipart/mixed;boundary=--client-stream-boundary--
Connection: keep-alive
Content-Length: -1
X-Client-UUID: 0f1e2d3c-4b5a-4968-8776-655443322110

```

| Query member | Value |
|---|---|
| `deviceId` | Device id of the child, as the hub lists it |
| `playerId` | Client identity (the same UUID as `player_id` and `X-Client-UUID`) |
| `type` | `sdvod` for snapshots, thumbnails and downloads; `video` for live preview and talk |
| `start_time` | Present and empty for `sdvod` only |

The query is form-encoded (`urlencode`). `X-Client-UUID` is sent only to a
hub. The digest covers `/stream` without the query. The login uses the hub's
challenge and the same TP-Link account password. Because the stream kind is
in the request line, a connection serves one kind only, which is one more
reason why the integration opens a connection per channel.

This is the shape the integration sends to every hub. Unconfirmed: which hub
firmware still serves it; an H200 on firmware 1.7.5 serves the recordings it
stores with the shape below.

### Recordings stored on a camera hub

An H200 on firmware 1.7.5 serves the recordings it keeps (those of its
paired cameras and those of the Wi-Fi cameras it stores, see
[storage-and-recordings.md](../devices/cameras/storage-and-recordings.md#wi-fi-cameras-stored-on-an-h200))
with this shape, on TCP 8800 of the hub.

**Request line.** The camera, the kind of transfer and the client are in the
query:

```http
POST /stream?deviceId=0123456789ABCDEF0123456789ABCDEF01234567&type=download&playerId=0f1e2d3c-4b5a-4968-8776-655443322110&media_type=0 HTTP/1.1
Content-Type: multipart/mixed;boundary=--client-stream-boundary--
Connection: keep-alive
Content-Length: -1

```

| Query member | Value |
|---|---|
| `deviceId` | `device_id` of the camera, as the hub lists it. The Tapo app names the camera by `camera_mac` instead, with its MAC address; the hub accepts either. Unconfirmed: the way the MAC address is written there. |
| `type` | `download` |
| `playerId` | Client identity, the same value as `player_id` in the requests below |
| `media_type` | `0`: recording |

**Login.** The hub challenges as in
[Login](#login-http-digest-with-a-hashed-password), with
`algorithm="SHA-256"`, `qop="auth"` and `encrypt_type="3"`. The secret is
`upper(hex(SHA-256(password)))` of the TP-Link account; the digest is
computed with SHA-256 in place of MD5 (RFC 7616), its `Authorization` header
names `algorithm=SHA-256`, and its `uri`, which HA2 covers, is the whole
request target, path and query.

**Control parts.** The client then sends JSON parts, as in
[Requests, responses and notifications](#requests-responses-and-notifications),
with `X-Data-Window-Size: 50`:

```json
{"type":"request","seq":1,"params":{"method":"get","download":{"dev_id":"0123456789ABCDEF0123456789ABCDEF01234567","client_id":1,"start_time":"1797681600","end_time":"1797681671","media_type":0,"player_id":"0f1e2d3c-4b5a-4968-8776-655443322110","channels":[0],"streams":[]}}}
```

| Member | JSON type | Value |
|---|---|---|
| `dev_id` | string | `device_id` of the camera |
| `client_id` | integer | `1` |
| `start_time`, `end_time` | string | Unix seconds of the recording, as the search listed them |
| `media_type` | integer | `0` |
| `player_id` | string | Client identity, the `playerId` of the request line |
| `channels` | array of integers | `[0]` |
| `streams` | array | Empty |

- The hub answers with `error_code` and `session_id`; every later part of
  the client carries that session as `X-Session-Id`.
- The recording follows as `video/mp2t` parts, numbered by
  `X-Data-Sequence` from 1. Every 25th part is acknowledged with a
  `stream_sequence` notification carrying `X-Data-Received`.
- Each media part is encrypted as in [Payload encryption](#payload-encryption)
  and carries an HMAC that the client checks. Unconfirmed: the header that
  carries it and the key it is computed with; a capture of a download would
  give them.
- The client sends a heartbeat every 15 s while the transfer runs.
  Unconfirmed: the form of the heartbeat part.
- The hub ends the clip with the `stream_status` notification `finished`.
- A transfer is stopped by the request
  `{"type":"request","seq":2,"params":{"method":"do","stop":"null"}}`.
- A pre-connected session (header `X-Preconn: 1`, request target `/stream`
  without a query) accepts a request and never answers it: a client does not
  use it.

Unconfirmed, each from a single observation:

- A hub that answers "Nonce is missing from key exchange" serves the
  transfer once a `type=playback` session was opened first.
- A hub accepts new media sessions slowly: two to four clips in a row can
  make it refuse sessions for minutes, and about 3 s between two sessions
  avoids it. It serves one media session at a time.
- The older shape of these transfers had `type=sdvod` and a `playback`
  wrapper in the request.

Captures of an H200 on 1.7.x reading several clips in a row would confirm
them.

Integration: **Not implemented**. The integration sends the shape of
[Hub children](#hub-children) (`type=sdvod`, the `download` request without
`dev_id`), its digest always names `algorithm=MD5` with `uri="/stream"`, and
it sends no heartbeat and no stop request (`_query`, `_authorization` in
`custom_components/tapo_kasa/client/media.py`).

### Keep-alive, closing and concurrency

- No keep-alive message is known on cameras: the data parts and their
  acknowledgements are the only traffic. Unconfirmed: whether, and after how
  long, the device closes a logged-in connection left idle; timing an idle
  connection would confirm it. The integration reuses an idle connection
  only while the device has not closed it, and opens a new one otherwise.
  The newer shape of hub transfers has a heartbeat every 15 s (see
  [Recordings stored on a camera hub](#recordings-stored-on-a-camera-hub)).
- No stop request is known on cameras: the integration ends a live preview,
  a talk or a download by closing the connection. The newer shape of hub
  transfers has one (`do` with `stop`).
- A device serves a talk session on a second connection while a live
  preview runs on the first. Unconfirmed: whether every device does so next
  to a download or a snapshot; one that cannot refuses the talk with a busy
  code.
- A device serves a few media clients at a time and few playback sessions
  (codes `-52407`, `-52417`, `-52435`). The Tapo app holds the media port
  while it shows the device; the playback client identifiers are a small
  pool too (see `getUserID`).

The integration keeps **at most two connections per device**: one that
stills, thumbnails, recordings and the live preview share, and one of the
speaker. `TapoKasaMediaSession` holds an `asyncio.Lock` for the shared
connection, every operation on it runs under it, and an iterator holds it
until it ends or is closed. That connection is reused for the next operation
of the same channel when the device left it in a known state, replaced for
another channel (the firmware binds a connection to the media type of its
first request), and aborted when a stream was abandoned or failed. The
speaker runs under a lock of its own (`_talk_lock`), on a connection opened
for each playback and closed at its end, since the device keeps its speaker
until then. Leaving the session's context closes both connections; the only
task of the session, which reads the device while the speaker plays,
belongs to that playback.

### Time limits and bounds of the integration

| Bound | Value | Symbol |
|---|---|---|
| Each login step and each wait for the device | 10 s | `DEFAULT_TIMEOUT` (`client/const.py`) |
| Longest head | 64 KiB | `_HEAD_LIMIT` |
| Longest part body | 8 MiB | `_MAX_PART` |
| Longest JSON message | 64 KiB | `_MAX_MESSAGE` |
| Longest authentication header | 2048 characters | `_MAX_PAIRS` |
| Most digits of a length or sequence | 10 | `_MAX_DIGITS` |

| Failure | Exception |
|---|---|
| Password refused, or a padding that does not check out | `TapoKasaAuthError` |
| Request refused with a code | `TapoKasaDeviceError` (with `code`) |
| Device silent beyond the time limit | `TapoKasaTimeoutError` |
| Connection closed or broken | `TapoKasaConnectionError` |
| Malformed or oversized answer | `TapoKasaResponseError` |

Nothing received from the device, no hash, nonce or key, is logged.

## MPEG transport stream content

Downloads, live preview and the speaker all carry an MPEG transport stream
(ISO/IEC 13818-1): 188-byte packets starting with the sync byte `0x47`, each
tagged with a 13-bit packet identifier (PID). The program association table
(PAT) on PID 0 names the program map tables (PMT); each PMT lists the
elementary streams of one program with their stream types. The media service
cuts its stream into parts without regard to packet boundaries: a packet may
straddle two parts.

### Stream types

| Stream type | Content | Notes |
|---|---|---|
| `0x1B` | H.264 video | Most models |
| `0x24` | H.265 video | 4K models |
| `0x0F` | AAC audio | Seen on some firmware; read by ffmpeg directly |
| `0x06` | Private data | Opus audio at 48 kHz on a D235 |
| `0x90` | G.711 A-law audio | 8 kHz mono; outside the standard range, ignored by common demultiplexers |
| `0x91` | G.711 µ-law audio | 16 kHz on the firmware that uses it; same remark |

- A dual-lens camera describes each lens as a program of its own, and its
  audio as one more program. A single-lens camera may put the audio in the
  program of its video or in a program of its own; a client follows the
  tables rather than assuming either.
- Some single-lens cameras declare an extra `0x90` stream without any data,
  besides the real audio stream.
- The CRC of the tables is not always right on the device side.

### Audio extraction by the integration

`TapoKasaAudioExtractor` (`custom_components/tapo_kasa/client/mpegts.py`)
is fed the decrypted chunks in order and returns the G.711 audio:

- it keeps an incomplete packet for the next chunk and resynchronises on
  the next sync byte after garbage;
- it reads the PAT each time it passes, then every PMT it names, and records
  the stream type per PID (at most 64 streams, `_MAX_STREAMS`);
- it skips packets flagged in error, packets without payload and adaptation
  fields longer than the packet;
- for a PID of type `0x90` or `0x91`, it reassembles the packetised
  elementary stream (PES) across packets, using the PES length, and returns
  each complete PES as a `TapoKasaAudioChunk` (codec `alaw` or `mulaw`,
  presentation time in 90 kHz ticks when present, raw samples);
- a PES without length, bytes beyond the announced length, and sections
  that do not fit one packet are ignored; the table CRCs are not checked.

The recording view writes these samples to a raw audio file next to the
transport stream, so that ffmpeg reads them as a separate input (see
[Recording view](#recording-view)).

### The speaker stream

The speaker takes one program with one A-law stream. `talk_header()` returns
two packets:

| Packet | PID | Content |
|---|---|---|
| PAT | `0x0000` | Transport stream id 1, program 1 on PMT PID `0x1000` |
| PMT | `0x1000` | Program 1, PCR PID `0x1FFF` (no clock reference), one stream of type `0x90` on PID `0x0100`, no descriptors |

Both sections are version 0, current, single-section, followed by their
CRC-32/MPEG-2 (polynomial `0x04C11DB7`, initial value `0xFFFFFFFF`, not
reflected, no final inversion; the check value of the ASCII string
`123456789` is `0x0376E6E7`) and padded with `0xFF` to 188 bytes. The
meaningful bytes, in hexadecimal:

```text
PAT: 47 40 00 10 00  00 b0 0d 00 01 c1 00 00  00 01 f0 00  2a b1 04 b2  (ff padding)
PMT: 47 50 00 10 00  02 b0 12 00 01 c1 00 00  ff ff f0 00  90 e1 00 f0 00  56 31 e8 cd  (ff padding)
```

Each audio frame then goes into one PES (`talk_packets`):

```text
00 00 01 C0            start code, audio stream id 0xC0
LL LL                  PES length = 8 + audio length
80 80 05               flags: PTS only, header data length 5
PP PP PP PP PP         PTS, 90 kHz clock, marker nibble 0x2
<audio>                raw 8 kHz A-law samples
```

- The PTS is `samples_sent_before * 90000 / 8000`, counted from 0 at the
  start of the talk session: a 40 ms frame of 320 samples advances it by
  3600. It wraps at 2^33.
- The PES is cut into 184-byte payloads on PID `0x0100`. The first packet
  sets the payload unit start flag. The last packet is completed by an
  adaptation field of stuffing (length byte, a flags byte `0x00`, then
  `0xFF`), or by the length byte alone when one byte is missing.
- The 4-bit continuity counter runs across all audio packets of the session,
  starting at 0; the tables use their own counter, 0.
- One PES holds at most 65527 bytes of audio (`_MAX_PES_AUDIO`); longer
  audio is split into several PES.

Example: the first frame of 320 bytes of A-law silence (`0xD5`) gives two
packets:

```text
47 41 00 10  00 00 01 c0 01 48 80 80 05 21 00 01 00 01  d5 d5 … (184-byte payload)
47 01 00 31  21 00 ff ff … ff (33 bytes of adaptation field)  d5 d5 … (150 bytes)
```

The next frame starts with PTS 3600 (`21 00 01 1c 21`) and continuity
counter 2.

The device plays a speaker stream whose PTS counts 90 kHz ticks as well as
one whose PTS counts 8 kHz samples. Unconfirmed: whether it reads the PTS at
all, or plays the samples as they arrive.

## Recordings search

The list of recordings is read on the **control channel**, not on the media
port: the requests below are ordinary methods of the camera dialect (see
[requests.md](requests.md)), relayed by the hub for a paired camera. They
exist on devices that list the `playback` component; they need a memory card
(a camera hub records its children on its own card). The integration's
client is `TapoKasaRecordings` in
`custom_components/tapo_kasa/client/recordings.py`.

### Playback client identifier

```json
{"method":"getUserID","params":{"system":{"get_user_id":"null"}}}
```

The answer holds `user_id` (integer, or decimal digits as a string). The
device hands out a few such identifiers only, so a client reads one and keeps
it; the same identifier is the `id` of the day search and the `client_id` of
the media session `download` requests.

| Code | Meaning | Integration (`async_user_id`, `_async_read_user_id`) |
|---|---|---|
| `-71101` | Every identifier in use (a download in progress causes it) | Asked once more |
| `-71102` | Identifier "employed" by another client. Unconfirmed: answered while the Tapo app holds the media port | Not handled: raised, shown as the generic refusal |
| `-71103` | Identifier no longer accepted (answered by the day search) | New identifier, search sent again once, then the identity of the client (`player_id`, see [Identity of the client](#identity-of-the-client)) |

### Days with recordings

```json
{"method":"searchDateWithVideo","params":{"playback":{"search_year_utility":{"channel":[0],"start_date":"20260101","end_date":"20261220"}}}}
```

| Member | JSON type | Value |
|---|---|---|
| `channel` | array of integers | `[0]` |
| `start_date`, `end_date` | string | `YYYYMMDD`, calendar days of the device, both included |

Answer:

```json
{"playback":{"search_results":[{"search_results_1":{"date":"20261218"}},{"date":"20261219"}]}}
```

`playback.search_results[]` lists the days with at least one recording; each
item is either `{"date":"YYYYMMDD"}` or that object wrapped in an object of
one member. An answer without the `playback` member comes from a device
without playback service (`TapoKasaUnsupportedError` in the integration).

`async_days(first, last)` returns the sorted days within the range;
`async_month_days(month)` asks one calendar month. The recording view asks
the whole range from 2000-01-01 (`_FIRST_DAY`) to the device's today in one
request.

Unconfirmed: a camera hub takes about 5 s per year of range on this
search and answers an empty list beyond about 10 s, so that a search
from 2000 could come back empty on a hub. A timed search over growing ranges
on an H200 would confirm it; asking month by month (`async_month_days`)
would avoid it.

### Identity of the client

A day search names the playback client either by `id`, the playback client
identifier above, or by `player_id`, an identity the client chooses. The
integration tries, in turn (`_IDENTITIES` in `client/recordings.py`):

1. `id` with the identifier kept (`KEPT`);
2. `id` with a new identifier asked with `getUserID` (`RENEWED`), after
   `-71103` or `-71105` on the identifier kept;
3. `player_id` (`PLAYER`), after `-71103` on the new identifier: the 32
   hexadecimal digits, without hyphens, of the random UUID the media session
   of the device carries (`TapoKasaMediaSession.player`, handed to
   `TapoKasaRecordings` by the coordinator; a listing given none draws its
   own).

A device that took `player_id` in its latest day search (`_by_player`) is
searched with it first, then with `id` kept and renewed. `-71105` with an
identity other than the identifier kept, or on a later window, is no result:
that identity is the one the device took.

### Recordings of a day, camera reached directly

```json
{"method":"searchVideoOfDay","params":{"playback":{"search_video_utility":{"channel":0,"date":"20261219","id":5,"start_index":0,"end_index":999}}}}
```

| Member | JSON type | Value |
|---|---|---|
| `channel` | integer | `0` |
| `date` | string | `YYYYMMDD`, day of the device |
| `id` | integer | Playback client identifier |
| `start_index`, `end_index` | integer | Window of the list, both included |

### Recordings of a day, camera paired with a hub

```json
{"method":"searchVideoWithUTC","params":{"playback":{"search_video_with_utc":{"channel":0,"start_time":1797634800,"end_time":1797721199,"id":5,"start_index":0,"end_index":999}}}}
```

`start_time` and `end_time` are Unix seconds (integers) of the first and the
last second of the day in the device's time zone (the example is 19 December
2026 in a UTC+1 zone); the span is 23 or 25 hours
on a daylight saving change day. The integration builds them from the time
zone the device reports (`getTimezone`, `system.basic.zone_id`), falling back
to the time zone of Home Assistant (`_async_time_zone` in
`custom_components/tapo_kasa/coordinator.py`).

### Answer of a day search

```json
{"playback":{"search_video_results":[{"search_video_results_1":{"startTime":1797681600,"endTime":1797681671,"vedio_type":2}},{"startTime":"1797685200","endTime":"1797688800","video_type":1}]}}
```

| Member | JSON type | Meaning |
|---|---|---|
| `startTime`, `endTime` | integer or decimal string | Unix seconds on the device clock |
| `vedio_type` or `video_type` | integer or decimal string | Type of the recording (see below); missing on some firmware |

Each item may be wrapped in an object of one member, as for the days. The
integration (`_recording`) drops an item whose times are not plausible (not
between 1 and 2^32 − 1, or ending before it starts), reads either spelling
of the type, and gives the times back in the device's time zone. The media
session asks for a recording by exactly these two Unix times.

**Paging.** The window is 1000 indexes (`_PAGE_SIZE`); the integration reads
windows until one comes back shorter than 1000 or brings nothing new, at
most 20 windows (`_MAX_PAGES`).

**Codes.**

| Code | Meaning | Integration (`_async_page`) |
|---|---|---|
| `-71103` | Identifier refused | Next identity of the client (see [Identity of the client](#identity-of-the-client)); raised once none is left |
| `-71105` | Search failed: no recording that day, or an identifier the device dropped | First window with the identifier kept: new identifier and search again; with any other identity, the day is empty (then searched by Unix times for a camera reached directly, see below); later window: end of the list |

**Day selection.** A day search also selects that day for the media
session: a device sends nothing of a recording before the day that holds it
was searched.

**Daylight saving time.** On the autumn change day some cameras (C100,
C200, C211, C510W) answer `-71105` to `searchVideoOfDay` for a day that
`searchDateWithVideo` lists. A `searchVideoWithUTC` over the 25-hour local
day returns the whole day on a C510W on 1.3.4 that names the client by
`player_id` (136 recordings). Unconfirmed: that it does on the other models;
the same search on a C211 on 1.2.7 would tell. The integration searches a
day by its date for a camera reached directly, and a first window that finds
nothing by the date is searched once more by Unix times (`_async_span`), over
the local day from midnight to one second before the next midnight, with the
identity the device took: `-71105` again gives an empty day without any log,
any other refusal an empty day logged at debug level ("Search of a day by
Unix times refused, the day is listed without recordings: %s"); refused
credentials, a lost session and a busy device are raised (**Implemented**).

**Playback component version 6.** Some devices whose `playback` component
is version 6 (a C510W on 1.3.4) refuse the `id` form of both day searches
with `-71103`, also after a new identifier; the search then names the client
by `player_id` in place of `id`, and the answer spells the type
`video_type`, as a string. The integration falls back on `player_id` as
described in [Identity of the client](#identity-of-the-client)
(**Implemented**), with the UUID of the media session written as 32
hexadecimal digits. Unconfirmed: that a C510W on 1.3.4 takes 32 hexadecimal
characters of the client's choice, while a C500 on 1.3.5, whose `playback`
component is version 6 as well, and an H200 on 1.7.7 for a paired D230
answer the `id` form; whether a C510W also takes the hyphenated form, and
whether the search must use the same value as the media session; searches
with both forms would confirm it. The search an
H200 runs for the Wi-Fi cameras it stores names the client by `player_id`,
a version 4 UUID with hyphens (see below).

**Wi-Fi cameras stored on a hub.** An H200 searches the recordings it keeps
for a Wi-Fi camera on the hub itself, with `child_device_id` and `player_id`
in `searchDateWithVideo` and `searchVideoWithUTC`, by pages of 100; see
[storage-and-recordings.md](../devices/cameras/storage-and-recordings.md#wi-fi-cameras-stored-on-an-h200).
**Not implemented**.

### Recording types

The same numbers are used for `vedio_type`/`video_type` of a recording, for
`event_type` of a `playback` request, and for the bits of the detection
list's `events_1` (bit *i* set means type *i* + 1, see
[events.md](events.md#detection-list-of-the-memory-card)):

| Type | Meaning | Type | Meaning |
|---|---|---|---|
| 1 | Continuous (timed) recording | 17 | Doorbell call missed |
| 2 | Motion | 18 | Doorbell call answered |
| 3 | Tamper | 19 | Anti-theft |
| 4 | Line crossing | 20 | Face |
| 5 | Area intrusion | 21 | Unfamiliar face |
| 6 | Person | 22 | Unfamiliar person |
| 7 | Baby cry | 23–28 | Baby related detections |
| 8 | Vehicle | 30 | Baby motion |
| 9 | Pet | 31 | Panoramic |
| 10 | Doorbell ring | 33 | Animal |
| 11 | Dog bark | 36 | Carbon monoxide alarm |
| 12 | Cat meow | | |
| 13 | Glass break | | |
| 14 | Smoke alarm | | |
| 15 | Package delivered | | |
| 16 | Package picked up | | |

A missing type is commonly treated as motion (2). The integration only
distinguishes 1 (continuous, no thumbnail) from the rest (`has_thumbnail` in
`custom_components/tapo_kasa/media_view.py`), and treats a missing type as
"no thumbnail".

Unconfirmed: the table beyond types 1, 2, 6 and 8 comes from a single
source; recordings of each detection kind listed on a camera that supports
it would confirm the numbers.

## How the integration uses the media service

### Shared media service per device

`TapoKasaMedia` (`custom_components/tapo_kasa/coordinator.py`), kept in the
runtime data of the config entry, creates on first use one
`TapoKasaDeviceMedia` per device id and returns the same one afterwards:

| Member | Content |
|---|---|
| `session` | `TapoKasaMediaSession(entry host, entry password, child_id=...)`. The password is the TP-Link account password of the entry (`CONF_PASSWORD`). `child_id` is the device id of a camera paired with a hub, whose session then goes to the hub at the entry host; `None` for a device reached directly |
| `recordings` | `TapoKasaRecordings(device, time_zone, player=session.player)`, which keeps the playback client identifier and names the client by the identity of the session when the device asks for `player_id`; its time zone follows the latest `TIMEZONE` read |

Every user of a device's media service (camera stills, the recording view,
the speaker) shares that session: the stills and the recording view take
turns on its shared connection and lock, and the speaker plays on a
connection of its own.
The sessions are left when the entry unloads; a call after that raises a
translated `HomeAssistantError` (`media_closed`).

### Camera stills

`TapoKasaCamera.async_camera_image` (`custom_components/tapo_kasa/camera.py`):

- A camera whose description has `device_still` (the main-lens cameras and
  the still-only camera) asks the media service for a snapshot
  (`_async_take_still`: `async_user_id()` then `async_snapshot`). The still
  is taken by a background task of the entry, so a request that stops
  waiting does not cut the exchange short, and a request made while a still
  is being taken waits for that one.
- A streaming camera waits at most 4 s for it (`_STILL_WAIT`), then falls
  back on a frame of its RTSP stream (`async_get_stream_image`). The
  second-lens cameras always take their stills from their stream.
- A still-only camera that already has a still waits 4 s as well and shows
  the previous still meanwhile.
- A battery device is asked for a still at most every 600 s
  (`_BATTERY_STILL_INTERVAL` = `BATTERY_UPDATE_INTERVAL`), as every still
  wakes it; a mains device has no minimum interval. After a failure the
  device is not asked again for 1 minute (`_STILL_RETRY`), and a refused
  password does not start the reauthentication of the entry.
- A streaming camera whose device did not deliver 3 stills in a row in time
  (`_STILL_FAILURES`) takes its stills from its stream without asking the
  device for 1 hour (`_STREAM_STILLS`), logged at debug level ("The device
  of %s did not deliver %s stills in a row in time, the stills of the camera
  come from its stream until %s"); after that hour a single failure more
  starts it again, and a still delivered clears the count.

Status: **Implemented**. The snapshot is 640x360 whatever the stream; a
full-resolution still of a streaming camera only comes from its stream
fallback (**Partially implemented**: the HD camera prefers the 640x360
device still).

### Media source

`TapoKasaMediaSource` (`custom_components/tapo_kasa/media_source.py`), named
"Tapo / Kasa" in the media browser:

| Level | Identifier | Content |
|---|---|---|
| Root | empty | One folder per loaded entry that holds a recording device |
| Entry | `<entry_id>` | For a camera or doorbell reached directly, its days at once; for a hub, one folder per paired camera with recordings |
| Device | `<entry_id>/<device registry id>` | Days with recordings, newest first, titled `YYYY-MM-DD` |
| Day | `<entry_id>/<device registry id>/<YYYYMMDD>` | Recordings, newest first, titled `HH:MM:SS - HH:MM:SS` in the local time of Home Assistant |
| Recording | `<entry_id>/<device registry id>/<YYYYMMDD>/<start>/<end>` | Playable video; thumbnail from the recording view when `has_thumbnail` |

- A device has recordings when it is lensed and lists the `playback`
  component (`has_recordings`).
- The identifiers hold the device registry id, never a device id or a MAC.
  They are matched as a whole against strict patterns.
- Resolving a recording gives `PlayMedia("/api/tapo_kasa/recordings/...mp4",
  "video/mp4")`; Home Assistant signs the URL for the player.
- Translated errors: `recordings_invalid_identifier`, `recordings_unavailable`,
  `recordings_in_progress` (a recording that may still be written, see
  [Recording view](#recording-view)),
  `recordings_none` (no day with recordings), `recordings_unknown` (a span
  the device no longer lists), `recordings_unsupported` (no playback
  service); other client failures use the generic error translations.

Status: **Implemented**.

### Recording view

`TapoKasaRecordingView` (`custom_components/tapo_kasa/media_view.py`),
`requires_auth = True`, name `api:tapo_kasa:recordings`:

```text
GET /api/tapo_kasa/recordings/{entry_id}/{device_id}/{day}/{start}/{end}.{mp4|jpg}
```

| Part | Pattern |
|---|---|
| `entry_id` | `[0-9A-Za-z]{1,64}` |
| `device_id` | `[0-9a-f]{32}` (device registry id) |
| `day` | `[0-9]{8}` (a real date) |
| `start`, `end` | `[0-9]{1,10}`, `start` ≤ `end` |

| Status | When |
|---|---|
| 200 | File served from the cache, with range requests |
| 404 | Unknown entry or device, a device without recordings, a recording the device does not list for that day, or no thumbnail |
| 409 | MP4 of a recording that may still be written and is not cached yet; a cached file is served without that check |
| 502 | The device failed (client error, logged as a warning for MP4 only) |
| 503 | A thumbnail asked while a recording or a listing waits for the same device, or an entry unloading meanwhile |
| 500 | ffmpeg failed to convert |

**Recording in progress.** A device lists a recording before it closes it.
A recording may still be written (`recording_in_progress`,
`async_in_progress`) when its end, read on the device clock and moved back
by the offset of that clock, is less than 60 s (`_RECORDING_MARGIN`) before
the time of Home Assistant. The offset is the device clock
(`getClockStatus`, `system.clock_status.seconds_from_1970`, read at once
with `async_read_now`) minus the clock of Home Assistant; it stands for 300 s
(`_OFFSET_LIFETIME`) per device, then the clock is read again. A device whose
clock cannot be read gets an offset of 0, which is logged once per entry at
debug level ("Clock of %s not read (%s), its recordings are judged by the
clock of Home Assistant"). The clock offset ONVIF measures is not used.

**Turns.** A device sends only the day it searched last and serves few
playback sessions at a time, and the integration keeps one shared media
connection per device, so everything that reads its card takes turns on one
lock per device (`_DeviceState`); the speaker plays on a connection of its
own. Downloads and listings are urgent; a thumbnail
whose turn comes while an urgent request waits is refused with 503, and the
browser asks for it again later. Thumbnails of a day reuse the listing the
media source has just read for 60 s (`_LISTING_LIFETIME`); a download always
searches its day again right before it starts.

**Conversion to MP4** (`_async_convert`):

1. `async_download` streams the recording; at most 2 GiB is accepted
   (`_MAX_DOWNLOAD`), and an empty download is an error.
2. The transport stream is written to `video.ts`, and the G.711 audio that
   `TapoKasaAudioExtractor` finds to `audio.g711`, by batches of 1 MiB, in
   the executor.
3. The audio rate is the microphone `sampling_rate` the device reports
   (`getAudioConfig`, `audio_config.microphone.sampling_rate`, `"8"` or
   `"16"` kHz), otherwise 8000 for A-law and 16000 for µ-law
   (`_audio_rate`).
4. ffmpeg (the binary of the ffmpeg integration) remuxes, within 600 s
   (`_CONVERSION_TIMEOUT`):

   ```text
   ffmpeg -nostdin -hide_banner -loglevel error
          -protocol_whitelist file -f mpegts -i video.ts
          [-protocol_whitelist file -f alaw|mulaw -ar <rate> -i audio.g711]
          -map 0:v:0 -map 1:a:0 (or -map 0:a:0? without G.711)
          -c:v copy -c:a aac -movflags +faststart -f mp4 -y output.mp4
   ```

   The video is copied; the audio is encoded in AAC; the index is put at the
   start so that playback starts early. Only local files can be read.

Only the first video stream is kept (`-map 0:v:0`): the second lens of a
dual-lens camera is not in the MP4 (**Partially implemented**).

**Cache.** Files are kept under the Home Assistant cache folder,
`cache_path("tapo_kasa", <entry_id>)`, named
`<device registry id>-<start>-<end>.mp4|jpg`. After each addition, files
unused for 3 days, then the least recently used beyond 1 GiB in total, are
deleted, with any work folder an interrupted conversion left behind. The
folder of an entry is deleted with the entry (`async_remove_recordings`) and
when the memory card of its device is formatted.

### Speaker media player

`TapoKasaSpeaker` (`custom_components/tapo_kasa/media_player.py`), key and
translation key `speaker`, device class speaker, created when the device
reports `audio_config.speaker.volume` (`getAudioConfig`):

- Features: `PLAY_MEDIA`, `MEDIA_ANNOUNCE`, `BROWSE_MEDIA`, `STOP`,
  `VOLUME_SET`, `VOLUME_STEP`. The volume is the speaker volume setting of
  the device (0–100), written with `setSpeakerVolume`.
- `play_media` accepts a media source item, a text-to-speech message or a
  plain `http`/`https` address. ffmpeg converts it with
  `-protocol_whitelist http,https,tcp,tls,crypto -rw_timeout 10000000`
  before the input and `-vn -sn -dn -ac 1 -ar 8000 -c:a pcm_alaw -f alaw
  pipe:1` after it; the output is read by half-second chunks.
- One second of A-law silence (`0xD5` × 8000, `_LEAD_IN`) precedes the
  audio, as the device needs it to wake its speaker; a battery C425 needs
  between 1 and 2 s.
- The audio goes to `session.async_talk`, on the speaker's own connection,
  so a recording being downloaded or a still being taken does not hold it
  back. The playback runs as a background task of the entry; a new playback,
  `stop` and the removal of the entity end it with its ffmpeg process.
- `play_media` returns once the device accepted the playback, or once the
  playback was stopped before: a refusal raises its translated error once
  the playback ended, `media_player_busy` for a busy code
  (`MEDIA_BUSY_CODES`), the translation of the client error otherwise. A
  failure after the acceptance is logged as a warning ("%s stopped playing
  on its speaker: %s"), since nobody waits for the playback then. Neither a
  refused password nor media the client cannot decrypt starts the
  reauthentication or the reload of the entry.
- Translated errors: `media_player_enqueue` (enqueue is not supported),
  `media_player_unsupported_url`, `media_player_ffmpeg_failed`,
  `media_player_unreadable_media`, `media_player_removed`,
  `media_player_busy`.

The music player of baby monitors (`TapoKasaMusicPlayer`, key
`music_player`) drives the device's own tracks over the control channel and
does not use the media port.

Status: **Implemented**.

## Feature status

| Feature | Devices | Status | Where |
|---|---|---|---|
| Live video over RTSP, HD and SD, both lenses | Mains cameras and doorbells reached directly, with a camera account | Implemented | `camera.py` `_ACCOUNT_CAMERAS` |
| RTSP transport option and wall-clock timestamps | Same | Implemented | `camera.py` `stream_options` |
| Live video of battery devices and hub children (media `preview`) | Battery cameras and doorbells, hub children | Not implemented (`async_live` exists, unused) | `client/media.py` |
| Snapshots from the media service | Every lensed device | Implemented | `camera.py` `_async_take_still` |
| Full-resolution stills | Streaming cameras | Partially implemented: from the stream only when the 640x360 device still fails or times out, and for 1 hour after 3 device stills in a row not delivered in time | `camera.py` |
| Recordings browsing | Lensed devices with `playback` | Implemented | `media_source.py` |
| Recording download and MP4 conversion | Same | Implemented | `media_view.py` |
| Second lens in downloaded recordings | Dual-lens cameras | Partially implemented: first video stream only | `media_view.py` `_remux_command` |
| Recording thumbnails | Detection recordings | Implemented | `media_view.py` `_async_capture` |
| Real-time `playback` (fallback for hubs whose `download` sends nothing) | H200 1.7.7 and similar | Not implemented | — |
| Newer hub transfer shape (`type=download`, SHA-256 digest over path and query, `dev_id`, heartbeat, `stop`) | H200 1.7.5 and later firmware | Not implemented | `client/media.py` `_query`, `_authorization` |
| Search with `player_id` (`playback` version 6) | C510W 1.3.4 | Implemented: after `-71103` on the identifier kept and on a new one | `client/recordings.py` `_async_page` |
| Recordings an H200 keeps for Wi-Fi cameras (`child_device_id`) | H200 from 1.6 | Not implemented | — |
| Day search over the UTC span for a camera reached directly (daylight saving day) | C100, C200, C211, C510W | Implemented: once more by Unix times when the search by date finds nothing on its first window | `client/recordings.py` `_async_span` |
| `-71102` (identifier held by the Tapo app) | All | Not implemented | `client/recordings.py` |
| Speaker (talk), on a connection of its own | Every lensed device with a speaker | Implemented | `media_player.py` `TapoKasaSpeaker`, `client/media.py` `async_talk` |
| Two-way audio from the browser | — | Not implemented | — |
| Media encrypted with the firmware secret (`username="none"`) | Unconfirmed | Implemented | `client/media.py` `_key_exchange` |
| Login without challenge (device without cloud account) | C101 1.5.7 | Not implemented | `client/media.py` `_async_login` |
| MJPEG or transcoded streams | — | Not implemented (the stream integration plays the source) | — |

## Known-answer vectors

These values let an implementation be checked without a device. Every value
below was computed from the inputs stated with it; the hexadecimal strings
are lower case unless the protocol writes them in upper case.

### Password forms

| Password | Form | Secret |
|---|---|---|
| `cloud` | MD5 | `A1234B3161B4FBFDFB96DD576B65BBEA` |
| `cloud` | SHA-256 | `56681010B753E1ABE52C449D0AAB291B28F1808A3A91B6BAEAA726883BAAD4B0` |
| `wrong` | MD5 | `2BDA2998D9B0EE197DA142A0447F6725` |

### Digest answer

Inputs: realm `TP-LINK IP-Camera`, nonce `f1e2d3c4b5a69788f1e2d3c4b5a69788`,
cnonce `000102030405060708090a0b0c0d0e0f1011121314151617`, opaque
`64943214654649846565646421`.

| Secret | HA1 | HA2 | response |
|---|---|---|---|
| `7124C008CA67E047512F8120C47BB854` (an MD5 form) | `cc4b72f3b030e12b363c8eebda510fc0` | `a09936ba0b87edc637304f0563093321` | `863f40c1eff815c8f6e54d8271f151dd` |
| `7320FF2D9FBC4EDA5FF8AE496978B392AED3F0B8508D3BBD9C060EC6C98389AE` (a SHA-256 form) | `74de6bd2b83a0b408331589f687547ce` | `a09936ba0b87edc637304f0563093321` | `607d1cb057748e7c22aa395e235b7f9c` |
| `A1234B3161B4FBFDFB96DD576B65BBEA` (`cloud`, MD5) | `df129ba908e03641f047c233723445f9` | `a09936ba0b87edc637304f0563093321` | `2d8f90ef1563a9feefd0489bf38e3d7c` |

The first line gives the header:

```text
Digest username="admin",realm="TP-LINK IP-Camera",uri="/stream",algorithm=MD5,nonce="f1e2d3c4b5a69788f1e2d3c4b5a69788",nc=00000001,cnonce="000102030405060708090a0b0c0d0e0f1011121314151617",qop=auth,response="863f40c1eff815c8f6e54d8271f151dd",opaque="64943214654649846565646421"
```

### Key and vector

| Secret | Key-Exchange `username` | Key nonce | key | iv |
|---|---|---|---|---|
| `cloud`, MD5 form | `admin` | `nonce` | `7f25c3485e47023a0d9e4db663ab515d` | `d4450458f96f08ec17f996d9844db796` |
| `cloud`, SHA-256 form | `admin` | `nonce` | `db00092159754fc8a37b657b964b7f56` | `d4450458f96f08ec17f996d9844db796` |
| `wrong`, MD5 form | `admin` | `nonce` | `e4b86ba438aae25e5383647cd55d0504` | `d4450458f96f08ec17f996d9844db796` |
| `cloud`, MD5 form | `admin` | `f1e2d3c4b5a69788f1e2d3c4b5a69788` | `e5d16027648f195912b6ee742d2595e8` | `6c0125bf9c97851fce8b07573768c7dc` |
| `TPL075526460603` (firmware secret) | `none` | `nonce` | `5d3ea6721fb789544c86a0e91a574e45` | `71cda8ecaf172f909cfe0a57cc07e56c` |

The last line is the firmware secret `TPL075526460603`:
`MD5("nonce:TPL075526460603")` gives that key and `MD5("none:nonce")` that
vector.

### AES-128-CBC with PKCS#7

With key `7f25c3485e47023a0d9e4db663ab515d` and iv
`d4450458f96f08ec17f996d9844db796` (`cloud`, MD5, `admin`, `nonce`):

| Plaintext | Ciphertext length | First block | Last block | SHA-256 of the ciphertext |
|---|---|---|---|---|
| 100 bytes `0x00` | 112 | `26bf81b87c3c00c21cfebcadded87f9e` | `e61bdb2d12400acc9581f3d940ba64ad` | `ee19b3d1ba7f545fac2b132c2d911bf956d3fc3d24257b6ac52daef457b6fe8a` |
| 101 bytes `0x01` | 112 | `4b4ac04fe80d8bd6df753ca893d6eb8b` | `d1d7167667800cc8f7995fdcb34bf14b` | `3f264a43885e0749276097ac2f5642ae862e2adfd2e2ef6c6a40493c0c139b01` |
| 112 bytes `0x0C` | 128 | `f9c1b0034e3537ab75bd562a21f07eea` | `55b79b115825521c7b10384975dcc37d` | `c8edc4ede380e9382856261e87cc8be3ed02fc4ba5140d2f688051406b634094` |
| 119 bytes `0x13` | 128 | `762c7f5f810e3c375a85c7075427e75f` | `6d20f1c1be816b78818deb22214e9769` | `7c3ad8a3492304321e35b4b16d45c59a89f3e0afb075a43d56351a1b24aa4a95` |
| `hello` | 16 | `da9b3e40cdbbbfe39cfb37e4aa7ace22` | same | — |

- With the SHA-256 form key `db00092159754fc8a37b657b964b7f56` and the same
  iv, 100 bytes `0x00` encrypt to a ciphertext starting
  `3fdf383604b6c62c92517ba2c21c59f7`.
- With key `e5d16027648f195912b6ee742d2595e8` and iv
  `6c0125bf9c97851fce8b07573768c7dc`, `hello` encrypts to
  `e299380b8bff4d657a227bcac1ab0f01`.
- Decrypting the 112-byte ciphertext of 100 bytes `0x00` with the key of
  `wrong` gives a last block `71708a59814f0d8e2f39666dcd83ca1f`, whose
  padding does not check out: the password is wrong.

### Encrypted transport stream

A 564-byte transport stream made of three packets:

1. PAT `47 40 00 10 00 00 b0 0d 00 01 c1 00 00 00 01 f0 00 00 00 00 00`,
   then `0xFF` to 188 bytes (program 1 on PMT PID `0x1000`, CRC field left
   at zero);
2. PMT `47 50 00 10 00 02 b0 12 00 01 c1 00 00 e1 01 f0 00 90 e1 01 f0 00
   00 00 00 00`, then `0xFF` to 188 bytes (one `0x90` stream on PID
   `0x0101`, PCR on the same PID, CRC field left at zero);
3. PES packet `47 41 01 10 00 00 01 c0 00 b2 80 00 00` followed by the 175
   bytes `0x00`, `0x01`, … `0xAE`.

Its SHA-256 is
`1bd1edc68f19d482c0ec0d3ff51da2dbd7c0b1cb63dbc1bf0a711962d81291f2`. Encrypted
with key `7f25c3485e47023a0d9e4db663ab515d` and iv
`d4450458f96f08ec17f996d9844db796` it gives 576 bytes, first block
`f4c7cb8ebb125a11321a7837e1fed39e`, last block
`5c4a6652a6b2310df8f8cee94dd2b340`, SHA-256
`5720691d59c8f840b5a83f54b2f5aad261909ee6329048742a8637605fad2d21`.
`TapoKasaAudioExtractor` fed the plaintext, in any cut, records PID `0x101`
as type `0x90` and returns one A-law chunk of the 175 sample bytes, without
presentation time.

### Speaker stream

See [The speaker stream](#the-speaker-stream) for the exact bytes of
`talk_header()` and of the first frame.

## Unconfirmed points

- Whether a D260 wired and always on opens RTSP, and whether a hybrid
  doorbell wired and always on opens ONVIF.
- Whether every firmware decodes a `%20`-encoded space in the RTSP
  credentials (some firmware may need `+`).
- The sub stream resolution per model, and the number of simultaneous RTSP
  sessions per model.
- How a device provisioned without a cloud account (C101 1.5.7) expects the
  media login, since it answers without a challenge.
- Which devices announce `username="none"` in the key exchange.
- Whether a device stops sending when a window is left unacknowledged.
- Whether `channels` `[1]` gives a snapshot of the second lens.
- The request shape of recent camera hub firmware for paired cameras
  (`camera_mac` and its MAC format, priming by `playback`, pause between
  clips), and which hub firmware still serves the older `type=sdvod` shape.
- Whether every step of the newer hub login uses SHA-256 (the secret as
  well as HA1, HA2 and the response), the header and key of the HMAC that
  follows each encrypted part, and the form of the 15-second heartbeat.
- The talk modes other than `aec`, and whether the device sends its
  microphone on the talk session.
- Whether the device uses the PTS of the speaker stream.
- Whether and when the device closes an idle media connection.
- The duration of the day-range search on camera hubs.
- The `player_id` form of the day search on a C510W on 1.3.4 (32
  hexadecimal characters, or a hyphenated UUID as well), whether it must
  match the media session's, and which devices of `playback` version 6
  answer the `id` form (a C500 on 1.3.5 among them).
- Whether the search by Unix times returns the autumn daylight saving day
  on the cameras that answer `-71105` to the search by date.
- Whether `-71102` always means that the Tapo app holds the media service.
- The recording type numbers beyond 1, 2, 6 and 8.
