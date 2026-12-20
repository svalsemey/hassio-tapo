# IR hubs

This document describes the Tapo infrared hub, the H110, and the IR remote
profiles it stores: how remotes and their keys are stored, listed, learned,
edited and replayed, how air conditioners are driven by state, how the hub
is identified and logged into, the entities a Home Assistant implementation
would expose, and what the integration does with it today. The H110 is also
a sub-GHz sensor hub with a siren, like the H100: that side is described in
[hubs.md](hubs.md), and its sensors and buttons in
[hub-children.md](hub-children.md).

**Status: Not supported.** Version 0.0.1 of the integration refuses the H110
(see [What the integration does today](#what-the-integration-does-today)).

**How much is known.** The knowledge of the H110 is thin: no answer set of
an H110 or of one of its remotes has been captured, so there is no observed
`component_nego` or `get_device_info` answer, and no observed value of most
members. What follows comes from descriptions of the requests that drive the
IR functions, which agree with each other on method names, parameters and
member names. The value ranges, the components and every point that still
needs a hub are marked "Unconfirmed:" and gathered in
[Unconfirmed points](#unconfirmed-points).

## Contents

- [Models](#models)
- [What an IR hub does](#what-an-ir-hub-does)
- [Identification and login](#identification-and-login)
- [How remotes are stored](#how-remotes-are-stored)
- [Listing the remotes](#listing-the-remotes)
- [Reading a remote](#reading-a-remote)
- [Keys](#keys)
- [IR codes](#ir-codes)
- [Sending a key](#sending-a-key)
- [Air conditioners](#air-conditioners)
- [Learning a code](#learning-a-code)
- [Creating, renaming and deleting remotes](#creating-renaming-and-deleting-remotes)
- [Adding, editing and deleting keys](#adding-editing-and-deleting-keys)
- [Summary of the requests](#summary-of-the-requests)
- [Behaviours and limits](#behaviours-and-limits)
- [Sensor hub and siren](#sensor-hub-and-siren)
- [Entities a Home Assistant implementation would expose](#entities-a-home-assistant-implementation-would-expose)
- [What the integration does today](#what-the-integration-does-today)
- [What an implementation needs](#what-an-implementation-needs)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Models

| Model | Family (`device_type`) | Dialect | Transport | Firmware known | Children | Status |
|---|---|---|---|---|---|---|
| H110 | `SMART.TAPOHUB` | smart, with camel-case IR methods | KLAP version 2 on HTTP port 80; TPAP on firmware 1.5.4 | 1.5.4 (TPAP) | IR remotes (`SMART.TAPOREMOTE`), and the sub-GHz children of [hub-children.md](hub-children.md) | Not supported |

- The H110 shares its family `SMART.TAPOHUB` with the H100 sensor hub and
  with the H200 and H500 camera hubs. Only the model (`H110`) tells it
  apart; see [hubs.md](hubs.md) for how the smart and camera hubs differ.
- A variant named H110C appears once, with no protocol fact. Unconfirmed:
  whether it exists and behaves as the H110.
- No other Tapo or Kasa product with an infrared blaster is known.

## What an IR hub does

The H110 sends infrared codes to appliances (television, audio and video
equipment, lights, fans, air conditioners) from remote profiles kept in the
hub. In the Tapo app, a user:

- adds a remote for an appliance from the vendor's code database, by type
  and brand, or creates a custom remote;
- learns keys by pointing the original remote at the hub and pressing them;
- presses the keys of a remote in the app, or uses them in automations;
- drives an air conditioner by state (power, mode, temperature, fan,
  swing) instead of by key.

Infrared is one-way: the hub never knows the state of an appliance. What the
app shows as the state of an air conditioner is the last state the hub sent.

## Identification and login

- **Discovery.** The H110 answers the UDP discovery of the smart dialect
  (see [protocols/discovery.md](../protocols/discovery.md)) with
  `device_type` `SMART.TAPOHUB` and a `device_model` starting with `H110`.
  Unconfirmed: the region suffix and the exact members of its answer.
- **KLAP.** Most firmware speaks KLAP version 2 on HTTP port 80, as the H100
  does (see [protocols/transports.md](../protocols/transports.md)). Some EU
  firmware is not identified correctly from its discovery answer, while
  forcing KLAP version 2 on port 80 works. Unconfirmed: what that firmware
  announces.
- **TPAP.** Firmware 1.5.4 moved to TPAP: its login answers with
  `extra_crypt` of type `password_shadow` and `passwd_id` 4, which means
  that the SPAKE2+ secret is built from the password unchanged (see
  [protocols/tpap.md](../protocols/tpap.md)).
- **Credentials.** The Tapo account e-mail and password, as for every smart
  device. One H110 has been reported to refuse both the account and the
  factory credentials on KLAP while answering the first KLAP exchange; the
  explanation offered is that the hub kept a password of its own, set at
  pairing. Unconfirmed: whether
  this depends on the "Third-Party Compatibility" setting of the Tapo app or
  on the app version used for pairing; other H110 units are driven locally
  with the account credentials.
- **DHCP.** Unconfirmed: the host name of the H110.

## How remotes are stored

Each remote profile is a **child device of the hub**, listed among the
sub-GHz children and reached through the child relay of the smart dialect
(see [protocols/requests.md](../protocols/requests.md)). A remote is told
apart by its type and category, never by its model:

| Member | Type | Value | Meaning |
|---|---|---|---|
| `type` | string | `SMART.TAPOREMOTE` | family of every remote |
| `category` | string | `ir.remote` | category of every remote |
| `model` | string | `TV`, `AV`, `Light`, `AC`, `Custom`, and other appliance kinds | kind of appliance, not a Tapo model |
| `device_id` | string | | identifier of the remote, used in the relay |
| `nickname` | string, base64 of UTF-8 | | name given in the app |
| `avatar` | string | | icon chosen in the app |
| `fw_ver`, `hw_id`, `hw_ver` | string | empty | a remote has no firmware |
| `remote_id` | integer | `0` for a generic remote | identifier of the profile in the vendor's code database (Unconfirmed) |
| `remote_type` | integer | `1` for a custom remote | kind of profile (Unconfirmed: other values) |
| `key_sum` | integer | | number of keys |
| `customize_key_sum` | integer | | number of learned keys |
| `downloaded_key_sum` | integer | | number of keys from the code database |
| `key_list[]` | list of objects | | keys, see [Keys](#keys) |
| `ac_status` | string | | air conditioners only, see [Air conditioners](#air-conditioners) |

A remote has no battery, no signal strength and no `status`: none of the
members of the sub-GHz children about radio and battery apply.

## Listing the remotes

The remotes come with the other children in the paged child list of the
hub:

- request `{"method":"get_child_device_list","params":{"start_index":<n>}}`
  to the hub, repeated with `start_index` equal to the number of items
  already read until that number reaches `sum`;
- keep the items whose `category` is `ir.remote` (or whose `type` is
  `SMART.TAPOREMOTE`);
- stop on a repeated `device_id` or on an empty page, so that a hub that
  answers an inconsistent `sum` cannot keep the client looping.

The paging rules are those of [hubs.md](hubs.md#child-list). Unconfirmed:
whether `get_child_device_list` already carries `key_list` for each remote,
or only the identity members; reading each remote gives the keys in any
case.

Once remotes are programmed, the H110 is reported to list an internal child
whose `device_id` derives from the hub's own identifier, besides the
remotes and the sensors. Unconfirmed: its type, category and members. A
client must skip children of an unknown type or category instead of
failing.

## Reading a remote

Through the child relay of the hub:

```json
{
  "method": "control_child",
  "params": {
    "device_id": "<remote device_id>",
    "requestData": {"method": "get_device_info"}
  }
}
```

The answer is under `result.responseData.result`, with the members of
[How remotes are stored](#how-remotes-are-stored). The camel-case
`getDeviceInfo` is answered as well, and so is the same request wrapped in
an inner `multipleRequest`
(`"requestData": {"method": "multipleRequest", "params": {"requests": [{"method": "getDeviceInfo"}]}}`,
answer under `result.responseData.result.responses[0]`). Unconfirmed:
whether both names are accepted on every firmware.

## Keys

Each item of `key_list[]`:

| Member | Type | Meaning |
|---|---|---|
| `name` | string | identifier of the key, used to send it. Keys from the code database have a function name; learned keys have a short random-looking token, for example 7 characters |
| `id` | integer | `-1` for a learned key; otherwise the identifier of the key in the code database |
| `display_name` | string, base64 | label shown on the key: at most 4 bytes once decoded, padded with NUL bytes |
| `pwm` | integer, kHz | carrier frequency of the code, greater than 0 |
| `icon` | integer or string | icon of the key in the app (Unconfirmed: type) |
| `order` | integer | position of the key in the app |
| `type` | integer | kind of key (Unconfirmed: values) |

- `display_name` decodes to a short label (`ON`, `VOL+`, `1`...), which may
  contain control bytes besides the padding; a client strips them and falls
  back to a generic label ("Button 3") when nothing readable is left.
- Keys of the code database usually carry no waveform: only their `name`
  and `pwm`. They are sent by name like learned keys; their code cannot be
  read or edited.

## IR codes

A learned code is the pair `{"pwm": <carrier in kHz>, "pulse": "<text>"}`.
`pulse` is usually a sequence of durations (Unconfirmed: microseconds,
alternating mark and space) separated by commas, semicolons or spaces, and
sometimes an opaque encoding. It is at most 2 000 000 characters long.

## Sending a key

To the remote, through the relay, with an inner batch:

```json
{
  "method": "control_child",
  "params": {
    "device_id": "<remote device_id>",
    "requestData": {
      "method": "multipleRequest",
      "params": {"requests": [{"method": "sendIrCmdById", "params": {"name": "<key name>"}}]}
    }
  }
}
```

- The parameter is the key **name** (`key_list[].name`), not its `id`,
  despite the method name.
- The answer is a success code under
  `result.responseData.result.responses[0].error_code`. It means that the
  hub emitted the code, not that the appliance received it.
- A send must not be retried automatically: a retry after a lost answer
  emits the code twice, which toggles a power key back.
- Scenes and presets created in the app (sequences of keys, or air
  conditioner presets) cannot be sent as keys. Unconfirmed: whether they
  can be sent at all; a capture of the app running one would confirm it.

## Air conditioners

A remote with `model` `AC` is also driven by state:

```json
{"method": "sendIrCmdByStatus",
 "params": {"power": true, "on": true, "mode": 0, "temp": 24, "wind_speed": 0, "wind_direct": 0}}
```

sent to the remote through the relay, in an inner batch as for
`sendIrCmdById`.

| Member | Type | Values |
|---|---|---|
| `power` | boolean | appliance on or off |
| `on` | boolean | same meaning as `power` (Unconfirmed: why both are sent) |
| `mode` | integer | `0` cool, `1` heat, `3` fan only, `4` dry; an automatic mode exists for some appliance profiles (Unconfirmed: its value, probably `2`) |
| `temp` | integer, °C | 16 to 30, step 1 |
| `wind_speed` | integer | `0` auto, `1` low, `3` high (Unconfirmed: `2` medium) |
| `wind_direct` | integer | `0` automatic swing, `1` fixed |
| `pressed_fid` | optional | names the function of the remote being changed, as the app sends it (Unconfirmed: values and whether the hub needs it) |

The state the hub last sent is in the `ac_status` member of the remote, a
text of the form `P<power>_M<mode>_T<temp>_S<speed>_D<direction>`, for
example `P1_M0_T24_S0_D0`. When `ac_status` is absent, the members `on`,
`ac_mode`, `current_temp`, `wind_speed` and `wind_direct` of the remote give
the same state. A client sends a state only when it knows all five values:
it starts from the stored state and changes one value. `current_temp` is
the temperature last sent (Unconfirmed), not a measured room temperature.

## Learning a code

Learning is a function of the hub, not of a remote: the three requests go
to the hub itself, without relay, and take no parameters.

1. `startIrReceiveMode`: the hub waits for an infrared code.
2. `getIrReceiveStatus`, polled about every 0.5 s: `recv_status` `0` with
   `pulse` (and `pwm`) present means that a code was captured; `-2` means
   that the signal was not a valid code; any other value means still
   waiting.
3. `stopIrReceiveMode`: ends the waiting, after a capture or after a time
   limit chosen by the client (5 to 120 s is reasonable, 30 s by default).

The captured `{pwm, pulse}` is then stored in a remote with `setKeyInfo`
(see below). Unconfirmed: how long the hub waits by itself without
`stopIrReceiveMode`.

## Creating, renaming and deleting remotes

| Operation | Target | Request |
|---|---|---|
| Create a custom remote | hub | `addIrRemoteDevice` with `{"device_type":"SMART.TAPOREMOTE","nickname":"<base64 name>","avatar":"<icon>","category":"ir.remote","model":"Custom","key_sum":0,"brand":null,"key_list":[],"copy_device_id":null,"hexData":null,"remote_type":1,"remote_id":null,"frequency":<value>}` |
| Rename a remote | remote, through the relay | `setDeviceInfo` (camel case) with `{"nickname":"<base64 name>"}` |
| Delete a remote | remote, through the relay | `deleteRemote`, no parameters |

- The answer of `addIrRemoteDevice` may carry the `device_id` of the new
  remote. When it does not, a client finds the new remote by comparing the
  child list before and after, for example by giving it a temporary unique
  nickname.
- `copy_device_id` names a remote to copy, and `brand`, `remote_id` and
  `hexData` select a profile of the code database. Unconfirmed: their values
  for remotes of the code database, and the meaning and unit of `frequency`.

## Adding, editing and deleting keys

`setKeyInfo`, sent to the remote through the relay:

```json
{"method": "setKeyInfo",
 "params": {
   "delete_key_list": [],
   "edit_key_list": [
     {"name": "<key name>", "id": -1, "icon": "<icon>", "order": 3, "type": 0,
      "display_name": "<base64 label>", "pwm": 38, "pulse": "<durations>"}
   ]}}
```

- To add or change a key, put it in `edit_key_list`; to delete one, put
  `{"name": "<key name>"}` in `delete_key_list` and leave `edit_key_list`
  empty.
- The hub may replace the `name` a client gives to a new key with a name of
  its own: a client reads the remote back to learn it.
- Unconfirmed: the values of `type` and `icon` the app uses.

## Summary of the requests

| Operation | Target | Method | Relay | Inner batch |
|---|---|---|---|---|
| List remotes | hub | `get_child_device_list` `{start_index}` | no | no |
| Read a remote | remote | `get_device_info` or `getDeviceInfo` | `control_child` | optional |
| Send a key | remote | `sendIrCmdById` `{name}` | `control_child` | yes |
| Send an air conditioner state | remote | `sendIrCmdByStatus` | `control_child` | yes |
| Start learning | hub | `startIrReceiveMode` | no | no |
| Poll learning | hub | `getIrReceiveStatus` | no | no |
| Stop learning | hub | `stopIrReceiveMode` | no | no |
| Create a remote | hub | `addIrRemoteDevice` | no | no |
| Rename a remote | remote | `setDeviceInfo` `{nickname}` | `control_child` | Unconfirmed |
| Edit or delete keys | remote | `setKeyInfo` | `control_child` | Unconfirmed |
| Delete a remote | remote | `deleteRemote` | `control_child` | Unconfirmed |

The relay is `{"method":"control_child","params":{"device_id":...,"requestData":...}}`
and its answer is under `result.responseData`; with an inner batch, the
child's answer is `result.responseData.result.responses[0]`, whose
`error_code` must be checked as well. The general error codes are those of
[protocols/requests.md](../protocols/requests.md).

## Behaviours and limits

- Infrared is one-way: no state of an appliance can be read. A climate or
  media entity built on a remote shows an assumed state.
- Sends and changes must not be retried automatically; reads may be.
- Changes (create, rename, edit keys, delete) are best made one at a time
  per hub and checked by reading the remote back; a creation that cannot be
  confirmed is undone with `deleteRemote`.
- Unconfirmed: the number of remotes and keys a hub keeps, and the
  shortest time between two sends; the default of 0.4 s between repeats of
  the Home Assistant `remote` platform is a reasonable start.

## Sensor hub and siren

The H110 also relays for the sub-GHz sensors, buttons and switches of
[hub-children.md](hub-children.md), with the same child list, relay, trigger
logs and siren (`play_alarm`, `stop_alarm`, `get_support_alarm_type_list`)
as the H100; see [hubs.md](hubs.md). Two differences are known:

- the child list mixes sub-GHz children and IR remotes, so a client must
  dispatch on `type` and `category` before reading child members;
- on the H110, the rotation records of an S200D dimmer appear in
  `get_trigger_logs` only after the turn ends, as a batch of steps (see
  [hub-children.md](hub-children.md)).

Unconfirmed: the components the H110 announces (in particular the component
that stands for the IR functions); a `component_nego` answer would confirm
them.

## Entities a Home Assistant implementation would expose

None of these entities exists in version 0.0.1: the integration has no
`remote` or `climate` platform. The translation keys are proposals. Each
remote is a device of its own, attached to the hub with `via_device`.

| Device | Platform | Proposed translation key | Source | Notes |
|---|---|---|---|---|
| each remote | `remote` | none (main entity) | `key_list[]` | `send_command` with key names or labels, `num_repeats`, `delay_secs`; `learn_command` runs the learning requests and stores the key with `setKeyInfo`; `delete_command` removes keys; `turn_on` and `turn_off` send the power key when one exists, with an assumed state |
| each remote | `button` (one per key) | name from the key label | `sendIrCmdById` | the label comes from the device (`display_name`), so the entity name is taken from it, with a generic fallback |
| `AC` remotes | `climate` | `air_conditioner` | `sendIrCmdByStatus`, `ac_status` | HVAC modes off, cool, heat, fan only, dry; target temperature 16 to 30 °C, step 1; fan modes auto, low, high; swing modes auto and fixed; no current temperature; assumed state |
| hub | the entities of [hubs.md](hubs.md) | | | siren, sensors of the sub-GHz children |

## What the integration does today

- **H110 announcing KLAP.** `_identify` in
  `custom_components/tapo_kasa/client/probe.py` accepts a `SMART.*` family
  that announces KLAP over HTTP. `_async_identify` in
  `custom_components/tapo_kasa/config_flow.py` then calls `device_kind` of
  `client/device.py`, which raises `TapoKasaUnsupportedError` for any family
  of the smart dialect that does not contain `CHIME`: the flow stops with
  `unsupported_device` ("The device or its login scheme is not supported")
  before any account is asked for.
- **H110 announcing TPAP** (firmware 1.5.4). `_identify` refuses it: outside
  the camera dialect only KLAP is accepted. `client/tpap.py` speaks TPAP for
  cameras only.
- **No discovery answer.** `async_probe` falls back to the camera login on
  HTTPS port 443, then to the first KLAP exchange on port 80, which the
  H110 answers. The flow then asks for the account, logs in, reads
  `get_device_info` and `get_pair_list` (the queries `CHIME_INFO` and
  `CHIME_PAIRS` of `client/catalog.py`), and `device_kind` refuses the
  family: the flow ends with `unsupported_device` after one successful
  login.
- **DHCP.** The hub matchers of `custom_components/tapo_kasa/manifest.json`
  are `h[2-9][0-9][0-9]*_*` (camera hubs H200 and H500): host names starting
  with `h1` are never matched.
- **Children.** The child handling of `client/device.py` keeps only the
  children of category `camera` (`_CAMERA_CATEGORY`), for camera hubs; no
  code reads `ir.remote` children. The smart relay of
  `client/protocol.py` (`_smart_relay`, `control_child` with `requestData`,
  stamped with `request_time_milis` and `terminal_uuid`) exists but is used
  for no H110 request.

Every feature of this document is **Not implemented**.

## What an implementation needs

1. **Kind.** Accept the H110 (model `H110` in the family `SMART.TAPOHUB`)
   in `device_kind`, as a sensor hub with IR functions, and extend
   `client/tpap.py` to the smart dialect for firmware 1.5.4 (`passwd_id`
   4).
2. **Discovery.** Add a DHCP matcher for the H110 once its host name is
   known.
3. **Children.** Read the paged child list, dispatch on `type` and
   `category`, and skip unknown children.
4. **Remotes.** Add the IR requests of this document to
   `client/catalog.py`, with sends and changes never retried.
5. **Platforms.** Add `remote` and `climate`, the buttons per key, and the
   learning flow behind `learn_command`.
6. **Hub side.** Everything [hubs.md](hubs.md) lists for the H100.

## Unconfirmed points

- Discovery answer, components and `get_device_info` members of the H110,
  its region suffixes and DHCP host name.
- What the EU firmware that needs KLAP version 2 forced announces.
- Whether some H110 units refuse the account credentials, and why.
- Existence of an H110C.
- Whether the child list carries `key_list`, and the shape of the internal
  child an H110 lists once remotes are programmed.
- Types and values of `icon` and `type` in keys, and the unit of `pulse`.
- Meaning of `remote_id`, `remote_type`, `frequency`, `brand`, `hexData`
  and `copy_device_id`.
- Why `sendIrCmdByStatus` carries both `power` and `on`; the value of the
  automatic mode and of a medium fan speed; the values of `pressed_fid`.
- Whether scenes and air conditioner presets can be sent.
- Whether an inner batch is needed for `setDeviceInfo`, `setKeyInfo` and
  `deleteRemote`.
- How long the hub waits in learning mode by itself.
- Limits on the number of remotes and keys, and the shortest interval
  between two sends.

## Related documents

- [Device catalogue](README.md)
- [hubs.md](hubs.md): the sensor hub side of the H110, child list and relay
- [hub-children.md](hub-children.md): the sub-GHz children the H110 relays for
- [protocols/discovery.md](../protocols/discovery.md): UDP discovery
- [protocols/transports.md](../protocols/transports.md): KLAP
- [protocols/tpap.md](../protocols/tpap.md): TPAP and `passwd_id`
- [protocols/requests.md](../protocols/requests.md): smart dialect, child relay, error codes
- [reference/smart-components.md](../reference/smart-components.md): components and general methods
