# Request dialects

This document describes the JSON requests that travel inside a session once
a transport has opened it: the SMART dialect of Tapo plugs, switches, hubs,
chimes and other recent devices; the camera dialect of Tapo cameras,
doorbells and camera hubs; and, briefly, the legacy IOT dialect of older Kasa
devices. For each it gives the request envelope, batching with
`multipleRequest` and its limits, relaying to the children of a hub or a
strip, paging of long lists with `start_index`, the answer envelopes, the
complete error code table with the meaning of each code and the reaction of
the integration, time limits and concurrency, and the redaction of secrets.
It then describes how the integration (`custom_components/tapo_kasa`,
version 0.0.1) builds, batches, splits, relays and retries requests
(`client/protocol.py`, `client/catalog.py`, `client/device.py`).

The transports that carry these requests are described in
[Transports](transports.md) (KLAP, AES secure passthrough over HTTP, legacy
XOR), [Camera HTTPS control channel](camera-channel.md) and [TPAP](tpap.md).
The methods themselves, per device type, are described under
[Devices](../devices/README.md) and in
[SMART components](../reference/smart-components.md).

Related documents: [Discovery](discovery.md), [Media](media.md),
[Events](events.md), [Cameras](../devices/cameras/README.md),
[Chimes](../devices/chimes.md), [Hubs](../devices/hubs.md),
[Hub children](../devices/hub-children.md),
[Camera hubs](../devices/camera-hubs.md),
[Architecture](../integration/architecture.md).

## Conventions

- Every request and answer is one JSON object, UTF-8, sent compact
  (separators `,` and `:`) by the integration. Member order does not matter to
  the devices, except where a transport signs the exact bytes (see
  [Camera HTTPS control channel](camera-channel.md#tapo_tag-header)).
- "Top-level code" means the `error_code` member of the answer object the
  transport hands over (after decryption). "Element code" means the
  `error_code` of one element of `result.responses` in a batch answer.
- Types are JSON types: string, integer, boolean, object, array, null.

## Dialects at a glance

| Dialect | Devices | Transports | Method names | Several methods | Child relay | Status in the integration |
|---|---|---|---|---|---|---|
| SMART | Tapo plugs, switches, bulbs, strips, hubs (H100, H110, KH100), hub children, chimes (D100C), robot vacuums, recent Kasa devices | KLAP, AES secure passthrough over HTTP, TPAP | snake_case (`get_device_info`) | `multipleRequest`, at most about 5 per batch | `control_child` | Implemented for hubs (H100, H110, KH100), their children and chimes, over KLAP, AES and TPAP; plugs, switches, bulbs, strips and robot vacuums Not supported |
| Camera | Tapo cameras, doorbells, camera hubs (H200, H500) | Camera HTTPS channel, TPAP | camelCase named methods (`getDeviceInfo`) and native verbs `get`, `set`, `do` | `multipleRequest`, no known size limit | `controlChild` | Implemented |
| IOT (legacy) | Older Kasa plugs, switches, strips, bulbs | XOR on TCP 9999, KLAP | `{"<module>":{"<command>":{}}}` | Merged modules in one object | `context.child_ids` | Not implemented |

## SMART dialect

### Envelope

| Member | JSON type | Value |
|---|---|---|
| `method` | string | Method name, or `multipleRequest` for a batch. |
| `request_time_milis` | integer | Client clock in milliseconds since 1970-01-01T00:00:00Z. The name is spelled with one "l" in "milis". |
| `terminal_uuid` | string | Identifier of the client, constant for the life of the client: Base64 of 16 bytes, 24 characters ending in `==`. Despite its name it is not in UUID text form. |
| `params` | object | Parameters. Left out when there are none: devices expect absent parameters to be omitted rather than sent as `null` or `{}`. |

```json
{"method":"get_device_info","request_time_milis":1797638400123,"terminal_uuid":"AAECAwQFBgcICQoLDA0ODw=="}
{"method":"set_device_info","request_time_milis":1797638400456,"terminal_uuid":"AAECAwQFBgcICQoLDA0ODw==","params":{"device_on":true}}
```

Answer: an object with an integer `error_code` and, on success when the
method returns data, a `result` object. Writes commonly answer
`{"error_code":0}` without `result`.

```json
{"result":{"device_id":"0123456789ABCDEF0123456789ABCDEF01234567","model":"D100C"},"error_code":0}
```

Unconfirmed: whether any firmware checks `request_time_milis` or the form
of `terminal_uuid`.

Integration: `TapoKasaProtocol._stamp` adds `request_time_milis`
(`round(time() * 1000)`) and `terminal_uuid` (`b64encode(token_bytes(16))`,
drawn once per protocol object) right after `method`, on every request sent
directly to a device and on the `control_child` relay; `_named` omits
`params` when it is `None` or empty. Implemented.

### Batches

```json
{"method":"multipleRequest","request_time_milis":1797638400123,"terminal_uuid":"AAECAwQFBgcICQoLDA0ODw==","params":{"requests":[{"method":"get_device_info"},{"method":"get_pair_list"},{"method":"get_chime_alarm_configure","params":{"mac":"00-00-5E-00-53-01"}}]}}
```

```json
{"result":{"responses":[
  {"method":"get_device_info","result":{…},"error_code":0},
  {"method":"get_pair_list","result":{…},"error_code":0},
  {"method":"get_chime_alarm_configure","result":{…},"error_code":0}
]},"error_code":0}
```

- A sub-request is `{"method":<name>}` or `{"method":<name>,"params":{…}}`;
  it carries neither `request_time_milis` nor `terminal_uuid`.
- Each element of `result.responses` echoes `method`. Elements are matched to
  requests by that name, not by position.
- A method the device does not have comes back as an element with `-1008`
  (wrong parameters), `-1002` (unknown method) or `-1001` (unspecific
  error).

Device behaviours a client must absorb:

- Some firmware stops at the first failing sub-request: the following
  elements are missing (the failing one may be missing too). Other firmware
  answers every sub-request.
- `connectAp`, `getConnectStatus` and `scanApList` are answered without
  `method`, so they cannot be matched inside a batch.
- Some devices never answer particular combinations: a P300 strip on
  firmware 1.0.7 does not answer a batch holding both
  `get_child_device_component_list` and `get_child_device_list`, while each
  succeeds alone.
- A P100 sometimes answers a batch with a top-level `-1003` (JSON decoding
  failed) or an undocumented code.
- A batch that fails to run as a whole is answered with the top-level code
  `1200`; none of its methods ran, and each succeeds when sent alone.
- Devices cap the size of a request and of its answer. The usual batch size
  is 5 methods. A KH100 on firmware 1.8.0 with 15 children took about 5.8 s
  to answer a batch.

Unconfirmed: the exact size limit (in bytes or in methods) of each model.
Unconfirmed: which models answer `1200`, and whether a camera of the camera
dialect does so.

### Relay to children: `control_child`

A hub, a power strip or a multi-gang switch relays a request to one of its
children:

```json
{"method":"control_child","request_time_milis":1797638400123,"terminal_uuid":"AAECAwQFBgcICQoLDA0ODw==","params":{"device_id":"<child id>","requestData":{"method":"set_device_info","params":{"device_on":true}}}}
```

| Member | JSON type | Value |
|---|---|---|
| `params.device_id` | string | `device_id` of the child, as the parent lists it. |
| `params.requestData` | object | The request for the child: `{"method":m,"params":p}` (with `params` present, `null` when none) or a `multipleRequest` with one element per method. |

Answers:

```json
{"result":{"responseData":{"result":{…},"error_code":0}},"error_code":0}
{"result":{"responseData":{"error_code":0}},"error_code":0}
{"result":{"responseData":{"result":{"responses":[{"method":"get_device_info","result":{…},"error_code":0},{"method":"get_device_usage","error_code":-1001}]}}},"error_code":0}
```

- The outer `error_code` is the parent's; `responseData.error_code` (or the
  element codes of an inner batch) is the child's.
- A parent may return fewer inner elements than asked.
- A child that does not understand an inner batch may answer it without any
  code, or the parent may bring nothing back for it (no `responseData`).
- The inner request uses the dialect of the child, whatever the parent:
  SMART for sensors, switches, sockets of a strip (`subg.*`, `plug.*`,
  `kasa.switch.*` categories), camera dialect for `camera` children.
- A write to an offline child is answered only after a long delay. A child is
  offline when its entry in the child list has `status: "offline"` (SMART
  children) or `online: false` (camera children), or when it is no longer
  listed.
- Several `control_child` relays, one per child, can travel in one
  `multipleRequest` of the parent; the elements of the answer each echo
  `"method":"control_child"` and come in the order of the relays.
  Unconfirmed: that every SMART hub takes several relays in one batch and
  keeps their order; the integration tries it and falls back to one request
  per child (see [Several children in one query](#several-children-in-one-query)).

Integration: `_smart_relay`, `_async_relay` in `client/protocol.py`. The
relay request is stamped; the answer of the child is
`result.responseData`, and a relay whose `responseData` is missing or empty
has the code `-100000` (`CODE_MISSING`). The parent's code at the top of a
relay answer is checked for a lost session, refused credentials or a request
sent too soon (`_guard`); any other code is the refusal of every method the
relay carried. A code of suspended logins there (`-40404`, `-2101`) is the
verdict of the parent on the relay, the refusal of its methods, and never
a suspension of the logins of the parent. Implemented, for the children of
the SMART hubs.

### Paging: `start_index` and `sum`

Some methods answer long lists in pages:

```json
{"method":"get_child_device_list","request_time_milis":1797638400123,"terminal_uuid":"…"}
{"result":{"child_device_list":[…10 objects…],"start_index":0,"sum":14},"error_code":0}
{"method":"get_child_device_list","request_time_milis":1797638400987,"terminal_uuid":"…","params":{"start_index":10}}
{"result":{"child_device_list":[…4 objects…],"start_index":10,"sum":14},"error_code":0}
```

| Member | JSON type | Meaning |
|---|---|---|
| `start_index` (request `params` and answer `result`) | integer | Index of the first element of the page. |
| `sum` | integer | Total number of elements the device holds. |
| The list member | array | Named after the method. |

| Method | List member |
|---|---|
| `get_child_device_list` | `child_device_list` |
| `get_child_device_component_list` | `child_component_list` |
| `get_schedule_rules` | `rule_list` |
| `get_sc_schedule_rules` | `schedule_list` |
| `get_dynamic_light_effect_rules` | `rule_list` |
| `get_preset_rules` | `states` |
| `get_wireless_scan_info` | `ap_list` |

- SMART hubs serve at most 10 children per page.
- Some hubs (an H200 on firmware 1.7.7, an H100) intermittently answer a
  short page with the full `sum` (10 of 22 children): a client must ask
  again from the next index and must not conclude that unlisted children are
  gone.
- Without `sum`, a list is whole once a page comes back empty or shorter
  than the page before it.
- `get_trigger_logs` pages with `start_id` and `sum` instead, newest first:
  the request names the identifier the page starts from (`0` for the newest
  entries) and `page_size`; the answer gives the identifier of the newest
  entry as `start_id`, the number of entries the log holds as `sum`, and the
  entries under `logs`. Unconfirmed: whether a page asked from an
  identifier holds the entry of that identifier, and whether every hub takes
  `page_size` 10 (a hub answers 5 entries when the request leaves it out).
  See [Hub trigger logs](events.md#hub-trigger-logs).

Integration: `_smart_page` (`params | {"start_index": n}`) and
`TapoKasaProtocol.async_list`; see [Lists](#lists). Implemented for direct
and relayed lists. `start_id` paging: `catalog.trigger_logs(start_id,
page_size)`, `catalog.trigger_page` and the trigger log tracker
(`client/triggers.py`). Implemented.

## Camera dialect

The camera dialect has two families of requests: named methods, always sent
inside a `multipleRequest`, and native requests made of a verb and a module.

### Named methods

camelCase names (`getDeviceInfo`, `setLensMaskConfig`, `motorMoveToPreset`,
…) whose `params` follow the module, section and selector conventions below.
They are sent in a `multipleRequest`, even alone, with the same envelope
members as the SMART dialect:

```json
{"method":"multipleRequest","request_time_milis":1797638400123,"terminal_uuid":"AAECAwQFBgcICQoLDA0ODw==","params":{"requests":[{"method":"getLensMaskConfig","params":{"lens_mask":{"name":["lens_mask_info"]}}}]}}
{"result":{"responses":[{"method":"getLensMaskConfig","result":{"lens_mask":{"lens_mask_info":{"enabled":"off"}}},"error_code":0}]},"error_code":0}
```

- An invalid sub-request (unknown module or section) is answered with
  `-40210` (protocol format error) in its element; an unsupported method with
  `-40106`.
- No size limit of a camera batch is known: a refresh of some sixty reads
  travels in one batch.
- `connectAp`, `getConnectStatus` and `scanApList` are answered without
  `method` and travel alone, with the envelope members:
  `{"method":"scanApList","request_time_milis":…,"terminal_uuid":"…","params":{"onboarding":{"scan":{}}}}`.
- Some firmware spells method names oddly and must be called by that
  spelling, for example `addMotorPostion`.

Unconfirmed: whether cameras accept a named method sent alone, outside a
batch, in general; the integration only does so for the three methods above
and for methods a batch left unanswered.

### Modules, sections and selectors

The `params` of a named method hold one or more **modules**, each holding
**sections**:

| Form | Example `params` | Result |
|---|---|---|
| Read by section names (array) | `{"device_info":{"name":["basic_info"]}}` | `{"device_info":{"basic_info":{…}}}` |
| Read one section (string) | `{"system":{"name":"clock_status"}}` | `{"system":{"clock_status":{…}}}` |
| Read a table | `{"harddisk_manage":{"table":["hd_info"]}}` | `{"harddisk_manage":{"hd_info":[{"hd_info_1":{…}}]}}` |
| Names and tables together | `{"msg_alarm":{"name":["chn1_msg_alarm_info","capability"],"table":["usr_def_audio"]}}` | One member per section and table |
| Read without selector | `{"siren":{}}` | Usually flat: `{"status":"off","time_left":0}` |
| Action-style read | `{"network":{"get_connection_type":[]}}`, `{"image":{"get_wtl_status":["null"]}}` | Flat |
| Write a section | `{"led":{"config":{"enabled":"off"}}}` | Nothing or `{}` |
| Action | `{"preset":{"goto_preset":{"id":"1"}}}` | Nothing or `{}` |
| Paged read | `{"childControl":{"start_index":0}}` | List with `start_index` and `sum` |

- Whether a method takes `name` as an array or as a string is fixed per
  method; firmware is not known to accept the other form, so the form must be
  reproduced exactly.
- A result is sometimes nested under the module and sometimes flat; a reader
  accepts both.
- Values are mostly text: `"on"`/`"off"`, numbers written as text (`"50"`);
  some are JSON numbers.
- Older firmware adds bookkeeping members whose names start with a dot
  (`.name`, `.type`); they carry no state.
- Multi-lens cameras take a `chn_id` array of lens numbers next to the
  selector and answer such sections once per lens under the section name with
  the suffix `_chn`, keyed by the lens number as text (see
  [Cameras](../devices/cameras/README.md)).

Integration:

- The reads are declared once in `client/catalog.py` as `TapoKasaQuery`
  constants (`key`, `method`, `params`, `component`, `kinds`, `children`,
  `root`); writes are built with `nest`, `write_request`, `section_params`
  and `lens_params`, and switch positions with `on_off`. Implemented.
- `_normalise` in `client/device.py` drops members whose name starts with a
  dot and folds the `_chn` sections to the settings of the main lens
  (`MAIN_LENS` 1) before a result is stored. Implemented.
- `TapoKasaDevice._variants` adds `chn_id` with every lens to the reads of
  `LENS_QUERIES` for a camera with two lenses or more. Implemented.

### Native requests: `get`, `set`, `do`

| Verb | Request | Answer |
|---|---|---|
| `get` | `{"method":"get","<module>":{"name":["<section>",…]}}` | `{"<module>":{"<section>":{…}},"error_code":0}` |
| `set` | `{"method":"set","<module>":{"<section>":{"<key>":<value>}}}` | `{"error_code":0}` |
| `do` | `{"method":"do","<module>":{"<action>":{…}}}` | `{…,"error_code":0}` |

- The module sits at the top level next to `method`; there is no `params`.
- Native requests travel alone: they cannot be elements of a batch, and they
  carry no `request_time_milis` or `terminal_uuid`.
- The H200 hub leaves `error_code` out of these answers.
- A `get` for a module the device does not know is answered with the module
  missing or empty (inside a batch the same read would be refused with
  `-40210`).
- Modules seen answered only by native `get`: `function` (section
  `module_spec`), `cet` (`vhttpd`), `motor` (`capability`),
  `audio_capability` (`device_speaker`, `device_microphone`), `audio_config`
  (`speaker`, `microphone`).

```json
{"method":"do","motor":{"move":{"x_coord":"10","y_coord":"0"}}}
{"error_code":0}
```

Integration: `TapoKasaProtocol.async_native` and `_async_native`. The request
is `{"method": verb, **payload}`, sent without envelope members. A missing
`error_code` is a success. A `get` whose answer lacks, or leaves empty, any
module it asked for is reported as `TapoKasaDeviceError` with code
`CODE_NOT_QUERIED` (`-100001`). The answer is returned without its
`error_code`. Used for the manual alarm (`siren.py`), firmware installation
(`update.py`), some alarm settings (`select.py`) and the entity writes
declared native (`entity.py`). Implemented. Over TPAP the transport carries
the native request as the single element of a batch (see
[TPAP](tpap.md#request-wrapping)).

### Relay to children: `controlChild`

A camera hub relays requests to its paired cameras and doorbells (and, on an
H200, to its SMART sensors) with `controlChild` elements inside a
`multipleRequest`:

```json
{"method":"multipleRequest","params":{"requests":[{"method":"controlChild","params":{"childControl":{"device_id":"<child id>","request_data":{"method":"multipleRequest","params":{"requests":[{"method":"getLensMaskConfig","params":{"lens_mask":{"name":["lens_mask_info"]}}},{"method":"getLedStatus","params":{"led":{"name":["config"]}}}]}}}}}]}}
```

```json
{"result":{"responses":[{"method":"controlChild","result":{"response_data":{"result":{"responses":[
  {"method":"getLensMaskConfig","result":{"lens_mask":{"lens_mask_info":{"enabled":"off"}}},"error_code":0},
  {"method":"getLedStatus","result":{"led":{"config":{"enabled":"on"}}},"error_code":0}
]},"error_code":0}},"error_code":0}]},"error_code":0}
```

| Member | JSON type | Value |
|---|---|---|
| `params.childControl.device_id` | string | `device_id` of the child as the hub lists it. |
| `params.childControl.request_data` | object | Request of the child: a named method with `params` always present (`null` when none), a `multipleRequest` of the child, or a native request. |
| `result.response_data` (answer element) | object | Answer of the child, in the child's dialect. |

- Several `controlChild` elements can share one outer batch; they all echo
  `controlChild`, so they can only be matched by position. Putting the
  child's methods in a batch of its own inside one `controlChild` avoids
  that.
- A relay the hub refuses carries `result.err_code` instead of
  `result.response_data`, and the element itself may have `error_code` 0 or
  no code: the `err_code` is the verdict on the relay. `-50021` means the hub
  does not support that child model; `-40210` or `40210` (positive) means the
  hub refused a request in the wrong format for that child, which is how a
  camera hub answers a `multipleRequest` relayed to a child it only relays
  single requests to.
- Errors may be named `err_code` instead of `error_code` in hub answers.
- A sub-GHz device of the SMART dialect paired with a camera hub (H200,
  H500) takes its SMART methods in `request_data`, one method per
  `controlChild`: `{"method":"get_device_info","params":null}`. The answer of
  the child under `response_data` is a SMART answer
  (`{"error_code":0,"result":{…}}`). Unconfirmed: whether a camera hub
  relays a SMART `multipleRequest` to such a child.

Integration (`_camera_relay`, `_relay_code`, `_async_relay`,
`_async_spread`):

- One `controlChild` per relay, inside an outer `multipleRequest` without
  envelope members. For a camera or doorbell paired with the hub, the
  methods travel as a `multipleRequest` inside `request_data`, so their
  answers are matched by name. Implemented.
- For a SMART child of a camera hub (`child_dialect` SMART), every method
  gets its own `controlChild`, and all of them travel in one outer
  `multipleRequest`; their answers are paired with the relays by position,
  only when the hub answers exactly one element per relay and no element
  proves to answer another relay (only the answer of `get_device_info` names
  its device, by `device_id`). Otherwise each relay is sent again alone,
  for a read. The relays of a write travel once, and a relay left without
  an answer gets `CODE_NOT_QUERIED` (`-100001`); the batch is sent again,
  once, on a new session only when the hub refuses it at its top with a
  code that can only tell a lost session, which shows that it ran none of
  its relays. Implemented.
- The code of a relay is `result.err_code` when the element has one,
  otherwise the element's `error_code`; a relay without either cannot be
  read (`TapoKasaResponseError`). A non-zero relay code becomes the outcome of
  every method of that relay, classified with the relayed table (see
  [Classification](#classification-of-codes)); an element without
  `response_data` becomes `CODE_MISSING` (`-100000`). The code at the top of
  the outer batch that tells a lost session, refused credentials or a
  request sent too soon fails the query. Implemented.
- `-40210` or `40210` returned for a relayed `multipleRequest` gives up the
  inner batches of that child for a while (see
  [Fallback and re-arm](#fallback-and-re-arm)): the methods of a read are
  sent again in single relays at once, those of a write get the refusal as
  their outcome. Implemented.
- A hub lists its children with `getChildDeviceList` and their components
  with `getChildDeviceComponentList`, both `{"childControl":{"start_index":0}}`
  and paged (`child_device_list`, `child_component_list`). Entries of
  category `camera` or `ipcamera` (`CAMERA_CATEGORIES` in `client/models.py`)
  are cameras or doorbells; entries whose category starts with `subg.` are
  sub-GHz devices of the SMART dialect, of the kind their category tells
  (`category_kind`), an unknown `subg.` category giving the generic
  accessory kind; any other entry (an infrared remote, an entry without a
  category) is left to the hub. Implemented.

### Paging on cameras

Same `start_index` and `sum` members, with `start_index` placed inside the
first module of the parameters: `{"childControl":{"start_index":10}}`.

Integration: `_camera_page`, `async_list`; see [Lists](#lists). Implemented.

## Legacy IOT dialect

Older Kasa devices (XOR on TCP port 9999 with a 4-byte big-endian length
prefix and the XOR obfuscation of initial key 171, or KLAP on newer firmware)
speak a nested dialect:

```json
{"system":{"get_sysinfo":{}}}
{"system":{"get_sysinfo":{},"set_relay_state":{"state":1}},"emeter":{"get_realtime":{}}}
{"context":{"child_ids":["<child id>"]},"system":{"set_relay_state":{"state":0}}}
```

- A request is `{"<module>":{"<command>":<arguments>}}`, `{}` without
  arguments; several modules and commands are merged into one object and
  answered together.
- The outlets of a strip are addressed with `context.child_ids`.
- The answer mirrors the request:
  `{"system":{"get_sysinfo":{…,"err_code":0}}}`. A failure is a non-zero
  `err_code` with an optional `err_msg`, at command or module level; a module
  the device lacks answers
  `{"<module>":{"err_code":-1,"err_msg":"module not support"}}`.
- Devices cannot build large answers: a query is kept under about 16 384
  bytes of expected answer, 4096 for bulbs and light strips, 2048 over KLAP
  (some devices answer an HTML page instead of a result above about 4 KiB).
- Some devices crash when asked for modules they do not have: the first
  contact asks `{"system":{"get_sysinfo":{}}}` alone.

Integration: Not implemented. The identification refuses `IOT.*` families
(`_identify` in `client/probe.py`), and no XOR transport exists. See
[Transports](transports.md) and
[Kasa cameras of the first generation](../devices/cameras/README.md#kasa-cameras-of-the-first-generation).

## Answer envelopes

| Level | Where the code sits | Example |
|---|---|---|
| Transport envelope (camera channel) | Top of the `securePassthrough` reply, before decryption | `{"error_code":-40401}` |
| Single request | Top-level `error_code` | `{"error_code":-1008}` |
| Batch | Top-level `error_code` of the `multipleRequest` answer | `{"error_code":-1003}` |
| Batch element | `result.responses[i].error_code` | `{"method":"getAudioConfig","error_code":-40210}` |
| SMART relay | Outer `error_code`, then `result.responseData.error_code`, then the inner elements | — |
| Camera relay | Outer `error_code`, element `error_code`, `result.response_data.error_code`, then the inner elements; `result.err_code` on a refused relay | — |
| Native camera request | Top-level `error_code`, sometimes absent on success | `{"device_info":{…}}` |
| Login replies (cameras) | `result.data.code`, root `data.code`, `error_info` | See [Camera HTTPS control channel](camera-channel.md#replies-to-the-first-request) |
| IOT dialect | `err_code` and `err_msg` inside each command or module | `{"system":{"get_sysinfo":{"err_code":0,…}}}` |

- A success may come without `error_code` when a `result` is present (H200
  hubs, some chimes); writes may come without `result`.
- `err_code` is used instead of `error_code` by some hub answers.
- The positive code `40108` (device-side timeout) is the only failure some
  cameras report with a positive sign; `40210` also occurs positive in hub
  relays.
- A child of the SMART dialect that does not understand a batch relayed to
  it may answer it without any code.

Integration (`_code` and `_relay_code` in `client/protocol.py`): the code of
an answer is its `error_code`, or its `err_code` when it has no
`error_code`. A code that is not a JSON integer (a boolean or a text
included) makes the answer unreadable (`TapoKasaResponseError`). An answer
without any code is a success only where it may be bare: the whole answer of
a camera-dialect device reached directly (the H200 answers so), and the
answer of a SMART child to a relayed batch; anywhere else it is unreadable.
A successful read without a `result` object has nothing to show: its outcome
is `CODE_NOT_QUERIED` (`-100001`), never an empty result. A successful write
without `result` gives an empty result. The code of a relay is described
under [Relay to children: `controlChild`](#relay-to-children-controlchild).
Implemented.

## Classification of codes

The integration sorts codes into sets declared in `client/const.py`:

| Set | Codes | Meaning |
|---|---|---|
| `RETRYABLE_CODES` | `9999`, `1112`, `1002`, `-1001`, `-40401`, `-40413`, `-1`, `-40421`, `-40210`, `-2402` | A new session and another attempt can clear the failure. |
| `METHOD_CODES` | `-1002`, `-40106` | A method the device itself does not have. |
| `INVALID_PARAMS_CODES` | `-1008`, `-40209`, `-40210` | Parameters the device itself refuses for a method it has; the camera dialect also tells a format it does not accept with `-40210`. |
| `UNSUPPORTED_CODES` | `METHOD_CODES`, `INVALID_PARAMS_CODES` and `-1001` | What a device usually answers for a method or a parameter it does not have. |
| `SESSION_CODES` | `RETRYABLE_CODES` minus `UNSUPPORTED_CODES`: `9999`, `1112`, `1002`, `-40401`, `-40413`, `-1`, `-40421`, `-2402` | Codes that can only mean a lost session. |
| `RELAY_METHOD_CODES` | `METHOD_CODES`, `-1001`, `-50021`, `-40210`, `40210` | In an answer a hub relays: a method the paired device does not have, or a request the hub refuses to relay. |
| `RELAY_INVALID_PARAMS_CODES` | `-1008`, `-40209` | In an answer a hub relays: parameters the paired device refuses. |
| `FAILURE_CODES` | `-1301`, `40108` | A method that failed for this request only (a child that fails behind its hub, a device-side timeout); the next poll asks again. |
| `RATE_CODES` | `-40109` | The same request came less than a second before; the device ran nothing. |
| `AUTH_CODES` | `-1501`, `1111`, `1100`, `1003`, `-1005`, `-40412`, `-2203` | Credentials refused; another attempt would count towards a lockout. |
| `LOCKOUT_CODES` | `-40404`, `-2101` | Logins suspended after too many failures (see [Camera HTTPS control channel](camera-channel.md#lockout) and [TPAP](tpap.md#lockout)). |
| `USERNAME_CODES` | `-40411`, `-60502` | Account name refused by a camera login. |
| `_CODE_BATCH_FAILED` (`client/protocol.py`) | `1200` | At the top of a batch: the batch failed to run as a whole; none of its methods ran. |
| `_NO_BATCH_CODES` (`client/protocol.py`) | `-1003` | At the top of a batch: the device could not read the batch at all. |
| `_INNER_REFUSAL_CODES` (`client/protocol.py`) | `METHOD_CODES`, `-1003`, `1200` | The code a child answers a whole relayed batch with when it does not understand batches. |

### Classes of refused methods

A refused method gets an error of the class its code tells (`refusal` in
`client/errors.py`). The table depends on whether the answer came from the
device itself or from a device its hub relays to:

| Code | Device reached directly | Answer relayed by a hub | Translation key |
|---|---|---|---|
| `-1002`, `-40106` | `TapoKasaMethodError` | `TapoKasaMethodError` | `unsupported_setting` |
| `-1001` | Unspecific error; often a method the device does not have | Element, top | Refused method; through a hub, `TapoKasaMethodError`; retryable only at the top of a batch. |
| `-50021`, `40210` | `TapoKasaDeviceError` | `TapoKasaMethodError` | `method_refused` directly, `unsupported_setting` relayed |
| `-40210` | `TapoKasaInvalidParamsError` | `TapoKasaMethodError` | `invalid_params` directly, `unsupported_setting` relayed |
| `-1008`, `-40209` | `TapoKasaInvalidParamsError` | `TapoKasaInvalidParamsError` | `invalid_params` (placeholder `method`) |
| `-1301`, `40108` | `TapoKasaChildFailureError` | `TapoKasaChildFailureError` | `child_failure` (placeholder `method`) |
| `-40109` | The same request was received twice within one second | Camera, camera hub, relays | `TapoKasaRateError`: the query is sent again once after `RETRY_PAUSE` (1 s), on the same session, a write included, since the device ran nothing; a second refusal fails the query. Inside a relayed write it is the refusal of the method, never sent again. |
| any other | `TapoKasaDeviceError` | `TapoKasaDeviceError` | the key of the code when it has one (see [Features of cameras](#features-of-cameras)), else `method_refused` |

Which table applies:

- A method a device answers itself, in a single request or a batch
  element, reads with the direct table.
- The code the hub gives a relay (the top of a `control_child` answer, or
  the element and `result.err_code` of a `controlChild` relay) reads with
  the relayed table, for every method of the relay.
- The answer of the child inside the relay reads with the relayed table for
  a SMART child (of a SMART hub or of a camera hub), and with the direct
  table for a camera or doorbell behind a camera hub: a camera tells a
  method it lacks or a module it does not know the same way, relayed or
  not. So `-40210` from a camera child is an invalid parameter, while
  `-40210` or `40210` given to the relay itself is a refused method.
- A native camera request reads with the direct table, relayed or not; a
  refusal of the relay itself reads with the relayed table.

The Home Assistant layer turns a write to a paired device the hub lists
offline into `TapoKasaChildOfflineError` (translation key `child_offline`)
before anything is sent: the hub would only refuse it after a long wait.

### Where a code is read

Where a code is read decides what it does (`_guard`, `_async_batch`,
`_async_attempt`, `_async_spread`, `_async_relay`, `_async_native`):

| Place | Code in | Effect |
|---|---|---|
| Top of a batch sent directly | `RATE_CODES` | `TapoKasaRateError`: the query is sent again once after `RETRY_PAUSE` (1 s), on the same session, writes included. |
| Top of a batch sent directly | `SESSION_CODES` | `TapoKasaSessionLostError`: session forgotten; the query is attempted again on a new session, a read with attempts left and a write once, since the device ran nothing (see [Retries](#retries)). |
| Top of a batch sent directly | other `RETRYABLE_CODES` (`-1001`, `-40210`) | `TapoKasaRetryableError`: session forgotten; a read is attempted again on a new session, a write is raised. |
| Top of a batch sent directly | `AUTH_CODES` | `TapoKasaAuthError`: query fails and the refusal is handed to the transport, which then sends no login on that connection (see [Transports](transports.md#login-guard-and-suspended-logins)); reauthentication. |
| Top of a batch sent directly | `LOCKOUT_CODES` | `TapoKasaLockoutError` with the seconds the answer tells (`sec_left`, `lockedMinute`): query fails; the suspension is remembered for the device and no login is sent to it while it lasts, 30 minutes when untold, and an answer that tells none raises the lockout with the seconds left of the suspension it starts or of the one already remembered (see [Transports](transports.md#login-guard-and-suspended-logins)). |
| Top of a batch sent directly | `1200` | Both dialects: the methods of the batch are sent alone, on the same session, in the same attempt; batches are not given up. |
| Top of a batch sent directly | `-1003` | SMART: batches given up for a while (see [Fallback and re-arm](#fallback-and-re-arm)) and the methods sent alone in the same attempt. Camera: the refusal fails the query. |
| Top of a batch sent directly | any other non-zero code | The refusal of `multipleRequest` fails the query. |
| No answer in time to a batch sent directly | — | SMART: batches given up for a while; the query fails with `TapoKasaTimeoutError`, and the next attempt sends each method alone. Camera: the query fails. |
| Top of a single request sent directly, when the attempt sent no batch | `RATE_CODES` / `SESSION_CODES` / `AUTH_CODES` / `LOCKOUT_CODES` | As above (repeat once / session lost / authentication / suspension). The narrower set keeps a method the device does not have from costing new sessions. |
| Top of a single request otherwise, and batch elements | any non-zero code | Outcome of that method only, of the class of [Classes of refused methods](#classes-of-refused-methods). The query and the session go on. |
| Top of a relay batch of the parent (outer `multipleRequest` of relays) | `RATE_CODES` / `SESSION_CODES` / `AUTH_CODES` | Query fails as for a direct request; a `-40109` in a write is the refusal of every method instead, never sent again, while a code of `SESSION_CODES` has the batch of a write sent once more on a new session, since the parent ran none of its relays. |
| Top of a relay batch of the parent, other code | any non-zero code, `LOCKOUT_CODES` included | The code of every relay it held: a code of suspended logins there is the verdict of the parent on the relays, never a suspension of its logins. |
| Top of a `control_child` relay (parent's code) | `RATE_CODES` / `SESSION_CODES` / `AUTH_CODES` | Query fails as for a direct request. A code of `LOCKOUT_CODES` there is the refusal of every method of the relay, as any other code. |
| Code of a relay (parent's verdict, other code) | `RATE_CODES` | The query fails and is sent again once after a pause; in a write, the refusal of the method instead. |
| Code of a relay (parent's verdict, other code) | any other non-zero code | Outcome of every method of that relay (relayed table). |
| Code of a relayed batch | `-40210`, `40210` from a camera hub | Inner batches of that child given up for a while; a read sends its methods again alone, a write gets the refusal. |
| Code of a relayed batch | `-100000` (no answer from the child) for a SMART child | Read as an empty answer of the child: inner batches of that child given up, a read sends its methods alone, a write gets `-100001` for each method. |
| Answer of a child to a relayed batch, no element paired | code in `_INNER_REFUSAL_CODES`, or no code, for a SMART child | Inner batches of that child given up for a while; a read sends its methods alone. |
| Answer of a child to a relayed batch, no element paired | any other non-zero code | Refusal of every method of the batch. |
| Top of a native request sent directly | `RATE_CODES` / `SESSION_CODES` / `AUTH_CODES` / `LOCKOUT_CODES` | As for a direct request. |
| Top of a native request, other code | any non-zero code | Refusal raised to the caller. |

A batch that went through with some of its methods unanswered (firmware
that stops at the first failing method) leaves those methods to be sent
alone in the same attempt, for a read. In a write, every unanswered method
gets `CODE_NOT_QUERIED` (`-100001`): the device may have run it.

The transports read codes of their own before the request layer: see
[Camera HTTPS control channel](camera-channel.md#reply-decoding) (`401`,
`500`, `SESSION_CODES` at the envelope) and
[TPAP](tpap.md#answers-in-clear-text).

## Error codes

"Reaction" names the integration's behaviour where the code is read as a
failure of a method (element, single request, relay); the rules of
[Classification of codes](#classification-of-codes) apply on top. Every
refused method ends, for an entity action, as a translated
`HomeAssistantError` (`error_translation` in `coordinator.py`): the
translation key of the code when it has one, else the key of its class
(`unsupported_setting`, `invalid_params` or `child_failure`, see
[Classes of refused methods](#classes-of-refused-methods)), else
`method_refused` with placeholders `method` and `code`, else
`request_refused` with `code`. A read refused during a refresh keeps its
previous result and is held back (see
[Device layer reactions](#device-layer-reactions)), but for the list of the
cameras a camera hub lists apart. A method or parameters refusal of that
list, at any read before the hub answered it on the connection, stops it
until the next connection, or until a read of the identity of the hub
reports another firmware (the components of a hub are read at the
connection alone, so a change of them is only seen at a new connection).
A code of `RETRYABLE_CODES` at the top of the answer of its batch, such as
`-40210` or `-1001`, is no such refusal: it is a lost session, the read is
sent again on a new session, and a read that keeps getting it is held back
as any other failure (see [Lists](#lists)).

### Session, transport and login

| Code | Meaning | Seen in | Reaction |
|---|---|---|---|
| `0` | Success | Everywhere | Result used. |
| `9999` | Session timed out | SMART devices, top of any answer | Session lost before the request ran (`SESSION_CODES`, `TapoKasaSessionLostError`): new session, query again, a write once. |
| `1000` | No transport | SMART | Refused method. |
| `1001` | Command cancelled | SMART | Refused method. |
| `1002` | Transport not available | SMART | Session lost before the request ran (`SESSION_CODES`): new session, query again, a write once. |
| `1003` | Credentials unknown to the transport; also what firmware that moved to SPAKE2+ answers to the AES key exchange while Third-Party Compatibility keeps that scheme announced (HS200 on 1.4.0), and what firmware without SPAKE2+ answers to `discover` (L530) | SMART login, handshakes | At the AES key exchange: `TapoKasaUnsupportedError(scheme="tpap")`, the device is identified again (see [Discovery](discovery.md#identification-again-after-a-firmware-update)). At the AES login: the session is lost (`TapoKasaRetryableError`). Anywhere else: authentication failure, reauthentication. |
| `1100` | Handshake failed | SMART | Authentication failure. |
| `1111` | Login failed | SMART | Authentication failure. |
| `1112` | HTTP transport failed | SMART | Session lost before the request ran (`SESSION_CODES`): new session, query again, a write once. |
| `1200` | Multiple request failed: the batch did not run as a whole | SMART and camera, top of a batch | The methods of the batch are sent alone in the same attempt; batches are not given up. Unconfirmed: which models answer it. |
| `-1` | General failure; on cameras also a failed tag check (`"msg":"Check tapo tag failed"`) | Top of a camera answer | Session lost before the request ran (`SESSION_CODES`): new session, query again, a write once. |
| `-1005` | AES decoding failed: the request was encrypted with keys of another account | Top | Authentication failure. |
| `-1501` | Login error, account not accepted | SMART login | Authentication failure. |
| `-2101` | SPAKE2+ attempt limit: logins suspended, for `lockedMinute` minutes (under `error_info`, `data`, `result` or `result.data`), with the attempts left in `remainAttempts`; in feature answers, account error. On a TPAP frame refused in clear text without those details, a session the device dropped | TPAP login, `discover`, TPAP frame | At a login, and at the top of an answer of the device itself (a single request, a batch): `TapoKasaLockoutError` for `lockedMinute` × 60 s; when the reply tells no duration the client assumes 1800 s (`LOCKOUT_DELAY`) and logs it once at warning level. No login reaches the device until the end, whatever the connection or the identification that sends it. On a TPAP frame refused in clear text, a lockout only when `error_info` tells `lockedMinute` above 0 or `remainAttempts` 0; otherwise the session is lost before the request ran (`TapoKasaSessionLostError`): new session, query again, a write once. As the code of a method inside a batch or of a relay: refused method. See [TPAP](tpap.md#lockout). |
| `-2201`, `-2202` | SPAKE2+: cipher suites, passcode type not supported (in feature answers: statistics error, statistics not saved) | `pake_register` | At the login: `TapoKasaUnsupportedError(scheme="tpap")`, the integration cannot finish this login. Elsewhere: refused method. |
| `-2203` | SPAKE2+: wrong credentials | `pake_share` (SMART) | Authentication failure (`AUTH_CODES`), reauthentication. |
| `-2402` | SPAKE2+ session invalid | TPAP frame (SMART) | Session lost before the request ran (`SESSION_CODES`, `TapoKasaSessionLostError`): the session is forgotten and the query is attempted again on a new one, a write once. |
| `-40209` | Invalid arguments; invalid login credentials; `discover` refused; `pake_register` refused by a camera | Camera, login | Method answer: `TapoKasaInvalidParamsError`, translation key `invalid_params` with the method. Login: see [Camera HTTPS control channel](camera-channel.md#login-error-codes). `discover` of a camera: no offer, the camera takes the SPAKE2+ login with the usual settings of the cameras. `pake_register` of a camera: `TapoKasaCompatibilityError`, the third-party compatibility setting (see [TPAP](tpap.md#how-the-integration-chooses-tpap)). |
| `-40211` | Missing necessary parameters, answered to the first login request. Three causes: the request carried no `cnonce`; the account-wide Third-Party Compatibility option is off or was not applied to this device; firmware that only accepts SPAKE2+. The option can stay unapplied on one device while an identical one on the same firmware has it (two C121 on 1.9.4); turning it off and on while the device is online cures it at once. Unconfirmed: that the device was offline when it was turned on. See [Camera HTTPS control channel](camera-channel.md#login-error-codes) | Camera login | Firmware that answers it, whatever the cause, only takes the SPAKE2+ login from local applications: the passthrough login raises `TapoKasaUnsupportedError(scheme="tpap")` at once, without any other request; the configuration flow logs in with TPAP, a loaded entry is identified again for that login. The identification sends `discover` for the settings the camera offers, and takes the usual settings of the cameras when the camera offers none or refuses the request (`-40209` included). The SPAKE2+ login then tells the setting apart: a camera that refuses `pake_register` itself with `-40211` or `-40209` raises `TapoKasaCompatibilityError` (the configuration flow shows `third_party_compatibility`, and a loaded entry raises the repair issue of that name at once and retries its setup after 30 s at least); a camera whose setting is off takes the register and refuses every proof as a wrong password, which is reported as refused credentials (the reauthentication form names the setting). Implemented. |
| `-40401` | Session expired (invalid `stok`); during a login, an invitation to the plain-hash login or a refused proof | Camera, TPAP | On a session, lost before the request ran (`SESSION_CODES`): new session, query again, a write once; see [Camera HTTPS control channel](camera-channel.md#login-error-codes) for logins. |
| `-40404` | Device blocked after failed logins; the seconds left are in `sec_left`, under `data` or `error_info` on some firmware and under `result` on others: during a lockout, `pake_register` of a C120 and a C121 on 1.9.4 answers `{"error_code":-40404,"result":{"sec_left":166}}`. Unconfirmed: that the older camera login places `sec_left` under `result` too | Camera login, TPAP | `TapoKasaLockoutError`, no login sent until the end, 1800 s (`LOCKOUT_DELAY`) when no `sec_left` is told; `sec_left` is looked for in `error_info`, `data`, `result` and `result.data` (`client/transport.py`). The same at the top of an answer of the device itself; as the code of a relay, the refusal of its methods. |
| `-40405` … `-40409` | Factory state, out of limit, other error, system blocked, nonce expired | Camera login | Refused method. |
| `-40411`, `-60502` | Account name refused. Both come inside `result.data.code` of an outer `-40401`. The secure login refuses a name other than `admin`: a C200 (hardware 3.0, firmware 1.3.15) with `-40411` and `encrypt_type: ["1","2"]`, an H200 or an H500 with `-60502` and no `encrypt_type`. Unconfirmed: a D235 on 1.2.2 accepted the e-mail address and refused `admin` | Camera login | Authentication failure; the integration always logs in as `admin`. |
| `-40412` | HomeKit login failed | Login | Authentication failure. |
| `-40413` | Invalid nonce; also the challenge of the secure camera login | Camera | On a session, lost before the request ran (`SESSION_CODES`): new session, query again, a write once; challenge during a login. |
| `-40414` | Login needs the local password | Camera login | Refused method. |
| `-40418` | TPAP authentication failed; on a frame, a token that expired | `pake_share`, TPAP frame | At `pake_share`: proof refused (next passcode form, then authentication failure). On a frame refused in clear text: session lost before the request ran (`TapoKasaSessionLostError`), new session, query again, a write once. |
| `-40420` | TPAP tag signature check failed | TPAP frame | Session lost before the request ran (`TapoKasaSessionLostError`): new session, query again, a write once. |
| `-40421` | TPAP session token invalid | TPAP frame, top | Session lost before the request ran (`SESSION_CODES`, `TapoKasaSessionLostError`): new session, query again, a write once. |
| `-60506` | Old password of the local account | Camera login | Refused method. |
| `-80101` | Encryption not supported | Camera | Refused method. |
| `-90000`, `-90001` | No password set on the device | Camera login | Refused method. |

### Request format and methods

| Code | Meaning | Seen in | Reaction |
|---|---|---|---|
| `-1001` | Unspecific error; often a method the device does not have | Element, top | Refused method; through a hub, `TapoKasaMethodError`; retryable only at the top of a batch. |
| `-1002` | Unknown method | Element | `TapoKasaMethodError` (`unsupported_setting`). |
| `-1003` | JSON decoding failed; at the top of a batch, the device cannot take batches (P100) | Top of a batch; answer of a relayed batch | SMART: batches given up for a while and the methods sent alone in the same attempt; camera: the query fails. From a SMART child to a relayed batch: inner batches of the child given up for a while. Elsewhere: refused method. |
| `-1004` | JSON encoding failed | SMART | Refused method. |
| `-1006` | Wrong request length | SMART | Refused method. |
| `-1007` | Cloud failure | SMART | Refused method. |
| `-1008` | Wrong parameters | Element | `TapoKasaInvalidParamsError` (`invalid_params`). |
| `-1010` | Invalid public key | AES handshake | `TapoKasaDeviceError`: the query fails; see [Transports](transports.md#aes-secure-passthrough-over-http). |
| `-1101` | Session parameter error | SMART | Refused method. |
| `-40101` | Parameter to set does not exist (cameras); system error (SMART) | Element | Refused method. |
| `-40105` | Method does not exist | Camera element | Refused method. |
| `-40106` | Method not supported | Camera element | `TapoKasaMethodError` (`unsupported_setting`). |
| `-40109` | The same request was received twice within one second | Camera, camera hub, relays | `TapoKasaRateError`: the query is sent again once after `RETRY_PAUSE` (1 s), on the same session, a write included, since the device ran nothing; a second refusal fails the query. Inside a relayed write it is the refusal of the method, never sent again. |
| `40108` | Device-side timeout (positive code) | Camera, hub relay | `TapoKasaChildFailureError`: translation key `child_failure`; the next poll asks again. |
| `-40210`, `40210` | Protocol format error: unknown module or section, or a request in the wrong form for a hub child | Camera element, top, hub relay | Element of a device reached directly, or of a camera behind its hub: `TapoKasaInvalidParamsError`. Code of a relay (camera hub): `TapoKasaMethodError`, and for a relayed batch, inner batches of the child given up for a while. Top of a batch of the device's own methods: retryable. |
| `-50021` | Relay refused: child model not supported by the hub | Camera hub relay (`err_code`) | `TapoKasaMethodError` for every relayed method (`unsupported_setting`). |
| `-100000` | Client-side (`CODE_MISSING`): a relay that brings no answer from the child | Integration only | Refused method; from a SMART child to a relayed batch, read as an answer it did not understand. |
| `-100001` | Client-side (`CODE_NOT_QUERIED`): method left unanswered by a batch or a write, a read answered without `result`, or a native `get` without its module | Integration only | Refused method; a read is held back like any refused read. |

### Features of SMART devices

| Code | Meaning | Reaction |
|---|---|---|
| `-1201` | Quick setup error | Refused method. |
| `-1301` | Device error (also a child that fails behind a hub) | `TapoKasaChildFailureError` (`child_failure`); the next poll asks again. |
| `-1302` | Device next-event error | Refused method. |
| `-1401`, `-1402` | Firmware error, firmware version error | Refused method. |
| `-1601`, `-1602`, `-1603` | Time error, system time error, time not saved | Refused method. |
| `-1701`, `-1702` | Wireless error, wireless operation not supported | Refused method. |
| `-1801` … `-1805` | Schedule error, list full, conflict, not saved, index error | Refused method. |
| `-1901`, `-1902`, `-1903` | Countdown error, conflict, not saved | Refused method. |
| `-2001`, `-2002`, `-2003` | Away mode error, conflict, not saved | Refused method. |
| `-2301`, `-2302` | Daylight saving error, not saved | Refused method. |
| `-3001` | Robot vacuum: battery low | Refused method. |
| `-40203` | Sensor already bound | Refused method. |

### Features of cameras

| Code | Meaning | Reaction (translation key) |
|---|---|---|
| `-64302`, `-64321` | Preset not found, preset deleted | `preset_not_found` |
| `-64303` | Motor busy (a patrol runs) | A move is sent again once after `cruiseStop`; otherwise `motor_busy` |
| `-64304` | Motor at its end stop (locked rotor) | `motor_end_stop` |
| `-64305` | Preset added while moving | `method_refused` |
| `-64306` | Presets full | `presets_full` |
| `-64324` | Privacy mode on | `privacy_mode_on` |
| `-64336` | Motor facing a masked area | `motor_masked_area` |
| `-40214` | Unconfirmed: answered now and then to a move to a preset (C210, and the second lens of a C246D) and to a notification write; its meaning is unknown, and the same request may succeed when sent again | `method_refused` |
| `-52409` | SD card unplugged | `sd_card_missing` |
| `-71114` | Storage does not exist | `sd_card_missing` |
| `-71115` | SD card loading | `sd_card_loading` |
| `-52422` | SD card unusable | `method_refused` |
| `-1104` | SD card offline | `method_refused` |
| `-71101` | Every playback client identifier in use | Recordings: see [Storage and recordings](../devices/cameras/storage-and-recordings.md) |
| `-71102`, `-71103` | Playback client identifier taken (Unconfirmed: answered while the Tapo app holds the media service), invalid | Recordings: a new identifier for `-71103`; `-71102` is raised (`method_refused`) |
| `-71112` | Unconfirmed: answered to a recording search sent while the device starts or is browsed at start-up; its meaning is unknown | Recordings: raised without retry (`method_refused`) |
| `-71105` | Playback search failed (also a day without recordings) | Recordings: search again with a new identifier |
| `-52402` | Video on demand: invalid request | Media: see [Media](media.md) |
| `-52405`, `-52407`, `-52419` | Too many requests, clients, HTTPS clients | Media; `-52405` and `-52407` refuse the speaker with `media_player_busy` |
| `-52411` | Talk already in use | Media |
| `-52417`, `-52435` | Video on demand session occupied, full | Media; they refuse the speaker with `media_player_busy` |
| `-52423` | Audio parameters invalid | Media |
| `72102` | Quick response does not exist | `quick_response_unknown`; a doorbell reached directly is read again, which brings the responses it has |
| `-72101` | Wired connection not found | `method_refused` |
| `-63103` | Device name too long | `method_refused` |
| `-40321` | IP address conflict | `method_refused` |
| `-90404` | Battery too low to update the firmware | `update_low_battery` (`update.py`) |
| `-69051` … `-69057` | Diagnosis: type not supported, task list full, task busy, internal error, identifier not found, no task | `method_refused` |
| `-69060` … `-69065` | Cloud link down, ONVIF wrong time, cloud NTP no answer, cloud wrong time, SNTP no answer, SNTP wrong time | `method_refused` |
| `-69076` … `-69085` | Link not connected, Wi-Fi weak, local network poor, network to the cloud poor, Internet poor, DNS timeout, DNS error, ping no answer, several DHCP servers, DHCP error | `method_refused` |
| `-69094` … `-69097` | Stream session closed, bitrate exception, too many streams, stream without Internet | `method_refused` |

Unconfirmed: codes other than these exist in vendor application
tables (cloud and application-only ranges `-100001` … `-100007`, `-1200xx`,
`-5300x`, `-5342x`); none was seen on the local API, and the integration's
client-side values `-100000` and `-100001` live in the same range.

## Time limits, pacing and concurrency

Device facts:

- A device handles one request at a time per session: the counters and tags
  of the camera channel and of TPAP only make sense in order, and two logins
  displace each other.
- Cameras and camera hubs refuse the same request received twice within one
  second (`-40109`), and run nothing for it.
- Large batches can take seconds: about 5.8 s for a KH100 with 15 children.
  A hub that relays to a paired device may have to wake it before it
  answers, and a read that asks the vendor cloud (the offer of a new
  firmware) answers only once the cloud did.
- Some plugs (P100) and camera hubs (H200 on firmware 1.7.5, whose answers
  announce `Connection: keep-alive`) close the connection after each
  request: the next request written on that connection fails as a broken
  connection.
- A camera (C220 hardware 2.0 on firmware 1.3.1) polled every few seconds
  resets its connection after 36 to 99 s and then refuses every new
  connection for 8 to 9 s.
- A write to an offline hub child is answered only after a long delay.

Integration:

| Item | Value | Where |
|---|---|---|
| Time limit of one HTTP exchange (connection, TLS, request, complete answer) | 10 s (`DEFAULT_TIMEOUT`) | `client/http.py` (`async_post`) |
| Attempts of one query | A read: 1 + `DEFAULT_RETRIES` (1) = 2, plus one repeat of a request refused for coming too soon. A write: 1, plus that repeat, plus one more on a new session when the device refused the session before running it (`TapoKasaSessionLostError`). Read or write: sent again after pauses of 1, 2 and 4 s, apart from these attempts, when the device refused the connection (see [Retries](#retries)) | `TapoKasaProtocol._async_attempts` |
| Pause before a new session | 1 s (`RETRY_PAUSE`) | `_async_renewed` |
| Pause after a broken connection or a server error | 0.25 s (`CONNECTION_PAUSE`), same session | `_async_attempts` |
| Pause before repeating a request refused for coming too soon | 1 s (`RETRY_PAUSE`), same session | `_async_attempts` |
| Queries at a time per connection | One: the gate (`TapoKasaGate`) is held for the whole query, attempts and pauses included; the children of a hub share the protocol object, hence the gate, of the hub | `client/protocol.py` |
| Exchanges at a time per transport | One: `TapoKasaTransport._lock` | `client/transport.py` |
| Time limit of a write or an action | 10 s (`DEFAULT_TIMEOUT`) from the moment the query holds the gate | `client/device.py` (`_urgency`, `_async_action`) |
| Time limit of slow reads and of the trigger logs on the connection of a hub | 4 s (`SLOW_READ_TIMEOUT`) from the moment the query holds the gate | `client/device.py` |
| Wait of a slow read for its turn | At most 4 s (`SLOW_READ_TIMEOUT`); past that it is dropped without traffic (`TapoKasaDroppedError`) | `TapoKasaGate` |
| Refresh interval | 30 s (`UPDATE_INTERVAL`); 5 s for a SMART hub and for a hub with sub-GHz children (`HUB_UPDATE_INTERVAL`); 600 s for devices on battery and sub-GHz children (`BATTERY_UPDATE_INTERVAL`) | `const.py`, `coordinator.py` |
| Trigger logs of a hub | A cycle every 1 to 5 s, see [Hub trigger logs](events.md#hub-trigger-logs) | `hub_events.py` |

The config flow connects with `retries=0`, so a login is presented once
(`_async_login` in `config_flow.py`).

## How the integration builds requests

### Requests and reads

- `TapoKasaRequest(method, params)` (`client/models.py`) is one method with
  its parameters.
- `TapoKasaQuery` (`client/models.py`) is one read of the catalogue:
  `key` (name under which its result is stored in a snapshot), `method`,
  `params`, `component` (component the device must have negotiated, `None`
  to send it anyway), `alternatives` (other components that serve as well),
  `ungated` (kinds that get the read whatever their components), `kinds`
  (device kinds it applies to, `None` for all), `children` (sent to devices
  behind a hub), `root` (sent to devices reached directly) and `interval`
  (seconds between two reads, `None` for every refresh). The catalogue
  (`client/catalog.py`) declares every read once: `CAMERA_QUERIES` for
  cameras, doorbells and camera hubs, `SMART_QUERIES` for chimes, SMART
  hubs and the sub-GHz devices paired with a hub. Several reads may share a
  wire method and differ by their parameters.
- A few reads of the catalogue are never part of a refresh.
  `UNREFRESHED_QUERIES` (`client/catalog.py`) is the one place that tells
  when each of them is sent instead, as a `TapoKasaReadMoment`: the
  component negotiations `COMPONENTS` (`getAppComponentList`) and
  `SMART_COMPONENTS` (`component_nego`) at `CONNECTION`, that is at the
  setup of the entry and each time it is loaded again, never in between,
  even when the device reports a new firmware; the categories a hub can
  pair, `CHILD_CATEGORIES` (`getSupportChildDeviceCategory`) and
  `SMART_CHILD_CATEGORIES` (`get_support_child_device_category`), at
  `PAIRING`, when a pairing scan starts; and `CHILD_ENTRY` at `NEVER`: its
  result is the entry the hub lists a sub-GHz device with, taken from the
  child list of the hub. These reads carry no `interval`, which only spaces
  the reads of a refresh.
- `_applies` (`client/device.py`) keeps the reads that match the device
  (root or child, kind, negotiated components) when the device is built.
- `TapoKasaDevice._variants` turns a read into its requests: one per paired
  doorbell for `CHIME_ALARMS` (`{"mac": …}`), one with `chn_id` listing every
  lens for the reads of `LENS_QUERIES` on a multi-lens camera, otherwise one
  with the declared parameters.

### Public operations of the request layer

`TapoKasaProtocol` (`client/protocol.py`), one per connection:

| Operation | What it does | Returns |
|---|---|---|
| `async_query(requests, *, child_id=None, child_dialect=None, retries=DEFAULT_RETRIES, priority=STATE, timeout=None, write=None, owner=None)` | Runs several methods as one query. `write` defaults to whether the priority is `WRITE`; `owner` makes it a slow read of that device. | One outcome per request, in order: the result object (empty for a write without data) or a `TapoKasaDeviceError` for a refused method. Only a failure of the whole query is raised. |
| `async_call(method, params=None, *, child_id=None, child_dialect=None, retries, priority, timeout, write)` | One method. | Its result; a refusal is raised. |
| `async_native(verb, payload, *, child_id=None, retries, priority, timeout)` | One native camera request; a write when its priority is `WRITE`. | The answer without `error_code`; a refusal is raised. |
| `async_list(method, params, key, child_id=None, *, child_dialect=None, priority=STATE)` | A paged list, read in one query. | `TapoKasaChildList(entries, complete)`. |
| `async_query_children(requests, *, priority, retries, timeout)` | One read relayed to each of several SMART children, keyed by child identifier. | One outcome per child. |

With `child_id` the methods are relayed by the parent to that child, in the
dialect of the parent unless `child_dialect` names another one (a SMART
child of a camera hub). `children_batching` tells whether requests to
several children share one batch (`None` before any was sent, `False` while
given up), and `forget(child_id)` drops what was learned of a child that
left its parent.

### Priority gate

`TapoKasaGate` holds the connection of a device and of the children it
relays for for one query at a time. A query that finds it held waits in the
class of its priority (`TapoKasaPriority`): `WRITE` (0), `EVENT` (1, the
trigger logs of a hub), `STATE` (2, the state poll, the default) and `SLOW`
(3, reads with an interval and the reads of a camera behind its hub). The
lowest class is served first, in order of arrival inside a class. The query
on the wire is never interrupted, and its own time limit, which runs from
the moment it holds the gate, bounds how long it holds it.

Slow reads that name an owner (the device whose reads they are) take turns:
among the waiting slow reads, the one whose device was served longest ago
goes first, a device never served before any other. Such a read waits for
its turn `SLOW_READ_TIMEOUT` (4 s) at most; past that it leaves the queue
and raises `TapoKasaDroppedError` without any traffic, and its reads stay
due for the next refresh. A cancelled or dropped waiter that was handed the
gate in the meantime hands it on. Implemented.

The device layer uses the classes this way:

| Request | Class | Time limit | Owner |
|---|---|---|---|
| Write or action of a user, read a user asks for at once (`async_read_now`) | `WRITE` | 10 s | — |
| Read on demand whose method only reads (`get`, `read`, `search`) | `STATE` | — | — |
| Trigger logs of the paired devices | `EVENT` | 4 s | — |
| State poll of a device reached directly, child lists | `STATE` | — | — |
| State read of a camera behind its hub | `SLOW` | — (it may have to be woken) | the camera, once it answered its identity read |
| Reads with an interval on the connection of a hub, for the hub or a child | `SLOW` | 4 s | the device |
| Reads with an interval of a chime | `SLOW` | — | — |
| Reads that wait for the vendor cloud (`SMART_LATEST_FW`) | `SLOW`, each in a query of its own after the other slow reads | as the other slow reads | as the other slow reads |

### Batching

`_batches` spreads the methods of a query over batches (`_RULES`):

| Rule | Camera dialect | SMART dialect |
|---|---|---|
| Methods per batch (`batch_size`) | No limit | 5 |
| A query of one method travels in a batch (`batch_single`) | Yes | No: sent alone |
| Batches given up for a while for a device that cannot take them (`batch_fallback`) | No | Yes |
| A whole answer without a code is a success (`bare_success`) | Yes | No |
| Relay method and builder | `controlChild`, `_camera_relay` | `control_child`, `_smart_relay` |
| One relay travels in a batch of the parent (`relay_batched`) | Yes | No |
| Relay stamped with `request_time_milis` and `terminal_uuid` (`relay_stamped`) | No | Yes |
| Member holding the child's answer (`relay_member`) | `response_data` | `responseData` |
| Children that get one relay per method, all in one batch of the parent (`relay_spread`) | SMART children | None |
| Answers of children read with the relayed table (`relayed_codes`) | No (cameras answer alike, relayed or not) | Yes |
| Relay codes that give up the inner batches of a child (`relay_unbatched`) | `-40210`, `40210` | None |
| Page parameters (`page`) | `start_index` inside the first module (`_camera_page`) | `start_index` next to the parameters (`_smart_page`) |

- A method goes to the first batch that has room and does not already hold
  the same method name, so that every answer is matched by name, whatever
  order the device answers in. Methods with the same name and different
  parameters (chime ringtones per doorbell, reads sharing a wire method) go
  to different batches.
- `connectAp`, `getConnectStatus` and `scanApList` (`_UNBATCHED`) never go in
  a batch.
- No batch is built while batches are given up, nor when a SMART query
  holds a single method.

### Sending a batch

`_async_batch`:

1. Builds `{"method":"multipleRequest","params":{"requests":[…]}}` with
   `_named` elements (`params` omitted when empty), stamped when sent
   directly, relayed when a child is named.
2. A batch sent directly that gets no answer in time gives up batches
   (SMART only) and the time-out is raised, so that the next attempt sends
   each method alone; that give-up stays only if the query then succeeds.
3. The code at the top of a batch sent directly, or of the relay of a
   relayed batch, is classified (see
   [Where a code is read](#where-a-code-is-read)). `1200` at the top of a
   batch sent directly leaves its methods to be sent alone, in both
   dialects, and neither gives batches up nor tells that they work.
4. Each element of `result.responses` that names a method of the batch gives
   that method its outcome: its `result`, or the refusal of the class its
   code tells. Elements naming no method of the batch are ignored.
5. When no element matched in a relayed batch, the code of the child's
   answer decides: a code of `_INNER_REFUSAL_CODES`, or no code, from a
   SMART child gives up its inner batches and leaves the methods of a read
   to be sent alone; any other code refuses every method of the batch.
6. In a write, every method left unanswered gets `CODE_NOT_QUERIED`
   (`-100001`).

`_async_batch` also tells whether the device took the batch: answered
without a failure of the batch as a whole and without giving batches up.
Only such a batch puts batches back in use (see
[Fallback and re-arm](#fallback-and-re-arm)). A batch that failed to run
(`1200`), a relay the parent refused with a code other than the ones that
give batches up, and a batch a child answered with a code alone fail for
reasons of their own and tell nothing about batches.

### Fallback and re-arm

A device, or a child behind its parent, that proves unable to take batches
gets its methods one by one for a while (`_Fallback` in
`client/protocol.py`). Three records exist per connection: the batches of
the device itself (given up after `-1003` or a batch left unanswered in
time, SMART only), the inner batches relayed to each child (given up after
a batch the child does not understand, or that a camera hub refuses to
relay with `-40210` or `40210`), and the batches of relays shared by several
children (see [Several children in one query](#several-children-in-one-query)).

| Rule | Value |
|---|---|
| Batches tried again | once `_REARM_SUCCESSES` (10) queries succeeded without batches, or `_REARM_DELAY` (3 600 s) passed, whichever comes first: the next query that may send batches sends them |
| Each refusal in a row | doubles both, up to `_MAX_REARM_FACTOR` (24): 240 queries or 24 hours at most |
| Batches back in use | only once the device takes a batch again (`worked`, logged at debug level as "%s taken by the device again"): the row of refusals ends, and the next refusal starts from 10 queries or 1 hour again. Trying batches again changes nothing by itself |
| A batch tried again that fails as a whole for a reason of its own (`1200`, a relay refused with another code, a child that answers with a code alone) | Nothing changes: batches stay due and the next query sends them again |
| Batches given up by a code: `-1003` at the top of a batch of the device, `-40210` or `40210` for a batch relayed by a camera hub, a code of `_INNER_REFUSAL_CODES` answered by a SMART child, a shared batch refused as a whole with a code or with a relay refused inside it | Kept and logged at once, whatever becomes of the query: the device answered, and the methods sent one by one take longer than one batch, which alone may make the query run out of time |
| Batches given up for another reason: a batch sent directly left unanswered in time, a SMART child that answers a batch without any code or of which the parent brings nothing back, a shared batch whose elements cannot be paired | Kept, and logged, only once the query succeeds; taken back as they were before the query when it fails, is cancelled or runs out of time |
| A query that fails as a whole (out of time, out of reach) | Gives no batches up beyond those refused by a code, and puts none back in use: a device out of reach fails batches and single requests alike |
| Log of a give-up | a warning for the first refusal of a row ("%s refused by the device, given up for %s queries or %s seconds"), debug for the next ones |
| A child that leaves its parent | what was learned of its inner batches is forgotten |

Implemented.

### Methods left unanswered

`_async_attempt` sends alone, after the batches, every method that got no
outcome: the `_UNBATCHED` methods, the methods a device dropped from its
answer in a read, the methods of a batch refused with `1200` or `-1003`,
and every method when no batch was built. Such a single request is
`{"method":m,"request_time_milis":…,"terminal_uuid":"…","params":p}` sent
directly (`params` left out when empty), or a relay of
`{"method":m,"params":p}` (with `params: null` when none). Its top-level code
is its outcome; when the attempt sent no batch at all, a code of
`SESSION_CODES` or `AUTH_CODES` fails the query instead, since nothing else
would renew the session of a device that takes methods one by one.
Implemented.

### Relays

`_async_relay` builds the relay of the dialect around the request for the
child and sends it through the parent's transport: alone for `control_child`,
as the single element of a `multipleRequest` for `controlChild`. The
parent's top-level code is guarded (a lost session, refused credentials or a
request sent too soon fail the query); the code the parent gives the relay
is read as described under
[Relay to children: `controlChild`](#relay-to-children-controlchild), and a
relay without an answer of the child gets `CODE_MISSING`. A non-zero relay
code is the refusal of every relayed method, read with the relayed table. A
relayed read that runs out of time fails the query but keeps the session of
the parent, which was waiting for its child. Implemented.

The methods of a SMART child of a camera hub go one relay per method, all
in one outer batch (`_async_spread`); see
[Relay to children: `controlChild`](#relay-to-children-controlchild) for
the pairing by position and the identity check. Implemented.

### Several children in one query

`async_query_children` relays one read to each of several SMART children
(the trigger logs of a hub). The relays share batches of the parent of the
dialect's size (5 relays on a SMART hub, all of them on a camera hub),
paired by position. A batch the parent refuses as a whole with a code that
does not tell a lost session, an element whose relay code is a method
refusal or `-1003` (`_ELEMENT_REFUSAL_CODES`), and an answer whose
elements cannot be paired, give up shared batches from that batch on: the
relays left without an answer are sent alone, one request per child, and so
are all of them while shared batches are given up. The first two are
refusals by a code and stay whatever becomes of the query; the third is
taken back when the query fails. Only a query whose shared batches all had
every element paired, none refused, puts shared batches back in use. A
query of one child, or of several without a shared batch, counts towards
trying again.
Unconfirmed: that a SMART hub takes several `control_child` relays in one
`multipleRequest` and answers them in order. Implemented.

### Lists

`_async_pages` reads a paged list in one query (`async_list`, under the
gate of the caller's priority). The first page is read with the retries of
any query and its failure is raised; a later page gets a single attempt, and
its failure only ends the list (refused credentials are still raised).

- Pages are asked from `start_index` 0, then from the number of entries
  read so far, 50 pages at most (`_MAX_PAGES`).
- With `sum`, the list is complete once the entries read reach it and every
  page was sound. Without `sum`, it is complete once a page comes back empty
  or shorter than the page before it, every page being sound.
- The list ends incomplete when a page fails after the first, starts
  elsewhere than asked, lacks its list, repeats a device or names none
  (unsound), announces another total than the first page or none where the
  first one did, comes empty or short before the total, or when the page cap
  is reached.
- A page that takes the list, or the total it announces, beyond
  `MAX_CHILDREN` (256) entries, or the list beyond `_MAX_LIST_SIZE` (256 ×
  4 KiB of compact JSON), is left out and ends the list incomplete.
- The entries of each page join those read before through
  `collect_entries` (`client/models.py`): an entry that names a device an
  earlier entry named is dropped, the first entry of a device listed twice
  standing for it, and an entry that names no device by a text is kept for
  the device layer to reject; either makes the page unsound, and so does
  an element that is not an object, which is dropped.
- `TapoKasaChildList(entries, complete)` returns what was read, built by
  `answered_list` (`client/protocol.py`), which logs a list left
  incomplete at debug level ("List of %s left incomplete by the device",
  logger `custom_components.tapo_kasa.client.protocol`). The list of the
  cameras a camera hub lists apart, which is not paged, is gathered and
  logged by the same two helpers.

The device layer reads the child list of a hub (`CHILD_DEVICES` or
`SMART_CHILD_DEVICES`) at every refresh, and the components of its children
(`CHILD_COMPONENTS` or `SMART_CHILD_COMPONENTS`) when a listed child has
components not yet known or a new firmware. Only a list read in full
changes which children the hub has: a new child is added from it, and a
child missing from `CHILD_REMOVAL_LISTS` (3) complete lists in a row, or
from one complete list after it was unpaired from Home Assistant, is
removed. An incomplete list only updates the children it holds; an answer
without the list itself is never a complete list, even from a hub with
nothing paired, since camera hubs answer that way with devices paired too,
while a list present and empty is complete. Nor does a refresh change the
children while the component list a listed child waits for came without
any list, at that read or an earlier one within the hold of the read
(logged at debug level as "Component list of the children answered without
the list, so the children are kept as they are"); a component read that
fails, or that leaves a child out, lets the child come without components.
The count of devices a camera hub announces in its identity (`child_num`)
is used nowhere: it is never compared with the list (see
[camera-hubs.md](../devices/camera-hubs.md#child-list-and-count)).

A camera hub with the `generalCameraManage` component also reads the
cameras it lists apart (`GENERAL_CAMERAS`, `getGeneralDeviceList`), after
the child list, as a slow read of the hub, in one request that the camera
dialect sends in a `multipleRequest`, as any named method. That list
follows the same rules, with three exceptions:

- An answer whose section leaves the list out is an empty list read in
  full.
- A refusal of the read as a request the hub does not know is a refusal
  for good: a `TapoKasaMethodError` or a `TapoKasaInvalidParamsError`, that
  is a code of `METHOD_CODES` or `INVALID_PARAMS_CODES`, in the answer of
  the method or at the top of the answer of the batch that carries it, at
  any read before the hub answered the list since the connection was made,
  or since a read of its identity last reported another firmware. It may
  come at the first read or at a later one, as at the refresh that follows
  a read that timed out at setup and was held back. The read is then not
  sent again, with no hold counted, until a new connection, or until a
  read of the identity of the hub reports another firmware (the `info`
  setter clears the refusal on the same connection, and the list is asked
  again within that refresh, before the reload such a firmware brings
  outside the setup of the entry). The components of a hub are read at the
  connection alone, its refreshes keeping them as they were (`_renewed`),
  so no change of them clears the refusal. The refusal is logged once
  at debug level ("Cameras listed apart not read (%s): the hub does not
  have the list, asked again at the next connection"), since it tells
  nothing wrong with the hub. The cameras it listed go out of reach
  meanwhile, without being counted missing, and none is added. A code at
  the top of the answer of the batch that the transport reads as a lost
  session (`RETRYABLE_CODES`, such as `-40210` or `-1001`, see
  [Where a code is read](#where-a-code-is-read)) is no such refusal: the
  read is sent again on a new session, and a read that keeps getting it
  fails as a lost session.
- Every other failure of the read is held back as a refused read and asked
  again after the hold, where a child list that fails is read again at the
  next refresh: a method or parameters refusal after an answer on the same
  connection, a lost session, an answer without the section of these
  cameras or whose list member is no list, a time-out and a lost
  connection included. Each is logged at debug level ("Cameras listed apart
  not read (%s): asked again in %s seconds"). Meanwhile the cameras the
  hub listed earlier on the same connection are kept as they are, and on
  a connection on which the hub has not answered the list in full yet, as
  after a restart whose reads of the list all failed so far, the cameras
  the entry recorded as listed apart keep only their registry device, with
  their entities unavailable, until the hub answers the list in full: an
  answer read but not in full adds none of them (see
  [camera-hubs.md](../devices/camera-hubs.md#cameras-listed-apart-getgeneraldevicelist)).

Implemented.

Each entry of either list is read on its own (`_child_id`, `_usable` and
`_relist` in `client/device.py`):

- An entry whose `device_id` is not a text of 1 to 64 hexadecimal digits
  is left out of the list, logged once at warning level without the
  identifier ("Device listed by a hub left out, its identifier is
  malformed"), in the child list and in the list of the cameras listed
  apart alike; a device found by a pairing scan with such an identifier is
  dropped the same way. An entry whose `device_id` is no text (a number,
  `null` or no member at all) also leaves its list not read in full, and so
  does an element of the list that is not an object, which is dropped
  without a warning, and so does an entry that names a device an earlier
  entry of the list named, which is dropped, the first entry of the device
  standing for it (`collect_entries` in `client/models.py`, for both
  lists). A list read but not in full is logged at debug level ("List of
  %s left incomplete by the device", with the method of the list:
  `getGeneralDeviceList` for the cameras listed apart), for both lists by
  `answered_list` in `client/protocol.py`, under the logger
  `custom_components.tapo_kasa.client.protocol`.
- An entry in which a member that tells what the device is or whether it
  is within reach (`alias`, `category`, `device_alias`, `device_model`,
  `device_type`, `fw_ver`, `hw_ver`, `hw_version`, `mac`, `model`,
  `nickname`, `power`, `status`, `sw_ver`, `sw_version`, `type`, all texts,
  and `online`, a boolean) holds a value of another type is malformed; a
  `null` value counts as a missing member. It is skipped for that list and
  logged once at warning level with the name of the member, never its
  value ("Entry of a paired device skipped, its member %s is malformed").
  The device keeps the entry, identity and reach it had and is not counted
  missing; a device not known yet is not added from it.
- At the third list in a row (`CHILD_REMOVAL_LISTS`, 3) that gave a
  device a malformed entry, a sub-GHz device or a camera listed apart,
  whose state comes from its entry alone, goes out of reach; it is not
  removed, and its next well-formed entry brings it back. A camera relayed
  to keeps the reach of its last well-formed entry, online or offline.
  The diagnostics of the hub list such entries under `skipped`, by category
  and model only (see
  [camera-hubs.md](../devices/camera-hubs.md#malformed-entries)).

Implemented.

### Retries

`_async_attempts` runs the attempts of one query once it holds the gate:

| Failure of an attempt | Session | Pause | Next |
|---|---|---|---|
| `TapoKasaRateError` (`-40109`) | Kept | 1 s | Sent again once, read or write; a second one is raised. |
| `TapoKasaSessionLostError` (a session the device refused before running the request) | Forgotten | 1 s | A read with attempts left: again on a new session. A write: sent again once on a new session, whatever its attempts. |
| Any other `TapoKasaRetryableError` (lost session) | Forgotten | 1 s | A read with attempts left: again on a new session. A write: raised. |
| `TapoKasaTimeoutError` of a query to the device itself | Forgotten | 1 s | As for a lost session. |
| `TapoKasaTimeoutError` of a relayed query | Kept | — | Raised: the parent was waiting for its child. |
| `TapoKasaRefusedError` (connection refused by the device) | Kept | 1 s, 2 s, then 4 s | Read or write: sent again after each pause in turn, apart from the attempts, once a query of the protocol succeeded and as long as the pause ends before the time limit of the query; raised once the pauses are used up, and at once by a protocol that never got an answer. |
| `TapoKasaConnectionError` (other than a refusal or a time-out; a server error included) | Kept | 0.25 s | A read with attempts left: again on the same session. A write: raised. |
| `TapoKasaAuthError` (refused credentials) and its subclass `TapoKasaLockoutError` | Forgotten | — | Handed to the transport first (`note_refusal`): refused credentials keep every later login of the connection from being sent, a suspension is remembered for the device while it lasts. Raised at once. |
| Any other `TapoKasaError` (refusal of a batch, unusable answer, unsupported scheme) | Forgotten | — | Raised at once. |

- `DEFAULT_RETRIES` is 1: a read is attempted twice at most, the repeat of a
  request sent too soon apart.
- A write is sent again only after an answer that shows the device ran
  nothing of it: `-40109`, a session the device turned down before running
  the request (`TapoKasaSessionLostError`, once, on a new session), and a
  connection the device refused to open (`TapoKasaRefusedError`). Any other
  failure may come after the device ran it: a write is never sent again
  after HTTP 500 without a code, an answer that cannot be read, a time
  limit reached or a connection that broke once the request was written.
  The answers that count as a session refused before the request ran are
  listed in
  [transports.md](transports.md#what-a-client-does).
- A device that resets a connection may refuse new ones for several
  seconds; a refusal before the device ever answered on the connection,
  as at setup, is reported at once, so that an address where nothing
  listens is not waited for.
- A new session opened to repeat a query is not opened again before a query
  succeeds (`_renewable`): a device whose sessions keep being lost costs one
  new session per query at most.
- The overall time limit of a query, when the caller gives one, runs from
  the moment it holds the gate; running out raises `TapoKasaTimeoutError`
  and keeps the session.

Implemented.

## Device layer reactions

`TapoKasaDevice` (`client/device.py`):

- **Refresh.** One query holds every read due at every refresh; the
  identity read (`DEVICE_INFO`, `SMART_INFO`) is required: its refusal, or
  an answer without the identity, fails the refresh. Reads with an interval
  follow in a query of their own (see [Priority gate](#priority-gate)),
  whose failure only counts against them. Implemented.
- **Hold-back.** A refused read keeps its previous result and is held back
  for 30 s × the number of refusals in a row (`_BACKOFF`). After 10
  refusals in a row (`_MAX_FAILURES`) it is given up: its result leaves the
  snapshot, and it is tried again after an hour (`_GIVEN_UP_HOLD`), then
  twice as long at each new refusal, up to a day (`_MAX_HOLD`). An answer
  clears the count; a new firmware version or a new list of components
  starts every read over. A device reached directly reads its components
  at the connection alone, so that on one connection only a new firmware
  its identity read reports starts its reads over; a device paired with a
  hub gets new components when the hub reads its components again, as
  once it lists the device with another firmware. Implemented.
- **Unanswered queries of sub-GHz children.** A query to a sub-GHz child
  that fails as a whole by a lost connection, an unusable answer or a lost
  session (`_UNANSWERED`) counts against none of its reads; a refusal with a
  code or a time-out does. Implemented.
- **List of the cameras a camera hub lists apart.** Its read
  (`GENERAL_CAMERAS`) is held back the same way after a failure, a
  time-out, a lost connection, a lost session, an answer that cannot be
  decoded and an answer without the section of these cameras included,
  and a new connection asks for it again at once. A method or parameters
  refusal (`TapoKasaMethodError`, `TapoKasaInvalidParamsError`), in the
  answer of the method or at the top of the answer of its batch, at any
  read before the hub answered the list since the connection, or since a
  read of its identity reported another firmware, is the one refusal that
  is final: the read is not sent again and no hold is counted
  (`general_refused`), until a new connection or until a read of the
  identity of the hub reports another firmware, which also ends a hold of
  the read on the same connection. A code
  of `RETRYABLE_CODES` at the top of the answer of its batch is a lost
  session, never that refusal. Refused credentials fail the refresh
  instead, and a turn that did not come in time is no failure and leaves
  it due (see [Lists](#lists)). Implemented.
- **Connection.** `async_connect` negotiates in one query (`_NEGOTIATIONS`):
  identity, components and lenses for the camera dialect; identity,
  components and paired doorbells for the SMART dialect, a SMART hub
  refusing the last one, which costs less than a second query. The reads
  of `_REQUIRED` must be answered; a SMART device that refuses its
  component list is driven with the reads that need no component. The
  component list of a device is read there only, at the setup of its entry
  and at each reload, never during refreshes (`UNREFRESHED_QUERIES`): a
  refresh of the device reached directly that reports another firmware than
  the one the setup read reloads the entry, once, which reads the
  components again (`_async_follow_firmware` in `coordinator.py`). A hub
  then reads its child list, and the components of a child again once it
  lists it with another firmware. Implemented.
- **Children of a hub.** A request whose method does not start with `get`,
  `read` or `search` to a child the hub lists out of reach raises
  `TapoKasaChildOfflineError` without any traffic (translation key
  `child_offline`). Reads are still sent. A write makes the read of the same
  name due at once, whether it succeeded or failed. Implemented.
- **Motor busy.** A move (`motorMove`, `motorMoveToPreset`, `relativeMove`,
  `cruiseMove`, `manualCalibrate`, or a native `do` on module `motor`)
  refused with `-64303` is sent again once after `cruiseStop`
  (`{"motor":{"cruise_stop":{}}}`, `STOP_PATROL`). Implemented.
- **Coordinator.** A failed refresh raises `UpdateFailed` with the translation
  of the failure (`retry_after` set for a lockout); refused credentials raise
  `ConfigEntryAuthFailed`; a device that refuses its stored login scheme
  (`TapoKasaUnsupportedError` with a scheme, `TapoKasaCompatibilityError`)
  schedules one reload of the entry, which identifies it again (see
  [Discovery](discovery.md#identification-again-after-a-firmware-update)),
  and so does a new firmware of the device reached directly, logged at info
  level ("Reloading <entry title> because its firmware changed from <old>
  to <new>").
  Entity actions raise `HomeAssistantError` with the same translations and
  start a reauthentication on refused credentials (`async_execute` in
  `entity.py`). Implemented.

## Redaction of secrets

Requests and answers can carry secrets:

| Request or answer | Secret members |
|---|---|
| `set_qs_info` (SMART onboarding) | Account `username` and `password`, Wi-Fi `password` (Base64 text) |
| `connectAp` (camera onboarding) | Wi-Fi `password` |
| `changeAdminPassword` (cameras) | `old_passwd`, `passwd`, `ciphertext` |
| Login requests of every transport | Password hashes, digests, nonces, shares |
| Pairing information of Matter-capable devices | `setup_code`, `setup_payload` |
| Device information | `mac`, `ip`, `ssid` (Base64 text on SMART devices), `nickname` (Base64 text), `device_id`, `hw_id`, `fw_id`, `oem_id`, `latitude`, `longitude`, `region`, `owner` |

Integration:

- No request or answer body, and no request path, is ever logged:
  `async_post` writes one debug record per exchange with the host, the first
  path segment cut at its first `=`, the HTTP status and the duration. An HTTP
  client error (`ClientResponseError`) whose text would quote the URL is
  raised without its cause. Implemented.
- Exception texts are fixed per class and never contain device data
  (`client/errors.py`); translation placeholders are limited to a method
  name, a code and minutes. Implemented.
- Diagnostics (`diagnostics.py`) keep the answers of the last refresh read by
  read, masked with `async_redact_data` and `TO_REDACT` (names, addresses,
  identifiers, accounts, location, time zone, pairing codes, tokens and
  nonces), and member names that are hardware addresses are replaced as well
  (`_mask_address_names`). The last failure is reported by its exception type
  only. Implemented.
- The integration sends none of the onboarding or password-changing requests
  above. Not implemented, on purpose.

## Implementation status

| Feature | Status | Where |
|---|---|---|
| SMART envelope (`request_time_milis`, `terminal_uuid`, `params` omission) | Implemented | `_stamp`, `_named` |
| SMART batches of 5, matching by name, leftovers sent alone | Implemented | `_batches`, `_async_batch`, `_async_attempt` |
| Batch failed as a whole (`1200`): methods sent alone, both dialects | Implemented | `_async_batch` |
| SMART batch fallback after `-1003` or a batch left unanswered in time | Implemented | `_unbatch` |
| Re-arming batches after a fallback (10 queries or 1 hour, doubling to 24); only a batch the device takes puts them back in use | Implemented | `_Fallback` |
| Give-ups by a code kept whatever the query becomes; other give-ups taken back when the query fails | Implemented | `_give_up`, `_async_hold` |
| SMART relay `control_child` | Implemented (SMART hubs) | `_smart_relay`, `_async_relay` |
| Inner batches relayed to a child given up when not understood | Implemented | `_async_batch`, `_inner_fallback` |
| SMART paging (`start_index`), completeness of lists | Implemented | `_smart_page`, `_async_pages` |
| Paging by `start_id` (`get_trigger_logs`) | Implemented | `catalog.trigger_logs`, `client/triggers.py` |
| Camera named methods in `multipleRequest` | Implemented | `_RULES[TapoKasaDialect.CAMERA]` |
| Camera native `get`/`set`/`do` | Implemented | `async_native`, `_async_native` |
| Camera relay `controlChild` with a nested batch | Implemented | `_camera_relay`, `_async_spread` |
| `err_code` of refused relays (`-50021`, `40210`) | Implemented | `_relay_code` |
| SMART children of a camera hub (one relay per method) | Implemented | `relay_spread`, `_async_spread`, `_misplaced` |
| Several children in one batch of the parent, with fallback | Implemented | `async_query_children`, `_async_children` |
| Camera paging (`childControl.start_index`) | Implemented | `_camera_page` |
| Multi-lens selectors (`chn_id`, `_chn` sections) | Implemented | `_variants`, `_normalise`, `lens_params` |
| Legacy IOT dialect | Not implemented | — |
| Classification of codes into classes of refusal | Implemented | `client/const.py`, `client/errors.py` (`refusal`) |
| Priority gate and turns of slow reads | Implemented | `TapoKasaGate` |
| Retries: a read repeated once at most, a write never repeated | Implemented | `_async_attempts`, `_async_renewed` |
| `-40109` (repeated request) sent again once after 1 s | Implemented | `TapoKasaRateError`, `_async_attempts` |
| `40108`, `-1301` as a failure of one request | Implemented | `FAILURE_CODES`, `TapoKasaChildFailureError` |
| Lockout seconds and minutes under `result`, `data`, `error_info` or `result.data` | Implemented | `client/transport.py` (`_details`, `_seconds_left`) |
| Lockout codes at the top of an answer of the device remembered as a suspension; at the top of a relay, the refusal of its methods | Implemented | `_guard`, `TapoKasaTransport.note_refusal` |
| No login after refused credentials, on the whole connection | Implemented | `TapoKasaTransport._async_logged_in`, `note_refusal` |
| Camera hub answers without a list: no child added or removed, present and empty list complete, `child_num` not used | Implemented | `TapoKasaProtocol._async_pages`, `TapoKasaDevice.async_read_children`, `_async_read_components` |
| Cameras a camera hub lists apart (`getGeneralDeviceList`), read as a slow read, held back after a failure and asked again, a code of `RETRYABLE_CODES` at the top of its batch sending it again on a new session rather than holding it back, and a read that keeps getting that code failing as a lost session, held back; not asked again before the next connection or another firmware reported by the identity of the hub once refused as a method or parameters the hub does not have before it answered the list | Implemented | `TapoKasaDevice._async_general_list`, `general_list`, `general_refused`, `collect_entries`, `answered_list` |
| Entries of the child list and of the list of cameras listed apart read one by one: a malformed identifier left out, an entry with a member of the wrong type skipped, logged once at warning level, the device out of reach after 3 such lists in a row when its state comes from its entry alone | Implemented | `_child_id`, `_usable`, `TapoKasaDevice._relist` |
| `-40211` on a device that does not offer SPAKE2+: remedy named | Implemented | `client/passthrough.py` (`_async_refusal`), `__init__.py` |
| Own texts for `-71102`, `-71112`, `-40214` | Not implemented: generic `method_refused` | `coordinator.py` (`_REFUSAL_KEYS`) |
| Hold-back and give-up of refused reads | Implemented | `TapoKasaDevice._record`, `_hold` |
| Local refusal of writes to offline children | Implemented | `TapoKasaDevice._async_send` |
| Motor busy: stop patrol and resend | Implemented | `_MOTOR_METHODS`, `STOP_PATROL` |
| Pacing after connection failures | Partially implemented: 0.25 s before the one repeat of a read | `CONNECTION_PAUSE` |
| Redaction in logs and diagnostics | Implemented | `client/http.py`, `diagnostics.py` |

## Unconfirmed points

- Whether any firmware checks `request_time_milis` or the form of
  `terminal_uuid`.
- The exact batch size limit of each SMART model, and whether camera batches
  have one.
- Whether cameras accept named methods outside a batch in general.
- The complete list of methods answered without `method` in a batch.
- The meaning of codes listed in vendor application tables but never seen on
  the local API, and the location (`error_code` or `err_code`) of the codes of
  hub answers in general.
- Whether a device that ignores `start_index` exists (the integration guards
  against it).
- How long a write to an offline hub child takes to be answered.
- Whether devices that close the connection after each request (P100,
  H200 on 1.7.5) need a pause between requests when every request opens a
  new connection.
- Whether a camera that refused a repeated request (`-40109`) takes the same
  request again after one second; the integration sends it again once after
  one second.
- Whether a camera hub that refuses `getGeneralDeviceList` as a method or
  parameters it does not have answers it later on the same firmware; the
  integration asks again only at the next connection or once a read of the
  identity of the hub reports another firmware.
- Which models answer `1200` to a batch, and whether cameras do.
- Whether every SMART hub takes several `control_child` relays, one per
  paired device, in one `multipleRequest` and answers them in order; the
  integration tries it and falls back to one request per paired device.
- Whether a camera hub relays a SMART `multipleRequest` to a sub-GHz device
  paired with it; the integration sends one relay per method.
- Whether every hub takes `get_trigger_logs` with `page_size` 10, and whether
  a page asked from an identifier holds the entry of that identifier.
- The meaning of `-40214` and `-71112`, and whether `-71102` always means
  that the Tapo app holds the media service.
- The cause of a `-40211` when Third-Party Compatibility was left unapplied
  (the off-and-on remedy clears it on a C121 on 1.9.4).
- The placement of `sec_left` under `result` on the older camera login.
- The account name each model accepts at the secure login (`admin`, or the
  e-mail address on a D235 1.2.2).
