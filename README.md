[![Marketplace Custom](https://img.shields.io/badge/Marketplace-Custom-orange?style=flat&logo=homeassistant&logoSize=auto)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=svalsemey&repository=hassio-tapo-kasa&category=integration)
[![Validate](https://github.com/svalsemey/hassio-tapo-kasa/actions/workflows/validate.yml/badge.svg)](https://github.com/svalsemey/hassio-tapo-kasa/actions/workflows/validate.yml)
[![Total Downloads](https://img.shields.io/github/downloads/svalsemey/hassio-tapo-kasa/total.svg)](https://github.com/svalsemey/hassio-tapo-kasa/releases)
[![Latest Release Downloads](https://img.shields.io/github/downloads/svalsemey/hassio-tapo-kasa/latest/total.svg)](https://github.com/svalsemey/hassio-tapo-kasa/releases/latest)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-orange?logo=buy-me-a-coffee)](https://www.buymeacoffee.com/sebastien_valsemey)

# Tapo / Kasa for Home Assistant

Integration for TP-Link Tapo cameras, doorbells, camera hubs with the cameras paired with them, and chimes.
It talks to the devices on the local network only, through its own asynchronous client: video streams, stills, detections pushed over ONVIF, doorbell rings, recordings of the memory card, the speaker, the pan and tilt motor, and the settings of the Tapo app, without going through the TP-Link cloud.

> Community project — not affiliated with or endorsed by TP-Link.

## Use cases

Tapo cameras and doorbells watch the home and its surroundings, and the Tapo app keeps their settings. With this integration, Home Assistant can:

- Show the live view of every camera on the dashboards, next to the rest of the home, and record clips with the camera actions of Home Assistant.
- React to what the cameras detect: a person in the driveway, a vehicle, a pet, a package left at the door, a line crossed, or someone tampering with a camera.
- Send a notification with a picture when someone rings the doorbell, and greet or warn the visitor through the speaker of the camera.
- Mask the cameras indoors with privacy mode while the household is at home, and unmask them when everybody leaves.
- Point a pan and tilt camera at a preset when a door opens, and change the recording schedule of the memory card when the house is empty.
- Browse and play the recordings of the memory cards from the media browser.
- Keep the firmware of the devices up to date, follow the state of their memory card and Wi-Fi signal, and keep the clock of cameras that are kept off the internet in step.

Ready-to-use automations are given in [Examples](#examples).

## Features

- Native config flow: the device is identified from its address alone, before any credential is asked for, and only the account it logs in with is requested
- Automatic discovery through DHCP: new devices are offered for setup, and entries follow their device when its IP address changes
- One entry per device; a camera hub entry also covers the cameras paired with the hub, which appear and disappear with their pairing
- Optional camera account for the video streams and the detections, which can be added, changed or removed later without setting the device up again
- Reauthentication when the device refuses the stored credentials, and reconfiguration of the address and of the camera account
- Detections pushed by the device over ONVIF (motion, person, vehicle, pet, line crossing, intrusion, tamper, package), with a repair issue explaining why when they cannot be received
- Doorbell rings received as they are announced on the local network, and also learned from the last alarm of the doorbell
- High and standard definition streams of each lens, stills from the media service of the device for the cameras that serve no stream
- Recordings of the memory card in the media browser, converted to MP4 on demand and kept in a bounded cache
- Speaker of the cameras and doorbells as a media player: media, text-to-speech and announcements
- Pan and tilt moves, presets and patrols, alarm and siren, lamps, detection settings, recording schedule, firmware updates with progress
- Optional synchronisation of the device clock with Home Assistant, for devices kept off the internet
- Diagnostics download with credentials, addresses, identifiers, names and location masked
- Removal of the devices an entry no longer reports
- Translations in 27 languages
- iot_class: local_polling, with local push for the detections and the doorbell rings

## Supported devices

The integration drives the devices that speak the current local protocol of the Tapo cameras, and the Tapo chimes. The models below are examples of each family; any device of a family is expected to work the same way, each getting the entities of the settings it reports.

| Family | Examples | What it gets |
|---|---|---|
| Cameras on mains power, Wi-Fi or Ethernet | C100 (fixed), C225 (pan and tilt), C246D (dual lens) | With the camera account: high and standard definition streams of each lens, detections, clock synchronisation. Always: stills, speaker, settings, alarm, lamps, pan and tilt, recordings of the memory card, firmware updates |
| Wired doorbells | D225 | As a camera, plus the ring event, package detection and quick responses |
| Battery cameras and doorbells reached directly | | Stills, settings, alarm, firmware updates and, for a doorbell, the ring event. No stream and no detection: they sleep between their own detections |
| Camera hubs | H200 | The hub itself (siren, memory card, settings, firmware updates), and the battery cameras and doorbells paired with it, which get stills, speaker, settings, lamps, alarm, recordings of the memory card of the hub and firmware updates through the hub |
| Chimes | D100C | Ring on demand, ringtone, volume and duration of each paired doorbell, firmware version |

Kasa cameras of the current generation, which speak the same protocol as the Tapo cameras, are handled as cameras; none has been tried.

Not supported:

- Tapo plugs, bulbs, light strips, switches and smart hubs, and the sensors or buttons paired with a camera hub: use the TP-Link Smart Home integration of Home Assistant for them.
- The first generation of Kasa devices and the robot vacuums: the config flow reports them as not supported.

### Test status

The integration is a new implementation. Its test suite runs against synthetic answers shaped on a C100, a C225, a C246D, a D225, an H200 with a C420 paired, and a D100C. The following behaviours have not been confirmed on real hardware yet:

- Whether every model (C100, C225, C246D, D225) accepts its clock being set over ONVIF with the camera account, and refuses a wrong account as such.
- Whether a hub lets two of its cameras use its media service (stills, speaker, recordings) at the same time.
- The timing of the ring announcements (how often a press is repeated, merged here over 2 seconds), and whether a hub announces the rings of its doorbells from its own address.
- Whether the rings are reported in the last alarm of a doorbell under the type `ring` or `doorbell`.
- The shape of the package detection settings, and whether an intrusion detection setting can be read.
- Whether the cameras paired with a hub offer their detections over ONVIF; they are given no detection sensor.
- How often the socket that receives the rings is lost in practice: it is only opened again when an entry is reloaded.
- Whether a clock set in UTC shows the right local time during daylight saving time: the former integration added one hour by default in summer.

Reports from owners of these devices are welcome, with the diagnostics attached (see [Troubleshooting](#troubleshooting)).

## Requirements

- Home Assistant 2026.11.0 or later
- The device on the same local network as Home Assistant, reachable on the ports below
- For cameras, doorbells and hubs: **Third-party compatibility** enabled in the Tapo app, under **Me → Third-Party Services → Third-Party Compatibility** (**Me → Tapo Lab** on older app versions)
- The password of the TP-Link account the device is registered to (for a chime, its e-mail address too)
- Optional, for the video streams, the detections and the clock synchronisation of a camera or doorbell on mains power: a **camera account**, created in the Tapo app in the settings of the device under **Advanced settings → Camera account**. It is separate from the TP-Link account.
- FFmpeg, for the speaker and the recordings: included in Home Assistant OS and in the container image, to be installed on a Home Assistant Core installation
- defusedxml >=0.7.1 (installed automatically by Home Assistant)

Ports used on the local network (never open them to the internet):

| Port | Direction | Used for | Devices |
|---|---|---|---|
| UDP 20002, 20004 | Home Assistant → device | Identification of the device, without credentials | All |
| TCP 443 | Home Assistant → device | Control (HTTPS) | Cameras, doorbells, hubs |
| TCP 80 or 4433 | Home Assistant → device | Control | Chimes |
| TCP 8800 | Home Assistant → device | Stills, recordings, speaker | Cameras, doorbells, hubs |
| TCP 554 | Home Assistant → device | Video streams (RTSP), with the camera account | Cameras and doorbells on mains power |
| TCP 2020 | Home Assistant → device | Detections and clock (ONVIF), with the camera account | Cameras and doorbells on mains power |
| UDP 20005 | device → Home Assistant | Doorbell rings | Doorbells, hubs with doorbells |

## Installation

### Marketplace

The integration is not in the default catalogue of the Marketplace yet. Open it in the Marketplace directly:

[![Open your Home Assistant instance and open the repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=svalsemey&repository=hassio-tapo-kasa&category=integration)

or add the repository by hand:

1. Go to **Settings → Marketplace** and select **Add from link**.
2. Enter the repository URL `https://github.com/svalsemey/hassio-tapo-kasa` and select the type **Integration**.
3. Install **Tapo / Kasa** and restart Home Assistant.

### Manual

1. Copy the `custom_components/tapo_kasa` directory into the `custom_components` folder of your Home Assistant configuration.
2. Restart Home Assistant.

No YAML configuration is required; everything is handled through the config flow.

### Coming from Tapo: Cameras Control

This integration has its own domain, `tapo_kasa`: the entries, entities and automations of the former integration (`tapo_control`) are not migrated. Remove the entry of a device from the former integration before adding the device here: a device accepts only a few sessions at a time, and two programs listening for the doorbell rings on the same port each lose part of them.

## Configuration

Add each device from **Settings → Devices & services → Add integration → Tapo / Kasa**, or with this link:

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tapo_kasa)

A camera paired with a hub is not added on its own: it comes with the entry of its hub. To add several devices, add the integration once per device.

Step overview:

1. **Add a TP-Link device**
   - **Host**: IP address or hostname of the device on your network.
   - **Port**: leave empty to let the integration find it. Only needed for a device reached through a forwarded port.
   - The device is then identified, without any credential, while a progress screen is shown: the integration learns how it logs in and, on the local network, its MAC address, which identifies the entry. A device that already has an entry stops the flow, and its entry takes the new address.
2. **TP-Link account**, for a camera, a doorbell or a hub
   - **Password**: password of the TP-Link account the device is registered to, the one you sign in to the Tapo app with. The device is controlled locally as its administrator; the password is only sent to the device, never to the cloud.
3. **TP-Link account**, for a chime
   - **Email**: e-mail address of the TP-Link account, written exactly as in the Tapo app.
   - **Password**: password of the TP-Link account.
4. **Camera account**, for a camera or a doorbell on mains power only
   - **Username** and **Password** of the camera account created in the Tapo app. They are checked by opening the standard definition stream of the device.
   - Leave both fields empty to set the device up without streams and detections; the account can be added later.

Each submitted form logs in to the device exactly once: devices suspend logins for a while after a few refused attempts (see [Troubleshooting](#troubleshooting)). Errors are shown on the form so the input can be corrected.

Automatic discovery:

- Home Assistant's DHCP discovery recognises the host names the Tapo cameras, doorbells, hubs and chimes announce (their model followed by the end of their MAC address). A device that is not configured yet is identified and shown under *Discovered* in **Settings → Devices & services**; confirming it continues with the account it logs in with. It can also be ignored.
- When a configured device shows up at a new IP address, its entry takes the new address and is reloaded; no reconfiguration is needed.

Options (**Settings → Devices & services → Tapo / Kasa → ⚙ Configure**), offered only to the entries that have a camera account:

- **Stream transport**: how the video streams are carried from the device: TCP (default), UDP, UDP multicast or HTTP. TCP works on every network: change it only when the streams do not play.
- **Synchronize the clock** (off by default): sets the clock of the device to the time of Home Assistant when the entry is set up, then every hour, for a device that is kept off the internet and cannot reach a time server. The clock is set through ONVIF, which is why this option needs the camera account; the time zone and daylight saving setting of the device are left unchanged.

The entry is reloaded when the options change.

Afterwards:

- **Reauthenticate**: offered automatically when the device refuses the stored credentials. Enter the current password of the TP-Link account (and its e-mail address for a chime).
- **Reconfigure** (**⋮ → Reconfigure** on the entry): choose what to change.
  - **Address of the device**: a new host and port. The device is identified again and logged in to with the stored credentials, and must be the device of this entry.
  - **Camera account**: change, add or remove the camera account. The password is never shown again and must be entered each time; both fields left empty remove the account, and the device then has no streams and no detections. This choice is offered for cameras and doorbells on mains power only.
- **Download diagnostics**: see [Troubleshooting](#troubleshooting).
- **Delete device**: available on the page of a device the entry no longer reports, such as a camera unpaired from its hub.

## Entities

Entities are created for the settings and readings each device reports: a device gets only the ones it supports, and a camera paired with a hub that sleeps through the setup gets its entities when it wakes up. Settings are configuration entities, and technical readings are diagnostic entities. Entities marked *No* in the *Enabled* column are disabled by default and can be enabled from the entity settings.

After every change made from Home Assistant, the device is read again: an entity shows what the device reports, not what was asked.

### Binary sensors

All of them need the camera account, and exist for the cameras and doorbells on mains power that report the detection. They follow the ONVIF events the device pushes and are unavailable while the subscription to these events does not work. The ONVIF subscription is held only while at least one detection sensor of the device is enabled: disable them all to stop it.

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Motion | Cameras, doorbells | Yes | |
| Person | Cameras, doorbells with person detection | Yes | |
| Vehicle | Cameras, doorbells with vehicle detection | Yes | |
| Pet | Cameras, doorbells with pet detection | Yes | |
| Line crossing | Cameras, doorbells with line crossing detection | No | Turns off 30 seconds after the last crossing, unless the device reports the end first |
| Intrusion | Cameras with intrusion detection | No | Occupancy |
| Tamper | Cameras, doorbells with tamper detection | No | |
| Package delivery | Doorbells with package detection | Yes | Turns off 30 seconds after the last detection, unless the device reports the end first |
| Package pickup | Doorbells with package detection | No | Same as above |

### Buttons

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Restart | Every device reached directly | Yes | |
| Format SD card | Devices reached directly with a memory card | No | Unavailable while no card is inserted. Also deletes the recordings Home Assistant converted and cached for the entry |
| Pan left, Pan right, Tilt up, Tilt down | Pan and tilt cameras | Yes | Moves by the *Move step*; unavailable while privacy mode is on |
| PTZ calibrate | Pan and tilt cameras | No | Unavailable while privacy mode is on |
| Play chime | Chimes | Yes | Plays the *Ring tone* at the *Ring volume* for the *Ring duration*; without them, the setting of the first paired doorbell |
| Synchronize clock | Cameras and doorbells on mains power, with the camera account | No | Sets the clock once through ONVIF, whatever the *Synchronize the clock* option says |

### Cameras

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| *(device name)* | Cameras, doorbells, hub cameras | Yes | High definition stream with the camera account on a device on mains power reached directly; stills from the media service otherwise |
| SD stream | Cameras and doorbells on mains power, with the camera account | No | Standard definition stream |
| Second lens | Dual-lens cameras, with the camera account | Yes | High definition stream of the second lens |
| Second lens SD stream | Dual-lens cameras, with the camera account | No | |

Turning a camera off switches privacy mode on, which masks the lens, and turning it on switches privacy mode off. Enabling or disabling motion detection on a camera writes the motion detection setting of the device. The streams are played by the stream integration of Home Assistant, which also offers them to a WebRTC provider such as go2rtc when one is set up. A battery device is asked for a still no more often than it is read, since each still wakes it up.

### Events

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Doorbell | Doorbells, reached directly or paired with a hub | Yes | Event type `ring` |

### Lights

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Spotlight | Cameras and doorbells with a white lamp | Yes | Lit on demand; goes out by itself once its lighting time is over |
| Forced spotlight | Cameras and doorbells with a white lamp | Yes | Image setting that keeps the white lamp lit |
| Floodlight | Floodlight cameras | Yes | With brightness |
| Night light | Baby monitors | Yes | With brightness |

### Media players

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Speaker | Cameras, doorbells, hub cameras with a speaker | Yes | Plays media, text-to-speech messages and announcements; its volume is the speaker volume of the device |
| Music player | Baby monitors with built-in music | Yes | Play, pause, next and previous track, track selection, repeat and volume |

The speaker converts the audio with FFmpeg and plays one media at a time: a new media replaces the current one. It accepts media source items and addresses served over HTTP or HTTPS.

### Numbers

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Speaker volume | Cameras, doorbells, hub cameras | Yes | 0–100 |
| Microphone volume | Cameras, doorbells, hub cameras | Yes | 0–100 |
| Motion detection digital sensitivity | Cameras, doorbells, hub cameras | Yes | 1–100 |
| Spotlight intensity | Cameras and doorbells with a white lamp | Yes | |
| Siren volume | Cameras, doorbells, hub cameras and hubs that report it | Yes | 1–10 |
| Siren duration | Cameras, doorbells, hub cameras and hubs that report it | Yes | Seconds |
| Move step | Pan and tilt cameras | Yes | 5–120; kept by Home Assistant for the move buttons, nothing is sent to the device |
| Doorbell *N* volume | Chimes, one per paired doorbell | Yes | 1–15 |
| Doorbell *N* duration | Chimes, one per paired doorbell | Yes | 0 or 5–30 seconds |
| Ring volume | Chimes | Yes | 1–15; kept by Home Assistant for *Play chime* |
| Ring duration | Chimes | Yes | 0–30 seconds; kept by Home Assistant for *Play chime* |

*N* is the position of the doorbell in the list of doorbells paired with the chime, starting at 1.

### Selects

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Day/night mode | Cameras, doorbells | Yes | Auto, day, night |
| Night vision | Cameras and doorbells that list night vision modes | Yes | The modes the device offers among infrared, full colour, smart, doorbell and scheduled |
| Light frequency | Cameras, doorbells, hub cameras | No | Auto, 50 Hz, 60 Hz |
| Alarm mode | Cameras, doorbells, hub cameras | Yes | Off, sound, light, sound and light |
| Alarm sound | Cameras, doorbells, hub cameras | Yes | Siren, tone |
| Siren sound | Hubs | Yes | Sounds named by the hub |
| Motion, Person, Vehicle, Pet detection sensitivity | Devices with the detection | Yes | Low, medium, high |
| Baby cry, Dog bark, Cat meow, Glass break detection sensitivity | Devices with the detection | Yes | Low, medium, high |
| Tamper detection sensitivity | Devices with tamper detection | No | Low, medium, high |
| Preset | Pan and tilt cameras | Yes | Moves to the preset picked; shows no current option. Presets that share a name are each followed by their identifier. Unavailable while privacy mode is on or without presets |
| Patrol | Pan and tilt cameras | Yes | Starts a horizontal or vertical patrol, or stops it; shows no current option |
| Spotlight duration | Cameras and doorbells with a white lamp | Yes | 5, 10, 15 or 30 minutes |
| Quick response | Doorbells | Yes | Plays the message picked; shows no current option |
| Lens linkage | Dual-lens cameras | Yes | Off, continuous, fixed view |
| Automatic reboot time | Devices with an automatic reboot | No | |
| Time zone | Cameras, doorbells, hubs, hub cameras | No | |
| Doorbell *N* ringtone | Chimes, one per paired doorbell | Yes | |
| Ring tone | Chimes | Yes | Kept by Home Assistant for *Play chime*, nothing is sent to the device |

### Sensors

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Battery | Battery devices | Yes | |
| Signal strength | Cameras, doorbells, hub cameras, chimes | No | dBm |
| Signal level | Cameras and doorbells reached directly, chimes | Yes | Bars |
| Link type | Cameras, doorbells, hubs reached directly | Yes | Wi-Fi, Ethernet |
| SSID | Cameras and doorbells reached directly, chimes | No | Name of the Wi-Fi network |
| SD card status | Devices with a memory card | Yes | Normal, no card |
| SD card total space, SD card free space | Devices with a memory card | No | |
| SD card usage | Devices with a memory card | Yes | % |
| Oldest recording | Devices with a memory card | No | Start of the oldest recording kept |
| Last automatic reboot | Devices with an automatic reboot | Yes | |
| Last alert | Cameras, doorbells, hub cameras | Yes | Time of the last detection, read at each refresh |

### Sirens

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Siren | Cameras, doorbells and hub cameras with an alarm, hubs | Yes | Its sound, volume and duration are the settings shown by the selects and numbers |

Some cameras do not report whether their alarm is sounding: their siren shows an assumed state.

### Switches

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Privacy mode | Cameras, doorbells, hub cameras | Yes | Masks the lens |
| Privacy zones | Cameras, doorbells | Yes | |
| LED | Every device | Yes | Status light |
| Notifications | Cameras, doorbells, hub cameras | Yes | Notifications of the Tapo app |
| Rich notifications | Cameras, doorbells, hub cameras | No | |
| Motion, Person, Vehicle, Pet detection | Devices with the detection | Yes | |
| Baby cry, Dog bark, Cat meow, Glass break detection | Devices with the detection | Yes | |
| Tamper detection, Line crossing detection | Devices with the detection | Yes | |
| Recording | Cameras, doorbells, hub cameras | Yes | Records to the memory card; the schedule is kept |
| Record audio | Cameras, doorbells, hub cameras that report it | Yes | |
| Microphone, Noise cancellation | Cameras, doorbells | Yes | |
| Image flip, Lens distortion correction, HDR | Devices with the setting | Yes | |
| Motion tracking, Track people, Track vehicles, Track pets | Pan and tilt cameras | Yes | |
| Linked tracking of people, vehicles, pets | Dual-lens cameras | Yes | |
| Preset patrol | Pan and tilt cameras | Yes | |
| Automatic updates | Devices reached directly | Yes | Lets the device install new firmware by itself |
| Automatic reboot | Devices with an automatic reboot | Yes | |
| Diagnose mode | Devices reached directly | No | |
| Alarm on motion detection | Cameras, doorbells | No | Whether motion detection sets off the alarm |
| Alarm on person detection | Cameras, doorbells | No | Whether person detection sets off the alarm |
| Alarm on *detection* | Cameras, doorbells | No | One per other detection that can set off the alarm, named after the word the camera lists it under |
| Doorbell *N* ring | Chimes, one per paired doorbell | Yes | Whether the chime rings for that doorbell |

### Updates

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Firmware | Every device | Yes | Installation with progress and release notes on cameras, doorbells, hubs and hub cameras; version and download progress only on chimes |

While the entity is enabled, it asks the device to check for new firmware with the TP-Link cloud once a day, the first time a few minutes after Home Assistant starts. An offer that is not newer than the installed firmware is not offered for installation. A battery device refuses to update on a low battery.

### Recordings

The recordings of the memory cards are available in **Media → Tapo / Kasa**: one folder per entry, then per camera for a hub, then one folder per day, newest first, with a picture for the detection recordings. Playing a recording downloads it from the device, converts it to MP4 with FFmpeg and keeps it in a cache: a recording played again starts at once. A recording that is still being written cannot be played yet.

## Actions

The actions target camera entities of the integration. Targeting several cameras of the same device, or a whole device or area, carries the action out once per device.

### `tapo_kasa.save_preset`

Saves the current position of the pan and tilt motor as a preset.

| Field | Required | Description |
|---|---|---|
| `name` | Yes | Name of the new preset. It cannot be made of digits only, which is how preset identifiers are written. |

### `tapo_kasa.delete_preset`

Deletes a preset of the pan and tilt motor.

| Field | Required | Description |
|---|---|---|
| `preset` | Yes | Identifier or name of the preset to delete. An identifier takes precedence; a name shared by several presets is refused, give the identifier instead: the identifiers of presets that share a name are shown in the options of the *Preset* select. |

### `tapo_kasa.set_record_plan`

Switches recording to the memory card on or off and sets the time ranges recorded on each day of the week.

| Field | Required | Description |
|---|---|---|
| `enabled` | Yes | Whether the camera records to its memory card. |
| `monday` … `sunday` | No | Time ranges recorded on that day, each with a `start`, an `end` and a `mode` (`continuous` or `motion`). |

- A day left out keeps its time ranges, as the camera reports them just before the write, so a change made in the Tapo app meanwhile is kept. Without any day, only the recording switch is written.
- An empty list records nothing on that day; the time outside the ranges is not recorded.
- Times are whole minutes in the local time of the camera, and an end at `00:00` stands for the end of the day. Each range must end after it starts; ranges of the same day may touch but not overlap.

The data is checked before anything is sent: an invalid name, an unknown or ambiguous preset, a camera without presets or recording schedule, or an invalid time range is reported as an error.

## Examples

The examples use the entity IDs created for a doorbell named *Front door*, a pan and tilt camera named *Living room camera* and a camera named *Driveway camera* in the Tapo app, and a phone registered with the Home Assistant Companion app as *My phone*; replace them with your own, listed in **Settings → Devices & services → Entities**.

Each example is a complete automation: create a new automation, open the ⋮ menu, select *Edit in YAML* and paste it.

### Notify when someone rings the doorbell

Get a notification with a picture of the door as soon as someone presses the doorbell button.

- **Trigger**: *Front door Doorbell* receives an event
- **Condition**: the event is a ring
- **Action**: Notifications: Send a notification via mobile_app_my_phone, with the picture of *Front door*

The picture is fetched by the Companion app through Home Assistant, with your authentication: it is never written to a public folder.

<details>
<summary>Example YAML configuration</summary>

```yaml
alias: "Notify when someone rings the doorbell"
triggers:
  - trigger: state
    entity_id: event.front_door_doorbell
    not_from: unavailable
    not_to: unavailable
conditions:
  - condition: template
    value_template: >-
      {{ trigger.from_state is not none
         and trigger.to_state.attributes.event_type == 'ring' }}
actions:
  - action: notify.mobile_app_my_phone
    data:
      title: "Front door"
      message: "Someone rang the doorbell."
      data:
        image: /api/camera_proxy/camera.front_door
```

</details>

### Record a clip when a person is detected

Record 30 seconds of the driveway each time a person is detected. This needs the camera account (see [Configuration](#configuration)).

- **Trigger**: *Driveway camera Person* turns on
- **Action**: Camera: Record on *Driveway camera*, into a file named after the time

The folder must be one Home Assistant may write to: a media folder, or a folder listed under `allowlist_external_dirs`.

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

### Mask the indoor camera while someone is home

Switch privacy mode on while at least one person of the household is at home, and off when everybody has left.

- **Trigger**: the number of persons in the *Home* zone changes
- **Action**: if someone is home, turn *Living room camera Privacy mode* on; otherwise, turn it off

<details>
<summary>Example YAML configuration</summary>

```yaml
alias: "Mask the indoor camera while someone is home"
triggers:
  - trigger: state
    entity_id: zone.home
actions:
  - if:
      - condition: numeric_state
        entity_id: zone.home
        above: 0
    then:
      - action: switch.turn_on
        target:
          entity_id: switch.living_room_camera_privacy_mode
    else:
      - action: switch.turn_off
        target:
          entity_id: switch.living_room_camera_privacy_mode
```

</details>

### Record continuously while the house is empty

Record the whole day, every day, while everybody is away, and only on motion once someone is back.

- **Triggers**: the *Home* zone changes to 0 persons, or from 0 persons
- **Action**: Tapo / Kasa: Set recording schedule on *Driveway camera*, one range covering the whole day, continuous or on motion depending on the trigger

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

### Look at the gate when it opens

Turn a pan and tilt camera towards the gate when the gate opens. First point the camera at the gate with its move buttons, then save the position once as a preset named *Gate*, from **Developer tools → Actions**:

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

### Greet visitors through the camera speaker

Announce through the speaker of the driveway camera that the area is under surveillance when a person is detected at night. Any text-to-speech entity works; replace `tts.google_translate_en_com` with yours.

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

## Data updates

- Devices are polled: every 30 seconds for a device on mains power, every 10 minutes for a battery device, so that it can sleep between reads. The cameras paired with a hub are read on their own schedule through the connection of the hub, one after the other.
- At each of its reads, a hub tells which of its cameras it reaches: a camera reported offline becomes unavailable at once, without waiting for its own read. When the cameras paired with a hub change, the entry is reloaded and the new cameras get their entities.
- The detections of a camera or doorbell with the camera account are pushed by the device: while at least one detection sensor of the device is enabled, the integration holds an ONVIF pull-point subscription, renews it before it expires, and subscribes again after a failure, waiting from 10 seconds up to 10 minutes between attempts. After 5 failures in a row, a repair issue explains why (see [Troubleshooting](#troubleshooting)).
- Doorbell rings are announced by the doorbell, or by the hub it is paired with, on UDP port 20005, where a single listener of Home Assistant receives them for every entry. Announcements of one device less than 2 seconds apart count as one ring. The last alarm of each doorbell is also read at each refresh, which catches a ring whose announcement was missed.
- After each change made from Home Assistant, the device is read again, and once more after a short delay for the settings a device applies late. A siren is read again when its duration has passed.
- A new name, model or firmware version of a device shows on its device page at the next read, without a reload. A device that changes its login scheme after a firmware update is identified again and its entry reloaded.
- The firmware entity asks the device to check for new firmware once a day. With the *Synchronize the clock* option, the clock of the device is set every hour.
- Following Home Assistant guidelines, the polling interval is not configurable. To use a different rhythm, disable polling in the system options of the entry
  (**Settings → Devices & services → Tapo / Kasa → ⋮ → System options → Enable polling for updates**)
  and create an automation calling `homeassistant.update_entity` on the entities of interest:

```yaml
alias: "Tapo / Kasa refresh"
triggers:
  - trigger: time_pattern
    minutes: "/5"
actions:
  - action: homeassistant.update_entity
    target:
      entity_id: sensor.living_room_camera_sd_card_usage
```

## Known limitations

- Battery cameras and doorbells, and the cameras paired with a hub, serve no video stream and no detection: they show stills, taken no more often than they are read, and their binary sensors do not exist. Their clock cannot be synchronised.
- A device serves one media connection at a time: stills, the speaker and the recordings of a device take turns, and a recording being downloaded can delay a still for a few seconds.
- The announcement of a hub tells that one of its doorbells rang, not which one. With several doorbells on one hub, the ring is given to the doorbell whose last alarm reports it; a doorbell whose firmware does not report its rings there loses the rings announced through the hub.
- When UDP port 20005 cannot be opened, for example because another program already listens on it, a warning is logged and the rings are only learned when the doorbells are read, up to 30 seconds later (10 minutes for a battery doorbell). A socket lost while running is only opened again when an entry is reloaded.
- A ring announcement can be sent by any device of the local network: treat it as a hint for automations, never as a proof that someone is at the door.
- Cameras accept only a few simultaneous video streams: other viewers, a recorder or the Tapo app use them too.
- The camera account must exist on the device for the streams, the detections and the clock; the integration does not create it.
- The speaker plays one media at a time and cannot queue media. Two-way audio from the browser is not available.
- Recordings are converted on demand: the first playback of a recording waits for its download. The cache keeps the converted files for 3 days after their last use, within 1 GiB in total.
- The settings of a dual-lens camera are written for its main lens, which stands for the device.
- The camera entities have no state attributes: presets are offered by the *Preset* select, the recording schedule and the device clock are only shown in the Tapo app, and the location of a device is not exposed, so it does not appear on the map.
- The **Configure** button of an entry appears or disappears only after a restart of Home Assistant once a camera account is added or removed. An entry left without a camera account loses its options.
- A device whose firmware goes back below the secure camera login is refused: the integration never lowers the login generation it knows of a device, since the older login sends the password in a form that can be replayed. Reauthentication does not identify the device again: remove the device and add it again.
- The TP-Link Smart Home integration of Home Assistant also discovers and controls Tapo cameras, hubs and doorbells: set each device up in only one of the two integrations, or ignore its discovery there. A device set up in both is reported by a warning in the log.
- A preset name made of digits only is refused, since digits designate a preset by its identifier.
- The firmware of a chime cannot be installed from Home Assistant: its entity only shows the versions and the download progress.
- The integration does not offer the following features and options of the former integration:
  - The sound detection sensor: use the FFmpeg noise integration of Home Assistant, set up in YAML only, with the input `rtsp://<camera user>:<camera password>@<host>:554/stream1` (`stream2` for the standard definition). Percent-encode the user name and password, and keep the whole address in `secrets.yaml`, since it holds the camera account.
  - The background synchronisation of recordings to disk, and the media download event.
  - The proprietary direct streams: live view needs the camera account (**Advanced settings → Camera account** in the Tapo app), including on cameras on mains power that the former integration could stream without it. Without it, the camera shows stills.
  - The native WebRTC player and two-way audio.
  - The MJPEG live view mode and the extra FFmpeg arguments: the streams are played by the stream integration of Home Assistant.
  - The custom stream address options.
  - The *Show on map* option: the location of a device is not exposed.
  - ONVIF webhooks: the detections come through an ONVIF pull-point subscription, which works whatever the address of Home Assistant.
  - The option to turn the motion sensors off: disable the detection entities that are not wanted; with all of them disabled, the ONVIF subscription stops.
  - The order and thumbnail options of the media browser: days and recordings are listed newest first.
  - The `transport_method` YAML option: the login scheme is learned when the device is identified, and learned again after a firmware update changes it.
  - The hour offsets of the clock synchronisation: the clock is set in UTC and the device applies its own time zone and daylight saving setting, which the *Time zone* entity sets.
  - The polling interval option (see [Data updates](#data-updates)).
- The points listed under [Test status](#test-status) have not been confirmed on real hardware.

## Security and privacy

- Communication stays within your local network. The integration never contacts the TP-Link cloud, and works with devices kept off the internet. The only request that makes a device contact the cloud is the daily firmware check of the firmware entity; disable that entity to prevent it.
- The identification of a device is sent to its address only, never broadcast.
- Sensitive data stored by Home Assistant in the config entry, and therefore in its backups:
  - The password of the TP-Link account (and its e-mail address for a chime). Cameras, doorbells and hubs are controlled as their local administrator with this password.
  - The camera account, if you choose to store it. It is separate from the TP-Link account and can be removed from the device in the Tapo app at any time.
- The control channel of the devices is encrypted, but the devices sign their own certificate, which cannot be verified. The RTSP streams and the ONVIF events are not encrypted. Keep the devices on a trusted local network, and never forward their ports to the internet.
- Credentials, session keys and stream addresses holding the camera account are never written to the log, nor shown in error messages.
- Home Assistant listens on UDP port 20005, on every IPv4 interface, while an entry with a doorbell is loaded. Only the address a datagram comes from is used: datagrams from other addresses than the configured devices are dropped, and the content of an announcement is never read nor logged.
- Recordings are served by Home Assistant to authenticated users only, through signed addresses. The converted files are kept in the cache folder of Home Assistant (`.cache/tapo_kasa` in the configuration folder), which is left out of backups, deleted with the entry, and deleted when the memory card is formatted from Home Assistant.
- Diagnostics mask the credentials, the addresses, the identifiers and pairing codes of the devices, the names given to devices, lenses, presets and messages, the Wi-Fi network, and the time zone and location settings.

## Troubleshooting

- The device cannot be found or added:
  - *The device is unreachable or did not answer in time*: check the address of the device and that the ports listed under [Requirements](#requirements) are not blocked between Home Assistant and the device, by a firewall or a separate VLAN.
  - *The device or its login scheme is not supported*: the device is not one of the [supported devices](#supported-devices), or announces a login scheme the integration does not speak. Update its firmware with the Tapo app and try again.
  - *The device is already configured*: the device already has an entry, which now uses the address entered.
  - Automatic discovery relies on the DHCP discovery of Home Assistant, part of its default configuration; devices on another subnet are not discovered and must be added by address.
- Credentials refused:
  - *The device refused the credentials*: use the password of the TP-Link account the device is registered to (the e-mail address too for a chime, written exactly as in the Tapo app), and for a camera, a doorbell or a hub, check that **Third-party compatibility** is enabled in the Tapo app, under **Me → Third-Party Services → Third-Party Compatibility** (**Me → Tapo Lab** on older app versions).
  - When the device refuses the stored credentials later, for example after a password change, a reauthentication is offered in **Settings → Devices & services**.
- Logins suspended:
  - *The device suspended logins after too many failed attempts, try again in N min*: devices lock their login for a while, about 30 minutes, after a few refused attempts. Wait for the time shown before trying again. A configured entry waits by itself and retries once the device accepts logins again.
- Camera account refused or stream not opened:
  - *The device refused the camera account*: check its username and password in the Tapo app, under the settings of the device, **Advanced settings → Camera account**. It is not the TP-Link account.
  - *The video stream of the device could not be opened*: check that the camera account exists and that port 554 of the device is reachable; a camera already streaming to several viewers may refuse another one.
  - *Fill in both the username and the password, or leave both empty*: the camera account takes both fields, or none.
- Reconfiguration aborted with *The device at this address is not the one of this entry*: the address entered leads to another device; enter the address of the device of the entry, or add the other device as a new entry.
- Repair *Detections of … are not received*: it is raised after 5 failed attempts in a row to receive the detections, whose sensors stay unavailable meanwhile, and disappears by itself once they are received again. Its description gives the reason:
  - the camera account is refused: check it in the Tapo app, then reconfigure the camera account of the entry with the same username and password;
  - the device does not offer its detections through ONVIF: update its firmware;
  - the device cannot be reached on its ONVIF port: check that it is powered and connected, and that port 2020 is not blocked;
  - the device keeps refusing the subscription: restart the device.
- Doorbell rings not received:
  - A warning *Doorbell rings cannot be received on UDP port 20005* in the log means the port could not be opened, usually because another program, such as the former integration, already listens on it. Rings are then only learned when the doorbell is read.
  - Otherwise, check that the announcements reach Home Assistant: a firewall on its host, a separate VLAN, or a container without host networking can block them.
- Entities unavailable or actions refused:
  - The pan and tilt buttons, the presets and the patrol are unavailable while privacy mode is on, and the format button while no memory card is inserted.
  - *The hub reports the device as offline*: the camera paired with the hub is out of its reach.
  - Errors such as *The motor of the camera is busy*, *The camera cannot turn further in this direction* or *The device refuses this request while privacy mode is on* come from the device itself.
- Clock not set: a warning *Clock of … cannot be set* means the entry has no camera account, or the device serves no ONVIF; a warning *Clock of … not set* gives the reason the device returned.
- Clock one hour off after a synchronisation: check the time zone of the device in the Tapo app (or with the *Time zone* select), then press *Synchronize clock*. If the clock is still one hour off during daylight saving time, turn the *Synchronize the clock* option off and report the problem with the diagnostics attached.
- Speaker: *The speaker only plays media served by a host over HTTP or HTTPS*, or an error about FFmpeg, means the media could not be read or converted; try a media source item of the media browser.
- Logs:
  - Enable debug logging for the integration to assist diagnosis, from the integration page (**⋮ → Enable debug logging**), or with the configuration below.
  - Before the integration is configured, enable it from **Developer tools → Actions**, with the `logger.set_level` action and the data `custom_components.tapo_kasa: debug`, then retry the setup and download the log from **Settings → System → Logs → ⋮ → Download full log**.
  - Credentials, session keys and stream addresses never appear in the log, even at debug level.
- Reporting a problem:
  - Download the diagnostics (**Settings → Devices & services → Tapo / Kasa → ⋮ → Download diagnostics**) and attach the file to the issue. They hold, for each device of the entry, its model, firmware and capabilities, how its refreshes fare, and its answers to the last refresh, with the sensitive values masked (see [Security and privacy](#security-and-privacy)). Review the file before posting it publicly.

Example logger configuration in Home Assistant:

```yaml
logger:
  default: info
  logs:
    custom_components.tapo_kasa: debug
```

## Removal

1. Go to **Settings → Devices & services → Tapo / Kasa**.
2. Open the ⋮ menu of the entry and select **Delete**.

All devices and entities of the entry are removed, together with its repair issue and its cached recordings. Nothing is changed on the device: its settings stay as they were last written, and the camera account and **Third-party compatibility** stay as they are in the Tapo app, where you can remove or disable them if nothing else uses them. To remove the integration itself, uninstall it from the Marketplace, or delete the `custom_components/tapo_kasa` folder for a manual installation, and restart Home Assistant.

## Translations

The interface is available in 27 languages: Arabic, Chinese (Simplified), Czech, Danish, Dutch, English, Finnish, French, German, Greek, Hebrew, Hindi, Hungarian, Italian, Japanese, Korean, Norwegian Bokmål, Polish, Portuguese, Romanian, Russian, Slovak, Slovenian, Spanish, Swedish, Turkish and Ukrainian. They cover the config and options flows, the errors, the repair issues, the actions, and the names and states of the entities. Corrections are welcome; see [CONTRIBUTING.md](./CONTRIBUTING.md).

## Credits

- [Tapo: Cameras Control](https://github.com/JurajNyiri/HomeAssistant-Tapo-Control) by JurajNyiri (Apache-2.0) and the library it relies on, [pytapo](https://github.com/JurajNyiri/pytapo) (MIT), together with the research of their contributors, were the sources of the knowledge of the protocol of the devices. This integration is a new implementation: no code of them is reused.
- The Tapo icon and logo in the `brand` folder of the integration come from the [Home Assistant brands repository](https://github.com/home-assistant/brands).
- The Home Assistant community and reviewers.

## License

MIT — see [LICENSE](./LICENSE).

Tapo, Kasa and TP-Link are trademarks of their owner. This project is not affiliated with or endorsed by TP-Link.
