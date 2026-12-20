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
| SMART | Tapo plugs, switches, bulbs, strips, hubs (H100, H110, KH100), hub children, chimes (D100C), robot vacuums, recent Kasa devices | KLAP, AES secure passthrough over HTTP, TPAP | snake_case (`get_device_info`) | `multipleRequest`, at most about 5 per batch | `control_child` | Implemented for chimes over KLAP; other SMART devices Not supported |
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
- Devices cap the size of a request and of its answer. The usual batch size
  is 5 methods. A KH100 on firmware 1.8.0 with 15 children took about 5.8 s
  to answer a batch.

Unconfirmed: the exact size limit (in bytes or in methods) of each model.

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
- Several children are never combined in one request.
- The inner request uses the dialect of the child, whatever the parent:
  SMART for sensors, switches, sockets of a strip (`subg.*`, `plug.*`,
  `kasa.switch.*` categories), camera dialect for `camera` children.
- A write to an offline child is answered only after a long delay. A child is
  offline when its entry in the child list has `status: "offline"` (SMART
  children) or `online: false` (camera children), or when it is no longer
  listed.

Integration: `_smart_relay`, `_async_relay` in `client/protocol.py`. The
relay request is stamped; the answer of the child is
`result.responseData`. No SMART hub or strip is supported yet, so this path
is exercised by tests only. Implemented.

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
- `get_trigger_logs` pages with `start_id` (0 = newest) and `sum` instead,
  newest first, with `page_size` optional; its list member is `logs`.

Integration: `_smart_page` (`params | {"start_index": n}`) and
`TapoKasaProtocol.async_list`; see [Lists](#lists). Implemented for direct
and relayed lists; `start_id` paging Not implemented.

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
  `result.response_data`: `-50021` means the hub does not support that child
  model; `-40210` or `40210` (positive) means the hub refused a request in
  the wrong format for that child.
- Errors may be named `err_code` instead of `error_code` in hub answers.

Integration (`_camera_relay`, `_first_response`, `_async_relay`):

- One `controlChild` per relay, inside an outer `multipleRequest` without
  envelope members; the methods for the child travel as a `multipleRequest`
  inside `request_data`, so their answers are matched by name. Implemented.
- The answer of the child is `result.response_data` of the first element.
  A non-zero outer code that tells a lost session or refused credentials
  fails the query (see [Classification](#classification-of-codes)); any other
  non-zero outer or element code becomes the outcome of every relayed method.
  An element without `response_data` (for example one with `err_code`)
  becomes `CODE_MISSING` (`-100000`) for every relayed method. Partially
  implemented: `err_code` is not read, so `-50021` and `40210` are reported
  as `-100000`.
- A hub lists its children with `getChildDeviceList` and their components
  with `getChildDeviceComponentList`, both `{"childControl":{"start_index":0}}`
  and paged (`child_device_list`, `child_component_list`). Child entries of
  category `camera` are kept; other categories (SMART sensors of an H200)
  are left out. Implemented for cameras; SMART children of a camera hub Not
  implemented.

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

Integration (`_code` in `client/protocol.py`): the code of an answer is its
integer `error_code`; an answer without one is a success when it holds
`result` (and always for a native request); anything else, a missing code
or a code that is not an integer, becomes `CODE_MISSING` (`-100000`).
`err_code` is not read. Implemented, `err_code` Not implemented.

## Classification of codes

The integration sorts codes into sets declared in `client/const.py`:

| Set | Codes | Meaning |
|---|---|---|
| `RETRYABLE_CODES` | `9999`, `1112`, `1002`, `-1001`, `-40401`, `-40413`, `-1`, `-40421`, `-40210` | A new session and another attempt can clear the failure. |
| `UNSUPPORTED_CODES` | `-1008`, `-1002`, `-1001`, `-40106`, `-40210` | What a device usually answers for a method or a parameter it does not have. |
| `SESSION_CODES` | `RETRYABLE_CODES` minus `UNSUPPORTED_CODES`: `9999`, `1112`, `1002`, `-40401`, `-40413`, `-1`, `-40421` | Codes that can only mean a lost session. |
| `AUTH_CODES` | `-1501`, `1111`, `1100`, `1003`, `-1005`, `-40412` | Credentials refused; another attempt would count towards a lockout. |
| `USERNAME_CODES` | `-40411`, `-60502` | Account name refused by a camera login. |
| `_NO_BATCH_CODES` (`client/protocol.py`) | `-1003`, `-100000` | At the top of a batch: the device could not read the batch at all. |

Where a code is read decides what it does (`_guard`, `_async_batch`,
`_async_attempt`, `_async_relay`, `_async_native`):

| Place | Code in | Effect |
|---|---|---|
| Top of a batch sent directly | `RETRYABLE_CODES` | `TapoKasaRetryableError`: session forgotten, pause 1 s, query attempted again. |
| Top of a batch sent directly | `AUTH_CODES` | `TapoKasaAuthError`: query fails, reauthentication. |
| Top of a batch sent directly | `_NO_BATCH_CODES` | SMART: batches given up (size 1) and `TapoKasaRetryableError`, so the next attempt sends each method alone. Camera: `TapoKasaDeviceError`, query fails. |
| Top of a batch sent directly | any other non-zero code | `TapoKasaDeviceError`: query fails. |
| Top of a single request sent directly, when the attempt sent no batch | `SESSION_CODES` / `AUTH_CODES` | As above (retryable / authentication). The narrower set keeps a method the device does not have from costing new sessions. |
| Top of a single request otherwise, and batch elements | any non-zero code | Outcome of that method only: `TapoKasaDeviceError(code, method)`. The query and the session go on. |
| Top of a relay (parent's code) | Camera relay: `RETRYABLE_CODES`; SMART relay: `SESSION_CODES`; both: `AUTH_CODES` | Query fails as for a direct request. |
| Top of a relay, other code; relay element; child's own code | any non-zero code | Outcome of every method of that relay. |
| Top of a native request sent directly | `SESSION_CODES` / `AUTH_CODES` | As for a direct request. |
| Top of a native request, other code | any non-zero code | `TapoKasaDeviceError` raised to the caller. |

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
translation key of the code when it has one, else `method_refused` with
placeholders `method` and `code`, else `request_refused` with `code`. A read
refused during a refresh is left out of the snapshot and held back (see
[Device layer reactions](#device-layer-reactions)).

### Session, transport and login

| Code | Meaning | Seen in | Reaction |
|---|---|---|---|
| `0` | Success | Everywhere | Result used. |
| `9999` | Session timed out | SMART devices, top of any answer | Retryable: new session, query again. |
| `1000` | No transport | SMART | Refused method. |
| `1001` | Command cancelled | SMART | Refused method. |
| `1002` | Transport not available | SMART | Retryable. |
| `1003` | Credentials unknown to the transport; also what TPAP-only firmware answers to the older handshakes and to `discover` without TPAP | SMART login, handshakes | Authentication failure, reauthentication. |
| `1100` | Handshake failed | SMART | Authentication failure. |
| `1111` | Login failed | SMART | Authentication failure. |
| `1112` | HTTP transport failed | SMART | Retryable. |
| `1200` | Multiple request failed | SMART, top of a batch | Refused method (at the top of a batch: the query fails). |
| `-1` | General failure; on cameras also a failed tag check (`"msg":"Check tapo tag failed"`) | Top of a camera answer | Retryable (`SESSION_CODES`). |
| `-1005` | AES decoding failed: the request was encrypted with keys of another account | Top | Authentication failure. |
| `-1501` | Login error, account not accepted | SMART login | Authentication failure. |
| `-2101` | TPAP attempt limit (logins locked; `error_info.lockedMinute`, `error_info.remainAttempts`); in feature answers, account error | TPAP login, `discover` | Refused method; the lock duration is not read. See [TPAP](tpap.md#lockout). |
| `-2201`, `-2202` | TPAP: cipher suites, passcode type not supported (in feature answers: statistics error, statistics not saved) | `pake_register` | Refused method. |
| `-2203` | TPAP: wrong credentials | `pake_share` (SMART) | Refused method. |
| `-2402` | TPAP session invalid | TPAP frame (SMART) | Refused method. |
| `-40209` | Invalid arguments; invalid login credentials; `discover` refused | Camera, login | Refused method. |
| `-40211` | Missing necessary parameters, answered to the first login request. Three causes: the request carried no `cnonce`; the account-wide Third-Party Compatibility option was not applied to this device; firmware that only accepts TPAP. Unconfirmed: the option is left unapplied when the device was offline while it was turned on, and turning it off and on while the device is online, then closing the Tapo app, cures it; a first login request before and after that remedy would confirm it. See [Camera HTTPS control channel](camera-channel.md#login-error-codes) | Camera login | `TapoKasaUnsupportedError(scheme="tpap")`, switch to TPAP. On a device that does not speak TPAP the configuration flow ends with `unsupported_device`, and at a refresh every such error schedules a reload of the entry (`async_handle_failure` in `coordinator.py`), each reload sending logins again: **Partially implemented**. |
| `-40401` | Session expired (invalid `stok`); during a login, an invitation to the plain-hash login or a refused proof | Camera, TPAP | Retryable on a session; see [Camera HTTPS control channel](camera-channel.md#login-error-codes) for logins. |
| `-40404` | Device blocked after failed logins; the seconds left are in `sec_left`, under `data` or `error_info` on some firmware and under `result` on others. Unconfirmed: during a lockout, `pake_register` of a C120 and a C121 on 1.9.4 answers `{"error_code": -40404, "result": {"sec_left": 166}}`, and the older camera login places `sec_left` under `result` too; a login attempt during a lockout on such firmware would confirm it | Camera login, TPAP | `TapoKasaLockoutError`, nothing sent until the end; `sec_left` is looked for in `error_info`, `data`, `result` and `result.data` (`client/transport.py`). |
| `-40405` … `-40409` | Factory state, out of limit, other error, system blocked, nonce expired | Camera login | Refused method. |
| `-40411`, `-60502` | Account name refused. `-60502` (unknown user name) comes inside `result.data.code` of an outer `-40401`. Unconfirmed: the secure login answers it whenever the name is not `admin` (the account e-mail address was refused by a C200 on 1.3.17, an H200 and an H500), while a D235 on 1.2.2 accepted the e-mail address and refused `admin` | Camera login | Authentication failure; the integration always logs in as `admin`. |
| `-40412` | HomeKit login failed | Login | Authentication failure. |
| `-40413` | Invalid nonce; also the challenge of the secure camera login | Camera | Retryable on a session; challenge during a login. |
| `-40414` | Login needs the local password | Camera login | Refused method. |
| `-40418` | TPAP authentication failed | `pake_share` | Proof refused (next passcode form, then authentication failure). |
| `-40420` | TPAP tag signature check failed | TPAP frame | Retryable. |
| `-40421` | TPAP session token invalid | TPAP frame, top | Retryable. |
| `-60506` | Old password of the local account | Camera login | Refused method. |
| `-80101` | Encryption not supported | Camera | Refused method. |
| `-90000`, `-90001` | No password set on the device | Camera login | Refused method. |

### Request format and methods

| Code | Meaning | Seen in | Reaction |
|---|---|---|---|
| `-1001` | Unspecific error; often a method the device does not have | Element, top | Refused method; retryable only at the top of a batch. |
| `-1002` | Unknown method | Element | Refused method. |
| `-1003` | JSON decoding failed; at the top of a batch, the device cannot take batches (P100) | Top of a batch | SMART: batches given up, query again; camera: query fails. |
| `-1004` | JSON encoding failed | SMART | Refused method. |
| `-1006` | Wrong request length | SMART | Refused method. |
| `-1007` | Cloud failure | SMART | Refused method. |
| `-1008` | Wrong parameters | Element | Refused method. |
| `-1010` | Invalid public key | AES handshake | See [Transports](transports.md). |
| `-1101` | Session parameter error | SMART | Refused method. |
| `-40101` | Parameter to set does not exist (cameras); system error (SMART) | Element | Refused method. |
| `-40105` | Method does not exist | Camera element | Refused method. |
| `-40106` | Method not supported | Camera element | Refused method. |
| `-40109` | The same request was received twice within one second | Camera, camera hub | Refused method. Not handled specifically (`CODE_REPEATED_REQUEST` is declared but unused). |
| `40108` | Device-side timeout (positive code) | Camera | Refused method (`CODE_DEVICE_TIMEOUT` declared but unused). |
| `-40210`, `40210` | Protocol format error: unknown module or section, or a request in the wrong dialect for a hub child | Camera element, top, hub relay | Element: refused method. Top of a batch: retryable. |
| `-50021` | Relay refused: child model not supported by the hub | Camera hub relay (`err_code`) | Read as `-100000` for every relayed method. |
| `-100000` | Client-side: no integer code in an answer that has no `result` | Integration only | Refused method; at the top of a SMART batch, batches given up. |
| `-100001` | Client-side: method left unanswered, or a native `get` without its module | Integration only | Refused method. |

### Features of SMART devices

| Code | Meaning | Reaction |
|---|---|---|
| `-1201` | Quick setup error | Refused method. |
| `-1301` | Device error (also a child that fails behind a hub) | Refused method. |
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
| `-52405`, `-52407`, `-52419` | Too many requests, clients, HTTPS clients | Media |
| `-52411` | Talk already in use | Media |
| `-52417`, `-52435` | Video on demand session occupied, full | Media |
| `-52423` | Audio parameters invalid | Media |
| `72102` | Quick response does not exist | `method_refused` |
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
- Cameras refuse the same request received twice within one second
  (`-40109`).
- Large batches can take seconds: about 5.8 s for a KH100 with 15 children.
- Some plugs (P100) close the connection after each request.
- A write to an offline hub child is answered only after a long delay.

Integration:

| Item | Value | Where |
|---|---|---|
| Time limit of one HTTP exchange (connection, TLS, request, complete answer) | 10 s (`DEFAULT_TIMEOUT`) | `client/http.py` (`async_post`) |
| Attempts of one query | 1 + `DEFAULT_RETRIES` (3) = 4 | `TapoKasaProtocol._async_run` |
| Pause after a timeout or a retryable failure | 1 s (`RETRY_PAUSE`), none after the last attempt | `_async_run` |
| Pause after a broken connection | None: attempted again at once on the same session | `_async_run` |
| Queries at a time per device | One: `TapoKasaProtocol._lock` is held for the whole query, attempts and pauses included; the children of a hub share the protocol object of the hub | `client/protocol.py` |
| Exchanges at a time per transport | One: `TapoKasaTransport._lock` | `client/transport.py` |
| Refresh interval | 30 s (`UPDATE_INTERVAL`), 600 s for battery-powered devices (`BATTERY_UPDATE_INTERVAL`) | `const.py`, `coordinator.py` |
| Pacing between requests | None | — |
| Overall limit of a query | None; worst case about 4 × (requests of an attempt × 10 s) + 3 s | — |

The config flow connects with `retries=0`, so a login is presented once
(`_async_login` in `config_flow.py`).

## How the integration builds requests

### Requests and reads

- `TapoKasaRequest(method, params)` (`client/models.py`) is one method with
  its parameters.
- `TapoKasaQuery` (`client/models.py`) is one read of the catalogue:
  `key` (name under which its result is stored in a snapshot), `method`,
  `params`, `component` (component the device must have negotiated, `None`
  to send it anyway), `kinds` (device kinds it applies to, `None` for all),
  `children` (sent to cameras behind a hub), `root` (sent to devices reached
  directly). The catalogue (`client/catalog.py`) declares every read once:
  `CAMERA_QUERIES` for cameras, doorbells and camera hubs, `CHIME_QUERIES`
  for chimes. Several reads may share a wire method and differ by their
  parameters.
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
| `async_query(requests, child_id=None, retries=3)` | Runs several methods as one query. | One outcome per request, in order: the result object (empty for a success without data) or a `TapoKasaDeviceError` for a refused method. Only a failure of the whole query is raised. |
| `async_call(method, params, child_id=None, retries=3)` | One method. | Its result; a refusal is raised. |
| `async_native(verb, payload, child_id=None, retries=3)` | One native camera request. | The answer without `error_code`; a refusal is raised. |
| `async_list(method, params, key, child_id=None)` | A paged list. | The elements read. |

With `child_id` the methods are relayed by the parent to that child.

### Batching

`_batches` spreads the methods of a query over batches (`_RULES`):

| Rule | Camera dialect | SMART dialect |
|---|---|---|
| Methods per batch (`batch_size`) | No limit | 5 |
| A query of one method travels in a batch (`batch_single`) | Yes | No: sent alone |
| Batches given up for a device that cannot take them (`batch_fallback`) | No | Yes (size set to 1) |
| Relay builder | `_camera_relay` (`controlChild`) | `_smart_relay` (`control_child`) |
| Relay stamped with `request_time_milis` and `terminal_uuid` | No | Yes |
| Part of the parent's answer that speaks for the relay | First element of the batch (`_first_response`) | The answer itself (`_same`) |
| Member holding the child's answer | `response_data` | `responseData` |
| Page parameters | `start_index` inside the first module (`_camera_page`) | `start_index` next to the parameters (`_smart_page`) |

- A method goes to the first batch that has room and does not already hold
  the same method name, so that every answer is matched by name, whatever
  order the device answers in. Methods with the same name and different
  parameters (chime ringtones per doorbell, reads sharing a wire method) go
  to different batches.
- `connectAp`, `getConnectStatus` and `scanApList` (`_UNBATCHED`) never go in
  a batch.
- No batch is built when the batch size is 1 or when a SMART query holds a
  single method.

### Sending a batch

`_async_batch`:

1. Builds `{"method":"multipleRequest","params":{"requests":[…]}}` with
   `_named` elements (`params` omitted when empty), stamped when sent
   directly, relayed when a child is named.
2. A timeout of a batch sent directly gives up batches (SMART only; the
   size stays 1 for the life of the protocol object once a later attempt
   succeeds) and is raised, so the query is attempted again.
3. The top-level code of a direct batch is classified (see
   [Classification of codes](#classification-of-codes)).
4. Each element of `result.responses` that names a method of the batch gives
   that method its outcome: its `result` (an empty object when absent) or
   `TapoKasaDeviceError(code, method)`. Elements naming no method of the
   batch are ignored.
5. When no element matched and the (relayed) batch answer carries a code,
   every method of the batch gets that code.

### Methods left unanswered

`_async_attempt` sends alone, after the batches, every method that got no
outcome: the `_UNBATCHED` methods, the methods a device dropped from its
answer, and every method when no batch was built. Such a single request is
`{"method":m,"request_time_milis":…,"terminal_uuid":"…","params":p}` sent
directly (`params` left out when empty), or a relay of
`{"method":m,"params":p}` (with `params: null` when none). Its top-level code
is its outcome; when the attempt sent no batch at all, a code of
`SESSION_CODES` or `AUTH_CODES` fails the query instead, since nothing else
would renew the session of a device that takes methods one by one.
Implemented.

### Relays

`_async_relay` builds the relay of the dialect around the request for the
child and sends it through the parent's transport. The parent's top-level
code is guarded (a lost session or refused credentials fail the query); any
other failure of the relay, or a child answer missing (`CODE_MISSING`), is
returned as the answer `{"error_code": code}`, which the caller reads as the
refusal of every relayed method. Implemented.

### Lists

`_async_pages` reads a paged list as one query (each page is an attempt of
one method, batched on cameras):

- Pages are asked from `start_index` 0, then from the number of elements
  read so far.
- The list ends when a page is empty, when the answer has no integer `sum`,
  when the elements read reach `sum`, or when a page starts elsewhere than
  asked (a device that ignores the index; the page is not used).
- At most 50 pages (`_MAX_PAGES`) are read; the list is then returned as far
  as it got, with the debug record "List of %s left incomplete by the
  device".
- A refused page ends the read with that refusal.

`_async_whole_list` (`client/device.py`) re-reads a list page by page only
when the first page, read inside the refresh batch, holds fewer elements than
its `sum`. The children of a hub are read this way at connection and at every
refresh (`CHILD_DEVICES`, `CHILD_COMPONENTS`). Implemented.

Partially implemented: a short page with the full `sum` is followed by the
next pages, but a list left incomplete (empty page, index mismatch, page cap)
is used as it is and nothing marks it incomplete. The children it does not
name are marked unreachable (`TapoKasaDevice.async_refresh`), and since the
set of cameras it names differs from the cameras known at connection, the
coordinator reloads the entry as for a hub whose paired cameras changed
(`TapoKasaCoordinator._async_update_data`, `catalog.child_ids`, info record
"Reloading %s because its paired cameras changed"). A refused or missing list
read, on the other hand, never counts as an empty list: the children keep
their last reachability and nothing is reloaded.

### Retries

`_async_run` runs one query under the protocol lock:

| Failure of an attempt | Session | Pause | Next |
|---|---|---|---|
| `TapoKasaTimeoutError`, `TapoKasaRetryableError` | Forgotten (`transport.reset()`) | 1 s | Attempt again; after the last attempt, raise. |
| `TapoKasaConnectionError` (other than a timeout) | Kept | None | Attempt again at once; after the last attempt, raise. |
| Any other `TapoKasaError` (authentication, lockout, device refusal of a batch, unusable answer, unsupported scheme) | Forgotten | — | Raise at once. |

A query that fails restores the batch size it started with: its failure says
nothing about batches. Implemented.

## Device layer reactions

`TapoKasaDevice` (`client/device.py`):

- **Refresh.** One query holds every read that applies and is not held
  back. A refused read is left out of the snapshot and held back for
  30 s × the number of consecutive refusals (`_BACKOFF`), and given up for
  the life of the device object after 10 consecutive refusals
  (`_MAX_FAILURES`, debug record "Read of %s given up after %s refusals").
  An answer clears the count. The identity read (`DEVICE_INFO`,
  `CHIME_INFO`) is required: its refusal fails the refresh. Implemented.
- **Connection.** `async_connect` negotiates in one query: identity,
  components, lenses and child lists (cameras) or identity and paired
  doorbells (chimes); the identity and component reads (`_REQUIRED`) must be
  answered. A hub's children are built once from the lists read then (with
  further pages when needed) and stay the same objects until the entry is
  reloaded. Implemented.
- **Children of a hub.** A write (a method or native verb that does not
  start with `get`) to a child the hub reports offline
  (`online` is `false`, or the child is no longer listed) raises
  `TapoKasaChildOfflineError` without any traffic (translation key
  `child_offline`). Reads are still sent. Implemented.
- **Motor busy.** A move (`motorMove`, `motorMoveToPreset`, `relativeMove`,
  `cruiseMove`, `manualCalibrate`, or a native `do` on module `motor`)
  refused with `-64303` is sent again once after `cruiseStop`
  (`{"motor":{"cruise_stop":{}}}`, `STOP_PATROL`). Implemented.
- **Coordinator.** A failed refresh raises `UpdateFailed` with the translation
  of the failure (`retry_after` set for a lockout); refused credentials raise
  `ConfigEntryAuthFailed`; an unsupported scheme schedules a reload of the
  entry. Entity actions raise `HomeAssistantError` with the same
  translations and start a reauthentication on refused credentials
  (`async_execute` in `entity.py`). Implemented.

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
| SMART batch fallback on timeout, `-1003`, missing code | Implemented (permanent for the protocol object) | `_unbatch` |
| SMART relay `control_child` | Implemented (no SMART parent supported yet) | `_smart_relay`, `_async_relay` |
| SMART paging (`start_index`) | Implemented | `_smart_page`, `_async_pages` |
| Paging by `start_id` (`get_trigger_logs`) | Not implemented | — |
| Camera named methods in `multipleRequest` | Implemented | `_RULES[TapoKasaDialect.CAMERA]` |
| Camera native `get`/`set`/`do` | Implemented | `async_native`, `_async_native` |
| Camera relay `controlChild` with a nested batch | Implemented | `_camera_relay`, `_first_response` |
| `err_code` of refused relays (`-50021`, `40210`) | Not implemented | Reported as `-100000`. |
| SMART children of a camera hub | Not implemented | Only `camera` children are kept. |
| Camera paging (`childControl.start_index`) | Implemented | `_camera_page` |
| Multi-lens selectors (`chn_id`, `_chn` sections) | Implemented | `_variants`, `_normalise`, `lens_params` |
| Legacy IOT dialect | Not implemented | — |
| Classification of codes, retries, pauses, lock | Implemented | `client/const.py`, `_guard`, `_async_run` |
| `-40109` (repeated request), `40108` (device timeout) specific handling | Not implemented | Constants declared, unused. |
| Lockout seconds under `result`, `data`, `error_info` or `result.data` | Implemented | `client/transport.py` (`_details`) |
| `-40211` on a device that does not speak TPAP: remedy shown, at most one reload | Not implemented: switch to TPAP, `unsupported_device` in the configuration flow, a reload at each refresh that meets it | `client/passthrough.py` (`_verdict`), `coordinator.py` (`async_handle_failure`) |
| Own texts for `-71102`, `-71112`, `-40214` | Not implemented: generic `method_refused` | `coordinator.py` (`_REFUSAL_KEYS`) |
| Hold-back of refused reads | Implemented | `TapoKasaDevice._record` |
| Local refusal of writes to offline children | Implemented | `TapoKasaDevice._async_send` |
| Motor busy: stop patrol and resend | Implemented | `_MOTOR_METHODS`, `STOP_PATROL` |
| Re-arming batches after a fallback | Not implemented | — |
| Pacing after connection failures | Not implemented | — |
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
- Whether devices that close the connection after each request (P100) need
  a pause between requests, and how long.
- Whether a camera that refused a repeated request (`-40109`) takes the same
  request again after one second, which a client would need to retry it.
- The meaning of `-40214` and `-71112`, and whether `-71102` always means
  that the Tapo app holds the media service.
- The cause of a `-40211` when Third-Party Compatibility was left unapplied,
  and the remedy that clears it.
- The placement of `sec_left` under `result` on the older camera login and
  on `pake_register` of C120 and C121 firmware 1.9.4.
- The account name each model accepts at the secure login (`admin`, or the
  e-mail address on a D235 1.2.2).
