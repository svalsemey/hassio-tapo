# Camera system functions

This document describes the system functions of the Tapo cameras and doorbells that speak the camera dialect (the C, D and TC families reached directly, the battery cameras and doorbells paired with an H200 or H500 camera hub, and, where stated, the camera hubs themselves): identity and device name, firmware, restart and scheduled restart, factory reset, clock and time zone, network information, cloud connection, status LED, audio settings, notifications, media encryption, diagnose mode, accounts and third-party compatibility, and the capability reads that gate them. For each function it gives the requests, their members with JSON type, unit, range and enumeration, the models and firmware differences, the quirks, and how the integration uses it today. The D100C chime, which speaks another dialect, is only summarised where it differs; its own document is [chimes.md](../chimes.md).

## Conventions

- **Requests.** A request is written as its `method` and its `params`. On the control channel every request travels inside a `multipleRequest` batch, even alone; the envelope, the batching rules, the answer layout (one `error_code` per request) and the relay to the cameras paired with a hub (`controlChild`) are described in [requests.md](../../protocols/requests.md). Some reads and actions only exist in the *native* form, where the verb (`get`, `set`, `do`) is the method and the module sits next to it, without `params`: `{"method": "do", "cloud_config": {"fw_download": "null"}}`.
- **Values.** Switches are the JSON strings `"on"` and `"off"`. Numbers in settings are usually decimal digits in a string (*numstr*, such as `"85"`); status members are often real JSON numbers or booleans. The tables give the type exactly as the device sends it.
- **Answers.** A read answers the module and the section asked: `getLedStatus` with `{"led": {"name": ["config"]}}` answers `{"led": {"config": {...}}}`. The `name` selector is a list on most reads and a single string on a few; each request below is written in the form the devices are known to accept. Some 1.3.x firmware adds meta members whose name starts with a dot (`.name`, `.type`) next to the real ones; they carry no setting and are ignored.
- **Writes.** A successful write answers an empty object or only `error_code` 0. Only the members sent are changed, unless stated otherwise. The integration reads the device again after each write (see [architecture.md](../../integration/architecture.md)).
- **Kinds.** *Camera* and *doorbell* are the devices with a lens (the integration calls them lensed kinds, `LENSED_KINDS` in `custom_components/tapo_kasa/client/models.py`); *hub* is an H200 or H500; *child* is a camera or doorbell paired with a hub and reached through it. A read marked *root only* is never sent to a child by the integration (`children=False` on its `TapoKasaQuery`).
- **Refresh.** The integration reads each device with one batch of the catalogue reads (`CAMERA_QUERIES` in `custom_components/tapo_kasa/client/catalog.py`) every 30 seconds for a mains powered device and every 600 seconds for a battery powered one (`UPDATE_INTERVAL` and `BATTERY_UPDATE_INTERVAL` in `custom_components/tapo_kasa/const.py`). A read the device refuses is held back for 30 seconds times the number of consecutive refusals and dropped after 10 refusals in a row; see [README.md](README.md) for the refresh cycle and the gates (component, kind, root only) that decide which reads a device gets.
- **Entities.** An entity is created only once the device reports the value it shows (`async_track_entities` in `custom_components/tapo_kasa/entity.py`). Entity names come from `custom_components/tapo_kasa/strings.json` through their translation key; the English names are quoted below.

## Summary

| Function | Requests | Devices | Integration status | Entities |
|---|---|---|---|---|
| Identity, versions | `getDeviceInfo` | all | Implemented | device registry (name, model, hardware and firmware versions, MAC address) |
| Device name | `getDeviceInfo` (read), `setDeviceAlias` (write) | all | Partially implemented: the name is read into the device registry, renaming is not offered | none |
| Firmware version and offer | `getDeviceInfo`, `getCloudConfig`, `getFirmwareUpdateStatus` | all | Implemented | update `firmware` |
| Firmware check with the vendor cloud | `checkFirmwareVersionByCloud` | all | Implemented (once a day) | update `firmware` |
| Firmware install | native `do` `cloud_config.fw_download` | cameras, doorbells, hubs, children | Implemented | update `firmware` (install) |
| Automatic firmware update | `getFirmwareAutoUpgradeConfig`, `setFirmwareAutoUpgradeConfig` | cameras, doorbells, hubs | Partially implemented: on and off only; the update time is neither shown nor written | switch `auto_update` |
| Restart | `rebootDevice` | all | Implemented for devices reached directly; Not implemented for children | button `restart` |
| Scheduled restart | `getReboot`, `setReboot` | most cameras and doorbells, hubs | Partially implemented: switch, time and last restart; the day is neither shown nor written | switch `auto_reboot`, select `reboot_time`, sensor `last_automatic_reboot` |
| Factory reset | none known on the control channel | all | Not implemented | none |
| Clock | `getClockStatus` | all | Implemented | sensor `device_time` (disabled by default) |
| Time zone | `getTimezone`, `setTimezone` | all | Implemented | select `time_zone` |
| Daylight saving rule | `getDstRule` | cameras, doorbells, hubs | Partially implemented: read at every refresh, used by nothing but the diagnostics | none |
| Time source (NTP or manual) | `timing_mode` member of `getTimezone` | cameras, doorbells | Not implemented | none |
| Setting the clock | ONVIF `SetSystemDateAndTime` | mains cameras and doorbells with a camera account | Implemented | button `sync_clock`, option `time_sync` |
| Network link and Wi-Fi signal | `getConnectionType`; for children, `getDeviceInfo` | all | Implemented | sensors `signal_strength`, `signal_level`, `link_type`, `ssid` |
| IP address | `getDeviceIpAddress` | all reached directly | Partially implemented: read at every refresh, shown by no entity | none |
| Wi-Fi backup network, network scan and join | `getWifiBackup`, `scanApList`, `connectAp`, `getConnectStatus` | hubs; cameras during onboarding | Not implemented | none |
| Cloud connection state | none known in the camera dialect | all | Not implemented | none |
| Status LED | `getLedStatus`, `setLedStatus` | devices with the `led` component | Implemented (the `auto` value of some doorbells is read as on and cannot be written back) | switch `led` |
| Speaker and microphone volume | `getAudioConfig`, `setSpeakerVolume`, `setMicrophoneVolume` | cameras, doorbells | Implemented | numbers `speaker_volume`, `microphone_volume` |
| Microphone mute, noise cancelling | `getAudioConfig`, `setMicrophoneVolume` | cameras, doorbells | Implemented | switches `microphone`, `noise_cancellation` |
| Echo cancelling, speaker mute, codec, bitrate, audio capability | `getAudioConfig`, native `get` `audio_capability` | cameras, doorbells | Not implemented | none |
| Recording audio | `getAudioConfig`, `setRecordAudio` | cameras, doorbells | Implemented | switch `record_audio` |
| Music of baby monitors | `getMusicConfig`, `getMusicList`, `setMusicState`, `setMusicConfig` | baby monitors (C840) | Partially implemented: the auto-off timer (`timeoutperiod`) is not handled | media player `music_player` |
| Notifications | `getMsgPushConfig`, `setMsgPushConfig` | cameras, doorbells | Implemented | switches `notifications`, `rich_notifications` |
| Media encryption | `getMediaEncrypt`, `setMediaEncrypt` | cameras, doorbells, hubs | Not implemented | none |
| Diagnose mode | `getDiagnoseMode`, `setDiagnoseMode` | cameras, doorbells, hubs | Implemented | switch `diagnose_mode` |
| Network diagnosis | `checkDiagnoseStatus` | cameras, doorbells, hubs | Not implemented | none |
| Camera account, administrator password | `getThirdAccount`, `changeAdminPassword` | cameras, doorbells | Not implemented (the camera account is entered in the config entry) | none |
| Third-party compatibility | none: a Tapo app setting | all on recent firmware | Not implemented (documented as a requirement) | none |
| Capability list | `getAppComponentList`, native `get` `function.module_spec` | all; `module_spec` not on hubs and children | Implemented for the component list; Not implemented for `module_spec` | none |

## Identity and device name

### Reading the identity

```json
{"method": "getDeviceInfo", "params": {"device_info": {"name": ["basic_info"]}}}
```

The answer is `{"device_info": {"basic_info": {...}}}`. The members that matter for the system functions are listed below; the full member list, with the battery and child members, is in [README.md](README.md).

| Member | Type | Meaning, values |
|---|---|---|
| `device_alias` | str | Name given in the Tapo app, plain UTF-8 text. |
| `device_model` | str | Model, such as `C220`. |
| `device_name` | str | Model name as the vendor writes it. |
| `device_info` | str | Model, hardware version and kind in one text, such as `C220 1.0 IPC`. |
| `device_type` | str | Family: `SMART.IPCAMERA`, `SMART.TAPODOORBELL`, `SMART.TAPOHUB`. |
| `sw_version` | str | Running firmware, such as `1.2.5 Build 250114 Rel.51234n`; hubs write an eight-digit build (`Build 20250114`). |
| `hw_version` | str | Hardware version, such as `1.0` or `2.0`. |
| `hw_id`, `oem_id`, `dev_id` | str | Hardware, vendor and device identifiers (`dev_id` has 40 hexadecimal digits). `hw_id` is absent on 1.3.x firmware. |
| `mac` | str | MAC address, upper case with dashes: `00-00-5E-00-53-01`. |
| `region` | str | Region code; absent on 1.3.x firmware. |
| `latitude`, `longitude` | int | Location set in the app, in 1/10000 of a degree. |
| `manufacturer_name` | str | `TP-LINK` or `TP-Link`. |
| `updating` | bool | Children only: whether the child is installing a firmware. |
| `firmware_status` | str | Children only: `OK` outside an upgrade. |
| `rssi` | int | Children only: signal of the radio link to the hub, in dBm. |
| `parent_device_id` | str | Children only: `dev_id` of the hub. |

A child also appears in the child list of its hub (`getChildDeviceList`, see [camera-hubs.md](../camera-hubs.md)), where its name is the member `alias`.

### Device name

The name is `device_alias`. It is written with:

```json
{"method": "setDeviceAlias", "params": {"system": {"sys": {"dev_alias": "Front door"}}}}
```

A name that is too long is refused with `-63103` (DEVICE_NAME_EXCESSIVE). Unconfirmed: the maximum length; a write of increasing lengths on one device would give it. A child is renamed by relaying the same request through its hub; its new name then shows as `alias` in the child list. Unconfirmed: whether every child firmware accepts the relayed write; a write to a C420 paired with an H200 would confirm it.

### Integration

- `custom_components/tapo_kasa/client/device.py` builds `TapoKasaDeviceInfo` from the identity: the name is the first non-empty of `device_alias`, `alias`, the Base64-decoded `nickname` (chime dialect) and the model; the firmware version is `sw_version` (or `sw_ver`, `fw_ver` in the other dialects); the hardware version is `hw_version` (or `hw_ver`); the MAC address is normalised. `DEVICE_INFO` in `client/catalog.py` is the only read a refresh cannot do without.
- `custom_components/tapo_kasa/coordinator.py` keeps the device registry in step with the name, model, hardware version and firmware version read at each refresh, so a name changed in the Tapo app shows up in Home Assistant at the next refresh.
- Renaming from Home Assistant (`setDeviceAlias`): Not implemented.

## Firmware

Every device of the camera dialect lists the `firmware` component. The firmware is handled by four requests: the state of the upgrade machinery, the offer the device holds, the check that renews the offer with the vendor cloud, and the install. The automatic update settings have their own read and write.

### Version format

`sw_version` of `getDeviceInfo` is the running firmware. Its form is dotted numbers, the word `Build`, a build date, then a release tag: `1.2.5 Build 250114 Rel.51234n`. Cameras and doorbells write the date as six digits (`yymmdd`), hubs as eight (`yyyymmdd`), and a device may use both forms in different places. Two versions compare by their numbers first, then by their build date once both dates are brought to eight digits.

### State of the upgrade machinery

```json
{"method": "getFirmwareUpdateStatus", "params": {"cloud_config": {"name": "upgrade_status"}}}
```

Answer `{"cloud_config": {"upgrade_status": {...}}}`:

| Member | Type | Values |
|---|---|---|
| `state` | str | `normal` outside an upgrade. Unconfirmed: the values during a download and a flash; a read every few seconds during an install would give them. |
| `lastUpgradingSuccess` | bool | Whether the last upgrade succeeded. `false` stays reported after a failed upgrade, possibly long after, so only a change from `true` to `false` during an install means that install failed. |

A child answers the same read through its hub. A hub also reports, for each paired camera, `updating` (bool) and `firmware_status` (`OK`) in its child list and in the identity of the child.

### Firmware offered

```json
{"method": "getCloudConfig", "params": {"cloud_config": {"name": ["upgrade_info"]}}}
```

Answer `{"cloud_config": {"upgrade_info": {...}}}`:

| Member | Type | Values |
|---|---|---|
| `type` | int | `0` when nothing is offered, `1` seen with an offer. Unconfirmed: the meaning of other values (forced or optional update); an offer flagged as mandatory in the Tapo app would tell. |
| `version` | str | Version offered, in the form of `sw_version`; `""` when nothing is offered. |
| `release_date` | str | Date of the offered firmware, `YYYY-MM-DD`; `""` when nothing is offered. |
| `release_log` | str | Release notes; line breaks are written as the two characters backslash and `n`; `""` when nothing is offered. |

The device answers this read from what it kept at its last check, without contacting the vendor cloud. A device that never reached the internet always answers empty strings.

### Checking with the vendor cloud

```json
{"method": "checkFirmwareVersionByCloud", "params": {"cloud_config": {"check_fw_version": "null"}}}
```

The value is the four-letter text `null`, not a JSON null. The device asks the vendor cloud for a new firmware and stores the answer, which the next `getCloudConfig` returns; sending both requests in the same batch, check first, is the usual way to read a fresh offer. A device kept off the internet refuses the check with an error code. Unconfirmed: whether the offer is already renewed when the check answers or only some seconds later; a batch of the check and the read on a device that has an update pending would tell.

### Installing

The install exists only in the native form:

```json
{"method": "do", "cloud_config": {"fw_download": "null"}}
```

The device downloads the firmware it was offered, flashes it and restarts; the control channel stops answering while it flashes and restarts. Unconfirmed: the usual duration of an install (a few minutes is expected); timing an install on a mains camera would give it. A battery camera that is too low refuses with `-90404` (CAMERA_UPDATE_LOW_ENERGY). Some cameras keep answering `state` `normal` for some seconds after they accepted the request. A child is upgraded by relaying the same native request through its hub. Unconfirmed: the battery threshold behind `-90404`, and whether a hub refuses an install while one of its children is upgrading.

After an install, the login scheme of the control channel may change (a firmware may move a camera to the TPAP login, see [tpap.md](../../protocols/tpap.md) and [camera-channel.md](../../protocols/camera-channel.md)); a client that keeps its first transport then fails every login until it identifies the device again.

### Automatic update

```json
{"method": "getFirmwareAutoUpgradeConfig", "params": {"auto_upgrade": {"name": ["common"]}}}
```

Answer `{"auto_upgrade": {"common": {...}}}`:

| Member | Type | Values |
|---|---|---|
| `enabled` | str | `on`, `off`. |
| `time` | str | `HH:MM`, start of the update window, local time; `03:00` on most devices. |
| `random_range` | numstr on cameras, int on hubs | Spread of the update start, `"120"` on cameras, `120` or `30` on hubs. Unconfirmed: the unit (minutes is the likely one, matching the two-hour window the Tapo app describes); a device updating automatically and the time it restarted would confirm it. |

Write:

```json
{"method": "setFirmwareAutoUpgradeConfig", "params": {"auto_upgrade": {"common": {"enabled": "on", "time": "03:00", "random_range": 120}}}}
```

`random_range` is sent as the JSON integer `120` whatever the device reports; `time` may be left out to keep the current time. The read is not answered by a child through its hub. Unconfirmed: whether a child follows the setting of its hub.

### Chime

The D100C uses the requests of its own dialect: `get_latest_fw` (`fw_ver`, `need_to_upgrade`, `release_date`, `release_note`), `get_fw_download_state` (`download_progress` in percent, `status`, `upgrade_time` and `reboot_time` in seconds), `fw_download` to install and `get_auto_update_info` for the automatic update. See [chimes.md](../chimes.md).

### Integration

Implemented in `custom_components/tapo_kasa/update.py` (`UPDATES`, `TapoKasaUpdate`), one update entity per device, key `firmware`, device class `firmware`, no translation key (Home Assistant names it "Firmware"), category configuration for the camera dialect and diagnostic for the chime. `PARALLEL_UPDATES` is 0.

| Aspect | Behaviour |
|---|---|
| Reads | `FIRMWARE_LATEST` (`getCloudConfig`), `FIRMWARE_STATUS` (`getFirmwareUpdateStatus`) and `AUTO_UPGRADE` (`getFirmwareAutoUpgradeConfig`, root only) in `client/catalog.py`, at every refresh. |
| Installed version | `sw_version` of the identity. |
| Latest version | `upgrade_info.version` when it is a non-empty text, cut to 128 characters (`LABEL_LENGTH` in `custom_components/tapo_kasa/client/models.py`, as for every name, model and version a device sends); an offer that is not newer than the installed version (numbers, then build date with six-digit dates prefixed `20`, `_VERSION` and `_version_key`) is shown as the installed version, so it cannot be installed again. |
| Release notes | `release_log` with each backslash-`n` turned into a line break, stripped; the release summary is cut to 255 characters (254 and an ellipsis). The `release notes` feature is offered only when there are notes. |
| In progress | `upgrade_status.state` present and not `normal`, or `basic_info.updating` true (children), or an install started from the entity. No percentage is shown for the camera dialect. |
| Automatic update | The entity reports `auto_update` when `auto_upgrade.common.enabled` is `on`. |
| Check | `checkFirmwareVersionByCloud` five minutes after the entity is added (`_FIRST_CHECK_DELAY`), then every 24 hours (`_CHECK_INTERVAL`), followed by a refresh. Skipped while installing, while the device is offline, and while the entry is due to reload, as after an installation on the device reached directly (the reloaded entity plans its own checks); a refusal is logged at debug level ("Firmware check of %s refused") and the offer stays as it is. This is the only request of the integration that makes a device contact the vendor cloud. |
| Install | Native `do` `{"cloud_config": {"fw_download": "null"}}`, then a refresh every 15 seconds (`_INSTALL_POLL`). The entity stays available while the device restarts. It succeeds when `sw_version` changes; it fails, with the translated error `update_install_failed` ("The device did not install the new firmware"), when after 60 seconds (`_INSTALL_GRACE`) the device reports no upgrade and either went down meanwhile or newly reports `lastUpgradingSuccess` false; it gives up after 30 minutes (`_INSTALL_TIMEOUT`, error `update_install_timeout`). `-90404` gives `update_low_battery` ("The battery is too low to update the firmware"). A wait ended by the removal of the entity, as when the entry reloads, succeeds when the device was last read with another firmware, as after a planned refresh that saw the new firmware and reloaded the entry for it, and fails with `update_install_interrupted` otherwise. The check is sent again after a success, unless the entry reloads for the new firmware, whose new entity plans its own checks. |
| Children | Same entity, requests relayed through the hub; no `auto_update` (the read is root only). |
| Chime | Latest version `fw_ver` when `need_to_upgrade` is true, notes `release_note`, percentage `download_progress` while `status` is not 0 or the progress is between 1 and 99; no check and no install (Not implemented). |
| New firmware | A refresh of the device reached directly that reports another `sw_version` than the one the setup of its entry read reloads the entry, once, outside the setup and the unload, logged at info level ("Reloading <entry title> because its firmware changed from <old> to <new>", `_async_follow_firmware` in `custom_components/tapo_kasa/coordinator.py`): the component list, which decides the reads and the entities, is read only when the device is connected. Whether Home Assistant, the Tapo app or the device installed the firmware makes no difference. A camera paired with a hub needs no reload: the hub reads its components again once it lists it with another firmware. |
| Login change after an update | A device that answers with another login scheme, or that turns local applications away, has its entry reloaded once (`async_schedule_reload` in `custom_components/tapo_kasa/coordinator.py`); the setup then identifies it again, and raises the repair issue `login_scheme` when the scheme cannot be used, or `third_party_compatibility` (see [integration/architecture.md](../../integration/architecture.md#repairs)). |

The automatic update switch is described in [Integration entities](#integration-entities). The update time (`time`): Not implemented.

## Restart

```json
{"method": "rebootDevice", "params": {"system": {"reboot": "null"}}}
```

The device may restart before it answers: a time-out or a dropped connection is the normal outcome, and the session it had is gone after the restart. Once it is back it must be logged in afresh. Unconfirmed: how long a restart takes on each model; timing the return of the control channel would give it. Sending the request again, as a retry would, restarts the device twice or fails against a device that is starting. A hub restarts with its own radio link, and its children are unreachable until it is back.

Unconfirmed: whether a child accepts `rebootDevice` relayed through its hub; a relayed request to a C420 would confirm it.

The chime restarts with `device_reboot` and the delay in seconds, `{"delay": 1}` (see [chimes.md](../chimes.md)).

### Integration

Implemented by the button `restart` (device class `restart`, Home Assistant names it "Restart", category configuration) in `custom_components/tapo_kasa/button.py`, for a device reached directly only (`exists_fn=is_root`): children get no restart button (Not implemented). `_async_restart` sends the request once with no retry (`retries=0`), sends it a second time only when the device refused the session (the device then did nothing), takes a time-out as a device that is restarting, and forgets the session (`protocol.reset()`). The chime button sends `device_reboot` with `{"delay": 1}`.

## Scheduled restart

Most cameras, doorbells and hubs can restart themselves on a schedule set in the Tapo app; `module_spec` lists `timing_reboot` on cameras (see [Capabilities](#capabilities)).

```json
{"method": "getReboot", "params": {"timing_reboot": {"name": ["reboot"]}}}
```

Answer `{"timing_reboot": {"reboot": {...}}}`:

| Member | Type | Values |
|---|---|---|
| `enabled` | str | `on`, `off`. |
| `time` | str | `HH:MM:SS`, local time, such as `03:00:00`. |
| `day` | numstr | Day of the week. `"7"` is the usual value. Unconfirmed: the numbering (`7` as Sunday or as every day); the Tapo app set to another day would tell. |
| `random_range` | numstr | Spread of the restart, `"30"`. Unconfirmed: the unit (minutes is the likely one). |
| `last_reboot_time` | numstr | Unix time of the last restart started by the schedule; a restart from the app or from a request does not change it. `"0"` before the first one. |

Write the whole schedule, as read, with the members changed:

```json
{"method": "setReboot", "params": {"timing_reboot": {"reboot": {"enabled": "on", "time": "03:00:00", "day": "7", "random_range": 30}}}}
```

`last_reboot_time` is not written. The C100 refuses `getReboot` with `-40210`; it has no schedule. Unconfirmed: whether a device keeps `time` and `day` when a write leaves them out; a write of `enabled` alone followed by a read would tell.

### Integration

- `REBOOT_SCHEDULE` (`getReboot`, root only) in `client/catalog.py`, read at every refresh.
- Switch `auto_reboot` ("Automatic reboot", category configuration) in `custom_components/tapo_kasa/switch.py`: on when `enabled` is `on`; the write is built by `_reboot_params`: `enabled`, then `time` and `day` as read, then `random_range` as a JSON integer when read; members the device does not report are left out.
- Select `reboot_time` ("Automatic reboot time", category configuration, disabled by default) in `custom_components/tapo_kasa/select.py`: options every 30 minutes from `00:00` to `23:30` (`_REBOOT_TIMES`); the current option is the first five characters of `time` when it is one of them; the write sends the whole schedule as read, without `last_reboot_time`, with `time` set to the option followed by `:00` (`_reboot_choices`); `random_range` then goes back in the type it was read in.
- Sensor `last_automatic_reboot` ("Last automatic reboot", timestamp, diagnostic) in `custom_components/tapo_kasa/sensor.py`, from `last_reboot_time`; 0 or an unreadable number gives no value.
- The day of the schedule: Not implemented.

## Factory reset

No request of the control channel is known to reset a camera, a doorbell or a camera hub to factory settings. A reset is done with the reset button of the device, as the vendor's manual describes. After a reset the device forgets its network, its cloud binding and its camera account, and waits to be set up again (onboarding, see [Network scan and join](#network-scan-and-join)). A device kept on factory settings and set up without internet access is one way around the third-party compatibility requirement (see [Accounts and third-party compatibility](#accounts-and-third-party-compatibility)).

A device still in its factory state refuses the login with `-40405` (DEVICE_FACTORY), and one without a password with `-90000` (FFS_NONE_PWD); see [camera-channel.md](../../protocols/camera-channel.md).

Integration: Not implemented.

## Clock and time zone

A device keeps a UTC clock, a time zone and a daylight saving time (DST) rule. It takes its time from time servers over the internet when its time source is NTP, and shows it as local time in its recordings, its on-screen date and its events. The control channel reads all three and writes the time zone; it has no request that sets the clock. Mains cameras and doorbells take a clock setting over ONVIF.

### Time zone

```json
{"method": "getTimezone", "params": {"system": {"name": ["basic"]}}}
```

Answer `{"system": {"basic": {...}}}`:

| Member | Type | Values |
|---|---|---|
| `timezone` | str | `UTC+HH:MM` or `UTC-HH:MM`, such as `UTC+01:00`; an offset of zero is written `UTC-00:00`. |
| `zone_id` | str | IANA time zone name, such as `Europe/Paris`. |
| `timing_mode` | str | Time source: `ntp` (time servers) or `manual`. Absent on hubs. |

`timezone` is the *standard* offset of the zone, the one outside DST; the device adds DST itself according to its DST rule. It is not the offset in force during summer, and on some devices it does not even match `zone_id` (an offset left from an earlier zone). The offset in force is found from the clock read (below), not from `timezone`.

Write:

```json
{"method": "setTimezone", "params": {"system": {"basic": {"timezone": "UTC+01:00", "zone_id": "Europe/Paris"}}}}
```

`timing_mode` may be sent in the same section. Unconfirmed: whether a device sends a new DST rule after `zone_id` changes without a connection to the internet; a device kept off the internet, its zone changed and `getDstRule` read again, would tell.

### Clock

```json
{"method": "getClockStatus", "params": {"system": {"name": "clock_status"}}}
```

Answer `{"system": {"clock_status": {...}}}`:

| Member | Type | Values |
|---|---|---|
| `seconds_from_1970` | int | UTC clock, Unix time in seconds. |
| `local_time` | str | Local wall-clock time, `YYYY-MM-DD HH:MM:SS`, DST included. |

The offset in force is `local_time` minus `seconds_from_1970`. A device on factory settings shows the same value in both (local time equal to UTC); a hub that never reached a time server reports a clock in 1984. Children answer the read through their hub.

### Daylight saving rule

```json
{"method": "getDstRule", "params": {"system": {"name": "dst"}}}
```

Answer `{"system": {"dst": {...}}}`:

| Member | Type | Values |
|---|---|---|
| `enabled` | numstr | `"1"` when DST applies, `"0"` otherwise. |
| `synced` | numstr | `"1"` when the rule came from the vendor cloud. |
| `has_rule` | numstr | `"1"` when the device holds a rule. |
| `dst_rule` | str | The whole rule as one text, `DST-hh:mm,Mm.w.d/hh:mm:ss,Mm.w.d/hh:mm:ss`: the offset from UTC in force during DST, written with its sign reversed as in a POSIX `TZ` text (`DST-02:00` stands for UTC+02:00), then the start and the end of DST, each as month `m`, week `w` of the month (`5` for the last) and day `d` of the week (`0` for Sunday), followed by the local time of the change. `DST-02:00,M3.5.0/02:00:00,M10.5.0/03:00:00` is the rule of central Europe (last Sunday of March at 02:00, last Sunday of October at 03:00), `DST-03:00,M3.5.0/03:00:00,M10.5.0/04:00:00` that of the zone Europe/Athens. |

Older firmware reports numbered members instead of `dst_rule`:

| Member | Type | Values seen (C200 on 1.3.15, central European zone) |
|---|---|---|
| `dst_offset` | str | `DST-02:00`. |
| `dst_local_start`, `dst_local_end` | str | `3.5.0/02:00:00` and `10.5.0/03:00:00`. |
| `dst_start_1`, `dst_end_1` | str | `2024:3:5:1:60` and `2024:10:4:1:60`. |
| `dst_savings_1` | numstr | `"60"`. |
| `dst_start_2`, `dst_end_2`, `dst_savings_2` | str | `"---"`. |

A C225 on 1.0.17, a C320WS and a C200 (hardware 3.0) on 1.4.2 report `enabled`, `synced`, `has_rule` and `dst_rule`, the rule written `DST-02:00,M3.5.0/02:00:00,M10.5.0/03:00:00` (`DST-03:00,M3.5.0/03:00:00,M10.5.0/04:00:00` in the zone Europe/Athens). The same C200 on 1.3.15 reported `enabled` `"0"` with `dst_start_1`, `dst_end_1`, `dst_savings_1`, `dst_start_2`, `dst_end_2`, `dst_savings_2`, `dst_offset`, `dst_local_start` and `dst_local_end`, and no `dst_rule`. Unconfirmed: which other firmware reports which form, and the meaning of the values of the numbered members (`dst_offset`, `dst_local_start` and `dst_local_end` are expected to carry the offset, the start and the end as `dst_rule` does, `dst_savings_1` the DST shift in minutes, and `dst_start_1` and `dst_end_1` the year and the days of the changes); reads of each form on several firmware lines would tell.

The rule is filled, and `enabled` turns to `"1"`, only once the device reached the internet (or after a restart that followed). A device set up and kept off the internet may therefore have no DST rule: its local time is then one hour off during summer, whatever the time zone and the clock say. Some 1.3.x firmware adds the meta members `.name` and `.type`.

### Time source

`timing_mode` `ntp` makes the device take its time from time servers. The network diagnosis (see [Diagnose mode and logs](#diagnose-mode-and-logs)) reports the failures of that path: `-69062` (CLOUD_NTP_NO_RESPONSE), `-69063` (CLOUD_GET_WRONG_TIME), `-69064` (SNTP_SRV_NO_RESPONSE), `-69065` (SNTP_GET_WRONG_TIME). A device that cannot reach any of them keeps running on its own clock, which drifts. Unconfirmed: which servers the device asks (the vendor's own or public NTP servers), whether writing `timing_mode` `manual` stops the synchronisation, and how much a clock drifts per day; a capture of the traffic of a camera and a week-long comparison of its clock would tell.

### Setting the clock

The camera dialect has no request that sets the clock. Mains cameras and doorbells set it through ONVIF (TCP 2020, path `/onvif/device_service`, see [events.md](../../protocols/events.md) for the service), authenticated with the camera account created in the Tapo app (WS-Security user name token):

```xml
<tds:SetSystemDateAndTime>
  <tds:DateTimeType>Manual</tds:DateTimeType>
  <tds:DaylightSavings>false</tds:DaylightSavings>
  <tds:UTCDateTime>
    <tt:Time><tt:Hour>13</tt:Hour><tt:Minute>5</tt:Minute><tt:Second>0</tt:Second></tt:Time>
    <tt:Date><tt:Year>2026</tt:Year><tt:Month>12</tt:Month><tt:Day>20</tt:Day></tt:Date>
  </tds:UTCDateTime>
</tds:SetSystemDateAndTime>
```

- The time is given in UTC and the `TimeZone` element is left out, so that the device keeps its own zone and applies its own DST rule. Sending the local time, or the local time with DST added, puts the clock one or two hours off. Unconfirmed: that a UTC time set while daylight saving time is in force gives the right local time on every model; a setting made in summer and read back with `getClockStatus` would confirm it.
- `DaylightSavings` is sent back as `GetSystemDateAndTime` reported it just before.
- `GetSystemDateAndTime` needs no credentials on most devices; its `UTCDateTime` block is optional in ONVIF and may be absent.
- Some firmware (C200 hardware 3 on 1.4.5, C120 on 1.4.3 and 1.9.1) refuses `SetSystemDateAndTime` with a fault whose text is `error time` during the whole month of February, every year, whatever the time sent. The setting works again from March.
- The network diagnosis reports `-69061` (ONVIF_SET_WRONG_TIME) for a time set through ONVIF that it considers wrong.
- Battery cameras and battery doorbells serve no ONVIF, and a camera paired with a hub has no address of its own on the LAN: no local way to set their clock is known, nor the clock of a camera hub, and the integration sets none of them. Unconfirmed: whether a camera hub serves ONVIF for itself or its children (see [camera hubs](../camera-hubs.md#events)). Unconfirmed: whether a child takes its time from its hub; the clock of a child compared with the clock of its hub after the hub was set would tell.

A C320WS logs `Set timing mode to MANUAL` when its clock is set through ONVIF, so that `timing_mode` turns to `manual`. Unconfirmed: whether every mains model applies the setting and changes its mode the same way; a `GetSystemDateAndTime` and a `getTimezone` after the setting would tell.

### Chime and hubs

The chime reads its time with `get_device_time` (`timestamp`, `time_diff` in minutes, `region`); see [chimes.md](../chimes.md). Hubs list the component `dateTime` where cameras list `timezone`, and their `getTimezone` answer has no `timing_mode`.

### Integration

| Feature | Status | Where |
|---|---|---|
| Time zone read | Implemented | `TIMEZONE` (`getTimezone`, every kind) in `client/catalog.py`. `_async_time_zone` in `custom_components/tapo_kasa/coordinator.py` turns `zone_id` into the time zone of the device, falling back to the time zone of Home Assistant when the device tells none or one unknown to the host; that zone dates the recordings (see [storage-and-recordings.md](storage-and-recordings.md)). |
| Time zone write | Implemented | Select `time_zone` ("Time zone", category configuration, disabled by default), `TapoKasaTimeZoneSelect` and `TIME_ZONE` in `custom_components/tapo_kasa/select.py`: options are every IANA zone known to the host, plus the device zone when the host does not know it; the current option is `zone_id`. The write is `setTimezone` with `zone_id` and the *standard* offset of the zone as `UTC±HH:MM` (`_time_zone_setting`, `_standard_offset`): the offset in force less the DST in force, and for a zone whose DST is negative in winter (Ireland) the lower of the offsets seen over the coming year. A zone unknown to the host is written back with the `timezone` the device reported. `timing_mode` is never written. |
| Clock read | Implemented | `CLOCK` (`getClockStatus`, every kind) in `client/catalog.py`, read at every refresh while an entity wants it. Sensor `device_time` ("Device time", device class timestamp, diagnostic, disabled by default) in `custom_components/tapo_kasa/sensor.py` shows `system.clock_status.seconds_from_1970`; the read also decides whether the button `sync_clock` exists, and gives a camera hub the time by which the trigger logs of its sub-GHz devices are aged. |
| DST rule | Partially implemented | `DST` (`getDstRule`, root only) in `client/catalog.py`, read at every refresh, shown only in the diagnostics. The redaction list (`TO_REDACT` in `custom_components/tapo_kasa/diagnostics.py`) names `start` and `end` together with `timezone`, `zone_id` and `local_time`, since they reveal the location; `dst_rule`, `dst_offset`, `dst_local_start`, `dst_local_end` and the numbered members are not in it and are shown as the device reports them. |
| Time source | Not implemented | `timing_mode` is neither shown nor written; a clock setting through ONVIF turns it to `manual` on a C320WS (see [Setting the clock](#setting-the-clock)). |
| Clock setting, on demand | Implemented | Button `sync_clock` ("Synchronize clock", category configuration, disabled by default), `CLOCK_BUTTONS` and `TapoKasaClockButton` in `custom_components/tapo_kasa/button.py`, for a device reached directly whose entry has ONVIF access (`onvif_factory` in `custom_components/tapo_kasa/events.py`: a device with RTSP streams, that is a mains camera or doorbell, and a camera account in the entry). It calls `async_set_clock` of `custom_components/tapo_kasa/clock.py`; an ONVIF authentication fault gives the translated error `camera_account_refused`. |
| Clock setting, kept in step | Implemented | Option `time_sync` ("Synchronize the clock", default off) of the options flow in `custom_components/tapo_kasa/config_flow.py`, offered only to an entry with a camera account. `async_start_clock` in `clock.py` starts a background task of the entry that sets the clock at setup and then every hour (`_SYNC_INTERVAL` 3600 s); the first failure after a success is logged as a warning ("Clock of %s not set: %s"), the following ones at debug level, and a return to success at info level. An entry without ONVIF access logs a warning once ("needs the camera account of a mains powered camera or doorbell"). |
| ONVIF time requests | Implemented | `TapoKasaOnvifClient.async_set_time` and `async_get_time`, `time_request` and `parse_system_time` in `custom_components/tapo_kasa/client/onvif.py`: the clock is read first to keep its `DaylightSavings` flag; a clock outside 1900 to 3000 (`_CLOCK_RANGE`) reads as absent; faults whose code or text contains `auth`, `invalidsecurity` or `failedcheck` (`_AUTH_MARKERS`) are authentication refusals. |
| February refusal | Implemented (tolerated) | A refusal is logged as described above and tried again every hour. |

## Network

### Link and Wi-Fi signal

```json
{"method": "getConnectionType", "params": {"network": {"get_connection_type": []}}}
```

The parameter may also be an empty object (`{}`); both forms are accepted. The answer is flat: its members sit directly in the result, not under a module.

| Member | Type | Values |
|---|---|---|
| `link_type` | str | `wifi` or `ethernet`. |
| `ssid` | str | Name of the Wi-Fi network, Base64 of its UTF-8 bytes (`RXhhbXBsZU5ldA==` is `ExampleNet`); `""` when the device is not associated. |
| `rssi` | numstr | Signal level in bars, `"0"` to `"4"`; `"-1"` when the device is not associated. Despite its name this member is not in dBm. |
| `rssiValue` | int | Signal strength in dBm, negative (such as `-57`); `0` when the device is not associated. |
| `channel` | int | Wi-Fi channel; only some devices report it (TD21). A TD21 on 1.1.5 gives it as a JSON number. |

A wired device answers `link_type` alone: a wired H200 answers `{"link_type": "ethernet"}`. Unconfirmed: what a camera with both an Ethernet port and Wi-Fi (`module_spec.network` `["wifi", "ethernet"]`) answers when it is wired; a wired C520WS would tell.

A child has no network of its own: it talks to its hub over the hub's radio link. Its signal is `basic_info.rssi` (int, dBm) of its identity and of the child list of the hub; see [camera-hubs.md](../camera-hubs.md). The child list also carries an `ipaddr` on a private network of the hub that is not reachable from the local network.

### IP address

```json
{"method": "getDeviceIpAddress", "params": {"network": {"name": ["wan"]}}}
```

Answer `{"network": {"wan": {...}}}`:

| Member | Type | Values |
|---|---|---|
| `ipaddr` | str | IPv4 address, such as `192.0.2.10`. |
| `netmask` | str | Network mask, such as `255.255.255.0`. |
| `gateway` | str | Default gateway, such as `192.0.2.1`. |
| `proto` | str | `dhcp`. Unconfirmed: the value for a fixed address set in the Tapo app (`static` is expected); a device given a fixed address would tell. |

Some 1.3.x firmware adds `.name` (`wan`) and `.type` (`interface`).

The C100, C101, C110, C210, C220, C225, C325WB, C720, D130 and TC40 announce
the component `staticIp`, whose name suggests that a fixed address can be
set on the device. Unconfirmed: its requests; a capture of the Tapo app
setting a fixed address would give them. Integration: Not implemented (the
address is neither read nor set; the `proto` member is not shown).

### Wi-Fi backup network (hubs)

A hub can keep a second Wi-Fi network for its cameras:

```json
{"method": "getWifiBackup", "params": {"hub_manage": {"name": "wifi_backup"}}}
```

Unconfirmed: the members of the answer; a read on an H200 would give them.

### Network scan and join

A device being set up, or one that is moved to another network, is scanned and joined with two requests of the `onboarding` module. Both are sent as single direct requests, not inside a batch:

```json
{"method": "scanApList", "params": {"onboarding": {"scan": {}}}}
```

The answer `{"onboarding": {"scan": {...}}}` holds `ap_list`, a list of networks with `ssid`, `bssid`, `auth` and `encryption` (small integers; pairs seen: 0/0, 0/3, 3/2, 3/3, 4/2, 4/3, 5/2), `rssi` (level 0 to 4, not dBm) and, on TD21, `channel`; `wpa3_supported` (bool); and on some models (C101, C325WB 1.4.4, C460, TD21) `public_key`, a PEM text holding a 1024-bit RSA key.

```json
{"method": "connectAp", "params": {"onboarding": {"connect": {"ssid": "ExampleNet", "bssid": "00:00:5E:00:53:10", "auth": 4, "encryption": 3, "rssi": 4, "password": "<encrypted passphrase>"}}}}
```

The five members other than `password` are copied unchanged from the scan entry of the network. `password` is the standard Base64 of the RSA encryption (PKCS#1 v1.5 padding) of the UTF-8 passphrase under the key of the scan, or under the built-in key given in [Accounts and third-party compatibility](#accounts-and-third-party-compatibility) when the scan gave none. The device switches network at once and usually does not answer: a time-out or a dropped connection is the expected outcome; an error code actually returned is a failure. Unconfirmed: whether a device that cannot join the new network falls back to its previous one, and after how long; a join with a wrong passphrase would tell. The state of the join is read with `getConnectStatus`, `{"onboarding": {"get_connect_status": {}}}`, answered `{"onboarding": {"get_connect_status": {"status": 0}}}` (the H200 adds `current_ssid` and `err_code`).

### Integration

| Feature | Status | Where |
|---|---|---|
| Link and signal | Implemented | `CONNECTION` (`getConnectionType`, root only) in `client/catalog.py`. Sensors in `custom_components/tapo_kasa/sensor.py`, all diagnostic: `signal_strength` (device class signal strength, dBm, measurement, disabled by default) from `rssiValue`, only negative values kept (`_dbm`); `signal_level` ("Signal level", bars, measurement) from `rssi`, `-1` read as no value (`_level`); `link_type` ("Link type", enumeration `wifi` "Wi-Fi", `ethernet` "Ethernet", `TapoKasaLinkType`); `ssid` ("SSID", disabled by default) Base64-decoded by `decode_text` of `client/device.py`, which keeps the text as it is when it is not Base64. |
| Signal of a child | Implemented | Sensor `signal_strength` from `device_info.basic_info.rssi` of the identity of the child (`exists_fn=is_child`). |
| Signal of the chime | Implemented | `signal_strength` from `rssi`, `signal_level` from `signal_level`, `ssid` of `get_device_info` (see [chimes.md](../chimes.md)). |
| IP address | Implemented | `IP_ADDRESS` (`getDeviceIpAddress`, root only) in `client/catalog.py`, read at every refresh while the entity is enabled. Sensor `ip_address` ("IP address", diagnostic, disabled by default) in `custom_components/tapo_kasa/sensor.py` shows `network.wan.ipaddr`; the diagnostics redact `ipaddr`, `netmask` and `gateway`. |
| Wi-Fi backup, scan, join | Not implemented | none |

## Cloud connection and services

The camera dialect has no known request that tells whether the device is connected to the vendor cloud. The components related to the cloud are `iotCloud` (cloud link), `tapoCare` and `needSubscriptionServiceList` (paid services); `module_spec.device_share` lists `cloud_storage` and `module_spec.cloud_storage_version` its version. The paid services are listed by:

```json
{"method": "getTapoCareServiceList", "params": {"tapo_care": {"name": ["service_list"]}}}
```

Unconfirmed: the members of that answer; a read on a camera with and without a subscription would give them.

The network diagnosis (see [Diagnose mode and logs](#diagnose-mode-and-logs)) reports `-69060` (CLOUD_LINK_DOWN) when the cloud link is down. The chime has its own cloud state read, `get_connect_cloud_state` (`status` 0, Unconfirmed as meaning connected; see [chimes.md](../chimes.md)).

A device works on the local network without the cloud: the control channel, the media service, RTSP and ONVIF need no internet access. What stops without it: the firmware check and install, the DST rule (see [Daylight saving rule](#daylight-saving-rule)), the time from time servers, the push notifications of the Tapo app, cloud recordings and remote access from the app.

Integration: Not implemented (no entity shows the cloud state). The firmware check of the update entity is the only request of the integration that makes a device contact the cloud.

## Status LED

```json
{"method": "getLedStatus", "params": {"led": {"name": ["config"]}}}
```

Answer `{"led": {"config": {"enabled": "on"}}}`. `enabled` is `on`, `off` or, on devices whose `led` component is version 2 (doorbells such as D130 and TD21), `auto`. Hubs add `.name` and `.type` meta members.

Write:

```json
{"method": "setLedStatus", "params": {"led": {"config": {"enabled": "off"}}}}
```

Every camera, doorbell, child and camera hub lists the `led` component. Unconfirmed: whether `setLedStatus` accepts `auto` back on a device that reported it; a write of `auto` to a D130 would confirm it. The chime stores the opposite, `led_off` (0 or 1) in `get_device_info`, written with `set_led_off` (see [chimes.md](../chimes.md)). The status LED is also listed with the image settings in [image-and-light.md](image-and-light.md).

Integration: Implemented by the switch `led` ("LED", category configuration) in `custom_components/tapo_kasa/switch.py`, from `LED` (`getLedStatus`, gated by the `led` component) in `client/catalog.py`: on unless `enabled` is `off`, so `auto` reads as on; the write sends `on` or `off`, never `auto`. For the chime the same key reads `led_off` and writes `set_led_off` with the reversed number.

## Audio settings

Cameras and doorbells list the `audio` component (versions 2 and 3); the TD21 also lists `audioCapability` and `audioSourceCapability` (version 1 each; Unconfirmed: the meaning of the latter, likely the sources the device can play). The speaker plays sound sent through the media service and the microphone feeds the streams and the recordings; playback and talk themselves are described in [media.md](../../protocols/media.md). Hubs have no audio settings.

### Reading the settings

```json
{"method": "getAudioConfig", "params": {"audio_config": {"name": ["speaker", "microphone", "record_audio"]}}}
```

The native form `{"method": "get", "audio_config": {"name": ["speaker", "microphone"]}}` answers the same content on devices reached directly. `record_audio` is answered only when it is named in the request; legacy firmware (C100 on 1.3.x) does not answer it at all. A child answers three more sections, named or not: `record_audio`, `microphone_algo` and `speaker_algo`.

Answer `{"audio_config": {...}}`, section `microphone`:

| Member | Type | Values |
|---|---|---|
| `volume` | numstr | `"0"` to `"100"`, such as `"85"`. |
| `mute` | str | `on` (muted), `off`. Absent on some devices (a C200 on legacy firmware, battery cameras paired with a hub). |
| `noise_cancelling` | str | `on`, `off`. Absent where `mute` is absent. |
| `echo_cancelling` | str | `on`, `off`. Absent on legacy firmware and on children. |
| `factory_noise_cancelling` | str | `on`, `off`; only on a few models. Unconfirmed: its meaning (the factory default of noise cancelling is the likely one). |
| `encode_type` | str | Codec of the microphone audio: `G711alaw` (most devices), `G711ulaw`, `G711` (legacy firmware). |
| `sampling_rate` | numstr | In kHz: `"8"` (most devices) or `"16"`. |
| `channels` | numstr | `"1"`. |
| `bitrate` | numstr | In kbit/s: `"64"` or `"128"`; absent on some devices. |
| `input_device_type` | str | `MicIn`; absent on legacy firmware. |

Section `speaker`:

| Member | Type | Values |
|---|---|---|
| `volume` | numstr | `"0"` to `"100"`, such as `"70"`. |
| `mute` | str | `on`, `off`. Absent on legacy firmware and on children. |
| `output_device_type` | str | `SpeakerOut`; absent on legacy firmware. |

Section `record_audio`: `enabled`, `on` or `off`, whether the recordings on the memory card carry sound.

Sections of children only: `microphone_algo` `{"aec": "on", "hs": "off", "ns": "off", "sys_aec": "on"}` and `speaker_algo` `{"hs": "off", "ns": "off"}`. Unconfirmed: the meaning of `hs` and `ns` (howling suppression and noise suppression are the likely ones) and whether they can be written.

### Audio capability

```json
{"method": "get", "audio_capability": {"name": ["device_speaker", "device_microphone"]}}
```

Native form only, devices reached directly only. In this answer a digit tells whether a setting exists, where the configuration holds the setting itself (`mute` is `"1"` here and `"off"` there).

| Section | Member | Type | Values |
|---|---|---|---|
| `device_microphone` | `encode_type` | list of str | One codec, as in the configuration: `["G711alaw"]`. |
| `device_microphone` | `sampling_rate` | list of numstr | `["8"]` or `["8", "16"]`. |
| `device_microphone` | `channels` | numstr | `"1"`. |
| `device_microphone` | `aec`, `half_duplex`, `volume`, `mute`, `noise_cancelling`, `echo_cancelling` | numstr | `"1"` when the setting exists, `"0"` otherwise. |
| `device_speaker` | `decode_type` | list of str | Codecs the speaker plays: `["G711"]` (legacy), `["G711alaw"]`, `["G711alaw", "G711ulaw"]`. |
| `device_speaker` | `sampling_rate` | list of numstr | `["8"]` or `["8", "16"]`. |
| `device_speaker` | `channels` | numstr | `"1"`. |
| `device_speaker` | `volume`, `mute`, `output_device_type` | numstr | `"1"` or `"0"`. |
| `device_speaker` | `system_volume` | numstr | `"80"` to `"100"`. Unconfirmed: its meaning (a cap of the speaker volume is the likely one). |

### Writing the settings

| Setting | Request |
|---|---|
| Speaker volume | `{"method": "setSpeakerVolume", "params": {"audio_config": {"speaker": {"volume": 70}}}}` |
| Microphone volume | `{"method": "setMicrophoneVolume", "params": {"audio_config": {"microphone": {"volume": 85}}}}` |
| Microphone mute | `{"method": "setMicrophoneVolume", "params": {"audio_config": {"microphone": {"mute": "on"}}}}` |
| Noise cancelling | `{"method": "setMicrophoneVolume", "params": {"audio_config": {"microphone": {"noise_cancelling": "on"}}}}` |
| Recording audio | `{"method": "setRecordAudio", "params": {"audio_config": {"record_audio": {"enabled": "on"}}}}` |

The method name `setMicrophoneVolume` is the same for the three microphone settings. Volumes are accepted as JSON integers. The native form `{"method": "set", "audio_config": {...}}` writes the same sections. Unconfirmed: the request that writes `echo_cancelling` and the speaker `mute` (the same methods with these members are the likely ones), and whether volumes written as digits in a string are accepted too; writes on a C225 would tell.

### Quirks

- Some hubs answer a batch that holds `getAudioConfig` with a broken batch answer, which also loses the other reads of the batch; the read must not be sent to a hub.
- A recording of a device whose microphone is G.711 A-law at 8 kHz carries that audio; the integration uses `sampling_rate` to convert recordings (see [storage-and-recordings.md](storage-and-recordings.md)).
- Unconfirmed: firmware 1.3.2 of the C121 changed the audio of its recordings, and a return to the earlier firmware restored it; what changed is unknown, and an `audio_config` read on both firmware versions would tell.

### Integration

| Feature | Status | Entity |
|---|---|---|
| Read | Implemented | `AUDIO` (`getAudioConfig` with the three sections, cameras and doorbells only, never hubs) in `client/catalog.py`. |
| Speaker volume | Implemented | Number `speaker_volume` ("Speaker volume", slider 0 to 100, step 1, category configuration) in `custom_components/tapo_kasa/number.py`, written with `setSpeakerVolume` as a JSON integer (`_integer`). |
| Microphone volume | Implemented | Number `microphone_volume` ("Microphone volume", same range) written with `setMicrophoneVolume`. |
| Microphone | Implemented | Switch `microphone` ("Microphone", category configuration) in `custom_components/tapo_kasa/switch.py`: on while `mute` is `off`, written reversed (`_reversed_text`) with `setMicrophoneVolume`. |
| Noise cancelling | Implemented | Switch `noise_cancellation` ("Noise cancellation") written with `setMicrophoneVolume`. |
| Recording audio | Implemented | Switch `record_audio` ("Record audio") written with `setRecordAudio`. |
| Echo cancelling, speaker mute, codec, bitrate, children's audio algorithms, audio capability | Not implemented | none |
| Speaker playback | Implemented elsewhere | Media player of the speaker, see [media.md](../../protocols/media.md). |

### Music (baby monitors)

Baby monitors (C840) hold tracks of their own (lullabies) and play them on their speaker by themselves. The music is driven over the control channel, not the media service.

| Direction | Method | Parameters | Answer or effect |
|---|---|---|---|
| Read | `getMusicConfig` | `{"music": {"get_music_config": 0}}` | Flat `play_state`, `songindex`, `volume`, `playmode` |
| Read | `getMusicList` | `{"music": {"get_music_list": 0}}` | Flat `music_list`, a list of `{"index", "music_name"}` |
| Write | `setMusicState` | `{"music": {"set_music_play_state": {"state": 1, "songindex": 2}}}` | `state` 1 plays, 2 pauses; `songindex`, optional, chooses the track |
| Write | `setMusicConfig` | `{"music": {"config": {"playmode": 1}}}` or `{"music": {"config": {"volume": 40}}}` | Sets the repeat mode or the volume |
| Read | `getMusicCapability` | `{"music": {"name": "capability"}}` | Unconfirmed: the limits of the player |

| Member | Values |
|---|---|
| `play_state` | `Playing`, `Pause` |
| `songindex` | Index of the current track, a number, as text on some firmware |
| `volume` | 0 to 100 |
| `playmode` | 0 repeats the current track, 1 repeats the list; there is no mode without repeat |
| `index`, `music_name` | Index of a track, a number or a text of digits, and its name |

Unconfirmed: the music configuration also holds `timeoutperiod`, a timer after which the music stops by itself; its unit and its values are unknown, and a read after the timer is changed in the Tapo app would give them. Unconfirmed: whether the cameras paired with a hub answer these requests.

Integration: the media player `music_player` (`TapoKasaMusicPlayer` and `MUSIC_PLAYERS` in `custom_components/tapo_kasa/media_player.py`, reads `MUSIC_CONFIG` and `MUSIC_LIST` in `client/catalog.py`) exists on any camera or doorbell whose music configuration reports a `play_state` text, and shows no state for a `play_state` other than the two above. It plays, pauses, picks a track by its name (as a source; since the list comes from the device, at most the first 64 names are offered as sources, any name longer than 255 characters is left out, and a list cut either way is logged once at debug level, `_offered` in `custom_components/tapo_kasa/entity.py`), moves to the next or previous track around the list in the order of the indexes, sets the volume and the repeat mode (repeat off is written as 1, list repeat), and reads the device again after each action. Status: Implemented. The auto-off timer (`timeoutperiod`) and the capability read: Not implemented.

## Notifications

Push notifications are sent by the device to the Tapo app through the vendor cloud when it detects something. Cameras and doorbells list the `msgPush` component.

```json
{"method": "getMsgPushConfig", "params": {"msg_push": {"name": ["chn1_msg_push_info"]}}}
```

Answer `{"msg_push": {"chn1_msg_push_info": {...}}}`:

| Member | Type | Values |
|---|---|---|
| `notification_enabled` | str | `on`, `off`: whether the device sends notifications at all. |
| `rich_notification_enabled` | str | `on`, `off`: whether a notification carries a picture. |

Write one or both members:

```json
{"method": "setMsgPushConfig", "params": {"msg_push": {"chn1_msg_push_info": {"notification_enabled": "off"}}}}
```

The section is always `chn1_msg_push_info`: a dual-lens camera has no separate setting for its second lens. Unconfirmed: whether every child accepts the write relayed through its hub; a write to a child would confirm it. The events that trigger a notification are chosen in the detection settings (see [detection.md](detection.md)), and the alarm that may go with them in [alarm.md](alarm.md).

Integration: Implemented by the switches `notifications` ("Notifications", category configuration) and `rich_notifications` ("Rich notifications", category configuration, disabled by default) in `custom_components/tapo_kasa/switch.py`, from `NOTIFICATIONS` (`getMsgPushConfig`, cameras and doorbells) in `client/catalog.py`; each writes its own member only.

## Media encryption

The media service (TCP 8800, see [media.md](../../protocols/media.md)) may encrypt the streams it sends.

```json
{"method": "getMediaEncrypt", "params": {"cet": {"name": ["media_encrypt"]}}}
```

Answer `{"cet": {"media_encrypt": {"enabled": "on"}}}`. Written with `setMediaEncrypt`, `{"cet": {"media_encrypt": {"enabled": "off"}}}`. Cameras, doorbells, hubs and children answer the read. The C225, C325WB and TD21 announce the component `encryption`, but the read does not depend on it: devices that do not announce it answer the read as well. The native read `{"method": "get", "cet": {"name": ["vhttpd"]}}` gives the port of the media service, `cet.vhttpd.port` `"8800"`. Unconfirmed: what turning the encryption off changes on the media service (plain streams, or only another key exchange); a media session after the write would tell. Unconfirmed: a D205 with firmware 1.2.8 can encrypt its memory card, and its recordings may then be unreadable through the media service; whether this is the setting of `cet.media_encrypt` is unknown, and a recording download with the setting on and off would tell.

Integration: Not implemented (neither read nor written; the media service is used as the device serves it).

## Diagnose mode and logs

### Diagnose mode

In diagnose mode the device sends its logs to the vendor for support.

```json
{"method": "getDiagnoseMode", "params": {"system": {"name": "sys"}}}
```

Answer `{"system": {"sys": {"diagnose_mode": "off"}}}` (`on` or `off`; some 1.3.x firmware adds `.name` and `.type`). Written with:

```json
{"method": "setDiagnoseMode", "params": {"system": {"sys": {"diagnose_mode": "on"}}}}
```

Every camera-dialect device but children lists the `diagnose` component.

### Network diagnosis

```json
{"method": "checkDiagnoseStatus", "params": {"system": {"check_diagnose_status": ""}}}
```

The device checks its own network path and reports what fails as error codes:

| Code | Name | Meaning |
|---|---|---|
| -69051 | DIAGNOSE_TYPE_NOT_SUPPORT | Diagnosis type not supported. |
| -69052 | DIAGNOSE_TASK_FULL | Diagnosis task list full. |
| -69053 | DIAGNOSE_TASK_BUSY | A diagnosis is running. |
| -69055 | DIAGNOSE_INTERNAL_ERROR | Internal error. |
| -69056 | DIAGNOSE_ID_NOT_FOUND | Unknown diagnosis identifier. |
| -69057 | DIAGNOSE_TASK_NULL | No diagnosis task. |
| -69060 | CLOUD_LINK_DOWN | The cloud link is down. |
| -69061 | ONVIF_SET_WRONG_TIME | A time set through ONVIF is wrong. |
| -69062 | CLOUD_NTP_NO_RESPONSE | The cloud time service does not answer. |
| -69063 | CLOUD_GET_WRONG_TIME | The cloud time service gave a wrong time. |
| -69064 | SNTP_SRV_NO_RESPONSE | The SNTP server does not answer. |
| -69065 | SNTP_GET_WRONG_TIME | The SNTP server gave a wrong time. |
| -69076 | LINK_UNCONNECTED | No network link. |
| -69077 | WIFI_SIGNAL_WEAK | Weak Wi-Fi signal. |
| -69078 | LOCAL_NETWORK_POOR | Poor local network. |
| -69079 | CLOUD_NETWORK_POOR | Poor path to the cloud. |
| -69080 | INTER_NETWORK_POOR | Poor internet connection. |
| -69081 | DNS_TIMEOUT | DNS time-out. |
| -69082 | DNS_ERROR | DNS error. |
| -69083 | PING_NO_RESPONSE | No answer to ping. |
| -69084 | DHCP_MULTI_SERVER | Several DHCP servers answer. |
| -69085 | DHCP_ERROR | DHCP error. |
| -69094 | STREAM_* | Stream session closed. |
| -69095 | STREAM_* | Stream bitrate exception. |
| -69096 | STREAM_* | Too many streams. |
| -69097 | STREAM_* | Stream without internet access. |

Unconfirmed: the shape of a successful answer, and whether the check runs at once or as a task to poll (the task codes suggest the latter); a check on a camera with and without internet access would tell.

### Logs

No request is known that reads the logs of a device over the control channel; logs go to the vendor in diagnose mode only.

### Integration

- Diagnose mode: Implemented by the switch `diagnose_mode` ("Diagnose mode", category configuration, disabled by default) in `custom_components/tapo_kasa/switch.py`, from `DIAGNOSE_MODE` (`getDiagnoseMode`, root only) in `client/catalog.py`.
- Network diagnosis and logs: Not implemented. The integration's own diagnostics file (`custom_components/tapo_kasa/diagnostics.py`) holds the latest answers of every read, redacted.

## Accounts and third-party compatibility

### Accounts of a camera

| Account | User name | Password | Used by |
|---|---|---|---|
| Administrator | `admin` | The password of the TP-Link account the device is bound to (hashed as the login scheme requires), or the local administrator password of a device never bound | Control channel (TCP 443) and media service (TCP 8800); see [camera-channel.md](../../protocols/camera-channel.md) and [media.md](../../protocols/media.md) |
| Camera account | Chosen in the Tapo app (device settings, Advanced settings, Camera account) | Chosen with it | RTSP (TCP 554) and ONVIF (TCP 2020), mains devices only |

Hubs log in as `admin` too, whatever e-mail address the TP-Link account has. A control session opened with the camera account belongs to the group `third_account` and is refused on every request ("Check tapo tag failed"), so the camera account cannot drive the control channel.

The camera account is read with:

```json
{"method": "getThirdAccount", "params": {"user_management": {"name": ["third_account"]}}}
```

The answer describes the camera account and is sensitive. Unconfirmed: its members (whether the password is given back, in clear or hashed); a read on a camera with an account would give them. `module_spec.multi_user` is `"0"` on every known camera: there is one camera account only.

### Changing the administrator password

```json
{"method": "changeAdminPassword", "params": {"user_management": {"change_admin_password": {
  "secname": "root",
  "username": "admin",
  "old_passwd": "<H(old)>",
  "passwd": "<H(new)>",
  "ciphertext": "<C>",
  "encrypt_type": "3"
}}}}
```

- `H(p)` is the upper-case hexadecimal SHA-256 of the UTF-8 password when the session uses the SHA-256 login (`encrypt_type` `"3"`, see [camera-channel.md](../../protocols/camera-channel.md)), the upper-case hexadecimal MD5 otherwise; `encrypt_type` is sent, as the string `"3"`, only in the first case.
- `C` is the standard Base64 of the RSA encryption, PKCS#1 v1.5 padding, of the ASCII text `H(new)`, under the key `public_key` of a Wi-Fi scan when the device gave one, otherwise under the built-in 1024-bit key below (Base64 of its DER SubjectPublicKeyInfo, one string):

  ```text
  MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQC4D6i0oD/Ga5qb//RfSe8MrPVIrMIGecCxkcGWGj9kxxk74qQNq8XUuXoy2PczQ30BpiRHrlkbtBEPeWLpq85tfubTUjhBz1NPNvWrC88uaYVGvzNpgzZOqDC35961uPTuvdUa8vztcUQjEZy16WbmetRjURFIiWJgFCmemyYVbQIDAQAB
  ```

- A wrong old password is refused with `-60506` (LOCAL_ACCOUNT_OLD_PWD_ERROR). When the old password is not known, the values to try are `admin`, then the vendor default `TPL075526460603`, then the password in use.
- The request is sent alone in its batch. Unconfirmed: whether a device bound to a TP-Link account accepts the change, and how the Tapo app then reaches it; a change on a bound camera would tell.

The `module_spec` bits `change_password` and `verification_change_password` tell that the device has this request.

### Third-party compatibility

Firmware released from late 2025 onwards (for example C100 1.4.3 and 1.5.x, C101 1.4.3, C120 and C121 1.9.x, C200 1.4.4 and 1.9.1, C210 1.5.2, C220 1.4.4, C230 1.9.1, C510W 1.3.4, C520WS 1.2.6 and 1.2.7, C530WS 1.4.1, C560WS 1.1.10, TC60 1.4.3, TC70 1.4.4) refuses the logins of clients other than the vendor's apps until *Third-Party Compatibility* is turned on in the Tapo app, under Me, Tapo Lab, Third-Party Compatibility in older app versions and Me, Third-Party Services, Third-Party Compatibility from Android app 3.17.109. The setting belongs to the TP-Link account and is pushed by the cloud to every device of the account; there is no local request for it. With the option, the device accepts the account password hash on the control channel.

Behaviours seen:

- A device that was offline when the option was turned on does not get it: its first login request is answered `-40211` while an identical device answers normally. Turning the option off and on while the device is online, then closing the Tapo app, fixes it.
- A camera on the TPAP login with the option off runs on a per-device local token: the registration step of the login succeeds and the share step fails with `-40401` for both passcode forms, without lockout. Turning the option on, opening the live view once from a phone on the same network, restarting the camera, waiting about two minutes and trying once more fixes it (seen on C230 1.9.1 and C560WS 1.1.10). See [tpap.md](../../protocols/tpap.md).
- Other ways out when the password is right: delete the device in the Tapo app and add it again; or reset it and set it up kept off the internet, with automatic updates off, so that it stays on a firmware that accepts the login.

### Integration

- The control channel always logs in as `admin` (`_CAMERA_ACCOUNT` in `custom_components/tapo_kasa/client/probe.py`, `_ADMIN` in `custom_components/tapo_kasa/config_flow.py`) with the TP-Link account password. A refusal shows the form error `invalid_auth`, whose text tells to check that third-party compatibility is enabled in the Tapo app.
- The camera account is asked in the config flow step `stream` ("Camera account") and changed by the reconfigure step `reconfigure_stream`; it is stored in the entry (`CONF_STREAM_USERNAME`, `CONF_STREAM_PASSWORD`) and used for RTSP and ONVIF only.
- `getThirdAccount`, `changeAdminPassword` and the compatibility setting: Not implemented.

## Capabilities

The system functions a device has are told by its component list, read once when the device is connected (at the setup of its entry and at each reload, a new firmware reloading the entry once):

```json
{"method": "getAppComponentList", "params": {"app_component": {"name": "app_component_list"}}}
```

Answer `{"app_component": {"app_component_list": [{"name": "firmware", "version": 1}, ...]}}`. The components that concern this document:

| Component | Meaning |
|---|---|
| `firmware` | Firmware reads and install; every device. |
| `led` | Status LED; version 2 adds `auto`. |
| `timezone` | Time zone and clock (cameras, doorbells); hubs list `dateTime` instead. |
| `diagnose` | Diagnose mode and network diagnosis; every device but children. |
| `audio`, `audioCapability`, `audioSourceCapability` | Audio settings; audio capability read; Unconfirmed: the meaning of `audioSourceCapability` (TD21). |
| `encryption` | Media encryption (C225, C325WB, TD21); the read is answered without it. |
| `staticIp` | Unconfirmed: fixed address settings (C100, C101, C110, C210, C220, C225, C325WB, C720, D130, TC40). |
| `msgPush` | Push notifications. |
| `iotCloud`, `tapoCare`, `needSubscriptionServiceList` | Cloud link and paid services. |
| `sdCard`, `record`, `playback`, `recordDownload` | Memory card and recordings, see [storage-and-recordings.md](storage-and-recordings.md). |

A finer list is the module specification, a native read answered by cameras and doorbells reached directly (not by hubs, not through a hub):

```json
{"method": "get", "function": {"name": ["module_spec"]}}
```

Answer `{"function": {"module_spec": {...}}}`, every value a string or a list of strings. The members that concern the system functions:

| Member | Values |
|---|---|
| `ota_upgrade`, `remote_upgrade` | `"1"`: firmware updates over the air, and started remotely. |
| `timing_reboot` | `"1"`: scheduled restart. |
| `led`, `msg_push`, `media_encrypt`, `local_storage` | `"1"` when the function exists. |
| `change_password`, `verification_change_password`, `multi_user` | Administrator password change; `multi_user` is `"0"`. |
| `audio` | `["speaker", "microphone"]`. |
| `network` | `["wifi"]` or `["wifi", "ethernet"]`; not a reliable sign of an Ethernet port. |
| `wifi_connection_info`, `wireless_hotspot` | `"1"`; `wireless_hotspot` is `"1"` on older firmware only. |
| `device_share` | `["preview", "playback", "voice", "cloud_storage"]`, plus `"motor"` on pan and tilt models. |
| `cloud_storage_version`, `tapo_care_version` | `"1.0"`, `"1.0.0"`. |
| `config_recovery` | `["audio_config", "image", "OSD", "video"]`: sections that can be restored to factory values. Unconfirmed: the request that restores them; the Tapo app restoring the image settings would show it. |
| `app_version`, `ssl_cer_version` | `"1.0.0"`, `"1.0"`. |

Integration: the component list is Implemented (`COMPONENTS` in `client/catalog.py`, kept in `TapoKasaDeviceInfo.components` and used as a gate by the reads, for example `led` for `LED` and `sdCard` for the format button). `module_spec`: Not implemented.

## Error codes

Codes of the system functions. The integration turns a refusal into a translated Home Assistant error by `error_translation` in `custom_components/tapo_kasa/coordinator.py`: a code listed in `_REFUSAL_KEYS` gets its own text, any other gives `method_refused` ("The device refused the request {method} with error code {code}").

| Code | Name | Where | Integration |
|---|---|---|---|
| -40106, -40210, -1001, -1002, -1008 | method not supported, protocol format error, unspecific error, unknown method, wrong parameters | any read or write the firmware lacks (`getReboot` on the C100 answers `-40210`) | `UNSUPPORTED_CODES` in `custom_components/tapo_kasa/client/const.py`; refused reads are held back, then given up (see [README.md](README.md)); a refused write gives `unsupported_setting` for `-40106` and `-1002` (`METHOD_CODES`), `invalid_params` for `-40210` and `-1008` (`INVALID_PARAMS_CODES`), `method_refused` for `-1001` |
| -40109 | ONE_SECOND_REPEAT_REQUEST | the same request repeated within one second (a write sent twice) | nothing ran: sent again once after a pause (`RATE_CODES`), then `method_refused` |
| -40211 | MISSING_NECESSARY_PARAMS | first login request: a firmware that only accepts the TPAP login, or a device that did not get the third-party compatibility setting | followed by the discover request of the TPAP login (`CODE_MISSING_PARAMS` in `client/const.py`): an offer of the SPAKE2+ login means a firmware that only accepts it (`TapoKasaUnsupportedError` naming `tpap`), no offer means third-party compatibility is off (`TapoKasaCompatibilityError`, repair issue `third_party_compatibility`); see [tpap.md](../../protocols/tpap.md) |
| -40321 | IP_CONFLICT | network settings | `method_refused` |
| -40405 | DEVICE_FACTORY | login to a device in its factory state | login failure |
| -60506 | LOCAL_ACCOUNT_OLD_PWD_ERROR | `changeAdminPassword` | not sent |
| -63103 | DEVICE_NAME_EXCESSIVE | `setDeviceAlias` | not sent |
| -69051 to -69097 | DIAGNOSE_*, cloud, time, network and stream states | `checkDiagnoseStatus` | not sent |
| -90000 | FFS_NONE_PWD | login to a device without a password | login failure |
| -90404 | CAMERA_UPDATE_LOW_ENERGY | firmware install on a low battery | `update_low_battery` |

## Integration entities

Entities of the system functions, all created only when the device reports the value they show.

| Key | Platform | Translation key and English name | Read | Write or action | Category | Enabled by default | Devices |
|---|---|---|---|---|---|---|---|
| `firmware` | update | none, "Firmware" | `getCloudConfig`, `getFirmwareUpdateStatus`, `getFirmwareAutoUpgradeConfig`, identity | `checkFirmwareVersionByCloud`, native `do` `fw_download` | configuration (diagnostic for the chime) | yes | all |
| `restart` | button | none, "Restart" | identity | `rebootDevice` (`device_reboot` for the chime) | configuration | yes | devices reached directly |
| `auto_update` | switch | `auto_update`, "Automatic updates" | `auto_upgrade.common.enabled` | `setFirmwareAutoUpgradeConfig` `{"enabled", "random_range": 120}` | configuration | yes | devices reached directly |
| `auto_reboot` | switch | `auto_reboot`, "Automatic reboot" | `timing_reboot.reboot.enabled` | `setReboot` with `time`, `day`, `random_range` as read | configuration | yes | devices reached directly that answer `getReboot` |
| `reboot_time` | select | `reboot_time`, "Automatic reboot time" | `timing_reboot.reboot.time` | `setReboot`, whole schedule | configuration | no | same |
| `last_automatic_reboot` | sensor | `last_automatic_reboot`, "Last automatic reboot" | `timing_reboot.reboot.last_reboot_time` | none | diagnostic | yes | same |
| `time_zone` | select | `time_zone`, "Time zone" | `system.basic.zone_id` | `setTimezone` | configuration | no | all |
| `sync_clock` | button | `sync_clock`, "Synchronize clock" | `getClockStatus` (existence) | ONVIF `SetSystemDateAndTime` | configuration | no | mains cameras and doorbells with a camera account |
| `signal_strength` | sensor | none (device class), "Signal strength" | `rssiValue`; `basic_info.rssi` for children; `rssi` for the chime | none | diagnostic | no | all |
| `signal_level` | sensor | `signal_level`, "Signal level" | `rssi`; `signal_level` for the chime | none | diagnostic | yes | devices reached directly |
| `link_type` | sensor | `link_type`, "Link type" | `link_type` | none | diagnostic | yes | devices reached directly |
| `ssid` | sensor | `ssid`, "SSID" | `ssid`, Base64-decoded | none | diagnostic | no | devices reached directly on Wi-Fi |
| `led` | switch | `led`, "LED" | `led.config.enabled`; `led_off` for the chime | `setLedStatus`; `set_led_off` | configuration | yes | devices with the `led` component, chime |
| `speaker_volume` | number | `speaker_volume`, "Speaker volume" | `audio_config.speaker.volume` | `setSpeakerVolume` | configuration | yes | cameras, doorbells |
| `microphone_volume` | number | `microphone_volume`, "Microphone volume" | `audio_config.microphone.volume` | `setMicrophoneVolume` | configuration | yes | cameras, doorbells |
| `microphone` | switch | `microphone`, "Microphone" | `audio_config.microphone.mute` (reversed) | `setMicrophoneVolume` | configuration | yes | cameras, doorbells that report `mute` |
| `noise_cancellation` | switch | `noise_cancellation`, "Noise cancellation" | `audio_config.microphone.noise_cancelling` | `setMicrophoneVolume` | configuration | yes | same |
| `record_audio` | switch | `record_audio`, "Record audio" | `audio_config.record_audio.enabled` | `setRecordAudio` | configuration | yes | cameras, doorbells that answer `record_audio` |
| `notifications` | switch | `notifications`, "Notifications" | `msg_push.chn1_msg_push_info.notification_enabled` | `setMsgPushConfig` | configuration | yes | cameras, doorbells |
| `rich_notifications` | switch | `rich_notifications`, "Rich notifications" | `msg_push.chn1_msg_push_info.rich_notification_enabled` | `setMsgPushConfig` | configuration | no | cameras, doorbells |
| `diagnose_mode` | switch | `diagnose_mode`, "Diagnose mode" | `system.sys.diagnose_mode` | `setDiagnoseMode` | configuration | no | devices reached directly |

Option `time_sync` ("Synchronize the clock", options flow, entries with a camera account) keeps the clock in step every hour; see [Clock and time zone](#clock-and-time-zone). `PARALLEL_UPDATES` is 0 for the sensor and update platforms and 1 for the button, number, select and switch platforms; see [architecture.md](../../integration/architecture.md).

## Unconfirmed points

- Values of `upgrade_status.state` during a download and a flash.
- Meaning of `upgrade_info.type` values other than 0 and 1.
- Whether the offer is renewed when `checkFirmwareVersionByCloud` answers or later.
- Usual duration of an install and of a restart; battery threshold behind `-90404`; whether a hub refuses an install while a child upgrades.
- Unit of `random_range` (automatic update and scheduled restart); numbering of `timing_reboot.reboot.day`; whether `setReboot` keeps members it is not given.
- Whether a child accepts `rebootDevice`, `setDeviceAlias` and `setMsgPushConfig` relayed through its hub, and whether it follows the automatic update setting of its hub.
- Maximum length of the device name.
- Which firmware reports `dst_rule` and which the numbered members, and the meaning of the values of the numbered members.
- Time servers used with `timing_mode` `ntp`; effect of writing `timing_mode` `manual`; drift of a clock off the internet; whether every mains model turns `timing_mode` to `manual` when its clock is set through ONVIF; whether a child takes its time from its hub; whether a new DST rule is computed locally after `zone_id` changes.
- Answer of `getConnectionType` on a wired camera that also has Wi-Fi; `proto` value for a fixed address.
- Members of `getWifiBackup`, `getTapoCareServiceList`, `getThirdAccount`.
- Whether a device that fails to join a new network falls back to the previous one.
- Whether `setLedStatus` accepts `auto`.
- Meaning of `factory_noise_cancelling`, `hs`, `ns`, `system_volume`; requests that write `echo_cancelling` and the speaker `mute`; whether volumes as strings are accepted.
- Effect of turning media encryption off, and whether the memory card encryption of the D205 is the same setting.
- The requests of `staticIp` and the meaning of `audioSourceCapability`.
- Unit and values of the music timer `timeoutperiod`; answer of `getMusicCapability`; whether hub children answer the music requests.
- Answer shape of `checkDiagnoseStatus` and whether it runs as a task.
- Whether a bound device accepts `changeAdminPassword`.
- Request that restores the sections of `config_recovery`.
