# IR hubs

This document describes the Tapo infrared hub, the H110, and the IR remote
profiles it stores: how remotes and their keys are stored, listed, learned,
edited and replayed, how air conditioners are driven by state, how the hub
is identified and logged into, the entities a Home Assistant implementation
would expose, and what the integration does with it today. The H110 is also
a sub-GHz sensor hub with a siren, like the H100: that side is described in
[hubs.md](hubs.md), and its sensors and buttons in
[hub-children.md](hub-children.md).

**Status: Supported as a sensor hub; the infrared functions are Not
implemented.** Version 0.0.1 of the integration drives the H110 as it
drives the H100 (siren, LED, firmware, pairing, trigger logs and the
sub-GHz devices paired with it) and leaves its infrared remotes to the hub
(see [What the integration does today](#what-the-integration-does-today)).

**How much is known.** The H110 answers `get_device_info` on firmware 1.4.4
and 1.5.4 with the members of an H100 (`subg_phyid` and the siren members
included); firmware 1.5.4 announces among its components `alarm` (version
1), `alarm_logs` and `chime`; and the child list of firmware 1.4.4 holds a
T100 and three remotes with their keys. The siren and the sub-GHz children
work as on an H100, and a key is sent by its name with `sendIrCmdById`. The
test data of this repository holds an H110 (EU) on firmware 1.5.4 that
announces KLAP, lists no component for its infrared functions, and lists
two `ir.remote` entries next to its sensors; it is test data, not a device
answer. Unconfirmed: every other request, parameter and member of the
infrared functions described from
[How remotes are stored](#how-remotes-are-stored) to
[Summary of the requests](#summary-of-the-requests). The value ranges and
every point that still needs a hub are also marked "Unconfirmed:" one by
one and gathered in [Unconfirmed points](#unconfirmed-points).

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
- [What the infrared side needs](#what-the-infrared-side-needs)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Models

| Model | Family (`device_type`) | Dialect | Transport | Firmware known | Children | Status |
|---|---|---|---|---|---|---|
| H110 | `SMART.TAPOHUB` | smart, with camel-case IR methods | KLAP version 2 on HTTP port 80. Unconfirmed: TPAP on firmware 1.5.4 | 1.4.4, 1.5.4 | IR remotes (`SMART.TAPOREMOTE`), and the sub-GHz children of [hub-children.md](hub-children.md) | Supported as a sensor hub; IR remotes Not implemented |

- The H110 shares its family `SMART.TAPOHUB` with the H100 sensor hub and
  with the H200 and H500 camera hubs. Only the model (`H110`) tells it
  apart; see [hubs.md](hubs.md) for how the smart and camera hubs differ.
- Unconfirmed: a variant named H110C, with no known protocol fact, and
  whether it behaves as the H110. The catalogue lists it as *Supported* (kind
  `hub`) because the integration decides on the announcement, not on the
  model: an H110C that announces `SMART.TAPOHUB` with KLAP, as the H110
  does, is driven exactly as the H110 (see
  [README.md](README.md#reading-the-tables)).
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
  does (see [protocols/transports.md](../protocols/transports.md)).
  Unconfirmed: some EU firmware is not identified correctly from its
  discovery answer, while KLAP version 2 on port 80 works; what that
  firmware announces is not known either.
- **TPAP.** Unconfirmed: firmware 1.5.4 moved to TPAP, and its login
  answers with `extra_crypt` of type `password_shadow` and `passwd_id` 4,
  which means that the SPAKE2+ secret is built from the password unchanged
  (see [protocols/tpap.md](../protocols/tpap.md)). The test data of this
  repository describes an H110 on 1.5.4 that announces KLAP.
- **Credentials.** The Tapo account e-mail and password, as for every smart
  device. Unconfirmed: that an H110 can refuse both the account and the factory
  credentials on KLAP while answering the first KLAP exchange, possibly
  because it kept a password of its own set at pairing, and whether this
  depends on the "Third-Party Compatibility" setting of the Tapo app or on
  the app version used for pairing; the `handshake1` proof of such a hub,
  checked against each candidate pair, would confirm it.
- **DHCP.** The integration matches host names starting with `h1` from MAC
  addresses starting with `3C:52:A1`, `9C:A2:F4` or `18:69:45` (see
  [hubs.md](hubs.md#what-the-integration-does-today)); an H110 (EU,
  firmware 1.4.4) uses `18:69:45`. Unconfirmed: the host name of the H110,
  and therefore whether that matcher finds it.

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
| `remote_type` | integer | `1` on generic remotes and on remotes of the code database alike | kind of profile (Unconfirmed: other values) |
| `key_sum` | integer | | number of keys |
| `customize_key_sum` | integer | | number of learned keys |
| `downloaded_key_sum` | integer | | number of keys from the code database |
| `key_list[]` | list of objects | | keys, see [Keys](#keys) |
| `ac_status` | string | | air conditioners only, see [Air conditioners](#air-conditioners) |

A remote has no battery, no signal strength and no `status`: its entry in
the child list holds none of these members, so none of the members of the
sub-GHz children about radio and battery apply (the test data of this
repository gives its remotes a `status` `online`).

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

The paging rules are those of [hubs.md](hubs.md#child-list).
`get_child_device_list` already carries `key_list` for each remote, with
its key counts.

An `ir.remote` entry of the child list, holding the `key_list` of a
remote, can carry a `device_id` derived from the hub's own identifier: the
hub's 40 characters followed by `030B0001` (48 characters in all).
Unconfirmed: whether such an entry is an internal child of the infrared
side, listed once remotes are programmed, or a stored remote, and the form
of the identifiers of further remotes. A client must skip children of an
unknown type or category instead of failing.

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
| `icon` | string | icon of a learned key in the app, as a word such as `One` or `Zero`; absent on keys of the code database |
| `order` | integer | position of a learned key in the app; absent on keys of the code database |
| `type` | string | kind of key: empty text on learned keys, absent on keys of the code database (Unconfirmed: other values) |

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
as the H100; see [hubs.md](hubs.md). A child list of an H110 on firmware
1.4.4 holds a T100 next to its remotes, and the T100 answers its reads and
its trigger log through the hub as on an H100. Unconfirmed: other firmware.
Two differences apply:

- the child list mixes sub-GHz children and IR remotes, so a client must
  dispatch on `type` and `category` before reading child members;
- Unconfirmed: on the H110, the rotation records of an S200D dimmer appear
  in `get_trigger_logs` only after the turn ends, as a batch of steps (see
  [hub-children.md](hub-children.md)).

An H110 on firmware 1.5.4 announces `alarm` (version 1), `alarm_logs` and
`chime`, as an H100 does. Unconfirmed: the rest of its components, in
particular the component that stands for the IR functions.

## Entities a Home Assistant implementation would expose

None of the remote entities exists in version 0.0.1: the integration has no
`remote` platform, and its `climate` platform drives the thermostatic
valves of [hub-children.md](hub-children.md) only. The translation keys are
proposals. Each remote would be a device of its own, attached to the hub
with `via_device`.

| Device | Platform | Proposed translation key | Source | Notes |
|---|---|---|---|---|
| each remote | `remote` | none (main entity) | `key_list[]` | `send_command` with key names or labels, `num_repeats`, `delay_secs`; `learn_command` runs the learning requests and stores the key with `setKeyInfo`; `delete_command` removes keys; `turn_on` and `turn_off` send the power key when one exists, with an assumed state |
| each remote | `button` (one per key) | name from the key label | `sendIrCmdById` | the label comes from the device (`display_name`), so the entity name is taken from it, with a generic fallback |
| `AC` remotes | `climate` | `air_conditioner` | `sendIrCmdByStatus`, `ac_status` | HVAC modes off, cool, heat, fan only, dry; target temperature 16 to 30 °C, step 1; fan modes auto, low, high; swing modes auto and fixed; no current temperature; assumed state |

The hub itself and its sub-GHz children get the entities that exist today,
listed in [hubs.md](hubs.md#hub-entities) and
[hub-children.md](hub-children.md#summary-of-the-entities).

## What the integration does today

The H110 is driven as a smart hub of the SMART dialect (kind `hub`), along
the same code path as the H100 and KH100, together with the sub-GHz
sensors, buttons, switches and valves paired with it. Its infrared side is
left alone: the remotes it stores, their keys and the sending of codes are
not implemented.

- **Identification.** `_identify` in
  `custom_components/tapo_kasa/client/probe.py` accepts a family of the
  smart dialect that announces AES, KLAP or TPAP over HTTP, and
  `device_kind` of `client/device.py` gives the hub kind to any family that
  ends in `HUB`: the H110 is accepted from its discovery answer, whatever
  its model. A TPAP login whose shadow is `passwd_id` 4 is built from the
  password unchanged (`client/tpap.py`), so a firmware that moved to TPAP
  is accepted as well.
- **No discovery answer.** `async_probe` then tries, on port 80 or the port
  given, the TPAP discover request, the first KLAP exchange, the AES key
  exchange and the camera login, in that order, and keeps the first one
  answered by a device of its scheme (see
  [hubs.md](hubs.md#third-party-compatibility)).
- **DHCP.** The `h1*` matchers of `custom_components/tapo_kasa/manifest.json`
  are bound to MAC addresses starting with `3C:52:A1`, `9C:A2:F4` and
  `18:69:45`, the range of an H110 on firmware 1.4.4. Unconfirmed: that an
  H110 announces such a host name.
- **Hub side.** The siren, the LED, the firmware, the restart, the clock,
  pairing and unpairing, the trigger logs and the diagnostics are those of
  the H100 (see [hubs.md](hubs.md#what-the-integration-does-today)).
- **Children.** `_child_kind` in `client/device.py` gives a sub-GHz child
  (category starting with `subg.`) the kind of its category. An entry of
  any other category, `ir.remote` included, gets no kind: it is left to the
  hub, logged once at debug level ("Paired device of category ir.remote
  left to the hub"), and listed under `skipped` in the diagnostics with its
  category and model only. The `ir.remote` entry whose `device_id` is the
  hub's followed by `030B0001` is skipped the same way, with no device and
  no entity; so is an entry whose `device_id` is the hub's with its last two
  characters replaced by `FF`, a form found only in the test data of this
  repository.
- **Relay.** The sub-GHz children are reached through `control_child` with
  `requestData` (`_smart_relay` in `client/protocol.py`); no infrared
  request is sent.

| Feature | Status |
|---|---|
| Identification over AES, KLAP or TPAP, and the config flow | Implemented (TPAP: Partially implemented, as for the H100) |
| DHCP discovery | Implemented. Unconfirmed: the host name of the H110 |
| Siren, LED, firmware, restart, clock, pairing, trigger logs | Implemented, as for the H100 |
| Sub-GHz sensors, buttons, switches and valves | Implemented, see [hub-children.md](hub-children.md) |
| IR remotes as devices, keys, sending | Not implemented |
| Air conditioners driven by state | Not implemented |
| Learning a code, creating, renaming and deleting remotes and keys | Not implemented |

## What the infrared side needs

1. **Remotes.** Adopt the `ir.remote` children as devices of their own,
   attached to the hub, without the battery and radio entities of the
   sub-GHz children, and add the IR requests of this document to
   `client/catalog.py`, with sends and changes never retried.
2. **Platforms.** Add `remote`, the buttons per key, `climate` for the
   `AC` remotes, and the learning flow behind `learn_command`.
3. **Captures.** Confirm the other requests and members of this document on
   a hub first: only the remote entries of the child list, with their keys,
   and `sendIrCmdById` are known from a hub.

## Unconfirmed points

- Discovery answer and full component list of the H110, its region
  suffixes, DHCP host name, and its MAC ranges other than `18:69:45`.
- Whether firmware 1.5.4 announces TPAP, KLAP, or either depending on the
  region.
- Whether the `ir.remote` entry whose `device_id` is the hub's followed by
  `030B0001` is an internal child of the infrared side, listed once remotes
  are programmed, or a stored remote; its other members, and the
  identifiers of further remotes.
- Every request and member of the infrared functions other than the
  remote entries of the child list and `sendIrCmdById`.
- What the EU firmware that needs KLAP version 2 forced announces.
- Whether some H110 units refuse the account credentials, and why.
- Existence of an H110C.
- The values of `icon` and `type` in keys, and the unit of `pulse`.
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
