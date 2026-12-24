[![Marketplace Custom](https://img.shields.io/badge/Marketplace-Custom-orange?style=flat&logo=homeassistant&logoSize=auto)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=svalsemey&repository=hassio-tapo-kasa&category=integration)
[![Validate](https://github.com/svalsemey/hassio-tapo-kasa/actions/workflows/validate.yml/badge.svg)](https://github.com/svalsemey/hassio-tapo-kasa/actions/workflows/validate.yml)
[![Total Downloads](https://img.shields.io/github/downloads/svalsemey/hassio-tapo-kasa/total.svg)](https://github.com/svalsemey/hassio-tapo-kasa/releases)
[![Latest Release Downloads](https://img.shields.io/github/downloads/svalsemey/hassio-tapo-kasa/latest/total.svg)](https://github.com/svalsemey/hassio-tapo-kasa/releases/latest)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-orange?logo=buy-me-a-coffee)](https://www.buymeacoffee.com/sebastien_valsemey)

# Tapo / Kasa for Home Assistant

Integration for TP-Link Tapo cameras, doorbells and chimes, and for the Tapo and Kasa hubs with the cameras, sensors, buttons, switches and radiator valves paired with them.
It talks to the devices on the local network only, through its own asynchronous client: video streams, stills, detections pushed over ONVIF, doorbell rings, recordings of the memory card, the speaker, the pan and tilt motor, the sensors and buttons of the hubs, the radiator valves and the settings of the Tapo app, without going through the TP-Link cloud.

> Community project — not affiliated with or endorsed by TP-Link.

## Use cases

Tapo cameras and doorbells watch the home and its surroundings, Tapo and Kasa hubs gather battery sensors, buttons and radiator valves spread around the home, and the Tapo app keeps their settings. With this integration, Home Assistant can:

- Show the live view of every camera on the dashboards, next to the rest of the home, and record clips with the camera actions of Home Assistant.
- React to what the cameras detect: a person in the driveway, a vehicle, a pet, a package left at the door, a line crossed, or someone tampering with a camera.
- Send a notification with a picture when someone rings the doorbell, and greet or warn the visitor through the speaker of the camera.
- Turn the lights of a room on, off or brighter with a Tapo button or remote dimmer placed anywhere, without wiring.
- Warn the household at once of a water leak, a door left open or motion in an empty house, and sound the siren of the hub.
- Heat each room with the radiator valves following the schedules and the presence known to Home Assistant.
- Mask the cameras indoors with privacy mode while the household is at home, and unmask them when everybody leaves.
- Point a pan and tilt camera at a preset when a door opens, and change the recording schedule of the memory card when the house is empty.
- Browse and play the recordings of the memory cards from the media browser.
- See each camera once, even one paired with a camera hub: added on its own for everything it offers directly, it leaves the entry of the hub, and goes back to it when its own entry is deleted.
- Keep the firmware of the devices up to date, follow the state of their memory card, battery and signal, and keep the clock of cameras and smart hubs that are kept off the internet in step.

Ready-to-use automations are given in [Examples](#examples).

## Features

- Native config flow: the device is identified from its address alone, before any credential is asked for, and only the account it logs in with is requested
- Every login scheme of the current firmware, including the SPAKE2+ login of the most recent ones, learned again by itself when a firmware update changes it
- Automatic discovery through DHCP: new devices are offered for setup, and entries follow their device when its IP address changes
- One entry per device; a hub entry also covers the devices paired with the hub, which appear and disappear with their pairing, without a reload
- One device in Home Assistant per product: a camera or doorbell paired with a hub can also be added on its own, by its address, and is then reached directly with everything it offers that way instead of through the hub; the hub takes it back, with its former device and entities, once that entry is deleted or disabled, all without a reload
- Pairing of new devices with a hub, and unpairing of a device, from Home Assistant
- Optional camera account for the video streams and the detections, which can be added, changed or removed later without setting the device up again
- Reauthentication when the device refuses the stored credentials, and reconfiguration of the address and of the camera account
- Detections pushed by the device over ONVIF (motion, person, vehicle, pet, line crossing, intrusion, tamper, package), with a repair issue explaining why when they cannot be received
- Doorbell rings received as they are announced on the local network, and also learned from the last alarm of the doorbell
- Presses and turns of the buttons and remote dimmers, and the alerts of the sensors paired with a hub, as event entities read from the trigger logs of the hub, each fired once
- Motion, contact, water leak, temperature and humidity sensors, battery light switches and radiator valves paired with a hub, the valves as thermostats
- High and standard definition streams of each lens, stills from the media service of the device for the cameras that serve no stream
- Recordings of the memory card in the media browser, converted to MP4 on demand and kept in a bounded cache
- Speaker of the cameras and doorbells as a media player: media, text-to-speech and announcements
- Pan and tilt moves, presets and patrols, alarm and siren, lamps, detection settings, recording schedule, firmware updates with progress, for the hubs and the devices paired with them too
- Optional synchronisation of the device clock with Home Assistant, for devices kept off the internet
- Repair issues when a device turns local applications away, changes its login scheme, suspends its logins, stays unreachable, or has a memory card that needs attention
- Diagnostics download with credentials, addresses, identifiers, names and location masked
- Removal of the devices an entry no longer reports
- Translations in 27 languages
- iot_class: local_polling, with local push for the detections and the doorbell rings

## Supported devices

The integration drives the devices that speak the current local protocol of the Tapo cameras, the Tapo chimes, and the Tapo and Kasa hubs with the devices paired with them. The models below are examples of each family; any device of a family is expected to work the same way, each getting the entities of the settings it reports.

| Family | Examples | What it gets |
|---|---|---|
| Cameras on mains power, Wi-Fi or Ethernet | C100 (fixed), C225 (pan and tilt), C246D (dual lens) | With the camera account: high and standard definition streams of each lens, detections, clock synchronisation. Always: stills, speaker, settings, alarm, lamps, pan and tilt, recordings of the memory card, firmware updates |
| Wired doorbells | D225 | As a camera, plus the ring event, package detection and quick responses |
| Battery cameras and doorbells reached directly | | Stills, settings, alarm, firmware updates and, for a doorbell, the ring event. No stream and no detection: they sleep between their own detections |
| Camera hubs | H200, H500 | The hub itself (siren, memory card, settings, firmware updates, pairing); the battery cameras and doorbells of its child list, as an H200 lists them, which get stills, speaker, settings, lamps, alarm, recordings of the memory card of the hub and firmware updates through the hub; the cameras and doorbells it lists apart from its child list, as an H500 lists its cameras, which only get the three diagnostic binary sensors of that list (see [Known limitations](#known-limitations)); and the sensors, buttons, switches and valves paired with it, as listed below. A camera or doorbell added on its own as well is left to its own entry (see [Configuration](#configuration)) |
| Smart hubs | Tapo H100, Kasa KH100 | The hub itself (siren, status LED, firmware updates, clock, pairing) and the sensors, buttons, switches and valves paired with it, as listed below |
| Smart hub with infrared remotes | Tapo H110 | As a smart hub, for the devices paired over its radio; its infrared remotes are left out (see below) |
| Chimes | D100C | Ring on demand, ringtone, volume and duration of each paired doorbell, firmware versions, automatic updates, cloud connection, device time |

Kasa cameras of the current generation, which speak the same protocol as the Tapo cameras, are handled as cameras; none has been tried.

### Devices paired with a hub

These battery devices talk to their hub over a low-power radio, and the hub relays everything Home Assistant reads or writes. Each one is a device of its own in Home Assistant, linked to its hub.

| Family | Examples | What it gets |
|---|---|---|
| Motion sensors | T100 | Motion, motion events |
| Contact sensors | T110 | Open or closed, opening, closing and left-open events |
| Water leak sensors | T300 | Leak, leak status and alarm, time of the last leak, leak events |
| Temperature and humidity sensors | T310, T315 | Temperature, humidity, comfort state and warnings, temperature unit, comfort events |
| Buttons and remote dimmers | S200B (button), S200D (button with a dial) | Single and double presses as events, and the turns of the dial of the S200D with their angle |
| Battery light switches | S210 (one gang), S220 (two gangs) | One device per gang: the switch, its status LED, its usage time, press events |
| Radiator valves | KE100, KE110 | A thermostat, the temperature offset, set point range and child lock, the state of the valve and its next schedule (KE100 from firmware 2.15.0, KE110); the KE110 also measures humidity and reports its boost and hold |
| Other devices of the same radio | | The entities every paired device has: battery, signal, radio noise, firmware updates, restart and unpairing |

Every paired device also gets its low battery warning, its battery level when it reports one, the strength and level of its signal, the noise level of the radio, the interval at which it reports, its connection to the TP-Link cloud, firmware updates, a restart button and an unpairing button, as far as it reports them.

Not supported:

- Tapo and Kasa plugs, bulbs, light strips and Wi-Fi switches: use the TP-Link Smart Home integration of Home Assistant for them.
- The infrared remotes stored in an H110 hub: they get no device and no entity, and are only listed in the diagnostics of the hub.
- Tapo smart locks (DL100, DL110): they are not paired with a hub and need a key issued by the TP-Link cloud.
- The robot vacuums: the config flow reports them as not supported.
- The first generation of Kasa devices: the config flow reports them as not supported.
- The Kasa KH300 hub with its KC300 cameras, and the Kasa KD110 doorbell, which speak another protocol.

### Test status

The integration is a new implementation. Its test suite runs against synthetic answers shaped on a C100, a C225, a C246D, a D225, an H200 and an H500 with cameras, a doorbell or sensors paired, an H100 and a KH100 on each of their login schemes, an H110, a D100C, and every device listed under [Devices paired with a hub](#devices-paired-with-a-hub). The following behaviours have not been confirmed on real hardware yet:

- Whether every model (C100, C225, C246D, D225) accepts its clock being set over ONVIF with the camera account, and refuses a wrong account as such.
- Whether a hub lets two of its cameras use its media service (stills, speaker, recordings) at the same time.
- The timing of the ring announcements (how often a press is repeated, merged here over 2 seconds), whether a hub announces the rings of its doorbells from its own address, and whether a doorbell announces its rings only while a chime or a hub is paired with it.
- Whether the rings are reported in the last alarm of a doorbell under the type `ring` or `doorbell`.
- The shape of the package detection settings, and whether an intrusion detection setting can be read.
- Whether the cameras paired with a hub offer their detections over ONVIF; they are given no detection sensor.
- How often the socket that receives the rings is lost in practice: it is only opened again when an entry is reloaded.
- Whether a clock set in UTC shows the right local time during daylight saving time: the former integration added one hour by default in summer.
- Whether a smart hub answers the reads of several paired devices in one request: the integration tries, and asks for each device on its own from the first refusal.
- Whether a hub hands out its trigger logs by pages of 10 entries, and how it counts from the entry asked for: pages of 5 are asked for an hour after a refusal, and an entry is fired once either way.
- The names under which a temperature and humidity sensor logs its comfort alerts other than *too dry*, and how a turn of the dial of an S200D is logged: an entry of an unknown name fires nothing.
- Whether the comfort deviation of a temperature and humidity sensor is negative below its comfort range: the comfort sensors are disabled by default.
- Whether a smart hub plays its siren once when it is given a duration of 0.
- Whether some camera hub firmware lists a camera with the MAC address of the hub, and whether a camera hub lists a camera under the identifier the camera reports itself, which is the only thing that tells a camera the hub lists with the MAC address of the hub as added on its own, and that names the hub when such a camera is discovered.
- The writes of the LED of the S210 and S220, of the set point range and the child lock of a valve, of the temperature unit of a sensor paired with a camera hub, of the clock of a smart hub, and the restart of a paired device. The set point range and the restart are disabled by default.
- What the next schedule of a valve stands for, how the KE110 reports its boost and hold, and the details of summer mode: these entities are read-only, and disabled by default.
- The devices paired with an H110 on every firmware, the child lists of an H500 beyond the shapes known, and the SPAKE2+ login of the H100 on firmware 1.7.10.
- Whether a camera hub refuses the read of the cameras it lists apart as a request it does not know on some firmware, and answers it later on the same firmware: such a hub is only asked again once the entry is reloaded or the firmware of the hub changes.
- How a hub takes the devices its pairing search found, and which device families a camera hub searches for.
- How soon a hub lists a device as offline once it stopped answering.

Reports from owners of these devices are welcome, with the diagnostics attached: see the checklist under [Troubleshooting](#troubleshooting).

## Requirements

- Home Assistant 2026.11.0 or later
- The device on the same local network as Home Assistant, reachable on the ports below
- For cameras, doorbells and hubs: **Third-party compatibility** enabled in the Tapo app, under **Me → Third-Party Services → Third-Party Compatibility** (**Me → Tapo Lab** on older app versions)
- The password of the TP-Link account the device is registered to (for a chime or a smart hub, its e-mail address too)
- Optional, for the video streams, the detections and the clock synchronisation of a camera or doorbell on mains power: a **camera account**, created in the Tapo app in the settings of the device under **Advanced settings → Camera account**. It is separate from the TP-Link account.
- FFmpeg, for the speaker and the recordings: included in Home Assistant OS and in the container image, to be installed on a Home Assistant Core installation
- defusedxml >=0.7.1 (installed automatically by Home Assistant)

Ports used on the local network (never open them to the internet):

| Port | Direction | Used for | Devices |
|---|---|---|---|
| UDP 20002, 20004 | Home Assistant → device | Identification of the device, without credentials | All |
| TCP 443 | Home Assistant → device | Control (HTTPS) | Cameras, doorbells, camera hubs |
| TCP 80 or 4433 | Home Assistant → device | Control | Chimes, smart hubs |
| TCP 8800 | Home Assistant → device | Stills, recordings, speaker | Cameras, doorbells, camera hubs |
| TCP 554 | Home Assistant → device | Video streams (RTSP), with the camera account | Cameras and doorbells on mains power |
| TCP 2020 | Home Assistant → device | Detections and clock (ONVIF), with the camera account | Cameras and doorbells on mains power |
| UDP 20005 | device → Home Assistant | Doorbell rings | Doorbells, hubs with doorbells |

The devices paired with a hub need nothing more: Home Assistant only talks to their hub.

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

The same holds for a hub already set up in another integration: remove it there before adding it here (see [Known limitations](#known-limitations)).

## Configuration

Add each device from **Settings → Devices & services → Add integration → Tapo / Kasa**, or with this link:

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tapo_kasa)

A device paired with a hub comes with the entry of its hub: a sensor, button, switch or valve is only reached through it. A camera or doorbell paired with a hub that is also on the network can be added on its own as well, by its address or from its discovery, and Home Assistant still shows it once:

- Its own entry reaches it directly, with everything it offers that way, as listed under [Supported devices](#supported-devices): a camera on mains power gets its streams and detections with the camera account.
- The hub entry no longer shows it: its device and its entities through the hub are removed, and the hub sends it nothing, while the camera stays paired with the hub, which keeps listing it. What only the hub offers for it, such as the recordings it keeps on the memory card of the hub or the three settings the hub lists for a camera listed apart, is no longer shown, apart from the diagnostics of the hub.
- This holds whatever the state of its own entry: set up, waiting for the device or failing, and for a camera that the hub does not list at the moment, as while no list of the hub read in full since the entry connected to it holds the camera: its child list has not been read in full since then, or the hub has refused, held back or cut short every read of the list of the cameras it lists apart since then. Its device through the hub is removed all the same. Once that entry is deleted or disabled, the hub shows the camera again, with the device and the entities it had, their settings included: at once when the latest list of the camera that the hub answered in full since the entry connected to it holds the camera, even while later reads of that list fail or come cut short, and otherwise once a list of the hub read in full holds it again.
- The camera is recognised by the MAC address the hub lists it with, or by the identifier the camera reports itself, which its own entry stores when it is added, reauthenticated or given a new address. The identifier tells apart a camera that the hub lists with the MAC address of the hub itself, as some camera hub firmware may do.

To add several devices, add the integration once per device.

Step overview:

1. **Add a TP-Link device**
   - **Host**: IP address or hostname of the device on your network.
   - **Port**: leave empty to let the integration find it. Only needed for a device reached through a forwarded port.
   - The device is then identified, without any credential, while a progress screen is shown: the integration learns how it logs in and, on the local network, its MAC address, which identifies the entry. A device that already has an entry stops the flow, and its entry takes the new address.
2. **TP-Link account**, for a camera, a doorbell or a camera hub (H200, H500)
   - **Password**: password of the TP-Link account the device is registered to, the one you sign in to the Tapo app with. The device is controlled locally as its administrator; the password is only sent to the device, never to the cloud.
3. **TP-Link account**, for a chime or a smart hub (H100, H110, KH100)
   - **Email**: e-mail address of the TP-Link account, written exactly as in the Tapo app.
   - **Password**: password of the TP-Link account.
4. **Camera account**, for a camera or a doorbell on mains power only
   - **Username** and **Password** of the camera account created in the Tapo app. They are checked by opening the standard definition stream of the device.
   - Leave both fields empty to set the device up without streams and detections; the account can be added later.

Each submitted form logs in to the device exactly once: devices suspend logins for a while after a few refused attempts (see [Troubleshooting](#troubleshooting)). Errors are shown on the form so the input can be corrected.

Automatic discovery:

- Home Assistant's DHCP discovery recognises the host names the devices announce, which start with their model: followed by the end of their MAC address for the cameras (C…, TC…), the doorbells and chimes (D…, TD…) and the camera hubs (H200, H500). The smart hubs announce their model alone or followed by more text, as devices of other makers do, so their host name only counts together with the TP-Link range of MAC addresses of their line: `3C:52:A1` for the Tapo hubs (H100, H110) and `F0:A7:31` for the Kasa hub (KH100). A device that is not configured yet is identified and shown under *Discovered* in **Settings → Devices & services**; confirming it continues with the account it logs in with. It can also be ignored. A camera or doorbell that a hub set up here lists is offered all the same, and its confirmation names the hub, which no longer shows the device once it is added. The hub is named before the account is asked for when it lists the device with the MAC address of the device. When it lists the device with another MAC address, as some camera hub firmware may list a camera with the MAC address of the hub, only the identifier the device reports once logged in to tells it: the hub is then named right after the account is accepted, before the device is added.
- No range of MAC addresses is used on its own, since the devices share their ranges with other TP-Link products: a device that announces another host name, or a smart hub in another range, is not discovered, and is added by its address.
- When a configured device, hubs included, shows up at a new IP address, its entry takes the new address and is reloaded; no reconfiguration is needed. A configured device is recognised by its MAC address, whatever host name it announces.

Options (**Settings → Devices & services → Tapo / Kasa → ⚙ Configure**), offered to the entries of cameras and doorbells and to the entries of smart hubs (H100, H110, KH100):

- **Stream transport** (entries with a camera account): how the video streams are carried from the device: TCP (default), UDP, UDP multicast or HTTP. TCP works on every network: change it only when the streams do not play.
- **Synchronize the clock** (off by default): sets the clock of the device to the time of Home Assistant when the entry is set up, then every hour, for a device that is kept off the internet and cannot reach a time server. A camera or doorbell takes the time through ONVIF, which is why it needs the camera account, and keeps its time zone and daylight saving setting. A smart hub takes the time directly, with the offset from UTC and the time zone it last reported.

The entry is reloaded when the options change. Both options of a camera or doorbell need its camera account: without it, **Configure** only tells so. The account is added with **Reconfigure**, except on a battery powered camera or doorbell, which takes none. An entry whose camera account is removed loses its options. The entries of chimes and camera hubs have no options.

Afterwards:

- **Reauthenticate**: offered automatically when the device refuses the stored credentials. Enter the current password of the TP-Link account (and its e-mail address for a chime or a smart hub).
- **Reconfigure** (**⋮ → Reconfigure** on the entry): choose what to change.
  - **Address of the device**: a new host and port. The device is identified again and logged in to with the stored credentials, and must be the device of this entry.
  - **Camera account**: change, add or remove the camera account. The password is never shown again and must be entered each time; both fields left empty remove the account, and the device then has no streams and no detections. This choice is offered for cameras and doorbells on mains power only.
- **Pair new device**: put the new sensor, button, switch or valve in pairing mode, then press the *Pair new device* button of the hub. The device appears with its entities once the hub has paired it, without a reload. A device paired from the Tapo app appears the same way, at the next read of the hub.
- **Unpair device**: the *Unpair device* button of a device paired with a hub, disabled by default, makes the hub forget it; the device then leaves Home Assistant at once.
- **Download diagnostics**: see [Troubleshooting](#troubleshooting).
- **Delete device**: available on the page of a device the entry no longer reports, such as a camera unpaired from its hub, a device that the latest complete list of its hub left out, or a device of a hub whose latest list was not read in full, as from a camera hub that answers without any list once its last device is unpaired. For any other device, the deletion is refused with the reason and what to do instead: see [Removal](#removal).
- **Show a camera through its hub again**: delete or disable the entry the camera was added with on its own. The hub shows it again at once, with its former device, entities and settings, or, for a camera the hub does not list at that moment, once a list of the hub read in full holds it again; after a deletion, its entities get back their entity IDs too, while after a disable the entities of the disabled entry keep theirs, so those of the hub may take new ones.

## Entities

Entities are created for the settings and readings each device reports: a device gets only the ones it supports, a camera paired with a hub that sleeps through the setup gets its entities when it wakes up, and a device paired with a hub after the setup gets its entities at the next read of the hub. Settings are configuration entities, and technical readings are diagnostic entities. Entities marked *No* in the *Enabled* column are disabled by default and can be enabled from the entity settings.

After every change made from Home Assistant, the device is read again: an entity shows what the device reports, not what was asked.

### Binary sensors

Detections of the cameras and doorbells: all of them need the camera account, and exist for the cameras and doorbells on mains power that report the detection. They follow the ONVIF events the device pushes and are unavailable while the subscription to these events does not work. The ONVIF subscription is held only while at least one detection sensor of the device is enabled: disable them all to stop it.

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

Hubs and the devices paired with them: their state comes with every read of the hub.

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| *(device name)* | Motion sensors (T100) | Yes | Motion, as the hub lists it |
| *(device name)* | Contact sensors (T110) | Yes | Door, on while open |
| *(device name)* | Water leak sensors (T300) | Yes | Moisture: on while the sensor reports a leak, off once it reports normal or dried, unknown otherwise |
| Leak alarm | Water leak sensors | No | Whether the sensor sounds its alarm |
| Temperature warning, Humidity warning | Temperature and humidity sensors, KE110 | No | Outside the comfort range set in the Tapo app |
| Double press detection | Buttons | No | Whether the button tells a double press apart, set in the Tapo app; read every hour |
| Valve error | Radiator valves | Yes | |
| Summer mode | Radiator valves with summer mode | No | Set in the Tapo app |
| Boost, Hold | KE110 | No | Read-only |
| External temperature sensor | Radiator valves | No | Whether the valve regulates on another sensor paired with the same hub; read every day |
| Battery low | Paired devices | Yes | |
| Overheated | Smart hubs and chimes that report it | Yes | |
| Cloud connection | Smart hubs, chimes and paired devices that report it | Yes | Whether the device reaches the TP-Link cloud; read every hour |

Cameras and doorbells that a camera hub (H200, H500) lists apart from its child list: their settings come with every read of the hub. A camera added on its own as well has none of them, which then only show in the diagnostics of the hub. What these settings mean has not been confirmed on real hardware.

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Recording to hub storage | Cameras listed apart by a camera hub | No | Whether the camera records to the storage of the hub |
| Continuous recording | Cameras listed apart by a camera hub | No | Whether the hub records the camera around the clock |
| Backup Wi-Fi | Cameras listed apart by a camera hub | No | Whether the camera has a backup Wi-Fi network |

### Buttons

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Restart | Every device reached directly | Yes | |
| Restart | Devices paired with a hub over its radio | No | Relayed by the hub |
| Format SD card | Devices reached directly with a memory card | No | Unavailable while no card is inserted. Also deletes the recordings Home Assistant converted and cached for the entry |
| Pan left, Pan right, Tilt up, Tilt down | Pan and tilt cameras | Yes | Moves by the *Move step*; unavailable while privacy mode is on |
| PTZ calibrate | Pan and tilt cameras | No | Unavailable while privacy mode is on |
| Play chime | Chimes | Yes | Plays the *Ring tone* at the *Ring volume* for the *Ring duration*; without them, the setting of the first paired doorbell |
| Synchronize clock | Cameras and doorbells on mains power with the camera account, smart hubs | No | Sets the clock once, through ONVIF on a camera, whatever the *Synchronize the clock* option says |
| Pair new device | Hubs | Yes | The hub searches for devices in pairing mode, for as long as it announces, about half a minute, and pairs those it finds. A second press while it searches is refused, and so is a press whose search the hub refuses to start, with the reason the hub gives. The outcome of the search is logged |
| Unpair device | Devices paired with a hub over its radio | No | The hub forgets the device, which leaves Home Assistant at once. To use it again, pair it again |

### Cameras

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| *(device name)* | Cameras, doorbells, hub cameras | Yes | High definition stream with the camera account on a device on mains power reached directly; stills from the media service otherwise |
| SD stream | Cameras and doorbells on mains power, with the camera account | No | Standard definition stream |
| Second lens | Dual-lens cameras, with the camera account | Yes | High definition stream of the second lens |
| Second lens SD stream | Dual-lens cameras, with the camera account | No | |

Turning a camera off switches privacy mode on, which masks the lens, and turning it on switches privacy mode off. Enabling or disabling motion detection on a camera writes the motion detection setting of the device. The streams are played by the stream integration of Home Assistant, which also offers them to a WebRTC provider such as go2rtc when one is set up. A battery device is asked for a still no more often than it is read, since each still wakes it up.

### Climate

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| *(device name)* | Radiator valves (KE100, KE110) | Yes | Heat or off, target temperature, current temperature, and current humidity on the KE110 |

- The valve heats or is off. Off is the frost protection of the valve, which only keeps the room from freezing; a valve in summer mode, which leaves the radiator alone, shows as off too, and refuses to heat until summer mode is turned off in the Tapo app.
- The action shows heating while the valve says it heats, off in the off mode, and idle otherwise.
- Temperatures are in the unit the valve is set to, which Home Assistant converts for display. The target moves by half degrees on recent firmware, by whole degrees otherwise, within the range of the valve (see *Minimum temperature* and *Maximum temperature*).
- Setting the target temperature leaves the mode as it is, unless the action gives a mode too: both are then sent in one request.
- There are no presets, and no separate frost protection switch: the off mode is that setting.
- The thermostat is unavailable while the valve does not report its unit, its range or its target, since no target could be set right.
- A write is never sent twice: when the hub reports a failure, it is read again at once, and the failure is only shown when what the hub lists does not tell that the write took effect.

### Events

| Entity | Devices | Enabled | Event types |
|---|---|---|---|
| Doorbell | Doorbells, reached directly or paired with a hub | Yes | `ring` |
| *(device name)* | Buttons (S200B) and remote dimmers (S200D) | Yes | `single_press`, `double_press`, and on the S200D `rotate_clockwise` and `rotate_counterclockwise`, with the angle of the turn in degrees in the `degrees` attribute |
| Motion | Motion sensors (T100) | No | `motion` |
| Contact | Contact sensors (T110) | No | `opened`, `closed`, `left_open` |
| Leak | Water leak sensors (T300) | No | `leak_detected`, `leak_cleared` |
| Comfort | Temperature and humidity sensors (T310, T315) | No | `too_dry`, `too_humid`, `too_hot`, `too_cold` |
| Press | Battery light switches (S210, S220) | No | `turned_on`, `turned_off`: a press on the switch, with the state it set |

The devices paired with a hub push nothing: their presses and alerts land in a log the hub keeps for each of them, which the integration reads every few seconds for the event entities that are enabled (see [Data updates](#data-updates)). Only the buttons are enabled by default: the state of the sensors already comes with every read of the hub, and every enabled event entity costs reads. A button reports double presses only while its *Double press detection* is on in the Tapo app.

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
| Siren volume | Cameras, doorbells and hub cameras that report it, camera hubs | Yes | 1–10 |
| Siren duration | Cameras, doorbells and hub cameras that report it, hubs | Yes | Seconds: 1–6000 on camera hubs, 1–600 on smart hubs |
| Move step | Pan and tilt cameras | Yes | 5–120; kept by Home Assistant for the move buttons, nothing is sent to the device |
| Doorbell *N* volume | Chimes, one per paired doorbell | Yes | 1–15 |
| Doorbell *N* duration | Chimes, one per paired doorbell | Yes | 0 or 5–30 seconds |
| Ring volume | Chimes | Yes | 1–15; kept by Home Assistant for *Play chime* |
| Ring duration | Chimes | Yes | 0–30 seconds; kept by Home Assistant for *Play chime* |
| Temperature offset | Radiator valves | Yes | −10 to 10, in the unit of the valve; corrects what the valve measures |
| Minimum temperature, Maximum temperature | Radiator valves | No | Range of the target temperature, each end stopping at the other |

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
| Siren volume | Smart hubs | Yes | Mute, low, normal, high |
| LED mode | Smart hubs | Yes | Always on, always off, off at night |
| Temperature unit | Temperature and humidity sensors | Yes | Celsius, Fahrenheit; the unit the sensor reports its temperature in |
| Motion, Person, Vehicle, Pet detection sensitivity | Devices with the detection | Yes | Low, medium, high |
| Baby cry, Dog bark, Cat meow, Glass break detection sensitivity | Devices with the detection | Yes | Low, medium, high |
| Tamper detection sensitivity | Devices with tamper detection | No | Low, medium, high |
| Preset | Pan and tilt cameras | Yes | Moves to the preset picked; shows no current option. Presets that share a name are each followed by their identifier. Unavailable while privacy mode is on or without presets |
| Patrol | Pan and tilt cameras | Yes | Starts a horizontal or vertical patrol, or stops it; shows no current option |
| Spotlight duration | Cameras and doorbells with a white lamp | Yes | 5, 10, 15 or 30 minutes |
| Quick response | Doorbells | Yes | Plays the message picked; shows no current option |
| Lens linkage | Dual-lens cameras | Yes | Off, continuous, fixed view |
| Automatic reboot time | Devices with an automatic reboot | No | |
| Time zone | Cameras, doorbells, camera hubs, hub cameras | No | |
| Doorbell *N* ringtone | Chimes, one per paired doorbell | Yes | |
| Ring tone | Chimes | Yes | Kept by Home Assistant for *Play chime*, nothing is sent to the device |

### Sensors

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Battery | Battery devices, paired devices that report a level | Yes | |
| Signal strength | Cameras, doorbells, hub cameras, chimes, smart hubs, paired devices | No | dBm |
| Signal level | Cameras and doorbells reached directly, chimes, smart hubs, paired devices | Yes | Bars |
| Link type | Cameras, doorbells, camera hubs reached directly | Yes | Wi-Fi, Ethernet |
| SSID | Cameras and doorbells reached directly, chimes, smart hubs | No | Name of the Wi-Fi network |
| IP address | Devices reached directly | No | |
| Device time | Cameras, doorbells, camera hubs, hub cameras, chimes | No | Clock of the device |
| Clock offset | Smart hubs | No | Seconds the clock of the hub is ahead of Home Assistant, negative when behind |
| Memory usage | Smart hubs | No | % |
| Alarm source | Smart hubs | No | What set off the siren of the hub |
| SD card status | Devices with a memory card | Yes | Normal, no card |
| SD card total space, SD card free space | Devices with a memory card | No | |
| SD card usage | Devices with a memory card | Yes | % |
| Oldest recording | Devices with a memory card | No | Start of the oldest recording kept |
| Last automatic reboot | Devices with an automatic reboot | Yes | |
| Last alert | Cameras, doorbells, hub cameras | Yes | Time of the last detection, read at each refresh |
| Temperature | Temperature and humidity sensors, radiator valves | Yes | In the unit the device is set to; unavailable while it does not report it |
| Humidity | Temperature and humidity sensors, KE110 | Yes | % |
| Temperature comfort, Humidity comfort | Temperature and humidity sensors, KE110 | No | Too cold, comfortable, too hot; too dry, comfortable, too humid |
| Temperature comfort deviation | Temperature and humidity sensors, KE110 | No | How far the temperature is from the comfort range |
| Leak status | Water leak sensors | No | Normal, water leak, dried |
| Last leak | Water leak sensors | Yes | Time of the last leak |
| Usage today, Usage past 7 days, Usage past 30 days | Battery light switches | No | Minutes the light was on; read every 10 minutes |
| Valve state | Radiator valves | No | Error, calibrating, summer mode, hold, heating, idle |
| Boost end, Hold end | KE110 | No | End of the boost or of the hold, unknown once passed; read every 10 minutes |
| Next schedule | KE100 (firmware 2.15.0 or later), KE110 | No | Next change of the schedule of the valve, unknown once passed; read every 10 minutes |
| Humidity offset | KE110 | No | Correction applied to the humidity measured; read-only |
| Radio noise level | Paired devices | No | dBm, noise the radio of the device hears |
| Report interval | Paired sensors | No | Seconds between two reports of the sensor to its hub |

### Sirens

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Siren | Cameras, doorbells and hub cameras with an alarm, hubs | Yes | Its sound, volume and duration are the settings shown by the selects and numbers |

- The siren of a smart hub takes a tone, a volume level and a duration in seconds (0 to 600, 0 playing the sound once) when it is turned on, which the hub plays without storing them. The volume level maps to mute (0), low (up to a third), normal (up to two thirds) and high. Those not given are the settings the hub stores, sent with the play request rather than left to the hub; a hub that lists no sounds, or stores none it lists, is sent none and plays the one it picks. A duration is always sent, so that a lost stop request cannot leave the hub sounding for ever.
- The siren of a camera hub takes a tone, a volume level (a level of 0 is refused, the hub sounding at least at 1 on its scale of 10) and a duration of 1 to 6000 seconds, which become the stored settings of the siren before it starts.
- The siren of a camera takes no parameter: it plays the alarm settings of the camera. Some cameras do not report whether their alarm is sounding: their siren shows an assumed state, and is started or stopped by the first order the camera accepts among a manual alarm order, in either of its two forms, the alarm status, and the preview of the alarm sound. An order the camera refuses as unsupported is not sent to it again until its firmware changes or the entry is reloaded.

### Switches

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| *(device name)* | Battery light switches (S210, S220) | Yes | The light, one device per gang |
| Privacy mode | Cameras, doorbells, hub cameras | Yes | Masks the lens |
| Privacy zones | Cameras, doorbells | Yes | |
| LED | Every device reached directly but the smart hubs, which have *LED mode*; battery light switches | Yes | Status light |
| Child lock | Radiator valves | Yes | Locks the controls of the valve |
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
| Firmware | Every device | Yes | Installation with progress and release notes on cameras, doorbells, hubs, hub cameras and the devices paired with a hub over its radio; version and download progress only on chimes |

- Cameras, doorbells, camera hubs and hub cameras: while the entity is enabled, it asks the device to check for new firmware with the TP-Link cloud once a day, the first time a few minutes after Home Assistant starts.
- Smart hubs and the devices paired with them: the firmware offer is read once a day and the state of its download every hour. The entity shows whether the firmware is downloading, installing or waiting for the hub to pass it on to the device, and translates the reason of a failure.
- Every device: **Check for updates** in **Settings → System → Updates**, or the `homeassistant.update_entity` action on the entity, checks at once. A smart hub or a device paired with it is then given up to 10 seconds to answer, where the daily read gives it 4, which a hub that looks the offer up in the TP-Link cloud can need. A check asked for this way that cannot be sent, during an installation or while the device is out of reach, that the device refuses or that it does not answer in time is logged as an error with its reason, whereas a failed daily check or read leaves the offer as it is. After an installation, the offer is checked again: at once on a device paired with a hub, and on a device reached directly by its reloaded entry, a few minutes after the device reported the new firmware (see [Data updates](#data-updates)).
- The checks of a hub and of the devices paired with it, which **Check for updates** asks for all at once, are sent one after the other, and so are the daily checks of a camera hub and of its cameras. Between two checks, the regular read of the hub and the read of the events of its devices go first: however many devices the hub pairs, their states and events are held up by one check at most, and a press or an alert is not lost for being read too late.
- An offer that is not newer than the installed firmware is not offered for installation. A battery device refuses to update on a low battery.
- An installation is followed for at most 30 minutes. A battery device paired with a hub gets its firmware when it wakes up, which may be later: the installation then ends without an error, and the new version shows once the device reports it.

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

The devices paired with a hub need no action of their own: the standard actions of Home Assistant drive them, such as `climate.set_temperature` for a valve or `siren.turn_on` for a hub.

## Examples

The examples use the entity IDs created for a doorbell named *Front door*, a pan and tilt camera named *Living room camera*, a camera named *Driveway camera*, a hub named *Hallway hub*, an S200D remote dimmer named *Lounge dial*, a T300 water leak sensor named *Laundry leak* and a KE100 radiator valve named *Office radiator* in the Tapo app, a light named *Lounge*, and a phone registered with the Home Assistant Companion app as *My phone*; replace them with your own, listed in **Settings → Devices & services → Entities**.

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

### Control a light with a remote dimmer

Toggle the lounge light with a press of the dial, set it to full brightness with a double press, and dim it up or down by turning the dial, by 10 % for each step of 30 degrees.

- **Trigger**: *Lounge dial* receives an event
- **Action**: depending on the event type, toggle *Lounge*, set it to full brightness, or change its brightness by the angle of the turn

Double presses are reported only while *Double press detection* is on for the button in the Tapo app.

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

### Heat the office on working days

Heat the office to 20 °C on working days during working hours, and keep it at 16 °C otherwise. Turn the schedule of the valve off in the Tapo app, or it changes the target too.

- **Triggers**: at 07:30 and at 18:30
- **Condition**: it is a working day
- **Action**: Climate: Set target temperature of *Office radiator*, in heat mode, to 20 °C in the morning and 16 °C in the evening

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

- Devices are polled: every 30 seconds for a device on mains power, every 10 minutes for a battery device, so that it can sleep between reads. A hub that relays for sensors, buttons, switches or valves is read every 5 seconds, since it alone reports their state, which they send it every 8 to 60 seconds (their *Report interval*): every smart hub is, and a camera hub as soon as one such device is paired with it.
- The cameras paired with a hub are read on their own schedule through the connection of the hub, one after the other, after the regular reads of the hub. Each of their reads is given up to 10 seconds, since the hub may have to wake a battery camera before it answers. Once the camera answered, a scheduled read is left for its next refresh while the hub is busy with another read it relays or with one of its own hourly or daily reads, so that the regular reads of the hub stay on time; a read that must come at once, after a change made from Home Assistant or a ring the hub announces, waits for its turn instead. The sensors, buttons, switches and valves take their state from each read of their hub. The hub also relays the few reads they answer themselves: the usage of a switch, the boost and hold of a KE110 and the next schedule of a valve every 10 minutes (a valve is asked once whether it reports them, then only while one of their entities is enabled), the cloud connection, the double press setting and the firmware download every hour, the firmware offer and the temperature source of a valve every day.
- Each device, reached directly or through its hub, is only asked again for a reading or a setting while an enabled entity shows it, or while something else uses it, since every read costs a request and wakes a battery device: the privacy mode that makes entities unavailable, the capabilities, sounds and settings that decide what the entities offer, the last alarm of a doorbell, the memory card and its repair issue, the presets and the recording plan of the actions, the microphone settings the recordings are converted with, and the clock of a hub. A read is still sent until it answered once, so that the entities it brings are created, and again after a new firmware or new capabilities until it answers once more, since they can bring new settings; an entity you enable is read from the reload of the entry that Home Assistant makes then.
- At each of its reads, a hub tells which of its devices it reaches: a device reported offline becomes unavailable at once, without waiting for its own read, and this is logged once at info level each way.
- The devices paired with a hub follow its pairing, without a reload: a device newly listed by the hub gets its device and entities at once; a device is removed once it is missing from 3 complete lists of the hub in a row, and at once when it is unpaired with its *Unpair device* button, unless the hub still lists it afterwards, as when it ignored the request or the device was paired again: it then leaves like any other device. A list the hub cuts short never removes a device, and neither does an answer without the list, which some hubs give whether or not devices are paired with them; such a device can be deleted from its page meanwhile, and comes back if a complete list of the hub holds it again.
- A device the hub lists with an entry it cannot read, such as a name, a model or a status of an unexpected type, keeps what it showed for that list and is not counted missing, and the diagnostics of the hub list it among the devices skipped. After 3 such lists in a row, a sensor, button, switch or valve, or a camera listed apart, becomes unavailable rather than show readings that no longer come, until the hub lists it with an entry that can be read. A device listed for the first time with such an entry is added once its entry can be read.
- The cameras and doorbells a camera hub lists apart from its child list are read with the hub, through one read of that list after the regular reads of the hub at each of its reads; nothing is read from the cameras themselves. They come and go by the same rules as the devices of the child list, and are within reach while the hub lists them. The entry keeps a record of them, so that one removed from the hub while Home Assistant was stopped leaves once 3 complete lists of these cameras missed it, even on a hub that never answers its child list in full, as an H500 does. A hub that refuses that read as a request it does not know, the method or its parameters, before it answered the list since the entry connected to it, does not have that list: it is not asked for it again until the entry connects to it anew, at a restart of Home Assistant, a reload of the entry or a new firmware of the hub, which reloads the entry. Meanwhile no camera listed apart is added, those the hub listed before are unavailable, and their devices stay until you delete them from their page or another entry holds them; the refusal is only logged once, at debug level. A hub that refuses that read in any other way, such a refusal after it answered the list since the connection included, answers the whole request with a code of a lost session even once the read was sent again on a new session, answers it without the section of these cameras or with something other than a list in it, does not answer it within the time limit of slow reads or loses the connection on it is asked again as any refused read below, and at each new connection, in case it answers later, which has not been confirmed on real hardware. Meanwhile no camera listed apart is added or removed: on a connection that read the list in full before, those the hub listed keep their device and their entities, showing what the hub last said of them; on a connection that has not read it in full yet, as after a restart whose reads of the list all failed or came cut short so far, they keep their device, with their entities unavailable, until the hub answers the list in full. Either way they can be deleted from their page, and their device leaves when another entry holds them.
- A camera or doorbell paired with a hub that is added on its own is read by its own entry only: the hub sends it nothing while that entry exists and is not disabled, whatever its state, and goes on listing it. The hub follows the entries as they are added, set up, unloaded, disabled, enabled, updated or deleted, at once and without a reload, and checks them again at each of its reads.
- At most 64 devices new to Home Assistant are added to an entry within 24 hours, at its setup or later, as many as a hub pairs: Home Assistant keeps a record of every device it removes for as long as the entry exists, so a hub whose list kept naming new devices, as a faulty one could, would otherwise fill its registries. Beyond that, a warning is logged and the devices wait until earlier ones are 24 hours old. The devices Home Assistant already knows, such as those a reload sets up again, never wait.
- The presses and alerts of the devices paired with a hub are read from the logs the hub keeps for them, only for the devices whose event entity is enabled. The logs are read in cycles: the next one comes after three times the time the last one took, between 1 and 5 seconds. A cycle that fails doubles the pause, up to 30 seconds. The logs of several devices travel in one request while the hub accepts it; otherwise each device without a button is read every 15 seconds. A button paired with a camera hub whose log stays empty, as some firmware keeps it, is read every 30 seconds once 10 reads in a row found nothing. A device whose read is refused waits twice as long at each refusal in a row, up to 30 seconds.
- The detections of a camera or doorbell with the camera account are pushed by the device: while at least one detection sensor of the device is enabled, the integration holds an ONVIF pull-point subscription, renews it before it expires, and subscribes again after a failure, waiting from 10 seconds up to 10 minutes between attempts. After 5 failures in a row, a repair issue explains why (see [Troubleshooting](#troubleshooting)).
- Doorbell rings are announced by the doorbell, or by the hub it is paired with, on UDP port 20005, where a single listener of Home Assistant receives them for every entry. Announcements of one device less than 2 seconds apart count as one ring. The last alarm of each doorbell is also read at each refresh, which catches a ring whose announcement was missed.
- A single failed read shortly after a successful one keeps the last readings, so that a passing failure does not make the entities unavailable; the next failure in a row does.
- A read the device refuses is held back for 30 seconds times the number of refusals in a row. After 10 refusals it is given up, and tried again after an hour, then after twice as long at each further refusal, at least once a day. A new firmware tries every read again.
- After each change made from Home Assistant, the device is read again, and once more after a short delay for the settings a device applies late. A siren is read again when its duration has passed.
- A new name, model or firmware version of a device shows on its device page at the next read. A new firmware of the device reached directly, whether Home Assistant, the Tapo app or the device itself installed it, also reloads its entry, once, since the capabilities that decide its reads and its entities are only read when the entry connects to the device: the entities a new firmware brings then appear. The devices paired with a hub need no reload: the hub reads their capabilities again as soon as it lists them with a new firmware. A device that changes its login scheme after a firmware update is identified again and its entry reloaded.
- The firmware entity asks the device to check for new firmware once a day, and on demand. With the *Synchronize the clock* option, the clock of the device is set every hour.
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
- The announcement of a hub tells that one of its doorbells rang, not which one. With several doorbells on one hub, those added on their own included, the ring is given to the doorbell whose last alarm reports it; a doorbell whose firmware does not report its rings there loses the rings announced through the hub. A doorbell added on its own learns the rings its hub announces from its last alarm, at its next read, unless it announces them itself.
- A doorbell is expected to announce its rings on the local network only while a chime or a hub is paired with it; without one, its rings are only learned from its last alarm, at its next read. A sleeping battery doorbell may not update its last alarm, and its rings can then be missed.
- When UDP port 20005 cannot be opened, for example because another program already listens on it, a warning is logged and the rings are only learned when the doorbells are read, up to 30 seconds later (10 minutes for a battery doorbell). A socket lost while running is only opened again when an entry is reloaded.
- A ring announcement can be sent by any device of the local network: treat it as a hint for automations, never as a proof that someone is at the door.
- Cameras accept only a few simultaneous video streams: other viewers, a recorder or the Tapo app use them too.
- The camera account must exist on the device for the streams, the detections and the clock; the integration does not create it.
- A detection sensor follows at most 16 lenses and rules of its device detecting at once, far more than a camera has: beyond that, the one that reported a detection the longest ago is forgotten, and the sensor can turn off while it still detects. One warning in the log tells it.
- The speaker plays one media at a time and cannot queue media. Two-way audio from the browser is not available.
- Recordings are converted on demand: the first playback of a recording waits for its download. The cache keeps the converted files for 3 days after their last use, within 1 GiB in total.
- The settings of a dual-lens camera are written for its main lens, which stands for the device.
- The camera entities have no state attributes: presets are offered by the *Preset* select, the recording schedule and the device clock are only shown in the Tapo app, and the location of a device is not exposed, so it does not appear on the map.
- A device whose firmware goes back below the secure camera login is refused: the integration never lowers the login generation it knows of a device, since the older login sends the password in a form that can be replayed. Reauthentication does not identify the device again: remove the device and add it again.
- The TP-Link Smart Home integration of Home Assistant also discovers and controls Tapo cameras, hubs and doorbells: set each device up in only one of the two integrations, or ignore its discovery there. A device set up in both is reported by a warning in the log.
- A hub accepts few sessions: another program that logs in to it locally with the same account, such as the TP-Link Smart Home integration or another custom integration for Tapo devices, can end the session of this integration every few seconds. The integration logs in again at its next read, never sends a write twice and never fires an event twice, but its entities can become unavailable meanwhile. Set each hub up in one integration only.
- The cameras and doorbells a camera hub lists apart from its child list, as an H500 lists its cameras, get no stream, no still, no settings and no ring through the hub, since the hub relays no request to them: they only get the three diagnostic binary sensors of that list. Add such a camera on its own, by its address, for everything it offers directly: the hub then no longer shows it. Which firmware lists these cameras, and what their entries mean, have not been confirmed on real hardware.
- A camera that moves between the child list of a camera hub and the list of the cameras it lists apart is set up again: once a complete child list adopts it, or once 3 complete child lists in a row missed it, its device and entities go at one read of the hub and come back at the next under the same identifiers, with the entities of the list that now holds it.
- The devices paired with a hub get the identity of a device of its entry: a device paired again with another hub becomes a new device in Home Assistant, with new entity IDs, and leaves the entry of its former hub once that hub no longer lists it.
- On a camera hub set up before the integration handled the sensors, buttons, switches and valves, those paired with it appear as new devices, with new entities, after the update.
- The events of the devices paired with a hub are read from the logs the hub keeps, a few seconds after they happen:
  - What a log held before its event entity was enabled, before Home Assistant started, before the entry was reloaded, or before the hub listed again a device it had left out of its child list, is never fired: presses made while Home Assistant was stopped are lost, not replayed, and so are those made while the hub did not list the device, which may have been paired anew meanwhile. A device the hub lists as out of reach keeps its log: what the log gets meanwhile is fired once the device is back within reach.
  - An entry older than 2 minutes by the clock of the hub when it would be fired is dropped, so that a press read late, after an outage, does not start an automation. The hub stamps its entries by its own clock, so a clock that is merely wrong does not drop presses; when an entry looks that old, the time of the hub is read again first if the integration last noted it over a minute ago, so that a hub that restarted or had its clock set keeps its presses. A press is dropped by mistake only when that read of the time fails, which is logged. The *Clock offset* sensor of the hub shows how far its clock is from Home Assistant, and its *Synchronize clock* button or the *Synchronize the clock* option sets it.
  - At most 50 new entries of one device are fired in one cycle: older ones are dropped, with a warning in the log.
  - The low battery entries of the logs fire no event: the *Battery low* sensor shows the battery state.
  - Some firmware of the camera hubs keeps the log of an S200B button empty whatever the presses: such a button then fires no event.
- Device triggers are not offered: the event entities give every press and alert as an event type, which automations trigger on (see [Examples](#examples)).
- The firmware of a battery device paired with a hub is passed on by the hub when the device wakes up, which can take long: the installation started from Home Assistant may end before the device runs the new version.
- Summer mode, the schedules, the window and early start settings, the boost and the hold of the radiator valves are only set in the Tapo app: the integration shows summer mode, boost and hold, and does not expose the schedules. A schedule of the valve keeps changing its target besides the automations of Home Assistant.
- The writes not yet confirmed on real devices, the set point range of a valve and the restart of a paired device, are disabled by default, and so are the comfort sensors, whose sign below the comfort range is not confirmed.
- The infrared remotes of an H110 hub get no entity. A device paired with a hub whose family the integration does not know yet only gets the entities every paired device has.
- A hub may keep listing a device as within reach for a while after it stopped answering, for example once its battery is flat: the *Battery low* sensor gives the earlier warning.
- A preset name made of digits only is refused, since digits designate a preset by its identifier.
- The ringtone settings of a chime are offered for at most 32 of the doorbells it lists as paired, each once: an entry that is not a MAC address is ignored, and a longer list is noted once in the debug log.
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

- Communication stays within your local network. The integration never contacts the TP-Link cloud, and works with devices kept off the internet. The only requests that make a device contact the cloud are the firmware checks of the firmware entity: the daily check of a camera, a doorbell or a camera hub, and the daily read of the firmware offer of a smart hub, a chime or a device paired with a hub over its radio, which the device or its hub may fetch from the cloud. **Check for updates** sends the same request at once. Disabling the firmware entity of a device stops its checks, apart from the read of the offer of a smart hub, a chime or a paired device when the entry starts or the device is paired, sent until the device answers it once.
- The identification of a device is sent to its address only, never broadcast. A pairing search started from Home Assistant runs on the radio of the hub only.
- Sensitive data stored by Home Assistant in the config entry, and therefore in its backups:
  - The password of the TP-Link account (and its e-mail address for a chime or a smart hub). Cameras, doorbells and hubs are controlled as their local administrator with this account.
  - The camera account, if you choose to store it. It is separate from the TP-Link account and can be removed from the device in the Tapo app at any time.
- The control channel of the devices is encrypted, but the devices sign their own certificate, which cannot be verified. The RTSP streams and the ONVIF events are not encrypted. Keep the devices on a trusted local network, and never forward their ports to the internet.
- Credentials, session keys and stream addresses holding the camera account are never written to the log, nor shown in error messages.
- Home Assistant listens on UDP port 20005, on every IPv4 interface, while an entry with a doorbell is loaded. Only the address a datagram comes from is used: datagrams from other addresses than the configured devices are dropped, and the content of an announcement is never read nor logged.
- Recordings are served by Home Assistant to authenticated users only, through signed addresses. The converted files are kept in the cache folder of Home Assistant (`.cache/tapo_kasa` in the configuration folder), which is left out of backups, deleted with the entry, and deleted when the memory card is formatted from Home Assistant.
- Diagnostics mask the credentials, the addresses, the identifiers and pairing codes of the devices, the Matter setup codes of the hubs, the names given to devices, lenses, presets and messages, the Wi-Fi network, the time zone and location settings, and the night period of the status LED of a hub, which follows sunset and sunrise at its place. They never hold the content of the trigger logs, only how they are read.

## Troubleshooting

- The device cannot be found or added:
  - *The device is unreachable or did not answer in time*: check the address of the device and that the ports listed under [Requirements](#requirements) are not blocked between Home Assistant and the device, by a firewall or a separate VLAN.
  - *The device or its login scheme is not supported*: the device is not one of the [supported devices](#supported-devices), or announces a login scheme the integration does not speak. Update its firmware with the Tapo app and try again.
  - *The device is already configured*: the device already has an entry, which now uses the address entered.
  - Automatic discovery relies on the DHCP discovery of Home Assistant, part of its default configuration; devices on another subnet, or announcing another host name than their model, are not discovered and must be added by address.
- Credentials refused:
  - *The device refused the credentials*: use the password of the TP-Link account the device is registered to (the e-mail address too for a chime or a smart hub, written exactly as in the Tapo app), and for a camera, a doorbell or a hub, check that **Third-party compatibility** is enabled in the Tapo app, under **Me → Third-Party Services → Third-Party Compatibility** (**Me → Tapo Lab** on older app versions).
  - When the device refuses the stored credentials later, for example after a password change, a reauthentication is offered in **Settings → Devices & services**. From that refusal on, the entry sends the device no other login until it is reloaded, as a reauthentication or a reconfiguration does, so that repeated refused logins do not make the device suspend its logins.
- Local applications turned away, error *The device turns local applications away* or repair *… refuses the login of Home Assistant*:
  - The device refuses the handshake itself, whatever the credentials: a smart hub or a chime answers its login with an HTTP 403 status, and a camera or a camera hub answers it with error code -40211 without offering any other login.
  - In the Tapo app, with the device online, turn **Third-Party Compatibility** on under **Me → Third-Party Services**, or off and on again if it is already on; restart the device if it still refuses.
  - A configured entry tries again by itself, no sooner than 30 seconds later, then less and less often; the repair disappears at the next successful login. No reauthentication is asked for, since the credentials are not in question.
  - Error code -40211 alone is not a fault: it is also how firmware that moved to the SPAKE2+ login answers the former one. The device is then asked how it logs in, and the integration switches to the new login by itself.
- Login scheme changed, error *The device moved to another login scheme* or repair *… changed its login scheme*: after a firmware update, the device no longer accepts the login it was set up with, and the integration could not log in with the new one either, at two setup attempts since the last successful login, since a device that is starting may not offer its new login yet. Update the integration, check the account in the Tapo app, then reconfigure the address of the device so that it is identified again. The repair disappears at the next successful login. A device whose address offers a weaker login than the one it used, such as the key exchange of older firmware after KLAP or SPAKE2+, or the former camera login after SPAKE2+, is refused the same way, so that the password is never sent in a weaker form to whatever answers at that address.
- Logins suspended:
  - *The device suspended logins after too many failed attempts, try again in N min*, or repair *… suspended logins*: devices lock their login for a while, about 30 minutes, after a few refused attempts. Wait for the time shown before trying again. A configured entry waits by itself and retries once the device accepts logins again, and the repair disappears then.
  - Make sure no other application, such as another integration or a script, tries to log in to the device with an old password.
- Repair *… is unreachable*: a device on mains power reached directly has not answered for 2 hours, or the setup of an entry has kept failing for 2 hours because its device does not answer. Check that it is powered on and connected, and reconfigure the address of the entry if it changed. The repair disappears once the device answers again.
- Repair *The SD card of … needs attention*: the device reports a problem with its memory card. Check the card in the Tapo app, then format or replace it.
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
  - Check that a chime or a hub is paired with the doorbell in the Tapo app.
  - Otherwise, check that the announcements reach Home Assistant: a firewall on its host, a separate VLAN, or a container without host networking can block them.
- Devices paired with a hub:
  - A camera or doorbell no longer shown through its hub: it has an entry of its own, even one that fails to set up or is not loaded, which the hub leaves it to. Delete or disable that entry to show the camera through the hub again. The diagnostics of the hub tell, for each device it lists, whether another entry holds it.
  - *The hub reports the device as offline*: the device is out of reach of the radio of its hub, or its battery is flat. Its entities stay unavailable until the hub lists it within reach again; the log tells when a device goes out of reach and comes back.
  - A device unpaired in the Tapo app leaves Home Assistant once 3 complete lists of the hub in a row miss it. Until then, or for a device the hub no longer lists, **Delete device** on its page removes it. While the latest list of the hub, read in full, still holds the device, **Delete device** is refused with what to do instead, such as *… is still paired with …: unpair it with its Unpair device button or in the Tapo app, after which it leaves Home Assistant by itself or can be deleted*. A device of a hub whose latest list was not read in full, or a camera listed apart by a hub that now refuses the list of these cameras or answers it without their section, can be deleted; it comes back once a list read in full holds it again, which for such a camera comes once the hub answers that list again (see [Data updates](#data-updates)). Meanwhile, its *Unpair device* button fails with *The device is no longer paired with its hub and can be deleted from its device page*.
  - No camera listed apart by a camera hub: a hub that refuses the list of these cameras as a request it does not know before it answered that list since the entry connected to it does not have that list, and shows no camera listed apart until the entry is reloaded or the firmware of the hub changes. The cameras it listed before stay unavailable meanwhile, can be deleted from their page, and leave when an entry of their own holds them. The diagnostics of the hub entry tell it: the `general_list` of the hub shows `refused: true`, with no `general_cameras` under `backoff`, while a read that is only held back shows `refused: false` and a `general_cameras` entry under `backoff`. The log tells *Cameras listed apart not read (…): the hub does not have the list, asked again at the next connection* at debug level, once per connection, when the hub refuses the list: enable debug logging first, then reload the entry to see it.
  - *Pair new device* fails with the reason the hub gives when the hub refuses to start the search. Once the search started, it logs how many devices were paired, *… found no device in pairing mode* when none was found, and a warning when the search failed. *The hub is already searching for devices to pair*: wait for the end of the current search.
  - No event fired: the event entities of the sensors and switches are disabled by default; enable the one of the device. A press older than 2 minutes by the clock of the hub is dropped, and so is a newer one when the time of the hub cannot be read again before it is aged: look for a warning about reading that time. Compare the *Clock offset* sensor of the hub, and press *Synchronize clock* if it is far off. Repeated failures to read the logs are logged as warnings.
  - *The valve is in summer mode and does not heat until summer mode is turned off in the Tapo app*: turn summer mode off in the Tapo app.
  - *The device did not complete the request … its hub relayed*: the hub could not reach the device in time, often a sleeping battery device; try again.
- Siren: *The siren has no sound named …* lists a sound the hub does not offer (see the *Siren sound* select), *The siren duration must be between … and … seconds* gives the range of the hub, and *The siren volume must be above 0 on this device* applies to the camera hubs, whose siren has no silent level.
- Entities unavailable or actions refused:
  - The pan and tilt buttons, the presets and the patrol are unavailable while privacy mode is on, and the format button while no memory card is inserted.
  - *The hub reports the device as offline*: the camera paired with the hub is out of its reach.
  - Errors such as *The motor of the camera is busy*, *The camera cannot turn further in this direction* or *The device refuses this request while privacy mode is on* come from the device itself.
- Clock not set: a warning *Clock of … cannot be set* means the entry has no camera account, the device serves no ONVIF, or the smart hub does not announce a clock that can be set; a warning *Clock of … not set* gives the reason the device returned.
- Clock one hour off after a synchronisation: check the time zone of the device in the Tapo app (or with the *Time zone* select), then press *Synchronize clock*. If the clock is still one hour off during daylight saving time, turn the *Synchronize the clock* option off and report the problem with the diagnostics attached.
- Speaker: *The speaker only plays media served by a host over HTTP or HTTPS*, or an error about FFmpeg, means the media could not be read or converted; try a media source item of the media browser.
- Logs:
  - Enable debug logging for the integration to assist diagnosis, from the integration page (**⋮ → Enable debug logging**), or with the configuration below.
  - Before the integration is configured, enable it from **Developer tools → Actions**, with the `logger.set_level` action and the data `custom_components.tapo_kasa: debug`, then retry the setup and download the log from **Settings → System → Logs → ⋮ → Download full log**.
  - Credentials, session keys and stream addresses never appear in the log, even at debug level.
- Reporting a problem:
  - Download the diagnostics (**Settings → Devices & services → Tapo / Kasa → ⋮ → Download diagnostics**) and attach the file to the issue. They hold, for each device of the entry, its model, firmware and capabilities, how its refreshes fare, and its answers to the last refresh, with the sensitive values masked (see [Security and privacy](#security-and-privacy)); for a hub, also the state of its child list and of the list of the cameras it lists apart, with whether it refused that list for good, the devices it lists that the integration leaves out, whether another entry holds each device it lists, and how its trigger logs are read. Review the file before posting it publicly.
- Helping confirm the behaviour of hubs: the points listed under [Test status](#test-status) can be confirmed with captures from real devices, without any new code. Enable debug logging, do one of the following, then download the diagnostics of the hub entry and the log, and attach both to an issue:
  - press a button once and twice, and turn a remote dimmer both ways, with its event entity enabled: entries of a name the integration does not know are logged at debug level, and the diagnostics tell how the logs were read;
  - enable the *Comfort* event and the comfort sensors of a temperature and humidity sensor, and wait for an alert, in particular below the comfort range;
  - pair a new device with *Pair new device*, with a camera hub too;
  - put a radiator valve in summer mode in the Tapo app; start a boost or a hold on a KE110;
  - change the temperature unit of a sensor paired with a camera hub, the LED of an S210 or S220, the set point range or the child lock of a valve, or restart a paired device;
  - take the battery out of a paired device and note how long the hub takes to list it as offline.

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

All devices and entities of the entry, those of the devices paired with a hub included, are removed, together with its repair issues, its cached recordings and the record it keeps of the cameras its hub lists apart. Deleting the entry of a camera or doorbell that was also paired with a hub gives it back to the hub, which shows it again with its former device and entities: at once when the latest list of the camera that the hub answered in full since the entry connected to it holds the camera, even while later reads of that list fail or come cut short, and otherwise once a list of the hub read in full holds it again, as for a camera whose child list has not been read in full since that connection, or whose list of the cameras listed apart the hub has refused, held back or cut short at every read since then. Nothing is changed on the device: its settings stay as they were last written, the devices paired with a hub stay paired with it, and the camera account and **Third-party compatibility** stay as they are in the Tapo app, where you can remove or disable them if nothing else uses them. To remove the integration itself, uninstall it from the Marketplace, or delete the `custom_components/tapo_kasa` folder for a manual installation, and restart Home Assistant.

A single device is deleted from its page in **Settings → Devices & services → Devices** (**⋮ → Delete**) once the entry no longer reports it: a device that left its hub, that the latest complete list of its hub left out, or that the hub may no longer list since its latest list was not read in full, as a camera hub answers without any list once its last device is unpaired, or refuses the list of the cameras it lists apart or answers it without their section. Its repair issues go with it, and a device deleted this way comes back if a complete list of the hub holds it again. Any other deletion is refused, with a message that tells why and what to do instead:

- The device the entry was added with, a hub included: delete the entry instead, which also removes the devices paired with a hub.
- A sensor, button, switch or valve listed as paired by the latest list of the hub, read in full: unpair it with its *Unpair device* button or in the Tapo app; it then leaves Home Assistant by itself, or can be deleted.
- A camera or doorbell listed as paired by the latest list of the hub, read in full, which has no *Unpair device* button: unpair it from the hub in the Tapo app; it then leaves Home Assistant by itself, or can be deleted.
- A camera listed by the latest list, read in full, of the cameras a hub lists apart from its child list, as an H500 lists its cameras: remove it from the hub in the Tapo app; it then leaves Home Assistant by itself, or can be deleted.

## Translations

The interface is available in 27 languages: Arabic, Chinese (Simplified), Czech, Danish, Dutch, English, Finnish, French, German, Greek, Hebrew, Hindi, Hungarian, Italian, Japanese, Korean, Norwegian Bokmål, Polish, Portuguese, Romanian, Russian, Slovak, Slovenian, Spanish, Swedish, Turkish and Ukrainian. They cover the config and options flows, the errors, the repair issues, the actions, and the names and states of the entities. Corrections are welcome; see [CONTRIBUTING.md](./CONTRIBUTING.md).

## Credits

- [Tapo: Cameras Control](https://github.com/JurajNyiri/HomeAssistant-Tapo-Control) by JurajNyiri (Apache-2.0) and the library it relies on, [pytapo](https://github.com/JurajNyiri/pytapo) (MIT), together with the research of their contributors, were the sources of the knowledge of the protocol of the cameras. This integration is a new implementation: no code of them is reused.
- The [TP-Link Smart Home integration](https://www.home-assistant.io/integrations/tplink/) of Home Assistant (Apache-2.0), [home-assistant-tapo-p100](https://github.com/petretiandrea/home-assistant-tapo-p100) by petretiandrea (MIT) and the [tapo](https://github.com/mihai-dinculescu/tapo) library by mihai-dinculescu (MIT), together with the reports of their users, documented the hubs and the devices paired with them. No code of them is reused either.
- The Tapo icon and logo in the `brand` folder of the integration come from the [Home Assistant brands repository](https://github.com/home-assistant/brands).
- The Home Assistant community and reviewers.

## License

MIT — see [LICENSE](./LICENSE).

Tapo, Kasa and TP-Link are trademarks of their owner. This project is not affiliated with or endorsed by TP-Link.
