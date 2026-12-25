"""Tests of the button platform of the Tapo / Kasa integration."""

import asyncio
from base64 import b64encode
from collections.abc import Generator
from dataclasses import replace
from datetime import timedelta
import logging
from pathlib import Path
from typing import Any, Final
from unittest.mock import patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa.button import (
    BUTTONS,
    TapoKasaHubClockButton,
    TapoKasaPairButton,
    TapoKasaUnpairButton,
)
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDialect,
    TapoKasaPriority,
    catalog,
    device as device_module,
)
from custom_components.tapo_kasa.const import DOMAIN
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
    Platform,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from .conftest import (
    ATTEMPTS,
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    HUB_SENSOR_ID,
    REFUSED,
    advance,
    fixtures_to_set_up,
    list_bare_addresses,
    setup_integration,
)
from .fake_device import SCAN_WAIT, UNKNOWN_METHOD, FakeCall, FakeDevice
from .platform_layers import assert_state_follows_device, assert_writes
from .wire_aes import HANDSHAKE, REQUEST, AesWire
from .wire_onvif import INVALID, NOT_AUTHORIZED, OnvifFault, OnvifWire
from .wire_passthrough import PassthroughWire

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Instant the generated writes are made at, so that a clock set from the time
# of Home Assistant is written the same way at every run.
WRITE_TIME: Final = "2026-01-05T12:00:00+00:00"

# Buttons of the pan and tilt camera.
RESTART: Final = "button.living_room_camera_restart"
FORMAT: Final = "button.living_room_camera_format_sd_card"
CALIBRATE: Final = "button.living_room_camera_ptz_calibrate"
PAN_LEFT: Final = "button.living_room_camera_pan_left"
MOTOR_BUTTONS: Final = (
    CALIBRATE,
    PAN_LEFT,
    "button.living_room_camera_pan_right",
    "button.living_room_camera_tilt_up",
    "button.living_room_camera_tilt_down",
)

# Button that sets the clock of the camera, which takes the camera account.
SYNC_CLOCK: Final = "button.living_room_camera_synchronize_clock"

# Buttons of the chime.
PLAY_CHIME: Final = "button.hallway_chime_play_chime"
CHIME_RESTART: Final = "button.hallway_chime_restart"

# Select of the chime holding the tone of the ring a press plays.
RING_TONE: Final = "select.hallway_chime_ring_tone"

# Buttons of the SMART hub and of its light switch.
HUB_RESTART: Final = "button.hallway_hub_restart"
HUB_CLOCK: Final = "button.hallway_hub_synchronize_clock"
PAIR: Final = "button.hallway_hub_pair_new_device"
LIGHT_RESTART: Final = "button.porch_light_restart"
LIGHT_UNPAIR: Final = "button.porch_light_unpair_device"

# Light switch paired with the SMART hub.
LIGHT_ID: Final = "4D7A0CD210C36156AFC8A69287AEEC8EA76F1AE4"

# Contact sensor the SMART hub lists out of reach, and its buttons.
OFFLINE_ID: Final = "37E279D0509A9E70E675512520AF02A19BC59F89"
OFFLINE_RESTART: Final = "button.back_door_restart"
OFFLINE_UNPAIR: Final = "button.back_door_unpair_device"

# Logger of the buttons.
BUTTON_LOGGER: Final = "custom_components.tapo_kasa.button"

# Synthetic contact sensor in pairing mode, as its own identity describes it.
OFFERED: Final = {
    "device_id": "5C" * 20,
    "type": "SMART.TAPOSENSOR",
    "category": "subg.trigger.contact-sensor",
    "model": "T110",
    "nickname": b64encode(b"Shed door").decode(),
    "mac": "020000005C00",
    "hw_ver": "1.0",
    "fw_ver": "1.9.0 Build 240430 Rel.093217",
    "status": "online",
    "at_low_battery": False,
}

# Entry a hub lists the sensor in pairing mode with while it searches.
FOUND: Final = {
    "device_id": OFFERED["device_id"],
    "category": OFFERED["category"],
    "device_model": OFFERED["model"],
    "name": OFFERED["nickname"],
}

# Paired doorbells of the chime, in the order of its pair list.
FIRST_DOORBELL: Final = "02-00-00-00-D2-25"
SECOND_DOORBELL: Final = "02-00-00-00-D2-30"

# Read of the ringtone settings a chime stores for one of its doorbells.
RINGTONE_READ: Final = "get_chime_alarm_configure"

# Ringtone settings the chime of the fixture stores for its second doorbell.
SECOND_RINGTONE: Final = {
    "type": "2",
    "volume": "8",
    "duration": 15,
    "on_off": 1,
}


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the button platform."""
    return [Platform.BUTTON]


async def _set_number(hass: HomeAssistant, entity_id: str, value: float) -> None:
    """Set the value of a number entity."""
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: value},
        blocking=True,
    )


async def _press(hass: HomeAssistant, entity_id: str) -> None:
    """Press a button and wait for the outcome."""
    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


def _cache_recording(hass: HomeAssistant, folder: Path) -> Path:
    """Write a cached thumbnail of the entry under a configuration folder.

    Return the path of the thumbnail.
    """
    hass.config.config_dir = str(folder)
    path = Path(hass.config.cache_path(DOMAIN, ENTRY_ID)) / "x-1-2.jpg"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"jpeg")
    return path


@pytest.fixture(name="scan_pause")
def scan_pause_fixture(freezer: FrozenDateTimeFactory) -> Generator[list[float]]:
    """Make each pause of a pairing search let its time pass at once.

    The time of the simulated hub moves with it, so that the search it runs
    ends. The pauses are recorded in the list returned.
    """
    pauses: list[float] = []

    async def pause(seconds: float) -> None:
        """Let the time of a pause pass."""
        pauses.append(seconds)
        freezer.tick(seconds)

    with patch.object(device_module, "sleep", pause):
        yield pauses


@pytest.fixture(name="held_scan")
def held_scan_fixture(freezer: FrozenDateTimeFactory) -> Generator[asyncio.Event]:
    """Hold every pause of a pairing search until the event returned is set."""
    released = asyncio.Event()

    async def pause(seconds: float) -> None:
        """Wait for the release, then let the time of the pause pass."""
        await released.wait()
        freezer.tick(seconds)

    with patch.object(device_module, "sleep", pause):
        yield released


def _offered() -> FakeDevice:
    """Return a synthetic contact sensor in pairing mode."""
    return FakeDevice(
        TapoKasaDialect.SMART,
        {
            "get_device_info": dict(OFFERED),
            "component_nego": {
                "component_list": [
                    {"id": "device", "ver_code": 2},
                    {"id": "battery_detect", "ver_code": 1},
                ]
            },
        },
    )


def _button_logs(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str]]:
    """Return the level and the message of each record of the buttons."""
    return [
        (record.levelno, record.getMessage())
        for record in caplog.records
        if record.name == BUTTON_LOGGER
    ]


def _written(device: FakeDevice, before: int) -> list[FakeCall]:
    """Return the writes a device received since it had received a number of them."""
    return device.writes()[before:]


def _reads(device: FakeDevice) -> int:
    """Return how many times a camera was read so far."""
    return len(device.requests("getDeviceInfo"))


def _ringtones(device: FakeDevice, settings: dict[str, JsonObject | None]) -> None:
    """Make a chime answer the ringtone settings of its doorbells, by address.

    A doorbell left out, or given None, is answered as a method the chime
    does not have.
    """

    def answer(params: JsonObject) -> JsonObject | None:
        """Answer the settings of the doorbell named in the request."""
        return settings.get(params["mac"])

    device.set(RINGTONE_READ, answer)


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the buttons of every kind of device."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "call"),
    [
        pytest.param(
            "camera_c225",
            PAN_LEFT,
            FakeCall(
                "motorMove", {"motor": {"move": {"x_coord": "-15", "y_coord": "0"}}}
            ),
            id="pan_left",
        ),
        pytest.param(
            "camera_c225",
            "button.living_room_camera_pan_right",
            FakeCall(
                "motorMove", {"motor": {"move": {"x_coord": "15", "y_coord": "0"}}}
            ),
            id="pan_right",
        ),
        pytest.param(
            "camera_c225",
            "button.living_room_camera_tilt_up",
            FakeCall(
                "motorMove", {"motor": {"move": {"x_coord": "0", "y_coord": "15"}}}
            ),
            id="tilt_up",
        ),
        pytest.param(
            "camera_c225",
            "button.living_room_camera_tilt_down",
            FakeCall(
                "motorMove", {"motor": {"move": {"x_coord": "0", "y_coord": "-15"}}}
            ),
            id="tilt_down",
        ),
        pytest.param(
            "camera_c225",
            CALIBRATE,
            FakeCall("manualCalibrate", {"motor": {"manual_cali": ""}}),
            id="ptz_calibrate",
        ),
        pytest.param(
            "camera_c246d",
            "button.driveway_camera_pan_left",
            FakeCall(
                "motorMove", {"motor": {"move": {"x_coord": "-15", "y_coord": "0"}}}
            ),
            id="dual_lens_pan_left",
        ),
    ],
)
async def test_motor(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    call: FakeCall,
) -> None:
    """Test the request a motor button sends, which no read follows."""
    reads = _reads(fake_device)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN

    await _press(hass, entity_id)

    assert fake_device.writes() == [call]
    assert _reads(fake_device) == reads
    assert hass.states.get(entity_id).state != STATE_UNKNOWN


def test_disabled_by_default() -> None:
    """Test which buttons wait for the user to enable them."""
    assert {
        (description.key, description.entity_registry_enabled_default)
        for description in BUTTONS
    } == {
        ("restart", True),
        ("restart", False),
        ("format_sd_card", False),
        ("ptz_calibrate", False),
        ("pan_left", True),
        ("pan_right", True),
        ("tilt_up", True),
        ("tilt_down", True),
        ("play_chime", True),
    }


def test_child_restart_as_smart_restart() -> None:
    """Test that a device paired with a hub restarts as a SMART hub or chime.

    The request is the same, relayed by the hub, which stays up: only the
    read, the default of the entity and whether the request takes down the
    device that receives it tell them apart.
    """
    smart, child = (
        next(
            description
            for description in BUTTONS
            if description.key == "restart" and description.query == query
        )
        for query in (catalog.SMART_INFO, catalog.CHILD_ENTRY)
    )
    assert not child.restarts
    assert not child.entity_registry_enabled_default
    assert (
        replace(
            child,
            query=smart.query,
            entity_registry_enabled_default=True,
            restarts=True,
        )
        == smart
    )


def test_wire_names_of_the_catalog() -> None:
    """Test that the buttons take the restart method and the presets from the catalog.

    The restart of a SMART hub or chime and the one of a paired device send
    the method the catalog names, and the buttons of the pan and tilt motor
    find the presets at the path it names.
    """
    assert [
        description.method
        for description in BUTTONS
        if description.query in (catalog.SMART_INFO, catalog.CHILD_ENTRY)
    ] == [catalog.SMART_REBOOT] * 2
    assert {
        description.key
        for description in BUTTONS
        if description.query is catalog.PRESETS
        and description.path is catalog.PRESET_LIST
    } == {"ptz_calibrate", "pan_left", "pan_right", "tilt_up", "tilt_down"}


@pytest.mark.parametrize("platforms", [[Platform.BUTTON, Platform.NUMBER]])
async def test_move_step(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the moves take the step the user set on the number."""
    await _press(hass, PAN_LEFT)
    await _set_number(hass, "number.living_room_camera_move_step", 30)
    await _press(hass, "button.living_room_camera_tilt_down")

    assert fake_device.writes() == [
        FakeCall("motorMove", {"motor": {"move": {"x_coord": "-15", "y_coord": "0"}}}),
        FakeCall("motorMove", {"motor": {"move": {"x_coord": "0", "y_coord": "-30"}}}),
    ]


async def test_move_stops_patrol(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a move that the patrol keeps the motor busy for."""
    fake_device.set("motorMove", [-64303, {}])
    move = FakeCall(
        "motorMove", {"motor": {"move": {"x_coord": "-15", "y_coord": "0"}}}
    )

    await _press(hass, PAN_LEFT)

    assert fake_device.writes() == [
        move,
        FakeCall("cruiseStop", {"motor": {"cruise_stop": {}}}),
        move,
    ]


async def test_move_still_busy(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a move the motor stays busy for once the patrol is stopped."""
    fake_device.set("motorMove", -64303)
    move = FakeCall(
        "motorMove", {"motor": {"move": {"x_coord": "-15", "y_coord": "0"}}}
    )

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, PAN_LEFT)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "motor_busy"
    assert fake_device.writes() == [
        move,
        FakeCall("cruiseStop", {"motor": {"cruise_stop": {}}}),
        move,
    ]


async def test_move_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the translated error of a move past the end stop of the motor."""
    fake_device.set("motorMove", -64304)

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, PAN_LEFT)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "motor_end_stop"


async def test_motor_unavailable_in_privacy_mode(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
) -> None:
    """Test that the motor buttons follow privacy mode, and only them."""
    unmasked = fake_device.responses["getLensMaskConfig"]
    fake_device.set(
        "getLensMaskConfig", {"lens_mask": {"lens_mask_info": {"enabled": "on"}}}
    )
    await advance(hass, freezer)
    assert all(
        hass.states.get(entity_id).state == STATE_UNAVAILABLE
        for entity_id in MOTOR_BUTTONS
    )
    assert hass.states.get(RESTART).state == STATE_UNKNOWN

    fake_device.set("getLensMaskConfig", unmasked)
    await advance(hass, freezer)
    assert all(
        hass.states.get(entity_id).state == STATE_UNKNOWN for entity_id in MOTOR_BUTTONS
    )


@pytest.mark.parametrize("fixture_name", ["camera_c100", "doorbell_d225"])
async def test_motor_needs_pan_and_tilt(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that a camera without a pan and tilt motor gets no button for it."""
    assert {
        entry.unique_id.removeprefix(f"{ENTRY_ID}_")
        for entry in er.async_entries_for_config_entry(
            entity_registry, init_integration.entry_id
        )
    } == {"restart", "format_sd_card"}


async def test_format_sd_card(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the format of the memory card, which the device is read again for."""
    reads = len(fake_device.requests("getSdCardStatus"))

    await _press(hass, FORMAT)

    assert fake_device.writes() == [
        FakeCall("formatSdCard", {"harddisk_manage": {"format_hd": "1"}})
    ]
    assert len(fake_device.requests("getSdCardStatus")) == reads + 1


async def test_format_deletes_cached_recordings(
    hass: HomeAssistant, init_integration: MockConfigEntry, tmp_path: Path
) -> None:
    """Test that a format deletes the recordings cached for the entry."""
    cached = _cache_recording(hass, tmp_path)

    await _press(hass, FORMAT)

    assert not await hass.async_add_executor_job(cached.parent.exists)


async def test_refused_format_keeps_cached_recordings(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    tmp_path: Path,
) -> None:
    """Test that a format the device refuses leaves the cache as it is."""
    cached = _cache_recording(hass, tmp_path)
    fake_device.set("formatSdCard", REFUSED)

    with pytest.raises(HomeAssistantError):
        await _press(hass, FORMAT)

    assert await hass.async_add_executor_job(cached.exists)


async def test_format_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the translated error of a format the device refuses."""
    fake_device.set("formatSdCard", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, FORMAT)

    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": "formatSdCard"}


@pytest.mark.parametrize(
    ("code", "translation_key"),
    [
        (-52409, "sd_card_missing"),
        (-71114, "sd_card_missing"),
        (-71115, "sd_card_loading"),
    ],
)
async def test_format_card_refused(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    code: int,
    translation_key: str,
) -> None:
    """Test the translated error of a format refused for the state of the card."""
    fake_device.set("formatSdCard", code)

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, FORMAT)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == translation_key
    assert raised.value.translation_placeholders == {}


@pytest.mark.parametrize(
    ("disks", "state", "card_state"),
    [
        ([{"hd_info_1": {"status": "unformatted"}}], STATE_UNKNOWN, STATE_UNKNOWN),
        (
            [{"hd_info_1": {"status": "normal"}}, {"hd_info_2": {"status": "offline"}}],
            STATE_UNKNOWN,
            "normal",
        ),
        (
            [{"hd_info_1": {"status": "offline"}}, {"hd_info_2": {"status": "normal"}}],
            STATE_UNAVAILABLE,
            "no_card",
        ),
        ([{"hd_info_1": {}}], STATE_UNAVAILABLE, STATE_UNKNOWN),
        ([], STATE_UNAVAILABLE, STATE_UNKNOWN),
    ],
)
@pytest.mark.parametrize("fixture_name", ["camera_c100"])
@pytest.mark.parametrize("platforms", [[Platform.BUTTON, Platform.SENSOR]])
async def test_format_needs_card(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    disks: list[JsonObject],
    state: str,
    card_state: str,
) -> None:
    """Test that the format is unavailable until a card is inserted.

    The button reads the card the state sensor of the card shows: the first
    one the device describes.
    """
    entity_id = "button.workshop_camera_format_sd_card"
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

    fake_device.set("getSdCardStatus", {"harddisk_manage": {"hd_info": disks}})
    await advance(hass, freezer)
    assert hass.states.get(entity_id).state == state
    assert hass.states.get("sensor.workshop_camera_sd_card_status").state == card_state


async def test_restart(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
) -> None:
    """Test a restart, after which the device is logged in to again."""
    reads, logins = _reads(fake_device), len(camera_wire.logins)

    await _press(hass, RESTART)

    assert fake_device.writes() == [
        FakeCall("rebootDevice", {"system": {"reboot": "null"}})
    ]
    assert _reads(fake_device) == reads
    assert len(camera_wire.logins) == logins

    await advance(hass, freezer)
    assert len(camera_wire.logins) > logins
    assert hass.states.get(RESTART).state != STATE_UNKNOWN


async def test_restart_device_stops_answering(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
) -> None:
    """Test a device that goes down before it answers the restart."""
    camera_wire.fail(TimeoutError())

    await _press(hass, RESTART)

    assert not fake_device.writes()
    assert hass.states.get(RESTART).state != STATE_UNKNOWN


async def test_restart_on_lost_session(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
) -> None:
    """Test a restart sent again, once, after the device forgot the session.

    The device ran nothing for a session it no longer knows, so the restart
    gets one attempt of its own on a new session.
    """
    camera_wire.expire()
    granted = camera_wire.granted

    await _press(hass, RESTART)

    assert fake_device.writes() == [
        FakeCall("rebootDevice", {"system": {"reboot": "null"}})
    ]
    assert camera_wire.granted == granted + 1


async def test_restart_on_session_lost_twice(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
) -> None:
    """Test a restart refused for a lost session on both sessions.

    The restart is sent on the session it was refused for and once more on a
    new one, never a third time, and the refusal is raised translated.
    """
    dropped = (200, {"error_code": -40401})
    camera_wire.fail(dropped, dropped)
    sent = len(camera_wire.requests)

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, RESTART)

    assert raised.value.translation_key == "method_refused"
    assert len(camera_wire.requests) == sent + 2
    assert not fake_device.writes()


async def test_restart_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the translated error of a restart the device refuses."""
    fake_device.set("rebootDevice", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, RESTART)

    assert raised.value.translation_key == "invalid_params"
    assert len(fake_device.requests("rebootDevice")) == 1


async def test_unavailable_while_device_does_not_answer(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    camera_wire: PassthroughWire,
) -> None:
    """Test that the buttons follow a device that stops answering, then answers."""
    # A single failed refresh keeps the readings: the next one in a row makes
    # the entities unavailable.
    camera_wire.fail(*[ClientConnectionError()] * (2 * ATTEMPTS))
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(RESTART).state == STATE_UNAVAILABLE
    assert hass.states.get(PAN_LEFT).state == STATE_UNAVAILABLE

    await advance(hass, freezer)
    assert hass.states.get(RESTART).state == STATE_UNKNOWN
    assert hass.states.get(PAN_LEFT).state == STATE_UNKNOWN


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    fake_device: FakeDevice,
) -> None:
    """Test the buttons of a camera hub, of its sensor and of its camera.

    The camera paired with the hub has none, its sensor its restart and its
    unpairing.
    """
    assert {
        entry.unique_id
        for entry in er.async_entries_for_config_entry(
            entity_registry, init_integration.entry_id
        )
    } == {
        f"{ENTRY_ID}_restart",
        f"{ENTRY_ID}_format_sd_card",
        f"{ENTRY_ID}_pair",
        f"{ENTRY_ID}_{HUB_SENSOR_ID}_restart",
        f"{ENTRY_ID}_{HUB_SENSOR_ID}_unpair",
    }
    assert hass.states.get("button.hallway_hub_format_sd_card").state == (
        STATE_UNAVAILABLE
    )

    await _press(hass, "button.hallway_hub_restart")

    assert fake_device.writes() == [
        FakeCall("rebootDevice", {"system": {"reboot": "null"}})
    ]
    assert not fake_device.children[HUB_CAMERA_ID].writes()


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_restart(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the restart of a chime, after the delay it is given."""
    await _press(hass, CHIME_RESTART)

    assert fake_device.writes() == [FakeCall("device_reboot", {"delay": 1})]


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_play_chime(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a chime plays the ringtone of its first paired doorbell."""
    await _press(hass, PLAY_CHIME)

    assert fake_device.writes() == [
        FakeCall(
            "play_alarm",
            {
                "alarm_duration": 10,
                "alarm_type": "1",
                "alarm_volume": "5",
            },
        )
    ]
    assert hass.states.get(PLAY_CHIME).state != STATE_UNKNOWN


@pytest.mark.parametrize("fixture_name", ["chime_d100c_shared"])
async def test_play_chime_of_an_address_without_separators(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a chime that lists its doorbell by an address without separators.

    Its ringtone is read with the address as listed, and played with the
    numbered tone the chime stores for it.
    """
    list_bare_addresses(fake_device)
    await setup_integration(hass, mock_config_entry)

    await _press(hass, "button.kitchen_chime_play_chime")

    assert {call.params["mac"] for call in fake_device.requests(RINGTONE_READ)} == {
        "02000000D225"
    }
    assert fake_device.writes() == [
        FakeCall(
            "play_alarm",
            {"alarm_duration": 10, "alarm_type": "3", "alarm_volume": "5"},
        )
    ]


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
@pytest.mark.parametrize(
    ("tone", "played"),
    [
        pytest.param(3, "3", id="whole_number"),
        pytest.param(True, "2", id="boolean"),
        pytest.param(3.0, "2", id="fraction"),
    ],
)
async def test_play_chime_of_a_tone_as_number(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    tone: object,
    played: str,
) -> None:
    """Test a chime that stores the tone of its first doorbell as a number.

    A whole number is a tone, played as text; a boolean or a number with a
    fraction is none, which leaves the ringtone of the next doorbell.
    """
    _ringtones(
        fake_device,
        {
            FIRST_DOORBELL: {"type": tone, "volume": "5", "duration": 10, "on_off": 1},
            SECOND_DOORBELL: SECOND_RINGTONE,
        },
    )
    await setup_integration(hass, mock_config_entry)

    await _press(hass, PLAY_CHIME)

    assert [call.params["alarm_type"] for call in fake_device.writes()] == [played]


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_play_chime_of_next_doorbell(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a chime whose first paired doorbell reports no complete ringtone.

    The ringtone of the next doorbell is played, its volume read as a
    number and sent as text. A doorbell whose settings are refused keeps
    those read before, and a chime left without any complete ringtone has
    the button unavailable.
    """
    _ringtones(
        fake_device,
        {
            FIRST_DOORBELL: {"on_off": 1},
            SECOND_DOORBELL: SECOND_RINGTONE | {"volume": 8},
        },
    )
    await advance(hass, freezer)

    await _press(hass, PLAY_CHIME)

    assert fake_device.writes() == [
        FakeCall(
            "play_alarm",
            {
                "alarm_duration": 15,
                "alarm_type": "2",
                "alarm_volume": "8",
            },
        )
    ]

    _ringtones(fake_device, {FIRST_DOORBELL: {"on_off": 1}})
    await advance(hass, freezer)
    assert hass.states.get(PLAY_CHIME).state != STATE_UNAVAILABLE

    fake_device.set("get_pair_list", {"mac_list": [FIRST_DOORBELL]})
    await advance(hass, freezer)
    assert hass.states.get(PLAY_CHIME).state == STATE_UNAVAILABLE
    assert hass.states.get(CHIME_RESTART).state == STATE_UNKNOWN


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_play_chime_needs_ringtone(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a chime without a complete ringtone gets no button to play it."""
    _ringtones(
        fake_device,
        {
            FIRST_DOORBELL: {"type": "1", "volume": "5", "on_off": 1},
            SECOND_DOORBELL: SECOND_RINGTONE | {"duration": "15"},
        },
    )
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(PLAY_CHIME) is None
    assert hass.states.get(CHIME_RESTART) is not None


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
@pytest.mark.parametrize(
    "platforms", [[Platform.BUTTON, Platform.NUMBER, Platform.SELECT]]
)
async def test_play_chime_parameters(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a ring played with the tone, volume and duration the user set.

    A parameter that holds no value, as each does until the user sets it,
    keeps the setting the chime stores for its first paired doorbell.
    """
    assert hass.states.get(RING_TONE).state == STATE_UNKNOWN
    assert hass.states.get("number.hallway_chime_ring_volume").state == STATE_UNKNOWN
    assert hass.states.get("number.hallway_chime_ring_duration").state == (
        STATE_UNKNOWN
    )
    await _press(hass, PLAY_CHIME)

    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: RING_TONE, ATTR_OPTION: "4"},
        blocking=True,
    )
    await _set_number(hass, "number.hallway_chime_ring_volume", 3)
    await _set_number(hass, "number.hallway_chime_ring_duration", 20)
    await _press(hass, PLAY_CHIME)

    assert fake_device.writes() == [
        FakeCall(
            "play_alarm",
            {
                "alarm_duration": 10,
                "alarm_type": "1",
                "alarm_volume": "5",
            },
        ),
        FakeCall(
            "play_alarm",
            {"alarm_duration": 20, "alarm_type": "4", "alarm_volume": "3"},
        ),
    ]


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
@pytest.mark.parametrize(
    "platforms", [[Platform.BUTTON, Platform.NUMBER, Platform.SELECT]]
)
async def test_play_chime_parameters_disabled(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    fake_device: FakeDevice,
) -> None:
    """Test that a parameter whose entity is disabled is no longer applied.

    The ring then takes the settings the chime stores for its first paired
    doorbell, while the parameter still enabled applies.
    """
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: RING_TONE, ATTR_OPTION: "4"},
        blocking=True,
    )
    await _set_number(hass, "number.hallway_chime_ring_volume", 3)
    await _set_number(hass, "number.hallway_chime_ring_duration", 20)
    for entity_id in (RING_TONE, "number.hallway_chime_ring_volume"):
        entity_registry.async_update_entity(
            entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
    await hass.async_block_till_done()

    await _press(hass, PLAY_CHIME)

    assert fake_device.writes() == [
        FakeCall(
            "play_alarm",
            {
                "alarm_duration": 20,
                "alarm_type": "1",
                "alarm_volume": "5",
            },
        )
    ]


@pytest.mark.parametrize("stream_account", [True])
async def test_sync_clock(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    onvif: OnvifWire,
    fake_device: FakeDevice,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the clock button sets the clock through ONVIF, then reads the device.

    The clock is frozen, so that the time written and the time compared fall
    within the same second.
    """
    entry = entity_registry.async_get(SYNC_CLOCK)
    assert entry is not None
    assert entry.entity_category is EntityCategory.CONFIG
    assert entry.disabled_by is None
    onvif.now -= timedelta(minutes=7)
    reads = _reads(fake_device)

    await _press(hass, SYNC_CLOCK)

    assert onvif.operations().count("SetSystemDateAndTime") == 1
    assert onvif.now == dt_util.utcnow().replace(microsecond=0)
    assert _reads(fake_device) > reads


@pytest.mark.parametrize("stream_account", [True])
@pytest.mark.parametrize(
    ("fault", "key"),
    [(NOT_AUTHORIZED, "camera_account_refused"), (INVALID, "invalid_response")],
)
async def test_sync_clock_failure(
    hass: HomeAssistant,
    onvif: OnvifWire,
    init_integration: MockConfigEntry,
    fault: OnvifFault,
    key: str,
) -> None:
    """Test that a failure to set the clock is reported, a refused account as such."""
    onvif.fail("SetSystemDateAndTime", fault)

    with pytest.raises(HomeAssistantError) as error:
        await _press(hass, SYNC_CLOCK)

    assert error.value.translation_key == key


@pytest.mark.parametrize("fixture_name", ["camera_c225", "camera_c100"])
async def test_no_clock_button_without_camera_account(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test that the clock cannot be set without the camera account."""
    assert hass.states.get(SYNC_CLOCK) is None


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_restart(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the restart of a SMART hub, after the delay it is given."""
    before = len(fake_device.writes())

    await _press(hass, HUB_RESTART)

    assert _written(fake_device, before) == [FakeCall("device_reboot", {"delay": 1})]


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_restart_goes_first(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a restart passes the reads waiting for the connection of a hub.

    It waits as an action, which the hub serves before any read.
    """
    protocol = init_integration.runtime_data.device.protocol
    hold = protocol.gate.async_hold
    asked: list[tuple[TapoKasaPriority, str | None]] = []
    released = asyncio.Event()

    def spy(priority: TapoKasaPriority, owner: str | None = None) -> Any:
        """Note the priority and owner a query waits with, then let it wait."""
        asked.append((priority, owner))
        return hold(priority, owner)

    async def async_held() -> None:
        """Hold the connection as an event cycle does, until released."""
        async with hold(TapoKasaPriority.EVENT):
            await released.wait()

    with patch.object(protocol.gate, "async_hold", side_effect=spy):
        holder = asyncio.create_task(async_held())
        await asyncio.sleep(0)
        read = asyncio.create_task(protocol.async_call("get_device_time"))
        press = asyncio.create_task(_press(hass, HUB_RESTART))
        for _ in range(100):
            if len(asked) == 2:
                break
            await asyncio.sleep(0)
        start = len(fake_device.calls)
        released.set()
        await asyncio.gather(holder, read, press)

    assert asked == [(TapoKasaPriority.STATE, None), (TapoKasaPriority.WRITE, None)]
    assert [call.method for call in fake_device.calls[start:]] == [
        "device_reboot",
        "get_device_time",
    ]


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_child_restart(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the restart of a paired device, relayed by its hub.

    The button waits for the user to enable it, and the device is not read
    afterwards since a restart changes nothing it reports.
    """
    entry = entity_registry.async_get(LIGHT_RESTART)
    assert entry is not None
    assert entry.entity_category is EntityCategory.CONFIG
    child = fake_device.children[LIGHT_ID]
    child.set("device_reboot", 0)
    lists = len(fake_device.requests("get_child_device_list"))
    before = len(fake_device.writes())

    await _press(hass, LIGHT_RESTART)

    assert child.writes() == [FakeCall("device_reboot", {"delay": 1})]
    assert not _written(fake_device, before)
    assert len(fake_device.requests("get_child_device_list")) == lists


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_child_restart_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test the translated error of a paired device that has no restart."""
    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, LIGHT_RESTART)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "unsupported_setting"


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_clock(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the clock button sets the time of a SMART hub, then reads it.

    The offset from UTC and the time zone the hub answered go back as they
    are, and the button waits for the user to enable it. The time sent is
    the one of the press, which the running clock of the test bounds by the
    seconds read before and after it, since a second may end meanwhile.
    """
    entry = entity_registry.async_get(HUB_CLOCK)
    assert entry is not None
    assert entry.entity_category is EntityCategory.CONFIG
    reads = len(fake_device.requests("get_device_time"))
    before = len(fake_device.writes())
    start = int(dt_util.utcnow().timestamp())

    await _press(hass, HUB_CLOCK)

    [(method, params)] = _written(fake_device, before)
    assert method == "set_device_time"
    assert start <= params["timestamp"] <= int(dt_util.utcnow().timestamp())
    assert params == {
        "timestamp": params["timestamp"],
        "time_diff": 60,
        "region": "Europe/Paris",
    }
    assert len(fake_device.requests("get_device_time")) > reads


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_hub_clock_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the translated error of a hub that refuses its time."""
    fake_device.set("set_device_time", UNKNOWN_METHOD[TapoKasaDialect.SMART])

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, HUB_CLOCK)

    assert raised.value.translation_key == "unsupported_setting"


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_no_hub_clock_without_time(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a hub without the time component gets no clock button."""
    components = fake_device.responses["component_nego"]
    assert isinstance(components, dict)
    fake_device.set(
        "component_nego",
        {
            "component_list": [
                item for item in components["component_list"] if item["id"] != "time"
            ]
        },
    )
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(HUB_CLOCK) is None
    assert hass.states.get(HUB_RESTART) is not None


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_pair(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    scan_pause: list[float],
) -> None:
    """Test that a hub pairs the devices it finds, which appear without a reload.

    The search runs in the background: the press returns at once. The hub
    is read every three seconds until it reports the search over, its last
    answer is sent back with the device found as the hub listed it, and the
    number of devices paired is logged, never their identifiers.
    """
    caplog.set_level(logging.INFO, logger=BUTTON_LOGGER)
    fake_device.offer(_offered())
    entry = init_integration
    before = len(fake_device.writes())

    await _press(hass, PAIR)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _written(fake_device, before) == [
        FakeCall("begin_scanning_child_device", None),
        FakeCall(
            "add_child_device_list",
            {
                "scan_status": "idle",
                "scan_wait_time": SCAN_WAIT,
                "child_device_list": [FOUND],
            },
        ),
    ]
    assert scan_pause == [3.0] * -(-SCAN_WAIT // 3)
    assert _button_logs(caplog) == [
        (logging.INFO, "Devices paired with Hallway hub: 1")
    ]
    assert OFFERED["device_id"] not in caplog.text
    assert entry.state is ConfigEntryState.LOADED
    assert device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{ENTRY_ID}_{OFFERED['device_id']}"), ENTRY_ID
    )
    assert hass.states.get("button.shed_door_unpair_device") is not None


@pytest.mark.parametrize("fixture_name", ["hub_h200_sensors"])
async def test_pair_with_camera_hub(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    scan_pause: list[float],
) -> None:
    """Test the search of a camera hub, in the categories it says it pairs."""
    fake_device.offer(_offered())

    await _press(hass, "button.office_hub_pair_new_device")
    await hass.async_block_till_done(wait_background_tasks=True)

    categories = {
        "childControl": {
            "category": ["subg.trigger", "subg.plugswitch", "subg.trv", "camera"]
        }
    }
    assert fake_device.requests("startScanChildDevice") == [
        FakeCall("startScanChildDevice", categories)
    ]
    assert fake_device.requests("getScanChildDeviceList")[0] == FakeCall(
        "getScanChildDeviceList", categories
    )
    assert fake_device.requests("addScanChildDeviceList") == [
        FakeCall(
            "addScanChildDeviceList", {"childControl": {"child_device_list": [FOUND]}}
        )
    ]
    assert scan_pause
    assert hass.states.get("button.shed_door_unpair_device") is not None


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_pair_nothing_found(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    scan_pause: list[float],
) -> None:
    """Test a search that finds nothing: nothing is paired, and it is logged."""
    caplog.set_level(logging.INFO, logger=BUTTON_LOGGER)
    before = len(fake_device.writes())

    await _press(hass, PAIR)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _written(fake_device, before) == [
        FakeCall("begin_scanning_child_device", None)
    ]
    assert _button_logs(caplog) == [
        (logging.INFO, "Hallway hub found no device in pairing mode")
    ]
    assert scan_pause


@pytest.mark.parametrize(
    ("method", "code", "key", "placeholders"),
    [
        (
            "begin_scanning_child_device",
            -1008,
            "invalid_params",
            {"method": "begin_scanning_child_device"},
        ),
        ("begin_scanning_child_device", -1002, "unsupported_setting", {}),
    ],
)
@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_pair_start_refused(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    scan_pause: list[float],
    method: str,
    code: int,
    key: str,
    placeholders: dict[str, str],
) -> None:
    """Test that a search the hub does not start fails the press with its error.

    Nothing runs in the background, nothing is logged, and the button can be
    pressed again.
    """
    caplog.set_level(logging.INFO, logger=BUTTON_LOGGER)
    fake_device.offer(_offered())
    answer = fake_device.responses[method]
    fake_device.set(method, code)

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, PAIR)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == key
    assert raised.value.translation_placeholders == placeholders
    assert not fake_device.requests("get_scan_child_device_list")
    assert scan_pause == []
    assert _button_logs(caplog) == []

    fake_device.set(method, answer)
    await _press(hass, PAIR)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("button.shed_door_unpair_device") is not None


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_pair_refused(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    scan_pause: list[float],
) -> None:
    """Test that a pairing the hub refuses after its search is logged as a warning.

    Nothing is paired, and the button can be pressed again.
    """
    method = "add_child_device_list"
    fake_device.offer(_offered())
    fake_device.set(method, -1008)

    await _press(hass, PAIR)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _button_logs(caplog) == [
        (
            logging.WARNING,
            "Pairing with Hallway hub failed: The device refused the values sent"
            " with the request add_child_device_list",
        )
    ]
    assert hass.states.get("button.shed_door_unpair_device") is None

    fake_device.set(method, 0)
    await _press(hass, PAIR)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("button.shed_door_unpair_device") is not None


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_pair_task_named_after_hub(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    held_scan: asyncio.Event,
) -> None:
    """Test that the search runs in a task named after the hub.

    Home Assistant logs the name of a task that does not end in time, which
    therefore holds the name of the hub and no identifier.
    """
    await _press(hass, PAIR)
    await hass.async_block_till_done()

    assert [
        name
        for task in asyncio.all_tasks()
        if (name := task.get_name()).startswith(f"{DOMAIN} pairing")
    ] == [f"{DOMAIN} pairing with Hallway hub"]

    held_scan.set()
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_pair_once_at_a_time(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    held_scan: asyncio.Event,
) -> None:
    """Test that a press while the hub searches is refused, and the next accepted.

    The other buttons of the entry are not held by the search.
    """
    before = len(fake_device.writes())
    await _press(hass, PAIR)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError) as raised:
        await _press(hass, PAIR)
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "pairing_in_progress"
    await _press(hass, HUB_RESTART)

    held_scan.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    await _press(hass, PAIR)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert [call.method for call in _written(fake_device, before)] == [
        "begin_scanning_child_device",
        "device_reboot",
        "begin_scanning_child_device",
    ]


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_pair_stops_with_entry(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    held_scan: asyncio.Event,
) -> None:
    """Test that a search still running ends when the entry is unloaded."""
    fake_device.offer(_offered())
    before = len(fake_device.writes())
    await _press(hass, PAIR)
    await hass.async_block_till_done()

    await hass.config_entries.async_unload(init_integration.entry_id)
    held_scan.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _written(fake_device, before) == [
        FakeCall("begin_scanning_child_device", None)
    ]


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "child_id", "call"),
    [
        pytest.param(
            "hub_h100",
            LIGHT_UNPAIR,
            LIGHT_ID,
            FakeCall(
                "remove_child_device_list",
                {"child_device_list": [{"device_id": LIGHT_ID}]},
            ),
            id="smart_hub",
        ),
        pytest.param(
            HUB_FIXTURE,
            "button.cellar_sensor_unpair_device",
            HUB_SENSOR_ID,
            FakeCall(
                "removeChildDeviceList",
                {"childControl": {"child_device_list": [{"device_id": HUB_SENSOR_ID}]}},
            ),
            id="camera_hub",
        ),
    ],
)
async def test_unpair(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    child_id: str,
    call: FakeCall,
) -> None:
    """Test that the hub forgets a paired device, whose device is then removed.

    The button waits for the user to enable it.
    """
    fake_device.set(call.method, 0)
    before = len(fake_device.writes())
    entry = entity_registry.async_get(entity_id)
    assert entry is not None
    assert entry.entity_category is EntityCategory.CONFIG
    identifier = (DOMAIN, f"{ENTRY_ID}_{child_id}")
    assert device_registry.async_get_device_by_identifier(identifier, ENTRY_ID)

    await _press(hass, entity_id)
    await hass.async_block_till_done()

    assert _written(fake_device, before) == [call]
    assert device_registry.async_get_device_by_identifier(identifier, ENTRY_ID) is None
    assert hass.states.get(entity_id) is None
    assert child_id not in init_integration.runtime_data.coordinators


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_unpair_out_of_reach(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    wire: AesWire,
) -> None:
    """Test that a device out of reach of its hub can still be unpaired.

    The button follows the hub instead: it is unavailable while the hub does
    not answer.
    """
    assert hass.states.get(OFFLINE_RESTART).state == STATE_UNAVAILABLE
    assert hass.states.get(OFFLINE_UNPAIR).state == STATE_UNKNOWN
    before = len(fake_device.writes())

    await _press(hass, OFFLINE_UNPAIR)
    await hass.async_block_till_done()

    assert _written(fake_device, before) == [
        FakeCall(
            "remove_child_device_list",
            {"child_device_list": [{"device_id": OFFLINE_ID}]},
        )
    ]
    assert hass.states.get(OFFLINE_UNPAIR) is None

    for kind in (HANDSHAKE, REQUEST):
        wire.fail(kind, *[ClientConnectionError()] * 20)
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(LIGHT_UNPAIR).state == STATE_UNAVAILABLE


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_unpair_refused(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that an unpairing the hub refuses keeps the device and its entities."""
    fake_device.set("remove_child_device_list", -1008)

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, LIGHT_UNPAIR)
    await hass.async_block_till_done()

    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {
        "method": "remove_child_device_list"
    }
    assert device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{ENTRY_ID}_{LIGHT_ID}"), ENTRY_ID
    )
    assert hass.states.get(LIGHT_UNPAIR) is not None
    assert LIGHT_ID in init_integration.runtime_data.coordinators


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_unpair_device_hub_forgot(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test unpairing a device the latest complete list of the hub misses.

    The hub already forgot the device: the press is refused as such, without
    any request, and the device keeps its registry entry until enough lists
    miss it.
    """
    fake_device._unpair(LIGHT_ID)
    await advance(hass, freezer)
    before = len(fake_device.writes())

    with pytest.raises(ServiceValidationError) as raised:
        await _press(hass, LIGHT_UNPAIR)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "child_removed"
    assert _written(fake_device, before) == []
    assert device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{ENTRY_ID}_{LIGHT_ID}"), ENTRY_ID
    )


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_unpair_device_hub_forgets_meanwhile(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test an unpairing the hub refuses for a device it forgot since its last list.

    The list read after the refusal misses the device, which is reported as
    no longer paired rather than by the error of the hub.
    """
    fake_device.set("remove_child_device_list", -1008)
    fake_device._unpair(LIGHT_ID)
    before = len(fake_device.writes())

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, LIGHT_UNPAIR)

    assert not isinstance(raised.value, ServiceValidationError)
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "child_removed"
    assert _written(fake_device, before) == [
        FakeCall(
            "remove_child_device_list",
            {"child_device_list": [{"device_id": LIGHT_ID}]},
        )
    ]


def _press_action(_state: State) -> tuple[str, dict[str, Any]]:
    """Return the action that presses a button."""
    return SERVICE_PRESS, {}


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every button goes unavailable with its device, and comes back.

    A button shows when it was last pressed, nothing the device reports.
    """
    await assert_state_follows_device(
        hass, freezer, init_integration, fake_device, Platform.BUTTON
    )


@pytest.mark.freeze_time(WRITE_TIME)
@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_writes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the writes of every button pressed, refused then accepted.

    The clock of a SMART hub, its pairing and the unpairing of a device it
    pairs are pressed as well, the unpairing written to the hub. The search
    of a pairing reads the hub in the background, once the press returned.
    """
    await assert_writes(
        hass,
        init_integration,
        fake_device,
        Platform.BUTTON,
        _press_action,
        snapshot,
        (TapoKasaHubClockButton, TapoKasaPairButton, TapoKasaUnpairButton),
        deferred=("pair",),
    )
