"""Replay of one dump through the client and a full setup of the integration.

A dump of a supported family is identified from its answer to discovery,
then set up as a config entry with every platform, behind the wire fake of
the login scheme it announces, refreshed once, asked for its diagnostics and
unloaded. Each step is checked: the identification names its family, model
and scheme; the entry loads without any error logged or exception left
uncaught; every listed child of a known category gets a device behind its
hub, with a firmware version and its main entity; the hub has as many
children as it lists devices the integration drives, none of them merged
with another or with the hub, which the registry does for devices that
share a network address; a sub-GHz child has no network address; a child
that only tells whether its battery runs low gets a low-battery sensor and
no battery level; every device has an entity; the refresh changes no entity
and makes none unavailable, and the refresh after it asks for no new method
and for no more methods than it; no entity shows the value devices use for
a missing reading; no member named a remaining time, which radiator valves
fill with an absolute time, is shown as a duration; the diagnostics are
produced; nothing but reads reaches the device; the unload closes the
device and leaves no task of the integration running.

The same dump is then set up again in variants a real device could have
answered in: lists served one entry per page, every read the dump lacks
refused with each error code devices use for that, and batches answered
the ways devices were seen to garble them: halted at the first refusal,
in the reverse order, or without the method names. Every variant must pass
the same checks and create the same entities.

A dump of an unsupported family must be refused, as a user adding it sees:
by the identification, or else by the connection, which tells the family
from the identity of the device.

What the integration leaves aside of a dump is reported, never checked: the
components and members that neither the integration nor the ledger of
tests/ledger.py knows.

Nothing of a dump leaves the replay. Logs are recorded by logger name and
level only, and nothing else is logged while the replay runs; an exception
of the event loop or of the replay itself is known by its class only; every
failure is told by the name of its check and by names and counts of the
vocabulary of the integration; component and member names are checked
against the shape of a name and masked otherwise.
"""

import asyncio
from collections.abc import Awaitable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass, field
from enum import StrEnum
import logging
from pathlib import Path
import re
from typing import Any, Final, NamedTuple, override
from unittest.mock import patch

from custom_components.tapo_kasa import diagnostics
from custom_components.tapo_kasa.client import (
    CAMERA_CATEGORIES,
    TapoKasaDevice,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaError,
    TapoKasaUnsupportedError,
    async_connect,
    async_probe,
)
from custom_components.tapo_kasa.client.models import JsonObject, as_object
from custom_components.tapo_kasa.const import CONF_KIND, DOMAIN
from custom_components.tapo_kasa.coordinator import device_identifier
from custom_components.tapo_kasa.entity import TapoKasaEntityDescription
from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_DEVICE_ID, STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import async_get_platforms
from homeassistant.helpers.json import json_bytes

from .convert import DIALECTS, HUB_PAGE, Corpus, Discovery, Unit, discovery
from .expectations import MAIN_ENTITIES, Expected

from tests import ledger
from tests.conftest import (
    ENTRY_ID,
    STREAM_ACCOUNT,
    advance,
    credentials_of,
    encryption_of,
    entry_data,
    setup_integration,
    wire_of,
)
from tests.fake_device import (
    BAD_REQUEST,
    READS,
    FakeDevice,
    general_entries,
    listed_entries,
)
from tests.wire_discovery import DiscoveryWire
from tests.wire_passthrough import HOST

# Unique id and title of the config entry of a replay, which owe nothing to
# the dump.
UNIQUE_ID: Final = "02:00:00:00:00:00"
TITLE: Final = "Replayed device"

# Code of the reads a device refuses without saying why, which hub children
# store for the methods they lack.
UNSPECIFIC: Final = -1001

# Values a device reports for a reading it does not have.
PLACEHOLDERS: Final = frozenset({"-1000", "-1000.0"})

# Start of the category of every device a hub pairs over its sub-GHz radio,
# which has no network address of its own.
SUB_GHZ: Final = "subg."

# Member of the identity of a paired device that tells its battery level,
# and members that only tell whether its battery runs low.
BATTERY_LEVEL: Final = "battery_percentage"
BATTERY_LOW: Final = frozenset({"at_low_battery", "is_low"})

# End of the name of the members a radiator valve fills with an absolute Unix
# time despite their name, and the seconds of one day, which no remaining
# time a device counts down goes beyond.
REMAIN_TIME: Final = "_remain_time"
ONE_DAY: Final = 86400

# Directory of the integration, which the tasks it leaves running come from.
INTEGRATION: Final = ledger.INTEGRATION

# Shape of a component or member name a report may hold: an ASCII letter,
# then ASCII letters, digits and underscores, as the names of the protocols
# are written. A name with six digits or more, or that looks like an address
# or a hexadecimal identifier, is masked as well.
NAME: Final = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
NAME_DIGITS: Final = 6
IDENTIFIER: Final = re.compile(r"[0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2}|[0-9A-Fa-f]{8}")

# Text a masked name is replaced with.
MASKED: Final = ledger.ANY

# Logging level from which a record fails the replay.
FAILING_LEVEL: Final = logging.ERROR

# Step of the frozen clock at each turn of the event loop while the replay
# waits on an operation of the client. The clock of the event loop is frozen
# with the rest of the test, so a timer of the client, such as the end of a
# discovery window, only fires as the clock moves; the step is small enough
# that a simulated device answers within the first steps of the shortest
# window the tests give discovery.
TICK: Final = 0.001


class Outcome(StrEnum):
    """How far a replay went."""

    SET_UP = "set up"
    NOT_SET_UP = "not set up"
    REFUSED = "refused as unsupported"
    ACCEPTED = "accepted"
    SILENT = "silent"
    BROKEN = "replay error"


# Outcome each expectation calls for.
WANTED: Final = {
    Expected.SUPPORTED: Outcome.SET_UP,
    Expected.UNSUPPORTED: Outcome.REFUSED,
}


class Check(StrEnum):
    """Check of a replay, which names its failures."""

    IDENTIFICATION = "identification"
    SETUP = "setup"
    LOG = "error logged"
    UNCAUGHT = "uncaught exception"
    CHILDREN = "child devices"
    CHILD_COUNT = "child count"
    CONNECTIONS = "child connection"
    BATTERY = "battery level without percentage"
    FIRMWARE = "child firmware"
    ENTITIES = "device without entity"
    MAIN_ENTITY = "main entity"
    REFRESH = "refresh"
    GROWTH = "requests grew"
    PLACEHOLDER = "missing reading shown"
    REMAINING = "remaining time as a duration"
    DIAGNOSTICS = "diagnostics"
    WRITES = "writes"
    UNLOAD = "unload"
    LINGERING = "lingering task"
    VARIANTS = "variants differ"
    HARNESS = "replay error"


class Garbling(StrEnum):
    """Way a device garbles the answer to a batch, named as FakeDevice names it."""

    # Nothing answered after the first method that fails.
    HALT = "halt"
    # Answers in the opposite order of the requests.
    REVERSE = "reverse"
    # Answers without the name of their method.
    UNNAMED = "unnamed"


class Variant(NamedTuple):
    """Way a device could answer what a dump does not tell."""

    name: str
    # Entries of a list per page, None for those of a real hub.
    page_size: int | None
    # Code of the reads a dump lacks, per dialect; None for the code of a
    # method the device does not have.
    codes: Mapping[TapoKasaDialect, int] | None
    # How the device and its children garble their batches, None for not.
    garbling: Garbling | None = None


# Variants every dump is replayed in, the first one being the plain replay.
# The page size only applies to a hub and the codes to the dialects they name.
VARIANTS: Final = (
    Variant("plain", None, None),
    Variant("pages of 1", 1, None),
    Variant("bad request", None, BAD_REQUEST),
    Variant("unspecific", None, {TapoKasaDialect.SMART: UNSPECIFIC}),
    Variant("halted batches", None, None, Garbling.HALT),
    Variant("reversed batches", None, None, Garbling.REVERSE),
    Variant("unnamed batch answers", None, None, Garbling.UNNAMED),
)


class Harness(NamedTuple):
    """Fixtures of the test a replay runs in."""

    hass: HomeAssistant
    freezer: FrozenDateTimeFactory
    aioclient_mock: AiohttpClientMocker
    discovery: DiscoveryWire


def safe_name(name: str) -> str:
    """Return a component or member name as a report may hold it, else MASKED."""
    return (
        name
        if NAME.fullmatch(name)
        and sum(map(str.isdigit, name)) < NAME_DIGITS
        and not IDENTIFIER.search(name)
        else MASKED
    )


def safe_path(path: ledger.FactPath) -> str:
    """Return a member path as a report may hold it, each step checked alone."""
    return ledger.text(
        tuple(step if step == ledger.LIST else safe_name(step) for step in path)
    )


@dataclass(slots=True)
class Replay:
    """What a replay saw, as outcome classes, names and counts only."""

    unit: Unit
    outcome: Outcome = Outcome.SET_UP
    failures: list[str] = field(default_factory=list)
    unknown_components: frozenset[str] = frozenset()
    unknown_members: frozenset[str] = frozenset()
    devices: int = 0
    entities: int = 0

    @property
    def passed(self) -> bool:
        """Tell whether the replay reached the outcome its family calls for."""
        return self.outcome is WANTED[self.unit.expected] and not self.failures

    def fail(self, check: Check, detail: str, variant: Variant | None = None) -> None:
        """Record a failed check of a variant, None for every variant."""
        self.failures.append(
            f"{check}{'' if variant is None else f' ({variant.name})'}: {detail}"
        )

    def properties(self) -> list[tuple[str, str]]:
        """Return the replay as the properties of a test report.

        Every value is a built-in str: pytest-xdist sends the report of each
        test from its worker through execnet, which only serialises built-in
        types and refuses the members of a StrEnum.
        """
        return [
            ("expected", self.unit.expected.value),
            ("family", self.unit.family),
            ("outcome", self.outcome.value),
            ("failures", "; ".join(self.failures)),
            ("unknown_components", " ".join(sorted(self.unknown_components))),
            ("unknown_members", " ".join(sorted(self.unknown_members))),
            ("devices", str(self.devices)),
            ("entities", str(self.entities)),
        ]

    def message(self) -> str:
        """Return the message of a replay that did not pass."""
        return "\n".join(
            (
                f"{self.unit}: {self.unit.expected} family {self.unit.family or '?'}, "
                f"{self.outcome}",
                *self.failures,
            )
        )


class _RecordingHandler(logging.Handler):
    """Keeps the logger name and the level of the records, never their message."""

    def __init__(self) -> None:
        """Start with no record."""
        super().__init__(logging.NOTSET)
        self.records: list[tuple[str, int]] = []

    @override
    def emit(self, record: logging.LogRecord) -> None:
        """Keep the logger name and the level of a record."""
        self.records.append((record.name, record.levelno))


@dataclass(slots=True)
class _Seen:
    """Logs and exceptions of the event loop during a replay, by name only."""

    records: list[tuple[str, int]] = field(default_factory=list)
    exceptions: list[str] = field(default_factory=list)


@contextmanager
def _contained(hass: HomeAssistant) -> Iterator[_Seen]:
    """Keep every log record and loop exception of a replay to their names.

    The handlers of the root logger and the exception handler of the event
    loop are replaced for the time of the replay, so that nothing of a dump
    reaches the output of the test session.
    """
    seen = _Seen()
    handler = _RecordingHandler()
    root = logging.getLogger()
    handlers = root.handlers[:]
    loop = hass.loop
    previous = loop.get_exception_handler()

    def handle(_: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        """Keep the class of an exception the event loop did not see handled."""
        seen.exceptions.append(type(context.get("exception")).__name__)

    root.handlers = [handler]
    loop.set_exception_handler(handle)
    try:
        yield seen
    finally:
        loop.set_exception_handler(previous)
        root.handlers = handlers
        seen.records = handler.records


def _dialects(device: FakeDevice) -> Iterator[TapoKasaDialect]:
    """Yield the dialect of a simulated device and of every device paired with it."""
    yield device.dialect
    for child in device.children.values():
        yield from _dialects(child)


def _devices(device: FakeDevice) -> Iterator[FakeDevice]:
    """Yield a simulated device and every device paired with it."""
    yield device
    for child in device.children.values():
        yield from _devices(child)


def _fill(device: FakeDevice, codes: Mapping[TapoKasaDialect, int]) -> None:
    """Refuse every read a simulated device and its children lack, with a code."""
    for member in _devices(device):
        if (code := codes.get(member.dialect)) is not None:
            member.responses |= dict.fromkeys(READS - member.responses.keys(), code)


def _garble(device: FakeDevice, garbling: Garbling) -> None:
    """Make a simulated device and its children garble every batch one way.

    Every method a device may be asked, those of its table and the reads of
    the catalogue, is answered without its name when that is the way.
    """
    for member in _devices(device):
        setattr(
            member,
            garbling,
            {*member.responses, *READS} if garbling is Garbling.UNNAMED else True,
        )


def _kept(entry: JsonObject, dialect: TapoKasaDialect) -> bool:
    """Tell whether the integration drives a device its hub lists with an entry.

    It drives every sub-GHz device, and the cameras a hub of the camera
    dialect pairs; it skips anything else, such as an infrared remote.
    """
    category = entry.get("category")
    return isinstance(category, str) and (
        category.startswith(SUB_GHZ)
        or (category in CAMERA_CATEGORIES and dialect is TapoKasaDialect.CAMERA)
    )


def _marks(device: FakeDevice) -> list[int]:
    """Return how many methods a device and each device paired with it ran so far."""
    return [len(member.calls) for member in _devices(device)]


def _ran(
    device: FakeDevice, start: Sequence[int], end: Sequence[int] | None = None
) -> list[tuple[int, str]]:
    """Return the methods a device and its children ran between two marks.

    Each method comes with the position of the device that ran it, in the
    order of _devices, so that the same method of two devices counts twice.
    Without an end mark, every method since the start mark counts.
    """
    return [
        (position, call.method)
        for position, (member, low, high) in enumerate(
            zip(_devices(device), start, end or _marks(device), strict=True)
        )
        for call in member.calls[low:high]
    ]


def _above_a_day(state: State | None) -> bool:
    """Tell whether the state of an entity is a number of more than a day of seconds."""
    with suppress(ValueError):
        return state is not None and float(state.state) > ONE_DAY
    return False


def _variants(content: JsonObject) -> tuple[Variant, ...]:
    """Return the variants a converted device is replayed in."""
    dialects = set(_dialects(FakeDevice.from_content(content)))
    return tuple(
        variant
        for variant in VARIANTS
        if (variant.page_size is None or content.get("page_size") is not None)
        and (variant.codes is None or not dialects.isdisjoint(variant.codes))
    )


def _label(entity: er.RegistryEntry) -> str:
    """Return how a report names an entity: its platform and its translation key."""
    return f"{entity.domain}.{entity.translation_key or entity.original_device_class or 'main'}"


def _ours(task: asyncio.Task[Any]) -> bool:
    """Tell whether a task runs code of the integration."""
    code = getattr(task.get_coro(), "cr_code", None)
    return code is not None and Path(code.co_filename).is_relative_to(INTEGRATION)


def _writes(device: FakeDevice) -> set[str]:
    """Return the methods a device and its children ran that are no reads."""
    return {
        call.method
        for member in _devices(device)
        for call in member.calls
        if call.method not in READS and not ledger.is_read(call.method)
    }


def _entry_data(device: FakeDevice, scheme: TapoKasaEncryption) -> dict[str, Any]:
    """Return the data of the entry of a dump, as the config flow creates it.

    A device the client does not identify, one that answers no identifier
    or names a family the client does not drive, is one no config flow
    adds, since its login fails: its entry holds neither kind nor
    identifier, and its setup is checked to fail.
    """
    with suppress(TapoKasaUnsupportedError):
        if device.device_id:
            return entry_data(device, scheme, **STREAM_ACCOUNT)
    return entry_data(
        device,
        scheme,
        **STREAM_ACCOUNT,
        **dict.fromkeys((CONF_KIND, CONF_DEVICE_ID)),
    )


class _Replayer:
    """Runs the replay of one unit in the fixtures of a test."""

    def __init__(self, harness: Harness, corpus: Corpus, unit: Unit) -> None:
        """Prepare the replay of a unit."""
        self.harness = harness
        self.corpus = corpus
        self.unit = unit
        self.replay = Replay(unit)
        self.closed: set[int] = set()

    @property
    def hass(self) -> HomeAssistant:
        """Return the Home Assistant instance of the test."""
        return self.harness.hass

    async def _async_ticking[T](self, awaitable: Awaitable[T]) -> T:
        """Await an operation of the client while the frozen clock moves on."""
        task = asyncio.ensure_future(awaitable)
        try:
            while not task.done():
                self.harness.freezer.tick(TICK)
                await asyncio.sleep(0)
            return task.result()
        finally:
            task.cancel()

    def _announce(self, found: Discovery) -> None:
        """Let the simulated device answer discovery as a dump says."""
        wire = self.harness.discovery
        wire.result, wire.secret, wire.legacy = found

    async def async_run(self) -> Replay:
        """Run the replay and return what it saw."""
        with _contained(self.hass) as seen:
            try:
                if self.unit.expected is Expected.UNSUPPORTED:
                    await self._async_refusal()
                else:
                    await self._async_setups()
            except Exception as err:  # noqa: BLE001
                # Whatever breaks, only the class of the error leaves the replay.
                self.replay.outcome = Outcome.BROKEN
                self.replay.fail(Check.HARNESS, type(err).__name__)
            finally:
                self._announce(Discovery(None, None, None))
        if failing := sorted(
            {
                f"{name} {logging.getLevelName(level)}"
                for name, level in seen.records
                if level >= FAILING_LEVEL
            }
        ):
            self.replay.fail(Check.LOG, ", ".join(failing))
        if seen.exceptions:
            self.replay.fail(Check.UNCAUGHT, ", ".join(sorted(set(seen.exceptions))))
        return self.replay

    async def _async_refusal(self) -> None:
        """Replay a dump of an unsupported family, which must be refused."""
        found = discovery(self.corpus.read(self.unit.dump))
        if found.result is None and found.legacy is None:
            self.replay.outcome = Outcome.SILENT
            return
        self._announce(found)
        session = async_get_clientsession(self.hass)
        try:
            probed = await self._async_ticking(async_probe(session, HOST))
        except TapoKasaUnsupportedError:
            self.replay.outcome = Outcome.REFUSED
            return
        if DIALECTS.get(self.unit.dump.folder) is None:
            self.replay.outcome = Outcome.ACCEPTED
            return
        connection = probed.connection
        wire_of(
            self.harness.aioclient_mock,
            FakeDevice.from_content(self.corpus.convert(self.unit)),
            connection.encryption,
        )
        try:
            device = await self._async_ticking(
                async_connect(
                    session,
                    connection,
                    credentials_of(connection.encryption, connection.dialect),
                    retries=0,
                )
            )
        except TapoKasaUnsupportedError:
            self.replay.outcome = Outcome.REFUSED
            return
        await device.async_close()
        self.replay.outcome = Outcome.ACCEPTED

    async def _async_setups(self) -> None:
        """Replay a dump of a supported family in every variant that applies."""
        first: frozenset[tuple[str, str]] | None = None
        for variant in _variants(self.corpus.convert(self.unit)):
            if (signature := await self._async_variant(variant)) is None:
                return
            if first is None:
                first = signature
            elif signature != first:
                self.replay.fail(
                    Check.VARIANTS,
                    f"{len(signature - first)} entities more, "
                    f"{len(first - signature)} fewer",
                    variant,
                )

    async def _async_identify(self, device: FakeDevice) -> bool:
        """Identify a device of the dumps from its answer to discovery.

        Return False when the identification refuses the device, which ends
        the replay. A dump without an answer to discovery cannot be
        identified, which fails the check.
        """
        if (result := (found := device.discovery or {}).get("result")) is None:
            self.replay.fail(Check.IDENTIFICATION, "no answer to discovery")
            return True
        self._announce(Discovery(result, found.get("secret"), None))
        try:
            probed = await self._async_ticking(
                async_probe(async_get_clientsession(self.hass), HOST)
            )
        except TapoKasaUnsupportedError:
            self.replay.outcome = Outcome.REFUSED
            return False
        except TapoKasaError as err:
            self.replay.fail(Check.IDENTIFICATION, type(err).__name__)
            return True
        finally:
            self._announce(Discovery(None, None, None))
        info = device.identity
        if mismatches := [
            name
            for name, found_value, wanted in (
                ("family", probed.device_type, self.unit.family),
                ("model", probed.model, info.get("model", info.get("device_model"))),
                ("encryption", probed.connection.encryption, encryption_of(device)),
                ("dialect", probed.connection.dialect, device.dialect),
            )
            if found_value != wanted
        ]:
            self.replay.fail(Check.IDENTIFICATION, ", ".join(mismatches))
        return True

    async def _async_variant(
        self, variant: Variant
    ) -> frozenset[tuple[str, str]] | None:
        """Set a dump up in one variant and run every check on it.

        Return the unique ids of its entities, None when the replay ends.
        """
        first = variant is VARIANTS[0]
        self.closed.clear()
        content = self.corpus.convert(self.unit, variant.page_size or HUB_PAGE)
        device = FakeDevice.from_content(content)
        if variant.codes is not None:
            _fill(device, variant.codes)
        if variant.garbling is not None:
            _garble(device, variant.garbling)
        scheme = encryption_of(device)
        wire_of(self.harness.aioclient_mock, device, scheme)
        if first and self.unit.hub is None and not await self._async_identify(device):
            return None
        entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id=ENTRY_ID,
            unique_id=UNIQUE_ID,
            title=TITLE,
            data=_entry_data(device, scheme),
        )
        original = TapoKasaDevice.async_close

        async def async_close(client: TapoKasaDevice) -> None:
            """Close a device of the client, noting that it was closed."""
            self.closed.add(id(client))
            await original(client)

        with patch.object(TapoKasaDevice, "async_close", async_close):
            with ledger.HandledRecorder() if first else nullcontext() as recorder:
                await setup_integration(self.hass, entry)
                if entry.state is not ConfigEntryState.LOADED:
                    self.replay.outcome = Outcome.NOT_SET_UP
                    self.replay.fail(Check.SETUP, entry.state.name, variant)
                    await self._async_remove(entry)
                    return None
                signature = self._check_devices(entry, device, variant)
                await self._async_refresh(entry, device, variant)
                self._check_remaining(entry, variant)
            if isinstance(recorder, ledger.HandledRecorder):
                self._ledger(content, recorder)
            await self._async_diagnostics(entry, variant)
            if writes := _writes(device):
                self.replay.fail(Check.WRITES, ", ".join(sorted(writes)), variant)
            await self._async_unload(entry, variant)
        return signature

    def _check_devices(
        self, entry: MockConfigEntry, device: FakeDevice, variant: Variant
    ) -> frozenset[tuple[str, str]]:
        """Check the devices and entities of a loaded entry; return its unique ids."""
        devices = dr.async_get(self.hass)
        entities = er.async_get(self.hass)
        registered = dr.async_entries_for_config_entry(devices, entry.entry_id)
        rows = er.async_entries_for_config_entry(entities, entry.entry_id)
        if variant is VARIANTS[0]:
            self.replay.devices, self.replay.entities = len(registered), len(rows)
        if bare := [
            item
            for item in registered
            if not er.async_entries_for_device(
                entities, item.id, include_disabled_entities=True
            )
        ]:
            self.replay.fail(
                Check.ENTITIES, f"{len(bare)} of {len(registered)} devices", variant
            )
        runtime = entry.runtime_data
        hub = devices.async_get_device_by_identifier(
            (DOMAIN, device_identifier(entry.entry_id, runtime.device.info)),
            entry.entry_id,
        )
        if self.unit.hub is None:
            self._check_main(entities, hub, self.unit.family, variant)
        listed = {
            device_id: item
            for item in listed_entries(device.responses, device.dialect)
            if isinstance(device_id := item.get("device_id"), str)
            and device_id
            and _kept(item, device.dialect)
        }
        # A camera a hub lists apart from its child list is one of its
        # devices too, known by its entry alone, unless the child list holds
        # it as well.
        apart = {
            device_id
            for item in general_entries(device.responses)
            if isinstance(device_id := item.get("device_id"), str)
            and device_id not in listed
        }
        if (
            children := sum(
                1
                for item in registered
                if hub is not None and item.via_device_id == hub.id
            )
        ) != len(listed) + len(apart):
            self.replay.fail(
                Check.CHILD_COUNT,
                f"{children} devices for {len(listed) + len(apart)}",
                variant,
            )
        for device_id, item in listed.items():
            kind = str(item.get("category"))
            coordinator = runtime.coordinators.get(device_id)
            child = (
                None
                if coordinator is None
                else devices.async_get_device_by_identifier(
                    (
                        DOMAIN,
                        device_identifier(entry.entry_id, coordinator.device.info),
                    ),
                    entry.entry_id,
                )
            )
            if child is None or hub is None or child.via_device_id != hub.id:
                if kind in MAIN_ENTITIES:
                    self.replay.fail(
                        Check.CHILDREN, f"{kind} not behind its hub", variant
                    )
                continue
            if kind.startswith(SUB_GHZ) and child.connections:
                self.replay.fail(Check.CONNECTIONS, kind, variant)
            self._check_battery(
                entities, child, item, device.children.get(device_id), variant
            )
            if kind not in MAIN_ENTITIES:
                continue
            if not child.sw_version:
                self.replay.fail(Check.FIRMWARE, kind, variant)
            self._check_main(entities, child, kind, variant)
        return frozenset((row.domain, row.unique_id) for row in rows)

    def _check_battery(
        self,
        entities: er.EntityRegistry,
        child: dr.DeviceEntry,
        listed: JsonObject,
        dumped: FakeDevice | None,
        variant: Variant,
    ) -> None:
        """Check the battery entities of a child that only tells a low battery.

        What the child tells is what its hub lists and what it reports of
        itself together. Without a battery level, the child gets a
        low-battery sensor and no battery level sensor.
        """
        told = (
            listed.keys()
            | (
                {}
                if dumped is None
                else as_object(dumped.responses.get("get_device_info"))
            ).keys()
        )
        if BATTERY_LEVEL in told or BATTERY_LOW.isdisjoint(told):
            return
        classes = {
            (row.domain, row.original_device_class)
            for row in er.async_entries_for_device(
                entities, child.id, include_disabled_entities=True
            )
        }
        if (Platform.SENSOR, SensorDeviceClass.BATTERY) in classes or (
            Platform.BINARY_SENSOR,
            BinarySensorDeviceClass.BATTERY,
        ) not in classes:
            self.replay.fail(Check.BATTERY, str(listed.get("category")), variant)

    def _check_main(
        self,
        entities: er.EntityRegistry,
        device: dr.DeviceEntry | None,
        kind: str,
        variant: Variant,
    ) -> None:
        """Check that a device of a family or category with a main entity has it."""
        if (main := MAIN_ENTITIES.get(kind)) is None:
            return
        platform, key = main
        if device is None or not any(
            row.domain == platform and row.unique_id.endswith(f"_{key}")
            for row in er.async_entries_for_device(
                entities, device.id, include_disabled_entities=True
            )
        ):
            self.replay.fail(Check.MAIN_ENTITY, f"{kind}: {platform} {key}", variant)

    def _states(self, entry: MockConfigEntry) -> dict[str, str]:
        """Return the state of every entity of an entry, by entity id."""
        return {
            row.entity_id: state.state
            for row in er.async_entries_for_config_entry(
                er.async_get(self.hass), entry.entry_id
            )
            if (state := self.hass.states.get(row.entity_id)) is not None
        }

    async def _async_refresh(
        self, entry: MockConfigEntry, device: FakeDevice, variant: Variant
    ) -> None:
        """Refresh an entry twice and check that its entities and requests held.

        The first refresh leaves the entities as they were, none newly
        unavailable and none showing a missing reading. The second one asks
        the devices for no method the setup and the first refresh did not,
        and for no more methods than the first refresh: a read held back
        after a refusal is asked again later, never anew, so that only a
        leak makes the requests grow.
        """
        before = self._states(entry)
        setup = _marks(device)
        await advance(self.hass, self.harness.freezer)
        after = self._states(entry)
        registry = er.async_get(self.hass)
        if after.keys() != before.keys():
            self.replay.fail(Check.REFRESH, "entities changed", variant)
        if lost := sorted(
            _label(row)
            for entity_id, state in after.items()
            if state == STATE_UNAVAILABLE
            and before.get(entity_id) != STATE_UNAVAILABLE
            and (row := registry.async_get(entity_id)) is not None
        ):
            self.replay.fail(Check.REFRESH, f"unavailable: {', '.join(lost)}", variant)
        if shown := sorted(
            _label(row)
            for entity_id, state in after.items()
            if state in PLACEHOLDERS
            and (row := registry.async_get(entity_id)) is not None
        ):
            self.replay.fail(Check.PLACEHOLDER, ", ".join(shown), variant)
        first = _marks(device)
        await advance(self.hass, self.harness.freezer)
        once, twice = _ran(device, setup, first), _ran(device, first)
        new = set(twice).difference(_ran(device, [0] * len(first), first))
        if new or len(twice) > len(once):
            self.replay.fail(
                Check.GROWTH,
                f"{len(new)} new methods, {len(twice)} after {len(once)}",
                variant,
            )

    def _check_remaining(self, entry: MockConfigEntry, variant: Variant) -> None:
        """Check that no entity shows a member named a remaining time as a duration.

        Radiator valves fill such members with an absolute Unix time, which a
        duration would show as decades: the entity is no duration, and its
        state is never a number beyond a day of seconds.
        """
        if shown := sorted(
            f"{platform.domain}.{description.key}"
            for platform in async_get_platforms(self.hass, DOMAIN)
            if platform.config_entry is entry
            for entity in platform.entities.values()
            if isinstance(
                description := getattr(entity, "entity_description", None),
                TapoKasaEntityDescription,
            )
            and any(step.endswith(REMAIN_TIME) for step in description.path)
            and (
                description.device_class is SensorDeviceClass.DURATION
                or _above_a_day(self.hass.states.get(entity.entity_id))
            )
        ):
            self.replay.fail(Check.REMAINING, ", ".join(shown), variant)

    def _ledger(self, content: JsonObject, recorder: ledger.HandledRecorder) -> None:
        """Report the components and members neither the integration nor the ledger knows."""
        self.replay.unknown_components = frozenset(
            map(
                safe_name,
                ledger.components(content)
                - ledger.static_components()
                - ledger.IGNORED_COMPONENTS.keys(),
            )
        )
        self.replay.unknown_members = frozenset(
            safe_path(path)
            for path in ledger.unhandled(
                ledger.facts(content), ledger.static_paths() | recorder.paths
            )
            if ledger.ignored_member(path) is None
        )

    async def _async_diagnostics(
        self, entry: MockConfigEntry, variant: Variant
    ) -> None:
        """Check that the diagnostics of an entry are produced."""
        try:
            json_bytes(
                await diagnostics.async_get_config_entry_diagnostics(self.hass, entry)
            )
        except Exception as err:  # noqa: BLE001
            # Only the class of the error leaves the replay.
            self.replay.fail(Check.DIAGNOSTICS, type(err).__name__, variant)

    async def _async_unload(self, entry: MockConfigEntry, variant: Variant) -> None:
        """Unload an entry and check that nothing of it keeps running."""
        root = entry.runtime_data.device
        await self.hass.config_entries.async_unload(entry.entry_id)
        await self.hass.async_block_till_done()
        if entry.state is not ConfigEntryState.NOT_LOADED:
            self.replay.fail(Check.UNLOAD, entry.state.name, variant)
        if id(root) not in self.closed:
            self.replay.fail(Check.UNLOAD, "device left open", variant)
        if lingering := sum(
            1
            for task in asyncio.all_tasks()
            if task is not asyncio.current_task() and not task.done() and _ours(task)
        ):
            self.replay.fail(Check.LINGERING, f"{lingering} tasks", variant)
        await self._async_remove(entry)

    async def _async_remove(self, entry: MockConfigEntry) -> None:
        """Remove an entry and forget the simulated device, for the next variant."""
        await self.hass.config_entries.async_remove(entry.entry_id)
        await self.hass.async_block_till_done()
        self.harness.aioclient_mock.clear_requests()


async def async_replay(harness: Harness, corpus: Corpus, unit: Unit) -> Replay:
    """Replay a unit of a corpus in the fixtures of a test; return what it saw."""
    return await _Replayer(harness, corpus, unit).async_run()
