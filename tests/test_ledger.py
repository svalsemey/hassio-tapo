"""Tests of the facts of the fixtures, of the consumers of the reads and of the load of a hub.

Every component a fixture negotiates and every member its reads answer must
be handled by the integration or set aside in the ledger of tests/ledger.py
with a reason, and the ledger must hold nothing that hides no fact: an entry
hides a fact of our fixtures, or one of the replayed dumps alone, which the
integration does not handle either. Every read of the catalogue must have a
consumer: an entity, a module of the Home Assistant layer, the client
itself, or the diagnostics for the reads kept for them alone. A hub with
every event entity enabled must keep within the load budget of its requests,
and one whose event entities are all disabled must read no trigger log.
"""

import ast
import asyncio
from collections import Counter
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
import json
from math import ceil
import re
from types import ModuleType
from typing import Any, Final
from unittest.mock import patch

from custom_components.tapo_kasa.client import (
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaSnapshot,
    catalog,
)
from custom_components.tapo_kasa.client.models import JsonObject
from custom_components.tapo_kasa.const import (
    DOMAIN,
    EVENT_MIN_DELAY,
    HUB_UPDATE_INTERVAL,
)
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given, strategies as st
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed_exact
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.config_entries import RELOAD_AFTER_UPDATE_DELAY, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import format_mac

from . import ledger
from .conftest import (
    ENTRY_ID,
    STREAM_ACCOUNT,
    advance,
    encryption_of,
    entry_data,
    fixtures_to_set_up,
    identity,
    setup_integration,
    wire_of,
)
from .fake_device import ALL_FIXTURES, BATCH, FakeDevice, fixture_content

# Fixtures the integration sets up, each with every entity enabled.
SET_UP: Final = fixtures_to_set_up()

# Reads that need no consumer besides the client or the diagnostics.
ACCOUNTED_FOR: Final = catalog.INTERNAL_QUERIES | catalog.DIAGNOSTIC_QUERIES

# Link to an issue of the repository, which a planned feature names.
ISSUE_URL: Final = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/issues/[0-9]+")

# Shape of a reason: one line that starts with a capital and ends without a
# period.
REASON: Final = re.compile(r"[A-Z][ -~]*[^.\s]")

# Words that point to documents kept outside the repository, which a reason
# never cites.
OUTSIDE_REFERENCE: Final = re.compile(r"\.md\b|§|\b[A-Z]{1,2}-[0-9]{2}\b|HUBS-PLAN")

# Hub whose load is measured, with the buttons and sensors it pairs.
LOAD_FIXTURE: Final = "hub_h100"

# Time over which the load is measured, and the shortest pause between two
# event cycles.
LOAD_WINDOW: Final = timedelta(minutes=1)
CYCLE_PAUSE: Final = timedelta(seconds=EVENT_MIN_DELAY)

# Step of the clock during the measure: a tenth of the shortest pause, so
# that cycles closer together than that pause fall on instants of their own,
# and are counted one by one rather than as one per step. The pause in steps
# is the least distance between the instants of two cycles.
LOAD_STEP: Final = CYCLE_PAUSE / 10
CYCLE_STEPS: Final = CYCLE_PAUSE // LOAD_STEP

# Time the setup starts from, on a whole second. Home Assistant schedules a
# refresh a fraction of a second after a whole second, and the time changes
# the setup fires take a timer due within the next half second as due: a
# fixed start keeps the instants of the refreshes the same in every run.
LOAD_START: Final = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)

# Most refreshes of the hub and most cycles of reads of the trigger logs in
# the window: the budget a change must not exceed.
MAX_POLLS: Final = 12
MAX_CYCLES: Final = 60

# Method of a page of a trigger log.
TRIGGER_LOGS: Final = catalog.trigger_logs(0, 1).method

# Most requests a SMART hub takes in one batch.
HUB_BATCH: Final = 5

# Devices of the measured hub that keep a trigger log, whose pages one cycle
# reads in as few batches as the hub takes, and the pages of its child list,
# which one refresh reads after the identity of the hub.
LOGGED_DEVICES: Final = 9
CYCLE_REQUESTS: Final = ceil(LOGGED_DEVICES / HUB_BATCH)
LIST_PAGES: Final = 2


async def _record(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, entry: MockConfigEntry
) -> ledger.HandledRecorder:
    """Set up an entry and refresh it once, recording what the integration reads."""
    with ledger.HandledRecorder() as recorder:
        await setup_integration(hass, entry)
        await advance(hass, freezer)
    assert entry.state is ConfigEntryState.LOADED
    return recorder


def _unhandled(
    name: str, recorder: ledger.HandledRecorder
) -> frozenset[ledger.FactPath]:
    """Return the members of a fixture the integration did not handle in a run."""
    return ledger.unhandled(
        ledger.facts(fixture_content(name)), ledger.static_paths() | recorder.paths
    )


def _texts(paths: Iterable[ledger.FactPath]) -> list[str]:
    """Return paths written as the ledger writes them, sorted."""
    return sorted(map(ledger.text, paths))


# Identity of a made-up camera, whose snapshots the recorder reads.
INFO: Final = TapoKasaDeviceInfo(
    device_id="0000000000000000000000000000000000000001",
    mac="",
    model="C100",
    name="Test camera",
    device_type="SMART.IPCAMERA",
    kind=TapoKasaDeviceKind.CAMERA,
    dialect=TapoKasaDialect.CAMERA,
    hw_version=None,
    sw_version=None,
)

# Made-up fixture content with every shape the walk of the facts meets: meta
# members, empty objects and lists, lists of values and of objects, a lens
# section, a selection by parameters, a list served one element per call, a
# refusal, a write, the negotiation and a paired device.
CONTENT: Final = {
    "responses": {
        "getThing": {
            "section": {
                "value": 1,
                ".meta": 2,
                "empty_list": [],
                "empty_object": {},
                "mixed": [{"inner": 1}, 3],
            },
            "lens_chn": {"chn1": {"first": 1}, "chn2": {"second": 2}},
        },
        "setThing": {"written": 1},
        "component_nego": {"component_list": [{"id": "led", "ver_code": 1}]},
        "getSelected": {
            "by_params": [
                {"params": {"mac": "02-00-00-00-00-01"}, "response": {"picked": 1}},
                {"params": {}, "response": -40106},
                "odd",
            ]
        },
        "getServed": [{"first_call": 1}, {"second_call": 2}],
        "getRefused": -40210,
    },
    "children": {"child": {"responses": {"get_device_info": {"nickname": None}}}},
}

# Paths of the facts of CONTENT.
CONTENT_FACTS: Final = [
    "component_nego/component_list/[]/id",
    "component_nego/component_list/[]/ver_code",
    "getSelected/picked",
    "getServed/first_call",
    "getServed/second_call",
    "getThing/lens/first",
    "getThing/lens/second",
    "getThing/section/empty_list/[]",
    "getThing/section/empty_object",
    "getThing/section/mixed/[]",
    "getThing/section/mixed/[]/inner",
    "getThing/section/value",
    "get_device_info/nickname",
]

# Made-up module source with every form of read and component test the scan
# of the syntax meets, and the constants of its module.
SOURCE: Final = """
snapshot.get(catalog.TIMEZONE, "system", NAME, *STEPS)
snapshot.get(catalog.TIMEZONE, *UNKNOWN)
snapshot.get(catalog.TIMEZONE, step)
snapshot.get(catalog.TIMEZONE, *MIXED)
snapshot.get(catalog.TIMEZONE, 0)
snapshot.get(catalog.CHILD_ENTRY, "temp_unit")
snapshot.get(NOT_A_QUERY, "value")
snapshot.get(queries[0], "value")
snapshot.get()
values[0].get(catalog.CLOCK)
"led" in info.components
"time" not in components
COMPONENT in components
info.components.get(OTHER, 0)
"other" in others
"called" in get_components()
info.components.get(variable)
"""
MODULE_CONSTANTS: Final = {
    "catalog": catalog,
    "NAME": "basic",
    "STEPS": ("zone_id",),
    "MIXED": ("system", 1),
    "NOT_A_QUERY": "query",
    "COMPONENT": "ptz",
    "OTHER": "siren",
}


def _module() -> ModuleType:
    """Return a module that holds the constants of SOURCE."""
    module = ModuleType("synthetic")
    for name, value in MODULE_CONSTANTS.items():
        setattr(module, name, value)
    return module


def test_facts_of_a_content() -> None:
    """Test the facts of a content, of every shape, and of a paired device."""
    assert _texts(ledger.facts(CONTENT)) == CONTENT_FACTS


def test_components_of_a_content() -> None:
    """Test the components of both dialects, of the children too, odd items left out."""
    camera_list = [{"name": "ptz", "version": 1}, {"version": 1}, "odd"]
    assert ledger.components(
        {
            "responses": {
                "getAppComponentList": {
                    "app_component": {"app_component_list": camera_list}
                },
                "getChildDeviceComponentList": {
                    "child_component_list": [
                        {"component_list": [{"name": "siren"}]},
                        "odd",
                    ]
                },
                "get_child_device_component_list": {
                    "child_component_list": [{"component_list": [{"id": "trv"}]}]
                },
                "component_nego": {"component_list": {"id": "not a list"}},
            },
            "children": {"child": CONTENT},
        }
    ) == {"ptz", "siren", "trv", "led"}
    assert ledger.components({"responses": {"getAppComponentList": None}}) == set()


# Any JSON value of a fixture, with member names that meet the special
# cases of the walk: meta members, lens sections and selections.
JSON_VALUES: Final = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=5),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(
            st.sampled_from(
                [".meta", "lens_chn", "by_params", "response", "name", "id"]
            )
            | st.text(max_size=5),
            inner,
            max_size=3,
        )
    ),
    max_leaves=20,
)

# Any response table, with reads, writes and the lists of components.
RESPONSES: Final = st.dictionaries(
    st.sampled_from(
        [
            "getThing",
            "get_thing",
            "setThing",
            "component_nego",
            "getAppComponentList",
            "get_child_device_component_list",
        ]
    ),
    JSON_VALUES,
    max_size=4,
)


@given(
    st.fixed_dictionaries(
        {"responses": RESPONSES},
        optional={"children": st.dictionaries(st.text(max_size=3), JSON_VALUES)},
    )
)
def test_walks_of_any_content(content: JsonObject) -> None:
    """Test that the walks of a content of any shape never fail.

    Every fact starts with a read of the table and holds no meta member.
    """
    for path in ledger.facts(content):
        assert ledger.is_read(path[0])
        assert not any(step.startswith(ledger.META_PREFIX) for step in path[1:])
    assert all(isinstance(name, str) for name in ledger.components(content))


@pytest.mark.parametrize(
    ("handled", "path", "reached", "covered"),
    [
        (("get", "a"), ("get", "a", "b"), True, True),
        (("get", ledger.ANY, "b"), ("get", "x", "b"), True, True),
        (("get", "a", "b"), ("get", "a"), True, False),
        (("get", "a"), ("get", "b"), False, False),
        (("get",), ("other",), False, False),
    ],
)
def test_reaches_and_covers(
    handled: ledger.FactPath, path: ledger.FactPath, reached: bool, covered: bool
) -> None:
    """Test that a handled path reaches what it leads to or goes through."""
    assert ledger.reaches(handled, path) is reached
    assert ledger.covers(handled, path) is covered


def test_unhandled_and_ignored() -> None:
    """Test the facts left unhandled and the entry of the ledger that covers them."""
    dst = ("getDstRule", "system", "dst", "enabled")
    other = ("getOther", "value")
    assert ledger.unhandled({dst, other}, [("getOther",)]) == {dst}
    assert ledger.ignored_member(dst) == "getDstRule"
    assert ledger.ignored_member(other) is None
    assert ledger.split(ledger.text(dst)) == dst


def test_scan_of_a_module() -> None:
    """Test the reads and the component tests the syntax of a module tells."""
    module, tree = _module(), ast.parse(SOURCE)
    assert sorted(ledger.reads_in(module, tree)) == sorted(
        [
            ("getTimezone", "system", "basic", "zone_id"),
            *((*root, "temp_unit") for root in ledger.ENTRY_ROOTS),
            ("getClockStatus",),
        ]
    )
    assert set(ledger.components_in(module, tree)) == {"led", "time", "ptz", "siren"}


def test_recorder() -> None:
    """Test that the recorder records each member read, and only while it runs."""
    snapshot = TapoKasaSnapshot(
        info=INFO,
        values={
            catalog.TIMEZONE.key: {
                "system": {
                    "scalar": 1,
                    "present": 2,
                    "tested": 3,
                    "empty": {},
                    "values": ["a", "b"],
                    "objects": [{"first": 1}, {"second": 2}, {"third": 3}],
                    "nested": {"inner": 4},
                }
            },
            catalog.CHILD_ENTRY.key: {"temp_unit": "celsius"},
        },
    )
    with ledger.HandledRecorder() as recorder:
        assert snapshot.get(catalog.TIMEZONE, "absent") is None
        section = snapshot.get(catalog.TIMEZONE, "system")
        assert section["scalar"] == 1
        assert section.get("present") == 2
        assert section.get("missing", 0) == 0
        assert "tested" in section
        assert 1 not in section
        assert section["empty"] == {}
        assert section["values"] == ["a", "b"]
        assert [item["first"] for item in section["objects"][:1]] == [1]
        assert section["objects"][1].get("second") == 2
        assert [dict(item.items()) for item in section["objects"]][2] == {"third": 3}
        assert list(section["nested"].values()) == [4]
        assert snapshot.get(catalog.CHILD_ENTRY, "temp_unit") == "celsius"
    assert snapshot.get(catalog.TIMEZONE, "system", "scalar") == 1
    assert recorder.queries == {catalog.TIMEZONE.key, catalog.CHILD_ENTRY.key}
    assert _texts(recorder.paths) == sorted(
        [
            *(
                f"getTimezone/system/{member}"
                for member in (
                    "empty",
                    "nested/inner",
                    "objects/[]/first",
                    "objects/[]/second",
                    "objects/[]/third",
                    "present",
                    "scalar",
                    "tested",
                    "values/[]",
                )
            ),
            *(ledger.text((*root, "temp_unit")) for root in ledger.ENTRY_ROOTS),
        ]
    )


@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
def test_components_handled_or_ignored(fixture_name: str) -> None:
    """Test that every component of a fixture is handled or in the ledger."""
    assert (
        sorted(
            ledger.components(fixture_content(fixture_name))
            - ledger.static_components()
            - ledger.IGNORED_COMPONENTS.keys()
        )
        == []
    )


@pytest.mark.parametrize("fixture_name", SET_UP)
@pytest.mark.parametrize("stream_account", [True])
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_members_handled_or_ignored(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fixture_name: str,
) -> None:
    """Test that every member of a fixture is handled or in the ledger."""
    recorder = await _record(hass, freezer, mock_config_entry)
    assert (
        _texts(
            path
            for path in _unhandled(fixture_name, recorder)
            if ledger.ignored_member(path) is None
        )
        == []
    )


@pytest.mark.parametrize("fixture_name", SET_UP)
@pytest.mark.parametrize("stream_account", [True])
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_snapshots_hold_consumed_reads(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that every read a snapshot holds has a consumer."""
    recorder = await _record(hass, freezer, mock_config_entry)
    keys = {query.key for query in ACCOUNTED_FOR | ledger.consumed_queries()}
    held = {
        key
        for coordinator in mock_config_entry.runtime_data.coordinators.values()
        for key in coordinator.data.values
    }
    assert held
    assert sorted(held - keys) == []
    assert sorted(recorder.queries - keys) == []


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_ledger_is_minimal(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test that every entry of the ledger hides a fact of our fixtures.

    Each fixture is set up in turn, so that what the integration reads in
    any of them counts as handled. An entry for the replayed dumps alone
    hides none of them.
    """
    hidden: set[str] = set()
    for name in SET_UP:
        device = FakeDevice.load(name)
        encryption = encryption_of(device)
        wire_of(aioclient_mock, device, encryption)
        entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id=ENTRY_ID,
            unique_id=format_mac(identity(device)["mac"]),
            title=name,
            data=entry_data(device, encryption, **STREAM_ACCOUNT),
        )
        recorder = await _record(hass, freezer, entry)
        assert await hass.config_entries.async_remove(ENTRY_ID)
        aioclient_mock.clear_requests()
        hidden.update(
            entry
            for path in _unhandled(name, recorder)
            if (entry := ledger.ignored_member(path)) is not None
        )
    negotiated = frozenset().union(
        *map(ledger.components, map(fixture_content, ALL_FIXTURES))
    )
    corpus_members = ledger.CORPUS_MEMBERS.keys()
    corpus_components = ledger.CORPUS_COMPONENTS.keys()
    assert sorted(ledger.IGNORED_MEMBERS.keys() - corpus_members - hidden) == []
    assert sorted(corpus_members & hidden) == []
    assert (
        sorted(
            ledger.IGNORED_COMPONENTS.keys()
            - corpus_components
            - (negotiated - ledger.static_components())
        )
        == []
    )
    assert sorted(corpus_components & negotiated) == []


def test_corpus_entries_unhandled() -> None:
    """Test that the entries for the replayed dumps alone hide what nothing handles.

    They belong to the ledger, and neither a component nor a path the
    integration handles statically falls under one of them.
    """
    assert ledger.IGNORED_COMPONENTS.items() >= ledger.CORPUS_COMPONENTS.items()
    assert ledger.IGNORED_MEMBERS.items() >= ledger.CORPUS_MEMBERS.items()
    assert sorted(ledger.CORPUS_COMPONENTS.keys() & ledger.static_components()) == []
    assert [
        (entry, ledger.text(path))
        for entry in ledger.CORPUS_MEMBERS
        for path in ledger.static_paths()
        if ledger.reaches(path, ledger.split(entry))
    ] == []


def test_ledger_entries() -> None:
    """Test that every entry of the ledger names a fact and no entry holds another."""
    paths = [ledger.split(entry) for entry in ledger.IGNORED_MEMBERS]
    assert [
        ledger.text(path)
        for path in paths
        if not all(path) or ledger.ANY in path or not ledger.is_read(path[0])
    ] == []
    assert [
        (ledger.text(outer), ledger.text(inner))
        for outer in paths
        for inner in paths
        if outer != inner and ledger.covers(outer, inner)
    ] == []
    assert [
        name
        for name in ledger.IGNORED_COMPONENTS
        if not name or ledger.SEPARATOR in name
    ] == []


def test_ledger_reasons() -> None:
    """Test that every reason is one English sentence of a known kind.

    A planned feature names its issue, and no reason cites a document kept
    outside the repository.
    """
    assert [
        (entry, ignored)
        for entry, ignored in (
            *ledger.IGNORED_COMPONENTS.items(),
            *ledger.IGNORED_MEMBERS.items(),
        )
        if not isinstance(ignored.kind, ledger.IgnoreKind)
        or not REASON.fullmatch(ignored.reason)
        or OUTSIDE_REFERENCE.search(ignored.reason)
        or (
            ignored.kind is ledger.IgnoreKind.PLANNED
            and not ISSUE_URL.search(ignored.reason)
        )
    ] == []


def test_every_read_has_a_consumer() -> None:
    """Test that every read of the catalogue is consumed or kept for a reason."""
    assert [
        query.key
        for query in ledger.ALL_QUERIES
        if query not in ACCOUNTED_FOR | ledger.consumed_queries()
    ] == []


def test_read_sets_of_the_catalogue() -> None:
    """Test that the reads kept for the client or the diagnostics are consistent.

    They belong to the catalogue, a read kept for the diagnostics alone has
    no other consumer, and a read out of the refreshes serves the client.
    """
    refreshed = {*catalog.CAMERA_QUERIES, *catalog.SMART_QUERIES}
    assert set(ledger.ALL_QUERIES) >= ACCOUNTED_FOR
    assert not catalog.DIAGNOSTIC_QUERIES & (
        catalog.INTERNAL_QUERIES | ledger.consumed_queries()
    )
    assert not refreshed & set(catalog.UNREFRESHED_QUERIES)
    assert set(catalog.UNREFRESHED_QUERIES) <= catalog.INTERNAL_QUERIES


@dataclass(slots=True)
class _Flight:
    """HTTP requests in flight at once: now and at most."""

    now: int = 0
    peak: int = 0


@contextmanager
def _in_flight(aioclient_mock: AiohttpClientMocker) -> Generator[_Flight]:
    """Count the HTTP requests in flight while the context lasts.

    Each request yields to the event loop before it is answered, so that a
    request sent meanwhile is seen in flight with it.
    """
    flight = _Flight()
    original = aioclient_mock.match_request

    async def match_request(*args: Any, **kwargs: Any) -> Any:
        """Answer a request, counting it while it is in flight."""
        flight.now += 1
        flight.peak = max(flight.peak, flight.now)
        try:
            await asyncio.sleep(0)
            return await original(*args, **kwargs)
        finally:
            flight.now -= 1

    with patch.object(aioclient_mock, "match_request", match_request):
        yield flight


def _due(method: str) -> int:
    """Return how many times a read relayed to a paired device is due in the window.

    A read without an interval is due at each refresh of the hub.
    """
    return max(
        (
            int(
                LOAD_WINDOW.total_seconds()
                // (query.interval or HUB_UPDATE_INTERVAL.total_seconds())
            )
            for query in (*catalog.CAMERA_QUERIES, *catalog.SMART_QUERIES)
            if query.method == method and query.children
        ),
        default=0,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class _Load:
    """What a hub received during the window."""

    # Reads relayed to each paired device, by method.
    relayed: dict[str, Counter[str]]
    # Methods the hub ran for itself, by method.
    own: Counter[str]
    # Requests that reached the hub at each instant of the window, each a
    # batch, a relay or a single method.
    instants: list[list[JsonObject]]


async def _measure(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hub: FakeDevice
) -> _Load:
    """Let the window pass and return what the hub received meanwhile.

    The clock stands still while what a step of the clock makes due runs,
    so that the requests sent during a step are those of one instant. Each
    step runs the timers due by its instant and none later, unlike the time
    changes of the other tests, which also run the timers due within the
    next half second: a cycle then runs at the instant it is planned for,
    never earlier.
    """
    calls = len(hub.calls)
    relayed = {device_id: len(child.calls) for device_id, child in hub.children.items()}
    instants: list[list[JsonObject]] = []
    for _ in range(LOAD_WINDOW // LOAD_STEP):
        sent = len(hub.wire)
        freezer.tick(LOAD_STEP)
        async_fire_time_changed_exact(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        instants.append(hub.wire[sent:])
    return _Load(
        relayed={
            device_id: Counter(
                call.method for call in child.calls[relayed[device_id] :]
            )
            for device_id, child in hub.children.items()
        },
        own=Counter(call.method for call in hub.calls[calls:]),
        instants=instants,
    )


def _carrying(load: _Load, method: str) -> dict[int, list[JsonObject]]:
    """Return the requests that carry a method, by instant, at the instants with some.

    An instant is its position in the window, in steps of the clock. A
    request carries a method it runs alone, relays or holds in a batch.
    """
    return {
        instant: found
        for instant, sent in enumerate(load.instants)
        if (
            found := [
                request for request in sent if f'"{method}"' in json.dumps(request)
            ]
        )
    }


def test_reads_due_in_the_window() -> None:
    """Test the count of the relayed reads due in the window, by their interval."""
    every_refresh = next(
        query
        for query in catalog.SMART_QUERIES
        if query.children and query.interval is None
    )
    assert _due(every_refresh.method) == LOAD_WINDOW // HUB_UPDATE_INTERVAL
    assert _due(catalog.SMART_USAGE.method) == 0
    assert _due(TRIGGER_LOGS) == 0


@pytest.mark.parametrize("fixture_name", [LOAD_FIXTURE])
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_load_budget(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test the load of a hub whose every event entity is enabled.

    In a minute, the hub is refreshed at most twelve times and the trigger
    logs are read in at most sixty cycles, two cycles never closer together
    than the shortest pause. A refresh reads the identity of the hub and
    every page of its child list, and the hub runs nothing else for itself;
    a cycle reads the log of every device that keeps one, once, in batches
    since the hub takes them. Requests are counted instant by instant, at
    instants much closer together than the cycles, so that cycles or
    refreshes that come more often, a refresh or a cycle repeated at the
    same instant, or one that takes more requests, fail the test. No read
    is relayed to a paired device before it is due, and the requests go one
    at a time.
    """
    freezer.move_to(LOAD_START)
    with _in_flight(aioclient_mock) as flight:
        await setup_integration(hass, mock_config_entry)
        await advance(hass, freezer, CYCLE_PAUSE)
        load = await _measure(hass, freezer, fake_device)
    cycles = _carrying(load, TRIGGER_LOGS)
    refreshes = _carrying(load, catalog.SMART_CHILD_DEVICES.method)
    assert flight.peak == 1
    assert mock_config_entry.runtime_data.triggers.batching is True
    assert 0 < len(cycles) <= MAX_CYCLES
    assert all(later - earlier >= CYCLE_STEPS for earlier, later in pairwise(cycles))
    assert all(
        request["method"] == BATCH for batches in cycles.values() for request in batches
    )
    assert {
        (len(batches), json.dumps(batches).count(f'"{TRIGGER_LOGS}"'))
        for batches in cycles.values()
    } == {(CYCLE_REQUESTS, LOGGED_DEVICES)}
    assert [
        reads[TRIGGER_LOGS] for reads in load.relayed.values() if reads[TRIGGER_LOGS]
    ] == [len(cycles)] * LOGGED_DEVICES
    assert 0 < len(refreshes) <= MAX_POLLS
    assert {len(pages) for pages in refreshes.values()} == {LIST_PAGES}
    assert load.own == {
        catalog.SMART_INFO.method: len(refreshes),
        catalog.SMART_CHILD_DEVICES.method: LIST_PAGES * len(refreshes),
    }
    assert sum(map(len, load.instants)) == CYCLE_REQUESTS * len(cycles) + (
        1 + LIST_PAGES
    ) * len(refreshes)
    assert {
        device_id: overdue
        for device_id, reads in load.relayed.items()
        if (
            overdue := {
                method: count
                for method, count in reads.items()
                if method != TRIGGER_LOGS and count > _due(method)
            }
        )
    } == {}


@pytest.mark.parametrize("fixture_name", [LOAD_FIXTURE])
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_no_trigger_log_without_event_entity(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that no trigger log is read once every event entity is disabled."""
    freezer.move_to(LOAD_START)
    await setup_integration(hass, mock_config_entry)
    events = [
        entry.entity_id
        for entry in er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
        if entry.domain == Platform.EVENT
    ]
    assert events
    for entity_id in events:
        entity_registry.async_update_entity(
            entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
    await advance(hass, freezer, timedelta(seconds=RELOAD_AFTER_UPDATE_DELAY + 1))
    assert mock_config_entry.state is ConfigEntryState.LOADED
    load = await _measure(hass, freezer, fake_device)
    assert sum(reads[TRIGGER_LOGS] for reads in load.relayed.values()) == 0
    assert _carrying(load, TRIGGER_LOGS) == {}
