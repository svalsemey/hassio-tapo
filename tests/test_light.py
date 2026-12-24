"""Tests of the light platform of the Tapo / Kasa integration."""

from typing import Any, Final

from custom_components.tapo_kasa.client import JsonObject, catalog
from custom_components.tapo_kasa.const import DOMAIN
from custom_components.tapo_kasa.coordinator import TapoKasaConfigEntry
from custom_components.tapo_kasa.light import TapoKasaLight
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_SUPPORTED_COLOR_MODES,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
)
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
from homeassistant.helpers.entity_component import DATA_INSTANCES

from .conftest import (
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
from .fake_device import LENSED_FIXTURES, FakeCall, FakeDevice
from .platform_layers import assert_state_follows_device, assert_writes

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Lights of the camera that has every lamp.
SPOTLIGHT: Final = "light.living_room_camera_spotlight"
FORCED_SPOTLIGHT: Final = "light.living_room_camera_forced_spotlight"
FLOODLIGHT: Final = "light.living_room_camera_floodlight"
NIGHT_LIGHT: Final = "light.living_room_camera_night_light"

# Spotlight of the camera paired with the hub, and of the minimal camera.
CHILD_SPOTLIGHT: Final = "light.garden_camera_spotlight"
WORKSHOP_SPOTLIGHT: Final = "light.workshop_camera_spotlight"

# Request that inverts the white lamp.
REVERSE: Final = FakeCall(
    "reverseWhitelampStatus", {"image": {"reverse_wtl_status": ["null"]}}
)

# Answers of the white lamp status read, lamp out and lamp lit.
LAMP_OUT: Final = {"status": 0, "rest_time": 0}
LAMP_LIT: Final = {"status": 1, "rest_time": 120}

# Camera reached directly that has no lamp.
LAMPLESS_CAMERA: Final = "camera_c100"

# Fixtures of the devices without a lamp: those without a lens, the hubs
# without a camera paired with them, and the camera that has no lamp.
WITHOUT_ENTITIES: Final = frozenset(
    name
    for name in fixtures_to_set_up()
    if name not in LENSED_FIXTURES or name == LAMPLESS_CAMERA
)


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the light platform."""
    return [Platform.LIGHT]


def _merged(base: Any, change: Any) -> Any:
    """Return an answer with the members of a change replaced, at any depth."""
    if not isinstance(base, dict) or not isinstance(change, dict):
        return change
    return base | {key: _merged(base.get(key), value) for key, value in change.items()}


def _answer_after(
    device: FakeDevice, write: str, read: str, change: JsonObject
) -> None:
    """Make a device answer a read differently once it accepted a write."""

    def store(_params: Any) -> int:
        """Accept the write and change what the read answers."""
        device.set(read, _merged(device.responses[read], change))
        return 0

    device.set(write, store)


async def _turn(hass: HomeAssistant, service: str, entity_id: str, **data: Any) -> None:
    """Call a light service on one light and wait for it."""
    await hass.services.async_call(
        LIGHT_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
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
    """Test the lights of cameras, of doorbells and of hubs with their cameras."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize("fixture_name", sorted(WITHOUT_ENTITIES))
async def test_no_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that a device without a lamp gets no light."""
    assert not er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
    assert not hass.states.async_entity_ids(LIGHT_DOMAIN)


@pytest.mark.usefixtures("init_integration")
async def test_spotlight_turn_on(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test that the white lamp is read again, then inverted when it is out."""
    _answer_after(fake_device, REVERSE.method, "getWhitelampStatus", LAMP_LIT)
    assert hass.states.get(SPOTLIGHT).state == STATE_OFF
    fake_device.calls.clear()

    await _turn(hass, SERVICE_TURN_ON, SPOTLIGHT)

    assert fake_device.writes() == [REVERSE]
    assert [
        call.method
        for call in fake_device.calls
        if call.method in ("getWhitelampStatus", REVERSE.method)
    ] == ["getWhitelampStatus", REVERSE.method, "getWhitelampStatus"]
    assert hass.states.get(SPOTLIGHT).state == STATE_ON


async def test_spotlight_turn_off(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a lit white lamp is inverted to put it out."""
    fake_device.set("getWhitelampStatus", LAMP_LIT)
    await setup_integration(hass, mock_config_entry)
    _answer_after(fake_device, REVERSE.method, "getWhitelampStatus", LAMP_OUT)
    assert hass.states.get(SPOTLIGHT).state == STATE_ON

    await _turn(hass, SERVICE_TURN_OFF, SPOTLIGHT)

    assert fake_device.writes() == [REVERSE]
    assert hass.states.get(SPOTLIGHT).state == STATE_OFF


@pytest.mark.usefixtures("init_integration")
async def test_spotlight_already_lit(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test that a white lamp lit since the last read is not inverted again.

    The device is read again all the same, so that the light shows the lamp
    lit.
    """
    fake_device.set("getWhitelampStatus", LAMP_LIT)
    assert hass.states.get(SPOTLIGHT).state == STATE_OFF

    await _turn(hass, SERVICE_TURN_ON, SPOTLIGHT)

    assert not fake_device.writes()
    assert hass.states.get(SPOTLIGHT).state == STATE_ON


@pytest.mark.parametrize("service", [SERVICE_TURN_ON, SERVICE_TURN_OFF])
@pytest.mark.usefixtures("init_integration")
async def test_spotlight_state_unknown(
    hass: HomeAssistant, fake_device: FakeDevice, service: str
) -> None:
    """Test that a white lamp the device no longer reports is not inverted.

    The device is read again all the same, so that the light shows it does
    not know the lamp.
    """
    fake_device.set("getWhitelampStatus", {"rest_time": 0})

    await _turn(hass, service, SPOTLIGHT)

    assert not fake_device.writes()
    assert hass.states.get(SPOTLIGHT).state == STATE_UNAVAILABLE


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("init_integration")
async def test_spotlight_of_hub_camera(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test that the white lamp of a camera paired with a hub is switched through it."""
    child = fake_device.children[HUB_CAMERA_ID]
    _answer_after(child, REVERSE.method, "getWhitelampStatus", LAMP_LIT)

    await _turn(hass, SERVICE_TURN_ON, CHILD_SPOTLIGHT)

    assert child.writes() == [REVERSE]
    assert not fake_device.writes()
    assert hass.states.get(CHILD_SPOTLIGHT).state == STATE_ON


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_spotlight_of_unreachable_hub_camera(
    hass: HomeAssistant, init_integration: TapoKasaConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the white lamp of a camera the hub cannot reach is not inverted."""
    child = fake_device.children[HUB_CAMERA_ID]
    init_integration.runtime_data.coordinators[HUB_CAMERA_ID].device.online = False
    light = hass.data[DATA_INSTANCES][LIGHT_DOMAIN].get_entity(CHILD_SPOTLIGHT)

    with pytest.raises(HomeAssistantError) as raised:
        await light.async_turn_on()

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "child_offline"
    assert not child.requests(REVERSE.method)


@pytest.mark.usefixtures("init_integration")
async def test_spotlight_refused(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test the translated error of an inversion the device refuses."""
    fake_device.set(REVERSE.method, REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _turn(hass, SERVICE_TURN_ON, SPOTLIGHT)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": REVERSE.method}
    assert hass.states.get(SPOTLIGHT).state == STATE_OFF


async def test_unavailable_while_not_reported(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a light whose read stops answering is unavailable until it answers.

    The light keeps the last state read until the read is given up.
    """
    fake_device.set("getWhitelampStatus", NO_SUCH_METHOD)
    await advance(hass, freezer)
    assert hass.states.get(SPOTLIGHT).state == STATE_OFF

    await give_up(
        hass, freezer, init_integration.runtime_data.device, catalog.WHITE_LAMP_STATUS
    )
    assert hass.states.get(SPOTLIGHT).state == STATE_UNAVAILABLE
    assert hass.states.get(FORCED_SPOTLIGHT).state == STATE_OFF

    fake_device.set("getWhitelampStatus", LAMP_LIT)
    await advance(hass, freezer, GIVEN_UP_RETRY)
    assert hass.states.get(SPOTLIGHT).state == STATE_ON


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "service", "write", "change", "state"),
    [
        pytest.param(
            "doorbell_d225",
            "light.front_door_forced_spotlight",
            SERVICE_TURN_ON,
            FakeCall("setLdc", {"image": {"switch": {"force_wtl_state": "on"}}}),
            {"image": {"switch": {"force_wtl_state": "on"}}},
            STATE_ON,
            id="single_lens_on",
        ),
        pytest.param(
            "camera_c225",
            FORCED_SPOTLIGHT,
            SERVICE_TURN_OFF,
            FakeCall("setLdc", {"image": {"switch": {"force_wtl_state": "off"}}}),
            {"image": {"switch": {"force_wtl_state": "off"}}},
            STATE_OFF,
            id="single_lens_off",
        ),
        pytest.param(
            "camera_c246d",
            "light.driveway_camera_forced_spotlight",
            SERVICE_TURN_ON,
            FakeCall(
                "setLdc",
                {
                    "image": {
                        "chn_id": [1],
                        "switch_chn": {"1": {"force_wtl_state": "on"}},
                    }
                },
            ),
            {"image": {"switch_chn": {"1": {"force_wtl_state": "on"}}}},
            STATE_ON,
            id="main_lens_on",
        ),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_forced_spotlight(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    entity_id: str,
    service: str,
    write: FakeCall,
    change: JsonObject,
    state: str,
) -> None:
    """Test that the white lamp is forced on or released, whatever its state."""
    _answer_after(fake_device, write.method, "getLdc", change)

    await _turn(hass, service, entity_id)

    assert fake_device.writes() == [write]
    assert hass.states.get(entity_id).state == state


@pytest.mark.parametrize("fixture_name", ["camera_c246d"])
async def test_forced_spotlight_without_lens_1(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a camera that does not list lens 1 is written for its first lens."""
    fake_device.set(
        "getAllChnInfo",
        {"system": {"chn_info": [{"chn_id": 2}, {"chn_id": 3}]}},
    )
    await setup_integration(hass, mock_config_entry)

    await _turn(hass, SERVICE_TURN_ON, "light.driveway_camera_forced_spotlight")

    assert fake_device.writes() == [
        FakeCall(
            "setLdc",
            {"image": {"chn_id": [2], "switch_chn": {"2": {"force_wtl_state": "on"}}}},
        )
    ]


async def test_floodlight_turn_on_at_brightness(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the intensity is written first, then the floodlight lit.

    The device is read again once, after both requests.
    """
    _answer_after(
        fake_device,
        "setFloodlightConfig",
        "getFloodlightConfig",
        {"floodlight": {"config": {"intensity_level": "4"}}},
    )
    _answer_after(
        fake_device, "manualFloodlightOp", "getFloodlightStatus", {"status": 1}
    )
    state = hass.states.get(FLOODLIGHT)
    assert state.state == STATE_OFF
    reads = len(fake_device.requests("getFloodlightStatus"))

    await _turn(hass, SERVICE_TURN_ON, FLOODLIGHT, **{ATTR_BRIGHTNESS: 204})

    assert fake_device.writes() == [
        FakeCall(
            "setFloodlightConfig", {"floodlight": {"config": {"intensity_level": "4"}}}
        ),
        FakeCall(
            "manualFloodlightOp",
            {"floodlight": {"manual_floodlight_op": {"action": "start"}}},
        ),
    ]
    assert len(fake_device.requests("getFloodlightStatus")) == reads + 1
    state = hass.states.get(FLOODLIGHT)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_BRIGHTNESS] == 204


@pytest.mark.parametrize(
    ("status", "data", "writes"),
    [
        pytest.param(
            0,
            {ATTR_BRIGHTNESS: 153},
            [
                FakeCall(
                    "manualFloodlightOp",
                    {"floodlight": {"manual_floodlight_op": {"action": "start"}}},
                )
            ],
            id="same_level_out",
        ),
        pytest.param(1, {ATTR_BRIGHTNESS: 153}, [], id="same_level_lit"),
        pytest.param(1, {}, [], id="lit"),
        pytest.param(
            1,
            {ATTR_BRIGHTNESS: 51},
            [
                FakeCall(
                    "setFloodlightConfig",
                    {"floodlight": {"config": {"intensity_level": "1"}}},
                )
            ],
            id="new_level_lit",
        ),
    ],
)
async def test_floodlight_sends_only_changes(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    status: int,
    data: dict[str, Any],
    writes: list[FakeCall],
) -> None:
    """Test that a lit floodlight is not lit again and an unchanged level not written."""
    fake_device.set("getFloodlightStatus", {"status": status, "rest_time": 0})
    await setup_integration(hass, mock_config_entry)

    await _turn(hass, SERVICE_TURN_ON, FLOODLIGHT, **data)

    assert fake_device.writes() == writes


async def test_floodlight_turn_off(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the floodlight is put out even when it reads out already."""
    await _turn(hass, SERVICE_TURN_OFF, FLOODLIGHT)

    assert fake_device.writes() == [
        FakeCall(
            "manualFloodlightOp",
            {"floodlight": {"manual_floodlight_op": {"action": "stop"}}},
        )
    ]
    assert hass.states.get(FLOODLIGHT).state == STATE_OFF


async def test_floodlight_without_level(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a floodlight whose intensity stops answering: it is still switched.

    The intensity is gone once its read is given up.
    """
    fake_device.set("getFloodlightConfig", NO_SUCH_METHOD)
    await give_up(
        hass, freezer, init_integration.runtime_data.device, catalog.FLOODLIGHT_CONFIG
    )
    assert hass.states.get(FLOODLIGHT).state == STATE_OFF
    _answer_after(
        fake_device, "manualFloodlightOp", "getFloodlightStatus", {"status": 1}
    )

    await _turn(hass, SERVICE_TURN_ON, FLOODLIGHT, **{ATTR_BRIGHTNESS: 255})

    assert fake_device.writes() == [
        FakeCall(
            "manualFloodlightOp",
            {"floodlight": {"manual_floodlight_op": {"action": "start"}}},
        )
    ]
    state = hass.states.get(FLOODLIGHT)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_BRIGHTNESS] is None


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
async def test_floodlight_brightness_round_trip(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    level: int,
) -> None:
    """Test that each level reads as a brightness that writes the same level back."""
    fake_device.set("getFloodlightStatus", {"status": 1, "rest_time": 0})
    fake_device.set(
        "getFloodlightConfig",
        _merged(
            fake_device.responses["getFloodlightConfig"],
            {"floodlight": {"config": {"intensity_level": str(level)}}},
        ),
    )
    await setup_integration(hass, mock_config_entry)
    assert (brightness := hass.states.get(FLOODLIGHT).attributes[ATTR_BRIGHTNESS]) == (
        51 * level
    )

    await _turn(hass, SERVICE_TURN_ON, FLOODLIGHT, **{ATTR_BRIGHTNESS: brightness})

    assert not fake_device.writes()


@pytest.mark.parametrize(
    ("intensity", "brightness"),
    [
        pytest.param(50, 128, id="half"),
        pytest.param("40", 102, id="digits"),
        pytest.param(0, 1, id="zero"),
    ],
)
async def test_night_light_brightness(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    intensity: Any,
    brightness: int,
) -> None:
    """Test the brightness of a lit night light, at least 1 for an intensity of 0."""
    fake_device.set("getNightlightStatus", {"state": "on", "intensity": intensity})
    await setup_integration(hass, mock_config_entry)

    state = hass.states.get(NIGHT_LIGHT)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_BRIGHTNESS] == brightness


@pytest.mark.usefixtures("init_integration")
async def test_floodlight_level_refused(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test that a floodlight is not lit once the device refused its intensity."""
    fake_device.set("setFloodlightConfig", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _turn(hass, SERVICE_TURN_ON, FLOODLIGHT, **{ATTR_BRIGHTNESS: 255})

    assert raised.value.translation_key == "invalid_params"
    assert fake_device.writes() == [
        FakeCall(
            "setFloodlightConfig", {"floodlight": {"config": {"intensity_level": "5"}}}
        )
    ]
    assert hass.states.get(FLOODLIGHT).state == STATE_OFF


async def test_night_light(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the night light intensity is written as a number, then the light lit."""
    _answer_after(
        fake_device, "setNightlightConfig", "getNightlightStatus", {"intensity": 40}
    )
    _answer_after(
        fake_device, "manualNightlightOp", "getNightlightStatus", {"state": "on"}
    )
    assert hass.states.get(NIGHT_LIGHT).state == STATE_OFF

    await _turn(hass, SERVICE_TURN_ON, NIGHT_LIGHT, **{ATTR_BRIGHTNESS: 102})

    assert fake_device.writes() == [
        FakeCall("setNightlightConfig", {"nightlight": {"config": {"intensity": 40}}}),
        FakeCall(
            "manualNightlightOp",
            {"nightlight": {"manual_nightlight_op": {"state": "on"}}},
        ),
    ]
    state = hass.states.get(NIGHT_LIGHT)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_BRIGHTNESS] == 102

    fake_device.calls.clear()
    _answer_after(
        fake_device, "manualNightlightOp", "getNightlightStatus", {"state": "off"}
    )
    await _turn(hass, SERVICE_TURN_OFF, NIGHT_LIGHT)

    assert fake_device.writes() == [
        FakeCall(
            "manualNightlightOp",
            {"nightlight": {"manual_nightlight_op": {"state": "off"}}},
        )
    ]
    assert hass.states.get(NIGHT_LIGHT).state == STATE_OFF


@pytest.mark.parametrize(
    ("method", "answer", "entity_id", "exists"),
    [
        pytest.param(
            "getFloodlightCapability",
            {
                "floodlight": {
                    "capability": {"intensity_level_max": "3", "min_intensity": "3"}
                }
            },
            FLOODLIGHT,
            False,
            id="floodlight_flat_range",
        ),
        pytest.param(
            "getFloodlightCapability",
            {"floodlight": {"capability": {"min_intensity": "1"}}},
            FLOODLIGHT,
            False,
            id="floodlight_without_maximum",
        ),
        pytest.param(
            "getFloodlightConfig",
            {"floodlight": {"config": {"intensity_level": "high"}}},
            FLOODLIGHT,
            False,
            id="floodlight_level_not_a_number",
        ),
        pytest.param(
            "getFloodlightConfig",
            {"floodlight": {"config": {"intensity_level": "9"}}},
            FLOODLIGHT,
            False,
            id="floodlight_level_beyond_range",
        ),
        pytest.param(
            "getNightlightStatus",
            {"state": "auto", "intensity": 50},
            NIGHT_LIGHT,
            False,
            id="night_light_unknown_state",
        ),
        pytest.param(
            "getNightlightStatus",
            {"state": "off", "intensity": 150},
            NIGHT_LIGHT,
            False,
            id="night_light_intensity_beyond_range",
        ),
        pytest.param(
            "getNightlightStatus",
            {"state": "off", "intensity": True},
            NIGHT_LIGHT,
            False,
            id="night_light_intensity_flag",
        ),
        pytest.param(
            "getNightlightStatus",
            {"state": "on", "intensity": "40"},
            NIGHT_LIGHT,
            True,
            id="night_light_intensity_digits",
        ),
        pytest.param(
            "getLdc",
            {"image": {"switch": {"force_wtl_state": "auto"}}},
            FORCED_SPOTLIGHT,
            False,
            id="forced_spotlight_unknown_state",
        ),
    ],
)
async def test_existence_needs_usable_values(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    method: str,
    answer: JsonObject,
    entity_id: str,
    exists: bool,
) -> None:
    """Test that a light exists only for a state and a level it can show."""
    fake_device.set(method, answer)
    await setup_integration(hass, mock_config_entry)

    assert (hass.states.get(entity_id) is not None) is exists
    assert hass.states.get(SPOTLIGHT) is not None


@pytest.mark.parametrize("fixture_name", [LAMPLESS_CAMERA])
@pytest.mark.parametrize(
    ("lamps", "components", "exists"),
    [
        pytest.param(["infrared_lamp", "white_lamp"], [], True, id="white_lamp"),
        pytest.param(
            ["infrared_lamp", "white_lamp"],
            [{"name": "floodlight", "version": 1}],
            False,
            id="floodlight_camera",
        ),
        pytest.param(["infrared_lamp"], [], False, id="infrared_only"),
        pytest.param("white_lamp", [], False, id="not_a_list"),
    ],
)
async def test_white_lamp_without_component(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    lamps: Any,
    components: list[JsonObject],
    exists: bool,
) -> None:
    """Test a white lamp the night vision capability lists, without its component."""
    fake_device.set(
        "getNightVisionCapability",
        {"image_capability": {"supplement_lamp": {"supplement_lamp_type": lamps}}},
    )
    listed = fake_device.responses["getAppComponentList"]
    fake_device.set(
        "getAppComponentList",
        _merged(
            listed,
            {
                "app_component": {
                    "app_component_list": [
                        *listed["app_component"]["app_component_list"],
                        *components,
                    ]
                }
            },
        ),
    )
    await setup_integration(hass, mock_config_entry)

    assert (hass.states.get(WORKSHOP_SPOTLIGHT) is not None) is exists


@pytest.mark.parametrize(
    "fixture_name", sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)
)
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every light follows its lamp and its level, and its outage."""
    await assert_state_follows_device(
        hass, freezer, init_integration, fake_device, Platform.LIGHT, (TapoKasaLight,)
    )


def _toggle(state: State) -> tuple[str, dict[str, Any]]:
    """Return the action that turns a light the other way.

    A light with a brightness is lit at the lowest one, so that its level
    is written before the lamp is switched, unless it already reads there.
    """
    if state.state == STATE_ON:
        return SERVICE_TURN_OFF, {}
    return SERVICE_TURN_ON, (
        {ATTR_BRIGHTNESS: 1}
        if ColorMode.BRIGHTNESS in state.attributes[ATTR_SUPPORTED_COLOR_MODES]
        else {}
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
    """Test the writes of every light turned the other way, refused then accepted."""
    await assert_writes(
        hass,
        init_integration,
        fake_device,
        Platform.LIGHT,
        _toggle,
        snapshot,
        (TapoKasaLight,),
    )
