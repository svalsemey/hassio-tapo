"""Tests of the ONVIF event manager of the Tapo / Kasa integration.

The camera answers ONVIF through OnvifWire on the HTTP mock, next to the
wire fake of its control channel, and the manager runs as it does in Home
Assistant, holding its subscription for the detection sensors. Each pull of
the manager is held by the simulated camera until the test releases it, so
that the test decides what every pull brings and when, and how it ends:
with messages, closed without an answer, or with a failure.
"""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from functools import partial
import logging
from operator import contains
from typing import Final
from unittest.mock import patch

from aiohttp import ClientConnectionError, ServerDisconnectedError
from custom_components.tapo_kasa.binary_sensor import DETECTIONS
from custom_components.tapo_kasa.client import (
    SUBSCRIPTION_LIFETIME,
    TapoKasaOnvifDetection,
)
from custom_components.tapo_kasa.const import CONF_STREAM_PASSWORD, DOMAIN
from custom_components.tapo_kasa.events import (
    TapoKasaDetectionUpdate,
    async_delete_issue,
)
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
from .wire_onvif import (
    NOT_SUPPORTED,
    PASSWORD,
    UNKNOWN_SUBSCRIPTION,
    OnvifFault,
    OnvifWire,
    notification,
)

# Motion sensor of the simulated camera.
MOTION: Final = "binary_sensor.living_room_camera_motion"

# Topic and data item of a motion, and its source on the main lens.
MOTION_TOPIC: Final = "tns1:RuleEngine/CellMotionDetector/Motion"
MAIN_LENS: Final = {"VideoSourceConfigurationToken": "vsconf"}

# Topic of a digital input, which no sensor follows.
INPUT_TOPIC: Final = "tns1:Device/Trigger/DigitalInput"

# Loggers of the event manager and of the ONVIF client.
EVENTS_LOGGER: Final = "custom_components.tapo_kasa.events"
ONVIF_LOGGER: Final = "custom_components.tapo_kasa.client.onvif"

# Seconds the manager waits before trying a failed connection again on the
# same subscription.
CONNECTION_PAUSE: Final = 5

# Debug record of a failure of the connection tried again.
RETRIED: Final = (
    "Events of Living room camera not pulled, trying again on the same subscription"
)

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
    "SetSynchronizationPoint",
]


async def until(condition: Callable[[], object]) -> None:
    """Let the background tasks run until a condition holds."""
    for _ in range(2000):
        if condition():
            return
        await asyncio.sleep(0)
    pytest.fail("The background tasks did not reach the expected state")


def motion(
    value: str, *, operation: str = "Changed", time: str | None = "2026-12-20T12:35:00Z"
) -> str:
    """Return a motion message of the main lens, dated by the device clock."""
    return notification(
        MOTION_TOPIC,
        {"IsMotion": value},
        operation=operation,
        time=time,
        source=MAIN_LENS,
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


async def _pause(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    onvif: OnvifWire,
    seconds: float,
) -> None:
    """Let a pause of the manager pass, on the clock of the camera as well.

    The manager keeps its client, whose tokens follow the local clock.
    """
    onvif.now += timedelta(seconds=seconds)
    await _advance(hass, freezer, seconds)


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
    assert onvif.operations()[-5:] == ["PullMessages", *SUBSCRIBE]
    assert hass.states.get(MOTION).state == STATE_UNAVAILABLE

    await pulls.release(motion("true", operation="Initialized"))
    assert hass.states.get(MOTION).state == STATE_ON
    assert states == [STATE_ON]
    assert "Events of Living room camera are received again" in caplog.text
    assert "Unsubscribe" not in onvif.operations()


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
    the sensors. The subscription refused is left to expire on the device.
    """
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await pulls.wait()
    await pulls.release(motion("true"))
    states = track_states(hass, MOTION)

    onvif.now += timedelta(minutes=1)
    await pulls.release()
    assert onvif.operations()[-5:] == ["PullMessages", *SUBSCRIBE]
    assert [call.status for call in onvif.calls[-5:]] == [400, 200, 200, 200, 200]
    assert len(onvif.subscriptions) == 2
    assert "Unsubscribe" not in onvif.operations()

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


async def test_synchronization_point(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that every subscription asks the camera to send its states again.

    The states sent again reach the sensors with the first pull, before they
    become available, on the first subscription and on the one that
    replaces it.
    """
    onvif.resend = [motion("true", operation="Initialized")]
    pulls = Pulls(onvif)
    await setup_integration(hass, mock_config_entry)
    await pulls.wait()
    assert onvif.operations() == SUBSCRIBE
    states = track_states(hass, MOTION)

    await pulls.release()
    assert states == [STATE_ON]

    onvif.expire()
    await pulls.release(wait=False)
    await until(partial(state_is, hass, MOTION, STATE_UNAVAILABLE))
    await _advance(hass, freezer, RETRY_DELAYS[0])
    await pulls.wait()
    assert onvif.operations()[-4:] == SUBSCRIBE
    assert onvif.operations().count("SetSynchronizationPoint") == 2

    await pulls.release()
    assert states == [STATE_ON, STATE_UNAVAILABLE, STATE_ON]


@pytest.mark.parametrize(
    "fault",
    [(500, NOT_SUPPORTED), ClientConnectionError(), TimeoutError()],
    ids=["refused", "connection_failed", "timed_out"],
)
async def test_synchronization_point_refused(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
    fault: OnvifFault,
) -> None:
    """Test that a synchronization point refused or unanswered keeps the subscription.

    The subscription just created is pulled, no failure is reported and no
    other subscription is created, so that none of the few the camera
    grants stays taken until it expires.
    """
    caplog.set_level(logging.DEBUG, logger=ONVIF_LOGGER)
    onvif.fail("SetSynchronizationPoint", fault)
    pulls = Pulls(onvif)
    await setup_integration(hass, mock_config_entry)
    await pulls.wait()
    await pulls.release(motion("true"))

    assert hass.states.get(MOTION).state == STATE_ON
    assert "ONVIF synchronization point not set" in caplog.text
    assert onvif.operations() == [*SUBSCRIBE, "PullMessages"]
    assert not failures(caplog)


async def test_detector_topic_outside_the_table(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test the vendor items of a detector topic that the topic table does not list.

    An intrusion reaches the listeners of the intrusion, a person the person
    sensor, and any other item of the topic is ignored, which is logged once.
    """
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    topic = "tns1:RuleEngine/IntrusionDetector/Intrusion"
    events = init_integration.runtime_data.events
    assert events is not None
    updates: list[TapoKasaDetectionUpdate] = []
    events.async_listen(TapoKasaOnvifDetection.INTRUSION, updates.append)
    await pulls.wait()

    await pulls.release(
        notification(topic, {"IsIntrusion": "true"}, source=MAIN_LENS),
        notification(topic, {"IsPeople": "1"}, source=MAIN_LENS),
        notification(topic, {"State": "true"}, source=MAIN_LENS),
    )

    assert updates == [
        TapoKasaDetectionUpdate(
            source=(topic, frozenset(MAIN_LENS.items())), detected=True, resent=False
        )
    ]
    assert hass.states.get("binary_sensor.living_room_camera_person").state == STATE_ON
    assert f"Ignoring events of topic {topic}" in caplog.text


@pytest.mark.parametrize(
    ("operation", "time", "resent"),
    [
        ("Initialized", "2026-12-20T12:35:30Z", False),
        ("Initialized", "2026-12-20T12:35:01Z", True),
        ("Initialized", "2026-12-20T12:30:00Z", True),
        ("Initialized", None, True),
        ("Changed", "2026-12-20T12:30:00Z", False),
        ("Changed", None, False),
    ],
)
async def test_states_sent_again(
    hass: HomeAssistant,
    pulls: Pulls,
    init_integration: MockConfigEntry,
    operation: str,
    time: str | None,
    resent: bool,
) -> None:
    """Test which messages only repeat a state the camera sends again.

    The camera synchronized the subscription at 12:34:56 by its clock: a
    message marked Initialized repeats a state when it is not dated or dated
    within five seconds of that, and is a new state when it is dated later,
    as some firmware marks its new detections.
    """
    events = init_integration.runtime_data.events
    assert events is not None
    updates: list[TapoKasaDetectionUpdate] = []
    events.async_listen(TapoKasaOnvifDetection.MOTION, updates.append)
    await pulls.wait()

    await pulls.release(motion("true", operation=operation, time=time))

    assert [update.resent for update in updates] == [resent]


async def test_pull_closed_without_answer(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a pull the camera closes without answering is pulled again.

    The sensors neither become available nor unavailable for it, no failure
    is reported, and the subscription is kept.
    """
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await pulls.wait()
    onvif.fail("PullMessages", ServerDisconnectedError())
    await pulls.release()
    assert hass.states.get(MOTION).state == STATE_UNAVAILABLE

    await pulls.release(motion("true"))
    states = track_states(hass, MOTION)
    onvif.fail("PullMessages", *(ServerDisconnectedError() for _ in range(3)))
    for _ in range(3):
        await pulls.release()
    await pulls.release(motion("false"))

    assert states == [STATE_OFF]
    assert not failures(caplog)
    assert RETRIED not in caplog.text
    assert onvif.operations() == [*SUBSCRIBE, *("PullMessages" for _ in range(6))]


@pytest.mark.parametrize("fault", [ClientConnectionError(), TimeoutError()])
async def test_connection_failures_retried(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
    fault: OnvifFault,
) -> None:
    """Test that pulls losing their connection are tried again on the same subscription.

    The sensors keep their state, no failure is reported and nothing is
    cancelled.
    """
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await pulls.wait()
    await pulls.release(motion("true"))
    states = track_states(hass, MOTION)

    onvif.fail("PullMessages", fault, fault)
    for count in (1, 2):
        await pulls.release(wait=False)
        await until(lambda count=count: caplog.text.count(RETRIED) == count)
        await _pause(hass, freezer, onvif, CONNECTION_PAUSE)
        await pulls.wait()
    await pulls.release(motion("false"))

    assert states == [STATE_OFF]
    assert not failures(caplog)
    assert onvif.operations() == [*SUBSCRIBE, *("PullMessages" for _ in range(4))]


async def test_renewal_failure_retried(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a renewal losing its connection is tried again on the same subscription."""
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await pulls.wait()
    await pulls.release(motion("true"))
    states = track_states(hass, MOTION)

    # The pending pull carries a token of the earlier time, so the clock of
    # the camera only moves once the renewal is on its way.
    onvif.fail("Renew", ClientConnectionError())
    renewal = onvif.hold("Renew")
    freezer.tick(SUBSCRIPTION_LIFETIME / 2)
    await pulls.release(wait=False)
    await until(partial(contains, onvif.waiting, "Renew"))
    onvif.now += timedelta(seconds=SUBSCRIPTION_LIFETIME / 2 + CONNECTION_PAUSE)
    renewal.set()
    await until(lambda: RETRIED in caplog.text)
    await _advance(hass, freezer, CONNECTION_PAUSE)
    await pulls.wait()

    assert onvif.operations()[-2:] == ["Renew", "Renew"]
    assert [call.status for call in onvif.calls[-2:]] == [0, 200]
    assert not states
    assert not failures(caplog)


async def test_connection_failures_given_up(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a subscription whose connection keeps failing is given up.

    The third failure in a row is reported, the sensors become unavailable,
    and a new subscription follows the delay of a failure, without the one
    given up being cancelled.
    """
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await pulls.wait()
    await pulls.release(motion("true"))

    onvif.fail("PullMessages", *(ClientConnectionError() for _ in range(3)))
    for count in (1, 2):
        await pulls.release(wait=False)
        await until(lambda count=count: caplog.text.count(RETRIED) == count)
        await _pause(hass, freezer, onvif, CONNECTION_PAUSE)
        await pulls.wait()
    assert hass.states.get(MOTION).state == STATE_ON
    await pulls.release(wait=False)
    await until(partial(state_is, hass, MOTION, STATE_UNAVAILABLE))
    assert failures(caplog) == [logging.WARNING]

    await _advance(hass, freezer, RETRY_DELAYS[0])
    await pulls.wait()
    assert onvif.operations() == [
        *SUBSCRIBE,
        *("PullMessages" for _ in range(4)),
        *SUBSCRIBE,
    ]
    await pulls.release()
    assert hass.states.get(MOTION).state == STATE_OFF


@pytest.mark.parametrize(
    "fault", [500, (400, UNKNOWN_SUBSCRIPTION), (500, b"<html/>"), (404, NOT_SUPPORTED)]
)
async def test_subscription_lost_at_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
    fault: OnvifFault,
) -> None:
    """Test that a fault or an error status gives the subscription up at once.

    The pull is not tried again on the same subscription, and the one given
    up is not cancelled.
    """
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await pulls.wait()
    await pulls.release()
    onvif.fail("PullMessages", fault)
    await pulls.release(wait=False)
    await until(partial(state_is, hass, MOTION, STATE_UNAVAILABLE))

    assert failures(caplog) == [logging.WARNING]
    assert RETRIED not in caplog.text
    await _advance(hass, freezer, RETRY_DELAYS[0])
    await pulls.wait()
    assert onvif.operations() == [
        *SUBSCRIBE,
        "PullMessages",
        "PullMessages",
        *SUBSCRIBE,
    ]


async def test_expired_subscription(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    pulls: Pulls,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a subscription whose lifetime is spent is given up at once.

    Neither a renewal nor a pull is sent to it any more.
    """
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    await pulls.wait()
    freezer.tick(SUBSCRIPTION_LIFETIME)
    await pulls.release(wait=False)
    await until(partial(failed, caplog, 1))

    assert hass.states.get(MOTION).state == STATE_UNAVAILABLE
    assert onvif.operations() == [*SUBSCRIBE, "PullMessages"]


async def test_pull_point_port_kept_for_the_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the port a pull point answered on serves the next subscriptions.

    The camera refuses the port it announces for each pull point: once its
    own port answered, the next client goes there at once.
    """
    caplog.set_level(logging.DEBUG, logger=ONVIF_LOGGER)
    onvif.refused = {1024, 1025}
    pulls = Pulls(onvif)
    await setup_integration(hass, mock_config_entry)
    await pulls.wait()
    await pulls.release()

    onvif.expire()
    await pulls.release(wait=False)
    await until(partial(state_is, hass, MOTION, STATE_UNAVAILABLE))
    await _advance(hass, freezer, RETRY_DELAYS[0])
    await pulls.wait()
    await pulls.release()

    assert hass.states.get(MOTION).state == STATE_OFF
    assert [
        (call.operation, call.port, call.status)
        for call in onvif.calls
        if call.port != 2020
    ] == [("SetSynchronizationPoint", 1024, 0)]
    assert onvif.calls[-1].path == "/event-1025_1025"
    assert caplog.text.count("ONVIF pull points refused") == 1
