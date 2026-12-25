"""Tests for the camera HTTPS channel of the Tapo / Kasa client.

The real transport always runs, against the device side of the channel that
PassthroughWire registers on the HTTP mock. The known answers come from two
independent computations of the protocol: one with compact JSON text, one
with spaced JSON text.
"""

import asyncio
from dataclasses import replace
from itertools import count
from json import dumps, loads
import logging
from typing import Any, Final, NamedTuple
from unittest.mock import AsyncMock, patch

from aiohttp import ClientConnectionError, ClientSession
from custom_components.tapo_kasa.client import (
    passthrough as passthrough_module,
    transport as transport_module,
)
from custom_components.tapo_kasa.client.const import LOCKOUT_DELAY, RETRY_PAUSE
from custom_components.tapo_kasa.client.crypto import md5_hex, sha256_hex
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaMethodError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.http import TapoKasaHttpResponse, async_post
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaPriority,
)
from custom_components.tapo_kasa.client.passthrough import TapoKasaPassthroughTransport
from custom_components.tapo_kasa.client.protocol import TapoKasaProtocol
from custom_components.tapo_kasa.client.transport import create_transport
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from .fake_device import FakeDevice
from .wire_passthrough import (
    HOST,
    NONCE,
    PASSWORD,
    USERNAME,
    PassthroughWire,
    WireMode,
    WireReply,
)

# Nonce of the client in every known answer.
CNONCE: Final = "0123456789ABCDEF"

# Batch every known answer encrypts, as compact and as spaced JSON text.
BATCH: Final = {
    "method": "multipleRequest",
    "params": {
        "requests": [
            {
                "method": "getDeviceInfo",
                "params": {"device_info": {"name": ["basic_info"]}},
            }
        ]
    },
}
COMPACT_BATCH: Final = dumps(BATCH, separators=(",", ":"))
SPACED_BATCH: Final = dumps(BATCH)

# Answers of the device to that batch in the known answers.
MODEL_RESULT: Final = {"device_info": {"basic_info": {"device_model": "C200"}}}
MODEL_ANSWER: Final = (
    '{"result":{"responses":[{"method":"getDeviceInfo","result":{"device_info":'
    '{"basic_info":{"device_model":"C200"}}},"error_code":0}]},"error_code":0}'
)
TYPE_ANSWER: Final = (
    '{"result": {"responses": [{"method": "getDeviceInfo", "result": {"device_info":'
    ' {"basic_info": {"device_type": "SMART.IPCAMERA"}}}, "error_code": 0}]},'
    ' "error_code": 0}'
)

# Single method used where the content of the exchange does not matter.
LED_PARAMS: Final = {"led": {"name": ["config"]}}
LED_RESULT: Final = {"led": {"config": {"enabled": "on"}}}
REQUEST: Final = {"method": "getLedStatus", "params": LED_PARAMS}
ANSWER: Final = {"result": LED_RESULT, "error_code": 0}

# Password of the second set of known answers and its two hash forms.
OTHER_PASSWORD: Final = "secret pw"
OTHER_MD5: Final = "7124C008CA67E047512F8120C47BB854"
OTHER_SHA256: Final = "7320FF2D9FBC4EDA5FF8AE496978B392AED3F0B8508D3BBD9C060EC6C98389AE"

# Headers every request of the channel carries for the default device, the
# last one asking the device to close the connection once it answered.
HEADERS: Final = {
    "Content-Type": "application/json; charset=UTF-8",
    "requestByApp": "true",
    "Accept": "application/json",
    "Accept-Encoding": "gzip, deflate",
    "User-Agent": "Tapo CameraClient Android",
    "Host": f"{HOST}:443",
    "Referer": f"https://{HOST}:443",
    "Connection": "close",
}


class Vector(NamedTuple):
    """Known answers of one login and of one request of its session.

    The envelope holds the encrypted request, and the reply, when there is
    one, the encrypted answer of the device.
    """

    password: str
    form: Any
    hashed: str
    proof: str
    digest: str
    key: str
    vector: str
    tag_key: str
    start_seq: int
    request: str
    envelope: str
    tag: str
    answer: str | None = None
    reply: str | None = None


# Known answers by name, for both password forms and both JSON layouts.
VECTORS: Final = {
    "sha256_compact": Vector(
        password=PASSWORD,
        form=sha256_hex,
        hashed="C23E32F763E76DD77039F5ADDC6A95A4A0EAEEE124E6681D1E5253A7008255CA",
        proof="4A1A773F56D5704B86AAF6FB5C743DDFF7A33A57CA571C60E92F9819A4D43ED0",
        digest="889FDAAD833C235D59BD648B27C4173ADA74F72BCDAF27B924FF115151B1459C",
        key="65c0401253c2753c6e1092ccd70c4e2c",
        vector="d7cf15f0780b79244768c9a223070fd8",
        tag_key="F9C0973D41BEE4BB4A33A0E82E1B3BEE0BB428B8323EE8C292EF8CAE586A2B0B",
        start_seq=100,
        request=COMPACT_BATCH,
        envelope=(
            '{"method":"securePassthrough","params":{"request":"'
            "bvA+EecTc0f9dV93lt0eHxp4Yug4iBiKS5Cc04URGu4Xek3vVAkHUH/LoQ6scjSALlgUKB8Y"
            "7JAYT+JNmBGI0G2SipTrXln12AU87ACrNSm7D/acWoGPDsXzSti1ANSIl60xcO+Q2Aac+G/M"
            "xyvUvb+PhNnGXk1LTa99MNPSY0vRms9aNFau+Qyx333UhtlT"
            '"}}'
        ),
        tag="A20CF3E8D32678D83E6A8E778F851E578F938343743D5EAF1A402F2793EE4463",
        answer=MODEL_ANSWER,
        reply=(
            '{"result":{"response":"'
            "pCdwoIGniNnI/vubz5Nm+A3yTly93txfKunx6xM+hjdoVVXcShV4KdPbkRg6A4as9jF8803g"
            "4pDs/mz2nK3c62nTAQ+BllLMbLU9KYYsnJeGq95N6MwwmGwyi1VxCDP/U3m2d0JjTdBOXSAx"
            "ytKYReOHRUWQrADjhQgbyMQTec5VxAwTV25sOB/J1yGS43je26PftOp8JGho7V5x/XJULA=="
            '"},"error_code":0}'
        ),
    ),
    "md5_spaced_envelope": Vector(
        password=PASSWORD,
        form=md5_hex,
        hashed="CC88E84CDEC09B0EC8C52C958077C7AC",
        proof="FBC6E66E9B5AE71215CD6C5B7E8E47397ECC467C3F804C6E45F613E2DAC8BB87",
        digest="4D0E44BDE50D2208D70C520FC70A5C5E5FB03460ACFCE55A0FF845B7ADD37716",
        key="1c4d66c645bbc8ddac1bf7f48880b69c",
        vector="5a9da98e529c7adfd90a0ba47037f11a",
        tag_key="E196AAA502063330BEE73A5F3537BF86A19593AA5C3CFB97863EF739332C2EDC",
        start_seq=7341,
        request=COMPACT_BATCH,
        envelope=(
            '{"method": "securePassthrough", "params": {"request": "'
            "tnl0vVT6X6jTJeoQwVtRRG2nNx3syobmGHZcBCshvsrm7Esmd/YkyYNbKNXo55egxfNCW0Lf"
            "Rs/aaGEH1XVAdc9Ajyu5UmNi508mED/TUyC59Cv33lPftX3xhm2TCjdrVICssda4YrTV/EYv"
            "ND9dWm+Jxl8OKJiqdosFNeRtWynt8iXZmT4AQx4oVG50XKJf"
            '"}}'
        ),
        tag="8D4A2FFE1E127665EE022D6F3A83DE80ED35627D4FCAC97C7DCEB600D0C8F0AE",
    ),
    "sha256_spaced": Vector(
        password=OTHER_PASSWORD,
        form=sha256_hex,
        hashed=OTHER_SHA256,
        proof="1EA9660E834E63CABF658A0A13B93C7FDC702FAB7735C31F1F8C63B53E585823",
        digest="06B9E5BE18979C857CAD06AAD89711C7E3F289240A7AFFFC7D207797A3A0735B",
        key="3e7b675af74edf1db1a0c3c24752aae2",
        vector="118d94ecec7d0a1c3ef8b038ed04a4e5",
        tag_key="D11509F732CE55CDC71EF9D11E2981FA6EE7C1F41C3A373BE11BFEC1CDDD2382",
        start_seq=100,
        request=SPACED_BATCH,
        envelope=(
            '{"method": "securePassthrough", "params": {"request": "'
            "5ekbrvVMRD7nqcxQqxUyoKf+cl8sFA1oJonvlgP7bKvKpSFZKsnYN1LuCW2U51NuWLHf2JuB"
            "RBERSxztnoCIPsRF4E5QFhBpp0oEjFvqu6K9GkZpoZ/NZvrbENCC+DriPEIMWu7mevwkwaj0"
            "b4Faauc36aZB5WIDdxm98vxtvxti4LrNpLtRDkxk42AjJCdo"
            '"}}'
        ),
        tag="A16367C0635388B9117C65443969B8556467BDA601ED14390ACAC5969C11163E",
        answer=TYPE_ANSWER,
        reply=(
            '{"result": {"response": "'
            "3TCpeEwel66BAAlE8J59o8Ubh46WbvKzjY8PY4nr7FNiIWdIFF87dM9wWC29WCwFSW64pj/B"
            "TKASoNEJ261Nmq1DGSLxw3NNsUFgavcszCOALeSosmhiOxQHJMP+7fE+iSqhJ3M8u4daU5dY"
            "eSt53lc9TexUHALuhYEMwroZTyDGB9/mkkm81wjhaLwaXVIFAEoAHqKictFDLWIUgMom7ext"
            "irhIa5d2nT/aZp4u9mg="
            '"}, "error_code": 0}'
        ),
    ),
    "md5_spaced": Vector(
        password=OTHER_PASSWORD,
        form=md5_hex,
        hashed=OTHER_MD5,
        proof="D322C13681C491D7F12449FF353E75417476ED50CF7960DC4A7428A07496F407",
        digest="8D36EDB544A0C0B791C6D7CBB242226DFCD9D46D49E736B0E9410F4FC5670F49",
        key="df297410e1bf7568d821dc7d3741c679",
        vector="3cf927fcc60bbf590fc52a58b5b37ca3",
        tag_key="2E2CE3123FBB0D81B1D03989AC7F728D1453B3C95F027E12A83600F3E40A50F3",
        start_seq=100,
        request=SPACED_BATCH,
        envelope=(
            '{"method": "securePassthrough", "params": {"request": "'
            "kfHN1P0rAyK1qbMmAgboAY6gBGw2LR43gDNwE0e0JpNIBuyBsxmxXVcDy1UutWRp57YNmXt/"
            "VTZOYmIWwT2jF1J2FN33iiowqqZnKX91wT94N7qcR2RPrbdlv3RXar0wYVR7BucWkYs6SwjO"
            "uIhST4crtg8p4f9Qg6dPzN6lHkUh0EBV1T6O2YBneY0dX5GV"
            '"}}'
        ),
        tag="E411088D185A43A682BE3F272312C2D2C2ED4EC414F371FB5BF9D4C3AD8597D8",
        answer=TYPE_ANSWER,
        reply=(
            '{"result": {"response": "'
            "c6jFtzS2mQi5VPp4W1C/MHY6N4lMbirwBVp2sP9xuwAwl6tYTHRXWzYvVgzpoAt+8JjurBNA"
            "Kj+/dXvnhsSn42uq6U2QzZEC6l5zcMKwQSE2oe6mJlPQVCklFHsLJKEhmHA5QlaTNU4F+wu8"
            "cpgqg1xcj0aODhFdiCUIdMKSEgxbBDjZoTiUcIb5qkJ9Jo3/+kG21agQlAS/wjrSI2tSZtLW"
            "9C9F4+pvTPGMjRckBxg="
            '"}, "error_code": 0}'
        ),
    ),
}


@pytest.fixture
def device() -> FakeDevice:
    """Return a camera that knows the methods the tests send."""
    return FakeDevice(
        responses={"getDeviceInfo": MODEL_RESULT, "getLedStatus": LED_RESULT}
    )


@pytest.fixture
def wire(aioclient_mock: AiohttpClientMocker, device: FakeDevice) -> PassthroughWire:
    """Return the camera with the secure login, registered on the HTTP mock."""
    return PassthroughWire(aioclient_mock, device)


@pytest.fixture
def old_wire(
    aioclient_mock: AiohttpClientMocker, device: FakeDevice
) -> PassthroughWire:
    """Return a camera whose firmware takes the MD5 form of the password."""
    return PassthroughWire(aioclient_mock, device, secure=False)


def make_transport(
    session: ClientSession, wire: PassthroughWire, **changes: Any
) -> TapoKasaPassthroughTransport:
    """Build the transport of a simulated camera, with changed credentials if any."""
    return TapoKasaPassthroughTransport(
        session, wire.connection, replace(wire.credentials, **changes)
    )


def cipher_of(transport: TapoKasaPassthroughTransport) -> passthrough_module._Cipher:
    """Return the cipher of the encrypted session a transport holds."""
    assert (channel := transport._channel) is not None
    assert (cipher := channel.cipher) is not None
    return cipher


def assert_no_device_data(error: TapoKasaError, wire: PassthroughWire) -> None:
    """Check that the text of a failure holds nothing received or typed."""
    assert not any(
        secret in str(error)
        for secret in (HOST, USERNAME, PASSWORD, wire.hashed, wire.nonce)
    )


async def test_registered(session: ClientSession, wire: PassthroughWire) -> None:
    """Test that the factory builds the transport, which starts without traffic."""
    transport = create_transport(session, wire.connection, wire.credentials)

    assert type(transport) is TapoKasaPassthroughTransport
    assert transport.media_hash is None
    transport.reset()
    await transport.async_close()
    assert not wire.logins
    assert not wire.requests
    assert not session.closed


async def test_known_answer_on_the_wire(
    session: ClientSession, wire: PassthroughWire
) -> None:
    """Test a whole exchange against the known answers with compact JSON text."""
    known = VECTORS["sha256_compact"]
    transport = make_transport(session, wire)

    with patch.object(passthrough_module, "token_hex", return_value=CNONCE.lower()):
        answer = await transport.async_send(BATCH)

    assert answer == loads(MODEL_ANSWER)
    assert wire.logins == [
        {"cnonce": CNONCE, "encrypt_type": "3", "username": USERNAME},
        {
            "cnonce": CNONCE,
            "encrypt_type": "3",
            "digest_passwd": known.digest + CNONCE + NONCE,
            "username": USERNAME,
        },
    ]
    assert (
        wire.login_replies[0]["result"]["data"]["device_confirm"]
        == known.proof + NONCE + CNONCE
    )
    (request,) = wire.requests
    assert request.stok == f"{1:032x}"
    assert request.body == known.envelope.encode()
    assert request.seq == "100"
    assert request.tag == known.tag
    assert wire.replies == [(known.reply or "").encode()]
    assert transport.media_hash == known.hashed


@pytest.mark.parametrize("known", VECTORS.values(), ids=VECTORS)
async def test_known_answers(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    known: Vector,
) -> None:
    """Test the login, the keys, the tag and the cipher against known answers."""
    wire = PassthroughWire(
        aioclient_mock, device, password=known.password, password_form=known.form
    )
    wire.start_seq = known.start_seq
    transport = make_transport(session, wire)

    with patch.object(passthrough_module, "token_hex", return_value=CNONCE.lower()):
        await transport.async_send(BATCH)

    assert (
        wire.login_replies[0]["result"]["data"]["device_confirm"]
        == known.proof + NONCE + CNONCE
    )
    assert wire.logins[1]["digest_passwd"] == known.digest + CNONCE + NONCE
    assert wire.hashed == known.hashed
    assert transport.media_hash == known.hashed
    cipher = cipher_of(transport)
    assert cipher.key.hex() == known.key
    assert cipher.vector.hex() == known.vector
    assert cipher.tag_key == known.tag_key
    assert wire.requests[0].seq == str(known.start_seq)
    assert replace(cipher, numbers=count(known.start_seq)).sign(
        known.envelope.encode()
    ) == {"Seq": str(known.start_seq), "Tapo_tag": known.tag}
    encrypted = loads(known.envelope)["params"]["request"]
    assert cipher.open(encrypted) == BATCH
    if known.request == COMPACT_BATCH:
        assert loads(wire.requests[0].body)["params"]["request"] == encrypted
    if known.reply is not None and known.answer is not None:
        wire.fail((200, known.reply.encode()))
        assert await transport.async_send(BATCH) == loads(known.answer)


async def test_session_reused(session: ClientSession, wire: PassthroughWire) -> None:
    """Test that one login serves the requests that follow, numbered in order."""
    transport = make_transport(session, wire)

    assert await transport.async_send(REQUEST) == ANSWER
    assert await transport.async_send(BATCH) == loads(MODEL_ANSWER)
    assert await transport.async_send(REQUEST) == ANSWER

    assert len(wire.logins) == 2
    assert wire.granted == 1
    assert [request.seq for request in wire.requests] == ["100", "101", "102"]
    assert {request.stok for request in wire.requests} == {f"{1:032x}"}
    assert wire.device.wire == [REQUEST, BATCH, REQUEST]


async def test_requests_serialised(
    session: ClientSession, wire: PassthroughWire
) -> None:
    """Test that requests started together share one login and keep their order."""
    transport = make_transport(session, wire)

    answers = await asyncio.gather(
        transport.async_send(REQUEST),
        transport.async_send(BATCH),
        transport.async_send(REQUEST),
    )

    assert answers == [ANSWER, loads(MODEL_ANSWER), ANSWER]
    assert wire.granted == 1
    assert len(wire.logins) == 2
    assert [request.seq for request in wire.requests] == ["100", "101", "102"]
    assert wire.device.wire == [REQUEST, BATCH, REQUEST]


async def test_nonce_is_fresh(session: ClientSession, wire: PassthroughWire) -> None:
    """Test that every login draws a new nonce of 16 upper-case hex characters."""
    transport = make_transport(session, wire)

    await transport.async_send(REQUEST)
    transport.reset()
    await transport.async_send(REQUEST)

    first, second = wire.logins[0]["cnonce"], wire.logins[2]["cnonce"]
    assert first != second
    assert all(
        len(nonce) == 16 and nonce == nonce.upper() and int(nonce, 16) >= 0
        for nonce in (first, second)
    )
    assert wire.logins[1]["cnonce"] == first
    assert wire.logins[3]["cnonce"] == second


@pytest.mark.parametrize(
    ("host", "port", "authority"),
    [
        (HOST, 443, f"{HOST}:443"),
        ("192.0.2.11", 8443, "192.0.2.11:8443"),
        ("2001:db8::10", 443, "[2001:db8::10]:443"),
    ],
)
async def test_headers(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    host: str,
    port: int,
    authority: str,
) -> None:
    """Test the headers of both phases, with the port always written out."""
    wire = PassthroughWire(aioclient_mock, device, host=host, port=port)
    expected = HEADERS | {"Host": authority, "Referer": f"https://{authority}"}

    assert await make_transport(session, wire).async_send(REQUEST) == ANSWER

    assert wire.login_headers == [expected, expected]
    (request,) = wire.requests
    assert request.headers == expected | {"Seq": "100", "Tapo_tag": request.tag}
    assert [call[1].path for call in aioclient_mock.mock_calls] == [
        "/",
        "/",
        f"/stok={1:032x}/ds",
    ]


async def test_time_limit(session: ClientSession, wire: PassthroughWire) -> None:
    """Test that every exchange of both phases runs under the time limit given."""
    transport = TapoKasaPassthroughTransport(
        session, wire.connection, wire.credentials, timeout=3.5
    )

    with (
        patch.object(transport_module, "async_post", wraps=async_post) as login_post,
        patch.object(passthrough_module, "async_post", wraps=async_post) as post,
    ):
        await transport.async_send(REQUEST)

    assert [call.kwargs["timeout"] for call in login_post.call_args_list] == [3.5] * 2
    assert [call.kwargs["timeout"] for call in post.call_args_list] == [3.5]


async def test_wrong_password(session: ClientSession, wire: PassthroughWire) -> None:
    """Test that a password the device does not confirm is never sent a digest.

    The transport sends no other login afterwards.
    """
    transport = make_transport(session, wire, password="another-password")

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(REQUEST)

    assert type(raised.value) is TapoKasaAuthError
    assert (raised.value.code, raised.value.method) == (0, "login")
    assert_no_device_data(raised.value, wire)
    assert len(wire.logins) == 1
    assert "digest_passwd" not in wire.logins[0]
    assert not wire.requests
    assert transport.media_hash is None

    for _ in range(3):
        with pytest.raises(TapoKasaAuthError):
            await transport.async_send(REQUEST)
    assert len(wire.logins) == 1


@pytest.mark.parametrize(
    ("secure", "code"), [(True, -60502), (False, -40411)], ids=["secure", "old"]
)
async def test_wrong_username(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    secure: bool,
    code: int,
) -> None:
    """Test that a refused account name ends the login after one request."""
    wire = PassthroughWire(aioclient_mock, secure=secure)
    transport = make_transport(session, wire, username="someone@example.com")

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(REQUEST)

    assert type(raised.value) is TapoKasaAuthError
    assert (raised.value.code, raised.value.method) == (code, "login")
    assert "example" not in str(raised.value)
    assert len(wire.logins) == 1
    assert "password" not in wire.logins[0]


@pytest.mark.parametrize("at_root", [True, False], ids=["root", "result"])
@pytest.mark.parametrize("secure", [True, False], ids=["secure", "old"])
async def test_lockout(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    secure: bool,
    at_root: bool,
) -> None:
    """Test suspended logins in both shapes, then the silence kept while they last."""
    wire = PassthroughWire(aioclient_mock, device, secure=secure)
    wire.blocked, wire.blocked_at_root = 1685, at_root
    transport = make_transport(session, wire)

    with patch.object(transport_module, "monotonic", return_value=1000.0) as clock:
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport.async_send(REQUEST)

        assert (raised.value.seconds, raised.value.code) == (1685, -40404)
        assert raised.value.method == "login"
        assert "1685" not in str(raised.value).replace("-40404", "")
        assert len(wire.logins) == 1

        # Nothing is sent as long as the device said it stays locked, even
        # once the session is forgotten.
        wire.blocked = 0
        transport.reset()
        clock.return_value += 1684.5
        with pytest.raises(TapoKasaLockoutError) as raised:
            await transport.async_send(REQUEST)
        assert (raised.value.seconds, raised.value.code) == (1, -40404)
        assert raised.value.method == "login"
        assert len(wire.logins) == 1

        clock.return_value += 0.5
        assert await transport.async_send(REQUEST) == ANSWER


@pytest.mark.parametrize(
    ("reply", "seconds"),
    [
        ({"error_code": -40401, "data": {"code": -40404}}, 0),
        ({"error_code": -40401, "result": {"data": {"code": -40404}}}, 0),
        ({"error_code": -40401, "data": {"code": -40404, "sec_left": True}}, 0),
        (
            {
                "error_code": -40401,
                "data": {"code": -40404, "sec_left": 0},
                "result": {"data": {"code": -40401, "sec_left": 1799}},
            },
            1799,
        ),
        (
            {
                "error_code": -40413,
                "result": {
                    "data": {
                        "code": -40413,
                        "time": 0,
                        "max_time": 10,
                        "sec_left": 42,
                        "encrypt_type": ["3"],
                        "nonce": NONCE,
                        "device_confirm": "",
                    }
                },
            },
            42,
        ),
    ],
    ids=["root_code", "result_code", "boolean", "result_seconds", "challenge"],
)
async def test_lockout_shapes(
    session: ClientSession, wire: PassthroughWire, reply: JsonObject, seconds: int
) -> None:
    """Test the detail code and the seconds of a suspension wherever they sit.

    A suspension of unknown length is raised with the delay the client
    assumes then, for which it keeps any transport of the device silent.
    """
    wire.fail_login((200, reply))

    with pytest.raises(TapoKasaLockoutError) as raised:
        await make_transport(session, wire).async_send(REQUEST)

    assert (raised.value.seconds, raised.value.code) == (
        seconds or LOCKOUT_DELAY,
        -40404,
    )
    assert len(wire.logins) == 1

    with pytest.raises(TapoKasaLockoutError) as raised:
        await make_transport(session, wire).async_send(REQUEST)
    assert raised.value.seconds == (seconds or LOCKOUT_DELAY)
    assert len(wire.logins) == 1


async def test_lockout_on_digest(session: ClientSession, wire: PassthroughWire) -> None:
    """Test that a suspension answered to the digest is reported as one."""
    wire.fail_login(
        None, (200, {"error_code": -40401, "data": {"code": -40404, "sec_left": 30}})
    )

    with pytest.raises(TapoKasaLockoutError) as raised:
        await make_transport(session, wire).async_send(REQUEST)

    assert raised.value.seconds == 30
    assert len(wire.logins) == 2


@pytest.mark.parametrize("firmware", ["spake_only", "turned_away"])
async def test_missing_parameters_announce_spake(
    session: ClientSession, wire: PassthroughWire, firmware: str
) -> None:
    """Test that a login refused as missing parameters names the SPAKE2+ scheme.

    Firmware that only takes the SPAKE2+ login and a camera whose
    third-party compatibility setting turns the client away refuse the
    login request alike, and the discover request may offer nothing even on
    the first: no further request is sent, nothing derived from the account
    included, and the caller identifies the device on that login, which
    tells the two apart. Every attempt costs the login request alone.
    """
    setattr(wire, firmware, True)
    transport = make_transport(session, wire)

    for attempt in range(1, 3):
        with pytest.raises(TapoKasaUnsupportedError) as raised:
            await transport.async_send(REQUEST)
        assert raised.value.scheme is TapoKasaEncryption.TPAP
        assert raised.value.scheme == "tpap"
        assert len(wire.logins) == attempt
        assert "discover" not in {login.get("sub_method") for login in wire.logins}
    assert not wire.requests

    setattr(wire, firmware, False)
    assert await transport.async_send(REQUEST) == ANSWER


@pytest.mark.parametrize("step", [0, 1], ids=["account", "digest"])
async def test_missing_parameters_at_any_step(
    session: ClientSession, wire: PassthroughWire, step: int
) -> None:
    """Test that a step of the login refused as missing parameters ends it at once."""
    wire.fail_login(*[None] * step, (200, {"error_code": -40211}))
    transport = make_transport(session, wire)

    with pytest.raises(TapoKasaUnsupportedError) as raised:
        await transport.async_send(REQUEST)

    assert raised.value.scheme is TapoKasaEncryption.TPAP
    assert len(wire.logins) == step + 1
    assert not wire.requests
    assert transport._channel is None


async def test_child_out_of_reach_times_out(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a hub that never answers a relayed write times the request out.

    The session stays in place, as the device identifies it by its token.
    """
    hub = FakeDevice.load("hub_h200")
    wire = PassthroughWire(aioclient_mock, hub)
    transport = make_transport(session, wire)
    hub.offline(child_id := next(iter(hub.children)))

    with pytest.raises(TapoKasaTimeoutError):
        await transport.async_send(
            {
                "method": "controlChild",
                "params": {
                    "childControl": {
                        "device_id": child_id,
                        "request_data": {"method": "setAlarmConfig", "params": {}},
                    }
                },
            }
        )

    assert transport._channel is not None
    assert len(wire.requests) == 1
    assert wire.granted == 1
    await transport.async_send(REQUEST)
    assert len(wire.requests) == 2
    assert wire.granted == 1


async def test_plain_hash_device(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, device: FakeDevice
) -> None:
    """Test the login and the clear session of firmware without the secure login."""
    wire = PassthroughWire(
        aioclient_mock, device, password=OTHER_PASSWORD, secure=False
    )
    transport = make_transport(session, wire)

    assert await transport.async_send(REQUEST) == ANSWER
    assert await transport.async_send(BATCH) == loads(MODEL_ANSWER)

    assert wire.logins[1:] == [
        {"hashed": True, "password": OTHER_MD5, "username": USERNAME}
    ]
    assert len(wire.logins) == 2
    assert transport.media_hash == OTHER_MD5
    assert [loads(request.body) for request in wire.requests] == [REQUEST, BATCH]
    assert wire.requests[0].body == dumps(REQUEST, separators=(",", ":")).encode()
    assert all(
        request.headers == HEADERS and request.stok == f"{1:032x}"
        for request in wire.requests
    )
    assert wire.login_headers == [HEADERS, HEADERS]


async def test_plain_hash_ignores_envelopes(
    session: ClientSession, old_wire: PassthroughWire
) -> None:
    """Test that a clear session never reads an answer as an encrypted one."""
    old_wire.device.set("getLedStatus", {"response": "bm90IGVuY3J5cHRlZA=="})

    assert await make_transport(session, old_wire).async_send(REQUEST) == {
        "result": {"response": "bm90IGVuY3J5cHRlZA=="},
        "error_code": 0,
    }


async def test_plain_hash_wrong_password(
    session: ClientSession, old_wire: PassthroughWire
) -> None:
    """Test that old firmware refusing the password is an authentication failure.

    The transport sends no other login afterwards.
    """
    transport = make_transport(session, old_wire, password="another-password")

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(REQUEST)

    assert type(raised.value) is TapoKasaAuthError
    assert (raised.value.code, raised.value.method) == (-40401, "login")
    assert len(old_wire.logins) == 2
    assert transport.media_hash is None

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(REQUEST)
    assert (raised.value.code, raised.value.method) == (-40401, "login")
    assert len(old_wire.logins) == 2


async def test_plain_hash_without_scheme_list(
    session: ClientSession, old_wire: PassthroughWire
) -> None:
    """Test that firmware listing no login scheme at all gets the MD5 form."""
    old_wire.fail_login(
        (200, {"error_code": -40401, "result": {"data": {"code": -40401}}})
    )

    assert await make_transport(session, old_wire).async_send(REQUEST) == ANSWER
    assert old_wire.logins[1]["hashed"] is True


@pytest.mark.parametrize(
    ("login_version", "schemes"),
    [(3, ["1", "2"]), (4, ["1", "2"]), (None, ["3"]), (2, ["1", "2", "3"])],
)
async def test_no_downgrade(
    session: ClientSession,
    old_wire: PassthroughWire,
    login_version: int | None,
    schemes: list[str],
) -> None:
    """Test that a device known for the secure login is never sent the MD5 form."""
    old_wire.fail_login(
        (
            200,
            {
                "error_code": -40401,
                "result": {"data": {"code": -40401, "encrypt_type": schemes}},
            },
        )
    )
    transport = TapoKasaPassthroughTransport(
        session,
        replace(old_wire.connection, login_version=login_version),
        old_wire.credentials,
    )

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(REQUEST)

    assert raised.value.code == -40401
    assert len(old_wire.logins) == 1
    assert "password" not in old_wire.logins[0]


@pytest.mark.parametrize("login_version", [1, 2])
async def test_old_generation_allowed(
    session: ClientSession, old_wire: PassthroughWire, login_version: int
) -> None:
    """Test that a generation before the secure login may use the MD5 form."""
    transport = TapoKasaPassthroughTransport(
        session,
        replace(old_wire.connection, login_version=login_version),
        old_wire.credentials,
    )

    assert await transport.async_send(REQUEST) == ANSWER


async def test_digest_rejected(session: ClientSession, wire: PassthroughWire) -> None:
    """Test that a digest the device refuses is an authentication failure."""
    wire.nonce = "0011223344556677"
    transport = make_transport(session, wire)

    async def swap_nonce(*args: Any, **kwargs: Any) -> TapoKasaHttpResponse:
        """Let the device change its nonce between the challenge and the digest."""
        answer = await async_post(*args, **kwargs)
        wire.nonce = NONCE
        return answer

    with (
        patch.object(transport_module, "async_post", side_effect=swap_nonce),
        pytest.raises(TapoKasaAuthError) as raised,
    ):
        await transport.async_send(REQUEST)

    assert type(raised.value) is TapoKasaAuthError
    assert (raised.value.code, raised.value.method) == (-40413, "login")
    assert len(wire.logins) == 2
    assert wire.granted == 0
    assert transport.media_hash is None


@pytest.mark.parametrize(
    ("reply", "error", "code"),
    [
        ((200, {"error_code": -40413}), TapoKasaAuthError, -40413),
        (
            (200, {"error_code": -40413, "result": {"data": {"nonce": NONCE}}}),
            TapoKasaAuthError,
            -40413,
        ),
        (
            (
                200,
                {
                    "error_code": -40413,
                    "result": {"data": {"nonce": 1, "device_confirm": ""}},
                },
            ),
            TapoKasaAuthError,
            -40413,
        ),
        ((200, {"error_code": -1501}), TapoKasaAuthError, -1501),
        ((200, {"error_code": 9999}), TapoKasaRetryableError, 9999),
        ((200, {"error_code": -1}), TapoKasaRetryableError, -1),
        ((200, {"error_code": -40407}), TapoKasaDeviceError, -40407),
        ((200, {"error_code": 0}), TapoKasaResponseError, None),
        ((200, {"result": {}}), TapoKasaResponseError, None),
        ((200, {"error_code": "-40401"}), TapoKasaResponseError, None),
        (
            (200, {"error_code": True, "data": [], "result": []}),
            TapoKasaResponseError,
            None,
        ),
        ((200, b"<html>busy</html>"), TapoKasaResponseError, None),
        ((502, b""), TapoKasaResponseError, None),
        (
            (401, {"error_code": -40401, "result": {"data": {"code": -40411}}}),
            TapoKasaAuthError,
            -40411,
        ),
        (ClientConnectionError(), TapoKasaConnectionError, None),
    ],
)
async def test_first_reply_failures(
    session: ClientSession,
    wire: PassthroughWire,
    reply: WireReply,
    error: type[TapoKasaError],
    code: int | None,
) -> None:
    """Test how the first reply of a login is classified when it lets nobody in.

    After refused credentials, the transport sends no other login; any other
    failure leaves the next attempt free to log in.
    """
    wire.fail_login(reply)
    transport = make_transport(session, wire)

    with pytest.raises(TapoKasaError) as raised:
        await transport.async_send(REQUEST)

    assert type(raised.value) is error
    assert getattr(raised.value, "code", None) == code
    assert getattr(raised.value, "method", "login") == "login"
    assert len(wire.logins) == 1
    assert not wire.requests

    if error is TapoKasaAuthError:
        with pytest.raises(TapoKasaAuthError) as raised:
            await transport.async_send(REQUEST)
        assert (raised.value.code, raised.value.method) == (code, "login")
        assert len(wire.logins) == 1
    else:
        assert await transport.async_send(REQUEST) == ANSWER


@pytest.mark.parametrize(
    ("reply", "error", "code"),
    [
        (
            (200, {"error_code": 0, "result": {"stok": "", "start_seq": 1}}),
            TapoKasaResponseError,
            None,
        ),
        (
            (200, {"error_code": 0, "result": {"stok": 7, "start_seq": 1}}),
            TapoKasaResponseError,
            None,
        ),
        (
            (200, {"error_code": 0, "result": {"stok": "0a"}}),
            TapoKasaResponseError,
            None,
        ),
        (
            (200, {"error_code": 0, "result": {"stok": "0a", "start_seq": True}}),
            TapoKasaResponseError,
            None,
        ),
        (
            (200, {"error_code": 0, "result": {"stok": "0a", "start_seq": "100"}}),
            TapoKasaResponseError,
            None,
        ),
        ((200, {"error_code": -40421}), TapoKasaRetryableError, -40421),
        ((200, {"error_code": 1111}), TapoKasaAuthError, 1111),
        ((200, {"error_code": -40406}), TapoKasaDeviceError, -40406),
        ((500, b"not json"), TapoKasaResponseError, None),
    ],
)
async def test_digest_reply_failures(
    session: ClientSession,
    wire: PassthroughWire,
    reply: WireReply,
    error: type[TapoKasaError],
    code: int | None,
) -> None:
    """Test how the reply to the digest is classified when it opens no session."""
    wire.fail_login(None, reply)
    transport = make_transport(session, wire)

    with pytest.raises(TapoKasaError) as raised:
        await transport.async_send(REQUEST)

    assert type(raised.value) is error
    assert getattr(raised.value, "code", None) == code
    assert len(wire.logins) == 2
    assert not wire.requests
    assert transport._channel is None
    assert transport.media_hash is None


@pytest.mark.parametrize("secure", [True, False], ids=["secure", "old"])
async def test_other_account_group(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, secure: bool
) -> None:
    """Test that a session without control over the device is refused."""
    wire = PassthroughWire(aioclient_mock, secure=secure)
    wire.user_group = "third_account"
    transport = make_transport(session, wire)

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(REQUEST)

    assert type(raised.value) is TapoKasaAuthError
    assert (raised.value.code, raised.value.method) == (0, "login")
    assert not wire.requests
    assert transport.media_hash is None


@pytest.mark.parametrize("secure", [True, False], ids=["secure", "old"])
async def test_group_left_out(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    secure: bool,
) -> None:
    """Test that a login reply naming no group opens the session."""
    wire = PassthroughWire(aioclient_mock, device, secure=secure)
    wire.user_group = None

    assert await make_transport(session, wire).async_send(REQUEST) == ANSWER


async def test_login_reply_without_code(
    session: ClientSession, wire: PassthroughWire
) -> None:
    """Test that a reply granting a session without any code is a success."""
    wire.fail_login(None, (200, {"result": {"stok": "0a", "start_seq": 5}}))
    transport = make_transport(session, wire)

    with pytest.raises(TapoKasaRetryableError):
        await transport.async_send(REQUEST)

    (request,) = wire.requests
    assert (request.stok, request.seq) == ("0a", "5")


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, TapoKasaSessionLostError), (500, TapoKasaRetryableError)],
)
async def test_lost_by_status(
    session: ClientSession,
    wire: PassthroughWire,
    status: int,
    error: type[TapoKasaRetryableError],
) -> None:
    """Test that the statuses of a dropped session forget it and can be retried.

    The expired status comes before the device opens the request, the server
    error may come after it ran the request.
    """
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    wire.fail((status, {"error_code": 0, "result": LED_RESULT}))

    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport.async_send(REQUEST)

    assert type(raised.value) is error
    assert (raised.value.code, raised.value.method) == (0, "getLedStatus")
    assert transport._channel is None
    assert transport.media_hash == wire.hashed

    assert await transport.async_send(REQUEST) == ANSWER
    assert wire.granted == 2
    assert [request.seq for request in wire.requests] == ["100", "101", "100"]


async def test_displaced_session(session: ClientSession, wire: PassthroughWire) -> None:
    """Test a session displaced by another login: HTTP 500 and unreadable answer."""
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    wire.displace()

    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport.async_send(REQUEST)

    assert type(raised.value) is TapoKasaRetryableError
    assert raised.value.code == 0
    assert wire.requests[-1].stok == f"{1:032x}"
    assert len(wire.device.wire) == 1

    assert await transport.async_send(REQUEST) == ANSWER
    assert wire.requests[-1].stok == f"{2:032x}"


async def test_expired_session(session: ClientSession, wire: PassthroughWire) -> None:
    """Test that a token the device forgot is reported with its code, then renewed."""
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    wire.expire()

    with pytest.raises(TapoKasaSessionLostError) as raised:
        await transport.async_send(BATCH)

    assert (raised.value.code, raised.value.method) == (-40401, "multipleRequest")
    assert str(raised.value) == "multipleRequest failed with code -40401"
    assert transport._channel is None

    assert await transport.async_send(BATCH) == loads(MODEL_ANSWER)
    assert len(wire.logins) == 4


@pytest.mark.parametrize(
    ("secure", "reply", "resent"),
    [
        (True, (401, {"error_code": 0}), True),
        (True, (200, {"error_code": 9999}), True),
        (True, (200, {"error_code": -1}), True),
        (False, (200, {"error_code": -40401}), True),
        (False, (200, {"error_code": -1}), False),
        (False, (200, {"error_code": 9999}), False),
        (True, (500, {"error_code": 0}), False),
        (True, (200, {"error_code": 0, "result": {"response": "AAAA"}}), False),
        (True, TimeoutError(), False),
        (True, ClientConnectionError(), False),
    ],
    ids=[
        "expired_status",
        "envelope_code",
        "envelope_code_of_a_method",
        "expired_code_in_clear",
        "code_in_clear",
        "other_code_in_clear",
        "server_error",
        "unreadable_answer",
        "timeout",
        "broken_connection",
    ],
)
async def test_write_sent_again_once_when_the_device_ran_nothing(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    secure: bool,
    reply: WireReply,
    resent: bool,
) -> None:
    """Test that a write is sent again on a new session only when it did not run.

    The expired status, a session code at the top of an encrypted envelope
    and the code of an expired session come before the device opens the
    request: the write goes again once, on a new session. Any other
    failure may come after the device ran it, and ends the write.
    """
    device = FakeDevice(responses={"getLedStatus": LED_RESULT, "setLedStatus": 0})
    wire = PassthroughWire(aioclient_mock, device, secure=secure)
    protocol = TapoKasaProtocol(
        make_transport(session, wire),
        TapoKasaDialect.CAMERA,
        pause=(pause := AsyncMock()),
    )
    await protocol.async_call("getLedStatus", LED_PARAMS)
    wire.fail(reply)
    write = protocol.async_call(
        "setLedStatus", {"led": {"enabled": "off"}}, priority=TapoKasaPriority.WRITE
    )

    if resent:
        assert await write == {}
        pause.assert_awaited_once_with(RETRY_PAUSE)
    else:
        with pytest.raises(TapoKasaError):
            await write
        pause.assert_not_awaited()
    assert len(device.requests("setLedStatus")) == resent


@pytest.mark.parametrize("code", [-40401, -40413, -1, 9999, 1112, 1002, -40421])
@pytest.mark.parametrize("secure", [True, False], ids=["secure", "old"])
async def test_lost_by_code(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    secure: bool,
    code: int,
) -> None:
    """Test every code that can only mean a lost session, in both kinds of session.

    At the top of an encrypted envelope the code comes before the device
    opens the request; in a clear session it is the answer of the request
    itself, which only the code of an expired session tells unrun.
    """
    wire = PassthroughWire(aioclient_mock, device, secure=secure)
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    wire.fail((200, {"error_code": code, "msg": "synthetic"}))

    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport.async_send(REQUEST)

    assert type(raised.value) is (
        TapoKasaSessionLostError if secure or code == -40401 else TapoKasaRetryableError
    )
    assert (raised.value.code, raised.value.method) == (code, "getLedStatus")
    assert transport._channel is None
    assert await transport.async_send(REQUEST) == ANSWER
    assert wire.granted == 2


@pytest.mark.parametrize(
    "reply",
    [
        {"error_code": -40210},
        {"error_code": -1001},
        {"error_code": -40106},
        {"error_code": -1501},
        {"error_code": "-40401"},
        {"error_code": [-40401]},
        {"error_code": True},
        {"result": {"response": 12}, "error_code": 0},
        {"result": [], "error_code": 0},
        {},
    ],
)
async def test_clear_replies_left_to_caller(
    session: ClientSession, wire: PassthroughWire, reply: JsonObject
) -> None:
    """Test that a clear reply that tells no lost session is returned untouched."""
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    wire.fail((200, reply), (403, reply))

    assert await transport.async_send(REQUEST) == reply
    assert await transport.async_send(REQUEST) == reply

    assert transport._channel is not None
    assert wire.granted == 1
    assert [request.seq for request in wire.requests] == ["100", "101", "102"]


@pytest.mark.parametrize("mode", [WireMode.SEALED, WireMode.CLEAR, WireMode.INLINE])
async def test_answer_modes(
    session: ClientSession, wire: PassthroughWire, mode: WireMode
) -> None:
    """Test the three ways a device hands back a readable answer."""
    wire.mode = mode
    transport = make_transport(session, wire)

    assert await transport.async_send(REQUEST) == ANSWER
    assert await transport.async_send(BATCH) == loads(MODEL_ANSWER)

    assert (b'"response"' in wire.replies[0]) is (mode is not WireMode.CLEAR)
    assert (b"getDeviceInfo" in wire.replies[1]) is (mode is not WireMode.SEALED)
    assert wire.granted == 1


async def test_undecryptable_answer(
    session: ClientSession, wire: PassthroughWire
) -> None:
    """Test that an answer the session keys cannot read forgets the session."""
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    wire.mode = WireMode.GARBLED

    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport.async_send(REQUEST)

    assert type(raised.value) is TapoKasaRetryableError
    assert (raised.value.code, raised.value.method) == (0, "getLedStatus")
    assert transport._channel is None

    wire.mode = WireMode.SEALED
    assert await transport.async_send(REQUEST) == ANSWER
    assert wire.granted == 2


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[1]",
        "not base64 at all",
        "AAAA",
        "A" * 24,
        "[" * 200000,
        '"text"',
    ],
)
async def test_unreadable_envelope(
    session: ClientSession, wire: PassthroughWire, text: str
) -> None:
    """Test envelopes that hold neither an encrypted nor a clear JSON object."""
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    wire.fail((200, {"result": {"response": text}, "error_code": 0}))

    with pytest.raises(TapoKasaRetryableError) as raised:
        await transport.async_send(REQUEST)

    assert raised.value.code == 0
    assert transport._channel is None


@pytest.mark.parametrize("data", [b"[1]", b'"text"', b"\xff\xfe\xfd", b"{"])
async def test_encrypted_but_not_an_object(
    session: ClientSession, wire: PassthroughWire, data: bytes
) -> None:
    """Test an answer that decrypts to something else than a JSON object."""
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    wire.fail((200, wire.sealed(data)))

    with pytest.raises(TapoKasaRetryableError):
        await transport.async_send(REQUEST)

    assert transport._channel is None


@pytest.mark.parametrize("body", [b"", b"<html></html>", b"[]", b"null"])
async def test_reply_not_json(
    session: ClientSession, wire: PassthroughWire, body: bytes
) -> None:
    """Test that a reply which is not a JSON object cannot be used."""
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    wire.fail((200, body))

    with pytest.raises(TapoKasaResponseError):
        await transport.async_send(REQUEST)


async def test_connection_failure_keeps_session(
    session: ClientSession, wire: PassthroughWire
) -> None:
    """Test that a broken exchange uses up its number and leaves the session."""
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    wire.fail(ClientConnectionError())

    with pytest.raises(TapoKasaConnectionError):
        await transport.async_send(REQUEST)

    assert await transport.async_send(REQUEST) == ANSWER
    assert wire.granted == 1
    assert [request.seq for request in wire.requests] == ["100", "101", "102"]


async def test_reset_and_close(session: ClientSession, wire: PassthroughWire) -> None:
    """Test that forgetting the session sends nothing and keeps the hash form."""
    transport = make_transport(session, wire)
    await transport.async_send(REQUEST)
    traffic = (len(wire.logins), len(wire.requests))

    transport.reset()
    transport.reset()
    await transport.async_close()

    assert (len(wire.logins), len(wire.requests)) == traffic
    assert transport._channel is None
    assert transport.media_hash == wire.hashed
    assert not session.closed

    assert await transport.async_send(REQUEST) == ANSWER
    assert wire.granted == 2


@pytest.mark.parametrize(
    ("form", "secure"),
    [(sha256_hex, True), (md5_hex, True), (md5_hex, False)],
    ids=["sha256", "md5", "old"],
)
async def test_media_hash(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    form: Any,
    secure: bool,
) -> None:
    """Test that the hash form the device accepted is exposed in upper case."""
    wire = PassthroughWire(aioclient_mock, device, password_form=form, secure=secure)
    transport = make_transport(session, wire)

    assert transport.media_hash is None
    await transport.async_send(REQUEST)

    assert transport.media_hash == form(PASSWORD, upper=True)


@pytest.mark.parametrize("secure", [True, False], ids=["secure", "old"])
async def test_nothing_secret_logged(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
    secure: bool,
) -> None:
    """Test that the records of a session name neither secrets nor tokens."""
    caplog.set_level(logging.DEBUG, logger="custom_components.tapo_kasa")
    wire = PassthroughWire(aioclient_mock, device, secure=secure)
    transport = make_transport(session, wire)

    await transport.async_send(REQUEST)
    wire.expire()
    with pytest.raises(TapoKasaRetryableError):
        await transport.async_send(REQUEST)

    assert (
        "custom_components.tapo_kasa.client.passthrough",
        logging.DEBUG,
        f"Session opened, {'encrypted' if secure else 'not encrypted'}",
    ) in caplog.record_tuples
    assert not any(
        secret in caplog.text
        for secret in (
            PASSWORD,
            USERNAME,
            wire.hashed,
            md5_hex(PASSWORD, upper=True),
            wire.nonce,
            wire.logins[0]["cnonce"],
            wire.requests[0].stok,
            str(wire.requests[0].tag),
        )
    )


@pytest.mark.parametrize(
    ("secure", "shown"),
    [(True, "_Channel(cipher=_Cipher())"), (False, "_Channel(cipher=None)")],
    ids=["secure", "old"],
)
async def test_session_is_represented_without_its_secrets(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    secure: bool,
    shown: str,
) -> None:
    """Test that the token and the keys of a session stay out of its repr."""
    transport = make_transport(
        session, PassthroughWire(aioclient_mock, device, secure=secure)
    )

    await transport.async_send(REQUEST)

    assert repr(transport._channel) == shown


async def test_under_the_request_layer(
    session: ClientSession, wire: PassthroughWire
) -> None:
    """Test that the request layer renews a lost session and spares a kept one."""
    pauses: list[float] = []

    async def pause(seconds: float) -> None:
        """Record the pause instead of waiting."""
        pauses.append(seconds)

    transport = make_transport(session, wire)
    protocol = TapoKasaProtocol(transport, TapoKasaDialect.CAMERA, pause=pause)

    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    wire.expire()
    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    assert (wire.granted, len(pauses)) == (2, 1)

    wire.mode = WireMode.CLEAR
    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call("getPresetConfig")

    assert type(raised.value) is TapoKasaMethodError
    assert (raised.value.code, raised.value.method) == (-40106, "getPresetConfig")
    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    assert wire.granted == 2
    await protocol.async_close()
    assert transport._channel is None
