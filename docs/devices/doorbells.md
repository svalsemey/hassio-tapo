# Doorbells

This document covers the Tapo video doorbells: every device that announces
the family `SMART.TAPODOORBELL`. These include the mains powered models
(D130, and the D225 as the test data of this repository describes it), the
battery models (TD21, D210, D230) and the hybrid models that run either on
their battery or on the doorbell wiring (D235, D260). A doorbell is a camera
first: everything [cameras/README.md](cameras/README.md) and the documents
next to it say about video, detections, alarm, image, storage and system
settings applies to a doorbell too. This document only describes what a
doorbell adds to a camera:

- the press of the button and how it reaches Home Assistant;
- the quick responses (pre-recorded messages);
- the chimes a doorbell rings, and its own chime settings;
- the doorbell night vision mode, the LED with its automatic state;
- the wake-up setting of battery doorbells;
- battery doorbells paired with a camera hub (H200, H500).

The chime as a device of its own (D100C) is described in
[chimes.md](chimes.md), the battery and power behaviour shared with battery
cameras in [cameras/power.md](cameras/power.md), and the camera hubs (H200,
H500) in [camera-hubs.md](camera-hubs.md).

## Models

The table lists the doorbell models this documentation has data about. The
status is the one of the integration at version 0.0.1.

| Model | Power | Reached | Live video (RTSP) and ONVIF | Status |
|---|---|---|---|---|
| D130 | Mains (doorbell wiring) | Directly, on the local network | Yes | Supported |
| D225 | Mains in the test data of this repository | Directly | Yes, when mains powered | Supported |
| D235 | Hybrid: battery, or doorbell wiring | Directly | Unconfirmed: only when it runs on the wiring and is kept awake | Supported |
| D260 | Hybrid: battery, or doorbell wiring | Directly | Unconfirmed: only when it runs on the wiring and is kept awake | Supported |
| D205 | Unconfirmed | Directly | Unconfirmed | Supported (same family) |
| D210 | Battery | Directly | No | Supported, as a battery doorbell |
| TD21 | Battery | Directly (it works without a hub) | No | Supported, as a battery doorbell |
| TD20 | Unconfirmed (a variant of the D225 range, seen on firmware 1.2.6) | Directly | Unconfirmed | Supported (same family) |
| D230 | Battery | Through an H200 or H500 camera hub | No | Supported, as a child of the hub |
| KD110 (Kasa doorbell) | Unconfirmed | Directly. Unconfirmed: on TCP port 19443, with a protocol other than the camera dialect (see [cameras/README.md](cameras/README.md#related-kasa-devices-on-port-19443)) | Not known | Not supported |

"Supported" means that the integration identifies the device as a doorbell
and creates its entities from what the device answers: a model the table
does not name is handled the same way when it announces the
`SMART.TAPODOORBELL` family. No family, dialect or control channel is known
for the KD110, and the integration does not drive it: its identification
ends as described for the
[Kasa cameras of the first generation](cameras/README.md#status-of-the-first-generation).

Unconfirmed: the power source of the D205 and the TD20, and whether the D225
is also sold in a battery version. A `getDeviceInfo` answer of each model
would confirm it (`basic_info.power`, `battery_percent`).

## Identification

A doorbell is identified like a camera (see
[../protocols/discovery.md](../protocols/discovery.md) and
[cameras/README.md](cameras/README.md)):

- it answers the discovery datagram on UDP port 20002 (and, while asleep,
  on UDP port 20004 for battery models) with `device_type`
  `SMART.TAPODOORBELL`;
- it speaks the camera dialect over HTTPS on TCP port 443, with the login
  schemes described in [../protocols/transports.md](../protocols/transports.md)
  and [../protocols/tpap.md](../protocols/tpap.md);
- `getDeviceInfo` answers `device_info.basic_info` with `device_type`
  `SMART.TAPODOORBELL`, `device_model` (for example `D225`),
  `hw_version` and `sw_version`.

In the integration, `custom_components/tapo_kasa/client/probe.py` lists
`SMART.TAPODOORBELL` in `_CAMERA_FAMILIES`, so a doorbell is always driven
in the camera dialect. `device_kind()` in
`custom_components/tapo_kasa/client/device.py` returns
`TapoKasaDeviceKind.DOORBELL` for any camera dialect family that contains
`DOORBELL`, and `LENSED_KINDS` in the same package groups doorbells with
cameras: every read and entity that a camera gets is also offered to a
doorbell, and kept only when the doorbell answers it (see
[../integration/architecture.md](../integration/architecture.md)). The kind
comes from the family string alone: the `ring` component, which every
known doorbell lists, is not consulted, so a doorbell that reported another
family would be handled as a camera and get no press event.

The integration finds new devices through DHCP only, by host name
(`dhcp` in `custom_components/tapo_kasa/manifest.json`: `c###…_…`,
`d###…_…`, `tc##…_…`, `td##…_…`, `h[2-9]##…_…`, `h1…` and `kh1…` with
their MAC ranges, and devices already registered). The `td##…_…` pattern
covers the TD series. Unconfirmed: a TD20 or TD21 announces a host name
that starts with `td`, two digits and an underscore; a DHCP request of such
a doorbell would confirm it. A doorbell announced over DHCP that suspended
its logins, turns local applications away or is not supported ends the
flow at once.

## Components specific to doorbells

The component list a doorbell negotiates (`getAppComponentList`, see
[../reference/smart-components.md](../reference/smart-components.md))
contains, beyond the camera components, the following ones. Versions are
the ones observed; a dash means the model did not list the component.

| Component | D130 | TD21 | D225 (test data) | D230 (behind H200) | Meaning |
|---|---|---|---|---|---|
| `ring` | 3 | 4 | 3 | 1 | The doorbell has a ring (button press) feature, with the `getRingStatus` read |
| `chimeCtrl` | 1 | 2 | 1 | – | The doorbell drives a chime: chimes paired with it, chime ring plan |
| `quickResponse` | 1 | 3 | 1 | 2 | Pre-recorded messages the doorbell plays on demand |
| `doorbellNightVision` | – | 1 | – | 1 | The `dbl_night_vision` night vision mode |
| `led` | 2 | 2 | 2 | 1 | LED setting; version 2 accepts the `auto` value |
| `wakeUp` | – | 2 | – | 1 | Wake-up trigger of a battery doorbell (press only, or detections too) |
| `pir` | – | 3 | – | 1 | Passive infrared sensor that wakes a battery doorbell |
| `clips` | – | 2 | – | 1 | Clip length, pre-record buffer and retrigger time of a battery doorbell |
| `packageDetection` | 3 | – | 3 | 3 | Package delivered or picked up |
| `antiTheft` | – | 3 | – | 3 | Anti-theft alarm of a battery device |
| `noHubBatteryCam` | – | listed | – | – | Unconfirmed, from its name only: a battery device that works without a hub (the C460 lists it too). The integration does not read it |
| `batCam…` components | – | – | – | listed | Battery camera features of a hub child |

The camera dialect does not strictly gate its methods with these
components: a D130 answers `getAlertConfig` although it does not list the
`alert` component. The integration therefore sends most reads to every
lensed device and prunes the ones a device refuses (see
[../integration/architecture.md](../integration/architecture.md)).

## The press of the button

A press of the doorbell button reaches the local network in two ways, and
the integration uses both. Neither is a request the integration sends to
learn about the press as it happens: the doorbell has no local push
subscription for its button, and its ONVIF events (see
[../protocols/events.md](../protocols/events.md)) carry detections, not the
press.

### Ring announcement on UDP port 20005

When a doorbell is rung, a UDP datagram is sent to port 20005 of the local
network, so that the chimes paired with the doorbell can ring. Its facts:

| Fact | Value |
|---|---|
| Transport | UDP, IPv4, destination port 20005 |
| Sender | Unconfirmed: the doorbell itself when it is reached directly, and the H200 hub for a doorbell paired with the hub (the datagram then comes from the address of the hub); whether an H500 announces the rings of its doorbells the same way; a capture of a press would confirm the source |
| Content | Undocumented; it is not needed to tell that a ring happened, since the source address and the arrival are enough |
| Condition | Unconfirmed: sent only when a chime (D100C) or a hub (H100, H200) is paired with the doorbell |
| Repetitions | Unconfirmed: one press can produce several datagrams within a short time |

The condition matters (Unconfirmed): a doorbell that drives no chime may
send nothing on port 20005 at all. The Tapo app still gets every press, through the vendor
cloud, whatever is paired. Unconfirmed: a D260 on firmware 1.6.8, on the
doorbell wiring, sent no datagram until an H100 hub was paired with it, and
a D205 on firmware 1.2.8 stopped sending after a firmware update and sent
again once paired with an H100; a packet capture of a press on each, before
and after a hub is paired, would confirm it.

Unconfirmed: whether a mechanical or digital chime wired to the doorbell
also makes the doorbell send the datagram, and whether the datagram is a
broadcast or is addressed to each paired device. A packet capture of a
press on a doorbell without any paired Tapo device, then with a chime only,
would confirm it.

### Last alarm read

A doorbell keeps the type and the time of its last alarm:

| Request | Answer |
|---|---|
| `getLastAlarmInfo` with `{"system":{"name":["last_alarm_info"]}}` | `system.last_alarm_info` with `last_alarm_type` (text) and `last_alarm_time` (Unix time in seconds, as a string or a number; an empty string when there is none) |

`last_alarm_type` names what triggered the last alarm. The value `motion`
is observed; the integration takes `ring` and `doorbell` (compared in lower
case) as the values of a press. Unconfirmed: the exact value a doorbell
reports for a press; the `last_alarm_type` of a doorbell read right after a
press would confirm it. Unconfirmed: a D210 updates its last alarm neither
through this read nor in its answer on UDP port 20004, so such a doorbell
can only be followed through its announcements; a read of a D210 right
after a press would confirm it.

The integration sends this read (`LAST_ALARM` in
`custom_components/tapo_kasa/client/catalog.py`) at each refresh to the
cameras and doorbells that list the `detection` component. Besides the
event entity described below, the time is shown by the `last_alert`
timestamp sensor ("Last alert") of `custom_components/tapo_kasa/sensor.py`,
whatever the type of the alarm; `0` or an empty string leave it unknown.

### Wake-up of a battery doorbell

A sleeping battery doorbell keeps answering the discovery datagram on UDP
port 20004 with a `sleep` member (see
[cameras/power.md](cameras/power.md)). On a D210, `sleep` turned false when
the doorbell woke for a press or a detection, depending on its wake-up
setting (below). This tells that the doorbell woke up, not why.

## How the integration reports a press

Implemented. The integration turns a press into an `event` entity, and
combines the announcement and the last alarm so that a press is reported
once, as soon as possible, whatever reached Home Assistant first.

### Listener

`custom_components/tapo_kasa/client/ring.py` holds the listener:

- one UDP socket per Home Assistant process, bound to `0.0.0.0` on port
  `RING_PORT` (20005), IPv4 only, opened at the first registration and
  closed at the last;
- each datagram is dispatched by its source address only; its payload is
  never read, kept nor logged;
- datagrams from one source closer than `RING_DEBOUNCE` (2 seconds) to the
  previous one are one ring;
- a host name is resolved to an IPv4 address once, at registration.

`custom_components/tapo_kasa/rings.py` registers the host of a config entry
while that entry holds doorbells: a doorbell reached directly, or a camera
hub (H200, H500) with doorbell children. A doorbell a hub lists apart from
its child list does not count, since the hub relays nothing to it, and
neither does a doorbell that has a config entry of its own, which the entry
of the hub leaves to it (see
[camera-hubs.md](camera-hubs.md#one-device-per-product)). Since a hub pairs
and unpairs doorbells, and leaves them to their own entries or takes them
back, while the entry runs, the registration follows them: it is made when
the first doorbell comes and withdrawn when the last one leaves or the entry
unloads. When the port cannot be bound (another program holds it) or
the host cannot be resolved, the setup does not fail: a warning is logged
once, however many entries meet the same failure ("Doorbell rings cannot be
received on UDP port 20005, they are only learned when the doorbells are
read"), rings are then learned from the last alarm only, and the next
change of the devices of the entry tries again. The listener stops when Home
Assistant stops, and rings that arrive while the entry is not loaded are
dropped.

What a ring announcement does depends on where it comes from:

| Source | Action |
|---|---|
| A doorbell reached directly | The ring is reported on that doorbell at once |
| A hub that pairs one doorbell, which the entry of the hub holds | The ring is reported on that doorbell at once |
| A hub that pairs several doorbells, whichever entry holds each | The datagram does not tell which doorbell rang: the integration reads each doorbell the entry of the hub holds, one after the other, and the ring is reported on the doorbell whose last alarm shows a new press; the ring of a doorbell another entry holds fires none of them, and that entry learns it from the last alarm of its doorbell at its next refresh, unless the doorbell announces it itself |

The ring is passed on through the dispatcher signal
`f"{DOMAIN}_ring_{{}}"` formatted with the identifier of the doorbell.

### Event entity

`custom_components/tapo_kasa/event.py` describes one entity per doorbell
(`RINGS`, entity class `TapoKasaRingEvent`):

| Key | Translation key | Name | Device class | Event types | Created when |
|---|---|---|---|---|---|
| `doorbell` | `doorbell` | Doorbell | `EventDeviceClass.DOORBELL` | `ring` (`DoorbellEventType.RING`), shown as "Ring" | the device is a doorbell (`_is_doorbell`) |

The entity follows the last alarm of the doorbell at each refresh and
listens to the ring signal. Its rules (`_apply`):

- the first last alarm it sees is history and fires nothing;
- only a change of `last_alarm_time` is a new alarm, an earlier time
  included, since a clock set back must not hide later presses;
- an alarm whose type is not `ring` or `doorbell` fires nothing;
- a press already reported by an announcement is not reported again when
  the last alarm shows it;
- an announcement less than 2 seconds (`_SAME_RING`) after a press learned
  from the last alarm is the same press.

`PARALLEL_UPDATES` is 0 on this platform: the entity only reads.

Limitations:

- A doorbell whose firmware does not report presses in its last alarm, and
  that shares a camera hub with another doorbell, loses its presses: the
  integration cannot tell which doorbell rang.
- A doorbell that sends no announcement (nothing paired, see above) is only
  followed through its last alarm, so a press is reported at the next
  refresh: up to 30 seconds later on a mains powered doorbell, up to 10
  minutes later on a battery doorbell (see
  [cameras/power.md](cameras/power.md)).
- A Home Assistant installation that cannot receive UDP datagrams from the
  doorbell (another subnet without forwarding, a container without host
  networking) gets presses from the last alarm only.
- Any host of the local network can send a datagram from the address of a
  doorbell: a reported press is a hint for automations, never a proof that
  someone is at the door.

## Quick responses

A quick response is a short pre-recorded message the doorbell plays
through its speaker, for example "Please wait" or "Leave it at the door".
The list is managed in the Tapo app; the doorbell only reports it and plays
one entry on demand.

| Request | Parameters | Answer or effect |
|---|---|---|
| `getQuickRespList` | `{"quick_response":{}}` | `quick_response.quick_resp_audio`: a list whose entries are objects `{"quick_resp_audio_N":{"id":<int>,"name":<text>}}`; some firmware gives the list at the top of the answer (`quick_resp_audio`) or unwrapped entries `{"id":..,"name":..}` |
| `playQuickResp` | `{"quick_response":{"play_quick_resp_audio":{"id":<id>,"force":"force"}}}` | The doorbell plays the message at once; `force` interrupts what it plays already |

An unknown identifier is refused with error code 72102
(`NOT_EXIST_QUICK_RESPONSE`). Unconfirmed: whether the code is reported as
72102 or -72102; the answer to `playQuickResp` with an unknown identifier
would confirm it.

Example answer of `getQuickRespList`:

```json
{
  "quick_response": {
    "quick_resp_audio": [
      {"quick_resp_audio_1": {"id": 1, "name": "Please wait"}},
      {"quick_resp_audio_2": {"id": 2, "name": "Leave it at the door"}},
      {"quick_resp_audio_3": {"id": 3, "name": "No thanks"}}
    ]
  }
}
```

Implemented. `custom_components/tapo_kasa/select.py` describes the
`quick_response` select ("Quick response"), from the `QUICK_RESPONSES` read
of `custom_components/tapo_kasa/client/catalog.py`:

- it exists when the doorbell lists at least one message (`_quick_responses`
  reads the section or the top of the answer, `_table_items` unwraps the
  entries);
- its options are the names of the messages; a message without a name is
  offered under its identifier, and names shared by several messages are
  followed by the identifier of each (`_labelled`);
- since the list comes from the doorbell, at most the first 64 messages are offered, and any label longer than 255 characters (the longest state Home Assistant keeps) is left out; a list cut either way is logged once at debug level (`_offered` in `custom_components/tapo_kasa/entity.py`);
- picking an option sends `playQuickResp` with `{"id":<id>,"force":"force"}`
  (`_quick_response_play`);
- it acts rather than sets: it shows no current option (`_no_option`) and is
  not followed by a read of the device (`refresh=False`).

The read is offered to every lensed device and kept by the ones that
answer it: no component gates it, so a camera that answers it would get the
select too.

## Chimes a doorbell rings

A doorbell can ring three kinds of chimes:

| Chime | How it is driven | Seen from the doorbell |
|---|---|---|
| A mechanical or digital chime wired to the doorbell terminals (wired doorbells) | The doorbell closes the chime circuit on a press | A setting of the doorbell in the Tapo app (chime type) |
| A Tapo chime (D100C) | Paired in the Tapo app; it rings on the ring announcement, with its own tone, volume and duration per doorbell | `chimeCtrl` reads below; on the chime itself, its pair list (see [chimes.md](chimes.md)) |
| A Tapo hub that can ring (H100, KH100, H200, H500; the H110 infrared hub) | Paired in the Tapo app. Unconfirmed: the hub plays the ring through its siren, with a tone of its doorbell tones | Hub settings (see [hubs.md](hubs.md) and [camera-hubs.md](camera-hubs.md)) |

Unconfirmed: the request and the values of the chime type setting
(mechanical, digital, no chime) of a wired doorbell. No local request is
known for it; a request of the Tapo app captured while the setting is
changed would confirm it.

### Doorbell side requests

A doorbell that lists the `chimeCtrl` component (D130, TD21 and the D225 of
the test data, not the D230 behind its hub) answers the following requests:

| Request | Parameters | Answer or effect |
|---|---|---|
| `getChimeCtrlList` | `{"chime_ctrl":{"get_paired_device_list":{}}}` | `chime_ctrl.paired_device_list`: the chimes paired with the doorbell; empty on the D225 of the test data (and, unconfirmed, on a D260 on firmware 1.6.8) |
| `getChimeRingPlan` | `{"chime_ring_plan":{"name":"chn1_chime_ring_plan"}}` | `chime_ring_plan.chn1_chime_ring_plan` with an `enabled` flag and one schedule, `ring_plan_1`: the silent hours of the chime |
| `setChimeRingPlan` | `{"chime_ring_plan":{"chn1_chime_ring_plan":{"enabled":"on"\|"off","ring_plan_1":<plan>}}}` | Sets the silent hours of the chime |
| `getRingStatus` | `{"ring":{"name":"status"}}` | `ring.status.enabled` `on` or `off`; `on` on the D225 of the test data (and, unconfirmed, on a D260 on firmware 1.6.8) |
| `setRingStatus` | `{"ring":{"status":{"enabled":"on"\|"off"}}}` | Turns the ring on or off |

Unconfirmed: the effect of `ring.status` (muting the chimes while the
doorbell still reports presses, a "do not disturb", is expected), that
`chime_ring_plan` holds the silent hours set in the Tapo app, the format
of `ring_plan_1` (it is expected to follow the schedule format of the other
plans of a camera, a day and a range of hours per entry), the members of an
entry of `paired_device_list`, and whether `getRingStatus` is also answered
by doorbells without `chimeCtrl`. A `getChimeRingPlan` answer with silent
hours set in the Tapo app, a `getChimeCtrlList` answer with a chime paired,
and a press with `ring.status` `off` would confirm them.

Not implemented: the integration sends none of these requests. It has no
entity for the ring on or off, the chime ring plan nor the list of paired
chimes of a doorbell. The settings of a Tapo chime are reached from the
chime itself (see [chimes.md](chimes.md)).

## Doorbell night vision

Doorbells that list `doorbellNightVision` (TD21, D230), and the D225 of the
test data, report the night vision mode `dbl_night_vision` in
`image.switch.night_vision_mode` (read by `getNightVisionModeConfig`,
written by `setNightVisionModeConfig`, see
[cameras/image-and-light.md](cameras/image-and-light.md)). It is the
doorbell's own automatic night mode, next to the infrared, full color and
smart modes of a camera.

Implemented. The `night_vision_mode` select ("Night vision") of
`custom_components/tapo_kasa/select.py` maps `dbl_night_vision` to the
option `doorbell` (`TapoKasaNightVisionMode.DOORBELL`, shown as "Doorbell"),
and offers it when the device lists it among its night vision modes.

## LED

A doorbell reports its LED (the ring around the button) with the camera
request `getLedStatus` (`{"led":{"name":["config"]}}`), answered as
`led.config.enabled`. With the `led` component at version 2 (D130, TD21,
D225), the value can be `auto` besides `on` and `off`. The write is
`setLedStatus` with `{"led":{"config":{"enabled":"on"|"off"}}}`.

Implemented. The `led` switch ("LED") of
`custom_components/tapo_kasa/switch.py` reads `led.config.enabled` and is on
for any value other than `off` (`partial(ne, "off")`), so a doorbell set to
`auto` shows its LED as on. Turning it on writes `on`, so a doorbell set to
`auto` in the Tapo app leaves the automatic mode when the switch is turned
off then on from Home Assistant.

Unconfirmed: whether `setLedStatus` accepts `auto` from a local request.

## Battery doorbells

A battery doorbell (TD21, D210, the D230 behind its hub, and the hybrid
models while on battery) sleeps between events to save its battery. While
it sleeps it does not answer on TCP port 443, it serves no RTSP stream and
no ONVIF, and any connection to port 443 wakes it up and costs battery. The
power members, the sleep and wake-up behaviour and the refresh constraints
are described in [cameras/power.md](cameras/power.md); this section lists
what is specific to doorbells.

Unconfirmed: whether a TD21 or a D230 serves RTSP or ONVIF at all while it
is awake (the D230 lists a `batCamRtsp` component whose role is unknown);
an RTSP and an ONVIF request sent to an awake doorbell of each model would
confirm it.

### Wake-up trigger

A doorbell with the `wakeUp` component (TD21, D230) chooses what wakes it
up:

| Request | Parameters | Answer or effect |
|---|---|---|
| `getWakeUpConfig` | `{"wake_up":{"name":"config"}}` | `wake_up.config.wake_up_type` |
| `setWakeUpConfig` | `{"wake_up":{"config":{"wake_up_type":"doorbell"\|"detection"}}}` | `doorbell`: the doorbell wakes for a press only; `detection`: it also wakes for a detection of its passive infrared sensor, at a higher battery cost |

Not implemented: the integration neither reads nor writes the wake-up
trigger.

### Passive infrared sensor and clips

A battery doorbell detects motion with a passive infrared sensor (`pir`
component) and records clips of a set length (`clips` component):

| Request | Parameters | Answer or effect |
|---|---|---|
| `getPirSensitivity` | `{"pir":{"name":"config"}}` | `pir.config.sensitivity` |
| `setPirSensitivity` | `{"pir":{"config":{"sensitivity":"<10..100>"}}}` | Sensitivity of the sensor, a number written as text |
| `getClipsConfig` | `{"clips":{"name":"config"}}` | `clips.config` with `clips_length`, `record_buffer`, `retrigger_time` |
| `setClipsConfig` | `{"clips":{"config":{"clips_length":<20..120>,"record_buffer":<3..10>,"retrigger_time":<0..60>}}}` | Clip length and pre-record buffer in seconds, and the quiet time in seconds before a new clip; the three are written together |

Unconfirmed: the method names of the two writes (`setPirSensitivity` and
`setClipsConfig` are expected from the reads) and the JSON type of the clip
members. The requests sent by the Tapo app while these settings are changed
would confirm them.

Not implemented: the integration has no entity for the PIR sensitivity nor
the clip settings. Detections of a battery doorbell are not reported as
binary sensors either: they need ONVIF, which battery devices do not serve
(see [cameras/detection.md](cameras/detection.md) and
[cameras/power.md](cameras/power.md)).

### Battery doorbells behind an H200 hub

The D230 is sold with an H200 camera hub and is reached through it (see
[camera-hubs.md](camera-hubs.md) and [hub-children.md](hub-children.md)):

- the hub lists it in its child list with `category` `camera`, its
  `online` state, its MAC address (with colons) and its battery members
  (`battery_percent`, `battery_charging`, `low_battery`,
  `battery_temperature`, `battery_voltage`, see
  [cameras/power.md](cameras/power.md));
- every request to the doorbell is wrapped by the hub in `controlChild`
  with `{"childControl":{"device_id":<child id>,"request_data":<request>}}`;
- the doorbell answers `getDeviceInfo` with its `basic_info`, including
  `power`, `battery_percent` and `power_save_mode`;
- its recordings are stored on the hub, and its own `getSdCardStatus`
  reports its card as offline;
- its ring announcements come from the address of the hub;
- its alarm settings are the flat ones of battery devices
  (`getAlarmConfig` with `{"msg_alarm":{}}`, where `alarm_mode` holds
  `siren` rather than `sound`, see [cameras/alarm.md](cameras/alarm.md)).

Implemented. The integration creates a device for each doorbell child of
an H200 or H500 (category `camera` or `ipcamera`), with its own coordinator
that follows the `online` state the hub reports; the children are added and
removed while the entry runs, without a reload (see
[camera-hubs.md](camera-hubs.md#one-entry-for-the-hub-and-its-children)). A write to a child the hub reports offline is refused locally
(`TapoKasaChildOfflineError`), without waking anything. The press of a
child doorbell is reported as described in
[How the integration reports a press](#how-the-integration-reports-a-press).

A doorbell an H500 attaches, such as a TD21, is not in its child list: the
hub lists it apart, with `getGeneralDeviceList`, and it keeps its own
address on the LAN (Unconfirmed: H500 on firmware 1.3.20). The
integration makes it a device of the hub's entry with three settings as
binary sensors and no ring, still or control, since the hub relays nothing
to it; a doorbell that has a config entry of its own, reached directly, is
shown by that entry alone, which reads it and fires its rings (see
[camera-hubs.md](camera-hubs.md#cameras-listed-apart-getgeneraldevicelist)
and [camera-hubs.md](camera-hubs.md#one-device-per-product)).

### Hybrid doorbells

The D235 and the D260 run either on their battery or on the doorbell
wiring. On the wiring they can be kept awake (`power` or `power_mode`
`wired_always_on`): they are then expected to serve RTSP and ONVIF like a
mains powered doorbell. Unconfirmed: whether they do (a D235 is believed to
serve no ONVIF in any mode); an RTSP and an ONVIF request to a doorbell kept
awake would confirm it. On battery, or on the wiring without the "always
on" mode, they behave like battery doorbells. The power source is reported
in
`basic_info.power` or `basic_info.power_mode`: `BATTERY`, `SOLAR` or
`wired_always_on`. Recordings of a D235 carry Opus
audio at 48 kHz (MPEG-TS stream type 0x06, see
[../protocols/media.md](../protocols/media.md)).

Partially implemented. The integration classes a device as battery
powered when it lists the `battery` component, reports `battery_percent`,
or reports `power` `BATTERY` (`_info` in
`custom_components/tapo_kasa/client/device.py`). A hybrid doorbell that
reports its battery level while on the wiring is therefore handled as a
battery doorbell: still images only, no stream, no ONVIF detections, and a
refresh every 10 minutes. The "always on" mode is not taken into account:
`power_mode` is not read, and `wired_always_on` does not make a device mains
powered. A device that reports only `SOLAR`, without `battery_percent` or
the `battery` component, is handled as mains powered.
Unconfirmed: the members a D235 or D260 reports in `basic_info` while it
runs wired and always on; a `getDeviceInfo` answer in that mode would
confirm whether it still reports `battery_percent`.

## What the integration exposes for a doorbell

A doorbell gets the entities of a camera, kept when the doorbell answers
the matching read (see [cameras/README.md](cameras/README.md) and the
documents next to it), plus the doorbell entities. The table sums up what
matters for a doorbell; the status is the one of the integration at
version 0.0.1.

| Feature | Platform and key | Mains powered doorbell | Battery doorbell or hub child | Status |
|---|---|---|---|---|
| Press of the button | `event` `doorbell` | Yes | Yes | Implemented |
| Quick responses | `select` `quick_response` | When listed | When listed | Implemented |
| Time of the last alarm (press or detection) | `sensor` `last_alert` | At each refresh (30 seconds) | At each refresh (10 minutes) | Implemented |
| Live video | `camera` `camera` (main entity, high definition stream), `sd_stream` | With a camera account in the entry | No stream | Implemented |
| Still images | `camera` `camera` (stills) | Fallback of the stream entity | Stills only, at most one per refresh interval | Implemented |
| Talk-back speaker (any audio Home Assistant can play) | `media_player` `speaker` | When the volume is reported | When the volume is reported; each playback wakes the device | Implemented |
| Speaker and microphone volume, microphone on or off, noise cancellation | `number` `speaker_volume`, `microphone_volume`; `switch` `microphone`, `noise_cancellation` (see [cameras/README.md](cameras/README.md)) | When reported | When reported | Implemented |
| Detections (motion, person, vehicle, pet, package…) | `binary_sensor` | Through ONVIF, with a camera account | None (no ONVIF) | Implemented for mains powered doorbells; Not implemented for battery doorbells |
| Detection settings | `switch`, `select`, `number` (see [cameras/detection.md](cameras/detection.md)) | When reported | When reported | Implemented |
| Alarm (siren and light) | `siren`, `select`, `number` (see [cameras/alarm.md](cameras/alarm.md)) | Section `msg_alarm.chn1_msg_alarm_info` | Flat `msg_alarm` settings | Implemented |
| Night vision with the doorbell mode | `select` `night_vision_mode`, option `doorbell` | When listed | When listed | Implemented |
| LED, with `auto` shown as on | `switch` `led` | Yes | Yes | Implemented |
| Privacy mode | `switch` `privacy_mode` and the camera entity (see [cameras/system.md](cameras/system.md)) | Yes | Yes | Implemented |
| Battery level | `sensor` `battery` | – | Yes | Implemented |
| Charging, low battery, power source, power saving | – | – | – | Not implemented (see [cameras/power.md](cameras/power.md)) |
| Ring on or off (`ring.status`) | – | – | – | Not implemented |
| Chime ring plan and paired chimes of the doorbell | – | – | – | Not implemented |
| Chime type of a wired doorbell | – | – | – | Not implemented (request unknown) |
| Wake-up trigger, PIR sensitivity, clip settings | – | – | – | Not implemented |
| Clock set from Home Assistant | `button` `sync_clock` and the `time_sync` option, through ONVIF | With a camera account | No (no ONVIF) | Implemented for mains powered doorbells only |
| Firmware | `update` `firmware` (see [cameras/system.md](cameras/system.md)) | Yes | Yes, refused on a low battery | Implemented |

The firmware update of a battery doorbell is refused by the device when
its battery is too low: the device answers error code -90404, which the
integration reports with the translated error "The battery is too low to
update the firmware" (`update_low_battery`, `_CODE_LOW_ENERGY` in
`custom_components/tapo_kasa/update.py`).

## Quirks

- A doorbell that drives no chime may send no ring announcement at all.
  Unconfirmed: the announcement can stop after a firmware update, and
  pairing a Tapo chime or hub brings it back.
- A doorbell behind a hub is announced from the address of the hub, and the
  announcement does not tell which doorbell rang.
- Unconfirmed: some battery doorbells (D210) do not update their last
  alarm, so neither the time nor the type of a press can be read back.
- `last_alarm_time` is reported as a string on some firmware and as a
  number on others, and as an empty string when there is no alarm.
- The LED of a doorbell can be `auto`, a third value next to `on` and
  `off`.
- The quick response list is wrapped in a `quick_response` section on some
  firmware and given at the top of the answer on others, and its entries are
  wrapped in `quick_resp_audio_N` objects or not.
- Battery doorbells serve no RTSP stream and no ONVIF while asleep, and
  every request, still or playback wakes them up.
- A hybrid doorbell kept "always on" on the wiring is expected to behave
  like a mains powered doorbell, but may still report battery members.
- The kind of a doorbell comes from its family string; the integration
  does not use the `ring` component to recognise it.

## Unconfirmed points

- The power source of the D205 and TD20, and whether the D225 exists in a
  battery version.
- The `last_alarm_type` value of a press (`ring` and `doorbell` are the
  values the integration accepts).
- Whether a wired mechanical or digital chime makes the doorbell send the
  ring announcement, and whether the datagram is a broadcast.
- The request and values of the chime type setting of a wired doorbell.
- The effect of `ring.status`, the content and format of the chime ring
  plan, the members of `paired_device_list`, and whether `getRingStatus`
  is answered without the `chimeCtrl` component.
- The sign of the quick response error code (72102 or -72102).
- Whether `setLedStatus` accepts `auto`.
- The method names of the PIR sensitivity and clip writes, and the JSON
  type of the clip members.
- The `basic_info` members of a hybrid doorbell running wired and always
  on, and whether it then serves RTSP and ONVIF.
- Whether a TD21 or a D230 serves RTSP or ONVIF while awake, and the role
  of `batCamRtsp` and `noHubBatteryCam`.
- The ring announcements of a D260 on 1.6.8 and a D205 on 1.2.8 without a
  paired hub, and the last alarm of a D210.
- The DHCP host name of the TD series.
