# Test status

This page describes how the integration is tested, lists the device
behaviours that no real device has confirmed yet, and tells how owners of
the devices can help confirm them.

## How the integration is tested

The test suite runs against synthetic answers shaped on a C100, a C225, a
C246D, a D225, an H200 and an H500 with cameras, a doorbell or sensors
paired, an H100 and a KH100 on each of their login schemes, an H110, a
D100C, and every device listed under
[Devices paired with a hub](devices.md#devices-paired-with-a-hub). The
devices are simulated at the network level: the code of the integration
runs unchanged, logins and ciphers included, against fake devices that
answer as the real ones do.

- Every module of the integration is covered by the tests line by line and
  branch by branch: the validation, run at every change and every night,
  fails as soon as one module has a line or a branch that no test runs.
- The code is checked with the strict typing options that Home Assistant
  applies to its strictest integrations.
- The entities and the diagnostics of every simulated device are compared
  with reference snapshots.
- Fault tests replay the setup, a refresh, writes and a cycle of trigger
  logs with one fault at one step: one fault of each kind per class of step
  at every run, and every fault at every step every night.
- Random histories are played through Home Assistant: a hub that lists
  devices out of reach and back, pairs new ones, cuts its lists short, loses
  sessions and connections, starts its log identifiers over and has its
  devices pressed, while the user unpairs and deletes devices, enables and
  disables event entities, reloads the entry, restarts Home Assistant,
  installs firmware and adds a camera of the hub on its own; and, for each
  login scheme, a device that forgets its sessions, garbles answers,
  restarts or is bound to another account.
- Every night, and before each release, answers captured from real devices
  of the supported families are replayed through the integration: each
  device is identified from its discovery answer, set up with every
  platform, refreshed, asked for its diagnostics and unloaded, and each step
  is checked. A version that fails the replay is not released.
- Every week, mutation testing changes the code of the client one detail at
  a time and checks that the tests notice each change.
- Every night, the whole suite runs in random orders, and the tests of the
  events, the coordinators, the protocols and concurrency run fifty times
  each, to find tests that depend on their order or fail at times.
- Every rule of the Home Assistant quality scale up to Platinum is met: 52
  rules are done and 2 are exempt with their reason, since the integration
  offers no automation conditions and no automation triggers of its own
  (its presses, turns and alerts are event entities).

These tests stand in for real devices, but they cannot tell how a firmware
behaves where nothing shows it. A model whose dialogue with the integration
no capture of a real device and no released implementation in use for that
model proves, and that was not tried on a real device, is shown as
*Untested* in [Supported devices](devices.md#statuses).

## Behaviours not confirmed on real devices

The following behaviours have not been confirmed on real hardware yet. Each
item tells what would confirm it and links to the section that holds its
details.

- Unconfirmed: whether the C100, the C246D and the D225 accept their clock
  being set over ONVIF with the camera account, and whether a device refuses
  a wrong camera account as such. The C200, the C210, the C225 and the
  C320WS accept the setting with the camera account, and some firmware
  refuses it during February. A press of *Synchronize clock* on each of
  these models, once with the right account and once with a wrong one, with
  debug logging on, would confirm it.
  Details: [setting the clock](../devices/cameras/system.md#setting-the-clock).
- Unconfirmed: whether a camera hub serves the media of two of its cameras
  (stills, speaker, recordings) at the same time; the integration opens one
  media connection per camera for its stills and recordings, and another
  while its speaker plays, and a hub is known to accept new media sessions
  slowly. Stills of two cameras of one hub asked for at once, with
  debug logging on, would tell.
  Details: [limits of a camera hub](../devices/camera-hubs.md#limits) and
  [media of a child](../devices/camera-hubs.md#media-of-a-child).
- Unconfirmed: whether the cameras paired with a hub offer their detections
  over ONVIF. A camera of the child list has no address of its own on the
  local network, and a camera the hub lists apart is reached at its own
  address only as a camera added on its own. Through the hub, they are given
  no detection sensor: their detections are only known from their last
  alarm and the detection list of their recordings. An ONVIF client pointed
  at port 2020 of a camera hub with cameras paired with it, asked for the
  event service, would tell.
  Details: [events of a camera hub](../devices/camera-hubs.md#events).
- Unconfirmed: how many announcements one press of a doorbell makes and how
  far apart they are (the integration merges those less than 2 seconds
  apart), whether an H500 announces the rings of its doorbells from its own
  address as an H200 does, and whether a doorbell announces its rings only
  while a chime or a hub is paired with it. A packet capture of a few
  presses on UDP port 20005, with and without a chime or a hub paired,
  would confirm them.
  Details: [ring announcement](../devices/doorbells.md#ring-announcement-on-udp-port-20005).
- Unconfirmed: whether a doorbell reports its rings in its last alarm under
  the type `ring` or `doorbell`, which the integration takes as a press;
  only `motion` has been read so far. The diagnostics of a doorbell
  downloaded right after a press would confirm it.
  Details: [last alarm read](../devices/doorbells.md#last-alarm-read).
- Unconfirmed: whether the sensitivity of the package detection travels as
  a number or a text, and whether 0 is accepted, and the requests that read
  the settings of the area intrusion detection. A read and a write of the
  package detection on a D130, and a capture of the settings of a TC65,
  would confirm them.
  Details: [package detection](../devices/cameras/detection.md#package-detection)
  and [area intrusion detection](../devices/cameras/detection.md#area-intrusion-detection).
- Unconfirmed: how often the socket that receives the rings is lost in
  practice; it is only opened again when an entry registers a doorbell
  anew, as when an entry is reloaded. A warning *Doorbell ring listener lost
  its socket* in the log of a running installation would show it.
  Details: [how the integration receives rings](../protocols/events.md#how-the-integration-receives-rings).
- Unconfirmed: that a clock set in UTC shows the right local time during
  daylight saving time on every model and firmware. A C225 on firmware
  1.0.17 shows the right time that way, while a C200 on firmware 1.4.2 was
  seen right only with one hour more. A clock set in summer and read back
  with the *Device time* sensor would confirm it.
  Details: [setting the clock](../devices/cameras/system.md#setting-the-clock).
- Unconfirmed: whether a smart hub answers the reads of several paired
  devices in one request: the integration tries, and asks for each device
  on its own from the first refusal. The diagnostics of a smart hub with
  several devices paired and their event entities enabled, which tell
  whether the reads travel together, would confirm it.
  Details: [several devices in one query](../protocols/requests.md#several-children-in-one-query).
- Unconfirmed: the names under which a temperature and humidity sensor logs
  its comfort alerts other than *too dry*: an entry of an unknown name fires
  nothing. The log of a T310 or T315 after each alert would confirm them.
  Details: [event entities](../protocols/events.md#event-entities).
- Unconfirmed: that the humidity deviation of a temperature and humidity
  sensor is negative below its comfort range, as its temperature deviation
  is; the comfort sensors are disabled by default. A reading of the sensor
  while the air is drier than its comfort range would confirm it.
  Details: [temperature and humidity sensors](../devices/hub-children.md#t310-and-t315-temperature-and-humidity-sensors).
- Unconfirmed: whether a camera hub lists a camera, in either of its lists,
  under the identifier the camera reports in its own identity. A camera
  listed under another identifier is recognised as the product of its own
  entry by its MAC address alone; no hub is known to list a camera with the
  MAC address of the hub. The diagnostics of the hub and of the camera added
  on its own, side by side, would confirm it.
  Details: [one device per product](../devices/camera-hubs.md#one-device-per-product).
- Unconfirmed: the writes of the status LED of an S210 or S220 (the request
  of a chime, then the request of its other settings once the switch refuses
  it), of the temperature unit of a sensor paired with a camera hub, of the
  clock of a smart hub and of the minimum and maximum temperatures of a
  radiator valve at the outer bounds of their range (5 to 30 °C, or 41 to
  86 °F), and the restart of a paired device. The LED of a switch, the
  minimum and maximum temperatures of a valve and the restart are disabled
  by default. Each write made once on a real device,
  with the diagnostics before and after, would confirm it.
  Details: [battery light switches](../devices/hub-children.md#s210-and-s220-battery-light-switches),
  [writes of a valve](../devices/hub-children.md#writes) and
  [unconfirmed points of the smart hubs](../devices/hubs.md#unconfirmed-points).
- Unconfirmed: what the next schedule of a valve stands for, whether the
  boost and hold times of a KE110 are the ends of a running boost or hold
  (they hold past times while none runs), and the details of summer mode:
  these entities are read-only, and disabled by default. The diagnostics of
  a valve during a boost, a hold and summer mode would confirm them.
  Details: [KE110 radiator valve](../devices/hub-children.md#ke110-thermostatic-radiator-valve)
  and [summer mode](../devices/hub-children.md#summer-mode).
- Unconfirmed: the devices paired with an H110 on firmware other than
  1.4.4, on which a T100 answers its reads and its trigger log; the child
  lists of an H500 beyond the sensors seen in them (whether it lists
  cameras, buttons, switches or valves there); and the SPAKE2+ login of the
  H100 on firmware 1.7.10, which announces that login, but whose password
  form and channel cipher are not known. The diagnostics of each of these hubs with devices paired would
  confirm them.
  Details: [unconfirmed points of the smart hubs](../devices/hubs.md#unconfirmed-points),
  [H500](../devices/camera-hubs.md#h500) and
  [identification again after a firmware update](../protocols/discovery.md#identification-again-after-a-firmware-update).
- Unconfirmed: whether a camera hub that refuses the read of the cameras it
  lists apart as a request it does not know answers it later on the same
  firmware: such a hub is only asked again once the entry connects to it
  anew or the firmware of the hub changes. The diagnostics of such a hub
  after a reload, some days later, would tell.
  Details: [cameras listed apart](../devices/camera-hubs.md#cameras-listed-apart-getgeneraldevicelist).
- Unconfirmed: how a camera hub takes the devices its pairing search found
  (the integration sends it the list of the devices found alone, where a
  smart hub is sent back the whole answer of its search with the devices
  found in its list), the categories its search requests expect, and which
  device families it searches for beyond the categories it lists as
  accepted (`ipcamera`, `subg.trigger` and `subg.plugswitch` on an H500 on
  firmware 1.3.18). A pairing made with *Pair new device* on a camera hub,
  with debug logging on, would confirm them.
  Details: [pairing sequence](../devices/hubs.md#pairing-sequence) and
  [pairing on a camera hub](../devices/camera-hubs.md#pairing-and-unpairing).
- Unconfirmed: how soon a hub lists a device as offline once it stopped
  answering; a sensor whose battery was removed can stay listed as within
  reach for hours. The time a hub takes to list a device offline once its
  battery is out would tell.
  Details: [availability of a paired device](../devices/hub-children.md#availability).

## Helping confirm device behaviours

Reports from owners of these devices are welcome, with the diagnostics
attached. The points listed under
[Behaviours not confirmed on real devices](#behaviours-not-confirmed-on-real-devices)
can be confirmed with captures from real devices, without any new code.
Enable debug logging (see [Debug logs](troubleshooting.md#debug-logs)), do
one of the following, then download the diagnostics of the entry and the
log, and attach both to your report (see
[Reporting a problem](troubleshooting.md#reporting-a-problem)):

- enable the *Comfort* event and the comfort sensors of a temperature and
  humidity sensor, and wait for an alert, in particular below the comfort
  range;
- pair a new device with *Pair new device* on a camera hub;
- put a radiator valve in summer mode in the Tapo app; start a boost or a
  hold on a KE110;
- change the temperature unit of a sensor paired with a camera hub, enable
  and switch the LED of an S210 or S220, enable the minimum and maximum
  temperatures of a radiator valve and set them to the ends of their range
  (5 and 30 °C), or restart a paired device;
- take the battery out of a paired device and note how long the hub takes
  to list it as offline;
- press a doorbell, then download the diagnostics of its entry at once, so
  that its last alarm shows how it reports a press;
- press *Synchronize clock* on a camera or doorbell during daylight saving
  time, and compare its *Device time* sensor with the time of Home
  Assistant.
