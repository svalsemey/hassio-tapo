"""Tests of the dumps written from the fixtures of this repository.

Every fixture of ours is written as a dump and converted back: the device it
gives must announce the same identity and family, answer every read of the
fixture alike and list the same children, each found in its own child dump.
The rules of the writing are tested on their own besides: the first answer of
a response served per call or per parameters, null for a success without
result, the native reads of a camera one module per member, writes left out
and the answer to discovery built for a fixture without one.
"""

from pathlib import Path
from typing import Final

from custom_components.tapo_kasa.client import TapoKasaDialect
from custom_components.tapo_kasa.client.models import JsonObject
import pytest

from . import convert, synthetic
from .convert import CHILD_ID, Corpus, Dump, Folder
from .expectations import Expected

from tests.fake_device import (
    ALL_FIXTURES,
    BY_PARAMS,
    FakeDevice,
    fixture_content,
    listed_entries,
)

# Fixture of each dialect whose dump the rules are checked on.
SMART_FIXTURE: Final = "hub_h100"
CAMERA_FIXTURE: Final = "hub_h200"


@pytest.fixture(name="corpus")
def corpus_fixture(tmp_path: Path) -> Corpus:
    """Return the corpus of the dumps of every fixture of ours."""
    for name in ALL_FIXTURES:
        synthetic.write(tmp_path, name)
    return Corpus(tmp_path)


@pytest.mark.parametrize(
    ("response", "first"),
    [
        ({"a": 1}, {"a": 1}),
        ([{"a": 1}, {"a": 2}], {"a": 1}),
        ([], None),
        ([[0, 1]], 0),
        ({BY_PARAMS: [{"params": {}, "response": [-1008, 0]}]}, -1008),
        (0, 0),
    ],
)
def test_first(response: object, first: object) -> None:
    """Test that a response served per call or per parameters gives its first answer."""
    assert synthetic._first(response) == first


@pytest.mark.parametrize(
    ("response", "stored"),
    [(0, None), (False, False), (-1001, -1001), ([0], None), ({"a": 0}, {"a": 0})],
)
def test_stored(response: object, stored: object) -> None:
    """Test that a success without result is stored as null, anything else as it is."""
    assert synthetic._stored(response) == stored


def test_table_leaves_writes_out() -> None:
    """Test that a dump holds the reads of a fixture only."""
    assert synthetic.table(
        {"get_device_info": {"a": 1}, "set_device_info": 0, "get_latest_firmware": 0},
        TapoKasaDialect.SMART,
    ) == {"get_device_info": {"a": 1}, "get_latest_firmware": None}


def test_table_splits_the_native_reads() -> None:
    """Test that the native reads of a camera are stored one module per member."""
    assert synthetic.table(
        {"get": {"led": {"config": {}}, "lens_mask": {}}, "getDeviceInfo": {}},
        TapoKasaDialect.CAMERA,
    ) == {
        "get_led": {"get": {"led": {"config": {}}}},
        "get_lens_mask": {"get": {"lens_mask": {}}},
        "getDeviceInfo": {},
    }
    assert synthetic.table({"get": -40106}, TapoKasaDialect.CAMERA) == {"get": -40106}
    assert synthetic.table({"get": {"a": {}}}, TapoKasaDialect.SMART) == {
        "get": {"a": {}}
    }


def _identity_only(dialect: TapoKasaDialect, family: str, model: str) -> JsonObject:
    """Return a fixture that only answers its identity, without discovery."""
    if dialect is TapoKasaDialect.CAMERA:
        return {
            "dialect": dialect,
            "responses": {
                "getDeviceInfo": {
                    "device_info": {
                        "basic_info": {"device_type": family, "device_model": model}
                    }
                }
            },
        }
    return {
        "dialect": dialect,
        "responses": {"get_device_info": {"type": family, "model": model}},
    }


def test_announced_by_a_camera() -> None:
    """Test that a camera without an answer to discovery announces the digest login."""
    result = synthetic._announced(
        _identity_only(TapoKasaDialect.CAMERA, "SMART.IPCAMERA", "C100"),
        TapoKasaDialect.CAMERA,
    )["result"]
    assert (result["device_type"], result["device_model"]) == ("SMART.IPCAMERA", "C100")
    assert result["encrypt_type"] == ["3"]
    assert result["mgt_encrypt_schm"] == {"is_support_https": True}


@pytest.mark.parametrize(("encryption", "scheme"), [(None, "KLAP"), ("aes", "AES")])
def test_announced_by_a_smart_device(encryption: str | None, scheme: str) -> None:
    """Test that a SMART device without an answer to discovery announces its scheme."""
    fixture = _identity_only(TapoKasaDialect.SMART, "SMART.TAPOHUB", "H100") | (
        {} if encryption is None else {"encryption": encryption}
    )
    result = synthetic._announced(fixture, TapoKasaDialect.SMART)["result"]
    assert (result["device_type"], result["device_model"]) == ("SMART.TAPOHUB", "H100")
    assert result["mgt_encrypt_schm"] == {
        "encrypt_type": scheme,
        "http_port": 80,
        "is_support_https": False,
        "lv": 2,
    }


def test_announced_as_the_fixture_says() -> None:
    """Test that a fixture with an answer to discovery keeps it."""
    fixture = fixture_content(SMART_FIXTURE)
    assert synthetic._announced(fixture, TapoKasaDialect.SMART) == fixture["discovery"]


def test_dump_of_a_child_holds_no_discovery() -> None:
    """Test that a child dump holds no answer to discovery."""
    assert convert.DISCOVERY not in synthetic.dump(
        fixture_content(SMART_FIXTURE), discovered=False
    )
    assert convert.DISCOVERY in synthetic.dump(fixture_content(SMART_FIXTURE))


def test_write_a_fixture_given(tmp_path: Path) -> None:
    """Test that a fixture given is written under the name given."""
    fixture = fixture_content("chime_d100c")
    assert synthetic.write(tmp_path, "renamed", fixture) == Dump(
        Folder.SMART, "renamed"
    )
    assert Corpus(tmp_path).dumps(Folder.SMART) == (Dump(Folder.SMART, "renamed"),)


def test_children_without_a_fixture_are_left_out() -> None:
    """Test that a listed child without a fixture of its own gets no dump."""
    fixture = fixture_content(SMART_FIXTURE)
    fixture["children"] = {}
    assert list(synthetic.children(fixture)) == []


def test_every_fixture_round_trips(corpus: Corpus) -> None:
    """Test that every dump of ours converts back into the device of its fixture."""
    units = {str(unit): unit for unit in corpus.units()}
    for name in ALL_FIXTURES:
        fixture = fixture_content(name)
        original = FakeDevice.from_content(fixture)
        folder = synthetic.DEVICE_FOLDER[original.dialect]
        unit = units[f"{folder}/{name}"]
        assert unit.expected is Expected.SUPPORTED, name
        content = corpus.convert(unit)
        converted = FakeDevice.from_content(content)
        assert converted.dialect is original.dialect, name
        assert converted.identity == original.identity, name
        assert unit.family == convert.family(folder, corpus.read(unit.dump)), name
        entries = list(
            listed_entries(
                {
                    key: synthetic._first(value)
                    for key, value in fixture["responses"].items()
                },
                original.dialect,
            )
        )
        dumped = {
            convert.lookup_name(entry)
            for entry in entries
            if entry["device_id"] in fixture.get("children", {})
        }
        assert len(converted.children) == len(entries), name
        assert sum(
            bool(child.responses) for child in converted.children.values()
        ) == len(
            [entry for entry in entries if convert.lookup_name(entry) in dumped]
        ), name


def test_every_child_dump_is_replayed(corpus: Corpus) -> None:
    """Test that every child dump of ours is replayed behind a hub of ours."""
    for unit in corpus.units():
        if unit.hub is None:
            continue
        content = corpus.convert(unit)
        assert list(content["children"]) == [CHILD_ID.format(1)], unit
        FakeDevice.from_content(content)
