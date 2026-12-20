"""Tests of the coordinators of the Tapo / Kasa integration."""

from asyncio import gather
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from json import loads
from pathlib import Path
from string import Formatter
from typing import Any, Final
from unittest.mock import patch
from zoneinfo import ZoneInfo

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa.client import (
    MEDIA_PORT,
    JsonObject,
    TapoKasaAuthError,
    TapoKasaChildOfflineError,
    TapoKasaConnection,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaEncryption,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.const import (
    BATTERY_UPDATE_INTERVAL,
    DEFAULT_LOCKOUT_DELAY,
    DOMAIN,
    UPDATE_INTERVAL,
)
from custom_components.tapo_kasa.coordinator import (
    TapoKasaConfigEntry,
    TapoKasaCoordinator,
    credentials_refused,
    error_translation,
    lockout_delay,
    renewed_connection,
)
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    NO_SUCH_METHOD,
    REFUSED,
    SUSPENSION,
    advance,
    connection_of,
    flow_sources,
    setup_integration,
)
from .fake_device import FakeDevice
from .wire_media import JPEG, MediaWire
from .wire_passthrough import HOST, PassthroughWire

# Texts of the translated exceptions, by translation key.
MESSAGES: Final = loads(
    (
        Path(__file__).parents[1] / "custom_components" / DOMAIN / "strings.json"
    ).read_text(encoding="utf-8")
)["exceptions"]


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to one platform, whose entities show the outcome."""
    return [Platform.SWITCH]


def _drop_connection(wire: PassthroughWire, device: FakeDevice) -> None:
    """Make every attempt of the next query break the connection."""
    wire.fail(*[ClientConnectionError()] * 4)


def _time_out(wire: PassthroughWire, device: FakeDevice) -> None:
    """Make every attempt of the next query run out of time."""
    wire.fail(*[TimeoutError()] * 4)


def _answer_garbage(wire: PassthroughWire, device: FakeDevice) -> None:
    """Make the next request answered by something that is no answer."""
    wire.fail((200, b"<html></html>"))


def _renamed(device: FakeDevice, name: str, sw_version: str) -> JsonObject:
    """Return the identity answer of a camera renamed and given a new firmware."""
    answer = device.responses["getDeviceInfo"]
    return answer | {
        "device_info": {
            "basic_info": answer["device_info"]["basic_info"]
            | {"device_alias": name, "sw_version": sw_version}
        }
    }


def _refuse_identity(wire: PassthroughWire, device: FakeDevice) -> None:
    """Make the device refuse the next read of its identity."""
    device.set("getDeviceInfo", [REFUSED, device.responses["getDeviceInfo"]])


@pytest.mark.parametrize(
    ("err", "key", "placeholders", "delay", "refused"),
    [
        (
            TapoKasaLockoutError(seconds=SUSPENSION),
            "login_suspended",
            {"minutes": "29"},
            SUSPENSION,
            False,
        ),
        (
            TapoKasaLockoutError(),
            "login_suspended",
            {"minutes": "30"},
            DEFAULT_LOCKOUT_DELAY,
            False,
        ),
        (
            TapoKasaAuthError(code=-60502, method="login"),
            "invalid_auth",
            {},
            None,
            True,
        ),
        (
            TapoKasaChildOfflineError(method="setLedStatus"),
            "child_offline",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=REFUSED, method="setLedStatus"),
            "method_refused",
            {"method": "setLedStatus", "code": str(REFUSED)},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64303, method="motorMove"),
            "motor_busy",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-52409, method="formatSdCard"),
            "sd_card_missing",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-71114, method="formatSdCard"),
            "sd_card_missing",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-71115, method="formatSdCard"),
            "sd_card_loading",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64304, method="motorMove"),
            "motor_end_stop",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64336, method="motorMove"),
            "motor_masked_area",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64302, method="motorMoveToPreset"),
            "preset_not_found",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64321, method="motorMoveToPreset"),
            "preset_not_found",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64306, method="addMotorPostion"),
            "presets_full",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64324, method="setLedStatus"),
            "privacy_mode_on",
            {},
            None,
            False,
        ),
        (
            TapoKasaRetryableError(code=-40401),
            "request_refused",
            {"code": "-40401"},
            None,
            False,
        ),
        (TapoKasaConnectionError(), "cannot_connect", {}, None, False),
        (TapoKasaTimeoutError(), "cannot_connect", {}, None, False),
        (TapoKasaResponseError(), "invalid_response", {}, None, False),
        (
            TapoKasaUnsupportedError(scheme="tpap"),
            "unsupported_device",
            {},
            None,
            False,
        ),
        (TapoKasaError(), "request_failed", {}, None, False),
    ],
)
def test_error_translation(
    err: TapoKasaError,
    key: str,
    placeholders: dict[str, str],
    delay: int | None,
    refused: bool,
) -> None:
    """Test how each failure of the client is translated and handled."""
    assert error_translation(err) == {
        "translation_domain": DOMAIN,
        "translation_key": key,
        "translation_placeholders": placeholders,
    }
    assert {
        field for _, field, _, _ in Formatter().parse(MESSAGES[key]["message"]) if field
    } == set(placeholders)
    assert lockout_delay(err) == delay
    assert credentials_refused(err) is refused


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_update_intervals(init_integration: TapoKasaConfigEntry) -> None:
    """Test that a battery powered camera is read less often than its hub."""
    root, child = init_integration.runtime_data.coordinators.values()

    assert init_integration.runtime_data.device is root.device
    assert (root.name, root.update_interval) == ("Hallway hub", UPDATE_INTERVAL)
    assert (child.name, child.update_interval) == (
        "Garden camera",
        BATTERY_UPDATE_INTERVAL,
    )
    assert child.device.info.device_id == HUB_CAMERA_ID


@pytest.mark.parametrize(
    ("fail", "key"),
    [
        (_drop_connection, "cannot_connect"),
        (_time_out, "cannot_connect"),
        (_answer_garbage, "invalid_response"),
        (_refuse_identity, "method_refused"),
    ],
)
async def test_update_failure(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    fail: Callable[[PassthroughWire, FakeDevice], None],
    key: str,
) -> None:
    """Test a refresh that fails, then the one after it that succeeds."""
    (coordinator,) = init_integration.runtime_data.coordinators.values()

    fail(camera_wire, fake_device)
    await advance(hass, freezer)
    assert not coordinator.last_update_success
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.translation_domain == DOMAIN
    assert coordinator.last_exception.translation_key == key
    assert coordinator.last_exception.retry_after is None
    assert hass.states.get("switch.living_room_camera_led").state == STATE_UNAVAILABLE

    await advance(hass, freezer)
    assert coordinator.last_update_success
    assert hass.states.get("switch.living_room_camera_led").state == STATE_ON
    assert not flow_sources(hass)


async def test_refused_credentials_start_reauth(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test a device that no longer lets the account in."""
    (coordinator,) = init_integration.runtime_data.coordinators.values()
    camera_wire.username = "other"
    camera_wire.expire()

    await advance(hass, freezer)

    assert isinstance(coordinator.last_exception, ConfigEntryAuthFailed)
    assert coordinator.last_exception.translation_key == "invalid_auth"
    assert flow_sources(hass) == [SOURCE_REAUTH]


async def test_suspended_logins_delay_next_refresh(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test that the device is left alone until it accepts logins again."""
    (coordinator,) = init_integration.runtime_data.coordinators.values()
    camera_wire.blocked = SUSPENSION
    camera_wire.expire()

    await advance(hass, freezer)
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.translation_key == "login_suspended"
    assert coordinator.last_exception.translation_placeholders == {"minutes": "29"}
    assert coordinator.last_exception.retry_after == SUSPENSION
    assert not flow_sources(hass)

    camera_wire.blocked = 0
    with patch.object(
        coordinator.device, "async_refresh", wraps=coordinator.device.async_refresh
    ) as refresh:
        await advance(hass, freezer, timedelta(seconds=SUSPENSION) - UPDATE_INTERVAL)
        refresh.assert_not_awaited()
        await advance(hass, freezer)
        refresh.assert_awaited_once()
    assert coordinator.last_update_success


async def test_changed_login_scheme_reloads_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test a device whose firmware replaced the login scheme while it ran."""
    (coordinator,) = init_integration.runtime_data.coordinators.values()
    camera_wire.spake_only = True
    camera_wire.expire()

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await advance(hass, freezer)

    reload.assert_called_once_with(ENTRY_ID)
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.translation_key == "unsupported_device"


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_changed_children_reload_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a hub that lost its camera: the entry is set up again without it."""
    child = (DOMAIN, f"{ENTRY_ID}_{HUB_CAMERA_ID}")
    assert device_registry.async_get_device_by_identifier(child, ENTRY_ID) is not None
    listing = fake_device.responses["getChildDeviceList"]
    fake_device.set(
        "getChildDeviceList",
        listing
        | {
            "child_device_list": [
                entry
                for entry in listing["child_device_list"]
                if entry["device_id"] != HUB_CAMERA_ID
            ]
        },
    )

    await advance(hass, freezer)

    assert init_integration.state is ConfigEntryState.LOADED
    assert HUB_CAMERA_ID not in init_integration.runtime_data.coordinators
    assert device_registry.async_get_device_by_identifier(child, ENTRY_ID) is None
    assert hass.states.get("switch.garden_camera_led") is None
    assert hass.states.get("switch.hallway_hub_led").state == STATE_ON


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_unread_children_do_not_reload_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a hub which fails to list its cameras keeps the ones it had."""
    fake_device.set("getChildDeviceList", NO_SUCH_METHOD)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await advance(hass, freezer)

    reload.assert_not_called()
    assert hass.states.get("switch.garden_camera_led").state == STATE_ON


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_registry_follows_identity(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a new name or firmware shows on the device page at the next read."""
    hub = (DOMAIN, ENTRY_ID)
    camera = (DOMAIN, f"{ENTRY_ID}_{HUB_CAMERA_ID}")
    child = fake_device.children[HUB_CAMERA_ID]
    fake_device.set("getDeviceInfo", _renamed(fake_device, "Attic hub", "1.4.0"))
    child.set("getDeviceInfo", _renamed(child, "Porch camera", "1.3.0"))

    await advance(hass, freezer)
    hub_entry = device_registry.async_get_device_by_identifier(hub, ENTRY_ID)
    assert (hub_entry.name, hub_entry.sw_version) == ("Attic hub", "1.4.0")
    camera_entry = device_registry.async_get_device_by_identifier(camera, ENTRY_ID)
    assert camera_entry.sw_version == "1.2.9 Build 20250310 rel.48211"

    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    camera_entry = device_registry.async_get_device_by_identifier(camera, ENTRY_ID)
    assert (camera_entry.name, camera_entry.sw_version) == ("Porch camera", "1.3.0")
    assert camera_entry.via_device_id == hub_entry.id


async def test_registry_left_alone_while_identity_stays(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test that a refresh that brings the same identity writes nothing."""
    with patch.object(
        device_registry,
        "async_update_device",
        wraps=device_registry.async_update_device,
    ) as update:
        await advance(hass, freezer)

    update.assert_not_called()


async def test_identity_changed_before_registration(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a firmware that changed between the connection and the first read."""
    fake_device.set(
        "getDeviceInfo",
        [
            fake_device.responses["getDeviceInfo"],
            _renamed(fake_device, "Living room camera", "1.5.0"),
        ],
    )

    await setup_integration(hass, mock_config_entry)

    assert (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, ENTRY_ID), ENTRY_ID
        ).sw_version
        == "1.5.0"
    )


async def _async_snapshot(
    entry: TapoKasaConfigEntry, coordinator: TapoKasaCoordinator
) -> bytes:
    """Return a still of the device of a coordinator, through its shared media."""
    media = await entry.runtime_data.media.async_get(entry, coordinator)
    return await media.session.async_snapshot(
        user_id=await media.recordings.async_user_id()
    )


async def test_media_shared_by_device(
    init_integration: TapoKasaConfigEntry, media_wire: MediaWire
) -> None:
    """Test that a device has one media service, which connects when first used."""
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()

    media = await runtime.media.async_get(init_integration, coordinator)
    assert await runtime.media.async_get(init_integration, coordinator) is media
    assert media.recordings.device is coordinator.device
    assert media.recordings.time_zone == ZoneInfo("Europe/Paris")
    assert not media_wire.dials

    assert await _async_snapshot(init_integration, coordinator) == JPEG
    assert await _async_snapshot(init_integration, coordinator) == JPEG
    assert [dial[:2] for dial in media_wire.dials] == [(HOST, MEDIA_PORT)]
    assert media_wire.last.lines[0] == "POST /stream HTTP/1.1"


async def test_media_concurrent_first_calls(
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test that calls made before any media service exists share one."""
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()

    first, second = await gather(
        runtime.media.async_get(init_integration, coordinator),
        runtime.media.async_get(init_integration, coordinator),
    )

    assert first is second


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_media_of_hub_child(
    init_integration: TapoKasaConfigEntry, media_wire: MediaWire
) -> None:
    """Test that a camera paired with a hub has its own media, through the hub."""
    runtime = init_integration.runtime_data
    hub, camera = runtime.coordinators.values()

    hub_media = await runtime.media.async_get(init_integration, hub)
    camera_media = await runtime.media.async_get(init_integration, camera)
    assert camera_media is not hub_media
    assert camera_media.recordings.device is camera.device
    assert camera_media.recordings.time_zone == ZoneInfo("Europe/Paris")

    assert await _async_snapshot(init_integration, camera) == JPEG
    assert [dial[:2] for dial in media_wire.dials] == [(HOST, MEDIA_PORT)]
    assert media_wire.last.lines[0].startswith(
        f"POST /stream?deviceId={HUB_CAMERA_ID}&"
    )


@pytest.mark.parametrize(
    "answer",
    [
        {"system": {"basic": {"timezone": "UTC+00:00", "zone_id": "Nowhere/Void"}}},
        {"system": {"basic": {"timezone": "UTC+00:00", "zone_id": 7}}},
        {"system": {"basic": {"timezone": "UTC+00:00"}}},
        REFUSED,
    ],
)
async def test_media_time_zone_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
    answer: Any,
) -> None:
    """Test the time zone of the recordings, from the latest read of the device.

    A device that tells no time zone known here is taken to be in the time
    zone of Home Assistant.
    """
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()
    media = await runtime.media.async_get(init_integration, coordinator)

    fake_device.set("getTimezone", answer)
    await advance(hass, freezer)
    assert await runtime.media.async_get(init_integration, coordinator) is media
    assert media.recordings.time_zone is dt_util.get_default_time_zone()
    assert media.recordings.time_zone != ZoneInfo("Europe/Paris")

    fake_device.set(
        "getTimezone",
        {"system": {"basic": {"timezone": "UTC-05:00", "zone_id": "America/Toronto"}}},
    )
    await advance(hass, freezer)
    await runtime.media.async_get(init_integration, coordinator)
    assert media.recordings.time_zone == ZoneInfo("America/Toronto")


async def test_media_closed_at_unload(
    hass: HomeAssistant, init_integration: TapoKasaConfigEntry, media_wire: MediaWire
) -> None:
    """Test that unloading the entry closes the media connections for good."""
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()
    media = await runtime.media.async_get(init_integration, coordinator)
    assert await _async_snapshot(init_integration, coordinator) == JPEG

    assert await hass.config_entries.async_unload(init_integration.entry_id)
    await media_wire.settle()

    assert media_wire.last.closed
    with pytest.raises(TapoKasaConnectionError):
        await media.session.async_snapshot(user_id=1)
    assert len(media_wire.dials) == 1
    with pytest.raises(HomeAssistantError) as raised:
        await runtime.media.async_get(init_integration, coordinator)
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "media_closed"
    assert MESSAGES["media_closed"]["message"]


async def test_media_refused_after_unload_without_use(
    hass: HomeAssistant, init_integration: TapoKasaConfigEntry
) -> None:
    """Test that a media service requested after the unload is never created.

    The entry used no media service before it unloaded.
    """
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()

    assert await hass.config_entries.async_unload(init_integration.entry_id)

    with pytest.raises(HomeAssistantError) as raised:
        await runtime.media.async_get(init_integration, coordinator)
    assert raised.value.translation_key == "media_closed"


@pytest.mark.parametrize(
    ("known", "found", "login_version"),
    [
        pytest.param(
            (TapoKasaEncryption.PASSTHROUGH, 3),
            (TapoKasaEncryption.PASSTHROUGH, 2),
            3,
            id="lower_generation_announced",
        ),
        pytest.param(
            (TapoKasaEncryption.PASSTHROUGH, 3),
            (TapoKasaEncryption.PASSTHROUGH, None),
            3,
            id="no_generation_announced",
        ),
        pytest.param(
            (TapoKasaEncryption.TPAP, None),
            (TapoKasaEncryption.PASSTHROUGH, 2),
            3,
            id="device_known_to_speak_spake2p",
        ),
        pytest.param(
            (TapoKasaEncryption.PASSTHROUGH, 2),
            (TapoKasaEncryption.PASSTHROUGH, 3),
            3,
            id="higher_generation_announced",
        ),
        pytest.param(
            (TapoKasaEncryption.PASSTHROUGH, None),
            (TapoKasaEncryption.TPAP, None),
            None,
            id="no_generation_known",
        ),
        pytest.param(
            (TapoKasaEncryption.KLAP, 2),
            (TapoKasaEncryption.KLAP, 1),
            2,
            id="klap",
        ),
    ],
)
def test_renewed_connection(
    known: tuple[TapoKasaEncryption, int | None],
    found: tuple[TapoKasaEncryption, int | None],
    login_version: int | None,
) -> None:
    """Test that a login generation learned without credentials never lowers one."""

    def connection(
        encryption: TapoKasaEncryption, version: int | None
    ) -> TapoKasaConnection:
        """Return connection parameters of a scheme at a login generation."""
        return replace(connection_of(encryption), login_version=version)

    assert renewed_connection(connection(*known), probed := connection(*found)) == (
        replace(probed, login_version=login_version)
    )
