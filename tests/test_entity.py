"""Tests of the base entity of the Tapo / Kasa integration.

The switch platform stands in for every platform: what is tested here is
what its entities inherit, on a camera reached directly, on a camera paired
with a hub, on the doorbells paired with a chime and on the lenses of a
dual-lens camera. Descriptions made up for a test exercise the parts of the
base that no switch of the integration uses.
"""

from collections.abc import Generator
from dataclasses import replace
from datetime import timedelta
from typing import Any, Final
from unittest.mock import patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import switch
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaRequest,
    TapoKasaSnapshot,
    catalog,
)
from custom_components.tapo_kasa.const import DOMAIN, MANUFACTURER
from custom_components.tapo_kasa.coordinator import (
    TapoKasaConfigEntry,
    build_device_info,
    device_identifier,
)
from custom_components.tapo_kasa.entity import (
    MEMBER,
    TapoKasaEntity,
    async_execute,
    chime_doorbells,
    integer,
    main_lens,
    presets,
    secondary_lenses,
    whole_number,
)
from custom_components.tapo_kasa.switch import TapoKasaSwitchEntityDescription
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_FRIENDLY_NAME,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity_component import DATA_INSTANCES

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    NO_SUCH_METHOD,
    REFUSED,
    advance,
    flow_sources,
    setup_integration,
)
from .fake_device import FakeCall, FakeDevice
from .wire_passthrough import PassthroughWire

# Entities of the camera reached directly and of the camera paired with a hub.
PRIVACY_MODE: Final = "switch.living_room_camera_privacy_mode"
LED: Final = "switch.living_room_camera_led"
HUB_LED: Final = "switch.hallway_hub_led"
CHILD_LED: Final = "switch.garden_camera_led"

# Fixtures of a chime with two paired doorbells and of a dual-lens camera.
CHIME_FIXTURE: Final = "chime_d100c"
DUAL_LENS_FIXTURE: Final = "camera_c246d"

# Doorbells paired with the chime of the fixture, and one paired later.
FRONT_DOORBELL: Final = "02-00-00-00-D2-25"
BACK_DOORBELL: Final = "02-00-00-00-D2-30"
SIDE_DOORBELL: Final = "02-00-00-00-D2-40"

# Switches of the chime for each of its doorbells, in pairing order.
FRONT_RING: Final = "switch.hallway_chime_doorbell_1_ring"
BACK_RING: Final = "switch.hallway_chime_doorbell_2_ring"
SIDE_RING: Final = "switch.hallway_chime_doorbell_3_ring"

# Delay after which a device that applies a setting late is read again.
LATE: Final = timedelta(seconds=5)

# Switch made up for each lens of a camera beyond the first, written under the
# number of its lens.
LENS_SWITCH: Final = TapoKasaSwitchEntityDescription(
    key="lens",
    query=catalog.LENSES,
    path=("system",),
    members_fn=secondary_lenses,
    method="setLensConfig",
    write_path=("system", MEMBER, "enabled"),
)

# Identity of a camera made up for the tests of the member functions.
INFO: Final = TapoKasaDeviceInfo(
    device_id="0000000000000000000000000000000000000001",
    mac="",
    model="C246D",
    name="Test camera",
    device_type="SMART.IPCAMERA",
    kind=TapoKasaDeviceKind.CAMERA,
    hw_version=None,
    sw_version=None,
)


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the platform that stands in for all of them."""
    return [Platform.SWITCH]


def _online(device: FakeDevice, online: bool) -> None:
    """Make a hub report the camera paired with it as reachable or not."""
    listing = device.responses["getChildDeviceList"]
    device.set(
        "getChildDeviceList",
        listing
        | {
            "child_device_list": [
                entry | {"online": online}
                if entry["device_id"] == HUB_CAMERA_ID
                else entry
                for entry in listing["child_device_list"]
            ]
        },
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_device_info(init_integration: TapoKasaConfigEntry) -> None:
    """Test the device information of a hub and of the camera paired with it."""
    root, child = (
        coordinator.device.info
        for coordinator in init_integration.runtime_data.coordinators.values()
    )

    assert device_identifier(ENTRY_ID, root) == ENTRY_ID
    assert build_device_info(ENTRY_ID, root) == DeviceInfo(
        identifiers={(DOMAIN, ENTRY_ID)},
        connections={(CONNECTION_NETWORK_MAC, "02:00:00:00:a2:00")},
        manufacturer=MANUFACTURER,
        model="H200",
        name="Hallway hub",
        hw_version="1.0",
        sw_version="1.3.6 Build 240829 Rel.71119n",
        via_device_id=None,
    )
    assert build_device_info(ENTRY_ID, child, via_device_id="hub") == DeviceInfo(
        identifiers={(DOMAIN, f"{ENTRY_ID}_{HUB_CAMERA_ID}")},
        connections={(CONNECTION_NETWORK_MAC, "02:00:00:00:c4:20")},
        manufacturer=MANUFACTURER,
        model="C420",
        name="Garden camera",
        hw_version="1.0",
        sw_version="1.2.9 Build 20250310 rel.48211",
        via_device_id="hub",
    )
    assert build_device_info(ENTRY_ID, replace(child, mac="")).connections == set()


async def test_entity_added_when_its_value_appears(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that an entity is created, once, when the device starts reporting it."""
    reported = fake_device.responses["getLensMaskConfig"]
    fake_device.set("getLensMaskConfig", NO_SUCH_METHOD)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(PRIVACY_MODE) is None
    assert hass.states.get(LED).state == STATE_ON

    fake_device.set("getLensMaskConfig", reported)
    await advance(hass, freezer)
    assert hass.states.get(PRIVACY_MODE).state == STATE_OFF

    entities = er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
    await advance(hass, freezer)
    assert er.async_entries_for_config_entry(entity_registry, ENTRY_ID) == entities


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_device_does_not_answer(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera_wire: PassthroughWire
) -> None:
    """Test that the entities follow a device that stops answering, then answers."""
    camera_wire.fail(*[ClientConnectionError()] * 4)
    await advance(hass, freezer)
    assert hass.states.get(PRIVACY_MODE).state == STATE_UNAVAILABLE
    assert hass.states.get(LED).state == STATE_UNAVAILABLE

    await advance(hass, freezer)
    assert hass.states.get(PRIVACY_MODE).state == STATE_OFF
    assert hass.states.get(LED).state == STATE_ON


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_value_is_not_reported(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fake_device: FakeDevice
) -> None:
    """Test that an entity whose read stops answering is the only one affected."""
    reported = fake_device.responses["getLedStatus"]
    fake_device.set("getLedStatus", NO_SUCH_METHOD)
    await advance(hass, freezer)
    assert hass.states.get(LED).state == STATE_UNAVAILABLE
    assert hass.states.get(PRIVACY_MODE).state == STATE_OFF

    fake_device.set("getLedStatus", reported)
    await advance(hass, freezer)
    assert hass.states.get(LED).state == STATE_ON


@pytest.mark.usefixtures("init_integration")
async def test_write_refused(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test the translated error of a write the device refuses."""
    fake_device.set("setLensMaskConfig", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: PRIVACY_MODE},
            blocking=True,
        )

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "method_refused"
    assert raised.value.translation_placeholders == {
        "method": "setLensMaskConfig",
        "code": str(REFUSED),
    }
    assert hass.states.get(PRIVACY_MODE).state == STATE_OFF
    assert not flow_sources(hass)


@pytest.mark.usefixtures("init_integration")
async def test_write_with_refused_credentials(
    hass: HomeAssistant, camera_wire: PassthroughWire
) -> None:
    """Test that a write the device no longer lets in asks for the credentials."""
    camera_wire.username = "other"
    camera_wire.expire()

    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: PRIVACY_MODE},
            blocking=True,
        )
    await hass.async_block_till_done()

    assert raised.value.translation_key == "invalid_auth"
    assert flow_sources(hass) == [SOURCE_REAUTH]


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_child_follows_reachability_reported_by_hub(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a paired camera the hub loses, then finds again, between its reads."""
    child = init_integration.runtime_data.coordinators[HUB_CAMERA_ID]
    assert hass.states.get(CHILD_LED).state == STATE_ON

    _online(fake_device, False)
    await advance(hass, freezer)
    assert hass.states.get(CHILD_LED).state == STATE_UNAVAILABLE
    assert hass.states.get(HUB_LED).state == STATE_ON
    with pytest.raises(HomeAssistantError) as raised:
        await async_execute(child, child.device.async_call("setLedStatus"))
    assert raised.value.translation_key == "child_offline"
    assert not fake_device.children[HUB_CAMERA_ID].requests("setLedStatus")

    _online(fake_device, True)
    await advance(hass, freezer)
    assert hass.states.get(CHILD_LED).state == STATE_ON
    assert len(fake_device.children[HUB_CAMERA_ID].requests("getDeviceInfo")) == 1


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("init_integration")
async def test_child_follows_hub_that_does_not_answer(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
) -> None:
    """Test a paired camera whose hub stops answering, then answers again.

    The camera follows its hub at once, without a read of its own.
    """
    child = fake_device.children[HUB_CAMERA_ID]
    camera_wire.fail(*[ClientConnectionError()] * 4)
    await advance(hass, freezer)
    assert hass.states.get(HUB_LED).state == STATE_UNAVAILABLE
    assert hass.states.get(CHILD_LED).state == STATE_UNAVAILABLE
    reads = len(child.requests("getDeviceInfo"))

    await advance(hass, freezer)
    assert hass.states.get(HUB_LED).state == STATE_ON
    assert hass.states.get(CHILD_LED).state == STATE_ON
    assert len(child.requests("getDeviceInfo")) == reads


@pytest.fixture(name="descriptions")
def descriptions_fixture() -> tuple[TapoKasaSwitchEntityDescription, ...]:
    """Return the switch descriptions of the test, those of the platform."""
    return switch.SWITCHES


@pytest.fixture(name="patched_descriptions", autouse=True)
def patched_descriptions_fixture(
    descriptions: tuple[TapoKasaSwitchEntityDescription, ...],
) -> Generator[None]:
    """Give the switch platform the descriptions of the test."""
    with patch.object(switch, "SWITCHES", descriptions):
        yield


def _entity(hass: HomeAssistant, entity_id: str) -> TapoKasaEntity:
    """Return the object of an entity of the switch platform."""
    entity = hass.data[DATA_INSTANCES][SWITCH_DOMAIN].get_entity(entity_id)
    assert isinstance(entity, TapoKasaEntity)
    return entity


def _entity_id(entity_registry: er.EntityRegistry, unique_id: str) -> str | None:
    """Return the entity id of a switch of the integration by its unique id."""
    return entity_registry.async_get_entity_id(SWITCH_DOMAIN, DOMAIN, unique_id)


def _snapshot(**values: Any) -> TapoKasaSnapshot:
    """Return a snapshot of the made-up camera holding some results."""
    return TapoKasaSnapshot(info=INFO, values=values)


def _ring_settings(_params: Any) -> JsonObject:
    """Return the ringtone settings a chime answers for any of its doorbells."""
    return {"type": "Doorbell Ring 1", "volume": "5", "duration": 10, "on_off": 1}


def _reads(device: FakeDevice) -> int:
    """Return how many times a camera was read so far."""
    return len(device.requests("getDeviceInfo"))


async def _switch(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """Switch an entity on or off and wait for the outcome."""
    await hass.services.async_call(
        SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


@pytest.mark.parametrize(
    ("value", "number", "count"),
    [
        (12, 12, 12),
        ("12", 12, 12),
        ("-57", -57, None),
        ("+5", 5, 5),
        (-1, -1, None),
        ("9" * 18, int("9" * 18), int("9" * 18)),
        ("9" * 19, None, None),
        ("9" * 5000, None, None),
        ("1.5", None, None),
        (" 12", None, None),
        ("1_2", None, None),
        ("\u0663", None, None),
        ("", None, None),
        (True, None, None),
        (1.0, None, None),
        (None, None, None),
    ],
)
def test_whole_numbers(value: Any, number: int | None, count: int | None) -> None:
    """Test how a whole number the wire spells as a number or as digits is read."""
    assert integer(value) == number
    assert whole_number(value) == count


@pytest.mark.parametrize(
    ("lenses", "lens"),
    [((), None), ((1,), None), ((1, 2), 1), ((2, 1), 1), ((2, 3), 2)],
)
def test_main_lens(lenses: tuple[int, ...], lens: int | None) -> None:
    """Test which lens the settings of a camera are written for."""
    assert main_lens(lenses) == lens


def test_member_functions() -> None:
    """Test the members listed by a chime, a multi-lens camera and a pan and tilt camera."""
    assert chime_doorbells(
        _snapshot(chime_alarms={FRONT_DOORBELL: {}, BACK_DOORBELL: {}})
    ) == {FRONT_DOORBELL: "1", BACK_DOORBELL: "2"}
    assert chime_doorbells(
        _snapshot(
            chime_pairs={"mac_list": [{}, FRONT_DOORBELL, BACK_DOORBELL]},
            chime_alarms={BACK_DOORBELL: {}},
        )
    ) == {BACK_DOORBELL: "3"}
    assert secondary_lenses(
        _snapshot(
            lenses={
                "system": {
                    "chn_info": [
                        {"chn_info_1": {"chn_id": 1, "chn_alias": "Fixed lens"}},
                        "unexpected",
                        {"chn_id": "2"},
                        {
                            "chn_info_2": {
                                "chn_id": 2,
                                "chn_alias": "",
                                "chn_name": "Tele",
                            }
                        },
                        {"chn_id": 3},
                    ]
                }
            }
        )
    ) == {"2": "Tele", "3": "3"}
    assert secondary_lenses(
        _snapshot(lenses={"system": {"chn_info": [{"chn_id": 2}, {"chn_id": 1}]}})
    ) == {"2": "2"}
    assert secondary_lenses(
        _snapshot(lenses={"system": {"chn_info": [{"chn_id": 3}, {"chn_id": 2}]}})
    ) == {"2": "2"}
    assert presets(
        _snapshot(
            presets={
                "preset": {
                    "preset": {"id": ["1", "2", 3], "name": ["Door", "Window", "Gate"]}
                }
            }
        )
    ) == {"1": "Door", "2": "Window"}
    empty = _snapshot()
    assert chime_doorbells(empty) == {}
    assert secondary_lenses(empty) == {}
    assert presets(empty) == {}


@pytest.mark.usefixtures("init_integration")
async def test_write_refused_for_a_reason(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test that a refusal whose code tells the reason is translated by it."""
    fake_device.set("setLensMaskConfig", -64324)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, PRIVACY_MODE)

    assert raised.value.translation_key == "privacy_mode_on"
    assert raised.value.translation_placeholders == {}


@pytest.mark.usefixtures("init_integration")
async def test_write_reloads_entry_when_login_scheme_changed(
    hass: HomeAssistant, camera_wire: PassthroughWire
) -> None:
    """Test a write to a device whose firmware replaced the login scheme."""
    camera_wire.spake_only = True
    camera_wire.expire()

    with (
        patch.object(hass.config_entries, "async_schedule_reload") as reload,
        pytest.raises(HomeAssistantError) as raised,
    ):
        await _switch(hass, SERVICE_TURN_ON, PRIVACY_MODE)

    assert raised.value.translation_key == "unsupported_device"
    reload.assert_called_once_with(ENTRY_ID)
    assert not flow_sources(hass)


@pytest.mark.parametrize("fixture_name", [CHIME_FIXTURE])
async def test_entities_per_doorbell(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the entities of each doorbell paired with a chime, as pairs change."""
    assert _entity_id(
        entity_registry, f"{ENTRY_ID}_doorbell_ring_{FRONT_DOORBELL}"
    ) == (FRONT_RING)
    assert _entity_id(entity_registry, f"{ENTRY_ID}_doorbell_ring_{BACK_DOORBELL}") == (
        BACK_RING
    )
    assert _entity(hass, BACK_RING).translation_placeholders == {"member": "2"}
    assert hass.states.get(BACK_RING).attributes[ATTR_FRIENDLY_NAME] == (
        "Hallway chime Doorbell 2 ring"
    )

    # The settings of a doorbell are read once the chime lists it, so a
    # change of the pairs shows after two reads.
    fake_device.set("get_pair_list", {"mac_list": [FRONT_DOORBELL]})
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(FRONT_RING).state == STATE_ON
    assert hass.states.get(BACK_RING).state == STATE_UNAVAILABLE

    fake_device.set(
        "get_pair_list", {"mac_list": [FRONT_DOORBELL, BACK_DOORBELL, SIDE_DOORBELL]}
    )
    fake_device.set("get_chime_alarm_configure", _ring_settings)
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(BACK_RING).state == STATE_ON
    assert hass.states.get(SIDE_RING).state == STATE_ON
    assert _entity(hass, SIDE_RING).unique_id == (
        f"{ENTRY_ID}_doorbell_ring_{SIDE_DOORBELL}"
    )

    entities = er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
    await advance(hass, freezer)
    assert er.async_entries_for_config_entry(entity_registry, ENTRY_ID) == entities
    assert len(entities) == 4


@pytest.mark.parametrize("fixture_name", [DUAL_LENS_FIXTURE])
@pytest.mark.parametrize("descriptions", [(LENS_SWITCH,)])
async def test_entities_per_lens(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the entities of each lens of a dual-lens camera beyond the first."""
    assert _entity_id(entity_registry, f"{ENTRY_ID}_lens_1") is None
    assert (moving := _entity_id(entity_registry, f"{ENTRY_ID}_lens_2")) is not None
    assert _entity(hass, moving).translation_placeholders == {"member": "Moving lens"}
    assert hass.states.get(moving).state == STATE_OFF

    fake_device.set("setLensConfig", {})
    await _switch(hass, SERVICE_TURN_ON, moving)
    assert fake_device.requests("setLensConfig") == [
        FakeCall("setLensConfig", {"system": {"2": {"enabled": "on"}}})
    ]

    fixed, _ = (lenses := fake_device.responses["getAllChnInfo"])["system"]["chn_info"]
    fake_device.set(
        "getAllChnInfo", lenses | {"system": {"chn_info": [fixed, {"chn_id": 3}]}}
    )
    await advance(hass, freezer)
    assert hass.states.get(moving).state == STATE_UNAVAILABLE
    assert (third := _entity_id(entity_registry, f"{ENTRY_ID}_lens_3")) is not None
    assert _entity(hass, third).translation_placeholders == {"member": "3"}
    assert hass.states.get(third).state == STATE_OFF


@pytest.mark.parametrize(
    "descriptions",
    [
        (
            replace(
                LENS_SWITCH,
                key="gated",
                query=catalog.LED,
                path=("led",),
                members_fn=None,
                component="ptz",
            ),
            replace(
                LENS_SWITCH,
                key="gated_out",
                query=catalog.LED,
                path=("led",),
                members_fn=None,
                component="absent",
            ),
            TapoKasaSwitchEntityDescription(
                key="derived",
                query=catalog.LED,
                path=("led", "config", "enabled"),
                value_fn=str.upper,
                on_value="ON",
                method="setLedStatus",
            ),
        )
    ],
)
async def test_component_and_derived_value(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test an entity gated on a component and one showing a derived value."""
    assert _entity_id(entity_registry, f"{ENTRY_ID}_gated") is not None
    assert _entity_id(entity_registry, f"{ENTRY_ID}_gated_out") is None
    derived = _entity_id(entity_registry, f"{ENTRY_ID}_derived")
    assert hass.states.get(derived).state == STATE_ON
    assert _entity(hass, derived).translation_placeholders == {}


@pytest.mark.parametrize(
    "descriptions",
    [
        (
            TapoKasaSwitchEntityDescription(
                key="native",
                query=catalog.LED,
                path=("led", "config", "enabled"),
                method="set",
                native=True,
                refresh_delay=LATE,
            ),
        )
    ],
)
async def test_native_write_read_again_later(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a write through a native verb to a device that applies it late."""
    entity_id = _entity_id(entity_registry, f"{ENTRY_ID}_native")
    reads = _reads(fake_device)

    await _switch(hass, SERVICE_TURN_OFF, entity_id)
    await _switch(hass, SERVICE_TURN_ON, entity_id)
    assert fake_device.requests("set") == [
        FakeCall("set", {"led": {"config": {"enabled": "off"}}}),
        FakeCall("set", {"led": {"config": {"enabled": "on"}}}),
    ]
    assert _reads(fake_device) == reads + 2

    # The latest write decides when the device is read again, once.
    await advance(hass, freezer, LATE)
    assert _reads(fake_device) == reads + 3
    await advance(hass, freezer, LATE)
    assert _reads(fake_device) == reads + 3

    await _switch(hass, SERVICE_TURN_OFF, entity_id)
    assert await hass.config_entries.async_unload(ENTRY_ID)
    await advance(hass, freezer, LATE)
    assert _reads(fake_device) == reads + 4


@pytest.mark.parametrize(
    "descriptions",
    [
        (
            TapoKasaSwitchEntityDescription(
                key="unread",
                query=catalog.LED,
                path=("led", "config", "enabled"),
                method="setLedStatus",
                refresh=False,
            ),
        )
    ],
)
async def test_write_without_read(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a write that changes nothing the device reports."""
    reads = _reads(fake_device)

    await _switch(
        hass, SERVICE_TURN_OFF, _entity_id(entity_registry, f"{ENTRY_ID}_unread")
    )

    assert fake_device.requests("setLedStatus") == [
        FakeCall("setLedStatus", {"led": {"config": {"enabled": "off"}}})
    ]
    assert _reads(fake_device) == reads


@pytest.mark.usefixtures("init_integration")
async def test_motor_move(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test the moves of the pan and tilt motor, by method and by native verb."""
    entity = _entity(hass, LED)
    move = {"motor": {"move": {"x_coord": "10", "y_coord": "0"}}}
    reads = _reads(fake_device)

    await entity._async_move(TapoKasaRequest(method="motorMove", params=move))
    await entity._async_move(TapoKasaRequest(method="do", params=move), native=True)

    assert fake_device.requests("motorMove") == [FakeCall("motorMove", move)]
    assert fake_device.requests("do") == [FakeCall("do", move)]
    assert _reads(fake_device) == reads

    fake_device.set("motorMove", -64304)
    with pytest.raises(HomeAssistantError) as raised:
        await entity._async_move(TapoKasaRequest(method="motorMove", params=move))
    assert raised.value.translation_key == "motor_end_stop"
