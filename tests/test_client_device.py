"""Tests for the device layer of the Tapo / Kasa client.

The real client runs down to a simulated device. The tests of a device
reached directly go through the HTTP mock: a camera, a doorbell and a camera
hub through the camera HTTPS channel, a chime through KLAP, and every hub of
the fixtures through the login scheme its fixture names. The tests of the
rules of a hub, of its children and of the schedule of the reads go through
FakeTransport, the transport without cipher of the fake device, which lets a
test break any single request: every page of a list, every relayed read and
every write the device layer sends.

The clock fixture moves the time the device layer reads, and the pauses of a
pairing scan move it instead of waiting. The properties check the helpers
that read what devices answer on any JSON value, and a state machine drives
a hub through random histories of its child list.
"""

import asyncio
from base64 import b64encode
from collections.abc import Callable, Coroutine, Generator, Iterable
from contextlib import nullcontext, suppress
from copy import deepcopy
from dataclasses import replace
from json import dumps
import logging
from typing import Any, Final, override
from unittest.mock import Mock, patch

from aiohttp import ClientSession
from custom_components.tapo_kasa.client import device as device_module
from custom_components.tapo_kasa.client.catalog import (
    ALARM_CONFIG,
    ALARM_INFO,
    ALERT_CONFIG,
    ALERT_CONFIG_BASIC,
    CAMERA_QUERIES,
    CHILD_COMPONENTS,
    CHILD_DEVICES,
    CHILD_ENTRY,
    CHILD_LIST_KEY,
    CHIME_ALARMS,
    CHIME_FW_DOWNLOAD,
    CHIME_PAIRS,
    CHIME_TIME,
    CLOCK,
    CONNECTION,
    DEVICE_INFO,
    FIRMWARE_LATEST,
    GENERAL_CAMERAS,
    GENERAL_ENTRY,
    GENERAL_LIST_PATH,
    HUB_SIREN_CONFIG,
    IMAGE,
    LAST_ALARM,
    LED,
    LENS_QUERIES,
    LENSES,
    LIGHT_FREQUENCY,
    LINE_CROSSING_DETECTION,
    MOTION_DETECTION,
    NIGHT_VISION,
    PRESETS,
    QUICK_RESPONSES,
    ROTATION,
    SCAN_CATEGORIES,
    SIREN_STATUS,
    SIREN_TYPES,
    SMART_ALARM_CONFIG,
    SMART_ALARM_TYPES,
    SMART_CHILD_COMPONENTS,
    SMART_CHILD_DEVICES,
    SMART_CHILD_INFO,
    SMART_CLOUD,
    SMART_FW_DOWNLOAD,
    SMART_INFO,
    SMART_LATEST_FW,
    SMART_LED,
    SMART_QUERIES,
    SMART_TEMP_CORRECTION,
    SMART_TIME,
    TAMPER_DETECTION,
    TIMEZONE,
    UNREFRESHED_QUERIES,
    WHITE_LAMP_CONFIG,
    TapoKasaReadMoment,
    child_ids,
    nest,
)
from custom_components.tapo_kasa.client.const import (
    CODE_DEVICE_TIMEOUT,
    CODE_PROTOCOL_FORMAT,
    CODE_SESSION_EXPIRED,
    CODE_UNSPECIFIC,
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT,
    RETRYABLE_CODES,
    SLOW_READ_TIMEOUT,
)
from custom_components.tapo_kasa.client.device import (
    TapoKasaDevice,
    async_connect,
    decode_text,
    device_kind,
)
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaChildOfflineError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaDroppedError,
    TapoKasaError,
    TapoKasaMethodError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.models import (
    CAMERA_CATEGORIES,
    SUB_GHZ_KINDS,
    JsonObject,
    TapoKasaBackoff,
    TapoKasaChildChanges,
    TapoKasaChildList,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaListState,
    TapoKasaPriority,
    TapoKasaRequest,
    TapoKasaTriggerLog,
    TapoKasaTriggerPage,
    as_object,
)
from custom_components.tapo_kasa.client.protocol import TapoKasaProtocol
from custom_components.tapo_kasa.client.triggers import TapoKasaTriggerTracker
from freezegun.api import FrozenDateTimeFactory
from hypothesis import example, given, settings, strategies as st
from hypothesis.stateful import (
    Bundle,
    RuleBasedStateMachine,
    initialize,
    invariant,
    multiple,
    rule,
    run_state_machine_as_test,
)
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.util.async_ import get_scheduled_timer_handles

from .conftest import (
    ACCOUNT,
    APART_REFUSAL,
    GARDEN_APART,
    GENERAL_HUB,
    HOURLY_REFRESHES,
    PORCH_APART,
    REQUEST_REFUSALS,
    SHED_APART,
    UNKNOWN_CODE,
    apart_refusals,
    connection_of,
    list_bare_addresses,
    logged,
    logged_text,
    unlocked,
)
from .fake_device import (
    BATCH,
    CHILD_LIST,
    COMPONENT_LIST,
    COMPONENT_LIST_KEY,
    HUB_FIXTURES,
    UNKNOWN_METHOD,
    FakeDevice,
    FakeFailure,
    FakeResult,
    FakeSelection,
    FakeTransport,
    fixture_content,
    general_entries,
    general_without_list,
    listed_entries,
)
from .strategies import (
    ANSWERS,
    BASE64_TEXTS,
    COMPONENT_ENTRIES,
    JSON_VALUES,
    MAC_OCTETS,
    MAC_SEPARATORS,
)
from .wire_klap import KlapWire
from .wire_passthrough import PASSWORD, PassthroughWire

# Account and address of the simulated chime.
CHIME_CREDENTIALS: Final = TapoKasaCredentials(
    username="user@example.com", password="Sample-Passw0rd!"
)
CHIME_CONNECTION: Final = TapoKasaConnection(
    host="192.0.2.20",
    port=80,
    encryption=TapoKasaEncryption.KLAP,
    dialect=TapoKasaDialect.SMART,
    https=False,
)

# Account of the devices reached through a transport without cipher, which
# never checks it.
CREDENTIALS: Final = TapoKasaCredentials(
    username="admin", password="synthetic-password"
)

# MAC addresses of the doorbells paired with the chime of the fixture, as the
# chime lists them, and of a doorbell paired later.
FIRST_DOORBELL: Final = "02-00-00-00-D2-25"
SECOND_DOORBELL: Final = "02-00-00-00-D2-30"
THIRD_DOORBELL: Final = "02-00-00-00-D2-99"

# Components the chime of the fixture negotiates, with their versions.
CHIME_COMPONENTS: Final = {
    "device": 2,
    "firmware": 2,
    "quick_setup": 3,
    "time": 1,
    "wireless": 1,
    "schedule": 2,
    "countdown": 2,
    "antitheft": 1,
    "account": 1,
    "synchronize": 1,
    "sunrise_sunset": 1,
    "led": 1,
    "cloud_connect": 1,
    "iot_cloud": 1,
    "device_local_time": 1,
    "default_states": 1,
}

# Keys of the reads of a chime: those of the SMART vocabulary meant for a
# chime whose component gate, if any, spares a chime or is passed by one of
# the components the chime of the fixture negotiates.
CHIME_READS: Final = frozenset(
    query.key
    for query in SMART_QUERIES
    if TapoKasaDeviceKind.CHIME in (query.kinds or ())
    and (
        query.component is None
        or TapoKasaDeviceKind.CHIME in query.ungated
        or not CHIME_COMPONENTS.keys().isdisjoint(
            {query.component, *query.alternatives}
        )
    )
)

# Code a camera answers for a method it does not have, and the one of a
# device of the SMART vocabulary.
UNSUPPORTED: Final = UNKNOWN_METHOD[TapoKasaDialect.CAMERA]
SMART_UNSUPPORTED: Final = UNKNOWN_METHOD[TapoKasaDialect.SMART]

# Code a camera answers while a patrol keeps its motor busy.
MOTOR_BUSY: Final = -64303

# Line the client logs once for an entry of a hub it skips as malformed, to
# format with the name of the member at fault.
MALFORMED: Final = "Entry of a paired device skipped, its member {} is malformed"

# Line the client logs once for an entry of a hub list that names no device
# by an identifier of its form.
MALFORMED_ID: Final = "Device listed by a hub left out, its identifier is malformed"

# Value of the wrong type for each member of an entry of a hub that tells what
# a listed device is or whether it is within reach.
WRONG_TYPES: Final = {
    member: 7 if kind is str else "yes"
    for member, kind in device_module._ENTRY_TYPES.items()
}

# Methods of the negotiation of a device of the camera dialect, in order, and
# those of a camera hub, which reads its child list, the cameras it lists
# apart and the components of its children after it.
NEGOTIATION: Final = ["getDeviceInfo", "getAppComponentList", "getAllChnInfo"]
HUB_NEGOTIATION: Final = [
    *NEGOTIATION,
    "getChildDeviceList",
    "getGeneralDeviceList",
    "getChildDeviceComponentList",
]

# Methods of the negotiation of a device of the SMART vocabulary, in order.
SMART_NEGOTIATION: Final = ["get_device_info", "component_nego", "get_pair_list"]

# Reads the full-featured camera of the fixture answers.
CAMERA_KEYS: Final = {
    "alarm_info",
    "alert_config",
    "alert_config_basic",
    "alert_event_types",
    "alert_types",
    "audio",
    "auto_upgrade",
    "baby_cry_detection",
    "bark_detection",
    "clock",
    "connection",
    "device_info",
    "diagnose_mode",
    "dst",
    "firmware_latest",
    "firmware_status",
    "floodlight_capability",
    "floodlight_config",
    "floodlight_status",
    "glass_detection",
    "image",
    "ip_address",
    "last_alarm",
    "led",
    "lens_mask",
    "light_frequency",
    "line_crossing_detection",
    "meow_detection",
    "motion_detection",
    "music_config",
    "music_list",
    "night_light",
    "night_vision",
    "night_vision_capability",
    "notifications",
    "patrol",
    "person_detection",
    "pet_detection",
    "presets",
    "privacy_zones",
    "reboot_schedule",
    "record_plan",
    "rotation",
    "smart_track",
    "storage",
    "tamper_detection",
    "target_track",
    "timezone",
    "vehicle_detection",
    "video_capability",
    "video_qualities",
    "white_lamp_capability",
    "white_lamp_config",
    "white_lamp_status",
}

# Reads the camera hub of the fixture answers.
HUB_KEYS: Final = {
    "auto_upgrade",
    "child_devices",
    "clock",
    "connection",
    "device_info",
    "diagnose_mode",
    "dst",
    "firmware_latest",
    "firmware_status",
    "hub_siren_config",
    "hub_siren_status",
    "hub_siren_types",
    "ip_address",
    "led",
    "reboot_schedule",
    "storage",
    "timezone",
}

# Reads the battery camera paired with the camera hub of the fixture answers.
CHILD_KEYS: Final = {
    "alarm_config",
    "audio",
    "clock",
    "device_info",
    "firmware_latest",
    "firmware_status",
    "image",
    "last_alarm",
    "led",
    "lens_mask",
    "light_frequency",
    "motion_detection",
    "night_vision",
    "night_vision_capability",
    "notifications",
    "person_detection",
    "pet_detection",
    "record_plan",
    "rotation",
    "siren_status",
    "siren_types",
    "storage",
    "timezone",
    "vehicle_detection",
    "video_capability",
    "video_qualities",
    "white_lamp_capability",
    "white_lamp_config",
    "white_lamp_status",
}

# Reads with an interval the SMART hub of the fixture answers, and the
# reads of the sub-GHz devices paired with it that every one of them sends.
SMART_HUB_SLOW_KEYS: Final = {
    "smart_alarm_config",
    "smart_alarm_types",
    "smart_auto_update",
    "smart_cloud",
    "smart_device_load",
    "smart_fw_download",
    "smart_latest_fw",
    "smart_led",
    "smart_time",
}
SUB_GHZ_KEYS: Final = {"smart_cloud", "smart_fw_download", "smart_latest_fw"}
SUB_GHZ_METHODS: Final = {
    "get_connect_cloud_state",
    "get_fw_download_state",
    "get_latest_fw",
}

# Methods no sub-GHz device is ever sent: the identity, the components and
# the lists, which its hub answers for it.
NEVER_TO_SUB_GHZ: Final = {
    "component_nego",
    "get_child_device_component_list",
    "get_child_device_list",
    "get_device_info",
}

# Synthetic sub-GHz devices in pairing mode, as their own identity describes
# them, for the scans of a hub to find.
OFFERED: Final = (
    {
        "device_id": "5A" * 20,
        "type": "SMART.TAPOSENSOR",
        "category": "subg.trigger.contact-sensor",
        "model": "T110",
        "nickname": b64encode(b"Shed door").decode(),
        "mac": "020000005A00",
        "hw_ver": "1.0",
        "fw_ver": "1.9.0 Build 240430 Rel.093217",
        "status": "online",
        "at_low_battery": False,
    },
    {
        "device_id": "5B" * 20,
        "type": "SMART.TAPOSWITCH",
        "category": "subg.plugswitch.switch",
        "model": "S210",
        "nickname": b64encode(b"Shed light").decode(),
        "mac": "020000005B00",
        "hw_ver": "1.0",
        "fw_ver": "1.9.0 Build 240626 Rel.180513",
        "status": "online",
    },
)

# Synthetic identifier of a device that is no child of the hub under test.
OTHER_ID: Final = "5D" * 20

# Answers of a camera hub about the cameras it lists apart, for the random
# histories of that list: in full, cut short by an element naming no camera,
# with a section that leaves the empty list out, without the section,
# refused with a code the client does not know, and refused as a method the
# hub does not have, which a hub that answered the list on the connection
# says for a while only.
APART_ANSWERS: Final = (
    "complete",
    "cut",
    "omitted",
    "missing",
    "failed",
    "refused",
)

# Outcomes of a read of the cameras listed apart, for the random histories of
# its refusal: answered in full, refused as a method the hub does not have,
# refused with a code the client does not know, not answered in time, and
# dropped before its turn came.
READ_OUTCOMES: Final = ("answered", "refused", "failed", "timeout", "dropped")

# Seconds in an hour, the time between two of the refreshes a test makes an
# hour apart.
HOUR: Final = 3600.0

# Firmware a camera hub moves to, then another one, and a component it may
# gain, any of which starts its reads over.
NEW_HUB_FIRMWARE: Final = "1.6.0 Build 260101 Rel.10000n"
OTHER_HUB_FIRMWARE: Final = "1.7.0 Build 260601 Rel.10000n"
EXTRA_COMPONENT: Final = "audioSourceCapability"

# Text longer than any a device takes, in a character that UTF-8 writes in
# two bytes, so that a cut counts characters and not bytes.
LONG_TEXT: Final = "é" * 300

# Components the synthetic devices in pairing mode negotiate.
OFFERED_COMPONENTS: Final = [
    {"id": "device", "ver_code": 2},
    {"id": "cloud_connect", "ver_code": 1},
    {"id": "battery_detect", "ver_code": 1},
]

# Start of the categories of the devices a hub of the SMART vocabulary lists
# that the client drives, every sub-GHz device, and a category of devices it
# leaves to the hub, for the hub machine to pair. Both are written here rather
# than read from the client, so that the machine checks the client against
# them.
DRIVEN_PREFIX: Final = "subg."
UNDRIVEN_CATEGORY: Final = "ir.remote"

# Size of the pages of trigger logs the hub machine reads, small enough to
# make its readers page back, the most entries a reader delivers at once and
# the age beyond which it passes an entry over.
MACHINE_PAGE: Final = 2
MACHINE_MAX_ENTRIES: Final = 50
MACHINE_STALE: Final = 120.0

# Complete child lists in a row a child must be missing from before its hub
# removes it, unless it was unpaired through the client.
REMOVAL_LISTS: Final = 3

# Seconds the hub machine may run, beyond the time limit of a single test:
# the nightly profile plays thousands of histories, each connecting a hub.
MACHINE_TIMEOUT: Final = 600

# Member of the identity of a camera hub that counts the cameras it pairs,
# which the client reads nothing from.
CHILD_NUM: Final = "child_num"

# Turns of the event loop a test lets run while it waits for a condition,
# far more than any sequence of requests of these tests takes.
TURNS: Final = 200

pytestmark = pytest.mark.usefixtures("no_retry_pause")


@pytest.fixture
def clock() -> Generator[list[float]]:
    """Return the time the device layer reads, as a list of one value to set."""
    now = [1000.0]
    with patch.object(device_module, "monotonic", lambda: now[0]):
        yield now


@pytest.fixture
def scan_pause(clock: list[float]) -> Generator[list[float]]:
    """Make the pauses of a pairing scan move the clock instead of waiting.

    The pauses are recorded in the list returned.
    """
    pauses: list[float] = []

    async def pause(seconds: float) -> None:
        """Let the time of a pause pass at once."""
        pauses.append(seconds)
        clock[0] += seconds

    with patch.object(device_module, "sleep", pause):
        yield pauses


@pytest.fixture
def connect(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> Callable[..., Any]:
    """Return a coroutine function that connects a device of the camera dialect.

    It takes a fixture name or a prepared FakeDevice and returns the wire fake
    and the connected device.
    """

    async def _connect(
        source: str | FakeDevice = "camera_c225",
    ) -> tuple[PassthroughWire, TapoKasaDevice]:
        """Connect a camera of a fixture or a prepared fake device."""
        wire = PassthroughWire(
            aioclient_mock,
            FakeDevice.load(source) if isinstance(source, str) else source,
        )
        return wire, await async_connect(session, wire.connection, wire.credentials)

    return _connect


@pytest.fixture
def connect_chime(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> Callable[..., Any]:
    """Return a coroutine function that connects a chime over KLAP."""

    async def _connect(
        fake: FakeDevice | None = None,
    ) -> tuple[KlapWire, TapoKasaDevice]:
        """Connect a chime of the default fixture or a prepared fake device."""
        wire = KlapWire(
            aioclient_mock, fake or FakeDevice.load("chime_d100c"), CHIME_CREDENTIALS
        )
        return wire, await async_connect(session, CHIME_CONNECTION, CHIME_CREDENTIALS)

    return _connect


async def attach(
    source: str | FakeDevice, **options: Any
) -> tuple[FakeTransport, TapoKasaDevice]:
    """Connect a fake device through a transport without cipher.

    The options go to async_connect. The transport is returned so that a test
    can break the requests that follow.
    """
    connection, transport = _wired(
        FakeDevice.load(source) if isinstance(source, str) else source
    )
    with patch.object(device_module, "create_transport", return_value=transport):
        device = await async_connect(
            Mock(spec=ClientSession), connection, CREDENTIALS, **options
        )
    return transport, device


def _wired(fake: FakeDevice) -> tuple[TapoKasaConnection, FakeTransport]:
    """Return the parameters of a connection to a fake device and its transport."""
    connection = TapoKasaConnection(
        host="192.0.2.30",
        port=443,
        encryption=TapoKasaEncryption.PASSTHROUGH,
        dialect=fake.dialect,
        https=True,
    )
    return connection, FakeTransport(fake, connection, CREDENTIALS)


async def _until(condition: Callable[[], bool]) -> None:
    """Let the event loop run until a condition holds, failing the test if it never does."""
    for _ in range(TURNS):
        if condition():
            return
        await asyncio.sleep(0)
    pytest.fail("The condition awaited never held")


async def _turns(count: int = 10) -> None:
    """Let the event loop run a few turns, for the tasks started to reach their wait."""
    for _ in range(count):
        await asyncio.sleep(0)


def _elapse(seconds: float) -> None:
    """Run the timers of the event loop that fall due within some seconds from now.

    The time limits of the queries run on such timers, which this moves
    forward instead of waiting for them.
    """
    loop = asyncio.get_running_loop()
    for handle in [*get_scheduled_timer_handles(loop)]:
        if not handle.cancelled() and handle.when() <= loop.time() + seconds:
            handle._run()
            handle.cancel()


def lost(count: int = DEFAULT_RETRIES + 1) -> list[Exception]:
    """Return lost exchanges, by default enough to use up every attempt of a query."""
    return [TapoKasaConnectionError() for _ in range(count)]


def _basic_info(fake: FakeDevice) -> JsonObject:
    """Return the identity object of a fake camera, to change it in place."""
    result = fake.responses["getDeviceInfo"]
    assert isinstance(result, dict)
    info: JsonObject = result["device_info"]["basic_info"]
    return info


def _entries(fake: FakeDevice, method: str, key: str) -> list[JsonObject]:
    """Return a list a fake hub serves, to change it in place."""
    result = fake.responses[method]
    assert isinstance(result, dict)
    entries: list[JsonObject] = result[key]
    return entries


def _listed(fake: FakeDevice) -> list[JsonObject]:
    """Return the child list a fake hub serves, to change it in place."""
    return _entries(fake, CHILD_LIST[fake.dialect], CHILD_LIST_KEY)


def _component_entries(fake: FakeDevice) -> list[JsonObject]:
    """Return the component list a fake hub serves, to change it in place."""
    return _entries(fake, COMPONENT_LIST[fake.dialect], COMPONENT_LIST_KEY)


def _entry(fake: FakeDevice, device_id: str) -> JsonObject:
    """Return the entry a fake hub lists a child with, to change it in place."""
    return next(entry for entry in _listed(fake) if entry["device_id"] == device_id)


async def _async_scan(hub: TapoKasaDevice) -> tuple[JsonObject, ...]:
    """Make a hub search for devices in pairing mode and return those it found."""
    return await hub.async_scan_children(await hub.async_start_scan())


def _child(hub: TapoKasaDevice, model: str) -> TapoKasaDevice:
    """Return the first child of a hub of a model."""
    return next(child for child in hub.children if child.info.model == model)


def _malformed_levels(caplog: pytest.LogCaptureFixture, member: str) -> list[int]:
    """Return the level of each record of an entry skipped for a malformed member."""
    return [
        record.levelno
        for record in caplog.records
        if record.getMessage() == MALFORMED.format(member)
    ]


def _list_state(hub: TapoKasaDevice) -> TapoKasaListState:
    """Return the state of the child list of a hub, which every hub has."""
    assert (state := hub.list_state) is not None
    return state


def _ids(devices: Iterable[TapoKasaDevice]) -> list[str]:
    """Return the identifiers of devices, in order."""
    return [device.info.device_id for device in devices]


def _methods(fake: FakeDevice) -> list[str]:
    """Return the methods a fake device ran, in order."""
    return [call.method for call in fake.calls]


def _sent(transport: FakeTransport, method: str, start: int = 0) -> list[int]:
    """Return the positions of the requests that carried a method, from a position."""
    return [
        index
        for index, request in enumerate(transport.sent)
        if index >= start and f'"{method}"' in dumps(request)
    ]


def _reads(fake: FakeDevice, method: str) -> int:
    """Return how many times a fake hub was asked for the first page of a list."""
    return sum(
        '"start_index": 0' in dumps(call.params) for call in fake.requests(method)
    )


def _names_no_lens(params: JsonObject) -> bool:
    """Tell whether the parameters of a read name no lens."""
    return all("chn_id" not in selector for selector in params.values())


def _dotted(value: object) -> list[str]:
    """Return every member name starting with a dot found at any depth."""
    if isinstance(value, list):
        return [name for item in value for name in _dotted(item)]
    if not isinstance(value, dict):
        return []
    return [name for name in value if name.startswith(".")] + [
        name for item in value.values() for name in _dotted(item)
    ]


def _offered(index: int) -> FakeDevice:
    """Return a synthetic sub-GHz device in pairing mode."""
    return FakeDevice(
        TapoKasaDialect.SMART,
        {
            "get_device_info": dict(OFFERED[index]),
            "component_nego": {"component_list": deepcopy(OFFERED_COMPONENTS)},
        },
    )


async def _until_given_up(
    device: TapoKasaDevice,
    clock: list[float],
    key: str,
    refusals: int = 10,
    wanted: Iterable[Any] | None = None,
) -> None:
    """Refresh a device until one of its reads was refused a number of times.

    The clock moves to the end of each hold, and the refreshes want the
    reads given, all of them by default.
    """
    while (backoff := device.backoff.get(key)) is None or backoff.failures < refusals:
        clock[0] += 0 if backoff is None else backoff.retry_in
        await device.async_refresh(None if wanted is None else set(wanted))


# Properties of the helpers that read what devices answer.


@given(JSON_VALUES | st.lists(JSON_VALUES | COMPONENT_ENTRIES, max_size=6))
@example([{"name": "ptz", "version": 1}, {"id": "led", "ver_code": 2}])
@example([{"name": "ptz", "version": True}, {"id": 7, "ver_code": 1}])
def test_components_of_any_value(value: object) -> None:
    """Test that any value gives the components its entries of either shape name."""
    components = device_module._components(value)

    named = {
        name
        for item in (value if isinstance(value, list) else ())
        if isinstance(item, dict)
        for name, version in (
            (item.get("name"), item.get("version")),
            (item.get("id"), item.get("ver_code")),
        )
        if isinstance(name, str) and type(version) is int
    }
    assert set(components) == named
    assert all(type(version) is int for version in components.values())


@given(ANSWERS)
@example({"image": {"switch_chn": {"2": {".x": 1, "ldc": "on"}, "1": {"ldc": "off"}}}})
@example({"switch_chn": {}, "switch": {"ldc": "on"}})
def test_normalising_any_answer_is_idempotent(value: object) -> None:
    """Test that a tidied answer is left as it is and holds no meta member."""
    once = device_module._normalise(value)

    assert device_module._normalise(once) == once
    assert not _dotted(once)


@given(BASE64_TEXTS)
@example("not base64!")
@example(b64encode("Entrée".encode()).decode())
def test_decoding_any_text(text: str) -> None:
    """Test that a text is decoded only when it is Base64 of UTF-8."""
    decoded = decode_text(text)

    assert decoded == text or b64encode(decoded.encode()).decode() == text


@given(st.binary(max_size=30))
@example("Chambre é".encode()[:-1])
def test_decoding_any_name(raw: bytes) -> None:
    """Test that a name in Base64 is decoded whatever its bytes, bad ones replaced."""
    assert device_module._decode_name(b64encode(raw).decode()) == raw.decode(
        errors="replace"
    )


@given(MAC_OCTETS, MAC_SEPARATORS, st.booleans())
@example([2, 0, 0, 0, 0xC2, 0x25], "-", True)
def test_mac_of_any_writing(octets: list[int], separator: str, upper: bool) -> None:
    """Test that a MAC address reads the same whatever its separators and case."""
    text = separator.join(f"{octet:02x}" for octet in octets)

    mac = device_module._mac(text.upper() if upper else text)

    assert mac == ":".join(f"{octet:02x}" for octet in octets)
    assert device_module._mac(mac) == mac


@given(JSON_VALUES)
@example("02:00:00")
def test_mac_of_any_value(value: object) -> None:
    """Test that any value gives a usable MAC address or an empty text."""
    mac = device_module._mac(value)

    assert mac == "" or (len(mac) == 17 and device_module._mac(mac) == mac)


@given(st.dictionaries(st.sampled_from(["online", "status", "other"]), JSON_VALUES))
@example({"online": False, "status": "online"})
@example({"online": "false", "status": "offline"})
@example({"status": "unknown"})
def test_reachability_of_any_entry(entry: JsonObject) -> None:
    """Test that an entry is out of reach only when its members say so."""
    reachable = device_module._reachable(entry)

    if isinstance(online := entry.get("online"), bool):
        assert reachable is online
    else:
        assert reachable is (entry.get("status") != "offline")


@given(st.integers(0, 40))
def test_hold_of_any_refusal_count(failures: int) -> None:
    """Test that the hold of a read grows with its refusals, up to a day."""
    hold = device_module._hold(failures)

    assert 0 <= hold <= 86400
    assert device_module._hold(failures + 1) >= hold
    assert (hold >= 3600) is (failures >= 10)


@given(st.text(max_size=20), st.sampled_from(TapoKasaDialect))
@example("SMART.TAPOHUB", TapoKasaDialect.SMART)
@example("SMART.KASAHUB", TapoKasaDialect.CAMERA)
def test_kind_of_any_family(family: str, dialect: TapoKasaDialect) -> None:
    """Test that a family gives a kind of its dialect, or is refused in SMART only."""
    try:
        kind = device_kind(family, dialect)
    except TapoKasaUnsupportedError:
        assert dialect is TapoKasaDialect.SMART
        return

    assert (kind is TapoKasaDeviceKind.HUB) is family.upper().endswith("HUB")
    assert kind in (
        {TapoKasaDeviceKind.HUB, TapoKasaDeviceKind.CHIME}
        if dialect is TapoKasaDialect.SMART
        else {
            TapoKasaDeviceKind.HUB,
            TapoKasaDeviceKind.DOORBELL,
            TapoKasaDeviceKind.CAMERA,
        }
    )


@pytest.mark.parametrize(
    ("family", "dialect", "kind"),
    [
        ("SMART.TAPOHUB", TapoKasaDialect.SMART, TapoKasaDeviceKind.HUB),
        ("SMART.KASAHUB", TapoKasaDialect.SMART, TapoKasaDeviceKind.HUB),
        ("SMART.TAPOHUB", TapoKasaDialect.CAMERA, TapoKasaDeviceKind.HUB),
        ("SMART.TAPOCHIME", TapoKasaDialect.SMART, TapoKasaDeviceKind.CHIME),
        ("SMART.IPCAMERA", TapoKasaDialect.CAMERA, TapoKasaDeviceKind.CAMERA),
        ("SMART.TAPODOORBELL", TapoKasaDialect.CAMERA, TapoKasaDeviceKind.DOORBELL),
        ("SMART.TAPOROBOVAC", TapoKasaDialect.SMART, None),
        ("SMART.TAPOPLUG", TapoKasaDialect.SMART, None),
        ("SMART.TAPOSENSOR", TapoKasaDialect.SMART, None),
    ],
)
def test_kind_of_announced_family(
    family: str, dialect: TapoKasaDialect, kind: TapoKasaDeviceKind | None
) -> None:
    """Test the kind of each family a device announces, None for one refused.

    Hubs and chimes are driven whatever their login scheme; a vacuum, a plug
    or a sub-GHz device reached directly is turned down from its family.
    """
    if kind is None:
        with pytest.raises(TapoKasaUnsupportedError):
            device_kind(family, dialect)
    else:
        assert device_kind(family, dialect) is kind


@given(
    st.dictionaries(st.sampled_from(["category", "type", "device_type"]), JSON_VALUES)
)
@example({"category": "camera", "device_type": "SMART.TAPODOORBELL"})
@example({"category": "subg.trigger.button"})
@example({"category": "ir.remote"})
def test_kind_of_any_listed_device(entry: JsonObject) -> None:
    """Test that a listed device is driven only with a category the client knows."""
    for dialect in TapoKasaDialect:
        kind = device_module._child_kind(entry, dialect)
        category = entry.get("category")
        if kind is None:
            continue
        assert isinstance(category, str)
        if category in CAMERA_CATEGORIES:
            assert dialect is TapoKasaDialect.CAMERA
            assert kind not in SUB_GHZ_KINDS
        else:
            assert kind in SUB_GHZ_KINDS


@given(JSON_VALUES)
@example({"system": {"chn_info": [{"chn_info_1": {"chn_id": 1}}, {"chn_id": 2}]}})
def test_lenses_of_any_answer(value: object) -> None:
    """Test that any answer gives a tuple of integer lens numbers."""
    lenses = device_module._lenses(device_module.as_object(value))

    assert all(type(lens) is int for lens in lenses)


# A device of the camera dialect reached directly.


async def test_connect_camera(connect: Callable[..., Any]) -> None:
    """Test the identity negotiated with a camera in a single request."""
    wire, device = await connect()

    info = device.info
    assert info.device_id == _basic_info(wire.device)["dev_id"]
    assert info.mac == "02:00:00:00:c2:25"
    assert info.model == "C225"
    assert info.name == "Living room camera"
    assert info.device_type == "SMART.IPCAMERA"
    assert info.kind is TapoKasaDeviceKind.CAMERA
    assert info.dialect is TapoKasaDialect.CAMERA
    assert info.hw_version == "2.0"
    assert info.sw_version == "1.0.11 Build 231019 Rel.42741n"
    assert info.parent_id is None
    assert info.category is None
    assert info.battery_powered is False
    assert info.components["ptz"] == 1
    assert info.components["video"] == 3
    assert len(info.components) == 53
    assert device.children == ()
    assert device.changes == TapoKasaChildChanges()
    assert device.lenses == ()
    assert device.online is True
    assert device.entry is None
    assert device.list_state is None
    assert device.backoff == {}
    assert device.connection is wire.connection
    assert device.protocol.transport.media_hash is not None
    assert wire.granted == 1
    assert len(wire.requests) == 1
    assert _methods(wire.device) == NEGOTIATION
    # The identity negotiated is in the snapshot before any refresh.
    assert set(device.snapshot.values) == {"device_info"}
    assert device.snapshot.info is device.info


@pytest.mark.parametrize(
    ("device_type", "kind"),
    [
        ("SMART.IPCAMERA", TapoKasaDeviceKind.CAMERA),
        ("SMART.TAPODOORBELL", TapoKasaDeviceKind.DOORBELL),
        ("smart.tapodoorbell", TapoKasaDeviceKind.DOORBELL),
        ("SMART.TAPOHUB", TapoKasaDeviceKind.HUB),
        ("SMART.SOMETHINGNEW", TapoKasaDeviceKind.CAMERA),
        ("", TapoKasaDeviceKind.CAMERA),
        (None, TapoKasaDeviceKind.CAMERA),
    ],
)
async def test_kind_follows_the_family(
    connect: Callable[..., Any], device_type: str | None, kind: TapoKasaDeviceKind
) -> None:
    """Test the kind of device derived from the family it announces."""
    fake = FakeDevice.load("camera_c225")
    _basic_info(fake)["device_type"] = device_type

    _, device = await connect(fake)

    assert device.info.kind is kind
    assert device.info.device_type == (device_type or "")


@pytest.mark.parametrize(
    ("changes", "components", "battery_powered"),
    [
        ({}, "ptz", False),
        ({}, "battery", True),
        ({}, "battery_detect", True),
        ({"power": "BATTERY"}, "ptz", True),
        ({"power": "battery"}, "ptz", True),
        ({"power": "MAINS"}, "ptz", False),
        ({"battery_percent": 80}, "ptz", True),
        ({"battery_percentage": 80}, "ptz", True),
        ({"at_low_battery": False}, "ptz", True),
        ({"battery_percent": 90, "power_mode": "W-ALWAYS-ON"}, "battery", False),
        ({"battery_percent": 90, "power_mode": "WIRED_ALWAYS_ON"}, "battery", False),
        ({"battery_percent": 90, "power_mode": "wired_always_on"}, "battery", False),
        ({"power": "ALWAYS_ON", "battery_percent": 90}, "battery", False),
        ({"power": "BATTERY", "power_mode": "W-ALWAYS-ON"}, "ptz", False),
        ({"power": "BATTERY", "power_mode": "BATTERY"}, "battery", True),
        ({"battery_percent": 90, "power_mode": 7}, "ptz", True),
        ({"battery_percent": 90, "power_mode": "SOLAR"}, "battery", True),
    ],
)
async def test_battery_detection(
    connect: Callable[..., Any],
    changes: JsonObject,
    components: str,
    battery_powered: bool,
) -> None:
    """Test the signs by which a battery powered device is recognised.

    A device kept awake on its wiring, as a power member tells in either of
    the forms hybrid doorbells write, is not battery powered, whatever
    battery it reports.
    """
    fake = FakeDevice.load("camera_c225")
    _basic_info(fake).update(changes)
    fake.set(
        "getAppComponentList",
        {
            "app_component": {
                "app_component_list": [
                    {"name": components, "version": 3},
                    {"name": "broken", "version": "1"},
                    {"id": "foreign", "ver_code": 1},
                    {"id": "unversioned"},
                    "noise",
                ]
            }
        },
    )

    _, device = await connect(fake)

    assert device.info.battery_powered is battery_powered
    assert device.info.components == {components: 3, "foreign": 1}


@pytest.mark.parametrize(
    ("changes", "name", "mac"),
    [
        ({"device_alias": "Séjour", "mac": "02:00:00:AA:BB:CC"}, "Séjour", None),
        ({"device_alias": "", "mac": "020000AABBCC"}, "C225", None),
        ({"device_alias": None, "alias": "Porch"}, "Porch", "02:00:00:00:c2:25"),
        ({"device_alias": 7, "mac": "02-00-00"}, "C225", ""),
        ({"mac": None}, "Living room camera", ""),
        ({"mac": "02-00-00-AA-BB-CC-DD"}, "Living room camera", ""),
        ({"mac": "02-00-00-ZZ-BB-CC"}, "Living room camera", ""),
    ],
)
async def test_identity_is_tolerant(
    connect: Callable[..., Any], changes: JsonObject, name: str, mac: str | None
) -> None:
    """Test the name and the MAC address taken from unusual identities."""
    fake = FakeDevice.load("camera_c225")
    _basic_info(fake).update(changes)

    _, device = await connect(fake)

    assert device.info.name == name
    assert device.info.mac == ("02:00:00:aa:bb:cc" if mac is None else mac)


async def test_identity_without_optional_members(connect: Callable[..., Any]) -> None:
    """Test that only the identifier is required of an identity."""
    fake = FakeDevice.load("camera_c225")
    fake.set("getDeviceInfo", {"device_info": {"basic_info": {"dev_id": "0A" * 20}}})

    _, device = await connect(fake)

    info = device.info
    assert (info.device_id, info.model, info.name, info.mac) == ("0A" * 20, "", "", "")
    assert (info.hw_version, info.sw_version, info.device_type) == (None, None, "")


@pytest.mark.parametrize(
    "result",
    [
        {"device_info": {"basic_info": {"device_model": "C225"}}},
        {"device_info": {"basic_info": {"dev_id": ""}}},
        {"device_info": {"basic_info": {"dev_id": 12}}},
        {"device_info": {"basic_info": "none"}},
        {"device_info": []},
        {},
    ],
)
async def test_identity_without_identifier(
    connect: Callable[..., Any], result: JsonObject
) -> None:
    """Test that a device which does not tell its identifier is not connected."""
    fake = FakeDevice.load("camera_c225")
    fake.set("getDeviceInfo", result)

    with pytest.raises(TapoKasaResponseError):
        await connect(fake)


@pytest.mark.parametrize("method", ["getDeviceInfo", "getAppComponentList"])
async def test_connect_requires_identity_and_components(
    connect: Callable[..., Any], method: str
) -> None:
    """Test that a refused identity or component read fails the connection."""
    fake = FakeDevice.load("camera_c225")
    fake.set(method, -40101)

    with pytest.raises(TapoKasaDeviceError) as error:
        await connect(fake)

    assert type(error.value) is TapoKasaDeviceError
    assert (error.value.code, error.value.method) == (-40101, method)


@pytest.mark.parametrize(
    ("source", "method", "code", "error"),
    [
        pytest.param(
            "camera_c225", "getDeviceInfo", -40101, TapoKasaDeviceError, id="identity"
        ),
        pytest.param(
            "hub_h100",
            "get_child_device_list",
            1111,
            TapoKasaAuthError,
            id="child_list",
        ),
        pytest.param(
            "hub_h100",
            "get_child_device_component_list",
            -1501,
            TapoKasaAuthError,
            id="child_components",
        ),
    ],
)
async def test_connect_failure_closes_the_transport(
    source: str, method: str, code: int, error: type[Exception]
) -> None:
    """Test that a device that cannot be opened has its transport closed.

    The negotiation, or the child list of a hub, raises before the device
    exists, and nothing else would ever close the transport it opened.
    """
    (fake := FakeDevice.load(source)).set(method, code)
    connection, transport = _wired(fake)

    with (
        patch.object(device_module, "create_transport", return_value=transport),
        pytest.raises(error),
    ):
        await async_connect(Mock(spec=ClientSession), connection, CREDENTIALS)

    assert transport.closes == 1


async def test_connect_reports_refused_credentials(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> None:
    """Test that the login failure of the transport reaches the caller."""
    wire = PassthroughWire(aioclient_mock, FakeDevice.load("camera_c225"))

    with pytest.raises(TapoKasaAuthError):
        await async_connect(
            session,
            wire.connection,
            TapoKasaCredentials(username="admin", password="Another-Passw0rd"),
        )

    assert not wire.requests


async def test_connect_reports_unreachable_device(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> None:
    """Test that a device which cannot be reached fails the connection."""
    wire = PassthroughWire(aioclient_mock, FakeDevice.load("camera_c225"))
    wire.fail_login(*[TapoKasaConnectionError()] * 4)

    with pytest.raises(TapoKasaConnectionError):
        await async_connect(session, wire.connection, wire.credentials)


async def test_connect_without_retries(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> None:
    """Test that a connection without retries presents the credentials once."""
    wire = PassthroughWire(aioclient_mock, FakeDevice.load("camera_c225"))
    wire.fail_login(TapoKasaConnectionError())

    with pytest.raises(TapoKasaConnectionError):
        await async_connect(session, wire.connection, wire.credentials, retries=0)

    device = await async_connect(session, wire.connection, wire.credentials, retries=0)
    assert device.info.model == "C225"


@pytest.mark.parametrize(
    ("lenses", "expected"),
    [
        (UNSUPPORTED, ()),
        ({"system": {"chn_info": [{"chn_id": 1}, {"chn_id": 2}]}}, (1, 2)),
        (
            {
                "system": {
                    "chn_info": [
                        {"chn_info_1": {"chn_id": 1, "chn_alias": "Wide"}},
                        {"chn_info_2": {"chn_id": 2, "chn_alias": "Tele"}},
                    ]
                }
            },
            (1, 2),
        ),
        ({"system": {"chn_info": [{"chn_id": 1}]}}, (1,)),
        ({"system": {"chn_info": [{"chn_id": "1"}, "noise", {"chn_id": 3}]}}, (3,)),
        ({"system": {"chn_info": {"chn_id": 1}}}, ()),
        ({"system": "none"}, ()),
        ({}, ()),
    ],
)
async def test_lenses_negotiated(
    connect: Callable[..., Any], lenses: JsonObject | int, expected: tuple[int, ...]
) -> None:
    """Test the lens numbers read from the lens list of a camera."""
    fake = FakeDevice.load("camera_c225")
    fake.set("getAllChnInfo", lenses)

    _, device = await connect(fake)

    assert device.lenses == expected


async def test_camera_does_not_list_children(connect: Callable[..., Any]) -> None:
    """Test that only a hub gets children, whatever a camera answers."""
    hub = FakeDevice.load("hub_h200")
    fake = FakeDevice.load("camera_c225")
    for method in ("getChildDeviceList", "getChildDeviceComponentList"):
        fake.set(method, hub.responses[method])

    _, device = await connect(fake)
    await device.async_refresh()

    assert device.info.kind is TapoKasaDeviceKind.CAMERA
    assert device.children == ()
    assert device.list_state is None
    assert not fake.requests("getChildDeviceList")
    assert not fake.requests("getChildDeviceComponentList")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (b64encode("Entrée".encode()).decode(), "Entrée"),
        ("Plain name", "Plain name"),
        ("Q2Fm", "Caf"),
        (b64encode(b"\xff\xfe\xfd").decode(), "//79"),
        ("", ""),
    ],
)
def test_decode_text(text: str, expected: str) -> None:
    """Test that a text in Base64 of UTF-8 is decoded and any other kept."""
    assert decode_text(text) == expected


async def test_refresh_camera(connect: Callable[..., Any]) -> None:
    """Test the snapshot of a camera: every answered read, and only those."""
    wire, device = await connect()
    fake = wire.device
    fake.calls.clear()

    snapshot = await device.async_refresh()

    assert snapshot.info is device.info
    assert set(snapshot.values) == CAMERA_KEYS
    assert snapshot.get(LED, "led", "config", "enabled") == "on"
    assert snapshot.get(CLOCK, "system", "clock_status", "seconds_from_1970") == (
        1766239255
    )
    assert snapshot.get(CONNECTION, "rssiValue") == -57
    assert snapshot.get(PRESETS, "preset", "preset", "name") == ["Front door", "Window"]
    assert snapshot.get(ALERT_CONFIG, "msg_alarm", "capability") is not None
    assert set(snapshot.get(ALERT_CONFIG_BASIC, "msg_alarm")) == {
        "chn1_msg_alarm_info",
        "usr_def_audio",
    }
    assert snapshot.get(LAST_ALARM) == {
        "system": {
            "last_alarm_info": {
                "last_alarm_type": "motion",
                "last_alarm_time": "1766150000",
            }
        }
    }
    assert set(snapshot.get(ALARM_INFO)) == {"msg_alarm"}
    assert snapshot.get(ALARM_INFO, "msg_alarm", "chn1_msg_alarm_info", "enabled") == (
        "off"
    )
    assert snapshot.get(QUICK_RESPONSES) is None
    assert snapshot.get(ALARM_CONFIG) is None
    assert snapshot.get(LENSES) is None
    # Two reads share each of two wire methods, which takes a second request.
    assert len(wire.requests) == 3
    assert len(fake.calls) == len({id(call) for call in fake.calls})
    asked = _methods(fake)
    assert sorted(asked) == sorted(
        query.method
        for query in CAMERA_QUERIES
        if (query.kinds is None or "camera" in query.kinds)
        and query.component in (None, *device.info.components)
    )
    assert "getAppComponentList" not in asked
    assert "getSirenConfig" not in asked
    assert "getChildDeviceList" not in asked
    assert all(_names_no_lens(call.params) for call in fake.calls)


async def test_refresh_sends_the_catalogue_parameters(
    connect: Callable[..., Any],
) -> None:
    """Test that a single-lens camera is asked exactly what the catalogue says."""
    wire, device = await connect()
    wire.device.calls.clear()

    await device.async_refresh()

    by_key = {query.key: query for query in CAMERA_QUERIES}
    assert wire.device.requests("getLedStatus")[0].params == LED.params
    assert [call.params for call in wire.device.requests("getLastAlarmInfo")] == [
        ALARM_INFO.params,
        LAST_ALARM.params,
    ]
    assert wire.device.requests("getLdc")[0].params == by_key["image"].params


async def test_refresh_skips_what_does_not_apply(connect: Callable[..., Any]) -> None:
    """Test that reads gated by a component the device lacks are not sent."""
    wire, device = await connect("camera_c100")
    wire.device.calls.clear()

    snapshot = await device.async_refresh()

    asked = set(_methods(wire.device))
    assert "getPresetConfig" not in asked
    assert "getTargetTrackConfig" not in asked
    assert "getVehicleDetectionConfig" not in asked
    assert "getLinecrossingDetectionConfig" not in asked
    assert {"getTamperDetectionConfig", "getWhitelampStatus", "getBCDConfig"} <= asked
    assert snapshot.get(PRESETS) is None
    assert snapshot.get(TAMPER_DETECTION, "tamper_detection", "tamper_det") == {
        "enabled": "off",
        "sensitivity": "medium",
        "digital_sensitivity": "50",
    }


async def test_refresh_drops_meta_members(connect: Callable[..., Any]) -> None:
    """Test that the dot-prefixed members of older firmware are left out."""
    wire, device = await connect("camera_c100")

    snapshot = await device.async_refresh()

    assert _dotted(wire.device.responses)
    assert not _dotted(dict(snapshot.values))
    assert snapshot.get(LED, "led", "config") == {"enabled": "on"}
    assert snapshot.get(ALARM_INFO, "msg_alarm", "chn1_msg_alarm_info") == {
        "enabled": "off",
        "alarm_type": "0",
        "light_type": "1",
        "alarm_mode": ["sound", "light"],
    }
    assert snapshot.get(ALERT_CONFIG) is None
    assert (
        snapshot.get(LAST_ALARM, "system", "last_alarm_info", "last_alarm_time") == ""
    )
    assert device.info.sw_version == "1.3.14 Build 240513 Rel.43631n"
    assert device.info.components["personDetection"] == 2


async def test_refresh_doorbell(connect: Callable[..., Any]) -> None:
    """Test the snapshot of a doorbell, with the reads only a doorbell answers.

    The messages it can play are asked for by the table that lists them.
    """
    wire, device = await connect("doorbell_d225")

    snapshot = await device.async_refresh()

    assert device.info.kind is TapoKasaDeviceKind.DOORBELL
    assert device.info.model == "D225"
    assert snapshot.get(LED, "led", "config", "enabled") == "auto"
    assert [
        next(iter(item.values()))["name"]
        for item in snapshot.get(QUICK_RESPONSES, "quick_response", "quick_resp_audio")
    ] == ["Please wait", "Leave it at the door", "No thanks"]
    assert snapshot.get(NIGHT_VISION, "image", "switch", "night_vision_mode") == (
        "dbl_night_vision"
    )
    assert snapshot.get(PRESETS) is None
    assert [call.params for call in wire.device.requests("getQuickRespList")] == [
        {"quick_response": {"table": ["quick_resp_audio"]}}
    ]


@pytest.mark.parametrize("power_mode", ["W-ALWAYS-ON", "WIRED_ALWAYS_ON"])
async def test_hybrid_doorbell_on_its_wiring(
    connect: Callable[..., Any], power_mode: str
) -> None:
    """Test a hybrid doorbell kept awake on its wiring, with its battery.

    It streams like a mains powered doorbell and still reports the level of
    its battery. Its power source follows each read of its identity.
    """
    fake = FakeDevice.load("doorbell_d225")
    components = fake.responses["getAppComponentList"]
    assert isinstance(components, dict)
    components["app_component"]["app_component_list"].append(
        {"name": "battery", "version": 3}
    )
    _basic_info(fake).update({"battery_percent": 90, "power_mode": power_mode})
    _, device = await connect(fake)

    snapshot = await device.async_refresh()

    assert device.info.battery_powered is False
    assert device.info.streams is True
    assert snapshot.get(
        DEVICE_INFO, "device_info", "basic_info", "battery_percent"
    ) == (90)

    _basic_info(fake).pop("power_mode")
    await device.async_refresh()

    assert device.info.battery_powered is True
    assert device.info.streams is False


@pytest.mark.parametrize(
    "first",
    [{"quick_response": {}}, {}, UNSUPPORTED],
    ids=["empty_section", "empty", "refused"],
)
async def test_quick_responses_in_their_other_form(
    clock: list[float], first: FakeResult
) -> None:
    """Test a doorbell that refuses the table of its messages or answers it with nothing.

    An answer with nothing counts as a refusal: the read goes in its bare
    form once its hold has passed and keeps it once answered, even when
    asked at once. A new firmware starts the read over from the table.
    """
    fake = FakeDevice.load("doorbell_d225")
    messages = fake.responses["getQuickRespList"]
    assert isinstance(messages, dict)
    table, bare = QUICK_RESPONSES.params, QUICK_RESPONSES.fallback_params
    fake.set("getQuickRespList", FakeSelection((table, first), (bare, messages)))
    _, device = await attach(fake)

    assert (await device.async_refresh()).get(QUICK_RESPONSES) is None
    assert "quick_responses" in device.backoff
    clock[0] += 30
    snapshot = await device.async_refresh()

    assert [
        next(iter(item.values()))["name"]
        for item in snapshot.get(QUICK_RESPONSES, "quick_response", "quick_resp_audio")
    ] == ["Please wait", "Leave it at the door", "No thanks"]
    assert "quick_responses" not in device.backoff
    await device.async_refresh()
    await device.async_read_now(QUICK_RESPONSES)
    assert [call.params for call in fake.requests("getQuickRespList")] == [
        table,
        bare,
        bare,
        bare,
    ]

    _basic_info(fake)["sw_version"] = "1.2.0 Build 250101 Rel.10101n"
    await device.async_refresh()
    await device.async_refresh()

    assert [call.params for call in fake.requests("getQuickRespList")][-2:] == [
        bare,
        table,
    ]
    assert device.snapshot.get(QUICK_RESPONSES) == snapshot.get(QUICK_RESPONSES)


async def test_quick_responses_refused_in_both_forms(clock: list[float]) -> None:
    """Test that a read refused in both forms goes in each in turn, keeping its result."""
    fake = FakeDevice.load("doorbell_d225")
    messages = fake.responses["getQuickRespList"]
    fake.set("getQuickRespList", [messages, UNSUPPORTED])
    _, device = await attach(fake)
    await device.async_refresh()

    for _ in range(3):
        clock[0] += 3600
        assert device.snapshot.get(QUICK_RESPONSES) == messages
        await device.async_refresh()

    assert [call.params for call in fake.requests("getQuickRespList")] == [
        QUICK_RESPONSES.params,
        QUICK_RESPONSES.params,
        QUICK_RESPONSES.fallback_params,
        QUICK_RESPONSES.params,
    ]


async def test_refresh_updates_the_identity(connect: Callable[..., Any]) -> None:
    """Test that a refresh brings the facts of the identity up to date.

    The identifier and the kind stay what the negotiation found.
    """
    wire, device = await connect()
    before = device.info
    _basic_info(wire.device).update(
        device_alias="Renamed camera",
        sw_version="1.0.12 Build 240101 Rel.1n",
        dev_id="FF" * 20,
        device_type="SMART.TAPODOORBELL",
        power="BATTERY",
    )

    snapshot = await device.async_refresh()

    assert snapshot.info is device.info
    assert device.info is not before
    assert device.info.name == "Renamed camera"
    assert device.info.sw_version == "1.0.12 Build 240101 Rel.1n"
    assert device.info.device_type == "SMART.TAPODOORBELL"
    assert device.info.battery_powered is True
    assert device.info.device_id == before.device_id
    assert device.info.kind is TapoKasaDeviceKind.CAMERA
    assert device.info.components is before.components


async def test_refresh_fails_without_identity(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test that a refused identity read fails the refresh, each time anew."""
    wire, device = await connect()
    wire.device.set("getDeviceInfo", -40101)
    wire.device.set("getLedStatus", UNSUPPORTED)

    for _ in range(12):
        with pytest.raises(TapoKasaDeviceError) as error:
            await device.async_refresh()
        assert (error.value.code, error.value.method) == (-40101, "getDeviceInfo")

    # Nothing was counted against the other reads meanwhile.
    assert len(wire.device.requests("getLedStatus")) == 12
    assert len(wire.device.requests("getDeviceInfo")) == 13
    assert device.backoff == {}


async def test_refresh_fails_with_the_query(connect: Callable[..., Any]) -> None:
    """Test that a failure of the query as a whole fails the refresh."""
    wire, device = await connect()
    wire.fail(*lost())

    with pytest.raises(TapoKasaConnectionError):
        await device.async_refresh()

    assert set((await device.async_refresh()).values) == CAMERA_KEYS


async def test_refused_read_is_held_back(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test the growing pause of a read the device keeps refusing."""
    wire, device = await connect()
    fake = wire.device
    fake.set("getLedStatus", UNSUPPORTED)
    sent: list[int] = []
    holds: list[TapoKasaBackoff] = []

    for moment in (0, 29, 30, 31, 89, 90, 179, 180):
        clock[0] = 1000.0 + moment
        snapshot = await device.async_refresh()
        sent.append(len(fake.requests("getLedStatus")))
        holds.append(device.backoff["led"])
        assert snapshot.get(LED) is None
        assert set(snapshot.values) == CAMERA_KEYS - {"led"}

    # Sent at 0, held 30 s, sent at 30, held 60 s, sent at 90, held 90 s.
    assert sent == [1, 1, 2, 2, 2, 3, 3, 4]
    assert holds == [
        TapoKasaBackoff(failures=1, retry_in=30.0),
        TapoKasaBackoff(failures=1, retry_in=1.0),
        TapoKasaBackoff(failures=2, retry_in=60.0),
        TapoKasaBackoff(failures=2, retry_in=59.0),
        TapoKasaBackoff(failures=2, retry_in=1.0),
        TapoKasaBackoff(failures=3, retry_in=90.0),
        TapoKasaBackoff(failures=3, retry_in=1.0),
        TapoKasaBackoff(failures=4, retry_in=120.0),
    ]
    clock[0] += 1000
    assert device.backoff["led"] == TapoKasaBackoff(failures=4, retry_in=0.0)


async def test_refused_read_keeps_its_last_answer(
    connect: Callable[..., Any], clock: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a refused read keeps its answer until it is given up.

    Every other read of the snapshot stays as it was.
    """
    wire, device = await connect()
    fake = wire.device
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    first = await device.async_refresh()
    fake.set("getLedStatus", UNSUPPORTED)

    for count in range(1, 10):
        snapshot = await device.async_refresh()
        assert snapshot.get(LED) == first.get(LED)
        assert device.backoff["led"].failures == count
        clock[0] += device.backoff["led"].retry_in
    assert "given up" not in caplog.text

    snapshot = await device.async_refresh()

    assert "Read of led given up after 10 refusals" in caplog.text
    assert snapshot.get(LED) is None
    assert dict(snapshot.values) == {
        key: value for key, value in first.values.items() if key != "led"
    }


async def test_answered_read_is_no_longer_held(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test that an answer clears the refusals counted against a read."""
    wire, device = await connect()
    fake = wire.device
    fake.set("getLedStatus", [UNSUPPORTED, UNSUPPORTED, {"led": {}}, UNSUPPORTED])

    await device.async_refresh()
    clock[0] += 30
    await device.async_refresh()
    clock[0] += 60
    assert (await device.async_refresh()).get(LED) == {"led": {}}
    assert "led" not in device.backoff
    assert (await device.async_refresh()).get(LED) == {"led": {}}
    clock[0] += 29
    await device.async_refresh()
    assert len(fake.requests("getLedStatus")) == 4
    clock[0] += 1
    await device.async_refresh()

    assert len(fake.requests("getLedStatus")) == 5


async def test_given_up_read_is_tried_again(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test that a given up read is tried after an hour, then ever less often.

    The hold doubles at each new refusal up to a day, and an answer brings
    the read back to every refresh.
    """
    wire, device = await connect()
    fake = wire.device
    fake.set("getLedStatus", UNSUPPORTED)
    await _until_given_up(device, clock, "led")
    holds: list[float] = []

    for _ in range(7):
        holds.append(retry := device.backoff["led"].retry_in)
        clock[0] += retry - 1
        sent = len(fake.requests("getLedStatus"))
        await device.async_refresh()
        assert len(fake.requests("getLedStatus")) == sent
        clock[0] += 1
        await device.async_refresh()
        assert len(fake.requests("getLedStatus")) == sent + 1

    assert holds == [3600, 7200, 14400, 28800, 57600, 86400, 86400]
    fake.set("getLedStatus", {"led": {"config": {"enabled": "off"}}})
    clock[0] += 86400
    snapshot = await device.async_refresh()
    assert snapshot.get(LED, "led", "config", "enabled") == "off"
    assert "led" not in device.backoff
    await device.async_refresh()
    assert len(fake.requests("getLedStatus")) == 19


async def test_new_firmware_starts_the_reads_over(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test that a new firmware version clears the refusals of every read."""
    wire, device = await connect()
    fake = wire.device
    fake.set("getLedStatus", UNSUPPORTED)
    await _until_given_up(device, clock, "led")
    sent = len(fake.requests("getLedStatus"))

    _basic_info(fake)["sw_version"] = "1.0.12 Build 240101 Rel.1n"
    await device.async_refresh()
    assert device.backoff == {}
    assert len(fake.requests("getLedStatus")) == sent

    await device.async_refresh()

    assert len(fake.requests("getLedStatus")) == sent + 1
    assert device.backoff["led"].failures == 1


async def test_new_firmware_sends_answered_reads_again(
    connect: Callable[..., Any],
) -> None:
    """Test that a new firmware sends again the reads nobody wants, until they answer.

    Such a read stops after its first answer, which may lack a member the
    new firmware brings. The identity read that tells the new firmware
    travels with it, so the read goes once more at the next refresh, brings
    the new member, and stops again.
    """
    wire, device = await connect()
    fake = wire.device
    await device.async_refresh(wanted=())
    await device.async_refresh(wanted=())
    assert len(fake.requests("getLedStatus")) == 1

    _basic_info(fake)["sw_version"] = "1.0.12 Build 240101 Rel.1n"
    fake.set("getLedStatus", nest("led", "config", "new_setting", value="on"))
    await device.async_refresh(wanted=())
    assert len(fake.requests("getLedStatus")) == 1

    snapshot = await device.async_refresh(wanted=())
    assert len(fake.requests("getLedStatus")) == 2
    assert snapshot.get(LED, "led", "config", "new_setting") == "on"

    await device.async_refresh(wanted=())
    assert len(fake.requests("getLedStatus")) == 2


@pytest.mark.parametrize(
    ("source", "method", "result"),
    [
        ("camera_c225", "getDeviceInfo", {"device_info": {}}),
        ("hub_h100", "get_device_info", {}),
    ],
)
async def test_identity_answered_without_identity(
    source: str, method: str, result: JsonObject
) -> None:
    """Test that an identity read answered without the identity fails the refresh.

    Such an answer is no state of any device: the refresh raises
    TapoKasaResponseError and the device keeps the identity it had.
    """
    transport, device = await attach(source)
    info = device.info
    transport.device.set(method, result)

    with pytest.raises(TapoKasaResponseError):
        await device.async_refresh()

    assert device.info == info


async def test_reads_wanted(connect: Callable[..., Any], clock: list[float]) -> None:
    """Test that an answered read nobody wants is no longer sent.

    The reads the device layer needs itself go all the same, and a read that
    never answered goes until it answers.
    """
    wire, device = await connect()
    fake = wire.device
    first = await device.async_refresh(wanted=())
    clock[0] += 3600
    fake.calls.clear()

    snapshot = await device.async_refresh(wanted={LED})

    assert set(_methods(fake)) == {
        query.method
        for query in CAMERA_QUERIES
        if (query.kinds is None or TapoKasaDeviceKind.CAMERA in query.kinds)
        and query.component in (None, *device.info.components)
        and (
            query in (LED, DEVICE_INFO, TIMEZONE, LENSES)
            or query.key not in first.values
        )
    }
    assert {"getAlarmConfig", "getQuickRespList", "getAllChnInfo"} <= set(
        _methods(fake)
    )
    # The snapshot still holds every answer read before.
    assert set(snapshot.values) == CAMERA_KEYS


async def test_unanswered_read_is_tried_once_a_day(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test that a read that never answered is tried once a day, wanted or not.

    Nobody can want it before its first answer, which creates its entities,
    so it is never left for good; once answered, it is left while unwanted.
    """
    wire, device = await connect()
    fake = wire.device
    fake.set("getLedStatus", UNSUPPORTED)
    await _until_given_up(device, clock, "led", refusals=15, wanted=())
    assert device.backoff["led"].retry_in == 86400
    sent = len(fake.requests("getLedStatus"))

    clock[0] += 86399
    await device.async_refresh(wanted=())
    assert len(fake.requests("getLedStatus")) == sent

    fake.set("getLedStatus", {"led": {"config": {"enabled": "on"}}})
    clock[0] += 1
    snapshot = await device.async_refresh(wanted=())
    assert len(fake.requests("getLedStatus")) == sent + 1
    assert snapshot.get(LED, "led", "config", "enabled") == "on"
    assert "led" not in device.backoff

    clock[0] += 86400
    await device.async_refresh(wanted=())
    assert len(fake.requests("getLedStatus")) == sent + 1


async def test_unanswered_relayed_read_comes_back(clock: list[float]) -> None:
    """Test that a relayed read refused for a day and a half still comes once answered.

    A radiator valve asleep or out of range while the integration starts
    refuses the read of its boost and hold settings, which nobody wants
    before its first answer; the read is tried once a day all the same.
    """
    transport, hub = await attach("hub_kh100")
    valve = _child(hub, "KE110")
    valve_fake = transport.device.children[valve.info.device_id]
    answer = valve_fake.responses["get_device_info"]
    valve_fake.set("get_device_info", SMART_UNSUPPORTED)
    await _until_given_up(valve, clock, SMART_CHILD_INFO.key, refusals=15, wanted=())
    assert valve.backoff[SMART_CHILD_INFO.key].retry_in == 86400
    assert SMART_CHILD_INFO.key not in valve.snapshot.values

    valve_fake.set("get_device_info", answer)
    clock[0] += 86400
    snapshot = await valve.async_refresh(wanted=())

    assert snapshot.get(SMART_CHILD_INFO) is not None
    assert SMART_CHILD_INFO.key not in valve.backoff


async def test_write_leaves_a_refused_read_held(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test that a write does not send again a read the device refused lately.

    The read waits for the end of its hold as it would without the write, so
    that an action never shortens a hold.
    """
    wire, device = await connect()
    fake = wire.device
    fake.set("getLedStatus", [UNSUPPORTED, {"led": {"config": {"enabled": "off"}}}])
    await device.async_refresh()

    await device.async_call(
        "setLedStatus", nest("led", "config", "enabled", value="off")
    )
    await device.async_refresh()
    assert len(fake.requests("getLedStatus")) == 1

    clock[0] += 30
    snapshot = await device.async_refresh()
    assert len(fake.requests("getLedStatus")) == 2
    assert snapshot.get(LED, "led", "config", "enabled") == "off"


async def test_refresh_dual_lens_camera(connect: Callable[..., Any]) -> None:
    """Test that a dual-lens camera is asked per lens and read as its first lens."""
    wire, device = await connect("camera_c246d")
    fake = wire.device
    fake.calls.clear()

    snapshot = await device.async_refresh()

    assert device.lenses == (1, 2)
    assert {
        call.method
        for call in fake.calls
        if any("chn_id" in selector for selector in call.params.values())
    } == {query.method for query in LENS_QUERIES}
    assert fake.requests("getDetectionConfig")[0].params == {
        "motion_detection": {"name": ["motion_det"], "chn_id": [1, 2]}
    }
    assert fake.requests("getLdc")[0].params == {
        "image": {"name": ["switch", "common"], "chn_id": [1, 2]}
    }
    assert fake.requests("getRotationStatus")[0].params == ROTATION.params
    assert MOTION_DETECTION.params == {"motion_detection": {"name": ["motion_det"]}}
    assert snapshot.get(MOTION_DETECTION, "motion_detection") == {
        "motion_det": {
            "enabled": "on",
            "sensitivity": "medium",
            "digital_sensitivity": "60",
        }
    }
    assert set(snapshot.get(IMAGE, "image")) == {"switch", "common"}
    assert snapshot.get(IMAGE, "image", "switch", "flip_type") == "off"
    assert snapshot.get(LIGHT_FREQUENCY, "image", "common", "light_freq_mode") == "auto"
    assert snapshot.get(
        WHITE_LAMP_CONFIG, "image", "switch", "wtl_intensity_level"
    ) == ("5")
    assert snapshot.get(LINE_CROSSING_DETECTION, "linecrossing_detection") == {
        "detection": {"enabled": "on"},
        "arming_schedule": dict.fromkeys(
            (
                "monday",
                "tuesday",
                "wednesday",
                "thursday",
                "friday",
                "saturday",
                "sunday",
            ),
            '["0000-2400"]',
        ),
    }
    assert [lens["chn_id"] for lens in snapshot.get(LENSES, "system", "chn_info")] == [
        1,
        2,
    ]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"switch_chn": {"2": {"ldc": "on"}, "3": {"ldc": "off"}}}, {"ldc": "on"}),
        ({"switch_chn": {}}, {}),
        ({"switch_chn": {"1": {".name": "switch", "ldc": "off"}}}, {"ldc": "off"}),
        ({"switch_chn": "none"}, None),
        ({"switch": {"ldc": "on"}}, {"ldc": "on"}),
    ],
)
async def test_per_lens_answers_are_reduced(
    connect: Callable[..., Any], answer: JsonObject, expected: JsonObject | None
) -> None:
    """Test the section kept from the unusual forms of a per-lens answer."""
    fake = FakeDevice.load("camera_c225")
    fake.set("getLdc", {"image": answer})

    _, device = await connect(fake)
    snapshot = await device.async_refresh()

    assert snapshot.get(IMAGE, "image", "switch") == expected


async def test_call(connect: Callable[..., Any]) -> None:
    """Test a write sent to a device reached directly."""
    wire, device = await connect()
    params = nest("led", "config", "enabled", value="off")

    result = await device.async_call("setLedStatus", params)

    assert result == {}
    assert wire.device.writes()[-1] == ("setLedStatus", params)


async def test_call_raises_the_refusal(connect: Callable[..., Any]) -> None:
    """Test that the error a device answers for a method is raised."""
    wire, device = await connect()
    wire.device.set("setLedStatus", -40101)

    with pytest.raises(TapoKasaDeviceError) as error:
        await device.async_call("setLedStatus")

    assert (error.value.code, error.value.method) == (-40101, "setLedStatus")


async def test_native(connect: Callable[..., Any]) -> None:
    """Test the native requests of a device reached directly."""
    wire, device = await connect()

    assert await device.async_native("get", {"cet": {"name": ["vhttpd"]}}) == {
        "cet": {"vhttpd": {"port": "8800"}}
    }
    assert await device.async_native("do", {"system": {"reboot": "null"}}) == {}
    assert wire.device.calls[-1] == ("do", {"system": {"reboot": "null"}})


@pytest.mark.parametrize(
    "method",
    ["motorMove", "motorMoveToPreset", "relativeMove", "cruiseMove", "manualCalibrate"],
)
async def test_busy_motor_is_stopped_then_moved(
    connect: Callable[..., Any], method: str
) -> None:
    """Test that a move refused during a patrol is sent again after stopping it."""
    wire, device = await connect()
    fake = wire.device
    fake.set(method, [MOTOR_BUSY, {}])
    fake.calls.clear()
    params = {"motor": {"move": {"x_coord": "10", "y_coord": "0"}}}

    assert await device.async_call(method, params) == {}

    assert fake.calls == [
        (method, params),
        ("cruiseStop", {"motor": {"cruise_stop": {}}}),
        (method, params),
    ]


async def test_busy_motor_of_a_native_move(connect: Callable[..., Any]) -> None:
    """Test the same rule for a move sent as a native request."""
    wire, device = await connect()
    fake = wire.device
    fake.set("do", [MOTOR_BUSY, {}])
    fake.calls.clear()
    payload = {"motor": {"move": {"x_coord": "0", "y_coord": "-10"}}}

    assert await device.async_native("do", payload) == {}

    assert _methods(fake) == ["do", "cruiseStop", "do"]
    assert fake.calls[-1] == ("do", payload)


async def test_motor_still_busy_after_the_stop(connect: Callable[..., Any]) -> None:
    """Test that a move refused again after the stop is not tried a third time."""
    wire, device = await connect()
    fake = wire.device
    fake.set("motorMove", MOTOR_BUSY)
    fake.calls.clear()

    with pytest.raises(TapoKasaDeviceError) as error:
        await device.async_call("motorMove")

    assert (error.value.code, error.value.method) == (MOTOR_BUSY, "motorMove")
    assert _methods(fake) == ["motorMove", "cruiseStop", "motorMove"]


async def test_refused_stop_ends_the_move(connect: Callable[..., Any]) -> None:
    """Test that the error of a refused stop is raised and the move given up."""
    wire, device = await connect()
    fake = wire.device
    fake.set("motorMove", MOTOR_BUSY)
    fake.set("cruiseStop", -40101)
    fake.calls.clear()

    with pytest.raises(TapoKasaDeviceError) as error:
        await device.async_call("motorMove")

    assert (error.value.code, error.value.method) == (-40101, "cruiseStop")
    assert _methods(fake) == ["motorMove", "cruiseStop"]


@pytest.mark.parametrize(
    ("method", "code"),
    [
        ("setLedStatus", MOTOR_BUSY),
        ("cruiseStop", MOTOR_BUSY),
        ("motorMove", -64304),
    ],
)
async def test_other_refusals_are_not_retried(
    connect: Callable[..., Any], method: str, code: int
) -> None:
    """Test that only a busy motor, and only for a move, earns a second try."""
    wire, device = await connect()
    fake = wire.device
    fake.set(method, code)
    fake.calls.clear()

    with pytest.raises(TapoKasaDeviceError) as error:
        await device.async_call(method)

    assert error.value.code == code
    assert _methods(fake) == [method]


@pytest.mark.parametrize(
    ("verb", "payload"),
    [
        ("do", {"system": {"reboot": "null"}}),
        ("set", {"motor": {"move": {}}}),
    ],
)
async def test_other_native_refusals_are_not_retried(
    connect: Callable[..., Any], verb: str, payload: JsonObject
) -> None:
    """Test that a native request which is no move is not sent again."""
    wire, device = await connect()
    fake = wire.device
    fake.set(verb, MOTOR_BUSY)
    fake.calls.clear()

    with pytest.raises(TapoKasaDeviceError) as error:
        await device.async_native(verb, payload)

    assert error.value.code == MOTOR_BUSY
    assert _methods(fake) == [verb]


# A chime.


async def test_connect_chime(connect_chime: Callable[..., Any]) -> None:
    """Test the identity negotiated with a chime in a single request."""
    wire, device = await connect_chime()

    info = device.info
    assert info.kind is TapoKasaDeviceKind.CHIME
    assert info.dialect is TapoKasaDialect.SMART
    assert info.device_type == "SMART.TAPOCHIME"
    assert info.model == "D100C"
    assert info.name == "Hallway chime"
    assert info.mac == "02:00:00:00:d1:0c"
    assert info.hw_version == "1.0"
    assert info.sw_version == "1.1.3 Build 240520 Rel.123456"
    assert info.parent_id is None
    assert info.battery_powered is False
    assert info.components == CHIME_COMPONENTS
    assert device.children == ()
    assert device.lenses == ()
    assert device.list_state is None
    assert device.connection is CHIME_CONNECTION
    assert wire.names() == ["handshake1", "handshake2", "request"]
    assert _methods(wire.device) == SMART_NEGOTIATION
    assert set(device.snapshot.values) == {"smart_info", "chime_pairs"}


@pytest.mark.parametrize(
    ("nickname", "name"),
    [
        (b64encode("Entrée".encode()).decode(), "Entrée"),
        ("Not base64!", "Not base64!"),
        (b64encode(b"\xff\xfe\xfd").decode(), "\ufffd" * 3),
        (b64encode("Chambre é".encode()[:-1]).decode(), "Chambre \ufffd"),
        ("", "D100C"),
        (None, "D100C"),
    ],
)
async def test_chime_name_is_decoded(
    connect_chime: Callable[..., Any], nickname: str | None, name: str
) -> None:
    """Test that the name of a chime is decoded from Base64, bad bytes replaced.

    A name that is not Base64 at all is kept as it is.
    """
    fake = FakeDevice.load("chime_d100c")
    result = fake.responses["get_device_info"]
    assert isinstance(result, dict)
    result["nickname"] = nickname

    _, device = await connect_chime(fake)

    assert device.info.name == name


@pytest.mark.parametrize("family", ["SMART.TAPOPLUG", "SMART.IPCAMERA", "", None])
async def test_connect_other_smart_family(
    connect_chime: Callable[..., Any], family: str | None
) -> None:
    """Test that a device of the SMART dialect that is neither chime nor hub is refused."""
    fake = FakeDevice.load("chime_d100c")
    result = fake.responses["get_device_info"]
    assert isinstance(result, dict)
    result["type"] = family

    with pytest.raises(TapoKasaUnsupportedError) as error:
        await connect_chime(fake)

    assert error.value.scheme is None


async def test_connect_chime_requires_identity(
    connect_chime: Callable[..., Any],
) -> None:
    """Test that a chime which refuses its identity read is not connected."""
    fake = FakeDevice.load("chime_d100c")
    fake.set("get_device_info", -1008)

    with pytest.raises(TapoKasaDeviceError) as error:
        await connect_chime(fake)

    assert (error.value.code, error.value.method) == (-1008, "get_device_info")


async def test_refresh_chime(connect_chime: Callable[..., Any]) -> None:
    """Test the snapshot of a chime, with the settings of each paired doorbell.

    The reads with an interval travel in a second query. The clock is read
    at every refresh, since its time is shown as it reads, and so is the
    state of a firmware download, which the chime starts by itself.
    """
    wire, device = await connect_chime()
    fake = wire.device
    fake.calls.clear()

    snapshot = await device.async_refresh()

    assert snapshot.info is device.info
    assert set(snapshot.values) == CHIME_READS
    assert snapshot.get(SMART_INFO, "led_off") == 0
    assert snapshot.get(CHIME_PAIRS, "mac_list") == [FIRST_DOORBELL, SECOND_DOORBELL]
    assert len(snapshot.get(SMART_ALARM_TYPES, "alarm_type_list")) == 6
    assert snapshot.get(CHIME_TIME, "timestamp") == 1766239255
    assert SMART_TIME.key not in snapshot.values
    assert snapshot.get(SMART_LATEST_FW, "fw_ver") == device.info.sw_version
    assert snapshot.get(SMART_LATEST_FW, "need_to_upgrade") is False
    assert snapshot.get(CHIME_FW_DOWNLOAD, "status") == 0
    assert SMART_FW_DOWNLOAD.key not in snapshot.values
    assert snapshot.get(CHIME_ALARMS) == {
        FIRST_DOORBELL: {"type": "1", "volume": "5", "duration": 10, "on_off": 1},
        SECOND_DOORBELL: {"type": "2", "volume": "8", "duration": 15, "on_off": 1},
    }
    assert [call.params for call in fake.requests("get_chime_alarm_configure")] == [
        {"mac": FIRST_DOORBELL},
        {"mac": SECOND_DOORBELL},
    ]
    assert fake.requests("get_device_info")[0].params is None
    assert fake.requests("get_latest_fw")[0].params is None
    assert len(fake.calls) == 10
    assert wire.names()[-2:] == ["request", "request"]
    fake.calls.clear()

    await device.async_refresh()

    assert sorted(_methods(fake)) == [
        "get_chime_alarm_configure",
        "get_chime_alarm_configure",
        "get_device_info",
        "get_device_time",
        "get_fw_download_state",
        "get_pair_list",
    ]


async def test_stalled_cloud_read_of_a_chime() -> None:
    """Test a firmware offer a chime gives later than a slow read of a hub may take.

    A chime polls nothing else on its connection: the read waits beyond the
    time limit of slow reads, and the offer it brings is kept.
    """
    transport, device = await attach("chime_d100c")
    gate = transport.device.gate("get_latest_fw")
    start = len(transport.sent)

    refresh = asyncio.create_task(device.async_refresh())
    await _until(lambda: bool(_sent(transport, "get_latest_fw", start)))
    _elapse(SLOW_READ_TIMEOUT)
    await _turns()
    assert not refresh.done()

    gate.set()
    snapshot = await refresh

    assert snapshot.get(SMART_LATEST_FW, "fw_ver") == device.info.sw_version
    assert device.backoff == {}


async def test_chime_settings_follow_the_address_they_name(
    connect_chime: Callable[..., Any],
) -> None:
    """Test that an answer naming a paired doorbell is filed under that doorbell.

    The device of this test answers each request with the settings of the
    other doorbell, and writes the addresses its own way.
    """
    wire, device = await connect_chime()
    other = {
        FIRST_DOORBELL: SECOND_DOORBELL.replace("-", "").lower(),
        SECOND_DOORBELL: FIRST_DOORBELL.replace("-", ":"),
    }
    wire.device.set(
        "get_chime_alarm_configure",
        lambda params: {"mac": other[params["mac"]], "asked": params["mac"]},
    )

    snapshot = await device.async_refresh()

    assert snapshot.get(CHIME_ALARMS, FIRST_DOORBELL, "asked") == SECOND_DOORBELL
    assert snapshot.get(CHIME_ALARMS, SECOND_DOORBELL, "asked") == FIRST_DOORBELL
    assert set(snapshot.get(CHIME_ALARMS)) == {FIRST_DOORBELL, SECOND_DOORBELL}


@pytest.mark.parametrize("named", ["02-00-00-00-FF-FF", "unreadable", "", None, 5])
async def test_chime_settings_default_to_the_address_asked(
    connect_chime: Callable[..., Any], named: object
) -> None:
    """Test that an answer naming no paired doorbell belongs to the one asked."""
    wire, device = await connect_chime()
    wire.device.set(
        "get_chime_alarm_configure",
        lambda params: {"mac": named, "asked": params["mac"]},
    )

    snapshot = await device.async_refresh()

    assert {
        mac: settings["asked"] for mac, settings in snapshot.get(CHIME_ALARMS).items()
    } == {FIRST_DOORBELL: FIRST_DOORBELL, SECOND_DOORBELL: SECOND_DOORBELL}


async def test_chime_settings_of_one_doorbell_refused(
    connect_chime: Callable[..., Any], clock: list[float]
) -> None:
    """Test that a refused doorbell keeps its settings without holding the read."""
    wire, device = await connect_chime()
    fake = wire.device
    first = await device.async_refresh()
    fake.set(
        "get_chime_alarm_configure",
        lambda params: -1008 if params["mac"] == FIRST_DOORBELL else {"volume": "3"},
    )

    second = await device.async_refresh()
    third = await device.async_refresh()

    assert second.get(CHIME_ALARMS) == {
        FIRST_DOORBELL: first.get(CHIME_ALARMS, FIRST_DOORBELL),
        SECOND_DOORBELL: {"volume": "3"},
    }
    assert third.get(CHIME_ALARMS) == second.get(CHIME_ALARMS)
    assert len(fake.requests("get_chime_alarm_configure")) == 6
    assert "chime_alarms" not in device.backoff


async def test_chime_settings_refused_for_every_doorbell(
    connect_chime: Callable[..., Any], clock: list[float]
) -> None:
    """Test that the read is held back when no doorbell is answered."""
    wire, device = await connect_chime()
    fake = wire.device
    fake.set("get_chime_alarm_configure", -1008)

    assert (await device.async_refresh()).get(CHIME_ALARMS) is None
    assert (await device.async_refresh()).get(CHIME_ALARMS) is None
    assert len(fake.requests("get_chime_alarm_configure")) == 2

    clock[0] += 30
    fake.set("get_chime_alarm_configure", {"volume": "3"})

    assert set((await device.async_refresh()).get(CHIME_ALARMS)) == {
        FIRST_DOORBELL,
        SECOND_DOORBELL,
    }


async def test_chime_follows_its_pair_list(
    connect_chime: Callable[..., Any], clock: list[float]
) -> None:
    """Test that the doorbells asked about are those of the last list read.

    A doorbell listed for the first time is asked about in the same refresh.
    """
    wire, device = await connect_chime()
    fake = wire.device
    pairs: list[object] = [SECOND_DOORBELL, 7, THIRD_DOORBELL]

    fake.set("get_chime_alarm_configure", {"volume": "3"})
    fake.set("get_pair_list", {"mac_list": pairs})
    snapshot = await device.async_refresh()
    assert set(snapshot.get(CHIME_ALARMS)) == {SECOND_DOORBELL, THIRD_DOORBELL}
    assert [
        call.params["mac"] for call in fake.requests("get_chime_alarm_configure")
    ] == [FIRST_DOORBELL, SECOND_DOORBELL, THIRD_DOORBELL]

    snapshot = await device.async_refresh()
    assert set(snapshot.get(CHIME_ALARMS)) == {SECOND_DOORBELL, THIRD_DOORBELL}
    assert len(fake.requests("get_chime_alarm_configure")) == 5

    for unusable in (-1008, {"mac_list": None}, {}):
        fake.set("get_pair_list", unusable)
        clock[0] += 30
        snapshot = await device.async_refresh()
        assert set(snapshot.get(CHIME_ALARMS)) == {SECOND_DOORBELL, THIRD_DOORBELL}

    fake.set("get_pair_list", {"mac_list": []})
    await device.async_refresh()
    fake.calls.clear()
    snapshot = await device.async_refresh()

    assert snapshot.get(CHIME_ALARMS) is None
    assert not fake.requests("get_chime_alarm_configure")
    assert set(snapshot.values) == CHIME_READS - {CHIME_ALARMS.key}


async def test_chime_pair_list_bounded(
    connect_chime: Callable[..., Any], caplog: pytest.LogCaptureFixture
) -> None:
    """Test that only the doorbells of a bounded, well-formed pair list are asked about.

    An entry that is not the text of a MAC address is left out, even with
    the digits of one in it, a doorbell listed again in another form of its
    address keeps a single place, and no more doorbells than a chime is
    taken to pair are kept, however long the list: the requests of each
    read and the doorbells with settings are bounded alike. The cut is
    logged once at debug level, without any address.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    wire, device = await connect_chime()
    fake = wire.device
    again = FIRST_DOORBELL.replace("-", ":").lower()
    others = [f"02-00-00-01-00-{index:02X}" for index in range(40)]
    pairs: list[object] = [
        FIRST_DOORBELL,
        "x" * 100 + "02-00-00-00-D2-31",
        "not a doorbell",
        7,
        again,
        *others,
    ]
    fake.set("get_chime_alarm_configure", {"volume": "3"})
    fake.set("get_pair_list", {"mac_list": pairs})
    kept = [again, *others[:31]]

    await device.async_refresh()
    fake.calls.clear()
    snapshot = await device.async_refresh()

    assert [
        call.params["mac"] for call in fake.requests("get_chime_alarm_configure")
    ] == kept
    assert [*snapshot.get(CHIME_ALARMS)] == kept
    assert snapshot.get(CHIME_PAIRS, "mac_list") == pairs
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("Pair list of a chime")
    ]
    assert messages == [
        f"Pair list of a chime of {len(pairs)} entries cut to 32 doorbells"
    ]


async def test_new_doorbell_refused_waits_for_the_next_read(
    connect_chime: Callable[..., Any], clock: list[float]
) -> None:
    """Test that a refused read of a new doorbell holds back no other doorbell."""
    wire, device = await connect_chime()
    fake = wire.device
    fake.set(
        "get_chime_alarm_configure",
        lambda params: -1008 if params["mac"] == THIRD_DOORBELL else {"volume": "3"},
    )
    fake.set("get_pair_list", {"mac_list": [FIRST_DOORBELL, THIRD_DOORBELL]})

    snapshot = await device.async_refresh()

    assert set(snapshot.get(CHIME_ALARMS)) == {FIRST_DOORBELL}
    assert "chime_alarms" not in device.backoff
    fake.set("get_chime_alarm_configure", {"volume": "4"})
    snapshot = await device.async_refresh()
    assert set(snapshot.get(CHIME_ALARMS)) == {FIRST_DOORBELL, THIRD_DOORBELL}


async def test_new_doorbell_waits_while_the_read_is_held(
    connect_chime: Callable[..., Any], clock: list[float]
) -> None:
    """Test that a new doorbell is not asked about while its read is held back."""
    wire, device = await connect_chime()
    fake = wire.device
    fake.set("get_chime_alarm_configure", -1008)
    await device.async_refresh()
    fake.set("get_chime_alarm_configure", {"volume": "3"})
    fake.set("get_pair_list", {"mac_list": [FIRST_DOORBELL, THIRD_DOORBELL]})

    snapshot = await device.async_refresh()

    assert snapshot.get(CHIME_ALARMS) is None
    assert len(fake.requests("get_chime_alarm_configure")) == 2
    clock[0] += 30
    snapshot = await device.async_refresh()
    assert set(snapshot.get(CHIME_ALARMS)) == {FIRST_DOORBELL, THIRD_DOORBELL}


async def test_new_doorbell_read_failing_fails_the_refresh() -> None:
    """Test that the read of a new doorbell that cannot be sent fails the refresh."""
    transport, device = await attach("chime_d100c")
    transport.device.set("get_pair_list", {"mac_list": [THIRD_DOORBELL]})
    transport.fail(None, *lost())

    with pytest.raises(TapoKasaConnectionError):
        await device.async_refresh()

    # The negotiation, the state poll, then every attempt of the new read.
    assert len(transport.sent) == 2 + len(lost())


async def test_chime_without_pair_list_at_connection(
    connect_chime: Callable[..., Any],
) -> None:
    """Test that a chime whose pair list is refused is connected all the same."""
    fake = FakeDevice.load("chime_d100c")
    fake.set("get_pair_list", [-1008, {"mac_list": [FIRST_DOORBELL]}])

    _, device = await connect_chime(fake)
    assert "chime_pairs" not in device.snapshot.values
    first = await device.async_refresh()
    second = await device.async_refresh()

    assert set(first.get(CHIME_ALARMS)) == {FIRST_DOORBELL}
    assert second.get(CHIME_ALARMS) == first.get(CHIME_ALARMS)
    assert len(fake.requests("get_chime_alarm_configure")) == 2


# Helpers to change what a fake hub lists.


def _edit_list(
    fake: FakeDevice, edit: Callable[[list[JsonObject]], list[JsonObject]]
) -> None:
    """Make a fake hub serve an edited copy of its child list.

    The total the table writes, if any, follows the number of entries, as a
    hub announces it.
    """
    method = CHILD_LIST[fake.dialect]
    result = fake.responses[method]
    assert isinstance(result, dict)
    entries = edit(deepcopy(result[CHILD_LIST_KEY]))
    fake.set(
        method,
        result
        | {CHILD_LIST_KEY: entries}
        | ({"sum": len(entries)} if "sum" in result else {}),
    )


def _list_new(fake: FakeDevice, device_id: str) -> JsonObject:
    """Make a fake hub list a new sub-GHz device, components included.

    The device takes the entry and the components of the first sub-GHz
    device the hub lists, whose entry is returned.
    """
    template = next(
        entry for entry in _listed(fake) if str(entry["category"]).startswith("subg.")
    )
    _edit_list(fake, lambda entries: [*entries, template | {"device_id": device_id}])
    component_entries = _component_entries(fake)
    component_entries.append(
        next(
            entry
            for entry in component_entries
            if entry["device_id"] == template["device_id"]
        )
        | {"device_id": device_id}
    )
    if "sum" in (answer := fake.responses[COMPONENT_LIST[fake.dialect]]):
        answer["sum"] += 1
    return template


def _drop(fake: FakeDevice, device_id: str) -> JsonObject:
    """Make a fake hub stop listing a child, and return the entry it had."""
    entry = deepcopy(_entry(fake, device_id))
    _edit_list(
        fake,
        lambda entries: [item for item in entries if item["device_id"] != device_id],
    )
    return entry


# A camera hub reached directly, through the camera HTTPS channel.


async def test_connect_hub(connect: Callable[..., Any]) -> None:
    """Test that a hub comes with the cameras and sub-GHz devices it lists."""
    wire, hub = await connect("hub_h200")
    camera_entry, sensor_entry = _listed(wire.device)

    assert hub.info.kind is TapoKasaDeviceKind.HUB
    assert hub.info.name == "Hallway hub"
    assert hub.info.battery_powered is False
    assert len(wire.requests) == 4
    assert _methods(wire.device) == HUB_NEGOTIATION
    assert all(not fake.calls for fake in wire.device.children.values())
    assert hub.changes == TapoKasaChildChanges(added=hub.children, complete=True)
    assert hub.list_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )
    # The hub has the component of the cameras listed apart but does not
    # know their read, which it refuses for good: the list is not read, and
    # no hold of the read is reported.
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )
    assert hub.general_refused
    assert GENERAL_CAMERAS.key not in hub.backoff
    assert not any(child.general for child in hub.children)
    assert hub.snapshot.get(CHILD_DEVICES, CHILD_LIST_KEY) == [
        camera_entry,
        sensor_entry,
    ]

    camera, sensor = hub.children
    info = camera.info
    assert info.device_id == camera_entry["device_id"]
    assert info.parent_id == hub.info.device_id
    assert info.mac == "02:00:00:00:c4:20"
    assert info.model == "C420"
    assert info.name == "Garden camera"
    assert info.device_type == "SMART.IPCAMERA"
    assert info.kind is TapoKasaDeviceKind.CAMERA
    assert info.dialect is TapoKasaDialect.CAMERA
    assert info.category == "camera"
    assert info.hw_version == "1.0"
    assert info.sw_version == "1.2.9 Build 20250310 rel.48211"
    assert info.battery_powered is True
    assert info.components["battery"] == 3
    assert "siren" not in info.components
    assert camera.protocol is hub.protocol
    assert camera.connection is hub.connection
    assert camera.children == ()
    assert camera.online is True
    assert camera.entry == camera_entry
    assert CHILD_ENTRY.key not in camera.snapshot.values

    info = sensor.info
    assert info.device_id == sensor_entry["device_id"]
    assert info.parent_id == hub.info.device_id
    assert info.mac == "02:00:00:00:73:15"
    assert info.model == "T315"
    assert info.name == "Cellar sensor"
    assert info.device_type == "SMART.TAPOSENSOR"
    assert info.kind is TapoKasaDeviceKind.CLIMATE_SENSOR
    assert info.dialect is TapoKasaDialect.SMART
    assert info.category == "subg.trigger.temp-hmdt-sensor"
    assert info.hw_version == "1.0"
    assert info.sw_version == "1.8.0 Build 230921 Rel.091519"
    assert info.battery_powered is True
    assert {"battery_detect", "temperature", "humidity"} <= set(info.components)
    assert sensor.online is True
    assert sensor.snapshot.get(CHILD_ENTRY) == sensor_entry
    assert sensor.snapshot.get(CHILD_ENTRY, "current_temp") == 21.4
    assert sensor.list_state is None


async def test_connect_hub_with_doorbell_child(connect: Callable[..., Any]) -> None:
    """Test that the kind of a child follows the family the hub lists for it."""
    fake = FakeDevice.load("hub_h200")
    _listed(fake)[0] |= {"device_type": "SMART.TAPODOORBELL", "online": False}

    _, hub = await connect(fake)

    camera = hub.children[0]
    assert camera.info.kind is TapoKasaDeviceKind.DOORBELL
    assert camera.online is False


async def test_connect_hub_with_long_lists(connect: Callable[..., Any]) -> None:
    """Test that lists served one element at a time are read to their end."""
    fake = FakeDevice.load("hub_h200")
    fake.page_size = 1

    wire, hub = await connect(fake)

    assert len(hub.children) == 2
    assert [
        call.params["childControl"]["start_index"]
        for call in fake.requests("getChildDeviceList")
    ] == [0, 1]
    assert [
        call.params["childControl"]["start_index"]
        for call in fake.requests("getChildDeviceComponentList")
    ] == [0, 1]
    assert len(wire.requests) == 6
    assert hub.list_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )


@pytest.mark.parametrize(
    "response",
    [
        UNSUPPORTED,
        {"start_index": 0, "child_device_list": "none"},
        {"start_index": 0, "sum": 1},
    ],
)
async def test_connect_hub_without_child_list(
    connect: Callable[..., Any], response: JsonObject | int
) -> None:
    """Test that a hub whose child list cannot be read starts without children."""
    fake = FakeDevice.load("hub_h200")
    fake.set("getChildDeviceList", response)

    _, hub = await connect(fake)

    assert hub.children == ()
    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert hub.list_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )
    assert not fake.requests("getChildDeviceComponentList")
    assert CHILD_DEVICES.key not in hub.snapshot.values


async def test_connect_hub_with_an_empty_list(connect: Callable[..., Any]) -> None:
    """Test that an empty child list read in full is believed.

    The list is present and empty, with a total of 0, while the identity of
    the hub counts devices: the count stands for no list.
    """
    fake = FakeDevice.load("hub_h200")
    fake.set("getChildDeviceList", {"start_index": 0, "child_device_list": []})
    _basic_info(fake)[CHILD_NUM] = 2

    _, hub = await connect(fake)

    assert hub.children == ()
    assert hub.changes == TapoKasaChildChanges(complete=True)
    assert hub.snapshot.get(CHILD_DEVICES) == {CHILD_LIST_KEY: []}
    assert not fake.requests("getChildDeviceComponentList")


async def test_connect_hub_with_component_list_refused(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test that children whose components the hub refuses come without them.

    The components are asked again once the hold of the read has passed, a
    hold that grows with each read that does not bring them, and handed out
    once the hub tells them.
    """
    fake = FakeDevice.load("hub_h200")
    components = fake.responses["getChildDeviceComponentList"]
    fake.set("getChildDeviceComponentList", UNSUPPORTED)

    _, hub = await connect(fake)

    camera, sensor = hub.children
    assert hub.changes == TapoKasaChildChanges(added=hub.children, complete=True)
    assert camera.info.components == {}
    assert sensor.info.components == {}
    # The entry of the camera still tells it runs on a battery.
    assert camera.info.battery_powered is True
    assert hub.backoff[CHILD_COMPONENTS.key] == TapoKasaBackoff(
        failures=1, retry_in=30.0
    )
    await hub.async_refresh()
    assert len(fake.requests("getChildDeviceComponentList")) == 1
    clock[0] += 30
    await hub.async_refresh()
    assert len(fake.requests("getChildDeviceComponentList")) == 2
    assert hub.backoff[CHILD_COMPONENTS.key].retry_in == 60

    fake.set("getChildDeviceComponentList", components)
    clock[0] += 60
    await hub.async_refresh()

    assert camera.info.components["battery"] == 3
    assert "battery_detect" in sensor.info.components
    assert len(fake.requests("getChildDeviceComponentList")) == 3
    assert CHILD_COMPONENTS.key not in hub.backoff
    clock[0] += 86400
    await hub.async_refresh()
    assert len(fake.requests("getChildDeviceComponentList")) == 3


@pytest.mark.parametrize(
    "response",
    [{"start_index": 0, "sum": 0}, {"start_index": 0, "sum": 2}, {}],
    ids=["counters", "counters_announcing_devices", "nothing"],
)
async def test_connect_hub_without_component_list(
    connect: Callable[..., Any],
    caplog: pytest.LogCaptureFixture,
    clock: list[float],
    response: JsonObject,
) -> None:
    """Test a hub that answers the components of its children without the list.

    The connection succeeds without any child: the answer tells nothing of
    the children, so the full child list adds none, at every refresh while
    the hold of the read lasts and at every read that answers the same, and
    a debug line tells why. The children come, with their components, once
    the hub lists the components.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    fake = FakeDevice.load("hub_h200")
    components = fake.responses["getChildDeviceComponentList"]
    fake.set("getChildDeviceComponentList", response)

    _, hub = await connect(fake)

    assert hub.children == ()
    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert hub.list_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )
    assert CHILD_DEVICES.key not in hub.snapshot.values
    assert hub.backoff[CHILD_COMPONENTS.key] == TapoKasaBackoff(
        failures=1, retry_in=30.0
    )
    assert "Component list of the children answered without the list" in caplog.text
    await hub.async_refresh()
    assert hub.children == ()
    assert len(fake.requests("getChildDeviceComponentList")) == 1
    clock[0] += 30
    await hub.async_refresh()
    assert hub.children == ()
    assert len(fake.requests("getChildDeviceComponentList")) == 2
    assert hub.list_state == TapoKasaListState(
        complete=False, incomplete_in_row=3, pending_removal=0
    )

    fake.set("getChildDeviceComponentList", components)
    clock[0] += 60
    await hub.async_refresh()

    camera, sensor = hub.children
    assert hub.changes == TapoKasaChildChanges(added=hub.children, complete=True)
    assert camera.info.components["battery"] == 3
    assert "battery_detect" in sensor.info.components
    assert CHILD_COMPONENTS.key not in hub.backoff


async def test_component_list_naming_other_devices(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test that a child a complete component list misses is asked for again.

    The list is read again once its hold has passed, not at every refresh,
    and the components it gives for devices that are no children are not
    kept: a device listed later gets its own read.
    """
    fake = FakeDevice.load("hub_h200")
    components = fake.responses["getChildDeviceComponentList"]
    other = {"name": "led", "version": 1}
    fake.set(
        "getChildDeviceComponentList",
        {
            "start_index": 0,
            "child_component_list": [
                {"device_id": OTHER_ID, "component_list": [other]},
                {"device_id": "802D2F3325F8A1F69C83DD4972D9FF8BCE079977"},
            ],
        },
    )

    _, hub = await connect(fake)
    await hub.async_refresh()

    assert [child.info.components for child in hub.children] == [{}, {}]
    assert len(fake.requests("getChildDeviceComponentList")) == 1

    fake.set("getChildDeviceComponentList", components)
    clock[0] += 30
    await hub.async_refresh()

    camera, sensor = hub.children
    assert camera.info.components["battery"] == 3
    assert "battery_detect" in sensor.info.components
    assert len(fake.requests("getChildDeviceComponentList")) == 2

    entry = _listed(fake)[1] | {"device_id": OTHER_ID}
    _edit_list(fake, lambda entries: [*entries, entry])
    await hub.async_refresh()
    assert len(fake.requests("getChildDeviceComponentList")) == 3
    assert hub.changes.added[0].info.components == {}


@pytest.mark.parametrize(
    ("changes", "kinds"),
    [
        (
            {"category": "subg.trigger.button"},
            [TapoKasaDeviceKind.BUTTON, TapoKasaDeviceKind.CLIMATE_SENSOR],
        ),
        (
            {"category": "camera", "device_type": "SMART.TAPODOORBELL"},
            [TapoKasaDeviceKind.DOORBELL, TapoKasaDeviceKind.CLIMATE_SENSOR],
        ),
        (
            {"category": "ipcamera"},
            [TapoKasaDeviceKind.CAMERA, TapoKasaDeviceKind.CLIMATE_SENSOR],
        ),
        ({"category": "ir.remote"}, [TapoKasaDeviceKind.CLIMATE_SENSOR]),
        ({"category": None}, [TapoKasaDeviceKind.CLIMATE_SENSOR]),
        ({"category": 7}, [TapoKasaDeviceKind.CLIMATE_SENSOR]),
        ({"device_id": None}, []),
        ({"device_id": 12}, []),
    ],
)
async def test_connect_hub_drives_known_categories(
    connect: Callable[..., Any], changes: JsonObject, kinds: list[TapoKasaDeviceKind]
) -> None:
    """Test the children made of the entries of a hub, by their category.

    An entry without an identifier makes the list incomplete, which adds no
    child at all.
    """
    fake = FakeDevice.load("hub_h200")
    _listed(fake)[0].update(changes)

    _, hub = await connect(fake)

    assert [child.info.kind for child in hub.children] == kinds
    assert all(
        child.info.dialect
        is (
            TapoKasaDialect.SMART
            if child.info.kind in SUB_GHZ_KINDS
            else TapoKasaDialect.CAMERA
        )
        for child in hub.children
    )


async def test_device_left_to_the_hub_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a category of listed devices the client does not drive is logged once.

    The remotes the hub lists share their category, and so one line. They
    include the internal remote of the hub under both forms of identifier
    hubs list it with, derived from the identifier of the hub: the same
    length with other last digits, and longer, followed by more digits.
    Neither is malformed.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)

    transport, hub = await attach("hub_h110")
    await hub.async_refresh()
    await hub.async_refresh()

    assert [child.info.model for child in hub.children] == ["T310", "T110"]
    assert caplog.text.count("Paired device of category ir.remote left to the hub") == 1
    assert "malformed" not in logged_text(caplog)
    assert all(child.malformed == 0 for child in hub.children)
    # The snapshot holds the list as the hub sent it, remotes included.
    internal = [
        entry["device_id"]
        for entry in hub.snapshot.get(SMART_CHILD_DEVICES, CHILD_LIST_KEY)
        if entry["device_id"].startswith(hub.info.device_id[:-2])
    ]
    assert [len(device_id) for device_id in internal] == [40, 48]
    assert internal[1].startswith(hub.info.device_id)
    assert len(hub.snapshot.get(SMART_CHILD_DEVICES, CHILD_LIST_KEY)) == 5
    assert len(transport.device.requests("get_child_device_component_list")) == 1

    # A device no longer listed and listed again keeps no state of its own:
    # its category is still remembered, and not logged again.
    remote = next(
        entry for entry in _listed(transport.device) if entry["category"] == "ir.remote"
    )
    _drop(transport.device, remote["device_id"])
    await hub.async_refresh()
    _edit_list(transport.device, lambda entries: [*entries, remote])
    await hub.async_refresh()
    await hub.async_refresh()
    assert caplog.text.count("Paired device of category ir.remote left to the hub") == 1


async def test_hub_listing_more_devices_than_any_hub(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a list of more devices than any hub pairs adopts none of them.

    It is read no further and taken as incomplete, even served in full: the
    children already known are kept and nothing is counted against them.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__package__)
    transport, hub = await attach("hub_h100")
    fake = transport.device
    children = hub.children
    template = _entry(fake, _child(hub, "S200B").info.device_id)
    flood = [
        template | {"device_id": f"{index:040X}"}
        for index in range(257 - len(_listed(fake)))
    ]
    _edit_list(fake, lambda entries: [*entries, *flood])
    fake.page_size = None

    await hub.async_refresh()

    assert hub.children == children
    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert _list_state(hub).pending_removal == 0
    assert "List of get_child_device_list longer than any hub pairs" in caplog.text


async def test_adoption_stops_at_the_most_devices_a_hub_pairs() -> None:
    """Test that a hub never gets more children than any hub pairs.

    Devices beyond that number wait until children no longer listed are
    removed and leave room for them.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    known = len(hub.children)
    template = _entry(fake, _child(hub, "S200B").info.device_id)
    flood = [template | {"device_id": f"{index:040X}"} for index in range(256)]
    _edit_list(fake, lambda _: flood)
    fake.page_size = None

    await hub.async_refresh()
    assert len(hub.changes.added) == 256 - known
    assert len(hub.children) == 256
    await hub.async_refresh()
    assert hub.changes == TapoKasaChildChanges(complete=True)
    await hub.async_refresh()
    assert len(hub.changes.removed) == known
    assert hub.changes.added == ()
    await hub.async_refresh()

    assert len(hub.changes.added) == known
    assert set(_ids(hub.children)) == {entry["device_id"] for entry in flood}


async def test_device_left_to_the_hub_logged_cut(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a category a hub invents is logged cut to the length of a line."""
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    fake = FakeDevice.load("hub_h110")
    for index, entry in enumerate(
        entry for entry in _listed(fake) if entry["category"] == "ir.remote"
    ):
        entry["category"] = f"{index}{'x' * 100}"

    await attach(fake)

    assert [
        message for message in caplog.messages if message.startswith("Paired device")
    ] == [
        f"Paired device of category {index}{'x' * 39} left to the hub"
        for index in range(3)
    ]


async def test_chime_listing_addresses_without_separators(
    connect_chime: Callable[..., Any],
) -> None:
    """Test a chime that lists its doorbell in upper case without separators.

    The address is sent back as the chime lists it, and the settings read
    with it, numbered tone included, are filed under it.
    """
    chime = FakeDevice.load("chime_d100c_shared")
    list_bare_addresses(chime)
    wire, device = await connect_chime(chime)

    snapshot = await device.async_refresh()

    assert snapshot.get(CHIME_PAIRS, "mac_list") == ["02000000D225"]
    assert snapshot.get(CHIME_ALARMS, "02000000D225", "type") == "3"
    assert snapshot.get(SMART_ALARM_TYPES, "alarm_type_list") == [
        str(number) for number in range(1, 7)
    ]
    assert {
        call.params["mac"] for call in wire.device.requests("get_chime_alarm_configure")
    } == {"02000000D225"}


async def test_refresh_hub(connect: Callable[..., Any]) -> None:
    """Test the snapshot of a hub and the list of the devices it carries."""
    wire, hub = await connect("hub_h200")
    fake = wire.device
    fake.calls.clear()
    sent = len(wire.requests)

    snapshot = await hub.async_refresh()

    assert set(snapshot.values) == HUB_KEYS
    assert snapshot.get(CHILD_COMPONENTS) is None
    assert [
        entry["device_id"] for entry in snapshot.get(CHILD_DEVICES, CHILD_LIST_KEY)
    ] == _ids(hub.children)
    assert set(snapshot.get(CHILD_DEVICES)) == {CHILD_LIST_KEY}
    assert snapshot.get(CHILD_DEVICES, CHILD_LIST_KEY)[0]["battery_voltage"] == 3985
    assert snapshot.get(HUB_SIREN_CONFIG) == {
        "siren_type": "Alarm 2",
        "volume": "4",
        "duration": 120,
    }
    assert snapshot.get(LED, "led", "config") == {"enabled": "on"}
    assert snapshot.get(CONNECTION) == {"link_type": "ethernet"}
    # The reads of the refresh, then the child list; the components are known.
    assert len(wire.requests) - sent == 2
    assert "getChildDeviceComponentList" not in _methods(fake)
    assert {
        "getAudioConfig",
        "getLensMaskConfig",
        "getAlertConfig",
        "getAlarmConfig",
    }.isdisjoint(_methods(fake))
    assert snapshot.get(FIRMWARE_LATEST, "cloud_config", "upgrade_info") == {
        "type": 0,
        "version": "",
        "release_date": "",
        "release_log": "",
    }
    assert all(not child.calls for child in fake.children.values())
    assert hub.changes == TapoKasaChildChanges(complete=True)
    assert all(child.online for child in hub.children)


async def test_refresh_hub_with_long_lists(connect: Callable[..., Any]) -> None:
    """Test that a refresh reads to their end lists served in several pages."""
    wire, hub = await connect("hub_h200")
    fake = wire.device
    fake.page_size = 1
    _listed(fake)[0][".name"] = "child_1"
    fake.calls.clear()

    snapshot = await hub.async_refresh()

    entry = snapshot.get(CHILD_DEVICES, CHILD_LIST_KEY)[0]
    assert entry["device_id"] == hub.children[0].info.device_id
    assert ".name" not in entry
    assert ".name" not in (hub.children[0].entry or {})
    assert len(fake.requests("getChildDeviceList")) == 2
    assert not fake.requests("getChildDeviceComponentList")


async def test_hub_without_child_list_changes_nothing(
    connect: Callable[..., Any],
) -> None:
    """Test that a refused child list leaves the children and the list as they are."""
    wire, hub = await connect("hub_h200")
    camera, sensor = hub.children
    listed = hub.snapshot.get(CHILD_DEVICES)
    camera.online = False
    wire.device.set("getChildDeviceList", UNSUPPORTED)

    snapshot = await hub.async_refresh()

    assert snapshot.get(CHILD_DEVICES) == listed
    assert snapshot.get(CHILD_COMPONENTS) is None
    assert hub.children == (camera, sensor)
    assert camera.online is False
    assert sensor.online is True
    assert set(snapshot.values) == HUB_KEYS
    assert hub.changes == TapoKasaChildChanges(complete=False)


@pytest.mark.parametrize(
    ("model", "changes", "online"),
    [
        ("T310", {"status": "online"}, True),
        ("T310", {"status": "offline"}, False),
        ("T310", {"status": "unknown"}, True),
        ("T310", {"status": None}, True),
        ("T310", {"online": False, "status": "online"}, False),
        ("T310", {"online": True, "status": "offline"}, True),
    ],
)
async def test_child_reachability_follows_the_list(
    model: str, changes: JsonObject, online: bool
) -> None:
    """Test that the reachability of a child is the one its hub lists."""
    transport, hub = await attach("hub_h100")
    child = _child(hub, model)

    transport.device.relist(child.info.device_id, **changes)
    await hub.async_refresh()

    assert child.online is online
    assert child.snapshot.get(CHILD_ENTRY, "status") == changes.get("status")


async def test_camera_child_reachability(connect: Callable[..., Any]) -> None:
    """Test that a camera child is within reach as long as its hub says so."""
    wire, hub = await connect("hub_h200")
    camera = hub.children[0]
    device_id = camera.info.device_id

    wire.device.relist(device_id, online=False)
    await hub.async_refresh()
    assert camera.online is False

    wire.device.relist(device_id, online=True)
    await hub.async_refresh()
    assert camera.online is True

    wire.device.relist(device_id, online=None)
    await hub.async_refresh()
    assert camera.online is True


async def test_unknown_child_status_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a status of a child the client does not know is logged once.

    The child stays within reach. The statuses the client knows, the one of
    a paired camera among them, log nothing, and a status that is no text
    has the entry skipped as malformed, which is logged once at warning
    level without failing the refresh.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach("hub_h100")
    device_id = _child(hub, "T310").info.device_id
    for status in ("offline", "configured", "online"):
        transport.device.relist(device_id, status=status)
        await hub.async_refresh()
    assert "Unknown status" not in caplog.text

    transport.device.relist(device_id, status="sleeping")
    await hub.async_refresh()
    await hub.async_refresh()

    assert _child(hub, "T310").online is True
    assert caplog.text.count("Unknown status sleeping of a paired device") == 1

    transport.device.relist(device_id, status=["offline"])
    await hub.async_refresh()
    await hub.async_refresh()

    assert _child(hub, "T310").online is True
    assert "Unknown status ['offline']" not in caplog.text
    assert _malformed_levels(caplog, "status") == [logging.WARNING]


@pytest.mark.parametrize("member", WRONG_TYPES)
@pytest.mark.parametrize(
    ("fixture", "model"),
    [("hub_h100", "T310"), ("hub_h200", "C420"), ("hub_h200", "T315")],
)
async def test_child_malformed(
    caplog: pytest.LogCaptureFixture, fixture: str, model: str, member: str
) -> None:
    """Test a child its hub lists with a value of the wrong type in one member.

    Each such list skips the child: it keeps the identity, reach and entry
    it had, counts as listed and stays within reach for as many lists as a
    missing child takes to be removed less one, while the other children
    keep theirs. The entry is logged once at warning level, by the name of
    the member alone. A well-formed entry is taken again at the next list.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach(fixture)
    fake = transport.device
    target = _child(hub, model)
    device_id = target.info.device_id
    kept = (target.info, target.online, target.entry)
    original = deepcopy(_entry(fake, device_id))
    others = {
        child: (child.info, child.online, child.entry)
        for child in hub.children
        if child is not target
    }

    fake.relist(device_id, **{member: WRONG_TYPES[member]})
    for lists in range(1, REMOVAL_LISTS):
        await hub.async_refresh()

        assert (target.info, target.online, target.entry) == kept
        assert target.malformed == lists
        assert hub.changes == TapoKasaChildChanges(complete=True)
        assert hub.list_state == TapoKasaListState(
            complete=True, incomplete_in_row=0, pending_removal=0
        )
        assert {
            child: (child.info, child.online, child.entry) for child in others
        } == others
    assert _malformed_levels(caplog, member) == [logging.WARNING]

    fake.relist(device_id, **{member: original.get(member)})
    await hub.async_refresh()

    assert target.malformed == 0
    assert (target.info, target.online, target.entry) == kept


@pytest.mark.parametrize(
    ("fixture", "model", "reached", "online"),
    [
        ("hub_h100", "T310", True, False),
        ("hub_h200", "C420", True, True),
        ("hub_h200", "C420", False, False),
    ],
)
async def test_child_with_malformed_entries_in_a_row(
    fixture: str, model: str, reached: bool, online: bool
) -> None:
    """Test a child its hub keeps listing with a malformed entry.

    A sub-GHz device, whose readings all come from its entry, goes out of
    reach at the list that makes as many in a row as a missing child takes
    to be removed, rather than show readings that no longer come. A camera
    relayed to, whose own reads tell whether it answers, keeps the reach of
    its last well-formed entry, within reach or out of it. Neither is
    removed, and a well-formed entry brings either back with it.
    """
    transport, hub = await attach(fixture)
    fake = transport.device
    target = _child(hub, model)
    device_id = target.info.device_id
    entry = deepcopy(_entry(fake, device_id))
    if not reached:
        fake.offline(device_id)
        await hub.async_refresh()
        assert target.online is False
    fake.relist(device_id, mac=["02:00:00:00:00:01"])

    for lists in range(1, REMOVAL_LISTS + 2):
        await hub.async_refresh()

        assert target.online is (reached and (lists < REMOVAL_LISTS or online))
    assert target in hub.children
    assert target.malformed == REMOVAL_LISTS + 1
    assert _list_state(hub).pending_removal == 0

    _edit_list(
        fake,
        lambda entries: [
            entry if item["device_id"] == device_id else item for item in entries
        ],
    )
    await hub.async_refresh()

    assert target.online is True
    assert target.malformed == 0


async def test_device_listed_with_a_malformed_entry_waits() -> None:
    """Test that a device a hub lists for the first time with a malformed entry waits.

    No complete list adds it while its entry stays malformed; the first
    well-formed one does.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    template = deepcopy(_entry(fake, _child(hub, "T310").info.device_id))
    newcomer = template | {"device_id": "AB" * 20, "nickname": 7}
    _edit_list(fake, lambda entries: [*entries, newcomer])

    await hub.async_refresh()
    await hub.async_refresh()

    assert "AB" * 20 not in _ids(hub.children)
    assert hub.changes == TapoKasaChildChanges(complete=True)

    _edit_list(
        fake,
        lambda entries: [
            item | {"nickname": template["nickname"]}
            if item["device_id"] == "AB" * 20
            else item
            for item in entries
        ],
    )
    await hub.async_refresh()

    assert _ids(hub.changes.added) == ["AB" * 20]


async def test_camera_listed_apart_with_a_malformed_entry() -> None:
    """Test a camera listed apart whose entry in that list turns malformed.

    It keeps the identity and entry it had and stays within reach, while
    the other camera of the list keeps its own; a camera listed apart for
    the first time with a malformed entry is not added.
    """
    transport, hub = await attach(GENERAL_HUB)
    fake = transport.device
    garden, porch = hub.children
    kept = {child: (child.info, child.online, child.entry) for child in hub.children}
    _edit_apart(
        fake,
        lambda entries: [
            entries[0] | {"alias": ["Garden camera"]},
            entries[1],
            entries[1] | {"device_id": SHED_APART, "device_model": 260},
        ],
    )

    await hub.async_refresh()

    assert hub.children == (garden, porch)
    assert {
        child: (child.info, child.online, child.entry) for child in hub.children
    } == kept
    assert (garden.malformed, porch.malformed) == (1, 0)
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )


async def test_camera_listed_apart_with_malformed_entries_in_a_row() -> None:
    """Test a camera listed apart that its hub keeps listing with a malformed entry.

    The camera takes its state from its entry alone: it stays within reach
    until the list that makes as many malformed entries in a row as a
    missing camera takes to be removed, then goes out of reach rather than
    show what no longer comes, while the other camera of the list keeps
    its own. It is not removed, the list being read in full, and the next
    well-formed entry brings it back.
    """
    transport, hub = await attach(GENERAL_HUB)
    fake = transport.device
    garden, porch = hub.children
    entries = _edit_apart(
        fake,
        lambda entries: [entries[0] | {"alias": ["Garden camera"]}, entries[1]],
    )

    for lists in range(1, REMOVAL_LISTS + 2):
        await hub.async_refresh()

        assert garden.online is (lists < REMOVAL_LISTS)
        assert (garden.malformed, porch.malformed) == (lists, 0)
        assert porch.online is True
        assert hub.general_state == TapoKasaListState(
            complete=True, incomplete_in_row=0, pending_removal=0
        )
    assert hub.children == (garden, porch)

    restored = entries[0] | {"alias": "Garden gate"}
    fake.set(
        GENERAL_CAMERAS.method,
        nest(*GENERAL_LIST_PATH, value=[restored, *entries[1:]]),
    )
    await hub.async_refresh()

    assert garden.online is True
    assert garden.malformed == 0
    assert garden.entry == restored
    assert garden.info.name == "Garden gate"


async def test_camera_listed_apart_twice_with_a_malformed_last_entry() -> None:
    """Test a camera that its hub lists apart twice, the second time with a malformed entry.

    As in the child list, the first entry of a device listed twice stands
    for it, and the list is not read in full: the camera takes its first,
    well-formed entry, and stays within reach however many such lists
    come, its entry never counting as malformed.
    """
    transport, hub = await attach(GENERAL_HUB)
    fake = transport.device
    garden, porch = hub.children
    entries = _edit_apart(
        fake,
        lambda entries: [
            entries[0] | {"alias": "Garden gate"},
            entries[1],
            entries[0] | {"alias": ["Garden camera"]},
        ],
    )

    for _ in range(REMOVAL_LISTS + 1):
        await hub.async_refresh()

    assert hub.children == (garden, porch)
    assert garden.online is porch.online is True
    assert (garden.malformed, porch.malformed) == (0, 0)
    assert garden.entry == entries[0] | {"alias": "Garden gate"}
    assert garden.info.name == "Garden gate"
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=REMOVAL_LISTS + 1, pending_removal=0
    )


@pytest.mark.parametrize(
    ("device_id", "adopted"),
    [
        ("5d", True),
        ("5D" * 32, True),
        ("5D" * 32 + "5", False),
        ("", False),
        ("5D_5D", False),
        ("G" * 40, False),
        (40, False),
        (None, False),
    ],
)
async def test_child_identifier_form(
    caplog: pytest.LogCaptureFixture, device_id: object, adopted: bool
) -> None:
    """Test that a listed device is only adopted with an identifier of hexadecimal digits.

    An identifier that is too long or holds anything else leaves the entry
    out of a list still read in full, and one that is no text or is
    missing, as None stands for here, leaves the list not read in full,
    since the entry names no device. The other children stay as they are.
    The entry is logged once at warning level, as the other malformed
    entries of a list, without the identifier, however many lists hold it.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach("hub_h100")
    children = hub.children
    template = _entry(transport.device, _child(hub, "T310").info.device_id)
    entry = {key: value for key, value in template.items() if key != "device_id"} | (
        {} if device_id is None else {"device_id": device_id}
    )
    _edit_list(transport.device, lambda entries: [*entries, entry])

    await hub.async_refresh()
    await hub.async_refresh()

    assert _ids(hub.children) == [*_ids(children), *([device_id] if adopted else [])]
    assert hub.changes == TapoKasaChildChanges(complete=isinstance(device_id, str))
    assert [
        (record.levelno, record.getMessage())
        for record in caplog.records
        if "identifier is malformed" in record.getMessage()
    ] == ([] if adopted else [(logging.WARNING, MALFORMED_ID)])
    if not adopted and isinstance(device_id, str) and device_id:
        assert device_id not in caplog.text


@pytest.mark.parametrize(
    ("source", "edit"),
    [
        (
            "hub_h100",
            lambda fake: _listed(fake)[0].update(
                nickname=b64encode(LONG_TEXT.encode()).decode(),
                model=LONG_TEXT,
                type=LONG_TEXT,
                hw_ver=LONG_TEXT,
                fw_ver=LONG_TEXT,
            ),
        ),
        (
            "camera_c225",
            lambda fake: _basic_info(fake).update(
                device_alias=LONG_TEXT,
                device_model=LONG_TEXT,
                device_type=LONG_TEXT,
                hw_version=LONG_TEXT,
                sw_version=LONG_TEXT,
            ),
        ),
    ],
)
async def test_long_identity_cut(
    source: str, edit: Callable[[FakeDevice], None]
) -> None:
    """Test that every text of an identity a device or its hub sends is cut.

    The name, model, family and versions all end up in the device registry,
    which a device must not grow.
    """
    fake = FakeDevice.load(source)
    edit(fake)

    _, device = await attach(fake)
    await device.async_refresh()

    assert [
        (info.name, info.model, info.device_type, info.hw_version, info.sw_version)
        for info in (child.info for child in (device, *device.children))
        if LONG_TEXT[:128] in {info.name, info.model}
    ] == [(LONG_TEXT[:128],) * 5]


@pytest.mark.parametrize("fixture", ["hub_h100", "hub_h200"])
async def test_child_vanishes(clock: list[float], fixture: str) -> None:
    """Test that a child is removed after three complete lists without it.

    It goes out of reach at the first of them and stays a child until the
    last one.
    """
    transport, hub = await attach(fixture)
    child = hub.children[0]
    device_id = child.info.device_id
    _drop(transport.device, device_id)

    for count in (1, 2):
        await hub.async_refresh()
        assert hub.changes == TapoKasaChildChanges(complete=True)
        assert child in hub.children
        assert child.online is False
        assert hub.list_state == TapoKasaListState(
            complete=True, incomplete_in_row=0, pending_removal=1
        ), count

    await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(removed=(device_id,), complete=True)
    assert child not in hub.children
    assert hub.list_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )
    await hub.async_refresh()
    assert hub.changes == TapoKasaChildChanges(complete=True)


async def test_child_removed_after_the_lists_asked() -> None:
    """Test that the number of complete lists before a removal can be set."""
    transport, hub = await attach("hub_h100", removal_lists=1)
    device_id = hub.children[3].info.device_id
    _drop(transport.device, device_id)

    await hub.async_refresh()

    assert hub.changes.removed == (device_id,)
    assert device_id not in _ids(hub.children)


async def test_removed_child_forgotten_by_the_request_layer() -> None:
    """Test that a removed child leaves nothing behind in the request layer of its hub.

    What the layer learned of the batches of the children still paired
    stays.
    """
    transport, hub = await attach("hub_h100", removal_lists=1)
    gone, kept = (_child(hub, model).info.device_id for model in ("S200B", "T110"))
    for device_id in (gone, kept):
        await hub.protocol.async_call(
            "get_trigger_logs", child_id=device_id, child_dialect=TapoKasaDialect.SMART
        )
    assert {gone, kept} <= set(hub.protocol._inner)
    _drop(transport.device, gone)

    await hub.async_refresh()

    assert hub.changes.removed == (gone,)
    assert gone not in hub.protocol._inner
    assert kept in hub.protocol._inner


async def test_child_back_starts_its_count_over() -> None:
    """Test that a child listed again needs three more lists to be removed."""
    transport, hub = await attach("hub_h100")
    child = hub.children[5]
    device_id = child.info.device_id
    entry = _drop(transport.device, device_id)
    await hub.async_refresh()
    await hub.async_refresh()

    _edit_list(transport.device, lambda entries: [*entries, entry])
    await hub.async_refresh()
    assert child.online is True
    assert _list_state(hub).pending_removal == 0

    _drop(transport.device, device_id)
    for _ in range(2):
        await hub.async_refresh()
        assert child in hub.children
    await hub.async_refresh()
    assert child not in hub.children


async def test_child_seen_in_an_incomplete_list_starts_its_count_over() -> None:
    """Test that a child any list holds starts its count of lists without it over.

    A list cut short by a lost page still tells the child is paired, so the
    complete lists without it count again from the first.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    child = hub.children[0]
    device_id = child.info.device_id
    entry = _drop(fake, device_id)
    await hub.async_refresh()
    await hub.async_refresh()
    assert _list_state(hub).pending_removal == 1

    _edit_list(fake, lambda entries: [entry, *entries])
    transport.fail(None, None, TapoKasaConnectionError())
    await hub.async_refresh()
    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert child.online is True
    assert hub.list_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )

    _drop(fake, device_id)
    for _ in range(2):
        await hub.async_refresh()
        assert child in hub.children
    await hub.async_refresh()
    assert hub.changes.removed == (device_id,)


@pytest.mark.parametrize("fault", ["first page", "later page", "member", "shifted"])
async def test_child_vanishes_on_failed_lists(clock: list[float], fault: str) -> None:
    """Test that lists not read in full never remove nor hide a child.

    The children they hold are kept up to date, and the list of the last
    complete read stays in the snapshot.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    method = CHILD_LIST[fake.dialect]
    vanished = hub.children[-1]
    listed = hub.snapshot.get(SMART_CHILD_DEVICES)
    _drop(fake, vanished.info.device_id)
    first = hub.children[0]
    fake.relist(first.info.device_id, status="offline")
    if fault == "member":
        fake.missing.add(method)
    elif fault == "shifted":
        fake.shifted.add(method)

    for count in range(1, 6):
        if fault == "first page":
            transport.fail(None, *lost())
        elif fault == "later page":
            transport.fail(None, None, TapoKasaConnectionError())
        children = hub.children
        await hub.async_refresh()
        assert hub.children == children
        assert hub.changes == TapoKasaChildChanges(complete=False)
        assert hub.list_state == TapoKasaListState(
            complete=False, incomplete_in_row=count, pending_removal=0
        )
        assert vanished.online is True
        assert hub.snapshot.get(SMART_CHILD_DEVICES) == listed

    # A page that came through updates the children it holds.
    assert first.online is (fault in ("first page", "member"))
    fake.missing.clear()
    fake.shifted.clear()
    await hub.async_refresh()
    assert vanished.online is False
    assert first.online is False
    assert hub.list_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=1
    )


async def test_list_failing_with_refused_credentials() -> None:
    """Test that refused credentials on a list read fail the refresh."""
    transport, hub = await attach("hub_h100")
    transport.fail(None, TapoKasaAuthError())

    with pytest.raises(TapoKasaAuthError):
        await hub.async_refresh()

    transport.device.set("get_child_device_component_list", 0)
    transport.device.relist(hub.children[0].info.device_id, fw_ver="9.9.9")
    transport.fail(None, None, None, TapoKasaAuthError())
    with pytest.raises(TapoKasaAuthError):
        await hub.async_refresh()


@pytest.mark.parametrize(
    ("fixture", "child_num"),
    [
        ("hub_h200", 0),
        ("hub_h200", 2),
        ("hub_h200", None),
        ("hub_h200_sensors", 0),
        ("hub_h100_empty", None),
        ("hub_h100", None),
    ],
)
@pytest.mark.parametrize("total", [0, 3])
async def test_list_without_its_member(
    fixture: str, child_num: int | None, total: int
) -> None:
    """Test that a list without its member never tells that a hub has no children.

    Whatever the identity of the hub counts, whatever total the answer
    announces, and whether or not the hub pairs devices, such answers take
    a single request each, adopt nothing and none of them is a list read in
    full, however many come in a row. The devices come once the hub lists
    them in full.
    """
    fake = FakeDevice.load(fixture)
    method = CHILD_LIST[fake.dialect]
    listing = fake.responses[method]
    fake.set(method, {"start_index": 0, "sum": total})
    if fake.dialect is TapoKasaDialect.CAMERA:
        _basic_info(fake)[CHILD_NUM] = child_num

    _, hub = await attach(fake)
    for count in range(1, 5):
        assert hub.children == ()
        assert hub.changes == TapoKasaChildChanges(complete=False)
        assert hub.list_state == TapoKasaListState(
            complete=False, incomplete_in_row=count, pending_removal=0
        )
        assert child_ids(hub.snapshot) is None
        assert len(fake.requests(method)) == count
        await hub.async_refresh()

    fake.set(method, listing)
    await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(added=hub.children, complete=True)
    assert len(hub.children) == len(_listed(fake))


@pytest.mark.parametrize("fixture", HUB_FIXTURES)
async def test_first_connection_without_any_list(fixture: str) -> None:
    """Test a hub that answers both of its child reads with their counters alone.

    A new hub connects without any error and without any child, whatever
    the devices its fixture pairs, and its refreshes go on alike. A hub
    that also lists cameras apart answers that list without it as well.
    """
    fake = FakeDevice.load(fixture)
    for method in (CHILD_LIST[fake.dialect], COMPONENT_LIST[fake.dialect]):
        fake.set(method, {"start_index": 0, "sum": 0})
    if GENERAL_CAMERAS.method in fake.responses:
        fake.set(GENERAL_CAMERAS.method, {})

    _, hub = await attach(fake)
    await hub.async_refresh()

    assert hub.children == ()
    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert hub.list_state == TapoKasaListState(
        complete=False, incomplete_in_row=2, pending_removal=0
    )
    assert hub.general_state == (
        TapoKasaListState(complete=False, incomplete_in_row=2, pending_removal=0)
        if GENERAL_CAMERAS.negotiated(hub.info)
        else None
    )
    assert len(fake.requests(CHILD_LIST[fake.dialect])) == 2
    assert not fake.requests(COMPONENT_LIST[fake.dialect])


async def test_hub_h500_list_without_member_keeps_its_child(
    clock: list[float],
) -> None:
    """Test the hub that answers its lists in full once, then without them.

    The child stays, within reach, for as long as the lists say nothing.
    """
    transport, hub = await attach("hub_h500")
    (child,) = hub.children
    listed = hub.snapshot.get(CHILD_DEVICES)
    assert child.info.kind is TapoKasaDeviceKind.CLIMATE_SENSOR
    assert child.info.dialect is TapoKasaDialect.SMART
    assert "temperature" in child.info.components

    for count in range(1, 5):
        await hub.async_refresh()
        assert hub.children == (child,)
        assert child.online is True
        assert hub.list_state == TapoKasaListState(
            complete=False, incomplete_in_row=count, pending_removal=0
        )
        assert hub.snapshot.get(CHILD_DEVICES) == listed
    assert len(transport.device.requests("getChildDeviceComponentList")) == 1


@pytest.mark.parametrize(
    ("fixture", "child_num"),
    [("hub_h200_sensors", 0), ("hub_h200_sensors", 20), ("hub_h100", 20)],
)
async def test_list_read_in_full_whatever_the_count(
    caplog: pytest.LogCaptureFixture, fixture: str, child_num: int
) -> None:
    """Test that a list read in full is believed, whatever count the hub announces.

    A camera hub counts its cameras alone, none while it lists sub-GHz
    devices, and the count is compared with nothing: the list adds the
    device it holds for the first time and counts the child it misses until
    it is removed. The SMART hub announces the count of a camera hub here,
    which changes nothing either.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach(fixture)
    fake = transport.device
    children = hub.children
    missed = next(child for child in children if child.info.kind in SUB_GHZ_KINDS)
    new_id = "7F" * 20
    _list_new(fake, new_id)
    _drop(fake, missed.info.device_id)
    fake.identity[CHILD_NUM] = child_num

    await hub.async_refresh()

    (new,) = hub.changes.added
    assert new.info.device_id == new_id
    assert missed.online is False
    assert hub.list_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=1
    )
    for _ in range(1, REMOVAL_LISTS):
        await hub.async_refresh()
    assert hub.changes == TapoKasaChildChanges(
        removed=(missed.info.device_id,), complete=True
    )
    assert "announces" not in logged_text(caplog)


@pytest.mark.parametrize(
    ("fixture", "empty"),
    [
        ("hub_h200", {"start_index": 0, "child_device_list": [], "sum": 0}),
        ("hub_h100", {"start_index": 0, "child_device_list": [], "sum": 0}),
        ("hub_h100_empty", None),
    ],
)
@pytest.mark.parametrize("count", [None, 0, 1, 2, True, 1.0, "1"])
async def test_empty_list_read_in_full_whatever_the_count(
    fixture: str, empty: JsonObject | None, count: object
) -> None:
    """Test that a present, empty list with a total of 0 is a complete empty list.

    It is believed whatever the identity of the hub counts, and counts
    towards the removal of every known child, which goes once enough such
    lists came. The camera hub lists the children of its fixture first, as
    no fixture of a camera hub answers an empty list.
    """
    fake = FakeDevice.load(fixture)
    fake.identity.pop(CHILD_NUM, None)
    if count is not None:
        fake.identity[CHILD_NUM] = count

    _, hub = await attach(fake)
    children = hub.children
    if empty is not None:
        fake.set(CHILD_LIST[fake.dialect], empty)
    for _ in range(REMOVAL_LISTS):
        await hub.async_refresh()

    assert hub.children == ()
    assert hub.changes == TapoKasaChildChanges(
        removed=tuple(child.info.device_id for child in children), complete=True
    )
    assert hub.list_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )
    assert child_ids(hub.snapshot) == frozenset()


@pytest.mark.parametrize("fixture", ["hub_h100", "hub_h200"])
async def test_new_child_is_added(fixture: str) -> None:
    """Test that a device listed in full for the first time becomes a child.

    The children already known keep their objects, and the components of the
    new one are read in the same refresh.
    """
    transport, hub = await attach(fixture)
    fake = transport.device
    children = hub.children
    new_id = "7E" * 20
    template = _list_new(fake, new_id)
    asked = len(fake.requests(COMPONENT_LIST[fake.dialect]))

    await hub.async_refresh()

    (new,) = hub.changes.added
    assert hub.children == (*children, new)
    assert hub.changes == TapoKasaChildChanges(added=(new,), complete=True)
    assert new.info.device_id == new_id
    assert new.info.parent_id == hub.info.device_id
    assert new.info.dialect is TapoKasaDialect.SMART
    assert new.info.components == _child(hub, template["model"]).info.components
    assert len(fake.requests(COMPONENT_LIST[fake.dialect])) > asked


async def test_new_child_missing_from_the_component_list(clock: list[float]) -> None:
    """Test a child the hub lists before its component list holds it.

    The child is adopted without components, which are asked for again once
    the hold of the read has passed rather than at every refresh, and handed
    out once the hub lists them. A device paired meanwhile gets its read at
    once.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    method = COMPONENT_LIST[fake.dialect]
    door = _child(hub, "T110")
    template = _entry(fake, door.info.device_id)
    components = next(
        entry
        for entry in _component_entries(fake)
        if entry["device_id"] == door.info.device_id
    )
    late, other = "7E" * 20, "7F" * 20
    _edit_list(fake, lambda entries: [*entries, template | {"device_id": late}])
    asked = _reads(fake, method)

    await hub.async_refresh()

    (child,) = hub.changes.added
    assert child.info.components == {}
    assert _reads(fake, method) == asked + 1
    assert hub.backoff[SMART_CHILD_COMPONENTS.key] == TapoKasaBackoff(
        failures=1, retry_in=30.0
    )
    clock[0] += 29
    await hub.async_refresh()
    assert _reads(fake, method) == asked + 1

    _edit_list(fake, lambda entries: [*entries, template | {"device_id": other}])
    _component_entries(fake).extend(
        components | {"device_id": device_id} for device_id in (late, other)
    )
    fake.responses[method]["sum"] += 2
    await hub.async_refresh()

    (second,) = hub.changes.added
    assert _reads(fake, method) == asked + 2
    assert second.info.components == door.info.components
    assert child.info.components == door.info.components
    assert SMART_CHILD_COMPONENTS.key not in hub.backoff
    clock[0] += 86400
    await hub.async_refresh()
    assert _reads(fake, method) == asked + 2


async def test_new_firmware_reads_the_components_again(clock: list[float]) -> None:
    """Test that a child listed with a new firmware gets its components read again.

    The new firmware clears the refusals of its reads.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    child = _child(hub, "T310")
    device_id = child.info.device_id
    child_fake = fake.children[device_id]
    child_fake.set("get_latest_fw", SMART_UNSUPPORTED)
    await child.async_refresh()
    await _until_given_up(child, clock, SMART_LATEST_FW.key)
    for entry in _component_entries(fake):
        if entry["device_id"] == device_id:
            entry["component_list"] = [
                *entry["component_list"],
                {"id": "new_feature", "ver_code": 1},
            ]
    asked = len(fake.requests("get_child_device_component_list"))
    others = {other: other.info for other in hub.children if other is not child}

    fake.relist(device_id, fw_ver="1.6.0 Build 250101 Rel.1")
    await hub.async_refresh()

    assert len(fake.requests("get_child_device_component_list")) == asked + 2
    assert child.info.sw_version == "1.6.0 Build 250101 Rel.1"
    assert child.info.components["new_feature"] == 1
    assert child.backoff == {}
    assert all(other.info is info for other, info in others.items())
    sent = len(child_fake.requests("get_latest_fw"))
    await child.async_refresh()
    assert len(child_fake.requests("get_latest_fw")) == sent + 1
    await hub.async_refresh()
    assert len(fake.requests("get_child_device_component_list")) == asked + 2


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(SMART_UNSUPPORTED, id="refused"),
        pytest.param({}, id="without_list"),
        pytest.param(None, id="without_the_child"),
    ],
)
async def test_components_without_list(
    clock: list[float], answer: JsonObject | int | None
) -> None:
    """Test a child listed with a new firmware while its components cannot be read.

    The component list is refused, comes without its list or leaves the
    child out. The child keeps the components it had, and with them the
    reads they select, the hub refreshes as usual, and the list is held back
    like any refused read. An answer without the list tells nothing of the
    children, so that refresh changes none of them. Once the hub lists the
    components again, they replace those of the child.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    method = COMPONENT_LIST[fake.dialect]
    child = _child(hub, "T310")
    device_id = child.info.device_id
    child_fake = fake.children[device_id]
    components = child.info.components
    assert "firmware" in components
    served = deepcopy(fake.responses[method])
    others = [
        entry for entry in _component_entries(fake) if entry["device_id"] != device_id
    ]
    fake.set(
        method,
        served | {COMPONENT_LIST_KEY: others, "sum": len(others)}
        if answer is None
        else answer,
    )
    asked = _reads(fake, method)

    fake.relist(device_id, fw_ver="1.6.0 Build 250101 Rel.1")
    await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(complete=answer != {})
    assert child.info.sw_version == "1.6.0 Build 250101 Rel.1"
    assert child.info.components == components
    assert _reads(fake, method) == asked + 1
    assert hub.backoff[SMART_CHILD_COMPONENTS.key] == TapoKasaBackoff(
        failures=1, retry_in=30.0
    )
    await child.async_refresh()
    await child.async_refresh()
    assert child_fake.requests("get_latest_fw")
    clock[0] += 29
    await hub.async_refresh()
    assert _reads(fake, method) == asked + 1
    assert child.info.components == components

    for entry in served[COMPONENT_LIST_KEY]:
        if entry["device_id"] == device_id:
            entry["component_list"] = [
                *entry["component_list"],
                {"id": "new_feature", "ver_code": 1},
            ]
    fake.set(method, served)
    clock[0] += 1
    await hub.async_refresh()

    assert _reads(fake, method) == asked + 2
    assert child.info.components == components | {"new_feature": 1}
    assert SMART_CHILD_COMPONENTS.key not in hub.backoff


@pytest.mark.parametrize("fixture", ["hub_h200_sensors", "hub_h100"])
async def test_component_list_without_its_list_changes_no_child(
    clock: list[float], fixture: str
) -> None:
    """Test a full child list while the component list comes without the list.

    The list adds a device and misses a child, but the components the new
    device waits for come without the list itself: no device is added and
    the child is neither counted nor taken out of reach, at every refresh
    while the hold of the read lasts and at every read that answers the
    same. Once the hub lists the components, the children change.
    """
    transport, hub = await attach(fixture)
    fake = transport.device
    method = COMPONENT_LIST[fake.dialect]
    children = hub.children
    missed = next(child for child in children if child.info.kind in SUB_GHZ_KINDS)
    new_id = "7F" * 20
    _list_new(fake, new_id)
    _drop(fake, missed.info.device_id)
    components = fake.responses[method]
    fake.set(method, {"start_index": 0, "sum": 0})
    asked = _reads(fake, method)

    for count in range(1, REMOVAL_LISTS + 2):
        await hub.async_refresh()
        assert hub.children == children
        assert hub.changes == TapoKasaChildChanges(complete=False)
        assert missed.online is True
        assert hub.list_state == TapoKasaListState(
            complete=False, incomplete_in_row=count, pending_removal=0
        )
    assert _reads(fake, method) == asked + 1
    clock[0] += 30
    await hub.async_refresh()
    assert _reads(fake, method) == asked + 2
    assert hub.changes == TapoKasaChildChanges(complete=False)

    fake.set(method, components)
    clock[0] += 60
    await hub.async_refresh()

    (new,) = hub.changes.added
    assert new.info.device_id == new_id
    assert new.info.components == _child(hub, new.info.model).info.components
    assert missed.online is False
    assert hub.list_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=1
    )


async def test_new_components_select_the_reads_of_a_camera(
    connect: Callable[..., Any],
) -> None:
    """Test that new components of a camera child change the reads it gets.

    A read that no longer applies leaves the snapshot and is no longer sent.
    """
    wire, hub = await connect("hub_h200")
    camera = hub.children[0]
    device_id = camera.info.device_id
    camera_fake = wire.device.children[device_id]
    assert "lens_mask" in (await camera.async_refresh()).values
    for entry in _component_entries(wire.device):
        if entry["device_id"] == device_id:
            entry["component_list"] = [
                item for item in entry["component_list"] if item["name"] != "lensMask"
            ]

    wire.device.relist(device_id, sw_ver="1.3.0 Build 20250601 rel.1")
    await hub.async_refresh()

    assert "lensMask" not in camera.info.components
    assert "lens_mask" not in camera.snapshot.values
    camera_fake.calls.clear()
    snapshot = await camera.async_refresh()
    assert "getLensMaskConfig" not in _methods(camera_fake)
    assert set(snapshot.values) == CHILD_KEYS - {"lens_mask"}


@pytest.mark.parametrize("fixture", ["hub_h100", "hub_h200_sensors"])
async def test_unpaired_child_is_removed_at_once(fixture: str) -> None:
    """Test that a device the hub forgets on request leaves at the next full list."""
    transport, hub = await attach(fixture)
    fake = transport.device
    child = next(child for child in hub.children if child.info.kind in SUB_GHZ_KINDS)
    device_id = child.info.device_id

    with patch.object(
        hub.protocol, "async_call", wraps=hub.protocol.async_call
    ) as call:
        await hub.async_remove_child(device_id)

    assert call.call_args.kwargs == {
        "priority": TapoKasaPriority.WRITE,
        "timeout": DEFAULT_TIMEOUT,
        "write": True,
    }
    assert fake.writes()[-1].method in (
        "remove_child_device_list",
        "removeChildDeviceList",
    )
    assert device_id not in [entry["device_id"] for entry in _listed(fake)]
    fake.missing.add(CHILD_LIST[fake.dialect])
    await hub.async_refresh()
    assert child in hub.children

    fake.missing.clear()
    await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(removed=(device_id,), complete=True)
    assert child not in hub.children


async def test_unpairing_while_a_camera_hub_reads_its_lists() -> None:
    """Test that a child list the hub answered before an unpairing does not undo it.

    The hub forgets the device while the read of the cameras it lists apart
    waits for its turn, after the read of the child list, which still held
    the device: the next list read in full without the device removes it at
    once.
    """
    fake = FakeDevice.load("hub_h200_sensors")
    fake.set(GENERAL_CAMERAS.method, nest(*GENERAL_LIST_PATH, value=[]))
    _, hub = await attach(fake)
    child = next(child for child in hub.children if child.info.kind in SUB_GHZ_KINDS)
    device_id = child.info.device_id
    query = hub.protocol.async_query

    async def unpair_first(requests: list[TapoKasaRequest], **options: Any) -> Any:
        """Unpair the device before the read of the cameras listed apart goes."""
        if requests[0].method == GENERAL_CAMERAS.method:
            await hub.async_remove_child(device_id)
        return await query(requests, **options)

    with patch.object(hub.protocol, "async_query", unpair_first):
        await hub.async_refresh()

    assert device_id not in [entry["device_id"] for entry in _listed(fake)]
    assert hub.changes == TapoKasaChildChanges(complete=True)
    assert child in hub.children

    await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(removed=(device_id,), complete=True)
    assert child not in hub.children


@pytest.mark.parametrize("fixture", ["hub_h100", "hub_h200_sensors"])
@pytest.mark.parametrize("complete", [True, False])
async def test_child_listed_after_its_unpairing_waits_for_the_lists(
    fixture: str, complete: bool
) -> None:
    """Test that a device the hub lists after its unpairing is removed as any other.

    The device was paired again before the next list, which holds it,
    whether read in full or not: a complete list that misses it later on is
    no sign of the unpairing, and only counts towards its removal.
    """
    transport, hub = await attach(fixture)
    fake = transport.device
    child = next(child for child in hub.children if child.info.kind in SUB_GHZ_KINDS)
    device_id = child.info.device_id
    entry = deepcopy(_entry(fake, device_id))
    await hub.async_remove_child(device_id)
    _edit_list(fake, lambda entries: [entry, *entries])
    if not complete:
        fake.page_size = 1
        fake.shifted.add(CHILD_LIST[fake.dialect])
    await hub.async_refresh()
    assert hub.changes == TapoKasaChildChanges(complete=complete)
    assert child in hub.children
    fake.shifted.clear()
    _drop(fake, device_id)

    for count in range(1, REMOVAL_LISTS):
        await hub.async_refresh()
        assert hub.changes == TapoKasaChildChanges(complete=True), count
        assert child in hub.children
        assert child.online is False

    await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(removed=(device_id,), complete=True)
    assert child not in hub.children


async def test_listed_entry_renews_a_sub_ghz_identity() -> None:
    """Test that a sub-GHz child takes its identity from the entry its hub lists.

    What it is addressed and set up by stays.
    """
    transport, hub = await attach("hub_h100")
    child = _child(hub, "T310")
    before = child.info
    assert before.name == "Bedroom climate"
    assert before.sw_version == "1.5.0"

    transport.device.relist(
        before.device_id,
        nickname=b64encode(b"Guest room").decode(),
        fw_ver="1.6.0 Build 250101 Rel.1",
        mac="02-00-00-00-31-FF",
        model="T310X",
        category="subg.trigger.button",
        **{".meta": 1},
    )
    await hub.async_refresh()

    info = child.info
    assert (info.name, info.sw_version, info.mac, info.model) == (
        "Guest room",
        "1.6.0 Build 250101 Rel.1",
        "02:00:00:00:31:ff",
        "T310X",
    )
    assert (info.device_id, info.kind, info.dialect, info.parent_id) == (
        before.device_id,
        before.kind,
        before.dialect,
        before.parent_id,
    )
    assert info.category == before.category
    assert ".meta" not in child.snapshot.get(CHILD_ENTRY)
    assert child.snapshot.get(CHILD_ENTRY, "model") == "T310X"


# A SMART hub and the sub-GHz devices it pairs.


async def test_connect_smart_hub() -> None:
    """Test that a SMART hub comes with every sub-GHz device it lists."""
    transport, hub = await attach("hub_h100")
    fake = transport.device

    assert hub.info.kind is TapoKasaDeviceKind.HUB
    assert hub.info.dialect is TapoKasaDialect.SMART
    assert hub.info.name == "Hallway hub"
    assert hub.info.battery_powered is False
    assert {"alarm", "child_quick_setup", "firmware"} <= set(hub.info.components)
    assert _methods(fake) == [
        *SMART_NEGOTIATION,
        "get_child_device_list",
        "get_child_device_list",
        "get_child_device_component_list",
        "get_child_device_component_list",
    ]
    assert len(transport.sent) == 5
    assert [
        (child.info.model, child.info.kind, child.info.name, child.online)
        for child in hub.children
    ] == [
        ("T100", TapoKasaDeviceKind.MOTION_SENSOR, "Hallway motion", True),
        ("T110", TapoKasaDeviceKind.CONTACT_SENSOR, "Back door", False),
        ("T300", TapoKasaDeviceKind.LEAK_SENSOR, "Laundry leak", True),
        ("T310", TapoKasaDeviceKind.CLIMATE_SENSOR, "Bedroom climate", True),
        ("T315", TapoKasaDeviceKind.CLIMATE_SENSOR, "Garage climate", True),
        ("S200B", TapoKasaDeviceKind.BUTTON, "Bedside button", True),
        ("S200D", TapoKasaDeviceKind.BUTTON, "Lounge dial", True),
        ("S210", TapoKasaDeviceKind.SWITCH, "Porch light", True),
        ("S220", TapoKasaDeviceKind.SWITCH, "Stairs light", True),
        ("S220", TapoKasaDeviceKind.SWITCH, "Landing light", True),
        ("KE100", TapoKasaDeviceKind.THERMOSTAT, "Office radiator", True),
        ("T999", TapoKasaDeviceKind.ACCESSORY, "Attic smoke", True),
    ]
    assert all(
        child.info.dialect is TapoKasaDialect.SMART
        and child.info.parent_id == hub.info.device_id
        and child.info.battery_powered
        and child.info.components["battery_detect"] >= 1
        and child.snapshot.get(CHILD_ENTRY, "device_id") == child.info.device_id
        for child in hub.children
    )
    assert _child(hub, "T110").info.mac == "02:00:00:00:11:00"


async def test_refresh_smart_hub(clock: list[float]) -> None:
    """Test the snapshot of a SMART hub and the cadence of its reads.

    The reads with an interval go in a query of their own, again once their
    interval has passed.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    fake.calls.clear()

    snapshot = await hub.async_refresh()

    assert set(snapshot.values) == {
        SMART_INFO.key,
        SMART_CHILD_DEVICES.key,
        *SMART_HUB_SLOW_KEYS,
    }
    assert snapshot.get(SMART_ALARM_CONFIG, "type") == "Doorbell Ring 2"
    assert snapshot.get(SMART_LED, "led_rule") == "night_mode"
    assert snapshot.get(SMART_TIME, "region") == "Europe/Paris"
    assert len(snapshot.get(SMART_CHILD_DEVICES, CHILD_LIST_KEY)) == 12
    assert _methods(fake)[:3] == [
        "get_device_info",
        "get_child_device_list",
        "get_child_device_list",
    ]
    assert len(fake.calls) == 3 + len(SMART_HUB_SLOW_KEYS)
    assert all(not child.calls for child in fake.children.values())

    fake.calls.clear()
    clock[0] += 3599
    await hub.async_refresh()
    assert _methods(fake) == [
        "get_device_info",
        "get_child_device_list",
        "get_child_device_list",
    ]

    fake.calls.clear()
    clock[0] += 1
    await hub.async_refresh()
    assert set(_methods(fake)[3:]) == {
        "get_alarm_configure",
        "get_auto_update_info",
        "get_connect_cloud_state",
        "get_device_load_info",
        "get_device_time",
        "get_fw_download_state",
        "get_led_info",
    }

    fake.calls.clear()
    clock[0] += 86400
    await hub.async_refresh()
    assert len(fake.calls) == 3 + len(SMART_HUB_SLOW_KEYS)


async def test_cloud_read_travels_alone(clock: list[float]) -> None:
    """Test that the firmware offer goes in a query of its own, after the other slow reads.

    Its failure as a whole, such as a hub that waits too long for the vendor
    cloud, only holds that read back: the other slow reads keep their
    answers and their intervals.
    """
    transport, hub = await attach("hub_h100")
    start = len(transport.sent)
    # The identity, two pages of the child list and two batches of slow
    # reads go through; every attempt of the next query is lost.
    transport.fail(*[None] * 5, *lost())

    snapshot = await hub.async_refresh()

    offers = _sent(transport, "get_latest_fw", start)
    assert offers == list(range(start + 5, start + 5 + len(lost())))
    assert all(transport.sent[offer]["method"] == "get_latest_fw" for offer in offers)
    assert set(snapshot.values) == {
        SMART_INFO.key,
        SMART_CHILD_DEVICES.key,
        *SMART_HUB_SLOW_KEYS - {SMART_LATEST_FW.key},
    }
    assert hub.backoff == {
        SMART_LATEST_FW.key: TapoKasaBackoff(failures=1, retry_in=30.0)
    }

    clock[0] += 30
    start = len(transport.sent)
    assert SMART_LATEST_FW.key in (await hub.async_refresh()).values
    assert _sent(transport, "get_latest_fw", start) == [start + 3]
    assert hub.backoff == {}


async def test_smart_hub_slow_reads_failing_as_a_whole(
    clock: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a failed query of slow reads only counts against those reads.

    The read of the firmware offer, which travels after them, is left due
    for the next refresh.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach("hub_h100")
    transport.fail(None, None, None, *lost())

    snapshot = await hub.async_refresh()

    assert set(snapshot.values) == {SMART_INFO.key, SMART_CHILD_DEVICES.key}
    assert hub.backoff == dict.fromkeys(
        SMART_HUB_SLOW_KEYS - {SMART_LATEST_FW.key},
        TapoKasaBackoff(failures=1, retry_in=30.0),
    )
    assert not transport.device.requests("get_latest_fw")
    assert "Slow reads failed as a whole" in caplog.text
    clock[0] += 30
    assert set((await hub.async_refresh()).values) >= SMART_HUB_SLOW_KEYS
    assert hub.backoff == {}

    transport.fail(None, None, None, TapoKasaAuthError())
    clock[0] += 86400
    with pytest.raises(TapoKasaAuthError):
        await hub.async_refresh()


@pytest.mark.parametrize("fixture_name", HUB_FIXTURES)
async def test_every_hub_over_its_scheme(
    session: ClientSession,
    wire: Any,
    fake_device: FakeDevice,
    encryption: TapoKasaEncryption,
    clock: list[float],
) -> None:
    """Test that every hub of the fixtures comes with the devices it lists.

    Each hub is reached through its own login scheme; each child refreshes
    through it twice, and a camera the hub lists apart from its child list
    without any request.
    """
    hub = await async_connect(
        session,
        wire.connection
        if isinstance(wire, PassthroughWire)
        else connection_of(encryption, fake_device.dialect),
        wire.credentials
        if isinstance(wire, PassthroughWire)
        else TapoKasaCredentials(username=ACCOUNT, password=PASSWORD),
    )
    expected = list(
        dict.fromkeys(
            [
                *(
                    entry["device_id"]
                    for entry in listed_entries(
                        fake_device.responses, fake_device.dialect
                    )
                    if device_module._child_kind(entry, fake_device.dialect) is not None
                ),
                *(
                    entry["device_id"]
                    for entry in general_entries(fake_device.responses)
                ),
            ]
        )
    )

    snapshot = await hub.async_refresh()

    assert hub.info.kind is TapoKasaDeviceKind.HUB
    assert snapshot.info is hub.info
    assert _ids(hub.children) == expected
    assert _list_state(hub).pending_removal == 0
    for child in hub.children:
        assert child.info.parent_id == hub.info.device_id
        assert child.info.dialect is (
            TapoKasaDialect.SMART
            if child.info.kind in SUB_GHZ_KINDS
            else fake_device.dialect
        )
        if child.general:
            sent = len(fake_device.wire)
            assert (await child.async_refresh()).info is child.info
            assert len(fake_device.wire) == sent
        # A camera the fixture describes without answers cannot be refreshed.
        elif fake_device.children[child.info.device_id].responses:
            await child.async_refresh()
            assert (await child.async_refresh()).info is child.info


# Cameras a camera hub lists apart from its child list.


def _apart(fake: FakeDevice) -> list[JsonObject]:
    """Return the cameras a fake hub lists apart from its child list, to change them in place."""
    result = fake.responses[GENERAL_CAMERAS.method]
    assert isinstance(result, dict)
    section, member = GENERAL_LIST_PATH
    cameras: list[JsonObject] = result[section][member]
    return cameras


def _edit_apart(
    fake: FakeDevice, edit: Callable[[list[Any]], list[Any]]
) -> list[JsonObject]:
    """Make a fake hub list an edited copy of the cameras it lists apart.

    The entries listed before the edit are returned.
    """
    entries = deepcopy(_apart(fake))
    edited = edit(deepcopy(entries))
    fake.set(GENERAL_CAMERAS.method, nest(*GENERAL_LIST_PATH, value=edited))
    return entries


def _camera_apart(device_id: str, **members: Any) -> JsonObject:
    """Return the entry of a camera listed apart, as the fixture of the hub writes one."""
    entry = next(general_entries(fixture_content(GENERAL_HUB)["responses"]))
    return deepcopy(entry) | {"device_id": device_id} | members


def _with_cameras_apart(fixture: str, *entries: JsonObject) -> FakeDevice:
    """Return a fake camera hub of a fixture that also lists cameras apart.

    The hub announces the component of such a list.
    """
    fake = FakeDevice.load(fixture)
    components = fake.responses["getAppComponentList"]
    assert isinstance(components, dict)
    names = components["app_component"]["app_component_list"]
    if not any(item["name"] == GENERAL_CAMERAS.component for item in names):
        names.append({"name": GENERAL_CAMERAS.component, "version": 1})
    fake.set(GENERAL_CAMERAS.method, nest(*GENERAL_LIST_PATH, value=[*entries]))
    return fake


async def test_connect_hub_with_cameras_listed_apart() -> None:
    """Test that a hub comes with the cameras it lists apart from its child list.

    Each one is a device of the hub known by its entry alone, within reach
    and named by its alias. The list is kept in the snapshot of the hub, and
    its devices count among those of the hub.
    """
    transport, hub = await attach(GENERAL_HUB)
    fake = transport.device
    garden_entry, porch_entry = _apart(fake)

    # The components are only read for devices of the child list.
    assert _methods(fake) == HUB_NEGOTIATION[:-1]
    assert fake.requests(GENERAL_CAMERAS.method)[0].params == {
        "general_camera_manage": {"paired_general_device_list": {}}
    }
    assert _ids(hub.children) == [GARDEN_APART, PORCH_APART]
    assert all(child.general for child in hub.children)
    assert not hub.general
    assert hub.changes == TapoKasaChildChanges(added=hub.children, complete=False)
    assert hub.list_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )
    assert not hub.general_refused
    assert hub.snapshot.get(GENERAL_CAMERAS, *GENERAL_LIST_PATH) == [
        garden_entry,
        porch_entry,
    ]
    assert child_ids(hub.snapshot) == {GARDEN_APART, PORCH_APART}

    garden, porch = hub.children
    info = garden.info
    assert info.parent_id == hub.info.device_id
    assert info.mac == "02:00:00:00:c2:60"
    assert (info.model, info.name, info.device_type) == (
        "C260",
        "Garden camera",
        "SMART.IPCAMERA",
    )
    assert info.kind is TapoKasaDeviceKind.CAMERA
    assert info.dialect is TapoKasaDialect.CAMERA
    assert info.category == "camera"
    assert (info.hw_version, info.sw_version) == (None, None)
    assert info.components == {}
    assert info.battery_powered is False
    assert garden.protocol is hub.protocol
    assert garden.connection is hub.connection
    assert garden.children == ()
    assert garden.online is True
    assert garden.entry == garden_entry
    assert garden.snapshot.values == {GENERAL_ENTRY.key: garden_entry}
    assert garden.snapshot.get(GENERAL_ENTRY, "hub_storage_enabled") is True
    assert garden.list_state is None
    assert garden.general_state is None
    assert porch.info.name == "Porch camera"
    assert porch.snapshot.get(GENERAL_ENTRY, "plan_24h_record") is True


async def test_camera_listed_apart_is_sent_nothing() -> None:
    """Test that no request goes to a camera a hub lists apart from its child list.

    Its refresh gives the entry of the latest list of the hub without any
    traffic, and any request to it is refused without any traffic either:
    the hub is taken to refuse every request relayed to it.
    """
    transport, hub = await attach(GENERAL_HUB)
    fake = transport.device
    garden = hub.children[0]
    sent = len(transport.sent)

    snapshot = await garden.async_refresh()

    assert snapshot.info is garden.info
    assert snapshot.values == {GENERAL_ENTRY.key: _apart(fake)[0]}
    for request in (
        garden.async_call("getLensMaskConfig", {"lens_mask": {"name": ["info"]}}),
        garden.async_call("setLedStatus", {"led": {"config": {"enabled": "off"}}}),
        garden.async_native("get", {"led": {"name": ["config"]}}),
        garden.async_read_now(LED),
    ):
        with pytest.raises(TapoKasaMethodError):
            await request
    assert len(transport.sent) == sent

    await hub.async_refresh()
    await garden.async_refresh()

    assert fake.relays() == []
    assert garden.backoff == {}


async def test_cameras_listed_apart_are_a_slow_read() -> None:
    """Test that the cameras listed apart are read in turn with the slow reads.

    The read names the hub as its owner, after its child list.
    """
    transport, hub = await attach(GENERAL_HUB)
    start = len(transport.sent)

    with patch.object(
        hub.protocol, "async_query", wraps=hub.protocol.async_query
    ) as query:
        await hub.async_refresh()

    (call,) = (
        call
        for call in query.call_args_list
        if call.args[0][0].method == GENERAL_CAMERAS.method
    )
    ((request,),) = call.args
    assert (request.method, request.params) == (
        GENERAL_CAMERAS.method,
        GENERAL_CAMERAS.params,
    )
    assert call.kwargs == {
        "priority": TapoKasaPriority.SLOW,
        "timeout": SLOW_READ_TIMEOUT,
        "owner": hub.info.device_id,
    }
    assert (
        _sent(transport, "getChildDeviceList", start)[0]
        < _sent(transport, GENERAL_CAMERAS.method, start)[0]
    )


async def test_slow_list_of_cameras_listed_apart(clock: list[float]) -> None:
    """Test a hub that answers its cameras listed apart later than a slow read may take.

    The read is cut at the time limit of slow reads, which tells nothing of
    the cameras: they stay within reach. The state poll goes on, and the
    hub keeps its session. The read counts as failed: the refreshes within
    its hold do not send it again, and the first one after the hold reads
    the list in full.
    """
    transport, hub = await attach(GENERAL_HUB)
    resets = transport.resets
    gate = transport.device.gate(GENERAL_CAMERAS.method)
    start = len(transport.sent)

    refresh = asyncio.create_task(hub.async_refresh())
    await _until(lambda: bool(_sent(transport, GENERAL_CAMERAS.method, start)))
    _elapse(SLOW_READ_TIMEOUT)
    await _until(refresh.done)
    gate.set()
    await refresh

    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )
    assert hub.backoff[GENERAL_CAMERAS.key] == TapoKasaBackoff(
        failures=1, retry_in=device_module._BACKOFF
    )
    assert all(child.online for child in hub.children)
    assert transport.resets == resets
    assert unlocked(hub)

    clock[0] += device_module._BACKOFF - 1
    await hub.async_refresh()
    assert len(_sent(transport, GENERAL_CAMERAS.method, start)) == 1
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=2, pending_removal=0
    )

    clock[0] += 1
    await hub.async_refresh()
    assert len(_sent(transport, GENERAL_CAMERAS.method, start)) == 2
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )
    assert GENERAL_CAMERAS.key not in hub.backoff


async def test_dropped_list_of_cameras_listed_apart() -> None:
    """Test that a list whose turn did not come in time tells nothing of the cameras."""
    transport, hub = await attach(GENERAL_HUB)
    query = hub.protocol.async_query

    async def drop(requests: list[TapoKasaRequest], **options: Any) -> Any:
        """Drop the read of the cameras listed apart, and run any other query."""
        if requests[0].method == GENERAL_CAMERAS.method:
            raise TapoKasaDroppedError
        return await query(requests, **options)

    with patch.object(hub.protocol, "async_query", drop):
        await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert _ids(hub.children) == [GARDEN_APART, PORCH_APART]
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )
    assert len(transport.device.requests(GENERAL_CAMERAS.method)) == 1


async def test_camera_listed_apart_vanishes() -> None:
    """Test that a camera listed apart is removed after three complete lists without it.

    It goes out of reach at the first of them and stays a device of the hub
    until the last one, and comes back as a new device once listed again.
    """
    transport, hub = await attach(GENERAL_HUB)
    fake = transport.device
    garden, porch = hub.children
    garden_entry = _edit_apart(fake, lambda entries: entries[1:])[0]

    for _ in range(REMOVAL_LISTS - 1):
        await hub.async_refresh()
        assert hub.changes == TapoKasaChildChanges(complete=False)
        assert hub.children == (garden, porch)
        assert garden.online is False
        assert porch.online is True
        assert hub.general_state == TapoKasaListState(
            complete=True, incomplete_in_row=0, pending_removal=1
        )
        assert child_ids(hub.snapshot) == {PORCH_APART}

    await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(removed=(GARDEN_APART,), complete=False)
    assert hub.children == (porch,)
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )

    _edit_apart(fake, lambda entries: [garden_entry, *entries])
    await hub.async_refresh()

    (back,) = hub.changes.added
    assert back is not garden
    assert back.general
    assert back.online is True
    assert hub.children == (porch, back)


async def test_camera_listed_apart_back_starts_its_count_over() -> None:
    """Test that a camera listed again, even in a list cut short, needs three more lists."""
    transport, hub = await attach(GENERAL_HUB)
    fake = transport.device
    garden = hub.children[0]
    garden_entry = _edit_apart(fake, lambda entries: entries[1:])[0]
    await hub.async_refresh()
    await hub.async_refresh()

    _edit_apart(fake, lambda entries: [garden_entry, "noise", *entries])
    await hub.async_refresh()
    assert garden.online is True
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )

    _edit_apart(fake, lambda entries: entries[2:])
    for _ in range(REMOVAL_LISTS - 1):
        await hub.async_refresh()
        assert garden in hub.children
    await hub.async_refresh()
    assert hub.changes.removed == (GARDEN_APART,)


async def test_camera_listed_apart_appears() -> None:
    """Test that a camera the hub lists apart later is added at the next list."""
    fake = FakeDevice.load(GENERAL_HUB)
    porch_entry = _edit_apart(fake, lambda entries: entries[:1])[1]
    transport, hub = await attach(fake)
    (garden,) = hub.children

    _edit_apart(fake, lambda entries: [*entries, porch_entry])
    await hub.async_refresh()

    (porch,) = hub.changes.added
    assert hub.changes.removed == ()
    assert hub.children == (garden, porch)
    assert porch.general
    assert porch.info.device_id == PORCH_APART
    assert child_ids(hub.snapshot) == {GARDEN_APART, PORCH_APART}
    assert len(transport.device.requests(GENERAL_CAMERAS.method)) == 2


async def test_cameras_listed_apart_in_an_answer_that_omits_the_list() -> None:
    """Test a hub whose section of the cameras listed apart leaves the list out.

    The answer stands for an empty list read in full: no camera is adopted
    at connection, and once the cameras are known, they go out of reach at
    the first such answer and are removed after three of them, the list
    kept in the snapshot being empty.
    """
    fake = FakeDevice.load(GENERAL_HUB)
    listing = fake.responses[GENERAL_CAMERAS.method]
    fake.set(GENERAL_CAMERAS.method, general_without_list())

    _, hub = await attach(fake)

    assert hub.children == ()
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )
    assert child_ids(hub.snapshot, general=True) == frozenset()

    fake.set(GENERAL_CAMERAS.method, listing)
    await hub.async_refresh()
    garden, porch = hub.children

    fake.set(GENERAL_CAMERAS.method, general_without_list())
    for _ in range(REMOVAL_LISTS - 1):
        await hub.async_refresh()
        assert hub.children == (garden, porch)
        assert garden.online is porch.online is False
        assert hub.general_state == TapoKasaListState(
            complete=True, incomplete_in_row=0, pending_removal=2
        )
    await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(
        removed=(GARDEN_APART, PORCH_APART), complete=False
    )
    assert hub.children == ()
    assert hub.snapshot.get(GENERAL_CAMERAS, *GENERAL_LIST_PATH) == []
    assert child_ids(hub.snapshot, general=True) == frozenset()


def _warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return the records of a warning or above that no allowance covers."""
    return [record for record in logged(caplog) if record.levelno >= logging.WARNING]


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"general_camera_manage": []},
        nest(*GENERAL_LIST_PATH, value=None),
        nest(*GENERAL_LIST_PATH, value={}),
    ],
)
async def test_cameras_listed_apart_without_a_list(
    caplog: pytest.LogCaptureFixture, clock: list[float], answer: JsonObject
) -> None:
    """Test that an answer without the list of the cameras is a failed read of them.

    Neither an answer without the section of these cameras nor one whose
    list member is no list holds the list: it tells nothing of the cameras
    and holds the read back as a refusal does, which is logged at debug
    level, the hub being asked again once the hold passed and not before.

    At connection no camera is adopted, and the child list, which the hub
    answers without the list itself, is not read in full either. Once the
    cameras are known, they stay within reach for as long as the answers
    say nothing, the hold growing at each of them.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    fake = FakeDevice.load(GENERAL_HUB)
    listing = fake.responses[GENERAL_CAMERAS.method]
    fake.set(GENERAL_CAMERAS.method, answer)

    _, hub = await attach(fake)

    assert hub.children == ()
    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )
    assert child_ids(hub.snapshot) is None
    assert hub.backoff[GENERAL_CAMERAS.key] == TapoKasaBackoff(
        failures=1, retry_in=device_module._BACKOFF
    )
    assert apart_refusals(caplog) == [logging.DEBUG]
    assert (
        f"{APART_REFUSAL} ({TapoKasaResponseError()}): asked again in "
        f"{device_module._BACKOFF} seconds"
    ) in caplog.messages

    fake.set(GENERAL_CAMERAS.method, listing)
    clock[0] += device_module._BACKOFF - 1
    await hub.async_refresh()
    assert hub.children == ()
    assert len(fake.requests(GENERAL_CAMERAS.method)) == 1
    clock[0] += 1
    await hub.async_refresh()
    garden, porch = hub.children
    assert len(fake.requests(GENERAL_CAMERAS.method)) == 2
    assert GENERAL_CAMERAS.key not in hub.backoff
    stored = hub.snapshot.get(GENERAL_CAMERAS)

    fake.set(GENERAL_CAMERAS.method, answer)
    for count in range(1, 5):
        clock[0] += device_module._MAX_HOLD
        await hub.async_refresh()
        assert hub.changes == TapoKasaChildChanges(complete=False)
        assert hub.children == (garden, porch)
        assert garden.online is porch.online is True
        assert hub.general_state == TapoKasaListState(
            complete=False, incomplete_in_row=count, pending_removal=0
        )
        assert hub.backoff[GENERAL_CAMERAS.key] == TapoKasaBackoff(
            failures=count, retry_in=count * device_module._BACKOFF
        )
        assert hub.snapshot.get(GENERAL_CAMERAS) == stored
    await hub.async_refresh()

    assert len(fake.requests(GENERAL_CAMERAS.method)) == 6
    assert not _warnings(caplog)


@pytest.mark.parametrize(
    ("edit", "malformed"),
    [
        (lambda entries: [*entries, entries[0]], False),
        (lambda entries: [*entries, "noise"], False),
        (lambda entries: [*entries, {"alias": "Shed camera"}], True),
        (lambda entries: [*entries, {"device_id": 5}], True),
        (lambda entries: [*entries, {"device_id": None}], True),
    ],
    ids=[
        "twice",
        "not an object",
        "without identifier",
        "identifier not a text",
        "identifier null",
    ],
)
async def test_cameras_listed_apart_in_a_list_cut_short(
    caplog: pytest.LogCaptureFixture,
    edit: Callable[[list[Any]], list[Any]],
    malformed: bool,
) -> None:
    """Test that a list with an element naming no camera of its own is not read in full.

    The cameras it names are kept up to date, none is added or counted
    against, and the latest list read in full stays in the snapshot. As
    for the child list, the list left incomplete is logged at debug level
    at each read, and an object naming no camera by a text is logged once
    at warning level as malformed, however many lists hold it.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach(GENERAL_HUB)
    fake = transport.device
    garden, porch = hub.children
    stored = hub.snapshot.get(GENERAL_CAMERAS)
    _edit_apart(fake, lambda entries: edit([{**entries[0], "alias": "Shed"}]))

    await hub.async_refresh()
    await hub.async_refresh()

    assert [
        record.levelno
        for record in caplog.records
        if record.getMessage() == MALFORMED_ID
    ] == ([logging.WARNING] if malformed else [])
    assert [
        record.levelno
        for record in caplog.records
        if record.getMessage() == f"List of {GENERAL_CAMERAS.method} left incomplete "
        "by the device"
    ] == [logging.DEBUG] * 2

    assert hub.children == (garden, porch)
    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert garden.info.name == "Shed"
    assert porch.online is True
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=2, pending_removal=0
    )
    assert hub.snapshot.get(GENERAL_CAMERAS) == stored


async def test_camera_listed_apart_with_a_malformed_identifier(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a camera listed apart with a malformed identifier is left out.

    The list is still read in full, so the camera it no longer names is
    counted against.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach(GENERAL_HUB)
    garden, porch = hub.children
    _edit_apart(
        transport.device,
        lambda entries: [entries[0] | {"device_id": "not-an-identifier"}, entries[1]],
    )

    await hub.async_refresh()

    assert hub.children == (garden, porch)
    assert garden.online is False
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=1
    )
    assert "its identifier is malformed" in caplog.text
    assert "not-an-identifier" not in caplog.text


async def test_cameras_listed_apart_beyond_any_hub() -> None:
    """Test that a list longer than any hub pairs adds none of its cameras."""
    fake = FakeDevice.load(GENERAL_HUB)
    _edit_apart(
        fake,
        lambda entries: [
            entries[0] | {"device_id": f"{index:040X}"} for index in range(257)
        ],
    )

    _, hub = await attach(fake)

    assert hub.children == ()
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )


async def test_cameras_listed_apart_within_the_most_devices_a_hub_pairs() -> None:
    """Test that the cameras listed apart are adopted only while the hub has room.

    A camera beyond the most devices a hub pairs waits until one no longer
    listed is removed.
    """
    with patch.object(device_module, "MAX_CHILDREN", 1):
        transport, hub = await attach(GENERAL_HUB)
        (garden,) = hub.children
        assert garden.info.device_id == GARDEN_APART

        await hub.async_refresh()
        assert hub.children == (garden,)

        _edit_apart(transport.device, lambda entries: entries[1:])
        for _ in range(REMOVAL_LISTS):
            await hub.async_refresh()
        assert hub.changes == TapoKasaChildChanges(
            removed=(GARDEN_APART,), complete=False
        )
        await hub.async_refresh()

    assert _ids(hub.changes.added) == [PORCH_APART]


@pytest.mark.parametrize(
    ("device_type", "kind"),
    [
        ("SMART.TAPODOORBELL", TapoKasaDeviceKind.DOORBELL),
        ("SMART.IPCAMERA", TapoKasaDeviceKind.CAMERA),
        (None, TapoKasaDeviceKind.CAMERA),
        ("SMART.TAPOHUB", None),
    ],
)
async def test_family_of_a_camera_listed_apart(
    caplog: pytest.LogCaptureFixture,
    device_type: str | None,
    kind: TapoKasaDeviceKind | None,
) -> None:
    """Test that a camera or a doorbell listed apart is driven, and a hub is not.

    A family not driven is logged once, and the device stays out however
    many lists hold it.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    fake = FakeDevice.load(GENERAL_HUB)
    _apart(fake)[0]["device_type"] = device_type

    _, hub = await attach(fake)
    await hub.async_refresh()

    assert [child.info.kind for child in hub.children][:-1] == (
        [] if kind is None else [kind]
    )
    assert caplog.text.count(
        f"Device of family {device_type} listed apart by a hub left to the hub"
    ) == (kind is None)


async def test_camera_listed_apart_follows_its_entry() -> None:
    """Test that a camera listed apart takes what the latest list says of it.

    Its name, address and settings change in place, and it stays the same
    device.
    """
    transport, hub = await attach(GENERAL_HUB)
    garden = hub.children[0]
    _apart(transport.device)[0] |= {
        "alias": "Garden gate",
        "mac": "02-00-00-00-C2-6F",
        "plan_24h_record": True,
    }

    await hub.async_refresh()

    assert hub.children[0] is garden
    assert garden.info.name == "Garden gate"
    assert garden.info.mac == "02:00:00:00:c2:6f"
    assert garden.info.device_id == GARDEN_APART
    assert garden.snapshot.get(GENERAL_ENTRY, "plan_24h_record") is True


@pytest.mark.parametrize("code", sorted(REQUEST_REFUSALS))
async def test_cameras_listed_apart_refused_for_good_at_the_connection(
    caplog: pytest.LogCaptureFixture, clock: list[float], code: int
) -> None:
    """Test that a hub refusing the cameras listed apart at the connection is not asked again.

    A refusal of the method or of its parameters before any answer tells
    that the hub does not have the list: however many refreshes follow,
    hours apart, the hub is not asked for it again, no camera comes even
    once the hub would list some, and no hold of the read is reported. The
    list is never read in full, and leaves the snapshot. The refusal is
    logged once, at debug level, and nothing is logged as a warning.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    fake = FakeDevice.load(GENERAL_HUB)
    listing = fake.responses[GENERAL_CAMERAS.method]
    fake.set(GENERAL_CAMERAS.method, code)

    _, hub = await attach(fake)

    assert hub.general_refused
    assert GENERAL_CAMERAS.key not in hub.backoff

    fake.set(GENERAL_CAMERAS.method, listing)
    for _ in range(HOURLY_REFRESHES):
        clock[0] += HOUR
        await hub.async_refresh()

    assert len(fake.requests(GENERAL_CAMERAS.method)) == 1
    assert hub.children == ()
    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert hub.general_refused
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=HOURLY_REFRESHES + 1, pending_removal=0
    )
    assert GENERAL_CAMERAS.key not in hub.backoff
    assert GENERAL_CAMERAS.key not in hub.snapshot.values
    assert child_ids(hub.snapshot, general=True) is None
    assert apart_refusals(caplog) == [logging.DEBUG]
    assert not _warnings(caplog)


def _refuse_apart_batch(fake: FakeDevice, codes: Callable[[], int]) -> list[JsonObject]:
    """Make a camera hub answer the batch carrying the cameras listed apart with a code.

    Only a batch that carries that read alone is refused, with the code
    the callable gives at each such batch, 0 letting it through; every
    other batch is let through. The batches refused or let through that way
    are returned as they come.
    """
    carried: list[JsonObject] = []

    def answer(params: object) -> int:
        """Refuse a batch that carries the read of the cameras listed apart alone."""
        batch = as_object(params)
        if [request["method"] for request in batch.get("requests", ())] != [
            GENERAL_CAMERAS.method
        ]:
            return 0
        carried.append(batch)
        return codes()

    fake.set(BATCH, answer)
    return carried


@pytest.mark.parametrize("code", sorted(REQUEST_REFUSALS - RETRYABLE_CODES))
async def test_cameras_listed_apart_refused_for_good_as_a_whole_batch(
    caplog: pytest.LogCaptureFixture, clock: list[float], code: int
) -> None:
    """Test a hub that refuses the batch carrying the cameras listed apart at the connection.

    The camera dialect sends that read alone in a batch, which a hub may
    refuse as a whole: the code of a method or of parameters it does not
    know refuses the list for good there as well, without the read being
    sent again, any hold reported or any further read for hours, and is
    logged once, at debug level, with no warning.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    fake = FakeDevice.load(GENERAL_HUB)
    carried = _refuse_apart_batch(fake, lambda: code)

    _, hub = await attach(fake)

    assert hub.general_refused
    assert GENERAL_CAMERAS.key not in hub.backoff

    for _ in range(HOURLY_REFRESHES):
        clock[0] += HOUR
        await hub.async_refresh()

    assert len(carried) == 1
    assert not fake.requests(GENERAL_CAMERAS.method)
    assert hub.children == ()
    assert hub.general_refused
    assert GENERAL_CAMERAS.key not in hub.backoff
    assert apart_refusals(caplog) == [logging.DEBUG]
    assert not _warnings(caplog)


@pytest.mark.parametrize("code", [CODE_PROTOCOL_FORMAT, CODE_UNSPECIFIC])
async def test_cameras_listed_apart_batch_on_a_lost_session(
    caplog: pytest.LogCaptureFixture, code: int
) -> None:
    """Test a hub that answers the batch carrying the cameras listed apart with a lost session.

    At the top of the answer of a batch, such a code tells a lost session,
    even one that a method answers when it refuses its parameters: the
    read is sent again on a new session, which the hub answers, and is no
    refusal of the list. Nothing is logged as a warning.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    fake = FakeDevice.load(GENERAL_HUB)
    codes = iter([code])
    carried = _refuse_apart_batch(fake, lambda: next(codes, 0))

    transport, hub = await attach(fake)

    assert len(carried) == 2
    assert transport.resets == 1
    assert not hub.general_refused
    assert GENERAL_CAMERAS.key not in hub.backoff
    assert _ids(hub.children) == [GARDEN_APART, PORCH_APART]
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )
    assert not apart_refusals(caplog)
    assert not _warnings(caplog)


@pytest.mark.parametrize("code", [CODE_PROTOCOL_FORMAT, CODE_UNSPECIFIC])
async def test_cameras_listed_apart_batch_on_a_lasting_lost_session(
    caplog: pytest.LogCaptureFixture, clock: list[float], code: int
) -> None:
    """Test a hub that keeps answering the batch carrying the cameras listed apart with a lost session.

    A read that keeps getting the code on every new session fails as a lost
    session, which holds the read back as any failure rather than refuse
    the list: the hub is asked again once the hold passed, and the
    cameras come once it answers.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    fake = FakeDevice.load(GENERAL_HUB)
    lasting = [True]
    carried = _refuse_apart_batch(fake, lambda: code if lasting[0] else 0)

    _, hub = await attach(fake)

    assert not hub.general_refused
    assert hub.backoff[GENERAL_CAMERAS.key] == TapoKasaBackoff(
        failures=1, retry_in=device_module._BACKOFF
    )
    assert hub.children == ()
    asked = len(carried)
    lasting[0] = False
    clock[0] += device_module._BACKOFF - 1
    await hub.async_refresh()
    assert len(carried) == asked

    clock[0] += 1
    await hub.async_refresh()

    assert len(carried) == asked + 1
    assert not hub.general_refused
    assert GENERAL_CAMERAS.key not in hub.backoff
    assert _ids(hub.children) == [GARDEN_APART, PORCH_APART]
    assert apart_refusals(caplog) == [logging.DEBUG]
    assert not _warnings(caplog)


async def test_new_connection_asks_again_for_the_cameras_listed_apart() -> None:
    """Test that a new connection asks a hub that refused the cameras listed apart again.

    The refusal for good holds for the connection it came on alone: a hub
    connected again is asked at once, and the cameras it lists then come.
    """
    fake = FakeDevice.load(GENERAL_HUB)
    listing = fake.responses[GENERAL_CAMERAS.method]
    fake.set(GENERAL_CAMERAS.method, UNSUPPORTED)
    _, refused = await attach(fake)
    fake.set(GENERAL_CAMERAS.method, listing)

    _, hub = await attach(fake)

    assert refused.general_refused
    assert len(fake.requests(GENERAL_CAMERAS.method)) == 2
    assert not hub.general_refused
    assert _ids(hub.children) == [GARDEN_APART, PORCH_APART]
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )


@pytest.mark.parametrize("change", ["firmware", "components"])
async def test_change_asks_again_for_the_cameras_listed_apart(change: str) -> None:
    """Test that a hub that refused the cameras listed apart is asked again once it changed.

    A new firmware, which a refresh reads in the identity of the hub, or new
    components given to the device object, which the client reads at the
    connection alone, may bring the list: either starts the read over, so
    that the refresh that reads the new firmware, or the first one after the
    new components, asks for the list at once, on the same connection, and
    the cameras the hub lists then come.
    """
    fake = FakeDevice.load(GENERAL_HUB)
    listing = fake.responses[GENERAL_CAMERAS.method]
    fake.set(GENERAL_CAMERAS.method, UNSUPPORTED)
    _, hub = await attach(fake)
    fake.set(GENERAL_CAMERAS.method, listing)
    await hub.async_refresh()
    assert len(fake.requests(GENERAL_CAMERAS.method)) == 1

    if change == "firmware":
        fake.identity["sw_version"] = NEW_HUB_FIRMWARE
    else:
        hub.info = replace(
            hub.info, components={**hub.info.components, EXTRA_COMPONENT: 1}
        )
    await hub.async_refresh()

    assert len(fake.requests(GENERAL_CAMERAS.method)) == 2
    assert not hub.general_refused
    assert _ids(hub.children) == [GARDEN_APART, PORCH_APART]
    assert _ids(hub.changes.added) == [GARDEN_APART, PORCH_APART]
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )


@pytest.mark.parametrize("failure", ["timeout", "unknown code", "unusable answer"])
async def test_cameras_listed_apart_refused_after_a_failure_at_the_connection(
    caplog: pytest.LogCaptureFixture, clock: list[float], failure: str
) -> None:
    """Test a hub that fails the cameras listed apart at the connection, then refuses them.

    The failure holds the read back as any other: the hub is not asked
    again within the hold, and is once it has passed. Not having answered
    the list on that connection yet, a hub that then refuses the method
    refuses it for good: the failures before leave no hold behind, and the
    hub is asked nothing more for hours. Nothing is logged as a warning.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    fake = FakeDevice.load(GENERAL_HUB)
    failing = [True]

    def answer(_params: object) -> FakeResult:
        """Fail the read of the cameras listed apart while failing holds, then refuse it."""
        if not failing[0]:
            return UNSUPPORTED
        if failure == "timeout":
            raise TimeoutError
        return UNKNOWN_CODE if failure == "unknown code" else {}

    fake.set(GENERAL_CAMERAS.method, answer)
    _, hub = await attach(fake)

    assert hub.backoff[GENERAL_CAMERAS.key] == TapoKasaBackoff(
        failures=1, retry_in=device_module._BACKOFF
    )
    assert not hub.general_refused
    asked = len(fake.requests(GENERAL_CAMERAS.method))
    failing[0] = False
    clock[0] += device_module._BACKOFF - 1
    await hub.async_refresh()
    assert len(fake.requests(GENERAL_CAMERAS.method)) == asked

    clock[0] += 1
    await hub.async_refresh()

    assert len(fake.requests(GENERAL_CAMERAS.method)) == asked + 1
    assert hub.general_refused
    assert GENERAL_CAMERAS.key not in hub.backoff

    for _ in range(HOURLY_REFRESHES):
        clock[0] += HOUR
        await hub.async_refresh()

    assert len(fake.requests(GENERAL_CAMERAS.method)) == asked + 1
    assert hub.children == ()
    assert apart_refusals(caplog) == [logging.DEBUG] * 2
    assert not _warnings(caplog)


async def test_cameras_listed_apart_refused_after_a_read_dropped_at_the_connection() -> (
    None
):
    """Test a hub whose read of the cameras listed apart did not take place at the connection.

    A read whose turn did not come is no read: it holds nothing back, and
    the next refresh asks the hub, whose refusal of the method then, before
    any answer on the connection, is for good.
    """
    fake = FakeDevice.load(GENERAL_HUB)
    fake.set(GENERAL_CAMERAS.method, UNSUPPORTED)
    query = TapoKasaProtocol.async_query

    async def drop(
        protocol: TapoKasaProtocol, requests: list[TapoKasaRequest], **options: Any
    ) -> Any:
        """Drop the read of the cameras listed apart, and run any other query."""
        if requests[0].method == GENERAL_CAMERAS.method:
            raise TapoKasaDroppedError
        return await query(protocol, requests, **options)

    with patch.object(TapoKasaProtocol, "async_query", drop):
        _, hub = await attach(fake)

    assert not fake.requests(GENERAL_CAMERAS.method)
    assert not hub.general_refused
    assert GENERAL_CAMERAS.key not in hub.backoff

    await hub.async_refresh()
    await hub.async_refresh()

    assert len(fake.requests(GENERAL_CAMERAS.method)) == 1
    assert hub.general_refused
    assert GENERAL_CAMERAS.key not in hub.backoff


def _refuse_apart_after_an_answer(
    fake: FakeDevice, code: int, *, batch: bool
) -> tuple[list[bool], Callable[[], int]]:
    """Make a camera hub refuse the cameras listed apart with a code while a switch is on.

    The code comes in the answer of the method, or at the top of the answer
    of the batch that carries the read alone, without the read being sent
    again. The switch, on at first, and the count of the reads of the list
    sent since are returned; once the switch is off, the hub answers the
    list as before.
    """
    refusing = [True]
    if batch:
        carried = _refuse_apart_batch(fake, lambda: code if refusing[0] else 0)
        return refusing, lambda: len(carried)
    answer = fake.responses[GENERAL_CAMERAS.method]
    asked = len(fake.requests(GENERAL_CAMERAS.method))
    fake.set(GENERAL_CAMERAS.method, lambda _: code if refusing[0] else answer)
    return refusing, lambda: len(fake.requests(GENERAL_CAMERAS.method)) - asked


@pytest.mark.parametrize(
    ("batch", "code"),
    [
        *(
            pytest.param(False, code, id=f"answer{code}")
            for code in sorted(REQUEST_REFUSALS)
        ),
        *(
            pytest.param(True, code, id=f"batch{code}")
            for code in sorted(REQUEST_REFUSALS - RETRYABLE_CODES)
        ),
    ],
)
async def test_cameras_listed_apart_refused_after_an_answer(
    caplog: pytest.LogCaptureFixture, clock: list[float], batch: bool, code: int
) -> None:
    """Test that a hub refusing the cameras listed apart after an answer is asked again.

    A hub that answered the list on the connection has it: the code of a
    method or of parameters it does not know then tells nothing of the
    cameras, whether it comes in the answer of the method or at the top of
    the answer of the batch that carries the read. The cameras stay within
    reach as they are, and the read is held back as any refused read, the
    hold growing at each refusal in a row, until the hub answers again
    once the hold passed, which ends it. Each refusal is logged once, at
    debug level, and nothing is logged as a warning.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach(GENERAL_HUB)
    garden, porch = hub.children
    refusing, reads = _refuse_apart_after_an_answer(transport.device, code, batch=batch)

    await hub.async_refresh()

    assert reads() == 1
    assert not hub.general_refused
    assert hub.backoff[GENERAL_CAMERAS.key] == TapoKasaBackoff(
        failures=1, retry_in=device_module._BACKOFF
    )
    assert hub.children == (garden, porch)
    assert garden.online is porch.online is True

    clock[0] += device_module._BACKOFF - 1
    await hub.async_refresh()
    assert reads() == 1

    clock[0] += 1
    await hub.async_refresh()

    assert reads() == 2
    assert hub.backoff[GENERAL_CAMERAS.key] == TapoKasaBackoff(
        failures=2, retry_in=2 * device_module._BACKOFF
    )
    assert not hub.general_refused
    assert hub.children == (garden, porch)
    assert garden.online is porch.online is True

    refusing[0] = False
    clock[0] += 2 * device_module._BACKOFF
    await hub.async_refresh()

    assert reads() == 3
    assert GENERAL_CAMERAS.key not in hub.backoff
    assert not hub.general_refused
    assert hub.children == (garden, porch)
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )
    assert apart_refusals(caplog) == [logging.DEBUG] * 2
    assert not _warnings(caplog)


async def test_refused_for_good_puts_the_cameras_listed_apart_out_of_reach(
    clock: list[float],
) -> None:
    """Test that the cameras of a hub that no longer has their list go out of reach.

    A new firmware starts the read over: a hub that then refuses the list,
    before it answered it again, refused it for good. The cameras it listed
    stay devices of the hub however many refreshes follow, without being
    counted missing, since the refusal tells nothing of them, but go out
    of reach rather than show what the hub said before, and the list
    leaves the snapshot. Another firmware has the list read again, and the
    cameras it holds are within reach again.
    """
    transport, hub = await attach(GENERAL_HUB)
    fake = transport.device
    garden, porch = hub.children
    listing = fake.responses[GENERAL_CAMERAS.method]
    fake.set(GENERAL_CAMERAS.method, UNSUPPORTED)
    fake.identity["sw_version"] = NEW_HUB_FIRMWARE

    for _ in range(REMOVAL_LISTS + 1):
        clock[0] += HOUR
        await hub.async_refresh()

    assert hub.general_refused
    assert hub.children == (garden, porch)
    assert garden.online is porch.online is False
    assert GENERAL_CAMERAS.key not in hub.snapshot.values
    assert child_ids(hub.snapshot, general=True) is None
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=REMOVAL_LISTS + 1, pending_removal=0
    )
    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert len(fake.requests(GENERAL_CAMERAS.method)) == 2

    fake.set(GENERAL_CAMERAS.method, listing)
    fake.identity["sw_version"] = OTHER_HUB_FIRMWARE
    await hub.async_refresh()

    assert not hub.general_refused
    assert hub.children == (garden, porch)
    assert garden.online is porch.online is True
    assert child_ids(hub.snapshot, general=True) == {GARDEN_APART, PORCH_APART}
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )


@given(
    st.lists(st.sampled_from(READ_OUTCOMES), min_size=1, max_size=12),
    st.sets(st.integers(1, 11)),
)
def test_random_histories_of_a_refusal_of_the_cameras_listed_apart(
    outcomes: list[str], changes: set[int]
) -> None:
    """Test when a hub is asked for the cameras listed apart over any history of reads.

    The first outcome is the one of the read at the connection, and each
    other one of a refresh, which comes once the hold of a failed read has
    passed and may find a new firmware. A model of its own tells after
    each step whether the hub was asked, whether it refused the list for
    good and whether the read is held back: only a refusal of the method
    before any answer since the connection or the latest new firmware is
    for good, after which the hub is asked nothing until the next new
    firmware, and leaves no hold. Any other failure, and such a refusal
    after an answer, holds the read back. A read dropped before its turn
    is no read: it changes nothing.
    """
    now = [1000.0]

    async def scenario() -> None:
        """Connect a hub, then refresh it as the history says."""
        fake = FakeDevice.load(GENERAL_HUB)
        listing = fake.responses[GENERAL_CAMERAS.method]
        current = [""]
        asked = [0]
        query = TapoKasaProtocol.async_query

        def answer(_params: object) -> FakeResult:
            """Answer the read of the cameras listed apart as the history says."""
            match current[0]:
                case "answered":
                    return listing
                case "refused":
                    return UNSUPPORTED
                case "timeout":
                    raise TimeoutError
            return UNKNOWN_CODE

        async def counted(
            protocol: TapoKasaProtocol, requests: list[TapoKasaRequest], **options: Any
        ) -> Any:
            """Count the reads of the cameras listed apart, dropping them as told."""
            if requests[0].method == GENERAL_CAMERAS.method:
                asked[0] += 1
                if current[0] == "dropped":
                    raise TapoKasaDroppedError
            return await query(protocol, requests, **options)

        fake.set(GENERAL_CAMERAS.method, answer)
        hub: TapoKasaDevice | None = None
        answered = refused = held = False
        with patch.object(TapoKasaProtocol, "async_query", counted):
            for step, outcome in enumerate(outcomes):
                current[0] = outcome
                if step in changes:
                    fake.identity["sw_version"] = f"1.{step}.0 Build 260101 Rel.1"
                    answered = refused = held = False
                before = asked[0]
                if hub is None:
                    _, hub = await attach(fake)
                else:
                    now[0] += device_module._MAX_HOLD
                    await hub.async_refresh()

                assert asked[0] == before + (not refused)
                if not refused and outcome != "dropped":
                    if outcome == "answered":
                        answered, held = True, False
                    elif outcome == "refused" and not answered:
                        refused, held = True, False
                    else:
                        held = True
                assert hub.general_refused is refused
                assert (GENERAL_CAMERAS.key in hub.backoff) is held

    with patch.object(device_module, "monotonic", lambda: now[0]):
        asyncio.run(scenario())


async def test_refused_list_keeps_the_cameras_listed_apart(clock: list[float]) -> None:
    """Test that the cameras of a hub that starts refusing their list are kept as they are.

    However many refusals follow, each once the hold of the one before
    has passed, no camera is added or removed: those listed stay within
    reach with what the latest list said, and a camera the hub would list
    meanwhile waits. The latest list read in full stays in the snapshot
    until the read is given up, as any read refused that often. A new
    firmware has the list read at once, and the camera it adds comes.
    """
    transport, hub = await attach(GENERAL_HUB)
    fake = transport.device
    garden, porch = hub.children
    stored = hub.snapshot.get(GENERAL_CAMERAS)
    _edit_apart(
        fake,
        lambda entries: [
            *entries,
            entries[0] | {"device_id": SHED_APART, "alias": "Shed"},
        ],
    )
    edited = fake.responses[GENERAL_CAMERAS.method]
    fake.set(GENERAL_CAMERAS.method, UNSUPPORTED)

    for refusals in range(1, device_module._MAX_FAILURES):
        clock[0] += device_module._MAX_HOLD
        await hub.async_refresh()

        assert hub.children == (garden, porch)
        assert garden.online is porch.online is True
        assert hub.changes == TapoKasaChildChanges(complete=False)
        assert hub.general_state == TapoKasaListState(
            complete=False, incomplete_in_row=refusals, pending_removal=0
        )
        assert hub.snapshot.get(GENERAL_CAMERAS) == stored
    clock[0] += device_module._MAX_HOLD
    await hub.async_refresh()

    assert len(fake.requests(GENERAL_CAMERAS.method)) == 1 + device_module._MAX_FAILURES
    assert GENERAL_CAMERAS.key not in hub.snapshot.values
    assert hub.children == (garden, porch)
    assert garden.online is porch.online is True
    assert garden.snapshot.get(GENERAL_ENTRY, "alias") == "Garden camera"

    fake.set(GENERAL_CAMERAS.method, edited)
    fake.identity["sw_version"] = "1.6.0 Build 260101 Rel.10000n"
    await hub.async_refresh()

    assert _ids(hub.children) == [GARDEN_APART, PORCH_APART, SHED_APART]
    assert child_ids(hub.snapshot, general=True) == {
        GARDEN_APART,
        PORCH_APART,
        SHED_APART,
    }
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )
    assert not hub.backoff


@pytest.mark.parametrize(
    "failure",
    [
        [UNKNOWN_CODE],
        [CODE_DEVICE_TIMEOUT],
        [TapoKasaRetryableError()] * 2,
        lost(),
        [TapoKasaResponseError()],
    ],
    ids=["unknown code", "device timeout", "session lost", "connection", "malformed"],
)
async def test_list_of_cameras_listed_apart_failing(
    caplog: pytest.LogCaptureFixture, clock: list[float], failure: list[FakeFailure]
) -> None:
    """Test that a list of the cameras listed apart that fails tells nothing of them.

    The failure is logged at debug level and holds the read back as any
    failed slow read: the refreshes within the hold do not send it again,
    and the first one after it reads the list in full.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach(GENERAL_HUB)
    garden, porch = hub.children
    start = len(transport.sent)
    await hub.async_refresh()
    index = _sent(transport, GENERAL_CAMERAS.method, start)[0] - start
    transport.fail(*[None] * index, *failure)

    await hub.async_refresh()

    assert hub.children == (garden, porch)
    assert garden.online is porch.online is True
    assert hub.changes == TapoKasaChildChanges(complete=False)
    assert hub.general_state == TapoKasaListState(
        complete=False, incomplete_in_row=1, pending_removal=0
    )
    assert hub.backoff[GENERAL_CAMERAS.key] == TapoKasaBackoff(
        failures=1, retry_in=device_module._BACKOFF
    )
    assert APART_REFUSAL in caplog.text
    asked = len(transport.device.requests(GENERAL_CAMERAS.method))

    clock[0] += device_module._BACKOFF - 1
    await hub.async_refresh()
    assert len(transport.device.requests(GENERAL_CAMERAS.method)) == asked

    clock[0] += 1
    await hub.async_refresh()
    assert len(transport.device.requests(GENERAL_CAMERAS.method)) == asked + 1
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )
    assert GENERAL_CAMERAS.key not in hub.backoff


async def test_list_of_cameras_listed_apart_with_refused_credentials() -> None:
    """Test that refused credentials on the list of the cameras listed apart fail the refresh."""
    transport, hub = await attach(GENERAL_HUB)
    start = len(transport.sent)
    await hub.async_refresh()
    index = _sent(transport, GENERAL_CAMERAS.method, start)[0] - start
    transport.fail(*[None] * index, TapoKasaAuthError())

    with pytest.raises(TapoKasaAuthError):
        await hub.async_refresh()


@pytest.mark.parametrize("fixture", ["hub_h200_empty", "hub_h200_sensors"])
@pytest.mark.parametrize("count", [None, 0, 2, 40])
async def test_cameras_listed_apart_whatever_the_announced_count(
    fixture: str, count: int | None
) -> None:
    """Test that both lists of a camera hub are read in full whatever its count.

    The count of devices a camera hub announces in its identity is no
    stand-in for either list: every device of the child list and every
    camera listed apart is adopted from its own list read in full.
    """
    fake = _with_cameras_apart(
        fixture,
        _camera_apart(GARDEN_APART),
        _camera_apart(PORCH_APART, alias="Porch camera"),
    )
    fake.identity.pop(CHILD_NUM, None)
    if count is not None:
        fake.identity[CHILD_NUM] = count
    listed = [entry["device_id"] for entry in _listed(fake)]

    _, hub = await attach(fake)

    assert sorted(_ids(hub.children)) == sorted([*listed, GARDEN_APART, PORCH_APART])
    assert hub.changes.complete is True
    assert _list_state(hub).complete is True
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )


async def test_camera_in_both_lists_is_adopted_once() -> None:
    """Test that a camera a hub lists twice is driven once, through the child list.

    The cameras only listed apart are adopted beside it.
    """
    camera_entry = _listed(FakeDevice.load("hub_h200"))[0]
    fake = _with_cameras_apart(
        "hub_h200",
        _camera_apart(camera_entry["device_id"]),
        _camera_apart(GARDEN_APART),
    )

    _, hub = await attach(fake)

    camera, sensor, garden = hub.children
    assert camera.info.device_id == camera_entry["device_id"]
    assert not camera.general
    assert camera.entry == camera_entry
    assert (garden.info.device_id, garden.general) == (GARDEN_APART, True)
    assert not sensor.general
    assert hub.changes == TapoKasaChildChanges(added=hub.children, complete=True)

    await hub.async_refresh()
    await camera.async_refresh()

    assert hub.changes == TapoKasaChildChanges(complete=True)
    assert hub.children == (camera, sensor, garden)
    assert fake.relays()


def _hold_in_child_list(fake: FakeDevice, device_id: str) -> None:
    """Make a fake camera hub list a camera in its child list, components included.

    The camera takes the entry and the components of the first camera of
    the list.
    """
    template = _listed(fake)[0]
    _edit_list(fake, lambda entries: [*entries, template | {"device_id": device_id}])
    _component_entries(fake).append(
        _component_entries(fake)[0] | {"device_id": device_id}
    )
    if "sum" in (answer := fake.responses[COMPONENT_LIST[fake.dialect]]):
        answer["sum"] += 1


async def test_camera_moving_to_the_child_list() -> None:
    """Test a camera a hub lists apart that a complete child list then holds.

    The device relayed to replaces it in the same refresh, so that the
    camera is driven once and never goes without a device, and the next
    refreshes change nothing.
    """
    fake = _with_cameras_apart(
        "hub_h200", _camera_apart(GARDEN_APART, device_model="C420")
    )
    _, hub = await attach(fake)
    garden = hub.children[-1]
    assert garden.general
    _hold_in_child_list(fake, GARDEN_APART)

    await hub.async_refresh()

    (moved,) = hub.changes.added
    assert hub.changes == TapoKasaChildChanges(
        added=(moved,), removed=(GARDEN_APART,), complete=True
    )
    assert moved.info.device_id == GARDEN_APART
    assert not moved.general
    assert moved in hub.children
    assert garden not in hub.children
    assert _ids(hub.children).count(GARDEN_APART) == 1
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )

    await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(complete=True)
    assert moved in hub.children


async def test_camera_leaving_the_child_list() -> None:
    """Test a camera of the child list that the hub then lists apart from it alone.

    The device relayed to goes out of reach and stays the only device of
    the camera until enough complete child lists missed it. The refresh
    that removes it adopts the camera listed apart in its place, so that
    the camera is driven once, and the next refreshes change nothing.
    """
    fake = _with_cameras_apart("hub_h200")
    _, hub = await attach(fake)
    camera = hub.children[0]
    device_id = camera.info.device_id
    assert not camera.general
    _edit_list(
        fake,
        lambda entries: [entry for entry in entries if entry["device_id"] != device_id],
    )
    _edit_apart(fake, lambda _: [_camera_apart(device_id)])

    for _ in range(REMOVAL_LISTS - 1):
        await hub.async_refresh()
        assert hub.changes == TapoKasaChildChanges(complete=True)
        assert camera in hub.children
        assert camera.online is False
        assert _ids(hub.children).count(device_id) == 1

    await hub.async_refresh()

    (moved,) = hub.changes.added
    assert hub.changes == TapoKasaChildChanges(
        added=(moved,), removed=(device_id,), complete=True
    )
    assert (moved.info.device_id, moved.general) == (device_id, True)
    assert moved.online is True
    assert camera not in hub.children
    assert _ids(hub.children).count(device_id) == 1
    assert hub.general_state == TapoKasaListState(
        complete=True, incomplete_in_row=0, pending_removal=0
    )

    await hub.async_refresh()

    assert hub.changes == TapoKasaChildChanges(complete=True)
    assert moved in hub.children


async def test_camera_listed_apart_in_a_child_list_cut_short() -> None:
    """Test a camera listed apart that child lists cut short hold as well.

    However many such lists come, it stays a camera listed apart, within
    reach and following the entry of its own list, which counts nothing
    against it. The first complete child list replaces it with the device
    relayed to.
    """
    fake = _with_cameras_apart(
        "hub_h200", _camera_apart(GARDEN_APART, device_model="C420")
    )
    _, hub = await attach(fake)
    garden = hub.children[-1]
    _hold_in_child_list(fake, GARDEN_APART)
    method = CHILD_LIST[fake.dialect]
    listing = fake.responses[method]
    fake.set(method, listing | {"sum": len(listing[CHILD_LIST_KEY]) + 1})
    _apart(fake)[0]["alias"] = "Garden gate"

    for count in range(1, REMOVAL_LISTS + 2):
        await hub.async_refresh()
        assert hub.changes == TapoKasaChildChanges(complete=False)
        assert hub.children[-1] is garden
        assert garden.online is True
        assert garden.info.name == "Garden gate"
        assert hub.list_state == TapoKasaListState(
            complete=False, incomplete_in_row=count, pending_removal=0
        )
        assert hub.general_state == TapoKasaListState(
            complete=True, incomplete_in_row=0, pending_removal=0
        )

    fake.set(method, listing)
    await hub.async_refresh()

    (moved,) = hub.changes.added
    assert hub.changes.removed == (GARDEN_APART,)
    assert (moved.info.device_id, moved.general) == (GARDEN_APART, False)
    assert garden not in hub.children


async def test_camera_listed_apart_waiting_for_its_components(
    clock: list[float],
) -> None:
    """Test a camera listed apart that a complete child list holds before its components.

    While the list of the components comes without the list itself, the
    children are kept as they are: the camera stays a camera listed apart,
    within reach, however many refreshes it takes. Once the hub lists the
    components, the device relayed to replaces it in a single refresh.
    """
    fake = _with_cameras_apart(
        "hub_h200", _camera_apart(GARDEN_APART, device_model="C420")
    )
    _, hub = await attach(fake)
    garden = hub.children[-1]
    _hold_in_child_list(fake, GARDEN_APART)
    method = COMPONENT_LIST[fake.dialect]
    components = fake.responses[method]
    fake.set(method, {"start_index": 0, "sum": 0})

    for _ in range(REMOVAL_LISTS + 1):
        await hub.async_refresh()
        clock[0] += 3600
        assert hub.changes == TapoKasaChildChanges(complete=False)
        assert hub.children[-1] is garden
        assert garden.online is True
        assert hub.general_state == TapoKasaListState(
            complete=True, incomplete_in_row=0, pending_removal=0
        )

    fake.set(method, components)
    await hub.async_refresh()

    (moved,) = hub.changes.added
    assert hub.changes.removed == (GARDEN_APART,)
    assert (moved.info.device_id, moved.general) == (GARDEN_APART, False)
    assert moved.info.components == hub.children[0].info.components
    assert garden not in hub.children


@pytest.mark.parametrize("fixture", ["hub_h100", "camera_c225", "hub_h500"])
async def test_cameras_listed_apart_only_asked_with_the_component(
    fixture: str,
) -> None:
    """Test that only a camera hub with the component is asked for cameras listed apart.

    A SMART hub and a camera never are, and neither is a camera hub
    without the component.
    """
    fake = FakeDevice.load(fixture)
    if fixture == "hub_h500":
        components = fake.responses["getAppComponentList"]
        assert isinstance(components, dict)
        components["app_component"]["app_component_list"] = [
            item
            for item in components["app_component"]["app_component_list"]
            if item["name"] != GENERAL_CAMERAS.component
        ]

    _, device = await attach(fake)
    await device.async_refresh()

    assert device.general_state is None
    assert not device.general_refused
    assert not fake.requests(GENERAL_CAMERAS.method)
    assert not any(child.general for child in device.children)


@given(
    st.lists(
        st.tuples(
            st.sampled_from(APART_ANSWERS),
            st.sets(st.sampled_from((GARDEN_APART, PORCH_APART, SHED_APART))),
        ),
        max_size=10,
    )
)
def test_random_histories_of_cameras_listed_apart(
    steps: list[tuple[str, set[str]]],
) -> None:
    """Test the cameras of a hub over any history of the list it keeps of them.

    A model of its own tells, after each answer, the cameras the hub drives
    in order, those within reach and the complete lists in a row each one
    missed: only a list in full adds or counts against a camera, any list
    keeps the cameras it names within reach, a section that leaves the list
    out lists no camera in full, and an answer without a list changes
    nothing, as a refusal of the method does from a hub that answered the
    list at the connection. Each answer comes once the hold of a failed
    read has passed.
    """
    now = [1000.0]

    async def scenario() -> None:
        """Refresh a hub whose list of the cameras listed apart changes in turn."""
        fake = FakeDevice.load(GENERAL_HUB)
        template = _apart(fake)[0]
        _, hub = await attach(fake)
        children, online = (
            [GARDEN_APART, PORCH_APART],
            {GARDEN_APART: True, PORCH_APART: True},
        )
        absent: dict[str, int] = {}
        incomplete = 0
        for answer, named in steps:
            now[0] += device_module._MAX_HOLD
            listed = set() if answer == "omitted" else named
            entries = [
                template | {"device_id": device_id} for device_id in sorted(listed)
            ]
            fake.set(
                GENERAL_CAMERAS.method,
                {
                    "complete": nest(*GENERAL_LIST_PATH, value=entries),
                    "cut": nest(*GENERAL_LIST_PATH, value=[*entries, "noise"]),
                    "omitted": general_without_list(),
                    "missing": {},
                    "failed": UNKNOWN_CODE,
                    "refused": UNSUPPORTED,
                }[answer],
            )

            await hub.async_refresh()

            complete = answer in ("complete", "omitted")
            if answer in ("complete", "cut"):
                for device_id in listed:
                    absent.pop(device_id, None)
                    online[device_id] = True
            if complete:
                for device_id in children:
                    if device_id not in listed:
                        absent[device_id] = absent.get(device_id, 0) + 1
                        online[device_id] = False
                gone = {
                    device_id
                    for device_id, count in absent.items()
                    if count >= REMOVAL_LISTS
                }
                children = [
                    *(device_id for device_id in children if device_id not in gone),
                    *(
                        device_id
                        for device_id in sorted(listed)
                        if device_id not in children
                    ),
                ]
                absent = {
                    device_id: count
                    for device_id, count in absent.items()
                    if device_id not in gone
                }
            incomplete = 0 if complete else incomplete + 1
            assert _ids(hub.children) == children
            assert all(child.general for child in hub.children)
            assert {child.info.device_id: child.online for child in hub.children} == {
                device_id: online[device_id] for device_id in children
            }
            assert hub.general_state == TapoKasaListState(
                complete=complete,
                incomplete_in_row=incomplete,
                pending_removal=len(absent),
            )

    with patch.object(device_module, "monotonic", lambda: now[0]):
        asyncio.run(scenario())


# The devices paired with a hub.


async def test_refresh_child(connect: Callable[..., Any]) -> None:
    """Test the snapshot of a camera read through the hub it is paired with."""
    wire, hub = await connect("hub_h200")
    camera = hub.children[0]
    fake = wire.device.children[camera.info.device_id]
    wire.device.wire.clear()
    hub_calls = len(wire.device.calls)

    snapshot = await camera.async_refresh()

    assert snapshot.info is camera.info
    assert set(snapshot.values) == CHILD_KEYS
    assert camera.info.parent_id == hub.info.device_id
    assert camera.info.name == "Garden camera"
    assert camera.info.mac == "02:00:00:00:c4:20"
    assert camera.info.battery_powered is True
    assert camera.info.kind is TapoKasaDeviceKind.CAMERA
    assert snapshot.get(
        DEVICE_INFO, "device_info", "basic_info", "battery_percent"
    ) == (64)
    assert snapshot.get(IMAGE, "image") == {"switch": {"ldc": "off"}}
    assert snapshot.get(ROTATION, "image") == {"switch": {"flip_type": "off"}}
    assert snapshot.get(LIGHT_FREQUENCY, "image") == {
        "common": {"light_freq_mode": "50"}
    }
    # The alarm of a paired camera tells its volume as a word, lists its
    # sirens by name and reports its status without the time left.
    assert snapshot.get(ALARM_CONFIG) == {
        "enabled": "off",
        "alarm_mode": ["siren"],
        "siren_type": "Siren",
        "light_type": "flicker",
        "siren_volume": "normal",
        "siren_duration": 5,
    }
    assert snapshot.get(SIREN_TYPES, "siren_type_list") == [
        "Siren",
        "Tone",
        "Red Alert",
    ]
    assert snapshot.get(SIREN_STATUS) == {"status": "off"}
    # Everything travelled inside the relay request of the hub.
    assert wire.device.wire
    assert all(
        request["params"]["requests"][0]["method"] == "controlChild"
        for request in wire.device.wire
    )
    assert len(wire.device.calls) == hub_calls
    asked = set(_methods(fake))
    assert {"getDeviceInfo", "getClockStatus", "getTimezone"} <= asked
    assert asked.isdisjoint(
        {
            "getConnectionType",
            "getDeviceIpAddress",
            "getDstRule",
            "getChildDeviceList",
            "getPresetConfig",
            "getAppComponentList",
            "getAlertConfig",
        }
    )
    # The last detection is read, the older reader of the alarm settings not.
    assert [call.params for call in fake.requests("getLastAlarmInfo")] == [
        LAST_ALARM.params
    ]
    assert snapshot.get(LAST_ALARM, "system", "last_alarm_info") == {
        "last_alarm_type": "motion",
        "last_alarm_time": "1766239201",
    }
    assert snapshot.get(ALARM_INFO) is None
    assert snapshot.get(FIRMWARE_LATEST, "cloud_config", "upgrade_info", "type") == 0


async def test_refresh_child_fails_without_identity(
    connect: Callable[..., Any],
) -> None:
    """Test that a child which does not answer its identity read fails the refresh."""
    wire, hub = await connect("hub_h200")
    camera = hub.children[0]
    wire.device.set("controlChild", -40101)

    with pytest.raises(TapoKasaDeviceError) as error:
        await camera.async_refresh()

    assert (error.value.code, error.value.method) == (-40101, "getDeviceInfo")
    assert set((await hub.async_refresh()).values) == HUB_KEYS


async def test_refresh_child_keeps_its_address(connect: Callable[..., Any]) -> None:
    """Test that the identity a child answers never changes how it is addressed."""
    wire, hub = await connect("hub_h200")
    camera = hub.children[0]
    address = camera.info.device_id
    _basic_info(wire.device.children[address]).update(
        dev_id="SOMETHING-ELSE", device_alias="Orchard camera", parent_device_id=None
    )

    await camera.async_refresh()
    await camera.async_refresh()

    assert camera.info.device_id == address
    assert camera.info.parent_id == hub.info.device_id
    assert camera.info.name == "Orchard camera"
    assert camera.info.category == "camera"


async def test_sub_ghz_child_reads(clock: list[float]) -> None:
    """Test the reads of a sub-GHz device: none at first, then on their intervals.

    Its state comes from the list of its hub, under the entry read.
    """
    transport, hub = await attach("hub_h100")
    child = _child(hub, "S200B")
    fake = transport.device.children[child.info.device_id]
    sent = len(transport.sent)

    snapshot = await child.async_refresh()
    assert len(transport.sent) == sent
    assert set(snapshot.values) == {CHILD_ENTRY.key}
    assert snapshot.get(CHILD_ENTRY, "model") == "S200B"

    snapshot = await child.async_refresh()
    assert len(transport.sent) == sent + 2
    assert set(_methods(fake)) == {*SUB_GHZ_METHODS, "get_double_click_info"}
    assert set(snapshot.values) == {
        CHILD_ENTRY.key,
        *SUB_GHZ_KEYS,
        "smart_double_click",
    }
    assert snapshot.get(SMART_CLOUD) is not None

    await child.async_refresh()
    assert len(transport.sent) == sent + 2
    clock[0] += 3600
    fake.calls.clear()
    await child.async_refresh()
    assert set(_methods(fake)) == {
        "get_connect_cloud_state",
        "get_fw_download_state",
        "get_double_click_info",
    }


@pytest.mark.parametrize(
    ("fixture", "model", "extra"),
    [
        ("hub_h100", "T310", set()),
        ("hub_h100", "S210", {"get_device_usage"}),
        ("hub_h100", "KE100", {"get_temperature_correction", "get_device_info"}),
        ("hub_kh100", "KE100", {"get_temperature_correction", "get_device_info"}),
        ("hub_kh100", "KE110", {"get_temperature_correction", "get_device_info"}),
    ],
)
async def test_sub_ghz_reads_by_components(
    fixture: str, model: str, extra: set[str]
) -> None:
    """Test that a sub-GHz device gets the reads its components call for.

    Only a radiator valve reads its own identity, for its modes and its
    schedule, and no sub-GHz device is sent the reads its hub answers for it.
    """
    transport, hub = await attach(fixture)
    child = _child(hub, model)
    fake = transport.device
    child_fake = fake.children[child.info.device_id]

    await child.async_refresh()
    snapshot = await child.async_refresh()

    assert set(_methods(child_fake)) == SUB_GHZ_METHODS | extra
    assert (SMART_CHILD_INFO.key in snapshot.values) is ("get_device_info" in extra)
    assert (SMART_TEMP_CORRECTION.key in snapshot.values) is (
        "get_temperature_correction" in extra
    )
    assert all(
        NEVER_TO_SUB_GHZ.isdisjoint(_methods(other)) or other is child_fake
        for other in fake.children.values()
    )


@pytest.mark.parametrize(
    ("model", "removed", "sent", "unsent"),
    [
        (
            "T310",
            {"firmware"},
            {"get_connect_cloud_state"},
            {"get_latest_fw", "get_fw_download_state"},
        ),
        ("KE110", {"boost_mode"}, {"get_device_info"}, set()),
        ("KE110", {"holdon_mode"}, {"get_device_info"}, set()),
        ("KE110", {"boost_mode", "holdon_mode"}, {"get_device_info"}, set()),
        (
            "KE110",
            {"boost_mode", "holdon_mode", "smart_control_schedule"},
            set(),
            {"get_device_info"},
        ),
    ],
)
async def test_sub_ghz_reads_gated_by_components(
    model: str, removed: set[str], sent: set[str], unsent: set[str]
) -> None:
    """Test that a sub-GHz device is only sent the gated reads its components allow.

    A device without the firmware component is asked for no firmware, and a
    radiator valve reads its own identity with a boost mode, a hold mode or a
    schedule of its own.
    """
    fake = FakeDevice.load("hub_h100" if model == "T310" else "hub_kh100")
    device_id = next(
        entry["device_id"] for entry in _listed(fake) if entry["model"] == model
    )
    for entry in _component_entries(fake):
        if entry["device_id"] == device_id:
            entry["component_list"] = [
                item for item in entry["component_list"] if item["id"] not in removed
            ]
    _, hub = await attach(fake)
    child = _child(hub, model)

    await child.async_refresh()
    await child.async_refresh()

    asked = set(_methods(fake.children[device_id]))
    assert sent <= asked
    assert unsent.isdisjoint(asked)


async def test_hub_reads_gated_by_components() -> None:
    """Test that a hub without the alarm and firmware components is not asked for them."""
    fake = FakeDevice.load("hub_h100")
    nego = fake.responses["component_nego"]
    assert isinstance(nego, dict)
    nego["component_list"] = [
        item
        for item in nego["component_list"]
        if item["id"] not in {"alarm", "firmware"}
    ]
    _, hub = await attach(fake)

    await hub.async_refresh()

    assert {
        "get_support_alarm_type_list",
        "get_alarm_configure",
        "get_latest_fw",
        "get_fw_download_state",
        "get_auto_update_info",
    }.isdisjoint(_methods(fake))
    assert "get_led_info" in _methods(fake)


def _sent_at(fake: FakeDevice, moment: TapoKasaReadMoment) -> int:
    """Return how many times a fake ran the reads kept out of the refresh for a moment."""
    return sum(
        len(fake.requests(query.method))
        for query, sent in UNREFRESHED_QUERIES.items()
        if sent is moment
    )


@pytest.mark.parametrize(
    ("fixture", "firmware"),
    [("hub_h200_sensors", "sw_version"), ("hub_h100", "fw_ver")],
)
async def test_reads_out_of_the_refresh_wait_for_their_moment(
    clock: list[float], fixture: str, firmware: str
) -> None:
    """Test that the reads kept out of the refresh are sent at their moment only.

    The components go at each connection and never in between, even once
    the device reports another firmware; the categories a hub pairs go when
    a pairing starts.
    """
    fake = FakeDevice.load(fixture)
    _, hub = await attach(fake)
    assert _sent_at(fake, TapoKasaReadMoment.CONNECTION) == 1
    assert _sent_at(fake, TapoKasaReadMoment.PAIRING) == 0

    fake.identity[firmware] = "9.9.9 Build 991231 Rel.99999"
    for _ in range(3):
        clock[0] += 86400
        await hub.async_refresh()
    assert hub.info.sw_version == "9.9.9 Build 991231 Rel.99999"
    assert _sent_at(fake, TapoKasaReadMoment.CONNECTION) == 1
    assert _sent_at(fake, TapoKasaReadMoment.PAIRING) == 0

    await hub.async_start_scan()
    assert _sent_at(fake, TapoKasaReadMoment.PAIRING) == 1
    await attach(fake)
    assert _sent_at(fake, TapoKasaReadMoment.CONNECTION) == 2


async def test_offline_sub_ghz_child(clock: list[float]) -> None:
    """Test that a sub-GHz device out of reach still reads and refuses writes.

    Its slow reads go on their intervals, since the hub relays reads to it
    and may have its answers. Reads it does not answer only hold those reads
    back, and it stays out of reach until its hub lists it within reach.
    """
    transport, hub = await attach("hub_h100")
    child = _child(hub, "T110")
    device_id = child.info.device_id
    fake = transport.device.children[device_id]
    assert child.online is False
    sent = len(transport.sent)

    await child.async_refresh()
    assert len(transport.sent) == sent
    snapshot = await child.async_refresh()
    assert set(_methods(fake)) == SUB_GHZ_METHODS
    assert set(snapshot.values) == {CHILD_ENTRY.key, *SUB_GHZ_KEYS}
    assert child.online is False
    sent = len(transport.sent)

    with pytest.raises(TapoKasaChildOfflineError) as error:
        await child.async_call("set_device_info", {"nickname": "x"})
    assert (error.value.code, error.value.method) == (0, "set_device_info")
    assert len(transport.sent) == sent

    fake.calls.clear()
    assert "fw_ver" in await child.async_call("get_latest_fw")
    assert _methods(fake) == ["get_latest_fw"]

    transport.device.refusals[device_id] = -1301
    clock[0] += 3600
    snapshot = await child.async_refresh()
    assert set(child.backoff) == {SMART_CLOUD.key, SMART_FW_DOWNLOAD.key}
    assert snapshot.get(SMART_CLOUD) is not None
    assert child.online is False

    del transport.device.refusals[device_id]
    transport.device.online(device_id)
    await hub.async_refresh()
    assert child.online is True


async def test_sub_ghz_reads_wait_for_a_silent_hub(clock: list[float]) -> None:
    """Test that a sub-GHz device sends no read while its hub does not answer.

    However long the hub stays silent, the reads keep their results and are
    neither held back nor given up; they go at the first refresh after the
    hub answers again.
    """
    transport, hub = await attach("hub_h100")
    child = _child(hub, "S210")
    fake = transport.device.children[child.info.device_id]
    await child.async_refresh()
    answered = await child.async_refresh()
    assert child.hub_answers is True

    transport.fail(*lost())
    with pytest.raises(TapoKasaConnectionError):
        await hub.async_refresh()
    assert child.hub_answers is False
    sent = len(transport.sent)
    for _ in range(2 * device_module._MAX_FAILURES):
        clock[0] += 3600
        assert await child.async_refresh() == answered
    assert len(transport.sent) == sent
    assert child.backoff == {}

    await hub.async_refresh()
    assert child.hub_answers is True
    fake.calls.clear()
    snapshot = await child.async_refresh()
    assert {"get_connect_cloud_state", "get_device_usage"} <= set(_methods(fake))
    assert set(snapshot.values) == set(answered.values)


@pytest.mark.parametrize(
    ("failures", "counted"),
    [
        pytest.param(lost(), False, id="connection_lost"),
        pytest.param([TapoKasaResponseError()], False, id="unusable_answer"),
        pytest.param([TapoKasaRetryableError()] * 2, False, id="session_lost"),
        pytest.param([TapoKasaTimeoutError()], True, id="time_limit"),
        pytest.param([TapoKasaDeviceError(code=-1)], True, id="refused"),
    ],
)
async def test_sub_ghz_reads_the_hub_leaves_unanswered(
    clock: list[float], failures: list[Exception], counted: bool
) -> None:
    """Test which failures of a query of a sub-GHz device as a whole count against it.

    A hub that answers its state polls and then leaves the query
    unanswered, by a lost connection, an answer that cannot be used or a
    lost session, tells nothing of the reads: they keep their results and
    go again at the next refresh, however often that happens. A refusal
    with a code, or a query cut at the time limit of slow reads, holds
    them back.
    """
    transport, hub = await attach("hub_h100")
    child = _child(hub, "S200B")
    fake = transport.device.children[child.info.device_id]
    await child.async_refresh()
    answered = await child.async_refresh()
    due = {SMART_CLOUD.key, SMART_FW_DOWNLOAD.key, "smart_double_click"}
    clock[0] += 3600

    for _ in range(1 if counted else 2 * device_module._MAX_FAILURES):
        await hub.async_refresh()
        transport.fail(*failures)
        assert await child.async_refresh() == answered
        assert child.backoff == (
            dict.fromkeys(due, TapoKasaBackoff(failures=1, retry_in=30.0))
            if counted
            else {}
        )

    fake.calls.clear()
    await child.async_refresh()
    assert (
        set(_methods(fake))
        == {"get_connect_cloud_state", "get_fw_download_state", "get_double_click_info"}
    ) is not counted


async def test_child_requests_are_relayed(connect: Callable[..., Any]) -> None:
    """Test that the requests of a child travel through its hub."""
    wire, hub = await connect("hub_h200")
    camera, sensor = hub.children
    fake = wire.device.children[camera.info.device_id]
    params = nest("lens_mask", "lens_mask_info", "enabled", value="on")

    assert await camera.async_call("setLensMaskConfig", params) == {}
    assert fake.calls == [("setLensMaskConfig", params)]
    assert await hub.async_call("setLedStatus") == {}
    assert wire.device.calls[-1].method == "setLedStatus"

    fake.set("do", {})
    assert await camera.async_native("do", {"system": {"reboot": "null"}}) == {}
    assert fake.calls[-1] == ("do", {"system": {"reboot": "null"}})

    sensor_fake = wire.device.children[sensor.info.device_id]
    assert await sensor.async_call("get_connect_cloud_state") == {"status": 0}
    assert _methods(sensor_fake) == ["get_connect_cloud_state"]


async def test_write_to_unreachable_child_is_refused(
    connect: Callable[..., Any],
) -> None:
    """Test that nothing but a read is sent to a child its hub cannot reach."""
    wire, hub = await connect("hub_h200")
    camera = hub.children[0]
    fake = wire.device.children[camera.info.device_id]
    fake.set("get", {"cet": {"vhttpd": {"port": "8800"}}})
    camera.online = False
    exchanged = len(wire.requests)

    for send, name in (
        (camera.async_call("setLedStatus"), "setLedStatus"),
        (camera.async_call("motorMove"), "motorMove"),
        (camera.async_native("set", {"audio_config": {}}), "set"),
        (camera.async_native("do", {"motor": {}}), "do"),
    ):
        with pytest.raises(TapoKasaChildOfflineError) as error:
            await send
        assert (error.value.code, error.value.method) == (0, name)

    assert len(wire.requests) == exchanged
    assert not fake.calls
    assert "led" in await camera.async_call("getLedStatus", LED.params)
    assert "cet" in await camera.async_native("get", {"cet": {"name": ["vhttpd"]}})
    assert set((await camera.async_refresh()).values) == CHILD_KEYS

    camera.online = True
    assert await camera.async_call("setLedStatus") == {}


@pytest.mark.parametrize(
    "method",
    [
        "searchDateWithVideo",
        "searchVideoOfDay",
        "searchVideoWithUTC",
        "readLinkageTargetSetting",
        "getLedStatus",
    ],
)
@pytest.mark.parametrize(
    "failure",
    [TapoKasaConnectionError(), CODE_SESSION_EXPIRED],
    ids=["connection", "session"],
)
async def test_read_on_demand_of_an_unreachable_child(
    method: str, failure: FakeFailure
) -> None:
    """Test that a method whose name tells it only reads is handled as a read.

    The searches of the recordings and the reads a camera names otherwise
    take their turn with the state poll, go to a child its hub lists out of
    reach, and are sent again once a connection or a session was lost.
    """
    transport, hub = await attach("hub_h200")
    camera = hub.children[0]
    fake = transport.device.children[camera.info.device_id]
    fake.set(method, {"found": 1})
    camera.online = False
    protocol = hub.protocol
    transport.fail(failure)

    with patch.object(protocol, "async_call", wraps=protocol.async_call) as call:
        assert await camera.async_call(method, {"playback": {}}) == {"found": 1}

    assert call.call_args.kwargs == {
        "child_id": camera.info.device_id,
        "child_dialect": TapoKasaDialect.CAMERA,
        "priority": TapoKasaPriority.STATE,
        "timeout": None,
    }
    assert fake.requests(method) == [(method, {"playback": {}})]
    assert transport.resets == (1 if failure == CODE_SESSION_EXPIRED else 0)


async def test_busy_motor_of_a_child(connect: Callable[..., Any]) -> None:
    """Test that the patrol of a child is stopped through the hub as well."""
    wire, hub = await connect("hub_h200")
    camera = hub.children[0]
    fake = wire.device.children[camera.info.device_id]
    fake.set("motorMove", [MOTOR_BUSY, {}])
    fake.set("cruiseStop", {})

    assert await camera.async_call("motorMove") == {}

    assert _methods(fake) == ["motorMove", "cruiseStop", "motorMove"]
    assert _methods(wire.device) == HUB_NEGOTIATION


async def test_close(connect: Callable[..., Any]) -> None:
    """Test that closing a hub ends its session and closing a child does not."""
    wire, hub = await connect("hub_h200")

    for child in hub.children:
        await child.async_close()
    await hub.async_refresh()
    assert wire.granted == 1

    await hub.async_close()
    await hub.async_refresh()

    assert wire.granted == 2


# The schedule of the reads of a SMART hub and of its children.


async def test_installation_is_followed(clock: list[float]) -> None:
    """Test that the progress of an installation is read at every refresh for a while.

    A new firmware version ends the installation followed.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    await hub.async_refresh()
    assert len(fake.requests("get_fw_download_state")) == 1

    await hub.async_call("fw_download")
    for moment, sent in ((0, 2), (1000, 3), (1799, 4), (1800, 4), (1900, 4)):
        clock[0] = 1000.0 + moment
        await hub.async_refresh()
        assert len(fake.requests("get_fw_download_state")) == sent, moment

    await hub.async_call("fw_download")
    info = fake.responses["get_device_info"]
    assert isinstance(info, dict)
    fake.set("get_device_info", info | {"fw_ver": "1.6.0 Build 250101 Rel.1"})
    await hub.async_refresh()
    assert hub.info.sw_version == "1.6.0 Build 250101 Rel.1"
    assert len(fake.requests("get_fw_download_state")) == 4


async def test_installation_of_a_child_is_followed(clock: list[float]) -> None:
    """Test that a sub-GHz device follows its own installation the same way."""
    transport, hub = await attach("hub_h100")
    child = _child(hub, "T300")
    fake = transport.device.children[child.info.device_id]
    await child.async_refresh()
    await child.async_refresh()
    await child.async_refresh()
    assert len(fake.requests("get_fw_download_state")) == 1

    assert await child.async_call("fw_download") == {}
    await child.async_refresh()
    await child.async_refresh()

    assert len(fake.requests("get_fw_download_state")) == 3
    assert fake.writes() == [("fw_download", None)]


@pytest.mark.parametrize(
    ("write", "params", "read", "key", "value"),
    [
        (
            "set_led_info",
            {"led_rule": "always", "led_status": True},
            "get_led_info",
            SMART_LED.key,
            "always",
        ),
        (
            "set_alarm_configure",
            {"type": "Alarm 1", "volume": "low", "duration": 10},
            "get_alarm_configure",
            SMART_ALARM_CONFIG.key,
            "Alarm 1",
        ),
    ],
)
async def test_write_makes_a_slow_read_due(
    clock: list[float],
    write: str,
    params: JsonObject,
    read: str,
    key: str,
    value: str,
) -> None:
    """Test that a write sends the read of the same name at the next refresh.

    Its interval does not hold it back.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    await hub.async_refresh()
    await hub.async_refresh()
    assert len(fake.requests(read)) == 1

    await hub.async_call(write, params)
    snapshot = await hub.async_refresh()

    assert len(fake.requests(read)) == 2
    assert value in snapshot.values[key].values()
    assert len(fake.requests("get_device_time")) == 1


async def test_failed_write_makes_a_slow_read_due(clock: list[float]) -> None:
    """Test that a write answered with a failure sends the read of the same name.

    The device may have run the write all the same: the read, sent at the
    next refresh whatever its interval, shows what the device holds.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    await hub.async_refresh()
    await hub.async_refresh()
    assert len(fake.requests("get_led_info")) == 1
    fake.applies_on_error.add("set_led_info")
    fake.set("set_led_info", -1008)

    with pytest.raises(TapoKasaDeviceError):
        await hub.async_call("set_led_info", {"led_rule": "never"})
    snapshot = await hub.async_refresh()

    assert len(fake.requests("get_led_info")) == 2
    assert snapshot.values[SMART_LED.key]["led_rule"] == "never"


async def test_alarm_of_a_smart_hub(clock: list[float]) -> None:
    """Test that the alarm of a hub plays and stops through writes.

    The identity read of every refresh tells whether it is playing.
    """
    transport, hub = await attach("hub_h100")

    await hub.async_call("play_alarm", {"alarm_duration": 30})
    assert (await hub.async_refresh()).get(SMART_INFO, "in_alarm") is True

    await hub.async_call("stop_alarm")
    assert (await hub.async_refresh()).get(SMART_INFO, "in_alarm") is False
    assert [call.method for call in transport.device.writes()[-2:]] == [
        "play_alarm",
        "stop_alarm",
    ]


def _served(transport: FakeTransport, start: int) -> list[str]:
    """Return the children the requests sent from a position relay to, in turn order.

    A child shows up once, where its first request went.
    """
    return [
        *dict.fromkeys(
            request["params"]["device_id"]
            for request in transport.sent[start:]
            if request["method"] == "control_child"
        )
    ]


async def test_slow_reads_of_paired_devices_take_turns(
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that the slow reads of the devices paired with a hub take turns.

    A device waits for its turn behind the others rather than leave its
    slow reads for a later refresh, and the device served least recently
    goes first, whatever the order the refreshes come in: no device keeps
    the others waiting. A slow read whose turn does not come within the
    time limit of slow reads leaves the queue without any traffic and
    without counting against its reads, which go at the next refresh.
    """
    transport, hub = await attach("hub_h100")
    children = [child for child in hub.children if child.online][:3]
    ids = _ids(children)
    for child in children:
        await child.async_refresh()
    gate = hub.protocol.gate
    release = asyncio.Event()

    async def hold() -> None:
        """Hold the connection as a write, until released."""
        async with gate.async_hold(TapoKasaPriority.WRITE):
            await release.wait()

    async def served(order: list[TapoKasaDevice]) -> list[str]:
        """Refresh children while the connection is held, and return whom it served."""
        release.clear()
        holder = asyncio.create_task(hold())
        await _turns()
        start = len(transport.sent)
        refreshes = [asyncio.create_task(child.async_refresh()) for child in order]
        await _turns()
        assert len(transport.sent) == start
        release.set()
        await asyncio.gather(holder, *refreshes)
        return _served(transport, start)

    assert await served(children) == ids
    freezer.tick(86400)
    assert await served(children[::-1]) == ids
    freezer.tick(86400)
    assert await served([children[1], children[0]]) == ids[:2]
    freezer.tick(86400)
    # The device left out of the latest round goes first.
    assert await served(children[::-1]) == [ids[2], ids[0], ids[1]]

    # A turn that comes too late reads nothing and counts against nothing.
    freezer.tick(86400)
    release.clear()
    holder = asyncio.create_task(hold())
    await _turns()
    start, snapshot = len(transport.sent), children[0].snapshot
    refresh = asyncio.create_task(children[0].async_refresh())
    await _turns()
    freezer.tick(SLOW_READ_TIMEOUT - 0.1)
    await _turns()

    assert not refresh.done()

    freezer.tick(0.2)
    await _turns()

    assert await refresh == snapshot
    assert len(transport.sent) == start
    assert not children[0].backoff

    release.set()
    await holder
    await children[0].async_refresh()

    assert _served(transport, start) == ids[:1]


async def test_paired_camera_refresh_out_of_turn(
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a camera paired with a hub whose turn at the hub does not come in time.

    Until the camera answered once, its reads wait as long as it takes,
    since they bring its identity and its entities. Afterwards a refresh
    whose turn does not come within the time limit of slow reads reads
    nothing and raises TapoKasaDroppedError without any traffic, and the
    reads go at the next refresh.
    """
    transport, hub = await attach("hub_h200")
    camera, _ = hub.children
    assert camera.info.kind is TapoKasaDeviceKind.CAMERA
    gate = hub.protocol.gate
    release = asyncio.Event()

    async def hold() -> None:
        """Hold the connection as a write until released."""
        async with gate.async_hold(TapoKasaPriority.WRITE):
            await release.wait()

    holder = asyncio.create_task(hold())
    await _turns()
    sent = len(transport.sent)
    first = asyncio.create_task(camera.async_refresh())
    await _turns()
    freezer.tick(SLOW_READ_TIMEOUT + 1)
    await _turns()
    assert not first.done()

    release.set()
    await asyncio.gather(holder, first)
    assert len(transport.sent) > sent
    snapshot = camera.snapshot
    assert snapshot.get(DEVICE_INFO) is not None

    release.clear()
    holder = asyncio.create_task(hold())
    await _turns()
    sent = len(transport.sent)
    refresh = asyncio.create_task(camera.async_refresh())
    await _turns()
    freezer.tick(SLOW_READ_TIMEOUT + 0.1)
    await _turns()

    with pytest.raises(TapoKasaDroppedError):
        await refresh
    assert camera.snapshot == snapshot
    assert len(transport.sent) == sent

    release.set()
    await holder
    await camera.async_refresh()
    assert _sent(transport, camera.info.device_id, sent) == [sent]


async def test_paired_camera_read_at_once_waits_for_its_turn(
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a refresh that must read a paired camera while another slow read runs.

    Rather than reading nothing, the refresh waits behind the other slow
    read as long as it takes, then sends the reads of the camera.
    """
    transport, hub = await attach("hub_h200")
    camera, _ = hub.children
    await camera.async_refresh()
    gate = hub.protocol.gate
    release = asyncio.Event()

    async def hold() -> None:
        """Hold the connection as a slow read until released."""
        async with gate.async_hold(TapoKasaPriority.SLOW):
            await release.wait()

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0)
    sent = len(transport.sent)
    reads = asyncio.create_task(camera.async_refresh(wait=True))
    await _turns()
    freezer.tick(SLOW_READ_TIMEOUT + 1)
    await _turns()
    assert not reads.done()
    assert len(transport.sent) == sent

    release.set()
    await asyncio.gather(holder, reads)

    assert _sent(transport, camera.info.device_id, sent) == [sent]


async def test_request_classes() -> None:
    """Test the class and the time limit of every kind of request.

    The state poll and the child list take their turn, the reads of a
    camera paired with a hub wait behind them as slow reads, within the
    time limit of any read, the slow reads and the trigger logs come after
    the writes, which go first, within their own time limit.
    """
    transport, hub = await attach("hub_h200")
    camera, sensor = hub.children
    transport.device.children[camera.info.device_id].set(
        "get", {"cet": {"vhttpd": {"port": "8800"}}}
    )
    protocol = hub.protocol
    with (
        patch.object(protocol, "async_query", wraps=protocol.async_query) as query,
        patch.object(protocol, "async_list", wraps=protocol.async_list) as listing,
        patch.object(protocol, "async_call", wraps=protocol.async_call) as call,
        patch.object(protocol, "async_native", wraps=protocol.async_native) as native,
        patch.object(
            protocol, "async_query_children", wraps=protocol.async_query_children
        ) as children,
    ):
        await hub.async_refresh()
        await camera.async_refresh()
        await sensor.async_refresh()
        await sensor.async_refresh()
        await camera.async_call("getLedStatus", LED.params)
        await camera.async_call("setLedStatus", {"led": {"config": {"enabled": "on"}}})
        await camera.async_native("get", {"cet": {"name": ["vhttpd"]}})
        await sensor.async_call("get_connect_cloud_state")
        await hub.async_trigger_logs({sensor.info.device_id: 0}, 5)

    state = {"priority": TapoKasaPriority.STATE, "timeout": None}
    write = {"priority": TapoKasaPriority.WRITE, "timeout": DEFAULT_TIMEOUT}
    to_camera = {
        "child_id": camera.info.device_id,
        "child_dialect": TapoKasaDialect.CAMERA,
    }
    to_sensor = {
        "child_id": sensor.info.device_id,
        "child_dialect": TapoKasaDialect.SMART,
    }
    # The requests of a single method go through a query of their own.
    slow = {"priority": TapoKasaPriority.SLOW, "timeout": SLOW_READ_TIMEOUT}
    assert [
        item.kwargs for item in query.call_args_list if "retries" not in item.kwargs
    ] == [
        {"child_id": None, "child_dialect": None, "owner": None} | state,
        to_camera | {"priority": TapoKasaPriority.SLOW, "timeout": None, "owner": None},
        to_sensor | slow | {"owner": sensor.info.device_id},
        to_sensor | slow | {"owner": sensor.info.device_id},
    ]
    # The firmware offer travels in the second query of slow reads, alone.
    assert [
        [request.method for request in item.args[0]]
        for item in query.call_args_list
        if "retries" not in item.kwargs
        and item.kwargs["child_id"] == sensor.info.device_id
    ][-1] == ["get_latest_fw"]
    assert [item.kwargs for item in listing.call_args_list] == [
        {"priority": TapoKasaPriority.STATE}
    ]
    assert [item.kwargs for item in call.call_args_list] == [
        to_camera | state,
        to_camera | write,
        to_sensor | state,
    ]
    assert [
        item.kwargs["priority"]
        for item in query.call_args_list
        if "retries" in item.kwargs
    ] == [TapoKasaPriority.STATE, TapoKasaPriority.WRITE, TapoKasaPriority.STATE]
    assert [item.kwargs for item in native.call_args_list] == [
        {"child_id": camera.info.device_id} | state
    ]
    assert [item.kwargs for item in children.call_args_list] == [
        {"priority": TapoKasaPriority.EVENT, "timeout": SLOW_READ_TIMEOUT}
    ]


async def test_read_now() -> None:
    """Test a read a user asks a hub or a child for, and the answer it keeps.

    The read goes ahead of the others within the time limit of writes, still
    as a read, and its answer is kept as one of a refresh: the read is not
    due again before its interval. A refusal is raised and leaves the read
    as it was.
    """
    transport, hub = await attach("hub_h100")
    valve = _child(hub, "KE100")
    offer = {"fw_ver": "9.9.9 Build 991231 Rel.1", "need_to_upgrade": True}
    for fake in (transport.device, transport.device.children[valve.info.device_id]):
        fake.set("get_latest_fw", offer)
    protocol = hub.protocol

    with patch.object(protocol, "async_call", wraps=protocol.async_call) as call:
        await hub.async_read_now(SMART_LATEST_FW)
        await valve.async_read_now(SMART_LATEST_FW)

    urgent_read = {
        "priority": TapoKasaPriority.WRITE,
        "timeout": DEFAULT_TIMEOUT,
        "write": False,
    }
    assert [(item.args, item.kwargs) for item in call.call_args_list] == [
        (
            ("get_latest_fw", None),
            {"child_id": None, "child_dialect": None} | urgent_read,
        ),
        (
            ("get_latest_fw", None),
            {
                "child_id": valve.info.device_id,
                "child_dialect": TapoKasaDialect.SMART,
            }
            | urgent_read,
        ),
    ]
    for device in (hub, valve):
        assert device.snapshot.get(SMART_LATEST_FW) == offer
    read = len(transport.device.requests("get_latest_fw"))
    await hub.async_refresh()
    assert len(transport.device.requests("get_latest_fw")) == read

    transport.device.set("get_latest_fw", -1)
    with pytest.raises(TapoKasaDeviceError):
        await hub.async_read_now(SMART_LATEST_FW)
    assert hub.snapshot.get(SMART_LATEST_FW) == offer
    assert SMART_LATEST_FW.key not in hub.backoff


@pytest.mark.parametrize(
    "failure",
    [TapoKasaConnectionError(), CODE_SESSION_EXPIRED],
    ids=["connection", "session"],
)
async def test_read_now_sent_again(failure: FakeFailure) -> None:
    """Test that a read a user asks for is sent again after a lost exchange.

    It goes ahead of the others like a write, yet a lost connection or a
    lost session repeats it as it does any read, on a new session for the
    latter.
    """
    transport, hub = await attach("hub_h100")
    valve = _child(hub, "KE100")
    fake = transport.device.children[valve.info.device_id]
    offer = {"fw_ver": "9.9.9 Build 991231 Rel.1", "need_to_upgrade": True}
    fake.set("get_latest_fw", offer)
    transport.fail(failure)

    await valve.async_read_now(SMART_LATEST_FW)

    assert valve.snapshot.get(SMART_LATEST_FW) == offer
    assert len(fake.requests("get_latest_fw")) == 1
    assert transport.resets == (1 if failure == CODE_SESSION_EXPIRED else 0)


# The trigger logs of the children of a hub.


async def test_trigger_logs() -> None:
    """Test the pages of the trigger logs of several children in one query.

    A page refused, or one that cannot be used, gives an error in its place.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    button, door, dial, radiator = (
        _child(hub, model).info.device_id
        for model in ("S200B", "T110", "S200D", "KE100")
    )
    fake.children[dial].set("get_trigger_logs", {"logs": "none", "start_id": 3})
    newest = fake.children[button].trigger_logs[0]["id"]

    pages = await hub.async_trigger_logs({button: 0, door: 0, dial: 0, radiator: 0}, 2)

    assert list(pages) == [button, door, dial, radiator]
    page = pages[button]
    assert isinstance(page, TapoKasaTriggerPage)
    assert (page.newest, page.total, len(page.logs)) == (newest, 4, 2)
    assert [log.log_id for log in page.logs] == sorted(
        (log.log_id for log in page.logs), reverse=True
    )
    page = pages[door]
    assert isinstance(page, TapoKasaTriggerPage)
    assert page.total == 3
    error = pages[dial]
    assert type(error) is TapoKasaDeviceError
    assert (error.code, error.method) == (0, "get_trigger_logs")
    error = pages[radiator]
    assert isinstance(error, TapoKasaDeviceError)
    assert error.code == SMART_UNSUPPORTED
    assert [call.params for call in fake.children[button].requests()] == [
        {"start_id": 0, "page_size": 2}
    ]

    pages = await hub.async_trigger_logs({button: newest - 1}, 5)
    page = pages[button]
    assert isinstance(page, TapoKasaTriggerPage)
    assert all(log.log_id <= newest - 1 for log in page.logs)


async def test_trigger_logs_of_nothing() -> None:
    """Test that asking for no trigger log sends nothing."""
    transport, hub = await attach("hub_h100")
    sent = len(transport.sent)

    assert await hub.async_trigger_logs({}, 5) == {}
    assert len(transport.sent) == sent


async def test_trigger_logs_failing_as_a_whole() -> None:
    """Test that a query of trigger logs that fails as a whole raises its error."""
    transport, hub = await attach("hub_h100")
    transport.fail(*lost())

    with pytest.raises(TapoKasaConnectionError):
        await hub.async_trigger_logs({_child(hub, "S200B").info.device_id: 0}, 5)


async def test_trigger_logs_one_query_per_child(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the trigger logs of a hub that takes one relay per child.

    Each child then gets a query of its own, under the time limit of slow
    reads: a child that does not answer in time only costs its own page, and
    the pages read before and after it are kept. A hub that answers for no
    child in time fails the read as a whole.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach("hub_h100")
    fake = transport.device
    protocol = hub.protocol
    button, door, dial = (
        _child(hub, model).info.device_id for model in ("S200B", "T110", "S200D")
    )
    fake.set("multipleRequest", SMART_UNSUPPORTED)
    pages = await hub.async_trigger_logs({button: 0, door: 0, dial: 0}, 5)
    assert all(isinstance(page, TapoKasaTriggerPage) for page in pages.values())
    assert protocol.children_batching is False
    resets = transport.resets

    transport.fail(None, TapoKasaTimeoutError())
    with patch.object(
        protocol, "async_query_children", wraps=protocol.async_query_children
    ) as children:
        pages = await hub.async_trigger_logs({button: 0, door: 0, dial: 0}, 5)

    assert [list(item.args[0]) for item in children.call_args_list] == [
        [button],
        [door],
        [dial],
    ]
    assert all(
        item.kwargs
        == {"priority": TapoKasaPriority.EVENT, "timeout": SLOW_READ_TIMEOUT}
        for item in children.call_args_list
    )
    assert isinstance(pages[button], TapoKasaTriggerPage)
    error = pages[door]
    assert type(error) is TapoKasaDeviceError
    assert (error.code, error.method) == (0, "get_trigger_logs")
    assert isinstance(pages[dial], TapoKasaTriggerPage)
    assert transport.resets == resets
    assert "Trigger logs of 1 paired devices not read in time" in caplog.text

    transport.fail(*(TapoKasaTimeoutError() for _ in range(3)))
    with pytest.raises(TapoKasaTimeoutError):
        await hub.async_trigger_logs({button: 0, door: 0, dial: 0}, 5)


async def test_trigger_logs_out_of_time_are_read_one_by_one(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a query of several trigger logs out of time is read again child by child.

    One child slow to answer delays the whole batch of the hub, which still
    takes such batches afterwards.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    transport, hub = await attach("hub_h100")
    button, door = (_child(hub, model).info.device_id for model in ("S200B", "T110"))
    start = len(transport.sent)
    transport.fail(TapoKasaTimeoutError())

    pages = await hub.async_trigger_logs({button: 0, door: 0}, 5)

    assert all(isinstance(page, TapoKasaTriggerPage) for page in pages.values())
    assert [request["method"] for request in transport.sent[start:]] == [
        "multipleRequest",
        "control_child",
        "control_child",
    ]
    assert "Trigger logs not read in time, read again one by one" in caplog.text
    start = len(transport.sent)
    await hub.async_trigger_logs({button: 0, door: 0}, 5)
    assert [request["method"] for request in transport.sent[start:]] == [
        "multipleRequest"
    ]
    assert hub.protocol.children_batching is True


async def test_trigger_logs_refused_together_then_out_of_time() -> None:
    """Test a hub that refuses relays to several children, then answers too late.

    The hub refuses the batch of the pages by a code, and the page of one
    child then sent alone runs out of time: the pages are read again child
    by child, and the next reads go child by child at once, without the
    batch the hub refused.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    button, door = (_child(hub, model).info.device_id for model in ("S200B", "T110"))
    fake.set("multipleRequest", SMART_UNSUPPORTED)
    transport.fail(None, None, TapoKasaTimeoutError())

    pages = await hub.async_trigger_logs({button: 0, door: 0}, 5)

    assert all(isinstance(page, TapoKasaTriggerPage) for page in pages.values())
    assert hub.protocol.children_batching is False
    start = len(transport.sent)
    pages = await hub.async_trigger_logs({button: 0, door: 0}, 5)

    assert all(isinstance(page, TapoKasaTriggerPage) for page in pages.values())
    assert [request["method"] for request in transport.sent[start:]] == [
        "control_child",
        "control_child",
    ]
    assert hub.protocol.children_batching is False


async def test_trigger_logs_batched_again_after_queries_of_one_child() -> None:
    """Test that a hub refusing relays to several children is asked again later.

    Each query of one child counts towards it: once ten went through, the
    pages of several children travel in one batch of the hub again.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    protocol = hub.protocol
    button, dial = (_child(hub, model).info.device_id for model in ("S200B", "S200D"))
    fake.set("multipleRequest", [SMART_UNSUPPORTED, 0])

    await hub.async_trigger_logs({button: 0, dial: 0}, 5)

    assert protocol.children_batching is False
    for _ in range(5):
        assert protocol.children_batching is False
        start = len(transport.sent)
        pages = await hub.async_trigger_logs({button: 0, dial: 0}, 5)
        assert all(isinstance(page, TapoKasaTriggerPage) for page in pages.values())
        assert [request["method"] for request in transport.sent[start:]] == [
            "control_child",
            "control_child",
        ]

    assert protocol.children_batching is True
    start = len(transport.sent)
    pages = await hub.async_trigger_logs({button: 0, dial: 0}, 5)

    assert all(isinstance(page, TapoKasaTriggerPage) for page in pages.values())
    assert [request["method"] for request in transport.sent[start:]] == [
        "multipleRequest"
    ]
    assert protocol.children_batching is True


# Pairing devices with a hub.


async def test_scan_and_pair_with_a_smart_hub(scan_pause: list[float]) -> None:
    """Test a search for devices in pairing mode, then their pairing.

    Each device found is returned once, as the hub listed it, and becomes a
    child once the hub lists it. The devices go back in the latest answer of
    the search, its list holding them alone.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    found = [
        {
            "device_id": OFFERED[index]["device_id"],
            "category": OFFERED[index]["category"],
            "device_model": OFFERED[index]["model"],
            "name": OFFERED[index]["nickname"],
        }
        for index in range(2)
    ]
    fake.set(
        "get_scan_child_device_list",
        [
            {
                CHILD_LIST_KEY: found[:1],
                "scan_status": "scanning",
                "scan_wait_time": 28,
            },
            {
                CHILD_LIST_KEY: [
                    *found,
                    found[0],
                    {"device_id": 7},
                    {"device_id": "5E" * 40},
                    "noise",
                ],
                "scan_status": "idle",
            },
        ],
    )
    for index in range(2):
        fake.offer(_offered(index))

    categories = await hub.async_start_scan()

    assert categories == ("subg.trv", "subg.trigger", "subg.plugswitch")
    assert not fake.requests("get_scan_child_device_list")
    assert scan_pause == []

    result = await hub.async_scan_children(categories)

    assert list(result) == found
    assert scan_pause == [3.0, 3.0]
    assert [call.method for call in fake.calls[-4:]] == [
        "get_support_child_device_category",
        "begin_scanning_child_device",
        "get_scan_child_device_list",
        "get_scan_child_device_list",
    ]
    assert fake.requests("begin_scanning_child_device")[0].params is None
    assert fake.requests("get_scan_child_device_list")[0].params == {
        "scan_list": [
            {"category": "subg.trv"},
            {"category": "subg.trigger"},
            {"category": "subg.plugswitch"},
        ]
    }

    await hub.async_add_children(result)
    assert fake.writes()[-1] == (
        "add_child_device_list",
        {"scan_status": "idle", CHILD_LIST_KEY: found},
    )
    children = hub.children
    await hub.async_refresh()

    shed_door, shed_light = hub.changes.added
    assert hub.children == (*children, shed_door, shed_light)
    assert (shed_door.info.name, shed_door.info.kind) == (
        "Shed door",
        TapoKasaDeviceKind.CONTACT_SENSOR,
    )
    assert shed_door.info.components == {
        item["id"]: item["ver_code"] for item in OFFERED_COMPONENTS
    }
    assert shed_light.info.kind is TapoKasaDeviceKind.SWITCH


async def test_scan_keeps_no_more_devices_than_a_hub_pairs(
    scan_pause: list[float],
) -> None:
    """Test that a search keeps the first devices found, as many as a hub pairs.

    A device found again takes its newest entry wherever it stands, and only
    the devices kept are sent back to be paired, so that no answer can make
    the client keep or send back any number of them.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    flood = [
        {"device_id": f"{index:040X}", "category": "subg.trigger"}
        for index in range(300)
    ]
    renamed = flood[0] | {"name": "Shed door"}
    fake.set(
        "get_scan_child_device_list",
        [
            {CHILD_LIST_KEY: flood[:200], "scan_status": "scanning"},
            {CHILD_LIST_KEY: [*flood[200:], renamed], "scan_status": "idle"},
        ],
    )

    found = await _async_scan(hub)

    assert list(found) == [renamed, *flood[1:256]]

    await hub.async_add_children(found)

    assert fake.writes()[-1] == (
        "add_child_device_list",
        {"scan_status": "idle", CHILD_LIST_KEY: [renamed, *flood[1:256]]},
    )


async def test_scan_and_pair_with_a_camera_hub(scan_pause: list[float]) -> None:
    """Test the search of a camera hub, followed until the time it announced.

    The hub keeps saying it is scanning: the search ends once its duration
    and a margin have passed.
    """
    transport, hub = await attach("hub_h200_sensors")
    fake = transport.device
    fake.offer(_offered(0))

    found = await _async_scan(hub)

    assert [entry["device_id"] for entry in found] == [OFFERED[0]["device_id"]]
    assert scan_pause == [3.0] * 13
    assert fake.requests("startScanChildDevice")[0].params == {
        "childControl": {
            "category": ["subg.trigger", "subg.plugswitch", "subg.trv", "camera"]
        }
    }
    await hub.async_add_children(found)
    await hub.async_add_children(())
    assert [call.method for call in fake.writes()] == [
        "startScanChildDevice",
        "addScanChildDeviceList",
    ]
    # A camera hub takes the list alone, whatever the answers of the search.
    assert fake.writes()[-1].params == {"childControl": {CHILD_LIST_KEY: list(found)}}
    await hub.async_refresh()

    (shed_door,) = hub.changes.added
    assert shed_door.info.kind is TapoKasaDeviceKind.CONTACT_SENSOR
    assert shed_door.info.dialect is TapoKasaDialect.SMART
    assert shed_door.info.name == "Shed door"


@pytest.mark.parametrize("status", ["scanning", "idle"])
async def test_pairing_sends_back_the_latest_answer(
    scan_pause: list[float], status: str
) -> None:
    """Test that a SMART hub gets the devices to pair in the latest answer of its search.

    The answer goes back with every member the hub answered, whatever the
    state of the search, and with the devices found alone in its list; an
    answer without the list leaves the one before it. A pairing that follows
    no search sends the list alone, and a new search forgets the answers of
    the previous one.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    found = {"device_id": OFFERED[0]["device_id"], "category": OFFERED[0]["category"]}
    await hub.async_add_children([found])
    assert fake.writes()[-1].params == {CHILD_LIST_KEY: [found]}
    fake.set(
        "get_scan_child_device_list",
        [
            {CHILD_LIST_KEY: [found], "scan_status": "scanning", "scan_wait_time": 28},
            {
                CHILD_LIST_KEY: [found, {"device_id": 7}],
                "scan_status": status,
                "scan_wait_time": 0,
                "scan_token": "0A1B",
            },
            {"scan_status": "idle"},
        ],
    )

    await hub.async_add_children(await _async_scan(hub))

    assert fake.writes()[-1].params == {
        "scan_status": status,
        "scan_wait_time": 0,
        "scan_token": "0A1B",
        CHILD_LIST_KEY: [found],
    }

    await hub.async_start_scan()
    await hub.async_add_children([found])
    assert fake.writes()[-1].params == {CHILD_LIST_KEY: [found]}


async def test_scan_of_a_camera_hub_takes_its_camera_name(
    scan_pause: list[float],
) -> None:
    """Test that a camera hub searches cameras under the name its search takes.

    The hub answers ipcamera among the categories it pairs and is asked to
    search camera, once even when it answers both names.
    """
    fake = FakeDevice.load("hub_h200_sensors")
    fake.set(
        "getSupportChildDeviceCategory",
        {
            "device_category_list": [
                {"category": "ipcamera"},
                {"category": "subg.trigger"},
                {"category": "camera"},
                {"category": "subg.plugswitch"},
            ]
        },
    )
    _, hub = await attach(fake)

    categories = await hub.async_start_scan()
    await hub.async_scan_children(categories)

    assert categories == ("camera", "subg.trigger", "subg.plugswitch")
    expected = {"childControl": {"category": list(categories)}}
    assert fake.requests("startScanChildDevice")[-1].params == expected
    assert fake.requests("getScanChildDeviceList")[0].params == expected


@pytest.mark.parametrize(
    ("announced", "polls"),
    [(5, 5), (-3, 4), (1000, 44), ("28", 13), (None, 13), (0, 4)],
)
async def test_scan_lasts_what_the_hub_announces(
    scan_pause: list[float], announced: object, polls: int
) -> None:
    """Test that a search is followed for the time the hub announces, within bounds."""
    transport, hub = await attach("hub_h100")
    transport.device.set(
        "get_scan_child_device_list",
        {CHILD_LIST_KEY: [], "scan_status": "scanning"}
        | ({} if announced is None else {"scan_wait_time": announced}),
    )

    assert await _async_scan(hub) == ()
    assert len(scan_pause) == polls


@pytest.mark.parametrize(
    ("answer", "categories"),
    [
        (
            {"device_category_list": [{"category": "subg.trigger"}, {}, "noise"]},
            ["subg.trigger"],
        ),
        ({"device_category_list": []}, list(SCAN_CATEGORIES)),
        (SMART_UNSUPPORTED, list(SCAN_CATEGORIES)),
        (None, list(SCAN_CATEGORIES)),
    ],
)
async def test_scan_categories_of_a_smart_hub(
    scan_pause: list[float],
    caplog: pytest.LogCaptureFixture,
    answer: JsonObject | int | None,
    categories: list[str],
) -> None:
    """Test the categories searched, those the hub tells or a default set.

    A hub without the component of the read is not asked.
    """
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)
    fake = FakeDevice.load("hub_h100")
    if answer is None:
        nego = fake.responses["component_nego"]
        assert isinstance(nego, dict)
        nego["component_list"] = [
            item for item in nego["component_list"] if item["id"] != "child_quick_setup"
        ]
    else:
        fake.set("get_support_child_device_category", answer)
    fake.set("get_scan_child_device_list", {"scan_status": "idle"})
    _, hub = await attach(fake)

    await _async_scan(hub)

    assert fake.requests("get_scan_child_device_list")[0].params == {
        "scan_list": [{"category": category} for category in categories]
    }
    assert len(fake.requests("get_support_child_device_category")) == (
        answer is not None
    )
    assert ("Categories to pair not read" in caplog.text) is (
        answer == SMART_UNSUPPORTED
    )


async def test_scan_of_a_camera_hub_that_does_not_tell(
    scan_pause: list[float],
) -> None:
    """Test the default categories of a camera hub, cameras included.

    A hub that refuses to search raises the error of the device.
    """
    transport, hub = await attach("hub_h200")

    with pytest.raises(TapoKasaDeviceError) as error:
        await hub.async_start_scan()

    assert error.value.code == UNSUPPORTED
    assert transport.device.requests("startScanChildDevice")[0].params == {
        "childControl": {
            "category": [*SCAN_CATEGORIES, *sorted(CAMERA_CATEGORIES)],
        }
    }
    assert scan_pause == []


@pytest.mark.parametrize("step", [0, 1, 2])
async def test_scan_failing(scan_pause: list[float], step: int) -> None:
    """Test that a search failing at any of its requests raises the failure."""
    transport, hub = await attach("hub_h100")
    transport.fail(*[None] * step, *lost(2))

    with pytest.raises(TapoKasaConnectionError):
        await _async_scan(hub)


@pytest.mark.parametrize(
    "failure",
    [TapoKasaConnectionError(), CODE_SESSION_EXPIRED],
    ids=["connection", "session"],
)
async def test_scan_reads_sent_again(
    scan_pause: list[float], failure: FakeFailure
) -> None:
    """Test that the reads of a search are sent again after a lost exchange.

    The categories and the findings are reads, which a lost connection or a
    lost session repeats, so that the devices found so far are kept.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    found = {
        "device_id": OFFERED[0]["device_id"],
        "category": OFFERED[0]["category"],
    }
    fake.set(
        "get_scan_child_device_list",
        [
            {CHILD_LIST_KEY: [found], "scan_status": "scanning"},
            {CHILD_LIST_KEY: [], "scan_status": "idle"},
        ],
    )
    transport.fail(failure)

    categories = await hub.async_start_scan()

    assert categories == ("subg.trv", "subg.trigger", "subg.plugswitch")
    transport.fail(None, failure)
    assert await hub.async_scan_children(categories) == (found,)
    assert len(fake.requests("get_scan_child_device_list")) == 2


def _scan_starts(transport: FakeTransport) -> int:
    """Return how many times a hub was asked to start a search."""
    return sum(
        request["method"] == "begin_scanning_child_device" for request in transport.sent
    )


async def test_scan_start_not_sent_again_after_lost_connection(
    scan_pause: list[float],
) -> None:
    """Test that the start of a search is never sent twice after a lost connection.

    The start is an action the hub may have run before the connection broke.
    """
    transport, hub = await attach("hub_h100")
    transport.fail(None, TapoKasaConnectionError())

    with pytest.raises(TapoKasaConnectionError):
        await hub.async_start_scan()
    assert _scan_starts(transport) == 1


async def test_scan_start_sent_again_once_on_a_new_session(
    scan_pause: list[float],
) -> None:
    """Test that the start of a search refused for a lost session is sent again once.

    The hub ran nothing for a session it no longer knows, so the start gets
    one attempt of its own on a new session; a refusal of that one as well
    is raised, and the start is never sent a third time.
    """
    transport, hub = await attach("hub_h100")
    transport.fail(None, CODE_SESSION_EXPIRED)

    assert await hub.async_start_scan() == (
        "subg.trv",
        "subg.trigger",
        "subg.plugswitch",
    )
    assert _scan_starts(transport) == 2

    transport.fail(None, CODE_SESSION_EXPIRED, CODE_SESSION_EXPIRED)
    with pytest.raises(TapoKasaSessionLostError):
        await hub.async_start_scan()
    assert _scan_starts(transport) == 4


async def test_scan_with_refused_credentials(scan_pause: list[float]) -> None:
    """Test that refused credentials on the read of the categories are raised."""
    transport, hub = await attach("hub_h100")
    transport.fail(TapoKasaAuthError())

    with pytest.raises(TapoKasaAuthError):
        await hub.async_start_scan()


# Concurrency.


async def test_write_goes_before_a_queued_slow_read() -> None:
    """Test that a write waiting for the connection passes a slow read waiting."""
    transport, hub = await attach("hub_h100")
    sensor = _child(hub, "T300")
    switch = _child(hub, "S210")
    await sensor.async_refresh()
    gate = hub.protocol.gate
    release = asyncio.Event()

    async def hold() -> None:
        """Hold the connection until released."""
        async with gate.async_hold(TapoKasaPriority.STATE):
            await release.wait()

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0)
    reads = asyncio.create_task(sensor.async_refresh())
    await asyncio.sleep(0)
    write = asyncio.create_task(
        switch.async_call("set_device_info", {"device_on": True})
    )
    await asyncio.sleep(0)
    start = len(transport.sent)

    release.set()
    await asyncio.gather(holder, reads, write)

    (written,) = _sent(transport, "set_device_info", start)
    assert written == start
    assert _sent(transport, "get_connect_cloud_state", start) == [start + 1]
    assert _sent(transport, "get_latest_fw", start) == [start + 2]


async def test_stalled_cloud_read_of_a_child(clock: list[float]) -> None:
    """Test a firmware offer the hub holds for longer than a slow read may take.

    The read is cut at the time limit of slow reads, and only that read is
    held back. The trigger logs and the state poll due meanwhile wait for
    it, then run at once, the trigger logs first, well within one state
    interval, and the hub keeps its session.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    button = _child(hub, "S200B")
    button_id = button.info.device_id
    button_fake = fake.children[button_id]
    button_fake.set(
        "get_latest_fw", [SMART_UNSUPPORTED, button_fake.responses["get_latest_fw"]]
    )
    await hub.async_refresh()
    await button.async_refresh()
    await button.async_refresh()
    assert button.backoff == {
        SMART_LATEST_FW.key: TapoKasaBackoff(failures=1, retry_in=30.0)
    }
    clock[0] += 30
    resets = transport.resets
    fake.gate("get_latest_fw")
    start = len(transport.sent)

    reads = asyncio.create_task(button.async_refresh())
    await _until(lambda: len(transport.sent) > start)
    events = asyncio.create_task(hub.async_trigger_logs({button_id: 0}, 5))
    poll = asyncio.create_task(hub.async_refresh())
    await _turns()
    _elapse(SLOW_READ_TIMEOUT - 0.5)
    await _turns()
    assert len(transport.sent) == start + 1
    assert not (reads.done() or events.done() or poll.done())

    _elapse(SLOW_READ_TIMEOUT)
    await reads
    pages = await events
    await poll

    assert _sent(transport, "get_latest_fw", start) == [start]
    assert _sent(transport, "get_trigger_logs", start) == [start + 1]
    assert _sent(transport, "get_device_info", start)[0] == start + 2
    assert isinstance(pages[button_id], TapoKasaTriggerPage)
    assert hub.changes == TapoKasaChildChanges(complete=True)
    assert button.backoff == {
        SMART_LATEST_FW.key: TapoKasaBackoff(failures=2, retry_in=60.0)
    }
    assert transport.resets == resets
    assert unlocked(hub)


async def test_slow_state_read_of_a_paired_camera() -> None:
    """Test a camera paired with a hub that answers later than a slow read may take.

    The hub may have to wake the camera before it answers, so the state read
    of the camera has the time limit of any read: an answer that comes after
    the limit of slow reads still refreshes the camera. The state poll of
    the hub due meanwhile runs right after it, and the hub keeps its
    session.
    """
    transport, hub = await attach("hub_h200")
    camera, _ = hub.children
    await camera.async_refresh()
    resets = transport.resets
    gate = transport.device.gate(camera.info.device_id)
    start = len(transport.sent)

    reads = asyncio.create_task(camera.async_refresh())
    await _until(lambda: len(transport.sent) > start)
    poll = asyncio.create_task(hub.async_refresh())
    await _turns()
    _elapse(SLOW_READ_TIMEOUT + 2)
    await _turns()
    assert len(transport.sent) == start + 1
    assert not (reads.done() or poll.done())

    gate.set()
    snapshot = await reads
    await poll

    assert snapshot.get(DEVICE_INFO) is not None
    assert _sent(transport, camera.info.device_id, start) == [start]
    assert _sent(transport, "getChildDeviceList", start)[0] > start
    assert hub.changes.complete
    assert transport.resets == resets
    assert unlocked(hub)


async def test_firmware_check_delays_the_poll_once() -> None:
    """Test a firmware check on demand, which goes first within the time limit of writes.

    The state poll asked meanwhile waits behind it and runs right after it,
    here once the check is cut at the time limit of writes; the next poll
    waits for nothing, and the check is not sent again.
    """
    transport, hub = await attach("hub_h200")
    fake = transport.device
    fake.set("checkFirmwareVersionByCloud", {})
    fake.gate("checkFirmwareVersionByCloud")
    params = nest("cloud_config", "check_fw_version", value="null")
    start = len(transport.sent)

    check = asyncio.create_task(hub.async_call("checkFirmwareVersionByCloud", params))
    await _until(lambda: len(transport.sent) > start)
    poll = asyncio.create_task(hub.async_refresh())
    await _turns()
    _elapse(DEFAULT_TIMEOUT - 0.5)
    await _turns()
    assert len(transport.sent) == start + 1
    assert not (check.done() or poll.done())

    _elapse(DEFAULT_TIMEOUT)
    with pytest.raises(TapoKasaTimeoutError):
        await check
    await poll

    assert _sent(transport, "checkFirmwareVersionByCloud", start) == [start]
    assert _sent(transport, "getDeviceInfo", start)[0] == start + 1
    sent = len(transport.sent)
    await hub.async_refresh()
    assert len(transport.sent) > sent
    assert unlocked(hub)


async def test_write_during_a_state_poll(clock: list[float]) -> None:
    """Test a write asked while a state poll reads the child list.

    The pages of the list go one after the other, then the write goes before
    the slow reads queued before it, and the read of what it wrote follows
    at the next refresh.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    sensor = _child(hub, "T300")
    await hub.async_refresh()
    await sensor.async_refresh()
    gate = fake.gate("get_child_device_list")
    start = len(transport.sent)

    poll = asyncio.create_task(hub.async_refresh())
    await _until(lambda: bool(_sent(transport, "get_child_device_list", start)))
    reads = asyncio.create_task(sensor.async_refresh())
    write = asyncio.create_task(hub.async_call("set_led_info", {"led_rule": "never"}))
    await _turns()
    gate.set()
    await asyncio.gather(poll, reads, write)

    first, second = _sent(transport, "get_child_device_list", start)
    assert second == first + 1
    assert _sent(transport, "set_led_info", start) == [second + 1]
    assert _sent(transport, "get_connect_cloud_state", start) == [second + 2]
    assert unlocked(hub)
    start = len(transport.sent)
    snapshot = await hub.async_refresh()
    assert _sent(transport, "get_led_info", start)
    assert snapshot.get(SMART_LED, "led_rule") == "never"


async def test_write_during_an_event_cycle() -> None:
    """Test a write asked while the trigger logs are read.

    It goes right after them, before the state poll that was waiting before
    it was asked.
    """
    transport, hub = await attach("hub_h100")
    fake = transport.device
    button = _child(hub, "S200B")
    switch = _child(hub, "S210")
    await hub.async_refresh()
    gate = fake.gate("get_trigger_logs")
    start = len(transport.sent)

    events = asyncio.create_task(hub.async_trigger_logs({button.info.device_id: 0}, 5))
    await _until(lambda: len(transport.sent) > start)
    poll = asyncio.create_task(hub.async_refresh())
    await _turns()
    write = asyncio.create_task(
        switch.async_call("set_device_info", {"device_on": True})
    )
    await _turns()
    gate.set()
    await asyncio.gather(events, poll, write)

    assert _sent(transport, "get_trigger_logs", start) == [start]
    assert _sent(transport, "set_device_info", start) == [start + 1]
    assert _sent(transport, "get_device_info", start)[0] == start + 2
    assert unlocked(hub)


async def test_child_refreshes_never_split_a_hub_refresh() -> None:
    """Test that the pages of a child list go one after the other.

    The refreshes of the children that run at the same time wait for their
    turn, and a slow read is not queued behind another one.
    """
    transport, hub = await attach("hub_h100")
    transport.device.page_size = 4
    children = [child for child in hub.children if child.online]
    for child in children:
        await child.async_refresh()
    start = len(transport.sent)

    await asyncio.gather(
        hub.async_refresh(), *(child.async_refresh() for child in children)
    )

    pages = _sent(transport, "get_child_device_list", start)
    assert len(pages) == 3
    assert pages == list(range(pages[0], pages[0] + 3))
    assert hub.changes.complete
    # The children left out by the busy connection read at their next refresh.
    for child in children:
        await child.async_refresh()
    assert all(set(child.snapshot.values) >= SUB_GHZ_KEYS for child in children)


async def test_refresh_cancelled_while_paging() -> None:
    """Test that a refresh cancelled in the middle of a list changes nothing.

    The next one reads the list from its start.
    """
    transport, hub = await attach("hub_h100")
    children = hub.children
    send = transport.async_send
    paused = asyncio.Event()
    never = asyncio.Event()

    async def pause_on_second_page(request: JsonObject) -> JsonObject:
        """Hold the second page of the child list for ever."""
        if '"start_index": 10' in dumps(request):
            paused.set()
            await never.wait()
        return await send(request)

    with patch.object(transport, "async_send", pause_on_second_page):
        task = asyncio.create_task(hub.async_refresh())
        await paused.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    start = len(transport.sent)

    await hub.async_refresh()

    assert hub.children == children
    assert hub.changes == TapoKasaChildChanges(complete=True)
    assert unlocked(hub)
    first_page = _sent(transport, "get_child_device_list", start)[0]
    assert '"start_index": 0' in dumps(transport.sent[first_page])


# Faults injected at each request of a refresh.


@pytest.mark.parametrize("fixture", ["hub_h100", "hub_h200", "hub_h500"])
@pytest.mark.parametrize(
    "fault",
    [
        pytest.param(UNKNOWN_CODE, id="refusal"),
        pytest.param(TapoKasaTimeoutError(), id="timeout"),
        pytest.param({"error_code": 0, "result": "noise"}, id="garbled"),
        pytest.param({"error_code": 0}, id="empty"),
    ],
)
async def test_fault_at_each_request_of_a_refresh(
    clock: list[float], fixture: str, fault: Any
) -> None:
    """Test a fault on every request of a hub refresh in turn.

    The fault fails the refresh or only the reads it hits; it never adds or
    removes a child nor changes whether one is within reach, and the next
    refreshes once the holds have passed read everything again.
    """
    clean_transport, clean = await attach(fixture)
    start = len(clean_transport.sent)
    await clean.async_refresh()
    steps = len(clean_transport.sent) - start
    await clean.async_refresh()

    for step in range(steps):
        transport, hub = await attach(fixture)
        before = [(child.info.device_id, child.online) for child in hub.children]
        transport.fail(*[None] * step, deepcopy(fault))
        with suppress(
            TapoKasaConnectionError, TapoKasaResponseError, TapoKasaDeviceError
        ):
            await hub.async_refresh()
        assert [(child.info.device_id, child.online) for child in hub.children] == (
            before
        ), step
        assert _list_state(hub).pending_removal == 0
        clock[0] += 86400
        await hub.async_refresh()
        snapshot = await hub.async_refresh()
        assert set(snapshot.values) == set(clean.snapshot.values), step
        assert [(child.info, child.online) for child in hub.children] == [
            (child.info, child.online) for child in clean.children
        ], step


# Properties of the device layer over a hub.


@given(
    member=st.sampled_from(
        [
            "device_id",
            "category",
            "model",
            "nickname",
            "mac",
            "fw_ver",
            "hw_ver",
            "status",
            "type",
        ]
    ),
    value=JSON_VALUES,
)
@example(member="device_id", value=7)
@example(member="device_id", value="7F" * 20)
@example(member="status", value="offline")
@example(member="category", value=None)
@example(member="nickname", value=7)
@example(member="model", value=["T310"])
def test_malformed_entry_leaves_the_others(member: str, value: object) -> None:
    """Test that an entry with any value in any member harms no other child.

    The refresh of the hub never fails because of it. A value of the type
    of the member, or none, is taken. Any other value has the entry skipped
    for that list: the child keeps the identity, reach and entry it had,
    and counts as listed. An identifier of another form leaves the entry
    out, which counts the child missing from one list only.
    """

    async def scenario() -> None:
        """Refresh a hub that lists one malformed entry."""
        transport, hub = await attach("hub_h100")
        target = hub.children[3]
        before = {
            child: (child.info, child.online, child.entry) for child in hub.children
        }
        others = {child: kept for child, kept in before.items() if child is not target}

        transport.device.relist(target.info.device_id, **{member: value})
        await hub.async_refresh()
        await target.async_refresh()

        assert {
            child: (child.info, child.online, child.entry) for child in others
        } == others
        assert target in hub.children
        if member == "device_id":
            assert _list_state(hub).pending_removal <= 1
            return
        assert _list_state(hub) == TapoKasaListState(
            complete=True, incomplete_in_row=0, pending_removal=0
        )
        assert target.entry is not None
        if value is None or isinstance(value, device_module._ENTRY_TYPES[member]):
            assert target.malformed == 0
            assert target.entry.get(member) == value
        else:
            assert target.malformed == 1
            assert (target.info, target.online, target.entry) == before[target]

    asyncio.run(scenario())


@given(
    size=st.integers(1, 13),
    faults=st.lists(
        st.sampled_from(["none", "lost", "missing", "shifted", "duplicate"]),
        min_size=1,
        max_size=4,
    ),
)
@example(size=1, faults=["duplicate"])
def test_lists_in_pages_never_lose_children(size: int, faults: list[str]) -> None:
    """Test that a list cut into any pages, any of them lost, keeps every child.

    Only a list read in full tells that nothing is pending removal.
    """

    async def scenario() -> None:
        """Refresh a hub whose child list misbehaves in turn."""
        transport, hub = await attach("hub_h100")
        fake = transport.device
        method = CHILD_LIST[fake.dialect]
        fake.page_size = size
        children = hub.children
        for fault in faults:
            if fault == "lost":
                transport.fail(None, None, TapoKasaTimeoutError())
            elif fault != "none":
                getattr(fake, fault).add(method)
            await hub.async_refresh()
            for misbehaviour in (fake.missing, fake.shifted, fake.duplicate):
                misbehaviour.clear()
            assert hub.children == children
            assert _list_state(hub).pending_removal == 0

    asyncio.run(scenario())


class HubMachine(RuleBasedStateMachine):
    """Random histories of a hub and the devices it lists, read through the client.

    Devices vanish and come back, are paired and unpaired, the hub keeping
    some of those it was asked to forget, go out of reach and back and get
    a new firmware; pages change size, lists come truncated and requests are
    lost; buttons are pressed, the hub starts its log identifiers over,
    readers of trigger logs come and go as event entities are enabled and
    disabled, and the hub is connected again as a reload of its entry does.
    The hub, its children and the trigger logs are refreshed alone or all at
    once.

    The machine keeps a model of its own, which never calls the helpers of
    the client: the confirmed children, the complete lists in a row each of
    them missed, whether the hub lists each within reach, and the device
    each press was made on. It tells by itself whether each child list comes
    whole, from what it armed before the read: the misbehaviours of the
    list, the size of its pages, its length and the requests it lost; the
    client must reach the same verdict. After every step the children are
    the confirmed ones, each within reach as the model says, and a list not
    read in full removed none of them; every press is delivered at most
    once, in the order the presses were made, never one made before its
    reader armed, and no two requests were ever on the wire at once.
    """

    listed = Bundle("listed")

    def __init__(self) -> None:
        """Connect the hub of the fixture on an event loop of the machine."""
        super().__init__()
        self.loop = asyncio.new_event_loop()
        self.fake = FakeDevice.load("hub_h100")
        self.reachable = {
            entry["device_id"]: entry.get("status") != "offline"
            for entry in _listed(self.fake)
        }
        self.vanished: dict[str, JsonObject] = {}
        self.paired = 0
        self.installs = 0
        self.presses: dict[int, str] = {}
        self.delivered: dict[str, list[int]] = {}
        self.disabled: set[str] = set()
        self.trackers: dict[str, TapoKasaTriggerTracker] = {}
        self.armed_at: dict[str, int] = {}
        self.in_flight = 0
        self.most_in_flight = 0
        self.losses: list[TapoKasaConnectionError] = []
        self.lost: list[JsonObject] = []
        self.lists: list[TapoKasaChildList | None] = []
        self.patches: list[Any] = []
        self._connect()

    @override
    def teardown(self) -> None:
        """Stop watching the hub and close the event loop of the machine."""
        self._unwatch()
        self.loop.close()

    def _connect(self) -> None:
        """Connect the hub, starting the model of its children over.

        The list read at the connection is read in full, so the confirmed
        children are the devices of a driven category the hub lists. Each
        child gets a new reader of its trigger log, unless its events were
        disabled.
        """
        for misbehaviour in (self.fake.missing, self.fake.shifted, self.fake.duplicate):
            misbehaviour.clear()
        self.losses.clear()
        self.transport, self.hub = self.loop.run_until_complete(attach(self.fake))
        self.confirmed = {
            entry["device_id"] for entry in _listed(self.fake) if _driven(entry)
        }
        self.absent: dict[str, int] = {}
        self.unpaired: set[str] = set()
        self.incomplete = 0
        self.online = {
            device_id: self.reachable[device_id] for device_id in self.confirmed
        }
        self.trackers = {
            device_id: _machine_tracker()
            for device_id in self.confirmed.difference(self.disabled)
        }
        self.armed_at.clear()
        self._watch()

    def _watch(self) -> None:
        """Count the requests on the wire, lose those armed and keep the child lists read."""
        send = self.transport.async_send
        listing = self.hub.protocol.async_list
        method = CHILD_LIST[self.fake.dialect]

        async def counted(request: JsonObject) -> JsonObject:
            """Send a request, or lose it when a loss is armed, counting those on the wire."""
            self.in_flight += 1
            self.most_in_flight = max(self.most_in_flight, self.in_flight)
            try:
                if self.losses:
                    self.lost.append(request)
                    await asyncio.sleep(0)
                    raise self.losses.pop(0)
                return await send(request)
            finally:
                self.in_flight -= 1

        async def kept(asked: str, *args: Any, **kwargs: Any) -> TapoKasaChildList:
            """Read a list, keeping a child list read or None when it failed."""
            try:
                read = await listing(asked, *args, **kwargs)
            except TapoKasaError:
                if asked == method:
                    self.lists.append(None)
                raise
            if asked == method:
                self.lists.append(read)
            return read

        self.patches = [
            patch.object(self.transport, "async_send", counted),
            patch.object(self.hub.protocol, "async_list", kept),
        ]
        for patcher in self.patches:
            patcher.start()

    def _unwatch(self) -> None:
        """Stop counting the requests and keeping the lists of the hub."""
        for patcher in self.patches:
            patcher.stop()
        self.patches = []

    def _listed_ids(self) -> list[str]:
        """Return the identifiers the fake hub lists now, in order."""
        return [entry["device_id"] for entry in _listed(self.fake)]

    def _whole(self) -> bool:
        """Tell whether the next child list comes whole, as the machine armed it.

        A list whose pages come without it never does. A page after the
        first that starts one entry early, or at the first entry, makes the
        list incomplete, which only matters when the list takes more than
        one page. A page after the first that is lost is told after the
        read.
        """
        method = CHILD_LIST[self.fake.dialect]
        paged = (size := self.fake.page_size) is not None and len(
            _listed(self.fake)
        ) > size
        return method not in self.fake.missing and not (
            paged and (method in self.fake.shifted or method in self.fake.duplicate)
        )

    def _learn(
        self, read: TapoKasaChildList | None, *, whole: bool, first_lost: bool
    ) -> bool:
        """Bring the model up to date with a child list the hub read; tell if complete.

        Whether the list is complete is the verdict of the model, whole, which
        the client must share; a list fails as a whole only when its first
        page was lost. A complete list holds every device the hub lists, an
        incomplete one some of them. Every device the list holds starts its
        count over, is no longer taken for unpaired and takes the
        reachability the hub lists it with. Only a complete list adds the
        devices of a driven category, whose trigger logs are read unless
        their events were disabled, and counts and removes the children it
        misses.
        """
        if read is None:
            assert first_lost
            self.incomplete += 1
            return False
        assert read.complete is whole
        listed = {entry["device_id"]: entry for entry in _listed(self.fake)}
        held = {entry["device_id"] for entry in read.entries}
        assert held == listed.keys() if whole else held <= listed.keys()
        entries = (
            listed if whole else {device_id: listed[device_id] for device_id in held}
        )
        for device_id in entries:
            self.absent.pop(device_id, None)
            self.unpaired.discard(device_id)
            if device_id in self.confirmed:
                self.online[device_id] = self.reachable[device_id]
        if not whole:
            self.incomplete += 1
            assert self.hub.changes == TapoKasaChildChanges(complete=False)
            return False
        self.incomplete = 0
        added = {
            device_id
            for device_id, entry in entries.items()
            if device_id not in self.confirmed and _driven(entry)
        }
        removed = set()
        for device_id in self.confirmed.difference(entries):
            self.online[device_id] = False
            self.absent[device_id] = self.absent.get(device_id, 0) + 1
            if self.absent[device_id] >= REMOVAL_LISTS or device_id in self.unpaired:
                removed.add(device_id)
        for device_id in removed:
            del self.absent[device_id], self.online[device_id]
            self.unpaired.discard(device_id)
            self.trackers.pop(device_id, None)
        self.confirmed = (self.confirmed - removed) | added
        self.online |= {device_id: self.reachable[device_id] for device_id in added}
        self.trackers |= {
            device_id: _machine_tracker()
            for device_id in added.difference(self.disabled)
        }
        assert set(self.hub.changes.removed) == removed
        assert {child.info.device_id for child in self.hub.changes.added} == added
        return True

    def _refresh(self, *operations: Coroutine[Any, Any, object]) -> None:
        """Run refreshes at the same time, then check what the child lists read changed.

        Whether the child list comes whole is told before the refreshes run,
        and after them which of its pages were lost. A refresh may fail as a
        whole on lost requests, which only leaves the child list unread.
        """
        before = {child.info.device_id: child for child in self.hub.children}
        whole = self._whole()
        self.lists.clear()
        self.lost.clear()
        for result in self.loop.run_until_complete(_together(operations)):
            if isinstance(result, BaseException) and not isinstance(
                result, TapoKasaError
            ):
                raise result
        for misbehaviour in (self.fake.missing, self.fake.shifted, self.fake.duplicate):
            misbehaviour.clear()
        lost = {
            index
            for request in self.lost
            for index in _pages(request, CHILD_LIST[self.fake.dialect])
        }
        for read in self.lists:
            complete = self._learn(
                read, whole=whole and lost <= {0}, first_lost=0 in lost
            )
            assert self.hub.list_state == TapoKasaListState(
                complete=complete,
                incomplete_in_row=self.incomplete,
                pending_removal=len(self.absent),
            )
            entries = (
                {}
                if read is None
                else {entry["device_id"]: entry for entry in read.entries}
            )
            for child in self.hub.children:
                if (entry := entries.get(child.info.device_id)) is not None:
                    assert child.info.sw_version == entry.get("fw_ver")
        assert all(
            before[child.info.device_id] is child
            for child in self.hub.children
            if child.info.device_id in before
        )

    async def _async_events(self) -> None:
        """Read the trigger logs of the children whose events are read, page after page.

        A reader arms on its first good page: every press made before it is
        history. A failure of the query as a whole fails every reader asked.
        """
        starts = dict.fromkeys(self.trackers, 0)
        while starts:
            try:
                pages = await self.hub.async_trigger_logs(starts, MACHINE_PAGE)
            except TapoKasaError:
                for device_id in starts:
                    self.trackers[device_id].fail()
                return
            starts = {}
            for device_id, page in pages.items():
                tracker = self.trackers[device_id]
                if isinstance(page, TapoKasaDeviceError):
                    tracker.fail()
                    continue
                if not tracker.armed:
                    self.armed_at[device_id] = len(self.presses)
                feed = tracker.feed(page, hub_clock=None)
                self._deliver(device_id, feed.events)
                if feed.page_back_from is not None:
                    starts[device_id] = feed.page_back_from

    def _deliver(self, device_id: str, events: Iterable[TapoKasaTriggerLog]) -> None:
        """Check presses a reader delivers: their device, their order, delivered once."""
        delivered = self.delivered.setdefault(device_id, [])
        for event in events:
            number = event.params["press"]
            assert isinstance(number, int)
            assert self.presses[number] == device_id
            assert number > self.armed_at[device_id]
            assert not delivered or number > delivered[-1]
            delivered.append(number)

    @initialize(target=listed)
    def start(self) -> Any:
        """Offer the devices listed at the start to the rules."""
        return multiple(*self._listed_ids())

    @rule()
    def refresh_hub(self) -> None:
        """Refresh the hub alone."""
        self._refresh(self.hub.async_refresh())

    @rule(data=st.data())
    def refresh_child(self, data: st.DataObject) -> None:
        """Refresh one of the children of the hub alone, which a lost request may fail."""
        if not self.hub.children:
            return
        child = data.draw(st.sampled_from(self.hub.children))
        with suppress(TapoKasaError):
            snapshot = self.loop.run_until_complete(child.async_refresh())
            assert snapshot.get(CHILD_ENTRY) == child.entry

    @rule()
    def read_events(self) -> None:
        """Read the trigger logs of the children whose events are read."""
        self.loop.run_until_complete(self._async_events())

    @rule()
    def refresh_all_at_once(self) -> None:
        """Refresh the hub, every child and the trigger logs at the same time."""
        self._refresh(
            self.hub.async_refresh(),
            *(child.async_refresh() for child in self.hub.children),
            self._async_events(),
        )

    @rule(device_id=listed, reachable=st.booleans())
    def reach(self, device_id: str, reachable: bool) -> None:
        """Make the hub list a device within or out of reach."""
        if device_id in self._listed_ids():
            (self.fake.online if reachable else self.fake.offline)(device_id)
            self.reachable[device_id] = reachable

    @rule(device_id=listed)
    def vanish(self, device_id: str) -> None:
        """Make the hub stop listing a device."""
        if device_id in self._listed_ids():
            self.vanished[device_id] = _drop(self.fake, device_id)

    @rule(device_id=listed)
    def come_back(self, device_id: str) -> None:
        """Make the hub list again a device it stopped listing."""
        if (entry := self.vanished.pop(device_id, None)) is not None:
            _edit_list(self.fake, lambda entries: [*entries, entry])

    @rule(target=listed, driven=st.booleans())
    def pair(self, driven: bool) -> str:
        """Make the hub list a new device within reach, driven by the client or not."""
        self.paired += 1
        device_id = f"{self.paired:040X}"
        entry = (
            dict(OFFERED[0])
            | {"device_id": device_id}
            | ({} if driven else {"category": UNDRIVEN_CATEGORY})
        )
        _edit_list(self.fake, lambda entries: [*entries, entry])
        self.reachable[device_id] = True
        return device_id

    @rule(device_id=listed, kept=st.booleans())
    def unpair(self, device_id: str, kept: bool) -> None:
        """Make the hub forget a child through its device object.

        A hub that keeps the device takes the request and goes on listing
        it, as when the device is paired again at once.
        """
        if device_id not in self.confirmed or device_id not in self._listed_ids():
            return
        with (
            patch.object(self.fake, "_unpair") if kept else nullcontext(),
            suppress(TapoKasaError),
        ):
            self.loop.run_until_complete(self.hub.async_remove_child(device_id))
            self.unpaired.add(device_id)

    @rule(device_id=listed)
    def install_firmware(self, device_id: str) -> None:
        """Install a firmware on a child, which the hub then lists with its version."""
        child = next(
            (child for child in self.hub.children if child.info.device_id == device_id),
            None,
        )
        if child is None or device_id not in self._listed_ids():
            return
        with suppress(TapoKasaError):
            self.loop.run_until_complete(child.async_call("fw_download"))
        self.installs += 1
        self.fake.relist(device_id, fw_ver=f"9.{self.installs}.0 Build 260101 Rel.1")

    @rule(device_id=listed)
    def press(self, device_id: str) -> None:
        """Press a device whose trigger log the hub keeps."""
        if (child := self.fake.children.get(device_id)) is None or (
            child.trigger_logs is None
        ):
            return
        number = len(self.presses) + 1
        self.presses[number] = device_id
        self.fake.log(device_id, "singleClick", {"press": number})

    @rule()
    def reboot_hub(self) -> None:
        """Make the hub start its log identifiers over, every log emptied."""
        self.fake.last_log_id = 0
        for child in self.fake.children.values():
            if child.trigger_logs is not None:
                child.trigger_logs = []

    @rule(device_id=listed)
    def enable_events(self, device_id: str) -> None:
        """Start reading the trigger log of a child, as an event entity enabled does."""
        self.disabled.discard(device_id)
        if device_id in self.confirmed and device_id not in self.trackers:
            self.trackers[device_id] = _machine_tracker()

    @rule(device_id=listed)
    def disable_events(self, device_id: str) -> None:
        """Stop reading the trigger log of a child, as an event entity disabled does."""
        self.disabled.add(device_id)
        self.trackers.pop(device_id, None)

    @rule()
    def reload(self) -> None:
        """Connect the hub again, as a reload of its entry does."""
        self._unwatch()
        self._connect()

    @rule(fault=st.sampled_from([TapoKasaConnectionError, TapoKasaTimeoutError]))
    def lose_next_request(self, fault: type[TapoKasaConnectionError]) -> None:
        """Make the next request of the hub fail on the wire."""
        self.losses.append(fault())

    @rule(size=st.integers(1, 15))
    def resize(self, size: int) -> None:
        """Make the hub serve pages of another size."""
        self.fake.page_size = size

    @rule(misbehaviour=st.sampled_from(["missing", "shifted", "duplicate"]))
    def truncate(self, misbehaviour: str) -> None:
        """Make the next child list come truncated in a way hubs were seen to."""
        getattr(self.fake, misbehaviour).add(CHILD_LIST[self.fake.dialect])

    @invariant()
    def children_are_the_confirmed_ones(self) -> None:
        """Check that the hub has the confirmed children, each within reach as listed."""
        assert set(_ids(self.hub.children)) == self.confirmed
        assert all(
            child.online is self.online[child.info.device_id]
            for child in self.hub.children
        )
        assert _list_state(self.hub).pending_removal == len(self.absent)

    @invariant()
    def one_request_at_a_time(self) -> None:
        """Check that no two requests were ever on the wire at the same time."""
        assert self.most_in_flight <= 1


async def _together(
    operations: Iterable[Coroutine[Any, Any, object]],
) -> list[object]:
    """Run coroutines at the same time and return their results or their errors."""
    return await asyncio.gather(*operations, return_exceptions=True)


def _pages(request: object, method: str) -> list[int]:
    """Return the index each page of a list that a request asks for starts at, at any depth."""
    if isinstance(request, list):
        return [index for item in request for index in _pages(item, method)]
    if not isinstance(request, dict):
        return []
    return [
        *(
            [request["params"]["start_index"]]
            if request.get("method") == method
            else []
        ),
        *(index for value in request.values() for index in _pages(value, method)),
    ]


def _driven(entry: JsonObject) -> bool:
    """Tell whether the client drives a device a hub lists, by its category."""
    return isinstance(category := entry.get("category"), str) and category.startswith(
        DRIVEN_PREFIX
    )


def _machine_tracker() -> TapoKasaTriggerTracker:
    """Return an unarmed reader of a trigger log for the hub machine."""
    return TapoKasaTriggerTracker(
        max_entries=MACHINE_MAX_ENTRIES, stale_after=MACHINE_STALE
    )


@pytest.mark.hypothesis
@pytest.mark.timeout(MACHINE_TIMEOUT)
def test_random_histories_of_a_hub() -> None:
    """Test the device layer over random histories of the child list of a hub."""
    run_state_machine_as_test(HubMachine, settings=settings(stateful_step_count=25))
