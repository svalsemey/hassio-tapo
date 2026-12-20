"""Tests for the identification of a device by the Tapo / Kasa client.

The UDP side is played by DiscoveryWire, which takes the place of the
datagram endpoints of the event loop and answers like a device. The HTTP side
runs on the HTTP mock, against the wire fakes of the transports where they
model the reply, and against canned replies elsewhere. Known answers computed
apart from the client pin the framing of the datagram.
"""

from collections.abc import Generator
import logging
from socket import AF_INET, gaierror
import threading
from typing import Any, Final
from unittest.mock import patch

from aiohttp import ClientConnectionError, ClientSession
from custom_components.tapo_kasa.client import probe
from custom_components.tapo_kasa.client.errors import (
    TapoKasaConnectionError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.http import async_post
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
)
from custom_components.tapo_kasa.client.probe import TapoKasaProbe, async_probe
from custom_components.tapo_kasa.client.protocol import TapoKasaProtocol
from custom_components.tapo_kasa.client.transport import create_transport
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from .fake_device import FakeDevice
from .wire_discovery import (
    CAMERA,
    CAMERA_HUB,
    CAMERA_SPAKE,
    CHIME,
    HOST,
    MAC,
    PORT,
    PROBE_FLAGS,
    SECRET,
    DiscoveryWire,
    answer,
    description,
    frame,
    read_probe,
)
from .wire_klap import HANDSHAKE1, HTML_PAGE, KlapWire
from .wire_passthrough import HOST as CAMERA_HOST, PassthroughWire
from .wire_tpap import DISCOVERY as SPAKE_OFFER

# MAC address of the simulated device, as the client reports it.
REPORTED_MAC: Final = "02:00:00:ab:cd:30"

# Addresses of the two HTTP exchanges that identify the simulated device.
CAMERA_URL: Final = f"https://{HOST}:443"
KLAP_URL: Final = f"http://{HOST}:80/app/handshake1"

# Address and account of the KLAP device of the transport fake.
KLAP_HOST: Final = "192.0.2.20"
KLAP_CREDENTIALS: Final = TapoKasaCredentials(
    username="owner@example.test", password="synthetic-password"
)

# Management blocks announced by devices.
HTTPS_ONLY: Final = {"is_support_https": True}
KLAP_BLOCK: Final = CHIME["mgt_encrypt_schm"]

# Key exchange announcement of a camera with the SPAKE2+ login.
SPAKE: Final = CAMERA_SPAKE["tpap"]


def connection(
    encryption: TapoKasaEncryption,
    port: int,
    *,
    https: bool = True,
    login_version: int | None = None,
    host: str = HOST,
) -> TapoKasaConnection:
    """Return the connection parameters expected for a device.

    The dialect follows the scheme: only KLAP devices speak the other one.
    """
    return TapoKasaConnection(
        host=host,
        port=port,
        encryption=encryption,
        dialect=TapoKasaDialect.SMART
        if encryption is TapoKasaEncryption.KLAP
        else TapoKasaDialect.CAMERA,
        https=https,
        login_version=login_version,
    )


# Parameters of the typical devices.
DIGEST_LOGIN: Final = connection(TapoKasaEncryption.PASSTHROUGH, 443, login_version=3)
SPAKE_LOGIN: Final = connection(TapoKasaEncryption.TPAP, 443, login_version=4)
KLAP_LOGIN: Final = connection(
    TapoKasaEncryption.KLAP, 80, https=False, login_version=2
)


async def identify(
    session: ClientSession, result: JsonObject, **options: Any
) -> TapoKasaProbe:
    """Identify a device that announces a description over UDP."""
    with DiscoveryWire(result) as wire:
        found = await async_probe(session, HOST, **options)
    assert wire.closed
    return found


@pytest.fixture
def silent() -> Generator[DiscoveryWire]:
    """Return a device that stays silent over UDP, with a short wait for it."""
    with (
        patch.multiple(probe, _DISCOVERY_WINDOW=0.05, _DISCOVERY_INTERVAL=0.01),
        DiscoveryWire() as wire,
    ):
        yield wire
    assert wire.closed


def test_frame_known_answers() -> None:
    """Frame a payload as the known answers of the datagram layout tell."""
    assert (
        probe._frame(b'{"params":{"rsa_key":"X"}}', 0x01020304).hex()
        == "02000001001a110001020304cce1d1f9"
        "7b22706172616d73223a7b227273615f6b6579223a2258227d7d"
    )
    # The device side of the fake is pinned by vectors of its own.
    assert frame(b"").hex() == "020000010000000000000000463cb5d3"
    assert (
        answer({"error_code": 0, "result": {}}).hex()
        == "02000001001c000000000000680e7088"
        "7b226572726f725f636f6465223a302c22726573756c74223a7b7d7d"
    )
    assert frame(
        b'{"params":{"rsa_key":"X"}}', flags=PROBE_FLAGS, serial=0x01020304
    ) == probe._frame(b'{"params":{"rsa_key":"X"}}', 0x01020304)


def test_payload_carries_one_public_key() -> None:
    """Build the payload once, with the sizes of a 2048-bit key."""
    payload = probe._payload()
    assert probe._payload() is payload
    assert len(payload) == 485
    assert payload.startswith(b'{"params":{"rsa_key":"-----BEGIN PUBLIC KEY-----\\n')
    assert payload.endswith(b'\\n-----END PUBLIC KEY-----\\n"}}')
    assert payload.count(b"\\n") == 9
    assert b"\\/" not in payload
    assert len(datagram := probe._frame(payload, 0)) == 501
    assert read_probe(datagram).key_size == 2048


async def test_datagram_sent_to_the_host_alone(session: ClientSession) -> None:
    """Send the same well-formed datagram to both ports of the host only."""
    with (
        patch.object(probe, "randbits", return_value=0x0A0B0C0D) as randbits,
        DiscoveryWire(CAMERA) as wire,
    ):
        await async_probe(session, HOST)
    randbits.assert_called_once_with(32)
    assert [(sent.host, sent.port) for sent in wire.probes] == [
        (HOST, 20002),
        (HOST, 20004),
    ]
    assert wire.probes[0].datagram == wire.probes[1].datagram
    assert len(datagram := wire.probes[0].datagram) == 501
    assert datagram[:8].hex() == "0200000101e51100"
    assert datagram[8:12].hex() == "0a0b0c0d"
    assert datagram[16:] == probe._payload()
    assert [endpoint.remote for endpoint in wire.endpoints] == [
        (HOST, 20002),
        (HOST, 20004),
    ]
    assert all(endpoint.options == {"family": AF_INET} for endpoint in wire.endpoints)
    assert wire.closed


async def test_key_generated_outside_the_event_loop(session: ClientSession) -> None:
    """Build the payload in a worker thread, never in the event loop."""
    threads = []
    payload = probe._payload()

    def build() -> bytes:
        """Record the thread that builds the payload."""
        threads.append(threading.current_thread())
        return payload

    with patch.object(probe, "_payload", build):
        await identify(session, CAMERA)
    assert threads
    assert threading.main_thread() not in threads


@pytest.mark.parametrize(
    ("result", "options", "expected"),
    [
        pytest.param(CAMERA, {}, DIGEST_LOGIN, id="camera"),
        pytest.param(
            CAMERA | {"encrypt_info": {"sym_schm": "AES", "key": "", "data": ""}},
            {},
            DIGEST_LOGIN,
            id="camera_encrypted_block",
        ),
        pytest.param(
            CAMERA
            | {
                "encrypt_type": ["1", "2"],
                "encrypt_info": {"sym_schm": "AES", "key": "", "data": ""},
            },
            {},
            connection(TapoKasaEncryption.PASSTHROUGH, 443, login_version=2),
            id="camera_plain_hash_firmware",
        ),
        pytest.param(
            CAMERA | {"mgt_encrypt_schm": {}},
            {},
            DIGEST_LOGIN,
            id="camera_without_https_flag",
        ),
        pytest.param(
            CAMERA | {"mgt_encrypt_schm": HTTPS_ONLY | {"http_port": 8443}},
            {},
            connection(TapoKasaEncryption.PASSTHROUGH, 8443, login_version=3),
            id="camera_announced_port",
        ),
        pytest.param(
            CAMERA,
            {"port": 10443},
            connection(TapoKasaEncryption.PASSTHROUGH, 10443, login_version=3),
            id="camera_given_port",
        ),
        pytest.param(
            description(
                "SMART.TAPODOORBELL",
                "D230",
                encrypt_type=["3"],
                mgt_encrypt_schm=HTTPS_ONLY,
            ),
            {},
            DIGEST_LOGIN,
            id="doorbell",
        ),
        pytest.param(CAMERA_HUB, {}, DIGEST_LOGIN, id="camera_hub"),
        pytest.param(CAMERA_SPAKE, {}, SPAKE_LOGIN, id="camera_spake"),
        pytest.param(
            CAMERA_SPAKE | {"encrypt_type": ["3"]},
            {},
            connection(TapoKasaEncryption.TPAP, 443, login_version=3),
            id="camera_spake_preferred",
        ),
        pytest.param(
            CAMERA_SPAKE | {"tpap": SPAKE | {"port": 8443}},
            {},
            connection(TapoKasaEncryption.TPAP, 8443, login_version=4),
            id="camera_spake_announced_port",
        ),
        pytest.param(
            CAMERA_SPAKE | {"tpap": SPAKE | {"port": 8443}},
            {"port": 10443},
            connection(TapoKasaEncryption.TPAP, 10443, login_version=4),
            id="camera_spake_given_port",
        ),
        pytest.param(
            CAMERA
            | {
                "encrypt_type": ["4"],
                "mgt_encrypt_schm": {
                    "is_support_https": True,
                    "encrypt_type": "TPAP",
                    "http_port": 4443,
                    "lv": 2,
                },
            },
            {},
            connection(TapoKasaEncryption.TPAP, 4443, login_version=2),
            id="camera_spake_scheme",
        ),
        pytest.param(
            CAMERA_SPAKE | {"mgt_encrypt_schm": {"is_support_https": False}},
            {},
            SPAKE_LOGIN,
            id="camera_spake_tls_announced_apart",
        ),
        pytest.param(
            CAMERA_SPAKE
            | {
                "mgt_encrypt_schm": {"is_support_https": False},
                "tpap": {"pake": [2, 5], "port": 0, "tls": 0},
            },
            {},
            connection(TapoKasaEncryption.TPAP, 80, https=False, login_version=4),
            id="camera_spake_without_tls",
        ),
        pytest.param(
            CAMERA_HUB | {"encrypt_type": ["4"], "tpap": SPAKE},
            {},
            SPAKE_LOGIN,
            id="camera_hub_spake",
        ),
        pytest.param(CHIME, {}, KLAP_LOGIN, id="chime"),
        pytest.param(
            description("SMART.TAPOHUB", "H100(EU)", mgt_encrypt_schm=KLAP_BLOCK),
            {},
            KLAP_LOGIN,
            id="sensor_hub",
        ),
        pytest.param(
            CHIME | {"tpap": SPAKE, "tpap_preferred": False},
            {},
            KLAP_LOGIN,
            id="klap_kept_over_spake",
        ),
        pytest.param(
            CHIME
            | {"mgt_encrypt_schm": {"is_support_https": False, "encrypt_type": "KLAP"}},
            {},
            connection(TapoKasaEncryption.KLAP, 80, https=False),
            id="klap_without_login_version",
        ),
        pytest.param(
            CHIME | {"mgt_encrypt_schm": KLAP_BLOCK | {"lv": 1, "http_port": 8080}},
            {},
            connection(TapoKasaEncryption.KLAP, 8080, https=False, login_version=2),
            id="klap_low_login_version",
        ),
        pytest.param(
            CHIME | {"mgt_encrypt_schm": KLAP_BLOCK | {"lv": True, "http_port": "80"}},
            {},
            connection(TapoKasaEncryption.KLAP, 80, https=False),
            id="klap_members_of_another_type",
        ),
        pytest.param(
            CHIME
            | {"mgt_encrypt_schm": {"is_support_https": True, "encrypt_type": "KLAP"}},
            {},
            connection(TapoKasaEncryption.KLAP, 4433),
            id="klap_over_https",
        ),
        pytest.param(
            CHIME,
            {"port": 8081},
            connection(TapoKasaEncryption.KLAP, 8081, https=False, login_version=2),
            id="klap_given_port",
        ),
    ],
)
async def test_parameters_from_the_description(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    result: JsonObject,
    options: dict[str, Any],
    expected: TapoKasaConnection,
) -> None:
    """Derive the connection parameters from what a device announces."""
    found = await identify(session, result, **options)
    assert found == TapoKasaProbe(
        connection=expected,
        mac=REPORTED_MAC,
        model=result["device_model"].partition("(")[0],
        device_type=result["device_type"],
    )
    assert found.connection.encryption is expected.encryption
    assert found.connection.dialect is expected.dialect
    assert aioclient_mock.call_count == 0


@pytest.mark.parametrize(
    ("result", "scheme"),
    [
        pytest.param({}, None, id="empty"),
        pytest.param(CAMERA | {"device_type": 7}, None, id="family_not_a_text"),
        pytest.param(
            description("HOMEWIFISYSTEM", "X20", role="master"),
            None,
            id="no_management_block",
        ),
        pytest.param(
            CAMERA | {"mgt_encrypt_schm": "AES"}, None, id="management_block_not_object"
        ),
        pytest.param(
            description("HOMEWIFISYSTEM", "X20", mgt_encrypt_schm=KLAP_BLOCK),
            "klap",
            id="family_without_dialect",
        ),
        pytest.param(
            description(
                "IOT.SMARTPLUGSWITCH", "HS100(UK)", mgt_encrypt_schm=KLAP_BLOCK
            ),
            "klap",
            id="first_generation_klap",
        ),
        pytest.param(
            description(
                "IOT.SMARTBULB",
                "KL130(EU)",
                mgt_encrypt_schm={"is_support_https": False, "encrypt_type": "XOR"},
            ),
            "xor",
            id="first_generation_xor",
        ),
        pytest.param(
            description("IOT.IPCAMERA", "EC60", mgt_encrypt_schm=HTTPS_ONLY),
            None,
            id="first_generation_camera",
        ),
        pytest.param(
            description(
                "SMART.TAPOROBOVAC",
                "RV30 Max(US)",
                mgt_encrypt_schm=HTTPS_ONLY
                | {"encrypt_type": "AES", "http_port": 4433},
            ),
            "aes",
            id="vacuum_aes",
        ),
        pytest.param(
            description(
                "SMART.TAPOROBOVAC",
                "RV30 Max(US)",
                mgt_encrypt_schm=HTTPS_ONLY
                | {"encrypt_type": "KLAP", "http_port": 4433},
            ),
            "klap",
            id="vacuum_klap",
        ),
        pytest.param(
            description(
                "SMART.TAPOPLUG",
                "P110(EU)",
                mgt_encrypt_schm=KLAP_BLOCK | {"encrypt_type": "TPAP"},
                tpap={"dac": 0, "noc": 0, "pake": [2], "port": 80, "tls": 0},
                tpap_preferred=True,
            ),
            "tpap",
            id="plug_spake",
        ),
        pytest.param(
            description(
                "SMART.TAPOPLUG",
                "P100",
                mgt_encrypt_schm=KLAP_BLOCK | {"encrypt_type": "AES"},
            ),
            "aes",
            id="plug_key_exchange",
        ),
        pytest.param(
            description(
                "SMART.TAPOHUB",
                "H200",
                encrypt_type=["5", "x", 6.5, "9" * 5000, None],
                mgt_encrypt_schm=HTTPS_ONLY,
            ),
            None,
            id="hub_without_scheme",
        ),
        pytest.param(
            description(
                "SMART.TAPOHUB",
                "H100(EU)",
                mgt_encrypt_schm={"is_support_https": False, "encrypt_type": ""},
                encrypt_info={"sym_schm": 3},
                tpap={"pake": "2"},
            ),
            None,
            id="hub_members_of_another_type",
        ),
    ],
)
async def test_unsupported_description(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    result: JsonObject,
    scheme: str | None,
) -> None:
    """Report a device the client cannot drive, with the scheme it announced."""
    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await identify(session, result)
    assert raised.value.scheme == scheme
    assert aioclient_mock.call_count == 0


@pytest.mark.parametrize(
    ("members", "mac", "model"),
    [
        pytest.param({"mac": "02:00:00:AB:CD:30"}, REPORTED_MAC, "C210", id="colons"),
        pytest.param({"mac": "020000abcd30"}, REPORTED_MAC, "C210", id="bare"),
        pytest.param({"mac": "02-00-00-AB-CD"}, None, "C210", id="short_address"),
        pytest.param({"mac": "02-00-00-AB-CD-ZZ"}, None, "C210", id="not_hexadecimal"),
        pytest.param({"mac": 2}, None, "C210", id="address_not_a_text"),
        pytest.param({"mac": None}, None, "C210", id="no_address"),
        pytest.param(
            {"device_model": " RV20 Max Plus (EU)"},
            REPORTED_MAC,
            "RV20 Max Plus",
            id="model_with_region",
        ),
        pytest.param({"device_model": "(EU)"}, REPORTED_MAC, None, id="region_alone"),
        pytest.param({"device_model": ""}, REPORTED_MAC, None, id="empty_model"),
        pytest.param({"device_model": 210}, REPORTED_MAC, None, id="model_not_a_text"),
    ],
)
async def test_identity_from_the_description(
    session: ClientSession, members: JsonObject, mac: str | None, model: str | None
) -> None:
    """Report the address and the model in one form, None when unusable."""
    found = await identify(session, CAMERA | members)
    assert (found.mac, found.model) == (mac, model)
    assert found.connection == DIGEST_LOGIN


async def test_encrypted_block_built_for_the_key(session: ClientSession) -> None:
    """Send a key a camera can encrypt for, and ignore what it encrypts."""
    with DiscoveryWire(CAMERA, secret=SECRET) as wire:
        found = await async_probe(session, HOST)
    assert found.connection == DIGEST_LOGIN
    assert found.mac == REPORTED_MAC
    assert wire.sealed == 1


async def test_answer_from_the_second_port(session: ClientSession) -> None:
    """Identify a device that only listens on the second discovery port."""
    with DiscoveryWire(CHIME, port=20004) as wire:
        found = await async_probe(session, HOST)
    assert found.connection == KLAP_LOGIN
    assert wire.closed


async def test_datagram_sent_again_when_lost(session: ClientSession) -> None:
    """Send the datagram again until the device answers."""
    with (
        patch.multiple(probe, _DISCOVERY_WINDOW=30.0, _DISCOVERY_INTERVAL=0.01),
        DiscoveryWire(CAMERA) as wire,
    ):
        wire.lost = 2
        found = await async_probe(session, HOST)
    assert found.connection == DIGEST_LOGIN
    assert [sent.port for sent in wire.probes] == [20002, 20004] * 3
    assert len({sent.datagram for sent in wire.probes}) == 1
    assert wire.closed


async def test_datagrams_without_description_ignored(session: ClientSession) -> None:
    """Skip what is not a description and keep the first one that is."""
    with DiscoveryWire(CAMERA) as wire:
        wire.noise = [
            b"",
            b"\x02\x00\x00\x01",
            frame(b"not a document"),
            frame(b"\xff\xfe"),
            frame(b"[1]"),
            answer({"error_code": -1}),
            answer({"error_code": 0, "result": "none"}),
            answer({"error_code": 0, "result": CHIME}),
        ]
        found = await async_probe(session, HOST)
    assert found.connection == KLAP_LOGIN
    assert found.device_type == "SMART.TAPOCHIME"
    assert wire.closed


async def test_nothing_logged_about_the_identity(
    session: ClientSession, caplog: pytest.LogCaptureFixture
) -> None:
    """Keep the address, the name and the identifiers out of the log."""
    caplog.set_level(logging.DEBUG)
    with DiscoveryWire(CAMERA, secret=SECRET):
        await async_probe(session, HOST)
    assert "device of the passthrough scheme" in caplog.text
    for secret in (
        MAC,
        REPORTED_MAC,
        "ab:cd",
        CAMERA["device_id"],
        CAMERA["device_name"],
        CAMERA["device_type"],
        CAMERA["device_model"],
        SECRET["connect_ssid"],
        "BEGIN PUBLIC KEY",
    ):
        assert secret.lower() not in caplog.text.lower()


@pytest.mark.parametrize(
    ("secure", "login_version"),
    [pytest.param(True, 3, id="digest"), pytest.param(False, 2, id="plain_hash")],
)
async def test_camera_identified_over_https(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    secure: bool,
    login_version: int,
) -> None:
    """Tell a camera from the reply to the first request of its login."""
    camera = PassthroughWire(aioclient_mock, secure=secure)
    found = await async_probe(session, CAMERA_HOST)
    assert found == TapoKasaProbe(
        connection=connection(
            TapoKasaEncryption.PASSTHROUGH,
            443,
            login_version=login_version,
            host=CAMERA_HOST,
        ),
        mac=None,
        model=None,
        device_type=None,
    )
    assert found.connection.encryption is TapoKasaEncryption.PASSTHROUGH
    assert found.connection.dialect is TapoKasaDialect.CAMERA
    # A single request, without anything derived from a password.
    assert aioclient_mock.call_count == 1
    assert len(camera.logins) == 1
    assert sorted(request := camera.logins[0]) == ["cnonce", "encrypt_type", "username"]
    assert request["encrypt_type"] == "3"
    assert request["username"] == "admin"
    assert len(cnonce := request["cnonce"]) == 16
    assert cnonce == cnonce.upper()
    assert bytes.fromhex(cnonce)
    headers = camera.login_headers[0]
    assert headers["requestByApp"] == "true"
    assert headers["User-Agent"] == "Tapo CameraClient Android"
    assert headers["Accept"] == "application/json"
    assert headers["Referer"] == f"https://{CAMERA_HOST}:443"
    assert headers["Content-Type"] == "application/json"
    # The device was asked over UDP first, more than once.
    assert len(silent.probes) >= 4
    assert {(sent.host, sent.port) for sent in silent.probes} == {
        (CAMERA_HOST, 20002),
        (CAMERA_HOST, 20004),
    }


@pytest.mark.parametrize("at_root", [True, False])
async def test_camera_with_suspended_logins(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    at_root: bool,
) -> None:
    """Recognise a camera that refuses logins for a while."""
    camera = PassthroughWire(aioclient_mock)
    camera.blocked, camera.blocked_at_root = 600, at_root
    found = await async_probe(session, CAMERA_HOST)
    assert found.connection == connection(
        TapoKasaEncryption.PASSTHROUGH,
        443,
        login_version=None if at_root else 2,
        host=CAMERA_HOST,
    )
    assert aioclient_mock.call_count == 1


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param({"error_code": -40211}, id="missing_parameters"),
        pytest.param(SPAKE_OFFER, id="suites_offered"),
    ],
)
async def test_spake_camera_identified_over_https(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    reply: JsonObject,
) -> None:
    """Tell firmware that only speaks the SPAKE2+ login from its reply."""
    aioclient_mock.post(CAMERA_URL, json=reply)
    found = await async_probe(session, HOST)
    assert found == TapoKasaProbe(
        connection=connection(TapoKasaEncryption.TPAP, 443),
        mac=None,
        model=None,
        device_type=None,
    )
    assert found.connection.encryption is TapoKasaEncryption.TPAP
    assert aioclient_mock.call_count == 1


async def test_spake_only_firmware_of_the_camera_fake(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Agree with the camera transport on the reply of SPAKE2+ firmware."""
    camera = PassthroughWire(aioclient_mock)
    camera.spake_only = True
    found = await async_probe(session, CAMERA_HOST)
    assert found.connection == connection(
        TapoKasaEncryption.TPAP, 443, host=CAMERA_HOST
    )
    assert len(camera.logins) == 1


async def test_klap_device_identified_over_http(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Tell a KLAP device from the first exchange of its handshake."""
    aioclient_mock.post(f"https://{KLAP_HOST}:443", exc=ClientConnectionError())
    device = KlapWire(aioclient_mock, FakeDevice(), KLAP_CREDENTIALS)
    found = await async_probe(session, KLAP_HOST)
    assert found == TapoKasaProbe(
        connection=connection(TapoKasaEncryption.KLAP, 80, https=False, host=KLAP_HOST),
        mac=None,
        model=None,
        device_type=None,
    )
    assert found.connection.dialect is TapoKasaDialect.SMART
    assert aioclient_mock.call_count == 2
    assert device.names() == [HANDSHAKE1]
    exchange = device.exchanges[0]
    assert len(exchange.body) == 16
    assert exchange.cookie is None
    assert exchange.content_type == "application/octet-stream"


@pytest.mark.parametrize(
    "camera_reply",
    [
        pytest.param({"json": {"error_code": -1}}, id="other_code"),
        pytest.param({"json": {"result": {}}}, id="no_code"),
        pytest.param({"json": {"error_code": ["-40413"]}}, id="code_of_another_type"),
        pytest.param({"content": HTML_PAGE}, id="page"),
        pytest.param({"status": 404}, id="empty"),
    ],
)
async def test_klap_tried_after_an_unknown_https_answer(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    camera_reply: dict[str, Any],
) -> None:
    """Go on to KLAP when the HTTPS port is not the one of a camera."""
    aioclient_mock.post(f"https://{KLAP_HOST}:443", **camera_reply)
    KlapWire(aioclient_mock, FakeDevice(), KLAP_CREDENTIALS, version=1)
    found = await async_probe(session, KLAP_HOST)
    assert found.connection == connection(
        TapoKasaEncryption.KLAP, 80, https=False, host=KLAP_HOST
    )


async def test_given_port_used_for_every_http_request(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Ask the port of the caller in both schemes, not the usual ones."""
    aioclient_mock.post(f"https://{HOST}:8443", exc=ClientConnectionError())
    aioclient_mock.post(f"http://{HOST}:8443/app/handshake1", content=bytes(48))
    found = await async_probe(session, HOST, port=8443)
    assert found.connection == connection(TapoKasaEncryption.KLAP, 8443, https=False)
    # The HTTP mock matches regardless of the port, so the requests tell it.
    assert [(call[1].scheme, call[1].port) for call in aioclient_mock.mock_calls] == [
        ("https", 8443),
        ("http", 8443),
    ]
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"https://{HOST}:8443", json={"error_code": -40211})
    found = await async_probe(session, HOST, port=8443)
    assert found.connection == connection(TapoKasaEncryption.TPAP, 8443)
    assert [(call[1].scheme, call[1].port) for call in aioclient_mock.mock_calls] == [
        ("https", 8443)
    ]


@pytest.mark.parametrize(
    ("camera_reply", "klap_reply"),
    [
        pytest.param({"content": HTML_PAGE}, {"content": HTML_PAGE}, id="pages"),
        pytest.param(
            {"json": {"error_code": 0, "result": {"tpap": {"pake": [1]}}}},
            {"content": bytes(48), "status": 403},
            id="other_suite_and_status",
        ),
        pytest.param(
            {"exc": ClientConnectionError()},
            {"content": bytes(47)},
            id="https_closed_short_answer",
        ),
        pytest.param(
            {"json": {"error_code": -40209}},
            {"exc": TimeoutError()},
            id="http_silent",
        ),
    ],
)
async def test_host_that_is_no_known_device(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    camera_reply: dict[str, Any],
    klap_reply: dict[str, Any],
) -> None:
    """Report as unsupported a host that answers without being recognised."""
    aioclient_mock.post(CAMERA_URL, **camera_reply)
    aioclient_mock.post(KLAP_URL, **klap_reply)
    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await async_probe(session, HOST)
    assert raised.value.scheme is None
    assert aioclient_mock.call_count == 2


@pytest.mark.parametrize(
    ("failure", "cause"),
    [
        pytest.param(ClientConnectionError(), TapoKasaConnectionError, id="refused"),
        pytest.param(TimeoutError(), TapoKasaTimeoutError, id="silent"),
    ],
)
async def test_host_that_answers_nothing(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    failure: Exception,
    cause: type[TapoKasaConnectionError],
) -> None:
    """Report as unreachable a host that answers on none of its ports."""
    aioclient_mock.post(CAMERA_URL, exc=failure)
    aioclient_mock.post(KLAP_URL, exc=failure)
    with pytest.raises(TapoKasaConnectionError) as raised:
        await async_probe(session, HOST)
    assert type(raised.value) is TapoKasaConnectionError
    assert type(raised.value.__cause__) is cause
    assert aioclient_mock.call_count == 2
    assert silent.probes


async def test_time_limit_of_the_http_requests(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Give each HTTP exchange the time limit of the caller."""
    aioclient_mock.post(CAMERA_URL, json={"error_code": -40211})
    with patch.object(probe, "async_post", wraps=async_post) as posted:
        await async_probe(session, HOST, timeout=3.5)
        assert posted.call_args.kwargs["timeout"] == 3.5
        aioclient_mock.clear_requests()
        aioclient_mock.post(CAMERA_URL, exc=ClientConnectionError())
        aioclient_mock.post(KLAP_URL, content=bytes(48))
        await async_probe(session, HOST)
    assert [call.kwargs["timeout"] for call in posted.call_args_list] == [
        3.5,
        10.0,
        10.0,
    ]


@pytest.mark.parametrize(
    ("errors", "opened"),
    [
        pytest.param({20002: OSError("network down")}, 0, id="no_socket"),
        pytest.param({20004: gaierror("no address")}, 1, id="second_socket"),
    ],
)
async def test_sockets_refused_by_the_network(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    errors: dict[int, OSError],
    opened: int,
) -> None:
    """Fall back on HTTP when the datagram cannot be sent, closing what was opened."""
    aioclient_mock.post(CAMERA_URL, json={"error_code": -40211})
    with DiscoveryWire(CAMERA) as wire:
        wire.errors = errors
        found = await async_probe(session, HOST)
    assert found.connection == connection(TapoKasaEncryption.TPAP, 443)
    assert found.mac is None
    assert len(wire.endpoints) == opened
    assert wire.closed
    assert not wire.probes


async def test_ipv6_host_identified_over_http(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Write an IPv6 address between brackets in the addresses asked."""
    host = "2001:db8::30"
    aioclient_mock.post(f"https://[{host}]:443", exc=ClientConnectionError())
    aioclient_mock.post(f"http://[{host}]:80/app/handshake1", content=bytes(48))
    with DiscoveryWire() as wire:
        wire.errors = dict.fromkeys((20002, 20004), gaierror("no address"))
        found = await async_probe(session, host)
    assert found.connection == connection(
        TapoKasaEncryption.KLAP, 80, https=False, host=host
    )


async def test_other_host_does_not_answer_for_the_device(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Only take the description of the host that was asked."""
    aioclient_mock.post(f"https://{CAMERA_HOST}:443", json={"error_code": -40211})
    with (
        patch.multiple(probe, _DISCOVERY_WINDOW=0.05, _DISCOVERY_INTERVAL=0.01),
        DiscoveryWire(CHIME, port=PORT) as wire,
    ):
        found = await async_probe(session, CAMERA_HOST)
    assert found.device_type is None
    assert found.connection.encryption is TapoKasaEncryption.TPAP
    assert wire.closed


@pytest.mark.usefixtures("no_retry_pause")
async def test_camera_parameters_open_a_session(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Log in to a camera with the parameters its identification returned."""
    camera = PassthroughWire(
        aioclient_mock, FakeDevice(responses={"getLensMaskConfig": {"enabled": "on"}})
    )
    found = await async_probe(session, CAMERA_HOST)
    protocol = TapoKasaProtocol(
        create_transport(session, found.connection, camera.credentials),
        found.connection.dialect,
    )
    assert await protocol.async_call("getLensMaskConfig") == {"enabled": "on"}
    await protocol.async_close()


@pytest.mark.usefixtures("no_retry_pause")
async def test_klap_parameters_open_a_session(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Shake hands with a KLAP device with the parameters its identification returned."""
    aioclient_mock.post(f"https://{KLAP_HOST}:443", exc=ClientConnectionError())
    KlapWire(
        aioclient_mock,
        FakeDevice(TapoKasaDialect.SMART, {"get_device_info": {"model": "D100C"}}),
        KLAP_CREDENTIALS,
    )
    found = await async_probe(session, KLAP_HOST)
    protocol = TapoKasaProtocol(
        create_transport(session, found.connection, KLAP_CREDENTIALS),
        found.connection.dialect,
    )
    assert await protocol.async_call("get_device_info") == {"model": "D100C"}
    await protocol.async_close()
