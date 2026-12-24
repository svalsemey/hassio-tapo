"""Tests of the climate platform of the Tapo / Kasa integration."""

import json
import logging
from math import inf, nan
from typing import Any, Final

from custom_components.tapo_kasa.client import JsonObject, catalog
from custom_components.tapo_kasa.climate import (
    TapoKasaClimate,
    setpoint,
    valve_action,
    valve_mode,
)
from custom_components.tapo_kasa.const import DOMAIN, HUB_UPDATE_INTERVAL
from custom_components.tapo_kasa.coordinator import TapoKasaConfigEntry
from freezegun.api import FrozenDateTimeFactory
from hypothesis import example, given, strategies as st
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.climate import (
    DOMAIN as CLIMATE_DOMAIN,
    ClimateEntityCapabilityAttribute,
    ClimateEntityStateAttribute,
    ClimateService,
    ClimateServiceArgument,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .conftest import (
    ENTITY_LOGGER,
    advance,
    fixtures_to_set_up,
    setup_integration,
    unexpected_warnings,
)
from .fake_device import FakeCall, FakeDevice, fixtures_with_child
from .platform_layers import assert_state_follows_device, assert_writes
from .strategies import FINITE_VALUES

# Fixtures of a hub with a radiator valve, and of every other device.
VALVE_FIXTURES: Final = fixtures_with_child("subg.trv")
WITHOUT_VALVES: Final = [
    name for name in fixtures_to_set_up() if name not in VALVE_FIXTURES
]

# Hub with two KE100 valves that heat, and a KE110 valve that measures the
# humidity and moves its target by half degrees.
VALVE_HUB: Final = "hub_kh100"
KIDS_ID: Final = "FD9F2291C3F79D6A95D0F1140A3C1CA6EA95E443"
KIDS: Final = "climate.kids_radiator"
BATHROOM_ID: Final = "89AB3720A22E6035199777DA819185107D58DDE0"
BATHROOM: Final = "climate.bathroom_radiator"

# Hub with a KE100 valve in frost protection, among sensors.
FROST_HUB: Final = "hub_h100"
OFFICE_ID: Final = "CA3A378B34133FB9F54AEAA4179F955841EA9E57"
OFFICE: Final = "climate.office_radiator"

# Hub with a KE100 valve whose target moves by half degrees and that reports
# a humidity of 0 without measuring it.
ATTIC_HUB: Final = "hub_kh100_klap"
ATTIC: Final = "climate.attic_radiator"

# Every state a valve is known to list.
KNOWN_STATES: Final = (
    "heating",
    "shutdown",
    "low_battery",
    "progress_calibration",
    "hold_on",
    "device_error",
)

# Entries a hub may list a valve with, as far as its mode and action go.
VALVE_ENTRIES: Final = st.fixed_dictionaries(
    {},
    optional={
        "trv_states": st.lists(
            st.sampled_from((*KNOWN_STATES, "window_open")) | FINITE_VALUES, max_size=6
        )
        | FINITE_VALUES,
        "frost_protection_on": st.booleans() | FINITE_VALUES,
    },
)


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the climate platform."""
    return [Platform.CLIMATE]


@pytest.fixture(name="fixture_name")
def fixture_name_fixture() -> str:
    """Load the hub with three valves unless a test names another fixture."""
    return VALVE_HUB


def _state(hass: HomeAssistant, entity_id: str = KIDS) -> State:
    """Return the state of an entity that exists."""
    assert (state := hass.states.get(entity_id)) is not None
    return state


def _states(hass: HomeAssistant) -> dict[str, tuple[str, dict[str, Any]]]:
    """Return the state and attributes of every thermostat."""
    return {
        state.entity_id: (state.state, dict(state.attributes))
        for state in hass.states.async_all(CLIMATE_DOMAIN)
    }


def _wire(calls: list[FakeCall]) -> list[str]:
    """Return calls as the JSON text they travel as, to tell 22 from 22.0."""
    return [json.dumps(call, sort_keys=True) for call in calls]


def _written(params: JsonObject) -> list[str]:
    """Return the JSON text of a single write of the settings of a valve."""
    return _wire([FakeCall("set_device_info", params)])


def _relayed_writes(hub: FakeDevice) -> int:
    """Return how many writes of settings the hub was asked to relay."""
    return sum(
        "control_child" in (text := json.dumps(request)) and "set_device_info" in text
        for request in hub.wire
    )


def _list_reads(hub: FakeDevice) -> int:
    """Return how many times the hub was asked for its list of children."""
    return len(hub.requests("get_child_device_list"))


async def _relisted(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hub: FakeDevice,
    child_id: str = KIDS_ID,
    *,
    dropped: tuple[str, ...] = (),
    **changes: Any,
) -> None:
    """Change the entry the hub lists a valve with, then let the hub list it."""
    hub._relist(
        child_id,
        lambda entry: (
            {key: value for key, value in entry.items() if key not in dropped} | changes
        ),
    )
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)


async def _call(
    hass: HomeAssistant, service: str, entity_id: str = KIDS, **data: Any
) -> None:
    """Call a climate action on a thermostat and wait for it."""
    await hass.services.async_call(
        CLIMATE_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


@pytest.mark.parametrize("fixture_name", VALVE_FIXTURES)
async def test_entities(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    init_integration: TapoKasaConfigEntry,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the thermostat of every valve, on the device of the valve.

    Each valve is a device reached through its hub, nothing is logged at
    warning level or above, and a hub that lists the same valves again
    changes nothing.
    """
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)

    root = next(iter(init_integration.runtime_data.coordinators.values()))
    assert (hub := root.async_device_entry()) is not None
    entries = er.async_entries_for_config_entry(
        entity_registry, init_integration.entry_id
    )
    assert entries
    for entity_entry in entries:
        assert entity_entry.device_id is not None
        assert (device := device_registry.async_get(entity_entry.device_id))
        assert device.via_device_id == hub.id

    before = _states(hass)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    await advance(hass, freezer)
    assert _states(hass) == before
    assert not unexpected_warnings(caplog)


@pytest.mark.parametrize("fixture_name", WITHOUT_VALVES)
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_no_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that a device without a valve gets no thermostat, enabled or not."""
    assert init_integration.state is ConfigEntryState.LOADED
    assert not er.async_entries_for_config_entry(
        entity_registry, init_integration.entry_id
    )
    assert not hass.states.async_entity_ids(CLIMATE_DOMAIN)


@pytest.mark.parametrize("fixture_name", VALVE_FIXTURES)
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every thermostat follows the entry of its valve, and its outage."""
    await assert_state_follows_device(
        hass,
        freezer,
        init_integration,
        fake_device,
        Platform.CLIMATE,
        (TapoKasaClimate,),
    )


def _set_bound(state: State) -> tuple[str, dict[str, Any]]:
    """Return the action that sets a target to its lowest bound, or its highest there."""
    low, high = (
        state.attributes[ClimateEntityCapabilityAttribute.MIN_TEMP],
        state.attributes[ClimateEntityCapabilityAttribute.MAX_TEMP],
    )
    return ClimateService.SET_TEMPERATURE, {
        ClimateServiceArgument.TEMPERATURE: high
        if state.attributes.get(ClimateEntityStateAttribute.TARGET_TEMPERATURE) == low
        else low
    }


@pytest.mark.parametrize("fixture_name", VALVE_FIXTURES)
async def test_writes(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the writes of every thermostat set to a bound, refused then accepted.

    The writes are relayed to the valve by its hub, whose list is read again.
    """
    await assert_writes(
        hass,
        init_integration,
        fake_device,
        Platform.CLIMATE,
        _set_bound,
        snapshot,
        (TapoKasaClimate,),
    )


async def test_listens_to_hub_entry(init_integration: TapoKasaConfigEntry) -> None:
    """Test that a thermostat listens to the entry the hub lists its valve with."""
    coordinator = init_integration.runtime_data.coordinators[KIDS_ID]
    assert catalog.CHILD_ENTRY in set(coordinator.async_contexts())


@pytest.mark.parametrize(
    ("changes", "dropped", "mode", "action"),
    [
        pytest.param(
            {"trv_states": [], "frost_protection_on": False},
            (),
            HVACMode.HEAT,
            HVACAction.IDLE,
            id="idle",
        ),
        pytest.param({}, (), HVACMode.HEAT, HVACAction.HEATING, id="heating"),
        pytest.param(
            {"trv_states": [], "frost_protection_on": True},
            (),
            HVACMode.OFF,
            HVACAction.OFF,
            id="frost_protection",
        ),
        pytest.param(
            {"frost_protection_on": True},
            (),
            HVACMode.OFF,
            HVACAction.HEATING,
            id="frost_protection_heating",
        ),
        pytest.param(
            {"trv_states": ["shutdown"]},
            (),
            HVACMode.OFF,
            HVACAction.OFF,
            id="summer_mode",
        ),
        pytest.param(
            {"trv_states": ["shutdown", "heating"]},
            (),
            HVACMode.OFF,
            HVACAction.HEATING,
            id="summer_mode_heating",
        ),
        pytest.param(
            {"trv_states": ["low_battery"]},
            (),
            HVACMode.HEAT,
            HVACAction.IDLE,
            id="low_battery",
        ),
        pytest.param(
            {"trv_states": ["progress_calibration"]},
            (),
            HVACMode.HEAT,
            HVACAction.IDLE,
            id="calibration",
        ),
        pytest.param(
            {"trv_states": ["hold_on"]},
            (),
            HVACMode.HEAT,
            HVACAction.IDLE,
            id="held_target",
        ),
        pytest.param(
            {"trv_states": ["device_error"]},
            (),
            HVACMode.HEAT,
            HVACAction.IDLE,
            id="device_error",
        ),
        pytest.param(
            {"trv_states": list(KNOWN_STATES)},
            (),
            HVACMode.OFF,
            HVACAction.HEATING,
            id="every_state",
        ),
        pytest.param(
            {"trv_states": ["window_open"]},
            (),
            HVACMode.HEAT,
            HVACAction.IDLE,
            id="unknown_state",
        ),
        pytest.param(
            {"trv_states": [7, None, {"heating": True}, "heating"]},
            (),
            HVACMode.HEAT,
            HVACAction.HEATING,
            id="states_not_all_text",
        ),
        pytest.param(
            {"trv_states": "heating"},
            (),
            HVACMode.HEAT,
            None,
            id="states_not_a_list",
        ),
        pytest.param({}, ("trv_states",), HVACMode.HEAT, None, id="states_missing"),
        pytest.param(
            {"trv_states": []},
            ("frost_protection_on",),
            None,
            HVACAction.IDLE,
            id="frost_protection_missing",
        ),
        pytest.param(
            {"trv_states": [], "frost_protection_on": 1},
            (),
            None,
            HVACAction.IDLE,
            id="frost_protection_not_boolean",
        ),
        pytest.param(
            {"trv_states": ["shutdown"], "frost_protection_on": "on"},
            (),
            HVACMode.OFF,
            HVACAction.OFF,
            id="summer_mode_frost_protection_not_boolean",
        ),
    ],
)
async def test_mode_and_action(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    changes: JsonObject,
    dropped: tuple[str, ...],
    mode: HVACMode | None,
    action: HVACAction | None,
) -> None:
    """Test the mode and action of a valve for every state it may list.

    No state makes the thermostat unavailable.
    """
    await _relisted(hass, freezer, fake_device, dropped=dropped, **changes)

    state = _state(hass)
    assert state.state == (STATE_UNKNOWN if mode is None else mode)
    assert state.attributes.get(ClimateEntityStateAttribute.HVAC_ACTION) == action


async def test_unknown_states_logged_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that each state unknown here is logged once, at debug level.

    A state is logged in a form that tells its type and cut to the length of
    a line, and several states listed at once are logged in order.
    """
    caplog.set_level(logging.DEBUG, logger=ENTITY_LOGGER)

    await _relisted(hass, freezer, fake_device, trv_states=["window_open", "heating"])
    await _relisted(hass, freezer, fake_device, trv_states=["window_open"])
    await _relisted(hass, freezer, fake_device, trv_states=["boost", "window_open"])
    await _relisted(hass, freezer, fake_device, trv_states=[7, "7"])
    await _relisted(hass, freezer, fake_device, trv_states=["w" * 100, "a" * 100])
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert [
        (record.levelno, record.getMessage())
        for record in caplog.records
        if record.name == ENTITY_LOGGER and "valve state" in record.getMessage()
    ] == [
        (logging.DEBUG, f"Unknown valve state reported, ignored: {shown}")
        for shown in (
            "'window_open'",
            "'boost'",
            "7",
            "'7'",
            "'" + "w" * 39,
            "'" + "a" * 39,
        )
    ]


async def test_fahrenheit(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a valve set to Fahrenheit, read and written in that unit."""
    await _relisted(
        hass,
        freezer,
        fake_device,
        temp_unit="fahrenheit",
        current_temp=64.4,
        target_temp=70,
        min_control_temp=41,
        max_control_temp=86,
    )

    state = _state(hass)
    assert state.attributes[ClimateEntityStateAttribute.CURRENT_TEMPERATURE] == 18.0
    assert state.attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == 21.1
    assert state.attributes[ClimateEntityCapabilityAttribute.MIN_TEMP] == 5.0
    assert state.attributes[ClimateEntityCapabilityAttribute.MAX_TEMP] == 30.0

    await _call(
        hass, ClimateService.SET_TEMPERATURE, **{ClimateServiceArgument.TEMPERATURE: 23}
    )

    assert _wire(fake_device.children[KIDS_ID].writes()) == _written(
        {"target_temp": 73.0}
    )
    assert (
        _state(hass).attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == 22.8
    )


@pytest.mark.parametrize(
    ("reading", "shown"),
    [
        (18.2, 18.2),
        (-3.5, -3.5),
        (21, 21),
        ("warm", None),
        (True, None),
        (nan, None),
        pytest.param(10**400, None, id="beyond_float"),
    ],
)
async def test_current_temperature(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    reading: Any,
    shown: float | None,
) -> None:
    """Test the measured temperature, shown to the tenth, and readings that are none.

    An integer too large for a float, which the JSON parser takes, is no
    reading either.
    """
    await _relisted(hass, freezer, fake_device, current_temp=reading)

    state = _state(hass)
    assert state.state == HVACMode.HEAT
    assert state.attributes[ClimateEntityStateAttribute.CURRENT_TEMPERATURE] == shown


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "step", "humidity"),
    [
        (VALVE_HUB, KIDS, 1.0, None),
        (VALVE_HUB, BATHROOM, 0.5, 46),
        (ATTIC_HUB, ATTIC, 0.5, None),
    ],
)
async def test_step_and_humidity(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_id: str,
    step: float,
    humidity: int | None,
) -> None:
    """Test the step of the target, and the humidity of a valve that measures it.

    A valve without a humidity sensor may report a humidity of 0, which is
    not shown.
    """
    state = _state(hass, entity_id)
    assert state.attributes[ClimateEntityCapabilityAttribute.TARGET_TEMP_STEP] == step
    assert state.attributes.get(ClimateEntityStateAttribute.CURRENT_HUMIDITY) == (
        humidity
    )


@pytest.mark.parametrize(
    ("changes", "dropped"),
    [
        pytest.param({"temp_unit": "kelvin"}, (), id="unknown_unit"),
        pytest.param({}, ("temp_unit",), id="no_unit"),
        pytest.param({"min_control_temp": "5"}, (), id="lowest_as_text"),
        pytest.param({"max_control_temp": True}, (), id="highest_as_boolean"),
        pytest.param({"min_control_temp": inf}, (), id="lowest_infinite"),
        pytest.param({"max_control_temp": 10**400}, (), id="highest_beyond_float"),
        pytest.param({}, ("max_control_temp",), id="no_highest"),
        pytest.param({}, ("target_temp",), id="no_target"),
    ],
)
async def test_unusable_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    changes: JsonObject,
    dropped: tuple[str, ...],
) -> None:
    """Test a valve listed without its unit, the bounds of its target or its target.

    The thermostat is unavailable until the hub lists them again, and then
    shows what it showed before.
    """
    before = _state(hass)
    entry = next(
        entry
        for entry in fake_device.responses["get_child_device_list"]["child_device_list"]
        if entry["device_id"] == KIDS_ID
    )

    await _relisted(hass, freezer, fake_device, dropped=dropped, **changes)
    assert _state(hass).state == STATE_UNAVAILABLE

    await _relisted(hass, freezer, fake_device, **entry)
    assert _state(hass).state == before.state
    assert _state(hass).attributes == before.attributes


async def test_created_once_settable(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a valve gets its thermostat once it tells its unit."""
    fake_device._relist(
        KIDS_ID,
        lambda entry: {
            key: value for key, value in entry.items() if key != "temp_unit"
        },
    )
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(KIDS) is None
    assert hass.states.get(BATHROOM) is not None

    await _relisted(hass, freezer, fake_device, temp_unit="celsius")
    assert _state(hass).state == HVACMode.HEAT


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "child_id", "data", "written", "mode", "target"),
    [
        pytest.param(
            VALVE_HUB,
            KIDS,
            KIDS_ID,
            {ClimateServiceArgument.TEMPERATURE: 22},
            {"target_temp": 22.0},
            HVACMode.HEAT,
            22.0,
            id="target",
        ),
        pytest.param(
            VALVE_HUB,
            KIDS,
            KIDS_ID,
            {ClimateServiceArgument.TEMPERATURE: 23.4},
            {"target_temp": 23.0},
            HVACMode.HEAT,
            23.0,
            id="rounded_down",
        ),
        pytest.param(
            VALVE_HUB,
            KIDS,
            KIDS_ID,
            {ClimateServiceArgument.TEMPERATURE: 23.6},
            {"target_temp": 24.0},
            HVACMode.HEAT,
            24.0,
            id="rounded_up",
        ),
        pytest.param(
            VALVE_HUB,
            BATHROOM,
            BATHROOM_ID,
            {ClimateServiceArgument.TEMPERATURE: 22.3},
            {"target_temp": 22.5},
            HVACMode.HEAT,
            22.5,
            id="half_step_up",
        ),
        pytest.param(
            VALVE_HUB,
            BATHROOM,
            BATHROOM_ID,
            {ClimateServiceArgument.TEMPERATURE: 22.2},
            {"target_temp": 22.0},
            HVACMode.HEAT,
            22.0,
            id="half_step_down",
        ),
        pytest.param(
            VALVE_HUB,
            KIDS,
            KIDS_ID,
            {ClimateServiceArgument.TEMPERATURE: 30},
            {"target_temp": 30.0},
            HVACMode.HEAT,
            30.0,
            id="highest",
        ),
        pytest.param(
            FROST_HUB,
            OFFICE,
            OFFICE_ID,
            {ClimateServiceArgument.TEMPERATURE: 22},
            {"target_temp": 22.0},
            HVACMode.OFF,
            22.0,
            id="mode_left_off",
        ),
        pytest.param(
            FROST_HUB,
            OFFICE,
            OFFICE_ID,
            {
                ClimateServiceArgument.TEMPERATURE: 22,
                ClimateServiceArgument.HVAC_MODE: HVACMode.HEAT,
            },
            {"target_temp": 22.0, "frost_protection_on": False},
            HVACMode.HEAT,
            22.0,
            id="with_heat",
        ),
        pytest.param(
            VALVE_HUB,
            KIDS,
            KIDS_ID,
            {
                ClimateServiceArgument.TEMPERATURE: 7,
                ClimateServiceArgument.HVAC_MODE: HVACMode.OFF,
            },
            {"target_temp": 7.0, "frost_protection_on": True},
            HVACMode.OFF,
            7.0,
            id="with_off",
        ),
    ],
)
async def test_set_temperature(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    child_id: str,
    data: dict[str, Any],
    written: JsonObject,
    mode: HVACMode,
    target: float,
) -> None:
    """Test setting the target, on the step of the valve, with a mode or without.

    The settings travel in one request, and the thermostat shows what the
    hub lists after the write.
    """
    await _call(hass, ClimateService.SET_TEMPERATURE, entity_id, **data)

    assert _wire(fake_device.children[child_id].writes()) == _written(written)
    state = _state(hass, entity_id)
    assert state.state == mode
    assert state.attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == target


@pytest.mark.parametrize(
    ("service", "data", "translation_key"),
    [
        (
            ClimateService.SET_TEMPERATURE,
            {ClimateServiceArgument.TEMPERATURE: 30.5},
            "temp_out_of_range",
        ),
        (
            ClimateService.SET_TEMPERATURE,
            {ClimateServiceArgument.TEMPERATURE: 4},
            "temp_out_of_range",
        ),
        (
            ClimateService.SET_TEMPERATURE,
            {
                ClimateServiceArgument.TEMPERATURE: 22,
                ClimateServiceArgument.HVAC_MODE: HVACMode.COOL,
            },
            "not_valid_hvac_mode",
        ),
        (
            ClimateService.SET_HVAC_MODE,
            {ClimateServiceArgument.HVAC_MODE: HVACMode.AUTO},
            "not_valid_hvac_mode",
        ),
    ],
)
async def test_invalid_call(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    service: ClimateService,
    data: dict[str, Any],
    translation_key: str,
) -> None:
    """Test that a target beyond the bounds of the valve or another mode sends nothing."""
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, service, **data)

    assert (err.value.translation_domain, err.value.translation_key) == (
        CLIMATE_DOMAIN,
        translation_key,
    )
    assert not fake_device.children[KIDS_ID].writes()


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "child_id", "service", "data", "written", "mode"),
    [
        pytest.param(
            FROST_HUB,
            OFFICE,
            OFFICE_ID,
            ClimateService.SET_HVAC_MODE,
            {ClimateServiceArgument.HVAC_MODE: HVACMode.HEAT},
            False,
            HVACMode.HEAT,
            id="heat",
        ),
        pytest.param(
            VALVE_HUB,
            KIDS,
            KIDS_ID,
            ClimateService.SET_HVAC_MODE,
            {ClimateServiceArgument.HVAC_MODE: HVACMode.OFF},
            True,
            HVACMode.OFF,
            id="off",
        ),
        pytest.param(
            FROST_HUB,
            OFFICE,
            OFFICE_ID,
            ClimateService.TURN_ON,
            {},
            False,
            HVACMode.HEAT,
            id="turn_on",
        ),
        pytest.param(
            VALVE_HUB,
            KIDS,
            KIDS_ID,
            ClimateService.TURN_OFF,
            {},
            True,
            HVACMode.OFF,
            id="turn_off",
        ),
        pytest.param(
            FROST_HUB,
            OFFICE,
            OFFICE_ID,
            ClimateService.TOGGLE,
            {},
            False,
            HVACMode.HEAT,
            id="toggle_on",
        ),
        pytest.param(
            VALVE_HUB,
            KIDS,
            KIDS_ID,
            ClimateService.TOGGLE,
            {},
            True,
            HVACMode.OFF,
            id="toggle_off",
        ),
    ],
)
async def test_set_mode(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    child_id: str,
    service: ClimateService,
    data: dict[str, Any],
    written: bool,
    mode: HVACMode,
) -> None:
    """Test turning heating on and off, which is frost protection, alone."""
    await _call(hass, service, entity_id, **data)

    assert _wire(fake_device.children[child_id].writes()) == _written(
        {"frost_protection_on": written}
    )
    assert _state(hass, entity_id).state == mode


@pytest.mark.parametrize(
    ("service", "data"),
    [
        (
            ClimateService.SET_HVAC_MODE,
            {ClimateServiceArgument.HVAC_MODE: HVACMode.HEAT},
        ),
        (ClimateService.TURN_ON, {}),
        (ClimateService.TOGGLE, {}),
        (
            ClimateService.SET_TEMPERATURE,
            {
                ClimateServiceArgument.TEMPERATURE: 22,
                ClimateServiceArgument.HVAC_MODE: HVACMode.HEAT,
            },
        ),
    ],
)
async def test_summer_mode_refuses_heating(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    service: ClimateService,
    data: dict[str, Any],
) -> None:
    """Test that heating is refused while the valve is in summer mode."""
    await _relisted(hass, freezer, fake_device, trv_states=["shutdown"])

    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, service, **data)

    assert (err.value.translation_domain, err.value.translation_key) == (
        DOMAIN,
        "summer_mode_active",
    )
    assert not fake_device.children[KIDS_ID].writes()


@pytest.mark.parametrize(
    ("service", "data", "written"),
    [
        (
            ClimateService.SET_TEMPERATURE,
            {ClimateServiceArgument.TEMPERATURE: 22},
            {"target_temp": 22.0},
        ),
        (
            ClimateService.SET_HVAC_MODE,
            {ClimateServiceArgument.HVAC_MODE: HVACMode.OFF},
            {"frost_protection_on": True},
        ),
        (ClimateService.TURN_OFF, {}, {"frost_protection_on": True}),
    ],
)
async def test_summer_mode_allows_target_and_off(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    service: ClimateService,
    data: dict[str, Any],
    written: JsonObject,
) -> None:
    """Test that the target and frost protection are still set in summer mode."""
    await _relisted(hass, freezer, fake_device, trv_states=["shutdown"])

    await _call(hass, service, **data)

    assert _wire(fake_device.children[KIDS_ID].writes()) == _written(written)
    assert _state(hass).state == HVACMode.OFF


@pytest.mark.parametrize(
    ("code", "translation_key", "placeholders"),
    [
        (-1001, "unsupported_setting", {}),
        (-1008, "invalid_params", {"method": "set_device_info"}),
        (-40209, "invalid_params", {"method": "set_device_info"}),
        (-1301, "child_failure", {"method": "set_device_info"}),
    ],
)
async def test_write_refused(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    code: int,
    translation_key: str,
    placeholders: dict[str, str],
) -> None:
    """Test a write the valve refuses: translated, sent once, the hub read again."""
    valve = fake_device.children[KIDS_ID]
    valve.set("set_device_info", code)
    reads = _list_reads(fake_device)

    with pytest.raises(HomeAssistantError) as err:
        await _call(
            hass,
            ClimateService.SET_TEMPERATURE,
            **{ClimateServiceArgument.TEMPERATURE: 25},
        )

    assert (
        err.value.translation_domain,
        err.value.translation_key,
        err.value.translation_placeholders,
    ) == (DOMAIN, translation_key, placeholders)
    assert _wire(valve.writes()) == _written({"target_temp": 25.0})
    assert _list_reads(fake_device) > reads
    state = _state(hass)
    assert state.attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == 21.0


async def test_write_applied_despite_failure(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a write answered with an error that the valve applied all the same.

    The hub lists the values written, so the write succeeded: it is not sent
    again and no error is raised.
    """
    caplog.set_level(logging.DEBUG, logger=ENTITY_LOGGER)
    valve = fake_device.children[KIDS_ID]
    valve.applies_on_error.add("set_device_info")
    valve.set("set_device_info", -1001)

    await _call(
        hass,
        ClimateService.SET_TEMPERATURE,
        **{
            ClimateServiceArgument.TEMPERATURE: 25,
            ClimateServiceArgument.HVAC_MODE: HVACMode.OFF,
        },
    )

    assert _wire(valve.writes()) == _written(
        {"target_temp": 25.0, "frost_protection_on": True}
    )
    state = _state(hass)
    assert state.state == HVACMode.OFF
    assert state.attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == 25.0
    assert any(
        record.getMessage().startswith(
            "Kids radiator took the values of set_device_info despite the failure: "
        )
        for record in caplog.records
        if record.name == ENTITY_LOGGER and record.levelno == logging.DEBUG
    )


async def test_failure_raised_when_values_shown_before(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a failed write of values the valve already showed, which proves nothing."""
    valve = fake_device.children[KIDS_ID]
    valve.applies_on_error.add("set_device_info")
    valve.set("set_device_info", -1001)

    with pytest.raises(HomeAssistantError) as err:
        await _call(
            hass,
            ClimateService.SET_HVAC_MODE,
            **{ClimateServiceArgument.HVAC_MODE: HVACMode.HEAT},
        )

    assert err.value.translation_key == "unsupported_setting"
    assert _wire(valve.writes()) == _written({"frost_protection_on": False})


async def test_failure_raised_when_hub_not_read(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a failed write while the hub fails to list its valves.

    Nothing tells that the write took effect, so its failure is raised; the
    thermostat shows the values once the hub lists them.
    """
    valve = fake_device.children[KIDS_ID]
    valve.applies_on_error.add("set_device_info")
    valve.set("set_device_info", -1001)
    identity = fake_device.responses["get_device_info"]
    fake_device.set("get_device_info", [-1008, identity])

    with pytest.raises(HomeAssistantError) as err:
        await _call(
            hass,
            ClimateService.SET_TEMPERATURE,
            **{ClimateServiceArgument.TEMPERATURE: 25},
        )

    assert err.value.translation_key == "unsupported_setting"
    assert _wire(valve.writes()) == _written({"target_temp": 25.0})
    assert (
        _state(hass).attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == 21.0
    )

    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert (
        _state(hass).attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == 25.0
    )
    assert len(valve.writes()) == 1


async def test_valve_out_of_reach(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a write to a valve that went out of reach since the hub listed it.

    The write fails once, without being sent again, and the hub, read at
    once, lists the valve out of reach: the thermostat is unavailable, and
    nothing is sent to it until the valve is back.
    """
    fake_device.offline(KIDS_ID)

    with pytest.raises(HomeAssistantError) as err:
        await _call(
            hass,
            ClimateService.SET_TEMPERATURE,
            **{ClimateServiceArgument.TEMPERATURE: 25},
        )

    assert err.value.translation_key == "cannot_connect"
    assert _relayed_writes(fake_device) == 1
    assert _state(hass).state == STATE_UNAVAILABLE

    await _call(
        hass, ClimateService.SET_TEMPERATURE, **{ClimateServiceArgument.TEMPERATURE: 25}
    )
    assert _relayed_writes(fake_device) == 1

    fake_device.online(KIDS_ID)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    state = _state(hass)
    assert state.state == HVACMode.HEAT
    assert state.attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == 21.0
    assert not fake_device.children[KIDS_ID].writes()


async def test_writes_in_quick_succession(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test writes that follow each other closely, as the moves of a slider.

    Each is sent once; the hub is read at once after the first, and the
    following ones are shown once the hub lists them.
    """
    valve = fake_device.children[KIDS_ID]
    reads = _list_reads(fake_device)

    await _call(
        hass, ClimateService.SET_TEMPERATURE, **{ClimateServiceArgument.TEMPERATURE: 22}
    )
    assert (first_reads := _list_reads(fake_device)) > reads
    assert (
        _state(hass).attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == 22.0
    )

    await _call(
        hass, ClimateService.SET_TEMPERATURE, **{ClimateServiceArgument.TEMPERATURE: 23}
    )
    await _call(
        hass, ClimateService.SET_TEMPERATURE, **{ClimateServiceArgument.TEMPERATURE: 24}
    )
    assert _list_reads(fake_device) == first_reads
    assert (
        _state(hass).attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == 22.0
    )

    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert (
        _state(hass).attributes[ClimateEntityStateAttribute.TARGET_TEMPERATURE] == 24.0
    )
    assert _wire(valve.writes()) == [
        *_written({"target_temp": 22.0}),
        *_written({"target_temp": 23.0}),
        *_written({"target_temp": 24.0}),
    ]


@given(
    value=st.floats(-200, 200),
    step=st.sampled_from((0.5, 1.0)),
    lowest=st.floats(-50, 50),
    span=st.floats(0, 100),
)
@example(value=30.3, step=0.5, lowest=5, span=25.3)
@example(value=4.8, step=1.0, lowest=4.8, span=0)
def test_setpoint_within_bounds(
    value: float, step: float, lowest: float, span: float
) -> None:
    """Test that a target is always within the bounds, on the step unless clamped."""
    highest = lowest + span
    target = setpoint(value, step, lowest, highest)

    assert lowest <= target <= highest
    assert target in (lowest, highest) or (target / step).is_integer()
    assert target in (lowest, highest) or abs(target - value) <= step / 2


@given(
    value=st.floats(-200, 200),
    step=st.sampled_from((0.5, 1.0)),
    lowest=st.integers(-50, 50),
    span=st.integers(0, 100),
)
@example(value=21.5, step=1.0, lowest=5, span=25)
def test_setpoint_on_aligned_bounds(
    value: float, step: float, lowest: int, span: int
) -> None:
    """Test that, between bounds on the step, a target stays as it is once set."""
    highest = lowest + span
    target = setpoint(value, step, lowest, highest)

    assert (target / step).is_integer()
    assert setpoint(target, step, lowest, highest) == target


@given(entry=VALVE_ENTRIES)
@example(entry={})
@example(entry={"trv_states": ["shutdown"], "frost_protection_on": False})
@example(entry={"trv_states": [True, 1], "frost_protection_on": 1})
def test_mode_and_action_of_any_entry(entry: JsonObject) -> None:
    """Test the mode and action of any entry: frost protection and summer mode are off.

    A valve heats while it lists itself heating, is off only in the off
    mode, and its action is unknown only when it lists no states and is not
    off.
    """
    states = entry.get("trv_states")
    listed = (
        [state for state in states if isinstance(state, str)]
        if isinstance(states, list)
        else []
    )
    frost_protection = entry.get("frost_protection_on")
    mode, action = valve_mode(entry), valve_action(entry)

    assert (mode is HVACMode.OFF) == (frost_protection is True or "shutdown" in listed)
    assert (mode is HVACMode.HEAT) == (
        frost_protection is False and "shutdown" not in listed
    )
    assert (action is HVACAction.HEATING) == ("heating" in listed)
    assert action is not HVACAction.OFF or mode is HVACMode.OFF
    assert (action is None) == (
        not isinstance(states, list) and mode is not HVACMode.OFF
    )
