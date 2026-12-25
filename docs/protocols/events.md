# Events: ONVIF detections, doorbell rings and polled alarms

This document describes every way a Tapo camera, doorbell or camera hub
reports that something happened, and how the integration turns it into
entities. It covers the mains powered cameras and doorbells that serve ONVIF
(C1xx, C2xx, C3xx, C5xx and similar, D130), the battery cameras and
doorbells (C410, C425, C460, D210, D230), the hybrid doorbells (D235, D260),
the doorbells paired with a D100C chime or an H100 or H200 hub, the
cameras and doorbells paired with an H200 camera hub, and the buttons,
switches and sensors a smart hub (H100, H110, KH100) or a camera hub pairs
over its sub-GHz radio, whose events are read from the trigger logs of the
hub.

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
| Ring datagram | UDP limited broadcast to port 20005 | Doorbells paired with a chime or hub, and hubs for their doorbells | A press of the doorbell button | Event entity `doorbell`. Implemented |
| Last alarm | Control channel, `getLastAlarmInfo` | Cameras and doorbells listing the `detection` component, reached directly or through a hub | Time and type of the last alarm | `last_alert` sensor, ring fallback of the event entity. Partially implemented (the type is not exposed) |
| Detection list of the memory card | Control channel, `searchDetectionList` | Devices with a memory card | History of detections with their kinds, battery devices included | Not implemented |
| Discovery answer of a sleeping device | UDP 20004 | Battery cameras and doorbells | `last_alarm_time`, `sleep` and other states, without waking the device | Not implemented |
| Trigger log of a hub | Control channel of the hub, `get_trigger_logs` relayed to each paired device | Buttons, battery light switches, motion, contact, leak, temperature and humidity sensors paired with a smart hub or a camera hub | Presses, turns of a dial, detections, contact changes, leaks, comfort alerts | Event entities, one per function. Implemented (see [Hub trigger logs](#hub-trigger-logs)) |
| Cloud notifications | Vendor cloud, push to the Tapo app | All | Everything the app shows | Not used: the integration is local |

No device pushes its detections to a local client other than through ONVIF;
the button of a doorbell is never an ONVIF event. ONVIF also defines a push
mode, the basic notification to a client endpoint, and Tapo firmware
supports it: a `Subscribe` with a consumer address is answered with a
subscription manager on the ONVIF port (`http://<host>:2020/event-<n>_2020`,
`event-0_2020` and `event-1_2020` seen), and the device then posts `Notify`
messages to the consumer, its producer reference being
`http://<host>:5656/event`. On some firmware (C200 hardware 1.0 with 1.3.6)
only this mode delivers events, the pull point being broken, and a C220
delivers through it the person detection that its pull point does not. A
C720 answers with HTTP 500 a `Subscribe` whose body declares its namespace
prefixes inline, and accepts the prefixes declared on the envelope.
Notifications of one property have been seen posted out of order (an end
before its start); their `UtcTime` orders them. The integration only uses
the pull-point mode.

## ONVIF events

### Service, port and account

| Fact | Value |
|---|---|
| Port | TCP 2020 (`ONVIF_PORT` in `custom_components/tapo_kasa/client/const.py`) |
| Transport | Plain HTTP, no TLS |
| Device service | `/onvif/device_service` (`_DEVICE_PATH`) |
| Event service | Announced by the device; `/onvif/service` on Tapo cameras |
| Pull points | Announced at creation; on Tapo cameras `http://<host>:<port>/event-<port>_<port>`, on a port of its own from 1024 up, a new one for each subscription (1024, 1025 and 1026 for successive subscriptions of a C200) |
| Envelope | SOAP 1.2, `Content-Type: application/soap+xml; charset=utf-8; action="<action URI>"` |
| Credentials | The camera account created in the Tapo app (the RTSP account), as a WS-Security UsernameToken with a password digest |
| Devices | Mains powered cameras and doorbells reached directly. Battery cameras and doorbells (C410, C425, C460, D210, D230) have no ONVIF. Cameras and doorbells paired with a hub have no address of their own on the LAN, and the integration opens no ONVIF session to them. Unconfirmed: whether a hub serves their detections over ONVIF (see [camera hubs](../devices/camera-hubs.md#events)). A D235 on firmware 1.2.3 could not be reached by an ONVIF client either. Unconfirmed: the D235 serves no ONVIF in any power mode |

The device may announce addresses with another host than the one it is
reached at (a translated address, a wrong port). The integration never
sends a request to an announced host, so that an answer can never send the
credentials elsewhere: it keeps the path and the query of an announced
address and sends the request to the host it was given (`rebase_address`).
The announced address itself goes into the `wsa:To` header.

- The device service and the event service are reached on the port given
  (2020).
- A pull point, which also serves the renewals and the cancellation of its
  subscription, is reached on the port its address announces, with its
  path: a TC55 that announces `http://<host>:1024/event-1024_1024` answers
  the pulls on port 1024 with HTTP 200 (`_pull_point`). An address that
  names no valid port, or names the port given, is reached on the port
  given.
- When the announced port refuses the connection, the request is sent once
  more, with a new token, on the port given (`_async_call`). Once the
  device answered there, the client reaches every pull point on the port
  given, and so do the clients the event manager creates after it for the
  same entry (`announced_ports`); the change is logged once at debug level
  ("ONVIF pull points refused on the ports the device announces, using
  port %s").

Unconfirmed: that a Tapo camera serves the path of its pull point on port
2020 as well; no capture shows port 2020 serving or refusing
`/event-<port>_<port>`.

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
[system.md](../devices/cameras/system.md). Some firmware (C200 hardware 3
on 1.4.5, C120 on 1.4.3 and 1.9.1) refuses every `SetSystemDateAndTime` from
1 February 00:00 UTC, whatever the daylight saving flag and the hour sent,
and did so two years in a row; the Tapo app does not set the clock this
way. Unconfirmed: that the refusal ends on 1 March; a setting tried on both
sides of that date would confirm it.

Unconfirmed: whether every model reports `UTCDateTime` in UTC while
daylight saving time is in force, rather than shifted by the hour of
daylight saving time; the offset kept dates the tokens by the clock the
device checks them against either way. A reading of the clock of a few
models on both sides of a change of time would confirm it.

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
    <wsa5:Address>http://192.0.2.40:1024/event-1024_1024</wsa5:Address>
  </tev:SubscriptionReference>
  <wsnt:CurrentTime>2026-12-20T12:00:00Z</wsnt:CurrentTime>
  <wsnt:TerminationTime>2026-12-20T12:10:00Z</wsnt:TerminationTime>
</tev:CreatePullPointSubscriptionResponse>
```

- `Address` is the pull point; every later request goes to its path (see
  [Service, port and account](#service-port-and-account)).
- Each child of `ReferenceParameters`, if any, is echoed as a header block
  of every request to the pull point, marked `wsa:IsReferenceParameter="true"`
  (WS-Addressing 1.0). The integration accepts at most 8 of them, nested at
  most 8 deep, 4096 characters in all (`parse_subscription`). The answer of
  a TC55 has no `ReferenceParameters`.
- `TerminationTime − CurrentTime` is the time granted. A grant beyond a day
  is not believed; without both times the lifetime asked is assumed
  (`parse_lifetime`). A TC55 grants the 600 s asked.

The integration asks for 600 s (`SUBSCRIPTION_LIFETIME`): a camera has only
a few subscription slots (the diagnostic log of a C200 reports "the amount
of MD threads is up to limit :3" on a `CreatePullPointSubscription`), ONVIF
offers no way to list them, and a short lifetime frees a slot that was never
cancelled.

**Relative or absolute termination times.** Some firmware mishandles a
relative `PT600S` and grants far less, even nothing. When the time granted
is less than half the time asked, the integration switches that client to
absolute times written by the device clock (`2026-12-20T12:10:00Z`) and
renews at once (`_absolute`, `_termination`).

**Pull.**

```xml
<tev:PullMessages>
  <tev:Timeout>PT20S</tev:Timeout>
  <tev:MessageLimit>100</tev:MessageLimit>
</tev:PullMessages>
```

Action `http://www.onvif.org/ver10/events/wsdl/PullPointSubscription/PullMessagesRequest`.
The device holds the answer until a message arrives or the timeout ends,
then answers `PullMessagesResponse` with `CurrentTime`, `TerminationTime`
and zero or more `wsnt:NotificationMessage`. The integration asks for 20 s
(`PULL_TIMEOUT` = 20, `PULL_LIMIT` = 100), under the 25 s or so after which
some firmware closes a connection that carries nothing (see
[Behaviour and quirks](#behaviour-and-quirks)), and gives the HTTP exchange
the pull timeout plus its own 10 s. A pull the device closes without
answering (the server disconnects before any response) is returned as no
answer at all, which leaves the subscription as it was (`async_pull`
returns `None`).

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
failure: a device that does not answer drops it at its termination time. It
sends it only when the event manager stops (the unload of the entry, the
stop of Home Assistant, the last detection sensor disabled), and before a
client that already holds a subscription creates another one. A
subscription given up after a failure is left to expire, not cancelled (see
[How the integration subscribes](#how-the-integration-subscribes)), since
some firmware is reported to cancel on an `Unsubscribe` every subscription
it holds, those of other clients included. Unconfirmed: which firmware does
so (a C200 hardware 1.0 with 1.3.6 is suspected); a pull of a second
subscription after the cancellation of a first would tell.

**Synchronisation point.**

```xml
<tev:SetSynchronizationPoint/>
```

Action `http://www.onvif.org/ver10/events/wsdl/PullPointSubscription/SetSynchronizationPointRequest`.
Sent to the pull point, it asks the device to send the current state of
every property again, as `Initialized` messages. A C200 with firmware 1.3.4
answers it without a fault. The integration sends it right after each
creation, once the termination time is settled (`_async_synchronize`), so
that a detection in progress when the subscription is created is reported
at once. The request is optional: a fault, an error status, a timeout or a
lost connection is logged at debug level ("ONVIF synchronization point not
set: %s") and the subscription is kept, its states then arriving only as
they change; refused credentials are raised as for any other request. The
device time of each creation, renewal and synchronization point is kept
(`synchronized`): the `CurrentTime` of the creation and renewal answers, or
the local clock plus the clock offset when an answer does not tell it, and
the local clock plus the offset for the synchronization point. It tells the
states the device only sends again (see
[Behaviour and quirks](#behaviour-and-quirks)).

### Faults and errors

| Answer | Meaning | Integration (`parse_answer`) |
|---|---|---|
| HTTP 401 | Refused credentials | `TapoKasaAuthError` |
| SOAP fault whose code, subcode or reason contains `auth`, `invalidsecurity` or `failedcheck` (`ter:NotAuthorized`, `wsse:FailedAuthentication`, `wsse:InvalidSecurity`, `wsse:FailedCheck`, "Sender not Authorized") | Refused token: wrong account, or a `Created` too far from the device clock | `TapoKasaAuthError` |
| Fault or error status on a pull, renewal or unsubscription (`wsrf-rw:ResourceUnknownFault` "Subscription not found"; an HTTP 400 with `ter:InvalidArgVal` from a TC55 asked to renew a subscription it lost at a restart) | The subscription expired, the device restarted, or the slot was reclaimed | `TapoKasaOnvifSubscriptionError`; the subscription is forgotten |
| Fault or error status on a synchronization point | Refused request; the subscription still works | `TapoKasaResponseError`, logged at debug level; the subscription is kept |
| No answer: the device closes the connection of a held pull without a response | A pull held for long, cut by the firmware | No error: the pull is sent again |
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
| `Message@PropertyOperation` | `Initialized`: the current state, sent for every property when a subscription is created and again at renewals, and on some firmware for live changes too (see [Behaviour and quirks](#behaviour-and-quirks)); `Changed`: a change; `Deleted`: the property no longer exists |
| `Source/SimpleItem` | Which property: video source, analytics configuration, rule. They tell apart the lenses and the rules of one device |
| `Data/SimpleItem` | The state: one or more named boolean items, `true` or `false` in every Tapo message seen; the XML boolean type also allows `1` and `0` |

Tapo firmware writes these source items: `VideoSourceConfigurationToken`
`vsconf`, `VideoAnalyticsConfigurationToken` `VideoAnalyticsToken` and
`Rule`, whose value names the rule of the topic (`MyMotionDetectorRule`,
`MyPeopleDetectorRule`, `MyTPSmartEventDetectorRule`,
`MyIntrusionDetectorRule`, `MyLineCrossDetectorRule` and
`MyTamperDetectorRule` seen). In the pull answers of a TC55, each
`NotificationMessage` also carries an empty `SubscriptionReference/Address`.

The integration (`parse_events`, `_message_events` in
`custom_components/tapo_kasa/client/onvif.py`) turns each data item of a
message into one `TapoKasaOnvifEvent`: topic normalised by stripping blanks
and trailing `/` and `.` (`normalize_topic`), the detection key from the
topic table below, the item name and raw value, the value as a boolean when
it reads `true` or `false` in any case and with any surrounding blanks, and
for the item of a detection, named `Is` followed by a capital letter
(`IsMotion`, `IsPeople`), when it reads `1` or `0` as well (`item_state`):
the `1` or the `0` of another item may be a count, never a detection. Then
come the property operation, the time and the source items. A message without data item gives one event with
an empty name and value.

### Topics and data items

What Tapo mains cameras are seen to send:

| Topic | Data items seen |
|---|---|
| `tns1:RuleEngine/CellMotionDetector/Motion` | `IsMotion` |
| `tns1:RuleEngine/CellMotionDetector/People` | `IsPeople` |
| `tns1:RuleEngine/PeopleDetector/People` | `IsPeople` |
| `tns1:RuleEngine/TPSmartEventDetector/TPSmartEvent` | `IsTPSmartEvent`, and one item per smart detection kind: `IsVehicle` (C325WB), `IsPet` (C720 on firmware 1.3.2, none before it) |
| `tns1:RuleEngine/CellMotionDetector/TpSmartEvent` | `IsVehicle` |
| `tns1:RuleEngine/CellMotionDetector/LineCross` | `IsLineCross` (C310, C520WS) |
| `tns1:RuleEngine/LineCrossDetector/LineCross` | `IsLineCross` (C210) |
| `tns1:RuleEngine/CellMotionDetector/Tamper` | `IsTamper`, rule `MyTamperDetectorRule` |
| `tns1:RuleEngine/CellMotionDetector/Intrusion` | `IsIntrusion` (C310 hardware 2.0 with 1.3.11) |

The event properties (`GetEventProperties`) of a C720 and of a C325WB
announce only the `CellMotionDetector`, `TamperDetector`,
`LineCrossDetector`, `PeopleDetector` and `TPSmartEventDetector` topics,
and `IntrusionDetector` on the C325WB; those of a C575D on 1.0.5 announce
`CellMotionDetector/Motion`, `PeopleDetector/People`,
`LineCrossDetector/LineCross`, `TamperDetector/Tamper` and
`TPSmartEventDetector/TPSmartEvent`. No message of `TamperDetector/Tamper`
or of `IntrusionDetector` has been seen.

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
The `MyRuleDetector` and `UserAlarm/IVA` topics are announced by no Tapo
device read, and no message of them has been seen. A detector topic of the
rule engine that the table does not list, of the form
`tns1:RuleEngine/<name>Detector/<name>` (`_DETECTOR_TOPIC`), such as one
under the `IntrusionDetector` topic a C325WB announces, takes the Tapo items
and no other item (`detection`): the name of the item decides the
detection, as under the vendor topics. An event of any other topic or item,
`IsTPSmartEvent` included, or whose value is not a boolean, has no
detection and is ignored.

Unconfirmed:

- on which of the vendor topics each Tapo item arrives on each firmware
  (the table accepts all of them everywhere);
- the child topic and the data item of the `IntrusionDetector` topic;
- whether the package items exist on cameras other than doorbells and
  outdoor cameras listing `packageDetection`.

A debug log of the integration (it logs, once, each topic it ignores, up to
32 topics) or a capture of pulls while each detection is triggered would
confirm them.

### Behaviour and quirks

- **State at subscription and renewal.** The device sends the current state
  of every property with `PropertyOperation="Initialized"` when the
  subscription is created, and again at renewals and after a
  synchronization point. Such a message is a state, not a new detection. A
  TC55 labels live changes `Initialized` as well (a motion start at
  03:55:30 and its end one second later, both `Initialized`, 53 s after the
  creation whose `CurrentTime` is 03:54:37), and a C325WB sends a vehicle
  detection twice with the same time, `Initialized` then `Changed`: the
  label alone does not tell a resent state. The integration takes an
  `Initialized` message for a resent state only when it carries no
  `UtcTime`, or a `UtcTime` no later than 5 s (`_RESENT_MARGIN`, the device
  writes the time by the second and the time of the synchronization point
  is estimated) after the device time of the last creation, renewal or
  synchronization point of the subscription; any later one is a live
  change (`_resent` in `custom_components/tapo_kasa/events.py`).
  Unconfirmed: that every firmware resends the state at a renewal and not
  only at the creation; a pull right after a creation and after a renewal
  would show it.
- **Most detections report their end.** Motion, person, vehicle, pet,
  intrusion and tamper go `true` at the start and `false` at the end. Line
  crossing and packages are instantaneous by nature and may never be
  followed by `false`. A C325WB never ends a vehicle detection: it sends
  `true` (`Initialized`, then `Changed`) and no `false`. Unconfirmed: which
  other firmware leaves a vehicle or pet detection without its end.
- **Held pulls cut short.** A C210 and other cameras close a held pull
  without answering (the client sees the server disconnect without a
  response), some after about 25 to 27 s; the next pull on the same
  subscription works. The integration pulls again (see
  [How the integration subscribes](#how-the-integration-subscribes)).
  Unconfirmed: the models other than the C210 that do so.
- **Duplicates.** A device may repeat `true` without a `false` in between.
- **Stuck detections.** Some cameras (a C530WS, a D130) leave a detection
  `true` for 10 minutes to 15 hours, then flap at the next real event; on
  one D130, 30 of 396 detections in 10 days. The state resent at renewal or
  after a synchronisation point is the only correction a client gets.
- **Sound detections.** Baby cry, dog bark, cat meow and glass break are
  not seen over ONVIF; they only appear in the recordings and the detection
  list of the memory card (types 7, 11, 12 and 13, see
  [media.md](media.md#recording-types)). Unconfirmed: whether an `IsBabyCry`
  or similar item exists on any firmware.
- **Doorbell button.** The press is not an ONVIF event (see
  [Doorbell rings](#doorbell-rings)).
- **Subscription slots.** A camera holds a few subscriptions (three on a
  C200, see [Subscription lifecycle](#subscription-lifecycle)); one never
  cancelled keeps its slot until its termination time.
- **Devices without ONVIF** (battery devices, D235) time out on port 2020.
  Unconfirmed: that a camera hub does the same (see
  [camera hubs](../devices/camera-hubs.md#events)); its paired cameras have
  no address of their own to be asked.
- **Timing.** A message is available to the pending pull as soon as the
  device raises it, so a held pull returns within moments of the detection.
  A TC55 ended a motion one second after its start, and a C575D reported a
  person within about 10 s of a person walking past. Unconfirmed: the delay
  between the start of a detection and its message, and how long a
  detection stays `true` at least, per kind and per model; timestamps of a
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

1. Create the subscription (cancelling one already held by the client),
   then set its synchronization point.
2. Before each pull, a subscription whose lifetime is spent raises
   `TapoKasaOnvifSubscriptionError` without any traffic; otherwise it is
   renewed when 300 s or less are left (`_RENEW_MARGIN`, half the
   lifetime).
3. Pull (20 s, 100 messages), hand the events to the listeners, then mark
   the events as working.
4. After a pull that brought nothing, wait 1 s (`_IDLE_PAUSE`), for devices
   that answer at once instead of holding the pull.
5. A pull the device closed without answering is no failure and does not
   tell that the events work: the manager waits 1 s and pulls again.
6. A renewal or a pull that times out or loses its connection
   (`TapoKasaConnectionError`) is tried again on the same subscription after
   5 s (`_CONNECTION_PAUSE`), logged at debug level ("Events of %s not
   pulled, trying again on the same subscription: %s"), up to 2 times in a
   row (`_CONNECTION_RETRIES`); a third failure in a row gives the
   subscription up, as a camera that restarts refuses the connection for
   longer and no longer serves the subscription once back. A success resets
   the count.

**Failures** (`_async_handle_failure`):

- The first refusal of the camera account since the last successful pull
  is retried at once, with a new client that reads the device clock again,
  and is not reported: it most often comes from a device clock that moved.
- Any other failure marks the events as not working, is logged as a warning
  the first time and at debug level while it lasts, and is retried with a
  new client after 10, 20, 40, 80, 160, 320, then 600 s for every later
  attempt (`_RETRY_DELAYS`). A fault, an error status or a spent
  subscription gives the subscription up at once; a timeout or a lost
  connection does so only after the retries of step 6 above.
- The subscription given up is not cancelled: the device drops it once its
  lifetime is spent (see the `Unsubscribe` request in
  [Subscription lifecycle](#subscription-lifecycle)).
- Each new client reaches the pull points on the port the previous one
  settled on (see [Service, port and account](#service-port-and-account)).
- Once a pull succeeds after failures, "Events of %s are received again" is
  logged at info level.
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
| `resent` | True for an `Initialized` message that only repeats a state: not dated, dated no later than 5 s after the device time of the last creation, renewal or synchronization point, or received while no such time is known (see [Behaviour and quirks](#behaviour-and-quirks)) |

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
| `vehicle` | motion | `getVehicleDetectionConfig` (`vehicle_detection.detection`, component `vehicleDetection`) is answered | Yes | the end, or 60 s after the last detection without any end (`_SAFETY_END`) |
| `pet` | motion | `getPetDetectionConfig` (`pet_detection.detection`, component `petDetection`) is answered | Yes | the end, or 60 s after the last detection without any end |
| `line_crossing` | motion | `getLinecrossingDetectionConfig` (`linecrossing_detection`, component `linecrossingDetection`) is answered | No | 30 s after the last detection (`_PULSE`), or the end |
| `intrusion` | occupancy | component `intrusionDetection` is listed | No | the end |
| `tamper` | tamper | `getTamperDetectionConfig` (`tamper_detection.tamper_det`, no component gate: older firmware answers it without listing the component) is answered | No | the end |
| `package_delivery` | none | component `packageDetection` is listed | Yes | 30 s, or the end |
| `package_pickup` | none | component `packageDetection` is listed | No | 30 s, or the end |

The read decides whether the sensor exists, not whether the detection is
turned on: a detection turned off in the Tapo app simply never fires. The
reads are those of [detection.md](../devices/cameras/detection.md).

Behaviour (`_async_handle_update`):

- A sensor keeps the properties (`source`) that detect and is on while it
  keeps any: a device reports a detection once per lens and per rule. A
  property that stops detecting is forgotten. Since the source items come
  from the device, at most 16 properties are kept at once
  (`_PROPERTY_LIMIT`), far more than the lenses and rules of a camera:
  beyond, the one reported the longest ago is forgotten, which is logged
  once at warning level ("%s reports detection %s by more than %s
  properties at once, the oldest forgotten").
- For a detection that reports its end, each update sets the state of its
  property, `Initialized` included, which also corrects a stuck state at
  renewal.
- For an instantaneous detection (line crossing, packages), a `true` that
  is not a resent state turns the property on and restarts the 30 s timer,
  a live change labelled `Initialized` included; a resent `true` is
  ignored; a `false` turns the property off. When the timer fires, every
  property of the sensor is cleared.
- The vehicle and pet sensors end by the device, or by a safety timer: each
  `true`, a resent one included, restarts a 60 s timer (`_SAFETY_END`,
  longer than a vehicle or a pet usually stays in view), and when it fires
  every property of the sensor is cleared and "%s reported no end of
  detection %s, turning it off" is logged at debug level. A camera that
  never ends a vehicle detection (see
  [Behaviour and quirks](#behaviour-and-quirks)) thus shows it for 60 s
  after its last report.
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
| Synchronisation point (`SetSynchronizationPoint`) | Implemented: sent after each creation, a refusal ignored |
| Pull point on its announced port, with one try on port 2020 | Implemented |
| `1` and `0` as the values of a detection item | Implemented |
| Safety end of the vehicle and pet detections | Implemented |

## Doorbell rings

The press of a doorbell button reaches the local network in two ways: a
datagram sent at the press (Unconfirmed: how soon after it), and the last
alarm the doorbell keeps, read on the control channel. The doorbell side
(components, pairing requests, wake-up) is described in
[doorbells.md](../devices/doorbells.md#the-press-of-the-button).

### The ring datagram

| Fact | Value |
|---|---|
| Transport | UDP over IPv4, limited broadcast to 255.255.255.255, from source port 20006 to destination port 20005 (`RING_PORT` in `custom_components/tapo_kasa/client/ring.py`) |
| Sender | The doorbell itself when reached directly (a D235, a D130), and the hub, from its own address, for a doorbell paired with a hub (an H200). Unconfirmed: whether the H100 and the H500 announce the rings of their doorbells this way; a capture of a press on each would confirm it |
| Payload | 147 bytes on a D235: a 16-byte header starting `01 00 00 01` that holds the length of the rest (`00 83`, 131), then undocumented bytes. A ring is told by the source address and the arrival alone |
| Repetitions | One datagram per press on a D235. Unconfirmed: that no model sends several datagrams for one press |
| Condition | Unconfirmed: sent only while a chime (D100C) or a hub (H100, H200) is paired with the doorbell; a D260 on firmware 1.6.8 sent nothing until an H100 was paired, and a D205 stopped sending after a firmware update (1.2.8) until it was paired with an H100; a capture of a press before and after the pairing would confirm it |
| Authentication | None: any host of the local network can send a datagram with a forged source address |

A hub's datagram tells that one of its doorbells rang, not which one.

The datagram is a limited broadcast: a computer of the network that is
paired with nothing receives it, and it stays on the network segment (and
VLAN) of its sender. A listener bound to all IPv4 interfaces on port 20005
receives it, and the system hands it to every socket bound to the port with
`SO_REUSEPORT`, so several programs of one host each receive every ring.
Unconfirmed: what the undocumented part of its payload holds (doorbell
identity, time).

### How the integration receives rings

**Listener** (`TapoKasaRingListener`, `custom_components/tapo_kasa/client/ring.py`):

- One UDP socket for the whole process, bound to `0.0.0.0:20005` with
  `SO_REUSEPORT` wherever the system has the option
  (`reuse_port=hasattr(socket, "SO_REUSEPORT")`), so that the port is
  shared with the other listeners of the host, each of which receives every
  broadcast. A single socket serves every device, since a datagram sent to
  the host alone would reach only one socket of such a group. It is kept in
  the data of Home Assistant (`_RINGS` in
  `custom_components/tapo_kasa/rings.py`), opened by the first
  registration, closed when the last registration is withdrawn or when
  Home Assistant stops.
- A device registers a callback under its host. A host name is resolved
  once, at registration, to its IPv4 addresses; an address that cannot be
  resolved, a port that cannot be bound (another socket holds it without
  `SO_REUSEPORT`) or a system that refuses the option on the socket raises
  `TapoKasaConnectionError`.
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
paired doorbells. A doorbell the hub lists apart from its child list does
not count, since the hub relays nothing to it, and a doorbell that another
entry of the integration holds has no coordinator in the entry of the hub.
The registration follows the devices of the entry (`SIGNAL_NEW_DEVICE`): it
is made when the first doorbell comes, and withdrawn when the last one
leaves or the entry unloads. A failure to
open the port or resolve the host does not fail the setup: a warning is
logged once for all entries, and rings are then learned from the last alarm
only.

**Dispatch** (`_async_ring`): when the device is or pairs a single doorbell
and the entry holds it, the ring is sent at once on the dispatcher signal
`tapo_kasa_ring_<device identifier>` (`ring_signal`). Otherwise, with
several doorbells behind a hub, whichever entry holds each, every doorbell
the entry holds is read at once (`_async_attribute`: `async_refresh`, one
after the other since they share the hub's connection, even within the
cooldown of a refresh asked for just before), and the one whose last alarm
reports a ring fires it, which its entity tells back on the signal
`tapo_kasa_ring_fired_<device identifier>` (`ring_fired_signal`): the ring
of a doorbell another entry holds fires none of them, and that entry learns
it from the last alarm of its doorbell at its next refresh. One round of
reads runs at a time per entry, and the announcements that arrive during it
have the doorbells read once more when it ends (`_async_read`). A datagram
arriving while the entry unloads, or once its last doorbell left, is
dropped.

**Lost rings.** When a round fires no ring, while every doorbell the device
is or pairs is held by the entry, was read by a refresh that succeeded and
has its ring entity, the ring is lost and a warning is logged once per
loaded entry, with the name and model of the device and of its doorbells,
never an address: "Ring announced by %s is lost: none of its doorbells (%s)
reports it as its last alarm". When a read failed or a doorbell has no ring
entity, only "Ring announced by %s not found: %s could not report it" is
logged, at debug level. A doorbell the entry does not hold may be the one
that rang, and then nothing is logged.

### Event entity

`custom_components/tapo_kasa/event.py`, `RINGS`, `TapoKasaRingEvent`
(`PARALLEL_UPDATES` = 0):

| Key and translation key | Device class | Event types | Exists when |
|---|---|---|---|
| `doorbell` | `doorbell` | `ring` (`DoorbellEventType.RING`) | The device is a doorbell (`_is_doorbell`), reached directly or through a hub; the entity belongs to the doorbell's device |

A ring is fired once whichever way it arrives first:

- **Announced** (`_async_announced`): the signal fires `ring` at once,
  unless a ring learned from the last alarm was fired less than 2 s before
  (`_SAME_RING`). The event carries the time the announcement arrived.
- **From the last alarm** (`_apply`, at each refresh of the doorbell):
  when `last_alarm_time` changes to a value other than the one known, and
  `last_alarm_type` is `ring` or `doorbell` in any case
  (`_RING_ALARM_TYPES`), `ring` is fired, unless an announced ring was fired
  since the previous change. The first value known after the entity is
  created (a restart included) is history and fires nothing. An earlier time
  than the known one is a new alarm too: a camera kept off the internet sets
  its clock back after a power cut. A time of `0` or an empty string is no
  ring whatever its type, and a negative time or one past
  `LATEST_TIMESTAMP` (the end of the year 9999) is unreadable and changes
  nothing. The event carries the `last_alarm_time` of the alarm, however
  old.

Every ring carries the attribute `alarm_time` (`ATTR_ALARM_TIME`, "Ring
time"): the time of the press in ISO 8601 to the second, in UTC (for
example `2026-12-20T12:35:00+00:00`).

Status: doorbell press **Implemented**. A doorbell whose firmware does not
report its rings in its last alarm, and that shares a hub with another
doorbell, loses its announced rings (the hub's datagram cannot be
attributed), which the warning above reports. Unconfirmed: a battery doorbell such as the D210 does not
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

## Hub trigger logs

The buttons, switches and sensors a hub pairs over its sub-GHz radio (smart
hubs H100, H110, KH100; camera hubs H200, H500) push nothing to a local
client. What they report, a press, a turn of a dial, a detection, a contact
change, a leak or a comfort alert, lands in a trigger log the hub keeps for
each of them, which a client reads page after page. The products and their
event names are described in
[hubs.md](../devices/hubs.md#trigger-logs-and-event-history) and
[hub-children.md](../devices/hub-children.md#trigger-log-events).

### Request and page

The request, relayed to the paired device (`control_child` on a smart hub,
`controlChild` carrying a SMART request on a camera hub; see
[requests.md](requests.md)):

```json
{"method":"get_trigger_logs","params":{"start_id":0,"page_size":10}}
```

| Member | Meaning |
|---|---|
| `params.start_id` | `0` for the newest entries; otherwise the identifier the page starts from, going back |
| `params.page_size` | Entries per page |
| `result.start_id` | Identifier of the newest entry of the log |
| `result.sum` | Number of entries the log holds |
| `result.logs` | Entries, newest first: `id` (positive integer), `timestamp` (Unix seconds by the clock of the hub), `event` (name of the event), `params` (object, optional, such as `rotate_deg` for a turn of a dial or `on_off` for a press on a battery light switch) |

The identifiers of the log of one device increase with time. They may run
without gaps (1 to 7 for a motion sensor paired with an H110 on firmware
1.4.4) or leave gaps between consecutive entries, and a gap does not mean a
lost entry; the identifiers of two devices cannot be compared, only the
timestamps order their entries. Unconfirmed: that the gaps come from one
counter the hub shares between its paired devices (see
[trigger logs of a smart hub](../devices/hubs.md#trigger-logs-and-event-history)).
Identifiers only grow: a log whose newest entry is below one read before
was cleared, by a new pairing of the device or a reset of the hub that
started its numbering again. A hub
also discards the oldest entries of a log as they age.

A request that leaves `page_size` out is answered with the 5 latest
entries, newest first, `result.start_id` being the identifier of the newest
(a T100 and an S200D on firmware 1.12.0, a T300 on 1.7.0, with 14 to 86
entries logged). A smart hub answers pages of 10, and much larger ones too
(a page of 5000 was answered with 907 entries); a page asked from a
`start_id` starts with the entry of that identifier itself. A client that
reads further back only keeps, from each page, the entries older than every
entry it already gathered, so the repeated entry is dropped. Unconfirmed:
whether an H200 takes `page_size` for the devices paired with it, as a
smart hub does (the integration asks 10, then 5 after a refusal).

### How the integration reads them

| Item | Code | Behaviour |
|---|---|---|
| Request | `catalog.trigger_logs(start_id, page_size)`, `catalog.trigger_page` in `client/catalog.py` | A page needs `start_id`, `sum` and the list `logs` (integers checked, booleans refused). An entry needs an `id` of 1 or more, a `timestamp` from 0 to `LATEST_TIMESTAMP` and a non-empty `event`; an entry that fails is left out, an identifier listed twice keeps its first entry, and the entries are sorted newest first. A page that fails is an error of the device without a code |
| Query | `TapoKasaDevice.async_trigger_logs(requests, page_size)` in `client/device.py` | One page per device, all relayed in one query of priority `EVENT` (after the writes, before the state reads; see [requests.md](requests.md#priority-gate)) with the time limit of slow reads, `SLOW_READ_TIMEOUT` (4 s), through `async_query_children`, while `children_batching` is not `False`. A query of several devices that runs out of time is sent again as one query per device, so that a device slow to answer only costs its own page; pages read are kept, a device whose page is late gets an error in its place, and the error is raised only when every device was late. A hub that refuses batches of several relays gets one query per device for a while (see [requests.md](requests.md#several-children-in-one-query)) |
| Poller | `TapoKasaHubEvents` in `hub_events.py` | Created for every hub at setup, started once the platforms are set up, stopped at unload. Only the devices with an enabled event entity are read (an entity registers its device when added, unregisters it when removed); nothing is read while none is registered, and only the devices the hub lists within reach |
| Cycle pace | `_CYCLE_FACTOR` (3), `EVENT_MIN_DELAY` (1 s), `EVENT_MAX_DELAY` (5 s), `EVENT_FAILURE_DELAY` (30 s) | The next cycle comes three times the duration of the last one later, within 1 and 5 s. A cycle that fails as a whole doubles the pause, up to 30 s; the next one that reads a log sets it back. The cycles run as background tasks of the entry, planned by a timer |
| Page size | `EVENT_PAGE_SIZE` (10), `_SMALL_PAGE` (5), `_SMALL_PAGE_PERIOD` (3600 s) | A page refused as invalid parameters makes the poller ask for 5 entries during an hour, then 10 again; the first such refusal is a warning ("%s refuses pages of %s trigger log entries, %s are asked for during %s seconds"), later ones debug records |
| Device pace | `_listened` entries of the poller | A device whose page is refused waits twice as long at each refusal in a row, from 1 s up to 30 s. A device that is not a button is read every 15 s (`_UNBATCHED_INTERVAL`) while the hub takes one query per device, since its state comes with each refresh of the hub anyway. A button paired with a camera hub whose log stayed empty for 10 good reads in a row (`_EMPTY_READS`) is read every 30 s (`_EMPTY_INTERVAL`) until its log holds an entry, since some firmware keeps it empty whatever the presses. Every other device is read at every cycle |
| Arming | `TapoKasaTriggerTracker` in `client/triggers.py`, one per registered device | The first good page arms the tracker: its mark is the highest identifier the page names (`start_id` or an entry). What the log holds then is history, never fired: at setup, at a reload, when an entity is enabled, when a device is registered anew |
| New entries | `TapoKasaTriggerTracker.feed` | Entries above the mark are new. A page made only of new entries may hide more further back: the tracker asks for the page that starts at the oldest entry gathered, read in the same cycle, and keeps from it only the entries older than every one gathered. It stops when a page reaches the mark, when the entries gathered are as many as `sum`, when the oldest gathered is too old to be fired, or when `EVENT_MAX_ENTRIES` (50) are gathered. The entries are then fired oldest first and the mark moves to the newest |
| Cap | `EVENT_MAX_ENTRIES` (50) | At most 50 entries are fired for one read of a log, the newest ones. When more were found, or the walk back stopped at the cap, the warning "A trigger log holds %s new entries or more since it was last read, older ones are not fired" is logged |
| Staleness | `EVENT_STALE_SECONDS` (120) | An entry older than 120 s by the clock of the hub when it would be fired is dropped (debug record with the count), so that a press read late, after an outage, does not start an automation. While the time of the hub is unknown, entries are fired whatever their age |
| Clock of the hub | `hub_time`, `catalog.HUB_CLOCKS`, `_CLOCK_TRUSTED` (60 s) | The time the hub last reported, from its time read (`SMART_TIME`, `timestamp`) or its clock status (`CLOCK`, `system.clock_status.seconds_from_1970`), plus the time elapsed since the poller noted it. When the first pages of a cycle hold a new entry that looks stale while the time was noted over 60 s ago, the clock reads of the hub are sent again (`async_read_now`) before any entry is aged: a SMART hub reports its time once an hour, and a hub that restarted or had its clock set stamps its entries by another clock. A failed read of the time leaves the entries aged by the last report |
| Clearing | `TapoKasaTriggerTracker.feed` | A page whose newest identifier is below the mark shows a cleared log: the tracker arms again on it, firing nothing, and keeps the mark from before aside. When a later page holds entries above the current mark, the mark kept aside is dropped; if those entries reach it, the log is the one read before (a starting hub can answer an empty or short page by mistake), and nothing up to that mark is fired again |
| Failures | `TapoKasaTriggerTracker.fail` | A failed read abandons the pages gathered without moving the mark, so that the next read gathers them again and nothing is fired twice. A page that comes back after the hub listed its device out of reach is set aside the same way; the entries are fired once the device is back within reach, unless they are stale by then. Failures are logged at debug level, the second in a row as a warning, and the recovery after a warning at info level, for the cycles, each device and the reads of the time |
| Diagnostics | `diagnostics.py` | The pause, the duration of the last cycle, whether the pages travel in batches, and for each device whether its log is armed; never the entries |

### Event entities

`TapoKasaTriggerEvent` in `event.py`: one event entity per function of a
paired device whose entry in the list of its hub (`CHILD_ENTRY`) lists the
component `trigger_log`. Each new entry fires the event its name maps to; an
entry of another name, or whose parameters make no event, fires nothing and
is logged once at debug level (`log_unknown`).

| Key | Devices | Entry names and event types | Enabled by default |
|---|---|---|---|
| `motion_event` | Motion sensors | `motion` → `motion` | No |
| `contact_event` | Contact sensors | `open` → `opened`, `close` → `closed`, `keepOpen` → `left_open` | No |
| `leak` | Leak sensors | `waterLeak` → `leak_detected`, `waterDry` → `leak_cleared` | No |
| `comfort` | Temperature and humidity sensors | `tooDry` → `too_dry`, `tooWet` and `tooHumid` → `too_humid`, `tooHot` → `too_hot`, `tooCold` → `too_cold` | No |
| `button` (named after its device) | Buttons | `singleClick` → `single_press`, `doubleClick` → `double_press`, `rotation` → `rotate_clockwise` for a positive `params.rotate_deg`, `rotate_counterclockwise` for a negative one, with the attribute `degrees` (`ATTR_DEGREES`) holding the angle without its sign; a turn without an angle, or of no angle, fires nothing. Every button (`subg.trigger.button`: the S200B and the S200D) offers the four event types | Yes |
| `press` | Battery light switches | `singleClick` with a boolean `params.on_off` → `turned_on` or `turned_off` | No |

Only the buttons are enabled by default: the state of a sensor already comes
with every refresh of its hub, and every enabled entity costs reads of its
log.

The S200B and the S200D log the turns of their dial as `rotation` entries
with a signed `params.rotate_deg`, a multiple of 30 degrees, positive
clockwise and negative anticlockwise (`-30`, `90`, `60` and `-60` seen on an
S200B on firmware 1.10.0). A quick turn gives several entries, some stamped
in the same second, whose angles add up to the turn; each fires its own
event. Unconfirmed: the names of the comfort alerts other than `tooDry`,
which are taken from the names of the settings they follow; a capture of
the log of a T310 or T315 after each alert would confirm them.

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

| Event of a device paired over the sub-GHz radio of a hub | Status |
|---|---|
| Single and double press of a button | Implemented (trigger log; enabled by default) |
| Turn of the dial of a button (S200B, S200D) | Implemented (trigger log) |
| Press on a battery light switch, with the state set | Implemented (trigger log; disabled by default) |
| Motion detection | Implemented (trigger log; disabled by default) and as a binary sensor from the refresh of the hub |
| Contact opened, closed, left open | Implemented (trigger log; disabled by default) and as a binary sensor from the refresh of the hub |
| Leak detected, leak cleared | Implemented (trigger log; disabled by default) |
| Too dry, too humid, too hot, too cold | Implemented (trigger log; disabled by default); Unconfirmed: every name but `tooDry` |
| Paging back through a log, arming, clearing, staleness by the clock of the hub, 50-entry cap | Implemented |

## Known-answer vectors

WS-Security password digest (`password_digest`):

| Password | Nonce bytes (Base64) | `Created` | Digest |
|---|---|---|---|
| `camera-password` | `00 01 … 0f` (`AAECAwQFBgcICQoLDA0ODw==`) | `2026-01-01T00:00:00Z` | `E6BcjiVO8/5X6awq9I6FGp48jHQ=` |

Durations and times: `duration(600)` is `PT600S`; `zulu` writes
`2026-12-20T12:10:00Z`.

## Unconfirmed points

- Whether a Tapo camera serves the path of its pull point on port 2020 as
  well as on the announced port.
- Whether some firmware cancels every subscription it holds, those of other
  clients included, on an `Unsubscribe`.
- Whether the refusal of `SetSystemDateAndTime` from 1 February ends on
  1 March.
- On which vendor topic each Tapo data item arrives, per firmware, and the
  child topic and the data item of the `IntrusionDetector` topic.
- Which devices send the package items.
- Whether every firmware resends the state at the creation and at a
  renewal.
- Whether any firmware sends sound detections (`IsBabyCry` or similar) over
  ONVIF.
- Whether a wired hybrid doorbell (D235, D260) serves ONVIF.
- What the undocumented part of the payload of the ring datagram holds,
  and whether the H100 and the H500 send it.
- The `last_alarm_type` value of a doorbell press (`ring` or `doorbell`),
  and how long after the press the datagram arrives and the last alarm
  moves.
- The pet bit of `events_1` and the shape of the `searchDetectionList`
  answer around its items.
- The delay between a detection and its ONVIF message, and the shortest
  time a detection stays `true`.
- Whether an H200 takes `page_size` in `get_trigger_logs` for the devices
  paired with it (10 is asked for, 5 after a refusal).
- The names of the comfort alerts of the temperature and humidity sensors
  other than `tooDry`.
- Which firmware other than that of the C325WB leaves a vehicle or pet
  detection without its end, and which models other than the C210 close a
  held pull without answering.
