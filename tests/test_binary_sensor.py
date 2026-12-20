"""Tests of the binary sensor platform of the Tapo / Kasa integration.

The sensors follow the ONVIF events of the simulated camera, whose pulls are
held until the test releases them with the messages it chose, through the
helpers of the event manager tests.
"""

from functools import partial
from typing import Final
from unittest.mock import Mock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later

from .conftest import setup_integration
from .test_events import MAIN_LENS, MOTION, MOTION_TOPIC, Pulls, motion, state_is, until
from .wire_onvif import OnvifWire, notification

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Line crossing sensor of the simulated camera, whose end is never reported.
LINE_CROSSING: Final = "binary_sensor.living_room_camera_line_crossing"

# Topic of the smart detections of Tapo cameras, and the second lens.
SMART_TOPIC: Final = "tns1:RuleEngine/TPSmartEventDetector/TPSmartEvent"
SECOND_LENS: Final = {"VideoSourceConfigurationToken": "vsconf_2"}


def line_crossing(value: str, *, operation: str = "Changed") -> str:
    """Return a line crossing message of the main lens."""
    return notification(
        SMART_TOPIC, {"IsLineCross": value}, operation=operation, source=MAIN_LENS
    )


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the binary sensor platform."""
    return [Platform.BINARY_SENSOR]


@pytest.fixture(name="stream_account")
def stream_account_fixture() -> bool:
    """Give the entry the camera account, which ONVIF takes."""
    return True


@pytest.fixture(name="pulls")
async def pulls_fixture(
    hass: HomeAssistant,
    entity_registry_enabled_by_default: None,
    no_idle_pause: None,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> Pulls:
    """Set the entry up, let a first pull succeed, then hold the next one."""
    pulls = Pulls(onvif)
    await setup_integration(hass, mock_config_entry)
    await pulls.wait()
    await pulls.release()
    return pulls


async def _advance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float
) -> None:
    """Move the time forward and run what was planned until then."""
    freezer.tick(seconds)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    "fixture_name", ["camera_c225", "camera_c100", "doorbell_d225", "camera_c246d"]
)
@pytest.mark.usefixtures("pulls")
async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test the sensors of the detections each device supports."""
    await snapshot_platform(hass, entity_registry, snapshot, mock_config_entry.entry_id)


async def test_detection_and_end(hass: HomeAssistant, pulls: Pulls) -> None:
    """Test that a detection is on from its start to its end, on any lens."""
    await pulls.release(motion("true"))
    assert hass.states.get(MOTION).state == STATE_ON

    await pulls.release(
        notification(MOTION_TOPIC, {"IsMotion": "true"}, source=SECOND_LENS),
        motion("false"),
    )
    assert hass.states.get(MOTION).state == STATE_ON

    await pulls.release(
        notification(MOTION_TOPIC, {"IsMotion": "false"}, source=SECOND_LENS)
    )
    assert hass.states.get(MOTION).state == STATE_OFF


@pytest.mark.parametrize(
    ("operation", "state"), [("Initialized", STATE_ON), ("Deleted", STATE_OFF)]
)
async def test_property_operations(
    hass: HomeAssistant, pulls: Pulls, operation: str, state: str
) -> None:
    """Test that the state resent by the camera is applied and a deleted one is off."""
    await pulls.release(motion("true", operation=operation))

    assert hass.states.get(MOTION).state == state


async def test_instantaneous_detection(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, pulls: Pulls
) -> None:
    """Test that a detection without a reported end turns off after a delay.

    The state resent at a subscription is no new detection, and a new
    detection restarts the delay.
    """
    await pulls.release(line_crossing("true", operation="Initialized"))
    assert hass.states.get(LINE_CROSSING).state == STATE_OFF

    await pulls.release(line_crossing("true"))
    assert hass.states.get(LINE_CROSSING).state == STATE_ON

    await _advance(hass, freezer, 20)
    await pulls.release(line_crossing("true"))
    await _advance(hass, freezer, 20)
    assert hass.states.get(LINE_CROSSING).state == STATE_ON

    await _advance(hass, freezer, 10)
    assert hass.states.get(LINE_CROSSING).state == STATE_OFF


async def test_reported_end_of_instantaneous_detection(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, pulls: Pulls
) -> None:
    """Test that the end the camera reports turns the detection off at once."""
    await pulls.release(line_crossing("true"))
    assert hass.states.get(LINE_CROSSING).state == STATE_ON

    await pulls.release(line_crossing("false"))
    assert hass.states.get(LINE_CROSSING).state == STATE_OFF

    await pulls.release(line_crossing("true"))
    await _advance(hass, freezer, 30)
    assert hass.states.get(LINE_CROSSING).state == STATE_OFF


async def test_detections_forgotten_without_subscription(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    onvif: OnvifWire,
    pulls: Pulls,
) -> None:
    """Test that the sensors are unavailable while the subscription is lost.

    Their detections are forgotten, and the delay of a detection without a
    reported end is cancelled.
    """
    await pulls.release(motion("true"), line_crossing("true"))
    onvif.expire()

    await pulls.release(wait=False)
    await until(partial(state_is, hass, MOTION, STATE_UNAVAILABLE))
    assert hass.states.get(LINE_CROSSING).state == STATE_UNAVAILABLE

    await _advance(hass, freezer, 10)
    await pulls.wait()
    assert hass.states.get(MOTION).state == STATE_UNAVAILABLE

    await pulls.release()
    assert hass.states.get(MOTION).state == STATE_OFF
    assert hass.states.get(LINE_CROSSING).state == STATE_OFF


async def test_removed_sensor_cancels_its_delay(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    pulls: Pulls,
) -> None:
    """Test that a sensor removed while on cancels the delay that turns it off."""
    cancels: list[Mock] = []

    def _call_later(*args: object) -> Mock:
        """Plan the call as Home Assistant does, keeping a spy of its cancellation."""
        cancels.append(cancel := Mock(wraps=async_call_later(*args)))
        return cancel

    with patch(
        "custom_components.tapo_kasa.binary_sensor.async_call_later",
        side_effect=_call_later,
    ):
        await pulls.release(line_crossing("true"))
    assert [cancel.call_count for cancel in cancels] == [0]

    entity_registry.async_remove(LINE_CROSSING)
    await hass.async_block_till_done()
    await _advance(hass, freezer, 30)

    assert [cancel.call_count for cancel in cancels] == [1]
    assert hass.states.get(LINE_CROSSING) is None
