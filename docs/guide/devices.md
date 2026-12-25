# Supported devices

This page lists the device types the integration drives, what each of them
gets in Home Assistant, and the status of each model.

The integration drives the devices that speak the current local protocol of
the Tapo cameras, the Tapo chimes, and the Tapo and Kasa hubs with the
devices paired with them. The models below are examples of each family; any
device of a family is expected to work the same way, each getting the
entities of the settings it reports. The integration decides on what a
device announces rather than on its model name.

## Statuses

- **Supported**: the integration drives the model, and the way the model
  talks is confirmed by real devices of that model: answers captured from
  such a device, or a released implementation in use with it.
- **Untested**: the integration drives the model like the other models of
  its family, but no capture and no released implementation shows how this
  model answers, and it has not been tried on a real device yet.
- **Not yet supported**: the integration does not drive it yet. Support for
  more device types will be added over time.

A status describes a model as a whole. The behaviours still to confirm on
real devices, whatever their status, are listed in
[Test status](test-status.md#behaviours-not-confirmed-on-real-devices), and
reports from owners of these devices are welcome (see
[Helping confirm device behaviours](test-status.md#helping-confirm-device-behaviours)).

## Devices reached directly

| Family | Examples | What it gets | Status |
|---|---|---|---|
| Cameras on mains power, Wi-Fi or Ethernet | C100 (fixed), C225 (pan and tilt), C246D (dual lens) | With the camera account: high and standard definition streams of each lens, detections, clock synchronisation. Always: stills, speaker, settings, alarm, lamps, pan and tilt, recordings of the memory card, firmware updates | Supported, for example the C100, C110, C120, C200, C210, C220, C225, C310, C320WS, C500, C510W, C520WS, TC70, and the floodlight and spotlight cameras C325WB, C720, TC40 and TC55. Untested: the dual-lens C246D, C545D and C575D, and the C121, C230, C51A, C530W, C560WS, C840, TC46 and TC71 |
| Wired doorbells | D225 | As a camera, plus the ring event, package detection and quick responses | Supported: D130. Untested: D225. The hybrid D235 (Supported) and D260 (Untested) are described below the table |
| Battery cameras and doorbells reached directly | C460, D205, TD21 | Stills, settings, alarm, firmware updates and, for a doorbell, the ring event. No stream and no detection: they sleep between their own detections | Supported, for example the C410, C420, C425, C460, C610, TC82, D205 and TD21. Untested: C235WB, C411, C615F, TC90, D210 and TD20 |
| Camera hubs | H200, H500 | The hub itself (siren, memory card, settings, firmware updates, pairing); the battery cameras and doorbells of its child list, as an H200 lists them, which get stills, speaker, settings, lamps, alarm, recordings of the memory card of the hub and firmware updates through the hub; the cameras and doorbells it lists apart from its child list, as an H200 from firmware 1.6 lists the Wi-Fi cameras that keep their recordings on it and an H500 lists its cameras, which only get the three diagnostic binary sensors of that list (see [Known limitations](limitations.md#hubs-and-paired-devices)); and the sensors, buttons, switches and valves paired with it, as listed below. A camera or doorbell added on its own as well is left to its own entry (see [A camera added on its own and through its hub](configuration.md#a-camera-added-on-its-own-and-through-its-hub)) | Supported: H200, H500. The cameras and doorbells of a child list: Supported for the C420, C425 and D230, Untested for the C400. The cameras a camera hub lists apart: Supported, with the three diagnostic binary sensors only |
| Smart hubs | Tapo H100, Kasa KH100 | The hub itself (siren, status LED, firmware updates, clock, pairing) and the sensors, buttons, switches and valves paired with it, as listed below | Supported: H100, KH100 |
| Smart hub with infrared remotes | Tapo H110 | As a smart hub, for the devices paired over its radio; its infrared remotes are left out (see [Not yet supported](#not-yet-supported)) | Supported: H110. Untested: H110C, known by name only. Its infrared remotes: Not yet supported |
| Chimes | D100C | Ring on demand, ringtone, volume and duration of each paired doorbell, firmware versions, automatic updates, cloud connection, device time | Supported: D100C |

A doorbell that runs either on a battery or on the doorbell wiring, the
D235 (Supported) and the D260 (Untested), is driven as a wired doorbell,
with its live video and detections, while it runs on the wiring and is
kept awake (the "always on" mode of the Tapo app), and as a battery
doorbell otherwise. Kept awake, a D235 still reports its battery, which
keeps its battery sensors, and serves its live video from firmware 1.1.14
on. Unconfirmed: whether such a doorbell, kept awake, serves the
detections of the camera account (ONVIF).

Unconfirmed: a Kasa camera that announces the Tapo camera family is driven
as a Tapo camera; no such model is known. The Kasa KC401 and KC420WS serve
their video over the Kasa stream of the first generation, on HTTPS port
19443, and are listed under [Not yet supported](#not-yet-supported).

Details: [Tapo cameras](../devices/cameras/README.md#what-a-camera-gets),
[battery and solar devices](../devices/cameras/power.md#models),
[doorbells](../devices/doorbells.md#models),
[camera hubs](../devices/camera-hubs.md#models-and-identification),
[smart hubs](../devices/hubs.md#models),
[infrared functions of the H110](../devices/ir-hubs.md#models),
[chimes](../devices/chimes.md#models).

## Devices paired with a hub

These battery devices talk to their hub over a low-power radio, and the hub
relays everything Home Assistant reads or writes. Each one is a device of
its own in Home Assistant, linked to its hub.

| Family | Examples | What it gets | Status |
|---|---|---|---|
| Motion sensors | T100 | Motion, motion events | Supported |
| Contact sensors | T110 | Open or closed, opening, closing and left-open events | Supported |
| Water leak sensors | T300 | Leak, leak status and alarm, time of the last leak, leak events | Supported |
| Temperature and humidity sensors | T310, T315 | Temperature, humidity, comfort state and warnings, temperature unit, comfort events | Supported |
| Buttons and remote dimmers | S200B (button with a dial), S200D (remote dimmer) | Single and double presses as events, and the turns of the dial with their angle | Supported |
| Battery light switches | S210 (one gang), S220 (two gangs) | One device per gang: the switch, its status LED, its usage time, press events | Supported |
| Radiator valves | KE100, KE110 | A thermostat, the temperature offset, set point range and child lock, the state of the valve and its next schedule (KE100 from firmware 2.15.0, KE110); the KE110 also measures humidity and reports its boost and hold | Supported |
| Sensors, buttons and switches paired with a camera hub | T100, T110, T310, S200B on an H200 or H500 | The same entities as with a smart hub. An S200B on firmware 1.13.0 paired with an H200 on firmware 1.6.1 logs no press, and so fires no event there | Supported. Unconfirmed: radiator valves paired with a camera hub |
| Other devices of the same radio | | The entities every paired device has: battery, signal, radio noise, firmware updates, restart and unpairing | Untested |

Every paired device also gets its low battery warning, its battery level
when it reports one, the strength and level of its signal, the noise level
of the radio, the interval at which it reports, its connection to the
TP-Link cloud, firmware updates, a restart button and an unpairing button,
as far as it reports them.

The devices paired with a hub come with the entry of their hub: they are
added and removed with it, without an entry of their own (see
[Devices paired with a hub](configuration.md#devices-paired-with-a-hub)).

Details: [every hub child type](../devices/hub-children.md#categories-and-models),
[entities common to every child](../devices/hub-children.md#entities-common-to-every-child),
[devices paired with a camera hub](../devices/camera-hubs.md#paired-devices).

## Not yet supported

Support for more device types will be added over time. Until then, these
devices are not driven by the integration:

| Device type | Example models | Notes | Status |
|---|---|---|---|
| Plugs and power strips | P100, P110, P300, HS100, HS300, KP115 | Tapo and Kasa plugs: use another integration of Home Assistant for them | Not yet supported |
| Bulbs and light strips | L530, L900, KL130 | Tapo and Kasa bulbs and light strips: use another integration of Home Assistant for them | Not yet supported |
| Wi-Fi wall switches, dimmers and fan controls | S500, S505D, HS200, KS220, KS240 | Tapo and Kasa Wi-Fi switches: use another integration of Home Assistant for them | Not yet supported |
| Infrared remotes stored in an H110 | | They get no device and no entity, and are only listed in the diagnostics of the hub | Not yet supported |
| Smart locks | DL100, DL110, DL130 | They are not paired with a hub, and every lock on recent firmware needs, for each local session, a key handed out by the TP-Link cloud | Not yet supported |
| Robot vacuums | RV20 Max Plus, RV30 Max | The config flow reports them as not supported | Not yet supported |
| First generation of Kasa devices | EC60, KC100, KC200 | The config flow reports them as not supported, as it does for the Kasa plugs, switches and bulbs of the same line | Not yet supported |
| Kasa cameras KC401 and KC420WS | KC401, KC420WS | They serve their video over the Kasa stream of the first generation, on HTTPS port 19443, which the integration does not speak; no control path is known for them | Not yet supported |
| Kasa hub KH300 and its cameras | KH300, KC300 | They speak another protocol | Not yet supported |
| Kasa video doorbell | KD110 | It serves its video over the Kasa stream of the first generation, on HTTPS port 19443, which the integration does not speak; no control path is known for it | Not yet supported |

Details: [why a model is not supported](../devices/README.md#why-a-model-is-not-supported),
[what happens to an unsupported device](../devices/README.md#what-happens-to-an-unsupported-device),
[plugs and switches](../devices/plugs-and-switches.md),
[lighting](../devices/lighting.md), [locks](../devices/locks.md),
[robot vacuums](../devices/robot-vacuums.md),
[infrared remotes](../devices/ir-hubs.md#what-the-integration-does-today),
[Kasa cameras of the first generation](../devices/cameras/README.md#kasa-cameras-of-the-first-generation).

## Every known model

The [catalogue of models](../devices/README.md#catalogue-of-models) lists
every known Tapo and Kasa model with its family, the way it talks and its
status, and [catalogue.json](../devices/catalogue.json) holds the same
catalogue in a machine-readable form. The catalogue tells only whether the
integration drives a model: its *Supported* covers both the Supported and
the Untested models of this page, and its *Not supported* the models listed
under [Not yet supported](#not-yet-supported).

Among the models the catalogue marks *Supported*, these are Untested: C121,
C230, C235WB, C246D, C400, C411, C51A, C530W, C545D, C560WS, C575D, C615F,
C840, TC46, TC71, TC90, D210, D225, D260, TD20 and H110C. Every other model
it marks *Supported* is Supported.
