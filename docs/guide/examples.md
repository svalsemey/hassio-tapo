# Examples

This page gives complete automations that use the entities and actions of
the integration, each with its YAML configuration.

## Entity IDs used

The examples use the entity IDs created for a doorbell named *Front door*, a
pan and tilt camera named *Living room camera*, a camera named *Driveway
camera*, a hub named *Hallway hub*, an S200D remote dimmer named *Lounge
dial*, a T300 water leak sensor named *Laundry leak* and a KE100 radiator
valve named *Office radiator* in the Tapo app, a light named *Lounge*, and a
phone registered with the Home Assistant Companion app as *My phone*;
replace them with your own, listed in **Settings → Devices & services →
Entities**.

Each example is a complete automation: create a new automation, open the ⋮
menu, select *Edit in YAML* and paste it.

Three more examples are in the README:
[Notify when someone rings the doorbell](../../README.md#notify-when-someone-rings-the-doorbell),
[Warn of a water leak](../../README.md#warn-of-a-water-leak) and
[Mask the indoor camera while someone is home](../../README.md#mask-the-indoor-camera-while-someone-is-home).
The entities and actions the examples use are described in
[Entities](entities.md).

## Control a light with a remote dimmer

Toggle the lounge light with a press of the dial, set it to full brightness
with a double press, and dim it up or down by turning the dial, by 10 % for
each step of 30 degrees.

- **Trigger**: *Lounge dial* receives an event
- **Action**: depending on the event type, toggle *Lounge*, set it to full
  brightness, or change its brightness by the angle of the turn

Double presses are reported only while *Double press detection* is on for
the button in the Tapo app (see [Events](entities.md#events)).

<details>
<summary>Example YAML configuration</summary>

```yaml
alias: "Control a light with a remote dimmer"
mode: queued
triggers:
  - trigger: state
    entity_id: event.lounge_dial
    not_from: unavailable
    not_to: unavailable
conditions:
  - condition: template
    value_template: "{{ trigger.from_state is not none }}"
actions:
  - variables:
      event_type: "{{ trigger.to_state.attributes.event_type }}"
      step: "{{ [(trigger.to_state.attributes.degrees | default(0)) // 3, 100] | min }}"
  - choose:
      - conditions: "{{ event_type == 'single_press' }}"
        sequence:
          - action: light.toggle
            target:
              entity_id: light.lounge
      - conditions: "{{ event_type == 'double_press' }}"
        sequence:
          - action: light.turn_on
            target:
              entity_id: light.lounge
            data:
              brightness_pct: 100
      - conditions: "{{ event_type in ['rotate_clockwise', 'rotate_counterclockwise'] }}"
        sequence:
          - action: light.turn_on
            target:
              entity_id: light.lounge
            data:
              brightness_step_pct: "{{ step if event_type == 'rotate_clockwise' else -step }}"
```

</details>

## Heat the office on working days

Heat the office to 20 °C on working days during working hours, and keep it
at 16 °C otherwise. Turn the schedule of the valve off in the Tapo app, or it
changes the target too.

- **Triggers**: at 07:30 and at 18:30
- **Condition**: it is a working day
- **Action**: Climate: Set target temperature of *Office radiator*, in heat
  mode, to 20 °C in the morning and 16 °C in the evening

<details>
<summary>Example YAML configuration</summary>

```yaml
alias: "Heat the office on working days"
triggers:
  - trigger: time
    at: "07:30:00"
    id: "comfort"
  - trigger: time
    at: "18:30:00"
    id: "eco"
conditions:
  - condition: time
    weekday: [mon, tue, wed, thu, fri]
actions:
  - action: climate.set_temperature
    target:
      entity_id: climate.office_radiator
    data:
      hvac_mode: heat
      temperature: "{{ 20 if trigger.id == 'comfort' else 16 }}"
```

</details>

## Record a clip when a person is detected

Record 30 seconds of the driveway each time a person is detected. This needs
the camera account (see [Adding a device](configuration.md#adding-a-device)).

- **Trigger**: *Driveway camera Person* turns on
- **Action**: Camera: Record on *Driveway camera*, into a file named after
  the time

The folder must be one Home Assistant may write to: a media folder, or a
folder listed under `allowlist_external_dirs`.

<details>
<summary>Example YAML configuration</summary>

```yaml
alias: "Record a clip when a person is detected"
mode: single
triggers:
  - trigger: state
    entity_id: binary_sensor.driveway_camera_person
    to: "on"
actions:
  - action: camera.record
    target:
      entity_id: camera.driveway_camera
    data:
      filename: "/media/driveway/{{ now().strftime('%Y%m%d_%H%M%S') }}.mp4"
      duration: 30
```

</details>

## Record continuously while the house is empty

Record the whole day, every day, while everybody is away, and only on motion
once someone is back.

- **Triggers**: the *Home* zone changes to 0 persons, or from 0 persons
- **Action**: Tapo / Kasa: Set recording schedule on *Driveway camera*, one
  range covering the whole day, continuous or on motion depending on the
  trigger

The action is described under
[`tapo_kasa.set_record_plan`](entities.md#tapo_kasaset_record_plan).

<details>
<summary>Example YAML configuration</summary>

```yaml
alias: "Record continuously while the house is empty"
triggers:
  - trigger: state
    entity_id: zone.home
    to: "0"
    id: "continuous"
  - trigger: state
    entity_id: zone.home
    from: "0"
    id: "motion"
actions:
  - variables:
      whole_day:
        - start: "00:00"
          end: "00:00"
          mode: "{{ trigger.id }}"
  - action: tapo_kasa.set_record_plan
    target:
      entity_id: camera.driveway_camera
    data:
      enabled: true
      monday: "{{ whole_day }}"
      tuesday: "{{ whole_day }}"
      wednesday: "{{ whole_day }}"
      thursday: "{{ whole_day }}"
      friday: "{{ whole_day }}"
      saturday: "{{ whole_day }}"
      sunday: "{{ whole_day }}"
```

</details>

## Look at the gate when it opens

Turn a pan and tilt camera towards the gate when the gate opens. First point
the camera at the gate with its move buttons, then save the position once as
a preset named *Gate*, from **Developer tools → Actions**:

<details>
<summary>Example YAML configuration of the action</summary>

```yaml
action: tapo_kasa.save_preset
target:
  entity_id: camera.living_room_camera
data:
  name: "Gate"
```

</details>

- **Trigger**: a door sensor of the gate, here *Gate*, turns on
- **Action**: Select: Select option *Gate* on *Living room camera Preset*

<details>
<summary>Example YAML configuration</summary>

```yaml
alias: "Look at the gate when it opens"
triggers:
  - trigger: state
    entity_id: binary_sensor.gate
    to: "on"
actions:
  - action: select.select_option
    target:
      entity_id: select.living_room_camera_preset
    data:
      option: "Gate"
```

</details>

## Greet visitors through the camera speaker

Announce through the speaker of the driveway camera that the area is under
surveillance when a person is detected at night. Any text-to-speech entity
works; replace `tts.google_translate_en_com` with yours.

- **Trigger**: *Driveway camera Person* turns on
- **Condition**: the sun is below the horizon
- **Action**: Text-to-speech: Speak on *Driveway camera Speaker*

<details>
<summary>Example YAML configuration</summary>

```yaml
alias: "Greet visitors through the camera speaker"
mode: single
triggers:
  - trigger: state
    entity_id: binary_sensor.driveway_camera_person
    to: "on"
conditions:
  - condition: state
    entity_id: sun.sun
    state: "below_horizon"
actions:
  - action: tts.speak
    target:
      entity_id: tts.google_translate_en_com
    data:
      media_player_entity_id: media_player.driveway_camera_speaker
      message: "Hello, this area is under video surveillance."
```

</details>
