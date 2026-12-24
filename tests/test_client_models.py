"""Tests for the data types of the Tapo / Kasa client."""

import ast
from dataclasses import FrozenInstanceError, fields, is_dataclass, replace
from itertools import pairwise
import json
from math import inf
from pathlib import Path
from typing import Any, Final

from custom_components.tapo_kasa.client import models
from custom_components.tapo_kasa.client.models import (
    BUTTON_KINDS,
    CAMERA_CATEGORIES,
    CHIME_KINDS,
    CLIMATE_SENSOR_KINDS,
    CONTACT_SENSOR_KINDS,
    HUB_KINDS,
    LABEL_LENGTH,
    LEAK_SENSOR_KINDS,
    LENSED_KINDS,
    MOTION_SENSOR_KINDS,
    SUB_GHZ_KINDS,
    SWITCH_KINDS,
    THERMOSTAT_KINDS,
    JsonObject,
    TapoKasaAlarmVolume,
    TapoKasaBackoff,
    TapoKasaChildChanges,
    TapoKasaChildList,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaListState,
    TapoKasaPriority,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    TapoKasaTemperatureUnit,
    TapoKasaTriggerFeed,
    TapoKasaTriggerLog,
    TapoKasaTriggerPage,
    as_integer,
    as_label,
    as_object,
    as_objects,
    as_text,
    category_kind,
    collect_entries,
)
from hypothesis import example, given, strategies as st
import pytest

from .strategies import JSON_VALUES, LIST_ITEMS, LISTED_IDS

# Connection of a synthetic camera reached through the passthrough channel.
CONNECTION: Final = TapoKasaConnection(
    host="192.0.2.10",
    port=443,
    encryption=TapoKasaEncryption.PASSTHROUGH,
    dialect=TapoKasaDialect.CAMERA,
    https=True,
    login_version=3,
)

# Identity of a synthetic camera with every optional member left out.
INFO: Final = TapoKasaDeviceInfo(
    device_id="0000000000000000000000000000000000000001",
    mac="02:00:00:00:00:01",
    model="C000",
    name="Garden",
    device_type="SMART.IPCAMERA",
    kind=TapoKasaDeviceKind.CAMERA,
    dialect=TapoKasaDialect.CAMERA,
    hw_version="1.0",
    sw_version="1.0.0 Build 000000 Rel.00000n",
)

# Read without parameters or component, as the defaults leave it.
LENS_MASK: Final = TapoKasaQuery(key="lens_mask", method="getLensMaskConfig")

# Operators of the comparisons that hold a number within bounds.
BOUNDS: Final = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)


@pytest.mark.parametrize(
    ("member", "value"),
    [
        (TapoKasaEncryption.PASSTHROUGH, "passthrough"),
        (TapoKasaEncryption.TPAP, "tpap"),
        (TapoKasaEncryption.KLAP, "klap"),
        (TapoKasaEncryption.AES, "aes"),
        (TapoKasaDialect.CAMERA, "camera"),
        (TapoKasaDialect.SMART, "smart"),
        (TapoKasaDeviceKind.CAMERA, "camera"),
        (TapoKasaDeviceKind.DOORBELL, "doorbell"),
        (TapoKasaDeviceKind.HUB, "hub"),
        (TapoKasaDeviceKind.CHIME, "chime"),
        (TapoKasaDeviceKind.MOTION_SENSOR, "motion_sensor"),
        (TapoKasaDeviceKind.CONTACT_SENSOR, "contact_sensor"),
        (TapoKasaDeviceKind.LEAK_SENSOR, "leak_sensor"),
        (TapoKasaDeviceKind.CLIMATE_SENSOR, "climate_sensor"),
        (TapoKasaDeviceKind.BUTTON, "button"),
        (TapoKasaDeviceKind.SWITCH, "switch"),
        (TapoKasaDeviceKind.THERMOSTAT, "thermostat"),
        (TapoKasaDeviceKind.ACCESSORY, "accessory"),
        (TapoKasaAlarmVolume.MUTE, "mute"),
        (TapoKasaAlarmVolume.LOW, "low"),
        (TapoKasaAlarmVolume.NORMAL, "normal"),
        (TapoKasaAlarmVolume.HIGH, "high"),
        (TapoKasaTemperatureUnit.CELSIUS, "celsius"),
        (TapoKasaTemperatureUnit.FAHRENHEIT, "fahrenheit"),
    ],
)
def test_stored_values(member: str, value: str) -> None:
    """Test the values of the enumerations, which configuration data keeps."""
    assert member == value


def test_credentials_hide_password() -> None:
    """Test that the password is kept but never shown by the repr."""
    credentials = TapoKasaCredentials(username="admin", password="s3cret-Pa55")

    assert credentials.password == "s3cret-Pa55"
    assert "s3cret-Pa55" not in repr(credentials)
    assert "admin" in repr(credentials)


def test_connection_as_dict() -> None:
    """Test the JSON object form, with enumerations as plain strings."""
    data = CONNECTION.as_dict()

    assert data == {
        "host": "192.0.2.10",
        "port": 443,
        "encryption": "passthrough",
        "dialect": "camera",
        "https": True,
        "login_version": 3,
    }
    assert type(data["encryption"]) is str
    assert type(data["dialect"]) is str


@pytest.mark.parametrize(
    "connection",
    [
        CONNECTION,
        TapoKasaConnection(
            host="192.0.2.20",
            port=80,
            encryption=TapoKasaEncryption.KLAP,
            dialect=TapoKasaDialect.SMART,
            https=False,
        ),
    ],
    ids=["camera", "chime"],
)
def test_connection_round_trip(connection: TapoKasaConnection) -> None:
    """Test that a connection survives a round trip through JSON text."""
    restored = TapoKasaConnection.from_dict(
        json.loads(json.dumps(connection.as_dict()))
    )

    assert restored == connection
    assert restored.encryption is connection.encryption
    assert restored.dialect is connection.dialect


def test_connection_from_dict_ignores_other_keys() -> None:
    """Test that unrelated keys are ignored and the login version is optional."""
    connection = TapoKasaConnection.from_dict(
        {
            "host": "192.0.2.30",
            "port": 443,
            "encryption": "tpap",
            "dialect": "camera",
            "https": True,
            "username": "admin",
            "stream_username": "viewer",
        }
    )

    assert connection == TapoKasaConnection(
        host="192.0.2.30",
        port=443,
        encryption=TapoKasaEncryption.TPAP,
        dialect=TapoKasaDialect.CAMERA,
        https=True,
    )
    assert connection.login_version is None


@pytest.mark.parametrize("key", ["encryption", "dialect"])
def test_connection_from_dict_rejects_unknown_choice(key: str) -> None:
    """Test that an encryption or a dialect the client does not know is refused."""
    with pytest.raises(ValueError):
        TapoKasaConnection.from_dict(CONNECTION.as_dict() | {key: "unknown"})


@pytest.mark.parametrize("key", ["host", "port", "encryption", "dialect", "https"])
def test_connection_from_dict_rejects_missing_parameter(key: str) -> None:
    """Test that every parameter but the login version is required."""
    data = CONNECTION.as_dict()
    del data[key]

    with pytest.raises(KeyError):
        TapoKasaConnection.from_dict(data)


def test_device_info_defaults() -> None:
    """Test the optional members of an identity."""
    assert INFO.parent_id is None
    assert INFO.category is None
    assert INFO.battery_powered is False
    assert INFO.components == {}
    assert INFO.dialect is TapoKasaDialect.CAMERA


@pytest.mark.parametrize(
    ("kind", "battery_powered", "lensed", "streams"),
    [
        (TapoKasaDeviceKind.CAMERA, False, True, True),
        (TapoKasaDeviceKind.DOORBELL, True, True, False),
        (TapoKasaDeviceKind.HUB, False, False, False),
        (TapoKasaDeviceKind.MOTION_SENSOR, True, False, False),
    ],
)
def test_lens_and_streams(
    kind: TapoKasaDeviceKind, battery_powered: bool, lensed: bool, streams: bool
) -> None:
    """Test that only a lensed device on mains power serves streams."""
    info = replace(INFO, kind=kind, battery_powered=battery_powered)

    assert info.lensed is lensed
    assert info.streams is streams


def test_kind_sets() -> None:
    """Test that the sub-GHz kinds are the kinds after the chime, lensless all."""
    kinds = list(TapoKasaDeviceKind)

    assert (
        frozenset(kinds[kinds.index(TapoKasaDeviceKind.CHIME) + 1 :]) == SUB_GHZ_KINDS
    )
    assert not SUB_GHZ_KINDS & LENSED_KINDS
    assert TapoKasaDeviceKind.ACCESSORY in SUB_GHZ_KINDS
    assert {"camera", "ipcamera"} == CAMERA_CATEGORIES


def test_kind_families_share_out_every_kind() -> None:
    """Test that each kind belongs to one family, the paired ones to the sub-GHz set.

    A device whose category the client does not know belongs to no family of
    its own, and only gets what every paired device has.
    """
    paired = (
        MOTION_SENSOR_KINDS,
        CONTACT_SENSOR_KINDS,
        LEAK_SENSOR_KINDS,
        CLIMATE_SENSOR_KINDS,
        BUTTON_KINDS,
        SWITCH_KINDS,
        THERMOSTAT_KINDS,
    )
    families = (LENSED_KINDS, HUB_KINDS, CHIME_KINDS, *paired)

    assert sorted(kind for family in families for kind in family) == sorted(
        set(TapoKasaDeviceKind) - {TapoKasaDeviceKind.ACCESSORY}
    )
    assert (
        frozenset[TapoKasaDeviceKind]().union(*paired) | {TapoKasaDeviceKind.ACCESSORY}
        == SUB_GHZ_KINDS
    )
    assert all(type(family) is frozenset for family in families)


def _is_kind(node: ast.expr) -> bool:
    """Tell whether an expression names a member of the device kinds."""
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == TapoKasaDeviceKind.__name__
    )


def test_kind_sets_are_declared_once() -> None:
    """Test that no module but the data types writes a collection of kinds itself.

    Every gate on a family of devices names the set the data types declare,
    so that a kind added to a family reaches every read and every platform.
    """
    package = Path(models.__file__).parents[1]

    assert [
        f"{source.relative_to(package)}:{node.lineno}"
        for source in sorted(package.rglob("*.py"))
        if source != Path(models.__file__)
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
        if isinstance(node, ast.Set | ast.List | ast.Tuple)
        and any(map(_is_kind, node.elts))
    ] == []


def _held_name(node: ast.expr) -> str | None:
    """Return the name an expression reads, whether it assigns it in place or not."""
    match node:
        case ast.Name(id=name) | ast.NamedExpr(target=ast.Name(id=name)):
            return name
    return None


def _keeps_text(node: ast.AST) -> bool:
    """Tell whether an expression keeps a value only when it is a text that is not empty.

    The check is written as isinstance of a value against str, followed by
    the value itself in the same chain of and.
    """
    match node:
        case ast.BoolOp(
            op=ast.And(),
            values=[
                ast.Call(
                    func=ast.Name(id="isinstance"),
                    args=[checked, ast.Name(id="str")],
                ),
                ast.Name(id=kept),
                *_,
            ],
        ):
            return _held_name(checked) == kept
    return False


def test_text_check_is_written_once() -> None:
    """Test that no module but the data types checks for a text that is not empty.

    Every read of a text member goes through as_text, so that what counts
    as a usable text is the same for the probe, the device layer and every
    platform.
    """
    package = Path(models.__file__).parents[1]

    assert [
        f"{source.relative_to(package)}:{node.lineno}"
        for source in sorted(package.rglob("*.py"))
        if source != Path(models.__file__)
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
        if _keeps_text(node)
    ] == []


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("value if isinstance(value, str) and value else None", True),
        ("isinstance(value := data.get(key), str) and value", True),
        ("isinstance(value, str) and value and value.isdigit()", True),
        ("isinstance(value, str) and other", False),
        ("isinstance(value, str) and value in WORDS", False),
        ("isinstance(value, dict) and value", False),
        ("isinstance(value, str) or value", False),
    ],
)
def test_text_check_detection(source: str, found: bool) -> None:
    """Test that the search for a check of a text that is not empty finds its forms only."""
    assert any(map(_keeps_text, ast.walk(ast.parse(source)))) is found


def _typed_int(node: ast.expr, operator: type[ast.cmpop]) -> str | None:
    """Return the name whose type an expression compares to int, if it does.

    The comparison is made with the operator given, is or is not.
    """
    match node:
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="type"), args=[checked]),
            ops=[compared],
            comparators=[ast.Name(id="int")],
        ) if isinstance(compared, operator):
            return _held_name(checked)
    return None


def _bounded(node: ast.expr, name: str) -> bool:
    """Tell whether an expression compares a name with bounds, negated or not."""
    match node:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _bounded(operand, name)
        case ast.Compare(left=left, ops=ops, comparators=comparators):
            return all(isinstance(op, BOUNDS) for op in ops) and name in map(
                _held_name, (left, *comparators)
            )
    return False


def _bounds_integer(node: ast.AST) -> bool:
    """Tell whether an expression reads an integer within bounds.

    The value is either kept only when its type is int and, next in the same
    chain of and, it compares with bounds, or refused when its type is not
    int or, next in the same chain of or, it does not compare with them.
    """
    match node:
        case ast.IfExp(
            test=ast.BoolOp(op=ast.And(), values=values), body=ast.Name(id=kept)
        ):
            operator: type[ast.cmpop] = ast.Is
        case ast.BoolOp(op=ast.Or(), values=values):
            operator, kept = ast.IsNot, None
        case _:
            return False
    return any(
        (name := _typed_int(first, operator)) is not None
        and kept in (None, name)
        and _bounded(second, name)
        for first, second in pairwise(values)
    )


def test_integer_check_is_written_once() -> None:
    """Test that no module of the client but the data types checks for an integer within bounds.

    Every read of an integer member that must lie within bounds goes
    through as_integer, so that what counts as a usable integer is the same
    for the probe, the transports and the catalogue.
    """
    package = Path(models.__file__).parent

    assert [
        f"{source.relative_to(package)}:{node.lineno}"
        for source in sorted(package.rglob("*.py"))
        if source != Path(models.__file__)
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
        if _bounds_integer(node)
    ] == []


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("value if type(value) is int and value > 0 else None", True),
        ("value if type(value) is int and 0 < value <= TOP else None", True),
        ("value if ready and type(value) is int and value >= LOW else 0", True),
        ("type(port := data.get(key)) is not int or not 0 < port <= TOP", True),
        ("failed or type(value) is not int or value < 0", True),
        ("value if type(value) is int else None", False),
        ("value if type(value) is int and value in VALUES else None", False),
        ("other if type(value) is int and value > 0 else None", False),
        ("{} if type(value) is int and value > 0 else None", False),
        ("value if type(value) is int and other > 0 else None", False),
        ("value if type(value) is int or value > 0 else None", False),
        ("type(value) is int and value > LIMIT", False),
        ("type(value) is not int or value not in VALUES", False),
        ("type(value) is not int or other < 0", False),
        ("type(value) is int or value < 0", False),
        ("type(value) is not str or value < 0", False),
    ],
)
def test_integer_check_detection(source: str, found: bool) -> None:
    """Test that the search for a check of an integer within bounds finds its forms only."""
    assert any(map(_bounds_integer, ast.walk(ast.parse(source)))) is found


@pytest.mark.parametrize(
    ("category", "kind"),
    [
        ("subg.trigger.motion-sensor", TapoKasaDeviceKind.MOTION_SENSOR),
        ("subg.trigger.contact-sensor", TapoKasaDeviceKind.CONTACT_SENSOR),
        ("subg.trigger.water-leak-sensor", TapoKasaDeviceKind.LEAK_SENSOR),
        ("subg.trigger.temp-hmdt-sensor", TapoKasaDeviceKind.CLIMATE_SENSOR),
        ("subg.trigger.button", TapoKasaDeviceKind.BUTTON),
        ("subg.plugswitch.switch", TapoKasaDeviceKind.SWITCH),
        ("subg.trv", TapoKasaDeviceKind.THERMOSTAT),
        ("subg.trigger.smoke-sensor", TapoKasaDeviceKind.ACCESSORY),
        ("subg.", TapoKasaDeviceKind.ACCESSORY),
        ("camera", None),
        ("ipcamera", None),
        ("ir.remote", None),
        ("plug.powerstrip.sub-plug", None),
        ("SUBG.TRV", None),
        ("", None),
    ],
)
def test_category_kind(category: str, kind: TapoKasaDeviceKind | None) -> None:
    """Test the kind table of the devices a hub pairs, and what it skips."""
    assert category_kind(category) is kind


@given(st.text())
def test_category_kind_is_total(category: str) -> None:
    """Test that any category gives a sub-GHz kind exactly when it is sub-GHz."""
    kind = category_kind(category)

    assert (kind is not None) is category.startswith("subg.")
    assert kind is None or kind in SUB_GHZ_KINDS


def test_priorities() -> None:
    """Test that writes come first, then events, then the state poll, then the rest."""
    assert sorted(TapoKasaPriority) == [
        TapoKasaPriority.WRITE,
        TapoKasaPriority.EVENT,
        TapoKasaPriority.STATE,
        TapoKasaPriority.SLOW,
    ]
    assert [int(priority) for priority in TapoKasaPriority] == [0, 1, 2, 3]


# One value of each type of the hub layer, built with every member given.
HUB_VALUES: Final = (
    TapoKasaChildList(entries=({"device_id": "0B" * 20},), complete=True),
    TapoKasaChildChanges[str](added=("child",), removed=("0C" * 20,), complete=True),
    TapoKasaListState(complete=False, incomplete_in_row=2, pending_removal=1),
    TapoKasaBackoff(failures=3, retry_in=90.0),
    TapoKasaTriggerLog(
        log_id=20079, event="rotation", timestamp=1_798_000_000, params={"x": 1}
    ),
    TapoKasaTriggerPage(logs=(), newest=0, total=0),
    TapoKasaTriggerFeed(events=(), page_back_from=12),
)


@pytest.mark.parametrize("value", HUB_VALUES, ids=lambda value: type(value).__name__)
def test_hub_values_are_frozen_slotted_and_keyword_only(value: object) -> None:
    """Test that the values of the hub layer cannot change nor take positions."""
    assert is_dataclass(value)
    assert not hasattr(value, "__dict__")
    for item in fields(value):
        assert item.kw_only
        with pytest.raises(FrozenInstanceError):
            setattr(value, item.name, None)
    with pytest.raises(TypeError):
        type(value)(*(getattr(value, item.name) for item in fields(value)))


def test_hub_value_defaults() -> None:
    """Test the members a value of the hub layer can leave out."""
    assert TapoKasaChildChanges[str]() == TapoKasaChildChanges(
        added=(), removed=(), complete=False
    )
    assert TapoKasaTriggerFeed() == TapoKasaTriggerFeed(events=(), page_back_from=None)
    assert TapoKasaTriggerLog(log_id=1, event="motion", timestamp=0).params == {}


@pytest.mark.parametrize("member", [item.name for item in fields(TapoKasaDeviceInfo)])
def test_device_info_is_immutable(member: str) -> None:
    """Test that no member of an identity can be changed."""
    with pytest.raises(FrozenInstanceError):
        setattr(INFO, member, None)


def test_request_and_query_compare_by_identity() -> None:
    """Test that requests and reads holding parameters work as keys."""
    params = {"lens_mask": {"name": ["lens_mask_info"]}}
    queries = [
        TapoKasaQuery(key="lens_mask", method="getLensMaskConfig", params=params)
        for _ in range(2)
    ]
    requests = [
        TapoKasaRequest(method="getLensMaskConfig", params=params) for _ in range(2)
    ]

    assert queries[0] != queries[1]
    assert requests[0] != requests[1]
    assert len({*queries, *requests}) == 4
    assert {queries[0]: 1}[queries[0]] == 1


def test_query_defaults() -> None:
    """Test that a read applies to every device unless restricted."""
    assert LENS_MASK.params is None
    assert LENS_MASK.component is None
    assert LENS_MASK.alternatives == frozenset()
    assert LENS_MASK.ungated == frozenset()
    assert LENS_MASK.negotiated(INFO)
    assert LENS_MASK.kinds is None
    assert LENS_MASK.children is True
    assert LENS_MASK.root is True
    assert LENS_MASK.interval is None
    assert TapoKasaRequest(method="getLensMaskConfig").params is None


@pytest.mark.parametrize(
    ("kind", "components", "negotiated"),
    [
        (TapoKasaDeviceKind.THERMOSTAT, {}, False),
        (TapoKasaDeviceKind.THERMOSTAT, {"temperature": 1}, False),
        (TapoKasaDeviceKind.THERMOSTAT, {"boost_mode": 2}, True),
        (TapoKasaDeviceKind.THERMOSTAT, {"holdon_mode": 2}, True),
        (TapoKasaDeviceKind.THERMOSTAT, {"boost_mode": 2, "holdon_mode": 2}, True),
        (TapoKasaDeviceKind.CHIME, {}, True),
        (TapoKasaDeviceKind.HUB, {"holdon_mode": 2}, True),
    ],
)
def test_query_gate(
    kind: TapoKasaDeviceKind, components: dict[str, int], negotiated: bool
) -> None:
    """Test a gate that accepts either of two components, except for one kind."""
    query = TapoKasaQuery(
        key="hold",
        method="get_device_info",
        component="boost_mode",
        alternatives=frozenset({"holdon_mode"}),
        ungated=frozenset({TapoKasaDeviceKind.CHIME}),
    )

    assert query.negotiated(replace(INFO, kind=kind, components=components)) is (
        negotiated
    )
    assert (
        replace(query, ungated=frozenset()).negotiated(
            replace(INFO, kind=TapoKasaDeviceKind.CHIME)
        )
        is False
    )


@pytest.mark.parametrize(
    ("query", "path", "expected"),
    [
        (LENS_MASK, (), {"lens_mask": {"lens_mask_info": {"enabled": "on"}}}),
        (LENS_MASK, ("lens_mask", "lens_mask_info", "enabled"), "on"),
        (LENS_MASK, ("lens_mask", "lens_mask_info"), {"enabled": "on"}),
        (LENS_MASK, ("lens_mask", "missing"), None),
        (LENS_MASK, ("lens_mask", "missing", "enabled"), None),
        (LENS_MASK, ("lens_mask", "lens_mask_info", "enabled", "deeper"), None),
        (
            TapoKasaQuery(key="presets", method="getPresetConfig"),
            ("preset", "id"),
            None,
        ),
        (TapoKasaQuery(key="absent", method="getLedStatus"), (), None),
        (TapoKasaQuery(key="absent", method="getLedStatus"), ("led", "config"), None),
    ],
    ids=[
        "whole_result",
        "leaf",
        "object",
        "missing_member",
        "missing_step",
        "step_on_text",
        "step_on_list",
        "absent_read",
        "path_in_absent_read",
    ],
)
def test_snapshot_get(
    query: TapoKasaQuery, path: tuple[str, ...], expected: Any
) -> None:
    """Test the walk of a path inside the result of a read."""
    snapshot = TapoKasaSnapshot(
        info=INFO,
        values={
            "lens_mask": {"lens_mask": {"lens_mask_info": {"enabled": "on"}}},
            "presets": {"preset": [{"id": "1"}]},
        },
    )

    assert snapshot.get(query, *path) == expected


@pytest.mark.parametrize("value", [None, "text", 5, True, ["a"], ("a", 1), 1.5])
def test_as_object_replaces_anything_else(value: object) -> None:
    """Test that a member of another type reads as an object without members."""
    assert as_object(value) == {}


def test_as_object_keeps_an_object() -> None:
    """Test that an object is handed back itself, not a copy."""
    value = {"result": {"data": 1}}

    assert as_object(value) is value
    assert as_object({}) == {}


@pytest.mark.parametrize(
    "value", [None, "", 5, 0, True, False, ["a"], {"a": "b"}, 1.5, b"text"]
)
def test_as_text_replaces_anything_else(value: object) -> None:
    """Test that an empty text or a member of another type reads as no text."""
    assert as_text(value) is None


@given(st.text(min_size=1))
def test_as_text_keeps_a_text(value: str) -> None:
    """Test that a text that is not empty is handed back itself, untouched."""
    assert as_text(value) is value


@given(JSON_VALUES | st.text(min_size=LABEL_LENGTH - 2, max_size=LABEL_LENGTH + 2))
@example("a" * LABEL_LENGTH)
@example("a" * (LABEL_LENGTH + 1))
@example("é" * 10_000)
def test_as_label_of_any_value(value: object) -> None:
    """Test that a text reads as its start up to the bound, any other value as None.

    A text within the bound is handed back itself, untouched.
    """
    label = as_label(value)

    assert label == ((text := as_text(value)) and text[:LABEL_LENGTH])
    assert label is None or 0 < len(label) <= LABEL_LENGTH
    assert (label is not None and label is value) is (
        text is not None and len(text) <= LABEL_LENGTH
    )


@pytest.mark.parametrize(
    ("value", "least", "most", "expected"),
    [
        (0, 0, inf, 0),
        (5, 1, inf, 5),
        (2**40, 1, inf, 2**40),
        (65535, 1, 65535, 65535),
        (-3, -3, -1, -3),
        (0, 1, inf, None),
        (65536, 1, 65535, None),
        (-4, -3, -1, None),
        (True, 0, inf, None),
        (False, 0, inf, None),
        (5.0, 1, inf, None),
        (inf, 1, inf, None),
        ("5", 1, inf, None),
        (None, 0, inf, None),
        ([5], 1, inf, None),
        ({"value": 5}, 1, inf, None),
    ],
)
def test_as_integer(
    value: object, least: int, most: float, expected: int | None
) -> None:
    """Test that only an integer within bounds reads as itself, any other value as None.

    A boolean is no integer, however Python counts it, and neither is a
    number with a fraction, whatever its value.
    """
    assert as_integer(value, least, most) == expected
    assert type(as_integer(value, least, most)) is type(expected)


def test_as_integer_bounds_from_below_only_by_default() -> None:
    """Test that an integer reads as itself from its lower bound up, however large."""
    assert as_integer(2**64, 0) == 2**64
    assert as_integer(-1, 0) is None


@given(JSON_VALUES, st.integers(-3, 3), st.integers(-3, 3))
@example(True, 0, 1)
@example(1.0, 0, 1)
def test_as_integer_of_any_value(value: object, least: int, most: int) -> None:
    """Test that a value reads as itself, an integer within bounds, or as None."""
    read = as_integer(value, least, most)

    assert read is None or (read is value and type(read) is int)
    assert (read is not None) is (type(value) is int and least <= value <= most)


@given(JSON_VALUES | st.lists(JSON_VALUES, max_size=6))
@example([{"id": 1}, "text", None, [{"id": 2}], {}])
@example({"responses": [{"id": 1}]})
def test_as_objects_of_any_value(value: object) -> None:
    """Test that only the objects of an array are iterated, themselves and in order."""
    objects = as_objects(value)

    assert list(map(id, objects)) == [
        id(item)
        for item in (value if isinstance(value, list) else ())
        if isinstance(item, dict)
    ]


def _named(entry: JsonObject) -> str | None:
    """Return the device an entry names by a text, None for any other entry."""
    return device_id if isinstance(device_id := entry.get("device_id"), str) else None


@given(st.lists(LIST_ITEMS, max_size=8), st.sets(st.sampled_from(LISTED_IDS)))
@example([{"device_id": "0F", "alias": "Porch"}] * 2, set())
@example([{"device_id": "0F", "alias": "Porch"}, {"device_id": "0F"}], set())
@example([{"device_id": "0F"}, {"device_id": 7}, {}, "0F"], {"1F"})
@example([{"device_id": "1F"}], {"1F"})
def test_collect_entries_of_any_list(items: list[object], known: set[str]) -> None:
    """Test the laws of the entries a list adds, and of its soundness.

    The entries are objects of the list in their order, among them every
    object that names no device by a text. Each device they name is named
    once, by the first object of the list that names it, and was not read
    before. The identifiers read become those known and those the list
    names, and the list is sound exactly when each of its elements became
    an entry naming a device of its own.
    """
    entries: list[JsonObject] = []
    ids = set(known)

    sound = collect_entries(items, entries, ids)

    objects = [item for item in items if isinstance(item, dict)]
    listed = {name for item in objects if (name := _named(item)) is not None}
    names = [name for entry in entries if (name := _named(entry)) is not None]
    remaining = iter(objects)
    assert all(any(entry is item for item in remaining) for entry in entries)
    assert [id(entry) for entry in entries if _named(entry) is None] == [
        id(item) for item in objects if _named(item) is None
    ]
    assert len(names) == len(set(names))
    assert set(names) == listed - known
    assert all(
        entry is next(item for item in objects if _named(item) == name)
        for entry in entries
        if (name := _named(entry)) is not None
    )
    assert ids == known | listed
    assert sound is (len(names) == len(items))
