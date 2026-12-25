"""Tests of the event platform of the Tapo / Kasa integration."""

import asyncio
from collections.abc import Iterator
from copy import deepcopy
from datetime import timedelta
import logging
from typing import Any, Final
from unittest.mock import patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import (
    async_remove_config_entry_device,
    event as event_platform,
)
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaPriority,
    TapoKasaTriggerLog,
    category_kind,
    device_kind,
)
from custom_components.tapo_kasa.client.catalog import (
    GENERAL_CAMERAS,
    GENERAL_LIST_PATH,
    LATEST_TIMESTAMP,
    nest,
)
from custom_components.tapo_kasa.client.const import CODE_DEVICE_TIMEOUT
from custom_components.tapo_kasa.client.ring import _async_addresses
from custom_components.tapo_kasa.const import (
    ATTR_ALARM_TIME,
    ATTR_DEGREES,
    CHILD_REMOVAL_LISTS,
    DOMAIN,
    EVENT_MIN_DELAY,
    HUB_UPDATE_INTERVAL,
    SIGNAL_NEW_DEVICE,
)
from custom_components.tapo_kasa.event import TRIGGER_EVENTS, TapoKasaTriggerEventType
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given, strategies as st
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_capture_events,
    mock_restore_cache_with_extra_data,
    snapshot_platform,
)
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.event import ATTR_EVENT_TYPE, DoorbellEventType
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    EVENT_HOMEASSISTANT_STOP,
    EVENT_STATE_CHANGED,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import REQUEST_REFRESH_DEFAULT_COOLDOWN
from homeassistant.util import dt as dt_util

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    advance,
    entry_data,
    fixtures_to_set_up,
    setup_integration,
)
from .fake_device import (
    COMPONENT_LIST,
    COMPONENT_LIST_KEY,
    GENERAL_FIXTURES,
    HUB_FIXTURES,
    FakeDevice,
    FakeSelection,
    general_entries,
    listed_entries,
)
from .platform_layers import assert_state_follows_device
from .strategies import DECODED_VALUES
from .wire_passthrough import HOST, PassthroughWire
from .wire_ring import RingWire

# Kinds of the paired devices whose trigger logs fire events.
TRIGGER_KINDS: Final = frozenset[TapoKasaDeviceKind]().union(
    *(description.kinds or () for description in TRIGGER_EVENTS)
)


def _fires_events(fixture_name: str) -> bool:
    """Tell whether a fixture is or pairs a doorbell, or pairs a device of triggers."""
    device = FakeDevice.load(fixture_name)
    return any(
        (
            isinstance(device_type := item.get("device_type"), str)
            and device_kind(device_type, TapoKasaDialect.CAMERA)
            is TapoKasaDeviceKind.DOORBELL
        )
        or (
            isinstance(category := item.get("category"), str)
            and category_kind(category) in TRIGGER_KINDS
        )
        for item in (device.identity, *listed_entries(device.responses, device.dialect))
    )


# Fixtures of the devices without any event: no doorbell and no paired device
# that logs triggers.
WITHOUT_ENTITIES: Final = frozenset(
    name for name in fixtures_to_set_up() if not _fires_events(name)
)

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

# Identifier, MAC address and name of a doorbell the hub lists apart from its
# child list, all made up.
GATE_ID: Final = "6B" * 20
GATE_MAC: Final = "02-00-00-00-D2-41"
GATE: Final = "Gate"

# Family and model a doorbell paired with a camera hub reports.
DOORBELL_MODEL: Final = {"device_type": "SMART.TAPODOORBELL", "device_model": "D230"}

# Child list and component list of a camera hub, each with the member that
# holds its entries.
HUB_LISTS: Final = (
    ("getChildDeviceList", "child_device_list"),
    ("getChildDeviceComponentList", "child_component_list"),
)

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

# Warning logged when an announcement of the hub fires none of its doorbells,
# which it names with their models.
LOST_RING: Final = (
    "Ring announced by Hallway hub (H200) is lost: none of its doorbells"
    " (Porch (D230), Back door (D230)) reports it as its last alarm"
)

# Debug line logged when an announcement of the hub fires none of its
# doorbells while the back door could not tell whether it rang.
RING_NOT_FOUND: Final = (
    "Ring announced by Hallway hub (H200) not found: Back door (D230) could not"
    " report it"
)

# Times of the press the rings carry for the alarms later than any the
# fixtures report.
LATER_PRESS: Final = "2025-12-21T06:53:20+00:00"
LATEST_PRESS: Final = "2025-12-21T06:55:00+00:00"

# Fixtures of a SMART hub with a device of every kind, and of a camera hub
# with sensors and buttons.
SMART_HUB: Final = "hub_h100"
CAMERA_HUB: Final = "hub_h200_sensors"

# Devices paired with the SMART hub: a motion sensor, a contact sensor the
# hub lists out of reach, a leak sensor, a climate sensor, an S200B button,
# an S200D remote dimmer, both with a dial, and a battery light switch.
MOTION_ID: Final = "499F30543B78E71EFBB8DF3EF846EC961FA1034F"
CONTACT_ID: Final = "37E279D0509A9E70E675512520AF02A19BC59F89"
LEAK_ID: Final = "BCFCF0EF317E5AB8A6F764F73A37338A5E1D01A1"
CLIMATE_ID: Final = "AA1A37E82DEA6B08E29A34136F519AD6AFEE3863"
BUTTON_ID: Final = "99AB37C7338780BBAC9AE2B39D1FE22D548CD2E6"
DIAL_ID: Final = "2565656D96605F5C8BED4449851F7E7922BAEE91"
SWITCH_ID: Final = "4D7A0CD210C36156AFC8A69287AEEC8EA76F1AE4"

# Event entities of these devices.
MOTION_EVENT: Final = "event.hallway_motion_motion"
CONTACT_EVENT: Final = "event.back_door_contact"
LEAK_EVENT: Final = "event.laundry_leak_leak"
COMFORT_EVENT: Final = "event.garage_climate_comfort"
BUTTON_EVENT: Final = "event.bedside_button"
DIAL_EVENT: Final = "event.lounge_dial"
PRESS_EVENT: Final = "event.porch_light_press"

# Key of the event entity of each category of paired device, when its hub
# keeps a trigger log for it.
TRIGGER_KEYS: Final = {
    "subg.trigger.motion-sensor": "motion_event",
    "subg.trigger.contact-sensor": "contact_event",
    "subg.trigger.water-leak-sensor": "leak",
    "subg.trigger.temp-hmdt-sensor": "comfort",
    "subg.trigger.button": "button",
    "subg.plugswitch.switch": "press",
}

# One cycle of the poller of the trigger logs at its shortest pause, and the
# time after which an entity enabled in the registry is set up.
CYCLE: Final = timedelta(seconds=EVENT_MIN_DELAY)
ENABLE_DELAY: Final = timedelta(seconds=31)

# Event types of a turn of a dial.
TURNS: Final = {
    TapoKasaTriggerEventType.ROTATE_CLOCKWISE,
    TapoKasaTriggerEventType.ROTATE_COUNTERCLOCKWISE,
}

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

    The camera paired with the hub becomes the porch doorbell, and the back
    door doorbell is the second one. Without any doorbell, the hub keeps its
    camera.
    """
    if count < 1:
        return
    listed = hub.responses["getChildDeviceList"]["child_device_list"]
    identity = hub.children[HUB_CAMERA_ID].responses["getDeviceInfo"]["device_info"][
        "basic_info"
    ]
    for item in (listed[0], identity):
        item.update(DOORBELL_MODEL)
    listed[0]["alias"] = identity["device_alias"] = "Porch"
    if count > 1:
        _pair_back_door(hub)


def _pair_back_door(hub: FakeDevice) -> None:
    """Pair the back door doorbell with a hub, before its setup or while it runs.

    It is a doorbell copy of the device first paired with the hub, with its
    own identifier, address and name.
    """
    back_door = deepcopy(hub.children[HUB_CAMERA_ID])
    back_door.responses["getDeviceInfo"]["device_info"]["basic_info"].update(
        DOORBELL_MODEL, dev_id=BACK_DOOR_ID, mac=BACK_DOOR_MAC, device_alias=BACK_DOOR
    )
    hub.children[BACK_DOOR_ID] = back_door
    listed, components = (
        hub.responses[response][member] for response, member in HUB_LISTS
    )
    for entries, changes in (
        (listed, DOORBELL_MODEL | {"mac": BACK_DOOR_MAC, "alias": BACK_DOOR}),
        (components, {}),
    ):
        entries.append(
            next(item for item in entries if item["device_id"] == HUB_CAMERA_ID)
            | changes
            | {"device_id": BACK_DOOR_ID}
        )


def _list_gate_apart(hub: FakeDevice) -> None:
    """Make a hub list the gate doorbell apart from its child list.

    The entry is the one of a camera a camera hub lists that way, with the
    identifier, address, name and family of the gate doorbell.
    """
    camera = next(general_entries(FakeDevice.load(GENERAL_FIXTURES[0]).responses))
    hub.set(
        GENERAL_CAMERAS.method,
        nest(
            *GENERAL_LIST_PATH,
            value=[
                camera
                | DOORBELL_MODEL
                | {"device_id": GATE_ID, "mac": GATE_MAC, "alias": GATE}
            ],
        ),
    )


def _unpair_porch(hub: FakeDevice) -> None:
    """Make a hub stop listing the device first paired with it, the porch doorbell."""
    for response, member in HUB_LISTS:
        hub.responses[response][member] = [
            item
            for item in hub.responses[response][member]
            if item["device_id"] != HUB_CAMERA_ID
        ]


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


def _pressed(hass: HomeAssistant, entity_id: str) -> Any:
    """Return the time of the press the last ring of an entity carries."""
    return _state(hass, entity_id).attributes.get(ATTR_ALARM_TIME)


def _now() -> str:
    """Return the current time, as an announced ring carries it."""
    return dt_util.utcnow().isoformat(timespec="seconds")


def _lost_rings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the warnings about announcements no doorbell fired."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
        and record.getMessage().startswith("Ring announced by")
    ]


async def _ring(hass: HomeAssistant, ring_port: RingWire, source: str) -> None:
    """Deliver a ring datagram and let what it starts run."""
    ring_port.ring(source)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("fixture_name", "paired_doorbells"),
    [
        *((name, 1) for name in sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)),
        (HUB_FIXTURE, 0),
        (HUB_FIXTURE, 2),
    ],
)
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the rings of the doorbells, and the events of the devices of a hub."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize("fixture_name", sorted(WITHOUT_ENTITIES))
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_no_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that a device without doorbell or device of triggers gets no event."""
    assert not er.async_entries_for_config_entry(
        entity_registry, init_integration.entry_id
    )
    assert not hass.states.async_entity_ids(Platform.EVENT)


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
    assert _pressed(hass, DOORBELL_EVENT) == _now()

    freezer.tick(5)
    await _ring(hass, ring_port, HOST)
    assert _rang_now(hass, DOORBELL_EVENT)
    assert _pressed(hass, DOORBELL_EVENT) == _now()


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
    assert _pressed(hass, DOORBELL_EVENT) == LATEST_PRESS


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
        pytest.param("", "ring", False, id="no_time"),
        pytest.param("0", "ring", False, id="zero_time"),
        pytest.param(LATEST_TIMESTAMP, "ring", True, id="latest_time"),
        pytest.param(LATEST_TIMESTAMP + 1, "ring", False, id="time_past_any_date"),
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
    back. The ring carries the time of the alarm; an alarm without a time,
    or with one past any date, is no ring.
    """
    _report_alarm(fake_device, time, kind)
    await advance(hass, freezer)

    assert _rang_now(hass, DOORBELL_EVENT) is rings
    assert _pressed(hass, DOORBELL_EVENT) == (
        dt_util.utc_from_timestamp(int(time)).isoformat() if rings else None
    )


async def test_polled_ring_read_late(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a ring the last alarm reports long after the press is still fired.

    The press is far older than the read, and the ring carries its time,
    not the time it was read.
    """
    assert dt_util.utcnow() - dt_util.utc_from_timestamp(LATER) > timedelta(days=1)
    _report_alarm(fake_device, str(LATER))
    await advance(hass, freezer)

    assert _rang_now(hass, DOORBELL_EVENT)
    assert _pressed(hass, DOORBELL_EVENT) == LATER_PRESS
    assert _pressed(hass, DOORBELL_EVENT) != _now()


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


async def test_time_of_the_press_restored(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that the time of the press of the last ring is restored after a restart."""
    mock_restore_cache_with_extra_data(
        hass,
        (
            (
                State(DOORBELL_EVENT, "2025-12-21T06:53:21.000+00:00"),
                {
                    "last_event_type": "ring",
                    "last_event_attributes": {ATTR_ALARM_TIME: LATER_PRESS},
                },
            ),
        ),
    )
    await setup_integration(hass, mock_config_entry)

    assert _pressed(hass, DOORBELL_EVENT) == LATER_PRESS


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
    assert _pressed(hass, PORCH_EVENT) == _now()


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_with_one_doorbell_and_one_listed_apart(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that a doorbell the hub lists apart leaves the ring to the other one.

    The hub relays nothing to a doorbell it lists apart from its child list,
    so the announcement rings the only doorbell it relays to at once,
    without reading it.
    """
    _list_gate_apart(fake_device)
    await setup_integration(hass, mock_config_entry)
    gate = mock_config_entry.runtime_data.coordinators[GATE_ID].device
    assert (gate.general, gate.info.kind) == (True, TapoKasaDeviceKind.DOORBELL)
    porch = fake_device.children[HUB_CAMERA_ID]
    reads = len(porch.requests("getLastAlarmInfo"))

    await _ring(hass, ring_port, HOST)

    assert _rang_now(hass, PORCH_EVENT)
    assert len(porch.requests("getLastAlarmInfo")) == reads


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("paired_doorbells", [0])
async def test_hub_with_a_doorbell_listed_apart_only(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that a hub whose only doorbell is listed apart opens no socket.

    Such a doorbell has no ring to fire, so the entry does not register
    for the announcements of its hub.
    """
    _list_gate_apart(fake_device)
    await setup_integration(hass, mock_config_entry)

    assert GATE_ID in mock_config_entry.runtime_data.coordinators
    assert hass.states.async_entity_ids(Platform.EVENT) == []
    assert ring_port.transports == []


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_doorbells_held_by_their_own_entries(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the announcements of a hub count the doorbells other entries hold.

    Once the porch doorbell has an entry of its own, here one whose device
    does not answer, the back door is the only doorbell the entry of the
    hub holds, but not the only one the hub pairs: an announcement of the
    hub has the back door read rather than rung at once, and rings it only
    when its last alarm reports a new ring, since the porch may be the one
    that rang, which no warning tells. The porch is never read through the
    hub. Once the back door has an entry of its own too, the entry of the
    hub holds no doorbell and withdraws from the ring listener, which closes
    its socket.
    """
    await setup_integration(hass, mock_config_entry)
    doorbells = [
        fake_device.children[HUB_CAMERA_ID],
        fake_device.children[BACK_DOOR_ID],
    ]
    porch, back_door = doorbells

    async def hand_over(doorbell: FakeDevice, host: str) -> None:
        """Add an entry of its own for a doorbell, whose device does not answer."""
        PassthroughWire(aioclient_mock, doorbell, host=host).fail_login(
            *[ClientConnectionError()] * 1000
        )
        await hass.config_entries.async_add(
            MockConfigEntry(
                domain=DOMAIN,
                unique_id=format_mac(doorbell.identity["mac"]),
                data=entry_data(doorbell, TapoKasaEncryption.PASSTHROUGH, host=host),
            )
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    await hand_over(porch, "192.0.2.43")
    porch_reads, back_door_reads = (
        len(doorbell.requests("getLastAlarmInfo")) for doorbell in doorbells
    )

    await _ring(hass, ring_port, HOST)

    assert _state(hass, BACK_DOOR_EVENT).state == STATE_UNKNOWN
    assert hass.states.get(PORCH_EVENT) is None
    assert len(back_door.requests("getLastAlarmInfo")) == back_door_reads + 1
    assert _lost_rings(caplog) == []

    freezer.tick(1)
    _report_alarm(back_door, str(LATEST))
    await _ring(hass, ring_port, HOST)

    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert len(back_door.requests("getLastAlarmInfo")) == back_door_reads + 2
    assert len(porch.requests("getLastAlarmInfo")) == porch_reads
    assert ring_port.listening

    await hand_over(back_door, "192.0.2.44")

    assert not ring_port.listening


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_with_several_doorbells(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the announcement of a hub rings the doorbell that reports it.

    The doorbells are read at once, and only the one whose last alarm is a
    new ring fires, with the time of that alarm, and no warning is logged.
    """
    porch, back_door = (
        fake_device.children[HUB_CAMERA_ID],
        fake_device.children[BACK_DOOR_ID],
    )
    reads = len(porch.requests("getLastAlarmInfo"))
    _report_alarm(back_door, str(LATEST))

    with caplog.at_level(logging.WARNING):
        await _ring(hass, ring_port, HOST)

    assert len(porch.requests("getLastAlarmInfo")) == reads + 1
    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert _pressed(hass, BACK_DOOR_EVENT) == LATEST_PRESS
    assert _state(hass, PORCH_EVENT).state == STATE_UNKNOWN
    assert _lost_rings(caplog) == []


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_ring_fired_by_no_doorbell(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a hub announcement no doorbell fires is warned about once.

    Both doorbells are read and neither last alarm reports a new ring: the
    warning names the hub and its doorbells, with their models and without
    any address. The next such announcement logs nothing more, and a ring
    a doorbell reports later still fires.
    """
    porch, back_door = (
        fake_device.children[HUB_CAMERA_ID],
        fake_device.children[BACK_DOOR_ID],
    )
    reads = [
        len(doorbell.requests("getLastAlarmInfo")) for doorbell in (porch, back_door)
    ]

    with caplog.at_level(logging.DEBUG):
        await _ring(hass, ring_port, HOST)
        assert [
            len(doorbell.requests("getLastAlarmInfo"))
            for doorbell in (porch, back_door)
        ] == [count + 1 for count in reads]
        assert _lost_rings(caplog) == [LOST_RING]

        caplog.clear()
        freezer.tick(5)
        await _ring(hass, ring_port, HOST)
        assert [
            len(doorbell.requests("getLastAlarmInfo"))
            for doorbell in (porch, back_door)
        ] == [count + 2 for count in reads]
        assert "Ring announced by" not in caplog.text

        freezer.tick(5)
        _report_alarm(porch, str(LATEST))
        await _ring(hass, ring_port, HOST)

    assert _rang_now(hass, PORCH_EVENT)
    assert _state(hass, BACK_DOOR_EVENT).state == STATE_UNKNOWN
    assert "Ring announced by" not in caplog.text


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_ring_warned_again_after_reload(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a ring no doorbell fired is warned about once per run of the entry."""
    await _ring(hass, ring_port, HOST)
    assert await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()
    await _ring(hass, ring_port, HOST)

    assert _lost_rings(caplog) == [LOST_RING, LOST_RING]


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_ring_not_warned_while_a_doorbell_fails_its_read(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a hub announcement is not warned about while a doorbell is not read.

    The hub answers the reads of the back door with a timeout of the device,
    as for a doorbell asleep or out of range, and its coordinator keeps its
    last readings. That doorbell could not tell whether it rang, so the
    ring is only logged at debug level, and the warning is still logged
    once both doorbells are read again and none fires.
    """
    coordinator = init_integration.runtime_data.coordinators[BACK_DOOR_ID]
    fake_device.refusals[BACK_DOOR_ID] = CODE_DEVICE_TIMEOUT

    with caplog.at_level(logging.DEBUG):
        await _ring(hass, ring_port, HOST)

    assert coordinator.failures == 1
    assert coordinator.last_update_success
    assert _lost_rings(caplog) == []
    assert RING_NOT_FOUND in caplog.text

    del fake_device.refusals[BACK_DOOR_ID]
    freezer.tick(5)
    await _ring(hass, ring_port, HOST)

    assert not coordinator.failures
    assert _lost_rings(caplog) == [LOST_RING]


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_ring_not_warned_while_a_ring_entity_is_disabled(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a hub announcement is not warned about while a ring entity is disabled.

    Both doorbells are read, but the back door has no entity to fire the
    ring its last alarm reports, so the ring is only logged at debug level.
    Once the entity is enabled again, an announcement no doorbell fires is
    warned about.
    """
    entity_registry.async_update_entity(
        BACK_DOOR_EVENT, disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    assert hass.states.get(BACK_DOOR_EVENT) is None

    with caplog.at_level(logging.DEBUG):
        await _ring(hass, ring_port, HOST)

    assert _lost_rings(caplog) == []
    assert RING_NOT_FOUND in caplog.text

    entity_registry.async_update_entity(BACK_DOOR_EVENT, disabled_by=None)
    await advance(hass, freezer, ENABLE_DELAY)
    assert hass.states.get(BACK_DOOR_EVENT) is not None
    await _ring(hass, ring_port, HOST)

    assert _lost_rings(caplog) == [LOST_RING]


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_announcement_within_the_refresh_cooldown(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that an announcement soon after another reads the doorbells at once.

    The second announcement comes well within the cooldown of the refreshes
    the first one asked for, and the doorbell it is for still rings at
    once, without any warning.
    """
    back_door = fake_device.children[BACK_DOOR_ID]
    _report_alarm(back_door, str(LATER))
    await _ring(hass, ring_port, HOST)
    assert _rang_now(hass, BACK_DOOR_EVENT)
    reads = len(back_door.requests("getLastAlarmInfo"))

    freezer.tick(REQUEST_REFRESH_DEFAULT_COOLDOWN / 5)
    _report_alarm(back_door, str(LATEST))
    await _ring(hass, ring_port, HOST)

    assert len(back_door.requests("getLastAlarmInfo")) == reads + 1
    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert _pressed(hass, BACK_DOOR_EVENT) == LATEST_PRESS
    assert _lost_rings(caplog) == []


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_announcements_during_a_read(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that the announcements that come during a read have one more read.

    Three announcements come while the hub is held by a slow read: the
    first one has the doorbells read once its turn comes, and the two
    others make a single read after it, rather than reads that pile up.
    The doorbell whose last alarm changed in between rings.
    """
    porch, back_door = (
        fake_device.children[HUB_CAMERA_ID],
        fake_device.children[BACK_DOOR_ID],
    )
    reads = len(porch.requests("getLastAlarmInfo"))
    gate = init_integration.runtime_data.device.protocol.gate
    release = asyncio.Event()

    async def hold() -> None:
        """Hold the connection of the hub as a slow read until released."""
        async with gate.async_hold(TapoKasaPriority.SLOW):
            await release.wait()

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0)
    for _ in range(3):
        ring_port.ring(HOST)
        for _ in range(5):
            await asyncio.sleep(0)
    _report_alarm(back_door, str(LATEST))
    release.set()
    await holder
    await hass.async_block_till_done(wait_background_tasks=True)

    assert len(porch.requests("getLastAlarmInfo")) == reads + 2
    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert _state(hass, PORCH_EVENT).state == STATE_UNKNOWN


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_ring_behind_another_slow_read(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test a hub announcement that comes while another slow read holds the hub.

    A scheduled refresh of a doorbell would leave the doorbell for its next
    turn, minutes later; the reads the announcement starts wait for their
    turn instead, and the doorbell that rang fires.
    """
    back_door = fake_device.children[BACK_DOOR_ID]
    reads = len(back_door.requests("getLastAlarmInfo"))
    gate = init_integration.runtime_data.device.protocol.gate
    release = asyncio.Event()

    async def hold() -> None:
        """Hold the connection of the hub as a slow read until released."""
        async with gate.async_hold(TapoKasaPriority.SLOW):
            await release.wait()

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0)
    assert gate.locked
    _report_alarm(back_door, str(LATEST))

    ring_port.ring(HOST)
    for _ in range(10):
        await asyncio.sleep(0)
    assert len(back_door.requests("getLastAlarmInfo")) == reads
    release.set()
    await holder
    await hass.async_block_till_done(wait_background_tasks=True)

    assert len(back_door.requests("getLastAlarmInfo")) == reads + 1
    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert _state(hass, PORCH_EVENT).state == STATE_UNKNOWN


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 2)])
async def test_hub_doorbells_gone_before_the_read(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that an announcement whose doorbells left before their read reads nothing.

    A second announcement comes during the read the first one started, and
    the entry holds no doorbell any more when that read ends: the first
    read rings the doorbell that reported it, and nothing more is read nor
    warned about.
    """
    porch, back_door = (
        fake_device.children[HUB_CAMERA_ID],
        fake_device.children[BACK_DOOR_ID],
    )
    reads = len(porch.requests("getLastAlarmInfo"))
    coordinators = init_integration.runtime_data.coordinators
    root = init_integration.runtime_data.device.info.device_id
    gate = init_integration.runtime_data.device.protocol.gate
    release = asyncio.Event()

    async def hold() -> None:
        """Hold the connection of the hub as a slow read until released."""
        async with gate.async_hold(TapoKasaPriority.SLOW):
            await release.wait()

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0)
    _report_alarm(back_door, str(LATEST))
    for _ in range(2):
        ring_port.ring(HOST)
        for _ in range(5):
            await asyncio.sleep(0)
    with patch.dict(coordinators, {root: coordinators[root]}, clear=True):
        release.set()
        await holder
        await hass.async_block_till_done(wait_background_tasks=True)

    assert len(porch.requests("getLastAlarmInfo")) == reads + 1
    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert _lost_rings(caplog) == []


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
    with patch.object(porch, "async_refresh", _hang):
        ring_port.ring(HOST)
        await hass.async_block_till_done()
        assert started.is_set()
        await hass.config_entries.async_unload(init_integration.entry_id)

    assert cancelled.is_set()
    assert init_integration.state is ConfigEntryState.NOT_LOADED


async def _list_without_porch(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, lists: int
) -> None:
    """Let a hub list its devices a number of times, after it no longer pairs the porch."""
    for _ in range(lists):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)


@pytest.mark.parametrize(("fixture_name", "paired_doorbells"), [(HUB_FIXTURE, 0)])
async def test_doorbell_paired_while_running(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that a doorbell paired with a hub that had none rings on announcements.

    The socket opens once the hub lists the doorbell, without a reload, and
    the announcement goes to that doorbell at once.
    """
    assert ring_port.transports == []
    _pair_back_door(fake_device)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert ring_port.listening
    back_door = fake_device.children[BACK_DOOR_ID]
    reads = len(back_door.requests("getLastAlarmInfo"))
    await _ring(hass, ring_port, HOST)

    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert len(back_door.requests("getLastAlarmInfo")) == reads
    assert init_integration.state is ConfigEntryState.LOADED


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_second_doorbell_paired_while_running(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that a hub announcement reads both doorbells once a second one is paired.

    Only the doorbell whose last alarm is a new ring fires, the one paired
    while the entry runs, and the socket stays the one opened at the setup.
    """
    _pair_back_door(fake_device)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    porch = fake_device.children[HUB_CAMERA_ID]
    reads = len(porch.requests("getLastAlarmInfo"))
    _report_alarm(fake_device.children[BACK_DOOR_ID], str(LATEST))

    await _ring(hass, ring_port, HOST)

    assert len(porch.requests("getLastAlarmInfo")) == reads + 1
    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert _state(hass, PORCH_EVENT).state == STATE_UNKNOWN
    assert len(ring_port.transports) == 1


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_doorbell_replaced_while_running(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that a hub announcement rings the doorbell that replaced the only one.

    The hub lists the back door doorbell in place of the porch one; once the
    porch one is gone, an announcement goes to the back door one at once.
    """
    _pair_back_door(fake_device)
    _unpair_porch(fake_device)
    await _list_without_porch(hass, freezer, CHILD_REMOVAL_LISTS)
    assert HUB_CAMERA_ID not in init_integration.runtime_data.coordinators

    await _ring(hass, ring_port, HOST)

    assert _rang_now(hass, BACK_DOOR_EVENT)
    assert hass.states.get(PORCH_EVENT) is None
    assert ring_port.listening


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_socket_closed_with_the_last_doorbell(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that the socket closes once the hub let its only doorbell go.

    It stays open while the hub may still list the doorbell again.
    """
    _unpair_porch(fake_device)
    await _list_without_porch(hass, freezer, CHILD_REMOVAL_LISTS - 1)
    assert ring_port.listening

    await _list_without_porch(hass, freezer, 1)

    assert HUB_CAMERA_ID not in init_integration.runtime_data.coordinators
    assert not ring_port.listening


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_ring_handled_once_the_last_doorbell_left(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that an announcement handled once the last doorbell left is dropped.

    The datagram arrives just before the user removes the doorbell the hub
    no longer lists, and is handled right after: nothing is read nor fired.
    """
    porch = init_integration.runtime_data.coordinators[HUB_CAMERA_ID]
    doorbell = fake_device.children[HUB_CAMERA_ID]
    reads = len(doorbell.requests("getLastAlarmInfo"))
    _unpair_porch(fake_device)
    await _list_without_porch(hass, freezer, 1)
    assert (device_entry := porch.async_device_entry()) is not None

    with patch.object(
        init_integration,
        "async_create_background_task",
        wraps=init_integration.async_create_background_task,
    ) as create_task:
        ring_port.ring(HOST)
        assert await async_remove_config_entry_device(
            hass, init_integration, device_entry
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    assert f"{DOMAIN} doorbell ring" not in [
        call.args[2] for call in create_task.call_args_list
    ]
    assert len(doorbell.requests("getLastAlarmInfo")) == reads
    assert not _rang_now(hass, PORCH_EVENT)
    assert not ring_port.listening


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_overlapping_changes_register_once(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    ring_port: RingWire,
) -> None:
    """Test that changes of the devices of an entry that overlap register it once.

    The port is taken at the setup, then freed, and two changes come while
    the address of the hub is still being resolved: the doorbell rings, and
    the socket closes with the entry, so that no registration is left over.
    """
    ring_port.error = OSError("Address already in use")
    await setup_integration(hass, mock_config_entry)
    ring_port.error = None
    release = asyncio.Event()

    async def resolve_later(host: str) -> frozenset[str]:
        """Resolve the address of a host once released."""
        await release.wait()
        return await _async_addresses(host)

    with patch(
        "custom_components.tapo_kasa.client.ring._async_addresses", resolve_later
    ):
        for _ in range(2):
            async_dispatcher_send(hass, SIGNAL_NEW_DEVICE.format(ENTRY_ID))
        await asyncio.sleep(0)
        assert not ring_port.transports
        release.set()
        await hass.async_block_till_done(wait_background_tasks=True)

    assert len(ring_port.transports) == 1
    await _ring(hass, ring_port, HOST)
    assert _rang_now(hass, PORCH_EVENT)
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert not ring_port.listening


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
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, wires: list[object]
) -> MockConfigEntry:
    """Set up a second doorbell reached directly, on another address.

    Its wire fake joins those of the test, so that the log hunt covers its
    sessions and its identifiers.
    """
    device = FakeDevice.load(DOORBELL_FIXTURE)
    basic = device.responses["getDeviceInfo"]["device_info"]["basic_info"]
    basic.update({"device_alias": BACK_DOOR, "mac": BACK_DOOR_MAC.replace(":", "-")})
    wires.append(PassthroughWire(aioclient_mock, device, host=OTHER_HOST))
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=OTHER_ENTRY_ID,
        unique_id=BACK_DOOR_MAC.lower(),
        title=BACK_DOOR,
        data=entry_data(device, TapoKasaEncryption.PASSTHROUGH, host=OTHER_HOST),
    )
    await setup_integration(hass, entry)
    return entry


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_one_socket_for_every_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    init_integration: MockConfigEntry,
    ring_port: RingWire,
    wires: list[object],
) -> None:
    """Test that the entries share one socket, closed with the last of them."""
    other = await _add_second_doorbell(hass, aioclient_mock, wires)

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
    wires: list[object],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a port that cannot be opened is reported once for every entry."""
    ring_port.error = OSError("Address already in use")
    with caplog.at_level(logging.WARNING):
        await setup_integration(hass, mock_config_entry)
        other = await _add_second_doorbell(hass, aioclient_mock, wires)

    assert other.state is ConfigEntryState.LOADED
    assert caplog.text.count(PORT_WARNING) == 1
    assert ring_port.transports == []


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_port_warning_logged_again_after_recovery(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    ring_port: RingWire,
    wires: list[object],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the port is reported again when it fails after it was opened."""
    ring_port.error = OSError("Address already in use")
    with caplog.at_level(logging.WARNING):
        await setup_integration(hass, mock_config_entry)
        ring_port.error = None
        other = await _add_second_doorbell(hass, aioclient_mock, wires)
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


def _components(hub: FakeDevice) -> dict[str, set[str]]:
    """Return the components the component list of a hub names for each device."""
    value = hub.responses.get(COMPONENT_LIST[hub.dialect])
    return {
        item["device_id"]: {
            component.get("id", component.get("name"))
            for component in item.get("component_list", ())
        }
        for result in (value if isinstance(value, list) else [value])
        if isinstance(result, dict)
        for item in result.get(COMPONENT_LIST_KEY, ())
    }


def _trigger_unique_ids(hub: FakeDevice) -> set[str]:
    """Return the unique ids of the event entities the trigger logs of a hub call for.

    Each device of a category with events whose hub keeps its trigger log
    calls for one, as the fixture of the hub tells.
    """
    components = _components(hub)
    return {
        f"{ENTRY_ID}_{device_id}_{TRIGGER_KEYS[category]}"
        for entry in listed_entries(hub.responses, hub.dialect)
        if (category := entry.get("category")) in TRIGGER_KEYS
        and "trigger_log" in components.get(device_id := entry["device_id"], ())
    }


def _fired(events: list[Event[EventStateChangedData]], entity_id: str) -> Iterator[Any]:
    """Yield the event type of each event an entity fired, with its angle if any."""
    for event in events:
        if (
            event.data["entity_id"] == entity_id
            and (new := event.data["new_state"]) is not None
            and new.attributes.get(ATTR_EVENT_TYPE) is not None
        ):
            yield (
                new.attributes[ATTR_EVENT_TYPE]
                if (degrees := new.attributes.get(ATTR_DEGREES)) is None
                else (new.attributes[ATTR_EVENT_TYPE], degrees)
            )


def _log(
    hub: FakeDevice, child_id: str, *entries: tuple[str, JsonObject | None]
) -> None:
    """Record entries in the log of a device paired with a hub, oldest first."""
    for event, params in entries:
        hub.log(child_id, event, params)


def _trigger_reads(hub: FakeDevice, child_id: str) -> int:
    """Return how many times the log of a device paired with a hub was read."""
    return len(hub.children[child_id].requests("get_trigger_logs"))


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up(HUB_FIXTURES))
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_trigger_entities_of_every_hub(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that each device a hub keeps a trigger log for gets its event entity."""
    assert {
        entry.unique_id
        for entry in er.async_entries_for_config_entry(
            entity_registry, init_integration.entry_id
        )
        if not entry.unique_id.endswith("_doorbell")
    } == _trigger_unique_ids(fake_device)


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_only_buttons_enabled_by_default(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that only the buttons are enabled and read by default."""
    enabled = {
        entry.entity_id
        for entry in er.async_entries_for_config_entry(
            entity_registry, init_integration.entry_id
        )
        if entry.disabled_by is None
    }
    assert enabled == {BUTTON_EVENT, DIAL_EVENT}
    for _ in range(3):
        await advance(hass, freezer, CYCLE)

    assert {
        child_id
        for child_id in fake_device.children
        if fake_device.children[child_id].requests("get_trigger_logs")
    } == {BUTTON_ID, DIAL_ID}


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_entity_enabled_later(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that an entity enabled later reads the log from then on.

    What the log held before is history.
    """
    events = async_capture_events(hass, EVENT_STATE_CHANGED)
    _log(fake_device, MOTION_ID, ("motion", None))
    await advance(hass, freezer, CYCLE)
    assert _trigger_reads(fake_device, MOTION_ID) == 0

    entity_registry.async_update_entity(MOTION_EVENT, disabled_by=None)
    await advance(hass, freezer, ENABLE_DELAY)
    await advance(hass, freezer, CYCLE)
    assert _trigger_reads(fake_device, MOTION_ID) > 0
    assert list(_fired(events, MOTION_EVENT)) == []

    _log(fake_device, MOTION_ID, ("motion", None))
    await advance(hass, freezer, CYCLE)
    assert list(_fired(events, MOTION_EVENT)) == [TapoKasaTriggerEventType.MOTION]


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_button_events(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the presses and the turns of a button with a dial.

    A turn carries its angle; a turn of no angle, a low battery alert and an
    entry of an unknown name fire nothing and are logged once by name.
    """
    caplog.set_level(logging.DEBUG, logger="custom_components.tapo_kasa.event")
    events = async_capture_events(hass, EVENT_STATE_CHANGED)
    await advance(hass, freezer, CYCLE)
    _log(
        fake_device,
        DIAL_ID,
        ("singleClick", None),
        ("doubleClick", None),
        ("rotation", {"rotate_deg": 30}),
        ("rotation", {"rotate_deg": -60}),
        ("rotation", {"rotate_deg": 0}),
        ("rotation", None),
        ("rotation", {"rotate_deg": "a lot"}),
        ("lowBattery", None),
        ("longPress", None),
    )
    await advance(hass, freezer, CYCLE)
    _log(fake_device, DIAL_ID, ("lowBattery", None))
    await advance(hass, freezer, CYCLE)

    assert list(_fired(events, DIAL_EVENT)) == [
        TapoKasaTriggerEventType.SINGLE_PRESS,
        TapoKasaTriggerEventType.DOUBLE_PRESS,
        (TapoKasaTriggerEventType.ROTATE_CLOCKWISE, 30),
        (TapoKasaTriggerEventType.ROTATE_COUNTERCLOCKWISE, 60),
    ]
    assert [
        record.getMessage()
        for record in caplog.records
        if record.name == "custom_components.tapo_kasa.event"
    ] == [
        f"Trigger log entry {name} of Lounge dial fires no button event"
        for name in ("rotation", "lowBattery", "longPress")
    ]
    state = hass.states.get(DIAL_EVENT)
    assert state is not None
    assert "timestamp" not in state.attributes
    assert "eventId" not in state.attributes


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_unknown_entries_logged_within_bounds(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a hub inventing entry names neither lengthens the log nor fills memory.

    Each name is logged cut to the length of a line. The names logged are
    remembered up to a bound, so that a name logged long ago, then pushed
    out by newer ones, is logged again.
    """
    caplog.set_level(logging.DEBUG, logger="custom_components.tapo_kasa.event")
    await advance(hass, freezer, CYCLE)
    names = [f"invented{index:03}{'z' * 100}" for index in range(70)]
    for start in range(0, len(names), 5):
        _log(fake_device, DIAL_ID, *((name, None) for name in names[start : start + 5]))
        await advance(hass, freezer, CYCLE)
    _log(fake_device, DIAL_ID, (names[0], None), (names[-1], None))
    await advance(hass, freezer, CYCLE)

    logged = [
        record.getMessage()
        for record in caplog.records
        if record.name == "custom_components.tapo_kasa.event"
    ]
    assert logged == [
        f"Trigger log entry {name[:40]} of Lounge dial fires no button event"
        for name in (*names, names[0])
    ]


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_s200b_button_dial(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the S200B button offers and fires the turns of its dial.

    Its hub logs the turns as an S200D does, in signed multiples of 30
    degrees, several within one second, between the presses: each fires
    with its angle and none is logged as firing no event.
    """
    caplog.set_level(logging.DEBUG, logger="custom_components.tapo_kasa.event")
    events = async_capture_events(hass, EVENT_STATE_CHANGED)
    assert _state(hass, BUTTON_EVENT).attributes["event_types"] == [
        TapoKasaTriggerEventType.SINGLE_PRESS,
        TapoKasaTriggerEventType.DOUBLE_PRESS,
        TapoKasaTriggerEventType.ROTATE_CLOCKWISE,
        TapoKasaTriggerEventType.ROTATE_COUNTERCLOCKWISE,
    ]
    await advance(hass, freezer, CYCLE)
    _log(
        fake_device,
        BUTTON_ID,
        ("singleClick", None),
        ("rotation", {"rotate_deg": -60}),
        ("rotation", {"rotate_deg": 60}),
        ("rotation", {"rotate_deg": -30}),
        ("rotation", {"rotate_deg": 90}),
        ("doubleClick", None),
    )
    await advance(hass, freezer, CYCLE)

    assert list(_fired(events, BUTTON_EVENT)) == [
        TapoKasaTriggerEventType.SINGLE_PRESS,
        (TapoKasaTriggerEventType.ROTATE_COUNTERCLOCKWISE, 60),
        (TapoKasaTriggerEventType.ROTATE_CLOCKWISE, 60),
        (TapoKasaTriggerEventType.ROTATE_COUNTERCLOCKWISE, 30),
        (TapoKasaTriggerEventType.ROTATE_CLOCKWISE, 90),
        TapoKasaTriggerEventType.DOUBLE_PRESS,
    ]
    assert "fires no" not in caplog.text


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("child_id", "entity_id", "entries", "fired"),
    [
        (MOTION_ID, MOTION_EVENT, [("motion", None)], ["motion"]),
        (
            CONTACT_ID,
            CONTACT_EVENT,
            [("open", None), ("close", None), ("keepOpen", None)],
            ["opened", "closed", "left_open"],
        ),
        (
            LEAK_ID,
            LEAK_EVENT,
            [("waterLeak", None), ("waterDry", None)],
            ["leak_detected", "leak_cleared"],
        ),
        (
            CLIMATE_ID,
            COMFORT_EVENT,
            [
                ("tooDry", None),
                ("tooWet", None),
                ("tooHumid", None),
                ("tooHot", None),
                ("tooCold", None),
            ],
            ["too_dry", "too_humid", "too_humid", "too_hot", "too_cold"],
        ),
        (
            SWITCH_ID,
            PRESS_EVENT,
            [
                ("singleClick", {"on_off": True}),
                ("singleClick", {"on_off": False}),
                ("singleClick", None),
                ("singleClick", {"on_off": 1}),
            ],
            ["turned_on", "turned_off"],
        ),
    ],
)
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_sensor_and_switch_events(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    child_id: str,
    entity_id: str,
    entries: list[tuple[str, JsonObject | None]],
    fired: list[str],
) -> None:
    """Test the events of the sensors and of the battery light switches."""
    fake_device.online(CONTACT_ID)
    await setup_integration(hass, mock_config_entry)
    events = async_capture_events(hass, EVENT_STATE_CHANGED)
    await advance(hass, freezer, CYCLE)
    _log(fake_device, child_id, *entries)
    await advance(hass, freezer, CYCLE)

    assert list(_fired(events, entity_id)) == fired


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_trigger_events_not_replayed_after_reload(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a press logged while the entry reloads is never fired."""
    events = async_capture_events(hass, EVENT_STATE_CHANGED)
    await advance(hass, freezer, CYCLE)
    _log(fake_device, DIAL_ID, ("singleClick", None))
    assert await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()
    await advance(hass, freezer, CYCLE)
    _log(fake_device, DIAL_ID, ("doubleClick", None))
    await advance(hass, freezer, CYCLE)

    assert list(_fired(events, DIAL_EVENT)) == [TapoKasaTriggerEventType.DOUBLE_PRESS]


@given(
    st.sampled_from(TRIGGER_EVENTS),
    st.sampled_from(
        ["rotation", "singleClick", "doubleClick", "motion", "open", "tooDry"]
    )
    | st.text(max_size=12),
    st.dictionaries(
        st.sampled_from(["rotate_deg", "on_off"]) | st.text(max_size=8),
        DECODED_VALUES,
        max_size=3,
    ),
)
def test_trigger_description_of_any_entry(
    description: Any, event: str, params: JsonObject
) -> None:
    """Test that any entry fires a type the entity offers, or nothing.

    Only a turn carries attributes: its angle, of at least one degree.
    """
    log = TapoKasaTriggerLog(log_id=1, event=event, timestamp=0, params=params)

    event_type = description.event_type(log)
    attributes = description.attributes(log)

    assert event_type is None or event_type in description.event_types
    assert attributes == {} or (
        event_type in TURNS
        and set(attributes) == {ATTR_DEGREES}
        and type(attributes[ATTR_DEGREES]) is int
        and attributes[ATTR_DEGREES] >= 1
    )


@given(
    DECODED_VALUES
    | st.integers(min_value=-1, max_value=LATEST_TIMESTAMP + 1).flatmap(
        lambda seconds: st.sampled_from([seconds, str(seconds)])
    )
)
def test_alarm_time_of_any_answer(value: Any) -> None:
    """Test that the time of any last alarm is read without failing.

    It is none, the 0 of a device that never alarmed, or a time a date
    holds, which a ring then carries.
    """
    seconds = event_platform._seconds(value)

    assert seconds is None or 0 <= seconds <= LATEST_TIMESTAMP
    if seconds:
        assert dt_util.utc_from_timestamp(seconds).isoformat().endswith("+00:00")


def test_event_attribute_names() -> None:
    """Test that the attributes of turns and rings keep the names automations read."""
    assert ATTR_DEGREES == "degrees"
    assert ATTR_ALARM_TIME == "alarm_time"


@pytest.mark.parametrize(
    "fixture_name", sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)
)
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every event goes unavailable with its device, and comes back.

    An event shows when it last fired, which only a new ring or a new
    entry of a trigger log changes.
    """
    await assert_state_follows_device(
        hass, freezer, init_integration, fake_device, Platform.EVENT
    )
