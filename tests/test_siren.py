"""Tests of the siren platform of the Tapo / Kasa integration."""

from datetime import timedelta
from typing import Any, Final

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa.client import JsonObject
from custom_components.tapo_kasa.const import DOMAIN
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.siren import DOMAIN as SIREN_DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import (
    ATTR_ASSUMED_STATE,
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .conftest import (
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

# Sirens of the default camera, of the hub and of the camera paired with it.
CAMERA_SIREN: Final = "siren.living_room_camera_siren"
HUB_SIREN: Final = "siren.hallway_hub_siren"
CHILD_SIREN: Final = "siren.garden_camera_siren"

# Payloads of the manual alarm of a camera.
MANUAL_START: Final = {"msg_alarm": {"manual_msg_alarm": {"action": "start"}}}
MANUAL_STOP: Final = {"msg_alarm": {"manual_msg_alarm": {"action": "stop"}}}

# Status of a silent siren, and of one that sounds for a few seconds more.
SILENT: Final = {"status": "off", "time_left": 0}
SOUNDING: Final = {"status": "on", "time_left": 5}

# Error code of a method a camera does not have, which it also answers to a
# manual alarm it does not accept.
UNSUPPORTED: Final = -40106

# Error code by which a camera refuses an order while its privacy mode is on.
PRIVACY_MODE: Final = -64324

# Error code by which a camera refuses the credentials of a request.
REFUSED_CREDENTIALS: Final = -40412


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the siren platform."""
    return [Platform.SIREN]


def _status_follows_writes(device: FakeDevice) -> None:
    """Make a device report the siren status it was last given."""

    def store(params: JsonObject) -> int:
        """Accept the status and report it from now on."""
        status = next(iter(params.values()))["status"]
        device.set("getSirenStatus", {"status": status, "time_left": 120})
        return 0

    device.set("setSirenStatus", store)


async def _switch(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """Turn a siren on or off."""
    await hass.services.async_call(
        SIREN_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


def _reads(device: FakeDevice, method: str = "getSirenStatus") -> int:
    """Return how many times a device was asked a read, its siren status by default."""
    return len(device.requests(method))


@pytest.mark.parametrize(
    "fixture_name",
    ["camera_c225", "camera_c100", "camera_c246d", "doorbell_d225", HUB_FIXTURE],
)
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the sirens of cameras, of a doorbell and of a hub with its camera.

    The registry entries are those a user gets: every siren is enabled by
    default.
    """
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_has_no_siren(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test that a chime gets no siren."""
    assert init_integration.state is ConfigEntryState.LOADED
    assert hass.states.async_entity_ids(SIREN_DOMAIN) == []


@pytest.mark.parametrize(
    ("fixture_name", "child_id", "entity_id", "module", "reported"),
    [
        pytest.param(HUB_FIXTURE, None, HUB_SIREN, "siren", True, id="hub"),
        pytest.param(
            HUB_FIXTURE, HUB_CAMERA_ID, CHILD_SIREN, "msg_alarm", True, id="hub_camera"
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            CHILD_SIREN,
            "msg_alarm",
            False,
            id="hub_camera_without_status",
        ),
        pytest.param("camera_c225", None, CAMERA_SIREN, "msg_alarm", True, id="camera"),
    ],
)
async def test_switched_by_status(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str | None,
    entity_id: str,
    module: str,
    reported: bool,
) -> None:
    """Test a siren switched by its status, which the device reports or not.

    A camera paired with a hub takes no manual alarm, even when it does not
    report the status of its siren: its siren then stays in an assumed,
    unknown state.
    """
    device = fake_device.children[child_id] if child_id else fake_device
    device.set("getSirenStatus", SILENT if reported else NO_SUCH_METHOD)
    await setup_integration(hass, mock_config_entry)
    state = hass.states.get(entity_id)
    assert state.state == (STATE_OFF if reported else STATE_UNKNOWN)
    assert state.attributes.get(ATTR_ASSUMED_STATE) is (None if reported else True)
    _status_follows_writes(device)

    await _switch(hass, SERVICE_TURN_ON, entity_id)
    assert hass.states.get(entity_id).state == (STATE_ON if reported else STATE_UNKNOWN)
    await _switch(hass, SERVICE_TURN_OFF, entity_id)
    assert hass.states.get(entity_id).state == (
        STATE_OFF if reported else STATE_UNKNOWN
    )

    assert device.writes() == [
        FakeCall("setSirenStatus", {module: {"status": "on"}}),
        FakeCall("setSirenStatus", {module: {"status": "off"}}),
    ]


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test the alarm of a camera that does not report it, sounded by hand.

    The camera is read again after each order.
    """
    state = hass.states.get(CAMERA_SIREN)
    assert state.state == STATE_UNKNOWN
    assert state.attributes[ATTR_ASSUMED_STATE] is True

    for service in (SERVICE_TURN_ON, SERVICE_TURN_OFF):
        reads = _reads(fake_device, "getAlertConfig")
        await _switch(hass, service, CAMERA_SIREN)
        assert _reads(fake_device, "getAlertConfig") > reads

    assert fake_device.writes() == [
        FakeCall("do", MANUAL_START),
        FakeCall("do", MANUAL_STOP),
    ]
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_refused(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test that a refused manual alarm is sent again as a status change."""
    fake_device.set("do", UNSUPPORTED)
    fake_device.set("setSirenStatus", {})
    reads = _reads(fake_device, "getAlertConfig")

    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)

    assert _reads(fake_device, "getAlertConfig") > reads
    assert fake_device.writes() == [
        FakeCall("do", MANUAL_START),
        FakeCall("setSirenStatus", {"msg_alarm": {"status": "on"}}),
    ]


@pytest.mark.parametrize(
    ("code", "key", "placeholders"),
    [
        pytest.param(
            UNSUPPORTED,
            "method_refused",
            {"method": "do", "code": str(UNSUPPORTED)},
            id="unsupported",
        ),
        pytest.param(PRIVACY_MODE, "privacy_mode_on", {}, id="privacy_mode"),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_and_status_refused(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    code: int,
    key: str,
    placeholders: dict[str, str],
) -> None:
    """Test the error of a manual alarm refused in both of its forms.

    The refusal of the manual alarm is the one reported, translated by its
    reason when its code tells one.
    """
    fake_device.set("do", code)
    fake_device.set("setSirenStatus", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_OFF, CAMERA_SIREN)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == key
    assert raised.value.translation_placeholders == placeholders
    assert fake_device.writes() == [
        FakeCall("do", MANUAL_STOP),
        FakeCall("setSirenStatus", {"msg_alarm": {"status": "off"}}),
    ]
    assert not flow_sources(hass)


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_answered_with_refused_credentials(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test that a manual alarm answered with refused credentials is not sent again.

    Only a plain refusal of the manual alarm leads to the status change: any
    other failure is raised as it is, and starts the reauthentication.
    """
    fake_device.set("do", REFUSED_CREDENTIALS)
    fake_device.set("setSirenStatus", {})

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    await hass.async_block_till_done()

    assert raised.value.translation_key == "invalid_auth"
    assert flow_sources(hass) == [SOURCE_REAUTH]
    assert fake_device.writes() == [FakeCall("do", MANUAL_START)]


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_refused_then_unreachable(
    hass: HomeAssistant, fake_device: FakeDevice, camera_wire: PassthroughWire
) -> None:
    """Test a camera that refuses the manual alarm, then stops answering."""
    fake_device.set("do", UNSUPPORTED)
    fake_device.set("setSirenStatus", {})
    camera_wire.fail(None, *[ClientConnectionError()] * 4)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)

    assert raised.value.translation_key == "cannot_connect"
    assert fake_device.writes() == [FakeCall("do", MANUAL_START)]


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_refused_then_credentials_refused(
    hass: HomeAssistant, fake_device: FakeDevice, camera_wire: PassthroughWire
) -> None:
    """Test a camera that refuses the manual alarm, then the credentials."""

    def refuse(_payload: JsonObject) -> int:
        """Refuse the manual alarm, and any login from now on."""
        camera_wire.username = "other"
        camera_wire.expire()
        return UNSUPPORTED

    fake_device.set("do", refuse)
    fake_device.set("setSirenStatus", {})

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    await hass.async_block_till_done()

    assert raised.value.translation_key == "invalid_auth"
    assert flow_sources(hass) == [SOURCE_REAUTH]
    assert fake_device.writes() == [FakeCall("do", MANUAL_START)]


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_with_refused_credentials(
    hass: HomeAssistant, fake_device: FakeDevice, camera_wire: PassthroughWire
) -> None:
    """Test that a manual alarm the device no longer lets in asks for credentials."""
    camera_wire.username = "other"
    camera_wire.expire()

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    await hass.async_block_till_done()

    assert raised.value.translation_key == "invalid_auth"
    assert flow_sources(hass) == [SOURCE_REAUTH]
    assert not fake_device.writes()


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_read_again_when_alarm_ends(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the device is read again once its siren stops by itself.

    The read comes one second after the time the siren still sounds, so that
    the device has stopped it.
    """
    fake_device.set("getSirenStatus", SOUNDING)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(HUB_SIREN).state == STATE_ON
    reads = _reads(fake_device)

    fake_device.set("getSirenStatus", SILENT)
    await advance(hass, freezer, timedelta(seconds=5))
    assert _reads(fake_device) == reads
    assert hass.states.get(HUB_SIREN).state == STATE_ON

    await advance(hass, freezer, timedelta(seconds=1))
    assert _reads(fake_device) == reads + 1
    assert hass.states.get(HUB_SIREN).state == STATE_OFF

    # A silent siren plans no read.
    await advance(hass, freezer, timedelta(seconds=6))
    assert _reads(fake_device) == reads + 1


@pytest.mark.parametrize(
    ("fixture_name", "child_id", "entity_id"),
    [
        pytest.param(HUB_FIXTURE, None, HUB_SIREN, id="hub"),
        pytest.param(HUB_FIXTURE, HUB_CAMERA_ID, CHILD_SIREN, id="hub_camera"),
    ],
)
async def test_read_again_when_sounded_alarm_ends(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str | None,
    entity_id: str,
) -> None:
    """Test that a siren sounded after the setup is read again when it stops.

    The latest read decides: the end planned after the write replaces none
    planned before, and a later read that still finds the siren sounding
    plans the end again from the time it reports.
    """
    device = fake_device.children[child_id] if child_id else fake_device
    await setup_integration(hass, mock_config_entry)
    device.set("getSirenStatus", {"status": "on", "time_left": 10})
    device.set("setSirenStatus", {})

    await _switch(hass, SERVICE_TURN_ON, entity_id)
    assert hass.states.get(entity_id).state == STATE_ON
    reads = _reads(device)

    device.set("getSirenStatus", {"status": "on", "time_left": 2})
    runtime_data = mock_config_entry.runtime_data
    await runtime_data.coordinators[
        child_id or runtime_data.device.info.device_id
    ].async_refresh()
    assert _reads(device) == reads + 1

    device.set("getSirenStatus", SILENT)
    await advance(hass, freezer, timedelta(seconds=3))
    assert _reads(device) == reads + 2
    assert hass.states.get(entity_id).state == STATE_OFF

    # The end first planned, eleven seconds after the write, is gone.
    await advance(hass, freezer, timedelta(seconds=8))
    assert _reads(device) == reads + 2


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize(
    "status",
    [
        pytest.param({"status": "on", "time_left": 0}, id="zero"),
        pytest.param({"status": "on", "time_left": "5"}, id="text"),
        pytest.param({"status": "on", "time_left": True}, id="boolean"),
        pytest.param({"status": "on"}, id="absent"),
    ],
)
async def test_alarm_without_end(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    status: JsonObject,
) -> None:
    """Test that a siren that does not tell when it stops plans no read."""
    fake_device.set("getSirenStatus", status)
    await setup_integration(hass, mock_config_entry)
    reads = _reads(fake_device)

    await advance(hass, freezer, timedelta(seconds=6))

    assert _reads(fake_device) == reads
    assert hass.states.get(HUB_SIREN).state == STATE_ON


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_no_read_planned_after_failed_refresh(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
) -> None:
    """Test that a refresh that fails cancels the read planned for the end."""
    fake_device.set("getSirenStatus", SOUNDING)
    await setup_integration(hass, mock_config_entry)
    reads = _reads(fake_device)

    camera_wire.fail(*[ClientConnectionError()] * 4)
    await mock_config_entry.runtime_data.coordinators[
        mock_config_entry.runtime_data.device.info.device_id
    ].async_refresh()
    assert hass.states.get(HUB_SIREN).state == STATE_UNAVAILABLE

    await advance(hass, freezer, timedelta(seconds=6))
    assert _reads(fake_device) == reads


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_no_read_after_unload(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the read planned for the end of an alarm goes with the entity."""
    fake_device.set("getSirenStatus", SOUNDING)
    await setup_integration(hass, mock_config_entry)
    reads = _reads(fake_device)

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await advance(hass, freezer, timedelta(seconds=6))

    assert _reads(fake_device) == reads


async def test_alarm_settings_sources(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera whose alarm settings answer only through the basic read.

    The siren follows that read: it is unavailable while the camera no
    longer answers it either.
    """
    alert = fake_device.responses["getAlertConfig"]
    last = fake_device.responses["getLastAlarmInfo"]
    basic = {"refused": False}

    def alert_config(params: JsonObject) -> Any:
        """Refuse the read with ranges, and the basic one once told to."""
        if basic["refused"] or "capability" in params["msg_alarm"]["name"]:
            return REFUSED
        assert callable(alert)
        return alert(params)

    def last_alarm(params: JsonObject) -> Any:
        """Refuse the alarm settings of older firmware, answer the rest."""
        assert callable(last)
        return REFUSED if "msg_alarm" in params else last(params)

    fake_device.set("getAlertConfig", alert_config)
    fake_device.set("getLastAlarmInfo", last_alarm)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN

    basic["refused"] = True
    await advance(hass, freezer)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNAVAILABLE

    basic["refused"] = False
    await advance(hass, freezer)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_device_does_not_answer(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera_wire: PassthroughWire
) -> None:
    """Test that a siren follows a device that stops answering, then answers."""
    camera_wire.fail(*[ClientConnectionError()] * 4)
    await advance(hass, freezer)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNAVAILABLE

    await advance(hass, freezer)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN
