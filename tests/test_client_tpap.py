"""Tests for the TPAP transport of the Tapo / Kasa client.

The transport runs unchanged against TpapWire, which plays the device on the
HTTP mock: the verifier of the SPAKE2+ exchange, then the other end of the
encrypted channel, in front of a FakeDevice. Complete logins and frames
computed beforehand are compared byte for byte with what the transport sends
and with what it reads.
"""

import asyncio
from base64 import b64encode
from collections.abc import Callable, Generator
from dataclasses import dataclass, replace
import hashlib
from itertools import count, repeat
from json import loads
import logging
from typing import Any, Final
from unittest.mock import patch

from aiohttp import ClientConnectionError, ClientSession
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
from custom_components.tapo_kasa.client import (
    tpap as tpap_module,
    transport as transport_module,
)
from custom_components.tapo_kasa.client.const import (
    CONNECTION_PAUSE,
    HIGHEST_PORT,
    LOCKOUT_DELAY,
    RETRY_PAUSE,
)
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaCompatibilityError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.http import TapoKasaHttpResponse, encode_json
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaPriority,
)
from custom_components.tapo_kasa.client.protocol import TapoKasaProtocol
from custom_components.tapo_kasa.client.tpap import TapoKasaTpapTransport
from custom_components.tapo_kasa.client.transport import create_transport
from hypothesis import example, given, strategies as st
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from .conftest import logged
from .fake_device import FakeDevice
from .strategies import FINITE_VALUES, JSON_OBJECTS
from .wire_tpap import (
    DISCOVER,
    FRAME,
    HOST,
    PASSWORD,
    REGISTER,
    SHARE,
    SMART_DISCOVERY,
    SMART_USERNAME,
    Scripted,
    Sealed,
    Status,
    TpapWire,
    md5_passcode,
    sha256_passcode,
)

# Logger of the client, whose records the tests inspect.
LOGGER: Final = "custom_components.tapo_kasa"

# A read of the simulated device, as a single method and as its batch.
LED_PARAMS: Final = {"led": {"name": ["config"]}}
LED_RESULT: Final = {"led": {"config": {"enabled": "on"}}}
LED_REQUEST: Final = {"method": "getLedStatus", "params": LED_PARAMS}
LED_ANSWER: Final = {
    "method": "getLedStatus",
    "result": LED_RESULT,
    "error_code": 0,
}
BATCH_REQUEST: Final = {
    "method": "multipleRequest",
    "params": {"requests": [LED_REQUEST]},
}
BATCH_ANSWER: Final = {
    "result": {"responses": [LED_ANSWER]},
    "error_code": 0,
}

# Account name as a device expects it, in its two hash forms.
USERNAME_MD5: Final = "21232f297a57a5a743894a0e4a801fc3"
USERNAME_SHA256: Final = (
    "8C6976E5B5410415BDE908BD4DEE15DFB167A9C873FC4BB8A81F6F2AB448A918"
)

# Password of the logins computed beforehand, with its upper-case SHA-256 hash.
VECTOR_PASSWORD: Final = "secret pw"
VECTOR_MEDIA_HASH: Final = (
    "7320FF2D9FBC4EDA5FF8AE496978B392AED3F0B8508D3BBD9C060EC6C98389AE"
)

# Requests of those logins that go through the encrypted channel.
INFO_REQUEST: Final = {
    "method": "getDeviceInfo",
    "params": {"device_info": {"name": ["basic_info"]}},
}
PAIR_REQUEST: Final = {
    "method": "multipleRequest",
    "params": {
        "requests": [{"method": "a", "params": {}}, {"method": "b", "params": {}}]
    },
}

# Register request of the logins whose client random number is 20..3f.
REGISTER_BODY: Final = (
    b'{"method":"login","params":{"sub_method":"pake_register","username":'
    b'"21232f297a57a5a743894a0e4a801fc3","user_random":'
    b'"ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8=","cipher_suites":[1],'
    b'"encryption":["aes_128_ccm"],"passcode_type":"userpw"}}'
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Vector:
    """One login computed beforehand, with the frames that follow it."""

    # Form of the password the device holds and shadow form it keeps.
    passcode: Callable[[str], str]
    extra_crypt: JsonObject | None = None
    # What the device draws at random, in hexadecimal.
    salt: str = "000102030405060708090a0b0c0d0e0f"
    device_random: str = (
        "404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f"
    )
    device_seed: str = (
        "808182838485868788898a8b8c8d8e8f909192939495969798999a9b9c9d9e9f"
    )
    # What the client draws at random, in hexadecimal.
    user_random: str = (
        "202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f"
    )
    seed: str = "606162636465666768696a6b6c6d6e6f707172737475767778797a7b7c7d7e7f"
    # Bodies of the two requests of the exchange and their answers.
    register_body: bytes = REGISTER_BODY
    register_answer: str
    share_body: bytes
    share_answer: str
    # Request, frame sent, frame received and answer decoded, per frame.
    frames: tuple[tuple[JsonObject, str, str, JsonObject], ...] = ()


VECTORS: Final = {
    "sha256_crypt_shadow": Vector(
        passcode=sha256_passcode,
        extra_crypt={
            "type": "password_shadow",
            "params": {
                "passwd_id": 5,
                "passwd_prefix": "$5$x1hYMevsEYq2APg+$",
                "passwd_rounds": 5000,
            },
        },
        register_answer=(
            '{"error_code":0,"result":{"dev_salt":"AAECAwQFBgcICQoLDA0ODw==",'
            '"dev_share":"BL4G3Ukv1pwSyqYlmoAHBkY1AhapdAkkCste9+XUkW+0lX4KdpL5Q5WRHA0h'
            'XRV7EYiSxdub+ltv04ZjBSLK9QY=","dev_random":'
            '"QEFCQ0RFRkdISUpLTE1OT1BRUlNUVVZXWFlaW1xdXl8=","iterations":5000,'
            '"cipher_suites":1,"encryption":"aes_128_ccm","extra_crypt":{"type":'
            '"password_shadow","params":{"passwd_id":5,"passwd_prefix":'
            '"$5$x1hYMevsEYq2APg+$","passwd_rounds":5000}}}}'
        ),
        share_body=(
            b'{"method":"login","params":{"sub_method":"pake_share","user_share":'
            b'"BPJMpUe0H7mPbKmX76RVlunM9kHingEroFu90EQShLFSkxlyfdbNMviyis04cIxcLU6dfrn'
            b'CxnFi185KVAhTxB4=","user_confirm":'
            b'"2MXbfrpb1sdu/lTvou/t+7cGlZK+mT3Jiq5gU3zZnEM="}}'
        ),
        share_answer=(
            '{"error_code":0,"result":{"dev_confirm":'
            '"Px9BtS3ujSYitFnCPVNLH+Yz3NMhhcN4rU0cKtD3rII=","stok":"fakestok",'
            '"start_seq":7,"expired":3600}}'
        ),
        frames=(
            (
                INFO_REQUEST,
                "00000007d098c22422e85b631c4e6633e96837d43539b9e02faa12fb3616a0b8fdc9"
                "76573f7712980efcab014ce580905b4c4bc4439d65679706546e6371573241e538da"
                "a710c1a7baa969eb46ea59c9bf8d7037a4a3d038d3db0ff3a3a828e277baca646dc4"
                "89a1ca147bd7904357f7822292acfdb9db7bd27538c09d66d5219052bf45209262d9"
                "5a5e7d63ff4785136a3948bd",
                "00000007d098ca3324ef46585d1b203bbe3e638d6975fec02fa812f23140b8b4a49b"
                "65402d6a0ed447e2fa5113b4ae8e0a555d9211a97a67c04302616961316d15eb3ecb"
                "aa1bd1a1fbe000a752e00890f189337fe5b5817f8ac842b5fcfe3aa37680d56368ce"
                "f4f2df507a94c7060eefb7619da8acea987f99793fdcd658f7358369ad1ad7512ee8"
                "9ff206238990942a888c367b96d64d81e5515b5cf2adf2efbcac0ed6c048d7f5b2a6"
                "431c77",
                {
                    "method": "getDeviceInfo",
                    "result": {"echo": {"device_info": {"name": ["basic_info"]}}},
                    "error_code": 0,
                },
            ),
            (
                PAIR_REQUEST,
                "0000000833102862d057cc85dd2f3daa3d6a4fdcbdc97a8abae3589ad0ee4abc7412"
                "a77a9fcfc9e1017bea8cae101acd3daff22038aa0da221f8306e1bc371ae23977cd5"
                "d5f34f8a988bf6cbe9d91402f6710ea9ca68072d13ba681bb833e188c227fe81bb66"
                "f8f828c15cb1813cbdc17455cb5b2c6f8afeb52dd07f1886",
                "0000000833102075d650d1be9c7a7ba26a3c1b85e1853daabae15893d7b852b02d40"
                "b46d8dd2d5ad4865bbdcf14134d36cb6e4766a9e12a276bd6667568b73b673932d8c"
                "9bf70cc2d99da78cb0ca065de02a57b9d2304f6012ea2056a84eaec5d623aedaf625"
                "a7ee73c703819935049a4331a65d643ee090bc8a0c9c9d4d64610f239441ee96ce83"
                "93738bcb80db1ce1548e99b55df7fb998938efa78c29654f5204c9bc158ef4b73405"
                "74facc13ac022ce93177",
                {
                    "error_code": 0,
                    "result": {
                        "responses": [
                            {"method": "a", "result": {"echo": {}}, "error_code": 0},
                            {"method": "b", "result": {"echo": {}}, "error_code": 0},
                        ]
                    },
                },
            ),
        ),
    ),
    "md5_plain": Vector(
        passcode=md5_passcode,
        salt="f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff",
        device_random="5a" * 32,
        device_seed="01" * 32,
        user_random="a5" * 32,
        seed="ff" * 32,
        register_body=(
            b'{"method":"login","params":{"sub_method":"pake_register","username":'
            b'"21232f297a57a5a743894a0e4a801fc3","user_random":'
            b'"paWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaU=","cipher_suites":[1],'
            b'"encryption":["aes_128_ccm"],"passcode_type":"userpw"}}'
        ),
        register_answer=(
            '{"error_code":0,"result":{"dev_salt":"8PHy8/T19vf4+fr7/P3+/w==",'
            '"dev_share":"BM3ph/8w972hYoMXcDK4QLEsEYmN68QsVJ+IdIngIko9fXvhrbeMdVXYFP9E'
            'pw3VBA0RneztY+qudGWm0JKS9tY=","dev_random":'
            '"WlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlo=","iterations":5000,'
            '"cipher_suites":1,"encryption":"aes_128_ccm"}}'
        ),
        share_body=(
            b'{"method":"login","params":{"sub_method":"pake_share","user_share":'
            b'"BHSmO6fRM3svwxBIU4t8rpDm9ItsRHvrNXMfBDrFaLZUnJ0EmFEt2zYBqLTIHkGZkJhL/Ow'
            b'5ggkUg5bo8eJLm0U=","user_confirm":'
            b'"rhGyNs3AUrhux8Vov7HRQ8GxsZ7YHuwEOG9xtuA45io="}}'
        ),
        share_answer=(
            '{"error_code":0,"result":{"dev_confirm":'
            '"+7E2Lb9KaftHu2qh2WkMpzyMUF35MPdKCzrQDEP+z3o=","stok":"fakestok",'
            '"start_seq":7,"expired":3600}}'
        ),
        frames=(
            (
                INFO_REQUEST,
                "000000072ba645574faeec6f1e195a522a7c04d2a7c44b31a951ff91cbac6745ce6d"
                "da6878e9c7e0a999eea42f1e252cdaebe5be7a049c284e0e8966fcfc310a3b057e07"
                "6ad8dc882b2ab6bc739b8ecc4f7585c2441ef2f712760761bbccea76f7a2b6353209"
                "b589aa392ac708375b4b0fac20f6e98625c137217fecb3bc7f1101951a173ef42003"
                "85fbfb65683a23168a99726e",
                "000000072ba64d4049a9f1545f4c1c5a7d2a508bfb880c11a953ff98ccfa7f49973f"
                "c97f6af4dbace087bff4704f0b328bf2f3e828308328194bdf69f6ec57556f0b7816"
                "67d3cc8e6a63dff06791df950171c68a0508a3b04b654a27e49af837f698a9323703"
                "c8dabf7d2b845f7202533aef2ff2b8d566c57c2d78f0f8825d0512ae084874d36bb4"
                "1a1afc437b85b89cc70c18551c4d3509488782c44b7c71027c993b77154ab7905eb1"
                "528942",
                {
                    "method": "getDeviceInfo",
                    "result": {"echo": {"device_info": {"name": ["basic_info"]}}},
                    "error_code": 0,
                },
            ),
        ),
    ),
    "sha1_shadow": Vector(
        passcode=sha256_passcode,
        extra_crypt={"type": "password_shadow", "params": {"passwd_id": 2}},
        register_answer=(
            '{"error_code":0,"result":{"dev_salt":"AAECAwQFBgcICQoLDA0ODw==",'
            '"dev_share":"BH/8PD0cVzAr9EYCcYEVrkEMLZa0iIBTUoIzfmWFR43dj3xSMKuc1XHZT9ZM'
            'okFGYAEVOG4Jo/2/rFhYYdofxK4=","dev_random":'
            '"QEFCQ0RFRkdISUpLTE1OT1BRUlNUVVZXWFlaW1xdXl8=","iterations":5000,'
            '"cipher_suites":1,"encryption":"aes_128_ccm","extra_crypt":{"type":'
            '"password_shadow","params":{"passwd_id":2}}}}'
        ),
        share_body=(
            b'{"method":"login","params":{"sub_method":"pake_share","user_share":'
            b'"BDO1/wjlSGcOZjFTx7n2fOOrSNGNuVtBRWLHgrBzwXOJ+JnwGBpt70Yn2OSb46rr6tJR0I4'
            b'9qUCZ0aCQgdPaaIk=","user_confirm":'
            b'"Kn+VksF6YvKoHgnEbKTKxFj5QpgYhe6IgboE5lqzrp8="}}'
        ),
        share_answer=(
            '{"error_code":0,"result":{"dev_confirm":'
            '"qkMbfxfjd7EtdyDEMhrfBCU9ye+U4PSYVTHCKzOjzYw=","stok":"fakestok",'
            '"start_seq":7,"expired":3600}}'
        ),
    ),
}

# Frame of an empty batch under a key and a nonce made of zeros, with the
# sequence number 1.
ZERO_PAYLOAD: Final = b'{"method":"multipleRequest","params":{"requests":[]}}'
ZERO_FRAME: Final = (
    "00000001095d9dd9b3d2ce62864ca5033b29ec888ca837c0fb21abea557e402d013fc0b32ccb"
    "a5f8313e77f2a96a759bb08da50e664759faccb7ce7392ebd839f03e029ae6fedb748d"
)

# Answers that are neither a refusal in clear text nor a frame that verifies:
# a text that only starts like JSON, a body too short for a tag, and a frame
# of the right shape filled with zeros. The last two carry the number of the
# second request of a session, which they answer.
BAD_ANSWERS: Final = {
    "broken_json": bytes.fromhex("7b6e6f74206a736f6e"),
    "too_short": bytes.fromhex("0000000873686f7274"),
    "forged_frame": bytes.fromhex("00000008" + "00" * 40),
}


class Clock:
    """Monotonic clock the tests set by hand."""

    def __init__(self) -> None:
        """Start at an arbitrary time."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Return the time set."""
        return self.now


@pytest.fixture
def device() -> FakeDevice:
    """Return the device behind the channel."""
    return FakeDevice(
        TapoKasaDialect.CAMERA, {"getLedStatus": LED_RESULT, "setLedStatus": 0}
    )


@pytest.fixture
def wire(aioclient_mock: AiohttpClientMocker, device: FakeDevice) -> TpapWire:
    """Return the device side of the transport, holding the SHA-256 passcode."""
    return TpapWire(aioclient_mock, device)


@pytest.fixture
def transport(session: ClientSession, wire: TpapWire) -> TapoKasaTpapTransport:
    """Return the transport under test, not logged in yet."""
    return TapoKasaTpapTransport(session, wire.connection, wire.credentials)


@pytest.fixture
def clock() -> Generator[Clock]:
    """Replace the clock of the transport by one the test sets.

    The session lifetime is read in the module of the transport and the
    lockout in the module of its base class.
    """
    with (
        patch.object(tpap_module, "monotonic", fake := Clock()),
        patch.object(transport_module, "monotonic", fake),
    ):
        yield fake


@pytest.fixture
def pauses() -> Generator[list[float]]:
    """Record the pauses of the transport instead of waiting for them."""
    delays: list[float] = []

    async def pause(delay: float) -> None:
        """Record one pause."""
        delays.append(delay)

    with patch.object(tpap_module.asyncio, "sleep", pause):
        yield delays


def _addresses(wire: TpapWire) -> list[tuple[str, str | None, int | None, str]]:
    """Return the scheme, host, port as written and path of the requests received."""
    return [(url.scheme, url.host, url.explicit_port, url.path) for url in wire.urls]


def _sequence_numbers(wire: TpapWire) -> list[int]:
    """Return the sequence numbers of the frames a device received."""
    return [int.from_bytes(frame[:4]) for frame in wire.frames]


async def test_transport_is_registered(session: ClientSession, wire: TpapWire) -> None:
    """Test that the scheme of the connection selects the transport."""
    assert wire.connection.encryption is TapoKasaEncryption.TPAP
    assert isinstance(
        create_transport(session, wire.connection, wire.credentials, timeout=3.0),
        TapoKasaTpapTransport,
    )


async def test_login_is_lazy(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test that nothing is sent before the first request, then a full login."""
    assert aioclient_mock.call_count == 0
    assert transport.media_hash is None

    assert await transport.async_send(LED_REQUEST) == LED_ANSWER

    # The MD5 passcode comes first and is refused by this device.
    assert [exchange.step for exchange in wire.exchanges] == [
        DISCOVER,
        REGISTER,
        SHARE,
        REGISTER,
        SHARE,
    ]
    assert wire.proofs == [False, True]
    assert _sequence_numbers(wire) == [7]
    assert wire.device.wire == [BATCH_REQUEST]

    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert len(wire.exchanges) == 5
    assert _sequence_numbers(wire) == [7, 8]


async def test_requests_as_the_device_expects_them(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test the addresses and the headers of the login requests and of a frame."""
    await transport.async_send(LED_REQUEST)

    assert _addresses(wire) == [
        *[("https", HOST, 443, "/")] * 5,
        ("https", HOST, 443, "/stok=stok0001/ds"),
    ]
    assert wire.token == "stok0001"
    for _, _, _, headers in aioclient_mock.mock_calls:
        assert headers["requestByApp"] == "true"
        assert headers["Referer"] == f"https://{HOST}:443"
        assert headers["User-Agent"] == "Tapo CameraClient Android"
    assert {
        (headers["Content-Type"], headers["Accept"])
        for _, _, _, headers in aioclient_mock.mock_calls[:5]
    } == {("application/json", "application/json")}
    assert (
        aioclient_mock.mock_calls[5][3]["Content-Type"]
        == aioclient_mock.mock_calls[5][3]["Accept"]
        == "application/octet-stream"
    )
    assert wire.steps(REGISTER)[0].params == {
        "sub_method": "pake_register",
        "username": USERNAME_MD5,
        "user_random": wire.steps(REGISTER)[0].params["user_random"],
        "cipher_suites": [1],
        "encryption": ["aes_128_ccm"],
        "passcode_type": "userpw",
    }
    # Each exchange draws its own random number.
    assert (
        wire.steps(REGISTER)[0].params["user_random"]
        != wire.steps(REGISTER)[1].params["user_random"]
    )
    assert (
        wire.steps(SHARE)[0].params["user_share"]
        != wire.steps(SHARE)[1].params["user_share"]
    )


async def test_camera_requests_on_connections_of_their_own(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test that every request to a camera asks it to close its connection.

    Camera hubs close theirs after each answer whatever they announce, so
    the login steps and the frames alike go on connections of their own.
    """
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER

    assert [
        headers.getall("Connection", []) for *_, headers in aioclient_mock.mock_calls
    ] == [["close"]] * (len(wire.exchanges) + len(wire.frames))


async def test_smart_requests_keep_their_connection(
    smart_transport: TapoKasaTpapTransport,
    smart_wire: TpapWire,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test that the requests to a SMART device leave its connection open."""
    assert await smart_transport.async_send(INFO) == INFO_ANSWER
    assert await smart_transport.async_send(INFO) == INFO_ANSWER

    assert len(aioclient_mock.mock_calls) == len(smart_wire.exchanges) + 2
    assert not any(
        headers.getall("Connection", []) for *_, headers in aioclient_mock.mock_calls
    )


async def test_plain_http_connection(
    session: ClientSession, wire: TpapWire, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a connection without TLS uses the other scheme throughout."""
    transport = TapoKasaTpapTransport(
        session, replace(wire.connection, https=False, port=8080), wire.credentials
    )

    assert await transport.async_send(LED_REQUEST) == LED_ANSWER

    assert _addresses(wire) == [
        *[("http", HOST, 8080, "/")] * 5,
        ("http", HOST, 8080, "/stok=stok0001/ds"),
    ]
    assert aioclient_mock.mock_calls[-1][3]["Referer"] == f"http://{HOST}:8080"


@pytest.mark.parametrize("vector", VECTORS.values(), ids=VECTORS)
async def test_login_and_frames_computed_beforehand(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    vector: Vector,
) -> None:
    """Test a whole session byte for byte, on both sides of the wire.

    The random numbers of the client and of the device are the ones the
    session was computed with. The answers of the device to the frames are
    the computed ones as well, so the transport reads frames it took no part
    in producing.
    """
    wire = TpapWire(
        aioclient_mock,
        device,
        password=VECTOR_PASSWORD,
        passcode=vector.passcode,
        extra_crypt=vector.extra_crypt,
    )
    wire.salt = bytes.fromhex(vector.salt)
    wire.device_random = bytes.fromhex(vector.device_random)
    wire.seed = bytes.fromhex(vector.device_seed)
    wire.tokens = repeat("fakestok")
    wire.script(FRAME, *(bytes.fromhex(frame[2]) for frame in vector.frames))
    transport = TapoKasaTpapTransport(session, wire.connection, wire.credentials)

    # The scalar is reduced from eight bytes more than the computed sessions
    # drew, which leading zeros make up for.
    with patch.object(
        tpap_module,
        "token_bytes",
        side_effect=[
            bytes.fromhex(vector.user_random),
            bytes(8) + bytes.fromhex(vector.seed),
        ]
        * 2,
    ) as token_bytes:
        answers = [
            await transport.async_send(request)
            for request in (*(frame[0] for frame in vector.frames), LED_REQUEST)[
                : max(len(vector.frames), 1)
            ]
        ]

    assert [call.args for call in token_bytes.call_args_list] == [(32,), (40,)] * len(
        wire.proofs
    )
    assert wire.proofs[-1] is True
    assert wire.bodies[-2:] == [vector.register_body, vector.share_body]
    assert [exchange.answer for exchange in wire.exchanges[-2:]] == [
        loads(vector.register_answer),
        loads(vector.share_answer),
    ]
    assert [frame.hex() for frame in wire.frames][: len(vector.frames)] == [
        frame[1] for frame in vector.frames
    ]
    assert answers[: len(vector.frames)] == [frame[3] for frame in vector.frames]
    assert _addresses(wire)[-1] == ("https", HOST, 443, "/stok=fakestok/ds")
    assert transport.media_hash == VECTOR_MEDIA_HASH


def test_frame_under_a_null_key() -> None:
    """Test the frame of a request under a key and a nonce computed beforehand."""
    channel = tpap_module._Channel(
        url=f"https://{HOST}:443/stok=x/ds",
        cipher=AESCCM(bytes(16), tag_length=16),
        nonce_prefix=bytes(8),
        sequence=count(1),
        deadline=0.0,
    )

    assert channel.seal(ZERO_PAYLOAD).hex() == ZERO_FRAME
    assert channel.seal(ZERO_PAYLOAD)[:4] == b"\x00\x00\x00\x02"


@pytest.mark.parametrize(
    ("discovery", "username"),
    [
        ({"error_code": 0, "result": {"tpap": {"pake": [2]}}}, USERNAME_MD5),
        (
            {"error_code": 0, "result": {"tpap": {"pake": [2], "user_hash_type": 0}}},
            USERNAME_MD5,
        ),
        (
            {"error_code": 0, "result": {"tpap": {"pake": [2], "user_hash_type": 1}}},
            USERNAME_SHA256,
        ),
        (
            {"error_code": 0, "result": {"tpap": {"pake": [2], "user_hash_type": 2}}},
            USERNAME_MD5,
        ),
        ({"error_code": 0, "result": {"tpap": [1]}}, USERNAME_MD5),
        ({"error_code": 0, "result": []}, USERNAME_MD5),
        # Firmware that refuses the discovery although it offers this login.
        ({"error_code": -40209}, USERNAME_MD5),
        ({}, USERNAME_MD5),
    ],
)
async def test_account_name_follows_the_discovery(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    discovery: JsonObject,
    username: str,
) -> None:
    """Test the hash form of the account name, asked for once per transport."""
    wire.discovery = discovery

    await transport.async_send(LED_REQUEST)
    transport.reset()
    await transport.async_send(LED_REQUEST)

    assert len(wire.steps(DISCOVER)) == 1
    assert {exchange.params["username"] for exchange in wire.steps(REGISTER)} == {
        username
    }


@pytest.mark.parametrize(
    ("passcode", "proofs"),
    [(md5_passcode, [True]), (sha256_passcode, [False, True])],
    ids=["md5", "sha256"],
)
async def test_passcode_forms_in_order(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    passcode: Callable[[str], str],
    proofs: list[bool],
) -> None:
    """Test that the forms are tried in order and the accepted one is kept."""
    wire = TpapWire(aioclient_mock, device, passcode=passcode)
    transport = TapoKasaTpapTransport(session, wire.connection, wire.credentials)

    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.proofs == proofs

    # A new login only presents the form the device accepted.
    for logins in (2, 3):
        transport.reset()
        assert await transport.async_send(LED_REQUEST) == LED_ANSWER
        assert wire.logins == logins
    assert wire.proofs == [*proofs, True, True]
    assert transport.media_hash == sha256_passcode(PASSWORD)


@pytest.mark.parametrize(
    "extra_crypt",
    [
        {"type": "password_shadow", "params": {"passwd_id": 2}},
        {
            "type": "password_shadow",
            "params": {"passwd_id": 5, "passwd_prefix": "$5$AbCdEfGh$"},
        },
        {
            "type": "password_shadow",
            "params": {"passwd_id": 5, "passwd_prefix": "$5$rounds=1500$AbCdEfGh$"},
        },
    ],
    ids=["sha1", "sha256_crypt", "sha256_crypt_rounds"],
)
@pytest.mark.parametrize("passcode", [md5_passcode, sha256_passcode])
async def test_shadow_forms(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    passcode: Callable[[str], str],
    extra_crypt: JsonObject,
) -> None:
    """Test a login with every shadow form of every passcode form."""
    wire = TpapWire(aioclient_mock, device, passcode=passcode, extra_crypt=extra_crypt)
    transport = TapoKasaTpapTransport(session, wire.connection, wire.credentials)

    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.proofs[-1] is True


async def test_compressed_share(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test a login with a device that sends its share in compressed form."""
    wire.compressed = True

    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert len(wire.steps(REGISTER)[0].answer["result"]["dev_share"]) == 44


@pytest.mark.parametrize("refusal_code", [-40401, -40418])
async def test_wrong_password(
    session: ClientSession, wire: TpapWire, refusal_code: int
) -> None:
    """Test that both forms are presented once, then the credentials refused.

    No other proof follows on the transport: every later attempt fails at
    once with the same refusal. A camera whose third-party compatibility
    setting is off answers the same way, and is reported the same way.
    """
    wire.refusal_code = refusal_code
    transport = TapoKasaTpapTransport(
        session, wire.connection, replace(wire.credentials, password="wrong")
    )

    for _ in range(3):
        with pytest.raises(TapoKasaAuthError) as raised:
            await transport.async_send(LED_REQUEST)

        assert type(raised.value) is TapoKasaAuthError
        assert (raised.value.code, raised.value.method) == (refusal_code, "login")
        assert str(raised.value) == f"login failed with code {refusal_code}"
        assert wire.proofs == [False] * 2
    assert not wire.frames
    assert transport.media_hash is None


async def test_empty_password_never_reaches_the_device(
    session: ClientSession, wire: TpapWire, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that an empty password is refused without spending an attempt."""
    transport = TapoKasaTpapTransport(
        session, wire.connection, replace(wire.credentials, password="")
    )

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(LED_REQUEST)

    assert type(raised.value) is TapoKasaAuthError
    assert (raised.value.code, raised.value.method) == (0, "login")
    assert aioclient_mock.call_count == 0


async def test_new_login_retries_the_known_form_once(
    transport: TapoKasaTpapTransport, wire: TpapWire, pauses: list[float]
) -> None:
    """Test that a refused proof of the known form is presented again after a pause."""
    await transport.async_send(LED_REQUEST)
    transport.reset()
    wire.refuse = 1

    assert await transport.async_send(LED_REQUEST) == LED_ANSWER

    assert pauses == [2.0]
    assert wire.proofs == [False, True, True, True]
    assert wire.logins == 2


async def test_new_login_never_falls_back_to_the_other_form(
    transport: TapoKasaTpapTransport, wire: TpapWire, pauses: list[float]
) -> None:
    """Test that two refusals of the known form end the login as refused."""
    await transport.async_send(LED_REQUEST)
    transport.reset()
    wire.refuse = 2

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(LED_REQUEST)

    assert type(raised.value) is TapoKasaAuthError
    assert raised.value.code == -40401
    assert pauses == [2.0]
    # Both proofs were right: only the known form was presented.
    assert wire.proofs == [False, True, True, True]
    assert wire.logins == 1
    assert transport.media_hash == sha256_passcode(PASSWORD)


@pytest.mark.parametrize("step", [REGISTER, SHARE])
@pytest.mark.parametrize(
    ("answer", "seconds"),
    [
        ({"error_code": -40404, "data": {"code": -40404, "sec_left": 1799}}, 1799),
        ({"error_code": -40404, "result": {"sec_left": 166}}, 166),
        ({"error_code": -40401, "data": {"code": -40404, "sec_left": 1685}}, 1685),
        (
            {
                "error_code": -40401,
                "result": {
                    "data": {"code": -40401, "time": 0, "max_time": 10, "sec_left": 90}
                },
            },
            90,
        ),
        ({"error_code": -40404, "error_info": {"sec_left": 30}}, 30),
        ({"error_code": -1, "result": {"sec_left": 12}}, 12),
        ({"error_code": -40404, "data": {"sec_left": 10**400}}, 86400),
    ],
    ids=[
        "root_data",
        "result",
        "root_data_under_refusal",
        "result_data_under_refusal",
        "error_info",
        "seconds_alone",
        "absurd_seconds",
    ],
)
async def test_lockout_is_reported_and_respected(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    clock: Clock,
    step: str,
    answer: JsonObject,
    seconds: int,
) -> None:
    """Test a lockout at either step, then the silence kept while it lasts."""
    wire.script(step, answer)

    with pytest.raises(TapoKasaLockoutError) as raised:
        await transport.async_send(LED_REQUEST)

    assert (raised.value.seconds, raised.value.code, raised.value.method) == (
        seconds,
        -40404,
        "login",
    )
    assert str(raised.value) == "login failed with code -40404"
    requests = len(wire.exchanges)
    assert requests == (2 if step == REGISTER else 3)

    # Nothing is sent as long as the device said it stays locked.
    clock.now += seconds - 0.5
    with pytest.raises(TapoKasaLockoutError) as raised:
        await transport.async_send(LED_REQUEST)
    assert (raised.value.seconds, raised.value.code) == (1, -40404)
    assert len(wire.exchanges) == requests

    clock.now += 0.5
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER


@pytest.mark.parametrize(
    "answer",
    [
        {"error_code": -40404},
        {"error_code": -40404, "data": {"code": -40404, "sec_left": 0}},
        {"error_code": -40401, "result": {"data": {"code": -40404}}},
        {"error_code": -40404, "data": {"sec_left": -5}},
        {"error_code": -40404, "data": {"sec_left": "1799"}},
    ],
)
async def test_lockout_of_unknown_length(
    transport: TapoKasaTpapTransport, wire: TpapWire, clock: Clock, answer: JsonObject
) -> None:
    """Test a lockout without a usable duration, raised with the delay assumed."""
    wire.script(SHARE, answer)

    with pytest.raises(TapoKasaLockoutError) as raised:
        await transport.async_send(LED_REQUEST)

    assert (raised.value.seconds, raised.value.code) == (LOCKOUT_DELAY, -40404)
    # The lockout was not taken for a refused proof: no other form was tried.
    assert len(wire.steps(SHARE)) == 1
    requests = len(wire.exchanges)

    clock.now += LOCKOUT_DELAY - 0.5
    with pytest.raises(TapoKasaLockoutError) as raised:
        await transport.async_send(LED_REQUEST)
    assert (raised.value.seconds, raised.value.code) == (1, -40404)
    assert len(wire.exchanges) == requests

    clock.now += 0.5
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER


@pytest.mark.parametrize(
    ("step", "answer", "error", "code"),
    [
        # Refusals that put the credentials in question.
        (REGISTER, {"error_code": -40401}, TapoKasaAuthError, -40401),
        (REGISTER, {"error_code": -40418}, TapoKasaAuthError, -40418),
        (
            REGISTER,
            {"error_code": -40401, "result": {"data": {"code": -60502}}},
            TapoKasaAuthError,
            -60502,
        ),
        (
            SHARE,
            {"error_code": -40401, "result": {"data": {"code": -40411}}},
            TapoKasaAuthError,
            -40411,
        ),
        (SHARE, {"error_code": -40412}, TapoKasaAuthError, -40412),
        (SHARE, {"error_code": -1501, "result": {}}, TapoKasaAuthError, -1501),
        # Refusals that say nothing about the credentials.
        (REGISTER, {"error_code": -40210}, TapoKasaDeviceError, -40210),
        (SHARE, {"error_code": -40209}, TapoKasaDeviceError, -40209),
        (SHARE, {"error_code": -40209, "result": {}}, TapoKasaDeviceError, -40209),
        (SHARE, {"error_code": -40211}, TapoKasaDeviceError, -40211),
        (SHARE, {"error_code": -40210}, TapoKasaDeviceError, -40210),
        (SHARE, {"error_code": -1, "data": {"code": [5]}}, TapoKasaDeviceError, -1),
    ],
)
async def test_login_refusals(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    step: str,
    answer: JsonObject,
    error: type[TapoKasaDeviceError],
    code: int,
) -> None:
    """Test the errors of a refused step, after which no other form is tried.

    Refused credentials stop the logins of the transport for good; another
    refusal leaves the next attempt free to log in.
    """
    wire.script(step, answer)

    with pytest.raises(TapoKasaDeviceError) as raised:
        await transport.async_send(LED_REQUEST)

    assert type(raised.value) is error
    assert (raised.value.code, raised.value.method) == (code, "login")
    assert len(wire.steps(REGISTER)) == 1
    assert len(wire.steps(SHARE)) == (step == SHARE)
    assert not wire.frames
    assert transport.media_hash is None

    if error is TapoKasaAuthError:
        with pytest.raises(TapoKasaAuthError) as raised:
            await transport.async_send(LED_REQUEST)
        assert (raised.value.code, raised.value.method) == (code, "login")
        assert len(wire.steps(REGISTER)) == 1
    else:
        assert await transport.async_send(LED_REQUEST) == LED_ANSWER


@pytest.mark.parametrize("step", [DISCOVER, REGISTER, SHARE])
@pytest.mark.parametrize(
    "answer",
    [b"", b"not json", b"[]", b'"text"', Status(500, b"<html></html>")],
    ids=["empty", "text", "array", "string", "http_500"],
)
async def test_login_answer_that_is_not_an_object(
    transport: TapoKasaTpapTransport, wire: TpapWire, step: str, answer: Scripted
) -> None:
    """Test that a login answer which is not a JSON object is reported as such."""
    wire.script(step, answer)

    with pytest.raises(TapoKasaResponseError):
        await transport.async_send(LED_REQUEST)

    assert not wire.frames


@pytest.mark.parametrize("step", [REGISTER, SHARE])
@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"error_code": 0},
        {"error_code": None},
        {"error_code": "-40401"},
        {"error_code": 0, "result": [1]},
        {"result": "ok"},
        {"error_code": [], "result": {}},
    ],
)
async def test_login_answer_without_result_or_code(
    transport: TapoKasaTpapTransport, wire: TpapWire, step: str, answer: JsonObject
) -> None:
    """Test that an answer which neither succeeds nor names a code is refused."""
    wire.script(step, answer)

    with pytest.raises(TapoKasaResponseError):
        await transport.async_send(LED_REQUEST)

    assert len(wire.steps(step)) == 1


async def test_http_status_of_a_login_answer_is_ignored(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test that a refusal is read from the body whatever the HTTP status."""
    wire.script(SHARE, Status(401, b'{"error_code":-40209}'))

    with pytest.raises(TapoKasaDeviceError) as raised:
        await transport.async_send(LED_REQUEST)

    assert type(raised.value) is TapoKasaDeviceError
    assert raised.value.code == -40209


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ({"error_code": -40211}, -40211),
        ({"error_code": -40209}, -40209),
        ({"error_code": -40209, "result": {}}, -40209),
        (Status(401, b'{"error_code":-40211}'), -40211),
    ],
    ids=["missing_params", "invalid_arguments", "with_result", "unauthorized"],
)
async def test_camera_register_refused_for_third_party_compatibility(
    transport: TapoKasaTpapTransport, wire: TpapWire, answer: Scripted, code: int
) -> None:
    """Test a camera that refuses the registration before any proof.

    The refusal, as missing parameters or invalid arguments, says nothing
    about the password: it is reported as the third-party compatibility
    setting of the camera, with the refusal as its cause, and the next
    attempt logs in once the camera lets the client in.
    """
    wire.script(REGISTER, answer)

    with pytest.raises(TapoKasaCompatibilityError) as raised:
        await transport.async_send(LED_REQUEST)

    assert isinstance(cause := raised.value.__cause__, TapoKasaDeviceError)
    assert (cause.code, cause.method) == (code, "login")
    assert len(wire.steps(REGISTER)) == 1
    assert not wire.steps(SHARE)
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER


@pytest.mark.parametrize("code", [-40211, -40209])
async def test_smart_register_refused_as_a_request_it_cannot_use(
    smart_transport: TapoKasaTpapTransport, smart_wire: TpapWire, code: int
) -> None:
    """Test that a SMART device refusing the registration that way gives its code.

    Only the refusal of a camera is reported as its third-party
    compatibility setting.
    """
    smart_wire.script(REGISTER, {"error_code": code})

    with pytest.raises(TapoKasaDeviceError) as raised:
        await smart_transport.async_send(INFO)

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (code, "login")
    assert not smart_wire.steps(SHARE)


@pytest.mark.parametrize(
    "extra",
    [
        {"dev_salt": None},
        {"dev_salt": 5},
        {"dev_salt": "a"},
        {"dev_salt": "\ud800"},
        {"dev_share": None},
        {"dev_share": ""},
        {"dev_share": ["BA=="]},
        {"dev_share": b64encode(b"\x04" + bytes(64)).decode()},
        {"dev_share": b64encode(b"\x05" + bytes(64)).decode()},
        {"dev_share": b64encode(b"\x02" + (1).to_bytes(32)).decode()},
        {"dev_random": None},
        {"dev_random": 7},
        {"iterations": None},
        {"iterations": 0},
        {"iterations": -5000},
        {"iterations": "5000"},
        {"iterations": 5000.0},
        {"iterations": True},
        {"iterations": 1_000_001},
        {
            "extra_crypt": {
                "type": "password_shadow",
                "params": {"passwd_id": 5, "passwd_prefix": "$5$rounds=999999999$x$"},
            }
        },
    ],
)
async def test_unusable_register_answer(
    transport: TapoKasaTpapTransport, wire: TpapWire, extra: JsonObject
) -> None:
    """Test that an exchange the device describes wrongly is given up at once."""
    wire.register_extra = extra

    with pytest.raises(TapoKasaResponseError):
        await transport.async_send(LED_REQUEST)

    assert len(wire.steps(REGISTER)) == 1
    assert not wire.steps(SHARE)


@pytest.mark.parametrize(
    "extra_crypt",
    [
        {"type": "password_shadow", "params": {"passwd_id": 9}},
        {"type": "password_shadow", "params": {"passwd_id": 1}},
        {"type": "password_authkey", "params": {}},
        "password_shadow",
    ],
)
async def test_unknown_credential_derivation(
    transport: TapoKasaTpapTransport, wire: TpapWire, extra_crypt: object
) -> None:
    """Test that a form of the password the client does not know is unsupported."""
    wire.register_extra = {"extra_crypt": extra_crypt}

    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await transport.async_send(LED_REQUEST)

    assert raised.value.scheme == "tpap"
    assert str(raised.value) == "Device not supported"
    assert len(wire.steps(REGISTER)) == 1
    assert not wire.steps(SHARE)


@pytest.mark.parametrize(
    "extra",
    [
        {"dev_confirm": None},
        {"dev_confirm": 5},
        {"dev_confirm": "a"},
        {"stok": None},
        {"stok": ""},
        {"stok": 5},
        {"start_seq": None},
        {"start_seq": "7"},
        {"start_seq": 7.0},
        {"start_seq": True},
    ],
)
async def test_unusable_share_answer(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    extra: JsonObject,
) -> None:
    """Test that a session the device describes wrongly is not used."""
    wire = TpapWire(aioclient_mock, device, passcode=md5_passcode)
    wire.share_extra = extra
    transport = TapoKasaTpapTransport(session, wire.connection, wire.credentials)

    with pytest.raises(TapoKasaResponseError):
        await transport.async_send(LED_REQUEST)

    assert wire.proofs == [True]
    assert not wire.frames
    assert transport.media_hash is None


async def test_device_that_fails_its_own_confirmation(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, device: FakeDevice
) -> None:
    """Test that a device which cannot prove it knows the password is not trusted."""
    wire = TpapWire(aioclient_mock, device, passcode=md5_passcode)
    wire.forge_confirmation = True
    transport = TapoKasaTpapTransport(session, wire.connection, wire.credentials)

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(LED_REQUEST)

    assert type(raised.value) is TapoKasaAuthError
    assert (raised.value.code, raised.value.method) == (0, "login")
    assert str(raised.value) == "Credentials refused by the device"
    # The failure is not a refused proof: the other form is not presented.
    assert wire.proofs == [True]
    assert not wire.frames
    assert transport.media_hash is None


@pytest.mark.parametrize(
    ("expired", "lifetime"),
    [
        (None, 3600),
        (0, 3600),
        (-5, 3600),
        ("600", 3600),
        (600.0, 3600),
        (True, 3600),
        (86401, 3600),
        (10**400, 3600),
        (1, 1),
        (600, 600),
        (86400, 86400),
    ],
)
async def test_session_lifetime(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    clock: Clock,
    expired: object,
    lifetime: int,
) -> None:
    """Test that a session is used for the time the device grants, not longer."""
    wire.lifetime = None
    wire.share_extra = {"expired": expired}

    await transport.async_send(LED_REQUEST)
    clock.now += lifetime - 0.5
    await transport.async_send(LED_REQUEST)
    assert wire.logins == 1

    clock.now += 0.5
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.logins == 2
    # The new login asks for nothing it already knows.
    assert len(wire.steps(DISCOVER)) == 1
    assert wire.proofs == [False, True, True]
    assert _sequence_numbers(wire) == [7, 8, 7]
    assert str(wire.urls[-1]).endswith("/stok=stok0002/ds")


@pytest.mark.parametrize("start_seq", [0, 0x7B000000, 0xFFFFFFFF, -3, 2**32 + 5])
async def test_sequence_numbers(
    transport: TapoKasaTpapTransport, wire: TpapWire, start_seq: int
) -> None:
    """Test the numbering of the frames from any start, around the wrap as well.

    A frame that starts with the byte of an opening brace is still a frame.
    """
    wire.start_seq = start_seq % 2**32
    wire.share_extra = {"start_seq": start_seq}

    for _ in range(4):
        assert await transport.async_send(LED_REQUEST) == LED_ANSWER

    assert _sequence_numbers(wire) == [
        (start_seq + offset) % 2**32 for offset in range(4)
    ]
    assert wire.logins == 1


async def test_single_method_travels_as_a_batch(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test that the channel only carries batches, whatever the request."""
    native = {"method": "do", "motor": {"move": {"x_coord": "10", "y_coord": "0"}}}

    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert await transport.async_send(BATCH_REQUEST) == BATCH_ANSWER
    assert await transport.async_send({"method": "setLedStatus"}) == {
        "method": "setLedStatus",
        "error_code": 0,
    }
    assert await transport.async_send({"method": "getUnknown"}) == {
        "method": "getUnknown",
        "error_code": -40106,
    }
    await transport.async_send(native)

    assert wire.device.wire == [
        BATCH_REQUEST,
        BATCH_REQUEST,
        {
            "method": "multipleRequest",
            "params": {"requests": [{"method": "setLedStatus"}]},
        },
        {
            "method": "multipleRequest",
            "params": {"requests": [{"method": "getUnknown"}]},
        },
        {"method": "multipleRequest", "params": {"requests": [native]}},
    ]
    # The request of the caller is sent as given and left untouched.
    assert LED_REQUEST == {"method": "getLedStatus", "params": LED_PARAMS}


@pytest.mark.parametrize("refusal", [-40401, -40210])
async def test_refused_batch_is_returned_whole(
    transport: TapoKasaTpapTransport, wire: TpapWire, refusal: int
) -> None:
    """Test that the error of the batch reaches the caller of a single method."""
    wire.device.set("multipleRequest", refusal)

    assert await transport.async_send(LED_REQUEST) == {"error_code": refusal}
    assert await transport.async_send(BATCH_REQUEST) == {"error_code": refusal}
    # The code is the business of the caller: the session is kept.
    assert wire.logins == 1
    assert _sequence_numbers(wire) == [7, 8]


@pytest.mark.parametrize(
    "plaintext",
    [
        b'{"result":{"responses":[]},"error_code":0}',
        b'{"result":{"responses":[5]},"error_code":0}',
        b'{"result":{"responses":{"method":"getLedStatus"}},"error_code":0}',
        b'{"result":{"responses":7},"error_code":0}',
        b'{"result":[],"error_code":0}',
        b'{"result":{"responses":[]}}',
        b'{"error_code":0}',
        b'{"error_code":null}',
        b"{}",
    ],
)
async def test_batch_that_succeeds_without_the_single_answer(
    transport: TapoKasaTpapTransport, wire: TpapWire, plaintext: bytes
) -> None:
    """Test that the success of an empty batch is not the one of the method."""
    wire.script(FRAME, Sealed(plaintext), Sealed(plaintext))

    assert await transport.async_send(LED_REQUEST) == {"error_code": -100001}
    # A batch of the caller is its own business and comes back as it is.
    assert await transport.async_send(BATCH_REQUEST) == loads(plaintext)
    assert wire.logins == 1


@pytest.mark.parametrize(
    "plaintext",
    [
        b'{"result":{"responses":[]},"error_code":-40210}',
        b'{"result":{"responses":[5]},"error_code":-1}',
        b'{"error_code":"refused"}',
    ],
)
async def test_failed_batch_without_the_single_answer_is_returned_whole(
    transport: TapoKasaTpapTransport, wire: TpapWire, plaintext: bytes
) -> None:
    """Test that a batch which tells its own failure is handed over as it is."""
    wire.script(FRAME, Sealed(plaintext))

    assert await transport.async_send(LED_REQUEST) == loads(plaintext)


async def test_first_answer_of_the_batch_is_the_single_answer(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test that the single answer is the first one, even left unnamed."""
    wire.device.unnamed.add("getLedStatus")

    assert await transport.async_send(LED_REQUEST) == {
        "result": LED_RESULT,
        "error_code": 0,
    }

    wire.script(
        FRAME,
        Sealed(b'{"result":{"responses":[{"error_code":-1},{"error_code":0}]}}'),
    )
    assert await transport.async_send(LED_REQUEST) == {"error_code": -1}


async def test_requests_are_sent_one_at_a_time(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test that concurrent requests share one login and keep their order."""
    answers = await asyncio.gather(
        *(
            transport.async_send({"method": "getLedStatus", "params": {"n": number}})
            for number in range(5)
        )
    )

    assert answers == [LED_ANSWER] * 5
    assert wire.logins == 1
    assert _sequence_numbers(wire) == [7, 8, 9, 10, 11]
    assert [call.params for call in wire.device.calls] == [
        {"n": number} for number in range(5)
    ]


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ({"error_code": -40401}, -40401),
        ({"error_code": -40421}, -40421),
        ({"error_code": -40420}, -40420),
        ({"error_code": -40418}, -40418),
        ({"error_code": -1}, -1),
        ({"error_code": 9999}, 9999),
        ({"error_code": -2101}, -2101),
        (
            {
                "error_code": -2101,
                "error_info": {"lockedMinute": 0, "remainAttempts": 4},
            },
            -2101,
        ),
        ({"error_code": -2101, "error_info": {"lockedMinute": "3"}}, -2101),
        (Status(401), 0),
        (Status(401, b"Unauthorized"), 0),
        (Status(401, b'{"error_code":-40209}'), -40209),
        (Status(401, b'{"error_code":-40401}'), -40401),
        (Status(500, b'{"error_code":-40401}'), -40401),
    ],
)
async def test_lost_session_is_dropped_and_reported(
    transport: TapoKasaTpapTransport, wire: TpapWire, answer: Scripted, code: int
) -> None:
    """Test that a frame refused for its session ends the session as lost.

    The device turned the frame down before opening it, which the error
    tells. The code of too many attempts is one of those refusals unless it
    tells minutes or no attempt left.
    """
    await transport.async_send(LED_REQUEST)
    wire.script(FRAME, answer)

    with pytest.raises(TapoKasaSessionLostError) as raised:
        await transport.async_send(LED_REQUEST)

    assert (raised.value.code, raised.value.method) == (code, None)
    assert transport._channel is None

    # Nothing is repeated by the transport itself: the next request logs in.
    assert len(wire.frames) == 2
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.logins == 2
    assert wire.proofs == [False, True, True]


async def test_session_ended_by_the_device(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test the refusal of a device that no longer knows the session."""
    await transport.async_send(LED_REQUEST)
    wire.expire()

    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport.async_send(LED_REQUEST)

    assert raised.value.code == -40401
    assert str(raised.value) == "Request failed with code -40401"
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert _sequence_numbers(wire) == [7, 8, 7]


async def test_frame_the_device_cannot_verify(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test the refusal of a frame sealed under another key than the session's."""
    await transport.async_send(LED_REQUEST)
    assert transport._channel is not None
    transport._channel = replace(
        transport._channel, cipher=AESCCM(bytes(16), tag_length=16)
    )

    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport.async_send(LED_REQUEST)

    assert raised.value.code == -40420
    assert wire.token is None
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER


@pytest.mark.parametrize(
    ("answer", "seconds", "code"),
    [
        ({"error_code": -40404, "data": {"sec_left": 120}}, 120, -40404),
        ({"error_code": -40404}, 0, -40404),
        ({"error_code": -2101, "error_info": {"lockedMinute": 3}}, 180, -2101),
        ({"error_code": -2101, "error_info": {"remainAttempts": 0}}, 0, -2101),
        (
            {
                "error_code": -2101,
                "error_info": {"lockedMinute": 0, "remainAttempts": 0},
            },
            0,
            -2101,
        ),
        (Status(401, b'{"error_code":-40404}'), 0, -40404),
    ],
    ids=[
        "seconds",
        "blocked_untold",
        "minutes",
        "no_attempt_left",
        "no_minute_nor_attempt_left",
        "unauthorized",
    ],
)
async def test_lockout_answered_to_a_frame(
    session: ClientSession,
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    clock: Clock,
    answer: Scripted,
    seconds: int,
    code: int,
) -> None:
    """Test a frame refused because the device suspended its logins.

    The request layer hands the lockout to the transport, after which no
    login reaches the device while it lasts, from this transport or another.
    One of unknown length is raised with the delay the client assumes.
    """
    protocol = TapoKasaProtocol(transport, TapoKasaDialect.CAMERA)
    await transport.async_send(LED_REQUEST)
    wire.script(FRAME, answer)

    with pytest.raises(TapoKasaLockoutError) as raised:
        await protocol.async_call("getLedStatus", LED_PARAMS)

    assert (raised.value.seconds, raised.value.code, raised.value.method) == (
        seconds or LOCKOUT_DELAY,
        code,
        None,
    )
    assert transport._channel is None
    requests = len(wire.exchanges)

    clock.now += (seconds or LOCKOUT_DELAY) - 1
    for attempt in (
        transport,
        TapoKasaTpapTransport(session, wire.connection, wire.credentials),
    ):
        with pytest.raises(TapoKasaLockoutError) as raised:
            await attempt.async_send(LED_REQUEST)
        assert (raised.value.seconds, raised.value.code) == (1, code)
    assert len(wire.exchanges) == requests

    clock.now += 1
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER


@pytest.mark.parametrize(
    "answer",
    [
        {"error_code": -2101},
        {"error_code": -2101, "error_info": {"lockedMinute": 0, "remainAttempts": 4}},
        {"error_code": -40418},
    ],
    ids=["attempts_untold", "attempts_left", "unknown_session"],
)
async def test_frame_refused_for_its_session_read_again(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    caplog: pytest.LogCaptureFixture,
    answer: Scripted,
) -> None:
    """Test that a read whose frame the device refused for its session goes again.

    The read is sent again on a new login after the pause of a lost session,
    and succeeds: nothing suspends the logins, and nothing is logged as a
    warning.
    """
    pauses: list[float] = []

    async def pause(delay: float) -> None:
        """Record one pause of the request layer."""
        pauses.append(delay)

    protocol = TapoKasaProtocol(transport, TapoKasaDialect.CAMERA, pause=pause)
    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    wire.script(FRAME, answer)

    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT

    assert (wire.logins, pauses) == (2, [RETRY_PAUSE])
    assert not [record for record in logged(caplog) if record.levelno > logging.INFO]
    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    assert wire.logins == 2


@pytest.mark.parametrize("code", [-40209, -40106, 40108, -71103])
async def test_refusal_a_new_session_cannot_clear(
    transport: TapoKasaTpapTransport, wire: TpapWire, code: int
) -> None:
    """Test that any other refusal in clear text is a plain device error."""
    await transport.async_send(LED_REQUEST)
    wire.script(FRAME, {"error_code": code})

    with pytest.raises(TapoKasaDeviceError) as raised:
        await transport.async_send(LED_REQUEST)

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (code, None)
    # A refused frame ends the session on the device, so it is dropped here.
    assert transport._channel is None


@pytest.mark.parametrize(
    "answer",
    [Status(500), Status(502, b"<html></html>"), Status(503, b"\x00\x00\x00\x07")],
    ids=["http_500", "http_502", "http_503"],
)
async def test_server_error_keeps_the_session(
    transport: TapoKasaTpapTransport, wire: TpapWire, answer: Scripted
) -> None:
    """Test that a server error without a code is a failure of the connection.

    A device too busy to answer has not lost the session: the next frame
    goes under it, with the next sequence number.
    """
    await transport.async_send(LED_REQUEST)
    wire.script(FRAME, answer)

    with pytest.raises(TapoKasaConnectionError) as raised:
        await transport.async_send(LED_REQUEST)

    assert type(raised.value) is TapoKasaConnectionError
    assert transport._channel is not None
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.logins == 1
    assert _sequence_numbers(wire) == [7, 8, 9]


@pytest.mark.parametrize(
    "answer",
    [
        *BAD_ANSWERS.values(),
        b"",
        b"\x00",
        b"{}",
        b'{"error_code":0}',
        b'{"error_code":"-40401"}',
        b'{"error_code":null}',
        b'{"error_code":-40401',
        Status(404, b"<html></html>"),
        Sealed(b""),
        Sealed(b"not json"),
        Sealed(b"[1]"),
        Sealed(b'"text"'),
        Sealed(b"\xff\xfe"),
    ],
    ids=[
        *BAD_ANSWERS,
        "empty",
        "one_byte",
        "empty_object",
        "zero_code",
        "text_code",
        "null_code",
        "cut_object",
        "http_404",
        "sealed_empty",
        "sealed_text",
        "sealed_array",
        "sealed_string",
        "sealed_bytes",
    ],
)
async def test_answer_that_cannot_be_used(
    transport: TapoKasaTpapTransport, wire: TpapWire, answer: Scripted
) -> None:
    """Test that an answer which is neither a refusal nor a valid frame is refused."""
    await transport.async_send(LED_REQUEST)
    wire.script(FRAME, answer)

    with pytest.raises(TapoKasaResponseError) as raised:
        await transport.async_send(LED_REQUEST)

    assert str(raised.value) == "Unexpected answer from the device"
    assert transport._channel is None
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.logins == 2


async def test_earlier_answer_played_back_is_refused(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test that an authentic answer of the session to an earlier request is refused.

    The answer passes the authentication of the channel, since the session
    sealed it, but it carries the number of the request it answered.
    """
    await transport.async_send(LED_REQUEST)
    wire.script(FRAME, wire.replies[0])

    with pytest.raises(TapoKasaResponseError):
        await transport.async_send(LED_REQUEST)

    assert _sequence_numbers(wire) == [7, 8]
    assert transport._channel is None
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.logins == 2


@pytest.mark.parametrize("sent", [LED_REQUEST, BATCH_REQUEST])
async def test_sentsent_back_is_refused(
    transport: TapoKasaTpapTransport, wire: TpapWire, sent: JsonObject
) -> None:
    """Test that the frame of a request sent back as its answer is refused.

    Such a frame carries the right number and passes the authentication of
    the channel, since both directions share the key of the session.
    """
    await transport.async_send(LED_REQUEST)
    wire.script(FRAME, lambda: wire.frames[-1])

    with pytest.raises(TapoKasaResponseError):
        await transport.async_send(sent)

    assert wire.replies[-1] == wire.frames[-1]
    assert transport._channel is None
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.logins == 2


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (ClientConnectionError("synthetic"), TapoKasaConnectionError),
        (TimeoutError(), TapoKasaTimeoutError),
    ],
)
@pytest.mark.parametrize("step", [DISCOVER, REGISTER, SHARE, FRAME])
async def test_broken_exchange(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    step: str,
    failure: Exception,
    error: type[TapoKasaError],
) -> None:
    """Test that a failure of the exchange is raised once, at any step.

    A login that fails opens no session, and a frame that fails keeps the
    session the login opened.
    """
    wire.script(step, failure)

    with pytest.raises(error):
        await transport.async_send(LED_REQUEST)

    assert (transport._channel is None) is (step != FRAME)
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.logins == 1
    # A discovery that failed is asked again, a successful one never.
    assert len(wire.steps(DISCOVER)) == 1 + (step == DISCOVER)


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (ClientConnectionError("synthetic"), TapoKasaConnectionError),
        (TimeoutError(), TapoKasaTimeoutError),
        (asyncio.CancelledError(), asyncio.CancelledError),
    ],
)
async def test_broken_exchange_keeps_the_session(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    failure: BaseException,
    error: type[BaseException],
) -> None:
    """Test that a frame that fails or is cancelled on its way keeps the session.

    The device binds the session to its token, not to the connection: the
    next frame takes the next number, without a new login.
    """
    await transport.async_send(LED_REQUEST)
    wire.script(FRAME, failure)

    with pytest.raises(error):
        await transport.async_send(LED_REQUEST)

    assert transport._channel is not None
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.logins == 1
    assert _sequence_numbers(wire) == [7, 8, 9]


async def test_frame_lost_before_the_device(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test a frame that never reached the device, whose number it still expects.

    The read is tried again on the same session after a short pause, and the
    device refuses the next number as a session it no longer knows. The read,
    which has no attempt left, fails and forgets the session, and the next
    read opens a new one at once.
    """
    pauses: list[float] = []

    async def pause(delay: float) -> None:
        """Record one pause of the request layer."""
        pauses.append(delay)

    async def post(*args: Any, **kwargs: Any) -> TapoKasaHttpResponse:
        """Lose the first frame on its way, and post the others."""
        if not lost:
            lost.append(kwargs["data"])
            raise TapoKasaConnectionError
        return await real_post(*args, **kwargs)

    protocol = TapoKasaProtocol(transport, TapoKasaDialect.CAMERA, pause=pause)
    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    lost: list[bytes] = []
    real_post = tpap_module.async_post

    with (
        patch.object(tpap_module, "async_post", post),
        pytest.raises(TapoKasaRetryableError) as raised,
    ):
        await protocol.async_call("getLedStatus", LED_PARAMS)
    assert raised.value.code == -40401
    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT

    assert int.from_bytes(lost[0][:4]) == 8
    assert _sequence_numbers(wire) == [7, 9, 7]
    assert wire.replies[1] == b'{"error_code":-40401}'
    assert (wire.logins, pauses) == (2, [CONNECTION_PAUSE])


async def test_reset_and_close(
    transport: TapoKasaTpapTransport, wire: TpapWire, session: ClientSession
) -> None:
    """Test that reset and close forget the session and nothing else."""
    transport.reset()
    await transport.async_close()
    assert not wire.urls

    await transport.async_send(LED_REQUEST)
    transport.reset()
    transport.reset()
    assert transport._channel is None
    assert transport.media_hash == sha256_passcode(PASSWORD)
    assert len(wire.urls) == 6

    await transport.async_send(LED_REQUEST)
    await transport.async_close()
    assert transport._channel is None
    assert not session.closed
    assert await transport.async_send(LED_REQUEST) == LED_ANSWER
    assert wire.logins == 3
    assert len(wire.steps(DISCOVER)) == 1


async def test_time_limit_is_handed_to_every_exchange(
    session: ClientSession, wire: TpapWire
) -> None:
    """Test that the time limit of the transport applies to login and frames."""
    transport = TapoKasaTpapTransport(
        session, wire.connection, wire.credentials, timeout=3.5
    )

    with (
        patch.object(
            transport_module, "async_post", side_effect=transport_module.async_post
        ) as login_post,
        patch.object(
            tpap_module, "async_post", side_effect=tpap_module.async_post
        ) as frame_post,
    ):
        await transport.async_send(LED_REQUEST)

    assert [call.kwargs["timeout"] for call in login_post.call_args_list] == [3.5] * 5
    assert [call.kwargs["timeout"] for call in frame_post.call_args_list] == [3.5]


async def test_sentlayer_over_the_transport(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test the request layer on the transport, through a lost session."""
    pauses: list[float] = []

    async def pause(delay: float) -> None:
        """Record one pause of the request layer."""
        pauses.append(delay)

    protocol = TapoKasaProtocol(transport, TapoKasaDialect.CAMERA, pause=pause)

    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT

    # Session ended by the device, told in clear text.
    wire.expire()
    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    assert (wire.logins, len(pauses)) == (2, 1)

    # Session refused inside the channel, told by the code of the batch.
    wire.device.set("multipleRequest", [-40401, 0])
    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    assert (wire.logins, len(pauses)) == (3, 2)
    assert wire.proofs == [False, True, True, True]

    await protocol.async_close()
    assert transport._channel is None


async def test_nothing_secret_is_logged(
    transport: TapoKasaTpapTransport,
    wire: TpapWire,
    caplog: pytest.LogCaptureFixture,
    pauses: list[float],
) -> None:
    """Test the records of a session, which name no secret of either side."""
    with caplog.at_level(logging.DEBUG, LOGGER):
        await transport.async_send(LED_REQUEST)
        wire.expire()
        with pytest.raises(TapoKasaRetryableError):
            await transport.async_send(LED_REQUEST)
        wire.refuse = 2
        with pytest.raises(TapoKasaAuthError):
            await transport.async_send(LED_REQUEST)

    assert [
        record.getMessage()
        for record in caplog.records
        if record.name == tpap_module.__name__
    ] == [
        "Proof of passcode form 0 refused by the device",
        "Login accepted by the device, session valid for 3600 s",
        "Proof of passcode form 1 refused by the device",
        "Proof of passcode form 1 refused by the device",
    ]
    secrets: list[Any] = [
        PASSWORD,
        md5_passcode(PASSWORD),
        sha256_passcode(PASSWORD),
        sha256_passcode(PASSWORD).lower(),
        "stok0001",
        USERNAME_MD5,
        *(
            value
            for exchange in wire.exchanges
            for holder in (exchange.params, exchange.answer.get("result", {}))
            for value in holder.values()
            if isinstance(value, str) and len(value) > 20
        ),
    ]
    assert len(secrets) > 20
    assert not [secret for secret in secrets if secret in caplog.text]


async def test_channel_is_represented_without_its_secrets(
    transport: TapoKasaTpapTransport, wire: TpapWire
) -> None:
    """Test that the token and the keys of a channel stay out of its repr."""
    await transport.async_send(LED_REQUEST)

    assert (channel := transport._channel) is not None
    assert repr(channel) == f"_Channel(deadline={channel.deadline!r})"


# Connection to a hub that logs in with SPAKE2+ on plain HTTP.
SMART_CONNECTION: Final = TapoKasaConnection(
    host=HOST,
    port=80,
    encryption=TapoKasaEncryption.TPAP,
    dialect=TapoKasaDialect.SMART,
    https=False,
    login_version=2,
)

# A read of a device of the SMART dialect and its answer.
INFO: Final = {"method": "get_device_info"}
INFO_ANSWER: Final = {"error_code": 0, "result": {"model": "H100"}}

# Credential of a SMART device that names no shadow form, and the SHA-1 form
# of the password, computed apart from both sides.
SMART_JOINED: Final = "user@example.com/synthetic-password"
SMART_SHA1: Final = "df77a6b3e1381f280f62cc2eceea74ec575efde6"


@pytest.fixture
def smart_device() -> FakeDevice:
    """Return a hub of the SMART dialect that knows a few methods."""
    return FakeDevice(
        TapoKasaDialect.SMART,
        {"get_device_info": {"model": "H100"}, "set_device_info": 0},
    )


@pytest.fixture
def smart_wire(
    aioclient_mock: AiohttpClientMocker, smart_device: FakeDevice
) -> TpapWire:
    """Return the device side of a hub that logs in with SPAKE2+ on plain HTTP."""
    return TpapWire(aioclient_mock, smart_device, dialect=TapoKasaDialect.SMART)


@pytest.fixture
def smart_transport(
    session: ClientSession, smart_wire: TpapWire
) -> TapoKasaTpapTransport:
    """Return the transport of the hub, not logged in yet."""
    return TapoKasaTpapTransport(session, smart_wire.connection, smart_wire.credentials)


def test_smart_known_answers() -> None:
    """Test the SHA-1 form of the password against a digest computed apart."""
    assert hashlib.sha1(b"synthetic-password", usedforsecurity=False).hexdigest() == (
        SMART_SHA1
    )


async def test_smart_login_on_plain_http(
    smart_transport: TapoKasaTpapTransport,
    smart_wire: TpapWire,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test a hub reached on port 80 without TLS, its requests sent as they are."""
    assert await smart_transport.async_send(INFO) == INFO_ANSWER
    assert await smart_transport.async_send(INFO) == INFO_ANSWER

    assert [exchange.step for exchange in smart_wire.exchanges] == [
        DISCOVER,
        REGISTER,
        SHARE,
    ]
    assert smart_wire.proofs == [True]
    assert [(url.scheme, url.host, url.port, url.path) for url in smart_wire.urls] == [
        *[("http", HOST, 80, "/")] * 3,
        *[("http", HOST, 80, "/stok=stok0001/ds")] * 2,
    ]
    assert smart_wire.device.wire == [INFO, INFO]
    assert smart_wire.steps(REGISTER)[0].params["username"] == USERNAME_MD5
    assert aioclient_mock.mock_calls[-1][3]["Referer"] == f"http://{HOST}:80"
    assert smart_transport.media_hash is None


async def test_smart_requests_are_never_wrapped(
    smart_transport: TapoKasaTpapTransport, smart_wire: TpapWire
) -> None:
    """Test that a batch and a refused method come back exactly as answered."""
    batch = {
        "method": "multipleRequest",
        "params": {"requests": [INFO, {"method": "set_device_info", "params": {}}]},
    }

    answer = await smart_transport.async_send(batch)
    refusal = await smart_transport.async_send({"method": "get_unknown"})

    assert [response["method"] for response in answer["result"]["responses"]] == [
        "get_device_info",
        "set_device_info",
    ]
    assert refusal == {"error_code": -1002}
    assert smart_wire.device.wire == [batch, {"method": "get_unknown"}]


@pytest.mark.parametrize(
    "extra_crypt",
    [
        None,
        {},
        {"type": "password_shadow", "params": {"passwd_id": 4}},
        {"type": "password_shadow", "params": {"passwd_id": "4"}},
        {"type": "Password_Shadow", "params": {"passwd_id": 4}},
        {"type": "password_shadow", "params": {"passwd_id": 2}},
        {
            "type": "password_shadow",
            "params": {"passwd_id": 5, "passwd_prefix": "$5$rounds=1000$saltsalt$"},
        },
    ],
    ids=[
        "none",
        "empty",
        "unchanged",
        "unchanged_text",
        "unchanged_case",
        "sha1",
        "crypt",
    ],
)
async def test_smart_credential_forms(
    aioclient_mock: AiohttpClientMocker,
    session: ClientSession,
    smart_device: FakeDevice,
    extra_crypt: JsonObject | None,
) -> None:
    """Test every form of the password a hub may keep, each with a single proof."""
    wire = TpapWire(
        aioclient_mock,
        smart_device,
        dialect=TapoKasaDialect.SMART,
        extra_crypt=extra_crypt or None,
    )
    transport = TapoKasaTpapTransport(session, wire.connection, wire.credentials)

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.proofs == [True]


@pytest.mark.parametrize(
    ("extra_crypt", "credential"),
    [
        (None, SMART_JOINED),
        ({}, SMART_JOINED),
        ({"type": "password_shadow", "params": {"passwd_id": 4}}, PASSWORD),
        ({"type": "password_shadow", "params": {"passwd_id": "4"}}, PASSWORD),
        ({"type": "PASSWORD_SHADOW", "params": {"passwd_id": 4}}, PASSWORD),
        ({"type": "password_shadow", "params": {"passwd_id": " 4"}}, None),
        ({"type": "password_shadow", "params": {"passwd_id": True}}, None),
        ({"type": "password_shadow", "params": {"passwd_id": [4]}}, None),
        ({"type": "password_shadow", "params": {"passwd_id": 2}}, SMART_SHA1),
        ({"type": "password_shadow", "params": {"passwd_id": 1}}, None),
        ({"type": "password_shadow", "params": {"passwd_id": 3}}, None),
        ({"type": "password_authkey", "params": {"passwd_id": 4}}, None),
        ({"type": 4, "params": {"passwd_id": 4}}, None),
        ({"type": "password_sha_with_salt", "params": {}}, None),
    ],
)
def test_smart_credential_table(
    extra_crypt: JsonObject | None, credential: str | None
) -> None:
    """Test the credential of a SMART device for each form it may name."""
    assert (
        tpap_module._smart_credential(
            TapoKasaCredentials(username=SMART_USERNAME, password=PASSWORD),
            extra_crypt,
        )
        == credential
    )


def test_smart_credential_plain_form_is_the_named_one() -> None:
    """Test that the shadow form taken as the password is the one the module names."""
    credentials = TapoKasaCredentials(username=SMART_USERNAME, password=PASSWORD)

    with patch.object(tpap_module, "_PLAIN_SHADOW", 7):
        assert [
            tpap_module._smart_credential(
                credentials, {"type": "password_shadow", "params": {"passwd_id": form}}
            )
            for form in (7, "7", 4, "4")
        ] == [PASSWORD, PASSWORD, None, None]


@pytest.mark.parametrize(
    "extra_crypt",
    [
        {"type": "password_shadow", "params": {"passwd_id": 1}},
        {"type": "password_shadow", "params": {"passwd_id": 3}},
        {"type": "password_authkey", "params": {"authkey_tmpkey": "x"}},
        {"type": "password_sha_with_salt", "params": {"sha_name": 0}},
    ],
)
async def test_smart_unknown_credential_forms(
    smart_transport: TapoKasaTpapTransport,
    smart_wire: TpapWire,
    extra_crypt: JsonObject,
) -> None:
    """Test that a form the client does not know ends the login before any proof."""
    smart_wire.register_extra = {"extra_crypt": extra_crypt}

    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await smart_transport.async_send(INFO)

    assert raised.value.scheme is TapoKasaEncryption.TPAP
    assert len(smart_wire.steps(REGISTER)) == 1
    assert not smart_wire.steps(SHARE)


@pytest.mark.parametrize(
    "discovery",
    [
        SMART_DISCOVERY,
        {
            "error_code": 0,
            "result": {"sub_method": "discover", "tpap_preferred": False},
        },
        {"result": {"tpap": {"pake": [2, 5]}}},
        {"error_code": 0, "result": {"tpap": "unexpected"}},
        {"error_code": 0, "result": {"tpap": {"pake": [2], "tls": 0, "dac": 0}}},
        {"error_code": 0, "result": {"tpap": {"pake": [2], "dac": 1}}},
        {
            "error_code": 0,
            "result": {"tpap": {"dac": 0, "noc": 0, "pake": [2], "port": 80}},
        },
    ],
    ids=[
        "offered",
        "compatibility_on",
        "defaults",
        "not_an_object",
        "no_port",
        "attestation_certificate",
        "no_certificate",
    ],
)
async def test_smart_discover_offers_the_login(
    smart_transport: TapoKasaTpapTransport, smart_wire: TpapWire, discovery: JsonObject
) -> None:
    """Test the discover answers under which a hub is logged in, once.

    The certificates a hub announces take no part: the client asks for
    none, so the share carries no nonce of a certificate check.
    """
    smart_wire.discovery = discovery

    assert await smart_transport.async_send(INFO) == INFO_ANSWER
    smart_transport.reset()
    assert await smart_transport.async_send(INFO) == INFO_ANSWER

    assert len(smart_wire.steps(DISCOVER)) == 1
    assert smart_wire.logins == 2
    assert all(
        set(exchange.params) == {"sub_method", "user_share", "user_confirm"}
        for exchange in smart_wire.steps(SHARE)
    )


@pytest.mark.parametrize(
    "discovery",
    [
        {"error_code": 1003},
        {"error_code": -40211},
        {"error_code": 0, "result": []},
        {},
        {"result": {"tpap": {"pake": [0]}}},
        {"result": {"tpap": {"pake": [0, 2]}}},
        {"result": {"tpap": {"pake": [1]}}},
        {"result": {"tpap": {"pake": [3, 5]}}},
        {"result": {"tpap": {"pake": "2"}}},
        {"result": {"tpap": {"pake": None}}},
        {"result": {"tpap": {"pake": [2], "tls": 2, "port": 4433}}},
        {"result": {"tpap": {"pake": [2], "tls": 2}}},
        {"result": {"tpap": {"pake": [2], "tls": 1}}},
        {"result": {"tpap": {"pake": [2], "tls": "0"}}},
        {"result": {"tpap": {"pake": [2], "tls": False}}},
        {"result": {"tpap": {"pake": [2], "tls": None}}},
        {"result": {"tpap": {"pake": [2], "tls": 2, "dac": 1, "noc": 1}}},
        {"result": {"tpap": {"pake": [0, 2], "dac": 1, "noc": 1}}},
        {"result": {"tpap": {"pake": [1], "dac": 1}}},
        {"result": {"tpap": {"pake": [2], "port": 443}}},
        {"result": {"tpap": {"pake": [2], "port": "80"}}},
    ],
)
async def test_smart_discover_refuses_the_login(
    smart_transport: TapoKasaTpapTransport, smart_wire: TpapWire, discovery: JsonObject
) -> None:
    """Test the discover answers under which nothing is proved to a hub."""
    smart_wire.discovery = discovery

    for attempt in range(1, 3):
        with pytest.raises(TapoKasaUnsupportedError) as raised:
            await smart_transport.async_send(INFO)
        assert raised.value.scheme is TapoKasaEncryption.TPAP
        assert [exchange.step for exchange in smart_wire.exchanges] == (
            [DISCOVER] * attempt
        )


# Port the user chose to reach a hub, such as one a router forwards to it,
# which is none of the usual ports of the control channels.
FORWARDED_PORT: Final = 8080


@pytest.mark.parametrize(
    "discovery",
    [
        SMART_DISCOVERY,
        {"error_code": 0, "result": {"tpap": {"pake": [2]}}},
        {"error_code": 0, "result": {"tpap": {"pake": [2], "tls": 0, "port": 443}}},
        {
            "error_code": 0,
            "result": {"tpap": {"pake": [2], "tls": 0, "port": FORWARDED_PORT}},
        },
        {"error_code": 0, "result": {"tpap": {"pake": [2], "dac": 1, "noc": 1}}},
    ],
    ids=["usual_port", "defaults", "other_usual_port", "same_port", "certificate"],
)
async def test_smart_login_through_a_port_of_the_user(
    session: ClientSession, smart_wire: TpapWire, discovery: JsonObject
) -> None:
    """Test that a hub reached through a port the user chose is logged in there.

    The hub offers its own port, which the connection does not use, so only
    the transport security of its offer is checked.
    """
    smart_wire.discovery = discovery
    transport = TapoKasaTpapTransport(
        session,
        replace(smart_wire.connection, port=FORWARDED_PORT),
        smart_wire.credentials,
    )

    assert await transport.async_send(INFO) == INFO_ANSWER

    assert [exchange.step for exchange in smart_wire.exchanges] == [
        DISCOVER,
        REGISTER,
        SHARE,
    ]
    assert {(url.scheme, url.port) for url in smart_wire.urls} == {
        ("http", FORWARDED_PORT)
    }


@pytest.mark.parametrize(
    "discovery",
    [
        {"error_code": 0, "result": {"tpap": {"pake": [2], "tls": 1}}},
        {
            "error_code": 0,
            "result": {"tpap": {"pake": [2], "tls": 1, "port": FORWARDED_PORT}},
        },
        {"error_code": 0, "result": {"tpap": {"pake": [0, 2]}}},
        {"error_code": 0, "result": {"tpap": {"pake": [2], "port": 0}}},
        {"error_code": 0, "result": {"tpap": {"pake": [2], "port": HIGHEST_PORT + 1}}},
        {"error_code": -40211},
    ],
    ids=[
        "tls",
        "tls_same_port",
        "setup_mode",
        "no_port",
        "port_out_of_range",
        "refused",
    ],
)
async def test_smart_port_of_the_user_keeps_the_other_checks(
    session: ClientSession, smart_wire: TpapWire, discovery: JsonObject
) -> None:
    """Test that a port the user chose only exempts the port from the checks."""
    smart_wire.discovery = discovery
    transport = TapoKasaTpapTransport(
        session,
        replace(smart_wire.connection, port=FORWARDED_PORT),
        smart_wire.credentials,
    )

    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await transport.async_send(INFO)

    assert raised.value.scheme is TapoKasaEncryption.TPAP
    assert [exchange.step for exchange in smart_wire.exchanges] == [DISCOVER]


@pytest.mark.parametrize(
    ("port", "channel"),
    [
        (1, (False, 1)),
        (HIGHEST_PORT, (False, HIGHEST_PORT)),
        (0, None),
        (-80, None),
        (HIGHEST_PORT + 1, None),
    ],
)
def test_offered_port_is_a_tcp_port(
    port: int, channel: tuple[bool, int] | None
) -> None:
    """Test that an offered port only counts when it is a TCP port number."""
    assert tpap_module.offered_channel({"pake": [2], "port": port}) == channel


@pytest.mark.parametrize(
    ("https", "port", "offer"),
    [
        (False, 80, {"pake": [2], "tls": 0, "port": 4433}),
        (False, 80, {"pake": [2], "tls": 0, "port": FORWARDED_PORT}),
        (True, 4433, {"pake": [2], "tls": 1, "port": 443}),
        (True, 443, {"pake": [2], "tls": 1, "port": 4433}),
    ],
)
def test_discover_check_compares_a_usual_port(
    https: bool, port: int, offer: JsonObject
) -> None:
    """Test that a hub moving its login off a usual port is identified again."""
    connection = replace(SMART_CONNECTION, https=https, port=port)

    with pytest.raises(TapoKasaUnsupportedError):
        tpap_module._check_offer(
            {"error_code": 0, "result": {"tpap": offer}}, connection
        )

    tpap_module._check_offer(
        {"error_code": 0, "result": {"tpap": offer | {"port": port}}}, connection
    )


@pytest.mark.parametrize("step", [DISCOVER, REGISTER, SHARE])
@pytest.mark.parametrize(
    ("answer", "seconds"),
    [
        (
            {
                "error_code": -2101,
                "error_info": {"lockedMinute": 30, "remainAttempts": 0},
            },
            1800,
        ),
        ({"error_code": -2101}, 0),
        ({"error_code": -2101, "error_info": {"lockedMinute": "30"}}, 0),
    ],
    ids=["told", "untold", "unusable"],
)
async def test_smart_lockout(
    smart_transport: TapoKasaTpapTransport,
    smart_wire: TpapWire,
    clock: Clock,
    step: str,
    answer: JsonObject,
    seconds: int,
) -> None:
    """Test a hub that suspends its logins, at any step, and the silence kept.

    A hub that does not tell for how long is left alone for the delay the
    client assumes, which the lockout raised tells.
    """
    smart_wire.script(step, answer)

    with pytest.raises(TapoKasaLockoutError) as raised:
        await smart_transport.async_send(INFO)

    assert (raised.value.seconds, raised.value.code) == (
        seconds or LOCKOUT_DELAY,
        -2101,
    )
    assert len(smart_wire.steps(SHARE)) == (step == SHARE)
    requests = len(smart_wire.exchanges)

    clock.now += (seconds or LOCKOUT_DELAY) - 0.5
    with pytest.raises(TapoKasaLockoutError) as raised:
        await smart_transport.async_send(INFO)
    assert (raised.value.seconds, raised.value.code) == (1, -2101)
    assert len(smart_wire.exchanges) == requests

    clock.now += 0.5
    assert await smart_transport.async_send(INFO) == INFO_ANSWER


async def test_smart_wrong_password(
    session: ClientSession, smart_wire: TpapWire, pauses: list[float]
) -> None:
    """Test that a refused proof costs one attempt, never repeated, before and after.

    The transport sends no other proof afterwards, even once the device
    would accept it.
    """
    credentials = replace(smart_wire.credentials, password="wrong")
    transport = TapoKasaTpapTransport(session, smart_wire.connection, credentials)

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(INFO)
    assert (raised.value.code, raised.value.method) == (-2203, "login")
    smart_wire.password = "wrong"
    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(INFO)
    assert (raised.value.code, raised.value.method) == (-2203, "login")
    assert smart_wire.proofs == [False]

    transport = TapoKasaTpapTransport(session, smart_wire.connection, credentials)
    assert await transport.async_send(INFO) == INFO_ANSWER
    transport.reset()
    smart_wire.password = PASSWORD
    for _ in range(2):
        with pytest.raises(TapoKasaAuthError):
            await transport.async_send(INFO)

    assert smart_wire.proofs == [False, True, False]
    assert pauses == []


@pytest.mark.parametrize("code", [-2201, -2202])
async def test_smart_register_turned_down(
    smart_transport: TapoKasaTpapTransport, smart_wire: TpapWire, code: int
) -> None:
    """Test that a hub taking none of the settings offered is unsupported."""
    smart_wire.script(REGISTER, {"error_code": code})

    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await smart_transport.async_send(INFO)

    assert raised.value.scheme is TapoKasaEncryption.TPAP
    assert not smart_wire.steps(SHARE)


@pytest.mark.parametrize(
    "answer", [{"error_code": -2402}, {"error_code": -40421}, {"error_code": -40401}]
)
async def test_smart_session_lost(
    smart_transport: TapoKasaTpapTransport, smart_wire: TpapWire, answer: JsonObject
) -> None:
    """Test that a hub that no longer knows the session gets a new login next time."""
    await smart_transport.async_send(INFO)
    smart_wire.script(FRAME, answer)

    with pytest.raises(TapoKasaRetryableError) as raised:
        await smart_transport.async_send(INFO)

    assert raised.value.code == answer["error_code"]
    assert smart_transport._channel is None
    assert await smart_transport.async_send(INFO) == INFO_ANSWER
    assert [exchange.step for exchange in smart_wire.exchanges] == [
        DISCOVER,
        REGISTER,
        SHARE,
        REGISTER,
        SHARE,
    ]


async def test_smart_session_ended_by_the_hub(
    smart_transport: TapoKasaTpapTransport, smart_wire: TpapWire
) -> None:
    """Test the code a hub answers to a frame of a session it ended."""
    await smart_transport.async_send(INFO)
    smart_wire.expire()

    with pytest.raises(TapoKasaRetryableError) as raised:
        await smart_transport.async_send(INFO)

    assert raised.value.code == -2402
    assert smart_wire.replies[-1] == b'{"error_code":-2402}'


async def test_smart_child_out_of_reach_times_out(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a hub that never answers a relayed write times the request out.

    The hub keeps its session, as it was waiting for its paired device.
    """
    hub = FakeDevice.load("hub_h100_tpap")
    wire = TpapWire(aioclient_mock, hub, dialect=TapoKasaDialect.SMART)
    transport = TapoKasaTpapTransport(session, wire.connection, wire.credentials)
    hub.offline(child_id := next(iter(hub.children)))

    with pytest.raises(TapoKasaTimeoutError):
        await transport.async_send(
            {
                "method": "control_child",
                "params": {
                    "device_id": child_id,
                    "requestData": {"method": "set_device_info", "params": {}},
                },
            }
        )

    assert transport._channel is not None
    assert (await transport.async_send(INFO))["error_code"] == 0
    assert wire.logins == 1


async def test_smart_relay_timeout_keeps_the_session(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that the request layer keeps the session of a hub that timed a relay out.

    The next request of the hub goes on under the next number, without a new
    login.
    """
    hub = FakeDevice.load("hub_h100_tpap")
    wire = TpapWire(aioclient_mock, hub, dialect=TapoKasaDialect.SMART)
    protocol = TapoKasaProtocol(
        TapoKasaTpapTransport(session, wire.connection, wire.credentials),
        TapoKasaDialect.SMART,
    )
    hub.offline(child_id := next(iter(hub.children)))
    await protocol.async_call("get_device_info")

    with pytest.raises(TapoKasaTimeoutError):
        await protocol.async_call(
            "set_device_info",
            {},
            child_id=child_id,
            priority=TapoKasaPriority.WRITE,
        )

    await protocol.async_call("get_device_info")
    assert wire.logins == 1
    assert _sequence_numbers(wire) == [7, 8, 9]


@pytest.mark.parametrize(
    "extra",
    [
        {"cipher_suites": 2},
        {"cipher_suites": [2]},
        {"cipher_suites": [1, 2]},
        {"cipher_suites": "1"},
        {"encryption": "aes_256_ccm"},
        {"encryption": ["chacha20_poly1305"]},
        {"encryption": ["aes_128_ccm", "aes_256_ccm"]},
        {"encryption": 1},
    ],
)
@pytest.mark.parametrize("dialect", list(TapoKasaDialect))
async def test_register_settings_the_client_does_not_know(
    aioclient_mock: AiohttpClientMocker,
    session: ClientSession,
    dialect: TapoKasaDialect,
    extra: JsonObject,
) -> None:
    """Test that a cipher the client does not offer ends the login before any proof."""
    wire = TpapWire(aioclient_mock, dialect=dialect)
    wire.register_extra = extra
    transport = TapoKasaTpapTransport(session, wire.connection, wire.credentials)

    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await transport.async_send(INFO)

    assert raised.value.scheme is TapoKasaEncryption.TPAP
    assert len(wire.steps(REGISTER)) == 1
    assert not wire.steps(SHARE)


@pytest.mark.parametrize(
    "extra",
    [
        {"cipher_suites": [1], "encryption": ["aes_128_ccm"]},
        {"cipher_suites": None, "encryption": None},
        {"iterations": 100_000},
    ],
    ids=["lists", "absent", "most_iterations"],
)
async def test_register_settings_the_client_takes(
    smart_transport: TapoKasaTpapTransport, smart_wire: TpapWire, extra: JsonObject
) -> None:
    """Test the register answers a login goes on with."""
    smart_wire.register_extra = extra
    smart_wire.iterations = extra.get("iterations", smart_wire.iterations)

    assert await smart_transport.async_send(INFO) == INFO_ANSWER


@pytest.mark.parametrize(
    "extra",
    [
        {"iterations": 100_001},
        {"dev_random": b64encode(bytes(31)).decode()},
        {"dev_random": b64encode(bytes(33)).decode()},
        {"dev_random": ""},
        {"dev_random": "%%%"},
    ],
)
async def test_smart_unusable_register_answer(
    smart_transport: TapoKasaTpapTransport, smart_wire: TpapWire, extra: JsonObject
) -> None:
    """Test that an exchange a hub describes wrongly is given up before any proof."""
    smart_wire.register_extra = extra

    with pytest.raises(TapoKasaResponseError):
        await smart_transport.async_send(INFO)

    assert not smart_wire.steps(SHARE)


@given(FINITE_VALUES)
@example(100_000)
@example(100_001)
@example(True)
def test_iterations_are_total(value: Any) -> None:
    """Test that any number of iterations is taken within bounds or refused."""
    try:
        iterations = tpap_module._iterations(value)
    except ValueError:
        return
    assert type(iterations) is int
    assert 0 < iterations <= 100_000


@given(
    st.fixed_dictionaries(
        {}, optional={"error_code": FINITE_VALUES, "result": FINITE_VALUES}
    )
)
@example(SMART_DISCOVERY)
def test_discover_check_is_total(reply: JsonObject) -> None:
    """Test that a discover answer is taken or refused as unsupported, nothing else."""
    refusal: TapoKasaUnsupportedError | None = None
    try:
        tpap_module._check_offer(reply, SMART_CONNECTION)
    except TapoKasaUnsupportedError as err:
        refusal = err

    assert refusal is None or refusal.scheme is TapoKasaEncryption.TPAP


@given(st.text(max_size=30), st.text(max_size=30))
def test_smart_credential_agrees_with_the_device(username: str, password: str) -> None:
    """Test that the client and the device derive the same credential."""
    device = TpapWire(
        AiohttpClientMocker(),
        dialect=TapoKasaDialect.SMART,
        username=username,
        password=password,
    )
    credentials = TapoKasaCredentials(username=username, password=password)
    for extra_crypt in (
        None,
        {"type": "password_shadow", "params": {"passwd_id": 4}},
        {"type": "password_shadow", "params": {"passwd_id": 2}},
    ):
        device.extra_crypt = extra_crypt
        assert tpap_module._smart_credential(credentials, extra_crypt) == (
            device.credential()
        )


@given(
    JSON_OBJECTS,
    st.binary(min_size=16, max_size=16),
    st.binary(min_size=8, max_size=8),
    st.integers(0, 2**32 - 1),
)
def test_frame_round_trip(
    value: JsonObject, key: bytes, prefix: bytes, start: int
) -> None:
    """Test that a frame sealed by the client opens on the device and back."""
    channel = tpap_module._Channel(
        url="",
        cipher=AESCCM(key, tag_length=16),
        nonce_prefix=prefix,
        sequence=count(start),
        deadline=0.0,
    )
    device = AESCCM(key, tag_length=16)

    frame = channel.seal(encode_json(value))
    number = frame[:4]
    answer = number + device.encrypt(
        prefix + number, encode_json({"echo": value}), None
    )

    assert int.from_bytes(number) == start
    assert loads(device.decrypt(prefix + number, frame[4:], None)) == value
    assert channel.open(
        TapoKasaHttpResponse(status=200, body=answer, cookies={}), frame
    ) == {"echo": value}


@pytest.mark.parametrize("fixture", ["hub_h100_tpap", "hub_kh100_tpap"])
async def test_hub_fixtures_on_the_wire(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, fixture: str
) -> None:
    """Test that every hub fixture of the scheme answers through a real session."""
    hub = FakeDevice.load(fixture)
    wire = TpapWire(aioclient_mock, hub, dialect=hub.dialect)
    transport = TapoKasaTpapTransport(session, wire.connection, wire.credentials)

    assert (hub.encryption, hub.dialect) == ("tpap", TapoKasaDialect.SMART)
    assert await transport.async_send(INFO) == {"error_code": 0, "result": hub.identity}
    assert wire.proofs == [True]
