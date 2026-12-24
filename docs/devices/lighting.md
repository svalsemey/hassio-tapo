# Bulbs, light strips and lamps

This document describes the Tapo and Kasa lights that stand on their own on
the network: white bulbs (Tapo L510, L520, L610; Kasa KL50, KL60, KL110,
KL110B, LB100, LB110, LB120), tunable white bulbs (Kasa KL120), colour bulbs
and spots (Tapo L430C, L430P, L530, L530EA, L531, L535, L630; Kasa KL125,
KL130, KL135, LB130, LB230), and light strips (Tapo L900, L920, L930; Kasa
KL400L5, KL400L10, KL420L5, KL430) with their segments and lighting effects.

For each type it gives the models, how they are reached, the requests of the
smart dialect (Tapo and recent Kasa lights) and of the legacy IOT dialect
(first-generation Kasa lights), every member those requests answer with its
JSON type, unit, range and enumeration, the effects with their identifiers
and parameters, presets, transitions, power-on states, automatic white,
music sync, the quirks seen across firmware, and the entities a Home
Assistant implementation would create.

Dimmers (wall and plug-in), the KS240 light output and the P306 lamp output
are switches of a load rather than lights with a colour; their requests are
described in [plugs-and-switches.md](plugs-and-switches.md), and this
document only points out what they share with bulbs. Lamps of cameras
(floodlight, spotlight, night light of a baby monitor) are described in
[cameras/image-and-light.md](cameras/image-and-light.md).

**Status: Not supported.** Version 0.0.1 of the integration refuses every
light of this document during the configuration flow (see
[What the integration does today](#what-the-integration-does-today)). No
feature listed here is implemented: every feature status below is "Not
implemented" unless stated otherwise. This document is written so that
support can be implemented from it alone.

## Contents

- [Models](#models)
- [Identification and transport](#identification-and-transport)
- [Components](#components)
- [Light state: get_device_info](#light-state-get_device_info)
- [On, off and brightness](#on-off-and-brightness)
- [Colour temperature](#colour-temperature)
- [Hue, saturation and colour modes](#hue-saturation-and-colour-modes)
- [Writing a light state](#writing-a-light-state)
- [Gentle on and off](#gentle-on-and-off)
- [Power-on state after an outage](#power-on-state-after-an-outage)
- [Presets](#presets)
- [Dynamic light effects of bulbs](#dynamic-light-effects-of-bulbs)
- [Lighting effects of light strips](#lighting-effects-of-light-strips)
- [Segments and segment effects](#segments-and-segment-effects)
- [Automatic white and circadian lighting](#automatic-white-and-circadian-lighting)
- [Music sync](#music-sync)
- [Schedules, countdown and away mode](#schedules-countdown-and-away-mode)
- [Usage statistics](#usage-statistics)
- [Firmware, Wi-Fi, cloud, Matter and HomeKit](#firmware-wi-fi-cloud-matter-and-homekit)
- [Legacy IOT bulbs and light strips](#legacy-iot-bulbs-and-light-strips)
- [Refresh plan and cost](#refresh-plan-and-cost)
- [Quirks and firmware differences](#quirks-and-firmware-differences)
- [What the integration does today](#what-the-integration-does-today)
- [Home Assistant entities an implementation would expose](#home-assistant-entities-an-implementation-would-expose)
- [Implementation checklist](#implementation-checklist)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Models

Conventions: *Family* is the `device_type` of discovery and the `type` of
`get_device_info`; transports are named as in
[plugs-and-switches.md](plugs-and-switches.md#models) (`AES` the
`securePassthrough` exchange over HTTP 80, `KLAP` version 2 on HTTP 80, `XOR`
the obfuscated channel on TCP 9999). The discovery answer names the variant
and region (`L530E(EU)`, `L900-10(US)`) while `get_device_info.model` gives
the base model (`L530`, `L900`).

### Smart dialect: bulbs and spots

Every model below has the family `SMART.TAPOBULB`.

| Model (variants) | Kind | Colour temperature range (K) | Colour | Effects | Matter | Hardware and transports (firmware) | Status |
|---|---|---|---|---|---|---|---|
| L510 (L510B, L510E) | dimmable white bulb | 2700 fixed | no | no | no | hw 3.0: AES (1.0.5); KLAP (1.1.2) | Not supported |
| L520 | dimmable white bulb | Unconfirmed | no | no | no | KLAP expected; no answer observed | Not supported |
| L610 | dimmable white spot (GU10) | Unconfirmed | no | no | no | KLAP expected; no answer observed | Not supported |
| L530 (L530B, L530E) | colour bulb | 2500 to 6500 | yes | dynamic effects | no | hw 2.0 and 3.0: AES (1.0.6); KLAP (1.1.0, 1.1.1, 1.1.6, 1.1.9) | Not supported |
| L530EA | colour bulb, newer generation | 2500 to 6500 | yes | dynamic effects | no | hw 1.0: KLAP with `tpap_preferred: false` (1.4.2) | Not supported |
| L531 | colour bulb | Unconfirmed | Unconfirmed | Unconfirmed | Unconfirmed | no answer observed | Not supported |
| L535 (L535B, L535E) | colour bulb | 2500 to 6500 | yes | dynamic effects | yes | hw 3.0: KLAP (1.1.8) | Not supported |
| L630 | colour spot (GU10) | 2200 to 6500 | yes | dynamic effects | no | hw 1.0: KLAP (1.1.2) | Not supported |
| L430C, L430P | colour bulbs with segment effects and music sync | 2500 to 6500 | yes | segment effects | no | hw 1.0: KLAP (L430C 1.0.4, L430P 1.0.9) | Not supported |

### Smart dialect: light strips

Every model below has the family `SMART.TAPOBULB` and the `light_strip`
component.

| Model (variants) | Addressable | Colour temperature range (K) | Effects | HomeKit | Transports (firmware) | Status |
|---|---|---|---|---|---|---|
| L900 (L900-5, L900-10: 5 m and 10 m) | no: one colour for the whole strip | 9000 fixed (Unconfirmed meaning; see [Colour temperature](#colour-temperature)) | strip lighting effects | no | EU: AES (1.0.17), KLAP (1.1.0); US: AES without `lv` (1.0.11) | Not supported |
| L920 (L920-5) | yes, 50 segments | 9000 fixed | strip effects, segment effects | no | EU: AES without `lv` (1.0.7), KLAP (1.1.3); US: KLAP (1.1.0, 1.1.3) | Not supported |
| L930 (L930-5) | yes, 50 segments, with tunable white | 2500 to 6500 | strip effects, segment effects | yes | EU: KLAP (1.2.5); US: KLAP (1.1.2) | Not supported |

### Legacy IOT dialect: bulbs

Every model below has the family `IOT.SMARTBULB`. Its answers carry no TDP
description, so it is taken to speak the XOR channel on TCP port 9999
(Unconfirmed: the channel of each observed answer is not recorded).

| Model | Kind | Hardware (firmware) | Notes | Status |
|---|---|---|---|---|
| KL50 | dimmable white, filament | US 1.0 (1.1.13) | | Not supported |
| KL60 | dimmable white, filament | UN/US 1.0 (1.1.4, 1.1.13) | filament per `dev_name` | Not supported |
| KL110 | dimmable white | US 1.0 (1.8.11) | | Not supported |
| KL110B | dimmable white | UN 1.0 (1.8.11) | | Not supported |
| LB100 | dimmable white | US 1.0 (1.8.11) | | Not supported |
| LB110 | dimmable white | US 1.0 (1.8.11) | | Not supported |
| LB120 | tunable white | no answer observed | | Not supported |
| KL120 | tunable white | US 1.0 (1.8.6, 1.8.11) | | Not supported |
| KL125 | colour | US 1.20, 2.0, 4.0 (1.0.5, 1.0.7) | | Not supported |
| KL130 | colour | EU/US 1.0 (1.8.8, 1.8.11) | reports its power | Not supported |
| KL135 | colour | US 1.0, 2.6 (1.0.6, 1.0.9, 1.0.15) | | Not supported |
| LB130 | colour | US 1.0 (1.8.11) | | Not supported |
| LB230 | colour | no answer observed | | Not supported |

### Legacy IOT dialect: light strips

| Model | Segments (`length`) | Hardware (firmware) | Status |
|---|---|---|---|
| KL400L5 | 16 on early firmware, 1 later | US 1.0 (1.0.5, 1.0.8, 1.0.11) | Not supported |
| KL400L10 | 1 | US 1.0 (1.0.10, 1.0.11) | Not supported |
| KL420L5 | 50 | US 1.0 (1.0.2, 1.0.7) | Not supported |
| KL430 | 16 | UN/US 1.0, 2.0 (1.0.8 to 1.0.11) | Not supported |

### Related lights described elsewhere

| Device | Where |
|---|---|
| S500D, S505D, S515D, P135, HS220, KS225 dimmers and the KS240 light output | [plugs-and-switches.md](plugs-and-switches.md#dimmers) |
| P306 lamp output (`plug.powerstrip.sub-bulb`, type `SMART.TAPOBULB`, brightness only) | [plugs-and-switches.md](plugs-and-switches.md#p306-lamp-output-and-usb-sockets) |
| IOT dimmers (HS220 hw 1 and 2, KS220, KS220M, KS230, KP405, ES20M) | [plugs-and-switches.md](plugs-and-switches.md#legacy-iot-dialect) |
| Camera lamps | [cameras/image-and-light.md](cameras/image-and-light.md) |

## Identification and transport

Discovery, accounts and transports are the same as for plugs: see
[plugs-and-switches.md](plugs-and-switches.md#identification-and-transport),
[../protocols/discovery.md](../protocols/discovery.md) and
[../protocols/transports.md](../protocols/transports.md).

- Tapo lights answer the TDP probe on UDP 20002 with `device_type`
  `SMART.TAPOBULB`, `mgt_encrypt_schm.encrypt_type` `AES` or `KLAP`,
  `http_port` 80, `is_support_https` false and `lv` 2 (absent on the old AES
  firmware of L900-10 US 1.0.11 and L920-5 EU 1.0.7).
- The L530EA on 1.4.2 negotiates the `tpap` component and announces
  `tpap_preferred: false`: it still logs in with KLAP. Unconfirmed: lights
  moving to TPAP on firmware 1.4.x (L510 hardware 3, L610 and L630
  refusing their previous login after such an update); a discovery answer
  on those firmware would confirm it.
- Unconfirmed: Kasa IOT lights answer the legacy probe on UDP 9999 with
  their whole `get_sysinfo`, and are reached on TCP 9999 without an
  account.
- A smart light is a bulb when it has the `brightness` component and is not
  a light strip; it is a light strip when it has the `light_strip` component.
  An IOT light is a light strip when `get_sysinfo` holds `length`, a bulb
  otherwise. The capabilities come from the components (smart) or from the
  `is_dimmable`, `is_variable_color_temp` and `is_color` flags (IOT).

## Components

Component versions negotiated by `component_nego` (`—` absent; `1,3` two
observed firmware differing). The full vocabulary is in
[../reference/smart-components.md](../reference/smart-components.md).

| Component | L430C | L430P | L510 | L530 | L530EA | L535 | L630 | L900 | L920 | L930 |
|---|---|---|---|---|---|---|---|---|---|---|
| `account`, `antitheft`, `cloud_connect`, `iot_cloud`, `inherit`, `localSmart`, `quick_setup` (3), `sunrise_sunset`, `synchronize`, `time`, `device_local_time`, `wireless` | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| `device` | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `firmware` | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 1,2 | 1,2 | 2 |
| `countdown` | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `schedule` | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `default_states` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `brightness` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `bulb_quick_control` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `color` | 1 | 1 | — | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `color_temperature` | 1 | 1 | — | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `on_off_gradually` | 3 | 3 | 3 | 1,3 | 4 | 3 | 3 | 1 | 1 | 1 |
| `preset` | 3 | 3 | 1 | 1 | 3 | 1 | 1 | 3 | 3 | 3 |
| `light_effect` | — | — | — | 1 | 1 | 1 | 1 | — | — | — |
| `auto_light` | 3 | 3 | — | 1 | 3 | 1 | 1 | — | — | 1 |
| `light_strip` | — | — | — | — | — | — | — | 1 | 1 | 1 |
| `light_strip_lighting_effect` | — | — | — | — | — | — | — | 1,2 | 1,2 | 2 |
| `segment` | — | — | — | — | — | — | — | — | 1 | 1 |
| `segment_effect` | 2 | 2 | — | — | — | — | — | — | 1 | 1 |
| `music_rhythm` | — | — | — | — | — | — | — | 2,3 | 2,3 | 3 |
| `music_rhythm_v2` | — | — | — | — | — | — | — | — | — | 4 |
| `music_rhythm_bulb` | 4 | 4 | — | — | — | — | — | — | — | — |
| `bccp` | 1 | 1 | — | — | — | — | — | — | — | — |
| `matter` | — | — | — | — | — | 2 | — | — | — | — |
| `homekit` | — | — | — | — | — | — | — | — | — | 2 |
| `tpap` | — | — | — | — | 1 | — | — | — | — | — |

Component to request:

| Component | Read | Write |
|---|---|---|
| `device`, `brightness`, `color`, `color_temperature`, `default_states`, `bulb_quick_control`, `light_strip` | `get_device_info` (state), `get_device_usage` | `set_device_info` |
| `on_off_gradually` | `get_on_off_gradually_info` | Unconfirmed: `set_on_off_gradually_info` |
| `preset` | `get_preset_rules` | Unconfirmed: `edit_preset_rules` or `set_preset_rules` |
| `light_effect` | `get_dynamic_light_effect_rules`; state in `get_device_info` | Unconfirmed: `set_dynamic_light_effect_rule_enable` |
| `light_strip_lighting_effect` | `get_lighting_effect`; state in `get_device_info.lighting_effect` | Unconfirmed: `set_lighting_effect` |
| `segment` | `get_device_segment` | none known |
| `segment_effect` | `get_segment_effect_rule`; state in `get_device_info.segment_effect` | Unconfirmed: `set_segment_effect_rule` |
| `auto_light` | `get_auto_light_info` (version 1); state in `get_device_info` (version 3) | Unconfirmed: `set_auto_light_info` |
| `music_rhythm`, `music_rhythm_v2`, `music_rhythm_bulb` | state in `get_device_info` | Unconfirmed |
| `countdown`, `schedule`, `antitheft` | `get_countdown_rules`, `get_schedule_rules`, `get_next_event`, `get_antitheft_rules` | as for plugs, Unconfirmed |
| `firmware`, `wireless`, `cloud_connect`, `time`, `matter`, `homekit`, `inherit` | as for plugs | as for plugs |

## Light state: get_device_info

`get_device_info` (no params) carries the whole light state. Identity, Wi-Fi
and location members are those of plugs (see
[plugs-and-switches.md](plugs-and-switches.md#identity-and-state-get_device_info));
the light members are:

| Member | JSON type | Unit, range, enumeration | Meaning | Models |
|---|---|---|---|---|
| `device_on` | boolean | | light on | all |
| `brightness` | integer | %, 10 to 100 seen in state, 1 to 100 in presets (Unconfirmed: 1 is the lowest level accepted in a write) | level | all |
| `color_temp` | integer | K; 0, or inside `color_temp_range` | white colour temperature; **0 means the light shows a hue and saturation colour** | colour and tunable models |
| `color_temp_range` | array of 2 integers | K, `[min, max]` | accepted colour temperatures | all (L510 `[2700, 2700]`, L900 and L920 `[9000, 9000]`) |
| `hue` | integer | degrees, 0 to 354 seen (Unconfirmed: up to 360) | colour hue | colour models |
| `saturation` | integer | %, 0 to 100 | colour saturation | colour models |
| `default_states` | object | see [Power-on state after an outage](#power-on-state-after-an-outage) | | all |
| `overheated` | boolean | | overheat protection tripped | all |
| `dynamic_light_effect_enable` | boolean | | a dynamic effect runs | bulbs with `light_effect`, L430C, L430P |
| `dynamic_light_effect_id` | string | `L1` seen (`L2` expected, the id of the second scene) | running dynamic effect | L530EA |
| `lighting_effect` | object | see [Lighting effects of light strips](#lighting-effects-of-light-strips) | current strip effect | light strips |
| `segment_effect` | object | `id`, `name`, `enable`, `custom`, `brightness`, `display_colors` | current segment effect | L430C, L430P, L920, L930 |
| `music_rhythm_enable` | boolean | | music sync on | L430C, L430P, L510, light strips |
| `music_rhythm_mode` | string | `single_lamp` | music sync mode | same |
| `auto_biorhythm_light_enable` | boolean | | circadian white on | L430C, L430P, L530EA |
| `auto_biorhythm_light_id` | string | `R0` | circadian programme | L530EA |
| `avatar` | string | `""`, `bulb`, `floor_lamp_3`, `hang_lamp_1`, `light_strip` | icon chosen in the app | all |

Lights have no `on_time` member: Unconfirmed whether some firmware report it.

## On, off and brightness

| Item | Fact |
|---|---|
| State | `device_on`, `brightness` |
| Write | `set_device_info` with `{"device_on": true}`, `{"device_on": false}`, `{"brightness": 1..100}`, or several members at once |
| Brightness 0 | Unconfirmed: not accepted as off, and the device's answer to 0; switching off with `device_on: false` is safe |
| Setting a level while off | Unconfirmed: whether `brightness` alone turns the light on; sending `device_on: true` with it is safe |
| Home Assistant scale | 1 to 100 % ↔ 1 to 255 |

Status in the integration: Not implemented.

## Colour temperature

| Model | `color_temp_range` | Tunable white |
|---|---|---|
| L510 | 2700, 2700 | no: a fixed warm white |
| L530, L530EA, L535, L430C, L430P | 2500, 6500 | yes |
| L630 | 2200, 6500 | yes |
| L930 | 2500, 6500 | yes (Unconfirmed: a dedicated white channel) |
| L900, L920 | 9000, 9000 | no. `color_temp` reads 0 or 9000 on them, and their presets hold 0 and 9000. Unconfirmed: these strips have no white LEDs and 9000 is a fixed placeholder |

- `color_temp` above 0 means the light shows white at that temperature.
  Unconfirmed: `hue` and `saturation` then keep their last values and are
  ignored.
- A Home Assistant light exposes the colour temperature mode only when the
  range is wider than one value; its bounds come from `color_temp_range`,
  and a requested value outside it is clamped by the client before writing.
- Write: `set_device_info` with `{"color_temp": <K>}` (with `brightness` if
  needed). Unconfirmed: whether the device clamps or refuses a value outside
  its range.

Status in the integration: Not implemented.

## Hue, saturation and colour modes

| Item | Fact |
|---|---|
| Members | `hue` (degrees, 0 to 354 seen), `saturation` (%, 0 to 100) |
| Colour mode | `color_temp` = 0 → hue and saturation; `color_temp` > 0 → white; `dynamic_light_effect_enable`, `lighting_effect.enable` = 1 or `segment_effect.enable` = 1 → an effect drives the colour |
| Write | `set_device_info` with `{"hue": <0..360>, "saturation": <0..100>, "color_temp": 0}`; Unconfirmed: whether `color_temp: 0` is needed to leave white mode or whether hue and saturation alone switch the mode |
| Brightness | independent of hue and saturation: a colour is hue, saturation and `brightness` |

Home Assistant colour modes per model:

| Models | Supported colour modes |
|---|---|
| L510, L520, L610, P306 lamp output, dimmers | `brightness` |
| L530, L530EA, L535, L630, L430C, L430P, L930 | `color_temp` and `hs` |
| L900, L920 | `hs` |
| IOT bulbs | from the flags: `brightness` (`is_dimmable`), `color_temp` (`is_variable_color_temp`), `hs` (`is_color`) |

Status in the integration: Not implemented.

## Writing a light state

All light changes of the smart dialect go through `set_device_info`; the
members are those read in `get_device_info`. Examples with placeholders:

```json
{"method":"set_device_info","request_time_milis":1797638400123,"terminal_uuid":"ASNFZ4mrze8BI0VniavN7w==","params":{"device_on":true,"brightness":60,"color_temp":2700}}
```

```json
{"method":"set_device_info","request_time_milis":1797638400456,"terminal_uuid":"ASNFZ4mrze8BI0VniavN7w==","params":{"device_on":true,"hue":240,"saturation":100,"color_temp":0,"brightness":80}}
```

Both answer `{"error_code":0}`. Rules:

- Leave out what does not change; never send null.
- Unconfirmed: turning a light on restores its last colour and level unless
  they are sent.
- The smart dialect has no transition per request on bulbs: the fade is the
  one of [Gentle on and off](#gentle-on-and-off). Unconfirmed: a
  `transition` member accepted by some firmware; one test request would tell.
- Starting a white or colour state while an effect runs: Unconfirmed whether
  the effect stops by itself; disabling it first (see the effect sections)
  is safe.

Status in the integration: Not implemented.

## Gentle on and off

The `on_off_gradually` component fades the light when it is switched.

| Version | Models | `get_on_off_gradually_info` answer |
|---|---|---|
| 1 | L530 on early firmware (EU 1.0.6 and 1.1.0, US 1.1.0), L900, L920, L930 | `enable` (boolean): one switch for both directions, fixed duration |
| 3 | L430C, L430P, L510, L530 on later firmware, L535, L630 | `on_state` and `off_state`, each `{enable (boolean), duration (integer, seconds: 1 to 8 seen on, 1 to 10 seen off), max_duration (integer, 60)}` |
| 4 | L530EA | as version 3, plus `change_state.enable` (boolean): fade also when the colour or level changes |

Write: Unconfirmed: `set_on_off_gradually_info` with the same members
(`{"enable": true}` for version 1, `{"on_state": {"enable": true, "duration": 2}}`
for versions 3 and 4).

Status in the integration: Not implemented.

## Power-on state after an outage

Reported in `get_device_info.default_states`, written with `set_device_info`.

| Form | Members | Values | Models |
|---|---|---|---|
| White bulb | `re_power_type`, `brightness.type`, `brightness.value` | `re_power_type` `always_on` or `last_states`; `brightness.type` `last_states` or Unconfirmed `custom` with `brightness.value` 1 to 100 | L510 |
| Colour bulbs and strips | `type`, `re_power_type`, `state` | `type` `last_states` or `custom`; `re_power_type` `always_on` or `last_states` (absent on the strips); `state` `{brightness, color_temp, hue, saturation}` used with `custom` | L430C, L430P, L530, L530EA, L535, L630, L900, L920, L930 |

Write example: `{"default_states": {"type": "custom", "state": {"brightness": 100, "color_temp": 2700, "hue": 0, "saturation": 0}}}`.
Unconfirmed: whether a partial object is accepted, and whether
`re_power_type` `always_off` exists on lights (dimmers accept it).

Status in the integration: Not implemented.

## Presets

Presets are the colour buttons of the vendor app.

| Version | Models | `get_preset_rules` answer |
|---|---|---|
| 1, white | L510 | `brightness`: array of 5 integers (1 to 100) |
| 1, colour | L530, L535, L630 | `states`: array of 7 objects `{brightness, color_temp, hue, saturation}`, not paged |
| 3 | L430C, L430P, L530EA, L900, L920, L930 | `states` paged with `start_index` and `sum` (7); on L920 an element may also hold a whole `lighting_effect` object (a scene preset) |

Ranges seen in presets: `brightness` 1 to 100, `color_temp` 0 or 2500 to 9000,
`hue` 0 to 300, `saturation` 30 to 100.

Applying a preset is writing its members with `set_device_info` (or, for a
scene preset, its effect: see below). Editing presets: Unconfirmed write
(`edit_preset_rules` or `set_preset_rules`).

Light strips on several firmware answer an incomplete page: 4 states of the
7 announced by `sum`. Ask the next page with `{"start_index": 4}`; Unconfirmed
whether the device then answers the remaining three.

Status in the integration: Not implemented.

## Dynamic light effects of bulbs

Bulbs with the `light_effect` component (L530, L530EA, L535, L630) hold two
colour-changing scenes.

`get_dynamic_light_effect_rules` (params `{"start_index":0}`), paged:

| Member | JSON type | Unit, range, enumeration | Meaning |
|---|---|---|---|
| `enable` | boolean | | a scene runs |
| `max_count` | integer | 2 | number of scenes |
| `start_index`, `sum` | integer | 0; 2 | paging |
| `rule_list[].id` | string | `L1`, `L2` | scene identifier |
| `rule_list[].scene_name` | string | Base64 of the name given in the app, or empty for a built-in scene | name |
| `rule_list[].change_mode` | string | `bln`, `direct` (Unconfirmed: a breathing fade and a jump) | how the scene moves from one colour to the next |
| `rule_list[].change_time` | integer | ms, 1000 to 3000 | time per step |
| `rule_list[].color_status_list` | array of 4 to 8 arrays of 4 integers | values 0 to 2700 | the colours of the scene. Unconfirmed: the order of the four integers (expected hue, saturation, colour temperature and brightness, given a maximum of 2700) |

State: `get_device_info.dynamic_light_effect_enable` (boolean) and, on
L530EA, `dynamic_light_effect_id` (`L1`). Start and stop: Unconfirmed:
`set_dynamic_light_effect_rule_enable` with `{"enable": true, "id": "L1"}`
or `{"enable": false}`. The L430C and L430P report
`dynamic_light_effect_enable` without the component (their effects are
segment effects).

For Home Assistant the effect list of such a bulb is the scene names (or
`L1` and `L2` translated as "Scene 1" and "Scene 2" when the name is empty),
plus off.

Status in the integration: Not implemented.

## Lighting effects of light strips

Strips with `light_strip_lighting_effect` (L900, L920, L930) play effects
described by one object, read with `get_lighting_effect` (no params) and
mirrored in `get_device_info.lighting_effect`.

| Member | JSON type | Unit, range, enumeration | Meaning |
|---|---|---|---|
| `id` | string | `TapoStrip_` followed by 22 letters and digits; empty when no effect was chosen | effect identifier |
| `name` | string | effect name: `Aurora`, `Rainbow`, `Sunrise`, `Sunset`, `Warm Aurora` seen; `softAP` or `station` (with an empty `id`) while no effect has been chosen since setup | display name |
| `enable` | integer | 0 or 1 | effect running |
| `custom` | integer | 0 built-in, 1 made in the app | origin |
| `brightness` | integer | %, 0 to 100 | brightness of the effect |
| `type` | string | `sequence`, `pulse` (Unconfirmed: colours that move along the strip, and a strip that breathes between colours); Unconfirmed: IOT strips also use `random` | animation |
| `sequence` | array of 4 to 16 `[hue, saturation, value]` | hue 0 to 300 seen, saturation and value 0 to 100 | colours of the animation |
| `display_colors` | array of 0 to 4 `[hue, saturation, value]` | same | colours shown for the effect in the app |
| `duration` | integer | 0 to 600; Unconfirmed unit (seconds or milliseconds) | duration of one pass |
| `transition` | integer | ms, 400 to 60000 | time between two colours |
| `repeat_times` | integer | 0 forever, 1 once | repetitions |
| `direction` | integer | 1 to 4 | direction of movement (Unconfirmed mapping) |
| `spread` | integer | 1 to 16 | number of segments a colour spans |
| `expansion_strategy` | integer | 0 to 2 | how the sequence is spread over the segments (Unconfirmed meaning of each value) |
| `segments` | array of integers | `[0]` seen | segments the effect applies to |
| `segment_length` | integer | 1 | Unconfirmed |
| `run_time` | integer | 0 | Unconfirmed |
| `trans_sequence` | array | empty | Unconfirmed |

Built-in effects observed, with their identifiers:

| `id` | `name` | `type` |
|---|---|---|
| `TapoStrip_1OVSyXIsDxrt4j7OxyRvqi` | `Sunrise` | `pulse` |
| `TapoStrip_5NiN0Y8GAUD78p4neKk9EL` | `Sunset` | `pulse` |
| `TapoStrip_1MClvV18i15Jq3bvJVf0eP` | one of `Aurora`, `Rainbow`, `Warm Aurora` (Unconfirmed mapping) | `sequence` or `pulse` |
| `TapoStrip_639hjRuGECd1gsSbFAINNn` | same | same |
| `TapoStrip_7CC5y4lsL8pETYvmz7UOpQ` | same | same |
| `""` (empty) | `station` or `softAP` | `sequence`: the object a strip holds when no effect was chosen since its setup; `enable` 0 |

The vendor app offers more built-in effects; the full catalogue and each
effect's object are Unconfirmed: one read of `get_lighting_effect` after
choosing each effect in the app would give them. Since a built-in effect is
defined by its whole object, a client that wants to start one must hold that
object (captured from the device or the app) and send it.

Start, change and stop: Unconfirmed: `set_lighting_effect` with the whole
effect object and `enable` 1, or `{"enable": 0}` to stop (`id` kept).
Choosing a preset that embeds a `lighting_effect` (L920) starts that effect.

Status in the integration: Not implemented.

## Segments and segment effects

| Item | Fact | Models |
|---|---|---|
| Segment count | `get_device_segment` (no params) answers `segment` (integer, 50 seen on 5 m strips) | L920, L930 |
| Segment effect | `get_segment_effect_rule` (no params) and `get_device_info.segment_effect`: `id` (string, empty when none), `name` (`Warm Aurora`, `station` seen), `enable` (0 or 1), `custom` (0 or 1), `brightness` (0 to 100), `display_colors` (array of `[hue, saturation, value]`) | L920, L930, L430C, L430P |
| Per-segment colour | Unconfirmed: a request that sets one colour per segment; no read shows per-segment state | |
| Write | Unconfirmed: `set_segment_effect_rule` with the effect object | |

Version 2 of `segment_effect` (L430C, L430P) shows that these bulbs have more
than one addressable zone; Unconfirmed: the number of zones and the physical
form of the L430 (a bulb with zones, by its components).

The L900 has `light_strip` without `segment`: it shows one colour along the
whole strip.

Status in the integration: Not implemented.

## Automatic white and circadian lighting

| Version | Models | Read | Members |
|---|---|---|---|
| 1 | L530, L535, L630, L930 | `get_auto_light_info` (no params) | `enable` (boolean), `mode` (`light_track` seen) |
| 3 | L430C, L430P, L530EA | state in `get_device_info` | `auto_biorhythm_light_enable` (boolean), `auto_biorhythm_light_id` (`R0`) |

The feature changes the white temperature and level through the day
(circadian lighting, called biorhythm in the newer firmware). Unconfirmed:
what `light_track` follows, and whether other modes exist; reads after each
option of the app would tell. Write: Unconfirmed: `set_auto_light_info` with
`{"enable": <bool>, "mode": "light_track"}` (version 1) and
`set_device_info` with `auto_biorhythm_light_enable` (version 3).

Schedules of lights carry an `auto` member in `desired_states`
(see [Schedules, countdown and away mode](#schedules-countdown-and-away-mode)),
which switches automatic white on at the scheduled time (Unconfirmed).

The IOT bulbs have a `circadian` mode in their light state (Unconfirmed
member name).

Status in the integration: Not implemented.

## Music sync

| Component | Models | State |
|---|---|---|
| `music_rhythm` version 2 or 3 | L900, L920, L930 | `music_rhythm_enable` (boolean), `music_rhythm_mode` (`single_lamp`) in `get_device_info` |
| `music_rhythm_v2` version 4 | L930 | same members |
| `music_rhythm_bulb` version 4 | L430C, L430P | same members |
| none | L510 | reports the two members without the component |

Unconfirmed: the colours follow the sound captured by the phone running the
vendor app, which sends them to the light; no model has a microphone
component. Unconfirmed: `single_lamp` is the mode where one light follows the
music on its own, the other mode being for several lights together. A Home
Assistant implementation can show the state; driving music sync without the
phone is not expected to be possible.

Status in the integration: Not implemented.

## Schedules, countdown and away mode

The requests are those of plugs (see
[plugs-and-switches.md](plugs-and-switches.md#schedules-and-next-event)), with
a light state in `desired_states`:

| Member | JSON type | Unit, range | Meaning |
|---|---|---|---|
| `on` | boolean | | switch on or off |
| `brightness` | integer | %, 1 to 100 | level |
| `color_temp` | integer | K or 0 | white temperature |
| `hue`, `saturation` | integer | 0 to 360; 0 to 100 | colour |
| `auto` | boolean | | automatic white (Unconfirmed) |
| `transition_period` | integer | ms; 0 or 1800000 seen (L430C) | duration of a gradual change (Unconfirmed: 1800000 is a 30-minute wake-up or fall-asleep fade) |

Observed: `schedule_rule_max_count` 32 on bulbs, 16 (L900), 24 (L920) or 32
(L930) on strips; rules (only on an L430C) at sunset with `time_offset` −30;
`get_next_event` with `id`, `type` 1, `s_time` and the `desired_states` of the
next rule (L430C); a countdown `delay` of 120 seconds with
`desired_states.on` false (L630).

Status in the integration: Not implemented.

## Usage statistics

`get_device_usage` answers `time_usage` (minutes), `power_usage` (Wh) and
`saved_power` (Wh) over `today`, `past7` and `past30`, plus `_mwh` variants on
L530EA. Lights have no energy meter component: Unconfirmed whether
`power_usage` is estimated from the rated power and the level. Some firmware
answer absurd values (`time_usage.past7` 135451055, `saved_power.today`
33862137): a client must bound them (for example ignore a day value above
1440 minutes) before exposing them.

Status in the integration: Not implemented.

## Firmware, Wi-Fi, cloud, Matter and HomeKit

As for plugs: `get_latest_fw`, `get_fw_download_state`,
`get_auto_update_info`, `get_wireless_scan_info`, `get_connect_cloud_state`,
`get_matter_setup_info` (L535), `get_homekit_info` (L930) and
`get_inherit_info` (`inherit_status` on L430C, L430P, L530EA; success without
result elsewhere). See
[plugs-and-switches.md](plugs-and-switches.md#firmware-wi-fi-cloud-matter-and-homekit).
`get_latest_fw` is absent from the observed answers of L530 EU 1.0.6, L630
1.1.2, L900-5 EU 1.0.17 and L920-5 EU 1.0.7 (Unconfirmed: whether those
firmware refuse it). `bulb_quick_control`
has no read: Unconfirmed meaning (quick control from the app's device list).

Status in the integration: Not implemented.

## Legacy IOT bulbs and light strips

The first-generation Kasa lights speak the IOT dialect on TCP port 9999 over
the XOR channel, without an account. The dialect (request shape, merged
modules, `err_code`, limits) is described in
[plugs-and-switches.md](plugs-and-switches.md#legacy-iot-dialect) and
[../protocols/requests.md](../protocols/requests.md). Two limits matter more
for lights:

- Unconfirmed: bulbs and light strips build only small answers; keeping a
  merged query under an estimated 4096 bytes (1024 for `get_sysinfo`, 256
  per additional module) is advised.
- Unconfirmed: sending `{"system":{"get_sysinfo":{}}}` alone first and
  probing optional modules once without retry avoids failures.

### get_sysinfo of a light

Besides the identity members of plugs (`model`, `deviceId`, `hwId`,
`oemId`, `sw_ver`, `hw_ver`, `alias`, `rssi`, `status`, `obd_src`), a light
reports the members below. Seen in a device answer: `is_dimmable`,
`is_variable_color_temp`, `is_color` and, on strips, `length`. Unconfirmed:
the other members, which are the names commonly used for these lights.

| Member | JSON type | Meaning |
|---|---|---|
| `mic_type` | string | `IOT.SMARTBULB` |
| `mic_mac` | string | MAC, 12 hexadecimal digits without separator (some light strips use colons) |
| `description` | string | product description (filament models say so) |
| `is_dimmable` | integer | 1 when the level can change |
| `is_variable_color_temp` | integer | 1 when the white temperature can change |
| `is_color` | integer | 1 when the light has colour |
| `light_state` | object | current state. Unconfirmed members: `on_off` (0 or 1), `mode` (`normal` or `circadian`), `hue`, `saturation`, `color_temp`, `brightness`, and `dft_on_state` (the state restored at the next switch-on) while off |
| `preferred_state` | array | presets of the app. Unconfirmed members: `index`, `hue`, `saturation`, `color_temp`, `brightness` |
| `lighting_effect_state` | object | current effect of a light strip (same members as an effect object, Unconfirmed) |
| `length` | integer | light strips only: number of segments (16 on KL430 and early KL400L5 firmware, 50 on KL420L5, 1 on later KL400 firmware) |
| `ctrl_protocols`, `dev_state`, `disco_ver`, `heapsize`, `is_factory`, `LEF` | various | Unconfirmed meaning; `LEF` is expected to flag light effect support |

### Modules

| Module | Commands | Devices |
|---|---|---|
| `smartlife.iot.smartbulb.lightingservice` | Unconfirmed: `get_light_state`, `transition_light_state` (members `on_off`, `brightness`, `hue`, `saturation`, `color_temp`, `transition_period` in ms, `ignore_default`), `get_light_details`, `get_default_behavior` | bulbs |
| `smartlife.iot.lightStrip` | Unconfirmed: `get_light_state`, `set_light_state`, `set_lighting_effect`, `get_light_details` | light strips (instead of the module above) |
| `smartlife.iot.common.emeter` | `get_realtime` (Unconfirmed members, power in mW expected) | bulbs that report their power (KL130 and others) |
| `smartlife.iot.common.schedule`, `smartlife.iot.common.cloud` | Unconfirmed: `get_rules`, `get_info` | all |

Unlike the smart dialect, the IOT lightingservice takes a transition per
request (`transition_period`, milliseconds; Unconfirmed bounds).

### Effects of IOT light strips

IOT light strips (KL400L5, KL400L10, KL420L5, KL430) play built-in effects
and accept custom effects sent as a whole object. Unconfirmed: custom
effect objects carry `custom: 1`, an `id` chosen by the client,
`name: "Custom"`, `enable: 1`, `expansion_strategy: 1`, `brightness`,
`segments` and one of two types:

| Type | Members | Ranges (Unconfirmed as device limits) |
|---|---|---|
| `sequence` | `sequence` (array of `[hue, saturation, value]`), `duration`, `transition`, `repeat_times`, `spread`, `direction` | 1 to 16 colours; hue 0 to 360, saturation and value 0 to 100; `segments` 0 to 80 each, 1 to 80 items; `brightness` 0 to 100; `duration` 0 to 5000 ms; `transition` 0 to 6000 ms; `repeat_times` 0 to 10 (0 forever); `spread` 1 to 16; `direction` 1 to 4 |
| `random` | `init_states` (array holding one `[hue, saturation, value]`), `backgrounds` (1 to 16 colours), `fadeoff`, `hue_range`, `saturation_range`, `brightness_range`, `transition_range` (pairs `[min, max]`), `random_seed` | `fadeoff` 0 to 3000 ms; `transition_range` within 0 to 6000 ms; `random_seed` 1 to 600; `transition` 0 when `transition_range` is given; `brightness` within `brightness_range` |

IOT bulbs offer no effects (Unconfirmed for every model; `LEF` would tell).

### IOT capabilities to Home Assistant

| Flag | Colour mode |
|---|---|
| none of the three | `onoff` |
| `is_dimmable` | `brightness` |
| `is_variable_color_temp` | `color_temp` (range per model, Unconfirmed; it is expected in `get_light_details`) |
| `is_color` | `hs` |

Status in the integration: Not implemented (no IOT dialect in the client).

## Refresh plan and cost

Unconfirmed: lights push nothing, so changes made with a wall switch (power
cut), in the vendor app or by a schedule are seen at the next read.

| Data | Requests | Interval |
|---|---|---|
| On/off, level, colour, effect state, overheat, Wi-Fi signal | `get_device_info` (smart) or `get_sysinfo` (IOT) | 30 s |
| Strip effect details | `get_lighting_effect` | only when `get_device_info.lighting_effect` changes (it mirrors the same object) |
| Dynamic effects of bulbs | `get_dynamic_light_effect_rules` | at setup and every 15 min (scene names change rarely) |
| Presets | `get_preset_rules` (paged) | at setup and every 15 min |
| Gentle on/off, automatic white | `get_on_off_gradually_info`, `get_auto_light_info` | 5 min and after a write |
| Segments | `get_device_segment`, `get_segment_effect_rule` | at setup; segment effect state comes with `get_device_info` |
| Schedules, countdown, next event | as plugs | 5 min |
| Usage | `get_device_usage` | 15 min |
| Firmware, cloud | as plugs | 6 h, 15 min |

A light that is switched off at the wall has no power and cannot answer: the
entity becomes unavailable, which is the expected state of a powered-off bulb
rather than an error to report loudly.

## Quirks and firmware differences

- **`color_temp` 0** means colour mode; a white state always has a
  temperature inside `color_temp_range`.
- **Fixed ranges.** L510 reports `[2700, 2700]` and L900/L920 `[9000, 9000]`:
  neither offers a colour temperature setting.
- **Base model.** `get_device_info.model` is `L530` for L530B and L530E,
  `L900` for L900-5 and L900-10; the variant is only in the discovery answer.
- **Incomplete preset pages.** L900 (every firmware seen), L920-5 US and
  L930-5 US answer 4 of the 7 preset states in the first page.
- **Methods that succeed without result.** Most bulbs and strips answer
  `get_inherit_info` with `error_code` 0 and no `result` (L430C, L430P and
  L530EA answer `inherit_status`), and `get_next_event` with an empty object
  `{}` when nothing is planned.
- **`on_off_gradually` versions** change the shape of the answer: a single
  `enable` (version 1) or `on_state` and `off_state` (versions 3 and 4).
- **`preset` versions**: a brightness array (L510), seven states without
  paging (version 1), seven states with paging (version 3).
- **Absurd statistics.** Some firmware report impossible `time_usage` and
  `saved_power` values.
- **Effects stored as objects.** A strip effect is only startable from its
  whole object; the identifier alone is not enough (Unconfirmed: whether
  `set_lighting_effect` with an `id` of a built-in effect is accepted).
- **Light switched off at the wall** cannot answer; Unconfirmed: at power
  return it applies `default_states`.
- **IOT answer size.** Unconfirmed: IOT lights cut or drop answers above
  about 4 KiB.

## What the integration does today

Every light of this document is refused, as described for plugs in
[plugs-and-switches.md](plugs-and-switches.md#what-the-integration-does-today):

| Light | Where it is refused | Error |
|---|---|---|
| Tapo light announcing `AES`, `KLAP` or `TPAP` | `config_flow.py`, `_async_identify`, calling `device_kind` of `client/device.py`, which accepts only a family ending in `HUB` or containing `CHIME` in `TapoKasaDialect.SMART`; `client/probe.py` accepts the three schemes outside the camera families, and refuses there a TPAP offer it cannot take (`dac` 1, for instance) | `unsupported_device` before any account is asked |
| Tapo light that does not answer discovery | `client/probe.py`, `_async_probe_http` accepts it as a device of the smart dialect from the first of its TPAP, KLAP or AES requests it answers; `async_connect` then reads `get_device_info` and `device_kind` refuses `SMART.TAPOBULB` | `unsupported_device` after one login |
| Kasa IOT light | `client/probe.py`, `_async_discover`: it never answers the TDP probe; its answer to the legacy datagram on UDP 9999 (Unconfirmed) raises `TapoKasaUnsupportedError(scheme="xor")` at discovery. Only when that answer does not reach Home Assistant (a routed network) are the HTTP requests tried; nothing reachable then gives `cannot_connect`, an answer that is not recognised `unsupported_device` (Unconfirmed: whether it listens on HTTP 80 or 443) | `unsupported_device` before any account is asked |

The `light` platform of the integration (`light.py`) drives the lamps of
cameras and doorbells only; `TapoKasaDeviceKind` in `client/models.py` has no
light kind (a sub-GHz child of an unknown category becomes an accessory, never
a light), and the DHCP matchers of `manifest.json` do not target the host
names of lights (Unconfirmed: the host names they announce).

## Home Assistant entities an implementation would expose

Device registry: one device per light, identified by its MAC address and
`device_id`; unique ids derived from the config entry and a key.

### Light entity

| Item | Smart dialect | IOT dialect |
|---|---|---|
| Name | main entity (`_attr_name = None`) | same |
| On/off | `device_on`; write `set_device_info {device_on}` | `light_state.on_off`; Unconfirmed `transition_light_state` |
| Brightness | `brightness` 1 to 100 ↔ 1 to 255 | same |
| Colour modes | from the components and `color_temp_range` (see [Hue, saturation and colour modes](#hue-saturation-and-colour-modes)) | from the flags |
| Colour temperature | kelvin, bounds from `color_temp_range`; requested values clamped | Unconfirmed range |
| Current colour mode | `color_temp` > 0 → `color_temp`, else `hs`; `brightness` while an effect runs | `light_state.color_temp` |
| Transition | not per request; the gentle on/off duration applies (feature flag left out) | `transition_period` per request (feature `TRANSITION`) |
| Effects | bulbs with `light_effect`: scene names of `L1` and `L2`; strips: the effect in `lighting_effect` and those embedded in presets; feature `EFFECT` | IOT strips: built-in effects of the device (Unconfirmed list) |
| Effect off | stop the running effect | same |

### Other entities

| Platform | Translation key | Source | Write | Notes |
|---|---|---|---|---|
| select | `light_preset` | `get_preset_rules` | `set_device_info` with the preset's members (a scene preset starts its effect) | options `preset_1` to `preset_7` (translated), plus `none` when the light matches no preset |
| select | `power_on_behavior` | `default_states` | `set_device_info` | `last_states`, `always_on`; `custom` when a custom state is stored |
| switch | `gentle_on_off` | `on_off_gradually` version 1 `enable` | Unconfirmed | config |
| number | `gentle_on_duration`, `gentle_off_duration` | versions 3 and 4 | Unconfirmed | seconds, 1 to `max_duration`; config |
| switch | `smooth_changes` | version 4 `change_state.enable` | Unconfirmed | config |
| switch | `auto_white` | `get_auto_light_info.enable` or `auto_biorhythm_light_enable` | Unconfirmed | config |
| binary_sensor | `music_sync` | `music_rhythm_enable` | none | diagnostic |
| binary_sensor | `overheated` | `overheated` | none | problem, diagnostic |
| sensor | `segments` | `get_device_segment.segment` | none | diagnostic, disabled |
| sensor | `signal_strength`, `signal_level`, `ssid` | as plugs | none | diagnostic |
| sensor | `power` | IOT `get_realtime` | none | W; IOT bulbs that report it |
| binary_sensor | `cloud_connection` | `get_connect_cloud_state` | none | diagnostic |
| update | firmware | `get_latest_fw`, `get_fw_download_state` | Unconfirmed `fw_download` | |
| button | restart | | `device_reboot {delay: 1}` (Unconfirmed on lights) | config |

Not exposed: schedules, countdown and away mode (edited in the vendor app),
dynamic scene editing, segment colours, Matter and HomeKit codes (secrets),
usage statistics of uncertain meaning.

`PARALLEL_UPDATES`: 0 for read-only platforms, 1 for the light and the other
writing platforms.

## Implementation checklist

1. The transport, identification and kind work listed in
   [plugs-and-switches.md](plugs-and-switches.md#implementation-checklist),
   with a light kind (bulb, light strip) chosen from `brightness` and
   `light_strip`.
2. Catalogue queries gated by component: `get_device_info`,
   `get_preset_rules`, `get_on_off_gradually_info`, `get_auto_light_info`,
   `get_dynamic_light_effect_rules`, `get_lighting_effect`,
   `get_device_segment`, `get_segment_effect_rule`.
3. The light platform extended with descriptions for bulbs and strips:
   colour modes from components, kelvin bounds from `color_temp_range`,
   effects from the effect reads.
4. Settings entities above, with translations and icons.
5. Captures to settle the Unconfirmed writes before exposing a setting as
   writable: until then it can be exposed read-only.
6. The IOT dialect with the 4096-byte budget and the per-request transition,
   in a later phase.

## Unconfirmed points

Each point says what would confirm it.

- Models L520, L610, L531, LB120 and LB230: no answer observed; a discovery
  answer and a component list (or `get_sysinfo`) of each.
- Lights moving to TPAP on firmware 1.4.x (L510 hardware 3, L610, L630):
  discovery answers on those firmware.
- Whether `brightness` alone turns a light on; the answer to `brightness` 0.
- Whether `color_temp: 0` is needed to switch to colour, whether values
  outside `color_temp_range` are clamped or refused.
- Meaning of the `[9000, 9000]` range of L900 and L920 and of their
  `color_temp` values 0 and 9000; whether the L930 has a dedicated white
  channel.
- The lowest `brightness` a write accepts; `hue` values above 354; whether
  `hue` and `saturation` are kept while white is shown; whether a light
  switched on restores its last colour and level; whether a light applies
  `default_states` at power return: reads and writes in those states.
- A per-request `transition` member in the smart dialect.
- Whether writing a white or colour state stops a running effect.
- Write methods: `set_on_off_gradually_info`, preset editing,
  `set_dynamic_light_effect_rule_enable`, `set_lighting_effect`,
  `set_segment_effect_rule`, `set_auto_light_info`, music sync,
  `default_states` partial writes, `device_reboot` and `fw_download` on lights:
  one captured exchange of the vendor app for each.
- Order of the four integers of `color_status_list`.
- Pairing of `TapoStrip_1MClvV18i15Jq3bvJVf0eP`,
  `TapoStrip_639hjRuGECd1gsSbFAINNn` and `TapoStrip_7CC5y4lsL8pETYvmz7UOpQ`
  with `Aurora`, `Rainbow` and `Warm Aurora`; the full effect catalogue of the
  strips: one `get_lighting_effect` read after choosing each effect.
- Unit of `duration` in strip effects, mapping of `direction` and
  `expansion_strategy`, meaning of `segment_length`, `run_time` and
  `trans_sequence`, of the effect types `sequence` and `pulse`, of the scene
  modes `bln` and `direct`, and of `transition_period` 1800000 in schedule
  states.
- Whether a built-in effect can be started by `id` alone.
- Whether the device answers the remaining presets after an incomplete page.
- Per-segment colour control on L920 and L930; the number of zones and the
  physical form of the L430C and L430P.
- What `light_track` follows and the other automatic white modes; the effect of
  `auto` in schedule states.
- Whether any light listens to music by itself; the music sync modes other
  than `single_lamp`.
- Whether `power_usage` of lights is estimated.
- Whether lights push any change to the client.
- Whether L530 EU 1.0.6, L630 1.1.2, L900-5 EU 1.0.17 and L920-5 EU 1.0.7
  refuse `get_latest_fw`: one request to each.
- Meaning of `bulb_quick_control`; `on_time` on some light firmware.
- IOT lights: the members of `light_state`, `preferred_state` and
  `lighting_effect_state`, the commands of the lightingservice and
  lightStrip modules, the emeter members, the colour temperature range of
  each model, the bounds of custom effects, effect support on bulbs
  (`LEF`), the meaning of `ctrl_protocols`, `dev_state`, `disco_ver`,
  `heapsize` and `is_factory`, the members of `get_sysinfo` other than the
  three capability flags and `length`, the members of a custom effect object
  and the `random` effect type, the answer-size limit: one capture of each
  answer on a real device.
- Whether IOT lights answer on HTTP 80 or HTTPS 443 (matters only when the
  legacy datagram does not reach Home Assistant), and the DHCP host names of
  all lights.

## Related documents

- [plugs-and-switches.md](plugs-and-switches.md): identification, transports
  and common requests shared with lights; dimmers, the KS240 light output and
  the P306 lamp output.
- [README.md](README.md) and [catalogue.json](catalogue.json): every model
  and its status.
- [cameras/image-and-light.md](cameras/image-and-light.md): lamps of cameras.
- [../protocols/discovery.md](../protocols/discovery.md),
  [../protocols/transports.md](../protocols/transports.md),
  [../protocols/tpap.md](../protocols/tpap.md),
  [../protocols/requests.md](../protocols/requests.md).
- [../reference/smart-components.md](../reference/smart-components.md).
- [../integration/architecture.md](../integration/architecture.md).
