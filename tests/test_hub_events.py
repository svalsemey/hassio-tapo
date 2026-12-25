"""Tests of the poller of the trigger logs of the devices paired with a hub."""

import asyncio
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from json import dumps
import logging
import time
from typing import Any, Final
from unittest.mock import patch

from custom_components.tapo_kasa import hub_events
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDevice,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaSnapshot,
    TapoKasaTriggerLog,
    catalog,
)
from custom_components.tapo_kasa.const import (
    EVENT_MAX_DELAY,
    EVENT_MAX_ENTRIES,
    EVENT_MIN_DELAY,
    EVENT_PAGE_SIZE,
    EVENT_STALE_SECONDS,
    HUB_UPDATE_INTERVAL,
)
from custom_components.tapo_kasa.hub_events import TapoKasaHubEvents, hub_time
from custom_components.tapo_kasa.sensor import CLOCK_OFFSETS, SENSORS
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_fire_time_changed_exact,
)

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .conftest import advance, give_up, setup_integration
from .fake_device import CHILD_LIST, UNKNOWN_METHOD, FakeDevice, listed_entries
from .strategies import DECODED_VALUES
from .wire_aes import AesWire

# Fixtures of a SMART hub with a device of every kind, and of a camera hub
# with sensors and buttons.
SMART_HUB: Final = "hub_h100"
CAMERA_HUB: Final = "hub_h200_sensors"

# Unix seconds the hubs of the fixtures report as their time.
HUB_TIME: Final = 1766239255

# Devices paired with the SMART hub: an S200B button and an S200D remote
# dimmer, both with a dial, a motion sensor, a climate sensor with an empty
# log, and a contact sensor the hub lists out of reach.
BUTTON: Final = "99AB37C7338780BBAC9AE2B39D1FE22D548CD2E6"
DIAL: Final = "2565656D96605F5C8BED4449851F7E7922BAEE91"
MOTION: Final = "499F30543B78E71EFBB8DF3EF846EC961FA1034F"
CLIMATE: Final = "BD54AE16E4F0A5445DEDD66669665135ECA1CAA6"
CONTACT: Final = "37E279D0509A9E70E675512520AF02A19BC59F89"

# Button paired with the camera hub, whose log the hub answers empty.
CAMERA_BUTTON: Final = "322A778783754900749A44B4BF1CC44B42753F4F"

# One cycle of the poller at its shortest pause.
CYCLE: Final = timedelta(seconds=EVENT_MIN_DELAY)

# Time after which the poller no longer takes the time of a hub it noted as
# it is when a new entry looks too old by it, with a margin.
CLOCK_DOUBTED: Final = timedelta(seconds=61)

# Unix seconds of 2000-01-01, the clock a hub kept from any time server
# restarts on.
RESTARTED_CLOCK: Final = 946684800

# Start of the messages about the time of the SMART hub not read again and
# read again.
CLOCK_FAILED: Final = "Time of Hallway hub not read again"
CLOCK_RECOVERED: Final = "Time of Hallway hub is read again"

# Logger of the trackers of the trigger logs.
TRACKER_LOGGER: Final = "custom_components.tapo_kasa.client.triggers"

# Start of the messages about the cycles failing and reading again, and
# about one log failing and read again.
CYCLE_FAILED: Final = "Trigger logs of the devices paired with Hallway hub not read"
CYCLE_RECOVERED: Final = "Trigger logs of the devices paired with Hallway hub are read"
LOG_FAILED: Final = "Trigger log of Bedside button not read"
LOG_RECOVERED: Final = "Trigger log of Bedside button is read again"

# Identity of a made-up hub, for the snapshots built by the tests.
HUB_INFO: Final = TapoKasaDeviceInfo(
    device_id="0000000000000000000000000000000000000002",
    mac="",
    model="H100",
    name="Test hub",
    device_type="SMART.TAPOHUB",
    kind=TapoKasaDeviceKind.HUB,
    dialect=TapoKasaDialect.SMART,
    hw_version=None,
    sw_version=None,
)


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Set up no platform: the tests register with the poller themselves."""
    return []


@pytest.fixture(name="fixture_name")
def fixture_name_fixture() -> str:
    """Return the SMART hub unless a test names another device."""
    return SMART_HUB


@pytest.fixture(autouse=True)
def hub_time_fixture(freezer: FrozenDateTimeFactory) -> None:
    """Start the tests at the time the hubs of the fixtures report."""
    freezer.move_to(datetime.fromtimestamp(HUB_TIME, UTC))


class Listener:
    """Listener of a trigger log that keeps every entry it was handed."""

    def __init__(self) -> None:
        """Start without any entry."""
        self.batches: list[tuple[TapoKasaTriggerLog, ...]] = []

    def __call__(self, logs: Sequence[TapoKasaTriggerLog]) -> None:
        """Keep the entries of one read."""
        self.batches.append(tuple(logs))

    @property
    def events(self) -> list[tuple[int, str]]:
        """Return the identifier and the name of every entry handed, in order."""
        return [(log.log_id, log.event) for batch in self.batches for log in batch]


def _poller(entry: MockConfigEntry) -> TapoKasaHubEvents:
    """Return the poller of the trigger logs of a hub entry."""
    assert isinstance(poller := entry.runtime_data.triggers, TapoKasaHubEvents)
    return poller


def _reads(device: FakeDevice, child_id: str) -> list[tuple[int, int]]:
    """Return the start and the size of each page of the log of a child read."""
    return [
        (call.params["start_id"], call.params["page_size"])
        for call in device.children[child_id].requests("get_trigger_logs")
    ]


def _levels(caplog: pytest.LogCaptureFixture, start: str) -> list[int]:
    """Return the level of each message logged that starts with a text."""
    return [
        record.levelno
        for record in caplog.records
        if record.getMessage().startswith(start)
    ]


def _age(device: FakeDevice, child_id: str, log_id: int, seconds: float) -> None:
    """Make an entry of the log of a child older by a number of seconds."""
    for entry in device.children[child_id].trigger_logs or ():
        if entry["id"] == log_id:
            entry["timestamp"] -= seconds


def _time_answer(seconds: int) -> JsonObject:
    """Return an answer of a SMART hub to its time read, at some Unix seconds."""
    return {"timestamp": seconds, "time_diff": 60, "region": "Europe/Paris"}


def _clear(device: FakeDevice, child_id: str) -> None:
    """Empty the log of a child, which then holds the entries logged from now on."""
    child = device.children[child_id]
    child.responses.pop("get_trigger_logs", None)
    child.trigger_logs = []


def _unlist(device: FakeDevice, *child_ids: str) -> list[JsonObject]:
    """Make a hub stop listing some devices, and return the entries it listed them with."""
    entries = [
        entry
        for entry in listed_entries(device.responses, device.dialect)
        if entry.get("device_id") in child_ids
    ]
    device._edit(
        CHILD_LIST[device.dialect],
        catalog.CHILD_LIST_KEY,
        lambda listed: [entry for entry in listed if entry not in entries],
    )
    return entries


def _list_again(device: FakeDevice, entries: Sequence[JsonObject]) -> None:
    """Make a hub list again devices it stopped listing, with their entries."""
    device._edit(
        CHILD_LIST[device.dialect],
        catalog.CHILD_LIST_KEY,
        lambda listed: [*listed, *entries],
    )


def _entry(log_id: int, event: str) -> JsonObject:
    """Return an entry of a trigger log stamped now."""
    return {"id": log_id, "timestamp": int(time.time()), "event": event}


@contextmanager
def _on_requests(
    device: FakeDevice, action: Callable[[], None], *, logs: bool = True
) -> Generator[None]:
    """Run an action whenever a request reaches a hub, if it reads a trigger log.

    Without logs, the action runs for the requests that read no trigger
    log instead. It runs before the hub answers: it can raise in place of
    the answer, or move the time to make the request take long.
    """
    handle = device.handle

    def handled(request: JsonObject) -> JsonObject:
        """Run the action for the requests it concerns, then answer."""
        if ("get_trigger_logs" in dumps(request)) is logs:
            action()
        return handle(request)

    with patch.object(device, "handle", side_effect=handled):
        yield


def _stall() -> None:
    """Leave a request unanswered until the time limit of the client."""
    raise TimeoutError


@contextmanager
def _refused(device: FakeDevice, child_id: str) -> Generator[None]:
    """Make a child refuse every read of its log, the log being kept aside."""
    child = device.children[child_id]
    logs, child.trigger_logs = child.trigger_logs, None
    child.set("get_trigger_logs", UNKNOWN_METHOD[TapoKasaDialect.SMART])
    try:
        yield
    finally:
        del child.responses["get_trigger_logs"]
        child.trigger_logs = logs


async def _elapse(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float
) -> None:
    """Move the time forward by exactly some seconds, and let what is due run.

    Unlike advance, nothing planned after that time runs.
    """
    freezer.tick(seconds)
    async_fire_time_changed_exact(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, *child_ids: str
) -> tuple[TapoKasaHubEvents, Listener]:
    """Set up a hub entry and register one listener for the logs of devices."""
    await setup_integration(hass, entry)
    poller = _poller(entry)
    listener = Listener()
    for child_id in child_ids:
        poller.register(child_id, listener)
    return poller, listener


async def test_nothing_read_without_registration(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that no log is read while nothing listens to one."""
    poller, _ = await _setup(hass, mock_config_entry)
    for _ in range(10):
        await advance(hass, freezer, CYCLE)

    assert not any(
        child.requests("get_trigger_logs") for child in fake_device.children.values()
    )
    assert poller.last_cycle is None
    assert poller.delay == EVENT_MIN_DELAY
    assert (
        poller.batching
        is mock_config_entry.runtime_data.device.protocol.children_batching
    )


async def test_first_read_arms(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the log held at the first read is history, and later entries fire."""
    poller, listener = await _setup(hass, mock_config_entry, BUTTON)
    assert not poller.armed(BUTTON)
    await _elapse(hass, freezer, EVENT_MIN_DELAY / 2)
    assert _reads(fake_device, BUTTON) == []

    await _elapse(hass, freezer, EVENT_MIN_DELAY / 2)
    assert _reads(fake_device, BUTTON) == [(0, EVENT_PAGE_SIZE)]
    assert poller.armed(BUTTON)
    assert not poller.armed(DIAL)
    assert poller.last_cycle == 0
    assert listener.events == []

    first = fake_device.log(BUTTON, "singleClick")
    second = fake_device.log(BUTTON, "doubleClick")
    await advance(hass, freezer, CYCLE)
    assert listener.batches == [
        (
            TapoKasaTriggerLog(
                log_id=first, event="singleClick", timestamp=HUB_TIME + 1
            ),
            TapoKasaTriggerLog(
                log_id=second, event="doubleClick", timestamp=HUB_TIME + 1
            ),
        )
    ]
    await advance(hass, freezer, CYCLE)
    assert len(listener.batches) == 1


async def test_registrations(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a log is read while a callback listens to it.

    A device registered anew starts from a new tracker: what its log got
    while nothing listened is history.
    """
    poller, dial = await _setup(hass, mock_config_entry, DIAL)
    first, second = Listener(), Listener()
    end_first = poller.register(BUTTON, first)
    end_second = poller.register(BUTTON, second)
    await advance(hass, freezer, CYCLE)
    pressed = fake_device.log(BUTTON, "singleClick")
    await advance(hass, freezer, CYCLE)
    assert first.events == second.events == [(pressed, "singleClick")]

    end_first()
    again = fake_device.log(BUTTON, "doubleClick")
    await advance(hass, freezer, CYCLE)
    assert first.events == [(pressed, "singleClick")]
    assert second.events == [(pressed, "singleClick"), (again, "doubleClick")]

    end_second()
    button_reads = len(_reads(fake_device, BUTTON))
    dial_reads = len(_reads(fake_device, DIAL))
    await advance(hass, freezer, CYCLE)
    assert len(_reads(fake_device, BUTTON)) == button_reads
    assert len(_reads(fake_device, DIAL)) == dial_reads + 1
    assert not poller.armed(BUTTON)
    assert poller.armed(DIAL)

    missed = fake_device.log(BUTTON, "singleClick")
    renewed = Listener()
    poller.register(BUTTON, renewed)
    await advance(hass, freezer, CYCLE)
    assert poller.armed(BUTTON)
    assert renewed.events == []
    latest = fake_device.log(BUTTON, "doubleClick")
    await advance(hass, freezer, CYCLE)
    assert renewed.events == [(latest, "doubleClick")]
    assert missed not in {log_id for log_id, _ in renewed.events}
    assert dial.events == []


async def test_last_registration_ends_the_reads(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the reads stop with the last registration, and start again with one."""
    poller, _ = await _setup(hass, mock_config_entry)
    end = poller.register(BUTTON, Listener())
    end()
    for _ in range(3):
        await advance(hass, freezer, CYCLE)
    assert _reads(fake_device, BUTTON) == []

    poller.register(BUTTON, Listener())
    await advance(hass, freezer, CYCLE)
    assert _reads(fake_device, BUTTON) == [(0, EVENT_PAGE_SIZE)]


async def test_stopped_poller_reads_nothing(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a stopped poller reads nothing, and stops again with its entry."""
    poller, _ = await _setup(hass, mock_config_entry)
    await poller.async_stop()
    poller.register(BUTTON, Listener())
    for _ in range(3):
        await advance(hass, freezer, CYCLE)
    assert _reads(fake_device, BUTTON) == []

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED


async def test_each_listener_gets_the_entries(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a listener that ends another registration does not deprive it.

    The entries of a read reach every listener registered when they were
    handed out; a listener whose registration ended gets no later ones.
    """
    poller, _ = await _setup(hass, mock_config_entry)
    second = Listener()
    first = Listener()

    def first_then_end_second(logs: Sequence[TapoKasaTriggerLog]) -> None:
        """Keep the entries, then end the registration of the second listener."""
        first(logs)
        if len(first.batches) == 1:
            end_second()

    poller.register(BUTTON, first_then_end_second)
    end_second = poller.register(BUTTON, second)
    await advance(hass, freezer, CYCLE)
    pressed = fake_device.log(BUTTON, "singleClick")
    await advance(hass, freezer, CYCLE)
    again = fake_device.log(BUTTON, "singleClick")
    await advance(hass, freezer, CYCLE)

    assert first.events == [(pressed, "singleClick"), (again, "singleClick")]
    assert second.events == [(pressed, "singleClick")]


@pytest.mark.parametrize("inclusive", [True, False])
async def test_entries_read_back(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    inclusive: bool,
) -> None:
    """Test that the pages further back are read in the same cycle.

    The hub repeats the entry a page starts from, or not.
    """
    fake_device.children[BUTTON].inclusive_logs = inclusive
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    logged = [fake_device.log(BUTTON, "singleClick") for _ in range(12)]

    await advance(hass, freezer, CYCLE)

    assert listener.events == [(log_id, "singleClick") for log_id in logged]
    assert len(listener.batches) == 1
    assert _reads(fake_device, BUTTON)[1:] == [
        (0, EVENT_PAGE_SIZE),
        (logged[2], EVENT_PAGE_SIZE),
    ]


async def test_new_entries_beyond_the_bound(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that only the newest entries are fired beyond the bound, with a warning."""
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    logged = [
        fake_device.log(BUTTON, "singleClick") for _ in range(EVENT_MAX_ENTRIES + 5)
    ]

    await advance(hass, freezer, CYCLE)
    await advance(hass, freezer, CYCLE)

    assert listener.events == [
        (log_id, "singleClick") for log_id in logged[-EVENT_MAX_ENTRIES:]
    ]
    assert [
        record.levelno
        for record in caplog.records
        if record.name == TRACKER_LOGGER and record.levelno >= logging.WARNING
    ] == [logging.WARNING]


@pytest.mark.parametrize(
    ("fixture_name", "child_id"), [(SMART_HUB, BUTTON), (CAMERA_HUB, CAMERA_BUTTON)]
)
async def test_stale_entries_dropped(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    child_id: str,
) -> None:
    """Test that an entry too old by the clock of the hub is not fired.

    A SMART hub reports its time in its time read, a camera hub in its clock
    status; both keep counting from their last report.
    """
    _clear(fake_device, child_id)
    _, listener = await _setup(hass, mock_config_entry, child_id)
    for _ in range(5):
        await advance(hass, freezer, CYCLE)
    old = fake_device.log(child_id, "singleClick")
    fresh = fake_device.log(child_id, "doubleClick")
    _age(fake_device, child_id, old, EVENT_STALE_SECONDS + 1)
    _age(fake_device, child_id, fresh, EVENT_STALE_SECONDS - 1)

    await advance(hass, freezer, CYCLE)

    assert listener.events == [(fresh, "doubleClick")]


async def test_entries_of_any_age_without_hub_time(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that every new entry is fired while the hub never told its time."""
    fake_device.set("get_device_time", {"timestamp": 0, "time_diff": 60})
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    old = fake_device.log(BUTTON, "singleClick")
    _age(fake_device, BUTTON, old, 10 * EVENT_STALE_SECONDS)

    await advance(hass, freezer, CYCLE)

    assert listener.events == [(old, "singleClick")]


async def test_entries_of_any_age_with_a_corrupt_hub_time(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a time of the hub with hundreds of digits is taken as unknown.

    The cycles go on, firing every new entry whatever its age.
    """
    fake_device.set("get_device_time", {"timestamp": 10**400, "time_diff": 60})
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    old = fake_device.log(BUTTON, "singleClick")
    _age(fake_device, BUTTON, old, 10 * EVENT_STALE_SECONDS)
    await advance(hass, freezer, CYCLE)
    fresh = fake_device.log(BUTTON, "doubleClick")

    await advance(hass, freezer, CYCLE)

    assert listener.events == [(old, "singleClick"), (fresh, "doubleClick")]


async def test_entry_with_a_corrupt_timestamp_dropped(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that an entry stamped with hundreds of digits is left out of its page.

    The other entries of the page are fired, and so are those of the next
    cycles.
    """
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    corrupt = fake_device.log(BUTTON, "singleClick")
    _age(fake_device, BUTTON, corrupt, -(10**400))
    fresh = fake_device.log(BUTTON, "doubleClick")
    await advance(hass, freezer, CYCLE)
    later = fake_device.log(BUTTON, "singleClick")

    await advance(hass, freezer, CYCLE)

    assert listener.events == [(fresh, "doubleClick"), (later, "singleClick")]


@pytest.mark.parametrize("fixture_name", [CAMERA_HUB])
async def test_hub_clock_followed(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a new time the hub reports replaces the one counted from before.

    A refresh that does not bring the time keeps counting from the last one.
    """
    _clear(fake_device, CAMERA_BUTTON)
    _, listener = await _setup(hass, mock_config_entry, CAMERA_BUTTON)
    await advance(hass, freezer, CYCLE)
    fake_device.set(
        "getClockStatus",
        {"system": {"clock_status": {"seconds_from_1970": int(time.time()) - 1000}}},
    )
    await advance(hass, freezer, timedelta(seconds=5))
    behind = fake_device.log(CAMERA_BUTTON, "singleClick")
    _age(fake_device, CAMERA_BUTTON, behind, 1000)
    await advance(hass, freezer, CYCLE)
    assert listener.events == [(behind, "singleClick")]

    fake_device.set("getClockStatus", UNKNOWN_METHOD[TapoKasaDialect.CAMERA])
    await advance(hass, freezer, timedelta(seconds=5))
    older = fake_device.log(CAMERA_BUTTON, "doubleClick")
    _age(fake_device, CAMERA_BUTTON, older, 2000)
    await advance(hass, freezer, CYCLE)

    assert listener.events == [(behind, "singleClick")]


@pytest.mark.parametrize(
    ("reported", "stamped"),
    [(RESTARTED_CLOCK, RESTARTED_CLOCK), (0, 30)],
    ids=["clock_set_back", "no_time"],
)
async def test_restarted_hub_time_read_again(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    reported: int,
    stamped: int,
) -> None:
    """Test that a hub restarted on another clock since its time read keeps its entries.

    The hub, kept from any time server, restarts on a clock set back or
    without any time, and stamps its entries by it: they look decades old
    by the time noted before. The time is read again once, and the entries
    are aged by what the hub answers then, or fired whatever their age when
    it answers no time.
    """
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CLOCK_DOUBTED)
    fake_device.set("get_device_time", _time_answer(reported))
    first = fake_device.log(BUTTON, "singleClick")
    _age(fake_device, BUTTON, first, int(time.time()) - stamped)
    reads = len(fake_device.requests("get_device_time"))

    await advance(hass, freezer, CYCLE)

    assert listener.events == [(first, "singleClick")]
    assert len(fake_device.requests("get_device_time")) == reads + 1

    second = fake_device.log(BUTTON, "doubleClick")
    _age(fake_device, BUTTON, second, int(time.time()) - stamped - 1)
    await advance(hass, freezer, CYCLE)

    assert listener.events == [(first, "singleClick"), (second, "doubleClick")]
    assert len(fake_device.requests("get_device_time")) == reads + 1


async def test_entry_read_late_dropped_once_the_time_is_read_again(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a new entry too old by a time noted a while ago is dropped after a read of the time.

    The hub answers the time counted from its report: the entry was read
    late. Another one read less than a minute after is dropped without
    reading the time again, while a fresh one is fired.
    """
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CLOCK_DOUBTED)
    fake_device.set("get_device_time", _time_answer(int(time.time())))
    late = fake_device.log(BUTTON, "singleClick")
    _age(fake_device, BUTTON, late, 2 * EVENT_STALE_SECONDS)
    reads = len(fake_device.requests("get_device_time"))

    await advance(hass, freezer, CYCLE)

    assert len(fake_device.requests("get_device_time")) == reads + 1

    later = fake_device.log(BUTTON, "doubleClick")
    _age(fake_device, BUTTON, later, 2 * EVENT_STALE_SECONDS)
    fresh = fake_device.log(BUTTON, "singleClick")
    await advance(hass, freezer, CYCLE)

    assert listener.events == [(fresh, "singleClick")]
    assert len(fake_device.requests("get_device_time")) == reads + 1


async def test_failed_time_read_keeps_the_time_noted(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that new entries too old by the time noted are dropped while it cannot be read again.

    Each such entry has the time read again; the second failure in a row is
    a warning, and the read that follows it an information.
    """
    caplog.set_level(logging.DEBUG, logger=hub_events.__name__)
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CLOCK_DOUBTED)
    fake_device.set("get_device_time", UNKNOWN_METHOD[TapoKasaDialect.SMART])
    for _ in range(2):
        late = fake_device.log(BUTTON, "singleClick")
        _age(fake_device, BUTTON, late, 2 * EVENT_STALE_SECONDS)
        await advance(hass, freezer, CYCLE)
    assert _levels(caplog, CLOCK_FAILED) == [logging.DEBUG, logging.WARNING]
    assert _levels(caplog, CLOCK_RECOVERED) == []

    fake_device.set("get_device_time", _time_answer(int(time.time())))
    late = fake_device.log(BUTTON, "singleClick")
    _age(fake_device, BUTTON, late, 2 * EVENT_STALE_SECONDS)
    await advance(hass, freezer, CYCLE)

    assert listener.events == []
    assert _levels(caplog, CLOCK_FAILED) == [logging.DEBUG, logging.WARNING]
    assert _levels(caplog, CLOCK_RECOVERED) == [logging.INFO]


async def test_time_read_given_up_fires_entries_of_any_age(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the time of the hub is unknown once the client gave up its read.

    Every new entry is fired then, whatever its age.
    """
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    fake_device.set("get_device_time", UNKNOWN_METHOD[TapoKasaDialect.SMART])
    await advance(hass, freezer, timedelta(hours=1))
    await give_up(
        hass, freezer, mock_config_entry.runtime_data.device, catalog.SMART_TIME
    )
    old = fake_device.log(BUTTON, "singleClick")
    _age(fake_device, BUTTON, old, 10 * EVENT_STALE_SECONDS)

    await advance(hass, freezer, CYCLE)

    assert listener.events == [(old, "singleClick")]


@pytest.mark.parametrize(
    ("duration", "delay"),
    [(0.0, 1.0), (0.25, 1.0), (0.5, 1.5), (1.25, 3.75), (2.0, EVENT_MAX_DELAY)],
)
async def test_pause_follows_the_cycle(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    duration: float,
    delay: float,
) -> None:
    """Test that the pause is three times the last cycle, within its bounds."""
    poller, _ = await _setup(hass, mock_config_entry, BUTTON)
    with _on_requests(fake_device, partial(freezer.tick, duration)):
        await advance(hass, freezer, CYCLE)
    assert poller.last_cycle == pytest.approx(duration)
    assert poller.delay == pytest.approx(delay)

    reads = len(_reads(fake_device, BUTTON))
    await _elapse(hass, freezer, delay - 0.25)
    assert len(_reads(fake_device, BUTTON)) == reads
    await _elapse(hass, freezer, 0.25)
    assert len(_reads(fake_device, BUTTON)) == reads + 1


async def test_failed_cycles_back_off(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that each failed cycle doubles the pause, and a good one sets it back.

    The second failure in a row is a warning, the recovery after it an
    information. What the log got meanwhile is fired once it is read.
    """
    caplog.set_level(logging.DEBUG, logger=hub_events.__name__)
    poller, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    pressed = fake_device.log(BUTTON, "singleClick")
    delays: list[float] = []
    with _on_requests(fake_device, _stall):
        for _ in range(6):
            await advance(hass, freezer, timedelta(seconds=poller.delay))
            delays.append(poller.delay)
    assert delays == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    assert _levels(caplog, CYCLE_FAILED) == [
        logging.DEBUG,
        logging.WARNING,
        *[logging.DEBUG] * 4,
    ]
    assert listener.events == []

    await advance(hass, freezer, timedelta(seconds=poller.delay))

    assert poller.delay == EVENT_MIN_DELAY
    assert listener.events == [(pressed, "singleClick")]
    assert _levels(caplog, CYCLE_RECOVERED) == [logging.INFO]


async def test_short_failure_logged_at_debug_level(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a single failed cycle, and the one that follows, warn about nothing."""
    caplog.set_level(logging.DEBUG, logger=hub_events.__name__)
    poller, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    with _on_requests(fake_device, _stall):
        await advance(hass, freezer, CYCLE)
    pressed = fake_device.log(BUTTON, "singleClick")
    await advance(hass, freezer, timedelta(seconds=poller.delay))

    assert listener.events == [(pressed, "singleClick")]
    assert _levels(caplog, CYCLE_FAILED) == [logging.DEBUG]
    assert _levels(caplog, CYCLE_RECOVERED) == []


async def test_pages_gathered_again_after_a_failure(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a cycle failing between two pages fires nothing, then all once."""
    poller, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    logged = [fake_device.log(BUTTON, "singleClick") for _ in range(12)]
    reads = 0

    def stall_second() -> None:
        """Leave the second read unanswered."""
        nonlocal reads
        if (reads := reads + 1) == 2:
            _stall()

    with _on_requests(fake_device, stall_second):
        await advance(hass, freezer, CYCLE)
        assert listener.events == []
        await advance(hass, freezer, timedelta(seconds=poller.delay))
        await advance(hass, freezer, CYCLE)

    assert listener.events == [(log_id, "singleClick") for log_id in logged]


async def test_refused_log_backs_off(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a device whose log is refused is read less and less often.

    The other devices keep their pace. The second refusal in a row is a
    warning, the recovery after it an information.
    """
    caplog.set_level(logging.DEBUG, logger=hub_events.__name__)
    poller, listener = await _setup(hass, mock_config_entry, BUTTON, DIAL)
    await advance(hass, freezer, CYCLE)
    read_at: list[int] = []
    with _refused(fake_device, BUTTON):
        for second in range(61):
            reads = len(_reads(fake_device, BUTTON))
            await advance(hass, freezer, CYCLE)
            if len(_reads(fake_device, BUTTON)) > reads:
                read_at.append(second)
        dial_reads = len(_reads(fake_device, DIAL))
    assert read_at == [0, 2, 6, 14, 30, 60]
    assert dial_reads == 62
    assert poller.delay == EVENT_MIN_DELAY
    assert _levels(caplog, LOG_FAILED) == [
        logging.DEBUG,
        logging.WARNING,
        *[logging.DEBUG] * 4,
    ]

    pressed = fake_device.log(BUTTON, "singleClick")
    for _ in range(30):
        await advance(hass, freezer, CYCLE)
    assert listener.events == [(pressed, "singleClick")]
    assert _levels(caplog, LOG_RECOVERED) == [logging.INFO]
    reads = len(_reads(fake_device, BUTTON))
    await advance(hass, freezer, CYCLE)
    assert len(_reads(fake_device, BUTTON)) == reads + 1


async def test_single_refusal_logged_at_debug_level(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a single refusal, and the read that follows, inform about nothing."""
    caplog.set_level(logging.DEBUG, logger=hub_events.__name__)
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    with _refused(fake_device, BUTTON):
        await advance(hass, freezer, CYCLE)
    pressed = fake_device.log(BUTTON, "singleClick")
    await advance(hass, freezer, timedelta(seconds=2))

    assert listener.events == [(pressed, "singleClick")]
    assert _levels(caplog, LOG_FAILED) == [logging.DEBUG]
    assert _levels(caplog, LOG_RECOVERED) == []


async def test_smaller_pages(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a hub refusing pages of ten entries is asked for five for an hour.

    The first refusal is a warning, the next ones are logged at debug level.
    A refusal of the smaller pages holds the device back like any other.
    """
    caplog.set_level(logging.DEBUG, logger=hub_events.__name__)
    child = fake_device.children[BUTTON]
    child.log_page_limit = 5
    poller, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    await advance(hass, freezer, CYCLE)
    assert _reads(fake_device, BUTTON) == [(0, EVENT_PAGE_SIZE), (0, 5)]
    assert poller.armed(BUTTON)
    pressed = fake_device.log(BUTTON, "singleClick")
    await advance(hass, freezer, CYCLE)
    assert listener.events == [(pressed, "singleClick")]

    await advance(hass, freezer, timedelta(hours=1))
    await advance(hass, freezer, CYCLE)
    assert _reads(fake_device, BUTTON)[-2:] == [(0, EVENT_PAGE_SIZE), (0, 5)]
    refusals = [
        record.levelno
        for record in caplog.records
        if "refuses pages of 10 trigger log entries" in record.getMessage()
    ]
    assert refusals == [logging.WARNING, logging.DEBUG]

    child.log_page_limit = 3
    await advance(hass, freezer, CYCLE)
    assert _levels(caplog, LOG_FAILED) == [logging.DEBUG]
    reads = len(_reads(fake_device, BUTTON))
    await advance(hass, freezer, CYCLE)
    assert len(_reads(fake_device, BUTTON)) == reads


async def test_unbatched_sensors_read_less_often(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a sensor is read every fifteen seconds while batches are refused.

    A button keeps being read at every cycle.
    """
    fake_device.drop = {"control_child"}
    poller, _ = await _setup(hass, mock_config_entry, BUTTON, MOTION)
    for _ in range(31):
        await advance(hass, freezer, CYCLE)

    assert poller.batching is False
    assert len(_reads(fake_device, BUTTON)) == 31
    assert len(_reads(fake_device, MOTION)) == 3


@pytest.mark.parametrize("fixture_name", [CAMERA_HUB])
async def test_empty_log_of_a_button_paired_with_a_camera_hub(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a button whose log stays empty is read every half minute.

    It is read at every cycle again once its log holds an entry.
    """
    caplog.set_level(logging.DEBUG, logger=hub_events.__name__)
    _, listener = await _setup(hass, mock_config_entry, CAMERA_BUTTON)
    for _ in range(40):
        await advance(hass, freezer, CYCLE)
    assert len(_reads(fake_device, CAMERA_BUTTON)) == 11
    assert len(_levels(caplog, "Trigger log of")) == 1

    fake_device.children[CAMERA_BUTTON].set(
        "get_trigger_logs",
        {"logs": [_entry(7, "singleClick")], "start_id": 7, "sum": 1},
    )
    for _ in range(30):
        await advance(hass, freezer, CYCLE)
    assert listener.events == [(7, "singleClick")]
    reads = len(_reads(fake_device, CAMERA_BUTTON))
    await advance(hass, freezer, CYCLE)
    assert len(_reads(fake_device, CAMERA_BUTTON)) == reads + 1
    assert len(_levels(caplog, "Trigger log of")) == 1


async def test_empty_log_on_a_smart_hub(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that an empty log of a device of a SMART hub keeps its pace."""
    caplog.set_level(logging.DEBUG, logger=hub_events.__name__)
    await _setup(hass, mock_config_entry, CLIMATE)
    for _ in range(15):
        await advance(hass, freezer, CYCLE)

    assert len(_reads(fake_device, CLIMATE)) == 15
    assert _levels(caplog, "Trigger log of") == []


async def test_devices_out_of_reach_not_read(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a device the hub lists out of reach is read once back."""
    poller, _ = await _setup(hass, mock_config_entry, CONTACT)
    for _ in range(3):
        await advance(hass, freezer, CYCLE)
    assert _reads(fake_device, CONTACT) == []
    assert poller.last_cycle is None
    assert poller.delay == EVENT_MIN_DELAY

    fake_device.online(CONTACT)
    for _ in range(5):
        await advance(hass, freezer, CYCLE)

    assert _reads(fake_device, CONTACT) != []
    assert poller.armed(CONTACT)


@pytest.mark.parametrize(
    ("presses", "pages_before"),
    [(1, 0), (EVENT_PAGE_SIZE + 1, 1)],
    ids=["newest_page", "page_further_back"],
)
async def test_device_out_of_reach_during_a_read(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    presses: int,
    pages_before: int,
) -> None:
    """Test that a page read once the hub lists its device out of reach is set aside.

    The hub lists the device out of reach while a page of its log is on the
    way, as a state poll of the hub that takes its turn first does: nothing
    is handed out, and every entry is, once and in order, when the hub lists
    the device within reach again.
    """
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    pressed = [fake_device.log(BUTTON, "singleClick") for _ in range(presses)]
    device = mock_config_entry.runtime_data.coordinators[BUTTON].device
    countdown = iter(range(pages_before, -1, -1))

    def leave() -> None:
        """List the device out of reach once the pages before were read."""
        if next(countdown, None) == 0:
            fake_device.offline(BUTTON)
            device.online = False

    with _on_requests(fake_device, leave):
        await advance(hass, freezer, CYCLE)
    assert listener.events == []

    fake_device.online(BUTTON)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    await advance(hass, freezer, CYCLE)

    assert listener.events == [(log_id, "singleClick") for log_id in pressed]


async def test_device_back_in_the_list_arms_anew(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a device a complete child list missed comes back with its log armed anew.

    The device may come back paired anew, its log started over: what the
    log got while the hub did not list it is history, however recent, and
    only what it gets once the hub lists it again is handed out. The hub
    lists it again before it is removed, so the device is kept all along.
    A device the hub stops listing without being registered changes
    nothing.
    """
    poller, listener = await _setup(hass, mock_config_entry, BUTTON)
    button = mock_config_entry.runtime_data.coordinators[BUTTON]
    await advance(hass, freezer, CYCLE)
    assert poller.armed(BUTTON)

    entries = _unlist(fake_device, BUTTON, DIAL)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert button.unlisted
    assert not poller.armed(BUTTON)
    reads = len(_reads(fake_device, BUTTON))
    pressed = [fake_device.log(BUTTON, "singleClick") for _ in range(2)]
    for _ in range(3):
        await advance(hass, freezer, CYCLE)
    assert len(_reads(fake_device, BUTTON)) == reads

    _list_again(fake_device, entries)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    await advance(hass, freezer, CYCLE)
    assert mock_config_entry.runtime_data.coordinators[BUTTON] is button
    assert not button.unlisted
    assert poller.armed(BUTTON)
    assert listener.events == []

    later = fake_device.log(BUTTON, "doubleClick")
    await advance(hass, freezer, CYCLE)

    assert later > max(pressed)
    assert listener.events == [(later, "doubleClick")]


async def test_device_missing_from_an_incomplete_list_keeps_its_log(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a child list that is not complete leaves the log of a device as it is.

    Such a list tells nothing of the devices it misses: the device stays
    within reach, and what its log gets meanwhile is handed out.
    """
    poller, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    fake_device.missing.add(CHILD_LIST[fake_device.dialect])
    entries = _unlist(fake_device, BUTTON)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    pressed = fake_device.log(BUTTON, "singleClick")
    await advance(hass, freezer, CYCLE)
    assert listener.events == [(pressed, "singleClick")]

    fake_device.missing.clear()
    _list_again(fake_device, entries)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert poller.armed(BUTTON)
    assert listener.events == [(pressed, "singleClick")]


@pytest.mark.usefixtures("no_retry_pause")
async def test_nothing_read_while_the_hub_is_out_of_reach(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the logs are not read while the hub itself does not answer.

    What the logs got meanwhile is fired once the hub answers again.
    """
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    hub = mock_config_entry.runtime_data.coordinators[fake_device.device_id]
    await advance(hass, freezer, CYCLE)
    with _on_requests(fake_device, _stall, logs=False):
        for _ in range(2):
            await advance(hass, freezer, timedelta(seconds=5))
        assert not hub.last_update_success
        reads = len(_reads(fake_device, BUTTON))
        for _ in range(10):
            await advance(hass, freezer, CYCLE)
        assert len(_reads(fake_device, BUTTON)) == reads
    pressed = fake_device.log(BUTTON, "singleClick")
    for _ in range(10):
        await advance(hass, freezer, CYCLE)

    assert listener.events == [(pressed, "singleClick")]


@pytest.mark.usefixtures("no_retry_pause")
async def test_session_renewed_before_a_cycle(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    wire: AesWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a cycle that renews the session of the hub fires each entry once."""
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    await advance(hass, freezer, CYCLE)
    pressed = fake_device.log(BUTTON, "singleClick")
    wire.expire()
    for _ in range(3):
        await advance(hass, freezer, CYCLE)

    assert listener.events == [(pressed, "singleClick")]


@pytest.mark.usefixtures("no_retry_pause")
async def test_session_renewed_between_two_pages(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    wire: AesWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a session renewed between two pages of a cycle fires each entry once.

    The hub forgets the session once it answered the newest page: the page
    further back is refused, then asked again alone after a single new
    login, and every entry is fired once, in order, within the cycle.
    """
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    logged = [
        fake_device.log(BUTTON, "singleClick") for _ in range(EVENT_PAGE_SIZE + 2)
    ]
    reads, logins = len(_reads(fake_device, BUTTON)), wire.logins
    first_page = iter((True,))

    def expire_after_first_page() -> None:
        """Make the hub forget the session once it answers the newest page."""
        if next(first_page, False):
            wire.expire()

    with _on_requests(fake_device, expire_after_first_page):
        await advance(hass, freezer, CYCLE)

    assert listener.events == [(log_id, "singleClick") for log_id in logged]
    assert len(listener.batches) == 1
    assert wire.logins == logins + 1
    assert _reads(fake_device, BUTTON)[reads:] == [
        (0, EVENT_PAGE_SIZE),
        (logged[2], EVENT_PAGE_SIZE),
    ]

    await advance(hass, freezer, CYCLE)
    assert listener.events == [(log_id, "singleClick") for log_id in logged]


@pytest.mark.parametrize(
    ("restarted", "fired"),
    [
        ([], []),
        ([_entry(1, "singleClick")], [(1, "singleClick")]),
    ],
)
async def test_log_started_again(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    restarted: list[JsonObject],
    fired: list[tuple[int, str]],
) -> None:
    """Test that a hub that started its counter again replays nothing.

    The log is first found cleared, then holds what the hub logged since.
    """
    poller, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    child = fake_device.children[BUTTON]
    child.trigger_logs = []
    await advance(hass, freezer, CYCLE)
    child.trigger_logs = [
        {**entry, "timestamp": int(time.time())} for entry in restarted
    ]
    await advance(hass, freezer, CYCLE)

    assert listener.events == fired
    assert poller.armed(BUTTON)


async def test_log_answered_empty_by_a_starting_hub(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a log answered empty once, then as before, replays nothing."""
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    child = fake_device.children[BUTTON]
    logs, child.trigger_logs = child.trigger_logs, []
    await advance(hass, freezer, CYCLE)
    child.trigger_logs = logs
    await advance(hass, freezer, CYCLE)
    assert listener.events == []

    pressed = fake_device.log(BUTTON, "singleClick")
    await advance(hass, freezer, CYCLE)
    assert listener.events == [(pressed, "singleClick")]


async def test_reload_replays_nothing(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the entries logged before a reload are not fired after it."""
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    await advance(hass, freezer, CYCLE)
    fake_device.log(BUTTON, "singleClick")

    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    poller = _poller(mock_config_entry)
    renewed = Listener()
    poller.register(BUTTON, renewed)
    await advance(hass, freezer, CYCLE)
    pressed = fake_device.log(BUTTON, "doubleClick")
    await advance(hass, freezer, CYCLE)

    assert listener.events == []
    assert renewed.events == [(pressed, "doubleClick")]


async def test_registration_renewed_during_a_cycle(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a page read for an ended registration reaches no tracker.

    The new registration arms on a read of its own, so that the entries
    logged before it are history.
    """
    poller, _ = await _setup(hass, mock_config_entry)
    listener, renewed = Listener(), Listener()
    end = poller.register(BUTTON, listener)
    await advance(hass, freezer, CYCLE)
    fake_device.log(BUTTON, "singleClick")
    renewals: list[Callable[[], None]] = []

    def renew() -> None:
        """End the registration and register anew, once."""
        if not renewals:
            end()
            renewals.append(poller.register(BUTTON, renewed))

    with _on_requests(fake_device, renew):
        await advance(hass, freezer, CYCLE)
    assert not poller.armed(BUTTON)

    await advance(hass, freezer, CYCLE)
    assert poller.armed(BUTTON)
    pressed = fake_device.log(BUTTON, "doubleClick")
    await advance(hass, freezer, CYCLE)

    assert listener.events == []
    assert renewed.events == [(pressed, "doubleClick")]


async def test_unload_during_a_cycle(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that an unload cancels the cycle running and waits for its end."""
    _, listener = await _setup(hass, mock_config_entry, BUTTON)
    started = asyncio.Event()
    cancelled: list[bool] = []

    async def stuck(*_args: Any) -> None:
        """Hang until cancelled, as a hub that never answers."""
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    with patch.object(TapoKasaDevice, "async_trigger_logs", stuck):
        freezer.tick(CYCLE)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert started.is_set()
        assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert cancelled == [True]
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
    fake_device.log(BUTTON, "singleClick")
    for _ in range(3):
        await advance(hass, freezer, CYCLE)
    assert _reads(fake_device, BUTTON) == []
    assert listener.events == []


@given(DECODED_VALUES, DECODED_VALUES)
def test_hub_time_of_any_answer(timestamp: Any, seconds: Any) -> None:
    """Test that any value in place of the time of a hub gives a time or None."""
    snapshot = TapoKasaSnapshot(
        info=HUB_INFO,
        values={
            catalog.SMART_TIME.key: {"timestamp": timestamp},
            catalog.CLOCK.key: {
                "system": {"clock_status": {"seconds_from_1970": seconds}}
            },
        },
    )

    reported = hub_time(snapshot)

    assert reported is None or (
        type(reported) is int and 0 < reported <= catalog.LATEST_TIMESTAMP
    )


@given(DECODED_VALUES)
def test_hub_time_read_as_its_clock_sensors_read_it(value: Any) -> None:
    """Test that the time of a hub is the instant its clock sensors read.

    Each place of the clock of a hub is the one a clock sensor reads, and
    both take any value the hub answers there alike.
    """
    sensors = {
        (description.query, description.path): description
        for description in (*SENSORS, *CLOCK_OFFSETS)
    }
    for query, path in catalog.HUB_CLOCKS:
        snapshot = TapoKasaSnapshot(
            info=HUB_INFO, values={query.key: catalog.nest(*path, value=value)}
        )
        instant = sensors[query, path].value(snapshot)

        assert hub_time(snapshot) == (None if instant is None else instant.timestamp())


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({}, None),
        ({catalog.SMART_TIME.key: {"timestamp": HUB_TIME}}, HUB_TIME),
        ({catalog.SMART_TIME.key: {"timestamp": str(HUB_TIME)}}, HUB_TIME),
        ({catalog.SMART_TIME.key: {"timestamp": 0}}, None),
        ({catalog.SMART_TIME.key: {"timestamp": -5}}, None),
        ({catalog.SMART_TIME.key: {"timestamp": True}}, None),
        ({catalog.SMART_TIME.key: {"timestamp": 1.5e9}}, None),
        (
            {catalog.SMART_TIME.key: {"timestamp": catalog.LATEST_TIMESTAMP}},
            catalog.LATEST_TIMESTAMP,
        ),
        ({catalog.SMART_TIME.key: {"timestamp": catalog.LATEST_TIMESTAMP + 1}}, None),
        ({catalog.SMART_TIME.key: {"timestamp": 10**400}}, None),
        (
            {
                catalog.SMART_TIME.key: {"timestamp": 10**400},
                catalog.CLOCK.key: {
                    "system": {"clock_status": {"seconds_from_1970": HUB_TIME}}
                },
            },
            HUB_TIME,
        ),
        (
            {
                catalog.SMART_TIME.key: {"timestamp": 0},
                catalog.CLOCK.key: {
                    "system": {"clock_status": {"seconds_from_1970": HUB_TIME}}
                },
            },
            HUB_TIME,
        ),
        (
            {
                catalog.SMART_TIME.key: {"timestamp": HUB_TIME},
                catalog.CLOCK.key: {
                    "system": {"clock_status": {"seconds_from_1970": 1}}
                },
            },
            HUB_TIME,
        ),
    ],
)
def test_hub_time(values: dict[str, JsonObject], expected: int | None) -> None:
    """Test the time of a hub read from its time read, else its clock status."""
    assert hub_time(TapoKasaSnapshot(info=HUB_INFO, values=values)) == expected
