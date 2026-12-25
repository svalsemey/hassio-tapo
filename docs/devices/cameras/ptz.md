# Camera pan, tilt and tracking

This document describes the motorised functions of the Tapo cameras that
speak the camera dialect: pan and tilt moves, presets, patrols, calibration,
automatic tracking of a moving target and the link between the two lenses of
a dual-lens camera. The cameras with a pan and tilt motor are the C200, C210,
C220, C225, C246D, C520WS, TC40 and TC70 (and, unconfirmed, the C230,
C530W, C545D, TC71 and TC72). For each function it gives the requests, their members with
type, range and enumeration, the models and firmware differences, the known
quirks, and what the integration does with it in version 0.0.1: its buttons,
selects, switches, numbers and actions, each with its status.

Image and light settings, including privacy mode, are in
[image-and-light.md](image-and-light.md). The request dialect (method and
params, batches, native `get`/`set`/`do` verbs, child relay, error codes) is
described in [protocols/requests.md](../../protocols/requests.md), and the
camera refresh cycle in [README.md](README.md).

## At a glance

| Function | Request | Integration | Status |
|---|---|---|---|
| [Step move](#step-moves) | `motorMove` | buttons `pan_left`, `pan_right`, `tilt_up`, `tilt_down`, number `move_step` | Implemented |
| [Move by angle](#moves-by-angle) | `relativeMove` | none | Not implemented |
| [Absolute move, continuous move, stop](#absolute-and-continuous-moves) | `absoluteMove`, `stopMove` (params Unconfirmed) | none | Not implemented |
| [Speed](#range-units-and-speed) | no parameter known | none | Not implemented |
| [List presets](#reading-the-presets) | `getPresetConfig` | options of select `preset` | Implemented |
| [Go to a preset](#going-to-a-preset) | `motorMoveToPreset` | select `preset` | Implemented |
| [Save a preset](#saving-a-preset) | `addMotorPostion` | action `tapo_kasa.save_preset` | Implemented |
| [Delete a preset](#deleting-a-preset) | `deletePreset` | action `tapo_kasa.delete_preset` | Implemented |
| [Rename a preset](#renaming-a-preset) | none known | none | Not implemented |
| [Axis patrol (cruise)](#axis-patrol) | `cruiseMove`, `cruiseStop` | select `patrol` | Implemented |
| [Preset patrol](#preset-patrol) | `getPatrolAction`, `setPatrolStatus` | switch `preset_patrol` | Implemented |
| [Patrol schedule](#patrol-schedule) | `getPatrolSchedule` | none | Not implemented |
| [Calibration](#calibration) | `manualCalibrate` | button `ptz_calibrate` | Implemented |
| [Home and parking position](#home-parking-and-power-off-position) | none known | none | Not implemented |
| [Zoom](#zoom) | none | none | Not implemented (no camera with a zoom is known) |
| [Motion tracking](#motion-tracking) | `getTargetTrackConfig`, `setTargetTrackConfig` | switch `motion_tracking` | Partially implemented: only the on/off flag |
| [Tracking by kind of target](#tracking-by-kind-of-target) | `getSmartTrackConfig`, `setSmartTrackConfig` | switches `track_people`, `track_vehicles`, `track_pets` | Implemented |
| [Lens linkage of a dual-lens camera](#dual-lens-cameras-linkage-between-the-lenses) | `getDualCamLinkage`, `setDualCamLinkage`, `readLinkageTargetSetting`, `modifyLinkageTargetSetting` | select `lens_linkage`, switches `linked_tracking_*` | Implemented |
| [Panoramic view, tap to locate](#other-motor-functions) | unknown | none | Not implemented |

## Models with a motor

Every camera that lists the `ptz` component has a pan and tilt motor and also
lists `targetTrack`. The other motor components are optional extras.

| Model | Hardware and firmware seen | `ptz` | `targetTrack` | `patrol` | `smartTrack` | `panoramicView` | Notes |
|---|---|---|---|---|---|---|---|
| C200 | 1.0, 1.3.17 | 1 | 1 | | | | Legacy firmware; motor capability in degrees |
| C210 | 1.0 1.4.7; 2.0 1.4.2, 1.4.3, 1.3.11 | 1 | 1 | | | 1 (firmware 1.4.x) | 1.3.11 is legacy firmware with a normalised motor capability |
| C220 | 1.0, 1.2.2 and 1.2.5 | 1 | 1 | 1 | 1 | 1 | |
| C225 | 2.0, 1.0.11 | 1 | 1 | 1 | 1 | 1 | |
| C246D | | listed | | | | | Dual lens: a fixed wide lens and a moving lens; `ptz` is listed by the camera itself; the rest of its component list is not documented |
| C520WS | 1.0, 1.2.8 | 1 | 1 | 1 | 1 | 1 | Outdoor. Hardware 2.0 with firmware 1.2.6 refuses the native `do` move with -40107 |
| TC40 | 2.0, 1.0.4 | 1 | 1 | 1 | | | Outdoor |
| TC70 | 3.0, 1.3.11 | 1 | 1 | | | | Legacy firmware |
| C230, C530W, C545D, TC71, TC72 | | | | | | | Unconfirmed: a pan and tilt motor is expected; component lists not known. The Tapo app offers the C530W a surveillance mode that patrols its presets |

The figures in the component columns are component versions.

### Detecting the motor

- **Component.** `ptz` in the component list (`getAppComponentList`) is the
  reliable test, and `getPresetConfig` is answered exactly by the cameras
  that list it.
- **`module_spec`.** The native `get` of `function` `module_spec` holds a
  `ptz` flag, a `motor` flag and a `device_share` list that may name
  `"motor"`. None is reliable: `ptz` reads `"1"` on fixed cameras too (C101,
  C325WB, TD21 among others), `motor` reads `"0"` on most pan and tilt
  cameras, and `device_share` names `"motor"` on fixed models.
- **Motor capability.** The native `get` of the motor capability (below) is
  answered by legacy firmware only.

The integration takes the `ptz` component as the test: the presets read
`PRESETS` (`getPresetConfig`) is only sent to a device that lists it
(`custom_components/tapo_kasa/client/catalog.py`), and every motor button and
select exists once that read is answered. The motion tracking read
`TARGET_TRACK` needs the `targetTrack` component. The reads `SMART_TRACK`,
`PATROL` and the lens linkage reads are sent to every camera and doorbell; a
device that refuses one stops getting it after 10 refusals in a row
(`client/device.py`, `_MAX_FAILURES`).

### Motor capability (legacy firmware)

Request: native `get` with `{"method": "get", "motor": {"name": ["capability"]}}`
(batch name `getMotorCapability`). Only legacy firmware answers it, with one
of two unrelated vocabularies, and with the legacy meta members (`".name"`,
`".type"`). Current firmware does not answer it, so a client cannot learn the
travel range from it.

C200 1.3.17 (motor coordinates):

| Member | Value | Meaning |
|---|---|---|
| `x_coord_min`, `x_coord_max` | `"-170"`, `"170"` | Pan range, in degrees |
| `y_coord_min`, `y_coord_max` | `"-35"`, `"35"` | Tilt range, in degrees |
| `x_max_speed`, `y_max_speed` | `"9"`, `"9"` | Highest speed of each axis, unit unknown |
| `calibrate`, `preset` | `"enabled"` | Calibration and presets offered |
| `simultaneous` | `"disabled"` | Unconfirmed: pan and tilt cannot move at the same time |
| `lens_mask_no_moving` | `"1"` | The motor does not move while privacy mode is on |

C210 2.0 1.3.11 and TC70 3.0 1.3.11 (normalised positions):

| Member | Value | Meaning |
|---|---|---|
| `position_pan_range`, `position_tilt_range` | `["-1.000000", "1.000000"]` | Normalised range of each axis |
| `speed_pan_max` | `"1.00000"` (five decimals) | Highest pan speed, normalised |
| `speed_tilt_max` | `"1.000000"` (six decimals) | Highest tilt speed, normalised |
| `preset_number_max` | `"8"` | Most presets the camera stores |
| `poweroff_save_time_range` | `["10", "600"]` | Unconfirmed: seconds, see [Home, parking and power-off position](#home-parking-and-power-off-position) |
| `eflip_mode` | `["off", "on"]` | Electronic image flip |
| `reverse_mode` | `["off", "on", "auto"]` | Unconfirmed: inversion of the motor directions, for example with a flipped image |
| `manual_control_level` | `["low", "normal", "high"]` | Unconfirmed: speed of manual moves |
| `manual_control_mode` | `["compatible", "pedestrian", "motor_vehicle", "non_motor_vehicle", "self_adaptive"]` | Unconfirmed meaning |
| `home_position_mode` | `"none"` | No home position |
| `absolute_move_supported`, `relative_move_supported`, `continuous_move_supported`, `calibrate_supported`, `preset_supported`, `poweroff_save_supported` | `"1"` | Functions offered |
| `limit_supported`, `park_supported`, `pattern_supported`, `plan_supported`, `scan_supported`, `tour_supported` | `"0"` | Functions not offered |

The integration does not send this read.

## Moving the motor

The camera reports neither the current position of the motor, nor the preset
it stands on, nor whether the motor is moving. Only the running preset patrol
is reported (see [Preset patrol](#preset-patrol)). A move request is answered
with an empty `result` once the camera accepts it. Unconfirmed: whether the
answer comes before or after the end of the move.

### Step moves

| Item | Value |
|---|---|
| Method | `motorMove` |
| Params | `{"motor": {"move": {"x_coord": "15", "y_coord": "0"}}}` |
| `x_coord` | whole number as a text; positive pans right, negative pans left; `"0"` does not pan |
| `y_coord` | whole number as a text; positive tilts up, negative tilts down; `"0"` does not tilt |
| Unit | Unconfirmed: degrees are likely, since the C200 capability gives its pan range as -170 to 170 and its tilt range as -35 to 35 |
| Native form | `{"method": "do", "motor": {"move": {"x_coord": "15", "y_coord": "0"}}}` |

- The step is relative to the current position. A move past the end of the
  travel is refused with `-64304` (end stop reached), and a move towards an
  area the user masked for the motor with `-64336`. Unconfirmed: whether the
  motor first moves up to the end stop or to the edge of the area, and how
  such an area is defined in the Tapo app.
- Firmware differences: older firmware accepts the native form. The C520WS
  hardware 2.0 with firmware 1.2.6 refuses the native `do` form with
  `-40107` (Builds 260528 and 260628); on Build 260528, a generic method or
  a `motor` section without `move` is refused with `-40209`, while the
  named method `motorMove` works, and so does `manualCalibrate`.
- A positive `x_coord` pans right on the TC72, the C520WS and the C225.

What the integration does (`custom_components/tapo_kasa/button.py`,
`BUTTONS`, `_move`):

| Button | Name | Direction | Params sent with the default step |
|---|---|---|---|
| `pan_left` | Pan left | (-1, 0) | `{"motor": {"move": {"x_coord": "-15", "y_coord": "0"}}}` |
| `pan_right` | Pan right | (1, 0) | `{"motor": {"move": {"x_coord": "15", "y_coord": "0"}}}` |
| `tilt_up` | Tilt up | (0, 1) | `{"motor": {"move": {"x_coord": "0", "y_coord": "15"}}}` |
| `tilt_down` | Tilt down | (0, -1) | `{"motor": {"move": {"x_coord": "0", "y_coord": "-15"}}}` |

- The buttons have no category and are enabled by default. They exist once
  the presets read is answered (so on cameras listing `ptz`) and are
  unavailable while privacy mode is on (`entity.py`, `privacy_off`).
- Each press sends one `motorMove` with the direction multiplied by the step,
  and the device is not read again afterwards (a move changes nothing the
  device reports).
- The step comes from the number `move_step` (Move step) of the same device
  (`number.py`, `PARAMETERS`; `const.py`, `DEFAULT_MOVE_STEP`): a slider from
  5 to 120 in steps of 5, default 15, configuration category. It sends
  nothing to the device; its value is kept by the coordinator of the device
  for the buttons and restored after a restart of Home Assistant. A stored
  value outside the range or off the step falls back to 15, as does a
  disabled or empty entity.
- A move refused because the motor is busy is retried once after stopping
  the patrol (see [Motor busy](#motor-busy)).
- Status: Implemented.

### Moves by angle

| Item | Value |
|---|---|
| Method | `relativeMove` |
| Params | `{"motor": {"movestep": {"direction": "<angle>"}}}`, the angle a whole number from 0 to 359 as a text |
| Four directions in use | `"0"` (clockwise), `"180"` (counter-clockwise), `"90"` (vertical), `"270"` (horizontal) |

The C520WS hardware 2.0 with firmware 1.2.6 also takes `relativeMove` with
the params of a step move,
`{"motor": {"move": {"x_coord": "15", "y_coord": "0"}}}`. Unconfirmed: the
geometry of the angle (which way 0 points, how far one request moves) and
the result of angles other than the four; moving a camera with `"45"` and
comparing stills would tell.

What the integration does: no entity or action sends `relativeMove`; the
device layer only counts it among the motor requests that are retried when
the motor is busy (`client/device.py`, `_MOTOR_METHODS`). Status: Not
implemented.

### Absolute and continuous moves

Unconfirmed: method names `absoluteMove` and `stopMove` are accepted by
current firmware (C520WS 1.2.6), with a `motor` section; a request of each
would confirm it. The legacy capability announces
absolute, relative and continuous moves. Unconfirmed: the params of
`absoluteMove` (normalised positions from -1 to 1 like those of the presets
are likely), of a continuous move and of `stopMove`; a capture of the Tapo
app while it drags the image would give them.

Status: Not implemented.

### Range, units and speed

- **Range.** Current firmware gives no travel range. The C200 1.3.17 pans
  from -170 to 170 and tilts from -35 to 35 (degrees). Legacy firmware with
  normalised positions gives -1 to 1 on both axes, and presets are saved in
  that normalised form on every firmware.
- **Speed.** No request parameter sets the speed. The legacy capability gives
  a highest speed (`"9"` on the C200, `"1.00000"` normalised on the C210
  1.3.11 and the TC70) and `manual_control_level` low, normal, high.
  Unconfirmed: how the Tapo app sets it.
- **Image flip.** Unconfirmed: whether a camera whose image is flipped (see
  [image-and-light.md](image-and-light.md#image-flip-and-rotation)) inverts
  the direction of its moves; the legacy capability `reverse_mode` (`off`,
  `on`, `auto`) suggests a setting for it. Pressing Pan left on a flipped
  camera would tell.

The integration sends no range and no speed: the step of `move_step` is
written as it is. Status: Not implemented for the speed.

### Motor busy

A move sent while the motor is busy, for example during an axis patrol, is
refused with `-64303`. Stopping the patrol with `cruiseStop` frees the motor.

What the integration does (`client/device.py`, `TapoKasaDevice._async_send`,
`_MOTOR_METHODS`, `STOP_PATROL` in `client/catalog.py`): when a motor request
(`motorMove`, `motorMoveToPreset`, `relativeMove`, `cruiseMove`,
`manualCalibrate`, or a native `do` with a `motor` module) is refused with
`-64303`, it sends `cruiseStop` with `{"motor": {"cruise_stop": {}}}`, then
the request once more. A second refusal is raised as the translated error
`motor_busy` ("The motor of the camera is busy, try again once it stops").
Status: Implemented.

## Presets

A preset is a saved position of the motor, with a name.

### Reading the presets

| Item | Value |
|---|---|
| Component | `ptz` |
| Read | `getPresetConfig` with `{"preset": {"name": ["preset"]}}` |
| Answer | `preset.preset`, a column store: parallel lists of equal length, one position per preset |

| Member of `preset.preset` | Type | Values |
|---|---|---|
| `id` | list of texts | identifiers made of digits, starting at `"1"`; Unconfirmed: whether they stay contiguous after a deletion |
| `name` | list of texts | names given by the user |
| `position_pan` | list of texts | number with six decimals from -1 to 1 (`"0.125000"`) |
| `position_tilt` | list of texts | number with six decimals from -1 to 1 (`"-0.250000"`) |
| `read_only` | list of bits as texts | `"0"` |
| `position_zoom` | list | always empty, even when the other lists are not; absent on legacy firmware. It must not be paired with the other lists. |

Example with two presets (made-up names):

```json
{"preset": {"preset": {
  "id": ["1", "2"],
  "name": ["Front door", "Window"],
  "position_pan": ["-0.412500", "0.250000"],
  "position_tilt": ["0.118750", "-1.000000"],
  "read_only": ["0", "0"],
  "position_zoom": []
}}}
```

- A camera without any preset answers every list empty.
- Positions are normalised on every firmware, including legacy firmware whose
  motor capability speaks in degrees.
- A C220 with firmware 1.1.1 (Build 250818) answers every list empty,
  `read_only` and `position_zoom` included, while presets are set in the
  Tapo app and a preset patrol runs. Unconfirmed: whether another read gives
  its presets.

What the integration does (`entity.py`, `presets`): the presets are read on
every refresh and paired by position from `id` and `name`, keeping only pairs
of two texts. They give the options of the select `preset` and are checked
by the actions. Preset names are redacted from diagnostics
(`diagnostics.py`).

### Going to a preset

| Item | Value |
|---|---|
| Method | `motorMoveToPreset` |
| Params | `{"preset": {"goto_preset": {"id": "1"}}}` |
| Errors | `-64302` or `-64321` when the preset no longer exists; `-40214` has been seen now and then on the C200, the C210 (firmware 1.4.7) and the C246D (Unconfirmed meaning) |

What the integration does: select `preset` (Preset), no category
(`select.py`, `SELECTS`, `_preset_choices`, `_labelled`, `_presets_usable`).

- Options: one per preset, labelled by its name. A preset without a name is
  labelled by its identifier; a name shared by several presets is followed by
  the identifier of each (`Window (2)`, `Window (5)`), so every preset can be
  picked.
- Since the presets come from the device, at most the first 64 presets are offered, and any label longer than 255 characters (the longest state Home Assistant keeps) is left out; a list cut either way is logged once at debug level (`_offered` in `custom_components/tapo_kasa/entity.py`).
- Picking an option sends `motorMoveToPreset` with the identifier of the
  preset. The device is not read again afterwards.
- The select never shows a current option, since the camera does not report
  the preset it stands on.
- It exists once the presets read is answered, and is unavailable while
  privacy mode is on or the camera has no preset.
- A busy motor is handled as described in [Motor busy](#motor-busy); a
  missing preset is raised as the translated error `preset_not_found` ("The
  preset no longer exists on the camera").
- Status: Implemented. No action goes to a preset: the select stands for it
  (`select.select_option`).

### Saving a preset

| Item | Value |
|---|---|
| Method | `addMotorPostion` (spelled so by the firmware) |
| Params | `{"preset": {"set_preset": {"name": "Gate", "save_ptz": "1"}}}` |
| Effect | saves the current position of the motor under the name; the camera chooses the identifier |
| Limits | 8 presets on the C210 1.3.11 and the TC70 (`preset_number_max`); a camera that is full answers `-64306` |
| Errors | `-64305` when the motor is moving; `-64306` when full |

Unconfirmed: the longest name accepted, whether two presets may share a name
(the integration copes with it), the identifier given to a new preset, and
what `save_ptz` `"0"` does. Saving presets until the camera refuses, with
names of growing length, would tell.

What the integration does: action `tapo_kasa.save_preset` (Save preset) on
camera entities (`services.py`, `save_preset_request`, `SAVE_PRESET_SCHEMA`;
`camera.py`, `TapoKasaCamera.async_save_preset`; `services.yaml`).

| Field | Rules |
|---|---|
| `name` (required) | text, stripped, at least one character; a name made of ASCII digits only is refused (`service_preset_name_digits`), because `delete_preset` takes such a text for an identifier |

- A camera without presets read (no `ptz`) is refused with
  `service_presets_unsupported` ("The camera has no pan and tilt presets"),
  before anything is sent.
- The device is read again after the write, so the new preset appears in the
  select at once.
- A full camera gives the translated error `presets_full` ("The camera cannot
  store more presets"). `-64305` is not translated by name: it comes as
  `method_refused` with the method and the code.
- An action targeting several camera entities of one device acts once per
  device.
- Status: Implemented.

### Deleting a preset

| Item | Value |
|---|---|
| Method | `deletePreset` |
| Params | `{"preset": {"remove_preset": {"id": ["2"]}}}`; `id` is a list |

- Unconfirmed: a C230 answers success while keeping the preset, on a
  firmware not known; reading the presets after the delete would confirm it.
- Unconfirmed: whether several identifiers may be deleted in one request.

What the integration does: action `tapo_kasa.delete_preset` (Delete preset)
on camera entities (`services.py`, `delete_preset_request`,
`DELETE_PRESET_SCHEMA`; `camera.py`, `TapoKasaCamera.async_delete_preset`).

| Field | Rules |
|---|---|
| `preset` (required) | text, stripped, at least one character: the identifier or the name of a preset |

- An identifier takes precedence over a name.
- A name shared by several presets is refused with `service_preset_ambiguous`,
  an unknown one with `service_preset_unknown`; a camera without presets with
  `service_presets_unsupported`. Nothing is sent in these cases.
- One identifier is deleted per call. The device is read again afterwards.
- Status: Implemented.

### Renaming a preset

No request that renames a preset is known. Unconfirmed: whether
`addMotorPostion` with `save_ptz` `"0"` and an existing identifier renames
it. Status: Not implemented (delete and save again instead).

## Patrols

Two kinds of patrol exist: the axis patrol (cruise), where the motor sweeps
one axis back and forth, and the preset patrol (surveillance mode in the
Tapo app), where the motor goes from preset to preset.

### Axis patrol

| Item | Value |
|---|---|
| Start | `cruiseMove` with `{"motor": {"cruise": {"coord": "x"}}}` (horizontal) or `"y"` (vertical) |
| Stop | `cruiseStop` with `{"motor": {"cruise_stop": {}}}` |
| State | not reported |

The motor sweeps until stopped. While it sweeps, other moves are refused with
`-64303` (motor busy). Unconfirmed: whether the sweep stops by itself after a
while, or when the camera restarts.

What the integration does: select `patrol` (Patrol), no category (`select.py`,
`SELECTS`, `_PATROLS`).

| Option | Label | Request |
|---|---|---|
| `off` | Off | `cruiseStop` with `{"motor": {"cruise_stop": {}}}` |
| `horizontal` | Horizontal | `cruiseMove` with `{"motor": {"cruise": {"coord": "x"}}}` |
| `vertical` | Vertical | `cruiseMove` with `{"motor": {"cruise": {"coord": "y"}}}` |

- It exists once the presets read is answered and is unavailable while
  privacy mode is on.
- It never shows a current option, as the camera does not report the sweep.
- The device is not read again after a pick.
- Status: Implemented.

### Preset patrol

| Item | Value |
|---|---|
| Component | `patrol` (C220, C225, C520WS, TC40) |
| Read | `getPatrolAction` with `{"patrol": {"get_patrol_action": {}}}` → `patrol.patrol.action` |
| Values of `action` | `"idle"` when no patrol runs. Unconfirmed: the value while a patrol runs |
| Write | `setPatrolStatus` with `{"patrol": {"set_patrol_status": {"value": "on"}}}`; Unconfirmed: the values accepted (the integration sends `"on"` and `"off"`) |

Unconfirmed: the order and the dwell time of the presets in a preset patrol,
and whether it needs two presets or more; a patrol started with one preset
would tell.

What the integration does: switch `preset_patrol` (Preset patrol), no
category (`switch.py`, `SWITCHES`, `_patrolling`).

- It exists on devices that list the `ptz` component and answer
  `getPatrolAction`.
- It is on while `action` is a non-empty text other than `"idle"`.
- It writes `setPatrolStatus` with `"on"` or `"off"`, then reads the device
  again.
- Status: Implemented.

### Patrol schedule

`getPatrolSchedule` with `{"patrol": {"get_patrol_schedule": {}}}` answers
under `patrol.patrol`, like `getPatrolAction`. Its answer is expected to
hold whether the patrol is set on and its schedule, while `action` of
`getPatrolAction` tells what the motor does at the moment. Unconfirmed: its
members and its write; answers taken with the patrol on and off would give
them. Status: Not implemented: the patrol switch takes its state from
`getPatrolAction` only.

## Calibration

| Item | Value |
|---|---|
| Method | `manualCalibrate` |
| Params | `{"motor": {"manual_cali": ""}}` |
| Effect | the motor runs to its end stops to find its zero position again, then returns |

Calibrating helps when moves or presets drift, for example after the camera
was turned by hand. The legacy capability announces it (`calibrate`
`"enabled"`, `calibrate_supported` `"1"`). Unconfirmed: how long it takes,
where the motor stops afterwards, and whether the answer comes before the
end; timing a calibration on a C210 would tell. The C520WS hardware 2.0
with firmware 1.2.6, which refuses the native `do` move, takes
`manualCalibrate`.

What the integration does: button `ptz_calibrate` (PTZ calibrate),
configuration category, disabled by default (`button.py`, `BUTTONS`). It
exists once the presets read is answered, is unavailable while privacy mode
is on, and sends `manualCalibrate` without reading the device again. A busy
motor is handled as in [Motor busy](#motor-busy). Status: Implemented.

## Home, parking and power-off position

- No home position is known: the legacy capability gives
  `home_position_mode` `"none"` and `park_supported` `"0"`.
- The legacy capability gives `poweroff_save_supported` `"1"` and
  `poweroff_save_time_range` `["10", "600"]`. Unconfirmed: that the camera
  goes back, after a power loss, to the position it held for longer than a
  time in that range (seconds), and the request that sets it.

Status: Not implemented. A preset can stand for a home position.

## Zoom

No camera of the camera dialect with an optical zoom is known.
`preset.preset.position_zoom` is always an empty list. The dual-lens C246D
gets a closer view from its second lens, not from a zoom. Status: Not
implemented (nothing to implement).

## Motion tracking

The camera turns to follow a moving target.

| Item | Value |
|---|---|
| Component | `targetTrack`, listed together with `ptz` |
| Read | `getTargetTrackConfig` with `{"target_track": {"name": ["target_track_info"]}}` |
| Write | `setTargetTrackConfig` with `{"target_track": {"target_track_info": {"enabled": "on"}}}` |

| Member of `target_track.target_track_info` | Values seen | Meaning |
|---|---|---|
| `enabled` | `"on"`, `"off"` | Tracking on or off |
| `back_time` | `"30"` | Unconfirmed: seconds after the target is lost before the camera returns; absent on legacy firmware |
| `track_mode` | `"pantilt"` | Unconfirmed: other values |
| `track_time` | `"0"` | Unconfirmed meaning |

`module_spec` also holds a `target_track` flag (`"0"`, `"1"` or `"1.0"`),
which is not used to detect the function.

What the integration does: switch `motion_tracking` (Motion tracking),
configuration category (`switch.py`, `SWITCHES`). It reads `TARGET_TRACK` at
`target_track.target_track_info.enabled` and writes `setTargetTrackConfig`
with `"on"` or `"off"`. Status: Partially implemented (`back_time`,
`track_mode` and `track_time` are neither shown nor written).

## Tracking by kind of target

Some cameras restrict tracking to people, vehicles or pets.

| Item | Value |
|---|---|
| Component | `smartTrack` (C220, C225, C520WS) |
| Read | `getSmartTrackConfig` with `{"smart_track": {"name": "smart_track_info"}}` |
| Members | `smart_track.smart_track_info.people_enabled`, `vehicle_enabled`, `pet_enabled`: `"on"` or `"off"` |
| Write | `setSmartTrackConfig` with `{"smart_track": {"smart_track_info": {"people_enabled": "on"}}}`, one member at a time |

Unconfirmed: whether these flags have any effect while motion tracking is
off, and what is tracked when all three are off.

What the integration does: switches `track_people` (Track people),
`track_vehicles` (Track vehicles) and `track_pets` (Track pets),
configuration category (`switch.py`, `SWITCHES`). Each reads its member of
`SMART_TRACK` and writes only that member through `setSmartTrackConfig`. They
exist when the camera answers the read, without a component check. Status:
Implemented.

## Dual-lens cameras: linkage between the lenses

On a dual-lens camera with a fixed wide lens and a moving lens (C246D,
C545D), the moving lens can follow what the fixed lens sees. The lenses
themselves are listed by `getAllChnInfo` (see
[image-and-light.md](image-and-light.md#multi-lens-cameras)).

| Item | Value |
|---|---|
| Read of the link | `getDualCamLinkage` with `{"dual_cam_linkage": {"name": "linkage_state"}}` → `dual_cam_linkage.linkage_state` |
| Members | `enabled`: `"on"` or `"off"`; `linkage_type`: `0` or `1`, a number when written, reported as a number or as digits in a text |
| Write of the link | `setDualCamLinkage` with `{"dual_cam_linkage": {"linkage_state": {"enabled": "on", "linkage_type": 0}}}` |
| Capability of the targets | `getLinkageTargetCapability` with `{"dual_cam_linkage": {"name": "linkage_target_capability"}}` → `dual_cam_linkage.linkage_target_capability`, holding `people`, `vehicle` and `pet` (or `people_support`, `vehicle_support`, `pet_support` on some firmware) as `"1"` or `"0"` |
| Read of the targets | `readLinkageTargetSetting` with `{"dual_cam_linkage": {"read_linkage_target_setting": {}}}` → `dual_cam_linkage.people_enabled`, `vehicle_enabled`, `pet_enabled` |
| Write of the targets | `modifyLinkageTargetSetting` with `{"dual_cam_linkage": {"modify_linkage_target_setting": {"people_enabled": "on"}}}` |

| `linkage_type` | Meaning |
|---|---|
| `0` | Continuous tracking: the moving lens keeps following the target. |
| `1` | Fixed view tracking. Unconfirmed: the moving lens turns to the target and holds a fixed view. |

The C545D also offers "tap to locate" in the Tapo app (pointing the moving
lens at a spot of the wide image). Unconfirmed: its request; a capture of
the app would give it.

What the integration does:

| Entity | Behaviour |
|---|---|
| Select `lens_linkage` (Lens linkage), configuration category | Exists when `linkage_state.enabled` is a text. Options `off` (Off) → `{"enabled": "off"}`, `continuous` (Continuous tracking) → `{"enabled": "on", "linkage_type": 0}`, `fixed_view` (Fixed view tracking) → `{"enabled": "on", "linkage_type": 1}`, written through `setDualCamLinkage` (`select.py`, `SELECTS`, `_LENS_LINKAGES`, `_linkage_option`). |
| Switches `linked_tracking_people`, `linked_tracking_vehicles`, `linked_tracking_pets` (Linked tracking of people, vehicles, pets), configuration category | Each exists only when the capability holds `"1"` for its target, under its name or with the `_support` suffix. Each reads its member of `readLinkageTargetSetting` and writes it through `modifyLinkageTargetSetting` (`switch.py`, `SWITCHES`, `_links_target`). |

Status: Implemented. Tap to locate is Not implemented.

## Other motor functions

- **Panoramic view.** The `panoramicView` component (C210 firmware 1.4.x,
  C220, C225, C520WS) stands for the panorama the Tapo app builds by sweeping
  the motor. Unconfirmed: its requests. Not implemented.
- **Patterns, scans, tours, limits.** The legacy capability marks them not
  offered (`pattern_supported`, `scan_supported`, `tour_supported`,
  `limit_supported` all `"0"`).

## Privacy mode and the motor

While privacy mode is on (`lens_mask.lens_mask_info.enabled` `"on"`, see
[image-and-light.md](image-and-light.md#privacy-mode)), the camera refuses
moves and preset moves with `-64324`. The legacy capability of the C200
states it as `lens_mask_no_moving` `"1"`. Unconfirmed: the same refusal for
the axis patrol, the preset patrol and the calibration; sending each with
privacy mode on would tell.

Unconfirmed: whether the camera turns its lens away (into its body) when
privacy mode goes on and back when it goes off, and whether a move sent at
once after privacy mode goes off is refused while the lens returns.

What the integration does: the four move buttons, the calibration button, the
preset select and the patrol select are unavailable while privacy mode is on
(`entity.py`, `privacy_off`). The preset patrol switch, the tracking switches
and the linkage entities stay available; a refusal is raised as the
translated error `privacy_mode_on`. Status: Implemented.

## Hub children

No camera paired with an H200 family hub is known to have a motor: the known
children are battery cameras and doorbells. The requests of this document
would reach a child through the hub relay (`controlChild`, see
[camera-hubs.md](../camera-hubs.md) and
[protocols/requests.md](../../protocols/requests.md)), and the integration
treats a child like a camera reached directly: the motor entities exist only
if the child lists `ptz` and answers the presets read, and the busy motor
retry sends `cruiseStop` to the same child.

## Errors

| Code | Meaning | Translated error of the integration |
|---|---|---|
| `-64303` | Motor busy (for example during an axis patrol) | retried once after `cruiseStop`, then `motor_busy`: "The motor of the camera is busy, try again once it stops" |
| `-64304` | End stop reached, the motor cannot turn further | `motor_end_stop`: "The camera cannot turn further in this direction" |
| `-64336` | Move towards an area masked for the motor | `motor_masked_area`: "The camera cannot turn towards a masked area" |
| `-64302`, `-64321` | Preset not found, preset deleted | `preset_not_found`: "The preset no longer exists on the camera" |
| `-64306` | Presets full | `presets_full`: "The camera cannot store more presets" |
| `-64305` | Preset added while the motor moves | `method_refused` with the method and the code |
| `-64324` | Refused because privacy mode is on | `privacy_mode_on`: "The device refuses this request while privacy mode is on" |
| `-40214` | Seen now and then on `motorMoveToPreset` (C200, C210, C246D); Unconfirmed meaning | `method_refused` |
| `-40107` | Native `do` move refused (C520WS hardware 2.0, firmware 1.2.6) | not met: the integration sends `motorMove` |
| `-40209` | Invalid arguments, for example a `motor` section without `move` | `invalid_params` with the method |
| `-40106`, `-40105`, `-40210` | Method or section not supported | a read is held back then given up; a write raises `unsupported_setting` (`-40106`), `invalid_params` (`-40210`) or `method_refused` (`-40105`) |

The translation of the codes is in `custom_components/tapo_kasa/coordinator.py`
(`_REFUSAL_KEYS`, `error_translation`); the texts are in `strings.json`
under `exceptions`.

## Integration summary

| Platform and key | Name | Category | Exists when | Unavailable when | Request | Device read again |
|---|---|---|---|---|---|---|
| button `pan_left`, `pan_right`, `tilt_up`, `tilt_down` | Pan left, Pan right, Tilt up, Tilt down | none | presets read answered (`ptz`) | privacy mode on | `motorMove`, step from `move_step` | no |
| button `ptz_calibrate` | PTZ calibrate | configuration, disabled by default | presets read answered | privacy mode on | `manualCalibrate` | no |
| number `move_step` | Move step | configuration | presets read answered | presets read not reported | none: a parameter of the move buttons, 5 to 120 in steps of 5, default 15, restored after a restart | n/a |
| select `preset` | Preset | none | presets read answered | privacy mode on, or no preset | `motorMoveToPreset` | no |
| select `patrol` | Patrol | none | presets read answered | privacy mode on | `cruiseMove` or `cruiseStop` | no |
| switch `preset_patrol` | Preset patrol | none | `ptz` listed and `getPatrolAction` answered | not reported | `setPatrolStatus` | yes |
| switch `motion_tracking` | Motion tracking | configuration | `targetTrack` listed and answered | not reported | `setTargetTrackConfig` | yes |
| switch `track_people`, `track_vehicles`, `track_pets` | Track people, Track vehicles, Track pets | configuration | `getSmartTrackConfig` answered | not reported | `setSmartTrackConfig` | yes |
| select `lens_linkage` | Lens linkage | configuration | `linkage_state.enabled` reported | not reported | `setDualCamLinkage` | yes |
| switch `linked_tracking_people`, `linked_tracking_vehicles`, `linked_tracking_pets` | Linked tracking of people, vehicles, pets | configuration | capability `"1"` for the target | not reported | `modifyLinkageTargetSetting` | yes |
| action `tapo_kasa.save_preset` | Save preset | camera entities | registered for every camera entity of the integration | refused when the device has no presets read | `addMotorPostion` | yes |
| action `tapo_kasa.delete_preset` | Delete preset | camera entities | registered for every camera entity of the integration | refused when the device has no presets read, or the preset is ambiguous or unknown | `deletePreset` | yes |

Source files: `custom_components/tapo_kasa/button.py` (`BUTTONS`),
`number.py` (`PARAMETERS`), `select.py` (`SELECTS`), `switch.py`
(`SWITCHES`), `services.py`, `services.yaml`, `camera.py`, `entity.py`
(`privacy_off`, `presets`), `client/device.py` (`_MOTOR_METHODS`,
`_async_send`) and `client/catalog.py` (`PRESETS`, `TARGET_TRACK`,
`SMART_TRACK`, `PATROL`, `LENS_LINKAGE`, `LINKAGE_TARGETS`,
`LINKAGE_CAPABILITY`, `STOP_PATROL`). Every write of these platforms is sent
one at a time (`PARALLEL_UPDATES = 1`).

Not implemented: moves by angle, absolute and continuous moves and their
stop, speed, preset rename, a go-to-preset action (the select stands for it),
the patrol schedule, the motion tracking settings beyond its switch, home and
power-off positions, panoramic view and tap to locate.

## Unconfirmed points

1. Whether the answer to a move, a preset move or a calibration comes before
   or after the end of the motion.
2. The unit of `x_coord` and `y_coord` of `motorMove` on current firmware.
3. The geometry of `relativeMove` and the effect of angles other than 0, 90,
   180 and 270.
4. The params of `absoluteMove`, of a continuous move and of `stopMove`.
5. How the Tapo app sets the motor speed.
6. Whether a flipped image inverts the motor directions, and the role of
   `reverse_mode`.
7. Whether preset identifiers stay contiguous after a deletion, the
   identifier given to a new preset, the longest name accepted, and whether
   names must be unique.
8. What `save_ptz` `"0"` does, and whether a preset can be renamed.
9. Whether `deletePreset` takes several identifiers, and on which firmware a
   delete answers success without deleting.
10. Another read of the presets on the C220 1.1.1, which answers every list
    empty.
11. The meaning of `-40214` on `motorMoveToPreset`.
12. Whether the axis patrol stops by itself.
13. The value of `patrol.patrol.action` while a preset patrol runs, the values
    `setPatrolStatus` accepts, and the order, dwell time and minimum number of
    presets of a preset patrol.
14. The answer and write of the patrol schedule.
15. The duration and end position of a calibration.
16. The power-off position behaviour behind `poweroff_save_time_range`.
17. The meaning of `back_time`, `track_mode` and `track_time` of motion
    tracking.
18. Whether the tracking-by-kind flags act while motion tracking is off.
19. The exact behaviour of the fixed view linkage, and the request of tap to
    locate.
20. The requests of the panoramic view.
21. Whether the axis patrol, the preset patrol and the calibration are
    refused with `-64324` in privacy mode, and whether the lens parks in
    privacy mode.
22. The meaning of `simultaneous`, `manual_control_level` and
    `manual_control_mode` of the legacy capability.
