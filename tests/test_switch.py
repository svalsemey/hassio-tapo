"""Tests of the switch platform of the Tapo / Kasa integration."""

from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
import logging
from typing import Any, Final
from unittest.mock import patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa.client import (
    SWITCH_KINDS,
    JsonObject,
    TapoKasaDialect,
    catalog,
)
from custom_components.tapo_kasa.client.const import CODE_COMMON_FAILED
from custom_components.tapo_kasa.const import DOMAIN
from custom_components.tapo_kasa.entity import MEMBER
from custom_components.tapo_kasa.switch import SWITCHES, TapoKasaSwitch
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_component import DATA_INSTANCES

from .conftest import (
    ATTEMPTS,
    ENTITY_LOGGER,
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    NO_SUCH_METHOD,
    REFUSED,
    advance,
    fixtures_to_set_up,
    give_up,
    setup_integration,
)
from .fake_device import UNKNOWN_METHOD, FakeCall, FakeDevice
from .platform_layers import assert_state_follows_device, assert_writes
from .wire_passthrough import PassthroughWire

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Switches of the camera reached directly that the tests use more than once.
PRIVACY_MODE: Final = "switch.living_room_camera_privacy_mode"
ALARM_ON_MOTION: Final = "switch.living_room_camera_alarm_on_motion_detection"
ALARM_ON_PEOPLE: Final = "switch.living_room_camera_alarm_on_person_detection"
AUTOMATIC_REBOOT: Final = "switch.living_room_camera_automatic_reboot"

# Switches of the camera paired with the hub.
CHILD_MOTION: Final = "switch.garden_camera_motion_detection"
CHILD_LED: Final = "switch.garden_camera_led"

# Switches of the chime for each of its doorbells, in pairing order, and the
# MAC addresses of these doorbells as the chime lists them.
FIRST_RING: Final = "switch.hallway_chime_doorbell_1_ring"
SECOND_RING: Final = "switch.hallway_chime_doorbell_2_ring"
THIRD_RING: Final = "switch.hallway_chime_doorbell_3_ring"
FIRST_DOORBELL: Final = "02-00-00-00-D2-25"
SECOND_DOORBELL: Final = "02-00-00-00-D2-30"
THIRD_DOORBELL: Final = "02-00-00-00-D2-35"

# Settings of a doorbell paired with the chime.
RING_SETTINGS: Final = {"type": "Doorbell Ring 2", "volume": "8", "duration": 15}

# Light switches paired with the SMART hub, with the switch of each and of
# its LED: the one-gang switch on with its LED off, the first gang of the
# two-gang switch off with its LED on, and the LED of its second gang.
PORCH_ID: Final = "4D7A0CD210C36156AFC8A69287AEEC8EA76F1AE4"
PORCH: Final = "switch.porch_light"
PORCH_LED: Final = "switch.porch_light_led"
STAIRS_ID: Final = "F7CDC472E9E85D1F608098618EE9772EBF7FD6B2"
STAIRS: Final = "switch.stairs_light"
STAIRS_LED: Final = "switch.stairs_light_led"
LANDING_LED: Final = "switch.landing_light_led"

# Property of every entity that tells whether its registry entry starts
# enabled, kept before the fixture that enables every entity replaces it.
REGISTRY_DEFAULT: Final = Entity.__dict__["entity_registry_enabled_default"]

# Radiator valve paired with the SMART hub, unlocked, and its child lock.
VALVE_ID: Final = "CA3A378B34133FB9F54AEAA4179F955841EA9E57"
CHILD_LOCK: Final = "switch.office_radiator_child_lock"

# Automatic updates of the SMART hub.
HUB_AUTO_UPDATE: Final = "switch.hallway_hub_automatic_updates"

# Error code of a SMART method a device does not have.
SMART_NO_SUCH_METHOD: Final = UNKNOWN_METHOD[TapoKasaDialect.SMART]


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the switch platform."""
    return [Platform.SWITCH]


def _apply_writes(
    device: FakeDevice, write: str, read: str, change: JsonObject
) -> None:
    """Make a device answer a read differently once it received a write."""

    def store(_params: Any) -> int:
        """Accept the write and change what the read answers."""
        device.set(read, device.responses[read] | change)
        return 0

    device.set(write, store)


def _ring_settings(params: JsonObject) -> JsonObject:
    """Answer the settings of any doorbell, ringing for it."""
    return RING_SETTINGS | {"on_off": 1, "mac": params["mac"]}


async def _switch(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """Switch an entity on or off and wait for the outcome."""
    await hass.services.async_call(
        SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the switches of every kind of device.

    The setup logs no error: in particular, the descriptions that share a
    key never both apply to one device, which Home Assistant would report
    while it drops the second entity.
    """
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)
    assert not [
        record
        for record in caplog.get_records("setup")
        if record.levelno >= logging.ERROR
    ]


def test_disabled_by_default() -> None:
    """Test which switches wait for the user to enable them, by key and read.

    The LED of a light switch paired with a hub does, unlike the LED of a
    chime or of a camera.
    """
    assert {
        (description.key, description.query)
        for description in SWITCHES
        if not description.entity_registry_enabled_default
    } == {
        ("diagnose_mode", catalog.DIAGNOSE_MODE),
        ("rich_notifications", catalog.NOTIFICATIONS),
        ("alarm_trigger", catalog.ALERT_EVENT_TYPES),
        ("led", catalog.CHILD_ENTRY),
    }


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_child_led_disabled_in_registry(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the LED switches of the light switches a hub pairs start disabled.

    The entities are registered with the default of their description, not
    with the one the module enables every entity with: the LED of the
    one-gang and of both two-gang switches is disabled, every other switch
    of the hub and of the devices it pairs enabled.
    """
    with patch.object(Entity, "entity_registry_enabled_default", REGISTRY_DEFAULT):
        await setup_integration(hass, mock_config_entry)

    entries = er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
    assert {
        entry.entity_id: entry.disabled_by
        for entry in entries
        if entry.disabled_by is not None
    } == dict.fromkeys(
        (PORCH_LED, STAIRS_LED, LANDING_LED), er.RegistryEntryDisabler.INTEGRATION
    )
    assert {PORCH, STAIRS, CHILD_LOCK, HUB_AUTO_UPDATE} <= {
        entry.entity_id for entry in entries
    }


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_no_switch(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a chime that reports neither its LED, its updates nor a paired doorbell."""
    info = fake_device.responses["get_device_info"]
    assert isinstance(info, dict)
    fake_device.set(
        "get_device_info",
        {key: value for key, value in info.items() if key != "led_off"},
    )
    fake_device.set("get_pair_list", {"mac_list": []})
    fake_device.responses.pop("get_auto_update_info")

    await setup_integration(hass, mock_config_entry)

    assert not hass.states.async_entity_ids(SWITCH_DOMAIN)
    assert not er.async_entries_for_config_entry(entity_registry, ENTRY_ID)


@pytest.mark.parametrize(
    ("fixture_name", "child_id", "entity_id", "service", "write", "read"),
    [
        pytest.param(
            "camera_c225",
            None,
            PRIVACY_MODE,
            SERVICE_TURN_ON,
            FakeCall(
                "setLensMaskConfig",
                {"lens_mask": {"lens_mask_info": {"enabled": "on"}}},
            ),
            FakeCall(
                "getLensMaskConfig",
                {"lens_mask": {"lens_mask_info": {"enabled": "on"}}},
            ),
            id="privacy_mode",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_led",
            SERVICE_TURN_OFF,
            FakeCall("setLedStatus", {"led": {"config": {"enabled": "off"}}}),
            FakeCall("getLedStatus", {"led": {"config": {"enabled": "off"}}}),
            id="led",
        ),
        pytest.param(
            "doorbell_d225",
            None,
            "switch.front_door_led",
            SERVICE_TURN_OFF,
            FakeCall("setLedStatus", {"led": {"config": {"enabled": "off"}}}),
            FakeCall("getLedStatus", {"led": {"config": {"enabled": "off"}}}),
            id="automatic_led",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_hdr",
            SERVICE_TURN_ON,
            FakeCall("setHDR", {"video": {"set_hdr": {"hdr": 1, "secname": "main"}}}),
            FakeCall("getVideoQualities", {"video": {"main": {"hdr": "1"}}}),
            id="hdr",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_diagnose_mode",
            SERVICE_TURN_ON,
            FakeCall("setDiagnoseMode", {"system": {"sys": {"diagnose_mode": "on"}}}),
            FakeCall("getDiagnoseMode", {"system": {"sys": {"diagnose_mode": "on"}}}),
            id="diagnose_mode",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_privacy_zones",
            SERVICE_TURN_ON,
            FakeCall("setCoverConfig", {"cover": {"cover": {"enabled": "on"}}}),
            FakeCall("getCoverConfig", {"cover": {"cover": {"enabled": "on"}}}),
            id="privacy_zones",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_notifications",
            SERVICE_TURN_OFF,
            FakeCall(
                "setMsgPushConfig",
                {"msg_push": {"chn1_msg_push_info": {"notification_enabled": "off"}}},
            ),
            FakeCall(
                "getMsgPushConfig",
                {"msg_push": {"chn1_msg_push_info": {"notification_enabled": "off"}}},
            ),
            id="notifications",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_rich_notifications",
            SERVICE_TURN_ON,
            FakeCall(
                "setMsgPushConfig",
                {
                    "msg_push": {
                        "chn1_msg_push_info": {"rich_notification_enabled": "on"}
                    }
                },
            ),
            FakeCall(
                "getMsgPushConfig",
                {
                    "msg_push": {
                        "chn1_msg_push_info": {"rich_notification_enabled": "on"}
                    }
                },
            ),
            id="rich_notifications",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_motion_detection",
            SERVICE_TURN_OFF,
            FakeCall(
                "setDetectionConfig",
                {"motion_detection": {"motion_det": {"enabled": "off"}}},
            ),
            FakeCall(
                "getDetectionConfig",
                {"motion_detection": {"motion_det": {"enabled": "off"}}},
            ),
            id="motion_detection",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_person_detection",
            SERVICE_TURN_OFF,
            FakeCall(
                "setPersonDetectionConfig",
                {"people_detection": {"detection": {"enabled": "off"}}},
            ),
            FakeCall(
                "getPersonDetectionConfig",
                {"people_detection": {"detection": {"enabled": "off"}}},
            ),
            id="person_detection",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_vehicle_detection",
            SERVICE_TURN_ON,
            FakeCall(
                "setVehicleDetectionConfig",
                {"vehicle_detection": {"detection": {"enabled": "on"}}},
            ),
            FakeCall(
                "getVehicleDetectionConfig",
                {"vehicle_detection": {"detection": {"enabled": "on"}}},
            ),
            id="vehicle_detection",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_pet_detection",
            SERVICE_TURN_ON,
            FakeCall(
                "setPetDetectionConfig",
                {"pet_detection": {"detection": {"enabled": "on"}}},
            ),
            FakeCall(
                "getPetDetectionConfig",
                {"pet_detection": {"detection": {"enabled": "on"}}},
            ),
            id="pet_detection",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_baby_cry_detection",
            SERVICE_TURN_ON,
            FakeCall("setBCDConfig", {"sound_detection": {"bcd": {"enabled": "on"}}}),
            FakeCall("getBCDConfig", {"sound_detection": {"bcd": {"enabled": "on"}}}),
            id="baby_cry_detection",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_dog_bark_detection",
            SERVICE_TURN_ON,
            FakeCall(
                "setBarkDetectionConfig",
                {"bark_detection": {"detection": {"enabled": "on"}}},
            ),
            FakeCall(
                "getBarkDetectionConfig",
                {"bark_detection": {"detection": {"enabled": "on"}}},
            ),
            id="bark_detection",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_cat_meow_detection",
            SERVICE_TURN_ON,
            FakeCall(
                "setMeowDetectionConfig",
                {"meow_detection": {"detection": {"enabled": "on"}}},
            ),
            FakeCall(
                "getMeowDetectionConfig",
                {"meow_detection": {"detection": {"enabled": "on"}}},
            ),
            id="meow_detection",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_glass_break_detection",
            SERVICE_TURN_ON,
            FakeCall(
                "setGlassDetectionConfig",
                {"glass_detection": {"detection": {"enabled": "on"}}},
            ),
            FakeCall(
                "getGlassDetectionConfig",
                {"glass_detection": {"detection": {"enabled": "on"}}},
            ),
            id="glass_detection",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_tamper_detection",
            SERVICE_TURN_ON,
            FakeCall(
                "setTamperDetectionConfig",
                {"tamper_detection": {"tamper_det": {"enabled": "on"}}},
            ),
            FakeCall(
                "getTamperDetectionConfig",
                {"tamper_detection": {"tamper_det": {"enabled": "on"}}},
            ),
            id="tamper_detection",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_line_crossing_detection",
            SERVICE_TURN_OFF,
            FakeCall(
                "setLinecrossingDetectionConfig",
                {"linecrossing_detection": {"detection": {"enabled": "off"}}},
            ),
            FakeCall(
                "getLinecrossingDetectionConfig",
                {"linecrossing_detection": {"detection": {"enabled": "off"}}},
            ),
            id="line_crossing_detection",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_lens_distortion_correction",
            SERVICE_TURN_ON,
            FakeCall("setLdc", {"image": {"switch": {"ldc": "on"}}}),
            FakeCall("getLdc", {"image": {"switch": {"ldc": "on"}}}),
            id="lens_distortion_correction",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_image_flip",
            SERVICE_TURN_ON,
            FakeCall("setLdc", {"image": {"switch": {"flip_type": "center"}}}),
            FakeCall("getLdc", {"image": {"switch": {"flip_type": "center"}}}),
            id="flip",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_recording",
            SERVICE_TURN_OFF,
            FakeCall(
                "setRecordPlan", {"record_plan": {"chn1_channel": {"enabled": "off"}}}
            ),
            FakeCall(
                "getRecordPlan", {"record_plan": {"chn1_channel": {"enabled": "off"}}}
            ),
            id="recording",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_record_audio",
            SERVICE_TURN_OFF,
            FakeCall(
                "setRecordAudio",
                {"audio_config": {"record_audio": {"enabled": "off"}}},
            ),
            FakeCall(
                "getAudioConfig",
                {"audio_config": {"record_audio": {"enabled": "off"}}},
            ),
            id="record_audio",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_microphone",
            SERVICE_TURN_OFF,
            FakeCall(
                "setMicrophoneVolume", {"audio_config": {"microphone": {"mute": "on"}}}
            ),
            FakeCall(
                "getAudioConfig", {"audio_config": {"microphone": {"mute": "on"}}}
            ),
            id="microphone",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_noise_cancellation",
            SERVICE_TURN_OFF,
            FakeCall(
                "setMicrophoneVolume",
                {"audio_config": {"microphone": {"noise_cancelling": "off"}}},
            ),
            FakeCall(
                "getAudioConfig",
                {"audio_config": {"microphone": {"noise_cancelling": "off"}}},
            ),
            id="noise_cancellation",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_motion_tracking",
            SERVICE_TURN_ON,
            FakeCall(
                "setTargetTrackConfig",
                {"target_track": {"target_track_info": {"enabled": "on"}}},
            ),
            FakeCall(
                "getTargetTrackConfig",
                {"target_track": {"target_track_info": {"enabled": "on"}}},
            ),
            id="motion_tracking",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_track_people",
            SERVICE_TURN_ON,
            FakeCall(
                "setSmartTrackConfig",
                {"smart_track": {"smart_track_info": {"people_enabled": "on"}}},
            ),
            FakeCall(
                "getSmartTrackConfig",
                {"smart_track": {"smart_track_info": {"people_enabled": "on"}}},
            ),
            id="track_people",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_track_vehicles",
            SERVICE_TURN_ON,
            FakeCall(
                "setSmartTrackConfig",
                {"smart_track": {"smart_track_info": {"vehicle_enabled": "on"}}},
            ),
            FakeCall(
                "getSmartTrackConfig",
                {"smart_track": {"smart_track_info": {"vehicle_enabled": "on"}}},
            ),
            id="track_vehicles",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_track_pets",
            SERVICE_TURN_ON,
            FakeCall(
                "setSmartTrackConfig",
                {"smart_track": {"smart_track_info": {"pet_enabled": "on"}}},
            ),
            FakeCall(
                "getSmartTrackConfig",
                {"smart_track": {"smart_track_info": {"pet_enabled": "on"}}},
            ),
            id="track_pets",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_preset_patrol",
            SERVICE_TURN_ON,
            FakeCall(
                "setPatrolStatus", {"patrol": {"set_patrol_status": {"value": "on"}}}
            ),
            FakeCall("getPatrolAction", {"patrol": {"patrol": {"action": "preset"}}}),
            id="preset_patrol",
        ),
        pytest.param(
            "camera_c225",
            None,
            "switch.living_room_camera_automatic_updates",
            SERVICE_TURN_OFF,
            FakeCall(
                "setFirmwareAutoUpgradeConfig",
                {"auto_upgrade": {"common": {"enabled": "off", "random_range": 120}}},
            ),
            FakeCall(
                "getFirmwareAutoUpgradeConfig",
                {"auto_upgrade": {"common": {"enabled": "off"}}},
            ),
            id="auto_update",
        ),
        pytest.param(
            "camera_c225",
            None,
            AUTOMATIC_REBOOT,
            SERVICE_TURN_ON,
            FakeCall(
                "setReboot",
                {
                    "timing_reboot": {
                        "reboot": {
                            "enabled": "on",
                            "time": "03:00:00",
                            "day": "7",
                            "random_range": 30,
                        }
                    }
                },
            ),
            FakeCall("getReboot", {"timing_reboot": {"reboot": {"enabled": "on"}}}),
            id="auto_reboot",
        ),
        pytest.param(
            "camera_c225",
            None,
            ALARM_ON_PEOPLE,
            SERVICE_TURN_ON,
            FakeCall(
                "setAlertEventType",
                {
                    "msg_alarm": {
                        "msg_alarm_type": [
                            {"name": "motion", "enabled": "on"},
                            {"name": "people", "enabled": "on"},
                        ]
                    }
                },
            ),
            FakeCall(
                "getAlertEventType",
                {
                    "msg_alarm": {
                        "msg_alarm_type": [{"name": "people", "enabled": "on"}]
                    }
                },
            ),
            id="alarm_trigger",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "switch.driveway_camera_motion_detection",
            SERVICE_TURN_OFF,
            FakeCall(
                "setDetectionConfig",
                {
                    "motion_detection": {
                        "chn_id": [1],
                        "motion_det_chn": {"1": {"enabled": "off"}},
                    }
                },
            ),
            FakeCall(
                "getDetectionConfig",
                {"motion_detection": {"motion_det_chn": {"1": {"enabled": "off"}}}},
            ),
            id="lens_motion_detection",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "switch.driveway_camera_person_detection",
            SERVICE_TURN_OFF,
            FakeCall(
                "setPersonDetectionConfig",
                {
                    "people_detection": {
                        "chn_id": [1],
                        "detection_chn": {"1": {"enabled": "off"}},
                    }
                },
            ),
            FakeCall(
                "getPersonDetectionConfig",
                {"people_detection": {"detection_chn": {"1": {"enabled": "off"}}}},
            ),
            id="lens_person_detection",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "switch.driveway_camera_vehicle_detection",
            SERVICE_TURN_ON,
            FakeCall(
                "setVehicleDetectionConfig",
                {
                    "vehicle_detection": {
                        "chn_id": [1],
                        "detection_chn": {"1": {"enabled": "on"}},
                    }
                },
            ),
            FakeCall(
                "getVehicleDetectionConfig",
                {"vehicle_detection": {"detection_chn": {"1": {"enabled": "on"}}}},
            ),
            id="lens_vehicle_detection",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "switch.driveway_camera_pet_detection",
            SERVICE_TURN_ON,
            FakeCall(
                "setPetDetectionConfig",
                {
                    "pet_detection": {
                        "chn_id": [1],
                        "detection_chn": {"1": {"enabled": "on"}},
                    }
                },
            ),
            FakeCall(
                "getPetDetectionConfig",
                {"pet_detection": {"detection_chn": {"1": {"enabled": "on"}}}},
            ),
            id="lens_pet_detection",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "switch.driveway_camera_tamper_detection",
            SERVICE_TURN_ON,
            FakeCall(
                "setTamperDetectionConfig",
                {
                    "tamper_detection": {
                        "chn_id": [1],
                        "tamper_det_chn": {"1": {"enabled": "on"}},
                    }
                },
            ),
            FakeCall(
                "getTamperDetectionConfig",
                {"tamper_detection": {"tamper_det_chn": {"1": {"enabled": "on"}}}},
            ),
            id="lens_tamper_detection",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "switch.driveway_camera_line_crossing_detection",
            SERVICE_TURN_OFF,
            FakeCall(
                "setLinecrossingDetectionConfig",
                {
                    "linecrossing_detection": {
                        "chn_id": [1],
                        "detection_chn": {"1": {"enabled": "off"}},
                    }
                },
            ),
            FakeCall(
                "getLinecrossingDetectionConfig",
                {
                    "linecrossing_detection": {
                        "detection_chn": {"1": {"enabled": "off"}}
                    }
                },
            ),
            id="lens_line_crossing_detection",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "switch.driveway_camera_lens_distortion_correction",
            SERVICE_TURN_ON,
            FakeCall(
                "setLdc",
                {"image": {"chn_id": [1], "switch_chn": {"1": {"ldc": "on"}}}},
            ),
            FakeCall("getLdc", {"image": {"switch_chn": {"1": {"ldc": "on"}}}}),
            id="lens_distortion_correction_per_lens",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "switch.driveway_camera_image_flip",
            SERVICE_TURN_ON,
            FakeCall(
                "setLdc",
                {
                    "image": {
                        "chn_id": [1],
                        "switch_chn": {"1": {"flip_type": "center"}},
                    }
                },
            ),
            FakeCall(
                "getLdc", {"image": {"switch_chn": {"1": {"flip_type": "center"}}}}
            ),
            id="lens_flip",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "switch.driveway_camera_linked_tracking_of_vehicles",
            SERVICE_TURN_ON,
            FakeCall(
                "modifyLinkageTargetSetting",
                {
                    "dual_cam_linkage": {
                        "modify_linkage_target_setting": {"vehicle_enabled": "on"}
                    }
                },
            ),
            FakeCall(
                "readLinkageTargetSetting",
                {"dual_cam_linkage": {"vehicle_enabled": "on"}},
            ),
            id="linked_tracking",
        ),
        pytest.param(
            HUB_FIXTURE,
            None,
            "switch.hallway_hub_automatic_reboot",
            SERVICE_TURN_ON,
            FakeCall(
                "setReboot",
                {
                    "timing_reboot": {
                        "reboot": {
                            "enabled": "on",
                            "time": "03:00:00",
                            "day": "7",
                            "random_range": 30,
                        }
                    }
                },
            ),
            FakeCall("getReboot", {"timing_reboot": {"reboot": {"enabled": "on"}}}),
            id="hub_auto_reboot",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            "switch.garden_camera_privacy_mode",
            SERVICE_TURN_ON,
            FakeCall(
                "setLensMaskConfig",
                {"lens_mask": {"lens_mask_info": {"enabled": "on"}}},
            ),
            FakeCall(
                "getLensMaskConfig",
                {"lens_mask": {"lens_mask_info": {"enabled": "on"}}},
            ),
            id="hub_camera_privacy_mode",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            CHILD_LED,
            SERVICE_TURN_OFF,
            FakeCall("setLedStatus", {"led": {"config": {"enabled": "off"}}}),
            FakeCall("getLedStatus", {"led": {"config": {"enabled": "off"}}}),
            id="hub_camera_led",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            CHILD_MOTION,
            SERVICE_TURN_OFF,
            FakeCall(
                "setDetectionConfig",
                {
                    "motion_detection": {
                        "motion_det": {
                            "enabled": "off",
                            "digital_sensitivity": "50",
                            "sensitivity": "medium",
                        }
                    }
                },
            ),
            FakeCall(
                "getDetectionConfig",
                {"motion_detection": {"motion_det": {"enabled": "off"}}},
            ),
            id="hub_camera_motion_detection",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            "switch.garden_camera_image_flip",
            SERVICE_TURN_ON,
            FakeCall(
                "setRotationStatus", {"image": {"switch": {"flip_type": "center"}}}
            ),
            FakeCall(
                "getRotationStatus", {"image": {"switch": {"flip_type": "center"}}}
            ),
            id="hub_camera_flip",
        ),
        pytest.param(
            "chime_d100c",
            None,
            "switch.hallway_chime_led",
            SERVICE_TURN_OFF,
            FakeCall("set_led_off", {"led_off": 1}),
            FakeCall("get_device_info", {"led_off": 1}),
            id="chime_led",
        ),
    ],
)
async def test_write(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str | None,
    entity_id: str,
    service: str,
    write: FakeCall,
    read: FakeCall,
) -> None:
    """Test the request a switch sends and the state it reads back afterwards.

    The read named by the test answers the given members once the device
    received the write, which is the only one the device receives, and the
    switch goes from the opposite position to the one written.
    """
    device = fake_device.children[child_id] if child_id else fake_device
    _apply_writes(device, write.method, read.method, read.params)
    before, after = (
        (STATE_OFF, STATE_ON) if service == SERVICE_TURN_ON else (STATE_ON, STATE_OFF)
    )
    assert hass.states.get(entity_id).state == before

    await _switch(hass, service, entity_id)

    assert device.writes() == [write]
    assert hass.states.get(entity_id).state == after


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_led_on(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the LED of a chime is switched on by clearing its off flag."""
    info = fake_device.responses["get_device_info"]
    assert isinstance(info, dict)
    fake_device.set("get_device_info", info | {"led_off": 1})
    _apply_writes(fake_device, "set_led_off", "get_device_info", {"led_off": 0})
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get("switch.hallway_chime_led").state == STATE_OFF

    await _switch(hass, SERVICE_TURN_ON, "switch.hallway_chime_led")

    assert fake_device.requests("set_led_off") == [
        FakeCall("set_led_off", {"led_off": 0})
    ]
    assert hass.states.get("switch.hallway_chime_led").state == STATE_ON


@pytest.mark.parametrize(
    ("detection", "written"),
    [
        pytest.param(
            {"enabled": "on", "digital_sensitivity": "20"},
            {"enabled": "off", "digital_sensitivity": "20", "sensitivity": "low"},
            id="low",
        ),
        pytest.param(
            {"enabled": "on", "digital_sensitivity": "21"},
            {"enabled": "off", "digital_sensitivity": "21", "sensitivity": "medium"},
            id="above_low",
        ),
        pytest.param(
            {"enabled": "on", "digital_sensitivity": "50"},
            {"enabled": "off", "digital_sensitivity": "50", "sensitivity": "medium"},
            id="medium",
        ),
        pytest.param(
            {"enabled": "on", "digital_sensitivity": 51},
            {"enabled": "off", "digital_sensitivity": 51, "sensitivity": "high"},
            id="high",
        ),
        pytest.param(
            {"enabled": "on", "digital_sensitivity": "100"},
            {"enabled": "off", "digital_sensitivity": "100", "sensitivity": "high"},
            id="highest",
        ),
        pytest.param(
            {"enabled": "on", "digital_sensitivity": "80", "sensitivity": "high"},
            {"enabled": "off", "digital_sensitivity": "80", "sensitivity": "high"},
            id="reported",
        ),
        pytest.param(
            {"enabled": "on", "digital_sensitivity": "high"},
            {"enabled": "off"},
            id="not_a_level",
        ),
        pytest.param({"enabled": "on"}, {"enabled": "off"}, id="no_level"),
    ],
)
@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_camera_motion_sensitivity(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    detection: JsonObject,
    written: JsonObject,
) -> None:
    """Test the sensitivity a camera paired with a hub is written with its motion."""
    child = fake_device.children[HUB_CAMERA_ID]
    child.set("getDetectionConfig", {"motion_detection": {"motion_det": detection}})
    await setup_integration(hass, mock_config_entry)

    await _switch(hass, SERVICE_TURN_OFF, CHILD_MOTION)

    assert child.requests("setDetectionConfig") == [
        FakeCall("setDetectionConfig", {"motion_detection": {"motion_det": written}})
    ]


@pytest.mark.parametrize(
    ("schedule", "written"),
    [
        pytest.param(
            {"enabled": "off", "random_range": 45},
            {"enabled": "on", "random_range": 45},
            id="number",
        ),
        pytest.param(
            {"enabled": "off", "time": "04:30:00", "random_range": "soon"},
            {"enabled": "on", "time": "04:30:00"},
            id="not_a_number",
        ),
    ],
)
async def test_auto_reboot_schedule(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    schedule: JsonObject,
    written: JsonObject,
) -> None:
    """Test that an automatic reboot is written with the schedule it reports."""
    fake_device.set("getReboot", {"timing_reboot": {"reboot": schedule}})
    await setup_integration(hass, mock_config_entry)

    await _switch(hass, SERVICE_TURN_ON, AUTOMATIC_REBOOT)

    assert fake_device.requests("setReboot") == [
        FakeCall("setReboot", {"timing_reboot": {"reboot": written}})
    ]


async def test_alarm_triggers(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the switches of the detections that set off the alarm of a camera.

    Only the named items of the list get a switch, a translated name for the
    detections the integration knows and the word of the camera for the
    others. The list is written back whole, each item reduced to its name and
    position, and a detection gets its switch when the camera starts listing
    it, while one it no longer lists becomes unavailable.
    """
    fake_device.set(
        "getAlertEventType",
        {
            "msg_alarm": {
                "msg_alarm_type": [
                    {"name": "motion", "enabled": "on", "alarm_type": "light"},
                    {"enabled": "on"},
                    "people",
                    {"name": "", "enabled": "off"},
                ]
            }
        },
    )
    await setup_integration(hass, mock_config_entry)
    assert [
        (entry.unique_id, entry.translation_key)
        for entry in er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
        if entry.unique_id.startswith(f"{ENTRY_ID}_alarm_trigger_")
    ] == [(f"{ENTRY_ID}_alarm_trigger_motion", "alarm_trigger_motion")]
    assert hass.states.get(ALARM_ON_MOTION).name == (
        "Living room camera Alarm on motion detection"
    )

    await _switch(hass, SERVICE_TURN_OFF, ALARM_ON_MOTION)
    assert fake_device.requests("setAlertEventType") == [
        FakeCall(
            "setAlertEventType",
            {
                "msg_alarm": {
                    "msg_alarm_type": [
                        {"name": "motion", "enabled": "off"},
                        {"enabled": "on"},
                        {"name": "", "enabled": "off"},
                    ]
                }
            },
        )
    ]

    fake_device.set(
        "getAlertEventType",
        {"msg_alarm": {"msg_alarm_type": [{"name": "glass", "enabled": "on"}]}},
    )
    await advance(hass, freezer)
    assert hass.states.get(ALARM_ON_MOTION).state == STATE_UNAVAILABLE
    glass = hass.states.get("switch.living_room_camera_alarm_on_glass")
    assert glass.state == STATE_ON
    assert glass.name == "Living room camera Alarm on glass"

    fake_device.set(
        "getAlertEventType",
        {"msg_alarm": {"msg_alarm_type": {"enabled": "off", "alarm_type": []}}},
    )
    await advance(hass, freezer)
    assert hass.states.get("switch.living_room_camera_alarm_on_glass").state == (
        STATE_UNAVAILABLE
    )


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_doorbell_ring(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a chime rings for each doorbell according to its own setting.

    The switch of a doorbell writes the MAC address the chime lists, a
    doorbell paired later gets its switch once the chime reports it, and the
    switch of an unpaired doorbell becomes unavailable.
    """
    entry = entity_registry.async_get(SECOND_RING)
    assert entry is not None
    assert entry.unique_id == f"{ENTRY_ID}_doorbell_ring_{format_mac(SECOND_DOORBELL)}"

    def answer(params: JsonObject) -> JsonObject:
        """Answer the settings of a doorbell, the second one silenced once written."""
        silenced = bool(fake_device.requests("set_chime_alarm_configure"))
        return RING_SETTINGS | {
            "on_off": 0 if silenced and params["mac"] == SECOND_DOORBELL else 1
        }

    fake_device.set("get_chime_alarm_configure", answer)

    await _switch(hass, SERVICE_TURN_OFF, SECOND_RING)

    assert fake_device.requests("set_chime_alarm_configure") == [
        FakeCall("set_chime_alarm_configure", {"mac": SECOND_DOORBELL, "on_off": 0})
    ]
    assert hass.states.get(SECOND_RING).state == STATE_OFF
    assert hass.states.get(FIRST_RING).state == STATE_ON
    assert hass.states.get(THIRD_RING) is None

    # The settings of a doorbell are read once the chime lists it.
    fake_device.set(
        "get_pair_list",
        {"mac_list": [FIRST_DOORBELL, SECOND_DOORBELL, THIRD_DOORBELL]},
    )
    fake_device.set("get_chime_alarm_configure", _ring_settings)
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(THIRD_RING).state == STATE_ON
    assert hass.states.get(SECOND_RING).state == STATE_ON

    # A doorbell the chime no longer lists leaves its switch unavailable.
    fake_device.set("get_pair_list", {"mac_list": [FIRST_DOORBELL, THIRD_DOORBELL]})
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(SECOND_RING).state == STATE_UNAVAILABLE
    assert hass.states.get(THIRD_RING).state == STATE_ON


@pytest.mark.parametrize(
    ("fixture_name", "absent"),
    [
        ("camera_c100", "switch.workshop_camera_hdr"),
        ("doorbell_d225", "switch.front_door_hdr"),
        ("camera_c100", "switch.workshop_camera_automatic_reboot"),
        ("camera_c100", "switch.workshop_camera_record_audio"),
        ("doorbell_d225", "switch.front_door_preset_patrol"),
        ("camera_c225", "switch.living_room_camera_linked_tracking_of_people"),
        (HUB_FIXTURE, "switch.hallway_hub_privacy_mode"),
        (HUB_FIXTURE, "switch.garden_camera_microphone"),
        (HUB_FIXTURE, "switch.garden_camera_diagnose_mode"),
    ],
)
async def test_switch_absent(
    hass: HomeAssistant, init_integration: MockConfigEntry, absent: str
) -> None:
    """Test settings a device does not report, or cannot have, get no switch."""
    assert hass.states.async_entity_ids(SWITCH_DOMAIN)
    assert hass.states.get(absent) is None


async def test_patrol_needs_motor(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a camera without a pan and tilt motor gets no patrol switch.

    The camera reports a patrol action anyway.
    """
    components = fake_device.responses["getAppComponentList"]
    assert isinstance(components, dict)
    fake_device.set(
        "getAppComponentList",
        {
            "app_component": {
                "app_component_list": [
                    component
                    for component in components["app_component"]["app_component_list"]
                    if component["name"] != "ptz"
                ]
            }
        },
    )
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get("switch.living_room_camera_privacy_mode") is not None
    assert hass.states.get("switch.living_room_camera_preset_patrol") is None


@pytest.mark.parametrize("fixture_name", ["camera_c246d"])
async def test_linked_tracking_capability(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the kinds of target the lens linkage supports, under both spellings."""
    fake_device.set(
        "getLinkageTargetCapability",
        {
            "dual_cam_linkage": {
                "linkage_target_capability": {
                    "people_support": "1",
                    "vehicle": "0",
                    "pet_support": "0",
                }
            }
        },
    )
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get("switch.driveway_camera_linked_tracking_of_people")
    assert hass.states.get("switch.driveway_camera_linked_tracking_of_vehicles") is None
    assert hass.states.get("switch.driveway_camera_linked_tracking_of_pets") is None


async def test_hdr_needs_capability(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a camera whose main stream cannot use HDR gets no HDR switch.

    The camera reports the setting anyway.
    """
    capability = fake_device.responses["getVideoCapability"]
    assert isinstance(capability, dict)
    fake_device.set(
        "getVideoCapability",
        {
            "video_capability": {
                "main": capability["video_capability"]["main"] | {"hdrs": ["0"]}
            }
        },
    )
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(PRIVACY_MODE) is not None
    assert hass.states.get("switch.living_room_camera_hdr") is None


async def test_flip_of_camera_reached_directly(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a camera reached directly never flips its image by its rotation.

    The camera answers the rotation read with the flip, but not the image
    settings read the flip of such a camera is written with.
    """
    image = fake_device.responses["getLdc"]
    assert isinstance(image, dict)
    fake_device.set(
        "getLdc",
        {
            "image": image["image"]
            | {
                "switch": {
                    key: value
                    for key, value in image["image"]["switch"].items()
                    if key != "flip_type"
                }
            }
        },
    )
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get("switch.living_room_camera_image_flip") is None
    assert hass.states.get("switch.living_room_camera_lens_distortion_correction")


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_flip_of_hub_camera(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a camera paired with a hub always flips its image by its rotation.

    The camera also answers the image settings read with the flip.
    """
    child = fake_device.children[HUB_CAMERA_ID]
    child.set("getLdc", {"image": {"switch": {"ldc": "off", "flip_type": "off"}}})
    await setup_integration(hass, mock_config_entry)

    await _switch(hass, SERVICE_TURN_ON, "switch.garden_camera_image_flip")

    assert child.writes() == [
        FakeCall("setRotationStatus", {"image": {"switch": {"flip_type": "center"}}})
    ]


@pytest.mark.parametrize("action", ["", "idle", 0])
async def test_patrol_stopped(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    action: str | int,
) -> None:
    """Test the patrol actions that mean no patrol runs."""
    fake_device.set("getPatrolAction", {"patrol": {"patrol": {"action": "preset"}}})
    await advance(hass, freezer)
    assert hass.states.get("switch.living_room_camera_preset_patrol").state == (
        STATE_ON
    )

    fake_device.set("getPatrolAction", {"patrol": {"patrol": {"action": action}}})
    await advance(hass, freezer)
    assert hass.states.get("switch.living_room_camera_preset_patrol").state == (
        STATE_OFF
    )


async def test_unavailable_while_device_does_not_answer(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test that the switches follow a device that stops answering, then answers."""
    # A single failed refresh keeps the readings: the next one in a row makes
    # the entities unavailable.
    camera_wire.fail(*[ClientConnectionError()] * (2 * ATTEMPTS))
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert {
        hass.states.get(entity_id).state
        for entity_id in hass.states.async_entity_ids(SWITCH_DOMAIN)
    } == {STATE_UNAVAILABLE}

    await advance(hass, freezer)
    assert hass.states.get(PRIVACY_MODE).state == STATE_OFF
    assert hass.states.get(ALARM_ON_MOTION).state == STATE_ON


async def test_unavailable_while_setting_is_not_reported(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a switch whose read stops answering is the only one affected.

    The switch keeps the last setting read until the read is given up.
    """
    fake_device.set("getReboot", NO_SUCH_METHOD)
    await advance(hass, freezer)
    assert hass.states.get(AUTOMATIC_REBOOT).state == STATE_OFF

    await give_up(
        hass, freezer, init_integration.runtime_data.device, catalog.REBOOT_SCHEDULE
    )
    assert hass.states.get(AUTOMATIC_REBOOT).state == STATE_UNAVAILABLE
    assert hass.states.get(PRIVACY_MODE).state == STATE_OFF


async def test_write_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the translated error of a write the device refuses."""
    fake_device.set("setAlertEventType", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, ALARM_ON_PEOPLE)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": "setAlertEventType"}
    assert hass.states.get(ALARM_ON_PEOPLE).state == STATE_OFF


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_write_to_offline_hub_camera(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a camera the hub reports offline is written nothing."""
    listing = fake_device.responses["getChildDeviceList"]
    assert isinstance(listing, dict)
    fake_device.set(
        "getChildDeviceList",
        listing
        | {
            "child_device_list": [
                entry | {"online": entry["device_id"] != HUB_CAMERA_ID}
                for entry in listing["child_device_list"]
            ]
        },
    )
    await advance(hass, freezer)
    assert hass.states.get(CHILD_MOTION).state == STATE_UNAVAILABLE
    entity = hass.data[DATA_INSTANCES][SWITCH_DOMAIN].get_entity(CHILD_MOTION)
    assert isinstance(entity, TapoKasaSwitch)

    with pytest.raises(HomeAssistantError) as raised:
        await entity.async_turn_off()

    assert raised.value.translation_key == "child_offline"
    assert not fake_device.children[HUB_CAMERA_ID].requests("setDetectionConfig")


def test_per_lens() -> None:
    """Test that the switches written per lens are read per lens.

    A camera paired with a hub, which has a single lens, is written its
    motion detection with its sensitivity instead.
    """
    assert {
        description.key
        for description in SWITCHES
        if description.query in catalog.LENS_QUERIES
        and not description.per_lens
        and description.params_fn is None
    } == set()
    assert all(
        description.query in catalog.LENS_QUERIES
        for description in SWITCHES
        if description.per_lens
    )


def test_hub_child_led_as_chime() -> None:
    """Test that a light switch paired with a hub has the LED switch of a chime.

    Both store whether their LED is off as a number, written through the
    same method first: besides the read and the kinds of device, only the
    request of every other setting of a light switch, sent once the switch
    refused the first, and the default of its registry entry tell them
    apart.
    """
    chime, child = (
        next(
            description
            for description in SWITCHES
            if description.key == "led" and description.query == query
        )
        for query in (catalog.SMART_INFO, catalog.CHILD_ENTRY)
    )
    assert child.kinds == SWITCH_KINDS
    assert not child.entity_registry_enabled_default
    assert child.fallback_fn is not None
    assert [
        (request.method, request.params)
        for request in map(child.fallback_fn, (True, False))
    ] == [
        (catalog.SET_DEVICE_INFO, {"led_off": 0}),
        (catalog.SET_DEVICE_INFO, {"led_off": 1}),
    ]
    assert chime.fallback_fn is None
    assert (
        replace(
            child,
            query=chime.query,
            kinds=chime.kinds,
            entity_registry_enabled_default=True,
            fallback_fn=None,
        )
        == chime
    )


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize(
    ("child_id", "entity_id", "service", "write"),
    [
        pytest.param(
            PORCH_ID,
            PORCH,
            SERVICE_TURN_OFF,
            FakeCall("set_device_info", {"device_on": False}),
            id="switch_off",
        ),
        pytest.param(
            STAIRS_ID,
            STAIRS,
            SERVICE_TURN_ON,
            FakeCall("set_device_info", {"device_on": True}),
            id="switch_on",
        ),
        pytest.param(
            PORCH_ID,
            PORCH_LED,
            SERVICE_TURN_ON,
            FakeCall("set_led_off", {"led_off": 0}),
            id="led_on",
        ),
        pytest.param(
            STAIRS_ID,
            STAIRS_LED,
            SERVICE_TURN_OFF,
            FakeCall("set_led_off", {"led_off": 1}),
            id="led_off",
        ),
        pytest.param(
            VALVE_ID,
            CHILD_LOCK,
            SERVICE_TURN_ON,
            FakeCall("set_device_info", {"child_protection": True}),
            id="child_lock",
        ),
    ],
)
async def test_hub_child_write(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str,
    entity_id: str,
    service: str,
    write: FakeCall,
) -> None:
    """Test a write to a device paired with a hub, then the hub read again.

    The device takes the write relayed by its hub, and the switch shows the
    entry the hub lists it with afterwards.
    """
    before, after = (
        (STATE_OFF, STATE_ON) if service == SERVICE_TURN_ON else (STATE_ON, STATE_OFF)
    )
    assert hass.states.get(entity_id).state == before
    lists = len(fake_device.requests("get_child_device_list"))

    await _switch(hass, service, entity_id)

    assert fake_device.children[child_id].writes() == [write]
    assert len(fake_device.requests("get_child_device_list")) > lists
    assert hass.states.get(entity_id).state == after


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize(
    ("child_id", "entity_id", "write"),
    [
        pytest.param(
            STAIRS_ID,
            STAIRS,
            FakeCall("set_device_info", {"device_on": True}),
            id="switch",
        ),
        pytest.param(
            PORCH_ID,
            PORCH_LED,
            FakeCall("set_led_off", {"led_off": 0}),
            id="led",
        ),
    ],
)
async def test_hub_child_write_applied_despite_failure(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str,
    entity_id: str,
    write: FakeCall,
) -> None:
    """Test a write a device paired with a hub applies, yet reports as failed.

    The hub, read at once, lists the device with the values written: no
    error is raised, the write is not sent again and the hub is not read a
    second time.
    """
    caplog.set_level(logging.DEBUG, logger=ENTITY_LOGGER)
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]
    child = fake_device.children[child_id]
    child.applies_on_error.add(write.method)
    child.set(write.method, -1001)
    lists = len(fake_device.requests("get_child_device_list"))
    await hub.async_refresh()
    pages = len(fake_device.requests("get_child_device_list")) - lists
    assert hass.states.get(entity_id).state == STATE_OFF

    await _switch(hass, SERVICE_TURN_ON, entity_id)

    assert child.writes() == [write]
    assert len(fake_device.requests("get_child_device_list")) == lists + 2 * pages
    assert hass.states.get(entity_id).state == STATE_ON
    assert any(
        f" took the values of {write.method} despite the failure: "
        in record.getMessage()
        for record in caplog.records
        if record.name == ENTITY_LOGGER and record.levelno == logging.DEBUG
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize(
    ("enabled", "state", "outcome"),
    [
        pytest.param("off", STATE_OFF, nullcontext(), id="applied"),
        pytest.param(
            "on", STATE_ON, pytest.raises(HomeAssistantError), id="not_applied"
        ),
    ],
)
async def test_hub_camera_write_applied_despite_failure(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    enabled: str,
    state: str,
    outcome: AbstractContextManager[Any],
) -> None:
    """Test a write a camera paired with a hub reports as failed.

    The camera is read again at once, and the write is not sent again: a
    LED read off, as written, proves that the camera applied the write and
    nothing is raised, while a LED still read on raises the failure.
    """
    camera = fake_device.children[HUB_CAMERA_ID]
    reads = len(camera.requests("getLedStatus"))

    def failed(_params: Any) -> int:
        """Answer the write with a failure, the LED read as the test sets it."""
        camera.set("getLedStatus", {"led": {"config": {"enabled": enabled}}})
        return CODE_COMMON_FAILED

    camera.set("setLedStatus", failed)
    assert hass.states.get(CHILD_LED).state == STATE_ON

    with outcome:
        await _switch(hass, SERVICE_TURN_OFF, CHILD_LED)

    assert camera.writes() == [
        FakeCall("setLedStatus", {"led": {"config": {"enabled": "off"}}})
    ]
    assert len(camera.requests("getLedStatus")) == reads + 1
    assert hass.states.get(CHILD_LED).state == state


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_child_lock_applied_despite_failure(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a valve that applies its child lock, yet reports a failure.

    The hub lists the valve locked: nothing is raised, the request of the
    valve itself is not sent, and the usual request is kept for the next
    write.
    """
    valve = fake_device.children[VALVE_ID]
    valve.applies_on_error.add("set_device_info")
    valve.set("set_device_info", -1301)

    await _switch(hass, SERVICE_TURN_ON, CHILD_LOCK)
    assert hass.states.get(CHILD_LOCK).state == STATE_ON
    valve.set("set_device_info", 0)
    await _switch(hass, SERVICE_TURN_OFF, CHILD_LOCK)

    assert valve.writes() == [
        FakeCall("set_device_info", {"child_protection": True}),
        FakeCall("set_device_info", {"child_protection": False}),
    ]
    assert hass.states.get(CHILD_LOCK).state == STATE_OFF


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize("code", [SMART_NO_SUCH_METHOD, -1001, -1008])
async def test_child_lock_fallback(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    code: int,
) -> None:
    """Test a valve that refuses its child lock through its usual request.

    The request of its own is sent at once instead, and from then on.
    """
    valve = fake_device.children[VALVE_ID]
    valve.set("set_device_info", code)

    await _switch(hass, SERVICE_TURN_ON, CHILD_LOCK)
    assert hass.states.get(CHILD_LOCK).state == STATE_ON
    await _switch(hass, SERVICE_TURN_OFF, CHILD_LOCK)

    assert valve.requests("set_device_info") == [
        FakeCall("set_device_info", {"child_protection": True})
    ]
    assert valve.requests("set_child_protection") == [
        FakeCall("set_child_protection", {"enable": True}),
        FakeCall("set_child_protection", {"enable": False}),
    ]
    assert hass.states.get(CHILD_LOCK).state == STATE_OFF


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize(
    ("applies", "state", "outcome"),
    [
        pytest.param(True, STATE_ON, nullcontext(), id="applied"),
        pytest.param(
            False, STATE_OFF, pytest.raises(HomeAssistantError), id="not_applied"
        ),
    ],
)
async def test_child_lock_fallback_reported_failed(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    applies: bool,
    state: str,
    outcome: AbstractContextManager[Any],
) -> None:
    """Test a valve that reports the request of its own child lock as failed.

    The hub lists the valve again at once, and the request is not sent
    again: a valve listed locked, under the name the usual request writes,
    proves that it applied the request and nothing is raised, while a valve
    still listed unlocked raises the failure.
    """
    valve = fake_device.children[VALVE_ID]
    valve.set("set_device_info", SMART_NO_SUCH_METHOD)
    valve.set("set_child_protection", -1301)
    if applies:
        valve.applies_on_error.add("set_child_protection")

    with outcome:
        await _switch(hass, SERVICE_TURN_ON, CHILD_LOCK)

    assert valve.requests("set_child_protection") == [
        FakeCall("set_child_protection", {"enable": True})
    ]
    assert hass.states.get(CHILD_LOCK).state == state


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_child_lock_kept_request(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a valve taking its usual request keeps being sent it."""
    valve = fake_device.children[VALVE_ID]

    await _switch(hass, SERVICE_TURN_ON, CHILD_LOCK)
    await _switch(hass, SERVICE_TURN_OFF, CHILD_LOCK)

    assert valve.writes() == [
        FakeCall("set_device_info", {"child_protection": True}),
        FakeCall("set_device_info", {"child_protection": False}),
    ]
    assert hass.states.get(CHILD_LOCK).state == STATE_OFF


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_child_lock_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a valve that refuses both requests: the refusal is reported."""
    valve = fake_device.children[VALVE_ID]
    valve.set("set_device_info", SMART_NO_SUCH_METHOD)
    valve.set("set_child_protection", SMART_NO_SUCH_METHOD)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CHILD_LOCK)

    assert raised.value.translation_key == "unsupported_setting"
    assert hass.states.get(CHILD_LOCK).state == STATE_OFF


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_child_lock_failure_is_no_refusal(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a failure other than a refusal is reported, the fallback unsent.

    The usual request is sent again at the next write.
    """
    valve = fake_device.children[VALVE_ID]
    valve.set("set_device_info", -1301)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CHILD_LOCK)
    assert raised.value.translation_key == "child_failure"
    assert not valve.requests("set_child_protection")

    valve.set("set_device_info", 0)
    await _switch(hass, SERVICE_TURN_ON, CHILD_LOCK)
    assert valve.requests("set_device_info")[-1] == FakeCall(
        "set_device_info", {"child_protection": True}
    )
    assert hass.states.get(CHILD_LOCK).state == STATE_ON


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize("code", [SMART_NO_SUCH_METHOD, -1001, -1008])
@pytest.mark.parametrize(
    ("child_id", "entity_id", "first", "second"),
    [
        pytest.param(PORCH_ID, PORCH_LED, 0, 1, id="one_gang"),
        pytest.param(STAIRS_ID, STAIRS_LED, 1, 0, id="two_gang"),
    ],
)
async def test_hub_child_led_fallback(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    code: int,
    child_id: str,
    entity_id: str,
    first: int,
    second: int,
) -> None:
    """Test a light switch that refuses its LED through the request of a chime.

    The request of every other setting of the switch is sent at once
    instead, and from then on, and the LED switch shows the entry the hub
    lists the switch with afterwards.
    """
    light = fake_device.children[child_id]
    light.set("set_led_off", code)
    # Flag of a LED switched off -> the state shown and the action setting it.
    shown = {0: STATE_ON, 1: STATE_OFF}
    actions = {0: SERVICE_TURN_ON, 1: SERVICE_TURN_OFF}
    assert hass.states.get(entity_id).state == shown[second]

    await _switch(hass, actions[first], entity_id)
    assert hass.states.get(entity_id).state == shown[first]
    await _switch(hass, actions[second], entity_id)

    assert light.writes() == [
        FakeCall("set_led_off", {"led_off": first}),
        FakeCall("set_device_info", {"led_off": first}),
        FakeCall("set_device_info", {"led_off": second}),
    ]
    assert hass.states.get(entity_id).state == shown[second]


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_child_led_kept_request(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a light switch taking the request of a chime keeps being sent it."""
    light = fake_device.children[STAIRS_ID]

    await _switch(hass, SERVICE_TURN_OFF, STAIRS_LED)
    await _switch(hass, SERVICE_TURN_ON, STAIRS_LED)

    assert light.writes() == [
        FakeCall("set_led_off", {"led_off": 1}),
        FakeCall("set_led_off", {"led_off": 0}),
    ]
    assert hass.states.get(STAIRS_LED).state == STATE_ON


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize(
    ("code", "key", "placeholders"),
    [
        pytest.param(SMART_NO_SUCH_METHOD, "unsupported_setting", {}, id="unknown"),
        pytest.param(
            -1008, "invalid_params", {"method": "set_device_info"}, id="invalid"
        ),
    ],
)
async def test_hub_child_led_refused(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    code: int,
    key: str,
    placeholders: dict[str, str],
) -> None:
    """Test a light switch that refuses both requests of its LED: the refusal is reported."""
    light = fake_device.children[STAIRS_ID]
    light.set("set_led_off", code)
    light.set("set_device_info", code)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_OFF, STAIRS_LED)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == key
    assert raised.value.translation_placeholders == placeholders
    assert light.writes() == [
        FakeCall("set_led_off", {"led_off": 1}),
        FakeCall("set_device_info", {"led_off": 1}),
    ]
    assert hass.states.get(STAIRS_LED).state == STATE_ON


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_child_led_failure_is_no_refusal(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a failure of the LED other than a refusal is reported, the fallback unsent."""
    light = fake_device.children[STAIRS_ID]
    light.set("set_led_off", -1301)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_OFF, STAIRS_LED)

    assert raised.value.translation_key == "child_failure"
    assert raised.value.translation_placeholders == {"method": "set_led_off"}
    assert light.writes() == [FakeCall("set_led_off", {"led_off": 1})]
    assert hass.states.get(STAIRS_LED).state == STATE_ON


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_auto_update(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the automatic update of a hub is written within its whole settings.

    The settings are read again just before the write, so that a member the
    hub changed since the latest refresh is not set back.
    """
    assert hass.states.get(HUB_AUTO_UPDATE).state == STATE_ON
    fake_device.set(
        "get_auto_update_info", {"enable": True, "random_range": 120, "time": 240}
    )

    await _switch(hass, SERVICE_TURN_OFF, HUB_AUTO_UPDATE)

    assert fake_device.requests("set_auto_update_info") == [
        FakeCall(
            "set_auto_update_info", {"enable": False, "random_range": 120, "time": 240}
        )
    ]
    assert hass.states.get(HUB_AUTO_UPDATE).state == STATE_OFF


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_auto_update_read_fails(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that nothing is written when the settings cannot be read first."""
    fake_device.set("get_auto_update_info", -1008)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_OFF, HUB_AUTO_UPDATE)

    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": "get_auto_update_info"}
    assert not fake_device.requests("set_auto_update_info")


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_auto_update(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the automatic update of a chime that negotiates the firmware component."""
    fake_device.set(
        "component_nego", {"component_list": [{"id": "firmware", "ver_code": 2}]}
    )
    fake_device.set(
        "get_auto_update_info", {"enable": False, "random_range": 120, "time": 180}
    )
    fake_device.set("set_auto_update_info", 0)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get("switch.hallway_chime_automatic_updates").state == (
        STATE_OFF
    )

    await _switch(hass, SERVICE_TURN_ON, "switch.hallway_chime_automatic_updates")

    assert fake_device.requests("set_auto_update_info") == [
        FakeCall(
            "set_auto_update_info", {"enable": True, "random_range": 120, "time": 180}
        )
    ]
    assert hass.states.get("switch.hallway_chime_automatic_updates").state == (STATE_ON)


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every switch follows the device, and goes unavailable with it."""
    await assert_state_follows_device(
        hass, freezer, init_integration, fake_device, Platform.SWITCH, (TapoKasaSwitch,)
    )


def _toggle(state: State) -> tuple[str, dict[str, Any]]:
    """Return the action that turns a switch the other way."""
    return SERVICE_TURN_OFF if state.state == STATE_ON else SERVICE_TURN_ON, {}


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_writes(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the writes of every switch turned the other way, refused then accepted."""
    await assert_writes(
        hass, init_integration, fake_device, Platform.SWITCH, _toggle, snapshot
    )


def test_doorbell_ring_read_where_written() -> None:
    """Test that whether a chime rings for a doorbell is read where it is written."""
    description = next(
        description for description in SWITCHES if description.key == "doorbell_ring"
    )

    assert (description.query, description.method, description.write_path) == (
        catalog.CHIME_ALARMS,
        catalog.SET_CHIME_ALARM_CONFIG,
        catalog.ALARM_SETTING_RING,
    )
    assert description.path == (MEMBER, *catalog.ALARM_SETTING_RING)
