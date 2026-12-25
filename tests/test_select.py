"""Tests of the select platform of the Tapo / Kasa integration."""

from collections.abc import Generator
from datetime import timedelta
import logging
from typing import Any, Final
from unittest.mock import patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import entity, select
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaAlarmVolume,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaSnapshot,
    TapoKasaTemperatureUnit,
    catalog,
)
from custom_components.tapo_kasa.const import DOMAIN
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given, strategies as st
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
    MAX_LENGTH_STATE_STATE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .conftest import (
    ATTEMPTS,
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    HUB_SENSOR_ID,
    REFUSED,
    advance,
    fixtures_to_set_up,
    list_bare_addresses,
    setup_integration,
)
from .fake_device import UNKNOWN_METHOD, FakeCall, FakeDevice, FakeSelection
from .platform_layers import assert_state_follows_device, assert_writes
from .wire_passthrough import PassthroughWire

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Selects that start one of a fixed list of actions: they show no option,
# and their options are not read from the device.
ACTIONS: Final = frozenset({"patrol"})

# Settings of the siren and of the status LED of the SMART hub, each with a
# member that differs from the fixture, as a hub changed by its app answers
# them.
ALARM_CONFIG: Final = {"duration": 120, "type": "Doorbell Ring 2", "volume": "normal"}
LED_INFO: Final = {
    "led_rule": "night_mode",
    "led_status": True,
    "night_mode": {
        "end_time": 420,
        "night_mode_type": "sunrise_sunset",
        "start_time": 1260,
        "sunrise_offset": 0,
        "sunset_offset": 0,
    },
}

# Selects of the SMART hub.
SIREN_SOUND: Final = "select.hallway_hub_siren_sound"
SIREN_VOLUME: Final = "select.hallway_hub_siren_volume"
LED_MODE: Final = "select.hallway_hub_led_mode"

# Temperature sensor paired with the SMART hub, reporting in Fahrenheit, and
# its unit.
BEDROOM_ID: Final = "BD54AE16E4F0A5445DEDD66669665135ECA1CAA6"
BEDROOM_UNIT: Final = "select.bedroom_climate_temperature_unit"

# Identity of a SMART hub, made up for the tests of the values read.
SMART_HUB: Final = TapoKasaDeviceInfo(
    device_id="0000000000000000000000000000000000000003",
    mac="",
    model="H100",
    name="Test hub",
    device_type="SMART.TAPOHUB",
    kind=TapoKasaDeviceKind.HUB,
    dialect=TapoKasaDialect.SMART,
    hw_version=None,
    sw_version=None,
)

# Any JSON value, the words of the options among them.
JSON_VALUES: Final = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False)
    | st.text(max_size=12)
    | st.sampled_from(
        [*TapoKasaAlarmVolume, *select.TapoKasaLedMode, *TapoKasaTemperatureUnit]
    ).map(str),
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=6), inner)
    ),
    max_leaves=8,
)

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

# Selects of the doorbell, of the doorbell paired with a camera hub and of
# the camera, and the identifier of the paired doorbell.
QUICK_RESPONSE: Final = "select.front_door_quick_response"
PAIRED_QUICK_RESPONSE: Final = "select.main_doorbell_quick_response"
PAIRED_DOORBELL_ID: Final = "0DE9DAC255BD0E7D85BA4B2A927A9BF44EA71843"
MOTION: Final = "select.living_room_camera_motion_detection_sensitivity"

# Code by which a doorbell refuses to play a quick response it no longer has.
UNKNOWN_QUICK_RESPONSE: Final = 72102

# Ringtone of the doorbell paired with the chime that lists it without
# separators, and that address.
KITCHEN_RINGTONE: Final = "select.kitchen_chime_doorbell_1_ringtone"
KITCHEN_DOORBELL: Final = "02000000D225"

# Selects of the chime: the ringtone of each paired doorbell, in pairing
# order, and the tone of the ring it plays on demand.
FIRST_RINGTONE: Final = "select.hallway_chime_doorbell_1_ringtone"
SECOND_RINGTONE: Final = "select.hallway_chime_doorbell_2_ringtone"
THIRD_RINGTONE: Final = "select.hallway_chime_doorbell_3_ringtone"
RING_TONE: Final = "select.hallway_chime_ring_tone"

# Doorbells paired with the chime, and one paired later.
FIRST_DOORBELL: Final = "02-00-00-00-D2-25"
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


# Message by which the sound select of the SMART hub tells that it offers
# only part of the list of the hub.
SOUNDS_CUT: Final = (
    "Options of siren_sound of Hallway hub cut, the device sends too many or too"
    " long ones"
)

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


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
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
            "Red Alert",
            FakeCall("setAlarmConfig", {"msg_alarm": {"siren_type": "Red Alert"}}),
            FakeCall(
                "getAlarmConfig",
                {"enabled": "off", "alarm_mode": ["siren"], "siren_type": "Red Alert"},
            ),
            "Red Alert",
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
                        "play_quick_resp_audio": {"id": "3", "force": "force"}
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
    # A single failed refresh keeps the readings: the next one in a row makes
    # the entities unavailable.
    camera_wire.fail(*[ClientConnectionError()] * (2 * ATTEMPTS))
    await advance(hass, freezer)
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

    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": "setDayNightModeConfig"}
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
@pytest.mark.parametrize(
    "table",
    [{"quick_response": {}}, UNKNOWN_METHOD[TapoKasaDialect.CAMERA]],
    ids=["empty", "refused"],
)
async def test_quick_responses_of_the_bare_read(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    table: JsonObject | int,
) -> None:
    """Test a doorbell that lists its messages only when asked for the bare section.

    It answers the table of its messages with nothing, or refuses it: the
    select comes with the next read, which asks for the bare section.
    """
    messages = fake_device.responses["getQuickRespList"]
    fake_device.set(
        "getQuickRespList",
        FakeSelection(
            (catalog.QUICK_RESPONSES.params, table),
            (catalog.QUICK_RESPONSES.fallback_params, messages),
        ),
    )
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(QUICK_RESPONSE) is None

    await advance(hass, freezer)

    assert _options(hass, QUICK_RESPONSE) == [
        "Please wait",
        "Leave it at the door",
        "No thanks",
    ]
    assert [call.params for call in fake_device.requests("getQuickRespList")][:2] == [
        catalog.QUICK_RESPONSES.params,
        catalog.QUICK_RESPONSES.fallback_params,
    ]


@pytest.mark.parametrize("fixture_name", ["doorbell_d225"])
async def test_quick_response_no_longer_on_the_doorbell(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a message the doorbell no longer has, as after its removal in the Tapo app.

    The failure says so, and the doorbell is read again at once, which
    brings the messages it has.
    """
    fake_device.set("playQuickResp", UNKNOWN_QUICK_RESPONSE)
    reads = len(fake_device.requests("getQuickRespList"))
    fake_device.set(
        "getQuickRespList",
        {"quick_response": {"quick_resp_audio": [{"id": "13056", "name": "Hello"}]}},
    )

    with pytest.raises(HomeAssistantError) as error:
        await _select(hass, QUICK_RESPONSE, "No thanks")

    assert error.value.translation_key == "quick_response_unknown"
    assert fake_device.writes() == [
        FakeCall(
            "playQuickResp",
            {
                "quick_response": {
                    "play_quick_resp_audio": {"id": "3", "force": "force"}
                }
            },
        )
    ]
    assert len(fake_device.requests("getQuickRespList")) == reads + 1
    assert _options(hass, QUICK_RESPONSE) == ["Hello"]


@pytest.mark.parametrize("fixture_name", ["hub_h200_doorbell"])
async def test_quick_response_no_longer_on_a_paired_doorbell(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a message a doorbell paired with a hub no longer has.

    The failed write itself reads the doorbell again, once.
    """
    doorbell = fake_device.children[PAIRED_DOORBELL_ID]
    doorbell.set("playQuickResp", UNKNOWN_QUICK_RESPONSE)
    reads = len(doorbell.requests("getQuickRespList"))
    option = _options(hass, PAIRED_QUICK_RESPONSE)[0]

    with pytest.raises(HomeAssistantError) as error:
        await _select(hass, PAIRED_QUICK_RESPONSE, option)

    assert error.value.translation_key == "quick_response_unknown"
    assert len(doorbell.requests("getQuickRespList")) == reads + 1


@pytest.mark.parametrize(
    ("entity_id", "shown", "other", "write"),
    [
        pytest.param(
            PERSON,
            "medium",
            "high",
            FakeCall(
                "setPersonDetectionConfig",
                {"people_detection": {"detection": {"sensitivity": "80"}}},
            ),
            id="person",
        ),
        pytest.param(
            MOTION,
            "medium",
            "low",
            FakeCall(
                "setDetectionConfig",
                {
                    "motion_detection": {
                        "motion_det": {
                            "sensitivity": "low",
                            "digital_sensitivity": "20",
                        }
                    }
                },
            ),
            id="motion",
        ),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_sensitivity_shown_not_written(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    entity_id: str,
    shown: str,
    other: str,
    write: FakeCall,
) -> None:
    """Test that picking the sensitivity level shown writes nothing.

    The camera keeps the number 60 the Tapo app set, which the level shown
    stands for; another level writes the number it stands for.
    """
    assert hass.states.get(entity_id).state == shown

    await _select(hass, entity_id, shown)
    assert fake_device.writes() == []

    await _select(hass, entity_id, other)
    assert fake_device.writes() == [write]


@pytest.mark.parametrize(
    "detection",
    [
        "motion",
        "person",
        "vehicle",
        "pet",
        "baby_cry",
        "bark",
        "meow",
        "glass_break",
        "tamper",
    ],
)
async def test_every_sensitivity_shown_not_written(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    detection: str,
) -> None:
    """Test that picking the level shown of any detection writes nothing.

    Whatever the detection, the camera keeps the value the Tapo app set,
    which the level shown may only stand for. Another level writes the
    settings of that detection, once.
    """
    key = f"{detection}_detection_sensitivity"
    entity_id = entity_registry.async_get_entity_id(
        SELECT_DOMAIN, DOMAIN, f"{init_integration.entry_id}_{key}"
    )
    assert entity_id is not None
    shown = hass.states.get(entity_id).state

    await _select(hass, entity_id, shown)
    assert fake_device.writes() == []

    await _select(
        hass,
        entity_id,
        next(option for option in _options(hass, entity_id) if option != shown),
    )
    assert [call.method for call in fake_device.writes()] == [
        next(
            description.method
            for description in select.SELECTS
            if description.key == key
        )
    ]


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
        return settings | {"type": written.get(params["mac"], "1")}

    def store(params: JsonObject) -> int:
        """Accept the ringtone of a doorbell."""
        written[params["mac"]] = params["type"]
        return 0

    fake_device.set("get_chime_alarm_configure", answer)
    fake_device.set("set_chime_alarm_configure", store)

    await _select(hass, SECOND_RINGTONE, "4")

    assert fake_device.requests("set_chime_alarm_configure") == [
        FakeCall("set_chime_alarm_configure", {"mac": SECOND_DOORBELL, "type": "4"})
    ]
    assert hass.states.get(SECOND_RINGTONE).state == "4"
    assert hass.states.get(FIRST_RINGTONE).state == "1"

    # The settings of a doorbell are read once the chime lists it, so a
    # change of the pairs shows after two reads.
    pairs = fake_device.responses["get_pair_list"]["mac_list"]
    fake_device.set("get_pair_list", {"mac_list": [*pairs, THIRD_DOORBELL]})
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(THIRD_RINGTONE).state == "1"

    fake_device.set("get_pair_list", {"mac_list": [*pairs[:1], THIRD_DOORBELL]})
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(SECOND_RINGTONE).state == STATE_UNAVAILABLE
    assert hass.states.get(THIRD_RINGTONE).state == "1"


@pytest.mark.parametrize("fixture_name", ["chime_d100c_shared"])
async def test_doorbell_ringtone_of_an_address_without_separators(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the ringtone of a doorbell a chime lists in upper case without separators.

    The chime numbers its tones, which are offered and written as it names
    them, with the address as it lists it.
    """
    list_bare_addresses(fake_device)
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(KITCHEN_RINGTONE).state == "3"
    assert _options(hass, KITCHEN_RINGTONE) == [str(tone) for tone in range(1, 7)]

    await _select(hass, KITCHEN_RINGTONE, "5")

    assert fake_device.writes() == [
        FakeCall("set_chime_alarm_configure", {"mac": KITCHEN_DOORBELL, "type": "5"})
    ]


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_tones_as_whole_numbers(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a chime that lists and reports its tones as whole numbers.

    Each tone is offered and written as its text, and a truth value is no
    tone.
    """
    fake_device.set(
        "get_support_alarm_type_list", {"alarm_type_list": [1, 2, 3, True, 4.0]}
    )
    fake_device.set(
        "get_chime_alarm_configure",
        {"type": 2, "volume": "5", "duration": 10, "on_off": 1},
    )
    await setup_integration(hass, mock_config_entry)

    assert _options(hass, FIRST_RINGTONE) == ["1", "2", "3"]
    assert _options(hass, RING_TONE) == ["1", "2", "3"]
    assert hass.states.get(FIRST_RINGTONE).state == "2"

    await _select(hass, FIRST_RINGTONE, "3")

    assert fake_device.writes() == [
        FakeCall("set_chime_alarm_configure", {"mac": FIRST_DOORBELL, "type": "3"})
    ]


@pytest.mark.parametrize(
    ("fixture_name", "stored", "state"),
    [
        ("chime_d100c", "4", "4"),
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

    await _select(hass, RING_TONE, "5")

    assert hass.states.get(RING_TONE).state == "5"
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


def test_motor_selects_with_the_presets() -> None:
    """Test that the motor selects exist with the presets at the path of the catalog."""
    assert {
        description.key
        for description in select.SELECTS
        if description.query is catalog.PRESETS
        and description.path is catalog.PRESET_LIST
    } == {"preset", "patrol"}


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


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize(
    ("entity_id", "option", "method", "written"),
    [
        pytest.param(
            SIREN_SOUND,
            "Phone Ring",
            "set_alarm_configure",
            {**ALARM_CONFIG, "type": "Phone Ring"},
            id="siren_sound",
        ),
        pytest.param(
            SIREN_VOLUME,
            "high",
            "set_alarm_configure",
            {**ALARM_CONFIG, "volume": "high"},
            id="siren_volume",
        ),
        pytest.param(
            LED_MODE,
            "never",
            "set_led_info",
            {**LED_INFO, "led_rule": "never"},
            id="led_mode",
        ),
    ],
)
async def test_hub_setting(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    option: str,
    method: str,
    written: JsonObject,
) -> None:
    """Test that a setting of a SMART hub is written within its whole object.

    The object is read again right before the write, so that a member the hub
    changed since the latest refresh is not set back.
    """
    fake_device.set("get_alarm_configure", ALARM_CONFIG)
    fake_device.set("get_led_info", LED_INFO)
    assert hass.states.get(entity_id).state != option

    await _select(hass, entity_id, option)

    assert fake_device.requests(method) == [FakeCall(method, written)]
    assert hass.states.get(entity_id).state == option


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_setting_read_fails(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that nothing is written when the object cannot be read first."""
    fake_device.set("get_alarm_configure", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _select(hass, SIREN_VOLUME, "high")

    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": "get_alarm_configure"}
    assert not fake_device.requests("set_alarm_configure")


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_settings_options(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test the options of the siren and of the status LED of a SMART hub.

    The sounds are those the hub lists, in its order.
    """
    assert _options(hass, SIREN_SOUND)[:3] == [
        "Doorbell Ring 1",
        "Doorbell Ring 2",
        "Doorbell Ring 3",
    ]
    assert hass.states.get(SIREN_SOUND).state == "Doorbell Ring 2"
    assert _options(hass, SIREN_VOLUME) == ["mute", "low", "normal", "high"]
    assert hass.states.get(SIREN_VOLUME).state == "normal"
    assert _options(hass, LED_MODE) == ["always", "never", "night_mode"]
    assert hass.states.get(LED_MODE).state == "night_mode"


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_sounds_bounded(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the sounds offered from a list longer than a select offers.

    A name longer than a state holds is left out, the first 64 of the others
    are offered, and only those can be picked. The cut is logged once,
    though every read of the list brings it again.
    """
    caplog.set_level(logging.DEBUG, logger=entity.__name__)
    names = [
        "x" * (MAX_LENGTH_STATE_STATE + 1),
        *(f"Alarm {index}" for index in range(1, 101)),
    ]
    fake_device.set("get_support_alarm_type_list", {"alarm_type_list": names})
    await setup_integration(hass, mock_config_entry)
    await advance(hass, freezer, timedelta(days=1))

    assert _options(hass, SIREN_SOUND) == names[1:65]
    with pytest.raises(ServiceValidationError):
        await _select(hass, SIREN_SOUND, names[65])
    assert not fake_device.requests("set_alarm_configure")
    assert caplog.text.count(SOUNDS_CUT) == 1


async def test_time_zones_unbounded(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that every time zone known here is offered, however many there are."""
    zones = tuple(f"Etc/Zone_{index:03}" for index in range(100))
    fake_device.set(
        "getTimezone",
        {"system": {"basic": {"timezone": "UTC+00:00", "zone_id": zones[0]}}},
    )
    with patch.object(select, "_time_zone_names", return_value=zones):
        await setup_integration(hass, mock_config_entry)

    assert _options(hass, TIME_ZONE) == list(zones)


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_setting_unknown(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a rule the select does not know shows no option."""
    fake_device.set("get_led_info", {**LED_INFO, "led_rule": "auto"})

    await advance(hass, freezer)

    assert hass.states.get(LED_MODE).state == STATE_UNKNOWN


@pytest.mark.parametrize("fixture_name", ["hub_h100_legacy"])
async def test_hub_without_siren(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test that a hub that answers no siren settings has no siren select."""
    assert hass.states.get("select.garden_hub_siren_sound") is None
    assert hass.states.get("select.garden_hub_siren_volume") is None
    assert hass.states.get("select.garden_hub_led_mode").state == "night_mode"


@pytest.mark.parametrize(
    ("fixture_name", "child_id", "entity_id", "option"),
    [
        pytest.param("hub_h100", BEDROOM_ID, BEDROOM_UNIT, "celsius", id="smart_hub"),
        pytest.param(
            HUB_FIXTURE,
            HUB_SENSOR_ID,
            "select.cellar_sensor_temperature_unit",
            "fahrenheit",
            id="camera_hub",
        ),
    ],
)
async def test_temperature_unit(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str,
    entity_id: str,
    option: str,
) -> None:
    """Test the unit of a sensor, relayed by its hub and read back from its list."""
    fake_device.children[child_id].set("set_temperature_unit", 0)
    lists = len(fake_device.requests(_child_list(fake_device)))

    await _select(hass, entity_id, option)

    assert fake_device.children[child_id].writes() == [
        FakeCall("set_temperature_unit", {"temp_unit": option})
    ]
    assert len(fake_device.requests(_child_list(fake_device))) > lists
    assert hass.states.get(entity_id).state == option


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize("code", [-1001, -1002])
async def test_temperature_unit_refused(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    code: int,
) -> None:
    """Test a sensor that has no such setting: the refusal is reported.

    The select keeps the unit the sensor reports.
    """
    fake_device.children[BEDROOM_ID].set("set_temperature_unit", code)

    with pytest.raises(HomeAssistantError) as raised:
        await _select(hass, BEDROOM_UNIT, "celsius")

    assert raised.value.translation_key == "unsupported_setting"
    assert hass.states.get(BEDROOM_UNIT).state == "fahrenheit"


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_temperature_unit_applied_despite_failure(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a unit the sensor applies, yet reports as failed.

    The hub, read at once, lists the sensor in the unit written: no error is
    raised and the unit is not sent again.
    """
    sensor = fake_device.children[BEDROOM_ID]
    sensor.applies_on_error.add("set_temperature_unit")
    sensor.set("set_temperature_unit", -1001)

    await _select(hass, BEDROOM_UNIT, "celsius")

    assert sensor.writes() == [
        FakeCall("set_temperature_unit", {"temp_unit": "celsius"})
    ]
    assert hass.states.get(BEDROOM_UNIT).state == "celsius"


@pytest.mark.parametrize("fixture_name", ["hub_kh100"])
async def test_no_temperature_unit_of_valve(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test that a radiator valve, which refuses the write, has no unit select."""
    assert hass.states.get("select.bathroom_radiator_temperature_unit") is None


def _child_list(device: FakeDevice) -> str:
    """Return the method with which a hub lists its children."""
    return (
        "get_child_device_list"
        if device.dialect is TapoKasaDialect.SMART
        else "getChildDeviceList"
    )


def _description(key: str, query: catalog.TapoKasaQuery) -> Any:
    """Return the description of a select by its key and its read."""
    return next(
        description
        for description in select.SELECTS
        if description.key == key and description.query is query
    )


@given(value=JSON_VALUES)
def test_hub_options_of_any_value(value: Any) -> None:
    """Test the option of any value a hub or a sensor answers.

    The option is the one whose word is read, and there is none for any other
    value.
    """
    for key, query, member, options in (
        ("siren_volume", catalog.SMART_ALARM_CONFIG, "volume", TapoKasaAlarmVolume),
        ("led_mode", catalog.SMART_LED, "led_rule", select.TapoKasaLedMode),
        (
            "temperature_unit",
            catalog.CHILD_ENTRY,
            "temp_unit",
            TapoKasaTemperatureUnit,
        ),
    ):
        snapshot = TapoKasaSnapshot(info=SMART_HUB, values={query.key: {member: value}})
        option = _description(key, query).value(snapshot)
        assert option == next((item for item in options if item.value == value), None)


@given(names=JSON_VALUES)
def test_siren_sounds_of_any_list(names: Any) -> None:
    """Test the sounds offered from any list a SMART hub answers.

    Every name listed is offered as it is, and anything else is left out.
    """
    description = _description("siren_sound", catalog.SMART_ALARM_CONFIG)
    snapshot = TapoKasaSnapshot(
        info=SMART_HUB,
        values={catalog.SMART_ALARM_TYPES.key: {"alarm_type_list": names}},
    )
    expected = [
        name
        for name in (names if isinstance(names, list) else ())
        if isinstance(name, str)
    ]

    assert list(description.choices(snapshot)) == list(dict.fromkeys(expected))
    assert description.applies(snapshot) is bool(expected)


def _pick_other(state: State) -> tuple[str, dict[str, Any]] | None:
    """Return the action that picks another option of a select, None without one."""
    if (
        option := next(
            (item for item in state.attributes[ATTR_OPTIONS] if item != state.state),
            None,
        )
    ) is None:
        return None
    return SERVICE_SELECT_OPTION, {ATTR_OPTION: option}


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every select of a setting follows the device, and its outage.

    The selects that keep a parameter of other actions show the option the
    user set: they only go unavailable with the device.
    """
    await assert_state_follows_device(
        hass,
        freezer,
        init_integration,
        fake_device,
        Platform.SELECT,
        (select.TapoKasaSelect, select.TapoKasaTimeZoneSelect),
        ACTIONS,
    )


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_writes(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the writes of every select set to another option, refused then accepted."""
    await assert_writes(
        hass, init_integration, fake_device, Platform.SELECT, _pick_other, snapshot
    )


def test_doorbell_ringtone_read_where_written() -> None:
    """Test that the ringtone of a doorbell is read under the member it is written to.

    The chime takes the setting member by member, under the member the siren
    settings of a hub hold the sound in.
    """
    description = next(
        description
        for description in select.SELECTS
        if description.key == "doorbell_ringtone"
    )

    assert (description.query, description.method, description.write_path) == (
        catalog.CHIME_ALARMS,
        catalog.SET_CHIME_ALARM_CONFIG,
        catalog.ALARM_SETTING_SOUND,
    )
    assert description.path == (entity.MEMBER, *description.write_path)
