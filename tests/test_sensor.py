"""Tests of the sensor platform of the Tapo / Kasa integration."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from ipaddress import ip_address
from itertools import groupby
import logging
from math import isfinite
from operator import attrgetter
from typing import Any, Final
from unittest.mock import Mock, patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import sensor
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDialect,
    TapoKasaLeakStatus,
    TapoKasaTrvState,
    catalog,
)
from custom_components.tapo_kasa.const import BATTERY_UPDATE_INTERVAL
from custom_components.tapo_kasa.sensor import (
    CLOCK_OFFSETS,
    ENDS,
    SENSORS,
    TapoKasaClockOffsetSensor,
    TapoKasaEndSensor,
    TapoKasaHumidityComfort,
    TapoKasaLinkType,
    TapoKasaSdCardState,
    TapoKasaSensor,
    TapoKasaTemperatureComfort,
    TapoKasaValveState,
)
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given, strategies as st
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .conftest import (
    ATTEMPTS,
    ENTITY_LOGGER,
    ENTRY_ID,
    GIVE_UP_REFUSALS,
    GIVEN_UP_RETRY,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    INTEGRATION_LOGGER,
    NO_SUCH_METHOD,
    REFUSED,
    advance,
    fixtures_to_set_up,
    give_up,
    setup_integration,
    state_of,
)
from .fake_device import UNKNOWN_METHOD, FakeDevice
from .platform_layers import assert_state_follows_device
from .strategies import DECODED_VALUES
from .wire_passthrough import PassthroughWire

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Instant the tests of paired devices start at, 55 seconds before the clock
# the hubs of the fixtures report.
NOW: Final = "2025-12-20T14:00:00+00:00"

# Sensors of the camera reached directly in the default fixture.
SIGNAL_STRENGTH: Final = "sensor.living_room_camera_signal_strength"
SIGNAL_LEVEL: Final = "sensor.living_room_camera_signal_level"
LINK_TYPE: Final = "sensor.living_room_camera_link_type"
SSID: Final = "sensor.living_room_camera_ssid"
IP_ADDRESS: Final = "sensor.living_room_camera_ip_address"
DEVICE_TIME: Final = "sensor.living_room_camera_device_time"
CARD_STATUS: Final = "sensor.living_room_camera_sd_card_status"
CARD_TOTAL: Final = "sensor.living_room_camera_sd_card_total_space"
CARD_FREE: Final = "sensor.living_room_camera_sd_card_free_space"
CARD_USAGE: Final = "sensor.living_room_camera_sd_card_usage"
OLDEST_RECORDING: Final = "sensor.living_room_camera_oldest_recording"
LAST_REBOOT: Final = "sensor.living_room_camera_last_automatic_reboot"
LAST_ALERT: Final = "sensor.living_room_camera_last_alert"

# Sensors of the camera paired with the hub of the hub fixture.
CHILD_BATTERY: Final = "sensor.garden_camera_battery"
CHILD_SIGNAL_STRENGTH: Final = "sensor.garden_camera_signal_strength"
CHILD_LAST_ALERT: Final = "sensor.garden_camera_last_alert"
HUB_CARD_STATUS: Final = "sensor.hallway_hub_sd_card_status"

# Hub of the SMART vocabulary with one device of each kind it pairs, and its
# sensors.
SMART_HUB: Final = "hub_h100"
CLOCK_OFFSET: Final = "sensor.hallway_hub_clock_offset"
MEMORY_USAGE: Final = "sensor.hallway_hub_memory_usage"
ALARM_SOURCE: Final = "sensor.hallway_hub_alarm_source"
HUB_IP_ADDRESS: Final = "sensor.hallway_hub_ip_address"

# Motion sensor paired with the SMART hub, and its sensors.
MOTION_ID: Final = "499F30543B78E71EFBB8DF3EF846EC961FA1034F"
MOTION_SIGNAL: Final = "sensor.hallway_motion_signal_strength"
MOTION_NOISE: Final = "sensor.hallway_motion_radio_noise_level"
MOTION_INTERVAL: Final = "sensor.hallway_motion_report_interval"

# Water leak sensor paired with the SMART hub, and its sensors.
LEAK_ID: Final = "BCFCF0EF317E5AB8A6F764F73A37338A5E1D01A1"
LEAK_STATUS: Final = "sensor.laundry_leak_leak_status"
LAST_LEAK: Final = "sensor.laundry_leak_last_leak"

# Climate sensors paired with the SMART hub, one set to Fahrenheit and one to
# Celsius, and their sensors.
BEDROOM_ID: Final = "BD54AE16E4F0A5445DEDD66669665135ECA1CAA6"
BEDROOM_TEMPERATURE: Final = "sensor.bedroom_climate_temperature"
BEDROOM_DEVIATION: Final = "sensor.bedroom_climate_temperature_comfort_deviation"
GARAGE_ID: Final = "AA1A37E82DEA6B08E29A34136F519AD6AFEE3863"
GARAGE_TEMPERATURE: Final = "sensor.garage_climate_temperature"
GARAGE_HUMIDITY: Final = "sensor.garage_climate_humidity"
GARAGE_TEMPERATURE_COMFORT: Final = "sensor.garage_climate_temperature_comfort"
GARAGE_HUMIDITY_COMFORT: Final = "sensor.garage_climate_humidity_comfort"

# Battery light switch paired with the SMART hub, and its sensors.
PORCH_ID: Final = "4D7A0CD210C36156AFC8A69287AEEC8EA76F1AE4"
PORCH_BATTERY: Final = "sensor.porch_light_battery"
USAGE_TODAY: Final = "sensor.porch_light_usage_today"
USAGE_7_DAYS: Final = "sensor.porch_light_usage_past_7_days"
USAGE_30_DAYS: Final = "sensor.porch_light_usage_past_30_days"

# Radiator valve paired with the SMART hub, its state, and the entities of
# other platforms that read its states.
OFFICE_ID: Final = "CA3A378B34133FB9F54AEAA4179F955841EA9E57"
VALVE_STATE: Final = "sensor.office_radiator_valve_state"
OFFICE_THERMOSTAT: Final = "climate.office_radiator"
OFFICE_VALVE_ERROR: Final = "binary_sensor.office_radiator_valve_error"

# Hub of radiator valves, whose valve with boost and hold modes and humidity
# sensor reports them in its own identity, and that valve's sensors.
VALVE_HUB: Final = "hub_kh100"
BATHROOM_ID: Final = "89AB3720A22E6035199777DA819185107D58DDE0"
BOOST_END: Final = "sensor.bathroom_radiator_boost_end"
HOLD_END: Final = "sensor.bathroom_radiator_hold_end"
NEXT_SCHEDULE: Final = "sensor.bathroom_radiator_next_schedule"
HUMIDITY_OFFSET: Final = "sensor.bathroom_radiator_humidity_offset"
BATHROOM_HUMIDITY: Final = "sensor.bathroom_radiator_humidity"

# KE100 valve of the hub above, on a firmware that reports no next schedule,
# and the KE100 valve of another hub, on one that does.
KIDS_ID: Final = "FD9F2291C3F79D6A95D0F1140A3C1CA6EA95E443"
KIDS_NEXT_SCHEDULE: Final = "sensor.kids_radiator_next_schedule"
SCHEDULED_HUB: Final = "hub_kh100_klap"
ATTIC_NEXT_SCHEDULE: Final = "sensor.attic_radiator_next_schedule"

# Chime of the chime fixture, and its sensors.
CHIME_TIME: Final = "sensor.hallway_chime_device_time"
CHIME_IP_ADDRESS: Final = "sensor.hallway_chime_ip_address"

# Loggers of the sensors and of the readers they share with other platforms.
UNKNOWN_LOGGERS: Final = (sensor.__name__, ENTITY_LOGGER)


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the sensor platform."""
    return [Platform.SENSOR]


@pytest.fixture(name="unknown_log")
def unknown_log_fixture(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    """Capture the debug log of the sensors and of the readers they share."""
    for logger in UNKNOWN_LOGGERS:
        caplog.set_level(logging.DEBUG, logger=logger)
    return caplog


def _unknowns(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the messages the sensors and their readers logged about unknown values."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name in UNKNOWN_LOGGERS and record.getMessage().startswith("Unknown")
    ]


def _card(**fields: Any) -> JsonObject:
    """Return the answer of a storage read describing one card in use."""
    return {
        "harddisk_manage": {
            "hd_info": [
                {
                    "hd_info_1": {
                        "status": "normal",
                        "record_start_time": "1764201600",
                    }
                    | fields
                }
            ]
        }
    }


def _merged(device: FakeDevice, method: str, *path: str, **fields: Any) -> JsonObject:
    """Return the answer of a read with fields changed in one of its objects."""

    def merge(answer: JsonObject, steps: tuple[str, ...]) -> JsonObject:
        """Return an object with the fields changed at the end of a path."""
        if not steps:
            return answer | fields
        return answer | {steps[0]: merge(answer[steps[0]], steps[1:])}

    return merge(device.responses[method], path)


def _value_fn(key: str) -> Callable[[Any], Any]:
    """Return the function that reads the value of a sensor from the wire."""
    description = next(
        item for item in SENSORS + ENDS + CLOCK_OFFSETS if item.key == key
    )
    assert description.value_fn is not None
    return description.value_fn


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_entities(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the sensors of every kind of device, each created once.

    The reads relayed to paired devices start with their first refresh.
    """
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)

    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)
    assert "does not generate unique IDs" not in caplog.text


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_every_fixture(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that every device gets its sensors without a warning, each once."""
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)

    assert er.async_entries_for_config_entry(entity_registry, init_integration.entry_id)
    assert not [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING
        and record.name.startswith(("custom_components", "homeassistant"))
    ]


def test_disabled_by_default() -> None:
    """Test which sensors wait for the user to enable them, whatever their read."""
    assert {
        (description.key, description.entity_registry_enabled_default)
        for description in SENSORS + ENDS + CLOCK_OFFSETS
    } == {
        ("battery", True),
        ("signal_strength", False),
        ("signal_level", True),
        ("jamming_signal_strength", False),
        ("report_interval", False),
        ("link_type", True),
        ("ssid", False),
        ("ip_address", False),
        ("device_time", False),
        ("alarm_source", False),
        ("memory_usage", False),
        ("sd_card_status", True),
        ("sd_card_total_space", False),
        ("sd_card_free_space", False),
        ("sd_card_usage", True),
        ("oldest_recording", False),
        ("last_automatic_reboot", True),
        ("last_alert", True),
        ("temperature", True),
        ("humidity", True),
        ("temperature_comfort", False),
        ("humidity_comfort", False),
        ("temperature_comfort_deviation", False),
        ("leak_status", False),
        ("last_leak", True),
        ("valve_state", False),
        ("boost_end", False),
        ("hold_end", False),
        ("next_schedule", False),
        ("humidity_offset", False),
        ("usage_today", False),
        ("usage_past_7_days", False),
        ("usage_past_30_days", False),
        ("clock_offset", False),
    }


def test_shared_keys() -> None:
    """Test that the sensors sharing a key differ only in how they are read."""
    key = attrgetter("key")
    for _, descriptions in groupby(
        sorted(SENSORS + ENDS + CLOCK_OFFSETS, key=key), key
    ):
        first, *others = (
            replace(
                description,
                query=catalog.CONNECTION,
                path=(),
                kinds=None,
                exists_fn=None,
            )
            for description in descriptions
        )
        assert all(other == first for other in others)


async def test_not_associated(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a camera that reports no network, without signal nor network name."""
    fake_device.set(
        "getConnectionType",
        {"link_type": "wifi", "ssid": "", "rssi": "-1", "rssiValue": 0},
    )
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, SIGNAL_STRENGTH) == STATE_UNKNOWN
    assert state_of(hass, SIGNAL_LEVEL) == STATE_UNKNOWN
    assert state_of(hass, SSID) == STATE_UNKNOWN
    assert state_of(hass, LINK_TYPE) == "wifi"


async def test_values_out_of_vocabulary(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    unknown_log: pytest.LogCaptureFixture,
) -> None:
    """Test values the sensors do not know, and a network name sent in clear.

    The way of reaching the network no state stands for is logged; a card
    state the sensor does not show is followed by a repair issue instead.
    """
    fake_device.set(
        "getConnectionType",
        {"link_type": "plc", "ssid": "Home network", "rssi": 3, "rssiValue": "-60"},
    )
    fake_device.set("getSdCardStatus", _card(status="formatting"))
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, LINK_TYPE) == STATE_UNKNOWN
    assert state_of(hass, CARD_STATUS) == STATE_UNKNOWN
    assert state_of(hass, SSID) == "Home network"
    assert state_of(hass, SIGNAL_LEVEL) == "3"
    assert state_of(hass, SIGNAL_STRENGTH) == "-60"
    assert _unknowns(unknown_log) == ["Unknown TapoKasaLinkType reported: 'plc'"]


@pytest.mark.parametrize(
    ("wire", "expected"),
    [
        ("wifi", TapoKasaLinkType.WIFI),
        ("ethernet", TapoKasaLinkType.ETHERNET),
        ("plc", None),
        (1, None),
        (["wifi"], None),
        ({"type": "wifi"}, None),
    ],
)
def test_link_type(wire: Any, expected: TapoKasaLinkType | None) -> None:
    """Test that only a way of reaching the network the sensor offers is shown."""
    description = next(item for item in SENSORS if item.key == "link_type")
    assert _value_fn("link_type")(wire) is expected
    assert description.options == list(TapoKasaLinkType)


def test_unknown_value_logged_once(unknown_log: pytest.LogCaptureFixture) -> None:
    """Test that each unknown value is logged once, cut to a readable length."""
    read = _value_fn("leak_status")
    for value in ("flooded", "flooded", ["flooded"], "x" * 100, "x" * 100):
        assert read(value) is None

    assert _unknowns(unknown_log) == [
        "Unknown TapoKasaLeakStatus reported: 'flooded'",
        "Unknown TapoKasaLeakStatus reported: ['flooded']",
        f"Unknown TapoKasaLeakStatus reported: '{'x' * 39}",
    ]


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ("normal", TapoKasaSdCardState.NORMAL),
        ("offline", TapoKasaSdCardState.NO_CARD),
        ("formatting", STATE_UNKNOWN),
        (["normal"], STATE_UNKNOWN),
    ],
)
async def test_card_state(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    entity_registry: er.EntityRegistry,
    status: Any,
    state: str,
) -> None:
    """Test that each state of a memory card maps to a state the sensor offers."""
    fake_device.set("getSdCardStatus", _card(status=status))
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, CARD_STATUS) == state
    assert (entry := entity_registry.async_get(CARD_STATUS)) is not None
    assert entry.capabilities == {"options": list(TapoKasaSdCardState)}


async def test_card_named_otherwise(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a card described under another name than the usual one."""
    fake_device.set(
        "getSdCardStatus",
        {
            "harddisk_manage": {
                "hd_info": [
                    {
                        "hd_info_2": {
                            "status": "normal",
                            "total_space": "1TB",
                            "free_space": "256GB",
                            "record_start_time": 1764201600,
                        }
                    }
                ]
            }
        },
    )
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, CARD_STATUS) == "normal"
    assert state_of(hass, CARD_TOTAL) == "1024.0"
    assert state_of(hass, CARD_FREE) == "256.0"
    assert state_of(hass, CARD_USAGE) == "75.0"
    assert state_of(hass, OLDEST_RECORDING) == "2025-11-27T00:00:00+00:00"


@pytest.mark.parametrize(
    ("total", "free", "values"),
    [
        pytest.param("59.4GB", "512MB", (59.4, 0.5, 99.158), id="rounded"),
        pytest.param("2048KB", "1024B", (2**-9, 2**-20, 99.951171875), id="small"),
        pytest.param("10.00 GB", "7.82 GB", (10.0, 7.82, 21.8), id="spaced"),
        pytest.param("0B", "0B", (None, None, None), id="no_card"),
        pytest.param("12 parsecs", "1GB", (None, None, None), id="malformed_total"),
        pytest.param("1GB", ["1GB"], (1.0, None, None), id="malformed_free"),
        pytest.param("1" * 400 + "TB", "1GB", (None, None, None), id="too_long"),
    ],
)
async def test_card_sizes(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    total: str,
    free: Any,
    values: tuple[float | None, float | None, float | None],
) -> None:
    """Test the sizes a card reports with their unit, in GiB, and the share in use."""
    fake_device.set("getSdCardStatus", _card(total_space=total, free_space=free))
    await setup_integration(hass, mock_config_entry)

    assert tuple(
        None if (state := state_of(hass, entity_id)) == STATE_UNKNOWN else float(state)
        for entity_id in (CARD_TOTAL, CARD_FREE, CARD_USAGE)
    ) == pytest.approx(values, rel=1e-4)


async def test_card_without_sizes(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a card list that describes no card."""
    fake_device.set("getSdCardStatus", {"harddisk_manage": {"hd_info": []}})
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(CARD_STATUS) is None
    assert hass.states.get(CARD_TOTAL) is None
    assert hass.states.get(OLDEST_RECORDING) is None
    assert state_of(hass, LINK_TYPE) == "wifi"


@pytest.mark.parametrize(
    ("reported", "state"),
    [
        pytest.param(1766150000, "2025-12-19T13:13:20+00:00", id="integer"),
        pytest.param("1766150000", "2025-12-19T13:13:20+00:00", id="text"),
        pytest.param("0", STATE_UNKNOWN, id="never"),
        pytest.param("", STATE_UNKNOWN, id="empty"),
        pytest.param("abc", STATE_UNKNOWN, id="not_a_number"),
        pytest.param("-5", STATE_UNKNOWN, id="negative"),
        pytest.param(" 5", STATE_UNKNOWN, id="spaced"),
        pytest.param(True, STATE_UNKNOWN, id="boolean"),
        pytest.param("99999999999999999", STATE_UNKNOWN, id="out_of_range"),
        pytest.param("1" * 5000, STATE_UNKNOWN, id="too_long"),
    ],
)
async def test_instants(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    reported: Any,
    state: str,
) -> None:
    """Test the instants a device reports in Unix seconds."""
    fake_device.set(
        "getReboot",
        _merged(
            fake_device,
            "getReboot",
            "timing_reboot",
            "reboot",
            last_reboot_time=reported,
        ),
    )
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, LAST_REBOOT) == state


@pytest.mark.parametrize("fixture_name", ["camera_c100"])
async def test_reboot_schedule_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test a camera without reboot schedule, and with neither card nor alert."""
    assert hass.states.get("sensor.workshop_camera_last_automatic_reboot") is None
    assert state_of(hass, "sensor.workshop_camera_sd_card_status") == "no_card"
    assert state_of(hass, "sensor.workshop_camera_sd_card_usage") == STATE_UNKNOWN
    assert state_of(hass, "sensor.workshop_camera_last_alert") == STATE_UNKNOWN


@pytest.mark.parametrize("fixture_name", ["camera_c100"])
async def test_last_alert_needs_detection(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a camera without detection gets no last alert sensor."""
    components = fake_device.responses["getAppComponentList"]
    fake_device.set(
        "getAppComponentList",
        components
        | {
            "app_component": {
                "app_component_list": [
                    component
                    for component in components["app_component"]["app_component_list"]
                    if component["name"] != "detection"
                ]
            }
        },
    )
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get("sensor.workshop_camera_last_alert") is None
    assert state_of(hass, "sensor.workshop_camera_link_type") == "wifi"


async def test_root_signal_read_once(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a camera reached directly takes its signal from its connection.

    The identity of a camera may also carry a strength, which only a camera
    paired with a hub is read from.
    """
    fake_device.set(
        "getDeviceInfo",
        _merged(fake_device, "getDeviceInfo", "device_info", "basic_info", rssi=-40),
    )
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, SIGNAL_STRENGTH) == "-57"
    assert "does not generate unique IDs" not in caplog.text


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_and_child(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
) -> None:
    """Test the sensors a hub and the camera paired with it share and do not."""
    assert state_of(hass, CHILD_BATTERY) == "64"
    assert state_of(hass, CHILD_SIGNAL_STRENGTH) == "-52"
    assert state_of(hass, CHILD_LAST_ALERT) == "2025-12-20T14:00:01+00:00"
    assert state_of(hass, HUB_CARD_STATUS) == "no_card"
    assert hass.states.get("sensor.hallway_hub_signal_strength") is None
    assert hass.states.get("sensor.hallway_hub_sd_card_total_space") is None
    assert hass.states.get("sensor.hallway_hub_clock_offset") is None
    assert hass.states.get("sensor.garden_camera_link_type") is None
    assert hass.states.get("sensor.garden_camera_last_automatic_reboot") is None
    assert entity_registry.async_get(CHILD_BATTERY).unique_id == (
        f"{ENTRY_ID}_{HUB_CAMERA_ID}_battery"
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_battery_out_of_range(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a battery level that cannot be a percentage."""
    child = fake_device.children[HUB_CAMERA_ID]
    child.set(
        "getDeviceInfo",
        _merged(
            child, "getDeviceInfo", "device_info", "basic_info", battery_percent=101
        ),
    )
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, CHILD_BATTERY) == STATE_UNKNOWN


@pytest.mark.parametrize("fixture_name", ["doorbell_d225"])
@pytest.mark.parametrize(
    ("power_mode", "battery_powered"),
    [
        pytest.param("W-ALWAYS-ON", False, id="wired_always_on"),
        pytest.param("WIRED_ALWAYS_ON", False, id="wired_always_on_underscored"),
        pytest.param("BATTERY", True, id="battery"),
    ],
)
async def test_battery_of_a_hybrid_doorbell(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    power_mode: str,
    battery_powered: bool,
) -> None:
    """Test that a doorbell with a battery reports its level on either power.

    A doorbell kept awake on its wiring does not run on its battery, which
    it still reports.
    """
    components = fake_device.responses["getAppComponentList"]
    assert isinstance(components, dict)
    components["app_component"]["app_component_list"].append(
        {"name": "battery", "version": 3}
    )
    fake_device.set(
        "getDeviceInfo",
        _merged(
            fake_device,
            "getDeviceInfo",
            "device_info",
            "basic_info",
            battery_percent=90,
            power_mode=power_mode,
        ),
    )
    await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.runtime_data.device.info.battery_powered is (
        battery_powered
    )
    assert state_of(hass, "sensor.front_door_battery") == "90"


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_child_that_does_not_answer_at_setup(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a sleeping camera gets its sensors once it answers."""
    child = fake_device.children[HUB_CAMERA_ID]
    reported = child.responses["getDeviceInfo"]
    child.set("getDeviceInfo", REFUSED)
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(CHILD_BATTERY) is None
    assert state_of(hass, HUB_CARD_STATUS) == "no_card"

    child.set("getDeviceInfo", reported)
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert state_of(hass, CHILD_BATTERY) == "64"


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_child_unavailable_while_hub_loses_it(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the sensors of a paired camera follow what the hub reports."""
    listing = fake_device.responses["getChildDeviceList"]
    fake_device.set(
        "getChildDeviceList",
        listing
        | {
            "child_device_list": [
                entry | {"online": False}
                if entry["device_id"] == HUB_CAMERA_ID
                else entry
                for entry in listing["child_device_list"]
            ]
        },
    )
    await advance(hass, freezer)

    assert state_of(hass, CHILD_BATTERY) == STATE_UNAVAILABLE
    assert state_of(hass, CHILD_SIGNAL_STRENGTH) == STATE_UNAVAILABLE
    assert state_of(hass, HUB_CARD_STATUS) == "no_card"

    fake_device.set("getChildDeviceList", listing)
    await advance(hass, freezer)
    assert state_of(hass, CHILD_BATTERY) == "64"


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_device_does_not_answer(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera_wire: PassthroughWire
) -> None:
    """Test that the sensors follow a device that stops answering, then answers."""
    # A single failed refresh keeps the readings: the next one in a row makes
    # the entities unavailable.
    camera_wire.fail(*[ClientConnectionError()] * (2 * ATTEMPTS))
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert state_of(hass, CARD_USAGE) == STATE_UNAVAILABLE
    assert state_of(hass, LAST_ALERT) == STATE_UNAVAILABLE

    await advance(hass, freezer)
    assert float(state_of(hass, CARD_USAGE)) == pytest.approx(63.4811, abs=1e-4)
    assert state_of(hass, LAST_ALERT) == "2025-12-19T13:13:20+00:00"


async def test_unavailable_while_read_is_refused(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that only the sensors of a read the device stops answering go away.

    They keep the last value read until the read is given up, and come back
    with the retry that the device answers.
    """
    reported = fake_device.responses["getConnectionType"]
    fake_device.set("getConnectionType", NO_SUCH_METHOD)
    await advance(hass, freezer)
    assert state_of(hass, LINK_TYPE) == "wifi"

    await give_up(
        hass, freezer, init_integration.runtime_data.device, catalog.CONNECTION
    )
    assert state_of(hass, LINK_TYPE) == STATE_UNAVAILABLE
    assert state_of(hass, SIGNAL_LEVEL) == STATE_UNAVAILABLE
    assert state_of(hass, CARD_STATUS) == "normal"

    fake_device.set("getConnectionType", reported)
    await advance(hass, freezer, GIVEN_UP_RETRY)
    assert state_of(hass, LINK_TYPE) == "wifi"


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_signal(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the signal of a chime, which reports numbers where cameras send texts."""
    fake_device.set(
        "get_device_info",
        fake_device.responses["get_device_info"] | {"rssi": 0, "signal_level": -1},
    )
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, "sensor.hallway_chime_signal_strength") == STATE_UNKNOWN
    assert state_of(hass, "sensor.hallway_chime_signal_level") == STATE_UNKNOWN
    assert state_of(hass, "sensor.hallway_chime_ssid") == "ExampleNet"


async def test_camera_clock_and_address(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test the clock of a camera, in UTC whatever its local time, and its address."""
    assert state_of(hass, DEVICE_TIME) == "2025-12-20T14:00:55+00:00"
    assert state_of(hass, IP_ADDRESS) == "192.0.2.10"


@pytest.mark.parametrize(
    ("clock", "state"),
    [
        pytest.param(1766239255, "2025-12-20T14:00:55+00:00", id="integer"),
        pytest.param("1766239255", "2025-12-20T14:00:55+00:00", id="text"),
        pytest.param(0, STATE_UNKNOWN, id="unset"),
        pytest.param(1766239255.5, STATE_UNKNOWN, id="decimal"),
    ],
)
@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_clock_and_address(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    clock: Any,
    state: str,
) -> None:
    """Test the clock of a chime, whose time zone does not move its instant."""
    fake_device.set(
        "get_device_time", _merged(fake_device, "get_device_time", timestamp=clock)
    )
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, CHIME_TIME) == state
    assert state_of(hass, CHIME_IP_ADDRESS) == "192.0.2.40"
    assert hass.states.get("sensor.hallway_chime_clock_offset") is None


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_clock_follows_each_refresh(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the clock of a chime is read again at every refresh.

    Its time is shown as it reads, so a reading kept for an hour would show
    a clock up to an hour behind.
    """
    for _ in range(3):
        reading = int(dt_util.utcnow().timestamp()) + 60
        fake_device.set(
            "get_device_time",
            _merged(fake_device, "get_device_time", timestamp=reading),
        )
        await advance(hass, freezer)

        assert state_of(hass, CHIME_TIME) == (
            dt_util.utc_from_timestamp(reading).isoformat()
        )


@pytest.mark.parametrize(
    ("address", "state"),
    [
        ("192.0.2.50", "192.0.2.50"),
        ("2001:DB8:0:0::1", "2001:db8::1"),
        ("0.0.0.0", STATE_UNKNOWN),
        ("::", STATE_UNKNOWN),
        ("192.0.2.300", STATE_UNKNOWN),
        ("", STATE_UNKNOWN),
        (3221226034, STATE_UNKNOWN),
    ],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_address(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    address: Any,
    state: str,
) -> None:
    """Test the address of a device, in its usual form, and none."""
    fake_device.set(
        "get_device_info", _merged(fake_device, "get_device_info", ip=address)
    )
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, HUB_IP_ADDRESS) == state


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_clock_offset(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the offset of the clock of a hub, measured on each new reading.

    The time that passes until the next reading never counts as a drift.
    """
    await setup_integration(hass, mock_config_entry)
    assert state_of(hass, CLOCK_OFFSET) == "55"

    reading = int(dt_util.utcnow().timestamp()) + 3600 + 5 - 30
    fake_device.set(
        "get_device_time", _merged(fake_device, "get_device_time", timestamp=reading)
    )
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert state_of(hass, CLOCK_OFFSET) == "55"

    await advance(
        hass, freezer, timedelta(hours=1, seconds=5) - BATTERY_UPDATE_INTERVAL
    )
    assert state_of(hass, CLOCK_OFFSET) == str(
        reading - int(dt_util.utcnow().timestamp())
    )

    fake_device.set(
        "get_device_time", _merged(fake_device, "get_device_time", timestamp=0)
    )
    await advance(hass, freezer, timedelta(hours=1, seconds=5))
    assert state_of(hass, CLOCK_OFFSET) == STATE_UNKNOWN


@pytest.mark.parametrize(
    ("method", "query", "entity_id"),
    [
        ("get_device_time", catalog.SMART_TIME, CLOCK_OFFSET),
        ("get_device_load_info", catalog.SMART_DEVICE_LOAD, MEMORY_USAGE),
    ],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_hub_read_given_up(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    method: str,
    query: Any,
    entity_id: str,
) -> None:
    """Test that a sensor of a hub read the hub stops answering goes away."""
    fake_device.set(method, UNKNOWN_METHOD[TapoKasaDialect.SMART])
    await advance(hass, freezer, timedelta(hours=1, seconds=5))
    assert state_of(hass, entity_id) != STATE_UNAVAILABLE

    await give_up(hass, freezer, init_integration.runtime_data.device, query)
    assert state_of(hass, entity_id) == STATE_UNAVAILABLE
    assert state_of(hass, HUB_IP_ADDRESS) == "192.0.2.50"


@pytest.mark.parametrize(
    ("used", "total", "state"),
    [
        (1652, 4352, pytest.approx(37.9596, abs=1e-4)),
        ("1652", "4352", pytest.approx(37.9596, abs=1e-4)),
        (0, 4352, 0.0),
        (4352, 4352, 100.0),
        (4353, 4352, None),
        (-1, 4352, None),
        (1, 0, None),
        (1.5, 4352, None),
        (None, 4352, None),
    ],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_memory_usage(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    used: Any,
    total: Any,
    state: float | None,
) -> None:
    """Test the share of the memory of a hub in use, from what it reports."""
    fake_device.set(
        "get_device_load_info",
        {
            key: value
            for key, value in (
                fake_device.responses["get_device_load_info"]
                | {"used_memory": used, "total_memory": total}
            ).items()
            if value is not None
        },
    )
    await setup_integration(hass, mock_config_entry)

    reported = state_of(hass, MEMORY_USAGE)
    assert (None if reported == STATE_UNKNOWN else float(reported)) == state


@pytest.mark.parametrize(
    ("source", "state"),
    [
        ("siren", "siren"),
        ("", STATE_UNKNOWN),
        ("s" * 256, STATE_UNKNOWN),
        (3, STATE_UNKNOWN),
    ],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_alarm_source(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    source: Any,
    state: str,
) -> None:
    """Test what set the siren of a hub off, which only a text tells."""
    fake_device.set(
        "get_device_info",
        _merged(fake_device, "get_device_info", in_alarm_source=source),
    )
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, ALARM_SOURCE) == state


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_temperature_units(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test temperatures in the unit each sensor is set to, and in none."""
    assert float(state_of(hass, BEDROOM_TEMPERATURE)) == pytest.approx(
        (70.3 - 32) * 5 / 9
    )
    assert state_of(hass, GARAGE_TEMPERATURE) == "-4.6"

    fake_device.relist(BEDROOM_ID, temp_unit="celsius")
    await advance(hass, freezer)
    assert state_of(hass, BEDROOM_TEMPERATURE) == "70.3"
    assert state_of(hass, BEDROOM_DEVIATION) == "-3"

    fake_device.relist(BEDROOM_ID, temp_unit="kelvin")
    await advance(hass, freezer)
    assert state_of(hass, BEDROOM_TEMPERATURE) == STATE_UNAVAILABLE
    assert state_of(hass, BEDROOM_DEVIATION) == STATE_UNAVAILABLE

    fake_device.relist(BEDROOM_ID, temp_unit=None)
    await advance(hass, freezer)
    assert state_of(hass, BEDROOM_TEMPERATURE) == STATE_UNAVAILABLE

    fake_device.relist(BEDROOM_ID, temp_unit="fahrenheit", current_temp=32)
    await advance(hass, freezer)
    assert float(state_of(hass, BEDROOM_TEMPERATURE)) == 0
    assert (entry := entity_registry.async_get(BEDROOM_TEMPERATURE)) is not None
    assert entry.unique_id == f"{ENTRY_ID}_{BEDROOM_ID}_temperature"


@pytest.mark.parametrize(
    ("reported", "state"),
    [
        (21, "21"),
        (-0.5, "-0.5"),
        ("21.5", STATE_UNKNOWN),
        (True, STATE_UNKNOWN),
        (10**400, STATE_UNKNOWN),
    ],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_temperature_values(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    reported: Any,
    state: str,
) -> None:
    """Test that only a JSON number a float holds is a temperature."""
    fake_device.relist(GARAGE_ID, current_temp=reported)
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, GARAGE_TEMPERATURE) == state


@pytest.mark.parametrize(
    ("humidity", "state"), [(0, "0"), (100, "100"), (101, STATE_UNKNOWN)]
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_humidity(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    humidity: int,
    state: str,
) -> None:
    """Test that a humidity outside 0 to 100 % is unknown."""
    fake_device.relist(GARAGE_ID, current_humidity=humidity)
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, GARAGE_HUMIDITY) == state


@pytest.mark.parametrize("fixture_name", ["hub_kh100_klap"])
async def test_humidity_needs_component(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test that a valve listing a humidity without measuring it gets no sensor."""
    assert hass.states.get("sensor.attic_radiator_humidity") is None
    assert state_of(hass, "sensor.attic_radiator_temperature") == "19.6"


@pytest.mark.parametrize(
    ("temperature", "humidity", "states"),
    [
        (
            -3,
            12,
            (TapoKasaTemperatureComfort.TOO_COLD, TapoKasaHumidityComfort.TOO_HUMID),
        ),
        (
            0,
            0,
            (
                TapoKasaTemperatureComfort.COMFORTABLE,
                TapoKasaHumidityComfort.COMFORTABLE,
            ),
        ),
        (
            0.5,
            -8,
            (TapoKasaTemperatureComfort.TOO_HOT, TapoKasaHumidityComfort.TOO_DRY),
        ),
        ("3", True, (STATE_UNKNOWN, STATE_UNKNOWN)),
    ],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_comfort(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    temperature: Any,
    humidity: Any,
    states: tuple[str, str],
) -> None:
    """Test where readings stand against their comfort ranges."""
    fake_device.relist(
        GARAGE_ID,
        current_temp_exception=temperature,
        current_humidity_exception=humidity,
    )
    await setup_integration(hass, mock_config_entry)

    assert (
        state_of(hass, GARAGE_TEMPERATURE_COMFORT),
        state_of(hass, GARAGE_HUMIDITY_COMFORT),
    ) == states


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ("normal", TapoKasaLeakStatus.NORMAL),
        ("water_leak", TapoKasaLeakStatus.WATER_LEAK),
        ("water_dry", TapoKasaLeakStatus.WATER_DRY),
        ("flooded", STATE_UNKNOWN),
        (1, STATE_UNKNOWN),
    ],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_leak_status(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    unknown_log: pytest.LogCaptureFixture,
    status: Any,
    state: str,
) -> None:
    """Test the state of a leak sensor, a state unknown here logged once."""
    fake_device.relist(LEAK_ID, water_leak_status=status)
    await setup_integration(hass, mock_config_entry)
    await advance(hass, freezer)

    assert state_of(hass, LEAK_STATUS) == state
    assert len(_unknowns(unknown_log)) == (state == STATE_UNKNOWN)


@pytest.mark.parametrize(
    ("instant", "state"),
    [(1766066455, "2025-12-18T14:00:55+00:00"), (0, STATE_UNKNOWN)],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_last_leak(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    instant: int,
    state: str,
) -> None:
    """Test when a leak sensor last detected water, in UTC, and never."""
    fake_device.relist(LEAK_ID, trigger_timestamp=instant)
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, LAST_LEAK) == state


@pytest.mark.parametrize(
    ("states", "state", "unknown"),
    [
        ([], TapoKasaValveState.IDLE, False),
        (["low_battery"], TapoKasaValveState.IDLE, False),
        (["heating", "low_battery"], TapoKasaValveState.HEATING, False),
        (["heating", "hold_on"], TapoKasaValveState.HOLD, False),
        (["hold_on", "shutdown"], TapoKasaValveState.SUMMER_MODE, False),
        (["shutdown", "progress_calibration"], TapoKasaValveState.CALIBRATING, False),
        (["progress_calibration", "device_error"], TapoKasaValveState.ERROR, False),
        (["defrosting", "heating"], TapoKasaValveState.HEATING, True),
        ([3], TapoKasaValveState.IDLE, True),
        ("heating", STATE_UNKNOWN, False),
    ],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_valve_state(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    unknown_log: pytest.LogCaptureFixture,
    states: Any,
    state: str,
    unknown: bool,
) -> None:
    """Test what a valve does, from the states it lists by precedence."""
    fake_device.relist(OFFICE_ID, trv_states=states)
    await setup_integration(hass, mock_config_entry)

    assert state_of(hass, VALVE_STATE) == state
    assert bool(_unknowns(unknown_log)) is unknown


@pytest.mark.parametrize("listed", [*TapoKasaTrvState, "window_open"])
@pytest.mark.parametrize(
    "platforms", [[Platform.BINARY_SENSOR, Platform.CLIMATE, Platform.SENSOR]]
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_valve_states_known_alike(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
    listed: str,
) -> None:
    """Test that every entity of a valve reads its states the same way.

    A state of the vocabulary of the valves is taken by all of them, and any
    other is logged once as unknown, however many entities of the valve read
    it: its thermostat, its state sensor and its binary sensors.
    """
    caplog.set_level(logging.DEBUG, logger=INTEGRATION_LOGGER)
    fake_device.relist(OFFICE_ID, trv_states=[listed])
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(VALVE_STATE) is not None
    assert hass.states.get(OFFICE_THERMOSTAT) is not None
    assert hass.states.get(OFFICE_VALVE_ERROR) is not None
    assert [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith(INTEGRATION_LOGGER)
        and "valve state" in record.getMessage()
    ] == (
        []
        if listed in TapoKasaTrvState
        else [f"Unknown valve state reported, ignored: {listed!r}"]
    )


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize("fixture_name", [VALVE_HUB])
async def test_valve_modes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
) -> None:
    """Test the ends of the modes of a valve and its next schedule.

    The valve keeps the end of a mode that is over, which is no end to come,
    and an end turns unknown at its instant although the readings stay the
    same. The reads of the valve start with its first refresh.
    """
    assert hass.states.get(HOLD_END) is None

    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert state_of(hass, BOOST_END) == STATE_UNKNOWN
    assert state_of(hass, HOLD_END) == "2025-12-20T16:00:55+00:00"
    assert state_of(hass, NEXT_SCHEDULE) == "2025-12-20T19:00:55+00:00"
    assert state_of(hass, HUMIDITY_OFFSET) == "-3"
    assert state_of(hass, BATHROOM_HUMIDITY) == "46"

    await advance(hass, freezer, timedelta(hours=1, minutes=50, seconds=54))
    assert state_of(hass, HOLD_END) == "2025-12-20T16:00:55+00:00"

    await advance(hass, freezer, timedelta(seconds=1))
    assert state_of(hass, HOLD_END) == STATE_UNKNOWN
    assert state_of(hass, NEXT_SCHEDULE) == "2025-12-20T19:00:55+00:00"


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize("fixture_name", [SCHEDULED_HUB])
async def test_next_schedule_of_a_valve_without_modes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
) -> None:
    """Test the next schedule of a valve without a boost or a hold mode.

    A KE100 reports it in its own answer alone, which its hub relays from
    the first refresh of the valve on.
    """
    assert hass.states.get(ATTIC_NEXT_SCHEDULE) is None

    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert state_of(hass, ATTIC_NEXT_SCHEDULE) == "2025-12-20T17:00:55+00:00"


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize("fixture_name", [VALVE_HUB])
async def test_valve_without_next_schedule(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a valve that reports no next schedule is asked for it once.

    Its answer brings no sensor, so no entity needs the read again.
    """
    for _ in range(3):
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)

    assert hass.states.get(KIDS_NEXT_SCHEDULE) is None
    assert len(fake_device.children[KIDS_ID].requests("get_device_info")) == 1


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize("fixture_name", [VALVE_HUB])
async def test_removed_end_cancels_its_expiry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
) -> None:
    """Test that an end sensor removed before its instant plans nothing more."""
    cancels: list[Mock] = []

    def _track(*args: Any) -> Mock:
        """Plan the call as Home Assistant does, keeping a spy of its cancellation."""
        cancels.append(cancel := Mock(wraps=async_track_point_in_utc_time(*args)))
        return cancel

    with patch(
        "custom_components.tapo_kasa.sensor.async_track_point_in_utc_time",
        side_effect=_track,
    ):
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert cancels
    cancelled = sum(cancel.call_count for cancel in cancels)

    entity_registry.async_remove(NEXT_SCHEDULE)
    await hass.async_block_till_done()
    assert sum(cancel.call_count for cancel in cancels) == cancelled + 1

    await advance(hass, freezer, timedelta(hours=6))
    assert hass.states.get(NEXT_SCHEDULE) is None
    assert state_of(hass, HOLD_END) == STATE_UNKNOWN


@pytest.mark.parametrize(("offset", "state"), [(-100, "-100"), (101, STATE_UNKNOWN)])
@pytest.mark.parametrize("fixture_name", [VALVE_HUB])
async def test_humidity_offset(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    offset: int,
    state: str,
) -> None:
    """Test the humidity offset of a valve, unknown beyond any offset."""
    valve = fake_device.children[BATHROOM_ID]
    valve.set(
        "get_device_info", _merged(valve, "get_device_info", humidity_offset=offset)
    )
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)

    assert state_of(hass, HUMIDITY_OFFSET) == state


@pytest.mark.parametrize("fixture_name", [VALVE_HUB])
async def test_relayed_read_given_up(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the sensors of a read a valve stops answering go away.

    They keep the last value read until the read is given up, while the
    readings the hub lists stay.
    """
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    valve = fake_device.children[BATHROOM_ID]
    valve.set("get_device_info", UNKNOWN_METHOD[TapoKasaDialect.SMART])
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert state_of(hass, HUMIDITY_OFFSET) == "-3"

    device = init_integration.runtime_data.coordinators[BATHROOM_ID].device
    for _ in range(GIVE_UP_REFUSALS * 2):
        if (
            backoff := device.backoff.get(catalog.SMART_CHILD_INFO.key)
        ) is not None and (backoff.failures >= GIVE_UP_REFUSALS):
            break
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert state_of(hass, HUMIDITY_OFFSET) == STATE_UNAVAILABLE
    assert state_of(hass, NEXT_SCHEDULE) == STATE_UNAVAILABLE
    assert state_of(hass, BATHROOM_HUMIDITY) == "46"


@pytest.mark.parametrize(
    ("usage", "states"),
    [
        ({"today": 0, "past7": 0, "past30": 0}, ("0", "0", "0")),
        ({"today": 1440, "past7": 10080, "past30": 43200}, ("1440", "10080", "43200")),
        (
            {"today": 1441, "past7": 10081, "past30": 43201},
            (STATE_UNKNOWN, STATE_UNKNOWN, STATE_UNKNOWN),
        ),
        (
            {"today": -1, "past7": "241", "past30": "1012 min"},
            (STATE_UNKNOWN, "241", STATE_UNKNOWN),
        ),
    ],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_usage(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    usage: JsonObject,
    states: tuple[str, str, str],
) -> None:
    """Test how long a battery light switch was on, within what a period holds."""
    fake_device.children[PORCH_ID].set("get_device_usage", {"time_usage": usage})
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)

    assert (
        tuple(
            state_of(hass, entity_id)
            for entity_id in (USAGE_TODAY, USAGE_7_DAYS, USAGE_30_DAYS)
        )
        == states
    )
    assert state_of(hass, PORCH_BATTERY) == "12"


@pytest.mark.parametrize(
    ("changes", "states"),
    [
        (
            {"rssi": -61, "jamming_rssi": -118, "report_interval": 60},
            ("-61", "-118", "60"),
        ),
        (
            {"rssi": 0, "jamming_rssi": 0, "report_interval": 0},
            (STATE_UNKNOWN, STATE_UNKNOWN, STATE_UNKNOWN),
        ),
    ],
)
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_paired_radio(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    changes: JsonObject,
    states: tuple[str, str, str],
) -> None:
    """Test the signal, the noise and the report interval of a paired device."""
    fake_device.relist(MOTION_ID, **changes)
    await setup_integration(hass, mock_config_entry)

    assert (
        state_of(hass, MOTION_SIGNAL),
        state_of(hass, MOTION_NOISE),
        state_of(hass, MOTION_INTERVAL),
    ) == states


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_paired_device_out_of_reach(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the sensors of a paired device follow what its hub lists."""
    fake_device.offline(MOTION_ID)
    await advance(hass, freezer)
    assert state_of(hass, MOTION_SIGNAL) == STATE_UNAVAILABLE
    assert state_of(hass, LEAK_STATUS) == "water_dry"

    fake_device.online(MOTION_ID)
    await advance(hass, freezer)
    assert state_of(hass, MOTION_SIGNAL) == "-61"


@given(DECODED_VALUES)
def test_value_functions_are_total(value: Any) -> None:
    """Test that any JSON value reads as a native value of its sensor, or none."""
    for description in SENSORS + ENDS + CLOCK_OFFSETS:
        if description.value_fn is None:
            continue
        native = description.value_fn(value)
        assert native is None or isinstance(native, int | float | str | datetime)
        if description.options is not None and native is not None:
            assert native in description.options


@given(st.integers(-(10**6), 10**6) | st.floats(allow_nan=False, allow_infinity=False))
def test_comfort_follows_sign(deviation: float) -> None:
    """Test that the side of the comfort range follows the sign of the deviation."""
    assert _value_fn("temperature_comfort")(deviation) is (
        TapoKasaTemperatureComfort.TOO_COLD
        if deviation < 0
        else TapoKasaTemperatureComfort.TOO_HOT
        if deviation > 0
        else TapoKasaTemperatureComfort.COMFORTABLE
    )


@given(
    st.lists(
        st.sampled_from(
            [
                "device_error",
                "progress_calibration",
                "shutdown",
                "hold_on",
                "heating",
                "low_battery",
            ]
        ),
        max_size=6,
    )
)
def test_valve_state_by_precedence(states: list[str]) -> None:
    """Test that the listed state of highest precedence wins, idle without any."""
    precedence = {
        "device_error": TapoKasaValveState.ERROR,
        "progress_calibration": TapoKasaValveState.CALIBRATING,
        "shutdown": TapoKasaValveState.SUMMER_MODE,
        "hold_on": TapoKasaValveState.HOLD,
        "heating": TapoKasaValveState.HEATING,
    }
    assert _value_fn("valve_state")(states) is next(
        (shown for listed, shown in precedence.items() if listed in states),
        TapoKasaValveState.IDLE,
    )


@given(st.integers(0, 10**9), st.integers(1, 10**9))
def test_memory_usage_is_a_share(used: int, total: int) -> None:
    """Test that the memory in use is a share of the total, or unknown beyond it."""
    usage = _value_fn("memory_usage")({"used_memory": used, "total_memory": total})
    assert usage == (100 * used / total if used <= total else None)
    assert usage is None or 0 <= usage <= 100


@given(st.integers(1, 253402300799))
def test_instant_round_trip(seconds: int) -> None:
    """Test that an instant reads back as the Unix seconds it was sent as."""
    for sent in (seconds, str(seconds)):
        instant = _value_fn("last_alert")(sent)
        assert instant is not None
        assert instant.timestamp() == seconds
        assert instant.utcoffset() == timedelta(0)


@given(
    st.floats(allow_nan=False, allow_infinity=False) | st.integers(-(10**20), 10**20)
)
def test_measure_keeps_finite_numbers(number: float) -> None:
    """Test that a finite JSON number is the temperature itself."""
    measure = _value_fn("temperature")
    assert measure(number) == number
    assert measure(float("nan")) is None
    assert measure(float("inf")) is None
    assert measure(bool(number)) is None


@given(st.ip_addresses())
def test_address_round_trip(address: Any) -> None:
    """Test that an address reads back in its usual form, and the unspecified as none."""
    read = _value_fn("ip_address")
    assert read(str(address)) == (None if address.is_unspecified else str(address))
    assert read(address.exploded) == (
        None if address.is_unspecified else str(ip_address(address.exploded))
    )


@given(st.integers(1, 10**6), st.sampled_from(["B", "KB", "MB", "GB", "TB"]))
def test_card_size_units(number: int, unit: str) -> None:
    """Test that the unit of a size counts binary multiples."""
    assert sensor._bytes(f"{number}{unit}") == number * 1024 ** (
        ["B", "KB", "MB", "GB", "TB"].index(unit)
    )


def test_largest_card_size() -> None:
    """Test that the largest size a device can write is a finite number of bytes."""
    assert (size := sensor._bytes(f"{'9' * 18}.{'9' * 18}TB")) is not None
    assert isfinite(size)


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every sensor follows the device, and goes unavailable with it."""
    await assert_state_follows_device(
        hass,
        freezer,
        init_integration,
        fake_device,
        Platform.SENSOR,
        (TapoKasaSensor, TapoKasaEndSensor, TapoKasaClockOffsetSensor),
    )
