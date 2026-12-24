"""Conversion of the device dumps of python-kasa into simulated devices.

A dump is the JSON file python-kasa records for one device: each member names
a method and holds what the device answered, the result of the method, null
for a success without result or an integer for an error code. Besides the
methods, a device reached directly holds its answer to discovery, a strip
holds the dumps of its sockets inline, and a camera paired with a hub holds
its entry of the list of the hub. A camera dump keeps each answer to the
native read verb under a member of its own, named after the module read.

The corpus is the directory fetch.py fills, with one folder per dialect and
one for the devices paired with a hub:

- smart and smartcam hold the devices reached directly, of the SMART and the
  camera dialect, each with its answer to discovery;
- smart/child and smartcam/child hold the devices paired with a hub, one dump
  per model, hardware and firmware, which any hub listing such a device uses;
- iot and iotcam hold the first Kasa generation, which only meets the
  identification of the client.

convert() turns a dump into the content FakeDevice.from_content takes, in
memory: the results as the table of the device, null as a success without
result, the native reads of a camera merged into the entry of the verb. A hub
of the dumps gets the device of each entry of its child list from the child
dump its model, region, hardware and firmware name, and a child dump is also
replayed behind a hub of our own fixtures, which then lists that one device.
The dumps carry the identifiers of the session they were recorded in, which
do not match from one dump to another: every child gets a new identifier,
written in the lists of its hub and in its own identity, and its hub as its
parent. Every content returned is a copy of its own, so that a dump that
answers for several entries shares no state between them.
"""

from collections.abc import Iterator
from copy import deepcopy
from enum import StrEnum
import json
from pathlib import Path
from typing import Any, Final, NamedTuple, override

from custom_components.tapo_kasa.client import (
    CAMERA_CATEGORIES,
    TapoKasaDialect,
    TapoKasaEncryption,
    as_object,
)
from custom_components.tapo_kasa.client.catalog import CHILD_LIST_KEY
from custom_components.tapo_kasa.client.models import JsonObject

from .expectations import Expected, expected, synthetic_hubs

from tests.fake_device import (
    CHILD_LIST,
    COMPONENT_LIST,
    COMPONENT_LIST_KEY,
    fixture_content,
)

# Extension of the dump files.
SUFFIX: Final = ".json"

# Largest dump file read, far above the largest one of the corpus, so that a
# damaged download cannot exhaust the memory of the job.
MAX_BYTES: Final = 4 * 1024 * 1024


class Folder(StrEnum):
    """Folder of the corpus, relative to its root."""

    SMART = "smart"
    SMART_CHILD = "smart/child"
    CAMERA = "smartcam"
    CAMERA_CHILD = "smartcam/child"
    LEGACY = "iot"
    LEGACY_CAMERA = "iotcam"


# Dialect of the devices of each folder; the first Kasa generation speaks
# none of those of the client.
DIALECTS: Final = {
    Folder.SMART: TapoKasaDialect.SMART,
    Folder.SMART_CHILD: TapoKasaDialect.SMART,
    Folder.CAMERA: TapoKasaDialect.CAMERA,
    Folder.CAMERA_CHILD: TapoKasaDialect.CAMERA,
}

# Folders of the devices reached directly, and of the devices paired with a
# hub, in the order the replay takes them.
DEVICE_FOLDERS: Final = (
    Folder.SMART,
    Folder.CAMERA,
    Folder.LEGACY,
    Folder.LEGACY_CAMERA,
)
CHILD_FOLDERS: Final = (Folder.SMART_CHILD, Folder.CAMERA_CHILD)

# Members of a dump that are no method: the answer to discovery, the dumps of
# the sockets of a strip, and the entry of a camera in the list of its hub.
DISCOVERY: Final = "discovery_result"
INLINE_CHILDREN: Final = "child_devices"
PARENT_ENTRY: Final = "child_info_from_parent"

# Member of the answer to discovery that the recorder decrypts from the
# encrypted block of a camera and adds; a real answer only holds the block.
SECRET: Final = "decrypted_data"

# Read verb of the camera dialect, and start of the members a camera dump
# stores the answers to that verb under, one per module read.
NATIVE_GET: Final = "get"
NATIVE_PREFIX: Final = "get_"

# Path to the identity of a device in its table, per dialect, and the members
# of that identity that hold its identifier and its family.
IDENTITY: Final = {
    TapoKasaDialect.SMART: ("get_device_info",),
    TapoKasaDialect.CAMERA: ("getDeviceInfo", "device_info", "basic_info"),
}
DEVICE_ID: Final = {
    TapoKasaDialect.SMART: "device_id",
    TapoKasaDialect.CAMERA: "dev_id",
}
FAMILY: Final = {TapoKasaDialect.SMART: "type", TapoKasaDialect.CAMERA: "device_type"}

# Member of an identity or of a list entry that names the hub of a child.
PARENT_ID: Final = "parent_device_id"

# Member of a list entry that holds the category of a child.
CATEGORY: Final = "category"

# Category of a camera paired with a hub whose dump holds no entry of its own.
CAMERA_CATEGORY: Final = "camera"

# Member of a list entry a hub sets while a sensor follows the edges of its
# state, which a list entry built from the identity of a child leaves off.
FOLLOW_EDGE: Final = "status_follow_edge"

# Path to the component list of a device in its table, per dialect.
COMPONENTS: Final = {
    TapoKasaDialect.SMART: ("component_nego", "component_list"),
    TapoKasaDialect.CAMERA: (
        "getAppComponentList",
        "app_component",
        "app_component_list",
    ),
}

# Path to the system information of the first Kasa generation, which is its
# answer to the legacy discovery, and the members that name its family.
LEGACY_INFO: Final = ("system", "get_sysinfo")
LEGACY_FAMILIES: Final = ("type", "mic_type")

# Member of the management block of a discovery answer that names the login
# scheme of a SMART device, the schemes by that name, and the member that
# holds its login version.
MANAGEMENT: Final = "mgt_encrypt_schm"
SCHEME: Final = "encrypt_type"
SMART_SCHEMES: Final = {
    "KLAP": TapoKasaEncryption.KLAP,
    "AES": TapoKasaEncryption.AES,
    "TPAP": TapoKasaEncryption.TPAP,
}
LOGIN_VERSION: Final = "lv"

# Member of a discovery answer through which a camera offers the SPAKE2+ login.
TPAP_OFFER: Final = "tpap"

# Member of a discovery answer that names the family of the device.
DISCOVERED_FAMILY: Final = "device_type"

# Identifier of the n-th child of a replayed hub, from 1: forty hexadecimal
# digits like a real one, which no device of the corpus has.
CHILD_ID: Final = "C0{:038X}"

# Entries a hub of the dumps lists per page, as real hubs do.
HUB_PAGE: Final = 10


class Dump(NamedTuple):
    """File of the corpus: its folder and its name without extension."""

    folder: Folder
    stem: str

    @property
    def name(self) -> str:
        """Return the name of the dump, its folder included."""
        return f"{self.folder}/{self.stem}"


class Discovery(NamedTuple):
    """Answers a dump gives to discovery, as the discovery wire fake takes them.

    result is the description announced, secret the document a camera
    encrypts next to it, and legacy the answer to the legacy discovery of
    the first Kasa generation.
    """

    result: JsonObject | None
    secret: JsonObject | None
    legacy: JsonObject | None


class Unit(NamedTuple):
    """Replay of one dump, on its own or behind one of the hubs of our fixtures."""

    dump: Dump
    hub: str | None
    family: str
    category: str | None
    expected: Expected

    @override
    def __str__(self) -> str:
        """Return the name of the replay, the dump and the hub it is behind."""
        return (
            self.dump.name
            if self.hub is None
            else f"{self.dump.name} behind {self.hub}"
        )


def _at(value: object, path: tuple[str, ...]) -> object:
    """Return the value at a path of members, None when one is missing."""
    for member in path:
        value = as_object(value).get(member)
    return value


def _text(value: object, *members: str) -> str | None:
    """Return the first of some members of an object that is a text."""
    return next(
        (
            item
            for member in members
            if isinstance(item := as_object(value).get(member), str)
        ),
        None,
    )


def _items(value: object) -> Iterator[JsonObject]:
    """Yield the objects of a list, nothing when the value is no list."""
    for item in value if isinstance(value, list) else ():
        if isinstance(item, dict):
            yield item


def identity(content: JsonObject) -> JsonObject | None:
    """Return the identity of a converted device, None when its table lacks it."""
    found = _at(content["responses"], IDENTITY[TapoKasaDialect(content["dialect"])])
    return found if isinstance(found, dict) else None


def family(folder: Folder, content: JsonObject) -> str:
    """Return the family a dump announces, empty when it names none.

    The identity of the device says it, else its answer to discovery, else,
    for the first Kasa generation, its system information, which cameras
    nest one level deeper.
    """
    found = discovery(content)
    info = _at(found.legacy, LEGACY_INFO)
    return (
        (
            _text(_at(content, IDENTITY[dialect]), FAMILY[dialect])
            if (dialect := DIALECTS.get(folder)) is not None
            else None
        )
        or _text(found.result, DISCOVERED_FAMILY)
        or _text(info, *LEGACY_FAMILIES)
        or _text(as_object(info).get(LEGACY_INFO[0]), *LEGACY_FAMILIES)
        or ""
    )


def category(folder: Folder, content: JsonObject) -> str:
    """Return the category a hub lists the device of a child dump under.

    A camera dump holds its entry of the list of its hub, and a device of the
    SMART dialect says it in its identity; a camera without an entry is a
    camera.
    """
    if folder is Folder.CAMERA_CHILD:
        return _text(content.get(PARENT_ENTRY), CATEGORY) or CAMERA_CATEGORY
    return _text(_at(content, IDENTITY[TapoKasaDialect.SMART]), CATEGORY) or ""


def discovery(content: JsonObject) -> Discovery:
    """Return the answers of a dump to the current and the legacy discovery.

    The document the recorder decrypted is taken out of the description and
    becomes the secret the discovery wire fake encrypts again, as a device
    does for the key of each probe.
    """
    result = _at(content, (DISCOVERY, "result"))
    if isinstance(result, dict):
        result = deepcopy(result)
        secret = result.pop(SECRET, None)
    else:
        result = secret = None
    legacy = _at(content, LEGACY_INFO)
    return Discovery(
        result,
        secret if isinstance(secret, dict) else None,
        {LEGACY_INFO[0]: {LEGACY_INFO[1]: deepcopy(legacy)}}
        if isinstance(legacy, dict)
        else None,
    )


def encryption(
    dialect: TapoKasaDialect, result: JsonObject | None
) -> TapoKasaEncryption | None:
    """Return the login scheme a discovery answer announces, None without one.

    A camera logs in with SPAKE2+ when it offers it and with its digest login
    otherwise; a device of the SMART dialect with the scheme its management
    block names.
    """
    if result is None:
        return None
    if dialect is TapoKasaDialect.CAMERA:
        return (
            TapoKasaEncryption.TPAP
            if TPAP_OFFER in result
            else TapoKasaEncryption.PASSTHROUGH
        )
    return SMART_SCHEMES.get((_text(result.get(MANAGEMENT), SCHEME) or "").upper())


def login_version(result: JsonObject | None) -> int | None:
    """Return the login version a discovery answer announces, None without one."""
    version = as_object(as_object(result).get(MANAGEMENT)).get(LOGIN_VERSION)
    return version if type(version) is int else None


def _response(value: object) -> object | None:
    """Return what the table of a device holds for a stored answer.

    null is a success without result, an integer an error code and an object
    a result; anything else is no answer a device gives, and None.
    """
    if value is None:
        return 0
    if type(value) is int or isinstance(value, dict):
        return deepcopy(value)
    return None


def _native(value: object) -> JsonObject | None:
    """Return the modules of a stored answer to the read verb, None for another answer."""
    if isinstance(value, dict) and value.keys() == {NATIVE_GET}:
        modules = value[NATIVE_GET]
        return modules if isinstance(modules, dict) else None
    return None


def responses(content: JsonObject, dialect: TapoKasaDialect) -> dict[str, Any]:
    """Return the table of a device from the methods of its dump."""
    table: dict[str, Any] = {}
    for member, value in content.items():
        if member in (DISCOVERY, INLINE_CHILDREN, PARENT_ENTRY):
            continue
        if (
            dialect is TapoKasaDialect.CAMERA
            and member.startswith(NATIVE_PREFIX)
            and (modules := _native(value)) is not None
        ):
            table.setdefault(NATIVE_GET, {}).update(deepcopy(modules))
        elif (answer := _response(value)) is not None:
            table[member] = answer
    return table


def lookup_name(entry: JsonObject) -> str:
    """Return the name of the child dump of a list entry.

    It is the model, the region in brackets, the hardware version and the
    first word of the firmware version, as the files are named. The region of
    a device of the SMART dialect is its market, while its region member is a
    time zone.
    """
    firmware = (_text(entry, "fw_ver", "sw_ver") or "").split(maxsplit=1)
    return (
        f"{_text(entry, 'model', 'device_model') or ''}"
        f"({_text(entry, 'specs', 'region') or ''})"
        f"_{_text(entry, 'hw_ver') or ''}_{firmware[0] if firmware else ''}"
    )


def _identifier(table: JsonObject, dialect: TapoKasaDialect) -> str:
    """Return the identifier the identity in a table holds, empty without one."""
    return _text(_at(table, IDENTITY[dialect]), DEVICE_ID[dialect]) or ""


def _rename(content: JsonObject, child_id: str, hub_id: str) -> JsonObject:
    """Give a converted child a new identifier and its hub as parent, in place."""
    if (found := identity(content)) is not None:
        found[DEVICE_ID[TapoKasaDialect(content["dialect"])]] = child_id
        if PARENT_ID in found:
            found[PARENT_ID] = hub_id
    return content


class Corpus:
    """Dumps of a directory, read once each and handed out as copies."""

    def __init__(self, root: Path) -> None:
        """Take the dumps of a directory."""
        self.root = root
        self._contents: dict[Dump, JsonObject] = {}

    def _path(self, dump: Dump) -> Path:
        """Return the path of the file of a dump."""
        return self.root / dump.folder / f"{dump.stem}{SUFFIX}"

    def has(self, dump: Dump) -> bool:
        """Tell whether the corpus holds a dump."""
        return (path := self._path(dump)).is_file() and not path.is_symlink()

    def dumps(self, folder: Folder) -> tuple[Dump, ...]:
        """Return the dumps of a folder, in the order of their names."""
        return tuple(
            dump
            for path in sorted((self.root / folder).glob(f"*{SUFFIX}"))
            if self.has(dump := Dump(folder, path.stem))
        )

    def read(self, dump: Dump) -> JsonObject:
        """Return a copy of the content of a dump.

        A file larger than MAX_BYTES or that holds no JSON object raises
        ValueError, which only names the dump.
        """
        if (content := self._contents.get(dump)) is None:
            with self._path(dump).open("rb") as file:
                data = file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError(f"{dump.name} is larger than {MAX_BYTES} bytes")
            if not isinstance(content := json.loads(data), dict):
                raise ValueError(f"{dump.name} holds no JSON object")
            self._contents[dump] = content
        return deepcopy(content)

    def units(self) -> tuple[Unit, ...]:
        """Return every replay the corpus calls for.

        Each device reached directly is replayed on its own, with the outcome
        its family calls for. Each child dump is replayed behind every hub of
        our fixtures that pairs its category, where the hub must set up.
        """
        return (
            *(
                self._unit(dump)
                for folder in DEVICE_FOLDERS
                for dump in self.dumps(folder)
            ),
            *(
                unit
                for folder in CHILD_FOLDERS
                for dump in self.dumps(folder)
                for unit in self._child_units(dump)
            ),
        )

    def _unit(self, dump: Dump) -> Unit:
        """Return the replay of a device reached directly."""
        name = family(dump.folder, self.read(dump))
        return Unit(dump, None, name, None, expected(DIALECTS.get(dump.folder), name))

    def _child_units(self, dump: Dump) -> Iterator[Unit]:
        """Yield the replays of a child dump, one per hub of ours that pairs it."""
        content = self.read(dump)
        kind = category(dump.folder, content)
        for hub in synthetic_hubs(kind):
            yield Unit(
                dump, hub, family(dump.folder, content), kind, Expected.SUPPORTED
            )

    def convert(self, unit: Unit, page_size: int = HUB_PAGE) -> JsonObject:
        """Return the content of the simulated device of a replay.

        A hub serves its lists in pages of page_size entries.
        """
        if unit.hub is None:
            return self._device(unit.dump.folder, self.read(unit.dump), page_size)
        return self._behind(unit, page_size)

    def _device(
        self, folder: Folder, content: JsonObject, page_size: int | None
    ) -> JsonObject:
        """Return the content of the simulated device of a dump, children included."""
        dialect = DIALECTS[folder]
        table = responses(content, dialect)
        listed = CHILD_LIST[dialect] in table
        children = self._pair(table, dialect) if listed else {}
        children |= {
            child_id: self._device(folder, child, None)
            for child_id, child in as_object(content.get(INLINE_CHILDREN)).items()
            if isinstance(child, dict)
        }
        found = discovery(content)
        return {
            "dialect": dialect,
            "encryption": encryption(dialect, found.result),
            "login_version": login_version(found.result),
            "discovery": None
            if found.result is None
            else {"result": found.result}
            | ({} if found.secret is None else {"secret": found.secret}),
            "responses": table,
            "page_size": page_size if listed else None,
            "children": children,
        }

    def _pair(self, table: JsonObject, dialect: TapoKasaDialect) -> dict[str, Any]:
        """Return the children of a hub of the dumps, renaming them in its lists.

        The lists are joined by identifier, never by position. An entry
        whose child dump the corpus lacks gets a device that answers nothing.
        """
        hub_id = _identifier(table, dialect)
        renamed: dict[str, str] = {}
        children: dict[str, Any] = {}
        for entry in _items(as_object(table[CHILD_LIST[dialect]]).get(CHILD_LIST_KEY)):
            if isinstance(old := entry.get("device_id"), str):
                child_id = renamed.setdefault(old, CHILD_ID.format(len(renamed) + 1))
                entry["device_id"] = child_id
                children[child_id] = self._listed(entry, child_id, hub_id)
        for entry in _items(
            as_object(table.get(COMPONENT_LIST[dialect])).get(COMPONENT_LIST_KEY)
        ):
            if isinstance(old := entry.get("device_id"), str):
                entry["device_id"] = renamed.setdefault(
                    old, CHILD_ID.format(len(renamed) + 1)
                )
        return children

    def _listed(self, entry: JsonObject, child_id: str, hub_id: str) -> JsonObject:
        """Return the content of the child of a list entry, from its dump."""
        folder = (
            Folder.CAMERA_CHILD
            if entry.get(CATEGORY) in CAMERA_CATEGORIES
            else Folder.SMART_CHILD
        )
        if not self.has(dump := Dump(folder, lookup_name(entry))):
            return {"dialect": DIALECTS[folder], "responses": {}}
        return _rename(self._device(folder, self.read(dump), None), child_id, hub_id)

    def _behind(self, unit: Unit, page_size: int) -> JsonObject:
        """Return the content of a hub of our fixtures that lists the device of a dump.

        The list entry is the one the dump holds for a camera, else the
        identity of the device, and the component list the one it negotiates.
        """
        hub = fixture_content(unit.hub)
        dialect = TapoKasaDialect(hub["dialect"])
        hub_id = _identifier(hub["responses"], dialect)
        child_id = CHILD_ID.format(1)
        content = self.read(unit.dump)
        child = _rename(self._device(unit.dump.folder, content, None), child_id, hub_id)
        child_dialect = DIALECTS[unit.dump.folder]
        entry = (
            as_object(content.get(PARENT_ENTRY))
            or {**as_object(identity(child)), CATEGORY: CAMERA_CATEGORY}
            if unit.dump.folder is Folder.CAMERA_CHILD
            else as_object(identity(child)) | {FOLLOW_EDGE: False}
        )
        hub["responses"] |= {
            CHILD_LIST[dialect]: {
                CHILD_LIST_KEY: [
                    {**deepcopy(entry), "device_id": child_id, PARENT_ID: hub_id}
                ],
                "start_index": 0,
                "sum": 1,
            },
            COMPONENT_LIST[dialect]: {
                COMPONENT_LIST_KEY: [
                    {
                        "device_id": child_id,
                        "component_list": deepcopy(
                            _at(child["responses"], COMPONENTS[child_dialect])
                        )
                        or [],
                    }
                ],
                "start_index": 0,
                "sum": 1,
            },
        }
        return hub | {"children": {child_id: child}, "page_size": page_size}
