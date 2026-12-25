# Entities

This page lists every entity of the integration, platform by platform, with
the devices that get it and whether it is enabled by default, then the
recordings and the actions of the integration.

## How entities are created

Entities are created for the settings and readings each device reports: a
device gets only the ones it supports, a camera paired with a hub that
sleeps through the setup gets its entities when it wakes up, and a device
paired with a hub after the setup gets its entities at the next read of the
hub. Settings are configuration entities, and technical readings are
diagnostic entities. Entities marked *No* in the *Enabled* column are
disabled by default and can be enabled from the entity settings.

After every change made from Home Assistant, the device is read again: an
entity shows what the device reports, not what was asked.

In the tables below, *(device name)* stands for the main entity of a device,
which takes the name of the device, *hub cameras* for the cameras and
doorbells reached through a camera hub, and *paired devices* for the
sensors, buttons, switches and valves paired with a hub over its radio.

Details: [platforms](../integration/architecture.md#platforms),
[base entity and availability](../devices/cameras/README.md#base-entity-and-availability),
[what a camera gets](../devices/cameras/README.md#what-a-camera-gets),
[entities common to every paired device](../devices/hub-children.md#entities-common-to-every-child).

## Binary sensors

Detections of the cameras and doorbells: all of them need the camera
account, and exist for the cameras and doorbells on mains power that report
the detection. They follow the ONVIF events the device pushes and are
unavailable while the subscription to these events does not work. The ONVIF
subscription is held only while at least one detection sensor of the device
is enabled: disable them all to stop it.

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Motion | Cameras, doorbells | Yes | |
| Person | Cameras, doorbells with person detection | Yes | |
| Vehicle | Cameras, doorbells with vehicle detection | Yes | Turns off when the device reports the end, or 60 seconds after the last detection when the device reports no end |
| Pet | Cameras, doorbells with pet detection | Yes | Same as Vehicle |
| Line crossing | Cameras, doorbells with line crossing detection | No | Turns off 30 seconds after the last crossing, unless the device reports the end first |
| Intrusion | Cameras with intrusion detection | No | Occupancy |
| Tamper | Cameras, doorbells with tamper detection | No | |
| Package delivery | Doorbells with package detection | Yes | Turns off 30 seconds after the last detection, unless the device reports the end first |
| Package pickup | Doorbells with package detection | No | Same as above |

Hubs and the devices paired with them: their state comes with every read of
the hub.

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

Cameras and doorbells that a camera hub (H200, H500) lists apart from its
child list: their settings come with every read of the hub. A camera added
on its own as well has none of them, which then only show in the
diagnostics of the hub. Unconfirmed: what these settings mean.

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Recording to hub storage | Cameras listed apart by a camera hub | No | Whether the camera records to the storage of the hub |
| Continuous recording | Cameras listed apart by a camera hub | No | Whether the hub records the camera around the clock |
| Backup Wi-Fi | Cameras listed apart by a camera hub | No | Whether the camera has a backup Wi-Fi network |

Details: [detections](../devices/cameras/detection.md#integration-summary),
[ONVIF binary sensors](../protocols/events.md#binary-sensors),
[the entities of each paired device](../devices/hub-children.md#summary-of-the-entities),
[cameras listed apart](../devices/camera-hubs.md#cameras-listed-apart-getgeneraldevicelist),
[binary sensors in the entity map](../integration/architecture.md#binary-sensors).

## Buttons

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

Details: [restart](../devices/cameras/system.md#restart),
[formatting a memory card](../devices/cameras/storage-and-recordings.md#formatting),
[moving the motor](../devices/cameras/ptz.md#moving-the-motor),
[calibration](../devices/cameras/ptz.md#calibration),
[playing a tone on a chime](../devices/chimes.md#playing-a-tone),
[pairing and unpairing](../devices/hubs.md#pairing-and-unpairing),
[buttons in the entity map](../integration/architecture.md#buttons).

## Cameras

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| *(device name)* | Cameras, doorbells, hub cameras | Yes | High definition stream with the camera account on a device on mains power reached directly; stills from the media service otherwise |
| SD stream | Cameras and doorbells on mains power, with the camera account | No | Standard definition stream |
| Second lens | Dual-lens cameras, with the camera account | Yes | High definition stream of the second lens |
| Second lens SD stream | Dual-lens cameras, with the camera account | No | |

Turning a camera off switches privacy mode on, which masks the lens, and
turning it on switches privacy mode off. Enabling or disabling motion
detection on a camera writes the motion detection setting of the device.
The streams are played by the stream integration of Home Assistant, which
also offers them to a WebRTC provider set up in Home Assistant. A battery
device is asked for a still no more often than it is read, since each still
wakes it up.

Details: [how the integration uses RTSP](../protocols/media.md#how-the-integration-uses-rtsp),
[camera stills](../protocols/media.md#camera-stills),
[privacy mode](../devices/cameras/image-and-light.md#privacy-mode),
[the camera entity of a battery device](../devices/cameras/power.md#camera-entity),
[cameras in the entity map](../integration/architecture.md#cameras).

## Climate

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| *(device name)* | Radiator valves (KE100, KE110) | Yes | Heat or off, target temperature, current temperature, and current humidity on the KE110 |

- The valve heats or is off. Off is the frost protection of the valve, which
  only keeps the room from freezing; a valve in summer mode, which leaves
  the radiator alone, shows as off too, and refuses to heat until summer
  mode is turned off in the Tapo app.
- The action shows heating while the valve says it heats, off in the off
  mode, and idle otherwise.
- Temperatures are in the unit the valve is set to, which Home Assistant
  converts for display. The target moves by half degrees on a valve whose
  temperature control is of the second version or later, as on a KE100 from
  firmware 2.15.0, and by whole degrees otherwise, within the range of the
  valve (see *Minimum temperature* and *Maximum temperature* under
  [Numbers](#numbers)). Unconfirmed: in which form a KE100 on firmware
  2.15.0 takes a target in half degrees.
- Setting the target temperature leaves the mode as it is, unless the action
  gives a mode too: both are then sent in one request.
- There are no presets, and no separate frost protection switch: the off
  mode is that setting.
- The thermostat is unavailable while the valve does not report its unit,
  its range or its target, since no target could be set right.
- A write the valve may have run is never sent again: when the hub reports
  a failure, the valve is read again at once, and the failure is only shown
  when what the hub lists does not tell that the write took effect.

Details: [KE100 radiator valve](../devices/hub-children.md#ke100-thermostatic-radiator-valve),
[KE110 radiator valve](../devices/hub-children.md#ke110-thermostatic-radiator-valve),
[climate in the entity map](../integration/architecture.md#climate).

## Events

| Entity | Devices | Enabled | Event types |
|---|---|---|---|
| Doorbell | Doorbells, reached directly or paired with a hub | Yes | `ring`, with the time of the press in the `alarm_time` attribute: the time of the last alarm of the doorbell, or the time the announcement arrived for a ring announced on the network |
| *(device name)* | Buttons (S200B) and remote dimmers (S200D) | Yes | `single_press`, `double_press`, `rotate_clockwise` and `rotate_counterclockwise`, with the angle of the turn in degrees in the `degrees` attribute. A turn logged without an angle fires nothing |
| Motion | Motion sensors (T100) | No | `motion` |
| Contact | Contact sensors (T110) | No | `opened`, `closed`, `left_open` |
| Leak | Water leak sensors (T300) | No | `leak_detected`, `leak_cleared` |
| Comfort | Temperature and humidity sensors (T310, T315) | No | `too_dry`, `too_humid`, `too_hot`, `too_cold` |
| Press | Battery light switches (S210, S220) | No | `turned_on`, `turned_off`: a press on the switch, with the state it set |

The devices paired with a hub push nothing: their presses and alerts land
in a log the hub keeps for each of them, which the integration reads every
few seconds for the event entities that are enabled (see
[Events, detections and rings](data-updates.md#events-detections-and-rings)).
Only the buttons are enabled by default: the state of the sensors already
comes with every read of the hub, and every enabled event entity costs
reads. A button reports double presses only while its *Double press
detection* is on in the Tapo app. Each press, turn or alert fires once:
never twice, and never again after a restart. One that is read more than two
minutes after it happened by the clock of the hub, as after an outage, is
dropped rather than fired, so that it does not start an automation late.

Details: [how the integration reports a press of a doorbell](../devices/doorbells.md#how-the-integration-reports-a-press),
[the events of each paired device](../devices/hub-children.md#trigger-log-events),
[event entities of the trigger logs](../protocols/events.md#event-entities),
[events in the entity map](../integration/architecture.md#events).

## Lights

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Spotlight | Cameras and doorbells with a white lamp | Yes | Lit on demand; goes out by itself once its lighting time is over |
| Forced spotlight | Cameras and doorbells with a white lamp | Yes | Image setting that keeps the white lamp lit |
| Floodlight | Floodlight cameras | Yes | With brightness |
| Night light | Baby monitors | Yes | With brightness |

Details: [white lamp](../devices/cameras/image-and-light.md#white-lamp),
[floodlight](../devices/cameras/image-and-light.md#floodlight),
[night light](../devices/cameras/image-and-light.md#night-light),
[lights in the entity map](../integration/architecture.md#lights).

## Media players

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Speaker | Cameras, doorbells, hub cameras with a speaker | Yes | Plays media, text-to-speech messages and announcements; its volume is the speaker volume of the device |
| Music player | Baby monitors with built-in music | Yes | Play, pause, next and previous track, track selection, repeat and volume |

The speaker converts the audio with FFmpeg and plays one media at a time: a
new media replaces the current one. It accepts media source items and
addresses served over HTTP or HTTPS.

Details: [the speaker](../protocols/media.md#speaker-media-player),
[the speaker stream](../protocols/media.md#the-speaker-stream),
[music of the baby monitors](../devices/cameras/system.md#music-baby-monitors),
[media players in the entity map](../integration/architecture.md#media-players).

## Numbers

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Speaker volume | Cameras, doorbells, hub cameras | Yes | 0–100 |
| Microphone volume | Cameras, doorbells, hub cameras | Yes | 0–100 |
| Motion detection digital sensitivity | Cameras, doorbells, hub cameras | Yes | 1–100 |
| Spotlight intensity | Cameras and doorbells with a white lamp | Yes | |
| Siren volume | Cameras, doorbells and hub cameras that report it, camera hubs | Yes | 1–10 |
| Siren duration | Cameras, doorbells and hub cameras that report it, hubs | Yes | Seconds: 1–6000 on camera hubs, 1–600 on smart hubs, 1–300 on cameras and doorbells, and 0–300 on those whose alarm settings come in the alarm section of current firmware, which stores 0 unless told otherwise. Unconfirmed: what a duration of 0 stands for on a camera |
| Move step | Pan and tilt cameras | Yes | 5–120; kept by Home Assistant for the move buttons, nothing is sent to the device |
| Doorbell *N* volume | Chimes, one per paired doorbell | Yes | 1–15 |
| Doorbell *N* duration | Chimes, one per paired doorbell | Yes | 0 or 5–30 seconds |
| Ring volume | Chimes | Yes | 1–15; kept by Home Assistant for *Play chime* |
| Ring duration | Chimes | Yes | 0–30 seconds; kept by Home Assistant for *Play chime* |
| Temperature offset | Radiator valves | Yes | −10 to 10, in the unit of the valve; corrects what the valve measures |
| Minimum temperature, Maximum temperature | Radiator valves | No | Range of the target temperature, each end stopping at the other |

*N* is the position of the doorbell in the list of doorbells paired with the
chime, starting at 1.

Details: [audio settings](../devices/cameras/system.md#audio-settings),
[alarm volume](../devices/cameras/alarm.md#volume),
[alarm duration](../devices/cameras/alarm.md#duration),
[the siren of a camera hub](../devices/cameras/alarm.md#hub-siren),
[ring settings of each doorbell](../devices/chimes.md#ring-settings-per-doorbell),
[the ring duration rule of a chime](../devices/chimes.md#ring-duration-rule),
[numbers in the entity map](../integration/architecture.md#numbers).

## Selects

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
| Motion, Person, Vehicle, Pet detection sensitivity | Devices with the detection | Yes | Low, medium, high. Picking the level shown writes nothing, so a finer setting made in the Tapo app within that level is kept |
| Baby cry, Dog bark, Cat meow, Glass break detection sensitivity | Devices with the detection | Yes | Low, medium, high. Picking the level shown writes nothing |
| Tamper detection sensitivity | Devices with tamper detection | No | Low, medium, high. Picking the level shown writes nothing |
| Preset | Pan and tilt cameras | Yes | Moves to the preset picked; shows no current option. Presets that share a name are each followed by their identifier. Unavailable while privacy mode is on or without presets |
| Patrol | Pan and tilt cameras | Yes | Starts a horizontal or vertical patrol, or stops it; shows no current option |
| Spotlight duration | Cameras and doorbells with a white lamp | Yes | 5, 10, 15 or 30 minutes |
| Quick response | Doorbells | Yes | Plays the message picked; shows no current option. When the doorbell answers that the message picked does not exist, a doorbell reached directly is read again, which brings the messages it has |
| Lens linkage | Dual-lens cameras | Yes | Off, continuous, fixed view |
| Automatic reboot time | Devices with an automatic reboot | No | |
| Time zone | Cameras, doorbells, camera hubs, hub cameras | No | |
| Doorbell *N* ringtone | Chimes, one per paired doorbell | Yes | |
| Ring tone | Chimes | Yes | Kept by Home Assistant for *Play chime*, nothing is sent to the device |

Details: [day and night switching](../devices/cameras/image-and-light.md#day-and-night-switching),
[night vision mode](../devices/cameras/image-and-light.md#night-vision-mode),
[alarm mode](../devices/cameras/alarm.md#mode),
[sensitivity of the detections](../devices/cameras/detection.md#sensitivity),
[presets](../devices/cameras/ptz.md#presets),
[patrols](../devices/cameras/ptz.md#patrols),
[quick responses](../devices/doorbells.md#quick-responses),
[dual-lens linkage](../devices/cameras/image-and-light.md#dual-lens-linkage),
[ring tones of a chime](../devices/chimes.md#ring-tones),
[selects in the entity map](../integration/architecture.md#selects).

## Sensors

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
| Temperature comfort deviation | Temperature and humidity sensors, KE110 | No | How far the temperature is from the comfort range, in degrees, negative below it |
| Leak status | Water leak sensors | No | Normal, water leak, dried |
| Last leak | Water leak sensors | Yes | Time of the last leak |
| Usage today, Usage past 7 days, Usage past 30 days | Battery light switches | No | Minutes the light was on; read every 10 minutes |
| Valve state | Radiator valves | No | Error, calibrating, summer mode, hold, heating, idle |
| Boost end, Hold end | KE110 | No | Time the valve reports for its boost or its hold, unknown once passed; read every 10 minutes. Unconfirmed: that these are the ends of a running boost or hold, the valve reporting past times while none runs |
| Next schedule | KE100 (firmware 2.15.0 or later), KE110 | No | Time the valve reports as the next change of its schedule, unknown once passed; read every 10 minutes. Unconfirmed: what the valve means by it |
| Humidity offset | KE110 | No | Correction applied to the humidity measured; read-only |
| Radio noise level | Paired devices | No | dBm, noise the radio of the device hears |
| Report interval | Paired sensors | No | Seconds between two reports of the sensor to its hub |

Details: [network of a camera](../devices/cameras/system.md#network),
[clock and time zone](../devices/cameras/system.md#clock-and-time-zone),
[memory card](../devices/cameras/storage-and-recordings.md#memory-card),
[last alert](../devices/cameras/detection.md#last-alert),
[battery and signal of the paired devices](../devices/hub-children.md#battery-and-signal),
[sensors in the entity map](../integration/architecture.md#sensors).

## Sirens

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Siren | Cameras, doorbells and hub cameras with an alarm, hubs | Yes | Its sound, volume and duration are the settings shown by the selects and numbers |

- The siren of a smart hub takes a tone, a volume level and a duration in
  seconds (0 to 600, 0 playing the sound once) when it is turned on, which
  the hub plays without storing them. The volume level maps to mute (0),
  low (up to a third), normal (up to two thirds) and high. Those not given
  are the settings the hub stores, sent with the play request rather than
  left to the hub; a hub that lists no sounds, or stores none it lists, is
  sent none and plays the one it picks. A duration is always sent, so that a
  lost stop request cannot leave the hub sounding for ever.
- The siren of a camera hub takes a tone, a volume level (a level of 0 is
  refused, the hub sounding at least at 1 on its scale of 10) and a duration
  of 1 to 6000 seconds, which become the stored settings of the siren before
  it starts.
- The siren of a camera takes no parameter: it plays the alarm settings of
  the camera. Some cameras do not report whether their alarm is sounding:
  their siren shows an assumed state, and is started or stopped by the first
  order the camera accepts among a manual alarm order, in either of its two
  forms, the alarm status, and the preview of the alarm sound. A start the
  camera answers with the seconds the alarm lasts (1 to 6000) shows the
  siren on until they have passed, with one second more, then off; a start
  answered without them shows an unknown state. A stop shows the siren off,
  or keeps the state unknown while no start told its duration. An order the
  camera refuses as unsupported is not sent to it again until its firmware
  changes or the entry is reloaded.

Details: [manual start and stop of a camera alarm](../devices/cameras/alarm.md#manual-start-and-stop),
[the siren of a camera hub](../devices/cameras/alarm.md#hub-siren),
[the siren of a smart hub](../devices/hubs.md#siren),
[sirens in the entity map](../integration/architecture.md#sirens).

## Switches

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| *(device name)* | Battery light switches (S210, S220) | Yes | The light, one device per gang |
| Privacy mode | Cameras, doorbells, hub cameras | Yes | Masks the lens |
| Privacy zones | Cameras, doorbells | Yes | |
| LED | Every device reached directly but the smart hubs, which have *LED mode* | Yes | Status light |
| LED | Battery light switches | No | Status light of the switch: the request of a chime is sent, and once the switch refuses it, the request of its other settings from then on. Unconfirmed: which of the two a switch takes |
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

Details: [image and light settings](../devices/cameras/image-and-light.md#integration-summary),
[detections](../devices/cameras/detection.md#integration-summary),
[alarm triggers](../devices/cameras/alarm.md#triggers),
[recording settings](../devices/cameras/storage-and-recordings.md#recording-settings),
[tracking](../devices/cameras/ptz.md#motion-tracking),
[system functions](../devices/cameras/system.md#integration-entities),
[S210 and S220 switches](../devices/hub-children.md#s210-and-s220-battery-light-switches),
[switches in the entity map](../integration/architecture.md#switches).

## Updates

| Entity | Devices | Enabled | Notes |
|---|---|---|---|
| Firmware | Every device | Yes | Installation with progress and release notes on cameras, doorbells, hubs, hub cameras and the devices paired with a hub over its radio; version and download progress only on chimes |

- Cameras, doorbells, camera hubs and hub cameras: while the entity is
  enabled, it asks the device to check for new firmware with the TP-Link
  cloud once a day, the first time a few minutes after Home Assistant
  starts.
- Smart hubs and the devices paired with them: the firmware offer is read
  once a day and the state of its download every hour. The entity shows
  whether the firmware is downloading, installing or waiting for the hub to
  pass it on to the device, and translates the reason of a failure.
- Every device: **Check for updates** in **Settings → System → Updates**, or
  the `homeassistant.update_entity` action on the entity, checks at once. A
  smart hub or a device paired with it is then given up to 10 seconds to
  answer, where the daily read gives it 4, which a hub that looks the offer
  up in the TP-Link cloud can need. A check asked for this way that cannot
  be sent, during an installation or while the device is out of reach, that
  the device refuses or that it does not answer in time is logged as an
  error with its reason, whereas a failed daily check or read leaves the
  offer as it is. After an installation, the offer is checked again: at once
  on a device paired with a hub, and on a device reached directly by its
  reloaded entry, a few minutes after the device reported the new firmware
  (see [After a change or a new firmware](data-updates.md#after-a-change-or-a-new-firmware)).
- The checks of a hub and of the devices paired with it are sent one after
  the other, and the regular reads of the hub and of the events of its
  devices go first, so that a check never holds back a press or an alert
  (see [Firmware of the hub and of its children](../devices/hubs.md#firmware-of-the-hub-and-of-its-children)).
- An offer that is not newer than the installed firmware is not offered for
  installation. A battery device refuses to update on a low battery.
- An installation is followed for at most 30 minutes. A battery device
  paired with a hub gets its firmware when it wakes up, which may be later:
  the installation then ends without an error, and the new version shows
  once the device reports it.

Details: [firmware of a camera](../devices/cameras/system.md#firmware),
[firmware of a chime](../devices/chimes.md#firmware),
[firmware of the paired devices](../devices/hub-children.md#firmware),
[updates in the entity map](../integration/architecture.md#updates).

## Recordings

The recordings of the memory cards are available in **Media → Tapo /
Kasa**: one folder per entry, then per camera for a hub, then one folder per
day, newest first, with a picture for the detection recordings. Playing a
recording downloads it from the device, converts it to MP4 with FFmpeg and
keeps it in a cache: a recording played again starts at once. A recording
that is still being written cannot be played yet.

Details: [media source and recordings view](../devices/cameras/storage-and-recordings.md#media-source-and-recordings-view),
[recordings stored on a camera hub](../protocols/media.md#recordings-stored-on-a-camera-hub),
[the media source](../protocols/media.md#media-source).

## Actions

The actions target camera entities of the integration. Targeting several
cameras of the same device, or a whole device or area, carries the action
out once per device.

The data is checked before anything is sent: an invalid name, an unknown or
ambiguous preset, a camera without presets or recording schedule, or an
invalid time range is reported as an error.

The devices paired with a hub need no action of their own: the standard
actions of Home Assistant drive them, such as `climate.set_temperature` for
a valve or `siren.turn_on` for a hub.

Details: [actions of the integration](../integration/architecture.md#actions),
[the actions on a camera](../devices/cameras/storage-and-recordings.md#integration-entities-and-actions).

### `tapo_kasa.save_preset`

Saves the current position of the pan and tilt motor as a preset.

| Field | Required | Description |
|---|---|---|
| `name` | Yes | Name of the new preset. It cannot be made of digits only, which is how preset identifiers are written. |

Details: [saving a preset](../devices/cameras/ptz.md#saving-a-preset).

### `tapo_kasa.delete_preset`

Deletes a preset of the pan and tilt motor.

| Field | Required | Description |
|---|---|---|
| `preset` | Yes | Identifier or name of the preset to delete. An identifier takes precedence; a name shared by several presets is refused, give the identifier instead: the identifiers of presets that share a name are shown in the options of the *Preset* select. |

Details: [deleting a preset](../devices/cameras/ptz.md#deleting-a-preset).

### `tapo_kasa.set_record_plan`

Switches recording to the memory card on or off and sets the time ranges
recorded on each day of the week.

| Field | Required | Description |
|---|---|---|
| `enabled` | Yes | Whether the camera records to its memory card. |
| `monday` … `sunday` | No | Time ranges recorded on that day, each with a `start`, an `end` and a `mode` (`continuous` or `motion`). |

- A day left out keeps its time ranges, as the camera reports them just
  before the write, so a change made in the Tapo app meanwhile is kept.
  Without any day, only the recording switch is written.
- An empty list records nothing on that day; the time outside the ranges is
  not recorded.
- Times are whole minutes in the local time of the camera, and an end at
  `00:00` stands for the end of the day. Each range must end after it
  starts; ranges of the same day may touch but not overlap.

Details: [recording schedule](../devices/cameras/storage-and-recordings.md#recording-schedule).

Every entity, with the request it reads and the request it sends, is in the
[entity map](../integration/architecture.md#entity-map) of the technical
reference.
