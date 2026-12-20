"""Request layer of the Tapo / Kasa client.

The layer turns the methods a caller wants to run into the requests a device
understands, sends them through a transport and gives back one outcome per
method. A logical query, whatever the number of requests it takes on the
wire, runs alone on the connection: a lock keeps the queries of a device and
of the children it relays for from interleaving.

Two dialects share one procedure. Their differences, such as the size of a
batch, the way a single method travels and the request that relays to a
child, are held in one table of rules per dialect. Methods are grouped in
batches in which a method name appears once, so that each answer is paired
with its request by name, whatever order the device answers in. A method the
device leaves unanswered is sent again alone, and a device that proves unable
to take batches is asked method by method where its dialect allows it.

Failures have two levels. A method the device refuses is an outcome of the
query: its error is returned in place of its result and the session is left
alone. A failure of the query as a whole is raised: the device cannot be
reached, its answer cannot be used, or the code at the top of an answer says
the session is lost or the credentials are refused. Such a query is attempted
again when another attempt can help, on a new session where the session is
in doubt.

A request for a child travels inside a request to its parent. A failure the
parent reports for the relay itself, such as a child it cannot reach, becomes
the error of every method relayed in that request and never puts the session
of the parent in question.
"""

import asyncio
from base64 import b64encode
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass
from functools import partial
from itertools import islice
import logging
from secrets import token_bytes
from time import time
from typing import Final

from .const import (
    AUTH_CODES,
    CODE_JSON_DECODE_FAILED,
    CODE_MISSING,
    CODE_NOT_QUERIED,
    DEFAULT_RETRIES,
    KEY_ERROR_CODE,
    METHOD_BATCH,
    RETRY_PAUSE,
    RETRYABLE_CODES,
    SESSION_CODES,
)
from .errors import (
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaRetryableError,
    TapoKasaTimeoutError,
)
from .models import JsonObject, TapoKasaDialect, TapoKasaRequest, as_object
from .transport import TapoKasaTransport

_LOGGER = logging.getLogger(__name__)

# Methods some devices answer without naming them. Such an answer cannot be
# paired with its request inside a batch, so these methods always travel alone.
_UNBATCHED: Final = frozenset({"connectAp", "getConnectStatus", "scanApList"})

# Codes at the top of a refused batch which tell that the device could not
# read the batch at all, rather than that one of its methods failed.
_NO_BATCH_CODES: Final = frozenset({CODE_JSON_DECODE_FAILED, CODE_MISSING})

# Most pages read for one list. No device holds a list that long: the limit
# only stops a device that keeps announcing more elements than it serves.
_MAX_PAGES: Final = 50

# Outcome of one method: its result, or the error the device answered.
type _Outcome = JsonObject | TapoKasaDeviceError


def _objects(value: object) -> Iterator[JsonObject]:
    """Iterate over the JSON objects of a JSON array, nothing for anything else."""
    return (
        (item for item in value if isinstance(item, dict))
        if isinstance(value, list)
        else iter(())
    )


def _named(method: str, params: JsonObject | None) -> JsonObject:
    """Return the request of a method, without parameters when it has none.

    Devices expect absent parameters to be left out rather than sent empty.
    """
    return {"method": method} | ({"params": params} if params else {})


def _code(answer: JsonObject, *, native: bool = False) -> int:
    """Return the error code of an answer, 0 for a success.

    An answer without a code is a success when it carries a result, and in
    any case for a native request, as some devices leave the code out there.
    Any other missing or non-integer code is reported as CODE_MISSING.
    """
    return (
        code
        if type(
            code := answer.get(
                KEY_ERROR_CODE, 0 if native or "result" in answer else None
            )
        )
        is int
        else CODE_MISSING
    )


def _guard(code: int, method: str) -> int:
    """Return a code read at the top of an answer of the device itself.

    A code telling that the session is lost or the credentials are refused
    concerns the query as a whole and is raised instead. Some retryable codes
    are also what a device answers for a method it does not have: they only
    count at the top of a batch, which no device lacks, so that a method a
    device refuses never costs new sessions and further attempts.
    """
    if code in (RETRYABLE_CODES if method == METHOD_BATCH else SESSION_CODES):
        raise TapoKasaRetryableError(code=code, method=method)
    if code in AUTH_CODES:
        raise TapoKasaAuthError(code=code, method=method)
    return code


def _outcome(answer: JsonObject, method: str) -> _Outcome:
    """Return the result of a method from its answer, or the error it reports.

    A success without data, usual for a write, gives an empty result.
    """
    return (
        TapoKasaDeviceError(code=code, method=method)
        if (code := _code(answer))
        else as_object(answer.get("result"))
    )


def _result[T](outcome: T | TapoKasaDeviceError) -> T:
    """Return an outcome that is a result, and raise one that is an error."""
    if isinstance(outcome, TapoKasaDeviceError):
        raise outcome
    return outcome


def _same(answer: JsonObject) -> JsonObject:
    """Return the answer of a parent, which itself speaks for its relay."""
    return answer


def _first_response(answer: JsonObject) -> JsonObject:
    """Return the first element of a batch answer, empty when there is none."""
    return next(_objects(as_object(answer.get("result")).get("responses")), {})


def _smart_relay(child_id: str, request: JsonObject) -> JsonObject:
    """Return the method of a parent that relays a request to one child."""
    return {
        "method": "control_child",
        "params": {"device_id": child_id, "requestData": request},
    }


def _camera_relay(child_id: str, request: JsonObject) -> JsonObject:
    """Return the batch of a parent that relays a request to one child."""
    return {
        "method": METHOD_BATCH,
        "params": {
            "requests": [
                {
                    "method": "controlChild",
                    "params": {
                        "childControl": {"device_id": child_id, "request_data": request}
                    },
                }
            ]
        },
    }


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


@dataclass(frozen=True, slots=True, kw_only=True)
class _Rules:
    """What sets a dialect apart in the procedure the dialects share."""

    # Most methods carried by one batch, None when the devices set no limit.
    batch_size: int | None
    # Whether a query of one method still travels in a batch.
    batch_single: bool
    # Whether batches are given up for a device that proves unable to take
    # them, each method then travelling alone.
    batch_fallback: bool
    # Builder of the request to a parent that relays a request to a child.
    relay: Callable[[str, JsonObject], JsonObject]
    # Whether the relaying request carries the time and client identifier.
    relay_stamped: bool
    # Finder of the part of the answer of a parent that speaks for the relay.
    relay_element: Callable[[JsonObject], JsonObject]
    # Member of the result of that part which holds the answer of the child.
    relay_member: str
    # Builder of the parameters asking for a list from a given element on.
    page: Callable[[JsonObject, int], JsonObject]


# Rules of each dialect.
_RULES: Final = {
    TapoKasaDialect.CAMERA: _Rules(
        batch_size=None,
        batch_single=True,
        batch_fallback=False,
        relay=_camera_relay,
        relay_stamped=False,
        relay_element=_first_response,
        relay_member="response_data",
        page=_camera_page,
    ),
    TapoKasaDialect.SMART: _Rules(
        batch_size=5,
        batch_single=False,
        batch_fallback=True,
        relay=_smart_relay,
        relay_stamped=True,
        relay_element=_same,
        relay_member="responseData",
        page=_smart_page,
    ),
}


class TapoKasaProtocol:
    """Requests of one device connection, shared with the children it relays for.

    Every public operation is one logical query. It waits for the query in
    progress, then runs to its end, attempts and pauses included, before the
    next one starts.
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
        self._rules = _RULES[dialect]
        self._pause = pause
        self._lock = asyncio.Lock()
        self._batch_size = self._rules.batch_size
        # Devices only expect 24 characters of Base64 that stay the same for
        # the life of a client.
        self._terminal = b64encode(token_bytes(16)).decode()

    @property
    def transport(self) -> TapoKasaTransport:
        """Return the transport the requests go through."""
        return self._transport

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
        retries: int = DEFAULT_RETRIES,
    ) -> list[JsonObject | TapoKasaDeviceError]:
        """Run several methods and return one outcome per request, in order.

        An outcome is the result of the method, empty when it returns no
        data, or the error the device answered for it. Only a failure of the
        query as a whole is raised, once the retries are used up when another
        attempt can help. With a child identifier the methods are relayed to
        that child of the device.
        """
        return await self._async_run(
            partial(self._async_attempt, requests, child_id), retries
        )

    async def async_call(
        self,
        method: str,
        params: JsonObject | None = None,
        *,
        child_id: str | None = None,
        retries: int = DEFAULT_RETRIES,
    ) -> JsonObject:
        """Run one method and return its result, raising the error it reports."""
        return _result(
            *await self.async_query(
                [TapoKasaRequest(method=method, params=params)],
                child_id=child_id,
                retries=retries,
            )
        )

    async def async_native(
        self,
        verb: str,
        payload: JsonObject,
        *,
        child_id: str | None = None,
        retries: int = DEFAULT_RETRIES,
    ) -> JsonObject:
        """Run a get, set or do request of the camera dialect.

        The payload holds the modules that sit next to the verb in the
        request. The answer is returned without its error code. A get whose
        answer lacks or leaves empty a module it asked for is an error, as a
        device answers that way for a module it does not know.
        """
        return _result(
            await self._async_run(
                partial(self._async_native, verb, payload, child_id), retries
            )
        )

    async def async_list(
        self,
        method: str,
        params: JsonObject,
        key: str,
        *,
        child_id: str | None = None,
    ) -> list[JsonObject]:
        """Return the whole list a method serves in pages under a result member.

        Pages are asked one after the other until the announced total is
        reached. The list is returned as far as it got when the device serves
        an empty page or never reaches the total it announces.
        """
        return _result(
            await self._async_run(
                partial(self._async_pages, method, params, key, child_id)
            )
        )

    async def _async_run[T](
        self, attempt: Callable[[], Awaitable[T]], retries: int = DEFAULT_RETRIES
    ) -> T:
        """Run one logical query alone on the connection, attempt after attempt.

        A broken connection is tried again at once on the same session. A
        timeout and a lost session are tried again on a new session after a
        pause, which lets the device drop the old one. Any other failure
        ends the query at once, on a forgotten session since its state is
        unknown. A query that fails keeps the way batches were sent before
        it: its failure tells nothing about them.
        """
        async with self._lock:
            batch_size, left = self._batch_size, retries
            try:
                while True:
                    try:
                        return await attempt()
                    except TapoKasaTimeoutError, TapoKasaRetryableError:
                        self._transport.reset()
                        if left <= 0:
                            raise
                        await self._pause(RETRY_PAUSE)
                    except TapoKasaConnectionError:
                        if left <= 0:
                            raise
                    except TapoKasaError:
                        self._transport.reset()
                        raise
                    left -= 1
                    _LOGGER.debug(
                        "Query not completed by the device, %s attempts left", left + 1
                    )
            except TapoKasaError:
                self._batch_size = batch_size
                raise

    def _stamp(self, request: JsonObject) -> JsonObject:
        """Return a request with the time and client identifier after its method."""
        return {
            "method": request["method"],
            "request_time_milis": round(time() * 1000),
            "terminal_uuid": self._terminal,
        } | request

    async def _async_relay(self, child_id: str, request: JsonObject) -> JsonObject:
        """Send a request to a child through its parent and return its answer.

        A code of the parent that puts its own session in question is raised.
        Any other failure of the relay is returned as an answer made of that
        code alone, which the caller reads like a refusal by the child. So is
        a relay that brings nothing back from the child.
        """
        rules = self._rules
        relay = rules.relay(child_id, request)
        answer = await self._transport.async_send(
            self._stamp(relay) if rules.relay_stamped else relay
        )
        if (code := _guard(_code(answer), relay["method"])) or (
            code := _code(element := rules.relay_element(answer))
        ):
            return {KEY_ERROR_CODE: code}
        return as_object(as_object(element.get("result")).get(rules.relay_member)) or {
            KEY_ERROR_CODE: CODE_MISSING
        }

    async def _async_named(
        self, method: str, params: JsonObject | None, child_id: str | None
    ) -> JsonObject:
        """Send one method, or one batch, and return its answer.

        A relayed request always carries its parameters, null when it has
        none, as parents expect.
        """
        if child_id is None:
            return await self._transport.async_send(self._stamp(_named(method, params)))
        return await self._async_relay(child_id, {"method": method, "params": params})

    def _unbatch(self) -> bool:
        """Give up batches where the dialect allows it, and tell whether it does."""
        if fallback := self._rules.batch_fallback:
            self._batch_size = 1
        return fallback

    def _batches(self, requests: Sequence[TapoKasaRequest]) -> list[dict[str, int]]:
        """Spread the methods of a query over batches, as method -> position.

        A method goes to the first batch that has room and does not hold the
        same method yet. Methods that always travel alone are left out, and
        there is no batch at all once batches are given up, nor for a query
        of one method in a dialect that sends it alone.
        """
        size, batches = self._batch_size, list[dict[str, int]]()
        if size == 1 or (len(requests) == 1 and not self._rules.batch_single):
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
        child_id: str | None,
    ) -> dict[int, _Outcome]:
        """Send one batch and return the outcomes it brings, by position.

        Answers are paired by the method they name; the ones that name no
        method of the batch are ignored. A batch the device itself refuses
        fails the query. A relayed batch refused as a whole gives every
        method that refusal as its outcome.
        """
        try:
            answer = await self._async_named(
                METHOD_BATCH,
                {
                    "requests": [
                        _named(requests[index].method, requests[index].params)
                        for index in batch.values()
                    ]
                },
                child_id,
            )
        except TapoKasaTimeoutError:
            # A device reached directly that stays silent on a batch may only
            # be unable to answer this combination of methods.
            if child_id is None:
                self._unbatch()
            raise
        if child_id is None and (code := _guard(_code(answer), METHOD_BATCH)):
            raise (
                TapoKasaRetryableError
                if code in _NO_BATCH_CODES and self._unbatch()
                else TapoKasaDeviceError
            )(code=code, method=METHOD_BATCH)
        return {
            index: _outcome(response, method)
            for response in _objects(as_object(answer.get("result")).get("responses"))
            if isinstance(method := response.get("method"), str)
            and (index := batch.get(method)) is not None
        } or {
            index: TapoKasaDeviceError(code=code, method=method)
            for method, index in batch.items()
            if (code := _code(answer))
        }

    async def _async_attempt(
        self, requests: Sequence[TapoKasaRequest], child_id: str | None
    ) -> list[_Outcome]:
        """Send the methods of a query once and return their outcomes, in order.

        Whatever the batches left unanswered is sent alone. The code at the
        top of such an answer is the code of the method. After a batch, which
        proved the session, it means nothing more. Without one, a code that
        can only tell a lost session or refused credentials fails the query
        of a device reached directly, as nothing else would renew the session
        of a device that takes its methods one by one.
        """
        outcomes = dict[int, _Outcome]()
        for batch in (batches := self._batches(requests)):
            outcomes |= await self._async_batch(requests, batch, child_id)
        for index, request in enumerate(requests):
            if index in outcomes:
                continue
            answer = await self._async_named(request.method, request.params, child_id)
            if child_id is None and not batches:
                _guard(_code(answer), request.method)
            outcomes[index] = _outcome(answer, request.method)
        return [outcomes[index] for index in range(len(requests))]

    async def _async_native(
        self, verb: str, payload: JsonObject, child_id: str | None
    ) -> _Outcome:
        """Send one native request once and return its outcome."""
        request = {"method": verb, **payload}
        code = _code(
            answer := await (
                self._transport.async_send(request)
                if child_id is None
                else self._async_relay(child_id, request)
            ),
            native=True,
        )
        if child_id is None:
            _guard(code, verb)
        if code or (verb == "get" and not all(map(answer.get, payload))):
            return TapoKasaDeviceError(code=code or CODE_NOT_QUERIED, method=verb)
        return {key: value for key, value in answer.items() if key != KEY_ERROR_CODE}

    async def _async_pages(
        self, method: str, params: JsonObject, key: str, child_id: str | None
    ) -> list[JsonObject] | TapoKasaDeviceError:
        """Read the pages of a list once and return its elements, or the error.

        A page that starts elsewhere than asked comes from a device that
        ignores the index: the list ends before it, since its elements would
        repeat the ones already read.
        """
        items = list[JsonObject]()
        for _ in range(_MAX_PAGES):
            (outcome,) = await self._async_attempt(
                [
                    TapoKasaRequest(
                        method=method, params=self._rules.page(params, len(items))
                    )
                ],
                child_id,
            )
            if isinstance(outcome, TapoKasaDeviceError):
                return outcome
            if outcome.get("start_index", len(items)) != len(items):
                break
            items += (page := [*_objects(outcome.get(key))])
            if (
                not page
                or not isinstance(total := outcome.get("sum"), int)
                or len(items) >= total
            ):
                return items
        _LOGGER.debug("List of %s left incomplete by the device", method)
        return items
