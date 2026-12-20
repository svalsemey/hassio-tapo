"""Tests of the sensor platform of the Tapo / Kasa integration."""

from dataclasses import replace
from itertools import groupby
from operator import attrgetter
from typing import Any, Final

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa.client import JsonObject, catalog
from custom_components.tapo_kasa.const import BATTERY_UPDATE_INTERVAL
from custom_components.tapo_kasa.sensor import (
    SENSORS,
    TapoKasaLinkType,
    TapoKasaSdCardState,
)
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    NO_SUCH_METHOD,
    REFUSED,
    advance,
    setup_integration,
)
from .fake_device import FakeDevice
from .wire_passthrough import PassthroughWire

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Sensors of the camera reached directly in the default fixture.
SIGNAL_STRENGTH: Final = "sensor.living_room_camera_signal_strength"
SIGNAL_LEVEL: Final = "sensor.living_room_camera_signal_level"
LINK_TYPE: Final = "sensor.living_room_camera_link_type"
SSID: Final = "sensor.living_room_camera_ssid"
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


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the sensor platform."""
    return [Platform.SENSOR]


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


def _state(hass: HomeAssistant, entity_id: str) -> str:
    """Return the state of an entity that exists."""
    assert (state := hass.states.get(entity_id)) is not None
    return state.state


@pytest.mark.parametrize(
    "fixture_name",
    [
        "camera_c225",
        "camera_c100",
        "doorbell_d225",
        "camera_c246d",
        HUB_FIXTURE,
        "chime_d100c",
    ],
)
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the sensors of every kind of device, each created once."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)
    assert not [
        record
        for record in caplog.get_records("setup")
        if "does not generate unique IDs" in record.getMessage()
    ]


def test_disabled_by_default() -> None:
    """Test which sensors wait for the user to enable them, whatever their read."""
    assert {
        (description.key, description.entity_registry_enabled_default)
        for description in SENSORS
    } == {
        ("battery", True),
        ("signal_strength", False),
        ("signal_level", True),
        ("link_type", True),
        ("ssid", False),
        ("sd_card_status", True),
        ("sd_card_total_space", False),
        ("sd_card_free_space", False),
        ("sd_card_usage", True),
        ("oldest_recording", False),
        ("last_automatic_reboot", True),
        ("last_alert", True),
    }


def test_shared_keys() -> None:
    """Test that the sensors sharing a key differ only in how they are read."""
    key = attrgetter("key")
    for _, descriptions in groupby(sorted(SENSORS, key=key), key):
        first, *others = (
            replace(description, query=catalog.CONNECTION, path=(), exists_fn=None)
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

    assert _state(hass, SIGNAL_STRENGTH) == STATE_UNKNOWN
    assert _state(hass, SIGNAL_LEVEL) == STATE_UNKNOWN
    assert _state(hass, SSID) == STATE_UNKNOWN
    assert _state(hass, LINK_TYPE) == "wifi"


async def test_values_out_of_vocabulary(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test values the sensors do not know, and a network name sent in clear."""
    fake_device.set(
        "getConnectionType",
        {"link_type": "plc", "ssid": "Home network", "rssi": 3, "rssiValue": "-60"},
    )
    fake_device.set("getSdCardStatus", _card(status="formatting"))
    await setup_integration(hass, mock_config_entry)

    assert _state(hass, LINK_TYPE) == STATE_UNKNOWN
    assert _state(hass, CARD_STATUS) == STATE_UNKNOWN
    assert _state(hass, SSID) == "Home network"
    assert _state(hass, SIGNAL_LEVEL) == "3"
    assert _state(hass, SIGNAL_STRENGTH) == "-60"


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
    assert description.value_fn is not None
    assert description.value_fn(wire) is expected
    assert description.options == list(TapoKasaLinkType)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("normal", TapoKasaSdCardState.NORMAL),
        ("offline", TapoKasaSdCardState.NO_CARD),
        ("formatting", None),
    ],
)
def test_card_state(status: str, expected: TapoKasaSdCardState | None) -> None:
    """Test that each state of a memory card maps to a state the sensor offers."""
    description = next(item for item in SENSORS if item.key == "sd_card_status")
    assert description.value_fn is not None
    assert description.value_fn(_card(status=status)["harddisk_manage"]["hd_info"]) is (
        expected
    )
    assert description.options == list(TapoKasaSdCardState)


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

    assert _state(hass, CARD_STATUS) == "normal"
    assert _state(hass, CARD_TOTAL) == "1024.0"
    assert _state(hass, CARD_FREE) == "256.0"
    assert _state(hass, CARD_USAGE) == "75.0"
    assert _state(hass, OLDEST_RECORDING) == "2025-11-27T00:00:00+00:00"


@pytest.mark.parametrize(
    ("total", "free", "values"),
    [
        pytest.param("59.4GB", "512MB", (59.4, 0.5, 99.158), id="rounded"),
        pytest.param("2048KB", "1024B", (2**-9, 2**-20, 99.951171875), id="small"),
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
        None if (state := _state(hass, entity_id)) == STATE_UNKNOWN else float(state)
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
    assert _state(hass, LINK_TYPE) == "wifi"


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

    assert _state(hass, LAST_REBOOT) == state


@pytest.mark.parametrize("fixture_name", ["camera_c100"])
async def test_reboot_schedule_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test a camera without reboot schedule, and with neither card nor alert."""
    assert hass.states.get("sensor.workshop_camera_last_automatic_reboot") is None
    assert _state(hass, "sensor.workshop_camera_sd_card_status") == "no_card"
    assert _state(hass, "sensor.workshop_camera_sd_card_usage") == STATE_UNKNOWN
    assert _state(hass, "sensor.workshop_camera_last_alert") == STATE_UNKNOWN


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
    assert _state(hass, "sensor.workshop_camera_link_type") == "wifi"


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

    assert _state(hass, SIGNAL_STRENGTH) == "-57"
    assert "does not generate unique IDs" not in caplog.text


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_and_child(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
) -> None:
    """Test the sensors a hub and the camera paired with it share and do not."""
    assert _state(hass, CHILD_BATTERY) == "64"
    assert _state(hass, CHILD_SIGNAL_STRENGTH) == "-52"
    assert _state(hass, CHILD_LAST_ALERT) == "2025-12-20T14:00:01+00:00"
    assert _state(hass, HUB_CARD_STATUS) == "no_card"
    assert hass.states.get("sensor.hallway_hub_signal_strength") is None
    assert hass.states.get("sensor.hallway_hub_sd_card_total_space") is None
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

    assert _state(hass, CHILD_BATTERY) == STATE_UNKNOWN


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
    assert _state(hass, HUB_CARD_STATUS) == "no_card"

    child.set("getDeviceInfo", reported)
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert _state(hass, CHILD_BATTERY) == "64"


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

    assert _state(hass, CHILD_BATTERY) == STATE_UNAVAILABLE
    assert _state(hass, CHILD_SIGNAL_STRENGTH) == STATE_UNAVAILABLE
    assert _state(hass, HUB_CARD_STATUS) == "no_card"

    fake_device.set("getChildDeviceList", listing)
    await advance(hass, freezer)
    assert _state(hass, CHILD_BATTERY) == "64"


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_device_does_not_answer(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera_wire: PassthroughWire
) -> None:
    """Test that the sensors follow a device that stops answering, then answers."""
    camera_wire.fail(*[ClientConnectionError()] * 4)
    await advance(hass, freezer)
    assert _state(hass, CARD_USAGE) == STATE_UNAVAILABLE
    assert _state(hass, LAST_ALERT) == STATE_UNAVAILABLE

    await advance(hass, freezer)
    assert float(_state(hass, CARD_USAGE)) == pytest.approx(63.4811, abs=1e-4)
    assert _state(hass, LAST_ALERT) == "2025-12-19T13:13:20+00:00"


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_read_is_refused(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fake_device: FakeDevice
) -> None:
    """Test that only the sensors of a read the device stops answering go away."""
    reported = fake_device.responses["getConnectionType"]
    fake_device.set("getConnectionType", NO_SUCH_METHOD)
    await advance(hass, freezer)

    assert _state(hass, LINK_TYPE) == STATE_UNAVAILABLE
    assert _state(hass, SIGNAL_LEVEL) == STATE_UNAVAILABLE
    assert _state(hass, CARD_STATUS) == "normal"

    fake_device.set("getConnectionType", reported)
    await advance(hass, freezer)
    assert _state(hass, LINK_TYPE) == "wifi"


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

    assert _state(hass, "sensor.hallway_chime_signal_strength") == STATE_UNKNOWN
    assert _state(hass, "sensor.hallway_chime_signal_level") == STATE_UNKNOWN
    assert _state(hass, "sensor.hallway_chime_ssid") == "ExampleNet"
