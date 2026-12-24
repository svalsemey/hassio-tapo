"""Tracker of the trigger log of a device paired with a hub.

A hub keeps, for each device paired with it, a log of what the device
reported: the presses of a button, the turns of a dial, detections and
alerts. Nothing of it is pushed, so the log is read page after page: a page
holds the entries from an identifier down, newest first, and the hub numbers
the entries of all its devices with one counter, so the identifiers of one
device grow with gaps. This module decides from the pages read which entries
are new, without any I/O and without a clock of its own: the Home Assistant
layer reads the pages, hands them in with the time of the hub, and fires what
comes back.

A tracker arms on its first good page: what the log holds then is history,
never fired. From then on it fires the entries numbered above the highest one
it has passed, its mark, oldest first, and raises the mark. A page made only
of new entries may hide more of them further back, so the tracker asks for
the page that starts at the oldest entry read, and gathers pages until one
reaches the mark, the log has nothing older, the oldest entry gathered is too
old to be fired, or the entries gathered reach a bound, beyond which the
oldest are dropped with a warning. Whether the hub repeats the entry a page
starts from or not, a page further back only contributes the entries older
than every one gathered, so that no entry is gathered twice. A failed read
changes nothing and abandons the pages gathered: the next read gathers them
again, and nothing is fired twice.

Entries are aged by the clock of the hub, which stamps them, never by the
local one: an entry older than a bound when it would be fired is passed over,
so that a press read late, after an outage, does not start an automation.
Whether a page holds new entries that old can be asked before it is handed
in, for the caller to make sure of the time of the hub first. Identifiers
only grow, so a log whose newest entry is below the mark was cleared, by a
new pairing of the device or a reset of the hub that started its counter
again, however many entries it holds afterwards: the tracker arms again on
it. A hub that is starting might answer such pages by mistake, empty ones
above all, so the highest mark from before is kept aside, however many of
them follow, until a page holds entries above the current mark: if they
reach the mark kept aside, the log is the one read before, and nothing up to
that mark is fired again. A log that only lost its oldest entries, which a
hub discards as they age, keeps its newest one at the mark and changes
nothing. The number of entries a log holds only tells when a walk back has
read them all.
"""

from collections.abc import Sequence
import logging
from operator import attrgetter

from .models import TapoKasaTriggerFeed, TapoKasaTriggerLog, TapoKasaTriggerPage

_LOGGER = logging.getLogger(__name__)


def _newest(page: TapoKasaTriggerPage) -> int:
    """Return the highest identifier a page names, among its entries or as its newest.

    The two agree on a sound answer; the higher one is kept when they do
    not, so that no entry the hub already holds is taken for a new one.
    """
    return max((page.newest, *map(attrgetter("log_id"), page.logs)))


def _reaches(logs: Sequence[TapoKasaTriggerLog], mark: int) -> bool:
    """Return whether entries leave nothing new further back than them.

    That is the case when one of them is at or below the mark, and when
    there is none, since a log has nothing older than an empty page.
    """
    return min(map(attrgetter("log_id"), logs), default=mark) <= mark


class TapoKasaTriggerTracker:
    """Tracker of the trigger log of one device paired with a hub.

    Each good page read is handed to feed, and each failed read is reported
    to fail. When feed answers with an identifier to page back from, the next
    page handed in must be the one read from that identifier, unless fail or
    reset is called first. reset forgets the log, for a device paired again
    or back after it was removed: the next good page arms the tracker anew.
    holds_stale tells, before a page is handed in, whether it holds new
    entries too old to be fired, and changes nothing.
    """

    # Entries fired at most for one read of the log, and the age in seconds,
    # by the clock of the hub, beyond which an entry is no longer fired.
    _max_entries: int
    _stale_after: float
    # Highest identifier fired or passed over, None until the tracker is armed.
    _mark: int | None
    # Highest mark from before the log was found cleared, kept until a page
    # holds entries above the current mark; always above it while kept.
    _former: int | None
    # New entries gathered by identifier from the pages read back, empty when
    # no page further back is awaited.
    _gathered: dict[int, TapoKasaTriggerLog]

    def __init__(self, *, max_entries: int, stale_after: float) -> None:
        """Prepare an unarmed tracker that fires at most max_entries entries at once.

        An entry older than stale_after seconds by the clock of the hub when
        it would be fired is passed over.
        """
        self._max_entries = max_entries
        self._stale_after = stale_after
        self.reset()

    @property
    def armed(self) -> bool:
        """Return whether a good page told the tracker what the log already held."""
        return self._mark is not None

    def reset(self) -> None:
        """Forget the log, so that the next good page arms the tracker again."""
        self._mark = None
        self._former = None
        self._gathered = {}

    def fail(self) -> None:
        """Abandon the pages gathered after a failed read; nothing else changes.

        The next read starts again from the newest entry, and gathers again
        what the abandoned pages held, since the mark did not move.
        """
        self._gathered = {}

    def holds_stale(
        self, page: TapoKasaTriggerPage, *, hub_clock: float | None
    ) -> bool:
        """Tell whether a page holds an entry above the mark too old to be fired.

        hub_clock is the time of the hub as feed takes it. An unarmed
        tracker has no mark, so nothing on its page counts as new.
        """
        return (mark := self._mark) is not None and any(
            log.log_id > mark and self._stale(log, hub_clock) for log in page.logs
        )

    def feed(
        self, page: TapoKasaTriggerPage, *, hub_clock: float | None
    ) -> TapoKasaTriggerFeed:
        """Return the new entries of a good page to fire, or where to page back from.

        hub_clock is the current time of the hub in Unix seconds, against
        which the entries are aged; None when it is unknown, which fires the
        new entries whatever their age. Nothing is fired on the page that
        arms the tracker, nor on one that shows the log was cleared. Going
        back takes pages of two entries at least on a hub that repeats the
        entry a page starts from: a page of one would hold that entry alone.
        """
        if (mark := self._mark) is None:
            self._mark = _newest(page)
            return TapoKasaTriggerFeed()
        if gathered := self._gathered:
            bound = min(gathered)
            older = [log for log in page.logs if log.log_id < bound]
            gathered |= {log.log_id: log for log in older if log.log_id > mark}
            return self._settle(page, hub_clock, reached=_reaches(older, mark))
        newest = _newest(page)
        if (former := self._former) is not None and page.logs and newest > mark:
            self._former = None
            if newest >= former:
                _LOGGER.debug(
                    "Trigger log read again as it was before it looked cleared, "
                    "its known entries are not fired again"
                )
                mark = former
        if newest < mark:
            _LOGGER.debug("Trigger log found cleared, its entries are tracked anew")
            # A former mark still kept here is from before the log first looked
            # cleared, no page having held an entry above the mark since, and is
            # above the current one: it stays the one kept aside, so that no
            # entry fired before fires again.
            self._former = max(mark, self._former or 0)
            self._mark = newest
            return TapoKasaTriggerFeed()
        self._mark = mark
        self._gathered = {log.log_id: log for log in page.logs if log.log_id > mark}
        return self._settle(page, hub_clock, reached=_reaches(page.logs, mark))

    def _stale(self, log: TapoKasaTriggerLog, hub_clock: float | None) -> bool:
        """Return whether an entry is too old to be fired by the clock of the hub."""
        return hub_clock is not None and hub_clock - log.timestamp > self._stale_after

    def _settle(
        self,
        page: TapoKasaTriggerPage,
        hub_clock: float | None,
        *,
        reached: bool,
    ) -> TapoKasaTriggerFeed:
        """Fire the entries gathered when nothing more is to be read, else page back.

        Nothing more is to be read once a page reaches the mark, once the
        entries gathered are as many as the log holds, once the oldest of
        them is too old to be fired, since those further back are older
        still, and once they reach the bound. Only in the last case can new
        entries be left unread, which is warned about like the entries
        dropped beyond the bound. A page without new entries fires nothing.
        """
        if not (gathered := self._gathered):
            return TapoKasaTriggerFeed()
        oldest = gathered[min(gathered)]
        exhausted = reached or len(gathered) >= page.total
        aged = self._stale(oldest, hub_clock)
        full = len(gathered) >= self._max_entries
        if not (exhausted or aged or full):
            return TapoKasaTriggerFeed(page_back_from=oldest.log_id)
        self._gathered = {}
        self._mark = max(gathered)
        fresh = [
            gathered[log_id]
            for log_id in sorted(gathered)
            if not self._stale(gathered[log_id], hub_clock)
        ]
        if stale := len(gathered) - len(fresh):
            _LOGGER.debug(
                "%s entries of a trigger log older than %s seconds by the clock "
                "of the hub not fired",
                stale,
                self._stale_after,
            )
        if (surplus := len(fresh) - self._max_entries) > 0 or not (exhausted or aged):
            _LOGGER.warning(
                "A trigger log holds %s new entries or more since it was last "
                "read, older ones are not fired",
                self._max_entries,
            )
        return TapoKasaTriggerFeed(events=tuple(fresh[max(surplus, 0) :]))
