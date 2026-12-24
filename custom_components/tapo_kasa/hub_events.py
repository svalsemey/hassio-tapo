"""Trigger logs of the devices paired with a hub.

The buttons and sensors a hub pairs over its sub-GHz radio push nothing:
what they report, a press, a turn of a dial, a detection or an alert, only
lands in the trigger log the hub keeps for each of them. The poller of this
module reads those logs for the event entities and hands each entity the
entries that are new since the last read, oldest first. What is new is
decided by the tracker of the client, one per device, which arms on its
first good read: the history a log holds when the entry is set up or
reloaded, when a device is registered, when the hub lists again a device
its child list missed, or when the hub starts its counter again is never
fired, and a failed read, such as one that renews the session of the hub,
changes nothing, so that nothing is ever fired twice.

The entry setup creates the poller for a hub, starts it once the platforms
are set up and stops it when the entry unloads. An event entity registers
the device it listens to when it is added and unregisters it when it is
removed, so that only the devices with an enabled event entity are read; a
device registered anew starts from a new tracker. Nothing is read while no
device is registered.

The logs are read in cycles, each one planned by a timer and run as a
background task of the entry, so that waiting for the next cycle holds no
task. A cycle reads the log of every registered device that is due and that
the hub lists within reach, while the hub itself answers, in one query the
hub serves after the writes waiting for its connection: the pages of
several devices share one batch while the hub accepts such batches. A
device whose page holds nothing but new entries has the page further back
read in the same cycle, until its tracker has what it needs. The next cycle
comes after three times the time the last one took, within one and five
seconds, so that the reads leave most of the time of the hub to the rest. A
cycle that fails as a whole doubles the pause, up to half a minute, and the
next one that reads a log sets it back. A hub that refuses pages of ten
entries is asked for five during an hour.

A page that comes back once the hub lists its device out of reach is set
aside, since the entities of the device cannot show an event: the entries
are read again when the device is back within reach. A device that a
complete child list of the hub misses may come back paired anew, its log
started over, so its tracker is reset as soon as such a list misses it:
what its log holds once the hub lists it again is history.

Each device also keeps a pace of its own. A device whose read is refused
waits twice as long at each refusal in a row, up to half a minute. A device
without a button, whose state the hub lists at each of its own refreshes, is
read every fifteen seconds while the hub takes one request per device. A
button paired with a camera hub whose log stays empty, as some firmware
keeps it whatever the presses, is read every half minute until its log holds
an entry.

Entries are aged by the clock of the hub, which stamps them, never by the
one of Home Assistant: the clock is the time the hub last reported, by its
time read or its clock status, plus the time elapsed since the poller noted
that report. While the hub reports no time, entries are fired whatever their
age. An entry older than two minutes by that clock when it would be fired is
dropped, so that a press read late, after an outage, does not start an
automation. A SMART hub reports its time once an hour only, and a hub that
restarted or had its clock set since its report stamps its entries by
another clock: when the first pages of a cycle hold a new entry that looks
that old while the report is over a minute old, the time of the hub is read
again before any entry is aged, so that such a hub does not lose its entries
until its next report. A failed read leaves them aged by the last report.

Failures are logged once they repeat: the first failure in a row is logged at
debug level, the second as a warning, and the recovery that follows a warning
at info level, for the cycles as a whole, for each device and for the reads
of the time of the hub the poller makes. The diagnostics read the pause, the
time the last cycle took, whether the pages travel in batches and whether the
log of a device is armed, never the entries themselves.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
import logging
from time import monotonic
from typing import Final

from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from .client import (
    TapoKasaDevice,
    TapoKasaDeviceError,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaError,
    TapoKasaInvalidParamsError,
    TapoKasaSnapshot,
    TapoKasaTriggerPage,
    TapoKasaTriggerTracker,
    catalog,
)
from .const import (
    DOMAIN,
    EVENT_FAILURE_DELAY,
    EVENT_MAX_DELAY,
    EVENT_MAX_ENTRIES,
    EVENT_MIN_DELAY,
    EVENT_PAGE_SIZE,
    EVENT_STALE_SECONDS,
)
from .coordinator import (
    TapoKasaConfigEntry,
    TapoKasaCoordinator,
    TapoKasaTriggerCallback,
)
from .entity import unix_seconds

_LOGGER = logging.getLogger(__name__)

# Factor between the time a cycle took and the pause before the next one: the
# reads take a third of the time of the hub at most.
_CYCLE_FACTOR: Final = 3

# Entries asked for in a page by a hub that refuses EVENT_PAGE_SIZE: the size
# a hub answers when the request leaves it out.
_SMALL_PAGE: Final = 5

# Seconds during which the smaller page is asked for, before the larger one
# is tried again.
_SMALL_PAGE_PERIOD: Final = 3600.0

# Seconds between two reads of the log of a device without a button while
# the hub takes one request per device: its state reaches Home Assistant at
# each refresh of the hub anyway.
_UNBATCHED_INTERVAL: Final = 15.0

# Good reads in a row of an empty log after which a button paired with a
# camera hub is read every _EMPTY_INTERVAL seconds: some firmware of these
# hubs keeps its log empty whatever the presses.
_EMPTY_READS: Final = 10
_EMPTY_INTERVAL: Final = 30.0

# Failures in a row from which a failure is logged as a warning: a single one
# is mostly a busy hub.
_FAILURES_LOGGED: Final = 2

# Seconds after a time of the hub was noted during which a new entry too old
# by it is taken for an entry read late, without reading the time again: a
# hub that stamps its entries behind its clock costs one read of its time a
# minute at most, and one that restarts on another clock right after a report
# loses its new entries during that minute at most.
_CLOCK_TRUSTED: Final = 60.0


def hub_time(snapshot: TapoKasaSnapshot) -> int | None:
    """Return the Unix seconds of the clock a hub last reported, None if unknown.

    A SMART hub reports it in its time read, a camera hub in its clock
    status, each read as the clock sensors of the hub read it.
    """
    return next(
        (
            seconds
            for query, path in catalog.HUB_CLOCKS
            if (seconds := unix_seconds(snapshot.get(query, *path))) is not None
        ),
        None,
    )


def _doubled(delay: float) -> float:
    """Return a pause doubled, within the longest pause after failures."""
    return min(2 * delay, EVENT_FAILURE_DELAY)


def _log_failure(failures: int, message: str, *args: object) -> None:
    """Log a failure, as a warning once it repeats and at debug level otherwise.

    Only the failure that reaches the number of failures logged is a warning,
    so that a failure that lasts is warned about once.
    """
    _LOGGER.log(
        logging.WARNING if failures == _FAILURES_LOGGED else logging.DEBUG,
        message,
        *args,
    )


@dataclass(slots=True, kw_only=True)
class _Listened:
    """Trigger log of one device, with what listens to it and its pace."""

    tracker: TapoKasaTriggerTracker = field(
        default_factory=partial(
            TapoKasaTriggerTracker,
            max_entries=EVENT_MAX_ENTRIES,
            stale_after=EVENT_STALE_SECONDS,
        )
    )
    callbacks: list[TapoKasaTriggerCallback] = field(default_factory=list)
    # Reading of the monotonic clock from which the log is read again.
    due: float = 0.0
    # Reads refused in a row, and the pause they set before the next read.
    failures: int = 0
    pause: float = 0.0
    # Good reads in a row that found the log empty.
    empty: int = 0


class TapoKasaHubEvents:
    """Poller of the trigger logs of the devices paired with a hub."""

    def __init__(
        self, hass: HomeAssistant, entry: TapoKasaConfigEntry, hub: TapoKasaDevice
    ) -> None:
        """Initialize the poller of a hub, without any registration or read."""
        self.hass = hass
        self.entry = entry
        self.hub = hub
        # Device identifier -> its log, for the devices registered.
        self._listened: dict[str, _Listened] = {}
        # Whether the cycles may run: from the start until the stop.
        self._started = False
        # Whether a cycle runs, the task that runs it, and the timer of the
        # next one.
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self._timer: CALLBACK_TYPE | None = None
        # Pause before the next cycle, seconds the last one took, and cycles
        # failed in a row.
        self._delay = EVENT_MIN_DELAY
        self._last_cycle: float | None = None
        self._failures = 0
        # Entries asked for in a page, the reading of the monotonic clock
        # until which the smaller page is kept, and whether the hub refused
        # the larger one before.
        self._page_size = EVENT_PAGE_SIZE
        self._small_until = 0.0
        self._page_refused = False
        # Time of the hub last reported and the reading of the monotonic clock
        # when the poller noted it, None while unknown, and the reads of that
        # time by the poller that failed in a row.
        self._clock: tuple[int, float] | None = None
        self._clock_failures = 0
        # Identifiers of the devices the latest complete child list of the hub
        # misses, as the poller last noted them.
        self._unlisted: frozenset[str] = frozenset()
        # Removal of the listener of the coordinator of the hub.
        self._unlisten: CALLBACK_TYPE | None = None

    @property
    def delay(self) -> float:
        """Return the seconds between two cycles, as currently paced."""
        return self._delay

    @property
    def last_cycle(self) -> float | None:
        """Return the seconds the latest cycle took, None before the first."""
        return self._last_cycle

    @property
    def batching(self) -> bool | None:
        """Return whether the pages travel together, None while untried."""
        return self.hub.protocol.children_batching

    def armed(self, child_id: str, /) -> bool:
        """Tell whether the log of a device is followed from a known entry."""
        return (
            listened := self._listened.get(child_id)
        ) is not None and listened.tracker.armed

    @callback
    def register(
        self, child_id: str, listener: TapoKasaTriggerCallback, /
    ) -> CALLBACK_TYPE:
        """Hand the new entries of the log of a device to a callback.

        The log of a device registered anew is read from a new tracker,
        which arms on its first read. The returned callable ends the
        registration; once the last callback of a device is gone, its log is
        no longer read.
        """
        if (listened := self._listened.get(child_id)) is None:
            listened = self._listened[child_id] = _Listened()
        listened.callbacks.append(listener)
        self._async_plan()

        @callback
        def async_unregister() -> None:
            """End the registration, and the reads of the log with the last one."""
            listened.callbacks.remove(listener)
            if not listened.callbacks:
                del self._listened[child_id]
                if not self._listened:
                    self._async_cancel_timer()

        return async_unregister

    @callback
    def async_start(self) -> None:
        """Start the cycles, and follow the clock and the child list the hub reports."""
        self._started = True
        root = self.entry.runtime_data.coordinators[self.hub.info.device_id]
        self._unlisten = root.async_add_listener(self._async_follow_hub)
        self._async_follow_hub()
        self._async_plan()

    async def async_stop(self) -> None:
        """Cancel the cycles and wait for the one running to end."""
        self._started = False
        if self._unlisten is not None:
            self._unlisten()
            self._unlisten = None
        self._async_cancel_timer()
        if (task := self._task) is not None and not task.done():
            task.cancel()
            await asyncio.wait([task])

    @callback
    def _async_follow_hub(self) -> None:
        """Note what a refresh of the hub reports: its time and its child list.

        A registered device that a complete child list starts to miss has
        its tracker reset, so that its log arms anew once the hub lists the
        device again.
        """
        self._async_follow_clock()
        unlisted = frozenset(
            child_id
            for child_id, child in self.entry.runtime_data.coordinators.items()
            if child.unlisted
        )
        for child_id in unlisted - self._unlisted:
            if (listened := self._listened.get(child_id)) is not None:
                listened.tracker.reset()
        self._unlisted = unlisted

    @callback
    def _async_follow_clock(self) -> None:
        """Note the time the hub reports, when its snapshot holds a new one.

        A refresh that does not bring the time keeps the one last noted,
        which the elapsed time keeps current. The time is unknown once the
        snapshot holds none, after an answer without a time or a read given
        up.
        """
        if (reported := hub_time(self.hub.snapshot)) is None:
            self._clock = None
        elif self._clock is None or self._clock[0] != reported:
            self._clock = (reported, monotonic())

    def _hub_clock(self) -> float | None:
        """Return the current time of the hub in Unix seconds, None if unknown."""
        return (
            None
            if (clock := self._clock) is None
            else clock[0] + monotonic() - clock[1]
        )

    @callback
    def _async_plan(self) -> None:
        """Plan the next cycle, unless one runs or is planned, or nothing is read.

        The cycle comes after the pause, or later when no registered device
        is due before.
        """
        if (
            not self._started
            or self._running
            or self._timer is not None
            or not self._listened
        ):
            return
        due = min(listened.due for listened in self._listened.values())
        self._timer = async_call_later(
            self.hass,
            max(self._delay, due - monotonic()),
            HassJob(
                self._async_fire,
                f"{DOMAIN} trigger logs of {self.entry.title}",
                cancel_on_shutdown=True,
            ),
        )

    @callback
    def _async_cancel_timer(self) -> None:
        """Cancel the next cycle, if one is planned."""
        if self._timer is not None:
            self._timer()
            self._timer = None

    @callback
    def _async_fire(self, _now: datetime) -> None:
        """Run the cycle the timer was set for, as a background task of the entry."""
        self._timer = None
        self._task = self.entry.async_create_background_task(
            self.hass,
            self._async_cycle(),
            f"{DOMAIN} trigger logs of {self.entry.title}",
        )

    async def _async_cycle(self) -> None:
        """Read the logs that are due, then plan the next cycle.

        A cycle that read a log paces the next one by the time it took and
        ends the failures in a row; one that fails as a whole doubles the
        pause. A cycle with nothing due changes neither.
        """
        self._running = True
        started = monotonic()
        try:
            read = await self._async_read(started)
        except TapoKasaError as err:
            self._last_cycle = monotonic() - started
            self._failures += 1
            self._delay = _doubled(self._delay)
            _log_failure(
                self._failures,
                "Trigger logs of the devices paired with %s not read: %s",
                self.entry.title,
                err,
            )
        else:
            if read:
                self._last_cycle = duration = monotonic() - started
                self._delay = min(
                    max(_CYCLE_FACTOR * duration, EVENT_MIN_DELAY), EVENT_MAX_DELAY
                )
                if self._failures >= _FAILURES_LOGGED:
                    _LOGGER.info(
                        "Trigger logs of the devices paired with %s are read again",
                        self.entry.title,
                    )
                self._failures = 0
        finally:
            self._running = False
            self._async_plan()

    async def _async_read(self, now: float) -> bool:
        """Read the logs that are due, page after page, and hand out their new entries.

        A log is due once its pause has passed, while the hub lists its
        device within reach and answers itself. The time of the hub is read
        again before the first pages are taken when they hold a new entry
        too old by a time noted over a minute ago. The pages further back
        that the trackers ask for are read in the same cycle. A query of
        pages that fails as a whole raises its error. Return whether any log
        was read.
        """
        coordinators = self.entry.runtime_data.coordinators
        due = {
            child_id: (child, listened)
            for child_id, listened in self._listened.items()
            if listened.due <= now
            and (child := coordinators.get(child_id)) is not None
            and child.online
        }
        if not due:
            return False
        if self._page_size < EVENT_PAGE_SIZE and now >= self._small_until:
            self._page_size = EVENT_PAGE_SIZE
        pages = await self._async_pages(dict.fromkeys(due, 0), due)
        if self._clock_doubted(pages, due):
            await self._async_check_clock()
        while starts := self._async_take(pages, due, now):
            pages = await self._async_pages(starts, due)
        return True

    async def _async_pages(
        self,
        starts: Mapping[str, int],
        due: Mapping[str, tuple[TapoKasaCoordinator, _Listened]],
    ) -> dict[str, TapoKasaTriggerPage | TapoKasaDeviceError]:
        """Read a page of the log of each of some devices, from where it starts.

        A failure of the query as a whole abandons the pages the trackers of
        those devices gathered, then is raised.
        """
        try:
            return await self.hub.async_trigger_logs(starts, self._page_size)
        except TapoKasaError:
            for child_id in starts:
                due[child_id][1].tracker.fail()
            raise

    def _clock_doubted(
        self,
        pages: Mapping[str, TapoKasaTriggerPage | TapoKasaDeviceError],
        due: Mapping[str, tuple[TapoKasaCoordinator, _Listened]],
    ) -> bool:
        """Tell whether pages hold a new entry too old by a time noted a while ago.

        A time of the hub noted less than _CLOCK_TRUSTED seconds ago is
        taken as it is.
        """
        if (clock := self._clock) is None or (
            elapsed := monotonic() - clock[1]
        ) < _CLOCK_TRUSTED:
            return False
        return any(
            due[child_id][1].tracker.holds_stale(page, hub_clock=clock[0] + elapsed)
            for child_id, page in pages.items()
            if isinstance(page, TapoKasaTriggerPage)
        )

    async def _async_check_clock(self) -> None:
        """Read the time of the hub again, and note it.

        The reads of its clock the snapshot of the hub holds are sent. A
        failure leaves the time noted before, by which the entries are then
        aged.
        """
        answered = self.hub.snapshot.values
        try:
            for query, _ in catalog.HUB_CLOCKS:
                if query.key in answered:
                    await self.hub.async_read_now(query)
        except TapoKasaError as err:
            self._clock_failures += 1
            _log_failure(
                self._clock_failures,
                "Time of %s not read again, trigger log entries are aged by the "
                "time it reported before: %s",
                self.entry.title,
                err,
            )
            return
        if self._clock_failures >= _FAILURES_LOGGED:
            _LOGGER.info("Time of %s is read again", self.entry.title)
        self._clock_failures = 0
        self._async_follow_clock()

    @callback
    def _async_take(
        self,
        pages: Mapping[str, TapoKasaTriggerPage | TapoKasaDeviceError],
        due: Mapping[str, tuple[TapoKasaCoordinator, _Listened]],
        now: float,
    ) -> dict[str, int]:
        """Hand the new entries of the pages read to their callbacks.

        A device no longer registered with the log the cycle started with is
        left out, so that a page never reaches a tracker that did not ask for
        it. So is a device the hub listed out of reach while its page was on
        the way, whose entities cannot show an event: its tracker abandons
        the pages it gathered, and the entries are handed out once the
        device is back within reach, unless they are too old by then or a
        complete child list missed the device meanwhile.

        Return, for each device whose tracker asks for it, the identifier its
        next page starts from.
        """
        clock = self._hub_clock()
        starts: dict[str, int] = {}
        for child_id, page in pages.items():
            child, listened = due[child_id]
            if self._listened.get(child_id) is not listened:
                continue
            if not child.online:
                listened.tracker.fail()
                continue
            if isinstance(page, TapoKasaDeviceError):
                listened.tracker.fail()
                self._async_refused(child, listened, page, now)
                continue
            feed = listened.tracker.feed(page, hub_clock=clock)
            if listened.failures >= _FAILURES_LOGGED:
                _LOGGER.info("Trigger log of %s is read again", child.name)
            listened.failures, listened.pause = 0, 0.0
            listened.empty = 0 if page.total else listened.empty + 1
            if listened.empty == _EMPTY_READS and self._sleeps(child, listened):
                _LOGGER.debug(
                    "Trigger log of %s stays empty, read every %s seconds",
                    child.name,
                    _EMPTY_INTERVAL,
                )
            if feed.page_back_from is not None:
                starts[child_id] = feed.page_back_from
            else:
                listened.due = now + self._interval(child, listened)
            if feed.events:
                for listener in [*listened.callbacks]:
                    listener(feed.events)
        return starts

    @callback
    def _async_refused(
        self,
        child: TapoKasaCoordinator,
        listened: _Listened,
        error: TapoKasaDeviceError,
        now: float,
    ) -> None:
        """Pace the reads of a device after its log was refused.

        A refusal of the parameters of a page of the larger size makes the
        hub get the smaller size for a while, the device being read again at
        the next cycle. Any other refusal holds the device back.
        """
        if (
            isinstance(error, TapoKasaInvalidParamsError)
            and self._page_size > _SMALL_PAGE
        ):
            self._page_size = _SMALL_PAGE
            self._small_until = now + _SMALL_PAGE_PERIOD
            _LOGGER.log(
                logging.DEBUG if self._page_refused else logging.WARNING,
                "%s refuses pages of %s trigger log entries, %s are asked for "
                "during %s seconds",
                self.entry.title,
                EVENT_PAGE_SIZE,
                _SMALL_PAGE,
                _SMALL_PAGE_PERIOD,
            )
            self._page_refused = True
            return
        listened.failures += 1
        listened.pause = _doubled(max(listened.pause, EVENT_MIN_DELAY))
        listened.due = now + listened.pause
        _log_failure(
            listened.failures, "Trigger log of %s not read: %s", child.name, error
        )

    def _sleeps(self, child: TapoKasaCoordinator, listened: _Listened) -> bool:
        """Tell whether a button paired with a camera hub keeps its log empty."""
        return (
            self.hub.info.dialect is TapoKasaDialect.CAMERA
            and child.device.info.kind is TapoKasaDeviceKind.BUTTON
            and listened.empty >= _EMPTY_READS
        )

    def _interval(self, child: TapoKasaCoordinator, listened: _Listened) -> float:
        """Return the seconds before the log of a device is due again after a read.

        A log read at every cycle is due again at once. A button paired with
        a camera hub whose log stays empty is read every half minute, and a
        device without a button every fifteen seconds while the hub takes
        one request per device.
        """
        if self._sleeps(child, listened):
            return _EMPTY_INTERVAL
        return (
            _UNBATCHED_INTERVAL
            if child.device.info.kind is not TapoKasaDeviceKind.BUTTON
            and self.batching is False
            else 0.0
        )
