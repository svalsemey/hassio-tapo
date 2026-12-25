# Chimes

This document covers the Tapo smart chimes: the plug-in D100C, which rings
when a paired Tapo doorbell is pressed and plays its tones on demand. It
describes how a chime is identified and reached, the requests it answers
with their members, types and ranges, its quirks, and what the integration
exposes for it. Other chime models (D230C, D325C) are not documented here:
Unconfirmed, a discovery answer and a `get_device_info` answer of each
would tell whether they behave like the D100C.

The doorbell side of the pairing (the ring announcement, the chime settings
a doorbell keeps) is described in [doorbells.md](doorbells.md). The Tapo
hubs that can also ring for a doorbell (H100, KH100, H200, and the H110
infrared hub) are described in [hubs.md](hubs.md) and
[camera-hubs.md](camera-hubs.md).

## Models

| Model | Family | Dialect and transport | Status |
|---|---|---|---|
| D100C | `SMART.TAPOCHIME` | Smart dialect over KLAP version 2, plain HTTP on TCP port 80 | Supported |
| D100C announcing TPAP (seen on firmware 1.3.1, see [Quirks](#quirks)) | `SMART.TAPOCHIME` | TPAP on HTTP port 80 | Supported (the TPAP login of the smart dialect is Partially implemented) |
| Other chimes (D230C, D325C) | Unconfirmed | Unconfirmed | Supported when they announce `SMART.TAPOCHIME` with KLAP, TPAP or AES; Unconfirmed otherwise |

## Identification

A chime answers the discovery datagram on UDP port 20002 (see
[../protocols/discovery.md](../protocols/discovery.md)). The members that
matter:

| Member | D100C value |
|---|---|
| `device_type` | `SMART.TAPOCHIME` |
| `device_model` | `D100C` |
| `mgt_encrypt_schm.encrypt_type` | `KLAP` |
| `mgt_encrypt_schm.http_port` | `80` |
| `mgt_encrypt_schm.is_support_https` | `false` |
| `mgt_encrypt_schm.lv` | `2` (KLAP version 2) |
| `mac` | Upper case with dashes, for example `00-00-5E-00-53-01` |
| `ip` | For example `192.0.2.20` |

In the integration, `custom_components/tapo_kasa/client/probe.py` accepts a
device outside the camera families when it announces AES, KLAP or TPAP, and
`device_kind()` in `custom_components/tapo_kasa/client/device.py` accepts a
family of the smart dialect only when it ends in `HUB`
(`TapoKasaDeviceKind.HUB`, see [hubs.md](hubs.md)) or contains `CHIME`
(`TapoKasaDeviceKind.CHIME`); any other smart dialect family raises
`TapoKasaUnsupportedError`, so plugs and bulbs are turned down from their
identification alone. The smart dialect always logs in with KLAP version 2
at least, whatever lower version a device announces.

## Transport

A chime speaks the smart dialect over KLAP (see
[../protocols/transports.md](../protocols/transports.md) and
[../protocols/requests.md](../protocols/requests.md) for the full
description). In short:

- **Session**: two exchanges on plain HTTP port 80, `POST /app/handshake1`
  with a random 16-byte seed, answered by the seed of the chime, a proof
  (48 bytes in all) and the `TP_SESSIONID` cookie, then
  `POST /app/handshake2` with the proof of the client. The account hash is
  derived from the TP-Link account (e-mail address and password); the
  password never travels. All exchanges carry
  `Content-Type: application/octet-stream`.
- **Accounts**: the chime is bound to the TP-Link account it was set up
  with. KLAP devices may also hold one of the vendor default accounts
  (`kasa@tp-link.net` / `kasaSetup`, `admin` / the MD5 of `admin`,
  `test@tp-link.net` / `test`, `admin` / `admin`, `admin` /
  `TPL075526460603`, and the empty account), for example before their
  setup; the integration checks the account of the user and these ones
  against the proof of handshake1, without further traffic.
- **Requests**: `POST /app/request?seq=<counter>`, AES-128-CBC encrypted
  and signed with SHA-256; the counter is a signed 32-bit number advanced
  by each request.
- **Session lifetime**: the `TIMEOUT` cookie gives it in seconds (86400 by
  default); the client opens a new session 1200 seconds before the end.
  Unconfirmed: whether a chime really keeps a session for 24 hours; a long
  idle session followed by a request would confirm it.
- **Errors**: an HTTP 403 on a request means that the chime forgot the
  session, and a new one is opened. Error code 9999 is a session timeout.

### Request envelope

Every request sent to the chime is a JSON object with `method`, `params`
(left out when the method takes none), `request_time_milis` (the current
time in milliseconds) and `terminal_uuid` (an identifier of the client: 24
characters of Base64 over 16 random bytes, the same for the life of the
client). Several requests travel in one `multipleRequest`, whose inner
requests carry only their `method` and `params`:

```json
{
  "method": "multipleRequest",
  "request_time_milis": 1766150000000,
  "terminal_uuid": "ASNFZ4mrze8BI0VniavN7w==",
  "params": {
    "requests": [
      {"method": "get_device_info"},
      {"method": "get_chime_alarm_configure", "params": {"mac": "00005E005325"}}
    ]
  }
}
```

The answer is `{"error_code":0,"result":{"responses":[...]}}`, one entry
per request with its `method`, its own `error_code` and its `result`. An
unknown method is refused with `-1002`, wrong parameters with `-1008`.

The integration sends up to 5 requests per batch (`_RULES` in
`custom_components/tapo_kasa/client/protocol.py`), and sends them one by
one when a chime refuses the batch. Answers are matched to requests by
their `method`, so a batch never holds the same method twice: the ring
settings of each paired doorbell (`get_chime_alarm_configure`) travel in
different batches. A D100C with one paired doorbell answers a batch of 5
reads. Unconfirmed: the largest batch a chime accepts, and whether it
answers a batch that holds `get_chime_alarm_configure` more than once, once
per paired doorbell; a batch of 6 or more reads would confirm it.

## Requests

### Identity and state

`get_device_info`, without parameters, answers the identity and the state
of the chime:

| Member | Type | Meaning |
|---|---|---|
| `device_id` | text | Identifier of the device, for example `0123456789ABCDEF0123456789ABCDEF01234567` |
| `type` | text | `SMART.TAPOCHIME` |
| `model` | text | `D100C` |
| `nickname` | text, Base64 of UTF-8 | Name given in the Tapo app |
| `avatar` | text | Icon chosen in the Tapo app |
| `mac` | text | MAC address, upper case with dashes |
| `ip` | text | IPv4 address |
| `hw_ver`, `fw_ver` | text | Hardware version (`1.0`) and firmware version, the firmware as `1.1.3 Build <date> Rel.<build>` |
| `hw_id`, `fw_id`, `oem_id` | text | Hardware, firmware and OEM identifiers (hexadecimal) |
| `ssid` | text, Base64 of UTF-8 | Wi-Fi network |
| `rssi` | number | Signal strength in dBm (negative) |
| `signal_level` | number | Signal in bars, 3 the strongest (below) |
| `led_off` | number | `0` while the status LED is on, `1` while it is off |
| `specs` | text | Regional variant of the hardware, for example `EU` |
| `lang` | text | Language of the device, possibly empty |
| `region` | text | IANA time zone, for example `Europe/Paris` |
| `time_diff` | number | Offset from UTC in minutes |
| `has_set_location_info` | boolean | Whether a location was set in the Tapo app |

A D100C reports `signal_level` 3 at -24 dBm and 1 at -74 dBm. Unconfirmed:
that 0 to 3 is the whole range; a `get_device_info` answer with a very weak
signal would confirm it.

### Paired doorbells

`get_pair_list`, without parameters, answers `mac_list`: the MAC addresses
of the doorbells paired with the chime, in the order the chime keeps them,
written the way the chime expects them back (upper case without separators
on a D100C on firmware 1.1.5, for example `00005E005325`, while its own
`mac` has dashes). Pairing and unpairing are done in the Tapo app; no local
request is known for them.

### Ring tones

`get_support_alarm_type_list`, without parameters, answers `alarm_type_list`:
the tones the chime can play, each entry being also the identifier of its
tone. The tones of a D100C are numbered: a D100C on firmware 1.1.5 reports
the tone of its paired doorbell as `3`, and takes a tone back written as
text (`"3"`). The integration takes a tone or a volume given as a whole
number as its text, so either JSON type works. Unconfirmed: the complete
list of a D100C and the JSON type of its entries (numbered texts are
expected); the answer of a chime would confirm it.

### Ring settings per doorbell

A chime keeps one ring setting per paired doorbell:

| Request | Parameters | Answer or effect |
|---|---|---|
| `get_chime_alarm_configure` | `{"mac":"<doorbell MAC as listed>"}` | The settings of that doorbell (table below) |
| `set_chime_alarm_configure` | `{"mac":"<doorbell MAC>"}` plus any of `on_off`, `type`, `volume`, `duration` | Changes only the members it carries |

| Member | JSON type | Range | Meaning |
|---|---|---|---|
| `on_off` | number | `1` or `0` | Whether the chime rings for that doorbell |
| `type` | text | an entry of `alarm_type_list` | Tone played for that doorbell |
| `volume` | text | `"1"` to `"15"` | Volume, 15 the loudest |
| `duration` | number | `0`, or `5` to `30` | Duration of the ring in seconds, `0` standing apart (below) |
| `mac` | text | | The doorbell; Unconfirmed whether a chime includes it in its answer |

The JSON types are mixed: `type` and `volume` are text, `on_off` and
`duration` are numbers, and the chime expects them back in the same types.
Unconfirmed: what `duration` `0` plays exactly (the tone once is
expected), and whether every firmware version answers these requests with
the same members; a ring with `duration` `0` and answers from chimes on
several firmware versions would confirm it.

### Playing a tone on demand

`play_alarm` plays a tone at once, with no doorbell involved:

```json
{"method": "play_alarm", "params": {"alarm_duration": 0, "alarm_type": "3", "alarm_volume": "15"}}
```

`alarm_duration` is a number of seconds, `alarm_type` an entry of
`alarm_type_list` written as text and `alarm_volume` a text from `"1"` to
`"15"`, the same types as the ring settings. The request names no doorbell.
Unconfirmed: whether a duration of 1 to 4 seconds is refused as in the ring
settings, and whether a running tone can be stopped by a request.

### Status LED

| Request | Parameters | Effect |
|---|---|---|
| `get_device_info` | none | `led_off` (`0` = LED on) |
| `set_led_off` | `{"led_off":0\|1}` | Switches the status LED on (`0`) or off (`1`) |

The `get_led_info` / `set_led_info` pair of the other smart dialect devices
(`led_rule` `always`, `never` or `night_mode`) is not the one the chime is
known to use. A D100C on firmware 1.1.6 sharing its doorbell with a second
chime (an H100 hub) answered `get_led_info` with `SCHEDULE_INDEX_ERROR` at
every start. Unconfirmed: whether a D100C that is the only chime of its
doorbell answers `get_led_info`; a `get_led_info` read on such a chime
would confirm it. The chime applies `set_led_off`, and reports the new
state in `led_off`.

### Restart

`device_reboot` with `{"delay":<seconds>}` (1 by default) restarts the
chime after the delay. The answer may not arrive, since the chime goes down
while it handles the request.

### Clock

`get_device_time`, without parameters, answers `timestamp` (Unix time in
seconds), `time_diff` (offset from UTC in minutes) and `region` (IANA time
zone). No local request that sets the clock of a chime is known.

### Firmware

| Request | Parameters | Answer or effect |
|---|---|---|
| `get_latest_fw` | none | `fw_ver` (latest version, the installed one included), `need_to_upgrade` (boolean), `release_date`, `release_note`, `type`, `fw_size` |
| `get_fw_download_state` | none | `status` (0 idle, 2 downloading, 3 flashing, negative on error), `download_progress` (0 to 100), `upgrade_time`, `reboot_time`, `auto_upgrade` |
| `fw_download` | none | Downloads and installs the firmware `get_latest_fw` offers; only accepted when `need_to_upgrade` is true |
| `get_auto_update_info` | none | `enable` (boolean), `random_range` (`120`), `time` (`180`): the update window, expected in minutes (a start 180 minutes after midnight, spread over 120 minutes) |
| `set_auto_update_info` | the whole object of `get_auto_update_info` | Turns the automatic update on or off |

Unconfirmed: the units of `upgrade_time` and `reboot_time` (a D100C
reports 5 for both; minutes are expected), the units of the update window,
the status values other than 0, 2 and 3, and whether `fw_download` behaves
on a D100C as on the other smart dialect devices (progress states, restart
at the end); an installation with `get_fw_download_state` read every second
would confirm it.

### Other requests

| Request | Answer |
|---|---|
| `get_connect_cloud_state` | `status`, an integer: `0` while the chime is connected to the vendor cloud. Unconfirmed: the meaning of the other values; the integration shows `0` as connected |
| `get_device_usage` | `{}` on a D100C |
| `get_wireless_scan_info` | The Wi-Fi networks the chime sees |

### Components

`component_nego` answers the components of the chime. A D100C lists:
`device` 2, `firmware` 2, `quick_setup` 3, `time` 1, `wireless` 1,
`schedule` 2, `countdown` 2, `antitheft` 1, `account` 1, `synchronize` 1,
`sunrise_sunset` 1, `led` 1, `cloud_connect` 1, `iot_cloud` 1,
`device_local_time` 1, `default_states` 1. There is no `alarm` nor `chime`
component: the chime requests above are answered without one. See
[../reference/smart-components.md](../reference/smart-components.md).

### Do not disturb

The Tapo app offers silent hours for a chime. The chime lists `schedule`
and `countdown` components, but no local request is known for its silent
hours. Unconfirmed: whether the silent hours are a schedule of the chime
(`get_schedule_rules` and its family) or the ring plan the doorbell keeps
(`getChimeRingPlan`, see [doorbells.md](doorbells.md)); a capture of the
Tapo app while the silent hours are changed would confirm it.

## How the integration drives a chime

Supported. A chime is set up with the e-mail address and the password of
the TP-Link account it is bound to (the `account` step of
`custom_components/tapo_kasa/config_flow.py`); it has no camera account,
no stream and no ONVIF.

### Connection and refresh

- At connection, the integration reads `get_device_info`, `component_nego`
  and `get_pair_list` (the negotiation of the smart dialect,
  `_NEGOTIATIONS` in `custom_components/tapo_kasa/client/device.py`);
  `get_device_info` is the identity read and must be answered, and a chime
  that refuses `component_nego` is driven with the reads that need no
  component. The `nickname` is decoded from
  Base64 (`decode_text`).
- Every 30 seconds (`UPDATE_INTERVAL`), the coordinator sends, in batches
  of 5, the reads of `SMART_QUERIES` in
  `custom_components/tapo_kasa/client/catalog.py` that apply to a chime and
  are due:

  | Read | Method | Cadence | Used for |
  |---|---|---|---|
  | `SMART_INFO` | `get_device_info` | every refresh | Identity, LED, signal, network name, IP address |
  | `CHIME_PAIRS` | `get_pair_list` | every refresh | Paired doorbells |
  | `SMART_ALARM_TYPES` | `get_support_alarm_type_list` | daily, whatever the component list says | Tones offered |
  | `SMART_CLOUD` | `get_connect_cloud_state` | hourly, with the component `cloud_connect` | Cloud connection |
  | `CHIME_TIME` | `get_device_time` | every refresh | Device time sensor |
  | `SMART_LATEST_FW` | `get_latest_fw` | daily, whatever the component list says | Firmware offered |
  | `CHIME_FW_DOWNLOAD` | `get_fw_download_state` | every refresh | Firmware download progress |
  | `SMART_AUTO_UPDATE` | `get_auto_update_info` | hourly, with the component `firmware` | Automatic updates |
  | `CHIME_ALARMS` | `get_chime_alarm_configure` | every refresh | Ring settings, one request per paired doorbell with `{"mac":<MAC>}` |

  A read is sent only while an enabled entity needs it, once its first
  answer is known, except the tones and the ring settings, which decide
  which entities exist and are always read.

- The ring settings are filed under each MAC address as the chime lists
  it; an answer that names a paired doorbell is filed under that doorbell,
  however the address is written (`_alarm_owner`). The requests of a
  refresh go to the doorbells of the pair list of the previous read; a
  doorbell that the pair list of this refresh holds for the first time gets
  its settings read right after it, in the same refresh, so that its
  entities appear with that refresh (`async_track_entities`). A refusal of
  that first read leaves the doorbell without settings until the next
  refresh, and the settings of a doorbell the pair list no longer holds are
  dropped.
- A read the chime refuses is held back for 30 seconds times the number of
  refusals; after 10 refusals in a row it is held back for one hour, then
  twice as long at each further refusal, up to one day (see
  [../integration/architecture.md](../integration/architecture.md)).
- The chime is set up from its address, whichever of KLAP and TPAP it uses
  (see [hubs.md](hubs.md#third-party-compatibility) for how the scheme is
  identified and identified again), and the repair issues
  `third_party_compatibility`, `login_scheme`, `device_locked` and
  `device_unreachable` (two hours without an answer) apply to it as to a
  hub.

### Paired doorbells

Each paired doorbell whose ring settings the chime reported is a member of
the per-doorbell entities. It is named by its position in the pair list,
starting at 1 (`chime_doorbells` in `custom_components/tapo_kasa/entity.py`),
since the chime knows no other name for it: the entities of the first
doorbell are "Doorbell 1 ringtone", "Doorbell 1 volume" and so on. The
position does not depend on which doorbells answered. The doorbells are not
linked to their own devices in Home Assistant.

### Entities

| Platform | Key | Name | Per paired doorbell | Read | Write | Notes |
|---|---|---|---|---|---|---|
| `select` | `doorbell_ringtone` | Doorbell N ringtone | Yes | `type` | `set_chime_alarm_configure` `{"mac":..,"type":<name>}` | Options from `alarm_type_list`; exists when the chime lists its tones |
| `number` | `doorbell_volume` | Doorbell N volume | Yes | `volume` | `set_chime_alarm_configure` `{"mac":..,"volume":"<1..15>"}` | Slider 1 to 15; written as text, the type it was read in |
| `number` | `doorbell_duration` | Doorbell N duration | Yes | `duration` | `set_chime_alarm_configure` `{"mac":..,"duration":<0, 5..30>}` | Box 0 to 30 seconds; 1 to 4 refused (below) |
| `switch` | `doorbell_ring` | Doorbell N ring | Yes | `on_off` (on at `1`) | `set_chime_alarm_configure` `{"mac":..,"on_off":1\|0}` | |
| `switch` | `led` | LED | No | `led_off` (on at `0`) | `set_led_off` `{"led_off":0\|1}` | Configuration entity (`_reversed_flag`) |
| `button` | `play_chime` | Play chime | No | – | `play_alarm` | Exists while a paired doorbell reports complete settings (below) |
| `select` | `ring_tone` | Ring tone | No | – | nothing | Parameter of the play button |
| `number` | `ring_volume` | Ring volume | No | – | nothing | Parameter of the play button, slider 1 to 15, no value until set |
| `number` | `ring_duration` | Ring duration | No | – | nothing | Parameter of the play button, box 0 to 30 seconds, no value until set, 1 to 4 refused |
| `button` | `restart` | Restart | No | – | `device_reboot` `{"delay":1}` | Restart device class; sent once, a lost answer counts as restarting |
| `sensor` | `signal_strength` | Signal strength | No | `rssi` | – | dBm, diagnostic, disabled by default; only negative values are kept |
| `sensor` | `signal_level` | Signal level | No | `signal_level` | – | Bars, diagnostic |
| `sensor` | `ssid` | SSID | No | `ssid` (Base64 decoded) | – | Diagnostic, disabled by default |
| `sensor` | `ip_address` | IP address | No | `ip` | – | Diagnostic, disabled by default |
| `sensor` | `device_time` | Device time | No | `get_device_time` (`CHIME_TIME`) | – | Timestamp, diagnostic, disabled by default; read at every refresh |
| `binary_sensor` | `cloud_connection` | Cloud connection | No | `get_connect_cloud_state` `status` 0 | – | Connectivity, diagnostic |
| `switch` | `auto_update` | Automatic updates | No | `get_auto_update_info` `enable` | `set_auto_update_info` (whole object) | Configuration entity |
| `update` | `firmware` | Firmware | No | `get_latest_fw`, `get_fw_download_state` | – | Shows the offered version and the download progress; no installation (below) |

All entities that write to a chime, and the parameter entities, are
configuration entities (entity category `config`), except the play button.
A change made through a select, a number or a switch is followed by a read
of the chime; a press of the play button is not, since it changes nothing
the chime reports, and a restart is followed by a new login at the next
refresh.

The two tone selects (`doorbell_ringtone` and `ring_tone`) offer the
entries of `alarm_type_list` that are texts, in the order the chime gives
them, and do not exist when the list holds none (`_listed` in
`custom_components/tapo_kasa/select.py`). Since the chime sends that list,
at most the first 64 names are offered, and any name longer than 255 characters (the longest state Home Assistant keeps) is left out; a list cut either way is logged once at debug level (`_offered` in `custom_components/tapo_kasa/entity.py`).

### Ring duration rule

A chime accepts a ring duration of 0, or of 5 to 30 seconds. Home Assistant
refuses values outside 0 to 30 itself; the integration refuses 1 to 4 with
a `ServiceValidationError` translated as "The duration must be 0 or between
5 and 30 seconds" (`number_invalid_chime_duration`, `_SHORTEST_RING` in
`custom_components/tapo_kasa/number.py`), for `doorbell_duration` and
`ring_duration` alike.

### Playing a tone

The "Play chime" button (`play_chime` in
`custom_components/tapo_kasa/button.py`) sends `play_alarm`:

1. It starts from the settings of the first paired doorbell, in the order of
   the pair list, whose settings are complete: `type` and `volume` each a
   non-empty text or a whole number, which is taken as its text (a JSON
   `true` or `false` is neither), and `duration` a whole number
   (`chime_ringtone` and `chime_text` in
   `custom_components/tapo_kasa/client/catalog.py`). Its parameters are
   `{"alarm_duration":<duration>,"alarm_type":"<type>","alarm_volume":"<volume>"}`,
   the tone and the volume always sent as texts.
2. The parameter entities override them when they hold a value
   (`_RING_MEMBERS`): `ring_tone` as text, `ring_volume` as text,
   `ring_duration` as a number.
3. A parameter entity that is disabled, or that holds no value, leaves the
   setting of that doorbell in place. The tone, volume and duration
   parameters hold no value until the user sets them (the two numbers have
   `default=None` in `custom_components/tapo_kasa/number.py`, and the tone
   select has no default), so a ring played before any of them is set uses
   the doorbell settings unchanged.

The parameter entities send nothing to the chime: they keep the values set
by the user, restored across restarts of Home Assistant, for the button.
The `ring_tone` select exists when the chime lists its tones and reports
the settings of at least one doorbell; the `ring_volume` and
`ring_duration` numbers exist when it reports the settings of at least one
doorbell (`_has_doorbells`). The button exists, and is available, only
while a doorbell reports complete settings (`_has_ringtone`): a chime
without any paired doorbell cannot be rung from Home Assistant.

### Firmware

The `firmware` update entity of a chime
(`custom_components/tapo_kasa/update.py`):

- shows the installed version from `get_device_info`;
- shows the version `get_latest_fw` names only when `need_to_upgrade` is
  true and it is newer than the installed one (`_smart_latest`), with
  `release_note` as release notes;
- shows the download state read at every refresh with `CHIME_FW_DOWNLOAD`
  (a chime installs new firmware by itself): in progress with its
  percentage, installing, failed or unknown, as for a hub (see
  [hubs.md](hubs.md#firmware-of-the-hub-and-of-its-children));
- offers no installation, so Home Assistant files it under the diagnostic
  entities.

The daily `get_latest_fw` asks the chime for the offer it holds, and the
`update_entity` action asks for it at once; a chime is given as long as for
any read to answer.

### Clock

The clock of a chime is read at every refresh (`CHIME_TIME`) and shown by
the `device_time` sensor, disabled by default. It cannot be set: a chime
only reads the time, so `custom_components/tapo_kasa/clock.py` leaves it
alone and the `time_sync` option does not apply to it.

### Status

| Feature | Status |
|---|---|
| Identification, login with the TP-Link account | Implemented |
| Paired doorbells, per-doorbell tone, volume, duration and ring on or off | Implemented |
| Playing a tone on demand, with tone, volume and duration parameters | Implemented |
| Status LED | Implemented |
| Restart | Implemented |
| Signal strength, signal level, network name | Implemented |
| IP address | Implemented |
| Firmware offered and download progress | Partially implemented: no installation (`fw_download`) |
| Chime refusing the session with HTTP 403 at handshake1 | Implemented: the error and the repair issue `third_party_compatibility` name the setting |
| Chime announcing TPAP on HTTP port 80 | Partially implemented: driven with the TPAP login of the smart dialect, `pake` 2 only (see [hubs.md](hubs.md#what-the-integration-does-today)) |
| Automatic firmware update (`get_auto_update_info`, `set_auto_update_info`) | Implemented |
| Cloud connection state (`get_connect_cloud_state`) | Implemented |
| Clock | Partially implemented: read and shown (disabled by default), cannot be set |
| Do not disturb (silent hours) | Not implemented (request unknown) |
| Pairing and unpairing doorbells | Not implemented (Tapo app only) |
| Linking a paired doorbell to its own device | Not implemented |
| Ring of the chime as an event | Not implemented: no request that reports a ring of the chime is known; the press is reported on the doorbell (see [doorbells.md](doorbells.md)) |

## Quirks

- **HTTP 403 at login**: a D100C on firmware 1.3.1 answers
  `/app/handshake1` with HTTP 403 and announces `encrypt_type` `TPAP` with
  `http_port` 80 and `lv` 2. Unconfirmed: that a reset of the chime, or
  turning the Third-Party Compatibility option of the Tapo app off and on
  and restarting the chime, brings KLAP back; a discovery answer and a
  handshake1 of a D100C on 1.3.1 after the remedy would confirm it. The
  integration drives a chime that announces TPAP with the TPAP
  login (`async_probe` in `custom_components/tapo_kasa/client/probe.py`),
  and identifies a chime again when it refuses its stored scheme. A 403 at
  handshake1 or handshake2 raises `TapoKasaCompatibilityError`
  (`custom_components/tapo_kasa/client/klap.py`), shown as the error
  `third_party_compatibility` in the configuration flow and as the repair
  issue of the same name at run time, both naming the setting
  (**Implemented**).
- **Mixed JSON types**: `type` and `volume` of the ring settings are text,
  `duration` and `on_off` numbers; the chime expects them back as it gives
  them.
- **Base64 texts**: `nickname` and `ssid` are Base64 of UTF-8.
- **No doorbell names**: the chime only knows its doorbells by their MAC
  addresses, which a D100C on firmware 1.1.5 lists in upper case without
  separators, while it gives its own `mac` with dashes.
- **Numbered tones**: the tones of a D100C are numbered (`3`), and the
  chime takes a tone back written as text.
- **LED**: the chime keeps an `led_off` flag, the reverse of an LED state,
  and is not known to use the `led_rule` requests of the other smart
  dialect devices.
- **Per-doorbell reads**: the ring settings take one request per doorbell,
  so the number of requests of a refresh grows with the pairings.

## Unconfirmed points

- Whether chimes other than the D100C (D230C, D325C) speak the same dialect
  and requests.
- Whether a chime keeps a KLAP session for 24 hours, and whether it answers
  a batch of 6 or more reads.
- Whether `signal_level` takes values beyond 1 to 3 (0 to 3 is expected).
- The complete `alarm_type_list` of a D100C and the JSON type of its
  entries (numbered texts are expected).
- Whether `get_chime_alarm_configure` answers carry the `mac` member, and
  whether every firmware version answers these requests with the same
  members.
- What a `duration` of 0 plays, whether `play_alarm` refuses 1 to 4
  seconds, and whether a running tone can be stopped.
- The units of `upgrade_time`, `reboot_time` and of the automatic update
  window, and the status values of `get_fw_download_state` other than 0, 2
  and 3.
- The request of the silent hours (do not disturb) of a chime.
- Why a D100C on firmware 1.3.1 switches from KLAP to TPAP, and whether
  the remedy always brings KLAP back.
- Whether a D100C that is the only chime of its doorbell answers
  `get_led_info`.
- Whether `fw_download` behaves on a D100C as on the other smart dialect
  devices, and the values of `get_connect_cloud_state.status` other than 0
  (connected).
