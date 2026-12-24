"""Tests of the conversion of device dumps into simulated devices.

The dumps are hand-written in the layout of those of python-kasa, with
synthetic identifiers only, and laid out in a corpus under a temporary
directory. The tests cover the reading of a dump, the replays a corpus calls
for, and the conversion rules: the table of a device, its answer to
discovery, the pairing of the children of a hub with their dumps, the
devices of a strip and the replay of a child dump behind a hub of our own
fixtures.
"""

from copy import deepcopy
import json
from pathlib import Path
from typing import Any, Final
from unittest.mock import patch

from custom_components.tapo_kasa.client import TapoKasaDialect, TapoKasaEncryption
from custom_components.tapo_kasa.client.models import JsonObject
from hypothesis import given, strategies as st
import pytest

from . import convert
from .convert import CHILD_ID, HUB_PAGE, Corpus, Discovery, Dump, Folder, Unit
from .expectations import Expected

from tests.fake_device import COMPONENT_LIST_KEY, FakeDevice
from tests.strategies import COMPARABLE_VALUES

# Identifiers of the hand-written devices, synthetic all of them.
HUB_ID: Final = "802D000000000000000000000000000000000001"
SENSOR_ID: Final = "802D000000000000000000000000000000000002"
VALVE_ID: Final = "802D000000000000000000000000000000000003"
CAMERA_HUB_ID: Final = "A0B1000000000000000000000000000000000004"
CAMERA_ID: Final = "A0B1000000000000000000000000000000000005"

# Identity of the motion sensor of the hand-written hub.
SENSOR: Final = {
    "device_id": SENSOR_ID,
    "parent_device_id": HUB_ID,
    "category": "subg.trigger.motion-sensor",
    "model": "T100",
    "specs": "EU",
    "hw_ver": "1.0",
    "fw_ver": "1.12.0 Build 230512 Rel.103011",
    "type": "SMART.TAPOSENSOR",
}

# Answer to discovery of a device of the SMART dialect on KLAP.
SMART_RESULT: Final = {
    "device_type": "SMART.TAPOHUB",
    "device_model": "H100(EU)",
    "mgt_encrypt_schm": {"encrypt_type": "KLAP", "lv": 2, "is_support_https": False},
}

# Component list of the motion sensor.
SENSOR_COMPONENTS: Final = [{"id": "trigger_log", "ver_code": 1}]


def _hub() -> JsonObject:
    """Return the dump of a hub of the SMART dialect that lists three children."""
    return {
        "discovery_result": {"error_code": 0, "result": deepcopy(SMART_RESULT)},
        "get_device_info": {
            "device_id": HUB_ID,
            "type": "SMART.TAPOHUB",
            "model": "H100",
        },
        "component_nego": {"component_list": [{"id": "child_device", "ver_code": 1}]},
        "get_child_device_list": {
            "child_device_list": [
                deepcopy(SENSOR),
                {
                    "device_id": VALVE_ID,
                    "category": "subg.trv",
                    "model": "KE100",
                    "specs": "EU",
                    "hw_ver": "1.0",
                    "fw_ver": "2.8.0 Build 1",
                },
                {"category": "subg.trigger.button"},
                "not an entry",
            ],
            "start_index": 0,
            "sum": 3,
        },
        "get_child_device_component_list": {
            COMPONENT_LIST_KEY: [
                {"device_id": SENSOR_ID, "component_list": SENSOR_COMPONENTS},
                {"device_id": VALVE_ID, "component_list": []},
                {"device_id": "802D0000000000000000000000000000000000FF"},
                {"component_list": []},
            ],
            "start_index": 0,
            "sum": 4,
        },
        "get_latest_firmware": None,
        "get_device_usage": -1001,
        "get_unknown_shape": "text",
    }


def _sensor() -> JsonObject:
    """Return the child dump of the motion sensor of the hand-written hub."""
    return {
        "get_device_info": deepcopy(SENSOR),
        "component_nego": {"component_list": SENSOR_COMPONENTS},
        "get_trigger_logs": {"logs": [], "start_id": 0, "sum": 0},
    }


def _camera_hub() -> JsonObject:
    """Return the dump of a hub of the camera dialect that lists one camera."""
    return {
        "discovery_result": {
            "error_code": 0,
            "result": {
                "device_type": "SMART.TAPOHUB",
                "device_model": "H200",
                "is_support_iot_cloud": True,
                "encrypt_info": {"sym_schm": "AES", "key": "", "data": ""},
                "decrypted_data": {"connect_ssid": "", "connect_type": "wired"},
                "mgt_encrypt_schm": {"is_support_https": True},
            },
        },
        "getDeviceInfo": {
            "device_info": {
                "basic_info": {
                    "dev_id": CAMERA_HUB_ID,
                    "device_type": "SMART.TAPOHUB",
                    "device_model": "H200",
                }
            }
        },
        "getChildDeviceList": {
            "child_device_list": [
                {
                    "device_id": CAMERA_ID,
                    "category": "camera",
                    "device_model": "C400",
                    "region": "EU",
                    "hw_ver": "1.0",
                    "sw_ver": "1.1.5 Build 1",
                }
            ],
            "start_index": 0,
            "sum": 1,
        },
        "get_led": {"get": {"led": {"config": {"enabled": "on"}}}},
        "get_lens_mask": {"get": {"lens_mask": {"lens_mask_info": {"enabled": "off"}}}},
        "get_other": {"get": {}, "extra": 1},
        "get_broken": {"get": "text"},
    }


def _camera() -> JsonObject:
    """Return the child dump of the camera of the hand-written camera hub."""
    return {
        "getDeviceInfo": {
            "device_info": {
                "basic_info": {
                    "dev_id": CAMERA_ID,
                    "device_type": "SMART.IPCAMERA",
                    "device_model": "C400",
                    "parent_device_id": CAMERA_HUB_ID,
                }
            }
        },
        "getAppComponentList": {
            "app_component": {"app_component_list": [{"name": "led", "version": 1}]}
        },
        "child_info_from_parent": {"category": "camera", "device_id": CAMERA_ID},
    }


def _write(root: Path, folder: Folder, stem: str, content: object) -> Dump:
    """Write a dump under the root of a corpus and return it."""
    path = root / folder / f"{stem}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content), encoding="utf-8")
    return Dump(folder, stem)


@pytest.fixture(name="corpus")
def corpus_fixture(tmp_path: Path) -> Corpus:
    """Return a corpus of hand-written dumps of every folder."""
    _write(tmp_path, Folder.SMART, "H100(EU)_1.0_1.5.5", _hub())
    _write(tmp_path, Folder.SMART_CHILD, "T100(EU)_1.0_1.12.0", _sensor())
    _write(tmp_path, Folder.CAMERA, "H200(EU)_1.0_1.3.2", _camera_hub())
    _write(tmp_path, Folder.CAMERA_CHILD, "C400(EU)_1.0_1.1.5", _camera())
    _write(
        tmp_path,
        Folder.SMART,
        "P300(EU)_1.0_1.0.13",
        {
            "get_device_info": {"device_id": HUB_ID, "type": "SMART.TAPOPLUG"},
            "child_devices": {
                SENSOR_ID: {"get_device_info": {"device_id": SENSOR_ID}},
                "broken": 3,
            },
        },
    )
    _write(
        tmp_path,
        Folder.LEGACY,
        "HS100(US)_1.0_1.2.5",
        {"system": {"get_sysinfo": {"type": "IOT.SMARTPLUGSWITCH"}}},
    )
    _write(
        tmp_path,
        Folder.LEGACY_CAMERA,
        "EC60(US)_4.0_2.3.22",
        {"system": {"get_sysinfo": {"system": {"mic_type": "IOT.IPCAMERA"}}}},
    )
    (tmp_path / Folder.SMART / "README.md").write_text("not a dump", encoding="utf-8")
    (tmp_path / Folder.SMART / "link.json").symlink_to(
        tmp_path / Folder.SMART / "H100(EU)_1.0_1.5.5.json"
    )
    return Corpus(tmp_path)


def _unit(dump: Dump, hub: str | None = None) -> Unit:
    """Return a replay of a dump, its family and expectation left aside."""
    return Unit(dump, hub, "", None, Expected.SUPPORTED)


def test_dumps_of_a_folder(corpus: Corpus) -> None:
    """Test that the dumps of a folder are its JSON files, links left out."""
    assert corpus.dumps(Folder.SMART) == (
        Dump(Folder.SMART, "H100(EU)_1.0_1.5.5"),
        Dump(Folder.SMART, "P300(EU)_1.0_1.0.13"),
    )
    assert corpus.dumps(Folder.SMART_CHILD) == (
        Dump(Folder.SMART_CHILD, "T100(EU)_1.0_1.12.0"),
    )
    assert not corpus.has(Dump(Folder.SMART, "link"))
    assert not corpus.has(Dump(Folder.SMART, "missing"))
    assert corpus.dumps(Folder.LEGACY_CAMERA) == (
        Dump(Folder.LEGACY_CAMERA, "EC60(US)_4.0_2.3.22"),
    )
    assert Corpus(corpus.root / "absent").dumps(Folder.SMART) == ()


def test_units(corpus: Corpus) -> None:
    """Test that every dump is replayed with the outcome its family calls for."""
    assert [
        (str(unit), unit.family, unit.category, unit.expected)
        for unit in corpus.units()
    ] == [
        ("smart/H100(EU)_1.0_1.5.5", "SMART.TAPOHUB", None, Expected.SUPPORTED),
        ("smart/P300(EU)_1.0_1.0.13", "SMART.TAPOPLUG", None, Expected.UNSUPPORTED),
        ("smartcam/H200(EU)_1.0_1.3.2", "SMART.TAPOHUB", None, Expected.SUPPORTED),
        ("iot/HS100(US)_1.0_1.2.5", "IOT.SMARTPLUGSWITCH", None, Expected.UNSUPPORTED),
        ("iotcam/EC60(US)_4.0_2.3.22", "IOT.IPCAMERA", None, Expected.UNSUPPORTED),
        (
            "smart/child/T100(EU)_1.0_1.12.0 behind hub_h100",
            "SMART.TAPOSENSOR",
            "subg.trigger.motion-sensor",
            Expected.SUPPORTED,
        ),
        (
            "smart/child/T100(EU)_1.0_1.12.0 behind hub_h200",
            "SMART.TAPOSENSOR",
            "subg.trigger.motion-sensor",
            Expected.SUPPORTED,
        ),
        (
            "smartcam/child/C400(EU)_1.0_1.1.5 behind hub_h200",
            "SMART.IPCAMERA",
            "camera",
            Expected.SUPPORTED,
        ),
    ]


def test_read_hands_out_copies(corpus: Corpus) -> None:
    """Test that a dump is read once and handed out as a copy each time."""
    dump = Dump(Folder.SMART_CHILD, "T100(EU)_1.0_1.12.0")
    first = corpus.read(dump)
    first["get_device_info"]["model"] = "changed"
    (corpus.root / Folder.SMART_CHILD / "T100(EU)_1.0_1.12.0.json").unlink()
    assert corpus.read(dump) == _sensor()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"[1, 2]", "smart/bad holds no JSON object"),
        (
            b'{"nickname": "canary-convert-4R8T"}' + b" " * 64,
            "smart/bad is larger than 40 bytes",
        ),
    ],
)
def test_read_refuses_a_bad_dump(tmp_path: Path, data: bytes, message: str) -> None:
    """Test that a dump too large or of another shape is refused by its name only."""
    (tmp_path / Folder.SMART).mkdir()
    (tmp_path / Folder.SMART / "bad.json").write_bytes(data)
    with (
        patch.object(convert, "MAX_BYTES", 40),
        pytest.raises(ValueError, match=f"^{message}$"),
    ):
        Corpus(tmp_path).read(Dump(Folder.SMART, "bad"))


@pytest.mark.parametrize(
    ("folder", "content", "name"),
    [
        (Folder.SMART, {"get_device_info": {"type": "SMART.TAPOHUB"}}, "SMART.TAPOHUB"),
        (
            Folder.SMART,
            {
                "get_device_info": {"type": 3},
                "discovery_result": {"result": {"device_type": "SMART.KASAHUB"}},
            },
            "SMART.KASAHUB",
        ),
        (
            Folder.CAMERA,
            {
                "getDeviceInfo": {
                    "device_info": {"basic_info": {"device_type": "SMART.IPCAMERA"}}
                }
            },
            "SMART.IPCAMERA",
        ),
        (
            Folder.LEGACY,
            {"system": {"get_sysinfo": {"mic_type": "IOT.SMARTBULB"}}},
            "IOT.SMARTBULB",
        ),
        (
            Folder.LEGACY,
            {
                "system": {
                    "get_sysinfo": {"type": "IOT.SMARTPLUGSWITCH", "mic_type": "x"}
                }
            },
            "IOT.SMARTPLUGSWITCH",
        ),
        (
            Folder.LEGACY_CAMERA,
            {"system": {"get_sysinfo": {"system": {"type": "IOT.IPCAMERA"}}}},
            "IOT.IPCAMERA",
        ),
        (Folder.LEGACY, {"system": {"get_sysinfo": []}}, ""),
        (Folder.SMART, {}, ""),
    ],
)
def test_family(folder: Folder, content: JsonObject, name: str) -> None:
    """Test that the family comes from the identity, then discovery, then the system."""
    assert convert.family(folder, content) == name


@pytest.mark.parametrize(
    ("folder", "content", "kind"),
    [
        (
            Folder.CAMERA_CHILD,
            {"child_info_from_parent": {"category": "camera"}},
            "camera",
        ),
        (
            Folder.CAMERA_CHILD,
            {"child_info_from_parent": {"category": "doorbell"}},
            "doorbell",
        ),
        (Folder.CAMERA_CHILD, {}, "camera"),
        (Folder.SMART_CHILD, {"get_device_info": {"category": "subg.trv"}}, "subg.trv"),
        (Folder.SMART_CHILD, {"get_device_info": {}}, ""),
    ],
)
def test_category(folder: Folder, content: JsonObject, kind: str) -> None:
    """Test that the category of a child comes from its entry or its identity."""
    assert convert.category(folder, content) == kind


def test_discovery_splits_the_secret() -> None:
    """Test that the decrypted document becomes the secret, out of the description."""
    content = _camera_hub()
    found = convert.discovery(content)
    assert found.secret == {"connect_ssid": "", "connect_type": "wired"}
    assert found.result is not None
    assert "decrypted_data" not in found.result
    assert "decrypted_data" in content["discovery_result"]["result"]
    assert found.legacy is None


@pytest.mark.parametrize(
    ("content", "found"),
    [
        ({}, Discovery(None, None, None)),
        ({"discovery_result": {"result": []}}, Discovery(None, None, None)),
        (
            {
                "discovery_result": {
                    "result": {"device_type": "x", "decrypted_data": "text"}
                }
            },
            Discovery({"device_type": "x"}, None, None),
        ),
        (
            {"system": {"get_sysinfo": {"type": "IOT.SMARTBULB"}}},
            Discovery(
                None, None, {"system": {"get_sysinfo": {"type": "IOT.SMARTBULB"}}}
            ),
        ),
        ({"system": {"get_sysinfo": -1}}, Discovery(None, None, None)),
    ],
)
def test_discovery(content: JsonObject, found: Discovery) -> None:
    """Test the answers of a dump to both discoveries."""
    assert convert.discovery(content) == found


@pytest.mark.parametrize(
    ("dialect", "result", "scheme"),
    [
        (TapoKasaDialect.SMART, None, None),
        (TapoKasaDialect.CAMERA, None, None),
        (TapoKasaDialect.CAMERA, {"tpap": {}}, TapoKasaEncryption.TPAP),
        (
            TapoKasaDialect.CAMERA,
            {"encrypt_type": ["3"]},
            TapoKasaEncryption.PASSTHROUGH,
        ),
        (
            TapoKasaDialect.SMART,
            {"mgt_encrypt_schm": {"encrypt_type": "KLAP"}},
            TapoKasaEncryption.KLAP,
        ),
        (
            TapoKasaDialect.SMART,
            {"mgt_encrypt_schm": {"encrypt_type": "aes"}},
            TapoKasaEncryption.AES,
        ),
        (
            TapoKasaDialect.SMART,
            {"mgt_encrypt_schm": {"encrypt_type": "TPAP"}},
            TapoKasaEncryption.TPAP,
        ),
        (TapoKasaDialect.SMART, {"mgt_encrypt_schm": {"encrypt_type": "OTHER"}}, None),
        (TapoKasaDialect.SMART, {"mgt_encrypt_schm": {}}, None),
        (TapoKasaDialect.SMART, {}, None),
    ],
)
def test_encryption(
    dialect: TapoKasaDialect,
    result: JsonObject | None,
    scheme: TapoKasaEncryption | None,
) -> None:
    """Test the login scheme a discovery answer announces."""
    assert convert.encryption(dialect, result) is scheme


@pytest.mark.parametrize(
    ("result", "version"),
    [
        (None, None),
        ({}, None),
        ({"mgt_encrypt_schm": {"lv": 2}}, 2),
        ({"mgt_encrypt_schm": {"lv": True}}, None),
        ({"mgt_encrypt_schm": {"lv": "2"}}, None),
        ({"mgt_encrypt_schm": "text"}, None),
    ],
)
def test_login_version(result: JsonObject | None, version: int | None) -> None:
    """Test the login version a discovery answer announces."""
    assert convert.login_version(result) == version


@given(COMPARABLE_VALUES)
def test_response(value: Any) -> None:
    """Test that a table holds null as a success, integers and objects as they are."""
    answer = convert._response(value)
    if value is None:
        assert answer == 0
    elif type(value) is int or isinstance(value, dict):
        assert answer == value
        assert answer is not value or type(value) is int
    else:
        assert answer is None


def test_responses_of_a_smart_device() -> None:
    """Test that the table holds the methods of a dump, and nothing else."""
    assert convert.responses(_hub(), TapoKasaDialect.SMART) == {
        key: 0 if key == "get_latest_firmware" else value
        for key, value in _hub().items()
        if key not in ("discovery_result", "get_unknown_shape")
    }


def test_responses_of_a_camera() -> None:
    """Test that the native reads of a camera are merged into the read verb."""
    table = convert.responses(_camera_hub(), TapoKasaDialect.CAMERA)
    assert table["get"] == {
        "led": {"config": {"enabled": "on"}},
        "lens_mask": {"lens_mask_info": {"enabled": "off"}},
    }
    assert table["get_other"] == {"get": {}, "extra": 1}
    assert table["get_broken"] == {"get": "text"}
    assert "get_led" not in table
    assert "discovery_result" not in table


def test_responses_leave_out_the_parent_entry() -> None:
    """Test that the entry of a camera in the list of its hub is no method."""
    assert "child_info_from_parent" not in convert.responses(
        _camera(), TapoKasaDialect.CAMERA
    )


@pytest.mark.parametrize(
    ("entry", "name"),
    [
        (SENSOR, "T100(EU)_1.0_1.12.0"),
        (
            {
                "device_model": "C400",
                "region": "EU",
                "hw_ver": "1.0",
                "sw_ver": "1.1.5 Build 1",
            },
            "C400(EU)_1.0_1.1.5",
        ),
        (
            {
                "model": "KE100",
                "specs": "UK",
                "region": "Europe/London",
                "hw_ver": "1.0",
                "fw_ver": "2.8.0",
            },
            "KE100(UK)_1.0_2.8.0",
        ),
        ({}, "()__"),
        ({"model": "T110", "fw_ver": ""}, "T110()__"),
    ],
)
def test_lookup_name(entry: JsonObject, name: str) -> None:
    """Test that a list entry names its child dump as the files are named."""
    assert convert.lookup_name(entry) == name


# Part of a made-up fixture name: letters, digits, dashes and dots, the
# characters the names of the fixture files are made of. It is never empty and
# holds no white space, so a firmware version built from it keeps its first
# word whole when the name cuts the version at its first space.
NAME_PART: Final = st.text(
    alphabet=st.characters(categories=("L", "N"), include_characters="-."),
    min_size=1,
    max_size=8,
)


@given(NAME_PART, NAME_PART, NAME_PART, NAME_PART, st.text(max_size=12))
def test_lookup_name_of_any_entry(
    model: str, region: str, hardware: str, firmware: str, build: str
) -> None:
    """Test that the firmware version is cut at its first space."""
    assert (
        convert.lookup_name(
            {
                "model": model,
                "specs": region,
                "hw_ver": hardware,
                "fw_ver": f"{firmware} {build}",
            }
        )
        == f"{model}({region})_{hardware}_{firmware}"
    )


def test_convert_a_hub_of_the_dumps(corpus: Corpus) -> None:
    """Test that a hub gets its children from their dumps, renamed in every list."""
    content = corpus.convert(_unit(Dump(Folder.SMART, "H100(EU)_1.0_1.5.5")), 2)
    sensor, valve = CHILD_ID.format(1), CHILD_ID.format(2)
    table = content["responses"]
    assert [
        entry.get("device_id")
        for entry in table["get_child_device_list"]["child_device_list"]
        if isinstance(entry, dict)
    ] == [sensor, valve, None]
    assert [
        entry.get("device_id")
        for entry in table["get_child_device_component_list"][COMPONENT_LIST_KEY]
    ] == [sensor, valve, CHILD_ID.format(3), None]
    assert content["page_size"] == 2
    assert content["dialect"] is TapoKasaDialect.SMART
    assert content["encryption"] is TapoKasaEncryption.KLAP
    assert content["login_version"] == 2
    assert content["discovery"] == {"result": SMART_RESULT}
    assert content["children"][sensor]["responses"]["get_device_info"] == {
        **SENSOR,
        "device_id": sensor,
        "parent_device_id": HUB_ID,
    }
    assert content["children"][valve] == {
        "dialect": TapoKasaDialect.SMART,
        "responses": {},
    }
    device = FakeDevice.from_content(content)
    assert set(device.children) == {sensor, valve}


def test_convert_a_camera_hub_of_the_dumps(corpus: Corpus) -> None:
    """Test that a camera hub gets its camera from its dump, with the secret."""
    content = corpus.convert(_unit(Dump(Folder.CAMERA, "H200(EU)_1.0_1.3.2")))
    camera = CHILD_ID.format(1)
    assert content["page_size"] == HUB_PAGE
    assert content["encryption"] is TapoKasaEncryption.PASSTHROUGH
    assert content["login_version"] is None
    assert content["discovery"]["secret"] == {
        "connect_ssid": "",
        "connect_type": "wired",
    }
    child = content["children"][camera]
    assert child["responses"]["getDeviceInfo"]["device_info"]["basic_info"] == {
        "dev_id": camera,
        "device_type": "SMART.IPCAMERA",
        "device_model": "C400",
        "parent_device_id": CAMERA_HUB_ID,
    }
    assert child["discovery"] is None
    assert child["page_size"] is None
    FakeDevice.from_content(content)


def test_convert_a_strip(corpus: Corpus) -> None:
    """Test that the sockets of a strip are devices of their own, without a list."""
    content = corpus.convert(_unit(Dump(Folder.SMART, "P300(EU)_1.0_1.0.13")))
    assert content["page_size"] is None
    assert content["discovery"] is None
    assert content["encryption"] is None
    assert list(content["children"]) == [SENSOR_ID]
    assert content["children"][SENSOR_ID]["responses"] == {
        "get_device_info": {"device_id": SENSOR_ID}
    }


def test_rename_a_device_without_identity() -> None:
    """Test that a device without identity is left as it is."""
    content: JsonObject = {"dialect": TapoKasaDialect.SMART, "responses": {}}
    assert convert._rename(content, CHILD_ID.format(1), HUB_ID) == {
        "dialect": TapoKasaDialect.SMART,
        "responses": {},
    }
    assert convert.identity(content) is None


def test_rename_a_device_without_parent() -> None:
    """Test that an identity without parent gets a new identifier and no parent."""
    content: JsonObject = {
        "dialect": TapoKasaDialect.SMART,
        "responses": {"get_device_info": {"device_id": SENSOR_ID}},
    }
    assert convert._rename(content, CHILD_ID.format(1), HUB_ID)["responses"] == {
        "get_device_info": {"device_id": CHILD_ID.format(1)}
    }


def _listed(content: JsonObject) -> list[JsonObject]:
    """Return the child list of a converted hub of our fixtures."""
    return content["responses"][
        "get_child_device_list"
        if content["dialect"] == TapoKasaDialect.SMART
        else "getChildDeviceList"
    ]["child_device_list"]


def test_behind_a_hub_of_ours(corpus: Corpus) -> None:
    """Test that a child dump is listed alone by a hub of our fixtures."""
    unit = _unit(Dump(Folder.SMART_CHILD, "T100(EU)_1.0_1.12.0"), "hub_h100")
    content = corpus.convert(unit, 1)
    child_id = CHILD_ID.format(1)
    hub_id = convert.identity(content)["device_id"]
    assert _listed(content) == [
        {
            **SENSOR,
            "device_id": child_id,
            "parent_device_id": hub_id,
            "status_follow_edge": False,
        }
    ]
    assert content["responses"]["get_child_device_component_list"] == {
        COMPONENT_LIST_KEY: [
            {"device_id": child_id, "component_list": SENSOR_COMPONENTS}
        ],
        "start_index": 0,
        "sum": 1,
    }
    assert content["page_size"] == 1
    assert list(content["children"]) == [child_id]
    FakeDevice.from_content(content)


def test_camera_behind_a_hub_of_ours(corpus: Corpus) -> None:
    """Test that a camera is listed by the entry its dump holds."""
    unit = _unit(Dump(Folder.CAMERA_CHILD, "C400(EU)_1.0_1.1.5"), "hub_h200")
    content = corpus.convert(unit)
    child_id = CHILD_ID.format(1)
    hub_id = convert.identity(content)["dev_id"]
    assert _listed(content) == [
        {"category": "camera", "device_id": child_id, "parent_device_id": hub_id}
    ]
    assert content["responses"]["getChildDeviceComponentList"][COMPONENT_LIST_KEY] == [
        {"device_id": child_id, "component_list": [{"name": "led", "version": 1}]}
    ]
    FakeDevice.from_content(content)


def test_camera_without_entry_behind_a_hub_of_ours(tmp_path: Path) -> None:
    """Test that a camera without entry or components is listed by its identity."""
    camera = _camera()
    del camera["child_info_from_parent"], camera["getAppComponentList"]
    dump = _write(tmp_path, Folder.CAMERA_CHILD, "C400(EU)_1.0_1.1.5", camera)
    content = Corpus(tmp_path).convert(_unit(dump, "hub_h200"))
    child_id = CHILD_ID.format(1)
    hub_id = convert.identity(content)["dev_id"]
    assert _listed(content) == [
        {
            "dev_id": child_id,
            "device_type": "SMART.IPCAMERA",
            "device_model": "C400",
            "parent_device_id": hub_id,
            "category": "camera",
            "device_id": child_id,
        }
    ]
    assert content["responses"]["getChildDeviceComponentList"][COMPONENT_LIST_KEY] == [
        {"device_id": child_id, "component_list": []}
    ]
