# Camera alarm

This document covers the alarm of the devices that speak the camera dialect:
the Tapo cameras, mains powered (C100 to C720, TC40 to TC85) and battery or
solar powered (C400 series, C460), the Tapo doorbells, and the battery
cameras and doorbells paired with a camera hub (H200, H500), which the hub
relays. The alarm is the siren and the flashing light a camera sets off when
a detection fires, or on demand. This document describes its functions and
modes, its sounds (built-in and recorded by the user), its volume, duration
and light, its triggers and schedule, the manual start and stop, the reading
of its status, the requests behind each of them with their members and
values, the models and firmware quirks, and the entities the integration
gives it, with their status in version 0.0.1.

The detections that set off the alarm are described in
[detection.md](detection.md); the siren of the hubs themselves in
[../camera-hubs.md](../camera-hubs.md) and [../hubs.md](../hubs.md); the
white lamp and the status LED outside the alarm in
[image-and-light.md](image-and-light.md); the speaker volume in
[system.md](system.md). The request envelope, the native verbs and the error
codes are in [../../protocols/requests.md](../../protocols/requests.md).

## Overview

The alarm of a camera has two functions:

- **sound**: a siren or another alarm sound played by the speaker of the
  device; flat settings call it **siren**;
- **light**: a flashing light of the device (Unconfirmed: which lamp flashes
  on each model, the white lamp of the cameras that have one being the most
  likely).

It is used in two ways:

- **automatically**: when the alarm is on (`enabled` = `on`) and a detection
  listed as a trigger fires, the device plays its functions for the duration
  set, within the schedule of the alarm;
- **manually**: a start order sounds the alarm at once and a stop order ends
  it (Unconfirmed: whether a manual start needs the automatic alarm to be
  on).

Its settings are the functions used (the *mode*), the sound, the volume, the
duration, the kind of light, the triggers and the schedule. The Tapo app
edits all of them; they can also be read and written locally.

## Where the settings are read

The firmware generations keep the alarm settings in four places. A device
answers one or more of them; the first that answers, in this order, holds the
settings in use:

| Order | Method | Parameters | Answer | Devices |
|---|---|---|---|---|
| 1 | `getAlarmConfig` | `{"msg_alarm": {}}` | Flat settings at the top of the result | Battery powered cameras and doorbells, cameras and doorbells paired with a hub (C420 seen) |
| 2 | `getAlertConfig` | `{"msg_alarm": {"name": ["chn1_msg_alarm_info", "capability"], "table": ["usr_def_audio"]}}` | `msg_alarm.chn1_msg_alarm_info` (section), `msg_alarm.capability`, `msg_alarm.usr_def_audio` | Current firmware of mains powered cameras |
| 3 | `getAlertConfig` | `{"msg_alarm": {"name": ["chn1_msg_alarm_info"], "table": ["usr_def_audio"]}}` | Same, without the capabilities | Firmware that refuses the read when the capabilities are asked |
| 4 | `getLastAlarmInfo` | `{"msg_alarm": {"name": ["chn1_msg_alarm_info"]}}` | `msg_alarm.chn1_msg_alarm_info` | Older firmware (the same method with the `system` module reads the last detection, see [detection.md](detection.md#last-alert)) |

Hubs answer `getAlertConfig` with an empty object and have no camera alarm.
Each source is written its own way (see [Writing the settings](#writing-the-settings)).

Example answer of the flat read (C420 through a hub, firmware 1.2.17):

```json
{"enabled": "off", "alarm_mode": ["siren"], "siren_type": "Siren", "light_type": "flicker", "siren_volume": "normal", "siren_duration": 5}
```

Example answer of the section read with capabilities (values as read on
current cameras):

```json
{"msg_alarm": {
  "chn1_msg_alarm_info": {"enabled": "on", "alarm_mode": ["sound", "light"], "sound_alarm_enabled": "on", "light_alarm_enabled": "on", "alarm_type": "0", "light_type": "0", "alarm_volume": "high", "alarm_duration": "0"},
  "capability": {"alarm_duration_support": "1", "alarm_volume_support": "1", "alert_event_type_support": "1", "usr_def_audio_alarm_support": "1", "usr_def_audio_alarm_max_num": "5", "usr_def_audio_max_duration": "15", "usr_def_audio_type": "0", "usr_def_start_file_id": "8195", "alarm_func": ["sound", "light"]},
  "usr_def_audio": []}}
```

The integration reads all four (`ALARM_CONFIG`, `ALERT_CONFIG`,
`ALERT_CONFIG_BASIC` and `ALARM_INFO` in
`custom_components/tapo_kasa/client/catalog.py`) and takes the settings from
the first that answers, in the order of `ALARM_SOURCES` (`_alarm` in
`custom_components/tapo_kasa/select.py`). The flat read counts only when it
lists the functions (`alarm_mode` is a list); a section counts as soon as it
is answered. The last three reads are not sent to cameras paired with a
hub, which answer the flat read. A read the firmware refuses is held back and dropped
after 10 refusals (`custom_components/tapo_kasa/client/device.py`).

## Settings

### Members of the section `chn1_msg_alarm_info`

| Member | Values | Meaning |
|---|---|---|
| `enabled` | `on`, `off` | The automatic alarm is on |
| `alarm_mode` | List of `sound` and `light`, in any order | Functions the alarm plays. The device drops a list that names no function, so it is never written empty |
| `sound_alarm_enabled`, `light_alarm_enabled` | `on`, `off` | Flags of the two functions, kept next to `alarm_mode` by some firmware. Every reading shows them `on`, even for a function the list does not name; the list is the one that counts |
| `alarm_type` | Code of the sound as text (`"0"`, `"1"`, `"3"`...) | Sound played, see [Sounds](#sounds) |
| `light_type` | `"0"`, `"1"` | Kind of light, see [Light](#light) |
| `alarm_volume` | `low`, `normal`, `high` (`normal` and `high` seen) | Volume of the sound, when `alarm_volume_support` is `"1"` |
| `alarm_duration` | Seconds as text (`"0"` in every reading) | Duration of an alarm, when `alarm_duration_support` is `"1"`. Unconfirmed: the meaning of 0 (the default duration of the device, or until stopped) |

The section is named for the first lens (`chn1_`). Unconfirmed: whether a
multi-lens camera has a second section.

### Flat members (battery devices and hub children)

| Member | Values | Meaning |
|---|---|---|
| `enabled` | `on`, `off` | The automatic alarm is on |
| `alarm_mode` | List of `siren` and `light` | Functions the alarm plays; the sound function is named `siren` |
| `siren_type` | A name of `siren_type_list` (`"Siren"` seen) | Sound played |
| `siren_volume` | Word (`"normal"` seen) | Volume of the siren: the C420 behind a hub reports a word on firmware 1.2.17 and 1.4.2. Unconfirmed: the other words (the section uses `low`, `normal`, `high`) and whether some firmware sends a number |
| `siren_duration` | Integer seconds (`5` seen on the C420 behind a hub) | Duration of an alarm. Unconfirmed: its range |
| `light_type` | A name of `light_type_list` (`"flicker"` seen) | Kind of light, see [Light](#light) |

Some firmware names the volume and the duration `alarm_volume` and
`alarm_duration` in the flat settings; the integration reads either name
(`_FLAT_ALARM_VOLUME` and `_FLAT_ALARM_DURATION` in
`custom_components/tapo_kasa/number.py`). Unconfirmed: which models use
these names.

### Capabilities (`msg_alarm.capability`)

| Member | Values seen | Meaning |
|---|---|---|
| `alarm_func` | `["sound", "light"]` | Functions the alarm has. Only some models report it; a camera without a light lists `["sound"]` (Unconfirmed: no capture of such a camera) |
| `alarm_volume_support` | `"1"` | The section has `alarm_volume` |
| `alarm_duration_support` | `"1"` | The section has `alarm_duration` |
| `alert_event_type_support` | `"1"` | The device keeps the list of the alarm triggers (see [Triggers](#triggers)) |
| `usr_def_audio_alarm_support` | `"1"` | The alarm can play sounds recorded by the user |
| `usr_def_audio_alarm_max_num` | `"2"`, `"5"`, `"15"` | Number of user sounds the device keeps |
| `usr_def_audio_max_duration` | `"15"` | Longest user sound, in seconds |
| `usr_def_audio_type` | `"0"` | Format of the user sounds. Unconfirmed: meaning |
| `usr_def_start_file_id` | `"8195"` | Identifier of the first user sound |

## Writing the settings

Each source has its own write:

| Source | Write | Form |
|---|---|---|
| Flat settings | `setAlarmConfig` | `{"msg_alarm": {<members that change>}}`, flat members under `msg_alarm` |
| Section, current firmware | `setAlertConfig` | `{"msg_alarm": {"chn1_msg_alarm_info": {<section>}}}` |
| Section, older firmware | Native verb `set` | `{"method": "set", "msg_alarm": {"chn1_msg_alarm_info": {<section>}}}`, the module next to the verb, outside any batch |

Examples:

```json
{"method": "setAlarmConfig", "params": {"msg_alarm": {"enabled": "on", "alarm_mode": ["siren", "light"]}}}
```

```json
{"method": "setAlertConfig", "params": {"msg_alarm": {"chn1_msg_alarm_info": {"enabled": "on", "alarm_mode": ["sound"], "sound_alarm_enabled": "on", "light_alarm_enabled": "off", "alarm_type": "0", "light_type": "0", "alarm_volume": "high", "alarm_duration": "0"}}}}
```

The integration writes a section whole, the members read at the last refresh
with the change applied, so that no member falls back to a default; the flat
settings are written member by member (`_alarm_write` in
`custom_components/tapo_kasa/select.py`, `_alarm_numbers` in
`custom_components/tapo_kasa/number.py`). Unconfirmed: whether the firmware
resets the members a partial section write leaves out (a write of
`enabled` alone followed by a read would tell).

A write of the alarm settings of a C420 through its hub (firmware 1.4.2) is
refused with error 66507 when it is wrapped in `msg_alarm` and names the
sound function `sound`; the camera reports its functions flat, with the word
`siren`. The refusal comes from the word: the same write wrapped in
`msg_alarm` that names the function `siren` is accepted. The integration
keeps the word of the device (`siren`) and wraps the flat write in
`msg_alarm`.

With the privacy mode on, the alarm is refused with -64324 (see
[Manual start and stop](#manual-start-and-stop)).

## Mode

The mode is the set of functions the automatic alarm plays.

| Mode | Section write | Flat write |
|---|---|---|
| Off | `"enabled": "off"`, `alarm_mode` kept | `"enabled": "off"`, `alarm_mode` kept |
| Sound | `"enabled": "on"`, `"alarm_mode": ["sound"]` | `"enabled": "on"`, `"alarm_mode": ["siren"]` |
| Light | `"enabled": "on"`, `"alarm_mode": ["light"]` | `"enabled": "on"`, `"alarm_mode": ["light"]` |
| Sound and light | `"enabled": "on"`, `"alarm_mode": ["sound", "light"]` | `"enabled": "on"`, `"alarm_mode": ["siren", "light"]` |

When the section has the flags `sound_alarm_enabled` and
`light_alarm_enabled`, they are written with the mode (`on` for a function
used, `off` otherwise). When the alarm is switched off while `alarm_mode` is
empty, both functions are named, since the device drops a list that names no
function. A camera that reports `alarm_func` offers only the modes made of
the functions it lists.

**Integration.** The `alarm_mode` select (`TapoKasaAlarmMode` in
`custom_components/tapo_kasa/select.py`) reads the mode with
`_alarm_mode_option` (off when `enabled` is `off`; otherwise the functions
named, `siren` counting as sound; no option for a list that names none),
writes it with `_alarm_mode_changes` (the sound function keeps the word the
device uses: `sound` when listed, `siren` when listed or when the settings
have `siren_type`) and offers the modes `_alarm_mode_choices` allows.
Status: **Implemented**.

## Sounds

### Built-in sounds

Current firmware lists its built-in sounds:

| Direction | Method | Parameters | Answer |
|---|---|---|---|
| Read | `getAlertTypeList` | `{"msg_alarm": {"name": "alert_type"}}` | `msg_alarm.alert_type.alert_type_list` |

| Sounds listed | Models |
|---|---|
| `["Siren", "Emergency", "Red Alert"]` | C101, C220, C225, C325WB, C460, C520WS, C720, TC40 |
| `["Siren", "Tone"]` | C110, C210 hardware 1.0 and 2.0, D130 |

The section selects the sound by a code in `alarm_type`, a number as text:

| Code | Sound |
|---|---|
| `"0"` | The first listed sound (the siren) |
| `"1"` | The second sound of a camera without a list (the tone); some cameras that list their sounds report it for their second listed sound |
| `"3"`, `"4"`, ... | The second, third... listed sounds |
| `usr_def_start_file_id` and above (`"8195"`...) | The sounds recorded by the user |

Cameras that list no sound have two: code `"0"` (siren) and `"1"` (tone).
Unconfirmed: the code of each listed sound beyond the first on every model,
and the use of code `"2"`; a read of `alarm_type` after choosing each sound
in the Tapo app would confirm them.

The flat settings name the sound instead of coding it:

| Direction | Method | Parameters | Answer |
|---|---|---|---|
| Read | `getSirenTypeList` | `{"msg_alarm": {}}` | Flat `siren_type_list`, such as `["Siren", "Tone", "Red Alert"]` (C420 through a hub, firmware 1.2.17) |
| Write | `setAlarmConfig` | `{"msg_alarm": {"siren_type": "Tone"}}` | |

### Sounds recorded by the user

A device whose capabilities report `usr_def_audio_alarm_support` = `"1"`
keeps up to `usr_def_audio_alarm_max_num` sounds of at most
`usr_def_audio_max_duration` seconds, recorded or imported in the Tapo app.
They are listed by the table `usr_def_audio` of the `getAlertConfig` read,
each item an object with an `id` and a `name`, either as it is or wrapped in
an object of its own (`{"usr_def_audio_1": {"id": "8195", "name": "..."}}`).
Their identifiers start at `usr_def_start_file_id` (`"8195"`), and the alarm
plays one when `alarm_type` holds its identifier. The table was empty in
every reading. Unconfirmed: the exact shape of the items and the request that
uploads a sound (the Tapo app records it; no local upload request is known).

A sound can be previewed:

| Action | Method | Parameters |
|---|---|---|
| Play a sound | `testUsrDefAudio` | `{"msg_alarm": {"test_usr_def_audio": {"force": "1", "id": "8195"}}}` |
| Stop it | `testUsrDefAudio` | `{"msg_alarm": {"test_usr_def_audio": {"action": "stop"}}}` |

**Integration.** The `alarm_sound` select offers every sound the device
names, with its wire form (`_alarm_sounds` in
`custom_components/tapo_kasa/select.py`): for flat settings the names of
`siren_type_list`, written as `siren_type`; for a section, the listed sounds
coded `"0"`, then `"3"` and up (`_ALARM_SOUND_SHIFT`), or the two sounds
`siren` and `tone` (codes `"0"` and `"1"`, `_LEGACY_ALARM_SOUNDS`) when the
camera lists none, followed by the user sounds under their own identifiers.
A reading of `"1"` on a camera that lists its sounds stands for `"3"`
(`_ALARM_SOUND_ALIASES`). A name shared by two sounds is followed by its
identifier so that both can be chosen (`_labelled`). Since the list comes
from the device, at most the first 64 sounds are offered, and any label longer than 255 characters (the longest state Home Assistant keeps) is left out; a list cut either way is logged once at debug level (`_offered` in `custom_components/tapo_kasa/entity.py`). The sound is written
with the whole section like the mode. Status: **Implemented**. The `siren`
entity sends the preview as its last order (see
[Manual start and stop](#manual-start-and-stop)); a preview of a chosen
sound and the upload of user sounds are **Not implemented**.

## Volume

| Source | Member | Values |
|---|---|---|
| Section | `alarm_volume` | `low`, `normal`, `high`, when `alarm_volume_support` is `"1"` |
| Flat | `siren_volume` (or `alarm_volume`) | Word (`"normal"` seen on the C420 behind a hub) |

**Integration.** The `siren_volume` number, a slider from 1 to 10
(`_alarm_numbers` in `custom_components/tapo_kasa/number.py`), reads a word
as 1 (`low`), 5 (`normal`) or 10 (`high`) (`_ALARM_VOLUME_WORDS`) and writes
it back as a word: up to 3 `low`, up to 7 `normal`, above `high`
(`_alarm_volume_wire`). A volume read as a number is written as a number in
the JSON type read. The section entity exists only while no flat volume is
reported and the capability is not `"0"` (`_alert_applies`). Status:
**Implemented**.

## Duration

| Source | Member | Values |
|---|---|---|
| Section | `alarm_duration` | Seconds as text, `"0"` in every reading, when `alarm_duration_support` is `"1"` |
| Flat | `siren_duration` (or `alarm_duration`) | Integer seconds (`5` seen on the C420 behind a hub) |

**Integration.** The `siren_duration` number, a box in seconds: 1 to 300 for
flat settings, 0 to 300 for the section, where 0 is the value the cameras
store unless told otherwise (`_alarm_numbers` in
`custom_components/tapo_kasa/number.py`). The value is written in the JSON
type read. Status: **Implemented**. Unconfirmed: the range each firmware
accepts.

## Light

The kind of light is `light_type`: a code in the section, `"0"` or `"1"`,
and a name of `light_type_list` in the flat settings. Some devices list their
kinds:

| Direction | Method | Parameters | Answer |
|---|---|---|---|
| Read | `getLightTypeList` | `{"msg_alarm": {}}` | Flat `light_type_list`, such as `["flicker"]` (D230 and C420 through a hub) |

In the flat settings of the C420 behind a hub, `light_type` is the word
`"flicker"`, the only item of its `light_type_list`. Unconfirmed: the
meaning of the codes `"0"` and `"1"` of the section (`"1"` on most models,
`"0"` on the C101 and the C325WB with 1.4.4) and whether a code indexes
`light_type_list`.

**Integration.** The kind of light is kept as read when the section is
written, and is neither shown nor changed: **Not implemented**.

## Triggers

Firmware that reports `alert_event_type_support` = `"1"` keeps the list of
the detections that set off the automatic alarm:

| Direction | Method | Parameters |
|---|---|---|
| Read | `getAlertEventType` | `{"msg_alarm": {"table": "msg_alarm_type"}}` |
| Write | `setAlertEventType` | `{"msg_alarm": {"msg_alarm_type": [{"name": "motion", "enabled": "on"}, {"name": "people", "enabled": "off"}]}}` |

The answer `msg_alarm.msg_alarm_type` is a list of `{"name", "enabled"}`
items (`motion` and `people` seen). The write takes the whole list back, each
item reduced to its name and position; an unknown name is refused. The
details, and the switches the integration gives each trigger
(`alarm_trigger`, `alarm_trigger_motion`, `alarm_trigger_person`, disabled by
default, **Implemented**), are in [detection.md](detection.md#alarm-triggers).

## Schedules

The automatic alarm sounds only within its schedule.

| Direction | Method | Parameters | Answer |
|---|---|---|---|
| Read | `getAlertPlan` | `{"msg_alarm_plan": {"name": "chn1_msg_alarm_plan"}}` | `msg_alarm_plan.chn1_msg_alarm_plan` |
| Read | `getAlarmPlan` | `{"msg_alarm_plan": {}}` | Flat form of battery devices and hub children |

The C100, C101, C110, C200, C210, C220, C225, C320WS hardware 2.0, C325WB,
C460, C520WS, C720, D130, TC40, TC65, TC70 and TD21 answer `getAlertPlan`,
the battery devices C460 and TD21 included; no answer of the D230 behind its hub is known. The
read does not depend on the `alert` component: the D130 and the TD21 answer
it without announcing that component.

The section holds `enabled` (`on`, `off`) and `alarm_plan_1`, a text
`"HHMM-HHMM,<days>"`: a start and an end time (`"0000-0000"` for the whole
day, `"1800-0700"` for a night that runs past midnight) and a mask of the
days (`127` for every day), such as
`{"chn1_msg_alarm_plan": {"alarm_plan_1": "0000-0000,127", "enabled": "off"}}`.
The flat `getAlarmPlan` answer of the C420 behind a hub is
`{"enabled": "off", "alarm_plan": "0000-0000,127"}`, with the period under
`alarm_plan` instead of `alarm_plan_1`. Unconfirmed: the order of the day
bits (bit 0 for Sunday or for Monday), whether `alarm_plan_2` and more exist
for several periods, and the write method (`setAlertPlan` is the most
likely); a capture of the Tapo app saving a schedule would confirm them.

**Integration.** The schedule is neither read nor written: **Not
implemented**.

## Manual start and stop

A camera sounds its alarm on demand with a native `do` order, sent outside
any batch, the module next to the verb:

```json
{"method": "do", "msg_alarm": {"manual_msg_alarm": {"action": "start"}}}
```

```json
{"method": "do", "msg_alarm": {"manual_msg_alarm": {"action": "stop"}}}
```

The alarm then plays its functions for its duration, unless stopped. The
C720 announces the component `manualAlarm` (version 1); other cameras accept
the order without announcing it. Unconfirmed: the list of the models that
accept it.

Some firmware (TC46 with 1.1.10) takes the order under `manual_alarm`
instead, `"stop"` stopping it:

```json
{"method": "do", "msg_alarm": {"manual_alarm": {"action": "start"}}}
```

The answer of a start is `{"timer": 30}`: the alarm stops by itself after
about 30 seconds.

The cameras that report the status of their alarm (see
[Status](#status)), and the cameras paired with a hub, are switched by their
status instead:

```json
{"method": "setSirenStatus", "params": {"msg_alarm": {"status": "on"}}}
```

Known refusals:

| Device | Firmware | Behaviour |
|---|---|---|
| Cameras paired with a hub | All | The hub relays no `do` order: the manual order has no effect; the status write works |
| TC46 | 1.1.10 | Refuses `manual_msg_alarm` with -40106 and takes `{"method": "do", "msg_alarm": {"manual_alarm": {"action": "start"}}}` (`"stop"` to stop), answered with `{"timer": 30}`: the alarm stops by itself after about 30 seconds. `setSirenStatus`, `getAlarmConfig`, `getSirenStatus` and `getSirenTypeList` are refused with -40210, while `getAlertConfig` without the capabilities answers |
| C320WS | Some firmware | Unconfirmed: refuses the manual order, the status write and the sound preview (-40106, -40210), and the Tapo app has no manual siren for it; a diagnostics file and a capture of the Tapo app would confirm it |
| Cameras with a privacy mode | All | With the privacy mode on, the alarm is refused with -64324 |

**Integration.** The `siren` entity (camera description of `CAMERA_SIRENS`
and `TapoKasaCameraSiren` in `custom_components/tapo_kasa/siren.py`) turns
the alarm on and off (`_async_sound`):

1. When the device reports the status of its alarm, or is a camera paired
   with a hub, it writes the status (`setSirenStatus`, `{"msg_alarm":
   {"status": "on" | "off"}}`) and reads the device again.
2. Otherwise it tries the orders of `_ORDERS` in turn (`_async_order`) and
   stops at the first one the camera takes: the manual `do` order in the
   form `manual_alarm`, then in the form `manual_msg_alarm` (`_MANUAL_FORMS`,
   both sent outside any batch through `async_native`), then the status
   write, then the preview of the stored alarm sound (`testUsrDefAudio`,
   `{"force": "1", "id": <code>}` to start and `{"action": "stop"}` to stop).
   The code of the preview is the `alarm_type` of the alarm section
   (`_alarm_sound`), or `"0"` (`_FIRST_SOUND`) when the camera stores a name
   or nothing.
3. Only a plain refusal (`_REFUSALS`: `TapoKasaDeviceError` itself,
   `TapoKasaMethodError` or `TapoKasaInvalidParamsError`) leads to the next
   order. A failure of the connection, of the credentials or of the hub that
   relays the order is raised at once, since the next order would fail the
   same way.
4. An order refused as unsupported (`TapoKasaMethodError` or
   `TapoKasaInvalidParamsError`, `_UNSUPPORTED`) is remembered by the
   entity, in memory, and not sent again until the firmware version of the
   device changes or the entry is reloaded, which builds the entity again
   with nothing remembered. When every order
   is refused, the first refusal is raised; when every order was refused as
   unsupported before, nothing is sent and the action fails with
   `unsupported_setting`.
5. The device is read again after the order.

The siren of a camera or a doorbell takes no tone, volume or duration
parameter (features `TURN_ON` and `TURN_OFF` only): they are settings of the
device, which it would store as new values; they are shown by the
`alarm_sound` select and the `siren_volume` and `siren_duration` numbers.

A camera that does not report the status of its alarm, such as the TC46,
shows an assumed state that follows the orders it took (`_async_follow_order`):

- a start answered with a whole number of seconds from 1 to 6000 in
  `timer` (`_LONGEST_TIMER`) shows the siren on for that time plus 1 second
  (`_END_MARGIN`), then off;
- a start answered without a usable `timer` shows an unknown state;
- a stop after a start that told its time shows the siren off at once, and
  a stop after any other start leaves the state unknown;
- the state stays marked as assumed throughout.

Status: **Implemented**. Unconfirmed: whether
a camera that does not know the `manual_alarm` form answers with a refusal
rather than taking it without sounding.

## Status

| Direction | Method | Parameters | Answer |
|---|---|---|---|
| Read | `getSirenStatus` | `{"msg_alarm": {}}` | Flat `{"status": "off", "time_left": 0}`, or `{"status": "off"}` without `time_left` (C420 through a hub, firmware 1.2.17) |

`status` is `off` while silent and anything else (`on`) while sounding;
`time_left` is the number of seconds the alarm still sounds, 0 when silent.
Cameras paired with a hub and some cameras answer it; the others report
nothing while their alarm sounds. Unconfirmed: which mains powered models
answer it, and whether a camera that leaves `time_left` out while silent
reports it while its alarm sounds.

**Integration.** The `siren` entity is on while `status` is not `off`
(`TapoKasaSirenEntityDescription.sounding`). When the device does not report
the status, the state is unknown and marked as assumed. While the alarm
sounds, the device is read again `time_left` + 1 seconds later
(`_END_MARGIN`), so the siren turns off when the alarm ends by itself. The
siren entity exists as soon as one of the four alarm reads answers (the
query `ALARM_CONFIG` with the other sources of `ALARM_SOURCES` as
fallbacks). An automatic alarm set off by a detection is seen only on
devices that report the status, at the next refresh; on the others the
detection sensors of [detection.md](detection.md) are the signal to use.
Status: **Implemented**. The remaining time is not exposed as an entity:
**Not implemented**.

## Hub siren

The camera hubs (H200, H500) have a siren of their own, with the module
`siren` instead of `msg_alarm`: `getSirenStatus`, `getSirenConfig` and
`getSirenTypeList` with `{"siren": {}}`, `setSirenStatus` with
`{"siren": {"status": "on" | "off"}}` and `setSirenConfig` with
`{"siren": {"siren_type", "volume", "duration"}}`. Unconfirmed: the volume
accepts 0 to 10 and the duration 0 to 6000 seconds. The H200 lists 19
sounds. It is
described in [../camera-hubs.md](../camera-hubs.md). The integration gives it
the same `siren` entity (hub description of `CAMERA_SIRENS`), the
`siren_sound` select and the `siren_volume` (1 to 10) and `siren_duration`
(1 to 6000 s) numbers. The siren of a hub takes a tone among the sounds of
`getSirenTypeList`, a volume and a duration: those given become the stored
settings of the hub, written with `setSirenConfig` in a request of their own
before `setSirenStatus` starts the siren (`_settings`). The volume level 0 to
1 maps to the steps 1 to 10, each step standing for a tenth of the levels
(`hub_volume`); a level of 0 is refused (`siren_volume_zero`), as is a
duration outside 1 to 6000 seconds (`siren_duration_range`), and a sound the
hub refuses is reported as `unknown_tone`. The tones offered are at most the
first 64 names of `getSirenTypeList`, without any name longer than 255
characters, as for the `siren_sound` select (`_offered` in
`custom_components/tapo_kasa/entity.py`). The volume is written as a
number when the hub reports it as one, otherwise as a text. A hub gives nothing usable to the camera alarm reads (it answers
`getAlertConfig` with an empty object) and no camera answers the hub reads,
so the two never meet on one device.

## Models and firmware quirks

**Component.** `alert`, announced by the C100, C101, C110, C200, C210, C220,
C225, C325WB, C460, C520WS, C720, TC40, TC65 and TC70. The D130 doorbell
answers the alarm reads without announcing it; the other doorbells and the
hubs do not list it. The integration does not gate the alarm reads on the
component: it sends them to every camera and doorbell (`LENSED_KINDS`) and
keeps the ones answered.

| Device | Firmware | Quirk |
|---|---|---|
| C520WS hardware 2.0 | 1.2.6 | Unconfirmed: `getLastAlarmInfo`, `getAlarmConfig` and `getSirenTypeList` fail, while `getAlertTypeList` lists three sounds (`Siren`, `Emergency`, `Red Alert`) and `getAlertConfig` holds the settings; a diagnostics file of that firmware would confirm it |
| C100 hardware 5.0 | 1.5.7 | Unconfirmed: `getLastAlarmInfo` with `msg_alarm` fails with -40210, while `getAlertConfig` works; a diagnostics file of that firmware would confirm it |
| Some cameras | Various | `getAlarmConfig` fails with -40210 (the section reads hold the settings) |
| C320WS | Some firmware | Unconfirmed: no manual alarm, see [Manual start and stop](#manual-start-and-stop) |
| TC46 | 1.1.10 | The manual order `manual_msg_alarm` is refused with -40106 and `manual_alarm` works, see [Manual start and stop](#manual-start-and-stop) |
| C420 through a hub | 1.2.17, 1.4.2 | Flat settings with the word `siren`, the volume as a word; a write wrapped in `msg_alarm` naming the function `sound` is refused with 66507 (1.4.2), the same write naming `siren` is accepted |
| Hubs (H200, H500) | All | `getAlertConfig` answers an empty object |
| Every section | All | `sound_alarm_enabled` and `light_alarm_enabled` read `on` whatever the mode; the order of `alarm_mode` is not stable |
| Every section | All | `alarm_duration` reads `"0"` unless set |
| Every capture | All | The table `usr_def_audio` is empty |

## Integration summary

Entities of the alarm of a camera or doorbell in version 0.0.1. The setting
entities have the `config` entity category; the platforms set
`PARALLEL_UPDATES` to 1.

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Alarm on and off, manual start and stop | `siren` | `siren` (Siren) | Camera description of `CAMERA_SIRENS`, `TapoKasaCameraSiren`, `_async_order`, `_ORDERS` in `custom_components/tapo_kasa/siren.py` | Implemented; assumed state on devices that do not report their status, on for the `timer` a start answers; no tone, volume or duration parameter |
| Mode of the automatic alarm | `select` | `alarm_mode` (Alarm mode: Off, Sound, Light, Sound and light) | `alarm_mode` of `SELECTS`, `_alarm_mode_option`, `_alarm_mode_changes`, `_alarm_mode_choices` in `custom_components/tapo_kasa/select.py` | Implemented |
| Sound | `select` | `alarm_sound` (Alarm sound; the options are the names the device lists, or Siren and Tone) | `alarm_sound` of `SELECTS`, `_alarm_sounds`, `_alarm_sound_option`, `_alarm_sound_choices` | Implemented |
| Volume | `number` | `siren_volume` (Siren volume), slider 1 to 10 | Camera descriptions of `siren_volume` built by `_alarm_numbers` in `custom_components/tapo_kasa/number.py` | Implemented |
| Duration | `number` | `siren_duration` (Siren duration), seconds | Camera descriptions of `siren_duration` built by `_alarm_numbers` | Implemented |
| Triggers | `switch` | `alarm_trigger_motion`, `alarm_trigger_person`, `alarm_trigger` (Alarm on {member}) | `alarm_trigger` of `SWITCHES` in `custom_components/tapo_kasa/switch.py` | Implemented, disabled by default |
| Kind of light | none | none | none | Not implemented |
| Schedule | none | none | none | Not implemented |
| User sounds: upload and preview | none | none | none | Not implemented (the user sounds already on the device can be chosen) |
| Remaining time of a sounding alarm | none | none | none | Not implemented (used only to plan a refresh) |
| Second lens of a multi-lens camera | none | none | none | Not implemented (its existence is Unconfirmed) |

The select and number entities write the settings through the source that
holds them (see [Writing the settings](#writing-the-settings)): the method of
the description (`setAlertConfig` under `ALARM_SECTION`) for current
firmware, `setAlarmConfig` for flat settings, and the native `set` verb for
older firmware (`_legacy_alarm`, `native_fn`). Each entity is created only
when the device reports the value it shows.

## Unconfirmed points

- Which lamp flashes for the light function on each model; whether a manual
  start needs the automatic alarm to be on.
- The meaning of an `alarm_duration` of 0, the duration and volume ranges
  each firmware accepts, and the words of the flat `siren_volume` besides
  `normal`.
- Which models name the flat volume and duration `alarm_volume` and
  `alarm_duration`.
- Whether a multi-lens camera has a second alarm section.
- Whether the firmware resets the members a partial section write leaves out.
- The codes of the listed sounds beyond the first, and the use of code `"2"`.
- The shape of the `usr_def_audio` items and the upload of user sounds.
- The meaning of `usr_def_audio_type` and of the `light_type` codes of the
  section, and whether a code indexes `light_type_list`.
- Whether a camera without a light reports `alarm_func` as `["sound"]`.
- The order of the day bits of the alarm plan, the existence of more than one
  period, and the write method.
- The models that accept the manual `do` order without the `manualAlarm`
  component.
- Which mains powered models answer `getSirenStatus`.
