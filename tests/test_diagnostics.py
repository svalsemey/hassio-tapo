"""Tests of the diagnostics of the Tapo / Kasa integration.

Besides the snapshots, the diagnostics of every fixture are searched for
what the fixture itself holds that identifies a user, a network or a device.
These values are collected from the fixture file in two ways that do not
rely on the list the integration masks with: by the name of their member,
and by their look (hardware address, network address, identifier, e-mail
address), whatever the member they are found under. The search runs on a
healthy device and on one whose refreshes fail. The log hunt of the tests
searches the records for the same values, names apart.

A canary pass then denies by default: every value of a fixture, except
those that decide how the integration reads the device, is replaced by a
unique token of the same look, and each token the diagnostics show must sit
under a member listed as harmless. A member a new fixture brings therefore
fails the pass until it is either masked or listed as harmless.

The faults of the fault plan of tests/faults.py, every fault of the
transport and one fault of each other family, break every exchange they
apply to once a device is set up, for a device of each dialect and login
scheme, the hubs with the devices they pair: the diagnostics then report the
state of every coordinator, each failure by the type of the client error
behind it, and still show nothing sensitive.

The monotonic clock of the client is frozen with the wall clock, so that the
holds of the refused reads do not depend on how long a test takes.
"""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import asdict, replace
from datetime import timedelta
import re
from typing import Any, Final
from unittest.mock import PropertyMock, patch

from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaDialect,
    TapoKasaError,
    catalog,
)
from custom_components.tapo_kasa.const import (
    CHILD_REMOVAL_LISTS,
    CONF_KIND,
    CONF_STREAM_PASSWORD,
    CONF_STREAM_USERNAME,
    DOMAIN,
)
from custom_components.tapo_kasa.coordinator import TapoKasaCoordinator
from custom_components.tapo_kasa.diagnostics import TO_REDACT
from custom_components.tapo_kasa.hub_events import TapoKasaHubEvents
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant.typing import ClientSessionGenerator
from syrupy.assertion import SnapshotAssertion
from syrupy.filters import props

from homeassistant.components.diagnostics import REDACTED
from homeassistant.const import (
    CONF_DEVICE_ID,
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    Platform,
)
from homeassistant.core import HomeAssistant

from .conftest import (
    ACCOUNT,
    GENERAL_HUB,
    GIVE_UP_REFUSALS,
    GIVEN_UP_RETRY,
    HUB_FIXTURE,
    MIN_SECRET_LENGTH,
    NO_SUCH_METHOD,
    REFUSED,
    SENSITIVE_LOOKS,
    SENSITIVE_MEMBERS,
    UNLISTED_ID,
    VOCABULARY_MEMBERS,
    advance,
    fixtures_to_set_up,
    give_up,
    pattern_of,
    sensitive_values,
    setup_integration,
)
from .fake_device import (
    BY_PARAMS,
    CHILD_LIST,
    HUB_FIXTURES,
    UNKNOWN_METHOD,
    FakeDevice,
    fixture_content,
    general_entries,
    listed_entries,
)
from .faults import FAMILIES, Family, Fault, FaultPlan
from .wire_passthrough import HOST, PASSWORD

# Every fixture file of a device the integration sets up, and those of a hub.
ALL_FIXTURES: Final = fixtures_to_set_up()
ALL_HUBS: Final = fixtures_to_set_up(HUB_FIXTURES)

# Hub of the SMART dialect with a motion sensor and a climate sensor, and hub
# whose infrared remotes the integration leaves to the hub.
SMART_HUB: Final = "hub_h100_klap"
REMOTE_HUB: Final = "hub_h110"

# Identifiers of devices a hub lists that the integration does not drive.
UNDRIVEN_IDS: Final = (
    "5A3C9E0B7D1F2468ACE013579BDF02468ACE1357",
    "C0FFEE13579BDF02468ACE13579BDF02468ACE02",
)

# Members of the entries of the cameras a hub lists apart from its child list
# that the diagnostics mask: the identifiers of the camera and of its hub, its
# name, its hardware address and its backup network.
APART_MASKED: Final = (
    "alias",
    "backup_wifi",
    "device_id",
    "mac",
    "parent_device_id",
)

# Hub of the SMART dialect that lists one of its devices out of reach.
OFFLINE_CHILD_HUB: Final = "hub_h100"

# Camera account given to the entry of a test, never the one of a real person.
STREAM_USERNAME: Final = "stream-account"
STREAM_PASSWORD: Final = "Sample-Stream-Passw0rd!"

# Members whose values decide how the integration reads a device and parses
# its answers, which the canary pass leaves as they are: the family, model,
# category and versions of a device, its components, its lens numbers, the
# reachability of a paired device, the paging of lists and the error codes.
BEHAVIOUR_MEMBERS: Final = frozenset(
    {
        "category",
        catalog.LENS_KEY,
        "device_model",
        "device_type",
        "err_code",
        "error_code",
        "firmware_version",
        "fw_ver",
        "hardware_version",
        "hw_ver",
        "hw_version",
        "id",
        "model",
        "start_index",
        "status",
        "sum",
        "sw_ver",
        "sw_version",
        "type",
        "ver_code",
        "version",
    }
)

# Members under which the diagnostics may show a value of the device: the
# settings, states, readings and capabilities a device reports, none of which
# identifies the user, the network, the device or the place it is in.
HARMLESS_MEMBERS: Final = frozenset(
    {
        # Words of the product: its picture, description, maker, plug standard,
        # language and feature level.
        "avatar",
        "device_info",
        "features",
        "lang",
        "manufacturer_name",
        "product_name",
        "specs",
        # Readings of a device and of its children: battery, climate, radio link,
        # way onto the network, load and uptime.
        "anti_theft_status",
        "battery_charging",
        "battery_installed",
        "battery_percent",
        "battery_percentage",
        "battery_temperature",
        "battery_voltage",
        "bind_count",
        "cam_uptime",
        "child_num",
        "cur_load_num",
        "current_humidity",
        "current_humidity_exception",
        "current_temp",
        "current_temp_exception",
        "jamming_rssi",
        "jamming_signal_level",
        "link_type",
        "load_level",
        "max_load_num",
        "network_mode",
        "parent_link_type",
        "proto",
        "pwm",
        "rssi",
        "rssiValue",
        "signal_level",
        "subg_cam_rssi",
        "subg_hub_rssi",
        "total_memory",
        "trv_states",
        "uptime",
        "used_memory",
        "water_leak_status",
        # Place of a device on its hub and the keys of a remote.
        "customize_key_sum",
        "downloaded_key_sum",
        "key_sum",
        "led_off",
        "position",
        "remote_id",
        "remote_type",
        "slot_number",
        # States and switches of a device, and its role among the Matter
        # controllers of the home.
        "camera_switch",
        "diagnose_mode",
        "firmware_status",
        "has_set_location_info",
        "in_alarm_source",
        "led_status",
        "matter_controller_occupation",
        "mobile_access",
        "need_sync_sha1_password",
        "no_rtsp_constrain",
        "power",
        "power_save_mode",
        "power_save_status",
        "report_interval",
        "state",
        # Firmware updates and their schedule.
        "download_progress",
        "enabled",
        "fw_size",
        "random_range",
        "reboot_time",
        "release_date",
        "release_log",
        "release_note",
        "time",
        "upgrade_time",
        # Clock, daylight saving time, weekly plans and the times of the last events.
        "day",
        "dst_offset",
        "friday",
        "has_rule",
        "last_activity_timestamp",
        "last_alarm_time",
        "last_alarm_type",
        "last_reboot_time",
        "monday",
        "saturday",
        "seconds_from_1970",
        "sunday",
        "synced",
        "system_time",
        "thursday",
        "timestamp",
        "timing_mode",
        "trigger_timestamp",
        "tuesday",
        "wednesday",
        # Image settings of a camera and its lamps.
        "area_compensation",
        "auto_exp_antiflicker",
        "auto_exp_gain_max",
        "backlight",
        "best_view_distance",
        "chroma",
        "clear_licence_plate_mode",
        "contrast",
        "dehaze",
        "eis",
        "exp_gain",
        "exp_level",
        "exp_type",
        "flip_type",
        "focus_limited",
        "focus_type",
        "force_wtl_state",
        "full_color_min_keep_time",
        "full_color_people_enhance",
        "high_light_compensation",
        "image_scene_mode",
        "image_scene_mode_autoday",
        "image_scene_mode_autonight",
        "image_scene_mode_common",
        "image_scene_mode_shedday",
        "image_scene_mode_shednight",
        "inf_delay",
        "inf_end_time",
        "inf_sensitivity",
        "inf_sensitivity_day2night",
        "inf_sensitivity_night2day",
        "inf_start_time",
        "inf_type",
        "iris_level",
        "ldc",
        "light_freq_mode",
        "lock_blue_colton",
        "lock_blue_gain",
        "lock_gb_gain",
        "lock_gr_gain",
        "lock_green_colton",
        "lock_red_colton",
        "lock_red_gain",
        "lock_source",
        "luma",
        "night_vision_mode",
        "night_vision_mode_range",
        "overexposure_people_suppression",
        "resolution",
        "rotate_type",
        "saturation",
        "schedule_end_time",
        "schedule_start_time",
        "sharpness",
        "shutter",
        "smartir",
        "smartir_level",
        "smartwtl",
        "smartwtl_digital_level",
        "smartwtl_level",
        "style",
        "supplement_lamp_type",
        "switch_mode",
        "wb_B_gain",
        "wb_G_gain",
        "wb_R_gain",
        "wb_type",
        "wd_gain",
        "wide_dynamic",
        "wtl_delay",
        "wtl_end_time",
        "wtl_force_time",
        "wtl_intensity_level",
        "wtl_intensity_range",
        "wtl_manual_start_flag",
        "wtl_sensitivity",
        "wtl_sensitivity_day2night",
        "wtl_sensitivity_night2day",
        "wtl_start_time",
        "wtl_type",
        # Audio and video streams.
        "aec",
        "bitrate",
        "bitrate_type",
        "bitrate_types",
        "bitrates",
        "change_fps_support",
        "channels",
        "default_bitrate",
        "echo_cancelling",
        "encode_type",
        "encode_types",
        "frame_rate",
        "frame_rates",
        "gop_factor",
        "hdr",
        "hdrs",
        "hs",
        "input_device_type",
        "minor_stream_support",
        "mute",
        "noise_cancelling",
        "ns",
        "output_device_type",
        "qualities",
        "quality",
        "qualitys",
        "resolutions",
        "sampling_rate",
        "smart_codec",
        "stream_type",
        "sys_aec",
        "volume",
        # Alarms, sirens, lights, detections and notifications.
        "alarm_duration",
        "alarm_duration_support",
        "alarm_mode",
        "alarm_type",
        "alarm_type_list",
        "alarm_volume",
        "alarm_volume_support",
        "alert_event_type_support",
        "alert_type_list",
        "bri_type",
        "digital_sensitivity",
        "duration",
        "intensity",
        "intensity_level",
        "intensity_level_max",
        "led_rule",
        "light_alarm_enabled",
        "light_type",
        "linkage_type",
        "manual_duration",
        "manual_duration_range",
        "min_intensity",
        "motion_trigger_duration",
        "motion_trigger_enabled",
        "night_mode_type",
        "non_vehicle_enabled",
        "notification_enabled",
        "overall_bri",
        "people",
        "people_enabled",
        "pet",
        "pet_enabled",
        "rest_time",
        "rich_notification_enabled",
        "sensitivity",
        "siren_duration",
        "siren_type",
        "siren_type_list",
        "siren_volume",
        "sound_alarm_enabled",
        "sunrise_offset",
        "sunset_offset",
        "time_left",
        "usr_def_audio_alarm_max_num",
        "usr_def_audio_alarm_support",
        "usr_def_audio_max_duration",
        "usr_def_audio_type",
        "usr_def_start_file_id",
        "vehicle",
        "vehicle_enabled",
        # Tracking, patrol, preset positions and lullabies of a camera.
        "action",
        "back_time",
        "index",
        "music_name",
        "play_state",
        "position_pan",
        "position_tilt",
        "read_only",
        "songindex",
        "track_mode",
        "track_time",
        # Memory card.
        "detect_status",
        "disk_name",
        "free_space",
        "free_space_accurate",
        "loop_record_status",
        "msg_push_free_space",
        "msg_push_total_space",
        "percent",
        "picture_free_space",
        "picture_total_space",
        "record_duration",
        "record_free_duration",
        "record_start_time",
        "rw_attr",
        "total_space",
        "total_space_accurate",
        "video_free_space",
        "video_free_space_accurate",
        "video_total_space",
        "video_total_space_accurate",
        "write_protect",
        # Thermostatic radiator valve.
        "max_control_temp",
        "min_control_temp",
        "target_temp",
        "temp_offset",
        "temp_unit",
    }
)

# Look of a hardware address, with the separator it is written with.
_MAC: Final = re.compile(r"[0-9A-Fa-f]{2}([:-]?)(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}")

# Look of an IPv4 address, and of a hexadecimal identifier.
_IPV4: Final = re.compile(r"(?:\d{1,3}\.){3}\d{1,3}")
_HEX: Final = re.compile(r"[0-9A-Fa-f]{16,}")

# Start of every canary: a word, a hexadecimal identifier, a hardware address
# in the locally administered block apart from the one of the fixtures, and
# an address of a documentation network apart from the one of the fixtures.
# Numbers are replaced by numbers from CANARY_NUMBER on.
CANARY_WORD: Final = "canary-"
CANARY_HEX: Final = "ca9a"
CANARY_MAC: Final = ("0e", "00", "00")
CANARY_NETWORK: Final = "198.51.100."
CANARY_NUMBER: Final = 7_000_000

# Families whose faults break the lists of the devices a hub pairs or the
# relays to them.
HUB_FAMILIES: Final = frozenset({Family.PAGING, Family.RELAY, Family.CHILD})

# Families whose faults break the answers of batches only.
BATCH_FAMILIES: Final = frozenset({Family.METHOD, Family.SHAPE})

# Device of each dialect and login scheme whose refreshes the faults break,
# with the families of the faults that break nothing its refreshes send: a
# camera and a camera hub on the HTTPS channel, the camera pairing no device,
# and a SMART hub behind each login scheme of the HTTP channel, which
# refreshes one request at a time.
FAULTY_FIXTURES: Final = {
    "camera_c225": HUB_FAMILIES,
    "hub_h200": frozenset(),
    "hub_h100_klap": BATCH_FAMILIES,
    "hub_kh100": BATCH_FAMILIES,
    "hub_h100_tpap": BATCH_FAMILIES,
}

# Families whose faults break every exchange, which no refresh survives.
EXCHANGE_FAMILIES: Final = frozenset(
    {Family.TRANSPORT, Family.LOST, Family.STATUS, Family.BODY}
)

# Faults that break the refreshes: every fault of the transport, the error of
# an HTTP response and that of a bad request among them, and the first fault
# of each other family.
REFRESH_FAULTS: Final = (
    *FAMILIES[Family.TRANSPORT],
    *(
        faults[0]
        for family, faults in FAMILIES.items()
        if family is not Family.TRANSPORT
    ),
)

# Each fault that breaks the refreshes on each device it applies to.
FAULT_CASES: Final = [
    pytest.param(fixture_name, fault, id=f"{fixture_name}-{fault.family}-{fault.name}")
    for fixture_name, unsent in FAULTY_FIXTURES.items()
    for fault in REFRESH_FAULTS
    if fault.family not in unsent
]

# Time beyond the interval of a coordinator after which its next refresh has
# run, whatever the fraction of a second its timer is offset by.
REFRESH_MARGIN: Final = timedelta(seconds=1)

# Pattern of a URL that every request matches.
ANY_URL: Final = re.compile("")


def _texts(data: Any) -> Iterator[str]:
    """Yield every text of a JSON value, member names included."""
    if isinstance(data, dict):
        for key, value in data.items():
            yield key
            yield from _texts(value)
    elif isinstance(data, list):
        for item in data:
            yield from _texts(item)
    elif isinstance(data, str):
        yield data


def _sensitive_values(fixture_name: str) -> set[str]:
    """Return what a fixture holds that the diagnostics must not show."""
    return sensitive_values(fixture_content(fixture_name))


def _unmasked_members(data: Any) -> Iterator[str]:
    """Yield the sensitive members of a JSON value that kept their value."""
    if isinstance(data, dict):
        for key, value in data.items():
            if key in SENSITIVE_MEMBERS:
                if value not in (REDACTED, None, ""):
                    yield key
            else:
                yield from _unmasked_members(value)
    elif isinstance(data, list):
        for item in data:
            yield from _unmasked_members(item)


def _reported(diagnostics: JsonObject) -> Iterator[Any]:
    """Yield the parts of the diagnostics of an entry whose members are named by the device.

    The answers and the holds of a device are filed under the names of the
    reads, and the versions of its components under their names: such names
    are words of the integration and of the firmware, not values of the
    device.
    """
    yield diagnostics["entry"]
    for device in diagnostics["devices"]:
        yield {
            key: value for key, value in device["info"].items() if key != "components"
        }
        yield from (device[block] for block in ("coordinator", "hub", "pairing"))
        yield from device["snapshot"].values()


def _assert_nothing_sensitive(diagnostics: JsonObject, fixture_name: str) -> None:
    """Assert that the diagnostics hold no sensitive value of a fixture or of the entry."""
    texts = {text.lower() for text in _texts(diagnostics)}
    assert not sorted(
        value
        for value in _sensitive_values(fixture_name)
        | {HOST, PASSWORD.lower(), ACCOUNT, STREAM_USERNAME, STREAM_PASSWORD.lower()}
        if any(pattern_of((value,)).search(text) for text in texts)
    )
    # The values that are not texts, such as coordinates and the times a
    # device was paired, and the texts too short to be searched for are
    # checked where they are expected: everywhere but in the names of the
    # reads, under which the answers and their holds are filed.
    assert not sorted(
        {
            member
            for part in _reported(diagnostics)
            for member in _unmasked_members(part)
        }
    )


def _client_error_names(error: BaseException | None) -> set[str]:
    """Return the names of the client errors of an exception and of its cause."""
    return {
        type(item).__name__
        for item in (error, error and error.__cause__)
        if isinstance(item, TapoKasaError)
    }


def _expected_error(error: BaseException | None) -> str | None:
    """Return the name of the client error the diagnostics report for an exception.

    A client error is reported as it is, and an error of Home Assistant by
    the client error it was raised from.
    """
    if error is None or isinstance(error, TapoKasaError):
        return error and type(error).__name__
    return type(error.__cause__).__name__


def _exception_texts(error: BaseException | None) -> Iterator[str]:
    """Yield the text of an exception and of every exception it was raised from."""
    while error is not None:
        yield str(error)
        error = error.__cause__ or error.__context__


def _numbers(data: Any) -> Iterator[int | float]:
    """Yield every number of a JSON value."""
    if isinstance(data, dict):
        for value in data.values():
            yield from _numbers(value)
    elif isinstance(data, list):
        for item in data:
            yield from _numbers(item)
    elif isinstance(data, int | float) and not isinstance(data, bool):
        yield data


def _time_out(aioclient_mock: AiohttpClientMocker) -> None:
    """Make every request from now on run out of time.

    The mocks of the test are replaced, the wire fake of the device included.
    """
    aioclient_mock.clear_requests()
    for method in ("get", "post"):
        aioclient_mock.request(method, ANY_URL, exc=TimeoutError())


def _coordinator_state(coordinator: TapoKasaCoordinator) -> JsonObject:
    """Return the state of a coordinator its diagnostics report."""
    return {
        "online": coordinator.online,
        "last_update_success": coordinator.last_update_success,
        "last_exception": _expected_error(coordinator.last_exception),
        "failures": coordinator.failures,
        "update_interval": (interval := coordinator.update_interval)
        and interval.total_seconds(),
    }


class Canaries:
    """Unique tokens put in the place of the values of a fixture.

    A value is replaced by a token of its own look, so that the client still
    finds it where it expects that look: a hardware address by an address
    with the same separator, a hexadecimal identifier by one of the same
    length and case, a name the device encodes in Base64 by an encoded
    token, a network address by another address, any other text by a word
    and a number by a number. Equal values get the same token, which keeps a
    hub and its children linked by their identifiers. Member names that look
    like an address or an identifier are replaced the same way.
    """

    def __init__(self) -> None:
        """Start without any token."""
        # (type, value) -> token that replaces it.
        self._tokens: dict[tuple[type, Any], Any] = {}
        self._addresses = 0

    def rewrite(self, content: JsonObject) -> JsonObject:
        """Return the content of a fixture whose answers, children included, hold canaries."""
        return content | {
            "responses": {
                method: self._response(response)
                for method, response in content["responses"].items()
            },
            **(
                {
                    "children": {
                        self._token(device_id): self.rewrite(child)
                        for device_id, child in content["children"].items()
                    }
                }
                if "children" in content
                else {}
            ),
        }

    def found(self, data: Any, member: str = "") -> Iterator[str]:
        """Yield the member of every canary a JSON value holds."""
        if isinstance(data, dict):
            for key, value in data.items():
                if self._holds(key):
                    yield member
                yield from self.found(value, key)
        elif isinstance(data, list):
            for item in data:
                yield from self.found(item, member)
        elif self._holds(data):
            yield member

    def _holds(self, value: Any) -> bool:
        """Tell whether a value of the diagnostics holds a canary."""
        if isinstance(value, bool):
            return False
        if isinstance(value, int | float):
            return value >= CANARY_NUMBER
        if not isinstance(value, str):
            return False
        text = value.lower()
        with suppress(Base64Error, UnicodeDecodeError):
            text += " " + b64decode(value, validate=True).decode().lower()
        return any(
            mark in text
            for mark in (
                CANARY_WORD,
                CANARY_HEX,
                ":".join(CANARY_MAC),
                "-".join(CANARY_MAC),
                "".join(CANARY_MAC),
                CANARY_NETWORK,
            )
        )

    def _response(self, response: Any) -> Any:
        """Return a response of a fixture with canaries, its error codes kept."""
        if isinstance(response, list):
            return [self._response(item) for item in response]
        if isinstance(response, dict) and BY_PARAMS in response:
            return {
                BY_PARAMS: [
                    case | {"response": self._response(case["response"])}
                    for case in response[BY_PARAMS]
                ]
            }
        return self._value(response) if isinstance(response, dict) else response

    def _value(self, data: Any, member: str = "") -> Any:
        """Return a JSON value with canaries in place of what it holds."""
        if isinstance(data, dict):
            if data.keys() in VOCABULARY_MEMBERS:
                return data
            return {
                self._token(key) if SENSITIVE_LOOKS.fullmatch(key) else key: (
                    self._value(value, key)
                )
                for key, value in data.items()
            }
        if isinstance(data, list):
            return [self._value(item, member) for item in data]
        if isinstance(data, bool) or member in BEHAVIOUR_MEMBERS:
            return data
        return self._token(data)

    def _token(self, value: Any) -> Any:
        """Return the canary of a value, the same for equal values."""
        if (key := (type(value), value)) not in self._tokens:
            self._tokens[key] = self._make(value, len(self._tokens))
        return self._tokens[key]

    def _make(self, value: Any, rank: int) -> Any:
        """Return a new canary of the look of a value."""
        if isinstance(value, int):
            return CANARY_NUMBER + rank
        if isinstance(value, float):
            return CANARY_NUMBER + rank + 0.5
        if match := _MAC.fullmatch(value):
            digits = f"{rank:06x}"
            token = match[1].join((*CANARY_MAC, digits[:2], digits[2:4], digits[4:]))
            return token.upper() if value.isupper() else token
        if _IPV4.fullmatch(value):
            self._addresses += 1
            assert self._addresses < 255
            return f"{CANARY_NETWORK}{self._addresses}"
        if _HEX.fullmatch(value):
            token = f"{CANARY_HEX}{rank:0{len(value) - len(CANARY_HEX)}x}"
            return token.upper() if value.isupper() else token
        with suppress(Base64Error, UnicodeDecodeError):
            if len(value) >= MIN_SECRET_LENGTH and (
                b64decode(value, validate=True).decode().isprintable()
            ):
                return b64encode(f"{CANARY_WORD}{rank}".encode()).decode()
        return f"{CANARY_WORD}{rank}"


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to one platform: the diagnostics need none."""
    return [Platform.SWITCH]


@pytest.fixture(autouse=True)
def frozen_clock(freezer: FrozenDateTimeFactory) -> None:
    """Freeze the clocks of the client with the wall clock of the test."""


@pytest.fixture(name="canary")
def canary_fixture() -> bool:
    """Return whether the simulated device answers with canaries."""
    return False


@pytest.fixture(name="canaries")
def canaries_fixture(canary: bool) -> Canaries | None:
    """Return the canaries of the simulated device, None when it answers its fixture."""
    return Canaries() if canary else None


@pytest.fixture(name="plan")
def plan_fixture(
    aioclient_mock: AiohttpClientMocker, fake_device: FakeDevice
) -> FaultPlan:
    """Return the fault plan of the exchanges of the simulated device.

    A test asks for it before it sets the device up: a session of the HTTP
    mock answers the way the mock answers when the session is created.
    """
    return FaultPlan(aioclient_mock, fake_device)


@pytest.fixture(name="fake_device")
def fake_device_fixture(fixture_name: str, canaries: Canaries | None) -> FakeDevice:
    """Return the simulated device, its answers turned into canaries when asked."""
    content = fixture_content(fixture_name)
    return FakeDevice.from_content(
        content if canaries is None else canaries.rewrite(content)
    )


def _root(entry: MockConfigEntry) -> TapoKasaCoordinator:
    """Return the coordinator of the device reached directly."""
    return next(iter(entry.runtime_data.coordinators.values()))


def _child_list(fake_device: FakeDevice) -> str:
    """Return the method of the child list of a simulated hub."""
    return CHILD_LIST[fake_device.dialect]


def _relisted(fake_device: FakeDevice, *extra: Any, without: str = "") -> None:
    """Make a simulated hub list more entries, or leave one of its devices out.

    A hub that announces the number of its devices announces the new one.
    """
    listing = fake_device.responses[method := _child_list(fake_device)]
    assert isinstance(listing, dict)
    entries = [
        *(
            entry
            for entry in listing[catalog.CHILD_LIST_KEY]
            if entry["device_id"] != without
        ),
        *extra,
    ]
    fake_device.set(
        method,
        listing
        | {catalog.CHILD_LIST_KEY: entries}
        | ({"sum": len(entries)} if "sum" in listing else {}),
    )


async def _refresh(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    coordinator: TapoKasaCoordinator,
) -> None:
    """Let the next refresh of a coordinator run, whatever the offset of its timer."""
    await advance(hass, freezer, coordinator.update_interval + REFRESH_MARGIN)


@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
async def test_entry_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the diagnostics of the entry of each device model."""
    assert await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    ) == snapshot(exclude=props("created_at", "modified_at"))


@pytest.mark.parametrize("failing", [False, True], ids=["healthy", "failing"])
@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
async def test_nothing_sensitive_survives(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
    fixture_name: str,
    failing: bool,
) -> None:
    """Test that no sensitive value of a fixture shows up in its diagnostics.

    The entry holds the identifier of its device, as the config flow stores
    it, and a camera account. A device whose refreshes fail, which the
    diagnostics are most needed for, shows nothing more.
    """
    root = _root(init_integration)
    hass.config_entries.async_update_entry(
        init_integration,
        data={
            **init_integration.data,
            CONF_STREAM_USERNAME: STREAM_USERNAME,
            CONF_STREAM_PASSWORD: STREAM_PASSWORD,
        },
    )
    assert _sensitive_values(fixture_name)
    if failing:
        _time_out(aioclient_mock)
        for _ in range(2):
            await _refresh(hass, freezer, root)
        assert not root.last_update_success

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

    _assert_nothing_sensitive(diagnostics, fixture_name)
    assert diagnostics["entry"]["data"] | {"connection": None} == dict.fromkeys(
        (CONF_HOST, CONF_USERNAME, CONF_PASSWORD, CONF_STREAM_USERNAME, CONF_DEVICE_ID),
        REDACTED,
    ) | {
        CONF_STREAM_PASSWORD: REDACTED,
        "connection": None,
        CONF_KIND: root.device.info.kind,
    }
    assert diagnostics["entry"]["title"] == REDACTED
    assert diagnostics["entry"]["unique_id"] == REDACTED


@pytest.mark.parametrize("canary", [True], ids=["canaries"])
@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
async def test_only_harmless_values_shown(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
    canaries: Canaries,
) -> None:
    """Test that a value of a device shows up only under a member known as harmless."""
    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

    found = set(canaries.found(diagnostics))
    assert found
    assert not sorted(found - HARMLESS_MEMBERS)


@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
async def test_diagnostics_stay_useful(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    """Test that identity, refresh state, connection parameters and settings are kept."""
    runtime = init_integration.runtime_data
    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

    assert diagnostics["entry"]["data"]["connection"] == {
        key: value
        for key, value in init_integration.data["connection"].items()
        if key != CONF_HOST
    }
    for device, coordinator in zip(
        diagnostics["devices"], runtime.coordinators.values(), strict=True
    ):
        info = coordinator.device.info
        assert device["info"] | {"components": None} == {
            "model": info.model,
            "kind": info.kind,
            "category": info.category,
            "device_type": info.device_type,
            "hw_version": info.hw_version,
            "sw_version": info.sw_version,
            "battery_powered": info.battery_powered,
            "child": info.parent_id is not None,
            "lenses": list(coordinator.device.lenses),
            "components": None,
        }
        assert device["info"]["components"] == info.components
        # A paired device may be out of reach, or refuse its first reads.
        assert device["coordinator"] == {
            "online": coordinator.online,
            "last_update_success": coordinator.last_update_success,
            "last_exception": _expected_error(coordinator.last_exception),
            "failures": coordinator.failures,
            "update_interval": coordinator.update_interval.total_seconds(),
        }
        assert device["backoff"] == {
            key: {"failures": backoff.failures, "retry_in": round(backoff.retry_in)}
            for key, backoff in coordinator.device.backoff.items()
        }
        assert all(backoff["failures"] for backoff in device["backoff"].values())
        # Every read that answered is reported, with all of its members.
        assert device["snapshot"].keys() == coordinator.data.values.keys()
        assert all(
            len(device["snapshot"][key]) == len(result)
            for key, result in coordinator.data.values.items()
        )
        if (state := coordinator.device.list_state) is None:
            assert device["hub"] is None
        else:
            assert device["hub"]["child_list"] == asdict(state)
            assert device["hub"]["general_list"] == (
                None
                if (general := coordinator.device.general_state) is None
                else asdict(general) | {"refused": coordinator.device.general_refused}
            )
            assert device["hub"]["trigger_poller"] == {
                "delay": runtime.triggers.delay,
                "last_cycle": runtime.triggers.last_cycle,
                "batching": runtime.triggers.batching,
            }
        if coordinator.hub is None:
            assert device["pairing"] is None
        else:
            assert device["pairing"]["armed"] is runtime.triggers.armed(info.device_id)
            assert device["pairing"]["entry"].keys() == coordinator.device.entry.keys()
            assert device["pairing"]["general"] is coordinator.device.general


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_settings_filed_under_an_address(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the settings of the paired doorbells lose the address they are filed under."""
    alarms = _root(init_integration).data.values["chime_alarms"]

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

    assert diagnostics["devices"][0]["snapshot"]["chime_alarms"] == {
        f"{REDACTED}_{rank}": settings
        for rank, settings in enumerate(alarms.values(), 1)
    }


@pytest.mark.parametrize("fixture_name", [SMART_HUB, "hub_kh100"])
async def test_led_night_period_masked(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
    fixture_name: str,
) -> None:
    """Test that the status LED of a hub keeps its rule and loses the times of its night period.

    A hub whose LED is off from sunset to sunrise works the period out from
    the place it is in: its length and its middle tell the latitude and the
    longitude of the home.
    """
    led = fixture_content(fixture_name)["responses"]["get_led_info"]
    assert led["night_mode"]["night_mode_type"] == "sunrise_sunset"

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

    assert diagnostics["devices"][0]["snapshot"][catalog.SMART_LED.key] == led | {
        "night_mode": led["night_mode"]
        | dict.fromkeys(("start_time", "end_time"), REDACTED)
    }


@pytest.mark.parametrize(("fixture_name", "fault"), FAULT_CASES)
async def test_failed_refresh(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    plan: FaultPlan,
    mock_config_entry: MockConfigEntry,
    fixture_name: str,
    fault: Fault,
) -> None:
    """Test that failed refreshes are reported by the type of the client error behind them.

    From the setup on, the fault breaks every exchange it applies to, for two
    refreshes of every device. Each device reports the state of its
    coordinator, a failure kept through included, and its last failure by
    the type of the client error behind it. Neither the text of a failure
    nor anything sensitive is shown, the answers of the last refresh that
    succeeded still are, and a fault that breaks every exchange fails the
    refresh of the device reached directly.
    """
    await setup_integration(hass, mock_config_entry)
    coordinators = list(mock_config_entry.runtime_data.coordinators.values())
    # Each move lets every coordinator refresh once, the devices a hub pairs,
    # which refresh the least often, included.
    longest = max(
        interval
        for coordinator in coordinators
        if (interval := coordinator.update_interval) is not None
    )
    plan.inject(None, fault)
    # A device that answers what the client cannot use with its login scheme
    # has its entry reloaded, which would set the device up again.
    with patch.object(hass.config_entries, "async_schedule_reload"):
        for _ in range(2):
            await advance(hass, freezer, longest + REFRESH_MARGIN)
            diagnostics = await get_diagnostics_for_config_entry(
                hass, hass_client, mock_config_entry
            )

            assert [device["coordinator"] for device in diagnostics["devices"]] == [
                _coordinator_state(coordinator) for coordinator in coordinators
            ]
            assert all(
                _expected_error(error) in _client_error_names(error)
                for coordinator in coordinators
                if (error := coordinator.last_exception) is not None
            )
            assert not set(_texts(diagnostics)) & {
                text
                for coordinator in coordinators
                for text in _exception_texts(coordinator.last_exception)
                if len(text) >= MIN_SECRET_LENGTH
            }
            _assert_nothing_sensitive(diagnostics, fixture_name)
            assert diagnostics["devices"][0]["snapshot"]

    assert plan.fired is not None
    assert not (
        fault.family in EXCHANGE_FAMILIES and coordinators[0].last_update_success
    )
    for coordinator in coordinators:
        for text in _exception_texts(coordinator.last_exception):
            assert "stok=" not in text
            assert "token=" not in text
            assert PASSWORD not in text


@pytest.mark.parametrize("fixture_name", ALL_HUBS)
async def test_hub_reports_each_device(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a hub and the devices paired with it have a block each, the hub first.

    The hub tells the state of its child list and of its trigger poller, and
    each of its devices the entry the hub lists it with.
    """
    hub, *children = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]

    assert (hub["info"]["kind"], hub["info"]["child"]) == ("hub", False)
    assert hub["hub"]["child_list"] == asdict(
        init_integration.runtime_data.device.list_state
    )
    assert hub["pairing"] is None
    assert len(children) == len(init_integration.runtime_data.device.children)
    for child in children:
        assert child["info"]["child"]
        assert child["hub"] is None
        assert child["pairing"]["armed"] is False
        assert child["pairing"]["entry"]["device_id"] == REDACTED


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_of_camera_dialect(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    """Test the blocks of a hub of the camera dialect, of its camera and of its sensor."""
    hub, camera, sensor = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]

    assert (hub["info"]["kind"], hub["info"]["child"]) == ("hub", False)
    assert (camera["info"]["kind"], camera["info"]["child"]) == ("camera", True)
    assert camera["info"]["category"] == "camera"
    assert camera["info"]["battery_powered"]
    assert (sensor["info"]["kind"], sensor["info"]["child"]) == (
        "climate_sensor",
        True,
    )
    assert sensor["info"]["category"] == "subg.trigger.temp-hmdt-sensor"
    assert sensor["info"]["battery_powered"]


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
async def test_hub_listing_cameras_apart(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the blocks of a hub that lists cameras apart from its child list.

    The hub tells the state of that list beside the one of its child list,
    and each camera is told listed apart, with its entry masked: its
    identifiers, its name, its address and its backup network. The list
    itself, kept in the snapshot of the hub, is masked the same way.
    """
    entries = [*general_entries(fake_device.responses)]
    await setup_integration(hass, mock_config_entry)

    hub, *cameras = (
        await get_diagnostics_for_config_entry(hass, hass_client, mock_config_entry)
    )["devices"]

    assert hub["hub"]["general_list"] == {
        "complete": True,
        "incomplete_in_row": 0,
        "pending_removal": 0,
        "refused": False,
    }
    assert hub["hub"]["child_list"]["complete"] is False
    assert hub["hub"]["skipped"] == []
    section, member = catalog.GENERAL_LIST_PATH
    listed = hub["snapshot"][catalog.GENERAL_CAMERAS.key][section][member]
    assert len(cameras) == len(listed) == len(entries) == 2
    for camera, entry, kept in zip(cameras, entries, listed, strict=True):
        masked = entry | dict.fromkeys(APART_MASKED, REDACTED)
        assert (camera["info"]["kind"], camera["info"]["child"]) == ("camera", True)
        assert camera["hub"] is None
        assert camera["pairing"]["general"] is True
        assert camera["pairing"]["entry"] == masked
        assert camera["snapshot"] == {catalog.GENERAL_ENTRY.key: masked}
        assert camera["backoff"] == {}
        assert kept == masked


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
async def test_hub_answering_cameras_apart_without_their_section(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the hold of the list of the cameras listed apart in an unusable answer.

    An answer without the section of these cameras is a failed read of the
    list: the hub tells it among the reads it refused, with the time left
    before it is asked again.
    """
    root = _root(init_integration)
    key = catalog.GENERAL_CAMERAS.key
    fake_device.set(catalog.GENERAL_CAMERAS.method, {})

    await _refresh(hass, freezer, root)
    hub = (await get_diagnostics_for_config_entry(hass, hass_client, init_integration))[
        "devices"
    ][0]

    assert (held := root.device.backoff[key]).retry_in > 0
    assert hub["backoff"] == {key: {"failures": 1, "retry_in": round(held.retry_in)}}
    assert hub["hub"]["general_list"]["refused"] is False


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
async def test_hub_without_the_list_of_the_cameras_apart(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test a hub that refuses the list of the cameras listed apart for good.

    The hub refuses the list at the connection as a request it does not
    know: its list tells so, while its reads refused hold no hold of the
    list, which it is never asked for again, and no camera has a block.
    """
    fake_device.set(catalog.GENERAL_CAMERAS.method, NO_SUCH_METHOD)
    await setup_integration(hass, mock_config_entry)

    await _refresh(hass, freezer, _root(mock_config_entry))
    devices = (
        await get_diagnostics_for_config_entry(hass, hass_client, mock_config_entry)
    )["devices"]

    assert len(devices) == 1
    assert devices[0]["hub"]["general_list"] == {
        "complete": False,
        "incomplete_in_row": 3,
        "pending_removal": 0,
        "refused": True,
    }
    assert catalog.GENERAL_CAMERAS.key not in devices[0]["backoff"]
    assert catalog.GENERAL_CAMERAS.key not in devices[0]["snapshot"]


@pytest.mark.parametrize("fixture_name", [GENERAL_HUB])
async def test_hub_device_held_by_another_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_client: ClientSessionGenerator,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the diagnostics of a hub one of whose cameras another entry holds.

    The camera has no block of its own any more, and the hub tells, for
    each device it lists, its model, its kind, whether it is listed apart
    and whether another entry holds it, without any identifier. What the
    hub alone knows of the camera held, its record in the list of the
    cameras listed apart with the flags of its recordings, stays in the
    snapshot of the hub, masked.
    """
    entry = next(general_entries(fake_device.responses))
    await setup_integration(hass, mock_config_entry)
    MockConfigEntry(
        domain=DOMAIN,
        unique_id="02:00:00:00:c2:60",
        data={CONF_HOST: "192.0.2.44", CONF_DEVICE_ID: UNLISTED_ID},
    ).add_to_hass(hass)

    await advance(hass, freezer)
    hub, *cameras = (
        await get_diagnostics_for_config_entry(hass, hass_client, mock_config_entry)
    )["devices"]

    assert hub["hub"]["paired"] == [
        {"model": "C260", "kind": "camera", "general": True, "held": True},
        {"model": "C260", "kind": "camera", "general": True, "held": False},
    ]
    assert len(cameras) == 1
    section, member = catalog.GENERAL_LIST_PATH
    listed = hub["snapshot"][catalog.GENERAL_CAMERAS.key][section][member]
    assert listed[0] == entry | dict.fromkeys(APART_MASKED, REDACTED)


@pytest.mark.parametrize("fixture_name", [OFFLINE_CHILD_HUB])
async def test_child_out_of_reach(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a device out of reach of its hub keeps what was last read, with its status.

    A device listed out of reach from the start is unavailable as well.
    """
    coordinators = init_integration.runtime_data.coordinators
    offline = {
        entry["device_id"]
        for entry in listed_entries(fake_device.responses, fake_device.dialect)
        if entry["status"] == "offline"
    }
    assert offline
    moved = next(
        device_id
        for device_id, coordinator in coordinators.items()
        if coordinator.hub is not None and device_id not in offline
    )
    before = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    fake_device.offline(moved)
    await _refresh(hass, freezer, _root(init_integration))

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

    for (device_id, coordinator), device, earlier in zip(
        coordinators.items(),
        diagnostics["devices"],
        before["devices"],
        strict=True,
    ):
        if device_id not in offline | {moved}:
            assert device["coordinator"]["online"]
            continue
        assert not device["coordinator"]["online"]
        assert device["pairing"]["entry"]["status"] == "offline"
        assert device["snapshot"] == earlier["snapshot"] | {
            catalog.CHILD_ENTRY.key: device["pairing"]["entry"]
        }
        assert not coordinator.online


@pytest.mark.parametrize("fixture_name", [SMART_HUB, HUB_FIXTURE])
async def test_child_list_state(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test the state of the child list through incomplete lists and a device leaving.

    Incomplete lists count in a row and remove nothing; a device missing from
    complete lists is pending removal until it leaves the diagnostics.
    """

    async def child_list() -> JsonObject:
        """Return the state of the child list after the next refresh of the hub."""
        await _refresh(hass, freezer, _root(init_integration))
        hub, *_ = (
            await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
        )["devices"]
        state: JsonObject = hub["hub"]["child_list"]
        return state

    coordinators = init_integration.runtime_data.coordinators
    leaving = [*coordinators][-1]
    count = len(coordinators)
    fake_device.missing.add(_child_list(fake_device))

    for incomplete in (1, 2):
        assert await child_list() == {
            "complete": False,
            "incomplete_in_row": incomplete,
            "pending_removal": 0,
        }
    assert len(coordinators) == count

    fake_device.missing.clear()
    _relisted(fake_device, without=leaving)
    for _ in range(CHILD_REMOVAL_LISTS - 1):
        assert await child_list() == {
            "complete": True,
            "incomplete_in_row": 0,
            "pending_removal": 1,
        }
    assert leaving in coordinators

    assert await child_list() == {
        "complete": True,
        "incomplete_in_row": 0,
        "pending_removal": 0,
    }
    assert leaving not in coordinators
    assert len(
        (await get_diagnostics_for_config_entry(hass, hass_client, init_integration))[
            "devices"
        ]
    ) == (count - 1)


@pytest.mark.parametrize("fixture_name", [REMOTE_HUB])
async def test_devices_left_to_the_hub(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that the devices a hub lists without being driven show their category and model only.

    An entry with an empty identifier is one of them, and so is one without
    a category; anything identifying such an entry holds is masked, and the
    other devices keep their block.
    """
    count = len(init_integration.runtime_data.coordinators)
    remotes = [
        {"category": entry["category"], "model": entry["model"]}
        for entry in listed_entries(fake_device.responses, fake_device.dialect)
        if entry["category"] == "ir.remote"
    ]
    assert remotes
    hub, *_ = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]
    assert hub["hub"]["skipped"] == remotes

    _relisted(
        fake_device,
        {
            "device_id": "",
            "category": "subg.trigger.button",
            "model": "S200B",
            "nickname": "QnV0dG9u",
        },
        {"device_id": UNDRIVEN_IDS[0], "category": "ir.remote", "model": "Fan"},
        {"device_id": UNDRIVEN_IDS[1], "device_model": {"mac": "02:00:00:00:99:01"}},
    )
    await _refresh(hass, freezer, _root(init_integration))
    hub, *_ = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]

    assert hub["hub"]["child_list"]["complete"]
    assert hub["hub"]["skipped"] == [
        *remotes,
        {"category": "subg.trigger.button", "model": "S200B"},
        {"category": "ir.remote", "model": "Fan"},
        {"device_model": {"mac": REDACTED}},
    ]
    assert len(init_integration.runtime_data.coordinators) == count


@pytest.mark.parametrize("fixture_name", [SMART_HUB, HUB_FIXTURE])
async def test_child_malformed_listed_as_skipped(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a device whose entry the client skips as malformed is reported as skipped.

    Only the category and model of its entry are reported, it keeps its own
    block and the child list stays complete; a well-formed entry takes it
    off the skipped devices.
    """
    root = _root(init_integration)
    child = next(child for child in root.device.children if child.entry is not None)
    entry = next(
        entry
        for entry in listed_entries(fake_device.responses, fake_device.dialect)
        if entry["device_id"] == child.info.device_id
    )
    member = "nickname" if "nickname" in entry else "alias"
    first = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    skipped = first["devices"][0]["hub"]["skipped"]

    fake_device.relist(child.info.device_id, **{member: 7})
    await _refresh(hass, freezer, root)
    devices = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]

    assert child.malformed
    assert devices[0]["hub"]["child_list"] == {
        "complete": True,
        "incomplete_in_row": 0,
        "pending_removal": 0,
    }
    assert len(devices) == len(first["devices"])
    assert len(devices[0]["hub"]["skipped"]) == len(skipped) + 1
    assert [item for item in devices[0]["hub"]["skipped"] if item not in skipped] == [
        {
            name: entry[name]
            for name in ("category", "model", "device_model")
            if name in entry
        }
    ]

    fake_device.relist(child.info.device_id, **{member: entry[member]})
    await _refresh(hass, freezer, root)

    assert (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"][0]["hub"]["skipped"] == skipped


@pytest.mark.parametrize("fixture_name", [REMOTE_HUB])
async def test_malformed_child_list_kept_apart(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a child list holding anything but entries with a text identifier still reports.

    Only the entries are described, whatever their identifier holds.
    """
    root = _root(init_integration)
    root.data = replace(
        root.data,
        values={
            **root.data.values,
            catalog.SMART_CHILD_DEVICES.key: {
                catalog.CHILD_LIST_KEY: [
                    "not an entry",
                    {"device_id": ["listed"], "category": "ir.remote", "model": "Fan"},
                ]
            },
        },
    )

    hub, *_ = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]

    assert hub["hub"]["skipped"] == [{"category": "ir.remote", "model": "Fan"}]


@pytest.mark.parametrize("fixture_name", [SMART_HUB, HUB_FIXTURE])
async def test_trigger_poller_reported(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the pace of the trigger poller and the devices it follows are reported."""
    followed = [*init_integration.runtime_data.coordinators][1]
    with (
        patch.object(TapoKasaHubEvents, "delay", PropertyMock(return_value=2.5)),
        patch.object(TapoKasaHubEvents, "last_cycle", PropertyMock(return_value=0.75)),
        patch.object(TapoKasaHubEvents, "batching", PropertyMock(return_value=True)),
        patch.object(
            TapoKasaHubEvents,
            "armed",
            side_effect=lambda child_id: child_id == followed,
        ),
    ):
        hub, *children = (
            await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
        )["devices"]

    assert hub["hub"]["trigger_poller"] == {
        "delay": 2.5,
        "last_cycle": 0.75,
        "batching": True,
    }
    assert [child["pairing"]["armed"] for child in children] == [
        device_id == followed
        for device_id in [*init_integration.runtime_data.coordinators][1:]
    ]


@pytest.mark.parametrize("fixture_name", [SMART_HUB])
async def test_hub_without_trigger_poller(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    """Test the blocks of a hub and of its devices when no trigger poller runs."""
    init_integration.runtime_data = replace(
        init_integration.runtime_data, triggers=None
    )

    hub, *children = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]

    assert hub["hub"]["trigger_poller"] is None
    assert children
    assert all(child["pairing"]["armed"] is None for child in children)


async def test_refused_read_reported(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that a read the device refuses is reported with its refusals and its hold.

    The read given up leaves the snapshot and is tried again after the
    longest hold.
    """
    device = init_integration.runtime_data.device
    query = catalog.REBOOT_SCHEDULE
    assert (
        query.key
        not in (
            await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
        )["devices"][0]["backoff"]
    )
    fake_device.set(query.method, REFUSED)
    await _refresh(hass, freezer, _root(init_integration))

    (reported,) = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]
    assert reported["backoff"][query.key] == {
        "failures": 1,
        "retry_in": round(device.backoff[query.key].retry_in),
    }
    assert reported["backoff"][query.key]["retry_in"] > 0
    assert query.key in reported["snapshot"]

    await give_up(hass, freezer, device, query)
    (reported,) = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]

    assert reported["backoff"][query.key] == {
        "failures": GIVE_UP_REFUSALS,
        "retry_in": GIVEN_UP_RETRY.total_seconds(),
    }
    assert query.key not in reported["snapshot"]


@pytest.mark.parametrize("fixture_name", ["hub_h100"])
async def test_trigger_logs_never_shown(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    fake_device: FakeDevice,
) -> None:
    """Test that nothing of the trigger log of a device shows up: entries, ids or times."""
    (button,) = (
        entry["device_id"]
        for entry in listed_entries(fake_device.responses, fake_device.dialect)
        if entry["model"] == "S200B"
    )
    log_id = fake_device.log(button, "singleClick")
    await _refresh(hass, freezer, _root(init_integration))

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

    texts = set(_texts(diagnostics))
    assert "singleClick" not in texts
    assert not {"logs", "trigger_logs", "eventId"} & texts
    assert log_id not in set(_numbers(diagnostics))


@pytest.mark.parametrize(
    ("fixture_name", "method"),
    [
        ("hub_h200", "getMatterSetupInfo"),
        ("hub_h500", "getMatterSetupInfo"),
        ("hub_h100", "get_matter_setup_info"),
    ],
)
async def test_matter_setup_never_read(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    method: str,
) -> None:
    """Test that the Matter setup code and payload of a hub are never read nor shown."""
    secret = {"setup_code": "34970112332", "setup_payload": "MT:Y.K9042C00KA0648G00"}
    fake_device.set(method, secret)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    await _refresh(hass, freezer, _root(mock_config_entry))

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, mock_config_entry
    )

    assert not fake_device.requests(method)
    assert not set(secret.values()) & set(_texts(diagnostics))
    assert {"setup_code", "setup_payload"} <= TO_REDACT


@pytest.mark.parametrize("fixture_name", ["hub_h500", GENERAL_HUB])
@pytest.mark.parametrize(
    "leader",
    [None, "0FA1C2E3D4B5A69788796A5B4C3D2E1F0A1B2C3D"],
    ids=["itself", "another_hub"],
)
async def test_matter_leader_masked(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    leader: str | None,
) -> None:
    """Test that the hub leading the Matter controllers of the home is masked.

    A hub that leads them names itself there, in both sections of its
    identity, and one that does not names another device: either identifier
    is masked like the one of the hub.
    """
    hub_id = fake_device.device_id
    sections = fake_device.responses["getDeviceInfo"]["device_info"]
    assert {
        section["matter_controller_leader_dev_id"] for section in sections.values()
    } == {hub_id}
    if leader is not None:
        for section in sections.values():
            section["matter_controller_leader_dev_id"] = leader
    await setup_integration(hass, mock_config_entry)

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, mock_config_entry
    )

    shown = diagnostics["devices"][0]["snapshot"]["device_info"]["device_info"]
    assert {
        (section["dev_id"], section["matter_controller_leader_dev_id"])
        for section in shown.values()
    } == {(REDACTED, REDACTED)}
    assert not {hub_id, leader} & set(_texts(diagnostics))


def test_canaries_keep_their_look() -> None:
    """Test that each canary keeps the look of the value it replaces and stays unique."""
    canaries = Canaries()
    content = {
        "dialect": TapoKasaDialect.SMART,
        "responses": {
            "get_device_info": {
                "mac": "02-00-00-00-A1-00",
                "ip": "192.0.2.62",
                "device_id": "ABCDEF0123456789ABCDEF0123456789ABCDEF01",
                "nickname": "SGFsbHdheSBodWI=",
                "region": "EU",
                "rssi": -52,
                "current_temp": 21.5,
                "at_low_battery": False,
                "model": "H100",
                "children": [{"name": "mute", "version": 1}],
            },
            "get_led_info": UNKNOWN_METHOD[TapoKasaDialect.SMART],
            "get_alarm_configure": [
                {BY_PARAMS: [{"params": {"a": "b"}, "response": {"type": "Alarm 1"}}]}
            ],
        },
        "children": {
            "ABCDEF0123456789ABCDEF0123456789ABCDEF01": {"responses": {}},
        },
    }

    rewritten = canaries.rewrite(content)

    info = rewritten["responses"]["get_device_info"]
    assert re.fullmatch(r"0E-00-00-00-00-00", info["mac"])
    assert info["ip"] == f"{CANARY_NETWORK}1"
    assert info["device_id"] == f"{CANARY_HEX.upper()}{'0' * 34}02"
    assert b64decode(info["nickname"]).decode() == f"{CANARY_WORD}3"
    assert info["region"] == f"{CANARY_WORD}4"
    assert (info["rssi"], info["current_temp"]) == (
        CANARY_NUMBER + 5,
        CANARY_NUMBER + 6.5,
    )
    assert info["at_low_battery"] is False
    assert info["model"] == "H100"
    assert info["children"] == [{"name": "mute", "version": 1}]
    assert [*rewritten["children"]] == [info["device_id"]]
    assert (
        rewritten["responses"]["get_led_info"] == UNKNOWN_METHOD[TapoKasaDialect.SMART]
    )
    assert rewritten["responses"]["get_alarm_configure"] == [
        {BY_PARAMS: [{"params": {"a": "b"}, "response": {"type": "Alarm 1"}}]}
    ]
    assert set(canaries.found(rewritten["responses"])) == {
        "mac",
        "ip",
        "device_id",
        "nickname",
        "region",
        "rssi",
        "current_temp",
    }
    assert set(canaries.found(content["responses"])) == set()
    assert set(canaries.found({info["device_id"]: {"enabled": None}})) == {""}
