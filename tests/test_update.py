"""Tests of the update platform of the Tapo / Kasa integration."""

from collections.abc import Generator
from copy import deepcopy
from datetime import timedelta
from functools import partial
from itertools import count
import logging
from typing import Any, Final
from unittest.mock import patch

from custom_components.tapo_kasa import update
from custom_components.tapo_kasa.client import JsonObject
from custom_components.tapo_kasa.const import DOMAIN, UPDATE_INTERVAL
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from pytest_homeassistant.typing import WebSocketGenerator
from syrupy.assertion import SnapshotAssertion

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
from homeassistant.config_entries import SOURCE_REAUTH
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

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    NO_SUCH_METHOD,
    REFUSED,
    advance,
    flow_sources,
    setup_integration,
)
from .fake_device import FakeCall, FakeDevice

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


async def _offer(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device: FakeDevice,
    offer: JsonObject = OFFER,
) -> None:
    """Make a camera answer a firmware offer and read it."""
    device.set("getCloudConfig", offer)
    await advance(hass, freezer)


@pytest.mark.parametrize(
    "fixture_name",
    [
        "camera_c225",
        "camera_c100",
        "camera_c246d",
        "doorbell_d225",
        HUB_FIXTURE,
        "chime_d100c",
    ],
)
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the firmware entity of each device, and of the camera of a hub."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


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
    update. An offer that is not newer is shown as the installed version.
    """
    offer = deepcopy(OFFER)
    offer["cloud_config"]["upgrade_info"]["version"] = version

    await _offer(hass, freezer, fake_device, offer)

    state = hass.states.get(CAMERA_ENTITY)
    assert state.state == state_value
    assert state.attributes[ATTR_LATEST_VERSION] == (
        version if state_value == STATE_ON else INSTALLED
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
    answer, and the firmware check is sent again once the camera runs the
    new firmware.
    """
    await _offer(hass, freezer, fake_device)
    during: list[tuple[str, Any]] = []
    before, after = (
        _identity(fake_device, version) for version in (INSTALLED, OFFERED)
    )

    def upgraded(_params: Any) -> JsonObject:
        """Note the state of the entity, then answer with the new firmware."""
        state = hass.states.get(CAMERA_ENTITY)
        during.append((state.state, state.attributes[ATTR_IN_PROGRESS]))
        return after

    fake_device.set("getDeviceInfo", [before, REFUSED, upgraded])

    await _install(hass)

    assert fake_device.writes() == [INSTALL, CHECK]
    assert during[0] == (STATE_ON, True)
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
    """Test that the daily firmware check waits for the end of an installation."""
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

    await _install(hass)
    await hass.async_block_till_done()

    assert fake_device.writes() == [INSTALL, CHECK]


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
    [(-90404, "update_low_battery"), (REFUSED, "method_refused")],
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
    await advance(hass, freezer)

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
    """Test that a chime partway through a download shows it with an idle status."""
    fake_device.set(
        "get_fw_download_state",
        {"download_progress": 60, "status": 0, "upgrade_time": 5, "reboot_time": 5},
    )
    await advance(hass, freezer)

    state = hass.states.get(CHIME_ENTITY)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_IN_PROGRESS] is True
    assert state.attributes[ATTR_UPDATE_PERCENTAGE] == 60
