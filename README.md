[![Marketplace Custom](https://img.shields.io/badge/Marketplace-Custom-orange?style=flat&logo=homeassistant&logoSize=auto)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=svalsemey&repository=hassio-tapo-kasa&category=integration)
[![Validate](https://github.com/svalsemey/hassio-tapo-kasa/actions/workflows/validate.yml/badge.svg)](https://github.com/svalsemey/hassio-tapo-kasa/actions/workflows/validate.yml)
[![Total Downloads](https://img.shields.io/github/downloads/svalsemey/hassio-tapo-kasa/total.svg)](https://github.com/svalsemey/hassio-tapo-kasa/releases)
[![Latest Release Downloads](https://img.shields.io/github/downloads/svalsemey/hassio-tapo-kasa/latest/total.svg)](https://github.com/svalsemey/hassio-tapo-kasa/releases/latest)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-orange?logo=buy-me-a-coffee)](https://www.buymeacoffee.com/sebastien_valsemey)

# Tapo / Kasa for Home Assistant

Control your TP-Link Tapo cameras, video doorbells and chimes, and your Tapo and Kasa hubs with the sensors, buttons, switches and radiator valves paired with them, from Home Assistant.
Everything happens on your local network, without the TP-Link cloud.

> Community project — not affiliated with or endorsed by TP-Link.

Check the [Requirements](#requirements) first (**Third-party compatibility** turned on in the Tapo app, and the password of your TP-Link account), then follow these two steps, detailed under [Installation](#installation) and [Configuration](#configuration):

1. Install **Tapo / Kasa** from the Marketplace, then restart Home Assistant: [![Open your Home Assistant instance and open the repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=svalsemey&repository=hassio-tapo-kasa&category=integration)
2. Add your first device: [![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tapo_kasa)

## Use cases

With this integration, Home Assistant can (ready-to-use automations are given in [Examples](#examples), and more in the [examples of the user guide](docs/guide/examples.md)):

- Show the live view of every camera on your dashboards, and record clips with the camera actions of Home Assistant.
- React to what the cameras detect: a person in the driveway, a vehicle, a pet, a package left at the door, a line crossed, or someone tampering with a camera.
- Send a notification with a picture when someone rings the doorbell, and greet or warn the visitor through the speaker of the camera.
- Turn the lights of a room on, off or brighter with a Tapo button or remote dimmer placed anywhere, without wiring.
- Warn the household at once of a water leak, a door left open or motion in an empty house, and sound the siren of the hub.
- Heat each room with the radiator valves following the schedules and the presence known to Home Assistant.
- Mask the cameras indoors with privacy mode while the household is at home, and unmask them when everybody leaves.
- Point a pan and tilt camera at a preset when a door opens, and change the recording schedule of the memory card when the house is empty.
- Browse and play the recordings of the memory cards from the media browser.
- Keep the firmware of your devices up to date, follow their memory card, battery and signal, and keep the clock right on devices kept off the internet.

## Features

What makes this integration different:

- **Local only.** Everything stays on your network: the integration never contacts the TP-Link cloud, and your password is only sent to the device.
- **One integration for Tapo and Kasa, meant to grow.** Cameras, doorbells, chimes and hubs are handled; plugs, bulbs and the other device types will be added over time (see [Unsupported devices](#unsupported-devices)).
- **One Home Assistant device per product.** A camera or doorbell paired with a hub and also added on its own shows once, with everything it offers directly; the hub takes it back when that entry is deleted or disabled, without a restart ([details](docs/guide/configuration.md#a-camera-added-on-its-own-and-through-its-hub)).
- **Hubs and their devices without the cloud.** The sensors, buttons, light switches and radiator valves paired with your Tapo and Kasa hubs all show in Home Assistant, which can also pair and unpair them.
- **Instant detections and rings.** Detections are pushed by the camera (with the camera account), and rings by the doorbell or its hub, which is expected only while a chime or a hub is paired with the doorbell (see [Known limitations](#known-limitations)); any other ring, or one missed on the network, is still caught at the next read.
- **Events you can trust.** Each press, turn or alert of a device paired with a hub fires once, never twice, and is never replayed after a restart.
- **Gentle with your devices.** Each form you submit logs in once, so a typo costs one attempt; a device is only asked for what an enabled entity shows, which spares the batteries; a write the device may have run is never sent again, and a device that briefly refuses connections is tried again for a few seconds instead of failing at once.
- **Current firmware.** Works with every login of the current firmware, the most recent one included, and recognises by itself a device whose login changes after an update.
- **Found and followed automatically.** New devices are discovered on your network, and a device that changes address is followed without any action.
- **Repairs that explain.** A repair issue tells you when a device turns Home Assistant away, changed its login, locked its logins, stays unreachable, has a memory card problem or cannot deliver its detections, and what to do.
- **Diagnostics you can share.** Passwords, addresses, identifiers, names and location are masked.
- **27 languages.**
- **Quality.** Every rule of the Home Assistant quality scale up to Platinum is met (52 done, 2 that do not apply), every module is covered by tests line by line and branch by branch, answers captured from real devices are replayed every night, and mutation and random-order runs hunt for weak and flaky tests.

What it offers:

- Setup from the UI with the address of the device alone.
- High and standard definition video of each lens with the optional camera account, and still pictures for the cameras that serve no video.
- Detections (motion, person, vehicle, pet, line crossing, intrusion, tamper and package) and doorbell rings.
- The camera speaker for media, text-to-speech and announcements.
- Pan and tilt with presets and patrols, sirens, lamps and privacy mode.
- Detection and image settings, the recording schedule of the memory card, and its recordings in the media browser.
- The sensors, buttons, light switches and radiator valves (as thermostats) paired with the hubs.
- Firmware updates with progress, and an optional clock synchronisation for devices kept off the internet.

Full documentation: [user guide and technical reference](docs/README.md).

## Supported devices

Every model of a type below is expected to work the same way, each getting the entities of the settings it reports. Statuses:

- **Supported**: handled by the integration, and the way the device talks is proven by a capture of a real device or by released code in use for that model.
- **Untested**: handled by the integration, but no published work shows how this device talks, so its dialogue could not be modelled on something already proven, and it has not been tried on a real device yet.
- **Not yet supported**: not handled yet (see [Unsupported devices](#unsupported-devices)).

| Device reached directly | Example models | Status |
|---|---|---|
| Fixed cameras | C100, C110, C120, C310, C320WS | Supported |
| Pan and tilt cameras | C200, C210, C220, C225, C500, C510W, C520WS, TC70 | Supported |
| Dual-lens cameras | C246D, C545D, C575D | Untested |
| Floodlight and spotlight cameras | C720, TC55, C325WB, TC40 | Supported |
| Battery and solar cameras | C402, C410, C425, C460 | Supported |
| Wired doorbells | D130 | Supported |
| Battery and hybrid doorbells | TD21, D205, D235 | Supported |
| Camera hubs | H200, H500 | Supported (the cameras a camera hub lists apart, as an H500 does: diagnostics only) |
| Smart hubs | H100, KH100 | Supported |
| Smart hub with infrared | H110 | Supported (its infrared remotes: not yet supported) |
| Chimes | D100C | Supported |
| Other camera, doorbell and hub models | C121, C230, C235WB, C411, C51A, C530W, C560WS, C615F, C840, TC46, TC71, TC90, D210, D225, D260, TD20, H110C | Untested |

| Device paired with a hub | Example models | Status |
|---|---|---|
| Cameras and doorbells paired with a camera hub | C420, D230 | Supported |
| Other cameras paired with a camera hub | C400 | Untested |
| Motion sensors | T100 | Supported |
| Contact sensors | T110 | Supported |
| Water leak sensors | T300 | Supported |
| Temperature and humidity sensors | T310, T315 | Supported |
| Buttons and remote dimmers | S200B, S200D | Supported |
| Battery light switches | S210, S220 | Supported |
| Radiator valves | KE100, KE110 | Supported |
| Sensors, buttons and switches paired with a camera hub (H200, H500) | T110, T310, S200B | Supported |
| Other devices of the same radio | | Untested: they get the entities every paired device has |

The devices paired with a hub are reached through it, and each one is a device of its own, linked to the hub. The integration is tested against answers captured from real devices; the behaviours still to confirm on real devices are listed in the [test status](docs/guide/test-status.md), and reports with diagnostics are welcome. What each device type gets: [Supported devices in the user guide](docs/guide/devices.md). Every known model: [catalogue of models](docs/devices/README.md#catalogue-of-models).

## Unsupported devices

Support for more device types will be added over time.

| Device type | Example models | Status | Notes |
|---|---|---|---|
| Plugs and power strips | P100, P110, P300, HS100, HS300, KP115 | Not yet supported | Use the [TP-Link Smart Home](https://www.home-assistant.io/integrations/tplink/) integration of Home Assistant |
| Bulbs and light strips | L530, L900, KL130 | Not yet supported | Use the TP-Link Smart Home integration |
| Wi-Fi wall switches, dimmers and fan controls | S500, S505D, HS200, KS220, KS240 | Not yet supported | Use the TP-Link Smart Home integration |
| Infrared remotes stored in an H110 | | Not yet supported | They are listed in the diagnostics of the hub |
| Smart locks | DL100, DL110, DL130 | Not yet supported | Their local control needs a key issued by the TP-Link cloud |
| Robot vacuums | RV30 Max, RV20 Max Plus | Not yet supported | The setup tells they are not supported |
| First-generation Kasa devices | EC60, KC100, KC200 | Not yet supported | The setup tells they are not supported |
| Kasa cameras and video doorbell | KC401, KC420WS, KD110 | Not yet supported | They use the Kasa video stream, which the integration does not speak |
| Kasa hub and its cameras | KH300, KC300 | Not yet supported | They speak another protocol |

## Requirements

- Home Assistant 2026.11.0 or later
- The device on the same local network as Home Assistant (the ports it uses are listed under [Network ports](docs/guide/configuration.md#network-ports))
- For cameras, doorbells and hubs: **Third-party compatibility** enabled in the Tapo app, under **Me → Third-Party Services → Third-Party Compatibility** (**Me → Tapo Lab** on older app versions)
- The password of the TP-Link account the device is registered to (for a chime or a smart hub, its e-mail address too)
- Optional, for the video streams, the detections and the clock synchronisation of a camera or doorbell on mains power: a **camera account**, created in the Tapo app in the settings of the device under **Advanced settings → Camera account**. It is separate from the TP-Link account.
- FFmpeg, for the speaker and the recordings: included in Home Assistant OS and in the container image, to be installed on a Home Assistant Core installation

## Installation

### Marketplace

The integration is not in the default catalogue of the Marketplace yet. Open it in the Marketplace directly with [![Open your Home Assistant instance and open the repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=svalsemey&repository=hassio-tapo-kasa&category=integration) or add the repository by hand:

1. Go to **Settings → Marketplace** and select **Add from link**.
2. Enter the repository URL `https://github.com/svalsemey/hassio-tapo-kasa` and select the type **Integration**.
3. Install **Tapo / Kasa** and restart Home Assistant.

### Manual

1. Copy the `custom_components/tapo_kasa` directory into the `custom_components` folder of your Home Assistant configuration.
2. Restart Home Assistant.

No YAML configuration is required; everything is handled through the config flow.

### Coming from Tapo: Cameras Control

This integration has its own domain, `tapo_kasa`: the entries, entities and automations of Tapo: Cameras Control (`tapo_control`) are not migrated. Remove a device from it before adding the device here, since a device accepts only a few sessions at a time; the same holds for a hub set up in another integration: remove it there first. While both are set up, both receive the doorbell rings, since they share UDP port 20005. Some of its features and options have no equivalent here, such as the sound detection sensor, the direct streams without a camera account and two-way audio: see [Features not offered](docs/guide/limitations.md#features-not-offered) and [Moving a device from another integration](docs/guide/configuration.md#moving-a-device-from-another-integration).

## Configuration

Add each device from **Settings → Devices & services → Add integration → Tapo / Kasa**, or with this link: [![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tapo_kasa)

The device is recognised from its address alone, and the setup only asks for the account it needs ([details](docs/guide/configuration.md#adding-a-device)):

1. **Host**: the IP address or host name of the device.
2. **Password** of your TP-Link account, the one you sign in to the Tapo app with; for a chime or a smart hub, its **e-mail** too, written exactly as in the Tapo app. It comes first because the device accepts no other account to be controlled: with it, the integration identifies the device and drives everything but the live video and the detections. The password is only sent to the device, never to the cloud.
3. **Camera account** (optional, cameras and doorbells on mains power): a separate account of the camera itself, created in the Tapo app under **Advanced settings → Camera account**, which serves only the live video and the detections; your TP-Link account does not open them. Leave it empty to add it later.

> A device locks its logins for about 30 minutes after a few wrong passwords: check the password before submitting. Each form you submit logs in to the device only once.

To add several devices, add the integration once per device. A sensor, button, switch or valve paired with a hub comes with the entry of the hub. A camera or doorbell paired with a hub can also be added on its own: it then shows once, with everything it offers directly; delete or disable that entry and the hub shows it again ([details](docs/guide/configuration.md#a-camera-added-on-its-own-and-through-its-hub)).

Home Assistant finds the devices on your network and shows them under *Discovered* in **Settings → Devices & services**; a device that announces another host name is added by its address. A device that changes IP address is followed automatically ([details](docs/guide/configuration.md#automatic-discovery)).

Options (**⚙ Configure** on the entry) of cameras, doorbells and smart hubs: **Stream transport** is TCP by default, to change only when the streams do not play; **Synchronize the clock** sets the clock of the device from Home Assistant every hour, for a device kept off the internet (a camera or doorbell needs its camera account). [Details](docs/guide/configuration.md#options).

Afterwards:

- **Reauthenticate**: offered by itself when the device refuses the stored password; enter the current one.
- **Reconfigure** (**⋮ → Reconfigure** on the entry): change the address of the device or its camera account.
- **Pair new device**: put the new device in pairing mode, then press the *Pair new device* button of the hub ([details](docs/guide/configuration.md#pairing-and-unpairing)).
- **Unpair device**: the *Unpair device* button of a paired device, disabled by default, makes the hub forget it.
- **Delete device**: a device that left its hub is removed by itself, and a device the entry no longer reports can be deleted from its page; for any other, the refusal tells what to do instead ([details](docs/guide/configuration.md#deleting-a-device)).
- **Download diagnostics**: see [Troubleshooting](#troubleshooting).

## Entities

Each device gets the entities of the settings and readings it reports. Settings are configuration entities, technical readings are diagnostic entities, and some are disabled by default. After a change made from Home Assistant, the device is read again, so an entity always shows what the device reports.

| Device type | What you get |
|---|---|
| Cameras and doorbells on mains power | With the camera account: live video of each lens in high and standard definition, detections, clock synchronisation. Always: still pictures, speaker, privacy mode, siren, lamps, pan and tilt with presets and patrols, detection and image settings, recordings of the memory card, firmware updates |
| Doorbells | As a camera, plus the ring event, package detection and quick responses |
| Battery cameras and doorbells reached directly | Still pictures, settings, siren, firmware updates, and the ring event of a doorbell |
| Cameras and doorbells paired with a camera hub | Still pictures, speaker, settings, lamps, siren, recordings kept by the hub, firmware updates, and the ring event of a doorbell |
| Camera hubs | Siren, storage, settings, firmware updates, pairing, and the devices paired with them |
| Smart hubs | Siren, status LED, clock, firmware updates, pairing, and the devices paired with them |
| Chimes | Ring on demand, ringtone, volume and duration for each paired doorbell, firmware versions |
| Motion, contact and water leak sensors | Their state and their events |
| Temperature and humidity sensors | Temperature, humidity, comfort state and warnings, comfort events |
| Buttons and remote dimmers | Single and double presses, and the turns of the dial with their angle, as events |
| Battery light switches | One switch per gang, its status LED, its usage time, press events |
| Radiator valves | A thermostat, temperature offset, child lock, valve state |
| Every device paired with a hub | Battery, signal, firmware updates, restart and unpair buttons |

Every entity, the devices that get it and whether it is enabled by default: [binary sensors](docs/guide/entities.md#binary-sensors), [buttons](docs/guide/entities.md#buttons), [cameras](docs/guide/entities.md#cameras), [climate](docs/guide/entities.md#climate), [events](docs/guide/entities.md#events), [lights](docs/guide/entities.md#lights), [media players](docs/guide/entities.md#media-players), [numbers](docs/guide/entities.md#numbers), [selects](docs/guide/entities.md#selects), [sensors](docs/guide/entities.md#sensors), [sirens](docs/guide/entities.md#sirens), [switches](docs/guide/entities.md#switches) and [updates](docs/guide/entities.md#updates). The recordings of the memory cards are in **Media → Tapo / Kasa**, by device and by day ([details](docs/guide/entities.md#recordings)).

## Actions

The devices paired with a hub use the standard actions of Home Assistant, such as `climate.set_temperature` for a valve or `siren.turn_on` for a hub. The actions of the integration target its camera entities ([fields and rules](docs/guide/entities.md#actions)):

- `tapo_kasa.save_preset`: saves the current position of the pan and tilt motor as a preset.
- `tapo_kasa.delete_preset`: deletes a preset of the pan and tilt motor.
- `tapo_kasa.set_record_plan`: switches recording to the memory card on or off and sets the time ranges recorded on each day of the week.

## Examples

The examples use the entity IDs created for a doorbell named *Front door*, a hub named *Hallway hub*, a T300 water leak sensor named *Laundry leak* and a pan and tilt camera named *Living room camera* in the Tapo app, and a phone registered with the Home Assistant Companion app as *My phone*; replace them with your own, listed in **Settings → Devices & services → Entities**. Each example is a complete automation: create a new automation, open the ⋮ menu, select *Edit in YAML* and paste it.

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

### Warn of a water leak

Send a notification and sound the siren of the hub for a minute as soon as the leak sensor detects water.

- **Trigger**: *Laundry leak* turns on
- **Actions**: Notifications: Send a notification via mobile_app_my_phone; Siren: Turn on *Hallway hub Siren* for 60 seconds

<details>
<summary>Example YAML configuration</summary>

```yaml
alias: "Warn of a water leak"
triggers:
  - trigger: state
    entity_id: binary_sensor.laundry_leak
    from: "off"
    to: "on"
actions:
  - action: notify.mobile_app_my_phone
    data:
      title: "Water leak"
      message: "Water is detected in the laundry."
  - action: siren.turn_on
    target:
      entity_id: siren.hallway_hub_siren
    data:
      duration: 60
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

More examples in the user guide: [control a light with a remote dimmer](docs/guide/examples.md#control-a-light-with-a-remote-dimmer), [heat the office on working days](docs/guide/examples.md#heat-the-office-on-working-days), [record a clip when a person is detected](docs/guide/examples.md#record-a-clip-when-a-person-is-detected), [record continuously while the house is empty](docs/guide/examples.md#record-continuously-while-the-house-is-empty), [look at the gate when it opens](docs/guide/examples.md#look-at-the-gate-when-it-opens) and [greet visitors through the camera speaker](docs/guide/examples.md#greet-visitors-through-the-camera-speaker).

## Data updates

- The devices are read regularly over the local network: every 30 seconds on mains power, every 10 minutes on battery so that they can sleep, and every 5 seconds for a smart hub, and for a camera hub once a sensor, button, switch or valve is paired with it.
- Only what an enabled entity shows is read again, to spare the battery devices: an entity you enable is read from then on.
- Detections (with the camera account) are pushed by the cameras as they happen. Doorbell rings are too, which is expected only while a chime or a hub is paired with the doorbell; the other rings are learned at the next read of the doorbell. The presses and alerts of the devices paired with a hub arrive within a few seconds. A device the hub reports offline becomes unavailable at once, and the devices paired with a hub follow its pairing without a restart.
- After every change made from Home Assistant, the device is read again. A new firmware reloads the entry once, so the entities it brings appear.
- The polling interval is not configurable: to refresh on your own schedule, see [Refresh on your own schedule](docs/guide/data-updates.md#refresh-on-your-own-schedule). Every rule, retries included: [Data updates in the user guide](docs/guide/data-updates.md).

## Known limitations

- Battery cameras and doorbells, and the cameras paired with a hub, show still pictures only: no video stream and no detection.
- The stills and the recordings of a device share one media connection and take turns, so a still can wait a few seconds while a recording downloads. The speaker has a connection of its own, which a device busy with other streams may refuse. The speaker plays one media at a time, and there is no two-way audio.
- Cameras accept only a few video streams at once: other viewers, a recorder or the Tapo app use them too. The camera account must be created in the Tapo app: the integration does not create it.
- Rings are expected to arrive at once only while a chime or a hub is paired with the doorbell; otherwise they are learned at the next read. Treat a ring as a hint for automations, never as a proof that someone is at the door.
- Set each device up in one integration only: the TP-Link Smart Home integration also discovers Tapo cameras, hubs and doorbells, so ignore them there. Another program that logs in to a hub with the same account may make its entities unavailable at times (not yet confirmed on a real device).
- The cameras a camera hub lists apart, as an H500 lists its cameras and an H200 from firmware 1.6 the Wi-Fi cameras that keep their recordings on it, only get three diagnostic sensors through the hub: add such a camera on its own, by its address.
- Presses and alerts of the devices paired with a hub arrive a few seconds after they happen; those made while Home Assistant was stopped are not replayed. There are no device triggers: automations trigger on the event entities (see [Examples](#examples)).
- A button paired with a camera hub can keep no record of its presses, and then fires no event: an S200B on firmware 1.13.0 paired with an H200 on firmware 1.6.1 behaves this way.
- Summer mode, schedules, boost and hold of the radiator valves are set in the Tapo app, and a schedule of the valve keeps changing its target.
- The firmware of a chime cannot be installed from Home Assistant.
- More details: [Known limitations in the user guide](docs/guide/limitations.md); behaviours not yet confirmed on real devices: [test status](docs/guide/test-status.md).

## Security and privacy

- Everything stays on your local network: the integration never contacts the TP-Link cloud. Only the firmware checks make a device ask the cloud for new firmware; disabling the firmware entity of a device stops its daily checks.
- Your TP-Link password (and e-mail for a chime or a smart hub) and the camera account are stored in the entry, and so in your backups. The password is only sent to the device.
- Video streams and detections are not encrypted on the network: keep the devices on a trusted network and never forward their ports to the internet.
- Passwords and stream addresses never appear in the logs or in error messages.
- Recordings are served to logged-in users only, and their cached copies are left out of backups.
- Diagnostics mask passwords, addresses, identifiers, names and location.
- Every detail: [Security and privacy in the user guide](docs/guide/security-and-privacy.md).

## Troubleshooting

- **The device cannot be added**: check its address, and that nothing, such as a firewall or a separate VLAN, blocks its [ports](docs/guide/configuration.md#network-ports). *The device or its login scheme is not supported*: the device is not one of the [supported devices](#supported-devices), or its firmware must be updated with the Tapo app.
- **The password is refused**: use the password of the TP-Link account of the device (and, for a chime or a smart hub, its e-mail written exactly as in the Tapo app), and check that **Third-party compatibility** is on in the Tapo app, under **Me → Third-Party Services → Third-Party Compatibility** (**Me → Tapo Lab** on older app versions): a device on which it is off may refuse the password itself, and the reauthentication form reminds you of this setting.
- **The device turns local applications away**, or the repair **… refuses the login of Home Assistant**: the device refuses Home Assistant whatever the password. In the Tapo app, with the device online, turn **Third-Party Compatibility** on under **Me → Third-Party Services**, or off and on again if it is already on; restart the device if it still refuses. The entry tries again by itself, and the repair disappears at the next successful login.
- **Logins suspended**: devices lock their logins for about 30 minutes after a few refused attempts. Wait; the entry retries by itself. Make sure no other app tries an old password.
- **Repairs**: *… changed its login scheme*: update the integration, then reconfigure the address of the device. *… is unreachable*: check that the device is powered on and connected, and reconfigure its address if it changed. *The SD card of … needs attention*: check the card in the Tapo app, then format or replace it. *Detections of … are not received*: its text gives the reason and the fix.
- **No video stream**: check the camera account in the Tapo app, under **Advanced settings → Camera account** in the settings of the device; it is not the TP-Link account.
- **Doorbell rings not received**: the warning *Doorbell rings cannot be received on UDP port 20005* means another program holds the port without sharing it, and the rings are then learned when the doorbells are read; the warning *Ring announced by … is lost* means the doorbells of a hub do not report the rings it announces; pair a chime or a hub with the doorbell in the Tapo app; check that no firewall, separate VLAN or container without host networking blocks the announcements.
- **Devices paired with a hub**: a camera no longer shown through its hub has an entry of its own: delete or disable it. *The hub reports the device as offline*: the device is out of reach of its hub, or its battery is flat. No event: enable the event entity of the device, disabled by default for sensors and switches.
- **Unavailable controls**: the pan and tilt controls are unavailable while privacy mode is on, and the format button while no memory card is inserted.
- **Debug logs**: select **⋮ → Enable debug logging** on the integration page, reproduce the problem, then disable it to download the log.
- **Reporting a problem**: download the diagnostics (**Settings → Devices & services → Tapo / Kasa → ⋮ → Download diagnostics**), review the file, and attach it to the issue. Owners of these devices can also [help confirm what is still untested](docs/guide/test-status.md#helping-confirm-device-behaviours).

Every error, repair and log message: [Troubleshooting in the user guide](docs/guide/troubleshooting.md).

## Removal

1. Go to **Settings → Devices & services → Tapo / Kasa**.
2. Open the ⋮ menu of the entry and select **Delete**.

Everything the entry holds is removed, the devices paired with a hub included, and nothing is changed on the device. A camera or doorbell that was also paired with a hub goes back to the hub. To remove the integration itself, uninstall it from the Marketplace, or delete the `custom_components/tapo_kasa` folder for a manual installation, and restart Home Assistant ([details](docs/guide/configuration.md#removing-an-entry)). A single device is deleted from its page once the entry no longer reports it; otherwise Home Assistant tells why and what to do ([details](docs/guide/configuration.md#deleting-a-device)).

## Translations

The interface is available in 27 languages: Arabic, Chinese (Simplified), Czech, Danish, Dutch, English, Finnish, French, German, Greek, Hebrew, Hindi, Hungarian, Italian, Japanese, Korean, Norwegian Bokmål, Polish, Portuguese, Romanian, Russian, Slovak, Slovenian, Spanish, Swedish, Turkish and Ukrainian. They cover the config and options flows, the errors, the repair issues, the actions, and the names and states of the entities. Corrections are welcome; see [CONTRIBUTING.md](./CONTRIBUTING.md).

## Credits

- [Tapo: Cameras Control](https://github.com/JurajNyiri/HomeAssistant-Tapo-Control) by JurajNyiri (Apache-2.0) and the library it relies on, [pytapo](https://github.com/JurajNyiri/pytapo) (MIT), together with the research of their contributors, were the sources of the knowledge of the protocol of the cameras. This integration is written independently: no code of them is reused.
- The [TP-Link Smart Home integration](https://www.home-assistant.io/integrations/tplink/) of Home Assistant (Apache-2.0), [home-assistant-tapo-p100](https://github.com/petretiandrea/home-assistant-tapo-p100) by petretiandrea (MIT) and the [tapo](https://github.com/mihai-dinculescu/tapo) library by mihai-dinculescu (MIT), together with the reports of their users, documented the hubs and the devices paired with them. No code of them is reused either.
- The Tapo icon and logo in the `brand` folder of the integration come from the [Home Assistant brands repository](https://github.com/home-assistant/brands).
- The Home Assistant community and reviewers.

## License

MIT — see [LICENSE](./LICENSE). Tapo, Kasa and TP-Link are trademarks of their owner. This project is not affiliated with or endorsed by TP-Link.
