# Known limitations

This page lists what the integration cannot do, or does only in part, and
the device behaviours to plan around. The behaviours that no real device has
confirmed yet are listed in
[Test status](test-status.md#behaviours-not-confirmed-on-real-devices).

## Cameras and doorbells

- Battery cameras and doorbells, and the cameras paired with a hub, serve no
  video stream and no detection: they show stills, taken no more often than
  they are read, and their detection binary sensors do not exist. Their
  clock cannot be synchronised.
- The camera account must exist on the device for the streams, the
  detections and the clock; the integration does not create it. It is
  created in the Tapo app, under the settings of the device,
  **Advanced settings → Camera account**.
- Cameras accept only a few simultaneous video streams: other viewers, a
  recorder or the Tapo app use them too.
- The stills and the recordings of a device share one media connection and
  take turns: a recording being downloaded can delay a still for a few
  seconds. The speaker has a connection of its own, which a device busy with
  other streams may refuse: the playback then fails with a message telling
  that the device is busy.
- The speaker plays one media at a time and cannot queue media. Two-way
  audio from the browser is not available.
- Recordings are converted on demand: the first playback of a recording
  waits for its download. The cache keeps the converted files for 3 days
  after their last use, within 1 GiB in total.
- A detection sensor follows at most 16 lenses and rules of its device
  detecting at once, far more than a camera has: beyond that, the one that
  reported a detection the longest ago is forgotten, and the sensor can turn
  off while it still detects. One warning in the log tells it.
- The settings of a dual-lens camera are written for its main lens, which
  stands for the device.
- The camera entities have no state attributes: presets are offered by the
  *Preset* select, the recording schedule and the device clock are only
  shown in the Tapo app, and the location of a device is not exposed, so it
  does not appear on the map.
- A preset name made of digits only is refused, since digits designate a
  preset by its identifier.
- A device whose firmware goes back below the secure camera login is
  refused: the integration never lowers the login generation it knows of a
  device, since the older login sends the password in a form that can be
  replayed. Reauthentication does not identify the device again: remove the
  device and add it again.

Details: [RTSP sessions and limits](../protocols/media.md#sessions-limits-and-transport),
[shared media service per device](../protocols/media.md#shared-media-service-per-device),
[recording view](../protocols/media.md#recording-view),
[detection events](../devices/cameras/detection.md#detection-events),
[presets](../devices/cameras/ptz.md#presets),
[battery devices](../devices/cameras/power.md#integration-behaviour) and
[downgrade protection](../protocols/camera-channel.md#downgrade-protection).

## Doorbell rings

- Unconfirmed: a doorbell announces its rings on the local network only
  while a chime or a hub is paired with it. A D205 on firmware 1.2.8 paired
  with nothing sent no announcement on a press. Without an announcement,
  the rings are only learned from the last alarm of the doorbell, at its
  next read. Unconfirmed: a sleeping battery doorbell may not update its
  last alarm, and its rings can then be missed.
- The announcement of a hub tells that one of its doorbells rang, not which
  one. With several doorbells on one hub, those added on their own
  included, the ring is given to the doorbell whose last alarm reports it; a
  doorbell whose firmware does not report its rings there loses the rings
  announced through the hub. A doorbell added on its own learns the rings
  its hub announces from its last alarm, at its next read, unless it
  announces them itself.
- When UDP port 20005 cannot be opened, for example because another program
  holds it without sharing it, a warning is logged and the rings are only learned
  when the doorbells are read, up to 30 seconds later (10 minutes for a
  battery doorbell). A socket lost while running is logged as a warning and
  only opened again when an entry registers a doorbell anew, as when an
  entry is reloaded.
- A ring announcement can be sent by any device of the local network: treat
  it as a hint for automations, never as a proof that someone is at the
  door.

Details: [ring announcement](../devices/doorbells.md#ring-announcement-on-udp-port-20005),
[last alarm](../devices/doorbells.md#last-alarm-read) and
[how the integration receives rings](../protocols/events.md#how-the-integration-receives-rings).

## Hubs and paired devices

- The cameras and doorbells a camera hub lists apart from its child list, as
  an H200 from firmware 1.6 lists the Wi-Fi cameras that keep their
  recordings on it and an H500 lists its cameras, get no stream, no still,
  no settings and no ring through the hub, since the hub relays no request
  to them: they only get the three diagnostic binary sensors of that list.
  Add such a camera on its own, by its address, for everything it offers
  directly: the hub then no longer shows it. Unconfirmed: which firmware of
  the H500 lists these cameras (one H500 on firmware 1.3.18 answered that
  the read is not supported), and what the three settings of their entries
  mean.
- A camera that moves between the child list of a camera hub and the list
  of the cameras it lists apart is set up again: once a complete child list
  adopts it, or once 3 complete child lists in a row missed it, its device
  and entities go at one read of the hub and come back at the next under
  the same identifiers, with the entities of the list that now holds it.
- The devices paired with a hub are devices of the entry of the hub, with
  an identity of their own: a device paired again with another hub becomes
  a new device in Home Assistant, with new entity IDs, and leaves the entry
  of its earlier hub once that hub no longer lists it.
- The firmware of a battery device paired with a hub is passed on by the
  hub when the device wakes up, which can take long: the installation
  started from Home Assistant may end before the device runs the new
  version.
- The restart of a paired device and the minimum and maximum temperatures
  of a valve are disabled by default, and so are the comfort sensors of a
  temperature and humidity sensor. Unconfirmed: that a paired device
  restarts on request, the outer bounds of the set point range of a valve,
  and the sign of the humidity deviation below the comfort range (see
  [Test status](test-status.md#behaviours-not-confirmed-on-real-devices)).
- A hub may keep listing a device as within reach for a while after it
  stopped answering, for example once its battery is flat: the *Battery
  low* sensor gives the earlier warning.

Details: [cameras listed apart](../devices/camera-hubs.md#cameras-listed-apart-getgeneraldevicelist),
[device registry of a hub entry](../devices/camera-hubs.md#device-registry),
[firmware of a paired device](../devices/hub-children.md#firmware),
[writes of a valve](../devices/hub-children.md#writes) and
[availability of a paired device](../devices/hub-children.md#availability).

## Events of paired devices

The events of the devices paired with a hub are read from the logs the hub
keeps, a few seconds after they happen:

- What a log held before its event entity was enabled, before Home
  Assistant started, before the entry was reloaded, or before the hub
  listed again a device it had left out of its child list, is never fired:
  presses made while Home Assistant was stopped are lost, not replayed, and
  so are those made while the hub did not list the device, which may have
  been paired anew meanwhile. A device the hub lists as out of reach keeps
  its log: what the log gets meanwhile is fired once the device is back
  within reach.
- An entry older than 2 minutes by the clock of the hub when it would be
  fired is dropped, so that a press read late, after an outage, does not
  start an automation. The hub stamps its entries by its own clock, so a
  clock that is merely wrong does not drop presses; when an entry looks
  that old, the time of the hub is read again first if the integration last
  noted it over a minute ago, so that a hub that restarted or had its clock
  set keeps its presses. A press is dropped by mistake only when that read
  of the time fails, which is logged. The *Clock offset* sensor of the hub
  shows how far its clock is from Home Assistant, and its *Synchronize
  clock* button or the *Synchronize the clock* option sets it.
- At most 50 new entries of one device are fired in one cycle: older ones
  are dropped, with a warning in the log.
- The low battery entries of the logs fire no event: the *Battery low*
  sensor shows the battery state.
- A button paired with a camera hub can keep its log empty whatever the
  presses, as an S200B on firmware 1.13.0 paired with an H200 on firmware
  1.6.1 does: such a button then fires no event.

Details: [reading the log without losing or repeating events](../devices/hubs.md#reading-the-log-without-losing-or-repeating-events),
[how the integration reads the trigger logs](../protocols/events.md#how-the-integration-reads-them)
and [hubs of the camera dialect with smart children](../devices/hubs.md#hubs-of-the-camera-dialect-with-smart-children).

## Radiator valves

- Summer mode, the schedules, the window and early start settings, the
  boost and the hold of the radiator valves are only set in the Tapo app:
  the integration shows summer mode, boost and hold, and does not expose the
  schedules.
- A schedule of the valve keeps changing its target besides the automations
  of Home Assistant.

Details: [summer mode](../devices/hub-children.md#summer-mode),
[schedules](../devices/hub-children.md#schedules) and
[KE110 radiator valve](../devices/hub-children.md#ke110-thermostatic-radiator-valve).

## Other devices and features

- Device triggers are not offered: the event entities give every press and
  alert as an event type, which automations trigger on (see
  [Examples](examples.md)).
- The infrared remotes of an H110 hub get no entity. A device paired with a
  hub whose family the integration does not know yet only gets the entities
  every paired device has.
- The ringtone settings of a chime are offered for at most 32 of the
  doorbells it lists as paired, each once: an entry that is not a MAC
  address is ignored, and a longer list is noted once in the debug log.
- The firmware of a chime cannot be installed from Home Assistant: its
  entity only shows the versions and the download progress.

Details: [infrared functions of the H110](../devices/ir-hubs.md),
[other categories of paired devices](../devices/hub-children.md#other-categories),
[paired doorbells of a chime](../devices/chimes.md#paired-doorbells) and
[firmware of a chime](../devices/chimes.md#firmware-1).

## Sharing a device with another integration

- Another integration of Home Assistant also discovers and controls Tapo
  cameras, hubs and doorbells: set each device up in only one integration,
  or ignore its discovery in the other. A device set up in both is reported
  by a warning in the log.
- Unconfirmed: a hub accepts few sessions, so that another program that
  logs in to it locally with the same account can end the session of this
  integration every few seconds. The integration then logs in again, sends
  once more a request the hub turned down for its session before running
  it, never sends again a write the hub may have run and never fires an
  event twice, but its entities can become unavailable meanwhile. Set each hub up in one
  integration only.

Details: [quirks and failure modes of a hub](../devices/hubs.md#quirks-and-failure-modes).

## Features not offered

The integration does not offer the following features and options:

- A sound detection sensor: use the FFmpeg Noise integration of Home
  Assistant, set up in YAML only, with the input
  `rtsp://<camera user>:<camera password>@<host>:554/stream1` (`stream2`
  for the standard definition). Percent-encode the user name and password,
  and keep the whole address in `secrets.yaml`, since it holds the camera
  account.
- A background synchronisation of the recordings to disk, and a media
  download event.
- Live view over the proprietary media service of the device: live view
  needs the camera account (**Advanced settings → Camera account** in the
  Tapo app), on cameras on mains power too. Without it, the camera shows
  stills.
- A native WebRTC player, and two-way audio.
- An MJPEG live view mode and extra FFmpeg arguments: the streams are
  played by the stream integration of Home Assistant.
- Options for custom stream addresses.
- A *Show on map* option: the location of a device is not exposed.
- ONVIF webhooks: the detections come through an ONVIF pull-point
  subscription, which works whatever the address of Home Assistant.
- An option to turn the motion sensors off: disable the detection entities
  that are not wanted; with all of them disabled, the ONVIF subscription
  stops.
- Order and thumbnail options of the media browser: days and recordings
  are listed newest first.
- An option choosing the transport or the login method: the login scheme is
  learned when the device is identified, and learned again after a firmware
  update changes it.
- Hour offsets for the clock synchronisation: the clock is set in UTC and
  the device applies its own time zone and daylight saving setting, which
  the *Time zone* entity sets.
- A polling interval option (see
  [Refresh on your own schedule](data-updates.md#refresh-on-your-own-schedule)).

Details: [how the integration uses RTSP](../protocols/media.md#how-the-integration-uses-rtsp),
[media source](../protocols/media.md#media-source),
[setting the clock](../devices/cameras/system.md#setting-the-clock) and
[identification again after a firmware update](../protocols/discovery.md#identification-again-after-a-firmware-update).
