# Camera image and light settings

This document describes the image and lighting settings of the Tapo cameras
and doorbells that speak the camera dialect: the C, TC and D families reached
directly (among them the C100, C101, C110, C120, C200, C210, C220, C225, C246D,
C320WS, C325WB, C460, C520WS, C710, C720, C840, TC40, TC55, TC65, TC70, D130,
D225 and TD21) and the battery cameras and doorbells paired with an H200
family hub (for example the D230). It covers privacy mode and privacy zones,
the status LED, day and night switching, night vision modes, image flip and
rotation, lens distortion correction, HDR, the exposure and colour settings,
the anti-flicker frequency, the video stream settings, the on-screen display,
and the three lamps a camera may carry: the white lamp (shown as a spotlight),
the floodlight and the night light. For each setting it gives the requests,
their members with type, range and enumeration, the models and firmware
differences, the known quirks, and what the integration does with it in
version 0.0.1.

Pan, tilt, presets, patrols and tracking are in [ptz.md](ptz.md). Detections
are in [detection.md](detection.md), the siren and light alarm in
[alarm.md](alarm.md), and the status LED is also listed with the other system
settings in [system.md](system.md). The request dialect (method and params,
batches, native `get`/`set`/`do` verbs, child relay, error codes) is described
in [protocols/requests.md](../../protocols/requests.md), and the camera
refresh cycle in [README.md](README.md).

## At a glance

| Setting | Read | Write | Integration entity | Status |
|---|---|---|---|---|
| [Privacy mode](#privacy-mode) | `getLensMaskConfig` | `setLensMaskConfig` | switch `privacy_mode`, camera on/off | Implemented |
| [Privacy zones](#privacy-zones) | `getCoverConfig` | `setCoverConfig` | switch `privacy_zones` | Partially implemented: the zones themselves are neither shown nor edited |
| [Status LED](#status-led) | `getLedStatus` | `setLedStatus` | switch `led` | Partially implemented: the `auto` position cannot be set |
| [Day and night switching](#day-and-night-switching) | `image.common.inf_type` | `setDayNightModeConfig` | select `day_night_mode` | Implemented |
| [Day and night thresholds and schedule](#thresholds-schedule-and-smart-infrared) | `image.common.inf_*`, `smartir*` | Unconfirmed | none | Not implemented |
| [Night vision mode](#night-vision-mode) | `image.switch.night_vision_mode` | `setNightVisionModeConfig` | select `night_vision_mode` | Implemented |
| [Image flip](#image-flip-and-rotation) | `image.switch.flip_type` | `setLdc`, `setRotationStatus` on a hub child | switch `flip` | Implemented |
| [Image rotation](#image-flip-and-rotation) | `image.switch.rotate_type` | Unconfirmed | none | Not implemented |
| [Lens distortion correction](#lens-distortion-correction) | `image.switch.ldc` | `setLdc` | switch `lens_distortion_correction` | Implemented |
| [HDR](#hdr) | `video.main.hdr` | `setHDR` | switch `hdr` | Implemented |
| [Exposure, colour, WDR and other image settings](#exposure-colour-and-other-image-settings) | `image.common`, `image.switch` | Unconfirmed | none | Not implemented |
| [Anti-flicker frequency](#anti-flicker-frequency) | `image.common.light_freq_mode` | `setLightFrequencyInfo` | select `light_frequency` | Implemented |
| [Video stream settings](#video-stream-settings) | `getVideoQualities`, `getVideoCapability` | none known | none (read for HDR only) | Not implemented |
| [On-screen display](#on-screen-display) | `getOsd` | native `set` of `OSD` | none | Not implemented |
| [White lamp lit on demand](#lighting-on-demand) | `getWhitelampStatus` | `reverseWhitelampStatus` | light `spotlight` | Implemented |
| [White lamp forced on](#forced-lamp) | `image.switch.force_wtl_state` | `setLdc` | light `forced_spotlight` | Implemented |
| [White lamp intensity](#intensity) | `image.switch.wtl_intensity_level` | `setWhitelampConfig` | number `spotlight_intensity` | Implemented |
| [White lamp lighting time](#lighting-time) | `image.switch.wtl_force_time` | `setWhitelampConfig` | select `spotlight_duration` | Partially implemented: four durations only |
| [Smart white light and its schedule](#smart-white-light-and-schedule) | `image.common.smartwtl*`, `wtl_*` | Unconfirmed | none | Not implemented |
| [Floodlight](#floodlight) | `getFloodlightStatus`, `getFloodlightConfig`, `getFloodlightCapability` | `manualFloodlightOp`, `setFloodlightConfig` | light `floodlight` | Partially implemented: on, off and level only |
| [Night light](#night-light) | `getNightlightStatus` | `manualNightlightOp`, `setNightlightConfig` | light `night_light` | Implemented |

## How a camera keeps its image settings

### The image module: two sections, five read methods

A camera keeps most of its image settings in the `image` module, split into
two sections:

- `image.switch`: orientation, lens distortion correction, night vision mode,
  white lamp settings, scene modes;
- `image.common`: exposure, colour, white balance, day and night switching,
  anti-flicker frequency, the automatic white lamp.

Five read methods carry a name that suggests a single setting, but read these
sections. The integration sends the five of them on every refresh, with the
params below (`custom_components/tapo_kasa/client/catalog.py`, the
`TapoKasaQuery` constants named in the last column).

| Method | Params | Answer of a camera reached directly | Answer of a hub child | Query constant |
|---|---|---|---|---|
| `getLdc` | `{"image": {"name": ["switch", "common"]}}` | `image.switch` and `image.common`, complete | `{"image": {"switch": {"ldc": "off"}}}`: no `common`, although requested | `IMAGE` |
| `getLightFrequencyInfo` | `{"image": {"name": ["common"]}}` | `image.common`, complete | `{"image": {"common": {"light_freq_mode": "50"}}}` | `LIGHT_FREQUENCY` |
| `getRotationStatus` | `{"image": {"name": ["switch"]}}` | `image.switch`, complete | `{"image": {"switch": {"flip_type": "off"}}}` | `ROTATION` |
| `getNightVisionModeConfig` | `{"image": {"name": ["switch"]}}` | `image.switch`, complete | `{"image": {"switch": {"night_vision_mode": "dbl_night_vision"}}}` | `NIGHT_VISION` |
| `getWhitelampConfig` | `{"image": {"name": ["switch"]}}` | `image.switch`, complete | `{"image": {"switch": {"wtl_force_time": "300", "wtl_intensity_level": "5"}}}` | `WHITE_LAMP_CONFIG` |

- **Camera reached directly.** The method name does not matter: each of the
  five returns the whole section or sections named in `params`, with the same
  content whichever method is used. One `getLdc` naming both sections is
  enough to know every image setting. The selector may be a text or a list
  (`{"name": "common"}` and `{"name": ["common"]}` are both accepted).
- **Hub child.** Each method answers only the members that match its name and
  ignores the rest of the request. A client must send the five and merge their
  answers. `image.common.inf_type`, the day and night switching, cannot be
  read from a hub child through any of them.
- **Same entity on both.** For each setting the integration picks a read
  that gives it on both kinds of device when there is one: `getLdc` for
  `ldc`, `getLightFrequencyInfo` for `light_freq_mode`,
  `getNightVisionModeConfig` for `night_vision_mode`, `getWhitelampConfig`
  for `wtl_intensity_level` and `wtl_force_time`. The image flip is read
  through `getLdc` on a camera reached directly and through
  `getRotationStatus` on a hub child. `force_wtl_state` (read through
  `getLdc`) and `inf_type` (read through `getLightFrequencyInfo`) are not
  given by a hub child, so their entities never exist for one.

The sections grow with the firmware. `image.switch` has 6 members on the C200
1.3.17, 8 on other legacy firmware (1.3.x) and 20 to 21 on current firmware.
`image.common` has 22 members on the C200 1.3.17, 35 on other legacy firmware
and 54 to 56 on current firmware. The full member lists are in
[Exposure, colour and other image settings](#exposure-colour-and-other-image-settings).
The white lamp members (`wtl_*`, `smartwtl*`) are present on cameras that
have no white lamp.

Other read methods name the same sections:

| Method | Params | Answer |
|---|---|---|
| `getDayNightModeConfig` | `{"image": {"name": "common"}}` | `image.common` |
| `getLightFrequencyCapability` | `{"image": {"name": "common"}}` | `image.common`; a C420 paired with a hub answers `{"image": {"light_frequency_capability": ["50", "60"]}}` instead |
| native `get` | `{"method": "get", "image": {"name": "common"}}` | `image.common` |

### Writes

Each write method writes one section. A write carries only the members it
changes; the camera keeps the other members. A successful write answers an
empty `result` with `error_code` 0.

| Method | Params skeleton | Members the integration writes through it |
|---|---|---|
| `setLdc` | `{"image": {"switch": {<member>: <value>}}}` | `ldc`, `flip_type` (camera reached directly), `force_wtl_state` |
| `setRotationStatus` | `{"image": {"switch": {"flip_type": <value>}}}` | `flip_type` on a hub child |
| `setNightVisionModeConfig` | `{"image": {"switch": {"night_vision_mode": <value>}}}` | `night_vision_mode` |
| `setWhitelampConfig` | `{"image": {"switch": {<member>: <value>}}}` | `wtl_intensity_level`, `wtl_force_time` |
| `setLightFrequencyInfo` | `{"image": {"common": {"light_freq_mode": <value>}}}` | `light_freq_mode` |
| `setDayNightModeConfig` | `{"image": {"common": {"inf_type": <value>}}}` | `inf_type` |

The method is not interchangeable on every firmware: on the C520WS
hardware 2.0 with firmware 1.2.6, writing `inf_type` through
`setLightFrequencyInfo` answers `-40209` (invalid arguments), while
`setDayNightModeConfig` works. The integration writes each member through
the method named after it.

Unconfirmed: which of these write methods a hub child accepts besides
`setRotationStatus`, which is the form of the image flip for a hub child. A
write of `ldc` through `setLdc`, of the night vision mode, of the light
frequency and of the white lamp settings to a D230 paired with an H200,
each followed by a read, would confirm it.

### Multi-lens cameras

A camera with several lenses (the C246D, a dual-lens pan and tilt camera)
keeps some image settings once per lens.

- **Lens list.** `getAllChnInfo` with `{"system": {"table": "chn_info"}}`
  answers `system.chn_info[]`. Each item is either the lens object itself or
  an object wrapping it; the lens object holds `chn_id` (JSON integer, the
  lens number), `chn_alias` and `chn_name` (names given to the lens). A
  single-lens camera refuses the read with `-40106`.
- **Per-lens read.** Adding `"chn_id": [1, 2]` under the module key asks for
  every lens: `{"image": {"name": ["switch", "common"], "chn_id": [1, 2]}}`.
  The camera then names each section `<section>_chn` and keys it by lens
  number as a text:

  ```json
  {"image": {"switch_chn": {"1": {"flip_type": "off"}, "2": {"flip_type": "center"}}}}
  ```

- **Per-lens write.** The mirrored form names the lens next to the section:
  `{"image": {"chn_id": [1], "switch_chn": {"1": {"ldc": "on"}}}}`.
- **Light frequency.** Written without a lens, the light frequency applies to
  both lenses. Written for lens 1, it also changes both lenses; written for
  lens 2 alone, it has no effect.

What the integration does (`custom_components/tapo_kasa/client/device.py`,
the method `TapoKasaDevice._variants` and the function `_normalise`;
`client/catalog.py`,
`LENS_QUERIES` and `section_params`; `entity.py`, `main_lens`):

- When a camera lists two or more lenses, the reads `IMAGE`,
  `LIGHT_FREQUENCY`, `NIGHT_VISION` and `WHITE_LAMP_CONFIG` (and the detection
  reads) are sent with `chn_id` naming every lens. `ROTATION` is not.
- Every answer is folded back to the single-lens shape: a `<section>_chn`
  member becomes `<section>` with the content of lens 1 when answered,
  otherwise of the first lens answered. The main lens therefore stands for
  the whole camera.
- A write marked `per_lens` in its entity description is sent in the per-lens
  form for the main lens on a multi-lens camera, and in the plain form on a
  single-lens camera. The light frequency is always written without a lens.
- Status: Partially implemented. The image settings of lenses other than the
  main lens are neither shown nor written.

### Value encodings

- Configuration values are texts: on/off flags are `"on"` and `"off"`,
  numbers are decimal digits in a text (`"300"`), times of day are seconds
  after midnight in a text (`"21600"` is 06:00).
- Status answers use JSON numbers: `status` and `rest_time` of
  `getWhitelampStatus` and `getFloodlightStatus`. The integration also accepts
  them as text.
- Legacy firmware (1.3.x) adds meta members whose name starts with a dot
  (`".name"`, `".type"`) to each section. The integration drops them at every
  depth.
- Enumerations are open: new firmware adds values, and an unknown value must
  be shown as unknown, never raise.
- A current value may lie outside the capability list the camera gives for
  it (see [Video stream settings](#video-stream-settings)).

### When entities exist

The rules are those of `custom_components/tapo_kasa/entity.py`
(`TapoKasaEntityDescription`, `async_track_entities`); see
[integration/architecture.md](../../integration/architecture.md):

- An entity is created once its value is reported, the device lists the
  component the description names (if any) and the `exists_fn` of the
  description agrees (if any). It is created later if its value appears in a
  later refresh, and never twice.
- An entity is unavailable while its value is not reported, or while its
  `available_fn` says the device cannot use it now.
- A read the device refuses is held back for 30 seconds times the number of
  refusals in a row, and no longer sent after 10 refusals in a row
  (`client/device.py`, `_BACKOFF`, `_MAX_FAILURES`).
- After every write of this document the device is read again once (motor
  moves are the exception, see [ptz.md](ptz.md)). Nothing is assumed: the
  entity shows what the device answers.
- The writes of a platform are sent one at a time (`PARALLEL_UPDATES = 1` in
  `switch.py`, `select.py`, `number.py`, `light.py`).
- A request to a hub child that is not a read is refused without any traffic
  while the hub reports the child offline (translation key `child_offline`).

## Privacy mode

Privacy mode masks the lens: the camera stops showing an image (live view,
stills and recordings) until it is switched off. The device calls it the
lens mask.

| Item | Value |
|---|---|
| Component | `lensMask` (version 2 on every camera and doorbell of the camera dialect, hub children included; not on hubs) |
| Read | `getLensMaskConfig` with `{"lens_mask": {"name": ["lens_mask_info"]}}` |
| Member | `lens_mask.lens_mask_info.enabled`: `"on"` (privacy mode active) or `"off"` |
| Write | `setLensMaskConfig` with `{"lens_mask": {"lens_mask_info": {"enabled": "on"}}}` |

Effects of privacy mode on other functions:

- The pan and tilt motor refuses moves and preset moves with error `-64324`
  while privacy mode is on (see [ptz.md](ptz.md#privacy-mode-and-the-motor)).
  The legacy motor capability of the C200 says so with `lens_mask_no_moving`
  `"1"`.
- Some image actions are refused with the same code `-64324`. Unconfirmed:
  which ones; a write of each image setting while privacy mode is on would
  tell.
- Battery cameras also report the lens mask in the datagram they answer on
  UDP port 20004 while asleep (see [power.md](power.md) and
  [protocols/discovery.md](../../protocols/discovery.md)).
- Unconfirmed: whether a pan and tilt camera turns its lens to a parked
  position when privacy mode is switched on, and back when it is switched
  off. A move request sent right after privacy mode is switched off, timed
  against the motor, would tell.
- Unconfirmed: sending preset moves and privacy mode writes to many cameras
  at once makes some cameras lock up or restart. No cause is known; the same
  burst sent to one camera at a time would tell whether the load or the mix
  of requests causes it.

What the integration does:

| Entity | Behaviour | Status |
|---|---|---|
| Switch `privacy_mode` (Privacy mode), configuration category | Reads `LENS_MASK` at `lens_mask.lens_mask_info.enabled`; on when `"on"`. Writes `setLensMaskConfig` with `"on"` or `"off"` (`switch.py`, `SWITCHES`). | Implemented |
| Camera entities | Shown on while privacy mode is off. Turning a camera entity off switches privacy mode on, turning it on switches it off. The on/off feature is offered only while the device reports privacy mode (`camera.py`, `TapoKasaCamera._apply`, `async_turn_on`, `async_turn_off`). | Implemented |
| Pan and tilt buttons, preset and patrol selects, calibration button | Unavailable while privacy mode is on (`entity.py`, `privacy_off`). | Implemented |
| Error `-64324` | Raised as the translated error `privacy_mode_on` ("The device refuses this request while privacy mode is on") (`coordinator.py`, `_REFUSAL_KEYS`). | Implemented |

## Privacy zones

Privacy zones mask parts of the image while the rest stays visible.

| Item | Value |
|---|---|
| Component | Unconfirmed: probably `blockZone` (listed by every camera and doorbell of the camera dialect); a camera without it answering `getCoverConfig` would rule it out |
| Read of the switch | `getCoverConfig` with `{"cover": {"name": ["cover"]}}` → `cover.cover.enabled`, `"on"` or `"off"` |
| Read of the zones | `getCoverConfig` with `{"cover": {"table": ["region_info"]}}` → `cover.region_info`, a list, empty when no zone is drawn |
| Write of the switch | `setCoverConfig` with `{"cover": {"cover": {"enabled": "on"}}}` |

Unconfirmed: the members of an item of `cover.region_info` and the write that
draws a zone. A read after drawing a zone in the Tapo app would show the item;
the detection regions of [detection.md](detection.md) are a likely model.

What the integration does: switch `privacy_zones` (Privacy zones),
configuration category, reads `PRIVACY_ZONES` at `cover.cover.enabled` and
writes `setCoverConfig`. The zones are not read. Status: Partially
implemented (the zones themselves are neither shown nor edited).

## Status LED

The status LED is the small light on the front of the device that shows its
state.

| Item | Value |
|---|---|
| Component | `led`, on every camera, doorbell and hub; version 2 on the D130 and the TD21 |
| Read | `getLedStatus` with `{"led": {"name": ["config"]}}` |
| Member | `led.config.enabled`: `"on"`, `"off"` or `"auto"` |
| Write | `setLedStatus` with `{"led": {"config": {"enabled": "off"}}}` |

- `"auto"` is reported by doorbells whose `led` component has version 2 (D130,
  TD21). Unconfirmed: what `"auto"` does (for example lighting the
  button ring only in the dark) and whether `setLedStatus` accepts `"auto"`
  back. Writing `"auto"` to a D130 and reading it back would tell.
- Hubs add the legacy meta members (`".name"`, `".type"`) to `led.config`
  although their firmware is current.
- Chimes keep their LED elsewhere (`led_off` of `get_device_info`); see
  [chimes.md](../chimes.md).

What the integration does: switch `led` (LED), configuration category
(`switch.py`, `SWITCHES`). It reads `LED` at `led.config.enabled` and shows
on for any value but `"off"`, so `"auto"` shows on. It writes `"on"` or
`"off"`: once the switch is turned off then on, a doorbell set to `"auto"` is
left on `"on"`. The read needs the `led` component but no device kind, so
the switch also exists for hubs. Status: Partially implemented (the `auto` position can be
seen but not set back).

## Day and night switching

A camera switches between a day image (colour, infrared cut filter in front
of the sensor) and a night image (infrared cut filter removed, infrared lamps
lit, black and white image unless a night vision mode lights the scene with
white light). `image.common.inf_type` decides how it switches.

| Item | Value |
|---|---|
| Component | `dayNightMode` (version 1 on most cameras, 2 on the C460, the TD21 and the D230) |
| Read | `getLightFrequencyInfo` or `getLdc` (section `image.common`, see [The image module](#the-image-module-two-sections-five-read-methods)); `getDayNightModeConfig` with `{"image": {"name": "common"}}` reads the same section |
| Member | `image.common.inf_type`: `"auto"`, `"on"` or `"off"` |
| Write | `setDayNightModeConfig` with `{"image": {"common": {"inf_type": "auto"}}}`; per-lens form on a multi-lens camera |
| Hub child | Not readable: no read of a hub child answers `inf_type` |

| `inf_type` | Meaning |
|---|---|
| `"auto"` | The camera switches by itself from the light it measures. |
| `"on"` | Night image at all times. |
| `"off"` | Day image at all times. |

### Thresholds, schedule and smart infrared

The other members of `image.common` that drive the switching are all texts.
None of them is written by the integration, and no write has been confirmed
for them: Unconfirmed, `setDayNightModeConfig` with the member in
`image.common` is the likely write; a write of `inf_delay` followed by a read
would confirm it.

| Member | Values seen | Meaning |
|---|---|---|
| `inf_start_time`, `inf_end_time` | `"64800"`, `"21600"` (18:00, 06:00) | Start and end of the night image when the switching follows a schedule. Unconfirmed: the `inf_type` value that selects the schedule. |
| `inf_delay` | `"1"`, `"5"`, `"10"` | Unconfirmed: seconds the light level must stay past a threshold before the camera switches. |
| `inf_sensitivity` | `"1"`, `"4"`, `"-1"` | Sensitivity of the switching; `"-1"` is a sentinel (no value). Unconfirmed: range. |
| `inf_sensitivity_day2night`, `inf_sensitivity_night2day` | `"1400"` and `"9100"` on most cameras, other pairs up to `"76084"` | Light thresholds of each switching direction, in a unit of the sensor. Absent on legacy firmware. |
| `inf_sensitivity_boot` | `"180"` | Battery devices only (C460, TD21). Unconfirmed meaning. |
| `smartir`, `smartir_level` | `"auto_ir"` with `"0"`, or `"off"` with `"100"` | Smart infrared: lowers the infrared lamps to avoid an overexposed subject close to the lens. Unconfirmed: the range of `smartir_level`. |

Components and `module_spec` flags that relate to it: `infLamp` (C225, C460,
TD21, D230), `darkLightNightVision` (C325WB; Unconfirmed: colour night image
without a lamp), and in `module_spec` (native `get` of `function`,
`module_spec`) `daynight_subdivision` and `wide_range_inf_sensitivity` on
current firmware, `ir_led_pwm_control` on some models. Unconfirmed meanings.

### Day and night switching and the night vision mode

Cameras with a night vision mode (see below) still report `inf_type`. The Tapo
app shows the night vision mode on these cameras. Unconfirmed: whether
`inf_type` keeps its effect while `night_vision_mode` is a white light mode; a
write of `"off"` with `wtl_night_vision` set, at night, would tell.

### What the integration does

Select `day_night_mode` (Day/night mode), configuration category
(`select.py`, `SELECTS`, `_DAY_NIGHT_MODES`):

| Option | Label | Wire value |
|---|---|---|
| `auto` | Automatic | `"auto"` |
| `day` | Day | `"off"` |
| `night` | Night | `"on"` |

- It reads `LIGHT_FREQUENCY` at `image.common.inf_type` and writes
  `setDayNightModeConfig`, in the per-lens form for the main lens of a
  multi-lens camera.
- A value that is not one of the three leaves the select without a current
  option.
- It never exists for a hub child, which does not report `inf_type`.
- Status: Implemented. The thresholds, the schedule, the delay, the
  sensitivity and smart infrared are Not implemented.

## Night vision mode

Cameras with a white lamp, and doorbells, choose how they light the scene at
night.

| Item | Value |
|---|---|
| Component | `nightVisionMode` (version 3: C460, C520WS, D130, TC40, TD21, D230). Not a reliable test: `getNightVisionModeConfig` is answered by many more cameras. |
| Capability read | `getNightVisionCapability` with `{"image_capability": {"name": ["supplement_lamp"]}}`; not answered by legacy firmware (1.3.x) nor by hubs |
| Capability members | `image_capability.supplement_lamp.supplement_lamp_type`: list of `"infrared_lamp"` and `"white_lamp"`; `image_capability.supplement_lamp.night_vision_mode_range`: list of the modes offered, in the order of the device |
| Read | `getNightVisionModeConfig` (section `image.switch`, see [The image module](#the-image-module-two-sections-five-read-methods)) → `image.switch.night_vision_mode` |
| Write | `setNightVisionModeConfig` with `{"image": {"switch": {"night_vision_mode": "wtl_night_vision"}}}`; per-lens form on a multi-lens camera |

| Wire value | Meaning | Option of the integration |
|---|---|---|
| `inf_night_vision` | Infrared: black and white image lit by the infrared lamps. | `infrared` (Infrared) |
| `wtl_night_vision` | Full colour: the white lamp lights the scene for a colour image. | `full_color` (Full color) |
| `md_night_vision` | Smart: infrared image, white lamp and colour image when motion is detected. | `smart` (Smart) |
| `dbl_night_vision` | Doorbell mode. Unconfirmed: its behaviour; the description of the mode in the Tapo app of a D130 would tell. | `doorbell` (Doorbell) |
| `shed_night_vision` | Scheduled. Unconfirmed: which mode applies inside and outside the schedule; `image.switch.schedule_start_time` and `schedule_end_time` are the likely schedule. | `scheduled` (Scheduled) |

Lamps and modes by model:

| Models | Lamps | `night_vision_mode_range` |
|---|---|---|
| C101, C110, C210, C220, C225 | infrared | `inf` |
| C720 | infrared, white (its floodlight) | `inf` |
| C325WB | infrared, white | `wtl`, `md`, `shed` |
| C460 | infrared, white | `inf`, `wtl` |
| C520WS, TC40 | infrared, white | `inf`, `wtl`, `md` |
| D130 | infrared, white | `inf`, `md`, `dbl` |
| TD21 | infrared, white | `inf`, `dbl`, `wtl` |
| D230 (hub child) | infrared, white | `inf`, `wtl`, `dbl` |

(`inf`, `wtl`, `md`, `shed` and `dbl` stand for the wire values above.)

Other members of `image.switch` that belong to the night image, on current
firmware, all texts and all Not implemented:

| Member | Values seen | Meaning |
|---|---|---|
| `switch_mode` | `"common"` | Unconfirmed: how the camera chooses between modes. |
| `schedule_start_time`, `schedule_end_time` | `"21600"`, `"64800"` | Seconds after midnight. Unconfirmed: the schedule of the scheduled mode. |
| `full_color_min_keep_time` | `"5"`, `"30"` | Unconfirmed: minimum time, in seconds, the colour image is kept once the white lamp lit. |
| `full_color_people_enhance`, `overexposure_people_suppression`, `clear_licence_plate_mode` | `"off"` | Unconfirmed: subject enhancements of the colour night image. |
| `best_view_distance` | `"0"` | Unconfirmed meaning. |
| `image_scene_mode`, `image_scene_mode_common`, `image_scene_mode_autoday`, `image_scene_mode_autonight`, `image_scene_mode_shedday`, `image_scene_mode_shednight` | `"normal"` | Scene mode, one per day and night case (the wire spells the scheduled cases `shed`). Unconfirmed: other values. |

What the integration does: select `night_vision_mode` (Night vision),
configuration category (`select.py`, `SELECTS`, `_NIGHT_VISION_MODES`,
`_night_vision_choices`, `_offers_night_vision`).

- It exists only when `night_vision_mode_range` lists at least one of the
  five known modes, and offers those modes only, in the order of the device.
- It reads `NIGHT_VISION` at `image.switch.night_vision_mode` and writes
  `setNightVisionModeConfig`, in the per-lens form for the main lens of a
  multi-lens camera.
- A mode the integration does not know leaves the select without a current
  option.
- It exists for hub children too.
- Status: Implemented. The schedule and the colour image enhancements are Not
  implemented.

## Image flip and rotation

| Item | Value |
|---|---|
| Component | `videoRotation`, listed by most cameras but not by the C460, the TD21 nor the D230, which answer `getRotationStatus` all the same |
| Read | `getRotationStatus` or `getLdc` (section `image.switch`) |
| Members | `image.switch.flip_type`: `"off"`, or `"center"` (image turned by 180 degrees, for a camera mounted upside down); `image.switch.rotate_type`: only `"off"` has been seen |
| Write (camera reached directly) | `setLdc` with `{"image": {"switch": {"flip_type": "center"}}}`; per-lens form on a multi-lens camera |
| Write (hub child) | `setRotationStatus` with the same params |

- On a multi-lens camera `flip_type` is kept per lens, and the integration
  shows and writes the one of the main lens.
- The legacy motor capability lists `eflip_mode` `["off", "on"]` (electronic
  flip). Unconfirmed: whether flipping the image of a pan and tilt camera
  also inverts the directions of its motor (see [ptz.md](ptz.md#range-units-and-speed)).
- Unconfirmed: the values of `rotate_type` (for example a 90 degree corridor
  view) and their write; a read after rotating the image in the Tapo app
  would tell.

What the integration does: switch `flip` (Image flip), configuration category
(`switch.py`, `SWITCHES`, `_flip`, `_FLIPPED`). It is on when `flip_type` is
`"center"` and writes `"center"` or `"off"`.

| Device | Read | Write |
|---|---|---|
| Camera reached directly | `IMAGE` at `image.switch.flip_type` | `setLdc`, per-lens form for the main lens of a multi-lens camera |
| Hub child | `ROTATION` at `image.switch.flip_type` | `setRotationStatus` |

Status: Implemented for the flip; Not implemented for the rotation
(`rotate_type` is never read nor written).

## Lens distortion correction

Lens distortion correction straightens the curved lines of a wide-angle image.

| Item | Value |
|---|---|
| Component | `ldc`, listed by the C200, the C460 and the D130 only |
| Read | `getLdc` → `image.switch.ldc`, `"on"` or `"off"` |
| Write | `setLdc` with `{"image": {"switch": {"ldc": "on"}}}`; per-lens form on a multi-lens camera |
| Hub child | `getLdc` answers `ldc` alone |

The member is reported by every camera whatever its component list.
Unconfirmed: whether writing it has a visible effect on a camera that does
not list the `ldc` component; comparing two stills taken before and after the
write would tell.

What the integration does: switch `lens_distortion_correction` (Lens
distortion correction), configuration category, reads `IMAGE` at
`image.switch.ldc`, writes `setLdc` in the per-lens form for the main lens of
a multi-lens camera. It exists whenever `ldc` is reported, with no component
check, so it may appear on cameras where it changes nothing. Status:
Implemented.

## HDR

High dynamic range on the main stream.

| Item | Value |
|---|---|
| Component | `hdr` (C225 only); the C325WB offers HDR without listing it |
| Capability | `getVideoCapability` → `video_capability.main.hdrs`, list of bits as texts, `["0", "1"]` when HDR is offered |
| Read | `getVideoQualities` with `{"video": {"name": ["main"]}}` → `video.main.hdr`, `"0"` or `"1"` |
| Write | `setHDR` with `{"video": {"set_hdr": {"hdr": 1, "secname": "main"}}}`; `hdr` is a JSON integer here, unlike the read |
| Models | C225, C325WB |

- A camera without HDR may still report `video.main.hdr` `"0"`: only `hdrs`
  tells.
- Unconfirmed: the C325WB runs hotter with HDR on; a temperature reading
  with HDR on and off would confirm it.
- Unconfirmed: whether switching HDR restarts the stream or changes its frame
  rate.

What the integration does: switch `hdr` (HDR), configuration category
(`switch.py`, `SWITCHES`, `_supports_hdr`, `_hdr_setting`). It exists only
when `"1"` is in `video_capability.main.hdrs`, reads `VIDEO_QUALITIES` at
`video.main.hdr` (on when `"1"`) and writes `setHDR` with `hdr` 1 or 0 and
`secname` `"main"`. Status: Implemented.

## Exposure, colour and other image settings

The rest of `image.common` holds the exposure, colour and white balance of the
image, and the white lamp automation. All values are texts. The integration
reads them as part of `IMAGE` and `LIGHT_FREQUENCY` but uses none of them.

| Members | Values seen | Meaning |
|---|---|---|
| `luma`, `contrast`, `chroma`, `saturation`, `sharpness` | `"50"` | Brightness, contrast, hue, saturation and sharpness. Unconfirmed: range (0 to 100 is likely). |
| `wd_gain` | `"50"` | Unconfirmed: gain of the wide dynamic range. |
| `wide_dynamic` | `"off"` | Wide dynamic range (WDR). |
| `backlight` | `"off"` | Backlight compensation; absent on the C100, C210 2.0 1.3.11, TC65 and TC70 legacy firmware. |
| `dehaze`, `high_light_compensation` | `"off"` | Haze reduction and highlight compensation. |
| `area_compensation` | `"default"` | Unconfirmed: exposure area. `module_spec` lists `custom_area_compensation` and `ae_weighting_table_resolution` `"5*5"` on current firmware. |
| `exp_type`, `exp_gain`, `shutter`, `exp_level`, `auto_exp_gain_max`, `iris_level` | `"auto"`, `"0"` or `"100"`, `"1/25"` or `"1/15"`, `"0"`, `"0"`, `"160"` | Exposure mode, gain, shutter time, exposure level, maximum automatic gain, iris. |
| `manual_exp_iso_gain`, `manual_exp_us` | `"0"`, `"50"` | C720 only: manual exposure gain and time in microseconds. |
| `auto_exp_antiflicker` | `"off"` | Anti-flicker exposure, distinct from `light_freq_mode`; absent on legacy firmware. |
| `eis` | `"off"` | Electronic image stabilisation; absent on legacy firmware. |
| `wb_type`, `wb_R_gain`, `wb_G_gain`, `wb_B_gain` | `"auto"`, `"50"` or `"0"` | White balance mode and gains (note the capital letters). |
| `focus_type`, `focus_limited` | `"manual"` with `"10"`, or `"semi_auto"` with `"600"` | Focus mode and limit. |
| `lock_red_gain`, `lock_gr_gain`, `lock_gb_gain`, `lock_blue_gain`, `lock_red_colton`, `lock_green_colton`, `lock_blue_colton`, `lock_source` | `"0"`, `"local"` | Unconfirmed: locked colour gains (the wire spells `colton`). |
| `style` | `"standard"`, `"original"` | Image style; the C460 lists the `imageStyle` component (version 3). |
| `smartwtl`, `smartwtl_level`, `smartwtl_digital_level`, `wtl_type`, `wtl_*` | see [Smart white light and schedule](#smart-white-light-and-schedule) | White lamp automation. |

The C460 also lists `smartAutoExposure` (Unconfirmed: smart automatic
exposure). Current firmware lists in `module_spec` the flags
`image_capability`, `image_list` (`["supplement_lamp", "expose"]`),
`ai_enhance_range` (`["traditional_enhance"]`), `ai_enhance_capability`,
`backlight_coexistence` and `custom_auto_mode_exposure_level`. Unconfirmed
meanings.

`getDualCamCapability` with `{"image_capability": {"name": ["dualCam"]}}`
exists on dual-lens cameras. Unconfirmed: its answer.

Unconfirmed: the write of these members. The native `set` verb with an
`image` module (`{"method": "set", "image": {"common": {"wide_dynamic":
"on"}}}`) is the likely write, since the native `get` reads the same section;
a write of one member followed by a read would confirm it.

Status: Not implemented (no entity for any of these settings).

## Anti-flicker frequency

The camera matches its exposure to the mains frequency, so that artificial
light does not make the image flicker or show bands.

| Item | Value |
|---|---|
| Component | `lightFrequency` (version 1 on most cameras, 2 on the D230, 3 on the C460 and the TD21) |
| Read | `getLightFrequencyInfo` (section `image.common`) |
| Member | `image.common.light_freq_mode`: `"auto"`, `"50"` (Hz) or `"60"` (Hz) |
| Write | `setLightFrequencyInfo` with `{"image": {"common": {"light_freq_mode": "50"}}}`, never in the per-lens form |
| Hub child | `getLightFrequencyInfo` answers `light_freq_mode` alone |

On a multi-lens camera the setting applies to both lenses when written
without a lens (see [Multi-lens cameras](#multi-lens-cameras)).

What the integration does: select `light_frequency` (Light frequency),
configuration category, disabled by default (`select.py`, `SELECTS`,
`_LIGHT_FREQUENCIES`).

| Option | Label | Wire value |
|---|---|---|
| `auto` | Automatic | `"auto"` |
| `50_hz` | 50 Hz | `"50"` |
| `60_hz` | 60 Hz | `"60"` |

It reads `LIGHT_FREQUENCY` at `image.common.light_freq_mode` and writes
`setLightFrequencyInfo` without a lens. Status: Implemented.
`auto_exp_antiflicker` is Not implemented.

## Video stream settings

A camera has a main stream and, on most models, a minor stream with a lower
resolution. Their settings are read as below; no write is confirmed.

### Capability

`getVideoCapability` with `{"video_capability": {"name": ["main", "minor"]}}`
(the integration asks both sections; only `main` has been seen answered).

| Member of `video_capability.main` | Type | Values |
|---|---|---|
| `resolutions` | list of texts | `"<width>*<height>"`, highest first, 1 to 3 items |
| `encode_types` | list of texts | `["H264"]`, `["H264", "H265"]`; lower case `["h264"]` on the C200 1.3.17 |
| `frame_rates` | list of texts (JSON integers on a hub child) | packed frame rates, see below |
| `bitrates` | list of texts | kbit/s, ascending, 1 to 7 items |
| `bitrate_types` | list of texts | `["cbr", "vbr"]`; `["vbr"]` on battery devices |
| `qualitys` | list of texts | `["1", "3", "5"]` (the wire spells `qualitys`) |
| `qualities` | list of texts | hub child only, `["5"]` |
| `minor_stream_support`, `change_fps_support` | bit as text | `"1"` or `"0"`; absent on legacy firmware |
| `hdrs` | list of bits as texts | `["0", "1"]` on HDR cameras (see [HDR](#hdr)) |
| `codec_switch_support` | bit as text | battery devices (C460, TD21) |

A frame rate is packed as `(denominator << 16) | numerator`, the denominator
being 1:

| Packed value | Frames per second |
|---|---|
| 65537 | 1 |
| 65546 | 10 |
| 65551 | 15 |
| 65556 | 20 |
| 65561 | 25 |
| 65566 | 30 |

### Current settings

`getVideoQualities` with `{"video": {"name": ["main"]}}`:

| Member of `video.main` | Type | Values |
|---|---|---|
| `resolution` | text | one of the capability list |
| `bitrate` | number as text | kbit/s; may lie outside the capability list (a D230 reports `"1943"` while its capability lists only `"1457"`) |
| `bitrate_type` | text | `"vbr"` |
| `frame_rate` | number as text | packed, a text even on a hub child; a C110 has been seen reporting 30 fps while its capability stops at 25 |
| `quality` | number as text | `"3"` or `"5"`. Unconfirmed: the meaning of 1, 3 and 5 (probably low, medium, high). |
| `encode_type` | text | `"H264"` or `"H265"`; absent on the C200 1.3.17 |
| `name` | text | `"VideoEncoder_1"`; absent on a hub child |
| `default_bitrate` | number as text, or a list of two integers | `"2048"`; `[4096, 2400]` on the C460; absent on legacy firmware and on a hub child |
| `smart_codec` | flag | `"off"` |
| `gop_factor` | number as text | `"2"`, legacy firmware |
| `stream_type` | text | `"general"`, legacy firmware |
| `hdr` | bit as text | see [HDR](#hdr) |
| `codec_switch_trigger` | text | `"none"`, battery devices |

### By model

| Models | Resolutions | Codecs | Frames per second | Bitrates (kbit/s) |
|---|---|---|---|---|
| C100 4.0, TC70 3.0 | 1920*1080, 1280*720, 640*360 | H264 | 1, 10, 15 | 256, 512, 1024, 2048 |
| C200 1.0 | 1920*1080, 1280*720, 640*360 | H264 | 1, 10, 15 | 256, 512, 1024 |
| C210 2.0 (firmware 1.3.x), TC65 | 2304*1296, 1920*1080, 1280*720 | H264 | 1, 10, 15 | 256, 512, 1024, 2048 |
| C101 5.0 | 1920*1080, 1280*720, 640*360 | H264, H265 | 15, 20, 25, 30 | 256, 512, 1024, 1280, 2048 |
| C110 2.0, C210 2.0 | 2304*1296, 1920*1080, 1280*720 | H264, H265 | 15, 20, 25 | 256, 512, 1024, 1382, 2048 |
| C210 1.0 | 2304*1296, 1920*1080, 1280*720 | H264, H265 | 15, 20, 25, 30 | 256, 512, 1024, 1382, 2048 |
| C220 | 2560*1440, 1920*1080 | H264, H265 | 15, 20, 25 | 256, 512, 1024, 1536, 2048, 2560 |
| C225 | 2688*1520, 1920*1080 | H264, H265 | 15, 20, 25, 30 | 256, 512, 1024, 1536, 2048 |
| C325WB | 2688*1520, 1920*1080, 1280*720 | H264, H265 | 1, 10, 15, 20 | 256, 512, 1024, 1536, 3072 |
| C460 | 3840*2160, 1920*1080 | H264, H265 | 15 | 1024, 1800, 2048, 2400, 4096, 6144 |
| C520WS | 2560*1440, 1920*1080, 1280*720 | H264, H265 | 15, 20, 25 | 256, 512, 1024, 1536, 2048, 2560 |
| C720 | 2560*1440, 1920*1080 | H264, H265 | 15, 20, 25 | 256, 512, 1024, 1536, 2048 |
| D130 | 2560*1920 | H264, H265 | 15, 20, 25, 30 | 256, 512, 1024, 1536, 2048, 2560, 3072 |
| TC40 2.0 | 1920*1080, 1280*720, 640*360 | H264, H265 | 15, 20, 25 | 256, 512, 1024, 1228, 2048 |
| TD21 | 2304*1296 | H264 | 15 | 256, 512, 600, 900, 1024, 1500 |
| D230 (hub child) | 2560*1920 | H264 | 15 | 1457 |

### Writes and status

Unconfirmed: the write that changes the resolution, the bitrate, the frame
rate, the codec or the quality. The Tapo app changes the stream quality; a
capture of that change would give the method.

Unconfirmed: the quality of the main stream is written with the native
`set`, one of the values of `qualitys`, and read back with the native `get`:

```json
{"method": "set", "video": {"main": {"quality": "5"}}}
```

```json
{"method": "get", "video": {"name": ["main"]}}
```

Unconfirmed: on a C320WS hardware 2.0 with firmware 1.6.5, which lists
`qualitys` `["1", "3", "5"]`, the write is answered with `error_code` 0, the
read then shows the new value, and the RTSP stream keeps its 2560*1440
picture; the ONVIF service of the same camera reports a quality range of 1
to 5, but its `SetVideoEncoderConfiguration` does not keep a change of
quality or bitrate. A second camera answering the same write and read would
confirm it.

What the integration does: it reads `VIDEO_QUALITIES` and `VIDEO_CAPABILITY`
only to offer the [HDR](#hdr) switch. The streams themselves are described in
[protocols/media.md](../../protocols/media.md). Status: Not implemented.

## On-screen display

The on-screen display draws the date, the weekday, the vendor logo and a text
label on the image.

| Item | Value |
|---|---|
| Component | `osd` (version 2 on most cameras, 3 on the D130); `batCamOsd` on hub children |
| Read (camera reached directly) | `getOsd` with `{"OSD": {"name": ["logo", "date", "week", "font"], "table": ["label_info"]}}` |
| Read (hub child) | `getOsd` with `{"OSD": {"name": ["logo", "date", "label"]}}`, which answers empty |
| Write | native `set` with an `OSD` module holding `date`, `week`, `font`, `label_info_1` and `logo` |
| Limits | positions from 0 to 10000 on both axes; a label shorter than 16 characters |

- The write does not work on hub children.
- Unconfirmed: the members of each OSD item (likely an `enabled` flag, two
  coordinates and, for a label, its text); a `getOsd` answer would give them.
- `module_spec` lists `osd_capability` on current firmware, and
  `config_recovery` names `OSD` among the modules a reset restores.
- The C101, C210, C220, C325WB, C460, C720 and TD21 also announce the
  component `timeFormat`. Unconfirmed: that it chooses a 12 or 24 hour time
  in the display, as its name suggests, and its requests; a capture of the
  Tapo app changing the time format would tell.
- Unconfirmed: that `batCamOsd`, announced by the D230, draws the battery
  level of a battery camera in the display.

Status: Not implemented (no read, no entity).

## White lamp

The white lamp (spotlight) lights the scene in white for a colour night image,
on demand, when forced on, or automatically by the night vision mode.

### Which cameras have one

| Evidence | Models |
|---|---|
| Component `whiteLamp` (version 1) | C320WS hardware 2.0 (firmware 1.4.3), C325WB, C460, C520WS, D130, TC40, TD21, D230 |
| `"white_lamp"` in `image_capability.supplement_lamp.supplement_lamp_type` | the same models, and the C720, whose white lamp is its floodlight |
| Unconfirmed: expected, no component list known | C120, C320WS hardware 1.0, C710 |

Neither the white lamp reads nor the white lamp members prove that a lamp
exists: `getWhitelampStatus` is answered by every camera but the C200
1.3.17, with or without a lamp, and the `wtl_*` members of `image.switch` and `image.common`
are present on cameras without a lamp.

The intensity scale comes from `getWhitelampCapability` with
`{"image_capability": {"name": "white_lamp"}}`:
`image_capability.white_lamp.wtl_intensity_range` is the highest intensity,
as a number in a text (`"5"`).

The integration (`entity.py`, `has_white_lamp`) takes a camera for one with a
white lamp when it lists the `whiteLamp` component, or when it does not list
the `floodlight` component and lists `"white_lamp"` among its lamps. A
floodlight camera is excluded because its lamp is driven by the floodlight
requests.

### Lighting on demand

| Item | Value |
|---|---|
| Status read | `getWhitelampStatus` with `{"image": {"get_wtl_status": ["null"]}}` |
| Status members (flat, at the top of the result) | `status`: JSON integer, `1` while the lamp is lit, `0` otherwise; `rest_time`: JSON integer, Unconfirmed: seconds left before the lamp goes out |
| Switch | `reverseWhitelampStatus` with `{"image": {"reverse_wtl_status": ["null"]}}`: inverts the lamp |
| Lighting time | the lamp goes out by itself after `image.switch.wtl_force_time` seconds (see [Lighting time](#lighting-time)) |

- No absolute on or off request is known for the lamp lit on demand: the only
  request inverts it.
- `image.switch.wtl_manual_start_flag` (`"off"`) is reported by some current
  firmware. Unconfirmed: whether it tells that the lamp was lit on demand.
- Unconfirmed: the C320WS hardware 2.0 refuses `reverseWhitelampStatus`,
  and no working request is known for its lamp; a capture of the Tapo app
  switching it would confirm it.

What the integration does: light `spotlight` (Spotlight), on/off only
(`light.py`, `LIGHTS`, `_reverse_white_lamp`, `_lit_flag`).

- It exists when the camera has a white lamp (`has_white_lamp`) and reports
  `status` as `0` or `1`, as a number or as a text.
- To switch the lamp, the integration first reads `getWhitelampStatus` again
  (`entity.py`, `async_read`) and sends `reverseWhitelampStatus` only when the
  lamp reads in the other state. When the fresh status is neither lit nor out,
  nothing is sent and the device is read again. The device is read again
  after the request too.
- Status: Implemented.

### Forced lamp

| Item | Value |
|---|---|
| Member | `image.switch.force_wtl_state`: `"on"` keeps the white lamp lit until it is set back to `"off"` |
| Read | `getLdc` (section `image.switch`); not answered by a hub child, whose `getLdc` gives `ldc` alone |
| Write | `setLdc` with `{"image": {"switch": {"force_wtl_state": "on"}}}`; per-lens form on a multi-lens camera |
| Firmware | absent on legacy firmware (1.3.x) |

- Unconfirmed: whether `setWhitelampConfig` with the same member works too on
  some models where `setLdc` leaves the lamp unchanged, and that the C710
  follows neither.
- No device method `setForceWhitelampState` is known: the lamp is forced
  through `setLdc` (see the table). Unconfirmed: that the C320WS hardware
  2.0 takes that write without any visible effect.

What the integration does: light `forced_spotlight` (Forced spotlight), on/off
only (`light.py`, `LIGHTS`, `_force_white_lamp`). It exists when the camera
has a white lamp and reports `force_wtl_state` as `"on"` or `"off"`, so not
for hub children. It writes `setLdc`, in the per-lens form for the main lens
of a multi-lens camera. Status: Implemented.

### Intensity

| Item | Value |
|---|---|
| Member | `image.switch.wtl_intensity_level`, a number in a text |
| Scale | 1 to `wtl_intensity_range`; values seen `1`, `3`, `4`, `5`, `30`, `50`, `100`, the scale depending on the model (1 to 5 on some, 1 to 100 on others) |
| Read | `getWhitelampConfig` (section `image.switch`); a hub child answers it with `wtl_intensity_level` and `wtl_force_time` |
| Write | `setWhitelampConfig` with `{"image": {"switch": {"wtl_intensity_level": "3"}}}`; per-lens form on a multi-lens camera |
| Effect | the next time the lamp lights |

- A value above the scale of the model is refused with `-40101`
  (parameter refused): the C120 hardware 1.0 with firmware 1.9.3 takes 1 to
  5 and refuses 6, and a C320WS refuses anything above 5 although its
  `smartwtl_digital_level` reads `"100"`. Unconfirmed: whether every camera
  with a white lamp reports `wtl_intensity_range`.
- Legacy firmware (1.3.x) reports the member without any white lamp.

What the integration does: number `spotlight_intensity` (Spotlight
intensity), configuration category, slider (`number.py`, `NUMBERS`,
`_lamp_scale`, `_has_lamp`).

- It exists only when `wtl_intensity_range` is a whole number of at least 1;
  a camera that reports the intensity without that capability gets no entity.
- Range 1 to `wtl_intensity_range`, step 1.
- It reads `WHITE_LAMP_CONFIG` at `image.switch.wtl_intensity_level` and
  writes `setWhitelampConfig` in the JSON type the value was read in (a text),
  in the per-lens form for the main lens of a multi-lens camera.
- Status: Implemented.

### Lighting time

| Item | Value |
|---|---|
| Member | `image.switch.wtl_force_time`, seconds as a number in a text (`"300"`) |
| Read | `getWhitelampConfig` (section `image.switch`) |
| Write | `setWhitelampConfig` with `{"image": {"switch": {"wtl_force_time": "600"}}}`; per-lens form on a multi-lens camera |
| Firmware | absent on legacy firmware (1.3.x) |

Unconfirmed: the range the camera accepts; writing values other than the four
below and reading them back would tell.

What the integration does: select `spotlight_duration` (Spotlight duration),
configuration category (`select.py`, `SELECTS`, `_WHITE_LAMP_DURATIONS`). It
exists when the camera has a white lamp and reports `wtl_force_time`.

| Option | Label | Wire value |
|---|---|---|
| `5_minutes` | 5 minutes | `"300"` |
| `10_minutes` | 10 minutes | `"600"` |
| `15_minutes` | 15 minutes | `"900"` |
| `30_minutes` | 30 minutes | `"1800"` |

A duration set in the Tapo app that is not one of the four leaves the select
without a current option. Status: Partially implemented (four durations
only).

### Smart white light and schedule

`image.common` holds the automation of the white lamp, mirroring the infrared
members of [Thresholds, schedule and smart infrared](#thresholds-schedule-and-smart-infrared).
All texts, present on current firmware with or without a lamp.

| Member | Values seen | Meaning |
|---|---|---|
| `smartwtl` | `"auto_wtl"` | Unconfirmed: automatic dimming of the white lamp. |
| `smartwtl_level`, `smartwtl_digital_level` | `"5"` with `"100"`, or `"3"` with `"50"` | Unconfirmed: level of the automatic lamp, on a coarse and a fine scale. |
| `wtl_type` | `"auto"` | Unconfirmed: switching of the white lamp, like `inf_type`. |
| `wtl_start_time`, `wtl_end_time` | `"64800"`, `"21600"` | Seconds after midnight: schedule of the white lamp. |
| `wtl_delay`, `wtl_sensitivity`, `wtl_sensitivity_day2night`, `wtl_sensitivity_night2day` | `"5"`, `"4"`, `"1400"`, `"9100"` | Delay and light thresholds of the white lamp. |
| `wtl_sensitivity_boot` | `"0"` | Battery devices only. |

Unconfirmed: the write of these members (see
[Exposure, colour and other image settings](#exposure-colour-and-other-image-settings)).
Status: Not implemented.

### Brightness mapping

Home Assistant gives a light a brightness from 1 to 255. The integration maps
a lamp level to a brightness and back with the Home Assistant helpers
`value_to_brightness` and `brightness_to_value` (`light.py`,
`TapoKasaLightLevel`, `TapoKasaLight._apply`, `TapoKasaLight._level_requests`).
With `low` and `high` the bounds of the range of the lamp and
`n = high − low + 1` the number of levels:

- level to brightness: `round((level − low + 1) × 255 ÷ n)`, kept within 1
  to 255;
- brightness to level: `round(brightness × n ÷ 255 + low − 1)`, kept within
  `low` to `high`.

A level read from the device is used only when it lies between 0 and `high`;
a level above `high` makes the lamp entity not created, or leaves its
brightness unknown.

Going from a level to a brightness and back gives the same level, so a
level read is written back unchanged. Examples:

| Range | Level → brightness | Brightness → level |
|---|---|---|
| 1 to 5 (a floodlight whose `intensity_level_max` is `"5"`) | 1 → 51, 2 → 102, 3 → 153, 4 → 204, 5 → 255 | 1–76 → 1, 77–127 → 2, 128–178 → 3, 179–229 → 4, 230–255 → 5 |
| 1 to 100 (night light) | 1 → 3, 10 → 26, 25 → 64, 50 → 128, 75 → 191, 100 → 255 | 1–3 → 1, 4–6 → 2, 26 → 10, 51 → 20, 128 → 50, 204 → 80, 255 → 100 |

The white lamp intensity is a number entity, not a brightness, so this mapping
does not apply to it.

## Floodlight

Floodlight cameras carry a strong white lamp of their own, driven by the
`floodlight` module rather than by the white lamp settings.

| Item | Value |
|---|---|
| Component | `floodlight` (version 2 on the C720); the C720 also lists `lightsensor` and lists its floodlight as `"white_lamp"` in `supplement_lamp_type`, without the `whiteLamp` component |
| Models | C720. The C320WS hardware 2.0 with firmware 1.4.3 lists no `floodlight` component: its lamp is a white lamp (`whiteLamp`). Unconfirmed: the TC55; a component list would confirm it |
| Status read | `getFloodlightStatus` with `{"floodlight": {"get_floodlight_status": ""}}` → flat `status` (JSON integer, `1` while lit) and `rest_time` (JSON integer, Unconfirmed: seconds left) |
| Settings read | `getFloodlightConfig` with `{"floodlight": {"name": "config"}}` → `floodlight.config` |
| Capability read | `getFloodlightCapability` with `{"floodlight": {"name": "capability"}}` → `floodlight.capability` |
| Switch | `manualFloodlightOp` with `{"floodlight": {"manual_floodlight_op": {"action": "start"}}}` (`"stop"` to put it out) |
| Settings write | `setFloodlightConfig` with `{"floodlight": {"config": {<member>: <value>}}}` |

Members of `floodlight.config` (texts):

| Member | Example | Meaning |
|---|---|---|
| `enabled` | `"on"` | Unconfirmed: whether the floodlight may light at all. |
| `intensity_level` | `"3"` | Current level, `min_intensity` to `intensity_level_max`. |
| `min_intensity` | `"1"` | Lowest level. |
| `manual_duration` | `"300"` | Seconds the floodlight stays lit when switched on by hand, within `manual_duration_range`. |
| `motion_trigger_enabled` | `"on"` | Whether motion lights the floodlight. |
| `motion_trigger_duration` | `"60"` | Seconds it stays lit after motion. |

The config may also hold, depending on the model: `auto_off_enabled`,
`schedule_enabled`, `schedule_mode`, `start_time`, `end_time`,
`sunrise_offset`, `sunset_offset`, `img_det_tri_enabled` (Unconfirmed: lit by
image detection) and `trigger_duration`. Unconfirmed: their values and the
models that report them.

Members of `floodlight.capability` (texts): `intensity_level_max` (`"5"`),
`min_intensity` (`"1"`), `manual_duration_range` (two texts, `["10",
"1800"]`, seconds).

Quirks:

- Unconfirmed: the C320WS hardware 2.0, which lists no `floodlight`
  component, answers `-40106` to `manualFloodlightOp`; a diagnostics file
  would confirm it.
- The TC55 has three PIR sensors that trigger it, tuned through the
  `pir_detection` module (see [detection.md](detection.md)).

What the integration does: light `floodlight` (Floodlight), with a brightness
(`light.py`, `LIGHTS`, `_switch_floodlight`, `_floodlight_intensity`,
`_floodlight_range`).

- It exists when `status` reads `0` or `1` and the level is usable: the range
  `(min_intensity, intensity_level_max)` of `getFloodlightCapability` must be
  two whole numbers with the top above the bottom, and `intensity_level` must
  lie between 0 and the top.
- Turning it on with a brightness first writes the new level with
  `setFloodlightConfig` (`intensity_level` as a text) when the level changes,
  then sends `manualFloodlightOp` `"start"`. A floodlight already lit only
  gets the new level, so that its lighting time does not restart.
- Turning it off sends `manualFloodlightOp` `"stop"`.
- The brightness follows [Brightness mapping](#brightness-mapping).
- Status: Partially implemented. Not implemented: the manual duration, the
  motion trigger and its duration, the schedule and the `enabled` flag.

## Night light

Some cameras (the C840) carry a dimmable night light, read and switched
through the `nightlight` module.

| Item | Value |
|---|---|
| Read | `getNightlightStatus` with `{"nightlight": {"get_nightlight_status": 0}}` → flat `state` (`"on"` or `"off"`), `intensity` (JSON integer, 0 to 100, kept while the light is off), `type` (`"cold"`, the only type of the C840), `auto_off_timeout` (seconds, `3600` seen) and `rest_time` (seconds left while lit, `0` while off) |
| Switch | `manualNightlightOp` with `{"nightlight": {"manual_nightlight_op": {"state": "on"}}}` |
| Intensity write | `setNightlightConfig` with `{"nightlight": {"config": {"intensity": 50}}}`, a JSON integer |

Example answer of a C840 while lit:

```json
{"state": "on", "intensity": 66, "type": "cold", "auto_off_timeout": 3600, "rest_time": 3598}
```

The C840 takes the three requests above locally. Unconfirmed: the
component that announces the night light, the other models that have one,
and the other values of `type`; a component list of a C840 would tell.

What the integration does: light `night_light` (Night light), with a
brightness (`light.py`, `LIGHTS`, `_switch_night_light`,
`_night_light_intensity`, `_PERCENT_RANGE`).

- It exists when `state` reads `"on"` or `"off"` and `intensity` lies between
  0 and 100.
- The range is fixed at 1 to 100: an intensity of 0 is shown but never
  written, since Home Assistant turns a light off rather than giving it a
  brightness of 0.
- Turning it on with a brightness first writes the new intensity when it
  changes, then sends `manualNightlightOp` `"on"`; a night light already lit
  only gets the new intensity. Turning it off sends `"off"`.
- The brightness follows [Brightness mapping](#brightness-mapping).
- Status: Implemented. Not implemented: `type`, `auto_off_timeout` and
  `rest_time`, which are neither shown nor written.

## Dual-lens linkage

On dual-lens cameras whose second lens moves (C246D), the moving lens can
follow targets seen by the fixed lens. This is a pan and tilt function,
described in [ptz.md](ptz.md#dual-lens-cameras-linkage-between-the-lenses).

## Errors met by image and light requests

| Code | Meaning | How the integration reports it |
|---|---|---|
| `-64324` | Refused because privacy mode is on | translated error `privacy_mode_on` |
| `-40101` | Parameter refused, for example a white lamp intensity above the scale of the model | translated error `method_refused`, with the method and the code |
| `-40209` | Invalid arguments (example: `inf_type` written through `setLightFrequencyInfo` on a C520WS hardware 2.0 with firmware 1.2.6) | `invalid_params` with the method |
| `-40106`, `-40105`, `-40210` | Method or section not supported | a read is held back then given up (see [When entities exist](#when-entities-exist)); a write raises `unsupported_setting` (`-40106`), `invalid_params` (`-40210`) or `method_refused` (`-40105`) |

The full list of codes is in
[protocols/requests.md](../../protocols/requests.md). The translation of
errors is in `custom_components/tapo_kasa/coordinator.py`
(`_REFUSAL_KEYS`, `error_translation`).

## Integration summary

Every entity below belongs to the device of its camera, has a translated name
(`strings.json`, shown in brackets) and an icon from `icons.json`. "Child"
says whether a camera paired with a hub can get it.

| Platform and key | Name | Category | Read (query → path) | Write | Exists when | Unavailable when | Child |
|---|---|---|---|---|---|---|---|
| switch `privacy_mode` | Privacy mode | configuration | `LENS_MASK` → `lens_mask.lens_mask_info.enabled` | `setLensMaskConfig` | reported | not reported | yes |
| switch `privacy_zones` | Privacy zones | configuration | `PRIVACY_ZONES` → `cover.cover.enabled` | `setCoverConfig` | reported | not reported | yes, if answered |
| switch `led` | LED | configuration | `LED` → `led.config.enabled` | `setLedStatus` | reported (component `led`) | not reported | yes |
| select `day_night_mode` | Day/night mode | configuration | `LIGHT_FREQUENCY` → `image.common.inf_type` | `setDayNightModeConfig`, per lens | reported | not reported | no |
| select `night_vision_mode` | Night vision | configuration | `NIGHT_VISION` → `image.switch.night_vision_mode` | `setNightVisionModeConfig`, per lens | reported and a known mode offered | not reported | yes |
| switch `flip` | Image flip | configuration | `IMAGE` (child: `ROTATION`) → `image.switch.flip_type` | `setLdc`, per lens (child: `setRotationStatus`) | reported | not reported | yes |
| switch `lens_distortion_correction` | Lens distortion correction | configuration | `IMAGE` → `image.switch.ldc` | `setLdc`, per lens | reported | not reported | yes |
| switch `hdr` | HDR | configuration | `VIDEO_QUALITIES` → `video.main.hdr` | `setHDR` | reported and `"1"` in `hdrs` | not reported | if offered |
| select `light_frequency` | Light frequency | configuration, disabled by default | `LIGHT_FREQUENCY` → `image.common.light_freq_mode` | `setLightFrequencyInfo` | reported | not reported | yes |
| light `spotlight` | Spotlight | none | `WHITE_LAMP_STATUS` → `status` | `reverseWhitelampStatus`, after a fresh read | white lamp and status `0`/`1` | not reported | yes |
| light `forced_spotlight` | Forced spotlight | none | `IMAGE` → `image.switch.force_wtl_state` | `setLdc`, per lens | white lamp and `on`/`off` read | not reported | no |
| number `spotlight_intensity` | Spotlight intensity | configuration | `WHITE_LAMP_CONFIG` → `image.switch.wtl_intensity_level` | `setWhitelampConfig`, per lens | `wtl_intensity_range` ≥ 1 | not reported | yes |
| select `spotlight_duration` | Spotlight duration | configuration | `WHITE_LAMP_CONFIG` → `image.switch.wtl_force_time` | `setWhitelampConfig`, per lens | white lamp and reported | not reported | yes |
| light `floodlight` | Floodlight | none | `FLOODLIGHT_STATUS` → `status`; level `FLOODLIGHT_CONFIG` → `floodlight.config.intensity_level` | `setFloodlightConfig`, then `manualFloodlightOp` | status and usable level | not reported | Unconfirmed |
| light `night_light` | Night light | none | `NIGHT_LIGHT` → `state`; level `NIGHT_LIGHT` → `intensity` | `setNightlightConfig`, then `manualNightlightOp` | state and usable level | not reported | Unconfirmed |
| camera entities | (stream names) | none | `LENS_MASK` | `setLensMaskConfig` through turn on and turn off | see [README.md](README.md) | | yes |

"Per lens" means the per-lens form for the main lens of a multi-lens camera;
"reported" means the value is present in the latest answer. Source files:
`custom_components/tapo_kasa/switch.py` (`SWITCHES`), `select.py` (`SELECTS`),
`number.py` (`NUMBERS`), `light.py` (`LIGHTS`), `camera.py`, and the reads in
`client/catalog.py`.

Not implemented in this area: the zones of the privacy zones, the `auto`
position of the LED, the day and night thresholds and schedule, smart
infrared, image rotation, every exposure and colour setting, the video stream
settings, the on-screen display, the smart white light and its schedule, the
floodlight durations, triggers and schedule, and the image settings of the
second lens of a multi-lens camera.

## Unconfirmed points

1. Which image write methods a hub child accepts besides `setRotationStatus`.
2. Whether the light frequency can differ between the two lenses of a
   multi-lens camera.
3. The image actions refused with `-64324` while privacy mode is on, and
   whether a pan and tilt camera parks its lens in privacy mode.
4. The cause of the lock-ups reported when many cameras get preset moves and
   privacy mode writes at once.
5. The component of the privacy zones, the members of a zone and the write
   that draws one.
6. What the `auto` position of the doorbell LED does, and whether
   `setLedStatus` accepts it.
7. The meaning and write of the day and night thresholds, schedule, delay,
   sensitivity and smart infrared members, and the `inf_type` value that
   selects a schedule.
8. Whether `inf_type` keeps an effect while a white light night vision mode
   is selected.
9. The behaviour of the `dbl_night_vision` and `shed_night_vision` modes and
   the members that schedule the latter.
10. The values and write of `rotate_type`.
11. Whether lens distortion correction has an effect on cameras that do not
    list the `ldc` component.
12. Whether switching HDR restarts the stream.
13. The write method of the exposure, colour and white balance members, and
    the range of the colour members.
14. The answer of `getDualCamCapability`.
15. The write that changes the video stream settings (the native `set` of
    the quality was seen on one model only), and the meaning of the quality values
    1, 3 and 5.
16. The members of each on-screen display item, and the meaning and requests
    of `timeFormat` and `batCamOsd`.
17. The meaning of `rest_time` and `wtl_manual_start_flag`, and whether
    `setWhitelampConfig` forces the white lamp on models where `setLdc` does
    not.
18. The range of `wtl_force_time` the cameras accept.
19. The meaning and write of the smart white light members.
20. The floodlight config members beyond the six listed, and their models.
21. The component and the models of the night light, and its types
    besides `cold`.
22. Whether hub children can have a floodlight or a night light.
