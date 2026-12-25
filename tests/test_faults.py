"""Fault injection tests of the Tapo / Kasa integration.

Each scenario of the life of a config entry is run clean once, its HTTP
exchanges recorded by the fault plan: the setup, with the first refresh of
every coordinator, a later refresh, a write from an action to the device
itself or to a device a hub pairs, a cycle of reads of the trigger logs of a
hub, which follows an entry logged by every paired device that logs
triggers, the refresh of a doorbell, reached directly or paired with a hub,
that reports a ring as its last alarm, and the refresh of the devices a hub
pairs over its sub-GHz radio once every read relayed to them, each of which
answered once, is due again. The scenario is then replayed with one fault at
one step, for the pairs of steps and faults of tests/faults.py: one fault of
each family for each class of step in every run, drawn in turn from a seed
of the case so that every fault of a family comes up across the cases, and
every fault at every step it applies to in the run of the exhaustive marker,
which the nightly workflow selects.

A replay starts from a fresh simulated device and a fresh config entry, and
ends once the integration had time to recover: a few refreshes, the retry of
a setup and the slow refresh of the battery powered devices included. Home
Assistant must then be where the clean run left it: the entry loaded, the
same devices and entities, the same ones unavailable, every entity showing
the same state and attributes, the same coordinators refreshed, the same
events fired once each, and no flow in progress, the cameras a hub lists
apart included, since a read of their list that fails, or that the hub
refuses after it answered the list, is asked again before the run settles.
A camera hub whose first read of that list at a setup is refused as a
request it does not know, the method or its parameters, before it answered
the list on the connection, does not have the list: the run settles where
the clean one does without the cameras listed apart, their devices or their
entities. A write the device did not run settles where a run of the same
scenario without its write settles instead. A fault that refuses the
credentials, a code of a lost session that a login reads that way among
them, may instead end on exactly one reauthentication flow, the devices and
entities kept, nothing logging in again while the run settles.

Along the way:

- a setup that fails is retried under a translated reason, or ends on a
  reauthentication flow, and leaves no connection open;
- a refresh that fails leaves its coordinator with a translated failure;
- right after a fault of the relay to one device a hub pairs, or of that
  device, the hub and the other devices it pairs show what they show right
  after the act of a run without the fault, and the device itself keeps
  the values it showed, a relay out of time leaving it available. A device
  the hub lists with its state, one of its sub-GHz radio, stays available
  after such a fault, and so it does after any other fault of a read
  relayed to it but refused credentials and suspended logins: it keeps
  the values of the reads that failed, and holds them back when the relay
  ran out of time or the hub refused it. After any of those faults the
  entry is not reloaded, the hub answers its next state poll at its
  interval, and the exchange that follows a code of the hub or of the
  device, or a relay out of time, goes out on the session of the hub,
  renewed only once the hub turns it down. The refresh of such devices
  breaks the reads relayed to them alone, which no other scenario sends;
- each method of the faulty step is sent at most once per attempt of the
  queries that carried it in the clean run, a query being attempted at most
  once more, but for the pages of a list that never ends, read up to the
  limit of pages of the client; the faulty run logs in at most once more;
  once the device suspended the logins, or refused the credentials at a
  login exchange or with a code of refused credentials at a request, no
  exchange of a login follows until the run ends, nor while the run settles
  before the suspension is over, and a request refused with a code of a
  user name is not sent again right after a new login;
- a write reaches the device at most as often as in the clean run, so never
  twice; a write an HTTP fault kept from the device is not sent again,
  unless its status tells a request the device turned down for its
  session; a write that raised nothing shows its new state; and a write
  relayed to a device a hub pairs that the device ran raises nothing, the
  device being read back;
- every error an action raised is an error of the integration that is
  translated, nothing logged a traceback or a secret, no message of the
  integration ends with a period, and nothing but a failed refresh logged an
  error. The integration is recorded at debug level, for the clean runs as
  for the replays, so that the lines it only writes while debugging are
  searched as well.

A failure names the fixture, the scenario, the step and the fault, which is
enough to replay it.
"""

import asyncio
from collections import Counter
from collections.abc import Callable, Generator, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import Context
from dataclasses import dataclass, field, replace
from datetime import timedelta
from enum import StrEnum
from functools import partial
from http import HTTPStatus
from itertools import groupby, pairwise, takewhile
import json
import logging
from pathlib import Path
import time
from typing import Any, Final, override
from unittest.mock import AsyncMock, patch
from weakref import WeakKeyDictionary

from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
    as_object,
    catalog,
    device_kind,
    probe,
)
from custom_components.tapo_kasa.client.const import (
    AUTH_CODES,
    CODE_DEVICE_TIMEOUT,
    CODE_INVALID_NONCE,
    CODE_SESSION_EXPIRED,
    CODE_TPAP_CREDENTIALS,
    DEFAULT_RETRIES,
    LOCKOUT_DELAY,
    RETRYABLE_CODES,
)
from custom_components.tapo_kasa.client.protocol import TapoKasaProtocol
from custom_components.tapo_kasa.const import (
    BATTERY_UPDATE_INTERVAL,
    DOMAIN,
    EVENT_MAX_DELAY,
    HUB_UPDATE_INTERVAL,
    UPDATE_INTERVAL,
)
from custom_components.tapo_kasa.coordinator import TapoKasaRuntimeData
from custom_components.tapo_kasa.entity import TapoKasaEntity
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_capture_events
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from yarl import URL

from homeassistant.components.event import ATTR_EVENT_TYPE, DOMAIN as EVENT_DOMAIN
from homeassistant.components.select import (
    ATTR_OPTION,
    ATTR_OPTIONS,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.siren import DOMAIN as SIREN_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_STATE_CHANGED,
    SERVICE_TOGGLE,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import async_get_platforms
from homeassistant.helpers.event import RANDOM_MICROSECOND_MIN
from homeassistant.util import dt as dt_util
from homeassistant.util.async_ import get_scheduled_timer_handles

from .conftest import (
    ENTRY_ID,
    GENERAL_HUB,
    INTEGRATION_LOGGER,
    REQUEST_REFUSALS,
    Wire,
    advance,
    config_entry_of,
    encryption_of,
    fixtures_to_set_up,
    flow_sources,
    jobs_in_order,
    log_leaks,
    quick_thread,
    slow_thread,
    wire_of,
)
from .fake_device import (
    CHILD_LIST,
    RELAYS,
    FakeDevice,
    FakeSelection,
    fixtures_with_child,
    listed_entries,
)
from .faults import (
    CHILD_LIST_METHODS,
    COMPONENT_METHODS,
    ERROR_CODE,
    IDENTITY_METHODS,
    LOCKOUT_SECONDS,
    LOGIN_FORMS,
    PAGE_LIMIT,
    RELAY_METHODS,
    Family,
    Fault,
    FaultPlan,
    Form,
    Level,
    Step,
    StepKind,
    exchange_form,
    exhaustive_selection,
    fault_named,
    pr_selection,
)

pytestmark = pytest.mark.usefixtures("entities_enabled", "replayable")


class Scenario(StrEnum):
    """Moment of the life of a config entry that a fault plan breaks."""

    SETUP = "setup"
    REFRESH = "refresh"
    WRITE = "write"
    CHILD_WRITE = "child_write"
    TRIGGER = "trigger"
    RING = "ring"
    CHILD_REFRESH = "child_refresh"


# Fixtures the faults are not injected into, each with the reason, which no
# fixture of the corpus calls for: a fixture meets the faults unless it is
# named here.
UNPLANNED: Final = dict[str, str]()

# Fixtures the faults are injected into: every fixture the integration sets
# up, those of UNPLANNED aside, so that every login scheme, dialect, hub,
# paired device, empty child list and chime of the corpus meets them. Each
# answers a method the same way at every call, so that a setup tried again
# reads what the first attempt read, but for those of REREAD_FIXTURES.
FIXTURES: Final = tuple(name for name in fixtures_to_set_up() if name not in UNPLANNED)

# Fixtures whose answers change from one call to the next: the base of a
# battery camera kit lists its children once, then answers its list without
# them, as it was seen to. A setup tried again would not read what the first
# attempt read, so a setup with a fault is not compared with a clean one on
# those; the steps of their later lists are broken by the other scenarios.
REREAD_FIXTURES: Final = frozenset({"hub_h500"})

# Statuses by which the transport of a login scheme tells a request the
# device turned down for its session before running it: the forbidden
# status of KLAP and the expired status of the camera channel and of the
# SPAKE2+ frames. A write met with one of them is sent again once, on a new
# session.
UNRUN_STATUSES: Final = {
    TapoKasaEncryption.KLAP: frozenset({HTTPStatus.FORBIDDEN}),
    TapoKasaEncryption.PASSTHROUGH: frozenset({HTTPStatus.UNAUTHORIZED}),
    TapoKasaEncryption.TPAP: frozenset({HTTPStatus.UNAUTHORIZED}),
}

# Entities of the devices a hub pairs that a write is sent to through the
# hub, per fixture: the switch and the LED of a battery light switch, the
# child lock of a radiator valve, the temperature unit of a climate sensor,
# of a SMART sensor behind a camera hub included, and the LED of a camera or
# a doorbell behind a camera hub.
CHILD_TARGETS: Final = {
    "hub_h100": ("switch.landing_light", "switch.landing_light_led"),
    "hub_h100_klap": ("select.kitchen_climate_temperature_unit",),
    "hub_h100_paged": ("switch.bedroom_radiator_child_lock",),
    "hub_h110": ("select.lounge_climate_temperature_unit",),
    "hub_h200": ("switch.garden_camera_led",),
    "hub_h200_doorbell": ("switch.main_doorbell_led",),
    "hub_h200_sensors": ("select.office_climate_temperature_unit",),
    "hub_h500": ("select.studio_climate_temperature_unit",),
    "hub_h500_ipcamera": ("switch.driveway_camera_led",),
    "hub_kh100": ("switch.bathroom_radiator_child_lock",),
    "hub_kh100_klap": ("switch.attic_radiator_child_lock",),
    "hub_kh100_tpap": ("switch.nursery_radiator_child_lock",),
}

# Entities of a device itself that a write is sent to besides its first
# switch, per fixture: the linkage of the two lenses of a camera that has
# two, and the siren of a hub of the oldest firmware, which sounds without
# stored settings.
ROOT_TARGETS: Final = {
    "camera_c246d": ("select.driveway_camera_lens_linkage",),
    "hub_h100_legacy": ("siren.garden_hub_siren",),
}

# Read only a doorbell answers: the state of its ring button.
RING_STATUS: Final = "getRingStatus"

# Last alarm a doorbell reports before the refresh that rings it: a ring at
# a fixed time, the same in every run, other than the time of the alarm a
# fixture reports, so that the doorbell takes it for a new alarm.
RING_ALARM: Final = {
    "system": {
        "last_alarm_info": {
            "last_alarm_type": "ring",
            "last_alarm_time": "1767225600",
        }
    }
}

# Entry of the trigger log a paired device of each category logs before a
# trigger cycle, one its event entity fires an event for.
PRESSES: Final = {
    "subg.trigger.motion-sensor": "motion",
    "subg.trigger.contact-sensor": "open",
    "subg.trigger.water-leak-sensor": "waterLeak",
    "subg.trigger.temp-hmdt-sensor": "tooHot",
    "subg.trigger.button": "singleClick",
}


def _triggering(device: FakeDevice) -> Iterator[tuple[str, str]]:
    """Yield each device a hub lists in a category that logs triggers, with its entry."""
    for entry in listed_entries(device.responses, device.dialect):
        if (event := PRESSES.get(entry.get("category", ""))) is not None:
            yield entry["device_id"], event


def _doorbells(device: FakeDevice) -> Iterator[tuple[str, FakeDevice]]:
    """Yield the device if it is a doorbell, then each doorbell it pairs, with their ids."""
    for doorbell_id, doorbell in (
        (device.device_id, device),
        *device.children.items(),
    ):
        if RING_STATUS in doorbell.responses:
            yield doorbell_id, doorbell


def _listed(device: FakeDevice) -> frozenset[str]:
    """Return the devices a hub pairs that speak the SMART vocabulary, by identifier.

    Such a device answers through the sub-GHz radio of its hub, which lists
    it with its state: whether it is within reach comes from that list
    alone. A camera paired with a camera hub answers reads of its own
    instead, whose failure as a whole leaves it out of reach.
    """
    return frozenset(
        child_id
        for child_id, child in device.children.items()
        if child.dialect is TapoKasaDialect.SMART
    )


# Hubs whose children log what triggers them, in a category of PRESSES: the
# radiator valves log nothing a trigger cycle reads, and a doorbell behind a
# camera hub rings through its last alarm instead.
TRIGGER_FIXTURES: Final = tuple(
    name for name in FIXTURES if any(_triggering(FakeDevice.load(name)))
)

# Doorbells, reached directly or paired with a hub, which ring through the
# last alarm they report at each of their refreshes.
RING_FIXTURES: Final = tuple(
    name for name in FIXTURES if any(_doorbells(FakeDevice.load(name)))
)

# Hubs that pair devices of the SMART vocabulary over their sub-GHz radio,
# each of which gets the reads it answers itself relayed by the hub, on
# intervals of their own.
CHILD_REFRESH_FIXTURES: Final = tuple(
    name for name in FIXTURES if _listed(FakeDevice.load(name))
)

# Those of them that log in over AES, with a key the client takes from a
# worker thread: the refresh of the devices they pair moves the clock past
# the lifetime of their session, so that they log in again while the timers
# of their other reads are due.
AES_CHILD_REFRESH_FIXTURES: Final = tuple(
    name
    for name in CHILD_REFRESH_FIXTURES
    if encryption_of(FakeDevice.load(name)) is TapoKasaEncryption.AES
)

# Category a hub lists each device it pairs over its sub-GHz radio in, or a
# narrower one of it.
SUB_GHZ: Final = "subg"

# Time the refresh of the devices a hub pairs over its sub-GHz radio lets
# pass: the longest interval of a read relayed to such a device, after which
# every read it answered is due again.
CHILD_READ_INTERVAL: Final = timedelta(
    seconds=max(
        query.interval
        for query in catalog.SMART_QUERIES
        if query.children and query.interval is not None
    )
)

# Fixture, scenario and written entity of each test: every scenario on every
# fixture, the setup aside on those whose answers change between calls, the
# trigger cycle on the hubs whose children log triggers, the ring of a
# doorbell on the fixtures that are or pair one, a write to each entity
# listed above, and the refresh of the devices a hub pairs over its sub-GHz
# radio on the hubs that pair one.
CASES: Final = [
    *(
        pytest.param(fixture_name, scenario, None, id=f"{fixture_name}-{scenario}")
        for fixture_name in FIXTURES
        for scenario in (Scenario.SETUP, Scenario.REFRESH, Scenario.WRITE)
        if scenario is not Scenario.SETUP or fixture_name not in REREAD_FIXTURES
    ),
    *(
        pytest.param(fixture_name, scenario, None, id=f"{fixture_name}-{scenario}")
        for scenario, fixtures in (
            (Scenario.TRIGGER, TRIGGER_FIXTURES),
            (Scenario.RING, RING_FIXTURES),
        )
        for fixture_name in fixtures
    ),
    *(
        pytest.param(
            fixture_name, scenario, target, id=f"{fixture_name}-{scenario}-{target}"
        )
        for scenario, targets_of in (
            (Scenario.WRITE, ROOT_TARGETS),
            (Scenario.CHILD_WRITE, CHILD_TARGETS),
        )
        for fixture_name, targets in targets_of.items()
        for target in targets
    ),
    *(
        pytest.param(
            fixture_name,
            Scenario.CHILD_REFRESH,
            None,
            id=f"{fixture_name}-{Scenario.CHILD_REFRESH}",
        )
        for fixture_name in CHILD_REFRESH_FIXTURES
    ),
]

# Seed of the rotation of the faults one fault of each family is drawn from,
# per case: its position among the cases, so that consecutive cases start
# each family at consecutive faults and every fault comes up across them.
SEEDS: Final = {case.values: seed for seed, case in enumerate(CASES)}

# Codes by which a fault refuses a request as one the device does not know,
# the method or its parameters, per family: at the top of the answer of a
# device reached directly, but a code that a new session and another attempt
# can clear, and in the answer of the first method of a batch. A camera hub
# that refuses the list of the cameras it lists apart so before it answered
# that list on the connection does not have the list.
UNKNOWN_REQUESTS: Final = {
    Family.REFUSAL: REQUEST_REFUSALS - RETRYABLE_CODES,
    Family.METHOD: REQUEST_REFUSALS,
}

# Faults that refuse the first read of the list of the cameras a camera hub
# lists apart from its child list at a setup for good: the code of a method
# it does not have at the top of the answer, and the code of parameters it
# refuses in the answer of the method.
APART_REFUSALS: Final = ("code-40106", "first-code-1008")

# Seconds a case of the cross product of every fault and every step may
# take: it replays its scenario once per fault and step, which takes over an
# hour on a shared runner for a hub listing many children, far beyond the
# time limit of the other tests.
EXHAUSTIVE_TIMEOUT: Final = 10800

# Pauses a replay takes after its scenario, so that the integration recovers:
# the retries of a setup, the refreshes of a mains powered device, and the
# slow refresh of a battery powered one.
SETTLE: Final = (
    timedelta(seconds=90),
    UPDATE_INTERVAL,
    BATTERY_UPDATE_INTERVAL,
    BATTERY_UPDATE_INTERVAL,
)

# Time a replay lets pass before its other pauses after a fault that
# suspends the logins: the longest suspension such a fault announces, that
# of a device which does not tell its length, which the client assumes and
# before which neither it nor the integration tries a login again. It
# passes one refresh interval at a time, so that every timer due meanwhile
# runs when it is due, as in the clean run.
LOCKOUT_PAUSE: Final = timedelta(seconds=LOCKOUT_DELAY)

# Codes of a lost session that the login of a camera or of a SPAKE2+ device
# reads as refused credentials, no session existing yet while it logs in: a
# fault of a lost session answered to such a login may end on a
# reauthentication flow.
LOGIN_REFUSALS: Final = frozenset({CODE_SESSION_EXPIRED, CODE_INVALID_NONCE})

# Method by which a SMART hub lists the devices it pairs, a page at a time.
CHILD_LIST_METHOD: Final = CHILD_LIST[TapoKasaDialect.SMART]

# Fixtures whose device refuses every login for good once it forgot the
# session of the client: a hub of each login scheme, whose state poll, cycle
# of trigger logs and reads relayed to the devices it pairs each need a
# login then, and a doorbell reached directly, whose rings are polled too.
REFUSING_FIXTURES: Final = (
    "hub_h100",
    "hub_h100_klap",
    "hub_h100_tpap",
    "hub_h200",
    "doorbell_d225",
)

# Fault by which a device of each login scheme refuses every login and
# nothing else: the proof of another account to the first exchange of a KLAP
# handshake, and the code of refused credentials to the login exchanges
# answered in JSON that carry credentials.
REFUSED_LOGINS: Final = {
    TapoKasaEncryption.KLAP: fault_named("foreign-proof"),
    **dict.fromkeys(
        (
            TapoKasaEncryption.AES,
            TapoKasaEncryption.PASSTHROUGH,
            TapoKasaEncryption.TPAP,
        ),
        Fault(
            family=Family.CREDENTIAL,
            name="refused-login",
            level=Level.HTTP,
            body=json.dumps({ERROR_CODE: CODE_TPAP_CREDENTIALS}).encode(),
            forms=frozenset({Form.LOGIN, Form.AES_LOGIN}),
        ),
    ),
}

# Pauses after which a device that refuses every login was polled long
# enough: the state polls of a hub with the trigger cycles they meet, the
# refreshes of the device itself, the slow refresh of the battery powered
# devices and the longest interval of a read relayed to a paired device.
REFUSED_PAUSES: Final = (
    *(HUB_UPDATE_INTERVAL,) * 12,
    *(UPDATE_INTERVAL,) * 4,
    BATTERY_UPDATE_INTERVAL,
    CHILD_READ_INTERVAL,
)

# Logger and start of the only messages that may report a fault at error
# level: the refresh of a coordinator that failed, and one whose credentials
# were refused.
EXPECTED_ERRORS: Final = (
    (f"custom_components.{DOMAIN}.coordinator", "Error fetching "),
    (
        f"custom_components.{DOMAIN}.coordinator",
        "Authentication failed while fetching ",
    ),
)

# Translation keys of the exceptions of the integration.
EXCEPTIONS: Final = frozenset(
    json.loads(
        (
            Path(__file__).parents[1] / "custom_components" / DOMAIN / "strings.json"
        ).read_text(encoding="utf-8")
    )["exceptions"]
)

# Attributes of a state that two runs of the same scenario never share: the
# access token of a camera, drawn at random for each entity, and the address
# of its picture, which carries that token.
VOLATILE_ATTRIBUTES: Final = frozenset({"access_token", "entity_picture"})

# What an event entity shows in place of the time of its last event, which
# depends on when its run started.
FIRED: Final = "fired"

# A fired event: the event entity and the type of its event.
type Fired = tuple[str, str]

# What an entity shows: its state and its attributes.
type Shown = tuple[str, dict[str, Any]]

# Rank of each timer of the event loop in the order the timers were set.
type Timers = WeakKeyDictionary[asyncio.TimerHandle, int]


class Logs(logging.Handler):
    """Records of a test, those of the integration at every level.

    The records of the integration are kept apart from those pytest captures,
    which it keeps in the report of the test until the end of the session:
    only a record from info level up that the root logger takes goes on to
    it. The caplog fixture of Home Assistant sets the root logger to debug
    level, and the debug lines of the exhaustive fault plan on a hub, with
    the tracebacks of the failures they log and every client those hold,
    amount to gigabytes. The records of any other logger are those pytest
    captures.
    """

    def __init__(self, caplog: pytest.LogCaptureFixture) -> None:
        """Initialize the records of a test, with none of the integration yet."""
        super().__init__(logging.DEBUG)
        self._caplog = caplog
        self._integration: list[logging.LogRecord] = []

    @property
    def records(self) -> list[logging.LogRecord]:
        """Return every record since the records were last cleared."""
        return [
            *self._integration,
            *(
                record
                for record in self._caplog.records
                if not record.name.startswith(INTEGRATION_LOGGER)
            ),
        ]

    @override
    def emit(self, record: logging.LogRecord) -> None:
        """Keep a record of the integration, and pass it on from info level up."""
        self._integration.append(record)
        if record.levelno >= logging.INFO and (
            root := logging.getLogger()
        ).isEnabledFor(record.levelno):
            root.handle(record)

    def clear(self) -> None:
        """Forget every record."""
        self._integration.clear()
        self._caplog.clear()


@pytest.fixture(name="logs")
def logs_fixture(caplog: pytest.LogCaptureFixture) -> Generator[Logs]:
    """Record the logs of a test, those of the integration at debug level.

    Home Assistant records its tests at info level, which would keep the
    lines the integration only writes while debugging, those of retries,
    renewed sessions and refused requests included, from the search for
    secrets and for messages that end with a period.
    """
    logger = logging.getLogger(INTEGRATION_LOGGER)
    logs, level, propagate = Logs(caplog), logger.level, logger.propagate
    logger.addHandler(logs)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    yield logs
    logger.propagate = propagate
    logger.setLevel(level)
    logger.removeHandler(logs)


@pytest.fixture
def entities_enabled() -> Generator[None]:
    """Enable every entity of the entry in the registry.

    The fixture of Home Assistant that does the same puts a mock in place of
    the property every entity reads, and the mock records each read: over
    the thousands of runs of the exhaustive fault plan on a hub that pairs
    many devices, those records amount to gigabytes.
    """
    with patch.object(Entity, "entity_registry_enabled_default", True):
        yield


@pytest.fixture
def replayable() -> Generator[None]:
    """Make every run of a fixture send the same steps in the same order.

    The coordinators no longer draw a random offset to spread their
    refreshes, so that their timers fire in the same order in every run.
    The UDP discovery of the client is left unanswered at once: the faults
    are those of the HTTP exchanges, and a client that identifies a device
    again after one of them finds it over HTTP, without waiting for a
    datagram on the frozen clock of the test, which would never run out.

    Every job of a worker thread hands its outcome over at the next turn of
    the event loop. The key of an AES login comes from such a job: a thread
    that ran it before the loop awaits it would let the login go on before
    the timers due at the same time run, and their requests reach the gate
    of the device after it, while a slower thread lets them reach the gate
    first. The order would then depend on the load of the machine, and a
    fault aimed at a step of the clean run would hit another exchange.
    """
    with (
        patch(
            "homeassistant.helpers.update_coordinator.randint",
            return_value=RANDOM_MICROSECOND_MIN,
        ),
        patch.object(probe, "_async_discover", AsyncMock(return_value=None)),
        jobs_in_order(),
    ):
        yield


@dataclass(slots=True)
class Connections:
    """Request layers the client opened, and those it closed."""

    opened: list[TapoKasaProtocol] = field(default_factory=list)
    closed: list[TapoKasaProtocol] = field(default_factory=list)

    def left_open(self, since: int) -> int:
        """Return how many of the layers opened since a count are still open."""
        return sum(
            not any(protocol is closed for closed in self.closed)
            for protocol in self.opened[since:]
        )


@pytest.fixture(name="connections")
def connections_fixture() -> Generator[Connections]:
    """Note every request layer the client opens, and every one it closes."""
    connections = Connections()
    genuine_init, genuine_close = (
        TapoKasaProtocol.__init__,
        TapoKasaProtocol.async_close,
    )

    def opened(protocol: TapoKasaProtocol, *args: Any, **kwargs: Any) -> None:
        """Open a request layer and note it."""
        genuine_init(protocol, *args, **kwargs)
        connections.opened.append(protocol)

    async def closed(protocol: TapoKasaProtocol) -> None:
        """Note a request layer closed, and close it."""
        connections.closed.append(protocol)
        await genuine_close(protocol)

    with (
        patch.object(TapoKasaProtocol, "__init__", opened),
        patch.object(TapoKasaProtocol, "async_close", closed),
    ):
        yield connections


@pytest.fixture(name="timers")
def timers_fixture(hass: HomeAssistant) -> Generator[Timers]:
    """Rank the timers of the event loop of a test in the order they are set."""
    timers: Timers = WeakKeyDictionary()
    rank, genuine_call_at = 0, hass.loop.call_at

    def call_at(
        when: float,
        callback: Callable[..., object],
        *args: Any,
        context: Context | None = None,
    ) -> asyncio.TimerHandle:
        """Set a timer and rank it after every timer set before."""
        nonlocal rank
        handle = genuine_call_at(when, callback, *args, context=context)
        timers[handle], rank = rank, rank + 1
        return handle

    with patch.object(hass.loop, "call_at", call_at):
        yield timers


@dataclass(frozen=True, slots=True, kw_only=True)
class Outcome:
    """Where Home Assistant stands once a run settled."""

    state: ConfigEntryState
    devices: frozenset[str]
    entities: frozenset[str]
    unavailable: frozenset[str]
    shown: dict[str, Shown]
    target: str | None
    events: Counter[Fired]
    failing: frozenset[str]
    flows: tuple[str, ...]
    # Whether the hub answered a state poll within one interval of it after
    # the act, None for a scenario that does not tell.
    polled: bool | None
    # Whether the entry was set up again since the act, its runtime data no
    # longer the one it had right before the act.
    reloaded: bool
    # Exchanges of a login sent while the run settled, and those of them
    # sent before the suspension of the logins a fault announced was over.
    logins: int
    suspended: int


@dataclass(frozen=True, slots=True, kw_only=True)
class Run:
    """What a run sent during its scenario, what it showed then, and where it settled."""

    steps: list[Step]
    writes: Counter[str]
    ran: int
    acted: dict[str, Shown]
    owners: dict[str, str]
    outcome: Outcome
    # Identifiers of the devices of the entry its hub lists apart from its
    # child list once the run settled.
    apart: frozenset[str] = frozenset()


def _shown(state: State) -> Shown:
    """Return what an entity shows that two runs of the same scenario show alike.

    An event entity shows whether it fired, the events being compared on
    their own, and no state keeps the attributes no two runs share.
    """
    return (
        FIRED
        if state.domain == EVENT_DOMAIN
        and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        else state.state,
        {
            key: value
            for key, value in state.attributes.items()
            if key not in VOLATILE_ATTRIBUTES
        },
    )


def _available(shown: Shown | None) -> bool:
    """Tell whether an entity exists and is available."""
    return shown is not None and shown[0] != STATE_UNAVAILABLE


def _ring(doorbell: FakeDevice) -> None:
    """Make a doorbell report a ring as its last alarm.

    A doorbell that answers its last alarm and its alarm settings by the
    module asked for keeps answering the alarm settings as before.
    """
    previous = doorbell.responses.get(catalog.LAST_ALARM.method)
    doorbell.responses[catalog.LAST_ALARM.method] = (
        FakeSelection(({"system": {}}, RING_ALARM), ({}, previous))
        if isinstance(previous, FakeSelection)
        else RING_ALARM
    )


def _run_clock(device: FakeDevice) -> None:
    """Make the clock a SMART hub reports run with the clock of the test.

    A fixture reports a fixed time, from which the offset of the clock of a
    hub from the clock of Home Assistant is measured: a run that starts
    later than another would measure another offset. A clock that runs with
    the clock of the test is measured at no offset in every run. Any other
    device shows the time it reports as it is, the same fixed time in every
    run.
    """
    if CHILD_LIST[device.dialect] in device.responses and isinstance(
        reading := device.responses.get(catalog.SMART_TIME.method), dict
    ):
        device.responses[catalog.SMART_TIME.method] = lambda params: (
            reading | {"timestamp": int(time.time())}
        )


def _merged(current: JsonObject, written: JsonObject) -> JsonObject:
    """Return an object with the members written merged in, at every depth."""
    return current | {
        key: _merged(current[key], value)
        if isinstance(value, dict) and isinstance(current.get(key), dict)
        else value
        for key, value in written.items()
    }


def _setting(
    device: FakeDevice, read: str, answer: JsonObject
) -> Callable[[object], JsonObject]:
    """Return a write that merges what it sets into what a read answers, then answers."""

    def write(params: object) -> JsonObject:
        """Merge the parameters written into the answer of the read."""
        if isinstance(current := device.responses.get(read), dict):
            device.responses[read] = _merged(current, as_object(params))
        return answer

    return write


def _keep_settings(device: FakeDevice) -> None:
    """Make a camera, and every camera it relays to, keep the settings written.

    The simulated device keeps the settings the writes of the SMART dialect
    change; a camera answers its writes without changing what it reads. A
    write of the camera dialect that a camera runs, a method that sets what
    the method of the same name reads or the native set verb, merges its
    parameters into the answer of the read, so that a write that reached
    the camera shows on its entity, and one that did not leaves it as it
    was.
    """
    for camera in (device, *device.children.values()):
        if camera.dialect is not TapoKasaDialect.CAMERA:
            continue
        for method, answer in list(camera.responses.items()):
            if method.startswith("set") and isinstance(answer, dict):
                camera.responses[method] = _setting(
                    camera, "get" + method.removeprefix("set"), answer
                )


def _devices(device: FakeDevice) -> Iterator[FakeDevice]:
    """Yield a device and every device it relays to."""
    yield device
    for child in device.children.values():
        yield from _devices(child)


def _writes(device: FakeDevice, methods: frozenset[str]) -> Counter[str]:
    """Return how many times a device and its children ran each method of a set."""
    return Counter(
        call.method
        for each in _devices(device)
        for call in each.calls
        if call.method in methods
    )


def _ran(device: FakeDevice) -> int:
    """Return how many writes a device and its children ran, in any form."""
    return sum(len(each.writes()) for each in _devices(device))


def _interval(step: Step) -> timedelta:
    """Return the longest interval of the reads a step sent, zero if none has one.

    A step relayed to a device a hub pairs counts as zero: the entities its
    reads with an interval feed take turns between such devices, so runs
    are not compared on them once settled and no pause waits for them.
    """
    if step.children:
        return timedelta()
    return timedelta(
        seconds=max(
            (
                query.interval
                for query in (*catalog.CAMERA_QUERIES, *catalog.SMART_QUERIES)
                if query.interval is not None and query.method in step.methods
            ),
            default=0.0,
        )
    )


def _suspension(fault: Fault) -> timedelta:
    """Return how long a fault of suspended logins keeps the logins from the device.

    It is the time its answer tells, or the time the client assumes when it
    tells none.
    """
    data = as_object(as_object(as_object(fault.answer).get("result")).get("data"))
    return timedelta(
        seconds=left if type(left := data.get("sec_left")) is int else LOCKOUT_DELAY
    )


def _translated(err: BaseException | None) -> bool:
    """Tell whether an error is a translated error of the integration."""
    return (
        isinstance(err, HomeAssistantError)
        and err.translation_domain == DOMAIN
        and err.translation_key in EXCEPTIONS
    )


def _logins(steps: Sequence[Step], fired: Step | None) -> int:
    """Return how many logins a run started.

    A login is a run of exchanges of a login, the exchange a fault kept from
    the device excepted.
    """
    login = [step.form in LOGIN_FORMS and step != fired for step in steps]
    return sum(
        current and not previous for previous, current in pairwise([False, *login])
    )


def _request(step: Step) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Return what tells the request of a step from another: its methods and children."""
    return step.methods, step.top, step.children


def _longest_run(steps: Sequence[Step], method: str) -> int:
    """Return the most consecutive exchanges that carry a method at their top.

    The pages of one list are read in a row, while the client holds the
    device for them.
    """
    return max(
        (
            len(list(run))
            for carried, run in groupby(steps, key=lambda step: method in step.top)
            if carried
        ),
        default=0,
    )


def _fired(events: Sequence[Event[EventStateChangedData]]) -> Counter[Fired]:
    """Return how many times each event entity fired each type of event.

    An event is a new instant of an event entity that carries an event type;
    an entity that comes back from being unavailable shows its last event
    again, which is no new one.
    """
    instants = {
        (entity_id, new.state): new.attributes.get(ATTR_EVENT_TYPE)
        for event in events
        if (entity_id := event.data["entity_id"]).startswith("event.")
        and (new := event.data["new_state"]) is not None
        and event.data["old_state"] is not None
    }
    return Counter(
        (entity_id, event_type)
        for (entity_id, _), event_type in instants.items()
        if event_type is not None
    )


@dataclass(slots=True, kw_only=True)
class Bench:
    """Runs of one fixture, clean or with one fault, in one Home Assistant."""

    hass: HomeAssistant
    freezer: FrozenDateTimeFactory
    logs: Logs
    aioclient_mock: AiohttpClientMocker
    connections: Connections
    fixture_name: str
    scenario: Scenario
    written: str | None
    timers: Timers
    plan: FaultPlan | None = None
    wire: Wire | None = None
    raised: HomeAssistantError | None = None
    failures: list[str] = field(default_factory=list)
    hunted: int = 0
    events: list[Event[EventStateChangedData]] = field(default_factory=list)
    # Runtime data of the entry right before the act of the latest run, None
    # when the entry was not loaded then.
    runtime: TapoKasaRuntimeData | None = None

    @property
    def device(self) -> FakeDevice:
        """Return the simulated device of the current run."""
        assert self.plan is not None
        return self.plan.device

    async def async_entry(self) -> MockConfigEntry:
        """Remove the entry of the previous run, and add a fresh one for a fresh device.

        The fault plan is created with the first device, before Home
        Assistant creates the client session the HTTP mock answers. The
        clock of a hub runs with the clock of the test, and cameras keep the
        settings written. For a trigger cycle, every device the hub
        lists in a category that logs triggers keeps a log, empty until the
        scenario logs an entry.
        """
        if self.hass.config_entries.async_get_entry(ENTRY_ID) is not None:
            await self.hass.config_entries.async_remove(ENTRY_ID)
            await self.hass.async_block_till_done(wait_background_tasks=True)
        self.aioclient_mock.clear_requests()
        # The coordinators refresh on whole seconds of the clock while other
        # timers count from when they were set, so every run starts on a
        # whole second for its timers to fire in the same order.
        self.freezer.move_to(
            dt_util.utcnow().replace(microsecond=0) + timedelta(seconds=1)
        )
        _run_clock(device := FakeDevice.load(self.fixture_name))
        _keep_settings(device)
        if self.scenario is Scenario.TRIGGER:
            for child_id, _ in _triggering(device):
                child = device.children[child_id]
                child.responses.pop("get_trigger_logs", None)
                child.trigger_logs = []
        self.wire = wire_of(
            self.aioclient_mock, device, encryption := encryption_of(device)
        )
        if self.plan is None:
            self.plan = FaultPlan(self.aioclient_mock, device)
            self.events = async_capture_events(self.hass, EVENT_STATE_CHANGED)
        else:
            self.plan.device = device
        (entry := config_entry_of(device, encryption, stream_account=True)).add_to_hass(
            self.hass
        )
        self.logs.clear()
        self.events.clear()
        return entry

    async def async_advance(self, interval: timedelta = UPDATE_INTERVAL) -> None:
        """Move the time forward and run the timers due by then, the earliest first.

        async_fire_time_changed runs the timers due in the order of the heap
        of the event loop, which the cancelled timers of the earlier runs
        reshape: two timers due in one move, such as the cycle of the
        trigger logs and the state poll of a hub, could run in one order in
        the clean run and in the other in a replay, where a fault aimed at a
        step would then hit another exchange. A sorted list is a valid heap,
        so the timers are sorted by due time before they run, and those due
        at the same time, such as the firmware checks of a hub and of a
        camera it pairs, by the order they were set in.
        """
        get_scheduled_timer_handles(self.hass.loop).sort(
            key=lambda handle: (handle.when(), self.timers.get(handle, -1))
        )
        await advance(self.hass, self.freezer, interval)

    async def async_setup(self, entry: MockConfigEntry) -> None:
        """Set a config entry up, and let every task it started finish."""
        await self.hass.config_entries.async_setup(entry.entry_id)
        await self.hass.async_block_till_done(wait_background_tasks=True)

    def target(self) -> str | None:
        """Return the entity the write of the scenario is sent to.

        It is the entity of the case when it names one, and the first switch
        of the device itself that is on or off otherwise.
        """
        if self.written is not None:
            return self.written
        root = dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, ENTRY_ID), ENTRY_ID
        )
        assert root is not None
        return min(
            (
                entity.entity_id
                for entity in er.async_entries_for_config_entry(
                    er.async_get(self.hass), ENTRY_ID
                )
                if entity.domain == SWITCH_DOMAIN
                and entity.device_id == root.id
                and (state := self.hass.states.get(entity.entity_id)) is not None
                and state.state in (STATE_ON, STATE_OFF)
            ),
            default=None,
        )

    async def async_prepare(self, entry: MockConfigEntry) -> None:
        """Make the device of the run ready for the act of the scenario.

        Before a trigger cycle, the hub reads the trigger logs once, which
        makes what they hold history, then every device the hub lists in a
        category that logs triggers logs an entry. Before the ring of a
        doorbell, the doorbell, or every doorbell the hub pairs, reports a
        ring as its last alarm. Before the refresh of the devices a hub
        pairs over its sub-GHz radio, which send nothing at their first
        refresh, the coordinator of each of them is refreshed once, as its
        timer would: every read relayed to the device answers once, so that
        each holds a value the act may have to keep. They are refreshed in
        the order of their identifiers, which their timers keep.
        """
        match self.scenario:
            case Scenario.TRIGGER:
                await self.async_advance(timedelta(seconds=EVENT_MAX_DELAY))
                for child_id, event in _triggering(device := self.device):
                    device.log(child_id, event)
            case Scenario.RING:
                for _, doorbell in _doorbells(self.device):
                    _ring(doorbell)
            case Scenario.CHILD_REFRESH:
                for child_id in sorted(_listed(self.device)):
                    await entry.runtime_data.coordinators[child_id].async_refresh()
                await self.hass.async_block_till_done(wait_background_tasks=True)

    async def _async_write(self) -> None:
        """Change the target of the scenario the way its domain is changed.

        A switch or a siren is toggled, and a select takes its first other
        option.
        """
        assert (target := self.target()) is not None
        assert (state := self.hass.states.get(target)) is not None
        domain, service, data = (
            (state.domain, SERVICE_TOGGLE, {})
            if state.domain in (SWITCH_DOMAIN, SIREN_DOMAIN)
            else (
                SELECT_DOMAIN,
                SERVICE_SELECT_OPTION,
                {
                    ATTR_OPTION: next(
                        option
                        for option in state.attributes[ATTR_OPTIONS]
                        if option != state.state
                    )
                },
            )
        )
        try:
            await self.hass.services.async_call(
                domain, service, {ATTR_ENTITY_ID: target, **data}, blocking=True
            )
        except HomeAssistantError as err:
            self.raised = err
            if not _translated(err):
                self.failures.append(f"untranslated error {err!r}")
        await self.hass.async_block_till_done(wait_background_tasks=True)

    async def async_act(self, entry: MockConfigEntry) -> None:
        """Run what the scenario does once its config entry is ready for it.

        The error an action raised is kept, and an untranslated one is a
        failure.
        """
        self.raised = None
        match self.scenario:
            case Scenario.SETUP:
                await self.async_setup(entry)
            case Scenario.REFRESH:
                await self.async_advance()
            case Scenario.RING:
                # A doorbell paired with a hub runs on a battery and is read
                # at the slow interval, which the refresh that follows its
                # first firmware check starts over: the coordinator of every
                # doorbell is refreshed directly, as its timer would.
                for doorbell_id, _ in _doorbells(self.device):
                    await entry.runtime_data.coordinators[doorbell_id].async_refresh()
                await self.hass.async_block_till_done(wait_background_tasks=True)
            case Scenario.TRIGGER:
                await self.async_advance(timedelta(seconds=EVENT_MAX_DELAY))
            case Scenario.WRITE | Scenario.CHILD_WRITE:
                await self._async_write()
            case Scenario.CHILD_REFRESH:
                await self.async_advance(CHILD_READ_INTERVAL)

    def coordinators_failing(self, *, translated: bool) -> Iterator[str]:
        """Yield the names of the coordinators of the entry whose last refresh failed.

        With translated, only those whose failure is not a translated error
        of the integration are yielded, with that failure.
        """
        entry = self.hass.config_entries.async_get_entry(ENTRY_ID)
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            return
        for coordinator in entry.runtime_data.coordinators.values():
            if coordinator.last_update_success:
                continue
            if not translated:
                yield coordinator.name
            elif not _translated(coordinator.last_exception):
                yield f"{coordinator.name}: {coordinator.last_exception!r}"

    def compared(self, *, turns: bool = False) -> list[er.RegistryEntry]:
        """Return the entities of the entry that runs are compared on.

        The entities of the devices a hub pairs that a read with an interval
        creates are left out, but with turns: those devices take turns for
        such reads, and which of them had theirs at a given time depends on
        the timing of the run.
        """
        taking = frozenset() if turns else self._turn_taking()
        return [
            entity
            for entity in er.async_entries_for_config_entry(
                er.async_get(self.hass), ENTRY_ID
            )
            if entity.entity_id not in taking
        ]

    def shown(self, *, turns: bool = False) -> dict[str, Shown]:
        """Return what each entity of the entry that runs are compared on shows."""
        return {
            entity.entity_id: _shown(state)
            for entity in self.compared(turns=turns)
            if (state := self.hass.states.get(entity.entity_id)) is not None
        }

    def acted(self) -> dict[str, Shown]:
        """Return what each entity shows right before or right after the act.

        The refresh of the devices a hub pairs over its sub-GHz radio is
        compared on the entities of the reads they take turns for as well:
        its act lets each of them have its turn for every read relayed to
        it, in every run, and those reads are what the faults of the act
        break.
        """
        return self.shown(turns=self.scenario is Scenario.CHILD_REFRESH)

    def state_polls(self) -> int:
        """Return how many state polls the device reached directly answered.

        The read of its identity goes with every state poll of a hub.
        """
        return sum(call.method in IDENTITY_METHODS for call in self.device.calls)

    def apart(self) -> frozenset[str]:
        """Return the identifiers of the devices the hub of the entry lists apart.

        They are the cameras a camera hub lists apart from its child list,
        none while the entry is not loaded.
        """
        entry = self.hass.config_entries.async_get_entry(ENTRY_ID)
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            return frozenset()
        return frozenset(
            coordinator.identifier
            for coordinator in entry.runtime_data.coordinators.values()
            if coordinator.device.general
        )

    def owners(self) -> dict[str, str]:
        """Return the identifier of the device of each entity of the entry."""
        devices = dr.async_get(self.hass)
        return {
            entity.entity_id: identifier
            for entity in er.async_entries_for_config_entry(
                er.async_get(self.hass), ENTRY_ID
            )
            if entity.device_id is not None
            and (device := devices.async_get(entity.device_id)) is not None
            for domain, identifier in device.identifiers
            if domain == DOMAIN
        }

    async def async_settle(
        self, step: Step | None = None, fault: Fault | None = None
    ) -> Outcome:
        """Give the integration time to recover, then tell where it stands.

        A run broken at a step that sent a read with an interval longer than
        the pauses also waits for that read to be sent again, which is when
        what it shows recovers, then for one more refresh, in case the read
        waited behind the slow reads of another device. A run whose device
        suspended the logins first waits for the suspension to end, which
        is when its recovery starts. After the refresh of the devices a hub
        pairs over its sub-GHz radio, the first pause lasts one interval of
        the state poll of the hub, after which the outcome tells whether the
        hub answered its next state poll by then. The outcome also counts
        the exchanges of a login sent while the run settled, and those sent
        before the suspension of the logins a fault announced was over.
        """
        start, polled, suspended = len(self.aioclient_mock.mock_calls), None, 0
        if self.scenario is Scenario.CHILD_REFRESH:
            polls = self.state_polls()
            await self.async_advance(HUB_UPDATE_INTERVAL)
            polled = self.state_polls() > polls
        if fault is not None and fault.family is Family.LOCKOUT:
            # The act and the fault came at one time of the clock, which
            # each pause moves one interval on: the logins are counted once
            # the pauses that end before the suspension is over have passed.
            held = _suspension(fault) // UPDATE_INTERVAL - 1
            for pause in range(LOCKOUT_PAUSE // UPDATE_INTERVAL):
                if pause == held:
                    suspended = self.logins(start)
                await self.async_advance()
        for pause in (
            *SETTLE,
            *(
                (interval, UPDATE_INTERVAL)
                if step is not None
                and (interval := _interval(step)) > sum(SETTLE, timedelta())
                else ()
            ),
        ):
            await self.async_advance(pause)
        entry = self.hass.config_entries.async_get_entry(ENTRY_ID)
        assert entry is not None
        entities = self.compared()
        target = (
            self.target()
            if self.scenario in (Scenario.WRITE, Scenario.CHILD_WRITE)
            else None
        )
        return Outcome(
            state=entry.state,
            devices=frozenset(
                identifier
                for device in dr.async_entries_for_config_entry(
                    dr.async_get(self.hass), ENTRY_ID
                )
                for _, identifier in device.identifiers
            ),
            entities=frozenset(entity.entity_id for entity in entities),
            unavailable=frozenset(
                entity.entity_id
                for entity in entities
                if (state := self.hass.states.get(entity.entity_id)) is None
                or state.state == STATE_UNAVAILABLE
            ),
            shown=self.shown(),
            target=None
            if target is None or (state := self.hass.states.get(target)) is None
            else state.state,
            events=_fired(self.events),
            failing=frozenset(self.coordinators_failing(translated=False)),
            flows=tuple(flow_sources(self.hass)),
            polled=polled,
            reloaded=entry.state is ConfigEntryState.LOADED
            and self.runtime is not None
            and entry.runtime_data is not self.runtime,
            logins=self.logins(start),
            suspended=suspended,
        )

    def logins(self, start: int) -> int:
        """Return how many exchanges of a login were sent from a call of the HTTP mock on.

        The exchanges a fault answered in place of the device count, as
        they reached the device in the run the fault stands for.
        """
        return sum(
            exchange_form(URL(url), data) in LOGIN_FORMS
            for _, url, data, _ in self.aioclient_mock.mock_calls[start:]
        )

    def _turn_taking(self) -> frozenset[str]:
        """Return the entities of the devices a hub pairs that a read with an interval creates."""
        entry = self.hass.config_entries.async_get_entry(ENTRY_ID)
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            return frozenset()
        return frozenset(
            entity.entity_id
            for platform in async_get_platforms(self.hass, DOMAIN)
            for entity in platform.entities.values()
            if isinstance(entity, TapoKasaEntity)
            and entity.coordinator.device is not entry.runtime_data.device
            and entity.entity_description.query.interval is not None
        )

    def hunt(self, run: str) -> None:
        """Note as failures the records of a run that leak a secret or end with a period.

        The debug records of the integration searched are counted, so that a
        test can tell that the search saw them.
        """
        records = self.logs.records
        self.hunted += sum(
            record.levelno == logging.DEBUG
            and record.name.startswith(INTEGRATION_LOGGER)
            for record in records
        )
        self.failures.extend(
            f"{run}: leak: {leak}"
            for leak in log_leaks(records, self.device, self.wire)
        )

    async def _async_run(
        self, fault: tuple[Step, Fault] | None, *, act: bool = True
    ) -> tuple[MockConfigEntry, list[Step], int, dict[str, Shown]]:
        """Run the scenario on a fresh entry, with a fault at a step if any.

        Without act, the entry is set up and made ready for the act of the
        scenario, which is left out. The steps the act sent are returned,
        with the request layers opened before it and what the entities
        showed then.
        """
        entry = await self.async_entry()
        assert self.plan is not None
        if self.scenario is not Scenario.SETUP:
            await self.async_setup(entry)
        await self.async_prepare(entry)
        opened, before = len(self.connections.opened), self.acted()
        self.runtime = getattr(entry, "runtime_data", None)
        with self.plan.record() as steps:
            if fault is not None:
                self.plan.inject(fault[0].index, fault[1])
            if act:
                await self.async_act(entry)
        return entry, list(steps), opened, before

    async def async_record(self, *, act: bool = True) -> Run:
        """Run the scenario clean, and return what it sent and where it settles.

        Without act, the run stops short of the act of the scenario, and
        settles where a write that never reached the device leaves it.
        """
        _, steps, _, _ = await self._async_run(None, act=act)
        acted = self.acted()
        written = frozenset().union(*(step.writes for step in steps))
        ran = _ran(self.device)
        outcome = await self.async_settle()
        self.hunt(f"{self.fixture_name}-{self.scenario}-clean")
        return Run(
            steps=steps,
            writes=_writes(self.device, written),
            ran=ran,
            acted=acted,
            owners=self.owners(),
            outcome=outcome,
            apart=self.apart(),
        )

    async def async_replay(
        self, step: Step, fault: Fault, clean: Run, unwritten: Run | None
    ) -> None:
        """Run the scenario with one fault at one step, and note what went wrong.

        unwritten is the run of a write scenario that stops short of the
        write. Once settled, the entities show what the device holds: what
        they show in the clean run when the device ran a write during the
        act, in its own form or in the form of its fallback, and what they
        show in the unwritten run when it ran none. A fault that refuses
        the list of the cameras a hub lists apart for good leaves the run
        without them.
        """
        failures = len(self.failures)
        entry, steps, opened, before = await self._async_run((step, fault))
        assert self.plan is not None
        fired, raised = self.plan.fired, self.raised is not None
        basis = (
            clean
            if unwritten is None or _ran(self.device) > unwritten.ran
            else unwritten
        )
        expected = (
            (_without_apart(clean.outcome, clean), _without_apart(basis.outcome, clean))
            if _refuses_apart(self.scenario, step, fault, clean.steps)
            else (clean.outcome, basis.outcome)
        )
        problems = [
            *self._setup_problems(entry, opened),
            *(
                f"refresh failed untranslated: {failing}"
                for failing in self.coordinators_failing(translated=True)
            ),
            *_traffic_problems(step, fault, steps, clean.steps, fired),
            *_relay_problems(
                fault,
                step,
                fired,
                (before, self.acted()),
                basis,
                listed := _listed(self.device),
            ),
        ]
        held = self.held(step)
        outcome = await self.async_settle(step, fault)
        writes = _writes(self.device, frozenset(clean.writes))
        problems.extend(
            (
                *_write_problems(
                    step,
                    fault,
                    writes,
                    None if raised else outcome.target,
                    clean,
                    encryption=encryption_of(self.device),
                    relayed=self.scenario is Scenario.CHILD_WRITE
                    and raised
                    and unwritten is not None
                    and unwritten.outcome.target != clean.outcome.target,
                ),
                *_problems(step, fault, fired, outcome, *expected, self.logs.records),
                *_kept_problems(
                    fault,
                    step,
                    fired,
                    listed,
                    (steps, clean.steps),
                    held,
                    outcome,
                ),
            )
        )
        self.hunt(f"{self.fixture_name}-{self.scenario}-{step.name}-{fault.name}")
        self.failures[failures:] = [
            f"{self.fixture_name}-{self.scenario}-{step.name}-{fault.name}: {problem}"
            for problem in (*self.failures[failures:], *problems)
        ]

    def held(self, step: Step) -> frozenset[str]:
        """Return the reads the device a step relayed to holds back, by key.

        A device holds a read back after the read failed in a way that
        counts against it, until its hold has passed. Nothing is held back
        for a step that relayed to no device of the loaded entry.
        """
        entry = self.hass.config_entries.async_get_entry(ENTRY_ID)
        if (
            not step.children
            or entry is None
            or entry.state is not ConfigEntryState.LOADED
            or (coordinator := entry.runtime_data.coordinators.get(step.children[0]))
            is None
        ):
            return frozenset()
        return frozenset(
            key
            for key, backoff in coordinator.device.backoff.items()
            if backoff.failures
        )

    def _setup_problems(self, entry: MockConfigEntry, opened: int) -> Iterator[str]:
        """Yield what a setup that failed did wrong.

        It is retried under a translated reason, or ends on a
        reauthentication flow, and leaves no connection open.
        """
        if (
            self.scenario is not Scenario.SETUP
            or entry.state is ConfigEntryState.LOADED
        ):
            return
        if entry.state is ConfigEntryState.SETUP_RETRY:
            if entry.error_reason_translation_key not in EXCEPTIONS:
                yield f"setup retried under {entry.error_reason_translation_key}"
        elif entry.state is not ConfigEntryState.SETUP_ERROR or flow_sources(
            self.hass
        ) != [SOURCE_REAUTH]:
            yield f"setup ended {entry.state} with flows {flow_sources(self.hass)}"
        if left := self.connections.left_open(opened):
            yield f"failed setup left {left} connections open"


def _times_out(fault: Fault) -> bool:
    """Tell whether a fault is a time limit that ran out, on the wire or at the hub.

    A hub refuses a relay that way when its child does not answer in time.
    """
    return (
        fault.exception is not None and isinstance(fault.exception(URL()), TimeoutError)
    ) or (fault.level is Level.RELAY and fault.code == CODE_DEVICE_TIMEOUT)


def _relayed(
    fault: Fault, step: Step, fired: Step | None, listed: frozenset[str]
) -> bool:
    """Tell whether a fault broke a read relayed to one device a hub pairs, or that device.

    step is the step of the clean run the fault was aimed at, which tells
    what the exchange carried even when the fault kept it from the device,
    and fired the step it broke. A fault of the relay or of the device
    counts wherever it struck. Any other fault counts where it struck a
    read relayed to a device the hub lists with its state, but refused
    credentials and suspended logins, which stop every read of the entry
    whatever device they were for.
    """
    return (
        fired is not None
        and bool(step.children)
        and (
            fault.level in (Level.RELAY, Level.CHILD)
            or (
                step.kind is StepKind.RELAY
                and step.children[0] in listed
                and fault.family not in (Family.CREDENTIAL, Family.LOCKOUT)
            )
        )
    )


def _slow_reads(step: Step) -> frozenset[str]:
    """Return the keys of the reads with an interval a step relayed to a device a hub pairs."""
    return frozenset(
        query.key
        for query in catalog.SMART_QUERIES
        if query.children
        and query.interval is not None
        and query.method in step.methods
    )


def _relay_problems(
    fault: Fault,
    step: Step,
    fired: Step | None,
    shown: tuple[dict[str, Shown], dict[str, Shown]],
    basis: Run,
    listed: frozenset[str],
) -> Iterator[str]:
    """Yield the entities a fault of one device a hub pairs showed wrong at once.

    shown holds what the entities of the faulty run showed right before its
    act and right after it, and listed the devices the hub lists with their
    state. Right after a fault of a read relayed to one device a hub pairs,
    or of that device, the hub and the other devices it pairs show what they
    show right after the act of the basis run: they keep their state and
    stay available. An entity of the device itself keeps its value: it
    shows what it showed before the act, what the basis run shows after it,
    or nothing, but for an event entity, whose event may come later. A
    device the hub lists with its state stays available, since that state
    alone tells whether it is within reach, and so does any device after a
    relay that ran out of time; a camera paired with a camera hub may become
    unavailable otherwise, its own reads failing as a whole.
    """
    if not _relayed(fault, step, fired, listed):
        return
    target = step.children[0]
    child = f"{ENTRY_ID}_{target}"
    before, after = shown
    for entity_id, expected in basis.acted.items():
        if (got := after.get(entity_id)) == expected:
            continue
        if basis.owners.get(entity_id) != child:
            yield (
                f"{entity_id} shows {got} instead of {expected} "
                f"after a fault relayed to {child}"
            )
        elif not _available(got):
            if _available(before.get(entity_id)):
                if target in listed:
                    yield f"{entity_id} unavailable after a fault relayed to its device"
                elif _times_out(fault):
                    yield f"{entity_id} unavailable after a relay out of time"
        elif got != before.get(entity_id) and not entity_id.startswith(
            f"{EVENT_DOMAIN}."
        ):
            yield (
                f"{entity_id} shows {got} instead of {expected} or its previous "
                f"value after a fault relayed to its device"
            )


def _logs_in_after(steps: Sequence[Step], step: Step | None) -> bool:
    """Tell whether the exchange right after a step of a run is one of a login."""
    return any(
        earlier == step and later.form in LOGIN_FORMS
        for earlier, later in pairwise(steps)
    )


def _kept_problems(
    fault: Fault,
    step: Step,
    fired: Step | None,
    listed: frozenset[str],
    runs: tuple[Sequence[Step], Sequence[Step]],
    held: frozenset[str],
    outcome: Outcome,
) -> Iterator[str]:
    """Yield what a fault of a read relayed to one device a hub pairs changed beyond it.

    runs holds the steps of the faulty run and of the clean one, and held
    the reads the device held back right after the act. The hub keeps its
    session after a relay that ran out of time, since it was waiting for its
    child, and after a code the hub or the device answered for the relay,
    since the hub answered: the exchange that follows goes out on it, as in
    the clean run. A new session follows only once the hub turned the old
    one down, as a hub that checks the sequence numbers of its frames does
    with the frame after one a fault kept from it. A read relayed to a
    device the hub lists with its state, in a relay that ran out of time or
    that the hub refused, is held back. The entry is not reloaded, and the
    hub answers its next state poll at its interval where the outcome tells.
    """
    if not _relayed(fault, step, fired, listed):
        return
    timeout = _times_out(fault)
    if (
        (timeout or fault.level in (Level.RELAY, Level.CHILD))
        and _logs_in_after(runs[0], fired)
        and not _logs_in_after(runs[1], step)
    ):
        yield "session of the hub dropped right after a fault relayed to a device it pairs"
    if (
        step.kind is StepKind.RELAY
        and step.children[0] in listed
        and (timeout or fault.level is Level.RELAY)
        and (free := _slow_reads(step) - held)
    ):
        yield f"reads {sorted(free)} not held back after a fault relayed to their device"
    if outcome.reloaded:
        yield "entry reloaded after a fault relayed to a device its hub pairs"
    if outcome.polled is False:
        yield "next state poll of the hub late after a fault relayed to a device it pairs"


def _traffic_problems(
    step: Step,
    fault: Fault,
    steps: Sequence[Step],
    clean: Sequence[Step],
    fired: Step | None,
) -> Iterator[str]:
    """Yield what a faulty run sent beyond the clean one.

    Each method the faulty step carried, relays aside, is sent at most once
    per attempt of the queries that carried it in the clean run, a query
    being attempted at most the retries more than once, but for the pages
    of a list that never ends, read in a row up to the limit of pages of
    the client; and the run logs in at most once more. Once the device
    suspended the logins, or refused the credentials at a login exchange or
    with a code of refused credentials at a request, no exchange of a login
    follows until the run ends, for any query: each would count towards a
    lockout of the device, and only a reauthentication, which updates the
    entry, or the end of the suspension may try again. A request refused
    with a code of a user name, which only a login reads as refused
    credentials, is not sent again right after a new login.
    """
    sent, expected = (
        Counter(
            method
            for other in run
            for method in other.methods
            if method not in RELAY_METHODS
        )
        for run in (steps, clean)
    )
    pages = (
        frozenset(step.top) & (CHILD_LIST_METHODS | COMPONENT_METHODS)
        if fault.sticky
        else frozenset()
    )
    for method in dict.fromkeys(step.methods):
        if method in pages:
            if (longest := _longest_run(steps, method)) > PAGE_LIMIT:
                yield f"{longest} pages of {method} read in a row"
        elif sent[method] > expected[method] * (DEFAULT_RETRIES + 1):
            yield f"{method} sent {sent[method]} times, {expected[method]} in the clean run"
    if (logins := _logins(steps, fired)) > (
        expected_logins := _logins(clean, None)
    ) + 1:
        yield f"{logins} logins, {expected_logins} in the clean run"
    if fault.family not in (Family.CREDENTIAL, Family.LOCKOUT) or fired is None:
        return
    later = [other for other in steps if other.index > fired.index]
    if (
        fault.family is Family.LOCKOUT
        or fired.form in LOGIN_FORMS
        or fault.code in AUTH_CODES
    ):
        yield from (
            f"login exchange {other.name} after {fault.name}"
            for other in later
            if other.form in LOGIN_FORMS
        )
    elif (
        (login := len(list(takewhile(lambda other: other.form in LOGIN_FORMS, later))))
        and login < len(later)
        and _request(later[login]) == _request(fired)
    ):
        yield f"{later[login].name} sent again after a login that followed {fault.name}"


def _write_problems(
    step: Step,
    fault: Fault,
    writes: Counter[str],
    shown: str | None,
    clean: Run,
    *,
    encryption: TapoKasaEncryption,
    relayed: bool,
) -> Iterator[str]:
    """Yield what a faulty run did wrong with the write of its scenario.

    A write reaches the device at most as often as in the clean run, and a
    write of the faulty step an HTTP fault kept from the device is not sent
    again: nothing tells the client that the device did not run it, but for
    a status by which the transport of the login scheme of the device, its
    encryption, tells a request turned down for its session. A device that
    refuses a write ran nothing, so the write may follow in
    another form, alone after a batch the device did not take, or as the
    fallback the integration sends for a write refused. A write that raised
    nothing shows, as the state of its entity once the run settled, the
    state the clean run shows; shown is None for a write that raised. An
    entity left unavailable by refused credentials shows nothing either way.

    relayed tells that a write relayed to a device a hub pairs raised, a
    write whose entity shows another state once it ran than when it did
    not. Such a write is read back: when the faulty step carried it and the
    device ran it all the same, as often as in the clean run, the read
    shows it applied and nothing may be raised.
    """
    for method, count in writes.items():
        if count > clean.writes[method]:
            yield f"{method} sent {count} times, {clean.writes[method]} in the clean run"
    if (
        step.writes & frozenset(clean.writes)
        and not fault.decoded
        and not fault.ran
        and fault.status not in UNRUN_STATUSES.get(encryption, ())
        and any(writes[method] for method in step.writes)
    ):
        yield "write kept from the device sent again"
    if (
        clean.writes
        and shown not in (None, STATE_UNAVAILABLE)
        and shown != clean.outcome.target
    ):
        yield f"write reported as done, shows {shown} instead of {clean.outcome.target}"
    if (
        relayed
        and fault.ran
        and step.writes & frozenset(clean.writes)
        and writes == clean.writes
    ):
        yield "write the device ran reported as failed"


def _problems(
    step: Step,
    fault: Fault,
    fired: Step | None,
    outcome: Outcome,
    clean: Outcome,
    basis: Outcome,
    records: list[logging.LogRecord],
) -> Iterator[str]:
    """Yield where a replay settled wrong, and what it logged wrong.

    basis is the outcome whose entities show what the replay shows. A run
    whose device suspended the logins sent no exchange of a login before
    the suspension was over.
    """
    if fired is None or (fired.index, fired.path) != (step.index, step.path):
        yield f"fault injected at {fired} instead"
    if SOURCE_REAUTH in outcome.flows and _refuses(fault, fired):
        yield from _reauth_problems(outcome, clean)
    else:
        yield from _settled_problems(outcome, clean, basis)
    if outcome.suspended:
        yield f"{outcome.suspended} login exchanges while the logins were suspended"
    for record in records:
        if record.exc_info and record.levelno >= logging.WARNING:
            yield f"traceback logged by {record.name}: {record.getMessage()}"
        elif record.levelno >= logging.ERROR and not any(
            record.name == logger and record.getMessage().startswith(start)
            for logger, start in EXPECTED_ERRORS
        ):
            yield f"error logged by {record.name}: {record.getMessage()}"


def _refuses_apart(
    scenario: Scenario, step: Step, fault: Fault, steps: Sequence[Step]
) -> bool:
    """Tell whether a fault refuses the list of the cameras a hub lists apart for good.

    The fault refuses the read of that list as a request the hub does not
    know at the first step of a setup that carries it: the hub did not
    answer the list on the connection yet, and so does not have it. Only a
    setup makes a connection among the scenarios; in the others, the hub
    answered the list at the setup, which a refusal then only holds back,
    or refused it for good there and is not asked for it again. A fault of
    the first method of a batch must fall on the read of the list.
    """
    method = catalog.GENERAL_CAMERAS.method
    return (
        scenario is Scenario.SETUP
        and fault.code in UNKNOWN_REQUESTS.get(fault.family, ())
        and step == next((sent for sent in steps if method in sent.methods), None)
        and (fault.family is not Family.METHOD or step.top[:1] == (method,))
    )


def _without_apart(outcome: Outcome, clean: Run) -> Outcome:
    """Return an outcome without the cameras the hub of a clean run lists apart.

    Their devices and their entities are left out, and so is what those
    entities show.
    """
    entities = frozenset(
        entity_id
        for entity_id, identifier in clean.owners.items()
        if identifier in clean.apart
    )
    return replace(
        outcome,
        devices=outcome.devices - clean.apart,
        entities=outcome.entities - entities,
        unavailable=outcome.unavailable - entities,
        shown={
            entity_id: shown
            for entity_id, shown in outcome.shown.items()
            if entity_id not in entities
        },
    )


def _refuses(fault: Fault, fired: Step | None) -> bool:
    """Tell whether a fault may refuse the credentials at the step it fired at.

    A fault of the credentials may wherever it fires, and so may a code of
    a lost session answered to a login posted to the root of a device, which
    reads it as refused credentials since no session exists yet.
    """
    return fault.family is Family.CREDENTIAL or (
        fault.family is Family.SESSION
        and fault.code in LOGIN_REFUSALS
        and fired is not None
        and fired.form is Form.LOGIN
    )


def _reauth_problems(outcome: Outcome, clean: Outcome) -> Iterator[str]:
    """Yield what a run that ended on refused credentials did wrong.

    Exactly one reauthentication flow is in progress, nothing logged in
    while the run settled whatever the pollers of the entry did, and a
    loaded entry kept its devices and entities.
    """
    if outcome.flows != (SOURCE_REAUTH,):
        yield f"flows {outcome.flows} instead of one reauthentication"
    if outcome.logins:
        yield f"{outcome.logins} login exchanges with the credentials refused"
    if outcome.state is ConfigEntryState.LOADED:
        yield from _differences(outcome, clean, ("devices", "entities"))
    elif outcome.state is not ConfigEntryState.SETUP_ERROR:
        yield f"entry {outcome.state} with credentials refused"


def _settled_problems(
    outcome: Outcome, clean: Outcome, basis: Outcome
) -> Iterator[str]:
    """Yield where a run settled elsewhere than the clean one.

    Every entity shows the state and the attributes it shows in the basis.
    """
    if outcome.state is not clean.state:
        yield f"entry {outcome.state} instead of {clean.state}"
    yield from _differences(outcome, clean, ("devices", "entities", "unavailable"))
    yield from (
        f"{entity_id} shows {outcome.shown[entity_id]} instead of {shown}"
        for entity_id, shown in basis.shown.items()
        if entity_id in outcome.shown and outcome.shown[entity_id] != shown
    )
    if outcome.events != clean.events:
        yield f"events {dict(outcome.events)} instead of {dict(clean.events)}"
    if outcome.failing != clean.failing:
        yield (
            f"coordinators failing: {sorted(outcome.failing)}, "
            f"{sorted(clean.failing)} in the clean run"
        )
    if outcome.flows:
        yield f"flows in progress: {outcome.flows}"


def _differences(
    outcome: Outcome, clean: Outcome, members: Sequence[str]
) -> Iterator[str]:
    """Yield the members of the outcomes whose sets differ."""
    for member in members:
        if (got := getattr(outcome, member)) != (expected := getattr(clean, member)):
            yield f"{member} lack {sorted(expected - got)}, add {sorted(got - expected)}"


async def _async_run_plan(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    logs: Logs,
    aioclient_mock: AiohttpClientMocker,
    connections: Connections,
    timers: Timers,
    case: tuple[str, Scenario, str | None],
    selection: Callable[[Sequence[Step]], list[tuple[Step, Fault]]],
) -> Run:
    """Record a scenario clean, then replay it once per fault a selection picks.

    The clean run is returned, for a caller to check what it compared with.
    """
    fixture_name, scenario, written = case
    bench = Bench(
        hass=hass,
        freezer=freezer,
        logs=logs,
        aioclient_mock=aioclient_mock,
        connections=connections,
        fixture_name=fixture_name,
        scenario=scenario,
        written=written,
        timers=timers,
    )
    # The first setup of the integration in a Home Assistant also sets its
    # component and its platforms up, which shifts its timers against those
    # of the setups that follow: that run is compared with no other.
    await bench.async_record()
    clean = await bench.async_record()
    assert clean.outcome.state is ConfigEntryState.LOADED
    assert not clean.outcome.flows
    assert scenario not in (Scenario.TRIGGER, Scenario.RING) or clean.outcome.events
    assert all(count == 1 for count in clean.outcome.events.values())
    unwritten = None
    if scenario in (Scenario.WRITE, Scenario.CHILD_WRITE):
        unwritten = await bench.async_record(act=False)
        assert clean.ran > unwritten.ran
    # The refresh of the devices a hub pairs over its sub-GHz radio breaks
    # the reads relayed to them alone, which no other scenario sends: the
    # rest of its act reads the hub.
    for step, fault in selection(
        [step for step in clean.steps if step.kind is StepKind.RELAY]
        if scenario is Scenario.CHILD_REFRESH
        else clean.steps
    ):
        await bench.async_replay(step, fault, clean, unwritten)

    assert not bench.failures, "\n".join(bench.failures)
    assert bench.hunted
    return clean


@pytest.mark.parametrize(("fixture_name", "scenario", "written"), CASES)
async def test_faults_of_each_family(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    logs: Logs,
    aioclient_mock: AiohttpClientMocker,
    connections: Connections,
    timers: Timers,
    fixture_name: str,
    scenario: Scenario,
    written: str | None,
) -> None:
    """Test that the integration recovers from one fault of each family.

    Each class of step the clean run sent gets one fault of every family
    that applies to it, and each step one fault at least. The faults of a
    family are drawn from the seed of the case on.
    """
    await _async_run_plan(
        hass,
        freezer,
        logs,
        aioclient_mock,
        connections,
        timers,
        (fixture_name, scenario, written),
        partial(pr_selection, seed=SEEDS[fixture_name, scenario, written]),
    )


@pytest.mark.parametrize("name", APART_REFUSALS)
async def test_cameras_listed_apart_refused_for_good_at_a_setup(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    logs: Logs,
    aioclient_mock: AiohttpClientMocker,
    connections: Connections,
    timers: Timers,
    name: str,
) -> None:
    """Test a setup at which a camera hub refuses the list of the cameras it lists apart for good.

    The clean run lists cameras apart, and the fault refuses the first read
    of their list as a request the hub does not know, at the top of the
    answer or in the answer of the method: the replay settles where the
    clean run does without these cameras, their devices or their entities.
    The rotation of the faults of each family may draw no such pair, which
    this replays on every run.
    """
    picked: list[Step] = []

    def selection(steps: Sequence[Step]) -> list[tuple[Step, Fault]]:
        """Pick the first read of the list, with the fault that refuses it for good."""
        step = next(step for step in steps if GENERAL_METHOD in step.methods)
        fault = fault_named(name)
        assert _refuses_apart(Scenario.SETUP, step, fault, steps)
        picked.append(step)
        return [(step, fault)]

    clean = await _async_run_plan(
        hass,
        freezer,
        logs,
        aioclient_mock,
        connections,
        timers,
        (GENERAL_HUB, Scenario.SETUP, None),
        selection,
    )

    assert picked
    assert clean.apart
    assert clean.apart <= clean.outcome.devices


@pytest.mark.parametrize("fixture_name", REFUSING_FIXTURES)
async def test_credentials_refused_for_good(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    logs: Logs,
    aioclient_mock: AiohttpClientMocker,
    connections: Connections,
    timers: Timers,
    fixture_name: str,
) -> None:
    """Test that a device that refuses every login gets one login of the entry.

    The device forgets the session of the client, then refuses every login.
    Each poller of the entry needs a login at once: the state poll, the
    cycle of the trigger logs, the reads relayed to the devices a hub pairs
    and the slow reads. The first refusal stops every later login whatever
    the pollers do, each of them failing with a translated error of the
    integration, and one reauthentication flow starts.
    """
    bench = Bench(
        hass=hass,
        freezer=freezer,
        logs=logs,
        aioclient_mock=aioclient_mock,
        connections=connections,
        fixture_name=fixture_name,
        scenario=Scenario.REFRESH,
        written=None,
        timers=timers,
    )
    await bench.async_setup(entry := await bench.async_entry())
    assert entry.state is ConfigEntryState.LOADED
    assert bench.plan is not None
    assert bench.wire is not None
    bench.plan.inject(None, fault := REFUSED_LOGINS[encryption_of(bench.device)])
    bench.wire.expire()
    with bench.plan.record() as steps:
        for pause in REFUSED_PAUSES:
            await bench.async_advance(pause)
        refused = [step for step in steps if step.form in fault.forms]

    assert len(refused) == 1
    assert bench.plan.fired == refused[0]
    assert flow_sources(hass) == [SOURCE_REAUTH]
    assert entry.state is ConfigEntryState.LOADED
    assert list(bench.coordinators_failing(translated=False))
    assert not list(bench.coordinators_failing(translated=True))
    assert not [
        record
        for record in logs.records
        if record.exc_info and record.levelno >= logging.WARNING
    ]
    bench.hunt(fixture_name)
    assert not bench.failures


async def _steps_with(
    bench: Bench, submit: Callable[..., Future[object]]
) -> list[Step]:
    """Return the steps of a clean run whose worker threads take their jobs through a submission."""
    with patch.object(ThreadPoolExecutor, "submit", submit):
        return (await bench.async_record()).steps


@pytest.mark.parametrize("fixture_name", AES_CHILD_REFRESH_FIXTURES)
async def test_steps_whatever_the_speed_of_a_worker_thread(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    logs: Logs,
    aioclient_mock: AiohttpClientMocker,
    connections: Connections,
    timers: Timers,
    fixture_name: str,
) -> None:
    """Test that a run sends its steps in one order however fast a worker thread runs.

    The hub logs in again during the act with the key a worker thread hands
    over, while the state poll of the hub and the reads relayed to the
    devices it pairs are due. A run whose thread ran the job by the time the
    event loop awaits it sends the steps of a run whose thread runs it after
    a pause, so that a fault aimed at a step of the clean run hits that step
    in the replay whatever the load of the machine.
    """
    bench = Bench(
        hass=hass,
        freezer=freezer,
        logs=logs,
        aioclient_mock=aioclient_mock,
        connections=connections,
        fixture_name=fixture_name,
        scenario=Scenario.CHILD_REFRESH,
        written=None,
        timers=timers,
    )
    await bench.async_record()
    quick, slow = [
        await _steps_with(bench, submit) for submit in (quick_thread, slow_thread)
    ]

    assert any(step.form in LOGIN_FORMS for step in quick)
    assert quick == slow
    assert not bench.failures


def _is_or_pairs_a_doorbell(name: str) -> bool:
    """Tell whether a fixture is a doorbell or lists one, by the family each reports."""
    device = FakeDevice.load(name)
    return any(
        isinstance(device_type := item.get("device_type"), str)
        and device_kind(device_type, TapoKasaDialect.CAMERA)
        is TapoKasaDeviceKind.DOORBELL
        for item in (device.identity, *listed_entries(device.responses, device.dialect))
    )


def test_every_fixture_meets_the_faults() -> None:
    """Test that the faults reach every fixture the integration sets up.

    A fixture is left out only under a reason. Every other one meets the
    faults of a refresh and of a write, and those of the setup unless its
    answers change between calls; every hub that lists a device of a
    trigger category meets those of a trigger cycle, every fixture that is
    or lists a doorbell those of a ring, and every hub that lists a device
    of its sub-GHz radio those of the refresh of such devices.
    """
    planned = {(name, scenario) for name, scenario, _ in (c.values for c in CASES)}
    fixtures = set(fixtures_to_set_up()).difference(UNPLANNED)
    assert all(UNPLANNED.values())
    assert {name for name, _ in planned}.isdisjoint(UNPLANNED)
    assert {
        (name, scenario)
        for name in fixtures
        for scenario in (Scenario.SETUP, Scenario.REFRESH, Scenario.WRITE)
        if scenario is not Scenario.SETUP or name not in REREAD_FIXTURES
    } <= planned
    assert {
        (name, Scenario.TRIGGER)
        for name in fixtures.intersection(fixtures_with_child("subg.trigger"))
    } <= planned
    assert {
        (name, Scenario.RING) for name in fixtures if _is_or_pairs_a_doorbell(name)
    } <= planned
    assert {
        (name, Scenario.CHILD_REFRESH)
        for name in fixtures.intersection(fixtures_with_child(SUB_GHZ))
    } <= planned


@pytest.mark.exhaustive
@pytest.mark.timeout(EXHAUSTIVE_TIMEOUT)
@pytest.mark.parametrize(("fixture_name", "scenario", "written"), CASES)
async def test_every_fault_at_every_step(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    logs: Logs,
    aioclient_mock: AiohttpClientMocker,
    connections: Connections,
    timers: Timers,
    fixture_name: str,
    scenario: Scenario,
    written: str | None,
) -> None:
    """Test that the integration recovers from every fault at every step."""
    await _async_run_plan(
        hass,
        freezer,
        logs,
        aioclient_mock,
        connections,
        timers,
        (fixture_name, scenario, written),
        exhaustive_selection,
    )


def _logins_at(*indexes: int) -> list[Step]:
    """Return steps that each log in to a camera, at the indexes of a run."""
    return [Step(index, StepKind.LOGIN, "/", form=Form.LOGIN) for index in indexes]


def _pages(count: int) -> list[Step]:
    """Return consecutive steps that each read a page of the children of a hub.

    The pages follow the handshake of a login, step 0.
    """
    return [
        Step(
            index,
            StepKind.CHILD_LIST,
            "/app/request",
            (CHILD_LIST_METHOD,),
            (CHILD_LIST_METHOD,),
            form=Form.KLAP,
        )
        for index in range(1, count + 1)
    ]


@pytest.mark.parametrize(
    ("name", "pages", "problems"),
    [
        ("sum-endless", PAGE_LIMIT, []),
        (
            "sum-endless",
            PAGE_LIMIT + 1,
            [f"{PAGE_LIMIT + 1} pages of {CHILD_LIST_METHOD} read in a row"],
        ),
        (
            "sum-larger",
            DEFAULT_RETRIES + 2,
            [
                f"{CHILD_LIST_METHOD} sent {DEFAULT_RETRIES + 2} times, "
                "1 in the clean run"
            ],
        ),
    ],
)
def test_traffic_of_pages(name: str, pages: int, problems: list[str]) -> None:
    """Test that the pages of a list are bounded by the retries or by the limit of pages.

    Only a list that never ends is read past the retries of its query, in
    a row up to the limit of pages of the client.
    """
    handshake = Step(0, StepKind.LOGIN, "/app/handshake1", form=Form.KLAP_HANDSHAKE)
    steps = [handshake, *_pages(pages)]

    assert (
        list(
            _traffic_problems(
                steps[1], fault_named(name), steps, [handshake, *_pages(1)], steps[1]
            )
        )
        == problems
    )


@pytest.mark.parametrize("name", ["code-1501", "foreign-proof", "locked", "attempts"])
@pytest.mark.parametrize(
    ("indexes", "fired", "problems"),
    [
        ((0,), 0, []),
        ((0, 1), 0, ["login exchange step1(login:/) after {}"]),
        ((0, 1), None, []),
    ],
)
def test_traffic_after_refused_login(
    name: str, indexes: tuple[int, ...], fired: int | None, problems: list[str]
) -> None:
    """Test that no login exchange may follow a refused login.

    A second login stays within the one more login any other fault may
    cost, so that only the refusal tells it apart.
    """
    steps = _logins_at(*indexes)

    assert list(
        _traffic_problems(
            steps[0],
            fault_named(name),
            steps,
            _logins_at(0),
            None if fired is None else steps[fired],
        )
    ) == [problem.format(name) for problem in problems]


@pytest.mark.parametrize(
    ("name", "relogged", "repeated", "problems"),
    [
        ("code-1501", True, False, ["login exchange step2(login:/) after {}"]),
        ("locked", True, False, ["login exchange step2(login:/) after {}"]),
        ("code-1501", False, True, []),
        ("code9999", True, True, []),
        (
            "code-40411",
            True,
            True,
            [
                f"step3(child_list:{CHILD_LIST_METHOD}) sent again after a login "
                "that followed {}"
            ],
        ),
        ("code-40411", True, False, []),
    ],
)
def test_traffic_after_refused_request(
    name: str, relogged: bool, repeated: bool, problems: list[str]
) -> None:
    """Test that no login follows a request refused for its credentials.

    A lost session is settled by a new login and one more attempt, while
    refused credentials or suspended logins are not: a login would count
    towards a lockout of the device, whichever query sends it. A code of a
    user name, which only a login reads as refused credentials, leaves the
    logins to the other queries, but its request is not sent again right
    after one.
    """
    page, *_ = _pages(1)
    other = Step(
        3,
        StepKind.REFRESH,
        "/app/request",
        ("get_device_info",),
        ("get_device_info",),
        form=Form.KLAP,
    )
    steps = [
        *_logins_at(0),
        page,
        *(_logins_at(2) if relogged else ()),
        page._replace(index=3) if repeated else other,
    ]

    assert list(_traffic_problems(page, fault_named(name), steps, steps[:2], page)) == [
        problem.format(name) for problem in problems
    ]


# Device a hub pairs, and an entity of that device and of its hub, in the
# tests of the checks of a fault relayed to the device.
PAIRED: Final = "5A1E7C3B9D0F2468ACE13579BDF02468ACE13579"
PAIRED_SENSOR: Final = "sensor.cellar_sensor_battery"
HUB_SENSOR: Final = "sensor.hallway_hub_signal_strength"

# What the entities show in the clean run of those tests, right after its
# act: the hub its signal, the device its battery.
ACTED: Final = dict[str, Shown]({HUB_SENSOR: ("-60", {}), PAIRED_SENSOR: ("80", {})})

# Request of the SMART dialect that relays to a device its hub pairs.
SMART_RELAY: Final = RELAYS[TapoKasaDialect.SMART][0]


def _relaying(kind: StepKind) -> Step:
    """Return a step that relays the offer of a firmware to the device a hub pairs."""
    return Step(
        3,
        kind,
        "/app/request",
        (SMART_RELAY, catalog.SMART_LATEST_FW.method),
        (SMART_RELAY,),
        children=(PAIRED,),
        form=Form.KLAP,
    )


def _outcome(
    *,
    polled: bool | None = None,
    reloaded: bool = False,
    flows: tuple[str, ...] = (),
    logins: int = 0,
    suspended: int = 0,
) -> Outcome:
    """Return where a run of the tests of the checks of a replay settled."""
    return Outcome(
        state=ConfigEntryState.LOADED,
        devices=frozenset(),
        entities=frozenset(),
        unavailable=frozenset(),
        shown={},
        target=None,
        events=Counter(),
        failing=frozenset(),
        flows=flows,
        polled=polled,
        reloaded=reloaded,
        logins=logins,
        suspended=suspended,
    )


@pytest.mark.parametrize(
    ("name", "kind", "listed", "shown", "problems"),
    [
        (
            "relay-code-1301",
            StepKind.TRIGGER_LOG,
            True,
            {PAIRED_SENSOR: (STATE_UNAVAILABLE, {})},
            [f"{PAIRED_SENSOR} unavailable after a fault relayed to its device"],
        ),
        (
            "child-code1",
            StepKind.WRITE,
            True,
            {PAIRED_SENSOR: (STATE_UNAVAILABLE, {})},
            [f"{PAIRED_SENSOR} unavailable after a fault relayed to its device"],
        ),
        (
            "relay-code-50021",
            StepKind.TRIGGER_LOG,
            False,
            {PAIRED_SENSOR: (STATE_UNAVAILABLE, {})},
            [],
        ),
        (
            "relay-code40108",
            StepKind.RELAY,
            False,
            {PAIRED_SENSOR: (STATE_UNAVAILABLE, {})},
            [f"{PAIRED_SENSOR} unavailable after a relay out of time"],
        ),
        (
            "timeout",
            StepKind.RELAY,
            True,
            {PAIRED_SENSOR: (STATE_UNAVAILABLE, {})},
            [f"{PAIRED_SENSOR} unavailable after a fault relayed to its device"],
        ),
        (
            "timeout",
            StepKind.RELAY,
            False,
            {PAIRED_SENSOR: (STATE_UNAVAILABLE, {})},
            [],
        ),
        ("timeout", StepKind.TRIGGER_LOG, True, {HUB_SENSOR: ("-61", {})}, []),
        (
            "code-1501",
            StepKind.RELAY,
            True,
            {PAIRED_SENSOR: (STATE_UNAVAILABLE, {})},
            [],
        ),
        ("code9999", StepKind.RELAY, True, {PAIRED_SENSOR: ("75", {})}, []),
        (
            "code-1001",
            StepKind.RELAY,
            True,
            {PAIRED_SENSOR: (STATE_UNKNOWN, {})},
            [
                f"{PAIRED_SENSOR} shows {(STATE_UNKNOWN, {})} instead of "
                f"{ACTED[PAIRED_SENSOR]} or its previous value after a fault "
                "relayed to its device"
            ],
        ),
        (
            "relay-code-1008",
            StepKind.RELAY,
            False,
            {HUB_SENSOR: (STATE_UNAVAILABLE, {})},
            [
                f"{HUB_SENSOR} shows {(STATE_UNAVAILABLE, {})} instead of "
                f"{ACTED[HUB_SENSOR]} after a fault relayed to {ENTRY_ID}_{PAIRED}"
            ],
        ),
    ],
)
def test_relay_problems(
    name: str,
    kind: StepKind,
    listed: bool,
    shown: dict[str, Shown],
    problems: list[str],
) -> None:
    """Test what a fault relayed to one device a hub pairs may change at once.

    The device keeps the values it showed before the act, here a battery
    of 75 %, or shows those of the clean run, and the hub shows what it
    shows in the clean run. A device the hub lists with its state stays
    available after any fault of the relay or of the device, wherever it
    struck, and after any other fault of a read relayed to it but refused
    credentials; a camera of a camera hub stays available only after a
    relay out of time. A fault that is neither of the relay nor of the
    device counts at a read relayed to a device the hub lists alone.
    """
    step = _relaying(kind)
    clean = Run(
        steps=[step],
        writes=Counter(),
        ran=0,
        acted=ACTED,
        owners={
            HUB_SENSOR: f"{ENTRY_ID}_{ENTRY_ID}",
            PAIRED_SENSOR: f"{ENTRY_ID}_{PAIRED}",
        },
        outcome=_outcome(),
    )

    assert (
        list(
            _relay_problems(
                fault_named(name),
                step,
                step,
                (
                    {HUB_SENSOR: ACTED[HUB_SENSOR], PAIRED_SENSOR: ("75", {})},
                    ACTED | shown,
                ),
                clean,
                frozenset({PAIRED}) if listed else frozenset(),
            )
        )
        == problems
    )


def test_relay_problems_need_a_fault_at_the_step() -> None:
    """Test that a fault that never struck, or struck no relay, leaves the relay unchecked."""
    step = _relaying(StepKind.RELAY)
    clean = Run(
        steps=[step],
        writes=Counter(),
        ran=0,
        acted=ACTED,
        owners={PAIRED_SENSOR: f"{ENTRY_ID}_{PAIRED}"},
        outcome=_outcome(),
    )
    gone = (ACTED, {PAIRED_SENSOR: (STATE_UNAVAILABLE, {})})

    assert not list(
        _relay_problems(
            fault_named("timeout"), step, None, gone, clean, frozenset({PAIRED})
        )
    )
    assert not list(
        _relay_problems(
            fault_named("timeout"),
            step._replace(children=()),
            step,
            gone,
            clean,
            frozenset({PAIRED}),
        )
    )


# Form of an exchange on the session of the hub, in the tests of the checks
# of what a fault of a relay changed beyond it.
ON_SESSION: Final = Form.KLAP


@pytest.mark.parametrize(
    ("name", "following", "held", "outcome", "problems"),
    [
        (
            "timeout",
            (Form.KLAP_HANDSHAKE, ON_SESSION),
            frozenset(),
            _outcome(polled=True),
            [
                "session of the hub dropped right after a fault relayed to a "
                "device it pairs",
                "reads ['smart_latest_fw'] not held back after a fault relayed "
                "to their device",
            ],
        ),
        (
            "timeout",
            (Form.KLAP_HANDSHAKE, Form.KLAP_HANDSHAKE),
            frozenset({catalog.SMART_LATEST_FW.key}),
            _outcome(polled=True),
            [],
        ),
        (
            "relay-code-1301",
            (ON_SESSION, ON_SESSION),
            frozenset({catalog.SMART_LATEST_FW.key}),
            _outcome(polled=True),
            [],
        ),
        (
            "child-code9999",
            (Form.LOGIN, ON_SESSION),
            frozenset(),
            _outcome(),
            [
                "session of the hub dropped right after a fault relayed to a "
                "device it pairs"
            ],
        ),
        ("code9999", (Form.LOGIN, ON_SESSION), frozenset(), _outcome(polled=True), []),
        (
            "child-code-1002",
            (ON_SESSION, ON_SESSION),
            frozenset(),
            _outcome(polled=False),
            [
                "next state poll of the hub late after a fault relayed to a "
                "device it pairs"
            ],
        ),
        (
            "refused",
            (ON_SESSION, ON_SESSION),
            frozenset(),
            _outcome(reloaded=True),
            ["entry reloaded after a fault relayed to a device its hub pairs"],
        ),
        (
            "locked",
            (Form.LOGIN, ON_SESSION),
            frozenset(),
            _outcome(polled=False, reloaded=True),
            [],
        ),
    ],
)
def test_kept_problems(
    name: str,
    following: tuple[Form, Form],
    held: frozenset[str],
    outcome: Outcome,
    problems: list[str],
) -> None:
    """Test what a fault of a read relayed to one device a hub pairs may change beyond it.

    following holds the form of the exchange right after the relay in the
    faulty run and in the clean one, the faulty run then logging in. The
    exchange that follows a relay out of time or a code of the hub or of
    the device goes out on the session of the hub, as in the clean run: the
    login that comes after it renews a session the hub turned down. A relay
    out of time or refused holds back each read it carried, the entry is
    not reloaded, and the next state poll of the hub comes at its interval.
    Suspended logins stop the reads of the whole entry and are left to the
    other checks.
    """
    step = _relaying(StepKind.RELAY)
    faulty, clean = (
        [step, Step(4, StepKind.LOGIN, "/", form=form)] for form in following
    )

    assert (
        list(
            _kept_problems(
                fault_named(name),
                step,
                step,
                frozenset({PAIRED}),
                ([*faulty, *_logins_at(5)], clean),
                held,
                outcome,
            )
        )
        == problems
    )


@pytest.mark.parametrize(
    ("name", "form", "refuses"),
    [
        ("code-1501", None, True),
        ("foreign-proof", Form.KLAP_HANDSHAKE, True),
        ("code-40401", Form.LOGIN, True),
        ("code-40413", Form.LOGIN, True),
        ("code-40401", Form.AES_LOGIN, False),
        ("code-40401", None, False),
        ("code9999", Form.LOGIN, False),
        ("locked", Form.LOGIN, False),
    ],
)
def test_faults_that_refuse_the_credentials(
    name: str, form: Form | None, refuses: bool
) -> None:
    """Test which faults may end a run on a reauthentication flow.

    Refused credentials may wherever they come, and the codes of a lost
    session that a login posted to the root of a device reads as refused
    credentials only there. A form of None stands for a fault that fired at
    no step.
    """
    fired = None if form is None else Step(0, StepKind.LOGIN, "/", form=form)

    assert _refuses(fault_named(name), fired) is refuses


@pytest.mark.parametrize(
    ("name", "outcome", "problems"),
    [
        ("code-1501", _outcome(flows=(SOURCE_REAUTH,)), []),
        ("code-40401", _outcome(flows=(SOURCE_REAUTH,)), []),
        (
            "code-1501",
            _outcome(flows=(SOURCE_REAUTH,), logins=2),
            ["2 login exchanges with the credentials refused"],
        ),
        (
            "code-1501",
            _outcome(flows=(SOURCE_REAUTH, SOURCE_REAUTH)),
            [f"flows {(SOURCE_REAUTH, SOURCE_REAUTH)} instead of one reauthentication"],
        ),
        (
            "code9999",
            _outcome(flows=(SOURCE_REAUTH,)),
            [f"flows in progress: {(SOURCE_REAUTH,)}"],
        ),
        ("attempts", _outcome(logins=1), []),
        (
            "attempts",
            _outcome(logins=1, suspended=1),
            ["1 login exchanges while the logins were suspended"],
        ),
    ],
)
def test_settled_after_a_fault_at_a_login(
    name: str, outcome: Outcome, problems: list[str]
) -> None:
    """Test where a run may settle after a fault at a login exchange.

    A run whose credentials were refused ends on one reauthentication flow,
    nothing logging in while it settles whatever its pollers do; a code of
    a lost session that the login reads as refused credentials may end
    there as well, any other code may not. Logins come back once a
    suspension is over, never before.
    """
    step = Step(0, StepKind.LOGIN, "/", form=Form.LOGIN)
    clean = _outcome()

    assert (
        list(_problems(step, fault_named(name), step, outcome, clean, clean, []))
        == problems
    )


@pytest.mark.parametrize(
    ("name", "seconds"), [("locked", LOCKOUT_SECONDS), ("attempts", LOCKOUT_DELAY)]
)
def test_suspension_of_a_fault(name: str, seconds: int) -> None:
    """Test that suspended logins last the time the answer tells, or the time assumed."""
    assert _suspension(fault_named(name)) == timedelta(seconds=seconds)


# Method of the list of the cameras a hub lists apart, and the steps of a
# setup in the tests of the faults that refuse that list for good: the read
# of the identity, the first read of the list, that read sent with another
# read before it, and the read of the list at the first refresh.
GENERAL_METHOD: Final = catalog.GENERAL_CAMERAS.method
IDENTITY_READ: Final = Step(
    3, StepKind.IDENTITY, "/", ("getDeviceInfo",), ("getDeviceInfo",), batch=True
)
GENERAL_READ: Final = Step(
    4, StepKind.REFRESH, "/", (GENERAL_METHOD,), (GENERAL_METHOD,), batch=True
)
SHARED_READ: Final = GENERAL_READ._replace(
    methods=("getSdCardStatus", GENERAL_METHOD),
    top=("getSdCardStatus", GENERAL_METHOD),
)
LATER_READ: Final = GENERAL_READ._replace(index=7)


@pytest.mark.parametrize(
    ("scenario", "steps", "step", "name", "refused"),
    [
        (
            Scenario.SETUP,
            (IDENTITY_READ, GENERAL_READ),
            GENERAL_READ,
            "code-40106",
            True,
        ),
        (Scenario.SETUP, (GENERAL_READ,), GENERAL_READ, "code-1002", True),
        (Scenario.SETUP, (GENERAL_READ,), GENERAL_READ, "code-1008", True),
        (Scenario.SETUP, (GENERAL_READ,), GENERAL_READ, "code-40210", False),
        (Scenario.SETUP, (GENERAL_READ,), GENERAL_READ, "first-code-1002", True),
        (Scenario.SETUP, (GENERAL_READ,), GENERAL_READ, "first-code-40210", True),
        (Scenario.SETUP, (GENERAL_READ,), GENERAL_READ, "first-code-1001", False),
        (Scenario.SETUP, (GENERAL_READ,), GENERAL_READ, "code-99999", False),
        (Scenario.SETUP, (GENERAL_READ,), GENERAL_READ, "timeout", False),
        (Scenario.SETUP, (IDENTITY_READ,), IDENTITY_READ, "code-40106", False),
        (Scenario.SETUP, (GENERAL_READ, LATER_READ), LATER_READ, "code-40106", False),
        (Scenario.REFRESH, (GENERAL_READ,), GENERAL_READ, "code-40106", False),
        (Scenario.SETUP, (SHARED_READ,), SHARED_READ, "code-40106", True),
        (Scenario.SETUP, (SHARED_READ,), SHARED_READ, "first-code-1002", False),
    ],
)
def test_faults_that_refuse_the_cameras_listed_apart(
    scenario: Scenario,
    steps: tuple[Step, ...],
    step: Step,
    name: str,
    refused: bool,
) -> None:
    """Test which faults refuse the list of the cameras a hub lists apart for good.

    Only a refusal as a request the hub does not know, at the first read of
    the list at a setup, before the hub answered it on the connection, does:
    one that a new session and another attempt clear at the top of the
    answer does not, nor any other code, a fault on the wire or a refusal
    of another method of the batch.
    """
    assert _refuses_apart(scenario, step, fault_named(name), steps) is refused


def test_outcome_without_the_cameras_listed_apart() -> None:
    """Test that a run without the cameras listed apart lacks their devices and entities."""
    hub, camera = f"{ENTRY_ID}_{ENTRY_ID}", f"{ENTRY_ID}_{PAIRED}"
    clean = Run(
        steps=[GENERAL_READ],
        writes=Counter(),
        ran=0,
        acted=ACTED,
        owners={HUB_SENSOR: hub, PAIRED_SENSOR: camera},
        outcome=replace(
            _outcome(),
            devices=frozenset({hub, camera}),
            entities=frozenset(ACTED),
            unavailable=frozenset({PAIRED_SENSOR}),
            shown=ACTED,
        ),
        apart=frozenset({camera}),
    )

    assert _without_apart(clean.outcome, clean) == replace(
        clean.outcome,
        devices=frozenset({hub}),
        entities=frozenset({HUB_SENSOR}),
        unavailable=frozenset(),
        shown={HUB_SENSOR: ACTED[HUB_SENSOR]},
    )
