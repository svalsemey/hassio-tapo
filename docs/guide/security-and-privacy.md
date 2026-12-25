# Security and privacy

This page tells what the integration sends and to whom, what it stores, and
what the logs, the recordings and the diagnostics may reveal.

## Local communication

- Communication stays within your local network. The integration never
  contacts the TP-Link cloud, and works with devices kept off the internet.
- The only requests that make a device contact the cloud are the firmware
  checks of the firmware entity: the daily check of a camera, a doorbell or
  a camera hub, and the daily read of the firmware offer of a smart hub, a
  chime or a device paired with a hub over its radio, which the device or
  its hub may fetch from the cloud. **Check for updates** sends the same
  request at once.
- Disabling the firmware entity of a device stops its checks, apart from the
  read of the offer of a smart hub, a chime or a paired device when the
  entry starts or the device is paired, sent until the device answers it
  once.
- The identification of a device is sent to its address only, never
  broadcast. A pairing search started from Home Assistant runs on the radio
  of the hub only.

Details: [checking with the vendor cloud](../devices/cameras/system.md#checking-with-the-vendor-cloud),
[firmware of a hub and of its devices](../devices/hubs.md#firmware-of-the-hub-and-of-its-children),
[cloud connection and services](../devices/cameras/system.md#cloud-connection-and-services)
and [discovery in the integration](../protocols/discovery.md#status-in-the-integration).

## Stored credentials

Sensitive data stored by Home Assistant in the config entry, and therefore
in its backups:

- The password of the TP-Link account (and its e-mail address for a chime or
  a smart hub). Cameras, doorbells and hubs are controlled as their local
  administrator with this account.
- The camera account, if you choose to store it. It is separate from the
  TP-Link account and can be removed from the device in the Tapo app at any
  time.

Details: [account a camera expects](../protocols/camera-channel.md#account-the-device-expects)
and [account of the owner](../protocols/transports.md#the-account-of-the-owner).

## Encryption and the local network

The control channel of the devices is encrypted, but the devices sign their
own certificate, which cannot be verified. The RTSP streams and the ONVIF
events are not encrypted. Keep the devices on a trusted local network, and
never forward their ports to the internet.

Details: [TLS of the camera channel](../protocols/camera-channel.md#tls),
[TLS of the HTTP transports](../protocols/transports.md#tls),
[RTSP account](../protocols/media.md#account) and
[ONVIF service, port and account](../protocols/events.md#service-port-and-account).

## Logs

Credentials, session keys and stream addresses holding the camera account
are never written to the log, nor shown in error messages, even at debug
level.

Details: [logging and redaction of the camera channel](../protocols/camera-channel.md#logging-and-redaction)
and [redaction of secrets](../protocols/requests.md#redaction-of-secrets).

## Doorbell ring listener

Home Assistant listens on UDP port 20005, on every IPv4 interface, while an
entry with a doorbell is loaded. It shares the port with the other programs
of its host that open it the same way, each of which receives every
announcement. Only the address a datagram comes from is
used: datagrams from other addresses than the configured devices are
dropped, and the content of an announcement is never read nor logged. Since
anything on the local network can send a datagram from the address of a
device, a ring is a hint, never a proof that someone is at the door.

Details: [how the integration receives rings](../protocols/events.md#how-the-integration-receives-rings).

## Recordings

Recordings are served by Home Assistant to authenticated users only, through
signed addresses. The converted files are kept in the cache folder of Home
Assistant (`.cache/tapo_kasa` in the configuration folder), which is left out
of backups, deleted with the entry, and deleted when the memory card is
formatted from Home Assistant.

Details: [recording view](../protocols/media.md#recording-view).

## Diagnostics

Diagnostics mask the credentials, the addresses, the identifiers and pairing
codes of the devices, the Matter setup codes of the hubs, the names given to
devices, lenses, presets and messages, the Wi-Fi network, the time zone and
location settings, and the night period of the status LED of a hub, which
follows sunset and sunrise at its place. They never hold the content of the
trigger logs, only how they are read. Review the file before you share it.

Details: [diagnostics of the integration](../integration/architecture.md#diagnostics).
