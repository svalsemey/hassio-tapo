"""Tests of the ONVIF event manager of the Tapo / Kasa integration.

The camera answers ONVIF through OnvifWire on the HTTP mock, next to the
wire fake of its control channel, and the manager runs as it does in Home
Assistant, holding its subscription for the detection sensors. Each pull of
the manager is held by the simulated camera until the test releases it, so
that the test decides what every pull brings and when.
"""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from functools import partial
import logging
from operator import contains
from typing import Final
from unittest.mock import patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa.binary_sensor import DETECTIONS
from custom_components.tapo_kasa.const import CONF_STREAM_PASSWORD, DOMAIN
from custom_components.tapo_kasa.events import async_delete_issue
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, Platform
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.event import async_track_state_change_event

from .conftest import ENTRY_ID, fixtures_to_set_up, setup_integration
from .fake_device import CAMERA_FIXTURES, HUB_FIXTURES
from .wire_onvif import PASSWORD, OnvifWire, notification

# Motion sensor of the simulated camera.
MOTION: Final = "binary_sensor.living_room_camera_motion"

# Topic and data item of a motion, and its source on the main lens.
MOTION_TOPIC: Final = "tns1:RuleEngine/CellMotionDetector/Motion"
MAIN_LENS: Final = {"VideoSourceConfigurationToken": "vsconf"}

# Topic of a digital input, which no sensor follows.
INPUT_TOPIC: Final = "tns1:Device/Trigger/DigitalInput"

# Logger of the event manager.
EVENTS_LOGGER: Final = "custom_components.tapo_kasa.events"

# Identifier of the repair issue of the test entry.
ISSUE_ID: Final = f"onvif_unavailable_{ENTRY_ID}"

# Delays in seconds before the attempts that follow a failure, in order.
RETRY_DELAYS: Final = (10, 20, 40, 80)

# Fixtures of the devices that serve no ONVIF event: the devices of the SMART
# dialect and the hubs, which relay no stream of their cameras.
WITHOUT_EVENTS: Final = sorted(
    set(fixtures_to_set_up())
    .difference(CAMERA_FIXTURES)
    .union(fixtures_to_set_up(HUB_FIXTURES))
)

pytestmark = pytest.mark.usefixtures("no_idle_pause")

# Operations of the camera that create a subscription, in order.
SUBSCRIBE: Final = [
    "GetSystemDateAndTime",
    "GetCapabilities",
    "CreatePullPointSubscription",
]


async def until(condition: Callable[[], object]) -> None:
    """Let the background tasks run until a condition holds."""
    for _ in range(2000):
        if condition():
            return
        await asyncio.sleep(0)
    pytest.fail("The background tasks did not reach the expected state")


def motion(value: str, *, operation: str = "Changed") -> str:
    """Return a motion message of the main lens."""
    return notification(
        MOTION_TOPIC, {"IsMotion": value}, operation=operation, source=MAIN_LENS
    )


class Pulls:
    """Hold each pull of the manager until the test releases it."""

    def __init__(self, wire: OnvifWire) -> None:
        """Hold the next pull of the camera."""
        self._wire = wire
        self._gate = wire.hold("PullMessages")
        self._served = 0

    async def wait(self) -> None:
        """Wait until the manager sent its next pull and the camera holds it."""
        await until(self._held)

    async def release(self, *messages: str, wait: bool = True) -> None:
        """Answer the held pull with messages, then wait for the next pull.

        Without wait, the test goes on as soon as the pull is answered, for a
        pull that ends the subscription.
        """
        self._wire.messages.extend(messages)
        gate, self._gate = self._gate, self._wire.hold("PullMessages")
        self._served += 1
        gate.set()
        await (self.wait() if wait else until(self._answered))

    def _answered(self) -> bool:
        """Tell whether the camera answered every pull released so far."""
        return self._wire.operations().count("PullMessages") == self._served

    def _held(self) -> bool:
        """Tell whether the camera holds a pull after answering the others."""
        return "PullMessages" in self._wire.waiting and self._answered()


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the binary sensor platform."""
    return [Platform.BINARY_SENSOR]


@pytest.fixture(name="stream_account")
def stream_account_fixture() -> bool:
    """Give the entry the camera account, which ONVIF takes."""
    return True


@pytest.fixture(name="pulls")
def pulls_fixture(onvif: OnvifWire) -> Pulls:
    """Hold the pulls of the manager from the first one."""
    return Pulls(onvif)


def failures(caplog: pytest.LogCaptureFixture) -> list[int]:
    """Return the level of each failure of the events logged so far."""
    return [
        record.levelno
        for record in caplog.records
        if record.name == EVENTS_LOGGER and "are not received" in record.message
    ]


def failed(caplog: pytest.LogCaptureFixture, count: int) -> bool:
    """Tell whether a number of failures of the events was logged."""
    return len(failures(caplog)) == count


def state_is(hass: HomeAssistant, entity_id: str, state: str) -> bool:
    """Tell whether an entity is in a state."""
    return hass.states.get(entity_id).state == state


def track_states(hass: HomeAssistant, entity_id: str) -> list[str]:
    """Return the list the states an entity takes from now on are added to."""
    states: list[str] = []

    @callback
    def _record(event: Event[EventStateChangedData]) -> None:
        """Record the new state of the entity."""
        if (state := event.data["new_state"]) is not None:
            states.append(state.state)

    async_track_state_change_event(hass, entity_id, _record)
    return states


async def _advance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float
) -> None:
    """Move the time forward and run what was planned until then."""
    freezer.tick(seconds)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_subscription(
    hass: HomeAssistant,
    onvif: OnvifWire,
    pulls: Pulls,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the setup subscribes and the unload cancels the subscription.

    The sensors are available once a pull succeeded on the subscription.
    """
    await setup_integration(hass, mock_config_entry)
    await pulls.wait()

    assert onvif.operations() == SUBSCRIBE
    assert len(onvif.subscriptions) == 1
    assert hass.states.get(MOTION).state == STATE_UNAVAILABLE

    await pulls.release()
    assert hass.states.get(MOTION).state == STATE_OFF

    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
    assert onvif.operations() == [*SUBSCRIBE, "PullMessages", "Unsubscribe"]
    assert not onvif.subscriptions


async def test_renewal(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the subscription is renewed once half its lifetime is spent."""
    await pulls.wait()
    await pulls.release()
    assert "Renew" not in onvif.operations()

    # The pending pull carries a token of the earlier time, so the clock of
    # the camera only moves once the renewal is on its way.
    freezer.tick(300)
    renewal = onvif.hold("Renew")
    await pulls.release(wait=False)
    await until(partial(contains, onvif.waiting, "Renew"))
    onvif.now += timedelta(seconds=300)
    renewal.set()
    await pulls.wait()

    assert onvif.operations()[-1] == "Renew"
    assert hass.states.get(MOTION).state == STATE_OFF


async def test_events_dispatched(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a detection reaches its sensor and other events are ignored.

    Each ignored topic is logged once, up to a number of topics.
    """
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await pulls.wait()

    with patch("custom_components.tapo_kasa.events._IGNORED_LIMIT", 2):
        await pulls.release(
            notification(INPUT_TOPIC, {"LogicalState": "true"}),
            notification(INPUT_TOPIC, {"LogicalState": "false"}),
            notification(MOTION_TOPIC, {"IsMotion": "maybe"}, source=MAIN_LENS),
            notification(f"{INPUT_TOPIC}/Other", {"LogicalState": "true"}),
            motion("true"),
        )

    assert hass.states.get(MOTION).state == STATE_ON
    assert [
        record.message
        for record in caplog.records
        if record.name == EVENTS_LOGGER and record.levelno == logging.DEBUG
    ] == [
        f"Ignoring events of topic {INPUT_TOPIC}",
        f"Ignoring events of topic {MOTION_TOPIC}",
    ]


async def test_lost_subscription(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a subscription the camera dropped is replaced after a delay.

    The detections of the sensors are forgotten meanwhile, and the camera
    sends them again with the new subscription: a detection still going on
    goes from unavailable to on, which no motion trigger counts as a new
    detection, without passing through off.
    """
    await pulls.wait()
    await pulls.release(motion("true"))
    assert hass.states.get(MOTION).state == STATE_ON

    onvif.expire()
    caplog.set_level(logging.INFO, logger=EVENTS_LOGGER)
    await pulls.release(wait=False)
    await until(partial(state_is, hass, MOTION, STATE_UNAVAILABLE))
    assert failures(caplog) == [logging.WARNING]

    states = track_states(hass, MOTION)
    await _advance(hass, freezer, RETRY_DELAYS[0])
    await pulls.wait()
    assert onvif.operations()[-3:] == SUBSCRIBE
    assert hass.states.get(MOTION).state == STATE_UNAVAILABLE

    await pulls.release(motion("true", operation="Initialized"))
    assert hass.states.get(MOTION).state == STATE_ON
    assert states == [STATE_ON]
    assert "Events of Living room camera are received again" in caplog.text


async def test_device_clock_moved(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a refusal after a move of the device clock is retried at once.

    The tokens of the client are dated by the clock it read: the new client
    reads it again, without any delay, any failure reported or any change of
    the sensors.
    """
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await pulls.wait()
    await pulls.release(motion("true"))
    states = track_states(hass, MOTION)

    onvif.now += timedelta(minutes=1)
    await pulls.release()
    assert onvif.operations()[-6:] == [
        "PullMessages",
        "GetSystemDateAndTime",
        "Unsubscribe",
        *SUBSCRIBE,
    ]
    assert [call.status for call in onvif.calls[-6:-3]] == [400, 200, 200]
    assert len(onvif.subscriptions) == 1

    await pulls.release(motion("true", operation="Initialized"))
    assert not failures(caplog)
    assert "Camera account refused by Living room camera" in caplog.text
    assert hass.states.get(MOTION).state == STATE_ON
    assert not states


async def test_refused_account_retried_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the camera account refused twice in a row is a failure.

    Only the first refusal since the events last flowed is retried at once.
    """
    onvif.password = "another-camera-password"
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await setup_integration(hass, mock_config_entry)
    await until(partial(failed, caplog, 1))
    assert onvif.operations().count("GetCapabilities") == 2

    await _advance(hass, freezer, RETRY_DELAYS[0])
    await until(partial(failed, caplog, 2))
    assert onvif.operations().count("GetCapabilities") == 3
    assert failures(caplog) == [logging.WARNING, logging.DEBUG]


@pytest.mark.parametrize(
    ("failure", "translation_key"),
    [
        ("auth", "onvif_auth"),
        ("unsupported", "onvif_unsupported"),
        ("unreachable", "onvif_unreachable"),
        ("refused", "onvif_failed"),
    ],
)
async def test_repair_issue(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    issue_registry: ir.IssueRegistry,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
    failure: str,
    translation_key: str,
) -> None:
    """Test that failures in a row raise a repair issue that explains them.

    The issue goes away as soon as the events are received again.
    """
    match failure:
        case "auth":
            onvif.password = "another-camera-password"
        case "unsupported":
            onvif.capabilities = onvif.services = False
        case "unreachable":
            onvif.fail(
                "CreatePullPointSubscription",
                *(ClientConnectionError() for _ in range(5)),
            )
        case _:
            onvif.fail("CreatePullPointSubscription", *(500 for _ in range(5)))
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await setup_integration(hass, mock_config_entry)
    await until(partial(failed, caplog, 1))

    for count, delay in enumerate(RETRY_DELAYS, 2):
        assert issue_registry.async_get_issue(DOMAIN, ISSUE_ID) is None
        await _advance(hass, freezer, delay)
        await until(partial(failed, caplog, count))

    issue = issue_registry.async_get_issue(DOMAIN, ISSUE_ID)
    assert issue.translation_key == translation_key
    assert issue.translation_placeholders == {"name": "Living room camera"}
    assert issue.config_entry_id == ENTRY_ID
    assert not issue.is_fixable
    assert failures(caplog) == [logging.WARNING, *(logging.DEBUG for _ in RETRY_DELAYS)]
    assert hass.states.get(MOTION).state == STATE_UNAVAILABLE

    onvif.password = PASSWORD
    onvif.capabilities = onvif.services = True
    pulls = Pulls(onvif)
    await _advance(hass, freezer, 160)
    await pulls.wait()
    assert issue_registry.async_get_issue(DOMAIN, ISSUE_ID) is not None
    assert hass.states.get(MOTION).state == STATE_UNAVAILABLE

    await pulls.release()
    assert issue_registry.async_get_issue(DOMAIN, ISSUE_ID) is None
    assert hass.states.get(MOTION).state == STATE_OFF


async def test_longest_retry_delay(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the delay between attempts stops growing at ten minutes."""
    onvif.fail("CreatePullPointSubscription", *(500 for _ in range(10)))
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await setup_integration(hass, mock_config_entry)
    await until(partial(failed, caplog, 1))

    for count, delay in enumerate((*RETRY_DELAYS, 160, 320, 600), 2):
        await _advance(hass, freezer, delay)
        await until(partial(failed, caplog, count))
    await _advance(hass, freezer, 599)
    assert len(failures(caplog)) == 8

    await _advance(hass, freezer, 1)
    await until(partial(failed, caplog, 9))


async def test_unload_with_silent_camera(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a camera silent at the cancellation does not hold the unload."""
    await pulls.wait()
    onvif.hold("Unsubscribe")

    unload = hass.async_create_task(
        hass.config_entries.async_unload(init_integration.entry_id)
    )
    await until(partial(contains, onvif.waiting, "Unsubscribe"))
    freezer.tick(3)
    async_fire_time_changed(hass)

    assert await unload
    assert init_integration.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize("fixture_name", WITHOUT_EVENTS)
async def test_device_without_events(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    entity_registry: er.EntityRegistry,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a device that serves no ONVIF event gets no manager.

    A repair issue left from an earlier setup is deleted.
    """
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="onvif_failed",
    )

    await setup_integration(hass, mock_config_entry)

    assert not onvif.calls
    assert not [
        entry
        for entry in er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
        if entry.translation_key in {description.key for description in DETECTIONS}
    ]
    assert issue_registry.async_get_issue(DOMAIN, ISSUE_ID) is None


async def test_entry_without_camera_account(
    hass: HomeAssistant,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that an entry without the camera account does not subscribe."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=mock_config_entry.entry_id,
        unique_id=mock_config_entry.unique_id,
        title=mock_config_entry.title,
        data={
            key: value
            for key, value in mock_config_entry.data.items()
            if key != CONF_STREAM_PASSWORD
        },
    )

    await setup_integration(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert not onvif.calls
    assert hass.states.get(MOTION) is None


async def test_delete_issue(
    hass: HomeAssistant, issue_registry: ir.IssueRegistry
) -> None:
    """Test that the repair issue of an entry can be deleted, even when absent."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="onvif_failed",
    )

    async_delete_issue(hass, ENTRY_ID)
    async_delete_issue(hass, ENTRY_ID)

    assert issue_registry.async_get_issue(DOMAIN, ISSUE_ID) is None


async def test_subscription_follows_sensors(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    entity_registry: er.EntityRegistry,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the subscription is held only while a detection sensor is enabled.

    Disabling the last sensor cancels the subscription and deletes the repair
    issue, and an entry set up without any enabled sensor does not subscribe.
    """
    await pulls.wait()
    await pulls.release()
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="onvif_failed",
    )
    others = [
        sensor.entity_id
        for sensor in er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
        if sensor.disabled_by is None and sensor.entity_id != MOTION
    ]
    assert others
    for entity_id in others:
        entity_registry.async_update_entity(
            entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
    await hass.async_block_till_done()
    assert "Unsubscribe" not in onvif.operations()
    assert issue_registry.async_get_issue(DOMAIN, ISSUE_ID) is not None

    entity_registry.async_update_entity(
        MOTION, disabled_by=er.RegistryEntryDisabler.USER
    )
    await until(lambda: "Unsubscribe" in onvif.operations())
    assert not onvif.subscriptions
    assert issue_registry.async_get_issue(DOMAIN, ISSUE_ID) is None

    assert await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()
    assert init_integration.state is ConfigEntryState.LOADED
    assert onvif.operations().count("CreatePullPointSubscription") == 1
