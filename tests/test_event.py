"""Tests of the event platform of the Tapo / Kasa integration."""

import asyncio
from copy import deepcopy
import logging
from typing import Any, Final
from unittest.mock import patch

from custom_components.tapo_kasa.client import TapoKasaDeviceKind, TapoKasaEncryption
from custom_components.tapo_kasa.const import DOMAIN
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    mock_restore_cache_with_extra_data,
    snapshot_platform,
)
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.event import ATTR_EVENT_TYPE, DoorbellEventType
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, STATE_UNKNOWN, Platform
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .conftest import HUB_CAMERA_ID, HUB_FIXTURE, advance, entry_data, setup_integration
from .fake_device import FakeDevice, FakeSelection
from .wire_passthrough import HOST, PassthroughWire
from .wire_ring import RingWire

# Rings of the doorbell reached directly and of the doorbells paired with
# the hub.
DOORBELL_EVENT: Final = "event.front_door_doorbell"
PORCH_EVENT: Final = "event.porch_doorbell"
BACK_DOOR_EVENT: Final = "event.back_door_doorbell"

# Fixture of the doorbell reached directly.
DOORBELL_FIXTURE: Final = "doorbell_d225"

# Identifier, MAC address and name of the second doorbell paired with the
# hub, all made up.
BACK_DOOR_ID: Final = "802D2F3325F8A1F69C83DD4972D9FF8BCE07D231"
BACK_DOOR_MAC: Final = "02:00:00:00:D2:31"
BACK_DOOR: Final = "Back door"

# Address of a second doorbell reached directly, and of a host that is not a
# device of the integration.
OTHER_HOST: Final = "192.0.2.11"
STRANGER: Final = "192.0.2.99"

# Identifier of the config entry of the second doorbell.
OTHER_ENTRY_ID: Final = "01KTAPOKASATESTENTRY000002"

# Unix seconds of the last alarm the doorbell fixture reports, and of alarms
# later than any the fixtures report.
FIXTURE_ALARM: Final = 1766150000
LATER: Final = 1766300000
LATEST: Final = LATER + 100

# Warning logged when the ring port cannot be opened.
PORT_WARNING: Final = "Doorbell rings cannot be received on UDP port"

pytestmark = pytest.mark.usefixtures("freezer")


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the event platform."""
    return [Platform.EVENT]


@pytest.fixture(name="fixture_name")
def fixture_name_fixture() -> str:
    """Return the doorbell reached directly unless a test names another device."""
    return DOORBELL_FIXTURE


@pytest.fixture(name="paired_doorbells")
def paired_doorbells_fixture() -> int:
    """Return how many doorbells the hub of a test has, one unless it says otherwise."""
    return 1


def _pair_doorbells(hub: FakeDevice, count: int) -> None:
    """Pair a number of doorbells, at most two, with a hub.

    The camera paired with the hub becomes the porch doorbell. The second
    doorbell is a copy of it with its own identifier, address and name.
    Without any doorbell, the hub keeps its camera.
    """
    if count < 1:
        return
    listed = hub.responses["getChildDeviceList"]["child_device_list"]
    components = hub.responses["getChildDeviceComponentList"]["child_component_list"]
    porch = hub.children[HUB_CAMERA_ID]
    identity = porch.responses["getDeviceInfo"]["device_info"]["basic_info"]
    for item in (listed[0], identity):
        item.update({"device_type": "SMART.TAPODOORBELL", "device_model": "D230"})
    listed[0]["alias"] = identity["device_alias"] = "Porch"
    if count < 2:
        return
    back_door = deepcopy(porch)
    back_door.responses["getDeviceInfo"]["device_info"]["basic_info"].update(
        {"dev_id": BACK_DOOR_ID, "mac": BACK_DOOR_MAC, "device_alias": BACK_DOOR}
    )
    listed.append(
        {
            **listed[0],
            "device_id": BACK_DOOR_ID,
            "mac": BACK_DOOR_MAC,
            "alias": BACK_DOOR,
        }
    )
    components.append({**components[0], "device_id": BACK_DOOR_ID})
    hub.children[BACK_DOOR_ID] = back_door


@pytest.fixture(name="fake_device")
def fake_device_fixture(fixture_name: str, paired_doorbells: int) -> FakeDevice:
    """Return the simulated device, a hub with the doorbells a test asks for."""
    device = FakeDevice.load(fixture_name)
    if fixture_name == HUB_FIXTURE:
        _pair_doorbells(device, paired_doorbells)
    return device


def _report_alarm(device: FakeDevice, time: Any, kind: Any = "ring") -> None:
    """Make a device report a last alarm, its other answers to the read unchanged."""
    device.set(
        "getLastAlarmInfo",
        FakeSelection(
            (
                {"system": {}},
                {
                    "system": {
                        "last_alarm_info": {
                            "last_alarm_type": kind,
                            "last_alarm_time": time,
                        }
                    }
                },
            ),
            ({}, device.responses["getLastAlarmInfo"]),
        ),
    )


def _state(hass: HomeAssistant, entity_id: str) -> State:
    """Return the state of an entity, which must exist."""
    assert (state := hass.states.get(entity_id)) is not None
    return state


def _rang_now(hass: HomeAssistant, entity_id: str) -> bool:
    """Tell whether an entity fired a ring at the current time."""
    state = _state(hass, entity_id)
    return (
        state.state == dt_util.utcnow().isoformat(timespec="milliseconds")
        and state.attributes[ATTR_EVENT_TYPE] == DoorbellEventType.RING
    )


async def _ring(hass: HomeAssistant, ring_port: RingWire, source: str) -> None:
    """Deliver a ring datagram and let what it starts run."""
    ring_port.ring(source)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("fixture_name", "paired_doorbells"),
    [(DOORBELL_FIXTURE, 1), (HUB_FIXTURE, 1), (HUB_FIXTURE, 2)],
)
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the rings of a doorbell and of the doorbells paired with a hub."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize(
    ("fixture_name", "paired_doorbells"),
    [("camera_c225", 1), ("chime_d100c", 1), (HUB_FIXTURE, 0)],
)
async def test_no_doorbell(
    hass: HomeAssistant, init_integration: MockConfigEntry, ring_port: RingWire
) -> None:
    """Test that a device without a doorbell gets no event and opens no socket."""
    assert init_integration.state is ConfigEntryState.LOADED
    assert hass.states.async_entity_ids(Platform.EVENT) == []
    assert ring_port.transports == []


async def test_announced_ring(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that a doorbell rings on each of its announcements, and on its own."""
    assert _state(hass, DOORBELL_EVENT).state == STATE_UNKNOWN
    assert ring_port.listening

    await _ring(hass, ring_port, STRANGER)
    assert _state(hass, DOORBELL_EVENT).state == STATE_UNKNOWN

    await _ring(hass, ring_port, HOST)
    assert _rang_now(hass, DOORBELL_EVENT)

    freezer.tick(5)
    await _ring(hass, ring_port, HOST)
    assert _rang_now(hass, DOORBELL_EVENT)


async def test_announced_ring_fired_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that a ring announced then reported as the last alarm fires once.

    A ring the doorbell reports later without any announcement fires.
    """
    await _ring(hass, ring_port, HOST)
    announced = _state(hass, DOORBELL_EVENT).state

    _report_alarm(fake_device, str(LATER))
    await advance(hass, freezer)
    assert _state(hass, DOORBELL_EVENT).state == announced

    _report_alarm(fake_device, str(LATEST))
    await advance(hass, freezer)
    assert _rang_now(hass, DOORBELL_EVENT)


async def test_announcement_settled_by_another_alarm(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that an alarm after an announced ring settles the announcement.

    The doorbell reports a detection rather than the ring it announced, and
    the next ring it reports without an announcement fires.
    """
    await _ring(hass, ring_port, HOST)
    announced = _state(hass, DOORBELL_EVENT).state

    _report_alarm(fake_device, str(LATER), "motion")
    await advance(hass, freezer)
    assert _state(hass, DOORBELL_EVENT).state == announced

    _report_alarm(fake_device, str(LATEST), "Ring")
    await advance(hass, freezer)
    assert _rang_now(hass, DOORBELL_EVENT)


async def test_announcement_of_a_polled_ring(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that an announcement just after a ring read from the last alarm is that ring.

    It settles nothing either: the next ring the last alarm reports fires,
    and so does an announcement that comes later.
    """
    _report_alarm(fake_device, str(LATER))
    await advance(hass, freezer)
    assert _rang_now(hass, DOORBELL_EVENT)
    polled = _state(hass, DOORBELL_EVENT).state

    freezer.tick(1)
    await _ring(hass, ring_port, HOST)
    assert _state(hass, DOORBELL_EVENT).state == polled

    _report_alarm(fake_device, str(LATEST))
    await advance(hass, freezer)
    assert _rang_now(hass, DOORBELL_EVENT)

    freezer.tick(5)
    await _ring(hass, ring_port, HOST)
    assert _rang_now(hass, DOORBELL_EVENT)


@pytest.mark.parametrize(
    ("time", "kind", "rings"),
    [
        pytest.param(str(LATER), "ring", True, id="ring"),
        pytest.param(str(LATER), "doorbell", True, id="doorbell"),
        pytest.param(LATER, "ring", True, id="integer_time"),
        pytest.param(str(LATER), "motion", False, id="motion"),
        pytest.param(str(LATER), None, False, id="no_type"),
        pytest.param(str(FIXTURE_ALARM), "ring", False, id="same_time"),
        pytest.param(str(FIXTURE_ALARM - 1), "ring", True, id="clock_set_back"),
        pytest.param("soon", "ring", False, id="unreadable_time"),
        pytest.param(True, "ring", False, id="boolean_time"),
        pytest.param(-5, "ring", False, id="negative_time"),
    ],
)
async def test_polled_ring(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    time: Any,
    kind: Any,
    rings: bool,
) -> None:
    """Test that a ring is fired when the last alarm of a doorbell changes to a ring.

    An earlier time is a new alarm too, from a device whose clock was set
    back.
    """
    _report_alarm(fake_device, time, kind)
    await advance(hass, freezer)

    assert _rang_now(hass, DOORBELL_EVENT) is rings


async def test_no_ring_at_setup(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the last alarm reported at setup is history, after a restart too.

    The last ring fired before the restart is shown again.
    """
    _report_alarm(fake_device, str(LATER))
    mock_restore_cache_with_extra_data(
        hass,
        (
            (
                State(DOORBELL_EVENT, "2025-12-19T13:00:00.000+00:00"),
                {"last_event_type": "ring", "last_event_attributes": None},
            ),
        ),
    )
    await setup_integration(hass, mock_config_entry)

    state = _state(hass, DOORBELL_EVENT)
    assert state.state == "2025-12-19T13:00:00.000+00:00"
    assert state.attributes[ATTR_EVENT_TYPE] == DoorbellEventType.RING


@pytest.mark.parametrize(
    "first",
    [
        pytest.param({"system": {}}, id="absent"),
        pytest.param({"system": {"last_alarm_info": "none"}}, id="not_an_object"),
        pytest.param(
            {"system": {"last_alarm_info": {"last_alarm_time": "soon"}}},
            id="unreadable",
        ),
    ],
)
async def test_first_alarm_is_history(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    first: Any,
) -> None:
    """Test that the first readable last alarm fires nothing, a later one does."""
    fake_device.set(
        "getLastAlarmInfo",
        FakeSelection(
            ({"system": {}}, first), ({}, fake_device.responses["getLastAlarmInfo"])
        ),
    )
    await setup_integration(hass, mock_config_entry)

    _report_alarm(fake_device, str(LATER))
    await advance(hass, freezer)
    assert _state(hass, DOORBELL_EVENT).state == STATE_UNKNOWN

    _report_alarm(fake_device, str(LATEST))
    await advance(hass, freezer)
    assert _rang_now(hass, DOORBELL_EVENT)


async def test_first_ring_of_a_new_doorbell(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the first ring of a doorbell that never alarmed fires."""
    _report_alarm(fake_device, "", "")
    await setup_integration(hass, mock_config_entry)

    _report_alarm(fake_device, str(LATER))
    await advance(hass, freezer)
    assert _rang_now(hass, DOORBELL_EVENT)


async def test_alarm_read_failing_for_a_while(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a ring reported again after the read failed is not fired again."""
    _report_alarm(fake_device, str(LATER))
    await advance(hass, freezer)
    polled = _state(hass, DOORBELL_EVENT).state

    _report_alarm(fake_device, str(LATER), "motion")
    fake_device.set(
        "getLastAlarmInfo",
        FakeSelection(({"system": {}}, {"system": {}}), ({}, {"msg_alarm": {}})),
    )
    await advance(hass, freezer)
    _report_alarm(fake_device, str(LATER))
    await advance(hass, freezer)

    assert _state(hass, DOORBELL_EVENT).state == polled


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_with_one_doorbell(
    hass: HomeAssistant, init_integration: MockConfigEntry, ring_port: RingWire
) -> None:
    """Test that the announcement of a hub rings its only doorbell."""
    await _ring(hass, ring_port, HOST)

    assert _rang_now(hass, PORCH_EVENT)


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_with_several_doorbells(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that the announcement of a hub rings the doorbell that reports it.

    The doorbells are read at once, and only the one whose last alarm is a
    new ring fires.
    """
    porch, back_door = (
        fake_device.children[HUB_CAMERA_ID],
        fake_device.children[BACK_DOOR_ID],
    )
    reads = len(porch.requests("getLastAlarmInfo"))
    _report_alarm(back_door, str(LATEST))

    await _ring(hass, ring_port, HOST)

    assert len(porch.requests("getLastAlarmInfo")) == reads + 1
    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert _state(hass, PORCH_EVENT).state == STATE_UNKNOWN


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_ring_during_unload(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that an announcement that arrives while the entry unloads is dropped."""
    porch = fake_device.children[HUB_CAMERA_ID]
    reads = len(porch.requests("getLastAlarmInfo"))

    with patch.object(
        init_integration,
        "async_create_background_task",
        wraps=init_integration.async_create_background_task,
    ) as create_task:
        ring_port.ring(HOST)
        await hass.config_entries.async_unload(init_integration.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert init_integration.state is ConfigEntryState.NOT_LOADED
    create_task.assert_not_called()
    assert len(porch.requests("getLastAlarmInfo")) == reads
    assert not ring_port.listening


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_read_cancelled_on_unload(
    hass: HomeAssistant, init_integration: MockConfigEntry, ring_port: RingWire
) -> None:
    """Test that the read of the doorbells a hub announcement starts ends on unload."""
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def _hang() -> None:
        """Stand for a read that never answers, and record its cancellation."""
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    porch = next(
        coordinator
        for coordinator in init_integration.runtime_data.coordinators.values()
        if coordinator.device.info.kind is TapoKasaDeviceKind.DOORBELL
    )
    with patch.object(porch, "async_request_refresh", _hang):
        ring_port.ring(HOST)
        await hass.async_block_till_done()
        assert started.is_set()
        await hass.config_entries.async_unload(init_integration.entry_id)

    assert cancelled.is_set()
    assert init_integration.state is ConfigEntryState.NOT_LOADED


async def test_rings_learned_by_polling_without_socket(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a doorbell still rings from its last alarm when the port is taken."""
    ring_port.error = OSError("Address already in use")
    with caplog.at_level(logging.WARNING):
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert caplog.text.count(PORT_WARNING) == 1
    assert _state(hass, DOORBELL_EVENT).state == STATE_UNKNOWN

    _report_alarm(fake_device, str(LATER))
    await advance(hass, freezer)
    assert _rang_now(hass, DOORBELL_EVENT)


async def _add_second_doorbell(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> MockConfigEntry:
    """Set up a second doorbell reached directly, on another address."""
    device = FakeDevice.load(DOORBELL_FIXTURE)
    basic = device.responses["getDeviceInfo"]["device_info"]["basic_info"]
    basic.update({"device_alias": BACK_DOOR, "mac": BACK_DOOR_MAC.replace(":", "-")})
    PassthroughWire(aioclient_mock, device, host=OTHER_HOST)
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=OTHER_ENTRY_ID,
        unique_id=BACK_DOOR_MAC.lower(),
        title=BACK_DOOR,
        data=entry_data(TapoKasaEncryption.PASSTHROUGH, host=OTHER_HOST),
    )
    await setup_integration(hass, entry)
    return entry


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_one_socket_for_every_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that the entries share one socket, closed with the last of them."""
    other = await _add_second_doorbell(hass, aioclient_mock)

    assert len(ring_port.transports) == 1
    await _ring(hass, ring_port, OTHER_HOST)
    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert _state(hass, PORCH_EVENT).state == STATE_UNKNOWN

    await hass.config_entries.async_unload(init_integration.entry_id)
    assert ring_port.listening
    await hass.config_entries.async_unload(other.entry_id)
    assert not ring_port.listening
    await hass.async_block_till_done()


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_port_warning_logged_once(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a port that cannot be opened is reported once for every entry."""
    ring_port.error = OSError("Address already in use")
    with caplog.at_level(logging.WARNING):
        await setup_integration(hass, mock_config_entry)
        other = await _add_second_doorbell(hass, aioclient_mock)

    assert other.state is ConfigEntryState.LOADED
    assert caplog.text.count(PORT_WARNING) == 1
    assert ring_port.transports == []


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_port_warning_logged_again_after_recovery(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the port is reported again when it fails after it was opened."""
    ring_port.error = OSError("Address already in use")
    with caplog.at_level(logging.WARNING):
        await setup_integration(hass, mock_config_entry)
        ring_port.error = None
        other = await _add_second_doorbell(hass, aioclient_mock)
        assert ring_port.listening
        await hass.config_entries.async_unload(other.entry_id)
        ring_port.error = OSError("Address already in use")
        await hass.config_entries.async_reload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert caplog.text.count(PORT_WARNING) == 2


async def test_socket_closed_when_home_assistant_stops(
    hass: HomeAssistant, init_integration: MockConfigEntry, ring_port: RingWire
) -> None:
    """Test that the socket is closed when Home Assistant stops."""
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()

    assert not ring_port.listening
    await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()
    assert init_integration.state is ConfigEntryState.NOT_LOADED
