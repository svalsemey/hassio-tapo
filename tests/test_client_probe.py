"""Tests for the identification of a device by the Tapo / Kasa client.

The UDP side is played by DiscoveryWire, which takes the place of the
datagram endpoints of the event loop and answers like a device, of the
current families or of the first Kasa generation. The HTTP side runs on the
HTTP mock, against the wire fakes of the transports, which answer the
identification requests as the devices of their scheme do, and against
canned replies elsewhere. Known answers computed apart from the client pin
the framing and the obfuscation of the datagrams, and properties check the
readers of the answers on any input.
"""

from collections.abc import Generator
from dataclasses import replace
from json import dumps, loads
import logging
import re
from socket import AF_INET, gaierror
import threading
from typing import Any, Final
from unittest.mock import patch

from aiohttp import ClientConnectionError, ClientSession
from custom_components.tapo_kasa.client import aes, probe, transport
from custom_components.tapo_kasa.client.const import HIGHEST_PORT, LOCKOUT_DELAY
from custom_components.tapo_kasa.client.crypto import md5_hex, sha1_hex, sha256_hex
from custom_components.tapo_kasa.client.errors import (
    TapoKasaConnectionError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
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
from hypothesis import example, given, strategies as st
import pytest
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from .conftest import HOST as FIXTURE_HOST, Wire, connection_of
from .fake_device import ALL_FIXTURES, FakeDevice, fixture_content
from .strategies import COMPARABLE_VALUES
from .wire_aes import HANDSHAKE as KEY_EXCHANGE_STEP, LOGIN, AesWire
from .wire_discovery import (
    CAMERA,
    CAMERA_HUB,
    CAMERA_SPAKE,
    CHIME,
    CHIME_KEY_EXCHANGE,
    CHIME_SPAKE,
    HOST,
    HUB,
    HUB_KLAP,
    HUB_SPAKE,
    IR_HUB,
    KASA_HUB,
    KASA_HUB_SPAKE,
    LEGACY_PORT,
    LEGACY_QUERY,
    MAC,
    PORT,
    PROBE_FLAGS,
    SECRET,
    STORAGE_HUB,
    DiscoveryWire,
    answer,
    clarify,
    description,
    frame,
    obfuscate,
    read_probe,
    sysinfo,
)
from .wire_klap import HANDSHAKE1, HANDSHAKE2, HTML_PAGE, KlapWire
from .wire_passthrough import HOST as CAMERA_HOST, PassthroughWire
from .wire_tpap import DISCOVERY as SPAKE_OFFER, HOST as TPAP_HOST, TpapWire

# MAC address of the simulated device, as the client reports it.
REPORTED_MAC: Final = "02:00:00:ab:cd:30"

# Addresses of the HTTP exchanges that identify the simulated device.
DISCOVER_URL: Final = f"http://{HOST}:80/"
KLAP_URL: Final = f"http://{HOST}:80/app/handshake1"
KEY_EXCHANGE_URL: Final = f"http://{HOST}:80/app"
CAMERA_URL: Final = f"https://{HOST}:443"

# The same exchanges as the HTTP mock logs them: scheme, port and path.
DISCOVER: Final = ("http", 80, "/")
HANDSHAKE: Final = ("http", 80, "/app/handshake1")
KEY_EXCHANGE: Final = ("http", 80, "/app")
CAMERA_LOGIN: Final = ("https", 443, "/")
EVERY_REQUEST: Final = [DISCOVER, HANDSHAKE, KEY_EXCHANGE, CAMERA_LOGIN]

# Address of the KLAP device of the transport fake, and the account of the
# simulated devices that log in with a TP-Link account.
KLAP_HOST: Final = "192.0.2.20"
ACCOUNT: Final = TapoKasaCredentials(
    username="owner@example.test", password="synthetic-password"
)

# Management blocks announced by devices.
HTTPS_ONLY: Final = {"is_support_https": True}
KLAP_BLOCK: Final = CHIME["mgt_encrypt_schm"]

# Key exchange announcement of a camera with the SPAKE2+ login, and the offer
# of a device of the SMART dialect that expects it over plain HTTP.
SPAKE: Final = CAMERA_SPAKE["tpap"]
PLAIN_OFFER: Final = HUB_SPAKE["tpap"]

# What a device of the SMART dialect answers to the discover request: an
# offer of the SPAKE2+ login, a preference without an offer, and the answer
# of firmware whose third-party compatibility keeps the older scheme.
SMART_OFFER: Final = {
    "error_code": 0,
    "result": {"sub_method": "discover", "mac": MAC, "tpap": PLAIN_OFFER},
}
SPAKE_PREFERRED: Final = {
    "error_code": 0,
    "result": {"sub_method": "discover", "tpap_preferred": True},
}
OLDER_SCHEME_KEPT: Final = {
    "error_code": 0,
    "result": {"sub_method": "discover", "tpap_preferred": False},
}

# Answer of a device that does not know the request, or the key exchange.
UNKNOWN_REQUEST: Final = {"error_code": 1003}

# Fixtures that describe what their device announces over UDP.
ANNOUNCING_FIXTURES: Final = tuple(
    name for name in ALL_FIXTURES if "discovery" in fixture_content(name)
)

# Login requests of one attempt on a device of each scheme: the two
# exchanges of a KLAP handshake, the key exchange and the login of the older
# SMART firmware, the discover request and the two steps of a SPAKE2+ login,
# and the challenge and the digest of a camera login.
LOGIN_REQUESTS: Final = {
    TapoKasaEncryption.KLAP: 2,
    TapoKasaEncryption.AES: 2,
    TapoKasaEncryption.TPAP: 3,
    TapoKasaEncryption.PASSTHROUGH: 2,
}

# Method by which a device of each dialect describes itself.
IDENTITY_METHODS: Final = {
    TapoKasaDialect.SMART: "get_device_info",
    TapoKasaDialect.CAMERA: "getDeviceInfo",
}

# Descriptions close to the ones devices announce, every member of any type.
DESCRIPTIONS: Final = st.fixed_dictionaries(
    {},
    optional={
        "device_type": st.sampled_from(
            [
                "SMART.IPCAMERA",
                "SMART.TAPODOORBELL",
                "SMART.TAPOHUB",
                "SMART.KASAHUB",
                "SMART.TAPOCHIME",
                "SMART.TAPOPLUG",
                "SMART.TAPOROBOVAC",
                "IOT.SMARTPLUGSWITCH",
                "HOMEWIFISYSTEM",
            ]
        )
        | COMPARABLE_VALUES,
        "mgt_encrypt_schm": st.fixed_dictionaries(
            {},
            optional={
                "encrypt_type": st.sampled_from(["KLAP", "AES", "TPAP", ""])
                | COMPARABLE_VALUES,
                "is_support_https": st.booleans() | COMPARABLE_VALUES,
                "http_port": st.integers(-1, 70000) | COMPARABLE_VALUES,
                "lv": st.integers(-1, 5) | COMPARABLE_VALUES,
            },
        )
        | COMPARABLE_VALUES,
        "encrypt_type": st.lists(
            st.sampled_from(["1", "2", "3", "4", 3]) | COMPARABLE_VALUES, max_size=3
        )
        | COMPARABLE_VALUES,
        "encrypt_info": st.fixed_dictionaries(
            {}, optional={"sym_schm": st.just("AES") | COMPARABLE_VALUES}
        )
        | COMPARABLE_VALUES,
        "tpap": st.fixed_dictionaries(
            {},
            optional={
                "tls": st.integers(-1, 3) | COMPARABLE_VALUES,
                "port": st.integers(-1, 70000) | COMPARABLE_VALUES,
                "pake": st.lists(st.integers(0, 5), max_size=3) | COMPARABLE_VALUES,
                "dac": st.integers(0, 2) | COMPARABLE_VALUES,
            },
        )
        | COMPARABLE_VALUES,
        "mac": st.just(MAC) | COMPARABLE_VALUES,
        "device_model": st.just("H100(EU)") | COMPARABLE_VALUES,
    },
)


def smart(
    encryption: TapoKasaEncryption,
    port: int = 80,
    *,
    https: bool = False,
    login_version: int | None = None,
    host: str = HOST,
) -> TapoKasaConnection:
    """Return the connection parameters expected for a device of the SMART dialect."""
    return TapoKasaConnection(
        host=host,
        port=port,
        encryption=encryption,
        dialect=TapoKasaDialect.SMART,
        https=https,
        login_version=login_version,
    )


def camera(
    encryption: TapoKasaEncryption,
    port: int = 443,
    *,
    https: bool = True,
    login_version: int | None = None,
    host: str = HOST,
) -> TapoKasaConnection:
    """Return the connection parameters expected for a device of the camera dialect."""
    return TapoKasaConnection(
        host=host,
        port=port,
        encryption=encryption,
        dialect=TapoKasaDialect.CAMERA,
        https=https,
        login_version=login_version,
    )


# Parameters of the typical devices.
DIGEST_LOGIN: Final = camera(TapoKasaEncryption.PASSTHROUGH, login_version=3)
SPAKE_LOGIN: Final = camera(TapoKasaEncryption.TPAP, login_version=4)
KLAP_LOGIN: Final = smart(TapoKasaEncryption.KLAP, login_version=2)
KEY_EXCHANGE_LOGIN: Final = smart(TapoKasaEncryption.AES, login_version=2)
SMART_SPAKE_LOGIN: Final = smart(TapoKasaEncryption.TPAP, login_version=2)


async def identify(
    session: ClientSession, result: JsonObject, **options: Any
) -> TapoKasaProbe:
    """Identify a device that announces a description over UDP."""
    with DiscoveryWire(result) as wire:
        found = await async_probe(session, HOST, **options)
    assert wire.closed
    return found


def requests(aioclient_mock: AiohttpClientMocker) -> list[tuple[str, int | None, str]]:
    """Return the scheme, port and path of each request the HTTP mock received."""
    return [
        (url.scheme, url.port, url.path) for _, url, *_ in aioclient_mock.mock_calls
    ]


def close_the_rest(aioclient_mock: AiohttpClientMocker, authority: str = HOST) -> None:
    """Close every port of a host that no answer was registered for.

    The HTTP mock takes the first registration that matches, so this comes
    after the answers of the test.
    """
    aioclient_mock.post(
        re.compile(rf"^https?://{re.escape(authority)}(?:[:/]|$)"),
        exc=ClientConnectionError(),
    )


def camera_root(
    aioclient_mock: AiohttpClientMocker, *, login: JsonObject, discover: JsonObject
) -> list[JsonObject]:
    """Register the HTTPS root of a camera; return the parameters it receives.

    The root answers the discover request and every other login request
    with the replies given.
    """
    received: list[JsonObject] = []

    async def reply(method: str, url: URL, data: bytes) -> AiohttpClientMockResponse:
        """Answer one login request."""
        received.append(params := loads(data)["params"])
        return AiohttpClientMockResponse(
            method,
            url,
            json=discover if params.get("sub_method") == "discover" else login,
        )

    aioclient_mock.post(CAMERA_URL, side_effect=reply)
    return received


def login_requests(wire: Wire) -> int:
    """Return the number of login requests a wire fake received."""
    match wire:
        case KlapWire():
            return sum(name in (HANDSHAKE1, HANDSHAKE2) for name in wire.names())
        case AesWire():
            return sum(kind in (KEY_EXCHANGE_STEP, LOGIN) for kind in wire.kinds())
        case TpapWire():
            return len(wire.steps())
    return len(wire.logins)


def smart_wire(
    aioclient_mock: AiohttpClientMocker,
    encryption: TapoKasaEncryption,
    device: FakeDevice,
) -> Wire:
    """Register a device of the SMART dialect bound to the account, on a scheme."""
    match encryption:
        case TapoKasaEncryption.KLAP:
            return KlapWire(aioclient_mock, device, ACCOUNT, base=f"http://{HOST}")
        case TapoKasaEncryption.AES:
            return AesWire(aioclient_mock, device, ACCOUNT, host=HOST)
    return TpapWire(
        aioclient_mock,
        device,
        host=HOST,
        password=ACCOUNT.password,
        dialect=TapoKasaDialect.SMART,
        username=ACCOUNT.username,
    )


async def call_once(
    session: ClientSession,
    connection: TapoKasaConnection,
    credentials: TapoKasaCredentials,
) -> JsonObject:
    """Log in with connection parameters and ask the device to describe itself."""
    protocol = TapoKasaProtocol(
        create_transport(session, connection, credentials), connection.dialect
    )
    try:
        return await protocol.async_call(IDENTITY_METHODS[connection.dialect])
    finally:
        await protocol.async_close()


def identification(
    result: JsonObject, port: int | None
) -> TapoKasaProbe | TapoKasaUnsupportedError:
    """Return what a description identifies, or the refusal it gets."""
    try:
        return probe._identify(HOST, port, result)
    except TapoKasaUnsupportedError as err:
        return err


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


def test_legacy_obfuscation_known_answers() -> None:
    """Obfuscate the legacy request and clarify an answer as the known answers tell."""
    assert probe._LEGACY_QUERY == LEGACY_QUERY
    assert (
        probe._obfuscate(LEGACY_QUERY).hex()
        == "d0f281f88bff9af7d5ef94b6d1b4c09fec95e68fe187e8caf08bf68bf6"
    )
    assert (
        probe._clarify(
            bytes.fromhex(
                "d0f281f88bff9af7d5ef94b6d1b4c09fec95e68fe187e8caf08b"
                "a9ccbecc93f09ffb9ebc86b6cbb6cb"
            )
        )
        == b'{"system":{"get_sysinfo":{"err_code":0}}}'
    )
    assert probe._obfuscate(b"") == probe._clarify(b"") == b""
    # The device side of the fake is pinned by the same vector.
    assert obfuscate(LEGACY_QUERY) == probe._obfuscate(LEGACY_QUERY)


@given(st.binary(max_size=300))
@example(b"")
@example(bytes(range(256)))
def test_obfuscation_round_trip(data: bytes) -> None:
    """Clarify what was obfuscated, as the device side does, whatever the bytes."""
    assert len(obfuscated := probe._obfuscate(data)) == len(data)
    assert probe._clarify(obfuscated) == data
    assert obfuscated == obfuscate(data)
    assert probe._clarify(data) == clarify(data)


async def test_datagrams_sent_to_the_host_alone(session: ClientSession) -> None:
    """Send the current datagram to both ports and the legacy one to its own."""
    with (
        patch.object(probe, "randbits", return_value=0x0A0B0C0D) as randbits,
        DiscoveryWire(CAMERA) as wire,
    ):
        await async_probe(session, HOST)
    randbits.assert_called_once_with(32)
    assert [(sent.host, sent.port) for sent in wire.probes] == [
        (HOST, 20002),
        (HOST, 20004),
        (HOST, LEGACY_PORT),
    ]
    assert wire.probes[0].datagram == wire.probes[1].datagram
    assert len(datagram := wire.probes[0].datagram) == 501
    assert datagram[:8].hex() == "0200000101e51100"
    assert datagram[8:12].hex() == "0a0b0c0d"
    assert datagram[16:] == probe._payload()
    assert wire.probes[2].datagram == obfuscate(LEGACY_QUERY)
    assert [endpoint.remote for endpoint in wire.endpoints] == [
        (HOST, 20002),
        (HOST, 20004),
        (HOST, LEGACY_PORT),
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
            camera(TapoKasaEncryption.PASSTHROUGH, login_version=2),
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
            camera(TapoKasaEncryption.PASSTHROUGH, 8443, login_version=3),
            id="camera_announced_port",
        ),
        pytest.param(
            CAMERA | {"mgt_encrypt_schm": HTTPS_ONLY | {"http_port": HIGHEST_PORT + 1}},
            {},
            DIGEST_LOGIN,
            id="camera_announced_port_out_of_range",
        ),
        pytest.param(
            CAMERA,
            {"port": 10443},
            camera(TapoKasaEncryption.PASSTHROUGH, 10443, login_version=3),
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
        pytest.param(STORAGE_HUB, {}, DIGEST_LOGIN, id="storage_camera_hub"),
        pytest.param(CAMERA_SPAKE, {}, SPAKE_LOGIN, id="camera_spake"),
        pytest.param(
            CAMERA_SPAKE | {"encrypt_type": ["3"]},
            {},
            camera(TapoKasaEncryption.TPAP, login_version=3),
            id="camera_spake_preferred",
        ),
        pytest.param(
            CAMERA_SPAKE | {"tpap": SPAKE | {"port": 8443}},
            {},
            camera(TapoKasaEncryption.TPAP, 8443, login_version=4),
            id="camera_spake_announced_port",
        ),
        pytest.param(
            CAMERA_SPAKE | {"tpap": SPAKE | {"port": HIGHEST_PORT + 1}},
            {},
            SPAKE_LOGIN,
            id="camera_spake_announced_port_out_of_range",
        ),
        pytest.param(
            CAMERA_SPAKE | {"tpap": SPAKE | {"port": 8443}},
            {"port": 10443},
            camera(TapoKasaEncryption.TPAP, 10443, login_version=4),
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
            camera(TapoKasaEncryption.TPAP, 4443, login_version=2),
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
            camera(TapoKasaEncryption.TPAP, 80, https=False, login_version=4),
            id="camera_spake_without_tls",
        ),
        pytest.param(
            CAMERA_HUB | {"encrypt_type": ["4"], "tpap": SPAKE},
            {},
            SPAKE_LOGIN,
            id="camera_hub_spake",
        ),
        pytest.param(CHIME, {}, KLAP_LOGIN, id="chime"),
        pytest.param(CHIME_SPAKE, {}, SMART_SPAKE_LOGIN, id="chime_spake"),
        pytest.param(
            CHIME_KEY_EXCHANGE, {}, KEY_EXCHANGE_LOGIN, id="chime_key_exchange"
        ),
        pytest.param(HUB, {}, KEY_EXCHANGE_LOGIN, id="hub_key_exchange"),
        pytest.param(
            HUB | {"mgt_encrypt_schm": {"encrypt_type": "AES"}},
            {},
            smart(TapoKasaEncryption.AES),
            id="hub_key_exchange_of_first_firmware",
        ),
        pytest.param(
            HUB | {"mgt_encrypt_schm": HUB["mgt_encrypt_schm"] | {"http_port": 8080}},
            {},
            smart(TapoKasaEncryption.AES, 8080, login_version=2),
            id="hub_key_exchange_announced_port",
        ),
        pytest.param(
            HUB,
            {"port": 8081},
            smart(TapoKasaEncryption.AES, 8081, login_version=2),
            id="hub_key_exchange_given_port",
        ),
        pytest.param(HUB_KLAP, {}, KLAP_LOGIN, id="hub_klap"),
        pytest.param(KASA_HUB, {}, KLAP_LOGIN, id="kasa_hub_klap_kept"),
        pytest.param(IR_HUB, {}, KLAP_LOGIN, id="hub_with_infrared"),
        pytest.param(HUB_SPAKE, {}, SMART_SPAKE_LOGIN, id="hub_spake"),
        pytest.param(KASA_HUB_SPAKE, {}, SMART_SPAKE_LOGIN, id="kasa_hub_spake"),
        pytest.param(
            HUB_SPAKE | {"tpap": PLAIN_OFFER | {"dac": 1}},
            {},
            SMART_SPAKE_LOGIN,
            id="hub_spake_with_attestation_certificate",
        ),
        pytest.param(
            HUB_SPAKE | {"tpap": PLAIN_OFFER | {"tls": 1, "dac": 1, "port": 443}},
            {},
            smart(TapoKasaEncryption.TPAP, 443, https=True, login_version=2),
            id="hub_spake_over_tls_with_attestation_certificate",
        ),
        pytest.param(
            HUB_SPAKE | {"tpap": PLAIN_OFFER | {"port": 8080}},
            {},
            smart(TapoKasaEncryption.TPAP, 8080, login_version=2),
            id="hub_spake_offered_port",
        ),
        pytest.param(
            HUB_SPAKE,
            {"port": 8081},
            smart(TapoKasaEncryption.TPAP, 8081, login_version=2),
            id="hub_spake_given_port",
        ),
        pytest.param(
            {key: value for key, value in HUB_SPAKE.items() if key != "tpap"},
            {},
            SMART_SPAKE_LOGIN,
            id="hub_spake_usual_settings",
        ),
        pytest.param(
            HUB_SPAKE | {"tpap": PLAIN_OFFER | {"tls": 1, "port": 443}},
            {},
            smart(TapoKasaEncryption.TPAP, 443, https=True, login_version=2),
            id="hub_spake_over_tls",
        ),
        pytest.param(
            HUB_SPAKE | {"mgt_encrypt_schm": {"is_support_https": False}},
            {},
            smart(TapoKasaEncryption.TPAP),
            id="hub_spake_announced_by_its_offer",
        ),
        pytest.param(
            CHIME | {"tpap": SPAKE, "tpap_preferred": False},
            {},
            KLAP_LOGIN,
            id="klap_kept_over_spake",
        ),
        pytest.param(
            description(
                "SMART.TAPOPLUG",
                "P110(EU)",
                mgt_encrypt_schm=KLAP_BLOCK | {"encrypt_type": "TPAP"},
                tpap=PLAIN_OFFER,
                tpap_preferred=True,
            ),
            {},
            SMART_SPAKE_LOGIN,
            id="plug_spake",
        ),
        pytest.param(
            description(
                "SMART.TAPOPLUG",
                "P100",
                mgt_encrypt_schm=KLAP_BLOCK | {"encrypt_type": "AES"},
            ),
            {},
            KEY_EXCHANGE_LOGIN,
            id="plug_key_exchange",
        ),
        pytest.param(
            CHIME
            | {"mgt_encrypt_schm": {"is_support_https": False, "encrypt_type": "KLAP"}},
            {},
            smart(TapoKasaEncryption.KLAP),
            id="klap_without_login_version",
        ),
        pytest.param(
            CHIME | {"mgt_encrypt_schm": KLAP_BLOCK | {"lv": 1, "http_port": 8080}},
            {},
            smart(TapoKasaEncryption.KLAP, 8080, login_version=2),
            id="klap_low_login_version",
        ),
        pytest.param(
            CHIME | {"mgt_encrypt_schm": KLAP_BLOCK | {"http_port": HIGHEST_PORT}},
            {},
            smart(TapoKasaEncryption.KLAP, HIGHEST_PORT, login_version=2),
            id="klap_highest_port",
        ),
        pytest.param(
            CHIME | {"mgt_encrypt_schm": KLAP_BLOCK | {"http_port": HIGHEST_PORT + 1}},
            {},
            KLAP_LOGIN,
            id="klap_announced_port_out_of_range",
        ),
        pytest.param(
            CHIME | {"mgt_encrypt_schm": KLAP_BLOCK | {"lv": True, "http_port": "80"}},
            {},
            smart(TapoKasaEncryption.KLAP),
            id="klap_members_of_another_type",
        ),
        pytest.param(
            CHIME
            | {"mgt_encrypt_schm": {"is_support_https": True, "encrypt_type": "KLAP"}},
            {},
            smart(TapoKasaEncryption.KLAP, 4433, https=True),
            id="klap_over_https",
        ),
        pytest.param(
            CHIME,
            {"port": 8081},
            smart(TapoKasaEncryption.KLAP, 8081, login_version=2),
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


# Families of the matrix of schemes, and the management block of each scheme
# with what goes with it: the SPAKE2+ login is offered over plain HTTP.
MATRIX_FAMILIES: Final = {
    "chime": ("SMART.TAPOCHIME", "D100C(US)"),
    "hub": ("SMART.TAPOHUB", "H100(EU)"),
    "camera": ("SMART.IPCAMERA", "C210"),
    "vacuum": ("SMART.TAPOROBOVAC", "RV30 Max(US)"),
}
MATRIX_SCHEMES: Final = {
    "klap": ("KLAP", {}),
    "tpap": ("TPAP", {"tpap": PLAIN_OFFER}),
    "aes": ("AES", {}),
}

# Outcome of each pair: the parameters found, or the scheme of the refusal.
# A camera speaks its own dialect whatever it announces.
MATRIX: Final = {
    **{
        (family, "klap"): smart(TapoKasaEncryption.KLAP, login_version=2)
        for family in ("chime", "hub")
    },
    **{
        (family, "tpap"): smart(TapoKasaEncryption.TPAP, login_version=2)
        for family in ("chime", "hub")
    },
    **{
        (family, "aes"): smart(TapoKasaEncryption.AES, login_version=2)
        for family in ("chime", "hub")
    },
    ("camera", "klap"): camera(TapoKasaEncryption.PASSTHROUGH, login_version=2),
    ("camera", "tpap"): camera(
        TapoKasaEncryption.TPAP, 80, https=False, login_version=2
    ),
    ("camera", "aes"): camera(TapoKasaEncryption.PASSTHROUGH, login_version=2),
    **{("vacuum", scheme): scheme for scheme in MATRIX_SCHEMES},
}


@pytest.mark.parametrize("family", MATRIX_FAMILIES)
@pytest.mark.parametrize("scheme", MATRIX_SCHEMES)
async def test_scheme_matrix(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    family: str,
    scheme: str,
) -> None:
    """Accept or refuse each family on each scheme over plain HTTP, as the matrix says."""
    announced, members = MATRIX_SCHEMES[scheme]
    result = description(
        *MATRIX_FAMILIES[family],
        mgt_encrypt_schm={
            "encrypt_type": announced,
            "is_support_https": False,
            "lv": 2,
        },
        **members,
    )
    if isinstance(expected := MATRIX[family, scheme], str):
        with pytest.raises(TapoKasaUnsupportedError) as raised:
            await identify(session, result)
        assert raised.value.scheme == expected
    else:
        assert (await identify(session, result)).connection == expected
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
                "SMART.TAPOROBOVAC",
                "RV20 Max Plus(EU)",
                mgt_encrypt_schm=HTTPS_ONLY | {"encrypt_type": "TPAP"},
                tpap={"dac": 1, "pake": [2], "port": 4433, "tls": 2},
            ),
            "tpap",
            id="vacuum_spake",
        ),
        pytest.param(
            HUB_SPAKE | {"tpap": PLAIN_OFFER | {"tls": 2, "port": 4433}},
            "tpap",
            id="hub_spake_over_vendor_tls",
        ),
        pytest.param(
            KASA_HUB_SPAKE | {"tpap": KASA_HUB_SPAKE["tpap"] | {"tls": 2}},
            "tpap",
            id="kasa_hub_spake_over_vendor_tls",
        ),
        pytest.param(
            HUB_SPAKE | {"tpap": PLAIN_OFFER | {"pake": [0]}},
            "tpap",
            id="hub_in_setup_mode",
        ),
        pytest.param(
            KASA_HUB_SPAKE | {"tpap": KASA_HUB_SPAKE["tpap"] | {"pake": [0, 2]}},
            "tpap",
            id="kasa_hub_in_setup_mode",
        ),
        pytest.param(
            KASA_HUB_SPAKE | {"tpap": KASA_HUB_SPAKE["tpap"] | {"pake": [1, 3]}},
            "tpap",
            id="kasa_hub_spake_without_password_suite",
        ),
        pytest.param(
            KASA_HUB_SPAKE | {"tpap": KASA_HUB_SPAKE["tpap"] | {"port": 0}},
            "tpap",
            id="kasa_hub_spake_without_port",
        ),
        pytest.param(
            HUB_SPAKE | {"tpap": PLAIN_OFFER | {"pake": [5]}},
            "tpap",
            id="hub_spake_without_password_suite",
        ),
        pytest.param(
            HUB_SPAKE | {"tpap": PLAIN_OFFER | {"port": "80"}},
            "tpap",
            id="hub_spake_port_of_another_type",
        ),
        pytest.param(
            HUB | {"mgt_encrypt_schm": {"encrypt_type": "NOISE"}},
            "noise",
            id="hub_unknown_scheme",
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


@given(DESCRIPTIONS, st.none() | st.integers(1, HIGHEST_PORT))
@example(HUB_SPAKE, None)
@example(CAMERA_SPAKE, 10443)
def test_identification_is_total(result: JsonObject, port: int | None) -> None:
    """Give consistent parameters or refuse the device, whatever it announces."""
    if isinstance(found := identification(result, port), TapoKasaUnsupportedError):
        assert found.scheme is None or found.scheme == found.scheme.lower()
        return
    connection = found.connection
    assert found.device_type == result["device_type"]
    assert found.device_type.startswith("SMART.")
    assert found.device_type != "SMART.TAPOROBOVAC"
    assert 0 < connection.port <= HIGHEST_PORT
    assert port is None or connection.port == port
    if connection.dialect is TapoKasaDialect.CAMERA:
        assert connection.encryption in {
            TapoKasaEncryption.PASSTHROUGH,
            TapoKasaEncryption.TPAP,
        }
    if connection.encryption is TapoKasaEncryption.PASSTHROUGH:
        assert connection.https
    if connection.encryption is TapoKasaEncryption.KLAP:
        assert connection.login_version in {None, 2, 3, 4, 5}
    if connection.encryption is TapoKasaEncryption.AES:
        assert not connection.https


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


@given(
    st.binary(min_size=6, max_size=6), st.sampled_from(["-", ":", ""]), st.booleans()
)
def test_mac_address_in_one_form(raw: bytes, separator: str, upper: bool) -> None:
    """Report a MAC address alike whatever its separators and its case."""
    text = separator.join(f"{byte:02x}" for byte in raw)
    assert probe._mac(text.upper() if upper else text) == raw.hex(":")
    assert probe._mac(raw.hex(":")) == raw.hex(":")


@given(COMPARABLE_VALUES)
def test_mac_address_reading_is_total(value: Any) -> None:
    """Read any member as a MAC address in its one form, or as none."""
    assert (mac := probe._mac(value)) is None or probe._mac(mac) == mac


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
    """Send the datagrams again until the device answers."""
    with (
        patch.multiple(probe, _DISCOVERY_WINDOW=30.0, _DISCOVERY_INTERVAL=0.01),
        DiscoveryWire(CAMERA) as wire,
    ):
        wire.lost = 2
        found = await async_probe(session, HOST)
    assert found.connection == DIGEST_LOGIN
    assert [sent.port for sent in wire.probes] == [20002, 20004, LEGACY_PORT] * 3
    assert len({sent.datagram for sent in wire.probes}) == 2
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


@given(
    st.binary(max_size=64)
    | COMPARABLE_VALUES.map(lambda value: answer({"result": value}))
)
def test_description_reading_is_total(datagram: bytes) -> None:
    """Read a description or nothing from any datagram, or refuse it as unusable."""
    try:
        result = probe._description(datagram)
    except TapoKasaResponseError:
        return
    assert result is None or isinstance(result, dict)


# System information of a plug of the first Kasa generation.
LEGACY_PLUG: Final = sysinfo(
    sw_ver="1.5.6 Build 191125 Rel.083657",
    hw_ver="2.0",
    model="HS110(EU)",
    deviceId="0123456789ABCDEF0123456789ABCDEF01234567",
    alias="Synthetic plug",
    mic_type="IOT.SMARTPLUGSWITCH",
    mac="02:00:00:AB:CD:30",
    latitude_i=0,
    longitude_i=0,
)


@pytest.mark.parametrize(
    "legacy",
    [
        pytest.param(LEGACY_PLUG, id="plug"),
        pytest.param(
            sysinfo(
                model="KL130(EU)",
                type="IOT.SMARTBULB",
                mic_mac="020000ABCD30",
                alias="Synthetic bulb",
            ),
            id="family_under_its_other_name",
        ),
        pytest.param(
            sysinfo(
                system={
                    "type": "IOT.IPCAMERA",
                    "model": "EC60(US)",
                    "mic_mac": "02:00:00:AB:CD:30",
                    "alias": "Synthetic camera",
                }
            ),
            id="camera",
        ),
    ],
)
async def test_first_generation_device_refused(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    legacy: JsonObject,
) -> None:
    """Refuse a device of the first Kasa generation from its answer, at once."""
    caplog.set_level(logging.DEBUG)
    with (
        patch.object(probe, "_DISCOVERY_INTERVAL", 0.01),
        DiscoveryWire(legacy=legacy) as wire,
        pytest.raises(TapoKasaUnsupportedError) as raised,
    ):
        await async_probe(session, HOST)
    assert raised.value.scheme == "xor"
    # Nothing was asked over HTTP, so no login attempt was spent.
    assert aioclient_mock.call_count == 0
    assert [sent.port for sent in wire.probes] == [20002, 20004, LEGACY_PORT]
    assert wire.closed
    assert "device of the first Kasa generation" in caplog.text
    for secret in ("Synthetic", "HS110", "EC60", "ab:cd", "abcd30", "0123456789"):
        assert secret.lower() not in caplog.text.lower()


async def test_first_generation_answer_after_noise(session: ClientSession) -> None:
    """Skip what does not name a family before the answer that does."""
    wire = DiscoveryWire(legacy=LEGACY_PLUG)
    wire.noise = [
        b"",
        b"\xab",
        obfuscate(b"[1]"),
        obfuscate(b'{"system": 1}'),
        obfuscate(b'{"system": {"get_sysinfo": {"mic_type": ""}}}'),
        obfuscate(dumps(sysinfo(type=7)).encode()),
        obfuscate(dumps(sysinfo(system={"type": None})).encode()),
    ]
    with (
        patch.object(probe, "_DISCOVERY_INTERVAL", 0.01),
        wire,
        pytest.raises(TapoKasaUnsupportedError) as raised,
    ):
        await async_probe(session, HOST)
    assert raised.value.scheme == "xor"


async def test_first_generation_answer_without_family(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Count an answer that names no family as silence."""
    close_the_rest(aioclient_mock)
    with (
        patch.multiple(probe, _DISCOVERY_WINDOW=0.05, _DISCOVERY_INTERVAL=0.01),
        DiscoveryWire(legacy=sysinfo(alias="Synthetic")) as wire,
        pytest.raises(TapoKasaConnectionError),
    ):
        await async_probe(session, HOST)
    assert requests(aioclient_mock) == EVERY_REQUEST
    assert wire.closed


async def test_current_answer_preferred_to_the_legacy_one(
    session: ClientSession,
) -> None:
    """Take a device that answers both datagrams from its description."""
    with DiscoveryWire(CHIME, legacy=LEGACY_PLUG) as wire:
        found = await async_probe(session, HOST)
    assert found.connection == KLAP_LOGIN
    assert wire.closed


@given(
    st.binary(max_size=64)
    | COMPARABLE_VALUES.map(lambda value: obfuscate(dumps(value).encode()))
)
@example(obfuscate(dumps(LEGACY_PLUG).encode()))
def test_legacy_answer_reading_is_total(datagram: bytes) -> None:
    """Read a family or nothing from any datagram, or refuse it as unusable."""
    try:
        family = probe._legacy_family(datagram)
    except TapoKasaResponseError:
        return
    assert family is None or (isinstance(family, str) and family)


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


@pytest.mark.usefixtures("no_retry_pause")
@pytest.mark.parametrize("fixture_name", ANNOUNCING_FIXTURES)
async def test_announced_device_logged_in_once(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    fake_device: FakeDevice,
    encryption: TapoKasaEncryption,
    wire: Wire,
) -> None:
    """Log in to an announced device with the fewest login requests.

    The identification over UDP sends nothing over HTTP, so an attempt costs
    the login requests of its scheme alone.
    """
    with DiscoveryWire.announcing(
        fake_device.discovery, host=FIXTURE_HOST
    ) as discovery:
        found = await async_probe(session, FIXTURE_HOST)
    assert discovery.closed
    assert aioclient_mock.call_count == 0
    expected = connection_of(encryption, fake_device.dialect)
    assert found.connection.encryption is expected.encryption
    assert found.connection.dialect is expected.dialect
    assert (found.connection.https, found.connection.port) == (
        expected.https,
        expected.port,
    )
    assert found.device_type is not None
    assert found.mac is not None
    assert await call_once(session, found.connection, wire.credentials)
    assert login_requests(wire) == LOGIN_REQUESTS[encryption]


@pytest.mark.usefixtures("no_retry_pause")
@pytest.mark.parametrize(
    "firmware",
    [
        pytest.param((HUB, HUB_KLAP, HUB_SPAKE), id="hub"),
        pytest.param((CHIME, CHIME_SPAKE, CHIME_KEY_EXCHANGE), id="chime"),
    ],
)
async def test_device_followed_across_its_firmware(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    firmware: tuple[JsonObject, ...],
) -> None:
    """Follow a device whose firmware moves to another scheme, with one account.

    Each identification takes the scheme the device announces then, and the
    same account logs in to it, so no new credentials are needed.
    """
    device = FakeDevice(TapoKasaDialect.SMART, {"get_device_info": {"model": "H"}})
    for result in firmware:
        aioclient_mock.clear_requests()
        found = await identify(session, result)
        assert found.mac == REPORTED_MAC
        wire = smart_wire(aioclient_mock, found.connection.encryption, device)
        assert await call_once(session, found.connection, ACCOUNT) == {"model": "H"}
        assert login_requests(wire) == LOGIN_REQUESTS[found.connection.encryption]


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
    camera_wire = PassthroughWire(aioclient_mock, secure=secure)
    found = await async_probe(session, CAMERA_HOST)
    assert found == TapoKasaProbe(
        connection=camera(
            TapoKasaEncryption.PASSTHROUGH,
            login_version=login_version,
            host=CAMERA_HOST,
        ),
        mac=None,
        model=None,
        device_type=None,
    )
    assert found.connection.encryption is TapoKasaEncryption.PASSTHROUGH
    assert found.connection.dialect is TapoKasaDialect.CAMERA
    # The plain HTTP port of a camera is closed, and a single login request,
    # without anything derived from a password, reaches its HTTPS port.
    assert requests(aioclient_mock) == EVERY_REQUEST
    assert len(camera_wire.logins) == 1
    assert sorted(request := camera_wire.logins[0]) == [
        "cnonce",
        "encrypt_type",
        "username",
    ]
    assert request["encrypt_type"] == "3"
    assert request["username"] == "admin"
    assert len(cnonce := request["cnonce"]) == 16
    assert cnonce == cnonce.upper()
    assert bytes.fromhex(cnonce)
    headers = camera_wire.login_headers[0]
    assert headers["requestByApp"] == "true"
    assert headers["User-Agent"] == "Tapo CameraClient Android"
    assert headers["Accept"] == "application/json"
    assert headers["Referer"] == f"https://{CAMERA_HOST}:443"
    assert headers["Content-Type"] == "application/json"
    # The device was asked over UDP first, more than once.
    assert len(silent.probes) >= 6
    assert {(sent.host, sent.port) for sent in silent.probes} == {
        (CAMERA_HOST, 20002),
        (CAMERA_HOST, 20004),
        (CAMERA_HOST, LEGACY_PORT),
    }


@pytest.mark.parametrize("at_root", [True, False])
async def test_camera_with_suspended_logins(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    at_root: bool,
) -> None:
    """Report a camera that refuses logins for a while, then keep away from it.

    The login request that tells it is the last one the camera receives
    while the suspension lasts: identifying it again sends nothing to its
    HTTPS port.
    """
    camera_wire = PassthroughWire(aioclient_mock)
    camera_wire.blocked, camera_wire.blocked_at_root = 600, at_root
    for _ in range(2):
        with pytest.raises(TapoKasaLockoutError) as raised:
            await async_probe(session, CAMERA_HOST)
        assert raised.value.code == -40404
        assert 0 < raised.value.seconds <= 600
    assert len(camera_wire.logins) == 1


async def test_spake_camera_identified_over_https(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Tell firmware that only speaks the SPAKE2+ login from its discover answer."""
    camera_wire = PassthroughWire(aioclient_mock)
    camera_wire.spake_only = True
    found = await async_probe(session, CAMERA_HOST)
    assert found == TapoKasaProbe(
        connection=camera(TapoKasaEncryption.TPAP, host=CAMERA_HOST),
        mac=None,
        model=None,
        device_type=None,
    )
    assert found.connection.encryption is TapoKasaEncryption.TPAP
    assert [login.get("sub_method") for login in camera_wire.logins] == [
        None,
        "discover",
    ]
    assert camera_wire.logins[1] == {"sub_method": "discover"}
    assert camera_wire.login_headers[1]["Referer"] == f"https://{CAMERA_HOST}:443"


@pytest.mark.parametrize(
    ("firmware", "identification"),
    [
        pytest.param(None, [None], id="digest"),
        pytest.param("spake_only", [None, "discover"], id="spake_only"),
        pytest.param("turned_away", [None, "discover"], id="turned_away"),
    ],
)
async def test_camera_probed_on_connections_of_their_own(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    firmware: str | None,
    identification: list[str | None],
) -> None:
    """Test that every request sent to a camera asks it to close its connection.

    Camera hubs close theirs after each answer whatever they announce, and
    a request written on a connection already closed fails. The first login
    request of the identification, the discover request that may follow it
    and the discover request asked of a camera already known therefore go
    on connections of their own.
    """
    camera_wire = PassthroughWire(aioclient_mock)
    if firmware is not None:
        setattr(camera_wire, firmware, True)
    await async_probe(session, CAMERA_HOST)
    await probe.async_probe_spake(session, replace(DIGEST_LOGIN, host=CAMERA_HOST))

    assert [login.get("sub_method") for login in camera_wire.logins] == [
        *identification,
        "discover",
    ]
    assert [headers.get("Connection") for headers in camera_wire.login_headers] == [
        "close"
    ] * len(camera_wire.logins)


@pytest.mark.parametrize(
    ("login", "discover", "options", "expected"),
    [
        pytest.param(
            SPAKE_OFFER, None, {}, camera(TapoKasaEncryption.TPAP), id="suites_offered"
        ),
        pytest.param(
            {"error_code": -40413, "result": {"tpap": {"pake": [2, 5]}}},
            None,
            {},
            camera(TapoKasaEncryption.TPAP),
            id="suites_offered_beside_a_challenge",
        ),
        pytest.param(
            {"error_code": -40211},
            {
                "error_code": 0,
                "result": {"tpap": {"pake": [2], "port": 8080, "tls": 0}},
            },
            {},
            camera(TapoKasaEncryption.TPAP, 8080, https=False),
            id="offer_over_plain_http",
        ),
        pytest.param(
            {"error_code": -40211},
            {"error_code": 0, "result": {"tpap": {"pake": [2], "tls": 0}}},
            {},
            camera(TapoKasaEncryption.TPAP, 80, https=False),
            id="offer_over_plain_http_without_port",
        ),
        pytest.param(
            {"error_code": -40211},
            {
                "error_code": 0,
                "result": {"tpap": {"pake": [2], "port": HIGHEST_PORT + 1, "tls": 0}},
            },
            {},
            camera(TapoKasaEncryption.TPAP, 80, https=False),
            id="offer_over_plain_http_port_out_of_range",
        ),
        pytest.param(
            {"error_code": -40211},
            {"error_code": 0, "result": {"tpap": {}}},
            {},
            camera(TapoKasaEncryption.TPAP),
            id="offer_without_settings",
        ),
        pytest.param(
            {"error_code": -40211},
            {"error_code": 0, "result": {}},
            {},
            camera(TapoKasaEncryption.TPAP),
            id="discover_granted_without_offer",
        ),
        pytest.param(
            {"error_code": -40211},
            {"error_code": -40209},
            {},
            camera(TapoKasaEncryption.TPAP),
            id="discover_refused_as_invalid",
        ),
        pytest.param(
            {"error_code": -40211},
            {"error_code": -40211},
            {"port": 8443},
            camera(TapoKasaEncryption.TPAP, 8443),
            id="discover_refused_on_a_given_port",
        ),
        pytest.param(
            {"error_code": -40211},
            SPAKE_OFFER,
            {"port": 8443},
            camera(TapoKasaEncryption.TPAP, 8443),
            id="given_port",
        ),
    ],
)
async def test_spake_camera_parameters(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    login: JsonObject,
    discover: JsonObject | None,
    options: dict[str, Any],
    expected: TapoKasaConnection,
) -> None:
    """Run the SPAKE2+ login of a camera where its offer says."""
    received = camera_root(aioclient_mock, login=login, discover=discover or {})
    close_the_rest(aioclient_mock)
    found = await async_probe(session, HOST, **options)
    assert found.connection == expected
    assert len(received) == (1 if discover is None else 2)


async def test_camera_refusing_every_login(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Take the usual SPAKE2+ settings for a camera that refuses every login request.

    Firmware that only takes the SPAKE2+ login and offers nothing to the
    discover request answers the way a camera whose third-party
    compatibility turns the client away does: the login tells them apart,
    not the identification, which asks for no account.
    """
    camera_wire = PassthroughWire(aioclient_mock)
    camera_wire.turned_away = True
    found = await async_probe(session, CAMERA_HOST)
    assert found.connection == camera(TapoKasaEncryption.TPAP, host=CAMERA_HOST)
    assert [login.get("sub_method") for login in camera_wire.logins] == [
        None,
        "discover",
    ]
    assert len(requests(aioclient_mock)) == 5


async def test_camera_locked_at_discover(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Report the suspension a camera announces to the discover request."""
    camera_root(
        aioclient_mock,
        login={"error_code": -40211},
        discover={"error_code": -40404, "result": {"data": {"sec_left": 600}}},
    )
    close_the_rest(aioclient_mock)
    with pytest.raises(TapoKasaLockoutError) as raised:
        await async_probe(session, HOST)
    assert raised.value.seconds == 600


async def test_smart_device_offering_spake(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Identify a device of the SMART dialect from the offer of its discover answer."""
    device = TpapWire(
        aioclient_mock,
        FakeDevice(TapoKasaDialect.SMART, {"get_device_info": {"model": "H"}}),
        dialect=TapoKasaDialect.SMART,
    )
    found = await async_probe(session, TPAP_HOST)
    assert found == TapoKasaProbe(
        connection=smart(TapoKasaEncryption.TPAP, host=TPAP_HOST),
        mac=None,
        model=None,
        device_type=None,
    )
    # The discover request settles the scheme alone.
    assert requests(aioclient_mock) == [DISCOVER]
    assert [step.step for step in device.steps()] == ["discover"]
    headers = aioclient_mock.mock_calls[0][3]
    assert headers["requestByApp"] == "true"
    assert headers["Accept"] == "application/json"
    assert headers["Referer"] == f"http://{TPAP_HOST}:80"
    assert loads(aioclient_mock.mock_calls[0][2]) == {
        "method": "login",
        "params": {"sub_method": "discover"},
    }
    assert await call_once(session, found.connection, device.credentials) == {
        "model": "H"
    }


@pytest.mark.parametrize(
    ("reply", "options", "expected"),
    [
        pytest.param(SMART_OFFER, {}, smart(TapoKasaEncryption.TPAP), id="offer"),
        pytest.param(
            SPAKE_PREFERRED, {}, smart(TapoKasaEncryption.TPAP), id="usual_settings"
        ),
        pytest.param(
            {
                "error_code": 0,
                "result": {"tpap": PLAIN_OFFER | {"port": 8080}, "tpap_preferred": 1},
            },
            {},
            smart(TapoKasaEncryption.TPAP, 8080),
            id="offered_port",
        ),
        pytest.param(
            SMART_OFFER,
            {"port": 8081},
            smart(TapoKasaEncryption.TPAP, 8081),
            id="given_port",
        ),
        pytest.param(
            {"error_code": 0, "result": {"tpap": KASA_HUB_SPAKE["tpap"]}},
            {},
            smart(TapoKasaEncryption.TPAP),
            id="attestation_certificate",
        ),
        pytest.param(
            {
                "error_code": 0,
                "result": {"tpap": PLAIN_OFFER | {"tls": 1, "dac": 1, "port": 443}},
            },
            {},
            smart(TapoKasaEncryption.TPAP, 443, https=True),
            id="attestation_certificate_over_tls",
        ),
    ],
)
async def test_smart_spake_parameters(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    reply: JsonObject,
    options: dict[str, Any],
    expected: TapoKasaConnection,
) -> None:
    """Run the SPAKE2+ login of a SMART device where its discover answer says."""
    aioclient_mock.post(DISCOVER_URL, json=reply)
    close_the_rest(aioclient_mock)
    assert (await async_probe(session, HOST, **options)).connection == expected
    assert len(requests(aioclient_mock)) == 1


@pytest.mark.parametrize(
    "offer",
    [
        pytest.param(PLAIN_OFFER | {"tls": 2, "port": 4433}, id="vendor_tls"),
        pytest.param(PLAIN_OFFER | {"dac": 1, "tls": 2}, id="certificate_vendor_tls"),
        pytest.param(PLAIN_OFFER | {"pake": [0]}, id="setup_mode"),
        pytest.param(PLAIN_OFFER | {"dac": 1, "pake": [0, 2]}, id="certificate_setup"),
        pytest.param(PLAIN_OFFER | {"port": HIGHEST_PORT + 1}, id="port_out_of_range"),
    ],
)
async def test_smart_spake_offer_refused(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    offer: JsonObject,
) -> None:
    """Refuse an offer the client cannot take, without any further request."""
    aioclient_mock.post(DISCOVER_URL, json={"error_code": 0, "result": {"tpap": offer}})
    close_the_rest(aioclient_mock)
    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await async_probe(session, HOST)
    assert raised.value.scheme == "tpap"
    assert requests(aioclient_mock) == [DISCOVER]


@pytest.mark.parametrize(
    ("reply", "seconds"),
    [
        pytest.param(
            {
                "error_code": -2101,
                "error_info": {"lockedMinute": 3, "remainAttempts": 0},
            },
            180,
            id="minutes_told",
        ),
        pytest.param({"error_code": -2101}, 0, id="minutes_untold"),
    ],
)
async def test_smart_device_locked_at_discover(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    reply: JsonObject,
    seconds: int,
) -> None:
    """Report the lockout a device announces, without any further request.

    Identifying the device again while the lockout lasts sends nothing; one
    of unknown length is reported with the delay the client assumes, which
    it lasts.
    """
    aioclient_mock.post(DISCOVER_URL, json=reply)
    close_the_rest(aioclient_mock)
    with pytest.raises(TapoKasaLockoutError) as raised:
        await async_probe(session, HOST)
    assert raised.value.seconds == (seconds or LOCKOUT_DELAY)
    assert raised.value.code == -2101
    with pytest.raises(TapoKasaLockoutError) as raised:
        await async_probe(session, HOST)
    assert 0 < raised.value.seconds <= (seconds or LOCKOUT_DELAY)
    assert raised.value.code == -2101
    assert requests(aioclient_mock) == [DISCOVER]


async def test_key_exchange_answers_a_lockout(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Report the lockout a key exchange answers, then keep away from the device."""
    aioclient_mock.post(DISCOVER_URL, json=OLDER_SCHEME_KEPT)
    aioclient_mock.post(
        KEY_EXCHANGE_URL, json={"error_code": -40404, "data": {"sec_left": 60}}
    )
    close_the_rest(aioclient_mock)
    for _ in range(2):
        with pytest.raises(TapoKasaLockoutError) as raised:
            await async_probe(session, HOST)
        assert raised.value.code == -40404
        assert 0 < raised.value.seconds <= 60
    assert requests(aioclient_mock) == [DISCOVER, HANDSHAKE, KEY_EXCHANGE]


async def test_klap_device_identified_over_http(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Tell a KLAP device from the first exchange of its handshake."""
    device = KlapWire(aioclient_mock, FakeDevice(), ACCOUNT)
    found = await async_probe(session, KLAP_HOST)
    assert found == TapoKasaProbe(
        connection=smart(TapoKasaEncryption.KLAP, host=KLAP_HOST),
        mac=None,
        model=None,
        device_type=None,
    )
    assert found.connection.dialect is TapoKasaDialect.SMART
    # The device answers the discover request with its short page.
    assert requests(aioclient_mock) == [DISCOVER, HANDSHAKE]
    assert device.names() == [HANDSHAKE1]
    exchange = device.exchanges[0]
    assert len(exchange.body) == 16
    assert exchange.cookie is None
    assert exchange.content_type == "application/octet-stream"


@pytest.mark.usefixtures("no_retry_pause")
async def test_key_exchange_device_identified_over_http(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Tell a device of the older SMART firmware from its key exchange."""
    device = AesWire(
        aioclient_mock,
        FakeDevice(TapoKasaDialect.SMART, {"get_device_info": {"model": "H"}}),
        ACCOUNT,
    )
    found = await async_probe(session, HOST)
    assert found == TapoKasaProbe(
        connection=KEY_EXCHANGE_LOGIN, mac=None, model=None, device_type=None
    )
    assert requests(aioclient_mock) == [DISCOVER, HANDSHAKE, KEY_EXCHANGE]
    # A key exchange, and no login.
    assert device.kinds() == [KEY_EXCHANGE_STEP]
    assert device.logins == 0
    handshake = loads(device.exchanges[0].body)
    assert list(handshake) == ["method", "params"]
    assert handshake["method"] == "handshake"
    assert list(handshake["params"]) == ["key"]
    assert await call_once(session, found.connection, ACCOUNT) == {"model": "H"}
    assert login_requests(device) == 1 + LOGIN_REQUESTS[TapoKasaEncryption.AES]


async def test_spake_firmware_behind_the_key_exchange(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Take the SPAKE2+ login of firmware that refuses its announced key exchange."""
    device = AesWire(aioclient_mock)
    device.spake_only = True
    found = await async_probe(session, HOST)
    assert found.connection == smart(TapoKasaEncryption.TPAP)
    assert requests(aioclient_mock) == [DISCOVER, HANDSHAKE, KEY_EXCHANGE]


@pytest.mark.parametrize(
    "refusal",
    [pytest.param(403, id="forbidden"), pytest.param(HTML_PAGE, id="page")],
)
async def test_klap_refused_then_spake_found(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    refusal: int | bytes,
) -> None:
    """Go past a refused KLAP handshake to the scheme that is spoken."""
    aioclient_mock.post(DISCOVER_URL, json=OLDER_SCHEME_KEPT)
    aioclient_mock.post(KEY_EXCHANGE_URL, json=UNKNOWN_REQUEST)
    KlapWire(
        aioclient_mock, FakeDevice(), ACCOUNT, base=f"http://{HOST}"
    ).refusal = refusal
    found = await async_probe(session, HOST)
    assert found.connection == smart(TapoKasaEncryption.TPAP)
    assert requests(aioclient_mock) == [DISCOVER, HANDSHAKE, KEY_EXCHANGE]


async def test_spake_offer_settles_before_klap(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Take the offer of firmware that forbids KLAP, without trying KLAP."""
    aioclient_mock.post(DISCOVER_URL, json=SMART_OFFER)
    KlapWire(aioclient_mock, FakeDevice(), ACCOUNT, base=f"http://{HOST}").refusal = 403
    found = await async_probe(session, HOST)
    assert found.connection == smart(TapoKasaEncryption.TPAP)
    assert requests(aioclient_mock) == [DISCOVER]


@pytest.mark.usefixtures("no_retry_pause")
async def test_device_followed_across_its_firmware_over_http(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Follow a device without UDP whose firmware moves to the SPAKE2+ login."""
    device = FakeDevice(TapoKasaDialect.SMART, {"get_device_info": {"model": "H"}})
    for encryption in (
        TapoKasaEncryption.AES,
        TapoKasaEncryption.KLAP,
        TapoKasaEncryption.TPAP,
    ):
        aioclient_mock.clear_requests()
        smart_wire(aioclient_mock, encryption, device)
        found = await async_probe(session, HOST)
        assert found.connection == smart(
            encryption,
            login_version=2 if encryption is TapoKasaEncryption.AES else None,
        )
        assert await call_once(session, found.connection, ACCOUNT) == {"model": "H"}


@pytest.mark.parametrize(
    "replies",
    [
        pytest.param(
            [{"content": HTML_PAGE}] * 4,
            id="pages",
        ),
        pytest.param(
            [
                {"json": UNKNOWN_REQUEST},
                {"status": 403},
                {"json": {"error_code": -1010}},
                {"json": {"error_code": -40209}},
            ],
            id="refusals",
        ),
        pytest.param(
            [
                {"json": OLDER_SCHEME_KEPT},
                {"content": bytes(47)},
                {"json": {"error_code": -1501}},
                {"json": {"error_code": 0, "result": {"tpap": {"pake": [1]}}}},
            ],
            id="near_misses",
        ),
        pytest.param(
            [
                {"exc": ClientConnectionError()},
                {"content": bytes(48), "status": 403},
                {"json": {"error_code": 9999}},
                {"json": {"result": {}}},
            ],
            id="closed_and_forbidden",
        ),
        pytest.param(
            [
                {"json": {"error_code": 0, "result": []}},
                {"exc": TimeoutError()},
                {"json": {"error_code": "1003"}},
                {"json": {"error_code": ["-40413"]}},
            ],
            id="members_of_another_type",
        ),
        pytest.param(
            [
                {"json": {"error_code": -40210}},
                {"status": 404},
                {"json": {"error_code": 0, "result": {"key": "not base64"}}},
                {"status": 404},
            ],
            id="unusable",
        ),
    ],
)
async def test_host_that_is_no_known_device(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    silent: DiscoveryWire,
    replies: list[dict[str, Any]],
) -> None:
    """Report as unsupported a host that answers without being recognised."""
    for url, reply in zip(
        (DISCOVER_URL, KLAP_URL, KEY_EXCHANGE_URL, CAMERA_URL), replies, strict=True
    ):
        aioclient_mock.post(url, **reply)
    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await async_probe(session, HOST)
    assert raised.value.scheme is None
    assert requests(aioclient_mock) == EVERY_REQUEST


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
    aioclient_mock.post(KEY_EXCHANGE_URL, status=503)
    aioclient_mock.post(
        re.compile(rf"^https?://{re.escape(HOST)}(?:[:/]|$)"), exc=failure
    )
    with pytest.raises(TapoKasaConnectionError) as raised:
        await async_probe(session, HOST)
    assert type(raised.value) is TapoKasaConnectionError
    assert type(raised.value.__cause__) is cause
    assert requests(aioclient_mock) == EVERY_REQUEST
    assert silent.probes


async def test_no_credential_in_any_identification_request(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Send nothing derived from an account, whatever the host answers."""
    camera_wire = PassthroughWire(aioclient_mock, host=HOST)
    camera_wire.turned_away = True
    assert (await async_probe(session, HOST)).connection.encryption is (
        TapoKasaEncryption.TPAP
    )
    bodies = [call[2] for call in aioclient_mock.mock_calls]
    assert len(bodies) == 5
    password = camera_wire.credentials.password
    for body in bodies:
        assert isinstance(body, bytes)
        for secret in (
            password,
            md5_hex(password),
            sha256_hex(password),
            sha1_hex(password),
            ACCOUNT.username,
            ACCOUNT.password,
        ):
            assert secret.lower().encode() not in body.lower()


async def test_time_limit_of_the_http_requests(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Give each HTTP exchange the time limit of the caller."""
    PassthroughWire(aioclient_mock, host=HOST).spake_only = True
    with (
        patch.object(probe, "async_post", wraps=async_post) as probe_post,
        patch.object(transport, "async_post", wraps=async_post) as login_post,
        patch.object(aes, "async_post", wraps=async_post) as key_post,
    ):
        await async_probe(session, HOST, timeout=3.5)
        await async_probe(session, HOST)
    timeouts = [
        call.kwargs["timeout"]
        for post in (login_post, probe_post, key_post)
        for call in post.call_args_list
    ]
    assert sorted(timeouts) == [3.5] * 5 + [10.0] * 5


async def test_given_port_used_for_every_http_request(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Ask the port of the caller in every scheme, not the usual ones."""
    aioclient_mock.post(CAMERA_URL, json={"error_code": -40413})
    close_the_rest(aioclient_mock)
    found = await async_probe(session, HOST, port=8443)
    assert found.connection == camera(TapoKasaEncryption.PASSTHROUGH, 8443)
    # The HTTP mock matches regardless of the port, so the requests tell it.
    assert requests(aioclient_mock) == [
        ("http", 8443, "/"),
        ("http", 8443, "/app/handshake1"),
        ("http", 8443, "/app"),
        ("https", 8443, "/"),
    ]
    aioclient_mock.clear_requests()
    aioclient_mock.post(KLAP_URL, content=bytes(48))
    close_the_rest(aioclient_mock)
    found = await async_probe(session, HOST, port=8443)
    assert found.connection == smart(TapoKasaEncryption.KLAP, 8443)
    assert requests(aioclient_mock) == [
        ("http", 8443, "/"),
        ("http", 8443, "/app/handshake1"),
    ]


async def test_ipv6_host_identified_over_http(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Write an IPv6 address between brackets in the addresses asked."""
    host = "2001:db8::30"
    aioclient_mock.post(f"http://[{host}]:80/app/handshake1", content=bytes(48))
    close_the_rest(aioclient_mock, f"[{host}]")
    with DiscoveryWire() as wire:
        wire.errors = {20002: gaierror("no address")}
        found = await async_probe(session, host)
    assert found.connection == smart(TapoKasaEncryption.KLAP, host=host)
    assert [str(call[1]) for call in aioclient_mock.mock_calls] == [
        f"http://[{host}]",
        f"http://[{host}]/app/handshake1",
    ]


@pytest.mark.parametrize(
    ("errors", "opened"),
    [
        pytest.param({20002: OSError("network down")}, 0, id="no_socket"),
        pytest.param({20004: gaierror("no address")}, 1, id="second_socket"),
        pytest.param({LEGACY_PORT: OSError("port refused")}, 2, id="legacy_socket"),
    ],
)
async def test_sockets_refused_by_the_network(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    errors: dict[int, OSError],
    opened: int,
) -> None:
    """Fall back on HTTP when the datagrams cannot be sent, closing what was opened."""
    PassthroughWire(aioclient_mock, host=HOST).spake_only = True
    with DiscoveryWire(CAMERA) as wire:
        wire.errors = errors
        found = await async_probe(session, HOST)
    assert found.connection == camera(TapoKasaEncryption.TPAP)
    assert found.mac is None
    assert len(wire.endpoints) == opened
    assert wire.closed
    assert not wire.probes


async def test_other_host_does_not_answer_for_the_device(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Only take the description of the host that was asked."""
    PassthroughWire(aioclient_mock).spake_only = True
    with (
        patch.multiple(probe, _DISCOVERY_WINDOW=0.05, _DISCOVERY_INTERVAL=0.01),
        DiscoveryWire(CHIME, port=PORT, legacy=LEGACY_PLUG) as wire,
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
    camera_wire = PassthroughWire(
        aioclient_mock, FakeDevice(responses={"getLensMaskConfig": {"enabled": "on"}})
    )
    found = await async_probe(session, CAMERA_HOST)
    protocol = TapoKasaProtocol(
        create_transport(session, found.connection, camera_wire.credentials),
        found.connection.dialect,
    )
    assert await protocol.async_call("getLensMaskConfig") == {"enabled": "on"}
    await protocol.async_close()
    # The identification and the login cost three login requests in all.
    assert len(camera_wire.logins) == 1 + LOGIN_REQUESTS[TapoKasaEncryption.PASSTHROUGH]


@pytest.mark.usefixtures("no_retry_pause")
async def test_klap_parameters_open_a_session(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, silent: DiscoveryWire
) -> None:
    """Shake hands with a KLAP device with the parameters its identification returned."""
    KlapWire(
        aioclient_mock,
        FakeDevice(TapoKasaDialect.SMART, {"get_device_info": {"model": "D100C"}}),
        ACCOUNT,
    )
    found = await async_probe(session, KLAP_HOST)
    assert await call_once(session, found.connection, ACCOUNT) == {"model": "D100C"}


@pytest.mark.parametrize(
    ("reply", "options", "expected"),
    [
        pytest.param(SMART_OFFER, {}, smart(TapoKasaEncryption.TPAP), id="offer"),
        pytest.param(
            SPAKE_PREFERRED, {}, smart(TapoKasaEncryption.TPAP), id="usual_settings"
        ),
        pytest.param(
            SMART_OFFER,
            {"port": 8081},
            smart(TapoKasaEncryption.TPAP, 8081),
            id="given_port",
        ),
        pytest.param(
            OLDER_SCHEME_KEPT,
            {},
            smart(TapoKasaEncryption.TPAP),
            id="older_scheme_announced",
        ),
        pytest.param(UNKNOWN_REQUEST, {}, None, id="unknown_request"),
    ],
)
async def test_known_smart_device_asked_for_spake(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    reply: JsonObject,
    options: dict[str, Any],
    expected: TapoKasaConnection | None,
) -> None:
    """Ask a known device of the SMART dialect for the SPAKE2+ login alone.

    Its UDP announcement, which still names the scheme it refuses, is never
    asked for: the discover request on plain HTTP is the only one sent. A
    device that grants the request without an offer, even one that tells it
    keeps an older scheme, takes the login with the usual settings, and one
    that does not know the request offers nothing.
    """
    aioclient_mock.post(DISCOVER_URL, json=reply)
    close_the_rest(aioclient_mock)
    with DiscoveryWire(HUB_KLAP) as wire:
        assert await probe.async_probe_spake(session, KLAP_LOGIN, **options) == expected
    assert not wire.probes
    assert requests(aioclient_mock) == [("http", options.get("port", 80), "/")]
    assert loads(aioclient_mock.mock_calls[0][2]) == {
        "method": "login",
        "params": {"sub_method": "discover"},
    }


async def test_known_klap_device_without_spake(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Find nothing on a KLAP device, whose root answers a short page."""
    device = KlapWire(aioclient_mock, FakeDevice(), ACCOUNT, base=f"http://{HOST}")
    assert await probe.async_probe_spake(session, KLAP_LOGIN) is None
    assert requests(aioclient_mock) == [DISCOVER]
    assert not device.names()


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        pytest.param({}, SPAKE_LOGIN, id="offered_port"),
        pytest.param({"port": 8443}, replace(SPAKE_LOGIN, port=8443), id="given_port"),
    ],
)
async def test_known_camera_asked_for_spake(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    options: dict[str, Any],
    expected: TapoKasaConnection,
) -> None:
    """Ask a known camera for the SPAKE2+ login alone, on its HTTPS port."""
    received = camera_root(
        aioclient_mock,
        login=UNKNOWN_REQUEST,
        discover={"error_code": 0, "result": {"tpap": SPAKE}},
    )
    assert await probe.async_probe_spake(session, DIGEST_LOGIN, **options) == replace(
        expected, login_version=None
    )
    assert received == [{"sub_method": "discover"}]


async def test_known_camera_without_spake(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Find nothing on a camera that grants the discover request without an offer."""
    received = camera_root(
        aioclient_mock, login=UNKNOWN_REQUEST, discover={"error_code": 0, "result": {}}
    )
    assert await probe.async_probe_spake(session, DIGEST_LOGIN) is None
    assert received == [{"sub_method": "discover"}]


@pytest.mark.parametrize("code", [-40210, -40209, -40211])
async def test_known_camera_refusing_the_discover_request(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, code: int
) -> None:
    """Take the usual settings of a camera that refuses the discover request.

    Firmware that only takes the SPAKE2+ login may refuse the request with
    an error code all the same: the login goes over HTTPS on the usual port.
    """
    camera_wire = PassthroughWire(aioclient_mock, host=HOST)
    camera_wire.fail_login((200, {"error_code": code}))
    assert await probe.async_probe_spake(session, DIGEST_LOGIN) == replace(
        SPAKE_LOGIN, login_version=None
    )
    assert [login.get("sub_method") for login in camera_wire.logins] == ["discover"]


@pytest.mark.parametrize(
    "known",
    [pytest.param(KLAP_LOGIN, id="smart"), pytest.param(DIGEST_LOGIN, id="camera")],
)
async def test_known_device_asked_for_spake_fails(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    known: TapoKasaConnection,
) -> None:
    """Report the failures of the discover request of a known device as they are.

    A host that answers nothing is unreachable, and a device whose logins
    are suspended tells for how long.
    """
    close_the_rest(aioclient_mock)
    with pytest.raises(TapoKasaConnectionError):
        await probe.async_probe_spake(session, known)

    aioclient_mock.clear_requests()
    aioclient_mock.post(
        re.compile(rf"^https?://{re.escape(HOST)}(?:[:/]|$)"),
        json={"error_code": -40404, "result": {"data": {"sec_left": 600}}},
    )
    with pytest.raises(TapoKasaLockoutError) as raised:
        await probe.async_probe_spake(session, known)
    assert raised.value.seconds == 600


async def test_known_device_offering_what_the_client_cannot_take(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Refuse an offer of a known device the client cannot take."""
    aioclient_mock.post(
        DISCOVER_URL,
        json={"error_code": 0, "result": {"tpap": PLAIN_OFFER | {"pake": [0, 2]}}},
    )
    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await probe.async_probe_spake(session, KLAP_LOGIN)
    assert raised.value.scheme == TapoKasaEncryption.TPAP
