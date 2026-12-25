"""Tests of the siren platform of the Tapo / Kasa integration."""

from copy import deepcopy
from datetime import timedelta
import logging
from typing import Any, Final
from unittest.mock import ANY

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import entity, number, select, siren
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaAlarmVolume,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaSnapshot,
    catalog,
)
from custom_components.tapo_kasa.const import DOMAIN
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given, strategies as st
import probatio
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.siren import (
    DOMAIN as SIREN_DOMAIN,
    SirenEntityFeature,
    SirenServiceArgument,
)
from homeassistant.components.siren.const import DATA_COMPONENT
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import (
    ATTR_ASSUMED_STATE,
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    MAX_LENGTH_STATE_STATE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .conftest import (
    ATTEMPTS,
    GIVEN_UP_RETRY,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    HUB_SENSOR_ID,
    NO_SUCH_METHOD,
    REFUSED,
    advance,
    fixtures_to_set_up,
    flow_sources,
    give_up,
    identity,
    setup_integration,
)
from .fake_device import (
    BAD_REQUEST,
    CHILD_LIST,
    HUB_FIXTURES,
    LENSED_FIXTURES,
    FakeCall,
    FakeDevice,
)
from .platform_layers import assert_state_follows_device, assert_writes
from .wire_passthrough import PassthroughWire

# Sirens of the default camera, of the camera hub and of the camera paired
# with it, of the SMART hub, of the SMART hub of older firmware and of the
# SMART hub of the KH family.
CAMERA_SIREN: Final = "siren.living_room_camera_siren"
HUB_SIREN: Final = "siren.hallway_hub_siren"
CHILD_SIREN: Final = "siren.garden_camera_siren"
SMART_SIREN: Final = "siren.hallway_hub_siren"
LEGACY_SIREN: Final = "siren.garden_hub_siren"
KH_SIREN: Final = "siren.upstairs_hub_siren"

# Fixtures of the SMART hub, of the one of older firmware and of the one of
# the KH family.
SMART_HUB: Final = "hub_h100"
LEGACY_HUB: Final = "hub_h100_legacy"
KH_HUB: Final = "hub_kh100"

# Fixtures of the devices that have no siren: neither a hub, which sounds an
# alarm of its own, nor a device with a lens, whose alarm sounds on a
# detection.
WITHOUT_ENTITIES: Final = frozenset(fixtures_to_set_up()).difference(
    HUB_FIXTURES, LENSED_FIXTURES
)

# Manual alarm orders of a camera, in the form tried first and in the other.
MANUAL_START: Final = FakeCall(
    "do", {"msg_alarm": {"manual_alarm": {"action": "start"}}}
)
MANUAL_STOP: Final = FakeCall("do", {"msg_alarm": {"manual_alarm": {"action": "stop"}}})
MSG_START: Final = FakeCall(
    "do", {"msg_alarm": {"manual_msg_alarm": {"action": "start"}}}
)
MSG_STOP: Final = FakeCall(
    "do", {"msg_alarm": {"manual_msg_alarm": {"action": "stop"}}}
)

# Status writes of the siren of a camera.
STATUS_ON: Final = FakeCall("setSirenStatus", {"msg_alarm": {"status": "on"}})
STATUS_OFF: Final = FakeCall("setSirenStatus", {"msg_alarm": {"status": "off"}})

# Previews of the alarm sound of a camera, the first sound as the default
# camera stores it.
PREVIEW_START: Final = FakeCall(
    "testUsrDefAudio",
    {"msg_alarm": {"test_usr_def_audio": {"force": "1", "id": "0"}}},
)
PREVIEW_STOP: Final = FakeCall(
    "testUsrDefAudio", {"msg_alarm": {"test_usr_def_audio": {"action": "stop"}}}
)

# Sound the SMART hubs of the fixtures store for their siren, and some of
# the sounds a SMART hub lists, for the tests of the settings it stores.
STORED_TONE: Final = "Doorbell Ring 2"
SOUNDS: Final = ("Alarm 1", "Alarm 2", STORED_TONE, "Phone Ring")

# Identity of the synthetic SMART hub whose snapshots hold the settings of
# its siren.
SMART_HUB_INFO: Final = TapoKasaDeviceInfo(
    device_id="0B" * 20,
    mac="02:00:00:00:01:00",
    model="H100",
    name="Hall hub",
    device_type="SMART.TAPOHUB",
    kind=TapoKasaDeviceKind.HUB,
    dialect=TapoKasaDialect.SMART,
    hw_version="1.0",
    sw_version="1.5.5",
)

# Orders that stop a SMART hub, play it with the defaults, as a hub that
# stores no settings is played, and play it with its stored settings.
STOP_ALARM: Final = FakeCall("stop_alarm", None)
PLAY_DEFAULTS: Final = FakeCall(
    "play_alarm", {"alarm_volume": "normal", "alarm_duration": 300}
)
PLAY_STORED: Final = FakeCall(
    "play_alarm", {**PLAY_DEFAULTS.params, "alarm_type": STORED_TONE}
)

# Messages by which a SMART siren tells that defaults stand in for its
# settings, and that its hub picks the sound.
DEFAULTED: Final = (
    "Hallway hub stores no usable siren settings, the defaults stand in for them"
)
SOUND_PICKED: Final = (
    "Hallway hub stores no siren sound it lists, it plays the one it picks"
)

# Message by which the siren of the SMART hub tells that it offers only part
# of the sounds the hub lists.
SOUNDS_CUT: Final = (
    "Options of siren of Hallway hub cut, the device sends too many or too long ones"
)

# Methods of the siren orders of a hub of either dialect.
HUB_ORDERS: Final = frozenset(
    {"play_alarm", "stop_alarm", "setSirenConfig", "setSirenStatus"}
)

# Status of a silent siren, and of one that sounds for a few seconds more.
SILENT: Final = {"status": "off", "time_left": 0}
SOUNDING: Final = {"status": "on", "time_left": 5}

# Seconds a camera answers a manual alarm start with, as the time it sounds.
TIMER: Final = 30

# Error code of a method a camera does not have, which it also answers to a
# manual alarm it does not accept.
UNSUPPORTED: Final = -40106

# Error code by which a camera refuses an order while its privacy mode is on.
PRIVACY_MODE: Final = -64324

# Error code by which a camera refuses the credentials of a request.
REFUSED_CREDENTIALS: Final = -40412

# Error code of a camera that did not complete a request in time.
DEVICE_TIMEOUT: Final = 40108

# Error code of a SMART device that failed a request for a reason it keeps.
SMART_FAILED: Final = -1


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the siren platform."""
    return [Platform.SIREN]


def _status_follows_writes(device: FakeDevice) -> None:
    """Make a device report the siren status it was last given."""

    def store(params: JsonObject) -> int:
        """Accept the status and report it from now on."""
        status = next(iter(params.values()))["status"]
        device.set("getSirenStatus", {"status": status, "time_left": 120})
        return 0

    device.set("setSirenStatus", store)


async def _switch(
    hass: HomeAssistant, service: str, entity_id: str, **data: Any
) -> None:
    """Turn a siren on or off, with the parameters of the action."""
    await hass.services.async_call(
        SIREN_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


def _reads(device: FakeDevice, method: str = "getSirenStatus") -> int:
    """Return how many times a device was asked a read, its siren status by default."""
    return len(device.requests(method))


def _planned(hass: HomeAssistant, entity_id: str) -> bool:
    """Tell whether a siren planned a read of its device."""
    return hass.data[DATA_COMPONENT].get_entity(entity_id)._refresh_later is not None


def _orders(device: FakeDevice) -> list[FakeCall]:
    """Return the siren orders a hub ran: play, stop, settings and status."""
    return [call for call in device.writes() if call.method in HUB_ORDERS]


def _stored(settings: object) -> TapoKasaSnapshot:
    """Return the snapshot of a SMART hub that answers its siren settings so."""
    return TapoKasaSnapshot(
        info=SMART_HUB_INFO, values={catalog.SMART_ALARM_CONFIG.key: settings}
    )


def _refuse_forms(*forms: str, code: int = UNSUPPORTED) -> Any:
    """Return a do verb that refuses the manual alarm orders of some forms."""

    def do(params: JsonObject) -> JsonObject | int:
        """Refuse an order of the forms given, accept any other."""
        return code if next(iter(params["msg_alarm"])) in forms else {}

    return do


@pytest.mark.parametrize(
    "fixture_name", sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)
)
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the sirens of every device that has one, and of its paired cameras.

    The registry entries are those a user gets: every siren is enabled by
    default.
    """
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize("fixture_name", sorted(WITHOUT_ENTITIES))
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_no_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that a device without a siren gets none, enabled or not."""
    assert not er.async_entries_for_config_entry(
        entity_registry, init_integration.entry_id
    )
    assert not hass.states.async_entity_ids(SIREN_DOMAIN)


@pytest.mark.parametrize(
    "fixture_name", sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)
)
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every siren follows whether its device sounds, and its outage."""
    await assert_state_follows_device(
        hass,
        freezer,
        init_integration,
        fake_device,
        Platform.SIREN,
        (siren.TapoKasaSmartSiren, siren.TapoKasaCameraSiren),
    )


def _toggle(state: State) -> tuple[str, dict[str, Any]]:
    """Return the action that turns a siren the other way, on when it shows no state."""
    return SERVICE_TURN_OFF if state.state == STATE_ON else SERVICE_TURN_ON, {}


@pytest.mark.parametrize(
    "fixture_name", sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)
)
async def test_writes(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the orders of every siren turned the other way, refused then accepted."""
    await assert_writes(
        hass,
        init_integration,
        fake_device,
        Platform.SIREN,
        _toggle,
        snapshot,
        (siren.TapoKasaSmartSiren,),
    )


@pytest.mark.parametrize(
    ("fixture_name", "child_id", "entity_id", "module", "reported"),
    [
        pytest.param(HUB_FIXTURE, None, HUB_SIREN, "siren", True, id="hub"),
        pytest.param(
            HUB_FIXTURE, HUB_CAMERA_ID, CHILD_SIREN, "msg_alarm", True, id="hub_camera"
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_CAMERA_ID,
            CHILD_SIREN,
            "msg_alarm",
            False,
            id="hub_camera_without_status",
        ),
        pytest.param("camera_c225", None, CAMERA_SIREN, "msg_alarm", True, id="camera"),
    ],
)
async def test_switched_by_status(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str | None,
    entity_id: str,
    module: str,
    reported: bool,
) -> None:
    """Test a siren switched by its status, which the device reports or not.

    A camera paired with a hub takes no manual alarm, even when it does not
    report the status of its siren: its siren then stays in an assumed,
    unknown state. A turn on without parameters writes no settings.
    """
    device = fake_device.children[child_id] if child_id else fake_device
    device.set("getSirenStatus", SILENT if reported else NO_SUCH_METHOD)
    await setup_integration(hass, mock_config_entry)
    state = hass.states.get(entity_id)
    assert state.state == (STATE_OFF if reported else STATE_UNKNOWN)
    assert state.attributes.get(ATTR_ASSUMED_STATE) is (None if reported else True)
    _status_follows_writes(device)

    await _switch(hass, SERVICE_TURN_ON, entity_id)
    assert hass.states.get(entity_id).state == (STATE_ON if reported else STATE_UNKNOWN)
    await _switch(hass, SERVICE_TURN_OFF, entity_id)
    assert hass.states.get(entity_id).state == (
        STATE_OFF if reported else STATE_UNKNOWN
    )

    assert device.writes() == [
        FakeCall("setSirenStatus", {module: {"status": "on"}}),
        FakeCall("setSirenStatus", {module: {"status": "off"}}),
    ]


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "features"),
    [
        pytest.param(
            "camera_c225",
            CAMERA_SIREN,
            SirenEntityFeature.TURN_ON | SirenEntityFeature.TURN_OFF,
            id="camera",
        ),
        pytest.param(
            HUB_FIXTURE,
            HUB_SIREN,
            SirenEntityFeature.TURN_ON
            | SirenEntityFeature.TURN_OFF
            | SirenEntityFeature.TONES
            | SirenEntityFeature.VOLUME_SET
            | SirenEntityFeature.DURATION,
            id="camera_hub",
        ),
        pytest.param(
            SMART_HUB,
            SMART_SIREN,
            SirenEntityFeature.TURN_ON
            | SirenEntityFeature.TURN_OFF
            | SirenEntityFeature.TONES
            | SirenEntityFeature.VOLUME_SET
            | SirenEntityFeature.DURATION,
            id="smart_hub",
        ),
        pytest.param(
            LEGACY_HUB,
            LEGACY_SIREN,
            SirenEntityFeature.TURN_ON
            | SirenEntityFeature.TURN_OFF
            | SirenEntityFeature.VOLUME_SET
            | SirenEntityFeature.DURATION,
            id="smart_hub_without_sounds",
        ),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_features(
    hass: HomeAssistant, entity_id: str, features: SirenEntityFeature
) -> None:
    """Test the parameters the turn on of each siren takes.

    A hub that lists no sound takes none, and a camera takes no parameter.
    """
    assert hass.states.get(entity_id).attributes[ATTR_SUPPORTED_FEATURES] == features


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_smart_sounds_listed_late(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a hub that lists its sounds late gets the sound feature then.

    Only names are sounds: anything else the list holds is left out.
    """
    fake_device.set("get_support_alarm_type_list", {"alarm_type_list": "Alarm 1"})
    await setup_integration(hass, mock_config_entry)
    assert not (
        hass.states.get(SMART_SIREN).attributes[ATTR_SUPPORTED_FEATURES]
        & SirenEntityFeature.TONES
    )

    fake_device.set(
        "get_support_alarm_type_list", {"alarm_type_list": ["Alarm 1", 2, None]}
    )
    await advance(hass, freezer, timedelta(days=1))

    state = hass.states.get(SMART_SIREN)
    assert state.attributes[ATTR_SUPPORTED_FEATURES] & SirenEntityFeature.TONES
    assert state.attributes["available_tones"] == ["Alarm 1"]


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_smart_sounds_bounded(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the sounds offered from a list longer than a siren offers.

    A name longer than a state holds is left out, the first 64 of the others
    are offered, and the turn on takes only those. The cut is logged once,
    though every read of the list brings it again.
    """
    caplog.set_level(logging.DEBUG, logger=entity.__name__)
    names = [
        "x" * (MAX_LENGTH_STATE_STATE + 1),
        *(f"Alarm {index}" for index in range(1, 101)),
    ]
    fake_device.set("get_support_alarm_type_list", {"alarm_type_list": names})
    await setup_integration(hass, mock_config_entry)
    await advance(hass, freezer, timedelta(days=1))

    assert hass.states.get(SMART_SIREN).attributes["available_tones"] == names[1:65]
    with pytest.raises(ServiceValidationError):
        await _switch(
            hass, SERVICE_TURN_ON, SMART_SIREN, **{SirenServiceArgument.TONE: names[65]}
        )
    assert _orders(fake_device) == []
    assert caplog.text.count(SOUNDS_CUT) == 1


@pytest.mark.parametrize("fixture_name", [SMART_HUB, KH_HUB])
async def test_smart_state(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the siren of a SMART hub follows the alarm flag of the hub."""
    await setup_integration(hass, mock_config_entry)
    (entity_id,) = hass.states.async_entity_ids(SIREN_DOMAIN)
    assert hass.states.get(entity_id).state == STATE_OFF

    fake_device.set("get_device_info", identity(fake_device) | {"in_alarm": True})
    await advance(hass, freezer)
    assert hass.states.get(entity_id).state == STATE_ON

    fake_device.set("get_device_info", identity(fake_device) | {"in_alarm": "yes"})
    await advance(hass, freezer)
    assert hass.states.get(entity_id).state == STATE_OFF


@pytest.mark.parametrize(
    ("fixture_name", "entity_id"),
    [(SMART_HUB, SMART_SIREN), (KH_HUB, KH_SIREN)],
)
@pytest.mark.usefixtures("init_integration")
async def test_smart_play_stored(
    hass: HomeAssistant, fake_device: FakeDevice, entity_id: str
) -> None:
    """Test that a bare turn on plays the stored sound and volume for the stored duration.

    Each is sent rather than left to the hub, the duration so that a lost
    stop request cannot leave the hub sounding. The hub is read right after,
    and once more when the duration has passed.
    """
    reads = _reads(fake_device, "get_device_info")

    await _switch(hass, SERVICE_TURN_ON, entity_id)

    assert _orders(fake_device) == [PLAY_STORED]
    assert _reads(fake_device, "get_device_info") > reads
    assert _planned(hass, entity_id)


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("data", "params"),
    [
        pytest.param(
            {SirenServiceArgument.TONE: "Alarm 1"},
            {"alarm_volume": "normal", "alarm_duration": 300, "alarm_type": "Alarm 1"},
            id="tone",
        ),
        pytest.param(
            {SirenServiceArgument.DURATION: 1},
            {"alarm_volume": "normal", "alarm_duration": 1, "alarm_type": STORED_TONE},
            id="shortest",
        ),
        pytest.param(
            {SirenServiceArgument.DURATION: 600},
            {
                "alarm_volume": "normal",
                "alarm_duration": 600,
                "alarm_type": STORED_TONE,
            },
            id="longest",
        ),
        pytest.param(
            {SirenServiceArgument.VOLUME_LEVEL: 0},
            {"alarm_volume": "mute", "alarm_duration": 300, "alarm_type": STORED_TONE},
            id="mute",
        ),
        pytest.param(
            {SirenServiceArgument.VOLUME_LEVEL: 0.2},
            {"alarm_volume": "low", "alarm_duration": 300, "alarm_type": STORED_TONE},
            id="low",
        ),
        pytest.param(
            {SirenServiceArgument.VOLUME_LEVEL: 0.5},
            PLAY_STORED.params,
            id="normal",
        ),
        pytest.param(
            {SirenServiceArgument.VOLUME_LEVEL: 1},
            {"alarm_volume": "high", "alarm_duration": 300, "alarm_type": STORED_TONE},
            id="high",
        ),
        pytest.param(
            {
                SirenServiceArgument.TONE: "Dripping Tap",
                SirenServiceArgument.VOLUME_LEVEL: 0.9,
                SirenServiceArgument.DURATION: 45,
            },
            {
                "alarm_volume": "high",
                "alarm_duration": 45,
                "alarm_type": "Dripping Tap",
            },
            id="all",
        ),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_smart_play_parameters(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    data: dict[str, Any],
    params: JsonObject,
) -> None:
    """Test that the parameters of a turn on are sent once, the settings untouched.

    The stored sound stands in for a sound not given.
    """
    await _switch(hass, SERVICE_TURN_ON, SMART_SIREN, **data)

    assert _orders(fake_device) == [FakeCall("play_alarm", params)]


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.usefixtures("init_integration")
async def test_smart_play_once(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test that a duration of 0 plays the sound once, with no read planned.

    A read planned by an earlier turn on is cancelled.
    """
    await _switch(hass, SERVICE_TURN_ON, SMART_SIREN)
    assert _planned(hass, SMART_SIREN)

    await _switch(
        hass, SERVICE_TURN_ON, SMART_SIREN, **{SirenServiceArgument.DURATION: 0}
    )

    assert _orders(fake_device)[-1] == FakeCall(
        "play_alarm",
        {"alarm_volume": "normal", "alarm_duration": 0, "alarm_type": STORED_TONE},
    )
    assert not _planned(hass, SMART_SIREN)


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.usefixtures("init_integration")
async def test_smart_read_when_duration_passed(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fake_device: FakeDevice
) -> None:
    """Test that the hub is read again one second after the end of the alarm."""
    fake_device.set("get_device_info", identity(fake_device) | {"in_alarm": True})
    await _switch(
        hass, SERVICE_TURN_ON, SMART_SIREN, **{SirenServiceArgument.DURATION: 30}
    )
    assert hass.states.get(SMART_SIREN).state == STATE_ON
    fake_device.set("get_device_info", identity(fake_device) | {"in_alarm": False})

    await advance(hass, freezer, timedelta(seconds=30))
    assert _planned(hass, SMART_SIREN)

    await advance(hass, freezer, timedelta(seconds=1))
    assert not _planned(hass, SMART_SIREN)
    assert hass.states.get(SMART_SIREN).state == STATE_OFF


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("stored", "params", "logged"),
    [
        pytest.param(
            {"duration": 60, "type": "Alarm 2", "volume": "high"},
            {"alarm_volume": "high", "alarm_duration": 60, "alarm_type": "Alarm 2"},
            (),
            id="stored",
        ),
        pytest.param(
            {"duration": "45", "type": STORED_TONE, "volume": "low"},
            {"alarm_volume": "low", "alarm_duration": 45, "alarm_type": STORED_TONE},
            (),
            id="text_duration",
        ),
        pytest.param(
            {"duration": 30, "type": "Siren 9", "volume": "low"},
            {"alarm_volume": "low", "alarm_duration": 30},
            (SOUND_PICKED,),
            id="sound_not_listed",
        ),
        pytest.param(
            {"duration": 30, "type": 3, "volume": "low"},
            {"alarm_volume": "low", "alarm_duration": 30},
            (SOUND_PICKED,),
            id="sound_not_named",
        ),
        pytest.param(
            {"duration": 0, "type": STORED_TONE, "volume": "loud"},
            PLAY_STORED.params,
            (DEFAULTED,),
            id="out_of_range",
        ),
        pytest.param(
            {"duration": 601, "type": STORED_TONE, "volume": None},
            PLAY_STORED.params,
            (DEFAULTED,),
            id="too_long",
        ),
        pytest.param(
            {"duration": "long", "type": STORED_TONE},
            PLAY_STORED.params,
            (DEFAULTED,),
            id="unreadable",
        ),
        pytest.param({}, PLAY_DEFAULTS.params, (DEFAULTED, SOUND_PICKED), id="empty"),
        pytest.param(
            NO_SUCH_METHOD,
            PLAY_DEFAULTS.params,
            (DEFAULTED, SOUND_PICKED),
            id="refused",
        ),
    ],
)
async def test_smart_play_stored_settings(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
    stored: JsonObject | int,
    params: JsonObject,
    logged: tuple[str, ...],
) -> None:
    """Test the settings a bare turn on takes from what the hub stores.

    A volume or a duration the hub does not tell, or could not store, gives
    way to the default, the normal volume for 300 s, which is logged. A sound
    the hub does not list is not sent, which is logged too: the hub then
    plays the one it picks.
    """
    caplog.set_level(logging.DEBUG, logger=siren.__name__)
    fake_device.set("get_alarm_configure", stored)
    await setup_integration(hass, mock_config_entry)

    await _switch(hass, SERVICE_TURN_ON, SMART_SIREN)

    assert _orders(fake_device) == [FakeCall("play_alarm", params)]
    assert [
        message for message in (DEFAULTED, SOUND_PICKED) if message in caplog.text
    ] == [*logged]


@pytest.mark.parametrize("fixture_name", [LEGACY_HUB])
@pytest.mark.usefixtures("init_integration")
async def test_smart_play_without_settings(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test a hub of older firmware, which neither stores nor lists sounds.

    Its siren plays the defaults, takes a duration and a volume, and never
    sends a sound.
    """
    await _switch(hass, SERVICE_TURN_ON, LEGACY_SIREN)
    await _switch(
        hass,
        SERVICE_TURN_ON,
        LEGACY_SIREN,
        **{
            SirenServiceArgument.TONE: "Alarm 1",
            SirenServiceArgument.VOLUME_LEVEL: 0.3,
            SirenServiceArgument.DURATION: 20,
        },
    )

    assert _orders(fake_device) == [
        PLAY_DEFAULTS,
        FakeCall("play_alarm", {"alarm_volume": "low", "alarm_duration": 20}),
    ]


@pytest.mark.parametrize("fixture_name", [LEGACY_HUB])
async def test_smart_play_stored_without_sounds(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a hub that stores its settings but lists no sounds.

    Its stored volume and duration are sent, its stored sound is not, since
    the hub tells no sound it takes, and nothing is logged about the sound.
    """
    caplog.set_level(logging.DEBUG, logger=siren.__name__)
    fake_device.set(
        "get_alarm_configure", {"duration": 20, "type": "Alarm 1", "volume": "low"}
    )
    await setup_integration(hass, mock_config_entry)

    await _switch(hass, SERVICE_TURN_ON, LEGACY_SIREN)

    assert _orders(fake_device) == [
        FakeCall("play_alarm", {"alarm_volume": "low", "alarm_duration": 20})
    ]
    assert "siren sound" not in caplog.text


@pytest.mark.parametrize("fixture_name", [SMART_HUB, KH_HUB])
async def test_smart_stop(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a turn off stops the alarm, reads the hub and plans no read."""
    await setup_integration(hass, mock_config_entry)
    (entity_id,) = hass.states.async_entity_ids(SIREN_DOMAIN)
    await _switch(hass, SERVICE_TURN_ON, entity_id)
    reads = _reads(fake_device, "get_device_info")

    await _switch(hass, SERVICE_TURN_OFF, entity_id)

    assert _orders(fake_device) == [PLAY_STORED, STOP_ALARM]
    assert _reads(fake_device, "get_device_info") > reads
    assert not _planned(hass, entity_id)


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "duration", "bounds"),
    [
        pytest.param(
            SMART_HUB, SMART_SIREN, 601, {"min": "0", "max": "600"}, id="smart"
        ),
        pytest.param(HUB_FIXTURE, HUB_SIREN, 0, {"min": "1", "max": "6000"}, id="zero"),
        pytest.param(
            HUB_FIXTURE, HUB_SIREN, 6001, {"min": "1", "max": "6000"}, id="too_long"
        ),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_duration_out_of_range(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    entity_id: str,
    duration: int,
    bounds: dict[str, str],
) -> None:
    """Test that a duration the siren does not take is refused, nothing sent."""
    with pytest.raises(ServiceValidationError) as raised:
        await _switch(
            hass,
            SERVICE_TURN_ON,
            entity_id,
            **{SirenServiceArgument.DURATION: duration},
        )

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "siren_duration_range"
    assert raised.value.translation_placeholders == bounds
    assert _orders(fake_device) == []


@pytest.mark.parametrize(
    ("fixture_name", "entity_id"),
    [(SMART_HUB, SMART_SIREN), (HUB_FIXTURE, HUB_SIREN)],
)
@pytest.mark.usefixtures("init_integration")
async def test_tone_not_listed(
    hass: HomeAssistant, fake_device: FakeDevice, entity_id: str
) -> None:
    """Test that a sound the device does not list is refused, nothing sent."""
    with pytest.raises(ServiceValidationError) as raised:
        await _switch(
            hass, SERVICE_TURN_ON, entity_id, **{SirenServiceArgument.TONE: "Unknown"}
        )

    assert raised.value.translation_key == "invalid_tone"
    assert _orders(fake_device) == []


@pytest.mark.parametrize(
    ("fixture_name", "entity_id"),
    [(SMART_HUB, SMART_SIREN), (HUB_FIXTURE, HUB_SIREN)],
)
@pytest.mark.usefixtures("init_integration")
async def test_volume_out_of_range(
    hass: HomeAssistant, fake_device: FakeDevice, entity_id: str
) -> None:
    """Test that a volume level above 1 is refused by the action, nothing sent."""
    with pytest.raises(probatio.Invalid):
        await _switch(
            hass,
            SERVICE_TURN_ON,
            entity_id,
            **{SirenServiceArgument.VOLUME_LEVEL: 1.5},
        )

    assert _orders(fake_device) == []


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "method"),
    [
        (SMART_HUB, SMART_SIREN, "play_alarm"),
        (HUB_FIXTURE, HUB_SIREN, "setSirenConfig"),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_tone_refused_by_device(
    hass: HomeAssistant, fake_device: FakeDevice, entity_id: str, method: str
) -> None:
    """Test that a sound listed but refused by the device is reported as unknown.

    The siren does not sound.
    """
    fake_device.set(method, BAD_REQUEST[fake_device.dialect])

    with pytest.raises(ServiceValidationError) as raised:
        await _switch(
            hass, SERVICE_TURN_ON, entity_id, **{SirenServiceArgument.TONE: "Alarm 3"}
        )

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "unknown_tone"
    assert raised.value.translation_placeholders == {"tone": "Alarm 3"}
    assert [call.method for call in _orders(fake_device)] == [method]


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "method", "data"),
    [
        (SMART_HUB, SMART_SIREN, "play_alarm", {}),
        (HUB_FIXTURE, HUB_SIREN, "setSirenConfig", {SirenServiceArgument.DURATION: 9}),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_values_refused_without_tone(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    entity_id: str,
    method: str,
    data: dict[str, Any],
) -> None:
    """Test that values refused without a sound given are reported as such.

    A SMART hub is sent the sound it stores, which the error does not name,
    since the user did not choose it.
    """
    fake_device.set(method, BAD_REQUEST[fake_device.dialect])

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, entity_id, **data)

    assert raised.value.translation_key == "invalid_params"
    assert raised.value.translation_placeholders == {"method": method}
    assert [call.method for call in _orders(fake_device)] == [method]


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("service", "method"),
    [(SERVICE_TURN_ON, "play_alarm"), (SERVICE_TURN_OFF, "stop_alarm")],
)
@pytest.mark.parametrize(
    ("answer", "key"),
    [
        pytest.param(SMART_FAILED, "method_refused", id="refused"),
        pytest.param(TimeoutError, "cannot_connect", id="timeout"),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_smart_failures(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    service: str,
    method: str,
    answer: Any,
    key: str,
) -> None:
    """Test that a failed play or stop is reported, translated, with no read planned."""

    def fail(_params: Any) -> int:
        """Fail the request as the case tells."""
        if isinstance(answer, int):
            return answer
        raise answer

    fake_device.set(method, fail)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, service, SMART_SIREN)

    assert raised.value.translation_key == key
    assert not _planned(hass, SMART_SIREN)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize(
    ("data", "settings"),
    [
        pytest.param(
            {SirenServiceArgument.TONE: "Alarm 1"},
            {"siren_type": "Alarm 1"},
            id="tone",
        ),
        pytest.param(
            {SirenServiceArgument.DURATION: 6000}, {"duration": 6000}, id="longest"
        ),
        pytest.param(
            {SirenServiceArgument.VOLUME_LEVEL: 0.45}, {"volume": "5"}, id="volume"
        ),
        pytest.param(
            {
                SirenServiceArgument.TONE: "Alarm 4",
                SirenServiceArgument.VOLUME_LEVEL: 1,
                SirenServiceArgument.DURATION: 1,
            },
            {"siren_type": "Alarm 4", "volume": "10", "duration": 1},
            id="all",
        ),
    ],
)
async def test_hub_parameters(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    data: dict[str, Any],
    settings: JsonObject,
) -> None:
    """Test that the parameters of a camera hub become its settings, then it sounds.

    The settings and the status travel in requests of their own, and the
    settings are read back.
    """
    await setup_integration(hass, mock_config_entry)
    _status_follows_writes(fake_device)
    reads = _reads(fake_device, "getSirenConfig")

    await _switch(hass, SERVICE_TURN_ON, HUB_SIREN, **data)

    assert _orders(fake_device) == [
        FakeCall("setSirenConfig", {"siren": settings}),
        FakeCall("setSirenStatus", {"siren": {"status": "on"}}),
    ]
    assert not [
        request
        for request in fake_device.wire
        if "setSirenConfig" in str(request) and "setSirenStatus" in str(request)
    ]
    assert _reads(fake_device, "getSirenConfig") > reads
    assert hass.states.get(HUB_SIREN).state == STATE_ON


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_volume_as_integer(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a hub that reports its volume as a number is written a number."""
    fake_device.set(
        "getSirenConfig", {"siren_type": "Alarm 2", "volume": 4, "duration": 120}
    )
    await setup_integration(hass, mock_config_entry)

    await _switch(
        hass, SERVICE_TURN_ON, HUB_SIREN, **{SirenServiceArgument.VOLUME_LEVEL: 0.3}
    )

    assert _orders(fake_device)[0] == FakeCall(
        "setSirenConfig", {"siren": {"volume": 3}}
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_settings_vocabulary(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the siren of a camera hub writes its settings as its selects and numbers do.

    The select of the sound and the numbers of the volume and the duration
    read their member at its path in the catalog, the very object the siren
    writes with, and write it back at the same path inside the module of
    the siren, through the method of the catalog. The turn on of the siren
    writes the same members through the same method and module: none spells
    them again, so that none can drift from the others.
    """
    paths = (
        catalog.SIREN_SETTING_SOUND,
        catalog.SIREN_SETTING_VOLUME,
        catalog.SIREN_SETTING_DURATION,
    )
    descriptions = [
        description
        for description in (*select.SELECTS, *number.NUMBERS)
        if description.query is catalog.HUB_SIREN_CONFIG
    ]
    await setup_integration(hass, mock_config_entry)
    _status_follows_writes(fake_device)

    await _switch(
        hass,
        SERVICE_TURN_ON,
        HUB_SIREN,
        **{
            SirenServiceArgument.TONE: "Alarm 1",
            SirenServiceArgument.VOLUME_LEVEL: 1,
            SirenServiceArgument.DURATION: 1,
        },
    )

    assert sorted(
        (description.path, description.method, description.write_path)
        for description in descriptions
    ) == sorted(
        (path, catalog.SET_SIREN_CONFIG, (*catalog.SIREN_SECTION, *path))
        for path in paths
    )
    assert all(
        any(description.path is path for path in paths) for description in descriptions
    )
    assert _orders(fake_device)[0] == FakeCall(
        catalog.SET_SIREN_CONFIG,
        catalog.nest(
            *catalog.SIREN_SECTION, value={member: ANY for (member,) in paths}
        ),
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("init_integration")
async def test_hub_volume_zero(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test that a volume of 0, below the scale of a camera hub, is refused."""
    with pytest.raises(ServiceValidationError) as raised:
        await _switch(
            hass, SERVICE_TURN_ON, HUB_SIREN, **{SirenServiceArgument.VOLUME_LEVEL: 0}
        )

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "siren_volume_zero"
    assert _orders(fake_device) == []


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(REFUSED, id="refused"),
        pytest.param(ClientConnectionError(), id="unreachable"),
    ],
)
async def test_hub_settings_failed(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
    answer: Any,
) -> None:
    """Test that a hub that fails to store the settings is not sounded."""
    await setup_integration(hass, mock_config_entry)
    if isinstance(answer, int):
        fake_device.set("setSirenConfig", answer)
    else:
        camera_wire.fail(*[answer] * 4)

    with pytest.raises(HomeAssistantError):
        await _switch(
            hass, SERVICE_TURN_ON, HUB_SIREN, **{SirenServiceArgument.DURATION: 5}
        )

    assert "setSirenStatus" not in [call.method for call in fake_device.requests()]


@given(level=st.floats(min_value=0, max_value=1, exclude_min=True))
def test_hub_volume_scale(level: float) -> None:
    """Test that every level above 0 has a step of the scale of a camera hub.

    The step is the tenth the level reaches: the level of a step lies above
    the step below.
    """
    volume = siren.hub_volume(level)

    assert 1 <= volume <= 10
    assert level <= volume / 10 + 1e-9
    assert volume == 1 or level > (volume - 1) / 10 - 1e-9


@given(step=st.integers(min_value=1, max_value=10))
def test_hub_volume_round_trip(step: int) -> None:
    """Test that the level a step of a camera hub shows gives the step back."""
    assert siren.hub_volume(step / 10) == step


@given(
    low=st.floats(min_value=0, max_value=1, exclude_min=True),
    high=st.floats(min_value=0, max_value=1, exclude_min=True),
)
def test_hub_volume_monotonic(low: float, high: float) -> None:
    """Test that a louder level never gives a quieter step."""
    low, high = sorted((low, high))

    assert siren.hub_volume(low) <= siren.hub_volume(high)


@pytest.mark.parametrize("level", [1.5, 1e-12])
def test_hub_volume_bounds(level: float) -> None:
    """Test that a level beyond the scale gives its nearest end."""
    assert siren.hub_volume(level) == (10 if level > 1 else 1)


@given(
    stored=st.one_of(
        st.dictionaries(
            st.sampled_from(["volume", "duration", "type"]),
            st.one_of(
                st.none(),
                st.booleans(),
                st.integers(),
                st.floats(),
                st.text(),
                st.sampled_from([*TapoKasaAlarmVolume, "loud", *SOUNDS, "Siren 9"]),
                st.lists(st.text(), max_size=2),
            ),
        ),
        st.none(),
        st.integers(),
        st.text(),
    ),
    tones=st.lists(st.one_of(st.sampled_from(SOUNDS), st.integers())),
)
def test_stored_settings_usable(stored: object, tones: list[int | str]) -> None:
    """Test that the settings read from a SMART hub are ones it could store.

    A sound is one of those the hub lists, a volume is one the hub names,
    and a duration lies within the range the hub takes; anything else is
    told as missing.
    """
    tone, volume, duration = siren.stored_settings(_stored(stored), tones)

    assert tone is None or (isinstance(tone, str) and tone in tones)
    assert volume is None or volume in TapoKasaAlarmVolume
    assert duration is None or (
        catalog.ALARM_MIN_DURATION <= duration <= catalog.ALARM_MAX_DURATION
    )


@given(
    tone=st.sampled_from(SOUNDS),
    volume=st.sampled_from(TapoKasaAlarmVolume),
    duration=st.integers(
        min_value=catalog.ALARM_MIN_DURATION, max_value=catalog.ALARM_MAX_DURATION
    ),
    text=st.booleans(),
)
def test_stored_settings_kept(
    tone: str, volume: TapoKasaAlarmVolume, duration: int, text: bool
) -> None:
    """Test that settings a SMART hub could store are read back unchanged."""
    assert siren.stored_settings(
        _stored(
            {
                "type": tone,
                "volume": str(volume),
                "duration": str(duration) if text else duration,
            }
        ),
        SOUNDS,
    ) == (tone, volume, duration)


def test_stored_settings_paths() -> None:
    """Test that the settings a SMART siren plays are set at the paths of the catalog.

    The selects of the sound and of the volume and the number of the
    duration set the members the siren reads to play its stored settings:
    each takes its path from the catalog, the very object the siren reads
    with, rather than spelling the member again, so that none can drift
    from the others.
    """
    expected = {
        "siren_sound": catalog.ALARM_SETTING_SOUND,
        "siren_volume": catalog.ALARM_SETTING_VOLUME,
        "siren_duration": catalog.ALARM_SETTING_DURATION,
    }
    paths = {
        description.key: description.path
        for description in (*select.SELECTS, *number.NUMBERS)
        if description.query is catalog.SMART_ALARM_CONFIG
    }

    assert paths == expected
    assert all(paths[key] is path for key, path in expected.items())


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm(hass: HomeAssistant, fake_device: FakeDevice) -> None:
    """Test the alarm of a camera that does not report it, sounded by hand.

    The camera is read again after each order.
    """
    state = hass.states.get(CAMERA_SIREN)
    assert state.state == STATE_UNKNOWN
    assert state.attributes[ATTR_ASSUMED_STATE] is True

    for service in (SERVICE_TURN_ON, SERVICE_TURN_OFF):
        reads = _reads(fake_device, "getAlertConfig")
        await _switch(hass, service, CAMERA_SIREN)
        assert _reads(fake_device, "getAlertConfig") > reads

    assert fake_device.writes() == [MANUAL_START, MANUAL_STOP]
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN


def _assumed_end(hass: HomeAssistant) -> object:
    """Return the end the siren of the default camera planned for a timed alarm."""
    return hass.data[DATA_COMPONENT].get_entity(CAMERA_SIREN)._assumed_end


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_for_its_duration(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fake_device: FakeDevice
) -> None:
    """Test a manual alarm the camera answers with the seconds it sounds.

    The siren shows on, as an assumed state, until the seconds and a margin
    have passed, refreshes in between included, then off; a start answered
    without the seconds shows an unknown state again.
    """
    fake_device.set("do", {"timer": TIMER})

    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    state = hass.states.get(CAMERA_SIREN)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_ASSUMED_STATE] is True

    await advance(hass, freezer, timedelta(seconds=TIMER))
    assert hass.states.get(CAMERA_SIREN).state == STATE_ON

    await advance(hass, freezer, timedelta(seconds=1))
    state = hass.states.get(CAMERA_SIREN)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_ASSUMED_STATE] is True
    assert _assumed_end(hass) is None

    fake_device.set("do", {})
    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN
    assert fake_device.writes() == [MANUAL_START, MANUAL_START]


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_stopped_before_its_end(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fake_device: FakeDevice
) -> None:
    """Test a timed manual alarm stopped by hand before its seconds have passed.

    The stop shows the siren off and drops the end planned, so a start
    that follows is not cut short by it.
    """
    fake_device.set("do", {"timer": TIMER})
    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)

    await _switch(hass, SERVICE_TURN_OFF, CAMERA_SIREN)
    assert hass.states.get(CAMERA_SIREN).state == STATE_OFF
    assert _assumed_end(hass) is None

    await advance(hass, freezer, timedelta(seconds=TIMER - 10))
    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    await advance(hass, freezer, timedelta(seconds=11))
    assert hass.states.get(CAMERA_SIREN).state == STATE_ON

    await advance(hass, freezer, timedelta(seconds=TIMER))
    assert hass.states.get(CAMERA_SIREN).state == STATE_OFF
    assert fake_device.writes() == [MANUAL_START, MANUAL_STOP, MANUAL_START]


@pytest.mark.parametrize(
    "timer",
    [
        pytest.param(0, id="zero"),
        pytest.param(6001, id="too_long"),
        pytest.param(str(TIMER), id="text"),
        pytest.param(True, id="boolean"),
        pytest.param(30.5, id="fraction"),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_without_usable_duration(
    hass: HomeAssistant, fake_device: FakeDevice, timer: object
) -> None:
    """Test that a manual alarm answered with seconds out of use shows no state."""
    fake_device.set("do", {"timer": timer})

    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)

    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN
    assert _assumed_end(hass) is None


async def test_manual_alarm_end_dropped_with_the_entity(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the end planned for a timed manual alarm goes with the siren."""
    fake_device.set("do", {"timer": TIMER})
    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    siren_entity = hass.data[DATA_COMPONENT].get_entity(CAMERA_SIREN)
    assert siren_entity._assumed_end is not None

    assert await hass.config_entries.async_unload(init_integration.entry_id)
    await advance(hass, freezer, timedelta(seconds=TIMER + 1))

    assert siren_entity._assumed_end is None
    assert siren_entity.is_on is True


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_other_form(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test a camera that takes the other form of the manual alarm.

    The form it refused is not sent again, to start or to stop the alarm.
    """
    fake_device.set("do", _refuse_forms("manual_alarm"))

    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    await _switch(hass, SERVICE_TURN_OFF, CAMERA_SIREN)
    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)

    assert fake_device.writes() == [MANUAL_START, MSG_START, MSG_STOP, MSG_START]


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_refused(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test that a camera that refuses the manual alarm is switched by its status."""
    fake_device.set("do", UNSUPPORTED)
    fake_device.set("setSirenStatus", {})
    reads = _reads(fake_device, "getAlertConfig")

    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    await _switch(hass, SERVICE_TURN_OFF, CAMERA_SIREN)

    assert _reads(fake_device, "getAlertConfig") > reads
    assert fake_device.writes() == [MANUAL_START, MSG_START, STATUS_ON, STATUS_OFF]


@pytest.mark.usefixtures("init_integration")
async def test_preview_as_last_resort(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test the order of the attempts down to the preview of the alarm sound.

    Each order refused as unsupported is left out of the next presses.
    """
    fake_device.set("do", UNSUPPORTED)
    fake_device.set("setSirenStatus", REFUSED)
    fake_device.set("testUsrDefAudio", {})

    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    await _switch(hass, SERVICE_TURN_OFF, CAMERA_SIREN)

    assert fake_device.writes() == [
        MANUAL_START,
        MSG_START,
        STATUS_ON,
        PREVIEW_START,
        PREVIEW_STOP,
    ]


@pytest.mark.parametrize(
    ("alert", "sound"),
    [
        pytest.param({"alarm_type": "7"}, "7", id="listed"),
        pytest.param({"alarm_type": 12}, "12", id="number"),
        pytest.param({"alarm_type": "siren"}, "0", id="named"),
        pytest.param({}, "0", id="untold"),
    ],
)
async def test_preview_sound(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    alert: JsonObject,
    sound: str,
) -> None:
    """Test that the preview plays the sound the camera stores, the first if none."""

    def alert_config(params: JsonObject) -> Any:
        """Answer the alarm section with the sound of the case."""
        section = {"enabled": "off", "alarm_mode": ["sound"], **alert}
        result: JsonObject = {"msg_alarm": {"chn1_msg_alarm_info": section}}
        if "capability" in params["msg_alarm"]["name"]:
            result["msg_alarm"]["capability"] = {}
        return result

    fake_device.set("getAlertConfig", alert_config)
    fake_device.set("do", UNSUPPORTED)
    fake_device.set("setSirenStatus", UNSUPPORTED)
    fake_device.set("testUsrDefAudio", {})
    await setup_integration(hass, mock_config_entry)

    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)

    assert fake_device.requests("testUsrDefAudio") == [
        FakeCall(
            "testUsrDefAudio",
            {"msg_alarm": {"test_usr_def_audio": {"force": "1", "id": sound}}},
        )
    ]


@pytest.mark.usefixtures("init_integration")
async def test_every_order_refused(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test a camera that refuses every order as unsupported.

    The first refusal is reported; from then on no order is sent, until the
    camera runs another firmware.
    """
    fake_device.set("do", UNSUPPORTED)
    fake_device.set("setSirenStatus", REFUSED)
    fake_device.set("testUsrDefAudio", UNSUPPORTED)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    assert raised.value.translation_key == "unsupported_setting"
    assert len(fake_device.writes()) == 4

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_OFF, CAMERA_SIREN)
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "unsupported_setting"
    assert len(fake_device.writes()) == 4


async def test_orders_tried_again_on_new_firmware(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the orders a camera refused are tried again on a new firmware."""
    fake_device.set("do", _refuse_forms("manual_alarm"))
    await setup_integration(hass, mock_config_entry)
    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    upgraded = deepcopy(fake_device.responses["getDeviceInfo"])
    assert isinstance(upgraded, dict)
    upgraded["device_info"]["basic_info"]["sw_version"] = "1.0.12 Build 240301 Rel.1n"
    fake_device.set("getDeviceInfo", upgraded)
    await advance(hass, freezer)

    await _switch(hass, SERVICE_TURN_OFF, CAMERA_SIREN)

    assert fake_device.writes() == [MANUAL_START, MSG_START, MANUAL_STOP, MSG_STOP]


@pytest.mark.parametrize(
    ("code", "key", "placeholders"),
    [
        pytest.param(PRIVACY_MODE, "privacy_mode_on", {}, id="privacy_mode"),
        pytest.param(
            -40000, "method_refused", {"method": "do", "code": "-40000"}, id="other"
        ),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_orders_refused_for_now(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    code: int,
    key: str,
    placeholders: dict[str, str],
) -> None:
    """Test orders refused for a reason of the moment.

    The first refusal is reported, translated by its reason when its code
    tells one, and every order is tried again at the next press.
    """
    fake_device.set("do", code)
    fake_device.set("setSirenStatus", code)
    fake_device.set("testUsrDefAudio", code)

    for _ in range(2):
        with pytest.raises(HomeAssistantError) as raised:
            await _switch(hass, SERVICE_TURN_OFF, CAMERA_SIREN)
        assert raised.value.translation_domain == DOMAIN
        assert raised.value.translation_key == key
        assert raised.value.translation_placeholders == placeholders

    assert fake_device.writes() == [MANUAL_STOP, MSG_STOP, STATUS_OFF, PREVIEW_STOP] * 2
    assert not flow_sources(hass)


@pytest.mark.usefixtures("init_integration")
async def test_order_not_completed(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test that an order the camera did not complete in time is not sent another way.

    The camera failed at that moment, which says nothing about the other
    orders.
    """
    fake_device.set("do", DEVICE_TIMEOUT)
    fake_device.set("setSirenStatus", {})

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)

    assert raised.value.translation_key == "child_failure"
    assert fake_device.writes() == [MANUAL_START]

    fake_device.set("do", {})
    await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    assert fake_device.writes() == [MANUAL_START, MANUAL_START]


@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_answered_with_refused_credentials(
    hass: HomeAssistant, fake_device: FakeDevice
) -> None:
    """Test that a manual alarm answered with refused credentials is not sent again.

    Only a plain refusal of the manual alarm leads to the next order: any
    other failure is raised as it is, and starts the reauthentication.
    """
    fake_device.set("do", REFUSED_CREDENTIALS)
    fake_device.set("setSirenStatus", {})

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    await hass.async_block_till_done()

    assert raised.value.translation_key == "invalid_auth"
    assert flow_sources(hass) == [SOURCE_REAUTH]
    assert fake_device.writes() == [MANUAL_START]


@pytest.mark.parametrize(
    "refused",
    [
        pytest.param(("manual_alarm",), id="first_form"),
        pytest.param(("manual_alarm", "manual_msg_alarm"), id="both_forms"),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_manual_alarm_refused_then_unreachable(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
    refused: tuple[str, ...],
) -> None:
    """Test a camera that refuses an order, then stops answering."""
    fake_device.set("do", _refuse_forms(*refused))
    fake_device.set("setSirenStatus", {})
    camera_wire.fail(*[None] * len(refused), *[ClientConnectionError()] * 4)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)

    assert raised.value.translation_key == "cannot_connect"
    assert fake_device.writes() == [MANUAL_START, MSG_START][: len(refused)]


@pytest.mark.usefixtures("init_integration")
async def test_preview_unreachable(
    hass: HomeAssistant, fake_device: FakeDevice, camera_wire: PassthroughWire
) -> None:
    """Test a camera that stops answering when the preview is its last resort."""
    fake_device.set("do", UNSUPPORTED)
    fake_device.set("setSirenStatus", UNSUPPORTED)
    fake_device.set("testUsrDefAudio", {})
    camera_wire.fail(None, None, None, *[ClientConnectionError()] * 4)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)

    assert raised.value.translation_key == "cannot_connect"
    assert fake_device.requests("testUsrDefAudio") == []


async def test_manual_alarm_refused_then_session_dropped(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
) -> None:
    """Test a camera that refuses the manual alarm, then drops the session.

    The alarm the siren falls back to is refused for a session the device no
    longer knows, which it ran nothing for, so it is sent again once on a new
    session: the login of that session finds the credentials refused, and
    the write asks for them at once.
    """

    def refuse(_payload: JsonObject) -> int:
        """Refuse the manual alarm, drop the session and any login from now on."""
        camera_wire.username = "other"
        camera_wire.expire()
        return UNSUPPORTED

    fake_device.set("do", refuse)
    fake_device.set("setSirenStatus", {})
    logins = len(camera_wire.logins)

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    await hass.async_block_till_done()

    assert raised.value.translation_key == "invalid_auth"
    assert len(camera_wire.logins) == logins + 1
    assert flow_sources(hass) == [SOURCE_REAUTH]
    assert fake_device.writes() == [MANUAL_START]


async def test_manual_alarm_with_refused_credentials(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
) -> None:
    """Test that a manual alarm the device no longer lets in asks for credentials."""
    camera_wire.username = "other"
    camera_wire.expire()
    # A refresh that failed leaves no session, so the alarm opens one.
    init_integration.runtime_data.device.protocol.reset()

    with pytest.raises(HomeAssistantError) as raised:
        await _switch(hass, SERVICE_TURN_ON, CAMERA_SIREN)
    await hass.async_block_till_done()

    assert raised.value.translation_key == "invalid_auth"
    assert flow_sources(hass) == [SOURCE_REAUTH]
    assert not fake_device.writes()


@pytest.fixture(name="slow_hub")
def slow_hub_fixture(fake_device: FakeDevice) -> None:
    """Leave the sub-GHz sensor out of the child list of the hub.

    A hub that relays for sub-GHz devices is read every few seconds, which
    would read its siren before the read an alarm plans.
    """
    fake_device._edit(
        CHILD_LIST[fake_device.dialect],
        catalog.CHILD_LIST_KEY,
        lambda entries: [
            entry for entry in entries if entry["device_id"] != HUB_SENSOR_ID
        ],
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("slow_hub")
async def test_read_again_when_alarm_ends(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the device is read again once its siren stops by itself.

    The read comes one second after the time the siren still sounds, so that
    the device has stopped it.
    """
    fake_device.set("getSirenStatus", SOUNDING)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(HUB_SIREN).state == STATE_ON
    reads = _reads(fake_device)

    fake_device.set("getSirenStatus", SILENT)
    await advance(hass, freezer, timedelta(seconds=5))
    assert _reads(fake_device) == reads
    assert hass.states.get(HUB_SIREN).state == STATE_ON

    await advance(hass, freezer, timedelta(seconds=1))
    assert _reads(fake_device) == reads + 1
    assert hass.states.get(HUB_SIREN).state == STATE_OFF

    # A silent siren plans no read.
    await advance(hass, freezer, timedelta(seconds=6))
    assert _reads(fake_device) == reads + 1


@pytest.mark.parametrize(
    ("fixture_name", "child_id", "entity_id"),
    [
        pytest.param(HUB_FIXTURE, None, HUB_SIREN, id="hub"),
        pytest.param(HUB_FIXTURE, HUB_CAMERA_ID, CHILD_SIREN, id="hub_camera"),
    ],
)
@pytest.mark.usefixtures("slow_hub")
async def test_read_again_when_sounded_alarm_ends(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    child_id: str | None,
    entity_id: str,
) -> None:
    """Test that a siren sounded after the setup is read again when it stops.

    The latest read decides: the end planned after the write replaces none
    planned before, and a later read that still finds the siren sounding
    plans the end again from the time it reports.
    """
    device = fake_device.children[child_id] if child_id else fake_device
    await setup_integration(hass, mock_config_entry)
    device.set("getSirenStatus", {"status": "on", "time_left": 10})
    device.set("setSirenStatus", {})

    await _switch(hass, SERVICE_TURN_ON, entity_id)
    assert hass.states.get(entity_id).state == STATE_ON
    reads = _reads(device)

    device.set("getSirenStatus", {"status": "on", "time_left": 2})
    runtime_data = mock_config_entry.runtime_data
    await runtime_data.coordinators[
        child_id or runtime_data.device.info.device_id
    ].async_refresh()
    assert _reads(device) == reads + 1

    device.set("getSirenStatus", SILENT)
    await advance(hass, freezer, timedelta(seconds=3))
    assert _reads(device) == reads + 2
    assert hass.states.get(entity_id).state == STATE_OFF

    # The end first planned, eleven seconds after the write, is gone.
    await advance(hass, freezer, timedelta(seconds=8))
    assert _reads(device) == reads + 2


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize(
    "status",
    [
        pytest.param({"status": "on", "time_left": 0}, id="zero"),
        pytest.param({"status": "on", "time_left": "5"}, id="text"),
        pytest.param({"status": "on", "time_left": True}, id="boolean"),
        pytest.param({"status": "on"}, id="absent"),
    ],
)
@pytest.mark.usefixtures("slow_hub")
async def test_alarm_without_end(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    status: JsonObject,
) -> None:
    """Test that a siren that does not tell when it stops plans no read."""
    fake_device.set("getSirenStatus", status)
    await setup_integration(hass, mock_config_entry)
    reads = _reads(fake_device)

    await advance(hass, freezer, timedelta(seconds=6))

    assert _reads(fake_device) == reads
    assert hass.states.get(HUB_SIREN).state == STATE_ON


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_paired_camera_status_without_time_left(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test the siren of a paired camera whose status tells no time left.

    The status alone tells whether the siren sounds, and no read is planned
    for an end the camera does not tell.
    """
    child = fake_device.children[HUB_CAMERA_ID]
    await setup_integration(hass, mock_config_entry)
    state = hass.states.get(CHILD_SIREN)
    assert state.state == STATE_OFF
    assert state.attributes.get(ATTR_ASSUMED_STATE) is None

    child.set("getSirenStatus", {"status": "on"})
    await mock_config_entry.runtime_data.coordinators[HUB_CAMERA_ID].async_refresh()

    assert hass.states.get(CHILD_SIREN).state == STATE_ON
    assert not _planned(hass, CHILD_SIREN)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("slow_hub")
async def test_no_read_planned_after_failed_refresh(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
) -> None:
    """Test that a refresh that fails cancels the read planned for the end."""
    fake_device.set("getSirenStatus", SOUNDING)
    await setup_integration(hass, mock_config_entry)
    reads = _reads(fake_device)

    # A single failed refresh keeps the readings: the next one in a row makes
    # the entities unavailable.
    camera_wire.fail(*[ClientConnectionError()] * (2 * ATTEMPTS))
    hub = mock_config_entry.runtime_data.coordinators[
        mock_config_entry.runtime_data.device.info.device_id
    ]
    await hub.async_refresh()
    await hub.async_refresh()
    assert hass.states.get(HUB_SIREN).state == STATE_UNAVAILABLE

    await advance(hass, freezer, timedelta(seconds=6))
    assert _reads(fake_device) == reads


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_no_read_after_unload(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the read planned for the end of an alarm goes with the entity."""
    fake_device.set("getSirenStatus", SOUNDING)
    await setup_integration(hass, mock_config_entry)
    reads = _reads(fake_device)

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await advance(hass, freezer, timedelta(seconds=6))

    assert _reads(fake_device) == reads


async def test_alarm_settings_sources(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera whose alarm settings answer only through the basic read.

    The siren follows that read: it keeps the settings last read while the
    camera refuses it too, and is unavailable once the read is given up.
    """
    alert = fake_device.responses["getAlertConfig"]
    last = fake_device.responses["getLastAlarmInfo"]
    basic = {"refused": False}

    def alert_config(params: JsonObject) -> Any:
        """Refuse the read with ranges, and the basic one once told to."""
        if basic["refused"] or "capability" in params["msg_alarm"]["name"]:
            return REFUSED
        assert callable(alert)
        return alert(params)

    def last_alarm(params: JsonObject) -> Any:
        """Refuse the alarm settings of older firmware, answer the rest."""
        assert callable(last)
        return REFUSED if "msg_alarm" in params else last(params)

    fake_device.set("getAlertConfig", alert_config)
    fake_device.set("getLastAlarmInfo", last_alarm)
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN

    basic["refused"] = True
    await advance(hass, freezer)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN
    await give_up(
        hass,
        freezer,
        mock_config_entry.runtime_data.device,
        catalog.ALERT_CONFIG_BASIC,
    )
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNAVAILABLE

    basic["refused"] = False
    await advance(hass, freezer, GIVEN_UP_RETRY)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_device_does_not_answer(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera_wire: PassthroughWire
) -> None:
    """Test that a siren follows a device that stops answering, then answers."""
    # A single failed refresh keeps the readings: the next one in a row makes
    # the entities unavailable.
    camera_wire.fail(*[ClientConnectionError()] * (2 * ATTEMPTS))
    await advance(hass, freezer)
    await advance(hass, freezer)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNAVAILABLE

    await advance(hass, freezer)
    assert hass.states.get(CAMERA_SIREN).state == STATE_UNKNOWN
