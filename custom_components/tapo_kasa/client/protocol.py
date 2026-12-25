"""Request layer of the Tapo / Kasa client.

The layer turns the methods a caller wants to run into the requests a device
understands, sends them through a transport and gives back one outcome per
method. A logical query, whatever the number of requests it takes on the
wire, holds the connection alone from its first request to its last: the
gate of the connection keeps the queries of a device and of the children it
relays for from interleaving. Waiting queries are served by priority, writes
first, then the trigger logs, then the state poll and last the slow reads,
which a caller sends one at a time so that the children of a hub get their
turn. The query holding the gate is never interrupted, and its own time
limit, when it has one, bounds how long it holds the gate.

Two dialects share one procedure. Their differences, such as the size of a
batch, the way a single method travels and the request that relays to a
child, are held in one table of rules per dialect. Methods are grouped in
batches in which a method name appears once, so that each answer is paired
with its request by name, whatever order the device answers in. A method the
device leaves unanswered is sent again alone, unless it is a write the
device took the batch of, which may have run. A device that proves unable to
take batches is asked method by method where its dialect allows it, until
enough queries succeeded that way or enough time passed: batches are then
tried again, after a longer wait each time they are refused anew, and only a
batch the device takes puts them back in use. A batch refused by a code, by
the device, by a child or by a parent for its child, gives batches up at
once, whatever becomes of the query: the device answered, and the methods
sent one by one take longer than one batch, which alone may make the query
run out of time. Batches a query gives up for any other reason, such as a
batch left without an answer, stay so, and are logged, only once that query
succeeds. The failure of a query, out of time or out of reach, neither gives
batches up nor puts them back in use: it tells nothing about them, as a
device out of reach fails batches and single requests alike. The batches
shared by several children follow the same rules.

Failures have two levels. A method the device refuses is an outcome of the
query: its error, of the class its code tells, is returned in place of its
result and the session is left alone. A failure of the query as a whole is
raised: the device cannot be reached, its answer cannot be used, or the code
at the top of an answer says the session is lost, the credentials are
refused, the device suspended its logins or the same request came less
than a second before. A refusal of the credentials and a suspension reach
the transport, which then lets no login out: the first until the credentials
change, the second while it lasts. A read is attempted again once when
another attempt can help: after a short pause where the connection broke or
the device was too busy to answer, on a new session where the session is in
doubt. A session opened that way is not opened again before a query
succeeds, so that a device whose sessions keep being lost costs one new
session per query at most. A write is only sent again after the device
turned it down in a way that shows it ran nothing: for coming too soon, on
the same session, or for a session it no longer knows, once, on a new
session. Any other failure may come after the device ran it. A connection
the device refuses to open carries nothing either: once a query of the
connection succeeded, the request is sent again after growing pauses, read
or write, as long as the query has time left, since some cameras refuse
connections for several seconds after they reset one; a device that never
answered is not waited for. A query of the priority of writes is a write
unless its caller tells it reads, as a read a user asked for does: it goes
first and is attempted again like any read.

A request for a child travels inside a request to its parent: the envelope
is the one of the parent, the methods are those of the child. A child of the
dialect of its parent gets its methods in one relay, batched the way of that
dialect, and a batch the child does not understand is sent again method by
method, as is one a SMART child answers with nothing, not even a code. A
SMART child of a camera hub gets one relay per method instead, all of them
in one batch of the hub. Requests to several children can share one batch of
the parent too; a parent that refuses such a batch gets one request per
child for a while, from that batch on, even when its code is one that also
tells a lost session at the top of a batch of its own methods. A refusal by
a code, of the batch or of a relay in it, stays so even when the query fails
later on, as any refusal of a batch by a code does. An answer whose elements
cannot be paired with the relays is no refusal by a code: the batches it
gave up are taken back with a query that fails, like any other batches given
up by such a query. Every query relaying one method to each of some children
that goes without a shared batch, whether it names one child or several,
counts towards the next try; the other queries relayed to a child do not.
The answers of the relays of one batch are paired with them by position,
when one answer comes back for each relay and none names another device or
read than its relay asked: otherwise none is paired and each relay is sent
again alone. Only the identity read of a child names what it answers, so
answers that name nothing are paired on trust. A failure the parent reports
for the relay itself, such as a child it cannot reach or a model it does not
relay to, becomes the error of every method relayed in that request and
never puts the session of the parent in question. Neither does a relay that
runs out of time: the parent was waiting for its child. A relay the parent
refused for coming less than a second after the same one fails the query
instead, as a request of the parent refused that way does, and the query is
sent again once after a pause. What was learned of the batches a child takes
is forgotten once it leaves its parent, so that children coming and going
leave nothing behind.

A list of paired devices is read page after page and tells whether it was
read in full. A page that fails after the first, comes empty or short before
the announced total, announces another total than the first page, starts
elsewhere than asked, lacks its list, repeats a device or names none, like
reaching the most pages read, leaves the list incomplete instead of failing
the query: the caller keeps what it knew of the devices the list does not
hold. A page without its list ends the list at once, whatever total it
announces, as camera hubs answer with their counters alone whether or not
they pair devices: no further page is asked for. A page that takes the
list, or the total it announces, beyond the most devices a hub pairs, or the
size of the list beyond what so many devices take in compact JSON, is no
page of a hub: it is left out and ends the list, so that no answer can make
the client keep any number of entries, nor entries of any size.
"""

import asyncio
from base64 import b64encode
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from functools import partial
from itertools import count, islice
import logging
from secrets import token_bytes
from time import monotonic, time
from typing import Final

from .const import (
    AUTH_CODES,
    CODE_JSON_DECODE_FAILED,
    CODE_MISSING,
    CODE_NOT_QUERIED,
    CODE_PROTOCOL_FORMAT,
    CONNECTION_PAUSE,
    DEFAULT_RETRIES,
    KEY_ERROR_CODE,
    LOCKOUT_CODES,
    MAX_CHILDREN,
    METHOD_BATCH,
    METHOD_CODES,
    RATE_CODES,
    RETRY_PAUSE,
    RETRYABLE_CODES,
    SESSION_CODES,
    SLOW_READ_TIMEOUT,
)
from .errors import (
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaDroppedError,
    TapoKasaError,
    TapoKasaRateError,
    TapoKasaRefusedError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaTimeoutError,
    refusal,
)
from .http import encode_json
from .models import (
    JsonObject,
    TapoKasaChildList,
    TapoKasaDialect,
    TapoKasaPriority,
    TapoKasaRequest,
    as_integer,
    as_object,
    as_objects,
    collect_entries,
)
from .transport import TapoKasaTransport, lockout_error

_LOGGER = logging.getLogger(__name__)

# Member under which some devices, and camera hubs refusing a relay, put the
# error code of an answer instead of error_code.
_KEY_ERR_CODE: Final = "err_code"

# Identity read of a SMART child: the only read whose answer names the device
# that gives it.
_IDENTITY_METHOD: Final = "get_device_info"

# Methods some devices answer without naming them. Such an answer cannot be
# paired with its request inside a batch, so these methods always travel alone.
_UNBATCHED: Final = frozenset({"connectAp", "getConnectStatus", "scanApList"})

# Code at the top of a batch the device failed to run as a whole, whose
# methods may still succeed one by one.
_CODE_BATCH_FAILED: Final = 1200

# Codes at the top of a refused batch which tell that the device could not
# read the batch at all, rather than that one of its methods failed.
_NO_BATCH_CODES: Final = frozenset({CODE_JSON_DECODE_FAILED})

# Codes a child answers for a whole batch it does not understand: it lacks
# the batch method, cannot read the batch or ran none of its methods.
_INNER_REFUSAL_CODES: Final = METHOD_CODES | _NO_BATCH_CODES | {_CODE_BATCH_FAILED}

# Codes by which a parent answers a relay inside a batch when it does not
# take relays that way, rather than anything about the child.
_ELEMENT_REFUSAL_CODES: Final = METHOD_CODES | _NO_BATCH_CODES

# Most pages read for one list. No device holds a list that long: the limit
# only stops a device that keeps announcing more elements than it serves.
_MAX_PAGES: Final = 50

# Most bytes the pages of one list take together, each counted as its list
# written in compact JSON: 4 KiB for each of the most devices a hub is taken
# to pair, a few times what the largest entry a hub lists takes. The number
# of entries and of pages is bounded apart; this bounds their size, so that
# a host posing as a hub cannot make the client keep entries of any size.
_MAX_LIST_SIZE: Final = MAX_CHILDREN * 4 * 1024

# Queries that succeed without batches, after a first refusal, before batches
# are tried again.
_REARM_SUCCESSES: Final = 10

# Seconds after which batches are tried again, after a first refusal, if the
# queries have not brought it about earlier.
_REARM_DELAY: Final = 3600.0

# Largest factor by which refusals in a row stretch both of the above: it
# keeps the wait within a day.
_MAX_REARM_FACTOR: Final = 24

# Pauses in seconds before a query whose connection the device refused is
# sent again, one after the other. Cameras that reset a connection refuse
# new ones for up to ten seconds, and nothing was sent in the meantime.
_REFUSED_PAUSES: Final = (1.0, 2.0, 4.0)

# Outcome of one method: its result, or the error the device answered.
type _Outcome = JsonObject | TapoKasaDeviceError


def _named(method: str, params: JsonObject | None) -> JsonObject:
    """Return the request of a method, without parameters when it has none.

    Devices expect absent parameters to be left out rather than sent empty.
    """
    return {"method": method} | ({"params": params} if params else {})


def _relayed_request(request: TapoKasaRequest) -> JsonObject:
    """Return the request of a method relayed to a child.

    A relayed request always carries its parameters, null when it has none,
    as parents expect.
    """
    return {"method": request.method, "params": request.params}


def _integer(code: object) -> int:
    """Return an error code read from an answer, raising one that is no integer.

    An answer whose code is anything else, a boolean or a text included,
    cannot be read: TapoKasaResponseError is raised.
    """
    if type(code) is not int:
        raise TapoKasaResponseError
    return code


def _code(answer: JsonObject, *, bare: bool = False) -> int:
    """Return the error code of an answer, 0 for a success.

    The code is read under error_code, or under err_code where some devices
    put it. An answer without either cannot be read and raises
    TapoKasaResponseError, unless it is bare: the whole answer of a device of
    the camera dialect reached directly, which the H200 hub sends without a
    code when it succeeds, or the answer of a child of the SMART dialect to a
    batch it does not understand. The answers a batch holds and the other
    answers a parent relays always carry their code.
    """
    return _integer(
        answer.get(KEY_ERROR_CODE, answer.get(_KEY_ERR_CODE, 0 if bare else None))
    )


def _relay_code(element: JsonObject) -> int:
    """Return the code a parent gives a relay, 0 when it relayed the request.

    The code is read at the top of the relay, or under err_code in its
    result, where a camera hub puts its verdict on the relay and may leave
    the top without a code. A refusal there wins over a success at the top,
    which only tells that the parent read the relay. A relay that carries
    neither cannot be read and raises TapoKasaResponseError.
    """
    return (
        _code(element)
        if (refused := as_object(element.get("result")).get(_KEY_ERR_CODE)) is None
        else _code(element, bare=True) or _integer(refused)
    )


def _timely(code: int, method: str) -> int:
    """Return the code of a relay, raising the refusal of one that came too soon.

    A relay the parent refused for coming less than a second after the same
    one fails the query, which is then sent again once after a pause: the
    parent ran nothing for it.
    """
    if code in RATE_CODES:
        raise TapoKasaRateError(code=code, method=method)
    return code


def _guard(
    answer: JsonObject,
    code: int,
    method: str,
    *,
    batch: bool = False,
    relay: bool = False,
) -> int:
    """Return the code read at the top of an answer of the device itself.

    A code telling that the session is lost, that the credentials are
    refused, that the device suspended its logins or that the same request
    came less than a second before concerns the query as a whole and is
    raised instead, a suspension with the seconds left the answer tells. A
    code that can only tell a lost session raises TapoKasaSessionLostError,
    since the device answers it in place of the request, which it did not
    run. Some retryable codes are also what a device answers for a method it
    does not have: they only count at the top of a batch of its own
    methods, which batch tells, as no device lacks the batch method, so
    that a method a device refuses never costs new sessions and further
    attempts. A batch of relays is not one of those: a parent that does not
    take relays that way refuses the batch with the same codes. At the top
    of a relay or of a batch of relays, which relay tells, the code of a
    suspension is the verdict of the parent on the relays, and stays the
    refusal of their methods.
    """
    if code in RATE_CODES:
        raise TapoKasaRateError(code=code, method=method)
    if code in SESSION_CODES:
        raise TapoKasaSessionLostError(code=code, method=method)
    if batch and code in RETRYABLE_CODES:
        raise TapoKasaRetryableError(code=code, method=method)
    if code in AUTH_CODES:
        raise TapoKasaAuthError(code=code, method=method)
    if code in LOCKOUT_CODES and not relay:
        raise lockout_error(answer, code, method)
    return code


def _outcome(
    answer: JsonObject,
    method: str,
    *,
    relayed: bool = False,
    write: bool = False,
    bare: bool = False,
) -> _Outcome:
    """Return the result of a method from its answer, or the error it reports.

    The error is of the class its code tells, as the device itself or a child
    through its parent answers it. A write may succeed without any data, and
    its result is then empty. A read that succeeds without a result object
    has nothing to show: its outcome is CODE_NOT_QUERIED, as for a method
    left unanswered, never an empty result that would pass for the state of
    the device. Every read the devices answer carries its result, an empty
    object at least.
    """
    if code := _code(answer, bare=bare):
        return refusal(code, method, relayed=relayed)
    if isinstance(result := answer.get("result"), dict):
        return result
    return {} if write else TapoKasaDeviceError(code=CODE_NOT_QUERIED, method=method)


def _relayed_outcome(
    relayed: tuple[int, JsonObject], method: str, *, relayed_codes: bool, write: bool
) -> _Outcome:
    """Return the outcome of a method a parent relays to one of its children.

    A refusal of the relay by the parent is the error of the method, of the
    class the code tells for a relayed method. Otherwise the answer of the
    child tells the outcome, read with the codes of relayed answers or with
    those of a device reached directly, as relayed_codes says.
    """
    code, answer = relayed
    return (
        refusal(code, method, relayed=True)
        if code
        else _outcome(answer, method, relayed=relayed_codes, write=write)
    )


def _result[T](outcome: T | TapoKasaDeviceError) -> T:
    """Return an outcome that is a result, and raise one that is an error."""
    if isinstance(outcome, TapoKasaDeviceError):
        raise outcome
    return outcome


def _smart_relay(child_id: str, request: JsonObject) -> JsonObject:
    """Return the parameters of the method of a SMART parent relaying to a child."""
    return {"device_id": child_id, "requestData": request}


def _camera_relay(child_id: str, request: JsonObject) -> JsonObject:
    """Return the parameters of the method of a camera parent relaying to a child."""
    return {"childControl": {"device_id": child_id, "request_data": request}}


def _smart_page(params: JsonObject, start: int) -> JsonObject:
    """Return the parameters asking for a list from a given element on."""
    return params | {"start_index": start}


def _camera_page(params: JsonObject, start: int) -> JsonObject:
    """Return the parameters asking for a list from a given element on.

    The index goes into the first module of the parameters, next to what the
    caller put there.
    """
    return params | {
        module: as_object(value) | {"start_index": start}
        for module, value in islice(params.items(), 1)
    }


def answered_list(
    method: str, entries: Iterable[JsonObject], *, complete: bool
) -> TapoKasaChildList:
    """Return a list of devices a hub answered, logging one left incomplete.

    The child list of a hub and the list of the cameras a camera hub lists
    apart from it are logged alike, at debug level, since a hub may cut a
    list short at any read.
    """
    if not complete:
        _LOGGER.debug("List of %s left incomplete by the device", method)
    return TapoKasaChildList(entries=tuple(entries), complete=complete)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Rules:
    """What sets a dialect apart in the procedure the dialects share."""

    # Most methods carried by one batch, None when the devices set no limit.
    batch_size: int | None
    # Whether a query of one method still travels in a batch.
    batch_single: bool
    # Whether batches are given up for a while for a device that proves
    # unable to take them, each method then travelling alone.
    batch_fallback: bool
    # Whether a device of the dialect reached directly may leave the code
    # out of its whole answer when it succeeds, as the H200 hub does.
    bare_success: bool
    # Method of a parent of the dialect that relays a request to a child.
    relay_method: str
    # Builder of the parameters of that method, from the identifier of the
    # child and the request it relays.
    relay_params: Callable[[str, JsonObject], JsonObject]
    # Whether one relay still travels in a batch of the parent.
    relay_batched: bool
    # Whether the request to the parent carries the time and client identifier.
    relay_stamped: bool
    # Member of the result of a relay that holds the answer of the child.
    relay_member: str
    # Dialects of the children that get one relay per method, all of them in
    # one batch of the parent, instead of their own batch inside one relay.
    relay_spread: frozenset[TapoKasaDialect]
    # Whether a device of the dialect, answering through its parent, tells a
    # method it lacks or parameters it refuses with the codes of relayed
    # answers rather than with the codes it answers when reached directly.
    relayed_codes: bool
    # Codes by which a parent of the dialect refuses to relay a batch to a
    # child it relays single requests to: the batches relayed to that child
    # are then given up for a while.
    relay_unbatched: frozenset[int]
    # Builder of the parameters asking for a list from a given element on.
    page: Callable[[JsonObject, int], JsonObject]


# Rules of each dialect.
_RULES: Final = {
    TapoKasaDialect.CAMERA: _Rules(
        batch_size=None,
        batch_single=True,
        batch_fallback=False,
        bare_success=True,
        relay_method="controlChild",
        relay_params=_camera_relay,
        relay_batched=True,
        relay_stamped=False,
        relay_member="response_data",
        relay_spread=frozenset({TapoKasaDialect.SMART}),
        relayed_codes=False,
        relay_unbatched=frozenset({CODE_PROTOCOL_FORMAT, -CODE_PROTOCOL_FORMAT}),
        page=_camera_page,
    ),
    TapoKasaDialect.SMART: _Rules(
        batch_size=5,
        batch_single=False,
        batch_fallback=True,
        bare_success=False,
        relay_method="control_child",
        relay_params=_smart_relay,
        relay_batched=False,
        relay_stamped=True,
        relay_member="responseData",
        relay_spread=frozenset(),
        relayed_codes=True,
        relay_unbatched=frozenset(),
        page=_smart_page,
    ),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class _Target:
    """Child a query is relayed to, with the dialect of its own methods."""

    child_id: str
    dialect: TapoKasaDialect

    @property
    def rules(self) -> _Rules:
        """Return the rules of the dialect of the child."""
        return _RULES[self.dialect]


@dataclass(slots=True, kw_only=True, eq=False)
class _Fallback:
    """Batches a device refused, given up for a while and then tried again.

    After a refusal the methods travel one by one until enough queries
    succeeded that way or enough time passed. Each refusal in a row doubles
    both, within a day, and a batch the device takes starts over. Trying
    batches again changes nothing by itself: only a batch the device takes
    puts them back in use, and only one it refuses gives them up anew. A
    batch that fails as a whole for any other reason does neither.
    Records compare and hash as the objects they are, each telling the
    batches of its own device or child, so that the batches a query gives up
    are kept by record.
    """

    # What is given up, for the log.
    subject: str
    # Refusals in a row, 0 while batches go through.
    refusals: int = 0
    # Reading of the monotonic clock up to which batches are given up; None
    # while they are in use.
    until: float | None = None
    # Queries that succeeded without batches since the last refusal.
    successes: int = 0
    # Whether batches were ever sent.
    tried: bool = False

    @property
    def state(self) -> bool | None:
        """Tell whether the next query sends batches, None when none was ever sent."""
        return self.preferred() if self.tried else None

    def preferred(self) -> bool:
        """Tell whether a query sends batches: in use, or given up and due again.

        Batches given up count as in use once trying them again is due: the
        next query that may send them does so.
        """
        return self.until is None or self._due(self.until)

    def worked(self) -> None:
        """Record a batch the device took, which puts batches back in use."""
        if self.until is not None:
            _LOGGER.debug("%s taken by the device again", self.subject)
        self.refusals, self.until, self.tried = 0, None, True

    def refused(self) -> None:
        """Record a batch the device refused, which gives batches up for a while."""
        self.refusals += 1
        self.tried, self.successes = True, 0
        self.until = monotonic() + _REARM_DELAY * self._factor()

    def announce(self, before: _Fallback) -> None:
        """Log the batches given up since a copy was made, by a query that succeeded.

        A refusal that starts a row is logged as a warning, since the device
        then takes more requests for the same queries; the next ones of the
        row only at debug level.
        """
        _LOGGER.log(
            logging.DEBUG if before.refusals else logging.WARNING,
            "%s refused by the device, given up for %s queries or %s seconds",
            self.subject,
            _REARM_SUCCESSES * (factor := self._factor()),
            round(_REARM_DELAY * factor),
        )

    def restore(self, before: _Fallback) -> None:
        """Take back what was learned since a copy was made, by a query that failed."""
        self.refusals, self.until, self.successes, self.tried = (
            before.refusals,
            before.until,
            before.successes,
            before.tried,
        )

    def succeeded(self) -> None:
        """Record a query that succeeded without batches, counted while given up."""
        self.successes += self.until is not None

    def _due(self, until: float) -> bool:
        """Tell whether batches given up until a time are to be tried again."""
        return (
            self.successes >= _REARM_SUCCESSES * self._factor() or monotonic() >= until
        )

    def _factor(self) -> int:
        """Return the factor by which the refusals in a row stretch the wait."""
        return min(1 << max(self.refusals - 1, 0), _MAX_REARM_FACTOR)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Waiter:
    """Query waiting for the gate, with the device whose slow read it is, if any."""

    priority: int
    order: int
    owner: str | None
    future: asyncio.Future[None]


class TapoKasaGate:
    """Connection of one device, held by one logical query at a time.

    The queries that find it held wait in the class of their priority and
    are served lowest class first, in order of arrival inside a class, with
    one exception: the slow reads of the devices sharing the connection,
    each of which names its device, take turns. The read of the device whose
    latest turn is the oldest goes first, a device never served before any
    other, so that the reads of one device cannot keep those of the others
    waiting. Such a read waits for its turn no longer than one slow read may
    hold the connection: past that, the refresh that sent it has had its
    turn, and the read is dropped without any traffic, its device coming
    first at its next refresh. A query that holds the gate keeps it to its
    end.
    """

    def __init__(self) -> None:
        """Start free, without any waiting query."""
        self._held = False
        self._waiters: list[_Waiter] = []
        self._order = count()
        # Order number of the latest turn of each device whose slow reads
        # were served.
        self._turns: dict[str, int] = {}

    @property
    def locked(self) -> bool:
        """Tell whether a query holds the gate."""
        return self._held

    def forget(self, owner: str) -> None:
        """Forget the turns of a device that no longer shares the connection."""
        self._turns.pop(owner, None)

    @asynccontextmanager
    async def async_hold(
        self, priority: TapoKasaPriority, owner: str | None = None
    ) -> AsyncIterator[None]:
        """Hold the gate for the duration of the context, once its turn comes.

        With an owner, the query is a slow read of that device: it takes its
        turn among the slow reads of the other devices, and raises
        TapoKasaDroppedError when the turn does not come in time. A query
        cancelled or dropped while it waits leaves the queue, and hands the
        gate on when it was given the gate in the meantime.
        """
        try:
            await self._async_acquire(priority, owner)
        except TimeoutError as err:
            _LOGGER.debug("Slow read dropped, its turn coming too late")
            raise TapoKasaDroppedError from err
        try:
            yield
        finally:
            self._release()

    async def _async_acquire(
        self, priority: TapoKasaPriority, owner: str | None
    ) -> None:
        """Take the gate, after waiting for the turn of the query if it is held."""
        if self._held:
            waiter = _Waiter(
                priority=priority,
                order=next(self._order),
                owner=owner,
                future=asyncio.get_running_loop().create_future(),
            )
            self._waiters.append(waiter)
            try:
                async with asyncio.timeout(
                    None if owner is None else SLOW_READ_TIMEOUT
                ):
                    await waiter.future
            except asyncio.CancelledError, TimeoutError:
                if waiter in self._waiters:
                    self._waiters.remove(waiter)
                else:
                    self._release()
                raise
        else:
            self._held = True
        if owner is not None:
            self._turns[owner] = next(self._order)

    def _rank(self, waiter: _Waiter) -> tuple[int, int, int]:
        """Return the rank of a waiting query: the lowest is served first."""
        return (
            waiter.priority,
            -1 if waiter.owner is None else self._turns.get(waiter.owner, -1),
            waiter.order,
        )

    def _release(self) -> None:
        """Hand the gate to the first query still waiting, or free it."""
        if waiting := [waiter for waiter in self._waiters if not waiter.future.done()]:
            self._waiters.remove(waiter := min(waiting, key=self._rank))
            waiter.future.set_result(None)
        else:
            self._held = False


class TapoKasaProtocol:
    """Requests of one device connection, shared with the children it relays for.

    Every public operation is one logical query. It waits for its turn at the
    gate, then runs to its end, attempts and pauses included, before the next
    one starts.
    """

    def __init__(
        self,
        transport: TapoKasaTransport,
        dialect: TapoKasaDialect,
        *,
        pause: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        """Bind the layer to a transport and a dialect, without any traffic.

        The pause is the coroutine function that waits between two attempts.
        """
        self._transport = transport
        self._dialect = dialect
        self._rules = _RULES[dialect]
        self._pause = pause
        self._gate = TapoKasaGate()
        self._batching = _Fallback(subject="Batches")
        self._spreading = _Fallback(subject="Batches of relays to several children")
        self._inner: dict[str, _Fallback] = {}
        # Batches given up by the query holding the gate, each with a copy of
        # what was known of them before: taken back if the query fails,
        # logged once it succeeds.
        self._given_up: dict[_Fallback, _Fallback] = {}
        # Whether a lost session may be replaced to repeat a query: not while
        # a session opened that way has not served a query yet.
        self._renewable = True
        # Whether a query of the connection succeeded: a device that never
        # answered is not waited for once it refuses the connection.
        self._answered = False
        # Devices only expect 24 characters of Base64 that stay the same for
        # the life of a client.
        self._terminal = b64encode(token_bytes(16)).decode()

    @property
    def transport(self) -> TapoKasaTransport:
        """Return the transport the requests go through."""
        return self._transport

    @property
    def gate(self) -> TapoKasaGate:
        """Return the gate the queries of the connection wait for."""
        return self._gate

    @property
    def children_batching(self) -> bool | None:
        """Tell whether requests to several children share one batch.

        The value is None as long as no such batch was sent, and False while
        the parent gets one request per child after refusing one, until
        enough queries of children succeeded without a shared batch, whether
        each named one child or several, or enough time passed for the next
        query of several children to try again.
        """
        return self._spreading.state

    def forget(self, child_id: str) -> None:
        """Forget the batches relayed to a child that left its parent, and its turns."""
        self._inner.pop(child_id, None)
        self._gate.forget(child_id)

    def reset(self) -> None:
        """Forget the session, so that the next query opens a new one."""
        self._transport.reset()

    async def async_close(self) -> None:
        """Close the transport."""
        await self._transport.async_close()

    async def async_query(
        self,
        requests: Sequence[TapoKasaRequest],
        *,
        child_id: str | None = None,
        child_dialect: TapoKasaDialect | None = None,
        retries: int = DEFAULT_RETRIES,
        priority: TapoKasaPriority = TapoKasaPriority.STATE,
        timeout: float | None = None,
        write: bool | None = None,
        owner: str | None = None,
    ) -> list[JsonObject | TapoKasaDeviceError]:
        """Run several methods and return one outcome per request, in order.

        An outcome is the result of the method, empty when it returns no
        data, or the error the device answered for it. Only a failure of the
        query as a whole is raised, once the retries are used up when another
        attempt can help. With a child identifier the methods are relayed to
        that child of the device, whose dialect is the one of the device
        unless given. The priority orders the query at the gate, and a write
        is only sent again after the device refused it in a way that shows
        it ran nothing: for coming too soon, or for a session it no longer
        knows. A query is a write when write says so, or by default when it
        has the priority of writes. The time limit, in seconds, runs once
        the query holds the gate. With an owner, the query is a slow read of
        that device, which takes turns with the slow reads of the other
        devices of the connection and raises TapoKasaDroppedError, without
        any traffic, when its turn does not come in time.
        """
        if write is None:
            write = priority is TapoKasaPriority.WRITE
        target = self._target(child_id, child_dialect)
        return await self._async_run(
            partial(self._async_attempt, requests, target, write=write),
            retries=retries,
            priority=priority,
            timeout=timeout,
            relayed=target is not None,
            write=write,
            owner=owner,
        )

    async def async_call(
        self,
        method: str,
        params: JsonObject | None = None,
        *,
        child_id: str | None = None,
        child_dialect: TapoKasaDialect | None = None,
        retries: int = DEFAULT_RETRIES,
        priority: TapoKasaPriority = TapoKasaPriority.STATE,
        timeout: float | None = None,
        write: bool | None = None,
    ) -> JsonObject:
        """Run one method and return its result, raising the error it reports."""
        return _result(
            *await self.async_query(
                [TapoKasaRequest(method=method, params=params)],
                child_id=child_id,
                child_dialect=child_dialect,
                retries=retries,
                priority=priority,
                timeout=timeout,
                write=write,
            )
        )

    async def async_native(
        self,
        verb: str,
        payload: JsonObject,
        *,
        child_id: str | None = None,
        retries: int = DEFAULT_RETRIES,
        priority: TapoKasaPriority = TapoKasaPriority.STATE,
        timeout: float | None = None,
    ) -> JsonObject:
        """Run a get, set or do request of the camera dialect.

        The payload holds the modules that sit next to the verb in the
        request. The answer is returned without its error code. A get whose
        answer lacks or leaves empty a module it asked for is an error, as a
        device answers that way for a module it does not know.
        """
        target = self._target(child_id, None)
        return _result(
            await self._async_run(
                partial(self._async_native, verb, payload, target),
                retries=retries,
                priority=priority,
                timeout=timeout,
                relayed=target is not None,
                write=priority is TapoKasaPriority.WRITE,
            )
        )

    async def async_list(
        self,
        method: str,
        params: JsonObject,
        key: str,
        child_id: str | None = None,
        *,
        child_dialect: TapoKasaDialect | None = None,
        priority: TapoKasaPriority = TapoKasaPriority.STATE,
    ) -> TapoKasaChildList:
        """Return the list of paired devices a method serves in pages, whole or not.

        Pages are asked one after the other, under the result member named
        by key, until the announced total is reached, or without a total
        until a page comes shorter than the one before. Every page is read
        in the same query, whether the device takes batches or not. A first
        page the device refuses, or that cannot be read once the retries are
        used up, fails the query as a whole. Any fault after it, and any
        page that cannot belong to a list read in full, ends the list as
        incomplete with the entries read so far, which never number more
        than the devices a hub may pair nor take more room than so many
        devices take.
        """
        target = self._target(child_id, child_dialect)
        async with self._async_hold(priority):
            return await self._async_pages(method, params, key, target)

    async def async_query_children(
        self,
        requests: Mapping[str, TapoKasaRequest],
        *,
        priority: TapoKasaPriority,
        retries: int = DEFAULT_RETRIES,
        timeout: float | None = None,
    ) -> dict[str, JsonObject | TapoKasaDeviceError]:
        """Relay one method to each of several children and return their outcomes.

        The children are of the SMART dialect, whatever the dialect of the
        device. The requests are keyed by the identifier of their child, and so
        are the outcomes. They share one batch of the device, which pairs the
        answers by position, until the device refuses such a batch: each child
        then gets a request of its own for a while. The method only reads: a
        relay that brings nothing back for a child is sent again alone, and
        the query is attempted again like any read, whatever its priority.
        """
        return dict(
            zip(
                requests,
                await self._async_run(
                    partial(self._async_children, [*requests.items()]),
                    retries=retries,
                    priority=priority,
                    timeout=timeout,
                    relayed=True,
                    write=False,
                ),
                strict=True,
            )
        )

    def _target(
        self, child_id: str | None, dialect: TapoKasaDialect | None
    ) -> _Target | None:
        """Return the child a query is relayed to, None for the device itself."""
        return (
            None
            if child_id is None
            else _Target(child_id=child_id, dialect=dialect or self._dialect)
        )

    async def _async_run[T](
        self,
        attempt: Callable[[], Awaitable[T]],
        *,
        retries: int,
        priority: TapoKasaPriority,
        timeout: float | None,
        relayed: bool,
        write: bool,
        owner: str | None = None,
    ) -> T:
        """Run one logical query alone on the connection, attempt after attempt.

        The query waits for its turn at the gate, and its time limit runs
        from then on: once it runs out, the query fails with
        TapoKasaTimeoutError and the session stays.
        """
        async with self._async_hold(priority, owner):
            try:
                async with asyncio.timeout(timeout) as limit:
                    return await self._async_attempts(
                        attempt,
                        retries=retries,
                        write=write,
                        relayed=relayed,
                        deadline=limit.when(),
                    )
            # A request that runs out of time raises an error of the client,
            # which is also a TimeoutError: it goes through as it is.
            except TapoKasaError:
                raise
            except TimeoutError as err:
                raise TapoKasaTimeoutError from err

    @asynccontextmanager
    async def _async_hold(
        self, priority: TapoKasaPriority, owner: str | None = None
    ) -> AsyncIterator[None]:
        """Hold the gate for one logical query, and settle the batches it gave up.

        Batches a query gave up, of the device, of a child or shared by
        several children, are taken back when the query fails, is cancelled
        or runs out of time: its failure tells nothing about them, as a
        device or child out of reach fails batches and single requests
        alike. They are logged once the query succeeds, and only then.
        Batches refused by a code, by the device, by a child or by a parent
        for its children, are settled when refused instead, and stay given
        up whatever becomes of the query. A query without an owner holds the
        gate the way of any query, one with an owner as a slow read of that
        device.
        """
        async with self._gate.async_hold(priority, owner):
            try:
                yield
            except TapoKasaError, asyncio.CancelledError:
                for fallback, before in self._given_up.items():
                    fallback.restore(before)
                raise
            else:
                for fallback, before in self._given_up.items():
                    fallback.announce(before)
            finally:
                self._given_up.clear()

    async def _async_attempts[T](
        self,
        attempt: Callable[[], Awaitable[T]],
        *,
        retries: int,
        write: bool,
        relayed: bool,
        deadline: float | None = None,
    ) -> T:
        """Run the attempts of one query until one succeeds or none can help.

        A request refused for coming less than a second after the same one is
        sent again once, after a pause, on the same session: the device ran
        nothing. A write the device turned down for a session it no longer
        knows, which it ran nothing for either, is sent again once on a new
        session after the pause that lets the device drop the old one. Any other
        failure but a refused connection ends a write at once, as the device may
        have run it. A read whose connection broke, or that a device too busy to
        answer turned down, is tried again on the same session after a short
        pause that gives the device a moment. A read whose session is lost, or
        that ran out of time, is tried again on a new session after a longer
        pause, which lets the device drop the old one, except for a relayed read
        that ran out of time, whose parent was waiting for its child and keeps
        its session. The retries bound the attempts after the first one, the
        repeat of a request sent too soon apart.

        A connection the device refused to open is opened again after each of
        the growing pauses in turn, for a read and a write alike, once a query
        of the connection succeeded and as long as the pause ends before the
        deadline of the query: the time of the event loop its time limit runs
        out at, None without one. These attempts count apart from the retries,
        and once they are used up the refusal is raised.

        Any other failure ends the query at once, on a forgotten session since
        its state is unknown. A refusal of the credentials and a suspension of
        the logins are handed over to the transport first, so that no login
        follows them on the connection, and raised as the transport returns
        them: a suspension whose answer tells no duration with the seconds left
        and the code of the one the transport remembers.
        """
        left, early, resend = 0 if write else retries, True, write
        refused = iter(_REFUSED_PAUSES)
        while True:
            try:
                result = await attempt()
            except TapoKasaRateError:
                if not early:
                    raise
                early = False
                await self._pause(RETRY_PAUSE)
                continue
            except TapoKasaTimeoutError:
                if relayed or not await self._async_renewed(left):
                    raise
            except TapoKasaRetryableError as err:
                # A write the device did not run gets one attempt of its own.
                if resend and isinstance(err, TapoKasaSessionLostError):
                    left, resend = 1, False
                if not await self._async_renewed(left):
                    raise
            except TapoKasaRefusedError:
                if not (
                    self._answered
                    and (pause := next(refused, None)) is not None
                    and (
                        deadline is None
                        or asyncio.get_running_loop().time() + pause < deadline
                    )
                ):
                    raise
                _LOGGER.debug(
                    "Connection refused by the device, opened again in %s s", pause
                )
                await self._pause(pause)
                continue
            except TapoKasaConnectionError:
                if left <= 0:
                    raise
                await self._pause(CONNECTION_PAUSE)
            except TapoKasaAuthError as err:
                self._transport.reset()
                if (noted := self._transport.note_refusal(err)) is err:
                    raise
                raise noted from err
            except TapoKasaError:
                self._transport.reset()
                raise
            else:
                self._renewable = self._answered = True
                return result
            left -= 1
            _LOGGER.debug(
                "Query not completed by the device, %s attempts left", left + 1
            )

    async def _async_renewed(self, left: int) -> bool:
        """Forget the session, and tell whether a new one repeats the query.

        A new session repeats the query when attempts are left and no session
        opened to repeat a query is still waiting to serve one; it is then
        opened after the pause that lets the device drop the old one. A
        device whose sessions keep being lost so costs one new session per
        query at most, and the poll that fails waits for its next turn.
        """
        self._transport.reset()
        if left <= 0 or not self._renewable:
            return False
        self._renewable = False
        await self._pause(RETRY_PAUSE)
        return True

    def _stamp(self, request: JsonObject) -> JsonObject:
        """Return a request with the time and client identifier after its method."""
        return {
            "method": request["method"],
            "request_time_milis": round(time() * 1000),
            "terminal_uuid": self._terminal,
        } | request

    def _relayed(self, element: JsonObject) -> tuple[int, JsonObject]:
        """Return the code of a relay and the answer of the child it brought.

        The code is the one the parent gives the relay. A relay that brings
        no answer from the child has the code CODE_MISSING.
        """
        if code := _relay_code(element):
            return code, {}
        return (
            (0, answer)
            if (
                answer := as_object(
                    as_object(element.get("result")).get(self._rules.relay_member)
                )
            )
            else (CODE_MISSING, {})
        )

    def _timely_relayed(self, element: JsonObject) -> tuple[int, JsonObject]:
        """Return the code of a relay of a read and its answer, unless it came too soon.

        A relay the parent refused for coming less than a second after the
        same one is raised as a failure of the query, which is then sent
        again once after a pause.
        """
        _timely((relayed := self._relayed(element))[0], self._rules.relay_method)
        return relayed

    async def _async_spread(
        self, pairs: Sequence[tuple[str, JsonObject]], *, write: bool = False
    ) -> tuple[int, list[JsonObject | None]]:
        """Send relays to children in one batch and return its code and elements.

        A code of the parent that can only tell a lost session, refused
        credentials or a request sent too soon is raised, except a request
        sent too soon in a write, which is returned: such a write is not sent
        again, since the parent may have run any of its relays, whereas a
        lost session tells that it ran none of them. Any other code at the
        top of the batch is returned, with no element.
        Among them are the codes that count as a lost session at the top of
        a batch of the parent's own methods but also tell a method it does
        not have, since a parent that does not take relays in a batch
        refuses the batch with them, and the codes of a suspension, the
        verdict of the parent on the relays as at the top of one relay.

        The elements that can answer a relay, objects that name the relay
        method or no method, are paired with the relays by position, since
        nothing else tells them apart: an answer that holds another number of
        them than relays pairs none, as which relay each one answers is then
        unknown, and so does one in which an element proves to answer
        another relay than the one at its position. A relay paired with no
        element gets None.
        """
        rules = self._rules
        request = {
            "method": METHOD_BATCH,
            "params": {
                "requests": [
                    {
                        "method": rules.relay_method,
                        "params": rules.relay_params(child_id, relayed),
                    }
                    for child_id, relayed in pairs
                ]
            },
        }
        answer = await self._transport.async_send(
            self._stamp(request) if rules.relay_stamped else request
        )
        code = _code(answer, bare=rules.bare_success)
        if not write or code not in RATE_CODES:
            _guard(answer, code, METHOD_BATCH, relay=True)
        elements = [
            element
            for element in as_objects(as_object(answer.get("result")).get("responses"))
            if element.get("method", rules.relay_method) == rules.relay_method
        ]
        return code, (
            [None] * len(pairs)
            if code or len(elements) != len(pairs) or self._misplaced(pairs, elements)
            else [*elements]
        )

    def _misplaced(
        self, pairs: Sequence[tuple[str, JsonObject]], elements: Sequence[JsonObject]
    ) -> bool:
        """Tell whether an element paired by position proves to answer another relay.

        Only the identity read of a SMART child names the device that
        answers it, so an element whose answer names a device must answer
        the identity read of the child its relay addresses. The answers of
        the other reads name nothing: when several relays hold none of them,
        their order is taken on trust, as nothing on the wire can check it.
        """
        return len(pairs) > 1 and any(
            isinstance(
                named := as_object(self._relayed(element)[1].get("result")).get(
                    "device_id"
                ),
                str,
            )
            and (named != child_id or request.get("method") != _IDENTITY_METHOD)
            for (child_id, request), element in zip(pairs, elements, strict=True)
        )

    async def _async_relay(
        self, child_id: str, request: JsonObject
    ) -> tuple[int, JsonObject]:
        """Relay one request to a child and return the code of the relay and the answer.

        The answer is the one of the child, empty when the code is not 0. A
        code of the parent that puts its own session in question is raised,
        and so is a relay refused for coming too soon. A batch of the parent
        that brings no answer for the relay cannot be read.
        """
        rules = self._rules
        if rules.relay_batched:
            code, (element,) = await self._async_spread([(child_id, request)])
            if code:
                return code, {}
            if element is None:
                raise TapoKasaResponseError
            return self._timely_relayed(element)
        relay = {
            "method": rules.relay_method,
            "params": rules.relay_params(child_id, request),
        }
        answer = await self._transport.async_send(
            self._stamp(relay) if rules.relay_stamped else relay
        )
        _guard(answer, _code(answer), rules.relay_method, relay=True)
        return self._timely_relayed(answer)

    async def _async_elements(
        self, pairs: Sequence[tuple[str, TapoKasaRequest]]
    ) -> tuple[int, list[JsonObject | None]]:
        """Relay several reads in one batch and return its code and elements.

        The code is the one at the top of the batch, 0 when the parent took
        it. An element is None when the batch brought nothing usable for its
        relay, the whole batch being refused included.
        """
        return await self._async_spread(
            [(child_id, _relayed_request(request)) for child_id, request in pairs]
        )

    async def _async_spread_write(
        self, pairs: Sequence[tuple[str, TapoKasaRequest]]
    ) -> list[_Outcome]:
        """Send the relays of a write in one batch and return their outcomes.

        The children are of the SMART dialect. A batch the parent refuses at
        its top with a code that can only tell a lost session ran none of
        its relays: that refusal is raised, and the query sends the batch
        once more on a new session. Nothing of the batch is sent again on
        any other answer, since the parent may have run any relay it holds:
        a batch refused as a whole otherwise, for coming too soon included,
        gives its refusal to every method, a relay the parent refused, for
        coming too soon as well, gives its refusal to its method, and a batch
        whose elements cannot be paired with the relays gives each method
        CODE_NOT_QUERIED.
        """
        code, elements = await self._async_spread(
            [(child_id, _relayed_request(request)) for child_id, request in pairs],
            write=True,
        )
        return [
            refusal(code, request.method, relayed=True)
            if code
            else TapoKasaDeviceError(code=CODE_NOT_QUERIED, method=request.method)
            if element is None
            else _relayed_outcome(
                self._relayed(element), request.method, relayed_codes=True, write=True
            )
            for (_, request), element in zip(pairs, elements, strict=True)
        ]

    async def _async_relayed_outcomes(
        self,
        pairs: Sequence[tuple[str, TapoKasaRequest]],
        elements: Sequence[JsonObject | None],
        *,
        write: bool,
    ) -> list[_Outcome]:
        """Return the outcome of each relay of a batch, relaying alone the unanswered.

        The children are of the SMART dialect, and the relays left without
        an element are those of reads, or the single relay of a query. Every
        element of the batch is read before any relay goes alone, so that a
        relay the parent refused for coming too soon fails the query without
        further traffic.
        """
        found = [
            None if element is None else self._timely_relayed(element)
            for element in elements
        ]
        outcomes = list[_Outcome]()
        for (child_id, request), relayed in zip(pairs, found, strict=True):
            outcomes.append(
                _relayed_outcome(
                    relayed
                    if relayed is not None
                    else await self._async_relay(child_id, _relayed_request(request)),
                    request.method,
                    relayed_codes=True,
                    write=write,
                )
            )
        return outcomes

    async def _async_single(
        self,
        request: TapoKasaRequest,
        target: _Target | None,
        *,
        guarded: bool,
        write: bool,
    ) -> _Outcome:
        """Send one method alone and return its outcome.

        With guarded, the code at the top of the answer of the device itself
        is checked for a failure of the query as a whole. A relay the parent
        refuses gives its refusal as the outcome of the method.
        """
        if target is None:
            answer = await self._transport.async_send(
                self._stamp(_named(request.method, request.params))
            )
            bare = self._rules.bare_success
            if guarded:
                _guard(answer, _code(answer, bare=bare), request.method)
            return _outcome(answer, request.method, write=write, bare=bare)
        return _relayed_outcome(
            await self._async_relay(target.child_id, _relayed_request(request)),
            request.method,
            relayed_codes=target.rules.relayed_codes,
            write=write,
        )

    def _give_up(self, fallback: _Fallback, *, kept: bool = False) -> None:
        """Give batches up for a while, keeping what was known of them before the query.

        A give-up that is kept, that of batches refused by a code, is settled
        at once instead, logged and never taken back, whatever becomes of
        the query: the device answered, and the methods then sent one by one
        take longer than one batch, which alone may make the query run out
        of time.
        """
        self._given_up.setdefault(fallback, replace(fallback))
        fallback.refused()
        if kept:
            fallback.announce(self._given_up.pop(fallback))

    def _unbatch(self, *, kept: bool) -> bool:
        """Give batches up for a while where the dialect allows it, and tell if so.

        The give-up is kept for batches refused by a code.
        """
        if fallback := self._rules.batch_fallback:
            self._give_up(self._batching, kept=kept)
        return fallback

    def _inner_fallback(self, child_id: str) -> _Fallback:
        """Return the batches relayed to a child, created at the first query."""
        if (fallback := self._inner.get(child_id)) is None:
            fallback = self._inner[child_id] = _Fallback(
                subject="Batches relayed to a child"
            )
        return fallback

    @staticmethod
    def _batches(
        requests: Sequence[TapoKasaRequest], rules: _Rules, batched: bool
    ) -> list[dict[str, int]]:
        """Spread the methods of a query over batches, as method -> position.

        A method goes to the first batch that has room and does not hold the
        same method yet. Methods that always travel alone are left out, and
        there is no batch at all while batches are given up, nor for a query
        of one method in a dialect that sends it alone.
        """
        size, batches = rules.batch_size if batched else 1, list[dict[str, int]]()
        if size == 1 or (len(requests) == 1 and not rules.batch_single):
            return batches
        for index, request in enumerate(requests):
            if (method := request.method) in _UNBATCHED:
                continue
            # A batch never grows beyond the limit, so one that differs from
            # it has room, and so has any batch when there is no limit.
            if (
                batch := next(
                    (
                        open_batch
                        for open_batch in batches
                        if method not in open_batch and len(open_batch) != size
                    ),
                    None,
                )
            ) is None:
                batches.append(batch := {})
            batch[method] = index
        return batches

    async def _async_batch(
        self,
        requests: Sequence[TapoKasaRequest],
        batch: dict[str, int],
        target: _Target | None,
        fallback: _Fallback,
        *,
        write: bool,
    ) -> tuple[dict[int, _Outcome], bool]:
        """Send a batch and return its outcomes by position and whether it was taken.

        Answers are paired by the method they name; the ones that name no
        method of the batch are ignored. A batch the device itself refuses
        fails the query, unless it failed to run as a whole, or could not be
        read where the dialect gives batches up for a while: the device ran
        none of its methods, which are then left to be sent alone on the
        session its answer proved. A relayed batch refused as a whole gives
        every method that refusal as its outcome, except a batch the child
        does not understand, whose methods are left to be sent alone while
        batches to that child are given up for a while where its dialect
        allows it, as they are after a batch the child takes without
        answering any of its methods. Where its dialect allows it, a child
        that answers a batch without any code, or of which the parent brings
        nothing back, did not understand the batch either: it is given up
        the same way, the methods of a read are left to be sent alone once,
        and those of a write are taken as unanswered, as nothing tells that
        the child ran none of them. A batch the parent refuses to relay,
        as camera hubs do for a child they relay single requests to, gives
        batches to that child up for a while as well: the methods of a read
        are left to be sent alone, while those of a write get the refusal,
        since nothing of a write is sent alone after its batch. The methods a
        batch taken without any refusal leaves unanswered are left to be
        sent alone as well, except in a write: the device may have run
        them, so each gets CODE_NOT_QUERIED as its outcome instead. Batches
        given up by a code, of the device, of the child or of the parent,
        stay given up whatever becomes of the query; those given up for a
        batch left without an answer, or answered without any code or
        without anything, are taken back if the query fails.

        The flag returned tells whether the batch was answered without a
        failure of the batch as a whole, which alone puts batches back in
        use, unless it gave them up as above. A batch the device failed to
        run, a relay the parent refused and a batch the child answered with
        a code alone fail as a whole for reasons of their own, and tell
        nothing of whether batches go through.
        """
        params = {
            "requests": [
                _named(requests[index].method, requests[index].params)
                for index in batch.values()
            ]
        }
        if target is None:
            try:
                answer = await self._transport.async_send(
                    self._stamp(_named(METHOD_BATCH, params))
                )
            except TapoKasaTimeoutError:
                # A device reached directly that stays silent on a batch may
                # only be unable to answer this combination of methods.
                self._unbatch(kept=False)
                raise
            if code := _guard(
                answer,
                _code(answer, bare=self._rules.bare_success),
                METHOD_BATCH,
                batch=True,
            ):
                if code == _CODE_BATCH_FAILED or (
                    code in _NO_BATCH_CODES and self._unbatch(kept=True)
                ):
                    return {}, False
                raise refusal(code, METHOD_BATCH)
        else:
            code, answer = await self._async_relay(
                target.child_id, {"method": METHOD_BATCH, "params": params}
            )
            # A child whose dialect gives batches up may answer a batch it
            # does not understand with nothing at all, and its parent then
            # brings nothing back: that relay is read below as an empty
            # answer of the child, not as a refusal.
            if code and (code != CODE_MISSING or not target.rules.batch_fallback):
                if code in self._rules.relay_unbatched:
                    self._give_up(fallback, kept=True)
                    if not write:
                        return {}, False
                return {
                    index: refusal(code, method, relayed=True)
                    for method, index in batch.items()
                }, False
        relayed = target is not None and target.rules.relayed_codes
        outcomes = {
            index: _outcome(response, method, relayed=relayed, write=write)
            for response in as_objects(as_object(answer.get("result")).get("responses"))
            if isinstance(method := response.get("method"), str)
            and (index := batch.get(method)) is not None
        }
        # The code of a device reached directly was read above, and only a
        # success goes on: its answer has nothing more to tell.
        if not outcomes and target is not None:
            # A child whose dialect gives batches up may also leave the code
            # out of its answer to a batch it does not understand.
            if (code := _code(answer, bare=target.rules.batch_fallback)) and (
                code not in _INNER_REFUSAL_CODES
            ):
                return {
                    index: refusal(code, method, relayed=relayed)
                    for method, index in batch.items()
                }, False
            if target.rules.batch_fallback:
                self._give_up(fallback, kept=bool(code))
            if code:
                return {}, False
        return (
            outcomes
            | {
                index: TapoKasaDeviceError(code=CODE_NOT_QUERIED, method=method)
                for method, index in batch.items()
                if index not in outcomes
            }
            if write
            else outcomes
        ), True

    async def _async_attempt(
        self,
        requests: Sequence[TapoKasaRequest],
        target: _Target | None,
        *,
        write: bool,
    ) -> list[_Outcome]:
        """Send the methods of a query once and return their outcomes, in order.

        Whatever the batches left unanswered is sent alone, unless the device
        may have run it in a write, which is never sent twice. The code at the
        top of such an answer is the code of the method. After a batch, which
        proved the session, it means nothing more. Without one, a code that
        can only tell a lost session or refused credentials fails the query
        of a device reached directly, as nothing else would renew the session
        of a device that takes its methods one by one. The methods of a child
        that gets one relay per method go in one batch of its parent, whose
        unanswered relays a write never sends again either: the query sends
        the batch of a write of several methods again only when the parent
        refuses it at its top with a code that can only tell a lost session,
        which tells that it ran none of it, and never after any other
        answer. A batch that gives batches up leaves the methods of the next
        ones to be sent alone as well, so that one query counts one refusal.
        A query with a batch taken and none that gave batches up clears the
        refusals counted before; one whose batches all failed as a whole
        without giving batches up leaves them as they were.
        """
        if target is not None and target.dialect in self._rules.relay_spread:
            pairs = [(target.child_id, request) for request in requests]
            if len(pairs) == 1:
                return await self._async_relayed_outcomes(pairs, [None], write=write)
            if write:
                return await self._async_spread_write(pairs)
            return await self._async_relayed_outcomes(
                pairs, (await self._async_elements(pairs))[1], write=False
            )
        rules, fallback = (
            (self._rules, self._batching)
            if target is None
            else (target.rules, self._inner_fallback(target.child_id))
        )
        batched, outcomes, taken = fallback.preferred(), dict[int, _Outcome](), False
        for batch in (batches := self._batches(requests, rules, batched)):
            if not fallback.preferred():
                break
            found, ran = await self._async_batch(
                requests, batch, target, fallback, write=write
            )
            outcomes |= found
            taken |= ran
        for index, request in enumerate(requests):
            if index not in outcomes:
                outcomes[index] = await self._async_single(
                    request, target, guarded=not batches, write=write
                )
        if not batched:
            fallback.succeeded()
        elif taken and fallback.preferred():
            fallback.worked()
        return [outcomes[index] for index in range(len(requests))]

    async def _async_children(
        self, pairs: Sequence[tuple[str, TapoKasaRequest]]
    ) -> list[_Outcome]:
        """Relay one method to each of several children once, and return the outcomes.

        The relays share batches of the size the dialect allows. A batch the
        parent refuses as a whole, with any code that does not tell a lost
        session, an element it refuses as a relay inside a batch, and an
        answer whose elements cannot be paired with the relays give batches
        up for a while, from that batch on: the relays left without an
        answer are sent alone, as are all of them while batches are given
        up. A refusal by a code is the answer of a parent within reach, kept
        even when the query fails later on: one request per child takes
        longer than a shared batch, and may outlast the time limit of the
        query for that reason alone. A query without a shared batch, of one
        child or of several, counts towards trying batches again.
        """
        elements = list[JsonObject | None]()
        if spread := len(pairs) > 1 and self._spreading.preferred():
            size = self._rules.batch_size or len(pairs)
            for start in range(0, len(pairs), size):
                code, found = await self._async_elements(pairs[start : start + size])
                elements += [
                    None
                    if element is None or _relay_code(element) in _ELEMENT_REFUSAL_CODES
                    else element
                    for element in found
                ]
                if None in elements:
                    # The elements of a batch are paired with its relays all
                    # or none, so that a batch with every element paired that
                    # still leaves a relay unanswered had it refused by code.
                    self._give_up(self._spreading, kept=bool(code) or None not in found)
                    break
            else:
                self._spreading.worked()
        outcomes = await self._async_relayed_outcomes(
            pairs, elements + [None] * (len(pairs) - len(elements)), write=False
        )
        if not spread:
            self._spreading.succeeded()
        return outcomes

    async def _async_native(
        self, verb: str, payload: JsonObject, target: _Target | None
    ) -> _Outcome:
        """Send one native request once and return its outcome.

        Native requests are those of cameras, whose answers read with the codes
        of a camera reached directly, relayed or not; a refusal of the relay
        itself reads like any relay refusal. The answer of a camera reached
        directly may leave its code out when it succeeds, not one a parent
        relays.
        """
        request = {"method": verb, **payload}
        if target is None:
            answer = await self._transport.async_send(request)
            code = _guard(answer, _code(answer, bare=self._rules.bare_success), verb)
        else:
            relay_code, answer = await self._async_relay(target.child_id, request)
            if relay_code:
                return refusal(relay_code, verb, relayed=True)
            code = _code(answer)
        if code:
            return refusal(code, verb)
        if verb == "get" and not all(map(answer.get, payload)):
            return TapoKasaDeviceError(code=CODE_NOT_QUERIED, method=verb)
        return {key: value for key, value in answer.items() if key != KEY_ERROR_CODE}

    async def _async_page(
        self,
        request: TapoKasaRequest,
        target: _Target | None,
        *,
        first: bool,
    ) -> JsonObject | None:
        """Read one page of a list and return its result, None when it failed.

        The first page is read with the retries of any query and its failure
        is raised. A later page gets a single attempt, since the list is read
        again at the next poll: its failure only ends the list, unless the
        credentials are refused.
        """
        attempts = partial(
            self._async_attempts,
            partial(self._async_attempt, [request], target, write=False),
            write=False,
            relayed=target is not None,
        )
        if first:
            (outcome,) = await attempts(retries=DEFAULT_RETRIES)
            return _result(outcome)
        try:
            (outcome,) = await attempts(retries=0)
        except TapoKasaAuthError:
            raise
        except TapoKasaConnectionError, TapoKasaResponseError, TapoKasaDeviceError:
            return None
        return None if isinstance(outcome, TapoKasaDeviceError) else outcome

    async def _async_pages(
        self, method: str, params: JsonObject, key: str, target: _Target | None
    ) -> TapoKasaChildList:
        """Read the pages of a list once the gate is held, and return the list.

        A page that starts elsewhere than asked comes from a device that
        ignores the index, and a page without its list from a device that
        tells nothing, whatever total it announces: either ends the list,
        which is incomplete, without asking for another page. So does a
        page that takes the list, or the total it announces, beyond the most
        devices a hub pairs, or the size of the list, its pages counted in
        compact JSON, beyond what so many devices take, before any of its
        entries is kept. A later page that announces another total than the
        first page, or none where the first one did, tells that the list
        changed while it was read: its entries are kept, but entries may
        have moved between pages unread, so the list ends there, incomplete,
        even when the entries served reach the new total.
        """
        rules = self._rules if target is None else target.rules
        entries, ids = list[JsonObject](), set[str]()
        served, size, previous, announced = 0, 0, None, None
        for page in range(_MAX_PAGES):
            outcome = await self._async_page(
                TapoKasaRequest(method=method, params=rules.page(params, served)),
                target,
                first=not page,
            )
            if (
                outcome is None
                or outcome.get("start_index", served) != served
                or not isinstance(items := outcome.get(key), list)
            ):
                break
            total = outcome.get("sum")
            if served + len(items) > MAX_CHILDREN or (
                type(total) is int and total > MAX_CHILDREN
            ):
                _LOGGER.debug("List of %s longer than any hub pairs", method)
                break
            if (size := size + len(encode_json({key: items}))) > _MAX_LIST_SIZE:
                _LOGGER.debug("List of %s larger than any hub sends", method)
                break
            sound = collect_entries(items, entries, ids)
            served += len(items)
            if page and total != announced:
                _LOGGER.debug("Total of the list of %s changed between pages", method)
                break
            ended = not items or (previous is not None and len(items) < previous)
            if total is None:
                if ended:
                    return answered_list(method, entries, complete=sound)
            elif as_integer(total, 0) is None:
                break
            elif served >= total:
                return answered_list(
                    method, entries, complete=sound and served == total
                )
            elif ended:
                break
            if not sound:
                break
            previous, announced = len(items), total
        return answered_list(method, entries, complete=False)
