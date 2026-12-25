# Smart components

This reference lists the components of the smart dialect: the features a
device of that dialect announces through component negotiation
(`component_nego`), with the versions seen, the families that announce
each one, the methods each component brings with their main members, and
what each version changes. It also describes the general methods every
device of the smart dialect answers (identity, usage, clock, firmware,
Wi-Fi, cloud, schedules, countdown, away mode, status LED and the like).

It covers every family of the smart dialect: plugs and power strips
(`SMART.TAPOPLUG`, `SMART.KASAPLUG`), wall switches, dimmers and fan
controls (`SMART.TAPOSWITCH`, `SMART.KASASWITCH`), bulbs and light strips
(`SMART.TAPOBULB`), smart hubs (`SMART.TAPOHUB` H100 and H110,
`SMART.KASAHUB`), hub children (`SMART.TAPOSENSOR`, `SMART.KASAENERGY`
valves, `SMART.TAPOSWITCH` battery switches), the chime
(`SMART.TAPOCHIME`), robot vacuums (`SMART.TAPOROBOVAC`) and locks
(`SMART.TAPOLOCK`). The camera dialect announces its features differently
(`getAppComponentList`, items `{name, version}`): see
[devices/cameras/README.md](../devices/cameras/README.md).

The members of every answer, per model, hardware and firmware version, are
given machine-readable in [smart-api-schema.json](smart-api-schema.json).
The behaviour of each feature on its device type is described in the
device documents: [plugs-and-switches.md](../devices/plugs-and-switches.md),
[lighting.md](../devices/lighting.md), [hubs.md](../devices/hubs.md),
[hub-children.md](../devices/hub-children.md),
[chimes.md](../devices/chimes.md),
[robot-vacuums.md](../devices/robot-vacuums.md),
[locks.md](../devices/locks.md) and [ir-hubs.md](../devices/ir-hubs.md).
The envelope of requests, batches, the child relay and the error codes are
in [protocols/requests.md](../protocols/requests.md).

Versions and families come from 115 observed answer sets of the smart
dialect (92 devices and 23 hub or strip children) and from the answers of
children read through their parent. A version that was not seen may exist.

## Contents

- [Component negotiation](#component-negotiation)
- [What the integration does with components](#what-the-integration-does-with-components)
- [General methods](#general-methods)
- [Components by group](#components-by-group)
- [Models per component version](#models-per-component-version)
- [Unconfirmed points](#unconfirmed-points)
- [Related documents](#related-documents)

## Component negotiation

### component_nego

Request, without parameters:

```json
{"method": "component_nego"}
```

Answer:

```json
{"error_code": 0,
 "result": {"component_list": [{"id": "device", "ver_code": 2},
                               {"id": "firmware", "ver_code": 2},
                               {"id": "led", "ver_code": 1}]}}
```

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `component_list[]` | list of objects | 12 to 33 items | announced components |
| `component_list[].id` | string | the names of [Components by group](#components-by-group) | component name |
| `component_list[].ver_code` | integer | -1 to 4 | component version |

- A component announced means that the device answers the methods of that
  component and accepts its writes; a component missing means that its
  methods answer an error (`-1002`, unknown method) or are absent. A client
  decides which features to offer from this list, not from the model.
- The version tells which members the methods answer and accept. A higher
  version adds members or changes a structure; the changes known are given
  per component below.
- `ver_code` -1 was seen once, for `auto_change_map` on the RV20 Max Plus
  vacuum, whose method still answers. Unconfirmed: its meaning.
- The list is not paged: one answer holds every component.
- Children of a hub or of a power strip answer `component_nego` through the
  child relay (`control_child`), and their parent also lists them all at
  once with `get_child_device_component_list` (see
  [child_device and control_child](#hubs-strips-and-children)).

### qs_component_nego

Request without parameters. The components a device needs before it is
bound to an account (quick setup), and what it is:

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `component_list[]` | list of `{id, ver_code}` | 2 to 9 items | setup components: `quick_setup`, `firmware`, `iot_cloud`, `inherit`, `sunrise_sunset`, `child_device`, `control_child`, `ble_whole_setup`, `matter`, `bccp`, `satellite_check` |
| `extra_info.device_model` | string | bare model (`P110`, `H100`, `RV30 Max`...) | model without region |
| `extra_info.device_type` | string | family | family |
| `extra_info.is_klap` | boolean | `false`, `true` | the device logs in with KLAP; present with `quick_setup` version 3 only |

Children answer `-1001` to `qs_component_nego`.

## What the integration does with components

Status: **Implemented** for smart hubs (H100, H110, KH100), their sub-GHz
children and the chime; **Not implemented** for the other families of the
smart dialect, which `device_kind` of
`custom_components/tapo_kasa/client/device.py` refuses.

- **Negotiation.** `async_connect` sends, in one query, `get_device_info`
  (`SMART_INFO`, required), `component_nego` (`SMART_COMPONENTS`) and
  `get_pair_list` (`CHIME_PAIRS`, which a hub refuses) of
  `client/catalog.py`. The component parser of `client/device.py`
  (`_components`) reads both the `{id, ver_code}` items of the smart
  dialect and the `{name, version}` items of the camera dialect, so a
  camera hub listing sub-GHz children in either shape is read too.
- **When the component list is read.** The negotiation is the only read
  of `component_nego` for a device reached directly
  (`TapoKasaReadMoment.CONNECTION` in `UNREFRESHED_QUERIES` of
  `client/catalog.py`): it is sent when the entry is set up and at each
  reload of the entry, never by a refresh, even when the device reports a
  new firmware. A component a firmware update adds therefore gates its
  reads and entities only from the next reload; the same holds for
  `getAppComponentList` in the camera dialect. Children are not sent
  `component_nego`: their components come from the list of their hub
  (below).
- **Children.** A hub's children are read with `get_child_device_list`
  (`SMART_CHILD_DEVICES`) and their components with
  `get_child_device_component_list` (`SMART_CHILD_COMPONENTS`), both paged
  with `start_index`. The child list is read at every refresh of the hub;
  the component list on demand: with the first list, when a child appears,
  when a child reports another `fw_ver`, and again for a child the list
  left out, at the next refresh when it is new and otherwise after a hold
  that grows with each list that leaves it out. The categories a hub can
  pair (`get_support_child_device_category`, `SMART_CHILD_CATEGORIES`) are
  read when a pairing starts (`TapoKasaReadMoment.PAIRING`). The entry a hub lists for each child is kept as the
  child's `CHILD_ENTRY`: its members (`detected`, `open`,
  `water_leak_status`, `current_temp`, `target_temp`, `trv_states`,
  `battery_percentage`, `at_low_battery`, `rssi`...) are the state of the
  child; nothing is asked of the child for them. `get_device_info` is not
  sent to a child, except to a valve with `boost_mode`, `holdon_mode` or
  `smart_control_schedule` (`SMART_CHILD_INFO`) for its remaining times.
- **Reads gated by a component** (the query is sent only when the device or
  child announced it): `alarm` (`get_alarm_configure`, and
  `get_support_alarm_type_list`, which the chime is sent without the
  component), `led` (`get_led_info`), `cloud_connect`
  (`get_connect_cloud_state`), `firmware` (`get_latest_fw`, which the chime
  is sent without the component, `get_fw_download_state`,
  `get_auto_update_info`), `device_load` (`get_device_load_info`),
  `double_click` (`get_double_click_info`), `temperature_correction`
  (`get_temperature_correction`) and `child_quick_setup`
  (`get_support_child_device_category`, read when pairing).
- **Entities gated by a component**: the siren (`alarm`), the clock button
  (`time`), the pair button (`child_quick_setup`), the firmware entity of a
  hub or child (`firmware`), the temperature and humidity sensors
  (`temperature`, `humidity`), the comfort sensors and warnings
  (`comfort_temperature`, `comfort_humidity`), the trigger log events
  (`trigger_log`), the thermostat (`temp_control`, whose version 2 gives
  half-degree steps), the child lock (`child_protection`), and the summer
  mode, boost and hold flags (`shutdown_mode`, `boost_mode`,
  `holdon_mode`).
- **Reads without a component**: `get_device_time` (`SMART_TIME` for a hub,
  `CHIME_TIME` for the chime), `get_fw_download_state` of the chime
  (`CHIME_FW_DOWNLOAD`), `get_device_usage` of a battery switch
  (`SMART_USAGE`), and the chime reads `get_pair_list` and
  `get_chime_alarm_configure` (`CHIME_ALARMS`).
- Reads with an interval are only sent once it has passed (one hour for
  most settings, one day for `get_latest_fw`, `get_support_alarm_type_list`
  and `get_temperature_correction`); see
  [integration/architecture.md](../integration/architecture.md#query-catalogue).

## General methods

These methods belong to the components every device of the smart dialect
announces (`device`, `firmware`, `time`, `wireless`, `cloud_connect`,
`quick_setup`, `inherit`) or to the frequent ones (`schedule`, `countdown`,
`antitheft`, `led`, `matter`, `homekit`). They take no parameters unless
stated. The members given are those seen; the device documents give the
members specific to each family.

### get_device_info (component `device`)

The identity and state of a device. Members present on every family:

| Member | Type | Format or values | Meaning |
|---|---|---|---|
| `device_id` | string | 40 hexadecimal characters; children: identifier of the child | device identifier |
| `type` | string | `SMART.TAPOPLUG`, `SMART.KASAPLUG`, `SMART.TAPOSWITCH`, `SMART.KASASWITCH`, `SMART.TAPOBULB`, `SMART.TAPOHUB`, `SMART.KASAHUB`, `SMART.TAPOSENSOR`, `SMART.KASAENERGY`, `SMART.TAPOCHIME`, `SMART.TAPOROBOVAC`, `SMART.TAPOLOCK` | family |
| `model` | string | bare model (`P110`, `KS240`, `T310`...) | model |
| `hw_ver` | string | `1.0`, `1.0.0`, `1.6`, `2.0`, `2.6`, `3.0`, `3.26`, `5.26` | hardware version |
| `fw_ver` | string | `1.2.3 Build 240617 Rel.143520` layout | firmware version and build |
| `hw_id`, `oem_id` | string | 32 hexadecimal characters | hardware and OEM identifiers |
| `mac` | string | `00-00-5E-00-53-01` layout; children of hubs: 12 hexadecimal characters without separators | MAC address |
| `nickname` | string | base64 of UTF-8, may be empty | name given in the app |
| `avatar` | string | `""`, `bulb`, `fan`, `sensor`, `switch_ks240`, `bedside_lamp_1`... | icon chosen in the app |
| `specs` | string | `""`, `AU`, `EU`, `IN`, `IT`, `UK`, `US` | sales region or variant |
| `signal_level` | integer | 1 to 3 | signal bars |
| `rssi` | integer, dBm | -81 to -7 | Wi-Fi signal; sub-GHz signal on hub children |

Members present on most families (devices reached on the network):

| Member | Type | Format or values | Meaning |
|---|---|---|---|
| `fw_id` | string | 32 hexadecimal characters | firmware identifier |
| `ip` | string | IPv4 | address |
| `ssid` | string | base64 of UTF-8 | Wi-Fi network |
| `region` | string | IANA zone (`Europe/Paris`), sometimes a short code or empty | time zone |
| `time_diff` | integer, minutes | -600 to 720 | offset from UTC |
| `lang` | string | `""`, `de_DE`, `en_US`, `it_IT`, `zh_TW` | language of the app |
| `latitude`, `longitude` | integer | | location set in the app, in ten-thousandths of a degree; personal data, never logged or exposed |
| `has_set_location_info` | boolean | | location set |
| `device_on` | boolean | | output on or off (plugs, sockets, switches, bulbs; absent on chimes, hubs, sensors, vacuums and locks) |
| `on_time` | integer, seconds | 0 to 936 394 | time since the output was turned on |
| `overheated` | boolean | | the device is too hot |

Members by component, carried by `get_device_info` (component in
parentheses; the meaning of each is in the device documents):

- output and power: `device_on`, `on_time`, `default_states` (`default_states`),
  `overheat_status` (`overheat_protection`), `overcurrent_status`
  (`current_protection`), `power_protection_status`, `protection_power`,
  `protection_enabled` (`power_protection`), `charging_status`
  (`charging_protection`), `auto_off_status`, `auto_off_remain_time`
  (`auto_off`), `led_off` (chime);
- lighting: `brightness` (`brightness`), `hue`, `saturation` (`color`),
  `color_temp`, `color_temp_range` (`color_temperature`),
  `dynamic_light_effect_enable`, `dynamic_light_effect_id`
  (`light_effect`), `lighting_effect` (`light_strip_lighting_effect`),
  `segment_effect` (`segment_effect`), `music_rhythm_enable`,
  `music_rhythm_mode` (`music_rhythm`), `auto_biorhythm_light_enable`,
  `auto_biorhythm_light_id`, `preset_state[]` (`preset`),
  `gradually_on_mode`, `gradually_off_mode`, `fade_on_time`,
  `fade_off_time`, `max_fade_on_time`, `max_fade_off_time` (dimmers);
- fan control (KS240): `fan_speed_level`, `fan_sleep_mode_on`
  (`fan_control`);
- hubs: `in_alarm`, `in_alarm_source` (`alarm`), `subg_phyid`;
- children: `parent_device_id`, `original_device_id`, `category`,
  `position`, `slot_number`, `bind_count`, `status`, `hidden`,
  `lastOnboardingTimestamp`, `status_follow_edge`, `is_usb`;
- battery children: `at_low_battery`, `is_low`, `accessory_at_low_battery`
  (`battery_detect`), `jamming_rssi`, `jamming_signal_level`,
  `report_interval` (`report_mode`);
- sensors: `detected` (motion), `open` (contact), `water_leak_status`
  (leak), `current_temp`, `current_temp_exception`, `temp_unit`
  (`temperature`), `current_humidity`, `current_humidity_exception`
  (`humidity`), `temp_humidity_notification`, `trigger_timestamp`;
- valves: `target_temp`, `min_control_temp`, `max_control_temp`,
  `temp_offset` (`temp_control`), `frost_protection_on`
  (`frost_protection`), `child_protection` (`child_protection`),
  `boost_temp`, `boost_time`, `boost_remain_time`, `default_boost_temp`,
  `default_boost_time` (`boost_mode`), `hold_on`, `hold_on_time`,
  `hold_on_remain_time`, `default_hold_on_time` (`holdon_mode`),
  `trv_states[]`, `humidity_offset`;
- vacuums and locks: see [robot-vacuums.md](../devices/robot-vacuums.md)
  and [locks.md](../devices/locks.md).

Unconfirmed: the component behind some of these members (the pairing
above follows the names); a device that announces one without the other
would settle it.

The write counterpart is `set_device_info`, which takes any subset of the
writable members: `device_on`, `nickname` (base64), `brightness`, `hue`,
`saturation`, `color_temp`, the valve members (`target_temp`,
`temp_offset`, `frost_protection_on`, `child_protection`), and others per
family. It answers `error_code` 0 on success.

### get_device_usage (component `device` version 2)

| Member | Type | Meaning |
|---|---|---|
| `time_usage.today`, `time_usage.past7`, `time_usage.past30` | integer, minutes | time the output was on today, over 7 and over 30 days |
| `power_usage.today`, `power_usage.past7`, `power_usage.past30` | integer, Wh | energy used (devices with energy monitoring) |
| `power_usage.today_mwh`, `past7_mwh`, `past30_mwh` | integer, mWh | the same in mWh, on recent firmware |
| `saved_power.today`, `past7`, `past30` and the `_mwh` variants | integer | energy saved by schedules and automations, as computed by the device |

- Devices with `device` version 1 (P100 firmware 1.1.3, vacuums, the DL110
  lock) do not answer it.
- Some devices answer an empty object, and others `-1001`.
- Unconfirmed: the unit of `saved_power`; values far above the energy used
  were seen.

### Clock (component `time`)

`get_device_time` answers `timestamp` (integer, epoch seconds),
`time_diff` (integer, minutes from UTC, -600 to 720) and `region` (IANA
zone, sometimes a short code or empty). `set_device_time` takes
`{"timestamp": <epoch seconds>, "time_diff": <minutes>, "region": "<IANA zone>"}`.
Some children answer `-1001`. Component
`device_local_time` has no method of its own (Unconfirmed: what it
changes). The integration reads `get_device_time` of a hub hourly
(`SMART_TIME`: clock offset sensor, hub time of the trigger log poller)
and of the chime at every refresh (`CHIME_TIME`: device time sensor), and
sends `set_device_time` to a hub with `time_diff` and `region` as last
read (clock button and `time_sync` option): **Implemented** for hubs and
the chime.

### Firmware (component `firmware`)

| Request | Members | Meaning |
|---|---|---|
| `get_latest_fw` | `fw_ver` (string), `fw_size` (integer, bytes, 0 when none), `need_to_upgrade` (boolean), `type` (integer 0 to 3), `release_date` (string), `release_note` (string), `hw_id`, `oem_id` (string, empty when none) | the firmware the vendor cloud offers; `type` 0 when there is none, any other value when a firmware is offered (Unconfirmed: what tells 1, 2 and 3 apart) |
| `get_fw_download_state` | `status` (integer: 0 idle, 2 downloading, 3 flashing, 4 seen once, negative = error), `download_progress` (integer, %), `reboot_time` (integer, seconds, 5 or 10), `upgrade_time` (integer, seconds), `auto_upgrade` (boolean), `cloud_cache_seconds` (children), `upgrade_begin_time` (DL110 lock) | progress of an update (Unconfirmed: meaning of status 4) |
| `get_auto_update_info` | `enable` (boolean), `time` (integer, minutes after midnight, 180 to 900), `random_range` (integer, minutes, 120) | automatic updates at night; version 2 |
| `set_auto_update_info` | the whole object `{enable, time, random_range}` | |
| `fw_download` | none | download and install the offered firmware |

- `firmware` version 2 adds `get_auto_update_info`; children answer `-1001`
  to it.
- The integration reads `get_latest_fw` daily (`SMART_LATEST_FW` of
  `client/catalog.py`) for hubs, their children and the chime, and
  `get_fw_download_state` hourly for hubs and children
  (`SMART_FW_DOWNLOAD`) and at every refresh for the chime
  (`CHIME_FW_DOWNLOAD`), shown by the firmware entity of
  `custom_components/tapo_kasa/update.py`, which installs with
  `fw_download` on hubs and their children: **Implemented** for hubs and
  children, **Partially implemented** for the chime (no installation is
  offered). `get_auto_update_info` (`SMART_AUTO_UPDATE`) of hubs and the
  chime is the switch `auto_update`, written with `set_auto_update_info`.

### Wi-Fi (component `wireless`)

`get_wireless_scan_info` takes `{"start_index": 0}` and answers a page of
the networks in range:

| Member | Type | Values seen |
|---|---|---|
| `ap_list[].ssid` | string, base64 | |
| `ap_list[].bssid` | string, 12 hexadecimal characters | |
| `ap_list[].key_type` | string | `none`, `wpa_psk`, `wpa2_psk`, `wpa3_sae` |
| `ap_list[].cipher_type` | integer | 0 to 2 |
| `ap_list[].signal_level` | integer | 1 to 3 |
| `ap_list[].channel` | integer | 0 |
| `wep_supported` | boolean | |
| `start_index`, `sum` | integer | first item, total count (0 to 29) |

Some firmware answers only part of the list in the first page (seen: a
first page shorter than `sum`); a client reads the following pages with
`start_index`.

### Cloud (component `cloud_connect`)

`get_connect_cloud_state` answers `status` (integer, -1001 to 2 seen): the
state of the connection to the vendor cloud, `status` 0 when the device is
connected to the vendor cloud, any other value when it is not. Unconfirmed:
what each value other than 0 tells; reading it with the cloud reachable and
then blocked would give them. The integration reads it hourly
(`SMART_CLOUD`) for hubs, their children and the chime, and shows `status` 0
as connected (binary sensor `cloud_connection`). Component `iot_cloud`
(binding to the account) has no read method.

### Settings carried over (component `inherit`)

`get_inherit_info` answers `{"inherit_status": <boolean>}`, or success
without `result` on several hubs, bulbs and vacuums: whether the settings of
a replaced device were carried over. Unconfirmed: any use beyond the setup
in the app.

### Schedules (component `schedule`)

`get_schedule_rules` takes `{"start_index": 0, "schedule_mode": ""}` and
answers a page of rules:

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `enable` | boolean | | schedules on as a whole |
| `schedule_rule_max_count` | integer | 16 to 32 | most rules |
| `start_index`, `sum` | integer | | paging |
| `rule_list[].id` | string | `S1` to `S4` | rule identifier |
| `rule_list[].enable` | boolean | | rule on |
| `rule_list[].mode` | string | `repeat` | repeating rule (Unconfirmed: value of a one-off rule) |
| `rule_list[].week_day` | integer, bit field | 62, 127 | days (127 = every day) |
| `rule_list[].s_type` | string | `normal`, `sunset` | start at a time or at sunrise or sunset |
| `rule_list[].s_min` | integer, minutes after midnight | 330 to 1350 | start time |
| `rule_list[].time_offset` | integer, minutes | -30 to 0 | offset from sunrise or sunset |
| `rule_list[].e_type`, `e_action`, `e_min` | string, string, integer | `normal`, `none`, 0 | end of a time span (Unconfirmed) |
| `rule_list[].day`, `month`, `year` | integer | | date of a one-off rule or of the creation |
| `rule_list[].desired_states` | object | `on`, `brightness`, `color_temp`, `hue`, `saturation`, `auto`, `transition_period` (ms, 0 to 1 800 000) | state applied (version 2) |
| `rule_list[].clean_attr` | object | `suction`, `cistern`, `clean_number`, `clean_mode`, `clean_order` | cleaning settings (version 3, vacuums) |
| `rule_list[].invalid` | integer | 0 | |
| `rule_list[].start_remind`, `cancel`, `alarm_min` | boolean, boolean, integer | | vacuums |

`get_next_event` takes `{"start_index": 0}` and answers the next scheduled
action: `id` (rule id, or `"0"`), `type` (integer 0 or 1), `s_time` and
`e_time` (epoch seconds, 0 when none), `action` (integer, -1 seen) and, on
version 2, `desired_states`. Some devices answer an empty object when no
action is due; the version 3 devices (vacuums) always did.

| Version | Changes |
|---|---|
| 1 | rules without `desired_states` |
| 2 | `desired_states` in rules and in `get_next_event` |
| 3 | `clean_attr` and the vacuum members; `get_next_event` empty |

### Countdown (component `countdown`)

`get_countdown_rules` answers `enable`, `countdown_rule_max_count` (1) and
`rule_list[]` with `id` (`C1`), `enable`, `delay` (integer, seconds, 120 to
300 seen), `remain` (integer, seconds) and `desired_states.on` (boolean):
turn the output on or off after a delay. The only version 1 device seen
(P100 firmware 1.1.3) had no rule, so its item members are unknown; version
2 has the item members above.

### Away mode (component `antitheft`)

`get_antitheft_rules` answers `enable`, `antitheft_rule_max_count` (1) and
`rule_list[]` (empty on every device seen): random switching while away.
Unconfirmed: the item members.

### Status LED (component `led`)

| Member | Type | Values seen | Meaning |
|---|---|---|---|
| `led_rule` | string | `always`, `never`, `night_mode`, `auto`, `toggle` | when the LED is lit |
| `led_status` | boolean | | LED lit now |
| `night_mode.night_mode_type` | string | `sunrise_sunset`, `custom` | how the night is defined |
| `night_mode.start_time`, `night_mode.end_time` | integer, minutes after midnight | 989 to 1320, 305 to 538 | night span |
| `night_mode.sunrise_offset`, `night_mode.sunset_offset` | integer, minutes | 0 to 62 | offsets (versions 1 and 2) |
| `bri_config.bri_type`, `bri_config.overall_bri` | string, integer | `overall`, 50 | LED brightness (some devices) |

`set_led_info` takes the whole object read, with `led_rule` changed (the
select `led_mode` of hubs reads `get_led_info` hourly, `SMART_LED`, and
writes it that way: **Implemented** for hubs).
Version 3 (HS200 5.26, HS220 3.26) drops `sunrise_offset` and
`sunset_offset` from `night_mode`. The answer set of the chime has no
`get_led_info`: the chime reports `led_off` in `get_device_info` and takes
`set_led_off` `{"led_off": 0|1}` (switch `led` of
`custom_components/tapo_kasa/switch.py`: **Implemented** for the chime and
for battery switches, whose `led_off` the hub lists).

### Restart

`device_reboot` takes `{"delay": <seconds>}`. The integration sends it to
hubs and the chime, and relayed to sub-GHz children, with a delay of 1 s
(button `restart` of `custom_components/tapo_kasa/button.py`):
**Implemented** for hubs, children and the chime.

### Matter (component `matter`)

`get_matter_setup_info` answers `setup_code` (string of 11 digits) and
`setup_payload` (string, `MT:` payload of the QR code) on versions 2 and 3.
Version 1 (S505, TP15, TP25) answers neither. Unconfirmed: other members.

### HomeKit (component `homekit`)

`get_homekit_info` answers, on version 2, `mfi_setup_code` (setup code),
`mfi_setup_id` (4 characters), `mfi_token_token` (base64) and
`mfi_token_uuid` (UUID). Version 1 (P300 firmware 1.0.7) answers none of
them.

### Error codes of the general methods

| Code | Meaning |
|---|---|
| `0` | success |
| `-1001` | method not supported in this context (children for `get_device_time`, `get_auto_update_info`, `qs_component_nego`) |
| `-1002` | unknown method |
| `-1008` | wrong parameters |

The full list is in [protocols/requests.md](../protocols/requests.md).

## Components by group

Each table gives, per component, the versions seen, the families that
announce it (without the `SMART.` prefix), the methods it brings or the
`get_device_info` members that carry its state, and what the versions
change. "None known" means that no method of the component was seen
answered: its state may be in `get_device_info`, or its methods are those
of the Tapo app that no capture shows. "Children of strips" marks the
sockets and sub-devices of power strips and of the KS240, which list their
components without versions.

### Identity, system and setup

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `account` | 1 (and children of strips) | KASAENERGY, KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOPLUG, TAPOSENSOR, TAPOSWITCH | none known | binding to an account (Unconfirmed) |
| `ble_whole_setup` | 1 | TAPOROBOVAC | none known | setup over Bluetooth |
| `dev_log` | 1 | TAPOROBOVAC | none known | upload of the device log (Unconfirmed) |
| `device` | 1, 2 (and children of strips) | KASAENERGY, KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOLOCK, TAPOPLUG, TAPOROBOVAC, TAPOSENSOR, TAPOSWITCH | `get_device_info`, `set_device_info`; `get_device_usage` (version 2) | version 2 adds `get_device_usage`; version 1 on the P100 firmware 1.1.3, the vacuums and the DL110 lock |
| `device_local_time` | 1 (and children of strips) | KASAENERGY, KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOPLUG, TAPOROBOVAC, TAPOSENSOR, TAPOSWITCH | none known | Unconfirmed: what it changes |
| `firmware` | 1, 2 (and children of strips) | KASAENERGY, KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOLOCK, TAPOPLUG, TAPOROBOVAC, TAPOSENSOR, TAPOSWITCH | `get_latest_fw`, `get_fw_download_state`, `fw_download`; `get_auto_update_info`, `set_auto_update_info` (version 2) | version 2 adds the automatic update settings; children answer `-1001` to them |
| `inherit` | 1 | KASAHUB, KASASWITCH, TAPOBULB, TAPOHUB, TAPOPLUG, TAPOROBOVAC, TAPOSWITCH | `get_inherit_info` | `inherit_status`, or success without `result` |
| `migrate` | 1 | KASAHUB | none known | Unconfirmed: moving the children to another hub |
| `quick_setup` | 1, 3 (and children of strips) | KASAENERGY, KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOLOCK, TAPOPLUG, TAPOROBOVAC, TAPOSENSOR, TAPOSWITCH | `qs_component_nego`, `set_qs_info` | version 3 adds `extra_info.is_klap` to `qs_component_nego`; `set_qs_info` takes `account` `{username, password}` (both Base64 of UTF-8) and `time` (the object `get_device_time` answers), and to join a Wi-Fi network `wireless` `{ssid, password, key_type}` (network name and key in Base64) |
| `satellite_check` | 1 | TAPOSWITCH | none known | Unconfirmed |
| `sunrise_sunset` | 1 (and children of strips) | KASAENERGY, KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOPLUG, TAPOSWITCH | none known | sunrise and sunset times from the location, used by `s_type` `sunset` in schedules and by the LED night mode (Unconfirmed: by its name) |
| `synchronize` | 1 (and children of strips) | KASAENERGY, KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOPLUG, TAPOSENSOR, TAPOSWITCH | none known | Unconfirmed: what it synchronises |
| `time` | 1 (and children of strips) | KASAENERGY, KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOLOCK, TAPOPLUG, TAPOROBOVAC, TAPOSENSOR, TAPOSWITCH | `get_device_time`, `set_device_time` |  |

### Network, cloud, pairing and transport

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `bccp` | 1 | TAPOBULB, TAPOPLUG | none known | Unconfirmed |
| `cloud_connect` | 1 (and children of strips) | KASAENERGY, KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOPLUG, TAPOSENSOR, TAPOSWITCH | `get_connect_cloud_state` | `status` integer |
| `homekit` | 1, 2 | KASAPLUG, KASASWITCH, TAPOBULB, TAPOPLUG | `get_homekit_info` | version 2 answers the `mfi_*` members, version 1 none |
| `iot_cloud` | 1 (and children of strips) | KASAENERGY, KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOLOCK, TAPOPLUG, TAPOROBOVAC, TAPOSENSOR, TAPOSWITCH | none known | cloud binding |
| `localSmart` | 1, 2 (and children of strips) | KASAHUB, KASASWITCH, TAPOBULB, TAPOHUB, TAPOPLUG, TAPOSENSOR, TAPOSWITCH | none known | Unconfirmed: local automations between devices |
| `matter` | 1, 2, 3 | KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOHUB, TAPOPLUG, TAPOROBOVAC, TAPOSWITCH | `get_matter_setup_info` | versions 2 and 3 answer `setup_code` and `setup_payload`, version 1 neither |
| `noc` | 1 | KASAHUB, KASAPLUG, TAPOPLUG, TAPOSWITCH | none known | Unconfirmed: an operational certificate, as the `noc` flag of the TPAP announcement |
| `tpap` | 1 | KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOPLUG, TAPOSWITCH | none | the device offers the TPAP login, see [protocols/tpap.md](../protocols/tpap.md) |
| `wireless` | 1 | KASAHUB, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOHUB, TAPOLOCK, TAPOPLUG, TAPOROBOVAC, TAPOSWITCH | `get_wireless_scan_info` `{start_index}` | paged; the first page may be short |

### Output, timers and protection

Device behaviour: [plugs-and-switches.md](../devices/plugs-and-switches.md).

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `antitheft` | 1 (and children of strips) | KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOPLUG, TAPOSWITCH | `get_antitheft_rules`; writes Unconfirmed | one rule at most |
| `auto_light_control` | 1 (and children of strips) | TAPOBULB, TAPOPLUG | none known | Unconfirmed |
| `auto_off` | 2 (and children of strips) | KASAPLUG, KASASWITCH, TAPOPLUG, TAPOSWITCH | `get_auto_off_config`; `get_device_info.auto_off_status`, `auto_off_remain_time` | `enable`, `delay_min` (minutes, 20 to 120 seen); `set_auto_off_config` `{enable, delay_min}` writes it, both members sent together |
| `charging_protection` | 2 (and children of strips) | KASAPLUG, TAPOPLUG | `get_device_info.charging_status` | `normal` seen; Unconfirmed: other members |
| `countdown` | 1, 2 (and children of strips) | KASAENERGY, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOPLUG, TAPOSWITCH | `get_countdown_rules`; writes Unconfirmed | one rule `C1`: `delay`, `remain`, `desired_states.on` |
| `current_protection` | 1 (and children of strips) | KASAPLUG, TAPOPLUG, TAPOSWITCH | `get_device_info.overcurrent_status` | `normal` seen |
| `default_states` | 1 (and children of strips) | KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOPLUG, TAPOSWITCH | `get_device_info.default_states`; `set_device_info` | state after a power cut: `re_power_type` `always_on`, `always_off`, `last_states`; `type` `last_states` or `custom` with `state` |
| `delay_action` | 1, 2 | KASASWITCH, TAPOSWITCH | none known | Unconfirmed |
| `led` | 1, 2, 3 | KASAHUB, KASAPLUG, KASASWITCH, TAPOCHIME, TAPOHUB, TAPOPLUG, TAPOSWITCH | `get_led_info`, `set_led_info` | version 3 drops `sunrise_offset` and `sunset_offset` |
| `overheat_protection` | 1 (and children of strips) | KASAPLUG, KASASWITCH, TAPOBULB, TAPOPLUG, TAPOSWITCH | `get_device_info.overheat_status`, `overheated` | `normal` seen; Unconfirmed: other values |
| `power_protection` | 1 (and children of strips) | KASAPLUG, TAPOPLUG | `get_protection_power`, `get_max_power`; `get_device_info.power_protection_status` | `enabled`, `protection_power` (W, 0 to 2960); `max_power` (W, 1363 to 3981) |
| `schedule` | 1, 2, 3 (and children of strips) | KASAENERGY, KASAPLUG, KASASWITCH, TAPOBULB, TAPOCHIME, TAPOPLUG, TAPOROBOVAC, TAPOSWITCH | `get_schedule_rules` `{start_index, schedule_mode}`, `get_next_event` `{start_index}`; writes Unconfirmed | version 2 adds `desired_states`, version 3 the vacuum members |
| `smart_switch` | 1 | KASASWITCH | `get_device_info.smart_switch_state` | Unconfirmed: meaning |

### Energy

Device behaviour: [plugs-and-switches.md](../devices/plugs-and-switches.md).

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `energy_monitoring` | 1, 2 (and children of strips) | KASAPLUG, TAPOPLUG, TAPOSWITCH | `get_energy_usage`; version 2 adds `get_current_power`, `get_emeter_data`, `get_emeter_vgain_igain`, `get_electricity_price_config` | version 1 has the history lists (`past24h`, `past7d`, `past30d`, `past1y`); version 2 has the `_mwh` totals and `electricity_charge` |
| `energy_unit` | 1 | KASAPLUG, TAPOPLUG | none known | Unconfirmed |
| `realtime_emeter` | 1 | KASAPLUG, TAPOPLUG | none known | Unconfirmed: whether it stands behind `get_emeter_data` |

### Lighting

Device behaviour: [lighting.md](../devices/lighting.md).

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `auto_light` | 1, 3 | TAPOBULB | `get_auto_light_info` | version 1: `enable`, `mode` (`light_track`); the version 3 devices answered no `get_auto_light_info` |
| `brightness` | 1 (and children of strips) | KASASWITCH, TAPOBULB, TAPOPLUG, TAPOSWITCH | `get_device_info.brightness`; `set_device_info` | 1 to 100 |
| `bulb_quick_control` | 1 | TAPOBULB | none known | Unconfirmed |
| `color` | 1 | TAPOBULB | `get_device_info.hue`, `saturation`; `set_device_info` | hue 0 to 360, saturation 0 to 100 |
| `color_temperature` | 1 | TAPOBULB | `get_device_info.color_temp`, `color_temp_range`; `set_device_info` | kelvin; 0 seen while a colour is set (Unconfirmed: meaning) |
| `dimmer_calibration` | 1, 2 (and children of strips) | KASASWITCH, TAPOPLUG, TAPOSWITCH | none known | Unconfirmed |
| `dimmer_custom_action` | 1 | KASASWITCH, TAPOSWITCH | none known | Unconfirmed |
| `light_effect` | 1 | TAPOBULB | `get_dynamic_light_effect_rules`; `get_device_info.dynamic_light_effect_enable`, `dynamic_light_effect_id` | two rules `L1`, `L2` |
| `light_strip` | 1 | TAPOBULB | none known | marks a light strip |
| `light_strip_lighting_effect` | 1, 2 | TAPOBULB | `get_lighting_effect`; `get_device_info.lighting_effect` | version 2 adds `display_colors[]`, `run_time`, `segments`, `trans_sequence` |
| `music_rhythm` | 2, 3 | TAPOBULB | `get_device_info.music_rhythm_enable`, `music_rhythm_mode` | no method known |
| `music_rhythm_bulb` | 4 | TAPOBULB | none known |  |
| `music_rhythm_v2` | 4 | TAPOBULB | none known |  |
| `on_off_gradually` | 1, 2, 3, 4 (and children of strips) | KASASWITCH, TAPOBULB, TAPOPLUG, TAPOSWITCH | `get_on_off_gradually_info` | version 1: `enable`; versions 2 and 3: `on_state` and `off_state` `{enable, duration, max_duration}`; version 4 adds `change_state.enable` |
| `preset` | 1, 3 (and children of strips) | KASASWITCH, TAPOBULB, TAPOPLUG, TAPOSWITCH | `get_preset_rules`; `get_device_info.preset_state[]` | version 1: `brightness[]` (5 levels); version 3: paged `states[]` with colour and `lighting_effect` |
| `segment` | 1 | TAPOBULB | `get_device_segment` | `segment` (number of segments, 50 seen) |
| `segment_effect` | 1, 2 | TAPOBULB | `get_segment_effect_rule`; `get_device_info.segment_effect` |  |

### Fan control

Device behaviour: [plugs-and-switches.md](../devices/plugs-and-switches.md).

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `fan_control` | 1 (and children of strips) | KASASWITCH | `get_device_info.fan_speed_level`, `fan_sleep_mode_on`; `set_device_info` | KS240 fan socket; levels 1 to 4, written with `device_on` true; level 0 is the output off (`device_on` false) |

### Hubs, strips and children

Device behaviour: [hubs.md](../devices/hubs.md).

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `alarm` | 1 | KASAHUB, TAPOHUB | `get_support_alarm_type_list`, `get_alarm_configure`, `set_alarm_configure`, `play_alarm`, `stop_alarm` | siren of the hub |
| `alarm_logs` | 1 | KASAHUB, TAPOHUB | Unconfirmed: `get_alarm_triggers` | never answered in the sets seen |
| `child_device` | 1, 2 | KASAHUB, KASAPLUG, KASASWITCH, TAPOHUB, TAPOPLUG | `get_child_device_list` `{start_index}`, `get_child_device_component_list` `{start_index}` | version 1 on hubs, version 2 on strips and the KS240 |
| `child_inherit` | 1 | KASAHUB, TAPOHUB | none known | Unconfirmed |
| `child_quick_setup` | 1 | KASAHUB, TAPOHUB | `get_support_child_device_category`, `begin_scanning_child_device`, `get_scan_child_device_list`, `add_child_device_list`, `remove_child_device_list` | pairing of sub-GHz children |
| `chime` | 1, 2 | KASAHUB, TAPOHUB | none known | doorbell chime function of the hub (Unconfirmed) |
| `control_child` | 1, 2 | KASAHUB, KASAPLUG, KASASWITCH, TAPOHUB, TAPOPLUG | `control_child` `{device_id, requestData}` | relay to one child; answer under `responseData` |
| `device_load` | 1 | KASAHUB, TAPOHUB | `get_device_load_info` | `cur_load_num`, `max_load_num` (64), `load_level`, `total_memory`, `used_memory` |
| `support_presence_sensor` | 1 | KASAHUB | none known | Unconfirmed: support for a presence sensor child |

### Sensors and buttons

Device behaviour: [hub-children.md](../devices/hub-children.md).

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `battery_detect` | 1 | KASAENERGY, TAPOSENSOR, TAPOSWITCH | `get_device_info.at_low_battery` |  |
| `comfort_humidity` | 1 | KASAENERGY, TAPOSENSOR | none known | Unconfirmed: comfort range of the app |
| `comfort_temperature` | 1 | KASAENERGY, TAPOSENSOR | none known | Unconfirmed: comfort range of the app |
| `double_click` | 1 | TAPOSENSOR | `get_double_click_info`; `set_double_click_info` (Unconfirmed) | `enable` |
| `humidity` | 1, 2 | KASAENERGY, TAPOSENSOR | `get_device_info.current_humidity`, `current_humidity_exception` | version 2 on the KE110 |
| `report_mode` | 1 | KASAENERGY, TAPOSENSOR | `get_device_info.report_interval` | seconds, 8 to 60 seen |
| `sensitivity` | 1 | TAPOSENSOR | none known | Unconfirmed: detection sensitivity |
| `sensor_alarm` | 1 | TAPOSENSOR | none known | Unconfirmed |
| `temp_humidity_record` | 1 | KASAENERGY, TAPOSENSOR | `get_temp_humidity_records` | 96 values per day (every 15 minutes), tenths of a degree and percent, -1000 for no value |
| `temperature` | 1 | KASAENERGY, TAPOSENSOR | `get_device_info.current_temp`, `current_temp_exception`, `temp_unit`; `set_temperature_unit` `{temp_unit}` |  |
| `trigger_log` | 1 | TAPOSENSOR, TAPOSWITCH | `get_trigger_logs` `{page_size, start_id}` | event history: `logs[]` `{id, eventId, event, timestamp, params}` |

### Thermostatic valves

Device behaviour: [hub-children.md](../devices/hub-children.md).

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `boost_mode` | 2 | KASAENERGY | `get_device_info.boost_temp`, `boost_time`, `boost_remain_time`, `default_boost_temp`, `default_boost_time` |  |
| `child_protection` | 1 | KASAENERGY | `get_device_info.child_protection`; `set_device_info` |  |
| `early_start` | 1 | KASAENERGY | none known | Unconfirmed |
| `frost_protection` | 1 | KASAENERGY | `get_device_info.frost_protection_on`; `set_device_info` |  |
| `holdon_mode` | 2 | KASAENERGY | `get_device_info.hold_on`, `hold_on_time`, `hold_on_remain_time`, `default_hold_on_time` |  |
| `night_mode` | 1 | KASAENERGY | none known | Unconfirmed |
| `progress_calibration` | 1 | KASAENERGY | none known | Unconfirmed: valve calibration |
| `remove_scale` | 1 | KASAENERGY | none known | Unconfirmed: anti-scale run of the valve |
| `screen_setting` | 1 | KASAENERGY | none known | Unconfirmed: display of the KE110 |
| `shutdown_mode` | 1, 2 | KASAENERGY | none known | Unconfirmed |
| `smart_control_schedule` | 1, 2 | KASAENERGY | `get_sc_schedule_info`, `get_sc_schedule_rules` `{start_index, schedule_mode}`; `set_sc_schedule_info`, `edit_sc_schedule_rule` | heating schedule in day segments |
| `temp_control` | 1, 2 | KASAENERGY | `get_device_info.target_temp`, `min_control_temp`, `max_control_temp`, `temp_offset`; `set_device_info` |  |
| `temp_record` | 1 | KASAENERGY | `get_temperature_records` | `temp_data[]`, 96 values |
| `temperature_correction` | 1 | KASAENERGY | `get_temperature_correction`, `set_temperature_correction` | `offset`, `use_other_temp_sensor`, `temp_sensor_device_id` |
| `trv_multi_mode` | 1 | KASAENERGY | none known | Unconfirmed |
| `window_open_detect` | 2, 4 | KASAENERGY | none known | Unconfirmed |

### Robot vacuums

Device behaviour: [robot-vacuums.md](../devices/robot-vacuums.md).

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `auto_change_map` | -1, 2 | TAPOROBOVAC | `getAutoChangeMap` | `ver_code` -1 on the RV20 Max Plus |
| `battery` | 1 | TAPOLOCK, TAPOROBOVAC | `getBatteryInfo` | also on the DL110 lock |
| `button_and_led` | 1 | TAPOROBOVAC | `getChildLockInfo` |  |
| `carpet_area` | 1 | TAPOROBOVAC | `getCarpetClean` |  |
| `charge_pose_clean` | 1 | TAPOROBOVAC | none known |  |
| `clean` | 3 | TAPOROBOVAC | `getVacStatus`, `getCleanStatus`, `getCleanInfo`, `getCleanAttr`, `getCleanRecords`, `getAreaUnit` |  |
| `clean_angle` | 1 | TAPOROBOVAC | none known |  |
| `clean_percent` | 1 | TAPOROBOVAC | `getCleanInfo.clean_percent` |  |
| `consumables` | 2 | TAPOROBOVAC | `getConsumablesInfo` |  |
| `continue_breakpoint_sweep` | 1 | TAPOROBOVAC | none known | resume after charging |
| `direction_control` | 1 | TAPOROBOVAC | none known | manual drive |
| `do_not_disturb` | 1 | TAPOROBOVAC | `getDoNotDisturb` |  |
| `dust_bucket` | 1 | TAPOROBOVAC | `getDustCollectionInfo`, `getAutoDustCollection` |  |
| `furniture` | 1 | TAPOROBOVAC | `getMapData.furniture_list` |  |
| `goto_point` | 1 | TAPOROBOVAC | none known |  |
| `map` | 2 | TAPOROBOVAC | `getMapInfo`, `getMapData` |  |
| `map_cloud_backup` | 1 | TAPOROBOVAC | none known |  |
| `map_lock` | 1 | TAPOROBOVAC | `getMapInfo.map_list[].map_locked` |  |
| `mop` | 1 | TAPOROBOVAC | `getMopState` |  |
| `no_pose_config` | 1 | TAPOROBOVAC | none known |  |
| `speaker` | 1, 3 | TAPOLOCK, TAPOROBOVAC | `getVolume`, `getCurrentVoiceLanguage` | version 3 on vacuums, version 1 on the DL110 lock (methods unknown there) |

### Locks

Device behaviour: [locks.md](../devices/locks.md).

| Component | Versions | Families | Methods and members | Notes |
|---|---|---|---|---|
| `calibration` | 1 | TAPOLOCK | unknown |  |
| `digital_code` | 1 | TAPOLOCK | unknown |  |
| `doorbell` | 1 | TAPOLOCK | unknown |  |
| `emergency_code` | 1 | TAPOLOCK | unknown |  |
| `finger` | 1 | TAPOLOCK | unknown |  |
| `lock` | 1 | TAPOLOCK | unknown |  |
| `lock_status` | 1 | TAPOLOCK | `get_device_info.lock_status` |  |
| `record` | 1 | TAPOLOCK | unknown |  |
| `security_settings` | 1 | TAPOLOCK | unknown |  |
| `user_management` | 1 | TAPOLOCK | unknown |  |

## Main members of the component methods

The methods of the general components are described in
[General methods](#general-methods); those of the vacuums and locks in
[robot-vacuums.md](../devices/robot-vacuums.md) and
[locks.md](../devices/locks.md). The others:

### Energy (`energy_monitoring`)

| Request | Members | Notes |
|---|---|---|
| `get_energy_usage` | `today_energy`, `month_energy` (integer, Wh), `today_runtime`, `month_runtime` (integer, minutes), `current_power` (integer, mW), `local_time` (text) | all versions |
| `get_energy_usage`, version 1 | `past24h[24]` (Wh per hour), `past7d[7][24]` (Wh per hour over 7 days), `past30d[30]` (Wh per day), `past1y[12]` (Wh per month) | P110 firmware 1.0.7 |
| `get_energy_usage`, version 2 | `today_energy_mwh`, `month_energy_mwh` (integer, mWh), `electricity_charge[3]` (integer) | Unconfirmed: the three items of `electricity_charge` and their currency unit |
| `get_current_power` | `current_power` (integer, W) | W here, mW in `get_energy_usage` (0 to 124 and 0 to 124 261 seen) |
| `get_emeter_data` | `power_mw` (mW), `voltage_mv` (mV), `current_ma` (mA), `energy_wh` (Wh), `energy_mwh` (mWh) | instant readings |
| `get_emeter_vgain_igain` | `vgain`, `igain` (integer); strips: `data[]` `{slot_id, vgain, igain}` | calibration factors of the meter |
| `get_electricity_price_config` | `type` (`constant`), `constant_price` (integer), `time_of_use_config.summer` and `.winter` `{onpeak, midpeak, offpeak, period[4], weekday_config[24], weekend_config[24]}` | price set in the app (Unconfirmed: unit of the prices) |

### Lighting

| Request | Members |
|---|---|
| `get_dynamic_light_effect_rules` (`light_effect`) | `enable`, `max_count` (2), `start_index`, `sum`, `rule_list[]` `{id ("L1", "L2"), scene_name (base64), change_mode ("bln", "direct"), change_time (ms, 1000 to 3000), color_status_list[] (lists of 4 integers, 0 to 2700 seen; Unconfirmed: hue, saturation, brightness and colour temperature)}` |
| `get_lighting_effect` (`light_strip_lighting_effect`) | `id`, `name` (`Sunrise`, `Sunset`, `Aurora`...), `enable` (0 or 1), `type` (`sequence`, `pulse`), `brightness` (0 to 100), `custom` (0 or 1), `display_colors[]` ([hue, saturation, brightness]), `sequence[]` ([hue, saturation, brightness]), `duration` (0 to 600), `transition` (ms, 400 to 60 000), `spread` (1 to 16), `direction` (1 to 4), `expansion_strategy` (0 to 2), `repeat_times` (0 or 1), `segment_length`, `segments[]`, `run_time`, `trans_sequence[]` |
| `get_segment_effect_rule` (`segment_effect`) | `id`, `name`, `enable`, `brightness`, `custom`, `display_colors[]` |
| `get_device_segment` (`segment`) | `segment` (integer, 50 seen) |
| `get_auto_light_info` (`auto_light` version 1) | `enable` (boolean), `mode` (`light_track`) |
| `get_on_off_gradually_info` (`on_off_gradually`) | version 1: `enable`; versions 2 to 4: `on_state` and `off_state` `{enable (boolean), duration (1 to 10), max_duration (60)}`; version 4: `change_state.enable` |
| `get_preset_rules` (`preset`) | version 1: `brightness[5]` (1 to 100); version 3: `start_index`, `sum` (7), `states[]` `{brightness, color_temp, hue, saturation, lighting_effect}`, paged: the first page may hold only part of `sum` |

### Hubs and children

| Request | Parameters | Members |
|---|---|---|
| `get_child_device_list` | `{"start_index": n}` | `child_device_list[]` (members per child category, see [hub-children.md](../devices/hub-children.md)), `start_index`, `sum`; pages of 10 on hubs |
| `get_child_device_component_list` | `{"start_index": n}` | `child_component_list[]` `{device_id, component_list[] {id, ver_code}}`, `start_index`, `sum`; not in the same order as `get_child_device_list`: join by `device_id` |
| `get_support_child_device_category` | none | `device_category_list[].category`: `subg.trv`, `subg.trigger`, `subg.plugswitch` |
| `begin_scanning_child_device` | none | starts pairing |
| `get_scan_child_device_list` | `{"scan_list": [...]}`: the `device_category_list` that `get_support_child_device_category` answered, entries `{category}` | `child_device_list[]` `{device_id, category, device_model, name}`, `scan_status` (`scanning`, `idle`), `scan_wait_time` (seconds, 28) |
| `add_child_device_list` | the whole answer of the scan | pairs the children found |
| `remove_child_device_list` | `{"child_device_list": [{"device_id": ...}]}` | unpairs |
| `get_device_load_info` | none | `cur_load_num` (0 to 24), `max_load_num` (64), `load_level` (`light`), `total_memory`, `used_memory` |
| `get_support_alarm_type_list` | none | `alarm_type_list[]`: 19 tone names (`Alarm 1` to `Alarm 5`, `Connection 1`, `Connection 2`, `Doorbell Ring 1` to `Doorbell Ring 10`, `Dripping Tap`, `Phone Ring`) |
| `get_alarm_configure` | none | `type` (tone name), `volume` (`mute`, `low`, `normal`, `high`), `duration` (seconds, 10 to 300 seen) |
| `set_alarm_configure` | the whole object `{type, volume, duration}` | |
| `play_alarm` | `{alarm_type, alarm_volume, alarm_duration}`, each optional | plays the siren (Unconfirmed: that `alarm_duration` 0 plays the tone once, and the behaviour without a duration) |
| `stop_alarm` | none | stops the siren |

### Sensors and valves

| Request | Parameters | Members |
|---|---|---|
| `get_trigger_logs` | `{"page_size": 5, "start_id": 0}` | `logs[]` `{id (sequence number), eventId (UUID), event, timestamp (epoch seconds), params}`, `start_id`, `sum`; events seen: `motion`, `open`, `close`, `keepOpen`, `singleClick`, `doubleClick`, `waterLeak`, `waterDry`, `tooDry` |
| `get_temp_humidity_records` | none | `local_time`, `past24h_temp[96]`, `past24h_humidity[96]`, `past24h_temp_exception[96]`, `past24h_humidity_exception[96]` (tenths of a degree and percent, -1000 = no value), `temp_unit`; valves: `target_temp[96]`, `heating_time`, `deviceState[96]` |
| `get_temperature_records` | none | `temp_data[96]` |
| `get_temperature_correction` | none | `offset`, `use_other_temp_sensor`, `using_other_temp_sensor` (boolean), `temp_sensor_device_id` (child identifier) |
| `get_sc_schedule_info` | none | `enable`, `mode` (`everyday`) |
| `get_sc_schedule_rules` | `{"start_index": 0, "schedule_mode": "everyday"}` | `schedule_mode`, `day_segment` (6), `start_index`, `sum`, `schedule_list[]` `{id ("everyday:everyday"), rule_list[] {start_min, end_min (minutes after midnight), desired_states {target_temp (°C), target_temp_float (tenths), temp_unit, frost_protection_on}}}` |
| `get_double_click_info` | none | `enable` |

## Models per component version

The models that announced each version, from the observed answer sets.
"Not given" marks the sockets and sub-devices of strips, which list their
components without versions.

| Component | Version | Models |
|---|---|---|
| `account` | 1 | D100C, EP25, EP40M, H100, HS200, HS220, KE100, KE110, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S200B, S200D, S210, S220, S500, S500D, S505, S505D, S515D, T100, T110, T300, T310, T315, TP10, TP15, TP25, TS15 |
| `account` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `alarm` | 1 | H100, KH100 |
| `alarm_logs` | 1 | H100, KH100 |
| `antitheft` | 1 | D100C, EP25, EP40M, HS200, HS220, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S210, S220, S500, S500D, S505, S505D, S515D, TP10, TP15, TP25, TS15 |
| `antitheft` | not given | EP40M plug, KS240 dimmer, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `auto_change_map` | -1 | RV20 Max Plus |
| `auto_change_map` | 2 | RV30 Max |
| `auto_light` | 1 | L530, L535, L630, L930 |
| `auto_light` | 3 | L430C, L430P, L530EA |
| `auto_light_control` | 1 | P306 |
| `auto_light_control` | not given | P306 bulb, P306 plug |
| `auto_off` | 2 | EP25, HS200, KP125M, KS205, P105, P110, P110M, P115, P116M, P125M, P210M, P300, P304M, P306, P316M, S500, S505, TP10, TP15, TS15 |
| `auto_off` | not given | P210M plug, P300 plug, P304M plug, P306 plug, P316M plug |
| `battery` | 1 | DL110, RV20 Max Plus, RV30 Max |
| `battery_detect` | 1 | KE100, KE110, S200B, S200D, S210, S220, T100, T110, T300, T310, T315 |
| `bccp` | 1 | L430C, L430P, P116M |
| `ble_whole_setup` | 1 | RV20 Max Plus, RV30 Max |
| `boost_mode` | 2 | KE110 |
| `brightness` | 1 | HS220, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P135, S500D, S505D, S515D |
| `brightness` | not given | KS240 dimmer, P306 bulb |
| `bulb_quick_control` | 1 | L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930 |
| `button_and_led` | 1 | RV20 Max Plus, RV30 Max |
| `calibration` | 1 | DL110 |
| `carpet_area` | 1 | RV20 Max Plus, RV30 Max |
| `charge_pose_clean` | 1 | RV20 Max Plus, RV30 Max |
| `charging_protection` | 2 | EP25, KP125M, P110, P110M, P115, P116M, P210M, P304M, P316M |
| `charging_protection` | not given | P210M plug, P304M plug, P316M plug |
| `child_device` | 1 | H100, KH100 |
| `child_device` | 2 | EP40M, KS240, P210M, P300, P304M, P306, P316M, TP25 |
| `child_inherit` | 1 | H100, KH100 |
| `child_protection` | 1 | KE100, KE110 |
| `child_quick_setup` | 1 | H100, KH100 |
| `chime` | 1 | H100 |
| `chime` | 2 | KH100 |
| `clean` | 3 | RV20 Max Plus, RV30 Max |
| `clean_angle` | 1 | RV20 Max Plus, RV30 Max |
| `clean_percent` | 1 | RV20 Max Plus, RV30 Max |
| `cloud_connect` | 1 | D100C, EP25, EP40M, H100, HS200, HS220, KE100, KE110, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S200B, S200D, S210, S220, S500, S500D, S505, S505D, S515D, T100, T110, T300, T310, T315, TP10, TP15, TP25, TS15 |
| `cloud_connect` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `color` | 1 | L430C, L430P, L530, L530EA, L535, L630, L900, L920, L930 |
| `color_temperature` | 1 | L430C, L430P, L530, L530EA, L535, L630, L900, L920, L930 |
| `comfort_humidity` | 1 | KE110, T310, T315 |
| `comfort_temperature` | 1 | KE110, T310, T315 |
| `consumables` | 2 | RV20 Max Plus, RV30 Max |
| `continue_breakpoint_sweep` | 1 | RV20 Max Plus, RV30 Max |
| `control_child` | 1 | H100, KH100 |
| `control_child` | 2 | EP40M, KS240, P210M, P300, P304M, P306, P316M, TP25 |
| `countdown` | 1 | P100 |
| `countdown` | 2 | D100C, EP25, EP40M, HS200, HS220, KE100, KE110, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S210, S220, S500, S500D, S505, S505D, S515D, TP10, TP15, TP25, TS15 |
| `countdown` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `current_protection` | 1 | EP25, KP125M, P110, P110M, P115, P116M, P210M, P304M, P316M, S515D |
| `current_protection` | not given | P210M plug, P304M plug, P316M plug |
| `default_states` | 1 | D100C, EP25, EP40M, HS200, HS220, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S500, S500D, S505, S505D, S515D, TP10, TP15, TP25, TS15 |
| `default_states` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `delay_action` | 1 | KS205, S210, S220, S500, S505, TS15 |
| `delay_action` | 2 | HS200 |
| `dev_log` | 1 | RV20 Max Plus, RV30 Max |
| `device` | 1 | DL110, P100, RV20 Max Plus, RV30 Max |
| `device` | 2 | D100C, EP25, EP40M, H100, HS200, HS220, KE100, KE110, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S200B, S200D, S210, S220, S500, S500D, S505, S505D, S515D, T100, T110, T300, T310, T315, TP10, TP15, TP25, TS15 |
| `device` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `device_load` | 1 | H100, KH100 |
| `device_local_time` | 1 | D100C, EP25, EP40M, H100, HS200, HS220, KE100, KE110, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, RV20 Max Plus, RV30 Max, S200B, S200D, S210, S220, S500, S500D, S505, S505D, S515D, T100, T110, T300, T310, T315, TP10, TP15, TP25, TS15 |
| `device_local_time` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `digital_code` | 1 | DL110 |
| `dimmer_calibration` | 1 | HS220, KS225, KS240, P135, S500D, S505D, S515D |
| `dimmer_calibration` | 2 | S505D |
| `dimmer_calibration` | not given | KS240 dimmer |
| `dimmer_custom_action` | 1 | HS220, S515D |
| `direction_control` | 1 | RV20 Max Plus, RV30 Max |
| `do_not_disturb` | 1 | RV20 Max Plus, RV30 Max |
| `doorbell` | 1 | DL110 |
| `double_click` | 1 | S200B, S200D |
| `dust_bucket` | 1 | RV20 Max Plus |
| `early_start` | 1 | KE100, KE110 |
| `emergency_code` | 1 | DL110 |
| `energy_monitoring` | 1 | P110 |
| `energy_monitoring` | 2 | EP25, KP125M, P110, P110M, P115, P116M, P210M, P304M, P316M, S515D |
| `energy_monitoring` | not given | P210M plug, P304M plug, P316M plug |
| `energy_unit` | 1 | EP25, KP125M, P116M |
| `fan_control` | 1 | KS240 |
| `fan_control` | not given | KS240 fan |
| `finger` | 1 | DL110 |
| `firmware` | 1 | KE100, KE110, L900, L920, P100, RV20 Max Plus, RV30 Max, S200B, S200D, S210, S220, T100, T110, T300, T310, T315 |
| `firmware` | 2 | D100C, DL110, EP25, EP40M, H100, HS200, HS220, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S500, S500D, S505, S505D, S515D, TP10, TP15, TP25, TS15 |
| `firmware` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `frost_protection` | 1 | KE100, KE110 |
| `furniture` | 1 | RV20 Max Plus, RV30 Max |
| `goto_point` | 1 | RV20 Max Plus, RV30 Max |
| `holdon_mode` | 2 | KE110 |
| `homekit` | 1 | P300 |
| `homekit` | 2 | EP25, KS240, L930, P300, P306 |
| `humidity` | 1 | T310, T315 |
| `humidity` | 2 | KE110 |
| `inherit` | 1 | H100, HS220, KH100, KS225, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P135, RV20 Max Plus, RV30 Max, S500D, S505D, S515D |
| `iot_cloud` | 1 | D100C, DL110, EP25, EP40M, H100, HS200, HS220, KE100, KE110, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, RV20 Max Plus, RV30 Max, S200B, S200D, S210, S220, S500, S500D, S505, S505D, S515D, T100, T110, T300, T310, T315, TP10, TP15, TP25, TS15 |
| `iot_cloud` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `led` | 1 | D100C, EP25, EP40M, H100, KH100, KP125M, KS205, KS225, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S500, S500D, S505, S505D, S515D, TP10, TP15, TP25, TS15 |
| `led` | 2 | KS240 |
| `led` | 3 | HS200, HS220 |
| `light_effect` | 1 | L530, L530EA, L535, L630 |
| `light_strip` | 1 | L900, L920, L930 |
| `light_strip_lighting_effect` | 1 | L900, L920 |
| `light_strip_lighting_effect` | 2 | L900, L920, L930 |
| `localSmart` | 1 | H100, KH100, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P304M, P306, P316M, S200B, S200D, S210, S220, S500, S505D, S515D, T100, T110, T300, T310, T315, TP10, TS15 |
| `localSmart` | 2 | H100, KH100 |
| `localSmart` | not given | P210M plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `lock` | 1 | DL110 |
| `lock_status` | 1 | DL110 |
| `map` | 2 | RV20 Max Plus, RV30 Max |
| `map_cloud_backup` | 1 | RV20 Max Plus, RV30 Max |
| `map_lock` | 1 | RV20 Max Plus, RV30 Max |
| `matter` | 1 | S505, TP15, TP25 |
| `matter` | 2 | EP40M, KP125M, KS205, KS225, L535, P110M, P125M, P135, P210M, P304M, S505D, S515D, TS15 |
| `matter` | 3 | H100, KH100, KP125M, P110M, P116M, P125M, P316M, RV20 Max Plus, S505D |
| `migrate` | 1 | KH100 |
| `mop` | 1 | RV20 Max Plus, RV30 Max |
| `music_rhythm` | 2 | L900, L920 |
| `music_rhythm` | 3 | L900, L920, L930 |
| `music_rhythm_bulb` | 4 | L430C, L430P |
| `music_rhythm_v2` | 4 | L930 |
| `night_mode` | 1 | KE100, KE110 |
| `no_pose_config` | 1 | RV20 Max Plus, RV30 Max |
| `noc` | 1 | KH100, KP125M, P110M, P125M, S505D |
| `on_off_gradually` | 1 | L530, L900, L920, L930 |
| `on_off_gradually` | 2 | HS220, KS225, KS240, P135, S500D, S505D, S515D |
| `on_off_gradually` | 3 | L430C, L430P, L510, L530, L535, L630 |
| `on_off_gradually` | 4 | L530EA |
| `on_off_gradually` | not given | KS240 dimmer |
| `overheat_protection` | 1 | EP40M, HS220, KS225, KS240, P115, P135, P300, P304M, P306, S500D, S505D, TP25 |
| `overheat_protection` | not given | EP40M plug, KS240 dimmer, KS240 fan, P300 plug, P304M plug, P306 bulb, P306 plug |
| `power_protection` | 1 | EP25, KP125M, P110, P110M, P115, P116M, P210M, P304M, P316M |
| `power_protection` | not given | P210M plug, P304M plug, P316M plug |
| `preset` | 1 | HS220, KS225, KS240, L510, L530, L535, L630, P135, S500D, S505D, S515D |
| `preset` | 3 | L430C, L430P, L530EA, L900, L920, L930 |
| `preset` | not given | KS240 dimmer |
| `progress_calibration` | 1 | KE100 |
| `quick_setup` | 1 | DL110, P100, RV20 Max Plus, RV30 Max |
| `quick_setup` | 3 | D100C, EP25, EP40M, H100, HS200, HS220, KE100, KE110, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S200B, S200D, S210, S220, S500, S500D, S505, S505D, S515D, T100, T110, T300, T310, T315, TP10, TP15, TP25, TS15 |
| `quick_setup` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `realtime_emeter` | 1 | EP25, P116M |
| `record` | 1 | DL110 |
| `remove_scale` | 1 | KE100, KE110 |
| `report_mode` | 1 | KE110, T310, T315 |
| `satellite_check` | 1 | S515D |
| `schedule` | 1 | P100 |
| `schedule` | 2 | D100C, EP25, EP40M, HS200, HS220, KE100, KE110, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S210, S220, S500, S500D, S505, S505D, S515D, TP10, TP15, TP25, TS15 |
| `schedule` | 3 | RV20 Max Plus, RV30 Max |
| `schedule` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `screen_setting` | 1 | KE100, KE110 |
| `security_settings` | 1 | DL110 |
| `segment` | 1 | L920, L930 |
| `segment_effect` | 1 | L920, L930 |
| `segment_effect` | 2 | L430C, L430P |
| `sensitivity` | 1 | T100 |
| `sensor_alarm` | 1 | T300 |
| `shutdown_mode` | 1 | KE100 |
| `shutdown_mode` | 2 | KE100, KE110 |
| `smart_control_schedule` | 1 | KE100 |
| `smart_control_schedule` | 2 | KE100, KE110 |
| `smart_switch` | 1 | HS200, HS220 |
| `speaker` | 1 | DL110 |
| `speaker` | 3 | RV20 Max Plus, RV30 Max |
| `sunrise_sunset` | 1 | D100C, EP25, EP40M, H100, HS200, HS220, KE100, KE110, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S210, S220, S500, S500D, S505, S505D, S515D, TP10, TP15, TP25, TS15 |
| `sunrise_sunset` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `support_presence_sensor` | 1 | KH100 |
| `synchronize` | 1 | D100C, EP25, EP40M, H100, HS200, HS220, KE100, KE110, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, S200B, S200D, S210, S220, S500, S500D, S505, S505D, S515D, T100, T110, T300, T310, T315, TP10, TP15, TP25, TS15 |
| `synchronize` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `temp_control` | 1 | KE100 |
| `temp_control` | 2 | KE100, KE110 |
| `temp_humidity_record` | 1 | KE110, T310, T315 |
| `temp_record` | 1 | KE100 |
| `temperature` | 1 | KE100, KE110, T310, T315 |
| `temperature_correction` | 1 | KE100, KE110 |
| `time` | 1 | D100C, DL110, EP25, EP40M, H100, HS200, HS220, KE100, KE110, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, RV20 Max Plus, RV30 Max, S200B, S200D, S210, S220, S500, S500D, S505, S505D, S515D, T100, T110, T300, T310, T315, TP10, TP15, TP25, TS15 |
| `time` | not given | EP40M plug, KS240 dimmer, KS240 fan, P210M plug, P300 plug, P304M plug, P306 bulb, P306 plug, P316M plug |
| `tpap` | 1 | EP25, HS200, KH100, KP125M, L530EA, P110, P110M, P125M, S505D |
| `trigger_log` | 1 | S200B, S200D, S210, S220, T100, T110, T300, T310, T315 |
| `trv_multi_mode` | 1 | KE100 |
| `user_management` | 1 | DL110 |
| `window_open_detect` | 2 | KE100 |
| `window_open_detect` | 4 | KE100, KE110 |
| `wireless` | 1 | D100C, DL110, EP25, EP40M, H100, HS200, HS220, KH100, KP125M, KS205, KS225, KS240, L430C, L430P, L510, L530, L530EA, L535, L630, L900, L920, L930, P100, P105, P110, P110M, P115, P116M, P125M, P135, P210M, P300, P304M, P306, P316M, RV20 Max Plus, RV30 Max, S500, S500D, S505, S505D, S515D, TP10, TP15, TP25, TS15 |

## Unconfirmed points

- Meaning of `ver_code` -1.
- Components with no method seen: `account`, `synchronize`,
  `device_local_time`, `migrate`, `satellite_check`, `localSmart`, `noc`,
  `bccp`, `energy_unit`, `realtime_emeter`, `bulb_quick_control`,
  `light_strip`, `music_rhythm_bulb`, `music_rhythm_v2`,
  `dimmer_calibration`, `dimmer_custom_action`, `delay_action`,
  `auto_light_control`, `child_inherit`, `chime`, `support_presence_sensor`,
  `comfort_temperature`, `comfort_humidity`, `sensitivity`, `sensor_alarm`,
  `early_start`, `night_mode`, `progress_calibration`, `remove_scale`,
  `screen_setting`, `shutdown_mode`, `trv_multi_mode`,
  `window_open_detect`, and the lock components.
- The component behind each member of `get_device_info` listed by name in
  [get_device_info](#get_device_info-component-device).
- `get_alarm_triggers` of `alarm_logs`, never answered.
- What each value of `get_connect_cloud_state.status` other than 0 tells,
  what tells the values 1, 2 and 3 of `get_latest_fw.type` apart, and
  status 4 of `get_fw_download_state`.
- Unit of `saved_power` in `get_device_usage`, items of
  `electricity_charge`, unit of the prices.
- Write methods of countdown, schedules, away mode, presets and effects.
- `set_double_click_info` as the write of `double_click`.
- Members of `get_matter_setup_info` version 1 and of `get_homekit_info`
  version 1.
- The version 3 devices of `auto_light` answered no `get_auto_light_info`.

## Related documents

- [smart-api-schema.json](smart-api-schema.json): every observed answer,
  per model, hardware and firmware version
- [protocols/requests.md](../protocols/requests.md): request envelope,
  batches, child relay, paging, error codes
- [devices/README.md](../devices/README.md): device catalogue
- [devices/cameras/README.md](../devices/cameras/README.md): component
  list of the camera dialect
- [integration/architecture.md](../integration/architecture.md): code
  organisation
