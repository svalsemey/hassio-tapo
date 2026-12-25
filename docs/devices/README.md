# Device catalogue

This document places every known Tapo and Kasa model: the product family it
belongs to, the brand it is sold under, the request dialect it understands,
the transports and ports it is reached on with their login versions, how it
announces its type, whether it stands on its own on the network or is
reached through a parent (a power strip, a hub), and whether Matter is known
for it. It then lists the 192 models one family at a time, with the document
that describes each family in detail and the status of the integration for
each model, and ends with how the integration classifies a device and what it
does with one it does not drive.

It covers every family: plugs, power strips, wall switches, dimmers, fan
controls, bulbs, light strips, smart hubs and their sensors, buttons and
thermostatic valves, cameras, doorbells, chimes, camera hubs, robot vacuums,
locks and IR hubs. The same facts are given machine-readable in
[catalogue.json](catalogue.json), one object per model.

Statuses describe version 0.0.1 of the integration. A model is *Supported*
when the integration sets it up and creates entities for it, *Not supported*
otherwise. A statement starting with "Unconfirmed:" still needs a device to be
confirmed, and says what would confirm it.

## Brands

TP-Link sells its smart home products under two brands, each with its own
app. Both brands share the same request dialects and transports: the brand
changes the name of the model and the type string, not the way a device is
spoken to.

| Brand | App | Model names | Type strings | Dialects |
|---|---|---|---|---|
| Kasa | Kasa app | HS, KP, EP, ES, KS (plugs, strips, switches, dimmers), KL, LB (bulbs, light strips), KH (hubs), KE (radiator valves), EC, KC (cameras), KD (doorbell) | `IOT.SMARTPLUGSWITCH`, `IOT.SMARTBULB`, `IOT.IPCAMERA` for the first generation; `SMART.KASAPLUG`, `SMART.KASASWITCH`, `SMART.KASAHUB`, `SMART.KASAENERGY` for the current one | legacy IOT, SMART |
| Tapo | Tapo app | P, TP (plugs, strips), L (bulbs, light strips), S, TS (switches, dimmers, buttons), T (sensors), H (hubs), C, TC (cameras), D, TD (doorbells, chime), RV (robot vacuums), DL (locks) | `SMART.TAPOPLUG`, `SMART.TAPOBULB`, `SMART.TAPOSWITCH`, `SMART.TAPOSENSOR`, `SMART.TAPOHUB`, `SMART.TAPOREMOTE`, `SMART.TAPOCHIME`, `SMART.TAPOROBOVAC`, `SMART.IPCAMERA`, `SMART.TAPODOORBELL` | SMART, camera |

- In the SMART type strings, the four letters after the dot name the brand
  (`SMART.KASA...`, `SMART.TAPO...`). `SMART.IPCAMERA` names no brand: every
  model known with it is a Tapo camera. The Kasa KC401 and KC420WS serve
  their video over the Kasa stream on HTTPS 19443, as the first-generation
  Kasa cameras do. Unconfirmed: whether any Kasa camera announces
  `SMART.IPCAMERA`; the discovery answer of such a camera would confirm it.
- Every device of the first Kasa generation is a Kasa device; the camera
  dialect is only known on Tapo devices.
- The brands mix under a hub: a Tapo H100 hub pairs Kasa KE100 radiator
  valves, and a Kasa KH100 hub pairs Tapo T310 sensors. The region of a child
  is its own, unrelated to the region of its hub (a UK hub lists EU children,
  an AU hub US children).
- Every Tapo and Kasa device is bound to a TP-Link account in its app. The
  account, or a hash of it, is what the device checks at login, whatever the
  transport, except the legacy XOR one, which has no login (see
  [Transports and ports](#transports-and-ports)).

The integration shows every device under the manufacturer `TP-Link`
(`MANUFACTURER` in `custom_components/tapo_kasa/const.py`) and keeps no
brand of its own.

## Product families

A family groups the models that expose the same things in the same way. The
family decides which document describes a model; the dialect and the
transport decide how it is spoken to, and are described in the
[protocol documents](../README.md#protocols).

| Family (code in [catalogue.json](catalogue.json)) | What it is | Type strings | Dialects | Attachment | Document | Integration |
|---|---|---|---|---|---|---|
| Plug (`plug`) | Smart plug with one outlet, some with an energy meter, outdoor plugs | `IOT.SMARTPLUGSWITCH`, `SMART.KASAPLUG`, `SMART.TAPOPLUG` | IOT, SMART | standalone | [plugs-and-switches.md](plugs-and-switches.md) | Not supported |
| Power strip (`power_strip`) | Several outlets, each a child of the strip; in-wall and outdoor multi-outlet plugs | `IOT.SMARTPLUGSWITCH`, `SMART.KASAPLUG`, `SMART.TAPOPLUG` | IOT, SMART | standalone parent of its outlets | [plugs-and-switches.md](plugs-and-switches.md) | Not supported |
| Wall switch (`wall_switch`) | In-wall on/off switch, 3-way switch, switch with motion sensor, relay switch module with dry and wet contacts; battery-free sub-GHz switches paired with a hub | `IOT.SMARTPLUGSWITCH`, `SMART.KASASWITCH`, `SMART.TAPOSWITCH` | IOT, SMART | standalone, or hub child (S210, S220) | [plugs-and-switches.md](plugs-and-switches.md), [hub-children.md](hub-children.md) | Supported for the sub-GHz switches paired with a hub (S210, S220); Not supported for the switches reached directly |
| Dimmer (`dimmer`) | In-wall dimmer, 3-way dimmer kit, plug-in dimmer | `IOT.SMARTPLUGSWITCH`, `SMART.KASASWITCH`, `SMART.TAPOSWITCH`, `SMART.TAPOPLUG` | IOT, SMART | standalone | [plugs-and-switches.md](plugs-and-switches.md) | Not supported |
| Fan control (`fan`) | Wall control of a ceiling fan and its light | `SMART.KASASWITCH` | SMART | standalone parent of a fan child and a dimmer child | [plugs-and-switches.md](plugs-and-switches.md) | Not supported |
| Bulb (`bulb`) | Dimmable, tunable white and colour bulbs and spots | `IOT.SMARTBULB`, `SMART.TAPOBULB` | IOT, SMART | standalone | [lighting.md](lighting.md) | Not supported |
| Light strip (`light_strip`) | LED strips, one colour for the whole strip or addressable segments | `IOT.SMARTBULB`, `SMART.TAPOBULB` | IOT, SMART | standalone | [lighting.md](lighting.md) | Not supported |
| Smart hub (`hub`) | Hub of sub-GHz sensors, buttons, switches and radiator valves, with a siren | `SMART.TAPOHUB` (H100), `SMART.KASAHUB` | SMART | standalone parent of its children | [hubs.md](hubs.md) | Supported |
| Hub child sensor (`hub_child_sensor`) | Motion, contact, water leak, temperature and humidity sensors | `SMART.TAPOSENSOR` | SMART, through the hub | hub child | [hub-children.md](hub-children.md) | Supported |
| Button (`button`) | Button and remote dimmer | `SMART.TAPOSENSOR` | SMART, through the hub | hub child | [hub-children.md](hub-children.md) | Supported |
| Thermostatic valve (`thermostatic_valve`) | Radiator valve | `SMART.KASAENERGY` | SMART, through the hub | hub child | [hub-children.md](hub-children.md) | Supported |
| Camera (`camera`) | Indoor and outdoor cameras: fixed, pan and tilt, dual lens, with spotlight or floodlight, on mains or battery | `SMART.IPCAMERA`; `IOT.IPCAMERA` for the first-generation Kasa cameras; unknown for the KC300, KC401 and KC420WS | camera; IOT for the first-generation Kasa cameras; unknown for the KC300, KC401 and KC420WS | standalone, or hub child of a camera hub | [cameras/README.md](cameras/README.md) | Supported, except the Kasa cameras ([first generation](cameras/README.md#kasa-cameras-of-the-first-generation), KC300, KC401, KC420WS) |
| Doorbell (`doorbell`) | Video doorbells, wired, on battery or hybrid | `SMART.TAPODOORBELL`; unknown for the Kasa KD110 | camera; unknown for the KD110 | standalone, or hub child of a camera hub | [doorbells.md](doorbells.md) | Supported, except the KD110 |
| Chime (`chime`) | Plug-in chime that rings for its paired doorbells | `SMART.TAPOCHIME` | SMART | standalone | [chimes.md](chimes.md) | Supported |
| Camera hub (`camera_hub`) | Hub of battery cameras and doorbells, with a memory card or a built-in disk and a siren, that also pairs sub-GHz sensors and buttons | `SMART.TAPOHUB` (H200, H500); unknown for the Kasa KH300 | camera; unknown for the KH300 | standalone parent of its children | [camera-hubs.md](camera-hubs.md) | Supported, except the KH300 |
| Robot vacuum (`robot_vacuum`) | Robot vacuums and mops | `SMART.TAPOROBOVAC` | SMART | standalone | [robot-vacuums.md](robot-vacuums.md) | Not supported |
| Lock (`lock`) | Wi-Fi door locks | `SMART.TAPOLOCK` (DL100, DL110); unknown for the DL130 | SMART (DL100, DL110); unknown for the DL130 | standalone | [locks.md](locks.md) | Not supported |
| IR hub (`ir_hub`) and IR remote (`ir_remote`) | Hub with an infrared blaster, and the remote profiles it stores | `SMART.TAPOHUB` (H110; expected for the H110C), `SMART.TAPOREMOTE` | SMART | standalone parent; the profiles are virtual children | [ir-hubs.md](ir-hubs.md) | IR hub: Supported as a sensor hub, its infrared functions Not implemented; IR remote: Not supported (left to the hub) |

Two families share the type string `SMART.TAPOHUB` and have nothing else in
common: the smart hubs (H100, H110) speak the SMART dialect over plain HTTP,
the camera hubs (H200, H500) speak the camera dialect over HTTPS. Only the
transport they announce tells them apart (see
[How a device announces its type](#how-a-device-announces-its-type)).
Likewise `SMART.TAPOSWITCH` is shared by Wi-Fi switches reached directly and
by sub-GHz switches reached through a hub: the type string alone does not
tell whether a device is a hub child, its `category` and its
`parent_device_id` do.

Every model of the catalogue falls in these families. The Kasa cameras of
the first generation (EC60, EC70, EC71, KC100, KC110, KC200), the Kasa
KC401 and KC420WS cameras, the Kasa KC300 camera with its KH300 hub and the
Kasa KD110 doorbell belong to the camera, camera hub and doorbell families
but share nothing known on the wire with the Tapo devices. The
first-generation cameras have their own section in
[cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation),
which also describes the Kasa stream on HTTPS 19443 that carries the video
of the KC401, the KC420WS and the KD110
([Video on port 19443](cameras/README.md#video-on-port-19443)).

## Request dialects

A dialect is the vocabulary of the requests: how a request names what it
asks for, how several requests travel together and how a child is reached.
It is independent of the transport that carries it. Three dialects exist;
[protocols/requests.md](../protocols/requests.md) describes them in full,
with batches, child relay and error codes.

### Legacy IOT dialect

Spoken by the first generation of Kasa devices (type strings `IOT.*`).

- A request is a JSON object of nested modules, the method being a member of
  its module and its parameters the value of that member:
  `{"system": {"get_sysinfo": {}}}`. Several modules can be asked in one
  object.
- The identity is `system.get_sysinfo`. It holds the type string in
  `mic_type` (most firmware) or `type` (older plugs, the camera), the model
  with its region in parentheses (`HS110(EU)`), the MAC address in `mac`
  (plugs, switches) or `mic_mac` (bulbs, light strips, 12 hexadecimal digits
  usually without separator), `deviceId` (40 hexadecimal digits), `hw_ver`,
  `sw_ver` (`1.2.5 Build 171213 Rel.101523`: version, then build), `alias`
  (name given in the app), `dev_name` or `description` (product
  description), `feature` (`TIM`, or `TIM:ENE` with an energy meter),
  `children` and `child_num` on strips, `length` on light strips, and the
  location of the device, which is sensitive. The camera nests this object
  one level deeper, in `system.get_sysinfo.system`.
- Modules seen: `system`, `schedule`, `cnCloud`, `emeter` (energy meter of
  plugs and strips), `smartlife.iot.common.emeter` (power of bulbs),
  `smartlife.iot.dimmer`, `smartlife.iot.smartbulb.lightingservice`,
  `smartlife.iot.lightStrip`, `smartlife.iot.PIR` and `smartlife.iot.LAS`
  (motion and ambient light of the KS200M, KS220M and ES20M), and
  `homekit` on the EP25.
- The outlets of a strip are not devices of their own: a request for one
  outlet carries a `context` naming the identifier of the child.
- The answer of the legacy discovery is the whole `get_sysinfo`, so a
  legacy device is fully identified without any credential.

Integration: Not implemented. No module of the client speaks this dialect,
and `TapoKasaDialect` in `custom_components/tapo_kasa/client/models.py` has
no value for it.

### SMART dialect

Spoken by the Tapo plugs, strips, switches, bulbs, light strips, smart hubs,
IR hubs, chime and robot vacuums, and by the current Kasa line (type strings
`SMART.*` other than the camera ones).

- A request names a method in snake case with its parameters:
  `{"method": "get_device_info", "params": {...}}`. Several methods travel in
  one `multipleRequest`.
- The identity is `get_device_info`: `device_id`, `model` (base model without
  variant), `type` (the type string), `mac`, `hw_ver`, `fw_ver`, `nickname`
  (the name given in the app, as Base64 of UTF-8 text), `specs` (the region on
  some models, empty on others).
- What a device can do is negotiated with `component_nego`, which lists
  component identifiers with their versions (`energy_monitoring`,
  `brightness`, `dimmer_calibration`, `light_strip`, `child_device`,
  `control_child`, `matter`, `tpap`...).
- A child (an outlet of a strip, a child of a hub) is reached by wrapping
  the request in `control_child` sent to the parent, with the identifier of
  the child; the parent lists its children with `get_child_device_list` and
  their components with `get_child_device_component_list`, both in pages.

Integration: Partially implemented. The request layer
(`custom_components/tapo_kasa/client/protocol.py`, `TapoKasaDialect.SMART`)
speaks the dialect, batches and paging included, and builds the
`control_child` relay. The chime and the smart hubs are driven, with the
sub-GHz devices paired with a hub: their reads are the `SMART_QUERIES` of
`custom_components/tapo_kasa/client/catalog.py`: the identity
(`SMART_INFO`), the child lists (`SMART_CHILD_DEVICES`,
`SMART_CHILD_COMPONENTS`, read in pages apart from the refresh query), the
siren, LED, cloud, clock, firmware, usage and child reads, and the chime
reads `CHIME_PAIRS`, `CHIME_TIME`, `CHIME_FW_DOWNLOAD` and `CHIME_ALARMS`.
The component list (`SMART_COMPONENTS`) is read at the connection only
(`TapoKasaReadMoment.CONNECTION` in `UNREFRESHED_QUERIES`): at the setup of
the entry and at each reload, never during refreshes: a refresh of the device
reached directly that reports another firmware than the setup read reloads
the entry once, which reads the list again, while a device paired with a hub
has its components read again by the hub once it is listed with another
firmware. They are described in [hubs.md](hubs.md#refresh-strategy) and
[chimes.md](chimes.md). Missing: every request of the other families
(plugs, strips, switches, bulbs, light strips, robot vacuums).

### Camera dialect

Spoken by the Tapo cameras, doorbells and camera hubs (`SMART.IPCAMERA`,
`SMART.TAPODOORBELL`, and `SMART.TAPOHUB` over HTTPS), and by the cameras
and doorbells paired with a camera hub.

- A request names a method in camel case and selects sections of a module in
  its parameters: `{"method": "getDeviceInfo", "params": {"device_info":
  {"name": ["basic_info"]}}}`. A second, verb-style form puts the verb
  (`get`, `set`, `do`) as the method and the modules beside it:
  `{"method": "do", "motor": {...}}`. Several requests travel in one
  `multipleRequest`.
- The identity is `getDeviceInfo`, section `device_info.basic_info`:
  `device_type`, `device_model` (without region), `dev_id`, `mac`,
  `hw_version`, `sw_version`, `device_alias` (the name given in the app),
  and battery members on battery devices.
- What a device can do is listed by `getAppComponentList`: items of
  `app_component.app_component_list` with a `name` and a `version`.
- A child of a camera hub is reached by wrapping the request in
  `controlChild` (`childControl.device_id`, `childControl.request_data`)
  inside a `multipleRequest` sent to the hub; the hub lists its children with
  `getChildDeviceList` and their components with
  `getChildDeviceComponentList`, both in pages (`childControl.start_index`).

Integration: Implemented (`TapoKasaDialect.CAMERA`): every read of the
refresh is a `TapoKasaQuery` of `CAMERA_QUERIES` in
`custom_components/tapo_kasa/client/catalog.py`, sent by
`TapoKasaDevice.async_refresh` in `custom_components/tapo_kasa/client/device.py`.
The camera documents ([cameras/README.md](cameras/README.md) and the
documents it links) describe every method.

## Transports and ports

A transport carries the requests of a dialect: it opens the session (login
or handshake), protects each request and returns the answer. A device
announces its transport in its discovery answer (see
[How a device announces its type](#how-a-device-announces-its-type)); the
same model moves from one transport to another with a firmware update, without
notice when automatic updates are on (for example AES, then KLAP, then TPAP
on the P110 and the EP25).

| Transport (code) | Carrier, default port, paths | Login and login versions | Spoken by | Integration | Document |
|---|---|---|---|---|---|
| XOR (`xor`) | Raw TCP 9999; each message is the XOR "autokey" obfuscation of the JSON (first key 171, each key the previous ciphertext byte) behind a 4-byte big-endian length | None: no authentication | First-generation Kasa devices (IOT dialect), including the system information of the EC70 and EC71 cameras | Not implemented | [protocols/transports.md](../protocols/transports.md) |
| KLAP version 1 (`klap_v1`) | HTTP 80; `/app/handshake1`, `/app/handshake2`, then `/app/request?seq=<n>` | Two-exchange handshake proving knowledge of the account hash MD5(MD5(e-mail) + MD5(password)); `lv` absent or 1 | Kasa IOT devices moved to authenticated firmware (HS100 hardware 4.1) | Implemented in `custom_components/tapo_kasa/client/klap.py`, but never used: an IOT device is refused before (see [How the integration classifies a device](#how-the-integration-classifies-a-device)) | [protocols/transports.md](../protocols/transports.md) |
| KLAP version 2 (`klap_v2`) | HTTP 80, or HTTPS 4433 when the device announces HTTPS; same paths | Same handshake on SHA-256(SHA-1(e-mail) + SHA-1(password)); `lv` 2, or `new_klap` 1 | Every SMART device announcing KLAP; the KS230 hardware 2.0 in the IOT dialect | Implemented (`TapoKasaEncryption.KLAP`, `custom_components/tapo_kasa/client/klap.py`); used for the chime and the smart hubs | [protocols/transports.md](../protocols/transports.md) |
| AES secure passthrough (`aes_passthrough`) | HTTP 80; `/app`, then `/app?token=<token>` | RSA key exchange, then the login and every request inside AES-CBC `securePassthrough` envelopes; the login carries `username` (Base64 of the hexadecimal SHA-1 of the e-mail address) and, with `lv` absent, `password` (Base64 of the password) or, with `lv` 2, `password2` (Base64 of the hexadecimal SHA-1 of the password) | Older SMART firmware: plugs, strips, switches, bulbs, light strips, the H100 EU and the KH100 | Implemented (`TapoKasaEncryption.AES`, `custom_components/tapo_kasa/client/aes.py`): `password2` from `lv` 2, `password` below; used for the smart hubs and the chime | [protocols/transports.md](../protocols/transports.md) |
| TPAP (`tpap`) | HTTP 80 (`tls` 0) on plugs and switches, HTTPS 443 (`tls` 1) on cameras, TLS 4433 (`tls` 2) on robot vacuums | SPAKE2+ login (key exchange suites listed in `pake`: 2, sometimes 5), then AES-CCM frames | Newest firmware of every line: P110, P110M, EP25, KP125M, HS200, S505D, C101, RV20 Max Plus | Partially implemented: `TapoKasaEncryption.TPAP`, `custom_components/tapo_kasa/client/tpap.py`, in the camera dialect over HTTPS and for the smart hubs and the chime over plain HTTP (`tls` 0) or TLS (`tls` 1), with the suite 2 only | [protocols/tpap.md](../protocols/tpap.md) |
| Camera HTTPS (`camera_https`) | HTTPS 443; login at `/`, requests at `/stok=<token>/ds` | Login as `admin` with the password of the TP-Link account: challenge and digest from login generation 3 (secure login, AES envelope on the requests), MD5 form of the password below it; generations announced in the `encrypt_type` list of discovery (`["3"]`, `["4"]` with TPAP) | Cameras, doorbells, camera hubs | Implemented: `TapoKasaEncryption.PASSTHROUGH`, `custom_components/tapo_kasa/client/passthrough.py` | [protocols/camera-channel.md](../protocols/camera-channel.md) |
| TLS token (`tls_token`) | HTTPS 4433; `/app`, then `/app?token=<token>` | Plain JSON over TLS, login returning a token | Older robot vacuum firmware (RV20 Max Plus 1.0.7) | Not implemented | [robot-vacuums.md](robot-vacuums.md) |
| LINKIE (`linkie`) | HTTPS 10443; `/data/LINKIE.json` or `/data/LINKIE2.json` | Form post `content=<...>` of the XOR-obfuscated, Base64 JSON, with Basic authentication: the Kasa account e-mail and the hexadecimal MD5 of its password on `/data/LINKIE.json`, `admin` and the hexadecimal MD5 of `admin` on `/data/LINKIE2.json` | Settings of the first-generation Kasa cameras EC60, KC100, KC110, KC200 | Not implemented | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation), [protocols/transports.md](../protocols/transports.md#kasa-camera-endpoint) |
| Kasa stream (`kasa_stream`) | HTTPS 19443; `/https/stream/mixed` | Basic authentication with the Kasa account e-mail and the Base64 form of its password; the answer is a multipart stream of audio and video parts, each with an `X-Timestamp` header; no control requests | Video of the first-generation Kasa cameras, of the Kasa KC401 and KC420WS cameras and of the KD110 doorbell; the port is also open on the KC300 | Not implemented | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation), [protocols/transports.md](../protocols/transports.md#kasa-camera-video-endpoint) |
| Cloud key (`cloud_key`) | HTTP 80; `/app/handshake0`, then `/app/request` | Key obtained from the TP-Link cloud after a login to the cloud; discovery announces `encrypt_type` `DLKLAP` with `http_port` 80 and no HTTPS | DL100 lock | Not implemented: `DLKLAP` is refused at identification (see [Why a model is not supported](#why-a-model-is-not-supported)) | [locks.md](locks.md) |
| Through the parent (`via_parent`) | None: the child has no address | The session of the parent | Hub children, strip outlets, devices paired with a camera hub | Implemented for the sub-GHz devices paired with a smart hub or a camera hub and for the cameras and doorbells paired with a camera hub; Not implemented for strip outlets | [camera-hubs.md](camera-hubs.md), [hub-children.md](hub-children.md) |

Every HTTPS port of these devices serves a self-signed certificate: a client
does not verify it (the integration opens its HTTP session with
`verify_ssl=False` in `custom_components/tapo_kasa/config_flow.py` and
`custom_components/tapo_kasa/__init__.py`).

Ports a device of each family listens on or sends from:

| Port | Direction | Purpose | Families |
|---|---|---|---|
| UDP 9999 | client → device, answer back | Legacy discovery (XOR-obfuscated `get_sysinfo`) | First-generation Kasa devices |
| UDP 20002, 20004 | client → device, answer back | Current discovery (header and RSA public key, answer in clear JSON) | Every device of the SMART and camera dialects, and IOT devices on KLAP firmware |
| TCP 9999 | client → device | XOR transport | First-generation Kasa devices |
| TCP 80 | client → device | KLAP, AES secure passthrough, TPAP (`tls` 0), cloud key | SMART devices, chime, locks |
| TCP 443 | client → device | Camera HTTPS channel, TPAP (`tls` 1) | Cameras, doorbells, camera hubs |
| TCP 4433 | client → device | KLAP over HTTPS, TLS token, TPAP (`tls` 2) | Robot vacuums; KLAP over HTTPS on any device announcing it |
| TCP 10443 | client → device | LINKIE: settings of the first-generation Kasa cameras | EC60, KC100, KC110, KC200 |
| TCP 19443 | client → device | Video of the Kasa cameras and doorbell (`/https/stream/mixed`) | EC60, EC70, EC71, KC100, KC110, KC200, KC401, KC420WS, KD110; open on the KC300 with a protocol not known |
| TCP 8800 | client → device | Media session: stills, live view, recordings, talk ([protocols/media.md](../protocols/media.md)) | Cameras, doorbells, camera hubs |
| TCP 554 | client → device | RTSP streams, with the camera account | Cameras and doorbells on mains power |
| TCP 2020 | client → device | ONVIF events and clock, with the camera account ([protocols/events.md](../protocols/events.md)) | Cameras and doorbells on mains power |
| UDP 20005 | device → client | Doorbell ring announcements | Doorbells, camera hubs with doorbells |

The integration names these ports in `custom_components/tapo_kasa/client/const.py`
(`CAMERA_PORT`, `KLAP_PORT`, `KLAP_HTTPS_PORT`, `ONVIF_PORT`, `MEDIA_PORT`)
and `custom_components/tapo_kasa/client/probe.py` (`_DISCOVERY_PORTS`).

## How a device announces its type

A device tells what it is three times: in its discovery answer, without any
credential; in its identity read, once logged in; and through the components
it lists. A child is described by its parent, in the child list. The details
of discovery are in [protocols/discovery.md](../protocols/discovery.md).

### Discovery answer

- **Legacy discovery.** The XOR-obfuscated text `{"system":{"get_sysinfo":{}}}`
  sent to UDP 9999 (without the length prefix of the TCP form) is answered by
  the whole `get_sysinfo` of a first-generation Kasa device, obfuscated the
  same way. Only legacy devices answer it.
- **Current discovery.** A datagram sent to UDP 20002 (and 20004) made of a
  16-byte header (framing version 2, message type 0, operation 1, payload
  length, flags `0x11`, a reserved byte, a serial number and a CRC-32 computed
  with the checksum field set to `0x5A6B7C8D`) and a JSON payload
  `{"params": {"rsa_key": "<PEM public key>"}}` is answered by every device of
  the SMART and camera dialects, and by IOT devices on KLAP firmware, with
  `{"error_code": 0, "result": {...}}` behind the same header.
- Children never answer discovery: they have no address, their parent lists
  them.

Members of `result` that place a device:

| Member | JSON type | Meaning | Example |
|---|---|---|---|
| `device_type` | string | Type string (family) | `SMART.TAPOPLUG`, `SMART.IPCAMERA`, `IOT.SMARTPLUGSWITCH` |
| `device_model` | string | Model; with its region between parentheses for most devices outside the camera dialect, without region for cameras | `P110(EU)`, `L530E(US)`, `RV20 Max Plus(EU)`, `C210`, `H200` |
| `mac` | string | MAC address, upper-case hexadecimal separated by dashes | `00-00-5E-00-53-01` |
| `device_id` | string | Hashed identifier of 32 hexadecimal digits, not the identifier of the identity read | `0123456789ABCDEF0123456789ABCDEF` |
| `ip` | string | Address the device holds | `192.0.2.10` |
| `mgt_encrypt_schm.encrypt_type` | string | Transport scheme: `KLAP`, `AES` or `TPAP`, `DLKLAP` on the DL100 lock; absent on cameras, doorbells and camera hubs | `KLAP` |
| `mgt_encrypt_schm.is_support_https` | boolean | Whether the control channel runs over TLS | `true` on cameras, camera hubs, robot vacuums |
| `mgt_encrypt_schm.http_port` | integer | Port of the control channel; absent on cameras | `80`, `4433` |
| `mgt_encrypt_schm.lv` | integer | Login version; absent on older firmware | `2` |
| `mgt_encrypt_schm.new_klap` | integer | Seen with `lv` 2 on an IOT dimmer | `1` |
| `encrypt_type` | array of strings | Login generations of a camera (camera dialect only); not the scheme above | `["3"]`, `["4"]` |
| `encrypt_info` | object | Block encrypted with the RSA key of the request (`sym_schm` `AES`, `key`, `data`); cameras, doorbells and camera hubs; some firmware leaves it out | |
| `tpap` | object | Parameters of the TPAP login: `pake` (key exchange suites), `port`, `tls` (0 plain HTTP, 1 port 443, 2 port 4433), `dac`, `noc` | `{"pake": [2], "port": 443, "tls": 1}` |
| `tpap_preferred` | boolean | `true` when a SMART device prefers TPAP | |
| `firmware_version`, `hardware_version`, `device_name` | string | Versions and name, on cameras | |
| `hw_ver` | string | Hardware version of IOT devices answering this discovery | `4.1` |
| `battery_percent`, `power`, `low_battery`, `sleep` | mixed | Clear-text state of battery doorbells; `power` is `BATTERY` | |

`dac` and `noc` in `tpap` tell which certificates the device holds (a
device attestation certificate, and an operational certificate of the
account): a device that announces them takes the SPAKE2+ login without any
certificate exchange (a KH100 on firmware 1.8.0), and the integration asks
for none (see [../protocols/tpap.md](../protocols/tpap.md)). Unconfirmed:
the certificate exchanges themselves.

Combinations announced by devices, and what they imply:

| `device_type` | Scheme announced | HTTPS | Port | `lv` | Other markers | Dialect and transport |
|---|---|---|---|---|---|---|
| `IOT.SMARTPLUGSWITCH` | `KLAP` | no | 80 | absent | `hw_ver` | IOT over KLAP version 1 |
| `IOT.SMARTPLUGSWITCH` | `KLAP` | no | 80 | 2 | `new_klap` 1 | IOT over KLAP version 2 |
| any SMART family outside the camera dialect | `KLAP` | no | 80 | 2 | | SMART over KLAP version 2 |
| same | `AES` | no | 80 | 2 or absent | | SMART over AES secure passthrough |
| plugs and switches (`SMART.TAPOPLUG`, `SMART.KASAPLUG`, `SMART.KASASWITCH`, `SMART.TAPOSWITCH`) | `TPAP` | no | 80 | 2 | `tpap` with `tls` 0, `tpap_preferred` true | SMART over TPAP |
| `SMART.TAPOROBOVAC` | `AES` | yes | 4433 | absent | | SMART over TLS token |
| `SMART.TAPOROBOVAC` | `KLAP` | yes | 4433 | absent | | SMART over KLAP on HTTPS |
| `SMART.TAPOROBOVAC` | `TPAP` | yes | 4433 | 2 | `tpap` with `tls` 2 | SMART over TPAP |
| `SMART.TAPOLOCK` (DL100) | `DLKLAP` | no | 80 | absent | | SMART over the cloud key channel |
| `SMART.IPCAMERA`, `SMART.TAPODOORBELL`, `SMART.TAPOHUB` (camera hub) | none | yes | none | absent | `encrypt_type` `["3"]`, `encrypt_info` with or without | camera over the camera HTTPS channel, login generation 3 |
| `SMART.IPCAMERA` | none | yes | none | absent | `encrypt_type` `["4"]`, `tpap` with `tls` 1, `sv` 1 | camera over TPAP on 443 |

Answers also come from TP-Link products that are not smart home devices
(mesh Wi-Fi units announce `HOMEWIFISYSTEM` without `mgt_encrypt_schm`); they
are not part of this catalogue.

### Type strings

| Type string | Where it appears | Brand | Dialect | Families and models |
|---|---|---|---|---|
| `IOT.SMARTPLUGSWITCH` | `mic_type` or `type` of `get_sysinfo`; `device_type` of discovery on KLAP firmware | Kasa | IOT | Plugs, strips, wall switches, dimmers of the first generation |
| `IOT.SMARTBULB` | same | Kasa | IOT | Bulbs and light strips of the first generation |
| `IOT.IPCAMERA` | `type` in `system.get_sysinfo.system` | Kasa | IOT | EC60; expected for the EC70, EC71, KC100, KC110 and KC200 |
| `SMART.KASAPLUG` | `device_type` of discovery, `type` of `get_device_info` | Kasa | SMART | EP25 (hardware 2.6), EP40M, KP125M |
| `SMART.KASASWITCH` | same | Kasa | SMART | HS200 (hardware 5.26), HS220 (hardware 3.26), KS205, KS225, KS240 |
| `SMART.KASAHUB` | same | Kasa | SMART | KH100 |
| `SMART.KASAENERGY` | `type` of a hub child | Kasa | SMART, through the hub | KE100, KE110 |
| `SMART.TAPOPLUG` | discovery, `get_device_info`, outlets of strips | Tapo | SMART | P1xx, P2xx, P3xx, TP10, TP15, TP25 |
| `SMART.TAPOBULB` | same; also the `plug.powerstrip.sub-bulb` child of the P306 | Tapo | SMART | L4xx, L5xx, L6xx, L9xx |
| `SMART.TAPOSWITCH` | discovery, `get_device_info`; also the hub children S210, S220 | Tapo | SMART | S500, S500D, S505, S505D, S515D, TS15; S210, S220 |
| `SMART.TAPOHUB` | discovery; `get_device_info.type` (H100, H110) or `getDeviceInfo` `basic_info.device_type` (H200) | Tapo | SMART for H100 and H110, camera for H200 and H500 | H100, H110, H200, H500 |
| `SMART.TAPOSENSOR` | `type` of a hub child | Tapo | SMART, through the hub | T100, T110, T300, T310, T315, S200B, S200D |
| `SMART.TAPOREMOTE` | `type` of a stored IR remote profile (category `ir.remote`) | Tapo | SMART, through the IR hub | IR remote profiles |
| `SMART.IPCAMERA` | discovery, `basic_info.device_type`; also cameras paired with a camera hub | Tapo | camera | C1xx to C8xx, TC4x to TC8x |
| `SMART.TAPODOORBELL` | same; also doorbells paired with a camera hub | Tapo | camera | D130, D205, D225, D230, D235, TD21 |
| `SMART.TAPOCHIME` | discovery, `get_device_info.type` | Tapo | SMART | D100C |
| `SMART.TAPOROBOVAC` | discovery, `get_device_info.type` | Tapo | SMART | RV20 Max Plus, RV30 Max, RV30 Max Plus, RV30C, RV50 Pro Omni |
| `SMART.TAPOLOCK` | `device_type` of discovery (DL100), `get_device_info.type` | Tapo | SMART | DL100, DL110 |

The DL100 announces `SMART.TAPOLOCK` in discovery. Unconfirmed: the type
string of the DL130 lock, the type string the DL110 announces in discovery,
the type strings of the Kasa KC300, KC401, KC420WS, KD110 and KH300, and
`IOT.IPCAMERA` on the first-generation Kasa cameras other than the EC60;
their discovery answer would confirm them.

### Model, variant and region

- IOT devices report the model with its region between parentheses
  (`HS100(UK)`) and a product description in `dev_name` or `description`
  ("Smart Wi-Fi Plug Mini", "Wi-Fi Smart Dimmer with sensor", "Kasa Smart
  Light Strip, Multicolor").
- SMART devices report a base model in `get_device_info.model` (`L510`,
  `L530`, `L535`, `L900`, `L920`, `L930`) while discovery announces the
  commercial variant with the region (`L510B(EU)`, `L530E(US)`,
  `L900-10(US)`, `L930-5(EU)`). Other SMART models report the same name in
  both places (P110, L530EA, L430C, H100). `specs` holds the region on some
  models (`EU`, `US`, `UK`, `AU`, `IT`, `IN`) and is empty on others.
- Camera-dialect devices report `device_model` without region in both the
  discovery answer and `getDeviceInfo` (`C210`, `H200`).
- Hardware versions range from 1.0 to 5.26. The versions 2.6, 3.26 and 5.26
  coincide with the move of a Kasa model from the IOT to the SMART dialect
  (EP25 2.6, HS220 3.26, HS200 5.26); 1.6 is seen on recent Tapo US models
  (P316M, S515D).
- The catalogue lists a model under its base name, with its variants and
  regions apart. The integration keeps the model of discovery without the
  region (`_model` in `custom_components/tapo_kasa/client/probe.py`) and then
  the model of the identity read (`TapoKasaDeviceInfo.model`).

### Kind of device from the identity

Discovery gives the family; the identity and the components refine it into a
kind.

- **IOT.** `get_sysinfo` alone tells: the nested `system` object is the
  camera's; a `dev_name` containing `Dimmer` is a dimmer; a
  `IOT.SMARTPLUGSWITCH` with a `children` list is a strip; one whose
  `dev_name` contains `light` is a wall switch; any other is a plug; an
  `IOT.SMARTBULB` with a `length` member is a light strip, otherwise a bulb.
- **SMART.** The type string and the components tell: a type containing
  `HUB` is a hub; a `PLUG` type with the `child_device` component is a strip,
  without it a plug; the `light_strip` component makes a light strip; a
  `SWITCH` type with `child_device` is a wall control with children (KS240);
  `dimmer_calibration` makes a dimmer; `brightness` a bulb; any other `SWITCH`
  type a wall switch; `SENSOR` a sensor or button; `ENERGY` a radiator valve;
  `ROBOVAC` a robot vacuum; `TAPOCHIME` a chime. The IR hub H110 announces
  `SMART.TAPOHUB` like the H100: only its children (`ir.remote`) tell it
  apart.
- **Camera.** `basic_info.device_type` ending with `HUB` is a camera hub,
  containing `DOORBELL` a doorbell, anything else a camera. Whether a camera
  has pan and tilt, a spotlight, several lenses or a battery is told by its
  components (`ptz`, `whiteLamp`, `floodlight`, `battery`...) and by
  `getAllChnInfo`; see [cameras/README.md](cameras/README.md).

## Standalone devices, strip children and hub children

| Attachment (code) | Address | Found by | Reached | Examples |
|---|---|---|---|---|
| Standalone (`standalone`) | Own IP address | Discovery, DHCP | Directly | Plugs, bulbs, switches, cameras, doorbells, chime, robot vacuums |
| Standalone parent (`standalone_parent`) | Own IP address | Discovery, DHCP | Directly, and relays for its children | Power strips, the KS240 fan control, smart hubs, camera hubs, the IR hub |
| Strip child | None | Child list of the strip (IOT `children`, SMART `get_child_device_list`) | Through the strip: IOT `context`, SMART `control_child` | Outlets of the P300, HS300, EP40M; fan and light of the KS240 |
| Hub child (`hub_child`) | None (sub-GHz radio or a link to a camera hub) | Child list of the hub | Through the hub: SMART `control_child`, camera `controlChild` | T100, T110, T300, T310, T315, S200B, S200D, S210, S220, KE100, KE110, C400, D230; the KC300 of the Kasa KH300 hub |
| Standalone or hub child (`standalone_or_hub_child`) | Own address when standalone | Either | Either | C420, seen standalone and paired with an H200 |
| Virtual child (`virtual_child`) | None, not a radio device | Child list of the IR hub | Through the hub | IR remote profiles of the H110 |

Strip children are part of their product (a strip is sold with its outlets),
so they are not models of the catalogue: they appear in the `children` member
of their parent in [catalogue.json](catalogue.json) and in the Attachment
column below. Hub children are products of their own and have their own rows.

A child entry in the child list of its parent carries a `category`, which is
the reliable way to tell what the child is:

| `category` | Kind | Type string | Models seen | Parents seen | Document |
|---|---|---|---|---|---|
| `plug.powerstrip.sub-plug` | Outlet | `SMART.TAPOPLUG`, `SMART.KASAPLUG` | Outlets of EP40M, P210M, P300, P304M, P306, P316M, TP25 | The strip itself | [plugs-and-switches.md](plugs-and-switches.md) |
| `plug.powerstrip.sub-bulb` | Light-like output | `SMART.TAPOBULB` | One child of the P306 | P306 | [plugs-and-switches.md](plugs-and-switches.md) |
| `kasa.switch.outlet.sub-fan` | Fan speed | `SMART.KASASWITCH` | Fan child of the KS240 | KS240 | [plugs-and-switches.md](plugs-and-switches.md) |
| `kasa.switch.outlet.sub-dimmer` | Dimmer | `SMART.KASASWITCH` | Light child of the KS240 | KS240 | [plugs-and-switches.md](plugs-and-switches.md) |
| `subg.trigger.motion-sensor` | Sensor | `SMART.TAPOSENSOR` | T100 | H100 | [hub-children.md](hub-children.md) |
| `subg.trigger.contact-sensor` | Sensor | `SMART.TAPOSENSOR` | T110 | H100, H200 | [hub-children.md](hub-children.md) |
| `subg.trigger.water-leak-sensor` | Sensor | `SMART.TAPOSENSOR` | T300 | H100 | [hub-children.md](hub-children.md) |
| `subg.trigger.temp-hmdt-sensor` | Sensor | `SMART.TAPOSENSOR` | T310, T315 | H100, KH100, H200 | [hub-children.md](hub-children.md) |
| `subg.trigger.button` | Button | `SMART.TAPOSENSOR` | S200B, S200D | H100, H200 | [hub-children.md](hub-children.md) |
| `subg.plugswitch.switch` | Wall switch | `SMART.TAPOSWITCH` | S210, S220 | H100 | [hub-children.md](hub-children.md) |
| `subg.trv` | Radiator valve | `SMART.KASAENERGY` | KE100, KE110 | H100, KH100 | [hub-children.md](hub-children.md) |
| `camera` | Camera or doorbell, refined by its own `device_type` | `SMART.IPCAMERA`, `SMART.TAPODOORBELL` | C420, D230 | H200 | [camera-hubs.md](camera-hubs.md) |
| `ir.remote` | IR remote profile | `SMART.TAPOREMOTE` | Remote profiles | H110 | [ir-hubs.md](ir-hubs.md) |

- The smart hubs announce the categories they accept with
  `get_support_child_device_category`: `subg.trigger`, `subg.trv` and
  `subg.plugswitch`, coarser than the categories of their children.
- A sensor-hub child entry carries, besides its own state, `category`,
  `type`, `model`, `at_low_battery`, `rssi`, `signal_level`, `jamming_rssi`,
  `jamming_signal_level`, `status` and `parent_device_id`; a camera child
  entry of an H200 names its type and model in `device_type` and `device_model`, and tells
  whether the hub reaches it in `online` (see [camera-hubs.md](camera-hubs.md)
  and [hub-children.md](hub-children.md)).
- A camera hub lists sensors and buttons next to its cameras: the H200 lists
  S200B, T110, T310 and T315 next to a D230.
- The H500 names the camera category `ipcamera` in the list of categories it
  can pair, next to `subg.trigger` and `subg.plugswitch` and without
  `subg.trv` (1.3.18). No child list of an H500 holding a device has been
  seen: on 1.3.20 both child lists come back with `start_index` 0, `sum` 0
  and no list. Unconfirmed: whether its child list names its cameras
  `camera` or `ipcamera`; the integration takes either.

## Matter

Matter is known for 24 models. For 23 of them the `matter` component appears
in their component list, sometimes only from a given firmware:

| Model | Firmware with `matter` |
|---|---|
| KP125M | 1.1.3, 1.2.3, 1.4.1 |
| P110M | 1.2.3, 1.4.1 |
| P116M | 1.4.4 |
| P125M | 1.1.0, 1.4.4 |
| TP15 | 1.0.3 |
| EP40M | 1.1.0 |
| P210M | 1.0.3 |
| P304M | 1.0.3 |
| P316M | 1.0.5 |
| TP25 | 1.0.2 |
| KS205 | 1.0.2, 1.1.0 |
| S505 | 1.0.2 |
| TS15 | 1.2.2 |
| KS225 | 1.0.2, 1.1.0, 1.1.1 |
| P135 | 1.0.5, 1.2.0 |
| S505D | 1.1.0, 1.4.0 |
| S515D | 1.0.4 |
| L535 | 1.1.8 |
| KH100 | 1.7.5 (not 1.2.3, 1.5.6, 1.5.12) |
| H100 | 1.5.5, 1.5.10, 1.5.23 (not 1.2.3) |
| H200 | 1.3.2, 1.3.6 |
| H500 | 1.3.18, 1.3.20 |
| RV20 Max Plus | 1.3.0 (not 1.0.7) |

The M suffix of a model name (P110M, KP125M, EP40M...) marks a Matter
product, but Matter is not limited to those names. The SMART hubs answer
`get_matter_setup_info` when they have the component.

Unconfirmed: Matter on the RV30 Max Plus, stated for its pairing but not seen
in a component list; its component list would confirm it.

Integration: Not implemented. The integration neither reads the `matter`
component nor talks Matter.

## Catalogue of models

### Counts

| Family | Models | Kasa | Tapo | Dialects | Supported | Not supported |
|---|---|---|---|---|---|---|
| `plug` | 22 | 12 | 10 | iot, smart | 0 | 22 |
| `power_strip` | 15 | 7 | 8 | iot, smart | 0 | 15 |
| `wall_switch` | 11 | 5 | 6 | iot, smart | 2 | 9 |
| `dimmer` | 11 | 7 | 4 | iot, smart | 0 | 11 |
| `fan` | 1 | 1 | 0 | smart | 0 | 1 |
| `bulb` | 23 | 13 | 10 | iot, smart | 0 | 23 |
| `light_strip` | 7 | 4 | 3 | iot, smart | 0 | 7 |
| `hub` | 2 | 1 | 1 | smart | 2 | 0 |
| `hub_child_sensor` | 5 | 0 | 5 | smart | 5 | 0 |
| `button` | 2 | 0 | 2 | smart | 2 | 0 |
| `thermostatic_valve` | 2 | 2 | 0 | smart | 2 | 0 |
| `camera` | 66 | 9 | 57 | camera, iot | 57 | 9 |
| `doorbell` | 10 | 1 | 9 | camera | 9 | 1 |
| `chime` | 1 | 0 | 1 | smart | 1 | 0 |
| `camera_hub` | 3 | 1 | 2 | camera | 2 | 1 |
| `robot_vacuum` | 5 | 0 | 5 | smart | 0 | 5 |
| `lock` | 3 | 0 | 3 | smart | 0 | 3 |
| `ir_hub` | 2 | 0 | 2 | smart | 2 | 0 |
| `ir_remote` | 1 | 0 | 1 | smart | 0 | 1 |
| **Total** | **192** | 63 | 129 | | 84 | 108 |

| Dialects spoken | Models |
|---|---|
| camera | 68 |
| smart | 68 |
| iot | 47 |
| unknown | 6 |
| iot + smart | 3 |

| Refusal | Models concerned |
|---|---|
| `legacy_iot` | 50 |
| `smart_scheme` | 1 |
| `smart_dialect_kind` | 48 |
| `undriven_family` | 5 |
| `hub_child_category` | 1 |
| `parent_not_supported` | 1 |
| `unknown_channel` | 6 |

A model counts once in its family even when its hardware revisions span two
dialects (EP25, HS200, HS220 moved from IOT to SMART). A model refused for
several reasons counts once under each, one per firmware path (for example
the EP25 is refused as `legacy_iot` on its IOT firmware and as
`smart_dialect_kind` on its SMART firmware, whichever of AES, KLAP and TPAP
it announces). The KP125M 1.4.1, P110M FR 1.4.1 and S505D 1.4.0 offer TPAP
with `dac` 1, which the identification takes like any other offer, since
`dac` and `noc` take no part in the choice: they carry `smart_dialect_kind`
on every firmware. The DL100 lock announces the scheme `DLKLAP`, which the
identification refuses: it carries `smart_scheme` alone. The robot vacuums also announce a SMART
scheme the integration cannot take (a TPAP offer with `tls` 2, a token login
over TLS), but their family is refused whatever it announces, which
`undriven_family` alone records.

### Reading the tables

- **Model**: base model, as the identity read reports it. **Variants**:
  commercial names discovery announces for it. **Regions**: region codes
  seen. **Hardware**: hardware versions seen.
- **Transports, ports, login (firmware seen)**: one entry per combination,
  written `<transport> <port> [HTTPS] [lv<n>] [tls<n>] [pake<suites>]
  [new_klap] (<firmware versions>)`. `lv` is the `lv` of the discovery answer
  (KLAP, AES, TPAP) or the login generation listed in `encrypt_type` (camera
  HTTPS). `tls` and `pake` come from the `tpap` object. "(expected)" marks a
  combination not seen on this model, given by its family:
  Unconfirmed until a discovery answer of the model shows it. A combination
  without parentheses was seen on this model, on a firmware not known.
- **Attachment**: see
  [Standalone devices, strip children and hub children](#standalone-devices-strip-children-and-hub-children);
  "children" lists what a parent hosts, with the count of outlets and the
  child models seen paired.
- **Matter**: firmware versions whose component list holds `matter`.
- **Status**: *Supported* with the kind the integration gives the model
  (`TapoKasaDeviceKind`), or *Not supported* with the reasons, explained in
  [Why a model is not supported](#why-a-model-is-not-supported). The
  integration decides on what a device announces (its family, its scheme
  and, for a hub child, its category), never on its model name, so a model
  whose transports are all "(expected)" carries the status those expected
  announcements get, Unconfirmed until a discovery answer of the model shows
  them. The H110C, known by name only, is thus *Supported* as a hub: any
  `SMART.TAPOHUB` announcing KLAP is driven as a smart hub, whatever its
  model.
- Below each table, the notes give the product facts that place a model, and
  the points still to confirm.

### Plugs

Single-outlet plugs, indoor and outdoor, some with an energy meter. Their
behaviour is described in [plugs-and-switches.md](plugs-and-switches.md).
The first-generation Kasa plugs announce the energy meter by the token
`ENE` of `feature`; the SMART energy plugs list `energy_monitoring`,
`power_protection`, `current_protection` and `charging_protection`.

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **EP10** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.2) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **EP25** | Kasa |  | US | 1.0, 2.6 | `IOT.SMARTPLUGSWITCH`, `SMART.KASAPLUG` | iot, smart | XOR 9999 (1.0.14); KLAP v2 80 lv2 (1.0.3); AES 80 lv2 (1.0.1, 1.0.2); TPAP 80 lv2 tls0 pake2 (1.4.1) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`, `smart_dialect_kind`) |
| **HS100** | Kasa |  | UK, US | 1.0, 2.0, 4.1 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.2.5, 1.2.6, 1.5.6); KLAP v1 80 (1.1.0) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **HS103** | Kasa |  | US | 1.0, 2.1, 5.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.3, 1.1.2, 1.1.4, 1.5.7) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **HS105** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.5.6) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **HS110** | Kasa |  | EU, US | 1.0, 4.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.4, 1.2.5, 1.2.6) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KP100** | Kasa |  | US | 3.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.1) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KP105** | Kasa |  | UK | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.5, 1.0.7) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KP115** | Kasa |  | EU, US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.16, 1.0.17, 1.0.21, 1.1.1) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KP125** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.6) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KP125M** | Kasa |  | US | 1.0 | `SMART.KASAPLUG` | smart | KLAP v2 80 lv2 (1.2.3); AES 80 lv2 (1.1.3); TPAP 80 lv2 tls0 pake2 (1.4.1) | standalone | yes (1.1.3, 1.2.3, 1.4.1) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **KP401** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.0) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **P100** | Tapo |  | US | 1.0.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.4.0); AES 80 (1.1.3); AES 80 lv2 (1.3.7) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P105** | Tapo |  | US | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.2.5) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P110** | Tapo |  | AU, EU, UK | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.3.0, 1.3.1); AES 80 (1.0.7); AES 80 lv2 (1.2.3); TPAP 80 lv2 tls0 pake2 (1.4.0) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P110M** | Tapo |  | AU, EU, FR | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.2.3); TPAP 80 lv2 tls0 pake2/5 (1.4.1) | standalone | yes (1.2.3, 1.4.1) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P115** | Tapo |  | EU, US | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.1.3); AES 80 lv2 (1.2.3) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P116M** | Tapo |  | IN | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.4.4) | standalone | yes (1.4.4) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P125** | Tapo |  |  |  | `SMART.TAPOPLUG` | smart | KLAP v2 80 (expected) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P125M** | Tapo |  | US | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.1.0, 1.4.4) | standalone | yes (1.1.0, 1.4.4) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **TP10** | Tapo |  | IT | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.2.5) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **TP15** | Tapo |  | US | 1.0 | `SMART.TAPOPLUG` | smart | AES 80 lv2 (1.0.3) | standalone | yes (1.0.3) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |

- **EP25**: Energy meter, HomeKit setup information. Hardware 1.0 speaks the IOT dialect over XOR; hardware 2.6 is a SMART.KASAPLUG that announced AES (1.0.1, 1.0.2), then KLAP (1.0.3), then TPAP (1.4.1).
- **HS100**: Hardware 4.1 (UK) firmware 1.1.0 announces KLAP without a login version (first-generation hashes) on HTTP 80 while keeping the IOT dialect.
- **HS110**: Energy meter (emeter module, feature TIM:ENE).
- **KP115**: Energy meter (emeter module, feature TIM:ENE).
- **KP125**: Energy meter (emeter module, feature TIM:ENE).
- **KP125M**: Energy meter. AES (1.1.3), KLAP (1.2.3), TPAP (1.4.1) with dac 1 and noc 1 in its offer, which client/probe.py takes like any other offer; the family is then refused as a plug.
- **KP401**: Outdoor plug.
- **P100**: Basic plug. AES without login version (1.1.3), AES login version 2 (1.3.7), KLAP (1.4.0).
- **P105**: Automatic switch-off (component auto_off).
- **P110**: Energy meter. AES (1.0.7 without login version, 1.2.3), KLAP (1.3.0, 1.3.1), TPAP (EU 1.4.0).
- **P110M**: Energy meter. TPAP with key exchange suites 2 and 5 and with dac 1 and noc 1 on FR 1.4.1, an offer client/probe.py takes like any other; the family is then refused as a plug.
- **P115**: Energy meter.
- **P116M**: Energy meter (components realtime_emeter, energy_unit).

### Power strips

Multi-outlet devices whose outlets are children of the strip (see
[plugs-and-switches.md](plugs-and-switches.md)).

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **EP40** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.2) | standalone parent; children 2 × outlets |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **EP40M** | Kasa |  | US | 1.0 | `SMART.KASAPLUG` | smart | KLAP v2 80 lv2 (1.1.0) | standalone parent; children 2 × `plug.powerstrip.sub-plug` | yes (1.1.0) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **HS107** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.8) | standalone parent; children 2 × outlets |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **HS300** | Kasa |  | US | 1.0, 2.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.3, 1.0.10, 1.0.12, 1.0.21) | standalone parent; children 6 × outlets |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KP200** | Kasa |  | US | 3.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.3) | standalone parent; children 2 × outlets |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KP303** | Kasa |  | UK, US | 1.0, 2.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.3, 1.0.9) | standalone parent; children 3 × outlets |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KP400** | Kasa |  | US | 1.0, 2.0, 3.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.3, 1.0.4, 1.0.6, 1.0.10) | standalone parent; children 2 × outlets |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **P210M** | Tapo |  | US | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.0.3) | standalone parent; children 2 × `plug.powerstrip.sub-plug` | yes (1.0.3) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P300** | Tapo |  | EU | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.0.13, 1.0.15); AES 80 lv2 (1.0.7) | standalone parent; children 3 × `plug.powerstrip.sub-plug` |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P304** | Tapo |  |  |  | `SMART.TAPOPLUG` | smart | KLAP v2 80 (expected) | standalone parent |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P304M** | Tapo |  | UK | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.0.3) | standalone parent; children 4 × `plug.powerstrip.sub-plug` | yes (1.0.3) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P306** | Tapo |  | US | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.1.2) | standalone parent; children 4 × `plug.powerstrip.sub-plug`; 1 × `plug.powerstrip.sub-bulb` |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P316** | Tapo |  |  |  | `SMART.TAPOPLUG` | smart | KLAP v2 80 (expected) | standalone parent |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **P316M** | Tapo |  | US | 1.6 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.0.5) | standalone parent; children 6 × `plug.powerstrip.sub-plug` | yes (1.0.5) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **TP25** | Tapo |  | US | 1.0 | `SMART.TAPOPLUG` | smart | AES 80 lv2 (1.0.2) | standalone parent; children 2 × `plug.powerstrip.sub-plug` | yes (1.0.2) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |

- **EP40**: Outdoor, 2 outlets.
- **EP40M**: Outdoor, 2 outlets as children of category plug.powerstrip.sub-plug.
- **HS107**: 2 outlets.
- **HS300**: 6 outlets, energy meter per outlet.
- **KP200**: In-wall, 2 outlets.
- **KP303**: 3 outlets.
- **KP400**: Outdoor, 2 outlets.
- **P210M**: 2 outlets, energy meter per outlet.
- **P300**: 3 outlets.
- **P304**: Name without the M suffix of the P304M.
- **P304**: Unconfirmed: whether it is a product of its own or the P304M under a shorter name: a discovery answer would confirm it.
- **P304M**: 4 outlets, energy meter per outlet.
- **P306**: 4 outlets of category plug.powerstrip.sub-plug and one child of category plug.powerstrip.sub-bulb, of type SMART.TAPOBULB.
- **P306**: Unconfirmed: the physical output behind the plug.powerstrip.sub-bulb child: the product sheet or a test would confirm it.
- **P316**: Name without the M suffix of the P316M.
- **P316**: Unconfirmed: whether it is a product of its own or the P316M under a shorter name: a discovery answer would confirm it.
- **P316M**: 6 outlets, energy meter.
- **TP25**: Outdoor, 2 outlets.

### Wall switches

In-wall switches and the S110E switch module reached directly, and the
battery-free sub-GHz switches S210 and S220 reached through a smart hub (see
[plugs-and-switches.md](plugs-and-switches.md) and
[hub-children.md](hub-children.md)).

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **HS200** | Kasa |  | US | 1.0, 2.0, 3.0, 5.0, 5.26 | `IOT.SMARTPLUGSWITCH`, `SMART.KASASWITCH` | iot, smart | XOR 9999 (1.0.2, 1.0.11, 1.1.2, 1.1.4, 1.1.5, 1.2.6, 1.5.7); KLAP v2 80 lv2 (1.0.3); TPAP 80 lv2 tls0 pake2 (1.4.0) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`, `smart_dialect_kind`) |
| **HS210** | Kasa |  | US | 1.0, 2.0, 3.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.10, 1.1.0, 1.1.5, 1.5.8) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KS200** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.8) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KS200M** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.8, 1.0.10, 1.0.11, 1.0.12) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KS205** | Kasa |  | US | 1.0 | `SMART.KASASWITCH` | smart | KLAP v2 80 lv2 (1.1.0); AES 80 lv2 (1.0.2) | standalone | yes (1.0.2, 1.1.0) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **S110E** | Tapo |  |  |  |  | smart |  | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **S210** | Tapo |  | EU | 1.0 | `SMART.TAPOSWITCH` | smart | via parent (1.9.0) | hub child of H100 (`subg.plugswitch.switch`) |  | [hub-children.md](hub-children.md), [plugs-and-switches.md](plugs-and-switches.md) | Supported (`switch`) |
| **S220** | Tapo |  | EU | 1.0 | `SMART.TAPOSWITCH` | smart | via parent (1.9.0) | hub child of H100 (`subg.plugswitch.switch`) |  | [hub-children.md](hub-children.md), [plugs-and-switches.md](plugs-and-switches.md) | Supported (`switch`) |
| **S500** | Tapo |  | US | 1.0 | `SMART.TAPOSWITCH` | smart | KLAP v2 80 lv2 (1.2.0) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **S505** | Tapo |  | US | 1.0 | `SMART.TAPOSWITCH` | smart | AES 80 lv2 (1.0.2) | standalone | yes (1.0.2) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **TS15** | Tapo |  | US | 1.0 | `SMART.TAPOSWITCH` | smart | KLAP v2 80 lv2 (1.2.2) | standalone | yes (1.2.2) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |

- **HS200**: Hardware 1.0 to 5.0 speak the IOT dialect; hardware 5.26 is a SMART.KASASWITCH: KLAP (1.0.3), TPAP (1.4.0).
- **HS200**: Unconfirmed: whether the hardware 5.26 announces TPAP only while third-party compatibility is off in the app and refuses the AES handshake with error 1003 while it is on: discovery answers taken with the option on and off would confirm it.
- **HS210**: 3-way switch.
- **KS200M**: Motion (PIR) and ambient light sensors (modules smartlife.iot.PIR and smartlife.iot.LAS).
- **KS205**: AES (1.0.2), KLAP (1.1.0).
- **S110E**: Wi-Fi switch module (relay with dry and wet contact modes) that joins the 2.4 GHz Wi-Fi network itself and is set up over Bluetooth; it pairs with no hub.
- **S110E**: Unconfirmed: its type string, transport and components, and with them whether it is refused by its kind, as the S505D is on every firmware, or by a scheme the client cannot take: a discovery answer would confirm them.
- **S210**: Battery-free sub-GHz wall switch paired with a hub (category subg.plugswitch.switch), one gang.
- **S220**: Battery-free sub-GHz wall switch paired with a hub (category subg.plugswitch.switch), two gangs.
- **S220**: Unconfirmed: whether each gang is a child of its own (slot_number 1 and 2): the child list of a hub with an S220 would confirm it.

### Dimmers

In-wall dimmers, a 3-way dimmer kit and plug-in dimmers (see
[plugs-and-switches.md](plugs-and-switches.md)).

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **ES20M** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.8, 1.0.11) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **HS220** | Kasa |  | US | 1.0, 2.0, 3.26 | `IOT.SMARTPLUGSWITCH`, `SMART.KASASWITCH` | iot, smart | XOR 9999 (1.0.3, 1.5.7); AES 80 lv2 (1.0.1) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`, `smart_dialect_kind`) |
| **KP405** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.5, 1.0.6) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KS220** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.13) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KS220M** | Kasa |  | US | 1.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.4) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **KS225** | Kasa |  | US | 1.0 | `SMART.KASASWITCH` | smart | KLAP v2 80 lv2 (1.1.0, 1.1.1); AES 80 lv2 (1.0.2) | standalone | yes (1.0.2, 1.1.0, 1.1.1) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **KS230** | Kasa |  | US | 1.0, 2.0 | `IOT.SMARTPLUGSWITCH` | iot | XOR 9999 (1.0.11, 1.0.14); KLAP v2 80 lv2 new_klap (1.1.4) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`legacy_iot`) |
| **P135** | Tapo |  | US | 1.0 | `SMART.TAPOPLUG` | smart | KLAP v2 80 lv2 (1.2.0); AES 80 lv2 (1.0.5) | standalone | yes (1.0.5, 1.2.0) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **S500D** | Tapo |  | US | 1.0 | `SMART.TAPOSWITCH` | smart | AES 80 lv2 (1.0.5) | standalone |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **S505D** | Tapo |  | US | 1.0 | `SMART.TAPOSWITCH` | smart | KLAP v2 80 lv2 (1.1.0); TPAP 80 lv2 tls0 pake2 (1.4.0) | standalone | yes (1.1.0, 1.4.0) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |
| **S515D** | Tapo |  | US | 1.6 | `SMART.TAPOSWITCH` | smart | KLAP v2 80 lv2 (1.0.4) | standalone | yes (1.0.4) | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |

- **ES20M**: In-wall dimmer with motion (PIR) and ambient light sensors.
- **ES20M**: Unconfirmed: whether the device locks up when polled often: a long polling test would confirm it.
- **HS220**: Hardware 1.0 and 2.0 speak the IOT dialect; hardware 3.26 is a SMART.KASASWITCH (AES on 1.0.1).
- **KP405**: Outdoor plug-in dimmer.
- **KS220M**: Dimmer with motion (PIR) and ambient light sensors.
- **KS225**: Components dimmer_calibration, preset, on_off_gradually. AES (1.0.2), KLAP (1.1.0, 1.1.1).
- **KS230**: 3-way dimmer kit. Hardware 2.0 firmware 1.1.4 announces KLAP login version 2 with new_klap 1 while keeping the IOT dialect.
- **P135**: Plug-in dimmer (component dimmer_calibration).
- **S505D**: TPAP on 1.4.0 with dac 1 and noc 1 in its offer, which client/probe.py takes like any other offer; the family is then refused as a switch.
- **S515D**: Dimmer with energy meter and a satellite_check component.
- **S515D**: Unconfirmed: whether satellite_check pairs a companion switch: a device with one would confirm it.

### Fan controls

The only fan of the catalogue is the wall control of a ceiling fan and its
light (see [plugs-and-switches.md](plugs-and-switches.md)).

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **KS240** | Kasa |  | US | 1.0 | `SMART.KASASWITCH` | smart | KLAP v2 80 lv2 (1.0.7); AES 80 lv2 (1.0.4, 1.0.5) | standalone parent; children 1 × `kasa.switch.outlet.sub-fan`; 1 × `kasa.switch.outlet.sub-dimmer` |  | [plugs-and-switches.md](plugs-and-switches.md) | Not supported (`smart_dialect_kind`) |

- **KS240**: Wall control of a ceiling fan and its light, hosting two children: kasa.switch.outlet.sub-fan (fan speed) and kasa.switch.outlet.sub-dimmer (light). AES (1.0.4, 1.0.5), KLAP (1.0.7).

### Bulbs

Bulbs and spots: dimmable white, tunable white and colour (see
[lighting.md](lighting.md)). The first-generation bulbs announce their
capabilities by `is_dimmable`, `is_color` and `is_variable_color_temp` in
`get_sysinfo`; the SMART bulbs by their components.

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **KL110** | Kasa |  | US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.8.11) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **KL110B** | Kasa |  | UN | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.8.11) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **KL120** | Kasa |  | US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.8.6, 1.8.11) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **KL125** | Kasa |  | US | 1.20, 2.0, 4.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.0.5, 1.0.7) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **KL130** | Kasa |  | EU, US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.8.8, 1.8.11) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **KL135** | Kasa |  | US | 1.0, 2.6 | `IOT.SMARTBULB` | iot | XOR 9999 (1.0.6, 1.0.9, 1.0.15) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **KL50** | Kasa |  | US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.1.13) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **KL60** | Kasa |  | UN, US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.1.4, 1.1.13) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **LB100** | Kasa |  | US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.8.11) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **LB110** | Kasa |  | US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.8.11) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **LB120** | Kasa |  |  |  | `IOT.SMARTBULB` | iot | XOR 9999 (expected) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **LB130** | Kasa |  | US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.8.11) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **LB230** | Kasa |  |  |  | `IOT.SMARTBULB` | iot | XOR 9999 (expected) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **L430C** | Tapo |  | EU | 1.0 | `SMART.TAPOBULB` | smart | KLAP v2 80 lv2 (1.0.4) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L430P** | Tapo |  | EU | 1.0 | `SMART.TAPOBULB` | smart | KLAP v2 80 lv2 (1.0.9) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L510** | Tapo | L510B, L510E | EU, US | 3.0 | `SMART.TAPOBULB` | smart | KLAP v2 80 lv2 (1.1.2); AES 80 lv2 (1.0.5) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L520** | Tapo |  |  |  | `SMART.TAPOBULB` | smart | KLAP v2 80 (expected) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L530** | Tapo | L530B, L530E | EU, TW, US | 2.0, 3.0 | `SMART.TAPOBULB` | smart | KLAP v2 80 lv2 (1.1.0, 1.1.1, 1.1.6, 1.1.9); AES 80 lv2 (1.0.6) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L530EA** | Tapo |  | EU | 1.0 | `SMART.TAPOBULB` | smart | KLAP v2 80 lv2 (1.4.2) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L531** | Tapo |  |  |  | `SMART.TAPOBULB` | smart | KLAP v2 80 (expected) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L535** | Tapo | L535B, L535E | EU | 3.0 | `SMART.TAPOBULB` | smart | KLAP v2 80 lv2 (1.1.8) | standalone | yes (1.1.8) | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L610** | Tapo |  |  |  | `SMART.TAPOBULB` | smart | KLAP v2 80 (expected) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L630** | Tapo |  | EU | 1.0 | `SMART.TAPOBULB` | smart | KLAP v2 80 lv2 (1.1.2) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |

- **KL110**: Dimmable white.
- **KL110B**: Dimmable white.
- **KL120**: Tunable white.
- **KL125**: Colour.
- **KL130**: Colour.
- **KL135**: Colour.
- **KL50**: Dimmable filament bulb.
- **KL60**: Dimmable filament bulb.
- **LB100**: Dimmable white.
- **LB110**: Dimmable white.
- **LB120**: Tunable white.
- **LB120**: Unconfirmed: transport and firmware: no device answer seen.
- **LB130**: Colour.
- **LB230**: Unconfirmed: capabilities, transport and firmware: no device answer seen.
- **L430C**: Colour, segment effects (components segment_effect, music_rhythm_bulb).
- **L430P**: Colour, segment effects (components segment_effect, music_rhythm_bulb).
- **L510**: Dimmable white. The identity read reports L510 while discovery announces the variant (L510B, L510E).
- **L520**: Dimmable white.
- **L530**: Colour. The identity read reports L530 while discovery announces the variant (L530B, L530E).
- **L530EA**: Colour. Reports L530EA itself; lists a tpap component on 1.4.2 while still announcing KLAP.
- **L531**: Colour.
- **L535**: Colour; variants L535E and L535B.
- **L610**: Dimmable white spot.
- **L630**: Colour spot (GU10).

### Light strips

LED strips, one colour for the whole strip or with addressable segments (see
[lighting.md](lighting.md)).

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **KL400L10** | Kasa |  | US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.0.10, 1.0.11) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **KL400L5** | Kasa |  | US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.0.5, 1.0.8, 1.0.11) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **KL420L5** | Kasa |  | US | 1.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.0.2, 1.0.7) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **KL430** | Kasa |  | UN, US | 1.0, 2.0 | `IOT.SMARTBULB` | iot | XOR 9999 (1.0.8, 1.0.9, 1.0.10, 1.0.11) | standalone |  | [lighting.md](lighting.md) | Not supported (`legacy_iot`) |
| **L900** | Tapo | L900-10, L900-5 | EU, US | 1.0 | `SMART.TAPOBULB` | smart | KLAP v2 80 lv2 (1.1.0); AES 80 (1.0.11); AES 80 lv2 (1.0.17) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L920** | Tapo | L920-5 | EU, US | 1.0 | `SMART.TAPOBULB` | smart | KLAP v2 80 lv2 (1.1.0, 1.1.3); AES 80 (1.0.7) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |
| **L930** | Tapo | L930-5 | EU, US | 1.0 | `SMART.TAPOBULB` | smart | KLAP v2 80 lv2 (1.1.2, 1.2.5) | standalone |  | [lighting.md](lighting.md) | Not supported (`smart_dialect_kind`) |

- **KL400L10**: Light strip: IOT.SMARTBULB with a length member.
- **KL400L5**: Light strip: IOT.SMARTBULB with a length member.
- **KL420L5**: Light strip: IOT.SMARTBULB with a length member (50 zones).
- **KL430**: Light strip: IOT.SMARTBULB with a length member (16 zones).
- **L900**: One colour for the whole strip (components light_strip_lighting_effect, music_rhythm). Reports L900 while discovery announces L900-5 or L900-10.
- **L920**: Addressable segments (components segment, segment_effect).
- **L930**: Addressable segments and a white channel.

### Smart hubs

Hubs of sub-GHz sensors, buttons, switches and radiator valves, speaking the
SMART dialect over plain HTTP (see [hubs.md](hubs.md)). Both answer the same
reads: `get_device_info`, `component_nego`, `get_child_device_list`,
`get_child_device_component_list`, `get_alarm_configure`,
`get_support_alarm_type_list`, `get_support_child_device_category`,
`get_led_info`, `get_device_usage`, `get_device_load_info`,
`get_inherit_info`, `get_matter_setup_info`, `get_wireless_scan_info` and the
firmware reads.

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **KH100** | Kasa |  | EU, UK | 1.0 | `SMART.KASAHUB` | smart | KLAP v2 80 lv2 (1.5.12, 1.7.5); AES 80 lv2 (1.2.3, 1.5.6); TPAP 80 lv2 tls0 pake2 (1.8.0) | standalone parent; children `subg.trigger.temp-hmdt-sensor`: T310; `subg.trv`: KE100, KE110 | yes (1.7.5) | [hubs.md](hubs.md) | Supported (`hub`) |
| **H100** | Tapo |  | AU, EU | 1.0 | `SMART.TAPOHUB` | smart | KLAP v2 80 lv2 (1.5.23); AES 80 lv2 (1.2.3, 1.5.5, 1.5.10); TPAP 80 (expected) | standalone parent; children `subg.plugswitch.switch`: S210, S220; `subg.trigger.motion-sensor`: T100; `subg.trigger.contact-sensor`: T110; `subg.trigger.water-leak-sensor`: T300; `subg.trigger.temp-hmdt-sensor`: T310, T315; `subg.trigger.button`: S200B, S200D; `subg.trv`: KE100 | yes (1.5.5, 1.5.10, 1.5.23) | [hubs.md](hubs.md) | Supported (`hub`) |

- **KH100**: Kasa sensor hub, SMART dialect on HTTP 80; accepts children of categories subg.trv, subg.trigger, subg.plugswitch; lists the components tpap, noc, migrate and support_presence_sensor on 1.7.5 while still announcing KLAP. Firmware 1.8.0 announces the management scheme TPAP with lv 2, tpap_preferred true and the offer {"tls":0,"dac":1,"noc":1,"pake":[2],"port":80}, and takes the SPAKE2+ login on port 80. MAC addresses starting with A8:42:A1, F0:A7:31 and 0C:EF:15 are seen; the DHCP matchers of the integration take host names starting with kh1 from each of them.
- **KH100**: Unconfirmed: host names starting with kh1: a DHCP request of the hub would confirm it.
- **H100**: Sensor hub, SMART dialect on HTTP 80; siren with alarm types; accepts children of categories subg.trigger, subg.trv, subg.plugswitch. EU firmware 1.2.3, 1.5.5 and 1.5.10 announce AES, AU 1.5.23 announces KLAP. MAC addresses starting with 3C:52:A1 (EU) and 9C:A2:F4 (AU) are seen; the DHCP matchers of the integration take host names starting with h1 from each of them.
- **H100**: Unconfirmed: TPAP on firmware 1.7.10, which then answers the KLAP handshake with HTTP 403 while Third-Party Compatibility is off: a discovery answer of that firmware would confirm it.
- **H100**: Unconfirmed: host names starting with h1: a DHCP request of the hub would confirm it.

Unconfirmed: whether an H100 or KH100 that announces AES also accepts KLAP;
a KLAP handshake sent to such a hub would confirm it. Unconfirmed: what
`support_presence_sensor` on the KH100 1.7.5 enables; no presence child has
been seen.

### Hub child sensors

Battery sensors paired with a smart hub or a camera hub; they have no address
and are reached through their hub (see [hub-children.md](hub-children.md),
and [camera-hubs.md](camera-hubs.md) for those paired with a camera hub). They
share the components `battery_detect`, `trigger_log`, `firmware` and
`localSmart`.

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **T100** | Tapo |  | EU, US | 1.0 | `SMART.TAPOSENSOR` | smart | via parent (1.12.0) | hub child of H100 (`subg.trigger.motion-sensor`) |  | [hub-children.md](hub-children.md) | Supported (`motion_sensor`) |
| **T110** | Tapo |  | EU, US | 1.0 | `SMART.TAPOSENSOR` | smart | via parent (1.8.0, 1.9.0) | hub child of H100, H200 (`subg.trigger.contact-sensor`) |  | [hub-children.md](hub-children.md), [camera-hubs.md](camera-hubs.md) | Supported (`contact_sensor`) |
| **T300** | Tapo |  | EU | 1.0 | `SMART.TAPOSENSOR` | smart | via parent (1.7.0) | hub child of H100 (`subg.trigger.water-leak-sensor`) |  | [hub-children.md](hub-children.md) | Supported (`leak_sensor`) |
| **T310** | Tapo |  | EU, US | 1.0 | `SMART.TAPOSENSOR` | smart | via parent (1.5.0) | hub child of H100, H200, KH100 (`subg.trigger.temp-hmdt-sensor`) |  | [hub-children.md](hub-children.md), [camera-hubs.md](camera-hubs.md) | Supported (`climate_sensor`) |
| **T315** | Tapo |  | EU, US | 1.0 | `SMART.TAPOSENSOR` | smart | via parent (1.7.0, 1.8.0) | hub child of H100, H200 (`subg.trigger.temp-hmdt-sensor`) |  | [hub-children.md](hub-children.md), [camera-hubs.md](camera-hubs.md) | Supported (`climate_sensor`) |

- **T100**: Motion sensor (component sensitivity).
- **T110**: Contact sensor.
- **T300**: Water leak sensor.
- **T310**: Temperature and humidity sensor.
- **T315**: Temperature and humidity sensor with a display.

### Buttons

A button and a remote dimmer paired with a smart hub or a camera hub (see
[hub-children.md](hub-children.md)). They report no state in the child list:
their presses and rotations are only found in the trigger log of the child.

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **S200B** | Tapo |  | EU, US | 1.0 | `SMART.TAPOSENSOR` | smart | via parent (1.11.0, 1.12.0) | hub child of H100, H200 (`subg.trigger.button`) |  | [hub-children.md](hub-children.md), [camera-hubs.md](camera-hubs.md) | Supported (`button`) |
| **S200D** | Tapo |  | EU | 1.0 | `SMART.TAPOSENSOR` | smart | via parent (1.11.0, 1.12.0) | hub child of H100 (`subg.trigger.button`) |  | [hub-children.md](hub-children.md) | Supported (`button`) |

- **S200B**: Button: presses are only readable in the trigger log of the child (get_trigger_logs); component double_click.
- **S200D**: Remote dimmer: rotations and presses in the trigger log of the child; component double_click.

Unconfirmed: whether the trigger log of an S200B paired with an H200 is
readable on current firmware (it was seen empty on one unit); a read of
`get_trigger_logs` through an H200 would confirm it.

### Thermostatic valves

Radiator valves paired with a smart hub (see
[hub-children.md](hub-children.md)). The Kasa valves pair with the Tapo H100
as well as with the Kasa KH100.

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **KE100** | Kasa |  | EU, UK | 1.0 | `SMART.KASAENERGY` | smart | via parent (2.4.0, 2.6.0, 2.8.0, 2.15.0) | hub child of H100, KH100 (`subg.trv`) |  | [hub-children.md](hub-children.md) | Supported (`thermostat`) |
| **KE110** | Kasa |  | EU | 1.0 | `SMART.KASAENERGY` | smart | via parent (1.4.0) | hub child of KH100 (`subg.trv`) |  | [hub-children.md](hub-children.md) | Supported (`thermostat`) |

- **KE100**: Radiator valve (category subg.trv, type SMART.KASAENERGY), paired with a KH100 or an H100.
- **KE110**: Radiator valve with humidity and boost mode (category subg.trv, type SMART.KASAENERGY).

### Cameras

The Tapo cameras speak the camera dialect over the camera HTTPS channel on
port 443, with the login generation 3 announced as `encrypt_type` `["3"]`;
the newest firmware moves to TPAP on the same port. Their features are
described in [cameras/README.md](cameras/README.md) and the documents it
links; the battery cameras in [cameras/power.md](cameras/power.md); the
cameras paired with a camera hub in [camera-hubs.md](camera-hubs.md).
Components tell the variants apart: pan and tilt (`ptz`, `patrol`,
`smartTrack`), spotlight (`whiteLamp`), floodlight (`floodlight`), battery
(`battery`), and most models list baby-cry, tamper and line crossing
detections. The C121, C230, C235WB, C400, C411, C51A, C530W, C545D, C615F,
TC46, TC71 and TC90 have not been tested with the integration: it drives
them like every camera of the dialect.

The Kasa cameras of the first generation (EC60, EC70, EC71, KC100, KC110,
KC200) belong to the legacy IOT line instead: settings over LINKIE on
HTTPS 10443 or system information over XOR on TCP 9999, video on HTTPS
19443. The Kasa KC401 and KC420WS serve their video over the same Kasa
stream on HTTPS 19443; no control path is known for them. The KC300,
paired with a Kasa KH300 hub, has no known control path.
See [Kasa cameras of the first generation](cameras/README.md#kasa-cameras-of-the-first-generation).

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **EC60** | Kasa |  | US | 4.0 | `IOT.IPCAMERA` | iot | LINKIE 10443 (2.3.22); Kasa stream 19443 (expected) | standalone |  | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`legacy_iot`) |
| **EC70** | Kasa |  |  |  | `IOT.IPCAMERA` | iot | XOR 9999 (expected); Kasa stream 19443 (expected) | standalone |  | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`legacy_iot`) |
| **EC71** | Kasa |  |  |  | `IOT.IPCAMERA` | iot | XOR 9999 (expected); Kasa stream 19443 | standalone |  | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`legacy_iot`) |
| **KC100** | Kasa |  |  |  | `IOT.IPCAMERA` | iot | LINKIE 10443 (expected); Kasa stream 19443 (expected) | standalone |  | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`legacy_iot`) |
| **KC110** | Kasa |  |  |  | `IOT.IPCAMERA` | iot | LINKIE 10443 (expected); Kasa stream 19443 (expected) | standalone |  | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`legacy_iot`) |
| **KC200** | Kasa |  |  |  | `IOT.IPCAMERA` | iot | LINKIE 10443 (expected); Kasa stream 19443 (expected) | standalone |  | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`legacy_iot`) |
| **KC300** | Kasa |  |  |  |  |  | Kasa stream 19443 (expected) | hub child of KH300 |  | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`parent_not_supported`, `unknown_channel`) |
| **KC401** | Kasa |  |  |  |  |  | Kasa stream 19443 | standalone |  | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`unknown_channel`) |
| **KC420WS** | Kasa |  |  |  |  |  | Kasa stream 19443 | standalone |  | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`unknown_channel`) |
| **C100** | Tapo |  |  | 4.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.3.14) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C101** | Tapo |  | US | 5.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv4 (1.4.3); TPAP 443 tls1 pake2 (1.4.3) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C110** | Tapo |  | EU | 2.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.4.3) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C120** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C121** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C200** | Tapo |  |  | 1.0, 5.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.3.17); TPAP 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C201** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C206** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C210** | Tapo |  | EU | 1.0, 2.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.3.11, 1.4.2, 1.4.3, 1.4.7) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C211** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C216** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C220** | Tapo |  | EU | 1.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.2.2, 1.2.5) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C225** | Tapo |  | US | 2.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.0.11) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C230** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C235WB** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md), [cameras/power.md](cameras/power.md) | Supported (`camera`) |
| **C236** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C246D** | Tapo |  |  | 1.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C250** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C260** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C310** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C320WS** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C325WB** | Tapo |  | EU | 1.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.1.17, 1.4.4) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C400** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | via parent | hub child of H200 (`camera`) |  | [cameras/README.md](cameras/README.md), [camera-hubs.md](camera-hubs.md), [cameras/power.md](cameras/power.md) | Supported (`camera`) |
| **C401** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C402** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C403** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C410** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C411** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md), [cameras/power.md](cameras/power.md) | Supported (`camera`) |
| **C420** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone or hub child of H200 (`camera`) |  | [cameras/README.md](cameras/README.md), [camera-hubs.md](camera-hubs.md) | Supported (`camera`) |
| **C420S2** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C425** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C460** | Tapo |  | CA | 1.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.2.0) | standalone |  | [cameras/README.md](cameras/README.md), [cameras/power.md](cameras/power.md) | Supported (`camera`) |
| **C500** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C510W** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected); TPAP 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C51A** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C520WS** | Tapo |  | US | 1.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.2.8) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C530W** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C530WS** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C545D** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C560WS** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C575D** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C610** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C615F** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md), [cameras/power.md](cameras/power.md) | Supported (`camera`) |
| **C710** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C720** | Tapo |  | US | 1.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.2.3) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **C840** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC40** | Tapo |  | EU | 2.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.0.4) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC46** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC55** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC60** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC65** | Tapo |  |  | 1.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.3.9) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC70** | Tapo |  |  | 3.0 | `SMART.IPCAMERA` | camera | Camera HTTPS 443 lv3 (1.3.11) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC71** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC72** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC82** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC85** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md) | Supported (`camera`) |
| **TC90** | Tapo |  |  |  | `SMART.IPCAMERA` | camera | Camera HTTPS 443 (expected) | standalone |  | [cameras/README.md](cameras/README.md), [cameras/power.md](cameras/power.md) | Supported (`camera`) |

- **EC60**: First-generation Kasa camera: type IOT.IPCAMERA nested one level deeper in the system information, reached over the LINKIE channel on HTTPS 10443.
- **EC60**: Unconfirmed: which LINKIE path and account it answers (/data/LINKIE2.json with admin, or /data/LINKIE.json with the Kasa account), and its video on HTTPS 19443: a request to each would confirm them.
- **EC70**: Kasa camera: system information over the legacy XOR transport on TCP 9999, video on HTTPS 19443 with the Kasa account as Basic credentials; no settings channel known.
- **EC70**: Unconfirmed: type string IOT.IPCAMERA: a legacy discovery answer would confirm it.
- **EC70**: Unconfirmed: the Base64 form of the password in the Basic credentials of the video, which the EC71 takes: a stream request would confirm it.
- **EC71**: Kasa camera named next to the EC70; video over the Kasa stream on HTTPS 19443, with the Base64 form of the password.
- **EC71**: Unconfirmed: type string and system information on TCP 9999, given by the EC70: a legacy discovery answer would confirm them.
- **KC100**: First-generation Kasa camera: settings over LINKIE on HTTPS 10443 at /data/LINKIE.json, with the Kasa account e-mail and the MD5 of its password as Basic credentials; video on HTTPS 19443.
- **KC100**: Unconfirmed: type string (IOT.IPCAMERA expected), firmware, and whether it also answers /data/LINKIE2.json with admin: a legacy discovery answer and a request to that path would confirm them.
- **KC110**: First-generation Kasa camera: settings over LINKIE on HTTPS 10443 at /data/LINKIE.json, with the Kasa account e-mail and the MD5 of its password as Basic credentials; video on HTTPS 19443.
- **KC110**: Unconfirmed: type string (IOT.IPCAMERA expected), firmware, and whether it also answers /data/LINKIE2.json with admin: a legacy discovery answer and a request to that path would confirm them.
- **KC200**: First-generation Kasa camera: settings over LINKIE on HTTPS 10443 at /data/LINKIE.json, with the Kasa account e-mail and the MD5 of its password as Basic credentials; video on HTTPS 19443.
- **KC200**: Unconfirmed: type string (IOT.IPCAMERA expected), firmware, and whether it also answers /data/LINKIE2.json with admin: a legacy discovery answer and a request to that path would confirm them.
- **KC300**: Kasa battery camera paired with a KH300 hub.
- **KC300**: Unconfirmed: port 19443 answers something other than JSON, the camera is set up with a Kasa account only, and whether that port is the camera's or its hub's is not known: a capture of the Kasa app would confirm its protocol.
- **KC401**: Kasa Spot indoor 2K camera; video over the Kasa stream on HTTPS 19443, with the Kasa account e-mail and the Base64 form of its password.
- **KC401**: Unconfirmed: type string, control channel, and whether it answers the legacy discovery on UDP 9999 as the first-generation cameras do, which the integration would refuse as legacy_iot rather than unknown_channel: a discovery answer would confirm them.
- **KC420WS**: Kasa outdoor 2K camera with two spotlights and a siren, on mains power; video over the Kasa stream on HTTPS 19443, with the Kasa account e-mail and the Base64 form of its password.
- **KC420WS**: Unconfirmed: type string, control channel, and whether it answers the legacy discovery on UDP 9999 as the first-generation cameras do, which the integration would refuse as legacy_iot rather than unknown_channel: a discovery answer would confirm them.
- **C101**: Hardware 5.0 firmware 1.4.3 announces login generation 4 and a tpap object (key exchange suite 2, port 443, tls 1) in the same discovery answer; the SPAKE2+ login is then the one to use.
- **C121**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **C121**: Unconfirmed: firmware 1.9.x: one unit refused the first login request with -40211 while an identical unit answered the -40413 challenge, until Third-Party Compatibility was switched off and on with the camera online; firmware 1.9.4 gives the remaining lockout time in result.sec_left; firmware 1.3.2 changed the audio of its recordings: login captures and a recording of these firmware would confirm them.
- **C200**: Pan and tilt.
- **C200**: Unconfirmed: TPAP on hardware 5.0 firmware 1.4.6: a discovery answer would confirm it.
- **C210**: Pan and tilt.
- **C220**: Pan and tilt.
- **C225**: Pan and tilt.
- **C230**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **C230**: Unconfirmed: pan and tilt: its component list (ptz) would confirm it.
- **C230**: Unconfirmed: firmware 1.9.1 logs in with SPAKE2+ (TPAP) and refuses the account while Third-Party Compatibility is off; firmware 1.4.2 negotiates only TLS 1.2 with ECDHE suites; a preset delete answers success while keeping the preset: a discovery answer and captures would confirm them.
- **C235WB**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **C235WB**: Unconfirmed: battery or solar powered, with an ONVIF service that sleeps: its component list and a port scan would confirm it.
- **C246D**: Dual-lens camera.
- **C320WS**: Unconfirmed: hardware 2.0: manualFloodlightOp refused with -40106 and no manual alarm request accepted: a diagnostics file and a capture of the Tapo app would confirm it.
- **C325WB**: Spotlight (component whiteLamp).
- **C400**: Battery camera sold in a kit with an H200 camera hub, paired with it under the category camera.
- **C400**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **C400**: Unconfirmed: whether it also joins the Wi-Fi network on its own, as the C420 does: a discovery answer would confirm it.
- **C400**: Unconfirmed: the hub of a version 2 kit reported child_num 2 with an empty child list: the child lists of such a hub would confirm it.
- **C401**: Unconfirmed: power source (battery by its product line): its component list would confirm it.
- **C402**: Unconfirmed: power source (battery by its product line): its component list would confirm it.
- **C403**: Unconfirmed: power source (battery by its product line): its component list would confirm it.
- **C410**: Unconfirmed: power source (battery by its product line): its component list would confirm it.
- **C411**: Also sold as a solar kit.
- **C411**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **C411**: Unconfirmed: power source (battery by its product line): its component list would confirm it.
- **C420**: Unconfirmed: power source (battery by its product line): its component list would confirm it.
- **C425**: Unconfirmed: power source (battery by its product line): its component list would confirm it.
- **C460**: Battery and solar camera (component battery). Discovery of firmware 1.2.2 announces no scheme in mgt_encrypt_schm and only the encrypt_type list.
- **C460**: Unconfirmed: whether the device offers RTSP and ONVIF: a port scan of the device would confirm it.
- **C510W**: Unconfirmed: TPAP on firmware 1.3.4: a discovery answer would confirm it.
- **C51A**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **C51A**: Unconfirmed: firmware 1.3.4 refuses the first login request with -40211, for the secure and the hashed login alike: a login capture would confirm it.
- **C520WS**: Pan and tilt, spotlight (component whiteLamp).
- **C520WS**: Unconfirmed: hardware 2.0 firmware 1.2.6: getLastAlarmInfo, getAlarmConfig and getSirenTypeList fail while getAlertTypeList lists three sounds (Siren, Emergency, Red Alert), and the native do move is refused with -40107: a diagnostics file of that firmware would confirm it.
- **C530W**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **C530W**: Unconfirmed: pan and tilt, with a surveillance mode of the Tapo app that patrols the presets: its component list (ptz, patrol) would confirm it.
- **C545D**: Dual-lens camera.
- **C545D**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **C545D**: Unconfirmed: pan and tilt of one of its lenses, and a tap-to-locate function of the Tapo app whose request is unknown: getAllChnInfo, its component list and a capture of the app would confirm them.
- **C560WS**: Unconfirmed: firmware 1.1.10 logs in with SPAKE2+ (TPAP), and its AI person detection sets bit 19 of events_1 (type 20): a discovery answer and a recording index would confirm them.
- **C575D**: Dual-lens camera: one MPEG-TS program per lens in the media stream.
- **C610**: Unconfirmed: power source (battery by its product line): its component list would confirm it.
- **C615F**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **C615F**: Unconfirmed: power source (battery by its product line): its component list would confirm it.
- **C720**: Floodlight (component floodlight).
- **C840**: Camera with a music player.
- **C840**: Unconfirmed: the music player and its requests: a capture of the app would confirm them.
- **TC40**: Pan and tilt, spotlight (component whiteLamp).
- **TC46**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **TC46**: Unconfirmed: firmware 1.1.10 refuses the manual alarm (manual_msg_alarm) with -40106: a capture of the Tapo app starting the alarm would confirm the request it takes.
- **TC55**: Floodlight camera.
- **TC55**: Unconfirmed: three PIR sensors, each with its own switch and sensitivity (pir_detection): its component list would confirm it.
- **TC70**: Pan and tilt.
- **TC71**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **TC71**: Unconfirmed: pan and tilt: its component list (ptz) would confirm it.
- **TC82**: Unconfirmed: power source (battery by its product line): its component list would confirm it.
- **TC82**: Unconfirmed: port 443 times out while it sleeps, and it can stay out of reach for 10 minutes to 2 hours: a diagnostics file would confirm it.
- **TC90**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **TC90**: Unconfirmed: battery with solar charging, the Tapo app showing a daily solar charge read by a request not known; a live view through the media service lags 5 to 10 s: its component list and a capture of the app would confirm them.

### Doorbells

Video doorbells, in the camera dialect, with the `ring` component (see
[doorbells.md](doorbells.md)). The D230 is seen paired with an H200 camera
hub; the D235 and D260 run on battery or on the doorbell wiring. The D210,
D260 and TD20 have not been tested with the integration. The Kasa KD110
is not of the camera dialect: it serves its video over the Kasa stream on
port 19443 (see [Kasa cameras of the first generation](cameras/README.md#kasa-cameras-of-the-first-generation)).

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **KD110** | Kasa |  |  |  |  |  | Kasa stream 19443 | standalone |  | [doorbells.md](doorbells.md), [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`unknown_channel`) |
| **D130** | Tapo |  | US | 1.0 | `SMART.TAPODOORBELL` | camera | Camera HTTPS 443 lv3 (1.1.9) | standalone |  | [doorbells.md](doorbells.md) | Supported (`doorbell`) |
| **D205** | Tapo |  |  |  | `SMART.TAPODOORBELL` | camera | Camera HTTPS 443 (expected) | standalone |  | [doorbells.md](doorbells.md) | Supported (`doorbell`) |
| **D210** | Tapo |  |  |  | `SMART.TAPODOORBELL` | camera | Camera HTTPS 443 (expected) | standalone |  | [doorbells.md](doorbells.md), [cameras/power.md](cameras/power.md) | Supported (`doorbell`) |
| **D225** | Tapo |  |  | 1.0 | `SMART.TAPODOORBELL` | camera | Camera HTTPS 443 (expected) | standalone |  | [doorbells.md](doorbells.md) | Supported (`doorbell`) |
| **D230** | Tapo |  | EU | 1.20 | `SMART.TAPODOORBELL` | camera | via parent (1.1.19) | hub child of H200 (`camera`) |  | [doorbells.md](doorbells.md), [camera-hubs.md](camera-hubs.md), [cameras/power.md](cameras/power.md) | Supported (`doorbell`) |
| **D235** | Tapo |  |  |  | `SMART.TAPODOORBELL` | camera | Camera HTTPS 443 (expected) | standalone |  | [doorbells.md](doorbells.md) | Supported (`doorbell`) |
| **D260** | Tapo |  |  |  | `SMART.TAPODOORBELL` | camera | Camera HTTPS 443 (expected) | standalone |  | [doorbells.md](doorbells.md), [cameras/power.md](cameras/power.md) | Supported (`doorbell`) |
| **TD20** | Tapo |  |  |  | `SMART.TAPODOORBELL` | camera | Camera HTTPS 443 (expected) | standalone |  | [doorbells.md](doorbells.md) | Supported (`doorbell`) |
| **TD21** | Tapo |  | EU | 2.0 | `SMART.TAPODOORBELL` | camera | Camera HTTPS 443 lv3 (1.1.5) | standalone |  | [doorbells.md](doorbells.md), [cameras/power.md](cameras/power.md) | Supported (`doorbell`) |

- **KD110**: Kasa video doorbell; video over the Kasa stream on HTTPS 19443, with the Kasa account e-mail and the Base64 form of its password.
- **KD110**: Unconfirmed: type string, and whether it answers the legacy discovery on UDP 9999, which the integration would refuse as legacy_iot rather than unknown_channel: a discovery answer would confirm them.
- **D210**: Battery doorbell.
- **D210**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **D210**: Unconfirmed: no ONVIF, and the last alarm updated neither by getLastAlarmInfo nor in its answer on UDP 20004: a diagnostics file taken after a press would confirm it.
- **D225**: Unconfirmed: power source: the test data of this repository models it on mains power, without a battery component; the component list of a device would confirm it.
- **D230**: Battery doorbell seen paired with an H200 (category camera, type SMART.TAPODOORBELL).
- **D235**: Hybrid doorbell: battery, or doorbell wiring.
- **D235**: Unconfirmed: audio in Opus in a private stream of the media session: a capture of its stream would confirm it.
- **D235**: Unconfirmed: RTSP and ONVIF while it runs on the doorbell wiring and is kept awake (power_mode wired_always_on): a port scan in that mode would confirm it.
- **D260**: Hybrid doorbell: battery, or doorbell wiring.
- **D260**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **D260**: Unconfirmed: on the doorbell wiring and kept awake it reports power or power_mode wired_always_on; firmware 1.6.8 sent no ring datagram until a hub was paired: its getDeviceInfo answer and a capture of a ring would confirm them.
- **TD20**: Variant of the D225 doorbell range.
- **TD20**: Unconfirmed: not tested on this model; a diagnostics file would confirm it.
- **TD20**: Unconfirmed: firmware 1.2.6, its power source, and a DHCP host name starting with td, two digits and an underscore, which the DHCP matcher of the integration expects: its getDeviceInfo answer and a DHCP request would confirm them.
- **TD21**: Battery doorbell (component wakeUp). Discovery carries encrypt_type ["3"] without encrypt_info.
- **TD21**: Unconfirmed: a host name starting with td, two digits and an underscore, which the DHCP matcher of the integration expects: a DHCP request of the doorbell would confirm it.

### Chimes

The chime is, with the smart hubs and the sub-GHz devices paired with them,
a device of the SMART dialect the integration drives (see
[chimes.md](chimes.md)).

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **D100C** | Tapo |  | US | 1.0 | `SMART.TAPOCHIME` | smart | KLAP v2 80 lv2 (1.1.3); TPAP 80 lv2 (expected) | standalone |  | [chimes.md](chimes.md) | Supported (`chime`) |

- **D100C**: Chime of the doorbells, SMART dialect over KLAP on HTTP 80; ringtone settings per paired doorbell.
- **D100C**: Unconfirmed: TPAP on HTTP port 80 with lv 2 on firmware 1.3.1, or after some time of use, while the KLAP handshake answers HTTP 403: a discovery answer and a handshake1 of such a chime would confirm it.

### Camera hubs

Hubs of battery cameras and doorbells, in the camera dialect over HTTPS 443
(see [camera-hubs.md](camera-hubs.md)). The H200 lists the components
`siren`, `subg` (sub-GHz radio), `childControl`, `childQuickSetup`,
`childInherit`, `hubRecord`, `hubPlayback` (1.3.6), `sdCard`, `preWakeUp`,
`ringLog`, `led` and `matter`; the H500 lists `hardDisk` (a built-in disk)
in place of `sdCard`, and `matterControl`. The Kasa KH300, hub of the KC300
cameras, speaks no known dialect (see
[Kasa cameras of the first generation](cameras/README.md#kasa-cameras-of-the-first-generation)).

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **KH300** | Kasa |  |  |  |  |  |  | standalone parent; children category not known: KC300 |  | [cameras/README.md](cameras/README.md#kasa-cameras-of-the-first-generation) | Not supported (`unknown_channel`) |
| **H200** | Tapo |  | EU, US | 1.0 | `SMART.TAPOHUB` | camera | Camera HTTPS 443 lv3 (1.3.2, 1.3.6); TPAP 443 (expected) | standalone parent; children `subg.trigger.contact-sensor`: T110; `subg.trigger.temp-hmdt-sensor`: T310, T315; `subg.trigger.button`: S200B; `camera`: C400, C420, D230 | yes (1.3.2, 1.3.6) | [camera-hubs.md](camera-hubs.md) | Supported (`hub`) |
| **H500** | Tapo |  | EU, US | 1.0 | `SMART.TAPOHUB` | camera | Camera HTTPS 443 lv3 (1.3.8, 1.3.18, 1.3.20); TPAP 443 (expected) | standalone parent | yes (1.3.18, 1.3.20) | [camera-hubs.md](camera-hubs.md) | Supported (`hub`) |

- **KH300**: Kasa hub of the KC300 cameras.
- **KH300**: Unconfirmed: type string, dialect and transport: a discovery answer would confirm them.
- **H200**: Camera hub, camera dialect on HTTPS 443; pairs battery cameras and doorbells (category camera) and sub-GHz sensors and buttons; memory card for its cameras; siren. Firmware 1.6 and later also store the recordings of up to 4 Wi-Fi cameras (getGeneralDeviceList); firmware 1.7.5 serves its recordings on TCP 8800 with a SHA-256 digest.
- **H200**: Unconfirmed: TPAP on port 443 on recent firmware, as for the cameras: a discovery answer of a recent firmware would confirm it.
- **H200**: Unconfirmed: whether some firmware (1.3.6, EU) lists a camera with the MAC address of the hub instead of its own, and whether a camera is listed under the device_id it reports in its own identity, which alone then tells it apart: the child list of such a hub next to the identity of its cameras would confirm it.
- **H500**: Camera hub (Smart HomeBase) with a built-in disk (component hardDisk) in place of a memory card; accepts the child category ipcamera; answers both child lists with start_index 0 and sum 0 and no list member, whatever is attached and whatever child_num says; lists its cameras and doorbells apart from its child list, with getGeneralDeviceList; siren volume as a numeric text.
- **H500**: Unconfirmed: TPAP on port 443 on later firmware, as for the cameras: a discovery answer announcing it would confirm it.
- **H500**: Unconfirmed: which devices child_num counts (cameras and doorbells only, as five hubs suggest), whether its child list ever holds a device, and whether it lists sub-GHz devices there: a child list of an H500 with sensors paired would confirm it.
- **H500**: Unconfirmed: the list of its cameras apart from its child list (getGeneralDeviceList), seen on 1.3.20 only and possibly refused on 1.3.18, with its 16 members per camera: the answer of an H500 on other firmware would confirm them.

### Robot vacuums

Robot vacuums and mops, in the SMART dialect on port 4433 (see
[robot-vacuums.md](robot-vacuums.md)). Components seen: `clean`, `map`,
`consumables`, `dust_bucket`, `mop`, `battery`, `speaker`,
`do_not_disturb`, `carpet_area`, `direction_control`, `goto_point`.

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **RV20 Max Plus** | Tapo |  | EU | 1.0 | `SMART.TAPOROBOVAC` | smart | TPAP 4433 lv2 tls2 pake2 (1.3.0); TLS token 4433 (1.0.7) | standalone | yes (1.3.0) | [robot-vacuums.md](robot-vacuums.md) | Not supported (`undriven_family`) |
| **RV30 Max** | Tapo |  | US | 1.0 | `SMART.TAPOROBOVAC` | smart | KLAP v2 4433 HTTPS (1.2.0) | standalone |  | [robot-vacuums.md](robot-vacuums.md) | Not supported (`undriven_family`) |
| **RV30 Max Plus** | Tapo |  |  |  | `SMART.TAPOROBOVAC` | smart | TPAP 4433 (expected) | standalone | unconfirmed | [robot-vacuums.md](robot-vacuums.md) | Not supported (`undriven_family`) |
| **RV30C** | Tapo | RV30C Mop |  |  | `SMART.TAPOROBOVAC` | smart | TLS token 4433 (expected) | standalone |  | [robot-vacuums.md](robot-vacuums.md) | Not supported (`undriven_family`) |
| **RV50 Pro Omni** | Tapo |  |  |  | `SMART.TAPOROBOVAC` | smart | TPAP 4433 (expected) | standalone |  | [robot-vacuums.md](robot-vacuums.md) | Not supported (`undriven_family`) |

- **RV20 Max Plus**: Firmware 1.0.7: plain JSON over TLS on port 4433 with a token (AES announced with HTTPS, no login version). Firmware 1.3.0: TPAP on 4433 (tls 2).
- **RV30 Max**: KLAP over HTTPS on port 4433.
- **RV30 Max Plus**: Unconfirmed: TPAP on port 4433 and Matter: a discovery answer and its component list would confirm them.
- **RV30C**: Variant RV30C Mop.
- **RV30C**: Unconfirmed: plain JSON over TLS on port 4433 (AES announced): a discovery answer would confirm it.
- **RV50 Pro Omni**: Unconfirmed: TPAP on port 4433: a discovery answer would confirm it.

### Locks

Wi-Fi door locks (see [locks.md](locks.md)). The discovery answer and the
identity read of a DL100 are known, and the identity read of a DL110,
reached over KLAP. The DL130 is known by name only.

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **DL100** | Tapo |  | US | 1.0 | `SMART.TAPOLOCK` | smart | Cloud key 80 (1.0.17) | standalone |  | [locks.md](locks.md) | Not supported (`smart_scheme`) |
| **DL110** | Tapo |  |  | 1.0 | `SMART.TAPOLOCK` | smart | KLAP v2 80 (1.0.9) | standalone |  | [locks.md](locks.md) | Not supported (`smart_dialect_kind`) |
| **DL130** | Tapo |  |  |  |  |  |  | standalone |  | [locks.md](locks.md) | Not supported (`unknown_channel`) |

- **DL100**: Wi-Fi door lock. Discovery announces SMART.TAPOLOCK with the scheme DLKLAP on HTTP 80 without HTTPS. Local channel on HTTP 80 (handshake at /app/handshake0, requests at /app/request) keyed by a control key obtained from the TP-Link cloud after a login to the cloud; the lock answers get_device_info and component_nego, and takes getDeviceInfo and setLockStatus in a request list; lock_status 0 locked and 1 unlocked; battery_percentage.
- **DL110**: Door lock; answers the smart dialect over KLAP on HTTP 80, with a camel-case getBatteryInfo.
- **DL110**: Unconfirmed: its discovery answer and region, and with it whether it announces KLAP, which smart_dialect_kind refuses, or DLKLAP as the DL100 does, which smart_scheme refuses: a UDP discovery answer would confirm them.
- **DL130**: Door lock known by name only.
- **DL130**: Unconfirmed: type string, dialect and transport: a discovery answer would confirm them.

### IR hubs

The IR hub H110 is an H1-series hub with an infrared blaster; the remote
profiles it stores are listed among its children (see
[ir-hubs.md](ir-hubs.md)). The H110C is known by name only.

| Model | Brand | Variants | Regions | Hardware | Type strings | Dialect | Transports, ports, login (firmware seen) | Attachment | Matter | Document | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **H110** | Tapo |  | EU | 1.0 | `SMART.TAPOHUB` | smart | KLAP v2 80 lv2 (1.4.4); TPAP 80 (expected) | standalone parent; children `ir.remote`: IR remote |  | [ir-hubs.md](ir-hubs.md) | Supported (`hub`) |
| **H110C** | Tapo |  |  |  | `SMART.TAPOHUB` | smart | KLAP v2 80 (expected) | standalone parent |  | [ir-hubs.md](ir-hubs.md) | Supported (`hub`) |
| **IR remote** | Tapo |  |  |  | `SMART.TAPOREMOTE` | smart | via parent | virtual child of H110 (`ir.remote`) |  | [ir-hubs.md](ir-hubs.md) | Not supported (`hub_child_category`) |

- **H110**: H1-series hub with an infrared blaster; stores IR remote profiles as children of type SMART.TAPOREMOTE and category ir.remote, listed in its child list (1.4.4). Lists subg.trv, subg.trigger and subg.plugswitch next to ir.remote among the categories it can pair (1.4.4). From firmware 1.5.4 its SPAKE2+ (TPAP) login asks for the password unchanged (passwd_id 4). The MAC address of an EU unit (1.4.4) starts with 18:69:45, from which the DHCP matchers of the integration take host names starting with h1.
- **H110**: Unconfirmed: whether it hosts sub-GHz devices on every firmware (an S200B and sensors are reported paired), and an internal remote entry whose identifier is the identifier of the hub followed by a suffix: its child list with a sub-GHz device paired would confirm them.
- **H110**: Unconfirmed: the port of the TPAP login of firmware 1.5.4, 80 as on the other SMART hubs: a discovery answer would confirm it.
- **H110**: Unconfirmed: its host name: a DHCP request of the hub would confirm it.
- **H110C**: IR hub of the H110 line, known by name only.
- **H110C**: Unconfirmed: type string SMART.TAPOHUB, SMART dialect and KLAP on HTTP 80, all given by the H110: a discovery answer would confirm them.
- **IR remote**: Remote profile stored on an IR hub, not a radio device: its keys are sent by name or by identifier; a profile whose model is AC is an air-conditioner profile.

## How the integration classifies a device

The integration drives the devices of the camera dialect (cameras, doorbells,
camera hubs and the cameras and doorbells paired with a camera hub), and in
the SMART dialect the chime and the smart hubs (H100, KH100, H110); the
sub-GHz sensors, buttons, switches and valves paired with a smart hub or a
camera hub are driven through their hub. It classifies a device in two
steps: an identification without credentials, which chooses the transport
and the dialect and can already turn the device down, then the login, whose
identity read gives the kind; the children of a hub take their kind from
the child list. The wire
details are in [protocols/discovery.md](../protocols/discovery.md); the code
is described in [integration/architecture.md](../integration/architecture.md).

### Identification without credentials

`async_probe` in `custom_components/tapo_kasa/client/probe.py` returns a
`TapoKasaProbe`: the connection parameters (`TapoKasaConnection`: host, port,
encryption, dialect, HTTPS, login version), and the MAC address, the model
without region and the type string when discovery revealed them.

1. **Discovery to the host alone.** The current discovery datagram (header
   `_HEADER`, RSA key of 2048 bits generated once outside the event loop by
   `_payload`, private half dropped) is sent through sockets connected to the
   host, to UDP 20002 and 20004 (`_DISCOVERY_PORTS`), every 0.7 s
   (`_DISCOVERY_INTERVAL`) for at most 2 s (`_DISCOVERY_WINDOW`). The first
   answer holding a `result` object is kept; the header of the answer is not
   checked. The legacy datagram (`{"system":{"get_sysinfo":{}}}` obfuscated
   with the autokey XOR, first key `0xAB`, `_LEGACY_QUERY`, `_LEGACY_KEY`)
   goes at the same intervals to UDP 9999 (`_LEGACY_PORT`); a host that
   answered it and has still given no current answer at the end of an
   interval is refused with `TapoKasaUnsupportedError(scheme="xor")`
   (`_LEGACY_SCHEME`). A device that answers both is taken from its current
   answer.
2. **Rules on the answer** (`_identify`):
   - an answer without a `device_type` text or without a `mgt_encrypt_schm`
     object is refused (`TapoKasaUnsupportedError`);
   - HTTPS is `mgt_encrypt_schm.is_support_https` being `true`; the login
     version is `mgt_encrypt_schm.lv` when positive, else the highest
     decimal generation of the `encrypt_type` list;
   - SPAKE2+ is offered when `tpap.pake` lists the suite 2 (`_SPAKE_SUITE`);
   - the scheme is `mgt_encrypt_schm.encrypt_type`, else
     `encrypt_info.sym_schm`, else `AES` when HTTPS is announced with the
     login generation 3 (`SECURE_GENERATION`), else `TPAP` when SPAKE2+ is
     offered;
   - the device speaks the camera dialect when its family is
     `SMART.IPCAMERA` or `SMART.TAPODOORBELL` (`_CAMERA_FAMILIES`), or when it
     announces `AES` or `TPAP` over HTTPS (`_CAMERA_SCHEMES`): this is how an
     H200 (`SMART.TAPOHUB` over HTTPS) is told from an H100 (`SMART.TAPOHUB`
     over HTTP);
   - the device is refused, with the scheme it announced, when its family
     does not start with `SMART` (`_FAMILY_PREFIX`: every `IOT.*` family), is
     `SMART.TAPOROBOVAC` (`_UNDRIVEN_FAMILIES`), announces outside the camera
     dialect a scheme other than `AES`, `KLAP` or `TPAP` (`_SMART_SCHEMES`),
     or offers outside the camera dialect a TPAP login the client cannot take
     (`offered_channel` in `custom_components/tapo_kasa/client/tpap.py`: a
     `pake` list without the suite 2 or with the suite 0 of setup mode, a
     `tls` other than 0 or 1, or no usable port; `dac` and `noc` take no
     part in the choice);
   - the encryption is, in the camera dialect, `TapoKasaEncryption.TPAP` when
     SPAKE2+ is offered or `TPAP` announced and
     `TapoKasaEncryption.PASSTHROUGH` (the camera HTTPS channel) otherwise;
     outside it, `TapoKasaEncryption.AES`, `KLAP` or `TPAP` as announced;
   - the port is the one typed by the user, else the announced one
     (`tpap.port` for a camera on TPAP, the port of the TPAP offer for a
     SMART device on TPAP, `mgt_encrypt_schm.http_port` otherwise), else 80
     (`KLAP_PORT`) over plain HTTP, 443 (`CAMERA_PORT`) for the camera
     dialect over HTTPS, or 4433 (`KLAP_HTTPS_PORT`) for a SMART device over
     HTTPS;
   - a device on KLAP has its known login version raised to 2 at least:
     every SMART device speaks the second version of KLAP.
3. **HTTP fallback** (`_async_probe_http`), when the host stays silent over
   UDP (across routed networks, for example). Four requests are tried in
   turn (`_HTTP_PROBES`), on the port typed by the user or the usual one,
   and the first one answered by a device of its scheme decides:
   - the discover request of the SPAKE2+ login (`_async_probe_tpap`), on
     plain HTTP port 80: an offer, or `tpap_preferred` true without an
     offer, means the SMART dialect over TPAP with the offered settings or
     the usual ones (plain HTTP, port 80, the account password); an offer
     the client cannot take is unsupported;
   - the first exchange of a KLAP handshake (`_async_probe_klap`): 16 random
     bytes posted to `http://<host>:80/app/handshake1`; an answer of status
     200 and 48 bytes means the SMART dialect over KLAP, its version left
     open until the login;
   - the RSA key exchange of the AES passthrough (`_async_probe_aes`),
     without logging in: a key handed out means the SMART dialect over AES,
     taken with login version 2 (Unconfirmed: that every AES firmware found
     this way expects it); a refusal with `1003` is taken as a firmware that
     moved to TPAP while it still announces AES, with the usual TPAP
     settings (Unconfirmed: that such firmware answers so); any other
     refusal leads to the next request;
   - the opening request of a camera login (`_async_probe_camera`):
     `{"method": "login", "params": {"cnonce": <16 upper-case hexadecimal
     digits>, "encrypt_type": "3", "username": "admin"}}` to
     `https://<host>:443/`. The error code -40211 (`CODE_MISSING_PARAMS`) or
     a `tpap.pake` listing the suite 2 means the camera dialect over TPAP;
     -40413 (`CODE_INVALID_NONCE`, the challenge) or -40401
     (`CODE_SESSION_EXPIRED`, older firmware) means the camera HTTPS
     channel, with the generations listed in `result.data.encrypt_type`.

   None of these answers reveals the type string, the model or the MAC
   address. A device whose logins are suspended ends the identification
   with `TapoKasaLockoutError` (error `account_locked`): the `discover`
   requests, the AES key exchange and the camera login request share the
   memory of suspended logins of the transports, so none of them is sent
   while a suspension is known, a camera that suspended its logins is not
   identified as a camera meanwhile, and a device that does not tell for
   how long is left alone for 30 minutes. One whose
   Third-Party Compatibility setting turns the client away with
   `TapoKasaCompatibilityError` (error `third_party_compatibility`). A host
   that none of the requests reaches is unreachable
   (`TapoKasaConnectionError`); a host that answers something else is
   unsupported.

A first-generation Kasa device is refused from its discovery answer: its
answer to the legacy datagram on UDP 9999 (scheme `xor`), or, on KLAP
firmware, its answer to the current datagram on UDP 20002, whose `IOT.*`
family `_identify` refuses. It reaches the HTTP fallback only when neither
datagram reaches it (from another network, for example). Unconfirmed:
whether such a device listens on TCP 80 or 443; if it does not, the flow
reports it as unreachable (`cannot_connect`) rather than unsupported. Trying
the flow with one would confirm it. A port typed in the address form
changes the port of every request, not the requests: none of them is
understood by the LINKIE port (10443) or the video port (19443) of a Kasa
camera, so the flow ends with
`cannot_connect` or `unsupported_device` there too (see
[Kasa cameras of the first generation](cameras/README.md#kasa-cameras-of-the-first-generation)).

### Kind of device

`device_kind` in `custom_components/tapo_kasa/client/device.py` gives a
`TapoKasaDeviceKind` (`custom_components/tapo_kasa/client/models.py`) from
the type string and the dialect:

| Dialect | Type string | Kind |
|---|---|---|
| camera | ends with `HUB` | `hub` |
| camera | contains `DOORBELL` | `doorbell` |
| camera | anything else | `camera` |
| SMART | ends with `HUB` | `hub` |
| SMART | contains `CHIME` | `chime` |
| SMART | anything else | refused (`TapoKasaUnsupportedError`) |

A device a hub lists has no identity read of its own: `_child_kind` in the
same file gives it a kind from the `category` of its entry
(`category_kind` in `custom_components/tapo_kasa/client/models.py`):

| Category | Kind |
|---|---|
| `subg.trigger.motion-sensor` | `motion_sensor` |
| `subg.trigger.contact-sensor` | `contact_sensor` |
| `subg.trigger.water-leak-sensor` | `leak_sensor` |
| `subg.trigger.temp-hmdt-sensor` | `climate_sensor` |
| `subg.trigger.button` | `button` |
| `subg.plugswitch.switch` | `switch` |
| `subg.trv` | `thermostat` |
| any other category starting with `subg.` | `accessory` (the entities common to every child) |
| `camera` or `ipcamera`, on a camera hub only | the kind of its `device_type` in the camera dialect |
| anything else (`ir.remote`, an entry without category) | none: left to the hub |

The kind decides what is read and offered: the reads of
`custom_components/tapo_kasa/client/catalog.py` carry the kinds they apply to,
and the lensed kinds (`LENSED_KINDS`: camera and doorbell) get the image,
sound, detection and recording reads, the streams and the events. The
identity read also decides whether a device is battery powered
(`TapoKasaDeviceInfo.battery_powered`: the `battery` component, a
`battery_percent` member, or `power` equal to `BATTERY`). A battery camera or
doorbell gets no stream and no ONVIF (`TapoKasaDeviceInfo.streams`) and is
refreshed every 600 s (`BATTERY_UPDATE_INTERVAL` in
`custom_components/tapo_kasa/const.py`) instead of every 30 s
(`UPDATE_INTERVAL`). A smart hub, and a camera hub with sub-GHz children,
is read every 5 s (`HUB_UPDATE_INTERVAL`), so that the states of its
children follow; each sub-GHz child has its own coordinator, refreshed every
600 s for its slower reads (see [hubs.md](hubs.md#refresh-strategy)).

### Devices paired with a hub

`async_connect` in `custom_components/tapo_kasa/client/device.py` asks a
device, in one query, for its identity and its components (`_NEGOTIATIONS`;
the lenses of a camera, the paired doorbells of a chime); only the identity
and, in the camera dialect, the components are required. A hub then reads
its child list and the components of its children (`_CHILD_LISTS`), page by
page. Each entry that gets a kind (see [Kind of device](#kind-of-device))
becomes a `TapoKasaDevice` that shares the connection of the hub, its
requests relayed by `control_child` (SMART) or `controlChild` (camera
dialect), its reachability given by the `online` or `status` member of its
entry; a write to a child the hub reports out of reach is refused at once
(`TapoKasaChildOfflineError`). The children are added and removed while the
entry runs, without a reload: a child appears with the first list read in
full that holds it (at most 64 new devices a day per entry, the others waiting), and
is removed once missing from three complete lists in a row,
or at once after an unpair from Home Assistant. A list that ends short, or
that a hub answers without the list itself, is not complete and adds or
removes nothing, whatever count of devices a camera hub announces in its
identity (`child_num`, which is used nowhere), while a list present and
empty is complete. A camera hub can also list cameras and doorbells apart
from its child list (`getGeneralDeviceList`, every camera of an H500), each a
device of the hub's entry with a few settings, and a camera or doorbell that
has a config entry of its own is left to that entry (see
[camera-hubs.md](camera-hubs.md#one-device-per-product)). The entries left to the hub
are logged once at debug level and listed, by category and model, under
`skipped` in the diagnostics. An entry with a malformed identifier, or with
a member of the wrong type, is skipped for that list, in the child list and
in the list of cameras listed apart alike, logged once at warning level and
listed there too when the list was read in full; an entry whose identifier
is not a text, an element that is not an object and an entry that names a
device an earlier entry of the list named, the first entry standing for
the device, also leave the list not read in full, which is logged at debug
level. A device whose state
comes from its entry alone goes out of reach after three such lists in a
row (see [camera-hubs.md](camera-hubs.md#malformed-entries)). The details are in
[hubs.md](hubs.md#paging), [hub-children.md](hub-children.md) and
[camera-hubs.md](camera-hubs.md#one-entry-for-the-hub-and-its-children).

### Why a model is not supported

The status column of the tables gives one or more of these reasons, with the
code used in [catalogue.json](catalogue.json):

| Code | Reason | Where it is decided | What the user sees |
|---|---|---|---|
| `legacy_iot` | Family of the IOT dialect | Refused by `_identify` (`_FAMILY_PREFIX`) when the device answers the current discovery (IOT devices on KLAP firmware); a device that only answers the legacy datagram on UDP 9999 is refused by `_async_discover` with the scheme `xor` | Error `unsupported_device` on the address form; `cannot_connect` when the datagrams get no answer (another network, for example) and nothing answers over HTTP |
| `smart_scheme` | SMART-dialect family announcing a scheme other than AES, KLAP or TPAP, or a TPAP login the client cannot take (setup mode, no account password, a `tls` mode other than 0 and 1, no usable port): the DL100 lock (`DLKLAP`); the robot vacuums do so as well but carry `undriven_family` instead | Refused by `_identify` (`_SMART_SCHEMES`, `offered_channel`) | Error `unsupported_device` on the address form |
| `smart_dialect_kind` | SMART-dialect family that is neither a hub nor a chime (plugs, strips, switches, bulbs and the other families reached directly) | Refused by `device_kind`: in `_async_identify` of `custom_components/tapo_kasa/config_flow.py` before any account is asked when discovery revealed the family, at login otherwise | Error `unsupported_device`, on the address form or on the account form |
| `undriven_family` | Robot vacuum | Refused by `_identify` (`_UNDRIVEN_FAMILIES`), whatever it announces | Error `unsupported_device` on the address form |
| `hub_child_category` | Paired with a hub under a category the integration leaves to the hub (`ir.remote`) | Left to the hub by `_child_kind` | No device and no entity; the entry is listed under `skipped` in the diagnostics |
| `parent_not_supported` | Paired only with a hub the integration does not drive (the KC300 of the Kasa KH300) | The hub itself is refused | Nothing |
| `unknown_channel` | Transport the client does not have, or not known | No transport registered for it (`create_transport` in `custom_components/tapo_kasa/client/transport.py`) | Depends on what the device answers; Unconfirmed for the DL130 lock and for the Kasa KC300, KC401, KC420WS, KD110 and KH300 |

### What happens to an unsupported device

- **Setup by the user.** The identification runs behind a progress screen
  (`async_step_probe`); a refusal brings the address form back with the
  error `unsupported_device` ("The device or its login scheme is not
  supported" in `custom_components/tapo_kasa/strings.json`). No account is
  asked for and nothing is logged in to. A refusal at login (a SMART device
  identified over HTTP) shows the same error on the account form, after one
  login attempt.
- **DHCP discovery.** The flow identifies the announced device the same way
  and aborts with the reason `unsupported_device`: nothing is offered; a
  device whose logins are suspended, or whose Third-Party Compatibility
  setting turns the client away, aborts the flow as well. The manifest only
  listens for host names of cameras, doorbells, the chime and the hubs
  (`c[0-9][0-9][0-9]*_*`, `d[0-9][0-9][0-9]*_*`, `tc[0-9][0-9]*_*`,
  `td[0-9][0-9]*_*`, `h[2-9][0-9][0-9]*_*`, `h1*` from MAC addresses
  starting with `3C:52:A1`, `9C:A2:F4` or `18:69:45`, `kh1*` from MAC
  addresses starting with `F0:A7:31`, `A8:42:A1` or `0C:EF:15`) and for
  devices already registered, so the other families are
  seldom announced to it. Unconfirmed: that every model names itself
  `<model>_<end of MAC address>` on DHCP, as the flow assumes; the
  `dhcp_hostname_match` member of [catalogue.json](catalogue.json) is
  computed from that form, without the MAC ranges, and by it the C51A camera
  (`c51a_...`, whose third character is a letter) matches no matcher.
  These ranges are those seen on the hubs (3C:52:A1 and 9C:A2:F4 on H100
  hubs, 18:69:45 on an H110, F0:A7:31, A8:42:A1 and 0C:EF:15 on KH100
  hubs); the vendor holds many more, and DHCP discovery does not offer a
  hub of another range before it is configured: it is added by its
  address.
  Unconfirmed: the host names of the H100, KH100 and H110. A DHCP log of the
  device would confirm them.
- **A device without a usable MAC address** at login, when discovery did not
  give one either, is refused with `unsupported_device`: the MAC address is
  the unique id of an entry.
- **A configured device that changes its login scheme** (a firmware update
  from AES to KLAP or TPAP, or from the camera HTTPS channel to TPAP, for
  example): the login raises `TapoKasaUnsupportedError` with the scheme the
  device now announces, or `TapoKasaCompatibilityError` when it turns the
  logins of local applications away. In the config flow the login is tried
  once more with the announced scheme (`_announced_scheme`). At setup
  `_async_connect` in `custom_components/tapo_kasa/__init__.py` identifies
  the device again (the TPAP login alone first when the device names it or
  turns local logins away), opens it with the parameters found and stores
  them once the login succeeded; `renewed_connection` in
  `custom_components/tapo_kasa/coordinator.py` refuses another dialect or a
  weaker scheme (AES, then KLAP, then TPAP) and never lowers the login
  generation already known. During a refresh the coordinator reloads the
  entry (`async_handle_failure`), which does the same. A device that turns
  local logins away raises the `third_party_compatibility` repair issue at
  once. The `login_scheme` repair issue counts instead: each setup attempt
  whose identification again ends without a scheme the client can use
  (`TapoKasaUnsupportedError`) adds one to a count of the entry
  (`_SCHEME_REFUSALS`), and the issue is raised once the count reaches 2
  (`_SCHEME_FAILURES`). Setup attempts that fail for another reason (a
  device out of reach, refused credentials, a lockout, a compatibility
  refusal) neither add to the count nor clear it, so the two attempts need
  not follow each other. The count lives in the memory of Home Assistant:
  a restart starts it over, and a successful setup or the removal of the
  entry clears it. A successful login deletes both issues.
  A device that becomes unsupported without announcing a scheme fails its
  setup with `ConfigEntryNotReady`, translated as `unsupported_device`, and
  is retried later.

## Machine-readable catalogue

[catalogue.json](catalogue.json) holds the same facts as the tables above:
an object `_meta` that describes the fields, the values of each enumeration
and the counts, and an array `models` with one object per model, in the order
of this document.

| Member | JSON type | Content |
|---|---|---|
| `model` | string | Base model |
| `brand` | string | `Tapo` or `Kasa` |
| `variants` | array of strings | Commercial variants announced by discovery |
| `regions` | array of strings | Region codes seen |
| `hardware_versions` | array of strings | Hardware versions seen |
| `family` | string | Family code (see [Product families](#product-families)) |
| `device_types` | array of strings | Type strings announced |
| `dialects` | array of strings | `iot`, `smart`, `camera`; empty when not known |
| `transports` | array of objects | `scheme` (transport code), `port` (integer or null), `https` (boolean), `login_version` (integer or null), `tpap` (`pake` array of integers, `tls` integer, when announced), `new_klap` (integer, when announced), `firmware` (array of firmware versions on which the combination was seen, empty when expected from the family, null when seen on this model on a firmware not known). A child has a single entry of scheme `via_parent` with only `firmware` |
| `attachment` | string | `standalone`, `standalone_parent`, `hub_child`, `virtual_child`, `standalone_or_hub_child` |
| `parents` | array of strings | Hub models a child was seen paired with |
| `child_category` | string or null | `category` of the child in the child list of its parent |
| `children` | array of objects | What a parent hosts: `category` (string, null for the outlets of an IOT strip and when not known), `count` (integer, null when it depends on pairing), `models` (child models seen paired) |
| `battery` | boolean or null | `true` when battery powered, null when not known |
| `matter` | object or null | `firmware` (versions whose component list holds `matter`) and `confirmed` (false when Matter is stated but not seen in a component list) |
| `notes` | string or null | Product facts that place the model |
| `unconfirmed` | array of strings | Points to confirm, each with what would confirm it |
| `documents` | array of strings | Documents under `docs/` that describe the model, the main one first |
| `integration.status` | string | `Supported` or `Not supported` |
| `integration.kind` | string or null | `TapoKasaDeviceKind` value: `camera`, `doorbell`, `hub`, `chime`, and for a sub-GHz child `motion_sensor`, `contact_sensor`, `leak_sensor`, `climate_sensor`, `button`, `switch`, `thermostat` or `accessory` |
| `integration.dialect` | string or null | `TapoKasaDialect` value selected: `camera`, `smart` |
| `integration.encryption` | array of strings | `TapoKasaEncryption` values selected for the transports listed: `passthrough`, `tpap`, `klap`, `aes`; empty for a child, reached through its hub |
| `integration.refusals` | array of strings | Reason codes of [Why a model is not supported](#why-a-model-is-not-supported) |
| `integration.dhcp_hostname_match` | boolean or null | Whether the host name `<model>_<end of MAC address>` matches a DHCP host name matcher of the manifest, without checking the MAC ranges the `h1*` and `kh1*` matchers are bound to; null for children |

A change of the integration that changes what it accepts or refuses updates
the `integration` members and the status columns of this document in the
same commit.

## Unconfirmed points

Points of this document that still need a device, with what would confirm
them. The points that concern a single model are also listed under its table
and in its `unconfirmed` member in [catalogue.json](catalogue.json).

- Whether any Kasa camera announces `SMART.IPCAMERA` (the KC401 and KC420WS
  stream over the Kasa protocol): the discovery answer of such a camera.
- Which LINKIE path and account each first-generation Kasa camera answers
  (`/data/LINKIE.json` with the Kasa account, `/data/LINKIE2.json` with
  `admin`), their type strings, and the form of the password of the video
  on port 19443: a request to each path, a legacy discovery answer and a
  stream request with each form.
- The protocol of the Kasa KC300 and KH300 on port 19443: a capture of the
  Kasa app.
- The type strings and control channels of the Kasa KC401, KC420WS and
  KD110, and whether they answer the legacy discovery on UDP 9999, which
  would have them refused as `legacy_iot`: their discovery answer.
- The certificate exchanges that `dac` and `noc` of the `tpap` object of
  discovery stand for, which the integration does not use: a TPAP exchange
  that asks for them.
- The type string, discovery answer, dialect and transport of the DL130,
  and the discovery answer of the DL110: their discovery answer.
- Whether a first-generation Kasa device that neither discovery datagram
  reaches listens on TCP 80 or 443, which decides whether the integration
  reports it unreachable or unsupported: setting one up from another
  network.
- Whether every model names itself `<model>_<end of MAC address>` on DHCP
  (the C51A would then never be offered), and the host names of the H100,
  KH100 and H110: a DHCP log of the device.
- Whether an H100 or KH100 that announces AES also accepts KLAP: a KLAP
  handshake sent to such a hub.
- TPAP on the H100 firmware 1.7.10, whose KLAP handshake is then answered
  with HTTP 403: a discovery answer of that firmware.
- TPAP on the D100C firmware 1.3.1, whose KLAP handshake is then answered
  with HTTP 403: a discovery answer and a handshake of that firmware.
- What `support_presence_sensor` on the KH100 1.7.5 enables.
- Whether the H110 hosts sub-GHz sensors on every firmware, and the port of
  the TPAP login of its firmware 1.5.4; the type string and transport of the
  H110C.
- The type string, transport and components of the S110E Wi-Fi switch
  module: its discovery answer.
- Whether the trigger log of an S200B paired with an H200 is readable.
- TPAP on later firmware of the H500.
- TPAP on the C200 hardware 5.0 (1.4.6) and the C510W (1.3.4).
- The power source of the C401, C402, C403, C410, C411, C420, C425, C610,
  C615F and TC82 (battery by their product line) and of the D225 (mains
  power in the test data of this repository).
- Matter on the RV30 Max Plus, and the transports of the RV30 Max Plus,
  RV30C and RV50 Pro Omni.
- The models not tested with the integration (C121, C230, C235WB, C400,
  C411, C51A, C530W, C545D, C615F, TC46, TC71, TC90, D210, D260, TD20) and
  the facts noted under their table: a diagnostics file of each.
- Every transport marked "(expected)" in the tables (73 models have at
  least one): a discovery answer of the model, which places it by more
  than its family.
