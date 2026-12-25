# Hub children

This document describes the battery powered sub-GHz devices that pair with a
hub of the smart dialect (Tapo H100, Kasa KH100) and, for the sensors, with
the camera hubs H200 and H500: the T100 motion sensor, the T110 contact
sensor, the T300 water leak sensor, the T310 and T315 temperature and
humidity sensors (the T315 with a display), the S200B button and the S200D
remote dimmer, the S210 and S220 battery light switches, and the KE100 and
KE110 thermostatic radiator valves. For each type it gives the category and
identity members, the state members with their JSON type, unit, range and
values, the settings and how to write them, the events of the trigger log,
the battery and signal members, the firmware differences and quirks, and the
entities the integration gives each of them.

How a hub lists its children, relays requests to them, pairs them and keeps
their trigger logs is described in [hubs.md](hubs.md); this document
assumes it. The IR remotes learnt by the H110 are described in
[ir-hubs.md](ir-hubs.md), and the cameras and doorbells paired with an H200
or H500 in [camera-hubs.md](camera-hubs.md).

**Status: Supported**, for every child type below, whether it is paired with
an H100, a KH100, the sub-GHz side of an H110, an H200 or an H500. Version
0.0.1 of the integration makes each child a device of its own, linked to its
hub, with the entities listed per type; a few settings are Not implemented
(see [What the integration does today](#what-the-integration-does-today)).

## Contents

- [Categories and models](#categories-and-models)
- [List entry and get_device_info](#list-entry-and-get_device_info)
- [Common components](#common-components)
- [Common methods](#common-methods)
- [Availability](#availability)
- [Battery and signal](#battery-and-signal)
- [Firmware](#firmware)
- [History records](#history-records)
- [Trigger log events](#trigger-log-events)
- [Entities common to every child](#entities-common-to-every-child)
- [T100 motion sensor](#t100-motion-sensor)
- [T110 contact sensor](#t110-contact-sensor)
- [T300 water leak sensor](#t300-water-leak-sensor)
- [T310 and T315 temperature and humidity sensors](#t310-and-t315-temperature-and-humidity-sensors)
- [S200B button and S200D remote dimmer](#s200b-button-and-s200d-remote-dimmer)
- [S210 and S220 battery light switches](#s210-and-s220-battery-light-switches)
- [KE100 thermostatic radiator valve](#ke100-thermostatic-radiator-valve)
- [KE110 thermostatic radiator valve](#ke110-thermostatic-radiator-valve)
- [Children of the KH100](#children-of-the-kh100)
- [Other categories](#other-categories)
- [What the integration does today](#what-the-integration-does-today)
- [Summary of the entities](#summary-of-the-entities)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Categories and models

| Model | Product | `category` | Family (`type`) | Power | Firmware seen | Status |
|---|---|---|---|---|---|---|
| T100 | Motion sensor | `subg.trigger.motion-sensor` | `SMART.TAPOSENSOR` | battery | 1.12.0 | Supported |
| T110 | Contact sensor (door, window) | `subg.trigger.contact-sensor` | `SMART.TAPOSENSOR` | battery | 1.8.0, 1.9.0 | Supported |
| T300 | Water leak sensor with its own buzzer | `subg.trigger.water-leak-sensor` | `SMART.TAPOSENSOR` | battery | 1.7.0 | Supported |
| T310 | Temperature and humidity sensor | `subg.trigger.temp-hmdt-sensor` | `SMART.TAPOSENSOR` | battery | 1.5.0 | Supported |
| T315 | Temperature and humidity sensor with an e-ink display | `subg.trigger.temp-hmdt-sensor` | `SMART.TAPOSENSOR` | battery | 1.7.0, 1.8.0 | Supported |
| S200B | Button with a rotary dial | `subg.trigger.button` | `SMART.TAPOSENSOR` | battery | 1.11.0, 1.12.0, 1.13.0 | Supported |
| S200D | Remote dimmer (button and rotary dial) | `subg.trigger.button` | `SMART.TAPOSENSOR` | battery | 1.11.0, 1.12.0 | Supported |
| S210 | Battery light switch, one gang | `subg.plugswitch.switch` | `SMART.TAPOSWITCH` | battery | 1.9.0 | Supported |
| S220 | Battery light switch, two gangs | `subg.plugswitch.switch` | `SMART.TAPOSWITCH` | battery | 1.9.0 | Supported |
| KE100 | Thermostatic radiator valve (Kasa) | `subg.trv` | `SMART.KASAENERGY` | battery | 2.4.0, 2.6.0, 2.8.0, 2.10.0, 2.15.0 | Supported |
| KE110 | Thermostatic radiator valve with humidity sensor (Kasa) | `subg.trv` | `SMART.KASAENERGY` | battery | 1.4.0 | Supported |

- The `category` tells the type; the `model` tells the variant within it.
  A client should key its behaviour on the category and on the components
  of the child, and use the model only for display and for the few
  differences listed per type.
- `SMART.KASAENERGY` (valves) names the Kasa brand even when the valve is
  paired with a Tapo H100. The KE100 was removed from the Tapo app and is
  managed in the Kasa app.
- Every child of these categories speaks the method names of the smart
  dialect (`get_device_info`, `set_device_info`, `get_trigger_logs`...),
  through `control_child` on an H100 or KH100 and through `controlChild` on
  an H200 or H500 (see [hubs.md](hubs.md#addressing-a-child)).
- Region codes seen in `specs`: `EU`, `US`, `UK`.

## List entry and get_device_info

The hub's `get_child_device_list` gives one entry per child; the child's own
`get_device_info`, relayed through the hub, gives almost the same object.
The list entry is the one to poll: one request returns every child.

Differences between the two (for sensors and buttons the two objects
were identical; the differences concern the valves):

| Member | In the hub list | In the child's `get_device_info` |
|---|---|---|
| `status_follow_edge` | yes | sensors and buttons: yes; valves: no |
| `lastOnboardingTimestamp` | sensors and buttons: yes; valves: no | yes |
| `next_schedule_time` (KE100 2.15.0, KE110) | no | yes |
| `current_humidity` `0` (KE100 2.15.0 on a KH100 1.7.5) | yes, although the KE100 has no humidity sensor | no |
| `boost` (KE110) | yes | no |
| `boost_temp`, `boost_time`, `boost_remain_time`, `default_boost_temp`, `default_boost_time`, `hold_on_time`, `default_hold_on_time`, `hold_on_remain_time`, `humidity_offset` (KE110) | no | yes |
| `battery_percentage` (KE100 on a KH100 1.5.6) | absent | yes |

The S210 and S220 have only been seen through their own answer; whether
their list entry differs is Unconfirmed.

Members common to every child:

| Member | JSON type | Unit or encoding | Values seen | Meaning |
|---|---|---|---|---|
| `device_id` | string | 40 hexadecimal characters | `0123456789ABCDEF0123456789ABCDEF0123456A` | Identity of the child and address of the relay. Stable while the child stays paired. |
| `parent_device_id` | string | 40 hexadecimal characters | | `device_id` of the hub. |
| `category` | string | | see [Categories and models](#categories-and-models) | Type. |
| `type` | string | | `SMART.TAPOSENSOR`, `SMART.TAPOSWITCH`, `SMART.KASAENERGY` | Family. |
| `model` | string | | `T100`, `T110`, `T300`, `T310`, `T315`, `S200B`, `S200D`, `S210`, `S220`, `KE100`, `KE110` | Model without region. |
| `specs` | string | | `EU`, `US`, `UK` | Sales region. |
| `nickname` | string | Base64 of the UTF-8 name given in the app | | Device name. |
| `avatar` | string | icon of the app | `sensor`, `sensor_t110`, `sensor_t300`, `sensor_t310`, `sensor_t315`, `outdoor`, `button`, `switch`, `switch_s210`, `kasa_trv`, empty | Icon chosen in the app. |
| `fw_ver` | string | `x.y.z Build yymmdd Rel.hhmmss` | `1.9.0 Build 230704 Rel.154531`; also the bare `1.5.0` on a T310 | Firmware. Parse the leading `x.y.z`. |
| `hw_ver` | string | | `1.0` | Hardware revision. |
| `hw_id`, `oem_id` | string | 32 hexadecimal characters | | Build identifiers; sensitive. |
| `mac` | string | 12 hexadecimal characters, no separator | `00005E005302` | Radio address of the child. |
| `region` | string | IANA zone, or a 4 letter text on some children | `Europe/Paris` | The hub's zone. |
| `status` | string | | `online`, `offline` | Reachability as the hub sees it (see [Availability](#availability)). |
| `rssi` | integer | dBm | −7 to −81 | Signal of the child as the hub receives it. |
| `signal_level` | integer | bars | 1 to 3 (0 possible) | |
| `jamming_rssi` | integer | dBm | −103 to −123 | Noise floor of the radio channel. |
| `jamming_signal_level` | integer | bars | 1, 2 | Noise level. |
| `bind_count` | integer | | 1 to 7 | Number of bindings of the child (pairings and links); meaning beyond that Unconfirmed. |
| `lastOnboardingTimestamp` | integer | epoch seconds | | Time of pairing. Unconfirmed: also spelled `last_onboarding_timestamp` on some firmware. |
| `status_follow_edge` | boolean | | `false` | Meaning Unconfirmed. |
| `report_interval` | integer | seconds | 8, 16, 60 | Sensors and buttons only: period of the periodic reports to the hub. |
| `at_low_battery` | boolean | | `false` | Low battery (all but S210 and S220). |
| `battery_percentage` | integer | percent | 0 to 100 | Only T300, T315, KE100, KE110, S210, S220. |
| `is_low` | boolean | | `false` | Low battery of the S210 and S220. |

Children never answer the time: use the hub's `region` and `time_diff` for
anything time related. Every child timestamp (`trigger_timestamp`, trigger
log `timestamp`, records `local_time`, `lastOnboardingTimestamp`) is in
epoch seconds (UTC).

## Common components

`component_nego` relayed to a child, or the child's entry in the hub's
`get_child_device_component_list`, gives its components as
`{"id", "ver_code"}` entries.

| Component | Version | Children | What it gives |
|---|---|---|---|
| `device` | 2 | all | `get_device_info`, `set_device_info` |
| `quick_setup` | 3 | all | Pairing |
| `time` | 1 | all | Listed, but `get_device_time` answers −1001 |
| `device_local_time` | 1 | all | No read of its own |
| `account`, `synchronize`, `iot_cloud` | 1 | all | Cloud binding |
| `cloud_connect` | 1 | all | `get_connect_cloud_state` |
| `firmware` | 1 | all | `get_latest_fw`, `get_fw_download_state`, `fw_download`; version 1, without the automatic update reads (`get_auto_update_info` answers −1001) |
| `battery_detect` | 1 | all | Battery members of the entry |
| `trigger_log` | 1 | all but KE100 and KE110 | `get_trigger_logs` |
| `localSmart` | 1 | all but KE100 and KE110 | The child can trigger or take part in local rules of the hub |

Components specific to a type are listed in its section. A child may list
components without any read; a read must be sent only when its component is
listed, and a refused read backed off (see
[hubs.md](hubs.md#refresh-strategy)).

## Common methods

All relayed with `control_child` (H100, KH100) or `controlChild` (H200,
H500).

| Method | Params | Answer | Notes |
|---|---|---|---|
| `get_device_info` | none | the entry members | Same object as the hub list entry; polling the list is cheaper. |
| `component_nego` | none | `component_list` | Same content as the hub's component list for this child. |
| `get_connect_cloud_state` | none | `status` (integer): 0 connected, 1 not connected (Unconfirmed: 2 while connecting and 3 while disconnecting, as other devices of the dialect report). The integration shows 0 as connected | Cloud reachability of the child. Read hourly at most. |
| `get_latest_fw`, `get_fw_download_state`, `fw_download` | none | see [Firmware](#firmware) | |
| `get_trigger_logs` | `{"start_id", "page_size"}` | see [hubs.md](hubs.md#trigger-logs-and-event-history) | Children with `trigger_log`. |
| `get_temp_humidity_records` | none | see [History records](#history-records) | Answered by T310, T315 and KE110 with data; T100, T110, T300 and S200D answer it with only "no reading" values. |
| `set_device_info` | members to change | `{}` | Every setting stored in the entry (valve set point, switch state...). `{"nickname": "<Base64 name>"}` renames the child. |
| `device_reboot` | `{"delay": 1}` | | Unconfirmed on a sleeping child; a restart of a sensor through the hub has not been observed. |
| `get_device_time`, `get_auto_update_info`, `qs_component_nego` | | −1001 | Never send them to a child. |
| `get_device_usage` | | −1001, except on S210 and S220 | |

## Availability

- A child is available when the hub's last **complete** list contains it
  and its `status` is not `offline`. Smart children have no `online` member
  (that member belongs to the cameras of a camera hub).
- `status` changes slowly. Unconfirmed: a sensor whose battery was removed
  stays `online` for hours (an H100 kept a T100 without its battery
  `online` for at least 13 hours, answering reads from its stored copy);
  how soon a hub marks a child `offline` is not measured. A child marked
  `offline` keeps its last values in the list; they must not be shown as
  current.
- Unconfirmed: a write to an offline child is answered only after a long
  delay. Refuse it locally, without sending it.
- Statuses other than `online` and `offline` are not known; treat any other
  value as available and log it once.

As built: a boolean `online` member wins when present; otherwise the child
is out of reach when `status` is `offline`, and any other `status` counts
as within reach, logged once. The change is logged at info level ("… is out
of reach of …", "… is within reach of … again"). While out of reach, or
while its hub fails, every entity of the child is unavailable and its
writes are refused with the error `child_offline` without being sent. A
child missing from a complete list is out of reach at once and is removed
after 3 complete lists without it (see [hubs.md](hubs.md#paging)).

An entry of the list is read on its own (`_child_id`, `_usable` and
`_relist` in `custom_components/tapo_kasa/client/device.py`). An entry
whose `device_id` is not a text of 1 to 64 hexadecimal digits is left out
of the list and logged once at warning level, without the identifier
("Device listed by a hub left out, its identifier is malformed"). An entry
in which a member that tells what the child is or whether it is within
reach holds a value of another type is malformed: `type`, `model`,
`nickname`, `fw_ver`, `hw_ver`, `mac`, `category` and `status` must be
texts (the whole list of these members, those of the cameras included, is
in [camera-hubs.md](camera-hubs.md#malformed-entries)); a `null` value
counts as a missing member. It is skipped for that list and logged once
at warning level with the name of the member, never its value ("Entry of a
paired device skipped, its member <member> is malformed"): the child keeps
the readings, name, firmware and reach of its last well-formed entry and
is not counted missing, since the list holds it. After 3 lists in a row
that gave it a malformed entry (`CHILD_REMOVAL_LISTS`), the child is out
of reach and its entities are unavailable, rather than show stale
readings, until the hub lists it with a well-formed entry again. A
device listed for the first time with a malformed entry is not added. The
diagnostics of the hub list such entries under `skipped`, by category and
model only. Unconfirmed: that a hub ever sends one of these members with a
value of another type than the table of
[List entry and get_device_info](#list-entry-and-get_device_info) gives.

## Battery and signal

| Model | `at_low_battery` | `is_low` | `battery_percentage` |
|---|---|---|---|
| T100 | yes | no | no |
| T110 | yes | no | no |
| T300 | yes | no | yes |
| T310 | yes | no | no |
| T315 | yes | no | yes |
| S200B, S200D | yes | no | no |
| S210, S220 | no (some firmware may send it; read both) | yes | yes |
| KE100, KE110 | yes | no | yes (sometimes absent from the KH100 1.5.6 list) |

- A battery level entity must exist only for the members the child reports.
- The valves also report `low_battery` inside `trv_states`.
- The S200B and S200D log a `lowBattery` event in their trigger log.
- Unconfirmed: reading a child through the hub costs no battery, the hub
  answering from what the child last reported.
- `rssi` and `signal_level` describe the radio link between child and hub;
  `jamming_rssi` and `jamming_signal_level` the noise on the channel. They
  help to explain an `offline` child or late reports.

## Firmware

| Method | Answer members |
|---|---|
| `get_latest_fw` | `fw_ver` (string), `need_to_upgrade` (boolean), `type` (integer: 0 nothing new, 1 or 2 an update exists), `release_date` (string `YYYY-MM-DD` or empty), `release_note` (string), `fw_size` (integer; **absent when an update is offered**), `hw_id`, `oem_id` (strings, often empty) |
| `get_fw_download_state` | `status` (integer: 0 idle or done, 1 or 2 downloading, 3 downloaded and installing next, 4 awaiting transfer from the hub, −1001 to −1004 and other negative values failed; the full table is in [hubs.md](hubs.md#firmware-of-the-hub-and-of-its-children)), `download_progress` (integer, percent), `reboot_time` (5), `upgrade_time` (5), `cloud_cache_seconds` (1); **no `auto_upgrade`**; `reboot_time` and `upgrade_time` may be absent |
| `fw_download` | starts the update; no params |

- The hub downloads a child's image first and sends it when the child is
  next reachable: a sleeping child, or one with a flat battery, stays at
  status 4 until then, and −1004 means its battery is too low to update.
- The hub may still report status 3 while the child already runs the new
  firmware; the update is done when the child's `fw_ver` shows the offered
  version, which is what the integration checks.

- `get_latest_fw` asks the vendor cloud through the hub. Read it every few
  hours, never in the fast refresh, and treat every member as optional.
  Unconfirmed: that it may take about 10 seconds. A T110 1.9.0 answers
  it; one whose `get_connect_cloud_state` was 1 (no cloud) gave no answer.
- −1401 means no update information (cloud unreachable).
- Children answer `get_auto_update_info` with −1001. Unconfirmed: that
  they have no automatic updates, that the hub updates them only when
  asked, and that the Tapo app updates the hub first when both have an
  update. The integration does not read `get_auto_update_info` from a
  child.

As built, every child that lists `firmware` gets the firmware entity of
[hubs.md](hubs.md#firmware-of-the-hub-and-of-its-children): offer read daily,
download state hourly, installation with `fw_download` relayed to the child.
- Firmware differences that matter are listed in each type's section
  (KE100 0.5 °C steps from 2.15.0, new valve states; Unconfirmed: T110
  `open` versus `is_open`).

## History records

| Method | Children | Answer | Encoding |
|---|---|---|---|
| `get_temp_humidity_records` | T310, T315, KE110 (data); T100, T110, T300, S200D (only −1000) | `local_time` (integer, epoch seconds), `past24h_temp`, `past24h_temp_exception`, `past24h_humidity`, `past24h_humidity_exception` (lists of 96 integers), `temp_unit` (string); KE110 adds `target_temp` (96 integers), `deviceState` (96 lists of state names) and `heating_time` (integer) | 96 slots of 15 minutes covering the last 24 hours, **oldest first**, the last slot covering the quarter hour that contains `local_time`. Temperatures in **tenths** of `temp_unit` (217 = 21.7), humidity in percent, `−1000` = no reading. |
| `get_temperature_records` | KE100 (component `temp_record`) | `temp_data` (96 integers) | Same slots, tenths, `−1000` = no reading. |

Only the last 24 hours are kept. These reads are for history graphs or
diagnostics; no live value needs them, so read them on demand only (or every
15 minutes at most).

## Trigger log events

How to read the log without losing or repeating events is described in
[hubs.md](hubs.md#trigger-logs-and-event-history). The events per type:

| Child | `event` | `params` | Meaning |
|---|---|---|---|
| T100 | `motion` | none | Motion detected. |
| T110 | `open` | none | Contact opened. |
| T110 | `close` | none | Contact closed. |
| T110 | `keepOpen` | none | Still open one minute after opening. |
| T300 | `waterLeak` | none | Water detected. |
| T300 | `waterDry` | none | The probe dried. |
| T310, T315 | `tooDry` | none seen | Humidity below the comfort range. |
| T310, T315 | `tooHumid`, `tooHot`, `tooCold` | Unconfirmed | Likely names for the other comfort alerts. |
| S200B, S200D | `singleClick` | none | Short press (Unconfirmed: also a long press, on release). |
| S200B, S200D | `doubleClick` | none | Double press, logged only when the double-click setting is on. |
| S200B, S200D | `rotation` | `rotate_deg` (integer, degrees, a multiple of 30, positive clockwise, negative anticlockwise) | Dial turned; a turn gives one or more entries, several of them within the same second. |
| S200B, S200D | `lowBattery` | none | Battery low. |
| S210, S220 | `singleClick` | `on_off` (boolean, the new state) | The switch was pressed by hand. |

Every entry also has `id` (integer), `eventId` (string) and `timestamp`
(integer, epoch seconds). The KE100 and KE110 have no trigger log.

As built, the event entities of the integration turn these names into event
types (an unknown name, or a known name without the `params` its type needs,
fires nothing):

| Event entity (key) | Children | Log `event` → event type |
|---|---|---|
| `motion_event` | motion sensors | `motion` → `motion` |
| `contact_event` | contact sensors | `open` → `opened`, `close` → `closed`, `keepOpen` → `left_open` |
| `leak` | leak sensors | `waterLeak` → `leak_detected`, `waterDry` → `leak_cleared` |
| `comfort` | climate sensors | `tooDry` → `too_dry`, `tooWet` or `tooHumid` → `too_humid`, `tooHot` → `too_hot`, `tooCold` → `too_cold` |
| `button` | buttons (S200B, S200D) | `singleClick` → `single_press`, `doubleClick` → `double_press`, `rotation` with `rotate_deg` above 0 → `rotate_clockwise`, below 0 → `rotate_counterclockwise` |
| `press` | switches | `singleClick` with `on_off` true → `turned_on`, false → `turned_off` |

A rotation event carries the attribute `degrees`, the absolute angle; a
`rotation` entry without an angle, or of no angle, fires nothing. Every
button (`subg.trigger.button`) offers the four types, whatever its model.
Each entity needs the component `trigger_log`; how often and how safely the
logs are read is in
[hubs.md](hubs.md#reading-the-log-without-losing-or-repeating-events).
`lowBattery` fires no event: the low battery binary sensor shows it.

## Entities common to every child

As built, every sub-GHz child, whatever its category (an unknown `subg.`
category included, as an accessory), gets these entities when the member or
component they read is present:

| Key | Platform | Class, unit | Category | Enabled by default | Source |
|---|---|---|---|---|---|
| `battery_low` | binary sensor | battery | diagnostic | yes | `at_low_battery`, or `is_low` |
| `cloud_connection` | binary sensor | connectivity | diagnostic | yes | `get_connect_cloud_state.status` is 0, read hourly [`cloud_connect`] |
| `battery` | sensor | battery, % | diagnostic | yes | `battery_percentage` |
| `signal_level` | sensor | | diagnostic | yes | `signal_level` |
| `signal_strength` | sensor | signal strength, dBm | diagnostic | no | `rssi` |
| `jamming_signal_strength` | sensor | signal strength, dBm | diagnostic | no | `jamming_rssi` |
| `report_interval` | sensor | duration, s | diagnostic | no | `report_interval` (sensors and buttons) |
| `firmware` | update | firmware | config | yes | `get_latest_fw`, `get_fw_download_state` [`firmware`] |
| `restart` | button | restart | config | no | `device_reboot` relayed to the child (Unconfirmed: that a child restarts) |
| `unpair` | button | | config | no | `remove_child_device_list` sent to the hub (see [hubs.md](hubs.md#pairing-and-unpairing)) |

The device of a child is named from its decoded `nickname` (the model when
there is none) and carries its model, `hw_ver` and `fw_ver`; it is linked to
its hub and has no MAC connection. The battery level and low battery
entities exist only for the members the child reports.

## T100 motion sensor

**Status: Supported.**

- `category` `subg.trigger.motion-sensor`, family `SMART.TAPOSENSOR`,
  `avatar` `sensor`.
- Components: the common set (with `trigger_log` and `localSmart`) plus
  `sensitivity` 1.

### State

| Member | JSON type | Values | Meaning |
|---|---|---|---|
| `detected` | boolean | `false`, `true` | Motion seen recently. It turns true at a detection and back to false a while after the last motion (Unconfirmed: about one minute). |
| `report_interval` | integer | 16, 60 (seconds) | Period of the periodic reports. |
| `at_low_battery` | boolean | | Low battery. No percentage. |

### Settings

| Setting | Component | Read | Write |
|---|---|---|---|
| Detection sensitivity | `sensitivity` 1 | Unconfirmed (no read is known) | Unconfirmed |

### Events

`motion` in the trigger log, one entry per detection (a 5 entry page showed
`sum` 86 on a sensor in daily use). The log is the way to count detections
and to get their exact times; `detected` only gives a window.

### Quirks

- Unconfirmed: `detected` does not show each detection, several motions
  within a minute giving one long `true`.
- `get_temp_humidity_records` is answered with only −1000 values.

### Entities

Besides the [entities common to every child](#entities-common-to-every-child):

| Key | Platform | Class | Enabled by default | Source | Status |
|---|---|---|---|---|---|
| `motion` (named after the device) | binary sensor | motion | yes | `detected` | Implemented |
| `motion_event` | event, type `motion` | motion | no | trigger log `motion` | Implemented |
| Sensitivity | | | | Unconfirmed read and write | Not implemented |

## T110 contact sensor

**Status: Supported.**

- `category` `subg.trigger.contact-sensor`, family `SMART.TAPOSENSOR`,
  `avatar` `sensor_t110`, `outdoor` or empty.
- Components: the common set only.

### State

| Member | JSON type | Values | Meaning |
|---|---|---|---|
| `open` | boolean | `false`, `true` | Contact open (magnet away). Unconfirmed: older firmware named it `is_open`; read `open`, and `is_open` when `open` is absent. |
| `report_interval` | integer | 16 (seconds) | |
| `at_low_battery` | boolean | | Low battery. No percentage. |

### Events

`open`, `close` and `keepOpen` (still open one minute after opening) in
the trigger log. A door opened and closed between two reads of the list
leaves no trace in `open`: the log is the only way to see it.

### Quirks

- Unconfirmed: older firmware names the member `is_open`; parse each child
  on its own and accept both names.
- A T110 1.8.0 with a pending update reported `get_fw_download_state`
  `status` 4 and `download_progress` 30.
- `get_temp_humidity_records` is answered with only −1000 values.

### Entities

Besides the [entities common to every child](#entities-common-to-every-child):

| Key | Platform | Class | Enabled by default | Source | Status |
|---|---|---|---|---|---|
| `contact` (named after the device) | binary sensor | door | yes | `open`, else `is_open` | Implemented |
| `contact_event` | event, types `opened`, `closed`, `left_open` | | no | trigger log | Implemented |

## T300 water leak sensor

**Status: Supported.**

- `category` `subg.trigger.water-leak-sensor`, family `SMART.TAPOSENSOR`,
  `avatar` `sensor_t300`.
- Components: the common set plus `sensor_alarm` 1 (the built-in buzzer).

### State

| Member | JSON type | Values | Meaning |
|---|---|---|---|
| `water_leak_status` | string | `normal`, `water_leak`, `water_dry` | `water_leak` = wet. `normal` = dry. `water_dry` = dry again after a leak. |
| `in_alarm` | boolean | | The buzzer of the sensor sounds; it is **not** the leak state. Unconfirmed: it stays false during a leak when the alarm of the sensor is muted. |
| `trigger_timestamp` | integer | epoch seconds | Time of the last change of `water_leak_status`. |
| `battery_percentage` | integer | percent | |
| `at_low_battery` | boolean | | |
| `report_interval` | integer | 16 (seconds) | |

The leak state is `water_leak_status == "water_leak"`; any other value
(including unknown ones) is dry. Taking "anything but `normal`" as wet would
keep the sensor wet forever after the first leak.

### Settings and actions

| Setting | Component | Methods |
|---|---|---|
| Buzzer on a leak, its volume, playing and stopping it | `sensor_alarm` 1 | Unconfirmed: the sensor is said to take `play_alarm` and `stop_alarm` like a hub and to have an alert volume setting; no read or write of this component has been captured. |

### Events

`waterLeak` and `waterDry` in the trigger log. A page of 5 showed
`start_id` 114 with `sum` 14: `sum` counts the entries the hub keeps for
the sensor, which can be far below its newest `id`, and old entries are
pruned (see [hubs.md](hubs.md#cost-and-limits)).

### Entities

Besides the [entities common to every child](#entities-common-to-every-child)
(with the battery level):

| Key | Platform | Class | Enabled by default | Source | Status |
|---|---|---|---|---|---|
| `moisture` (named after the device) | binary sensor | moisture | yes | `water_leak_status` is `water_leak` (`normal` and `water_dry` are off) | Implemented |
| `leak_alarm` | binary sensor | | no | `in_alarm` | Implemented |
| `leak_status` | sensor, enum `normal`, `water_leak`, `water_dry` | enum | no | `water_leak_status` (unknown values show as unknown) | Implemented |
| `last_leak` | sensor | timestamp | yes | `trigger_timestamp` | Implemented |
| `leak` | event, types `leak_detected`, `leak_cleared` | | no | trigger log | Implemented |
| Buzzer of the sensor | | | | `sensor_alarm`, Unconfirmed | Not implemented |

## T310 and T315 temperature and humidity sensors

**Status: Supported.**

- `category` `subg.trigger.temp-hmdt-sensor`, family `SMART.TAPOSENSOR`,
  `avatar` `sensor_t310`, `sensor_t315` or empty.
- Components: the common set plus `temperature` 1, `humidity` 1,
  `temp_humidity_record` 1, `comfort_temperature` 1, `comfort_humidity` 1
  and `report_mode` 1. The T310 and T315 have the same components; the T315
  adds `battery_percentage` to its entry and has an e-ink display.

### State

| Member | JSON type | Unit | Values seen | Meaning |
|---|---|---|---|---|
| `current_temp` | number | `temp_unit`, one decimal | 19.3 to 21.5 | Temperature. |
| `temp_unit` | string | | `celsius`, `fahrenheit` | Unit of every temperature of the sensor, display included. A user setting stored on the device: US models also reported `celsius`. |
| `current_temp_exception` | number | `temp_unit`, one decimal | −8.1 to 0.1; 0 inside the comfort range | Signed distance outside the comfort temperature range: negative below the minimum, positive above the maximum, 0 inside. |
| `current_humidity` | integer | percent | 51 to 61 | Relative humidity. |
| `current_humidity_exception` | integer | percent | −34 to 3; 1 at 61 % with a maximum of 60 % | Signed distance outside the comfort humidity range (Unconfirmed: negative below the minimum). |
| `report_interval` | integer | seconds | 8, 16 | |
| `battery_percentage` | integer | percent | | T315 only. |
| `at_low_battery` | boolean | | | |

Unit of `current_temp_exception`: degrees of `temp_unit` with one decimal
(−8.1 at 11.9 °C, −0.9 at 19.1 °C, 0.1 at 20.1 °C). The history records
give the same deviation per slot in tenths, with the same sign
(`past24h_temp_exception`: −2 at 15.8 °C with a minimum of 16 °C, +4 at
25.4 °C with a maximum of 25 °C; 0 to 33 and −4 to 0 seen).

### Settings

| Setting | Read | Write | Notes |
|---|---|---|---|
| Temperature unit | `temp_unit` in the entry | `set_temperature_unit` `{"temp_unit": "celsius"}` or `"fahrenheit"` | Works on the T315 (and changes its display). |
| Comfort temperature range | Unconfirmed (`get_comfort_temp_config` is the expected name; never answered in a capture) | Unconfirmed | Components `comfort_temperature`. |
| Comfort humidity range | Unconfirmed (`get_comfort_humidity_config` expected) | Unconfirmed | Component `comfort_humidity`. |
| Report mode | Unconfirmed | Unconfirmed | Component `report_mode`; `report_interval` is the only visible effect. |

T315 display: the only display setting known is the unit. No brightness,
refresh or screen method is known; Unconfirmed whether any exists.

### History

`get_temp_humidity_records` (see [History records](#history-records)): 96
slots of 15 minutes, temperatures in tenths, −1000 for no reading. A T310
returned values from −1000 to 254 for temperature and up to 82 for humidity.

### Events

`tooDry` was seen in the log of a T315; `tooHumid`, `tooHot` and `tooCold`
are likely (Unconfirmed). A T310 in daily use had an empty log (`sum` 0).
Unconfirmed: whether the comfort alerts have to be switched on in the app
for the log to hold them; the log of a sensor with alerts on and off would
settle it.

### Entities

Besides the [entities common to every child](#entities-common-to-every-child)
(with the battery level on the T315):

| Key | Platform | Class, unit | Enabled by default | Source | Status |
|---|---|---|---|---|---|
| `temperature` (named after its class) | sensor, measurement, precision 0.1 | temperature, unit from `temp_unit` | yes | `current_temp` [`temperature`]; unavailable while `temp_unit` is unknown | Implemented |
| `humidity` (named after its class) | sensor, measurement | humidity, % | yes | `current_humidity`, 0 to 100 [`humidity`] | Implemented |
| `temperature_warning` | binary sensor | | no | `current_temp_exception` is not 0 [`comfort_temperature`] | Implemented |
| `humidity_warning` | binary sensor | | no | `current_humidity_exception` is not 0 [`comfort_humidity`] | Implemented |
| `temperature_comfort` | sensor, enum `too_cold`, `comfortable`, `too_hot` | enum | no | sign of `current_temp_exception` | Implemented |
| `humidity_comfort` | sensor, enum `too_dry`, `comfortable`, `too_humid` | enum | no | sign of `current_humidity_exception` | Implemented |
| `temperature_comfort_deviation` | sensor, diagnostic | temperature delta, unit from `temp_unit` | no | `current_temp_exception`, as it comes | Implemented |
| `comfort` | event, types `too_dry`, `too_humid`, `too_hot`, `too_cold` | | no | trigger log | Implemented |
| `temperature_unit` | select `celsius`, `fahrenheit`, config | | yes | `temp_unit`; `set_temperature_unit` `{"temp_unit"}` | Implemented |
| Comfort ranges, report mode, T315 display | | | | Unconfirmed reads and writes | Not implemented |

The comfort sensors are disabled by default. A unit change the sensor
refuses raises the error `unsupported_setting`; the select stays
available. Unconfirmed: whether
`set_temperature_unit` works through an H200 or H500.

## S200B button and S200D remote dimmer

**Status: Supported.**

- `category` `subg.trigger.button`, family `SMART.TAPOSENSOR`, `avatar`
  `button`. Both have a rotary dial; the S200D is the remote dimmer.
- Components: the common set plus `double_click` 1. An S200B paired with an
  H200 also listed `child_migrate`.

### State

There is **no state member for presses or turns**: the entry only carries
identity, `at_low_battery`, `report_interval` (16) and signal members.
Everything the user does with the button is in the trigger log.

### Settings

| Setting | Read | Write |
|---|---|---|
| Double click as its own event | `get_double_click_info` → `{"enable": false}` | Unconfirmed: `set_double_click_info` `{"enable": true}` is the expected name. |

With double click off, two quick presses are logged as two `singleClick`
entries; with it on, as one `doubleClick`. Unconfirmed: a long press is a
`singleClick` on release.

### Events

| `event` | `params` | Models |
|---|---|---|
| `singleClick` | none | S200B, S200D |
| `doubleClick` | none | S200B, S200D, setting on |
| `rotation` | `rotate_deg`: integer, degrees, a multiple of 30, positive clockwise, negative anticlockwise | S200B, S200D |
| `lowBattery` | none | S200B, S200D |

- A turn of the dial gives one or more `rotation` entries; their
  `rotate_deg` sum is the turn. Unconfirmed: on some hubs the entries of a
  turn only become readable when the turn ends, as a burst.
- Button events are only as fast as the trigger log is read; the
  integration reads it every 1 to 5 seconds.
- On an H200 (firmware 1.6.1) an S200B (1.13.0) logged nothing (`sum` 0,
  whatever the presses) and answered −1001 to `get_double_click_info`, so
  that on that combination there are no local button events.
- Timestamps have a one second resolution: never rebuild a double click
  from two single clicks.

### Entities

Besides the [entities common to every child](#entities-common-to-every-child):

| Key | Platform | Class | Enabled by default | Source | Status |
|---|---|---|---|---|---|
| `button` (named after the device) | event, types `single_press`, `double_press`, `rotate_clockwise` and `rotate_counterclockwise`, a turn with the attribute `degrees`, on both models | button | yes | trigger log | Implemented |
| `double_press` | binary sensor, diagnostic | | no | `get_double_click_info.enable`, read hourly [`double_click`] | Implemented |
| Double click setting | switch | | | setter Unconfirmed | Not implemented |

## S210 and S220 battery light switches

**Status: Supported.**

- `category` `subg.plugswitch.switch`, family `SMART.TAPOSWITCH`, `avatar`
  `switch_s210` or `switch`. Battery powered wall switches whose relay
  switches the light circuit; the S210 has one gang, the S220 two.
- Components: `device` 2, `quick_setup` 3, `trigger_log` 1, `time` 1,
  `device_local_time` 1, `schedule` 2, `countdown` 2, `antitheft` 1,
  `account` 1, `synchronize` 1, `sunrise_sunset` 1, `cloud_connect` 1,
  `iot_cloud` 1, `delay_action` 1, `battery_detect` 1, `firmware` 1,
  `localSmart` 1.

### State

| Member | JSON type | Values | Meaning |
|---|---|---|---|
| `device_on` | boolean | | Relay on. |
| `slot_number` | integer | 1 (S210), 2 (S220) | Number of gangs. |
| `position` | integer | 1 | Gang this entry stands for. |
| `led_off` | integer | 0 | LED setting of the switch; values other than 0 Unconfirmed. |
| `is_low` | boolean | | Low battery. |
| `battery_percentage` | integer | percent | |
| `has_set_location_info` | boolean | | Location set in the app. |
| `latitude`, `longitude` | integer | degrees × 10 000 | Location; sensitive. |
| `original_device_id` | string | 40 hexadecimal characters | Identity linked to the gang; sensitive. Meaning Unconfirmed. |

The S220 showed `slot_number` 2 with `position` 1 in its single entry.
Unconfirmed: whether the hub lists one entry per gang (`position` 1 and 2,
each with its own `device_id`) or one entry for both; an H100 showed two
devices for one S220, one per gang, and a hub list with an S220 would
settle it. A client must handle both: one switch per entry, keyed
on `device_id` and `position`.

### Writes and other reads

| Method | Params | Answer or effect |
|---|---|---|
| `set_device_info` | `{"device_on": true}` or `false` | Switches the relay. |
| `set_led_off` | `{"led_off": 0}` or `1` | LED setting of the switch. Unconfirmed: the method is the one of the smart-dialect chimes and is not known from an S210 or S220; a write followed by a read of `led_off` would confirm it. |
| `set_device_info` | `{"led_off": 0}` or `1` | The same setting written as the other settings of the switch. Unconfirmed: that the switch takes it. |
| `get_device_usage` | none | `time_usage` with `today`, `past7`, `past30` (integers, minutes on). |
| `get_schedule_rules` | none, then `{"start_index": n}` | `enable`, `rule_list`, `schedule_rule_max_count` (32), `start_index`, `sum`. |
| `get_countdown_rules` | none | `enable`, `rule_list`, `countdown_rule_max_count` (1). |
| `get_antitheft_rules` | none | `enable`, `rule_list`, `antitheft_rule_max_count` (1). |
| `get_next_event` | none | `{}` when nothing is scheduled. |

The shapes of schedule, countdown and anti-theft rules are those of the
smart plugs (see [plugs-and-switches.md](plugs-and-switches.md)).

### Events

`singleClick` with `params.on_off` (the new relay state) when the switch is
pressed by hand. It tells a manual press from a change made by the app, a
rule or a client.

### Entities

Besides the [entities common to every child](#entities-common-to-every-child)
(with the battery level, without the report interval):

| Key | Platform | Class, unit | Enabled by default | Source | Status |
|---|---|---|---|---|---|
| `switch` (named after the device) | switch | switch | yes | `device_on`; `set_device_info` `{"device_on"}` | Implemented |
| `led` | switch, config | | no: neither write is known to work | `led_off` is 0; `set_led_off` `{"led_off": 0 or 1}`, and once the switch refused it as unknown or for its values (`TapoKasaMethodError`, `TapoKasaInvalidParamsError`), `set_device_info` `{"led_off": 0 or 1}` at once and for every later write of the running entry, logged at debug level ("%s refused %s, its fallback is sent from now on: %s"); a failure the fallback reports is checked against the `led_off` read back (Unconfirmed methods) | Implemented |
| `press` | event, types `turned_on`, `turned_off` | | no | trigger log `singleClick` with `on_off` | Implemented |
| `usage_today` | sensor, total increasing, 0 to 1440 | duration, min | no | `get_device_usage.time_usage.today`, read every 10 minutes | Implemented |
| `usage_past_7_days`, `usage_past_30_days` | sensor | duration, min | no | `past7`, `past30` | Implemented |
| Schedules, countdown, anti-theft | | | | rule reads | Not implemented |

One switch is created per list entry, keyed on its `device_id`.

## KE100 thermostatic radiator valve

**Status: Supported.**

- `category` `subg.trv`, family `SMART.KASAENERGY`, `avatar` `kasa_trv` or
  empty. Managed in the Kasa app; pairs with a KH100 or an H100.
- No `trigger_log` and no `localSmart`: a valve has no event log.

### Components

| Component | 2.4.0 to 2.8.0 | 2.15.0 | What it covers |
|---|---|---|---|
| `device` 2, `quick_setup` 3, `time` 1, `device_local_time` 1, `account` 1, `synchronize` 1, `sunrise_sunset` 1, `cloud_connect` 1, `iot_cloud` 1, `firmware` 1, `battery_detect` 1 | yes | yes | Common set |
| `schedule` | 2 | 2 | Schedules |
| `countdown` | 2 | 2 | Countdown |
| `frost_protection` | 1 | 1 | Off mode with frost protection |
| `child_protection` | 1 | 1 | Child lock |
| `temperature` | 1 | 1 | Measured temperature |
| `temp_control` | 1 | 2 | Set point (0.5 °C steps from 2.15.0) |
| `remove_scale` | 1 | 1 | Descaling run of the valve; no read known |
| `progress_calibration` | 1 | 1 | Calibration run; shows as `progress_calibration` in `trv_states` |
| `early_start` | 1 | 1 | Heats early to reach the set point on time; no read known |
| `temp_record` | 1 | 1 | `get_temperature_records` |
| `screen_setting` | 1 | 1 | Display of the valve; no read known |
| `night_mode` | 1 | 1 | Display off at night; no read known |
| `smart_control_schedule` | 1 | 2 | `get_sc_schedule_info`, `get_sc_schedule_rules` |
| `temperature_correction` | 1 | 1 | `get_temperature_correction` (external sensor, offset) |
| `window_open_detect` | 2 | 4 | Open window detection; no read known |
| `shutdown_mode` | 1 | 2 | Summer mode; version 2 adds anti-blocking |
| `trv_multi_mode` | no | 1 | Valve control modes ("Standard", "Powerful", "Gentle" per the release note); no read known |

### State

| Member | JSON type | Unit | Values seen | Meaning |
|---|---|---|---|---|
| `current_temp` | number | `temp_unit`, one decimal | 19.2 to 23.9 | Temperature measured by the valve. |
| `target_temp` | number | `temp_unit` | 20.0, 21.0, 23.0 | Set point. Whole degrees before firmware 2.15.0; 0.5 °C steps from 2.15.0. |
| `min_control_temp` | integer | `temp_unit` | 5 | Lowest set point. |
| `max_control_temp` | integer | `temp_unit` | 30 | Highest set point. |
| `temp_offset` | integer | degrees | 0; −10 to 10 accepted | Calibration of the valve's own sensor. Unconfirmed: whether it changes the heat demand. |
| `temp_unit` | string | | `celsius` | The KE100 only works in Celsius. |
| `frost_protection_on` | boolean | | | **true = valve off**, keeping only frost protection; false = heating mode. |
| `child_protection` | boolean | | | Child lock of the valve buttons. |
| `trv_states` | list of strings | | `[]`, `["heating"]` | Active states (below); empty = idle. |
| `battery_percentage` | integer | percent | 100 | |
| `at_low_battery` | boolean | | | |
| `location` | string | | empty | Room name given in the app; sensitive. |
| `hidden` | boolean | | `false` | Hidden in the app (2.6.0 and later). |
| `next_schedule_time` | integer | | 0 | Next schedule change (child's own answer; 0 = none); unit Unconfirmed. |
| `current_humidity` | integer | | 0 | Present in the list of a KH100 1.7.5 for a KE100 2.15.0, which has no humidity sensor: ignore it unless the component `humidity` is listed. |

Values of `trv_states`:

| Value | Meaning |
|---|---|
| (empty list) | Idle: heating mode, set point reached. |
| `heating` | The valve is open to heat. |
| `low_battery` | Battery low (also in `at_low_battery`). |
| `shutdown` | Summer mode: the valve is parked (see below). |
| `hold_on` | KE110: holding a manual set point. Unconfirmed: that it appears once a set point below the room temperature is written. |
| `progress_calibration` | Calibration in progress. |
| `device_error` | Valve in error. Unconfirmed: that it means the valve is not mounted or not calibrated; it was seen on a valve not mounted on a radiator, while the Kasa app showed no error. |

Several values can be present together. New values appear with firmware: a
client must map the known ones, ignore and log unknown ones, and never make
the valve unavailable because of them.

The opening of the valve (percent) is not exposed by the local API;
`heating` in `trv_states` is the only substitute.

### Writes

All through `set_device_info`, relayed to the valve, with only the members
to change:

| Action | Params | Notes |
|---|---|---|
| Set point | `{"target_temp": 21.5}` | Between `min_control_temp` and `max_control_temp`. Sending `"frost_protection_on": false` in the same request also switches heating on; leave it out to change the set point alone. Unconfirmed: whether firmware 2.15.0 takes the half degree as a number in `target_temp` or needs `target_temp_float` in tenths (the form its schedules use). |
| Heating on, off | `{"frost_protection_on": false}`, `{"frost_protection_on": true}` | Off keeps frost protection. |
| Offset | `{"temp_offset": -2}` | Integer, −10 to 10. |
| Set point range | `{"min_control_temp": 5}`, `{"max_control_temp": 30}` | Whole degrees; `temp_unit` may travel with them and is not needed in Celsius. |
| Child lock | `{"child_protection": true}` | A valve also takes `set_child_protection` `{"enable": true}`; the integration tries `set_device_info` first and falls back on a refusal of the method or of its parameters. |

- `set_temperature_unit` is refused with −1001 on the KE100.
- Unconfirmed: writes in quick succession (a slider) may answer −1001 or
  fail to decrypt and still be applied; rapid writes to a KE100 2.15.0
  gave one −1001 and one decryption failure, the latter on a write that
  was applied. Debounce, read back, and report a failure only when the
  read-back disagrees, as the integration does.

### Summer mode

| Method | Params | Answer or effect |
|---|---|---|
| `get_shutdown_info` | none | `enable` (boolean), `mode` (string: `full_closed`, `full_open`); version 2 of `shutdown_mode` adds an anti-blocking run (day of week 0 to 6, minute of day 0 to 1439; Unconfirmed: as `anti_clogging_enable`, `anti_clogging_day` and `anti_clogging_min`) |
| `set_shutdown_info` (name Unconfirmed) | **both** `enable` and `mode`, with `anti_clogging_enable`, `anti_clogging_day` (0 to 6) and `anti_clogging_min` (0 to 1439) on version 2 | Unconfirmed: a write with only one of `enable` and `mode` is refused with −1008. |

While summer mode is on, `trv_states` holds `shutdown` instead of
`heating`. Unconfirmed: the anti-blocking run is read as
`anti_clogging_enable`, `anti_clogging_day` and `anti_clogging_min`; the
valve goes back to heating within seconds once summer mode is switched
off, and a set point write does not end it; whether `frost_protection_on`
changes with it.

### Schedules

| Method | Params | Answer |
|---|---|---|
| `get_sc_schedule_info` | none | `enable` (boolean), `mode` (string: `everyday`, `weekday_sat_sun`, `single_day`) |
| `set_sc_schedule_info` | `enable`, `mode` | Switches the schedule or its mode. |
| `get_sc_schedule_rules` | none, then `{"start_index": n, "schedule_mode": "<mode>"}` | `day_segment` (integer, 6), `schedule_list` (list of `{"id": "everyday:everyday", "rule_list": [...]}`), `schedule_mode`, `start_index`, `sum`. Each rule: `start_min`, `end_min` (integers, minutes of the day: 0 to 1439), `desired_states` (`target_temp` integer, `target_temp_float` integer in tenths, `temp_unit`, `frost_protection_on`). The mode must be repeated on each page. |
| `edit_sc_schedule_rule` | a schedule entry | Unconfirmed: only the rules of the active mode can be edited (−1001 otherwise). |

Example of a rule: `{"start_min": 420, "end_min": 479, "desired_states":
{"target_temp": 20, "target_temp_float": 200, "temp_unit": "celsius",
"frost_protection_on": false}}`.

### External temperature sensor

`get_temperature_correction` answers `offset` (integer),
`temp_sensor_device_id` (string, `device_id` of a T310 or T315 of the same
hub; sensitive), `use_other_temp_sensor` (boolean, the setting) and
`using_other_temp_sensor` (boolean, whether it is in use now).
`set_temperature_correction` selects the sensor and keeps the offset;
Unconfirmed: its exact params, not verified on a valve.

### History

`get_temperature_records` → `temp_data`, 96 slots of 15 minutes, tenths,
−1000 for no reading (see [History records](#history-records)).

### Entities

Besides the [entities common to every child](#entities-common-to-every-child)
(with the battery level when the valve reports it, without the report
interval):

| Key | Platform | Class, unit | Enabled by default | Source | Status |
|---|---|---|---|---|---|
| `thermostat` (named after the device) | climate | | yes | hub list entry; `set_device_info` [`temp_control`] | Implemented |
| `temperature` (named after its class) | sensor, measurement | temperature, unit from `temp_unit` | yes | `current_temp` [`temperature`] | Implemented |
| `temperature_offset` | number, box, −10 to 10, step 1, config | temperature delta | yes | `temp_offset`; `set_device_info` `{"temp_offset"}` | Implemented |
| `minimum_temperature`, `maximum_temperature` | number, box, step 1, config | temperature | no | `min_control_temp`, `max_control_temp`; `set_device_info` | Implemented |
| `child_lock` | switch, config | | yes | `child_protection`; `set_device_info` `{"child_protection"}`, then `set_child_protection` `{"enable"}` [`child_protection`] | Implemented |
| `valve_state` | sensor, enum `error`, `calibrating`, `summer_mode`, `hold`, `heating`, `idle` | enum | no | `trv_states`, the first of that order present, `idle` otherwise | Implemented |
| `valve_error` | binary sensor, diagnostic | problem | yes | `device_error` in `trv_states` | Implemented |
| `summer_mode` | binary sensor | | no | `shutdown` in `trv_states` [`shutdown_mode`] | Implemented |
| `external_sensor` | binary sensor, diagnostic | | no | `using_other_temp_sensor` of `get_temperature_correction`, read daily [`temperature_correction`] | Implemented |
| `next_schedule` | sensor | timestamp | no | `next_schedule_time` of the valve's own `get_device_info` (firmware 2.15.0), as on the [KE110](#ke110-thermostatic-radiator-valve) | Implemented |
| Summer mode setting, schedules, external sensor choice, open window detection, early start, descaling, display | | | | writes Unconfirmed or unknown | Not implemented |

The thermostat, as built:

- HVAC modes `heat` and `off`. The mode is `heat` only when
  `frost_protection_on` is literally `false`; `off` is frost protection, and
  so is summer mode.
- HVAC action `heating` while `heating` is in `trv_states` (even to protect
  from frost), `off` in the off mode, `idle` otherwise; a state unknown to
  the integration is logged once and never makes the thermostat
  unavailable.
- Current temperature with a precision of 0.1, and the current humidity
  when the valve lists `humidity`.
- Target step 0.5 when `temp_control` is version 2 or more, 1 before;
  target bounds from `min_control_temp` and `max_control_temp`, unit from
  `temp_unit`. A valve that does not report its unit or bounds makes the
  thermostat unavailable (it is not created until they are known).
- Setting the target sends `{"target_temp"}` alone, rounded to the step and
  brought within the bounds; with a mode in the same call, both travel in
  one `set_device_info`. Turning on sends `{"frost_protection_on": false}`
  and is refused with the error `summer_mode_active` while summer mode is
  on; turning off sends `true`.
- After a write the hub list is read again (at once for a first write, at
  the end of the cooldown for writes that follow closely). A write reported
  as failed is checked against the list read at once, and its failure is
  only raised when the valve does not show the values written.

The minimum and maximum numbers are bounded by each other, within 5 to 30
°C or 41 to 86 °F (Unconfirmed: these outer bounds). The child lock
fallback is remembered for as long as the entity lives (a valve takes both
methods). The writes are refused locally while the valve is out of
reach.

## KE110 thermostatic radiator valve

**Status: Supported.**

Everything of the [KE100](#ke100-thermostatic-radiator-valve) applies, with
these differences (firmware 1.4.0 seen).

### Components

Added: `humidity` 2, `temp_humidity_record` 1, `comfort_temperature` 1,
`comfort_humidity` 1, `report_mode` 1, `boost_mode` 2, `holdon_mode` 2.
At the version of the KE100 2.15.0: `temp_control` 2, `window_open_detect`
4, `shutdown_mode` 2, `smart_control_schedule` 2. Absent: `temp_record`,
`progress_calibration`, `trv_multi_mode`.

### Additional state

| Member | JSON type | Unit | Values seen | Meaning |
|---|---|---|---|---|
| `current_humidity` | integer | percent | 43 | Relative humidity. |
| `current_humidity_exception` | integer | percent | 0 | Distance outside the comfort humidity range (as on the T310). |
| `current_temp_exception` | number | see the T310 | 0 | Distance outside the comfort temperature range. |
| `humidity_offset` | integer | percent | 0 | Calibration of the humidity reading. |
| `temp_humidity_notification` | boolean | | `false` | Comfort notifications of the app. |
| `boost` | boolean | | | Boost running (hub list only). |
| `boost_temp`, `default_boost_temp` | integer | tenths of `temp_unit` | 300 | Boost set point (30.0 °C). Unit Unconfirmed. |
| `boost_time`, `default_boost_time` | integer | seconds | 1800 | Boost duration. |
| `boost_remain_time` | integer | epoch seconds | about 1.78 × 10⁹ | A time in the past while no boost runs. Unconfirmed: that it is the end of a running boost. |
| `hold_on` | boolean | | `false` | Manual set point held. |
| `hold_on_time`, `default_hold_on_time` | integer | | 0 | Hold duration; unit Unconfirmed. |
| `hold_on_remain_time` | integer | epoch seconds | about 1.78 × 10⁹ | A time in the past while no hold runs. Unconfirmed: that it is the end of a running hold. |
| `next_schedule_time` | integer | | 0 | |

The boost and hold-on settings and `humidity_offset` come only from the
valve's own `get_device_info`, not from the hub list; `boost` comes only
from the list. Unconfirmed: the writes that start
or stop a boost or a hold.

### History

`get_temp_humidity_records` instead of `get_temperature_records`, with
`target_temp` (96 integers, tenths), `deviceState` (96 lists of state names)
and `heating_time` (integer) in addition to the usual members.

### Entities

Those of the KE100, plus:

| Key | Platform | Class, unit | Enabled by default | Source | Status |
|---|---|---|---|---|---|
| `humidity` (named after its class) | sensor, measurement | humidity, % | yes | `current_humidity` [`humidity`]; also the current humidity of the thermostat | Implemented |
| `temperature_warning`, `humidity_warning`, `temperature_comfort`, `humidity_comfort`, `temperature_comfort_deviation` | as on the T310 | | no | as on the T310 | Implemented |
| `boost` | binary sensor | | no | `boost` of the hub list [`boost_mode`] | Implemented |
| `hold` | binary sensor | | no | `hold_on` [`holdon_mode`] | Implemented |
| `boost_end`, `hold_end`, `next_schedule` | sensor | timestamp | no | `boost_remain_time`, `hold_on_remain_time`, `next_schedule_time` of the valve's own `get_device_info`, read every 10 minutes, taken as epoch times; unknown once passed | Implemented |
| `humidity_offset` | sensor, diagnostic, −100 to 100 | % | no | `humidity_offset` of the valve's own `get_device_info` | Implemented |
| Boost and hold writes | | | | Unconfirmed | Not implemented |

The relayed `get_device_info` (`SMART_CHILD_INFO`) is read every 10 minutes
for a valve that lists `boost_mode`, `holdon_mode` or
`smart_control_schedule`. `boost_remain_time` and `hold_on_remain_time`
are epoch times, in the past while no boost or hold runs. Unconfirmed: that
they are the ends of a running boost or hold, and the meaning of
`next_schedule_time`; the three sensors are disabled by default for that
reason.

## Children of the KH100

The KH100 pairs the same categories as the H100 (`subg.trv`,
`subg.trigger`, `subg.plugswitch` in `get_support_child_device_category`)
and its children answer exactly as described above. It is sold with KE100
valves and used in practice with KE100, KE110, T310 and T315; a KH100 1.5.6
listed 10 children. Its firmware 1.7.5 lists the component
`support_presence_sensor`, but no presence sensor child has been seen
(see [Other categories](#other-categories)).

## Other categories

| Category or model | What is known | Status |
|---|---|---|
| `camera` or `ipcamera` (cameras and doorbells of an H200 or H500) | Camera dialect, see [camera-hubs.md](camera-hubs.md) | see that document |
| IR remotes of the H110 (`ir.remote`) | Listed in the child list of the H110 next to its sub-GHz children; see [ir-hubs.md](ir-hubs.md); left to the hub by the integration and listed under `skipped` in the diagnostics | Not supported |
| Presence sensors | KH100 1.7.5 lists `support_presence_sensor` 1; no presence child, category or member is known | Not supported; Unconfirmed |
| Smoke sensors | No smoke sensor pairing with these hubs has been seen; by the naming pattern a `subg.trigger.` category would be expected | Not supported; Unconfirmed |
| S110E | Not a child of a hub: a Wi-Fi switch module that joins the Wi-Fi network itself, is set up over Bluetooth and pairs with no hub (see [the wall switches of the catalogue](README.md#wall-switches)) | Not supported |
| Any other `subg.` category | Must not break the hub. The integration makes it an accessory with the [entities common to every child](#entities-common-to-every-child) (availability, battery, signal, cloud connection, firmware, restart, unpair); its test data uses a `subg.trigger.smoke-sensor` entry of a made-up model T999 for this | Partially implemented |

## What the integration does today

**Status of every child type of this document: Supported.** Checked in the
code of version 0.0.1:

| Point | Status | Where | Behaviour |
|---|---|---|---|
| Hubs | Implemented | [hubs.md](hubs.md#what-the-integration-does-today), [camera-hubs.md](camera-hubs.md) | The H100, KH100 and the sub-GHz side of the H110 are set up, and so are the H200 and H500 with their sub-GHz children. |
| Kinds | Implemented | `custom_components/tapo_kasa/client/models.py`, `TapoKasaDeviceKind`; `custom_components/tapo_kasa/client/device.py`, `_child_kind` | `subg.trigger.motion-sensor` → `MOTION_SENSOR`, `subg.trigger.contact-sensor` → `CONTACT_SENSOR`, `subg.trigger.water-leak-sensor` → `LEAK_SENSOR`, `subg.trigger.temp-hmdt-sensor` → `CLIMATE_SENSOR`, `subg.trigger.button` → `BUTTON`, `subg.plugswitch.switch` → `SWITCH`, `subg.trv` → `THERMOSTAT`, any other `subg.` category → `ACCESSORY`. Any other entry is left to the hub and logged once. |
| Components | Implemented | `custom_components/tapo_kasa/client/device.py` | Both `{"id", "ver_code"}` and `{"name", "version"}` entries are read, for new children and for a child whose `fw_ver` changed. |
| State | Implemented | `custom_components/tapo_kasa/client/catalog.py`, `CHILD_ENTRY` | Every reading comes from the child's entry in the hub list, read every 5 seconds; a child sends no read of its own at the first refresh of its hub. |
| Slow reads | Implemented | `custom_components/tapo_kasa/client/catalog.py` | `get_connect_cloud_state` and `get_fw_download_state` hourly, `get_latest_fw` daily, `get_double_click_info` hourly, `get_temperature_correction` daily, `get_device_usage` and the relayed `get_device_info` of valves every 10 minutes, each only when its component is listed and an enabled entity needs it. |
| Relay | Implemented | `custom_components/tapo_kasa/client/protocol.py` | `control_child` with an inner batch on an H100, KH100 or H110; one `controlChild` element per method on an H200 or H500, answers matched by position, so that no batch is relayed inside a sub-GHz child's element. Partially implemented on camera hubs: a batch of the hub's own methods refused as a whole has no method-by-method fallback in the camera dialect (see [camera-hubs.md](camera-hubs.md)). |
| Availability | Implemented | `custom_components/tapo_kasa/client/device.py`, `_reachable` | See [Availability](#availability). |
| Adding and removing | Implemented | `custom_components/tapo_kasa/coordinator.py` | Live, from complete lists only; removal after 3 complete lists without the child, or at the first one after an unpair from Home Assistant. Deleting a child by hand from the device registry is refused while the latest read of the child list got the list in full and that list holds it, with the translated error "{device} is still paired with {hub}: unpair it with its Unpair device button or in the Tapo app, after which it leaves Home Assistant by itself or can be deleted" (`remove_paired_device`, with the names the child and the hub show); it is allowed once a complete list missed it, or while the latest read did not get the list in full, and the child then comes back only once a list read in full after the deletion holds it again; a child deleted while the entry is not loaded comes back at the next setup if the hub still lists it (`async_remove_config_entry_device` in `custom_components/tapo_kasa/__init__.py`). The hub itself cannot be deleted on its own ("{device} stands for its config entry and cannot be deleted on its own: delete the config entry instead", `remove_root_device`). |
| Trigger logs | Implemented | `custom_components/tapo_kasa/hub_events.py` | Read only for the children with an enabled event entity, every 1 to 5 seconds (see [hubs.md](hubs.md#reading-the-log-without-losing-or-repeating-events)). |
| Entities | Implemented | the platforms | Listed per type above and summed up [below](#summary-of-the-entities). |
| Writes | Implemented | `custom_components/tapo_kasa/entity.py` | Refused locally with `child_offline` while the child is out of reach; the child is read again after each write, and a failed write is only reported when the values read do not show it. |
| Diagnostics | Implemented | `custom_components/tapo_kasa/diagnostics.py` | Each child has its own block with its masked list entry and whether its log is armed; `original_device_id`, `temp_sensor_device_id`, `lastOnboardingTimestamp`, `eventId`, `mac`, `nickname`, the location and the time zone are masked. |
| History records | Not implemented | | `get_temp_humidity_records` and `get_temperature_records` are never sent. |
| Settings without a known write | Not implemented | | T100 sensitivity, T31x comfort ranges and report mode, S200 double click, T300 buzzer, valve schedules, summer mode, boost and hold, external sensor choice. |

## Summary of the entities

Every child also has the [entities common to every child](#entities-common-to-every-child).

| Child | Main entities | Event entities | Configuration entities | Diagnostic and other entities (disabled by default unless stated) |
|---|---|---|---|---|
| T100 | `motion` | `motion_event` | | |
| T110 | `contact` | `contact_event` | | |
| T300 | `moisture`, `last_leak` | `leak` | | `leak_alarm`, `leak_status` |
| T310, T315 | `temperature`, `humidity` | `comfort` | `temperature_unit` | `temperature_warning`, `humidity_warning`, `temperature_comfort`, `humidity_comfort`, `temperature_comfort_deviation` |
| S200B, S200D | | `button` (enabled) | | `double_press` |
| S210, S220 | `switch` | `press` | `led` | `usage_today`, `usage_past_7_days`, `usage_past_30_days` |
| KE100 | `thermostat`, `temperature` | | `temperature_offset`, `child_lock`, `minimum_temperature`, `maximum_temperature` (disabled) | `valve_error` (enabled), `valve_state`, `summer_mode`, `external_sensor`, `next_schedule` |
| KE110 | as KE100, plus `humidity` | | as KE100 | as KE100, plus `boost`, `hold`, `boost_end`, `hold_end`, `humidity_offset` and the comfort entities of the T310 |
| other `subg.` | | | | common entities only |

## Unconfirmed points

- `bind_count` and `status_follow_edge`: meaning.
- `device_reboot` on a child.
- T100 sensitivity: read and write.
- T300 `sensor_alarm`: `play_alarm`, `stop_alarm` and the alert volume.
- T310 and T315: readers and writers of the comfort ranges; the names
  `tooHumid`, `tooHot`, `tooCold`; whether the comfort alerts must be
  switched on in the app for the log to hold them; any T315 display setting
  beyond the unit.
- S200B and S200D: the double-click setter (`set_double_click_info`
  expected).
- S210 and S220: one list entry per gang or one for both; `led_off` values
  and which of `set_led_off` and `set_device_info` writes it; meaning of
  `original_device_id`; whether
  `at_low_battery` also exists on some firmware.
- KE100: half-degree writes on 2.15.0 (`target_temp` or
  `target_temp_float`); summer mode write method name;
  `set_temperature_correction` params; reads of `window_open_detect`,
  `early_start`, `remove_scale`, `screen_setting`, `night_mode` and
  `trv_multi_mode`; unit of `next_schedule_time`; whether `temp_offset`
  changes the heat demand; what `device_error` means.
- KE110: unit of `boost_temp`, whether `boost_remain_time` and
  `hold_on_remain_time` are the ends of a running boost or hold, unit of
  `hold_on_time`, the boost and hold writes.
- The sign of `current_humidity_exception` below the comfort range, and the
  comfort event names other than `tooDry`.
- T110 `is_open` on older firmware, and the T300 `in_alarm` during a leak
  while its alarm is muted.
- The writes: S210 and S220 `set_led_off` or `set_device_info` for the
  LED; the 5 to 30 °C and 41 to 86 °F
  bounds of the set point range; `set_temperature_unit` through an H200;
  `device_reboot` relayed to a child.
- KE100 `next_schedule_time` meaning; summer mode details.
- How soon a hub reports a child `offline`.
- Presence sensors and smoke sensors.
- Whether the H200 answers `get_temp_humidity_records`, `set_device_info`,
  `set_temperature_unit` and `get_trigger_logs` with `page_size` for its
  smart children as an H100 does.

## Related documents

- [hubs.md](hubs.md): the H100 and KH100, child list, relay, pairing,
  trigger logs and refresh strategy.
- [camera-hubs.md](camera-hubs.md): the H200 and H500 and their cameras.
- [ir-hubs.md](ir-hubs.md): the H110 IR hub and its remotes.
- [plugs-and-switches.md](plugs-and-switches.md): schedule, countdown and
  anti-theft rules shared with the S210 and S220.
- [README.md](README.md) and [catalogue.json](catalogue.json): the device
  catalogue.
- [../protocols/requests.md](../protocols/requests.md): dialects, batches,
  the child relay and error codes.
- [../protocols/events.md](../protocols/events.md): events of every device
  family.
- [../reference/smart-components.md](../reference/smart-components.md): the
  components of the smart dialect.
- [../integration/architecture.md](../integration/architecture.md): how the
  integration is organised.
