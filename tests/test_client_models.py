"""Tests for the data types of the Tapo / Kasa client."""

from dataclasses import FrozenInstanceError, fields
import json
from typing import Any, Final

from custom_components.tapo_kasa.client.models import (
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    as_object,
)
import pytest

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
    hw_version="1.0",
    sw_version="1.0.0 Build 000000 Rel.00000n",
)

# Read without parameters or component, as the defaults leave it.
LENS_MASK: Final = TapoKasaQuery(key="lens_mask", method="getLensMaskConfig")


@pytest.mark.parametrize(
    ("member", "value"),
    [
        (TapoKasaEncryption.PASSTHROUGH, "passthrough"),
        (TapoKasaEncryption.TPAP, "tpap"),
        (TapoKasaEncryption.KLAP, "klap"),
        (TapoKasaDialect.CAMERA, "camera"),
        (TapoKasaDialect.SMART, "smart"),
        (TapoKasaDeviceKind.CAMERA, "camera"),
        (TapoKasaDeviceKind.DOORBELL, "doorbell"),
        (TapoKasaDeviceKind.HUB, "hub"),
        (TapoKasaDeviceKind.CHIME, "chime"),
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
    assert INFO.battery_powered is False
    assert INFO.components == {}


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
    assert LENS_MASK.kinds is None
    assert LENS_MASK.children is True
    assert LENS_MASK.root is True
    assert TapoKasaRequest(method="getLensMaskConfig").params is None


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
