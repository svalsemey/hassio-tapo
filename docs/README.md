# Tapo / Kasa technical documentation

This folder describes the Tapo and Kasa products as the integration talks to
them, and the integration itself. For each device type it explains what the
device is, what it exposes, how it works (discovery, transport, login, request
dialect, refresh, events, parent and child devices), the exact requests,
members and values involved, the behaviours and limits of the devices, and how
the integration turns all of this into Home Assistant entities and actions. It
is written so that the integration can be fixed or rebuilt from it alone.

The user documentation is the [README](../README.md) at the root of the
repository.

## How to read it

- Start from the [device catalogue](devices/README.md): it lists every known
  model with its family, dialect and transport, and links to the document of
  its device type.
- A device type document describes the features of that type one by one. The
  wire details shared by several types live in the [protocol documents](#protocols)
  it links to.
- [integration/architecture.md](integration/architecture.md) explains how the
  code is organised and maps every entity to the request it reads or sends.

### Conventions

- **Status.** A device type is *Supported* or *Not supported*; a feature is
  *Implemented*, *Partially implemented* (with what is missing) or *Not
  implemented*. Statuses describe version 0.0.1 of the integration.
- **Unconfirmed.** A statement starting with "Unconfirmed:" still needs a
  device to be confirmed; it says what would confirm it.
- **Placeholders.** Identifiers in examples are never real: IPv4 addresses come
  from 192.0.2.0/24, MAC addresses from 00:00:5E:00:53:00/24, and device ids,
  serial numbers, names and keys are made up. Vendor default credentials and
  protocol constants are given as they are, because a client needs them.
- **Member paths.** Members of JSON requests and answers are written as dotted
  paths, `[]` standing for every item of a list (for example
  `result.child_device_list[].device_id`).
- **Integration references.** Code is cited by repository-relative path and
  symbol name (for example `custom_components/tapo_kasa/client/catalog.py`,
  `TapoKasaQuery`), never by line number.

## Contents

### Devices

| Document | Content |
|---|---|
| [devices/README.md](devices/README.md) | Product families, dialects and transports, catalogue of every model with its status |
| [devices/catalogue.json](devices/catalogue.json) | The same catalogue, machine-readable |
| [devices/cameras/README.md](devices/cameras/README.md) | Tapo cameras: device model, components and capabilities, refresh cycle, answer shapes; first-generation Kasa cameras (settings over LINKIE, video on port 19443) |
| [devices/cameras/detection.md](devices/cameras/detection.md) | Motion, person, pet, vehicle, sound, tamper, line crossing, intrusion and other detections |
| [devices/cameras/alarm.md](devices/cameras/alarm.md) | Siren and light alarm, sounds, volume, duration, triggers |
| [devices/cameras/image-and-light.md](devices/cameras/image-and-light.md) | Privacy mode, night vision, image settings, status LED, floodlight and spotlight |
| [devices/cameras/ptz.md](devices/cameras/ptz.md) | Pan and tilt, presets, patrol, tracking, calibration |
| [devices/cameras/system.md](devices/cameras/system.md) | Firmware, reboot, clock, network, audio, notifications and other system settings |
| [devices/cameras/storage-and-recordings.md](devices/cameras/storage-and-recordings.md) | SD card, recording settings, recording search |
| [devices/cameras/power.md](devices/cameras/power.md) | Battery and solar devices, power saving and reachability |
| [devices/doorbells.md](devices/doorbells.md) | Doorbells: button press, ring, chime pairing, messages |
| [devices/chimes.md](devices/chimes.md) | Chimes: tones, volume, paired doorbells |
| [devices/camera-hubs.md](devices/camera-hubs.md) | Camera hubs (H200, H500), the cameras, doorbells and sub-GHz devices paired with them or listed apart by them, and how a product reached both directly and through a hub stays one device |
| [devices/hubs.md](devices/hubs.md) | Smart hubs (H100, H110, KH100): siren, status LED, clock, child list, child relay, pairing, trigger logs, repairs |
| [devices/hub-children.md](devices/hub-children.md) | Every sub-GHz hub child type: motion, contact, leak, temperature and humidity sensors, buttons and dials, battery switches, thermostatic valves |
| [devices/plugs-and-switches.md](devices/plugs-and-switches.md) | Plugs, power strips, wall switches, dimmers, fan controllers |
| [devices/lighting.md](devices/lighting.md) | Bulbs, light strips and lamps |
| [devices/robot-vacuums.md](devices/robot-vacuums.md) | Robot vacuums and mops: cleaning modes, maps and rooms, consumables, dock |
| [devices/locks.md](devices/locks.md) | Smart locks: identification, lock state, battery, local channels |
| [devices/ir-hubs.md](devices/ir-hubs.md) | Infrared functions of the H110 hub: learned remotes and their buttons |

### Protocols

| Document | Content |
|---|---|
| [protocols/discovery.md](protocols/discovery.md) | UDP discovery, direct probing, choice of transport and login version |
| [protocols/transports.md](protocols/transports.md) | Legacy XOR, KLAP and AES secure passthrough over HTTP; the settings and video endpoints of the first-generation Kasa cameras |
| [protocols/camera-channel.md](protocols/camera-channel.md) | Camera HTTPS control channel and its logins |
| [protocols/tpap.md](protocols/tpap.md) | TPAP transport (SPAKE2+) |
| [protocols/requests.md](protocols/requests.md) | Request dialects, batches, child relay, error codes |
| [protocols/media.md](protocols/media.md) | RTSP, media session on TCP 8800: live view, playback, download, talk |
| [protocols/events.md](protocols/events.md) | ONVIF events, doorbell ring notifications, polled detection states, trigger logs of hub children |

### Reference

| Document | Content |
|---|---|
| [reference/smart-components.md](reference/smart-components.md) | Components of the smart dialect, their versions and methods, and which of them the integration reads |
| [reference/smart-api-schema.json](reference/smart-api-schema.json) | Observed request and answer schemas per model, hardware and firmware version |

### Integration

| Document | Content |
|---|---|
| [integration/architecture.md](integration/architecture.md) | Code organisation (client package, priority gate, coordinators per device and per paired device, trigger log poller, repairs, config flow, diagnostics), data flow, test harness, extension guide, entity map |

## Keeping it accurate

- The code is the truth for what the integration does. A change of behaviour
  updates the matching document in the same commit.
- A fact learned from a device (diagnostics file, debug log) goes into the
  document of its device type, with the models and firmware versions it was
  seen on.
- Facts are written in our own words: never paste third-party code, comments
  or device dumps, and never write a real identifier.
