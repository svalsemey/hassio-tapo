# Camera detections

This document covers the detection features of the devices that speak the
camera dialect: the Tapo cameras, mains powered (C100 to C720, TC40 to TC85)
and battery or solar powered (C400 series, C460), the Tapo doorbells (D130,
D225, D230, D235, TD21 and the others listed in
[../doorbells.md](../doorbells.md)), and the battery cameras and doorbells
paired with a camera hub (H200, H500), which the hub relays. For each
detection it tells what it does, the component that announces it, the
requests that read and write its settings with their members, value ranges
and encodings, its link to the alarm and to the notifications, the models and
firmware where it exists with their quirks, and the entities the integration
gives it, with their status in version 0.0.1.

The alarm a detection can set off (siren and light) is described in
[alarm.md](alarm.md). The tracking of a detected target by the pan and tilt
motor is in [ptz.md](ptz.md), the image settings in
[image-and-light.md](image-and-light.md), the recordings a detection starts in
[storage-and-recordings.md](storage-and-recordings.md), and the PIR sensor and
wake-up of battery devices also in [power.md](power.md). The wire protocol of
the live events is in [../../protocols/events.md](../../protocols/events.md),
the request envelope and the error codes in
[../../protocols/requests.md](../../protocols/requests.md). The Kasa cameras
of the IOT camera dialect are out of scope here (see [README.md](README.md)).

## Overview

A detection is an analysis the firmware of the device runs continuously:

- on the picture: motion, person, vehicle, pet, tamper (lens covered or
  moved), line crossing, area intrusion, package delivered or picked up;
- on the sound picked up by the microphone: baby cry, dog bark, cat meow,
  glass break;
- on a passive infrared sensor (PIR), on battery powered devices, which sleep
  until the sensor wakes them.

When a detection fires, the device can, depending on its settings:

- record a clip on its memory card or in the cloud (event recording, see
  [storage-and-recordings.md](storage-and-recordings.md));
- notify the Tapo app (push notification, with a picture when rich
  notifications are on);
- set off its alarm, siren and light, when the detection is among the alarm
  triggers (see [alarm.md](alarm.md));
- turn the pan and tilt motor towards the target (smart tracking, see
  [ptz.md](ptz.md));
- publish an ONVIF event, on mains powered devices;
- update the time of its last alarm.

Each detection has its own settings: whether it is enabled, its sensitivity,
and for some of them a region, a schedule or a line. The device keeps them
and the Tapo app edits them; every one of them can also be read and written
locally with the requests below.

### Sources of detection information

| Source | What it tells | Devices | Delay | Integration |
|---|---|---|---|---|
| Settings reads (`getDetectionConfig`, `getPersonDetectionConfig`, ...) | Whether each detection is enabled, its sensitivity | Every device of the camera dialect | Read at each refresh: 30 s on mains devices, 600 s on battery devices | Implemented: `switch`, `select`, `number` |
| ONVIF pull-point events | Start and end of motion, person, vehicle, pet, line crossing, intrusion, tamper, package | Mains powered cameras and doorbells, with the camera account | About one second | Implemented: `binary_sensor` |
| `getLastAlarmInfo` (`system.last_alarm_info`) | Time of the last detection | Cameras and doorbells, including battery cameras and hub children (battery doorbells do not update it) | Read at each refresh | Implemented: `sensor` `last_alert` |
| `searchDetectionList` (playback index) | History of the detections, with their type | Devices with a memory card | Once the clip is written | Not implemented |
| Discovery answer on UDP 20004 (`last_alarm_time`) | Time of the last alarm of a sleeping device | Battery powered devices | When asked | Not implemented |

Details of each source are in [Detection events](#detection-events).

## Common request pattern

### Reading and writing a detection

Every detection has a read method and a write method of the camera dialect,
sent inside a `multipleRequest` batch (see
[../../protocols/requests.md](../../protocols/requests.md)). The read names a
module and the section wanted:

```json
{"method": "getDetectionConfig", "params": {"motion_detection": {"name": ["motion_det"]}}}
```

The answer nests the section under its module:

```json
{"motion_detection": {"motion_det": {"enabled": "on", "sensitivity": "medium", "digital_sensitivity": "50"}}}
```

Members whose name starts with a dot (such as `.name` or `.type`) are
metadata of the firmware and carry no setting. Every value is a JSON string:
`"on"` and `"off"` for a flag, decimal digits in a string for a number.

The write sends the same module and section with the members that change:

```json
{"method": "setDetectionConfig", "params": {"motion_detection": {"motion_det": {"enabled": "off"}}}}
```

A member left out keeps its value, so a detection is switched by writing
`enabled` alone. Two exceptions are known: the motion detection of a camera
paired with a hub wants its sensitivity in every write (see
[Motion detection](#motion-detection)), and the list of alarm triggers is
always written whole (see [Alarm triggers](#alarm-triggers)). A write the
firmware does not accept is refused with a negative error code (see
[../../protocols/requests.md](../../protocols/requests.md)). Unconfirmed:
whether a firmware ignores or refuses a member it does not know; a write of a
made-up member to each model would tell.

A camera paired with a hub (H200, H500) is read and written through the hub,
the request wrapped in the relay of the hub (`controlChild`, see
[../../protocols/requests.md](../../protocols/requests.md) and
[../camera-hubs.md](../camera-hubs.md)). The methods and payloads are the
same as for a camera reached directly. A write to a child the hub reports
offline is not sent: the integration refuses it locally with
`TapoKasaChildOfflineError` (`custom_components/tapo_kasa/client/device.py`).

### Multi-lens cameras

A camera with two lenses (see [README.md](README.md) for the models) keeps
the motion, person, vehicle, pet, tamper and line crossing settings once per
lens. The read adds the list of the lenses wanted, `chn_id`, next to the
section name:

```json
{"method": "getDetectionConfig", "params": {"motion_detection": {"name": ["motion_det"], "chn_id": [1, 2]}}}
```

The answer renames the section with the suffix `_chn` and keys it by the lens
number as text:

```json
{"motion_detection": {"motion_det_chn": {"1": {"enabled": "on", "sensitivity": "medium", "digital_sensitivity": "50"}, "2": {"enabled": "off", "sensitivity": "high", "digital_sensitivity": "80"}}}}
```

The write uses the same form, for one lens:

```json
{"method": "setDetectionConfig", "params": {"motion_detection": {"chn_id": [1], "motion_det_chn": {"1": {"enabled": "off"}}}}}
```

The sound detections (baby cry, dog bark, cat meow, glass break) have a
single microphone and no per-lens form. The lens numbers are those the
camera lists with `getAllChnInfo` (`{"system": {"table": "chn_info"}}`, see
[README.md](README.md)).

The integration reads the per-lens form for the six detections above (they
are the detection reads of `LENS_QUERIES` in
`custom_components/tapo_kasa/client/catalog.py`), keeps the settings of the
main lens (lens 1 when listed, otherwise the first listed lens) and writes
the main lens only, in the per-lens form, when the camera lists two lenses or
more (`TapoKasaWriteEntityDescription.request` and `main_lens` in
`custom_components/tapo_kasa/entity.py`, `lens_params` and `section_params`
in `custom_components/tapo_kasa/client/catalog.py`). The detections of the
second lens are therefore **Partially implemented**: their settings are
neither shown nor written.

### Sensitivity

Two encodings of the sensitivity coexist on the same device:

| Detections | Members | Encoding |
|---|---|---|
| Motion (`motion_det`), baby cry (`bcd`), tamper (`tamper_det`) | `sensitivity` and `digital_sensitivity` | `sensitivity` is a word, `low`, `medium` or `high`; `digital_sensitivity` is a number from 0 to 100 as text |
| Person, vehicle, pet, dog bark, cat meow, glass break, package | `sensitivity` | A number from 0 to 100 as text (package: 1 to 100) |

The Tapo app shows three levels, *Low*, *Normal* and *High*. On the wire the
middle level is the word `medium`, never `normal`. The firmware does not
derive the word from the number nor the number from the word, and readings
of the motion detection show them disagreeing on some firmware:
`digital_sensitivity` `"60"` with `high` on a C220 with 1.2.2, `"50"` with
`high` on a C210 hardware 1.0 with 1.4.7, while `"60"` goes with `medium` on
most current firmware, `"30"` with `low` on a D230 paired with a hub and
`"80"` with `high` on a C101 and a C325WB with 1.4.4. The tamper detection
reads `medium`/50 and `low`/20. The person, vehicle and pet detections read
`"60"` on most current firmware and `"50"` on a C210 hardware 2.0 with 1.4,
and the person detection of a C101 and of a C325WB with 1.4.4 reads `"80"`.
The word is what the Tapo app shows. Battery cameras (C460) and battery
doorbells (TD21) also report a third member, `det_sensitivity` (`"70"`
seen), next to the motion sensitivity.

Unconfirmed: which numbers the current Tapo app writes for each level on
each firmware (20, 50 and 80, or 30, 60 and 80), and the values a device
holds before any change; which of the word and the number the motion
detection uses when they disagree; the meaning of `det_sensitivity`. A
capture of the Tapo app changing the level, and a test at a fixed distance
with a word and a number that disagree, would tell.

How the integration maps the levels (`custom_components/tapo_kasa/const.py`,
`custom_components/tapo_kasa/select.py`, `custom_components/tapo_kasa/number.py`):

| Reading | Integration level |
|---|---|
| Word `low`, `medium`, `high` | The level of the same name (`_level_of_word`) |
| Number 0 to 33 / 34 to 66 / 67 to 100 | Low / medium / high (`_level_of_number`); a number above 100 or not a number shows no level. The `"60"` most current firmware reads shows as medium |

Picking the level a sensitivity select already shows writes nothing
(`keep_shown`, on the motion, person, vehicle, pet, baby cry, dog bark, cat
meow, glass break and tamper levels): the `"60"` a device holds, shown as
medium, is not replaced by the `"50"` of the medium level unless another
level is picked.

| Writing | Wire values |
|---|---|
| Motion level | `{"sensitivity": "<word>", "digital_sensitivity": "20" \| "50" \| "80"}` (`_MOTION_SENSITIVITIES`) |
| Baby cry and tamper level | `{"sensitivity": "<word>"}` (`_SENSITIVITY_WORDS`) |
| Person, vehicle, pet, dog bark, cat meow, glass break level | `{"sensitivity": "20" \| "50" \| "80"}` (`SENSITIVITY_NUMBERS`) |
| Motion digital sensitivity | `{"digital_sensitivity": <1 to 100>}`, in the JSON type read (text on every known firmware) |

### Regions, lines and schedules

Most cameras announce the component `detectionRegion` (version 2): the
motion and smart detections can be limited to regions of the picture drawn in
the Tapo app. A camera paired with a hub reports the regions of its motion
detection as a list, `motion_detection.region_info`, empty when no region is
drawn. Unconfirmed: the requests that read and write the regions, the
coordinate system (the scale of the picture the points refer to) and the
number of regions and points allowed; a capture of the Tapo app saving a
region would confirm them.

The line crossing detection has a line and a schedule (see
[Line crossing detection](#line-crossing-detection)). The schedule of the
alarm is described in [alarm.md](alarm.md#schedules). The privacy zones,
which mask parts of the picture, are not detection regions; they are
described in [image-and-light.md](image-and-light.md).

The integration does not read or write any region, line or schedule of a
detection: **Not implemented**.

## Detections

Each detection below lists its component (from `component_nego`, see
[README.md](README.md) and
[../../reference/smart-components.md](../../reference/smart-components.md)),
its requests, its members, its links to the alarm and to the events, the
models where it was observed, and the entities of the integration. The
entities are created only when the device reports the value they show
(`async_track_entities` in `custom_components/tapo_kasa/entity.py`): a
detection a model does not have gets no entity.

### Motion detection

**What it does.** Fires when pixels change in the picture (or in its regions,
see [Regions, lines and schedules](#regions-lines-and-schedules)). It is the
detection every camera and doorbell has.

**Component.** `detection`: version 3 on most models, version 2 on the C200,
version 1 on the C210 hardware 2.0 with firmware 1.3.11 and on the TC70.

**Requests.**

| Direction | Method | Parameters |
|---|---|---|
| Read | `getDetectionConfig` | `{"motion_detection": {"name": ["motion_det"]}}` (per-lens form on multi-lens cameras) |
| Write | `setDetectionConfig` | `{"motion_detection": {"motion_det": {<members>}}}` |

**Members of `motion_detection.motion_det`.**

| Member | Values | Meaning |
|---|---|---|
| `enabled` | `on`, `off` | Detection on or off |
| `sensitivity` | `low`, `medium`, `high` | Level shown by the Tapo app |
| `digital_sensitivity` | `"0"` to `"100"` (30, 50, 60, 80 seen) | Level the detection uses |
| `people_enabled`, `vehicle_enabled` | `on`, `off` | Reported with `detection` version 3. Unconfirmed: whether they restrict the motion detection (its recording and notification) to people or vehicles; toggling the matching filter in the Tapo app while reading them would tell |
| `non_vehicle_enabled` | `off` in every reading | Reported with `detection` version 3; meaning unknown |
| `enhanced` | `on`, `off` | Reported by the C200. Unconfirmed: meaning (an enhanced detection mode of the app is likely) |
| `det_sensitivity` | `"70"` seen | Reported by battery devices (C460, TD21); see [Sensitivity](#sensitivity) |

A camera paired with a hub also answers `motion_detection.region_info`, a
list of regions, empty when none is drawn (see
[Regions, lines and schedules](#regions-lines-and-schedules)).

**Camera paired with a hub.** Its firmware needs the sensitivity in every
write of the motion section, the position included: `digital_sensitivity`,
sent back as read, and `sensitivity` as a word. A write of `enabled` alone is
not applied. When the word is not reported, the integration derives it from
the number with the bands of `SENSITIVITY_NUMBERS`: up to 20 `low`, up to 50
`medium`, above `high` (`_child_motion_params` in
`custom_components/tapo_kasa/switch.py`). Example:

```json
{"method": "setDetectionConfig", "params": {"motion_detection": {"motion_det": {"enabled": "on", "digital_sensitivity": "50", "sensitivity": "medium"}}}}
```

Unconfirmed: the error a hub child returns for a write of `enabled` alone,
and whether it accepts `digital_sensitivity` written alone, as the number
entity below does; a capture of each write on a C420 or C425 paired with an
H200 would confirm it.

**Alarm and notifications.** The detection is listed as `motion` among the
alarm triggers (see [Alarm triggers](#alarm-triggers)). Its notifications are
the general ones of the device (see [Notifications](#notifications)).

**Events.** ONVIF topic `tns1:RuleEngine/CellMotionDetector/Motion`, item
`IsMotion`; recording event type 2; last alarm type `motion` (see
[Detection events](#detection-events)).

**Models.** Every camera and doorbell of the camera dialect, and the cameras
and doorbells paired with a hub.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Motion detection on or off | `switch` | `motion_detection` (Motion detection) | Two `motion_detection` descriptions of `SWITCHES` in `custom_components/tapo_kasa/switch.py`: one for devices reached directly (`exists_fn=is_root`, per lens), one for hub children (`exists_fn=is_child`, `params_fn=_child_motion_params`) | Implemented |
| Motion sensitivity level | `select` | `motion_detection_sensitivity` (Motion detection sensitivity) | `motion_detection_sensitivity` of `SELECTS` in `custom_components/tapo_kasa/select.py`; writes the word with 20, 50 or 80 | Implemented |
| Motion digital sensitivity | `number` | `motion_detection_sensitivity` (Motion detection digital sensitivity) | `motion_detection_digital_sensitivity` (description key, translation key `motion_detection_sensitivity`) of `NUMBERS` in `custom_components/tapo_kasa/number.py`; slider 1 to 100 | Implemented (the device also accepts 0, which the slider does not offer) |
| Motion detection of the camera entity | `camera` | `motion_detection_enabled`, actions `camera.enable_motion_detection` and `camera.disable_motion_detection` | `TapoKasaCamera` in `custom_components/tapo_kasa/camera.py`, which writes through the `motion_detection` switch description | Implemented |
| Motion | `binary_sensor` | `motion` (Motion) | `motion` of `BINARY_SENSORS` in `custom_components/tapo_kasa/binary_sensor.py` | Implemented, for mains powered devices with the camera account |
| `people_enabled`, `vehicle_enabled`, `enhanced` | none | none | none | Not implemented |

### Person detection

**What it does.** Fires when the firmware recognises a human shape in the
picture.

**Component.** `personDetection`: on every camera and doorbell except the
C200 (the H200 hub does not announce it either); version 2 on most models,
version 1 on the C210 hardware 2.0 with firmware 1.3.11 and on the TC70.

**Requests.**

| Direction | Method | Parameters |
|---|---|---|
| Read | `getPersonDetectionConfig` | `{"people_detection": {"name": ["detection"]}}` (per-lens form on multi-lens cameras) |
| Write | `setPersonDetectionConfig` | `{"people_detection": {"detection": {"enabled": "on", "sensitivity": "50"}}}` |

The module is `people_detection`, not `person_detection`.

**Members of `people_detection.detection`.** `enabled` (`on`, `off`) and
`sensitivity`, a number from 0 to 100 as text (`"50"`, `"60"`, `"80"` seen).
With `personDetection` version 1 the section has no `sensitivity`.

Unconfirmed: the Tapo app offers a C500 eleven person sensitivity levels, 0
to 10, where other models get off, low, normal and high; how these levels
map to the number on the wire is unknown. A read of the section after each
level is chosen on a C500 would tell.

**Alarm, events.** Alarm trigger `people`; ONVIF item `IsPeople` (see the
[topic table](#onvif-events)); recording event type 6.

**Models.** All the cameras and doorbells observed, except the C200.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Person detection on or off | `switch` | `person_detection` (Person detection) | `person_detection` of `SWITCHES` (per lens) | Implemented |
| Person sensitivity level | `select` | `person_detection_sensitivity` (Person detection sensitivity) | `person_detection_sensitivity` of `SELECTS` (thirds of 0 to 100, writes 20, 50 or 80) | Implemented; not created with version 1, which has no sensitivity |
| Person | `binary_sensor` | `person` (Person) | `person` of `BINARY_SENSORS` | Implemented, for mains powered devices with the camera account |

### Vehicle detection

**What it does.** Fires when the firmware recognises a vehicle in the
picture.

**Component.** `vehicleDetection`.

**Requests.**

| Direction | Method | Parameters |
|---|---|---|
| Read | `getVehicleDetectionConfig` | `{"vehicle_detection": {"name": ["detection"]}}` (per-lens form on multi-lens cameras) |
| Write | `setVehicleDetectionConfig` | `{"vehicle_detection": {"detection": {"enabled": "on", "sensitivity": "60"}}}` |

**Members of `vehicle_detection.detection`.** `enabled` and `sensitivity`, a
number from 0 to 100 as text (`"60"` seen).

**Alarm, events.** Alarm trigger: Unconfirmed (only `motion` and `people`
were seen in the trigger lists; a C220 or C520WS list would tell). ONVIF item
`IsVehicle`, which the firmware sends under the same topic as the pet
detection (`TPSmartEventDetector/TPSmartEvent`) or under
`CellMotionDetector/TpSmartEvent`; a C325WB never sends the end of a
vehicle detection, which the vehicle sensor ends 60 s after the last
detection (see
[events.md](../../protocols/events.md#behaviour-and-quirks)); recording
event type 8.

**Models.** C220, C225, C320WS hardware 2.0, C325WB, C460, C520WS, C720,
D130, D230, TD21.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Vehicle detection on or off | `switch` | `vehicle_detection` (Vehicle detection) | `vehicle_detection` of `SWITCHES` (per lens) | Implemented |
| Vehicle sensitivity level | `select` | `vehicle_detection_sensitivity` (Vehicle detection sensitivity) | `vehicle_detection_sensitivity` of `SELECTS` | Implemented |
| Vehicle | `binary_sensor` | `vehicle` (Vehicle) | `vehicle` of `BINARY_SENSORS` | Implemented, for mains powered devices with the camera account |

### Pet detection

**What it does.** Fires when the firmware recognises a dog or a cat in the
picture.

**Component.** `petDetection`.

**Requests.**

| Direction | Method | Parameters |
|---|---|---|
| Read | `getPetDetectionConfig` | `{"pet_detection": {"name": ["detection"]}}` (per-lens form on multi-lens cameras) |
| Write | `setPetDetectionConfig` | `{"pet_detection": {"detection": {"enabled": "on", "sensitivity": "60"}}}` |

**Members of `pet_detection.detection`.** `enabled` and `sensitivity`, a
number from 0 to 100 as text (`"60"` seen).

**Alarm, events.** Alarm trigger: Unconfirmed, as for vehicles. ONVIF item
`IsPet` (dogs and cats), sent under `TPSmartEventDetector/TPSmartEvent` by a
C720 on firmware 1.3.2 and by none of its earlier firmware; a pet
detection without its end is ended by the pet sensor 60 s after the last
detection, as a vehicle detection is; recording event type 9 (pet) and, on
recent firmware, 33 (animal).

**Models.** C220, C225, C325WB, C460, C520WS, C720, D130, D230, TD21.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Pet detection on or off | `switch` | `pet_detection` (Pet detection) | `pet_detection` of `SWITCHES` (per lens) | Implemented |
| Pet sensitivity level | `select` | `pet_detection_sensitivity` (Pet detection sensitivity) | `pet_detection_sensitivity` of `SELECTS` | Implemented |
| Pet | `binary_sensor` | `pet` (Pet) | `pet` of `BINARY_SENSORS` | Implemented, for mains powered devices with the camera account |

### Baby cry detection

**What it does.** Fires when the microphone picks up the cry of a baby.

**Component.** `babyCryDetection`.

**Requests.**

| Direction | Method | Parameters |
|---|---|---|
| Read | `getBCDConfig` | `{"sound_detection": {"name": ["bcd"]}}` |
| Write | `setBCDConfig` | `{"sound_detection": {"bcd": {"enabled": "on", "sensitivity": "medium"}}}` |

**Members of `sound_detection.bcd`.** `enabled`; `sensitivity`, a word
(`low`, `medium`, `high`; `medium` seen); `digital_sensitivity`, a number as
text (`"50"` seen). The write takes the word; the Tapo app level *Normal* is
written `medium`. Unconfirmed: whether `digital_sensitivity` can be written
and which of the two the detection uses.

**Alarm, events.** No ONVIF event: the sound detections are not published
over ONVIF. Recording event type 7. Alarm trigger: Unconfirmed.

**Models.** C100, C101, C110, C200, C210, C220, C225, TC70.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Baby cry detection on or off | `switch` | `baby_cry_detection` (Baby cry detection) | `baby_cry_detection` of `SWITCHES` | Implemented |
| Baby cry sensitivity level | `select` | `baby_cry_detection_sensitivity` (Baby cry detection sensitivity) | `baby_cry_detection_sensitivity` of `SELECTS` (word) | Implemented |
| Baby cry event | none | none | none | Not implemented: the device publishes no local live event for it |

### Dog bark, cat meow and glass break detections

**What they do.** Fire when the microphone picks up a dog barking, a cat
meowing or glass breaking.

**Components.** `barkDetection`, `meowDetection`, `glassDetection`.

**Requests.**

| Detection | Read | Write | Module and section |
|---|---|---|---|
| Dog bark | `getBarkDetectionConfig` | `setBarkDetectionConfig` | `bark_detection.detection` |
| Cat meow | `getMeowDetectionConfig` | `setMeowDetectionConfig` | `meow_detection.detection` |
| Glass break | `getGlassDetectionConfig` | `setGlassDetectionConfig` | `glass_detection.detection` |

The read names the section, `{"bark_detection": {"name": ["detection"]}}`;
the write sends `{"bark_detection": {"detection": {"enabled": "on",
"sensitivity": "50"}}}`.

**Members.** `enabled` and `sensitivity`, a number from 0 to 100 as text
(`"50"` seen on all three).

**Alarm, events.** No ONVIF event. Recording event types 11 (bark), 12
(meow) and 13 (glass break). Alarm trigger: Unconfirmed.

**Models.** C220 and C225.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Dog bark detection on or off | `switch` | `bark_detection` (Dog bark detection) | `bark_detection` of `SWITCHES` | Implemented |
| Cat meow detection on or off | `switch` | `meow_detection` (Cat meow detection) | `meow_detection` of `SWITCHES` | Implemented |
| Glass break detection on or off | `switch` | `glass_break_detection` (Glass break detection) | `glass_break_detection` of `SWITCHES` | Implemented |
| Sensitivity levels | `select` | `bark_detection_sensitivity`, `meow_detection_sensitivity`, `glass_break_detection_sensitivity` | Same keys in `SELECTS` (thirds of 0 to 100, writes 20, 50 or 80) | Implemented |
| Bark, meow, glass break events | none | none | none | Not implemented: no local live event |

### Tamper detection

**What it does.** Fires when the lens is covered, moved or turned away.

**Component.** `tamperDetection`. The C100, the C210 hardware 2.0 with
firmware 1.3.11 and the TC70 answer the read without announcing the
component, so the read is sent to every camera.

**Requests.**

| Direction | Method | Parameters |
|---|---|---|
| Read | `getTamperDetectionConfig` | `{"tamper_detection": {"name": ["tamper_det"]}}` (per-lens form on multi-lens cameras) |
| Write | `setTamperDetectionConfig` | `{"tamper_detection": {"tamper_det": {"enabled": "on", "sensitivity": "medium"}}}` |

**Members of `tamper_detection.tamper_det`.** `enabled`; `sensitivity`, a
word (`low`, `medium`, `high`; `medium` and `low` seen); `digital_sensitivity`,
a number as text (`"50"` with `medium`, `"20"` with `low`). The write takes
the word. Unconfirmed: whether `digital_sensitivity` can be written.

**Alarm, events.** ONVIF item `IsTamper` under the vendor topics (seen
under `CellMotionDetector/Tamper`, rule `MyTamperDetectorRule`), and item
`IsTamper` of `tns1:RuleEngine/TamperDetector/Tamper`, a topic a C575D
announces but no message of which has been seen; recording event type 3.
Alarm trigger: Unconfirmed.

**Models.** Announced by the C101, C110, C210, C220, C225, the C320WS
hardware 2.0, the C325WB, C520WS, C720, D130, TC40 and TC65; answered
without the component by the C100, the C210 hardware 2.0 with firmware
1.3.11 and the TC70.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Tamper detection on or off | `switch` | `tamper_detection` (Tamper detection) | `tamper_detection` of `SWITCHES` (per lens); the read `TAMPER_DETECTION` of `custom_components/tapo_kasa/client/catalog.py` has no component gate | Implemented |
| Tamper sensitivity level | `select` | `tamper_detection_sensitivity` (Tamper detection sensitivity) | `tamper_detection_sensitivity` of `SELECTS` (word), disabled by default | Implemented |
| Tamper | `binary_sensor` | `tamper` (Tamper) | `tamper` of `BINARY_SENSORS`, device class tamper, disabled by default | Implemented, for mains powered devices with the camera account |

### Line crossing detection

**What it does.** Fires when an object crosses a line drawn on the picture in
the Tapo app, in the direction chosen there.

**Component.** `linecrossingDetection` (version 2).

**Requests.**

| Direction | Method | Parameters |
|---|---|---|
| Read | `getLinecrossingDetectionConfig` | `{"linecrossing_detection": {"name": ["detection", "arming_schedule"]}}` (per-lens form on multi-lens cameras) |
| Write | `setLinecrossingDetectionConfig` | `{"linecrossing_detection": {"detection": {"enabled": "on"}}}` |

**Members.**

| Section | Member | Values |
|---|---|---|
| `detection` | `enabled` | `on`, `off` |
| `arming_schedule` | `monday` to `sunday` | A text holding a JSON array of periods `"HHMM-HHMM"`, such as `"[\"0000-2400\"]"` for the whole day |

The detection has no sensitivity. Unconfirmed: the request and the
coordinates of the line and of its direction, the number of lines allowed,
and the write of the schedule (most likely the same method with an
`arming_schedule` section); a capture of the Tapo app saving them would
confirm them.

**Alarm, events.** ONVIF item `IsLineCross` under the vendor topics,
including `tns1:RuleEngine/LineCrossDetector/LineCross` (C210) and
`CellMotionDetector/LineCross` (C310, C520WS); recording event type 4. The device reports the crossing as an instant: the end of the event
may never come. Alarm trigger: Unconfirmed.

**Models.** C220, C225, C320WS hardware 2.0, C325WB, C520WS, C720, D130,
TC65.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Line crossing detection on or off | `switch` | `line_crossing_detection` (Line crossing detection) | `line_crossing_detection` of `SWITCHES` (per lens) | Implemented |
| Line crossing | `binary_sensor` | `line_crossing` (Line crossing) | `line_crossing` of `BINARY_SENSORS`, disabled by default, turned off 30 s after the last crossing unless the device reports the end first | Implemented, for mains powered devices with the camera account |
| Line and schedule | none | none | none | Not implemented |

### Area intrusion detection

**What it does.** Fires when an object enters an area drawn on the picture
in the Tapo app.

**Component.** `intrusionDetection` (version 2).

**Requests.** Unconfirmed: the requests of its settings; by analogy with the
line crossing detection, they would be `getIntrusionDetectionConfig` and
`setIntrusionDetectionConfig` with a module `intrusion_detection`, which a
capture on a TC65 would confirm.

**Events.** ONVIF item `IsIntrusion` under the vendor topics and under any
other detector topic of the rule engine, and item `IsInside` of
`tns1:RuleEngine/FieldDetector/ObjectsInside`; recording event type 5;
`IsIntrusion` arrives under `CellMotionDetector/Intrusion` on a C310
hardware 2.0 with 1.3.11. Unconfirmed: the child topic and the item a
C325WB sends under the `IntrusionDetector` topic it announces.

**Models.** TC65 and the C320WS hardware 2.0 list the component.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Intrusion | `binary_sensor` | `intrusion` (Intrusion) | `intrusion` of `BINARY_SENSORS`, device class occupancy, created when the device announces `intrusionDetection`, disabled by default | Implemented, for mains powered devices with the camera account |
| Settings (on or off, area) | none | none | none | Not implemented |

### Package detection

**What it does.** On doorbells, fires when a parcel is left in front of the
door (delivered) or taken away (picked up). See also
[../doorbells.md](../doorbells.md).

**Component.** `packageDetection` (version 3).

**Requests.**

| Direction | Method | Parameters |
|---|---|---|
| Read | `getPackageDetectionConfig` | `{"package_detection": {"name": ["detection"]}}` |
| Write | `setPackageDetectionConfig` | `{"package_detection": {"detection": {"enabled": "on", "sensitivity": "50"}}}` |

**Members of `package_detection.detection`.** `enabled` and `sensitivity`,
from 1 to 100. Unconfirmed: whether the sensitivity is a number or a text on
the wire (every other detection uses a text), and whether the firmware
accepts 0; a read and a write on a D130 would tell.

**Events.** ONVIF items `IsPackageDeliver` and `IsPackagePickup` under the
vendor topics; recording event types 15 (delivered) and 16 (picked up). Both
are instants.

**Models.** D130 and D230.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Package delivery | `binary_sensor` | `package_delivery` (Package delivery) | `package_delivery` of `BINARY_SENSORS`, created when the device announces `packageDetection`, on for 30 s | Implemented, for mains powered devices with the camera account |
| Package pickup | `binary_sensor` | `package_pickup` (Package pickup) | `package_pickup` of `BINARY_SENSORS`, disabled by default, on for 30 s | Implemented, same condition |
| Package detection on or off and sensitivity | none | none | none | Not implemented |

### PIR sensor (battery devices)

**What it does.** A battery powered camera or doorbell sleeps; its passive
infrared sensor (PIR) wakes it when a warm body moves, and the picture
detections then run. The sensitivity of the PIR sets how readily it wakes the
device. See also [power.md](power.md).

**Components.** `pir` (one sensor) on the C460, the TD21 and the D230;
`pirDetection` on the C720, whose settings hold one entry per sensor. The
TC55 floodlight answers the `pir_detection` requests too, with three
sensors. Unconfirmed: the full list of models with `pirDetection`.

**Requests.**

| Direction | Method | Parameters |
|---|---|---|
| Read | `getPirSensitivity` | `{"pir": {"name": "config"}}` |
| Write | `setPirSensitivity` | `{"pir": {"config": {"sensitivity": "50"}}}`, from `"10"` to `"100"` (steps of 10 on the C460) |
| Read | `getPirDetCapability` | `{"pir_detection": {"name": "pir_capability"}}` |
| Read | `getPirDetConfig` | `{"pir_detection": {"name": "pir_det"}}` |
| Write | `setPirDetConfig` | `{"pir_detection": {"pir_det": {"enabled": "on", "channel_enabled": ["on", "on", "off"], "sensitivity": ["6", "6", "6"]}}}`, one entry per sensor in each list (Unconfirmed, see below) |
| Read | `getWakeUpConfig` | `{"wake_up": {"name": "config"}}` |
| Write | `setWakeUpConfig` | `{"wake_up": {"config": {"wake_up_type": "doorbell"}}}`, `doorbell` or `detection` |

The wake-up setting of a battery doorbell tells whether it wakes only on a
press of its button (`doorbell`) or also on a detection (`detection`).

The PIR sensitivity, `pir.config.sensitivity` in the answer, is a number
written as a text, `"10"` to `"100"`, set in steps of 10 on the C460. The
`pir_detection` module lists one value per sensor in `channel_enabled` and
in `sensitivity`, in the order of the sensors. On the TC55 floodlight,
`pir_detection.pir_capability` reads
`{"sensitivity_level": "10", "channel_count": "3"}`, the highest
sensitivity and the number of sensors, and `pir_detection.pir_det` reads
`{"enabled": "on", "channel_enabled": ["on", "on", "on"], "sensitivity": ["6", "6", "6"]}`:
a sensitivity from 1 to 10 per sensor, not from 10 to 100. Unconfirmed: the
scale on the C720, and the write on either model; a write of one sensor on
a TC55 would confirm it.

**Integration.** None of these requests is sent: **Not implemented**.

### Other detections

| Detection | What is known | Integration |
|---|---|---|
| Smoke and CO alarm sound | The recording index has event types 14 (smoke alarm) and 36 (CO alarm): the camera recognises the sound of a smoke or carbon monoxide alarm. The C225 announces `alarmDetection` (version 1). Unconfirmed: that `alarmDetection` is this detection, and its requests | Not implemented |
| Face recognition (familiar and unfamiliar faces) | Recording event types 20 (face), 21 (unfamiliar face) and 22 (unfamiliar person). The C560WS with firmware 1.1.12 answers `searchFacesInfo` and `getFaceDetectionStatistics` (history only). No request that switches the detection is known | Not implemented |
| Baby monitor detections (C840) | Methods `getBabySleepDetectionConfig` (module `baby_sleep_detection`), `getBabyLeaveDetectionConfig` (`baby_leave_detection`), `getSafeFenceDetectionConfig` (`safefence_detection`), `getCaregiverDetectionConfig` (`caregiver_detection`) and `getFacecoverDetectionConfig` (`facecover_detection`), each with a `detection` section holding `enabled` and a sensitivity in percent (low 20, normal 50, high 80); recording event types 23 to 28 and 30 (baby motion). Writing `smart_track_info.baby_enabled` is refused with -40101. Unconfirmed: the exact shape of the sections and their write methods | Not implemented |
| Loitering | No component, request or event type is known on the models observed. Unconfirmed: whether any Tapo model offers it | Not implemented |
| Smart frame (frames drawn around the detected targets) | The C220, C225, C325WB, C460, C520WS, C720, D130 and TD21 announce the component `markerBox`, whose name suggests these frames. Unconfirmed: its meaning and its requests; a capture of the Tapo app switching the frames would tell | Not implemented |
| Sound level (loud noise) | No component or request is known on the models observed | Not implemented |
| Doorbell ring, missed and answered calls | Recording event types 10, 17 and 18; the ring itself is described in [../doorbells.md](../doorbells.md) | Ring implemented as an `event` entity (see [../doorbells.md](../doorbells.md)) |
| Anti-theft | Recording event type 19. The battery devices C460, D230 and TD21 announce the component `antiTheft` (version 3), whose name suggests an anti-theft alarm. Unconfirmed: its meaning and its requests; a capture of the Tapo app switching it would tell | Not implemented |
| Panoramic | Recording event type 31 (panoramic video). The pan and tilt cameras C210, C220, C225 and C520WS announce the component `panoramicView` (see [ptz.md](ptz.md)). Unconfirmed: its requests | Not implemented |

## Detection events

The settings above say what the device watches; this section says how a
detection is learned when it fires. The protocol details are in
[../../protocols/events.md](../../protocols/events.md).

### ONVIF events

Mains powered cameras and doorbells serve ONVIF on TCP port 2020
(`/onvif/device_service`) with the *camera account*, the user name and
password created in the Tapo app under the advanced settings of the camera
(not the cloud account). Detections are delivered through a pull-point
subscription of the ONVIF event service: the client creates the
subscription, pulls the pending messages, and renews it before its lifetime
ends. Battery powered devices, the cameras and doorbells paired with a hub,
and the D235 have no ONVIF service.

Each message names a topic and carries simple items whose value is `true`
while the detection lasts and `false` when it ends (`1` and `0` are read the
same way for the items named `Is` followed by a capital letter). The
firmware sends one message per lens and per rule; at each subscription,
renewal or synchronization point it resends the current state of every item
with the property operation `Initialized`, which some firmware (a TC55) also
gives to live changes.

| Topic | Items | Detection |
|---|---|---|
| `tns1:RuleEngine/CellMotionDetector/Motion` | `IsMotion` (any other item counts as motion too) | Motion |
| `tns1:RuleEngine/CellMotionDetector/People`, `.../CellMotionDetector/TpSmartEvent`, `.../CellMotionDetector/Intrusion`, `.../CellMotionDetector/LineCross`, `.../CellMotionDetector/Tamper`, `tns1:RuleEngine/PeopleDetector/People`, `tns1:RuleEngine/LineCrossDetector/LineCross`, `tns1:RuleEngine/TPSmartEventDetector/TPSmartEvent` | `IsPeople`, `IsVehicle`, `IsPet`, `IsLineCross`, `IsIntrusion`, `IsTamper`, `IsPackageDeliver`, `IsPackagePickup` | Person, vehicle, pet (dogs and cats), line crossing, intrusion, tamper, package delivered, package picked up, by item |
| `tns1:RuleEngine/FieldDetector/ObjectsInside` | `IsInside` (or any item) | Intrusion |
| `tns1:RuleEngine/TamperDetector/Tamper` | `IsTamper` (or any item) | Tamper |
| `tns1:RuleEngine/MyRuleDetector/PeopleDetect`, `.../VehicleDetect`, `.../DogCatDetect`, `tns1:UserAlarm/IVA/HumanShapeDetect` | any item | Person, vehicle, pet, person. No Tapo firmware is known to send these topics: the event properties a C720 and a C325WB announce list only `CellMotionDetector`, `TamperDetector`, `LineCrossDetector`, `PeopleDetector` and `TPSmartEventDetector` (and `IntrusionDetector` on the C325WB), and no message of these topics has been seen. Unconfirmed: whether another firmware sends them |

The vehicle and the pet detections arrive under the same smart event topic
and are told apart by their item. Any other detector topic of the rule
engine (`tns1:RuleEngine/<name>Detector/<name>`), such as one under the
`IntrusionDetector` topic of the C325WB, takes the same items as the vendor
topics, the item deciding the detection. The
sound detections (baby cry, dog bark, cat meow, glass break) are not
published over ONVIF. A detection whose end message is lost leaves its item
`true` until the next message or the next subscription. The details of the
messages, the addresses and the quirks of each firmware are in
[events.md](../../protocols/events.md#onvif-events).

**Integration.** `TapoKasaEventManager` in
`custom_components/tapo_kasa/events.py` holds the subscription of an entry
while at least one of its detection sensors is enabled, renews it at half its
lifetime of 600 s (`SUBSCRIPTION_LIFETIME` in
`custom_components/tapo_kasa/client/onvif.py`), and retries a failed
subscription after 10, 20, 40, 80, 160, 320 and then every 600 s
(`_RETRY_DELAYS`). After 5 failures in a row it raises the repair issue
`onvif_unavailable_<entry_id>`, with a cause among `onvif_auth`,
`onvif_unsupported`, `onvif_unreachable` and `onvif_failed`, and deletes it
once the subscription works. The event manager exists only for an entry
whose device is a mains powered camera or doorbell and that has the camera
account (`onvif_factory`). The topics and items are mapped by `ONVIF_TOPICS`
and `TapoKasaOnvifDetection` in `custom_components/tapo_kasa/client/onvif.py`.
Each binary sensor of `BINARY_SENSORS` (`custom_components/tapo_kasa/binary_sensor.py`)
is on while any of the properties of its detection (topic and source items)
is on, at most 16 of them kept at once; the line crossing and package sensors, whose detections are instants,
turn off 30 s after the last detection unless the device reports the end
first, and a resent state never turns them on; the vehicle and pet sensors
turn off 60 s after the last detection when the device sends no end, as a
C325WB does for vehicles (`_SAFETY_END`). An `Initialized` message is a
resent state only when it is not dated or dated no later than 5 s after the
last creation, renewal or synchronization point of the subscription; a
later one is a live change (see
[events.md](../../protocols/events.md#behaviour-and-quirks)). A held pull
the camera closes without answering is pulled again, and a timeout or a
lost connection is tried again on the same subscription, twice, after 5 s,
before a new subscription is created. A sensor is
unavailable while the subscription fails. A sensor exists when the device
reports the settings read of its detection (motion, person, vehicle, pet,
tamper, line crossing) or announces its component (intrusion, package).
Status: **Implemented**.

### Last alert

| Direction | Method | Parameters |
|---|---|---|
| Read | `getLastAlarmInfo` | `{"system": {"name": ["last_alarm_info"]}}` |

The answer, `system.last_alarm_info`, holds `last_alarm_time`, the time of
the last detection in Unix seconds as text (`""` or `"0"` when there is
none), and `last_alarm_type` (`motion` is the only value seen on cameras; a
doorbell reports its rings there too, see [../doorbells.md](../doorbells.md)).
The device updates it within about a second of a detection and keeps moving
it forward while the motion lasts; no memory card is needed. The same instant
is announced by sleeping devices in their discovery answer on UDP port 20004
(`last_alarm_time`, see
[../../protocols/discovery.md](../../protocols/discovery.md)). Unconfirmed:
the battery doorbell D210 updates its last alarm neither in this read nor in
the discovery answer; a read of both after a detection on a D210 would
confirm it.

The same method with `{"msg_alarm": {"name": ["chn1_msg_alarm_info"]}}`
reads the alarm settings of older firmware instead (see
[alarm.md](alarm.md)).

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Time of the last detection | `sensor` | `last_alert` (Last alert), device class timestamp | `last_alert` of `SENSORS` in `custom_components/tapo_kasa/sensor.py`, from the read `LAST_ALARM` (gated by the component `detection`) | Implemented; read at each refresh, so it lags by up to one refresh interval (30 s, 600 s on battery devices); it is the only trace of a detection that battery devices and hub children leave between two refreshes |
| Type of the last detection | none | none | none | Not implemented (only used to tell a doorbell ring, see [../doorbells.md](../doorbells.md)) |
| Last alarm of the discovery answer | none | none | none | Not implemented |

### Recording index

The detections are also kept in the index of the recordings on the memory
card:

```json
{"method": "searchDetectionList", "params": {"playback": {"search_detection_list": {"start_index": 0, "end_index": 999, "channel": 0, "start_time": 1700000000, "end_time": 1700086400}}}}
```

The times are Unix seconds as the clock of the device counts them (see
[system.md](system.md) for the clock). A page holds at most 1000 items:
`end_index` is at most `start_index + 999`, and longer histories are read
page by page.

The answer is `playback.search_detection_list`, a list of items, with
`to_be_continued` set to 1 while further pages follow. Each item has
`start_time` and `end_time` (Unix seconds of the device clock), `alarm_type`
and `events_1`; some firmware sends `events_1` as a text of digits. The start
time and the alarm type together identify an item.

The index needs a memory card: without one, no detection is kept. It is the
only local detection history of battery devices, and it lags: an item
appears only once the clip of the detection is written. A read 6 to 7 s after
a detection did not find it; the next read, 1 min 47 s later, did.

The event types are those of the Tapo app. The same numbers are the
`event_type` of the playback requests and the `video_type` (spelled
`vedio_type` by some firmware) of the recordings (see
[storage-and-recordings.md](storage-and-recordings.md)):

| Type | Event | Type | Event |
|---|---|---|---|
| 1 | Timed recording | 19 | Anti-theft |
| 2 | Motion | 20 | Face |
| 3 | Tamper | 21 | Unfamiliar face |
| 4 | Line crossing | 22 | Unfamiliar person |
| 5 | Area intrusion | 23 to 28 | Baby monitor events |
| 6 | Person | 29 | No known name |
| 7 | Baby cry | 30 | Baby motion |
| 8 | Vehicle | 31 | Panoramic video |
| 9 | Pet | 32 | No known name |
| 10 | Doorbell ring | 33 | Animal |
| 11 | Dog bark | 34 | No known name |
| 12 | Cat meow | 35 | No known name |
| 13 | Glass break | 36 | CO alarm |
| 14 | Smoke alarm | | |
| 15 | Package delivered | | |
| 16 | Package picked up | | |
| 17 | Doorbell call missed | | |
| 18 | Doorbell call answered | | |

`events_1` is a bit mask: bit *n* set means type *n* + 1, so that a single
item can carry several types. Values seen: 2 (motion), 32 (person), 34
(motion and person), 128 (vehicle) and 130 (motion and vehicle); by the same
numbering, a pet is 256, which has not been seen. `alarm_type` gives the main
type of the item (2 motion, 6 person and 8 with a vehicle seen) and stands
alone when `events_1` is missing; an item with neither counts as motion.

Unconfirmed: a C560WS sets bit 19 of `events_1` (type 20, face) for its AI
person detection; an index read after a person walks past a C560WS would
confirm it.

**Integration.** `searchDetectionList` is not sent: **Not implemented**.

## Notifications

The Tapo app is notified of the detections through the cloud of the vendor;
the local requests only switch the notifications of the device on or off.

**Component.** `msgPush` (version 3 on most models, 2 on some), on every
camera and doorbell; hubs do not announce it.

| Direction | Method | Parameters |
|---|---|---|
| Read | `getMsgPushConfig` | `{"msg_push": {"name": ["chn1_msg_push_info"]}}` |
| Write | `setMsgPushConfig` | `{"msg_push": {"chn1_msg_push_info": {"notification_enabled": "on", "rich_notification_enabled": "off"}}}` |

| Member | Values | Meaning |
|---|---|---|
| `notification_enabled` | `on`, `off` (`on` on most devices) | The device sends its detections to the Tapo app |
| `rich_notification_enabled` | `on`, `off` (`off` on most devices) | The notifications carry a picture of the detection |

The section is named for the first lens only (`chn1_`). Unconfirmed: whether
the choice of the detections that notify, made in the Tapo app, is kept by
the device (and in which section) or in the cloud; a read of
`chn1_msg_push_info` before and after changing that choice would tell.
Notifications need the device to reach the cloud; they do not reach Home
Assistant.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| Notifications on or off | `switch` | `notifications` (Notifications) | `notifications` of `SWITCHES` | Implemented |
| Rich notifications on or off | `switch` | `rich_notifications` (Rich notifications) | `rich_notifications` of `SWITCHES`, disabled by default | Implemented |
| Choice of the detections that notify | none | none | none | Not implemented (unknown request) |

## Alarm triggers

A camera sounds its alarm (siren, light or both, see [alarm.md](alarm.md))
when its alarm is on and a detection listed as a trigger fires. Firmware that
announces `alert_event_type_support` = `"1"` among the capabilities of its
alarm keeps the list of triggers:

| Direction | Method | Parameters |
|---|---|---|
| Read | `getAlertEventType` | `{"msg_alarm": {"table": "msg_alarm_type"}}` |
| Write | `setAlertEventType` | `{"msg_alarm": {"msg_alarm_type": [{"name": "motion", "enabled": "on"}, {"name": "people", "enabled": "off"}]}}` |

The answer is `msg_alarm.msg_alarm_type`, a list of `{"name", "enabled"}`
items, one per detection that can set off the alarm. The names seen are
`motion` and `people`. The write takes the whole list back, each item reduced
to its name and its position: a name the device does not list is refused.
Unconfirmed: the names of the other detections (vehicle, pet, line crossing,
sound detections) on the models that have them; a read of the list on a C220
or a C520WS would tell.

Unconfirmed: which detections set off the alarm on firmware without the
list (older firmware, cameras paired with a hub); every detection that is on
is the most likely, which a test with the person detection off would
confirm.

**Integration.**

| Entity | Platform | Translation key (English name) | Symbol | Status |
|---|---|---|---|---|
| One switch per listed detection | `switch` | `alarm_trigger_motion` (Alarm on motion detection), `alarm_trigger_person` (Alarm on person detection), `alarm_trigger` (Alarm on {member}) for any other name | `alarm_trigger` of `SWITCHES` with `_alarm_event_names`, `_alarm_trigger`, `_alarm_trigger_params` and `_ALARM_TRIGGER_KEYS` in `custom_components/tapo_kasa/switch.py`; disabled by default | Implemented |

The integration writes the whole list read at the last refresh, with only the
position of the detection changed.

## Models and components

The detection components announced by each model in `component_nego`
(version in parentheses when known; see [README.md](README.md) for the
models and [../../reference/smart-components.md](../../reference/smart-components.md)
for every component):

| Component | Detection | Models observed |
|---|---|---|
| `detection` | Motion | Every camera and doorbell (3; 2 on the C200; 1 on the C210 hardware 2.0 firmware 1.3.11 and the TC70) |
| `personDetection` | Person | Every camera and doorbell but the C200 (2; 1 on the C210 hardware 2.0 firmware 1.3.11 and the TC70) |
| `vehicleDetection` | Vehicle | C220, C225, C320WS hardware 2.0, C325WB, C460, C520WS, C720, D130, D230, TD21 |
| `petDetection` | Pet | C220, C225, C325WB, C460, C520WS, C720, D130, D230, TD21 (1) |
| `babyCryDetection` | Baby cry | C100, C101, C110, C200, C210, C220, C225, TC70 |
| `barkDetection`, `meowDetection`, `glassDetection` | Dog bark, cat meow, glass break | C220, C225 |
| `tamperDetection` | Tamper | C101, C110, C210, C220, C225, C320WS hardware 2.0, C325WB, C520WS, C720, D130, TC40, TC65 (the read is also answered by the C100, the C210 hardware 2.0 firmware 1.3.11 and the TC70) |
| `linecrossingDetection` | Line crossing | C220, C225, C320WS hardware 2.0, C325WB, C520WS, C720, D130, TC65 (2) |
| `intrusionDetection` | Area intrusion | C320WS hardware 2.0, TC65 (2) |
| `packageDetection` | Package | D130, D230 (3) |
| `alarmDetection` | Alarm sound (Unconfirmed) | C225 (1) |
| `pir` | PIR sensor | C460, D230, TD21 |
| `pirDetection` | PIR sensors | C720 (1) |
| `wakeUp` | Wake-up type of battery doorbells | D230, TD21 |
| `markerBox` | Frames around the detected targets (Unconfirmed) | C220, C225, C325WB, C460, C520WS, C720, D130, TD21 |
| `antiTheft` | Anti-theft alarm (Unconfirmed) | C460, D230, TD21 (3) |
| `detectionRegion` | Regions | Most cameras (2) |
| `msgPush` | Notifications | Every camera and doorbell |
| `manualAlarm` | Manual alarm (see [alarm.md](alarm.md)) | C720 (1) |

The native read `{"method": "get", "function": {"name": ["module_spec"]}}`
also describes the device: its `events` list and the flag
`video_detection_digital_sensitivity` (`1`), which tells that the motion
detection has a digital sensitivity. The `events` list reads
`["motion", "tamper"]` on every model read, those with person, vehicle, pet,
line crossing or package detections included (C220, C320WS hardware 2.0,
C325WB, C520WS, C720, D130): it does not tell the detections a model has.
Some models also report `intrusion_detection` `"1"` there (C100 hardware
4.0, C210 hardware 2.0 with 1.3.11, TC65, TC70), whatever their
components.

**Firmware quirks.**

- A C220 stops answering for 5 to 10 seconds after a burst of setting
  changes; the integration sends one write per user action and reads the
  device again after it.
- A read the firmware does not know is refused with an error code inside the
  batch; the integration holds it back for 30 s times the number of refusals
  and drops it after 10 refusals (`custom_components/tapo_kasa/client/device.py`).
- The ONVIF detections of a device can stay on when an end message is lost,
  until the next message or subscription.
- Battery devices are read every 600 s, which lets them sleep between two
  reads (`BATTERY_UPDATE_INTERVAL` in `custom_components/tapo_kasa/const.py`):
  a change made in the Tapo app shows up to 10 minutes later.

## Integration summary

Status of each detection feature in version 0.0.1. The entities belong to
the device of the camera or doorbell; all the setting entities have the
`config` entity category. The writes go through `TapoKasaWriteEntity` in
`custom_components/tapo_kasa/entity.py`, which reads the device again after
each write. The platforms that write set `PARALLEL_UPDATES` to 1, the binary
sensors to 0.

| Feature | Read and write | Entities | Status |
|---|---|---|---|
| Motion detection on or off, level, digital sensitivity | `getDetectionConfig` / `setDetectionConfig` | `switch` `motion_detection`, `select` `motion_detection_sensitivity`, `number` `motion_detection_digital_sensitivity`, camera motion detection | Implemented |
| Motion sub-filters (`people_enabled`, `vehicle_enabled`, `enhanced`) | Same | none | Not implemented |
| Person detection | `getPersonDetectionConfig` / `setPersonDetectionConfig` | `switch` `person_detection`, `select` `person_detection_sensitivity` | Implemented |
| Vehicle detection | `getVehicleDetectionConfig` / `setVehicleDetectionConfig` | `switch` `vehicle_detection`, `select` `vehicle_detection_sensitivity` | Implemented |
| Pet detection | `getPetDetectionConfig` / `setPetDetectionConfig` | `switch` `pet_detection`, `select` `pet_detection_sensitivity` | Implemented |
| Baby cry detection | `getBCDConfig` / `setBCDConfig` | `switch` `baby_cry_detection`, `select` `baby_cry_detection_sensitivity` | Implemented |
| Dog bark, cat meow, glass break detections | `get`/`setBarkDetectionConfig`, `get`/`setMeowDetectionConfig`, `get`/`setGlassDetectionConfig` | `switch` `bark_detection`, `meow_detection`, `glass_break_detection`; `select` `*_detection_sensitivity` | Implemented |
| Tamper detection | `getTamperDetectionConfig` / `setTamperDetectionConfig` | `switch` `tamper_detection`, `select` `tamper_detection_sensitivity` | Implemented |
| Line crossing detection | `getLinecrossingDetectionConfig` / `setLinecrossingDetectionConfig` | `switch` `line_crossing_detection` | Partially implemented: on or off only; the line and the schedule are not handled |
| Area intrusion detection | Unknown | none for the settings | Not implemented (its event is) |
| Package detection | `getPackageDetectionConfig` / `setPackageDetectionConfig` | none for the settings | Not implemented (its events are) |
| PIR sensitivity and wake-up | `getPirSensitivity`, `getPirDetConfig`, `getWakeUpConfig` and their writes | none | Not implemented |
| Regions of the detections | Unknown | none | Not implemented |
| Second lens of multi-lens cameras | Per-lens form | none | Partially implemented: only the main lens is shown and written |
| Live detections | ONVIF pull-point | `binary_sensor` `motion`, `person`, `vehicle`, `pet`, `line_crossing`, `intrusion`, `tamper`, `package_delivery`, `package_pickup` | Implemented for mains powered devices with the camera account; Not implemented for battery devices, which have no ONVIF, and for hub children, which have no address of their own on the LAN (Unconfirmed: whether their hub serves their detections over ONVIF, see [camera hubs](../camera-hubs.md#events)) |
| Live sound detections | None exists locally | none | Not implemented |
| Last detection time | `getLastAlarmInfo` | `sensor` `last_alert` | Implemented |
| Detection history | `searchDetectionList` | none | Not implemented |
| Notifications | `getMsgPushConfig` / `setMsgPushConfig` | `switch` `notifications`, `rich_notifications` | Implemented |
| Alarm triggers | `getAlertEventType` / `setAlertEventType` | `switch` `alarm_trigger*` | Implemented |
| Face recognition, baby monitor detections, smoke and CO alarm sound, loitering, smart frame | Unknown or partly known | none | Not implemented |

## Unconfirmed points

- Whether a firmware ignores or refuses a member it does not know in a write.
- Which numbers the current Tapo app writes for the three levels on each
  firmware (20, 50 and 80, or 30, 60 and 80); which of the word and the
  number a motion detection uses when they disagree; the meaning of
  `det_sensitivity`.
- The meaning of `people_enabled`, `vehicle_enabled`, `non_vehicle_enabled`
  and `enhanced` in the motion section.
- The error a camera paired with a hub returns for a motion write without its
  sensitivity, and whether it accepts `digital_sensitivity` written alone.
- Whether `digital_sensitivity` of the baby cry and tamper detections can be
  written, and which of the word and the number they use.
- The requests, coordinate system and limits of the detection regions; the
  line and direction of the line crossing detection; the write of its
  schedule.
- The requests of the area intrusion settings.
- Whether the package sensitivity is a number or a text on the wire, and its
  exact range.
- The scale of the PIR sensitivity of the C720, the write of
  `setPirDetConfig` on any model, and the full list of models with
  `pirDetection`.
- How the eleven person sensitivity levels the Tapo app offers a C500 map to
  the number on the wire.
- Whether a C560WS reports its AI person detection as bit 19 of `events_1`
  (type 20, face); the names of the event types 29, 32, 34 and 35.
- Whether the D210 ever updates its last alarm, in `getLastAlarmInfo` or in
  the discovery answer.
- The meaning and the requests of `markerBox` and `antiTheft`.
- The names of the alarm triggers other than `motion` and `people`, and
  which detections set off the alarm on firmware without a trigger list.
- Where the choice of the detections that notify is kept.
- Whether any Tapo firmware sends the `MyRuleDetector` and `UserAlarm/IVA`
  ONVIF topics, which no Tapo device read announces.
- Whether `alarmDetection` is the smoke and CO alarm sound detection; whether
  any model offers loitering or sound level detection; the requests of the
  face and baby monitor detections.
