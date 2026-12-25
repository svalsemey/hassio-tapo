"""Tests of the coordinators of the Tapo / Kasa integration."""

import ast
from asyncio import gather
from base64 import b64encode
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from functools import partial
import gc
from http import HTTPStatus
from inspect import get_annotations
from itertools import count
from json import dumps, loads
import logging
from pathlib import Path
from string import Formatter
from typing import Any, Final
from unittest.mock import patch
from weakref import ref
from zoneinfo import ZoneInfo

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa import async_remove_config_entry_device
from custom_components.tapo_kasa.client import (
    MEDIA_PORT,
    JsonObject,
    TapoKasaAuthError,
    TapoKasaCardStatus,
    TapoKasaChildFailureError,
    TapoKasaChildOfflineError,
    TapoKasaCompatibilityError,
    TapoKasaConnection,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaDialect,
    TapoKasaDroppedError,
    TapoKasaEncryption,
    TapoKasaError,
    TapoKasaInvalidParamsError,
    TapoKasaLockoutError,
    TapoKasaMethodError,
    TapoKasaQuery,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
    catalog,
)
from custom_components.tapo_kasa.client.const import (
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT,
    LOCKOUT_DELAY,
)
from custom_components.tapo_kasa.client.transport import suspend
from custom_components.tapo_kasa.const import (
    BATTERY_UPDATE_INTERVAL,
    CHILD_ADOPTION_WINDOW,
    CHILD_REMOVAL_LISTS,
    DOMAIN,
    HUB_UPDATE_INTERVAL,
    SIGNAL_NEW_DEVICE,
    UPDATE_INTERVAL,
)
from custom_components.tapo_kasa.coordinator import (
    COMPANION_QUERIES,
    SHARED_QUERIES,
    TapoKasaConfigEntry,
    TapoKasaCoordinator,
    TapoKasaTriggerCallback,
    TapoKasaTriggerPoller,
    async_follow_reachability,
    credentials_refused,
    error_translation,
    lockout_delay,
    renewed_connection,
    shown_name,
)
from custom_components.tapo_kasa.entity import async_execute
from custom_components.tapo_kasa.hub_events import TapoKasaHubEvents
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_capture_events
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import (
    SOURCE_IGNORE,
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_DEVICE_ID,
    CONF_HOST,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .conftest import (
    ATTEMPTS,
    DEFAULT_FIXTURE,
    ENTRY_ID,
    GARDEN_APART,
    GENERAL_HUB,
    HOURLY_REFRESHES,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    HUB_SENSOR_ID,
    INTEGRATION_LOGGER,
    NO_SUCH_METHOD,
    PORCH_APART,
    REFUSED,
    REQUEST_REFUSALS,
    SHED_APART,
    SUSPENSION,
    UNKNOWN_CODE,
    UNLISTED_ID,
    advance,
    apart_refusals,
    config_entry_of,
    connection_of,
    entry_data,
    flow_sources,
    give_up,
    setup_integration,
    state_of,
    until_held,
)
from .fake_device import (
    CHILD_LIST,
    COMPONENT_LIST,
    COMPONENT_LIST_KEY,
    FakeDevice,
    general_entries,
    general_without_list,
    listed_entries,
)
from .wire_klap import HANDSHAKE1, HANDSHAKE2, REQUEST, KlapWire
from .wire_media import JPEG, MediaWire
from .wire_passthrough import HOST, PassthroughWire

# Folder of the integration.
INTEGRATION: Final = Path(__file__).parents[1] / "custom_components" / DOMAIN

# Texts of the translated exceptions, by translation key.
MESSAGES: Final = loads((INTEGRATION / "strings.json").read_text(encoding="utf-8"))[
    "exceptions"
]

# Modules of the Home Assistant layer the scan of the uses of the reads leaves
# out, and the declarations of the coordinator it leaves out: the diagnostics
# show every read whatever its use, and the declarations name the reads they
# classify.
UNSCANNED_MODULES: Final = frozenset({"diagnostics.py"})
UNSCANNED_DECLARATIONS: Final = frozenset({"SHARED_QUERIES", "COMPANION_QUERIES"})

# Uses of a read, besides the read an entity description listens with, that
# only serve the entities listening to that read, or to the read it comes
# with: module, function, None at module level, and read. Each was checked
# by hand: the night light level, the hub siren status, the music, the quick
# responses, the reboot schedule, the lens linkage, the motion detection
# switch of a hub child, the alarm triggers and the firmware entities read
# their own read, and the firmware entities and the music player the reads
# that come with it.
ENTITY_READS: Final = frozenset(
    {
        ("light.py", None, catalog.NIGHT_LIGHT),
        ("media_player.py", "_has_music", catalog.MUSIC_CONFIG),
        ("media_player.py", "_tracks", catalog.MUSIC_LIST),
        ("select.py", "_quick_responses", catalog.QUICK_RESPONSES),
        ("select.py", "_reboot_choices", catalog.REBOOT_SCHEDULE),
        ("select.py", "_reports_linkage", catalog.LENS_LINKAGE),
        ("siren.py", None, catalog.HUB_SIREN_STATUS),
        ("switch.py", "_alarm_events", catalog.ALERT_EVENT_TYPES),
        ("switch.py", "_child_motion_params", catalog.MOTION_DETECTION),
        ("switch.py", "_reboot_params", catalog.REBOOT_SCHEDULE),
        ("update.py", None, catalog.FIRMWARE_LATEST),
        ("update.py", None, catalog.SMART_LATEST_FW),
        ("update.py", "_camera_auto_update", catalog.AUTO_UPGRADE),
        ("update.py", "_camera_failure", catalog.FIRMWARE_STATUS),
        ("update.py", "_camera_latest", catalog.FIRMWARE_LATEST),
        ("update.py", "_camera_progress", catalog.FIRMWARE_STATUS),
        ("update.py", "_smart_auto_update", catalog.SMART_AUTO_UPDATE),
        ("update.py", "_smart_downloaded", catalog.CHIME_FW_DOWNLOAD),
        ("update.py", "_smart_downloaded", catalog.SMART_FW_DOWNLOAD),
        ("update.py", "_smart_latest", catalog.SMART_LATEST_FW),
        ("update.py", "_smart_newest", catalog.SMART_LATEST_FW),
        ("update.py", "_smart_percentage", catalog.CHIME_FW_DOWNLOAD),
        ("update.py", "_smart_percentage", catalog.SMART_FW_DOWNLOAD),
        ("update.py", "_smart_status", catalog.CHIME_FW_DOWNLOAD),
        ("update.py", "_smart_status", catalog.SMART_FW_DOWNLOAD),
    }
)


# Fixture of a hub of the SMART family, with the identifiers of the
# temperature and humidity sensor and of the motion sensor paired with it.
SMART_HUB: Final = "hub_h100_klap"
CLIMATE_ID: Final = "1B67CA029492BCC4B53E56ABDCE0F8D4E1C6D2E1"
MOTION_ID: Final = "14BA76C78E2237B20844BA3DF4F8C59BB5D413C2"

# Identifier of a motion sensor paired with the SMART hub while its entry runs.
PAIRED_ID: Final = "5A1E0B4C3D2F1A0B9C8D7E6F5A4B3C2D1E0F9A8B"

# Devices new to the registry the tests of their pace let an entry register
# within the window, one more than the SMART hub pairs at its setup, and the
# constant they patch for it.
ROOM: Final = 3
ROOM_CONSTANT: Final = f"custom_components.{DOMAIN}.coordinator.CHILD_ADOPTIONS"

# Rounds in which the SMART hub of those tests replaces the copies of its
# motion sensor by new ones, and the copies it lists in each round.
ROUNDS: Final = 4
COPIES: Final = 2

# Hub of the SMART family on the key exchange of older firmware, with every
# kind of sub-GHz device, among which a battery light switch, the sensors of
# how long it was on, and the read behind them.
FULL_HUB: Final = "hub_h100"
PORCH_ID: Final = "4D7A0CD210C36156AFC8A69287AEEC8EA76F1AE4"
USAGE_SENSORS: Final = (
    "sensor.porch_light_usage_today",
    "sensor.porch_light_usage_past_7_days",
    "sensor.porch_light_usage_past_30_days",
)
USAGE_READ: Final = "get_device_usage"

# Switch of the SMART hub, which writes the automatic update setting.
AUTO_UPDATE_SWITCH: Final = "switch.kitchen_hub_automatic_updates"

# Reads a sub-GHz device sends on its own interval, those its hub does not
# list it with.
SLOW_READS: Final = [
    "get_connect_cloud_state",
    "get_fw_download_state",
    "get_latest_fw",
]

# Error code of a method a device of the SMART family does not have.
SMART_NO_SUCH_METHOD: Final = -1002

# Firmware versions the tests of the reload give the device reached directly,
# one after the other, and the member of its identity that holds the
# version, per dialect.
NEW_FIRMWARE: Final = "9.9.9 Build 261222 Rel.12345"
OTHER_FIRMWARE: Final = "9.9.10 Build 270101 Rel.12346"
FIRMWARE_MEMBER: Final = {
    TapoKasaDialect.CAMERA: "sw_version",
    TapoKasaDialect.SMART: "fw_ver",
}

# Debug lines of the client that follow the session of a KLAP device, each
# with its logger and the start of its message: a query attempted again, as
# one that met a lost session is, and the new session opened for it.
SESSION_LINES: Final = {
    "lost": (
        f"{INTEGRATION_LOGGER}.client.protocol",
        "Query not completed by the device",
    ),
    "opened": (f"{INTEGRATION_LOGGER}.client.klap", "KLAP session opened"),
}

# Identifiers of the registry entries of the hub of the camera family and of
# the camera paired with it.
HUB_DEVICE: Final = (DOMAIN, ENTRY_ID)
HUB_CAMERA: Final = (DOMAIN, f"{ENTRY_ID}_{HUB_CAMERA_ID}")

# Error code a device of the SMART family answers for parameters it refuses.
SMART_REFUSED: Final = -1008

# States of a memory card that raise no repair issue, as the devices spell
# them: those of a card that works, and the empty slot of a device without one.
SOUND_CARD_STATES: Final = ("normal", "full", "formatting", "recording", "offline")

# Settings a camera listed apart has an entity for, by key.
APART_SETTINGS: Final = ("hub_recording", "continuous_recording", "backup_wifi")

# Key of the record the entry keeps of the cameras its hub lists apart, in
# the storage of Home Assistant, and the record as the setup of the camera
# hub that lists cameras apart writes it.
RECORD: Final = f"{DOMAIN}.{ENTRY_ID}"
RECORDED_APART: Final = [f"{ENTRY_ID}_{GARDEN_APART}", f"{ENTRY_ID}_{PORCH_APART}"]

# Fixture of an H500 that lists a temperature and humidity sensor in its
# child list, and the identifier of that sensor.
SENSOR_HUB: Final = "hub_h500"
HUB_CLIMATE_ID: Final = "6FA7F723D580C0B3BECDE8A1084E577C2A571C88"

# Loggers of the coordinators of the integration.
LOGGER: Final = f"custom_components.{DOMAIN}.coordinator"


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to one platform, whose entities show the outcome."""
    return [Platform.SWITCH]


async def _async_refused_removal(
    hass: HomeAssistant, entry: TapoKasaConfigEntry, device_entry: dr.DeviceEntry
) -> HomeAssistantError:
    """Return the error by which the entry refuses the removal of a registry device."""
    with pytest.raises(HomeAssistantError) as refused:
        await async_remove_config_entry_device(hass, entry, device_entry)
    assert refused.value.translation_domain == DOMAIN
    return refused.value


def _encoded(name: str) -> str:
    """Return a name as a device of the SMART family encodes it."""
    return b64encode(name.encode()).decode()


def _relist(
    device: FakeDevice, edit: Callable[[list[JsonObject]], list[JsonObject]]
) -> None:
    """Edit the child list of a hub, with the number of children it announces."""
    device._edit(CHILD_LIST[device.dialect], catalog.CHILD_LIST_KEY, edit)


def _without(device_id: str) -> Callable[[list[JsonObject]], list[JsonObject]]:
    """Return the edit of a child list that leaves one device out."""
    return lambda entries: [
        entry for entry in entries if entry.get("device_id") != device_id
    ]


def _listed_apart_with_the_hub_mac(hub: FakeDevice) -> None:
    """Let a camera hub list its first camera apart with the MAC address of the hub."""
    _relist_apart(
        hub,
        lambda entries: [
            entries[0] | {"mac": hub.identity["mac"].lower()},
            *entries[1:],
        ],
    )


def _listed_with_the_hub_mac(hub: FakeDevice) -> None:
    """Let a hub list its camera with the MAC address of the hub itself.

    Some camera hub firmware lists a camera that way, which leaves its
    identifier the only one that tells it apart.
    """
    _relist(
        hub,
        lambda entries: [
            entry | {"mac": hub.identity["mac"]}
            if entry.get("device_id") == HUB_CAMERA_ID
            else entry
            for entry in entries
        ],
    )


def _relist_apart(
    device: FakeDevice, edit: Callable[[list[JsonObject]], list[JsonObject]]
) -> None:
    """Edit the list of the cameras a camera hub lists apart from its child list."""
    device.set(
        catalog.GENERAL_CAMERAS.method,
        catalog.nest(
            *catalog.GENERAL_LIST_PATH,
            value=edit([*general_entries(device.responses)]),
        ),
    )


def _list_apart(device: FakeDevice, *entries: JsonObject) -> None:
    """Make a camera hub announce the component of the cameras it lists apart and list some."""
    components = device.responses["getAppComponentList"]
    assert isinstance(components, dict)
    names = components["app_component"]["app_component_list"]
    if not any(item["name"] == catalog.GENERAL_CAMERAS.component for item in names):
        names.append({"name": catalog.GENERAL_CAMERAS.component, "version": 1})
    device.set(
        catalog.GENERAL_CAMERAS.method,
        catalog.nest(*catalog.GENERAL_LIST_PATH, value=[*entries]),
    )


def _copies(fake_device: FakeDevice, *device_ids: str) -> None:
    """Make the SMART hub list copies of its motion sensor in place of earlier copies.

    The hub keeps listing its own devices. Each copy has one of the
    identifiers given, a MAC address of its own and the components of the
    motion sensor.
    """

    def copied(entries: list[JsonObject], *, mac: bool) -> list[JsonObject]:
        """Return the entries of the own devices, then one copy per identifier."""
        motion = next(entry for entry in entries if entry["device_id"] == MOTION_ID)
        return [
            *(
                entry
                for entry in entries
                if entry["device_id"] in {CLIMATE_ID, MOTION_ID}
            ),
            *(
                motion
                | {"device_id": device_id}
                | ({"mac": f"0200000020{index:02X}"} if mac else {})
                for index, device_id in enumerate(device_ids)
            ),
        ]

    _relist(fake_device, lambda entries: copied(entries, mac=True))
    fake_device._edit(
        COMPONENT_LIST[fake_device.dialect],
        COMPONENT_LIST_KEY,
        lambda entries: copied(entries, mac=False),
    )


def _created(events: list[Event[dr.EventDeviceRegistryUpdatedData]]) -> int:
    """Return how many devices the registry created."""
    return sum(event.data["action"] == "create" for event in events)


def _card(device: FakeDevice, status: str | None) -> None:
    """Make a camera report its memory card in a state, or without any state."""
    answer = device.responses["getSdCardStatus"]
    ((name, card),) = answer["harddisk_manage"]["hd_info"][0].items()
    card = {key: value for key, value in card.items() if key != "status"}
    device.set(
        "getSdCardStatus",
        answer
        | {
            "harddisk_manage": answer["harddisk_manage"]
            | {
                "hd_info": [
                    {name: card | ({} if status is None else {"status": status})}
                ]
            }
        },
    )


def _coordinator_logs(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    """Return the messages the coordinators logged at a level or above."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER and record.levelno >= level
    ]


def _drop_connection(wire: PassthroughWire, device: FakeDevice, attempts: int) -> None:
    """Make the attempts of the next query break the connection."""
    wire.fail(*[ClientConnectionError()] * attempts)


def _time_out(wire: PassthroughWire, device: FakeDevice, attempts: int) -> None:
    """Make the attempts of the next query run out of time."""
    wire.fail(*[TimeoutError()] * attempts)


def _answer_garbage(wire: PassthroughWire, device: FakeDevice, attempts: int) -> None:
    """Make the next request answered by something that is no answer."""
    wire.fail((200, b"<html></html>"))


def _renamed(device: FakeDevice, name: str, sw_version: str) -> JsonObject:
    """Return the identity answer of a camera renamed and given a new firmware."""
    answer = device.responses["getDeviceInfo"]
    return answer | {
        "device_info": {
            "basic_info": answer["device_info"]["basic_info"]
            | {"device_alias": name, "sw_version": sw_version}
        }
    }


def _running(device: FakeDevice, version: str | None) -> tuple[str, JsonObject]:
    """Return the identity read of a device reached directly and its answer with a firmware.

    A version of None leaves the version out of the answer.
    """
    identity = {
        key: value
        for key, value in (
            device.identity | {FIRMWARE_MEMBER[device.dialect]: version}
        ).items()
        if value is not None
    }
    if device.dialect is TapoKasaDialect.SMART:
        return "get_device_info", identity
    answer = device.responses["getDeviceInfo"]
    return "getDeviceInfo", answer | {
        "device_info": answer["device_info"] | {"basic_info": identity}
    }


def _reload_logs(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the messages the integration logged about the reloads of its entries."""
    return [
        message
        for message in _package_logs(caplog, logging.INFO)
        if message.startswith("Reloading ")
    ]


def _refuse_identity(wire: PassthroughWire, device: FakeDevice, attempts: int) -> None:
    """Make the device refuse the next read of its identity, then answer it again.

    A second refusal finds the answers of the first one in place, the last of
    them being the identity the device answers with.
    """
    answer = device.responses["getDeviceInfo"]
    device.set(
        "getDeviceInfo", [REFUSED, answer[-1] if isinstance(answer, list) else answer]
    )


def _package_logs(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    """Return the messages the integration and its client logged at a level or above."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith(INTEGRATION_LOGGER) and record.levelno >= level
    ]


def _session_lines(caplog: pytest.LogCaptureFixture, start: int) -> list[str]:
    """Return the session lines of the client logged at debug level from a record on."""
    return [
        line
        for record in caplog.records[start:]
        for line, (logger, message) in SESSION_LINES.items()
        if record.name == logger
        and record.levelno == logging.DEBUG
        and record.getMessage().startswith(message)
    ]


def _never_answered(*_: object) -> JsonObject:
    """Run out of time instead of answering, as a device out of reach does."""
    raise TimeoutError


def _held_reads(value: object) -> Iterator[TapoKasaQuery]:
    """Yield the reads a value of the catalogue is or holds."""
    match value:
        case TapoKasaQuery():
            yield value
        case dict():
            for item in (*value.keys(), *value.values()):
                yield from _held_reads(item)
        case tuple() | list() | set() | frozenset():
            for item in value:
                yield from _held_reads(item)


def _listened(func: ast.expr) -> bool:
    """Tell whether a call builds an entity description, whose read is listened to."""
    match func:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name.endswith("EntityDescription") or name == "replace"
    return False


def _read_uses(path: Path) -> set[tuple[str, str | None, TapoKasaQuery]]:
    """Return the reads a module names beyond the reads its descriptions listen with.

    Each comes with the module and the function that names it, None at
    module level.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped = {
        id(keyword.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _listened(node.func)
        for keyword in node.keywords
        if keyword.arg == "query"
    } | {
        id(node)
        for statement in tree.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and statement.target.id in UNSCANNED_DECLARATIONS
        for node in ast.walk(statement)
    }
    uses: set[tuple[str, str | None, TapoKasaQuery]] = set()

    def visit(node: ast.AST, function: str | None) -> None:
        """Collect the reads a node names, inside a function or not."""
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child.name)
                continue
            if (
                isinstance(child, ast.Attribute)
                and isinstance(child.value, ast.Name)
                and child.value.id == "catalog"
                and id(child) not in skipped
            ):
                uses.update(
                    (path.name, function, query)
                    for query in _held_reads(getattr(catalog, child.attr))
                )
            visit(child, function)

    visit(tree, None)
    return uses


@pytest.mark.parametrize(
    ("err", "key", "placeholders", "delay", "refused"),
    [
        (
            TapoKasaLockoutError(seconds=SUSPENSION),
            "login_suspended",
            {"minutes": "29"},
            SUSPENSION,
            False,
        ),
        (
            TapoKasaLockoutError(),
            "login_suspended",
            {"minutes": "30"},
            LOCKOUT_DELAY,
            False,
        ),
        (
            TapoKasaAuthError(code=-60502, method="login"),
            "invalid_auth",
            {},
            None,
            True,
        ),
        (
            TapoKasaChildOfflineError(method="setLedStatus"),
            "child_offline",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=REFUSED, method="setLedStatus"),
            "method_refused",
            {"method": "setLedStatus", "code": str(REFUSED)},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64303, method="motorMove"),
            "motor_busy",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-52409, method="formatSdCard"),
            "sd_card_missing",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-71114, method="formatSdCard"),
            "sd_card_missing",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-71115, method="formatSdCard"),
            "sd_card_loading",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64304, method="motorMove"),
            "motor_end_stop",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64336, method="motorMove"),
            "motor_masked_area",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64302, method="motorMoveToPreset"),
            "preset_not_found",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64321, method="motorMoveToPreset"),
            "preset_not_found",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64306, method="addMotorPostion"),
            "presets_full",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=-64324, method="setLedStatus"),
            "privacy_mode_on",
            {},
            None,
            False,
        ),
        (
            TapoKasaDeviceError(code=72102, method="playQuickResp"),
            "quick_response_unknown",
            {},
            None,
            False,
        ),
        (
            TapoKasaMethodError(code=NO_SUCH_METHOD, method="getLensMaskConfig"),
            "unsupported_setting",
            {},
            None,
            False,
        ),
        (
            TapoKasaInvalidParamsError(code=REFUSED, method="setLedStatus"),
            "invalid_params",
            {"method": "setLedStatus"},
            None,
            False,
        ),
        (
            TapoKasaInvalidParamsError(code=REFUSED),
            "request_refused",
            {"code": str(REFUSED)},
            None,
            False,
        ),
        (
            TapoKasaChildFailureError(code=-1301, method="control_child"),
            "child_failure",
            {"method": "control_child"},
            None,
            False,
        ),
        (
            TapoKasaRetryableError(code=-40401),
            "request_refused",
            {"code": "-40401"},
            None,
            False,
        ),
        (TapoKasaConnectionError(), "cannot_connect", {}, None, False),
        (TapoKasaTimeoutError(), "cannot_connect", {}, None, False),
        (TapoKasaResponseError(), "invalid_response", {}, None, False),
        (
            TapoKasaCompatibilityError(),
            "third_party_compatibility",
            {},
            None,
            False,
        ),
        (
            TapoKasaUnsupportedError(scheme="tpap"),
            "unsupported_device",
            {},
            None,
            False,
        ),
        (TapoKasaError(), "request_failed", {}, None, False),
    ],
)
def test_error_translation(
    err: TapoKasaError,
    key: str,
    placeholders: dict[str, str],
    delay: int | None,
    refused: bool,
) -> None:
    """Test how each failure of the client is translated and handled."""
    assert error_translation(err) == {
        "translation_domain": DOMAIN,
        "translation_key": key,
        "translation_placeholders": placeholders,
    }
    assert {
        field for _, field, _, _ in Formatter().parse(MESSAGES[key]["message"]) if field
    } == set(placeholders)
    assert lockout_delay(err) == delay
    assert credentials_refused(err) is refused


@pytest.mark.parametrize(
    ("fixture_name", "intervals"),
    [
        (
            HUB_FIXTURE,
            {
                "Hallway hub": HUB_UPDATE_INTERVAL,
                "Garden camera": BATTERY_UPDATE_INTERVAL,
                "Cellar sensor": BATTERY_UPDATE_INTERVAL,
            },
        ),
        (
            SMART_HUB,
            {
                "Kitchen hub": HUB_UPDATE_INTERVAL,
                "Kitchen climate": BATTERY_UPDATE_INTERVAL,
                "Stairs motion": BATTERY_UPDATE_INTERVAL,
            },
        ),
        ("hub_h200_empty", {"Basement hub": UPDATE_INTERVAL}),
        (
            GENERAL_HUB,
            {
                "Hallway base": UPDATE_INTERVAL,
                "Garden camera": BATTERY_UPDATE_INTERVAL,
                "Porch camera": BATTERY_UPDATE_INTERVAL,
            },
        ),
        (DEFAULT_FIXTURE, {"Living room camera": UPDATE_INTERVAL}),
    ],
)
async def test_update_intervals(
    init_integration: TapoKasaConfigEntry, intervals: dict[str, timedelta]
) -> None:
    """Test that a hub that relays for sub-GHz devices is read the most often.

    The battery powered and sub-GHz devices are read the least often, and so
    are the cameras a hub lists apart, which read nothing themselves. The
    coordinator of the device reached directly comes first.
    """
    runtime = init_integration.runtime_data
    root, *children = runtime.coordinators.values()

    assert root.device is runtime.device
    assert root.hub is None
    assert all(child.hub is root for child in children)
    assert {
        coordinator.name: coordinator.update_interval
        for coordinator in runtime.coordinators.values()
    } == intervals


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_refreshes_asked_for_wait_for_their_turn(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test which refreshes of a paired camera wait behind another slow read of the hub.

    A scheduled refresh may leave the camera for its next turn, while a
    refresh an entity runs, or a ring requests, needs the state at once and
    waits for its turn.
    """
    camera = init_integration.runtime_data.coordinators[HUB_CAMERA_ID]
    interval = camera.update_interval
    assert interval is not None

    with patch.object(
        camera.device, "async_refresh", wraps=camera.device.async_refresh
    ) as refresh:
        await advance(hass, freezer, interval)
        await camera.async_refresh()
        await camera.async_request_refresh()
        await advance(hass, freezer, interval)

    assert [call.kwargs["wait"] for call in refresh.call_args_list] == [
        False,
        True,
        True,
        False,
    ]


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_camera_refresh_out_of_turn_counts_nothing(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test a scheduled refresh of a paired camera whose turn at the hub came late.

    It read nothing, so the data, the failures counted and the availability
    stay as they were. A camera whose latest refresh failed has its next
    refresh wait for its turn, so that it never becomes available again
    without an answer.
    """
    camera = init_integration.runtime_data.coordinators[HUB_CAMERA_ID]
    interval = camera.update_interval
    assert interval is not None
    data, camera.failures = camera.data, 1

    with patch.object(
        camera.device, "async_refresh", side_effect=TapoKasaDroppedError
    ) as refresh:
        await advance(hass, freezer, interval)

    assert refresh.call_args.kwargs["wait"] is False
    assert camera.data is data
    assert camera.failures == 1
    assert camera.last_update_success

    camera.last_update_success = False
    with patch.object(
        camera.device, "async_refresh", wraps=camera.device.async_refresh
    ) as refresh:
        await advance(hass, freezer, interval)

    assert refresh.call_args.kwargs["wait"] is True
    assert camera.last_update_success
    assert camera.failures == 0


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_interval_follows_children(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera hub that no longer relays for any sub-GHz device.

    It is read like any mains powered device once the sensor is removed.
    """
    runtime = init_integration.runtime_data
    root = runtime.coordinators[runtime.device.info.device_id]
    assert runtime.coordinators[HUB_CAMERA_ID].device.info.device_id == HUB_CAMERA_ID
    assert runtime.coordinators[HUB_SENSOR_ID].device.info.device_id == HUB_SENSOR_ID
    _relist(fake_device, _without(HUB_SENSOR_ID))

    for _ in range(CHILD_REMOVAL_LISTS):
        assert root.update_interval == HUB_UPDATE_INTERVAL
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert HUB_SENSOR_ID not in runtime.coordinators
    assert root.update_interval == UPDATE_INTERVAL


@pytest.mark.parametrize(
    ("fail", "attempts", "key"),
    [
        (_drop_connection, (ATTEMPTS, ATTEMPTS), "cannot_connect"),
        # The session opened again after a timeout has served no query when
        # the next refresh runs out of time, so that refresh makes one attempt.
        (_time_out, (ATTEMPTS, 1), "cannot_connect"),
        (_answer_garbage, (1, 1), "invalid_response"),
        (_refuse_identity, (1, 1), "invalid_params"),
    ],
)
async def test_update_failure(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    fail: Callable[[PassthroughWire, FakeDevice, int], None],
    attempts: tuple[int, int],
    key: str,
) -> None:
    """Test failed refreshes in a row, then the one after them that succeeds.

    The first failure keeps the readings and is only logged at debug level;
    the second one makes the entities unavailable. Each refresh fails on
    exactly the attempts it makes, so that the one after them finds the
    device answering.
    """
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    (coordinator,) = init_integration.runtime_data.coordinators.values()
    first, second = attempts

    fail(camera_wire, fake_device, first)
    await advance(hass, freezer)
    assert coordinator.last_update_success
    assert isinstance(coordinator.last_exception, TapoKasaError)
    assert coordinator.failures == 1
    assert hass.states.get("switch.living_room_camera_led").state == STATE_ON
    assert any(
        message.startswith("Keeping the last readings of Living room camera through")
        for message in _coordinator_logs(caplog, logging.DEBUG)
    )
    assert not _coordinator_logs(caplog, logging.WARNING)

    fail(camera_wire, fake_device, second)
    await advance(hass, freezer)
    assert not coordinator.last_update_success
    assert coordinator.failures == 2
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.translation_domain == DOMAIN
    assert coordinator.last_exception.translation_key == key
    assert coordinator.last_exception.retry_after is None
    assert hass.states.get("switch.living_room_camera_led").state == STATE_UNAVAILABLE
    assert len(_coordinator_logs(caplog, logging.ERROR)) == 1

    await advance(hass, freezer)
    assert coordinator.last_update_success
    assert coordinator.failures == 0
    assert hass.states.get("switch.living_room_camera_led").state == STATE_ON
    assert not flow_sources(hass)


async def test_failure_long_after_last_success(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test that a failure after a long silence makes the entities unavailable at once.

    The readings of the latest successful refresh are too old to be shown.
    """
    (coordinator,) = init_integration.runtime_data.coordinators.values()
    _drop_connection(camera_wire, FakeDevice(), ATTEMPTS)

    await advance(hass, freezer, 3 * UPDATE_INTERVAL)

    assert not coordinator.last_update_success
    assert hass.states.get("switch.living_room_camera_led").state == STATE_UNAVAILABLE


async def test_refused_credentials_start_reauth(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test a device that no longer lets the account in."""
    (coordinator,) = init_integration.runtime_data.coordinators.values()
    camera_wire.username = "other"
    camera_wire.expire()

    await advance(hass, freezer)

    assert isinstance(coordinator.last_exception, ConfigEntryAuthFailed)
    assert coordinator.last_exception.translation_key == "invalid_auth"
    assert flow_sources(hass) == [SOURCE_REAUTH]


@pytest.mark.parametrize("fixture_name", [DEFAULT_FIXTURE, HUB_FIXTURE])
async def test_refused_credentials_stop_every_login(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test that a refusal of the credentials is the last login the device receives.

    The device and the devices a hub pairs share its connection: whichever
    of them is polled next, nothing logs in again, and a single
    reauthentication flow starts.
    """
    camera_wire.username = "other"
    camera_wire.expire()
    logins = len(camera_wire.logins)

    for _ in range(4):
        await advance(hass, freezer, UPDATE_INTERVAL)
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)

    assert len(camera_wire.logins) == logins + 1
    assert flow_sources(hass) == [SOURCE_REAUTH]


async def test_suspended_logins_delay_next_refresh(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    issue_registry: ir.IssueRegistry,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test that the device is left alone until it accepts logins again.

    A repair issue tells how long logins are suspended meanwhile, and the
    first successful refresh deletes it.
    """
    (coordinator,) = init_integration.runtime_data.coordinators.values()
    camera_wire.blocked = SUSPENSION
    camera_wire.expire()

    await advance(hass, freezer)
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.translation_key == "login_suspended"
    assert coordinator.last_exception.translation_placeholders == {"minutes": "29"}
    assert coordinator.last_exception.retry_after == SUSPENSION
    assert not flow_sources(hass)
    issue = issue_registry.async_get_issue(DOMAIN, f"device_locked_{ENTRY_ID}")
    assert issue is not None
    assert issue.translation_key == "device_locked"
    assert issue.translation_placeholders == {
        "name": "Living room camera",
        "minutes": "29",
    }
    assert issue.severity is ir.IssueSeverity.ERROR
    assert not issue.is_fixable

    camera_wire.blocked = 0
    with patch.object(
        coordinator.device, "async_refresh", wraps=coordinator.device.async_refresh
    ) as refresh:
        await advance(hass, freezer, timedelta(seconds=SUSPENSION) - UPDATE_INTERVAL)
        refresh.assert_not_awaited()
        await advance(hass, freezer)
        refresh.assert_awaited_once()
    assert coordinator.last_update_success
    assert issue_registry.async_get_issue(DOMAIN, f"device_locked_{ENTRY_ID}") is None


async def test_suspension_of_unknown_length_during_another(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test a refresh refused without a duration while another lockout is known.

    Another login of the device, such as the one of a reconfiguration, was
    told a lockout of five minutes, and the request of the session already
    open is then refused without telling for how long. The refresh is
    delayed and the repair issue tells the minutes of the suspension the
    client keeps, not the delay it assumes for a lockout of unknown length.
    """
    (coordinator,) = init_integration.runtime_data.coordinators.values()
    transport = init_integration.runtime_data.device.protocol.transport
    suspend(
        transport._session,
        transport._origin,
        TapoKasaLockoutError(seconds=300, code=-40404),
    )
    camera_wire.fail((200, {"error_code": -40404}))

    await coordinator.async_refresh()

    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.translation_placeholders == {"minutes": "5"}
    assert coordinator.last_exception.retry_after == 300
    issue = issue_registry.async_get_issue(DOMAIN, f"device_locked_{ENTRY_ID}")
    assert issue is not None
    assert issue.translation_placeholders == {
        "name": "Living room camera",
        "minutes": "5",
    }


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_suspended_logins_outlast_child_refreshes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    issue_registry: ir.IssueRegistry,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
) -> None:
    """Test that the repair issue of suspended logins waits for the hub itself.

    A sub-GHz device none of whose reads is due sends nothing at its
    refresh, which succeeds without telling whether the hub accepts logins
    again: the issue stays until a refresh of the hub succeeds.
    """
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]
    sensor = runtime.coordinators[HUB_SENSOR_ID]
    issue_id = f"device_locked_{ENTRY_ID}"
    await sensor.async_refresh()
    assert fake_device.children[HUB_SENSOR_ID].requests()
    camera_wire.blocked = SUSPENSION
    camera_wire.expire()

    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert not hub.last_update_success
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    sent = len(fake_device.wire)
    await sensor.async_refresh()
    assert sensor.last_update_success
    assert len(fake_device.wire) == sent
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    camera_wire.blocked = 0
    await advance(hass, freezer, timedelta(seconds=SUSPENSION))
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert hub.last_update_success
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_changed_login_scheme_reloads_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test a device whose firmware replaced the login scheme while it ran."""
    (coordinator,) = init_integration.runtime_data.coordinators.values()
    camera_wire.spake_only = True
    camera_wire.expire()

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await advance(hass, freezer)
        await advance(hass, freezer)

    reload.assert_called_once_with(ENTRY_ID)
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.translation_key == "unsupported_device"
    assert not coordinator.last_update_success


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_compatibility_turned_off_reloads_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    wire: KlapWire,
) -> None:
    """Test a hub whose third-party compatibility was turned off while it ran.

    The entry is reloaded once, which identifies the hub again, and the
    account is not asked for again.
    """
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]
    wire.refusal = HTTPStatus.FORBIDDEN
    wire.expire()

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    reload.assert_called_once_with(ENTRY_ID)
    assert isinstance(hub.last_exception, UpdateFailed)
    assert hub.last_exception.translation_key == "third_party_compatibility"
    assert not hub.last_update_success
    assert not runtime.coordinators[CLIMATE_ID].online
    assert not flow_sources(hass)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_child_failure_reloads_entry_once(
    hass: HomeAssistant, init_integration: TapoKasaConfigEntry
) -> None:
    """Test that a login scheme refused through any device reloads the entry once."""
    coordinators = init_integration.runtime_data.coordinators

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        for coordinator in reversed(coordinators.values()):
            coordinator.async_handle_failure(TapoKasaCompatibilityError())
            coordinator.async_handle_failure(TapoKasaUnsupportedError(scheme="tpap"))
            coordinator.async_handle_failure(TapoKasaConnectionError())

    reload.assert_called_once_with(ENTRY_ID)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_child_removed_then_listed_again(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera the hub stops listing, then lists again, without a reload.

    It goes out of reach at the first list without it and leaves the entry,
    with its device and its entities, after enough lists in a row. Listed
    again, it comes back with them.
    """
    caplog.set_level(logging.INFO, logger=LOGGER)
    coordinators = init_integration.runtime_data.coordinators
    hub = coordinators[init_integration.runtime_data.device.info.device_id]
    listing = fake_device.responses["getChildDeviceList"]
    signals: list[None] = []
    async_dispatcher_connect(
        hass,
        SIGNAL_NEW_DEVICE.format(ENTRY_ID),
        callback(lambda: signals.append(None)),
    )
    _relist(fake_device, _without(HUB_CAMERA_ID))

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        for _ in range(CHILD_REMOVAL_LISTS - 1):
            await advance(hass, freezer, HUB_UPDATE_INTERVAL)
            assert not coordinators[HUB_CAMERA_ID].online
            assert (
                hass.states.get("switch.garden_camera_led").state == STATE_UNAVAILABLE
            )
        assert not signals
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

        assert init_integration.state is ConfigEntryState.LOADED
        assert HUB_CAMERA_ID not in coordinators
        assert (
            device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID) is None
        )
        assert hass.states.get("switch.garden_camera_led") is None
        assert hass.states.get("switch.hallway_hub_led").state == STATE_ON
        assert signals == [None]
        assert (
            _coordinator_logs(caplog, logging.INFO).count(
                "Garden camera is out of reach of Hallway hub"
            )
            == 1
        )
        assert (
            "Removing Garden camera, which Hallway hub no longer lists"
            in _coordinator_logs(caplog, logging.INFO)
        )

        fake_device.set("getChildDeviceList", listing)
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    reload.assert_not_called()
    camera = coordinators[HUB_CAMERA_ID]
    assert camera.hub is hub
    assert [*coordinators][0] == hub.device.info.device_id
    assert signals == [None, None]
    hub_entry = device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID)
    camera_entry = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    assert camera_entry.via_device_id == hub_entry.id
    assert hass.states.get("switch.garden_camera_led").state == STATE_ON


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_unread_children_do_not_reload_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a hub which fails to list its cameras keeps the ones it had."""
    fake_device.set("getChildDeviceList", NO_SUCH_METHOD)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await advance(hass, freezer)

    reload.assert_not_called()
    assert hass.states.get("switch.garden_camera_led").state == STATE_ON


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_registry_follows_identity(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a new name or firmware shows on the device page at the next read.

    The new firmware of the hub also schedules the reload of the entry, left
    out here so that the camera is read at its own pace.
    """
    hub = (DOMAIN, ENTRY_ID)
    camera = (DOMAIN, f"{ENTRY_ID}_{HUB_CAMERA_ID}")
    child = fake_device.children[HUB_CAMERA_ID]
    fake_device.set("getDeviceInfo", _renamed(fake_device, "Attic hub", "1.4.0"))
    child.set("getDeviceInfo", _renamed(child, "Porch camera", "1.3.0"))

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await advance(hass, freezer)
    reload.assert_called_once_with(ENTRY_ID)
    hub_entry = device_registry.async_get_device_by_identifier(hub, ENTRY_ID)
    assert (hub_entry.name, hub_entry.sw_version) == ("Attic hub", "1.4.0")
    camera_entry = device_registry.async_get_device_by_identifier(camera, ENTRY_ID)
    assert camera_entry.sw_version == "1.2.9 Build 20250310 rel.48211"

    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    camera_entry = device_registry.async_get_device_by_identifier(camera, ENTRY_ID)
    assert (camera_entry.name, camera_entry.sw_version) == ("Porch camera", "1.3.0")
    assert camera_entry.via_device_id == hub_entry.id


@pytest.mark.parametrize(
    ("name", "name_by_user", "shown"),
    [
        pytest.param("Porch", "Back gate", "Back gate", id="user"),
        pytest.param("Porch", None, "Porch", id="registry"),
        pytest.param(None, None, "Reported", id="default"),
    ],
)
async def test_shown_name(
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    name: str | None,
    name_by_user: str | None,
    shown: str,
) -> None:
    """Test that a device shows the name the user gave it, then its registry name."""
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, init_integration.entry_id), init_integration.entry_id
    )
    assert device is not None
    assert (
        shown_name(
            device_registry.async_update_device(
                device.id, name=name, name_by_user=name_by_user
            ),
            "Reported",
        )
        == shown
    )


def test_shown_name_without_device() -> None:
    """Test that a device missing from the registry shows the default."""
    assert shown_name(None, "Reported") == "Reported"


@pytest.mark.usefixtures("log_hunt")
@pytest.mark.parametrize(
    "fixture_name",
    [DEFAULT_FIXTURE, "doorbell_d225", "chime_d100c", SMART_HUB, HUB_FIXTURE],
)
async def test_new_firmware_reloads_entry_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a device reached directly that runs a new firmware reloads its entry once.

    The same firmware read again reloads nothing, and neither does the new
    firmware the reloaded entry reads at its connection. The log names both
    versions.
    """
    caplog.set_level(logging.INFO, logger=LOGGER)
    runtime = init_integration.runtime_data
    installed = runtime.device.info.sw_version
    interval = runtime.coordinators[runtime.device.info.device_id].update_interval
    assert installed is not None
    assert interval is not None

    with patch.object(
        hass.config_entries,
        "async_schedule_reload",
        wraps=hass.config_entries.async_schedule_reload,
    ) as reload:
        await advance(hass, freezer, interval)
        reload.assert_not_called()

        fake_device.set(*_running(fake_device, NEW_FIRMWARE))
        await advance(hass, freezer, interval)
        await advance(hass, freezer, interval)

    reload.assert_called_once_with(ENTRY_ID)
    assert init_integration.state is ConfigEntryState.LOADED
    assert init_integration.runtime_data is not runtime
    assert init_integration.runtime_data.device.info.sw_version == NEW_FIRMWARE
    assert _reload_logs(caplog) == [
        f"Reloading {init_integration.title} because its firmware changed from "
        f"{installed} to {NEW_FIRMWARE}"
    ]


def _hybrid(device: FakeDevice, power_mode: str | None) -> None:
    """Make a fake doorbell a hybrid one, with a battery, in a power mode.

    A power mode of None leaves the mode out of the identity, as a doorbell
    that runs on its battery answers.
    """
    components = device.responses["getAppComponentList"]
    assert isinstance(components, dict)
    names = components["app_component"]["app_component_list"]
    if all(item["name"] != "battery" for item in names):
        names.append({"name": "battery", "version": 3})
    _set_power_mode(device, power_mode)


def _set_power_mode(device: FakeDevice, power_mode: str | None) -> None:
    """Set the power mode and the battery level a fake doorbell reports."""
    answer = device.responses["getDeviceInfo"]
    assert isinstance(answer, dict)
    basic = {
        key: value
        for key, value in answer["device_info"]["basic_info"].items()
        if key != "power_mode"
    } | {"battery_percent": 90}
    device.set(
        "getDeviceInfo",
        answer
        | {
            "device_info": answer["device_info"]
            | {
                "basic_info": basic
                | ({} if power_mode is None else {"power_mode": power_mode})
            }
        },
    )


@pytest.mark.usefixtures("log_hunt")
@pytest.mark.parametrize("fixture_name", ["doorbell_d225"])
@pytest.mark.parametrize(
    ("before", "after", "interval", "reason"),
    [
        (None, "W-ALWAYS-ON", UPDATE_INTERVAL, "it runs on its wiring"),
        ("WIRED_ALWAYS_ON", None, BATTERY_UPDATE_INTERVAL, "it runs on its battery"),
    ],
)
async def test_power_source_change_reloads_entry_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    before: str | None,
    after: str | None,
    interval: timedelta,
    reason: str,
) -> None:
    """Test a hybrid doorbell that changes between its battery and its wiring.

    Kept awake on its wiring, it streams and is read as often as a mains
    powered doorbell. A change of its power source reloads the entry once,
    which sets the doorbell up for its new source; the same source read
    again reloads nothing.
    """
    caplog.set_level(logging.INFO, logger=LOGGER)
    _hybrid(fake_device, before)
    await setup_integration(hass, mock_config_entry)
    runtime = mock_config_entry.runtime_data
    root = runtime.coordinators[runtime.device.info.device_id]
    assert runtime.device.info.streams is (before is not None)
    assert root.update_interval is not None

    with patch.object(
        hass.config_entries,
        "async_schedule_reload",
        wraps=hass.config_entries.async_schedule_reload,
    ) as reload:
        await advance(hass, freezer, root.update_interval)
        reload.assert_not_called()

        _set_power_mode(fake_device, after)
        await advance(hass, freezer, root.update_interval)
        await advance(hass, freezer, interval)

    reload.assert_called_once_with(ENTRY_ID)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    reloaded = mock_config_entry.runtime_data
    assert reloaded is not runtime
    assert reloaded.device.info.streams is (after is not None)
    assert reloaded.coordinators[reloaded.device.info.device_id].update_interval == (
        interval
    )
    assert _reload_logs(caplog) == [
        f"Reloading {mock_config_entry.title} because {reason}"
    ]


@pytest.mark.usefixtures("log_hunt")
@pytest.mark.parametrize("fixture_name", ["doorbell_d225"])
async def test_power_source_read_during_setup_never_reloads(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a hybrid doorbell that moves to its wiring between its connection and setup.

    The source the setup reads last is the one of the entry.
    """
    _hybrid(fake_device, None)
    on_battery = fake_device.responses["getDeviceInfo"]
    _set_power_mode(fake_device, "W-ALWAYS-ON")
    fake_device.set(
        "getDeviceInfo", [on_battery, fake_device.responses["getDeviceInfo"]]
    )
    mock_config_entry.add_to_hass(hass)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await hass.config_entries.async_setup(ENTRY_ID)
        await hass.async_block_till_done()
        await advance(hass, freezer)
        await advance(hass, freezer)

    reload.assert_not_called()
    assert mock_config_entry.runtime_data.device.info.battery_powered is False


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_paired_hybrid_doorbell_interval_follows_its_power(
    hass: HomeAssistant,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera paired with a hub that moves to its wiring and back.

    It is read as often as a mains powered camera while it runs on its
    wiring, and the entry is not reloaded for it.
    """
    camera = init_integration.runtime_data.coordinators[HUB_CAMERA_ID]
    child = fake_device.children[HUB_CAMERA_ID]
    assert camera.update_interval == BATTERY_UPDATE_INTERVAL

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        _set_power_mode(child, "W-ALWAYS-ON")
        await camera.async_refresh()
        assert camera.update_interval == UPDATE_INTERVAL

        _set_power_mode(child, None)
        await camera.async_refresh()

    assert camera.update_interval == BATTERY_UPDATE_INTERVAL
    reload.assert_not_called()


@pytest.mark.usefixtures("log_hunt")
async def test_reloaded_entry_reads_new_components(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a firmware that brings a component brings its entity with the reload.

    The camera announces no LED until it runs the new firmware, which the
    entry only learns by connecting again.
    """
    components = fake_device.responses["getAppComponentList"]
    names = components["app_component"]["app_component_list"]
    fake_device.set(
        "getAppComponentList",
        components
        | {
            "app_component": components["app_component"]
            | {"app_component_list": [item for item in names if item["name"] != "led"]}
        },
    )
    led = partial(
        entity_registry.async_get_entity_id, Platform.SWITCH, DOMAIN, f"{ENTRY_ID}_led"
    )
    await setup_integration(hass, mock_config_entry)
    assert led() is None

    fake_device.set("getAppComponentList", components)
    await advance(hass, freezer)
    assert led() is None

    with patch.object(
        hass.config_entries,
        "async_schedule_reload",
        wraps=hass.config_entries.async_schedule_reload,
    ) as reload:
        fake_device.set(*_running(fake_device, NEW_FIRMWARE))
        await advance(hass, freezer)
        await advance(hass, freezer)

    reload.assert_called_once_with(ENTRY_ID)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert (entity_id := led()) is not None
    assert hass.states.get(entity_id).state == STATE_ON


@pytest.mark.usefixtures("log_hunt")
async def test_firmware_read_during_setup_never_reloads(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a firmware that changes between the connection and the first refresh.

    The version the setup reads last is the one of the entry, and the
    version the registry kept from an earlier setup is never compared.
    """
    method, before = _running(
        fake_device, fake_device.identity[FIRMWARE_MEMBER[fake_device.dialect]]
    )
    fake_device.set(method, [before, _running(fake_device, NEW_FIRMWARE)[1]])
    mock_config_entry.add_to_hass(hass)
    device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID,
        identifiers={(DOMAIN, ENTRY_ID)},
        sw_version="0.9.0 Build 200101 Rel.10101n",
    )

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await hass.config_entries.async_setup(ENTRY_ID)
        await hass.async_block_till_done()
        await advance(hass, freezer)
        await advance(hass, freezer)

    reload.assert_not_called()
    assert len(fake_device.requests(method)) > 2
    assert mock_config_entry.runtime_data.device.info.sw_version == NEW_FIRMWARE
    device_entry = device_registry.async_get_device_by_identifier(
        (DOMAIN, ENTRY_ID), ENTRY_ID
    )
    assert device_entry is not None
    assert device_entry.sw_version == NEW_FIRMWARE


@pytest.mark.usefixtures("log_hunt")
async def test_first_firmware_reported_taken_without_reload(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a device that reports no firmware version at its connection.

    The first version it reports is taken as the one of the entry, a read
    without a version changes nothing, and a later change reloads the entry.
    """
    caplog.set_level(logging.INFO, logger=LOGGER)
    installed = fake_device.identity[FIRMWARE_MEMBER[fake_device.dialect]]
    fake_device.set(*_running(fake_device, None))
    await setup_integration(hass, mock_config_entry)
    assert mock_config_entry.runtime_data.device.info.sw_version is None

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        for version in (None, installed, None):
            fake_device.set(*_running(fake_device, version))
            await advance(hass, freezer)
        reload.assert_not_called()

        fake_device.set(*_running(fake_device, NEW_FIRMWARE))
        await advance(hass, freezer)
        await advance(hass, freezer)

    reload.assert_called_once_with(ENTRY_ID)
    assert _reload_logs(caplog) == [
        f"Reloading {mock_config_entry.title} because its firmware changed from "
        f"{installed} to {NEW_FIRMWARE}"
    ]


@pytest.mark.usefixtures("init_integration")
async def test_firmware_change_while_unloading_reloads_nothing(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a new firmware read while the entry is unloaded.

    The next setup reads it, so nothing is reloaded; the entry still loaded
    after that read is reloaded at the next one.
    """
    runtime = mock_config_entry.runtime_data
    root = runtime.coordinators[runtime.device.info.device_id]
    fake_device.set(*_running(fake_device, NEW_FIRMWARE))

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        mock_config_entry.mock_state(hass, ConfigEntryState.UNLOAD_IN_PROGRESS)
        await root.async_refresh()
        reload.assert_not_called()

        mock_config_entry.mock_state(hass, ConfigEntryState.LOADED)
        await root.async_refresh()

    reload.assert_called_once_with(ENTRY_ID)


@pytest.mark.usefixtures("log_hunt")
@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_child_firmware_reloads_nothing(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test devices paired with a hub that run a new firmware.

    The hub reads their components again once it lists them with it, so
    the entry is not reloaded.
    """
    child = fake_device.children[HUB_CAMERA_ID]
    components = COMPONENT_LIST[fake_device.dialect]
    reads = len(fake_device.requests(components))
    child.set("getDeviceInfo", _renamed(child, "Garden camera", NEW_FIRMWARE))
    fake_device.relist(HUB_CAMERA_ID, sw_ver=NEW_FIRMWARE)
    fake_device.relist(HUB_SENSOR_ID, fw_ver=NEW_FIRMWARE)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)

    reload.assert_not_called()
    assert len(fake_device.requests(components)) > reads
    assert {
        device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{ENTRY_ID}_{device_id}"), ENTRY_ID
        ).sw_version
        for device_id in (HUB_CAMERA_ID, HUB_SENSOR_ID)
    } == {NEW_FIRMWARE}


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_child_with_the_mac_address_of_its_hub(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera the hub lists with the MAC address of the hub itself.

    The camera gets a device of its own, linked to the hub, which keeps the
    address.
    """
    _listed_with_the_hub_mac(fake_device)

    await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    hub_entry = device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID)
    camera_entry = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    assert hub_entry.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:00:00:a2:00")}
    assert camera_entry.connections == set()
    assert camera_entry.via_device_id == hub_entry.id
    assert hass.states.get("switch.garden_camera_led").state == STATE_ON


async def test_registry_left_alone_while_identity_stays(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test that a refresh that brings the same identity writes nothing."""
    with patch.object(
        device_registry,
        "async_update_device",
        wraps=device_registry.async_update_device,
    ) as update:
        await advance(hass, freezer)

    update.assert_not_called()


async def test_identity_changed_before_registration(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a firmware that changed between the connection and the first read."""
    fake_device.set(
        "getDeviceInfo",
        [
            fake_device.responses["getDeviceInfo"],
            _renamed(fake_device, "Living room camera", "1.5.0"),
        ],
    )

    await setup_integration(hass, mock_config_entry)

    assert (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, ENTRY_ID), ENTRY_ID
        ).sw_version
        == "1.5.0"
    )


async def _async_snapshot(
    entry: TapoKasaConfigEntry, coordinator: TapoKasaCoordinator
) -> bytes:
    """Return a still of the device of a coordinator, through its shared media."""
    media = await entry.runtime_data.media.async_get(entry, coordinator)
    return await media.session.async_snapshot(
        user_id=await media.recordings.async_user_id()
    )


async def test_media_shared_by_device(
    init_integration: TapoKasaConfigEntry, media_wire: MediaWire
) -> None:
    """Test that a device has one media service, which connects when first used."""
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()

    media = await runtime.media.async_get(init_integration, coordinator)
    assert await runtime.media.async_get(init_integration, coordinator) is media
    assert media.recordings.device is coordinator.device
    assert media.recordings.time_zone == ZoneInfo("Europe/Paris")
    assert not media_wire.dials

    assert await _async_snapshot(init_integration, coordinator) == JPEG
    assert await _async_snapshot(init_integration, coordinator) == JPEG
    assert [dial[:2] for dial in media_wire.dials] == [(HOST, MEDIA_PORT)]
    assert media_wire.last.lines[0] == "POST /stream HTTP/1.1"


async def test_media_day_search_names_the_session_client(
    init_integration: TapoKasaConfigEntry, fake_device: FakeDevice
) -> None:
    """Test that the day searches of a device name the client as its media session.

    A device that refuses its own identifiers is searched with the identity
    of the client, which is the one the media session of the device carries.
    """
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()
    refused = -71103
    fake_device.set(
        "searchVideoOfDay",
        [refused, refused, {"playback": {"search_video_results": []}}],
    )
    media = await runtime.media.async_get(init_integration, coordinator)

    assert await media.recordings.async_recordings(date(2025, 12, 20)) == ()

    *_, search = fake_device.requests("searchVideoOfDay")
    assert search.params["playback"]["search_video_utility"] == {
        "channel": 0,
        "date": "20251220",
        "start_index": 0,
        "end_index": 999,
        "player_id": media.session.player.hex,
    }


async def test_media_concurrent_first_calls(
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test that calls made before any media service exists share one."""
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()

    first, second = await gather(
        runtime.media.async_get(init_integration, coordinator),
        runtime.media.async_get(init_integration, coordinator),
    )

    assert first is second


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_media_of_hub_child(
    init_integration: TapoKasaConfigEntry, media_wire: MediaWire
) -> None:
    """Test that a camera paired with a hub has its own media, through the hub."""
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]
    camera = runtime.coordinators[HUB_CAMERA_ID]

    hub_media = await runtime.media.async_get(init_integration, hub)
    camera_media = await runtime.media.async_get(init_integration, camera)
    assert camera_media is not hub_media
    assert camera_media.recordings.device is camera.device
    assert camera_media.recordings.time_zone == ZoneInfo("Europe/Paris")

    assert await _async_snapshot(init_integration, camera) == JPEG
    assert [dial[:2] for dial in media_wire.dials] == [(HOST, MEDIA_PORT)]
    assert media_wire.last.lines[0].startswith(
        f"POST /stream?deviceId={HUB_CAMERA_ID}&"
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("by_hand", [False, True])
async def test_media_of_hub_child_let_go(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
    media_wire: MediaWire,
    by_hand: bool,
) -> None:
    """Test that a camera of the hub let go closes its connection through the hub.

    The entry lets it go after enough complete lists without it, or as the
    user removes it once the latest complete list missed it. The media
    service of the hub stays as it is, and the camera listed again gets a
    new one.
    """
    runtime = init_integration.runtime_data
    coordinators = runtime.coordinators
    hub = coordinators[runtime.device.info.device_id]
    listing = fake_device.responses["getChildDeviceList"]
    hub_media = await runtime.media.async_get(init_integration, hub)
    media = await runtime.media.async_get(init_integration, coordinators[HUB_CAMERA_ID])
    assert await _async_snapshot(init_integration, coordinators[HUB_CAMERA_ID]) == JPEG
    link = media_wire.last

    _relist(fake_device, _without(HUB_CAMERA_ID))
    for _ in range(1 if by_hand else CHILD_REMOVAL_LISTS):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    if by_hand:
        await media_wire.settle()
        assert not link.closed
        assert await async_remove_config_entry_device(
            hass,
            init_integration,
            device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID),
        )
    await media_wire.settle()

    assert HUB_CAMERA_ID not in coordinators
    assert link.closed
    with pytest.raises(TapoKasaConnectionError):
        await media.session.async_snapshot(user_id=1)
    assert len(media_wire.dials) == 1
    assert await runtime.media.async_get(init_integration, hub) is hub_media

    fake_device.set("getChildDeviceList", listing)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    camera = coordinators[HUB_CAMERA_ID]
    assert await runtime.media.async_get(init_integration, camera) is not media
    assert await _async_snapshot(init_integration, camera) == JPEG
    assert len(media_wire.dials) == 2


@pytest.mark.parametrize(
    "answer",
    [
        {"system": {"basic": {"timezone": "UTC+00:00", "zone_id": "Nowhere/Void"}}},
        {"system": {"basic": {"timezone": "UTC+00:00", "zone_id": 7}}},
        {"system": {"basic": {"timezone": "UTC+00:00"}}},
    ],
)
async def test_media_time_zone_follows_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
    answer: Any,
) -> None:
    """Test the time zone of the recordings, from the latest read of the device.

    A device that tells no time zone known here is taken to be in the time
    zone of Home Assistant.
    """
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()
    media = await runtime.media.async_get(init_integration, coordinator)

    fake_device.set("getTimezone", answer)
    await advance(hass, freezer)
    assert await runtime.media.async_get(init_integration, coordinator) is media
    assert media.recordings.time_zone is dt_util.get_default_time_zone()
    assert media.recordings.time_zone != ZoneInfo("Europe/Paris")

    fake_device.set(
        "getTimezone",
        {"system": {"basic": {"timezone": "UTC-05:00", "zone_id": "America/Toronto"}}},
    )
    await advance(hass, freezer)
    await runtime.media.async_get(init_integration, coordinator)
    assert media.recordings.time_zone == ZoneInfo("America/Toronto")


async def test_media_time_zone_while_refused(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the time zone of the recordings while the device refuses to tell it.

    The zone last read stays until the read is given up, then the time zone
    of Home Assistant stands in.
    """
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()
    media = await runtime.media.async_get(init_integration, coordinator)

    fake_device.set("getTimezone", REFUSED)
    await advance(hass, freezer)
    await runtime.media.async_get(init_integration, coordinator)
    assert media.recordings.time_zone == ZoneInfo("Europe/Paris")

    await give_up(hass, freezer, runtime.device, catalog.TIMEZONE)
    await runtime.media.async_get(init_integration, coordinator)
    assert media.recordings.time_zone is dt_util.get_default_time_zone()


async def test_media_closed_at_unload(
    hass: HomeAssistant, init_integration: TapoKasaConfigEntry, media_wire: MediaWire
) -> None:
    """Test that unloading the entry closes the media connections for good."""
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()
    media = await runtime.media.async_get(init_integration, coordinator)
    assert await _async_snapshot(init_integration, coordinator) == JPEG

    assert await hass.config_entries.async_unload(init_integration.entry_id)
    await media_wire.settle()

    assert media_wire.last.closed
    with pytest.raises(TapoKasaConnectionError):
        await media.session.async_snapshot(user_id=1)
    assert len(media_wire.dials) == 1
    with pytest.raises(HomeAssistantError) as raised:
        await runtime.media.async_get(init_integration, coordinator)
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "media_closed"
    assert MESSAGES["media_closed"]["message"]


async def test_media_refused_after_unload_without_use(
    hass: HomeAssistant, init_integration: TapoKasaConfigEntry
) -> None:
    """Test that a media service requested after the unload is never created.

    The entry used no media service before it unloaded.
    """
    runtime = init_integration.runtime_data
    (coordinator,) = runtime.coordinators.values()

    assert await hass.config_entries.async_unload(init_integration.entry_id)

    with pytest.raises(HomeAssistantError) as raised:
        await runtime.media.async_get(init_integration, coordinator)
    assert raised.value.translation_key == "media_closed"


@pytest.mark.parametrize(
    ("known", "found", "login_version"),
    [
        pytest.param(
            (TapoKasaEncryption.PASSTHROUGH, 3),
            (TapoKasaEncryption.PASSTHROUGH, 2),
            3,
            id="lower_generation_announced",
        ),
        pytest.param(
            (TapoKasaEncryption.PASSTHROUGH, 3),
            (TapoKasaEncryption.PASSTHROUGH, None),
            3,
            id="no_generation_announced",
        ),
        pytest.param(
            (TapoKasaEncryption.PASSTHROUGH, 2),
            (TapoKasaEncryption.PASSTHROUGH, 3),
            3,
            id="higher_generation_announced",
        ),
        pytest.param(
            (TapoKasaEncryption.PASSTHROUGH, None),
            (TapoKasaEncryption.TPAP, None),
            None,
            id="no_generation_known",
        ),
        pytest.param(
            (TapoKasaEncryption.KLAP, 2),
            (TapoKasaEncryption.KLAP, 1),
            2,
            id="klap",
        ),
        pytest.param(
            (TapoKasaEncryption.AES, 2),
            (TapoKasaEncryption.KLAP, None),
            2,
            id="key_exchange_to_klap",
        ),
        pytest.param(
            (TapoKasaEncryption.KLAP, 2),
            (TapoKasaEncryption.TPAP, None, TapoKasaDialect.SMART),
            2,
            id="klap_to_spake2p",
        ),
    ],
)
def test_renewed_connection(
    known: tuple[TapoKasaEncryption, int | None],
    found: tuple[TapoKasaEncryption, int | None]
    | tuple[TapoKasaEncryption, int | None, TapoKasaDialect],
    login_version: int | None,
) -> None:
    """Test that a login learned without credentials is taken at the known generation.

    A stronger login scheme of the same dialect is taken, and a login
    generation is never lowered.
    """

    def connection(
        encryption: TapoKasaEncryption,
        version: int | None,
        dialect: TapoKasaDialect | None = None,
    ) -> TapoKasaConnection:
        """Return connection parameters of a scheme at a login generation."""
        return replace(connection_of(encryption, dialect), login_version=version)

    assert renewed_connection(connection(*known), probed := connection(*found)) == (
        replace(probed, login_version=login_version)
    )


@pytest.mark.parametrize(
    ("known", "found"),
    [
        pytest.param(
            connection_of(TapoKasaEncryption.KLAP),
            connection_of(TapoKasaEncryption.AES),
            id="klap_to_key_exchange",
        ),
        pytest.param(
            connection_of(TapoKasaEncryption.TPAP, TapoKasaDialect.SMART),
            connection_of(TapoKasaEncryption.AES),
            id="spake2p_to_key_exchange",
        ),
        pytest.param(
            connection_of(TapoKasaEncryption.TPAP, TapoKasaDialect.SMART),
            connection_of(TapoKasaEncryption.KLAP),
            id="spake2p_to_klap",
        ),
        pytest.param(
            connection_of(TapoKasaEncryption.TPAP),
            replace(connection_of(TapoKasaEncryption.PASSTHROUGH), login_version=3),
            id="camera_spake2p_to_digest_login",
        ),
        pytest.param(
            connection_of(TapoKasaEncryption.PASSTHROUGH),
            connection_of(TapoKasaEncryption.TPAP, TapoKasaDialect.SMART),
            id="camera_to_smart",
        ),
        pytest.param(
            connection_of(TapoKasaEncryption.KLAP),
            connection_of(TapoKasaEncryption.TPAP),
            id="smart_to_camera",
        ),
    ],
)
def test_renewed_connection_refuses_weaker_login(
    known: TapoKasaConnection, found: TapoKasaConnection
) -> None:
    """Test that a weaker login learned without credentials is refused.

    A weaker login scheme of the same dialect, or any scheme of another
    dialect, is reported as a device the client does not support, without
    a scheme to try instead.
    """
    with pytest.raises(TapoKasaUnsupportedError) as raised:
        renewed_connection(known, found)

    assert raised.value.scheme is None


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_sub_ghz_device_follows_hub(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a sub-GHz device publishes what its hub lists, at each hub refresh.

    Its own refresh, which wakes the device, does not run for that; its
    listeners only hear of a change, and its registry entry takes the new
    name and firmware, while a name the user gave stays. A device the user
    removed by hand is not registered again.
    """
    climate = init_integration.runtime_data.coordinators[CLIMATE_ID]
    published: list[float] = []
    unsubscribe = climate.async_add_listener(
        lambda: published.append(climate.data.get(catalog.CHILD_ENTRY, "current_temp"))
    )
    device_entry = climate.async_device_entry()
    device_registry.async_update_device(device_entry.id, name_by_user="Pantry")

    with patch.object(
        climate.device, "async_refresh", wraps=climate.device.async_refresh
    ) as refresh:
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        assert not published
        fake_device._relist(
            CLIMATE_ID,
            lambda entry: (
                entry
                | {
                    "nickname": _encoded("Wine cellar climate"),
                    "fw_ver": "1.6.0 Build 250101 Rel.100000",
                    "current_temp": 12.5,
                }
            ),
        )
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        refresh.assert_not_awaited()

    assert published == [12.5]
    device_entry = device_registry.async_get(device_entry.id)
    assert (device_entry.name, device_entry.name_by_user, device_entry.sw_version) == (
        "Wine cellar climate",
        "Pantry",
        "1.6.0 Build 250101 Rel.100000",
    )

    device_registry.async_remove_device(device_entry.id)
    fake_device._relist(
        CLIMATE_ID, lambda entry: entry | {"nickname": _encoded("Attic climate")}
    )
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert climate.device.info.name == "Attic climate"
    assert climate.async_device_entry() is None
    unsubscribe()


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_child_out_of_reach_logged_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a device the hub lists out of reach and within reach in turn.

    Each change is logged once, however many refreshes of the hub list the
    device the same way, and every later change is logged again.
    """
    caplog.set_level(logging.INFO, logger=LOGGER)
    climate = init_integration.runtime_data.coordinators[CLIMATE_ID]

    for _ in range(2):
        for reach, online in ((fake_device.offline, False), (fake_device.online, True)):
            reach(CLIMATE_ID)
            await advance(hass, freezer, HUB_UPDATE_INTERVAL)
            await advance(hass, freezer, HUB_UPDATE_INTERVAL)
            assert climate.online is online

    assert (
        _coordinator_logs(caplog, logging.INFO)
        == [
            "Kitchen climate is out of reach of Kitchen hub",
            "Kitchen climate is within reach of Kitchen hub again",
        ]
        * 2
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_write_to_device_hub_no_longer_lists(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a write to a paired camera the latest complete list of its hub misses.

    The write is refused without any request, as a device no longer paired
    rather than out of reach, while any other failure keeps its own
    translation. The device reached directly is never missed.
    """
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]
    child = runtime.coordinators[HUB_CAMERA_ID]
    _relist(fake_device, _without(HUB_CAMERA_ID))
    await advance(hass, freezer)

    with pytest.raises(HomeAssistantError) as raised:
        await async_execute(child, child.device.async_call("setLedStatus"))

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "child_removed"
    assert not fake_device.children[HUB_CAMERA_ID].requests("setLedStatus")
    refused = TapoKasaDeviceError(code=REFUSED, method="setLedStatus")
    assert child.failure_translation(refused) == error_translation(refused)
    assert child.unlisted
    assert not hub.unlisted


def test_trigger_callback_declared_once() -> None:
    """Test that the trigger log poller and its protocol share one callback type."""
    assert {
        get_annotations(register)["listener"]
        for register in (TapoKasaTriggerPoller.register, TapoKasaHubEvents.register)
    } == {TapoKasaTriggerCallback}


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_children_follow_hub_failure(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the paired devices are out of reach while their hub fails.

    A single failure of the hub keeps them, the next one in a row does not,
    and the recovery of the hub brings them back.
    """
    coordinators = init_integration.runtime_data.coordinators
    hub, climate, motion = coordinators.values()
    notified: list[bool] = []
    climate.async_add_listener(lambda: notified.append(climate.online))
    identity = fake_device.responses["get_device_info"]
    fake_device.set("get_device_info", [SMART_REFUSED, SMART_REFUSED, identity])

    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert hub.last_update_success
    assert climate.online
    assert not notified

    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert not hub.last_update_success
    assert not climate.online
    assert not motion.online
    assert notified == [False]

    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert hub.last_update_success
    assert climate.online
    assert motion.online
    assert notified == [False, True]


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_device_paired_then_unpaired_while_running(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a device the hub pairs, then forgets, while the entry runs.

    The paired device gets its coordinator and its registry entry, linked to
    the hub and without network address, and the platforms are told. Its
    first read runs as a task named after its name, since Home Assistant
    logs the names of the tasks that do not end in time, never after its
    identifier. The device the hub forgets leaves after enough complete
    lists without it, even when the user already removed it by hand.
    """
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]
    signals: list[None] = []
    async_dispatcher_connect(
        hass,
        SIGNAL_NEW_DEVICE.format(ENTRY_ID),
        callback(lambda: signals.append(None)),
    )
    motion = next(
        entry
        for entry in listed_entries(fake_device.responses, fake_device.dialect)
        if entry["device_id"] == MOTION_ID
    )
    _relist(
        fake_device,
        lambda entries: [
            *entries,
            motion
            | {
                "device_id": PAIRED_ID,
                "nickname": _encoded("Porch motion"),
                "mac": "020000001002",
            },
        ],
    )
    fake_device._edit(
        COMPONENT_LIST[fake_device.dialect],
        COMPONENT_LIST_KEY,
        lambda entries: [
            *entries,
            next(entry for entry in entries if entry["device_id"] == MOTION_ID)
            | {"device_id": PAIRED_ID},
        ],
    )

    with patch.object(
        ConfigEntry,
        "async_create_background_task",
        autospec=True,
        side_effect=ConfigEntry.async_create_background_task,
    ) as create_task:
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    names = [
        call.kwargs["name"] if "name" in call.kwargs else call.args[3]
        for call in create_task.call_args_list
    ]
    assert f"{DOMAIN} first refresh of Porch motion" in names
    assert not [name for name in names if PAIRED_ID in name]
    paired = runtime.coordinators[PAIRED_ID]
    assert (paired.name, paired.hub, paired.update_interval) == (
        "Porch motion",
        hub,
        BATTERY_UPDATE_INTERVAL,
    )
    assert signals == [None]
    device_entry = paired.async_device_entry()
    assert device_entry.name == "Porch motion"
    assert not device_entry.connections
    assert device_entry.via_device_id == hub.async_device_entry().id
    assert not fake_device.relays()

    _relist(fake_device, _without(PAIRED_ID))
    for _ in range(CHILD_REMOVAL_LISTS - 1):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert not paired.online
    device_registry.async_remove_device(device_entry.id)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert PAIRED_ID not in runtime.coordinators
    assert signals == [None, None]
    assert [*runtime.coordinators] == [hub.device.info.device_id, CLIMATE_ID, MOTION_ID]


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_new_devices_registered_at_a_bounded_pace(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a hub listing ever new devices cannot grow the registry without bound.

    Home Assistant keeps a record of every device it removes. The setup
    registers the hub and the two devices it pairs, which leaves room for
    one more device within the window: a hub that keeps replacing its
    devices by new ones gets one of them registered whatever the rounds, and
    the others wait, which a warning tells once. A reload starts no count
    over, and the devices already registered need no room. The waiting
    devices are registered once the earlier ones left the window, which is
    logged.
    """
    caplog.set_level(logging.INFO, logger=LOGGER)
    events = async_capture_events(hass, dr.EVENT_DEVICE_REGISTRY_UPDATED)
    rounds = [
        [f"{turn:02X}{index:038X}" for index in range(COPIES)] for turn in range(ROUNDS)
    ]

    with patch(ROOM_CONSTANT, ROOM):
        await setup_integration(hass, mock_config_entry)
        assert _created(events) == 1 + 2
        for device_ids in rounds:
            _copies(fake_device, *device_ids)
            for _ in range(CHILD_REMOVAL_LISTS):
                await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        coordinators = mock_config_entry.runtime_data.coordinators
        assert [*coordinators][1:] == [CLIMATE_ID, MOTION_ID]
        assert _created(events) == 1 + ROOM
        waits = [
            message
            for message in _coordinator_logs(caplog, logging.WARNING)
            if message.startswith("Devices")
        ]
        assert waits == [
            f"Devices {mock_config_entry.title} lists wait to be added, since at "
            f"most {ROOM} devices new to Home Assistant are added within 24 hours: "
            "they are added as earlier ones get older"
        ]

        await hass.config_entries.async_reload(ENTRY_ID)
        await hass.async_block_till_done()
        coordinators = mock_config_entry.runtime_data.coordinators
        assert [*coordinators][1:] == [CLIMATE_ID, MOTION_ID]
        assert _created(events) == 1 + ROOM

        await advance(hass, freezer, CHILD_ADOPTION_WINDOW)

    assert [*coordinators][1:] == [CLIMATE_ID, MOTION_ID, *rounds[-1]]
    assert _created(events) == 1 + ROOM + COPIES
    assert (
        f"No device {mock_config_entry.title} lists waits to be added any more"
        in _coordinator_logs(caplog, logging.INFO)
    )


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_removed_entry_forgets_its_registrations(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    encryption: TapoKasaEncryption,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that an entry added again after its removal gets its devices at once.

    The removal of the entry removes its devices from the registry, to which
    they are new again: the registrations of the removed entry no longer
    count, so that they do not leave the devices waiting.
    """
    with patch(ROOM_CONSTANT, 2):
        await setup_integration(hass, mock_config_entry)
        await hass.config_entries.async_remove(ENTRY_ID)
        await hass.async_block_till_done()
        await setup_integration(hass, entry := config_entry_of(fake_device, encryption))

    assert [*entry.runtime_data.coordinators][1:] == [CLIMATE_ID, MOTION_ID]
    assert not _coordinator_logs(caplog, logging.WARNING)


@pytest.mark.parametrize("fixture_name", ["hub_h100_paged"])
async def test_registry_pruned_from_complete_list(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a child list cut short removes no device from the registry.

    The devices the entry no longer stands for leave once as many lists
    read in full as the client waits for before it removes a child said so.
    """
    mock_config_entry.add_to_hass(hass)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_former")}
    )
    fake_device.shifted.add(CHILD_LIST[fake_device.dialect])

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    coordinators = mock_config_entry.runtime_data.coordinators
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert len(coordinators) == 1
    assert device_registry.async_get(former.id) is not None

    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert device_registry.async_get(former.id) is not None

    fake_device.shifted.clear()
    for _ in range(CHILD_REMOVAL_LISTS - 1):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        assert device_registry.async_get(former.id) is not None
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert device_registry.async_get(former.id) is None
    assert len(coordinators) == 1 + len(
        [*listed_entries(fake_device.responses, fake_device.dialect)]
    )


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR]])
async def test_cameras_listed_apart_registered(
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
) -> None:
    """Test that each camera a hub lists apart is a device of the entry, linked to the hub.

    It is registered under the entry and its own identifier, with its MAC
    address, its alias and its model. Its entities are disabled, with
    unique ids made of the entry, the camera and the setting they show.
    """
    hub_entry = device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID)
    coordinators = init_integration.runtime_data.coordinators
    hub_id = init_integration.runtime_data.device.info.device_id

    assert [*coordinators] == [hub_id, GARDEN_APART, PORCH_APART]
    for device_id, mac, name in (
        (GARDEN_APART, "02:00:00:00:c2:60", "Garden camera"),
        (PORCH_APART, "02:00:00:00:c2:61", "Porch camera"),
    ):
        assert coordinators[device_id].hub is coordinators[hub_id]
        device_entry = device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{ENTRY_ID}_{device_id}"), ENTRY_ID
        )
        assert device_entry.via_device_id == hub_entry.id
        assert device_entry.connections == {(dr.CONNECTION_NETWORK_MAC, mac)}
        assert (
            device_entry.name,
            device_entry.model,
            device_entry.hw_version,
            device_entry.sw_version,
        ) == (name, "C260", None, None)
        assert {
            entity.unique_id: entity.disabled_by
            for entity in er.async_entries_for_device(
                entity_registry, device_entry.id, include_disabled_entities=True
            )
        } == {
            f"{ENTRY_ID}_{device_id}_{key}": er.RegistryEntryDisabler.INTEGRATION
            for key in APART_SETTINGS
        }


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
async def test_camera_listed_apart_with_the_mac_address_of_its_hub(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera listed apart with the MAC address of the hub itself.

    The camera gets a device of its own, linked to the hub, which keeps the
    address.
    """
    _listed_apart_with_the_hub_mac(fake_device)

    await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    hub_entry = device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID)
    camera_entry = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}"), ENTRY_ID
    )
    assert hub_entry.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:00:00:a5:02")}
    assert camera_entry.connections == set()
    assert camera_entry.via_device_id == hub_entry.id


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR]])
async def test_camera_listed_apart_removed_then_listed_again(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test cameras a hub stops listing apart, lists again and lists anew, without a reload.

    A camera missing from the list goes out of reach at the first list
    without it and leaves the entry, with its device and its entities,
    after enough lists in a row. Listed again, it comes back with the same
    identifiers, and so does a camera listed for the first time.
    """
    caplog.set_level(logging.INFO, logger=LOGGER)
    coordinators = init_integration.runtime_data.coordinators
    garden = (DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}")
    unique_ids = {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
    }
    listing = [*general_entries(fake_device.responses)]
    signals: list[None] = []
    async_dispatcher_connect(
        hass,
        SIGNAL_NEW_DEVICE.format(ENTRY_ID),
        callback(lambda: signals.append(None)),
    )
    _relist_apart(fake_device, _without(GARDEN_APART))

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        for _ in range(CHILD_REMOVAL_LISTS - 1):
            await advance(hass, freezer)
            assert not coordinators[GARDEN_APART].online
            assert coordinators[GARDEN_APART].unlisted
            assert coordinators[PORCH_APART].online
            assert not coordinators[PORCH_APART].unlisted
        await advance(hass, freezer)

        assert GARDEN_APART not in coordinators
        assert device_registry.async_get_device_by_identifier(garden, ENTRY_ID) is None
        assert signals == [None]
        assert (
            "Removing Garden camera, which Hallway base no longer lists"
            in _coordinator_logs(caplog, logging.INFO)
        )

        _relist_apart(
            fake_device,
            lambda _: [
                *listing,
                listing[0] | {"device_id": SHED_APART, "alias": "Shed"},
            ],
        )
        await advance(hass, freezer)

    reload.assert_not_called()
    assert [*coordinators][1:] == [PORCH_APART, GARDEN_APART, SHED_APART]
    assert coordinators[GARDEN_APART].online
    assert not coordinators[GARDEN_APART].unlisted
    hub_entry = device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID)
    for device_id in (GARDEN_APART, SHED_APART):
        device_entry = device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{ENTRY_ID}_{device_id}"), ENTRY_ID
        )
        assert device_entry.via_device_id == hub_entry.id
    assert (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{ENTRY_ID}_{SHED_APART}"), ENTRY_ID
        ).name
        == "Shed"
    )
    assert {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
    } == unique_ids | {f"{ENTRY_ID}_{SHED_APART}_{key}" for key in APART_SETTINGS}
    assert signals == [None, None]


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
async def test_camera_listed_apart_removed_by_hand(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the user removes a camera listed apart only once its list misses it.

    It comes back with a new coordinator once the hub lists it again.
    """
    coordinators = init_integration.runtime_data.coordinators
    garden = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}"), ENTRY_ID
    )
    listing = [*general_entries(fake_device.responses)]
    refusal = await _async_refused_removal(hass, init_integration, garden)
    assert refusal.translation_key == "remove_listed_camera"
    assert refusal.translation_placeholders == {
        "device": garden.name,
        "hub": "Hallway base",
    }

    _relist_apart(fake_device, _without(GARDEN_APART))
    await advance(hass, freezer)
    assert await async_remove_config_entry_device(hass, init_integration, garden)
    assert GARDEN_APART not in coordinators

    _relist_apart(fake_device, lambda _: listing)
    await advance(hass, freezer)
    assert coordinators[GARDEN_APART].online


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
async def test_cameras_listed_apart_no_more_in_an_answer_that_omits_the_list(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a hub that lists no camera apart any more and leaves the list out.

    Its section of these cameras without the list is an empty list read in
    full: the user removes a camera once the hub answers it, and the other
    one leaves the entry, with its device, after enough of them in a row.
    """
    coordinators = init_integration.runtime_data.coordinators
    garden = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}"), ENTRY_ID
    )
    porch = (DOMAIN, f"{ENTRY_ID}_{PORCH_APART}")
    fake_device.set(catalog.GENERAL_CAMERAS.method, general_without_list())

    await advance(hass, freezer)
    assert not coordinators[PORCH_APART].online
    assert coordinators[PORCH_APART].unlisted
    assert await async_remove_config_entry_device(hass, init_integration, garden)
    assert GARDEN_APART not in coordinators

    for _ in range(CHILD_REMOVAL_LISTS - 2):
        await advance(hass, freezer)
        assert PORCH_APART in coordinators
    await advance(hass, freezer)

    assert PORCH_APART not in coordinators
    assert device_registry.async_get_device_by_identifier(porch, ENTRY_ID) is None


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR]])
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_camera_listed_apart_on_a_hub_refusing_the_list(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera listed apart whose hub starts refusing the list of such cameras.

    The hub is asked again at each refresh once the hold of the refusal
    before has passed, and the camera stays a device of the entry, with
    its entities available and showing what the latest list said, however
    many refusals come. The hub no longer tells whether it holds the
    camera, so the user may remove it, and it comes back once the hub
    answers the list again, without a reload.
    """
    coordinators = init_integration.runtime_data.coordinators
    camera = coordinators[GARDEN_APART]
    garden = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}"), ENTRY_ID
    )
    shown = {
        entity_id: state_of(hass, entity_id)
        for entity_id in hass.states.async_entity_ids(Platform.BINARY_SENSOR)
        if entity_id.startswith("binary_sensor.garden_camera")
    }
    assert shown
    listing = fake_device.responses[catalog.GENERAL_CAMERAS.method]
    fake_device.set(catalog.GENERAL_CAMERAS.method, NO_SUCH_METHOD)
    asked = len(fake_device.requests(catalog.GENERAL_CAMERAS.method))

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        for refusal in range(1, CHILD_REMOVAL_LISTS + 2):
            await advance(hass, freezer, timedelta(hours=1))
            assert len(fake_device.requests(catalog.GENERAL_CAMERAS.method)) == (
                asked + refusal
            )
            assert coordinators[GARDEN_APART] is camera
            assert camera.online
            assert not camera.unlisted
            assert {entity_id: state_of(hass, entity_id) for entity_id in shown} == (
                shown
            )

        assert await async_remove_config_entry_device(hass, init_integration, garden)
        await advance(hass, freezer, timedelta(hours=1))
        assert GARDEN_APART not in coordinators

        fake_device.set(catalog.GENERAL_CAMERAS.method, listing)
        await advance(hass, freezer, timedelta(hours=1))

    reload.assert_not_called()
    assert coordinators[GARDEN_APART] is not camera
    assert coordinators[GARDEN_APART].online
    assert {entity_id: state_of(hass, entity_id) for entity_id in shown} == shown


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR]])
@pytest.mark.parametrize("code", sorted(REQUEST_REFUSALS))
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "log_hunt")
async def test_cameras_listed_apart_refused_at_the_setup(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    code: int,
) -> None:
    """Test a hub that refuses the list of the cameras it lists apart at the setup.

    The hub does not know the request, and so does not have the list: the
    entry is set up with the hub alone, which is not asked for the list
    again however long the entry runs, and the refusal is logged once, at
    debug level, with no warning. A reload asks again, and the cameras the
    hub lists then get their coordinators, registry devices linked to the
    hub and entities.
    """
    caplog.set_level(logging.DEBUG, logger=INTEGRATION_LOGGER)
    method = catalog.GENERAL_CAMERAS.method
    listing = fake_device.responses[method]
    fake_device.set(method, code)
    await setup_integration(hass, mock_config_entry)
    coordinators = mock_config_entry.runtime_data.coordinators
    hub_id = mock_config_entry.runtime_data.device.info.device_id

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert [*coordinators] == [hub_id]
    assert mock_config_entry.runtime_data.device.general_refused
    assert (
        catalog.GENERAL_CAMERAS.key not in mock_config_entry.runtime_data.device.backoff
    )
    assert not hass.states.async_entity_ids(Platform.BINARY_SENSOR)

    fake_device.set(method, listing)
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        for _ in range(HOURLY_REFRESHES):
            await advance(hass, freezer, timedelta(hours=1))

    reload.assert_not_called()
    assert len(fake_device.requests(method)) == 1
    assert [*coordinators] == [hub_id]
    assert apart_refusals(caplog) == [logging.DEBUG]

    await hass.config_entries.async_reload(ENTRY_ID)
    await hass.async_block_till_done()

    assert not mock_config_entry.runtime_data.device.general_refused
    assert [*mock_config_entry.runtime_data.coordinators] == [
        hub_id,
        GARDEN_APART,
        PORCH_APART,
    ]
    hub_entry = device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID)
    for device_id in (GARDEN_APART, PORCH_APART):
        device_entry = device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{ENTRY_ID}_{device_id}"), ENTRY_ID
        )
        assert device_entry.via_device_id == hub_entry.id
        assert {
            entity.unique_id
            for entity in er.async_entries_for_device(
                entity_registry, device_entry.id, include_disabled_entities=True
            )
        } == {f"{ENTRY_ID}_{device_id}_{key}" for key in APART_SETTINGS}
    assert hass.states.async_entity_ids(Platform.BINARY_SENSOR)


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR]])
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "log_hunt")
async def test_new_firmware_asks_again_for_the_cameras_listed_apart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a hub whose firmware stops and starts having the list of the cameras apart.

    A refusal of the list as a request the hub does not know, from a hub
    that answered it since the connection, is held: the hub is asked again
    once the hold passed. A new firmware reloads the entry, and a hub that
    refuses the list at the connection then does not have it: the cameras
    it listed keep their registry devices, with their entities unavailable,
    and none gets a coordinator however long the entry runs. A firmware
    that has the list again reloads the entry once more, and they are back
    with the same registry devices.
    """
    method = catalog.GENERAL_CAMERAS.method
    listing = fake_device.responses[method]
    devices = {
        device_id: device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{ENTRY_ID}_{device_id}"), ENTRY_ID
        ).id
        for device_id in (GARDEN_APART, PORCH_APART)
    }
    shown = {
        entity.entity_id
        for device_id in devices.values()
        for entity in er.async_entries_for_device(entity_registry, device_id)
        if entity.domain == Platform.BINARY_SENSOR
    }
    assert shown
    hub_id = fake_device.device_id
    fake_device.set(method, NO_SUCH_METHOD)
    asked = len(fake_device.requests(method))

    for refusal in (1, 2):
        await advance(hass, freezer, timedelta(hours=1))
        assert len(fake_device.requests(method)) == asked + refusal
        assert (
            catalog.GENERAL_CAMERAS.key in init_integration.runtime_data.device.backoff
        )
        assert not init_integration.runtime_data.device.general_refused
        assert [*init_integration.runtime_data.coordinators] == [hub_id, *devices]

    fake_device.set(*_running(fake_device, NEW_FIRMWARE))
    await advance(hass, freezer, timedelta(hours=1))
    await hass.async_block_till_done()
    asked = len(fake_device.requests(method))
    for _ in range(HOURLY_REFRESHES):
        await advance(hass, freezer, timedelta(hours=1))

    assert init_integration.runtime_data.device.info.sw_version == NEW_FIRMWARE
    assert init_integration.runtime_data.device.general_refused
    assert len(fake_device.requests(method)) == asked
    assert [*init_integration.runtime_data.coordinators] == [hub_id]
    assert all(device_registry.async_get(device_id) for device_id in devices.values())
    assert {entity_id: state_of(hass, entity_id) for entity_id in shown} == (
        dict.fromkeys(shown, STATE_UNAVAILABLE)
    )

    fake_device.set(method, listing)
    fake_device.set(*_running(fake_device, OTHER_FIRMWARE))
    await advance(hass, freezer, timedelta(hours=1))
    await hass.async_block_till_done()

    assert init_integration.runtime_data.device.info.sw_version == OTHER_FIRMWARE
    assert not init_integration.runtime_data.device.general_refused
    assert {
        device_id: coordinator.async_device_entry().id
        for device_id, coordinator in init_integration.runtime_data.coordinators.items()
        if device_id != hub_id
    } == devices
    assert STATE_UNAVAILABLE not in {state_of(hass, entity_id) for entity_id in shown}


@pytest.mark.parametrize("fixture_name", ["hub_h200_empty"])
async def test_registry_pruned_while_the_hub_refuses_the_cameras_listed_apart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the registry of a hub that refuses the list of the cameras it lists apart.

    Some firmware does not know that list, which the hub refuses for good
    at the connection, so that the complete child lists count without it:
    the devices the entry no longer stands for leave once as many of them
    as for a child list alone said so, the first one at the setup. The
    cameras the record names as listed apart stay, out of reach, and one
    the list holds once a reload reads it keeps its registry device.
    """
    camera = next(general_entries(FakeDevice.load(GENERAL_HUB).responses))
    _list_apart(fake_device, camera)
    listing = fake_device.responses[catalog.GENERAL_CAMERAS.method]
    fake_device.set(catalog.GENERAL_CAMERAS.method, NO_SUCH_METHOD)
    mock_config_entry.add_to_hass(hass)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_former")}
    )
    garden = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}")}
    )
    hass_storage[RECORD] = {
        "version": 1,
        "minor_version": 1,
        "key": RECORD,
        "data": [f"{ENTRY_ID}_{GARDEN_APART}"],
    }

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    coordinators = mock_config_entry.runtime_data.coordinators
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.runtime_data.device.general_refused
    assert GARDEN_APART not in coordinators
    for _ in range(CHILD_REMOVAL_LISTS - 2):
        await advance(hass, freezer)
        assert device_registry.async_get(former.id) is not None
    await advance(hass, freezer)

    assert device_registry.async_get(former.id) is None
    assert device_registry.async_get(garden.id) is not None
    assert hass_storage[RECORD]["data"] == [f"{ENTRY_ID}_{GARDEN_APART}"]
    for _ in range(CHILD_REMOVAL_LISTS):
        await advance(hass, freezer)
    assert device_registry.async_get(garden.id) is not None

    fake_device.set(catalog.GENERAL_CAMERAS.method, listing)
    await hass.config_entries.async_reload(ENTRY_ID)
    await hass.async_block_till_done()

    assert (
        mock_config_entry.runtime_data.coordinators[GARDEN_APART]
        .async_device_entry()
        .id
        == garden.id
    )


@pytest.mark.parametrize("fixture_name", ["hub_h200_empty"])
async def test_recorded_camera_listed_apart_outlasts_the_child_lists(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a recorded camera listed apart whose list the hub answers only late.

    The hub refuses the list of the cameras it lists apart, with a code
    that tells no request it does not know, at the setup and at the
    refresh after it, so that the complete child lists count without it,
    then answers it in full without the camera the record names at the
    refresh that ends their count. The devices the entry no longer stands
    for leave then, while the recorded camera keeps its registry device and
    its place in the record until as many complete lists of these cameras
    as for a child list missed it.
    """
    method = catalog.GENERAL_CAMERAS.method
    _list_apart(
        fake_device, next(general_entries(FakeDevice.load(GENERAL_HUB).responses))
    )
    fake_device.set(method, UNKNOWN_CODE)
    mock_config_entry.add_to_hass(hass)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_former")}
    )
    garden = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}")}
    )
    hass_storage[RECORD] = {
        "version": 1,
        "minor_version": 1,
        "key": RECORD,
        "data": [f"{ENTRY_ID}_{GARDEN_APART}"],
    }

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    asked = len(fake_device.requests(method))
    await advance(hass, freezer)
    assert len(fake_device.requests(method)) == asked + 1
    assert not mock_config_entry.runtime_data.device.general_refused
    assert device_registry.async_get(former.id) is not None

    fake_device.set(method, catalog.nest(*catalog.GENERAL_LIST_PATH, value=[]))
    await advance(hass, freezer, timedelta(hours=1))

    assert len(fake_device.requests(method)) == asked + 2
    assert (state := mock_config_entry.runtime_data.device.general_state) is not None
    assert state.complete
    assert device_registry.async_get(former.id) is None
    for _ in range(CHILD_REMOVAL_LISTS - 1):
        assert device_registry.async_get(garden.id) is not None
        assert hass_storage[RECORD]["data"] == [f"{ENTRY_ID}_{GARDEN_APART}"]
        await advance(hass, freezer)
    assert device_registry.async_get(garden.id) is None
    assert hass_storage[RECORD]["data"] == []


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_camera_leaving_the_child_list_for_the_cameras_listed_apart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera of the child list that the hub then lists apart from it alone.

    The child list it leaves misses it, whatever the other list holds: the
    camera goes out of reach and the user may remove it by hand, after
    which it does not come back as the device relayed to. The refresh in
    which the client lets it go, once enough child lists missed it, reads
    the list of the cameras listed apart after the child list, and so adds
    it at once as a camera listed so.
    """
    listed = next(
        entry
        for entry in listed_entries(fake_device.responses, fake_device.dialect)
        if entry["device_id"] == HUB_CAMERA_ID
    )
    _list_apart(
        fake_device,
        next(general_entries(FakeDevice.load(GENERAL_HUB).responses))
        | {key: listed[key] for key in ("device_id", "mac", "alias")},
    )
    await setup_integration(hass, mock_config_entry)
    coordinators = mock_config_entry.runtime_data.coordinators
    camera = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    assert camera is not None
    assert not coordinators[HUB_CAMERA_ID].device.general

    _relist(fake_device, _without(HUB_CAMERA_ID))
    await advance(hass, freezer)

    assert coordinators[HUB_CAMERA_ID].unlisted
    assert not coordinators[HUB_CAMERA_ID].online
    assert await async_remove_config_entry_device(hass, mock_config_entry, camera)
    for _ in range(CHILD_REMOVAL_LISTS - 2):
        assert HUB_CAMERA_ID not in coordinators
        await advance(hass, freezer)
    assert HUB_CAMERA_ID not in coordinators

    await advance(hass, freezer)

    assert coordinators[HUB_CAMERA_ID].device.general
    assert coordinators[HUB_CAMERA_ID].online
    assert not coordinators[HUB_CAMERA_ID].unlisted


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
async def test_camera_listed_apart_follows_its_hub(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a camera listed apart shows what the latest list of its hub says.

    A new alias shows on its device page at the next refresh of the hub,
    and the camera is never asked anything itself.
    """
    coordinators = init_integration.runtime_data.coordinators
    _relist_apart(
        fake_device,
        lambda entries: [
            entries[0] | {"alias": "Garden gate", "plan_24h_record": True},
            *entries[1:],
        ],
    )

    await advance(hass, freezer)

    camera = coordinators[GARDEN_APART]
    assert camera.data.get(catalog.GENERAL_ENTRY, "plan_24h_record") is True
    assert (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}"), ENTRY_ID
        ).name
        == "Garden gate"
    )

    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)

    assert camera.last_update_success
    assert fake_device.relays() == []


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR, Platform.SWITCH]])
async def test_camera_listed_apart_adopted_by_the_child_list(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera a hub lists apart that its child list then adopts, without a reload.

    The refresh of the hub that replaces the device takes its coordinator,
    registry device and entities away, with a line in the log, and the next
    one gives them back under the same identifiers for the device relayed
    to, which is read through the hub and has the entities of a camera
    paired with it instead of those of a camera listed apart.
    """
    caplog.set_level(logging.INFO, logger=LOGGER)
    listing = deepcopy(fake_device.responses["getChildDeviceList"])
    camera = next(
        entry
        for entry in listed_entries(fake_device.responses, fake_device.dialect)
        if entry["device_id"] == HUB_CAMERA_ID
    )
    _relist(fake_device, _without(HUB_CAMERA_ID))
    _list_apart(
        fake_device,
        next(general_entries(FakeDevice.load(GENERAL_HUB).responses))
        | {key: camera[key] for key in ("device_id", "alias", "mac", "device_model")},
    )
    await setup_integration(hass, mock_config_entry)
    coordinators = mock_config_entry.runtime_data.coordinators
    hub = coordinators[mock_config_entry.runtime_data.device.info.device_id]
    assert coordinators[HUB_CAMERA_ID].device.general
    apart_ids = {f"{ENTRY_ID}_{HUB_CAMERA_ID}_{key}" for key in APART_SETTINGS}
    assert apart_ids <= {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
    }
    fake_device.set("getChildDeviceList", listing)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

        assert HUB_CAMERA_ID not in coordinators
        assert (
            device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID) is None
        )
        assert (
            "Setting Garden camera up again, which Hallway hub now lists another way"
            in _coordinator_logs(caplog, logging.INFO)
        )

        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    reload.assert_not_called()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    relayed = coordinators[HUB_CAMERA_ID]
    assert relayed.hub is hub
    assert not relayed.device.general
    assert relayed.last_update_success
    camera_entry = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    assert (
        camera_entry.via_device_id
        == device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID).id
    )
    unique_ids = {
        entity.unique_id
        for entity in er.async_entries_for_device(
            entity_registry, camera_entry.id, include_disabled_entities=True
        )
    }
    assert unique_ids.isdisjoint(apart_ids)
    assert f"{ENTRY_ID}_{HUB_CAMERA_ID}_led" in unique_ids
    assert hass.states.get("switch.garden_camera_led").state == STATE_ON


@pytest.mark.parametrize("fixture_name", ["hub_h200_empty"])
async def test_registry_pruned_once_both_lists_are_complete(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the list of the cameras a hub lists apart holds the registry too.

    However complete the child list, a list of those cameras cut short
    removes no device from the registry and counts for nothing: the
    devices the entry no longer stands for leave once as many lists of
    both read in full as for a child list alone said so, the first one at
    the setup.
    """
    camera = next(general_entries(FakeDevice.load(GENERAL_HUB).responses))
    _list_apart(fake_device, camera)
    mock_config_entry.add_to_hass(hass)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_former")}
    )

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    coordinators = mock_config_entry.runtime_data.coordinators
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert GARDEN_APART in coordinators

    _list_apart(fake_device, camera, "noise")
    for _ in range(CHILD_REMOVAL_LISTS):
        await advance(hass, freezer)
    assert device_registry.async_get(former.id) is not None
    assert coordinators[GARDEN_APART].online

    _list_apart(fake_device, camera)
    for _ in range(CHILD_REMOVAL_LISTS - 2):
        await advance(hass, freezer)
        assert device_registry.async_get(former.id) is not None
    await advance(hass, freezer)

    assert device_registry.async_get(former.id) is None
    assert (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}"), ENTRY_ID
        )
        is not None
    )


@pytest.mark.parametrize("fixture_name", ["hub_h200_empty"])
async def test_registry_pruned_with_a_section_of_cameras_that_omits_the_list(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the registry of a hub that lists no camera apart and leaves the list out.

    Its section of these cameras without the list is a list read in full,
    so that the devices the entry no longer stands for leave after as many
    complete lists of both as for a child list alone, the first one at the
    setup.
    """
    _list_apart(fake_device)
    fake_device.set(catalog.GENERAL_CAMERAS.method, general_without_list())
    mock_config_entry.add_to_hass(hass)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_former")}
    )

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert device_registry.async_get(former.id) is not None

    for _ in range(CHILD_REMOVAL_LISTS - 2):
        await advance(hass, freezer)
        assert device_registry.async_get(former.id) is not None
    await advance(hass, freezer)

    assert device_registry.async_get(former.id) is None


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
async def test_record_of_the_cameras_listed_apart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the record the entry keeps of the cameras its hub lists apart.

    The setup writes the registry identifiers of the cameras listed apart. A
    camera stays in the record while the client keeps it, out of reach,
    and leaves it with its registry device. The record is deleted with the
    entry.
    """
    assert hass_storage[RECORD]["data"] == RECORDED_APART
    _relist_apart(fake_device, _without(GARDEN_APART))

    for _ in range(CHILD_REMOVAL_LISTS - 1):
        await advance(hass, freezer)
        assert hass_storage[RECORD]["data"] == RECORDED_APART
    await advance(hass, freezer)
    assert hass_storage[RECORD]["data"] == [f"{ENTRY_ID}_{PORCH_APART}"]

    assert await hass.config_entries.async_remove(ENTRY_ID)
    await hass.async_block_till_done()
    assert RECORD not in hass_storage


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_record_drops_a_device_of_the_child_list(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a camera recorded as listed apart and now in the child list leaves the record.

    The device the child list holds is no camera listed apart any more, so
    that only that list can remove it, and it keeps its registry device.
    """
    hass_storage[RECORD] = {
        "version": 1,
        "minor_version": 1,
        "key": RECORD,
        "data": [f"{ENTRY_ID}_{HUB_CAMERA_ID}"],
    }

    await setup_integration(hass, mock_config_entry)

    assert hass_storage[RECORD]["data"] == []
    assert device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize("missed", [1, CHILD_REMOVAL_LISTS - 1, CHILD_REMOVAL_LISTS])
async def test_device_missed_by_first_lists(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    missed: int,
) -> None:
    """Test a paired device the first complete child lists after a restart miss.

    Its registry entry, its entities and what the user set on them stay
    until the hub lists it again, which brings its coordinator back on that
    same entry, unless every one of as many complete lists as the client
    waits for before it removes a child missed it.
    """
    mock_config_entry.add_to_hass(hass)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_{CLIMATE_ID}")}
    )
    device_registry.async_update_device(former.id, name_by_user="Pantry")
    entity = entity_registry.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        f"{ENTRY_ID}_{CLIMATE_ID}_temperature",
        config_entry=mock_config_entry,
        device_id=former.id,
    )
    entity_registry.async_update_entity(entity.entity_id, name="Pantry temperature")
    listing = fake_device.responses["get_child_device_list"]
    _relist(fake_device, _without(CLIMATE_ID))

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    for _ in range(missed - 1):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    coordinators = mock_config_entry.runtime_data.coordinators
    assert CLIMATE_ID not in coordinators
    if missed == CHILD_REMOVAL_LISTS:
        assert device_registry.async_get(former.id) is None
        assert entity_registry.async_get(entity.entity_id) is None
        return
    assert device_registry.async_get(former.id).name_by_user == "Pantry"

    fake_device.set("get_child_device_list", listing)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    for _ in range(CHILD_REMOVAL_LISTS):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    device_entry = coordinators[CLIMATE_ID].async_device_entry()
    assert (device_entry.id, device_entry.name_by_user) == (former.id, "Pantry")
    assert entity_registry.async_get(entity.entity_id).name == "Pantry temperature"


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_lists_without_member_after_a_restart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a hub that answers its child list without the list after a restart.

    Such answers tell nothing, not even that the hub has no children: the
    registry entries of the paired devices, their entities and what the user
    set on them stay, however many come, and the devices come back on them
    once the hub lists them again.
    """
    mock_config_entry.add_to_hass(hass)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_{CLIMATE_ID}")}
    )
    device_registry.async_update_device(former.id, name_by_user="Pantry")
    entity = entity_registry.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        f"{ENTRY_ID}_{CLIMATE_ID}_temperature",
        config_entry=mock_config_entry,
        device_id=former.id,
    )
    entity_registry.async_update_entity(entity.entity_id, name="Pantry temperature")
    method = CHILD_LIST[fake_device.dialect]
    listing = fake_device.responses[method]
    fake_device.set(method, {"start_index": 0, "sum": 0})

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    for _ in range(CHILD_REMOVAL_LISTS + 1):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    coordinators = mock_config_entry.runtime_data.coordinators
    assert len(coordinators) == 1
    assert device_registry.async_get(former.id).name_by_user == "Pantry"
    assert entity_registry.async_get(entity.entity_id).name == "Pantry temperature"

    fake_device.set(method, listing)
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    device_entry = coordinators[CLIMATE_ID].async_device_entry()
    assert (device_entry.id, device_entry.name_by_user) == (former.id, "Pantry")
    assert entity_registry.async_get(entity.entity_id).name == "Pantry temperature"


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.parametrize("recorded", [True, False], ids=["recorded", "unrecorded"])
async def test_camera_hub_lists_without_member_after_a_restart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    recorded: bool,
) -> None:
    """Test a camera hub that answers its child list without the list after a restart.

    Its list of the cameras it lists apart is complete at each refresh. A
    camera that list held before the restart and no longer holds, which the
    record of the entry names, leaves the registry with its entities once as
    many complete lists of these cameras as the client waits for before it
    removes a child missed it. A device the record does not name may be one
    of the child list, which tells nothing: it stays however many lists
    come, and so does the paired device of the child list, with what the
    user set on it, which comes back on the same registry entry once the hub
    lists it again.
    """
    mock_config_entry.add_to_hass(hass)
    shed = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_{SHED_APART}")}
    )
    shed_setting = entity_registry.async_get_or_create(
        Platform.BINARY_SENSOR,
        DOMAIN,
        f"{ENTRY_ID}_{SHED_APART}_{APART_SETTINGS[0]}",
        config_entry=mock_config_entry,
        device_id=shed.id,
    )
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID,
        identifiers={(DOMAIN, f"{ENTRY_ID}_{HUB_CLIMATE_ID}")},
    )
    device_registry.async_update_device(former.id, name_by_user="Pantry")
    entity = entity_registry.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        f"{ENTRY_ID}_{HUB_CLIMATE_ID}_temperature",
        config_entry=mock_config_entry,
        device_id=former.id,
    )
    entity_registry.async_update_entity(entity.entity_id, name="Pantry temperature")
    if recorded:
        hass_storage[RECORD] = {
            "version": 1,
            "minor_version": 1,
            "key": RECORD,
            "data": [f"{ENTRY_ID}_{SHED_APART}"],
        }

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    for _ in range(CHILD_REMOVAL_LISTS - 2):
        await advance(hass, freezer)
        assert device_registry.async_get(shed.id) is not None
    for _ in range(2):
        await advance(hass, freezer)
        assert (device_registry.async_get(shed.id) is None) is recorded
        assert (entity_registry.async_get(shed_setting.entity_id) is None) is recorded

    coordinators = mock_config_entry.runtime_data.coordinators
    assert [*coordinators][1:] == [GARDEN_APART, PORCH_APART]
    assert hass_storage[RECORD]["data"] == RECORDED_APART
    assert device_registry.async_get(former.id).name_by_user == "Pantry"
    assert entity_registry.async_get(entity.entity_id).name == "Pantry temperature"

    # The first answer of each child read of that fixture lists the sensor.
    listing = FakeDevice.load(SENSOR_HUB).responses
    for method in (
        CHILD_LIST[fake_device.dialect],
        COMPONENT_LIST[fake_device.dialect],
    ):
        fake_device.set(method, listing[method][0])
    await advance(hass, freezer)

    device_entry = coordinators[HUB_CLIMATE_ID].async_device_entry()
    assert (device_entry.id, device_entry.name_by_user) == (former.id, "Pantry")
    assert entity_registry.async_get(entity.entity_id).name == "Pantry temperature"
    assert hass_storage[RECORD]["data"] == RECORDED_APART


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_child_reads_what_its_entities_show(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a sub-GHz device is only asked again for the reads listened to.

    Each read answers once. Afterwards a read is only sent again while an
    entity listens to it, or to a read shown together with it, so that the
    battery powered device is woken for nothing else.
    """
    climate = init_integration.runtime_data.coordinators[CLIMATE_ID]
    child = fake_device.children[CLIMATE_ID]

    def sent() -> list[str]:
        """Return the methods the device ran since the last call, and forget them."""
        methods = [call.method for call in child.calls]
        child.calls.clear()
        return methods

    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert not sent()
    # The two sensors are due together and their reads wait for one another.
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert sorted(sent()) == [
        "get_connect_cloud_state",
        "get_fw_download_state",
        "get_latest_fw",
    ]

    await advance(hass, freezer, timedelta(hours=1))
    assert not sent()

    climate.async_add_listener(lambda: None, catalog.SMART_LATEST_FW)
    climate.async_add_listener(lambda: None, "not a read")
    await advance(hass, freezer, timedelta(hours=1))
    assert sent() == ["get_fw_download_state"]

    climate.async_add_listener(lambda: None, catalog.SMART_CLOUD)
    await advance(hass, freezer, timedelta(hours=1))
    assert sorted(sent()) == ["get_connect_cloud_state", "get_fw_download_state"]


@pytest.mark.parametrize(
    ("fixture_name", "device_id"),
    [(DEFAULT_FIXTURE, None), (HUB_FIXTURE, HUB_CAMERA_ID)],
)
@pytest.mark.parametrize("platforms", [[]])
async def test_camera_reads_what_its_entities_show(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
    device_id: str | None,
) -> None:
    """Test that a camera, reached directly or through a hub, reads what is used.

    With no entity listening to a read, the camera is only asked again for
    its identity and the reads something else uses, such as its privacy
    mode and its memory card. A read is asked for again at the next refresh
    once an entity listens to it, together with the reads its entity shows
    besides, and no longer once nothing listens to it.
    """
    runtime = init_integration.runtime_data
    coordinator = runtime.coordinators[device_id or runtime.device.info.device_id]
    camera = fake_device if device_id is None else fake_device.children[device_id]
    interval = coordinator.update_interval
    assert interval is not None
    answered = {call.method for call in camera.calls}
    firmware = answered & {
        catalog.FIRMWARE_LATEST.method,
        catalog.FIRMWARE_STATUS.method,
        catalog.AUTO_UPGRADE.method,
    }
    optional = {catalog.LED.method, catalog.MOTION_DETECTION.method} | firmware
    assert optional <= answered
    assert catalog.FIRMWARE_STATUS.method in firmware
    # The platforms keep a listener without a read, to create entities.
    coordinator.async_add_listener(lambda: None)

    async def sent() -> set[str]:
        """Refresh the camera at its interval and return the methods it ran."""
        camera.calls.clear()
        await advance(hass, freezer, interval)
        return {call.method for call in camera.calls}

    methods = await sent()
    assert {
        catalog.DEVICE_INFO.method,
        catalog.LENS_MASK.method,
        catalog.STORAGE.method,
    } <= methods
    assert not methods & optional

    unsubscribe = coordinator.async_add_listener(lambda: None, catalog.LED)
    assert (await sent()) & optional == {catalog.LED.method}

    coordinator.async_add_listener(lambda: None, catalog.FIRMWARE_LATEST)
    assert (await sent()) & optional == {catalog.LED.method} | firmware

    unsubscribe()
    assert (await sent()) & optional == firmware


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize("platforms", [[]])
async def test_hub_reads_what_its_entities_show(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a SMART hub keeps its hourly reads for what uses them.

    With no entity listening, the hub is still read its siren settings,
    which its siren plays with, and its clock, which dates the trigger logs
    of its devices, but no longer its LED or its load. A read an entity
    starts listening to is sent once it is due.
    """
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]
    hub.async_add_listener(lambda: None)
    hourly = {
        catalog.SMART_ALARM_CONFIG.method,
        catalog.SMART_TIME.method,
        catalog.SMART_LED.method,
        catalog.SMART_DEVICE_LOAD.method,
    }
    assert hourly <= {call.method for call in fake_device.calls}

    async def sent() -> set[str]:
        """Let an hour pass and return the hourly methods the hub ran."""
        fake_device.calls.clear()
        await advance(hass, freezer, timedelta(hours=1))
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        return {call.method for call in fake_device.calls} & hourly

    assert await sent() == {
        catalog.SMART_ALARM_CONFIG.method,
        catalog.SMART_TIME.method,
    }

    hub.async_add_listener(lambda: None, catalog.SMART_LED)
    assert await sent() == {
        catalog.SMART_ALARM_CONFIG.method,
        catalog.SMART_TIME.method,
        catalog.SMART_LED.method,
    }


def test_reads_used_beyond_their_entities_are_shared() -> None:
    """Test that a read something else uses is read whatever listens.

    Every read a module of the Home Assistant layer names, other than as the
    read an entity description listens with, is shared, needed by the client
    itself, or one of the uses checked to serve only the entities of its own
    read or of the read it comes with. Every read shared has such a use, and
    every read that comes with another one is among the uses checked.
    """
    uses = {
        use
        for path in sorted(INTEGRATION.glob("*.py"))
        if path.name not in UNSCANNED_MODULES
        for use in _read_uses(path)
    }

    assert (
        sorted(
            (module, function or "", query.key)
            for module, function, query in uses
            if query not in SHARED_QUERIES | catalog.INTERNAL_QUERIES
            and (module, function, query) not in ENTITY_READS
        )
        == []
    )
    assert {query for *_, query in uses} >= SHARED_QUERIES
    assert uses >= ENTITY_READS
    assert frozenset[TapoKasaQuery]().union(*COMPANION_QUERIES.values()) <= {
        query for *_, query in ENTITY_READS
    }


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_lost_sessions_renewed_quietly(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    init_integration: TapoKasaConfigEntry,
    wire: KlapWire,
) -> None:
    """Test a hub that forgets its session every other refresh.

    Each refresh logs in at most once, the entities stay available, nothing
    is logged above the information level and the account is not asked for
    again.
    """
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]

    for cycle in range(10):
        if not cycle % 2:
            wire.expire()
        start = len(wire.exchanges)
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        assert wire.names()[start:].count(HANDSHAKE1) == (0 if cycle % 2 else 1)
        assert hub.last_update_success
        assert hub.failures == 0

    assert not _coordinator_logs(caplog, logging.WARNING)
    assert not flow_sources(hass)


@pytest.mark.parametrize("battery", [False, True])
async def test_unreachable_device_raises_issue(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    issue_registry: ir.IssueRegistry,
    init_integration: TapoKasaConfigEntry,
    camera_wire: PassthroughWire,
    fake_device: FakeDevice,
    battery: bool,
) -> None:
    """Test a device that does not answer at all for hours.

    A mains powered device raises a repair issue once it has not answered
    for two hours in a row, a refusal counting as an answer, and the issue
    is deleted when the device answers again. A battery powered device
    sleeps most of the time, which raises nothing.
    """
    runtime = init_integration.runtime_data
    runtime.device.info = replace(runtime.device.info, battery_powered=battery)
    issue_id = f"device_unreachable_{ENTRY_ID}"
    identity = fake_device.responses["getDeviceInfo"]
    camera_wire.fail(*[ClientConnectionError()] * 1000)

    await advance(hass, freezer)
    await advance(hass, freezer, timedelta(hours=1, minutes=59))
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    camera_wire._script.clear()
    fake_device.set("getDeviceInfo", [REFUSED, identity])
    await advance(hass, freezer)
    camera_wire.fail(*[ClientConnectionError()] * 1000)
    await advance(hass, freezer)
    await advance(hass, freezer, timedelta(hours=1, minutes=59))
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    await advance(hass, freezer, timedelta(minutes=1))
    issue = issue_registry.async_get_issue(DOMAIN, issue_id)
    if battery:
        assert issue is None
    else:
        assert issue.translation_key == "device_unreachable"
        assert issue.translation_placeholders == {"name": "Living room camera"}
        assert issue.severity is ir.IssueSeverity.WARNING

    camera_wire._script.clear()
    await advance(hass, freezer)
    assert runtime.coordinators[runtime.device.info.device_id].last_update_success
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize(
    ("fixture_name", "child_id", "name"),
    [
        (DEFAULT_FIXTURE, None, "Living room camera"),
        (HUB_FIXTURE, HUB_CAMERA_ID, "Garden camera"),
    ],
)
async def test_memory_card_issue(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    issue_registry: ir.IssueRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
    child_id: str | None,
    name: str,
) -> None:
    """Test the repair issue of a memory card that does not work.

    A card in a state that is not reported leaves the issue as it is, and
    neither a card that works nor a device without a card has one. Each of
    their states is one the client knows.
    """
    assert sorted(TapoKasaCardStatus) == sorted(SOUND_CARD_STATES)
    device, interval, issue_id = (
        (fake_device, UPDATE_INTERVAL, f"sd_card_{ENTRY_ID}")
        if child_id is None
        else (
            fake_device.children[child_id],
            BATTERY_UPDATE_INTERVAL,
            f"sd_card_{ENTRY_ID}_{child_id}",
        )
    )

    _card(device, "abnormal")
    await advance(hass, freezer, interval)
    issue = issue_registry.async_get_issue(DOMAIN, issue_id)
    assert issue.translation_key == "sd_card"
    assert issue.translation_placeholders == {"name": name}
    assert issue.severity is ir.IssueSeverity.WARNING

    _card(device, None)
    await advance(hass, freezer, interval)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    for status in SOUND_CARD_STATES:
        _card(device, status)
        await advance(hass, freezer, interval)
        assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

        _card(device, "abnormal")
        await advance(hass, freezer, interval)
        assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("by_hand", [False, True])
async def test_child_let_go_leaves_nothing_behind(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    by_hand: bool,
) -> None:
    """Test a camera of the hub let go while the entry runs.

    The entry lets it go after enough complete lists without it, or as the
    user removes it once the latest complete list missed it. Its repair
    issues leave with it, and its coordinator, shut down at that moment, is
    kept by nothing, not even by the entry, which shuts down each
    coordinator it still holds once as it unloads.
    """
    shutdowns: list[str] = []
    shut_down = TapoKasaCoordinator.async_shutdown

    async def _note_shutdown(coordinator: TapoKasaCoordinator) -> None:
        """Note the device a coordinator shut down stands for."""
        shutdowns.append(coordinator.identifier)
        await shut_down(coordinator)

    issue_id = f"sd_card_{HUB_CAMERA[1]}"
    with patch.object(TapoKasaCoordinator, "async_shutdown", _note_shutdown):
        await setup_integration(hass, mock_config_entry)
        coordinators = mock_config_entry.runtime_data.coordinators
        camera = ref(coordinators[HUB_CAMERA_ID])
        _card(fake_device.children[HUB_CAMERA_ID], "abnormal")
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
        assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

        _relist(fake_device, _without(HUB_CAMERA_ID))
        for _ in range(1 if by_hand else CHILD_REMOVAL_LISTS):
            await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        if by_hand:
            device_entry = device_registry.async_get_device_by_identifier(
                HUB_CAMERA, ENTRY_ID
            )
            assert await async_remove_config_entry_device(
                hass, mock_config_entry, device_entry
            )
            device_registry.async_remove_device(device_entry.id)
            await hass.async_block_till_done()

        assert HUB_CAMERA_ID not in coordinators
        assert issue_registry.async_get_issue(DOMAIN, issue_id) is None
        assert shutdowns == [HUB_CAMERA[1]]
        gc.collect()
        assert camera() is None

        assert await hass.config_entries.async_unload(ENTRY_ID)

    assert sorted(shutdowns) == sorted(
        [
            HUB_CAMERA[1],
            *(coordinator.identifier for coordinator in coordinators.values()),
        ]
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("removal", ["pruned", "by_hand", "unloaded"])
async def test_issues_leave_with_a_device_nothing_stands_for(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    removal: str,
) -> None:
    """Test the repair issues of a camera the hub stopped listing while its entry reloaded.

    Once the entry is set up again, no coordinator stands for the camera,
    so nothing reads its memory card any more: the issue the card raised
    before leaves with the registry device of the camera, whether the entry
    removes it after enough complete lists or the user removes it by hand,
    with the entry loaded or not.
    """
    issue_id = f"sd_card_{HUB_CAMERA[1]}"
    await setup_integration(hass, mock_config_entry)
    _card(fake_device.children[HUB_CAMERA_ID], "abnormal")
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    assert await hass.config_entries.async_unload(ENTRY_ID)
    _relist(fake_device, _without(HUB_CAMERA_ID))
    if removal != "unloaded":
        assert await hass.config_entries.async_setup(ENTRY_ID)
        await hass.async_block_till_done()
        assert HUB_CAMERA_ID not in mock_config_entry.runtime_data.coordinators
    device_entry = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    assert device_entry is not None
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    if removal == "pruned":
        for _ in range(CHILD_REMOVAL_LISTS):
            await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        assert device_registry.async_get(device_entry.id) is None
    else:
        assert await async_remove_config_entry_device(
            hass, mock_config_entry, device_entry
        )

    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("release", ["by_hand", "held"])
async def test_child_let_go_while_its_refresh_waits(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    issue_registry: ir.IssueRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
    release: str,
) -> None:
    """Test a camera of the hub let go while one of its refreshes waits for the answer.

    The user removes the camera once the hub no longer lists it, or the hub
    leaves it to a config entry of its own. The answer that comes afterwards
    still reports the unhealthy memory card, but the repair issue deleted as
    the camera left is not raised again, and the camera gets no registry
    device back.
    """
    runtime = init_integration.runtime_data
    camera = fake_device.children[HUB_CAMERA_ID]
    issue_id = f"sd_card_{HUB_CAMERA[1]}"
    _card(camera, "abnormal")
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None
    if release == "by_hand":
        _relist(fake_device, _without(HUB_CAMERA_ID))
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    gate = fake_device.gate(HUB_CAMERA_ID)
    refresh = hass.async_create_task(
        runtime.coordinators[HUB_CAMERA_ID].async_refresh()
    )
    await until_held(fake_device)

    if release == "by_hand":
        device_entry = device_registry.async_get_device_by_identifier(
            HUB_CAMERA, ENTRY_ID
        )
        assert await async_remove_config_entry_device(
            hass, init_integration, device_entry
        )
        device_registry.async_remove_device(device_entry.id)
    else:
        _camera_entry(camera).add_to_hass(hass)
        runtime.coordinators[runtime.device.info.device_id].async_follow_entries()
    assert HUB_CAMERA_ID not in runtime.coordinators
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    gate.set()
    await refresh
    await hass.async_block_till_done()

    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None
    assert device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID) is None


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_hub_running_out_of_time_keeps_readings(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    wire: KlapWire,
) -> None:
    """Test a hub read every few seconds whose refresh runs out of time once.

    Each attempt of the refresh waits for the whole time limit, so that it
    fails long after the interval of the hub. The hub and the devices paired
    with it stay available all the same, and the next refresh succeeds.
    """
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]
    notified: list[bool] = []
    climate = runtime.coordinators[CLIMATE_ID]
    climate.async_add_listener(lambda: notified.append(climate.online))

    def time_out(answer: bytes) -> bytes:
        """Let the time limit of the exchange pass, then fail it."""
        freezer.tick(timedelta(seconds=DEFAULT_TIMEOUT))
        raise TimeoutError

    wire.fail(REQUEST, *[time_out] * (DEFAULT_RETRIES + 1))
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert hub.failures == 1
    assert hub.last_update_success
    assert isinstance(hub.last_exception, TapoKasaTimeoutError)
    assert climate.online
    assert not notified

    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert hub.failures == 0
    assert hub.last_update_success
    assert climate.online
    assert not notified


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_devices_read_at_their_pace_while_hub_publishes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that what a hub publishes at each refresh leaves the reads of its devices alone.

    The hub lists every paired device with another signal strength at each
    of its refreshes, which each device publishes at once. The reads of the
    devices themselves still run once within their own interval, every
    device taking its turn for its slow reads in the same cycle.
    """
    listing = fake_device.responses["get_child_device_list"]
    polls = count()

    def changing(params: object) -> JsonObject:
        """Return the child list, every device with a new signal strength."""
        rssi = -40 - next(polls) % 20
        return listing | {
            catalog.CHILD_LIST_KEY: [
                entry | {"rssi": rssi} for entry in listing[catalog.CHILD_LIST_KEY]
            ]
        }

    fake_device.set("get_child_device_list", changing)
    children = fake_device.children.values()
    published: list[None] = []
    for coordinator in init_integration.runtime_data.coordinators.values():
        if coordinator.hub is not None:
            coordinator.async_add_listener(lambda: published.append(None))
    for child in children:
        child.calls.clear()

    for _ in range(
        (BATTERY_UPDATE_INTERVAL + timedelta(seconds=10)) // HUB_UPDATE_INTERVAL
    ):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert len(published) >= BATTERY_UPDATE_INTERVAL // HUB_UPDATE_INTERVAL
    assert sorted(call.method for child in children for call in child.calls) == (
        sorted(SLOW_READS * len(children))
    )


async def _advance_until_sent(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device: FakeDevice,
    method: str,
    sent: int,
) -> None:
    """Refresh at the interval of a battery powered device until it ran a method enough.

    Two devices whose reads are due together take their turns, so a read
    may wait for one more interval. The test fails when the method was not
    run that many times in time.
    """
    for _ in range(4):
        if len(device.requests(method)) >= sent:
            break
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert len(device.requests(method)) == sent


@pytest.mark.parametrize("fixture_name", [FULL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.SENSOR]])
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_usage_read_again_after_time_out(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the usage of a battery light switch whose first read runs out of time.

    Nothing is shown until the next read answers, which creates the usage
    sensors, and the read goes on at its interval afterwards.
    """
    porch = fake_device.children[PORCH_ID]
    usage = porch.responses[USAGE_READ]
    assert isinstance(usage, dict)
    later = {"time_usage": usage["time_usage"] | {"today": 7}}
    porch.set(USAGE_READ, [_never_answered, usage, later])
    coordinator = init_integration.runtime_data.coordinators[PORCH_ID]

    await _advance_until_sent(hass, freezer, porch, USAGE_READ, 1)
    assert coordinator.last_update_success
    assert all(hass.states.get(entity_id) is None for entity_id in USAGE_SENSORS)

    await _advance_until_sent(hass, freezer, porch, USAGE_READ, 2)
    assert tuple(hass.states.get(entity_id).state for entity_id in USAGE_SENSORS) == (
        tuple(
            str(usage["time_usage"][period]) for period in ("today", "past7", "past30")
        )
    )

    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert len(porch.requests(USAGE_READ)) == 3
    assert hass.states.get(USAGE_SENSORS[0]).state == "7"


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(_never_answered, id="time_out"),
        pytest.param(SMART_NO_SUCH_METHOD, id="unknown_method"),
    ],
)
async def test_relayed_read_failure_keeps_hub(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: TapoKasaConfigEntry,
    wire: KlapWire,
    fake_device: FakeDevice,
    answer: Callable[..., JsonObject] | int,
) -> None:
    """Test a read relayed to a paired device that fails.

    The device runs out of time, or does not have the method. Its read is
    held back, the device and its hub stay available with the values they
    had, the session of the hub is kept, the entry is not reloaded, and the
    next refresh of the hub comes on time.
    """
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]
    climate = runtime.coordinators[CLIMATE_ID]
    child = fake_device.children[CLIMATE_ID]
    child.set("get_latest_fw", answer)
    entry = climate.data.get(catalog.CHILD_ENTRY)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        for _ in range(4):
            handshakes = wire.names().count(HANDSHAKE1)
            await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
            if child.requests("get_latest_fw"):
                break
        polls = len(fake_device.requests("get_device_info"))
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    reload.assert_not_called()
    assert len(child.requests("get_latest_fw")) == 1
    assert wire.names().count(HANDSHAKE1) == handshakes
    assert len(fake_device.requests("get_device_info")) == polls + 1
    assert climate.device.backoff[catalog.SMART_LATEST_FW.key].failures == 1
    assert hub.last_update_success
    assert climate.last_update_success
    assert climate.online
    assert climate.data.get(catalog.CHILD_ENTRY) == entry


@pytest.mark.parametrize("fixture_name", [FULL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.SENSOR]])
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_reads_follow_enabled_entities_across_reloads(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    init_integration: TapoKasaConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a read whose every entity the user disables, then enables again.

    Once the entry reloaded without them, the read is sent once, to learn
    what the device answers, and no longer afterwards; once it reloaded with
    them again, the read is sent at each interval.
    """
    porch = fake_device.children[PORCH_ID]

    async def reload(disabled_by: er.RegistryEntryDisabler | None) -> int:
        """Set whether the usage sensors are disabled, reload, and return the reads so far."""
        for entity_id in USAGE_SENSORS:
            entity_registry.async_update_entity(entity_id, disabled_by=disabled_by)
        await hass.config_entries.async_reload(ENTRY_ID)
        await hass.async_block_till_done()
        return len(porch.requests(USAGE_READ))

    await _advance_until_sent(hass, freezer, porch, USAGE_READ, 1)
    assert hass.states.get(USAGE_SENSORS[0]) is not None

    sent = await reload(er.RegistryEntryDisabler.USER)
    await _advance_until_sent(hass, freezer, porch, USAGE_READ, sent + 1)
    for _ in range(3):
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert len(porch.requests(USAGE_READ)) == sent + 1
    assert hass.states.get(USAGE_SENSORS[0]) is None

    sent = await reload(None)
    await _advance_until_sent(hass, freezer, porch, USAGE_READ, sent + 1)
    for extra in range(1, 3):
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
        assert len(porch.requests(USAGE_READ)) == sent + 1 + extra
    assert hass.states.get(USAGE_SENSORS[0]) is not None


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
@pytest.mark.usefixtures("secret_hunt")
async def test_session_taken_by_another_client(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    init_integration: TapoKasaConfigEntry,
    wire: KlapWire,
    fake_device: FakeDevice,
) -> None:
    """Test a hub whose session another client takes at every refresh, then no longer.

    The session is lost during a write one refresh and during the scheduled
    read of the hub the next one. The read that meets the lost session is
    sent again once, on a new session; the write runs once. Each refresh
    logs in once, and the client logs at debug level one line for the lost
    session and one for the new one, and nothing once the session holds.
    The entities stay available, nothing is logged at the information level
    or above and the account is not asked for again.
    """
    runtime = init_integration.runtime_data
    hub = runtime.coordinators[runtime.device.info.device_id]

    for cycle in range(12):
        start, records = len(wire.exchanges), len(caplog.records)
        polls = len(fake_device.requests("get_device_info"))
        lost = cycle < 10
        if lost and not cycle % 2:
            writes = len(fake_device.writes())
            wire.fail(REQUEST, HTTPStatus.FORBIDDEN)
            await hass.services.async_call(
                SWITCH_DOMAIN,
                SERVICE_TURN_OFF if cycle % 4 else SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: AUTO_UPDATE_SWITCH},
                blocking=True,
            )
            assert [
                (exchange.name, exchange.status)
                for exchange in wire.exchanges[start : start + 2]
            ] == [(REQUEST, HTTPStatus.FORBIDDEN), (HANDSHAKE1, HTTPStatus.OK)]
            assert len(fake_device.writes()) == writes + 1
        elif lost:
            wire.fail(REQUEST, HTTPStatus.FORBIDDEN)
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        if lost and cycle % 2:
            assert [
                (exchange.name, exchange.status)
                for exchange in wire.exchanges[start : start + 4]
            ] == [
                (REQUEST, HTTPStatus.FORBIDDEN),
                (HANDSHAKE1, HTTPStatus.OK),
                (HANDSHAKE2, HTTPStatus.OK),
                (REQUEST, HTTPStatus.OK),
            ]
        if not lost or cycle % 2:
            assert len(fake_device.requests("get_device_info")) == polls + 1
        assert [exchange.status for exchange in wire.exchanges[start:]].count(
            HTTPStatus.FORBIDDEN
        ) == int(lost)
        assert wire.names()[start:].count(HANDSHAKE1) == int(lost)
        assert _session_lines(caplog, records) == (["lost", "opened"] if lost else [])
        assert hub.last_update_success
        assert hub.failures == 0

    assert hass.states.get(AUTO_UPDATE_SWITCH).state != STATE_UNAVAILABLE
    assert not _package_logs(caplog, logging.INFO)
    assert not flow_sources(hass)


async def test_outage_starts_over_after_silence(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test the outage of a device that nothing tried for a while.

    Failures to reach the device more than the delay of the repair issue
    apart tell nothing about the time between them, so the outage starts
    over. A refusal ends the outage and leaves the issue, which a success
    deletes.
    """
    mock_config_entry.add_to_hass(hass)
    issue_id = f"device_unreachable_{ENTRY_ID}"

    def fail(err: TapoKasaError | None = TapoKasaConnectionError()) -> None:
        """Report what reaching the device gave."""
        async_follow_reachability(hass, mock_config_entry, err)

    fail()
    freezer.tick(timedelta(hours=2, seconds=1))
    fail()
    freezer.tick(timedelta(hours=1))
    fail()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    freezer.tick(timedelta(hours=1))
    fail()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    fail(TapoKasaDeviceError(code=REFUSED))
    freezer.tick(timedelta(hours=1, minutes=59))
    fail()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    fail(None)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


# Config entry of the integration that sets up on its own the camera paired
# with the hub of the camera family, which it reaches directly at an address
# no fixture holds, so that the hunt for identifiers in the log leaves it
# alone, and a MAC address no hub reports.
CAMERA_ENTRY_ID: Final = "01KTAPOKASATESTENTRY000002"
CAMERA_HOST: Final = "192.0.2.43"
UNREPORTED_MAC: Final = "02:00:00:00:99:43"


def _camera_connection(camera: FakeDevice) -> tuple[str, str]:
    """Return the connection by which a camera paired with the hub is registered."""
    return dr.CONNECTION_NETWORK_MAC, dr.format_mac(camera.identity["mac"])


def _camera_entry(
    camera: FakeDevice, mac: str | None = None, device_id: str | None = None
) -> MockConfigEntry:
    """Return the config entry of a camera paired with the hub, set up on its own.

    The entry reaches the camera directly and keeps what the config flow
    stores of it: the MAC address the camera reports, in another form,
    unless another address is given, and the kind and the identifier the
    camera reports at login, unless another identifier is given. An entry
    given an identifier knows the camera by an address no hub reports
    unless another one is given, so that the identifier alone tells the
    camera.
    """
    return MockConfigEntry(
        domain=DOMAIN,
        entry_id=CAMERA_ENTRY_ID,
        unique_id=(
            mac
            if mac is not None
            else UNREPORTED_MAC
            if device_id is not None
            else _camera_connection(camera)[1]
        ),
        title=camera.identity["device_alias"],
        data=entry_data(
            camera,
            TapoKasaEncryption.PASSTHROUGH,
            **{CONF_HOST: CAMERA_HOST},
            **({} if device_id is None else {CONF_DEVICE_ID: device_id}),
        ),
    )


@pytest.fixture(name="kept_id", params=[False, True], ids=["mac", "device_id"])
def kept_id_fixture(
    request: pytest.FixtureRequest, fake_device: FakeDevice
) -> str | None:
    """Return the identifier the entry of the camera is given, if it holds the camera by it alone.

    The entry holds the camera either as the config flow creates it, by the
    MAC address and the identifier the camera reports, both of which the
    hub lists the camera with, or by the identifier alone, which the hub
    lists the camera under with the MAC address of the hub itself, as some
    camera hub firmware does, so that the identifier is the only match.
    """
    if not request.param:
        return None
    _listed_with_the_hub_mac(fake_device)
    return fake_device.children[HUB_CAMERA_ID].device_id


def _camera_wire(
    aioclient_mock: AiohttpClientMocker, wires: list[object], camera: FakeDevice
) -> PassthroughWire:
    """Let the entry of the camera reach it directly, at its own address."""
    wire = PassthroughWire(aioclient_mock, camera, host=CAMERA_HOST)
    wires.append(wire)
    return wire


def _relayed(hub: FakeDevice, device_id: str) -> int:
    """Return how many requests the hub relayed to one of its children."""
    return sum(f'"{device_id}"' in dumps(request) for request in hub.relays())


async def _set_up_camera_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    camera: FakeDevice,
    device_id: str | None = None,
) -> dr.DeviceEntry:
    """Set up a camera paired with the hub in a config entry of its own.

    The entry keeps the identifier given, or else the one the camera
    reports. Return the registry device of the camera in that entry.
    """
    _camera_wire(aioclient_mock, wires, camera)
    await setup_integration(hass, _camera_entry(camera, device_id=device_id))
    entry = hass.config_entries.async_get_entry(CAMERA_ENTRY_ID)
    assert entry is not None
    assert entry.state is ConfigEntryState.LOADED
    device_entry = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, CAMERA_ENTRY_ID), CAMERA_ENTRY_ID
    )
    assert device_entry is not None
    return device_entry


def _holders(
    device_registry: dr.DeviceRegistry, connection: tuple[str, str]
) -> dict[str, dr.DeviceEntry]:
    """Return the registry devices known by a connection, by config entry."""
    return {
        device_entry.config_entry_id: device_entry
        for device_entry in device_registry.async_get_devices(connections={connection})
    }


def _entry_entities(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, entry_id: str
) -> dict[str, tuple[er.RegistryEntry, str | None]]:
    """Return the registered entities of a config entry, with their states."""
    return {
        entity.entity_id: (
            entity,
            None
            if (state := hass.states.get(entity.entity_id)) is None
            else state.state,
        )
        for entity in er.async_entries_for_config_entry(entity_registry, entry_id)
    }


def _available(hass: HomeAssistant, entity_ids: set[str]) -> bool:
    """Tell whether entities show states, none of them unavailable.

    The entities disabled by default have no state.
    """
    states = {
        None if (state := hass.states.get(entity_id)) is None else state.state
        for entity_id in entity_ids
    }
    return STATE_ON in states and STATE_UNAVAILABLE not in states


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("unpaired", [False, True], ids=["unlisted", "unpaired"])
@pytest.mark.parametrize("shared", [True, False], ids=["shared", "alone"])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_the_hub_drops_stays_in_its_own_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    unpaired: bool,
    shared: bool,
    kept_id: str | None,
) -> None:
    """Test a camera the hub drops, whether another entry sets it up on its own.

    Without another entry, the hub entry gives the camera a device, linked
    to the hub, which leaves with its entities once the hub lets the camera
    go, after enough complete lists without it or at the first one after it
    unpaired the camera. The device is known by the MAC address the hub
    lists the camera with, and by none when it is the address of the hub.
    Another entry that sets the camera up on its own holds it: the hub
    entry never registers it, and the device and the entities of the other
    entry stay as they were, available, whatever the hub lists, without
    any warning of the registry.
    """
    camera = fake_device.children[HUB_CAMERA_ID]
    connection = _camera_connection(camera)
    other = (
        await _set_up_camera_entry(hass, aioclient_mock, wires, camera, kept_id)
        if shared
        else None
    )
    others = _entry_entities(hass, entity_registry, CAMERA_ENTRY_ID)
    assert _available(hass, set(others)) is shared
    await setup_integration(hass, mock_config_entry)
    runtime = mock_config_entry.runtime_data
    hub_entry = device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID)
    camera_entry = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    assert hub_entry is not None
    assert (HUB_CAMERA_ID in runtime.coordinators) is not shared
    if shared:
        assert camera_entry is None
        assert _holders(device_registry, connection) == {CAMERA_ENTRY_ID: other}
        hub_entities = []
    else:
        assert camera_entry is not None
        assert (camera_entry.connections, camera_entry.via_device_id) == (
            {connection} if kept_id is None else set(),
            hub_entry.id,
        )
        assert _holders(device_registry, connection) == (
            {ENTRY_ID: camera_entry} if kept_id is None else {}
        )
        hub_entities = er.async_entries_for_device(
            entity_registry, camera_entry.id, include_disabled_entities=True
        )
        assert hub_entities
        assert {entity.config_entry_id for entity in hub_entities} == {ENTRY_ID}

    if unpaired:
        fake_device.set("removeChildDeviceList", 0)
        await runtime.device.async_remove_child(HUB_CAMERA_ID)
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    else:
        _relist(fake_device, _without(HUB_CAMERA_ID))
        for _ in range(CHILD_REMOVAL_LISTS):
            assert (
                camera_entry is None
                or device_registry.async_get(camera_entry.id) == camera_entry
            )
            await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert HUB_CAMERA_ID not in runtime.coordinators
    assert HUB_CAMERA_ID not in {
        child.info.device_id for child in runtime.device.children
    }
    assert device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID) is None
    assert device_registry.async_get_device_by_connection(connection, ENTRY_ID) is None
    assert not [
        entity.entity_id
        for entity in hub_entities
        if entity_registry.async_get(entity.entity_id) is not None
        or hass.states.get(entity.entity_id) is not None
    ]
    assert _holders(device_registry, connection) == (
        {} if other is None else {CAMERA_ENTRY_ID: other}
    )
    assert _entry_entities(hass, entity_registry, CAMERA_ENTRY_ID) == others
    assert device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("shared", [True, False], ids=["shared", "alone"])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_pruned_from_the_hub_stays_in_its_own_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    shared: bool,
) -> None:
    """Test a camera the hub forgot while Home Assistant was stopped.

    The hub entry still holds the device of the camera, known by its MAC
    address, with an entity. Without another entry, the device leaves with
    its entity once enough complete lists missed the camera. Another entry
    that sets the camera up on its own, with a device known by the same
    address, holds it: the device of the hub entry leaves with its entity
    at the setup of the hub entry, without waiting for any list, and the
    device and the entities of the other entry stay as they were.
    """
    camera = fake_device.children[HUB_CAMERA_ID]
    connection = _camera_connection(camera)
    fake_device._unpair(HUB_CAMERA_ID)
    other = (
        await _set_up_camera_entry(hass, aioclient_mock, wires, camera)
        if shared
        else None
    )
    others = _entry_entities(hass, entity_registry, CAMERA_ENTRY_ID)
    mock_config_entry.add_to_hass(hass)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={HUB_CAMERA}, connections={connection}
    )
    led = entity_registry.async_get_or_create(
        SWITCH_DOMAIN,
        DOMAIN,
        f"{ENTRY_ID}_{HUB_CAMERA_ID}_led",
        config_entry=mock_config_entry,
        device_id=former.id,
    )
    assert _holders(device_registry, connection) == {ENTRY_ID: former} | (
        {} if other is None else {CAMERA_ENTRY_ID: other}
    )

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    for _ in range(CHILD_REMOVAL_LISTS - 1):
        assert (device_registry.async_get(former.id) is None) is shared
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert device_registry.async_get(former.id) is None
    assert entity_registry.async_get(led.entity_id) is None
    assert _holders(device_registry, connection) == (
        {} if other is None else {CAMERA_ENTRY_ID: other}
    )
    assert _entry_entities(hass, entity_registry, CAMERA_ENTRY_ID) == others


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_held_by_its_own_entry_left_alone_by_the_hub(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    kept_id: str | None,
) -> None:
    """Test that the hub sends nothing to a camera another entry sets up on its own.

    The other entry reaches the camera directly, here a copy that keeps its
    former identity. The camera the hub relays to never runs a request,
    whatever its identity becomes and however long the hub runs, and the
    device of the other entry, never linked to the hub, follows the
    identity its own entry reads.
    """
    other = await _set_up_camera_entry(
        hass,
        aioclient_mock,
        wires,
        FakeDevice.load(HUB_FIXTURE).children[HUB_CAMERA_ID],
        kept_id,
    )
    await setup_integration(hass, mock_config_entry)
    child = fake_device.children[HUB_CAMERA_ID]
    child.set("getDeviceInfo", _renamed(child, "Porch camera", "1.3.0"))

    for _ in range(ROUNDS):
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)

    assert child.calls == []
    assert _relayed(fake_device, HUB_CAMERA_ID) == 0
    assert fake_device.relays()
    assert HUB_CAMERA_ID not in mock_config_entry.runtime_data.coordinators
    assert device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID) is None
    assert device_registry.async_get(other.id) == other
    assert other.via_device_id is None


def _camera_entities(
    entity_registry: er.EntityRegistry, device_entry: dr.DeviceEntry
) -> dict[str, er.RegistryEntry]:
    """Return the registry entries of the entities of a registry device, by unique id."""
    return {
        entity.unique_id: entity
        for entity in er.async_entries_for_device(
            entity_registry, device_entry.id, include_disabled_entities=True
        )
    }


def _kept(entity: er.RegistryEntry) -> tuple[object, ...]:
    """Return what the registry keeps of an entity it gives back."""
    return entity.id, entity.name, entity.disabled_by, entity.config_entry_id


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("first", [ENTRY_ID, CAMERA_ENTRY_ID], ids=["hub", "camera"])
@pytest.mark.parametrize("stale", [False, True], ids=["clean", "stale"])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_held_by_its_own_entry_from_the_start(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    first: str,
    stale: bool,
    kept_id: str | None,
) -> None:
    """Test a camera that has an entry of its own when Home Assistant starts.

    Both entries are set up together, in either order. The hub entry never
    registers the camera nor relays to it, and keeps listing it. A device
    of the camera that the hub entry registered before, with its entity,
    leaves at the setup of the hub entry, without waiting for any list. The
    entry of the camera keeps its own device, with its entities, available.
    """
    camera = fake_device.children[HUB_CAMERA_ID]
    _camera_wire(aioclient_mock, wires, camera)
    camera_entry = _camera_entry(camera, device_id=kept_id)
    for entry in (
        (mock_config_entry, camera_entry)
        if first == ENTRY_ID
        else (camera_entry, mock_config_entry)
    ):
        entry.add_to_hass(hass)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID,
        identifiers={HUB_CAMERA},
        connections={_camera_connection(camera)},
    )
    led = entity_registry.async_get_or_create(
        SWITCH_DOMAIN,
        DOMAIN,
        f"{ENTRY_ID}_{HUB_CAMERA_ID}_led",
        config_entry=mock_config_entry,
        device_id=former.id,
    )
    if not stale:
        device_registry.async_remove_device(former.id)

    await hass.config_entries.async_setup(first)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert camera_entry.state is ConfigEntryState.LOADED
    runtime = mock_config_entry.runtime_data
    assert [*runtime.coordinators] == [runtime.device.info.device_id, HUB_SENSOR_ID]
    assert HUB_CAMERA_ID in {child.info.device_id for child in runtime.device.children}
    assert device_registry.async_get(former.id) is None
    assert device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID) is None
    assert entity_registry.async_get(led.entity_id) is None
    own = device_registry.async_get_device_by_identifier(
        (DOMAIN, CAMERA_ENTRY_ID), CAMERA_ENTRY_ID
    )
    assert own is not None
    others = _entry_entities(hass, entity_registry, CAMERA_ENTRY_ID)
    assert _available(hass, set(others))
    for _ in range(ROUNDS):
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert _relayed(fake_device, HUB_CAMERA_ID) == 0
    assert HUB_CAMERA_ID not in runtime.coordinators
    assert _entry_entities(hass, entity_registry, CAMERA_ENTRY_ID).keys() == (
        others.keys()
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_handed_over_to_an_entry_added_then_removed(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    kept_id: str | None,
) -> None:
    """Test a camera the hub relays for until an entry of its own comes, then goes.

    The entry added for the camera holds it at once, without a reload of
    the hub entry: the hub entry removes the device of the camera, with its
    entities, stops relaying to it and keeps listing it, while the hub and
    the sensor keep their devices and coordinators. Once that entry is
    removed, the hub entry registers the camera again under its former
    identifiers: the registries give back its device, with the name the
    user gave it and the MAC address the camera reports through the hub,
    and its entities, with their entity ids and settings, and the hub
    relays to it again.
    """
    camera = fake_device.children[HUB_CAMERA_ID]
    await setup_integration(hass, mock_config_entry)
    runtime = mock_config_entry.runtime_data
    root, sensor = (
        runtime.coordinators[device_id]
        for device_id in (runtime.device.info.device_id, HUB_SENSOR_ID)
    )
    hub_entry = device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID)
    camera_entry = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    device_registry.async_update_device(camera_entry.id, name_by_user="Front lawn")
    entities = _camera_entities(entity_registry, camera_entry)
    renamed = next(iter(entities.values()))
    entity_registry.async_update_entity(renamed.entity_id, name="Lawn light")
    entities = _camera_entities(entity_registry, camera_entry)
    entity_ids = {unique_id: entity.entity_id for unique_id, entity in entities.items()}
    assert _available(hass, set(entity_ids.values()))
    _camera_wire(aioclient_mock, wires, camera)

    await hass.config_entries.async_add(_camera_entry(camera, device_id=kept_id))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.config_entries.async_get_entry(CAMERA_ENTRY_ID).state is (
        ConfigEntryState.LOADED
    )
    assert [*runtime.coordinators.values()] == [root, sensor]
    assert HUB_CAMERA_ID in {child.info.device_id for child in runtime.device.children}
    assert device_registry.async_get(camera_entry.id) is None
    assert device_registry.async_get(hub_entry.id) == hub_entry
    assert not [
        unique_id
        for unique_id in entities
        if entity_registry.async_get_entity_id(SWITCH_DOMAIN, DOMAIN, unique_id)
    ]
    assert "Leaving Garden camera to its own entry" in caplog.text
    relayed = _relayed(fake_device, HUB_CAMERA_ID)
    for _ in range(ROUNDS):
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    assert _relayed(fake_device, HUB_CAMERA_ID) == relayed
    assert sensor.last_update_success

    await hass.config_entries.async_remove(CAMERA_ENTRY_ID)
    await hass.async_block_till_done(wait_background_tasks=True)

    back = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    assert back is not None
    assert (back.id, back.name_by_user, back.via_device_id, back.connections) == (
        camera_entry.id,
        "Front lawn",
        hub_entry.id,
        {_camera_connection(camera)},
    )
    returned = _camera_entities(entity_registry, back)
    assert {
        unique_id: entity.entity_id for unique_id, entity in returned.items()
    } == entity_ids
    assert {unique_id: _kept(entity) for unique_id, entity in returned.items()} == {
        unique_id: _kept(entity) for unique_id, entity in entities.items()
    }
    assert runtime.coordinators[HUB_CAMERA_ID].hub is root
    assert _relayed(fake_device, HUB_CAMERA_ID) > relayed
    assert _available(hass, set(entity_ids.values()))


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_held_by_its_own_entry_unless_disabled(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    kept_id: str | None,
) -> None:
    """Test the hub following the entry of its camera through every state.

    The entry holds the camera while its setup fails, once it is set up and
    once it is unloaded: the hub entry has no device for the camera and
    relays nothing to it. Disabled, whether its setup failed or not, the
    entry holds nothing, and the hub entry registers the camera again,
    under the same registry device and registry entries of its entities,
    and relays to it; enabled again, the entry holds it once more. The
    entities the disabled entry keeps keep their entity ids, which the
    entities the hub entry gets back may take new ones beside.
    """
    camera = fake_device.children[HUB_CAMERA_ID]
    await setup_integration(hass, mock_config_entry)
    runtime = mock_config_entry.runtime_data
    camera_entry = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    entities = {
        unique_id: _kept(entity)
        for unique_id, entity in _camera_entities(entity_registry, camera_entry).items()
    }
    wire = _camera_wire(aioclient_mock, wires, camera)
    wire.fail_login(*[ClientConnectionError()] * 1000)
    entry = _camera_entry(camera, device_id=kept_id)

    async def check(state: ConfigEntryState, *, held: bool) -> None:
        """Check the state of the entry of the camera and what the hub does.

        The hub follows the entry before its next refresh, then relays to
        the camera at its refreshes unless the entry holds it.
        """
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.state is state
        assert (HUB_CAMERA_ID in runtime.coordinators) is not held
        device_entry = device_registry.async_get_device_by_identifier(
            HUB_CAMERA, ENTRY_ID
        )
        relayed = _relayed(fake_device, HUB_CAMERA_ID)
        await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
        assert (_relayed(fake_device, HUB_CAMERA_ID) == relayed) is held
        if held:
            assert device_entry is None
            return
        assert device_entry is not None
        assert device_entry.id == camera_entry.id
        assert {
            unique_id: _kept(entity)
            for unique_id, entity in _camera_entities(
                entity_registry, device_entry
            ).items()
        } == entities

    await hass.config_entries.async_add(entry)
    await check(ConfigEntryState.SETUP_RETRY, held=True)
    await hass.config_entries.async_set_disabled_by(
        CAMERA_ENTRY_ID, ConfigEntryDisabler.USER
    )
    await check(ConfigEntryState.NOT_LOADED, held=False)
    await hass.config_entries.async_set_disabled_by(CAMERA_ENTRY_ID, None)
    await check(ConfigEntryState.SETUP_RETRY, held=True)
    wire._login_script.clear()
    await hass.config_entries.async_reload(CAMERA_ENTRY_ID)
    await check(ConfigEntryState.LOADED, held=True)
    await hass.config_entries.async_unload(CAMERA_ENTRY_ID)
    await check(ConfigEntryState.NOT_LOADED, held=True)
    await hass.config_entries.async_setup(CAMERA_ENTRY_ID)
    await check(ConfigEntryState.LOADED, held=True)
    await hass.config_entries.async_set_disabled_by(
        CAMERA_ENTRY_ID, ConfigEntryDisabler.USER
    )
    await check(ConfigEntryState.NOT_LOADED, held=False)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize(
    "kind", ["unlisted", "ignored", "disabled"], ids=["unlisted", "ignored", "disabled"]
)
@pytest.mark.usefixtures("log_hunt")
async def test_entry_that_holds_nothing_the_hub_lists(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    kind: str,
    kept_id: str | None,
) -> None:
    """Test an entry added that holds no device of the hub.

    An entry for a device the hub does not list, by its MAC address or by
    its identifier, an ignored entry and a disabled one for the camera
    change nothing: the hub entry keeps its coordinators, registry devices
    and entities, and the platforms are told nothing.
    """
    camera = fake_device.children[HUB_CAMERA_ID]
    await setup_integration(hass, mock_config_entry)
    runtime = mock_config_entry.runtime_data
    coordinators = dict(runtime.coordinators)
    devices = dr.async_entries_for_config_entry(device_registry, ENTRY_ID)
    entities = er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
    told: list[None] = []
    async_dispatcher_connect(
        hass, SIGNAL_NEW_DEVICE.format(ENTRY_ID), lambda: told.append(None)
    )
    _camera_wire(aioclient_mock, wires, camera).fail_login(
        *[ClientConnectionError()] * 1000
    )
    entry = (
        _camera_entry(camera, "02:00:00:00:99:99", UNLISTED_ID)
        if kind == "unlisted"
        else _camera_entry(camera, device_id=kept_id)
    )
    if kind == "ignored":
        entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id=CAMERA_ENTRY_ID,
            unique_id=entry.unique_id,
            source=SOURCE_IGNORE,
            data={
                key: value for key, value in entry.data.items() if key == CONF_DEVICE_ID
            },
        )
    elif kind == "disabled":
        entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id=CAMERA_ENTRY_ID,
            unique_id=entry.unique_id,
            data=dict(entry.data),
            disabled_by=ConfigEntryDisabler.USER,
        )

    await hass.config_entries.async_add(entry)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert runtime.coordinators == coordinators
    assert dr.async_entries_for_config_entry(device_registry, ENTRY_ID) == devices
    assert er.async_entries_for_config_entry(entity_registry, ENTRY_ID) == entities
    assert not told


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_held_once_its_entry_keeps_its_identifier(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test an entry of the camera that gets the identifier of its device, then another one.

    The hub lists the camera with the MAC address of the hub itself, and
    the entry of the camera knows it by an address and an identifier no
    hub reports: the entry holds nothing until its data gets the identifier
    the camera reports, as the login of a flow stores it. It then holds the
    camera, without a reload of the hub entry, which lets the camera go
    with its device. Once the data name a device the hub does not list,
    the hub entry registers the camera again, under the same registry
    device and registry entries of its entities.
    """
    _listed_with_the_hub_mac(fake_device)
    camera = fake_device.children[HUB_CAMERA_ID]
    await setup_integration(hass, mock_config_entry)
    runtime = mock_config_entry.runtime_data
    coordinators = dict(runtime.coordinators)
    camera_entry = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    assert camera_entry is not None
    entities = {
        unique_id: _kept(entity)
        for unique_id, entity in _camera_entities(entity_registry, camera_entry).items()
    }
    assert entities
    _camera_wire(aioclient_mock, wires, camera).fail_login(
        *[ClientConnectionError()] * 1000
    )
    entry = _camera_entry(camera, UNREPORTED_MAC, UNLISTED_ID)
    await hass.config_entries.async_add(entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert runtime.coordinators == coordinators

    hass.config_entries.async_update_entry(
        entry, data=entry.data | {CONF_DEVICE_ID: camera.device_id}
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    assert mock_config_entry.runtime_data is runtime
    assert runtime.coordinators == {
        device_id: coordinator
        for device_id, coordinator in coordinators.items()
        if device_id != HUB_CAMERA_ID
    }
    assert device_registry.async_get(camera_entry.id) is None

    hass.config_entries.async_update_entry(
        entry, data=entry.data | {CONF_DEVICE_ID: UNLISTED_ID}
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    back = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    assert back is not None
    assert back.id == camera_entry.id
    assert {
        unique_id: _kept(entity)
        for unique_id, entity in _camera_entities(entity_registry, back).items()
    } == entities
    assert HUB_CAMERA_ID in runtime.coordinators
    assert mock_config_entry.runtime_data is runtime


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR]])
@pytest.mark.parametrize("by_id", [False, True], ids=["mac", "device_id"])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_listed_apart_held_by_its_own_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    by_id: bool,
) -> None:
    """Test a camera the hub lists apart that an entry of its own holds.

    The entry holds the camera by its MAC address, or by its identifier
    while the hub lists it with the MAC address of the hub itself. The hub
    entry lets the camera go, with its device and entities, while the other
    camera listed apart stays, and the hub keeps its record of the camera
    in its list.
    """
    if by_id:
        _listed_apart_with_the_hub_mac(fake_device)
    await setup_integration(hass, mock_config_entry)
    runtime = mock_config_entry.runtime_data
    garden = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{ENTRY_ID}_{GARDEN_APART}"), ENTRY_ID
    )
    assert garden is not None
    gone = _camera_entities(entity_registry, garden)
    assert gone
    camera = FakeDevice.load(HUB_FIXTURE).children[HUB_CAMERA_ID]
    _camera_wire(aioclient_mock, wires, camera).fail_login(
        *[ClientConnectionError()] * 1000
    )

    await hass.config_entries.async_add(
        _camera_entry(camera, device_id=GARDEN_APART)
        if by_id
        else _camera_entry(camera, "02:00:00:00:c2:60")
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    assert [*runtime.coordinators] == [runtime.device.info.device_id, PORCH_APART]
    assert device_registry.async_get(garden.id) is None
    assert not [
        unique_id
        for unique_id in gone
        if entity_registry.async_get_entity_id(
            Platform.BINARY_SENSOR, DOMAIN, unique_id
        )
    ]
    assert [
        (
            child.info.device_id,
            child.general,
            runtime.coordinators[runtime.device.info.device_id].held(child),
        )
        for child in runtime.device.children
    ] == [(GARDEN_APART, True, True), (PORCH_APART, True, False)]
    assert device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{ENTRY_ID}_{PORCH_APART}"), ENTRY_ID
    )


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR]])
@pytest.mark.parametrize("by_id", [False, True], ids=["mac", "device_id"])
@pytest.mark.parametrize("refused", [True, False], ids=["refused", "held_back"])
@pytest.mark.usefixtures("log_hunt")
async def test_unlisted_camera_listed_apart_held_by_its_own_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    by_id: bool,
    refused: bool,
) -> None:
    """Test a recorded camera listed apart that an entry of its own holds while the hub does not list it.

    The hub entry set up again finds the list of these cameras refused for
    good, or held back after its reads ran out of time since the setup, so
    that the cameras it listed before are known by their registry devices
    and the record of the entry alone. The camera that an entry of its own
    then holds, by its MAC address or by its identifier, loses its device
    and entities through the hub, and leaves the record at the next
    refresh, while the other camera keeps them.
    """
    if by_id:
        _listed_apart_with_the_hub_mac(fake_device)
    await setup_integration(hass, mock_config_entry)
    garden, porch = (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{ENTRY_ID}_{device_id}"), ENTRY_ID
        )
        for device_id in (GARDEN_APART, PORCH_APART)
    )
    assert garden is not None
    assert porch is not None
    gone, kept = (
        _camera_entities(entity_registry, garden),
        _camera_entities(entity_registry, porch),
    )
    assert gone
    assert await hass.config_entries.async_unload(ENTRY_ID)
    fake_device.set(
        catalog.GENERAL_CAMERAS.method,
        NO_SUCH_METHOD if refused else _never_answered,
    )
    assert await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    runtime = mock_config_entry.runtime_data
    assert runtime.device.general_refused is refused
    assert [*runtime.coordinators] == [runtime.device.info.device_id]
    camera = FakeDevice.load(HUB_FIXTURE).children[HUB_CAMERA_ID]
    _camera_wire(aioclient_mock, wires, camera).fail_login(
        *[ClientConnectionError()] * 1000
    )

    await hass.config_entries.async_add(
        _camera_entry(camera, device_id=GARDEN_APART)
        if by_id
        else _camera_entry(camera, "02:00:00:00:c2:60")
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    assert device_registry.async_get(garden.id) is None
    assert not [
        unique_id
        for unique_id in gone
        if entity_registry.async_get_entity_id(
            Platform.BINARY_SENSOR, DOMAIN, unique_id
        )
    ]
    assert device_registry.async_get(porch.id) is not None
    assert _camera_entities(entity_registry, porch).keys() == kept.keys()

    await advance(hass, freezer)

    assert hass_storage[RECORD]["data"] == [f"{ENTRY_ID}_{PORCH_APART}"]
    assert device_registry.async_get(porch.id) is not None


@pytest.mark.parametrize("fixture_name", ["hub_h200_empty"])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR]])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_listed_apart_given_back_is_recorded_at_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the record follows a camera listed apart as entries of its own take it and give it back.

    The hub reads its child list in full and lists a camera apart. An entry of
    its own that holds the camera takes its device away from the hub entry and
    out of the record at once, and a refresh of the hub follows. Once that
    entry is removed, the hub gives the camera its device and entities back,
    and names it in the record again at once, before any refresh of the hub:
    set up again with its reads of the cameras listed apart running out of
    time, so that the camera has no coordinator, the hub entry spares its
    device as it prunes the registry devices its complete child lists miss,
    among which the device of a camera an earlier setup left goes.
    """
    _list_apart(
        fake_device, next(general_entries(FakeDevice.load(GENERAL_HUB).responses))
    )
    await setup_integration(hass, mock_config_entry)
    runtime = mock_config_entry.runtime_data
    identifier = f"{ENTRY_ID}_{GARDEN_APART}"
    assert hass_storage[RECORD]["data"] == [identifier]
    camera = FakeDevice.load(HUB_FIXTURE).children[HUB_CAMERA_ID]
    _camera_wire(aioclient_mock, wires, camera).fail_login(
        *[ClientConnectionError()] * 1000
    )

    await hass.config_entries.async_add(
        _camera_entry(camera, "02:00:00:00:c2:60", UNLISTED_ID)
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    assert (
        device_registry.async_get_device_by_identifier((DOMAIN, identifier), ENTRY_ID)
        is None
    )
    assert hass_storage[RECORD]["data"] == []
    await advance(hass, freezer)
    assert hass_storage[RECORD]["data"] == []

    assert await hass.config_entries.async_remove(CAMERA_ENTRY_ID)
    await hass.async_block_till_done(wait_background_tasks=True)

    garden = device_registry.async_get_device_by_identifier(
        (DOMAIN, identifier), ENTRY_ID
    )
    assert garden is not None
    assert GARDEN_APART in runtime.coordinators
    assert hass_storage[RECORD]["data"] == [identifier]
    entities = _camera_entities(entity_registry, garden)
    assert entities

    assert await hass.config_entries.async_unload(ENTRY_ID)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID, identifiers={(DOMAIN, f"{ENTRY_ID}_former")}
    )
    fake_device.set(catalog.GENERAL_CAMERAS.method, _never_answered)
    assert await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    runtime = mock_config_entry.runtime_data
    assert [*runtime.coordinators] == [runtime.device.info.device_id]
    for _ in range(CHILD_REMOVAL_LISTS):
        await advance(hass, freezer)

    assert catalog.GENERAL_CAMERAS.key in runtime.device.backoff
    assert device_registry.async_get(former.id) is None
    assert device_registry.async_get(garden.id) is not None
    assert _camera_entities(entity_registry, garden).keys() == entities.keys()
    assert hass_storage[RECORD]["data"] == [identifier]


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
@pytest.mark.parametrize("platforms", [[Platform.BINARY_SENSOR]])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_listed_apart_kept_whatever_address_it_was_registered_with(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera listed apart whose registry device keeps an address another entry holds.

    The camera was registered with the MAC address the hub first listed it
    with, which its registry device keeps once the hub lists it with the
    MAC address of the hub itself. An entry of its own that holds the first
    address alone, under an identifier the hub lists for no device, does
    not hold the camera the hub now lists: the camera keeps its
    coordinator, its registry device and its entities through the hub.
    """
    await setup_integration(hass, mock_config_entry)
    runtime = mock_config_entry.runtime_data
    coordinator = runtime.coordinators[GARDEN_APART]
    garden = coordinator.async_device_entry()
    assert garden is not None
    connection = (dr.CONNECTION_NETWORK_MAC, "02:00:00:00:c2:60")
    assert garden.connections == {connection}
    entities = _camera_entities(entity_registry, garden)
    assert entities
    _listed_apart_with_the_hub_mac(fake_device)
    await advance(hass, freezer)
    assert runtime.coordinators[GARDEN_APART] is coordinator
    assert coordinator.device.info.mac == dr.format_mac(fake_device.identity["mac"])
    camera = FakeDevice.load(HUB_FIXTURE).children[HUB_CAMERA_ID]
    _camera_wire(aioclient_mock, wires, camera).fail_login(
        *[ClientConnectionError()] * 1000
    )

    await hass.config_entries.async_add(
        _camera_entry(camera, connection[1], UNLISTED_ID)
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    await advance(hass, freezer)

    assert runtime.coordinators[GARDEN_APART] is coordinator
    assert (kept := device_registry.async_get(garden.id)) is not None
    assert kept.connections == {connection}
    assert _camera_entities(entity_registry, kept).keys() == entities.keys()


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("platforms", [[Platform.SWITCH]])
@pytest.mark.parametrize("by_id", [False, True], ids=["mac", "device_id"])
@pytest.mark.parametrize("answer", [REFUSED, {}], ids=["failed", "without_list"])
@pytest.mark.parametrize("before", [True, False], ids=["before", "after"])
@pytest.mark.usefixtures("log_hunt")
async def test_unlisted_camera_of_the_child_list_held_by_its_own_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    wires: list[object],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    by_id: bool,
    answer: int | JsonObject,
    before: bool,
) -> None:
    """Test a camera of the child list that an entry of its own holds while the hub does not list it.

    The hub entry set up again does not read its child list in full, its
    first page failing or coming without the list, so that the camera it
    relayed to before is known by its registry device alone. An entry of
    its own that holds the camera, by its MAC address or by its identifier
    while the hub lists it with the MAC address of the hub itself, takes
    the device of the camera away from the hub entry, with its entities,
    without waiting for any list, whether it was added before the setup of
    the hub entry or after. The device of the sensor paired with the hub,
    which no other entry holds, stays.
    """
    if by_id:
        _listed_with_the_hub_mac(fake_device)
    await setup_integration(hass, mock_config_entry)
    camera_device = device_registry.async_get_device_by_identifier(HUB_CAMERA, ENTRY_ID)
    sensor_device = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{ENTRY_ID}_{HUB_SENSOR_ID}"), ENTRY_ID
    )
    assert camera_device is not None
    assert sensor_device is not None
    gone = _camera_entities(entity_registry, camera_device)
    assert gone
    assert await hass.config_entries.async_unload(ENTRY_ID)
    fake_device.set(CHILD_LIST[fake_device.dialect], answer)
    camera = fake_device.children[HUB_CAMERA_ID]
    _camera_wire(aioclient_mock, wires, camera).fail_login(
        *[ClientConnectionError()] * 1000
    )
    camera_entry = (
        _camera_entry(camera, device_id=HUB_CAMERA_ID)
        if by_id
        else _camera_entry(camera, _camera_connection(camera)[1], UNLISTED_ID)
    )
    if before:
        await hass.config_entries.async_add(camera_entry)

    assert await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    runtime = mock_config_entry.runtime_data
    assert runtime.device.children == ()
    assert [*runtime.coordinators] == [runtime.device.info.device_id]
    assert (device_registry.async_get(camera_device.id) is None) is before
    if not before:
        await hass.config_entries.async_add(camera_entry)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert device_registry.async_get(camera_device.id) is None
    assert not [
        entity.entity_id
        for entity in gone.values()
        if entity_registry.async_get(entity.entity_id) is not None
    ]
    assert device_registry.async_get(sensor_device.id) is not None


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("first", [False, True], ids=["twin_last", "twin_first"])
@pytest.mark.usefixtures("log_hunt")
async def test_cameras_listed_with_one_mac_address_registered_apart(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    first: bool,
) -> None:
    """Test two cameras the hub lists with one MAC address, registered for the first time.

    Whichever comes first, each camera gets a registry device of its own,
    linked to the hub and known by no connection, since the registry would
    merge the devices of an entry known by the same one.
    """
    _relist(fake_device, edit := partial(_with_twin, first=first))
    fake_device._edit(COMPONENT_LIST[fake_device.dialect], COMPONENT_LIST_KEY, edit)
    camera = fake_device.children[HUB_CAMERA_ID]
    fake_device.children[TWIN_ID] = FakeDevice(
        camera.dialect, deepcopy(camera.responses)
    )

    await setup_integration(hass, mock_config_entry)

    hub_entry = device_registry.async_get_device_by_identifier(HUB_DEVICE, ENTRY_ID)
    twins = [
        device_registry.async_get_device_by_identifier(identifier, ENTRY_ID)
        for identifier in (HUB_CAMERA, TWIN)
    ]
    assert [
        (device_entry.identifiers, device_entry.connections, device_entry.via_device_id)
        for device_entry in twins
    ] == [({HUB_CAMERA}, set(), hub_entry.id), ({TWIN}, set(), hub_entry.id)]


# Identifier of a second camera that the hub of the camera family lists with
# the MAC address of its first one, and the identifier of its registry device.
TWIN_ID: Final = "7E1C" * 10
TWIN: Final = (DOMAIN, f"{ENTRY_ID}_{TWIN_ID}")


def _with_twin(entries: list[JsonObject], *, first: bool = False) -> list[JsonObject]:
    """Return the entries of a list of the hub, the first camera listed twice.

    The second entry stands for the second camera, which only differs from
    the first by its identifier, listed after the other devices, or before
    them when asked.
    """
    twin = next(entry for entry in entries if entry["device_id"] == HUB_CAMERA_ID) | {
        "device_id": TWIN_ID
    }
    return [twin, *entries] if first else [*entries, twin]


async def _set_up_twins(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entry: MockConfigEntry,
    fake_device: FakeDevice,
    *,
    first: bool = False,
) -> dr.DeviceEntry:
    """Set up the hub listing two cameras that share a registry device.

    The hub lists a second camera with the MAC address of the first. The
    registry makes one device of the devices of an entry that share a
    connection, and an earlier setup left the registry device both stand
    for. Return that device once the entry is set up.
    """
    _relist(fake_device, edit := partial(_with_twin, first=first))
    fake_device._edit(COMPONENT_LIST[fake_device.dialect], COMPONENT_LIST_KEY, edit)
    camera = fake_device.children[HUB_CAMERA_ID]
    fake_device.children[TWIN_ID] = FakeDevice(
        camera.dialect, deepcopy(camera.responses)
    )
    entry.add_to_hass(hass)
    shared = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID,
        identifiers={HUB_CAMERA, TWIN},
        connections={_camera_connection(camera)},
    )
    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    coordinators = entry.runtime_data.coordinators
    device_entry = device_registry.async_get(shared.id)
    assert device_entry is not None
    assert device_entry.identifiers == {HUB_CAMERA, TWIN}
    assert [
        coordinators[device_id].async_device_entry()
        for device_id in (HUB_CAMERA_ID, TWIN_ID)
    ] == [device_entry, device_entry]
    return device_entry


def _device_entities(
    entity_registry: er.EntityRegistry, device_id: str
) -> dict[str, str]:
    """Return the unique ids of the registered entities of a registry device."""
    return {
        entity.entity_id: entity.unique_id
        for entity in er.async_entries_for_device(
            entity_registry, device_id, include_disabled_entities=True
        )
    }


def _of(entities: dict[str, str], device_id: str) -> set[str]:
    """Return the entities whose unique ids are those of a device of the hub."""
    return {
        entity_id
        for entity_id, unique_id in entities.items()
        if unique_id.startswith(f"{ENTRY_ID}_{device_id}_")
    }


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("log_hunt")
async def test_camera_sharing_its_registry_device_keeps_it(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera whose registry device another camera the hub drops shares.

    Once the hub lets the second camera go, the registry device only loses
    its identifier and its entities: the first camera keeps the device,
    linked to the hub, its coordinator and its entities, available.
    """
    device_entry = await _set_up_twins(
        hass, device_registry, mock_config_entry, fake_device
    )
    coordinators = mock_config_entry.runtime_data.coordinators
    entities = _device_entities(entity_registry, device_entry.id)
    kept, gone = _of(entities, HUB_CAMERA_ID), _of(entities, TWIN_ID)
    assert kept
    assert gone
    assert kept | gone == set(entities)

    _relist(fake_device, _without(TWIN_ID))
    for _ in range(CHILD_REMOVAL_LISTS):
        assert TWIN_ID in coordinators
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert TWIN_ID not in coordinators
    assert HUB_CAMERA_ID in coordinators
    camera_entry = device_registry.async_get(device_entry.id)
    assert camera_entry is not None
    assert (
        camera_entry.identifiers,
        camera_entry.connections,
        camera_entry.via_device_id,
    ) == ({HUB_CAMERA}, device_entry.connections, device_entry.via_device_id)
    assert set(_device_entities(entity_registry, device_entry.id)) == kept
    assert not [
        entity_id
        for entity_id in gone
        if entity_registry.async_get(entity_id) is not None
        or hass.states.get(entity_id) is not None
    ]
    assert _available(hass, kept)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("log_hunt")
async def test_former_device_taken_off_the_registry_device_it_shares(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a camera gone while Home Assistant was stopped, sharing its device.

    The hub entry still holds the registry device of a camera the hub no
    longer lists, with an entity, and the camera the hub lists with the same
    MAC address joins that registry device at the setup. Once enough
    complete lists missed the camera gone, the registry device only loses
    its identifier and its entity: the camera listed keeps it, with its
    entities, available.
    """
    mock_config_entry.add_to_hass(hass)
    former = device_registry.async_get_or_create(
        config_entry_id=ENTRY_ID,
        identifiers={TWIN},
        connections={_camera_connection(fake_device.children[HUB_CAMERA_ID])},
    )
    stale = entity_registry.async_get_or_create(
        SWITCH_DOMAIN,
        DOMAIN,
        f"{TWIN[1]}_led",
        config_entry=mock_config_entry,
        device_id=former.id,
    )

    await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    assert device_registry.async_get(former.id).identifiers == {TWIN, HUB_CAMERA}
    kept = _of(_device_entities(entity_registry, former.id), HUB_CAMERA_ID)
    assert kept
    for _ in range(CHILD_REMOVAL_LISTS - 1):
        assert entity_registry.async_get(stale.entity_id) is not None
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)

    assert device_registry.async_get(former.id).identifiers == {HUB_CAMERA}
    assert entity_registry.async_get(stale.entity_id) is None
    assert set(_device_entities(entity_registry, former.id)) == kept
    assert _available(hass, kept)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("first", [False, True], ids=["twin_last", "twin_first"])
@pytest.mark.usefixtures("log_hunt")
async def test_shared_registry_device_removed_by_hand_once_none_listed(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    first: bool,
) -> None:
    """Test the removal by hand of a registry device two cameras share.

    Whichever camera the hub lists first, the removal is refused while the
    hub lists either camera, even once the latest complete list misses the
    other, and lets both go once it misses both.
    """
    device_entry = await _set_up_twins(
        hass, device_registry, mock_config_entry, fake_device, first=first
    )
    coordinators = mock_config_entry.runtime_data.coordinators
    order = [*coordinators]
    assert (order.index(TWIN_ID) < order.index(HUB_CAMERA_ID)) is first
    kept = dict(coordinators)

    refusal = await _async_refused_removal(hass, mock_config_entry, device_entry)
    assert refusal.translation_key == "remove_paired_camera"
    _relist(fake_device, _without(TWIN_ID))
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert coordinators[TWIN_ID].unlisted
    refusal = await _async_refused_removal(hass, mock_config_entry, device_entry)
    assert refusal.translation_key == "remove_paired_camera"
    assert coordinators == kept

    _relist(fake_device, _without(HUB_CAMERA_ID))
    await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert await async_remove_config_entry_device(hass, mock_config_entry, device_entry)
    assert [*coordinators] == [order[0], HUB_SENSOR_ID]


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize("first", [False, True], ids=["twin_last", "twin_first"])
@pytest.mark.usefixtures("log_hunt")
async def test_shared_registry_device_removed_by_hand_as_the_hub_lets_go(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    first: bool,
) -> None:
    """Test the removal by hand of a shared registry device a refresh overtakes.

    The hub lists neither camera any more and the client still keeps both.
    While the first camera the removal lets go leaves its media session,
    the complete list that misses both once too often lets the other go,
    with the registry device. The removal then ends without letting that
    camera go a second time: each session is left once.
    """
    device_entry = await _set_up_twins(
        hass, device_registry, mock_config_entry, fake_device, first=first
    )
    coordinators = mock_config_entry.runtime_data.coordinators
    order = [*coordinators]
    _relist(fake_device, _without(TWIN_ID))
    _relist(fake_device, _without(HUB_CAMERA_ID))
    for _ in range(CHILD_REMOVAL_LISTS - 1):
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
    assert [*coordinators] == order
    media = mock_config_entry.runtime_data.media
    leave = media.async_forget
    left: list[str] = []
    reached, released = hass.loop.create_future(), hass.loop.create_future()

    async def held_back(device_id: str) -> None:
        """Leave the session of a device, the first one once the test lets it."""
        left.append(device_id)
        if not reached.done():
            reached.set_result(None)
            await released
        await leave(device_id)

    with patch.object(media, "async_forget", held_back):
        # Home Assistant does not track the task of the removal, so that the
        # refresh of the hub is waited for while the removal is held back.
        removal = hass.loop.create_task(
            async_remove_config_entry_device(hass, mock_config_entry, device_entry)
        )
        await reached
        await advance(hass, freezer, HUB_UPDATE_INTERVAL)
        assert [*coordinators] == [order[0], HUB_SENSOR_ID]
        assert device_registry.async_get(device_entry.id) is None
        released.set_result(None)
        assert await removal
        await hass.async_block_till_done(wait_background_tasks=True)

    assert left == [
        device_id for device_id in order if device_id in {TWIN_ID, HUB_CAMERA_ID}
    ]
    assert [*coordinators] == [order[0], HUB_SENSOR_ID]
