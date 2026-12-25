"""Tests for the tracker of the trigger logs of the Tapo / Kasa client.

The pages handed to the tracker come from the trigger log of a simulated
device paired with a hub: the request is the one the poller sends, answered
by FakeDevice the way a hub answers it, the bound of a page further back
included or not, and parsed by the catalogue. Faults replace one answer of
the device: an error code, an answer the catalogue cannot use, or the empty
log a starting hub might give.

The tracker never reads a clock: the time of the hub is handed in, and the
local clock is moved away from it to show that it plays no part. The
properties drive the tracker through arbitrary pages and through random
histories of presses, outages, cleared logs and reloads, and check that
nothing fires twice, out of order, from the history the tracker armed on, or
too late.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
import logging
import time
from typing import Final

from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDialect,
    TapoKasaTriggerFeed,
    TapoKasaTriggerLog,
    TapoKasaTriggerPage,
    triggers,
)
from custom_components.tapo_kasa.client.catalog import trigger_logs, trigger_page
from custom_components.tapo_kasa.client.const import CODE_UNSPECIFIC
from custom_components.tapo_kasa.client.triggers import TapoKasaTriggerTracker
from custom_components.tapo_kasa.const import (
    EVENT_MAX_ENTRIES,
    EVENT_PAGE_SIZE,
    EVENT_STALE_SECONDS,
)
from freezegun.api import FrozenDateTimeFactory
from hypothesis import example, given, settings, strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)
import pytest

from .conftest import logged, logged_messages
from .fake_device import FakeDevice, FakeResponse

# Time of the simulated hub in Unix seconds when a test starts, made up.
NOW: Final = 1_766_000_000

# Answer of a hub without the identifier of its newest entry, which the
# catalogue cannot use.
GARBLED: Final = {"logs": [], "sum": 0}

# Empty log, as a hub answers it for a device without any entry.
EMPTY: Final = {"logs": [], "start_id": 0, "sum": 0}

# Button and dial paired with the hub of the hub fixture.
S200B: Final = "99AB37C7338780BBAC9AE2B39D1FE22D548CD2E6"
S200D: Final = "2565656D96605F5C8BED4449851F7E7922BAEE91"

# Entries of an arbitrary page: identifiers from a narrow range, so that
# pages share some, and times around the clock of the hub.
ENTRIES: Final = st.lists(
    st.builds(
        TapoKasaTriggerLog,
        log_id=st.integers(min_value=1, max_value=60),
        event=st.just("motion"),
        timestamp=st.integers(min_value=NOW - 300, max_value=NOW + 5),
    ),
    max_size=12,
).map(tuple)

# Time of the hub handed to the tracker, unknown or around NOW.
HUB_CLOCKS: Final = st.none() | st.integers(min_value=NOW - 10, max_value=NOW + 300)


class HubLog:
    """Trigger log of one device paired with a simulated hub, read on the wire.

    The device answers get_trigger_logs the way a hub does, from the entries
    a test records with the identifier step and the age it chooses against
    the clock of the hub the log keeps. ranks maps the identifier of each
    entry recorded since the counter last started to its rank of creation,
    which tells entries apart when a hub that starts its counter again gives
    an identifier twice. faults holds the answers that replace the read of a
    given number, counted from the first read of the log, and starts the
    identifier each read started from. A hub that ignores where a page
    starts answers the newest page to every read.
    """

    def __init__(
        self, device: FakeDevice | None = None, *, inclusive: bool = True
    ) -> None:
        """Start an empty log, or read the log of a device of a fixture."""
        self.device = device or FakeDevice(TapoKasaDialect.SMART, {}, trigger_logs=[])
        self.device.inclusive_logs = inclusive
        self.clock = NOW
        self.last_id = 0
        self.created = 0
        self.ranks: dict[int, int] = {}
        self.faults: dict[int, FakeResponse] = {}
        self.starts: list[int] = []
        self.ignores_start = False

    @property
    def entries(self) -> list[JsonObject]:
        """Return the entries the hub holds for the device, newest first."""
        assert self.device.trigger_logs is not None
        return self.device.trigger_logs

    def record(
        self,
        count: int = 1,
        *,
        step: int = 1,
        age: int = 0,
        event: str = "singleClick",
        params: JsonObject | None = None,
    ) -> list[int]:
        """Record entries numbered step apart, stamped age seconds ago, and return their identifiers."""
        recorded = []
        for _ in range(count):
            self.last_id += step
            self.created += 1
            self.ranks[self.last_id] = self.created
            self.entries.insert(
                0,
                {"id": self.last_id, "timestamp": self.clock - age, "event": event}
                | ({} if params is None else {"params": params}),
            )
            recorded.append(self.last_id)
        return recorded

    def clear(self, *, restart: int | None = None) -> None:
        """Forget every entry, as a new pairing of the device does.

        With restart, the counter of the hub starts again from that number,
        as after a reset of the hub.
        """
        self.entries.clear()
        if restart is not None:
            self.last_id = restart
            self.ranks.clear()

    def prune(self, count: int) -> None:
        """Forget the oldest entries, as a hub does when they age."""
        del self.entries[-count:]

    def read(self, start_id: int, page_size: int) -> TapoKasaTriggerPage | None:
        """Read a page as the poller does, None for an error or an answer that cannot be used."""
        if (fault := self.faults.pop(len(self.starts), None)) is not None:
            self.device.responses["get_trigger_logs"] = fault
        self.starts.append(start_id)
        request = trigger_logs(0 if self.ignores_start else start_id, page_size)
        answer = self.device.handle(
            {"method": request.method, "params": request.params}
        )
        self.device.responses.pop("get_trigger_logs", None)
        return None if answer["error_code"] else trigger_page(answer["result"])


def new_tracker() -> TapoKasaTriggerTracker:
    """Return an unarmed tracker bound as the integration binds it."""
    return TapoKasaTriggerTracker(
        max_entries=EVENT_MAX_ENTRIES, stale_after=EVENT_STALE_SECONDS
    )


def poll(
    tracker: TapoKasaTriggerTracker,
    log: HubLog,
    page_size: int = EVENT_PAGE_SIZE,
    *,
    clock_known: bool = True,
) -> list[TapoKasaTriggerLog] | None:
    """Read a log through a tracker the way the poller does, None after a failed read.

    The reads go back from where the tracker says until it fires, each one
    from an older entry than the last; a failed read is reported to the
    tracker and ends the cycle.
    """
    start = 0
    for _ in range(EVENT_MAX_ENTRIES + 1):
        if (page := log.read(start, page_size)) is None:
            tracker.fail()
            return None
        feed = tracker.feed(page, hub_clock=log.clock if clock_known else None)
        if feed.page_back_from is None:
            return list(feed.events)
        assert not feed.events
        assert feed.page_back_from > 0
        assert not start or feed.page_back_from < start
        start = feed.page_back_from
    raise AssertionError("The tracker kept asking for pages further back")


def ids(events: Sequence[TapoKasaTriggerLog]) -> list[int]:
    """Return the identifiers of entries, in their order."""
    return [log.log_id for log in events]


def fired(
    tracker: TapoKasaTriggerTracker,
    log: HubLog,
    page_size: int = EVENT_PAGE_SIZE,
    *,
    clock_known: bool = True,
) -> list[int]:
    """Read a log through a tracker and return the identifiers of what fires."""
    events = poll(tracker, log, page_size, clock_known=clock_known)
    assert events is not None
    return ids(events)


def armed(
    tracker: TapoKasaTriggerTracker, *, history: int = 5, inclusive: bool = True
) -> HubLog:
    """Return a log holding an hour old history, which the tracker armed on."""
    log = HubLog(inclusive=inclusive)
    log.record(history, step=7, age=3600)
    assert fired(tracker, log) == []
    assert tracker.armed
    return log


def page(
    *log_ids: int, newest: int | None = None, total: int | None = None
) -> TapoKasaTriggerPage:
    """Return a page of fresh entries with the identifiers given, in that order."""
    return TapoKasaTriggerPage(
        logs=tuple(
            TapoKasaTriggerLog(log_id=log_id, event="motion", timestamp=NOW)
            for log_id in log_ids
        ),
        newest=max(log_ids, default=0) if newest is None else newest,
        total=len(log_ids) if total is None else total,
    )


@pytest.fixture
def tracker() -> TapoKasaTriggerTracker:
    """Return an unarmed tracker bound as the integration binds it."""
    return new_tracker()


def test_armed_by_a_good_page_only(tracker: TapoKasaTriggerTracker) -> None:
    """Test that a failed read leaves a tracker unarmed and the first good page arms it."""
    log = HubLog()
    log.record(3)
    log.faults[0] = CODE_UNSPECIFIC

    assert not tracker.armed
    assert poll(tracker, log) is None
    assert not tracker.armed
    assert fired(tracker, log) == []
    assert tracker.armed


@pytest.mark.parametrize("history", [0, 1, 12])
def test_arming_fires_nothing(tracker: TapoKasaTriggerTracker, history: int) -> None:
    """Test that what the log holds when the tracker arms never fires.

    The entries are fresh, so only the arming keeps them from firing, and no
    page further back is asked for.
    """
    log = HubLog()
    log.record(history)

    assert fired(tracker, log) == []
    assert fired(tracker, log) == []
    assert log.starts == [0, 0]


def test_new_entries_fire_oldest_first(tracker: TapoKasaTriggerTracker) -> None:
    """Test that the entries above the mark fire once, oldest first."""
    log = armed(tracker)
    new = log.record(2, step=3)

    assert fired(tracker, log) == new
    assert fired(tracker, log) == []
    assert log.starts == [0, 0, 0]


@pytest.mark.parametrize("inclusive", [True, False])
def test_pages_back_when_every_entry_is_new(
    tracker: TapoKasaTriggerTracker, inclusive: bool
) -> None:
    """Test that a page of new entries only is followed by the page further back.

    Seven entries arrive while a page holds five: the second page starts at
    the oldest entry of the first, which the hub repeats or not, and every
    entry fires once, in order.
    """
    log = armed(tracker, inclusive=inclusive)
    new = log.record(7, step=3)

    assert fired(tracker, log, 5) == new
    assert log.starts[1:] == [0, new[2]]
    assert fired(tracker, log, 5) == []


def test_pages_back_until_the_log_ends(tracker: TapoKasaTriggerTracker) -> None:
    """Test that the walk back stops once the entries read are all the log holds."""
    log = HubLog()
    assert fired(tracker, log) == []
    new = log.record(12, step=2)

    assert fired(tracker, log, 5) == new
    assert log.starts == [0, 0, new[7], new[3]]


def test_hub_ignoring_where_a_page_starts(tracker: TapoKasaTriggerTracker) -> None:
    """Test that a hub answering the newest page to a page back fires nothing twice.

    The walk back ends on a page without older entries; the entries it
    could not reach are passed over, never fired late.
    """
    log = armed(tracker)
    new = log.record(7, step=3)
    log.ignores_start = True

    assert fired(tracker, log, 5) == new[2:]
    assert fired(tracker, log, 5) == []
    newer = log.record()
    assert fired(tracker, log, 5) == newer


def test_newest_page_instead_of_the_page_back(tracker: TapoKasaTriggerTracker) -> None:
    """Test that the newest page handed in during a walk back ends it without repeats."""
    log = armed(tracker)
    new = log.record(7, step=3)

    assert tracker.feed(log.read(0, 5), hub_clock=NOW) == TapoKasaTriggerFeed(
        page_back_from=new[2]
    )
    newer = log.record()
    assert ids(tracker.feed(log.read(0, 5), hub_clock=NOW).events) == new[2:]
    assert fired(tracker, log, 5) == newer


@pytest.mark.parametrize("fault", [CODE_UNSPECIFIC, GARBLED])
@pytest.mark.parametrize("read", [0, 1, 2])
def test_failed_read_changes_nothing(
    tracker: TapoKasaTriggerTracker, fault: FakeResponse, read: int
) -> None:
    """Test that a failed read fires nothing, and the next cycle fires every new entry once.

    The fault hits the newest page or a page further back: the pages read
    before it are abandoned and read again, as after a session renewed
    between two reads.
    """
    log = armed(tracker)
    new = log.record(12, step=2)
    log.faults[len(log.starts) + read] = fault

    assert poll(tracker, log, 5) is None
    assert tracker.armed
    assert fired(tracker, log, 5) == new
    assert fired(tracker, log, 5) == []


def test_offline_device_fires_late_entries_only_when_fresh(
    tracker: TapoKasaTriggerTracker,
) -> None:
    """Test that reads failing during an outage fire nothing, and only fresh entries fire after."""
    log = armed(tracker)
    log.record(2, step=3)
    log.clock += EVENT_STALE_SECONDS
    log.faults |= dict.fromkeys(
        range(len(log.starts), len(log.starts) + 3), CODE_UNSPECIFIC
    )

    assert [poll(tracker, log) for _ in range(3)] == [None, None, None]
    log.clock += 1
    fresh = log.record()
    assert fired(tracker, log) == fresh


@pytest.mark.parametrize(
    ("count", "page_size", "inclusive", "reads"),
    [
        (EVENT_MAX_ENTRIES, 10, False, 5),
        (EVENT_MAX_ENTRIES + 10, 10, True, 6),
        (EVENT_MAX_ENTRIES + 5, EVENT_MAX_ENTRIES + 10, True, 1),
    ],
)
def test_bound_of_entries_fired_at_once(
    tracker: TapoKasaTriggerTracker,
    caplog: pytest.LogCaptureFixture,
    count: int,
    page_size: int,
    inclusive: bool,
    reads: int,
) -> None:
    """Test that at most the bound of new entries fires at once, the newest, with one warning.

    The walk back stops at the bound when older entries may still be new,
    and a page that holds more new entries than the bound keeps its newest.
    """
    log = armed(tracker, inclusive=inclusive)
    new = log.record(count)

    with caplog.at_level(logging.WARNING, triggers.__name__):
        assert fired(tracker, log, page_size) == new[-EVENT_MAX_ENTRIES:]
    assert len(log.starts) == 1 + reads
    assert logged_messages(caplog) == [
        f"A trigger log holds {EVENT_MAX_ENTRIES} new entries or more since it "
        "was last read, older ones are not fired"
    ]
    assert fired(tracker, log) == []


def test_bound_reached_with_the_mark(
    tracker: TapoKasaTriggerTracker, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that the bound of new entries read up to the mark fires them without warning.

    A hub repeats the entry each page starts from, so the walk back takes a
    sixth page, which reaches the history.
    """
    log = armed(tracker)
    new = log.record(EVENT_MAX_ENTRIES)

    with caplog.at_level(logging.WARNING):
        assert fired(tracker, log) == new
    assert len(log.starts) == 1 + 6
    assert not logged(caplog)


def test_bound_reached_by_the_whole_log(
    tracker: TapoKasaTriggerTracker, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a log holding exactly the bound of new entries fires them without warning."""
    log = HubLog()
    assert fired(tracker, log) == []
    new = log.record(EVENT_MAX_ENTRIES)

    with caplog.at_level(logging.WARNING):
        assert fired(tracker, log) == new
    assert not logged(caplog)


def test_stale_entries_are_passed_over(
    tracker: TapoKasaTriggerTracker, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that entries older than the bound by the clock of the hub never fire.

    An entry exactly at the bound still fires; the others are passed over
    with one debug line, and do not fire later either.
    """
    log = armed(tracker)
    log.record(age=EVENT_STALE_SECONDS + 100)
    log.record(age=EVENT_STALE_SECONDS + 1)
    fresh = [*log.record(age=EVENT_STALE_SECONDS), *log.record()]

    with caplog.at_level(logging.DEBUG, triggers.__name__):
        assert fired(tracker, log) == fresh
    assert logged_messages(caplog) == [
        f"2 entries of a trigger log older than {EVENT_STALE_SECONDS} seconds by "
        "the clock of the hub not fired"
    ]
    assert fired(tracker, log) == []


def test_walk_back_stops_at_stale_entries(
    tracker: TapoKasaTriggerTracker, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that after an outage the walk back stops at the first stale entry, without warning.

    The entries further back are older still, so they are not read at all.
    """
    log = armed(tracker)
    log.record(3 * EVENT_PAGE_SIZE, age=10 * EVENT_STALE_SECONDS)
    fresh = log.record(3)

    with caplog.at_level(logging.WARNING):
        assert fired(tracker, log) == fresh
    assert log.starts == [0, 0]
    assert not logged(caplog)
    assert fired(tracker, log) == []


@pytest.mark.parametrize("offset", [-3600, 3600])
def test_age_follows_the_clock_of_the_hub(
    tracker: TapoKasaTriggerTracker, freezer: FrozenDateTimeFactory, offset: int
) -> None:
    """Test that the age of an entry is told by the clock of the hub, never the local one.

    The local clock is an hour behind or ahead of the hub: an entry the hub
    stamped a few seconds ago fires, one it stamped minutes ago does not.
    """
    freezer.move_to(datetime.fromtimestamp(NOW + offset, UTC))
    log = armed(tracker)
    log.record(age=2 * EVENT_STALE_SECONDS)
    fresh = log.record(age=5)

    assert int(time.time()) == NOW + offset
    assert fired(tracker, log) == fresh


def test_unknown_hub_clock_fires_every_new_entry(
    tracker: TapoKasaTriggerTracker,
) -> None:
    """Test that without the time of the hub every new entry fires, whatever its age."""
    log = armed(tracker)
    new = log.record(3 * EVENT_PAGE_SIZE, age=10 * EVENT_STALE_SECONDS)

    assert fired(tracker, log, clock_known=False) == new
    assert len(log.starts) == 1 + 4


def test_stale_entries_told_before_the_page_is_handed_in(
    tracker: TapoKasaTriggerTracker,
) -> None:
    """Test that a page is told to hold a new entry too old to be fired, without any change.

    Neither the history the tracker arms on, old as it is, nor a fresh new
    entry counts, nor anything while the time of the hub is unknown.
    """
    log = HubLog()
    log.record(age=EVENT_STALE_SECONDS + 1)
    assert (history := log.read(0, EVENT_PAGE_SIZE)) is not None
    assert not tracker.holds_stale(history, hub_clock=log.clock)
    assert fired(tracker, log) == []
    fresh = log.record()
    assert (fresh_page := log.read(0, EVENT_PAGE_SIZE)) is not None
    assert not tracker.holds_stale(fresh_page, hub_clock=log.clock)
    log.record(age=EVENT_STALE_SECONDS + 1)
    assert (stale_page := log.read(0, EVENT_PAGE_SIZE)) is not None

    assert tracker.holds_stale(stale_page, hub_clock=log.clock)
    assert not tracker.holds_stale(stale_page, hub_clock=None)
    assert fired(tracker, log) == fresh


@pytest.mark.parametrize("found", [2, 6, 9])
def test_reset_of_the_hub_arms_again(
    tracker: TapoKasaTriggerTracker, caplog: pytest.LogCaptureFixture, found: int
) -> None:
    """Test that a log cleared by a reset of the hub arms the tracker again without firing.

    The counter of the hub starts again: the entries found after the reset
    are history, the next ones fire, and so do the ones after them. The log
    holds six entries before the reset, and fewer, as many or more after it:
    only the identifiers going back below the mark tell the reset.
    """
    log = armed(tracker)
    before = log.record()
    assert fired(tracker, log) == before
    log.clear(restart=0)
    log.record(found)

    with caplog.at_level(logging.DEBUG, triggers.__name__):
        assert fired(tracker, log) == []
    assert logged_messages(caplog) == [
        "Trigger log found cleared, its entries are tracked anew"
    ]
    after = log.record()
    assert fired(tracker, log) == after
    later = log.record(2)
    assert fired(tracker, log) == later


@pytest.mark.parametrize("answers", [1, 2])
def test_empty_answer_fires_nothing_again(
    tracker: TapoKasaTriggerTracker, caplog: pytest.LogCaptureFixture, answers: int
) -> None:
    """Test that a log a starting hub answers empty does not fire its entries again.

    The empty answers look like a cleared log; once the log is read as it
    was, only the entries added since fire.
    """
    log = armed(tracker)
    known = log.record(2)
    assert fired(tracker, log) == known
    for _ in range(answers):
        log.faults[len(log.starts)] = EMPTY
        assert fired(tracker, log) == []
    new = log.record()
    caplog.clear()

    with caplog.at_level(logging.DEBUG, triggers.__name__):
        assert fired(tracker, log) == new
    assert logged_messages(caplog) == [
        "Trigger log read again as it was before it looked cleared, its known "
        "entries are not fired again"
    ]
    assert fired(tracker, log) == []


def test_empty_answers_keep_the_highest_former_mark(
    tracker: TapoKasaTriggerTracker,
) -> None:
    """Test that empty answers naming lower and lower newest entries replay nothing.

    Each of them looks like a cleared log; once the log is read as it was,
    only the entry added since fires, whatever the empty answers named.
    """
    assert tracker.feed(page(9, 8), hub_clock=NOW) == TapoKasaTriggerFeed()

    for newest in (5, 3):
        assert (
            tracker.feed(page(newest=newest, total=0), hub_clock=NOW)
            == TapoKasaTriggerFeed()
        )
    assert ids(tracker.feed(page(10, 9, 8), hub_clock=NOW).events) == [10]


@pytest.mark.parametrize(
    ("answers", "cleared"),
    [((50, 40), 2), ((50, 40, 30), 3), ((50, 50), 1)],
    ids=["lower", "lower_again", "repeated"],
)
def test_older_logs_answered_in_a_row_fire_nothing_again(
    tracker: TapoKasaTriggerTracker,
    caplog: pytest.LogCaptureFixture,
    answers: tuple[int, ...],
    cleared: int,
) -> None:
    """Test that pages of an older log answered in a row by a starting hub replay nothing.

    Each answer holds the two entries an older log ends with, its newest
    one below the mark, as low as the one before or lower: none of them
    holds an entry above the mark, so once the log is read as it was, only
    the entries added since fire, not those fired before the answers.
    """
    assert tracker.feed(page(100, 99), hub_clock=NOW) == TapoKasaTriggerFeed()

    with caplog.at_level(logging.DEBUG, triggers.__name__):
        for newest in answers:
            assert (
                tracker.feed(page(newest, newest - 1), hub_clock=NOW)
                == TapoKasaTriggerFeed()
            )
        feed = tracker.feed(page(*range(105, 95, -1)), hub_clock=NOW)
    assert ids(feed.events) == [101, 102, 103, 104, 105]
    assert logged_messages(caplog) == [
        "Trigger log found cleared, its entries are tracked anew"
    ] * cleared + [
        "Trigger log read again as it was before it looked cleared, its known "
        "entries are not fired again"
    ]


def test_new_pairing_fires_the_entries_added_after(
    tracker: TapoKasaTriggerTracker,
) -> None:
    """Test that a log cleared by a new pairing fires what the device logs next.

    The counter of the hub goes on, so the new entries are numbered above
    the former mark.
    """
    log = armed(tracker)
    log.clear()

    assert fired(tracker, log) == []
    new = log.record(2)
    assert fired(tracker, log) == new
    assert fired(tracker, log) == []


def test_aged_out_entries_change_nothing(
    tracker: TapoKasaTriggerTracker, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a log losing its oldest entries is not taken for a cleared one."""
    log = armed(tracker, history=10)
    log.prune(6)

    with caplog.at_level(logging.DEBUG, triggers.__name__):
        assert fired(tracker, log) == []
    assert not logged(caplog)
    new = log.record(2)
    log.prune(4)
    assert fired(tracker, log) == new


def test_reset_arms_again(tracker: TapoKasaTriggerTracker) -> None:
    """Test that a reset tracker takes the log as history again, during a walk back too."""
    log = armed(tracker)
    log.record(2)
    tracker.reset()

    assert not tracker.armed
    assert fired(tracker, log) == []
    log.record(EVENT_PAGE_SIZE + 1)
    assert tracker.feed(log.read(0, EVENT_PAGE_SIZE), hub_clock=NOW).page_back_from
    tracker.reset()
    assert fired(tracker, log) == []
    new = log.record()
    assert fired(tracker, log) == new


def test_entries_fire_as_written(tracker: TapoKasaTriggerTracker) -> None:
    """Test that entries fire as the device wrote them, and nothing is made up.

    Two single clicks a second apart stay two single clicks, and an event
    name the integration does not know is handed on like any other.
    """
    log = armed(tracker)
    log.record(age=2)
    log.record(age=1)
    log.record(event="rotation", params={"rotate_deg": -60})
    log.record(event="futureEvent", params={"level": 3})

    events = poll(tracker, log)

    assert events is not None
    assert [(event.event, dict(event.params)) for event in events] == [
        ("singleClick", {}),
        ("singleClick", {}),
        ("rotation", {"rotate_deg": -60}),
        ("futureEvent", {"level": 3}),
    ]


def test_presses_on_the_hub_fixture(freezer: FrozenDateTimeFactory) -> None:
    """Test the button and the dial of the hub fixture, logged by their hub.

    The hub numbers the entries of all its devices with one counter, so the
    turn of the dial between two presses leaves a gap in the log of the
    button; each device fires its own entries, with their details, and the
    history of the fixture, one entry of which is listed out of order, fires
    nothing.
    """
    hub = FakeDevice.load("hub_h100")
    button = HubLog(hub.children[S200B])
    dial = HubLog(hub.children[S200D])
    button.clock = dial.clock = int(time.time())
    trackers = {S200B: new_tracker(), S200D: new_tracker()}
    assert fired(trackers[S200B], button) == []
    assert fired(trackers[S200D], dial) == []

    first = hub.log(S200B, "doubleClick")
    turn = hub.log(S200D, "rotation", {"rotate_deg": 30})
    second = hub.log(S200B, "singleClick")

    assert first < turn < second
    assert fired(trackers[S200B], button) == [first, second]
    events = poll(trackers[S200D], dial)
    assert events == [
        TapoKasaTriggerLog(
            log_id=turn,
            event="rotation",
            timestamp=dial.clock,
            params={"rotate_deg": 30},
        )
    ]


def test_page_with_repeated_and_unordered_entries(
    tracker: TapoKasaTriggerTracker,
) -> None:
    """Test that an entry listed twice fires once, and entries fire by identifier whatever their order."""
    assert tracker.feed(page(5), hub_clock=NOW) == TapoKasaTriggerFeed()

    assert ids(tracker.feed(page(7, 9, 7, 8, 5), hub_clock=NOW).events) == [7, 8, 9]


def test_mark_moves_over_entries_read_only(tracker: TapoKasaTriggerTracker) -> None:
    """Test the newest identifier a page names beside its entries.

    It counts when the tracker arms, so that nothing it names fires later;
    afterwards the mark only moves over the entries actually read.
    """
    tracker.feed(page(3, newest=9), hub_clock=NOW)

    assert ids(tracker.feed(page(10, 9, 8, 3), hub_clock=NOW).events) == [10]
    assert (
        tracker.feed(page(newest=14, total=4), hub_clock=NOW) == TapoKasaTriggerFeed()
    )
    assert ids(tracker.feed(page(12, 10, total=5), hub_clock=NOW).events) == [12]


def test_log_counting_no_entry_never_pages_back(
    tracker: TapoKasaTriggerTracker,
) -> None:
    """Test that a page whose count says the log holds nothing never leads further back.

    A camera hub can count no entry in the log of a button whatever it
    holds: the new entries of the page fire, and nothing more is read.
    """
    assert tracker.feed(page(total=0), hub_clock=NOW) == TapoKasaTriggerFeed()

    assert tracker.feed(page(4, 3, total=0), hub_clock=NOW) == TapoKasaTriggerFeed(
        events=page(3, 4).logs
    )


@given(
    actions=st.lists(
        st.tuples(st.just("feed"), ENTRIES, st.integers(0, 60), st.integers(0, 80))
        | st.tuples(st.just("fail"))
        | st.tuples(st.just("reset")),
        max_size=40,
    ),
    clocks=st.lists(HUB_CLOCKS, min_size=1, max_size=5),
    max_entries=st.integers(min_value=0, max_value=8),
    stale_after=st.integers(min_value=0, max_value=200),
)
@example(
    actions=[
        ("feed", (), 0, 0),
        ("feed", (TapoKasaTriggerLog(log_id=4, event="motion", timestamp=NOW),), 0, 80),
    ],
    clocks=[None],
    max_entries=0,
    stale_after=0,
)
def test_any_pages(
    actions: list[tuple[object, ...]],
    clocks: list[float | None],
    max_entries: int,
    stale_after: int,
) -> None:
    """Test the laws a tracker keeps whatever the pages handed to it.

    Nothing fires on the page that arms it; what fires is in increasing
    order, at most the bound, never stale, and never with a page back; the
    pages asked for further back start lower and lower, and a walk back
    asks for fewer pages than the bound.
    """
    tracker = TapoKasaTriggerTracker(max_entries=max_entries, stale_after=stale_after)
    walk: list[int] = []
    for number, action in enumerate(actions):
        match action:
            case ("feed", logs, newest, total):
                was_armed = tracker.armed
                hub_clock = clocks[number % len(clocks)]
                feed = tracker.feed(
                    TapoKasaTriggerPage(logs=logs, newest=newest, total=total),
                    hub_clock=hub_clock,
                )
                assert tracker.armed
                assert was_armed or feed == TapoKasaTriggerFeed()
                assert ids(feed.events) == sorted(set(ids(feed.events)))
                assert len(feed.events) <= max_entries
                assert hub_clock is None or all(
                    hub_clock - event.timestamp <= stale_after for event in feed.events
                )
                if feed.page_back_from is None:
                    walk = []
                    continue
                assert not feed.events
                assert all(feed.page_back_from < start for start in walk)
                walk.append(feed.page_back_from)
                assert len(walk) < max_entries
            case ("fail",):
                tracker.fail()
                walk = []
            case _:
                tracker.reset()
                assert not tracker.armed
                walk = []


@given(
    pages=st.lists(
        st.tuples(ENTRIES, st.integers(0, 60), st.integers(0, 80), HUB_CLOCKS),
        max_size=30,
    ),
    max_entries=st.integers(min_value=0, max_value=8),
)
def test_fired_identifiers_grow_while_the_newest_never_drops(
    pages: list[tuple[tuple[TapoKasaTriggerLog, ...], int, int, float | None]],
    max_entries: int,
) -> None:
    """Test that no identifier fires twice or out of order while the newest never drops.

    The pages are arbitrary, the number of entries they count included, but
    the newest identifier each one names is never below one named before,
    so the log is never taken for a cleared one.
    """
    tracker = TapoKasaTriggerTracker(max_entries=max_entries, stale_after=60)
    top = 0
    fired_ids: list[int] = []
    for logs, newest, total, hub_clock in pages:
        top = max(top, newest, *ids(logs))
        feed = tracker.feed(
            TapoKasaTriggerPage(logs=logs, newest=top, total=total),
            hub_clock=hub_clock,
        )
        fired_ids += ids(feed.events)

    assert fired_ids == sorted(set(fired_ids))


@given(
    inclusive=st.booleans(),
    page_size=st.integers(min_value=2, max_value=12),
    history=st.integers(min_value=0, max_value=12),
    bursts=st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=EVENT_MAX_ENTRIES),
            st.integers(min_value=1, max_value=30),
            st.none() | st.integers(min_value=0, max_value=6),
        ),
        max_size=5,
    ),
)
@example(
    inclusive=False,
    page_size=1,
    history=0,
    bursts=[(EVENT_MAX_ENTRIES, 1, EVENT_MAX_ENTRIES - 1)],
)
@example(inclusive=True, page_size=7, history=12, bursts=[(EVENT_MAX_ENTRIES, 9, 3)])
def test_every_entry_fires_once_in_order(
    inclusive: bool,
    page_size: int,
    history: int,
    bursts: list[tuple[int, int, int | None]],
) -> None:
    """Test that every entry logged after the tracker armed fires exactly once, in order.

    Between two cycles the device logs up to the bound of fresh entries,
    numbered with gaps, and one read of a cycle may fail, after which the
    cycle is read again: nothing is lost and nothing repeats. Pages of a
    single entry go back on a hub that does not repeat the entry a page
    starts from.
    """
    tracker = new_tracker()
    log = HubLog(inclusive=inclusive)
    log.record(history, step=7)
    assert fired(tracker, log, page_size) == []
    expected: list[int] = []
    got: list[int] = []
    for count, step, fault in bursts:
        expected += log.record(count, step=step)
        if fault is not None:
            log.faults[len(log.starts) + fault] = CODE_UNSPECIFIC
            got += ids(poll(tracker, log, page_size) or [])
            log.faults.clear()
        got += fired(tracker, log, page_size)

    assert got == expected


class TriggerLogMachine(RuleBasedStateMachine):
    """Random histories of a trigger log read through a tracker.

    The device logs entries, its hub discards the oldest, starts its counter
    again or forgets the entries of a device paired anew, reads fail, a
    starting hub answers an empty log, the page size changes, time passes
    and the integration reloads. Whatever happens, nothing fires twice, out
    of order, from the history the tracker armed on, or too late.

    fired holds the ranks of creation of the entries fired, and history the
    ranks of the entries the log held whenever the tracker armed, none of
    which may fire afterwards.
    """

    def __init__(self) -> None:
        """Start with an empty log, read with the page size of the integration."""
        super().__init__()
        self.log = HubLog()
        self.tracker = new_tracker()
        self.page_size = EVENT_PAGE_SIZE
        self.fired: list[int] = []
        self.history: set[int] = set()

    @initialize(
        inclusive=st.booleans(),
        ignores_start=st.booleans(),
        history=st.integers(min_value=0, max_value=12),
    )
    def start(self, inclusive: bool, ignores_start: bool, history: int) -> None:
        """Choose how the hub answers pages further back, and log a history."""
        self.log.device.inclusive_logs = inclusive
        self.log.ignores_start = ignores_start
        self.log.record(history, step=7, age=3600)

    @rule(
        count=st.integers(min_value=1, max_value=20),
        step=st.integers(min_value=1, max_value=20),
    )
    def press(self, count: int, step: int) -> None:
        """Log entries now."""
        self.log.record(count, step=step)

    @rule(count=st.integers(min_value=1, max_value=10))
    def age_out(self, count: int) -> None:
        """Discard the oldest entries, as the hub does when they age."""
        self.log.prune(count)

    @rule(restart=st.integers(min_value=0, max_value=5))
    def reset_hub(self, restart: int) -> None:
        """Clear the log and start the counter of the hub again."""
        self.log.clear(restart=restart)

    @rule()
    def pair_again(self) -> None:
        """Clear the log as a new pairing of the device does."""
        self.log.clear()

    @rule(seconds=st.integers(min_value=1, max_value=2 * EVENT_STALE_SECONDS))
    def wait(self, seconds: int) -> None:
        """Let time pass on the hub."""
        self.log.clock += seconds

    @rule(size=st.integers(min_value=1, max_value=12))
    def resize(self, size: int) -> None:
        """Read pages of another size, as after a page size the hub refused."""
        self.page_size = size

    @rule()
    def reload(self) -> None:
        """Start the tracker afresh, as a reload of the integration does."""
        self.tracker.reset()

    @rule()
    def read(self) -> None:
        """Read the log through the tracker."""
        self._read()

    @rule(
        fault=st.sampled_from([CODE_UNSPECIFIC, GARBLED]),
        number=st.integers(min_value=0, max_value=3),
    )
    def read_failing(self, fault: FakeResponse, number: int) -> None:
        """Read the log through the tracker, a read of the cycle failing if it comes."""
        self.log.faults[len(self.log.starts) + number] = fault
        self._read()
        self.log.faults.clear()

    @precondition(lambda machine: machine.tracker.armed)
    @rule()
    def read_empty(self) -> None:
        """Read the log through the tracker, the newest page answered empty.

        Only an armed tracker gets the empty answer by mistake: an empty
        answer to the read that arms a tracker cannot be told from the log
        of a device that never logged anything.
        """
        self.log.faults[len(self.log.starts)] = EMPTY
        self._read()

    def _read(self) -> None:
        """Read the log through the tracker, check what fires and record it."""
        was_armed = self.tracker.armed
        present = {self.log.ranks[entry["id"]] for entry in self.log.entries}
        if (events := poll(self.tracker, self.log, self.page_size)) is None:
            assert self.tracker.armed is was_armed
            return
        assert self.tracker.armed
        if not was_armed:
            assert events == []
            self.history |= present
        assert all(
            self.log.clock - event.timestamp <= EVENT_STALE_SECONDS for event in events
        )
        ranks = [self.log.ranks[event.log_id] for event in events]
        assert self.history.isdisjoint(ranks)
        self.fired += ranks

    @invariant()
    def fired_once_in_order(self) -> None:
        """Check that nothing fired twice or out of order."""
        assert self.fired == sorted(set(self.fired))


@pytest.mark.hypothesis
def test_random_histories() -> None:
    """Test the tracker on random histories of a trigger log."""
    run_state_machine_as_test(
        TriggerLogMachine, settings=settings(stateful_step_count=30)
    )
