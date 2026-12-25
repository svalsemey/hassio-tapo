"""Tests for the KLAP transport of the Tapo / Kasa client.

The transport always runs for real, on a session whose requests are answered
by KlapWire, the device side of the protocol. Known answers computed apart
from both sides pin the formulas of the two login versions, first on the
helpers of the transport, then byte for byte on what travels.
"""

import asyncio
from collections.abc import Callable, Generator
from dataclasses import replace
import logging
from typing import Final, NamedTuple
from unittest.mock import AsyncMock, patch

from aiohttp import ClientConnectionError, ClientSession
from custom_components.tapo_kasa.client import klap
from custom_components.tapo_kasa.client.const import CONNECTION_PAUSE, RETRY_PAUSE
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaCompatibilityError,
    TapoKasaConnectionError,
    TapoKasaError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.http import TapoKasaHttpResponse, async_post
from custom_components.tapo_kasa.client.klap import TapoKasaKlapTransport
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaPriority,
    TapoKasaRequest,
)
from custom_components.tapo_kasa.client.protocol import TapoKasaProtocol
from custom_components.tapo_kasa.client.transport import create_transport
from hypothesis import example, given, strategies as st
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from .fake_device import FakeDevice
from .wire_klap import (
    HANDSHAKE1,
    HANDSHAKE2,
    HTML_PAGE,
    REQUEST,
    KlapDeviceSession,
    KlapFault,
    KlapForged,
    KlapWire,
    auth_hash,
)

# Content type every exchange must carry.
BINARY: Final = "application/octet-stream"

# Exchanges of a handshake, and of a first request with its handshake.
HANDSHAKE: Final = [HANDSHAKE1, HANDSHAKE2]
OPENING: Final = [*HANDSHAKE, REQUEST]

# Address of the simulated device and the account it is bound to.
BASE: Final = "http://192.0.2.20"
CONNECTION: Final = TapoKasaConnection(
    host="192.0.2.20",
    port=80,
    encryption=TapoKasaEncryption.KLAP,
    dialect=TapoKasaDialect.SMART,
    https=False,
)
CREDENTIALS: Final = TapoKasaCredentials(
    username="owner@example.test", password="synthetic-password"
)

# Request and answer exchanged in most tests, the answer as the device model
# builds it for the response table of the device fixture.
INFO: Final = {"method": "get_device_info"}
INFO_ANSWER: Final = {"error_code": 0, "result": {"model": "D100C"}}

# Inputs of the known answers: account, client seed and device seed.
VECTOR_CREDENTIALS: Final = TapoKasaCredentials(
    username="alice@example.com", password="correct horse battery staple"
)
CLIENT_SEED: Final = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
DEVICE_SEED: Final = bytes.fromhex("f0e1d2c3b4a5968778695a4b3c2d1e0f")


class Vector(NamedTuple):
    """Known answers of one login version for the inputs above.

    The bodies are those of the first request, which carries INFO, and of
    its answer, which carries INFO_ANSWER.
    """

    version: int
    auth: str
    device_proof: str
    client_proof: str
    key: str
    iv_prefix: str
    start: int
    signing_prefix: str
    request_body: str
    answer_body: str


VECTORS: Final = (
    Vector(
        version=1,
        auth="cc321ece547df16616cfe91b4cc44a88",
        device_proof="10a0c8f63e8af29ac31c64827871d8464aacca61b1055b7fefc7770e23344c42",
        client_proof="e2ad85b4219021810fee80cd165ab88c66960c23c9a909fb3ef75533572f2e50",
        key="fe16853cb6979a60d272291762edb432",
        iv_prefix="c8ab13a776f13aa60f340b17",
        start=271635494,
        signing_prefix="796d223e466b7441fc3c0dde551e4194d108182b86c0fe61a192708c",
        request_body=(
            "f70927982a5ade23d3a09f5b6dd25ac672184817e45ecc4cdcd0aab3d86fda38"
            "f9cdf79f80d5c597677099934a34378929689629dc198cacdfbeffef13f5a64e"
        ),
        answer_body=(
            "360dd3a545d507415ef992a3d1d4855d8310faf4ac93eaaaf84f1e45b3b0a4c6"
            "9d69e3f30b249ddc3f772ac312b73c3255cfd579b2f4fe51c8c7e9d794bc9192"
            "29945b72294b50f3b498dafda843c3a5"
        ),
    ),
    Vector(
        version=2,
        auth="f51ae4710e6ef35dcf47ba0848742ad524f1422a26f96325bbe6fa661a045d71",
        device_proof="342036b9a71dfb16d060b49c54e77e3eac7ddd53f08410712c1e1cdbb15f61f6",
        client_proof="e94d1437a8723394ad7f9eb3df71b6eb28fa6fe426338c9a01879a0982c8565f",
        key="76148bd4a0787452b1a7c796e37d51df",
        iv_prefix="19b326baa4da1bf74990283a",
        start=-692953614,
        signing_prefix="063dbd96b600f171a3a46b13a9ac5bb9b418e9a197caca0ba56d8cbd",
        request_body=(
            "46790c5ea27a37f4c8ff77f5b5bdea10449d7b738bd25faf33a2e18a3d2b2203"
            "cccc56bdcbe015bc2ce28a5af4227e8a020c47e9b24eec004226ad8aa7c0a474"
        ),
        answer_body=(
            "b765e841837af602ad8b2eff9f8453ce908197cf89ca35aecf96013954c4abe2"
            "ce78ceeef30d7fbde7141747fa91f69d6f1ea415205e41dce0a28363fe57412f"
            "7ae2473639bee73a7ab6274d95b1862d"
        ),
    ),
)

# Accounts checked for a user name typed with a leading blank and capitals,
# in order, each with the hash a device of version 1 and of version 2 holds.
# The hashes of the first two are those of other tests or of no known answer.
TYPED_CREDENTIALS: Final = TapoKasaCredentials(
    username=" Alice@Example.com", password=VECTOR_CREDENTIALS.password
)
CANDIDATES: Final = (
    ((" Alice@Example.com", VECTOR_CREDENTIALS.password), None, None),
    (
        ("alice@example.com", VECTOR_CREDENTIALS.password),
        VECTORS[0].auth,
        VECTORS[1].auth,
    ),
    (
        (" Alice@Example.com", "kasaSetup"),
        "4c7ede2f20c7cbdf9b3d628f83115715",
        "b17ef9dae48b0035780f0c725b568dccfd80aa365163181be7019fdd48d8ee7e",
    ),
    (
        ("alice@example.com", "kasaSetup"),
        "15ad911ffd31c0bd5f81c8c336fe3abd",
        "92aa8bb511becffc610417a20ce72b79227e16d28f238a5736441a480ec4677c",
    ),
    (
        ("kasa@tp-link.net", "kasaSetup"),
        "74b751bdd208bc155ae2a6d4167cc44d",
        "49fc4839a2733ffbf464337648f65dc411778d4c03ec82c5e4cccc682163fa64",
    ),
    (
        ("admin", "21232f297a57a5a743894a0e4a801fc3"),
        "1a96f0ae7f6afebd5581d4b3bbc779c6",
        "38a683df4da56f99ad4dc5d1bf1d034073874bfa3111a2496db63cb4aff921d6",
    ),
    (
        ("test@tp-link.net", "test"),
        "a7317ea07dd83e3393fb702d9bf309a7",
        "7d5ae9ac18f5bb37843a4577867dd4348d8dff26c4b261ebff1b74d88adc063b",
    ),
    (
        ("admin", "admin"),
        "8a8a1be8f0812b28de1e5f93e56b1ab2",
        "0582c1b461af01ecc2529c83601a6782bc265d07b8b6a82ab5bf17659203642c",
    ),
    (
        ("admin", "TPL075526460603"),
        "09d5fb8956c706a5670dee59c089fb2f",
        "0bbc86e253d6ec408779409e61556a363e3d36c1ab8ecd30d1a5513fc8e363da",
    ),
    (
        ("", ""),
        "5873dd45edd01f09c1ef2e7819369e8e",
        "b8628ab91c74f531603f6d5b45e730e54c123a7247b8978272c03f1e13560cea",
    ),
)

# Accounts built into the firmware, in the order they are checked.
BUILTIN: Final = tuple(account for account, _, _ in CANDIDATES[4:])


class Clock:
    """Monotonic clock the tests move by hand."""

    now = 5000.0

    def __call__(self) -> float:
        """Return the current reading."""
        return self.now


@pytest.fixture
def clock() -> Generator[Clock]:
    """Replace the clock of the transport by one the test controls."""
    with patch.object(klap, "monotonic", Clock()) as patched:
        yield patched


@pytest.fixture
def fixed_seed() -> Generator[None]:
    """Make the transport draw the client seed of the known answers."""
    with patch.object(klap, "token_bytes", return_value=CLIENT_SEED):
        yield


@pytest.fixture
def device() -> FakeDevice:
    """Return a chime that knows a few methods."""
    return FakeDevice(
        TapoKasaDialect.SMART,
        {
            "get_device_info": {"model": "D100C"},
            "get_pair_list": {"mac_list": ["02:00:00:00:00:01"]},
            "set_led_off": 0,
        },
    )


@pytest.fixture
def wire(aioclient_mock: AiohttpClientMocker, device: FakeDevice) -> KlapWire:
    """Return the KLAP endpoints of the chime, bound to the configured account."""
    return KlapWire(aioclient_mock, device, CREDENTIALS)


@pytest.fixture
def transport(session: ClientSession) -> TapoKasaKlapTransport:
    """Return a transport for the chime, with the configured account."""
    return TapoKasaKlapTransport(session, CONNECTION, CREDENTIALS)


def vector_wire(
    aioclient_mock: AiohttpClientMocker, device: FakeDevice, vector: Vector
) -> KlapWire:
    """Return the endpoints of a device that reproduces the known answers."""
    return KlapWire(
        aioclient_mock,
        device,
        VECTOR_CREDENTIALS,
        version=vector.version,
        seed=DEVICE_SEED,
    )


@pytest.mark.parametrize("vector", VECTORS, ids=("version_1", "version_2"))
def test_known_answers_formulas(vector: Vector) -> None:
    """Test the hash, the proofs, the session material and the cipher."""
    auth = klap._auth_hash(
        vector.version, VECTOR_CREDENTIALS.username, VECTOR_CREDENTIALS.password
    )
    session = klap._KlapSession.derive(CLIENT_SEED, DEVICE_SEED, auth, {})

    assert auth.hex() == vector.auth
    assert (
        klap._proof(vector.version, CLIENT_SEED, DEVICE_SEED, auth).hex()
        == vector.device_proof
    )
    assert (
        klap._proof(vector.version, DEVICE_SEED, CLIENT_SEED, auth).hex()
        == vector.client_proof
    )
    assert session.key.hex() == vector.key
    assert session.iv_prefix.hex() == vector.iv_prefix
    assert session.signing_prefix.hex() == vector.signing_prefix
    sequence, following = next(session.sequence), next(session.sequence)
    assert (sequence, following) == (vector.start + 1, vector.start + 2)
    assert session.seal(sequence, INFO).hex() == vector.request_body
    assert (
        session.open(
            sequence,
            TapoKasaHttpResponse(
                status=200, body=bytes.fromhex(vector.answer_body), cookies={}
            ),
        )
        == INFO_ANSWER
    )


@pytest.mark.usefixtures("fixed_seed")
@pytest.mark.parametrize("vector", VECTORS, ids=("version_1", "version_2"))
async def test_known_answers_on_the_wire(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    vector: Vector,
) -> None:
    """Test that both sides exchange exactly the bytes of the known answers."""
    wire = vector_wire(aioclient_mock, device, vector)
    transport = TapoKasaKlapTransport(
        session, replace(CONNECTION, login_version=vector.version), VECTOR_CREDENTIALS
    )

    assert await transport.async_send(INFO) == INFO_ANSWER

    first, second, request = wire.exchanges
    assert first.body == CLIENT_SEED
    assert first.answer.hex() == DEVICE_SEED.hex() + vector.device_proof
    assert second.body.hex() == vector.client_proof
    assert request.url.path_qs == f"/app/request?seq={vector.start + 1}"
    assert request.body.hex() == vector.request_body
    assert request.answer.hex() == vector.answer_body
    assert device.wire == [INFO]


def test_candidate_accounts() -> None:
    """Test the accounts checked for a user name that needs trimming, and their hashes."""
    accounts = klap._accounts(TYPED_CREDENTIALS)

    assert accounts == tuple(account for account, _, _ in CANDIDATES)
    assert [
        (klap._auth_hash(1, *account).hex(), klap._auth_hash(2, *account).hex())
        for account in accounts[1:]
    ] == [(first, second) for _, first, second in CANDIDATES[1:]]


@pytest.mark.parametrize(
    ("credentials", "expected"),
    [
        (
            CREDENTIALS,
            (
                ("owner@example.test", "synthetic-password"),
                ("owner@example.test", "kasaSetup"),
                *BUILTIN,
            ),
        ),
        (TapoKasaCredentials(username="", password=""), (("", ""), *BUILTIN[:-1])),
        (
            TapoKasaCredentials(username="", password="synthetic-password"),
            (("", "synthetic-password"), *BUILTIN),
        ),
        (
            TapoKasaCredentials(username="  ", password="synthetic-password"),
            (
                ("  ", "synthetic-password"),
                ("", "synthetic-password"),
                ("  ", "kasaSetup"),
                ("", "kasaSetup"),
                *BUILTIN,
            ),
        ),
        (
            TapoKasaCredentials(username="kasa@tp-link.net", password="kasaSetup"),
            BUILTIN,
        ),
        (
            TapoKasaCredentials(username="admin", password="admin"),
            (
                ("admin", "admin"),
                ("admin", "kasaSetup"),
                *(account for account in BUILTIN if account != ("admin", "admin")),
            ),
        ),
    ],
    ids=("plain", "blank", "no_name", "blank_name", "setup_account", "built_in"),
)
def test_candidate_accounts_without_duplicates(
    credentials: TapoKasaCredentials, expected: tuple[tuple[str, str], ...]
) -> None:
    """Test that each account is checked once, at its first place in the order."""
    assert klap._accounts(credentials) == expected


async def test_session_is_opened_once(
    wire: KlapWire, transport: TapoKasaKlapTransport, device: FakeDevice
) -> None:
    """Test the lazy handshake, the cookie, the headers and the counter."""
    assert not wire.exchanges
    assert transport.media_hash is None

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert await transport.async_send(
        {"method": "set_led_off", "params": {"led_off": 1}}
    ) == {"error_code": 0}
    assert await transport.async_send({"method": "play_alarm"}) == {"error_code": -1002}

    assert wire.names() == [*OPENING, REQUEST, REQUEST]
    first, second, *requests = wire.exchanges
    assert first.cookie is None
    assert len(first.body) == 16
    assert (cookie := second.cookie) is not None
    assert cookie.startswith("TP_SESSIONID=")
    assert ";" not in cookie
    assert "TIMEOUT" not in cookie
    assert len(second.body) == 32
    assert [exchange.cookie for exchange in requests] == [cookie] * 3
    assert {exchange.content_type for exchange in wire.exchanges} == {BINARY}
    assert (start := requests[0].sequence) is not None
    assert [exchange.sequence for exchange in requests] == [
        start,
        start + 1,
        start + 2,
    ]
    assert [call.method for call in device.calls] == [
        "get_device_info",
        "set_led_off",
        "play_alarm",
    ]
    assert transport.media_hash is None


async def test_seeds_are_random(
    wire: KlapWire, transport: TapoKasaKlapTransport
) -> None:
    """Test that every handshake draws a new client seed."""
    await transport.async_send(INFO)
    transport.reset()
    await transport.async_send(INFO)

    assert wire.names() == OPENING * 2
    assert wire.exchanges[0].body != wire.exchanges[3].body
    assert wire.exchanges[1].cookie != wire.exchanges[4].cookie
    assert wire.exchanges[3].cookie is None


@pytest.mark.parametrize(
    ("connection", "base"),
    [
        (CONNECTION, "http://192.0.2.20"),
        (replace(CONNECTION, port=8080), "http://192.0.2.20:8080"),
        (
            replace(CONNECTION, host="192.0.2.21", port=4433, https=True),
            "https://192.0.2.21:4433",
        ),
        (replace(CONNECTION, host="2001:db8::20"), "http://[2001:db8::20]"),
        (replace(CONNECTION, host="chime.test"), "http://chime.test"),
    ],
    ids=("default_port", "other_port", "https", "ipv6", "host_name"),
)
async def test_addresses(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    connection: TapoKasaConnection,
    base: str,
) -> None:
    """Test the address of the three exchanges for each form of connection."""
    wire = KlapWire(aioclient_mock, device, CREDENTIALS, base=base)

    await TapoKasaKlapTransport(session, connection, CREDENTIALS).async_send(INFO)

    assert [str(exchange.url) for exchange in wire.exchanges] == [
        f"{base}/app/handshake1",
        f"{base}/app/handshake2",
        f"{base}/app/request?seq={wire.exchanges[2].sequence}",
    ]


@pytest.mark.parametrize(
    ("device_version", "login_version"),
    [(1, None), (2, None), (1, 1), (1, 0), (2, 2), (2, 3)],
)
async def test_login_version(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    device_version: int,
    login_version: int | None,
) -> None:
    """Test that a device is reached under the announced version, or under none."""
    wire = KlapWire(aioclient_mock, device, CREDENTIALS, version=device_version)
    transport = TapoKasaKlapTransport(
        session, replace(CONNECTION, login_version=login_version), CREDENTIALS
    )

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == OPENING


@pytest.mark.parametrize(("device_version", "login_version"), [(1, 2), (2, 1)])
async def test_login_version_mismatch(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    device_version: int,
    login_version: int,
) -> None:
    """Test that only the announced version is checked against the proof."""
    wire = KlapWire(aioclient_mock, device, CREDENTIALS, version=device_version)
    transport = TapoKasaKlapTransport(
        session, replace(CONNECTION, login_version=login_version), CREDENTIALS
    )

    with pytest.raises(TapoKasaAuthError):
        await transport.async_send(INFO)

    assert wire.names() == [HANDSHAKE1]


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize(
    "account", [account for account, _, _ in CANDIDATES[1:]], ids=str
)
async def test_fallback_accounts(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    account: tuple[str, str],
    version: int,
) -> None:
    """Test that a device bound to any account of the list is reached."""
    wire = KlapWire(
        aioclient_mock,
        device,
        TapoKasaCredentials(username=account[0], password=account[1]),
        version=version,
    )
    transport = TapoKasaKlapTransport(session, CONNECTION, TYPED_CREDENTIALS)

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == OPENING


async def test_account_changes_between_handshakes(
    wire: KlapWire, transport: TapoKasaKlapTransport
) -> None:
    """Test a device that answers with a built-in account, then with its owner's."""
    wire.credentials = TapoKasaCredentials(
        username="kasa@tp-link.net", password="kasaSetup"
    )
    assert await transport.async_send(INFO) == INFO_ANSWER

    wire.credentials = CREDENTIALS
    transport.reset()
    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == OPENING * 2


async def test_wrong_credentials(
    session: ClientSession, wire: KlapWire, transport: TapoKasaKlapTransport
) -> None:
    """Test that a proof no account explains is an authentication failure.

    No other handshake goes out on the transport, even once the device is
    bound to the configured account again: only a transport with new
    credentials, which the integration builds after a reauthentication,
    sends one.
    """
    wire.credentials = replace(CREDENTIALS, password="another-password")

    with pytest.raises(TapoKasaAuthError) as raised:
        await transport.async_send(INFO)

    assert type(raised.value) is TapoKasaAuthError
    assert raised.value.code == 0
    assert str(raised.value) == "Credentials refused by the device"
    assert wire.names() == [HANDSHAKE1]

    wire.credentials = CREDENTIALS
    for _ in range(3):
        with pytest.raises(TapoKasaAuthError):
            await transport.async_send(INFO)
    assert wire.names() == [HANDSHAKE1]

    assert (
        await TapoKasaKlapTransport(session, CONNECTION, CREDENTIALS).async_send(INFO)
        == INFO_ANSWER
    )
    assert wire.names() == [HANDSHAKE1, *OPENING]


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        (400, TapoKasaResponseError),
        (401, TapoKasaResponseError),
        (404, TapoKasaResponseError),
        (500, TapoKasaConnectionError),
        (502, TapoKasaConnectionError),
        (503, TapoKasaConnectionError),
        (403, TapoKasaCompatibilityError),
        (b"200 OK", TapoKasaUnsupportedError),
        (b"", TapoKasaUnsupportedError),
        (bytes(47), TapoKasaUnsupportedError),
        (bytes(49), TapoKasaUnsupportedError),
        (HTML_PAGE, TapoKasaUnsupportedError),
    ],
    ids=str,
)
async def test_handshake1_unexpected_answer(
    wire: KlapWire,
    transport: TapoKasaKlapTransport,
    fault: KlapFault,
    error: type[TapoKasaError],
) -> None:
    """Test that a first answer of another status or size is not about the account.

    The forbidden status tells the third-party compatibility is off, a
    server error that the device is too busy to open a session, and a
    success with anything but a seed and a proof that the device moved to
    the SPAKE2+ login.
    """
    wire.fail(HANDSHAKE1, fault)

    with pytest.raises(TapoKasaError) as raised:
        await transport.async_send(INFO)

    assert type(raised.value) is error
    assert getattr(raised.value, "scheme", TapoKasaEncryption.TPAP) is (
        TapoKasaEncryption.TPAP
    )
    assert wire.names() == [HANDSHAKE1]
    assert transport._klap is None

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [HANDSHAKE1, *OPENING]


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, TapoKasaResponseError),
        (404, TapoKasaResponseError),
        (500, TapoKasaConnectionError),
        (503, TapoKasaConnectionError),
        (403, TapoKasaCompatibilityError),
    ],
)
async def test_handshake2_unexpected_status(
    wire: KlapWire,
    transport: TapoKasaKlapTransport,
    status: int,
    error: type[TapoKasaError],
) -> None:
    """Test that a refused client proof is not about the account and leaves no session.

    A server error is a failure of the connection, as on any other request.
    """
    wire.fail(HANDSHAKE2, status)

    with pytest.raises(TapoKasaError) as raised:
        await transport.async_send(INFO)

    assert type(raised.value) is error
    assert wire.names() == HANDSHAKE
    assert transport._klap is None

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [*HANDSHAKE, *OPENING]


@pytest.mark.parametrize("name", HANDSHAKE)
@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (ClientConnectionError(), TapoKasaConnectionError),
        (TimeoutError(), TapoKasaTimeoutError),
    ],
    ids=("connection", "timeout"),
)
async def test_handshake_exchange_fails(
    wire: KlapWire,
    transport: TapoKasaKlapTransport,
    name: str,
    failure: Exception,
    expected: type[TapoKasaError],
) -> None:
    """Test that a handshake cut short by the connection leaves no session."""
    await transport.async_send(INFO)
    transport._klap = replace(klap_session(transport), expiry=0.0)
    wire.fail(name, failure)

    with pytest.raises(expected):
        await transport.async_send(INFO)

    assert wire.names()[-1] == name
    assert transport._klap is None


def klap_session(transport: TapoKasaKlapTransport) -> klap._KlapSession:
    """Return the session of a transport that has one."""
    assert (session := transport._klap) is not None
    return session


@pytest.mark.parametrize(
    ("timeout", "lifetime"),
    [
        ("86400", 85200),
        ("3600", 2400),
        (" 7200 ", 6000),
        (None, 85200),
        ("", 85200),
        ("soon", 85200),
        ("9" * 5000, 85200),
        ("9" * 400, 85200),
        ("172800", 85200),
    ],
    ids=(
        "day",
        "hour",
        "blanks",
        "absent",
        "empty",
        "text",
        "too_long",
        "beyond_float",
        "two_days",
    ),
)
async def test_session_lifetime(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    clock: Clock,
    timeout: str | None,
    lifetime: int,
) -> None:
    """Test that a session is replaced once its announced lifetime, less a margin, is over."""
    wire = KlapWire(aioclient_mock, device, CREDENTIALS, timeout=timeout)
    transport = TapoKasaKlapTransport(session, CONNECTION, CREDENTIALS)
    await transport.async_send(INFO)

    clock.now += lifetime - 1
    await transport.async_send(INFO)
    assert wire.names() == [*OPENING, REQUEST]

    clock.now += 1
    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [*OPENING, REQUEST, *OPENING]
    assert wire.exchanges[4].cookie is None
    assert wire.exchanges[5].cookie != wire.exchanges[1].cookie
    assert wire.exchanges[6].cookie == wire.exchanges[5].cookie

    clock.now += lifetime - 1
    await transport.async_send(INFO)
    assert wire.names() == [*OPENING, REQUEST, *OPENING, REQUEST]


@pytest.mark.parametrize(
    ("timeout", "renewal"),
    [("2400", 1200), ("1200", 600), ("600", 300), ("0", 85200), ("-5", 85200)],
    ids=("twice_the_margin", "margin", "ten_minutes", "zero", "negative"),
)
async def test_short_session_lifetime(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    clock: Clock,
    timeout: str,
    renewal: float,
) -> None:
    """Test that a short lifetime is halved and an unusable one ignored.

    A session whose announced lifetime is not longer than twice the margin
    serves for half of it rather than being born expired, and a lifetime
    that is not positive gives the default one: neither costs a handshake
    per request.
    """
    wire = KlapWire(aioclient_mock, device, CREDENTIALS, timeout=timeout)
    transport = TapoKasaKlapTransport(session, CONNECTION, CREDENTIALS)

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert klap_session(transport).expiry == clock.now + renewal
    clock.now += renewal - 1
    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [*OPENING, REQUEST]

    clock.now += 1
    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [*OPENING, REQUEST, *OPENING]


async def test_device_without_cookie(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
) -> None:
    """Test that nothing is sent back to a device that hands no session cookie."""
    wire = KlapWire(aioclient_mock, device, CREDENTIALS, cookie=False)
    transport = TapoKasaKlapTransport(session, CONNECTION, CREDENTIALS)

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert await transport.async_send(INFO) == INFO_ANSWER

    assert wire.names() == [*OPENING, REQUEST]
    assert {exchange.cookie for exchange in wire.exchanges} == {None}


def forbid(wire: KlapWire) -> None:
    """Make the device answer its next request with the forbidden status."""
    wire.fail(REQUEST, 403)


@pytest.mark.parametrize("forget", [KlapWire.expire, forbid])
async def test_session_forgotten_by_the_device(
    wire: KlapWire,
    transport: TapoKasaKlapTransport,
    forget: Callable[[KlapWire], None],
) -> None:
    """Test that a forbidden status drops the session the device ran nothing on."""
    await transport.async_send(INFO)
    forget(wire)

    with pytest.raises(TapoKasaSessionLostError) as raised:
        await transport.async_send(INFO)

    assert raised.value.code == 0
    assert transport._klap is None
    assert wire.names() == [*OPENING, REQUEST]
    assert wire.exchanges[-1].status == 403

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [*OPENING, REQUEST, *OPENING]


async def test_request_layer_renews_the_session(
    wire: KlapWire, transport: TapoKasaKlapTransport, device: FakeDevice
) -> None:
    """Test that a query survives a forgotten session through the request layer."""
    protocol = TapoKasaProtocol(
        transport, TapoKasaDialect.SMART, pause=(pause := AsyncMock())
    )
    requests = [
        TapoKasaRequest(method="get_device_info"),
        TapoKasaRequest(method="get_pair_list"),
    ]
    expected = [{"model": "D100C"}, {"mac_list": ["02:00:00:00:00:01"]}]

    assert await protocol.async_query(requests) == expected
    wire.expire()
    assert await protocol.async_query(requests) == expected

    assert wire.names() == [*OPENING, REQUEST, *OPENING]
    pause.assert_awaited_once_with(RETRY_PAUSE)
    assert await protocol.async_call("set_led_off", {"led_off": 0}, write=True) == {}
    assert device.writes()[-1].params == {"led_off": 0}

    await protocol.async_close()
    assert transport._klap is None


@pytest.mark.parametrize("status", [204, 302, 400, 401, 404])
async def test_request_unexpected_status(
    wire: KlapWire, transport: TapoKasaKlapTransport, status: int
) -> None:
    """Test that any other status than success, forbidden or a server error is a protocol failure."""
    await transport.async_send(INFO)
    wire.fail(REQUEST, status)

    with pytest.raises(TapoKasaResponseError) as raised:
        await transport.async_send(INFO)

    assert type(raised.value) is TapoKasaResponseError
    assert transport._klap is None

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [*OPENING, REQUEST, *OPENING]


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_request_server_error(
    wire: KlapWire, transport: TapoKasaKlapTransport, status: int
) -> None:
    """Test that a server error is a failure of the connection that keeps the session.

    A device too busy to answer has not lost the session, so the next
    request goes without a handshake.
    """
    await transport.async_send(INFO)
    wire.fail(REQUEST, status)

    with pytest.raises(TapoKasaConnectionError) as raised:
        await transport.async_send(INFO)

    assert type(raised.value) is TapoKasaConnectionError
    assert transport._klap is not None

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [*OPENING, REQUEST, REQUEST]


async def test_request_layer_waits_for_a_busy_device(
    wire: KlapWire, transport: TapoKasaKlapTransport
) -> None:
    """Test that a read turned down by a busy device is sent again after a short pause.

    The session stays, and a device still too busy fails the query once the
    one repeat is spent.
    """
    protocol = TapoKasaProtocol(
        transport, TapoKasaDialect.SMART, pause=(pause := AsyncMock())
    )
    await protocol.async_call("get_device_info")
    wire.fail(REQUEST, 503)

    assert await protocol.async_call("get_device_info") == {"model": "D100C"}
    assert wire.names() == [*OPENING, REQUEST, REQUEST]
    pause.assert_awaited_once_with(CONNECTION_PAUSE)

    wire.fail(REQUEST, 503, 503)

    with pytest.raises(TapoKasaConnectionError):
        await protocol.async_call("get_device_info")

    assert wire.names() == [*OPENING, REQUEST, REQUEST, REQUEST, REQUEST]
    assert transport._klap is not None


@pytest.mark.parametrize(
    ("name", "renewal"),
    [(HANDSHAKE1, [HANDSHAKE1]), (HANDSHAKE2, HANDSHAKE)],
    ids=HANDSHAKE,
)
async def test_request_layer_waits_for_a_busy_handshake(
    wire: KlapWire, transport: TapoKasaKlapTransport, name: str, renewal: list[str]
) -> None:
    """Test that a renewal turned down by a busy device is tried again after a short pause.

    The server error of a handshake is a failure of the connection, as on
    any other request: the read goes on after the short pause instead of
    failing at once, and a device still too busy fails the query with that
    failure once the one repeat is spent.
    """
    protocol = TapoKasaProtocol(
        transport, TapoKasaDialect.SMART, pause=(pause := AsyncMock())
    )
    await protocol.async_call("get_device_info")
    transport._klap = replace(klap_session(transport), expiry=0.0)
    wire.fail(name, 500)

    assert await protocol.async_call("get_device_info") == {"model": "D100C"}
    assert wire.names() == [*OPENING, *renewal, *OPENING]
    pause.assert_awaited_once_with(CONNECTION_PAUSE)

    transport._klap = replace(klap_session(transport), expiry=0.0)
    wire.fail(name, 503, 503)

    with pytest.raises(TapoKasaConnectionError) as raised:
        await protocol.async_call("get_device_info")

    assert type(raised.value) is TapoKasaConnectionError
    assert wire.names()[2 * len(OPENING) + len(renewal) :] == renewal * 2
    assert transport._klap is None


def zero_signature(body: bytes) -> bytes:
    """Return an answer whose signature is replaced and whose message is kept."""
    return bytes(32) + body[32:]


def zero_message(body: bytes) -> bytes:
    """Return an answer whose message is replaced and whose signature is kept."""
    return body[:32] + bytes(len(body) - 32)


def last_byte_flipped(body: bytes) -> bytes:
    """Return an answer whose last byte differs by one bit."""
    return body[:-1] + bytes([body[-1] ^ 1])


@pytest.mark.usefixtures("fixed_seed")
@pytest.mark.parametrize(
    "fault",
    [
        zero_signature,
        zero_message,
        last_byte_flipped,
        HTML_PAGE,
        b"",
        bytes(32),
        bytes(48),
        KlapForged(b"", encrypted=True),
        KlapForged(bytes(8), encrypted=True),
        KlapForged(bytes(16), encrypted=True),
        KlapForged(b"not json"),
        KlapForged(b"\xff\xfe"),
        KlapForged(b"[" * 100_000),
        KlapForged(b'[{"error_code":0}]'),
        KlapForged(b'"text"'),
        KlapForged(b"null"),
    ],
    ids=(
        "bad_signature",
        "message_replaced",
        "message_altered",
        "html_page",
        "empty_body",
        "signature_only",
        "zeros",
        "signed_empty_message",
        "signed_half_block",
        "signed_garbage",
        "not_json",
        "not_utf8",
        "nested_too_deep",
        "json_list",
        "json_text",
        "json_null",
    ),
)
async def test_request_unusable_answer(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    fault: KlapFault,
) -> None:
    """Test that an answer failing the signature, the cipher or JSON drops the session."""
    wire = vector_wire(aioclient_mock, device, VECTORS[1])
    transport = TapoKasaKlapTransport(session, CONNECTION, VECTOR_CREDENTIALS)
    await transport.async_send(INFO)
    wire.fail(REQUEST, fault)

    with pytest.raises(TapoKasaResponseError) as raised:
        await transport.async_send(INFO)

    assert type(raised.value) is TapoKasaResponseError
    assert str(raised.value) == "Unexpected answer from the device"
    assert transport._klap is None
    assert wire.exchanges[-1].status == 200

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [*OPENING, REQUEST, *OPENING]


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (ClientConnectionError(), TapoKasaConnectionError),
        (TimeoutError(), TapoKasaTimeoutError),
    ],
    ids=("connection", "timeout"),
)
async def test_request_exchange_fails(
    wire: KlapWire,
    transport: TapoKasaKlapTransport,
    failure: Exception,
    expected: type[TapoKasaError],
) -> None:
    """Test that a failure of the connection keeps the session and skips a number."""
    await transport.async_send(INFO)
    wire.fail(REQUEST, failure)

    with pytest.raises(expected):
        await transport.async_send(INFO)

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [*OPENING, REQUEST, REQUEST]
    assert (start := wire.exchanges[2].sequence) is not None
    assert [exchange.sequence for exchange in wire.exchanges[2:]] == [
        start,
        start + 1,
        start + 2,
    ]
    assert len({exchange.body for exchange in wire.exchanges[2:]}) == 3


@pytest.mark.usefixtures("fixed_seed")
async def test_counter_used_up(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, device: FakeDevice
) -> None:
    """Test that a session ends with the last value of its counter."""
    wire = vector_wire(aioclient_mock, device, VECTORS[1])
    transport = TapoKasaKlapTransport(session, CONNECTION, VECTOR_CREDENTIALS)

    with patch.object(klap, "_SEQUENCE_END", VECTORS[1].start + 3):
        for _ in range(3):
            assert await transport.async_send(INFO) == INFO_ANSWER

    assert wire.names() == [*OPENING, REQUEST, *OPENING]
    assert [
        exchange.sequence for exchange in wire.exchanges if exchange.name == REQUEST
    ] == [VECTORS[1].start + 1, VECTORS[1].start + 2, VECTORS[1].start + 1]


@pytest.mark.usefixtures("fixed_seed")
async def test_counter_drawn_at_its_last_value(
    session: ClientSession, aioclient_mock: AiohttpClientMocker, device: FakeDevice
) -> None:
    """Test that a session without any number left is lost before any request."""
    wire = vector_wire(aioclient_mock, device, VECTORS[1])
    transport = TapoKasaKlapTransport(session, CONNECTION, VECTOR_CREDENTIALS)

    with patch.object(klap, "_SEQUENCE_END", VECTORS[1].start + 1):
        for _ in range(2):
            with pytest.raises(TapoKasaSessionLostError):
                await transport.async_send(INFO)
    assert wire.names() == HANDSHAKE * 2

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == [*HANDSHAKE * 2, *OPENING]


async def test_requests_never_overlap(
    wire: KlapWire, transport: TapoKasaKlapTransport, device: FakeDevice
) -> None:
    """Test that concurrent requests share one handshake and keep the counter in order."""
    requests: list[JsonObject] = [
        INFO,
        {"method": "get_pair_list"},
        {"method": "set_led_off", "params": {"led_off": 0}},
    ]

    assert await asyncio.gather(*map(transport.async_send, requests)) == [
        INFO_ANSWER,
        {"error_code": 0, "result": {"mac_list": ["02:00:00:00:00:01"]}},
        {"error_code": 0},
    ]

    assert wire.names() == [*OPENING, REQUEST, REQUEST]
    assert (start := wire.exchanges[2].sequence) is not None
    assert [exchange.sequence for exchange in wire.exchanges[2:]] == [
        start,
        start + 1,
        start + 2,
    ]
    assert device.wire == requests


async def test_reset_and_close(
    wire: KlapWire, transport: TapoKasaKlapTransport, session: ClientSession
) -> None:
    """Test that a reset or a close costs no traffic and forgets the session."""
    transport.reset()
    await transport.async_close()
    assert not wire.exchanges

    await transport.async_send(INFO)
    transport.reset()
    transport.reset()
    assert transport._klap is None
    assert wire.names() == OPENING

    await transport.async_send(INFO)
    await transport.async_close()
    assert transport._klap is None
    assert not session.closed
    assert wire.names() == OPENING * 2

    assert await transport.async_send(INFO) == INFO_ANSWER
    assert wire.names() == OPENING * 3


async def test_factory_and_time_limit(session: ClientSession, wire: KlapWire) -> None:
    """Test that the scheme is registered and the time limit reaches every exchange."""
    transport = create_transport(session, CONNECTION, CREDENTIALS, timeout=2.5)

    assert type(transport) is TapoKasaKlapTransport
    with patch.object(klap, "async_post", wraps=async_post) as post:
        assert await transport.async_send(INFO) == INFO_ANSWER

    assert wire.names() == OPENING
    assert [call.kwargs["timeout"] for call in post.call_args_list] == [2.5] * 3


async def test_secrets_stay_out_of_logs_and_representations(
    wire: KlapWire,
    transport: TapoKasaKlapTransport,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that neither the account nor the session material can be read."""
    caplog.set_level(logging.DEBUG, logger="custom_components.tapo_kasa.client")

    await transport.async_send(INFO)
    wire.expire()
    with pytest.raises(TapoKasaRetryableError):
        await transport.async_send(INFO)
    await transport.async_send(INFO)

    session = klap_session(transport)
    assert repr(session) == f"_KlapSession(expiry={session.expiry!r})"
    assert (
        "KLAP session opened with 192.0.2.20 under login version 2" in caplog.messages
    )
    secrets = [
        CREDENTIALS.username,
        CREDENTIALS.password,
        *(
            cookie.partition("=")[2]
            for exchange in wire.exchanges
            if (cookie := exchange.cookie)
        ),
        *(
            str(exchange.sequence)
            for exchange in wire.exchanges
            if exchange.sequence is not None
        ),
        session.key.hex(),
    ]
    assert len(secrets) > 8
    assert not [secret for secret in secrets if secret in caplog.text]


async def test_wire_refuses_what_a_device_refuses(
    session: ClientSession, wire: KlapWire, transport: TapoKasaKlapTransport
) -> None:
    """Test the checks the device side applies to the three exchanges."""

    async def post(
        name: str, body: bytes, cookies: dict[str, str] | None = None
    ) -> int:
        """Post a body to an exchange and return the status answered."""
        return (
            await async_post(session, f"{BASE}/app/{name}", data=body, cookies=cookies)
        ).status

    unknown = {"TP_SESSIONID": "UNKNOWN"}
    assert await post(HANDSHAKE1, bytes(15)) == 400
    assert await post(HANDSHAKE1, bytes(16), unknown) == 400
    assert await post(HANDSHAKE2, bytes(32), unknown) == 403
    assert await post(f"{REQUEST}?seq=1", bytes(48), unknown) == 403

    opened = await async_post(session, f"{BASE}/app/{HANDSHAKE1}", data=bytes(16))
    cookies = {"TP_SESSIONID": opened.cookies["TP_SESSIONID"]}
    assert opened.cookies["TIMEOUT"] == "86400"
    assert await post(HANDSHAKE2, bytes(32), cookies) == 400
    assert await post(f"{REQUEST}?seq=1", bytes(48), cookies) == 403

    await transport.async_send(INFO)
    await transport.async_send(INFO)
    assert (sequence := wire.exchanges[-1].sequence) is not None
    cookies = dict(klap_session(transport).cookies)
    sealed = klap_session(transport).seal(sequence + 1, INFO)
    assert (
        await post(f"{REQUEST}?seq={sequence + 1}", zero_signature(sealed), cookies)
        == 400
    )
    assert await post(f"{REQUEST}?seq={sequence + 2}", sealed, cookies) == 400
    assert await post(f"{REQUEST}?seq={sequence + 1}", sealed, cookies) == 200
    assert await post(f"{REQUEST}?seq={sequence + 1}", sealed, cookies) == 400
    assert (
        await post(
            f"{REQUEST}?seq={sequence}",
            klap_session(transport).seal(sequence, INFO),
            cookies,
        )
        == 400
    )


@pytest.mark.parametrize(
    ("refusal", "error"),
    [(403, TapoKasaCompatibilityError), (HTML_PAGE, TapoKasaUnsupportedError)],
    ids=["compatibility_off", "moved_to_spake2p"],
)
async def test_device_refusing_every_handshake(
    wire: KlapWire,
    transport: TapoKasaKlapTransport,
    refusal: int | bytes,
    error: type[TapoKasaError],
) -> None:
    """Test that a device refusing every handshake costs one exchange per attempt.

    The established session is kept until it is lost, and the device is
    reached again as soon as it accepts the handshake.
    """
    await transport.async_send(INFO)
    wire.refusal = refusal
    assert await transport.async_send(INFO) == INFO_ANSWER

    wire.expire()
    with pytest.raises(TapoKasaRetryableError):
        await transport.async_send(INFO)
    for _ in range(2):
        with pytest.raises(error):
            await transport.async_send(INFO)
    assert wire.names() == [*OPENING, REQUEST, REQUEST, HANDSHAKE1, HANDSHAKE1]

    wire.refusal = None
    assert await transport.async_send(INFO) == INFO_ANSWER


async def test_session_lost_with_the_forbidden_status(
    wire: KlapWire, transport: TapoKasaKlapTransport
) -> None:
    """Test that the forbidden status on a request is a lost session, not a refusal."""
    await transport.async_send(INFO)
    wire.fail(REQUEST, 403)

    with pytest.raises(TapoKasaSessionLostError):
        await transport.async_send(INFO)

    assert transport._klap is None


async def test_write_forbidden_for_its_session_sent_again_once(
    wire: KlapWire, transport: TapoKasaKlapTransport, device: FakeDevice
) -> None:
    """Test that a write the device forbade for its session goes again on a new one.

    The forbidden status tells that the device ran nothing: the write is
    sent once more after a new handshake, and runs once. A second forbidden
    status ends the write.
    """
    protocol = TapoKasaProtocol(
        transport, TapoKasaDialect.SMART, pause=(pause := AsyncMock())
    )
    await protocol.async_call("get_device_info")
    wire.fail(REQUEST, 403)

    assert (
        await protocol.async_call("set_led_off", priority=TapoKasaPriority.WRITE) == {}
    )
    assert wire.names() == [*OPENING, REQUEST, *OPENING]
    assert len(device.requests("set_led_off")) == 1
    pause.assert_awaited_once_with(RETRY_PAUSE)

    wire.fail(REQUEST, 403, 403)

    with pytest.raises(TapoKasaSessionLostError):
        await protocol.async_call("set_led_off", priority=TapoKasaPriority.WRITE)

    assert wire.names() == [*OPENING, REQUEST, *OPENING, REQUEST, *OPENING]
    assert len(device.requests("set_led_off")) == 1
    assert pause.await_count == 2


async def test_child_out_of_reach_times_out(
    session: ClientSession,
    aioclient_mock: AiohttpClientMocker,
    transport: TapoKasaKlapTransport,
) -> None:
    """Test that a hub that never answers a relayed write times the request out.

    The session stays in place, as the device identifies it by its cookie.
    """
    hub = FakeDevice.load("hub_h100_klap")
    wire = KlapWire(aioclient_mock, hub, CREDENTIALS)
    hub.offline(child_id := next(iter(hub.children)))
    write = {
        "method": "control_child",
        "params": {
            "device_id": child_id,
            "requestData": {"method": "set_device_info", "params": {}},
        },
    }

    with pytest.raises(TapoKasaTimeoutError):
        await transport.async_send(write)

    assert wire.names() == OPENING
    assert wire.exchanges[-1].status == 0
    assert transport._klap is not None
    assert (await transport.async_send(INFO))["error_code"] == 0
    assert wire.names() == [*OPENING, REQUEST]


@given(st.integers(-(2**31), 2**31 - 1))
@example(-(2**31))
@example(2**31 - 1)
def test_counter_round_trip(sequence: int) -> None:
    """Test that every sequence number of a session makes a four-byte counter."""
    counter = klap._counter(sequence)

    assert len(counter) == 4
    assert int.from_bytes(counter, "big", signed=True) == sequence


@given(
    st.sampled_from([1, 2]),
    st.text(max_size=30),
    st.text(max_size=30),
    st.binary(min_size=16, max_size=16),
    st.binary(min_size=16, max_size=16),
)
def test_proofs_agree_with_the_device(
    version: int, username: str, password: str, client_seed: bytes, device_seed: bytes
) -> None:
    """Test that the client computes the hash and both proofs as a device does."""
    credentials = TapoKasaCredentials(username=username, password=password)
    auth = klap._auth_hash(version, username, password)
    device = KlapDeviceSession(client_seed, device_seed, auth)

    assert auth == auth_hash(version, credentials)
    assert klap._proof(version, client_seed, device_seed, auth) == device.proof(
        version, client=False
    )
    assert klap._proof(version, device_seed, client_seed, auth) == device.proof(
        version, client=True
    )
