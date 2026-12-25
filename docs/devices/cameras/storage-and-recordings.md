# Camera storage and recordings

This document describes the local storage of the Tapo cameras and doorbells that speak the camera dialect (the C, D and TC families reached directly, the battery cameras and doorbells paired with an H200 or H500 camera hub, and the hub itself, which records for the cameras paired with it): the memory card and its state, formatting, loop recording, the recording settings (schedule, recording audio, event clip durations), the cloud storage flags, the recording on a camera hub, and the search of the recordings at request level (days with recordings, recordings of a day, event types, paging). The transfer of a recording, its thumbnail and its formats on the media service are described in [media.md](../../protocols/media.md). The conventions (request notation, value types, kinds, refresh) are those of [system.md](system.md#conventions).

## Summary

| Function | Requests | Devices | Integration status | Entities and features |
|---|---|---|---|---|
| Memory card state and space | `getSdCardStatus` | all (hubs and children with a reduced answer) | Implemented | sensors `sd_card_status`, `sd_card_total_space`, `sd_card_free_space`, `sd_card_usage`, `oldest_recording` |
| Formatting | `formatSdCard` | cameras and doorbells reached directly, hubs | Implemented (no progress shown) | button `format_sd_card` |
| Loop recording | `getCircularRecordingConfig`, `setCircularRecordingConfig` | all | Not implemented | none |
| Recording on or off | `getRecordPlan`, `setRecordPlan` | cameras, doorbells | Implemented | switch `recording` |
| Recording schedule | `getRecordPlan`, `setRecordPlan` | cameras, doorbells | Implemented (write only; the schedule is not shown) | action `tapo_kasa.set_record_plan` |
| Recording audio | `getAudioConfig`, `setRecordAudio` | cameras, doorbells | Implemented | switch `record_audio` (see [system.md](system.md#audio-settings)) |
| Event clip length, pre-recording, re-trigger | `getClipsConfig`, `setClipsConfig` | battery cameras and doorbells (component `clips`) | Not implemented | none |
| Cloud storage | none locally | cameras with a subscription | Not implemented | none |
| Recording on a camera hub | child search through the hub; `getGeneralDeviceList`, `searchDateWithVideo` and `searchVideoWithUTC` with `child_device_id`; `getHubStorage` | H200, H500, their children, and the cameras a hub lists apart (the Wi-Fi cameras that use an H200 as storage, every camera of an H500) | Partially implemented: the recordings of the paired cameras are searched and played; the cameras listed apart are read with `getGeneralDeviceList`, but the recordings the hub keeps for them, and the hub storage read, are not offered | media source, binary sensors |
| Days with recordings | `searchDateWithVideo` | cameras, doorbells, children | Implemented | media source |
| Recordings of a day | `getUserID`, `searchVideoOfDay`, `searchVideoWithUTC` | cameras, doorbells, children | Implemented: the identifier kept, a new one, then the `player_id` form some devices of playback version 6 need; a day the date finds nothing for searched once more by Unix times on a device reached directly | media source |
| Detection list | `searchDetectionList` | cameras, doorbells | Not implemented | none |
| Playing a recording | media service (see [media.md](../../protocols/media.md)) | cameras, doorbells, children | Implemented | media source and recordings view |

## Memory card

Cameras and doorbells take a microSD card (component `sdCard`). The H200 hub takes one too (`sdCard` version 2) and records on it for its children; the H500 has a built-in disk instead (component `hardDisk`), reported with the same request and the same answer shape. A camera without a card records nothing locally (a battery camera then keeps no trace of its detections at all).

### Reading the state

```json
{"method": "getSdCardStatus", "params": {"harddisk_manage": {"table": ["hd_info"]}}}
```

The selector is `table`, not `name`. The answer is a list of single-member objects, the member being the name of the disk; every known device lists exactly one:

```json
{"harddisk_manage": {"hd_info": [{"hd_info_1": {"disk_name": "1", "status": "normal", "...": "..."}}]}}
```

Members of `hd_info_1` on a camera with current firmware:

| Member | Type | Values |
|---|---|---|
| `disk_name` | numstr | `"1"`. |
| `status` | str | `offline`: no card in the slot. `normal`: card mounted and in use. Unconfirmed: the values for a card that is unformatted, being formatted, damaged or read-only (`unformatted`, `formatting`, `abnormal` are expected); a camera with such a card would give them. |
| `detect_status` | str | Same value as `status` on every known answer. |
| `loop_record_status` | numstr | On cameras and doorbells, `"1"` while the card is full and the oldest recordings are being overwritten, `"0"` otherwise. `"1"` on hubs whether or not their card is full (an H200 on 1.3.0 whose card had 192.46 GB free), and on children, which have no card. |
| `rw_attr` | str | `rw` with a card, `r` without. |
| `type` | str | `local`. |
| `write_protect` | numstr | `"0"`. |
| `percent` | numstr | `"0"` or `"100"` only; both a nearly empty and a full card report `"100"`, so this member is not the share in use. |
| `total_space`, `free_space` | str | Rounded size with its unit, such as `"59.4GB"`, `"21.7GB"`; `"0B"` without a card. |
| `video_total_space`, `video_free_space` | str | Part of the card for video, rounded; the video total is 0 to 5 % below `total_space`. |
| `picture_total_space`, `picture_free_space`, `msg_push_total_space`, `msg_push_free_space` | str | `"0B"` on every known answer. |
| `crossline_total_space`, `crossline_free_space` | str | `"0B"`; current firmware only. |
| `record_duration`, `record_free_duration` | numstr | `"0"` on every known answer. |
| `record_start_time` | numstr | Unix time of the oldest recording on the card, such as `"1764201600"`; `"0"` without a card. |
| `total_space_accurate`, `free_space_accurate`, `video_total_space_accurate`, `video_free_space_accurate` | str | Exact sizes in bytes followed by `B`, such as `"63803752448B"`; absent on legacy firmware, on hubs and on children. |
| `picture_*_accurate`, `msg_push_*_accurate`, `crossline_*_accurate` | str | `"0B"`. |
| `security_status`, `hardware_security_config`, `password` | numstr, numstr, str | Only on a few models (C460): `"2"`, `"0"`, `""`. Unconfirmed: their meaning (card encryption or card password); the D205 on 1.2.8 also has an option that encrypts the card, which may affect local playback; a camera with the option set would tell. |

Sizes: the rounded members are a decimal number followed by `B`, `KB`, `MB`, `GB` or `TB`, and the multiples are binary even though the names are decimal: `59.4GB` is 59.4 × 1024³ bytes, which matches `63803752448B`. The share in use is `1 − free / total`, from the exact pair when present, otherwise from the rounded pair. Hubs write their rounded sizes with a space before the unit and up to two decimals: `221.2 GB` and `238.23 GB` on an H200, `"<n> GB"` on the disk of an H500 (see [camera-hubs.md](../camera-hubs.md#h500)); a client reads a size with or without that space. Unconfirmed: whether the multiples of the hubs are binary too. An H200 on 1.3.0 reports `238.23 GB` as the total of its card, close to the binary size of a card sold as 256 GB (about 256 × 10⁹ bytes); the answer of a hub next to the size printed on its card would confirm it.

Card states seen on cameras and doorbells:

| State | `status` | `free_space` | `loop_record_status` | `percent` |
|---|---|---|---|---|
| No card | `offline` | `0B` | `"0"` | `"0"` |
| Card with free space | `normal` | more than 0 | `"0"` | `"100"` |
| Card full, overwriting | `normal` | `0B` | `"1"` | `"0"` or `"100"` |

### Shapes by device

| Device | Answer |
|---|---|
| Camera or doorbell, current firmware | The 31 members above (34 with the security members). |
| Camera on legacy firmware (C100 1.3.x) | 19 members: no `*_accurate`, no `crossline_*`. |
| H200 hub | Without a card, four members: `disk_name`, `status`, `detect_status`, `loop_record_status`. With a card (firmware 1.3.0), twelve members, all strings: `disk_name`, `loop_record_status`, `rw_attr`, `total_space`, `write_protect`, `type`, `status`, `detect_status`, `percent`, `free_space`, `video_total_space`, `video_free_space`, the sizes with a space before the unit (`238.23 GB`) and no `*_accurate` member; `loop_record_status` is `"1"` while the card still has free space. |
| H500 hub | `harddisk_manage.hd_info`, a list of one object keyed `hd_info_1`, with twelve members, all strings: `detect_status`, `disk_name`, `free_space`, `loop_record_status`, `percent`, `rw_attr`, `status`, `total_space`, `type`, `video_free_space`, `video_total_space`, `write_protect`; the sizes as `"<n> GB"`, with a space. No `*_accurate` member. |
| Child (through its hub) | The same four members, `status` `offline`: a child has no card of its own and records on the hub. |

The sleeping battery cameras also announce their card state (`sd_status`) in their discovery answer on UDP 20004, without waking up; see [discovery.md](../../protocols/discovery.md).

### Errors

| Code | Name | Meaning |
|---|---|---|
| -52409 | SD_CARD_UNPLUGGED | An action on the card without a card. |
| -71114 | STORAGE_NOT_EXIST | No storage for the request (no card). |
| -71115 | STORAGE_SD_LOADING | The card is still being mounted. |
| -52422 | SD_CARD_UNUSABLE | The card cannot be used. |
| -1104 | SD_CARD_OFFLINE | The card is offline. |

### Integration

`STORAGE` (`getSdCardStatus`, every kind, no gate) in `custom_components/tapo_kasa/client/catalog.py`, read at every refresh. Sensors in `custom_components/tapo_kasa/sensor.py`, all diagnostic, each created only when the card reports the member it reads (`_reports_card`); `memory_card` in `custom_components/tapo_kasa/coordinator.py` takes the only member of the first item of the list at `MEMORY_CARDS`, whatever its name:

| Key | English name | Value |
|---|---|---|
| `sd_card_status` | "SD card status" | Enumeration (`TapoKasaSdCardState`): `normal` ("Normal") for `normal`, `no_card` ("No card") for `offline`; any other state gives no value. A child, which reports `offline`, therefore shows "No card". |
| `sd_card_total_space` | "SD card total space" | Bytes (`_card_size`: the `_accurate` member when present, else the rounded one, binary multiples, `_SIZE` and `_SIZE_FACTORS`), shown in GiB with one decimal; no value when the total is 0 (`_card_space`). A size is read with or without a space before its unit (`_SIZE`). Disabled by default. |
| `sd_card_free_space` | "SD card free space" | Same, from `free_space`; measurement. Disabled by default. |
| `sd_card_usage` | "SD card usage" | Percent, `100 × (total − free) / total` (`_card_usage`); `percent` is ignored. Measurement, one decimal. |
| `oldest_recording` | "Oldest recording" | Timestamp from `record_start_time`; `"0"` gives no value. Disabled by default. |

Refusals of storage requests are translated by `error_translation` in `custom_components/tapo_kasa/coordinator.py`: `-52409` and `-71114` give `sd_card_missing` ("No SD card is inserted in the device"), `-71115` gives `sd_card_loading` ("The SD card is still loading, try again later"); the other codes give the generic `method_refused`.

**Repair issue.** After each refresh, `_async_follow_card` of `TapoKasaCoordinator` in `custom_components/tapo_kasa/coordinator.py` reads the status of the first card (`memory_card`). A status that is none of the values of `TapoKasaCardStatus` in `custom_components/tapo_kasa/client/models.py` (the working states `normal`, `full`, `formatting` and `recording`, and `offline` for an empty slot, `NO_CARD`) raises the repair issue `sd_card` (severity warning, placeholder `name`), one per device: the entry title for the device reached directly, the camera name for a camera paired with a hub. A healthy status or no card deletes it; a refresh that reports no status leaves it as it is, and the issue is deleted with the device. See [integration/architecture.md](../../integration/architecture.md#repairs).

## Formatting

```json
{"method": "formatSdCard", "params": {"harddisk_manage": {"format_hd": "1"}}}
```

The value is the text `"1"`. The device answers at once and formats the card in the background; every recording on the card is erased, and `record_start_time` starts again with the next recording. Without a card the request is refused (`-52409`, `-71114`). Unconfirmed: the value of `status` while the card is being formatted, how long a format takes, and whether recording and the media service pause meanwhile; reads every few seconds after a format would tell. No progress member is known. A child has no card to format; the card of an H200 is formatted on the hub. Unconfirmed: whether the H500 formats its built-in disk with the same request.

### Integration

Implemented by the button `format_sd_card` ("Format SD card", category configuration, disabled by default, icon `mdi:micro-sd`) in `custom_components/tapo_kasa/button.py`: created for a device reached directly that lists the `sdCard` component and answers `getSdCardStatus` (so cameras, doorbells and the H200, not children, and not the H500 whose component is `hardDisk`); available while a disk of the list reports a `status` other than `offline` (`card_inserted` in `custom_components/tapo_kasa/coordinator.py`). A press sends the request, reads the device again, then deletes the converted recordings and thumbnails Home Assistant cached for the entry (`async_remove_recordings` in `custom_components/tapo_kasa/media_view.py`), so that nothing erased is served any more. No progress is shown.

## Loop recording

```json
{"method": "getCircularRecordingConfig", "params": {"harddisk_manage": {"name": "harddisk"}}}
```

Answer `{"harddisk_manage": {"harddisk": {"loop": "on"}}}`. Every known camera, doorbell, hub and child answers it, all with `on`. With `on`, a full card overwrites its oldest recordings (`loop_record_status` `"1"` while it does). Written with:

```json
{"method": "setCircularRecordingConfig", "params": {"harddisk_manage": {"harddisk": {"loop": "off"}}}}
```

Unconfirmed: what a device does with `off` once the card is full (stopping the recording is the expected behaviour); a full card with the option off would tell.

Integration: Not implemented.

## Recording settings

### Recording schedule

Cameras and doorbells record on their card (children on their hub) according to a weekly schedule, set in the Tapo app as continuous or event recording. Hubs have no schedule of their own.

```json
{"method": "getRecordPlan", "params": {"record_plan": {"name": ["chn1_channel"]}}}
```

Answer `{"record_plan": {"chn1_channel": {...}}}`:

| Member | Type | Values |
|---|---|---|
| `enabled` | str | `on`: the device records according to the days below; `off`: it records nothing. |
| `monday` to `sunday` | str | The ranges of the day, as the text of a JSON list of strings, each `HHMM-HHMM:mode`. Example: `"[\"0000-0800:2\",\"0800-2400:1\"]"`, which decodes to `["0000-0800:2", "0800-2400:1"]`. The end of the day is written `2400`. `"[]"` records nothing that day. |

Modes:

| Digit | Meaning | `module_spec.record_type` name |
|---|---|---|
| `1` | Continuous recording during the range. | `timing` |
| `2` | Event recording: a clip is recorded when a detection triggers during the range. | `motion` |

The time outside the ranges is not recorded. Almost every device is set to `["0000-2400:2"]` every day (event recording all day); continuous recording all day is `["0000-2400:1"]`. Ranges are whole minutes, in the order of the day, and may touch but not overlap. `module_spec.record_max_slot_cnt` is `"10"` on most cameras and `"6"` on some. Unconfirmed: that it is the largest number of ranges a day takes; a write of eleven ranges would tell. Unconfirmed: which detections trigger an event recording (motion only, or every enabled detection such as person or pet, as the recordings of those types suggest).

Write:

```json
{"method": "setRecordPlan", "params": {"record_plan": {"chn1_channel": {
  "enabled": "on",
  "monday": "[\"0000-0800:2\",\"0800-2400:1\"]",
  "tuesday": "[\"0000-2400:2\"]",
  "wednesday": "[\"0000-2400:2\"]",
  "thursday": "[\"0000-2400:2\"]",
  "friday": "[\"0000-2400:2\"]",
  "saturday": "[\"0000-2400:2\"]",
  "sunday": "[\"0000-2400:2\"]"
}}}}
```

`enabled` alone switches recording without touching the days. A write that changes a day sends the whole week. Unconfirmed: whether a device keeps the days a write leaves out; a write of one day followed by a read would tell.

The section is always `chn1_channel`. Unconfirmed: whether a dual-lens camera has a `chn2_channel` for its second lens; a read naming it on a C246D would tell.

### Recording audio

Whether recordings carry sound is the `record_audio` section of the audio settings, written with `setRecordAudio`; see [system.md](system.md#audio-settings).

### Event clip durations (battery cameras and doorbells)

Battery cameras and battery doorbells record short clips around each event, with settings of their own. The component `clips` tells which devices have them: version 2 on the C460 and the TD21, version 1 on the D230 behind its hub; no mains camera lists it:

```json
{"method": "getClipsConfig", "params": {"clips": {"name": "config"}}}
```

Answer `{"clips": {"config": {...}}}`:

| Member | Unit | Range | Meaning |
|---|---|---|---|
| `clips_length` | s | 20 to 120 | Length of a clip. |
| `record_buffer` | s | 3 to 10 | Recording kept from before the event (pre-recording). |
| `retrigger_time` | s | 0 to 60 | Time after a clip before another event starts a new clip. |

Written with `setClipsConfig`, `{"clips": {"config": {"clips_length": 60, "record_buffer": 5, "retrigger_time": 10}}}`, the three members together. Unconfirmed: the JSON type of the members (numbers or digits in strings), and whether the device takes one member alone; a read on a C460 and a write of one member would tell. No such setting is known for mains cameras, whose event clips have a length set by the firmware.

### Integration

| Feature | Status | Where |
|---|---|---|
| Read | Implemented | `RECORD_PLAN` (`getRecordPlan`, cameras and doorbells, children included) in `client/catalog.py`. |
| Recording on or off | Implemented | Switch `recording` ("Recording", category configuration) in `custom_components/tapo_kasa/switch.py`: on when `enabled` is `on`; writes `setRecordPlan` with `enabled` alone, so the days are kept. |
| Schedule | Implemented (write only) | Entity action `tapo_kasa.set_record_plan` ("Set recording schedule") of the camera entities, built by `async_record_plan_request` in `custom_components/tapo_kasa/services.py` and sent by `async_set_record_plan` of `custom_components/tapo_kasa/camera.py`. Fields: `enabled` (boolean, required) and `monday` to `sunday` (optional lists of `start`, `end`, `mode` with `mode` `continuous` or `motion`, written `1` and `2`, `_RECORD_MODE_CODES`). An end at 00:00 stands for the end of the day (`2400`). Without any day, `enabled` is written alone. With days, the days left out are read from the device just before (`async_read`) and written back as they are, so the whole week is sent. Validation before anything is sent: `service_record_plan_unsupported` when the device reports no schedule, `service_record_range_minutes` for a time with seconds, `service_record_range_order` for a range that does not end after it starts, `service_record_range_overlap` for overlapping ranges. A device with several camera entities is written once. The schedule itself is shown by no entity. |
| Event clip durations | Not implemented | none |
| Loop recording | Not implemented | none |

Example of the action (the entity name is a placeholder):

```yaml
action: tapo_kasa.set_record_plan
target:
  entity_id: camera.front_door
data:
  enabled: true
  monday:
    - start: "00:00"
      end: "08:00"
      mode: motion
    - start: "08:00"
      end: "00:00"
      mode: continuous
  sunday: []
```

This writes Monday as two ranges, clears Sunday (nothing recorded), and keeps the other days as the device reports them.

## Cloud storage

Recordings may also go to the vendor cloud when the account has a Tapo Care subscription. The device uploads them itself; they are not reachable on the local network. The flags that tell the capability are `cloud_storage` in `module_spec.device_share`, `module_spec.cloud_storage_version` (`"1.0"`), and the components `tapoCare` and `needSubscriptionServiceList`; the subscribed services are listed by `getTapoCareServiceList`, `{"tapo_care": {"name": ["service_list"]}}`. Unconfirmed: the members of that answer and whether any local request tells that cloud recording is active; a camera with a subscription would tell.

Integration: Not implemented.

## Recording on a camera hub

An H200 records the battery cameras and doorbells paired with it (C420, D230 and the other children) on its own card, and an H500 on its built-in disk; the children have no card of their own and report `offline` for theirs. The hub components involved are `hubRecord` and `hubPlayback` (the recording and the playback the hub does for the cameras it stores, the Wi-Fi cameras below included; `hubRecord` is listed by the H200 from firmware 1.3.2, `hubPlayback` from 1.3.6), `playback` (version 6 on the H200 from 1.3.6), `dataDownload` and `recordDownload` (downloads), `generalCameraManage` (the cameras the hub lists apart from its child list: the Wi-Fi cameras an H200 stores, every camera of an H500), and on the H500 `playbackDelete` (deleting recordings) and `eventCenter`. See [camera-hubs.md](../camera-hubs.md) for the hub itself.

- The recordings of a child are searched by relaying the search requests below to the child through its hub (`controlChild`, see [requests.md](../../protocols/requests.md)). A child only searches a day by Unix times (`searchVideoWithUTC`).
- They are downloaded from the media service of the hub, naming the child; see [media.md](../../protocols/media.md).
- A hub asked for the days with recordings over a long span (from 2000-01-01 in one request) takes about five seconds per year searched, gives up after about ten seconds and then answers empty for about a minute. Searching one year, or one month, at a time avoids it.

### Wi-Fi cameras stored on an H200

From firmware 1.6, an H200 also stores the recordings of Wi-Fi cameras that keep their own connection to the network and use the hub as storage (C210 and C410 seen). They are not children of the hub: `getChildDeviceList` does not list them, `getGeneralDeviceList` does (request, answer and the flags `hub_storage_enabled` and `plan_24h_record` in [camera-hubs.md](../camera-hubs.md#cameras-listed-apart-getgeneraldevicelist)). Only a camera whose `hub_storage_enabled` is true has recordings on the hub. An H500 lists every camera and doorbell attached to it the same way, and keeps their recordings on its built-in disk.

Their recordings are searched on the hub itself, not relayed to the camera: the search requests of the [Recording search](#recording-search) carry one more member, `child_device_id`, the `device_id` of the camera in `getGeneralDeviceList`. Unconfirmed (H500 on firmware 1.3.20): an H500 also takes `child_device_mac`, the MAC address of the camera, next to `child_device_id` in `searchVideoWithUTC` and `searchDateWithVideo`, and refuses a `controlChild` relay to such a camera with `-50021`.

Days, on the calendar of the hub (the time zone it reports with `getTimezone`, not the camera's):

```json
{"method": "searchDateWithVideo", "params": {"playback": {"search_year_utility": {"channel": [0], "start_date": "20261201", "end_date": "20261220", "child_device_id": "0123456789ABCDEF0123456789ABCDEF01234567"}}}}
```

Each date of the answer is wrapped in an object of one member named `search_results_<n>`, `<n>` counting from 1; a client reads the member whatever its name.

Recordings of a span:

```json
{"method": "searchVideoWithUTC", "params": {"playback": {"search_video_with_utc": {"channel": 0, "start_time": 1766185200, "end_time": 1766271599, "start_index": 0, "end_index": 99, "child_device_id": "0123456789ABCDEF0123456789ABCDEF01234567", "player_id": "0f1e2d3c-4b5a-4968-8776-655443322110"}}}}
```

- The playback client is named by `player_id` (see [Playback client identifier](#playback-client-identifier)), not by `id`.
- Pages hold 100 recordings (`start_index` 0 and `end_index` 99, then 100 and 199, and so on). A full page means another may follow, a shorter page ends the list; the H200 answer carries no `to_be_continued` member that would tell it.
- Pages are asked up to a start index of 12288 at most, which bounds the list of one span at 12,300 recordings. Unconfirmed: whether the hub serves pages beyond that index; a span holding more recordings would tell.
- The recordings are downloaded from the media service of the hub with the request shape of [Recordings stored on a camera hub](../../protocols/media.md#recordings-stored-on-a-camera-hub).

Unconfirmed: the members of the items of these answers (those of a camera's day search are expected), whether `getGeneralDeviceList` and this search exist on H200 firmware below 1.6, and the members an H500 requires in this search; answers of an H200 on 1.3.x and of an H500 would tell.

The camera side of this storage is the component `hubManage`, listed by Wi-Fi cameras (C101, C210, C325WB, C460, TD21). Such a camera reads the storage the hub gives it with `getHubStorage`, `{"hub_manage": {"name": "hub_storage_info"}}`. Unconfirmed: the meaning of `hubManage`, which comes from its name only, and the members of the `getHubStorage` answer; a read on a C210 that uses an H200 as storage would give them.

Integration: Partially implemented. The recordings of the children are listed and played (see [Media source and recordings view](#media-source-and-recordings-view)); the days are searched in one request from 2000-01-01 (see [Quirks of the search](#quirks-of-the-search)). The hub reads `getGeneralDeviceList`, and each camera it lists so is a device of the hub's entry with its settings `hub_storage_enabled`, `plan_24h_record` and `wifi_backup_enabled` as binary sensors (see [camera-hubs.md](../camera-hubs.md#cameras-listed-apart-getgeneraldevicelist)), unless the camera has an entry of its own. Not implemented: the recordings a hub keeps for the cameras it lists apart (no request carries `child_device_id`; such a camera's own entry lists only the recordings of its own card, and its device in the hub's entry offers none), `getHubStorage`, and the deletion of recordings.

## Recording search

The recordings on a card are listed in two steps: the days that have recordings, then the recordings of one day. All requests use the `playback` module and need the `playback` component. The answers are in the calendar and on the clock of the device: a day is a day of the device's time zone, and the start and end of a recording are Unix times of the device's clock (see [system.md](system.md#clock-and-time-zone)).

### Playback client identifier

The search of a day names a playback client, identified by a number the device hands out:

```json
{"method": "getUserID", "params": {"system": {"get_user_id": "null"}}}
```

The answer is flat: `{"user_id": 1}` (a number, or digits in a string on some firmware). The device holds only a few such identifiers: asking for a new one before every search uses them up. A device whose identifiers are all in use answers `-71101` (USER_ID_FULL), typically while a download is running; a second request usually gets one. The same identifier is taken by the media service for downloads and stills (see [media.md](../../protocols/media.md)).

Some devices whose `playback` component is version 6 (C510W on 1.3.4) refuse the identifier in both searches of a day with `-71103`, twice in a row when a new identifier is asked in between; the search names the client instead by a member `player_id`, in place of `id`, whose value the client chooses. The search an H200 runs for the Wi-Fi cameras it stores names the client by `player_id` too, a version 4 UUID in its usual form with hyphens (`0f1e2d3c-4b5a-4968-8776-655443322110`), the same form as the `player_id` of the media service (see [Wi-Fi cameras stored on an H200](#wi-fi-cameras-stored-on-an-h200) and [media.md](../../protocols/media.md#channels)). Unconfirmed: a C510W on 1.3.4 takes 32 hexadecimal characters of the client's choice, and a C500 on 1.3.5 with the playback component at version 6 answers the search in the `id` form, as an H200 on 1.7.7 does for a paired D230; whether the search and the media service must use the same value, whether `player_id` alone is enough and whether `getUserID` is still needed on such devices would be confirmed by searches with both forms. On the devices that take `player_id` the type of a recording is spelled `video_type` and given as digits in a string (see below).

### Days with recordings

```json
{"method": "searchDateWithVideo", "params": {"playback": {"search_year_utility": {"channel": [0], "start_date": "20000101", "end_date": "20261220"}}}}
```

`channel` is a list here, with `0` for the first lens. The answer lists the days of the span that have at least one recording:

```json
{"playback": {"search_results": [{"<item name>": {"date": "20261219"}}, {"<item name>": {"date": "20261220"}}]}}
```

Each item is a single-member object whose member name is not fixed (and some firmware gives the object without the wrapper); its `date` is `YYYYMMDD`. The search is not paged. An answer without the `playback` module comes from a device without a playback service. Unconfirmed: the member names of the items on each firmware; only `date` is known to matter.

### Recordings of a day

A camera or doorbell reached directly searches a day by its date:

```json
{"method": "searchVideoOfDay", "params": {"playback": {"search_video_utility": {"channel": 0, "date": "20261220", "id": 1, "start_index": 0, "end_index": 999}}}}
```

A child searches by a span of Unix times; cameras reached directly accept this form too:

```json
{"method": "searchVideoWithUTC", "params": {"playback": {"search_video_with_utc": {"channel": 0, "start_time": 1766185200, "end_time": 1766271599, "id": 1, "start_index": 0, "end_index": 999}}}}
```

For a day, the span runs from local midnight to the last second before the next local midnight in the device's time zone, which also holds on the 23-hour and 25-hour days of DST changes. `channel` is a number here.

Answer:

```json
{"playback": {"search_video_results": [{"<item name>": {"startTime": 1766214000, "endTime": 1766214072, "vedio_type": 2}}]}}
```

As in the list of days, each item is a single-member object whose member name does not matter, or the recording object itself.

| Member | Type | Values |
|---|---|---|
| `startTime`, `endTime` | int or numstr | Unix times of the start and end of the recording, device clock. |
| `vedio_type` | int or numstr | Type of the recording (spelled so by the firmware), a number on some firmware and digits in a string on others (`"1"` on a C560WS); see [Recording types](#recording-types). |
| `video_type` | str | The same, spelled correctly and as digits in a string, on the devices of playback version 6 that take `player_id`. |
| `events_1` | int | On some battery cameras: bit field of the events in the recording, bit *i* standing for type *i* + 1 (`2` motion, `32` person, `34` both, `128` vehicle). Unconfirmed: whether it is in this answer or only in an event read of the same cameras; a search on a C410 would tell. |

Paging: `start_index` and `end_index` select a window of the list, both included. A day is read window by window until a window comes back shorter than asked or brings nothing new. A recording is listed while it is still being written: its end moves until it is closed. Unconfirmed: whether the answer tells the total count (a `sum` member as in other paged lists); an answer of a busy day would tell.

The search of a day also selects that day for the media service: a camera sends nothing of a recording before the day that holds it was searched last. A download must therefore be preceded by the search of its day.

### Recording types

Types share their numbers with the event types of the Tapo app:

| Type | Recording |
|---|---|
| 1 | Continuous (scheduled) recording |
| 2 | Motion (also the meaning of a missing type) |
| 3 | Tamper |
| 4 | Line crossing |
| 5 | Area intrusion |
| 6 | Person |
| 7 | Baby cry |
| 8 | Vehicle |
| 9 | Pet |
| 10 | Doorbell ring |
| 11 | Dog bark |
| 12 | Cat meow |
| 13 | Glass break |
| 14 | Smoke alarm |
| 15, 16 | Package delivered, package picked up |
| 17, 18 | Doorbell call missed, call answered |
| 19 | Anti-theft |
| 20, 21, 22 | Face, unfamiliar face, unfamiliar person |
| 23 to 28 | Baby monitor events |
| 30 | Baby motion |
| 31 | Panoramic |
| 33 | Animal |
| 36 | Carbon monoxide alarm |

Sound detections (baby cry, bark, meow, glass break) are seen in recordings; they are not known to be sent as ONVIF events. A detection recording has a thumbnail (an image of 640 × 360 kept by the device); a continuous recording has none, and a device asked for one stays silent until the request times out (see [media.md](../../protocols/media.md)). Unconfirmed: the meaning of the types 23 to 28 one by one, and of 29, 32, 34 and 35.

### Detection list

```json
{"method": "searchDetectionList", "params": {"playback": {"search_detection_list": {"channel": 0, "start_time": 1766185200, "end_time": 1766271599, "start_index": 0, "end_index": 999}}}}
```

Lists the detections of a span, paged like the search of a day; it tells where the event lies inside a recording, which is the instant of its thumbnail. Each item carries `start_time`, `end_time`, `alarm_type` (the main kind) and `events_1` (every kind, bit *n* standing for type *n* + 1 of the table above); an item appears only once its clip is written. The members, their values and the paging are described in [events.md](../../protocols/events.md#detection-list-of-the-memory-card). Unconfirmed: the members of the answer around the list of items; a search on a camera with detection recordings would give them.

Integration: Not implemented.

### Errors

| Code | Name | Meaning, recovery |
|---|---|---|
| -71101 | USER_ID_FULL | Every playback client identifier is in use (a download is running); ask again. |
| -71102 | USER_ID_EMPLOYED | The identifier is used by another client. Unconfirmed: it is answered while the Tapo app holds the media service of the device (a live view or a playback open in the app); a search while the app shows the device would confirm it. |
| -71103 | USER_ID_INVALID | The identifier is no longer accepted: ask for a new one and search again. On some devices of playback version 6 (C510W on 1.3.4), the `id` form itself is refused (see above). |
| -71105 | PLAYBACK_SEARCH_FAILED | Search without result: a day without recordings, a window past the end of the list, or an identifier the device dropped (asking for a new one and searching again tells them apart). |
| -71112 | unknown | Answered by some cameras when their recordings are browsed right after start-up. Unconfirmed: its meaning. |
| -71114, -52409 | STORAGE_NOT_EXIST, SD_CARD_UNPLUGGED | No card. |
| -71115 | STORAGE_SD_LOADING | The card is still being mounted; try again later. |

### Quirks of the search

- On the autumn DST day (25 October 2026, for example) some cameras (C100, C200, C211, C510W) answer the search of that date with `-71105` although they list the day among the days with recordings. The search by Unix times over the 25 hours of the local day returns its recordings on a C510W on 1.3.4 that names the client by `player_id` (136 recordings). Unconfirmed: that it does on the other models; the same search on a C211 on 1.2.7 would tell.
- The C100 version 2 on 1.3.17 (playback version 4, no `recordDownload`) lists its recordings but never sends one over the media service; the Tapo app reads them through another channel. See [media.md](../../protocols/media.md).
- The search over many years is slow on hubs (see [Recording on a camera hub](#recording-on-a-camera-hub)).
- Detections of battery cameras show up only once their clip is written: the recordings of the card are not a live event source.

### Integration

Implemented in `custom_components/tapo_kasa/client/recordings.py` (`TapoKasaRecordings`, `TapoKasaRecording`), one instance per device in the media service of the entry (`TapoKasaDeviceMedia` in `custom_components/tapo_kasa/coordinator.py`), with the time zone of the device:

| Aspect | Behaviour |
|---|---|
| Identifier | `async_user_id`: `getUserID` once, kept; on `-71101` asked a second time; a `user_id` that is not an integer or digits raises `TapoKasaResponseError`. |
| Days | `async_days`: `searchDateWithVideo` over a span, items wrapped or not (`_entries`), dates outside the span or invalid left out, sorted. `async_month_days` searches one month but is used by nothing. |
| Day | `async_recordings`: `searchVideoOfDay` for a device reached directly, `searchVideoWithUTC` from local midnight to the next local midnight minus one second for a child (`_search`, chosen by whether the device has a parent). A device reached directly whose search by date finds nothing on its first window is searched once more by Unix times over the local day (`_async_span`), with the identity it took: `-71105` again gives an empty day without any log, any other refusal an empty day logged at debug level ("Search of a day by Unix times refused, the day is listed without recordings: %s"); refused credentials, a lost session and a busy device are raised. Windows of 1000 indexes (`_PAGE_SIZE`), at most 20 windows (`_MAX_PAGES`), stopped by a short window or one with nothing new; recordings deduplicated by their start and end, sorted by start. |
| Identity of the client | `_async_page` tries `id` with the identifier kept, `id` with a new identifier, then `player_id` (`_IDENTITIES`): the 32 hexadecimal digits, without hyphens, of the random UUID of the media session of the device (`player`, handed in by the coordinator). A device that took `player_id` in its latest day search is searched with it first. |
| Errors | `-71103` or `-71105` on the identifier kept makes the search ask for a new identifier and send the window again; `-71103` on the new identifier gives way to `player_id`, and is raised once no identity is left. `-71105` with any identity other than the identifier kept, on the first window, means a day without recordings, and `-71105` on a later window the end of the list. An answer without `playback` raises `TapoKasaUnsupportedError`. |
| Recording | `startTime` and `endTime` as numbers or digits, kept between 1 and 2³² − 1 (`_MIN_EPOCH`, `_MAX_EPOCH`), end not before start; type from `vedio_type`, else `video_type` (`_TYPE_KEYS`), as an integer or `None`. Times are given back as datetimes in the time zone of the device. |
| Other codes | `-71102`, `-71112` and any other refusal are raised as they come, without a retry, and shown as the generic refusal (`method_refused` or `request_refused` of `error_translation`): no text of its own tells that the Tapo app holds the device. |
| Wi-Fi cameras stored on an H200 (`child_device_id`, pages of 100) | Not implemented. |
| DST day refused with `-71105` | Implemented on a device reached directly: the day is searched once more by Unix times (see the Day row). |
| Detection list, `events_1` | Not implemented. |

## Media source and recordings view

Implemented in `custom_components/tapo_kasa/media_source.py` (media source "Tapo / Kasa") and `custom_components/tapo_kasa/media_view.py` (`TapoKasaRecordingView`).

| Aspect | Behaviour |
|---|---|
| Devices with recordings | A camera or doorbell (reached directly or paired with a hub) that lists the `playback` component (`has_recordings`). |
| Tree | One folder per loaded entry that holds such a device. An entry of a camera or doorbell lists its days directly; an entry of a hub lists its paired cameras, each with its days. Days are the device's days with recordings from 2000-01-01 (`_FIRST_DAY`) to the device's today, in one `searchDateWithVideo`, newest first, titled `YYYY-MM-DD`. A day lists its recordings, newest first, titled with their start and end in the local time of Home Assistant (`HH:MM:SS - HH:MM:SS`). |
| Identifiers | `<entry id>/<device registry id>/<YYYYMMDD>/<start>/<end>`, identifiers only, matched against strict patterns (`ENTRY_ID_PATTERN`, `DEVICE_ID_PATTERN`, `DAY_PATTERN`, `TIME_PATTERN`); the registry id stands for the device so that no device identifier reaches the state of a media player. |
| Errors | `recordings_invalid_identifier`, `recordings_unavailable` (entry not loaded, device not registered or unavailable), `recordings_unsupported` (no `playback` module), `recordings_none` (no day with recordings), `recordings_unknown` (the device no longer lists the recording), `recordings_in_progress` (a recording whose end, a Unix time of the device's clock moved back by the offset of that clock, is less than 60 seconds, `_RECORDING_MARGIN`, before the time of Home Assistant may still be written; the offset is read from `getClockStatus`, `seconds_from_1970`, and kept 300 seconds, `_OFFSET_LIFETIME`; a clock that cannot be read counts as no offset, logged once per entry at debug level; `recording_in_progress` and `async_in_progress` in `media_view.py`), and the storage errors `sd_card_missing`, `sd_card_loading`, `method_refused` of the device. |
| Playing | A recording resolves to the relative URL `/api/tapo_kasa/recordings/<entry id>/<device registry id>/<YYYYMMDD>/<start>/<end>.mp4` of the authenticated view, which Home Assistant signs for the player. The view searches the day again right before the download, downloads the transport stream over the media service shared by the entry (at most 2 GiB, `_MAX_DOWNLOAD`), extracts the G.711 audio, and remuxes with the ffmpeg binary of the ffmpeg integration into an MP4 (video copied, audio encoded in AAC, index at the start), within 600 seconds (`_CONVERSION_TIMEOUT`). The audio rate is the microphone `sampling_rate` (`"8"` or `"16"` kHz), else 8000 Hz for A-law and 16000 Hz for µ-law. Details of the transfer are in [media.md](../../protocols/media.md). |
| Thumbnails | `.jpg` of the same URL, only for recordings whose type is known and not 1 (`has_thumbnail`); the thumbnails of a day reuse the listing read in the last 60 seconds (`_LISTING_LIFETIME`) instead of searching again, and a thumbnail is refused (503) rather than delaying a recording or a listing that waits for the device. |
| Turns | A device sends only the day searched last and serves few playback sessions, and the integration keeps one shared media connection per device, so listings, downloads and thumbnails of a device take turns; the speaker plays on a connection of its own. A cached recording is served without asking the device. |
| Cache | Converted files and thumbnails are kept per entry under the cache folder of Home Assistant (`.cache/tapo_kasa/<entry id>`), served with range requests; files unused for 3 days (`_CACHE_MAX_AGE`) and then the least recently used beyond 1 GiB (`_CACHE_MAX_SIZE`) are deleted after each addition. The folder of an entry is deleted with the entry and when its card is formatted (`async_remove_recordings`). |
| Not implemented | Browsing by recording type, deleting recordings, downloading the original transport stream, and the second lens of a dual-lens recording (only the first video stream is kept). |

## Integration entities and actions

| Key | Platform | Translation key and English name | Read | Write or action | Category | Enabled by default | Devices |
|---|---|---|---|---|---|---|---|
| `sd_card_status` | sensor | `sd_card_status`, "SD card status" (`normal` "Normal", `no_card` "No card") | `hd_info[0].*.status` | none | diagnostic | yes | all that answer `getSdCardStatus` |
| `sd_card_total_space` | sensor | `sd_card_total_space`, "SD card total space" | `total_space_accurate` or `total_space` | none | diagnostic | no | devices that report the sizes |
| `sd_card_free_space` | sensor | `sd_card_free_space`, "SD card free space" | `free_space_accurate` or `free_space` | none | diagnostic | no | same |
| `sd_card_usage` | sensor | `sd_card_usage`, "SD card usage" | total and free sizes | none | diagnostic | yes | same |
| `oldest_recording` | sensor | `oldest_recording`, "Oldest recording" | `record_start_time` | none | diagnostic | no | devices that report it |
| `format_sd_card` | button | `format_sd_card`, "Format SD card" | `getSdCardStatus` (component `sdCard`) | `formatSdCard`, then deletion of the cached recordings | configuration | no | cameras, doorbells and the H200 reached directly |
| `recording` | switch | `recording`, "Recording" | `record_plan.chn1_channel.enabled` | `setRecordPlan` with `enabled` alone | configuration | yes | cameras, doorbells, children |
| `record_audio` | switch | `record_audio`, "Record audio" | `audio_config.record_audio.enabled` | `setRecordAudio` | configuration | yes | cameras, doorbells that answer `record_audio` |
| `set_record_plan` | camera entity action | `set_record_plan`, "Set recording schedule" | `getRecordPlan` (existence and days kept) | `setRecordPlan`, whole week | — | — | cameras, doorbells, children |
| Media source | media source | "Tapo / Kasa" | `getUserID`, `searchDateWithVideo`, `searchVideoOfDay`, `searchVideoWithUTC` | media service download and thumbnail | — | — | cameras, doorbells, children with the `playback` component |

`PARALLEL_UPDATES` is 0 for the sensors and 1 for the buttons and switches; see [architecture.md](../../integration/architecture.md).

## Unconfirmed points

- Values of `status` for an unformatted, formatting, damaged or read-only card; meaning of `security_status`, `hardware_security_config` and `password`, and the effect of card encryption on local playback.
- Whether the hubs write sizes in binary multiples; the meaning of the twelve members of the H500 disk; whether the H500 formats its disk with `formatSdCard`.
- Behaviour during a format (status, duration, recording and media service).
- Behaviour with loop recording off once the card is full.
- Meaning of `record_max_slot_cnt`; detections that trigger an event recording; whether a write of some days keeps the others; whether a dual-lens camera has `chn2_channel`.
- JSON type of the clip settings and whether one member can be written alone.
- Members of `getTapoCareServiceList` and `getHubStorage`; the meaning of `hubManage`; the members of the items of the hub search of a Wi-Fi camera, whether the hub serves pages past a start index of 12288, whether that search exists below H200 firmware 1.6, and the members it takes on the H500.
- The form of `player_id` a C510W on 1.3.4 takes (32 hexadecimal characters, or a hyphenated UUID as well), whether the search and the media service must share it, whether `player_id` alone is enough on playback version 6, whether `getUserID` is still needed there, and which devices of playback version 6 answer the `id` form (a C500 on 1.3.5 among them).
- Whether the search by Unix times returns the autumn DST day on the cameras that answer `-71105` to the search by date.
- Item member names of `searchDateWithVideo` on each firmware; whether the search of a day tells a total count; whether `events_1` is in the search answer.
- Whether `-71102` is answered while the Tapo app holds the media service; meaning of `-71112`; meaning of the recording types 23 to 29, 32, 34 and 35.
- Members of the `searchDetectionList` answer around its items.
