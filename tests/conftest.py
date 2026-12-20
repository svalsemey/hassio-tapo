"""Fixtures for the Tapo / Kasa tests.

The devices are simulated at the HTTP level: the client runs unchanged on a
session whose requests are answered by the HTTP mock of Home Assistant.

The tests of the Home Assistant layer set up one config entry in front of
one simulated device. The device is loaded from a fixture file, a mains
powered camera unless a test names another one, and stands behind the wire
fake of the login scheme its family uses, or of the one a test asks for. A
platform test module overrides the platforms fixture with its own platform
and asks for init_integration: everything else follows from these two. A
test that prepares the device before the setup asks for mock_config_entry
instead and calls setup_integration itself.
"""

import asyncio
from base64 import b64decode
from collections.abc import AsyncGenerator, Generator
from contextlib import ExitStack
from datetime import timedelta
from functools import partial
from typing import Any, Final
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import ClientSession
from custom_components.tapo_kasa import _PLATFORMS as _INTEGRATION_PLATFORMS, events
from custom_components.tapo_kasa.client import (
    CAMERA_PORT,
    KLAP_PORT,
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaRingListener,
    probe,
    protocol,
    tpap,
)
from custom_components.tapo_kasa.const import (
    CONF_CONNECTION,
    CONF_STREAM_PASSWORD,
    CONF_STREAM_USERNAME,
    DOMAIN,
    UPDATE_INTERVAL,
)
from custom_components.tapo_kasa.events import TapoKasaEventManager
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import format_mac

from .fake_device import UNKNOWN_METHOD, FakeDevice
from .wire_discovery import DiscoveryWire
from .wire_klap import KlapWire
from .wire_media import MediaWire
from .wire_onvif import (
    PASSWORD as CAMERA_PASSWORD,
    USERNAME as CAMERA_USERNAME,
    OnvifWire,
)
from .wire_passthrough import HOST, PASSWORD, PassthroughWire
from .wire_ring import RingWire
from .wire_tpap import TpapWire

# Fixed entry id, so the unique ids in the snapshots stay stable.
ENTRY_ID: Final = "01KTAPOKASATESTENTRY000001"

# Account of the simulated devices that log in with a TP-Link account, never
# the one of a real person.
ACCOUNT: Final = "user@example.com"

# Fixture loaded unless a test names another one: a mains powered pan and tilt
# camera with every feature.
DEFAULT_FIXTURE: Final = "camera_c225"

# Fixture of a hub, and identifier of the battery powered camera paired with
# it, under which the hub relays to that camera.
HUB_FIXTURE: Final = "hub_h200"
HUB_CAMERA_ID: Final = "802D2F3325F8A1F69C83DD4972D9FF8BCE079977"

# Error code of a request a device refuses and that no other attempt clears,
# and the one a camera answers for a method it does not have.
REFUSED: Final = -40209
NO_SUCH_METHOD: Final = UNKNOWN_METHOD[TapoKasaDialect.CAMERA]

# Seconds a device announces before it accepts a login again.
SUSPENSION: Final = 1685

# Camera account of the test entries that have one, the account the ONVIF
# side of the simulated camera accepts.
STREAM_ACCOUNT: Final = {
    CONF_STREAM_USERNAME: CAMERA_USERNAME,
    CONF_STREAM_PASSWORD: CAMERA_PASSWORD,
}

# Still the mock streams of the stream integration return.
STREAM_JPEG: Final = b"\xff\xd8stream still\xff\xd9"

# Version the ffmpeg integration is told its binary has.
FFMPEG_VERSION: Final = "7.1"

# Wire fake of any of the login schemes.
type Wire = PassthroughWire | KlapWire | TpapWire


def identity(device: FakeDevice) -> JsonObject:
    """Return what a simulated device answers about itself, in either dialect."""
    identity: JsonObject = (
        device.responses["get_device_info"]
        if device.dialect is TapoKasaDialect.SMART
        else device.responses["getDeviceInfo"]["device_info"]["basic_info"]
    )
    return identity


def connection_of(encryption: TapoKasaEncryption) -> TapoKasaConnection:
    """Return the connection parameters of the simulated device of a scheme."""
    klap = encryption is TapoKasaEncryption.KLAP
    return TapoKasaConnection(
        host=HOST,
        port=KLAP_PORT if klap else CAMERA_PORT,
        encryption=encryption,
        dialect=TapoKasaDialect.SMART if klap else TapoKasaDialect.CAMERA,
        https=not klap,
        login_version=2 if klap else None,
    )


def entry_data(encryption: TapoKasaEncryption, **overrides: Any) -> dict[str, Any]:
    """Return the data of the test entry, as stored by the config flow."""
    return {
        CONF_HOST: HOST,
        CONF_USERNAME: ACCOUNT if encryption is TapoKasaEncryption.KLAP else "admin",
        CONF_PASSWORD: PASSWORD,
        CONF_CONNECTION: {
            key: value
            for key, value in connection_of(encryption).as_dict().items()
            if key != CONF_HOST
        },
        **overrides,
    }


@pytest.fixture
async def session(
    aioclient_mock: AiohttpClientMocker,
) -> AsyncGenerator[ClientSession]:
    """Return a client session whose requests are answered by the HTTP mock."""
    client_session = aioclient_mock.create_session(asyncio.get_running_loop())
    yield client_session
    await client_session.close()


@pytest.fixture
def no_retry_pause() -> Generator[None]:
    """Remove the pause the request layer makes before it tries a query again.

    Tests that reach a device through a request layer they do not build ask
    for this fixture, so that a retried query does not wait for real.
    """
    with patch.object(protocol, "RETRY_PAUSE", 0):
        yield


@pytest.fixture(name="discovery")
def discovery_fixture() -> Generator[DiscoveryWire]:
    """Return the device side of the UDP discovery, silent unless a test fills it.

    The datagram endpoints of the event loop are replaced, so no socket is
    opened. A device that answers is waited for as long as a real one would
    be, so that a slow event loop cannot make the probe miss its answer, and
    only the wait for a silent device is cut short.
    """
    discover = probe._async_discover

    async def discover_quickly_when_silent(host: str) -> JsonObject | None:
        """Ask a host to describe itself, waiting long only when it answers."""
        with patch.object(
            probe,
            "_DISCOVERY_WINDOW",
            30.0 if wire.result is not None and host == wire.host else 0.05,
        ):
            return await discover(host)

    with (
        DiscoveryWire(host=HOST) as wire,
        patch.multiple(
            probe,
            _DISCOVERY_INTERVAL=0.01,
            _async_discover=discover_quickly_when_silent,
        ),
    ):
        yield wire


@pytest.fixture(name="ring_port")
def ring_port_fixture(discovery: DiscoveryWire) -> Generator[RingWire]:
    """Replace the ring socket of the doorbells by a fake one, without any debounce.

    The datagram endpoints of the event loop are already replaced for the
    discovery, which keeps the endpoints that are not on the ring port.
    """
    port = RingWire(asyncio.BaseEventLoop.create_datagram_endpoint)
    with (
        patch.object(asyncio.BaseEventLoop, "create_datagram_endpoint", port.create),
        patch(
            f"custom_components.{DOMAIN}.rings.TapoKasaRingListener",
            partial(TapoKasaRingListener, debounce=0),
        ),
    ):
        yield port


@pytest.fixture(name="stream")
def stream_fixture() -> Generator[Mock]:
    """Replace the streams of the stream integration.

    No stream worker starts, and the stills of a stream are made up.
    """
    stream = Mock(
        available=True,
        start=AsyncMock(),
        endpoint_url=Mock(return_value="http://home.assistant/playlist.m3u8"),
        async_get_image=AsyncMock(return_value=STREAM_JPEG),
    )
    with patch(
        "homeassistant.components.camera.entity.create_stream", return_value=stream
    ):
        yield stream


@pytest.fixture(autouse=True)
def isolated_client(request: pytest.FixtureRequest) -> Generator[None]:
    """Keep the Home Assistant tests off the network and free of real waits.

    The camera stack is neutralised as well: streams, the ffmpeg version and,
    unless the test serves ONVIF, the event manager. The tests of the client
    alone are left as they are: they set up the pauses and the discovery they
    are about themselves.
    """
    if "hass" not in request.fixturenames:
        yield
        return
    for name in ("no_retry_pause", "discovery", "ring_port", "stream"):
        request.getfixturevalue(name)
    with ExitStack() as stack:
        stack.enter_context(patch.object(tpap, "_RELOGIN_PAUSE", 0))
        stack.enter_context(
            patch(
                "homeassistant.components.ffmpeg.FFVersion.get_version",
                return_value=FFMPEG_VERSION,
            )
        )
        if "onvif" not in request.fixturenames:
            stack.enter_context(patch.object(TapoKasaEventManager, "async_start"))
        yield


@pytest.fixture(name="fixture_name")
def fixture_name_fixture() -> str:
    """Return the name of the fixture file the simulated device is loaded from."""
    return DEFAULT_FIXTURE


@pytest.fixture(name="fake_device")
def fake_device_fixture(fixture_name: str) -> FakeDevice:
    """Return the simulated device, with the devices paired with it."""
    return FakeDevice.load(fixture_name)


@pytest.fixture(name="encryption")
def encryption_fixture(fake_device: FakeDevice) -> TapoKasaEncryption:
    """Return the login scheme of the simulated device, the one of its family."""
    return (
        TapoKasaEncryption.KLAP
        if fake_device.dialect is TapoKasaDialect.SMART
        else TapoKasaEncryption.PASSTHROUGH
    )


@pytest.fixture(name="wire")
def wire_fixture(
    aioclient_mock: AiohttpClientMocker,
    fake_device: FakeDevice,
    encryption: TapoKasaEncryption,
) -> Wire:
    """Register the simulated device on the HTTP mock, behind its login scheme."""
    match encryption:
        case TapoKasaEncryption.KLAP:
            return KlapWire(
                aioclient_mock,
                fake_device,
                TapoKasaCredentials(username=ACCOUNT, password=PASSWORD),
                base=f"http://{HOST}",
            )
        case TapoKasaEncryption.TPAP:
            return TpapWire(aioclient_mock, fake_device, host=HOST, password=PASSWORD)
    return PassthroughWire(aioclient_mock, fake_device)


@pytest.fixture(name="camera_wire")
def camera_wire_fixture(wire: Wire) -> PassthroughWire:
    """Return the wire fake of a device of the camera HTTPS channel.

    Tests ask for it to make the logins or the sessions of the device fail.
    """
    assert isinstance(wire, PassthroughWire)
    return wire


@pytest.fixture(name="onvif")
def onvif_fixture(aioclient_mock: AiohttpClientMocker) -> OnvifWire:
    """Return the ONVIF side of the simulated camera.

    A test that asks for it lets the event manager of the entry run.
    """
    return OnvifWire(aioclient_mock, host=HOST)


@pytest.fixture
def no_idle_pause() -> Generator[None]:
    """Let the event manager pull again at once after a pull that brought nothing."""
    with patch.object(events, "_IDLE_PAUSE", 0):
        yield


@pytest.fixture(name="media_wire")
async def media_wire_fixture() -> AsyncGenerator[MediaWire]:
    """Return the media service of the simulated device, served in memory."""
    async with MediaWire(password=PASSWORD) as wire:
        yield wire


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Return the platforms set up with the config entry."""
    return list(_INTEGRATION_PLATFORMS)


@pytest.fixture(name="stream_account")
def stream_account_fixture() -> bool:
    """Return whether the config entry holds the camera account."""
    return False


@pytest.fixture(name="options")
def options_fixture() -> dict[str, Any]:
    """Return the options of the config entry."""
    return {}


@pytest.fixture(name="mock_config_entry")
def mock_config_entry_fixture(
    wire: Wire,
    fake_device: FakeDevice,
    encryption: TapoKasaEncryption,
    platforms: list[Platform],
    stream_account: bool,
    options: dict[str, Any],
) -> Generator[MockConfigEntry]:
    """Return the config entry of the simulated device, not yet set up.

    The integration is limited to the requested platforms for the whole
    test, so that a reload or an unload handles the same ones as the setup.
    """
    with patch(f"custom_components.{DOMAIN}._PLATFORMS", platforms):
        yield MockConfigEntry(
            domain=DOMAIN,
            entry_id=ENTRY_ID,
            unique_id=format_mac((info := identity(fake_device))["mac"]),
            title=info.get("device_alias") or b64decode(info["nickname"]).decode(),
            data=entry_data(encryption, **(STREAM_ACCOUNT if stream_account else {})),
            options=options,
        )


async def setup_integration(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Add a config entry to Home Assistant and set it up."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def advance(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    interval: timedelta = UPDATE_INTERVAL,
) -> None:
    """Move the time forward and let what was scheduled until then run.

    The refreshes of the coordinators run as background tasks, which are
    waited for as well.
    """
    freezer.tick(interval)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def flow_sources(hass: HomeAssistant) -> list[str]:
    """Return the source of each config flow in progress."""
    return [
        flow["context"]["source"] for flow in hass.config_entries.flow.async_progress()
    ]


@pytest.fixture
async def init_integration(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> MockConfigEntry:
    """Set up the simulated device with the requested platforms."""
    await setup_integration(hass, mock_config_entry)
    return mock_config_entry


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Prevent the setup of the config entries created by a flow."""
    with patch(
        f"custom_components.{DOMAIN}.async_setup_entry", return_value=None
    ) as mock_setup:
        yield mock_setup
