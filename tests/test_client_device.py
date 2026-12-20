"""Tests for the device layer of the Tapo / Kasa client.

The real client runs down to the HTTP mock: a camera, a doorbell and a hub
are reached through the camera HTTPS channel and a chime through KLAP, each
answering from its fixture.
"""

from base64 import b64encode
from collections.abc import Callable, Generator
import logging
from typing import Any, Final
from unittest.mock import patch

from aiohttp import ClientSession
from custom_components.tapo_kasa.client import device as device_module
from custom_components.tapo_kasa.client.catalog import (
    ALARM_CONFIG,
    ALARM_INFO,
    ALERT_CONFIG,
    ALERT_CONFIG_BASIC,
    CAMERA_QUERIES,
    CHILD_COMPONENTS,
    CHILD_DEVICES,
    CHIME_ALARM_TYPES,
    CHIME_ALARMS,
    CHIME_FW_DOWNLOAD,
    CHIME_INFO,
    CHIME_LATEST_FW,
    CHIME_PAIRS,
    CHIME_QUERIES,
    CHIME_TIME,
    CLOCK,
    CONNECTION,
    DEVICE_INFO,
    FIRMWARE_LATEST,
    HUB_SIREN_CONFIG,
    IMAGE,
    LAST_ALARM,
    LED,
    LENS_QUERIES,
    LENSES,
    LIGHT_FREQUENCY,
    LINE_CROSSING_DETECTION,
    MOTION_DETECTION,
    NIGHT_VISION,
    PRESETS,
    QUICK_RESPONSES,
    ROTATION,
    TAMPER_DETECTION,
    WHITE_LAMP_CONFIG,
    nest,
)
from custom_components.tapo_kasa.client.device import (
    TapoKasaDevice,
    async_connect,
    decode_text,
)
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaChildOfflineError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaResponseError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
)
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from .fake_device import FakeDevice
from .wire_klap import KlapWire
from .wire_passthrough import PassthroughWire

# Account and address of the simulated chime.
CHIME_CREDENTIALS: Final = TapoKasaCredentials(
    username="user@example.com", password="Sample-Passw0rd!"
)
CHIME_CONNECTION: Final = TapoKasaConnection(
    host="192.0.2.20",
    port=80,
    encryption=TapoKasaEncryption.KLAP,
    dialect=TapoKasaDialect.SMART,
    https=False,
)

# MAC addresses of the doorbells paired with the chime of the fixture, as the
# chime lists them.
FIRST_DOORBELL: Final = "02-00-00-00-D2-25"
SECOND_DOORBELL: Final = "02-00-00-00-D2-30"

# Code a camera answers for a method it does not have.
UNSUPPORTED: Final = -40106

# Code a camera answers while a patrol keeps its motor busy.
MOTOR_BUSY: Final = -64303

# Methods of the negotiation of a device of the camera dialect, in order.
NEGOTIATION: Final = [
    "getDeviceInfo",
    "getAppComponentList",
    "getAllChnInfo",
    "getChildDeviceList",
    "getChildDeviceComponentList",
]

# Reads the full-featured camera of the fixture answers.
CAMERA_KEYS: Final = {
    "alarm_info",
    "alert_config",
    "alert_config_basic",
    "alert_event_types",
    "alert_types",
    "audio",
    "auto_upgrade",
    "baby_cry_detection",
    "bark_detection",
    "clock",
    "connection",
    "device_info",
    "diagnose_mode",
    "dst",
    "firmware_latest",
    "firmware_status",
    "floodlight_capability",
    "floodlight_config",
    "floodlight_status",
    "glass_detection",
    "image",
    "ip_address",
    "last_alarm",
    "led",
    "lens_mask",
    "light_frequency",
    "line_crossing_detection",
    "meow_detection",
    "motion_detection",
    "music_config",
    "music_list",
    "night_light",
    "night_vision",
    "night_vision_capability",
    "notifications",
    "patrol",
    "person_detection",
    "pet_detection",
    "presets",
    "privacy_zones",
    "reboot_schedule",
    "record_plan",
    "rotation",
    "smart_track",
    "storage",
    "tamper_detection",
    "target_track",
    "timezone",
    "vehicle_detection",
    "video_capability",
    "video_qualities",
    "white_lamp_capability",
    "white_lamp_config",
    "white_lamp_status",
}

# Reads the hub of the fixture answers.
HUB_KEYS: Final = {
    "auto_upgrade",
    "child_devices",
    "clock",
    "connection",
    "device_info",
    "diagnose_mode",
    "dst",
    "firmware_latest",
    "firmware_status",
    "hub_siren_config",
    "hub_siren_status",
    "hub_siren_types",
    "ip_address",
    "led",
    "reboot_schedule",
    "storage",
    "timezone",
}

# Reads the battery camera paired with the hub of the fixture answers.
CHILD_KEYS: Final = {
    "alarm_config",
    "audio",
    "clock",
    "device_info",
    "firmware_latest",
    "firmware_status",
    "image",
    "last_alarm",
    "led",
    "lens_mask",
    "light_frequency",
    "motion_detection",
    "night_vision",
    "night_vision_capability",
    "notifications",
    "person_detection",
    "pet_detection",
    "record_plan",
    "rotation",
    "siren_status",
    "siren_types",
    "storage",
    "timezone",
    "vehicle_detection",
    "video_capability",
    "video_qualities",
    "white_lamp_capability",
    "white_lamp_config",
    "white_lamp_status",
}

pytestmark = pytest.mark.usefixtures("no_retry_pause")


@pytest.fixture
def clock() -> Generator[list[float]]:
    """Return the time the device layer reads, as a list of one value to set."""
    now = [1000.0]
    with patch.object(device_module, "monotonic", lambda: now[0]):
        yield now


@pytest.fixture
def connect(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> Callable[..., Any]:
    """Return a coroutine function that connects a device of the camera dialect.

    It takes a fixture name or a prepared FakeDevice and returns the wire fake
    and the connected device.
    """

    async def _connect(
        source: str | FakeDevice = "camera_c225",
    ) -> tuple[PassthroughWire, TapoKasaDevice]:
        """Connect a camera of a fixture or a prepared fake device."""
        wire = PassthroughWire(
            aioclient_mock,
            FakeDevice.load(source) if isinstance(source, str) else source,
        )
        return wire, await async_connect(session, wire.connection, wire.credentials)

    return _connect


@pytest.fixture
def connect_chime(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> Callable[..., Any]:
    """Return a coroutine function that connects a chime over KLAP."""

    async def _connect(
        fake: FakeDevice | None = None,
    ) -> tuple[KlapWire, TapoKasaDevice]:
        """Connect a chime of the default fixture or a prepared fake device."""
        wire = KlapWire(
            aioclient_mock, fake or FakeDevice.load("chime_d100c"), CHIME_CREDENTIALS
        )
        return wire, await async_connect(session, CHIME_CONNECTION, CHIME_CREDENTIALS)

    return _connect


def _basic_info(fake: FakeDevice) -> JsonObject:
    """Return the identity object of a fake camera, to change it in place."""
    result = fake.responses["getDeviceInfo"]
    assert isinstance(result, dict)
    info: JsonObject = result["device_info"]["basic_info"]
    return info


def _entries(fake: FakeDevice, method: str, key: str) -> list[JsonObject]:
    """Return a list a fake hub serves, to change it in place."""
    result = fake.responses[method]
    assert isinstance(result, dict)
    entries: list[JsonObject] = result[key]
    return entries


def _methods(fake: FakeDevice) -> list[str]:
    """Return the methods a fake device ran, in order."""
    return [call.method for call in fake.calls]


def _names_no_lens(params: JsonObject) -> bool:
    """Tell whether the parameters of a read name no lens."""
    return all("chn_id" not in selector for selector in params.values())


def _dotted(value: object) -> list[str]:
    """Return every member name starting with a dot found at any depth."""
    if isinstance(value, list):
        return [name for item in value for name in _dotted(item)]
    if not isinstance(value, dict):
        return []
    return [name for name in value if name.startswith(".")] + [
        name for item in value.values() for name in _dotted(item)
    ]


async def test_connect_camera(connect: Callable[..., Any]) -> None:
    """Test the identity negotiated with a camera in a single request."""
    wire, device = await connect()

    info = device.info
    assert info.device_id == _basic_info(wire.device)["dev_id"]
    assert info.mac == "02:00:00:00:c2:25"
    assert info.model == "C225"
    assert info.name == "Living room camera"
    assert info.device_type == "SMART.IPCAMERA"
    assert info.kind is TapoKasaDeviceKind.CAMERA
    assert info.hw_version == "2.0"
    assert info.sw_version == "1.0.11 Build 231019 Rel.42741n"
    assert info.parent_id is None
    assert info.battery_powered is False
    assert info.components["ptz"] == 1
    assert info.components["video"] == 3
    assert len(info.components) == 53
    assert device.children == ()
    assert device.lenses == ()
    assert device.online is True
    assert device.connection is wire.connection
    assert device.protocol.transport.media_hash is not None
    assert wire.granted == 1
    assert len(wire.requests) == 1
    assert _methods(wire.device) == NEGOTIATION


@pytest.mark.parametrize(
    ("device_type", "kind"),
    [
        ("SMART.IPCAMERA", TapoKasaDeviceKind.CAMERA),
        ("SMART.TAPODOORBELL", TapoKasaDeviceKind.DOORBELL),
        ("smart.tapodoorbell", TapoKasaDeviceKind.DOORBELL),
        ("SMART.TAPOHUB", TapoKasaDeviceKind.HUB),
        ("SMART.SOMETHINGNEW", TapoKasaDeviceKind.CAMERA),
        ("", TapoKasaDeviceKind.CAMERA),
        (None, TapoKasaDeviceKind.CAMERA),
    ],
)
async def test_kind_follows_the_family(
    connect: Callable[..., Any], device_type: str | None, kind: TapoKasaDeviceKind
) -> None:
    """Test the kind of device derived from the family it announces."""
    fake = FakeDevice.load("camera_c225")
    _basic_info(fake)["device_type"] = device_type

    _, device = await connect(fake)

    assert device.info.kind is kind
    assert device.info.device_type == (device_type or "")


@pytest.mark.parametrize(
    ("changes", "components", "battery_powered"),
    [
        ({}, "ptz", False),
        ({}, "battery", True),
        ({"power": "BATTERY"}, "ptz", True),
        ({"power": "battery"}, "ptz", True),
        ({"power": "MAINS"}, "ptz", False),
        ({"battery_percent": 80}, "ptz", True),
    ],
)
async def test_battery_detection(
    connect: Callable[..., Any],
    changes: JsonObject,
    components: str,
    battery_powered: bool,
) -> None:
    """Test the three signs by which a battery powered device is recognised."""
    fake = FakeDevice.load("camera_c225")
    _basic_info(fake).update(changes)
    fake.set(
        "getAppComponentList",
        {
            "app_component": {
                "app_component_list": [
                    {"name": components, "version": 3},
                    {"name": "broken", "version": "1"},
                    {"id": "foreign", "ver_code": 1},
                    "noise",
                ]
            }
        },
    )

    _, device = await connect(fake)

    assert device.info.battery_powered is battery_powered
    assert device.info.components == {components: 3}


@pytest.mark.parametrize(
    ("changes", "name", "mac"),
    [
        ({"device_alias": "Séjour", "mac": "02:00:00:AA:BB:CC"}, "Séjour", None),
        ({"device_alias": "", "mac": "020000AABBCC"}, "C225", None),
        ({"device_alias": None, "alias": "Porch"}, "Porch", "02:00:00:00:c2:25"),
        ({"device_alias": 7, "mac": "02-00-00"}, "C225", ""),
        ({"mac": None}, "Living room camera", ""),
        ({"mac": "02-00-00-AA-BB-CC-DD"}, "Living room camera", ""),
        ({"mac": "02-00-00-ZZ-BB-CC"}, "Living room camera", ""),
    ],
)
async def test_identity_is_tolerant(
    connect: Callable[..., Any], changes: JsonObject, name: str, mac: str | None
) -> None:
    """Test the name and the MAC address taken from unusual identities."""
    fake = FakeDevice.load("camera_c225")
    _basic_info(fake).update(changes)

    _, device = await connect(fake)

    assert device.info.name == name
    assert device.info.mac == ("02:00:00:aa:bb:cc" if mac is None else mac)


async def test_identity_without_optional_members(connect: Callable[..., Any]) -> None:
    """Test that only the identifier is required of an identity."""
    fake = FakeDevice.load("camera_c225")
    fake.set("getDeviceInfo", {"device_info": {"basic_info": {"dev_id": "0A" * 20}}})

    _, device = await connect(fake)

    info = device.info
    assert (info.device_id, info.model, info.name, info.mac) == ("0A" * 20, "", "", "")
    assert (info.hw_version, info.sw_version, info.device_type) == (None, None, "")


@pytest.mark.parametrize(
    "result",
    [
        {"device_info": {"basic_info": {"device_model": "C225"}}},
        {"device_info": {"basic_info": {"dev_id": ""}}},
        {"device_info": {"basic_info": {"dev_id": 12}}},
        {"device_info": {"basic_info": "none"}},
        {"device_info": []},
        {},
    ],
)
async def test_identity_without_identifier(
    connect: Callable[..., Any], result: JsonObject
) -> None:
    """Test that a device which does not tell its identifier is not connected."""
    fake = FakeDevice.load("camera_c225")
    fake.set("getDeviceInfo", result)

    with pytest.raises(TapoKasaResponseError):
        await connect(fake)


@pytest.mark.parametrize("method", ["getDeviceInfo", "getAppComponentList"])
async def test_connect_requires_identity_and_components(
    connect: Callable[..., Any], method: str
) -> None:
    """Test that a refused identity or component read fails the connection."""
    fake = FakeDevice.load("camera_c225")
    fake.set(method, -40101)

    with pytest.raises(TapoKasaDeviceError) as error:
        await connect(fake)

    assert type(error.value) is TapoKasaDeviceError
    assert (error.value.code, error.value.method) == (-40101, method)


async def test_connect_reports_refused_credentials(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> None:
    """Test that the login failure of the transport reaches the caller."""
    wire = PassthroughWire(aioclient_mock, FakeDevice.load("camera_c225"))

    with pytest.raises(TapoKasaAuthError):
        await async_connect(
            session,
            wire.connection,
            TapoKasaCredentials(username="admin", password="Another-Passw0rd"),
        )

    assert not wire.requests


async def test_connect_reports_unreachable_device(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> None:
    """Test that a device which cannot be reached fails the connection."""
    wire = PassthroughWire(aioclient_mock, FakeDevice.load("camera_c225"))
    wire.fail_login(*[TapoKasaConnectionError()] * 4)

    with pytest.raises(TapoKasaConnectionError):
        await async_connect(session, wire.connection, wire.credentials)


async def test_connect_without_retries(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> None:
    """Test that a connection without retries presents the credentials once."""
    wire = PassthroughWire(aioclient_mock, FakeDevice.load("camera_c225"))
    wire.fail_login(TapoKasaConnectionError())

    with pytest.raises(TapoKasaConnectionError):
        await async_connect(session, wire.connection, wire.credentials, retries=0)

    device = await async_connect(session, wire.connection, wire.credentials, retries=0)
    assert device.info.model == "C225"


@pytest.mark.parametrize(
    ("lenses", "expected"),
    [
        (UNSUPPORTED, ()),
        ({"system": {"chn_info": [{"chn_id": 1}, {"chn_id": 2}]}}, (1, 2)),
        (
            {
                "system": {
                    "chn_info": [
                        {"chn_info_1": {"chn_id": 1, "chn_alias": "Wide"}},
                        {"chn_info_2": {"chn_id": 2, "chn_alias": "Tele"}},
                    ]
                }
            },
            (1, 2),
        ),
        ({"system": {"chn_info": [{"chn_id": 1}]}}, (1,)),
        ({"system": {"chn_info": [{"chn_id": "1"}, "noise", {"chn_id": 3}]}}, (3,)),
        ({"system": {"chn_info": {"chn_id": 1}}}, ()),
        ({"system": "none"}, ()),
        ({}, ()),
    ],
)
async def test_lenses_negotiated(
    connect: Callable[..., Any], lenses: JsonObject | int, expected: tuple[int, ...]
) -> None:
    """Test the lens numbers read from the lens list of a camera."""
    fake = FakeDevice.load("camera_c225")
    fake.set("getAllChnInfo", lenses)

    _, device = await connect(fake)

    assert device.lenses == expected


async def test_connect_hub(connect: Callable[..., Any]) -> None:
    """Test that a hub comes with its cameras and without its other devices."""
    wire, hub = await connect("hub_h200")

    entry, sensor = _entries(wire.device, "getChildDeviceList", "child_device_list")
    assert sensor["category"] == "subg.trigger.temp-hmdt-sensor"
    assert hub.info.kind is TapoKasaDeviceKind.HUB
    assert hub.info.name == "Hallway hub"
    assert hub.info.battery_powered is False
    assert len(wire.requests) == 1
    assert _methods(wire.device) == NEGOTIATION
    assert all(not fake.calls for fake in wire.device.children.values())

    (child,) = hub.children
    info = child.info
    assert info.device_id == entry["device_id"]
    assert info.parent_id == hub.info.device_id
    assert info.mac == "02:00:00:00:c4:20"
    assert info.model == "C420"
    assert info.name == "Garden camera"
    assert info.device_type == "SMART.IPCAMERA"
    assert info.kind is TapoKasaDeviceKind.CAMERA
    assert info.hw_version == "1.0"
    assert info.sw_version == "1.2.9 Build 20250310 rel.48211"
    assert info.battery_powered is True
    assert info.components["battery"] == 3
    assert "siren" not in info.components
    assert child.protocol is hub.protocol
    assert child.connection is hub.connection
    assert child.children == ()
    assert child.online is True


async def test_connect_hub_with_doorbell_child(connect: Callable[..., Any]) -> None:
    """Test that the kind of a child follows the family the hub lists for it."""
    fake = FakeDevice.load("hub_h200")
    entry = _entries(fake, "getChildDeviceList", "child_device_list")[0]
    entry |= {"device_type": "SMART.TAPODOORBELL", "online": False}

    _, hub = await connect(fake)

    (child,) = hub.children
    assert child.info.kind is TapoKasaDeviceKind.DOORBELL
    assert child.online is False


async def test_connect_hub_with_long_lists(connect: Callable[..., Any]) -> None:
    """Test that lists served one element at a time are read to their end."""
    fake = FakeDevice.load("hub_h200")
    fake.page_size = 1

    wire, hub = await connect(fake)

    assert len(hub.children) == 1
    assert [
        call.params["childControl"]["start_index"]
        for call in fake.requests("getChildDeviceList")
    ] == [0, 0, 1]
    assert len(fake.requests("getChildDeviceComponentList")) == 3
    assert len(wire.requests) == 5


@pytest.mark.parametrize(
    ("method", "response"),
    [
        ("getChildDeviceList", UNSUPPORTED),
        ("getChildDeviceList", {"start_index": 0, "child_device_list": []}),
        ("getChildDeviceList", {"start_index": 0, "child_device_list": "none"}),
        ("getChildDeviceComponentList", UNSUPPORTED),
        ("getChildDeviceComponentList", {"start_index": 0, "sum": 2}),
        ("getChildDeviceComponentList", {}),
        (
            "getChildDeviceComponentList",
            {"start_index": 0, "child_component_list": [{"device_id": "other"}]},
        ),
    ],
)
async def test_connect_hub_without_usable_lists(
    connect: Callable[..., Any], method: str, response: JsonObject | int
) -> None:
    """Test that a camera only counts when both lists of the hub name it."""
    fake = FakeDevice.load("hub_h200")
    fake.set(method, response)

    _, hub = await connect(fake)

    assert hub.children == ()


@pytest.mark.parametrize(
    "changes",
    [
        {"category": "subg.trigger.button"},
        {"category": None},
        {"device_id": None},
        {"device_id": 12},
    ],
)
async def test_connect_hub_skips_other_entries(
    connect: Callable[..., Any], changes: JsonObject
) -> None:
    """Test that entries of another category or without identifier are skipped."""
    fake = FakeDevice.load("hub_h200")
    _entries(fake, "getChildDeviceList", "child_device_list")[0].update(changes)

    _, hub = await connect(fake)

    assert hub.children == ()


async def test_camera_does_not_list_children(connect: Callable[..., Any]) -> None:
    """Test that only a hub gets children, whatever a camera answers."""
    hub = FakeDevice.load("hub_h200")
    fake = FakeDevice.load("camera_c225")
    for method in ("getChildDeviceList", "getChildDeviceComponentList"):
        fake.set(method, hub.responses[method])

    _, device = await connect(fake)

    assert device.info.kind is TapoKasaDeviceKind.CAMERA
    assert device.children == ()


async def test_connect_chime(connect_chime: Callable[..., Any]) -> None:
    """Test the identity negotiated with a chime in a single request."""
    wire, device = await connect_chime()

    info = device.info
    assert info.kind is TapoKasaDeviceKind.CHIME
    assert info.device_type == "SMART.TAPOCHIME"
    assert info.model == "D100C"
    assert info.name == "Hallway chime"
    assert info.mac == "02:00:00:00:d1:0c"
    assert info.hw_version == "1.0"
    assert info.sw_version == "1.1.3 Build 240520 Rel.123456"
    assert info.parent_id is None
    assert info.battery_powered is False
    assert info.components == {}
    assert device.children == ()
    assert device.lenses == ()
    assert device.connection is CHIME_CONNECTION
    assert wire.names() == ["handshake1", "handshake2", "request"]
    assert _methods(wire.device) == ["get_device_info", "get_pair_list"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (b64encode("Entrée".encode()).decode(), "Entrée"),
        ("Plain name", "Plain name"),
        ("Q2Fm", "Caf"),
        (b64encode(b"\xff\xfe\xfd").decode(), "//79"),
        ("", ""),
    ],
)
def test_decode_text(text: str, expected: str) -> None:
    """Test that a text in Base64 of UTF-8 is decoded and any other kept."""
    assert decode_text(text) == expected


@pytest.mark.parametrize(
    ("nickname", "name"),
    [
        (b64encode("Entrée".encode()).decode(), "Entrée"),
        ("Not base64!", "Not base64!"),
        (b64encode(b"\xff\xfe\xfd").decode(), "//79"),
        ("", "D100C"),
        (None, "D100C"),
    ],
)
async def test_chime_name_is_decoded(
    connect_chime: Callable[..., Any], nickname: str | None, name: str
) -> None:
    """Test that the name of a chime is decoded when it can be."""
    fake = FakeDevice.load("chime_d100c")
    result = fake.responses["get_device_info"]
    assert isinstance(result, dict)
    result["nickname"] = nickname

    _, device = await connect_chime(fake)

    assert device.info.name == name


@pytest.mark.parametrize("family", ["SMART.TAPOPLUG", "SMART.TAPOHUB", "", None])
async def test_connect_other_smart_family(
    connect_chime: Callable[..., Any], family: str | None
) -> None:
    """Test that a device of the chime dialect that is no chime is refused."""
    fake = FakeDevice.load("chime_d100c")
    result = fake.responses["get_device_info"]
    assert isinstance(result, dict)
    result["type"] = family

    with pytest.raises(TapoKasaUnsupportedError) as error:
        await connect_chime(fake)

    assert error.value.scheme is None


async def test_connect_chime_requires_identity(
    connect_chime: Callable[..., Any],
) -> None:
    """Test that a chime which refuses its identity read is not connected."""
    fake = FakeDevice.load("chime_d100c")
    fake.set("get_device_info", -1008)

    with pytest.raises(TapoKasaDeviceError) as error:
        await connect_chime(fake)

    assert (error.value.code, error.value.method) == (-1008, "get_device_info")


async def test_refresh_camera(connect: Callable[..., Any]) -> None:
    """Test the snapshot of a camera: every answered read, and only those."""
    wire, device = await connect()
    fake = wire.device
    fake.calls.clear()

    snapshot = await device.async_refresh()

    assert snapshot.info is device.info
    assert set(snapshot.values) == CAMERA_KEYS
    assert snapshot.get(LED, "led", "config", "enabled") == "on"
    assert snapshot.get(CLOCK, "system", "clock_status", "seconds_from_1970") == (
        1766239255
    )
    assert snapshot.get(CONNECTION, "rssiValue") == -57
    assert snapshot.get(PRESETS, "preset", "preset", "name") == ["Front door", "Window"]
    assert snapshot.get(ALERT_CONFIG, "msg_alarm", "capability") is not None
    assert set(snapshot.get(ALERT_CONFIG_BASIC, "msg_alarm")) == {
        "chn1_msg_alarm_info",
        "usr_def_audio",
    }
    assert snapshot.get(LAST_ALARM) == {
        "system": {
            "last_alarm_info": {
                "last_alarm_type": "motion",
                "last_alarm_time": "1766150000",
            }
        }
    }
    assert set(snapshot.get(ALARM_INFO)) == {"msg_alarm"}
    assert snapshot.get(ALARM_INFO, "msg_alarm", "chn1_msg_alarm_info", "enabled") == (
        "off"
    )
    assert snapshot.get(QUICK_RESPONSES) is None
    assert snapshot.get(ALARM_CONFIG) is None
    assert snapshot.get(LENSES) is None
    # Two reads share each of two wire methods, which takes a second request.
    assert len(wire.requests) == 3
    assert len(fake.calls) == len({id(call) for call in fake.calls})
    asked = _methods(fake)
    assert sorted(asked) == sorted(
        query.method
        for query in CAMERA_QUERIES
        if (query.kinds is None or "camera" in query.kinds)
        and query.component in (None, *device.info.components)
    )
    assert "getAppComponentList" not in asked
    assert "getSirenConfig" not in asked
    assert "getChildDeviceList" not in asked
    assert all(_names_no_lens(call.params) for call in fake.calls)


async def test_refresh_sends_the_catalogue_parameters(
    connect: Callable[..., Any],
) -> None:
    """Test that a single-lens camera is asked exactly what the catalogue says."""
    wire, device = await connect()
    wire.device.calls.clear()

    await device.async_refresh()

    by_key = {query.key: query for query in CAMERA_QUERIES}
    assert wire.device.requests("getLedStatus")[0].params == LED.params
    assert [call.params for call in wire.device.requests("getLastAlarmInfo")] == [
        ALARM_INFO.params,
        LAST_ALARM.params,
    ]
    assert wire.device.requests("getLdc")[0].params == by_key["image"].params


async def test_refresh_skips_what_does_not_apply(connect: Callable[..., Any]) -> None:
    """Test that reads gated by a component the device lacks are not sent."""
    wire, device = await connect("camera_c100")
    wire.device.calls.clear()

    snapshot = await device.async_refresh()

    asked = set(_methods(wire.device))
    assert "getPresetConfig" not in asked
    assert "getTargetTrackConfig" not in asked
    assert "getVehicleDetectionConfig" not in asked
    assert "getLinecrossingDetectionConfig" not in asked
    assert {"getTamperDetectionConfig", "getWhitelampStatus", "getBCDConfig"} <= asked
    assert snapshot.get(PRESETS) is None
    assert snapshot.get(TAMPER_DETECTION, "tamper_detection", "tamper_det") == {
        "enabled": "off",
        "sensitivity": "medium",
        "digital_sensitivity": "50",
    }


async def test_refresh_drops_meta_members(connect: Callable[..., Any]) -> None:
    """Test that the dot-prefixed members of older firmware are left out."""
    wire, device = await connect("camera_c100")

    snapshot = await device.async_refresh()

    assert _dotted(wire.device.responses)
    assert not _dotted(dict(snapshot.values))
    assert snapshot.get(LED, "led", "config") == {"enabled": "on"}
    assert snapshot.get(ALARM_INFO, "msg_alarm", "chn1_msg_alarm_info") == {
        "enabled": "off",
        "alarm_type": "0",
        "light_type": "1",
        "alarm_mode": ["sound", "light"],
    }
    assert snapshot.get(ALERT_CONFIG) is None
    assert (
        snapshot.get(LAST_ALARM, "system", "last_alarm_info", "last_alarm_time") == ""
    )
    assert device.info.sw_version == "1.3.14 Build 240513 Rel.43631n"
    assert device.info.components["personDetection"] == 2


async def test_refresh_doorbell(connect: Callable[..., Any]) -> None:
    """Test the snapshot of a doorbell, with the reads only a doorbell answers."""
    _, device = await connect("doorbell_d225")

    snapshot = await device.async_refresh()

    assert device.info.kind is TapoKasaDeviceKind.DOORBELL
    assert device.info.model == "D225"
    assert snapshot.get(LED, "led", "config", "enabled") == "auto"
    assert [
        next(iter(item.values()))["name"]
        for item in snapshot.get(QUICK_RESPONSES, "quick_response", "quick_resp_audio")
    ] == ["Please wait", "Leave it at the door", "No thanks"]
    assert snapshot.get(NIGHT_VISION, "image", "switch", "night_vision_mode") == (
        "dbl_night_vision"
    )
    assert snapshot.get(PRESETS) is None


async def test_refresh_updates_the_identity(connect: Callable[..., Any]) -> None:
    """Test that a refresh brings the facts of the identity up to date.

    The identifier and the kind stay what the negotiation found.
    """
    wire, device = await connect()
    before = device.info
    _basic_info(wire.device).update(
        device_alias="Renamed camera",
        sw_version="1.0.12 Build 240101 Rel.1n",
        dev_id="FF" * 20,
        device_type="SMART.TAPODOORBELL",
        power="BATTERY",
    )

    snapshot = await device.async_refresh()

    assert snapshot.info is device.info
    assert device.info is not before
    assert device.info.name == "Renamed camera"
    assert device.info.sw_version == "1.0.12 Build 240101 Rel.1n"
    assert device.info.device_type == "SMART.TAPODOORBELL"
    assert device.info.battery_powered is True
    assert device.info.device_id == before.device_id
    assert device.info.kind is TapoKasaDeviceKind.CAMERA
    assert device.info.components is before.components


async def test_refresh_fails_without_identity(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test that a refused identity read fails the refresh, each time anew."""
    wire, device = await connect()
    wire.device.set("getDeviceInfo", -40101)
    wire.device.set("getLedStatus", UNSUPPORTED)

    for _ in range(12):
        with pytest.raises(TapoKasaDeviceError) as error:
            await device.async_refresh()
        assert (error.value.code, error.value.method) == (-40101, "getDeviceInfo")

    # Nothing was counted against the other reads meanwhile.
    assert len(wire.device.requests("getLedStatus")) == 12
    assert len(wire.device.requests("getDeviceInfo")) == 13


async def test_refresh_fails_with_the_query(connect: Callable[..., Any]) -> None:
    """Test that a failure of the query as a whole fails the refresh."""
    wire, device = await connect()
    wire.fail(*[TapoKasaConnectionError()] * 4)

    with pytest.raises(TapoKasaConnectionError):
        await device.async_refresh()

    assert set((await device.async_refresh()).values) == CAMERA_KEYS


async def test_refused_read_is_held_back(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test the growing pause of a read the device keeps refusing."""
    wire, device = await connect()
    fake = wire.device
    fake.set("getLedStatus", UNSUPPORTED)
    sent: list[int] = []

    for moment in (0, 29, 30, 31, 89, 90, 179, 180):
        clock[0] = 1000.0 + moment
        snapshot = await device.async_refresh()
        sent.append(len(fake.requests("getLedStatus")))
        assert snapshot.get(LED) is None
        assert set(snapshot.values) == CAMERA_KEYS - {"led"}

    # Sent at 0, held 30 s, sent at 30, held 60 s, sent at 90, held 90 s.
    assert sent == [1, 1, 2, 2, 2, 3, 3, 4]


async def test_answered_read_is_no_longer_held(
    connect: Callable[..., Any], clock: list[float]
) -> None:
    """Test that an answer clears the refusals counted against a read."""
    wire, device = await connect()
    fake = wire.device
    fake.set("getLedStatus", [UNSUPPORTED, UNSUPPORTED, {"led": {}}, UNSUPPORTED])

    await device.async_refresh()
    clock[0] += 30
    await device.async_refresh()
    clock[0] += 60
    assert (await device.async_refresh()).get(LED) == {"led": {}}
    assert (await device.async_refresh()).get(LED) is None
    clock[0] += 29
    await device.async_refresh()
    assert len(fake.requests("getLedStatus")) == 4
    clock[0] += 1
    await device.async_refresh()

    assert len(fake.requests("getLedStatus")) == 5


async def test_refused_read_is_given_up(
    connect: Callable[..., Any],
    clock: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a read refused ten times in a row is never sent again."""
    wire, device = await connect()
    fake = wire.device
    fake.set("getLedStatus", UNSUPPORTED)
    caplog.set_level(logging.DEBUG, logger=device_module.__name__)

    for count in range(1, 10):
        await device.async_refresh()
        clock[0] += 30 * count
        assert len(fake.requests("getLedStatus")) == count
    assert "given up" not in caplog.text

    await device.async_refresh()

    assert len(fake.requests("getLedStatus")) == 10
    assert "Read of led given up after 10 refusals" in caplog.text
    fake.set("getLedStatus", {"led": {"config": {"enabled": "on"}}})
    clock[0] += 86400
    snapshot = await device.async_refresh()
    assert len(fake.requests("getLedStatus")) == 10
    assert set(snapshot.values) == CAMERA_KEYS - {"led"}


async def test_refresh_dual_lens_camera(connect: Callable[..., Any]) -> None:
    """Test that a dual-lens camera is asked per lens and read as its first lens."""
    wire, device = await connect("camera_c246d")
    fake = wire.device
    fake.calls.clear()

    snapshot = await device.async_refresh()

    assert device.lenses == (1, 2)
    assert {
        call.method
        for call in fake.calls
        if any("chn_id" in selector for selector in call.params.values())
    } == {query.method for query in LENS_QUERIES}
    assert fake.requests("getDetectionConfig")[0].params == {
        "motion_detection": {"name": ["motion_det"], "chn_id": [1, 2]}
    }
    assert fake.requests("getLdc")[0].params == {
        "image": {"name": ["switch", "common"], "chn_id": [1, 2]}
    }
    assert fake.requests("getRotationStatus")[0].params == ROTATION.params
    assert MOTION_DETECTION.params == {"motion_detection": {"name": ["motion_det"]}}
    assert snapshot.get(MOTION_DETECTION, "motion_detection") == {
        "motion_det": {
            "enabled": "on",
            "sensitivity": "medium",
            "digital_sensitivity": "60",
        }
    }
    assert set(snapshot.get(IMAGE, "image")) == {"switch", "common"}
    assert snapshot.get(IMAGE, "image", "switch", "flip_type") == "off"
    assert snapshot.get(LIGHT_FREQUENCY, "image", "common", "light_freq_mode") == "auto"
    assert snapshot.get(
        WHITE_LAMP_CONFIG, "image", "switch", "wtl_intensity_level"
    ) == ("5")
    assert snapshot.get(LINE_CROSSING_DETECTION, "linecrossing_detection") == {
        "detection": {"enabled": "on"},
        "arming_schedule": dict.fromkeys(
            (
                "monday",
                "tuesday",
                "wednesday",
                "thursday",
                "friday",
                "saturday",
                "sunday",
            ),
            '["0000-2400"]',
        ),
    }
    assert [lens["chn_id"] for lens in snapshot.get(LENSES, "system", "chn_info")] == [
        1,
        2,
    ]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"switch_chn": {"2": {"ldc": "on"}, "3": {"ldc": "off"}}}, {"ldc": "on"}),
        ({"switch_chn": {}}, {}),
        ({"switch_chn": {"1": {".name": "switch", "ldc": "off"}}}, {"ldc": "off"}),
        ({"switch_chn": "none"}, None),
        ({"switch": {"ldc": "on"}}, {"ldc": "on"}),
    ],
)
async def test_per_lens_answers_are_reduced(
    connect: Callable[..., Any], answer: JsonObject, expected: JsonObject | None
) -> None:
    """Test the section kept from the unusual forms of a per-lens answer."""
    fake = FakeDevice.load("camera_c225")
    fake.set("getLdc", {"image": answer})

    _, device = await connect(fake)
    snapshot = await device.async_refresh()

    assert snapshot.get(IMAGE, "image", "switch") == expected


async def test_refresh_hub(connect: Callable[..., Any]) -> None:
    """Test the snapshot of a hub and the list of cameras it carries."""
    wire, hub = await connect("hub_h200")
    fake = wire.device
    fake.calls.clear()

    snapshot = await hub.async_refresh()

    assert set(snapshot.values) == HUB_KEYS
    assert snapshot.get(CHILD_COMPONENTS) is None
    assert [
        entry["device_id"] for entry in snapshot.get(CHILD_DEVICES, "child_device_list")
    ] == [hub.children[0].info.device_id]
    assert set(snapshot.get(CHILD_DEVICES)) == {"child_device_list"}
    assert snapshot.get(CHILD_DEVICES, "child_device_list")[0]["battery_voltage"] == (
        3985
    )
    assert snapshot.get(HUB_SIREN_CONFIG) == {
        "siren_type": "Alarm 2",
        "volume": "4",
        "duration": 120,
    }
    assert snapshot.get(LED, "led", "config") == {"enabled": "on"}
    assert snapshot.get(CONNECTION) == {"link_type": "ethernet"}
    assert len(wire.requests) == 2
    assert {
        "getAudioConfig",
        "getLensMaskConfig",
        "getAlertConfig",
        "getAlarmConfig",
    }.isdisjoint(_methods(fake))
    assert snapshot.get(FIRMWARE_LATEST, "cloud_config", "upgrade_info") == {
        "type": 0,
        "version": "",
        "release_date": "",
        "release_log": "",
    }
    assert all(not child.calls for child in fake.children.values())
    assert hub.children[0].online is True


async def test_hub_tells_which_cameras_are_reachable(
    connect: Callable[..., Any],
) -> None:
    """Test that the reachability of a child follows the list of its hub."""
    wire, hub = await connect("hub_h200")
    (child,) = hub.children
    entries = _entries(wire.device, "getChildDeviceList", "child_device_list")
    entry = entries[0]

    entry["online"] = False
    await hub.async_refresh()
    assert child.online is False

    entry["online"] = True
    await hub.async_refresh()
    assert child.online is True

    del entry["online"]
    await hub.async_refresh()
    assert child.online is True

    entries.remove(entry)
    snapshot = await hub.async_refresh()
    assert child.online is False
    assert snapshot.get(CHILD_DEVICES) == {"child_device_list": []}
    assert hub.children == (child,)


async def test_hub_lists_a_new_camera(connect: Callable[..., Any]) -> None:
    """Test that a camera paired later shows in the snapshot, not in the children."""
    wire, hub = await connect("hub_h200")
    entries = _entries(wire.device, "getChildDeviceList", "child_device_list")
    components = _entries(
        wire.device, "getChildDeviceComponentList", "child_component_list"
    )
    entries.append(entries[0] | {"device_id": "NEW-CAMERA"})

    snapshot = await hub.async_refresh()
    assert len(snapshot.get(CHILD_DEVICES, "child_device_list")) == 1

    components.append({"device_id": "NEW-CAMERA", "component_list": []})
    snapshot = await hub.async_refresh()

    assert [
        entry["device_id"] for entry in snapshot.get(CHILD_DEVICES, "child_device_list")
    ] == [hub.children[0].info.device_id, "NEW-CAMERA"]
    assert len(hub.children) == 1


@pytest.mark.parametrize("response", [UNSUPPORTED, {"start_index": 0, "sum": 0}, {}])
async def test_hub_keeps_cameras_without_component_list(
    connect: Callable[..., Any], response: JsonObject | int
) -> None:
    """Test that a missing list of components changes nothing about the cameras."""
    wire, hub = await connect("hub_h200")
    entries = _entries(wire.device, "getChildDeviceList", "child_device_list")
    entries.append(entries[0] | {"device_id": "NEW-CAMERA"})
    wire.device.set("getChildDeviceComponentList", response)

    snapshot = await hub.async_refresh()

    assert [
        entry["device_id"] for entry in snapshot.get(CHILD_DEVICES, "child_device_list")
    ] == [hub.children[0].info.device_id]
    assert snapshot.get(CHILD_COMPONENTS) is None
    assert hub.children[0].online is True


async def test_hub_without_child_list_changes_nothing(
    connect: Callable[..., Any],
) -> None:
    """Test that a refused list of paired devices leaves the children as they are."""
    wire, hub = await connect("hub_h200")
    (child,) = hub.children
    child.online = False
    wire.device.set("getChildDeviceList", UNSUPPORTED)

    snapshot = await hub.async_refresh()

    assert snapshot.get(CHILD_DEVICES) is None
    assert snapshot.get(CHILD_COMPONENTS) is None
    assert child.online is False
    assert set(snapshot.values) == HUB_KEYS - {"child_devices"}


async def test_refresh_hub_with_long_lists(connect: Callable[..., Any]) -> None:
    """Test that a refresh reads to their end lists served in several pages."""
    wire, hub = await connect("hub_h200")
    fake = wire.device
    fake.page_size = 1
    _entries(fake, "getChildDeviceList", "child_device_list")[0][".name"] = "child_1"
    fake.calls.clear()

    snapshot = await hub.async_refresh()

    (entry,) = snapshot.get(CHILD_DEVICES, "child_device_list")
    assert entry["device_id"] == hub.children[0].info.device_id
    assert ".name" not in entry
    assert len(fake.requests("getChildDeviceList")) == 3
    assert len(fake.requests("getChildDeviceComponentList")) == 3
    assert hub.children[0].online is True


async def test_refresh_child(connect: Callable[..., Any]) -> None:
    """Test the snapshot of a camera read through the hub it is paired with."""
    wire, hub = await connect("hub_h200")
    (child,) = hub.children
    fake = wire.device.children[child.info.device_id]
    wire.device.wire.clear()

    snapshot = await child.async_refresh()

    assert snapshot.info is child.info
    assert set(snapshot.values) == CHILD_KEYS
    assert child.info.parent_id == hub.info.device_id
    assert child.info.name == "Garden camera"
    assert child.info.mac == "02:00:00:00:c4:20"
    assert child.info.battery_powered is True
    assert child.info.kind is TapoKasaDeviceKind.CAMERA
    assert snapshot.get(
        DEVICE_INFO, "device_info", "basic_info", "battery_percent"
    ) == (64)
    assert snapshot.get(IMAGE, "image") == {"switch": {"ldc": "off"}}
    assert snapshot.get(ROTATION, "image") == {"switch": {"flip_type": "off"}}
    assert snapshot.get(LIGHT_FREQUENCY, "image") == {
        "common": {"light_freq_mode": "50"}
    }
    assert snapshot.get(ALARM_CONFIG, "siren_type") == "Alarm 1"
    # Everything travelled inside the relay request of the hub.
    assert wire.device.wire
    assert all(
        request["params"]["requests"][0]["method"] == "controlChild"
        for request in wire.device.wire
    )
    assert not wire.device.calls[len(NEGOTIATION) :]
    asked = set(_methods(fake))
    assert {"getDeviceInfo", "getClockStatus", "getTimezone"} <= asked
    assert asked.isdisjoint(
        {
            "getConnectionType",
            "getDeviceIpAddress",
            "getDstRule",
            "getChildDeviceList",
            "getPresetConfig",
            "getAppComponentList",
        }
    )
    # The last detection is read, the older reader of the alarm settings not.
    assert [call.params for call in fake.requests("getLastAlarmInfo")] == [
        LAST_ALARM.params
    ]
    assert snapshot.get(LAST_ALARM, "system", "last_alarm_info") == {
        "last_alarm_type": "motion",
        "last_alarm_time": "1766239201",
    }
    assert snapshot.get(ALARM_INFO) is None
    assert snapshot.get(FIRMWARE_LATEST, "cloud_config", "upgrade_info", "type") == 0


async def test_refresh_child_fails_without_identity(
    connect: Callable[..., Any],
) -> None:
    """Test that a child which does not answer its identity read fails the refresh."""
    wire, hub = await connect("hub_h200")
    (child,) = hub.children
    wire.device.set("controlChild", -40101)

    with pytest.raises(TapoKasaDeviceError) as error:
        await child.async_refresh()

    assert (error.value.code, error.value.method) == (-40101, "getDeviceInfo")
    assert set((await hub.async_refresh()).values) == HUB_KEYS


async def test_refresh_child_keeps_its_address(connect: Callable[..., Any]) -> None:
    """Test that the identity a child answers never changes how it is addressed."""
    wire, hub = await connect("hub_h200")
    (child,) = hub.children
    address = child.info.device_id
    _basic_info(wire.device.children[address]).update(
        dev_id="SOMETHING-ELSE", device_alias="Orchard camera", parent_device_id=None
    )

    await child.async_refresh()
    await child.async_refresh()

    assert child.info.device_id == address
    assert child.info.parent_id == hub.info.device_id
    assert child.info.name == "Orchard camera"


async def test_refresh_chime(connect_chime: Callable[..., Any]) -> None:
    """Test the snapshot of a chime, with the settings of each paired doorbell."""
    wire, device = await connect_chime()
    fake = wire.device
    fake.calls.clear()

    snapshot = await device.async_refresh()

    assert snapshot.info is device.info
    assert set(snapshot.values) == {query.key for query in CHIME_QUERIES}
    assert snapshot.get(CHIME_INFO, "led_off") == 0
    assert snapshot.get(CHIME_PAIRS, "mac_list") == [FIRST_DOORBELL, SECOND_DOORBELL]
    assert len(snapshot.get(CHIME_ALARM_TYPES, "alarm_type_list")) == 6
    assert snapshot.get(CHIME_TIME, "timestamp") == 1766239255
    assert snapshot.get(CHIME_LATEST_FW, "fw_ver") == device.info.sw_version
    assert snapshot.get(CHIME_LATEST_FW, "need_to_upgrade") is False
    assert snapshot.get(CHIME_FW_DOWNLOAD, "status") == 0
    assert snapshot.get(CHIME_ALARMS) == {
        FIRST_DOORBELL: {
            "type": "Doorbell Ring 1",
            "volume": "5",
            "duration": 10,
            "on_off": 1,
        },
        SECOND_DOORBELL: {
            "type": "Doorbell Ring 2",
            "volume": "8",
            "duration": 15,
            "on_off": 1,
        },
    }
    assert [call.params for call in fake.requests("get_chime_alarm_configure")] == [
        {"mac": FIRST_DOORBELL},
        {"mac": SECOND_DOORBELL},
    ]
    assert fake.requests("get_device_info")[0].params is None
    assert fake.requests("get_latest_fw")[0].params is None
    assert len(fake.calls) == 8


async def test_chime_settings_follow_the_address_they_name(
    connect_chime: Callable[..., Any],
) -> None:
    """Test that an answer naming a paired doorbell is filed under that doorbell.

    The device of this test answers each request with the settings of the
    other doorbell, and writes the addresses its own way.
    """
    wire, device = await connect_chime()
    other = {
        FIRST_DOORBELL: SECOND_DOORBELL.replace("-", "").lower(),
        SECOND_DOORBELL: FIRST_DOORBELL.replace("-", ":"),
    }
    wire.device.set(
        "get_chime_alarm_configure",
        lambda params: {"mac": other[params["mac"]], "asked": params["mac"]},
    )

    snapshot = await device.async_refresh()

    assert snapshot.get(CHIME_ALARMS, FIRST_DOORBELL, "asked") == SECOND_DOORBELL
    assert snapshot.get(CHIME_ALARMS, SECOND_DOORBELL, "asked") == FIRST_DOORBELL
    assert set(snapshot.get(CHIME_ALARMS)) == {FIRST_DOORBELL, SECOND_DOORBELL}


@pytest.mark.parametrize("named", ["02-00-00-00-FF-FF", "unreadable", "", None, 5])
async def test_chime_settings_default_to_the_address_asked(
    connect_chime: Callable[..., Any], named: object
) -> None:
    """Test that an answer naming no paired doorbell belongs to the one asked."""
    wire, device = await connect_chime()
    wire.device.set(
        "get_chime_alarm_configure",
        lambda params: {"mac": named, "asked": params["mac"]},
    )

    snapshot = await device.async_refresh()

    assert {
        mac: settings["asked"] for mac, settings in snapshot.get(CHIME_ALARMS).items()
    } == {FIRST_DOORBELL: FIRST_DOORBELL, SECOND_DOORBELL: SECOND_DOORBELL}


async def test_chime_settings_of_one_doorbell_refused(
    connect_chime: Callable[..., Any], clock: list[float]
) -> None:
    """Test that one refused doorbell is left out without holding the read back."""
    wire, device = await connect_chime()
    fake = wire.device
    fake.set(
        "get_chime_alarm_configure",
        lambda params: -1008 if params["mac"] == FIRST_DOORBELL else {"volume": "3"},
    )

    first = await device.async_refresh()
    second = await device.async_refresh()

    assert first.get(CHIME_ALARMS) == {SECOND_DOORBELL: {"volume": "3"}}
    assert second.get(CHIME_ALARMS) == first.get(CHIME_ALARMS)
    assert len(fake.requests("get_chime_alarm_configure")) == 4


async def test_chime_settings_refused_for_every_doorbell(
    connect_chime: Callable[..., Any], clock: list[float]
) -> None:
    """Test that the read is held back when no doorbell is answered."""
    wire, device = await connect_chime()
    fake = wire.device
    fake.set("get_chime_alarm_configure", -1008)

    assert (await device.async_refresh()).get(CHIME_ALARMS) is None
    assert (await device.async_refresh()).get(CHIME_ALARMS) is None
    assert len(fake.requests("get_chime_alarm_configure")) == 2

    clock[0] += 30
    fake.set("get_chime_alarm_configure", {"volume": "3"})

    assert set((await device.async_refresh()).get(CHIME_ALARMS)) == {
        FIRST_DOORBELL,
        SECOND_DOORBELL,
    }


async def test_chime_follows_its_pair_list(
    connect_chime: Callable[..., Any], clock: list[float]
) -> None:
    """Test that the doorbells asked about are those of the last list read."""
    wire, device = await connect_chime()
    fake = wire.device
    pairs: list[object] = [SECOND_DOORBELL, 7, "02-00-00-00-D2-99"]

    fake.set("get_chime_alarm_configure", {"volume": "3"})
    fake.set("get_pair_list", {"mac_list": pairs})
    snapshot = await device.async_refresh()
    assert set(snapshot.get(CHIME_ALARMS)) == {FIRST_DOORBELL, SECOND_DOORBELL}

    snapshot = await device.async_refresh()
    assert set(snapshot.get(CHIME_ALARMS)) == {SECOND_DOORBELL, "02-00-00-00-D2-99"}

    for unusable in (-1008, {"mac_list": None}, {}):
        fake.set("get_pair_list", unusable)
        clock[0] += 30
        snapshot = await device.async_refresh()
        assert set(snapshot.get(CHIME_ALARMS)) == {SECOND_DOORBELL, "02-00-00-00-D2-99"}

    fake.set("get_pair_list", {"mac_list": []})
    await device.async_refresh()
    fake.calls.clear()
    snapshot = await device.async_refresh()

    assert snapshot.get(CHIME_ALARMS) is None
    assert not fake.requests("get_chime_alarm_configure")
    assert set(snapshot.values) == {
        query.key for query in CHIME_QUERIES if query is not CHIME_ALARMS
    }


async def test_chime_without_pair_list_at_connection(
    connect_chime: Callable[..., Any],
) -> None:
    """Test that a chime whose pair list is refused is connected all the same."""
    fake = FakeDevice.load("chime_d100c")
    fake.set("get_pair_list", [-1008, {"mac_list": [FIRST_DOORBELL]}])

    _, device = await connect_chime(fake)
    first = await device.async_refresh()
    second = await device.async_refresh()

    assert first.get(CHIME_ALARMS) is None
    assert set(second.get(CHIME_ALARMS)) == {FIRST_DOORBELL}


async def test_call(connect: Callable[..., Any]) -> None:
    """Test a write sent to a device reached directly."""
    wire, device = await connect()
    params = nest("led", "config", "enabled", value="off")

    result = await device.async_call("setLedStatus", params)

    assert result == {}
    assert wire.device.writes()[-1] == ("setLedStatus", params)


async def test_call_raises_the_refusal(connect: Callable[..., Any]) -> None:
    """Test that the error a device answers for a method is raised."""
    wire, device = await connect()
    wire.device.set("setLedStatus", -40101)

    with pytest.raises(TapoKasaDeviceError) as error:
        await device.async_call("setLedStatus")

    assert (error.value.code, error.value.method) == (-40101, "setLedStatus")


async def test_native(connect: Callable[..., Any]) -> None:
    """Test the native requests of a device reached directly."""
    wire, device = await connect()

    assert await device.async_native("get", {"cet": {"name": ["vhttpd"]}}) == {
        "cet": {"vhttpd": {"port": "8800"}}
    }
    assert await device.async_native("do", {"system": {"reboot": "null"}}) == {}
    assert wire.device.calls[-1] == ("do", {"system": {"reboot": "null"}})


async def test_child_requests_are_relayed(connect: Callable[..., Any]) -> None:
    """Test that the requests of a child travel through its hub."""
    wire, hub = await connect("hub_h200")
    (child,) = hub.children
    fake = wire.device.children[child.info.device_id]
    params = nest("lens_mask", "lens_mask_info", "enabled", value="on")

    assert await child.async_call("setLensMaskConfig", params) == {}
    assert fake.calls == [("setLensMaskConfig", params)]
    assert await hub.async_call("setLedStatus") == {}
    assert wire.device.calls[-1].method == "setLedStatus"

    fake.set("do", {})
    assert await child.async_native("do", {"system": {"reboot": "null"}}) == {}
    assert fake.calls[-1] == ("do", {"system": {"reboot": "null"}})


async def test_write_to_unreachable_child_is_refused(
    connect: Callable[..., Any],
) -> None:
    """Test that nothing but a read is sent to a child its hub cannot reach."""
    wire, hub = await connect("hub_h200")
    (child,) = hub.children
    fake = wire.device.children[child.info.device_id]
    fake.set("get", {"cet": {"vhttpd": {"port": "8800"}}})
    child.online = False
    exchanged = len(wire.requests)

    for send, name in (
        (child.async_call("setLedStatus"), "setLedStatus"),
        (child.async_call("motorMove"), "motorMove"),
        (child.async_native("set", {"audio_config": {}}), "set"),
        (child.async_native("do", {"motor": {}}), "do"),
    ):
        with pytest.raises(TapoKasaChildOfflineError) as error:
            await send
        assert (error.value.code, error.value.method) == (0, name)

    assert len(wire.requests) == exchanged
    assert not fake.calls
    assert "led" in await child.async_call("getLedStatus", LED.params)
    assert "cet" in await child.async_native("get", {"cet": {"name": ["vhttpd"]}})
    assert set((await child.async_refresh()).values) == CHILD_KEYS

    child.online = True
    assert await child.async_call("setLedStatus") == {}


@pytest.mark.parametrize(
    "method",
    ["motorMove", "motorMoveToPreset", "relativeMove", "cruiseMove", "manualCalibrate"],
)
async def test_busy_motor_is_stopped_then_moved(
    connect: Callable[..., Any], method: str
) -> None:
    """Test that a move refused during a patrol is sent again after stopping it."""
    wire, device = await connect()
    fake = wire.device
    fake.set(method, [MOTOR_BUSY, {}])
    fake.calls.clear()
    params = {"motor": {"move": {"x_coord": "10", "y_coord": "0"}}}

    assert await device.async_call(method, params) == {}

    assert fake.calls == [
        (method, params),
        ("cruiseStop", {"motor": {"cruise_stop": {}}}),
        (method, params),
    ]


async def test_busy_motor_of_a_native_move(connect: Callable[..., Any]) -> None:
    """Test the same rule for a move sent as a native request."""
    wire, device = await connect()
    fake = wire.device
    fake.set("do", [MOTOR_BUSY, {}])
    fake.calls.clear()
    payload = {"motor": {"move": {"x_coord": "0", "y_coord": "-10"}}}

    assert await device.async_native("do", payload) == {}

    assert _methods(fake) == ["do", "cruiseStop", "do"]
    assert fake.calls[-1] == ("do", payload)


async def test_busy_motor_of_a_child(connect: Callable[..., Any]) -> None:
    """Test that the patrol of a child is stopped through the hub as well."""
    wire, hub = await connect("hub_h200")
    (child,) = hub.children
    fake = wire.device.children[child.info.device_id]
    fake.set("motorMove", [MOTOR_BUSY, {}])
    fake.set("cruiseStop", {})

    assert await child.async_call("motorMove") == {}

    assert _methods(fake) == ["motorMove", "cruiseStop", "motorMove"]
    assert _methods(wire.device) == NEGOTIATION


async def test_motor_still_busy_after_the_stop(connect: Callable[..., Any]) -> None:
    """Test that a move refused again after the stop is not tried a third time."""
    wire, device = await connect()
    fake = wire.device
    fake.set("motorMove", MOTOR_BUSY)
    fake.calls.clear()

    with pytest.raises(TapoKasaDeviceError) as error:
        await device.async_call("motorMove")

    assert (error.value.code, error.value.method) == (MOTOR_BUSY, "motorMove")
    assert _methods(fake) == ["motorMove", "cruiseStop", "motorMove"]


async def test_refused_stop_ends_the_move(connect: Callable[..., Any]) -> None:
    """Test that the error of a refused stop is raised and the move given up."""
    wire, device = await connect()
    fake = wire.device
    fake.set("motorMove", MOTOR_BUSY)
    fake.set("cruiseStop", -40101)
    fake.calls.clear()

    with pytest.raises(TapoKasaDeviceError) as error:
        await device.async_call("motorMove")

    assert (error.value.code, error.value.method) == (-40101, "cruiseStop")
    assert _methods(fake) == ["motorMove", "cruiseStop"]


@pytest.mark.parametrize(
    ("method", "code"),
    [
        ("setLedStatus", MOTOR_BUSY),
        ("cruiseStop", MOTOR_BUSY),
        ("motorMove", -64304),
    ],
)
async def test_other_refusals_are_not_retried(
    connect: Callable[..., Any], method: str, code: int
) -> None:
    """Test that only a busy motor, and only for a move, earns a second try."""
    wire, device = await connect()
    fake = wire.device
    fake.set(method, code)
    fake.calls.clear()

    with pytest.raises(TapoKasaDeviceError) as error:
        await device.async_call(method)

    assert error.value.code == code
    assert _methods(fake) == [method]


@pytest.mark.parametrize(
    ("verb", "payload"),
    [
        ("do", {"system": {"reboot": "null"}}),
        ("set", {"motor": {"move": {}}}),
    ],
)
async def test_other_native_refusals_are_not_retried(
    connect: Callable[..., Any], verb: str, payload: JsonObject
) -> None:
    """Test that a native request which is no move is not sent again."""
    wire, device = await connect()
    fake = wire.device
    fake.set(verb, MOTOR_BUSY)
    fake.calls.clear()

    with pytest.raises(TapoKasaDeviceError) as error:
        await device.async_native(verb, payload)

    assert error.value.code == MOTOR_BUSY
    assert _methods(fake) == [verb]


async def test_close(connect: Callable[..., Any]) -> None:
    """Test that closing a hub ends its session and closing a child does not."""
    wire, hub = await connect("hub_h200")
    (child,) = hub.children

    await child.async_close()
    await hub.async_refresh()
    assert wire.granted == 1

    await hub.async_close()
    await hub.async_refresh()

    assert wire.granted == 2
