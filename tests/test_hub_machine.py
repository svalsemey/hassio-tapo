"""Random histories of the config entry of a hub, played through Home Assistant.

The device layer has a machine of its own, which checks the children of the
client against a model. This one sets up the config entry of a hub in Home
Assistant and plays the histories of the hub and of its user through it. The
hub lists devices out of reach and back, stops listing them and lists them
again, pairs new devices, serves truncated lists, loses sessions and
connections, starts its log identifiers over and has its devices pressed,
at times until the presses are handed out. A camera hub that lists cameras
apart from its child list also lists new ones there, stops listing some and
lists them again, answers that list cut short, without the list itself or
not at all, and moves cameras from one of its lists to the other between
two refreshes. The user unpairs devices through their button, removes them
from the registry, disables and enables their event entities, which reloads
the entry once the delay of the registry has passed, reloads the entry,
restarts Home Assistant, during which the hub may stop listing cameras it
lists apart, installs a firmware offered to a device, which the device
downloads and installs, fails to download, or refuses, and adds an entry of
its own for a camera the hub lists, which holds the camera by the MAC
address the hub lists it with or by the identifier of the camera alone, then
disables it, enables it again or removes it. Time passes by the interval of
the hub.

After every step the entry is loaded, unless a setup it went through failed on
a lost request and waits for its next attempt; each device of a loaded entry
with a coordinator is a child of the client and is registered under the hub;
the registry holds no device of a child beyond those but the ones it held when
the entry was last set up, which can only go; a camera another entry holds has
neither a coordinator nor a registry device under the hub, whether the hub
lists it on this connection or not, and the client keeps it among the children
of the hub while the hub lists it; no two requests were ever on the wire at
once; no entity of the entry is available while the hub does not answer, and
while it answers, a child is reachable only when the hub listed it last within
reach, and is when the latest complete list it comes from holds it as well, its
event entities being available exactly while it is reachable and its own latest
refresh succeeded, but for a camera listed apart, which the hub relays nothing
to, so that the entry provides it no event entity and those an earlier setup
left are shown restored; the reader of the trigger log of a device is not armed
after the step in which a complete list first misses the device; and every
entry of a trigger log handed to an event entity is a press made on its device
after its reader last armed, in an earlier step, handed once and in the order
the presses were made, the entity showing the event of that press. While the
hub answers with no exchange to lose and lists a device within reach, truncated
lists or not, the event entity of the device arms within a bound of time, and
every press then made on the device is handed to it within that bound, unless a
step that may lose its entry lawfully comes first: a lost connection, a reload,
enabled entities, a hub that starts its identifiers over or settles, or the
device leaving reach, the list or the hub, or its event entities disabled. A
press made on a device whose event entity armed before the hub last started its
identifiers over and was handed nothing since, or that makes the log hold more
new entries than the poller hands out at once, is not waited for. An
installation the user asks for sends the request to install once at most, ends
with the device shown running the firmware offered when it raises no error,
raises only translated errors, and leaves no installation shown under way. A
step that lets the hub settle, without misbehaviour and for longer than any
device waits between its refreshes, finds the children of the client equal to
the devices the hub lists, in either list, that the client drives, and the
coordinators and the registry equal to those no other entry holds, each
reachable as the hub lists it and its event entities available the same way,
but for those of a camera listed apart; a hub that never reads its child list
in full keeps beside them the registry devices an earlier setup left, but for
those the record of the cameras listed apart named when the entry was set up
and those another entry holds, which go. The record then names the cameras
listed apart that the entry keeps, and nothing else.

The histories run on a SMART hub and on camera hubs, whose relays and pages
differ: one that pairs sub-GHz devices and cameras, one that lists cameras
apart and answers its child list without the list itself, and one that does
both. Each history acts on a few of the devices the hub lists at the start and
on those it pairs or lists, so that its steps meet on the same devices. It sets
up a config entry of its own in the Home Assistant instance of the test, whose
event loop the machine drives between the steps, and removes it at its end,
with the entries that hold its cameras. Histories written by hand play the
steps of the machine that few random histories take in a row, such as holding a
camera the hub does not list on the connection of the entry, and check its
invariants after each of them.

A request on the wire yields to the event loop before the wire fake of the
hub answers it, so that the machine sees two requests on the wire at once
whatever the wire fake: a test of its own sends two requests straight to
the transport of the hub, as queries the gate of the connection let through
together would be, and finds the invariant of one request at a time broken.
"""

import asyncio
from collections.abc import Callable, Coroutine, Sequence
from contextlib import suppress
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial
from itertools import count
from math import ceil
import re
from typing import Any, Final, NamedTuple, override
from unittest.mock import patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import async_remove_config_entry_device, update
from custom_components.tapo_kasa.client import (
    CAMERA_CATEGORIES,
    JsonObject,
    TapoKasaDevice,
    TapoKasaDeviceKind,
    TapoKasaEncryption,
    TapoKasaTriggerLog,
    as_object,
    async_connect,
    catalog,
)
from custom_components.tapo_kasa.const import (
    BATTERY_UPDATE_INTERVAL,
    CHILD_REMOVAL_LISTS,
    CONF_KIND,
    DOMAIN,
    EVENT_FAILURE_DELAY,
    EVENT_MAX_DELAY,
    EVENT_MAX_ENTRIES,
    EVENT_PAGE_SIZE,
    EVENT_STALE_SECONDS,
    HUB_UPDATE_INTERVAL,
    UPDATE_INTERVAL,
)
from custom_components.tapo_kasa.coordinator import TapoKasaCoordinator
from custom_components.tapo_kasa.event import (
    TapoKasaTriggerEvent,
    TapoKasaTriggerEventType,
)
from freezegun.api import FrozenDateTimeFactory
from hypothesis import settings, strategies as st
from hypothesis.stateful import (
    Bundle,
    RuleBasedStateMachine,
    consumes,
    initialize,
    invariant,
    multiple,
    rule,
    run_state_machine_as_test,
)
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.event import ATTR_EVENT_TYPE, DOMAIN as EVENT_DOMAIN
from homeassistant.components.homeassistant import (
    DOMAIN as HOMEASSISTANT_DOMAIN,
    SERVICE_UPDATE_ENTITY,
)
from homeassistant.components.update import (
    ATTR_IN_PROGRESS,
    ATTR_INSTALLED_VERSION,
    DOMAIN as UPDATE_DOMAIN,
    SERVICE_INSTALL,
)
from homeassistant.config_entries import (
    RELOAD_AFTER_UPDATE_DELAY,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_RESTORED,
    CONF_DEVICE_ID,
    CONF_HOST,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from .conftest import (
    ENTRY_ID,
    UNKNOWN_CODE,
    UNLISTED_ID,
    advance,
    config_entry_of,
    encryption_of,
    entry_data,
    setup_integration,
    wire_of,
)
from .fake_device import (
    CHILD_LIST,
    COMPONENT_LIST,
    COMPONENT_LIST_KEY,
    FakeDevice,
    FakeResult,
    general_entries,
    listed_entries,
    smart_download,
    smart_offer,
)
from .wire_aes import REQUEST, AesWire
from .wire_passthrough import PassthroughWire

# Hubs the histories run on: a SMART hub and a camera hub, each pairing
# buttons and sensors whose trigger logs the hub keeps, a camera hub that
# lists its cameras apart from its child list, which it answers without the
# list itself, and the same hub pairing the devices of the camera hub as
# well, cameras and sub-GHz devices, in a child list it answers in full. A
# name joins the fixture of the hub and those whose paired devices it takes,
# with their child list and their components, by plus signs.
HUBS: Final = (
    "hub_h100",
    "hub_h200_sensors",
    "hub_h500_cameras",
    "hub_h500_cameras+hub_h200_sensors",
)

# Unix seconds the hubs of the fixtures report as their time. The histories
# start then, so that the entries the hubs stamp are fresh by their clock.
HUB_TIME: Final = 1766239255

# Platforms of the entry: the event entities read the trigger logs, the
# buttons unpair the devices and the update entities install firmware.
PLATFORMS: Final = [Platform.BUTTON, Platform.EVENT, Platform.UPDATE]

# Methods of a device of the SMART vocabulary that answer the firmware it is
# offered and the state of its download, and that start the installation.
LATEST_FW: Final = catalog.SMART_LATEST_FW.method
DOWNLOAD_STATE: Final = catalog.SMART_FW_DOWNLOAD.method
INSTALL: Final = catalog.SMART_INSTALL.method

# States a device reports for the download of a firmware: downloading,
# installing, idle, and the failure of the download.
DOWNLOADING: Final = 1
INSTALLING: Final = 3
IDLE: Final = 0
DOWNLOAD_FAILED: Final = -1001

# Error code of a device that refuses the installation for a reason it keeps.
INSTALL_REFUSED: Final = -1

# Seconds the clock of the update platform moves at each of its readings
# during an installation, which polls at once: the grace period and the time
# limit of the installation pass after a known number of polls.
INSTALL_CLOCK_STEP: Final = 30

# Method a hub answers with the trigger log of a device, and component a
# device lists when its hub keeps one. The machine replaces the fixed answers
# some fixtures hold for that method by a log it writes to, for every device
# with the component, so that the hub serves the entries of the presses.
TRIGGER_LOGS: Final = "get_trigger_logs"
TRIGGER_LOG: Final = "trigger_log"

# Start of the categories of the devices a hub pairs over its sub-GHz radio,
# among which the machine takes the model of the devices it pairs, and a
# category of devices the client leaves to the hub.
PAIRED_PREFIX: Final = "subg."
UNDRIVEN_CATEGORY: Final = "ir.remote"

# Members of the entry of a camera that tell its identity, which a camera
# keeps when the hub moves it from one of its lists to the other.
IDENTITY: Final = ("device_id", "mac", "alias", "device_type", "device_model")

# Address at which the entries of their own that hold cameras of the hub
# reach their camera, where nothing answers: such an entry waits for its
# setup for good, and holds its camera all the same. Their identifiers start
# with the prefix, followed by the number of the entry.
HOLDER_HOST: Final = "192.0.2.44"
HOLDER_PREFIX: Final = "01KTAPOKASAHOLDER"

# Start of the MAC address of an entry of its own that holds its camera by
# the identifier of the camera alone, followed by the number of the entry:
# the hub lists no device with such an address, as when it lists the camera
# with its own.
HOLDER_MAC: Final = "02:00:00:fd"

# Key in the storage of Home Assistant of the record the entry keeps of the
# cameras its hub lists apart, which names them by their registry identifier.
RECORD: Final = f"{DOMAIN}.{ENTRY_ID}"

# Seconds after which the registry reloads an entry one of whose entities was
# enabled, with a second of margin.
ENABLE_DELAY: Final = timedelta(seconds=RELOAD_AFTER_UPDATE_DELAY + 1)

# Refreshes of the hub a step that lets the hub settle waits for, after it
# waited longer than any device waits between its refreshes: one more than
# the complete lists after which the client lets a device it no longer finds
# go, and the entry the registry devices it no longer stands for. Each comes
# after the interval of a hub that pairs no sub-GHz device, the longest one.
SETTLE_INTERVALS: Final = CHILD_REMOVAL_LISTS + 1

# Most devices listed at the start that the steps of a history act on, so
# that they meet on the same devices: a device is pressed, unpaired, left
# out of the list and listed again in one history.
MOST_ACTED_ON: Final = 3

# Most intervals of the hub a step lets pass, enough for the client to let a
# device the hub stopped listing go, and most presses a step makes on a
# device, more than a page of trigger log holds, so that the poller reads
# further back.
MOST_INTERVALS: Final = CHILD_REMOVAL_LISTS + 1
MOST_PRESSES: Final = EVENT_PAGE_SIZE + 2

# Longest time an event entity of a device the hub lists within reach waits
# to arm, and a press made on it once armed waits to be handed out, while the
# hub answers: the longest pause of the poller after failed cycles, then the
# longest pause of the log of a device, refused or kept empty, then the
# longest pause between two cycles, and an interval of the hub, the step by
# which time passes. It stays below the age beyond which an entry is no
# longer fired, so that no such press is dropped as stale.
DELIVERY_WINDOW: Final = (
    timedelta(seconds=2 * EVENT_FAILURE_DELAY + EVENT_MAX_DELAY) + HUB_UPDATE_INTERVAL
)

# Intervals of the hub after which such a press is handed out at the latest.
DELIVERY_INTERVALS: Final = ceil(DELIVERY_WINDOW / HUB_UPDATE_INTERVAL)

# Steps of a history: enough for a device to be paired, pressed, unpaired
# and listed again around a reload and a settled hub.
STEPS: Final = 40

# Seconds a run may last, beyond the time limit of a single test: the
# nightly profile plays thousands of histories, each setting up an entry,
# which takes the better part of an hour on a shared runner for the hubs
# listing the most children.
MACHINE_TIMEOUT: Final = 5400


class Install(StrEnum):
    """How a device goes through the installation of a firmware it is offered."""

    DONE = "done"
    FAILED = "failed"
    REFUSED = "refused"


class Apart(StrEnum):
    """How a hub answers the read of the cameras it lists apart from its child list.

    In full, cut short by an element that names no device, without the
    section that holds the list, or failed for a reason of its own.
    """

    COMPLETE = "complete"
    CUT = "cut"
    MISSING = "missing"
    FAILED = "failed"


class Hold(NamedTuple):
    """What an entry of its own holds its camera by.

    The MAC address identifier is the unique id of the entry, and the
    identifier of the camera, when the entry holds it by that identifier,
    the one its data hold; None stands for an entry whose data hold an
    identifier the hub lists for no device.
    """

    mac: str
    device_id: str | None


class Holding(StrEnum):
    """What the user does with an entry of its own that holds a camera of the hub."""

    DISABLE = "disable"
    ENABLE = "enable"
    REMOVE = "remove"


class Template(NamedTuple):
    """Entry a hub lists a device with, and the components it lists for the device.

    The machine copies them for the devices it makes the hub pair or move to
    its child list.
    """

    entry: JsonObject
    components: JsonObject


class Press(NamedTuple):
    """Entry a press writes in the trigger log of a device, and the event it fires."""

    event: str
    params: JsonObject
    event_type: TapoKasaTriggerEventType


# Press of the devices, by the start of their category: a button is pressed,
# a sensor detects, opens, leaks or gets too hot, and a battery light switch
# is turned on. The devices of other categories are not pressed.
PRESSES: Final = (
    (
        "subg.trigger.button",
        Press("singleClick", {}, TapoKasaTriggerEventType.SINGLE_PRESS),
    ),
    (
        "subg.trigger.motion-sensor",
        Press("motion", {}, TapoKasaTriggerEventType.MOTION),
    ),
    (
        "subg.trigger.contact-sensor",
        Press("open", {}, TapoKasaTriggerEventType.OPENED),
    ),
    (
        "subg.trigger.water-leak-sensor",
        Press("waterLeak", {}, TapoKasaTriggerEventType.LEAK_DETECTED),
    ),
    (
        "subg.trigger.temp-hmdt-sensor",
        Press("tooHot", {}, TapoKasaTriggerEventType.TOO_HOT),
    ),
    (
        "subg.plugswitch",
        Press("singleClick", {"on_off": True}, TapoKasaTriggerEventType.TURNED_ON),
    ),
)


class Pending(NamedTuple):
    """Press that must be handed out to the event entity of its device in time."""

    device_id: str
    pressed_at: datetime


class Delivery(NamedTuple):
    """Log entries the poller handed to an entity, and the event it then showed.

    The entries are given by the number of their press, the event by its
    type, None when the entity showed none.
    """

    entity: TapoKasaTriggerEvent
    presses: tuple[object, ...]
    shown: object


def _reachable(entry: JsonObject) -> bool:
    """Tell whether a hub lists a device within reach, in either family.

    The entry of a camera listed apart tells nothing of its reach, and the
    camera is within reach as long as the hub lists it.
    """
    return entry.get("online") is not False and entry.get("status") != "offline"


def _hub(name: str) -> FakeDevice:
    """Return the fake hub a name of HUBS stands for.

    The hub of the first fixture takes the child list, the component list
    and the paired devices of the next ones, of the same family, in turn.
    """
    first, *others = name.split("+")
    hub = FakeDevice.load(first)
    for other in map(FakeDevice.load, others):
        for method in (CHILD_LIST[hub.dialect], COMPONENT_LIST[hub.dialect]):
            hub.set(method, other.responses[method])
        hub.children = other.children
        for child in hub.children.values():
            child.parent = hub
    return hub


def _memberless(hub: FakeDevice) -> bool:
    """Tell whether a hub answers its child list without the list itself, for good.

    Such a hub never lists a device in it, so that its child list is never
    read in full.
    """
    value = hub.responses[CHILD_LIST[hub.dialect]]
    return not any(
        catalog.CHILD_LIST_KEY in as_object(result)
        for result in (value if isinstance(value, list) else [value])
    )


def _press(entry: JsonObject) -> Press | None:
    """Return the press of a device by the category its hub lists it under, if any."""
    category = str(entry.get("category"))
    return next((press for start, press in PRESSES if category.startswith(start)), None)


async def _async_send_twice(
    send: Callable[[JsonObject], Coroutine[Any, Any, JsonObject]],
    request: JsonObject,
) -> None:
    """Send a request twice at once."""
    await asyncio.gather(send(request), send(request))


class HubEntryMachine(RuleBasedStateMachine):
    """Random histories of the config entry of a hub, played through Home Assistant.

    The model of the machine holds the presses made, by number, with the
    device each was made on and the event it fires, the last press handed
    out for each device, for each event entity the presses made before its
    reader last armed, and the devices the latest complete list misses. It
    also holds the presses that must be handed out in time, with when they
    were made, the event entities that wait to arm, with since when, those
    armed before the hub last started its identifiers over that were handed
    nothing since, and the devices the history acts on. The devices the
    client drives are those it adopted at the first setup, those of a
    sub-GHz category the hub paired since and the cameras it listed since,
    in either list. The model holds as well the cameras the hub lists apart
    from its child list, how the hub answers their read, the entry each
    camera moved out of the child list had there, the MAC address of every
    camera listed, and the entries of their own that hold cameras, each with
    the address of its camera and whether it is disabled. It holds at last
    the devices the record of the cameras listed apart named when the latest
    setup of the entry read it, the registry devices that setup left, and
    those of them the record named, which the entry owes: it must remove
    them, unless it stands for them again first.
    """

    listed = Bundle("listed")
    vanished = Bundle("vanished")
    holders = Bundle("holders")

    def __init__(
        self,
        hass: HomeAssistant,
        aioclient_mock: AiohttpClientMocker,
        freezer: FrozenDateTimeFactory,
        hass_storage: dict[str, Any],
        fixture_name: str,
    ) -> None:
        """Set the entry of the hub of the fixture up, watching what it does."""
        super().__init__()
        self.hass = hass
        self.freezer = freezer
        self.hass_storage = hass_storage
        self.fake = _hub(fixture_name)
        components = self.fake.responses[COMPONENT_LIST[self.fake.dialect]]
        assert isinstance(components, dict)
        for item in components.get(COMPONENT_LIST_KEY, ()):
            child = self.fake.children[item["device_id"]]
            child.responses.pop(TRIGGER_LOGS, None)
            if child.trigger_logs is None and any(
                component.get("id") == TRIGGER_LOG
                for component in item["component_list"]
            ):
                child.trigger_logs = []
        self.template = self._template(
            components,
            lambda entry: (
                str(entry.get("category")).startswith(PAIRED_PREFIX)
                and self.fake.children[entry["device_id"]].trigger_logs is not None
            ),
        )
        self.model: FakeDevice | None = None
        if self.template is not None:
            self.model = deepcopy(
                self.fake.children[self.template.entry["device_id"]],
                {id(self.fake): self.fake},
            )
            self.model.trigger_logs = []
        self.camera = self._template(
            components, lambda entry: entry.get("category") in CAMERA_CATEGORIES
        )
        self.memberless = _memberless(self.fake)
        self.apart: list[JsonObject] | None = None
        self.apart_answer = Apart.COMPLETE
        if catalog.GENERAL_CAMERAS.method in self.fake.responses:
            self.apart = [*general_entries(self.fake.responses)]
            self.fake.set(catalog.GENERAL_CAMERAS.method, self._answer_apart)
        self.apart_template = next(iter(self.apart or ()), None)
        self.cameras = {
            entry["device_id"]: dr.format_mac(entry["mac"])
            for entry in (*self._entries(), *(self.apart or ()))
            if entry.get("category") in CAMERA_CATEGORIES
        }
        self.holders: dict[str, Hold] = {}
        self.disabled: set[str] = set()
        self.holds = count(1)
        aioclient_mock.clear_requests()
        aioclient_mock.post(
            re.compile(rf"^https?://{re.escape(HOLDER_HOST)}(?:[:/]|$)"),
            exc=ClientConnectionError(),
        )
        encryption = encryption_of(self.fake)
        self.wire = wire_of(aioclient_mock, self.fake, encryption)
        self.entry = config_entry_of(self.fake, encryption)
        self.presses: dict[int, tuple[str, TapoKasaTriggerEventType]] = {}
        self.delivered: dict[str, int] = {}
        self.deliveries: list[Delivery] = []
        self.readers: dict[str, TapoKasaTriggerEvent] = {}
        self.armed_at: dict[TapoKasaTriggerEvent, int] = {}
        self.unlisted: set[str] = set()
        self.pending: dict[int, Pending] = {}
        self.unarmed: dict[TapoKasaTriggerEvent, datetime] = {}
        self.rebooted: set[TapoKasaTriggerEvent] = set()
        self.acted: set[str] = set()
        self.vanished: dict[str, JsonObject] = {}
        self.vanished_apart: dict[str, JsonObject] = {}
        self.moved: dict[str, JsonObject] = {}
        self.paired = 0
        self.installs = 0
        self.in_flight = 0
        self.most_in_flight = 0
        self.recorded: set[str] = set()
        self.patchers: list[Any] = [
            patch(
                f"custom_components.{DOMAIN}.async_connect",
                partial(self._async_connect, async_connect),
            ),
            patch.object(
                TapoKasaTriggerEvent,
                "async_added_to_hass",
                self._watched_addition(TapoKasaTriggerEvent.async_added_to_hass),
            ),
            patch.object(
                TapoKasaTriggerEvent,
                "_async_logged",
                self._watched_delivery(TapoKasaTriggerEvent._async_logged),
            ),
            patch.object(
                TapoKasaCoordinator,
                "_async_setup",
                self._watched_setup(TapoKasaCoordinator._async_setup),
            ),
        ]
        for patcher in self.patchers:
            patcher.start()
        assert self._run(async_setup_component(hass, HOMEASSISTANT_DOMAIN, {}))
        self._run(setup_integration(hass, self.entry))
        self.runtime = self.entry.runtime_data
        self.driven = self._children()
        self.stale: set[str] = set()
        self.owed: set[str] = set()
        self._observe()
        self._advance(HUB_UPDATE_INTERVAL)

    @override
    def teardown(self) -> None:
        """Let the presses waited for come, remove the entries, stop watching.

        A reload the registry asked for comes first. The entities and the
        devices the history deleted are forgotten with the entry, so that the
        next history, whose entry has the same identifier, restores none of
        them. The entry of the hub is removed even when a press waited for
        never comes, and so are the entries that hold its cameras.
        """
        try:
            self._await()
        finally:
            self._run(advance(self.hass, self.freezer, ENABLE_DELAY))
            for entry_id in (ENTRY_ID, *self.holders):
                self._run(self.hass.config_entries.async_remove(entry_id))
            self._run(self.hass.async_block_till_done(wait_background_tasks=True))
            er.async_get(self.hass).deleted_entities.clear()
            # Each deleted device is dropped through its container, which keeps
            # the identifier and connection indexes in step: clear() pops the
            # wrapped dict directly since Python 3.15 and leaves them behind, so
            # that the next history would restore a device that is gone.
            for device_id in list(deleted := dr.async_get(self.hass)._deleted_devices):
                del deleted[device_id]
            for patcher in reversed(self.patchers):
                patcher.stop()

    async def _async_connect(
        self,
        connect: Callable[..., Coroutine[Any, Any, TapoKasaDevice]],
        *args: Any,
        **kwargs: Any,
    ) -> TapoKasaDevice:
        """Open the device of the entry, counting the requests on its wire."""
        device = await connect(*args, **kwargs)
        transport = device.protocol.transport
        patcher = patch.object(
            transport, "async_send", partial(self._async_send, transport.async_send)
        )
        patcher.start()
        self.patchers.append(patcher)
        return device

    async def _async_send(
        self,
        send: Callable[[JsonObject], Coroutine[Any, Any, JsonObject]],
        request: JsonObject,
    ) -> JsonObject:
        """Send a request, counting those on the wire at the same time.

        The request yields to the event loop before it is sent, so that a
        request sent meanwhile is seen on the wire with it, although the wire
        fakes of the hubs answer most requests without yielding.
        """
        self.in_flight += 1
        self.most_in_flight = max(self.most_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0)
            return await send(request)
        finally:
            self.in_flight -= 1

    def _watched_addition(
        self, added: Callable[[TapoKasaTriggerEvent], Coroutine[Any, Any, None]]
    ) -> Callable[[TapoKasaTriggerEvent], Coroutine[Any, Any, None]]:
        """Return the addition of an event entity, which notes it as a reader."""

        async def async_added(entity: TapoKasaTriggerEvent) -> None:
            """Note an event entity added as the reader of the log of its device."""
            self.readers[entity.coordinator.device.info.device_id] = entity
            await added(entity)

        return async_added

    def _watched_delivery(
        self,
        logged: Callable[[TapoKasaTriggerEvent, Sequence[TapoKasaTriggerLog]], None],
    ) -> Callable[[TapoKasaTriggerEvent, Sequence[TapoKasaTriggerLog]], None]:
        """Return the delivery of log entries to an event entity, which notes them."""

        def async_logged(
            entity: TapoKasaTriggerEvent, logs: Sequence[TapoKasaTriggerLog]
        ) -> None:
            """Hand entries to an event entity, noting them and the event it shows."""
            logged(entity, logs)
            state = self.hass.states.get(entity.entity_id)
            self.deliveries.append(
                Delivery(
                    entity,
                    tuple(log.params.get("press") for log in logs),
                    None if state is None else state.attributes.get(ATTR_EVENT_TYPE),
                )
            )

        return async_logged

    def _watched_setup(
        self, setup: Callable[[TapoKasaCoordinator], Coroutine[Any, Any, None]]
    ) -> Callable[[TapoKasaCoordinator], Coroutine[Any, Any, None]]:
        """Return the setup of a coordinator, which notes the record the hub reads."""

        async def async_setup(coordinator: TapoKasaCoordinator) -> None:
            """Note the devices the record names as the coordinator of the hub reads it."""
            if (
                coordinator.hub is None
                and coordinator.config_entry.entry_id == ENTRY_ID
            ):
                self.recorded = self._recorded()
            await setup(coordinator)

        return async_setup

    def _recorded(self) -> set[str]:
        """Return the devices the stored record of the cameras listed apart names."""
        prefix = f"{ENTRY_ID}_"
        return {
            identifier.removeprefix(prefix)
            for identifier in self.hass_storage.get(RECORD, {}).get("data", ())
        }

    def _run(self, operation: Coroutine[Any, Any, Any]) -> Any:
        """Run a coroutine on the event loop of Home Assistant and return its result."""
        return self.hass.loop.run_until_complete(operation)

    def _advance(self, interval: timedelta) -> None:
        """Let time pass, run what it schedules, then check what the step did."""
        self._run(advance(self.hass, self.freezer, interval))
        self._observe()

    def _finish(self) -> None:
        """Run what is pending, then check what the step did."""
        self._run(self.hass.async_block_till_done(wait_background_tasks=True))
        self._observe()

    def _entries(self) -> list[JsonObject]:
        """Return the entries the fake hub lists now, in order."""
        return list(listed_entries(self.fake.responses, self.fake.dialect))

    def _listed(self) -> dict[str, JsonObject]:
        """Return the entries the fake hub lists now, by device."""
        return {entry["device_id"]: entry for entry in self._entries()}

    def _edit_list(self, edit: Callable[[list[JsonObject]], list[JsonObject]]) -> None:
        """Make the fake hub serve an edited copy of its child list."""
        self.fake._edit(CHILD_LIST[self.fake.dialect], catalog.CHILD_LIST_KEY, edit)

    def _template(
        self, components: JsonObject, chosen: Callable[[JsonObject], bool]
    ) -> Template | None:
        """Return the first device of the child list a test chooses, as a template.

        None stands for a hub that lists no such device at the start.
        """
        if (entry := next(filter(chosen, self._entries()), None)) is None:
            return None
        return Template(
            entry,
            next(
                item
                for item in components[COMPONENT_LIST_KEY]
                if item["device_id"] == entry["device_id"]
            ),
        )

    def _apart(self) -> dict[str, JsonObject]:
        """Return the cameras the fake hub lists apart now, by device."""
        return {entry["device_id"]: entry for entry in self.apart or ()}

    def _answer_apart(self, _params: object) -> FakeResult:
        """Answer the read of the cameras the fake hub lists apart, as it does now."""
        entries = [*(self.apart or ())]
        match self.apart_answer:
            case Apart.COMPLETE:
                return catalog.nest(*catalog.GENERAL_LIST_PATH, value=entries)
            case Apart.CUT:
                return catalog.nest(
                    *catalog.GENERAL_LIST_PATH, value=[*entries, "noise"]
                )
            case Apart.MISSING:
                return {}
            case Apart.FAILED:
                # Neither a method nor parameters the hub refuses: the read
                # tells nothing of the cameras listed apart, and the hub is
                # asked again at its next refresh.
                return UNKNOWN_CODE

    def _held(self) -> set[str]:
        """Return the cameras the entries of their own hold now, by device.

        A disabled entry holds nothing. An entry holds the cameras the hub
        lists with its MAC address, and the one of the identifier it keeps.
        """
        holds = [
            hold
            for entry_id, hold in self.holders.items()
            if entry_id not in self.disabled
        ]
        return {
            device_id
            for device_id, mac in self.cameras.items()
            if any(device_id == hold.device_id or mac == hold.mac for hold in holds)
        }

    def _loaded(self) -> bool:
        """Tell whether the entry is loaded, with the objects its setup created."""
        return self.entry.state is ConfigEntryState.LOADED

    def _children(self) -> set[str]:
        """Return the identifiers of the children of the client of the loaded entry."""
        return {
            child.info.device_id for child in self.entry.runtime_data.device.children
        }

    def _coordinated(self) -> set[str]:
        """Return the identifiers of the children with a coordinator in the loaded entry."""
        return {
            device_id
            for device_id, coordinator in self.entry.runtime_data.coordinators.items()
            if coordinator.hub is not None
        }

    def _registered(self) -> dict[str, dr.DeviceEntry]:
        """Return the registry devices of the children of the entry, by identifier."""
        prefix = f"{ENTRY_ID}_"
        return {
            identifier.removeprefix(prefix): device
            for device in dr.async_entries_for_config_entry(
                dr.async_get(self.hass), ENTRY_ID
            )
            for domain, identifier in device.identifiers
            if domain == DOMAIN and identifier.startswith(prefix)
        }

    def _event_entity_ids(self, device_id: str) -> list[str]:
        """Return the event entities the registry holds for a child."""
        prefix = f"{ENTRY_ID}_{device_id}_"
        return [
            entry.entity_id
            for entry in er.async_entries_for_config_entry(
                er.async_get(self.hass), ENTRY_ID
            )
            if entry.domain == EVENT_DOMAIN and entry.unique_id.startswith(prefix)
        ]

    def _events_follow(self, device_id: str, available: bool) -> bool:
        """Tell whether the event entities of a child that show a state are as told.

        The entry provides no event entity for a camera listed apart, since
        its hub relays nothing to it: those an earlier setup left, when the
        camera was in the child list, show the state Home Assistant restores
        for the entities an entry no longer provides.
        """
        general = self.entry.runtime_data.coordinators[device_id].device.general
        return all(
            bool(state.attributes.get(ATTR_RESTORED))
            if general
            else (state.state != STATE_UNAVAILABLE) is available
            for entity_id in self._event_entity_ids(device_id)
            if (state := self.hass.states.get(entity_id)) is not None
        )

    def _current_readers(self) -> dict[str, TapoKasaTriggerEvent]:
        """Return the event entity of each device that shows a state, by device.

        The state must be the one of that entity: an entity removed with the
        registry device of its device leaves its entity id free, which the
        event entity of another device may take, such as one the hub paired
        since under the same name.
        """
        registry = er.async_get(self.hass)
        return {
            device_id: entity
            for device_id, entity in self.readers.items()
            if self.hass.states.get(entity.entity_id) is not None
            and (entry := registry.async_get(entity.entity_id)) is not None
            and entry.unique_id == entity.unique_id
        }

    def _faulty(self) -> bool:
        """Tell whether the wire of the hub is still to lose an exchange.

        Only the wires of the hubs of the fixtures lose exchanges.
        """
        match self.wire:
            case AesWire():
                return bool(self.wire._faults.get(REQUEST))
            case PassthroughWire():
                return bool(self.wire._script)
            case _:
                return False

    def _calm_reader(self, device_id: str) -> TapoKasaTriggerEvent | None:
        """Return the event entity of a device whose log the poller must read, if any.

        It must while the entry is loaded and the hub answers with no
        exchange to lose, listing the device within reach, which its
        coordinator shows reachable. A truncated list changes none of that,
        since it leaves the devices it misses as they were.
        """
        if (
            not self._loaded()
            or self._faulty()
            or (entry := self._listed().get(device_id)) is None
            or not _reachable(entry)
            or (coordinator := self.entry.runtime_data.coordinators.get(device_id))
            is None
            or not coordinator.online
        ):
            return None
        return self._current_readers().get(device_id)

    def _forget(self, device_id: str | None = None) -> None:
        """Stop waiting for the presses and the arming of a device, or of every one.

        A step that may lawfully lose the entries of a log, or keep its event
        entity from arming for a while, calls it before it acts.
        """
        self.pending = {
            number: pending
            for number, pending in self.pending.items()
            if device_id is not None and pending.device_id != device_id
        }
        self.unarmed = {
            entity: since
            for entity, since in self.unarmed.items()
            if device_id is not None
            and entity.coordinator.device.info.device_id != device_id
        }

    def _observe(self) -> None:
        """Check the entries handed to the event entities, then note what changed.

        A reader hands out nothing before a step that follows the one in
        which it last armed: every press made before then is history. The
        reader of a device that a complete list starts to miss is no longer
        armed, so that it arms anew once the hub lists the device again, the
        presses made meanwhile being history, and no longer counts as armed
        before the hub last started its identifiers over. A press that must
        be handed out in time is, and an event entity whose log the poller
        must read arms in time. The registry devices an entry set up anew
        does not stand for are noted as left by the earlier setup, and those
        of them the record named when the setup read it as owed: the entry
        must remove them, unless it stands for them again first.
        """
        now = dt_util.utcnow()
        for entity, presses, shown in self.deliveries:
            device_id = entity.coordinator.device.info.device_id
            assert entity in self.armed_at
            for number in presses:
                assert isinstance(number, int)
                pressed, event_type = self.presses[number]
                assert pressed == device_id
                assert number > self.armed_at[entity]
                assert number > self.delivered.get(device_id, 0)
                self.delivered[device_id] = number
                self.pending.pop(number, None)
                self.rebooted.discard(entity)
                if event_type in entity.event_types:
                    assert shown == event_type
        self.deliveries.clear()
        assert all(
            now - pending.pressed_at < DELIVERY_WINDOW
            for pending in self.pending.values()
        )
        if not self._loaded():
            return
        runtime = self.entry.runtime_data
        assert runtime.triggers is not None
        readers = self._current_readers()
        unlisted = {
            device_id
            for device_id, coordinator in runtime.coordinators.items()
            if coordinator.unlisted
        }
        for device_id in unlisted - self.unlisted if runtime is self.runtime else ():
            assert not runtime.triggers.armed(device_id)
            if (entity := readers.get(device_id)) is not None:
                self.armed_at.pop(entity, None)
                self.rebooted.discard(entity)
        self.unlisted = unlisted
        for device_id, entity in readers.items():
            if entity not in self.armed_at and runtime.triggers.armed(device_id):
                self.armed_at[entity] = len(self.presses)
        self.unarmed = {
            entity: self.unarmed.get(entity, now)
            for device_id, entity in readers.items()
            if not runtime.triggers.armed(device_id)
            and self._calm_reader(device_id) is entity
        }
        assert all(now - since < DELIVERY_WINDOW for since in self.unarmed.values())
        registered = self._registered().keys()
        coordinated = self._coordinated()
        if runtime is not self.runtime:
            self.runtime = runtime
            self.stale = registered - coordinated
            self.owed = self.stale & self.recorded
        else:
            self.stale = (self.stale & registered) - coordinated
            self.owed &= self.stale

    @initialize(target=listed, data=st.data())
    def start(self, data: st.DataObject) -> Any:
        """Offer a few of the devices listed at the start, in either list, to the rules.

        The other devices stay listed as they are, so that the steps of a
        history meet on the same devices.
        """
        acted = data.draw(
            st.lists(
                st.sampled_from(sorted(self._listed().keys() | self._apart().keys())),
                min_size=1,
                max_size=MOST_ACTED_ON,
                unique=True,
            )
        )
        self.acted.update(acted)
        return multiple(*acted)

    @rule(intervals=st.integers(1, MOST_INTERVALS))
    def tick(self, intervals: int) -> None:
        """Let intervals of the hub pass, one at a time.

        The interval is the one the hub is read at, as long as the entry is
        loaded, which is longer for a camera hub that relays for no sub-GHz
        device, and the shortest one otherwise.
        """
        for _ in range(intervals):
            self._advance(self._interval())

    def _interval(self) -> timedelta:
        """Return the interval at which the hub of the loaded entry is read.

        An entry that is not loaded waits for its setup, at the shortest
        interval of a hub.
        """
        if not self._loaded():
            return HUB_UPDATE_INTERVAL
        runtime = self.entry.runtime_data
        interval = runtime.coordinators[runtime.device.info.device_id].update_interval
        assert interval is not None
        return interval

    @rule(device_id=listed, presses=st.integers(1, MOST_PRESSES))
    def press(self, device_id: str, presses: int) -> None:
        """Press a device whose trigger log the hub keeps, listed or not, in a row."""
        self._press_device(device_id, presses)

    @rule(data=st.data(), presses=st.integers(1, MOST_PRESSES))
    def press_and_tick(self, data: st.DataObject, presses: int) -> None:
        """Press a device, then let intervals of the hub pass until it is handed out.

        The device is one the history acts on that can be pressed, so that
        most histories hand presses out. One interval passes at least.
        """
        if not (
            pressable := sorted(
                device_id
                for device_id in self.acted
                if self._pressable(device_id) is not None
            )
        ):
            return
        self._press_device(device_id := data.draw(st.sampled_from(pressable)), presses)
        self._advance(HUB_UPDATE_INTERVAL)
        self._await(device_id)

    def _await(self, device_id: str | None = None) -> None:
        """Let intervals of the hub pass until no press of a device, or of any, waits.

        The check of every step fails on a press that waited too long to be
        handed out.
        """
        for _ in range(DELIVERY_INTERVALS):
            if not any(
                device_id is None or pending.device_id == device_id
                for pending in self.pending.values()
            ):
                return
            self._advance(HUB_UPDATE_INTERVAL)

    def _pressable(self, device_id: str) -> Press | None:
        """Return the press of a device whose trigger log the hub keeps, if any.

        The hub keeps the log of a device it still pairs, listed or not.
        """
        if (
            (child := self.fake.children.get(device_id)) is None
            or child.trigger_logs is None
            or (entry := self._listed().get(device_id, self.vanished.get(device_id)))
            is None
        ):
            return None
        return _press(entry)

    def _press_device(self, device_id: str, presses: int) -> None:
        """Press a device whose trigger log the hub keeps, listed or not, in a row.

        The presses must be handed out in time when the poller must read the
        log of the device for an event entity that armed in an earlier step,
        unless the hub started its identifiers over since and the entity was
        handed nothing after. A log that then holds more new entries than the
        poller hands out at once loses the oldest ones, and no press of the
        device is waited for.
        """
        if (press := self._pressable(device_id)) is None:
            return
        reader = self._calm_reader(device_id)
        # Presses made before the event entity armed, None when the presses
        # need not be handed out in time.
        armed = (
            None
            if reader is None or reader in self.rebooted
            else self.armed_at.get(reader)
        )
        first = len(self.presses) + 1
        for number in range(first, first + presses):
            self.presses[number] = (device_id, press.event_type)
            self.fake.log(device_id, press.event, press.params | {"press": number})
        if armed is None:
            return
        if (
            sum(
                pressed == device_id
                for number, (pressed, _) in self.presses.items()
                if number > max(armed, self.delivered.get(device_id, 0))
            )
            > EVENT_MAX_ENTRIES
        ):
            self._forget(device_id)
        else:
            self.pending |= dict.fromkeys(
                range(first, first + presses), Pending(device_id, dt_util.utcnow())
            )

    @rule(device_id=listed, reachable=st.booleans())
    def reach(self, device_id: str, reachable: bool) -> None:
        """Make the hub list a device within or out of reach.

        The entries of a device out of reach wait until it is back.
        """
        if device_id in self._listed():
            if not reachable:
                self._forget(device_id)
            (self.fake.online if reachable else self.fake.offline)(device_id)

    @rule(target=vanished, device_id=listed)
    def vanish(self, device_id: str) -> Any:
        """Make the hub stop listing a device, in either list, so it may come back."""
        if (entry := self._unlist_apart(device_id)) is not None:
            self.vanished_apart[device_id] = entry
            return device_id
        if (entry := self._listed().get(device_id)) is None:
            return multiple()
        self._forget(device_id)
        self.vanished[device_id] = entry
        self._edit_list(
            lambda entries: [item for item in entries if item["device_id"] != device_id]
        )
        return device_id

    def _unlist_apart(self, device_id: str) -> JsonObject | None:
        """Make the fake hub stop listing a camera apart, returning its entry if any."""
        if (entry := self._apart().get(device_id)) is not None:
            self.apart = [item for item in self.apart or () if item is not entry]
        return entry

    @rule(device_id=consumes(vanished))
    def come_back(self, device_id: str) -> None:
        """Make the hub list again a device it stopped listing and did not forget.

        A camera listed apart comes back to that list. A device of a category
        the client leaves to the hub is never one of the children of the fake
        hub. The reader of the log of a device a complete list missed arms
        anew once the hub lists the device again, so that none of the presses
        made while it was not listed is handed out.
        """
        if (entry := self.vanished_apart.pop(device_id, None)) is not None:
            self.apart = [*(self.apart or ()), entry]
            return
        if (entry := self.vanished.pop(device_id, None)) is not None and (
            device_id in self.fake.children
            or entry.get("category") == UNDRIVEN_CATEGORY
        ):
            self._edit_list(lambda entries: [*entries, entry])

    @rule(target=listed, driven=st.booleans())
    def pair(self, driven: bool) -> Any:
        """Make the hub pair a new device, of a category the client drives or not.

        A driven device is a copy of a sub-GHz device of the fixture as it was
        at the start, with an empty trigger log, and has its components. A
        hub whose child list holds no such device at the start, such as one
        that answers it without the list itself, pairs nothing.
        """
        if (template := self.template) is None or (model := self.model) is None:
            return multiple()
        self.paired += 1
        device_id = f"{self.paired:040X}"
        entry = template.entry | {
            "device_id": device_id,
            "mac": f"0200FF{self.paired:06X}",
        }
        if driven:
            self.fake.children[device_id] = deepcopy(model, {id(self.fake): self.fake})
            self._add_components(template, device_id)
            self.driven.add(device_id)
        else:
            entry |= {"category": UNDRIVEN_CATEGORY}
        self._edit_list(lambda entries: [*entries, entry])
        self.acted.add(device_id)
        return device_id

    def _add_components(self, template: Template, device_id: str) -> None:
        """Make the fake hub list the components of a template for a device."""
        self.fake._edit(
            COMPONENT_LIST[self.fake.dialect],
            COMPONENT_LIST_KEY,
            lambda items: [
                *(item for item in items if item["device_id"] != device_id),
                template.components | {"device_id": device_id},
            ],
        )

    @rule(target=listed)
    def list_apart(self) -> Any:
        """Make the hub list a new camera apart from its child list.

        Only a hub that lists cameras apart at the start does, each new one a
        copy of the first of them with an identifier, an address and a name
        of its own.
        """
        if self.apart is None or (template := self.apart_template) is None:
            return multiple()
        self.paired += 1
        device_id = f"{self.paired:040X}"
        self.apart = [
            *self.apart,
            entry := template
            | {
                "device_id": device_id,
                "mac": f"0200FE{self.paired:06X}",
                "alias": f"Camera {self.paired}",
            },
        ]
        self.cameras[device_id] = dr.format_mac(entry["mac"])
        self.driven.add(device_id)
        self.acted.add(device_id)
        return device_id

    @rule(answer=st.sampled_from(Apart))
    def misreport_apart(self, answer: Apart) -> None:
        """Make the hub answer the read of the cameras it lists apart another way.

        The answer stays until another one, or until the hub settles.
        """
        self.apart_answer = answer

    @rule(device_id=listed)
    def move(self, device_id: str) -> None:
        """Make the hub move a camera it lists from one of its lists to the other.

        Only a hub that lists cameras apart and holds a camera in a child list
        it answers in full moves cameras, between two refreshes. A camera of
        the child list joins the cameras listed apart with the entry of the
        first of them, under its own identity. A camera listed apart joins
        the child list with the entry it had there, or else with the entry
        and the components of the camera of the child list, under its own
        identity, the hub relaying to it a device that answers nothing, as a
        camera asleep.
        """
        if self.apart is None or (camera := self.camera) is None:
            return
        if (entry := self._unlist_apart(device_id)) is not None:
            if (moved := self.moved.pop(device_id, None)) is None:
                self.fake.children[device_id] = FakeDevice(self.fake.dialect)
                self.fake.children[device_id].parent = self.fake
                self._add_components(camera, device_id)
                moved = camera.entry | {key: entry[key] for key in IDENTITY}
            self._edit_list(lambda entries: [*entries, moved])
        elif (
            entry := self._listed().get(device_id)
        ) is not None and device_id in self.cameras:
            self.moved[device_id] = entry
            self._edit_list(
                lambda entries: [
                    item for item in entries if item["device_id"] != device_id
                ]
            )
            assert self.apart_template is not None
            self.apart = [
                *self.apart,
                self.apart_template | {key: entry[key] for key in IDENTITY},
            ]

    @rule(target=holders, device_id=listed, by_id=st.booleans())
    def hold(self, device_id: str, by_id: bool) -> Any:
        """Add an entry of its own for a camera the hub lists, which then holds it.

        Its data are those the config flow stores of a camera, in the dialect
        of the hub. The entry knows the camera by the MAC address the hub
        lists it with, under an identifier the hub lists for no device, as
        when the hub lists the camera under another identifier than the one
        the camera reports, or by the identifier of the camera, which it
        keeps from the login, under a MAC address the hub lists for no
        device. It never reaches its camera and waits for its setup, which
        holds the camera all the same. A camera gets one such entry at most.
        """
        if (
            device_id not in self._listed().keys() | self._apart().keys()
            or (mac := self.cameras.get(device_id)) is None
            or any(
                device_id == hold.device_id or mac == hold.mac
                for hold in self.holders.values()
            )
        ):
            return multiple()
        number = next(self.holds)
        hold = (
            Hold(
                mac=f"{HOLDER_MAC}:{number // 256:02x}:{number % 256:02x}",
                device_id=device_id,
            )
            if by_id
            else Hold(mac=mac, device_id=None)
        )
        entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id=f"{HOLDER_PREFIX}{number:09d}",
            unique_id=hold.mac,
            title=f"Camera holder {number}",
            data=entry_data(
                self.fake,
                TapoKasaEncryption.PASSTHROUGH,
                **{
                    CONF_HOST: HOLDER_HOST,
                    CONF_KIND: TapoKasaDeviceKind.CAMERA.value,
                    CONF_DEVICE_ID: hold.device_id or UNLISTED_ID,
                },
            ),
        )
        self.holders[entry.entry_id] = hold
        self._run(self.hass.config_entries.async_add(entry))
        self._finish()
        return entry.entry_id

    @rule(entry_id=holders, holding=st.sampled_from(Holding))
    def release(self, entry_id: str, holding: Holding) -> None:
        """Disable, enable again or remove an entry that holds a camera of the hub.

        A disabled entry holds nothing, so that the hub relays for the camera
        again until the entry is enabled, and a removed one is gone for good.
        """
        if entry_id not in self.holders:
            return
        entries = self.hass.config_entries
        match holding:
            case Holding.DISABLE:
                self.disabled.add(entry_id)
                self._run(
                    entries.async_set_disabled_by(entry_id, ConfigEntryDisabler.USER)
                )
            case Holding.ENABLE:
                self.disabled.discard(entry_id)
                self._run(entries.async_set_disabled_by(entry_id, None))
            case Holding.REMOVE:
                del self.holders[entry_id]
                self.disabled.discard(entry_id)
                self._run(entries.async_remove(entry_id))
        self._finish()

    @rule(device_id=listed)
    def unpair(self, device_id: str) -> None:
        """Press the button that makes the hub forget a device, which may fail."""
        if (
            entity_id := er.async_get(self.hass).async_get_entity_id(
                BUTTON_DOMAIN, DOMAIN, f"{ENTRY_ID}_{device_id}_unpair"
            )
        ) is None:
            return
        self._forget(device_id)
        with suppress(HomeAssistantError):
            self._run(
                self.hass.services.async_call(
                    BUTTON_DOMAIN,
                    SERVICE_PRESS,
                    {ATTR_ENTITY_ID: entity_id},
                    blocking=True,
                )
            )
        self._finish()

    @rule(device_id=listed)
    def remove_by_hand(self, device_id: str) -> None:
        """Remove the registry device of a child, as the user does, when allowed.

        A refusal raises the error that tells the user why.
        """
        if (device := self._registered().get(device_id)) is None:
            return
        with suppress(HomeAssistantError):
            if self._run(
                async_remove_config_entry_device(self.hass, self.entry, device)
            ):
                dr.async_get(self.hass).async_remove_device(device.id)
        self._finish()

    @rule(device_id=listed)
    def disable_events(self, device_id: str) -> None:
        """Disable the event entities of a device, which stop reading its log."""
        self._forget(device_id)
        registry = er.async_get(self.hass)
        for entity_id in self._event_entity_ids(device_id):
            registry.async_update_entity(
                entity_id, disabled_by=er.RegistryEntryDisabler.USER
            )
        self._finish()

    @rule(device_id=listed)
    def enable_events(self, device_id: str) -> None:
        """Enable the event entities of a device, and let the reload they call for come.

        The entities set up anew arm on the logs as they are then.
        """
        self._forget()
        registry = er.async_get(self.hass)
        for entity_id in self._event_entity_ids(device_id):
            registry.async_update_entity(entity_id, disabled_by=None)
        self._advance(ENABLE_DELAY)

    @rule(device_id=listed, outcome=st.sampled_from(Install))
    def install(self, device_id: str, outcome: Install) -> None:
        """Offer a device a firmware, look for it, then install it through its entity.

        Only a device of the SMART vocabulary paired with the hub, whose
        firmware entity shows the offer and no installation under way, is
        asked to install. It downloads then installs the firmware, which its
        hub then lists, fails to download it, or refuses to install it. The
        installation polls at once on a clock that moves at each reading.
        Once it ends, the device answers about its installations as before,
        the new firmware kept when it installed it.
        """
        if (
            child := self.fake.children.get(device_id)
        ) is None or DOWNLOAD_STATE not in child.responses:
            return
        entity_id = er.async_get(self.hass).async_get_entity_id(
            UPDATE_DOMAIN, DOMAIN, f"{ENTRY_ID}_{device_id}_firmware"
        )
        if entity_id is None:
            return
        self.installs += 1
        version = f"9.{self.installs}.0 Build 261221 Rel.000001"
        child.set(LATEST_FW, smart_offer(version))
        with suppress(HomeAssistantError):
            self._run(
                self.hass.services.async_call(
                    HOMEASSISTANT_DOMAIN,
                    SERVICE_UPDATE_ENTITY,
                    {ATTR_ENTITY_ID: entity_id},
                    blocking=True,
                )
            )
        self._finish()
        if (
            (state := self.hass.states.get(entity_id)) is None
            or state.state != STATE_ON
            or state.attributes[ATTR_IN_PROGRESS] is not False
        ):
            return
        answers = {
            method: child.responses[method] for method in (INSTALL, DOWNLOAD_STATE)
        }
        if outcome is Install.REFUSED:
            child.set(INSTALL, INSTALL_REFUSED)
        child.set(DOWNLOAD_STATE, self._downloads(child, version, outcome))
        sent = len(child.requests(INSTALL))
        error: HomeAssistantError | None = None
        with (
            patch.object(update, "_INSTALL_POLL", 0),
            patch.object(
                update, "monotonic", partial(next, count(step=INSTALL_CLOCK_STEP))
            ),
        ):
            try:
                self._run(
                    self.hass.services.async_call(
                        UPDATE_DOMAIN,
                        SERVICE_INSTALL,
                        {ATTR_ENTITY_ID: entity_id},
                        blocking=True,
                    )
                )
            except HomeAssistantError as raised:
                error = raised
        for method, answer in answers.items():
            child.set(method, answer)
        self._finish()
        assert len(child.requests(INSTALL)) <= sent + 1
        state = self.hass.states.get(entity_id)
        if error is None:
            assert state is not None
            assert state.attributes[ATTR_INSTALLED_VERSION] == version
        else:
            assert error.translation_domain == DOMAIN
            assert error.translation_key is not None
        assert state is None or state.attributes.get(ATTR_IN_PROGRESS) is not True

    def _downloads(
        self, child: FakeDevice, version: str, outcome: Install
    ) -> Callable[[object], JsonObject]:
        """Return the states of the download of a firmware a device reports in turn.

        The device downloads, then installs. One that fails reports the
        failure from then on. One that succeeds runs the new firmware, which
        its hub lists at its next refresh, the time of which comes at once,
        and reports its download idle.
        """
        states = iter(
            (smart_download(DOWNLOADING, 30), smart_download(INSTALLING, 100))
        )

        def answer(_params: object) -> JsonObject:
            """Answer the next state of the download."""
            if (state := next(states, None)) is not None:
                return state
            if outcome is Install.FAILED:
                return smart_download(DOWNLOAD_FAILED)
            child._merge({"fw_ver": version})
            self.freezer.tick(HUB_UPDATE_INTERVAL)
            async_fire_time_changed(self.hass)
            return smart_download(IDLE)

        return answer

    @rule()
    def reload(self) -> None:
        """Reload the entry, which connects the hub again.

        The entities set up anew arm on the logs as they are then.
        """
        self._forget()
        self._run(self.hass.config_entries.async_reload(ENTRY_ID))
        self._finish()

    @rule(target=vanished, data=st.data())
    def restart(self, data: st.DataObject) -> Any:
        """Stop the entry, then start it again, as a restart of Home Assistant does.

        While the entry is stopped, the hub may stop listing apart some of
        the cameras it lists there, which no refresh then sees go: the entry
        starts again from the registry and from the record of the cameras
        listed apart it stored, which outlive it. The entities set up anew
        arm on the logs as they are then.
        """
        self._forget()
        assert self._run(self.hass.config_entries.async_unload(ENTRY_ID))
        gone = (
            data.draw(st.lists(st.sampled_from(sorted(apart)), unique=True))
            if (apart := self._apart())
            else []
        )
        for device_id in gone:
            self._unlist_apart(device_id)
        self.vanished_apart |= {device_id: apart[device_id] for device_id in gone}
        self._run(self.hass.config_entries.async_setup(ENTRY_ID))
        self._finish()
        return multiple(*gone)

    @rule()
    def reboot_hub(self) -> None:
        """Make the hub start its log identifiers over, every log emptied.

        A tracker armed before then that first reads the log once it holds
        new entries takes it for a log cleared again and fires none of them.
        It follows the new identifiers once its event entity is handed an
        entry.
        """
        self._forget()
        self.rebooted = set(self.armed_at)
        self.fake.last_log_id = 0
        for child in self.fake.children.values():
            if child.trigger_logs is not None:
                child.trigger_logs = []

    @rule()
    def lose_session(self) -> None:
        """Make the hub forget the session of the client."""
        self.wire.expire()

    @rule()
    def lose_connection(self) -> None:
        """Make the next exchange with the hub fail on the network."""
        self._forget()
        match self.wire:
            case AesWire():
                self.wire.fail(REQUEST, ClientConnectionError())
            case PassthroughWire():
                self.wire.fail(ClientConnectionError())

    @rule(size=st.integers(1, 15))
    def resize(self, size: int) -> None:
        """Make the hub serve pages of another size."""
        self.fake.page_size = size

    @rule(misbehaviour=st.sampled_from(["missing", "shifted", "duplicate"]))
    def truncate(self, misbehaviour: str) -> None:
        """Make the child lists come truncated in a way hubs were seen to."""
        getattr(self.fake, misbehaviour).add(CHILD_LIST[self.fake.dialect])

    @rule()
    def settle(self) -> None:
        """Let the hub settle without misbehaviour, then check the entry against it.

        The exchanges the hub was to lose are answered, both lists come in
        full, and every device is refreshed again before the hub lists enough
        complete lists in a row. The children of the client are then the
        devices the hub lists, in either list, that the client drives; the
        coordinators and the registry hold those no other entry holds, each
        reachable as the hub lists it, its event entities available the same
        way, those of a camera listed apart shown restored, and every enabled
        one of a child the hub relays to shown. The registry devices an earlier
        setup left that the record of the cameras listed apart named when the
        entry was set up are gone, whatever the child list. A hub that answers
        its child list without the list itself never reads it in full, so that
        the other registry devices an earlier setup left stay, until the user
        removes them or another entry holds them. The record names the cameras
        listed apart that the entry keeps, and nothing else. The entries made
        before are too old by then to be fired.
        """
        self._forget()
        for misbehaviour in (self.fake.missing, self.fake.shifted, self.fake.duplicate):
            misbehaviour.clear()
        self.apart_answer = Apart.COMPLETE
        match self.wire:
            case AesWire():
                self.wire._faults.clear()
            case PassthroughWire():
                self.wire._script.clear()
        self._advance(BATTERY_UPDATE_INTERVAL)
        for _ in range(SETTLE_INTERVALS):
            self._advance(UPDATE_INTERVAL)
        assert self._loaded()
        listed = self._listed() | self._apart()
        expected = self.driven & listed.keys()
        kept = expected - self._held()
        assert self._children() == expected
        assert self._coordinated() == kept
        assert not self.owed
        assert self._registered().keys() == kept | (
            self.stale if self.memberless else set()
        )
        assert self._recorded() == kept & self._apart().keys()
        coordinators = self.entry.runtime_data.coordinators
        assert all(
            coordinators[device_id].online is _reachable(listed[device_id])
            for device_id in kept
        )
        registry = er.async_get(self.hass)
        for device_id in kept:
            assert self._events_follow(device_id, _reachable(listed[device_id]))
            assert coordinators[device_id].device.general or all(
                self.hass.states.get(entity_id) is not None
                for entity_id in self._event_entity_ids(device_id)
                if (entry := registry.async_get(entity_id)) is not None
                and not entry.disabled
            )

    @invariant()
    def registry_follows_the_coordinators(self) -> None:
        """Check the coordinators and the registry against the children of the client.

        Each child with a coordinator is registered under the hub, and no
        other child is registered but those an earlier setup left. An entry
        whose setup failed waits for its next attempt.
        """
        if not self._loaded():
            assert self.entry.state is ConfigEntryState.SETUP_RETRY
            return
        registered = self._registered()
        coordinated = self._coordinated()
        assert coordinated <= self._children()
        assert coordinated <= registered.keys()
        assert registered.keys() <= coordinated | self.stale
        hub = dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, ENTRY_ID), ENTRY_ID
        )
        assert hub is not None
        assert all(
            registered[device_id].via_device_id == hub.id for device_id in coordinated
        )

    @invariant()
    def held_cameras_left_to_their_entries(self) -> None:
        """Check that the entry keeps nothing of a camera another entry holds.

        The client keeps such a camera among the children of the hub, as the
        hub lists it, but the entry gives it neither a coordinator nor a
        registry device under the hub, and keeps no registry device an
        earlier setup left for it either, whether the hub lists it on this
        connection or not.
        """
        if not self._loaded():
            return
        held = self._held()
        assert held.isdisjoint(self._coordinated())
        assert held.isdisjoint(self._registered())

    @invariant()
    def availability_follows_the_hub(self) -> None:
        """Check the availability of the entities against the hub and its lists.

        While the hub does not answer, no entity of the entry is available,
        whatever its device. While it answers, a child the hub listed last
        out of reach is unreachable, one it listed last within reach is
        reachable unless the latest complete list it comes from misses it,
        whatever the other list holds, and the event entities of each child
        are available exactly while the child is reachable and its own
        latest refresh succeeded, those of a camera listed apart excepted. A
        list that is not complete changes none of that for a child it misses.
        """
        if not self._loaded():
            return
        runtime = self.entry.runtime_data
        coordinators = runtime.coordinators
        if not coordinators[runtime.device.info.device_id].last_update_success:
            assert all(
                state.state == STATE_UNAVAILABLE
                for entry in er.async_entries_for_config_entry(
                    er.async_get(self.hass), ENTRY_ID
                )
                if (state := self.hass.states.get(entry.entity_id)) is not None
            )
            return
        for device_id, coordinator in coordinators.items():
            if coordinator.hub is None:
                continue
            listed = _reachable(as_object(coordinator.device.entry))
            online = coordinator.device.online
            assert listed or not online
            assert online or not listed or coordinator.unlisted
            assert self._events_follow(
                device_id, online and coordinator.last_update_success
            )

    @invariant()
    def one_request_at_a_time(self) -> None:
        """Check that no two requests were ever on the wire at the same time."""
        assert self.most_in_flight <= 1


@pytest.mark.hypothesis
@pytest.mark.timeout(MACHINE_TIMEOUT)
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.parametrize("fixture_name", HUBS)
def test_random_histories_of_a_hub_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    fixture_name: str,
) -> None:
    """Test the config entry of a hub over random histories of the hub and its user.

    The test is synchronous, so that the machine drives the event loop of
    Home Assistant between its steps.
    """
    freezer.move_to(datetime.fromtimestamp(HUB_TIME, UTC))
    with patch(f"custom_components.{DOMAIN}._PLATFORMS", PLATFORMS):
        run_state_machine_as_test(
            partial(
                HubEntryMachine,
                hass,
                aioclient_mock,
                freezer,
                hass_storage,
                fixture_name,
            ),
            settings=settings(stateful_step_count=STEPS),
        )


def _check_invariants(machine: HubEntryMachine) -> None:
    """Check every invariant of the machine, as a random history does after each step."""
    machine.registry_follows_the_coordinators()
    machine.held_cameras_left_to_their_entries()
    machine.availability_follows_the_hub()
    machine.one_request_at_a_time()


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.parametrize(
    ("fixture_name", "general"),
    [("hub_h200_sensors", False), ("hub_h500_cameras", True)],
    ids=["child_list", "listed_apart"],
)
@pytest.mark.parametrize("by_id", [False, True], ids=["mac", "device_id"])
def test_camera_held_while_the_hub_does_not_list_it(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    fixture_name: str,
    general: bool,
    by_id: bool,
) -> None:
    """Test a history that holds a camera the hub does not list on the connection of the entry.

    The hub answers the list of the camera not in full, its child list
    without the list itself or the list of the cameras listed apart cut
    short, and the entry is reloaded: the client connected anew keeps no
    child from that list, and the camera is known by the registry device
    the earlier connection left alone. An entry of its own then holds the
    camera, by the MAC address the hub lists it with or by its identifier,
    and the hub settles. Few random histories reach that state, in which
    the invariants of the machine are checked after each step.
    """
    freezer.move_to(datetime.fromtimestamp(HUB_TIME, UTC))
    with patch(f"custom_components.{DOMAIN}._PLATFORMS", PLATFORMS):
        machine = HubEntryMachine(
            hass, aioclient_mock, freezer, hass_storage, fixture_name
        )
        try:
            camera = min(
                machine.cameras.keys()
                & (machine._apart() if general else machine._listed()).keys()
            )
            _check_invariants(machine)
            if general:
                machine.misreport_apart(Apart.CUT)
            else:
                machine.truncate("missing")
            _check_invariants(machine)
            machine.reload()
            _check_invariants(machine)

            assert camera not in machine._children()
            assert camera in machine._registered()

            machine.hold(camera, by_id)
            _check_invariants(machine)

            assert camera not in machine._registered()

            machine.settle()
            _check_invariants(machine)
        finally:
            machine.teardown()


def test_presses_are_handed_out_before_they_go_stale() -> None:
    """Test that the bound of a delivery stays below the age of a stale entry.

    The invariant that every press is handed out within the bound holds only
    while no such press can be dropped as stale, which few histories meet:
    the constants are compared here so that any change to them that breaks
    the bound fails at once.
    """
    assert DELIVERY_WINDOW.total_seconds() < EVENT_STALE_SECONDS


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.parametrize("fixture_name", HUBS)
def test_requests_past_the_gate_are_seen_together(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    fixture_name: str,
) -> None:
    """Test that the machine sees two requests on the wire at once when they skip the gate.

    Both are sent straight to the transport of the hub, as queries the gate
    of the connection let through together would be: the machine counts
    them on the wire at the same time, whatever the wire fake of the hub,
    and its invariant of one request at a time fails.
    """
    freezer.move_to(datetime.fromtimestamp(HUB_TIME, UTC))
    with patch(f"custom_components.{DOMAIN}._PLATFORMS", PLATFORMS):
        machine = HubEntryMachine(
            hass, aioclient_mock, freezer, hass_storage, fixture_name
        )
        try:
            machine._run(
                _async_send_twice(
                    machine.runtime.device.protocol.transport.async_send,
                    {"method": CHILD_LIST[machine.fake.dialect]},
                )
            )

            assert machine.most_in_flight == 2
            with pytest.raises(AssertionError):
                machine.one_request_at_a_time()
        finally:
            machine.teardown()
