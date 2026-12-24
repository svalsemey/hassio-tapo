"""Layers of the platform tests generated from the entity descriptions.

Each platform module of the tests runs these checks over every fixture, so
that a new fixture or a new description joins them without a list to keep
by hand.

assert_state_follows_device changes, for each entity a platform shows a
value of the device with, the value its description reads in the answers of
the simulated device, to one that changes what the entity shows: the
complement of a boolean, a neighbour of a number, another spelling of a
text, an option of the entity, or a member of an object the value is
derived from. The time then moves on until the device is read again, and
the state must show the value the way the entity renders the latest
snapshot; the value is then put back, and the state follows it back. The
entities of different devices change together, those of one device one
after the other. The device then stops answering, which makes every entity
of the platform unavailable, and once it answers again every entity shows
what the device reports, the state it showed before when the entity
renders the same answer the same way at any time.

The answers change on their way out of the simulated device, after its
table, its selections and its pages answered, so that every form of table
changes the same way. The value is found in the answer by the path of the
description, through the per-lens form of a section the snapshot reads in
the single-lens form, and in the entry a hub lists a device with for the
reads of that entry.

assert_writes calls, for each entity of a platform that writes to a
device, the action a platform module picks from its state, and compares the
writes the simulated devices received with a snapshot: a write may go to the
device of the entity or, for a pairing, to its hub. The read of the value
must follow unless the description sends none, and devices that refuse
every write must make the action raise a translated error of the
integration, whichever request the entity sends, a fallback included. The
captures of the fixtures hold the answers of reads and of a few writes
only: a write they hold no answer for is accepted the way the device
accepts any. The entry is reloaded with the original answers after the
refusal and after the write, so that neither changes what the next one
starts from.
"""

from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager, suppress
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from datetime import timedelta
from functools import cache, partial
from operator import attrgetter
import re
from time import time
from typing import Any, Final
from unittest.mock import patch

from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDialect,
    TapoKasaQuery,
    TapoKasaSnapshot,
    as_object,
    catalog,
)
from custom_components.tapo_kasa.const import DOMAIN, UPDATE_INTERVAL
from custom_components.tapo_kasa.entity import (
    MEMBER,
    TapoKasaEntity,
    TapoKasaWriteEntity,
)
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from syrupy.assertion import SnapshotAssertion

from homeassistant.const import (
    ATTR_ASSUMED_STATE,
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import async_get_platforms

from .conftest import REFUSED, advance
from .fake_device import (
    ALL_FIXTURES,
    BATCH,
    CHILD_LIST,
    RELAYS,
    FakeCall,
    FakeDevice,
    FakeResult,
    _is_read,
    fixture_content,
    listed_entries,
)
from .test_translations import STRINGS

# Step of a path inside an answer: a member of an object or an index of a list.
type Step = str | int

# What an entity shows: its state and its attributes.
type Shown = tuple[str, dict[str, Any]]

# Action a platform module picks to change an entity from its state: the
# service and its data, None for an entity it cannot change.
type Action = Callable[[State], tuple[str, dict[str, Any]] | None]

# Refreshes in a row a change of an answer waits for at most while no entity
# shows its own, since a read with an interval can be deferred to a later
# refresh.
_ATTEMPTS: Final = 8

# Read of the value of a description -> the reads the value may come from:
# the alarm settings of a camera come from the first of their places that
# answers.
_SOURCES: Final = {
    query: frozenset(source for source, _ in catalog.ALARM_SOURCES)
    for query, _ in catalog.ALARM_SOURCES
}

# Texts an answer spells a setting with, each with another one of its kind.
_SWAPS: Final = {
    "on": "off",
    "off": "on",
    "true": "false",
    "false": "true",
    "1": "0",
    "0": "1",
    "auto": "manual",
    "manual": "auto",
}

# First number written in a text, which a neighbour replaces.
_NUMBER: Final = re.compile(r"-?\d+(?:\.\d+)?")

# Steps a number moves by to a neighbour, the first ones preferred.
_DELTAS: Final = (1, -1, 10, -10, 3600, 100)

# Seconds ahead of now of the instant a number read as a time is given: more
# than the time the longest read takes to come back, a day, several times.
_AHEAD: Final = 30 * 86400

# Reads of the catalogue by the key their results are filed under.
_QUERIES: Final = {
    query.key: query
    for query in vars(catalog).values()
    if isinstance(query, TapoKasaQuery)
}

# Keys of the translated errors of the integration.
_ERRORS: Final = frozenset(STRINGS["exceptions"])

# Methods that carry other requests, a batch or a relay to a paired device,
# which the requests they carry answer for.
_CARRIERS: Final = frozenset({BATCH, *(relay for relay, _, _ in RELAYS.values())})


def _resolved(entity: TapoKasaEntity) -> tuple[str, ...]:
    """Return the path of the value of an entity, with its member in place."""
    return tuple(
        entity.member if step == MEMBER and entity.member is not None else step
        for step in entity.entity_description.path
    )


def _origin(
    entity: TapoKasaEntity, snapshot: TapoKasaSnapshot
) -> tuple[TapoKasaQuery, tuple[Step, ...]]:
    """Return the read and the path the value of an entity comes from in a snapshot.

    A description with fallbacks reads its value from the first of its
    places that holds one, and from its own read when none does.
    """
    description = entity.entity_description
    own = (description.query, _resolved(entity))
    return next(
        (
            (query, (*path,))
            for query, path in (own, *getattr(description, "fallbacks", ()))
            if _get(snapshot.values.get(query.key), path) is not None
        ),
        own,
    )


def _get(value: Any, path: Sequence[Step]) -> Any:
    """Return the value at a path inside a JSON value, None when absent."""
    for step in path:
        if isinstance(step, int) and isinstance(value, list) and step < len(value):
            value = value[step]
        elif isinstance(step, str) and isinstance(value, dict):
            value = value.get(step)
        else:
            return None
    return value


def _put(value: Any, path: Sequence[Step], new: Any) -> Any:
    """Return a JSON value with the value at a path replaced.

    A section a snapshot reads in the single-lens form is found in the
    per-lens form too, under the main lens or the only lens answered. A step
    the value lacks raises KeyError.
    """
    if not path:
        return new
    step, *rest = path
    if isinstance(value, list) and isinstance(step, int):
        return [
            _put(item, rest, new) if index == step else item
            for index, item in enumerate(value)
        ]
    lensed = f"{step}{catalog.LENS_SUFFIX}"
    if step in value or not isinstance(value.get(lensed), dict):
        return {**value, step: _put(value[step], rest, new)}
    lenses = value[lensed]
    lens = str(catalog.MAIN_LENS) if str(catalog.MAIN_LENS) in lenses else [*lenses][0]
    return {**value, lensed: {**lenses, lens: _put(lenses[lens], rest, new)}}


def _texts(text: str) -> Iterator[str]:
    """Yield other spellings of a text.

    These are its counterpart, a neighbour of the number it holds, and last
    the text with a digit added, for a text shown as it is.
    """
    if text in _SWAPS:
        yield _SWAPS[text]
    if number := _NUMBER.search(text):
        for delta in _DELTAS:
            value = float(number[0]) + delta
            written = f"{value:g}" if "." in number[0] else str(int(value))
            yield f"{text[: number.start()]}{written}{text[number.end() :]}"
    yield f"{text}1"


def _collect(value: Any, member: str | None, seen: dict[str, dict[Any, None]]) -> None:
    """Collect the values a JSON value holds under each member name, in order."""
    if isinstance(value, dict):
        for key, item in value.items():
            _collect(item, key, seen)
    elif isinstance(value, list):
        for item in value:
            _collect(item, member, seen)
    elif member is not None and isinstance(value, str | int | float):
        seen.setdefault(member, {})[value] = None


@cache
def _observed() -> Mapping[str, tuple[Any, ...]]:
    """Return the values the fixtures answer under each member name."""
    seen: dict[str, dict[Any, None]] = {}
    for name in ALL_FIXTURES:
        _collect(fixture_content(name), None, seen)
    return {member: (*values,) for member, values in seen.items()}


def _variants(
    value: Any, member: str | None = None
) -> Iterator[tuple[tuple[Step, ...], Any]]:
    """Yield the changes of a JSON value worth trying, as a path and a new value.

    A value the fixtures answer under the same member name comes first, as
    the likeliest to be one the entity takes, then a neighbour of a number,
    and an instant to come for a number read as Unix seconds, or another
    spelling of a text. A list also loses each of its elements in turn, and
    gains each value the fixtures list under the same member name.
    """
    match value:
        case bool():
            yield (), not value
        case int() | float() | str():
            yield from (
                ((), other)
                for other in _observed().get(member or "", ())
                if type(other) is type(value) and other != value
            )
            if isinstance(value, str):
                yield from (((), text) for text in _texts(value))
            else:
                yield from (((), value + delta) for delta in _DELTAS)
                yield (), int(time()) + _AHEAD
        case dict():
            for key, item in value.items():
                yield from (((key, *path), new) for path, new in _variants(item, key))
        case list():
            for index, item in enumerate(value):
                yield from (
                    ((index, *path), new) for path, new in _variants(item, member)
                )
                yield (), [*value[:index], *value[index + 1 :]]
            yield from (
                ((), [*value, other])
                for other in _observed().get(member or "", ())
                if other not in value
            )


def _declared(entity: TapoKasaEntity) -> Iterator[Any]:
    """Yield the values the description of an entity compares with or writes.

    These are the value a switch is on at, the values its writes encode for
    either state, each option or either bound, and the choices behind the
    options of a select.
    """
    description = entity.entity_description
    if (on_value := getattr(description, "on_value", None)) is not None:
        yield on_value
    if (encode := getattr(description, "encode_fn", None)) is not None:
        for value in (
            True,
            False,
            *(getattr(entity, "options", None) or ()),
            *(
                getattr(entity, bound)
                for bound in ("native_min_value", "native_max_value")
                if hasattr(entity, bound)
            ),
        ):
            with suppress(KeyError, TypeError, ValueError):
                yield encode(value)
    yield from getattr(entity, "_choices", {}).values()


def _shown(state: State | None) -> Shown:
    """Return what the state machine shows of an entity that exists."""
    assert state is not None
    return state.state, dict(state.attributes)


def _rendered(entity: TapoKasaEntity, snapshot: TapoKasaSnapshot) -> Shown:
    """Return what an entity shows of a snapshot, the entity left as it is."""
    clone = copy(entity)
    clone._apply(snapshot)
    calculated = clone._async_calculate_state()
    return calculated.state, dict(calculated.attributes)


def _with(
    snapshot: TapoKasaSnapshot, key: str, path: Sequence[Step], new: Any
) -> TapoKasaSnapshot:
    """Return a snapshot with one value of a read replaced."""
    return replace(
        snapshot, values={**snapshot.values, key: _put(snapshot.values[key], path, new)}
    )


def _valid(entity: TapoKasaEntity, shown: Shown) -> bool:
    """Tell whether an entity shows a state among those it can take."""
    state, attributes = shown
    if state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
        return False
    if (options := attributes.get("options")) is not None:
        return state in options
    if "min" in attributes and "max" in attributes:
        with suppress(ValueError):
            return attributes["min"] <= float(state) <= attributes["max"]
        return False
    return True


@dataclass(frozen=True, slots=True, kw_only=True)
class _Change:
    """Change of one value in the answers of a simulated device.

    The answers changed are those of the method whose parameters hold the
    pattern, or of the list of a hub for the entry of the listed device: the
    child list, or the list found under entries.
    """

    method: str
    pattern: Any
    listed: str | None
    path: tuple[Step, ...]
    value: Any
    entries: tuple[str, ...] = (catalog.CHILD_LIST_KEY,)

    def applies(self, method: str, params: Any) -> bool:
        """Tell whether a call of a method has its answer changed."""
        return method == self.method and _holds(params, self.pattern)

    def apply(self, result: JsonObject) -> JsonObject:
        """Return a result with the change made."""
        if self.listed is None:
            changed: JsonObject = _put(result, self.path, self.value)
            return changed
        *section, member = self.entries
        holder = as_object(_get(result, section))
        listed: JsonObject = _put(
            result,
            section,
            holder
            | {
                member: [
                    _put(entry, self.path, self.value)
                    if isinstance(entry, dict) and entry.get("device_id") == self.listed
                    else entry
                    for entry in holder.get(member, ())
                ]
            },
        )
        return listed


def _holds(params: Any, pattern: Any) -> bool:
    """Tell whether parameters hold a pattern: each of its members, or its value.

    No pattern is held by any parameters.
    """
    if pattern is None:
        return True
    if isinstance(pattern, dict):
        return isinstance(params, dict) and all(
            key in params and _holds(params[key], item) for key, item in pattern.items()
        )
    return bool(params == pattern)


class _Answers:
    """Changes of the answers of simulated devices, made as the answers leave."""

    def __init__(self, devices: Sequence[FakeDevice], stack: ExitStack) -> None:
        """Make the answers of the devices go through the changes in force."""
        self.changes: dict[int, list[_Change]] = {id(device): [] for device in devices}
        for device in devices:
            stack.enter_context(
                patch.object(device, "_run", partial(self._run, device, device._run))
            )

    def _run(
        self,
        device: FakeDevice,
        run: Callable[[str, Any], JsonObject],
        method: str,
        params: Any,
    ) -> JsonObject:
        """Run a method of a device, then make the changes of its answer."""
        answer = run(method, params)
        for change in self.changes[id(device)]:
            if isinstance(result := answer.get("result"), dict) and change.applies(
                method, params
            ):
                answer = answer | {"result": change.apply(result)}
        return answer


@dataclass(slots=True, kw_only=True)
class _Followed:
    """Entity whose shown value follows one value of the answers of a device."""

    entity: TapoKasaEntity
    holder: FakeDevice
    change: _Change
    query: TapoKasaQuery
    path: tuple[Step, ...]
    original: Any
    shown: Shown | None = None

    @property
    def entity_id(self) -> str:
        """Return the entity id of the entity."""
        return self.entity.entity_id

    def read(self) -> Any:
        """Return the value the latest snapshot of the entity holds."""
        return _get(self.entity.coordinator.data.values.get(self.query.key), self.path)


def entities_of(
    hass: HomeAssistant, entry: MockConfigEntry, domain: str
) -> list[TapoKasaEntity]:
    """Return the entities of a platform for an entry, by entity id."""
    return sorted(
        (
            entity
            for platform in async_get_platforms(hass, DOMAIN)
            if platform.domain == domain and platform.config_entry is entry
            for entity in platform.entities.values()
            if isinstance(entity, TapoKasaEntity)
        ),
        key=attrgetter("entity_id"),
    )


def _devices(device: FakeDevice) -> dict[str, FakeDevice]:
    """Return a simulated device and the devices it pairs, by identifier."""
    return {device.device_id: device, **device.children}


def _unlisted(device: FakeDevice) -> set[str]:
    """Return the devices a hub listed in its earlier answers but no longer lists.

    A hub whose answers are served one per call keeps answering the last
    one. Answers chosen by the request leave every device listed.
    """
    method = CHILD_LIST[device.dialect]
    if not isinstance(answers := device.responses.get(method), list):
        return set()
    return {
        entry.get("device_id")
        for entry in listed_entries({method: answers}, device.dialect)
    } - {
        entry.get("device_id")
        for entry in listed_entries({method: answers[-1]}, device.dialect)
    }


def _source(
    devices: Mapping[str, FakeDevice],
    entity: TapoKasaEntity,
    query: TapoKasaQuery,
    path: tuple[Step, ...],
    value: Any,
) -> tuple[FakeDevice, _Change]:
    """Return the simulated device that answers a value of a read, and its change.

    The entry a hub lists a paired device with comes with the child list of
    the hub, the entry a camera hub lists a camera with apart from its child
    list with the list of such cameras, and the settings a chime keeps for a
    doorbell with the read that names the doorbell, which the snapshot files
    under its address.
    """
    info = entity.coordinator.device.info
    if query is catalog.GENERAL_ENTRY:
        assert info.parent_id is not None
        return devices[info.parent_id], _Change(
            method=query.method,
            pattern=None,
            listed=info.device_id,
            path=path,
            value=value,
            entries=catalog.GENERAL_LIST_PATH,
        )
    if query is catalog.CHILD_ENTRY:
        assert info.parent_id is not None
        hub = devices[info.parent_id]
        return hub, _Change(
            method=CHILD_LIST[hub.dialect],
            pattern=None,
            listed=info.device_id,
            path=path,
            value=value,
        )
    if query is catalog.CHIME_ALARMS:
        mac, *rest = path
        return devices[info.device_id], _Change(
            method=query.method,
            pattern={"mac": mac},
            listed=None,
            path=tuple(rest),
            value=value,
        )
    return devices[info.device_id], _Change(
        method=query.method, pattern=query.params, listed=None, path=path, value=value
    )


def _stages(
    entity: TapoKasaEntity, snapshot: TapoKasaSnapshot
) -> Iterator[Iterator[tuple[TapoKasaQuery, tuple[Step, ...], Any]]]:
    """Yield the changes of a snapshot worth trying for an entity, stage by stage.

    The value the description reads comes first, with the values the
    description declares, then the other members of the result of its
    read, then the results of every other read, for a value the entity
    derives from them.
    """
    own, resolved = _origin(entity, snapshot)
    current = _get(snapshot.values.get(own.key), resolved)
    yield (
        (own, path, new)
        for path, new in (
            *(
                ((), value)
                for value in _declared(entity)
                if resolved and value != current
            ),
            *_variants(current, next(iter(resolved[::-1]), None)),
        )
        for path in ((*resolved, *path),)
    )
    if resolved:
        yield (
            (own, path, new) for path, new in _variants(snapshot.values.get(own.key))
        )
    yield (
        (query, path, new)
        for key, result in snapshot.values.items()
        if key != own.key and (query := _QUERIES.get(key)) is not None
        for path, new in _variants(result)
    )


def _plan(devices: Mapping[str, FakeDevice], entity: TapoKasaEntity) -> _Followed:
    """Return the change of an answer that changes what an entity shows.

    Within the first stage of changes that holds one that shows, a change
    that gives a state the entity can take is preferred to one that only
    changes what it shows. The test fails when no change shows.
    """
    snapshot = entity.coordinator.data
    shown = _rendered(entity, snapshot)
    for stage in _stages(entity, snapshot):
        found: list[tuple[TapoKasaQuery, tuple[Step, ...], Any]] = []
        for query, path, new in stage:
            if (
                result := _rendered(entity, _with(snapshot, query.key, path, new))
            ) == shown:
                continue
            if _valid(entity, result):
                found.insert(0, (query, path, new))
                break
            found.append((query, path, new))
        if found:
            query, path, new = found[0]
            holder, change = _source(devices, entity, query, path, new)
            return _Followed(
                entity=entity,
                holder=holder,
                change=change,
                query=query,
                path=path,
                original=_get(snapshot.values.get(query.key), path),
            )
    pytest.fail(f"No value of the device changes what {entity.entity_id} shows")


def _interval(entity: TapoKasaEntity, query: TapoKasaQuery | None = None) -> timedelta:
    """Return the time after which a read of an entity is surely sent again.

    The read is the one of the description of the entity unless another
    is named.
    """
    query = query or entity.entity_description.query
    return max(
        entity.coordinator.update_interval or UPDATE_INTERVAL,
        timedelta(seconds=query.interval or 0),
    )


async def _async_until(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    followed: list[_Followed],
    target: Callable[[_Followed], Any],
    check: Callable[[_Followed], None],
) -> None:
    """Move the time on until each entity reads its target, then check it.

    The time first moves on by the longest interval of the reads, after
    which each of them is due, then by the longest refresh interval of their
    devices. The children of a hub share its connection, which carries the
    slow reads of one device at a time: those whose timers fell due at the
    same instant leave their reads due, the hub included, which refreshes
    far more often than the time moves on here. The coordinators of the
    devices still waiting are then refreshed one after the other. Each
    entity is checked right after the refresh that brought its target, and
    the test fails when a few refreshes in a row bring none.
    """
    pending, idle = list(followed), 0
    step = max(_interval(item.entity, item.query) for item in followed)
    refresh = max(
        item.entity.coordinator.update_interval or UPDATE_INTERVAL for item in followed
    )
    while pending:
        if idle == _ATTEMPTS:
            pytest.fail(f"Not read again: {[item.entity_id for item in pending]}")
        await advance(hass, freezer, step)
        step = refresh
        for coordinator in {
            item.entity.coordinator for item in pending if item.read() != target(item)
        }:
            await coordinator.async_refresh()
        for item in (done := [item for item in pending if item.read() == target(item)]):
            check(item)
            pending.remove(item)
        idle = 0 if done else idle + 1


def _check_changed(hass: HomeAssistant, answers: _Answers, item: _Followed) -> None:
    """Check that an entity shows the changed value, then put the value back."""
    shown = _shown(hass.states.get(item.entity_id))
    assert shown == _rendered(item.entity, item.entity.coordinator.data), item.entity_id
    assert shown != item.shown, item.entity_id
    answers.changes[id(item.holder)].remove(item.change)


def _check_restored(hass: HomeAssistant, item: _Followed) -> None:
    """Check that an entity shows the value put back."""
    assert _shown(hass.states.get(item.entity_id)) == _rendered(
        item.entity, item.entity.coordinator.data
    ), item.entity_id


async def assert_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    device: FakeDevice,
    domain: str,
    followed: tuple[type[TapoKasaEntity], ...] = (),
    acting: Collection[str] = (),
) -> None:
    """Assert that the entities of a platform follow the answers of a device.

    The entities of the classes followed, and not of their subclasses, show
    a value of the device and each follows a change of that value. Every
    entity of the platform goes unavailable while the device does not answer
    and shows what the device reports once it answers again. The entities
    whose description key is among those acting show no value of the device,
    such as a select that starts an action, and neither do those in an
    assumed state, such as a siren whose device does not tell whether it
    sounds: they only take part in the outage.

    The device is first read a few times at the longest interval of the
    entities, so that a fixture that answers differently after its first
    reads settles, and only the entities available then take part: those of
    a device out of reach stay unavailable throughout. Those of a device the
    hub has stopped listing, in answers that tell nothing about it, keep
    the entry it was last listed with and follow nothing.
    """
    devices = _devices(device)
    step = max(map(_interval, entities_of(hass, entry, domain)))
    for _ in range(_ATTEMPTS):
        await advance(hass, freezer, step)
    entities = [
        entity
        for entity in entities_of(hass, entry, domain)
        if not hass.states.is_state(entity.entity_id, STATE_UNAVAILABLE)
    ]
    assert entities
    unlisted = _unlisted(device)
    queues: dict[int, list[TapoKasaEntity]] = {}
    for entity in entities:
        if (
            type(entity) in followed
            and entity.entity_description.key not in acting
            and not _shown(hass.states.get(entity.entity_id))[1].get(ATTR_ASSUMED_STATE)
            and entity.coordinator.device.info.device_id not in unlisted
        ):
            queues.setdefault(id(entity.coordinator), []).append(entity)
    with ExitStack() as stack:
        answers = _Answers([*devices.values()], stack)
        while batch := [queue.pop(0) for queue in queues.values() if queue]:
            planned = [_plan(devices, entity) for entity in batch]
            for item in planned:
                item.shown = _shown(hass.states.get(item.entity_id))
                answers.changes[id(item.holder)].append(item.change)
            await _async_until(
                hass,
                freezer,
                planned,
                lambda item: item.change.value,
                partial(_check_changed, hass, answers),
            )
            await _async_until(
                hass,
                freezer,
                planned,
                lambda item: item.original,
                partial(_check_restored, hass),
            )
    await _async_assert_outage(hass, freezer, device, entities)


async def _async_assert_outage(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device: FakeDevice,
    entities: list[TapoKasaEntity],
) -> None:
    """Assert that entities go unavailable with their device and come back.

    Once the device answers again, each entity shows what it renders of the
    latest snapshot, and the state it showed before when its value and its
    rendering of the snapshot from before are the same.
    """
    before = {
        entity.entity_id: (
            _shown(hass.states.get(entity.entity_id)),
            entity.coordinator.data,
        )
        for entity in entities
    }
    step = max(
        entity.coordinator.update_interval or UPDATE_INTERVAL for entity in entities
    )
    with patch.object(device, "handle", side_effect=TimeoutError):
        for _ in range(_ATTEMPTS):
            await advance(hass, freezer, step)
            if all(
                hass.states.is_state(entity.entity_id, STATE_UNAVAILABLE)
                for entity in entities
            ):
                break
        assert [
            entity.entity_id
            for entity in entities
            if not hass.states.is_state(entity.entity_id, STATE_UNAVAILABLE)
        ] == []
    for _ in range(_ATTEMPTS):
        await advance(hass, freezer, step)
        if not any(
            hass.states.is_state(entity.entity_id, STATE_UNAVAILABLE)
            for entity in entities
        ):
            break
    for entity in entities:
        shown = _shown(hass.states.get(entity.entity_id))
        assert shown[0] != STATE_UNAVAILABLE, entity.entity_id
        assert shown == _rendered(entity, entity.coordinator.data), entity.entity_id
        earlier, snapshot = before[entity.entity_id]
        if _rendered(entity, snapshot) == earlier and _same_value(entity, snapshot):
            assert shown == earlier, entity.entity_id


def _same_value(entity: TapoKasaEntity, snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether an entity reads the same result in its latest snapshot as in another."""
    key = entity.entity_description.query.key
    return bool(entity.coordinator.data.values.get(key) == snapshot.values.get(key))


async def assert_writes(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    device: FakeDevice,
    domain: str,
    action: Action,
    snapshot: SnapshotAssertion,
    writers: tuple[type[TapoKasaEntity], ...] = (),
    deferred: Collection[str] = (),
) -> None:
    """Assert the writes of every entity of a platform that writes to a device.

    The entities that write are those of the write entity class and of the
    other classes given. The action the platform picks for each of them is
    first refused by the devices, which must raise a translated error, then
    accepted: the writes the devices make are compared with a snapshot, None
    standing for an entity unavailable from the start or that the platform
    cannot change. The read of the value follows them unless the
    description sends none, or its key is among those deferred, whose
    action reads the device in the background once it returned. The entry
    is set up again with the original answers after each call.
    """
    devices = _devices(device)
    original = {
        device_id: deepcopy(item.responses) for device_id, item in devices.items()
    }
    written: dict[str, list[FakeCall] | None] = {}
    for entity_id in [
        entity.entity_id
        for entity in entities_of(hass, entry, domain)
        if isinstance(entity, (TapoKasaWriteEntity, *writers))
    ]:
        entity = next(
            item
            for item in entities_of(hass, entry, domain)
            if item.entity_id == entity_id
        )
        if (state := hass.states.get(entity_id)) is None or (
            state.state == STATE_UNAVAILABLE or (picked := action(state)) is None
        ):
            written[entity_id] = None
            continue
        call = partial(
            hass.services.async_call,
            domain,
            picked[0],
            {ATTR_ENTITY_ID: entity_id, **picked[1]},
            blocking=True,
        )
        with (
            _answering(devices, refused=True),
            pytest.raises(HomeAssistantError) as raised,
        ):
            await call()
        assert raised.value.translation_domain == DOMAIN, entity_id
        assert raised.value.translation_key in _ERRORS, entity_id
        await _async_reset(hass, entry, devices, original)
        with _answering(devices, refused=False):
            written[entity_id] = await _async_write(
                entity,
                devices,
                call,
                read=entity.entity_description.key not in deferred,
            )
        await _async_reset(hass, entry, devices, original)
    assert written == snapshot


async def _async_reset(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    devices: Mapping[str, FakeDevice],
    original: Mapping[str, dict[str, Any]],
) -> None:
    """Give the simulated devices their original answers and set the entry up again.

    The answers served in turn start over, and the entry forgets what the
    last write taught it, such as a setting the device refused.
    """
    for device_id, item in devices.items():
        item.responses = deepcopy(original[device_id])
        item._served.clear()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def _async_write(
    entity: TapoKasaEntity,
    devices: Mapping[str, FakeDevice],
    call: Callable[[], Awaitable[Any]],
    *,
    read: bool,
) -> list[FakeCall]:
    """Call an action on an entity and return the writes the devices received.

    The writes of each device follow one another, the hub first. Unless read
    is false or the description sends no read after them, a read the value
    may come from follows the last write of the device that answers it,
    the hub for the entry it lists a device with.
    """
    description = entity.entity_description
    marks = {id(item): len(item.calls) for item in devices.values()}
    await call()
    writes = [
        item
        for holder in devices.values()
        for item in holder.calls[marks[id(holder)] :]
        if not _is_read(item.method)
    ]
    assert writes, entity.entity_id
    if read and getattr(description, "refresh", True):
        reader = _reader(devices, entity)
        calls = reader.calls[marks[id(reader)] :]
        last = max(
            (index for index, item in enumerate(calls) if not _is_read(item.method)),
            default=-1,
        )
        assert {
            CHILD_LIST[reader.dialect] if query is catalog.CHILD_ENTRY else query.method
            for query in _SOURCES.get(description.query, {description.query})
        } & {item.method for item in calls[last + 1 :]}, entity.entity_id
    return writes


def _reader(devices: Mapping[str, FakeDevice], entity: TapoKasaEntity) -> FakeDevice:
    """Return the simulated device that answers the value of an entity.

    The hub answers the entry it lists a paired device with.
    """
    info = entity.coordinator.device.info
    if entity.entity_description.query is catalog.CHILD_ENTRY:
        assert info.parent_id is not None
        return devices[info.parent_id]
    return devices[info.device_id]


def _answer(
    device: FakeDevice,
    take: Callable[[str, object], FakeResult | None],
    method: str,
    params: object,
    *,
    refused: bool,
) -> FakeResult | None:
    """Return what a simulated device answers one call of a method with.

    Reads, batches and relays get the answer of the table: the requests a
    batch or a relay carries get their own. A write is refused, or accepted
    with the answer the table holds for it, or else with the answer of a
    write that succeeded: a bare error code of 0 in the SMART dialect, an
    empty result in the camera one.
    """
    if _is_read(method) or method in _CARRIERS:
        return take(method, params)
    if refused:
        return REFUSED
    if (result := take(method, params)) is not None:
        return result
    return {} if device.dialect is TapoKasaDialect.CAMERA else 0


@contextmanager
def _answering(devices: Mapping[str, FakeDevice], *, refused: bool) -> Iterator[None]:
    """Make simulated devices refuse every write, or accept it, within the context."""
    with ExitStack() as stack:
        for item in devices.values():
            stack.enter_context(
                patch.object(
                    item, "_take", partial(_answer, item, item._take, refused=refused)
                )
            )
        yield
