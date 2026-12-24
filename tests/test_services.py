"""Tests of the actions of the Tapo / Kasa integration."""

from typing import Any, Final

from custom_components.tapo_kasa.client import catalog
from custom_components.tapo_kasa.const import DOMAIN
from custom_components.tapo_kasa.coordinator import TapoKasaConfigEntry
from custom_components.tapo_kasa.services import (
    SERVICE_DELETE_PRESET,
    SERVICE_SAVE_PRESET,
    SERVICE_SET_RECORD_PLAN,
)
from freezegun.api import FrozenDateTimeFactory
import probatio
import pytest

from homeassistant.const import ATTR_DEVICE_ID, ATTR_ENTITY_ID, ATTR_NAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    NO_SUCH_METHOD,
    REFUSED,
    advance,
    give_up,
)
from .fake_device import FakeCall, FakeDevice

pytestmark = pytest.mark.usefixtures("init_integration")

# Fixture name -> camera the actions are called on: the one of the mains
# pan and tilt camera, of the minimal camera and of the camera paired with
# the hub.
CAMERAS: Final = {
    "camera_c225": "camera.living_room_camera",
    "camera_c100": "camera.workshop_camera",
    "camera_c246d": "camera.driveway_camera",
    HUB_FIXTURE: "camera.garden_camera",
}

# Schedule of a day as the simulated cameras report it: on motion all day.
ALL_DAY_ON_MOTION: Final = '["0000-2400:2"]'

# Schedule of a day changed in the Tapo app since the latest refresh.
CHANGED_IN_APP: Final = '["0800-1000:1"]'

# Days of the week, as the actions and the wire name them.
WEEK: Final = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the camera platform."""
    return [Platform.CAMERA]


@pytest.fixture(name="camera")
def camera_fixture(fixture_name: str) -> str:
    """Return the camera the actions are called on."""
    return CAMERAS[fixture_name]


@pytest.fixture(name="device")
def device_fixture(fake_device: FakeDevice, fixture_name: str) -> FakeDevice:
    """Return the simulated device behind the camera the actions are called on."""
    return (
        fake_device.children[HUB_CAMERA_ID]
        if fixture_name == HUB_FIXTURE
        else fake_device
    )


async def _call(
    hass: HomeAssistant, entity_id: str, service: str, data: dict[str, Any]
) -> None:
    """Call an action of the integration on a camera and wait for the outcome."""
    await hass.services.async_call(
        DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


def _record_plan(**days: str) -> FakeCall:
    """Return the write of a recording schedule, switched on."""
    return FakeCall(
        "setRecordPlan", {"record_plan": {"chn1_channel": {"enabled": "on", **days}}}
    )


async def test_save_preset(
    hass: HomeAssistant, camera: str, fake_device: FakeDevice
) -> None:
    """Test that a preset is saved under the name given, without spaces around."""
    await _call(hass, camera, SERVICE_SAVE_PRESET, {ATTR_NAME: " Garage 2 "})

    assert fake_device.requests("addMotorPostion") == [
        FakeCall(
            "addMotorPostion",
            {"preset": {"set_preset": {"name": "Garage 2", "save_ptz": "1"}}},
        )
    ]


@pytest.mark.parametrize(
    ("fixture_name", "name", "key", "placeholders"),
    [
        ("camera_c225", "12", "service_preset_name_digits", {"name": "12"}),
        ("camera_c100", "Garage", "service_presets_unsupported", {}),
    ],
)
async def test_save_preset_invalid(
    hass: HomeAssistant,
    camera: str,
    fake_device: FakeDevice,
    name: str,
    key: str,
    placeholders: dict[str, str],
) -> None:
    """Test the names and the cameras a preset cannot be saved with."""
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, camera, SERVICE_SAVE_PRESET, {ATTR_NAME: name})

    assert raised.value.translation_key == key
    assert raised.value.translation_placeholders == placeholders
    assert not fake_device.writes()


@pytest.mark.parametrize(
    ("service", "data"),
    [
        (SERVICE_SAVE_PRESET, {ATTR_NAME: "  "}),
        (SERVICE_DELETE_PRESET, {"preset": ""}),
        (SERVICE_SET_RECORD_PLAN, {}),
        (
            SERVICE_SET_RECORD_PLAN,
            {
                "enabled": True,
                "monday": [{"start": "08:00", "end": "09:00", "mode": "always"}],
            },
        ),
        (
            SERVICE_SET_RECORD_PLAN,
            {"enabled": True, "monday": [{"start": "25:00", "end": "09:00"}]},
        ),
    ],
)
async def test_schema(
    hass: HomeAssistant,
    camera: str,
    fake_device: FakeDevice,
    service: str,
    data: dict[str, Any],
) -> None:
    """Test the data the schemas of the actions refuse."""
    with pytest.raises(probatio.Invalid):
        await _call(hass, camera, service, data)

    assert not fake_device.writes()


@pytest.mark.parametrize(("preset", "identifier"), [("2", "2"), ("Front door", "1")])
async def test_delete_preset(
    hass: HomeAssistant,
    camera: str,
    fake_device: FakeDevice,
    preset: str,
    identifier: str,
) -> None:
    """Test that a preset is deleted by identifier or by name."""
    await _call(hass, camera, SERVICE_DELETE_PRESET, {"preset": preset})

    assert fake_device.requests("deletePreset") == [
        FakeCall("deletePreset", {"preset": {"remove_preset": {"id": [identifier]}}})
    ]


@pytest.mark.parametrize(
    ("fixture_name", "preset", "key", "placeholders"),
    [
        ("camera_c225", "Garage", "service_preset_unknown", {"preset": "Garage"}),
        ("camera_c225", "Same", "service_preset_ambiguous", {"preset": "Same"}),
        ("camera_c100", "1", "service_presets_unsupported", {}),
    ],
)
async def test_delete_preset_invalid(
    hass: HomeAssistant,
    camera: str,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    preset: str,
    key: str,
    placeholders: dict[str, str],
) -> None:
    """Test the presets that cannot be deleted.

    The pan and tilt camera holds two presets named the same, beyond its
    usual ones.
    """
    fake_device.set(
        "getPresetConfig",
        {
            "preset": {
                "preset": {
                    "id": ["1", "2", "3", "4"],
                    "name": ["Front door", "Window", "Same", "Same"],
                }
            }
        },
    )
    await advance(hass, freezer)

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, camera, SERVICE_DELETE_PRESET, {"preset": preset})

    assert raised.value.translation_key == key
    assert raised.value.translation_placeholders == placeholders
    assert not fake_device.writes()


async def test_save_preset_refused(
    hass: HomeAssistant, camera: str, fake_device: FakeDevice
) -> None:
    """Test that a camera that refuses a preset raises a translated error."""
    fake_device.set("addMotorPostion", -64306)

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, camera, SERVICE_SAVE_PRESET, {ATTR_NAME: "Garage"})

    assert raised.value.translation_key == "presets_full"


@pytest.mark.parametrize("fixture_name", ["camera_c225", HUB_FIXTURE])
async def test_record_plan_switch(
    hass: HomeAssistant, camera: str, device: FakeDevice
) -> None:
    """Test that a recording schedule given no day only writes the switch."""
    await _call(hass, camera, SERVICE_SET_RECORD_PLAN, {"enabled": False})

    assert device.requests("setRecordPlan") == [
        FakeCall("setRecordPlan", {"record_plan": {"chn1_channel": {"enabled": "off"}}})
    ]


@pytest.mark.parametrize("fixture_name", ["camera_c225", "camera_c100"])
async def test_record_plan_days(
    hass: HomeAssistant, camera: str, fake_device: FakeDevice
) -> None:
    """Test that a recording schedule writes the whole week.

    The ranges of a day are written in the order of the day, an end at
    00:00 is the end of the day, an empty list clears a day, and the days
    left out are written back as the camera reports them just before the
    write, a change made since the latest refresh included.
    """
    fake_device.set(
        "getRecordPlan",
        {
            "record_plan": {
                "chn1_channel": {
                    "enabled": "on",
                    **dict.fromkeys(WEEK, ALL_DAY_ON_MOTION),
                    "tuesday": CHANGED_IN_APP,
                }
            }
        },
    )

    await _call(
        hass,
        camera,
        SERVICE_SET_RECORD_PLAN,
        {
            "enabled": True,
            "monday": [
                {"start": "18:00", "end": "00:00", "mode": "motion"},
                {"start": "00:00", "end": "07:00", "mode": "continuous"},
                {"start": "07:00:00", "end": "09:30", "mode": "motion"},
            ],
            "sunday": [],
        },
    )

    assert fake_device.requests("setRecordPlan") == [
        _record_plan(
            monday='["0000-0700:1","0700-0930:2","1800-2400:2"]',
            tuesday=CHANGED_IN_APP,
            wednesday=ALL_DAY_ON_MOTION,
            thursday=ALL_DAY_ON_MOTION,
            friday=ALL_DAY_ON_MOTION,
            saturday=ALL_DAY_ON_MOTION,
            sunday="[]",
        )
    ]


async def test_record_plan_week(
    hass: HomeAssistant, camera: str, fake_device: FakeDevice
) -> None:
    """Test that a recording schedule given every day is written without a read."""
    sent = len(fake_device.requests())

    await _call(
        hass,
        camera,
        SERVICE_SET_RECORD_PLAN,
        {"enabled": True, **{day: [] for day in WEEK}},
    )

    assert fake_device.requests()[sent].method == "setRecordPlan"
    assert fake_device.requests("setRecordPlan") == [
        _record_plan(**dict.fromkeys(WEEK, "[]"))
    ]


async def test_record_plan_read_refused(
    hass: HomeAssistant, camera: str, fake_device: FakeDevice
) -> None:
    """Test a camera that refuses to report its schedule before a day is changed."""
    fake_device.set("getRecordPlan", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _call(
            hass, camera, SERVICE_SET_RECORD_PLAN, {"enabled": True, "monday": []}
        )

    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": "getRecordPlan"}
    assert not fake_device.writes()


@pytest.mark.parametrize(("fixture_name", "stream_account"), [("camera_c246d", True)])
async def test_once_per_device(
    hass: HomeAssistant, device_registry: dr.DeviceRegistry, fake_device: FakeDevice
) -> None:
    """Test that an action targeting a device acts on it once.

    The dual-lens camera with a camera account has a camera entity per
    lens, both of which act on the whole device.
    """
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, ENTRY_ID), ENTRY_ID
    )
    assert device is not None
    assert len(hass.states.async_entity_ids("camera")) == 2

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SAVE_PRESET,
        {ATTR_DEVICE_ID: device.id, ATTR_NAME: "Gate"},
        blocking=True,
    )

    assert fake_device.requests("addMotorPostion") == [
        FakeCall(
            "addMotorPostion",
            {"preset": {"set_preset": {"name": "Gate", "save_ptz": "1"}}},
        )
    ]


@pytest.mark.parametrize(
    ("ranges", "key", "placeholders"),
    [
        (
            [{"start": "07:00:30", "end": "09:00", "mode": "motion"}],
            "service_record_range_minutes",
            {"range": "07:00:30-09:00:00"},
        ),
        (
            [{"start": "09:00", "end": "07:00", "mode": "motion"}],
            "service_record_range_order",
            {"range": "09:00-07:00"},
        ),
        (
            [{"start": "07:00", "end": "07:00", "mode": "motion"}],
            "service_record_range_order",
            {"range": "07:00-07:00"},
        ),
        (
            [
                {"start": "12:00", "end": "00:00", "mode": "motion"},
                {"start": "07:00", "end": "12:01", "mode": "continuous"},
            ],
            "service_record_range_overlap",
            {"range": "12:00-24:00"},
        ),
    ],
)
async def test_record_plan_invalid(
    hass: HomeAssistant,
    camera: str,
    fake_device: FakeDevice,
    ranges: list[dict[str, str]],
    key: str,
    placeholders: dict[str, str],
) -> None:
    """Test the time ranges a recording schedule cannot hold."""
    with pytest.raises(ServiceValidationError) as raised:
        await _call(
            hass, camera, SERVICE_SET_RECORD_PLAN, {"enabled": True, "friday": ranges}
        )

    assert raised.value.translation_key == key
    assert raised.value.translation_placeholders == placeholders
    assert not fake_device.writes()


async def test_record_plan_unsupported(
    hass: HomeAssistant,
    camera: str,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera that no longer reports its recording schedule.

    The schedule last read is written over until its read is given up.
    """
    fake_device.set("getRecordPlan", NO_SUCH_METHOD)
    await give_up(
        hass, freezer, init_integration.runtime_data.device, catalog.RECORD_PLAN
    )

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, camera, SERVICE_SET_RECORD_PLAN, {"enabled": True})

    assert raised.value.translation_key == "service_record_plan_unsupported"
    assert not fake_device.writes()


async def test_record_plan_refused(
    hass: HomeAssistant, camera: str, fake_device: FakeDevice
) -> None:
    """Test that a camera that refuses its schedule raises a translated error."""
    fake_device.set("setRecordPlan", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, camera, SERVICE_SET_RECORD_PLAN, {"enabled": True})

    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": "setRecordPlan"}
