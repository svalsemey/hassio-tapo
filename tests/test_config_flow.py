"""Tests for the config flow of the Tapo / Kasa integration.

The device is identified by the real probe, over the UDP fake when a test
gives it a description and over the HTTP fakes otherwise, and logged in to by
the real client. Only the opening of a video stream, which goes through
ffmpeg, is replaced.
"""

from collections.abc import Generator
from json import loads
from pathlib import Path
import re
from typing import Any, Final
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import ClientConnectionError
import av
from custom_components.tapo_kasa import config_flow
from custom_components.tapo_kasa.client import (
    TapoKasaCredentials,
    TapoKasaEncryption,
    async_connect,
)
from custom_components.tapo_kasa.const import (
    CONF_CONNECTION,
    CONF_RTSP_TRANSPORT,
    CONF_STREAM_PASSWORD,
    CONF_STREAM_USERNAME,
    CONF_TIME_SYNC,
    DOMAIN,
    TapoKasaRtspTransport,
)
from custom_components.tapo_kasa.coordinator import TapoKasaRuntimeData
import pytest
from pytest_homeassistant.common import MockConfigEntry, get_schema_suggested_value
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from homeassistant.components.stream import (
    StreamClientError,
    StreamOpenClientError,
    async_check_stream_client_error,
)
from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_IGNORE,
    SOURCE_USER,
    ConfigEntryState,
    ConfigFlowResult,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.setup import async_setup_component

from .conftest import (
    ACCOUNT,
    ENTRY_ID,
    HUB_FIXTURE,
    SUSPENSION,
    Wire,
    connection_of,
    entry_data,
    identity,
)
from .fake_device import FakeDevice
from .wire_discovery import CAMERA, CHIME, DiscoveryWire
from .wire_passthrough import HOST, PASSWORD, PassthroughWire
from .wire_tpap import TpapWire

pytestmark = pytest.mark.usefixtures("mock_setup_entry", "stream_check")

# Texts of the integration, in which every step, error and abort of a flow
# must have its entry.
STRINGS: Final = loads(
    Path(config_flow.__file__).with_name("strings.json").read_text(encoding="utf-8")
)

# Address where nothing usable answers, and former address of a device that
# has an entry.
OTHER_HOST: Final = "192.0.2.11"
FORMER_HOST: Final = "192.0.2.99"

# Address under which the TPAP fake is registered when it answers for HOST.
TPAP_HOST: Final = "192.0.2.12"

# MAC address of a device that is not the simulated one, as an entry stores
# it and as a device announces it.
OTHER_MAC: Final = "02:00:00:00:99:99"
OTHER_ANNOUNCED_MAC: Final = "02-00-00-00-99-99"

# Options of an entry that has the camera account.
OPTIONS: Final = {CONF_RTSP_TRANSPORT: "udp", CONF_TIME_SYNC: True}

# Camera account of the video streams, another one, and the address of the
# stream that checks the first one.
STREAM_ACCOUNT: Final = {
    CONF_STREAM_USERNAME: "viewer",
    CONF_STREAM_PASSWORD: "synthetic-stream-secret",
}
NEW_STREAM_ACCOUNT: Final = {
    CONF_STREAM_USERNAME: "watcher",
    CONF_STREAM_PASSWORD: "another-stream-secret",
}
STREAM_URL: Final = "rtsp://viewer:synthetic-stream-secret@192.0.2.10:554/stream2"

# Function of the flow that opens a video stream to check a camera account.
STREAM_CHECK: Final = (
    f"custom_components.{DOMAIN}.config_flow.async_check_stream_client_error"
)

# Function of PyAV through which the stream integration opens a stream.
AV_OPEN: Final = "homeassistant.components.stream.worker.av.open"

# Error code a camera answers to a login request it does not take, which
# announces the SPAKE2+ login.
MISSING_PARAMS: Final = -40211

# Login generation of the camera login that never sends the password in a
# form that can be replayed.
SECURE_GENERATION: Final = 3

# Answers of a host to the identification over HTTP, and the error each gives.
IDENTIFICATION_FAILURES: Final = [
    pytest.param(
        {"exc": ClientConnectionError()},
        {"exc": ClientConnectionError()},
        "cannot_connect",
        id="cannot_connect",
    ),
    pytest.param(
        {"json": {"error_code": -1}},
        {"content": b""},
        "unsupported_device",
        id="unsupported_device",
    ),
]


@pytest.fixture(name="stream_check")
def stream_check_fixture() -> Generator[AsyncMock]:
    """Stand in for the opening of a video stream, successful unless told otherwise."""
    with patch(STREAM_CHECK) as check:
        yield check


def _translated(result: ConfigFlowResult, section: str = "config") -> ConfigFlowResult:
    """Return a flow result after checking that the integration words all of it.

    Every field of a form needs a label and a description. The aborts that
    Home Assistant words itself carry its translation domain.
    """
    texts = STRINGS[section]
    match result["type"]:
        case FlowResultType.FORM:
            step = texts["step"][result["step_id"]]
            assert {
                str(key) for key in getattr(result["data_schema"], "schema", {})
            } <= step.get("data", {}).keys() & step.get("data_description", {}).keys()
            assert (
                set((result["errors"] or {}).values()) <= texts.get("error", {}).keys()
            )
        case FlowResultType.MENU:
            assert (
                set(result["menu_options"])
                <= texts["step"][result["step_id"]]["menu_options"].keys()
            )
        case FlowResultType.SHOW_PROGRESS:
            assert result["progress_action"] in texts["progress"]
        case FlowResultType.ABORT if "translation_domain" not in result:
            assert result["reason"] in texts["abort"]
    return result


async def _async_start(
    hass: HomeAssistant, source: str = SOURCE_USER, data: Any = None
) -> ConfigFlowResult:
    """Start a config flow of the integration."""
    return _translated(
        await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": source}, data=data
        )
    )


async def _async_submit(
    hass: HomeAssistant, result: ConfigFlowResult, user_input: dict[str, Any] | None
) -> ConfigFlowResult:
    """Submit a step of a config flow."""
    return _translated(
        await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
    )


async def _async_identify(
    hass: HomeAssistant, result: ConfigFlowResult, address: dict[str, Any]
) -> ConfigFlowResult:
    """Submit an address and return the step that follows its identification."""
    result = await _async_submit(hass, result, address)
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["step_id"] == "probe"
    assert result["description_placeholders"] == {"host": address[CONF_HOST]}
    await hass.async_block_till_done()
    return await _async_submit(hass, result, None)


def _mac(device: FakeDevice) -> str:
    """Return the MAC address of a simulated device, as an entry stores it."""
    return format_mac(identity(device)["mac"])


def _announced(device: FakeDevice, description: dict[str, Any]) -> dict[str, Any]:
    """Return what a simulated device announces over UDP."""
    info = identity(device)
    return description | {
        "mac": info["mac"],
        "device_model": info.get("device_model") or info["model"],
    }


def _announcement(device: FakeDevice, hostname: str = "c225_00c225") -> DhcpServiceInfo:
    """Return the DHCP announcement of a simulated device."""
    return DhcpServiceInfo(
        ip=HOST,
        hostname=hostname,
        macaddress=identity(device)["mac"].replace("-", "").lower(),
    )


def _camera_data(**overrides: Any) -> dict[str, Any]:
    """Return the entry data of a simulated camera, as identified by the probe.

    The probe reads the login generation the camera announces, which the
    data of the test entry leaves out.
    """
    data = entry_data(TapoKasaEncryption.PASSTHROUGH, **overrides)
    return data | {CONF_CONNECTION: data[CONF_CONNECTION] | {"login_version": 3}}


def _digests(camera: PassthroughWire) -> int:
    """Return the number of logins in which the camera received a password."""
    return sum("digest_passwd" in login for login in camera.logins)


def _unreachable(
    aioclient_mock: AiohttpClientMocker, camera: dict[str, Any], klap: dict[str, Any]
) -> None:
    """Make OTHER_HOST answer the identification requests over HTTP as told."""
    aioclient_mock.post(f"https://{OTHER_HOST}:443", **camera)
    aioclient_mock.post(f"http://{OTHER_HOST}:80/app/handshake1", **klap)


def _update(
    hass: HomeAssistant, entry: MockConfigEntry, **changes: Any
) -> MockConfigEntry:
    """Add a config entry to Home Assistant with its data changed; return it."""
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, data=entry.data | changes)
    return entry


@pytest.mark.parametrize(
    ("fixture_name", "account", "stored"),
    [
        pytest.param(
            "camera_c225",
            STREAM_ACCOUNT | {CONF_STREAM_USERNAME: " viewer "},
            STREAM_ACCOUNT,
            id="camera_with_camera_account",
        ),
        pytest.param("camera_c225", {}, {}, id="camera_without_camera_account"),
        pytest.param("doorbell_d225", STREAM_ACCOUNT, STREAM_ACCOUNT, id="doorbell"),
        pytest.param(HUB_FIXTURE, None, {}, id="hub"),
    ],
)
async def test_user_flow_camera_dialect(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    stream_check: AsyncMock,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    account: dict[str, str] | None,
    stored: dict[str, str],
) -> None:
    """Test a device identified over HTTP, logged in to as administrator.

    A mains powered camera or doorbell is asked for its camera account,
    which is checked on its standard definition stream, and a hub is not.
    """
    result = await _async_start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await _async_identify(hass, result, {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "cloud_password"
    assert result["description_placeholders"] == {"host": HOST}
    assert _digests(camera_wire) == 0

    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})
    assert _digests(camera_wire) == 1
    assert camera_wire.logins[-1]["username"] == "admin"
    if account is not None:
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "stream"
        assert result["description_placeholders"] == {"host": HOST}
        result = await _async_submit(hass, result, account)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == identity(fake_device)["device_alias"]
    assert result["data"] == _camera_data(**stored)
    assert result["result"].unique_id == _mac(fake_device)
    assert len(mock_setup_entry.mock_calls) == 1
    if stored:
        stream_check.assert_awaited_once_with(hass, STREAM_URL)
    else:
        stream_check.assert_not_awaited()


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_user_flow_klap(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    wire: Wire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
) -> None:
    """Test a KLAP device identified over UDP, logged in to with the TP-Link account."""
    discovery.result = _announced(fake_device, CHIME)
    result = await _async_start(hass)

    result = await _async_identify(hass, result, {CONF_HOST: HOST, CONF_PORT: 80})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"
    assert get_schema_suggested_value(result["data_schema"].schema, CONF_USERNAME) == ""

    result = await _async_submit(
        hass, result, {CONF_USERNAME: ACCOUNT, CONF_PASSWORD: PASSWORD}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Hallway chime"
    assert result["data"] == entry_data(TapoKasaEncryption.KLAP)
    assert result["result"].unique_id == _mac(fake_device)
    assert len(mock_setup_entry.mock_calls) == 1


async def test_title_without_device_name(
    hass: HomeAssistant, camera_wire: PassthroughWire, fake_device: FakeDevice
) -> None:
    """Test that a device that tells neither its name nor its model is named by host."""
    identity(fake_device).update(device_alias="", device_model="")
    result = await _async_identify(hass, await _async_start(hass), {CONF_HOST: HOST})
    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})

    result = await _async_submit(hass, result, {})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == HOST


async def test_invalid_host(hass: HomeAssistant, camera_wire: PassthroughWire) -> None:
    """Test that an address that is no host is refused before anything is sent."""
    result = await _async_start(hass)

    result = await _async_submit(hass, result, {CONF_HOST: "not a host!"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {CONF_HOST: "invalid_host"}
    assert camera_wire.logins == []

    result = await _async_identify(hass, result, {CONF_HOST: HOST})
    assert result["step_id"] == "cloud_password"


@pytest.mark.parametrize(("camera", "klap", "error"), IDENTIFICATION_FAILURES)
async def test_identification_failure(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    camera_wire: PassthroughWire,
    camera: dict[str, Any],
    klap: dict[str, Any],
    error: str,
) -> None:
    """Test that a failed identification shows its error on the address form."""
    _unreachable(aioclient_mock, camera, klap)
    result = await _async_start(hass)

    result = await _async_identify(hass, result, {CONF_HOST: OTHER_HOST})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": error}
    assert (
        get_schema_suggested_value(result["data_schema"].schema, CONF_HOST)
        == OTHER_HOST
    )

    result = await _async_identify(hass, result, {CONF_HOST: HOST})
    assert result["step_id"] == "cloud_password"


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_undriven_family(
    hass: HomeAssistant, fake_device: FakeDevice, discovery: DiscoveryWire
) -> None:
    """Test that a family the client does not drive is refused before any login."""
    discovery.result = _announced(fake_device, CHIME) | {
        "device_type": "SMART.TAPOPLUG"
    }

    result = await _async_identify(hass, await _async_start(hass), {CONF_HOST: HOST})

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "unsupported_device"}


@pytest.mark.parametrize(
    ("password", "blocked", "failure", "error", "placeholders"),
    [
        pytest.param("wrong-password", 0, None, "invalid_auth", {}, id="invalid_auth"),
        pytest.param(
            PASSWORD,
            SUSPENSION,
            None,
            "account_locked",
            {"minutes": "29"},
            id="account_locked",
        ),
        pytest.param(
            PASSWORD,
            0,
            ClientConnectionError(),
            "cannot_connect",
            {},
            id="cannot_connect",
        ),
    ],
)
async def test_cloud_password_failure(
    hass: HomeAssistant,
    camera_wire: PassthroughWire,
    password: str,
    blocked: int,
    failure: Exception | None,
    error: str,
    placeholders: dict[str, str],
) -> None:
    """Test that a failed login shows its error, then that the step recovers.

    Each submission logs in once at most, and the password is never offered
    back.
    """
    result = await _async_identify(hass, await _async_start(hass), {CONF_HOST: HOST})
    camera_wire.blocked = blocked
    if failure is not None:
        # The flow logs in once per submission, even when the connection breaks.
        camera_wire.fail_login(failure)

    result = await _async_submit(hass, result, {CONF_PASSWORD: password})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "cloud_password"
    assert result["errors"] == {"base": error}
    assert result["description_placeholders"] == {"host": HOST} | placeholders
    assert (
        get_schema_suggested_value(result["data_schema"].schema, CONF_PASSWORD) is None
    )
    assert _digests(camera_wire) <= 1

    camera_wire.blocked = 0
    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})
    assert result["step_id"] == "stream"
    assert result["description_placeholders"] == {"host": HOST}


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
@pytest.mark.parametrize(
    ("password", "device_type", "error"),
    [
        pytest.param("wrong-password", None, "invalid_auth", id="invalid_auth"),
        pytest.param(
            PASSWORD, "SMART.TAPOPLUG", "unsupported_device", id="unsupported_device"
        ),
    ],
)
async def test_account_failure(
    hass: HomeAssistant,
    wire: Wire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    password: str,
    device_type: str | None,
    error: str,
) -> None:
    """Test that a refused account or an undriven family shows its error, then recovers.

    The e-mail address typed is offered back, the password never.
    """
    discovery.result = _announced(fake_device, CHIME)
    family = (info := identity(fake_device))["type"]
    info["type"] = device_type or family
    result = await _async_identify(hass, await _async_start(hass), {CONF_HOST: HOST})

    result = await _async_submit(
        hass, result, {CONF_USERNAME: ACCOUNT, CONF_PASSWORD: password}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"
    assert result["errors"] == {"base": error}
    schema = result["data_schema"].schema
    assert get_schema_suggested_value(schema, CONF_USERNAME) == ACCOUNT
    assert get_schema_suggested_value(schema, CONF_PASSWORD) is None

    info["type"] = family
    result = await _async_submit(
        hass, result, {CONF_USERNAME: ACCOUNT, CONF_PASSWORD: PASSWORD}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_login_scheme_announced_at_login(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
) -> None:
    """Test a camera that announces the SPAKE2+ login when it is logged in to.

    The login is tried once more with the scheme announced. When that one
    fails too, its own failure is shown; once it works, the entry stores it.
    """
    discovery.result = _announced(fake_device, CAMERA)
    tpap = TpapWire(aioclient_mock, fake_device, host=TPAP_HOST, password=PASSWORD)
    spake_ready = False

    async def firmware(method: str, url: URL, data: bytes) -> AiohttpClientMockResponse:
        """Refuse the camera login, and let the TPAP fake answer the SPAKE2+ one."""
        if spake_ready and (
            url.path.startswith("/stok=") or "sub_method" in loads(data)["params"]
        ):
            response: AiohttpClientMockResponse = await aioclient_mock.match_request(
                method, url.with_host(TPAP_HOST), data=data
            )
            return response
        return AiohttpClientMockResponse(
            method, url, json={"error_code": MISSING_PARAMS}
        )

    aioclient_mock.post(
        re.compile(rf"^https://{re.escape(HOST)}(?::443)?(?:/|$)"), side_effect=firmware
    )
    result = await _async_identify(hass, await _async_start(hass), {CONF_HOST: HOST})
    assert result["step_id"] == "cloud_password"

    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    assert tpap.logins == 0

    spake_ready = True
    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})
    assert result["step_id"] == "stream"
    assert tpap.logins == 1

    result = await _async_submit(hass, result, {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == _camera_data() | {
        CONF_CONNECTION: _camera_data()[CONF_CONNECTION]
        | {"encryption": TapoKasaEncryption.TPAP}
    }
    assert result["result"].unique_id == _mac(fake_device)


async def test_device_without_mac_address(
    hass: HomeAssistant, camera_wire: PassthroughWire, fake_device: FakeDevice
) -> None:
    """Test that a device that tells no MAC address anywhere cannot be added."""
    mac = (info := identity(fake_device))["mac"]
    info["mac"] = ""
    result = await _async_identify(hass, await _async_start(hass), {CONF_HOST: HOST})

    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unsupported_device"}

    info["mac"] = mac
    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})
    assert result["step_id"] == "stream"


@pytest.mark.parametrize(
    ("announced", "host", "unique_id", "digests"),
    [
        pytest.param(True, FORMER_HOST, None, 0, id="mac_announced"),
        pytest.param(False, HOST, OTHER_MAC, 0, id="same_address"),
        pytest.param(False, FORMER_HOST, None, 1, id="mac_read_at_login"),
    ],
)
async def test_user_flow_already_configured(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    announced: bool,
    host: str,
    unique_id: str | None,
    digests: int,
) -> None:
    """Test that a device that has an entry is not added twice.

    It is recognised by the MAC address the identification revealed, by
    its address otherwise, and as a last resort by the MAC address read at
    login, the only case in which it is logged in to. The entry follows the
    device to the address typed.
    """
    if announced:
        discovery.result = _announced(fake_device, CAMERA)
    entry = _update(hass, mock_config_entry, host=host)
    hass.config_entries.async_update_entry(
        entry, unique_id=unique_id or entry.unique_id
    )
    result = await _async_identify(hass, await _async_start(hass), {CONF_HOST: HOST})
    if digests:
        result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == HOST
    assert _digests(camera_wire) == digests


@pytest.mark.parametrize("source", [SOURCE_USER, SOURCE_DHCP])
async def test_new_device_at_address_of_another_entry(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    source: str,
) -> None:
    """Test that a device told by its MAC address is not taken for another entry.

    The address of an entry may have been given to another device since.
    """
    discovery.result = _announced(fake_device, CAMERA)
    entry = _update(hass, mock_config_entry)
    hass.config_entries.async_update_entry(entry, unique_id=OTHER_MAC)
    if source == SOURCE_USER:
        result = await _async_identify(
            hass, await _async_start(hass), {CONF_HOST: HOST}
        )
    else:
        result = await _async_submit(
            hass,
            await _async_start(hass, SOURCE_DHCP, _announcement(fake_device)),
            {},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "cloud_password"

    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})
    result = await _async_submit(hass, result, {})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == _mac(fake_device)
    assert entry.data[CONF_HOST] == HOST


@pytest.mark.parametrize(
    ("announced", "hostname", "name"),
    [
        pytest.param(True, "c225_00c225", "C225", id="identified_over_udp"),
        pytest.param(False, "c225w_00c225", "C225W", id="identified_over_http"),
    ],
)
async def test_dhcp_new_device(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    announced: bool,
    hostname: str,
    name: str,
) -> None:
    """Test that a device announced on the network is offered, then set up.

    The device is named by the model the identification revealed, otherwise
    by the model its host name starts with, without the end of its MAC
    address that follows. The entry takes the MAC address announced when the
    identification revealed none.
    """
    if announced:
        discovery.result = _announced(fake_device, CAMERA)
    result = await _async_start(
        hass,
        SOURCE_DHCP,
        _announcement(fake_device, hostname),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert result["description_placeholders"] == {"name": name, "host": HOST}
    assert _digests(camera_wire) == 0

    result = await _async_submit(hass, result, {})
    assert result["step_id"] == "cloud_password"
    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})
    result = await _async_submit(hass, result, {})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == _camera_data()
    assert result["result"].unique_id == _mac(fake_device)
    assert len(mock_setup_entry.mock_calls) == 1


async def test_dhcp_known_device(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_setup_entry: AsyncMock,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
) -> None:
    """Test that a known device announced at a new address moves its entry there.

    Nothing is sent to the device, and the entry is reloaded.
    """
    entry = _update(hass, mock_config_entry, host=FORMER_HOST)
    await hass.config_entries.async_setup(ENTRY_ID)
    assert entry.state is ConfigEntryState.LOADED

    result = await _async_start(
        hass,
        SOURCE_DHCP,
        _announcement(fake_device),
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == HOST
    assert aioclient_mock.call_count == 0
    assert discovery.probes == []
    assert len(mock_setup_entry.mock_calls) == 2


@pytest.mark.parametrize(("camera", "klap", "reason"), IDENTIFICATION_FAILURES)
async def test_dhcp_identification_failure(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    camera: dict[str, Any],
    klap: dict[str, Any],
    reason: str,
) -> None:
    """Test that a device announced on the network is dropped when it cannot be used."""
    _unreachable(aioclient_mock, camera, klap)

    result = await _async_start(
        hass,
        SOURCE_DHCP,
        DhcpServiceInfo(
            ip=OTHER_HOST, hostname="c225_000011", macaddress="020000000011"
        ),
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


async def test_dhcp_already_in_progress(
    hass: HomeAssistant, camera_wire: PassthroughWire, fake_device: FakeDevice
) -> None:
    """Test that a device announced twice is offered once."""
    announcement = _announcement(fake_device)
    assert (await _async_start(hass, SOURCE_DHCP, announcement))[
        "step_id"
    ] == "discovery_confirm"

    result = await _async_start(hass, SOURCE_DHCP, announcement)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_in_progress"


@pytest.mark.parametrize(
    ("fixture_name", "user_input"),
    [
        pytest.param("camera_c225", {}, id="camera"),
        pytest.param("chime_d100c", {CONF_USERNAME: ACCOUNT}, id="klap"),
    ],
)
async def test_reauth(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    encryption: TapoKasaEncryption,
    user_input: dict[str, str],
) -> None:
    """Test that the account is asked again, checked, then stored.

    A KLAP device is offered its stored e-mail address back.
    """
    entry = _update(hass, mock_config_entry, password="expired-password")
    result = _translated(await entry.start_reauth_flow(hass))
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["description_placeholders"] == {"host": HOST, "name": entry.title}
    schema = result["data_schema"].schema
    assert get_schema_suggested_value(schema, CONF_USERNAME) == user_input.get(
        CONF_USERNAME
    )
    assert get_schema_suggested_value(schema, CONF_PASSWORD) is None

    result = await _async_submit(
        hass, result, user_input | {CONF_PASSWORD: "wrong-password"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    result = await _async_submit(hass, result, user_input | {CONF_PASSWORD: PASSWORD})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data == entry_data(encryption)


async def test_reauth_with_another_device(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that an account accepted by another device than the one of the entry is not stored."""
    entry = _update(hass, mock_config_entry, password="expired-password")
    hass.config_entries.async_update_entry(entry, unique_id=OTHER_MAC)
    result = _translated(await entry.start_reauth_flow(hass))

    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"
    assert entry.data[CONF_PASSWORD] == "expired-password"


@pytest.mark.parametrize(
    ("fixture_name", "account", "announce", "expected"),
    [
        pytest.param(
            "camera_c225",
            STREAM_ACCOUNT,
            False,
            _camera_data(**STREAM_ACCOUNT),
            id="camera_identified_over_http",
        ),
        pytest.param(
            "chime_d100c",
            {},
            True,
            entry_data(TapoKasaEncryption.KLAP),
            id="chime_identified_over_udp",
        ),
    ],
)
async def test_reconfigure_host(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    account: dict[str, str],
    announce: bool,
    expected: dict[str, Any],
) -> None:
    """Test that an entry moves to the new address of its device.

    A device with a camera account is offered the choice of what to change;
    another one goes straight to its address, with the stored host offered.
    The stored port is not, as the identification selected it by itself.
    """
    if announce:
        discovery.result = _announced(fake_device, CHIME)
    entry = _update(hass, mock_config_entry, host=FORMER_HOST, **account)
    result = _translated(await entry.start_reconfigure_flow(hass))
    if account:
        assert result["type"] is FlowResultType.MENU
        assert result["step_id"] == "reconfigure"
        result = await _async_submit(hass, result, {"next_step_id": "reconfigure_host"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure_host"
    schema = result["data_schema"].schema
    assert get_schema_suggested_value(schema, CONF_HOST) == FORMER_HOST
    assert get_schema_suggested_value(schema, CONF_PORT) is None

    result = await _async_identify(hass, result, {CONF_HOST: HOST})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == expected


@pytest.mark.parametrize(
    "known",
    [
        pytest.param(
            {
                "encryption": TapoKasaEncryption.PASSTHROUGH,
                "login_version": SECURE_GENERATION,
            },
            id="secure_camera_login",
        ),
        pytest.param(
            {"encryption": TapoKasaEncryption.TPAP, "login_version": None},
            id="spake2p",
        ),
    ],
)
@pytest.mark.parametrize(
    "announced",
    [
        pytest.param({"encrypt_type": ["1", "2"]}, id="older_generations"),
        pytest.param({"encrypt_type": None}, id="no_generation"),
    ],
)
async def test_reconfigure_host_keeps_login_generation(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    known: dict[str, Any],
    announced: dict[str, Any],
) -> None:
    """Test a device at the new address that steers its login to the MD5 form.

    It announces older login generations and invites the MD5 form of the
    password, which can be replayed. The login generation known of the
    device of the entry is kept, so the stored password is never sent in
    that form, and the address form tells that the login was refused.
    """
    camera_wire.secure = False
    discovery.result = {
        key: value
        for key, value in (_announced(fake_device, CAMERA) | announced).items()
        if value is not None
    }
    entry = _update(
        hass,
        mock_config_entry,
        host=FORMER_HOST,
        connection=mock_config_entry.data[CONF_CONNECTION] | known,
    )
    result = _translated(await entry.start_reconfigure_flow(hass))

    result = await _async_identify(hass, result, {CONF_HOST: HOST})

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure_host"
    assert result["errors"] == {"base": "invalid_auth"}
    assert camera_wire.logins
    assert not any("hashed" in login for login in camera_wire.logins)
    assert entry.data[CONF_HOST] == FORMER_HOST


async def test_reconfigure_host_offers_forwarded_port(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that a port the identification would not select is offered back."""
    entry = _update(
        hass,
        mock_config_entry,
        connection=mock_config_entry.data[CONF_CONNECTION] | {CONF_PORT: 8443},
    )

    result = _translated(await entry.start_reconfigure_flow(hass))

    assert result["step_id"] == "reconfigure_host"
    assert get_schema_suggested_value(result["data_schema"].schema, CONF_PORT) == 8443


async def test_reconfigure_host_failure(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test that a failed identification or login comes back to the address form."""
    _unreachable(aioclient_mock, {"exc": ClientConnectionError()}, {"content": b""})
    entry = _update(hass, mock_config_entry, host=FORMER_HOST)
    result = _translated(await entry.start_reconfigure_flow(hass))

    result = await _async_identify(hass, result, {CONF_HOST: OTHER_HOST})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure_host"
    assert result["errors"] == {"base": "unsupported_device"}

    camera_wire.blocked = SUSPENSION
    result = await _async_identify(hass, result, {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure_host"
    assert result["errors"] == {"base": "account_locked"}
    assert result["description_placeholders"] == {"minutes": "29"}

    camera_wire.blocked = 0
    result = await _async_identify(hass, result, {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_HOST] == HOST


@pytest.mark.parametrize(
    ("announced_mac", "unique_id", "digests"),
    [
        pytest.param(OTHER_ANNOUNCED_MAC, None, 0, id="mac_announced"),
        pytest.param(None, OTHER_MAC, 1, id="mac_read_at_login"),
    ],
)
async def test_reconfigure_host_with_another_device(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    discovery: DiscoveryWire,
    announced_mac: str | None,
    unique_id: str | None,
    digests: int,
) -> None:
    """Test that an entry does not move to another device."""
    if announced_mac is not None:
        discovery.result = _announced(fake_device, CAMERA) | {"mac": announced_mac}
    entry = _update(hass, mock_config_entry, host=FORMER_HOST)
    hass.config_entries.async_update_entry(
        entry, unique_id=unique_id or entry.unique_id
    )
    result = _translated(await entry.start_reconfigure_flow(hass))

    result = await _async_identify(hass, result, {CONF_HOST: HOST})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"
    assert entry.data[CONF_HOST] == FORMER_HOST
    assert _digests(camera_wire) == digests


async def test_reconfigure_host_of_another_entry(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test that an entry does not move to the address of another entry."""
    MockConfigEntry(
        domain=DOMAIN,
        unique_id=OTHER_MAC,
        data=entry_data(TapoKasaEncryption.PASSTHROUGH),
    ).add_to_hass(hass)
    entry = _update(hass, mock_config_entry, host=FORMER_HOST)
    result = _translated(await entry.start_reconfigure_flow(hass))

    result = await _async_identify(hass, result, {CONF_HOST: HOST})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == FORMER_HOST
    assert _digests(camera_wire) == 0


@pytest.mark.parametrize(
    ("fixture_name", "result_type"),
    [
        pytest.param("camera_c225", FlowResultType.MENU, id="camera"),
        pytest.param(HUB_FIXTURE, FlowResultType.FORM, id="hub"),
    ],
)
async def test_reconfigure_loaded_entry_without_camera_account(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    encryption: TapoKasaEncryption,
    result_type: FlowResultType,
) -> None:
    """Test that a loaded device tells whether a camera account can be added."""
    device = await async_connect(
        async_get_clientsession(hass, verify_ssl=False),
        connection_of(encryption),
        TapoKasaCredentials(username="admin", password=PASSWORD),
    )
    mock_config_entry.add_to_hass(hass)
    mock_config_entry.runtime_data = TapoKasaRuntimeData(device=device, coordinators={})
    mock_config_entry.mock_state(hass, ConfigEntryState.LOADED)

    result = _translated(await mock_config_entry.start_reconfigure_flow(hass))

    assert result["type"] is result_type
    mock_config_entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    await device.async_close()


async def test_camera_account_checked_by_the_stream_integration(
    hass: HomeAssistant, camera_wire: PassthroughWire, stream_check: AsyncMock
) -> None:
    """Test the check of a camera account by the stream integration itself.

    Only PyAV is replaced: the standard definition stream is opened with the
    options of the stream integration, and a refusal of the camera comes
    back as an error of the camera account.
    """
    assert await async_setup_component(hass, "stream", {})
    stream_check.side_effect = async_check_stream_client_error
    result = await _async_identify(hass, await _async_start(hass), {CONF_HOST: HOST})
    result = await _async_submit(hass, result, {CONF_PASSWORD: PASSWORD})

    with patch(
        AV_OPEN,
        side_effect=[
            av.HTTPUnauthorizedError(-1, "Server returned 401 Unauthorized"),
            MagicMock(),
        ],
    ) as av_open:
        result = await _async_submit(hass, result, STREAM_ACCOUNT)
        assert result["errors"] == {"base": "invalid_stream_auth"}

        result = await _async_submit(hass, result, STREAM_ACCOUNT)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == _camera_data(**STREAM_ACCOUNT)
    assert [call.args for call in av_open.call_args_list] == [(STREAM_URL,)] * 2
    assert av_open.call_args.kwargs["options"]["rtsp_flags"] == "prefer_tcp"


@pytest.mark.parametrize(
    ("account", "stored", "options"),
    [
        pytest.param(NEW_STREAM_ACCOUNT, NEW_STREAM_ACCOUNT, OPTIONS, id="replaced"),
        pytest.param({}, {}, {}, id="removed"),
    ],
)
async def test_reconfigure_stream(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    stream_check: AsyncMock,
    account: dict[str, str],
    stored: dict[str, str],
    options: dict[str, Any],
) -> None:
    """Test that the camera account is checked before it is replaced, or removed.

    Only the user name is offered back, never the password. The options,
    which only apply with a camera account, are kept while the entry has one.
    """
    entry = _update(hass, mock_config_entry, **STREAM_ACCOUNT)
    hass.config_entries.async_update_entry(entry, options=OPTIONS)
    result = _translated(await entry.start_reconfigure_flow(hass))
    result = await _async_submit(hass, result, {"next_step_id": "reconfigure_stream"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure_stream"
    assert result["description_placeholders"] == {"host": HOST}
    schema = result["data_schema"].schema
    assert get_schema_suggested_value(schema, CONF_STREAM_USERNAME) == "viewer"
    assert get_schema_suggested_value(schema, CONF_STREAM_PASSWORD) is None

    result = await _async_submit(
        hass, result, {CONF_STREAM_PASSWORD: NEW_STREAM_ACCOUNT[CONF_STREAM_PASSWORD]}
    )
    assert result["errors"] == {CONF_STREAM_USERNAME: "incomplete_stream_account"}
    stream_check.assert_not_awaited()

    stream_check.side_effect = StreamOpenClientError("", StreamClientError.Unauthorized)
    result = await _async_submit(hass, result, NEW_STREAM_ACCOUNT)
    assert result["errors"] == {"base": "invalid_stream_auth"}
    assert (
        get_schema_suggested_value(result["data_schema"].schema, CONF_STREAM_USERNAME)
        == "watcher"
    )

    stream_check.side_effect = StreamOpenClientError("", StreamClientError.Other)
    result = await _async_submit(hass, result, NEW_STREAM_ACCOUNT)
    assert result["errors"] == {"base": "cannot_connect_stream"}

    stream_check.side_effect = None
    result = await _async_submit(hass, result, account)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == entry_data(TapoKasaEncryption.PASSTHROUGH, **stored)
    assert entry.options == options


async def test_options(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_setup_entry: AsyncMock
) -> None:
    """Test that the options of an entry with the camera account are stored.

    The stored options are offered back, and the entry is reloaded with the
    new ones.
    """
    fields = {CONF_RTSP_TRANSPORT: "udp", CONF_TIME_SYNC: False}
    submitted = {
        CONF_RTSP_TRANSPORT: TapoKasaRtspTransport.HTTP,
        CONF_TIME_SYNC: True,
    }
    entry = _update(hass, mock_config_entry, **STREAM_ACCOUNT)
    hass.config_entries.async_update_entry(
        entry,
        options=fields,
    )
    assert entry.supports_options

    result = _translated(
        await hass.config_entries.options.async_init(entry.entry_id), "options"
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    schema = result["data_schema"].schema
    assert {str(key) for key in schema} == fields.keys()
    assert all(
        get_schema_suggested_value(schema, key) == value
        for key, value in fields.items()
    )

    result = _translated(
        await hass.config_entries.options.async_configure(result["flow_id"], submitted),
        "options",
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == submitted
    await hass.async_block_till_done()
    assert len(mock_setup_entry.mock_calls) == 1


@pytest.mark.parametrize("fixture_name", ["camera_c225", "chime_d100c"])
async def test_no_options_without_camera_account(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that an entry without the camera account has no options."""
    mock_config_entry.add_to_hass(hass)

    assert not mock_config_entry.supports_options


async def test_no_options_for_ignored_device(hass: HomeAssistant) -> None:
    """Test that an ignored device, of which nothing is known, has no options."""
    entry = MockConfigEntry(
        domain=DOMAIN, source=SOURCE_IGNORE, unique_id=OTHER_MAC, data={}
    )
    entry.add_to_hass(hass)

    assert not entry.supports_options
