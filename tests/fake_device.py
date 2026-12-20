"""Device-side model shared by the tests of the Tapo / Kasa integration.

FakeDevice answers decoded requests the way a device does once the protection
of its channel is removed. Every wire fake performs the login and the cipher
of one transport and hands the inner request to FakeDevice.handle, so that
all tests share one description of the device behaviour. FakeTransport is the
shortest such path: a transport without any cipher, for the tests of the
layers above the transports.

What a device answers is a table, FakeDevice.responses, from a method name to
one of:

- a JSON object: the result of the method;
- an integer: the error code of the method, 0 for a success without result;
- a callable taking the parameters received and returning one of the above,
  or None to answer as a method the device does not have;
- a FakeSelection, which chooses one of the above by the parameters of the
  request, since on these devices one method answers differently depending
  on the module, the section or the address its parameters name;
- a list of the above, served one per call, the last one for ever after.

A FakeSelection holds cases, each made of a pattern and a response, and the
first case whose pattern the parameters of the request contain answers it. A
pattern that is an object is contained in parameters that are an object
holding each of its members with a value that contains the value of the
pattern, and any other pattern only in an equal value: {} accepts every
request with parameters, {"system": {}} every request about the system
module, and a list must match as a whole. A request no case accepts is
answered as a method the device does not have. The response of a case can be
anything the table holds, a list included, which is then served one per call
of that case.

A method absent from the table fails with UNKNOWN_METHOD of the dialect. The
native verbs of the camera dialect (get, set, do) are entries like any other:
for get the object maps each module to its content and a module it lacks is
answered empty, for set and do the object is returned next to the error code.
An integer under multipleRequest, or under the relay method of the dialect,
refuses the batch or the relay as a whole; 0 lets it through.

A result that holds a start_index member is a list served in pages: the fake
returns the elements from the index asked for, at most page_size of them when
that attribute is set, and announces under sum the total written in the table
or, without one, the length of the list.

Children are FakeDevice objects of their own, keyed by device id in
FakeDevice.children. The parent unwraps the relay method of its dialect and
lets the child answer, in the dialect of the child.

Four attributes make a device misbehave in a batch: drop (methods left out of
the answer, and not run), unnamed (methods answered without their name),
reverse (answers in the opposite order) and halt (nothing after the first
method that fails).

Two logs can be asserted on: wire holds every request handed to handle, as
received, and calls holds every method the device ran, with its parameters.
requests() and writes() read the second one. writes() lists the calls that
can have changed something: a call whose method is the method of a read of
the client catalogue, or the native verb get, only reads, and a call of a
method absent from the table finds nothing to change.

Fixtures are JSON files of tests/fixtures, one per device model, of the form

    {"dialect": ..., "responses": {...}, "page_size": ..., "children": {id: {...}}}

where only responses is required and each child has the same form. A response
of a fixture is a JSON object, an integer, a list of those, or a selection
written as an object whose only member is by_params:

    "getLastAlarmInfo": {"by_params": [
        {"params": {"system": {"name": ["last_alarm_info"]}}, "response": {...}},
        {"params": {"msg_alarm": {}}, "response": -40106}
    ]}

Each case names its pattern under params and its response, in the same
format, under response.
"""

import asyncio
from collections import Counter, deque
from collections.abc import Callable, Mapping
from copy import deepcopy
from json import dumps, loads
from pathlib import Path
from typing import Any, Final, NamedTuple, Self, override
from unittest.mock import MagicMock

from aiohttp import ClientSession
from custom_components.tapo_kasa.client import catalog
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
    as_object,
)
from custom_components.tapo_kasa.client.transport import TapoKasaTransport

# Directory of the device fixtures.
FIXTURES: Final = Path(__file__).parent / "fixtures"

# Method that carries several methods in one request.
BATCH: Final = "multipleRequest"

# Verbs of the camera dialect whose request has no parameter object.
NATIVE_VERBS: Final = frozenset({"get", "set", "do"})

# Error code of a method the device does not have, per dialect.
UNKNOWN_METHOD: Final = {TapoKasaDialect.CAMERA: -40106, TapoKasaDialect.SMART: -1002}

# Error code of a request the device cannot use, such as a relay to a child
# it does not have or a native verb it knows nothing about, per dialect.
BAD_REQUEST: Final = {TapoKasaDialect.CAMERA: -40210, TapoKasaDialect.SMART: -1008}

# Member of a fixture response that holds the cases of a selection.
BY_PARAMS: Final = "by_params"

# Methods that read without changing anything: those of the reads of the
# client catalogue, negotiation included, and the native verb that reads.
READS: Final = frozenset(
    {
        query.method
        for query in (
            *catalog.CAMERA_QUERIES,
            *catalog.CHIME_QUERIES,
            catalog.COMPONENTS,
        )
    }
    | {"get"}
)

# Relay method of each dialect, with the member of its parameters that holds
# the request of the child and the member of its result that holds the answer.
RELAYS: Final = {
    TapoKasaDialect.CAMERA: ("controlChild", "request_data", "response_data"),
    TapoKasaDialect.SMART: ("control_child", "requestData", "responseData"),
}

# Result or error code of one method.
type FakeResult = JsonObject | int

# Entry of the response table for one call. A callable answers None for a
# request the device has no method for.
type FakeEntry = FakeResult | Callable[[Any], FakeResult | None]

# Entry of the response table.
type FakeResponse = FakeEntry | list[FakeEntry]

# What a fake transport does with one request instead of delivering it: raise
# an exception, answer an error code, answer an object, or None to deliver.
type FakeFailure = Exception | int | JsonObject | None


class FakeCall(NamedTuple):
    """One method a device ran, with the parameters it received.

    For a native verb the parameters are the modules of the request.
    """

    method: str
    params: Any


def _contains(value: object, pattern: object) -> bool:
    """Tell whether parameters contain the pattern of a selection case."""
    if isinstance(pattern, dict):
        return isinstance(value, dict) and all(
            key in value and _contains(value[key], item)
            for key, item in pattern.items()
        )
    return value == pattern


def _serve(
    response: FakeResponse | None, rank: int, params: object
) -> FakeResult | None:
    """Return what a response gives to its call of a rank, counted from 0."""
    if isinstance(response, list):
        response = response[min(rank, len(response) - 1)]
    return response(params) if callable(response) else response


def _parse(value: Any) -> FakeResponse:
    """Return the response a fixture writes, with its selections built."""
    return (
        [_entry(item) for item in value] if isinstance(value, list) else _entry(value)
    )


def _entry(value: FakeResult) -> FakeEntry:
    """Return the entry a fixture writes for one call, a selection built."""
    if not isinstance(value, dict) or BY_PARAMS not in value:
        return value
    if len(value) != 1:
        raise ValueError(f"A selection holds nothing but {BY_PARAMS}")
    return FakeSelection(
        *((case["params"], _parse(case["response"])) for case in value[BY_PARAMS])
    )


def _start(params: object) -> int:
    """Return the list index a request asks for, at any of its two levels."""
    return next(
        (
            value["start_index"]
            for value in (params, *as_object(params).values())
            if isinstance(value, dict) and "start_index" in value
        ),
        0,
    )


class FakeSelection:
    """Responses of one method chosen by the parameters of each request.

    Each case is a pattern and the response of the requests whose parameters
    contain the pattern; the first such case answers. The calls of each case
    are counted on their own, for the responses that are lists.
    """

    def __init__(self, *cases: tuple[Any, FakeResponse]) -> None:
        """Build a selection from its cases, in the order they are tried."""
        self.cases = cases
        self._served: Counter[int] = Counter()

    def __call__(self, params: object) -> FakeResult | None:
        """Answer a request with the first case that accepts it, None if none."""
        for index, (pattern, response) in enumerate(self.cases):
            if _contains(params, pattern):
                self._served[index] += 1
                return _serve(response, self._served[index] - 1, params)
        return None


class FakeDevice:
    """Device behind its protection: a response table, children and two logs."""

    def __init__(
        self,
        dialect: TapoKasaDialect = TapoKasaDialect.CAMERA,
        responses: Mapping[str, FakeResponse] | None = None,
        *,
        children: Mapping[str, FakeDevice] | None = None,
        page_size: int | None = None,
    ) -> None:
        """Build a device of a dialect from its response table and children."""
        self.dialect = dialect
        self.responses: dict[str, FakeResponse] = dict(responses or {})
        self.children: dict[str, FakeDevice] = dict(children or {})
        self.page_size = page_size
        self.drop: set[str] = set()
        self.unnamed: set[str] = set()
        self.reverse = False
        self.halt = False
        self.wire: list[JsonObject] = []
        self.calls: list[FakeCall] = []
        self._served: Counter[str] = Counter()

    @classmethod
    def load(cls, fixture_name: str) -> Self:
        """Build a device, children included, from a fixture file."""
        return cls._build(
            loads((FIXTURES / f"{fixture_name}.json").read_text(encoding="utf-8"))
        )

    @classmethod
    def _build(cls, data: JsonObject) -> Self:
        """Build a device from the content of a fixture."""
        return cls(
            TapoKasaDialect(data.get("dialect", TapoKasaDialect.CAMERA)),
            {method: _parse(value) for method, value in data["responses"].items()},
            children={
                device_id: cls._build(child)
                for device_id, child in data.get("children", {}).items()
            },
            page_size=data.get("page_size"),
        )

    def set(self, method: str, response: FakeResponse) -> None:
        """Replace what the device answers to a method from now on."""
        self.responses[method] = response
        self._served.pop(method, None)

    def requests(self, method: str | None = None) -> list[FakeCall]:
        """Return the calls the device ran, all of them or those of one method."""
        return [call for call in self.calls if method in (None, call.method)]

    def writes(self) -> list[FakeCall]:
        """Return the calls of a method the device has that is not a read."""
        return [
            call
            for call in self.calls
            if call.method not in READS and call.method in self.responses
        ]

    def handle(self, request: JsonObject) -> JsonObject:
        """Answer one decoded request, single, batch, relay or native verb.

        The request and the answer go through JSON text like on a real
        channel: a request that cannot be serialised fails the test, and the
        answer shares nothing with the response table.
        """
        self.wire.append(request := loads(dumps(request)))
        if (method := request.get("method", "")) == BATCH:
            answer = self._batch(request.get("params"))
        elif self.dialect is TapoKasaDialect.CAMERA and method in NATIVE_VERBS:
            answer = self._native(
                method,
                {key: value for key, value in request.items() if key != "method"},
            )
        else:
            answer = self._single(method, request.get("params"))
        result: JsonObject = loads(dumps(answer))
        return result

    def _take(self, method: str, params: object) -> FakeResult | None:
        """Return what the table holds for one call of a method, None if nothing."""
        self._served[method] += 1
        return _serve(self.responses.get(method), self._served[method] - 1, params)

    def _refusal(self, method: str, params: object) -> int:
        """Return the code the table refuses a batch or a relay with, 0 if none."""
        return code if isinstance(code := self._take(method, params), int) else 0

    def _batch(self, params: object) -> JsonObject:
        """Answer a batch, with the misbehaviour the device is set up for."""
        if code := self._refusal(BATCH, params):
            return {"error_code": code}
        responses: list[JsonObject] = []
        for request in as_object(params).get("requests", ()):
            if (method := request["method"]) in self.drop:
                continue
            answer = self._single(method, request.get("params"))
            responses.append(
                answer if method in self.unnamed else {"method": method, **answer}
            )
            if self.halt and answer["error_code"]:
                break
        return {
            "result": {"responses": responses[:: -1 if self.reverse else 1]},
            "error_code": 0,
        }

    def _single(self, method: str, params: object) -> JsonObject:
        """Answer one method, relaying it when it is the relay of the dialect."""
        if method == RELAYS[self.dialect][0]:
            return self._relay(params)
        self.calls.append(FakeCall(method, params))
        if (result := self._take(method, params)) is None:
            return {"error_code": UNKNOWN_METHOD[self.dialect]}
        if isinstance(result, int):
            return {"error_code": result}
        return {"result": self._page(result, params), "error_code": 0}

    def _relay(self, params: object) -> JsonObject:
        """Hand a relayed request to the child it names and wrap its answer."""
        method, request_key, answer_key = RELAYS[self.dialect]
        if code := self._refusal(method, params):
            return {"error_code": code}
        control = as_object(as_object(params).get("childControl", params))
        if (child := self.children.get(control.get("device_id", ""))) is None:
            return {"error_code": BAD_REQUEST[self.dialect]}
        return {
            "result": {answer_key: child.handle(control[request_key])},
            "error_code": 0,
        }

    def _native(self, verb: str, payload: JsonObject) -> JsonObject:
        """Answer a native verb of the camera dialect."""
        self.calls.append(FakeCall(verb, payload))
        if isinstance(result := self._take(verb, payload), int):
            return {"error_code": result}
        if verb == "get":
            return {module: as_object(result).get(module, {}) for module in payload} | {
                "error_code": 0
            }
        if result is None:
            return {"error_code": BAD_REQUEST[self.dialect]}
        return {**result, "error_code": 0}

    def _page(self, result: JsonObject, params: object) -> JsonObject:
        """Return the page of a list result a request asks for.

        A result without a start_index member is not a list and is returned
        whole.
        """
        if "start_index" not in result:
            return result
        start = _start(params)
        return (
            {
                "sum": max(
                    (
                        len(value)
                        for value in result.values()
                        if isinstance(value, list)
                    ),
                    default=0,
                )
            }
            | {
                key: value[
                    start : None if self.page_size is None else start + self.page_size
                ]
                if isinstance(value, list)
                else value
                for key, value in result.items()
            }
            | {"start_index": start}
        )


class FakeTransport(TapoKasaTransport):
    """Transport without cipher that hands every request to a FakeDevice.

    fail() queues what happens to the next requests instead of their
    delivery, one item per request: an exception is raised, an integer is
    answered as the error code of the whole request, an object is answered as
    it is, and None delivers the request. sent holds every request received,
    failed ones included; resets and closes count the calls of reset() and
    async_close().
    """

    def __init__(
        self,
        device: FakeDevice,
        connection: TapoKasaConnection | None = None,
        credentials: TapoKasaCredentials | None = None,
    ) -> None:
        """Bind the transport to a device, with synthetic parameters by default."""
        super().__init__(
            MagicMock(spec=ClientSession),
            connection
            or TapoKasaConnection(
                host="192.0.2.1",
                port=443,
                encryption=TapoKasaEncryption.PASSTHROUGH,
                dialect=device.dialect,
                https=True,
            ),
            credentials
            or TapoKasaCredentials(username="admin", password="synthetic-password"),
        )
        self.device = device
        self.sent: list[JsonObject] = []
        self.resets = 0
        self.closes = 0
        self._failures: deque[FakeFailure] = deque()

    def fail(self, *failures: FakeFailure) -> None:
        """Queue what happens to the next requests, one item per request."""
        self._failures.extend(failures)

    @override
    async def async_send(self, request: JsonObject) -> JsonObject:
        """Deliver one request to the device, or fail it as queued.

        The control is given back to the event loop first, like a real
        exchange does, so that requests which are not serialised by their
        sender show up interleaved in the logs.
        """
        self.sent.append(deepcopy(request))
        await asyncio.sleep(0)
        if isinstance(
            failure := self._failures.popleft() if self._failures else None, Exception
        ):
            raise failure
        if isinstance(failure, int):
            return {"error_code": failure}
        return self.device.handle(request) if failure is None else deepcopy(failure)

    @override
    def reset(self) -> None:
        """Count the reset; the transport has no session to forget."""
        self.resets += 1

    @override
    async def async_close(self) -> None:
        """Count the close, then reset like every transport."""
        self.closes += 1
        await super().async_close()
