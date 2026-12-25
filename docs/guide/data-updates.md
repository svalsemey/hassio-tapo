# Data updates

This page explains how often the integration reads each device, how events,
detections and rings reach Home Assistant, what happens when a device does
not answer, and how to refresh the devices on a schedule of your own.

## How often devices are read

- Devices are polled: every 30 seconds for a device on mains power, every
  10 minutes for a battery device, so that it can sleep between reads. A hub
  that relays for sensors, buttons, switches or valves is read every
  5 seconds, since it alone reports their state, which they send it every 8
  to 60 seconds (their *Report interval*): every smart hub is, and a camera
  hub as soon as one such device is paired with it.
- Each device, reached directly or through its hub, is only asked again for
  a reading or a setting while an enabled entity shows it, or while
  something else uses it, since every read costs a request and wakes a
  battery device: the privacy mode that makes entities unavailable, the
  capabilities, sounds and settings that decide what the entities offer, the
  last alarm of a doorbell, the memory card and its repair issue, the
  presets and the recording plan of the actions, the microphone settings the
  recordings are converted with, and the clock of a hub.
- A read is still sent until it answered once, so that the entities it
  brings are created, and again after a new firmware or new capabilities
  until it answers once more, since they can bring new settings.
- An entity you enable is read from the reload of the entry that Home
  Assistant makes then.

Details: [refresh cycle of a camera](../devices/cameras/README.md#refresh-cycle),
[refresh of a battery device](../devices/cameras/power.md#refresh),
[refresh strategy of a smart hub](../devices/hubs.md#refresh-strategy),
[coordinators of a camera hub](../devices/camera-hubs.md#coordinators) and
[reads and their intervals](../protocols/requests.md#requests-and-reads).

## Devices paired with a hub

- The cameras paired with a hub are read on their own schedule, one after
  the other, through the connection of the hub and after its regular reads,
  so that the reads of the hub stay on time. The sensors, buttons, switches
  and valves take their state from each read of their hub, which also
  relays the few slower reads they answer themselves.
- At each of its reads, a hub tells which of its devices it reaches: a
  device reported offline becomes unavailable at once, without waiting for
  its own read, and this is logged once at info level each way.
- The devices paired with a hub follow its pairing, without a reload: a
  device newly listed by the hub gets its device and entities at once; a
  device is removed once it is missing from 3 complete lists of the hub in a
  row, and at once when it is unpaired with its *Unpair device* button,
  unless the hub still lists it afterwards, as when it ignored the request or
  the device was paired again: it then leaves like any other device.
- A list the hub cuts short never removes a device, and neither does an
  answer without the list, which some hubs give whether or not devices are
  paired with them. Such a device can be deleted from its page meanwhile, and
  comes back if a complete list of the hub holds it again (see
  [Deleting a device](configuration.md#deleting-a-device)).
- A device the hub lists with an entry it cannot read, such as a name, a
  model or a status of an unexpected type, keeps what it showed for that
  list and is not counted missing, and the diagnostics of the hub list it
  among the devices skipped. After 3 such lists in a row, a sensor, button,
  switch or valve, or a camera listed apart, becomes unavailable rather than
  show readings that no longer come, until the hub lists it with an entry
  that can be read. A device listed for the first time with such an entry is
  added once its entry can be read.
- The cameras and doorbells a camera hub lists apart from its child list, as
  an H500 lists its cameras, are read with the hub, through one read of that
  list after its regular reads; nothing is read from the cameras
  themselves. A hub that does not have that list shows none of these
  cameras until the entry connects to it again, at a restart of Home
  Assistant, a reload of the entry or a new firmware of the hub.
- A camera or doorbell paired with a hub that is also added on its own is
  read by its own entry only, and the hub follows the entries as they are
  added, disabled, enabled or deleted, without a reload (see
  [A camera added on its own and through its hub](configuration.md#a-camera-added-on-its-own-and-through-its-hub)).
- At most 64 devices new to Home Assistant are added to an entry within
  24 hours, at its setup or later, as many as a hub pairs: Home Assistant
  keeps a record of every device it removes for as long as the entry exists,
  so a hub whose list kept naming new devices, as a faulty one could, would
  otherwise fill its registries. Beyond that, a warning is logged and the
  devices wait until earlier ones are 24 hours old. The devices Home
  Assistant already knows, such as those a reload sets up again, never wait.

Details: [reads of a camera hub and of its devices](../devices/camera-hubs.md#reads-of-the-hub-and-of-its-children),
[cameras listed apart](../devices/camera-hubs.md#cameras-listed-apart-getgeneraldevicelist),
[malformed entries](../devices/camera-hubs.md#malformed-entries),
[paging of the child list of a smart hub](../devices/hubs.md#paging),
[availability of a paired device](../devices/hub-children.md#availability),
[device registry of a hub entry](../devices/camera-hubs.md#device-registry)
and [one device per product](../devices/camera-hubs.md#one-device-per-product).

## Events, detections and rings

- The detections of a camera or doorbell with the camera account are pushed
  by the device: while at least one detection sensor of the device is
  enabled, the integration holds an ONVIF pull-point subscription, renews it
  before it expires, and subscribes again after a failure, waiting from
  10 seconds up to 10 minutes between attempts. After 5 failures in a row, a
  repair issue explains why (see [Detections](troubleshooting.md#detections)).
- Doorbell rings are announced by the doorbell, or by the hub it is paired
  with, on UDP port 20005, where a single listener of Home Assistant receives
  them for every entry. Announcements of one device less than 2 seconds
  apart count as one ring. The last alarm of each doorbell is also read at
  each refresh, which catches a ring whose announcement was missed.
- The presses, turns and alerts of the devices paired with a hub are read
  from the logs the hub keeps for them, every 1 to 5 seconds, and only for
  the devices whose event entity is enabled. What these logs held before is
  never fired (see
  [Events of paired devices](limitations.md#events-of-paired-devices)).

Details: [how the integration subscribes to detections](../protocols/events.md#how-the-integration-subscribes),
[how the integration receives rings](../protocols/events.md#how-the-integration-receives-rings),
[last alarm](../protocols/events.md#last-alarm) and
[how the integration reads the trigger logs](../protocols/events.md#how-the-integration-reads-them).

## Failures and retries

- A single failed read shortly after a successful one keeps the last
  readings, so that a passing failure does not make the entities
  unavailable; the next failure in a row does.
- A request is sent again only when the device cannot have run it, or when
  it reads: a request refused for coming less than a second after the same
  one is sent again once after a second; a device that refuses connections
  for a moment, once it answered before, is asked again after 1, 2 and
  4 seconds within the time limit of the request; and a write the device
  turned down because it no longer knows the session is sent once more on a
  new session. A read is also tried once more after a broken connection, a
  lost session or a time-out. A write the device may have run is never sent
  again.
- A read the device refuses is held back for 30 seconds times the number of
  refusals in a row. After 10 refusals it is given up, and tried again after
  an hour, then after twice as long at each further refusal, at least once a
  day. A new firmware tries every read again.

Details: [retries of the request layer](../protocols/requests.md#retries)
and [reactions of the device layer](../protocols/requests.md#device-layer-reactions).

## After a change or a new firmware

- After each change made from Home Assistant, the device is read again, and
  once more after a short delay for the settings a device applies late. A
  siren is read again when its duration has passed.
- A new name, model or firmware version of a device shows on its device page
  at the next read.
- A new firmware of the device reached directly, whether Home Assistant, the
  Tapo app or the device itself installed it, also reloads its entry, once,
  since the capabilities that decide its reads and its entities are only
  read when the entry connects to the device: the entities a new firmware
  brings then appear. The devices paired with a hub need no reload: the hub
  reads their capabilities again as soon as it lists them with a new
  firmware.
- A device that changes its login scheme after a firmware update is
  identified again and its entry reloaded.
- The firmware entity asks the device to check for new firmware once a day,
  and on demand. With the *Synchronize the clock* option, the clock of the
  device is set every hour.

Details: [firmware of a camera](../devices/cameras/system.md#firmware),
[firmware of a hub and of its devices](../devices/hubs.md#firmware-of-the-hub-and-of-its-children)
and [identification again after a firmware update](../protocols/discovery.md#identification-again-after-a-firmware-update).

## Refresh on your own schedule

Following Home Assistant guidelines, the polling interval is not
configurable. To use a different rhythm, disable polling in the system
options of the entry
(**Settings → Devices & services → Tapo / Kasa → ⋮ → System options →
Enable polling for updates**) and create an automation calling
`homeassistant.update_entity` on the entities of interest:

<details>
<summary>Automation refreshing an entity every 5 minutes</summary>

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

</details>
