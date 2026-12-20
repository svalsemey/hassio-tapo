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
entities a Home Assistant implementation would expose.

How a hub lists its children, relays requests to them, pairs them and keeps
their trigger logs is described in [hubs.md](hubs.md); this document
assumes it. The IR remotes learnt by the H110 are described in
[ir-hubs.md](ir-hubs.md), and the cameras and doorbells paired with an H200
or H500 in [camera-hubs.md](camera-hubs.md).

**Status: Not supported**, for every child type below. Version 0.0.1 of the
integration does not connect to the hubs of the smart dialect, and it
ignores the sub-GHz children of the H200 and H500 (see
[What the integration does today](#what-the-integration-does-today)).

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
- [What an implementation needs](#what-an-implementation-needs)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Categories and models

| Model | Product | `category` | Family (`type`) | Power | Firmware seen | Status |
|---|---|---|---|---|---|---|
| T100 | Motion sensor | `subg.trigger.motion-sensor` | `SMART.TAPOSENSOR` | battery | 1.12.0 | Not supported |
| T110 | Contact sensor (door, window) | `subg.trigger.contact-sensor` | `SMART.TAPOSENSOR` | battery | 1.8.0, 1.9.0 | Not supported |
| T300 | Water leak sensor with its own buzzer | `subg.trigger.water-leak-sensor` | `SMART.TAPOSENSOR` | battery | 1.7.0 | Not supported |
| T310 | Temperature and humidity sensor | `subg.trigger.temp-hmdt-sensor` | `SMART.TAPOSENSOR` | battery | 1.5.0 | Not supported |
| T315 | Temperature and humidity sensor with an e-ink display | `subg.trigger.temp-hmdt-sensor` | `SMART.TAPOSENSOR` | battery | 1.7.0, 1.8.0 | Not supported |
| S200B | Button | `subg.trigger.button` | `SMART.TAPOSENSOR` | battery | 1.11.0, 1.12.0, 1.13.0 | Not supported |
| S200D | Remote dimmer (button and rotary dial) | `subg.trigger.button` | `SMART.TAPOSENSOR` | battery | 1.11.0, 1.12.0 | Not supported |
| S210 | Battery light switch, one gang | `subg.plugswitch.switch` | `SMART.TAPOSWITCH` | battery | 1.9.0 | Not supported |
| S220 | Battery light switch, two gangs | `subg.plugswitch.switch` | `SMART.TAPOSWITCH` | battery | 1.9.0 | Not supported |
| KE100 | Thermostatic radiator valve (Kasa) | `subg.trv` | `SMART.KASAENERGY` | battery | 2.4.0, 2.6.0, 2.8.0, 2.15.0 | Not supported |
| KE110 | Thermostatic radiator valve with humidity sensor (Kasa) | `subg.trv` | `SMART.KASAENERGY` | battery | 1.4.0 | Not supported |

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
| `lastOnboardingTimestamp` | integer | epoch seconds | | Time of pairing. Also spelled `last_onboarding_timestamp` on some firmware. |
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
| `firmware` | 1 | all | `get_latest_fw`, `get_fw_download_state`, `fw_download`; version 1, so no automatic updates |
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
| `get_connect_cloud_state` | none | `status` (integer: 0 connected, 1 not) | Cloud reachability of the child. Read hourly at most. |
| `get_latest_fw`, `get_fw_download_state`, `fw_download` | none | see [Firmware](#firmware) | |
| `get_trigger_logs` | `{"start_id", "page_size"}` | see [hubs.md](hubs.md#trigger-logs-and-event-history) | Children with `trigger_log`. |
| `get_temp_humidity_records` | none | see [History records](#history-records) | Answered by T310, T315 and KE110 with data; T100, T110, T300 and S200D answer it with only "no reading" values. |
| `set_device_info` | members to change | `{}` | Every setting stored in the entry (valve set point, switch state...). Renaming a child with `{"nickname": "<Base64 name>"}` is Unconfirmed. |
| `device_reboot` | `{"delay": 1}` | | Unconfirmed on a sleeping child; a restart of a sensor through the hub has not been observed. |
| `get_device_time`, `get_auto_update_info`, `qs_component_nego` | | −1001 | Never send them to a child. |
| `get_device_usage` | | −1001, except on S210 and S220 | |

## Availability

- A child is available when the hub's last **complete** list contains it
  and its `status` is not `offline`. Smart children have no `online` member
  (that member belongs to the cameras of a camera hub).
- `status` changes slowly: a sensor whose battery was removed stayed
  `online` for hours. A child marked `offline` keeps its last values in the
  list; they must not be shown as current.
- A write to an offline child is answered only after a long delay: refuse it
  locally, without sending it.
- Statuses other than `online` and `offline` are not known; treat any other
  value as available and log it once.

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
- Reading a child through the hub costs no battery: the hub answers from
  what the child last reported.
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
  firmware: the update is done when the child's `fw_ver` shows the offered
  version.

- `get_latest_fw` asks the vendor cloud through the hub and may take about
  10 seconds; a T110 1.9.0 did not answer it at all. Read it every few
  hours, never in the fast refresh, and treat every member as optional.
- −1401 means no update information (cloud unreachable).
- Children have no automatic updates (`get_auto_update_info` answers
  −1001); the hub updates them only when asked, and the Tapo app updates the
  hub first when both have an update.
- Firmware differences that matter are listed in each type's section
  (T110 `open` versus `is_open`, KE100 0.5 °C steps from 2.15.0, new valve
  states).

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
| T110 | `keepOpen` | none | Still open about one minute after opening. |
| T300 | `waterLeak` | none | Water detected. |
| T300 | `waterDry` | none | The probe dried. |
| T310, T315 | `tooDry` | none seen | Humidity below the comfort range. |
| T310, T315 | `tooHumid`, `tooHot`, `tooCold` | Unconfirmed | Likely names for the other comfort alerts. |
| S200B, S200D | `singleClick` | none | Short press, or a long press on release. |
| S200B, S200D | `doubleClick` | none | Double press, logged only when the double-click setting is on. |
| S200D | `rotation` | `rotate_deg` (integer, degrees, positive clockwise, negative anticlockwise, multiples of 30) | Dial turned. |
| S200B, S200D | `lowBattery` | none | Battery low. |
| S210, S220 | `singleClick` | `on_off` (boolean, the new state) | The switch was pressed by hand. |

Every entry also has `id` (integer), `eventId` (string) and `timestamp`
(integer, epoch seconds). The KE100 and KE110 have no trigger log.

## T100 motion sensor

**Status: Not supported.**

- `category` `subg.trigger.motion-sensor`, family `SMART.TAPOSENSOR`,
  `avatar` `sensor`.
- Components: the common set (with `trigger_log` and `localSmart`) plus
  `sensitivity` 1.

### State

| Member | JSON type | Values | Meaning |
|---|---|---|---|
| `detected` | boolean | `false`, `true` | Motion seen recently. It turns true at a detection and back to false about one minute after the last motion. |
| `report_interval` | integer | 16, 60 (seconds) | Period of the periodic reports. |
| `at_low_battery` | boolean | | Low battery. No percentage. |

### Settings

| Setting | Component | Read | Write |
|---|---|---|---|
| Detection sensitivity | `sensitivity` 1 | Unconfirmed (no read is known) | Unconfirmed |

### Events

`motion` in the trigger log, one entry per detection (a 5 entry page showed
`sum` 86 on a sensor in daily use). The log is the way to count detections
and to get their exact times; `detected` only gives a one-minute window.

### Quirks

- `detected` does not show each detection: several motions within a minute
  give one long `true`.
- `get_temp_humidity_records` is answered with only −1000 values.

### Entities for an implementation

| Entity | Platform | Source | Status |
|---|---|---|---|
| Motion | binary sensor, device class motion | `detected` | Not implemented |
| Motion detected | event (`motion`) | trigger log `motion` | Not implemented |
| Low battery | binary sensor, device class battery, diagnostic | `at_low_battery` | Not implemented |
| Signal level | sensor, diagnostic | `signal_level` | Not implemented |
| Signal strength | sensor, dBm, diagnostic, disabled by default | `rssi` | Not implemented |
| Report interval | sensor, seconds, diagnostic, disabled by default | `report_interval` | Not implemented |
| Cloud connection | binary sensor, connectivity, diagnostic | `get_connect_cloud_state` | Not implemented |
| Firmware | update | `get_latest_fw`, `fw_download` | Not implemented |
| Sensitivity | select, configuration | Unconfirmed | Not implemented |

## T110 contact sensor

**Status: Not supported.**

- `category` `subg.trigger.contact-sensor`, family `SMART.TAPOSENSOR`,
  `avatar` `sensor_t110`, `outdoor` or empty.
- Components: the common set only.

### State

| Member | JSON type | Values | Meaning |
|---|---|---|---|
| `open` | boolean | `false`, `true` | Contact open (magnet away). Older firmware named it `is_open`: read `open`, and `is_open` when `open` is absent. |
| `report_interval` | integer | 16 (seconds) | |
| `at_low_battery` | boolean | | Low battery. No percentage. |

### Events

`open`, `close` and `keepOpen` (still open about one minute after opening)
in the trigger log. A door opened and closed between two reads of the list
leaves no trace in `open`: the log is the only way to see it.

### Quirks

- The renaming of `is_open` into `open` broke clients that required the old
  name for every child: parse each child on its own.
- A T110 1.8.0 with a pending update reported `get_fw_download_state`
  `status` 4 and `download_progress` 30.
- `get_temp_humidity_records` is answered with only −1000 values.

### Entities for an implementation

| Entity | Platform | Source | Status |
|---|---|---|---|
| Door or window | binary sensor, device class door (or window, opening) | `open` | Not implemented |
| Contact events | event (`open`, `close`, `keep_open`) | trigger log | Not implemented |
| Low battery, signal level, signal strength, report interval, cloud connection, firmware | as for the T100 | | Not implemented |

## T300 water leak sensor

**Status: Not supported.**

- `category` `subg.trigger.water-leak-sensor`, family `SMART.TAPOSENSOR`,
  `avatar` `sensor_t300`.
- Components: the common set plus `sensor_alarm` 1 (the built-in buzzer).

### State

| Member | JSON type | Values | Meaning |
|---|---|---|---|
| `water_leak_status` | string | `normal`, `water_leak`, `water_dry` | `water_leak` = wet. `normal` = dry. `water_dry` = dry again after a leak. |
| `in_alarm` | boolean | | The buzzer of the sensor sounds. It stays false during a leak when the alarm of the sensor is muted: it is **not** the leak state. |
| `trigger_timestamp` | integer | epoch seconds | Time of the last change of `water_leak_status`. |
| `battery_percentage` | integer | percent | |
| `at_low_battery` | boolean | | |
| `report_interval` | integer | 16 (seconds) | |

The leak state is `water_leak_status == "water_leak"`; any other value
(including unknown ones) is dry. A client that took "anything but `normal`"
as wet stayed wet forever after the first leak.

### Settings and actions

| Setting | Component | Methods |
|---|---|---|
| Buzzer on a leak, its volume, playing and stopping it | `sensor_alarm` 1 | Unconfirmed: the sensor is said to take `play_alarm` and `stop_alarm` like a hub and to have an alert volume setting; no read or write of this component has been captured. |

### Events

`waterLeak` and `waterDry` in the trigger log (a page of 5 showed `start_id`
114 with `sum` 14: older entries are pruned).

### Entities for an implementation

| Entity | Platform | Source | Status |
|---|---|---|---|
| Moisture | binary sensor, device class moisture | `water_leak_status == "water_leak"` | Not implemented |
| Leak state | sensor, enum (`normal`, `water_leak`, `water_dry`), diagnostic | `water_leak_status` | Not implemented |
| Alarm sounding | binary sensor, diagnostic | `in_alarm` | Not implemented |
| Leak events | event (`water_leak`, `water_dry`) | trigger log | Not implemented |
| Battery | sensor, percent, device class battery | `battery_percentage` | Not implemented |
| Low battery, signal level, signal strength, report interval, cloud connection, firmware | as for the T100 | | Not implemented |

## T310 and T315 temperature and humidity sensors

**Status: Not supported.**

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
| `current_temp_exception` | integer | see below | 0 inside the comfort range | Signed distance outside the comfort temperature range: negative below the minimum, positive above the maximum, 0 inside. |
| `current_humidity` | integer | percent | 51 to 61 | Relative humidity. |
| `current_humidity_exception` | integer | percent | −34 to 3; 1 at 61 % with a maximum of 60 % | Signed distance outside the comfort humidity range. |
| `report_interval` | integer | seconds | 8, 16 | |
| `battery_percentage` | integer | percent | | T315 only. |
| `at_low_battery` | boolean | | | |

Unit of `current_temp_exception`: tenths of a degree according to readings
next to a known comfort range (−2 at 15.8 °C with a minimum of 16 °C, +4 at
25.4 °C with a maximum of 25 °C), but values such as −8.1 have also been
reported. Unconfirmed: a sensor read at a known temperature next to a known
comfort range, outside it by more than one degree, would settle whether the
member is in tenths or in degrees. The history records give the same member
per slot (`past24h_temp_exception`, 0 to 33 and −4 to 0 seen).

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

### Entities for an implementation

| Entity | Platform | Source | Status |
|---|---|---|---|
| Temperature | sensor, device class temperature, measurement, unit from `temp_unit`, precision 0.1 | `current_temp` | Not implemented |
| Humidity | sensor, device class humidity, measurement, percent | `current_humidity` | Not implemented |
| Temperature outside comfort range | binary sensor, problem (on when not 0), diagnostic | `current_temp_exception` | Not implemented |
| Humidity outside comfort range | binary sensor, problem (on when not 0), diagnostic | `current_humidity_exception` | Not implemented |
| Comfort events | event (`too_dry`, `too_humid`, `too_hot`, `too_cold`) | trigger log | Not implemented |
| Temperature unit | select, configuration (`celsius`, `fahrenheit`) | `temp_unit`, `set_temperature_unit` | Not implemented |
| Battery (T315) | sensor, percent | `battery_percentage` | Not implemented |
| Low battery, signal level, signal strength, report interval, cloud connection, firmware | as for the T100 | | Not implemented |

## S200B button and S200D remote dimmer

**Status: Not supported.**

- `category` `subg.trigger.button`, family `SMART.TAPOSENSOR`, `avatar`
  `button`. The S200B is a button; the S200D adds a rotary dial.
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
entries; with it on, as one `doubleClick`. A long press is a `singleClick`
on release.

### Events

| `event` | `params` | Models |
|---|---|---|
| `singleClick` | none | S200B, S200D |
| `doubleClick` | none | S200B, S200D, setting on |
| `rotation` | `rotate_deg`: integer, degrees, positive clockwise, negative anticlockwise, multiples of 30 in practice | S200D |
| `lowBattery` | none | S200B, S200D |

- A turn of the dial gives one or more `rotation` entries; their
  `rotate_deg` sum is the turn. On some hubs the entries of a turn only
  become readable when the turn ends, as a burst.
- Button events are only as fast as the trigger log is read: reading the
  log every 1 to 2 seconds gives a usable button; every 30 seconds does not.
- On an H200 (firmware 1.6.1) an S200B (1.13.0) logged nothing (`sum` 0) and
  answered −1001 to `get_double_click_info`: on that combination there are
  no local button events.
- Timestamps have a one second resolution: never rebuild a double click
  from two single clicks.

### Entities for an implementation

| Entity | Platform | Source | Status |
|---|---|---|---|
| Button | event (`single_click`, `double_click`) | trigger log | Not implemented |
| Dial (S200D) | event (`rotate_clockwise`, `rotate_anticlockwise`, with the angle in degrees as event data) | trigger log `rotation` | Not implemented |
| Double click | switch, configuration | `get_double_click_info`; setter Unconfirmed | Not implemented |
| Low battery, signal level, signal strength, report interval, cloud connection, firmware | as for the T100 | | Not implemented |

## S210 and S220 battery light switches

**Status: Not supported.**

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
each with its own `device_id`) or one entry for both; a hub list with an
S220 would settle it. A client must handle both: one switch per entry, keyed
on `device_id` and `position`.

### Writes and other reads

| Method | Params | Answer or effect |
|---|---|---|
| `set_device_info` | `{"device_on": true}` or `false` | Switches the relay. |
| `set_led_off` | `{"led_off": 0}` or `1` | LED setting of the switch. Unconfirmed: the method is the one of the smart-dialect chimes and is not known from an S210 or S220; a write followed by a read of `led_off` would confirm it. |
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

### Entities for an implementation

| Entity | Platform | Source | Status |
|---|---|---|---|
| Light switch (one per gang) | switch (or light, as chosen by the user) | `device_on`, `set_device_info` | Not implemented |
| Manual press | event (`pressed_on`, `pressed_off`) | trigger log `singleClick` | Not implemented |
| Battery | sensor, percent | `battery_percentage` | Not implemented |
| Low battery | binary sensor, battery, diagnostic | `is_low` | Not implemented |
| Time on today | sensor, minutes, diagnostic, disabled by default | `get_device_usage` | Not implemented |
| Signal level, signal strength, cloud connection, firmware | as for the T100 | | Not implemented |

## KE100 thermostatic radiator valve

**Status: Not supported.**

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
| `temp_offset` | integer | degrees | 0; −10 to 10 accepted | Calibration of the valve's own sensor. It does not change the heat demand. |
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
| `hold_on` | KE110: holding a manual set point. |
| `progress_calibration` | Calibration in progress. |
| `device_error` | Valve not mounted or not calibrated; the Kasa app does not show it. |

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
| Set point range | `{"min_control_temp": 5}`, `{"max_control_temp": 30}` | Unconfirmed (sent with `temp_unit` by some clients). |
| Child lock | `{"child_protection": true}` | Unconfirmed: the lock may need `set_child_protection` `{"enable": true}` instead; try `set_device_info` first and fall back on −1001 or −1002. |

- `set_temperature_unit` is refused with −1001 on the KE100.
- Writes in quick succession (a slider) may answer −1001 or fail to decrypt
  and still be applied: debounce, read back, report a failure only when the
  read-back disagrees.

### Summer mode

| Method | Params | Answer or effect |
|---|---|---|
| `get_shutdown_info` | none | `enable` (boolean), `mode` (string: `full_closed`, `full_open`); version 2 of `shutdown_mode` adds an anti-blocking run (day of week 0 to 6, minute of day 0 to 1439) |
| write (`set_shutdown_info` expected; name Unconfirmed) | **both** `enable` and `mode` | A write with only one of them is refused with −1008. |

While summer mode is on, `trv_states` holds `shutdown` instead of `heating`.

### Schedules

| Method | Params | Answer |
|---|---|---|
| `get_sc_schedule_info` | none | `enable` (boolean), `mode` (string: `everyday`, `weekday_sat_sun`, `single_day`) |
| `set_sc_schedule_info` | `enable`, `mode` | Switches the schedule or its mode. |
| `get_sc_schedule_rules` | none, then `{"start_index": n, "schedule_mode": "<mode>"}` | `day_segment` (integer, 6), `schedule_list` (list of `{"id": "everyday:everyday", "rule_list": [...]}`), `schedule_mode`, `start_index`, `sum`. Each rule: `start_min`, `end_min` (integers, minutes of the day: 0 to 1439), `desired_states` (`target_temp` integer, `target_temp_float` integer in tenths, `temp_unit`, `frost_protection_on`). The mode must be repeated on each page. |
| `edit_sc_schedule_rule` | a schedule entry | Only the rules of the active mode can be edited (−1001 otherwise). |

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

### Entities for an implementation

| Entity | Platform | Source | Status |
|---|---|---|---|
| Thermostat | climate: HVAC modes `heat` and `off` (`off` = `frost_protection_on` true); HVAC action `heating` when `heating` is in `trv_states`, `idle` when on and not heating, `off` when off or in summer mode; current temperature with precision 0.1; target step 1 (0.5 from firmware 2.15.0); range from `min_control_temp` and `max_control_temp`; unit from `temp_unit` | entry; `set_device_info` | Not implemented |
| Child lock | switch, configuration | `child_protection` | Not implemented |
| Temperature offset | number, temperature delta, −10 to 10, configuration | `temp_offset` | Not implemented |
| Summer mode | switch, and select (`full_closed`, `full_open`), configuration | `get_shutdown_info` | Not implemented |
| Valve error | binary sensor, problem | `device_error` in `trv_states` | Not implemented |
| Calibrating | binary sensor, diagnostic | `progress_calibration` in `trv_states` | Not implemented |
| Battery | sensor, percent | `battery_percentage` | Not implemented |
| Low battery | binary sensor, battery, diagnostic | `at_low_battery` | Not implemented |
| Signal level, signal strength, cloud connection, firmware | as for the T100 | | Not implemented |

The integration has no climate platform yet (`_PLATFORMS` in
`custom_components/tapo_kasa/__init__.py`).

## KE110 thermostatic radiator valve

**Status: Not supported.**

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
| `current_temp_exception` | integer | see the T310 | 0 | Distance outside the comfort temperature range. |
| `humidity_offset` | integer | percent | 0 | Calibration of the humidity reading. |
| `temp_humidity_notification` | boolean | | `false` | Comfort notifications of the app. |
| `boost` | boolean | | | Boost running (hub list only). |
| `boost_temp`, `default_boost_temp` | integer | tenths of `temp_unit` | 300 | Boost set point (30.0 °C). Unit Unconfirmed. |
| `boost_time`, `default_boost_time` | integer | seconds | 1800 | Boost duration. |
| `boost_remain_time` | integer | | about 1.78 × 10⁹ | Looks like an epoch time (end of the boost); meaning Unconfirmed. |
| `hold_on` | boolean | | `false` | Manual set point held. |
| `hold_on_time`, `default_hold_on_time` | integer | | 0 | Hold duration; unit Unconfirmed. |
| `hold_on_remain_time` | integer | | about 1.78 × 10⁹ | As `boost_remain_time`. |
| `next_schedule_time` | integer | | 0 | |

The boost and hold-on settings and `humidity_offset` come only from the
valve's own `get_device_info`, not from the hub list; `boost` comes only
from the list. Unconfirmed: the writes that start
or stop a boost or a hold.

### History

`get_temp_humidity_records` instead of `get_temperature_records`, with
`target_temp` (96 integers, tenths), `deviceState` (96 lists of state names)
and `heating_time` (integer) in addition to the usual members.

### Entities for an implementation

Those of the KE100, plus: humidity (sensor, percent, and the current
humidity of the climate entity), temperature and humidity outside comfort
range (binary sensors, diagnostic), boost (switch; Unconfirmed write), all
**Not implemented**.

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
| `camera` (cameras and doorbells of an H200 or H500) | Camera dialect, see [camera-hubs.md](camera-hubs.md) | see that document |
| IR remotes of the H110 | See [ir-hubs.md](ir-hubs.md) | see that document |
| Presence sensors | KH100 1.7.5 lists `support_presence_sensor` 1; no presence child, category or member is known | Not supported; Unconfirmed |
| Smoke sensors | No smoke sensor pairing with these hubs has been seen; by the naming pattern a `subg.trigger.` category would be expected | Not supported; Unconfirmed |
| S110E | Unconfirmed: an S110E pairs with a hub and is listed as one of its children, but no control of it is known, not even an on/off control; its category, family and members are unknown. The hub's child list entry for an S110E would establish them. Until then it falls under the rule of the next row. | Not supported |
| Any other `subg.` category | Must not break the hub: expose the common members (availability, battery, signal, firmware) and log the unknown category once, with the entry in diagnostics | Not supported |

## What the integration does today

**Status of every child type of this document: Not supported.** Checked in
the code of version 0.0.1:

| Point | Where | Behaviour |
|---|---|---|
| Hubs of the smart dialect | `custom_components/tapo_kasa/client/device.py`, `device_kind`; `custom_components/tapo_kasa/client/probe.py`, `_identify` | Refused at configuration (see [hubs.md](hubs.md#what-the-integration-does-today)), so their children are never reached. |
| Smart children of an H200 or H500 | `custom_components/tapo_kasa/client/device.py`, `_camera_children` | Only entries whose `category` is `camera` become devices; T-series sensors, buttons and switches paired with a camera hub are ignored. |
| Kinds | `custom_components/tapo_kasa/client/models.py`, `TapoKasaDeviceKind` | `CAMERA`, `DOORBELL`, `HUB`, `CHIME`: no kind for sensors, buttons, switches or valves. |
| Components | `custom_components/tapo_kasa/client/device.py`, `_components` | Only `{"name", "version"}` entries are read; the `{"id", "ver_code"}` entries of smart children give nothing. |
| Availability | `custom_components/tapo_kasa/client/device.py`, `TapoKasaDevice.async_refresh` | Read from `online`; smart children report `status`. |
| Relay | `custom_components/tapo_kasa/client/protocol.py`, `_smart_relay`, `_camera_relay` | `control_child` exists for the smart dialect; the camera relay puts the whole batch in one `controlChild` element, the form cameras accept, not the one element per method a smart child of a camera hub needs. |
| Trigger logs | | No read of `get_trigger_logs`; no paging by `start_id`. |
| Platforms | `custom_components/tapo_kasa/__init__.py`, `_PLATFORMS`; `custom_components/tapo_kasa/event.py` | No climate platform; the event platform only fires doorbell rings (translation key `doorbell`). |
| Diagnostics | `custom_components/tapo_kasa/diagnostics.py`, `TO_REDACT` | `device_id`, `parent_device_id`, `mac`, `hw_id`, `oem_id`, `nickname`, `latitude`, `longitude` and `region` are masked; `original_device_id`, `temp_sensor_device_id`, `location`, `lastOnboardingTimestamp` and `eventId` are not. |

Every feature of this document is **Not implemented**.

## What an implementation needs

1. Everything listed in [hubs.md](hubs.md#what-an-implementation-needs)
   for the hub itself.
2. A device per child, linked to its hub with `via_device`: identifier from
   `device_id`, model from `model`, `sw_version` from `fw_ver`, `hw_version`
   from `hw_ver`, name from `nickname` (Base64). No MAC connection: `mac` is
   the radio address, not a network one.
3. Child kinds keyed on `category`: motion, contact, leak, climate sensor,
   button, wall switch, valve, and a generic accessory for unknown `subg.`
   categories.
4. Readings from the hub list at each refresh; settings, firmware and cloud
   state on slow cadences through the relay; trigger logs on their own
   cadence for the children whose events are used.
5. Entity platforms: binary sensor, sensor, event, switch, select, number,
   update, and a new climate platform for the valves.
6. Writes refused locally when the child is offline; read back after a write.
7. Translated names for every new entity (keys in `strings.json` and the
   translations), state translations for enum sensors and selects, and
   icons in `icons.json`.
8. Masking of the child members listed above in diagnostics.

Summary of the entities per type (all **Not implemented**):

| Child | Main entities | Event entities | Configuration entities | Diagnostic entities |
|---|---|---|---|---|
| T100 | motion | motion | sensitivity (Unconfirmed) | low battery, signal, report interval, cloud, firmware |
| T110 | door or window | open, close, keep open | | low battery, signal, report interval, cloud, firmware |
| T300 | moisture, battery | water leak, water dry | | leak state, alarm sounding, low battery, signal, report interval, cloud, firmware |
| T310, T315 | temperature, humidity, battery (T315) | comfort alerts | temperature unit | comfort problems, low battery, signal, report interval, cloud, firmware |
| S200B, S200D | | button (single, double), dial (S200D) | double click | low battery, signal, report interval, cloud, firmware |
| S210, S220 | switch per gang, battery | manual press | | low battery, time on, signal, cloud, firmware |
| KE100 | climate, battery | | child lock, offset, summer mode | valve error, calibrating, low battery, signal, cloud, firmware |
| KE110 | as KE100, plus humidity | | as KE100, plus boost (Unconfirmed) | as KE100, plus comfort problems |

## Unconfirmed points

- `bind_count` and `status_follow_edge`: meaning.
- Renaming a child with `set_device_info` `{"nickname"}`, and
  `device_reboot` on a child.
- T100 sensitivity: read and write.
- T300 `sensor_alarm`: `play_alarm`, `stop_alarm` and the alert volume.
- T310 and T315: unit of `current_temp_exception` (tenths or degrees);
  readers and writers of the comfort ranges; the names `tooHumid`,
  `tooHot`, `tooCold`; whether the comfort alerts must be switched on in
  the app for the log to hold them; any T315 display setting beyond the
  unit.
- S200B and S200D: the double-click setter (`set_double_click_info`
  expected).
- S210 and S220: one list entry per gang or one for both; `led_off` values
  and the `set_led_off` write; meaning of `original_device_id`; whether
  `at_low_battery` also exists on some firmware.
- KE100: half-degree writes on 2.15.0 (`target_temp` or
  `target_temp_float`); child lock method; set point range writes; summer
  mode write method name; `set_temperature_correction` params; reads of
  `window_open_detect`, `early_start`, `remove_scale`, `screen_setting`,
  `night_mode` and `trv_multi_mode`; unit of `next_schedule_time`.
- KE110: unit of `boost_temp`, meaning of `boost_remain_time` and
  `hold_on_remain_time`, unit of `hold_on_time`, the boost and hold writes.
- Presence sensors, smoke sensors and the S110E.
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
