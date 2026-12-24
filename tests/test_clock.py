"""Tests of the clock synchronisation of the Tapo / Kasa integration.

The camera answers ONVIF through OnvifWire on the HTTP mock, with a clock of
its own that the synchronisation sets. The entry has the camera account and
the option on, so that its setup starts the synchronisation. The tests that
add the detection sensors also run the event manager, which shares the
ONVIF service of the camera.

A SMART hub takes the time through its control channel, on the simulated
device, without the camera account.
"""

from dataclasses import replace
from datetime import timedelta
from functools import partial
import logging
from typing import Any, Final

from custom_components.tapo_kasa.clock import async_start_clock, sets_own_clock
from custom_components.tapo_kasa.const import CONF_TIME_SYNC
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.const import STATE_ON, Platform
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .conftest import setup_integration
from .fake_device import FakeCall, FakeDevice
from .test_events import EVENTS_LOGGER, MOTION, Pulls, failures, motion, until
from .wire_onvif import DEVICE_TIME, INVALID, OnvifWire

# Logger of the clock synchronisation.
CLOCK_LOGGER: Final = "custom_components.tapo_kasa.clock"

# Message of a failure to set the clock of the simulated camera.
FAILURE: Final = (
    "Clock of Living room camera not set: Unexpected answer from the device"
)

# Seconds between two settings of the clock.
INTERVAL: Final = 3600

# Offset from UTC, in minutes, and time zone the SMART hub answers.
HUB_ZONE: Final = {"time_diff": 60, "region": "Europe/Paris"}


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Set the entry up without any platform."""
    return []


@pytest.fixture(name="stream_account")
def stream_account_fixture() -> bool:
    """Give the entry the camera account, which ONVIF takes."""
    return True


@pytest.fixture(name="options")
def options_fixture() -> dict[str, Any]:
    """Turn the synchronisation of the clock on."""
    return {CONF_TIME_SYNC: True}


def settings(wire: OnvifWire) -> int:
    """Return how many times the clock of the camera was set."""
    return wire.operations().count("SetSystemDateAndTime")


def set_times(wire: OnvifWire, count: int) -> bool:
    """Tell whether the clock of the camera was set a number of times."""
    return settings(wire) == count


def hub_settings(device: FakeDevice) -> int:
    """Return how many times the clock of a SMART hub was set."""
    return len(device.requests("set_device_time"))


def hub_setting(timestamp: int) -> FakeCall:
    """Return the request that sets the clock of the SMART hub to Unix seconds."""
    return FakeCall("set_device_time", {"timestamp": timestamp} | HUB_ZONE)


async def _advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Move the time to the next synchronisation and run it."""
    freezer.tick(INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_clock_set_hourly(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the clock of the camera is set at once, then every hour."""
    await setup_integration(hass, mock_config_entry)
    await until(partial(set_times, onvif, 1))
    assert onvif.now == dt_util.utcnow().replace(microsecond=0)

    onvif.now -= timedelta(minutes=7)
    await _advance(hass, freezer)
    await until(partial(set_times, onvif, 2))

    assert onvif.now == dt_util.utcnow().replace(microsecond=0)


async def test_failures_logged_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a failure is a warning once, then debug until the clock is set."""
    caplog.set_level(logging.DEBUG, logger=CLOCK_LOGGER)
    onvif.fail("SetSystemDateAndTime", INVALID, INVALID)

    await setup_integration(hass, mock_config_entry)
    await until(partial(set_times, onvif, 1))
    await _advance(hass, freezer)
    await until(partial(set_times, onvif, 2))
    await _advance(hass, freezer)
    await until(partial(set_times, onvif, 3))
    await _advance(hass, freezer)
    await until(partial(set_times, onvif, 4))

    assert [
        (record.levelno, record.message)
        for record in caplog.records
        if record.name == CLOCK_LOGGER
    ] == [
        (logging.WARNING, FAILURE),
        (logging.DEBUG, FAILURE),
        (logging.INFO, "Clock of Living room camera is set again"),
    ]


@pytest.mark.parametrize(("platforms", "options"), [([Platform.BINARY_SENSOR], {})])
async def test_option_off(
    hass: HomeAssistant, onvif: OnvifWire, mock_config_entry: MockConfigEntry
) -> None:
    """Test that the clock is left alone unless the option asks for it.

    The events of the detection sensors tell when the setup is over.
    """
    await setup_integration(hass, mock_config_entry)
    await until(lambda: "PullMessages" in onvif.operations())

    assert settings(onvif) == 0


@pytest.mark.parametrize("stream_account", [False])
async def test_without_camera_account(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that an entry without the camera account cannot have its clock set."""
    await setup_integration(hass, mock_config_entry)
    await hass.async_block_till_done()

    assert not onvif.calls
    assert (
        "Clock of Living room camera cannot be set: it needs the camera account"
        in caplog.text
    )


async def test_stops_with_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the synchronisation ends when the entry is unloaded."""
    await setup_integration(hass, mock_config_entry)
    await until(partial(set_times, onvif, 1))

    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await _advance(hass, freezer)

    assert settings(onvif) == 1


@pytest.mark.parametrize(("platforms", "options"), [([Platform.BINARY_SENSOR], {})])
async def test_clock_set_under_events(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    onvif: OnvifWire,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that setting the clock leaves the events of the entry working.

    The subscription held under the former clock is refused once, then
    replaced at once, without any failure reported. The clock is set while
    the camera holds a pull, the way it happens most of the time.
    """
    freezer.move_to(DEVICE_TIME + timedelta(minutes=2))
    caplog.set_level(logging.DEBUG, logger=EVENTS_LOGGER)
    pulls = Pulls(onvif)
    await setup_integration(hass, mock_config_entry)
    await pulls.wait()

    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_TIME_SYNC: True}
    )
    async_start_clock(hass, mock_config_entry)
    await until(partial(set_times, onvif, 1))

    await pulls.release()
    await pulls.release(motion("true"))

    assert onvif.operations().count("CreatePullPointSubscription") == 2
    assert hass.states.get(MOTION).state == STATE_ON
    assert not failures(caplog)


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize("stream_account", [False])
async def test_hub_clock_set_hourly(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the clock of a SMART hub is set at once, then every hour.

    The offset from UTC and the time zone go back as the hub answered them.
    """
    await setup_integration(hass, mock_config_entry)
    await until(lambda: hub_settings(fake_device) == 1)
    first = int(dt_util.utcnow().timestamp())

    await _advance(hass, freezer)
    await until(lambda: hub_settings(fake_device) == 2)

    assert fake_device.requests("set_device_time") == [
        hub_setting(first),
        hub_setting(first + INTERVAL),
    ]


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize("stream_account", [False])
async def test_hub_clock_without_zone(
    hass: HomeAssistant, fake_device: FakeDevice, mock_config_entry: MockConfigEntry
) -> None:
    """Test a SMART hub that does not answer its clock: only the time is sent."""
    fake_device.set("get_device_time", -1002)

    await setup_integration(hass, mock_config_entry)
    await until(lambda: hub_settings(fake_device) == 1)

    assert fake_device.requests("set_device_time") == [
        FakeCall("set_device_time", {"timestamp": int(dt_util.utcnow().timestamp())})
    ]


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
@pytest.mark.parametrize("stream_account", [False])
async def test_hub_clock_failures_logged_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a failure of a SMART hub is a warning once, then debug."""
    caplog.set_level(logging.DEBUG, logger=CLOCK_LOGGER)
    fake_device.set("set_device_time", [-1008, -1008, 0])

    await setup_integration(hass, mock_config_entry)
    await until(lambda: hub_settings(fake_device) == 1)
    for count in (2, 3):
        await _advance(hass, freezer)
        await until(lambda count=count: hub_settings(fake_device) == count)

    assert [
        (record.levelno, record.message.split(":")[0])
        for record in caplog.records
        if record.name == CLOCK_LOGGER
    ] == [
        (logging.WARNING, "Clock of Hallway hub not set"),
        (logging.DEBUG, "Clock of Hallway hub not set"),
        (logging.INFO, "Clock of Hallway hub is set again"),
    ]


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
@pytest.mark.parametrize("stream_account", [False])
async def test_chime_clock_left_alone(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a chime, which only reads the time, cannot have its clock set."""
    await setup_integration(hass, mock_config_entry)
    await hass.async_block_till_done()

    assert not fake_device.requests("set_device_time")
    assert "Clock of Hallway chime cannot be set" in caplog.text


@pytest.mark.parametrize(
    ("fixture_name", "expected"),
    [("hub_h100", True), ("hub_h100_legacy", True), ("chime_d100c", False)],
)
@pytest.mark.parametrize("stream_account", [False])
async def test_sets_own_clock(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, expected: bool
) -> None:
    """Test which devices take the time through their control channel."""
    await setup_integration(hass, mock_config_entry)

    assert sets_own_clock(mock_config_entry.runtime_data.device.info) is expected
    assert not sets_own_clock(
        replace(mock_config_entry.runtime_data.device.info, components={})
    )
