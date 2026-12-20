"""Tests of the button platform of the Tapo / Kasa integration."""

from datetime import timedelta
from pathlib import Path
from typing import Final

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa.button import BUTTONS
from custom_components.tapo_kasa.client import JsonObject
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
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    REFUSED,
    advance,
    setup_integration,
)
from .fake_device import FakeCall, FakeDevice
from .wire_onvif import INVALID, NOT_AUTHORIZED, OnvifFault, OnvifWire
from .wire_passthrough import PassthroughWire

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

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

# Paired doorbells of the chime, in the order of its pair list.
FIRST_DOORBELL: Final = "02-00-00-00-D2-25"
SECOND_DOORBELL: Final = "02-00-00-00-D2-30"

# Ringtone settings the chime of the fixture stores for its second doorbell.
SECOND_RINGTONE: Final = {
    "type": "Doorbell Ring 2",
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

    device.set("get_chime_alarm_configure", answer)


@pytest.mark.parametrize(
    "fixture_name",
    [
        "camera_c225",
        "camera_c100",
        "doorbell_d225",
        HUB_FIXTURE,
        "chime_d100c",
        "camera_c246d",
    ],
)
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
        ("format_sd_card", False),
        ("ptz_calibrate", False),
        ("pan_left", True),
        ("pan_right", True),
        ("tilt_up", True),
        ("tilt_down", True),
        ("play_chime", True),
    }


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

    assert raised.value.translation_key == "method_refused"
    assert raised.value.translation_placeholders == {
        "method": "formatSdCard",
        "code": str(REFUSED),
    }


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


@pytest.mark.parametrize("fixture_name", ["camera_c100"])
async def test_format_needs_card(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the format is unavailable until a card is inserted."""
    entity_id = "button.workshop_camera_format_sd_card"
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

    fake_device.set(
        "getSdCardStatus",
        {"harddisk_manage": {"hd_info": [{"hd_info_1": {"status": "unformatted"}}]}},
    )
    await advance(hass, freezer)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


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
    """Test a restart sent again, once, after the device forgot the session."""
    camera_wire.expire()

    await _press(hass, RESTART)

    assert fake_device.writes() == [
        FakeCall("rebootDevice", {"system": {"reboot": "null"}})
    ]


async def test_restart_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the translated error of a restart the device refuses."""
    fake_device.set("rebootDevice", REFUSED)

    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, RESTART)

    assert raised.value.translation_key == "method_refused"
    assert len(fake_device.requests("rebootDevice")) == 1


async def test_unavailable_while_device_does_not_answer(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    camera_wire: PassthroughWire,
) -> None:
    """Test that the buttons follow a device that stops answering, then answers."""
    camera_wire.fail(*[ClientConnectionError()] * 4)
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
    """Test that only the hub, not the camera paired with it, has buttons."""
    assert {
        entry.unique_id
        for entry in er.async_entries_for_config_entry(
            entity_registry, init_integration.entry_id
        )
    } == {f"{ENTRY_ID}_restart", f"{ENTRY_ID}_format_sd_card"}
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
                "alarm_type": "Doorbell Ring 1",
                "alarm_volume": "5",
            },
        )
    ]
    assert hass.states.get(PLAY_CHIME).state != STATE_UNKNOWN


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_play_chime_of_next_doorbell(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a chime whose first paired doorbell reports no complete ringtone.

    The ringtone of the next doorbell is played, its volume read as a
    number and sent as text. A chime left without any complete ringtone
    has the button unavailable.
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
                "alarm_type": "Doorbell Ring 2",
                "alarm_volume": "8",
            },
        )
    ]

    _ringtones(fake_device, {FIRST_DOORBELL: {"on_off": 1}})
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
            FIRST_DOORBELL: {"type": "Doorbell Ring 1", "volume": "5", "on_off": 1},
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

    A tone that holds no option keeps the one the chime stores for its first
    paired doorbell, while the numbers start from their defaults.
    """
    assert hass.states.get(RING_TONE).state == STATE_UNKNOWN
    await _press(hass, PLAY_CHIME)

    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: RING_TONE, ATTR_OPTION: "Phone Ring"},
        blocking=True,
    )
    await _set_number(hass, "number.hallway_chime_ring_volume", 3)
    await _set_number(hass, "number.hallway_chime_ring_duration", 20)
    await _press(hass, PLAY_CHIME)

    assert fake_device.writes() == [
        FakeCall(
            "play_alarm",
            {
                "alarm_duration": 0,
                "alarm_type": "Doorbell Ring 1",
                "alarm_volume": "15",
            },
        ),
        FakeCall(
            "play_alarm",
            {"alarm_duration": 20, "alarm_type": "Phone Ring", "alarm_volume": "3"},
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
    """Test that a parameter whose entity is disabled falls back on its default.

    The ring then takes the settings the chime stores for its first paired
    doorbell.
    """
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: RING_TONE, ATTR_OPTION: "Phone Ring"},
        blocking=True,
    )
    await _set_number(hass, "number.hallway_chime_ring_volume", 3)
    for entity_id in (RING_TONE, "number.hallway_chime_ring_volume"):
        entity_registry.async_update_entity(
            entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
    await hass.async_block_till_done()

    await _press(hass, PLAY_CHIME)

    assert fake_device.writes() == [
        FakeCall(
            "play_alarm",
            {"alarm_duration": 0, "alarm_type": "Doorbell Ring 1", "alarm_volume": "5"},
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
