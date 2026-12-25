# Configuration

This page describes what a device needs before it is added, how it is
added, the options of an entry, and how devices are reauthenticated,
reconfigured, paired, unpaired, deleted and removed afterwards.

## Requirements in detail

- Home Assistant 2026.11.0 or later.
- The device on the same local network as Home Assistant, reachable on the
  ports listed under [Network ports](#network-ports).
- For cameras, doorbells and hubs: **Third-party compatibility** enabled in
  the Tapo app, under **Me → Third-Party Services → Third-Party
  Compatibility** (**Me → Tapo Lab** on older app versions). Firmware
  released from late 2025 onwards refuses the logins of any application
  other than the Tapo apps until it is on. The setting belongs to the
  TP-Link account and is pushed to every device of the account; a device
  that is offline when it is turned on does not get it.
- The password of the TP-Link account the device is registered to; for a
  chime or a smart hub, its e-mail address too.
- Optional, for the video streams, the detections and the clock
  synchronisation of a camera or doorbell on mains power: a **camera
  account**, created in the Tapo app in the settings of the device under
  **Advanced settings → Camera account**. It is separate from the TP-Link
  account. A battery powered camera or doorbell takes none.
- FFmpeg, for the speaker and the recordings: included in Home Assistant OS
  and in the container image, and to be installed on the host of an
  installation in a Python virtual environment.
- defusedxml >=0.7.1, installed automatically by Home Assistant.

Details: [third-party compatibility](../devices/cameras/system.md#third-party-compatibility),
[accounts of a camera](../devices/cameras/system.md#accounts-of-a-camera),
[the account a camera expects](../protocols/camera-channel.md#account-the-device-expects),
[the camera account of the video streams](../protocols/media.md#account).

## Network ports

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

The devices paired with a hub need nothing more: Home Assistant only talks
to their hub.

Details: [transports and ports](../devices/README.md#transports-and-ports),
[identification on ports 20002 and 20004](../protocols/discovery.md#udp-discovery-on-ports-20002-and-20004),
[the media session on port 8800](../protocols/media.md#media-session-on-tcp-8800),
[RTSP](../protocols/media.md#rtsp),
[ONVIF events](../protocols/events.md#onvif-events),
[doorbell rings](../protocols/events.md#doorbell-rings).

## Adding a device

Add each device from **Settings → Devices & services → Add integration →
Tapo / Kasa**. To add several devices, add the integration once per device;
the devices paired with a hub come with the entry of the hub (see
[Devices paired with a hub](#devices-paired-with-a-hub)).

Step overview:

1. **Add a TP-Link device**
   - **Host**: IP address or hostname of the device on your network.
   - **Port**: leave empty to let the integration find it. Only needed for
     a device reached through a forwarded port.
   - The device is then identified, without any credential, while a
     progress screen is shown: the integration learns how it logs in and,
     on the local network, its MAC address, which identifies the entry. A
     device that already has an entry stops the flow, and its entry takes
     the new address.
2. **TP-Link account**, for a camera, a doorbell or a camera hub (H200,
   H500)
   - **Password**: password of the TP-Link account the device is registered
     to, the one you sign in to the Tapo app with. The device checks it
     itself and accepts no other account to be controlled, which is why it
     comes first: with it, the integration identifies the device, learns
     what it offers and drives everything but the live video and the
     detections. Only the password is asked for; it is only sent to the
     device, never to the cloud.
3. **TP-Link account**, for a chime or a smart hub (H100, H110, KH100)
   - **Email**: e-mail address of the TP-Link account, written exactly as
     in the Tapo app.
   - **Password**: password of the TP-Link account.
4. **Camera account**, for a camera or a doorbell on mains power only
   - **Username** and **Password** of the camera account created in the
     Tapo app, under **Advanced settings → Camera account** in the settings
     of the device. It is a separate account of the camera itself, not the
     TP-Link account, and serves only the live video streams and the
     detections. They are checked by opening the standard definition stream
     of the device.
   - Leave both fields empty to set the device up without streams and
     detections; the account can be added later (see
     [Reauthentication and reconfiguration](#reauthentication-and-reconfiguration)).

Each submitted form logs in to the device exactly once: devices suspend
logins for a while after a few refused attempts, about 30 minutes on the
cameras (see [Credentials and logins](troubleshooting.md#credentials-and-logins)).
Check the password before submitting the form. Errors are shown on the form
so the input can be corrected.

Details: [identification of a device](../protocols/discovery.md#how-the-integration-does-it),
[the config flow](../integration/architecture.md#config-flow),
[the lockout of the logins](../protocols/camera-channel.md#lockout).

## Moving a device from another integration

This integration has its own domain, `tapo_kasa`: the entries, entities and
automations of another integration that drove the same device are not
migrated. Remove the entry of a device from the other integration before
adding the device here: a device accepts only a few sessions at a time.
Another program that listens for the doorbell rings on UDP port 20005 and
shares the port, as Home Assistant does, receives every ring too; one that
holds the port alone keeps the rings from Home Assistant, which then learns them only when the doorbells are read (see
[Doorbell rings](troubleshooting.md#doorbell-rings)).

The same holds for a hub already set up in another integration: remove it
there before adding it here (see
[Sharing a device with another integration](limitations.md#sharing-a-device-with-another-integration)).
What this integration does not offer is listed under
[Features not offered](limitations.md#features-not-offered).

Details: [concurrency and connection reuse](../protocols/camera-channel.md#concurrency-and-connection-reuse),
[how the integration receives the rings](../protocols/events.md#how-the-integration-receives-rings).

## Automatic discovery

- Home Assistant's DHCP discovery recognises the host names the devices
  announce, which start with their model: followed by the end of their MAC
  address for the cameras (C…, TC…), the doorbells and chimes (D…, TD…) and
  the camera hubs (H200, H500). The smart hubs announce their model alone or
  followed by more text, as devices of other makers do, so their host name
  only counts together with a TP-Link range of MAC addresses of their line:
  `3C:52:A1`, `9C:A2:F4` and `18:69:45` for the Tapo hubs (H100, H110), and
  `F0:A7:31`, `A8:42:A1` and `0C:EF:15` for the Kasa hub (KH100).
- A device that is not configured yet is identified and shown under
  *Discovered* in **Settings → Devices & services**; confirming it continues
  with the account it logs in with. It can also be ignored.
- A camera or doorbell that a hub set up here lists is offered all the
  same, and its confirmation names the hub, which does not show the device
  once it is added (see
  [A camera added on its own and through its hub](#a-camera-added-on-its-own-and-through-its-hub)).
  The hub is named before the account is asked for when it lists the device
  with the MAC address of the device. When it lists the device with another
  MAC address, as a camera hub firmware listing a camera with the MAC
  address of the hub would (no firmware is known to do so), only the
  identifier the device reports once logged in to tells it: the hub is then
  named right after the account is accepted, before the device is added.
- No range of MAC addresses is used on its own, since the devices share
  their ranges with other TP-Link products: a device that announces another
  host name, or a smart hub in another range, is not discovered, and is
  added by its address.
- When a configured device, hubs included, shows up at a new IP address, its
  entry takes the new address and is reloaded; no reconfiguration is needed.
  A configured device is recognised by its MAC address, whatever host name
  it announces.

Details: [DHCP host names](../protocols/discovery.md#dhcp-host-names),
[discovery of a device a hub lists](../devices/camera-hubs.md#one-device-per-product).

## Options

Options (**Settings → Devices & services → Tapo / Kasa → ⚙ Configure**),
offered to the entries of cameras and doorbells and to the entries of smart
hubs (H100, H110, KH100):

- **Stream transport** (entries with a camera account): how the video
  streams are carried from the device: TCP (default), UDP, UDP multicast or
  HTTP. TCP works on every network: change it only when the streams do not
  play.
- **Synchronize the clock** (off by default): sets the clock of the device
  to the time of Home Assistant when the entry is set up, then every hour,
  for a device that is kept off the internet and cannot reach a time server.
  A camera or doorbell takes the time through ONVIF, which is why it needs
  the camera account, and keeps its time zone and daylight saving setting. A
  smart hub takes the time directly, with the offset from UTC and the time
  zone it last reported.

The entry is reloaded when the options change. Both options of a camera or
doorbell need its camera account: without it, **Configure** only tells so.
The account is added with **Reconfigure**, except on a battery powered
camera or doorbell, which takes none. An entry whose camera account is
removed loses its options. The entries of chimes and camera hubs have no
options. A *Synchronize clock* button sets the clock once, whatever the
option says (see [Buttons](entities.md#buttons)).

Details: [RTSP sessions, limits and transport](../protocols/media.md#sessions-limits-and-transport),
[setting the clock of a camera](../devices/cameras/system.md#setting-the-clock),
[the clock of a smart hub](../devices/cameras/system.md#chime-and-hubs),
[clock synchronisation](../integration/architecture.md#clock-synchronisation).

## Reauthentication and reconfiguration

- **Reauthenticate**: offered automatically when the device refuses the
  stored credentials. Enter the current password of the TP-Link account
  (and its e-mail address for a chime or a smart hub). For a camera, a
  doorbell or a hub, also check that **Third-party compatibility** is still
  enabled in the Tapo app.
- **Reconfigure** (**⋮ → Reconfigure** on the entry): choose what to change.
  - **Address of the device**: a new host and port. The device is
    identified again and logged in to with the stored credentials, and must
    be the device of this entry.
  - **Camera account**: change, add or remove the camera account. The
    password is never shown again and must be entered each time; both
    fields left empty remove the account, and the device then has no
    streams and no detections. This choice is offered for cameras and
    doorbells on mains power only.

A device that changes its address on the local network needs no
reconfiguration: its entry follows it (see
[Automatic discovery](#automatic-discovery)).

Details: [the config flow](../integration/architecture.md#config-flow),
[when stored parameters go stale](../protocols/discovery.md#when-stored-parameters-go-stale).

## Devices paired with a hub

A device paired with a hub comes with the entry of its hub: a sensor,
button, switch or valve is only reached through it. A device paired with
the hub after the setup gets its entities at the next read of the hub, and
a camera paired with a hub that sleeps through the setup gets its entities
when it wakes up.

A camera or doorbell paired with a hub that is also on the network can be
added on its own as well, by its address or from its discovery, and Home
Assistant still shows it once (see
[A camera added on its own and through its hub](#a-camera-added-on-its-own-and-through-its-hub)).

A camera hub lists its paired devices in two ways: the battery cameras and
doorbells and the sub-GHz devices of its child list, as an H200 lists them,
and the cameras and doorbells it lists apart from its child list, as an H200
from firmware 1.6 lists the Wi-Fi cameras that keep their recordings on it
and an H500 lists its cameras. A camera listed apart gets a device with
three diagnostic binary sensors only (see
[Binary sensors](entities.md#binary-sensors)).

Details: [the child list of a smart hub](../devices/hubs.md#child-list),
[the devices paired with a camera hub](../devices/camera-hubs.md#paired-devices),
[cameras listed apart](../devices/camera-hubs.md#cameras-listed-apart-getgeneraldevicelist).

## A camera added on its own and through its hub

Home Assistant shows one device per product: a camera or doorbell paired
with a hub can also be added on its own, by its address, and is then reached
directly with everything it offers that way instead of through the hub; the
hub takes it back, with the device and entities it had, once that entry is
deleted or disabled, all without a reload.

- Its own entry reaches it directly, with everything it offers that way, as
  listed under [Supported devices](devices.md#devices-reached-directly): a
  camera on mains power gets its streams and detections with the camera
  account.
- The hub entry does not show it: its device and its entities through the
  hub are removed, and the hub sends it nothing, while the camera stays
  paired with the hub, which keeps listing it. What only the hub offers for
  it, such as the recordings it keeps on the memory card of the hub or the
  three settings the hub lists for a camera listed apart, is not shown
  then, apart from the diagnostics of the hub.
- This holds whatever the state of its own entry: set up, waiting for the
  device or failing.
- **Show a camera through its hub again**: delete or disable the entry the
  camera was added with on its own. The hub shows it again at once, with the
  device, entities and settings it had, or, for a camera the hub does not
  list at that moment, once a list of the hub read in full holds it again;
  after a deletion, its entities get back their entity IDs too, while after
  a disable the entities of the disabled entry keep theirs, so those of the
  hub may take new ones.

Details: [one device per product](../devices/camera-hubs.md#one-device-per-product),
[device registry of a camera hub](../devices/camera-hubs.md#device-registry).

## Pairing and unpairing

- **Pair new device**: put the new sensor, button, switch or valve in
  pairing mode, then press the *Pair new device* button of the hub. The hub
  searches for devices in pairing mode for as long as it announces, about
  half a minute, and pairs those it finds. The device appears with its
  entities once the hub has paired it, without a reload. A device paired
  from the Tapo app appears the same way, at the next read of the hub.
- **Unpair device**: the *Unpair device* button of a device paired with a
  hub, disabled by default, makes the hub forget it; the device then leaves
  Home Assistant at once. To use it again, pair it again.
- A camera or doorbell paired with a camera hub has no *Unpair device*
  button: it is unpaired from the hub in the Tapo app, and then leaves Home
  Assistant by itself.

Details: [pairing and unpairing on a smart hub](../devices/hubs.md#pairing-and-unpairing),
[pairing and unpairing on a camera hub](../devices/camera-hubs.md#pairing-and-unpairing).

## Deleting a device

A single device is deleted from its page in **Settings → Devices & services
→ Devices** (**⋮ → Delete**). This **Delete device** action is available
once the entry does not report the device: a device that left its hub, such
as a camera unpaired from it, a device that the latest complete list of its
hub left out, or a device that the hub may have stopped listing, its latest
list not being read in full, as a camera hub answers without any list once
its last device is unpaired, or refuses the list of the cameras it lists
apart or answers it without their section. Its repair issues go with it,
and a device deleted this way comes back if a complete list of the hub
holds it again.
Any other deletion is refused, with a message that tells why and what to do
instead:

- The device the entry was added with, a hub included: delete the entry
  instead, which also removes the devices paired with a hub (see
  [Removing an entry](#removing-an-entry)).
- A sensor, button, switch or valve listed as paired by the latest list of
  the hub, read in full: unpair it with its *Unpair device* button or in the
  Tapo app; it then leaves Home Assistant by itself, or can be deleted.
- A camera or doorbell listed as paired by the latest list of the hub, read
  in full, which has no *Unpair device* button: unpair it from the hub in
  the Tapo app; it then leaves Home Assistant by itself, or can be deleted.
- A camera listed by the latest list, read in full, of the cameras a hub
  lists apart from its child list, as an H500 lists its cameras: remove it
  from the hub in the Tapo app; it then leaves Home Assistant by itself, or
  can be deleted.

Details: [device registry](../integration/architecture.md#device-registry),
[device registry of a camera hub](../devices/camera-hubs.md#device-registry).

## Removing an entry

1. Go to **Settings → Devices & services → Tapo / Kasa**.
2. Open the ⋮ menu of the entry and select **Delete**.

All devices and entities of the entry, those of the devices paired with a
hub included, are removed, together with its repair issues, its cached
recordings and the record it keeps of the cameras its hub lists apart.

Deleting the entry of a camera or doorbell that was also paired with a hub
gives it back to the hub, which shows it again with the device and entities
it had: at once when the latest list of the camera that the hub answered in
full since the entry connected to it holds the camera, even while later
reads of that list fail or come cut short, and otherwise once a list of the
hub read in full holds it again, as for a camera whose child list has not
been read in full since that connection, or whose list of the cameras listed
apart the hub has refused, held back or cut short at every read since then.

Nothing is changed on the device: its settings stay as they were last
written, the devices paired with a hub stay paired with it, and the camera
account and **Third-party compatibility** stay as they are in the Tapo app,
where you can remove or disable them if nothing else uses them.

To remove the integration itself, uninstall it from the Marketplace, or
delete the `custom_components/tapo_kasa` folder for a manual installation,
and restart Home Assistant.

Details: [setup, unload and removal](../integration/architecture.md#setup-unload-and-removal).
