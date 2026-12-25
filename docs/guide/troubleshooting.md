# Troubleshooting

This page goes through the messages, repair issues and symptoms you may meet,
with what they mean and what to do.

## Adding a device

The device cannot be found or added:

- *The device is unreachable or did not answer in time*: check the address
  of the device and that the [network ports](configuration.md#network-ports)
  it uses are not blocked between Home Assistant and the device, by a
  firewall or a separate VLAN.
- *The device or its login scheme is not supported*: the device is not one
  of the [supported devices](devices.md), or announces a login scheme the
  integration does not speak. Update its firmware with the Tapo app and try
  again.
- *The device is already configured*: the device already has an entry, which
  then uses the address entered.
- Automatic discovery relies on the DHCP discovery of Home Assistant, part
  of its default configuration; devices on another subnet, or announcing
  another host name than their model, are not discovered and must be added
  by address (see [Automatic discovery](configuration.md#automatic-discovery)).
- Reconfiguration aborted with *The device at this address is not the one of
  this entry*: the address entered leads to another device; enter the
  address of the device of the entry, or add the other device as a new
  entry.

Details: [identification without UDP](../protocols/discovery.md#identification-without-udp),
[DHCP host names](../protocols/discovery.md#dhcp-host-names) and
[what happens to an unsupported device](../devices/README.md#what-happens-to-an-unsupported-device).

## Credentials and logins

Credentials refused:

- *The device refused the credentials*: use the password of the TP-Link
  account the device is registered to (the e-mail address too for a chime or
  a smart hub, written exactly as in the Tapo app), and for a camera, a
  doorbell or a hub, check that **Third-party compatibility** is enabled in
  the Tapo app, under **Me → Third-Party Services → Third-Party
  Compatibility** (**Me → Tapo Lab** on older app versions).
- When the device refuses the stored credentials later, for example after a
  password change, a reauthentication is offered in **Settings → Devices &
  services** (see
  [Reauthentication and reconfiguration](configuration.md#reauthentication-and-reconfiguration)).
  From that refusal on, the entry sends the device no other login until it
  is reloaded, as a reauthentication or a reconfiguration does, so that
  repeated refused logins do not make the device suspend its logins. The
  reauthentication form also reminds you of **Third-party compatibility**:
  a camera, a doorbell or a hub on which it is off may refuse the password
  itself.

Logins suspended:

- *The device suspended logins after too many failed attempts, try again in
  N min*, or repair *… suspended logins*: devices lock their login for a
  while, about 30 minutes, after a few refused attempts. Wait for the time
  shown before trying again. A configured entry waits by itself and retries
  once the device accepts logins again, and the repair disappears then.
- Make sure no other application, such as another integration or a script,
  tries to log in to the device with an old password.

Details: [lockout of the camera channel](../protocols/camera-channel.md#lockout),
[lockout of the SPAKE2+ login](../protocols/tpap.md#lockout) and
[login guard and suspended logins](../protocols/transports.md#login-guard-and-suspended-logins).

## Repair issues

Local applications turned away, error *The device turns local applications
away* or repair *… refuses the login of Home Assistant*:

- The device refuses the handshake itself, whatever the credentials: a smart
  hub or a chime answers its login with an HTTP 403 status, and a camera or
  a camera hub answers it with error code -40211 without offering any other
  login, or refuses the start of its SPAKE2+ login with error code -40211 or
  -40209. The repair is raised at the first such refusal, at setup as
  later.
- In the Tapo app, with the device online, turn **Third-Party
  Compatibility** on under **Me → Third-Party Services**, or off and on
  again if it is already on; restart the device if it still refuses.
- A configured entry tries again by itself, no sooner than 30 seconds later,
  then less and less often; the repair disappears at the next successful
  login. No reauthentication is asked for, since the credentials are not in
  question.
- Error code -40211 alone is not a fault: it is also how firmware that moved
  to the SPAKE2+ login answers the earlier login. The device is then asked
  how it logs in, and the integration switches to the SPAKE2+ login by
  itself.

Login scheme changed, error *The device moved to another login scheme* or
repair *… changed its login scheme*:

- After a firmware update, the device no longer accepts the login it was set
  up with, and the integration could not log in with the new one either, at
  two setup attempts since the last successful login, since a device that is
  starting may not offer its new login yet.
- Update the integration, check the account in the Tapo app, then
  reconfigure the address of the device so that it is identified again. The
  repair disappears at the next successful login.
- A device whose address offers a weaker login than the one it used, such as
  the key exchange of older firmware after KLAP or SPAKE2+, or the older
  camera login after SPAKE2+, is refused the same way, so that the password
  is never sent in a weaker form to whatever answers at that address.

Repair *… is unreachable*: a device on mains power reached directly has not
answered for 2 hours, or the setup of an entry has kept failing for 2 hours
because its device does not answer. Check that it is powered on and
connected, and reconfigure the address of the entry if it changed. The
repair disappears once the device answers again.

Repair *The SD card of … needs attention*: the device reports a problem with
its memory card. Check the card in the Tapo app, then format or replace it.
The repair disappears once the card is healthy again.

The repair *… suspended logins* is described under
[Credentials and logins](#credentials-and-logins), and the repair
*Detections of … are not received* under [Detections](#detections).

Details: [third-party compatibility of a camera](../protocols/camera-channel.md#third-party-compatibility-in-the-tapo-app),
[third-party compatibility of a smart hub](../devices/hubs.md#third-party-compatibility),
[identification again after a firmware update](../protocols/discovery.md#identification-again-after-a-firmware-update),
[how the integration follows a change of scheme](../protocols/tpap.md#how-the-integration-follows-a-change-of-scheme),
[memory card](../devices/cameras/storage-and-recordings.md#memory-card) and
[repairs](../integration/architecture.md#repairs).

## Camera account and streams

Camera account refused or stream not opened:

- *The device refused the camera account*: check its username and password
  in the Tapo app, under the settings of the device, **Advanced settings →
  Camera account**. It is not the TP-Link account.
- *The video stream of the device could not be opened*: check that the
  camera account exists and that port 554 of the device is reachable; a
  camera already streaming to several viewers may refuse another one.
- *Fill in both the username and the password, or leave both empty*: the
  camera account takes both fields, or none.

Details: [RTSP account](../protocols/media.md#account),
[RTSP sessions and limits](../protocols/media.md#sessions-limits-and-transport)
and [accounts of a camera](../devices/cameras/system.md#accounts-of-a-camera).

## Detections

Repair *Detections of … are not received*: it is raised after 5 failed
attempts in a row to receive the detections, whose sensors stay unavailable
meanwhile, and disappears by itself once they are received again. Its
description gives the reason:

- the camera account is refused: check it in the Tapo app, then reconfigure
  the camera account of the entry with the same username and password;
- the device does not offer its detections through ONVIF: update its
  firmware;
- the device cannot be reached on its ONVIF port: check that it is powered
  and connected, and that port 2020 is not blocked;
- the device keeps refusing the subscription: restart the device.

Details: [how the integration subscribes to detections](../protocols/events.md#how-the-integration-subscribes)
and [faults and errors of the ONVIF service](../protocols/events.md#faults-and-errors).

## Doorbell rings

Doorbell rings not received:

- A warning *Doorbell rings cannot be received on UDP port 20005* in the log
  means the port could not be opened, usually because another program holds
  it without sharing it. Rings are then only learned when the doorbell is
  read. The programs that share the port, as Home Assistant does, each
  receive every ring. A warning *Doorbell ring listener lost its socket*
  means the port was lost while running: it is opened again when an entry
  registers a doorbell anew, as when an entry is reloaded.
- A warning *Ring announced by … is lost: none of its doorbells (…) reports
  it as its last alarm* means a hub announced a ring that none of its
  doorbells reports: the firmware of the doorbell that rang does not report
  its rings in its last alarm, so the rings announced through the hub are
  lost for it. It is logged once while the entry is loaded.
- Check that a chime or a hub is paired with the doorbell in the Tapo app.
- Otherwise, check that the announcements reach Home Assistant: a firewall on
  its host, a separate VLAN, or a container without host networking can
  block them.

Details: [ring announcement](../devices/doorbells.md#ring-announcement-on-udp-port-20005)
and [how the integration receives rings](../protocols/events.md#how-the-integration-receives-rings).

## Devices paired with a hub

- A camera or doorbell no longer shown through its hub: it has an entry of
  its own, even one that fails to set up or is not loaded, which the hub
  leaves it to. Delete or disable that entry to show the camera through the
  hub again (see
  [A camera added on its own and through its hub](configuration.md#a-camera-added-on-its-own-and-through-its-hub)).
  The diagnostics of the hub tell, for each device it lists, whether another
  entry holds it.
- *The hub reports the device as offline*: the device is out of reach of the
  radio of its hub, or its battery is flat. Its entities stay unavailable
  until the hub lists it within reach again; the log tells when a device
  goes out of reach and comes back.
- A device unpaired in the Tapo app leaves Home Assistant once 3 complete
  lists of the hub in a row miss it. Until then, or for a device the hub no
  longer lists, **Delete device** on its page removes it. While the latest
  list of the hub, read in full, still holds the device, **Delete device** is
  refused with what to do instead, such as *… is still paired with …:
  unpair it with its Unpair device button or in the Tapo app, after which it
  leaves Home Assistant by itself or can be deleted*. A device of a hub
  whose latest list was not read in full, or a camera listed apart by a hub
  that refuses the list of these cameras or answers it without their
  section, can be deleted; it comes back once a list read in full holds it
  again, which for such a camera comes once the hub answers that list again
  (see [Devices paired with a hub](data-updates.md#devices-paired-with-a-hub)
  and [Deleting a device](configuration.md#deleting-a-device)). Meanwhile,
  its *Unpair device* button fails with *The device is no longer paired with
  its hub and can be deleted from its device page*.
- No camera listed apart by a camera hub: a hub that refuses the list of
  these cameras as a request it does not know, before it answered that list
  since the entry connected to it, does not have that list, and shows no
  camera listed apart until the entry is reloaded or the firmware of the hub
  changes. The cameras it listed before stay unavailable meanwhile, can be
  deleted from their page, and leave when an entry of their own holds them.
  The diagnostics of the hub entry tell it: the `general_list` of the hub
  shows `refused: true`, with no `general_cameras` under `backoff`, while a
  read that is only held back shows `refused: false` and a `general_cameras`
  entry under `backoff`. The log tells *Cameras listed apart not read (…):
  the hub does not have the list, asked again at the next connection* at
  debug level, once per connection, when the hub refuses the list: enable
  debug logging first, then reload the entry to see it.
- *Pair new device* fails with the reason the hub gives when the hub refuses
  to start the search. Once the search started, it logs how many devices
  were paired, *… found no device in pairing mode* when none was found, and a
  warning when the search failed. *The hub is already searching for devices
  to pair*: wait for the end of the current search (see
  [Pairing and unpairing](configuration.md#pairing-and-unpairing)).
- No event fired: the event entities of the sensors and switches are
  disabled by default; enable the one of the device. A press older than
  2 minutes by the clock of the hub is dropped, and so is a newer one when
  the time of the hub cannot be read again before it is aged: look for a
  warning about reading that time. Compare the *Clock offset* sensor of the
  hub, and press *Synchronize clock* if it is far off. Repeated failures to
  read the logs are logged as warnings (see
  [Events of paired devices](limitations.md#events-of-paired-devices)).
- *The valve is in summer mode and does not heat until summer mode is turned
  off in the Tapo app*: turn summer mode off in the Tapo app.
- *The device did not complete the request … its hub relayed*: the hub could
  not reach the device in time, often a sleeping battery device; try again.

Details: [one device per product](../devices/camera-hubs.md#one-device-per-product),
[cameras listed apart](../devices/camera-hubs.md#cameras-listed-apart-getgeneraldevicelist),
[availability of a paired device](../devices/hub-children.md#availability),
[adding and removing paired devices](../devices/hub-children.md#what-the-integration-does-today),
[pairing sequence](../devices/hubs.md#pairing-sequence) and
[reading the log without losing or repeating events](../devices/hubs.md#reading-the-log-without-losing-or-repeating-events).

## Sirens, clock and speaker

- Siren: *The siren has no sound named …* lists a sound the hub does not
  offer (see the *Siren sound* select), *The siren duration must be between
  … and … seconds* gives the range of the hub, and *The siren volume must be
  above 0 on this device* applies to the camera hubs, whose siren has no
  silent level.
- Clock not set: a warning *Clock of … cannot be set* means the entry has no
  camera account, the device serves no ONVIF, or the smart hub does not
  announce a clock that can be set; a warning *Clock of … not set* gives the
  reason the device returned.
- Clock one hour off after a synchronisation: check the time zone of the
  device in the Tapo app (or with the *Time zone* select), then press
  *Synchronize clock*. If the clock is still one hour off during daylight
  saving time, turn the *Synchronize the clock* option off and report the
  problem with the diagnostics attached (see
  [Reporting a problem](#reporting-a-problem)).
- Speaker: *The speaker only plays media served by a host over HTTP or
  HTTPS*, or an error about FFmpeg, means the media could not be read or
  converted; try a media source item of the media browser. *The device is
  busy with other streams and cannot play on its speaker, try again later*
  means the device turned the speaker away while it serves other streams,
  such as the Tapo app or a recorder: try again once they end. A warning
  *… stopped playing on its speaker* tells that a playback the device had
  accepted failed on the way, with the reason.

Details: [siren of a smart hub](../devices/hubs.md#siren),
[siren of a camera hub](../devices/cameras/alarm.md#hub-siren),
[setting the clock](../devices/cameras/system.md#setting-the-clock) and
[speaker media player](../protocols/media.md#speaker-media-player).

## Unavailable entities and refused actions

Entities unavailable or actions refused:

- The pan and tilt buttons, the presets and the patrol are unavailable while
  privacy mode is on, and the format button while no memory card is
  inserted.
- *The hub reports the device as offline*: the camera paired with the hub is
  out of its reach.
- Errors such as *The motor of the camera is busy*, *The camera cannot turn
  further in this direction* or *The device refuses this request while
  privacy mode is on* come from the device itself.
- *The device is unreachable or did not answer in time* although the
  device answered before: a device that refuses connections for a moment is
  asked again after 1, 2 and 4 seconds, within the time limit of the
  request, writes included, since a refused connection reaches nothing; the
  error only shows when the device still refuses. A write the device may
  have run, as when the connection drops while it waits for the answer, is
  never sent again.

Details: [privacy mode and the motor](../devices/cameras/ptz.md#privacy-mode-and-the-motor),
[errors of the motor](../devices/cameras/ptz.md#errors) and
[formatting](../devices/cameras/storage-and-recordings.md#formatting).

## Debug logs

- Enable debug logging for the integration to assist diagnosis, from the
  integration page (**⋮ → Enable debug logging**), or with the
  configuration below.
- Before the integration is configured, enable it from **Developer tools →
  Actions**, with the `logger.set_level` action and the data
  `custom_components.tapo_kasa: debug`, then retry the setup and download
  the log from **Settings → System → Logs → ⋮ → Download full log**.
- Credentials, session keys and stream addresses never appear in the log,
  even at debug level.

Example logger configuration in Home Assistant:

<details>
<summary>Logger configuration</summary>

```yaml
logger:
  default: info
  logs:
    custom_components.tapo_kasa: debug
```

</details>

## Reporting a problem

- Download the diagnostics (**Settings → Devices & services → Tapo / Kasa →
  ⋮ → Download diagnostics**) and attach the file to your report, made with
  the problem report form of the repository of the integration.
- The diagnostics hold, for each device of the entry, its model, firmware
  and capabilities, how its refreshes fare, and its answers to the last
  refresh, with the sensitive values masked (see
  [Diagnostics](security-and-privacy.md#diagnostics)); for a hub, also the
  state of its child list and of the list of the cameras it lists apart,
  with whether it refused that list for good, the devices it lists that the
  integration leaves out, whether another entry holds each device it lists,
  and how its trigger logs are read.
- Review the file before posting it publicly.
- Owners of the devices can also help confirm the behaviours still
  unconfirmed: see
  [Helping confirm device behaviours](test-status.md#helping-confirm-device-behaviours).

Details: [diagnostics of the integration](../integration/architecture.md#diagnostics).
