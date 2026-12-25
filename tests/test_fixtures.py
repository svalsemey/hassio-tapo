"""Meta-tests of the fixture corpus of the Tapo / Kasa tests.

The fixtures are written by hand for this repository, with values chosen by
their author and synthetic identifiers. These tests keep them that way: each
file holds only the members FakeDevice reads, nothing a recorder of another
project leaves behind in its dumps, and only identifiers of the synthetic
ranges of the corpus. No identifier of a device is found in two files: only
the hardware and manufacturer identifiers of a model are shared, by the
fixtures of that model and by no other.

The corpus as a whole covers every kind of device, login scheme, dialect and
child category the integration knows, and every variant state the tests rely
on (an offline child, a log with an id out of order, a firmware download in
each of its states, a child list longer than a page, and so on), so that
removing a fixture or changing a value cannot silently take a case away. A
hub lists each of its children under the identifier the fixture keys its
content with, in its child list and in its component list, and a hub that
leads the Matter controllers of the home names itself their leader.

The scanner that looks for foreign material is itself checked on generated
values, so that it is known to find what it looks for and to let the
synthetic values through.
"""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import suppress
from functools import cache
from ipaddress import AddressValueError, IPv4Address, IPv4Network
from math import inf
import re
from typing import Any, Final, NamedTuple

from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
    as_object,
)
from hypothesis import example, given, strategies as st
import pytest

from .fake_device import (
    ALL_FIXTURES,
    CAMERA_FIXTURES,
    CHILD_LIST,
    CHILD_MEMBERS,
    COMPONENT_LIST,
    COMPONENT_LIST_KEY,
    FIXTURES,
    HUB_FIXTURES,
    MEMBERS,
    SMART_FIXTURES,
    FakeDevice,
    fixture_content,
    fixtures_with_child,
    listed_entries,
)

# Text the recorder of another project leaves in its dumps in place of what it
# masks, in clear and in Base64.
MASKING_TOKENS: Final = (
    "#MASKED_NAME#",
    "#MASKED_SSID#",
    "I01BU0tFRF9OQU1FIw==",
    "I01BU0tFRF9TU0lEIw==",
    "SCRUBBED_CHILD_DEVICE_ID_",
    "#SCRUBBED_MAPDATA#",
)

# Identifier made of zeros only, at the lengths recorders mask device,
# hardware and firmware identifiers with.
ZERO_IDENTIFIER: Final = re.compile(
    r"(?<![0-9A-Fa-f])(?:0{16}|0{32}|0{40})(?![0-9A-Fa-f])"
)

# Hardware address written with dashes or colons, hardware address written
# without separators, and the start of every address of the corpus, in the
# locally administered range.
MAC_ADDRESS: Final = re.compile(
    r"(?<![0-9A-Fa-f:-])[0-9A-Fa-f]{2}([-:])[0-9A-Fa-f]{2}(?:\1[0-9A-Fa-f]{2}){4}"
    r"(?![0-9A-Fa-f:-])"
)
PLAIN_MAC: Final = re.compile(r"[0-9A-Fa-f]{12}")
MAC_BLOCK: Final = "02000000"

# IPv4 address, and the networks the addresses of the corpus belong to: the
# documentation block and the loopback network.
IPV4_ADDRESS: Final = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
DOCUMENTATION_NETWORK: Final = IPv4Network("192.0.2.0/24")
ALLOWED_NETWORKS: Final = (DOCUMENTATION_NETWORK, IPv4Network("127.0.0.0/8"))

# E-mail address, and the only domain the corpus uses.
EMAIL_ADDRESS: Final = re.compile(r"[^\s@\"]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
EMAIL_DOMAIN: Final = "example.com"

# Start of a PEM block, which carries a key or a certificate.
PEM_BLOCK: Final = "-----BEGIN"

# Members that carry a session token or a cookie.
SECRET_MEMBER: Final = re.compile(r"stok|.*token|.*cookie", re.IGNORECASE)

# Members whose value names a network, and the only network of the corpus.
NETWORK_MEMBERS: Final = frozenset(
    {"backup_wifi", "ssid", "connect_ssid", "current_ssid"}
)
NETWORK: Final = "ExampleNet"

# Members holding the identifier of the device they describe, and members
# holding the hardware, manufacturer or firmware identifier of its model.
DEVICE_ID_MEMBERS: Final = frozenset({"device_id", "dev_id", "original_device_id"})
HARDWARE_ID_MEMBERS: Final = frozenset({"hw_id", "oem_id"})
FIRMWARE_ID_MEMBER: Final = "fw_id"

# Members that hold an address of a device on the local network.
ADDRESS_MEMBERS: Final = frozenset({"ip", "local_ip", "ipaddr", "gateway"})

# Members that hold a position on the Earth, which the corpus leaves at zero.
POSITION_MEMBERS: Final = frozenset({"latitude", "longitude"})

# Members that name other devices rather than the one they describe, the
# parameters of the requests a selection answers included.
REFERENCE_MEMBERS: Final = frozenset(
    {"parent_device_id", "temp_sensor_device_id", "mac_list", "params"}
)

# Role a hub reports when it leads the Matter controllers of the home, whose
# leader it then names by its own identifier.
MATTER_LEADER: Final = "leader"

# Kind of device of each type a device announces, and of each sub-GHz
# category; any other sub-GHz category is an accessory.
FAMILY_KINDS: Final = {
    "SMART.IPCAMERA": "CAMERA",
    "SMART.TAPODOORBELL": "DOORBELL",
    "SMART.TAPOHUB": "HUB",
    "SMART.KASAHUB": "HUB",
    "SMART.TAPOCHIME": "CHIME",
}
CATEGORY_KINDS: Final = {
    "subg.trigger.motion-sensor": "MOTION_SENSOR",
    "subg.trigger.contact-sensor": "CONTACT_SENSOR",
    "subg.trigger.water-leak-sensor": "LEAK_SENSOR",
    "subg.trigger.temp-hmdt-sensor": "CLIMATE_SENSOR",
    "subg.trigger.button": "BUTTON",
    "subg.plugswitch.switch": "SWITCH",
    "subg.trv": "THERMOSTAT",
}
SUB_GHZ: Final = "subg"
ACCESSORY: Final = "ACCESSORY"

# Categories of the children a hub relays to as cameras, and of those it
# lists without relaying anything to them.
CAMERA_CATEGORIES: Final = frozenset({"camera", "ipcamera"})
REMOTE_CATEGORY: Final = "ir.remote"

# Time on the clock of the devices of the corpus, before which none of their
# planned events falls.
FIXTURE_TIME: Final = 1766239255

# States a valve reports alone in trv_states.
VALVE_STATES: Final = (
    "heating",
    "low_battery",
    "progress_calibration",
    "hold_on",
    "shutdown",
    "device_error",
)

# Statuses of a firmware download, each of which some child reports.
DOWNLOAD_STATUSES: Final = (0, 1, 2, 3, 4, -1001, -1002, -1003, -1004, -1005, 7)


class Child(NamedTuple):
    """One child a hub fixture lists: the hub, its list entry and its content."""

    hub: JsonObject
    entry: JsonObject
    content: JsonObject

    @property
    def model(self) -> str:
        """Return the model the hub lists the child under."""
        return model_of(self.entry)

    @property
    def category(self) -> str:
        """Return the category the hub lists the child under."""
        category: str = self.entry["category"]
        return category

    @property
    def responses(self) -> JsonObject:
        """Return the response table of the child, empty without one."""
        return as_object(self.content.get("responses"))

    @property
    def info(self) -> JsonObject:
        """Return what the child reports about itself, empty without it."""
        return as_object(self.responses.get("get_device_info"))

    @property
    def logs(self) -> list[JsonObject]:
        """Return the trigger log of the child, empty without one."""
        logs: list[JsonObject] = self.content.get("trigger_logs") or []
        return logs

    @property
    def download(self) -> JsonObject:
        """Return the state of the firmware download of the child."""
        return as_object(self.responses.get("get_fw_download_state"))

    @property
    def offer(self) -> JsonObject:
        """Return the firmware the cloud offers the child."""
        return as_object(self.responses.get("get_latest_fw"))

    def logged(self, event: str) -> bool:
        """Tell whether the trigger log of the child holds an event."""
        return any(entry["event"] == event for entry in self.logs)

    def deviations(self) -> set[int]:
        """Return the signs of the comfort deviations the child is listed with."""
        return {
            (value > 0) - (value < 0)
            for key in ("current_temp_exception", "current_humidity_exception")
            if isinstance(value := self.entry.get(key), int)
        }

    def rotations(self) -> set[int]:
        """Return the signs of the rotations the trigger log of the child holds."""
        return {
            (degrees > 0) - (degrees < 0)
            for entry in self.logs
            if (degrees := as_object(entry.get("params")).get("rotate_deg"))
        }


def dialect_of(content: JsonObject) -> TapoKasaDialect:
    """Return the dialect of the device of a fixture."""
    return TapoKasaDialect(content.get("dialect", TapoKasaDialect.CAMERA))


def identity_of(content: JsonObject) -> JsonObject:
    """Return what the device of a fixture reports about itself."""
    return FakeDevice.from_content(content).identity


def family_of(content: JsonObject) -> str:
    """Return the kind of the device of a fixture, failing for an unknown type."""
    identity = identity_of(content)
    return FAMILY_KINDS[identity.get("type") or identity["device_type"]]


def model_of(info: JsonObject) -> str:
    """Return the model an object names, without the region of discovery."""
    model: str = info.get("model") or info.get("device_model") or ""
    return model.partition("(")[0]


def mac_of(text: str) -> str:
    """Return a hardware address in one spelling, upper case without separators."""
    return re.sub("[-:]", "", text).upper()


def is_sub_ghz(category: str) -> bool:
    """Tell whether a category is one of the sub-GHz radio."""
    return category.partition(".")[0] == SUB_GHZ


def decoded(text: str) -> str | None:
    """Return the readable text a Base64 text decodes to, None if it does not."""
    with suppress(Base64Error, UnicodeDecodeError):
        if (clear := b64decode(text, validate=True).decode()) and clear.isprintable():
            return clear
    return None


def children_of(content: JsonObject) -> Iterator[Child]:
    """Yield every child a fixture lists, with its own content."""
    children = content.get("children", {})
    for entry in listed_entries(content["responses"], dialect_of(content)):
        yield Child(content, entry, children.get(entry["device_id"], {}))


def hubs() -> Iterator[JsonObject]:
    """Yield the content of every hub fixture."""
    yield from map(fixture_content, HUB_FIXTURES)


def walk(value: Any, member: str = "") -> Iterator[tuple[str, Any]]:
    """Yield every value under a JSON value with the member it is found under.

    The elements of a list are found under the member of the list, and the
    names of the members are found under the empty member.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            yield "", key
            yield key, item
            yield from walk(item, key)
    elif isinstance(value, list):
        for item in value:
            yield member, item
            yield from walk(item, member)


def texts(value: Any) -> Iterator[tuple[str, str]]:
    """Yield every text of a JSON value with its member, Base64 ones decoded too."""
    for member, item in walk(value):
        if isinstance(item, str):
            yield member, item
            if (clear := decoded(item)) is not None:
                yield member, clear


def allowed_address(member: str, text: str) -> bool:
    """Tell whether a dotted quad is an address of the corpus or a mask."""
    try:
        address = IPv4Address(text)
    except AddressValueError:
        return True
    if "mask" in member:
        with suppress(ValueError):
            return IPv4Network(f"0.0.0.0/{text}").prefixlen > 0
    return any(address in network for network in ALLOWED_NETWORKS)


def foreign(member: str, text: str) -> str | None:
    """Return why a text found under a member is foreign material, None if not."""
    if text and SECRET_MEMBER.fullmatch(member):
        return f"value of {member}"
    if token := next((token for token in MASKING_TOKENS if token in text), None):
        return f"masking token {token}"
    if ZERO_IDENTIFIER.search(text):
        return "identifier made of zeros"
    if PEM_BLOCK in text:
        return "PEM block"
    if address := next(
        (
            match[0]
            for match in MAC_ADDRESS.finditer(text)
            if not mac_of(match[0]).startswith(MAC_BLOCK)
        ),
        None,
    ):
        return f"hardware address {address}"
    if member == "mac" and PLAIN_MAC.fullmatch(text) and not text.startswith(MAC_BLOCK):
        return f"hardware address {text}"
    if address := next(
        (
            match[0]
            for match in IPV4_ADDRESS.finditer(text)
            if not allowed_address(member, match[0])
        ),
        None,
    ):
        return f"network address {address}"
    if address := next(
        (
            match[0]
            for match in EMAIL_ADDRESS.finditer(text)
            if match[1].lower() != EMAIL_DOMAIN
        ),
        None,
    ):
        return f"e-mail address {address}"
    return None


def identifiers(
    value: Any, member: str = "", model: str = ""
) -> Iterator[tuple[str, str, str]]:
    """Yield the identifiers of the devices a JSON value describes.

    Each comes with its member and the model of the object it belongs to,
    hardware addresses in one spelling. Members that name other devices are
    left out.
    """
    if isinstance(value, dict):
        model = model_of(value) or model
        for key, item in value.items():
            if key not in REFERENCE_MEMBERS:
                yield from identifiers(item, key, model)
    elif isinstance(value, list):
        for item in value:
            yield from identifiers(item, member, model)
    elif isinstance(value, str) and value:
        if member == "mac":
            yield member, mac_of(value), model
        elif member in DEVICE_ID_MEMBERS | HARDWARE_ID_MEMBERS | {FIRMWARE_ID_MEMBER}:
            yield member, value, model


@cache
def device_identifiers(name: str) -> frozenset[str]:
    """Return the identifiers of the devices of a fixture, those of models aside."""
    return frozenset(
        value
        for member, value, _ in identifiers(fixture_content(name))
        if member not in HARDWARE_ID_MEMBERS
    )


def check_schema(content: JsonObject, members: frozenset[str] = MEMBERS) -> None:
    """Check the members of a fixture or of a child, its children included."""
    assert set(content) <= members
    assert isinstance(content["responses"], dict)
    assert dialect_of(content) in TapoKasaDialect
    if "encryption" in content:
        assert TapoKasaEncryption(content["encryption"])
    if "discovery" in content:
        assert set(content["discovery"]) <= {"result", "secret"}
        assert isinstance(content["discovery"]["result"], dict)
        assert isinstance(content["discovery"].get("secret", {}), dict)
    if "login_version" in content:
        assert content["login_version"] in (1, 2)
    if "page_size" in content:
        assert isinstance(content["page_size"], int)
        assert content["page_size"] > 0
    for entry in content.get("trigger_logs", ()):
        assert set(entry) <= {"id", "timestamp", "event", "params"}
        assert isinstance(entry["id"], int)
        assert isinstance(entry["timestamp"], int)
        assert isinstance(entry["event"], str)
        assert isinstance(entry.get("params", {}), dict)
    for child in content.get("children", {}).values():
        check_schema(child, CHILD_MEMBERS)


def kinds_of(content: JsonObject) -> Iterator[str]:
    """Yield the kinds of device of a fixture, its children included."""
    yield family_of(content)
    for child in children_of(content):
        if child.category in CAMERA_CATEGORIES:
            yield FAMILY_KINDS[child.entry["device_type"]]
        elif child.category in CATEGORY_KINDS:
            yield CATEGORY_KINDS[child.category]
        elif is_sub_ghz(child.category):
            yield ACCESSORY


def encryption_of(content: JsonObject) -> str:
    """Return the login scheme of a fixture, the one of its dialect by default."""
    encryption: str = content.get("encryption") or (
        TapoKasaEncryption.KLAP
        if dialect_of(content) is TapoKasaDialect.SMART
        else TapoKasaEncryption.PASSTHROUGH
    )
    return encryption


def answers(content: JsonObject, method: str) -> list[JsonObject]:
    """Return every answer the table of a fixture holds for a method."""
    value = content["responses"].get(method)
    return [as_object(item) for item in (value if isinstance(value, list) else [value])]


def component_ids(content: JsonObject) -> list[str]:
    """Return the identifiers the component list of a hub holds, in order."""
    return [
        component["device_id"]
        for answer in answers(content, COMPONENT_LIST[dialect_of(content)])
        for component in answer.get(COMPONENT_LIST_KEY, ())
    ]


def originals(hub: JsonObject) -> Counter[str]:
    """Count the children of a hub that each original device is split into."""
    return Counter(
        child.entry["original_device_id"]
        for child in children_of(hub)
        if "original_device_id" in child.entry
    )


# States some child of the corpus is in, each told from one child.
CHILD_VARIANTS: Final = {
    "offline": lambda child: child.entry.get("status") == "offline",
    "low battery": lambda child: child.entry.get("at_low_battery") is True,
    "switch with a low battery": lambda child: child.entry.get("is_low") is True,
    "switch with its LED off": lambda child: (
        child.model == "S210" and child.entry.get("led_off") == 1
    ),
    "fahrenheit": lambda child: child.entry.get("temp_unit") == "fahrenheit",
    "T315 below zero": lambda child: (
        child.model == "T315" and child.entry["current_temp"] < 0
    ),
    "frost protection": lambda child: child.entry.get("frost_protection_on") is True,
    "child protection": lambda child: child.entry.get("child_protection") is True,
    "target at the minimum": lambda child: (
        "min_control_temp" in child.entry
        and child.entry["target_temp"] == child.entry["min_control_temp"]
    ),
    "target at the maximum": lambda child: (
        "max_control_temp" in child.entry
        and child.entry["target_temp"] == child.entry["max_control_temp"]
    ),
    **{
        f"valve {state}": (
            lambda child, state=state: child.entry.get("trv_states") == [state]
        )
        for state in VALVE_STATES
    },
    "valve heating with a low battery": lambda child: (
        child.entry.get("trv_states") == ["heating", "low_battery"]
    ),
    "valve in no state": lambda child: child.entry.get("trv_states") == [],
    "valve listed without battery": lambda child: (
        child.model == "KE100" and "battery_percentage" not in child.entry
    ),
    "valve boost listed, settings reported": lambda child: (
        "boost" in child.entry
        and "boost_temp" in child.info
        and "boost_temp" not in child.entry
    ),
    "valve held until later": lambda child: (
        child.info.get("hold_on") is True
        and child.info["hold_on_remain_time"] > FIXTURE_TIME
    ),
    "valve schedule later, humidity offset": lambda child: (
        child.model == "KE110"
        and child.info.get("next_schedule_time", 0) > FIXTURE_TIME
        and child.info.get("humidity_offset", 0) != 0
    ),
    "valve humidity listed only": lambda child: (
        child.model == "KE100"
        and child.entry.get("current_humidity") == 0
        and bool(child.info)
        and "current_humidity" not in child.info
    ),
    "T310 deviation below": lambda child: (
        child.model == "T310" and -1 in child.deviations()
    ),
    "T310 deviation above": lambda child: (
        child.model == "T310" and 1 in child.deviations()
    ),
    "KE110 deviation below": lambda child: (
        child.model == "KE110" and -1 in child.deviations()
    ),
    "KE110 deviation above": lambda child: (
        child.model == "KE110" and 1 in child.deviations()
    ),
    "leak muted": lambda child: (
        child.entry.get("water_leak_status") == "water_leak"
        and child.entry.get("in_alarm") is False
    ),
    "leak sensor dry": lambda child: (
        child.entry.get("water_leak_status") == "water_dry"
    ),
    "leak sensor never triggered": lambda child: (
        child.model == "T300" and child.entry.get("trigger_timestamp") == 0
    ),
    "firmware version without build": lambda child: bool(
        re.fullmatch(r"\d+\.\d+\.\d+", child.entry.get("fw_ver", ""))
    ),
    "unknown sub-GHz category": lambda child: (
        is_sub_ghz(child.category) and child.category not in CATEGORY_KINDS
    ),
    "infrared remote": lambda child: child.category == REMOTE_CATEGORY,
    "camera asleep": lambda child: (
        child.category in CAMERA_CATEGORIES and child.content.get("responses") == {}
    ),
    "button log out of order": lambda child: (
        child.model == "S200B"
        and any(
            newer["id"] <= older["id"]
            for newer, older in zip(child.logs, child.logs[1:], strict=False)
        )
    ),
    "empty trigger log": lambda child: child.content.get("trigger_logs") == [],
    "button log empty behind a camera hub": lambda child: (
        child.model == "S200B"
        and dialect_of(child.hub) is TapoKasaDialect.CAMERA
        and as_object(child.responses.get("get_trigger_logs")).get("sum") == 0
    ),
    "button reporting its keys": lambda child: "master_key" in child.info,
    "rotation clockwise": lambda child: 1 in child.rotations(),
    "rotation anticlockwise": lambda child: -1 in child.rotations(),
    "contact kept open": lambda child: child.logged("keepOpen"),
    "climate too dry": lambda child: child.logged("tooDry"),
    "offer without size": lambda child: (
        child.offer.get("need_to_upgrade") is True and "fw_size" not in child.offer
    ),
    **{
        f"download status {status}": (
            lambda child, status=status: child.download.get("status") == status
        )
        for status in DOWNLOAD_STATUSES
    },
    "download without times": lambda child: (
        child.download.get("status") == 1
        and not {"upgrade_time", "reboot_time"} & set(child.download)
    ),
    "downloaded and already running": lambda child: (
        child.download.get("status") == 3
        and child.offer.get("fw_ver") == child.entry.get("fw_ver")
    ),
}

# States some hub of the corpus is in, each told from the content of one hub.
HUB_VARIANTS: Final = {
    "nothing paired": lambda hub: not any(children_of(hub)),
    "child list longer than a page": lambda hub: (
        hub.get("page_size", inf) < len(list(children_of(hub)))
    ),
    "component list in another order": lambda hub: (
        component_ids(hub)
        not in (
            [],
            [
                child.entry["device_id"]
                for child in children_of(hub)
                if child.category != REMOTE_CATEGORY
            ],
        )
    ),
    "component list without its list": lambda hub: any(
        COMPONENT_LIST_KEY not in answer
        for answer in answers(hub, COMPONENT_LIST[dialect_of(hub)])
    ),
    "child list without its list once": lambda hub: (
        any(children_of(hub))
        and any(
            "child_device_list" not in answer
            for answer in answers(hub, CHILD_LIST[dialect_of(hub)])
        )
    ),
    "children of one original device": lambda hub: any(
        count > 1 for count in originals(hub).values()
    ),
    "SMART hub without alarm settings": lambda hub: (
        dialect_of(hub) is TapoKasaDialect.SMART
        and "get_alarm_configure" not in hub["responses"]
    ),
    "TPAP announced in discovery": lambda hub: (
        as_object(
            as_object(as_object(hub.get("discovery")).get("result")).get(
                "mgt_encrypt_schm"
            )
        ).get("encrypt_type")
        == "TPAP"
    ),
    "link to the network reported": lambda hub: (
        ("current_ssid", NETWORK) in walk(answers(hub, "getConnectStatus"))
    ),
}


@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
def test_fixture_schema(fixture_name: str) -> None:
    """Test that a fixture holds only what FakeDevice reads, its children too."""
    content = fixture_content(fixture_name)

    check_schema(content)
    assert FakeDevice.load(fixture_name).dialect is dialect_of(content)


@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
def test_no_foreign_material(fixture_name: str) -> None:
    """Test that a fixture holds nothing a dump of a real device would."""
    assert [
        (member, text, reason)
        for member, text in texts(fixture_content(fixture_name))
        if (reason := foreign(member, text))
    ] == []


@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
def test_synthetic_identifiers(fixture_name: str) -> None:
    """Test that the identifiers of a fixture are synthetic and its own."""
    content = fixture_content(fixture_name)
    announced = as_object(as_object(content.get("discovery")).get("result"))
    device_ids = {
        value
        for member, value, _ in identifiers(content)
        if member in DEVICE_ID_MEMBERS
    }

    for member, value, _ in identifiers(content):
        if member == "mac":
            assert re.fullmatch(f"{MAC_BLOCK}[0-9A-F]{{4}}", value)
        elif member in DEVICE_ID_MEMBERS and value != announced.get(member):
            # A hub derives the identifier of a child built into it from its
            # own, which the child identifier extends.
            assert re.fullmatch("[0-9A-Fa-f]{40}", value) or (
                re.fullmatch("[0-9A-Fa-f]{48}", value) and value[:40] in device_ids
            )
        else:
            assert re.fullmatch("[0-9a-fA-F]{32}", value)
    assert not device_identifiers(fixture_name) & frozenset().union(
        *(device_identifiers(name) for name in ALL_FIXTURES if name != fixture_name)
    )
    for member, item in walk(content):
        if member in ADDRESS_MEMBERS and isinstance(item, str):
            assert IPv4Address(item) in DOCUMENTATION_NETWORK
        elif member in NETWORK_MEMBERS and isinstance(item, str):
            assert NETWORK in (item, decoded(item)) or not item
        elif member in POSITION_MEMBERS:
            assert item == 0


def test_hardware_identifiers_belong_to_one_model() -> None:
    """Test that a hardware or manufacturer identifier names a single model."""
    models: defaultdict[str, set[str]] = defaultdict(set)
    for name in ALL_FIXTURES:
        for member, value, model in identifiers(fixture_content(name)):
            if member in HARDWARE_ID_MEMBERS:
                models[value].add(model)

    assert {value: found for value, found in models.items() if len(found) > 1} == {}


def test_corpus_covers() -> None:
    """Test that the corpus covers every kind, scheme, category and state."""
    contents = list(map(fixture_content, ALL_FIXTURES))
    children = [child for content in contents for child in children_of(content)]
    doorbells = {
        mac_of(identity_of(content)["mac"])
        for content in contents
        if family_of(content) == "DOORBELL"
    }

    assert {kind.name for kind in TapoKasaDeviceKind} <= {
        kind for content in contents for kind in kinds_of(content)
    }
    assert {encryption.value for encryption in TapoKasaEncryption} <= set(
        map(encryption_of, contents)
    )
    assert set(TapoKasaDialect) == set(map(dialect_of, contents))
    assert set(CATEGORY_KINDS) | CAMERA_CATEGORIES <= {
        child.category for child in children
    }
    assert [
        variant
        for variant, check in CHILD_VARIANTS.items()
        if not any(map(check, children))
    ] == []
    assert [
        variant
        for variant, check in HUB_VARIANTS.items()
        if not any(map(check, hubs()))
    ] == []
    assert max(Counter(model_of(identity_of(hub)) for hub in hubs()).values()) > 1
    assert any(
        count > 1 and mac in doorbells
        for mac, count in Counter(
            mac_of(mac)
            for content in contents
            for answer in answers(content, "get_pair_list")
            for mac in answer.get("mac_list", ())
        ).items()
    )


@pytest.mark.parametrize("fixture_name", HUB_FIXTURES)
def test_child_ids_match(fixture_name: str) -> None:
    """Test that a hub lists its children under the identifiers they answer to."""
    content = fixture_content(fixture_name)
    hub_id = FakeDevice.load(fixture_name).device_id
    listed = [child.entry for child in children_of(content)]
    relayed = {
        entry["device_id"] for entry in listed if entry["category"] != REMOTE_CATEGORY
    }
    components = component_ids(content)

    assert set(content.get("children", {})) == relayed
    assert set(components) == relayed or not components
    assert len(components) == len(set(components))
    assert len(listed) == len({entry["device_id"] for entry in listed})
    assert all(entry["parent_device_id"] == hub_id for entry in listed)
    assert all(
        entry["category"] in CAMERA_CATEGORIES | {REMOTE_CATEGORY}
        or is_sub_ghz(entry["category"])
        for entry in listed
    )
    for device_id, child in content.get("children", {}).items():
        info = FakeDevice.from_content(child, CHILD_MEMBERS).identity
        assert info.get("device_id", info.get("dev_id", device_id)) == device_id


def test_matter_leader_names_itself() -> None:
    """Test that a hub leading the Matter controllers of the home names itself."""
    leaders = [
        (name, section["dev_id"], section["matter_controller_leader_dev_id"])
        for name in HUB_FIXTURES
        for _, section in walk(fixture_content(name))
        if isinstance(section, dict)
        and section.get("matter_controller_occupation") == MATTER_LEADER
    ]

    assert leaders
    assert [leader for leader in leaders if leader[1] != leader[2]] == []


def test_fixture_index() -> None:
    """Test that the index of the fixtures is read from the files."""
    assert tuple(sorted(path.stem for path in FIXTURES.glob("*.json"))) == ALL_FIXTURES
    assert set(SMART_FIXTURES) | set(CAMERA_FIXTURES) == set(ALL_FIXTURES)
    assert not set(SMART_FIXTURES) & set(CAMERA_FIXTURES)
    assert set(SMART_FIXTURES) == {
        name
        for name in ALL_FIXTURES
        if dialect_of(fixture_content(name)) is TapoKasaDialect.SMART
    }
    assert {"hub_h200", "hub_h100", "hub_h100_empty", "hub_h500"} <= set(HUB_FIXTURES)
    assert not {"camera_c225", "chime_d100c", "doorbell_d225"} & set(HUB_FIXTURES)
    assert fixtures_with_child("subg.trv") == tuple(
        name
        for name in ALL_FIXTURES
        if any(
            child.category == "subg.trv" for child in children_of(fixture_content(name))
        )
    )
    assert set(fixtures_with_child("subg.trigger")) > set(
        fixtures_with_child("subg.trigger.button")
    )
    assert "hub_h200" in fixtures_with_child("camera")
    assert "hub_h500_ipcamera" not in fixtures_with_child("camera")
    assert fixtures_with_child("subg.trig") == ()
    assert fixtures_with_child("subg.trigger.button.extra") == ()


@given(
    prefix=st.text(alphabet="abcdef ", max_size=8),
    token=st.sampled_from(MASKING_TOKENS),
    suffix=st.text(alphabet="abcdef ", max_size=8),
)
def test_scanner_finds_masking_tokens(prefix: str, token: str, suffix: str) -> None:
    """Test that a masking token is found wherever it sits in a text."""
    assert foreign("nickname", f"{prefix}{token}{suffix}") == f"masking token {token}"


@given(address=st.binary(min_size=6, max_size=6), separator=st.sampled_from("-:"))
@example(address=bytes.fromhex("020000001234"), separator="-")
@example(address=bytes.fromhex("020000011234"), separator=":")
def test_scanner_tells_hardware_addresses(address: bytes, separator: str) -> None:
    """Test that only the hardware addresses of the synthetic block pass."""
    text = separator.join(f"{byte:02X}" for byte in address)
    synthetic = address.hex().startswith(MAC_BLOCK)

    assert (foreign("mac", text) is None) is synthetic
    assert (foreign("mac", address.hex().upper()) is None) is synthetic
    assert (foreign("note", f"at {text.lower()}.") is None) is synthetic


@given(address=st.ip_addresses(v=4))
@example(address=IPv4Address("192.0.2.200"))
@example(address=IPv4Address("127.0.0.1"))
@example(address=IPv4Address("192.0.3.1"))
def test_scanner_tells_network_addresses(address: IPv4Address) -> None:
    """Test that only the addresses of the documentation and loopback blocks pass."""
    assert (foreign("ip", str(address)) is None) is any(
        address in network for network in ALLOWED_NETWORKS
    )


@pytest.mark.parametrize(
    ("member", "text", "allowed"),
    [
        ("netmask", "255.255.255.0", True),
        ("netmask", "255.0.255.0", False),
        ("netmask", "0.0.0.0", False),
        ("netmask", "10.0.0.1", False),
        ("ip", "255.255.255.0", False),
        ("sw_version", "1.3.6.999", True),
    ],
)
def test_scanner_tells_masks(member: str, text: str, allowed: bool) -> None:
    """Test that masks pass only under a member that holds one."""
    assert (foreign(member, text) is None) is allowed


@given(
    local=st.from_regex(r"[a-z][a-z0-9.]{0,10}[a-z]", fullmatch=True),
    domain=st.from_regex(
        r"[A-Za-z0-9-]{1,12}(?:\.[A-Za-z0-9-]{1,12}){0,2}\.[a-z]{2,6}", fullmatch=True
    ),
)
@example(local="user", domain="example.com")
@example(local="user", domain="Example.COM")
@example(local="user", domain="example.org")
def test_scanner_tells_email_addresses(local: str, domain: str) -> None:
    """Test that only the e-mail addresses of the example domain pass."""
    assert (foreign("account", f"{local}@{domain}") is None) is (
        domain.lower() == EMAIL_DOMAIN
    )


@given(
    member=st.sampled_from(["stok", "token", "user_token", "Cookie", "set_cookie"]),
    value=st.text(min_size=1, max_size=20),
)
def test_scanner_finds_session_values(member: str, value: str) -> None:
    """Test that any value of a token or cookie member is foreign."""
    assert foreign(member, value) == f"value of {member}"


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("0" * 16, "identifier made of zeros"),
        ("0" * 32, "identifier made of zeros"),
        ("0" * 40, "identifier made of zeros"),
        ("0" * 19, None),
        ("a" + "0" * 32, None),
        ("-----BEGIN PUBLIC KEY-----", "PEM block"),
        ("stok", None),
    ],
)
def test_scanner_finds_masks_and_keys(text: str, reason: str | None) -> None:
    """Test the identifiers made of zeros and the PEM blocks."""
    assert foreign("value", text) == reason


@given(clear=st.text(st.characters(codec="utf-8"), max_size=40))
@example(clear="#MASKED_NAME#")
def test_texts_decode_base64(clear: str) -> None:
    """Test that a Base64 text is scanned in clear too, when it reads as text."""
    encoded = b64encode(clear.encode()).decode()

    assert list(texts({"nickname": [encoded]})) == [
        ("", "nickname"),
        ("nickname", encoded),
        *([("nickname", clear)] if clear and clear.isprintable() else []),
    ]
    assert list(texts({"id": "QUJD/w==", "count": 3})) == [
        ("", "id"),
        ("id", "QUJD/w=="),
        ("", "count"),
    ]


@pytest.mark.parametrize(
    ("fixture_name", "expected"),
    [
        ("camera_c225", TapoKasaEncryption.PASSTHROUGH),
        ("chime_d100c", TapoKasaEncryption.KLAP),
        ("hub_h100_tpap", TapoKasaEncryption.TPAP),
        ("hub_h200_sensors", TapoKasaEncryption.PASSTHROUGH),
    ],
)
def test_encryption_of_a_fixture(
    encryption: TapoKasaEncryption, fixture_name: str, expected: TapoKasaEncryption
) -> None:
    """Test that the login scheme of a test is the one its fixture names."""
    assert encryption is expected
    assert encryption == encryption_of(fixture_content(fixture_name))
