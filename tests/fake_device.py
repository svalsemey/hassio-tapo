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

A result that holds a start_index member and a list is a list served in
pages: the fake returns the elements from the index asked for, at most
page_size of them when that attribute is set, and announces under sum the
total written in the table or, without one, the length of the list. A result
that holds a start_index member and no list is answered as it is, whatever
index is asked for, as camera hubs answer their counters alone, and so is
any other result. Three sets of methods make such a list misbehave the way
hubs were seen to: duplicate (a page after the first starts one element
early, repeating the last element of the page before), shifted (every page
starts at the first element and says so, whatever the index asked for) and
missing (a page comes without its list, with its index and its sum only).

Children are FakeDevice objects of their own, keyed by device id in
FakeDevice.children. The parent unwraps the relay method of its dialect and
lets the child answer, in the dialect of the child, and the child knows its
parent under parent. A camera hub relays one bare request at a time to a
SMART child: an inner batch is refused under err_code with BAD_REQUEST of the
camera dialect, as camera hubs refuse a request in a format they do not
relay, so a client must send one relay element per method and match the
answers by position. refusals maps a child to the code every relay to it is
refused with, under err_code for a camera hub and under error_code for a
SMART hub, such as the code of a model the hub does not support. The child
list of the parent tells whether a child is reachable: a relayed write to a
child listed offline (status offline, or online false) raises TimeoutError,
since a hub answers it only after the time limit of every client, while
reads are relayed as usual; offline() and online() change the listing, in
every object a list read answers one per call, and so does relist(), which
changes members of the entry of a child and removes those it sets to None.

Five attributes make a device misbehave in a batch: drop (methods left out of
the answer, and not run), unnamed (methods answered without their name),
reverse (answers in the opposite order), halt (nothing after the first
method that fails) and uncoded (methods whose successful answers carry no
error_code). Only a camera reached directly may answer a single request
without its code; an element of a batch or a relayed answer without it is
one the client cannot read.

The device keeps the state its writes change, so that a client reads back
what it wrote. A write changes something only when the device answers it
with success, or when its method is in applies_on_error, for a device that
applies a write and still reports a failure. The table is never changed in
place: a write replaces the objects it changes, so a response a test shares
with others keeps its content.

- set_device_info, set_temperature_unit and set_led_off merge their
  parameters into the information of the device (get_device_info) and into
  the entry its hub lists for it, and set_child_protection merges its enable
  member as child_protection; a list entry only takes the members it already
  has, since hubs list fewer members than their children report.
- set_alarm_configure, set_led_info and set_auto_update_info replace the
  object their read answers.
- play_alarm turns in_alarm of the device information on for alarm_duration
  seconds, until stop_alarm when it has none, and not at all for 0, which
  plays the tone once; stop_alarm turns it off. A device whose information
  has no in_alarm member has no alarm state to change.
- The scan method of PAIRING starts a pairing scan of SCAN_WAIT seconds. When
  the table has no entry for it, the read of the scan lists the devices
  offered with offer() whose category is among those asked for, in the
  scanning state until the scan time has passed and idle after. The add
  method pairs the offered devices it names: each becomes a child, listed in
  the child list and in the component list from its own information and
  component negotiation. The remove method unpairs the children it names.

The time is read from time.time when a request arrives, so that the freezer
of a test moves it.

A device with a trigger log (trigger_logs, a list of entries newest first,
each with an id, a timestamp, an event and optional params) answers
get_trigger_logs when its table has no entry for it: start_id 0 asks for the
newest entries, any other value for the entries from that id down, the bound
included unless inclusive_logs is false; page_size says how many, LOG_PAGE
without it, and a request for more than log_page_limit is refused with
BAD_REQUEST of the SMART dialect. Each entry gets an eventId derived from its
id; the answer holds the id of its first entry under start_id, 0 without
entries, and the number of stored entries under sum. log() records an event
of a child on its hub, under the next id of the counter all children of a hub
share.

gate() holds requests back for the tests of concurrency: every request that
carries the name it is given, as a method, relayed to a child or not, or as
any other text value such as the identifier of a child, waits after it was
received and before the device answers it, until the event gate() returns
is set. FakeTransport holds it once it recorded it as sent, and every wire
fake once it checked the session and removed the cipher, so that a request
held in a test of the Home Assistant layer has gone through the whole HTTP
exchange but its answer. held lists the requests that waited at a gate, in
the order they arrived. A request held that way never answers when the
event is never set, like a device that lets the time limit of its client
pass, and its cancellation leaves the device untouched. clear() on the
event holds the next requests again.

Two logs can be asserted on: wire holds every request handed to handle, as
received, and calls holds every method the device ran, with its parameters.
requests() and writes() read the second one. writes() lists the calls that
can have changed something: a call of a method of READS, or of a SMART method
whose name starts with SMART_READ_PREFIX, only reads, and a call of a method
absent from the table finds nothing to change.

Fixtures are JSON files of tests/fixtures, one per device scenario, of the
form

    {"dialect": ..., "encryption": ..., "discovery": {...},
     "login_version": ..., "responses": {...}, "page_size": ...,
     "children": {id: {...}}}

where only responses is required, a child has the same form plus an optional
trigger_logs member, and any other member is refused, so that a misspelt one
cannot go unnoticed. encryption names the login scheme of the device (a value
of TapoKasaEncryption), discovery holds its answer to the discovery datagram
as the discovery wire fake takes it (the announced result and, for the
devices that encrypt one, the secret document), and login_version the version
of its login. A response of a fixture is a JSON object, an integer, a list of
those, or a selection written as an object whose only member is by_params:

    "getLastAlarmInfo": {"by_params": [
        {"params": {"system": {"name": ["last_alarm_info"]}}, "response": {...}},
        {"params": {"msg_alarm": {}}, "response": -40106}
    ]}

Each case names its pattern under params and its response, in the same
format, under response.

ALL_FIXTURES names every fixture; HUB_FIXTURES, SMART_FIXTURES,
CAMERA_FIXTURES, LENSED_FIXTURES, GENERAL_FIXTURES and fixtures_with_child()
name those of a kind, as their files tell it, fixture_content() reads the
content of a fixture file, a copy each caller may change, listed_entries()
reads the child list of a response table and general_entries() the cameras
a camera hub lists apart from it. smart_offer() and smart_download() build what
a device of the SMART vocabulary answers to the reads of a firmware offer and
of the state of its download, for the tests that change them.
"""

import asyncio
from collections import Counter, deque
from collections.abc import Callable, Iterator, Mapping
from copy import deepcopy
from hashlib import sha256
from json import dumps, loads
from math import inf
from pathlib import Path
import time
from typing import Any, Final, NamedTuple, Self, override
from unittest.mock import MagicMock
from uuid import UUID

from aiohttp import ClientSession
from custom_components.tapo_kasa.client import catalog
from custom_components.tapo_kasa.client.errors import TapoKasaTimeoutError
from custom_components.tapo_kasa.client.models import (
    CAMERA_CATEGORIES,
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

# Name of every fixture, in alphabetical order.
ALL_FIXTURES: Final = tuple(sorted(path.stem for path in FIXTURES.glob("*.json")))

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

# Members a fixture may hold, and those a child of a fixture may hold.
MEMBERS: Final = frozenset(
    {
        "dialect",
        "encryption",
        "discovery",
        "login_version",
        "responses",
        "page_size",
        "children",
    }
)
CHILD_MEMBERS: Final = MEMBERS | {"trigger_logs"}

# Methods that read without changing anything: those of the reads of the
# client catalogue, the negotiations of both dialects and the reads kept out
# of a refresh included, the native verb that reads, and the reads of a
# camera hub about pairing and its link the catalogue lacks.
READS: Final = frozenset(
    {
        query.method
        for query in (
            *catalog.CAMERA_QUERIES,
            *catalog.SMART_QUERIES,
            *catalog.UNREFRESHED_QUERIES,
        )
    }
    | {"get", "getScanChildDeviceList", "getConnectStatus"}
)

# Start of the name of every method of the SMART dialect that reads.
SMART_READ_PREFIX: Final = "get_"

# Relay method of each dialect, with the member of its parameters that holds
# the request of the child and the member of its result that holds the answer.
RELAYS: Final = {
    TapoKasaDialect.CAMERA: ("controlChild", "request_data", "response_data"),
    TapoKasaDialect.SMART: ("control_child", "requestData", "responseData"),
}

# Method of the child list and of the component list of a hub, per dialect,
# and the member of their results that holds the list.
CHILD_LIST: Final = {
    TapoKasaDialect.CAMERA: "getChildDeviceList",
    TapoKasaDialect.SMART: "get_child_device_list",
}
COMPONENT_LIST: Final = {
    TapoKasaDialect.CAMERA: "getChildDeviceComponentList",
    TapoKasaDialect.SMART: "get_child_device_component_list",
}
COMPONENT_LIST_KEY: Final = "child_component_list"

# Seconds a pairing scan lasts, as hubs announce it under scan_wait_time.
SCAN_WAIT: Final = 28

# Entries of a trigger log a request gets when it does not say how many.
LOG_PAGE: Final = 5

# Writes that replace the object a read answers, with that read.
REPLACING_WRITES: Final = {
    "set_alarm_configure": "get_alarm_configure",
    "set_auto_update_info": "get_auto_update_info",
    "set_led_info": "get_led_info",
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


class FakePairing(NamedTuple):
    """Methods with which a hub of one dialect pairs and unpairs devices."""

    scan: str
    found: str
    add: str
    remove: str


# Pairing methods of a hub, per dialect.
PAIRING: Final = {
    TapoKasaDialect.CAMERA: FakePairing(
        "startScanChildDevice",
        "getScanChildDeviceList",
        "addScanChildDeviceList",
        "removeChildDeviceList",
    ),
    TapoKasaDialect.SMART: FakePairing(
        "begin_scanning_child_device",
        "get_scan_child_device_list",
        "add_child_device_list",
        "remove_child_device_list",
    ),
}


def _info_changes(method: str, params: JsonObject) -> JsonObject | None:
    """Return the members of the device information a write changes, if any."""
    if method in {"set_device_info", "set_temperature_unit", "set_led_off"}:
        return params
    if method == "set_child_protection":
        return {"child_protection": params.get("enable")}
    return None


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


def _unwrap(params: object) -> JsonObject:
    """Return the parameters of a request, out of the envelope of a camera hub."""
    return as_object(as_object(params).get("childControl", params))


def _within(category: object, scope: str) -> bool:
    """Tell whether a category is a scope or one of its narrower categories."""
    return isinstance(category, str) and (
        category == scope or category.startswith(f"{scope}.")
    )


def fixture_content(name: str) -> JsonObject:
    """Return the content of a fixture file, as a copy of its own.

    The file is read from FIXTURES at each call, so that a test can point
    FIXTURES at files of its own, and the caller can change what it gets.
    """
    content: JsonObject = loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return content


def smart_offer(version: str, *, notes: str = "Improves stability.") -> JsonObject:
    """Return the firmware offer a device of the SMART vocabulary answers for a version."""
    return {
        "fw_size": 1024,
        "fw_ver": version,
        "hw_id": "",
        "need_to_upgrade": True,
        "oem_id": "",
        "release_date": "2024-08-01",
        "release_note": notes,
        "type": 1,
    }


def smart_download(status: int, progress: int = 0) -> JsonObject:
    """Return the state of a firmware download a device of the SMART vocabulary answers."""
    return {
        "auto_upgrade": False,
        "download_progress": progress,
        "status": status,
        "reboot_time": 5,
        "upgrade_time": 5,
    }


def listed_entries(
    responses: Mapping[str, Any], dialect: TapoKasaDialect
) -> Iterator[JsonObject]:
    """Yield the entries the child list of a table holds, in every response."""
    value = responses.get(CHILD_LIST[dialect])
    for result in value if isinstance(value, list) else [value]:
        yield from (
            entry
            for entry in as_object(result).get(catalog.CHILD_LIST_KEY, ())
            if isinstance(entry, dict)
        )


def general_entries(responses: Mapping[str, Any]) -> Iterator[JsonObject]:
    """Yield the entries of the cameras a table lists apart from its child list.

    The entries of every response are yielded.
    """
    value = responses.get(catalog.GENERAL_CAMERAS.method)
    section, member = catalog.GENERAL_LIST_PATH
    for result in value if isinstance(value, list) else [value]:
        yield from (
            entry
            for entry in as_object(as_object(result).get(section)).get(member, ())
            if isinstance(entry, dict)
        )


def general_without_list() -> JsonObject:
    """Return the answer of a camera hub that lists no camera apart and omits the list.

    The section of these cameras keeps the counters a hub writes next to the
    list, the answer of an H200 on firmware 1.6.5 that lists none of them.
    """
    return {
        catalog.GENERAL_LIST_PATH[0]: {
            "cur_24h_record_dev": 0,
            "current_bound": 0,
            "max_24h_record_dev": 4,
            "max_bound": 4,
        }
    }


def _edited(
    result: FakeEntry,
    member: str,
    edit: Callable[[list[JsonObject]], list[JsonObject]],
) -> FakeEntry:
    """Return a copy of an object whose list member is edited.

    The sum the object writes, if any, follows the number of elements. An
    object without that list, and an answer that is no object, are returned
    as they are.
    """
    if not isinstance(result, dict) or not isinstance(
        items := result.get(member), list
    ):
        return result
    edited = edit(items)
    return (
        result
        | {member: edited}
        | ({"sum": result["sum"] + len(edited) - len(items)} if "sum" in result else {})
    )


def _is_read(method: str) -> bool:
    """Tell whether a method only reads."""
    return method in READS or method.startswith(SMART_READ_PREFIX)


def _methods(request: JsonObject) -> list[str]:
    """Return the methods a request runs, those of a batch one by one."""
    if (method := request.get("method", "")) != BATCH:
        return [method]
    return [
        as_object(item).get("method", "")
        for item in as_object(request.get("params")).get("requests", ())
    ]


def _code(answer: JsonObject) -> int:
    """Return the error code of an answer, under either of its two names."""
    code: int = answer.get("error_code") or as_object(answer.get("result")).get(
        "err_code", 0
    )
    return code


def _event_id(log_id: int) -> str:
    """Return the event identifier a hub gives the trigger log entry of an id."""
    return str(UUID(bytes=sha256(log_id.to_bytes(8)).digest()[:16], version=4))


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
    """Device behind its protection: a response table, children, state and logs."""

    def __init__(
        self,
        dialect: TapoKasaDialect = TapoKasaDialect.CAMERA,
        responses: Mapping[str, FakeResponse] | None = None,
        *,
        children: Mapping[str, FakeDevice] | None = None,
        page_size: int | None = None,
        encryption: str | None = None,
        discovery: JsonObject | None = None,
        login_version: int | None = None,
        trigger_logs: list[JsonObject] | None = None,
    ) -> None:
        """Build a device of a dialect from its response table and children."""
        self.dialect = dialect
        self.responses: dict[str, FakeResponse] = dict(responses or {})
        self.children: dict[str, FakeDevice] = dict(children or {})
        self.page_size = page_size
        self.encryption = encryption
        self.discovery = discovery
        self.login_version = login_version
        self.trigger_logs = trigger_logs
        self.parent: FakeDevice | None = None
        for child in self.children.values():
            child.parent = self
        self.drop: set[str] = set()
        self.unnamed: set[str] = set()
        self.reverse = False
        self.halt = False
        self.uncoded: set[str] = set()
        self.duplicate: set[str] = set()
        self.shifted: set[str] = set()
        self.missing: set[str] = set()
        self.refusals: dict[str, int] = {}
        self.applies_on_error: set[str] = set()
        self.offered: dict[str, FakeDevice] = {}
        self.inclusive_logs = True
        self.log_page_limit: int | None = None
        self.last_log_id = 0
        self.gates: dict[str, asyncio.Event] = {}
        self.held: list[JsonObject] = []
        self.wire: list[JsonObject] = []
        self.calls: list[FakeCall] = []
        self._served: Counter[str] = Counter()
        self._alarm_until: float | None = None
        self._scan_until: float | None = None

    @classmethod
    def load(cls, fixture_name: str) -> Self:
        """Build a device, children included, from a fixture file."""
        return cls.from_content(fixture_content(fixture_name))

    @classmethod
    def from_content(cls, data: JsonObject, members: frozenset[str] = MEMBERS) -> Self:
        """Build a device from the content of a fixture, refusing unknown members."""
        if unknown := sorted(set(data) - members):
            raise ValueError(f"Unknown fixture members: {', '.join(unknown)}")
        return cls(
            TapoKasaDialect(data.get("dialect", TapoKasaDialect.CAMERA)),
            {method: _parse(value) for method, value in data["responses"].items()},
            children={
                device_id: cls.from_content(child, CHILD_MEMBERS)
                for device_id, child in data.get("children", {}).items()
            },
            page_size=data.get("page_size"),
            encryption=data.get("encryption"),
            discovery=data.get("discovery"),
            login_version=data.get("login_version"),
            trigger_logs=data.get("trigger_logs"),
        )

    @property
    def identity(self) -> JsonObject:
        """Return what the device answers about itself, in either dialect."""
        if self.dialect is TapoKasaDialect.SMART:
            return as_object(self.responses.get("get_device_info"))
        return as_object(
            as_object(
                as_object(self.responses.get("getDeviceInfo")).get("device_info")
            ).get("basic_info")
        )

    @property
    def device_id(self) -> str:
        """Return the identifier the device announces, empty without one."""
        device_id: str = self.identity.get(
            "device_id" if self.dialect is TapoKasaDialect.SMART else "dev_id", ""
        )
        return device_id

    def set(self, method: str, response: FakeResponse) -> None:
        """Replace what the device answers to a method from now on."""
        self.responses[method] = response
        self._served.pop(method, None)

    def requests(self, method: str | None = None) -> list[FakeCall]:
        """Return the calls the device ran, all of them or those of one method."""
        return [call for call in self.calls if method in (None, call.method)]

    def relays(self) -> list[JsonObject]:
        """Return the relays the device was sent, alone or inside a batch.

        A relay to a device the hub does not pair, which the hub refuses
        without any child running it, is returned as well.
        """
        relay = RELAYS[self.dialect][0]
        return [
            request
            for sent in self.wire
            for request in (
                as_object(sent.get("params")).get("requests", ())
                if sent.get("method") == BATCH
                else (sent,)
            )
            if as_object(request).get("method") == relay
        ]

    def writes(self) -> list[FakeCall]:
        """Return the calls of a method the device has that is not a read."""
        return [
            call
            for call in self.calls
            if not _is_read(call.method) and call.method in self.responses
        ]

    def gate(self, name: str) -> asyncio.Event:
        """Hold every request that carries a name until the event returned is set.

        The name is a method, relayed or not, or any other text value of a
        request, such as the identifier of a child. Asking for the same name
        again returns the same event.
        """
        return self.gates.setdefault(name, asyncio.Event())

    async def async_hold(self, request: JsonObject) -> None:
        """Wait until every gate whose name a request carries is open.

        The gates are those set up when the request arrives, and a request
        that waits at one of them is recorded in held first.
        """
        text = dumps(request)
        if closed := [
            gate
            for name, gate in self.gates.items()
            if f'"{name}"' in text and not gate.is_set()
        ]:
            self.held.append(loads(text))
            for gate in closed:
                await gate.wait()

    async def async_handle(self, request: JsonObject) -> JsonObject:
        """Answer one decoded request once every gate whose name it carries is open."""
        await self.async_hold(request)
        return self.handle(request)

    def offline(self, child_id: str) -> None:
        """List a child as out of reach of the hub."""
        self._reach(child_id, reachable=False)

    def online(self, child_id: str) -> None:
        """List a child as within reach of the hub again."""
        self._reach(child_id, reachable=True)

    def relist(self, child_id: str, /, **changes: Any) -> None:
        """List a child with changed members, those changed to None removed."""
        self._relist(
            child_id,
            lambda entry: {
                key: value
                for key, value in (entry | changes).items()
                if value is not None
            },
        )

    def offer(self, device: FakeDevice) -> None:
        """Put a device in pairing mode, for the scans of the hub to find."""
        self.offered[device.device_id] = device

    def log(self, child_id: str, event: str, params: JsonObject | None = None) -> int:
        """Record an event of a child under the next id of the hub, now.

        The id follows the last one the hub gave and every id its children
        hold, so that ids keep growing across children, with gaps for each.
        """
        child = self.children[child_id]
        self.last_log_id = 1 + max(
            (
                self.last_log_id,
                *(
                    entry["id"]
                    for device in self.children.values()
                    for entry in device.trigger_logs or ()
                ),
            )
        )
        child.trigger_logs = [
            {"id": self.last_log_id, "timestamp": int(time.time()), "event": event}
            | ({} if params is None else {"params": params}),
            *(child.trigger_logs or ()),
        ]
        return self.last_log_id

    def handle(self, request: JsonObject) -> JsonObject:
        """Answer one decoded request, single, batch, relay or native verb.

        The request and the answer go through JSON text like on a real
        channel: a request that cannot be serialised fails the test, and the
        answer shares nothing with the response table. A write relayed to a
        child listed offline raises TimeoutError.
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
            if self.halt and _code(answer):
                break
        return {
            "result": {"responses": responses[:: -1 if self.reverse else 1]},
            "error_code": 0,
        }

    def _single(self, method: str, params: object) -> JsonObject:
        """Answer one method, relaying it when it is the relay of the dialect."""
        answer = (
            self._relay(params)
            if method == RELAYS[self.dialect][0]
            else self._run(method, params)
        )
        if method in self.uncoded and answer.get("error_code") == 0:
            del answer["error_code"]
        return answer

    def _run(self, method: str, params: object) -> JsonObject:
        """Run one method of the device, with the state change of a write."""
        self.calls.append(FakeCall(method, params))
        if (result := self._take(method, params)) is None:
            result = self._computed(method, params)
        elif (
            not isinstance(result, int)
            or not result
            or method in (self.applies_on_error)
        ):
            self._apply(method, as_object(params))
        if result is None:
            return {"error_code": UNKNOWN_METHOD[self.dialect]}
        if isinstance(result, int):
            return {"error_code": result}
        return {
            "result": self._page(method, self._current(method, result), params),
            "error_code": 0,
        }

    def _computed(self, method: str, params: object) -> FakeResult | None:
        """Answer the reads the device computes from its state, None for others."""
        if method == "get_trigger_logs" and self.trigger_logs is not None:
            return self._logs(as_object(params))
        pairing = PAIRING[self.dialect]
        if method == pairing.found and pairing.scan in self.responses:
            return self._found(_unwrap(params))
        return None

    def _current(self, method: str, result: JsonObject) -> JsonObject:
        """Return a result with the alarm state the writes left."""
        if (
            method != "get_device_info"
            or "in_alarm" not in result
            or self._alarm_until is None
        ):
            return result
        return result | {"in_alarm": time.time() < self._alarm_until}

    def _apply(self, method: str, params: JsonObject) -> None:
        """Change the state of the device the way a write that succeeded does."""
        pairing = PAIRING[self.dialect]
        if (changes := _info_changes(method, params)) is not None:
            self._merge(changes)
        elif (read := REPLACING_WRITES.get(method)) is not None:
            self.responses[read] = deepcopy(params)
        elif method == "play_alarm":
            if (duration := params.get("alarm_duration")) != 0:
                self._alarm_until = inf if duration is None else time.time() + duration
        elif method == "stop_alarm":
            self._alarm_until = -inf
        elif method == pairing.scan:
            self._scan_until = time.time() + SCAN_WAIT
        elif method in (pairing.add, pairing.remove):
            for item in _unwrap(params).get(catalog.CHILD_LIST_KEY, ()):
                (self._pair if method == pairing.add else self._unpair)(
                    as_object(item).get("device_id", "")
                )

    def _merge(self, changes: JsonObject) -> None:
        """Merge members into the information of the device and its listing."""
        if isinstance(info := self.responses.get("get_device_info"), dict):
            self.responses["get_device_info"] = info | changes
        if self.parent is not None:
            self.parent._relist(
                next(
                    device_id
                    for device_id, child in self.parent.children.items()
                    if child is self
                ),
                lambda entry: (
                    entry
                    | {key: value for key, value in changes.items() if key in entry}
                ),
            )

    def _edit(
        self,
        method: str,
        member: str,
        edit: Callable[[list[JsonObject]], list[JsonObject]],
    ) -> None:
        """Replace the lists a list read answers by edited copies.

        A read answered one object per call has each of its objects edited,
        and the rank of its next call is kept. An object without that list,
        and an answer that is no object, stay as they are.
        """
        if (result := self.responses.get(method)) is not None:
            self.responses[method] = (
                [_edited(item, member, edit) for item in result]
                if isinstance(result, list)
                else _edited(result, member, edit)
            )

    def _relist(
        self, child_id: str, change: Callable[[JsonObject], JsonObject]
    ) -> None:
        """Change the entry the child list holds for a child."""
        self._edit(
            CHILD_LIST[self.dialect],
            catalog.CHILD_LIST_KEY,
            lambda entries: [
                change(entry) if entry.get("device_id") == child_id else entry
                for entry in entries
            ],
        )

    def _reach(self, child_id: str, *, reachable: bool) -> None:
        """List a child as within or out of reach, in the members of its family."""
        self._relist(
            child_id,
            lambda entry: (
                entry
                | (
                    {"online": reachable}
                    if "online" in entry
                    else {"status": "online" if reachable else "offline"}
                )
            ),
        )

    def _reachable(self, child_id: str) -> bool:
        """Tell whether the child list shows a child within reach."""
        entry = next(
            (
                entry
                for entry in listed_entries(self.responses, self.dialect)
                if entry.get("device_id") == child_id
            ),
            {},
        )
        return entry.get("online") is not False and entry.get("status") != "offline"

    def _pair(self, device_id: str) -> None:
        """Make an offered device a child, listed with its components."""
        if (device := self.offered.pop(device_id, None)) is None:
            return
        self.children[device_id] = device
        device.parent = self
        self._edit(
            CHILD_LIST[self.dialect],
            catalog.CHILD_LIST_KEY,
            lambda entries: [
                *entries,
                device.identity | {"parent_device_id": self.device_id},
            ],
        )
        self._edit(
            COMPONENT_LIST[self.dialect],
            COMPONENT_LIST_KEY,
            lambda entries: [
                *entries,
                {
                    "device_id": device_id,
                    "component_list": as_object(
                        device.responses.get("component_nego")
                    ).get("component_list", []),
                },
            ],
        )

    def _unpair(self, device_id: str) -> None:
        """Forget a child, in the children and in both lists."""
        self.children.pop(device_id, None)
        for method, member in (
            (CHILD_LIST[self.dialect], catalog.CHILD_LIST_KEY),
            (COMPONENT_LIST[self.dialect], COMPONENT_LIST_KEY),
        ):
            self._edit(
                method,
                member,
                lambda entries: [
                    entry for entry in entries if entry.get("device_id") != device_id
                ],
            )

    def _found(self, params: JsonObject) -> JsonObject:
        """Answer a read of what the pairing scan found.

        Nothing is found before a scan starts; what a scan found stays listed
        once it is over. A SMART hub is asked for each category in an object
        of its own, a camera hub for a list of category names.
        """
        scopes = [
            item.get("category") if isinstance(item, dict) else item
            for item in params.get("scan_list") or params.get("category") or []
        ]
        return {
            catalog.CHILD_LIST_KEY: []
            if self._scan_until is None
            else [
                {
                    "device_id": device_id,
                    "category": info.get("category"),
                    "device_model": info.get("model"),
                    "name": info.get("nickname"),
                }
                for device_id, device in self.offered.items()
                if (info := device.identity)
                and (
                    not scopes
                    or any(_within(info.get("category"), scope) for scope in scopes)
                )
            ],
            "scan_status": "scanning"
            if self._scan_until is not None and time.time() < self._scan_until
            else "idle",
            "scan_wait_time": SCAN_WAIT,
        }

    def _logs(self, params: JsonObject) -> FakeResult:
        """Answer a read of the trigger log."""
        assert self.trigger_logs is not None
        size: int = params.get("page_size", LOG_PAGE)
        if self.log_page_limit is not None and size > self.log_page_limit:
            return BAD_REQUEST[TapoKasaDialect.SMART]
        start: int = params.get("start_id", 0)
        logs = [
            entry | {"eventId": _event_id(entry["id"])}
            for entry in self.trigger_logs
            if not start
            or (entry["id"] <= start if self.inclusive_logs else entry["id"] < start)
        ][:size]
        return {
            "logs": logs,
            "start_id": logs[0]["id"] if logs else 0,
            "sum": len(self.trigger_logs),
        }

    def _relay(self, params: object) -> JsonObject:
        """Hand a relayed request to the child it names and wrap its answer."""
        method, request_key, answer_key = RELAYS[self.dialect]
        if code := self._refusal(method, params):
            return {"error_code": code}
        control = _unwrap(params)
        device_id = control.get("device_id", "")
        if (child := self.children.get(device_id)) is None:
            return {"error_code": BAD_REQUEST[self.dialect]}
        if (refusal := self.refusals.get(device_id)) is not None:
            return (
                {"result": {"err_code": refusal}}
                if self.dialect is TapoKasaDialect.CAMERA
                else {"error_code": refusal}
            )
        request = as_object(control.get(request_key))
        if (
            self.dialect is TapoKasaDialect.CAMERA
            and child.dialect is TapoKasaDialect.SMART
            and request.get("method") == BATCH
        ):
            return {"result": {"err_code": BAD_REQUEST[self.dialect]}}
        if not self._reachable(device_id) and not all(map(_is_read, _methods(request))):
            raise TimeoutError(f"Child {device_id} is out of reach of its hub")
        child.parent = self
        return {"result": {answer_key: child.handle(request)}, "error_code": 0}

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

    def _page(self, method: str, result: JsonObject, params: object) -> JsonObject:
        """Return the page of a list result a request asks for.

        A result without a start_index member, or without any list, is not
        a list served in pages and is returned whole.
        """
        if "start_index" not in result or not any(
            isinstance(value, list) for value in result.values()
        ):
            return result
        asked = _start(params)
        start = (
            0
            if method in self.shifted
            else asked - 1
            if asked and method in self.duplicate
            else asked
        )
        end = None if self.page_size is None else start + self.page_size
        return (
            {
                "sum": max(
                    len(value) for value in result.values() if isinstance(value, list)
                )
            }
            | {
                key: value[start:end] if isinstance(value, list) else value
                for key, value in result.items()
                if not isinstance(value, list) or method not in self.missing
            }
            | {"start_index": start if method in self.shifted else asked}
        )


class FakeTransport(TapoKasaTransport):
    """Transport without cipher that hands every request to a FakeDevice.

    fail() queues what happens to the next requests instead of their
    delivery, one item per request: an exception is raised, an integer is
    answered as the error code of the whole request, an object is answered as
    it is, and None delivers the request. A device that does not answer in
    time (TimeoutError) fails the request as the time limit of a real
    transport does. sent holds every request received, failed ones included;
    resets and closes count the calls of reset() and async_close().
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
        sender show up interleaved in the logs. A request that carries a
        name the device gates then waits for its gate.
        """
        self.sent.append(deepcopy(request))
        await asyncio.sleep(0)
        await self.device.async_hold(request)
        if isinstance(
            failure := self._failures.popleft() if self._failures else None, Exception
        ):
            raise failure
        if isinstance(failure, int):
            return {"error_code": failure}
        if failure is not None:
            return deepcopy(failure)
        try:
            return self.device.handle(request)
        except TimeoutError as err:
            raise TapoKasaTimeoutError from err

    @override
    def reset(self) -> None:
        """Count the reset; the transport has no session to forget."""
        self.resets += 1

    @override
    async def async_close(self) -> None:
        """Count the close, then reset like every transport."""
        self.closes += 1
        await super().async_close()


def _dialect(data: JsonObject) -> TapoKasaDialect:
    """Return the dialect the content of a fixture names, the camera one by default."""
    return TapoKasaDialect(data.get("dialect", TapoKasaDialect.CAMERA))


# Content of every fixture, by name, read once for the index below.
_CONTENTS: Final = {name: fixture_content(name) for name in ALL_FIXTURES}

# Fixtures of a hub: devices that answer a child list, even an empty one.
HUB_FIXTURES: Final = tuple(
    name
    for name, data in _CONTENTS.items()
    if CHILD_LIST[_dialect(data)] in data["responses"]
)

# Fixtures of a device of the SMART dialect, and of the camera dialect.
SMART_FIXTURES: Final = tuple(
    name for name, data in _CONTENTS.items() if _dialect(data) is TapoKasaDialect.SMART
)
CAMERA_FIXTURES: Final = tuple(
    name for name, data in _CONTENTS.items() if _dialect(data) is TapoKasaDialect.CAMERA
)


def fixtures_with_child(category: str) -> tuple[str, ...]:
    """Return the fixtures of a hub listing a child of a category or a narrower one."""
    return tuple(
        name
        for name, data in _CONTENTS.items()
        if any(
            _within(entry.get("category"), category)
            for entry in listed_entries(data["responses"], _dialect(data))
        )
    )


# Fixtures of a camera hub that lists cameras apart from its child list.
GENERAL_FIXTURES: Final = tuple(
    name for name, data in _CONTENTS.items() if any(general_entries(data["responses"]))
)

# Fixtures of a device with a lens the integration reads: a camera or a
# doorbell reached directly, or a hub that relays to one. A camera a hub lists
# apart from its child list is never read.
LENSED_FIXTURES: Final = tuple(
    sorted(
        set(CAMERA_FIXTURES)
        .difference(HUB_FIXTURES)
        .union(*map(fixtures_with_child, CAMERA_CATEGORIES))
    )
)
