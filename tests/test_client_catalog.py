"""Tests for the read catalogue of the Tapo / Kasa client.

Beside the declarations of the reads, the module holds the encoders of the
requests of hubs and their paired devices and the parsers of their answers.
The parsers are fed arbitrary JSON values by Hypothesis, since a device may
answer anything; the encoders are pinned on the wire form they send.
"""

import ast
from collections.abc import Iterator
from itertools import combinations, pairwise
from json import dumps, loads
import math
from pathlib import Path
import re
from typing import Any, Final

from custom_components.tapo_kasa.client import catalog
from custom_components.tapo_kasa.client.catalog import (
    ALARM_CONFIG,
    ALARM_INFO,
    CAMERA_QUERIES,
    CHILD_CATEGORIES,
    CHILD_COMPONENTS,
    CHILD_DEVICES,
    CHILD_ENTRY,
    CHILD_LIST_KEY,
    CHIME_ALARMS,
    CHIME_FW_DOWNLOAD,
    CHIME_TIME,
    COMPONENTS,
    CONNECTION,
    DEVICE_INFO,
    DIAGNOSTIC_QUERIES,
    DST,
    FIRMWARE_LATEST,
    FIRMWARE_STATUS,
    GENERAL_CAMERAS,
    GENERAL_ENTRY,
    GENERAL_LIST_PATH,
    HUB_SIREN_CONFIG,
    HUB_SIREN_STATUS,
    HUB_SIREN_TYPES,
    IMAGE,
    INTERNAL_QUERIES,
    IP_ADDRESS,
    LAST_ALARM,
    LATEST_TIMESTAMP,
    LED,
    LENS_KEY,
    LENS_QUERIES,
    LENS_SUFFIX,
    LISTED_DEVICES,
    MOTION_DETECTION,
    PATROL,
    PLAY_ALARM,
    PRESETS,
    SCAN_CATEGORIES,
    SIREN_STATUS,
    SMART_ALARM_CONFIG,
    SMART_ALARM_TYPES,
    SMART_AUTO_UPDATE,
    SMART_CHILD_CATEGORIES,
    SMART_CHILD_COMPONENTS,
    SMART_CHILD_DEVICES,
    SMART_CHILD_INFO,
    SMART_CLOUD,
    SMART_COMPONENTS,
    SMART_DEVICE_LOAD,
    SMART_DOUBLE_CLICK,
    SMART_FW_DOWNLOAD,
    SMART_INFO,
    SMART_LATEST_FW,
    SMART_LED,
    SMART_QUERIES,
    SMART_TEMP_CORRECTION,
    SMART_TIME,
    SMART_TRACK,
    SMART_USAGE,
    STOP_ALARM,
    TAMPER_DETECTION,
    TIMEZONE,
    UNREFRESHED_QUERIES,
    WHITE_LAMP_STATUS,
    TapoKasaReadMoment,
    alarm_volume,
    child_ids,
    child_lock,
    general_list,
    lens_params,
    nest,
    on_off,
    play_alarm,
    rewrite,
    scan_add,
    scan_categories,
    scan_poll,
    scan_start,
    section_params,
    set_clock,
    trigger_logs,
    trigger_page,
    unpair,
    valve_settings,
    write_request,
)
from custom_components.tapo_kasa.client.const import MAX_CHILDREN
from custom_components.tapo_kasa.client.models import (
    LENSED_KINDS,
    SUB_GHZ_KINDS,
    JsonObject,
    TapoKasaAlarmVolume,
    TapoKasaChildList,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    TapoKasaTriggerLog,
    category_kind,
    collect_entries,
)
from hypothesis import given, strategies as st
import pytest

from .fake_device import general_without_list
from .strategies import COMPARABLE_VALUES, JSON_VALUES, LIST_ITEMS

# Every read the module declares, by the name of its constant.
DECLARED: Final = {
    name: value for name, value in vars(catalog).items() if type(value) is TapoKasaQuery
}

# Suffix of the constants of the module that name a component, which is no
# member of the wire and may be spelled like one.
COMPONENT_SUFFIX: Final = "_COMPONENT"

# Members and methods of the wire the module names as text, by their text.
NAMED_MEMBERS: Final = {
    value: name
    for name, value in vars(catalog).items()
    if type(value) is str
    and name.isupper()
    and not name.startswith("_")
    and not name.endswith(COMPONENT_SUFFIX)
}

# Runs of several texts the module names, paths of members among them, by
# their texts.
NAMED_PATHS: Final = {
    value: name
    for name, value in vars(catalog).items()
    if type(value) is tuple
    and len(value) > 1
    and all(type(member) is str for member in value)
    and name.isupper()
    and not name.startswith("_")
}

# Components the module names: those its reads are gated on, and those its
# constants name.
NAMED_COMPONENTS: Final = {
    component
    for query in DECLARED.values()
    for component in (query.component, *query.alternatives)
    if component is not None
} | {value for name, value in vars(catalog).items() if name.endswith(COMPONENT_SUFFIX)}

# Modules of the integration other than the catalog, those of the client
# included.
OTHER_MODULES: Final = sorted(
    module
    for module in Path(catalog.__file__).parents[1].rglob("*.py")
    if module != Path(catalog.__file__)
)

# Keywords of an entity description that name the entity rather than a member.
ENTITY_NAMES: Final = frozenset({"key", "translation_key"})

# Identity of the synthetic hub whose snapshots the accessors read.
HUB_INFO: Final = TapoKasaDeviceInfo(
    device_id="0A" * 20,
    mac="02:00:00:00:02:00",
    model="H200",
    name="Hall hub",
    device_type="SMART.TAPOHUB",
    kind=TapoKasaDeviceKind.HUB,
    dialect=TapoKasaDialect.CAMERA,
    hw_version="1.0",
    sw_version="1.0.0",
)

# MAC address a chime names a paired doorbell by in these tests.
DOORBELL: Final = "02-00-00-00-D2-01"

# Kinds of device that speak the camera vocabulary.
CAMERA_KINDS: Final = LENSED_KINDS | {TapoKasaDeviceKind.HUB}

# Kinds of device that speak the SMART vocabulary.
SMART_KINDS: Final = SUB_GHZ_KINDS | {
    TapoKasaDeviceKind.HUB,
    TapoKasaDeviceKind.CHIME,
}

# Valid entries of a trigger log as a hub lists them.
LOG_ENTRY: Final = st.fixed_dictionaries(
    {
        "id": st.integers(min_value=1, max_value=2**40),
        "event": st.sampled_from(["motion", "open", "close", "singleClick"]),
        "timestamp": st.integers(min_value=0, max_value=LATEST_TIMESTAMP),
    }
)


def _kinds(query: TapoKasaQuery) -> frozenset[TapoKasaDeviceKind]:
    """Return the kinds of device a read of the camera vocabulary applies to."""
    return CAMERA_KINDS if query.kinds is None else query.kinds


def test_every_read_is_grouped_once() -> None:
    """Test that each declared read sits in exactly one tuple."""
    grouped = [*CAMERA_QUERIES, *SMART_QUERIES, *UNREFRESHED_QUERIES]

    assert len(grouped) == len({id(query) for query in grouped})
    assert {id(query) for query in grouped} == {
        id(query) for query in DECLARED.values()
    }
    assert UNREFRESHED_QUERIES == {
        COMPONENTS: TapoKasaReadMoment.CONNECTION,
        SMART_COMPONENTS: TapoKasaReadMoment.CONNECTION,
        CHILD_CATEGORIES: TapoKasaReadMoment.PAIRING,
        SMART_CHILD_CATEGORIES: TapoKasaReadMoment.PAIRING,
        CHILD_ENTRY: TapoKasaReadMoment.NEVER,
        GENERAL_ENTRY: TapoKasaReadMoment.NEVER,
    }


def test_reads_out_of_the_refresh_tell_their_moment() -> None:
    """Test that a read kept out of the refresh has a moment instead of an interval.

    No such read waits for an interval, which only reads of a refresh do,
    and every moment is the moment of one of them.
    """
    assert {query.interval for query in UNREFRESHED_QUERIES} == {None}
    assert set(UNREFRESHED_QUERIES.values()) == set(TapoKasaReadMoment)


def test_reads_kept_beside_the_entities() -> None:
    """Test the reads used by the integration itself or by diagnostics alone."""
    declared = set(DECLARED.values())

    assert declared >= INTERNAL_QUERIES | DIAGNOSTIC_QUERIES
    assert not INTERNAL_QUERIES & DIAGNOSTIC_QUERIES
    assert set(UNREFRESHED_QUERIES) - {CHILD_ENTRY} <= INTERNAL_QUERIES
    assert {DST} == DIAGNOSTIC_QUERIES
    assert {TIMEZONE, CHILD_ENTRY, SMART_CHILD_DEVICES} <= INTERNAL_QUERIES
    assert IP_ADDRESS not in INTERNAL_QUERIES | DIAGNOSTIC_QUERIES


def test_intervals() -> None:
    """Test that the slow reads of the SMART vocabulary wait between refreshes.

    A read without an interval is sent at every refresh; the readings of a
    paired device come with the list of its hub instead.
    """
    assert {query.interval for query in CAMERA_QUERIES} == {None}
    assert {query.key: query.interval for query in SMART_QUERIES} == {
        SMART_INFO.key: None,
        SMART_CHILD_DEVICES.key: None,
        SMART_CHILD_COMPONENTS.key: None,
        "chime_pairs": None,
        SMART_ALARM_CONFIG.key: 3600.0,
        SMART_ALARM_TYPES.key: 86400.0,
        SMART_LED.key: 3600.0,
        SMART_CLOUD.key: 3600.0,
        SMART_TIME.key: 3600.0,
        CHIME_TIME.key: None,
        SMART_LATEST_FW.key: 86400.0,
        SMART_FW_DOWNLOAD.key: 3600.0,
        CHIME_FW_DOWNLOAD.key: None,
        SMART_AUTO_UPDATE.key: 3600.0,
        SMART_DEVICE_LOAD.key: 3600.0,
        SMART_DOUBLE_CLICK.key: 3600.0,
        SMART_USAGE.key: 600.0,
        SMART_CHILD_INFO.key: 600.0,
        SMART_TEMP_CORRECTION.key: 86400.0,
        CHIME_ALARMS.key: None,
    }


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


def _texts(module: Path) -> Iterator[str]:
    """Return the texts a module spells, apart from the names of its entities."""
    tree = ast.parse(module.read_text(), filename=str(module))
    names = {
        id(keyword.value)
        for keyword in ast.walk(tree)
        if isinstance(keyword, ast.keyword) and keyword.arg in ENTITY_NAMES
    }
    return (
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in names
    )


def test_members_are_named_through_the_catalog() -> None:
    """Test that no other module spells a member or a method the catalog names.

    A member spelled again elsewhere would be left behind by a change of its
    spelling here, and the entity reading it would go unknown. The key of an
    entity names the entity, not the member it reads, and may match one.
    """
    assert not {
        (module.name, NAMED_MEMBERS[text])
        for module in OTHER_MODULES
        for text in _texts(module)
        if text in NAMED_MEMBERS
    }


def _paths(module: Path) -> Iterator[str]:
    """Return the names of the runs of texts of the catalog a module spells again.

    A run is spelled text by text inside a tuple, or among the arguments of
    a call such as the accessor of a snapshot, which takes a path member by
    member.
    """
    for node in ast.walk(ast.parse(module.read_text(), filename=str(module))):
        match node:
            case ast.Tuple(elts=items) | ast.Call(args=items):
                texts = tuple(
                    item.value if isinstance(item, ast.Constant) else None
                    for item in items
                )
                yield from (
                    name
                    for path, name in NAMED_PATHS.items()
                    if any(
                        texts[start : start + len(path)] == path
                        for start in range(len(texts))
                    )
                )


def test_paths_are_named_through_the_catalog() -> None:
    """Test that no other module spells again a path the catalog names.

    A path spelled again elsewhere would be left behind by a change of the
    layout of its read, and the entity reading it would go unavailable.
    """
    assert NAMED_PATHS[catalog.PRESET_LIST] == "PRESET_LIST"
    assert not {
        (module.name, name) for module in OTHER_MODULES for name in _paths(module)
    }


def _components(module: Path) -> Iterator[str]:
    """Return the components a module spells where it gates on or tests one.

    A module gates an entity description on a component, tests whether the
    components of a device hold one, or reads the version of one from them.
    """
    for node in ast.walk(ast.parse(module.read_text(), filename=str(module))):
        match node:
            case (
                ast.keyword(arg="component", value=ast.Constant(value=str() as text))
                | ast.Compare(
                    left=ast.Constant(value=str() as text),
                    ops=[ast.In() | ast.NotIn()],
                    comparators=[
                        ast.Name(id="components") | ast.Attribute(attr="components")
                    ],
                )
                | ast.Call(
                    func=ast.Attribute(
                        attr="get",
                        value=ast.Name(id="components")
                        | ast.Attribute(attr="components"),
                    ),
                    args=[ast.Constant(value=str() as text), *_],
                )
            ):
                yield text


def test_components_are_named_through_the_catalog() -> None:
    """Test that no other module spells a component the catalog names.

    A component spelled again where an entity description gates on it or a
    module tests it would be left behind by a change of its spelling here,
    and the entity would no longer be created.
    """
    assert not {
        (module.name, text)
        for module in OTHER_MODULES
        for text in _components(module)
        if text in NAMED_COMPONENTS
    }


def test_parameters_are_json() -> None:
    """Test that the parameters of every read survive serialisation."""
    assert all(
        dumps(query.params) for query in DECLARED.values() if query.params is not None
    )


@pytest.mark.parametrize(
    ("queries", "methods"),
    [
        (
            CAMERA_QUERIES,
            {
                "getAlertConfig",
                "getLastAlarmInfo",
                "getSirenStatus",
                "getSirenTypeList",
            },
        ),
        (
            SMART_QUERIES,
            {"get_device_info", "get_device_time", "get_fw_download_state"},
        ),
    ],
    ids=["camera", "smart"],
)
def test_reads_sharing_a_method_differ_by_parameters_or_device(
    queries: tuple[TapoKasaQuery, ...], methods: set[str]
) -> None:
    """Test that two reads of one wire method never ask the same of one device.

    In the SMART vocabulary the identity of a device reached directly and the
    state of a paired radiator valve are both read by one method, and so are
    the clock of a hub and the one of a chime, and the firmware download of
    a hub or a paired device and the one of a chime, at their own pace.
    """
    shared = [
        (first, second)
        for first, second in combinations(queries, 2)
        if first.method == second.method
    ]

    assert {first.method for first, _ in shared} == methods
    assert all(
        first.params != second.params
        or not _kinds(first) & _kinds(second)
        or (
            not (first.root and second.root)
            and not (first.children and second.children)
        )
        for first, second in shared
    )


def test_vocabularies_do_not_mix() -> None:
    """Test that each vocabulary reads only the kinds of device that speak it.

    A hub speaks either, by its model: a camera hub is read with the camera
    vocabulary, a SMART hub with the other.
    """
    assert all(
        query.kinds is not None and query.kinds <= SMART_KINDS
        for query in SMART_QUERIES
    )
    assert all(_kinds(query) <= CAMERA_KINDS for query in CAMERA_QUERIES)
    assert SMART_QUERIES[0] is SMART_INFO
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
        (catalog.ALERT_CONFIG, None, {"camera", "doorbell"}, False),
        (catalog.ALERT_CONFIG_BASIC, None, {"camera", "doorbell"}, False),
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
        (CHILD_CATEGORIES, "childQuickSetup", {"hub"}, False),
        (SMART_INFO, None, {"hub", "chime"}, False),
        (SMART_COMPONENTS, None, None, False),
        (SMART_CHILD_DEVICES, None, {"hub"}, False),
        (SMART_CHILD_COMPONENTS, None, {"hub"}, False),
        (SMART_CHILD_CATEGORIES, "child_quick_setup", {"hub"}, False),
        (SMART_ALARM_CONFIG, "alarm", {"hub"}, False),
        (SMART_ALARM_TYPES, "alarm", {"hub", "chime"}, False),
        (SMART_LED, "led", {"hub"}, False),
        (SMART_CLOUD, "cloud_connect", SMART_KINDS, True),
        (SMART_TIME, None, {"hub"}, False),
        (CHIME_TIME, None, {"chime"}, False),
        (SMART_LATEST_FW, "firmware", SMART_KINDS, True),
        (SMART_FW_DOWNLOAD, "firmware", SMART_KINDS - {"chime"}, True),
        (CHIME_FW_DOWNLOAD, None, {"chime"}, False),
        (SMART_AUTO_UPDATE, "firmware", {"hub", "chime"}, False),
        (SMART_DEVICE_LOAD, "device_load", {"hub"}, False),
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


@pytest.mark.parametrize(
    ("query", "component", "kinds"),
    [
        (CHILD_ENTRY, None, SUB_GHZ_KINDS),
        (SMART_DOUBLE_CLICK, "double_click", {"button"}),
        (SMART_USAGE, None, {"switch"}),
        (SMART_CHILD_INFO, "boost_mode", {"thermostat"}),
        (SMART_TEMP_CORRECTION, "temperature_correction", {"thermostat"}),
    ],
)
def test_conditions_of_a_read_of_paired_devices(
    query: TapoKasaQuery, component: str | None, kinds: set[str]
) -> None:
    """Test the reads sent to a paired device only, through its hub."""
    assert query.component == component
    assert query.kinds == kinds
    assert query.children is True
    assert query.root is False


@pytest.mark.parametrize(
    ("query", "alternatives", "ungated"),
    [
        (SMART_ALARM_TYPES, set(), {"chime"}),
        (SMART_LATEST_FW, set(), {"chime"}),
        (SMART_FW_DOWNLOAD, set(), set()),
        (SMART_CHILD_INFO, {"holdon_mode", "smart_control_schedule"}, set()),
        (SMART_ALARM_CONFIG, set(), set()),
        (SMART_AUTO_UPDATE, set(), set()),
    ],
)
def test_gate_of_a_read(
    query: TapoKasaQuery, alternatives: set[str], ungated: set[str]
) -> None:
    """Test the components a read accepts in place of its own, and the kinds it spares."""
    assert query.alternatives == alternatives
    assert query.ungated == ungated


def test_gates_are_consistent() -> None:
    """Test that only a gated read has alternatives or spares kinds it applies to."""
    assert [
        name
        for name, query in DECLARED.items()
        if (query.alternatives or query.ungated)
        and (
            query.component is None
            or query.component in query.alternatives
            or query.kinds is None
            or not query.ungated < query.kinds
        )
    ] == []


def test_child_entry_is_the_child_list() -> None:
    """Test that the entry of a paired device is named after the list it comes from."""
    assert CHILD_ENTRY.method == SMART_CHILD_DEVICES.method
    assert CHILD_ENTRY.params is None
    assert CHILD_ENTRY not in SMART_QUERIES


def test_cameras_a_hub_lists_apart() -> None:
    """Test the read of the cameras a camera hub lists apart from its child list.

    The hub is asked for the list in full, as the parameters name it, and
    only when it announces the component; the entries are never read again,
    since the devices they stand for answer nothing of their own.
    """
    assert GENERAL_CAMERAS.method == "getGeneralDeviceList"
    assert GENERAL_CAMERAS.params == nest(*GENERAL_LIST_PATH, value={})
    assert GENERAL_LIST_PATH == ("general_camera_manage", "paired_general_device_list")
    assert GENERAL_CAMERAS.component == "generalCameraManage"
    assert GENERAL_CAMERAS.kinds == {TapoKasaDeviceKind.HUB}
    assert not GENERAL_CAMERAS.children
    assert GENERAL_CAMERAS.interval is None
    assert (GENERAL_ENTRY.method, GENERAL_ENTRY.params) == (
        GENERAL_CAMERAS.method,
        None,
    )
    assert GENERAL_ENTRY.kinds == LENSED_KINDS
    assert not GENERAL_ENTRY.root
    assert {GENERAL_CAMERAS, GENERAL_ENTRY} <= INTERNAL_QUERIES
    assert CAMERA_QUERIES.index(GENERAL_CAMERAS) > CAMERA_QUERIES.index(CHILD_DEVICES)


def test_lists_of_devices() -> None:
    """Test that every list of the devices a hub stands for is named once."""
    assert LISTED_DEVICES == (
        (CHILD_DEVICES, (CHILD_LIST_KEY,)),
        (SMART_CHILD_DEVICES, (CHILD_LIST_KEY,)),
        (GENERAL_CAMERAS, GENERAL_LIST_PATH),
    )


def test_firmware_reads() -> None:
    """Test the reads of the firmware offered to a device and of its installation.

    The offer of a camera is read from its own section of the module that
    also holds the update state, with the section named in a list. A chime
    has a read of its download of its own, which no other device gets.
    """
    assert FIRMWARE_LATEST.method == "getCloudConfig"
    assert FIRMWARE_LATEST.params == {"cloud_config": {"name": ["upgrade_info"]}}
    assert CAMERA_QUERIES.index(FIRMWARE_LATEST) == (
        CAMERA_QUERIES.index(FIRMWARE_STATUS) + 1
    )
    assert (SMART_LATEST_FW.method, SMART_FW_DOWNLOAD.method) == (
        "get_latest_fw",
        "get_fw_download_state",
    )
    assert SMART_LATEST_FW.params is SMART_FW_DOWNLOAD.params is None
    assert CHIME_FW_DOWNLOAD.method == SMART_FW_DOWNLOAD.method
    assert CHIME_FW_DOWNLOAD.params is None
    assert CHIME_FW_DOWNLOAD.kinds == {TapoKasaDeviceKind.CHIME}
    assert TapoKasaDeviceKind.CHIME not in (SMART_FW_DOWNLOAD.kinds or ())


def test_paged_reads_start_at_the_first_element() -> None:
    """Test that the lists of a hub are asked from their first element."""
    assert CHILD_DEVICES.params == {"childControl": {"start_index": 0}}
    assert CHILD_COMPONENTS.params == CHILD_DEVICES.params
    assert CHILD_DEVICES.method != CHILD_COMPONENTS.method
    assert SMART_CHILD_DEVICES.params == {"start_index": 0}
    assert SMART_CHILD_COMPONENTS.params == SMART_CHILD_DEVICES.params
    assert SMART_CHILD_DEVICES.method != SMART_CHILD_COMPONENTS.method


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
        (
            {
                SMART_CHILD_DEVICES.key: {
                    CHILD_LIST_KEY: [{"device_id": "0E" * 20}, {"device_id": None}]
                }
            },
            frozenset({"0E" * 20}),
        ),
        (
            {
                CHILD_DEVICES.key: {CHILD_LIST_KEY: None},
                SMART_CHILD_DEVICES.key: {CHILD_LIST_KEY: []},
            },
            frozenset(),
        ),
        (
            {
                CHILD_DEVICES.key: {CHILD_LIST_KEY: [{"device_id": "0B" * 20}]},
                SMART_CHILD_DEVICES.key: {CHILD_LIST_KEY: [{"device_id": "0E" * 20}]},
            },
            frozenset({"0B" * 20, "0E" * 20}),
        ),
        (
            {
                GENERAL_CAMERAS.key: nest(
                    *GENERAL_LIST_PATH,
                    value=[{"device_id": "0F" * 20}, {"device_id": 3}, "0F"],
                )
            },
            frozenset({"0F" * 20}),
        ),
        ({GENERAL_CAMERAS.key: nest(*GENERAL_LIST_PATH, value=[])}, frozenset()),
        ({GENERAL_CAMERAS.key: nest(GENERAL_LIST_PATH[0], value={})}, None),
        (
            {
                CHILD_DEVICES.key: {
                    CHILD_LIST_KEY: [{"device_id": "0B" * 20}, {"device_id": "0F" * 20}]
                },
                GENERAL_CAMERAS.key: nest(
                    *GENERAL_LIST_PATH, value=[{"device_id": "0F" * 20}]
                ),
            },
            frozenset({"0B" * 20, "0F" * 20}),
        ),
        (
            {
                CHILD_DEVICES.key: {CHILD_LIST_KEY: None},
                GENERAL_CAMERAS.key: nest(
                    *GENERAL_LIST_PATH, value=[{"device_id": "0F" * 20}]
                ),
            },
            frozenset({"0F" * 20}),
        ),
    ],
)
def test_child_ids(
    values: dict[str, JsonObject], expected: frozenset[str] | None
) -> None:
    """Test the identifiers of the devices a hub lists, None without a list.

    A hub may hold several lists, whose devices are all its devices.
    """
    assert child_ids(TapoKasaSnapshot(info=HUB_INFO, values=values)) == expected


@pytest.mark.parametrize(
    ("values", "children", "apart"),
    [
        (
            {
                CHILD_DEVICES.key: {
                    CHILD_LIST_KEY: [{"device_id": "0B" * 20}, {"device_id": "0F" * 20}]
                },
                GENERAL_CAMERAS.key: nest(
                    *GENERAL_LIST_PATH, value=[{"device_id": "0F" * 20}]
                ),
            },
            frozenset({"0B" * 20, "0F" * 20}),
            frozenset({"0F" * 20}),
        ),
        (
            {
                CHILD_DEVICES.key: {CHILD_LIST_KEY: None},
                GENERAL_CAMERAS.key: nest(
                    *GENERAL_LIST_PATH, value=[{"device_id": "0F" * 20}]
                ),
            },
            None,
            frozenset({"0F" * 20}),
        ),
        (
            {SMART_CHILD_DEVICES.key: {CHILD_LIST_KEY: [{"device_id": "0E" * 20}]}},
            frozenset({"0E" * 20}),
            None,
        ),
    ],
)
def test_child_ids_of_one_list(
    values: dict[str, JsonObject],
    children: frozenset[str] | None,
    apart: frozenset[str] | None,
) -> None:
    """Test the identifiers of the devices one list of a hub holds, None without it.

    The child list of either dialect is one list, the cameras a camera hub
    lists apart the other, each read alone whatever the other holds.
    """
    snapshot = TapoKasaSnapshot(info=HUB_INFO, values=values)

    assert child_ids(snapshot, general=False) == children
    assert child_ids(snapshot, general=True) == apart


# Identifier of a camera a hub lists apart, in these tests.
GENERAL_ID: Final = "0F" * 20

# Members of the entry of a camera a hub lists apart, beside its identifier.
GENERAL_MEMBERS: Final = {"alias": "Garden", "category": "camera"}

# Names of the members of an answer about the cameras a hub lists apart,
# often those of the section of these cameras and of their list.
GENERAL_NAMES: Final = st.sampled_from(GENERAL_LIST_PATH) | st.text(max_size=24)


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (
            nest(
                *GENERAL_LIST_PATH, value=[{"device_id": GENERAL_ID, **GENERAL_MEMBERS}]
            ),
            ({"device_id": GENERAL_ID, **GENERAL_MEMBERS},),
        ),
        (nest(*GENERAL_LIST_PATH, value=[]), ()),
        ({"general_camera_manage": {}}, ()),
        (general_without_list(), ()),
    ],
)
def test_general_list(result: JsonObject, expected: tuple[JsonObject, ...]) -> None:
    """Test a list of the cameras a hub lists apart, read in full.

    A section of these cameras that leaves the list out stands for an empty
    list.
    """
    assert general_list(result) == TapoKasaChildList(entries=expected, complete=True)


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        (
            [{"device_id": GENERAL_ID}, {"device_id": 7}],
            ({"device_id": GENERAL_ID}, {"device_id": 7}),
        ),
        (
            [{"device_id": None}, {"device_id": GENERAL_ID}],
            ({"device_id": None}, {"device_id": GENERAL_ID}),
        ),
        ([{"device_id": GENERAL_ID}, GENERAL_ID], ({"device_id": GENERAL_ID},)),
        ([{"alias": "Garden"}, {"alias": "Garden"}], ({"alias": "Garden"},) * 2),
        (
            [{"device_id": GENERAL_ID}, {"device_id": GENERAL_ID, "alias": "Porch"}],
            ({"device_id": GENERAL_ID},),
        ),
        (
            [{"device_id": GENERAL_ID, "alias": "Porch"}, {"device_id": GENERAL_ID}],
            ({"device_id": GENERAL_ID, "alias": "Porch"},),
        ),
    ],
)
def test_general_list_incomplete(
    items: list[Any], expected: tuple[JsonObject, ...]
) -> None:
    """Test that a list with an element naming no device of its own is incomplete.

    Every object is kept, in its place, so that one naming no device by a
    text reaches the check of the identifiers, and the first one of a
    device listed twice stands for it, as in the child list.
    """
    assert general_list(nest(*GENERAL_LIST_PATH, value=items)) == TapoKasaChildList(
        entries=expected, complete=False
    )


@pytest.mark.parametrize(
    "result",
    [
        {},
        {"general_camera_manage": []},
        {"general_camera_manage": "list"},
        {"general_camera_manage": None},
        nest(*GENERAL_LIST_PATH, value={}),
        nest(*GENERAL_LIST_PATH, value=None),
        nest(*GENERAL_LIST_PATH, value="list"),
        {"paired_general_device_list": [{"device_id": GENERAL_ID}]},
    ],
)
def test_general_list_without_a_list(result: JsonObject) -> None:
    """Test that an answer without a list tells nothing of the cameras.

    So does an answer without the section of the cameras, or whose list
    member is no list.
    """
    assert general_list(result) is None


def test_general_list_is_bounded() -> None:
    """Test that a list longer than the bound is cut there and incomplete."""
    items = [{"device_id": f"{index:040X}"} for index in range(MAX_CHILDREN + 1)]
    listed = general_list(nest(*GENERAL_LIST_PATH, value=items))

    assert listed is not None
    assert listed.entries == tuple(items[:MAX_CHILDREN])
    assert not listed.complete


@given(
    st.dictionaries(
        GENERAL_NAMES,
        COMPARABLE_VALUES
        | st.dictionaries(GENERAL_NAMES, COMPARABLE_VALUES, max_size=3),
        max_size=3,
    )
)
def test_general_list_of_any_answer(result: JsonObject) -> None:
    """Test that any answer gives a list or None without raising.

    Only a section of the cameras that holds a list, or leaves it out, gives
    one, empty and complete in the latter case.
    """
    section, member = GENERAL_LIST_PATH
    listed = general_list(result)
    held = result.get(section)

    assert (listed is None) is not (
        isinstance(held, dict) and isinstance(held.get(member, []), list)
    )
    if isinstance(held, dict) and member not in held:
        assert listed == TapoKasaChildList(entries=(), complete=True)


@given(st.lists(LIST_ITEMS, max_size=8))
def test_general_list_of_any_elements(items: list[Any]) -> None:
    """Test that the elements of a list of any elements are gathered as those of a child list.

    The list holds the entries collect_entries gathers from all its
    elements, whose laws the tests of the models check, and is complete
    exactly when they are sound.
    """
    entries: list[JsonObject] = []
    sound = collect_entries(items, entries, set())

    assert general_list(nest(*GENERAL_LIST_PATH, value=items)) == TapoKasaChildList(
        entries=tuple(entries), complete=sound
    )


@pytest.mark.parametrize(
    ("level", "volume"),
    [
        (-1.0, TapoKasaAlarmVolume.MUTE),
        (0.0, TapoKasaAlarmVolume.MUTE),
        (math.nan, TapoKasaAlarmVolume.MUTE),
        (-math.inf, TapoKasaAlarmVolume.MUTE),
        (math.ulp(0.0), TapoKasaAlarmVolume.LOW),
        (1e-9, TapoKasaAlarmVolume.LOW),
        (1 / 3, TapoKasaAlarmVolume.LOW),
        (math.nextafter(1 / 3, math.inf), TapoKasaAlarmVolume.NORMAL),
        (1 / 3 + 1e-9, TapoKasaAlarmVolume.NORMAL),
        (2 / 3, TapoKasaAlarmVolume.NORMAL),
        (math.nextafter(2 / 3, math.inf), TapoKasaAlarmVolume.HIGH),
        (2 / 3 + 1e-9, TapoKasaAlarmVolume.HIGH),
        (1.0, TapoKasaAlarmVolume.HIGH),
        (7.0, TapoKasaAlarmVolume.HIGH),
        (math.inf, TapoKasaAlarmVolume.HIGH),
    ],
)
def test_alarm_volume(level: float, volume: TapoKasaAlarmVolume) -> None:
    """Test the volume each third of the scale stands for, a bound in the lower one."""
    assert alarm_volume(level) is volume


@given(st.floats(), st.floats())
def test_alarm_volume_grows_with_the_level(first: float, second: float) -> None:
    """Test that a higher level never gives a lower volume."""
    order = list(TapoKasaAlarmVolume)
    low, high = sorted((first, second)) if not math.isnan(first + second) else (0, 0)

    assert order.index(alarm_volume(low)) <= order.index(alarm_volume(high))


def test_play_alarm() -> None:
    """Test that the siren is sounded with its three members, the tone when it has one.

    Only a hub without a listed sound to name is sent no tone.
    """
    assert play_alarm(volume=TapoKasaAlarmVolume.LOW, duration=0, tone=None).params == {
        "alarm_volume": "low",
        "alarm_duration": 0,
    }
    request = play_alarm(volume=TapoKasaAlarmVolume.HIGH, duration=600, tone="Alarm 1")

    assert request.method == PLAY_ALARM == "play_alarm"
    assert request.params == {
        "alarm_volume": "high",
        "alarm_duration": 600,
        "alarm_type": "Alarm 1",
    }
    assert dumps(request.params) == (
        '{"alarm_volume": "high", "alarm_duration": 600, "alarm_type": "Alarm 1"}'
    )
    assert (STOP_ALARM.method, STOP_ALARM.params) == ("stop_alarm", None)


def test_rewrite_sends_the_whole_object() -> None:
    """Test that a settings object is written whole, with its changes."""
    current = {"led_rule": "always", "night_mode": {"start": 1200}}
    request = rewrite("set_led_info", current, led_rule="never")

    assert request.method == "set_led_info"
    assert request.params == {"led_rule": "never", "night_mode": {"start": 1200}}
    assert current["led_rule"] == "always"


@pytest.mark.parametrize(
    ("target", "heating", "params"),
    [
        (21.5, None, {"target_temp": 21.5}),
        (None, False, {"frost_protection_on": True}),
        (None, True, {"frost_protection_on": False}),
        (18, True, {"target_temp": 18, "frost_protection_on": False}),
        (None, None, {}),
    ],
)
def test_valve_settings(
    target: float | None, heating: bool | None, params: dict[str, Any]
) -> None:
    """Test that heating off is the frost protection of a valve."""
    request = valve_settings(target=target, heating=heating)

    assert request.method == "set_device_info"
    assert request.params == params


@pytest.mark.parametrize("enabled", [True, False])
def test_child_lock(enabled: bool) -> None:
    """Test the request of its own that locks the controls of a valve."""
    request = child_lock(enabled)

    assert (request.method, request.params) == (
        "set_child_protection",
        {"enable": enabled},
    )


@pytest.mark.parametrize(
    ("current", "params"),
    [
        ({}, {"timestamp": 1_798_000_000}),
        (
            {"time_diff": 60, "region": "Europe/Paris", "timestamp": 1},
            {"timestamp": 1_798_000_000, "time_diff": 60, "region": "Europe/Paris"},
        ),
        ({"time_diff": -300}, {"timestamp": 1_798_000_000, "time_diff": -300}),
    ],
)
def test_set_clock(current: dict[str, Any], params: dict[str, Any]) -> None:
    """Test that only the time of a clock changes."""
    request = set_clock(1_798_000_000, current)

    assert request.method == "set_device_time"
    assert request.params == params


def test_trigger_logs() -> None:
    """Test the request of a page of a trigger log."""
    request = trigger_logs(0, 10)

    assert request.method == "get_trigger_logs"
    assert request.params == {"start_id": 0, "page_size": 10}


def test_trigger_page() -> None:
    """Test a page with entries out of order, a repeated one and broken ones."""
    page = trigger_page(
        {
            "start_id": 12,
            "sum": 30,
            "logs": [
                {"id": 11, "event": "open", "timestamp": 1_798_000_010},
                {"id": 12, "event": "close", "timestamp": 1_798_000_020},
                {"id": 11, "event": "close", "timestamp": 1_798_000_000},
                {
                    "id": 10,
                    "event": "rotation",
                    "timestamp": 1_798_000_000,
                    "params": {"rotate_deg": 30},
                },
                {"id": 0, "event": "open", "timestamp": 1},
                {"id": True, "event": "open", "timestamp": 1},
                {"id": 9, "event": "", "timestamp": 1},
                {"id": 8, "event": 3, "timestamp": 1},
                {"id": 7, "event": "open", "timestamp": -1},
                {"id": 6, "event": "open", "timestamp": 1.5},
                {"id": 5, "event": "open"},
                ["open"],
            ],
        }
    )

    assert page is not None
    assert (page.newest, page.total) == (12, 30)
    assert page.logs == (
        TapoKasaTriggerLog(log_id=12, event="close", timestamp=1_798_000_020),
        TapoKasaTriggerLog(log_id=11, event="open", timestamp=1_798_000_010),
        TapoKasaTriggerLog(
            log_id=10,
            event="rotation",
            timestamp=1_798_000_000,
            params={"rotate_deg": 30},
        ),
    )


@pytest.mark.parametrize(
    ("timestamp", "kept"),
    [
        pytest.param(LATEST_TIMESTAMP, True, id="latest"),
        pytest.param(LATEST_TIMESTAMP + 1, False, id="after_the_latest"),
        pytest.param(10**400, False, id="hundreds_of_digits"),
    ],
)
def test_trigger_page_bounds_timestamps(timestamp: int, kept: bool) -> None:
    """Test that an entry stamped after the latest time a device reports is left out.

    An entry stamped with hundreds of digits, which JSON carries, is left out
    as well, and the rest of the page is kept.
    """
    page = trigger_page(
        loads(
            dumps(
                {
                    "start_id": 2,
                    "sum": 2,
                    "logs": [
                        {"id": 2, "event": "open", "timestamp": timestamp},
                        {"id": 1, "event": "close", "timestamp": 1_798_000_000},
                    ],
                }
            )
        )
    )

    assert page is not None
    assert [log.log_id for log in page.logs] == ([2, 1] if kept else [1])


@pytest.mark.parametrize(
    "result",
    [
        None,
        [],
        {},
        {"start_id": 1, "sum": 1},
        {"start_id": 1, "sum": 1, "logs": {}},
        {"start_id": -1, "sum": 1, "logs": []},
        {"start_id": 1, "sum": -1, "logs": []},
        {"start_id": "1", "sum": 1, "logs": []},
        {"start_id": 1, "sum": False, "logs": []},
    ],
)
def test_trigger_page_refused(result: object) -> None:
    """Test that a page without its list, newest entry or count is refused."""
    assert trigger_page(result) is None


def test_trigger_page_empty() -> None:
    """Test that a device without events answers an empty page."""
    page = trigger_page({"start_id": 0, "sum": 0, "logs": []})

    assert page is not None
    assert (page.logs, page.newest, page.total) == ((), 0, 0)


@given(COMPARABLE_VALUES)
def test_trigger_page_never_raises(result: object) -> None:
    """Test that any answer gives a page whose entries are newest first, or None."""
    page = trigger_page(result)

    assert page is None or all(
        first.log_id > second.log_id for first, second in pairwise(page.logs)
    )


@given(st.lists(LOG_ENTRY, max_size=12), st.randoms(use_true_random=False))
def test_trigger_page_keeps_every_valid_entry(
    entries: list[dict[str, Any]], random: Any
) -> None:
    """Test that valid entries in any order all come back, each identifier once."""
    shuffled = random.sample(entries, len(entries))
    first = {entry["id"]: entry for entry in reversed(shuffled)}
    page = trigger_page({"start_id": 0, "sum": len(entries), "logs": shuffled})

    assert page is not None
    assert [log.log_id for log in page.logs] == sorted(first, reverse=True)
    assert all(
        (log.event, log.timestamp, log.params)
        == (first[log.log_id]["event"], first[log.log_id]["timestamp"], {})
        for log in page.logs
    )


@pytest.mark.parametrize(
    ("result", "categories"),
    [
        (
            {
                "device_category_list": [
                    {"category": "subg.trv"},
                    {"category": "subg.trigger"},
                    {"category": "subg.trv"},
                    {"category": ""},
                    {"category": 3},
                    {},
                    "subg.plugswitch",
                    {"category": "subg.plugswitch"},
                ]
            },
            ("subg.trv", "subg.trigger", "subg.plugswitch"),
        ),
        ({"device_category_list": []}, ()),
        ({"device_category_list": {"category": "subg.trv"}}, ()),
        ({}, ()),
        (None, ()),
    ],
)
@pytest.mark.parametrize("dialect", list(TapoKasaDialect))
def test_scan_categories(
    result: object, categories: tuple[str, ...], dialect: TapoKasaDialect
) -> None:
    """Test the categories a hub can pair, in its order and each once."""
    assert scan_categories(result, dialect) == categories


@pytest.mark.parametrize(
    ("dialect", "categories"),
    [
        (
            TapoKasaDialect.CAMERA,
            ("camera", "subg.trigger", "subg.plugswitch"),
        ),
        (
            TapoKasaDialect.SMART,
            ("ipcamera", "subg.trigger", "camera", "subg.plugswitch"),
        ),
    ],
)
def test_scan_categories_of_cameras(
    dialect: TapoKasaDialect, categories: tuple[str, ...]
) -> None:
    """Test the name a camera hub searches cameras under, whichever it answers.

    A camera hub answers ipcamera and searches camera, once when it answers
    both names, where the first of them stands. A SMART hub keeps every name.
    """
    result = {
        "device_category_list": [
            {"category": "ipcamera"},
            {"category": "subg.trigger"},
            {"category": "camera"},
            {"category": "subg.plugswitch"},
        ]
    }

    assert scan_categories(result, dialect) == categories


@given(COMPARABLE_VALUES, st.sampled_from(TapoKasaDialect))
def test_scan_categories_never_raises(result: object, dialect: TapoKasaDialect) -> None:
    """Test that any answer gives distinct non-empty category names."""
    categories = scan_categories(result, dialect)

    assert len(categories) == len(set(categories))
    assert all(isinstance(category, str) and category for category in categories)


def test_scan_categories_default_to_sub_ghz() -> None:
    """Test that the categories searched by default are all sub-GHz ones."""
    assert all(category_kind(category) for category in SCAN_CATEGORIES)


# Entry a hub lists a device it found in a search with.
FOUND: Final = {"device_id": "0F" * 20, "category": "subg.trigger.button"}


@pytest.mark.parametrize(
    ("dialect", "requests"),
    [
        (
            TapoKasaDialect.SMART,
            [
                ("begin_scanning_child_device", None),
                (
                    "get_scan_child_device_list",
                    {
                        "scan_list": [
                            {"category": "subg.trv"},
                            {"category": "subg.trigger"},
                        ]
                    },
                ),
                (
                    "add_child_device_list",
                    {
                        "scan_status": "scanning",
                        "scan_wait_time": 28,
                        "child_device_list": [FOUND],
                    },
                ),
                (
                    "remove_child_device_list",
                    {"child_device_list": [{"device_id": "0F" * 20}]},
                ),
            ],
        ),
        (
            TapoKasaDialect.CAMERA,
            [
                (
                    "startScanChildDevice",
                    {"childControl": {"category": ["subg.trv", "subg.trigger"]}},
                ),
                (
                    "getScanChildDeviceList",
                    {"childControl": {"category": ["subg.trv", "subg.trigger"]}},
                ),
                (
                    "addScanChildDeviceList",
                    {"childControl": {"child_device_list": [FOUND]}},
                ),
                (
                    "removeChildDeviceList",
                    {"childControl": {"child_device_list": [{"device_id": "0F" * 20}]}},
                ),
            ],
        ),
    ],
)
def test_pairing_requests(
    dialect: TapoKasaDialect, requests: list[tuple[str, JsonObject | None]]
) -> None:
    """Test the requests of a pairing and of an unpairing in each dialect.

    A SMART hub takes the devices to pair back in the latest answer of its
    search, its list holding them alone; a camera hub takes the list alone.
    """
    categories = ("subg.trv", "subg.trigger")
    answer = {
        "scan_status": "scanning",
        "scan_wait_time": 28,
        "child_device_list": [FOUND, {"device_id": "1E" * 20}],
    }

    assert [
        (request.method, request.params)
        for request in (
            scan_start(dialect, categories),
            scan_poll(dialect, categories),
            scan_add(dialect, [FOUND], answer),
            unpair(dialect, "0F" * 20),
        )
    ] == requests
    assert all(
        dumps(request.params)
        for request in (
            scan_poll(dialect, categories),
            scan_add(dialect, [FOUND], answer),
        )
    )


def test_chime_alarm_settings_on_the_wire() -> None:
    """Test the members a chime reads and writes the settings of a doorbell under.

    The settings share their members with the siren of a hub.
    """
    assert (
        catalog.ALARM_SETTING_SOUND,
        catalog.ALARM_SETTING_VOLUME,
        catalog.ALARM_SETTING_DURATION,
        catalog.ALARM_SETTING_RING,
    ) == (("type",), ("volume",), ("duration",), ("on_off",))
    assert (CHIME_ALARMS.method, catalog.SET_CHIME_ALARM_CONFIG) == (
        "get_chime_alarm_configure",
        "set_chime_alarm_configure",
    )


def test_smart_setting_writes_on_the_wire() -> None:
    """Test the methods the settings of a device of the SMART vocabulary are written with."""
    assert (
        catalog.SET_DEVICE_INFO,
        catalog.SET_LED_INFO,
        catalog.SET_LED_OFF,
        catalog.SET_ALARM_CONFIG,
        catalog.SET_AUTO_UPDATE,
        catalog.SET_TEMPERATURE_UNIT,
    ) == (
        "set_device_info",
        "set_led_info",
        "set_led_off",
        "set_alarm_configure",
        "set_auto_update_info",
        "set_temperature_unit",
    )


def test_smart_reboot_on_the_wire() -> None:
    """Test the method a device of the SMART vocabulary is restarted with."""
    assert catalog.SMART_REBOOT == "device_reboot"


def test_quick_responses_on_the_wire() -> None:
    """Test the two forms of the read of the messages of a doorbell.

    The table of the messages is asked for first, then the bare section, and
    no other read has a second form.
    """
    assert (
        catalog.QUICK_RESPONSES.method,
        catalog.QUICK_RESPONSES.params,
        catalog.QUICK_RESPONSES.fallback_params,
    ) == (
        "getQuickRespList",
        {"quick_response": {"table": ["quick_resp_audio"]}},
        {"quick_response": {}},
    )
    assert [
        query.key
        for query in (*CAMERA_QUERIES, *SMART_QUERIES)
        if query.fallback_params is not None
    ] == ["quick_responses"]


def test_presets_on_the_wire() -> None:
    """Test that the presets are found where their read asks for them.

    The read names the module and the section that hold the parallel lists
    of identifiers and names, and the answer holds them at that path.
    """
    module, section = catalog.PRESET_LIST

    assert (module, section) == ("preset", "preset")
    assert (PRESETS.method, PRESETS.params) == (
        "getPresetConfig",
        {module: {"name": [section]}},
    )


@pytest.mark.parametrize(
    ("settings", "ringtone"),
    [
        (
            {"type": "Phone Ring", "volume": "8", "duration": 15, "on_off": 1},
            {"alarm_duration": 15, "alarm_type": "Phone Ring", "alarm_volume": "8"},
        ),
        (
            {"type": "Phone Ring", "volume": 8, "duration": 0},
            {"alarm_duration": 0, "alarm_type": "Phone Ring", "alarm_volume": "8"},
        ),
        ({"type": "Phone Ring", "volume": True, "duration": 15}, None),
        ({"type": "Phone Ring", "volume": 8.0, "duration": 15}, None),
        ({"type": "Phone Ring", "volume": "8", "duration": 15.0}, None),
        ({"type": "Phone Ring", "volume": "8", "duration": False}, None),
        ({"type": "Phone Ring", "volume": "8", "duration": "15"}, None),
        (
            {"type": "3", "volume": "8", "duration": 15},
            {"alarm_duration": 15, "alarm_type": "3", "alarm_volume": "8"},
        ),
        (
            {"type": 3, "volume": "8", "duration": 15},
            {"alarm_duration": 15, "alarm_type": "3", "alarm_volume": "8"},
        ),
        ({"type": True, "volume": "8", "duration": 15}, None),
        ({"type": "", "volume": "8", "duration": 15}, None),
        ({"type": "Phone Ring", "volume": "", "duration": 15}, None),
        ({"type": 3.0, "volume": "8", "duration": 15}, None),
        ({"volume": "8", "duration": 15}, None),
        ({"type": "Phone Ring", "duration": 15}, None),
        ({"type": "Phone Ring", "volume": "8"}, None),
        ({}, None),
        ([], None),
        (None, None),
    ],
)
def test_chime_ringtone(settings: object, ringtone: JsonObject | None) -> None:
    """Test the parameters that play the ringtone a chime stores for a doorbell."""
    snapshot = TapoKasaSnapshot(
        info=HUB_INFO, values={CHIME_ALARMS.key: {DOORBELL: settings}}
    )

    assert catalog.chime_ringtone(snapshot, DOORBELL) == ringtone
    assert catalog.chime_ringtone(snapshot, "02-00-00-00-D2-02") is None
    assert (
        catalog.chime_ringtone(TapoKasaSnapshot(info=HUB_INFO, values={}), DOORBELL)
        is None
    )


@given(
    settings=st.dictionaries(
        st.sampled_from(["type", "volume", "duration", "on_off"]), JSON_VALUES
    )
    | JSON_VALUES
)
def test_chime_ringtone_of_any_settings(settings: object) -> None:
    """Test that any settings give the parameters of a ringtone or nothing.

    Parameters come exactly when the sound and the volume are each a text
    that is not empty or a whole number and the duration a whole number, a
    truth value being neither; the sound and the volume go back as texts.
    """
    ringtone = catalog.chime_ringtone(
        TapoKasaSnapshot(
            info=HUB_INFO, values={CHIME_ALARMS.key: {DOORBELL: settings}}
        ),
        DOORBELL,
    )

    if (
        isinstance(settings, dict)
        and (
            (isinstance(sound := settings.get("type"), str) and sound)
            or type(sound) is int
        )
        and (
            (isinstance(volume := settings.get("volume"), str) and volume)
            or type(volume) is int
        )
        and type(duration := settings.get("duration")) is int
    ):
        assert ringtone == {
            "alarm_duration": duration,
            "alarm_type": str(sound),
            "alarm_volume": str(volume),
        }
    else:
        assert ringtone is None
