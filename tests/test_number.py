"""Tests of the number platform of the Tapo / Kasa integration."""

from contextlib import suppress
import json
from typing import Any, Final

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import number
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaSnapshot,
    catalog,
)
from custom_components.tapo_kasa.const import DOMAIN
from custom_components.tapo_kasa.entity import MEMBER, integer
from custom_components.tapo_kasa.number import NUMBERS
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given, strategies as st
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    mock_restore_cache_with_extra_data,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.number import (
    ATTR_MAX,
    ATTR_MIN,
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import format_mac

from .conftest import (
    ATTEMPTS,
    ENTRY_ID,
    GIVEN_UP_RETRY,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    NO_SUCH_METHOD,
    REFUSED,
    advance,
    fixtures_to_set_up,
    give_up,
    setup_integration,
)
from .fake_device import FakeCall, FakeDevice
from .platform_layers import assert_state_follows_device, assert_writes
from .wire_passthrough import PassthroughWire

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Fixture of a hub with three paired radiator valves.
VALVE_FIXTURE: Final = "hub_kh100"

# Radiator valve paired with that hub, its sensor offset by -1 in the unit it
# works in, and its settings.
VALVE_ID: Final = "89AB3720A22E6035199777DA819185107D58DDE0"
VALVE_OFFSET: Final = "number.bathroom_radiator_temperature_offset"
VALVE_MINIMUM: Final = "number.bathroom_radiator_minimum_temperature"
VALVE_MAXIMUM: Final = "number.bathroom_radiator_maximum_temperature"

# Siren duration of the SMART hub.
HUB_SIREN_DURATION: Final = "number.hallway_hub_siren_duration"

# Identity of a radiator valve, made up for the tests of the range of its set
# point.
VALVE_INFO: Final = TapoKasaDeviceInfo(
    device_id="0000000000000000000000000000000000000004",
    mac="",
    model="KE100",
    name="Test valve",
    device_type="SMART.KASAENERGY",
    kind=TapoKasaDeviceKind.THERMOSTAT,
    dialect=TapoKasaDialect.SMART,
    hw_version=None,
    sw_version=None,
)

# Any JSON value, the units a valve works in and whole numbers among them.
JSON_VALUES: Final = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(-1000, 1000)
    | st.integers(-1000, 1000).map(str)
    | st.floats(allow_nan=False)
    | st.text(max_size=8)
    | st.sampled_from(["celsius", "fahrenheit"]),
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=6), inner)
    ),
    max_leaves=6,
)

# Fixtures of a chime with two paired doorbells, of a dual-lens camera and of
# a minimal camera on legacy firmware.
CHIME_FIXTURE: Final = "chime_d100c"
DUAL_LENS_FIXTURE: Final = "camera_c246d"
LEGACY_FIXTURE: Final = "camera_c100"

# Fixtures of the devices without any number: the SMART hub on a firmware
# without alarm settings, which pairs no device with a numeric setting.
WITHOUT_ENTITIES: Final = frozenset({"hub_h100_legacy"})

# Numbers of the camera reached directly.
SPEAKER_VOLUME: Final = "number.living_room_camera_speaker_volume"
MICROPHONE_VOLUME: Final = "number.living_room_camera_microphone_volume"
SPOTLIGHT: Final = "number.living_room_camera_spotlight_intensity"
SIREN_VOLUME: Final = "number.living_room_camera_siren_volume"
SIREN_DURATION: Final = "number.living_room_camera_siren_duration"
MOVE_STEP: Final = "number.living_room_camera_move_step"

# Alarm numbers of the camera paired with the hub.
CHILD_SIREN_VOLUME: Final = "number.garden_camera_siren_volume"
CHILD_SIREN_DURATION: Final = "number.garden_camera_siren_duration"

# Numbers of the chime, for its second doorbell and for its ring on demand.
DOORBELL_VOLUME: Final = "number.hallway_chime_doorbell_2_volume"
DOORBELL_DURATION: Final = "number.hallway_chime_doorbell_2_duration"
RING_DURATION: Final = "number.hallway_chime_ring_duration"

# Doorbells paired with the chime of the fixture, and one paired later.
FRONT_DOORBELL: Final = "02-00-00-00-D2-25"
BACK_DOORBELL: Final = "02-00-00-00-D2-30"
SIDE_DOORBELL: Final = "02-00-00-00-D2-40"

# Alarm section of the cameras of the fixtures, as they report it.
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

# Error code of a camera refusing to read its alarm section with the ranges.
UNSUPPORTED_READ: Final = -40106


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the number platform."""
    return [Platform.NUMBER]


def _answer_after_write(
    device: FakeDevice, write: str, read: str, answer: JsonObject
) -> None:
    """Make a device answer a read differently once it received a write."""

    def store(_params: Any) -> int:
        """Accept the write and change what the read answers."""
        device.set(read, answer)
        return 0

    device.set(write, store)


def _alert(section: JsonObject, capability: JsonObject | None = None) -> JsonObject:
    """Return the answer of a camera about its alarm section."""
    return {
        "msg_alarm": {"chn1_msg_alarm_info": section}
        | ({} if capability is None else {"capability": capability})
    }


def _list_valve(device: FakeDevice, **members: Any) -> None:
    """Make a hub list its valve with members changed, those set to None left out."""
    listing = device.responses["get_child_device_list"]
    device.set(
        "get_child_device_list",
        listing
        | {
            "child_device_list": [
                {
                    key: value
                    for key, value in (entry | members).items()
                    if value is not None
                }
                if entry["device_id"] == VALVE_ID
                else entry
                for entry in listing["child_device_list"]
            ]
        },
    )


def _wire(calls: list[FakeCall]) -> list[str]:
    """Return calls as the JSON text they travel as, to tell 5 from 5.0 or "5"."""
    return [json.dumps(call, sort_keys=True) for call in calls]


async def _set_value(hass: HomeAssistant, entity_id: str, value: float) -> None:
    """Set the value of a number through its service."""
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: value},
        blocking=True,
    )


@pytest.mark.parametrize(
    "fixture_name", sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)
)
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the numbers of every kind of device."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize(
    ("fixture_name", "unanswered"),
    [
        (LEGACY_FIXTURE, ("getAudioConfig", "getDetectionConfig")),
        *((name, ()) for name in sorted(WITHOUT_ENTITIES)),
    ],
)
async def test_no_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    unanswered: tuple[str, ...],
) -> None:
    """Test that a device reporting no numeric setting gets no number.

    A camera that does not answer the reads of its settings is one, and so
    is every fixture of a device without numbers.
    """
    for method in unanswered:
        fake_device.set(method, NO_SUCH_METHOD)

    await setup_integration(hass, mock_config_entry)

    assert not er.async_entries_for_config_entry(entity_registry, ENTRY_ID)


@pytest.mark.parametrize(
    ("fixture_name", "child_id", "entity_id", "value", "write", "answer", "state"),
    [
        pytest.param(
            "camera_c225",
            None,
            SPEAKER_VOLUME,
            40,
            FakeCall("setSpeakerVolume", {"audio_config": {"speaker": {"volume": 40}}}),
            FakeCall("getAudioConfig", {"audio_config": {"speaker": {"volume": "40"}}}),
            "40",
            id="speaker_volume",
        ),
        pytest.param(
            "camera_c225",
            None,
            MICROPHONE_VOLUME,
            30,
            FakeCall(
                "setMicrophoneVolume",
                {"audio_config": {"microphone": {"volume": 30}}},
            ),
            FakeCall(
                "getAudioConfig", {"audio_config": {"microphone": {"volume": "30"}}}
            ),
            "30",
            id="microphone_volume",
        ),
        pytest.param(
            "camera_c225",
            None,
            "number.living_room_camera_motion_detection_digital_sensitivity",
            80,
            FakeCall(
                "setDetectionConfig",
                {"motion_detection": {"motion_det": {"digital_sensitivity": "80"}}},
            ),
            FakeCall(
                "getDetectionConfig",
                {"motion_detection": {"motion_det": {"digital_sensitivity": "80"}}},
            ),
            "80",
            id="motion_detection_sensitivity",
        ),
        pytest.param(
            "camera_c225",
            None,
            SPOTLIGHT,
            3,
            FakeCall(
                "setWhitelampConfig",
                {"image": {"switch": {"wtl_intensity_level": "3"}}},
            ),
            FakeCall(
                "getWhitelampConfig",
                {"image": {"switch": {"wtl_intensity_level": "3"}}},
            ),
            "3",
            id="spotlight_intensity",
        ),
        pytest.param(
            DUAL_LENS_FIXTURE,
            None,
            "number.driveway_camera_motion_detection_digital_sensitivity",
            80,
            FakeCall(
                "setDetectionConfig",
                {
                    "motion_detection": {
                        "chn_id": [1],
                        "motion_det_chn": {"1": {"digital_sensitivity": "80"}},
                    }
                },
            ),
            FakeCall(
                "getDetectionConfig",
                {
                    "motion_detection": {
                        "motion_det_chn": {"1": {"digital_sensitivity": "80"}}
                    }
                },
            ),
            "80",
            id="dual_lens_motion_detection_sensitivity",
        ),
        pytest.param(
            DUAL_LENS_FIXTURE,
            None,
            "number.driveway_camera_spotlight_intensity",
            2,
            FakeCall(
                "setWhitelampConfig",
                {
                    "image": {
                        "chn_id": [1],
                        "switch_chn": {"1": {"wtl_intensity_level": "2"}},
                    }
                },
            ),
            FakeCall(
                "getWhitelampConfig",
                {"image": {"switch_chn": {"1": {"wtl_intensity_level": "2"}}}},
            ),
            "2",
            id="dual_lens_spotlight_intensity",
        ),
        pytest.param(
            "camera_c225",
            None,
            SIREN_VOLUME,
            4,
            FakeCall(
                "setAlertConfig",
                _alert(ALERT_SECTION | {"alarm_volume": "normal"}),
            ),
            FakeCall(
                "getAlertConfig", _alert(ALERT_SECTION | {"alarm_volume": "normal"})
            ),
            "5",
            id="alarm_volume_word",
        ),
        pytest.param(
            "doorbell_d225",
            None,
            "number.front_door_siren_duration",
            60,
            FakeCall(
                "setAlertConfig", _alert(ALERT_SECTION | {"alarm_duration": "60"})
            ),
            FakeCall(
                "getAlertConfig", _alert(ALERT_SECTION | {"alarm_duration": "60"})
            ),
            "60",
            id="alarm_duration",
        ),
        pytest.param(
            HUB_FIXTURE,
            None,
            "number.hallway_hub_siren_volume",
            7,
            FakeCall("setSirenConfig", {"siren": {"volume": "7"}}),
            FakeCall("getSirenConfig", {"volume": "7", "duration": 120}),
            "7",
            id="hub_siren_volume",
        ),
        pytest.param(
            HUB_FIXTURE,
            None,
            "number.hallway_hub_siren_duration",
            300,
            FakeCall("setSirenConfig", {"siren": {"duration": 300}}),
            FakeCall("getSirenConfig", {"volume": "4", "duration": 300}),
            "300",
            id="hub_siren_duration",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            CHILD_SIREN_VOLUME,
            9,
            FakeCall("setAlarmConfig", {"msg_alarm": {"siren_volume": "high"}}),
            FakeCall("getAlarmConfig", {"siren_volume": "high", "siren_duration": 5}),
            "10",
            id="hub_camera_siren_volume",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            CHILD_SIREN_DURATION,
            60,
            FakeCall("setAlarmConfig", {"msg_alarm": {"siren_duration": 60}}),
            FakeCall(
                "getAlarmConfig", {"siren_volume": "normal", "siren_duration": 60}
            ),
            "60",
            id="hub_camera_siren_duration",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            "number.garden_camera_speaker_volume",
            20,
            FakeCall("setSpeakerVolume", {"audio_config": {"speaker": {"volume": 20}}}),
            FakeCall("getAudioConfig", {"audio_config": {"speaker": {"volume": "20"}}}),
            "20",
            id="hub_camera_speaker_volume",
        ),
        pytest.param(
            CHIME_FIXTURE,
            None,
            DOORBELL_VOLUME,
            12,
            FakeCall(
                "set_chime_alarm_configure", {"mac": BACK_DOORBELL, "volume": "12"}
            ),
            FakeCall("get_chime_alarm_configure", {"volume": "12", "duration": 15}),
            "12",
            id="doorbell_volume",
        ),
        pytest.param(
            CHIME_FIXTURE,
            None,
            DOORBELL_DURATION,
            20,
            FakeCall(
                "set_chime_alarm_configure", {"mac": BACK_DOORBELL, "duration": 20}
            ),
            FakeCall("get_chime_alarm_configure", {"volume": "8", "duration": 20}),
            "20",
            id="doorbell_duration",
        ),
    ],
)
async def test_set_value(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str | None,
    entity_id: str,
    value: float,
    write: FakeCall,
    answer: FakeCall,
    state: str,
) -> None:
    """Test the request a number sends and the value it reads back afterwards."""
    device = fake_device.children[child_id] if child_id else fake_device
    _answer_after_write(device, write.method, answer.method, answer.params)
    assert hass.states.get(entity_id).state != state

    await _set_value(hass, entity_id, value)

    assert _wire(device.requests(write.method)) == _wire([write])
    assert hass.states.get(entity_id).state == state


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_flat_alarm_forms_of_the_fixture(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test the flat alarm settings of a paired camera, its volume told as a word."""
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(CHILD_SIREN_VOLUME).state == "5"
    assert hass.states.get(CHILD_SIREN_DURATION).state == "5"


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize(
    ("alarm", "entity_id", "value", "write", "state"),
    [
        pytest.param(
            {"siren_volume": "high", "siren_duration": 30},
            CHILD_SIREN_VOLUME,
            2,
            {"siren_volume": "low"},
            "10",
            id="volume_word",
        ),
        pytest.param(
            {"alarm_volume": "6", "alarm_duration": 45},
            CHILD_SIREN_VOLUME,
            3,
            {"alarm_volume": "3"},
            "6",
            id="second_volume_name",
        ),
        pytest.param(
            {"alarm_volume": "6", "alarm_duration": 45},
            CHILD_SIREN_DURATION,
            20,
            {"alarm_duration": 20},
            "45",
            id="second_duration_name",
        ),
    ],
)
async def test_flat_alarm_forms(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    alarm: JsonObject,
    entity_id: str,
    value: float,
    write: JsonObject,
    state: str,
) -> None:
    """Test the flat alarm settings a camera reports in another form."""
    child = fake_device.children[HUB_CAMERA_ID]
    child.set("getAlarmConfig", {"enabled": "off"} | alarm)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(entity_id).state == state

    await _set_value(hass, entity_id, value)

    assert _wire(child.requests("setAlarmConfig")) == _wire(
        [FakeCall("setAlarmConfig", {"msg_alarm": write})]
    )


@pytest.mark.parametrize("fixture_name", ["camera_c225"])
async def test_alarm_section_read_without_capabilities(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the alarm of a camera refusing to read its ranges with its settings."""

    def answer(params: JsonObject) -> JsonObject | int:
        """Refuse the read that asks for the ranges."""
        if "capability" in params["msg_alarm"]["name"]:
            return UNSUPPORTED_READ
        return _alert(ALERT_SECTION | {"alarm_duration": "15"})

    fake_device.set("getAlertConfig", answer)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(SIREN_DURATION).state == "15"
    assert hass.states.get(SIREN_VOLUME).state == "10"

    await _set_value(hass, SIREN_DURATION, 0)

    assert fake_device.requests("setAlertConfig") == [
        FakeCall("setAlertConfig", _alert(ALERT_SECTION))
    ]


@pytest.mark.parametrize(
    ("value", "word"),
    [(1, "low"), (3, "low"), (4, "normal"), (7, "normal"), (8, "high"), (10, "high")],
)
@pytest.mark.usefixtures("init_integration")
async def test_alarm_volume_words(
    hass: HomeAssistant, fake_device: FakeDevice, value: float, word: str
) -> None:
    """Test the word an alarm volume kept as a word is written as."""
    await _set_value(hass, SIREN_VOLUME, value)

    assert fake_device.requests("setAlertConfig") == [
        FakeCall("setAlertConfig", _alert(ALERT_SECTION | {"alarm_volume": word}))
    ]


@pytest.mark.parametrize("fixture_name", ["camera_c225"])
async def test_alarm_section_read_alternately(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the alarm stays one entity when only one of its reads answers.

    The settings read with their ranges keep their last answer while they
    are refused, and give way to the basic read once they are given up.
    """
    refused = False

    def answer(params: JsonObject) -> JsonObject | int:
        """Answer both reads, or refuse the one asking for the ranges."""
        if "capability" not in params["msg_alarm"]["name"]:
            return _alert(ALERT_SECTION | {"alarm_duration": "15"})
        if refused:
            return REFUSED
        return _alert(ALERT_SECTION, {"alarm_duration_support": "1"})

    fake_device.set("getAlertConfig", answer)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(SIREN_DURATION).state == "0"

    refused = True
    await advance(hass, freezer)
    assert hass.states.get(SIREN_DURATION).state == "0"
    await give_up(
        hass, freezer, mock_config_entry.runtime_data.device, catalog.ALERT_CONFIG
    )
    assert hass.states.get(SIREN_DURATION).state == "15"

    await _set_value(hass, SIREN_DURATION, 20)
    assert fake_device.requests("setAlertConfig") == [
        FakeCall("setAlertConfig", _alert(ALERT_SECTION | {"alarm_duration": "20"}))
    ]

    refused = False
    await advance(hass, freezer, GIVEN_UP_RETRY)
    assert hass.states.get(SIREN_DURATION).state == "0"
    assert [
        entry.entity_id
        for entry in er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
        if entry.unique_id == f"{ENTRY_ID}_siren_duration"
    ] == [SIREN_DURATION]
    assert "does not generate unique IDs" not in caplog.text


@pytest.mark.parametrize("fixture_name", ["camera_c225"])
async def test_alarm_settings_not_supported(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that alarm settings the firmware does not support get no number."""
    fake_device.set(
        "getAlertConfig",
        _alert(
            ALERT_SECTION,
            {"alarm_duration_support": "0", "alarm_volume_support": "0"},
        ),
    )
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(SPEAKER_VOLUME) is not None
    assert hass.states.get(SIREN_VOLUME) is None
    assert hass.states.get(SIREN_DURATION) is None


@pytest.mark.parametrize("fixture_name", [LEGACY_FIXTURE])
async def test_no_spotlight_without_lamp_scale(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test that a camera reporting a lamp intensity without its scale has no lamp."""
    assert hass.states.get("number.workshop_camera_speaker_volume") is not None
    assert hass.states.get("number.workshop_camera_spotlight_intensity") is None


@pytest.mark.usefixtures("init_integration")
async def test_spotlight_scale(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fake_device: FakeDevice
) -> None:
    """Test that the highest spotlight intensity follows the scale reported."""
    assert hass.states.get(SPOTLIGHT).attributes[ATTR_MAX] == 5

    fake_device.set(
        "getWhitelampCapability",
        {"image_capability": {"white_lamp": {"wtl_intensity_range": "3"}}},
    )
    await advance(hass, freezer)
    assert hass.states.get(SPOTLIGHT).attributes[ATTR_MAX] == 3

    fake_device.set("getWhitelampCapability", NO_SUCH_METHOD)
    await advance(hass, freezer)
    assert hass.states.get(SPOTLIGHT).attributes[ATTR_MAX] == 3
    assert hass.states.get(SPOTLIGHT).state == "5"


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_device_does_not_answer(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera_wire: PassthroughWire
) -> None:
    """Test that the numbers follow a device that stops answering, then answers."""
    # A single failed refresh keeps the readings: the next one in a row makes
    # the entities unavailable.
    camera_wire.fail(*[ClientConnectionError()] * (2 * ATTEMPTS))
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(SPEAKER_VOLUME).state == STATE_UNAVAILABLE
    assert hass.states.get(MOVE_STEP).state == STATE_UNAVAILABLE

    await advance(hass, freezer)
    assert hass.states.get(SPEAKER_VOLUME).state == "70"
    assert hass.states.get(MOVE_STEP).state == "15"


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_value_is_not_a_number(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fake_device: FakeDevice
) -> None:
    """Test that a setting reported as something else than a number is unavailable."""
    fake_device.set(
        "getAudioConfig",
        {"audio_config": {"speaker": {"volume": "loud"}, "microphone": {"volume": 9}}},
    )
    await advance(hass, freezer)

    assert hass.states.get(SPEAKER_VOLUME).state == STATE_UNAVAILABLE
    assert hass.states.get(MICROPHONE_VOLUME).state == "9"


@pytest.mark.usefixtures("init_integration")
async def test_write_refused(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test the translated error of a write the device refuses."""
    fake_device.set("setSpeakerVolume", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _set_value(hass, SPEAKER_VOLUME, 10)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": "setSpeakerVolume"}
    assert hass.states.get(SPEAKER_VOLUME).state == "70"


@pytest.mark.parametrize("fixture_name", [CHIME_FIXTURE])
@pytest.mark.parametrize("entity_id", [DOORBELL_DURATION, RING_DURATION])
@pytest.mark.parametrize("value", [1, 4.4])
async def test_ring_duration_refused(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    value: float,
) -> None:
    """Test that a ring duration the chime refuses is not sent."""
    state = hass.states.get(entity_id).state

    with pytest.raises(ServiceValidationError) as raised:
        await _set_value(hass, entity_id, value)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "number_invalid_chime_duration"
    assert not fake_device.requests("set_chime_alarm_configure")
    assert hass.states.get(entity_id).state == state


@pytest.mark.parametrize("fixture_name", [CHIME_FIXTURE])
@pytest.mark.parametrize(("value", "duration"), [(0, 0), (4.6, 5), (30, 30)])
async def test_ring_duration_accepted(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    value: float,
    duration: int,
) -> None:
    """Test the ring durations a chime accepts, for a doorbell and on demand."""
    await _set_value(hass, DOORBELL_DURATION, value)
    await _set_value(hass, RING_DURATION, value)

    assert _wire(fake_device.requests("set_chime_alarm_configure")) == _wire(
        [
            FakeCall(
                "set_chime_alarm_configure",
                {"mac": BACK_DOORBELL, "duration": duration},
            )
        ]
    )
    assert hass.states.get(RING_DURATION).state == str(duration)


@pytest.mark.parametrize("fixture_name", [CHIME_FIXTURE])
async def test_entities_per_doorbell(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the numbers of each doorbell paired with a chime, as pairs change."""
    assert entity_registry.async_get_entity_id(
        NUMBER_DOMAIN,
        DOMAIN,
        f"{ENTRY_ID}_doorbell_volume_{format_mac(BACK_DOORBELL)}",
    ) == (DOORBELL_VOLUME)

    def settings(params: JsonObject) -> JsonObject:
        """Answer the settings of any doorbell."""
        return {"type": "Doorbell Ring 3", "volume": "3", "duration": 0, "on_off": 1}

    # The settings of a doorbell are read once the chime lists it, so a
    # change of the pairs shows after two reads.
    fake_device.set("get_pair_list", {"mac_list": [FRONT_DOORBELL]})
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(DOORBELL_VOLUME).state == STATE_UNAVAILABLE

    fake_device.set(
        "get_pair_list", {"mac_list": [FRONT_DOORBELL, BACK_DOORBELL, SIDE_DOORBELL]}
    )
    fake_device.set("get_chime_alarm_configure", settings)
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(DOORBELL_VOLUME).state == "3"
    assert entity_registry.async_get_entity_id(
        NUMBER_DOMAIN,
        DOMAIN,
        f"{ENTRY_ID}_doorbell_duration_{format_mac(SIDE_DOORBELL)}",
    ) == ("number.hallway_chime_doorbell_3_duration")
    assert hass.states.get("number.hallway_chime_doorbell_3_duration").state == "0"


@pytest.mark.usefixtures("init_integration")
async def test_parameter_kept_without_traffic(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fake_device: FakeDevice
) -> None:
    """Test that a parameter is taken to its step and never sent to the device."""
    await _set_value(hass, MOVE_STEP, 37)

    assert hass.states.get(MOVE_STEP).state == "35"
    assert not fake_device.writes()

    await advance(hass, freezer)
    assert hass.states.get(MOVE_STEP).state == "35"


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "stored", "state"),
    [
        pytest.param("camera_c225", MOVE_STEP, 60, "60", id="move_step"),
        pytest.param("camera_c225", MOVE_STEP, 37.5, "15", id="move_step_off_step"),
        pytest.param("camera_c225", MOVE_STEP, 200, "15", id="move_step_too_high"),
        pytest.param("camera_c225", MOVE_STEP, None, "15", id="move_step_unknown"),
        pytest.param(CHIME_FIXTURE, RING_DURATION, 20, "20", id="ring_duration"),
        pytest.param(
            CHIME_FIXTURE, RING_DURATION, 3, STATE_UNKNOWN, id="ring_duration_short"
        ),
    ],
)
async def test_parameter_restored(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    entity_id: str,
    stored: float | None,
    state: str,
) -> None:
    """Test that a parameter takes back a valid stored value, else its default."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(entity_id, str(stored)),
                {
                    "native_max_value": None,
                    "native_min_value": None,
                    "native_step": None,
                    "native_unit_of_measurement": None,
                    "native_value": stored,
                },
            )
        ],
    )

    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(entity_id).state == state


@pytest.mark.parametrize("fixture_name", [CHIME_FIXTURE])
async def test_parameter_without_stored_data(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that a parameter stored without its number data takes its default.

    The ring has none and stays unset.
    """
    mock_restore_cache_with_extra_data(hass, [(State(RING_DURATION, "20"), {})])

    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(RING_DURATION).state == STATE_UNKNOWN
    await _set_value(hass, "number.hallway_chime_ring_volume", 7)
    assert hass.states.get("number.hallway_chime_ring_volume").state == "7"


def test_move_step_with_the_presets() -> None:
    """Test that the step of the motor buttons exists with the presets of the catalog."""
    assert [
        description.key
        for description in number.PARAMETERS
        if description.query is catalog.PRESETS
        and description.path is catalog.PRESET_LIST
    ] == ["move_step"]


def test_per_lens() -> None:
    """Test that the numbers written per lens are those read per lens.

    A multi-lens camera answers these reads once per lens, and expects the
    setting of its main lens back in the per-lens form.
    """
    assert (
        {description.key for description in NUMBERS if description.per_lens}
        == {
            description.key
            for description in NUMBERS
            if description.query in catalog.LENS_QUERIES
        }
        == {"motion_detection_digital_sensitivity", "spotlight_intensity"}
    )


@pytest.mark.parametrize("fixture_name", [VALVE_FIXTURE])
@pytest.mark.parametrize(
    ("entity_id", "value", "written"),
    [
        pytest.param(VALVE_OFFSET, -3, {"temp_offset": -3}, id="offset"),
        pytest.param(VALVE_MINIMUM, 10, {"min_control_temp": 10}, id="minimum"),
        pytest.param(VALVE_MAXIMUM, 25, {"max_control_temp": 25}, id="maximum"),
    ],
)
async def test_valve_setting(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    value: int,
    written: JsonObject,
) -> None:
    """Test a setting of a valve, relayed by its hub and read back from its list."""
    valve = fake_device.children[VALVE_ID]
    lists = len(fake_device.requests("get_child_device_list"))

    await _set_value(hass, entity_id, value)

    assert _wire(valve.writes()) == _wire([FakeCall("set_device_info", written)])
    assert len(fake_device.requests("get_child_device_list")) > lists
    assert hass.states.get(entity_id).state == str(value)
    assert hass.states.get(entity_id).attributes[ATTR_UNIT_OF_MEASUREMENT] == (
        UnitOfTemperature.CELSIUS
    )


@pytest.mark.parametrize("fixture_name", [VALVE_FIXTURE])
async def test_set_point_range(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that each end of the set point range stops at the other one."""
    for entity_id in (VALVE_MINIMUM, VALVE_MAXIMUM):
        attributes = hass.states.get(entity_id).attributes
        assert (attributes[ATTR_MIN], attributes[ATTR_MAX]) == (5, 30)
    assert hass.states.get(VALVE_OFFSET).attributes[ATTR_MIN] == -10
    assert hass.states.get(VALVE_OFFSET).attributes[ATTR_MAX] == 10

    await _set_value(hass, VALVE_MINIMUM, 12)
    await _set_value(hass, VALVE_MAXIMUM, 20)

    assert hass.states.get(VALVE_MAXIMUM).attributes[ATTR_MIN] == 12
    assert hass.states.get(VALVE_MINIMUM).attributes[ATTR_MAX] == 20
    with pytest.raises(ServiceValidationError):
        await _set_value(hass, VALVE_MINIMUM, 21)
    assert len(fake_device.children[VALVE_ID].writes()) == 2


@pytest.mark.parametrize("fixture_name", [VALVE_FIXTURE])
async def test_set_point_range_unreported(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a valve that stops reporting an end of its range.

    The other end then stops at the end of the widest range of the valve.
    """
    _list_valve(fake_device, min_control_temp=8, max_control_temp=None)

    await advance(hass, freezer)

    assert hass.states.get(VALVE_MAXIMUM).state == STATE_UNAVAILABLE
    attributes = hass.states.get(VALVE_MINIMUM).attributes
    assert (attributes[ATTR_MIN], attributes[ATTR_MAX]) == (5, 30)
    assert hass.states.get(VALVE_MINIMUM).state == "8"


@pytest.mark.parametrize("fixture_name", [VALVE_FIXTURE])
async def test_valve_in_fahrenheit(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a valve working in Fahrenheit.

    Its ends are shown in the unit of the system and written back in its own,
    its offset is shown as it reports it.
    """
    _list_valve(
        fake_device,
        temp_unit="fahrenheit",
        temp_offset=2,
        min_control_temp=50,
        max_control_temp=86,
    )
    await advance(hass, freezer)

    offset = hass.states.get(VALVE_OFFSET)
    assert offset.state == "2"
    assert offset.attributes[ATTR_UNIT_OF_MEASUREMENT] == UnitOfTemperature.FAHRENHEIT
    minimum = hass.states.get(VALVE_MINIMUM)
    assert float(minimum.state) == 10
    assert minimum.attributes[ATTR_UNIT_OF_MEASUREMENT] == UnitOfTemperature.CELSIUS
    assert (minimum.attributes[ATTR_MIN], minimum.attributes[ATTR_MAX]) == (5, 30)

    await _set_value(hass, VALVE_MINIMUM, 15)

    assert _wire(fake_device.children[VALVE_ID].writes()) == _wire(
        [FakeCall("set_device_info", {"min_control_temp": 59})]
    )


@pytest.mark.parametrize("fixture_name", [VALVE_FIXTURE])
@pytest.mark.parametrize("unit", ["kelvin", None, ["celsius"]])
async def test_valve_unit_unknown(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    freezer: FrozenDateTimeFactory,
    unit: Any,
) -> None:
    """Test that the settings of a valve in an unknown unit are not shown."""
    _list_valve(fake_device, temp_unit=unit)

    await advance(hass, freezer)

    for entity_id in (VALVE_OFFSET, VALVE_MINIMUM, VALVE_MAXIMUM):
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE


@pytest.mark.parametrize("fixture_name", [VALVE_FIXTURE])
async def test_valve_setting_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a setting the valve refuses: the refusal is reported, the value kept."""
    fake_device.children[VALVE_ID].set("set_device_info", -1001)

    with pytest.raises(HomeAssistantError) as raised:
        await _set_value(hass, VALVE_OFFSET, 2)

    assert raised.value.translation_key == "unsupported_setting"
    assert hass.states.get(VALVE_OFFSET).state == "-1"


@pytest.mark.parametrize("fixture_name", [VALVE_FIXTURE])
async def test_valve_setting_applied_despite_failure(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a setting the valve applies, yet reports as failed.

    The hub, read at once, lists the valve with the value written: no error
    is raised and the setting is not sent again.
    """
    valve = fake_device.children[VALVE_ID]
    valve.applies_on_error.add("set_device_info")
    valve.set("set_device_info", -1001)

    await _set_value(hass, VALVE_OFFSET, 2)

    assert valve.writes() == [FakeCall("set_device_info", {"temp_offset": 2})]
    assert hass.states.get(VALVE_OFFSET).state == "2"


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_siren_duration(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the siren duration of a SMART hub is written within its settings.

    The settings are read again right before the write, so that a member the
    hub changed since the latest refresh is not set back.
    """
    assert hass.states.get(HUB_SIREN_DURATION).state == "300"
    fake_device.set(
        "get_alarm_configure",
        {"duration": 300, "type": "Phone Ring", "volume": "low"},
    )

    await _set_value(hass, HUB_SIREN_DURATION, 60)

    assert _wire(fake_device.requests("set_alarm_configure")) == _wire(
        [
            FakeCall(
                "set_alarm_configure",
                {"duration": 60, "type": "Phone Ring", "volume": "low"},
            )
        ]
    )
    assert hass.states.get(HUB_SIREN_DURATION).state == "60"


def test_set_point_limits_disabled_by_default() -> None:
    """Test that the ends of the set point range wait for the user to enable them."""
    assert {
        description.key
        for description in NUMBERS
        if not description.entity_registry_enabled_default
    } == {"minimum_temperature", "maximum_temperature"}


@given(unit=JSON_VALUES, other=JSON_VALUES, end=st.sampled_from([0, 1]))
def test_set_point_limit_of_any_answer(unit: Any, other: Any, end: int) -> None:
    """Test the limit of an end of the set point range for any answer of a hub.

    Without a known unit there is none; otherwise it is the other end while
    the valve reports it as a whole number, else the end of the widest range.
    """
    snapshot = TapoKasaSnapshot(
        info=VALVE_INFO,
        values={catalog.CHILD_ENTRY.key: {"temp_unit": unit, "other": other}},
    )
    limit = number._set_point_limit(end, "other", snapshot)
    widest = {"celsius": (5, 30), "fahrenheit": (41, 86)}

    if not isinstance(unit, str) or unit not in widest:
        assert limit is None
    elif (bound := integer(other)) is not None:
        assert limit == bound
    else:
        assert limit == widest[unit][end]
    assert number._set_point_limit(end, None, snapshot) == (
        widest[unit][end] if isinstance(unit, str) and unit in widest else None
    )


def _set_bound(state: State) -> tuple[str, dict[str, Any]]:
    """Return the action that sets a number to its minimum, or its maximum there."""
    low, high = state.attributes[ATTR_MIN], state.attributes[ATTR_MAX]
    with suppress(ValueError):
        if float(state.state) == low:
            return SERVICE_SET_VALUE, {ATTR_VALUE: high}
    return SERVICE_SET_VALUE, {ATTR_VALUE: low}


@pytest.mark.parametrize(
    "fixture_name", sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)
)
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every number of a setting follows the device, and its outage.

    The numbers that keep a parameter of other actions show the value the
    user set: they only go unavailable with the device.
    """
    await assert_state_follows_device(
        hass,
        freezer,
        init_integration,
        fake_device,
        Platform.NUMBER,
        (number.TapoKasaNumber,),
    )


@pytest.mark.parametrize(
    "fixture_name", sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)
)
async def test_writes(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the writes of every number set to a bound, refused then accepted."""
    await assert_writes(
        hass, init_integration, fake_device, Platform.NUMBER, _set_bound, snapshot
    )


@pytest.mark.parametrize(
    ("key", "setting"),
    [
        ("doorbell_volume", catalog.ALARM_SETTING_VOLUME),
        ("doorbell_duration", catalog.ALARM_SETTING_DURATION),
    ],
)
def test_doorbell_setting_read_where_written(
    key: str, setting: tuple[str, ...]
) -> None:
    """Test that a ringtone setting of a doorbell is read under the member it is written to.

    The chime takes the settings member by member, under the members the
    siren settings of a hub hold them in.
    """
    description = next(description for description in NUMBERS if description.key == key)

    assert (description.query, description.method, description.write_path) == (
        catalog.CHIME_ALARMS,
        catalog.SET_CHIME_ALARM_CONFIG,
        setting,
    )
    assert description.path == (MEMBER, *setting)
