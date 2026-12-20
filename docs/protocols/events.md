# Events: ONVIF detections, doorbell rings and polled alarms

This document describes every way a Tapo camera, doorbell or camera hub
reports that something happened, and how the integration turns it into
entities. It covers the mains powered cameras and doorbells that serve ONVIF
(C1xx, C2xx, C3xx, C5xx and similar, D130), the battery cameras and
doorbells (C410, C425, C460, D210, D230), the hybrid doorbells (D235, D260),
the doorbells paired with a D100C chime or an H100 or H200 hub, and the
cameras and doorbells paired with an H200 camera hub.

The detection settings themselves (switches, sensitivity, zones) are in
[detection.md](../devices/cameras/detection.md); the doorbell button, its
chimes and its wake-up setting in [doorbells.md](../devices/doorbells.md)
and [chimes.md](../devices/chimes.md); the media paths in
[media.md](media.md); the control channel requests in
[requests.md](requests.md); the code organisation in
[architecture.md](../integration/architecture.md).

## Event sources

| Source | Transport | Devices | What it reports | Integration |
|---|---|---|---|---|
| ONVIF pull-point subscription | HTTP on TCP 2020, SOAP 1.2, camera account | Mains cameras and doorbells reached directly | Motion, person, vehicle, pet, line crossing, intrusion, tamper, package delivered and picked up, with their end | Binary sensors. Implemented |
| Ring datagram | UDP to port 20005 | Doorbells paired with a chime or hub, and H100/H200 hubs for their doorbells | A press of the doorbell button | Event entity `doorbell`. Implemented |
| Last alarm | Control channel, `getLastAlarmInfo` | Cameras and doorbells listing the `detection` component, reached directly or through a hub | Time and type of the last alarm | `last_alert` sensor, ring fallback of the event entity. Partially implemented (the type is not exposed) |
| Detection list of the memory card | Control channel, `searchDetectionList` | Devices with a memory card | History of detections with their kinds, battery devices included | Not implemented |
| Discovery answer of a sleeping device | UDP 20004 | Battery cameras and doorbells | `last_alarm_time`, `sleep` and other states, without waking the device | Not implemented |
| Cloud notifications | Vendor cloud, push to the Tapo app | All | Everything the app shows | Not used: the integration is local |

No device pushes its detections to a local client other than through ONVIF;
the button of a doorbell is never an ONVIF event. ONVIF also defines a push
mode (basic notification to a client endpoint); the integration only uses
the pull-point mode. Unconfirmed: whether Tapo firmware supports the ONVIF
basic notification `Subscribe`; a `Subscribe` request with a consumer
address would confirm it.

## ONVIF events

### Service, port and account

| Fact | Value |
|---|---|
| Port | TCP 2020 (`ONVIF_PORT` in `custom_components/tapo_kasa/client/const.py`) |
| Transport | Plain HTTP, no TLS |
| Device service | `/onvif/device_service` (`_DEVICE_PATH`) |
| Event service | Announced by the device; `/onvif/service` on Tapo cameras |
| Pull points | Announced at creation; `/onvif/Subscription?Idx=<n>` on Tapo cameras |
| Envelope | SOAP 1.2, `Content-Type: application/soap+xml; charset=utf-8; action="<action URI>"` |
| Credentials | The camera account created in the Tapo app (the RTSP account), as a WS-Security UsernameToken with a password digest |
| Devices | Mains powered cameras and doorbells. Battery cameras and doorbells (C410, C425, C460, D210, D230) have no ONVIF, nor have cameras and doorbells paired with a hub. Unconfirmed: the D235 serves no ONVIF in any power mode |

The device may announce addresses with another host than the one it is
reached at (a translated address, a wrong port). The integration keeps only
the path and the query of an announced address and sends every request to
the host and port it was given (`rebase_address`), so that an answer can
never send the credentials elsewhere. The announced address itself goes
into the `wsa:To` header.

### Clock and WS-Security token

Every request except the clock reading carries a UsernameToken
(OASIS WS-Security UsernameToken Profile 1.0):

```xml
<wsse:Security xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd" xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">
  <wsse:UsernameToken>
    <wsse:Username>camuser</wsse:Username>
    <wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">E6BcjiVO8/5X6awq9I6FGp48jHQ=</wsse:Password>
    <wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">AAECAwQFBgcICQoLDA0ODw==</wsse:Nonce>
    <wsu:Created>2026-01-01T00:00:00Z</wsu:Created>
  </wsse:UsernameToken>
</wsse:Security>
```

- `Password` = Base64(SHA-1(nonce bytes + `Created` text + password))
  (`password_digest`). The example is the digest of the password
  `camera-password` with the nonce bytes `00 01 … 0f` and the creation time
  shown.
- The nonce is 16 random bytes per request (`_NONCE_BYTES`); a device
  refuses a nonce it has already seen.
- `Created` is written in UTC with a `Z` and whole seconds (`zulu`).
- The device refuses a token whose `Created` is more than a few seconds
  away from its own clock. Tapo clocks often drift, sit in another time
  zone, or are moved by their time server or by Home Assistant.

The integration therefore reads the device clock first and dates every token
by it (`_async_read_clock`, `_async_offset`):

1. `GetSystemDateAndTime` without a token. Most devices answer it.
2. A device that refuses it is asked again with a token dated by the local
   clock.
3. The answer's `SystemDateAndTime/UTCDateTime` gives the device clock; the
   offset device minus local is kept and added to the local clock for each
   token. A clock outside 1900–3000 or absent counts as an offset of zero.

```xml
<s:Body><tds:GetSystemDateAndTime/></s:Body>
```

The same service sets the clock (`SetSystemDateAndTime`, `DateTimeType`
`Manual`, the UTC date and time, the device's own daylight saving flag sent
back unchanged); this is the time synchronisation option, described in
[system.md](../devices/cameras/system.md). Some firmware (C200 hardware 3 on
1.4.5, C120 on 1.4.3 and 1.9.1) refuses the setting during the whole month
of February.

### Locating the event service

The integration asks, in order, until one answer names the event service
(`_async_events`):

| Request body | Answer member |
|---|---|
| `<tds:GetCapabilities><tds:Category>Events</tds:Category></tds:GetCapabilities>` | `Capabilities/Events/XAddr` |
| `<tds:GetServices><tds:IncludeCapability>false</tds:IncludeCapability></tds:GetServices>` | `Service/XAddr` of the service whose `Namespace` is `http://www.onvif.org/ver10/events/wsdl` |

A device that names neither raises `TapoKasaUnsupportedError`. The address
is kept for the life of the client.

### Subscription lifecycle

All requests to the event service and to a pull point carry, besides the
token, the WS-Addressing headers `wsa:Action` (the SOAP action),
`wsa:MessageID` (`urn:uuid:<random UUID>`) and `wsa:To` (the announced
address), followed by the reference parameters of the subscription
(`addressing_headers`).

**Create.**

```xml
<tev:CreatePullPointSubscription>
  <tev:InitialTerminationTime>PT600S</tev:InitialTerminationTime>
</tev:CreatePullPointSubscription>
```

Action `http://www.onvif.org/ver10/events/wsdl/EventPortType/CreatePullPointSubscriptionRequest`.
The answer:

```xml
<tev:CreatePullPointSubscriptionResponse>
  <tev:SubscriptionReference>
    <wsa5:Address>http://192.0.2.40:2020/onvif/Subscription?Idx=0</wsa5:Address>
    <wsa5:ReferenceParameters>...</wsa5:ReferenceParameters>
  </tev:SubscriptionReference>
  <wsnt:CurrentTime>2026-12-20T12:00:00Z</wsnt:CurrentTime>
  <wsnt:TerminationTime>2026-12-20T12:10:00Z</wsnt:TerminationTime>
</tev:CreatePullPointSubscriptionResponse>
```

- `Address` is the pull point; every later request goes there.
- Each child of `ReferenceParameters`, if any, is echoed as a header block
  of every request to the pull point, marked `wsa:IsReferenceParameter="true"`
  (WS-Addressing 1.0). The integration accepts at most 8 of them, nested at
  most 8 deep, 4096 characters in all (`parse_subscription`).
- `TerminationTime − CurrentTime` is the time granted. A grant beyond a day
  is not believed; without both times the lifetime asked is assumed
  (`parse_lifetime`).

The integration asks for 600 s (`SUBSCRIPTION_LIFETIME`): a camera has only
a few subscription slots, ONVIF offers no way to list them, and a short
lifetime frees a slot that was never cancelled.

**Relative or absolute termination times.** Some firmware mishandles a
relative `PT600S` and grants far less, even nothing. When the time granted
is less than half the time asked, the integration switches that client to
absolute times written by the device clock (`2026-12-20T12:10:00Z`) and
renews at once (`_absolute`, `_termination`).

**Pull.**

```xml
<tev:PullMessages>
  <tev:Timeout>PT60S</tev:Timeout>
  <tev:MessageLimit>100</tev:MessageLimit>
</tev:PullMessages>
```

Action `http://www.onvif.org/ver10/events/wsdl/PullPointSubscription/PullMessagesRequest`.
The device holds the answer until a message arrives or the timeout ends,
then answers `PullMessagesResponse` with `CurrentTime`, `TerminationTime`
and zero or more `wsnt:NotificationMessage`. The integration gives the HTTP
exchange the pull timeout plus its own 10 s (`PULL_TIMEOUT` = 60,
`PULL_LIMIT` = 100).

**Renew.**

```xml
<wsnt:Renew><wsnt:TerminationTime>PT600S</wsnt:TerminationTime></wsnt:Renew>
```

Action `http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/RenewRequest`;
the answer `RenewResponse` carries the new times.

**Unsubscribe.**

```xml
<wsnt:Unsubscribe/>
```

Action `http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/UnsubscribeRequest`.
The integration forgets the subscription before sending it and ignores any
failure: a device that does not answer drops it at its termination time.

### Faults and errors

| Answer | Meaning | Integration (`parse_answer`) |
|---|---|---|
| HTTP 401 | Refused credentials | `TapoKasaAuthError` |
| SOAP fault whose code, subcode or reason contains `auth`, `invalidsecurity` or `failedcheck` (`ter:NotAuthorized`, `wsse:FailedAuthentication`, `wsse:InvalidSecurity`, `wsse:FailedCheck`, "Sender not Authorized") | Refused token: wrong account, or a `Created` too far from the device clock | `TapoKasaAuthError` |
| Fault or error status on a pull, renewal or unsubscription (`wsrf-rw:ResourceUnknownFault` "Subscription not found") | The subscription expired, the device restarted, or the slot was reclaimed | `TapoKasaOnvifSubscriptionError`; the subscription is forgotten |
| Fault on another request (`ter:ActionNotSupported`, `ter:InvalidArgVal`) | Refused request | `TapoKasaResponseError` |
| Body that is not a SOAP envelope, or not the expected response element | Unexpected | `TapoKasaResponseError` |

Answers are parsed with document type declarations refused.


### Notification messages

Each `wsnt:NotificationMessage` of a pull answer is one change of one
property of the device:

```xml
<wsnt:NotificationMessage>
  <wsnt:Topic Dialect="http://www.onvif.org/ver10/tev/topicExpression/ConcreteSet">tns1:RuleEngine/CellMotionDetector/Motion</wsnt:Topic>
  <wsnt:Message>
    <tt:Message UtcTime="2026-12-20T12:35:00Z" PropertyOperation="Changed">
      <tt:Source>
        <tt:SimpleItem Name="VideoSourceConfigurationToken" Value="vsconf"/>
        <tt:SimpleItem Name="VideoAnalyticsConfigurationToken" Value="VideoAnalyticsToken"/>
        <tt:SimpleItem Name="Rule" Value="MyMotionDetectorRule"/>
      </tt:Source>
      <tt:Data>
        <tt:SimpleItem Name="IsMotion" Value="true"/>
      </tt:Data>
    </tt:Message>
  </wsnt:Message>
</wsnt:NotificationMessage>
```

| Element or attribute | Meaning |
|---|---|
| `Topic` | Kind of event, a path of the ONVIF topic namespace `tns1`; written with or without a trailing `/` (sometimes followed by `.`) |
| `Message@UtcTime` | Time of the change, UTC |
| `Message@PropertyOperation` | `Initialized`: the current state, sent for every property when a subscription is created and again at renewals; `Changed`: a change; `Deleted`: the property no longer exists |
| `Source/SimpleItem` | Which property: video source, analytics configuration, rule. They tell apart the lenses and the rules of one device |
| `Data/SimpleItem` | The state: one or more named boolean items, `true` or `false` |

Unconfirmed: the source item names and values above follow the ONVIF
analytics specification; the exact names a Tapo firmware writes would be
confirmed by a debug log of a pull.

The integration (`parse_events`, `_message_events` in
`custom_components/tapo_kasa/client/onvif.py`) turns each data item of a
message into one `TapoKasaOnvifEvent`: topic normalised by stripping blanks
and trailing `/` and `.` (`normalize_topic`), the detection key from the
topic table below, the item name and raw value, the value as a boolean when
it reads `true` or `false` in any case, the property operation, the time and
the source items. A message without data item gives one event with an empty
name and value.

### Topics and data items

What Tapo mains cameras are seen to send:

| Topic | Data items seen |
|---|---|
| `tns1:RuleEngine/CellMotionDetector/Motion` | `IsMotion` |
| `tns1:RuleEngine/PeopleDetector/People` | `IsPeople` |
| `tns1:RuleEngine/TPSmartEventDetector/TPSmartEvent` | `IsTPSmartEvent`, and one item per smart detection kind (`IsVehicle`, `IsPet`…) |
| Vendor topics for line crossing and tamper | `IsLineCross`, `IsTamper` |

A single topic carries several detection kinds, told apart by the name of
the data item: pet and vehicle arrive on the same topic, for example. The
`IsTPSmartEvent` item alone tells that some smart detection fired, not
which.

The integration's table (`ONVIF_TOPICS`), looked up by normalised topic and
data item name (`detection`); `*` stands for any data item name:

| Topic | Data item → detection |
|---|---|
| `tns1:RuleEngine/CellMotionDetector/Motion` | `IsMotion` or `*` → motion |
| `tns1:RuleEngine/CellMotionDetector/Intrusion` | Tapo items (below) |
| `tns1:RuleEngine/CellMotionDetector/LineCross` | Tapo items |
| `tns1:RuleEngine/CellMotionDetector/People` | Tapo items |
| `tns1:RuleEngine/CellMotionDetector/Tamper` | Tapo items |
| `tns1:RuleEngine/CellMotionDetector/TpSmartEvent` | Tapo items |
| `tns1:RuleEngine/LineCrossDetector/LineCross` | Tapo items |
| `tns1:RuleEngine/PeopleDetector/People` | Tapo items |
| `tns1:RuleEngine/TPSmartEventDetector/TPSmartEvent` | Tapo items |
| `tns1:RuleEngine/FieldDetector/ObjectsInside` | `IsInside` or `*` → intrusion |
| `tns1:RuleEngine/TamperDetector/Tamper` | `IsTamper` or `*` → tamper |
| `tns1:RuleEngine/MyRuleDetector/PeopleDetect` | `*` → person |
| `tns1:RuleEngine/MyRuleDetector/VehicleDetect` | `*` → vehicle |
| `tns1:RuleEngine/MyRuleDetector/DogCatDetect` | `*` → pet |
| `tns1:UserAlarm/IVA/HumanShapeDetect` | `*` → person |

The Tapo items (`_TAPO_ITEMS`), accepted under each of the eight vendor
topics above:

| Data item | Detection (`TapoKasaOnvifDetection`) |
|---|---|
| `IsPeople` | `person` |
| `IsVehicle` | `vehicle` |
| `IsPet` | `pet` (dogs and cats) |
| `IsLineCross` | `line_crossing` |
| `IsIntrusion` | `intrusion` |
| `IsTamper` | `tamper` |
| `IsPackageDeliver` | `package_delivery` |
| `IsPackagePickup` | `package_pickup` |

`FieldDetector/ObjectsInside` and `TamperDetector/Tamper` are the standard
ONVIF rule engine topics for a field (intrusion) and a tamper detection.
An event of any other topic or item, `IsTPSmartEvent` included, or whose
value is not a boolean, has no detection and is ignored.

Unconfirmed:

- on which of the vendor topics each Tapo item arrives on each firmware
  (the table accepts all of them everywhere);
- whether Tapo firmware ever sends the `MyRuleDetector` and
  `UserAlarm/IVA` topics;
- whether the package items exist on cameras other than doorbells and
  outdoor cameras listing `packageDetection`.

A debug log of the integration (it logs, once, each topic it ignores, up to
32 topics) or a capture of pulls while each detection is triggered would
confirm them.

### Behaviour and quirks

- **State at subscription and renewal.** The device sends the current state
  of every property with `PropertyOperation="Initialized"` when the
  subscription is created, and again at renewals. Such a message is a state,
  not a new detection. Unconfirmed: that every firmware resends the state at
  a renewal and not only at the creation; a pull right after a renewal would
  show it.
- **Most detections report their end.** Motion, person, vehicle, pet,
  intrusion and tamper go `true` at the start and `false` at the end. Line
  crossing and packages are instantaneous by nature and may never be
  followed by `false`.
- **Duplicates.** A device may repeat `true` without a `false` in between.
- **Stuck detections.** Some cameras (a C530WS, a D130) leave a detection
  `true` for 10 minutes to 15 hours, then flap at the next real event; on
  one D130, 30 of 396 detections in 10 days. The state resent at renewal is
  the only correction a client gets.
- **Sound detections.** Baby cry, dog bark, cat meow and glass break are
  not seen over ONVIF; they only appear in the recordings and the detection
  list of the memory card (types 7, 11, 12 and 13, see
  [media.md](media.md#recording-types)). Unconfirmed: whether an `IsBabyCry`
  or similar item exists on any firmware.
- **Doorbell button.** The press is not an ONVIF event (see
  [Doorbell rings](#doorbell-rings)).
- **Subscription slots.** A camera holds a few subscriptions; one never
  cancelled keeps its slot until its termination time.
- **Devices without ONVIF** (battery devices, hub children, D235) time out
  on port 2020.
- **Timing.** A message is available to the pending pull as soon as the
  device raises it, so a held pull returns within moments of the detection.
  Unconfirmed: the delay between the start of a detection and its message,
  and how long a detection stays `true` at least, per kind; timestamps of a
  debug log against a recorded clip would measure them.

### How the integration subscribes

`TapoKasaEventManager` (`custom_components/tapo_kasa/events.py`) holds the
subscription of one config entry and hands each detection to the entities.

**When it exists.** The entry setup (`custom_components/tapo_kasa/__init__.py`)
creates it when `onvif_factory` returns a factory, that is when the device
of the entry is a mains powered camera or doorbell (`TapoKasaDeviceInfo.streams`)
and the entry holds the camera account (`stream_credentials`). The factory
builds a new `TapoKasaOnvifClient` on the shared HTTP session of Home
Assistant, at the entry host, port 2020, with each call. An entry for a hub
or a battery device gets no manager, hence no detection sensor and no
traffic to port 2020.

**When it subscribes.** The subscription is held only while at least one
detection sensor listens (`async_listen`) and after the entry setup has
added the entities (`async_start`), so that the state sent at subscription
reaches all of them. It runs as a background task of the entry
(`_async_run`), which ends with the entry unload or the stop of Home
Assistant. Disabling every detection sensor of the entry cancels it.

**Loop** (`_async_serve`):

1. Create the subscription (cancelling one already held by the client).
2. Before each pull, renew when 300 s or less are left (`_RENEW_MARGIN`,
   half the lifetime).
3. Pull (60 s, 100 messages), hand the events to the listeners, then mark
   the events as working.
4. After a pull that brought nothing, wait 1 s (`_IDLE_PAUSE`), for devices
   that answer at once instead of holding the pull.

**Failures** (`_async_handle_failure`):

- The first refusal of the camera account since the last successful pull
  is retried at once, with a new client that reads the device clock again,
  and is not reported: it most often comes from a device clock that moved.
  The cancellation of the refused subscription is sent after a new clock
  reading.
- Any other failure marks the events as not working, is logged as a warning
  the first time and at debug level while it lasts, and is retried with a
  new client after 10, 20, 40, 80, 160, 320, then 600 s for every later
  attempt (`_RETRY_DELAYS`).
- After 5 failures in a row (`_REPAIR_AFTER`) a repair issue
  `onvif_unavailable_<entry_id>` is raised (warning, not fixable), with the
  translation key that explains the last failure: `onvif_auth` (refused
  camera account), `onvif_unsupported` (no event service),
  `onvif_unreachable` (connection failure), `onvif_failed` (anything else).
  It is deleted when a pull succeeds again, when no sensor listens any more,
  when the entry no longer has a camera account, and when the entry is
  removed.

**Stopping.** When the task ends, the subscription is cancelled within 3 s
(`_STOP_TIMEOUT`), so that neither the unload nor the stop of Home Assistant
waits on a device that does not answer.

**Dispatch** (`_async_dispatch`). Each event with a detection key and a
boolean value becomes a `TapoKasaDetectionUpdate`:

| Member | Value |
|---|---|
| `source` | `(topic, frozenset(source items))`: the property, which keeps lenses and rules apart |
| `detected` | The boolean value, and false for a `Deleted` property |
| `initial` | True for `Initialized` |

It is handed to the listeners of its detection. Other events are ignored;
the first 32 ignored topics are each logged once at debug level
(`_IGNORED_LIMIT`).

**Availability.** The events count as working once a pull succeeded on the
current subscription (`available`); the listeners are told of each change.
The messages of that pull are handed over before availability turns on, so
that the state resent at subscription does not look like a new detection.

### Binary sensors

`custom_components/tapo_kasa/binary_sensor.py`, `BINARY_SENSORS`,
`TapoKasaBinarySensor` (`PARALLEL_UPDATES` = 0, nothing is polled):

| Key and translation key | Device class | Exists when | Enabled by default | Turned off after |
|---|---|---|---|---|
| `motion` | motion | `getDetectionConfig` (`motion_detection.motion_det`, component `detection`) is answered | Yes | the device reports the end |
| `person` | motion | `getPersonDetectionConfig` (`people_detection.detection`, component `personDetection`) is answered | Yes | the end |
| `vehicle` | motion | `getVehicleDetectionConfig` (`vehicle_detection.detection`, component `vehicleDetection`) is answered | Yes | the end |
| `pet` | motion | `getPetDetectionConfig` (`pet_detection.detection`, component `petDetection`) is answered | Yes | the end |
| `line_crossing` | motion | `getLinecrossingDetectionConfig` (`linecrossing_detection`, component `linecrossingDetection`) is answered | No | 30 s after the last detection (`_PULSE`), or the end |
| `intrusion` | occupancy | component `intrusionDetection` is listed | No | the end |
| `tamper` | tamper | `getTamperDetectionConfig` (`tamper_detection.tamper_det`, no component gate: older firmware answers it without listing the component) is answered | No | the end |
| `package_delivery` | none | component `packageDetection` is listed | Yes | 30 s, or the end |
| `package_pickup` | none | component `packageDetection` is listed | No | 30 s, or the end |

The read decides whether the sensor exists, not whether the detection is
turned on: a detection turned off in the Tapo app simply never fires. The
reads are those of [detection.md](../devices/cameras/detection.md).

Behaviour (`_async_handle_update`):

- A sensor keeps one state per property (`source`) and is on while any of
  them is on: a device reports a detection once per lens and per rule.
- For a detection that reports its end, each update sets the state of its
  property, `Initialized` included, which also corrects a stuck state at
  renewal.
- For an instantaneous detection (line crossing, packages), a `true` that
  is not `Initialized` turns the property on and restarts the 30 s timer;
  an `Initialized` `true` is ignored; a `false` turns the property off. When
  the timer fires, every property of the sensor is cleared.
- The sensor is available only while the events work; on a loss, its
  properties are forgotten, since the device sends them again at the next
  subscription.

### ONVIF status per detection

| Detection | Status |
|---|---|
| Motion | Implemented |
| Person | Implemented |
| Vehicle | Implemented |
| Pet | Implemented |
| Line crossing | Implemented (disabled by default) |
| Area intrusion | Implemented (disabled by default) |
| Tamper | Implemented (disabled by default) |
| Package delivered | Implemented |
| Package picked up | Implemented (disabled by default) |
| Generic smart event (`IsTPSmartEvent`) | Not implemented (ignored) |
| Unknown topics (no event entity for them) | Not implemented: logged once at debug level |
| ONVIF push (basic notification) | Not implemented: pull-point only |

## Doorbell rings

The press of a doorbell button reaches the local network in two ways: a
datagram sent at once, and the last alarm the doorbell keeps, read on the
control channel. The doorbell side (components, pairing requests, wake-up)
is described in [doorbells.md](../devices/doorbells.md#the-press-of-the-button).

### The ring datagram

| Fact | Value |
|---|---|
| Transport | UDP over IPv4, destination port 20005 (`RING_PORT` in `custom_components/tapo_kasa/client/ring.py`) |
| Sender | The doorbell itself when reached directly; the H100 or H200 hub for a doorbell paired with it, from the hub's address |
| Payload | Undocumented. A ring is told by the source address and the arrival alone |
| Repetitions | One press may produce several datagrams in quick succession |
| Condition | Sent only while a chime (D100C) or a hub (H100, H200) is paired with the doorbell. Unconfirmed: a D260 on firmware 1.6.8 sent nothing until an H100 was paired, and a D205 stopped sending after a firmware update (1.2.8) until it was paired with an H100; a capture of a press before and after the pairing would confirm it |
| Authentication | None: any host of the local network can send a datagram with a forged source address |

A hub's datagram tells that one of its doorbells rang, not which one.

Unconfirmed: whether the datagram is a broadcast or is addressed to each
paired device, and what its payload holds (doorbell identity, time). A
packet capture of a press with a chime paired would confirm both. A listener
bound to all IPv4 interfaces on port 20005 receives it on the networks where
it has been observed.

### How the integration receives rings

**Listener** (`TapoKasaRingListener`, `custom_components/tapo_kasa/client/ring.py`):

- One UDP socket for the whole process, bound to `0.0.0.0:20005`: sockets
  sharing a port would each receive only part of the datagrams. It is kept
  in the data of Home Assistant (`_RINGS` in
  `custom_components/tapo_kasa/rings.py`), opened by the first registration,
  closed when the last registration is withdrawn or when Home Assistant
  stops.
- A device registers a callback under its host. A host name is resolved
  once, at registration, to its IPv4 addresses; an address that cannot be
  resolved or a port that cannot be bound raises `TapoKasaConnectionError`.
- A datagram is dispatched by source address only; the payload is never
  read, kept or logged. Datagrams from an unregistered address are dropped.
- A datagram less than 2 s after the previous one from the same address
  (`RING_DEBOUNCE`) belongs to the same ring and only extends it.
- A socket closed by an error is forgotten and reopened by the next
  registration.

**Registration** (`async_start_rings`, `custom_components/tapo_kasa/rings.py`):
the entry setup registers the host of the entry when the entry holds at
least one doorbell coordinator (`TapoKasaDeviceKind.DOORBELL`, a device
family containing `DOORBELL`): a doorbell reached directly, or a hub with
paired doorbells. The registration is withdrawn at unload. A failure to
open the port or resolve the host does not fail the setup: a warning is
logged once for all entries, and rings are then learned from the last alarm
only.

**Dispatch** (`_async_ring`): with a single doorbell in the entry, the ring
is sent at once on the dispatcher signal `tapo_kasa_ring_<device identifier>`
(`ring_signal`). With several doorbells behind a hub, each of them is read at
once (`async_request_refresh`, one after the other since they share the
hub's connection), and the one whose last alarm reports a ring fires it. A
datagram arriving while the entry unloads is dropped.

### Event entity

`custom_components/tapo_kasa/event.py`, `EVENTS`, `TapoKasaEvent`
(`PARALLEL_UPDATES` = 0):

| Key and translation key | Device class | Event types | Exists when |
|---|---|---|---|
| `doorbell` | `doorbell` | `ring` (`DoorbellEventType.RING`) | The device is a doorbell (`_is_doorbell`), reached directly or through a hub; the entity belongs to the doorbell's device |

A ring is fired once whichever way it arrives first:

- **Announced** (`_async_announced`): the signal fires `ring` at once,
  unless a ring learned from the last alarm was fired less than 2 s before
  (`_SAME_RING`).
- **From the last alarm** (`_apply`, at each refresh of the doorbell):
  when `last_alarm_time` changes to a value other than the one known, and
  `last_alarm_type` is `ring` or `doorbell` in any case
  (`_RING_ALARM_TYPES`), `ring` is fired, unless an announced ring was fired
  since the previous change. The first value known after the entity is
  created (a restart included) is history and fires nothing. An earlier time
  than the known one is a new alarm too: a camera kept off the internet sets
  its clock back after a power cut.

Status: doorbell press **Implemented**. A doorbell whose firmware does not
report its rings in its last alarm, and that shares a hub with another
doorbell, loses its announced rings (the hub's datagram cannot be
attributed). Unconfirmed: a battery doorbell such as the D210 does not
update its last alarm at all, so it only rings through datagrams; a read of
its last alarm right after a press would confirm it.

Unconfirmed: the exact `last_alarm_type` of a press (`ring` and `doorbell`
are assumed); reading `getLastAlarmInfo` right after a press would confirm
it.

## Polled states

### Last alarm

```json
{"method":"getLastAlarmInfo","params":{"system":{"name":["last_alarm_info"]}}}
```

Answer `system.last_alarm_info`:

| Member | JSON type | Meaning |
|---|---|---|
| `last_alarm_time` | string (sometimes number) | Unix seconds of the last alarm; `""` or `"0"` before the first one |
| `last_alarm_type` | string | Kind of the last alarm: `motion` is observed; empty before the first one |

The device keeps `last_alarm_time` up to date while something moves, so it
moves forward during a long detection. It is answered by cameras and
doorbells that list the `detection` component, reached directly or through
a hub; it is the only trace a battery camera paired with a hub leaves
between two refreshes.

The same method with `{"msg_alarm":{"name":["chn1_msg_alarm_info"]}}`
(`ALARM_INFO`) reads the alarm settings, not an event (see
[alarm.md](../devices/cameras/alarm.md)).

Integration: `LAST_ALARM` in `custom_components/tapo_kasa/client/catalog.py`
(component `detection`, lensed devices), read at each refresh: every 30 s
for a mains device (`UPDATE_INTERVAL`), every 600 s for a battery device
(`BATTERY_UPDATE_INTERVAL`). It feeds:

| Entity | Content | Status |
|---|---|---|
| Sensor `last_alert` (`custom_components/tapo_kasa/sensor.py`), timestamp | `last_alarm_time` as a time (`_instant`); unknown for 0 or empty | Implemented |
| Event `doorbell` | Ring fallback, see above | Implemented |
| Last alarm type | Not exposed as an entity | Not implemented |

A detection is therefore seen by polling with a delay of up to one refresh
interval, and only the last one between two refreshes.

### Detection list of the memory card

The recording index of the memory card lists past detections with their
kinds. It is the only local source of the detection kinds of battery
cameras and doorbells.

```json
{"method":"searchDetectionList","params":{"playback":{"search_detection_list":{"start_index":0,"end_index":999,"channel":0,"start_time":1797634800,"end_time":1797721199}}}}
```

| Member | JSON type | Value |
|---|---|---|
| `start_index`, `end_index` | integer | Window of the list, both included; up to 1000 items per page (`end_index` at most `start_index` + 999) |
| `channel` | integer | `0` |
| `start_time`, `end_time` | integer | Unix seconds on the device clock |

The answer is `playback.search_detection_list`, a plain list of items, with
`to_be_continued` set to `1` while further pages follow. A client asks the
next window until `to_be_continued` is `0` or absent, or a page comes back
shorter than its window.

Each item of the answer:

| Member | JSON type | Meaning |
|---|---|---|
| `start_time`, `end_time` | integer | Unix seconds of the detection clip |
| `alarm_type` | integer | Main kind, a number of the recording type table (see [media.md](media.md#recording-types)): 2 motion, 6 person and 8 vehicle seen |
| `events_1` | integer, sometimes a string of digits | Bit field of the kinds: bit *i* set means recording type *i* + 1 (so 2 motion, 32 person, 128 vehicle, 256 pet). Values seen: 2 motion, 32 person, 128 vehicle, 34 person while moving, 130 vehicle while moving; one firmware set bit 19 for a person detected by its AI |

The pair (start time, alarm type) is unique. An item only appears once its
clip is written to the card (the clip lasts more than about 7 s and is
written about 1 to 2 minutes after the start), so the delay is the polling
interval plus the clip length. Without a memory card nothing is listed.
Seen on a C410 and a C460.

Status: **Not implemented**. It would give person, vehicle and pet events,
and the sound detections (types 7, 11, 12, 13), to battery devices and hub
children, and to every camera with a card.

Unconfirmed: that pets set bit 8 (256) as the type table implies, where
`to_be_continued` sits next to the list, and whether a camera paired with a
hub answers the search relayed through the hub; a diagnostics answer of
`searchDetectionList` on a camera with pet detection, and a relayed search,
would confirm them.

### Discovery answer of a sleeping battery device

A sleeping battery camera or doorbell answers the discovery datagram on UDP
20004 without waking, in plain JSON, with among others `sleep`,
`battery_percent`, `battery_charging`, `low_battery`, `power`,
`power_save_status`, `lens_mask`, `last_alarm_time`, `sd_status` and
`firmware_version` (see [discovery.md](discovery.md) and
[power.md](../devices/cameras/power.md)). On a D210, `sleep` turns `false`
when the doorbell wakes for its wake-up trigger (`getWakeUpConfig`,
`wake_up.config.wake_up_type` `doorbell` or `detection`). Short `false`
blips of about 0.1 s were seen every 4 s, so two answers in a row are
needed before trusting a change.

Status: **Not implemented** (the integration only uses port 20004 to
identify devices).

## Status per event type

| Event | Mains camera or doorbell reached directly (camera account) | Battery camera or doorbell | Camera or doorbell paired with a hub |
|---|---|---|---|
| Motion | Implemented (ONVIF) | Partially implemented: `last_alert` time only | Partially implemented: `last_alert` time only |
| Person | Implemented (ONVIF) | Not implemented | Not implemented |
| Vehicle | Implemented (ONVIF) | Not implemented | Not implemented |
| Pet | Implemented (ONVIF) | Not implemented | Not implemented |
| Line crossing | Implemented (ONVIF) | Not implemented | Not implemented |
| Area intrusion | Implemented (ONVIF) | Not implemented | Not implemented |
| Tamper | Implemented (ONVIF) | Not implemented | Not implemented |
| Package delivered, picked up | Implemented (ONVIF) | Not implemented | Not implemented |
| Baby cry, dog bark, cat meow, glass break | Not implemented (not sent over ONVIF) | Not implemented | Not implemented |
| Face, unfamiliar face or person | Not implemented | Not implemented | Not implemented |
| Doorbell press | Implemented (datagram, last alarm) | Implemented (datagram; the last alarm may not move) | Implemented (hub datagram, last alarm) |
| Last alarm time | Implemented (`last_alert`) | Implemented | Implemented |
| Last alarm type | Not implemented | Not implemented | Not implemented |

Without the camera account, a mains device has no ONVIF subscription: only
the `last_alert` time and the doorbell press remain.

## Known-answer vectors

WS-Security password digest (`password_digest`):

| Password | Nonce bytes (Base64) | `Created` | Digest |
|---|---|---|---|
| `camera-password` | `00 01 … 0f` (`AAECAwQFBgcICQoLDA0ODw==`) | `2026-01-01T00:00:00Z` | `E6BcjiVO8/5X6awq9I6FGp48jHQ=` |

Durations and times: `duration(600)` is `PT600S`; `zulu` writes
`2026-12-20T12:10:00Z`.

## Unconfirmed points

- Whether Tapo firmware supports the ONVIF basic notification `Subscribe`
  (push to a client endpoint).
- The source item names Tapo firmware writes in its notifications.
- On which vendor topic each Tapo data item arrives, per firmware, and
  whether the `MyRuleDetector` and `UserAlarm/IVA` topics are ever sent.
- Which devices send the package items.
- Whether every firmware resends the state at a renewal.
- Whether any firmware sends sound detections (`IsBabyCry` or similar) over
  ONVIF.
- Whether a wired hybrid doorbell (D235, D260) serves ONVIF.
- Whether the ring datagram is a broadcast, and what its payload holds.
- The `last_alarm_type` value of a doorbell press.
- The pet bit of `events_1` and the shape of the `searchDetectionList`
  answer around its items.
- The delay between a detection and its ONVIF message, and the shortest
  time a detection stays `true`.
