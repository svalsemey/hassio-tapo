"""Tests of the update platform of the Tapo / Kasa integration."""

import asyncio
from collections.abc import Callable, Generator
from copy import deepcopy
from datetime import timedelta
from functools import partial
from itertools import count
from json import dumps
import logging
from operator import methodcaller
from typing import Any, Final
from unittest.mock import patch

from custom_components.tapo_kasa import update
from custom_components.tapo_kasa.client import (
    DEFAULT_TIMEOUT,
    JsonObject,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaPriority,
    TapoKasaSnapshot,
    catalog,
)
from custom_components.tapo_kasa.client.models import LABEL_LENGTH
from custom_components.tapo_kasa.const import (
    DOMAIN,
    EVENT_PAGE_SIZE,
    HUB_UPDATE_INTERVAL,
    UPDATE_INTERVAL,
)
from custom_components.tapo_kasa.entity import integer
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given, strategies as st
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from pytest_homeassistant.typing import WebSocketGenerator
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.homeassistant import (
    DOMAIN as HOMEASSISTANT_DOMAIN,
    SERVICE_UPDATE_ENTITY,
)
from homeassistant.components.update import (
    ATTR_AUTO_UPDATE,
    ATTR_IN_PROGRESS,
    ATTR_INSTALLED_VERSION,
    ATTR_LATEST_VERSION,
    ATTR_RELEASE_SUMMARY,
    ATTR_UPDATE_PERCENTAGE,
    DOMAIN as UPDATE_DOMAIN,
    SERVICE_INSTALL,
    SERVICE_SKIP,
    UpdateEntityFeature,
)
from homeassistant.components.update.const import DATA_COMPONENT
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceNotSupported
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    NO_SUCH_METHOD,
    REFUSED,
    TURNS,
    advance,
    fixtures_to_set_up,
    flow_sources,
    setup_integration,
    unlocked,
    until_held,
)
from .fake_device import (
    BAD_REQUEST,
    CHILD_LIST,
    FakeCall,
    FakeDevice,
    FakeEntry,
    FakeResult,
    smart_download,
    smart_offer,
)
from .platform_layers import assert_state_follows_device

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Firmware entity of the default camera, of the camera paired with the hub,
# of the hub and of the chime.
CAMERA_ENTITY: Final = "update.living_room_camera_firmware"
HUB_CAMERA_ENTITY: Final = "update.garden_camera_firmware"
HUB_ENTITY: Final = "update.hallway_hub_firmware"
CHIME_ENTITY: Final = "update.hallway_chime_firmware"

# Firmware the default camera runs, and the one offered to it in the tests.
INSTALLED: Final = "1.0.11 Build 231019 Rel.42741n"
OFFERED: Final = "1.0.12 Build 240301 Rel.50000n"

# Offer of a new firmware to a device of the camera dialect, with release
# notes whose line breaks are escaped as the devices write them.
OFFER: Final = {
    "cloud_config": {
        "upgrade_info": {
            "type": 1,
            "version": OFFERED,
            "release_date": "2024-03-01",
            "release_log": "Improves stability.\\nFixes minor bugs.",
        }
    }
}

# Requests a device of the camera dialect receives to check for new firmware
# and to install the firmware offered.
CHECK: Final = FakeCall(
    "checkFirmwareVersionByCloud", {"cloud_config": {"check_fw_version": "null"}}
)
INSTALL: Final = FakeCall("do", {"cloud_config": {"fw_download": "null"}})

# Time after which a chime has been asked again for the firmware it is
# offered, the longest interval of its firmware reads.
CHIME_FIRMWARE_READS: Final = timedelta(days=1)

# Fixtures of the devices that have no firmware entity: every device has one.
WITHOUT_ENTITIES: Final = frozenset[str]()

# Fixtures of a SMART hub and of one of the KH family, the firmware entity of
# the first, of a valve it pairs and of a sensor it pairs, with the
# identifier of each paired device.
SMART_HUB: Final = "hub_h100"
KH_HUB: Final = "hub_kh100"
SMART_HUB_ENTITY: Final = "update.hallway_hub_firmware"
VALVE_ENTITY: Final = "update.office_radiator_firmware"
VALVE_ID: Final = "CA3A378B34133FB9F54AEAA4179F955841EA9E57"
SENSOR_ENTITY: Final = "update.hallway_motion_firmware"
SENSOR_ID: Final = "499F30543B78E71EFBB8DF3EF846EC961FA1034F"

# Firmware the SMART hub runs, the one offered to it, and the one offered to
# the valve it pairs.
SMART_INSTALLED: Final = "1.5.10 Build 240207 Rel.175759"
SMART_OFFERED: Final = "1.5.12 Build 240801 Rel.100000"
VALVE_OFFERED: Final = "2.9.0 Build 241001 Rel.100000"

# Request that installs the firmware offered to a SMART device.
FW_DOWNLOAD: Final = FakeCall("fw_download", None)

# Error code of a SMART device that failed a request for a reason it keeps.
SMART_FAILED: Final = -1

# State of the firmware download of a SMART device that holds a firmware it
# downloaded for its automatic update, with the seconds it reports for its
# installation and for the restart that follows, and the time the device
# counts as installing it from when it is first seen holding it.
HELD: Final = smart_download(3, 100) | {
    "auto_upgrade": True,
    "upgrade_time": 20,
    "reboot_time": 40,
}
HELD_TIME: Final = timedelta(seconds=60) + update._HELD_MARGIN

# Firmware the chime runs, and a newer one offered to it.
CHIME_INSTALLED: Final = "1.1.3 Build 240520 Rel.123456"
CHIME_OFFERED: Final = "1.1.4 Build 241001 Rel.100000"

# Identity of a SMART hub for the properties of the state of its downloads.
SMART_INFO: Final = TapoKasaDeviceInfo(
    device_id="0" * 40,
    mac="00:00:00:00:00:00",
    model="H100",
    name="Test hub",
    device_type="SMART.TAPOHUB",
    kind=TapoKasaDeviceKind.HUB,
    dialect=TapoKasaDialect.SMART,
    hw_version=None,
    sw_version=SMART_INSTALLED,
)

# Text far longer than any version a device names, which the version
# offered to a device of either dialect may still carry.
LONG_TEXT: Final = "a" * 20_000

# Values a SMART device may answer for a member of the state of a download.
ANY_VALUE: Final = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False),
    st.text(max_size=8),
    st.integers().map(str),
)


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the update platform."""
    return [Platform.UPDATE]


@pytest.fixture(name="clock")
def clock_fixture(freezer: FrozenDateTimeFactory) -> Generator[None]:
    """Make each firmware installation poll at once on a clock of 30 s steps.

    Every reading of the clock by the platform moves it forward by 30 s, so
    that the grace period and the time limit of an installation pass after
    a known number of polls. The clock replaces the frozen one, hence the
    time is frozen first.
    """
    with (
        patch.object(update, "_INSTALL_POLL", 0),
        patch.object(update, "monotonic", partial(next, count(step=30))),
    ):
        yield


def _identity(device: FakeDevice, version: str) -> JsonObject:
    """Return the identity a camera answers once it runs a firmware version."""
    identity = deepcopy(device.responses["getDeviceInfo"])
    identity["device_info"]["basic_info"]["sw_version"] = version
    return identity


def _upgrade_status(*, state: str = "normal", success: bool = True) -> JsonObject:
    """Return the state a camera answers for its upgrade machinery."""
    return {
        "cloud_config": {
            "upgrade_status": {"state": state, "lastUpgradingSuccess": success}
        }
    }


async def _install(hass: HomeAssistant, entity_id: str = CAMERA_ENTITY) -> None:
    """Install the firmware offered to a device through the action."""
    await hass.services.async_call(
        UPDATE_DOMAIN, SERVICE_INSTALL, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


async def _check(hass: HomeAssistant, entity_id: str) -> None:
    """Ask for a firmware check through the update action of Home Assistant."""
    assert await async_setup_component(hass, HOMEASSISTANT_DOMAIN, {})
    await hass.services.async_call(
        HOMEASSISTANT_DOMAIN,
        SERVICE_UPDATE_ENTITY,
        {ATTR_ENTITY_ID: entity_id},
        blocking=True,
    )
    await hass.async_block_till_done()


def _check_error(
    caplog: pytest.LogCaptureFixture, entity_id: str
) -> HomeAssistantError:
    """Return the error of the firmware check of an entity Home Assistant logged.

    The update_entity action returns no error to its caller: Home Assistant
    logs it, once, as the failure of the update of the entity.
    """
    (record,) = (
        record
        for record in caplog.records
        if record.getMessage() == f"Update for {entity_id} fails"
    )
    assert record.levelno == logging.ERROR
    assert record.exc_info is not None
    assert isinstance(error := record.exc_info[1], HomeAssistantError)
    return error


def _failing(answer: int | type[Exception]) -> FakeEntry:
    """Return what a device answers to a request it fails: a code, or an error raised."""
    if isinstance(answer, int):
        return answer

    def fail(_params: Any) -> FakeResult:
        """Raise the error of the case."""
        raise answer

    return fail


async def _offer(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device: FakeDevice,
    offer: JsonObject = OFFER,
) -> None:
    """Make a camera answer a firmware offer and read it."""
    device.set("getCloudConfig", offer)
    await advance(hass, freezer)


def _smart_identity(device: FakeDevice, version: str) -> JsonObject:
    """Return the identity a SMART device answers once it runs a firmware version."""
    return device.identity | {"fw_ver": version}


def _child_version(hub: FakeDevice, device_id: str, version: str) -> None:
    """Make a SMART hub list a device it pairs with a firmware version."""
    hub._edit(
        CHILD_LIST[hub.dialect],
        catalog.CHILD_LIST_KEY,
        lambda entries: [
            entry | {"fw_ver": version} if entry["device_id"] == device_id else entry
            for entry in entries
        ],
    )


async def _read_all(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Refresh every device of an entry in turn, the devices a hub pairs included.

    A device a hub pairs over its sub-GHz radio sends its reads from its
    second refresh, and only while no other device of the hub sends its
    own: refreshed in turn, each sends them.
    """
    for coordinator in list(entry.runtime_data.coordinators.values()):
        await coordinator.async_refresh()
    await hass.async_block_till_done()


def _positions(device: FakeDevice, method: str, start: int) -> list[int]:
    """Return where a device received the requests carrying a method, from a position.

    The positions are those of the requests on the wire of the device, the
    relays to the devices it pairs included.
    """
    return [
        index
        for index, request in enumerate(device.wire[start:], start)
        if f'"{method}"' in dumps(request)
    ]


async def _smart_setup(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    device: FakeDevice,
    offer: JsonObject | None = None,
) -> None:
    """Set up a SMART hub offered a firmware, with the entities of its devices."""
    if offer is not None:
        device.set("get_latest_fw", offer)
    await setup_integration(hass, entry)
    await _read_all(hass, entry)


@pytest.mark.parametrize(
    "fixture_name", sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)
)
async def test_entities(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the firmware entity of each device and of the devices it pairs."""
    await _read_all(hass, init_integration)

    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize(
    "fixture_name", sorted(set(fixtures_to_set_up()) - WITHOUT_ENTITIES)
)
async def test_state_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that every firmware entity follows its device, and its outage."""
    await assert_state_follows_device(
        hass,
        freezer,
        init_integration,
        fake_device,
        Platform.UPDATE,
        (update.TapoKasaUpdate,),
    )


async def test_needs_offer_read(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a camera without a firmware offer read gets its entity once it answers."""
    fake_device.set("getCloudConfig", NO_SUCH_METHOD)
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(CAMERA_ENTITY) is None

    fake_device.set("getCloudConfig", OFFER)
    await advance(hass, freezer, timedelta(minutes=1))

    assert hass.states.get(CAMERA_ENTITY).state == STATE_ON


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "unique_id"),
    [
        ("camera_c225", CAMERA_ENTITY, f"{ENTRY_ID}_firmware"),
        (HUB_FIXTURE, HUB_CAMERA_ENTITY, f"{ENTRY_ID}_{HUB_CAMERA_ID}_firmware"),
        ("chime_d100c", CHIME_ENTITY, f"{ENTRY_ID}_firmware"),
    ],
)
async def test_unique_id(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    entity_id: str,
    unique_id: str,
) -> None:
    """Test the unique id of the firmware entity of a device and of a hub camera."""
    assert entity_registry.async_get(entity_id).unique_id == unique_id


async def test_offer(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Test a firmware offer with its release notes."""
    state = hass.states.get(CAMERA_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_LATEST_VERSION] == INSTALLED
    assert state.attributes[ATTR_RELEASE_SUMMARY] is None

    await _offer(hass, freezer, fake_device)

    state = hass.states.get(CAMERA_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_INSTALLED_VERSION] == INSTALLED
    assert state.attributes[ATTR_LATEST_VERSION] == OFFERED
    assert state.attributes[ATTR_RELEASE_SUMMARY] == (
        "Improves stability.\nFixes minor bugs."
    )
    assert state.attributes[ATTR_SUPPORTED_FEATURES] == (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
    )

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "update/release_notes", "entity_id": CAMERA_ENTITY}
    )
    assert (await client.receive_json())["result"] == (
        "Improves stability.\nFixes minor bugs."
    )


async def test_long_release_notes(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that long release notes are cut with an ellipsis in the summary."""
    offer = deepcopy(OFFER)
    offer["cloud_config"]["upgrade_info"]["release_log"] = "a" * 300

    await _offer(hass, freezer, fake_device, offer)

    assert hass.states.get(CAMERA_ENTITY).attributes[ATTR_RELEASE_SUMMARY] == (
        f"{'a' * 254}…"
    )


async def test_long_offer(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a firmware offered under a long version is shown cut to a bound."""
    offer = deepcopy(OFFER)
    offer["cloud_config"]["upgrade_info"]["version"] = version = (
        f"{OFFERED} {LONG_TEXT}"
    )

    await _offer(hass, freezer, fake_device, offer)

    state = hass.states.get(CAMERA_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_LATEST_VERSION] == version[:LABEL_LENGTH]


@pytest.mark.parametrize(
    ("version", "state_value"),
    [
        (OFFERED, STATE_ON),
        ("1.0.11", STATE_OFF),
        ("1.0.10 Build 240101 Rel.1n", STATE_OFF),
        ("1.0.11 Build 231020 Rel.1n", STATE_ON),
        ("1.0.11 Build 231019 Rel.50000n", STATE_OFF),
        ("beta", STATE_ON),
        pytest.param("9" * 5000, STATE_ON, id="oversized_number"),
        pytest.param(f"1.0.11 Build {'9' * 5000}", STATE_ON, id="oversized_build"),
    ],
)
async def test_version_comparison(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    version: str,
    state_value: str,
) -> None:
    """Test how an offered firmware version compares with the installed one.

    A version that does not read as numbers is compared the way Home
    Assistant compares versions, which takes a pair it cannot compare for an
    update. An offer that is not newer is shown as the installed version,
    and an offer is shown cut to the bound of the installed version.
    """
    offer = deepcopy(OFFER)
    offer["cloud_config"]["upgrade_info"]["version"] = version

    await _offer(hass, freezer, fake_device, offer)

    state = hass.states.get(CAMERA_ENTITY)
    assert state.state == state_value
    assert state.attributes[ATTR_LATEST_VERSION] == (
        version[:LABEL_LENGTH] if state_value == STATE_ON else INSTALLED
    )


@pytest.mark.usefixtures("clock")
async def test_install_not_newer(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that an offer of the installed firmware cannot be installed."""
    offer = deepcopy(OFFER)
    offer["cloud_config"]["upgrade_info"]["version"] = "1.0.11"
    await _offer(hass, freezer, fake_device, offer)

    with pytest.raises(HomeAssistantError) as raised:
        await _install(hass)

    assert raised.value.translation_key == "no_update_available"
    assert fake_device.writes() == []


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize(
    ("version", "state_value"),
    [
        ("1.3.6 Build 20241020 rel.70000", STATE_ON),
        ("1.3.6 Build 20240801 rel.70000", STATE_OFF),
        ("1.3.6 Build 240830 Rel.70000n", STATE_ON),
        ("1.3.5 Build 20241020 rel.70000", STATE_OFF),
    ],
)
async def test_hub_build_comparison(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    version: str,
    state_value: str,
) -> None:
    """Test the builds of a hub firmware, written yymmdd or yyyymmdd.

    The hub runs 1.3.6 Build 240829, with its date written yymmdd.
    """
    offer = deepcopy(OFFER)
    offer["cloud_config"]["upgrade_info"]["version"] = version

    await _offer(hass, freezer, fake_device, offer)

    assert hass.states.get(HUB_ENTITY).state == state_value


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_build_comparison_both_ways(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test that a build written yymmdd compares with one written yyyymmdd."""
    entity = hass.data[DATA_COMPONENT].get_entity(HUB_ENTITY)

    assert entity.version_is_newer(
        "1.3.6 Build 241020 Rel.70000n", "1.3.6 Build 20240829 rel.71119n"
    )
    assert not entity.version_is_newer(
        "1.3.6 Build 20240801 rel.70000", "1.3.6 Build 240829 Rel.71119n"
    )


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "auto_update"),
    [
        ("camera_c225", CAMERA_ENTITY, True),
        ("camera_c100", "update.workshop_camera_firmware", False),
    ],
)
async def test_auto_update(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_id: str,
    auto_update: bool,
) -> None:
    """Test that the automatic upgrade setting of a camera is shown."""
    assert hass.states.get(entity_id).attributes[ATTR_AUTO_UPDATE] is auto_update


async def test_skip_refused_with_auto_update(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that an offer cannot be skipped by a camera that installs it by itself."""
    await _offer(hass, freezer, fake_device)

    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call(
            UPDATE_DOMAIN, SERVICE_SKIP, {ATTR_ENTITY_ID: CAMERA_ENTITY}, blocking=True
        )

    assert raised.value.translation_key == "skip_not_supported"


async def test_progress_reported(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that an upgrade the camera reports by itself shows as in progress.

    No capture shows a state of the upgrade machinery other than idle: the
    name of the busy state is made up.
    """
    fake_device.set("getFirmwareUpdateStatus", _upgrade_status(state="downloading"))
    await advance(hass, freezer)

    state = hass.states.get(CAMERA_ENTITY)
    assert state.attributes[ATTR_IN_PROGRESS] is True
    assert state.attributes[ATTR_UPDATE_PERCENTAGE] is None


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_camera_updating(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a camera paired with a hub shows the update it reports."""
    camera = fake_device.children[HUB_CAMERA_ID]
    identity = deepcopy(camera.responses["getDeviceInfo"])
    identity["device_info"]["basic_info"]["updating"] = True
    camera.set("getDeviceInfo", identity)
    assert hass.states.get(HUB_CAMERA_ENTITY).attributes[ATTR_IN_PROGRESS] is False

    await advance(hass, freezer, timedelta(minutes=10))

    assert hass.states.get(HUB_CAMERA_ENTITY).attributes[ATTR_IN_PROGRESS] is True


async def test_unavailable(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the entity is unavailable while the device does not answer."""
    fake_device.set("getDeviceInfo", REFUSED)
    # A single failed refresh keeps the readings: the next one in a row makes
    # the entity unavailable.
    await advance(hass, freezer)
    await advance(hass, freezer)

    assert hass.states.get(CAMERA_ENTITY).state == STATE_UNAVAILABLE


@pytest.mark.usefixtures("clock")
async def test_install(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test an installation through a restart of the camera.

    The entity stays available and in progress while the camera does not
    answer. Once the camera runs the new firmware, its entry is reloaded,
    once, which reads the components of the new firmware: the firmware
    check is left to the entity of the reloaded entry, which shows the new
    version.
    """
    await _offer(hass, freezer, fake_device)
    during: list[tuple[str, Any, int]] = []
    before, after = (
        _identity(fake_device, version) for version in (INSTALLED, OFFERED)
    )

    with patch.object(
        hass.config_entries,
        "async_schedule_reload",
        wraps=hass.config_entries.async_schedule_reload,
    ) as reload:

        def upgraded(_params: Any) -> JsonObject:
            """Note the state of the entity at the first read of the new firmware."""
            if not during:
                state = hass.states.get(CAMERA_ENTITY)
                during.append(
                    (state.state, state.attributes[ATTR_IN_PROGRESS], reload.call_count)
                )
            return after

        fake_device.set("getDeviceInfo", [before, REFUSED, upgraded])

        await _install(hass)
        await hass.async_block_till_done()
        await advance(hass, freezer)

    reload.assert_called_once_with(ENTRY_ID)
    assert init_integration.state is ConfigEntryState.LOADED
    assert fake_device.writes() == [INSTALL]
    assert during == [(STATE_ON, True, 0)]
    state = hass.states.get(CAMERA_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_INSTALLED_VERSION] == OFFERED
    assert state.attributes[ATTR_IN_PROGRESS] is False


@pytest.mark.usefixtures("clock")
async def test_no_check_while_installing(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the daily firmware check is not sent during an installation.

    The camera then runs the new firmware, which schedules the reload of its
    entry, left out here: no check is sent before the reload either.
    """
    await _offer(hass, freezer, fake_device)
    before, after = (
        _identity(fake_device, version) for version in (INSTALLED, OFFERED)
    )
    reads = count()

    def check_time(_params: Any) -> JsonObject:
        """Bring the time of the first firmware check while the camera upgrades."""
        if next(reads):
            return after
        freezer.tick(timedelta(minutes=5))
        async_fire_time_changed(hass)
        return before

    fake_device.set("getDeviceInfo", check_time)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await _install(hass)
        await hass.async_block_till_done()

    reload.assert_called_once_with(ENTRY_ID)
    assert fake_device.writes() == [INSTALL]


@pytest.mark.usefixtures("clock")
async def test_check_on_demand_while_installing(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a firmware check a user asks for during an installation fails.

    The camera is not asked, neither during the installation nor once it
    runs the new firmware, which schedules the reload of its entry, left out
    here.
    """
    assert await async_setup_component(hass, HOMEASSISTANT_DOMAIN, {})
    await _offer(hass, freezer, fake_device)
    before, after = (
        _identity(fake_device, version) for version in (INSTALLED, OFFERED)
    )
    # The camera runs the same firmware for two reads, the time the check
    # asked for takes to reach the entity.
    identities = iter([before, before])
    asked: list[Any] = []

    def check_now(_params: Any) -> JsonObject:
        """Ask for a firmware check at the first read while the camera upgrades."""
        if not asked:
            asked.append(
                hass.async_create_task(
                    hass.services.async_call(
                        HOMEASSISTANT_DOMAIN,
                        SERVICE_UPDATE_ENTITY,
                        {ATTR_ENTITY_ID: CAMERA_ENTITY},
                        blocking=True,
                    )
                )
            )
        return next(identities, after)

    fake_device.set("getDeviceInfo", check_now)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await _install(hass)
        await hass.async_block_till_done()

    reload.assert_called_once_with(ENTRY_ID)
    assert _check_error(caplog, CAMERA_ENTITY).translation_key == (
        "update_check_installing"
    )
    assert fake_device.writes() == [INSTALL]


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_install_hub_camera(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the firmware of a camera paired with a hub is installed on it."""
    camera = fake_device.children[HUB_CAMERA_ID]
    installed = hass.states.get(HUB_CAMERA_ENTITY).attributes[ATTR_INSTALLED_VERSION]
    offer = deepcopy(OFFER)
    offer["cloud_config"]["upgrade_info"]["version"] = offered = (
        "1.2.10 Build 20250601 rel.50000"
    )
    camera.set("getCloudConfig", offer)
    await advance(hass, freezer, timedelta(minutes=10))
    assert hass.states.get(HUB_CAMERA_ENTITY).state == STATE_ON
    camera.set(
        "getDeviceInfo",
        [_identity(camera, version) for version in (installed, offered)],
    )
    fake_device.calls.clear()
    camera.calls.clear()

    await _install(hass, HUB_CAMERA_ENTITY)

    assert camera.writes() == [INSTALL, CHECK]
    assert fake_device.writes() == []
    assert hass.states.get(HUB_CAMERA_ENTITY).state == STATE_OFF


@pytest.mark.usefixtures("clock")
async def test_install_interrupted(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that an installation stops being followed once the entry unloads."""
    await _offer(hass, freezer, fake_device)
    identity = _identity(fake_device, INSTALLED)
    unloads: list[Any] = []

    def unload(_params: Any) -> JsonObject:
        """Unload the entry while the installation runs."""
        if not unloads:
            unloads.append(
                hass.async_create_task(
                    hass.config_entries.async_unload(init_integration.entry_id)
                )
            )
        return identity

    fake_device.set("getDeviceInfo", unload)

    with pytest.raises(HomeAssistantError) as raised:
        await _install(hass)

    assert raised.value.translation_key == "update_install_interrupted"
    assert fake_device.writes() == [INSTALL]


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize(
    ("before", "answers", "key"),
    [
        pytest.param(
            _upgrade_status(),
            # A single failed refresh keeps the readings, and still counts as
            # the camera going down.
            {"getDeviceInfo": [None, REFUSED, None]},
            "update_install_failed",
            id="restart_same_firmware",
        ),
        pytest.param(
            _upgrade_status(),
            {"getFirmwareUpdateStatus": _upgrade_status(success=False)},
            "update_install_failed",
            id="failure_reported",
        ),
        pytest.param(
            _upgrade_status(success=False),
            {"getFirmwareUpdateStatus": _upgrade_status(success=False)},
            "update_install_timeout",
            id="failure_reported_before",
        ),
        pytest.param(
            _upgrade_status(),
            {"getFirmwareUpdateStatus": _upgrade_status(state="downloading")},
            "update_install_timeout",
            id="never_ends",
        ),
    ],
)
async def test_install_fails(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    before: JsonObject,
    answers: dict[str, Any],
    key: str,
) -> None:
    """Test an installation that fails or never ends.

    A failure the camera reported before the installation says nothing
    about it.
    """
    fake_device.set("getFirmwareUpdateStatus", before)
    await _offer(hass, freezer, fake_device)
    identity = _identity(fake_device, INSTALLED)
    for method, answer in answers.items():
        fake_device.set(
            method,
            [identity if item is None else item for item in answer]
            if isinstance(answer, list)
            else answer,
        )

    with pytest.raises(HomeAssistantError) as raised:
        await _install(hass)

    assert raised.value.translation_key == key
    if key == "update_install_timeout":
        assert raised.value.translation_placeholders == {"minutes": "30"}
    assert fake_device.writes() == [INSTALL]
    state = hass.states.get(CAMERA_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_INSTALLED_VERSION] == INSTALLED


@pytest.mark.parametrize(
    ("code", "key"),
    [(-90404, "update_low_battery"), (REFUSED, "invalid_params")],
)
async def test_install_refused(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    code: int,
    key: str,
) -> None:
    """Test an installation the camera refuses."""
    await _offer(hass, freezer, fake_device)
    fake_device.set("do", code)

    with pytest.raises(HomeAssistantError) as raised:
        await _install(hass)

    assert raised.value.translation_key == key
    assert fake_device.requests("do") == [INSTALL]
    state = hass.states.get(CAMERA_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_IN_PROGRESS] is False


async def test_install_credentials_refused(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that refused credentials during an installation start a reauthentication."""
    await _offer(hass, freezer, fake_device)
    fake_device.set("do", -1501)

    with pytest.raises(HomeAssistantError) as raised:
        await _install(hass)

    assert raised.value.translation_key == "invalid_auth"
    assert flow_sources(hass) == [SOURCE_REAUTH]


async def test_daily_check(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the camera checks for new firmware after the start, then daily."""
    assert fake_device.requests(CHECK.method) == []

    def checked(_params: Any) -> JsonObject:
        """Accept the check and keep the firmware it found."""
        fake_device.set("getCloudConfig", OFFER)
        return {}

    fake_device.set(CHECK.method, checked)
    await advance(hass, freezer, timedelta(minutes=5))

    assert fake_device.requests(CHECK.method) == [CHECK]
    assert hass.states.get(CAMERA_ENTITY).state == STATE_ON

    await advance(hass, freezer, timedelta(hours=24))

    assert fake_device.requests(CHECK.method) == [CHECK, CHECK]


async def test_daily_check_refused(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a camera kept off the internet refusing the check is no error."""
    caplog.set_level(logging.DEBUG, logger=update.__name__)
    fake_device.set(CHECK.method, REFUSED)

    await advance(hass, freezer, timedelta(minutes=5))

    assert fake_device.requests(CHECK.method) == [CHECK]
    assert "Firmware check of Living room camera refused" in caplog.text
    assert hass.states.get(CAMERA_ENTITY).state == STATE_OFF


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_daily_check_offline_camera(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a camera the hub cannot reach is not asked to check for firmware."""
    children = deepcopy(fake_device.responses["getChildDeviceList"])
    for child in children["child_device_list"]:
        child["online"] = False
    fake_device.set("getChildDeviceList", children)
    # The hub reports its camera out of reach before the check is due.
    await advance(hass, freezer)

    await advance(hass, freezer, timedelta(minutes=5) - UPDATE_INTERVAL)

    assert fake_device.requests(CHECK.method) == [CHECK]
    assert fake_device.children[HUB_CAMERA_ID].requests(CHECK.method) == []


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_daily_check_named_after_the_device(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a planned check runs as a task of the entry named after the device.

    Home Assistant logs the name of a task that does not end in time, so the
    name of the check of a camera a hub pairs holds the name of the camera
    and never its identifier.
    """
    with patch.object(
        ConfigEntry,
        "async_create_background_task",
        autospec=True,
        side_effect=ConfigEntry.async_create_background_task,
    ) as create_task:
        await advance(hass, freezer, timedelta(minutes=5))

    names = [
        call.kwargs["name"] if "name" in call.kwargs else call.args[3]
        for call in create_task.call_args_list
        if call.args[0] is init_integration
    ]
    assert {
        f"{DOMAIN} firmware check of Hallway hub",
        f"{DOMAIN} firmware check of Garden camera",
    } <= set(names)
    assert not [name for name in names if HUB_CAMERA_ID in name]
    assert fake_device.children[HUB_CAMERA_ID].requests(CHECK.method) == [CHECK]


async def test_daily_check_disabled(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that a disabled firmware entity sends no firmware check."""
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        UPDATE_DOMAIN,
        DOMAIN,
        f"{ENTRY_ID}_firmware",
        config_entry=mock_config_entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    await advance(hass, freezer, timedelta(minutes=5))

    assert fake_device.requests(CHECK.method) == []


async def test_daily_check_unloaded(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the firmware checks stop with the entry."""
    await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()

    for interval in (timedelta(minutes=5), timedelta(hours=24)):
        await advance(hass, freezer, interval)

    assert fake_device.requests(CHECK.method) == []


async def test_check_on_demand(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that a user makes a camera check for new firmware at any time."""

    def checked(_params: Any) -> JsonObject:
        """Accept the check and keep the firmware it found."""
        fake_device.set("getCloudConfig", OFFER)
        return {}

    fake_device.set(CHECK.method, checked)

    await _check(hass, CAMERA_ENTITY)

    assert fake_device.requests(CHECK.method) == [CHECK]
    assert hass.states.get(CAMERA_ENTITY).state == STATE_ON


@pytest.mark.parametrize(
    ("answer", "key"),
    [
        pytest.param(REFUSED, "invalid_params", id="refused"),
        pytest.param(TimeoutError, "cannot_connect", id="timeout"),
    ],
)
async def test_check_on_demand_fails(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
    answer: int | type[Exception],
    key: str,
) -> None:
    """Test a firmware check a user asks for that the camera refuses or misses.

    The check fails with its reason, and the camera keeps showing no new
    firmware.
    """
    fake_device.set(CHECK.method, _failing(answer))

    await _check(hass, CAMERA_ENTITY)

    assert _check_error(caplog, CAMERA_ENTITY).translation_key == key
    assert CHECK in fake_device.requests(CHECK.method)
    assert hass.states.get(CAMERA_ENTITY).state == STATE_OFF


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize(
    ("cut", "key"),
    [
        pytest.param(
            methodcaller("offline", HUB_CAMERA_ID), "child_offline", id="out_of_reach"
        ),
        pytest.param(
            methodcaller("set", "getDeviceInfo", REFUSED),
            "cannot_connect",
            id="hub_silent",
        ),
    ],
)
async def test_check_on_demand_unreachable(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
    cut: Callable[[FakeDevice], None],
    key: str,
) -> None:
    """Test a firmware check a user asks for a camera its hub cannot reach.

    The check fails without asking the camera, whether the hub reports the
    camera out of reach or does not answer itself.
    """
    cut(fake_device)
    # A single failed read of the hub keeps its readings: the next one in a
    # row makes it silent.
    await advance(hass, freezer)
    await advance(hass, freezer)
    camera = fake_device.children[HUB_CAMERA_ID]
    camera.calls.clear()

    await _check(hass, HUB_CAMERA_ENTITY)

    assert _check_error(caplog, HUB_CAMERA_ENTITY).translation_key == key
    assert camera.requests(CHECK.method) == []


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the firmware offered to a chime and the progress of its download."""
    fake_device.set(
        "get_latest_fw",
        {
            "fw_ver": "1.1.4 Build 241001 Rel.100000",
            "need_to_upgrade": True,
            "release_date": "2024-10-01",
            "release_note": "Improves stability.",
        },
    )
    fake_device.set(
        "get_fw_download_state",
        {"download_progress": 40, "status": 1, "upgrade_time": 5, "reboot_time": 5},
    )
    await advance(hass, freezer)
    assert hass.states.get(CHIME_ENTITY).state == STATE_OFF
    await advance(hass, freezer, CHIME_FIRMWARE_READS)

    state = hass.states.get(CHIME_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_LATEST_VERSION] == "1.1.4 Build 241001 Rel.100000"
    assert state.attributes[ATTR_RELEASE_SUMMARY] == "Improves stability."
    assert state.attributes[ATTR_IN_PROGRESS] is True
    assert state.attributes[ATTR_UPDATE_PERCENTAGE] == 40
    assert state.attributes[ATTR_SUPPORTED_FEATURES] == (
        UpdateEntityFeature.PROGRESS | UpdateEntityFeature.RELEASE_NOTES
    )

    with pytest.raises(ServiceNotSupported):
        await _install(hass, CHIME_ENTITY)

    assert fake_device.writes() == []


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_download_follows_every_refresh(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a download a chime starts by itself shows from the next refresh.

    Its progress follows each refresh, and its end shows at the refresh
    after it.
    """
    for status, progress, shown in ((1, 10, 10), (2, 70, 70), (0, 0, None)):
        fake_device.set(
            "get_fw_download_state",
            {
                "download_progress": progress,
                "status": status,
                "upgrade_time": 5,
                "reboot_time": 5,
            },
        )
        await advance(hass, freezer)

        state = hass.states.get(CHIME_ENTITY)
        assert state.attributes[ATTR_IN_PROGRESS] is (shown is not None)
        assert state.attributes[ATTR_UPDATE_PERCENTAGE] == shown


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_offer_not_needed(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a firmware a chime does not need to install is no update."""
    installed = hass.states.get(CHIME_ENTITY).attributes[ATTR_INSTALLED_VERSION]
    fake_device.set(
        "get_latest_fw",
        {
            "fw_ver": "1.1.4 Build 241001 Rel.100000",
            "need_to_upgrade": False,
            "release_date": "2024-10-01",
            "release_note": "Improves stability.",
        },
    )
    checks = len(fake_device.requests("get_latest_fw"))
    await advance(hass, freezer, CHIME_FIRMWARE_READS)

    assert len(fake_device.requests("get_latest_fw")) == checks + 1
    state = hass.states.get(CHIME_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_LATEST_VERSION] == installed
    assert state.attributes[ATTR_RELEASE_SUMMARY] is None


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_download_without_status(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a chime idle with a download partway through shows none.

    Only the state of the download tells whether one runs.
    """
    fake_device.set(
        "get_fw_download_state",
        {"download_progress": 60, "status": 0, "upgrade_time": 5, "reboot_time": 5},
    )
    await advance(hass, freezer, CHIME_FIRMWARE_READS)

    state = hass.states.get(CHIME_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_IN_PROGRESS] is False
    assert state.attributes[ATTR_UPDATE_PERCENTAGE] is None


@pytest.mark.parametrize("fixture_name", [SMART_HUB, KH_HUB])
async def test_smart_offer(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Test a firmware offered to a SMART hub, which it installs on request."""
    await _smart_setup(hass, mock_config_entry, fake_device, smart_offer(SMART_OFFERED))
    (entity_id,) = (
        state.entity_id
        for state in hass.states.async_all(UPDATE_DOMAIN)
        if state.attributes.get(ATTR_LATEST_VERSION) == SMART_OFFERED
    )

    state = hass.states.get(entity_id)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_RELEASE_SUMMARY] == "Improves stability."
    assert state.attributes[ATTR_SUPPORTED_FEATURES] == (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
    )
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "update/release_notes", "entity_id": entity_id}
    )
    assert (await client.receive_json())["result"] == "Improves stability."


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("entity_id", "child_id", "offered"),
    [
        pytest.param(SMART_HUB_ENTITY, None, SMART_OFFERED, id="hub"),
        pytest.param(VALVE_ENTITY, VALVE_ID, VALVE_OFFERED, id="valve"),
    ],
)
async def test_smart_check_on_demand(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    child_id: str | None,
    offered: str,
) -> None:
    """Test a firmware check a user asks a SMART hub or a device it pairs for.

    The offer is read at once, ahead of every other request and with as long
    as a write to answer, which a hub that looks the offer up in the vendor
    cloud may need, and the offer it gives is shown at once. The daily read
    of the offer then waits a day again.
    """
    await _smart_setup(hass, mock_config_entry, fake_device)
    assert hass.states.get(entity_id).state == STATE_OFF
    device = fake_device if child_id is None else fake_device.children[child_id]
    device.set("get_latest_fw", smart_offer(offered))
    protocol = mock_config_entry.runtime_data.device.protocol

    with patch.object(protocol, "async_call", wraps=protocol.async_call) as call:
        await _check(hass, entity_id)

    assert [item.kwargs for item in call.call_args_list] == [
        {
            "child_id": child_id,
            "child_dialect": None if child_id is None else TapoKasaDialect.SMART,
            "priority": TapoKasaPriority.WRITE,
            "timeout": DEFAULT_TIMEOUT,
            "write": False,
        }
    ]
    assert call.call_args.args == ("get_latest_fw", None)
    state = hass.states.get(entity_id)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_LATEST_VERSION] == offered

    reads = len(device.requests("get_latest_fw"))
    await advance(hass, freezer, timedelta(hours=23))
    await _read_all(hass, mock_config_entry)
    assert len(device.requests("get_latest_fw")) == reads


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("answer", "key", "sources"),
    [
        pytest.param(SMART_FAILED, "method_refused", [], id="refused"),
        pytest.param(-1501, "invalid_auth", [SOURCE_REAUTH], id="credentials"),
        pytest.param(TimeoutError, "cannot_connect", [], id="timeout"),
    ],
)
async def test_smart_check_on_demand_fails(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
    answer: int | type[Exception],
    key: str,
    sources: list[str],
) -> None:
    """Test a firmware check a SMART hub refuses or does not answer in time.

    The check fails with its reason, refused credentials start a
    reauthentication, and the offer stays as it was.
    """
    await _smart_setup(hass, mock_config_entry, fake_device, smart_offer(SMART_OFFERED))
    fake_device.set("get_latest_fw", _failing(answer))

    await _check(hass, SMART_HUB_ENTITY)

    assert _check_error(caplog, SMART_HUB_ENTITY).translation_key == key
    assert flow_sources(hass) == sources
    state = hass.states.get(SMART_HUB_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_LATEST_VERSION] == SMART_OFFERED


@pytest.mark.parametrize(
    ("fixture_name", "entities", "method", "listed", "logged"),
    [
        pytest.param(
            SMART_HUB,
            (SMART_HUB_ENTITY, VALVE_ENTITY, SENSOR_ENTITY),
            "get_latest_fw",
            "get_child_device_list",
            SENSOR_ID,
            id="smart_hub",
        ),
        pytest.param(
            HUB_FIXTURE,
            (HUB_ENTITY, HUB_CAMERA_ENTITY),
            CHECK.method,
            "getChildDeviceList",
            None,
            id="camera_hub",
        ),
    ],
)
async def test_checks_on_demand_take_turns(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    entities: tuple[str, ...],
    method: str,
    listed: str,
    logged: str | None,
) -> None:
    """Test firmware checks a user asks for every device of a hub at once.

    Each check goes ahead of the reads waiting for the connection, yet the
    checks reach the hub one at a time: the cycle of the trigger logs and
    the state poll of the hub asked while the first check is on its way run
    before the next check, which holds them up no longer than one check.
    Every check is sent once, and the connection is free in the end.
    """
    await _smart_setup(hass, mock_config_entry, fake_device)
    assert await async_setup_component(hass, HOMEASSISTANT_DOMAIN, {})
    runtime = mock_config_entry.runtime_data
    hub = runtime.device
    gate = fake_device.gate(method)
    start = len(fake_device.wire)

    checks = hass.async_create_task(
        hass.services.async_call(
            HOMEASSISTANT_DOMAIN,
            SERVICE_UPDATE_ENTITY,
            {ATTR_ENTITY_ID: list(entities)},
            blocking=True,
        )
    )
    await until_held(fake_device)
    waiting = [
        hass.async_create_task(runtime.coordinators[hub.info.device_id].async_refresh())
    ]
    if logged is not None:
        waiting.append(
            hass.async_create_task(hub.async_trigger_logs({logged: 0}, EVENT_PAGE_SIZE))
        )
    # A few turns of the event loop let the reads reach the connection.
    for _ in range(10):
        await asyncio.sleep(0)
    gate.set()
    await checks
    await asyncio.gather(*waiting)
    await hass.async_block_till_done()

    sent = _positions(fake_device, method, start)
    assert len(sent) == len(entities)
    first, second = sent[:2]
    assert first < _positions(fake_device, listed, start)[0] < second
    if logged is not None:
        assert first < _positions(fake_device, "get_trigger_logs", start)[0] < second
    assert unlocked(hub)


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_smart_check_not_planned(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that no firmware check of a SMART device is planned.

    The hub reads the offers daily on its own, within the time limit of slow
    reads, which keeps the checks of all the devices it pairs from holding
    up its readings at once.
    """
    await _smart_setup(hass, mock_config_entry, fake_device)
    protocol = mock_config_entry.runtime_data.device.protocol

    with patch.object(protocol, "async_call", wraps=protocol.async_call) as call:
        await advance(hass, freezer, timedelta(minutes=5))
        await advance(hass, freezer, timedelta(hours=24))

    assert call.call_args_list == []


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("download", "latest", "in_progress", "percentage"),
    [
        pytest.param(smart_download(0), None, False, None, id="idle"),
        pytest.param(smart_download(1), None, True, None, id="download_starting"),
        pytest.param(smart_download(1, 40), None, True, 40, id="downloading"),
        pytest.param(smart_download(2, 100), None, True, 100, id="downloaded"),
        pytest.param(smart_download(2, 150), None, True, None, id="beyond_full"),
        pytest.param(
            smart_download(2) | {"download_progress": "40"}, None, True, 40, id="text"
        ),
        pytest.param(smart_download(3), SMART_OFFERED, True, None, id="held"),
        pytest.param(smart_download(3), SMART_INSTALLED, False, None, id="installed"),
        pytest.param(smart_download(4, 100), None, False, None, id="awaiting_transfer"),
        pytest.param(smart_download(-1001), None, False, None, id="failed"),
        pytest.param(smart_download(5, 30), None, False, None, id="unknown"),
        pytest.param({"status": "busy"}, None, False, None, id="unreadable"),
    ],
)
async def test_smart_download_state(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    download: JsonObject,
    latest: str | None,
    in_progress: bool,
    percentage: int | None,
) -> None:
    """Test what the state of a firmware download of a SMART hub shows.

    A download shows its percentage while it runs, never 0 % before it
    starts; a firmware the hub holds downloaded counts as being installed
    when it is first seen, until the hub runs the version offered, whatever
    state it still reports. A hub that waits to transfer the firmware,
    failed or reports a state none knows shows no update running.
    """
    fake_device.set("get_fw_download_state", download)
    if latest is not None:
        fake_device.set("get_latest_fw", smart_offer(latest))
    await setup_integration(hass, mock_config_entry)

    state = hass.states.get(SMART_HUB_ENTITY)
    assert state.attributes[ATTR_IN_PROGRESS] is in_progress
    assert state.attributes[ATTR_UPDATE_PERCENTAGE] == percentage


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_smart_firmware_held(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a SMART hub that holds a firmware it downloaded for its automatic update.

    From when the hub is first seen holding it, the firmware counts as being
    installed for the installation and restart times the hub reports plus
    the margin, during which Home Assistant refuses to install it. The hub
    then waits until its update window, as it may for days: the update
    shows available and its installation is sent, which the hub makes at
    once.
    """
    fake_device.set("get_fw_download_state", HELD)
    await _smart_setup(hass, mock_config_entry, fake_device, smart_offer(SMART_OFFERED))
    assert hass.states.get(SMART_HUB_ENTITY).attributes[ATTR_IN_PROGRESS] is True

    await advance(hass, freezer, HELD_TIME - timedelta(seconds=1))
    assert hass.states.get(SMART_HUB_ENTITY).attributes[ATTR_IN_PROGRESS] is True
    with pytest.raises(HomeAssistantError) as raised:
        await _install(hass, SMART_HUB_ENTITY)
    assert raised.value.translation_key == "update_in_progress"
    assert FW_DOWNLOAD not in fake_device.writes()

    await advance(hass, freezer, timedelta(seconds=1))
    state = hass.states.get(SMART_HUB_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_LATEST_VERSION] == SMART_OFFERED
    assert state.attributes[ATTR_IN_PROGRESS] is False
    assert state.attributes[ATTR_SUPPORTED_FEATURES] & UpdateEntityFeature.INSTALL

    def install(_params: Any) -> int:
        """Install the firmware held: the hub runs it from its next read."""
        fake_device.set("get_device_info", _smart_identity(fake_device, SMART_OFFERED))
        fake_device.set("get_fw_download_state", smart_download(0))
        return 0

    fake_device.set("fw_download", install)
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await _install(hass, SMART_HUB_ENTITY)

    reload.assert_called_once_with(ENTRY_ID)
    assert [call for call in fake_device.writes() if call.method == "fw_download"] == [
        FW_DOWNLOAD
    ]
    state = hass.states.get(SMART_HUB_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_INSTALLED_VERSION] == SMART_OFFERED
    assert state.attributes[ATTR_IN_PROGRESS] is False


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_smart_install_through_held_firmware(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test an installation during which a SMART hub holds the firmware downloaded.

    The time the firmware held counts as being installed on its own is over
    when the installation starts. The hub then reports the firmware held at
    every read, past the grace period and through a restart, during which
    it refuses to tell its identity once, after which it runs the same
    firmware for two more reads: the installation it was told to make is
    shown in progress all along, without a failure, until the hub runs the
    new firmware.
    """
    fake_device.set("get_fw_download_state", HELD)
    await _smart_setup(hass, mock_config_entry, fake_device, smart_offer(SMART_OFFERED))
    await advance(hass, freezer, HELD_TIME)
    assert hass.states.get(SMART_HUB_ENTITY).attributes[ATTR_IN_PROGRESS] is False
    before = fake_device.identity
    seen: list[bool] = []

    def download_state(_params: Any) -> JsonObject:
        """Note the progress shown, and hold the firmware downloaded."""
        seen.append(hass.states.get(SMART_HUB_ENTITY).attributes[ATTR_IN_PROGRESS])
        return HELD

    fake_device.set("get_fw_download_state", download_state)
    fake_device.set(
        "get_device_info",
        [
            before,
            BAD_REQUEST[TapoKasaDialect.SMART],
            before,
            before,
            _smart_identity(fake_device, SMART_OFFERED),
        ],
    )

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await _install(hass, SMART_HUB_ENTITY)

    reload.assert_called_once_with(ENTRY_ID)
    assert len(seen) >= 3
    assert all(seen)
    assert [call for call in fake_device.writes() if call.method == "fw_download"] == [
        FW_DOWNLOAD
    ]
    assert hass.states.get(SMART_HUB_ENTITY).attributes[ATTR_INSTALLED_VERSION] == (
        SMART_OFFERED
    )


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_chime_firmware_held(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a chime that holds a firmware it downloaded, read at every refresh.

    The time the firmware counts as being installed starts when the chime is
    first seen holding it, and a later read during that time does not move
    it. A chime that no longer holds the firmware, for having discarded it
    or failed to install it, shows no installation at once, and a firmware
    it holds again later counts anew from then, whatever the end planned
    for the one before.
    """
    fake_device.set("get_latest_fw", smart_offer(CHIME_OFFERED))
    fake_device.set("get_fw_download_state", HELD)
    await setup_integration(hass, mock_config_entry)
    shown: list[bool] = []

    async def step(interval: timedelta, download: JsonObject) -> None:
        """Answer a state of the download from the next refresh, then note the progress."""
        fake_device.set("get_fw_download_state", download)
        await advance(hass, freezer, interval)
        shown.append(hass.states.get(CHIME_ENTITY).attributes[ATTR_IN_PROGRESS])

    assert hass.states.get(CHIME_ENTITY).attributes[ATTR_IN_PROGRESS] is True
    await step(UPDATE_INTERVAL, HELD | {"upgrade_time": 25})
    await step(HELD_TIME - UPDATE_INTERVAL - timedelta(seconds=1), HELD)
    await step(timedelta(seconds=1), HELD)
    await step(UPDATE_INTERVAL, smart_download(0))
    await step(UPDATE_INTERVAL, HELD)
    await step(UPDATE_INTERVAL, smart_download(-1002))
    await step(UPDATE_INTERVAL, HELD)
    await step(HELD_TIME - timedelta(seconds=1), HELD)
    await step(timedelta(seconds=1), HELD)

    assert shown == [True, True, False, False, True, False, True, True, False]
    state = hass.states.get(CHIME_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_INSTALLED_VERSION] == CHIME_INSTALLED
    assert state.attributes[ATTR_LATEST_VERSION] == CHIME_OFFERED


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_child_runs_firmware_held(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a valve its hub reports holding the firmware the valve already runs.

    The valve is done with the firmware: it shows no installation, not even
    when first seen, and no update.
    """
    valve = fake_device.children[VALVE_ID]
    valve.set("get_latest_fw", smart_offer(VALVE_OFFERED) | {"need_to_upgrade": False})
    valve.set("get_fw_download_state", HELD)
    _child_version(fake_device, VALVE_ID, VALVE_OFFERED)

    await _smart_setup(hass, mock_config_entry, fake_device)

    state = hass.states.get(VALVE_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_INSTALLED_VERSION] == VALVE_OFFERED
    assert state.attributes[ATTR_IN_PROGRESS] is False


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("offered", "state_value", "latest"),
    [
        pytest.param(
            f"{SMART_OFFERED} {LONG_TEXT}",
            STATE_ON,
            f"{SMART_OFFERED} {LONG_TEXT}"[:LABEL_LENGTH],
            id="newer",
        ),
        pytest.param(
            f"{SMART_INSTALLED} {LONG_TEXT}b",
            STATE_OFF,
            f"{SMART_INSTALLED} {LONG_TEXT}"[:LABEL_LENGTH],
            id="installed",
        ),
    ],
)
async def test_smart_long_versions(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    offered: str,
    state_value: str,
    latest: str,
) -> None:
    """Test a SMART hub that names its firmware versions with long texts.

    The version offered is cut to the bound of the installed one: an offer
    that differs from the installed firmware only past the bound is that
    firmware, which a hub reporting its installation no longer installs.
    """
    installed = f"{SMART_INSTALLED} {LONG_TEXT}"
    fake_device.set("get_device_info", _smart_identity(fake_device, installed))
    fake_device.set("get_fw_download_state", smart_download(3))
    fake_device.set("get_latest_fw", smart_offer(offered))
    await setup_integration(hass, mock_config_entry)

    state = hass.states.get(SMART_HUB_ENTITY)
    assert state.state == state_value
    assert state.attributes[ATTR_INSTALLED_VERSION] == installed[:LABEL_LENGTH]
    assert state.attributes[ATTR_LATEST_VERSION] == latest
    assert state.attributes[ATTR_IN_PROGRESS] is (state_value == STATE_ON)


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_smart_unknown_state_logged_once(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a state of a download none knows is logged once per state.

    A state too long for a log line is cut to the length the log of unknown
    values shows.
    """
    caplog.set_level(logging.DEBUG, logger=update.__name__)
    fake_device.set("get_fw_download_state", smart_download(7))
    await setup_integration(hass, mock_config_entry)
    for status in (8, 7, int("9" * 100)):
        fake_device.set("get_fw_download_state", smart_download(status))
        await advance(hass, freezer, timedelta(hours=1))

    assert [
        record.getMessage()
        for record in caplog.records
        if record.name == update.__name__
    ] == [
        f"Unknown firmware update state {status} of Hallway hub"
        for status in ("7", "8", "9" * 40)
    ]


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize("enabled", [True, False, None])
async def test_smart_auto_update(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    enabled: bool | None,
) -> None:
    """Test that the automatic update setting of a SMART hub is shown."""
    fake_device.set(
        "get_auto_update_info", {"enable": enabled, "random_range": 120, "time": 180}
    )
    await setup_integration(hass, mock_config_entry)

    assert hass.states.get(SMART_HUB_ENTITY).attributes[ATTR_AUTO_UPDATE] is (
        enabled is True
    )


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_smart_install(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the installation of a firmware on a SMART hub, followed to its end.

    The entity sends the request whose installation the client follows: the
    state of the download is read at every read of the hub while the hub
    installs, and shows how far the download went. Once the hub runs the new
    firmware, its entry is reloaded, once, which reads its components and
    its offer again.
    """
    await _smart_setup(hass, mock_config_entry, fake_device, smart_offer(SMART_OFFERED))
    states = iter(
        [smart_download(1, 40), smart_download(2, 80), smart_download(3, 100)]
    )
    seen: list[tuple[bool, int | None]] = []
    before = fake_device.identity

    def download_state(_params: Any) -> JsonObject:
        """Note the progress shown, then answer the next state of the download.

        Once the download is over, the hub runs the new firmware and reports
        an idle download from then on.
        """
        state = hass.states.get(SMART_HUB_ENTITY)
        seen.append(
            (
                state.attributes[ATTR_IN_PROGRESS],
                state.attributes[ATTR_UPDATE_PERCENTAGE],
            )
        )
        if (answer := next(states, None)) is None:
            fake_device.set(
                "get_device_info", _smart_identity(fake_device, SMART_OFFERED)
            )
            fake_device.set("get_fw_download_state", smart_download(0))
            return smart_download(0)
        return answer

    fake_device.set("get_fw_download_state", download_state)
    fake_device.set("get_device_info", before)

    with patch.object(
        hass.config_entries,
        "async_schedule_reload",
        wraps=hass.config_entries.async_schedule_reload,
    ) as reload:
        await _install(hass, SMART_HUB_ENTITY)
        await hass.async_block_till_done()
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    reload.assert_called_once_with(ENTRY_ID)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert update._SMART_FIRMWARE.install is catalog.SMART_INSTALL
    assert [call for call in fake_device.writes() if call.method == "fw_download"] == [
        FW_DOWNLOAD
    ]
    assert "get_latest_fw" in [
        call.method
        for call in fake_device.calls[fake_device.calls.index(FW_DOWNLOAD) :]
    ]
    assert seen == [(True, None), (True, 40), (True, 80), (True, None)]
    state = hass.states.get(SMART_HUB_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_INSTALLED_VERSION] == SMART_OFFERED
    assert state.attributes[ATTR_IN_PROGRESS] is False


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_smart_install_read_by_a_planned_refresh(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test an installation whose new firmware a planned read of the hub sees first.

    A SMART hub is read more often than an installation polls it: the
    planned read that sees the hub run the new firmware has the entry
    reloaded, which removes the entity before the installation polls again.
    The installation ends without an error all the same, and the entity of
    the reloaded entry shows the new version. Home Assistant is not asked
    to wait for its tasks, which would never end while the installation
    waits for its next poll: the test waits for the reload itself.
    """
    await _smart_setup(hass, mock_config_entry, fake_device, smart_offer(SMART_OFFERED))
    fake_device.set("get_fw_download_state", smart_download(1, 50))
    reloads: asyncio.Queue[asyncio.Task[bool]] = asyncio.Queue()

    def schedule_reload(entry_id: str) -> None:
        """Reload the entry in a task the test waits for."""
        reloads.put_nowait(
            hass.async_create_task(hass.config_entries.async_reload(entry_id))
        )

    install = asyncio.ensure_future(_install(hass, SMART_HUB_ENTITY))
    for _ in range(TURNS):
        if FW_DOWNLOAD in fake_device.writes():
            break
        await asyncio.sleep(0)
    fake_device.set("get_device_info", _smart_identity(fake_device, SMART_OFFERED))
    fake_device.set("get_fw_download_state", smart_download(0))

    with patch.object(
        hass.config_entries, "async_schedule_reload", side_effect=schedule_reload
    ) as reload:
        freezer.tick(HUB_UPDATE_INTERVAL)
        async_fire_time_changed(hass)
        assert await (await reloads.get())
        assert not install.done()
        freezer.tick(timedelta(seconds=update._INSTALL_POLL))
        async_fire_time_changed(hass)
        await install

    reload.assert_called_once_with(ENTRY_ID)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert [call for call in fake_device.writes() if call.method == "fw_download"] == [
        FW_DOWNLOAD
    ]
    state = hass.states.get(SMART_HUB_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_INSTALLED_VERSION] == SMART_OFFERED
    assert state.attributes[ATTR_IN_PROGRESS] is False


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("status", "key", "placeholders"),
    [
        (-1001, "firmware_download_failed", {}),
        (-1002, "firmware_check_failed", {}),
        (-1003, "firmware_transfer_failed", {}),
        (-1004, "update_low_battery", {}),
        (-1234, "firmware_failed", {"code": "-1234"}),
    ],
)
async def test_smart_install_fails(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    status: int,
    key: str,
    placeholders: dict[str, str],
) -> None:
    """Test an installation a SMART hub reports failed, and why."""
    await _smart_setup(hass, mock_config_entry, fake_device, smart_offer(SMART_OFFERED))
    fake_device.set(
        "get_fw_download_state", [smart_download(1, 10), smart_download(status)]
    )

    with pytest.raises(HomeAssistantError) as raised:
        await _install(hass, SMART_HUB_ENTITY)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == key
    assert raised.value.translation_placeholders == placeholders
    state = hass.states.get(SMART_HUB_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_IN_PROGRESS] is False


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("before", "during"),
    [
        pytest.param(smart_download(0), smart_download(0), id="never_starts"),
        pytest.param(
            smart_download(-1001), smart_download(-1001), id="failure_reported_before"
        ),
        pytest.param(smart_download(0), smart_download(1, 50), id="never_ends"),
    ],
)
async def test_smart_install_timeout(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    before: JsonObject,
    during: JsonObject,
) -> None:
    """Test an installation on a SMART hub that never ends.

    A failure the hub reported before the installation, and still reports,
    says nothing about it.
    """
    fake_device.set("get_fw_download_state", before)
    await _smart_setup(hass, mock_config_entry, fake_device, smart_offer(SMART_OFFERED))
    fake_device.set("get_fw_download_state", during)

    with pytest.raises(HomeAssistantError) as raised:
        await _install(hass, SMART_HUB_ENTITY)

    assert raised.value.translation_key == "update_install_timeout"
    assert raised.value.translation_placeholders == {"minutes": "30"}


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("answer", "key", "placeholders"),
    [
        pytest.param(
            SMART_FAILED,
            "method_refused",
            {"method": "fw_download", "code": str(SMART_FAILED)},
            id="refused",
        ),
        pytest.param(
            BAD_REQUEST[TapoKasaDialect.SMART],
            "invalid_params",
            {"method": "fw_download"},
            id="invalid_params",
        ),
        pytest.param(TimeoutError, "cannot_connect", {}, id="timeout"),
    ],
)
async def test_smart_install_refused(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    answer: Any,
    key: str,
    placeholders: dict[str, str],
) -> None:
    """Test an installation a SMART hub refuses or does not answer, translated."""
    await _smart_setup(hass, mock_config_entry, fake_device, smart_offer(SMART_OFFERED))

    def install(_params: Any) -> int:
        """Fail the installation as the case tells."""
        if isinstance(answer, int):
            return answer
        raise answer

    fake_device.set("fw_download", install)

    with pytest.raises(HomeAssistantError) as raised:
        await _install(hass, SMART_HUB_ENTITY)

    assert raised.value.translation_key == key
    assert raised.value.translation_placeholders == placeholders
    state = hass.states.get(SMART_HUB_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_IN_PROGRESS] is False


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_child_install(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the installation of a firmware on a valve paired with a SMART hub.

    The valve gets the request through its hub, and runs the new firmware
    once the hub lists it with it.
    """
    valve = fake_device.children[VALVE_ID]
    valve.set("get_latest_fw", smart_offer(VALVE_OFFERED))
    await _smart_setup(hass, mock_config_entry, fake_device)
    assert hass.states.get(VALVE_ENTITY).state == STATE_ON
    states = iter([smart_download(1, 30), smart_download(3, 100)])

    def download_state(_params: Any) -> JsonObject:
        """Answer the next state, then make the hub list the new firmware."""
        if (answer := next(states, None)) is not None:
            return answer
        _child_version(fake_device, VALVE_ID, VALVE_OFFERED)
        freezer.tick(HUB_UPDATE_INTERVAL)
        async_fire_time_changed(hass)
        return smart_download(0)

    valve.set("get_fw_download_state", download_state)

    await _install(hass, VALVE_ENTITY)

    assert [call for call in valve.writes() if call.method == "fw_download"] == [
        FW_DOWNLOAD
    ]
    state = hass.states.get(VALVE_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_INSTALLED_VERSION] == VALVE_OFFERED


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_child_install_awaiting_transfer(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test a valve asleep, which its hub sends the firmware when it wakes up.

    The valve reports the wait at every read, past the time limit. The
    installation is shown in progress until the limit, where it ends without
    an error and with one line in the log; the offer stays until the valve
    runs the new firmware, which the next refresh of its hub shows while the
    offer read before is still the one known. The clock of the platform
    moves by a step at each read of the valve, so that the number of reads
    tells how long the installation waited.
    """
    caplog.set_level(logging.INFO, logger=update.__name__)
    valve = fake_device.children[VALVE_ID]
    valve.set("get_latest_fw", smart_offer(VALVE_OFFERED))
    await _smart_setup(hass, mock_config_entry, fake_device)
    seen: list[bool] = []
    step = timedelta(minutes=5)

    def download_state(_params: Any) -> JsonObject:
        """Note the progress shown, and wait for the transfer."""
        seen.append(hass.states.get(VALVE_ENTITY).attributes[ATTR_IN_PROGRESS])
        return smart_download(4)

    valve.set("get_fw_download_state", download_state)

    with (
        patch.object(update, "_INSTALL_POLL", 0),
        patch.object(update, "monotonic", lambda: len(seen) * step.total_seconds()),
    ):
        await _install(hass, VALVE_ENTITY)

    # One read at each step of the wait until the time limit, then the read
    # of the firmware check sent once the wait ends.
    assert seen == [True] * (update._INSTALL_TIMEOUT // step + 1)
    assert [
        record.getMessage()
        for record in caplog.records
        if record.name == update.__name__ and record.levelno >= logging.INFO
    ] == [
        "Office radiator waits for its hub to send the new firmware, which the hub"
        " does when the device wakes up"
    ]
    state = hass.states.get(VALVE_ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_INSTALLED_VERSION] != VALVE_OFFERED
    assert state.attributes[ATTR_LATEST_VERSION] == VALVE_OFFERED
    assert state.attributes[ATTR_IN_PROGRESS] is False

    # The valve wakes up and gets the firmware from its hub, which lists it
    # with the new version from then on.
    valve.set("get_fw_download_state", smart_download(0))
    _child_version(fake_device, VALVE_ID, VALVE_OFFERED)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    state = hass.states.get(VALVE_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_INSTALLED_VERSION] == VALVE_OFFERED
    assert state.attributes[ATTR_LATEST_VERSION] == VALVE_OFFERED
    assert state.attributes[ATTR_IN_PROGRESS] is False


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_child_offer_without_install_read(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a sensor whose firmware offer is refused: it gets no firmware entity."""
    fake_device.children[SENSOR_ID].set(
        "get_latest_fw", BAD_REQUEST[TapoKasaDialect.SMART]
    )
    await _smart_setup(hass, mock_config_entry, fake_device)

    assert hass.states.get(SENSOR_ENTITY) is None
    assert hass.states.get(VALVE_ENTITY) is not None


def _download_snapshot(
    status: Any, progress: Any, latest: Any, *, upgrade: Any = 5, reboot: Any = 5
) -> TapoKasaSnapshot:
    """Return the snapshot of a SMART hub reporting a download and an offer."""
    return TapoKasaSnapshot(
        info=SMART_INFO,
        values={
            catalog.SMART_FW_DOWNLOAD.key: {
                "status": status,
                "download_progress": progress,
                "upgrade_time": upgrade,
                "reboot_time": reboot,
            },
            catalog.SMART_LATEST_FW.key: {"fw_ver": latest},
        },
    )


@given(
    status=ANY_VALUE,
    progress=ANY_VALUE,
    latest=st.sampled_from([SMART_INSTALLED, SMART_OFFERED, None]),
)
def test_smart_state_classes(status: Any, progress: Any, latest: Any) -> None:
    """Test that a state of a download falls in one class at most.

    A download in progress, a firmware held downloaded, a failure, a wait
    for the hub and an unknown state exclude each other; a percentage only
    goes with a download, and lies between 1 and 100.
    """
    snapshot = _download_snapshot(status, progress, latest)
    classes = [
        update._smart_progress(snapshot),
        update._smart_downloaded(snapshot) is not None,
        update._smart_failure(snapshot) is not None,
        update._smart_awaiting(snapshot),
        update._smart_unknown(snapshot) is not None,
    ]

    assert sum(classes) <= 1
    if (percentage := update._smart_percentage(snapshot)) is not None:
        assert classes[0]
        assert 1 <= percentage <= 100


@given(status=st.integers(max_value=-1))
def test_smart_failure_codes(status: int) -> None:
    """Test that every negative state is a failure, translated with its code if unnamed."""
    failure = update._smart_failure(_download_snapshot(status, 0, None))

    assert failure is not None
    assert failure["translation_domain"] == DOMAIN
    assert (failure["translation_key"] == "firmware_failed") is (
        status not in (-1001, -1002, -1003, -1004)
    )
    assert failure["translation_placeholders"] == (
        {"code": str(status)} if failure["translation_key"] == "firmware_failed" else {}
    )


@given(status=st.integers(min_value=0))
def test_smart_known_states(status: int) -> None:
    """Test that the states above those known are unknown, and the others known."""
    unknown = update._smart_unknown(_download_snapshot(status, 0, None))

    assert (unknown is None) is (status <= 4)


@given(
    status=ANY_VALUE,
    latest=st.sampled_from([SMART_INSTALLED, SMART_OFFERED, None]),
    upgrade=st.one_of(ANY_VALUE, st.integers(min_value=0, max_value=10**30)),
    reboot=st.one_of(ANY_VALUE, st.integers(min_value=0, max_value=3600)),
)
def test_smart_downloaded_of_any_answer(
    status: Any, latest: Any, upgrade: Any, reboot: Any
) -> None:
    """Test the time a SMART hub takes to install a firmware it holds, for any answer.

    The hub holds one only in the downloaded state, while it does not run
    the newest version it names. The time then lies within the longest wait
    of an installation, and is the sum of both times when the hub reports
    them as numbers of seconds that fit in it.
    """
    held = update._smart_downloaded(
        _download_snapshot(status, 0, latest, upgrade=upgrade, reboot=reboot)
    )

    assert (held is None) is (integer(status) != 3 or latest == SMART_INSTALLED)
    if held is not None:
        assert timedelta() <= held <= update._INSTALL_TIMEOUT
        if (
            type(upgrade) is int
            and type(reboot) is int
            and min(upgrade, reboot) >= 0
            and upgrade + reboot <= update._INSTALL_TIMEOUT.total_seconds()
        ):
            assert held == timedelta(seconds=upgrade + reboot)


@pytest.mark.parametrize(
    ("upgrade", "reboot", "seconds", "logged"),
    [
        pytest.param(20, 40, 60, False, id="numbers"),
        pytest.param("20", 40, 60, False, id="text"),
        pytest.param(0, 10, 10, False, id="no_installation_time"),
        pytest.param(None, 40, 40, True, id="missing"),
        pytest.param(-5, 40, 40, True, id="negative"),
        pytest.param(True, 40, 40, True, id="boolean"),
        pytest.param(10**30, 0, 1800, False, id="beyond_the_longest_wait"),
    ],
)
def test_smart_downloaded_times(
    caplog: pytest.LogCaptureFixture,
    upgrade: Any,
    reboot: Any,
    seconds: int,
    logged: bool,
) -> None:
    """Test the time a SMART hub takes to install a firmware it holds.

    A time the hub does not report as a whole number of seconds counts as
    none, which is logged once.
    """
    caplog.set_level(logging.DEBUG, logger=update.__name__)
    snapshot = _download_snapshot(3, 100, SMART_OFFERED, upgrade=upgrade, reboot=reboot)

    assert update._smart_downloaded(snapshot) == timedelta(seconds=seconds)
    assert update._smart_downloaded(snapshot) == timedelta(seconds=seconds)
    assert [
        record.getMessage()
        for record in caplog.records
        if record.name == update.__name__
    ] == (
        [
            "Test hub holds a downloaded firmware without both of its installation"
            " and restart times, a time missing counts as none"
        ]
        if logged
        else []
    )
