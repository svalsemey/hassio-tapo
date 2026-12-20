"""Tests of the select platform of the Tapo / Kasa integration."""

from collections.abc import Generator
from typing import Any, Final
from unittest.mock import patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import select
from custom_components.tapo_kasa.client import JsonObject, catalog
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    mock_restore_cache,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.select import (
    ATTR_OPTION,
    ATTR_OPTIONS,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    REFUSED,
    advance,
    setup_integration,
)
from .fake_device import FakeCall, FakeDevice
from .wire_passthrough import PassthroughWire

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Time zones known to the tests, a few of them instead of the whole database,
# which changes with the system.
TIME_ZONES: Final = (
    "America/New_York",
    "Asia/Kathmandu",
    "Australia/Sydney",
    "Europe/Dublin",
    "Europe/London",
    "Europe/Paris",
)

# Selects of the mains powered camera.
DAY_NIGHT: Final = "select.living_room_camera_day_night_mode"
PRESET: Final = "select.living_room_camera_preset"
PATROL: Final = "select.living_room_camera_patrol"
ALARM_MODE: Final = "select.living_room_camera_alarm_mode"
ALARM_SOUND: Final = "select.living_room_camera_alarm_sound"
NIGHT_VISION: Final = "select.living_room_camera_night_vision"
WHITE_LAMP: Final = "select.living_room_camera_spotlight_duration"
PERSON: Final = "select.living_room_camera_person_detection_sensitivity"
REBOOT_TIME: Final = "select.living_room_camera_automatic_reboot_time"
TIME_ZONE: Final = "select.living_room_camera_time_zone"

# Selects of the dual-lens camera.
LENS_LINKAGE: Final = "select.driveway_camera_lens_linkage"

# Selects of the doorbell.
QUICK_RESPONSE: Final = "select.front_door_quick_response"

# Selects of the chime: the ringtone of each paired doorbell, in pairing
# order, and the tone of the ring it plays on demand.
FIRST_RINGTONE: Final = "select.hallway_chime_doorbell_1_ringtone"
SECOND_RINGTONE: Final = "select.hallway_chime_doorbell_2_ringtone"
THIRD_RINGTONE: Final = "select.hallway_chime_doorbell_3_ringtone"
RING_TONE: Final = "select.hallway_chime_ring_tone"

# Doorbells paired with the chime, and one paired later.
SECOND_DOORBELL: Final = "02-00-00-00-D2-30"
THIRD_DOORBELL: Final = "02-00-00-00-D2-40"

# Alarm section of current cameras, as the mains powered camera reports it.
ALERT_SECTION: Final = {
    "enabled": "off",
    "alarm_mode": ["sound", "light"],
    "sound_alarm_enabled": "on",
    "light_alarm_enabled": "on",
    "alarm_type": "0",
    "light_type": "1",
    "alarm_volume": "high",
    "alarm_duration": "0",
}

# Alarm section of older firmware, as the legacy camera reports it.
LEGACY_SECTION: Final = {
    "enabled": "off",
    "alarm_type": "0",
    "light_type": "1",
    "alarm_mode": ["sound", "light"],
}


# Function that reads the time zones known here, kept before the tests
# replace it.
ZONE_NAMES: Final = select._time_zone_names


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the select platform."""
    return [Platform.SELECT]


@pytest.fixture(autouse=True)
def time_zones() -> Generator[None]:
    """Offer a fixed set of time zones."""
    with patch.object(select, "_time_zone_names", return_value=TIME_ZONES):
        yield


def _answer_after_write(
    device: FakeDevice, write: str, read: str, answer: JsonObject
) -> None:
    """Make a device answer a read with an object once it received a write."""

    def store(_params: Any) -> int:
        """Accept the write and change what the read answers."""
        device.set(read, answer)
        return 0

    device.set(write, store)


async def _select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    """Pick an option of a select."""
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
        blocking=True,
    )


def _options(hass: HomeAssistant, entity_id: str) -> list[str]:
    """Return the options a select offers."""
    options: list[str] = hass.states.get(entity_id).attributes[ATTR_OPTIONS]
    return options


@pytest.mark.parametrize(
    "fixture_name",
    [
        "camera_c225",
        "camera_c100",
        "doorbell_d225",
        HUB_FIXTURE,
        "chime_d100c",
        "camera_c246d",
    ],
)
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the selects of every kind of device."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_no_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a chime without paired doorbell has no select."""
    fake_device.set("get_pair_list", {"mac_list": []})
    await setup_integration(hass, mock_config_entry)
    assert er.async_entries_for_config_entry(entity_registry, ENTRY_ID) == []


@pytest.mark.parametrize(
    ("fixture_name", "child_id", "entity_id", "option", "write", "read", "state"),
    [
        pytest.param(
            "camera_c225",
            None,
            DAY_NIGHT,
            "night",
            FakeCall(
                "setDayNightModeConfig", {"image": {"common": {"inf_type": "on"}}}
            ),
            FakeCall(
                "getLightFrequencyInfo", {"image": {"common": {"inf_type": "on"}}}
            ),
            "night",
            id="day_night_mode",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "select.driveway_camera_day_night_mode",
            "day",
            FakeCall(
                "setDayNightModeConfig",
                {"image": {"chn_id": [1], "common_chn": {"1": {"inf_type": "off"}}}},
            ),
            FakeCall(
                "getLightFrequencyInfo",
                {"image": {"common_chn": {"1": {"inf_type": "off"}}}},
            ),
            "day",
            id="day_night_mode_first_lens",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "select.driveway_camera_light_frequency",
            "60_hz",
            FakeCall(
                "setLightFrequencyInfo",
                {"image": {"common": {"light_freq_mode": "60"}}},
            ),
            FakeCall(
                "getLightFrequencyInfo",
                {"image": {"common_chn": {"1": {"light_freq_mode": "60"}}}},
            ),
            "60_hz",
            id="light_frequency_both_lenses",
        ),
        pytest.param(
            "camera_c225",
            None,
            NIGHT_VISION,
            "smart",
            FakeCall(
                "setNightVisionModeConfig",
                {"image": {"switch": {"night_vision_mode": "md_night_vision"}}},
            ),
            FakeCall(
                "getNightVisionModeConfig",
                {"image": {"switch": {"night_vision_mode": "md_night_vision"}}},
            ),
            "smart",
            id="night_vision_mode",
        ),
        pytest.param(
            "camera_c225",
            None,
            "select.living_room_camera_motion_detection_sensitivity",
            "high",
            FakeCall(
                "setDetectionConfig",
                {
                    "motion_detection": {
                        "motion_det": {
                            "sensitivity": "high",
                            "digital_sensitivity": "80",
                        }
                    }
                },
            ),
            FakeCall(
                "getDetectionConfig",
                {"motion_detection": {"motion_det": {"sensitivity": "high"}}},
            ),
            "high",
            id="motion_sensitivity",
        ),
        pytest.param(
            "camera_c225",
            None,
            PERSON,
            "low",
            FakeCall(
                "setPersonDetectionConfig",
                {"people_detection": {"detection": {"sensitivity": "20"}}},
            ),
            FakeCall(
                "getPersonDetectionConfig",
                {"people_detection": {"detection": {"sensitivity": "20"}}},
            ),
            "low",
            id="person_sensitivity",
        ),
        pytest.param(
            "camera_c246d",
            None,
            "select.driveway_camera_person_detection_sensitivity",
            "high",
            FakeCall(
                "setPersonDetectionConfig",
                {
                    "people_detection": {
                        "chn_id": [1],
                        "detection_chn": {"1": {"sensitivity": "80"}},
                    }
                },
            ),
            FakeCall(
                "getPersonDetectionConfig",
                {"people_detection": {"detection_chn": {"1": {"sensitivity": "80"}}}},
            ),
            "high",
            id="person_sensitivity_first_lens",
        ),
        pytest.param(
            "camera_c225",
            None,
            "select.living_room_camera_baby_cry_detection_sensitivity",
            "low",
            FakeCall(
                "setBCDConfig", {"sound_detection": {"bcd": {"sensitivity": "low"}}}
            ),
            FakeCall(
                "getBCDConfig", {"sound_detection": {"bcd": {"sensitivity": "low"}}}
            ),
            "low",
            id="baby_cry_sensitivity",
        ),
        *(
            pytest.param(
                "camera_c225",
                None,
                f"select.living_room_camera_{name}_detection_sensitivity",
                "high",
                FakeCall(write, {module: {section: {"sensitivity": value}}}),
                FakeCall(read, {module: {section: {"sensitivity": value}}}),
                "high",
                id=f"{name}_sensitivity",
            )
            for name, module, section, value, write, read in (
                (
                    "vehicle",
                    "vehicle_detection",
                    "detection",
                    "80",
                    "setVehicleDetectionConfig",
                    "getVehicleDetectionConfig",
                ),
                (
                    "pet",
                    "pet_detection",
                    "detection",
                    "80",
                    "setPetDetectionConfig",
                    "getPetDetectionConfig",
                ),
                (
                    "dog_bark",
                    "bark_detection",
                    "detection",
                    "80",
                    "setBarkDetectionConfig",
                    "getBarkDetectionConfig",
                ),
                (
                    "cat_meow",
                    "meow_detection",
                    "detection",
                    "80",
                    "setMeowDetectionConfig",
                    "getMeowDetectionConfig",
                ),
                (
                    "glass_break",
                    "glass_detection",
                    "detection",
                    "80",
                    "setGlassDetectionConfig",
                    "getGlassDetectionConfig",
                ),
                (
                    "tamper",
                    "tamper_detection",
                    "tamper_det",
                    "high",
                    "setTamperDetectionConfig",
                    "getTamperDetectionConfig",
                ),
            )
        ),
        *(
            pytest.param(
                "camera_c246d",
                None,
                f"select.driveway_camera_{name}",
                option,
                FakeCall(
                    write,
                    {module: {"chn_id": [1], f"{section}_chn": {"1": values}}},
                ),
                FakeCall(read, {module: {f"{section}_chn": {"1": values}}}),
                option,
                id=f"{name}_first_lens",
            )
            for name, option, module, section, values, write, read in (
                (
                    "motion_detection_sensitivity",
                    "low",
                    "motion_detection",
                    "motion_det",
                    {"sensitivity": "low", "digital_sensitivity": "20"},
                    "setDetectionConfig",
                    "getDetectionConfig",
                ),
                (
                    "tamper_detection_sensitivity",
                    "high",
                    "tamper_detection",
                    "tamper_det",
                    {"sensitivity": "high"},
                    "setTamperDetectionConfig",
                    "getTamperDetectionConfig",
                ),
                (
                    "night_vision",
                    "full_color",
                    "image",
                    "switch",
                    {"night_vision_mode": "wtl_night_vision"},
                    "setNightVisionModeConfig",
                    "getNightVisionModeConfig",
                ),
                (
                    "spotlight_duration",
                    "30_minutes",
                    "image",
                    "switch",
                    {"wtl_force_time": "1800"},
                    "setWhitelampConfig",
                    "getWhitelampConfig",
                ),
            )
        ),
        pytest.param(
            "camera_c225",
            None,
            REBOOT_TIME,
            "04:30",
            FakeCall(
                "setReboot",
                {
                    "timing_reboot": {
                        "reboot": {
                            "enabled": "off",
                            "day": "7",
                            "time": "04:30:00",
                            "random_range": "30",
                        }
                    }
                },
            ),
            FakeCall("getReboot", {"timing_reboot": {"reboot": {"time": "04:30:00"}}}),
            "04:30",
            id="reboot_time",
        ),
        pytest.param(
            "camera_c225",
            None,
            WHITE_LAMP,
            "10_minutes",
            FakeCall(
                "setWhitelampConfig", {"image": {"switch": {"wtl_force_time": "600"}}}
            ),
            FakeCall(
                "getWhitelampConfig", {"image": {"switch": {"wtl_force_time": "600"}}}
            ),
            "10_minutes",
            id="spotlight_duration",
        ),
        pytest.param(
            HUB_FIXTURE,
            None,
            "select.hallway_hub_siren_sound",
            "Alarm 3",
            FakeCall("setSirenConfig", {"siren": {"siren_type": "Alarm 3"}}),
            FakeCall("getSirenConfig", {"siren_type": "Alarm 3"}),
            "Alarm 3",
            id="hub_siren_sound",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            "select.garden_camera_alarm_mode",
            "sound",
            FakeCall(
                "setAlarmConfig",
                {"msg_alarm": {"enabled": "on", "alarm_mode": ["siren"]}},
            ),
            FakeCall(
                "getAlarmConfig",
                {"enabled": "on", "alarm_mode": ["siren"], "siren_type": "Alarm 1"},
            ),
            "sound",
            id="flat_alarm_mode",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            "select.garden_camera_alarm_sound",
            "Alarm 2",
            FakeCall("setAlarmConfig", {"msg_alarm": {"siren_type": "Alarm 2"}}),
            FakeCall(
                "getAlarmConfig",
                {"enabled": "off", "alarm_mode": ["siren"], "siren_type": "Alarm 2"},
            ),
            "Alarm 2",
            id="flat_alarm_sound",
        ),
        pytest.param(
            "camera_c225",
            None,
            ALARM_MODE,
            "light",
            FakeCall(
                "setAlertConfig",
                {
                    "msg_alarm": {
                        "chn1_msg_alarm_info": ALERT_SECTION
                        | {
                            "enabled": "on",
                            "alarm_mode": ["light"],
                            "sound_alarm_enabled": "off",
                            "light_alarm_enabled": "on",
                        }
                    }
                },
            ),
            FakeCall(
                "getAlertConfig",
                {
                    "msg_alarm": {
                        "chn1_msg_alarm_info": ALERT_SECTION
                        | {"enabled": "on", "alarm_mode": ["light"]}
                    }
                },
            ),
            "light",
            id="section_alarm_mode",
        ),
        pytest.param(
            "camera_c225",
            None,
            ALARM_SOUND,
            "Custom warning",
            FakeCall(
                "setAlertConfig",
                {
                    "msg_alarm": {
                        "chn1_msg_alarm_info": ALERT_SECTION | {"alarm_type": "8195"}
                    }
                },
            ),
            FakeCall(
                "getAlertConfig",
                {
                    "msg_alarm": {
                        "chn1_msg_alarm_info": ALERT_SECTION | {"alarm_type": "8195"},
                        "usr_def_audio": [
                            {"usr_def_audio_1": {"id": 8195, "name": "Custom warning"}}
                        ],
                    }
                },
            ),
            "Custom warning",
            id="section_alarm_user_sound",
        ),
        pytest.param(
            "camera_c225",
            None,
            ALARM_SOUND,
            "Red Alert",
            FakeCall(
                "setAlertConfig",
                {
                    "msg_alarm": {
                        "chn1_msg_alarm_info": ALERT_SECTION | {"alarm_type": "4"}
                    }
                },
            ),
            FakeCall(
                "getAlertConfig",
                {
                    "msg_alarm": {
                        "chn1_msg_alarm_info": ALERT_SECTION | {"alarm_type": "4"}
                    }
                },
            ),
            "Red Alert",
            id="section_alarm_listed_sound",
        ),
        pytest.param(
            "camera_c100",
            None,
            "select.workshop_camera_alarm_mode",
            "sound",
            FakeCall(
                "set",
                {
                    "msg_alarm": {
                        "chn1_msg_alarm_info": LEGACY_SECTION
                        | {"enabled": "on", "alarm_mode": ["sound"]}
                    }
                },
            ),
            FakeCall(
                "getLastAlarmInfo",
                {
                    "msg_alarm": {
                        "chn1_msg_alarm_info": LEGACY_SECTION
                        | {"enabled": "on", "alarm_mode": ["sound"]}
                    }
                },
            ),
            "sound",
            id="legacy_alarm_mode",
        ),
        pytest.param(
            "camera_c100",
            None,
            "select.workshop_camera_alarm_sound",
            "tone",
            FakeCall(
                "set",
                {
                    "msg_alarm": {
                        "chn1_msg_alarm_info": LEGACY_SECTION | {"alarm_type": "1"}
                    }
                },
            ),
            FakeCall(
                "getLastAlarmInfo",
                {
                    "msg_alarm": {
                        "chn1_msg_alarm_info": LEGACY_SECTION | {"alarm_type": "1"}
                    }
                },
            ),
            "tone",
            id="legacy_alarm_sound",
        ),
        pytest.param(
            "camera_c246d",
            None,
            LENS_LINKAGE,
            "fixed_view",
            FakeCall(
                "setDualCamLinkage",
                {
                    "dual_cam_linkage": {
                        "linkage_state": {"enabled": "on", "linkage_type": 1}
                    }
                },
            ),
            FakeCall(
                "getDualCamLinkage",
                {
                    "dual_cam_linkage": {
                        "linkage_state": {"enabled": "on", "linkage_type": "1"}
                    }
                },
            ),
            "fixed_view",
            id="lens_linkage",
        ),
        pytest.param(
            "camera_c246d",
            None,
            LENS_LINKAGE,
            "off",
            FakeCall(
                "setDualCamLinkage",
                {"dual_cam_linkage": {"linkage_state": {"enabled": "off"}}},
            ),
            FakeCall(
                "getDualCamLinkage",
                {
                    "dual_cam_linkage": {
                        "linkage_state": {"enabled": "off", "linkage_type": "0"}
                    }
                },
            ),
            "off",
            id="lens_linkage_off",
        ),
    ],
)
async def test_select_option(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str | None,
    entity_id: str,
    option: str,
    write: FakeCall,
    read: FakeCall,
    state: str,
) -> None:
    """Test the request a select sends and the option it reads back afterwards."""
    device = fake_device.children[child_id] if child_id else fake_device
    _answer_after_write(device, write.method, read.method, read.params)
    assert hass.states.get(entity_id).state != state

    await _select(hass, entity_id, option)

    assert device.writes() == [write]
    assert hass.states.get(entity_id).state == state


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "option", "write"),
    [
        pytest.param(
            "camera_c225",
            PRESET,
            "Window",
            FakeCall("motorMoveToPreset", {"preset": {"goto_preset": {"id": "2"}}}),
            id="preset",
        ),
        pytest.param(
            "camera_c225",
            PATROL,
            "horizontal",
            FakeCall("cruiseMove", {"motor": {"cruise": {"coord": "x"}}}),
            id="patrol_horizontal",
        ),
        pytest.param(
            "camera_c225",
            PATROL,
            "vertical",
            FakeCall("cruiseMove", {"motor": {"cruise": {"coord": "y"}}}),
            id="patrol_vertical",
        ),
        pytest.param(
            "camera_c225",
            PATROL,
            "off",
            FakeCall("cruiseStop", {"motor": {"cruise_stop": {}}}),
            id="patrol_off",
        ),
        pytest.param(
            "doorbell_d225",
            QUICK_RESPONSE,
            "No thanks",
            FakeCall(
                "playQuickResp",
                {
                    "quick_response": {
                        "play_quick_resp_audio": {"id": 3, "force": "force"}
                    }
                },
            ),
            id="quick_response",
        ),
    ],
)
async def test_act(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    option: str,
    write: FakeCall,
) -> None:
    """Test that a select that acts sends its request and reads nothing afterwards."""
    reads = len(fake_device.requests("getDeviceInfo"))

    await _select(hass, entity_id, option)

    assert fake_device.writes() == [write]
    assert len(fake_device.requests("getDeviceInfo")) == reads
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


@pytest.mark.parametrize(
    "now",
    [
        "2026-01-15 12:00:00+00:00",
        "2026-04-01 12:00:00+00:00",
        "2026-07-01 12:00:00+00:00",
    ],
)
@pytest.mark.parametrize(
    ("zone", "offset"),
    [
        ("America/New_York", "UTC-05:00"),
        ("Asia/Kathmandu", "UTC+05:45"),
        ("Australia/Sydney", "UTC+10:00"),
        ("Europe/Dublin", "UTC+00:00"),
        ("Europe/London", "UTC+00:00"),
    ],
)
async def test_time_zone(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    now: str,
    zone: str,
    offset: str,
) -> None:
    """Test that a time zone is written with its offset outside daylight saving time.

    Daylight saving time is in force in July in the northern zones and in
    January in the southern one. The zone database gives Ireland a negative
    daylight saving time in winter, whose offset is the one written in every
    season, including the first of April, whose summer time lasts beyond
    the next six months.
    """
    freezer.move_to(now)
    setting = {"timezone": offset, "zone_id": zone}
    _answer_after_write(
        fake_device, "setTimezone", "getTimezone", {"system": {"basic": setting}}
    )

    await _select(hass, TIME_ZONE, zone)

    assert fake_device.writes() == [
        FakeCall("setTimezone", {"system": {"basic": setting}})
    ]
    assert hass.states.get(TIME_ZONE).state == zone


@pytest.mark.parametrize(
    ("fixture_name", "child_id", "entity_id", "method", "answer", "write"),
    [
        pytest.param(
            "camera_c225",
            None,
            ALARM_MODE,
            "getAlertConfig",
            {"msg_alarm": {"chn1_msg_alarm_info": ALERT_SECTION | {"enabled": "on"}}},
            FakeCall(
                "setAlertConfig", {"msg_alarm": {"chn1_msg_alarm_info": ALERT_SECTION}}
            ),
            id="section",
        ),
        pytest.param(
            "camera_c225",
            None,
            ALARM_MODE,
            "getAlertConfig",
            {
                "msg_alarm": {
                    "chn1_msg_alarm_info": ALERT_SECTION
                    | {"enabled": "on", "alarm_mode": []}
                }
            },
            FakeCall(
                "setAlertConfig",
                {"msg_alarm": {"chn1_msg_alarm_info": ALERT_SECTION}},
            ),
            id="section_without_function",
        ),
        pytest.param(
            "camera_c100",
            None,
            "select.workshop_camera_alarm_mode",
            "getLastAlarmInfo",
            {"msg_alarm": {"chn1_msg_alarm_info": LEGACY_SECTION | {"enabled": "on"}}},
            FakeCall("set", {"msg_alarm": {"chn1_msg_alarm_info": LEGACY_SECTION}}),
            id="legacy",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            "select.garden_camera_alarm_mode",
            "getAlarmConfig",
            {"enabled": "on", "alarm_mode": ["light"], "siren_type": "Alarm 1"},
            FakeCall("setAlarmConfig", {"msg_alarm": {"enabled": "off"}}),
            id="flat",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            "select.garden_camera_alarm_mode",
            "getAlarmConfig",
            {"enabled": "on", "alarm_mode": [], "siren_type": "Alarm 1"},
            FakeCall(
                "setAlarmConfig",
                {"msg_alarm": {"enabled": "off", "alarm_mode": ["siren", "light"]}},
            ),
            id="flat_without_function",
        ),
    ],
)
async def test_alarm_off(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str | None,
    entity_id: str,
    method: str,
    answer: JsonObject,
    write: FakeCall,
) -> None:
    """Test that switching the alarm off never names an empty set of functions."""
    device = fake_device.children[child_id] if child_id else fake_device
    device.set(method, answer)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(entity_id).state != "off"
    device.set(write.method, 0)

    await _select(hass, entity_id, "off")

    assert device.writes() == [write]


async def test_time_zone_of_device(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a zone unknown here is offered, and written with the offset read."""
    setting = {"timezone": "UTC+03:00", "zone_id": "Etc/Unknown_Zone"}
    fake_device.set("getTimezone", {"system": {"basic": setting}})
    await setup_integration(hass, mock_config_entry)
    assert _options(hass, TIME_ZONE) == [*TIME_ZONES, "Etc/Unknown_Zone"]
    fake_device.set("setTimezone", 0)

    await _select(hass, TIME_ZONE, "Etc/Unknown_Zone")

    assert fake_device.requests("setTimezone") == [
        FakeCall("setTimezone", {"system": {"basic": setting}})
    ]


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_device_does_not_answer(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera_wire: PassthroughWire
) -> None:
    """Test that the selects follow a device that stops answering, then answers."""
    camera_wire.fail(*[ClientConnectionError()] * 4)
    await advance(hass, freezer)
    assert hass.states.get(DAY_NIGHT).state == STATE_UNAVAILABLE

    await advance(hass, freezer)
    assert hass.states.get(DAY_NIGHT).state == "auto"


@pytest.mark.usefixtures("init_integration")
async def test_motor_unavailable(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fake_device: FakeDevice
) -> None:
    """Test that the motor selects follow privacy mode and the presets saved."""
    lens_mask = fake_device.responses["getLensMaskConfig"]
    fake_device.set(
        "getLensMaskConfig", {"lens_mask": {"lens_mask_info": {"enabled": "on"}}}
    )
    await advance(hass, freezer)
    assert hass.states.get(PRESET).state == STATE_UNAVAILABLE
    assert hass.states.get(PATROL).state == STATE_UNAVAILABLE

    fake_device.set("getLensMaskConfig", lens_mask)
    fake_device.set("getPresetConfig", {"preset": {"preset": {"id": [], "name": []}}})
    await advance(hass, freezer)
    assert hass.states.get(PRESET).state == STATE_UNAVAILABLE
    assert hass.states.get(PATROL).state == STATE_UNKNOWN


async def test_preset_labels(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that presets of equal names or without name can each be picked."""
    fake_device.set(
        "getPresetConfig",
        {"preset": {"preset": {"id": ["1", "2", "3"], "name": ["Gate", "Gate", ""]}}},
    )
    await setup_integration(hass, mock_config_entry)
    assert _options(hass, PRESET) == ["Gate (1)", "Gate (2)", "3"]

    await _select(hass, PRESET, "Gate (2)")

    assert fake_device.requests("motorMoveToPreset") == [
        FakeCall("motorMoveToPreset", {"preset": {"goto_preset": {"id": "2"}}})
    ]


@pytest.mark.usefixtures("init_integration")
async def test_refused_write(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test that a write the device refuses raises a translated error."""
    fake_device.set("setDayNightModeConfig", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _select(hass, DAY_NIGHT, "night")

    assert raised.value.translation_key == "method_refused"
    assert raised.value.translation_placeholders == {
        "method": "setDayNightModeConfig",
        "code": str(REFUSED),
    }
    assert hass.states.get(DAY_NIGHT).state == "auto"


@pytest.mark.parametrize(
    ("fixture_name", "entity_id"),
    [
        ("camera_c225", "select.living_room_camera_person_detection_sensitivity"),
        ("camera_c100", "select.workshop_camera_night_vision"),
        ("camera_c100", "select.workshop_camera_spotlight_duration"),
        (HUB_FIXTURE, "select.garden_camera_day_night_mode"),
        (HUB_FIXTURE, "select.garden_camera_preset"),
        (HUB_FIXTURE, "select.hallway_hub_alarm_mode"),
        ("doorbell_d225", "select.front_door_baby_cry_detection_sensitivity"),
    ],
)
async def test_absent(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    fixture_name: str,
    entity_id: str,
) -> None:
    """Test the selects a device does not get.

    The mains powered camera loses the component of person detection; the
    legacy camera lists no night vision mode and reports no lamp duration;
    a camera paired with a hub never reports its day and night switching
    and has no motor, and a hub has no alarm of its own; the doorbell has no
    baby cry detection.
    """
    if fixture_name == "camera_c225":
        components = fake_device.responses["getAppComponentList"]["app_component"]
        fake_device.set(
            "getAppComponentList",
            {
                "app_component": {
                    "app_component_list": [
                        component
                        for component in components["app_component_list"]
                        if component["name"] != "personDetection"
                    ]
                }
            },
        )
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(entity_id) is None


@pytest.mark.parametrize(
    ("components", "lamps", "created"),
    [
        (["whiteLamp"], ["infrared_lamp"], True),
        (["whiteLamp", "floodlight"], ["infrared_lamp", "white_lamp"], True),
        ([], ["infrared_lamp", "white_lamp"], True),
        ([], ["infrared_lamp"], False),
        (["floodlight"], ["infrared_lamp", "white_lamp"], False),
    ],
)
async def test_white_lamp(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    components: list[str],
    lamps: list[str],
    created: bool,
) -> None:
    """Test that the white lamp duration needs the lamp, as a component or listed.

    A floodlight camera lists its floodlight among its lamps as a white lamp,
    which is not one.
    """
    listed = fake_device.responses["getAppComponentList"]["app_component"]
    fake_device.set(
        "getAppComponentList",
        {
            "app_component": {
                "app_component_list": [
                    component
                    for component in listed["app_component_list"]
                    if component["name"] not in ("whiteLamp", "floodlight")
                ]
                + [{"name": name, "version": 1} for name in components]
            }
        },
    )
    capability = fake_device.responses["getNightVisionCapability"]
    supplement = capability["image_capability"]["supplement_lamp"]
    fake_device.set(
        "getNightVisionCapability",
        {
            "image_capability": {
                "supplement_lamp": supplement | {"supplement_lamp_type": lamps}
            }
        },
    )
    await setup_integration(hass, mock_config_entry)
    assert (hass.states.get(WHITE_LAMP) is not None) is created


@pytest.mark.parametrize(
    ("method", "answer", "entity_id", "state", "offered"),
    [
        pytest.param(
            "getNightVisionModeConfig",
            {"image": {"switch": {"night_vision_mode": "unknown_night_vision"}}},
            NIGHT_VISION,
            STATE_UNKNOWN,
            ["infrared", "full_color", "smart"],
            id="night_vision_unknown",
        ),
        pytest.param(
            "getNightVisionCapability",
            {
                "image_capability": {
                    "supplement_lamp": {
                        "night_vision_mode_range": [
                            "shed_night_vision",
                            "unknown_night_vision",
                            "inf_night_vision",
                        ]
                    }
                }
            },
            NIGHT_VISION,
            "infrared",
            ["scheduled", "infrared"],
            id="night_vision_device_order",
        ),
        pytest.param(
            "getPersonDetectionConfig",
            {"people_detection": {"detection": {"sensitivity": "150"}}},
            PERSON,
            STATE_UNKNOWN,
            ["low", "medium", "high"],
            id="sensitivity_beyond_scale",
        ),
        pytest.param(
            "getPersonDetectionConfig",
            {"people_detection": {"detection": {"sensitivity": "high"}}},
            PERSON,
            STATE_UNKNOWN,
            ["low", "medium", "high"],
            id="sensitivity_not_a_number",
        ),
        pytest.param(
            "getPersonDetectionConfig",
            {"people_detection": {"detection": {"sensitivity": "33"}}},
            PERSON,
            "low",
            ["low", "medium", "high"],
            id="sensitivity_low",
        ),
        pytest.param(
            "getPersonDetectionConfig",
            {"people_detection": {"detection": {"sensitivity": "67"}}},
            PERSON,
            "high",
            ["low", "medium", "high"],
            id="sensitivity_high",
        ),
        pytest.param(
            "getReboot",
            {"timing_reboot": {"reboot": {"enabled": "on", "time": "03:15:00"}}},
            REBOOT_TIME,
            STATE_UNKNOWN,
            None,
            id="reboot_time_off_the_half_hour",
        ),
        pytest.param(
            "getAlertConfig",
            {
                "msg_alarm": {
                    "chn1_msg_alarm_info": ALERT_SECTION
                    | {"enabled": "on", "alarm_mode": []}
                }
            },
            ALARM_MODE,
            STATE_UNKNOWN,
            ["off", "sound", "light", "sound_and_light"],
            id="alarm_mode_without_function",
        ),
        pytest.param(
            "getAlertConfig",
            {
                "msg_alarm": {
                    "chn1_msg_alarm_info": ALERT_SECTION | {"enabled": "on"},
                    "capability": {"alarm_func": ["light"]},
                }
            },
            ALARM_MODE,
            STATE_UNKNOWN,
            ["off", "light"],
            id="alarm_mode_functions_offered",
        ),
        pytest.param(
            "getAlertConfig",
            {"msg_alarm": {"chn1_msg_alarm_info": ALERT_SECTION | {"alarm_type": "1"}}},
            ALARM_SOUND,
            "Emergency",
            ["Siren", "Emergency", "Red Alert"],
            id="alarm_sound_second_as_legacy",
        ),
        pytest.param(
            "getAlertConfig",
            {"msg_alarm": {"chn1_msg_alarm_info": ALERT_SECTION | {"alarm_type": "9"}}},
            ALARM_SOUND,
            STATE_UNKNOWN,
            ["Siren", "Emergency", "Red Alert"],
            id="alarm_sound_unknown",
        ),
        pytest.param(
            "getAlertConfig",
            {
                "msg_alarm": {
                    "chn1_msg_alarm_info": ALERT_SECTION | {"alarm_type": "siren"}
                }
            },
            ALARM_SOUND,
            STATE_UNKNOWN,
            ["Siren", "Emergency", "Red Alert"],
            id="alarm_sound_not_a_code",
        ),
    ],
)
async def test_values(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    method: str,
    answer: JsonObject,
    entity_id: str,
    state: str,
    offered: list[str] | None,
) -> None:
    """Test how the value a device reports is shown, and the options it offers."""
    fake_device.set(method, answer)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(entity_id).state == state
    if offered is not None:
        assert _options(hass, entity_id) == offered


@pytest.mark.parametrize("fixture_name", ["camera_c246d"])
async def test_lens_linkage_unknown(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a kind of link between the lenses unknown here shows no option."""
    fake_device.set(
        "getDualCamLinkage",
        {
            "dual_cam_linkage": {
                "linkage_state": {"enabled": "on", "linkage_type": "auto"}
            }
        },
    )
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(LENS_LINKAGE).state == STATE_UNKNOWN


@pytest.mark.parametrize("fixture_name", ["doorbell_d225"])
async def test_quick_responses_flat(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a doorbell that lists its messages at the top of its answer."""
    fake_device.set(
        "getQuickRespList",
        {"quick_resp_audio": [{"id": 7, "name": "Hello"}, {"id": 8, "name": ""}]},
    )
    await setup_integration(hass, mock_config_entry)
    assert _options(hass, QUICK_RESPONSE) == ["Hello", "8"]


async def test_alarm_without_ranges(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a camera that refuses the alarm read with ranges and answers the other."""
    answer = {
        "msg_alarm": {
            "chn1_msg_alarm_info": ALERT_SECTION,
            "usr_def_audio": [{"id": 8196, "name": "Siren"}],
        }
    }

    def alert_config(params: JsonObject) -> JsonObject | int:
        """Refuse the read that asks for the ranges."""
        return REFUSED if "capability" in params["msg_alarm"]["name"] else answer

    fake_device.set("getAlertConfig", alert_config)
    await setup_integration(hass, mock_config_entry)
    assert _options(hass, ALARM_SOUND) == [
        "Siren (0)",
        "Emergency",
        "Red Alert",
        "Siren (8196)",
    ]

    fake_device.set("setAlertConfig", 0)
    await _select(hass, ALARM_SOUND, "Siren (8196)")

    assert fake_device.requests("setAlertConfig") == [
        FakeCall(
            "setAlertConfig",
            {
                "msg_alarm": {
                    "chn1_msg_alarm_info": ALERT_SECTION | {"alarm_type": "8196"}
                }
            },
        )
    ]


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_flat_alarm_with_sound(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that flat settings that call the sound function sound keep that name."""
    child = fake_device.children[HUB_CAMERA_ID]
    child.set(
        "getAlarmConfig",
        {"enabled": "off", "alarm_mode": ["sound"], "siren_type": "Alarm 1"},
    )
    child.set("setAlarmConfig", 0)
    await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()

    await _select(hass, "select.garden_camera_alarm_mode", "sound_and_light")

    assert child.requests("setAlarmConfig") == [
        FakeCall(
            "setAlarmConfig",
            {"msg_alarm": {"enabled": "on", "alarm_mode": ["sound", "light"]}},
        )
    ]


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_doorbell_ringtone(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the ringtone of each doorbell, by its address, as doorbells come and go."""
    settings = {"volume": "5", "duration": 10, "on_off": 1}
    written: dict[str, str] = {}

    def answer(params: JsonObject) -> JsonObject:
        """Answer the settings of a doorbell, with the ringtone written last."""
        return settings | {"type": written.get(params["mac"], "Doorbell Ring 1")}

    def store(params: JsonObject) -> int:
        """Accept the ringtone of a doorbell."""
        written[params["mac"]] = params["type"]
        return 0

    fake_device.set("get_chime_alarm_configure", answer)
    fake_device.set("set_chime_alarm_configure", store)

    await _select(hass, SECOND_RINGTONE, "Phone Ring")

    assert fake_device.requests("set_chime_alarm_configure") == [
        FakeCall(
            "set_chime_alarm_configure", {"mac": SECOND_DOORBELL, "type": "Phone Ring"}
        )
    ]
    assert hass.states.get(SECOND_RINGTONE).state == "Phone Ring"
    assert hass.states.get(FIRST_RINGTONE).state == "Doorbell Ring 1"

    # The settings of a doorbell are read once the chime lists it, so a
    # change of the pairs shows after two reads.
    pairs = fake_device.responses["get_pair_list"]["mac_list"]
    fake_device.set("get_pair_list", {"mac_list": [*pairs, THIRD_DOORBELL]})
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(THIRD_RINGTONE).state == "Doorbell Ring 1"

    fake_device.set("get_pair_list", {"mac_list": [*pairs[:1], THIRD_DOORBELL]})
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(SECOND_RINGTONE).state == STATE_UNAVAILABLE
    assert hass.states.get(THIRD_RINGTONE).state == "Doorbell Ring 1"


@pytest.mark.parametrize(
    ("fixture_name", "stored", "state"),
    [
        ("chime_d100c", "Phone Ring", "Phone Ring"),
        ("chime_d100c", "Lost tone", STATE_UNKNOWN),
    ],
)
async def test_ring_tone(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    stored: str,
    state: str,
) -> None:
    """Test the tone of the ring played on demand, kept here and sent to no device."""
    mock_restore_cache(hass, (State(RING_TONE, stored),))
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(RING_TONE).state == state

    await _select(hass, RING_TONE, "Alarm 1")

    assert hass.states.get(RING_TONE).state == "Alarm 1"
    assert fake_device.writes() == []


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_ring_tone_not_restored(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that the ring tone shows no option until one is picked."""
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(RING_TONE).state == STATE_UNKNOWN


def test_time_zone_names() -> None:
    """Test that the zones offered are those of the zone database, sorted."""
    ZONE_NAMES.cache_clear()
    with patch.object(
        select, "available_timezones", return_value={"Europe/Paris", "America/New_York"}
    ):
        assert ZONE_NAMES() == ("America/New_York", "Europe/Paris")
    ZONE_NAMES.cache_clear()


def test_disabled_by_default() -> None:
    """Test which selects wait for the user to enable them."""
    assert {
        description.key
        for description in (*select.SELECTS, select.TIME_ZONE, *select.PARAMETERS)
        if not description.entity_registry_enabled_default
    } == {
        "time_zone",
        "reboot_time",
        "light_frequency",
        "tamper_detection_sensitivity",
    }


def test_per_lens() -> None:
    """Test that the selects written per lens are those read per lens.

    The light frequency is the exception: written without a lens, it sets
    both lenses.
    """
    assert {
        description.key
        for description in select.SELECTS
        if description.query in catalog.LENS_QUERIES and not description.per_lens
    } == {"light_frequency"}
    assert all(
        description.query in catalog.LENS_QUERIES
        for description in select.SELECTS
        if description.per_lens
    )
