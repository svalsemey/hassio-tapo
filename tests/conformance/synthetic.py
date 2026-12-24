"""Device dumps written from the fixtures of this repository.

The conformance tools read the dumps of python-kasa, which never enter the
repository. Their tests read our own fixtures instead, written by this module
in the layout of those dumps: each read the result it answers, a success
without result as null, the answer to discovery with its secret document
decrypted next to it, the native reads of a camera one module per member,
and every device paired with a hub in a child dump of its own, named after
its model, region, hardware and firmware, that holds its identity and its
components. A response our fixtures serve one per call, or by parameters,
is written as the first answer it gives; writes are left out, since a dump
holds none.
"""

from collections.abc import Iterator
from copy import deepcopy
import json
from pathlib import Path
from typing import Any, Final

from custom_components.tapo_kasa.client import (
    CAMERA_CATEGORIES,
    TapoKasaDialect,
    as_object,
)
from custom_components.tapo_kasa.client.models import JsonObject

from . import convert
from .convert import (
    DISCOVERY,
    NATIVE_GET,
    NATIVE_PREFIX,
    PARENT_ENTRY,
    SECRET,
    SUFFIX,
    Dump,
    Folder,
    lookup_name,
)

from tests import ledger
from tests.fake_device import (
    BY_PARAMS,
    COMPONENT_LIST,
    COMPONENT_LIST_KEY,
    READS,
    fixture_content,
    listed_entries,
)
from tests.wire_discovery import description

# Folder of the dumps of the devices reached directly, and of the devices
# paired with a hub, per dialect.
DEVICE_FOLDER: Final = {
    TapoKasaDialect.SMART: Folder.SMART,
    TapoKasaDialect.CAMERA: Folder.CAMERA,
}

# Identity read and component negotiation of a child, per dialect, which a
# child dump holds even when our fixture lets the hub list them.
SMART_IDENTITY: Final = "get_device_info"
SMART_NEGOTIATION: Final = "component_nego"
CAMERA_IDENTITY: Final = "getDeviceInfo"
CAMERA_NEGOTIATION: Final = "getAppComponentList"


def _first(response: Any) -> Any:
    """Return the first answer a response of a fixture gives."""
    if isinstance(response, list):
        return _first(response[0]) if response else None
    if isinstance(response, dict) and BY_PARAMS in response:
        return _first(response[BY_PARAMS][0]["response"])
    return response


def _stored(response: Any) -> object:
    """Return a response the way a dump stores it, a success without result as null."""
    answer = _first(response)
    return None if answer == 0 and type(answer) is int else deepcopy(answer)


def table(responses: JsonObject, dialect: TapoKasaDialect) -> JsonObject:
    """Return the members of a dump for the reads of a response table."""
    stored: JsonObject = {}
    for method, response in responses.items():
        if method not in READS and not ledger.is_read(method):
            continue
        answer = _stored(response)
        if (
            dialect is TapoKasaDialect.CAMERA
            and method == NATIVE_GET
            and isinstance(answer, dict)
        ):
            stored |= {
                f"{NATIVE_PREFIX}{module}": {NATIVE_GET: {module: value}}
                for module, value in answer.items()
            }
        else:
            stored[method] = answer
    return stored


def _announced(fixture: JsonObject, dialect: TapoKasaDialect) -> JsonObject:
    """Return what a device of our fixtures answers to discovery.

    A fixture without that answer gets the one of a device of its family and
    model on the login scheme of its fixture.
    """
    if found := as_object(fixture.get("discovery")):
        return found
    identity = as_object(
        convert.identity({"dialect": dialect, "responses": fixture["responses"]})
    )
    model = str(identity.get("model", identity.get("device_model")))
    if dialect is TapoKasaDialect.CAMERA:
        return {
            "result": description(
                identity["device_type"],
                model,
                encrypt_type=["3"],
                mgt_encrypt_schm={"is_support_https": True},
            )
        }
    return {
        "result": description(
            identity["type"],
            model,
            mgt_encrypt_schm={
                "encrypt_type": str(fixture.get("encryption") or "klap").upper(),
                "http_port": 80,
                "is_support_https": False,
                "lv": 2,
            },
        )
    }


def dump(fixture: JsonObject, *, discovered: bool = True) -> JsonObject:
    """Return the dump of a device of our fixtures, without its children.

    A device reached directly holds its answer to discovery, and a child
    none.
    """
    dialect = TapoKasaDialect(fixture.get("dialect", TapoKasaDialect.CAMERA))
    found = _announced(fixture, dialect) if discovered else {}
    return table(fixture["responses"], dialect) | (
        {
            DISCOVERY: {
                "error_code": 0,
                "result": deepcopy(found["result"])
                | ({SECRET: deepcopy(found["secret"])} if "secret" in found else {}),
            }
        }
        if found
        else {}
    )


def _components(fixture: JsonObject, dialect: TapoKasaDialect, child_id: str) -> object:
    """Return the components a hub of our fixtures lists for a child."""
    return next(
        (
            entry.get("component_list")
            for result in (_first(fixture["responses"].get(COMPONENT_LIST[dialect])),)
            for entry in as_object(result).get(COMPONENT_LIST_KEY, ())
            if entry.get("device_id") == child_id
        ),
        [],
    )


def children(fixture: JsonObject) -> Iterator[tuple[Dump, JsonObject]]:
    """Yield the child dumps of a hub of our fixtures, with the dump each is written to.

    A child dump holds the identity and the components of the child, taken
    from the lists of the hub when the fixture of the child lacks them, and
    a camera its entry of the list of the hub.
    """
    dialect = TapoKasaDialect(fixture.get("dialect", TapoKasaDialect.CAMERA))
    for entry in listed_entries(
        {key: _first(value) for key, value in fixture["responses"].items()}, dialect
    ):
        if (child := fixture.get("children", {}).get(entry.get("device_id"))) is None:
            continue
        components = _components(fixture, dialect, entry["device_id"])
        stored = dump(child, discovered=False)
        if entry.get("category") in CAMERA_CATEGORIES:
            folder = Folder.CAMERA_CHILD
            stored = (
                {
                    CAMERA_IDENTITY: {"device_info": {"basic_info": deepcopy(entry)}},
                    CAMERA_NEGOTIATION: {
                        "app_component": {"app_component_list": deepcopy(components)}
                    },
                }
                | stored
                | {PARENT_ENTRY: deepcopy(entry)}
            )
        else:
            folder = Folder.SMART_CHILD
            stored = {
                SMART_IDENTITY: deepcopy(entry),
                SMART_NEGOTIATION: {"component_list": deepcopy(components)},
            } | stored
        yield Dump(folder, lookup_name(entry)), stored


def write(root: Path, name: str, fixture: JsonObject | None = None) -> Dump:
    """Write the dump of a fixture of ours, and those of its children, under a root.

    The fixture is the one of that name unless one is given. Return the dump
    of the device itself.
    """
    fixture = fixture_content(name) if fixture is None else fixture
    dialect = TapoKasaDialect(fixture.get("dialect", TapoKasaDialect.CAMERA))
    written = Dump(DEVICE_FOLDER[dialect], name)
    for target, stored in ((written, dump(fixture)), *children(fixture)):
        save(root, target, stored)
    return written


def save(root: Path, target: Dump, stored: object) -> None:
    """Write the content of a dump under a root."""
    path = root / target.folder / f"{target.stem}{SUFFIX}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(stored), encoding="utf-8")
