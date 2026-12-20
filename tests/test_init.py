"""Tests of the setup and unload of the Tapo / Kasa integration."""

from collections import Counter
from collections.abc import Callable
from datetime import timedelta
import json
import logging
from pathlib import Path
from typing import Any, Final
from unittest.mock import AsyncMock, patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import _PLATFORMS, async_remove_config_entry_device
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaEncryption,
    TapoKasaProbe,
    async_probe,
)
from custom_components.tapo_kasa.const import (
    BATTERY_UPDATE_INTERVAL,
    CONF_CONNECTION,
    DOMAIN,
)
from custom_components.tapo_kasa.coordinator import TapoKasaConfigEntry
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from syrupy.assertion import SnapshotAssertion

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import (
    CONF_HOST,
    CONF_PORT,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    REFUSED,
    SUSPENSION,
    advance,
    entry_data,
    flow_sources,
    setup_integration,
)
from .fake_device import FakeDevice
from .wire_discovery import CAMERA, CAMERA_SPAKE, DiscoveryWire
from .wire_passthrough import HOST, PASSWORD, PassthroughWire
from .wire_tpap import TpapWire

# Function of the integration that identifies a device again.
PROBE: Final = f"custom_components.{DOMAIN}.async_probe"

# Port a user chose for a camera reached through a forwarded port.
FORWARDED_PORT: Final = 8443

# Icons of the entities, by platform and translation key.
ICONS: Final = json.loads(
    (
        Path(__file__).parents[1] / "custom_components" / DOMAIN / "icons.json"
    ).read_text()
)["entity"]

# Identifiers of the hub and of the camera paired with it, and of a device
# the entry registered in the past and no longer reports.
HUB: Final = (DOMAIN, ENTRY_ID)
HUB_CAMERA: Final = (DOMAIN, f"{ENTRY_ID}_{HUB_CAMERA_ID}")
FORMER_CAMERA: Final = (DOMAIN, f"{ENTRY_ID}_former")

# Repair issue the events of the test entry raise when they keep failing.
ISSUE_ID: Final = f"onvif_unavailable_{ENTRY_ID}"

# Login generation of the camera login that never sends the password in a
# form that can be replayed.
SECURE_GENERATION: Final = 3

# What a device answers in place of a camera announces to steer its login to
# the MD5 form of the password: older login generations, or none at all.
WEAK_ANNOUNCEMENTS: Final = [
    pytest.param(CAMERA | {"encrypt_type": ["1", "2"]}, id="older_generations"),
    pytest.param(
        {key: value for key, value in CAMERA.items() if key != "encrypt_type"},
        id="no_generation",
    ),
]

# Unknown form of the password a device names in the SPAKE2+ login.
UNKNOWN_PASSWORD_FORM: Final = {"type": "password_authkey", "params": {}}

# Entry of the TP-Link Smart Home integration, as it stores a device.
TPLINK_DOMAIN: Final = "tplink"


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to one platform, whose entities show the outcome."""
    return [Platform.SWITCH]


def _refuse_account(wire: PassthroughWire, device: FakeDevice) -> None:
    """Make the device refuse the account of the entry."""
    wire.username = "other"


def _suspend_logins(wire: PassthroughWire, device: FakeDevice) -> None:
    """Make the device refuse every login for a while."""
    wire.blocked = SUSPENSION


def _drop_connection(wire: PassthroughWire, device: FakeDevice) -> None:
    """Make every attempt of the login break the connection."""
    wire.fail_login(*[ClientConnectionError()] * 4)


def _answer_garbage(wire: PassthroughWire, device: FakeDevice) -> None:
    """Make the login answered by something that is no answer."""
    wire.fail_login((200, b"<html></html>"))


def _refuse_identity(wire: PassthroughWire, device: FakeDevice) -> None:
    """Make the device refuse to tell what it is."""
    device.set("getDeviceInfo", REFUSED)


def _refuse_first_read(wire: PassthroughWire, device: FakeDevice) -> None:
    """Make the device tell what it is when connected, then refuse its first read."""
    device.set("getDeviceInfo", [device.responses["getDeviceInfo"], REFUSED])


@pytest.mark.parametrize("fixture_name", ["camera_c225", HUB_FIXTURE, "chime_d100c"])
async def test_setup_and_unload(
    hass: HomeAssistant, init_integration: TapoKasaConfigEntry
) -> None:
    """Test that an entry is set up, then unloaded with its connection closed."""
    assert init_integration.state is ConfigEntryState.LOADED
    device = init_integration.runtime_data.device
    assert [*init_integration.runtime_data.coordinators] == [
        device.info.device_id,
        *(child.info.device_id for child in device.children),
    ]

    with patch.object(
        device.protocol, "async_close", wraps=device.protocol.async_close
    ) as close:
        assert await hass.config_entries.async_unload(ENTRY_ID)
        await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.NOT_LOADED
    close.assert_awaited_once_with()
    assert {state.state for state in hass.states.async_all()} == {STATE_UNAVAILABLE}


async def test_remove_entry(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    tmp_path: Path,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that removing an entry deletes its repair issue and its cached recordings.

    The cache of another entry stays.
    """
    hass.config.config_dir = str(tmp_path)
    await setup_integration(hass, mock_config_entry)
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="onvif_failed",
    )
    (
        cached := Path(hass.config.cache_path(DOMAIN, ENTRY_ID, "recording.mp4"))
    ).parent.mkdir(parents=True)
    cached.write_bytes(b"synthetic recording")
    (
        other := Path(hass.config.cache_path(DOMAIN, "other", "recording.mp4"))
    ).parent.mkdir(parents=True)
    other.write_bytes(b"synthetic recording")

    await hass.config_entries.async_remove(ENTRY_ID)
    await hass.async_block_till_done()

    assert issue_registry.async_get_issue(DOMAIN, ISSUE_ID) is None
    assert not cached.parent.exists()
    assert other.exists()


@pytest.mark.parametrize("fixture_name", ["camera_c225", HUB_FIXTURE, "chime_d100c"])
@pytest.mark.usefixtures("init_integration")
async def test_devices(
    device_registry: dr.DeviceRegistry, snapshot: SnapshotAssertion
) -> None:
    """Test the devices registered for a camera, a hub with its camera and a chime."""
    devices = dr.async_entries_for_config_entry(device_registry, ENTRY_ID)

    assert devices == snapshot
    assert [device.via_device_id for device in devices] == [
        None,
        *[devices[0].id] * (len(devices) - 1),
    ]


@pytest.mark.parametrize(
    "fixture_name",
    [
        "camera_c100",
        "camera_c225",
        "camera_c246d",
        "doorbell_d225",
        HUB_FIXTURE,
        "chime_d100c",
    ],
)
@pytest.mark.parametrize(("platforms", "stream_account"), [(list(_PLATFORMS), True)])
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_entities_of_every_platform(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the platforms together give each device a coherent set of entities.

    The setup logs no error, which Home Assistant does when two entities
    share a unique id and it drops the second one. No two entities of a
    device share a name, every entity but the main one of a device, which
    takes the name of the device, is named by its translation key or its
    device class, and every translated entity without a device class has an
    icon. The number of entities of each platform is kept in a snapshot.
    """
    entries = er.async_entries_for_config_entry(
        entity_registry, init_integration.entry_id
    )

    assert not [
        record
        for record in caplog.get_records("setup")
        if record.levelno >= logging.ERROR
    ]
    assert not [
        name
        for name, count in Counter(
            (entry.device_id, hass.states.get(entry.entity_id).name)
            for entry in entries
        ).items()
        if count > 1
    ]
    assert not [
        entry.entity_id
        for entry in entries
        if entry.translation_key is None
        and entry.original_device_class is None
        and entry.original_name is not None
    ]
    assert not [
        entry.entity_id
        for entry in entries
        if entry.translation_key is not None
        and entry.original_device_class is None
        and entry.translation_key not in ICONS.get(entry.domain, {})
    ]
    assert dict(sorted(Counter(entry.domain for entry in entries).items())) == snapshot


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_former_device_removed(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a device the entry no longer reports leaves the registry.

    The registry is asked to remove it, not to detach the entry from it.
    """
    mock_config_entry.add_to_hass(hass)
    device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={FORMER_CAMERA}
    )

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()

    assert [
        device.identifiers
        for device in dr.async_entries_for_config_entry(device_registry, ENTRY_ID)
    ] == [{HUB}, {HUB_CAMERA}]
    assert not device_registry.async_get_devices(identifiers={FORMER_CAMERA})
    assert "remove_config_entry_id" not in caplog.text


@pytest.mark.parametrize(
    ("tplink_data", "tplink_unique_id", "warned"),
    [
        pytest.param({CONF_HOST: HOST}, None, True, id="same_host"),
        pytest.param({CONF_HOST: "192.0.2.77"}, "same", True, id="same_mac"),
        pytest.param({CONF_HOST: "192.0.2.77"}, None, False, id="other_device"),
    ],
)
async def test_device_shared_with_tplink(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    tplink_data: dict[str, Any],
    tplink_unique_id: str | None,
    warned: bool,
) -> None:
    """Test the warning about a device the TP-Link Smart Home integration also has."""
    MockConfigEntry(
        domain=TPLINK_DOMAIN,
        data=tplink_data,
        unique_id=mock_config_entry.unique_id
        if tplink_unique_id
        else "02:00:00:00:77:77",
    ).add_to_hass(hass)

    await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert ("TP-Link Smart Home integration" in caplog.text) is warned


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_remove_config_entry_device(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test that only a device the entry does not report can be removed by hand."""
    hub, camera = dr.async_entries_for_config_entry(device_registry, ENTRY_ID)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={FORMER_CAMERA}
    )

    assert not await async_remove_config_entry_device(hass, init_integration, hub)
    assert not await async_remove_config_entry_device(hass, init_integration, camera)
    assert await async_remove_config_entry_device(hass, init_integration, former)

    assert await hass.config_entries.async_unload(ENTRY_ID)
    assert await async_remove_config_entry_device(hass, init_integration, camera)


@pytest.mark.parametrize(
    ("fail", "state", "key", "placeholders", "sources"),
    [
        (
            _refuse_account,
            ConfigEntryState.SETUP_ERROR,
            "invalid_auth",
            {},
            [SOURCE_REAUTH],
        ),
        (
            _suspend_logins,
            ConfigEntryState.SETUP_RETRY,
            "login_suspended",
            {"minutes": "29"},
            [],
        ),
        (_drop_connection, ConfigEntryState.SETUP_RETRY, "cannot_connect", {}, []),
        (_answer_garbage, ConfigEntryState.SETUP_RETRY, "invalid_response", {}, []),
        (
            _refuse_identity,
            ConfigEntryState.SETUP_RETRY,
            "method_refused",
            {"method": "getDeviceInfo", "code": str(REFUSED)},
            [],
        ),
        (
            _refuse_first_read,
            ConfigEntryState.SETUP_RETRY,
            "method_refused",
            {"method": "getDeviceInfo", "code": str(REFUSED)},
            [],
        ),
    ],
)
async def test_setup_failure(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    fail: Callable[[PassthroughWire, FakeDevice], None],
    state: ConfigEntryState,
    key: str,
    placeholders: dict[str, str],
    sources: list[str],
) -> None:
    """Test each failure of a setup, its translated reason and what follows."""
    fail(camera_wire, fake_device)

    await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is state
    assert mock_config_entry.error_reason_translation_key == key
    assert mock_config_entry.error_reason_translation_placeholders == placeholders
    assert flow_sources(hass) == sources
    assert not hass.states.async_all()


async def test_setup_closes_connection_when_first_read_fails(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
) -> None:
    """Test that a device connected by a setup that fails is not left open."""
    _refuse_first_read(camera_wire, fake_device)

    with patch(
        f"custom_components.{DOMAIN}.client.protocol.TapoKasaProtocol.async_close",
        autospec=True,
    ) as close:
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    close.assert_awaited_once()


async def test_setup_waits_for_suspended_logins(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test that a setup is not tried again before the device accepts logins."""
    camera_wire.blocked = SUSPENSION
    await setup_integration(hass, mock_config_entry)
    attempts = len(camera_wire.logins)

    camera_wire.blocked = 0
    await advance(hass, freezer, timedelta(seconds=SUSPENSION - 60))
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert len(camera_wire.logins) == attempts

    await advance(hass, freezer, timedelta(seconds=120))
    assert mock_config_entry.state is ConfigEntryState.LOADED


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_setup_unsupported_family(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a device of a family the integration does not drive."""
    fake_device.set(
        "get_device_info",
        fake_device.responses["get_device_info"] | {"type": "SMART.TAPOPLUG"},
    )

    with patch(PROBE, AsyncMock()) as probe:
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.error_reason_translation_key == "unsupported_device"
    probe.assert_not_awaited()


async def test_setup_identifies_device_whose_login_scheme_changed(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
) -> None:
    """Test that the parameters of a device updated to another scheme are renewed."""
    camera_wire.spake_only = True
    discovery.result = CAMERA_SPAKE

    async def identify(*args: Any, **kwargs: Any) -> TapoKasaProbe:
        """Identify the device, which speaks its new scheme from then on.

        The HTTP mock does not tell the ports of a host apart, so the fake
        of the new scheme takes the place of the one that turned the former
        login down.
        """
        aioclient_mock.clear_requests()
        TpapWire(aioclient_mock, fake_device, host=HOST, password=PASSWORD)
        return await async_probe(*args, **kwargs)

    with patch(PROBE, side_effect=identify) as probe:
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    probe.assert_awaited_once()
    assert probe.await_args.args[1:] == (HOST,)
    assert probe.await_args.kwargs == {"port": None}
    stored = mock_config_entry.data[CONF_CONNECTION]
    assert CONF_HOST not in stored
    assert stored["encryption"] == TapoKasaEncryption.TPAP
    assert (
        TapoKasaConnection.from_dict({**stored, CONF_HOST: HOST})
        == mock_config_entry.runtime_data.device.connection
    )
    assert mock_config_entry.data == entry_data(TapoKasaEncryption.PASSTHROUGH) | {
        CONF_CONNECTION: stored
    }
    assert hass.states.get("switch.living_room_camera_led").state == STATE_ON


@pytest.mark.parametrize("announced", WEAK_ANNOUNCEMENTS)
async def test_identification_keeps_login_generation(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    discovery: DiscoveryWire,
    announced: JsonObject,
) -> None:
    """Test a camera that steers its identification to a weaker login.

    It turns the login down as SPAKE2+ firmware would, then announces older
    login generations and invites the MD5 form of the password, which can
    be replayed. The stored generation is kept, the password is never sent
    in that form and the refused login asks for the account again.
    """
    camera_wire.spake_only = True
    discovery.result = announced
    mock_config_entry.add_to_hass(hass)
    data = entry_data(TapoKasaEncryption.PASSTHROUGH)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data=data
        | {
            CONF_CONNECTION: data[CONF_CONNECTION]
            | {"login_version": SECURE_GENERATION}
        },
    )

    async def identify(*args: Any, **kwargs: Any) -> TapoKasaProbe:
        """Identify the camera, which invites the MD5 form from then on."""
        camera_wire.spake_only = camera_wire.secure = False
        return await async_probe(*args, **kwargs)

    with patch(PROBE, side_effect=identify) as probe:
        await hass.config_entries.async_setup(ENTRY_ID)
        await hass.async_block_till_done()

    probe.assert_awaited_once()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    assert flow_sources(hass) == [SOURCE_REAUTH]
    stored = mock_config_entry.data[CONF_CONNECTION]
    assert stored["encryption"] == TapoKasaEncryption.PASSTHROUGH
    assert stored["login_version"] == SECURE_GENERATION
    assert not any("hashed" in login for login in camera_wire.logins)


@pytest.mark.parametrize("encryption", [TapoKasaEncryption.TPAP])
@pytest.mark.parametrize("announced", WEAK_ANNOUNCEMENTS)
async def test_spake2p_device_keeps_secure_login(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    wire: TpapWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    announced: JsonObject,
) -> None:
    """Test a device known to speak SPAKE2+ that steers its login to the MD5 form.

    It names an unknown form of the password in the SPAKE2+ login, then
    announces the camera login of older generations. The device counts as
    speaking the secure generation, so the password is never sent in the
    MD5 form.
    """
    wire.extra_crypt = UNKNOWN_PASSWORD_FORM
    discovery.result = announced
    cameras: list[PassthroughWire] = []

    async def identify(*args: Any, **kwargs: Any) -> TapoKasaProbe:
        """Identify the device, which speaks the older camera login from then on."""
        aioclient_mock.clear_requests()
        cameras.append(PassthroughWire(aioclient_mock, fake_device, secure=False))
        return await async_probe(*args, **kwargs)

    with patch(PROBE, side_effect=identify):
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    assert flow_sources(hass) == [SOURCE_REAUTH]
    stored = mock_config_entry.data[CONF_CONNECTION]
    assert stored["encryption"] == TapoKasaEncryption.PASSTHROUGH
    assert stored["login_version"] == SECURE_GENERATION
    (camera,) = cameras
    assert camera.logins
    assert not any("hashed" in login for login in camera.logins)


async def test_setup_keeps_port_chosen_by_user(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    discovery: DiscoveryWire,
) -> None:
    """Test a device identified again on its own port, to no avail."""
    camera_wire.spake_only = True
    discovery.result = CAMERA
    mock_config_entry.add_to_hass(hass)
    data = entry_data(TapoKasaEncryption.PASSTHROUGH)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data=data
        | {CONF_CONNECTION: data[CONF_CONNECTION] | {CONF_PORT: FORWARDED_PORT}},
    )

    with patch(PROBE, wraps=async_probe) as probe:
        await hass.config_entries.async_setup(ENTRY_ID)
        await hass.async_block_till_done()

    probe.assert_awaited_once()
    assert probe.await_args.kwargs == {"port": FORWARDED_PORT}
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.error_reason_translation_key == "unsupported_device"
    assert mock_config_entry.data[CONF_CONNECTION][CONF_PORT] == FORWARDED_PORT


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_child_that_does_not_answer_at_setup(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a sleeping camera does not hold its hub back and is read later."""
    child = fake_device.children[HUB_CAMERA_ID]
    reported = child.responses["getDeviceInfo"]
    child.set("getDeviceInfo", REFUSED)

    await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get("switch.hallway_hub_led").state == STATE_ON
    assert hass.states.get("switch.garden_camera_led") is None
    assert (
        device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID).name
        == "Garden camera"
    )

    child.set("getDeviceInfo", reported)
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert hass.states.get("switch.garden_camera_led").state == STATE_ON
