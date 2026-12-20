"""Tests for the read catalogue of the Tapo / Kasa client."""

from itertools import combinations
from json import dumps
import re
from typing import Final

from custom_components.tapo_kasa.client import catalog
from custom_components.tapo_kasa.client.catalog import (
    ALARM_CONFIG,
    ALARM_INFO,
    CAMERA_QUERIES,
    CHILD_COMPONENTS,
    CHILD_DEVICES,
    CHILD_LIST_KEY,
    CHIME_ALARMS,
    CHIME_FW_DOWNLOAD,
    CHIME_INFO,
    CHIME_LATEST_FW,
    CHIME_QUERIES,
    COMPONENTS,
    CONNECTION,
    DEVICE_INFO,
    FIRMWARE_LATEST,
    FIRMWARE_STATUS,
    HUB_SIREN_CONFIG,
    HUB_SIREN_STATUS,
    HUB_SIREN_TYPES,
    IMAGE,
    LAST_ALARM,
    LED,
    LENS_KEY,
    LENS_QUERIES,
    LENS_SUFFIX,
    MOTION_DETECTION,
    PATROL,
    PRESETS,
    SIREN_STATUS,
    SMART_TRACK,
    TAMPER_DETECTION,
    WHITE_LAMP_STATUS,
    child_ids,
    lens_params,
    nest,
    on_off,
    section_params,
    write_request,
)
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
)
import pytest

# Every read the module declares, by the name of its constant.
DECLARED: Final = {
    name: value for name, value in vars(catalog).items() if type(value) is TapoKasaQuery
}

# Identity of the synthetic hub whose snapshots the accessors read.
HUB_INFO: Final = TapoKasaDeviceInfo(
    device_id="0A" * 20,
    mac="02:00:00:00:02:00",
    model="H200",
    name="Hall hub",
    device_type="SMART.TAPOHUB",
    kind=TapoKasaDeviceKind.HUB,
    hw_version="1.0",
    sw_version="1.0.0",
)

# Kinds of device that speak the camera vocabulary.
CAMERA_KINDS: Final = frozenset(TapoKasaDeviceKind) - {TapoKasaDeviceKind.CHIME}


def _kinds(query: TapoKasaQuery) -> frozenset[TapoKasaDeviceKind]:
    """Return the kinds of device a read of the camera vocabulary applies to."""
    return CAMERA_KINDS if query.kinds is None else query.kinds


def test_every_read_is_grouped_once() -> None:
    """Test that each declared read sits in exactly one tuple, bar the negotiation one."""
    grouped = [*CAMERA_QUERIES, *CHIME_QUERIES]

    assert len(grouped) == len({id(query) for query in grouped})
    assert {id(query) for query in grouped} == {
        id(query) for query in DECLARED.values() if query is not COMPONENTS
    }
    assert COMPONENTS not in grouped


def test_keys_are_unique_snake_case_names() -> None:
    """Test that a key names one read only and is written in snake case."""
    keys = [query.key for query in DECLARED.values()]

    assert len(keys) == len(set(keys))
    assert all(re.fullmatch(r"[a-z]+(_[a-z]+)*", key) for key in keys)


def test_constant_names_follow_the_keys() -> None:
    """Test that a constant is named after the key of its read."""
    assert {name: query.key for name, query in DECLARED.items()} == {
        name: name.lower() for name in DECLARED
    }


def test_parameters_are_json() -> None:
    """Test that the parameters of every read survive serialisation."""
    assert all(
        dumps(query.params) for query in DECLARED.values() if query.params is not None
    )


def test_reads_sharing_a_method_differ_by_parameters_or_device() -> None:
    """Test that two reads of one wire method never ask the same of one device."""
    shared = [
        (first, second)
        for first, second in combinations(CAMERA_QUERIES, 2)
        if first.method == second.method
    ]

    assert {first.method for first, _ in shared} == {
        "getAlertConfig",
        "getLastAlarmInfo",
        "getSirenStatus",
        "getSirenTypeList",
    }
    assert all(
        first.params != second.params or not _kinds(first) & _kinds(second)
        for first, second in shared
    )
    assert len({query.method for query in CHIME_QUERIES}) == len(CHIME_QUERIES)


def test_vocabularies_do_not_mix() -> None:
    """Test that chime reads apply to chimes only and camera reads never to them."""
    assert all(
        query.kinds == {TapoKasaDeviceKind.CHIME} and query.component is None
        for query in CHIME_QUERIES
    )
    assert all(
        TapoKasaDeviceKind.CHIME not in _kinds(query) for query in CAMERA_QUERIES
    )
    assert CHIME_QUERIES[0] is CHIME_INFO
    assert CAMERA_QUERIES[0] is DEVICE_INFO
    assert CHIME_ALARMS.params is None


@pytest.mark.parametrize(
    ("query", "component", "kinds", "children"),
    [
        (DEVICE_INFO, None, None, True),
        (CONNECTION, None, None, False),
        (LED, "led", None, True),
        (MOTION_DETECTION, "detection", {"camera", "doorbell"}, True),
        (LAST_ALARM, "detection", {"camera", "doorbell"}, True),
        (ALARM_INFO, None, {"camera", "doorbell"}, False),
        (ALARM_CONFIG, None, {"camera", "doorbell"}, True),
        (FIRMWARE_LATEST, None, None, True),
        (SMART_TRACK, None, {"camera", "doorbell"}, True),
        (PATROL, None, {"camera", "doorbell"}, True),
        (PRESETS, "ptz", {"camera", "doorbell"}, True),
        (TAMPER_DETECTION, None, {"camera", "doorbell"}, True),
        (WHITE_LAMP_STATUS, None, {"camera", "doorbell"}, True),
        (SIREN_STATUS, None, {"camera", "doorbell"}, True),
        (HUB_SIREN_STATUS, "siren", {"hub"}, True),
        (HUB_SIREN_CONFIG, "siren", {"hub"}, True),
        (HUB_SIREN_TYPES, "siren", {"hub"}, True),
        (CHILD_DEVICES, "childControl", {"hub"}, False),
        (CHILD_COMPONENTS, "childControl", {"hub"}, False),
        (CHIME_LATEST_FW, None, {"chime"}, True),
        (CHIME_FW_DOWNLOAD, None, {"chime"}, True),
    ],
)
def test_conditions_of_a_read(
    query: TapoKasaQuery,
    component: str | None,
    kinds: set[str] | None,
    children: bool,
) -> None:
    """Test the component, the kinds and the reach of some reads."""
    assert query.component == component
    assert query.kinds == kinds
    assert query.children is children
    assert query.root is True


def test_firmware_reads() -> None:
    """Test the reads of the firmware offered to a device and of its installation.

    The offer of a camera is read from its own section of the module that
    also holds the update state, with the section named in a list.
    """
    assert FIRMWARE_LATEST.method == "getCloudConfig"
    assert FIRMWARE_LATEST.params == {"cloud_config": {"name": ["upgrade_info"]}}
    assert CAMERA_QUERIES.index(FIRMWARE_LATEST) == (
        CAMERA_QUERIES.index(FIRMWARE_STATUS) + 1
    )
    assert (CHIME_LATEST_FW.method, CHIME_FW_DOWNLOAD.method) == (
        "get_latest_fw",
        "get_fw_download_state",
    )
    assert CHIME_LATEST_FW.params is CHIME_FW_DOWNLOAD.params is None


def test_paged_reads_start_at_the_first_element() -> None:
    """Test that the lists of a hub are asked from their first element."""
    assert CHILD_DEVICES.params == {"childControl": {"start_index": 0}}
    assert CHILD_COMPONENTS.params == CHILD_DEVICES.params
    assert CHILD_DEVICES.method != CHILD_COMPONENTS.method


def test_lens_reads_select_sections_of_one_module() -> None:
    """Test that every per-lens read is a refresh read with a single module.

    The lenses are named next to the section selector, which only has a place
    in parameters made of one module.
    """
    assert set(CAMERA_QUERIES) >= LENS_QUERIES
    assert all(
        query.params is not None
        and len(query.params) == 1
        and all("name" in selector for selector in query.params.values())
        for query in LENS_QUERIES
    )
    assert IMAGE in LENS_QUERIES
    assert LED not in LENS_QUERIES


@pytest.mark.parametrize(("enabled", "text"), [(True, "on"), (False, "off")])
def test_on_off(enabled: bool, text: str) -> None:
    """Test the spelling of a switch position."""
    assert on_off(enabled) == text


@pytest.mark.parametrize(
    ("path", "value", "expected"),
    [
        (("led_off",), 1, {"led_off": 1}),
        (("siren", "status"), "on", {"siren": {"status": "on"}}),
        (
            ("lens_mask", "lens_mask_info", "enabled"),
            "off",
            {"lens_mask": {"lens_mask_info": {"enabled": "off"}}},
        ),
        (
            ("image", "switch"),
            {"ldc": "on", "flip_type": "center"},
            {"image": {"switch": {"ldc": "on", "flip_type": "center"}}},
        ),
    ],
)
def test_nest(
    path: tuple[str, ...], value: object, expected: dict[str, object]
) -> None:
    """Test the object built around a value from a path."""
    assert nest(*path, value=value) == expected


def test_write_request() -> None:
    """Test the request that sets a value under a path."""
    request = write_request("setLedStatus", "led", "config", "enabled", value="on")

    assert type(request) is TapoKasaRequest
    assert request.method == "setLedStatus"
    assert request.params == {"led": {"config": {"enabled": "on"}}}


def test_lens_params() -> None:
    """Test the parameters that set a section for one lens."""
    assert (LENS_KEY, LENS_SUFFIX) == ("chn_id", "_chn")
    assert lens_params("image", "switch", {"ldc": "on"}, 2) == {
        "image": {"chn_id": [2], "switch_chn": {"2": {"ldc": "on"}}}
    }


def test_section_params() -> None:
    """Test that a section is written as it is without a lens, per lens with one."""
    assert section_params("image", "switch", {"ldc": "on"}, None) == {
        "image": {"switch": {"ldc": "on"}}
    }
    assert section_params("image", "switch", {"ldc": "on"}, 2) == lens_params(
        "image", "switch", {"ldc": "on"}, 2
    )


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (
            {
                CHILD_DEVICES.key: {
                    CHILD_LIST_KEY: [
                        {"device_id": "0B" * 20, "category": "camera"},
                        {"device_id": "0C" * 20},
                        {"device_id": 7},
                        {"category": "camera"},
                        "0D" * 20,
                    ]
                }
            },
            frozenset({"0B" * 20, "0C" * 20}),
        ),
        ({CHILD_DEVICES.key: {CHILD_LIST_KEY: []}}, frozenset()),
        ({CHILD_DEVICES.key: {CHILD_LIST_KEY: None}}, None),
        ({CHILD_DEVICES.key: {}}, None),
        ({LED.key: {"led": {}}}, None),
    ],
)
def test_child_ids(
    values: dict[str, JsonObject], expected: frozenset[str] | None
) -> None:
    """Test the identifiers of the cameras a hub lists, None without a list."""
    assert child_ids(TapoKasaSnapshot(info=HUB_INFO, values=values)) == expected
