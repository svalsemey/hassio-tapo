"""Switch platform of the Tapo / Kasa integration.

A switch shows one setting of a device that is either on or off. Its
description names the read that brings the setting and where the setting
sits in the result, how the position is told from the value read, the method
that writes it, and how the wire spells the two positions: most settings are
the texts on and off, written back where they are read, but some are digits,
a reversed flag or text, or are written in another place than they are read.

A few writes carry more than the position. A multi-lens camera keeps some
settings once per lens, and is written the setting of its main lens in the
per-lens form. A camera paired with a hub expects the sensitivity next to its
motion detection switch, an automatic reboot is written with the schedule it
keeps, and the alarm triggers of a camera are written as their whole list.
These writes are built from the latest snapshot of the device.

The switches are the same for a device reached directly and for a camera
paired with a hub: each device gets the ones whose setting it reports, the
image flip being read and written through another method on a hub child.
Some switches exist once per member of a list the device reports: a chime
has one per paired doorbell, which tells whether it rings for that doorbell,
and a camera one per kind of detection that can set off its alarm. The
detections the integration knows get a translated name of their own; any
other is named after the word the camera lists it under.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from operator import ne
from typing import Any, Final, override

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import JsonObject, TapoKasaRequest, TapoKasaSnapshot, catalog
from .const import SENSITIVITY_NUMBERS, TapoKasaSensitivity
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator
from .entity import (
    MEMBER,
    TapoKasaWriteEntity,
    TapoKasaWriteEntityDescription,
    async_track_entities,
    chime_doorbells,
    is_child,
    is_root,
    main_lens,
    whole_number,
)

# Writes go through the single connection of a device, one at a time.
PARALLEL_UPDATES = 1

# Path of the capabilities of the main video stream inside their read.
_VIDEO_STREAM: Final = ("video_capability", "main")

# Path of the motion detection settings inside their read and their write.
_MOTION: Final = ("motion_detection", "motion_det")

# Path of the automatic reboot schedule inside its read and its write.
_REBOOT: Final = ("timing_reboot", "reboot")

# Members of the automatic reboot schedule written back as they are read.
_REBOOT_KEPT: Final = ("time", "day")

# Path of the list of the detections that set off the alarm of a camera,
# inside its read and its write.
_ALARM_EVENTS: Final = ("msg_alarm", "msg_alarm_type")

# Members of an item of the alarm trigger list that the camera accepts back.
_ALARM_EVENT_KEPT: Final = ("name", "enabled")

# Detection of the alarm trigger list, as the camera names it -> translation
# key of its switch, for the detections known to be listed so.
_ALARM_TRIGGER_KEYS: Final = {
    "motion": "alarm_trigger_motion",
    "people": "alarm_trigger_person",
}

# Path of the kinds of target the link between two lenses supports.
_LINKAGE_CAPABILITY: Final = ("dual_cam_linkage", "linkage_target_capability")

# Spread, in minutes, over which a device delays its automatic update, the
# value the Tapo app always writes.
_UPGRADE_SPREAD: Final = 120

# Patrol action a camera reports while its motor runs no patrol.
_PATROL_IDLE: Final = "idle"

# Position of the image flip setting that turns the image upside down.
_FLIPPED: Final = "center"


@dataclass(frozen=True, kw_only=True)
class TapoKasaSwitchEntityDescription(
    TapoKasaWriteEntityDescription, SwitchEntityDescription
):
    """Describe a switch and the wire form of its setting.

    The switch is on when the value read, or the value value_fn derives from
    it, equals on_value, the text on unless the description says otherwise.
    A position is written in the form encode_fn gives it, the texts on and
    off by default.

    read_fn replaces the read of the path for a setting that the path alone
    cannot locate, such as an item of a list found by its name. params_fn
    builds the parameters of a write that carries more than the position,
    from the latest snapshot of the device.

    member_translation_keys gives, for a switch with members, the translation
    key of the members that have a name of their own; the others take the
    translation key of the description, with the name of their member.
    """

    on_value: Any = "on"
    encode_fn: Callable[[Any], Any] = catalog.on_off
    read_fn: Callable[[TapoKasaSnapshot, str | None], Any] | None = None
    params_fn: Callable[[TapoKasaSnapshot, str | None, bool], JsonObject] | None = None
    member_translation_keys: Mapping[str, str] | None = None

    @override
    def read(self, snapshot: TapoKasaSnapshot, member: str | None = None) -> Any:
        """Return the raw value of the switch in a snapshot, None when not reported."""
        if self.read_fn is None:
            return super().read(snapshot, member)
        return self.read_fn(snapshot, member)

    def switch_request(
        self,
        enabled: bool,
        snapshot: TapoKasaSnapshot,
        member: str | None,
        lens: int | None,
    ) -> TapoKasaRequest:
        """Return the request that sets a position of the switch on a device.

        The lens is the main lens of a multi-lens camera, addressed in the
        per-lens form, None for a camera with a single lens.
        """
        if self.params_fn is not None:
            return TapoKasaRequest(
                method=self.method, params=self.params_fn(snapshot, member, enabled)
            )
        return self.request(enabled, member, lens)


def _supports_hdr(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether the main video stream can be switched to high dynamic range.

    A camera without it may still report the setting, always off: only the
    list of the values the setting accepts tells.
    """
    return "1" in (snapshot.get(catalog.VIDEO_CAPABILITY, *_VIDEO_STREAM, "hdrs") or ())


def _links_target(target: str, snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether the moving lens of a camera can follow a kind of target.

    Firmware names the kind either alone or with a support suffix.
    """
    return "1" in (
        snapshot.get(catalog.LINKAGE_CAPABILITY, *_LINKAGE_CAPABILITY, name)
        for name in (target, f"{target}_support")
    )


def _patrolling(action: Any) -> bool:
    """Tell whether the patrol action a camera reports is a running patrol."""
    return isinstance(action, str) and action not in ("", _PATROL_IDLE)


def _hdr_setting(enabled: bool) -> JsonObject:
    """Return the parameters that set high dynamic range on the main stream."""
    return {"hdr": int(enabled), "secname": "main"}


def _reversed_flag(enabled: bool) -> int:
    """Return the flag of a setting the wire stores as its opposite."""
    return int(not enabled)


def _reversed_text(enabled: bool) -> str:
    """Return the text of a setting the wire stores as its opposite."""
    return catalog.on_off(not enabled)


def _flip(enabled: bool) -> str:
    """Return the image flip position that turns the image upside down or not."""
    return _FLIPPED if enabled else catalog.on_off(False)


def _auto_upgrade(enabled: bool) -> JsonObject:
    """Return the automatic update settings that switch it on or off."""
    return {"enabled": catalog.on_off(enabled), "random_range": _UPGRADE_SPREAD}


def _child_motion_params(
    snapshot: TapoKasaSnapshot, _member: str | None, enabled: bool
) -> JsonObject:
    """Return the parameters that switch motion detection on a hub child.

    The firmware of a hub child needs the sensitivity in every motion
    detection write, both as the digital level, sent back as it is read, and
    as its word, derived from the level when the device does not report it.
    Without a reported level, the position is sent alone.

    The word derived is that of the first sensitivity level whose written
    number the digital level does not exceed, the highest level above them
    all: the bands of the firmware of hub children.
    """
    values: JsonObject = {"enabled": catalog.on_off(enabled)}
    level = snapshot.get(catalog.MOTION_DETECTION, *_MOTION, "digital_sensitivity")
    if (number := whole_number(level)) is not None:
        word = snapshot.get(catalog.MOTION_DETECTION, *_MOTION, "sensitivity")
        values |= {
            "digital_sensitivity": level,
            "sensitivity": word
            if isinstance(word, str)
            else str(
                next(
                    (
                        band
                        for band, top in SENSITIVITY_NUMBERS.items()
                        if number <= int(top)
                    ),
                    TapoKasaSensitivity.HIGH,
                )
            ),
        }
    return catalog.nest(*_MOTION, value=values)


def _reboot_params(
    snapshot: TapoKasaSnapshot, _member: str | None, enabled: bool
) -> JsonObject:
    """Return the parameters that switch the automatic reboot, schedule kept.

    The device expects the whole schedule in the write: the time and the day
    go back as they are read and the random spread as a number, the members
    the device does not report being left out.
    """
    values: JsonObject = {"enabled": catalog.on_off(enabled)} | {
        key: value
        for key in _REBOOT_KEPT
        if (value := snapshot.get(catalog.REBOOT_SCHEDULE, *_REBOOT, key)) is not None
    }
    if (
        spread := whole_number(
            snapshot.get(catalog.REBOOT_SCHEDULE, *_REBOOT, "random_range")
        )
    ) is not None:
        values["random_range"] = spread
    return catalog.nest(*_REBOOT, value=values)


def _alarm_events(snapshot: TapoKasaSnapshot) -> list[JsonObject]:
    """Return the items of the alarm trigger list of a camera."""
    events = snapshot.get(catalog.ALERT_EVENT_TYPES, *_ALARM_EVENTS)
    return (
        [event for event in events if isinstance(event, dict)]
        if isinstance(events, list)
        else []
    )


def _alarm_event_names(snapshot: TapoKasaSnapshot) -> Mapping[str, str]:
    """Return the detections that can set off the alarm, each named as listed.

    A detection is identified by its name in the list, which is the only
    name the camera gives it.
    """
    return {
        name: name
        for event in _alarm_events(snapshot)
        if isinstance(name := event.get("name"), str) and name
    }


def _alarm_trigger(snapshot: TapoKasaSnapshot, member: str | None) -> Any:
    """Return whether a detection sets off the alarm, None when not listed."""
    return next(
        (
            event.get("enabled")
            for event in _alarm_events(snapshot)
            if event.get("name") == member
        ),
        None,
    )


def _alarm_trigger_params(
    snapshot: TapoKasaSnapshot, member: str | None, enabled: bool
) -> JsonObject:
    """Return the parameters that set whether a detection sets off the alarm.

    The camera takes the list back whole, each item reduced to its name and
    its position, with the position of the detection written changed.
    """
    return catalog.nest(
        *_ALARM_EVENTS,
        value=[
            {key: event[key] for key in _ALARM_EVENT_KEPT if key in event}
            | (
                {"enabled": catalog.on_off(enabled)}
                if event.get("name") == member
                else {}
            )
            for event in _alarm_events(snapshot)
        ],
    )


# Switches of a device, each created when the device reports its setting.
SWITCHES: Final = (
    TapoKasaSwitchEntityDescription(
        key="privacy_mode",
        translation_key="privacy_mode",
        entity_category=EntityCategory.CONFIG,
        query=catalog.LENS_MASK,
        path=("lens_mask", "lens_mask_info", "enabled"),
        method="setLensMaskConfig",
    ),
    # A doorbell may report its LED as automatic, which is not switched off.
    TapoKasaSwitchEntityDescription(
        key="led",
        translation_key="led",
        entity_category=EntityCategory.CONFIG,
        query=catalog.LED,
        path=("led", "config", "enabled"),
        value_fn=partial(ne, "off"),
        on_value=True,
        method="setLedStatus",
    ),
    # A chime stores whether its LED is switched off, as a number. No device
    # answers both this read and the one above, hence the shared key.
    TapoKasaSwitchEntityDescription(
        key="led",
        translation_key="led",
        entity_category=EntityCategory.CONFIG,
        query=catalog.CHIME_INFO,
        path=("led_off",),
        on_value=0,
        method="set_led_off",
        encode_fn=_reversed_flag,
    ),
    TapoKasaSwitchEntityDescription(
        key="hdr",
        translation_key="hdr",
        entity_category=EntityCategory.CONFIG,
        query=catalog.VIDEO_QUALITIES,
        path=("video", "main", "hdr"),
        exists_fn=_supports_hdr,
        on_value="1",
        method="setHDR",
        write_path=("video", "set_hdr"),
        encode_fn=_hdr_setting,
    ),
    TapoKasaSwitchEntityDescription(
        key="diagnose_mode",
        translation_key="diagnose_mode",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.DIAGNOSE_MODE,
        path=("system", "sys", "diagnose_mode"),
        method="setDiagnoseMode",
    ),
    TapoKasaSwitchEntityDescription(
        key="privacy_zones",
        translation_key="privacy_zones",
        entity_category=EntityCategory.CONFIG,
        query=catalog.PRIVACY_ZONES,
        path=("cover", "cover", "enabled"),
        method="setCoverConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="notifications",
        translation_key="notifications",
        entity_category=EntityCategory.CONFIG,
        query=catalog.NOTIFICATIONS,
        path=("msg_push", "chn1_msg_push_info", "notification_enabled"),
        method="setMsgPushConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="rich_notifications",
        translation_key="rich_notifications",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.NOTIFICATIONS,
        path=("msg_push", "chn1_msg_push_info", "rich_notification_enabled"),
        method="setMsgPushConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="motion_detection",
        translation_key="motion_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.MOTION_DETECTION,
        path=(*_MOTION, "enabled"),
        exists_fn=is_root,
        method="setDetectionConfig",
        per_lens=True,
    ),
    # A hub child is written its sensitivity next to the position. No device
    # is both reached directly and through a hub, hence the shared key.
    TapoKasaSwitchEntityDescription(
        key="motion_detection",
        translation_key="motion_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.MOTION_DETECTION,
        path=(*_MOTION, "enabled"),
        exists_fn=is_child,
        method="setDetectionConfig",
        params_fn=_child_motion_params,
    ),
    TapoKasaSwitchEntityDescription(
        key="person_detection",
        translation_key="person_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.PERSON_DETECTION,
        path=("people_detection", "detection", "enabled"),
        method="setPersonDetectionConfig",
        per_lens=True,
    ),
    TapoKasaSwitchEntityDescription(
        key="vehicle_detection",
        translation_key="vehicle_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.VEHICLE_DETECTION,
        path=("vehicle_detection", "detection", "enabled"),
        method="setVehicleDetectionConfig",
        per_lens=True,
    ),
    TapoKasaSwitchEntityDescription(
        key="pet_detection",
        translation_key="pet_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.PET_DETECTION,
        path=("pet_detection", "detection", "enabled"),
        method="setPetDetectionConfig",
        per_lens=True,
    ),
    TapoKasaSwitchEntityDescription(
        key="baby_cry_detection",
        translation_key="baby_cry_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.BABY_CRY_DETECTION,
        path=("sound_detection", "bcd", "enabled"),
        method="setBCDConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="bark_detection",
        translation_key="bark_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.BARK_DETECTION,
        path=("bark_detection", "detection", "enabled"),
        method="setBarkDetectionConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="meow_detection",
        translation_key="meow_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.MEOW_DETECTION,
        path=("meow_detection", "detection", "enabled"),
        method="setMeowDetectionConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="glass_break_detection",
        translation_key="glass_break_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.GLASS_DETECTION,
        path=("glass_detection", "detection", "enabled"),
        method="setGlassDetectionConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="tamper_detection",
        translation_key="tamper_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.TAMPER_DETECTION,
        path=("tamper_detection", "tamper_det", "enabled"),
        method="setTamperDetectionConfig",
        per_lens=True,
    ),
    TapoKasaSwitchEntityDescription(
        key="line_crossing_detection",
        translation_key="line_crossing_detection",
        entity_category=EntityCategory.CONFIG,
        query=catalog.LINE_CROSSING_DETECTION,
        path=("linecrossing_detection", "detection", "enabled"),
        method="setLinecrossingDetectionConfig",
        per_lens=True,
    ),
    TapoKasaSwitchEntityDescription(
        key="lens_distortion_correction",
        translation_key="lens_distortion_correction",
        entity_category=EntityCategory.CONFIG,
        query=catalog.IMAGE,
        path=("image", "switch", "ldc"),
        method="setLdc",
        per_lens=True,
    ),
    # A camera reached directly flips its image with the image settings, a
    # hub child with its rotation, each read through its own method.
    TapoKasaSwitchEntityDescription(
        key="flip",
        translation_key="flip",
        entity_category=EntityCategory.CONFIG,
        query=catalog.IMAGE,
        path=("image", "switch", "flip_type"),
        exists_fn=is_root,
        on_value=_FLIPPED,
        method="setLdc",
        encode_fn=_flip,
        per_lens=True,
    ),
    TapoKasaSwitchEntityDescription(
        key="flip",
        translation_key="flip",
        entity_category=EntityCategory.CONFIG,
        query=catalog.ROTATION,
        path=("image", "switch", "flip_type"),
        exists_fn=is_child,
        on_value=_FLIPPED,
        method="setRotationStatus",
        encode_fn=_flip,
    ),
    # Only the switch of the recording plan is written: its days are kept.
    TapoKasaSwitchEntityDescription(
        key="recording",
        translation_key="recording",
        entity_category=EntityCategory.CONFIG,
        query=catalog.RECORD_PLAN,
        path=("record_plan", "chn1_channel", "enabled"),
        method="setRecordPlan",
    ),
    TapoKasaSwitchEntityDescription(
        key="record_audio",
        translation_key="record_audio",
        entity_category=EntityCategory.CONFIG,
        query=catalog.AUDIO,
        path=("audio_config", "record_audio", "enabled"),
        method="setRecordAudio",
    ),
    # The device stores whether the microphone is muted: the switch is on
    # while it listens.
    TapoKasaSwitchEntityDescription(
        key="microphone",
        translation_key="microphone",
        entity_category=EntityCategory.CONFIG,
        query=catalog.AUDIO,
        path=("audio_config", "microphone", "mute"),
        on_value="off",
        method="setMicrophoneVolume",
        encode_fn=_reversed_text,
    ),
    TapoKasaSwitchEntityDescription(
        key="noise_cancellation",
        translation_key="noise_cancellation",
        entity_category=EntityCategory.CONFIG,
        query=catalog.AUDIO,
        path=("audio_config", "microphone", "noise_cancelling"),
        method="setMicrophoneVolume",
    ),
    TapoKasaSwitchEntityDescription(
        key="motion_tracking",
        translation_key="motion_tracking",
        entity_category=EntityCategory.CONFIG,
        query=catalog.TARGET_TRACK,
        path=("target_track", "target_track_info", "enabled"),
        method="setTargetTrackConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="track_people",
        translation_key="track_people",
        entity_category=EntityCategory.CONFIG,
        query=catalog.SMART_TRACK,
        path=("smart_track", "smart_track_info", "people_enabled"),
        method="setSmartTrackConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="track_vehicles",
        translation_key="track_vehicles",
        entity_category=EntityCategory.CONFIG,
        query=catalog.SMART_TRACK,
        path=("smart_track", "smart_track_info", "vehicle_enabled"),
        method="setSmartTrackConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="track_pets",
        translation_key="track_pets",
        entity_category=EntityCategory.CONFIG,
        query=catalog.SMART_TRACK,
        path=("smart_track", "smart_track_info", "pet_enabled"),
        method="setSmartTrackConfig",
    ),
    TapoKasaSwitchEntityDescription(
        key="linked_tracking_people",
        translation_key="linked_tracking_people",
        entity_category=EntityCategory.CONFIG,
        query=catalog.LINKAGE_TARGETS,
        path=("dual_cam_linkage", "people_enabled"),
        exists_fn=partial(_links_target, "people"),
        method="modifyLinkageTargetSetting",
        write_path=(
            "dual_cam_linkage",
            "modify_linkage_target_setting",
            "people_enabled",
        ),
    ),
    TapoKasaSwitchEntityDescription(
        key="linked_tracking_vehicles",
        translation_key="linked_tracking_vehicles",
        entity_category=EntityCategory.CONFIG,
        query=catalog.LINKAGE_TARGETS,
        path=("dual_cam_linkage", "vehicle_enabled"),
        exists_fn=partial(_links_target, "vehicle"),
        method="modifyLinkageTargetSetting",
        write_path=(
            "dual_cam_linkage",
            "modify_linkage_target_setting",
            "vehicle_enabled",
        ),
    ),
    TapoKasaSwitchEntityDescription(
        key="linked_tracking_pets",
        translation_key="linked_tracking_pets",
        entity_category=EntityCategory.CONFIG,
        query=catalog.LINKAGE_TARGETS,
        path=("dual_cam_linkage", "pet_enabled"),
        exists_fn=partial(_links_target, "pet"),
        method="modifyLinkageTargetSetting",
        write_path=("dual_cam_linkage", "modify_linkage_target_setting", "pet_enabled"),
    ),
    # A patrol is a run of the motor rather than a setting, hence no
    # category. The read names the patrol running, if any.
    TapoKasaSwitchEntityDescription(
        key="preset_patrol",
        translation_key="preset_patrol",
        query=catalog.PATROL,
        path=("patrol", "patrol", "action"),
        component="ptz",
        value_fn=_patrolling,
        on_value=True,
        method="setPatrolStatus",
        write_path=("patrol", "set_patrol_status", "value"),
    ),
    TapoKasaSwitchEntityDescription(
        key="auto_update",
        translation_key="auto_update",
        entity_category=EntityCategory.CONFIG,
        query=catalog.AUTO_UPGRADE,
        path=("auto_upgrade", "common", "enabled"),
        method="setFirmwareAutoUpgradeConfig",
        write_path=("auto_upgrade", "common"),
        encode_fn=_auto_upgrade,
    ),
    TapoKasaSwitchEntityDescription(
        key="auto_reboot",
        translation_key="auto_reboot",
        entity_category=EntityCategory.CONFIG,
        query=catalog.REBOOT_SCHEDULE,
        path=(*_REBOOT, "enabled"),
        method="setReboot",
        params_fn=_reboot_params,
    ),
    # One switch per detection that can set off the alarm of a camera.
    TapoKasaSwitchEntityDescription(
        key="alarm_trigger",
        translation_key="alarm_trigger",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        query=catalog.ALERT_EVENT_TYPES,
        path=_ALARM_EVENTS,
        members_fn=_alarm_event_names,
        member_translation_keys=_ALARM_TRIGGER_KEYS,
        read_fn=_alarm_trigger,
        method="setAlertEventType",
        params_fn=_alarm_trigger_params,
    ),
    # A chime rings for a paired doorbell while the flag of that doorbell is
    # set. The settings of each doorbell are written with its MAC address.
    TapoKasaSwitchEntityDescription(
        key="doorbell_ring",
        translation_key="doorbell_ring",
        entity_category=EntityCategory.CONFIG,
        query=catalog.CHIME_ALARMS,
        path=(MEMBER, "on_off"),
        members_fn=chime_doorbells,
        on_value=1,
        method="set_chime_alarm_configure",
        write_path=("on_off",),
        member_key="mac",
        encode_fn=int,
    ),
)


class TapoKasaSwitch(TapoKasaWriteEntity, SwitchEntity):
    """Switch showing and writing one on/off setting of a device."""

    entity_description: TapoKasaSwitchEntityDescription

    def __init__(
        self,
        coordinator: TapoKasaCoordinator,
        description: TapoKasaSwitchEntityDescription,
        member: str | None = None,
    ) -> None:
        """Initialize the switch, under the name of its member when it has one."""
        super().__init__(coordinator, description, member)
        if member is not None and (
            key := (description.member_translation_keys or {}).get(member)
        ):
            self._attr_translation_key = key

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read the position of the switch."""
        self._attr_is_on = self._value(snapshot) == self.entity_description.on_value

    @override
    async def async_turn_on(self, **_kwargs: Any) -> None:
        """Switch the setting on."""
        await self._async_switch(True)

    @override
    async def async_turn_off(self, **_kwargs: Any) -> None:
        """Switch the setting off."""
        await self._async_switch(False)

    async def _async_switch(self, enabled: bool) -> None:
        """Write a position of the switch, then read the device again."""
        description = self.entity_description
        await self._async_write(
            description,
            description.switch_request(
                enabled,
                self.coordinator.data,
                self.member,
                main_lens(self.coordinator.device.lenses),
            ),
        )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches of a device and of the cameras paired with it."""
    async_track_entities(entry, async_add_entities, TapoKasaSwitch, SWITCHES)
