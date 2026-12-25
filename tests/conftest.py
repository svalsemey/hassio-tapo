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

The encryption fixture reads the login scheme a fixture names, and otherwise
takes the one of the family of the device. A test that sets up every fixture
parametrises with fixtures_to_set_up(), which leaves out PENDING_FIXTURES:
the fixtures of devices the integration does not set up yet, which the tests
of FakeDevice and of the corpus still use.

Two checks are shared by the tests that set up whole entries. The helper
async_set_up_entities sets an entry up with the platforms of the test and
returns its entities, after checking what every platform test needs: no
record at warning level or above but those Home Assistant writes for any
custom integration, every entity of a device paired with a hub on that
device, linked to the hub, and no state that changes when an unchanged
device is read again. The secret_hunt fixture records the integration at
debug level and fails the test on a record that holds a secret of the test,
a session token, a key, a position or an account, a secret one of the wire
fakes of the test exchanged with the client, or what the integration wrote
that the diagnostics must not show of the simulated device but its names,
and on a message of the integration that ends with a period; the log_hunt
fixture adds to it a failure on a record at warning level or above that
those allowances do not cover. Every test of a platform module, named test_
and the platform, is hunted for secrets whatever it asks for. Each fixture
that builds a wire fake lists it in wires, where the hunt finds it, and a
test that builds another one lists it there too. The diagnostics tests
search their output for the same sensitive values of a fixture, which
sensitive_values collects for both.

The concurrency scenarios hold requests at a gate of the simulated device,
wait for them there through until_held, and end by checking through
unlocked that no query still holds the gate of a device or the lock of a
transport: it is the one place the tests read that lock, which the
transport keeps to itself.

A test that needs every run of a scenario to send its requests in one order
runs under jobs_in_order, which hands the outcome of every job of a worker
thread over at the next turn of the event loop however fast the thread
runs. quick_thread and slow_thread stand for the two extremes of that speed.

The property tests run under the Hypothesis profile HYPOTHESIS_PROFILE names:
default for a developer, ci for the deterministic checks of a change and
nightly for the long run that looks further.
"""

import asyncio
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from collections.abc import (
    AsyncGenerator,
    Callable,
    Generator,
    Iterable,
    Iterator,
    Sequence,
)
from concurrent.futures import Executor, Future, ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager, suppress
from datetime import timedelta
from functools import partial
from itertools import count
import logging
import os
import re
from time import sleep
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
    TapoKasaDevice,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaQuery,
    TapoKasaRingListener,
    TapoKasaTransport,
    as_object,
    device_kind,
    probe,
    protocol,
    tpap,
    unknown,
)
from custom_components.tapo_kasa.client.const import (
    DEFAULT_RETRIES,
    INVALID_PARAMS_CODES,
    METHOD_CODES,
)
from custom_components.tapo_kasa.client.crypto import md5_hex, sha1_hex, sha256_hex
from custom_components.tapo_kasa.const import (
    CONF_CONNECTION,
    CONF_KIND,
    CONF_STREAM_PASSWORD,
    CONF_STREAM_USERNAME,
    DOMAIN,
    UPDATE_INTERVAL,
)
from custom_components.tapo_kasa.events import TapoKasaEventManager
from freezegun.api import FrozenDateTimeFactory
from hypothesis import settings
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.components.camera import CameraEntityStateAttribute
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_PICTURE,
    CONF_DEVICE_ID,
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import format_mac

from .fake_device import ALL_FIXTURES, UNKNOWN_METHOD, FakeDevice, FakeSelection
from .wire_aes import LOGIN as AES_LOGIN, AesWire
from .wire_discovery import DiscoveryWire
from .wire_klap import KlapWire
from .wire_media import MediaWire
from .wire_onvif import (
    PASSWORD as CAMERA_PASSWORD,
    USERNAME as CAMERA_USERNAME,
    OnvifWire,
)
from .wire_passthrough import HOST, PASSWORD, PassthroughWire
from .wire_ring import PAYLOAD as RING_PAYLOAD, RingWire
from .wire_tpap import TpapWire

# Names of the test modules of the platforms of the integration, every test
# of which is hunted for secrets in the log.
PLATFORM_MODULES: Final = frozenset(
    f"test_{platform}" for platform in _INTEGRATION_PLATFORMS
)

# Fixed entry id, so the unique ids in the snapshots stay stable.
ENTRY_ID: Final = "01KTAPOKASATESTENTRY000001"

# Account of the simulated devices that log in with a TP-Link account, never
# the one of a real person.
ACCOUNT: Final = "user@example.com"

# Fixture loaded unless a test names another one: a mains powered pan and tilt
# camera with every feature.
DEFAULT_FIXTURE: Final = "camera_c225"

# Fixture of a hub, identifier of the battery powered camera paired with it,
# under which the hub relays to that camera, and identifier of the sub-GHz
# temperature and humidity sensor paired with it.
HUB_FIXTURE: Final = "hub_h200"
HUB_CAMERA_ID: Final = "802D2F3325F8A1F69C83DD4972D9FF8BCE079977"
HUB_SENSOR_ID: Final = "802EA55F6592B323B0EB979D4AF24FCC71C1B443"

# Fixture of the camera hub that lists cameras apart from its child list, the
# identifiers of the two cameras it lists that way, and a synthetic identifier
# of a third camera such a hub may list apart.
GENERAL_HUB: Final = "hub_h500_cameras"
GARDEN_APART: Final = "31EDFC1AFB1D041D316CA25F9A97B4DA42E61E9A"
PORCH_APART: Final = "959FE68603372A05027E99645108E9211EE08FAA"
SHED_APART: Final = "7A" * 20

# Synthetic identifier of a device no hub lists, which the data of an entry
# of its own that holds a camera by its MAC address alone keep, as when a hub
# lists the camera under another identifier than the one the camera reports.
UNLISTED_ID: Final = "0D" * 20

# Error code of a request a device refuses and that no other attempt clears,
# and the one a camera answers for a method it does not have.
REFUSED: Final = -40209
NO_SUCH_METHOD: Final = UNKNOWN_METHOD[TapoKasaDialect.CAMERA]

# Codes by which a device refuses a request it does not know in its own
# answer, rather than in one a hub relays: the method lacking in either
# vocabulary, and the parameters, the arguments or the format it refuses.
REQUEST_REFUSALS: Final = METHOD_CODES | INVALID_PARAMS_CODES

# Code no device is known to answer, which no layer of the client handles.
UNKNOWN_CODE: Final = -99999

# Seconds a device announces before it accepts a login again.
SUSPENSION: Final = 1685

# Attempts the request layer makes of a read before its query fails.
ATTEMPTS: Final = DEFAULT_RETRIES + 1

# Logger of the base entity, which sends the writes of every platform.
ENTITY_LOGGER: Final = "custom_components.tapo_kasa.entity"

# Refusals in a row after which the client gives a read up, which takes its
# result out of the snapshot, and seconds after which it tries the read again.
GIVE_UP_REFUSALS: Final = 10
GIVEN_UP_RETRY: Final = timedelta(hours=1)

# Most refreshes give_up waits for, well beyond the sum of the holds before a
# read is given up, so that a read never refused fails the test.
_GIVE_UP_REFRESHES: Final = 100

# Refreshes a test makes an hour apart to show that a hub refusing a read
# for good is asked nothing more over that many hours.
HOURLY_REFRESHES: Final = 48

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

# Turns of the event loop a request takes at most to reach a gate of the
# simulated device.
TURNS: Final = 200

# Seconds a slow worker thread waits before it runs a job: far longer than
# the event loop takes to await the job it just handed over.
WORKER_PAUSE: Final = 0.05

# Handing of a job to a worker thread, kept as it is before a test patches it
# to make the thread quick or slow.
_SUBMIT: Final = ThreadPoolExecutor.submit

# Fixtures of the devices the integration does not set up yet: the tests that
# set up every fixture leave them out until the integration supports these
# devices and their snapshots are accepted.
PENDING_FIXTURES: Final = frozenset[str]()

# Hypothesis profiles: the default one for developers, a deterministic one for
# the checks of a change, which therefore never fail at random, and a long one
# for the nightly run, which prints the blob that replays a failure. None has
# a deadline, since the event loop of the tests runs in debug mode and the
# test processes share the processors. HYPOTHESIS_PROFILE selects one.
settings.register_profile("default", max_examples=100, deadline=None)
settings.register_profile(
    "ci", max_examples=200, derandomize=True, database=None, deadline=None
)
settings.register_profile(
    "nightly", max_examples=5000, database=None, deadline=None, print_blob=True
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))

# Wire fake of any of the login schemes.
type Wire = PassthroughWire | KlapWire | TpapWire | AesWire

# Records at warning level or above that Home Assistant and its dependencies
# write for any custom integration under test, by logger and start of the
# message: the notice of a custom integration, the one of a compression
# library without its accelerated variants in the test environment, and the
# step the debug mode of the event loop reports when it runs longer than a
# tenth of a second, on a loaded machine or when a test moves the frozen
# clock forward while the step runs.
ALLOWED_WARNINGS: Final = (
    ("homeassistant.loader", "We found a custom integration"),
    ("aiohttp_fast_zlib", ""),
    ("asyncio", "Executing <"),
)

# Attributes Home Assistant changes by itself on a schedule: the access token
# of a camera and the picture that names it.
RENEWED_ATTRIBUTES: Final = frozenset(
    {CameraEntityStateAttribute.ACCESS_TOKEN, ATTR_ENTITY_PICTURE}
)

# Logger of the integration, which the log hunt records at debug level.
INTEGRATION_LOGGER: Final = f"custom_components.{DOMAIN}"

# Start of the line the client logs of a read of the cameras a hub lists
# apart that failed.
APART_REFUSAL: Final = "Cameras listed apart not read"

# Passwords and accounts of the tests, never those of a real person.
TEST_PASSWORDS: Final = (PASSWORD, CAMERA_PASSWORD, "synthetic-password")
TEST_ACCOUNTS: Final = (ACCOUNT, CAMERA_USERNAME)

# Members of a fixture whose value is a secret, an account or a position,
# which no record may hold.
SECRET_MEMBERS: Final = frozenset(
    {
        "account",
        "bssid",
        "cnonce",
        "email",
        "key",
        "latitude",
        "longitude",
        "master_key",
        "nonce",
        "owner",
        "setup_code",
        "setup_payload",
        "stok",
        "token",
        "user_id",
    }
)

# Members of the login exchanges whose value is a secret of the session the
# login opens: the nonces of both sides, the shares and proofs of a SPAKE2+
# login, the digests and confirmations of the camera channel, the token
# granted, and the password digest and nonce of an ONVIF token.
LOGIN_MEMBERS: Final = frozenset(
    {
        "Nonce",
        "Password",
        "cnonce",
        "dev_confirm",
        "dev_random",
        "dev_salt",
        "dev_share",
        "device_confirm",
        "digest_passwd",
        "nonce",
        "stok",
        "user_confirm",
        "user_random",
        "user_share",
    }
)

# Values of the digest Authorization header of the media service that are
# secrets of the connection: the nonce of the client and the response that
# proves the password.
MEDIA_DIGEST_SECRETS: Final = re.compile(r'\b(?:cnonce|response)="([^"]*)"')

# Shortest value of a fixture searched for in the records and in the
# diagnostics: a shorter one, such as a coordinate of zero or a two letter
# region, is also the harmless text of any record and of unrelated members.
MIN_SECRET_LENGTH: Final = 4

# Members of a fixture whose value identifies the user, the network, the
# device, the place it is in or when it was set up.
SENSITIVE_MEMBERS: Final = frozenset(
    {
        "alias",
        "backup_wifi",
        "barcode",
        "bssid",
        "chn_alias",
        "chn_name",
        "connect_ssid",
        "current_ssid",
        "dev_id",
        "dev_name",
        "device_alias",
        "device_id",
        "device_name",
        "display_name",
        "end",
        "end_time",
        "eventId",
        "ext_addr",
        "fw_id",
        "gateway",
        "hw_desc",
        "hw_id",
        "ip",
        "ipaddr",
        "lastOnboardingTimestamp",
        "latitude",
        "local_ip",
        "local_time",
        "location",
        "longitude",
        "mac",
        "mac_list",
        "master_key",
        "matter_controller_leader_dev_id",
        "name",
        "netmask",
        "nickname",
        "oem_id",
        "onboarding_timestamp",
        "original_device_id",
        "owner",
        "parent_device_id",
        "region",
        "setup_code",
        "setup_payload",
        "short_addr",
        "ssid",
        "start",
        "start_time",
        "subg_phyid",
        "temp_sensor_device_id",
        "time_diff",
        "timezone",
        "user_id",
        "zone_id",
    }
)

# Sensitive members that hold the names a user gave a device and its parts,
# or the name of the product, by which the log names a device: the log hunt
# looks for every other sensitive value.
DISPLAY_MEMBERS: Final = frozenset(
    {
        "alias",
        "chn_alias",
        "chn_name",
        "dev_name",
        "device_alias",
        "device_name",
        "display_name",
        "name",
        "nickname",
    }
)

# Members of the entries whose name is a word of the firmware, which the
# diagnostics report on purpose: a component of a component list, and an
# alert event type, such as motion or people.
VOCABULARY_MEMBERS: Final = (
    frozenset({"name", "version"}),
    frozenset({"name", "enabled"}),
)

# Members of a case of a fixture answer chosen by the parameters of the
# request: the parameters are what the integration sends, not what the
# device answers.
CASE_MEMBERS: Final = frozenset({"params", "response"})

# Looks of a value that is sensitive whatever its member: hardware address,
# IPv4 address, hexadecimal identifier and e-mail address.
SENSITIVE_LOOKS: Final = re.compile(
    r"(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}"
    r"|(?:\d{1,3}\.){3}\d{1,3}"
    r"|[0-9A-Fa-f]{16,}"
    r"|[^@\s]+@[^@\s]+\.[^@\s]+"
)

# Formatter that renders the exception of a record as the log shows it.
_FORMATTER: Final = logging.Formatter()

# What a record shows of a session or a key, whatever the values of the test:
# a session token, in an answer or in the address of the requests of an AES
# session, a session cookie and a PEM block. The address is matched by its
# path, since the pictures of camera entities name an access token of Home
# Assistant in their query.
SECRET_LOOKS: Final = re.compile(
    r"stok[\"']?\s*[:=]\s*[\"']?[0-9A-Za-z]"
    r"|/app\?(?:\S*&)?token=[0-9A-Za-z]"
    r"|(?:TP_SESSIONID|TP_TOKEN|session_id)\s*="
    r"|-----BEGIN"
)


def fixtures_to_set_up(names: Iterable[str] = ALL_FIXTURES) -> list[str]:
    """Return the fixtures of a list the integration sets up, for a parametrisation."""
    return [name for name in names if name not in PENDING_FIXTURES]


def identity(device: FakeDevice) -> JsonObject:
    """Return what a simulated device answers about itself, in either dialect."""
    return device.identity


def _smart(encryption: TapoKasaEncryption, dialect: TapoKasaDialect | None) -> bool:
    """Tell whether the simulated device of a scheme speaks the SMART dialect.

    KLAP and AES devices always do; a TPAP device does when its dialect says
    so.
    """
    return encryption in (TapoKasaEncryption.KLAP, TapoKasaEncryption.AES) or (
        encryption is TapoKasaEncryption.TPAP and dialect is TapoKasaDialect.SMART
    )


def connection_of(
    encryption: TapoKasaEncryption, dialect: TapoKasaDialect | None = None
) -> TapoKasaConnection:
    """Return the connection parameters of the simulated device of a scheme.

    A device of the SMART dialect is reached on plain HTTP.
    """
    smart = _smart(encryption, dialect)
    return TapoKasaConnection(
        host=HOST,
        port=KLAP_PORT if smart else CAMERA_PORT,
        encryption=encryption,
        dialect=TapoKasaDialect.SMART if smart else TapoKasaDialect.CAMERA,
        https=not smart,
        login_version=2 if smart else None,
    )


def credentials_of(
    encryption: TapoKasaEncryption, dialect: TapoKasaDialect | None = None
) -> TapoKasaCredentials:
    """Return the account the test entry of the simulated device of a scheme logs in with.

    A device of the SMART dialect takes the e-mail address of the account,
    any other one the fixed name of the camera dialect.
    """
    return TapoKasaCredentials(
        username=ACCOUNT if _smart(encryption, dialect) else "admin",
        password=PASSWORD,
    )


def list_bare_addresses(chime: FakeDevice) -> None:
    """Make a chime list its doorbells in upper case without separators.

    Chimes of recent firmware list the doorbells paired with them so, and
    answer the ringtone settings of a doorbell asked by its address as they
    list it.
    """
    pairs, alarms = (
        chime.responses["get_pair_list"],
        chime.responses["get_chime_alarm_configure"],
    )
    assert isinstance(pairs, dict)
    assert isinstance(alarms, FakeSelection)
    chime.set(
        "get_pair_list",
        {"mac_list": [bare_address(mac) for mac in pairs["mac_list"]]},
    )
    chime.set(
        "get_chime_alarm_configure",
        FakeSelection(
            *(
                ({"mac": bare_address(pattern["mac"])}, response)
                for pattern, response in alarms.cases
            )
        ),
    )


def bare_address(mac: str) -> str:
    """Return a MAC address in upper case without separators."""
    return mac.replace("-", "").replace(":", "").upper()


def stored_identity(device: FakeDevice) -> dict[str, str]:
    """Return what the config flow stores of a simulated device: its kind and identifier.

    The kind follows from the family the device announces, read and turned
    into a kind as the client does, so that every device the client drives
    has one; a device of a family the client does not drive raises
    TapoKasaUnsupportedError, as its login does.
    """
    info = identity(device)
    return {
        CONF_KIND: device_kind(
            info.get("device_type") or info.get("type") or "", device.dialect
        ).value,
        CONF_DEVICE_ID: device.device_id,
    }


def entry_data(
    device: FakeDevice, encryption: TapoKasaEncryption, **overrides: Any
) -> dict[str, Any]:
    """Return the data of the entry of a simulated device, as the config flow creates it.

    The device is reached behind a login scheme in the dialect it speaks,
    and the data keep the kind and the identifier it reports, as the login
    of the config flow stores them. An override replaces the value of its
    key, and an override of None leaves the key out, for a test that needs
    an entry without it. The identity of a device whose kind and identifier
    are both overridden is not read, since a device no config flow adds,
    such as one that answers no identity, has none to read.
    """
    credentials = credentials_of(encryption, device.dialect)
    return {
        key: value
        for key, value in {
            CONF_HOST: HOST,
            CONF_USERNAME: credentials.username,
            CONF_PASSWORD: credentials.password,
            CONF_CONNECTION: {
                key: value
                for key, value in connection_of(encryption, device.dialect)
                .as_dict()
                .items()
                if key != CONF_HOST
            },
            **(
                {}
                if overrides.keys() >= {CONF_KIND, CONF_DEVICE_ID}
                else stored_identity(device)
            ),
            **overrides,
        }.items()
        if value is not None
    }


@pytest.fixture(name="wires")
def wires_fixture() -> list[object]:
    """Return the wire fakes of the test, which the log hunt reads at its end.

    Each fixture that builds a wire fake lists it here, whenever it is set
    up, and a test that builds another one lists it as well.
    """
    return []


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
    """Remove the pauses the request layer makes before it tries a query again.

    Tests that reach a device through a request layer they do not build ask
    for this fixture, so that a retried query does not wait for real.
    """
    with (
        patch.object(protocol, "RETRY_PAUSE", 0),
        patch.object(protocol, "CONNECTION_PAUSE", 0),
    ):
        yield


@pytest.fixture(name="discovery")
def discovery_fixture(wires: list[object]) -> Generator[DiscoveryWire]:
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
        wires.append(wire)
        yield wire


@pytest.fixture(name="ring_port")
def ring_port_fixture(
    discovery: DiscoveryWire, wires: list[object]
) -> Generator[RingWire]:
    """Replace the ring socket of the doorbells by a fake one, without any debounce.

    The datagram endpoints of the event loop are already replaced for the
    discovery, which keeps the endpoints that are not on the ring port.
    """
    wires.append(port := RingWire(asyncio.BaseEventLoop.create_datagram_endpoint))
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


@pytest.fixture(autouse=True)
def forget_unknown_values() -> None:
    """Forget the unknown values a previous test logged.

    They are remembered for the whole process, so that a test would
    otherwise not see the log of a value another test logged before it.
    """
    unknown._log_once.cache_clear()


@pytest.fixture(name="fixture_name")
def fixture_name_fixture() -> str:
    """Return the name of the fixture file the simulated device is loaded from."""
    return DEFAULT_FIXTURE


@pytest.fixture(name="fake_device")
def fake_device_fixture(fixture_name: str) -> FakeDevice:
    """Return the simulated device, with the devices paired with it."""
    return FakeDevice.load(fixture_name)


def encryption_of(device: FakeDevice) -> TapoKasaEncryption:
    """Return the login scheme of a simulated device.

    It is the one its fixture names, or else the one of its family.
    """
    if device.encryption is not None:
        return TapoKasaEncryption(device.encryption)
    return (
        TapoKasaEncryption.KLAP
        if device.dialect is TapoKasaDialect.SMART
        else TapoKasaEncryption.PASSTHROUGH
    )


def wire_of(
    aioclient_mock: AiohttpClientMocker,
    device: FakeDevice,
    encryption: TapoKasaEncryption,
    host: str = HOST,
) -> Wire:
    """Register a simulated device on the HTTP mock at a host, behind a login scheme."""
    match encryption:
        case TapoKasaEncryption.KLAP:
            return KlapWire(
                aioclient_mock,
                device,
                TapoKasaCredentials(username=ACCOUNT, password=PASSWORD),
                base=f"http://{host}",
            )
        case TapoKasaEncryption.AES:
            return AesWire(
                aioclient_mock,
                device,
                TapoKasaCredentials(username=ACCOUNT, password=PASSWORD),
                host=host,
                login_version=device.login_version,
            )
        case TapoKasaEncryption.TPAP:
            return TpapWire(
                aioclient_mock,
                device,
                host=host,
                password=PASSWORD,
                dialect=device.dialect,
                username=ACCOUNT,
            )
    return PassthroughWire(aioclient_mock, device, host=host)


@pytest.fixture(name="encryption")
def encryption_fixture(fake_device: FakeDevice) -> TapoKasaEncryption:
    """Return the login scheme of the simulated device."""
    return encryption_of(fake_device)


@pytest.fixture(name="wire")
def wire_fixture(
    aioclient_mock: AiohttpClientMocker,
    fake_device: FakeDevice,
    encryption: TapoKasaEncryption,
    wires: list[object],
) -> Wire:
    """Register the simulated device on the HTTP mock, behind its login scheme."""
    wires.append(wire := wire_of(aioclient_mock, fake_device, encryption))
    return wire


@pytest.fixture(name="camera_wire")
def camera_wire_fixture(wire: Wire) -> PassthroughWire:
    """Return the wire fake of a device of the camera HTTPS channel.

    Tests ask for it to make the logins or the sessions of the device fail.
    """
    assert isinstance(wire, PassthroughWire)
    return wire


@pytest.fixture(name="onvif")
def onvif_fixture(
    aioclient_mock: AiohttpClientMocker, wires: list[object]
) -> OnvifWire:
    """Return the ONVIF side of the simulated camera.

    A test that asks for it lets the event manager of the entry run.
    """
    wires.append(wire := OnvifWire(aioclient_mock, host=HOST))
    return wire


@pytest.fixture
def no_idle_pause() -> Generator[None]:
    """Let the event manager pull again at once after a pull that brought nothing."""
    with patch.object(events, "_IDLE_PAUSE", 0):
        yield


@pytest.fixture(name="media_wire")
async def media_wire_fixture(wires: list[object]) -> AsyncGenerator[MediaWire]:
    """Return the media service of the simulated device, served in memory."""
    async with MediaWire(password=PASSWORD) as wire:
        wires.append(wire)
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


def config_entry_of(
    device: FakeDevice,
    encryption: TapoKasaEncryption,
    *,
    stream_account: bool = False,
    options: dict[str, Any] | None = None,
) -> MockConfigEntry:
    """Return the config entry of a simulated device, as the config flow creates it.

    The entry is known by the MAC address the device reports, under the name
    it reports, and keeps the data entry_data gives, with the camera account
    when asked.
    """
    return MockConfigEntry(
        domain=DOMAIN,
        entry_id=ENTRY_ID,
        unique_id=format_mac((info := identity(device))["mac"]),
        title=info.get("device_alias") or b64decode(info["nickname"]).decode(),
        data=entry_data(
            device, encryption, **(STREAM_ACCOUNT if stream_account else {})
        ),
        options=options or {},
    )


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
        yield config_entry_of(
            fake_device, encryption, stream_account=stream_account, options=options
        )


async def setup_integration(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Add a config entry to Home Assistant and set it up."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def entered_states(entry: MockConfigEntry) -> list[ConfigEntryState]:
    """Return the states the entry enters from now on, in order.

    The list grows with every change of state, so that it holds each setup
    Home Assistant starts, those it tries again included, whether or not
    the setup sends anything to the device, and the unload and removal of
    the entry.
    """
    states: list[ConfigEntryState] = []
    entry.async_on_state_change(lambda: states.append(entry.state))
    return states


def state_of(hass: HomeAssistant, entity_id: str) -> str:
    """Return the state of an entity that exists."""
    assert (state := hass.states.get(entity_id)) is not None
    return state.state


def _allowed(record: logging.LogRecord) -> bool:
    """Tell whether an allowance covers a record, whatever its level."""
    return any(
        record.name == name and record.getMessage().startswith(start)
        for name, start in ALLOWED_WARNINGS
    )


def unexpected_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the records at warning level or above that no allowance covers.

    The records of the setup of the test and of the test itself are read.
    """
    return [
        f"{record.name}: {record.getMessage()}"
        for record in (*caplog.get_records("setup"), *caplog.get_records("call"))
        if record.levelno >= logging.WARNING and not _allowed(record)
    ]


def logged(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return the records of the test that no allowance covers.

    A test reads its records through this helper, logged_messages or
    logged_text whenever it checks every record, those of a level, or those
    that hold a single word: the debug mode of the event loop reports a slow
    step at any time on a loaded machine, and the report names the
    coroutines and the callbacks of the step, the test itself among them.
    """
    return [record for record in caplog.records if not _allowed(record)]


def logged_messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the message of each record of the test that no allowance covers."""
    return [record.getMessage() for record in logged(caplog)]


def logged_text(caplog: pytest.LogCaptureFixture) -> str:
    """Return the text of the records of the test that no allowance covers.

    Each record is formatted as the capture formats it, so the text holds the
    traceback a record carries as well.
    """
    return "".join(f"{caplog.handler.format(record)}\n" for record in logged(caplog))


def apart_refusals(caplog: pytest.LogCaptureFixture) -> list[int]:
    """Return the level of every logged failure to read the cameras listed apart."""
    return [
        record.levelno
        for record in caplog.records
        if record.name.startswith(INTEGRATION_LOGGER)
        and record.getMessage().startswith(APART_REFUSAL)
    ]


def _states(hass: HomeAssistant) -> dict[str, tuple[str, dict[str, Any]]]:
    """Return the state and the attributes of every entity.

    The access token of a camera, which its picture names as well, is left
    out: Home Assistant renews it every few minutes, whatever the device.
    """
    return {
        state.entity_id: (
            state.state,
            {
                name: value
                for name, value in state.attributes.items()
                if name not in RENEWED_ATTRIBUTES
            },
        )
        for state in hass.states.async_all()
    }


async def async_set_up_entities(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    entry: MockConfigEntry,
) -> list[er.RegistryEntry]:
    """Set a config entry up and return its entities, checked for every platform.

    The entry is set up with the platforms of the test. Nothing is logged at
    warning level or above but what ALLOWED_WARNINGS allows, every entity
    belongs to the device whose identifier starts its unique id, a device
    paired with a hub is linked to the hub, and reading the unchanged
    devices again changes no state.

    The devices are read again at the usual interval, then in rounds of
    the longest interval of the coordinators of the entry: a device paired
    with a hub, or on battery, sends its own reads only from its first
    scheduled refresh on, and a hub lets one device at a time send them.
    Those reads may bring the entities of the values only they hold, but
    change no state already shown. The rounds go on, at least one per
    coordinator, until one changes nothing at all, which comes since each
    other round brings an entity.
    """
    await setup_integration(hass, entry)
    shown = _states(hass)
    await advance(hass, freezer)
    assert _states(hass) == shown

    coordinators = entry.runtime_data.coordinators
    slowest = max(coordinator.update_interval for coordinator in coordinators.values())
    for rounds in count(1):
        await advance(hass, freezer, slowest)
        now = _states(hass)
        assert {entity_id: now.get(entity_id) for entity_id in shown} == shown
        if now == shown and rounds >= len(coordinators):
            break
        shown = now

    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    owners = {
        identifier: device
        for device in devices
        for domain, identifier in device.identifiers
        if domain == DOMAIN
    }
    root = owners[entry.entry_id]
    assert not unexpected_warnings(caplog)
    assert [device.name for device in devices if device is not root] == [
        device.name for device in devices if device.via_device_id == root.id
    ]
    assert {entity.entity_id: entity.device_id for entity in entities} == {
        entity.entity_id: owners[
            max(
                (
                    identifier
                    for identifier in owners
                    if entity.unique_id.startswith(f"{identifier}_")
                ),
                key=len,
            )
        ].id
        for entity in entities
    }
    return entities


def _password_forms(password: str) -> Iterator[str]:
    """Yield a password and the forms in which a login may carry it."""
    yield password
    yield b64encode(password.encode()).decode()
    for form in (md5_hex, sha1_hex, sha256_hex):
        yield (lower := form(password))
        yield lower.upper()
        yield b64encode(lower.encode()).decode()


def _decoded(value: str) -> Iterator[str]:
    """Yield a value, and what it decodes to when it is Base64 text."""
    yield value
    with suppress(Base64Error, UnicodeDecodeError, ValueError):
        yield b64decode(value, validate=True).decode()


def _member_values(
    content: object, members: frozenset[str], member: str = ""
) -> Iterator[str]:
    """Yield the values some content holds under any of some members, at any depth."""
    if isinstance(content, dict):
        for key, value in content.items():
            yield from _member_values(value, members, key)
    elif isinstance(content, list | tuple):
        for value in content:
            yield from _member_values(value, members, member)
    elif member in members and content not in (None, "", 0, False):
        yield str(content)


def _secret_values(content: object) -> Iterator[str]:
    """Yield the values a fixture holds under a secret member, in every form."""
    return (
        form
        for value in _member_values(content, SECRET_MEMBERS)
        for form in _decoded(value)
    )


def sensitive_texts(
    data: object,
    members: frozenset[str] = SENSITIVE_MEMBERS,
    *,
    sensitive: bool = False,
) -> Iterator[str]:
    """Yield the texts of a fixture that must not leave the integration.

    Those are the texts under one of the members given, at any depth, and
    the texts and member names of a sensitive look anywhere. The names of a
    component list or of an alert event type are words of the firmware, and
    the parameters of a case of a selection are what the integration sends,
    so neither is yielded.
    """
    if isinstance(data, dict):
        if data.keys() in VOCABULARY_MEMBERS:
            return
        if data.keys() == CASE_MEMBERS:
            yield from sensitive_texts(data["response"], members, sensitive=sensitive)
            return
        for key, value in data.items():
            if SENSITIVE_LOOKS.fullmatch(key):
                yield key
            yield from sensitive_texts(
                value, members, sensitive=sensitive or key in members
            )
    elif isinstance(data, list):
        for item in data:
            yield from sensitive_texts(item, members, sensitive=sensitive)
    elif isinstance(data, str) and (sensitive or SENSITIVE_LOOKS.fullmatch(data)):
        yield data


def sensitive_forms(text: str) -> set[str]:
    """Return the forms under which a sensitive text could show up, in lower case.

    A hardware address is written with either separator or none, and the
    names a device encodes in Base64 are also searched for decoded.
    """
    return {
        form.lower()
        for form in (
            *_decoded(text),
            text.replace("-", ":"),
            text.replace(":", "-"),
            re.sub("[:-]", "", text),
        )
        if len(form) >= MIN_SECRET_LENGTH
    }


def sensitive_values(
    content: object, members: frozenset[str] = SENSITIVE_MEMBERS
) -> set[str]:
    """Return every form of the texts of a fixture that must not leave the integration."""
    return {
        form
        for text in sensitive_texts(content, members)
        for form in sensitive_forms(text)
    }


def pattern_of(values: Iterable[str]) -> re.Pattern[str]:
    """Return the pattern that finds any of some values standing whole in a text.

    A value counts only where no letter or digit comes right before or after
    it, so that an address is not found inside a longer one. Texts are
    searched in lower case, the case sensitive_forms gives. The pattern of
    no value finds nothing.
    """
    return re.compile(
        rf"(?<![a-z0-9])(?:{'|'.join(map(re.escape, values)) or '(?!)'})(?![a-z0-9])"
    )


def _content(response: object) -> object:
    """Return what a response of a simulated device answers, as a fixture writes it.

    A selection gives the responses of its cases and a list each of its
    responses. A callable gives nothing, as what it answers is only known
    once it is called.
    """
    if isinstance(response, FakeSelection):
        return [_content(case) for _, case in response.cases]
    if isinstance(response, list):
        return [_content(item) for item in response]
    return None if callable(response) else response


def _device_content(device: FakeDevice) -> JsonObject:
    """Return the data of a simulated device and of its children, as a fixture holds it.

    The answers, the answer to the UDP discovery and the trigger log are
    read as they are now, so that what a test changed in them counts.
    """
    return {
        "responses": {
            method: _content(response) for method, response in device.responses.items()
        },
        "discovery": device.discovery,
        "trigger_logs": device.trigger_logs,
        "children": {
            device_id: _device_content(child)
            for device_id, child in device.children.items()
        },
    }


def _identifiers(content: object) -> set[str]:
    """Return every form of what simulated devices hold that no record may show.

    Those are the sensitive values the diagnostics must not show either,
    but for the names of the devices and of their parts and the address of
    the test entry, by which the log names a device.
    """
    return sensitive_values(
        content, SENSITIVE_MEMBERS - DISPLAY_MEMBERS
    ) - sensitive_forms(HOST)


def _byte_forms(data: bytes) -> Iterator[str]:
    """Yield the forms under which bytes of a session could show up in a record.

    Those are their hexadecimal digits in either case, their Base64 text,
    their representation, which a record renders a bytes argument as, and
    the text they encode when it is UTF-8.
    """
    yield (digits := data.hex())
    yield digits.upper()
    yield b64encode(data).decode()
    yield repr(data)
    with suppress(UnicodeDecodeError):
        yield data.decode()


def _encoded_forms(text: str) -> Iterator[str]:
    """Yield a text of a login, and the forms of the bytes it holds in Base64."""
    yield text
    with suppress(ValueError):
        yield from _byte_forms(b64decode(text, validate=True))


def _login_values(content: object) -> Iterator[str]:
    """Yield the values of login exchanges that are session secrets, in every form."""
    return (
        form
        for value in _member_values(content, LOGIN_MEMBERS)
        for form in _encoded_forms(value)
    )


def _wire_password(wire: object) -> str | None:
    """Return the password the device of a wire fake holds, None without one."""
    match wire:
        case PassthroughWire() | KlapWire() | AesWire() | TpapWire():
            return wire.credentials.password
        case OnvifWire() | MediaWire():
            return wire.password
    return None


def _session_secrets(wire: object) -> Iterator[str]:
    """Yield the secrets of the sessions a wire fake opened with the client.

    Those are the token, the key, the vector and the tag key of every
    session of the camera channel with the nonces, digests and confirmations
    of its logins; the seeds, the proofs, the session id, the account hash,
    the key, the vector prefix and the signing prefix of every KLAP session;
    the cookie, the key, the vector and the token of every AES session with
    the digests its logins carried; the shares, proofs and nonces of the
    SPAKE2+ login steps with the tokens they granted and the key and the
    nonce prefix of every session they opened; the password digest and the
    nonce of every ONVIF token; the nonces, the digest and the payload key
    and vector of every connection of the media service; and what a ring
    datagram carries, which the client never reads. A session the device
    forgot counts as well.
    """
    match wire:
        case PassthroughWire():
            yield from _login_values((wire.logins, wire.login_replies))
            for session in wire.sessions:
                yield session.stok
                if (keys := session.keys) is not None:
                    yield keys.tag_key
                    yield from _byte_forms(keys.key)
                    yield from _byte_forms(keys.vector)
        case KlapWire():
            yield from (
                form
                for exchange in wire.exchanges
                if exchange.name != "request"
                for part in (exchange.body, exchange.answer)
                if len(part) >= MIN_SECRET_LENGTH
                for form in _byte_forms(part)
            )
            for session in wire.sessions:
                if session.session_id is not None:
                    yield session.session_id
                for part in (
                    session.client_seed,
                    session.device_seed,
                    session.proof(wire.version, client=False),
                    session.proof(wire.version, client=True),
                    session.auth,
                    session.key,
                    session.iv_prefix,
                    session.signing_prefix,
                ):
                    yield from _byte_forms(part)
        case AesWire():
            for session in wire.sessions:
                yield session.cookie
                for part in (session.key, session.vector, session.key + session.vector):
                    yield from _byte_forms(part)
                if session.token is not None:
                    yield session.token
            yield from (
                value
                for exchange in wire.exchanges
                if exchange.kind == AES_LOGIN and exchange.inner is not None
                for value in as_object(exchange.inner.get("params")).values()
                if isinstance(value, str)
            )
        case TpapWire():
            yield from _login_values(
                [(exchange.params, exchange.answer) for exchange in wire.exchanges]
            )
            for session in wire.sessions:
                yield session.token
                yield from _byte_forms(session.key)
                yield from _byte_forms(session.nonce_prefix)
        case OnvifWire():
            yield from _login_values([call.token for call in wire.calls])
        case MediaWire():
            yield wire.nonce
            yield wire.key_nonce
            for connection in wire.connections:
                for head in connection.heads:
                    yield from MEDIA_DIGEST_SECRETS.findall(
                        head.get("authorization", "")
                    )
                if connection.form is not None:
                    for part in connection.key():
                        yield from _byte_forms(part)
        case RingWire():
            yield from _byte_forms(RING_PAYLOAD)


def _wire_secrets(wire: object) -> Iterator[str]:
    """Yield the secrets a wire fake exchanged with the client, in every form.

    Those are the password the device holds, in every form a login carries
    it, and the secrets of the sessions it opened.
    """
    if (password := _wire_password(wire)) is not None:
        yield from _password_forms(password)
    yield from _session_secrets(wire)


def _wire_content(wire: object) -> Iterator[JsonObject]:
    """Yield what a wire fake holds of its device, as fixtures hold it.

    A device answers the discovery with its description, the document it
    encrypts next to it and the system information of the first Kasa
    generation. A device behind a login scheme holds the data of itself and
    of its children, which covers a device a test adds next to the one of
    its fixtures.
    """
    match wire:
        case DiscoveryWire():
            yield from (
                document
                for document in (wire.result, wire.secret, wire.legacy)
                if document is not None
            )
        case PassthroughWire() | KlapWire() | AesWire() | TpapWire():
            yield _device_content(wire.device)


def _exception(record: logging.LogRecord) -> str:
    """Return the exception of a record as the log shows it, empty without one."""
    return _FORMATTER.formatException(record.exc_info) if record.exc_info else ""


def _rendered(record: logging.LogRecord) -> str:
    """Return a record as the log shows it, its arguments and exception rendered."""
    return " ".join((record.getMessage(), _exception(record)))


def _written(record: logging.LogRecord) -> str:
    """Return what the integration wrote in a record, in lower case.

    That is the whole of a record of the integration, and the exception of
    a record of Home Assistant or of a library, which may come from the
    integration. Their own messages name the devices of the registries by
    the identifiers the integration gave them, which is theirs to log.
    """
    return (
        _rendered(record)
        if record.name.startswith(INTEGRATION_LOGGER)
        else _exception(record)
    ).lower()


def log_leaks(
    records: Sequence[logging.LogRecord],
    device: FakeDevice | None = None,
    wire: object = None,
) -> list[str]:
    """Return the records that hold a secret, and the messages that end with a period.

    The wire fakes come as one, or as a list or a tuple of them. A secret
    is a password of the tests in any form a login carries it, an account,
    a session token, cookie or key, a secret, account or position of the
    fixture of the device or of its children or of what a wire fake holds
    of its device, or a secret a wire fake exchanged. An identifier
    of those devices as _identifiers lists them counts in what the
    integration wrote, in any letter case, standing whole. Only the
    messages of the integration are held to the house style.
    """
    wires = wire if isinstance(wire, list | tuple) else (wire,)
    content = [
        *(() if device is None else (_device_content(device),)),
        *(document for each in wires for document in _wire_content(each)),
    ]
    secrets = {
        secret
        for secret in (
            *(
                form
                for password in TEST_PASSWORDS
                for form in _password_forms(password)
            ),
            *TEST_ACCOUNTS,
            *(
                form
                for account in TEST_ACCOUNTS
                for form in (md5_hex(account), sha1_hex(account))
            ),
            *_secret_values(content),
            *(secret for each in wires for secret in _wire_secrets(each)),
        )
        if len(secret) >= MIN_SECRET_LENGTH
    }
    identifiers = pattern_of(_identifiers(content))
    return [
        *(
            text
            for record in records
            if SECRET_LOOKS.search(text := _rendered(record))
            or any(secret in text for secret in secrets)
            or identifiers.search(_written(record))
        ),
        *(
            record.msg
            for record in records
            if record.name.startswith(INTEGRATION_LOGGER)
            and isinstance(record.msg, str)
            and record.msg.rstrip().endswith(".")
        ),
    ]


def hunted_leaks(
    request: pytest.FixtureRequest,
    caplog: pytest.LogCaptureFixture,
    wires: Sequence[object],
) -> list[str]:
    """Return what log_leaks finds in the records of a test so far.

    The records of the setup of the test and of the test itself are hunted
    against the simulated device among the fixtures the test was given, and
    against the wire fakes listed for it.
    """
    return log_leaks(
        (*caplog.get_records("setup"), *caplog.get_records("call")),
        request.node.funcargs.get("fake_device"),
        tuple(wires),
    )


@pytest.fixture
def secret_hunt(
    request: pytest.FixtureRequest,
    caplog: pytest.LogCaptureFixture,
    wires: list[object],
) -> Generator[None]:
    """Fail the test on a record holding a secret, or a message ending with a period.

    The integration is recorded at debug level, and the records of the
    setup of the test and of the test itself are read at its end: none
    holds a secret or an identifier as hunted_leaks finds them, against the
    simulated device and the wire fakes of the test when it has them. The
    device is taken among the fixtures the test was given, and the wire
    fakes from the list their fixtures fill, never created here, so that
    the hunt changes neither the order in which the fixtures of the test
    answer the exchanges of the client nor the device they stand for. A test
    that expects records at warning level or above asks for this fixture
    rather than log_hunt.
    """
    caplog.set_level(logging.DEBUG, logger=INTEGRATION_LOGGER)
    yield
    assert not hunted_leaks(request, caplog, wires)


@pytest.fixture
def log_hunt(secret_hunt: None, caplog: pytest.LogCaptureFixture) -> Generator[None]:
    """Fail the test on a record at warning level or above, or holding a secret.

    The records are hunted for secrets as secret_hunt does, and none of
    those of the setup of the test and of the test itself is at warning
    level or above but what ALLOWED_WARNINGS allows.
    """
    yield
    assert not unexpected_warnings(caplog)


@pytest.fixture(autouse=True)
def platform_hunt(request: pytest.FixtureRequest) -> None:
    """Hunt every test of a platform module for secrets in the log.

    The test gets secret_hunt, which a test that asks for log_hunt shares,
    so that no test of a platform logs a secret or ends a message with a
    period unnoticed.
    """
    if request.path.stem in PLATFORM_MODULES:
        request.getfixturevalue("secret_hunt")


async def until_held(device: FakeDevice, count: int = 1) -> None:
    """Let the event loop run until a number of requests wait at a gate of a device.

    Home Assistant is not asked to wait for its tasks, which would never end
    while one of them waits for the device.
    """
    for _ in range(TURNS):
        if len(device.held) == count:
            return
        await asyncio.sleep(0)
    pytest.fail(f"{count} requests never waited at a gate")


def unlocked(*holders: TapoKasaDevice | TapoKasaTransport) -> bool:
    """Tell whether no query holds the gate of a device or the lock of a transport.

    The gate of a device orders its queries and those it relays to its
    children, and the lock of its transport orders the HTTP exchanges, so
    that a device brings the lock of its transport along. A scenario that
    leaves either taken would hang the next query.
    """
    return not any(
        holder.protocol.gate.locked or holder.protocol.transport._lock.locked()
        if isinstance(holder, TapoKasaDevice)
        else holder._lock.locked()
        for holder in holders
    )


def _hand_over[T](job: Future[T], outcome: asyncio.Future[T]) -> None:
    """Pass the result or the error of a job a worker thread ran to the future awaited.

    A future cancelled meanwhile, which nothing awaits any more, is left as
    it is.
    """
    if outcome.cancelled():
        return
    if (error := job.exception()) is None:
        outcome.set_result(job.result())
    else:
        outcome.set_exception(error)


@contextmanager
def jobs_in_order() -> Iterator[None]:
    """Hand the outcome of every job of a worker thread over at the next turn of the loop.

    An event loop hands blocking work to a worker thread and awaits it. A
    thread that ran the job by the time the loop awaits it lets the task
    that awaits go on at once, before the timers due at the same time run; a
    slower thread lets those timers run first. How fast the thread runs is
    up to the machine, so that two runs of a scenario could send their
    requests in two orders. The loop waits here for the thread to run the
    job, in the executor the call names or in a worker of its own, and the
    task that awaits the job goes on at the next turn of the loop, as it
    does after a thread slower than the loop.
    """
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="ordered") as worker:

        def run_in_executor[*Ts, T](
            loop: asyncio.AbstractEventLoop,
            executor: Executor | None,
            func: Callable[[*Ts], T],
            *args: *Ts,
        ) -> asyncio.Future[T]:
            """Run a job in a worker thread, and hand its outcome over at the next turn."""
            wait((job := (executor or worker).submit(func, *args),))
            loop.call_soon(_hand_over, job, outcome := loop.create_future())
            return outcome

        with patch.object(asyncio.BaseEventLoop, "run_in_executor", run_in_executor):
            yield


def _after_pause[**P, T](job: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Run a job once a slow worker thread paused."""
    sleep(WORKER_PAUSE)
    return job(*args, **kwargs)


def quick_thread[**P, T](
    executor: ThreadPoolExecutor,
    job: Callable[P, T],
    /,
    *args: P.args,
    **kwargs: P.kwargs,
) -> Future[T]:
    """Hand a job to a worker thread, and return once the thread ran it.

    It stands for the submission of a thread pool, as a thread far quicker
    than the event loop would run it.
    """
    wait((done := _SUBMIT(executor, job, *args, **kwargs),))
    return done


def slow_thread[**P, T](
    executor: ThreadPoolExecutor,
    job: Callable[P, T],
    /,
    *args: P.args,
    **kwargs: P.kwargs,
) -> Future[T]:
    """Hand a job to a worker thread that runs it after a pause.

    It stands for the submission of a thread pool, as a thread far slower
    than the event loop would run it.
    """
    return _SUBMIT(executor, partial(_after_pause, job), *args, **kwargs)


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


async def give_up(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device: TapoKasaDevice,
    query: TapoKasaQuery,
) -> None:
    """Refresh at the usual interval until the client gives up a refused read.

    The read is sent again each time its hold has passed, and every answer
    must refuse it: the test fails when the read is not given up in time.
    """
    for _ in range(_GIVE_UP_REFRESHES):
        if (
            backoff := device.backoff.get(query.key)
        ) is not None and backoff.failures >= GIVE_UP_REFUSALS:
            return
        await advance(hass, freezer)
    pytest.fail(f"Read {query.key} not given up")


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
