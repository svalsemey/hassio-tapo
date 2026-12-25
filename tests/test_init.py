"""Tests of the setup and unload of the Tapo / Kasa integration."""

import asyncio
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import timedelta
from functools import partial
from http import HTTPStatus
import json
import logging
from pathlib import Path
from typing import Any, Final
from unittest.mock import AsyncMock, patch

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import _PLATFORMS
from custom_components.tapo_kasa.client import (
    KLAP_HTTPS_PORT,
    KLAP_PORT,
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaProbe,
    TapoKasaTriggerLog,
    async_probe,
    async_probe_spake,
    catalog,
)
from custom_components.tapo_kasa.client.const import LOCKOUT_DELAY
from custom_components.tapo_kasa.const import (
    BATTERY_UPDATE_INTERVAL,
    CHILD_REMOVAL_LISTS,
    CONF_CONNECTION,
    CONF_KIND,
    DOMAIN,
    EVENT_MAX_DELAY,
    EVENT_MIN_DELAY,
    HUB_UPDATE_INTERVAL,
)
from custom_components.tapo_kasa.coordinator import TapoKasaConfigEntry
from custom_components.tapo_kasa.hub_events import TapoKasaHubEvents
from custom_components.tapo_kasa.issues import TapoKasaIssue, async_raise_issue
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant.typing import WebSocketGenerator
from syrupy.assertion import SnapshotAssertion

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.const import (
    CONF_DEVICE_ID,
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
from homeassistant.setup import async_setup_component

from .conftest import (
    ACCOUNT,
    ATTEMPTS,
    ENTRY_ID,
    GARDEN_APART,
    GENERAL_HUB,
    HOURLY_REFRESHES,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    HUB_SENSOR_ID,
    NO_SUCH_METHOD,
    REFUSED,
    SUSPENSION,
    advance,
    async_set_up_entities,
    connection_of,
    entered_states,
    entry_data,
    fixtures_to_set_up,
    flow_sources,
    setup_integration,
    until_held,
    wire_of,
)
from .fake_device import (
    CHILD_LIST,
    COMPONENT_LIST,
    FakeDevice,
    FakeResponse,
    general_entries,
)
from .wire_aes import AesWire
from .wire_discovery import (
    CAMERA,
    CAMERA_SPAKE,
    HUB as KEY_EXCHANGE_ANNOUNCEMENT,
    HUB_KLAP,
    HUB_SPAKE,
    KASA_HUB_SPAKE,
    DiscoveryWire,
)
from .wire_klap import HANDSHAKE1, HTML_PAGE, KlapWire
from .wire_passthrough import HOST, PASSWORD, PassthroughWire
from .wire_tpap import REGISTER, TpapWire

# Functions of the integration that identify a device again, in full or by
# asking it for the SPAKE2+ login alone.
PROBE: Final = f"custom_components.{DOMAIN}.async_probe"
SPAKE_PROBE: Final = f"custom_components.{DOMAIN}.async_probe_spake"

# Paths of the first exchange of a KLAP handshake and of the key exchange of
# the older SMART firmware, and the code by which that firmware turns the key
# exchange down once it expects the SPAKE2+ login.
KLAP_HANDSHAKE: Final = "/app/handshake1"
KEY_EXCHANGE: Final = "/app"
UNKNOWN_CREDENTIALS: Final = 1003

# Translated reason logged for a paired camera that refuses its identity
# read with the code of invalid arguments.
UNAVAILABLE_REASON: Final = (
    "The device refused the values sent with the request getDeviceInfo"
)

# Answer of a hub to the discover request of the SPAKE2+ login while its
# Third-Party Compatibility setting keeps the scheme it announces: no offer,
# and no preference for that login.
OLDER_SCHEME_KEPT: Final = {
    "error_code": 0,
    "result": {"sub_method": "discover", "tpap_preferred": False},
}

# Port a user chose for a device reached through a forwarded port.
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
HUB_SENSOR: Final = (DOMAIN, f"{ENTRY_ID}_{HUB_SENSOR_ID}")
FORMER_CAMERA: Final = (DOMAIN, f"{ENTRY_ID}_former")

# Identifier of the registry device of the first camera the camera hub that
# lists cameras apart from its child list lists that way.
GARDEN_CAMERA: Final = (DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}")

# Texts of the translated exceptions, by translation key.
MESSAGES: Final = json.loads(
    (
        Path(__file__).parents[1] / "custom_components" / DOMAIN / "strings.json"
    ).read_text(encoding="utf-8")
)["exceptions"]

# Logger of the websocket API of Home Assistant, which logs the failure of a
# command.
WEBSOCKET_LOGGER: Final = "homeassistant.components.websocket_api"

# Entity of the camera paired with the hub, which shows whether the camera
# has entities.
CAMERA_LED: Final = "switch.garden_camera_led"

# Repair issue the events of the test entry raise when they keep failing.
ISSUE_ID: Final = f"onvif_unavailable_{ENTRY_ID}"

# Repair issue of a device of the test entry whose login scheme the client
# cannot use.
LOGIN_SCHEME_ISSUE: Final = f"login_scheme_{ENTRY_ID}"

# Fixture of a hub of the SMART family, which logs in with KLAP, of one on
# the key exchange of older firmware, and of one with enough children for
# its child list to come in several pages.
SMART_HUB: Final = "hub_h100_klap"
KEY_EXCHANGE_HUB: Final = "hub_h100"
PAGED_HUB: Final = "hub_h100_paged"

# Reads a hub of the SMART family answers at its setup besides its child list
# and the component list of its children: its identity, components and
# pairing list, which the connection reads in one batch, its identity again
# with the child list in the state poll of its first refresh, then each read
# of its own entities, once.
SMART_HUB_CONNECTION: Final = ("get_device_info", "component_nego", "get_pair_list")
SMART_HUB_STATE: Final = "get_device_info"
SMART_HUB_READS: Final = (
    "get_alarm_configure",
    "get_support_alarm_type_list",
    "get_led_info",
    "get_connect_cloud_state",
    "get_device_time",
    "get_fw_download_state",
    "get_auto_update_info",
    "get_device_load_info",
    "get_latest_fw",
)

# Seconds the setup of a hub may take, far more than its reads need, so that
# a setup that waits for a device that never answers fails instead of
# hanging.
SETUP_LIMIT: Final = 10

# Address of the troubleshooting steps of a device that refuses local logins.
TROUBLESHOOTING: Final = "https://github.com/svalsemey/hassio-tapo-kasa#troubleshooting"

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

# What a device answers in place of a sensor hub announces to steer its login
# to the key exchange of older firmware, which hands it the password: that
# key exchange without a login version, or with the one of the SHA-1 digest
# of the password, and no announcement at all, which leaves the
# identification to HTTP, where only the key exchange is answered.
KEY_EXCHANGE_ANNOUNCEMENTS: Final = [
    pytest.param(
        KEY_EXCHANGE_ANNOUNCEMENT
        | {
            "mgt_encrypt_schm": {
                key: value
                for key, value in KEY_EXCHANGE_ANNOUNCEMENT["mgt_encrypt_schm"].items()
                if key != "lv"
            }
        },
        id="no_login_version",
    ),
    pytest.param(KEY_EXCHANGE_ANNOUNCEMENT, id="digest_login_version"),
    pytest.param(None, id="http"),
]

# Code by which a device of the SMART family refuses every setting of the
# SPAKE2+ login the client offers.
SPAKE2P_REFUSED: Final = -2201

# Unknown form of the password a device names in the SPAKE2+ login.
UNKNOWN_PASSWORD_FORM: Final = {"type": "password_authkey", "params": {}}

# Seconds between the setups of a hub that keeps refusing the logins of
# local applications: half a minute until the wait of Home Assistant, which
# doubles at each failed setup from five seconds, is longer, then that wait,
# up to its limit of ten minutes.
COMPATIBILITY_WAITS: Final = (30, 30, 30, 40, 80, 160, 320, 600, 600)

# States an entry enters in a setup that fails and is tried again later, and
# in one that succeeds.
SETUP_RETRIED: Final = [
    ConfigEntryState.SETUP_IN_PROGRESS,
    ConfigEntryState.SETUP_RETRY,
]
SETUP_LOADED: Final = [ConfigEntryState.SETUP_IN_PROGRESS, ConfigEntryState.LOADED]

# Entry of the TP-Link Smart Home integration, as it stores a device.
TPLINK_DOMAIN: Final = "tplink"

# Synthetic identifier and MAC address of a hub set up in the TP-Link Smart
# Home integration, which registers the devices paired with it under its entry.
TPLINK_HUB_ID: Final = "7B" * 20
TPLINK_HUB_MAC: Final = "02:00:00:00:77:77"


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


def _turn_klap_away(wire: KlapWire | TpapWire) -> None:
    """Make a KLAP device answer the handshake as when it turns local logins away."""
    assert isinstance(wire, KlapWire)
    wire.refusal = HTTPStatus.FORBIDDEN


def _turn_spake2p_away(wire: KlapWire | TpapWire) -> None:
    """Make a SPAKE2+ device refuse every setting of the login the client offers."""
    assert isinstance(wire, TpapWire)
    wire.script(REGISTER, {"error_code": SPAKE2P_REFUSED})


def _drop_spake2p_login(wire: TpapWire) -> None:
    """Make every SPAKE2+ login break the connection once the offer was read."""
    wire.script(REGISTER, *[ClientConnectionError()] * 10)


def _refuse_spake2p_proof(wire: TpapWire) -> None:
    """Make the SPAKE2+ login refuse the proof of the password of the entry."""
    wire.password = "other"


async def _async_set_up_twice(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    entry: MockConfigEntry,
    again: Callable[[], None] | None = None,
) -> None:
    """Set an added entry up, then once more, the device changed in between if needed.

    The first setup that fails to identify the device again raises no
    repair issue about its login scheme: the device may be starting.
    """
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE) is None
    if again is not None:
        again()
    assert not await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
async def test_setup_and_unload(
    hass: HomeAssistant, init_integration: TapoKasaConfigEntry
) -> None:
    """Test that an entry is set up, then unloaded with its connection closed.

    The coordinator of the device reached directly comes first, then those
    of the devices paired with it, and only a hub has a poller of the
    trigger logs of its children.
    """
    assert init_integration.state is ConfigEntryState.LOADED
    runtime = init_integration.runtime_data
    device = runtime.device
    assert [*runtime.coordinators] == [
        device.info.device_id,
        *(child.info.device_id for child in device.children),
    ]
    assert isinstance(runtime.triggers, TapoKasaHubEvents) is (
        device.info.kind is TapoKasaDeviceKind.HUB
    )

    with patch.object(
        device.protocol, "async_close", wraps=device.protocol.async_close
    ) as close:
        assert await hass.config_entries.async_unload(ENTRY_ID)
        await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.NOT_LOADED
    close.assert_awaited_once_with()
    assert {state.state for state in hass.states.async_all()} <= {STATE_UNAVAILABLE}


@pytest.mark.parametrize("fixture_name", [SMART_HUB, HUB_FIXTURE, "camera_c225"])
async def test_setup_leaves_the_entry_data_alone(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the setup writes nothing in the data of the entry.

    The kind and the identifier the entry keeps are those the login of a
    flow stored: a setup whose device reports others leaves them as they
    are, together with the rest of the data.
    """
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data=mock_config_entry.data
        | {CONF_KIND: TapoKasaDeviceKind.CHIME, CONF_DEVICE_ID: "0E" * 20},
    )
    data = mock_config_entry.data
    assert data[CONF_DEVICE_ID] != fake_device.device_id

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.data is data


async def test_remove_entry(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    tmp_path: Path,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that removing an entry deletes its repair issues and its cached recordings.

    The cache of another entry stays.
    """
    hass.config.config_dir = str(tmp_path)
    await setup_integration(hass, mock_config_entry)
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ID,
        config_entry_id=ENTRY_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="onvif_failed",
    )
    async_raise_issue(
        hass,
        TapoKasaIssue.SD_CARD,
        entry_id=ENTRY_ID,
        identifier=ENTRY_ID,
        name=mock_config_entry.title,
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
    assert issue_registry.async_get_issue(DOMAIN, f"sd_card_{ENTRY_ID}") is None
    assert not cached.parent.exists()
    assert other.exists()


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
@pytest.mark.usefixtures("init_integration")
async def test_devices(
    device_registry: dr.DeviceRegistry,
    fake_device: FakeDevice,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the devices registered for every device and the devices it pairs.

    A sub-GHz device, which speaks the SMART vocabulary behind its hub, has
    no network address: what it reports as its MAC address would merge it
    with devices of other entries. Every other device has its MAC address.
    """
    devices = dr.async_entries_for_config_entry(device_registry, ENTRY_ID)
    sub_ghz = {
        (DOMAIN, f"{ENTRY_ID}_{child_id}")
        for child_id, child in fake_device.children.items()
        if child.dialect is TapoKasaDialect.SMART
    }

    assert devices == snapshot
    assert [not device.connections for device in devices] == [
        bool(device.identifiers & sub_ghz) for device in devices
    ]
    assert [device.via_device_id for device in devices] == [
        None,
        *[devices[0].id] * (len(devices) - 1),
    ]


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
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


@pytest.mark.parametrize("fixture_name", fixtures_to_set_up())
@pytest.mark.parametrize(("platforms", "stream_account"), [(list(_PLATFORMS), True)])
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "log_hunt")
async def test_every_fixture_with_every_platform(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that every fixture sets up with every platform, cleanly and steadily.

    The checks every platform test needs hold on every device, and no record
    of the setup and of the refresh that follows holds a secret.
    """
    assert await async_set_up_entities(hass, freezer, caplog, mock_config_entry)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_former_device_removed(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a device the entry no longer reports leaves the registry.

    It stays until as many complete child lists as the client waits for
    before it removes a child missed it, and the registry is then asked to
    remove it, not to detach the entry from it.
    """
    mock_config_entry.add_to_hass(hass)
    device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={FORMER_CAMERA}
    )

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    for _ in range(CHILD_REMOVAL_LISTS - 1):
        assert device_registry.async_get_devices(identifiers={FORMER_CAMERA})
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert [
        device.identifiers
        for device in dr.async_entries_for_config_entry(device_registry, ENTRY_ID)
    ] == [{HUB}, {HUB_CAMERA}, {HUB_SENSOR}]
    assert not device_registry.async_get_devices(identifiers={FORMER_CAMERA})
    assert "remove_config_entry_id" not in caplog.text


@pytest.mark.parametrize(
    "fixture_name", ["hub_h500", HUB_FIXTURE, SMART_HUB, GENERAL_HUB]
)
async def test_hub_set_up_without_any_list(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a hub that answers both of its child reads with their counters alone.

    Its entry sets up cleanly with the hub alone, whatever the devices its
    fixture pairs, and stays so: the answers tell nothing of the devices.
    Only the cameras a hub lists apart from its child list, which a list of
    their own read in full names, join the hub.
    """
    for method in (
        CHILD_LIST[fake_device.dialect],
        COMPONENT_LIST[fake_device.dialect],
    ):
        fake_device.set(method, {"start_index": 0, "sum": 0})
    apart = [entry["device_id"] for entry in general_entries(fake_device.responses)]

    assert await async_set_up_entities(hass, freezer, caplog, mock_config_entry)
    for _ in range(CHILD_REMOVAL_LISTS):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert [
        device.identifiers
        for device in dr.async_entries_for_config_entry(device_registry, ENTRY_ID)
    ] == [{HUB}, *({(DOMAIN, f"{ENTRY_ID}_{device_id}")} for device_id in apart)]
    assert [*mock_config_entry.runtime_data.coordinators] == [
        fake_device.device_id,
        *apart,
    ]


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_children_kept_while_the_hub_lists_nothing(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the devices of a hub stay while it answers its list without it.

    However many such answers come in a row, the devices keep their
    coordinators and their registry entries.
    """
    coordinators = dict(init_integration.runtime_data.coordinators)
    devices = dr.async_entries_for_config_entry(device_registry, ENTRY_ID)
    fake_device.set(CHILD_LIST[fake_device.dialect], {"start_index": 0, "sum": 0})

    for _ in range(CHILD_REMOVAL_LISTS + 1):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert init_integration.runtime_data.coordinators == coordinators
    assert dr.async_entries_for_config_entry(device_registry, ENTRY_ID) == devices


@pytest.mark.parametrize(
    ("tplink_data", "tplink_unique_id", "owner", "warned"),
    [
        pytest.param({CONF_HOST: HOST}, None, None, True, id="same_host"),
        pytest.param({CONF_HOST: "192.0.2.77"}, "same", None, True, id="same_mac"),
        pytest.param(
            {CONF_HOST: "192.0.2.77"}, None, TPLINK_DOMAIN, True, id="tplink_device"
        ),
        pytest.param(
            {CONF_HOST: "192.0.2.77"}, None, "disabled", False, id="disabled_entry"
        ),
        pytest.param({CONF_HOST: "192.0.2.77"}, None, "other", False, id="elsewhere"),
        pytest.param({CONF_HOST: "192.0.2.77"}, None, None, False, id="other_device"),
    ],
)
async def test_device_shared_with_tplink(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
    tplink_data: dict[str, Any],
    tplink_unique_id: str | None,
    owner: str | None,
    warned: bool,
) -> None:
    """Test the warning about a device the TP-Link Smart Home integration also has.

    The device is recognised by the host or the MAC address of an entry of
    that integration, or by its identifier on a registry device that an
    enabled entry of that integration owns, as the entry of a hub owns the
    cameras paired with it. Such a camera is registered as that integration
    registers it: under its identifier, linked to the hub and without a MAC
    address. A registry device with that identifier that another integration
    owns counts for nothing.
    """
    tplink = MockConfigEntry(
        domain=TPLINK_DOMAIN,
        data=tplink_data,
        unique_id=mock_config_entry.unique_id if tplink_unique_id else TPLINK_HUB_MAC,
        disabled_by=ConfigEntryDisabler.USER if owner == "disabled" else None,
    )
    tplink.add_to_hass(hass)
    if owner is not None:
        if owner == "other":
            (holder := MockConfigEntry(domain="other")).add_to_hass(hass)
        else:
            holder = tplink
        hub = device_registry.async_get_or_create(
            config_entry_id=holder.entry_id,
            identifiers={(TPLINK_DOMAIN, TPLINK_HUB_ID)},
            connections={(dr.CONNECTION_NETWORK_MAC, TPLINK_HUB_MAC)},
        )
        device_registry.async_get_or_create(
            config_entry_id=holder.entry_id,
            identifiers={(TPLINK_DOMAIN, fake_device.device_id)},
            via_device_id=hub.id,
        )

    await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert ("TP-Link Smart Home integration" in caplog.text) is warned


async def _async_remove(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_entry: dr.DeviceEntry,
) -> JsonObject:
    """Ask Home Assistant to delete a registry device as its device page does.

    Return the answer of the websocket command.
    """
    assert await async_setup_component(hass, "config", {})
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "config/device_registry/remove", "device_id": device_entry.id}
    )
    answer: JsonObject = await client.receive_json()
    await hass.async_block_till_done()
    return answer


def _assert_refused(
    caplog: pytest.LogCaptureFixture,
    answer: JsonObject,
    key: str,
    **placeholders: str,
) -> None:
    """Check that a deletion was refused with its translated reason.

    The user reads the reason in English or in the language of the
    frontend. Home Assistant logs each refusal at error level as the
    failure of the command, without a traceback, and nothing else is logged
    at warning level or above but the slow steps of the frozen clock.
    """
    assert not answer["success"]
    assert answer["error"] == {
        "code": "home_assistant_error",
        "message": MESSAGES[key]["message"].format(**placeholders),
        "translation_domain": DOMAIN,
        "translation_key": key,
        "translation_placeholders": placeholders,
    }
    logged = [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING and record.name != "asyncio"
    ]
    assert all(
        record.name.startswith(WEBSOCKET_LOGGER)
        and record.levelno == logging.ERROR
        and record.exc_info is None
        for record in logged
    )
    assert answer["error"]["message"] in logged[-1].getMessage()


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("secret_hunt")
async def test_root_device_never_removed(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test that the device reached directly cannot be removed by hand.

    It stands for the entry, loaded or not, and the refusal says to delete
    the entry instead, with the name the user gave the device if any.
    """
    hub = device_registry.async_get_device_by_identifier(HUB, ENTRY_ID)

    _assert_refused(
        caplog,
        await _async_remove(hass, hass_ws_client, hub),
        "remove_root_device",
        device="Hallway hub",
    )
    assert await hass.config_entries.async_unload(ENTRY_ID)
    hub = device_registry.async_update_device(hub.id, name_by_user="Entrance hub")
    _assert_refused(
        caplog,
        await _async_remove(hass, hass_ws_client, hub),
        "remove_root_device",
        device="Entrance hub",
    )
    assert device_registry.async_get(hub.id) is not None


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("secret_hunt")
async def test_listed_child_not_removed(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a device the hub lists cannot be removed by hand.

    The refusal tells how to unpair it: with its Unpair device button or in
    the Tapo app for a sub-GHz device, in the Tapo app for a camera, which
    has no such button. The names are those the user gave, if any. The entry
    keeps the coordinator and the registry device of each device as they
    were. A list that misses another device leaves a device it holds listed
    all the same.
    """
    coordinators = init_integration.runtime_data.coordinators
    kept = dict(coordinators)
    camera = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    sensor = device_registry.async_get_device_by_identifier(HUB_SENSOR, ENTRY_ID)

    _assert_refused(
        caplog,
        await _async_remove(hass, hass_ws_client, camera),
        "remove_paired_camera",
        device="Garden camera",
        hub="Hallway hub",
    )
    _assert_refused(
        caplog,
        await _async_remove(hass, hass_ws_client, sensor),
        "remove_paired_device",
        device="Cellar sensor",
        hub="Hallway hub",
    )
    assert coordinators == kept

    fake_device._edit(
        CHILD_LIST[fake_device.dialect],
        catalog.CHILD_LIST_KEY,
        lambda entries: [
            entry for entry in entries if entry["device_id"] != HUB_CAMERA_ID
        ],
    )
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    device_registry.async_update_device(
        device_registry.async_get_device_by_identifier(HUB, ENTRY_ID).id,
        name_by_user="Entrance hub",
    )
    sensor = device_registry.async_update_device(sensor.id, name_by_user="Basement")

    _assert_refused(
        caplog,
        await _async_remove(hass, hass_ws_client, sensor),
        "remove_paired_device",
        device="Basement",
        hub="Entrance hub",
    )
    assert coordinators[HUB_SENSOR_ID] is kept[HUB_SENSOR_ID]
    assert device_registry.async_get(sensor.id) is not None


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.usefixtures("secret_hunt")
async def test_camera_listed_apart_not_removed(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test that a camera the hub lists apart from its child list cannot be removed.

    The refusal says to remove it from the hub in the Tapo app.
    """
    camera = device_registry.async_get_device_by_identifier(GARDEN_CAMERA, ENTRY_ID)

    _assert_refused(
        caplog,
        await _async_remove(hass, hass_ws_client, camera),
        "remove_listed_camera",
        device="Garden camera",
        hub="Hallway base",
    )
    assert GARDEN_APART in init_integration.runtime_data.coordinators


async def _async_set_up_again(
    hass: HomeAssistant, fake_device: FakeDevice, answers: Mapping[str, FakeResponse]
) -> None:
    """Set the entry up again, as after a restart, with new answers of the hub.

    The registry devices the earlier setup registered stay, as they do in
    the registry Home Assistant stores.
    """
    assert await hass.config_entries.async_unload(ENTRY_ID)
    for method, answer in answers.items():
        fake_device.set(method, answer)
    assert await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("fixture_name", "method", "identifier"),
    [
        pytest.param(
            HUB_FIXTURE, CHILD_LIST[TapoKasaDialect.CAMERA], HUB_SENSOR, id="sensor"
        ),
        pytest.param(
            HUB_FIXTURE, CHILD_LIST[TapoKasaDialect.CAMERA], HUB_CAMERA, id="camera"
        ),
        pytest.param(
            GENERAL_HUB, catalog.GENERAL_CAMERAS.method, GARDEN_CAMERA, id="apart"
        ),
    ],
)
@pytest.mark.usefixtures("secret_hunt")
async def test_child_removed_once_its_list_tells_nothing(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
    method: str,
    identifier: tuple[str, str],
) -> None:
    """Test a device removed by hand once its hub answers its list without the list.

    A camera hub answers its child list so once its last device is
    unpaired, with the Unpair device button or in the Tapo app, and its list
    of the cameras it lists apart once the last of them is removed from it.
    Such an answer tells nothing of the devices, so the client keeps the list
    it read in full before, which still holds the device, and the list of
    the cameras listed apart is held back as a failed read, asked again once
    its hold passed. The hub cannot tell whether it still lists the device:
    the device can be removed, and stays away however many such answers
    come, until a list read in full holds it again.
    """
    coordinators = init_integration.runtime_data.coordinators
    device_id = identifier[1].removeprefix(f"{ENTRY_ID}_")
    listing = fake_device.responses[method]
    fake_device.set(method, {"start_index": 0, "sum": 0})
    await advance(hass, freezer)
    device_entry = device_registry.async_get_device_by_identifier(identifier, ENTRY_ID)
    assert device_entry is not None
    assert device_id in coordinators

    assert (await _async_remove(hass, hass_ws_client, device_entry))["success"]
    assert device_id not in coordinators
    for _ in range(CHILD_REMOVAL_LISTS + 1):
        await advance(hass, freezer)
        assert device_id not in coordinators
        assert (
            device_registry.async_get_device_by_identifier(identifier, ENTRY_ID) is None
        )

    fake_device.set(method, listing)
    await advance(hass, freezer, timedelta(hours=1))

    assert device_id in coordinators
    assert device_registry.async_get_device_by_identifier(identifier, ENTRY_ID)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("secret_hunt")
async def test_child_of_hub_without_list_since_setup_removed(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test devices the hub has not listed in full since setup removed by hand.

    The devices an earlier setup registered keep their registry entries,
    without any coordinator, while the hub answers both of its child reads
    with their counters alone since the setup. The hub cannot tell whether
    it still pairs them, so the user may remove them, as any other registry
    device of the entry. Once the hub lists its devices in full, those it
    still pairs come back.
    """
    full = {
        method: fake_device.responses[method]
        for method in (
            CHILD_LIST[fake_device.dialect],
            COMPONENT_LIST[fake_device.dialect],
        )
    }
    camera = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    sensor = device_registry.async_get_device_by_identifier(HUB_SENSOR, ENTRY_ID)

    await _async_set_up_again(
        hass, fake_device, {method: {"start_index": 0, "sum": 0} for method in full}
    )
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={FORMER_CAMERA}
    )

    assert [*init_integration.runtime_data.coordinators] == [fake_device.device_id]
    for device_entry in (camera, sensor, former):
        assert (await _async_remove(hass, hass_ws_client, device_entry))["success"]
        assert device_registry.async_get(device_entry.id) is None

    for method, answer in full.items():
        fake_device.set(method, answer)
    await advance(hass, freezer)

    assert [*init_integration.runtime_data.coordinators] == [
        fake_device.device_id,
        HUB_CAMERA_ID,
        HUB_SENSOR_ID,
    ]
    for identifier in (HUB_CAMERA, HUB_SENSOR):
        assert device_registry.async_get_device_by_identifier(identifier, ENTRY_ID)


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.usefixtures("secret_hunt")
async def test_camera_listed_apart_without_list_since_setup_removed(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera listed apart removed by hand before that list is read again.

    The cameras an earlier setup registered keep their registry entries
    while the hub answers the list of these cameras without it since the
    setup, and the user may remove one. A list read in full that misses it
    brings it no coordinator back, although this hub never answers its
    child list in full, while the cameras the list holds get theirs.
    """
    method = catalog.GENERAL_CAMERAS.method
    listed = [*general_entries(fake_device.responses)]
    camera = device_registry.async_get_device_by_identifier(GARDEN_CAMERA, ENTRY_ID)

    await _async_set_up_again(hass, fake_device, {method: {}})

    assert [*init_integration.runtime_data.coordinators] == [fake_device.device_id]
    assert (await _async_remove(hass, hass_ws_client, camera))["success"]
    assert device_registry.async_get(camera.id) is None

    kept = [entry for entry in listed if entry["device_id"] != GARDEN_APART]
    fake_device.set(method, catalog.nest(*catalog.GENERAL_LIST_PATH, value=kept))
    await advance(hass, freezer)

    assert [*init_integration.runtime_data.coordinators] == [
        fake_device.device_id,
        *(entry["device_id"] for entry in kept),
    ]
    assert (
        device_registry.async_get_device_by_identifier(GARDEN_CAMERA, ENTRY_ID) is None
    )


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR]])
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "log_hunt")
async def test_cameras_listed_apart_out_of_reach_while_their_list_is_refused(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the cameras listed apart of a hub set up again that refuses their list.

    The hub refuses the list as a request it does not know at the
    connection, and so does not have it until the entry is set up again:
    the cameras an earlier setup registered keep their registry devices,
    with their entities unavailable, and get no coordinator however long
    the entry runs, the hub not being asked again, nor are they removed.
    The user may delete one: a new setup that reads the list brings it
    back, and the other one with the registry device it kept.
    """
    method = catalog.GENERAL_CAMERAS.method
    listing = fake_device.responses[method]
    cameras = {
        entry["device_id"]: device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{ENTRY_ID}_{entry['device_id']}"), ENTRY_ID
        )
        for entry in general_entries(fake_device.responses)
    }
    garden, porch = cameras.values()
    shown = {
        camera.id: [
            entity.entity_id
            for entity in er.async_entries_for_device(entity_registry, camera.id)
        ]
        for camera in cameras.values()
    }
    assert all(shown.values())

    await _async_set_up_again(hass, fake_device, {method: NO_SUCH_METHOD})

    assert init_integration.runtime_data.device.general_refused
    assert [*init_integration.runtime_data.coordinators] == [fake_device.device_id]
    assert all(device_registry.async_get(camera.id) for camera in cameras.values())
    assert {
        hass.states.get(entity_id).state
        for entity_ids in shown.values()
        for entity_id in entity_ids
    } == {STATE_UNAVAILABLE}
    assert (await _async_remove(hass, hass_ws_client, garden))["success"]

    asked = len(fake_device.requests(method))
    for _ in range(HOURLY_REFRESHES):
        await advance(hass, freezer, timedelta(hours=1))

    assert len(fake_device.requests(method)) == asked
    assert [*init_integration.runtime_data.coordinators] == [fake_device.device_id]
    assert device_registry.async_get(garden.id) is None
    assert device_registry.async_get(porch.id) is not None
    assert {hass.states.get(entity_id).state for entity_id in shown[porch.id]} == {
        STATE_UNAVAILABLE
    }

    await _async_set_up_again(hass, fake_device, {method: listing})

    assert not init_integration.runtime_data.device.general_refused
    assert [*init_integration.runtime_data.coordinators] == [
        fake_device.device_id,
        *cameras,
    ]
    assert all(
        device_registry.async_get_device_by_identifier(
            next(iter(camera.identifiers)), ENTRY_ID
        )
        for camera in cameras.values()
    )
    assert device_registry.async_get(porch.id) is not None
    assert STATE_UNAVAILABLE not in {
        hass.states.get(entity_id).state for entity_id in shown[porch.id]
    }


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("log_hunt")
async def test_unlisted_child_removed_without_list_apart(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a device the complete child list misses can be removed on its own.

    The hub answers the list of the cameras listed apart without it since
    the setup, which tells nothing of a device its coordinator stands for:
    the child list it comes from alone tells that the hub no longer lists
    it.
    """
    fake_device.set(catalog.GENERAL_CAMERAS.method, {})
    await setup_integration(hass, mock_config_entry)
    fake_device._edit(
        CHILD_LIST[fake_device.dialect],
        catalog.CHILD_LIST_KEY,
        lambda entries: [
            entry for entry in entries if entry["device_id"] != HUB_CAMERA_ID
        ],
    )
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    camera = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)

    assert mock_config_entry.runtime_data.device.general_state is not None
    assert (await _async_remove(hass, hass_ws_client, camera))["success"]
    assert HUB_CAMERA_ID not in mock_config_entry.runtime_data.coordinators
    assert device_registry.async_get(camera.id) is None


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("log_hunt")
async def test_unreported_device_removed(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test that a device the entry does not report can be removed by hand.

    A device the entry registered in the past and no longer reports has
    nothing left to drop, and an entry that is not loaded reports no device
    but the one reached directly.
    """
    camera = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={FORMER_CAMERA}
    )

    assert (await _async_remove(hass, hass_ws_client, former))["success"]
    assert device_registry.async_get(former.id) is None
    assert await hass.config_entries.async_unload(ENTRY_ID)
    assert (await _async_remove(hass, hass_ws_client, camera))["success"]
    assert device_registry.async_get(camera.id) is None


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_removed_child_comes_back_when_listed_again(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a child removed by hand while its hub misses it, then listed again.

    The client still holds the child when its hub lists it again, since fewer
    lists than it waits for missed it. The device and its entities come back
    all the same, and nothing of the child is read while it is removed.
    """
    assert await async_setup_component(hass, "config", {})
    method = CHILD_LIST[fake_device.dialect]
    listed = fake_device.responses[method]
    fake_device._edit(
        method,
        catalog.CHILD_LIST_KEY,
        lambda entries: [
            entry for entry in entries if entry["device_id"] != HUB_CAMERA_ID
        ],
    )
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    camera = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "config/device_registry/remove", "device_id": camera.id}
    )
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()

    assert HUB_CAMERA_ID not in init_integration.runtime_data.coordinators
    assert device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID) is None
    assert entity_registry.async_get(CAMERA_LED) is None
    assert hass.states.get(CAMERA_LED) is None
    reads = len(fake_device.children[HUB_CAMERA_ID].calls)
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID) is None
    assert len(fake_device.children[HUB_CAMERA_ID].calls) == reads

    fake_device.set(method, listed)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert HUB_CAMERA_ID in init_integration.runtime_data.coordinators
    back = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    assert back.name == "Garden camera"
    assert (
        back.via_device_id
        == device_registry.async_get_device_by_identifier(HUB, ENTRY_ID).id
    )
    assert entity_registry.async_get(CAMERA_LED).device_id == back.id
    assert hass.states.get(CAMERA_LED).state == STATE_ON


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
            "invalid_params",
            {"method": "getDeviceInfo"},
            [],
        ),
        (
            _refuse_first_read,
            ConfigEntryState.SETUP_RETRY,
            "invalid_params",
            {"method": "getDeviceInfo"},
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
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test that a setup is not tried again before the device accepts logins.

    Home Assistant starts no setup, and no login reaches the device, until
    the suspension the device tells has passed, then a single setup, which
    succeeds. A repair issue tells how long the logins are suspended, until
    then.
    """
    camera_wire.blocked = SUSPENSION
    states = entered_states(mock_config_entry)
    await setup_integration(hass, mock_config_entry)
    assert states == SETUP_RETRIED
    attempts = len(camera_wire.logins)
    issue = issue_registry.async_get_issue(DOMAIN, f"device_locked_{ENTRY_ID}")
    assert issue.translation_placeholders == {
        "name": "Living room camera",
        "minutes": "29",
    }

    camera_wire.blocked = 0
    await advance(hass, freezer, timedelta(seconds=SUSPENSION - 60))
    assert states == SETUP_RETRIED
    assert len(camera_wire.logins) == attempts

    await advance(hass, freezer, timedelta(seconds=120))
    assert states == SETUP_RETRIED + SETUP_LOADED
    assert issue_registry.async_get_issue(DOMAIN, f"device_locked_{ENTRY_ID}") is None


async def test_setup_waits_for_suspension_of_unknown_length(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test a setup that meets logins suspended for a length the device does not tell.

    Home Assistant starts no setup, and no login reaches the device, until
    the delay assumed for such a suspension has passed, then a single setup,
    which succeeds. The log tells once that the delay is assumed.
    """
    camera_wire.fail_login((HTTPStatus.OK, {"error_code": -40404}))
    states = entered_states(mock_config_entry)
    await setup_integration(hass, mock_config_entry)
    assert states == SETUP_RETRIED
    assert mock_config_entry.error_reason_translation_key == "login_suspended"
    assert mock_config_entry.error_reason_translation_placeholders == {"minutes": "30"}
    attempts = len(camera_wire.logins)

    await advance(hass, freezer, timedelta(seconds=LOCKOUT_DELAY - 60))
    assert states == SETUP_RETRIED
    assert len(camera_wire.logins) == attempts

    await advance(hass, freezer, timedelta(seconds=120))
    assert states == SETUP_RETRIED + SETUP_LOADED
    assert [
        record.levelno
        for record in caplog.records
        if "without telling for how long" in record.getMessage()
    ] == [logging.WARNING]


async def test_device_unreachable_since_setup(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test a device that does not answer a single setup attempt for hours.

    Every attempt extends the same outage, so the repair issue of an
    unreachable device is raised two hours after the first one, and deleted
    by the setup that reaches the device.
    """
    issue_id = f"device_unreachable_{ENTRY_ID}"
    camera_wire.fail_login(*[ClientConnectionError()] * 1000)
    await setup_integration(hass, mock_config_entry)
    for _ in range(11):
        await advance(hass, freezer, timedelta(minutes=10))
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    await advance(hass, freezer, timedelta(minutes=10))
    issue = issue_registry.async_get_issue(DOMAIN, issue_id)
    assert issue.translation_key == "device_unreachable"
    assert issue.translation_placeholders == {"name": mock_config_entry.title}

    camera_wire._login_script.clear()
    await advance(hass, freezer, timedelta(minutes=10))
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_setup_unsupported_family(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a device of a family the integration does not drive.

    It is not identified again, and no repair issue blames its login.
    """
    fake_device.set(
        "get_device_info",
        fake_device.responses["get_device_info"] | {"type": "SMART.TAPOPLUG"},
    )

    with patch(PROBE, AsyncMock()) as probe:
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.error_reason_translation_key == "unsupported_device"
    probe.assert_not_awaited()
    assert not issue_registry.issues


@pytest.mark.parametrize(
    ("firmware", "announced"),
    [("spake_only", CAMERA_SPAKE), ("turned_away", CAMERA)],
    ids=["offered", "discover_refused"],
)
async def test_setup_identifies_device_whose_login_scheme_changed(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    firmware: str,
    announced: JsonObject,
) -> None:
    """Test that the parameters of a device updated to another scheme are renewed.

    The device names the SPAKE2+ login when it refuses its stored one, so it
    is asked for that login alone, without the full identification. A
    camera that refuses the discover request takes the usual settings.
    """
    setattr(camera_wire, firmware, True)
    discovery.result = announced

    async def offer(*args: Any, **kwargs: Any) -> TapoKasaConnection | None:
        """Ask the device for the SPAKE2+ login, which it speaks from then on.

        The HTTP mock does not tell the ports of a host apart, so the fake
        of the new scheme takes the place of the one that turned the former
        login down.
        """
        found = await async_probe_spake(*args, **kwargs)
        aioclient_mock.clear_requests()
        TpapWire(aioclient_mock, fake_device, host=HOST, password=PASSWORD)
        return found

    with (
        patch(SPAKE_PROBE, side_effect=offer) as spake,
        patch(PROBE, wraps=async_probe) as probe,
    ):
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    spake.assert_awaited_once()
    assert spake.await_args.args[1] == connection_of(TapoKasaEncryption.PASSTHROUGH)
    assert spake.await_args.kwargs == {"port": None}
    probe.assert_not_awaited()
    stored = mock_config_entry.data[CONF_CONNECTION]
    assert CONF_HOST not in stored
    assert stored["encryption"] == TapoKasaEncryption.TPAP
    assert (
        TapoKasaConnection.from_dict({**stored, CONF_HOST: HOST})
        == mock_config_entry.runtime_data.device.connection
    )
    assert mock_config_entry.data == entry_data(
        fake_device, TapoKasaEncryption.PASSTHROUGH
    ) | {CONF_CONNECTION: stored}
    assert hass.states.get("switch.living_room_camera_led").state == STATE_ON


@pytest.mark.parametrize("code", [-40211, -40209])
async def test_camera_turning_its_spake2p_login_away(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    code: int,
) -> None:
    """Test a camera that refuses the registration of the SPAKE2+ login itself.

    It refuses its stored login as missing parameters and the discover
    request with a code, as firmware that only speaks the SPAKE2+ login
    does, and refuses the registration of that login, before any proof, as
    missing parameters or invalid arguments, which is reported as its
    Third-Party Compatibility setting. The repair issue of the setting is
    raised at once, without the full identification, and the stored
    parameters stay.
    """
    camera_wire.turned_away = True
    discovery.result = CAMERA
    stored = mock_config_entry.data[CONF_CONNECTION]

    async def offer(*args: Any, **kwargs: Any) -> TapoKasaConnection | None:
        """Ask the camera for the SPAKE2+ login, whose registration it refuses."""
        found = await async_probe_spake(*args, **kwargs)
        aioclient_mock.clear_requests()
        TpapWire(aioclient_mock, fake_device, host=HOST, password=PASSWORD).script(
            REGISTER, {"error_code": code}
        )
        return found

    with (
        patch(SPAKE_PROBE, side_effect=offer) as spake,
        patch(PROBE, wraps=async_probe) as probe,
    ):
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.error_reason_translation_key == "third_party_compatibility"
    spake.assert_awaited_once()
    probe.assert_not_awaited()
    assert mock_config_entry.data[CONF_CONNECTION] == stored
    issue = issue_registry.async_get_issue(
        DOMAIN, f"third_party_compatibility_{ENTRY_ID}"
    )
    assert issue.translation_key == "third_party_compatibility"
    assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE) is None


async def test_camera_refusing_every_spake2p_proof(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
) -> None:
    """Test a camera that takes the SPAKE2+ registration and refuses every proof.

    It refuses its stored login as missing parameters, as cameras do while
    their Third-Party Compatibility setting is not applied to them, then
    refuses the proof of both passcode forms with the code of a wrong
    password, as it does while that setting is off. Nothing tells the two
    apart: the reauthentication starts, whose form names the setting, no
    repair issue is raised and the stored parameters stay.
    """
    camera_wire.turned_away = True
    discovery.result = CAMERA
    stored = mock_config_entry.data[CONF_CONNECTION]
    wires: list[TpapWire] = []

    async def offer(*args: Any, **kwargs: Any) -> TapoKasaConnection | None:
        """Ask the camera for the SPAKE2+ login, whose every proof it refuses."""
        found = await async_probe_spake(*args, **kwargs)
        aioclient_mock.clear_requests()
        wires.append(TpapWire(aioclient_mock, fake_device, host=HOST, password="other"))
        return found

    with (
        patch(SPAKE_PROBE, side_effect=offer) as spake,
        patch(PROBE, wraps=async_probe) as probe,
    ):
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    assert mock_config_entry.error_reason_translation_key == "invalid_auth"
    assert flow_sources(hass) == [SOURCE_REAUTH]
    spake.assert_awaited_once()
    probe.assert_not_awaited()
    (wire,) = wires
    assert wire.proofs == [False, False]
    assert mock_config_entry.data[CONF_CONNECTION] == stored
    assert (
        issue_registry.async_get_issue(DOMAIN, f"third_party_compatibility_{ENTRY_ID}")
        is None
    )
    assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE) is None


@pytest.mark.parametrize(
    ("fixture_name", "refused", "refusal", "announced"),
    [
        pytest.param(
            SMART_HUB,
            KLAP_HANDSHAKE,
            {"status": HTTPStatus.FORBIDDEN},
            HUB_KLAP,
            id="klap_forbidden",
        ),
        pytest.param(
            SMART_HUB, KLAP_HANDSHAKE, {"content": HTML_PAGE}, HUB_KLAP, id="klap_page"
        ),
        pytest.param(
            "hub_kh100_klap",
            KLAP_HANDSHAKE,
            {"status": HTTPStatus.FORBIDDEN},
            KASA_HUB_SPAKE,
            id="kasa_hub_with_certificates",
        ),
        pytest.param(
            KEY_EXCHANGE_HUB,
            KEY_EXCHANGE,
            {"json": {"error_code": UNKNOWN_CREDENTIALS}},
            KEY_EXCHANGE_ANNOUNCEMENT,
            id="key_exchange_refused",
        ),
    ],
)
async def test_hub_moved_to_spake2p_announcing_its_former_scheme(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    refused: str,
    refusal: dict[str, Any],
    announced: JsonObject,
) -> None:
    """Test a hub that speaks SPAKE2+ alone while it announces its former scheme.

    It turns its stored scheme down in a way that names the SPAKE2+ login, or
    turns local logins away, and its UDP announcement still names the scheme
    it refuses, or already offers the SPAKE2+ login. It is asked for the
    SPAKE2+ login alone and set up on it, without the full identification,
    which would lead back to the refused scheme, and without any repair
    issue. The certificates a hub announces it holds take no part.
    """
    discovery.result = announced
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"http://{HOST}{refused}", **refusal)
    TpapWire(
        aioclient_mock,
        fake_device,
        host=HOST,
        password=PASSWORD,
        dialect=TapoKasaDialect.SMART,
        username=ACCOUNT,
    )

    with patch(PROBE, wraps=async_probe) as probe:
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    probe.assert_not_awaited()
    assert (
        mock_config_entry.data[CONF_CONNECTION]
        == entry_data(fake_device, TapoKasaEncryption.TPAP)[CONF_CONNECTION]
    )
    assert not issue_registry.issues


@pytest.mark.parametrize("fixture_name", [KEY_EXCHANGE_HUB])
async def test_hub_taking_spake2p_while_keeping_its_former_scheme(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
) -> None:
    """Test a hub that moved to SPAKE2+ while its compatibility setting is on.

    It turns the key exchange down as SPAKE2+ firmware does, while its UDP
    announcement still names the key exchange and its answer to the discover
    request offers nothing and tells it keeps that scheme. It takes the
    SPAKE2+ login with the usual settings all the same, and is set up on it
    without the full identification, which would lead back to the refused
    scheme, and without any repair issue.
    """
    discovery.result = KEY_EXCHANGE_ANNOUNCEMENT
    aioclient_mock.clear_requests()
    aioclient_mock.post(
        f"http://{HOST}{KEY_EXCHANGE}", json={"error_code": UNKNOWN_CREDENTIALS}
    )
    TpapWire(
        aioclient_mock,
        fake_device,
        host=HOST,
        password=PASSWORD,
        dialect=TapoKasaDialect.SMART,
        username=ACCOUNT,
    ).discovery = OLDER_SCHEME_KEPT

    with patch(PROBE, wraps=async_probe) as probe:
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    probe.assert_not_awaited()
    assert (
        mock_config_entry.data[CONF_CONNECTION]
        == entry_data(fake_device, TapoKasaEncryption.TPAP)[CONF_CONNECTION]
    )
    assert not issue_registry.issues


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_setup_identifies_device_in_full_when_spake2p_fails(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
) -> None:
    """Test a hub whose SPAKE2+ login fails where it was asked for it.

    The login was asked for over TLS, which the hub does not offer. It is
    identified in full, which finds where it speaks that login.
    """
    discovery.result = HUB_SPAKE
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"http://{HOST}{KLAP_HANDSHAKE}", content=HTML_PAGE)
    TpapWire(
        aioclient_mock,
        fake_device,
        host=HOST,
        password=PASSWORD,
        dialect=TapoKasaDialect.SMART,
        username=ACCOUNT,
    )
    elsewhere = replace(
        connection_of(TapoKasaEncryption.TPAP, TapoKasaDialect.SMART),
        port=KLAP_HTTPS_PORT,
        https=True,
    )

    with (
        patch(SPAKE_PROBE, return_value=elsewhere) as spake,
        patch(PROBE, wraps=async_probe) as probe,
    ):
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    spake.assert_awaited_once()
    probe.assert_awaited_once()
    assert probe.await_args.args[1:] == (HOST,)
    assert probe.await_args.kwargs == {"port": None}
    stored = mock_config_entry.data[CONF_CONNECTION]
    assert stored["encryption"] == TapoKasaEncryption.TPAP
    assert stored[CONF_PORT] == KLAP_PORT
    assert "refuses the SPAKE2+ login it offers" in caplog.text


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    ("fail", "state", "flows"),
    [
        pytest.param(
            _drop_spake2p_login, ConfigEntryState.SETUP_RETRY, [], id="unreachable"
        ),
        pytest.param(
            _refuse_spake2p_proof,
            ConfigEntryState.SETUP_ERROR,
            [SOURCE_REAUTH],
            id="refused",
        ),
    ],
)
async def test_spake2p_login_never_confirmed_is_not_stored(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    fail: Callable[[TpapWire], None],
    state: ConfigEntryState,
    flows: list[str],
) -> None:
    """Test a KLAP hub steered to a SPAKE2+ login that then fails.

    The hub answers its handshake with a page, which names the SPAKE2+
    login, and the discover request with a grant without an offer, which
    gives the usual settings of that login, as a transient fault or whatever
    answers in place of the hub may. The login with these settings breaks
    the connection or refuses the password, so nothing confirms them: the
    stored KLAP parameters stay, and the hub is set up on them at once when
    its handshake works again, without any repair issue.
    """
    data = dict(mock_config_entry.data)
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"http://{HOST}{KLAP_HANDSHAKE}", content=HTML_PAGE)
    spake_wire = TpapWire(
        aioclient_mock,
        fake_device,
        host=HOST,
        password=PASSWORD,
        dialect=TapoKasaDialect.SMART,
        username=ACCOUNT,
    )
    spake_wire.discovery = OLDER_SCHEME_KEPT
    fail(spake_wire)

    with (
        patch(SPAKE_PROBE, wraps=async_probe_spake) as spake,
        patch(PROBE, wraps=async_probe) as probe,
    ):
        await setup_integration(hass, mock_config_entry)

        assert mock_config_entry.state is state
        assert flow_sources(hass) == flows
        spake.assert_awaited_once()
        assert spake_wire.steps(REGISTER)
        assert mock_config_entry.data == data

        aioclient_mock.clear_requests()
        wire_of(aioclient_mock, fake_device, TapoKasaEncryption.KLAP)
        assert await hass.config_entries.async_reload(ENTRY_ID)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    spake.assert_awaited_once()
    probe.assert_not_awaited()
    assert mock_config_entry.data[CONF_CONNECTION] == data[CONF_CONNECTION]
    assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE) is None


@pytest.mark.parametrize("announced", WEAK_ANNOUNCEMENTS)
async def test_identification_keeps_login_generation(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    discovery: DiscoveryWire,
    announced: JsonObject,
) -> None:
    """Test a camera that steers its identification to a weaker login.

    It turns the login down as SPAKE2+ firmware would, then grants the
    discover request without an offer, announces older login generations
    and invites the MD5 form of the password, which can be replayed. The
    stored generation is kept, the password is never sent in that form and
    the refused login asks for the account again.
    """
    camera_wire.spake_only = True
    discovery.result = announced
    mock_config_entry.add_to_hass(hass)
    data = mock_config_entry.data
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data=data
        | {
            CONF_CONNECTION: data[CONF_CONNECTION]
            | {"login_version": SECURE_GENERATION}
        },
    )

    async def offer(*args: Any, **kwargs: Any) -> TapoKasaConnection | None:
        """Ask the camera for the SPAKE2+ login, which it no longer offers."""
        camera_wire.spake_only = camera_wire.secure = False
        camera_wire.fail_login((200, {"error_code": 0, "result": {}}))
        return await async_probe_spake(*args, **kwargs)

    with (
        patch(SPAKE_PROBE, side_effect=offer) as spake,
        patch(PROBE, wraps=async_probe) as probe,
    ):
        await hass.config_entries.async_setup(ENTRY_ID)
        await hass.async_block_till_done()

    spake.assert_awaited_once()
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
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    wire: TpapWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    announced: JsonObject,
) -> None:
    """Test a device known to speak SPAKE2+ that steers its login to the camera login.

    It names an unknown form of the password in the SPAKE2+ login, then
    announces the camera login of older generations. That login is weaker
    than the SPAKE2+ one, so it is never tried: the stored parameters stay,
    the setup is tried again later, without asking for the account, and a
    repair issue blames the login scheme once a second setup fails alike.
    """
    discovery.result = announced
    cameras: list[PassthroughWire] = []

    def turn_away() -> None:
        """Make the device name an unknown form of the password."""
        aioclient_mock.clear_requests()
        wire_of(
            aioclient_mock, fake_device, TapoKasaEncryption.TPAP
        ).extra_crypt = UNKNOWN_PASSWORD_FORM

    async def identify(*args: Any, **kwargs: Any) -> TapoKasaProbe:
        """Identify the device, which speaks the older camera login from then on."""
        aioclient_mock.clear_requests()
        cameras.append(PassthroughWire(aioclient_mock, fake_device, secure=False))
        return await async_probe(*args, **kwargs)

    wire.extra_crypt = UNKNOWN_PASSWORD_FORM
    mock_config_entry.add_to_hass(hass)
    with patch(PROBE, side_effect=identify):
        await _async_set_up_twice(hass, issue_registry, mock_config_entry, turn_away)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.error_reason_translation_key == "unsupported_device"
    assert not flow_sources(hass)
    assert mock_config_entry.data == entry_data(fake_device, TapoKasaEncryption.TPAP)
    assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE)
    assert len(cameras) == 2
    assert not any(camera.logins for camera in cameras)


@pytest.mark.parametrize(
    ("fixture_name", "encryption", "turn_away"),
    [
        pytest.param(
            "hub_h100_klap", TapoKasaEncryption.KLAP, _turn_klap_away, id="klap"
        ),
        pytest.param(
            "hub_h100_tpap", TapoKasaEncryption.TPAP, _turn_spake2p_away, id="spake2p"
        ),
    ],
)
@pytest.mark.parametrize("announced", KEY_EXCHANGE_ANNOUNCEMENTS)
async def test_identification_never_moves_to_key_exchange(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    wire: KlapWire | TpapWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    encryption: TapoKasaEncryption,
    turn_away: Callable[[KlapWire | TpapWire], None],
    announced: JsonObject | None,
) -> None:
    """Test a sensor hub on KLAP or SPAKE2+ whose address now answers the key exchange.

    Whatever took its address turns the stored login down, then steers the
    identification to the key exchange of older firmware, over UDP or over
    HTTP. That login hands the password, or its SHA-1 digest, to whatever
    answers, so it is never tried: the stored parameters stay, the setup is
    tried again later, without asking for the account, and a repair issue
    blames the login scheme once a second setup fails alike.
    """
    turn_away(wire)
    discovery.result = announced
    impostors: list[AesWire] = []

    async def identify(*args: Any, **kwargs: Any) -> TapoKasaProbe:
        """Identify what answers at the address, the key exchange from then on."""
        aioclient_mock.clear_requests()
        impostors.append(
            AesWire(
                aioclient_mock,
                fake_device,
                TapoKasaCredentials(username=ACCOUNT, password=PASSWORD),
                host=HOST,
                login_version=None,
            )
        )
        return await async_probe(*args, **kwargs)

    def again() -> None:
        """Put the device back at its address, turning the stored login away."""
        aioclient_mock.clear_requests()
        turn_away(wire_of(aioclient_mock, fake_device, encryption))

    mock_config_entry.add_to_hass(hass)
    with patch(PROBE, side_effect=identify) as probe:
        await _async_set_up_twice(hass, issue_registry, mock_config_entry, again)

    assert probe.await_count == 2
    assert len(impostors) == 2
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.error_reason_translation_key == "unsupported_device"
    assert not flow_sources(hass)
    assert mock_config_entry.data == entry_data(fake_device, encryption)
    assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE)
    assert not any(impostor.logins for impostor in impostors)


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_setup_of_hub_on_port_chosen_by_user(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a hub reached through a forwarded port, set up on that port at once.

    The hub offers its SPAKE2+ login on its own port, which the connection
    does not use, so nothing identifies it again and no repair is raised.
    """
    aioclient_mock.clear_requests()
    wire = TpapWire(
        aioclient_mock,
        fake_device,
        host=HOST,
        password=PASSWORD,
        dialect=TapoKasaDialect.SMART,
        username=ACCOUNT,
    )
    mock_config_entry.add_to_hass(hass)
    data = entry_data(fake_device, TapoKasaEncryption.TPAP)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data=data
        | {CONF_CONNECTION: data[CONF_CONNECTION] | {CONF_PORT: FORWARDED_PORT}},
    )

    with patch(SPAKE_PROBE) as spake, patch(PROBE) as probe:
        await hass.config_entries.async_setup(ENTRY_ID)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    spake.assert_not_called()
    probe.assert_not_called()
    assert wire.logins == 1
    assert {url.port for url in wire.urls} == {FORWARDED_PORT}
    assert mock_config_entry.data[CONF_CONNECTION][CONF_PORT] == FORWARDED_PORT
    assert not issue_registry.issues


async def test_setup_keeps_port_chosen_by_user(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    discovery: DiscoveryWire,
) -> None:
    """Test a device identified again on its own port, to no avail.

    It names the SPAKE2+ login but offers nothing to the discover request,
    and the full identification finds the scheme it refuses. A repair issue
    blames the login scheme of the device once a second setup fails alike.
    """
    camera_wire.spake_only = True
    discovery.result = CAMERA
    mock_config_entry.add_to_hass(hass)
    data = mock_config_entry.data
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data=data
        | {CONF_CONNECTION: data[CONF_CONNECTION] | {CONF_PORT: FORWARDED_PORT}},
    )

    with (
        patch(SPAKE_PROBE, return_value=None) as spake,
        patch(PROBE, wraps=async_probe) as probe,
    ):
        await _async_set_up_twice(hass, issue_registry, mock_config_entry)

    assert [call.kwargs for call in spake.await_args_list] == [
        {"port": FORWARDED_PORT}
    ] * 2
    assert [call.kwargs for call in probe.await_args_list] == [
        {"port": FORWARDED_PORT}
    ] * 2
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.error_reason_translation_key == "unsupported_device"
    assert mock_config_entry.data[CONF_CONNECTION][CONF_PORT] == FORWARDED_PORT
    issue = issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE)
    assert issue.translation_key == "login_scheme"
    assert issue.translation_placeholders == {"name": "Living room camera"}
    assert issue.severity is ir.IssueSeverity.ERROR
    assert issue.learn_more_url is None


async def test_login_scheme_issue_needs_two_refusals(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    discovery: DiscoveryWire,
) -> None:
    """Test that the issue waits for a second refusal since the last successful login.

    A device starting after a firmware update may offer nothing usable at a
    first attempt: the issue waits for the second failed identification,
    even when a setup attempt that does not reach the device comes in
    between. A login that succeeds deletes the issue and starts the count
    over, and so does the removal of the entry, so that a single failure
    afterwards raises nothing.
    """
    camera_wire.spake_only = True
    discovery.result = CAMERA
    mock_config_entry.add_to_hass(hass)

    with patch(SPAKE_PROBE, return_value=None):
        await _async_set_up_twice(
            hass,
            issue_registry,
            mock_config_entry,
            partial(camera_wire.fail_login, *[ClientConnectionError()] * ATTEMPTS),
        )
        assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
        assert mock_config_entry.error_reason_translation_key == "cannot_connect"
        assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE) is None

        assert not await hass.config_entries.async_reload(ENTRY_ID)
        assert mock_config_entry.error_reason_translation_key == "unsupported_device"
        assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE)

        camera_wire.spake_only = False
        assert await hass.config_entries.async_reload(ENTRY_ID)
        assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE) is None

        camera_wire.spake_only = True
        assert not await hass.config_entries.async_reload(ENTRY_ID)
        assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
        assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE) is None

        await hass.config_entries.async_remove(ENTRY_ID)
        await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert issue_registry.async_get_issue(DOMAIN, LOGIN_SCHEME_ISSUE) is None


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_child_that_does_not_answer_at_setup(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a sleeping camera does not hold its hub back and is read later.

    The log tells once that the camera is unavailable, with the reason, even
    though Home Assistant logs no failure of a first refresh, and the line
    Home Assistant logs when the camera answers again follows it.
    """

    def availability() -> list[tuple[int, str]]:
        """Return the level and text of the lines above debug on the camera."""
        return [
            (record.levelno, message)
            for record in caplog.records
            if record.levelno > logging.DEBUG
            and record.name.startswith(f"custom_components.{DOMAIN}")
            and "Garden camera" in (message := record.getMessage())
        ]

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
    unavailable = [
        (logging.INFO, f"Garden camera is unavailable: {UNAVAILABLE_REASON}")
    ]
    assert availability() == unavailable

    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert availability() == unavailable

    child.set("getDeviceInfo", reported)
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert hass.states.get("switch.garden_camera_led").state == STATE_ON
    assert availability() == [
        *unavailable,
        (logging.INFO, "Fetching Garden camera data recovered"),
    ]


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_setup_refused_by_compatibility_setting(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    wire: KlapWire,
    discovery: DiscoveryWire,
) -> None:
    """Test a hub whose Third-Party Compatibility setting is off.

    It is identified again once, to no avail. A repair issue gives the steps
    that let the integration in, the account is not asked for again, and the
    next setup waits long enough for the user to change the setting. The
    setup that succeeds deletes the issue.
    """
    wire.refusal = HTTPStatus.FORBIDDEN
    discovery.result = HUB_KLAP

    with patch(PROBE, wraps=async_probe) as probe:
        await setup_integration(hass, mock_config_entry)

    probe.assert_awaited_once()
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.error_reason_translation_key == "third_party_compatibility"
    assert not flow_sources(hass)
    issue_id = f"third_party_compatibility_{ENTRY_ID}"
    issue = issue_registry.async_get_issue(DOMAIN, issue_id)
    assert issue.translation_key == "third_party_compatibility"
    assert issue.translation_placeholders == {"name": "Kitchen hub"}
    assert issue.learn_more_url == TROUBLESHOOTING
    assert issue.severity is ir.IssueSeverity.ERROR
    handshakes = wire.names().count(HANDSHAKE1)

    wire.refusal = None
    await advance(hass, freezer, timedelta(seconds=29))
    assert wire.names().count(HANDSHAKE1) == handshakes
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY

    await advance(hass, freezer, timedelta(seconds=2))
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_compatibility_refusals_space_the_setups(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    wire: KlapWire,
    discovery: DiscoveryWire,
) -> None:
    """Test the waits between the setups of a hub that keeps refusing local logins.

    No setup comes before half a minute, and the wait of Home Assistant,
    which doubles at each failed setup, takes over once it is longer, up to
    its limit of ten minutes, so that the handshakes of a hub left with the
    setting off neither come every half minute for ever nor stop.
    """
    wire.refusal = HTTPStatus.FORBIDDEN
    discovery.result = HUB_KLAP
    with patch("homeassistant.config_entries.randint", return_value=0):
        await setup_integration(hass, mock_config_entry)
        for wait in COMPATIBILITY_WAITS:
            handshakes = wire.names().count(HANDSHAKE1)
            await advance(hass, freezer, timedelta(seconds=wait - 1))
            assert wire.names().count(HANDSHAKE1) == handshakes
            await advance(hass, freezer, timedelta(seconds=1))
            assert wire.names().count(HANDSHAKE1) > handshakes
            assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize("fixture_name", [PAGED_HUB])
async def test_setup_sends_nothing_to_sub_ghz_devices(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the setup of a hub costs its own reads, whatever its children.

    Every device the hub lists stands for one that never answers, yet the
    setup finishes without relaying any request to them. The hub receives
    the reads of its connection, with its child list and the component list
    of its children page by page, then its state poll and each of its own
    reads once, and nothing more for each device it lists. Every device it
    lists has its coordinator, and a refresh asked of one of them later
    does wait for the device.
    """
    gates = [fake_device.gate(child_id) for child_id in fake_device.children]
    async with asyncio.timeout(SETUP_LIMIT):
        await setup_integration(hass, mock_config_entry)
    runtime = mock_config_entry.runtime_data
    root, *children = runtime.coordinators.values()
    assert (page_size := fake_device.page_size) is not None
    pages = [{"start_index": start} for start in range(0, len(children), page_size)]
    listed = [(CHILD_LIST[fake_device.dialect], page) for page in pages]

    assert [(call.method, call.params) for call in fake_device.calls] == [
        *((method, None) for method in SMART_HUB_CONNECTION),
        *listed,
        *((COMPONENT_LIST[fake_device.dialect], page) for page in pages),
        (SMART_HUB_STATE, None),
        *listed,
        *((method, None) for method in SMART_HUB_READS),
    ]
    assert len(pages) > 1
    assert not fake_device.held
    assert not fake_device.relays()
    assert len(children) == len(runtime.device.children) > 20
    assert all(child.update_interval == BATTERY_UPDATE_INTERVAL for child in children)
    assert root.update_interval == HUB_UPDATE_INTERVAL

    refresh = hass.async_create_task(children[0].async_refresh())
    await until_held(fake_device)
    for gate in gates:
        gate.set()
    await refresh


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_trigger_poller_lifecycle(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the poller of the trigger logs of a hub entry, as its users see it.

    It starts once the entities listen. Its first cycle, after the shortest
    pause, arms the log of every registered device without handing out the
    history, sends the pages of the devices in one batch and keeps the
    shortest pause, since the cycle took no time. An entry logged later goes
    to the callback of its own device only. The cycles stop when the entry
    unloads, whatever is still registered.
    """
    with (
        patch.object(
            TapoKasaHubEvents,
            "async_start",
            autospec=True,
            side_effect=TapoKasaHubEvents.async_start,
        ) as start,
        patch.object(
            TapoKasaHubEvents,
            "async_stop",
            autospec=True,
            side_effect=TapoKasaHubEvents.async_stop,
        ) as stop,
    ):
        await setup_integration(hass, mock_config_entry)
        runtime = mock_config_entry.runtime_data
        assert (triggers := runtime.triggers) is not None
        start.assert_called_once_with(triggers)
        stop.assert_not_awaited()
        children = [child.info.device_id for child in runtime.device.children]
        received: dict[str, list[Sequence[TapoKasaTriggerLog]]] = {
            child_id: [] for child_id in children
        }
        unregisters = [
            triggers.register(child_id, received[child_id].append)
            for child_id in children
        ]
        assert len(children) > 1
        assert (triggers.delay, triggers.last_cycle, triggers.batching) == (
            EVENT_MIN_DELAY,
            None,
            None,
        )
        assert not any(map(triggers.armed, children))

        await advance(hass, freezer, timedelta(seconds=EVENT_MIN_DELAY))
        assert all(map(triggers.armed, children))
        assert (triggers.delay, triggers.last_cycle, triggers.batching) == (
            EVENT_MIN_DELAY,
            0,
            True,
        )
        assert not any(received.values())

        logged = fake_device.log(children[0], "singleClick")
        await advance(hass, freezer, timedelta(seconds=EVENT_MIN_DELAY))
        assert [[log.log_id for log in logs] for logs in received[children[0]]] == [
            [logged]
        ]
        assert not any(received[child_id] for child_id in children[1:])

        assert await hass.config_entries.async_unload(ENTRY_ID)
        await hass.async_block_till_done()
        stop.assert_awaited_once_with(triggers)
        reads = _trigger_log_reads(fake_device)
        fake_device.log(children[0], "singleClick")
        await advance(hass, freezer, timedelta(seconds=EVENT_MAX_DELAY))
        assert _trigger_log_reads(fake_device) == reads
        assert len(received[children[0]]) == 1
        for unregister in unregisters:
            unregister()


def _trigger_log_reads(device: FakeDevice) -> int:
    """Return how many trigger logs the devices paired with a hub were asked for."""
    return sum(
        len(child.requests("get_trigger_logs")) for child in device.children.values()
    )
