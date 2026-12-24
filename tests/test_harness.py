"""Tests of the harness of the Tapo / Kasa tests.

The log hunt, the checks every platform test runs, the wait at a gate and
the check of the locks of the concurrency scenarios, the fault plan and the
order in which the jobs of worker threads end judge the integration in
other modules: a log hunt that misses a secret or a platform module, a
check that never reads a device again, a wait at a gate that ends before
the request arrives, a lock taken that goes unseen, a fault plan that files
a step under the wrong kind, or a job that ends when the machine lets it,
would let a defect through unnoticed. Their rules are checked here on
records, devices, locks, requests and jobs written by hand.

The secrets of every wire fake are checked against the sessions the real
client opens with it: each secret, in the renderings a careless record
would give it, is found once the hunt is given the wire fake, and only
then. A platform test that writes the token of its camera session fails its
hunt, and every wire fake a fixture builds reaches the hunt.
"""

import asyncio
from base64 import b64decode, b64encode
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from http import HTTPStatus
from json import dumps, loads
import logging
from math import lcm
from pathlib import Path
from time import time
from typing import Any, Final
from unittest.mock import Mock, patch
from urllib.request import parse_http_list, parse_keqv_list

from aiohttp import ClientSession
from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaCredentials,
    TapoKasaDevice,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaMediaSession,
    TapoKasaOnvifClient,
    TapoKasaPriority,
    media,
)
from custom_components.tapo_kasa.client.const import MAX_CHILDREN
from custom_components.tapo_kasa.client.crypto import (
    aes_cbc_decrypt,
    aes_cbc_encrypt,
    md5_hex,
    sha256_hex,
)
from custom_components.tapo_kasa.client.protocol import TapoKasaGate
from custom_components.tapo_kasa.client.transport import create_transport
from custom_components.tapo_kasa.const import BATTERY_UPDATE_INTERVAL
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given, strategies as st
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .conftest import (
    ACCOUNT,
    GENERAL_HUB,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    INTEGRATION_LOGGER,
    PLATFORM_MODULES,
    Wire,
    async_set_up_entities,
    connection_of,
    hunted_leaks,
    jobs_in_order,
    log_leaks,
    quick_thread,
    slow_thread,
    unlocked,
    until_held,
)
from .fake_device import FakeDevice, FakeTransport, general_entries, listed_entries
from .faults import (
    CIPHER_BLOCK,
    ENDLESS_PAGE,
    FAMILIES,
    FAULTS,
    PAGE_LIMIT,
    SUM_EXCESS,
    Family,
    Fault,
    FaultPlan,
    Form,
    Level,
    Step,
    StepKind,
    applies,
    exchange_form,
    fault_named,
    methods_of,
    pr_selection,
    step_kind,
)
from .wire_aes import LOGIN, AesWire
from .wire_discovery import HUB, MAC, SECRET, DiscoveryWire, sysinfo
from .wire_klap import HANDSHAKE2, KlapWire
from .wire_media import OPAQUE, REALM, MediaConnection, MediaWire
from .wire_onvif import (
    DEVICE_TIME,
    PASSWORD as CAMERA_PASSWORD,
    USERNAME as CAMERA_USERNAME,
    OnvifWire,
)
from .wire_passthrough import (
    HOST,
    PASSWORD,
    USERNAME,
    PassthroughWire,
    WireKeys,
    WireSession,
)
from .wire_ring import PAYLOAD as RING_PAYLOAD, RingWire
from .wire_tpap import REGISTER, SHARE, TpapWire

# Logger of a dependency, which the house style of the messages does not bind.
OTHER_LOGGER: Final = "homeassistant.helpers.update_coordinator"

# Fixture of a hub whose answer to the discovery names the account that owns
# it.
OWNED_HUB: Final = "hub_h100"

# Information of a device whose network gateway has an address that starts
# the address of the test entry.
GATEWAY_INFO: Final = {"model": "H100", "gateway": "192.0.2.1"}

# Logger of a platform of the integration.
PLATFORM_LOGGER: Final = f"{INTEGRATION_LOGGER}.camera"

# Hardware address the first Kasa generation announces in its system
# information.
LEGACY_MAC: Final = "02:00:00:00:4B:01"

# User id the control channel of the media service reports for the account.
MEDIA_USER_ID: Final = 4242

# Digits of the hexadecimal texts the logins exchange, in either case.
HEX_DIGITS: Final = "0123456789abcdef"
UPPER_HEX_DIGITS: Final = HEX_DIGITS.upper()


def _record(
    message: str,
    *args: object,
    name: str = INTEGRATION_LOGGER,
    exc_info: Any = None,
) -> logging.LogRecord:
    """Return a record of a logger, as a call to the logger makes it."""
    return logging.LogRecord(
        name, logging.DEBUG, __file__, 0, message, args or None, exc_info
    )


def _error(message: str) -> Any:
    """Return the exception information of an error with a message, as logged."""
    return (ValueError, ValueError(message), None)


def _owner(device: FakeDevice) -> str:
    """Return the account that owns a hub, as its answer to the discovery holds it."""
    owner: str = device.discovery["result"]["owner"]
    return owner


def _colons(mac: str) -> str:
    """Return a hardware address of a fixture written with colons."""
    return mac.replace("-", ":")


def _bare(mac: str) -> str:
    """Return a hardware address of a fixture written without separators."""
    return mac.replace("-", "")


def _decoded(text: str) -> str:
    """Return the text a Base64 member of a fixture holds."""
    return b64decode(text).decode()


def _upper_hex(data: bytes) -> str:
    """Return the upper-case hexadecimal digits of bytes."""
    return data.hex().upper()


def _base64(data: bytes) -> str:
    """Return the Base64 text of bytes."""
    return b64encode(data).decode()


# Renderings a careless record gives the bytes of a session: as they are,
# which the log shows as their representation, as hexadecimal digits in
# either case and as Base64 text.
RENDERINGS: Final = (bytes, bytes.hex, _upper_hex, _base64)


def _hunted(value: object, wire: object = None) -> bool:
    """Tell whether a value the integration wrote is a leak, against a wire fake."""
    return bool(log_leaks([_record("Value %s", value)], wire=wire))


def _misjudged(values: Iterable[object], wire: object) -> list[object]:
    """Return the values the hunt misses with a wire fake, or finds without it."""
    return [value for value in values if _hunted(value) or not _hunted(value, wire)]


@pytest.mark.parametrize(
    "record",
    [
        _record("Session opened with %s under login version %s", HOST, 2),
        _record("Trigger log of %s not read", "Cellar sensor"),
        _record("Refresh failed.", name=OTHER_LOGGER),
        _record(
            "Picture %s",
            "/api/camera_proxy/camera.garden_camera?token=0f1e2d3c",
            name=OTHER_LOGGER,
        ),
    ],
    ids=["arguments", "plain", "dependency_period", "camera_access_token"],
)
def test_harmless_records_pass(record: logging.LogRecord) -> None:
    """Test that a record without a secret, in the house style, is no leak."""
    assert log_leaks([record], FakeDevice.load(OWNED_HUB)) == []


@pytest.mark.parametrize(
    "record",
    [
        _record("Login with %s", PASSWORD),
        _record("Login with %s", b64encode(PASSWORD.encode()).decode()),
        _record("Digest %s", md5_hex(PASSWORD).upper()),
        _record("Digest %s", sha256_hex(PASSWORD)),
        _record("Account %s", ACCOUNT),
        _record("Account digest %s", md5_hex(ACCOUNT)),
        _record("Answer %s", '{"stok": "0f1e2d3c"}'),
        _record("Cookie TP_SESSIONID=%s", "abc"),
        _record("Posting to %s", f"http://{HOST}/app?token=0f1e2d3c"),
        _record("Request failed", exc_info=_error("-----BEGIN PRIVATE KEY-----")),
    ],
    ids=[
        "password",
        "password_base64",
        "password_md5_upper",
        "password_sha256",
        "account",
        "account_md5",
        "session_token",
        "session_cookie",
        "session_token_in_address",
        "key_in_exception",
    ],
)
def test_secrets_leak(record: logging.LogRecord) -> None:
    """Test that a record holding a secret of the tests, in any form, is a leak."""
    assert len(log_leaks([record])) == 1


def test_secret_of_the_device_leaks() -> None:
    """Test that a secret of the fixture of the device leaks only when it is known.

    The owner of a hub is a secret of its fixture alone: the log hunt finds
    it once it is given the simulated device.
    """
    device = FakeDevice.load(OWNED_HUB)
    record = _record("Hub owned by %s", _owner(device))

    assert log_leaks([record]) == []
    assert len(log_leaks([record], device)) == 1


@pytest.mark.parametrize(
    ("member", "form"),
    [
        ("device_id", str),
        ("device_id", str.lower),
        ("mac", str),
        ("mac", _colons),
        ("mac", _bare),
        ("hw_id", str.lower),
        ("oem_id", str),
        ("fw_id", str),
        ("ssid", _decoded),
        ("region", str),
    ],
    ids=[
        "device_id",
        "device_id_lower_case",
        "mac",
        "mac_with_colons",
        "mac_without_separators",
        "hardware_id",
        "maker_id",
        "firmware_id",
        "network_name",
        "region",
    ],
)
def test_identifier_of_the_device_leaks(
    member: str, form: Callable[[str], str]
) -> None:
    """Test that an identifier of the fixture of a device leaks, in any form.

    It is a value the diagnostics must not show either, which the log hunt
    finds once it is given the simulated device, in the letter case and the
    separators of the record or decoded from Base64.
    """
    device = FakeDevice.load(OWNED_HUB)
    record = _record("Device %s", form(device.identity[member]))

    assert log_leaks([record]) == []
    assert len(log_leaks([record], device)) == 1


def test_identifiers_of_children_and_discovery_leak() -> None:
    """Test that the identifiers of the children of a hub and of its discovery leak.

    A child is found by its identifier and by the hardware address its hub
    lists it with, and the hub by the identifier its answer to the discovery
    holds.
    """
    device = FakeDevice.load(OWNED_HUB)
    entry = next(listed_entries(device.responses, device.dialect))
    records = [
        _record("Child %s", entry["device_id"]),
        _record("Child at %s", entry["mac"]),
        _record("Hub %s", device.discovery["result"]["device_id"]),
    ]

    assert log_leaks(records) == []
    assert len(log_leaks(records, device)) == len(records)


def test_backup_network_of_cameras_listed_apart_leaks() -> None:
    """Test that the backup network a camera hub keeps for a camera leaks.

    It names a network of the home, which the entries of the cameras the hub
    lists apart from its child list hold.
    """
    device = FakeDevice.load(GENERAL_HUB)
    records = [
        _record("Camera falls back on %s", entry["backup_wifi"])
        for entry in general_entries(device.responses)
    ]

    assert records
    assert log_leaks(records) == []
    assert len(log_leaks(records, device)) == len(records)


def test_names_and_address_of_the_device_pass() -> None:
    """Test that the names of a hub and of its children and the address of the entry pass.

    The log names a device by them, so the hunt leaves them to the records.
    """
    device = FakeDevice.load(OWNED_HUB)
    names = [
        _decoded(entry["nickname"])
        for entry in listed_entries(device.responses, device.dialect)
    ]
    record = _record(
        "%s at %s pairs %s",
        _decoded(device.identity["nickname"]),
        HOST,
        ", ".join(names),
    )

    assert names
    assert log_leaks([record], device) == []


def test_identifier_counts_in_what_the_integration_writes() -> None:
    """Test that an identifier leaks from the integration, in a record or an exception.

    Home Assistant names the devices of its registries by the identifiers
    the integration gave them, which is no leak of the integration, but an
    exception it logs may come from the integration.
    """
    device = FakeDevice.load(OWNED_HUB)
    device_id = device.identity["device_id"]
    named = _record("Device %s", device_id, name=OTHER_LOGGER)
    failed = _record("Refresh failed", name=OTHER_LOGGER, exc_info=_error(device_id))

    assert log_leaks([named], device) == []
    assert len(log_leaks([failed], device)) == 1


@pytest.mark.parametrize(
    ("message", "leaks"),
    [("Gateway %s, network", 1), ("Device at %s0", 0), ("Code A%s", 0)],
    ids=["whole", "inside_a_longer_address", "after_a_letter"],
)
def test_identifier_counts_standing_whole(message: str, leaks: int) -> None:
    """Test that an identifier counts only where it stands whole in a record.

    An address of the fixture that starts a longer one, such as that of the
    entry, is not found inside it.
    """
    device = FakeDevice(TapoKasaDialect.SMART, {"get_device_info": GATEWAY_INFO})

    assert HOST.startswith(GATEWAY_INFO["gateway"])
    assert len(log_leaks([_record(message, GATEWAY_INFO["gateway"])], device)) == leaks


def _camera_channel_secrets(wire: Wire) -> list[object]:
    """Return secrets of the session of a camera channel and of its login."""
    assert isinstance(wire, PassthroughWire)
    (session,) = wire.sessions
    assert (keys := session.keys) is not None
    challenge = wire.login_replies[0]["result"]["data"]
    return [
        session.stok,
        keys.key,
        keys.vector.hex(),
        keys.tag_key,
        wire.logins[-1]["cnonce"],
        wire.logins[-1]["digest_passwd"],
        challenge["nonce"],
        challenge["device_confirm"],
    ]


def _klap_secrets(wire: Wire) -> list[object]:
    """Return secrets of a KLAP session and of its handshakes."""
    assert isinstance(wire, KlapWire)
    (session,) = wire.sessions
    return [
        session.session_id,
        session.client_seed,
        session.device_seed.hex(),
        _upper_hex(session.auth),
        _base64(session.key),
        session.iv_prefix,
        session.signing_prefix.hex(),
        session.proof(wire.version, client=False),
        next(
            exchange.body for exchange in wire.exchanges if exchange.name == HANDSHAKE2
        ),
    ]


def _aes_secrets(wire: Wire) -> list[object]:
    """Return secrets of an AES session and of its login."""
    assert isinstance(wire, AesWire)
    (session,) = wire.sessions
    (login,) = (
        exchange.inner
        for exchange in wire.exchanges
        if exchange.kind == LOGIN and exchange.inner is not None
    )
    return [
        session.cookie,
        session.key,
        _upper_hex(session.vector),
        _base64(session.key + session.vector),
        session.token,
        login["params"]["username"],
    ]


def _spake_secrets(wire: Wire) -> list[object]:
    """Return secrets of a SPAKE2+ session and of the steps of its login."""
    assert isinstance(wire, TpapWire)
    (session,) = wire.sessions
    (register,) = wire.steps(REGISTER)
    (share,) = wire.steps(SHARE)
    return [
        session.token,
        session.key,
        session.nonce_prefix.hex(),
        b64decode(register.params["user_random"]),
        register.answer["result"]["dev_share"],
        share.params["user_confirm"],
        share.answer["result"]["dev_confirm"],
    ]


@pytest.mark.parametrize(
    ("fixture_name", "secrets_of"),
    [
        pytest.param("camera_c225", _camera_channel_secrets, id="passthrough"),
        pytest.param("hub_h100_klap", _klap_secrets, id="klap"),
        pytest.param("hub_h100", _aes_secrets, id="aes"),
        pytest.param("hub_h100_tpap", _spake_secrets, id="tpap"),
    ],
)
async def test_secrets_of_each_login_scheme_leak(
    session: ClientSession,
    fake_device: FakeDevice,
    wire: Wire,
    encryption: TapoKasaEncryption,
    secrets_of: Callable[[Wire], list[object]],
) -> None:
    """Test that the secrets of each login scheme leak, also once forgotten.

    The client opens a session with the device of the scheme and sends a
    request in it. The token, the keys, the nonces, the proofs and the
    digests of the session and of its login, rendered as a careless record
    would render them, are found by the log hunt once it is given the wire
    fake, and only then, also after the device forgot the session.
    """
    smart = fake_device.dialect is TapoKasaDialect.SMART
    transport = create_transport(
        session,
        connection_of(encryption, fake_device.dialect),
        TapoKasaCredentials(username=ACCOUNT if smart else USERNAME, password=PASSWORD),
    )
    await transport.async_send(
        {"method": "get_device_info" if smart else "getDeviceInfo"}
    )
    await transport.async_close()
    wire.expire()

    assert not _misjudged(secrets_of(wire), wire)


async def test_secrets_of_an_onvif_token_leak(
    aioclient_mock: AiohttpClientMocker, session: ClientSession
) -> None:
    """Test that the password digest and the nonce of an ONVIF token leak.

    The camera asks a token to read its clock. The digest, the nonce and
    the bytes the nonce encodes are found by the log hunt once it is given
    the wire fake, and only then.
    """
    wire = OnvifWire(aioclient_mock, host=HOST)
    wire.secure_clock = True
    client = TapoKasaOnvifClient(
        session,
        HOST,
        TapoKasaCredentials(username=CAMERA_USERNAME, password=CAMERA_PASSWORD),
        clock=lambda: DEVICE_TIME,
    )
    await client.async_get_time()
    tokens = [call.token for call in wire.calls if call.token]

    assert tokens
    assert not _misjudged(
        (
            value
            for token in tokens
            for value in (
                token["Password"],
                token["Nonce"],
                b64decode(token["Nonce"]),
            )
        ),
        wire,
    )


async def test_secrets_of_a_media_connection_leak() -> None:
    """Test that the digest, the nonces and the payload key of a media connection leak.

    The client takes a snapshot through the media service. The nonce and the
    response of its digest, the nonces of the device and the key and vector
    of the payloads are found by the log hunt once it is given the wire
    fake, and only then.
    """
    async with (
        MediaWire(password=PASSWORD) as wire,
        TapoKasaMediaSession(HOST, PASSWORD, timeout=1) as media_session,
    ):
        await media_session.async_snapshot(user_id=MEDIA_USER_ID)
    digest = parse_keqv_list(
        parse_http_list(wire.last.heads[1]["authorization"].removeprefix("Digest "))
    )
    key, vector = wire.last.key()

    assert not _misjudged(
        (
            digest["cnonce"],
            digest["response"],
            wire.nonce,
            wire.key_nonce,
            key,
            _base64(vector),
        ),
        wire,
    )


def test_what_a_discovery_wire_announces_leaks() -> None:
    """Test that what a device announces to the discovery leaks, but the entry address.

    The account that owns the device, its identifiers and those of the
    document it encrypts, and the address the first Kasa generation
    announces are found by the log hunt once it is given the wire fake, and
    only then. The address of the test entry, which the device announces
    too, still passes.
    """
    wire = DiscoveryWire(
        HUB | {"ip": HOST}, secret=SECRET, legacy=sysinfo(mac=LEGACY_MAC)
    )

    assert not _misjudged(
        (
            HUB["owner"],
            HUB["device_id"],
            MAC,
            SECRET["device_id"].upper(),
            SECRET["connect_ssid"],
            LEGACY_MAC,
        ),
        wire,
    )
    assert not _hunted(HOST, wire)


@pytest.mark.parametrize(
    "fixture_name", ["camera_c225", "hub_h100_klap", "hub_h100", "hub_h100_tpap"]
)
def test_identifiers_of_the_device_behind_a_wire_leak(
    fake_device: FakeDevice, wire: Wire
) -> None:
    """Test that the identifiers of the device behind a wire fake of each scheme leak.

    A test that sets up a device next to the one of its fixtures lists its
    wire fake, and the log hunt then finds the hardware address of that
    device and the identifiers of its children, and only then.
    """
    assert not _misjudged(
        (
            fake_device.identity["mac"],
            *(
                entry["device_id"]
                for entry in listed_entries(fake_device.responses, fake_device.dialect)
            ),
        ),
        wire,
    )


def test_what_a_ring_datagram_carries_leaks() -> None:
    """Test that what a ring datagram carries leaks, the client never reading it."""
    wire = RingWire(asyncio.BaseEventLoop.create_datagram_endpoint)

    assert not _misjudged(
        (RING_PAYLOAD, RING_PAYLOAD.decode(), RING_PAYLOAD.hex()), wire
    )


@given(
    stok=st.text(alphabet=HEX_DIGITS, min_size=32, max_size=32),
    key=st.binary(min_size=16, max_size=16),
    vector=st.binary(min_size=16, max_size=16),
    rendering=st.sampled_from(RENDERINGS),
    name=st.sampled_from((INTEGRATION_LOGGER, OTHER_LOGGER)),
)
def test_session_of_a_camera_channel_leaks_in_any_rendering(
    stok: str,
    key: bytes,
    vector: bytes,
    rendering: Callable[[bytes], object],
    name: str,
) -> None:
    """Test that the token and keys of a session of a camera channel always leak.

    Whatever their value, rendered as a careless record would render them,
    in a record of the integration or of any other logger, the log hunt
    finds them once it is given the wire fake.
    """
    wire = PassthroughWire(AiohttpClientMocker())
    wire.sessions.append(
        WireSession(
            stok=stok,
            keys=WireKeys(key=key, vector=vector, tag_key=sha256_hex(stok, upper=True)),
        )
    )

    assert all(
        log_leaks([_record("Session %s", value, name=name)], wire=wire)
        for value in (stok, rendering(key), rendering(vector))
    )


@given(
    hashed=st.text(alphabet=UPPER_HEX_DIGITS, min_size=32, max_size=64),
    cnonce=st.text(alphabet=HEX_DIGITS, min_size=8, max_size=48),
    nonce=st.text(alphabet=HEX_DIGITS, min_size=8, max_size=32),
)
def test_digest_of_a_media_connection_always_leaks(
    hashed: str, cnonce: str, nonce: str
) -> None:
    """Test that the nonce and the response of any media digest leak.

    The Authorization header is written by the client, and read back here
    by the parser of the standard library: whatever the password form and
    the nonces, the log hunt finds the nonce of the client and the
    response once it is given the wire fake.
    """
    wire = MediaWire()
    authorization = media._authorization(
        {"realm": REALM, "nonce": nonce, "opaque": OPAQUE}, hashed, cnonce
    )
    wire.connections.append(
        MediaConnection(wire=wire, heads=[{}, {"authorization": authorization}])
    )
    digest = parse_keqv_list(parse_http_list(authorization.removeprefix("Digest ")))

    assert _hunted(digest["cnonce"], wire)
    assert _hunted(digest["response"], wire)


@pytest.mark.usefixtures("secret_hunt", "init_integration")
@pytest.mark.parametrize("platforms", [[Platform.CAMERA]], ids=["camera"])
async def test_stok_in_the_log_of_a_platform_test_fails_its_hunt(
    request: pytest.FixtureRequest,
    caplog: pytest.LogCaptureFixture,
    wires: list[object],
    fake_device: FakeDevice,
    camera_wire: PassthroughWire,
) -> None:
    """Test that a platform test writing the token of its camera session fails its hunt.

    The test is hunted as a platform test is. Its records pass until the
    integration writes the token the camera granted, without naming it as
    one, which the hunt then finds through the wire fake of the camera, and
    through it only. The record is dropped afterwards, so that the hunt of
    this test passes at its end.
    """
    (granted, *_) = camera_wire.sessions

    assert not hunted_leaks(request, caplog, wires)
    logging.getLogger(PLATFORM_LOGGER).debug("Session %s opened", granted.stok)
    (leak,) = hunted_leaks(request, caplog, wires)
    assert granted.stok in leak
    assert not log_leaks(caplog.get_records("call"), fake_device)
    caplog.clear()


@pytest.mark.usefixtures("hass")
async def test_wire_fakes_of_a_test_reach_the_hunt(
    request: pytest.FixtureRequest,
    wires: list[object],
    wire: Wire,
    onvif: OnvifWire,
    media_wire: MediaWire,
) -> None:
    """Test that every wire fake a fixture builds is listed for the hunt, once.

    Those are the wire fake of the login scheme, the ONVIF side and the
    media service a test asks for, and the discovery and the ring port
    every test of Home Assistant gets.
    """
    assert sorted(map(id, wires)) == sorted(
        map(
            id,
            (
                wire,
                onvif,
                media_wire,
                request.getfixturevalue("discovery"),
                request.getfixturevalue("ring_port"),
            ),
        )
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_change_at_the_first_slow_refresh_is_found(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    fake_device: FakeDevice,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the checks of the platforms read the slowest devices again.

    A camera on battery paired with a hub is read again only at its first
    scheduled refresh, ten minutes on: a state it shows differently from
    then on fails the check that reading a device again changes nothing.
    """
    camera = fake_device.children[HUB_CAMERA_ID]
    info = camera.responses["getDeviceInfo"]
    drained = deepcopy(info)
    drained["device_info"]["basic_info"]["battery_percent"] -= 1
    start = time()
    camera.set(
        "getDeviceInfo",
        lambda _params: (
            drained
            if time() - start >= BATTERY_UPDATE_INTERVAL.total_seconds()
            else info
        ),
    )

    with pytest.raises(AssertionError, match="garden_camera_battery"):
        await async_set_up_entities(hass, freezer, caplog, mock_config_entry)


def test_message_of_the_integration_ending_with_a_period() -> None:
    """Test that a message of the integration ending with a period is listed."""
    assert log_leaks([_record("Session opened.")]) == ["Session opened."]


def test_every_platform_module_is_hunted() -> None:
    """Test that the test module of each platform is one the hunt covers.

    A platform whose tests sat in a module named otherwise would have them
    escape the hunt for secrets.
    """
    assert PLATFORM_MODULES.issubset(
        path.stem for path in Path(__file__).parent.glob("test_*.py")
    )


async def test_unlocked_finds_a_gate_or_a_lock_taken() -> None:
    """Test that a gate held or a transport lock taken is found, and only then.

    A device brings the lock of its transport along, and a transport is
    checked on its own.
    """
    transport, gate = FakeTransport(FakeDevice()), TapoKasaGate()
    device = Mock(spec=TapoKasaDevice)
    device.protocol = Mock(gate=gate, transport=transport)

    assert unlocked(device, transport)
    async with gate.async_hold(TapoKasaPriority.STATE):
        assert not unlocked(device)
        assert unlocked(transport)
    async with transport._lock:
        assert not unlocked(device)
        assert not unlocked(transport)
    assert unlocked(device, transport)
    assert unlocked()


async def test_until_held_waits_for_the_requests_held() -> None:
    """Test that the wait at a gate ends with the requests held, and fails without.

    A request that never reaches the gate, or a count that is not reached,
    fails the test instead of letting it go on unsynchronised.
    """
    device = FakeDevice()
    gate = device.gate("getA")
    held = asyncio.create_task(device.async_handle({"method": "getA"}))

    await until_held(device)
    with pytest.raises(pytest.fail.Exception, match="2 requests never waited"):
        await until_held(device, 2)
    gate.set()
    await held
    with pytest.raises(pytest.fail.Exception, match="1 requests never waited"):
        await until_held(FakeDevice())


@pytest.mark.parametrize("submit", [quick_thread, slow_thread], ids=["quick", "slow"])
async def test_jobs_of_a_worker_thread_end_at_the_next_turn(
    caplog: pytest.LogCaptureFixture, submit: Callable[..., Future[object]]
) -> None:
    """Test that a job of a worker thread ends at the next turn of the loop, however fast the thread.

    The task that awaits the job goes on neither earlier nor later, with
    the result of the job or the error it raised. A job no longer awaited
    stays cancelled.
    """
    loop = asyncio.get_running_loop()
    with jobs_in_order(), patch.object(ThreadPoolExecutor, "submit", submit):
        jobs = [loop.run_in_executor(None, int, text) for text in ("7", "seven", "77")]
        jobs[-1].cancel()
        assert not any(job.done() for job in jobs[:-1])
        await asyncio.sleep(0)
        assert jobs[0].result() == 7
        with pytest.raises(ValueError):
            jobs[1].result()
        assert jobs[-1].cancelled()
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]


@pytest.mark.parametrize(
    ("request_body", "methods"),
    [
        ({"method": "get_device_info"}, ("get_device_info",)),
        (
            {
                "method": "multipleRequest",
                "params": {
                    "requests": [
                        {"method": "getDeviceInfo"},
                        {"method": "getLensMaskConfig"},
                    ]
                },
            },
            ("getDeviceInfo", "getLensMaskConfig"),
        ),
        (
            {
                "method": "control_child",
                "params": {
                    "device_id": "0" * 40,
                    "requestData": {
                        "method": "multipleRequest",
                        "params": {"requests": [{"method": "get_trigger_logs"}]},
                    },
                },
            },
            ("control_child", "get_trigger_logs"),
        ),
        ({"result": {"method": 1}}, ()),
    ],
    ids=["single", "batch", "relayed_batch", "no_method"],
)
def test_methods_of_a_request(
    request_body: dict[str, Any], methods: tuple[str, ...]
) -> None:
    """Test that relays and batches are unwrapped, and batches themselves left out."""
    assert tuple(methods_of(request_body)) == methods


@pytest.mark.parametrize(
    ("methods", "kind"),
    [
        ((), StepKind.LOGIN),
        (("getDeviceInfo", "getLensMaskConfig"), StepKind.IDENTITY),
        (("get_child_device_list",), StepKind.CHILD_LIST),
        (("getChildDeviceComponentList",), StepKind.CHILD_COMPONENTS),
        (("control_child", "get_trigger_logs"), StepKind.TRIGGER_LOG),
        (("controlChild", "setAlarmConfig"), StepKind.WRITE),
        (("set_device_info",), StepKind.WRITE),
        (("control_child", "get_battery_info"), StepKind.RELAY),
        (("get_led_info", "getLensMaskConfig"), StepKind.REFRESH),
    ],
)
def test_kind_of_a_step(methods: tuple[str, ...], kind: StepKind) -> None:
    """Test that a step is filed under the kind its methods tell."""
    assert step_kind(methods) is kind


def test_name_of_a_step() -> None:
    """Test that a step is named after its first method, or its path without one."""
    assert Step(3, StepKind.WRITE, "/app", ("set_device_info",)).name == (
        "step3(write:set_device_info)"
    )
    assert Step(0, StepKind.LOGIN, "/app/handshake1", ()).name == (
        "step0(login:/app/handshake1)"
    )


def _shape(fault: Fault) -> tuple[bool, ...]:
    """Return what a fault sets: exception, status, body, garble, code, answer and edit."""
    return (
        fault.exception is not None,
        fault.status != HTTPStatus.OK,
        bool(fault.body),
        fault.garble is not None,
        fault.code is not None,
        fault.answer is not None,
        fault.edit is not None,
    )


# What a fault sets, as _shape returns it: an exception, a status, a body or
# a garble of the answer for the HTTP level, a code, an answer or an edit
# for the levels of the decoded request, an edit with the code it answers
# one method with, or nothing for an empty body.
EXCEPTION: Final = (True, False, False, False, False, False, False)
STATUS: Final = (False, True, False, False, False, False, False)
BODY: Final = (False, False, True, False, False, False, False)
GARBLE: Final = (False, False, False, True, False, False, False)
CODE: Final = (False, False, False, False, True, False, False)
ANSWER: Final = (False, False, False, False, False, True, False)
EDIT: Final = (False, False, False, False, False, False, True)
CODED_EDIT: Final = (False, False, False, False, True, False, True)
NOTHING: Final = (False,) * 7

# What the faults of each family set.
SHAPES: Final = {
    Family.TRANSPORT: {EXCEPTION},
    Family.LOST: {EXCEPTION, BODY, GARBLE},
    Family.STATUS: {STATUS},
    Family.BODY: {BODY, NOTHING},
    Family.ENVELOPE: {EDIT},
    Family.SESSION: {CODE},
    Family.REFUSAL: {CODE},
    Family.APPLIED: {CODE},
    Family.CREDENTIAL: {CODE, BODY},
    Family.LOCKOUT: {CODE, ANSWER},
    Family.UNKNOWN: {CODE},
    Family.METHOD: {CODED_EDIT},
    Family.SHAPE: {EDIT},
    Family.PAGING: {EDIT},
    Family.IDENTITY: {EDIT},
    Family.RELAY: {CODE},
    Family.CHILD: {CODE},
}

# Levels of the faults of each family: refused credentials are also the
# proof of another account that a KLAP handshake answers.
LEVELS: Final = {
    Family.TRANSPORT: {Level.HTTP},
    Family.LOST: {Level.HTTP},
    Family.STATUS: {Level.HTTP},
    Family.BODY: {Level.HTTP},
    Family.ENVELOPE: {Level.EDIT},
    Family.SESSION: {Level.ANSWER},
    Family.REFUSAL: {Level.ANSWER},
    Family.APPLIED: {Level.ANSWER},
    Family.CREDENTIAL: {Level.ANSWER, Level.HTTP},
    Family.LOCKOUT: {Level.ANSWER},
    Family.UNKNOWN: {Level.ANSWER},
    Family.METHOD: {Level.EDIT},
    Family.SHAPE: {Level.EDIT},
    Family.PAGING: {Level.EDIT},
    Family.IDENTITY: {Level.EDIT},
    Family.RELAY: {Level.RELAY},
    Family.CHILD: {Level.CHILD},
}


def test_faults_of_every_family() -> None:
    """Test that each fault breaks one thing, at the level of its family.

    Every family of the catalogue has faults, named apart so that a failure
    can be replayed by its name. A fault of the HTTP level replaces the
    answer with an exception, a status, a body, an empty one for the empty
    body, or the answer of the device garbled, and never acts on the
    decoded request; a fault of another level answers a code or an answer
    of its own, or rewrites the answer of the device, a rewrite of one
    method of a batch with the code it answers that method with. Only the
    faults of an answer lost or garbled on the way back, or of a write
    applied despite its error, let the device run the request first, only
    the reversal of a batch reorders its answers, and only a list that
    never ends sticks. A garble, a lost session, refused credentials and
    suspended logins name the forms of exchange they break in their own
    form, and nothing else does.
    """
    assert set(SHAPES) == set(LEVELS) == set(Family)
    assert all(FAMILIES.values())
    assert len({fault.name for fault in FAULTS}) == len(FAULTS)
    assert {
        family: {_shape(fault) for fault in faults}
        for family, faults in FAMILIES.items()
    } == SHAPES
    assert all(
        fault.level in LEVELS[fault.family]
        and fault.decoded is (fault.level is not Level.HTTP)
        and fault.delivered is (fault.family in {Family.LOST, Family.APPLIED})
        and fault.ran is (fault.delivered or fault.level is Level.EDIT)
        and fault.reordering is (fault.name == "reverse")
        and fault.sticky is (fault.name == "sum-endless")
        and bool(fault.forms)
        is (
            fault.garble is not None
            or fault.family in {Family.SESSION, Family.CREDENTIAL, Family.LOCKOUT}
        )
        for fault in FAULTS
    )


# Steps of a run recorded on a camera hub with a SMART child: a login step,
# the read of the identity in a batch, the relays to the child in one batch,
# a page of the child list and a write, all in the envelope of a session.
RECORDED: Final = (
    Step(0, StepKind.LOGIN, "/", form=Form.LOGIN),
    Step(
        1,
        StepKind.IDENTITY,
        "/stok=/ds",
        ("getDeviceInfo", "getLensMaskConfig"),
        ("getDeviceInfo", "getLensMaskConfig"),
        batch=True,
        form=Form.ENVELOPE,
    ),
    Step(
        2,
        StepKind.RELAY,
        "/stok=/ds",
        ("controlChild", "get_device_info", "controlChild", "get_battery_info"),
        ("controlChild", "controlChild"),
        batch=True,
        children=("CHILD0000000000000000000000000000000001",),
        form=Form.ENVELOPE,
    ),
    Step(
        3,
        StepKind.CHILD_LIST,
        "/stok=/ds",
        ("getChildDeviceList",),
        ("getChildDeviceList",),
        batch=True,
        form=Form.ENVELOPE,
    ),
    Step(
        4,
        StepKind.WRITE,
        "/stok=/ds",
        ("setLedStatus",),
        ("setLedStatus",),
        batch=True,
        form=Form.ENVELOPE,
    ),
)


def _smart_run(*login: Form, session: Form) -> tuple[Step, ...]:
    """Return the steps of a run recorded on a SMART hub, logins of given forms first.

    The hub then answers its identity and a page of its child list, and
    relays a read to its child, each request alone, in the form of its
    session.
    """
    return (
        *(
            Step(index, StepKind.LOGIN, "/", form=form)
            for index, form in enumerate(login)
        ),
        *(
            Step(
                len(login) + offset,
                kind,
                "/app",
                methods,
                methods[:1],
                children=children,
                form=session,
            )
            for offset, (kind, methods, children) in enumerate(
                (
                    (StepKind.IDENTITY, ("get_device_info",), ()),
                    (StepKind.CHILD_LIST, ("get_child_device_list",), ()),
                    (
                        StepKind.RELAY,
                        ("control_child", "get_battery_info"),
                        ("CHILD0000000000000000000000000000000002",),
                    ),
                )
            )
        ),
    )


# Runs recorded on hubs of every login scheme: the camera hub above, and
# SMART hubs behind a KLAP handshake, the AES transport and the SPAKE2+ login.
RECORDINGS: Final = (
    RECORDED,
    _smart_run(Form.KLAP_HANDSHAKE, Form.KLAP_CONFIRM, session=Form.KLAP),
    _smart_run(Form.AES_HANDSHAKE, Form.AES_LOGIN, session=Form.ENVELOPE),
    _smart_run(Form.DISCOVER, Form.LOGIN, Form.LOGIN, session=Form.TPAP),
)


def test_selection_of_each_family_spread_over_seeds() -> None:
    """Test that runs of consecutive seeds draw every fault, each where it applies.

    A run starts each family at the fault its seed names, a family skipping
    the classes of step it does not apply to without losing its turn; each
    fault drawn applies to its step, so that a reversal never falls on the
    relays to one child, which share their method, nor a fault of a form on
    a step of another; every step gets one fault at least, and a seed always
    draws the same faults. Across the login schemes, every fault comes up.
    """
    seeds = range(max(map(len, FAMILIES.values())))
    selections = [pr_selection(RECORDED, seed) for seed in seeds]
    every = [
        (steps, pr_selection(steps, seed)) for steps in RECORDINGS for seed in seeds
    ]

    assert {fault.name for _, selection in every for _, fault in selection} == {
        fault.name for fault in FAULTS
    }
    assert all(
        applies(fault, step) for _, selection in every for step, fault in selection
    )
    assert all(
        {step.index for step, _ in selection} == {step.index for step in steps}
        for steps, selection in every
    )
    assert pr_selection(RECORDED, 3) == selections[3]
    assert (
        pr_selection(RECORDED, 3 + lcm(*map(len, FAMILIES.values()))) == selections[3]
    )
    assert (
        next(fault for _, fault in selections[5] if fault.family is Family.STATUS)
        is FAMILIES[Family.STATUS][5]
    )
    assert [fault for _, fault in selections[2] if fault.family is Family.PAGING] == [
        FAMILIES[Family.PAGING][2]
    ]


@pytest.mark.parametrize(
    ("url", "data", "form"),
    [
        ("https://192.0.2.10:443", {"method": "login", "params": {}}, Form.LOGIN),
        (
            "http://192.0.2.10:80/",
            {"method": "login", "params": {"sub_method": "pake_share"}},
            Form.LOGIN,
        ),
        (
            "http://192.0.2.10:80/",
            {"method": "login", "params": {"sub_method": "discover"}},
            Form.DISCOVER,
        ),
        ("http://192.0.2.10:80/app", {"method": "handshake"}, Form.AES_HANDSHAKE),
        ("http://192.0.2.10:80/app", {"method": "securePassthrough"}, Form.AES_LOGIN),
        (
            "http://192.0.2.10:80/app?token=0123",
            {"method": "securePassthrough"},
            Form.ENVELOPE,
        ),
        (
            "https://192.0.2.10:443/stok=0123/ds",
            {"method": "securePassthrough"},
            Form.ENVELOPE,
        ),
        (
            "https://192.0.2.10:443/stok=0123/ds",
            {"method": "multipleRequest"},
            Form.CLEAR,
        ),
        ("http://192.0.2.10:80/app/handshake1", bytes(16), Form.KLAP_HANDSHAKE),
        ("http://192.0.2.10:80/app/handshake2", bytes(32), Form.KLAP_CONFIRM),
        ("http://192.0.2.10:80/app/request?seq=7", bytes(48), Form.KLAP),
        ("http://192.0.2.10:80/stok=0123/ds", bytes(36), Form.TPAP),
        ("http://192.0.2.10:2020/onvif/device_service", "<Envelope/>", Form.OTHER),
        ("http://192.0.2.10:2020/onvif/device_service", None, Form.OTHER),
    ],
    ids=[
        "camera_login",
        "spake_login",
        "discover",
        "aes_handshake",
        "aes_login",
        "aes_request",
        "camera_request",
        "camera_clear",
        "klap_handshake",
        "klap_confirm",
        "klap_request",
        "tpap_frame",
        "onvif",
        "no_body",
    ],
)
def test_form_of_an_exchange(url: str, data: object, form: Form) -> None:
    """Test that an exchange is filed under the form its address and body tell."""
    body = dumps(data).encode() if isinstance(data, dict) else data
    assert exchange_form(URL(url), body) is form


def _login(form: Form) -> Step:
    """Return a step of a login of a form."""
    return Step(0, StepKind.LOGIN, "/", form=form)


@pytest.mark.parametrize(
    ("name", "forms"),
    [
        ("code-1501", {Form.LOGIN, Form.AES_LOGIN}),
        ("code1003", {Form.LOGIN}),
        ("code-60502", {Form.LOGIN}),
        ("foreign-proof", {Form.KLAP_HANDSHAKE}),
        (
            "locked",
            {Form.LOGIN, Form.DISCOVER, Form.AES_HANDSHAKE, Form.AES_LOGIN},
        ),
        (
            "attempts",
            {Form.LOGIN, Form.DISCOVER, Form.AES_HANDSHAKE, Form.AES_LOGIN},
        ),
        ("envelope-padding", {Form.ENVELOPE}),
        ("klap-signature", {Form.KLAP}),
        ("tpap-tag", {Form.TPAP}),
        ("timeout", set(Form)),
        ("code9999", {Form.LOGIN, Form.AES_HANDSHAKE, Form.AES_LOGIN}),
        ("code-1001", set()),
    ],
)
def test_faults_of_a_login(name: str, forms: set[Form]) -> None:
    """Test that a fault breaks the exchanges of a login of the forms it answers in.

    The AES login takes the code of unknown credentials for a lost session
    and knows nothing of the codes of a user name, a KLAP handshake refuses
    an account by its proof, and a handshake that carries no credential
    gets no refusal of credentials. The exchanges of a login answered in
    JSON also get the codes of a lost session and of a lockout, and so does
    the discover request posted to the root of a device for a lockout. A
    garble breaks the sessions of its form alone, an exception of the
    transport every exchange, and a code of a refused request none of a
    login.
    """
    assert {form for form in Form if applies(fault_named(name), _login(form))} == forms


def test_endless_page() -> None:
    """Test that every page of a list that never ends announces more than it serves.

    A page serves the entries of the device first, cut to the size of the
    pages of the list, then devices made up past its end, each under an
    identifier of its own, so that the client reads up to its limit of
    pages without ever holding more devices than a hub pairs.
    """
    edit = fault_named("sum-endless").edit
    assert edit is not None
    request = {"method": "get_child_device_list", "params": {"start_index": 0}}
    entries = [{"device_id": f"{index:040X}"} for index in range(7)]
    first = edit(request, {"result": {"start_index": 0, "child_device_list": entries}})
    last = edit(
        request,
        {
            "result": {
                "start_index": (start := ENDLESS_PAGE * (PAGE_LIMIT - 1)),
                "child_device_list": [],
            }
        },
    )

    assert first is not None
    assert last is not None
    assert first["result"] == {
        "start_index": 0,
        "child_device_list": entries[:ENDLESS_PAGE],
        "sum": ENDLESS_PAGE + 1,
    }
    made_up = [entry["device_id"] for entry in last["result"]["child_device_list"]]
    assert len(set(made_up)) == ENDLESS_PAGE
    assert all(len(device_id) == 40 for device_id in made_up)
    assert last["result"]["sum"] == start + ENDLESS_PAGE + 1 <= MAX_CHILDREN
    assert edit(request, {"result": {"device_id": "0"}}) is None


@pytest.mark.parametrize(
    ("name", "page"),
    [
        ("sum-larger", {"start_index": 0, "sum": 2 + SUM_EXCESS, "list": [1, 2]}),
        ("sum-smaller", {"start_index": 0, "sum": 1, "list": [1, 2]}),
        ("empty-page", {"start_index": 0, "sum": 2, "list": []}),
        ("index-wrong", {"start_index": 1, "sum": 2, "list": [1, 2]}),
        ("list-missing", {"start_index": 0, "sum": 2}),
        ("repeated", {"start_index": 0, "sum": 2, "list": [1, 1, 2]}),
    ],
)
def test_paging_faults(name: str, page: JsonObject) -> None:
    """Test that a fault of paging rewrites the page it finds, and nothing else of it."""
    edit = fault_named(name).edit
    assert edit is not None
    answer = {"result": {"start_index": 0, "sum": 2, "list": [1, 2]}}

    assert edit({"method": "get_child_device_list"}, answer) == {"result": page}


def test_garbled_ciphertexts() -> None:
    """Test that each garble leaves a ciphertext the keys of its session cannot read.

    An envelope cut short is no longer made of whole blocks, one whose
    padding was broken decrypts to a padding longer than a block, and one
    sealed under another key does not decrypt under the key of the session.
    A KLAP message keeps its length but not its signature, and a SPAKE2+
    frame its sequence number but not its tag.
    """
    key, vector = bytes(range(16)), bytes(range(16, 32))
    envelope = dumps(
        {
            "error_code": 0,
            "result": {
                "response": b64encode(
                    aes_cbc_encrypt(key, vector, b'{"error_code":0,"result":{}}')
                ).decode()
            },
        }
    ).encode()
    message = bytes(range(64))

    for name in ("envelope-cut", "envelope-padding", "envelope-foreign"):
        garble = fault_named(name).garble
        assert garble is not None
        ciphertext = b64decode(loads(garble(envelope))["result"]["response"])
        assert len(ciphertext) % CIPHER_BLOCK == (name == "envelope-cut") * 15
        with pytest.raises(ValueError):
            aes_cbc_decrypt(key, vector, ciphertext)
    for name, kept in (
        ("klap-cut", message[:-1]),
        ("klap-signature", message[1:]),
        ("tpap-cut", message[:-1]),
        ("tpap-tag", message[:-1]),
    ):
        garble = fault_named(name).garble
        assert garble is not None
        garbled = garble(message)
        assert garbled != message
        assert kept in garbled


# Address of the device of the tests of the fault plan, at its root and at
# the path of a session, as a camera takes them.
ROOT: Final = URL("https://192.0.2.10:443")
SESSION: Final = URL("https://192.0.2.10:443/stok=0123/ds")


def _plan(aioclient_mock: AiohttpClientMocker) -> tuple[FaultPlan, FakeDevice]:
    """Return a fault plan on a camera that answers every request in clear.

    The login is granted without credentials, and every request of the
    session goes to the device as it is.
    """
    device = FakeDevice(responses={"getA": {"a": 1}, "getB": {"b": 2}})
    plan = FaultPlan(aioclient_mock, device)

    async def answer(method: str, url: URL, data: bytes) -> AiohttpClientMockResponse:
        """Grant a login, or let the device answer a request of the session."""
        return AiohttpClientMockResponse(
            method,
            url,
            json={"error_code": 0, "result": {"stok": "0123"}}
            if url == ROOT
            else plan.device.handle(loads(data)),
        )

    aioclient_mock.post(ROOT, side_effect=answer)
    aioclient_mock.post(SESSION, side_effect=answer)
    return plan, device


async def _exchange(aioclient_mock: AiohttpClientMocker, url: URL, request: Any) -> Any:
    """Send a request through the HTTP mock and return the decoded answer."""
    return loads(
        (
            await aioclient_mock.match_request(
                "post", url, data=dumps(request).encode()
            )
        ).response
    )


async def test_fault_answers_a_login(aioclient_mock: AiohttpClientMocker) -> None:
    """Test that refused credentials answer a login exchange in place of the device.

    The login gets the code without reaching the device, the step is
    recorded under the form of a login, and the fault is spent.
    """
    plan, device = _plan(aioclient_mock)
    login = {"method": "login", "params": {"username": "admin"}}
    with plan.record() as steps:
        plan.inject(0, fault_named("code-1501"))
        refused = await _exchange(aioclient_mock, ROOT, login)
        granted = await _exchange(aioclient_mock, ROOT, login)

    assert refused == {"error_code": -1501}
    assert granted["result"] == {"stok": "0123"}
    assert [step.form for step in steps] == [Form.LOGIN, Form.LOGIN]
    assert plan.fired == steps[0]
    assert not device.calls


async def test_fault_for_good_and_sticky_fault(
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test that a fault without an index breaks every step, and a sticky one sticks.

    A fault armed for good breaks every request from then on, and fired
    names the first. A sticky fault aimed at a step that carries nothing it
    breaks is never injected; aimed at one that does, it also breaks the
    later steps it applies to, until the recording ends.
    """
    plan, _ = _plan(aioclient_mock)
    refusal = fault_named("code-99999")
    plan.inject(None, refusal)
    answers = [
        await _exchange(aioclient_mock, SESSION, {"method": method})
        for method in ("getA", "getB")
    ]
    assert answers == [{"error_code": -99999}] * 2
    assert plan.fired is not None
    assert plan.fired.index == 0

    plan.device.set("getChildDeviceList", {"start_index": 0, "child_device_list": []})
    page = {"method": "getChildDeviceList", "params": {"start_index": 0}}
    with plan.record():
        plan.inject(0, fault_named("sum-endless"))
        unlisted = await _exchange(aioclient_mock, SESSION, {"method": "getA"})
    assert unlisted == {"result": {"a": 1}, "error_code": 0}
    assert plan.fired is None
    with plan.record():
        plan.inject(1, fault_named("sum-endless"))
        await _exchange(aioclient_mock, SESSION, {"method": "getA"})
        pages = [await _exchange(aioclient_mock, SESSION, page) for _ in range(2)]
    after = await _exchange(aioclient_mock, SESSION, page)

    assert [len(answer["result"]["child_device_list"]) for answer in pages] == [
        ENDLESS_PAGE
    ] * 2
    assert plan.fired is not None
    assert plan.fired.index == 1
    assert after["result"] == {"start_index": 0, "child_device_list": [], "sum": 0}
