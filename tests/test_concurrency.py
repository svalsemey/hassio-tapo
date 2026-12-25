"""Concurrency tests of the Tapo / Kasa integration, with requests held on the wire.

A device reached directly, a camera hub and a SMART hub are set up behind the
wire fake of their login scheme, and a gate of the simulated device holds a
request once it went through the HTTP exchange of a session, before the
device answers it: the read of the identity every refresh of the device
reached directly sends, or a read a hub relays to one of its children. While
it is held, the entry is unloaded, reloaded again and again, Home Assistant
stops, the device refuses the account, or actions are called on two
entities of two platforms, or twice on one entity. The identity read of the
setup is held as well, while the entry is removed, and so is the read of
the settings of the siren of the SMART hub, which it takes back only whole,
while two entities of two platforms write members of them.

Whatever happens, a request held when its entry unloads or Home Assistant
stops is cancelled and never answered, no state is written by what ran for
the entry before the unload, the device and entity registries keep their
devices and entities under the same identifiers, each transport an unload
or a failed setup ends is closed once, nothing is sent once the entry is
removed, the connection of the device is free again, and nothing is logged
at warning level or above but the refusal of the account by the device.
Writes wait for the query held, then reach the device one at a time before
the next refresh, each once, a write that fails is not sent again, and each
action returns once the device was read after its write. A write of a
whole settings object reads it only once the other write of the object
reached the device, which keeps both members written. The records of the
integration, debug ones included, are hunted for secrets in every test.

The wire fake of every login scheme holds a request the same way, which a
transport test checks on its own: a request cancelled while held never
reaches the device, and the session it was sent in serves the next one
without any other login.

A login of every scheme is also cancelled at each of its HTTP exchanges,
before the device receives it and once the device answered it: the
cancellation reaches the caller, the lock of the transport is free, and the
next request opens a whole new session.
"""

import asyncio
from collections.abc import Generator
from dataclasses import replace
from datetime import timedelta
from http import HTTPStatus
import re
from typing import Any, Final, Literal, NamedTuple, override
from unittest.mock import patch

from aiohttp import ClientSession
from aiohttp.typedefs import StrOrURL
from custom_components.tapo_kasa.client import (
    TapoKasaCredentials,
    TapoKasaDevice,
    TapoKasaDialect,
    TapoKasaEncryption,
)
from custom_components.tapo_kasa.client.transport import (
    TapoKasaTransport,
    create_transport,
)
from custom_components.tapo_kasa.const import BATTERY_UPDATE_INTERVAL, DOMAIN
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from yarl import URL

from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_NEXT,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_PASSWORD,
    CONF_USERNAME,
    SERVICE_TOGGLE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .conftest import (
    ACCOUNT,
    ENTRY_ID,
    HUB_CAMERA_ID,
    REFUSED,
    TURNS,
    Wire,
    advance,
    connection_of,
    entered_states,
    flow_sources,
    setup_integration,
    unexpected_warnings,
    unlocked,
    until_held,
)
from .fake_device import BATCH, RELAYS, FakeDevice, FakeResponse
from .wire_aes import AesWire
from .wire_klap import HANDSHAKE2, KlapWire
from .wire_passthrough import PASSWORD, PassthroughWire
from .wire_tpap import TpapWire

pytestmark = pytest.mark.usefixtures("secret_hunt")

# Fixtures of a device reached directly, of a camera hub and of a SMART hub.
DIRECT: Final = "camera_c225"
CAMERA_HUB: Final = "hub_h200"
SMART_HUB: Final = "hub_h100"
HUBS: Final = (CAMERA_HUB, SMART_HUB)

# Identifier of the light switch paired with the SMART hub whose LED the
# tests switch.
PORCH_ID: Final = "4D7A0CD210C36156AFC8A69287AEEC8EA76F1AE4"


class Write(NamedTuple):
    """Action called on an entity, and the method the device runs for it."""

    domain: str
    service: str
    entity_id: str
    method: str


# Actions on two entities of each fixture, on the device reached directly, on
# a hub and on a device paired with it. Home Assistant runs the actions of one
# platform one at a time, so the entities belong to two platforms, whose
# writes reach the connection of the device together.
WRITES: Final = [
    pytest.param(
        DIRECT,
        (
            Write(
                SWITCH_DOMAIN,
                SERVICE_TOGGLE,
                "switch.living_room_camera_led",
                "setLedStatus",
            ),
            Write(
                SELECT_DOMAIN,
                SERVICE_SELECT_NEXT,
                "select.living_room_camera_night_vision",
                "setNightVisionModeConfig",
            ),
        ),
        id="direct",
    ),
    pytest.param(
        CAMERA_HUB,
        (
            Write(
                SWITCH_DOMAIN, SERVICE_TOGGLE, "switch.hallway_hub_led", "setLedStatus"
            ),
            Write(
                SELECT_DOMAIN,
                SERVICE_SELECT_NEXT,
                "select.garden_camera_motion_detection_sensitivity",
                "setDetectionConfig",
            ),
        ),
        id="camera_hub",
    ),
    pytest.param(
        SMART_HUB,
        (
            Write(
                SWITCH_DOMAIN, SERVICE_TOGGLE, "switch.porch_light_led", "set_led_off"
            ),
            Write(
                SELECT_DOMAIN,
                SERVICE_SELECT_NEXT,
                "select.hallway_hub_siren_volume",
                "set_alarm_configure",
            ),
        ),
        id="smart_hub",
    ),
]

# Switch of the device reached directly and of a device paired with each hub,
# with the paired device that runs its write, and the method of that write.
SAME_WRITES: Final = [
    pytest.param(
        DIRECT, "switch.living_room_camera_led", None, "setLedStatus", id="direct"
    ),
    pytest.param(
        CAMERA_HUB,
        "switch.garden_camera_led",
        HUB_CAMERA_ID,
        "setLedStatus",
        id="camera_hub",
    ),
    pytest.param(
        SMART_HUB, "switch.porch_light", PORCH_ID, "set_device_info", id="smart_hub"
    ),
]

# Read and write of the settings of the siren of the SMART hub, which it takes
# back only whole, and the entities of two platforms that each write one
# member of them.
SIREN_SETTINGS: Final = "get_alarm_configure"
SIREN_SETTINGS_WRITE: Final = "set_alarm_configure"
SIREN_DURATION: Final = "number.hallway_hub_siren_duration"
SIREN_VOLUME: Final = "select.hallway_hub_siren_volume"

# Start of the records Home Assistant writes for a coordinator whose device
# refuses the account.
AUTHENTICATION_FAILED: Final = (
    "custom_components.tapo_kasa.coordinator: Authentication failed while fetching"
)

# Method of the identity read every refresh of a device reached directly
# sends, per dialect.
IDENTITY: Final = {
    TapoKasaDialect.CAMERA: "getDeviceInfo",
    TapoKasaDialect.SMART: "get_device_info",
}

# What a test holds: the identity read of the device reached directly, or a
# read a hub relays to a child.
REFRESH: Final = "refresh"
RELAY: Final = "relay"

# Every fixture with what can be held on it.
HELD: Final = [
    pytest.param(DIRECT, REFRESH, id="direct-refresh"),
    pytest.param(CAMERA_HUB, REFRESH, id="camera_hub-refresh"),
    pytest.param(CAMERA_HUB, RELAY, id="camera_hub-relay"),
    pytest.param(SMART_HUB, REFRESH, id="smart_hub-refresh"),
    pytest.param(SMART_HUB, RELAY, id="smart_hub-relay"),
]

# Step by which the time moves until a request is held, the interval of the
# state poll of a hub, and the longest wait, past the interval of the
# devices read rarely, whose reads a hub relays.
STEP: Final = timedelta(seconds=5)
LONGEST_WAIT: Final = BATTERY_UPDATE_INTERVAL + timedelta(minutes=1)

# Reloads of the reload loop.
RELOADS: Final = 20

# Fixtures of a device of each login scheme.
SCHEMES: Final = [
    pytest.param(DIRECT, id="passthrough"),
    pytest.param("hub_h100_klap", id="klap"),
    pytest.param(SMART_HUB, id="aes"),
    pytest.param("hub_h100_tpap", id="tpap"),
]

# Account the simulated devices refuse while a test needs them to.
REFUSED_USERNAME: Final = "someone-else"
REFUSED_PASSWORD: Final = "another-password"

# Registry entries of the entry: devices by identifiers, with their id, their
# hub and their names, and entities by unique id, with their entity id and
# device.
type Registries = tuple[
    dict[frozenset[tuple[str, str]], tuple[str, str | None, str | None]],
    dict[str, tuple[str, str | None]],
]


@pytest.fixture(name="closed")
def closed_fixture() -> Generator[list[TapoKasaTransport]]:
    """Record every transport closed, once per call of its close."""
    closed: list[TapoKasaTransport] = []
    close = TapoKasaTransport.async_close

    async def record(transport: TapoKasaTransport) -> None:
        """Record the transport, then close it."""
        closed.append(transport)
        await close(transport)

    with patch.object(TapoKasaTransport, "async_close", record):
        yield closed


@pytest.fixture(name="opened")
def opened_fixture() -> Generator[list[TapoKasaTransport]]:
    """Record every transport created, in order."""
    opened: list[TapoKasaTransport] = []
    create = TapoKasaTransport.__init__

    def record(transport: TapoKasaTransport, *args: Any, **kwargs: Any) -> None:
        """Create the transport, then record it."""
        create(transport, *args, **kwargs)
        opened.append(transport)

    with patch.object(TapoKasaTransport, "__init__", record):
        yield opened


class _Gate(asyncio.Event):
    """Gate of a simulated device that also tells when a request waits at it.

    A setup logs in before its first request, which may draw a key in an
    executor thread: a test waits for the request on this event rather than
    for a number of turns of the event loop.
    """

    def __init__(self) -> None:
        """Start closed, without any request waiting."""
        super().__init__()
        self.reached = asyncio.Event()

    @override
    async def wait(self) -> Literal[True]:
        """Tell that a request waits at the gate, then wait until it opens."""
        self.reached.set()
        return await super().wait()


def _gated(device: FakeDevice, held: str) -> str:
    """Return the name of the requests a test holds on a device."""
    return IDENTITY[device.dialect] if held == REFRESH else RELAYS[device.dialect][0]


def _registries(hass: HomeAssistant) -> Registries:
    """Return the registry entries of the entry, with what identifies them."""
    return (
        {
            frozenset(device.identifiers): (
                device.id,
                device.via_device_id,
                device.name,
            )
            for device in dr.async_entries_for_config_entry(
                dr.async_get(hass), ENTRY_ID
            )
        },
        {
            entity.unique_id: (entity.entity_id, entity.device_id)
            for entity in er.async_entries_for_config_entry(
                er.async_get(hass), ENTRY_ID
            )
        },
    )


def _states(hass: HomeAssistant) -> dict[str, tuple[str, dict[str, Any]]]:
    """Return the state and the attributes of every entity."""
    return {
        state.entity_id: (state.state, dict(state.attributes))
        for state in hass.states.async_all()
    }


def _unavailable(hass: HomeAssistant) -> set[str]:
    """Return the entities that are unavailable."""
    return {
        entity_id
        for entity_id, (state, _) in _states(hass).items()
        if state == STATE_UNAVAILABLE
    }


def _answered(device: FakeDevice) -> list[dict[str, Any]]:
    """Return the requests held on a device that it answered."""
    return [request for request in device.held if request in device.wire]


def _logins(wire: Wire) -> int:
    """Return the logins the simulated device granted.

    A KLAP device grants one with each second handshake it accepts.
    """
    match wire:
        case PassthroughWire():
            return wire.granted
        case AesWire() | TpapWire():
            return wire.logins
        case KlapWire():
            return sum(
                exchange.name == HANDSHAKE2 and exchange.status == HTTPStatus.OK
                for exchange in wire.exchanges
            )


def _refuse_account(wire: Wire, *, refused: bool) -> None:
    """Make the simulated device refuse the account of the entry, or accept it again.

    The session in progress is forgotten either way, so that the next
    request logs in.
    """
    match wire:
        case PassthroughWire():
            wire.username = REFUSED_USERNAME if refused else "admin"
        case AesWire():
            wire.credentials = replace(
                wire.credentials, password=REFUSED_PASSWORD if refused else PASSWORD
            )
    wire.expire()


def _identity(device: FakeDevice) -> dict[str, Any]:
    """Return the request that reads the identity of a device, in its dialect.

    A camera reads it within a batch, the only form some of its channels
    accept.
    """
    if device.dialect is TapoKasaDialect.SMART:
        return {"method": IDENTITY[device.dialect]}
    return {
        "method": BATCH,
        "params": {
            "requests": [
                {
                    "method": IDENTITY[device.dialect],
                    "params": {"device_info": {"name": ["basic_info"]}},
                }
            ]
        },
    }


async def _turns() -> None:
    """Let the event loop run as long as a request takes at most to reach a gate."""
    for _ in range(TURNS):
        await asyncio.sleep(0)


def _time_out(_params: object) -> None:
    """Answer nothing within the time limit of any client."""
    raise TimeoutError


async def _act(
    hass: HomeAssistant, device: FakeDevice, domain: str, service: str, entity_id: str
) -> int:
    """Call an action on an entity and return the requests the device then received."""
    await hass.services.async_call(
        domain, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    return len(device.wire)


async def _hold(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, device: FakeDevice, name: str
) -> asyncio.Event:
    """Hold the requests that carry a name, and move the time until one waits.

    The gate is returned closed, with the request waiting at it.
    """
    (gate := device.gate(name)).clear()
    held, waited = len(device.held), timedelta()
    while len(device.held) == held:
        if (waited := waited + STEP) > LONGEST_WAIT:
            pytest.fail(f"No request carrying {name} was sent")
        freezer.tick(STEP)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert name in str(device.held[-1])
    return gate


@pytest.mark.parametrize(("fixture_name", "held"), HELD)
async def test_unload_while_held(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    closed: list[TapoKasaTransport],
    held: str,
) -> None:
    """Test that an unload cancels a held request, which never writes anything."""
    await setup_integration(hass, mock_config_entry)
    device: TapoKasaDevice = mock_config_entry.runtime_data.device
    registries = _registries(hass)
    gate = await _hold(hass, freezer, fake_device, _gated(fake_device, held))

    assert await hass.config_entries.async_unload(ENTRY_ID)
    await hass.async_block_till_done()
    unloaded = _states(hass)
    gate.set()
    await advance(hass, freezer, LONGEST_WAIT)

    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
    assert not _answered(fake_device)
    assert _states(hass) == unloaded
    assert _unavailable(hass) == set(unloaded)
    assert _registries(hass) == registries
    assert closed == [device.protocol.transport]
    assert unlocked(device)
    assert not unexpected_warnings(caplog)


@pytest.mark.parametrize("refused", [False, True], ids=["answered", "refused"])
@pytest.mark.parametrize("fixture_name", [DIRECT, *HUBS])
async def test_remove_during_setup(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    opened: list[TapoKasaTransport],
    closed: list[TapoKasaTransport],
    refused: bool,
) -> None:
    """Test an entry removed while its setup waits for the identity of the device.

    Home Assistant removes the entry once the setup is over: the device
    answers the read held, and the entry is set up then unloaded, or
    refuses it, and the setup ends to be tried again. Either way the entry
    ends removed and not loaded, the one transport the setup opened is
    closed once, and nothing is sent to the device afterwards.
    """
    name = IDENTITY[fake_device.dialect]
    gate = fake_device.gates[name] = _Gate()
    states = entered_states(mock_config_entry)
    mock_config_entry.add_to_hass(hass)
    setup = hass.async_create_task(hass.config_entries.async_setup(ENTRY_ID))
    reached = hass.async_create_task(gate.reached.wait())
    await asyncio.wait((setup, reached), return_when=asyncio.FIRST_COMPLETED)
    assert reached.done()

    removal = hass.async_create_task(hass.config_entries.async_remove(ENTRY_ID))
    await _turns()
    assert not removal.done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_IN_PROGRESS
    if refused:
        fake_device.set(name, REFUSED)
    gate.set()

    await setup
    await removal
    await hass.async_block_till_done(wait_background_tasks=True)
    sent = len(fake_device.wire)
    await advance(hass, freezer, LONGEST_WAIT)

    (transport,) = opened
    assert states == [
        ConfigEntryState.SETUP_IN_PROGRESS,
        *(
            (ConfigEntryState.SETUP_RETRY,)
            if refused
            else (ConfigEntryState.LOADED, ConfigEntryState.UNLOAD_IN_PROGRESS)
        ),
        ConfigEntryState.NOT_LOADED,
    ]
    assert not hass.config_entries.async_entries(DOMAIN)
    assert len(fake_device.wire) == sent
    assert closed == [transport]
    assert unlocked(transport)
    assert not unexpected_warnings(caplog)


@pytest.mark.parametrize("fixture_name", [DIRECT, *HUBS])
async def test_reload_loop_while_held(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    wire: Wire,
    closed: list[TapoKasaTransport],
) -> None:
    """Test reloads that each find a refresh held, the old refresh never answered.

    The gate opens once the unload of a reload is over, so that the setup
    that follows reads the device. The entry ends with one session, the
    coordinators and registry entries it had once every device was read,
    and each transport closed once.
    """
    await setup_integration(hass, mock_config_entry)
    await advance(hass, freezer, LONGEST_WAIT)
    registries = _registries(hass)
    coordinators = set(mock_config_entry.runtime_data.coordinators)
    devices = [mock_config_entry.runtime_data.device]
    name = _gated(fake_device, REFRESH)

    for _ in range(RELOADS):
        gate = await _hold(hass, freezer, fake_device, name)

        @callback
        def release(gate: asyncio.Event = gate) -> None:
            """Open the gate once the entry is unloaded."""
            if mock_config_entry.state is ConfigEntryState.NOT_LOADED:
                gate.set()

        stop_following = mock_config_entry.async_on_state_change(release)
        assert await hass.config_entries.async_reload(ENTRY_ID)
        stop_following()
        devices.append(mock_config_entry.runtime_data.device)

    await advance(hass, freezer, LONGEST_WAIT)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert len(fake_device.held) == RELOADS
    assert not _answered(fake_device)
    assert _registries(hass) == registries
    assert set(mock_config_entry.runtime_data.coordinators) == coordinators
    assert _logins(wire) == RELOADS + 1
    assert closed == [device.protocol.transport for device in devices[:-1]]
    assert unlocked(*devices)
    assert not unexpected_warnings(caplog)


@pytest.mark.parametrize(("fixture_name", "held"), HELD)
async def test_stop_while_held(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    held: str,
) -> None:
    """Test that Home Assistant stops at once with a request held, never answered."""
    await setup_integration(hass, mock_config_entry)
    device: TapoKasaDevice = mock_config_entry.runtime_data.device
    gate = await _hold(hass, freezer, fake_device, _gated(fake_device, held))

    await hass.async_stop()
    gate.set()
    await hass.async_block_till_done()

    assert not _answered(fake_device)
    assert unlocked(device)
    assert not unexpected_warnings(caplog)


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.parametrize("platforms", [[Platform.SELECT, Platform.SWITCH]])
@pytest.mark.parametrize(("fixture_name", "writes"), WRITES)
async def test_writes_during_refresh(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    writes: tuple[Write, ...],
) -> None:
    """Test actions on two entities called at once while a refresh is held.

    Nothing reaches the device while the refresh holds its connection. Once
    the read held is answered, the refresh ends, then each write reaches
    the device once, both before the next refresh of any device, and each
    action returns only once a refresh read the device after its write.
    """
    await setup_integration(hass, mock_config_entry)
    await advance(hass, freezer, LONGEST_WAIT)
    device: TapoKasaDevice = mock_config_entry.runtime_data.device
    identity = IDENTITY[fake_device.dialect]
    gate = await _hold(hass, freezer, fake_device, identity)
    start, exchanges = len(fake_device.wire), aioclient_mock.call_count

    actions = [
        hass.async_create_task(
            _act(hass, fake_device, write.domain, write.service, write.entity_id)
        )
        for write in writes
    ]
    await _turns()
    assert aioclient_mock.call_count == exchanges
    assert not any(action.done() for action in actions)
    gate.set()
    returned = await asyncio.gather(*actions)

    sent = [str(request) for request in fake_device.wire]
    written = [
        [index for index in range(start, len(sent)) if write.method in sent[index]]
        for write in writes
    ]
    refreshes = [
        index for index in range(start + 1, len(sent)) if identity in sent[index]
    ]
    assert fake_device.wire[start] == fake_device.held[-1]
    assert [len(indexes) for indexes in written] == [1] * len(writes)
    assert max(index for (index,) in written) < refreshes[0]
    assert all(
        any(index < refresh < end for refresh in refreshes)
        for (index,), end in zip(written, returned, strict=True)
    )
    assert unlocked(device)
    assert not unexpected_warnings(caplog)


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.parametrize("platforms", [[Platform.SWITCH]])
@pytest.mark.parametrize(
    "second",
    [
        pytest.param(None, id="accepted"),
        pytest.param(REFUSED, id="refused"),
        pytest.param(_time_out, id="timed_out"),
    ],
)
@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "child_id", "method"), SAME_WRITES
)
async def test_same_write_twice(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    child_id: str | None,
    method: str,
    second: FakeResponse | None,
) -> None:
    """Test the same action called twice at once while a refresh is held.

    Both writes wait for the refresh, then reach the device one after the
    other, each once. A device that refuses the second one, or lets the
    time limit pass while the write holds the connection, makes its action
    raise the translated error without sending the write again, and leaves
    the first one done. The connection is then free, and a third call
    writes again.
    """
    await setup_integration(hass, mock_config_entry)
    await advance(hass, freezer, LONGEST_WAIT)
    device: TapoKasaDevice = mock_config_entry.runtime_data.device
    target = fake_device if child_id is None else fake_device.children[child_id]
    if second is not None:
        target.set(method, [answer := target.responses[method], second, answer])
    service = (
        SERVICE_TURN_OFF
        if hass.states.get(entity_id).state == STATE_ON
        else SERVICE_TURN_ON
    )
    sent = len(target.requests(method))
    gate = await _hold(hass, freezer, fake_device, IDENTITY[fake_device.dialect])
    exchanges = aioclient_mock.call_count

    actions = [
        hass.async_create_task(
            _act(hass, fake_device, SWITCH_DOMAIN, service, entity_id)
        )
        for _ in range(2)
    ]
    await _turns()
    assert aioclient_mock.call_count == exchanges
    gate.set()
    outcomes = await asyncio.gather(*actions, return_exceptions=True)

    errors = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
    assert [isinstance(outcome, BaseException) for outcome in outcomes] == [
        False,
        second is not None,
    ]
    assert all(
        isinstance(error, HomeAssistantError)
        and error.translation_domain == DOMAIN
        and error.translation_key is not None
        for error in errors
    )
    assert len(target.requests(method)) == sent + 2
    assert unlocked(device)
    await _act(hass, fake_device, SWITCH_DOMAIN, service, entity_id)
    assert len(target.requests(method)) == sent + 3
    assert not unexpected_warnings(caplog)


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.parametrize("platforms", [[Platform.NUMBER, Platform.SELECT]])
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_writes_of_one_settings_object(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test actions on two entities that write members of one settings object at once.

    Each write reads the object just before it sends it back whole with its
    own member changed. The read of the first write is held: the second
    write waits until the first one reached the hub before it reads the
    object, although the connection serves a read waiting for it before a
    write asked for later, so the hub keeps both members, and each entity
    shows its own.
    """
    await setup_integration(hass, mock_config_entry)
    device: TapoKasaDevice = mock_config_entry.runtime_data.device
    settings = fake_device.responses[SIREN_SETTINGS]
    written = settings | {"duration": 60, "volume": "high"}
    assert written != settings
    gate = fake_device.gate(SIREN_SETTINGS)

    actions = [
        hass.async_create_task(
            hass.services.async_call(
                NUMBER_DOMAIN,
                SERVICE_SET_VALUE,
                {ATTR_ENTITY_ID: SIREN_DURATION, ATTR_VALUE: 60},
                blocking=True,
            )
        ),
        hass.async_create_task(
            hass.services.async_call(
                SELECT_DOMAIN,
                SERVICE_SELECT_OPTION,
                {ATTR_ENTITY_ID: SIREN_VOLUME, ATTR_OPTION: "high"},
                blocking=True,
            )
        ),
    ]
    await until_held(fake_device)
    await _turns()
    assert not any(action.done() for action in actions)
    gate.set()
    await asyncio.gather(*actions)

    assert fake_device.responses[SIREN_SETTINGS] == written
    assert fake_device.requests(SIREN_SETTINGS_WRITE)[-1].params == written
    assert hass.states.get(SIREN_DURATION).state == "60"
    assert hass.states.get(SIREN_VOLUME).state == "high"
    assert unlocked(device)
    assert not unexpected_warnings(caplog)


@pytest.mark.parametrize(
    ("fixture_name", "account"),
    [
        pytest.param(CAMERA_HUB, {}, id="camera_hub"),
        pytest.param(SMART_HUB, {CONF_USERNAME: ACCOUNT}, id="smart_hub"),
    ],
)
async def test_reauth_while_relay_held(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    wire: Wire,
    account: dict[str, str],
) -> None:
    """Test a hub that refuses the account while a read relayed to a child is held.

    The read was sent within the session, so the hub answers it once it is
    released, and the refreshes that follow meet the refusal: a single
    reauthentication starts, the entities become unavailable, and once the
    account is accepted again the entry reloads with the registry entries
    it had, every device read again: only the entities of a child out of
    reach before stay unavailable. Nothing is logged at warning level or
    above but the refusal each coordinator meets.
    """
    await setup_integration(hass, mock_config_entry)
    await advance(hass, freezer, LONGEST_WAIT)
    registries, unavailable = _registries(hass), _unavailable(hass)
    gate = await _hold(hass, freezer, fake_device, _gated(fake_device, RELAY))
    _refuse_account(wire, refused=True)

    gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    await advance(hass, freezer, STEP)
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)

    assert _answered(fake_device) == fake_device.held
    assert flow_sources(hass) == [SOURCE_REAUTH]
    assert _unavailable(hass) == set(_states(hass))

    _refuse_account(wire, refused=False)
    (flow,) = hass.config_entries.flow.async_progress()
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], account | {CONF_PASSWORD: PASSWORD}
    )
    await hass.async_block_till_done()
    await advance(hass, freezer, LONGEST_WAIT)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert not flow_sources(hass)
    assert _registries(hass) == registries
    assert _unavailable(hass) == unavailable
    assert unlocked(mock_config_entry.runtime_data.device)
    assert all(
        warning.startswith(AUTHENTICATION_FAILED)
        for warning in unexpected_warnings(caplog)
    )


def _transport(
    session: ClientSession, device: FakeDevice, encryption: TapoKasaEncryption
) -> TapoKasaTransport:
    """Return a transport to the simulated device of a login scheme, without any traffic."""
    return create_transport(
        session,
        connection_of(encryption, device.dialect),
        TapoKasaCredentials(
            username=ACCOUNT if device.dialect is TapoKasaDialect.SMART else "admin",
            password=PASSWORD,
        ),
    )


def _address(url: URL) -> tuple[str, tuple[str, ...]]:
    """Return the path of an exchange, its session token left out, and the names of its query."""
    return re.sub("stok=[^/]*", "stok", url.path), tuple(sorted(url.query))


class _Exchanges:
    """HTTP exchanges of a client session, one of which can be held.

    Every exchange is recorded by its address in sent, which a test clears
    when it starts counting. A hold stops the exchange of a rank, counted
    from the hold, before the device receives it or once the device
    answered it, and keeps it there until its task is cancelled; held is set
    as soon as it waits, or when the task ends without reaching it.
    """

    def __init__(self, aioclient_mock: AiohttpClientMocker) -> None:
        """Answer every exchange through the HTTP mock, without any hold."""
        self.sent: list[tuple[str, tuple[str, ...]]] = []
        self.held = asyncio.Event()
        self._match = aioclient_mock.match_request
        self._rank: int | None = None
        self._answered = False

    def hold(self, rank: int, task: asyncio.Task[Any], *, answered: bool) -> None:
        """Hold the exchange of a rank a task sends, counted from now on."""
        self.sent.clear()
        self.held.clear()
        self._rank, self._answered = rank, answered
        task.add_done_callback(lambda _: self.held.set())

    async def request(self, method: str, url: StrOrURL, **kwargs: Any) -> Any:
        """Record an exchange and let the HTTP mock answer it, unless it is held."""
        self.sent.append(_address(URL(url)))
        if len(self.sent) - 1 != self._rank:
            return await self._match(method, url, **kwargs)
        self._rank = None
        if self._answered:
            await self._match(method, url, **kwargs)
        self.held.set()
        return await asyncio.get_running_loop().create_future()


@pytest.mark.parametrize("fixture_name", SCHEMES)
async def test_wire_holds_a_request(
    session: ClientSession,
    fake_device: FakeDevice,
    wire: Wire,
    encryption: TapoKasaEncryption,
) -> None:
    """Test that the wire of each login scheme holds a request at a gate.

    The request has gone through the HTTP exchange of the session when it
    waits. Cancelled there, it never reaches the device, and the next
    request of the same session is answered once the gate opens, without
    any other login: the cancellation left the session of the transport as
    it was.
    """
    transport = _transport(session, fake_device, encryption)
    request = _identity(fake_device)
    answer = await transport.async_send(request)
    logins = _logins(wire)
    gate = fake_device.gate(IDENTITY[fake_device.dialect])

    cancelled = asyncio.create_task(transport.async_send(request))
    await until_held(fake_device)
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    gate.set()

    assert len(fake_device.wire) == 1

    gate.clear()
    answered = asyncio.create_task(transport.async_send(request))
    await until_held(fake_device, 2)
    assert not answered.done()
    gate.set()

    assert await answered == answer
    assert len(fake_device.wire) == 2
    assert _logins(wire) == logins == 1
    assert all(IDENTITY[fake_device.dialect] in str(held) for held in fake_device.held)
    assert unlocked(transport)
    await transport.async_close()


@pytest.mark.usefixtures("wire")
@pytest.mark.parametrize("answered", [False, True], ids=["unanswered", "answered"])
@pytest.mark.parametrize("fixture_name", SCHEMES)
async def test_login_cancelled_at_each_exchange(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    fake_device: FakeDevice,
    encryption: TapoKasaEncryption,
    answered: bool,
) -> None:
    """Test that a login cancelled at any of its exchanges leaves no session half built.

    Each exchange of the login of each scheme is held in turn, before the
    device receives it or once it answered it, and the request that started
    the login is cancelled there. The cancellation reaches the caller, the
    lock of the transport is free, and the next request is answered after a
    whole new login: the exchanges a transport sends once its session is
    forgotten, preceded by those that only teach it about the device, such
    as the form of the account name a SPAKE2+ device expects, as long as
    they did not come back.
    """
    exchanges = _Exchanges(aioclient_mock)
    object.__setattr__(session, "_request", exchanges.request)
    request = _identity(fake_device)
    first = _transport(session, fake_device, encryption)
    answer = await first.async_send(request)
    fresh = list(exchanges.sent)
    exchanges.sent.clear()
    first.reset()
    assert await first.async_send(request) == answer
    renewed = list(exchanges.sent)
    await first.async_close()
    learning = len(fresh) - len(renewed)
    assert fresh[learning:] == renewed
    assert len(renewed) >= 2

    for rank in range(len(fresh) - 1):
        transport = _transport(session, fake_device, encryption)
        cancelled = asyncio.create_task(transport.async_send(request))
        exchanges.hold(rank, cancelled, answered=answered)
        await exchanges.held.wait()
        assert not cancelled.done()
        assert exchanges.sent == fresh[: rank + 1]
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        assert unlocked(transport)

        exchanges.sent.clear()
        assert await transport.async_send(request) == answer
        assert exchanges.sent == (renewed if rank >= learning else fresh)
        await transport.async_close()
