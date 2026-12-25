"""Tests for the texts and icons of the Tapo / Kasa integration.

The texts live in strings.json, which translations/en.json copies, and in
one translation file per language that has exactly the keys and the
placeholders of strings.json. The first tests compare the files with each
other: same keys, same placeholders, no empty text and no reference, which
only Home Assistant itself resolves.

The next tests compare the texts with the code. The entity descriptions are
read from the modules of the platforms, not from their source, so that a
description no fixture creates still needs its text, and every text and
icon needs a description. The options of the enum sensors and of the
selects, the event types and the event attributes need a text each, and
nothing else has one. The exceptions are found in the syntax tree of the
package, in the helpers that forward a key to an exception and by
translating every failure of the client, the repair issues in the calls
that raise them, and the selectors in the options flow and in services.yaml.

The last test sets up devices with Home Assistant in English, in French
and in a language written right to left, and checks that every entity is
named from the translation file of that language without any warning.

The quality of a translation is left to a human review: the tests only warn
about a long text that a language copies from English.
"""

import ast
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from enum import StrEnum
from importlib import import_module
from inspect import signature
import json
import logging
from pathlib import Path
import re
from typing import Any, Final
import warnings

from custom_components.tapo_kasa import _PLATFORMS, config_flow, event, events, update
from custom_components.tapo_kasa.client import (
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaTriggerLog,
)
from custom_components.tapo_kasa.const import ATTR_ALARM_TIME
from custom_components.tapo_kasa.coordinator import _REFUSAL_KEYS, error_translation
from custom_components.tapo_kasa.entity import TapoKasaEventEntityDescription
from custom_components.tapo_kasa.issues import TapoKasaIssue, async_raise_issue
from custom_components.tapo_kasa.select import (
    TapoKasaAlarmMode,
    TapoKasaAlarmSound,
    TapoKasaSelectEntityDescription,
)
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.components.event import EventEntityDescription
from homeassistant.components.media_player import MediaPlayerState
from homeassistant.components.sensor import SensorDeviceClass, SensorEntityDescription
from homeassistant.const import ATTR_FRIENDLY_NAME, STATE_OFF, STATE_ON, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.selector import SelectSelector
from homeassistant.util.yaml import load_yaml_dict

from .conftest import DEFAULT_FIXTURE, setup_integration

# Folder of the integration, which holds its texts, its icons and its code.
_PACKAGE: Final = Path(config_flow.__file__).parent


def _read(path: Path) -> Any:
    """Return the content of a JSON file of the integration."""
    return json.loads(path.read_text(encoding="utf-8"))


def _leaves(
    texts: Mapping[str, Any], path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], Any]]:
    """Yield the path and the value of every leaf of a tree of texts."""
    for key, value in texts.items():
        if isinstance(value, Mapping):
            yield from _leaves(value, (*path, key))
        else:
            yield (*path, key), value


# Texts of the integration in English, which every language translates.
STRINGS: Final = _read(_PACKAGE / "strings.json")

# Icons of the entities and of the actions.
ICONS: Final = _read(_PACKAGE / "icons.json")

# Language -> its texts, English included.
TRANSLATIONS: Final = {
    path.stem: _read(path)
    for path in sorted((_PACKAGE / "translations").glob("*.json"))
}

# Languages other than English.
LANGUAGES: Final = sorted(TRANSLATIONS.keys() - {"en"})

# Path of each English text -> the text.
ENGLISH: Final = dict(_leaves(STRINGS))

# Actions of the integration as services.yaml declares them.
SERVICES: Final = load_yaml_dict(str(_PACKAGE / "services.yaml"))

# Syntax tree of every module of the integration, by its path in the package.
TREES: Final = {
    path.relative_to(_PACKAGE).as_posix(): ast.parse(path.read_text(encoding="utf-8"))
    for path in sorted(_PACKAGE.rglob("*.py"))
}

# Placeholder of a text, such as {name}, with the name it stands for.
_PLACEHOLDER: Final = re.compile(r"\{(\w+)\}")

# Word of a text, made of letters only.
_WORD: Final = re.compile(r"[^\W\d_]+")

# Reference to another text, which only the texts of Home Assistant itself
# have resolved for them.
_REFERENCE: Final = "[%key:"

# Words from which a text copied from English is most likely an untranslated
# sentence rather than a name every language writes the same way.
_LONG_TEXT_WORDS: Final = 4

# Translation key of a select whose options the device lists -> the options
# the integration knows for it, which have a text: the other options of
# such a select are names the device gives, shown as they are.
_CHOICE_STATES: Final = {
    "alarm_mode": TapoKasaAlarmMode,
    "alarm_sound": TapoKasaAlarmSound,
}

# Platform -> the states its entities take whatever their options, which
# may have a text or an icon of their own.
_FIXED_STATES: Final = {
    **dict.fromkeys(
        (Platform.BINARY_SENSOR, Platform.LIGHT, Platform.SIREN, Platform.SWITCH),
        frozenset({STATE_ON, STATE_OFF}),
    ),
    Platform.MEDIA_PLAYER: frozenset(MediaPlayerState),
}

# Details of the trigger log entries the event descriptions are asked about,
# as many as any of them reads: the angle of a turn and the state a press set.
_LOG_PARAMS: Final = {"rotate_deg": 90, "on_off": True}

# Error code of the refusals translated without a reason.
_CODE: Final = -40209

# Method named by the refusals translated with the request they refused.
_METHOD: Final = "getDeviceInfo"

# Fixtures set up in each language, with whether the entry holds the camera
# account, which brings the detections and the streams of a camera: together
# they create an entity of nearly every translation key.
_RUNTIME_SETUPS: Final = (
    (DEFAULT_FIXTURE, True),
    ("camera_c246d", True),
    ("doorbell_d225", True),
    ("chime_d100c", False),
    ("hub_h100", False),
    ("hub_kh100", False),
)

# Languages the entities are named in: English, the French of the
# development instance, and Arabic, written right to left.
_RUNTIME_LANGUAGES: Final = ("en", "fr", "ar")


def _placeholders(text: str) -> set[str]:
    """Return the names of the placeholders of a text."""
    return set(_PLACEHOLDER.findall(text))


def _pattern(text: str) -> str:
    """Return a regular expression that matches a text, any value in its placeholders."""
    return ".+".join(map(re.escape, _PLACEHOLDER.sub("\0", text).split("\0")))


def _descriptions(value: object) -> Iterator[EntityDescription]:
    """Yield the entity descriptions a value of a module holds, however nested."""
    match value:
        case EntityDescription():
            yield value
        case tuple() | list() | set() | frozenset():
            for item in value:
                yield from _descriptions(item)
        case Mapping():
            for item in value.values():
                yield from _descriptions(item)


def _platform_descriptions(platform: Platform) -> tuple[EntityDescription, ...]:
    """Return the entity descriptions the module of a platform declares.

    A module may also hold the descriptions of another platform, such as
    the switches a camera reads, which the class of the descriptions of the
    platform leaves out.
    """
    base = getattr(
        import_module(f"homeassistant.components.{platform}"),
        f"{platform.title().replace('_', '')}EntityDescription",
    )
    return tuple(
        {
            id(description): description
            for value in vars(
                import_module(f"custom_components.tapo_kasa.{platform}")
            ).values()
            for description in _descriptions(value)
            if isinstance(description, base)
        }.values()
    )


# Platform -> the entity descriptions of the platform.
DESCRIPTIONS: Final = {
    platform: _platform_descriptions(platform) for platform in _PLATFORMS
}


def _translation_keys(description: EntityDescription) -> set[str]:
    """Return the translation keys the entities of a description may take.

    A switch with members gives some of its members a key of their own.
    """
    members: Mapping[str, str] = (
        getattr(description, "member_translation_keys", None) or {}
    )
    return {*filter(None, (description.translation_key,)), *members.values()}


def _keyed(platform: Platform) -> dict[str, list[EntityDescription]]:
    """Return the descriptions of a platform by translation key."""
    keyed: dict[str, list[EntityDescription]] = defaultdict(list)
    for description in DESCRIPTIONS[platform]:
        for key in _translation_keys(description):
            keyed[key].append(description)
    return keyed


def _options(description: EntityDescription) -> frozenset[str]:
    """Return the options of a description that need a text each.

    They are those of an enum sensor, the options a select writes to the
    device, and the options the integration knows for a select whose
    options the device lists.
    """
    match description:
        case SensorEntityDescription(device_class=SensorDeviceClass.ENUM):
            return frozenset(description.options or ())
        case TapoKasaSelectEntityDescription(wire=Mapping() as wire):
            return frozenset(wire)
        case TapoKasaSelectEntityDescription(translation_key=str() as key) if (
            key in _CHOICE_STATES
        ):
            return frozenset(_CHOICE_STATES[key])
    return frozenset()


def _states(
    platform: Platform, descriptions: Iterable[EntityDescription]
) -> frozenset[str]:
    """Return the states of the entities of descriptions that may have a text."""
    return frozenset[str]().union(
        _FIXED_STATES.get(platform, ()), *map(_options, descriptions)
    )


def _event_attributes(description: EventEntityDescription) -> set[str]:
    """Return the attributes the events of a description may carry.

    They are read from the events of every entry name the description
    knows and of a turn of a dial, with every detail an entry may give. A
    ring carries the time of the press.
    """
    if description in event.RINGS:
        return {ATTR_ALARM_TIME}
    if not isinstance(description, TapoKasaEventEntityDescription):
        return set()
    return {
        attribute
        for name in (*description.event_map, event._ROTATION)
        for attribute in description.attributes(
            TapoKasaTriggerLog(log_id=1, event=name, timestamp=0, params=_LOG_PARAMS)
        )
    }


def _calls() -> Iterator[tuple[str, ast.Call]]:
    """Yield every call of the code of the integration, with its module."""
    for module, tree in TREES.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                yield module, node


def _called(call: ast.Call) -> str | None:
    """Return the name of the function or method a call calls."""
    match call.func:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
    return None


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    """Return the value a call gives to a keyword argument, None without one."""
    return next((item.value for item in call.keywords if item.arg == name), None)


def _text(node: ast.expr | None) -> str | None:
    """Return the value of a string literal, None for any other expression."""
    match node:
        case ast.Constant(value=str() as value):
            return value
    return None


def _literals(node: ast.AST) -> set[str]:
    """Return the string literals of an expression, such as both of a condition."""
    return {
        item.value
        for item in ast.walk(node)
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    }


def _dict_keys(node: ast.expr | None) -> frozenset[str] | None:
    """Return the keys of a literal dictionary, an empty set for no dictionary.

    The keys of a dictionary that is not a literal one with literal keys
    are unknown, and None stands for them.
    """
    match node:
        case None:
            return frozenset()
        case ast.Dict(keys=keys):
            names = [name for key in keys if (name := _text(key)) is not None]
            return frozenset(names) if len(names) == len(keys) else None
    return None


def _helpers(tree: ast.Module) -> dict[str, tuple[int, str, bool]]:
    """Return the functions of a module that forward a key to an exception.

    Each one is given with the position and the name of its parameter that
    holds the key, and whether the keyword arguments of a call are the
    placeholders of the exception.
    """
    helpers: dict[str, tuple[int, str, bool]] = {}
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue
        parameters = [
            item.arg for item in (*function.args.posonlyargs, *function.args.args)
        ]
        for call in ast.walk(function):
            if (
                isinstance(call, ast.Call)
                and _keyword(call, "translation_domain") is not None
                and isinstance(key := _keyword(call, "translation_key"), ast.Name)
                and key.id in parameters
            ):
                forwarded = _keyword(call, "translation_placeholders")
                helpers[function.name] = (
                    parameters.index(key.id),
                    key.id,
                    function.args.kwarg is not None
                    and isinstance(forwarded, ast.Name)
                    and forwarded.id == function.args.kwarg.arg,
                )
    return helpers


def _subclasses(cls: type[TapoKasaError]) -> Iterator[type[TapoKasaError]]:
    """Yield a class of failure and every class derived from it."""
    yield cls
    for subclass in cls.__subclasses__():
        yield from _subclasses(subclass)


def _errors() -> Iterator[TapoKasaError]:
    """Yield a failure of every class of the client, in every translated form.

    A refusal is translated by its code when the code tells its reason, and
    otherwise by whether it names its method.
    """
    for cls in _subclasses(TapoKasaError):
        if issubclass(cls, TapoKasaDeviceError):
            for code, method in (
                (0, None),
                (_CODE, None),
                (_CODE, _METHOD),
                *((code, None) for code in _REFUSAL_KEYS),
            ):
                yield cls(code=code, method=method)
        else:
            yield cls()


def _raised_exceptions() -> dict[str, set[frozenset[str]]]:
    """Return every exception key the code raises, with its placeholder sets.

    The keys come from the literal keys of the exceptions, from the literal
    keys given to the helpers that forward a key, those of the module and
    the public ones of any module, from the translation of every failure of
    the client and from the table of the firmware failures a SMART device
    reports.
    """
    raised: dict[str, set[frozenset[str]]] = defaultdict(set)
    helpers = {module: _helpers(tree) for module, tree in TREES.items()}
    public = {
        name: helper
        for found in helpers.values()
        for name, helper in found.items()
        if not name.startswith("_")
    }
    for module, call in _calls():
        if (
            _keyword(call, "translation_domain") is not None
            and (key := _text(_keyword(call, "translation_key"))) is not None
        ):
            if (
                placeholders := _dict_keys(_keyword(call, "translation_placeholders"))
            ) is not None:
                raised[key].add(placeholders)
        elif (
            helper := (helpers[module] | public).get(_called(call) or "")
        ) is not None:
            index, name, forwards = helper
            argument = (
                call.args[index] if index < len(call.args) else _keyword(call, name)
            )
            for literal in _literals(argument) if argument is not None else ():
                raised[literal].add(
                    frozenset(
                        item.arg
                        for item in call.keywords
                        if forwards and item.arg is not None and item.arg != name
                    )
                )
    for err in _errors():
        translation = error_translation(err)
        raised[translation["translation_key"]].add(
            frozenset(translation["translation_placeholders"])
        )
    for failure in update._SMART_FAILURES.values():
        raised[failure].add(frozenset())
    return raised


def _raised_issues() -> dict[str, set[frozenset[str]]]:
    """Return every repair issue the code raises, with its placeholder sets.

    The issues of a device are raised through async_raise_issue, which adds
    the name of the device to the placeholders of the call. The issue of
    the events of an entry is created with the key that explains the last
    failure of the client.
    """
    raised: dict[str, set[frozenset[str]]] = defaultdict(set)
    arguments = set(signature(async_raise_issue).parameters)
    for module, call in _calls():
        match _called(call):
            case async_raise_issue.__name__:
                placeholders = frozenset(
                    {"name"}
                    | {
                        item.arg
                        for item in call.keywords
                        if item.arg is not None and item.arg not in arguments
                    }
                )
                for node in ast.walk(call.args[1]):
                    if (
                        isinstance(node, ast.Attribute)
                        and isinstance(node.value, ast.Name)
                        and node.value.id == TapoKasaIssue.__name__
                    ):
                        raised[TapoKasaIssue[node.attr]].add(placeholders)
            case "async_create_issue" if module == "events.py":
                placeholders_of_events = _dict_keys(
                    _keyword(call, "translation_placeholders")
                )
                assert placeholders_of_events is not None
                for err in _errors():
                    raised[events._issue_key(err)].add(placeholders_of_events)
    return raised


def _selectors(value: object) -> Iterator[tuple[str, str, frozenset[str]]]:
    """Yield the translated selectors of services.yaml, however nested.

    Each one is given with its kind of texts, options for a select and
    fields for an object, its translation key and its options or fields.
    """
    if isinstance(value, Mapping):
        for kind, texts in (("select", "options"), ("object", "fields")):
            if isinstance(config := value.get(kind), Mapping) and (
                key := config.get("translation_key")
            ):
                yield texts, key, frozenset(config[texts])
        for item in value.values():
            yield from _selectors(item)
    elif isinstance(value, list):
        for item in value:
            yield from _selectors(item)


def test_english_is_strings() -> None:
    """Test that the English translation is the copy of strings.json."""
    assert TRANSLATIONS["en"] == STRINGS


@pytest.mark.parametrize("language", LANGUAGES)
def test_same_keys(language: str) -> None:
    """Test that a language has exactly the texts of strings.json."""
    assert dict(_leaves(TRANSLATIONS[language])).keys() == ENGLISH.keys()


@pytest.mark.parametrize("language", LANGUAGES)
def test_same_placeholders(language: str) -> None:
    """Test that every text of a language has the placeholders of English.

    A brace outside a placeholder would break the formatting of the text.
    """
    for path, text in _leaves(TRANSLATIONS[language]):
        assert _placeholders(text) == _placeholders(ENGLISH[path]), path
        assert not {"{", "}"} & set(_PLACEHOLDER.sub("", text)), path


@pytest.mark.parametrize("language", sorted(TRANSLATIONS))
def test_not_empty(language: str) -> None:
    """Test that every text of a language is a text, without outer spaces."""
    for path, text in _leaves(TRANSLATIONS[language]):
        assert isinstance(text, str), path
        assert text, path
        assert text == text.strip(), path


@pytest.mark.parametrize("language", sorted(TRANSLATIONS))
def test_no_references(language: str) -> None:
    """Test that no text of a language refers to another text."""
    for path, text in _leaves(TRANSLATIONS[language]):
        assert _REFERENCE not in text, path


@pytest.mark.parametrize("language", LANGUAGES)
def test_not_identical_to_english(language: str) -> None:
    """Warn about the long texts a language copies from English.

    A short text such as the name of a protocol stays the same in many
    languages, but a sentence that does is most likely an untranslated
    copy. Only a human can tell, so the test warns and never fails.
    """
    if copies := [
        ".".join(path)
        for path, text in _leaves(TRANSLATIONS[language])
        if text == ENGLISH[path]
        and len(_WORD.findall(_PLACEHOLDER.sub("", text))) >= _LONG_TEXT_WORDS
    ]:
        warnings.warn(
            f"Texts of {language} identical to English: {', '.join(copies)}",
            UserWarning,
            stacklevel=1,
        )


def test_entity_keys_used() -> None:
    """Test that every translation key of an entity has its text, and the reverse.

    The name of an entity has a placeholder only when the entity exists once
    per member of its device, the member being what the placeholder names.
    An entity whose description has no name takes the name of its device:
    its translation has no name, which Home Assistant would prefer.
    """
    assert STRINGS["entity"].keys() <= set(_PLATFORMS)
    for platform in _PLATFORMS:
        keyed = _keyed(platform)
        texts = STRINGS["entity"].get(platform, {})
        assert texts.keys() == keyed.keys(), platform
        for key, descriptions in keyed.items():
            for description in descriptions:
                if description.name is None and description.translation_key == key:
                    assert "name" not in texts[key], (platform, key)
                    continue
                assert _placeholders(texts[key]["name"]) <= (
                    {"member"}
                    if getattr(description, "members_fn", None) is not None
                    else set()
                ), (platform, key)


def test_state_keys() -> None:
    """Test that every option and event type has its text, and nothing else.

    The options come from the StrEnums of the integration. An entity whose
    states are fixed, such as a binary sensor, may give them a text.
    """
    for platform in _PLATFORMS:
        for key, descriptions in _keyed(platform).items():
            texts = STRINGS["entity"][platform][key]
            options = frozenset[str]().union(*map(_options, descriptions))
            assert all(isinstance(option, StrEnum) for option in options), key
            assert (
                options
                <= texts.get("state", {}).keys()
                <= _states(platform, descriptions)
            ), (platform, key)
            attributes = texts.get("state_attributes", {})
            if platform is not Platform.EVENT:
                assert not attributes, (platform, key)
                continue
            (description,) = descriptions
            assert isinstance(description, EventEntityDescription)
            assert description.event_types is not None
            assert all(isinstance(item, StrEnum) for item in description.event_types)
            assert attributes["event_type"]["state"].keys() == set(
                description.event_types
            ), key
            assert attributes.keys() - {"event_type"} == _event_attributes(
                description
            ), key


def test_icons() -> None:
    """Test the icons of the entities.

    A translated entity without a device class, which gives it an icon,
    has one of its own. A state icon is that of a state the entity takes,
    and every icon belongs to a translation key of the platform.
    """
    assert ICONS["entity"].keys() <= set(_PLATFORMS)
    for platform in _PLATFORMS:
        keyed = _keyed(platform)
        icons = ICONS["entity"].get(platform, {})
        assert icons.keys() <= keyed.keys(), platform
        for key, descriptions in keyed.items():
            if any(description.device_class is None for description in descriptions):
                assert icons.get(key, {}).get("default"), (platform, key)
        for key, icon in icons.items():
            assert icon.get("state", {}).keys() <= _states(platform, keyed[key]), (
                platform,
                key,
            )
            if platform is Platform.EVENT:
                (description,) = keyed[key]
                assert isinstance(description, EventEntityDescription)
                assert icon.get("state_attributes", {}).get("event_type", {}).get(
                    "state", {}
                ).keys() <= set(description.event_types or ()), key


def test_service_texts() -> None:
    """Test that every action has its icon, its texts and those of its fields."""
    assert SERVICES.keys() == ICONS["services"].keys() == STRINGS["services"].keys()
    for service, schema in SERVICES.items():
        assert ICONS["services"][service]["service"].startswith("mdi:"), service
        texts = STRINGS["services"][service]
        assert texts["name"], service
        assert texts["description"], service
        assert texts.get("fields", {}).keys() == (schema.get("fields") or {}).keys()
        for field, field_texts in texts.get("fields", {}).items():
            assert field_texts.keys() == {"name", "description"}, (service, field)


def test_exception_keys() -> None:
    """Test that every exception the code raises has its text, and the reverse.

    The text has exactly the placeholders the code passes.
    """
    raised = _raised_exceptions()
    assert raised.keys() == STRINGS["exceptions"].keys()
    for key, placeholder_sets in raised.items():
        for placeholders in placeholder_sets:
            assert (
                _placeholders(STRINGS["exceptions"][key]["message"]) == placeholders
            ), key


def test_issue_keys() -> None:
    """Test that every repair issue the code raises has its texts, and the reverse.

    The title and the description together have exactly the placeholders
    the code passes.
    """
    raised = _raised_issues()
    assert set(TapoKasaIssue) <= raised.keys()
    assert raised.keys() == STRINGS["issues"].keys()
    for key, placeholder_sets in raised.items():
        texts = STRINGS["issues"][key]
        assert texts.keys() == {"title", "description"}, key
        for placeholders in placeholder_sets:
            assert (
                _placeholders(texts["title"]) | _placeholders(texts["description"])
                == placeholders
            ), key


def test_selector_keys() -> None:
    """Test that every translated selector has the texts of its options or fields.

    The selectors are those of the forms of the config flow and those of
    the fields of the actions.
    """
    selectors = {
        ("options", selector.config["translation_key"]): frozenset(
            map(str, selector.config["options"])
        )
        for value in vars(config_flow).values()
        if hasattr(value, "schema") and isinstance(value.schema, Mapping)
        for selector in value.schema.values()
        if isinstance(selector, SelectSelector) and "translation_key" in selector.config
    }
    for texts, key, items in _selectors(SERVICES):
        selectors[texts, key] = items
    assert {key for _, key in selectors} == STRINGS["selector"].keys()
    for (texts, key), items in selectors.items():
        assert STRINGS["selector"][key][texts].keys() == items, key
        for text in STRINGS["selector"][key][texts].values():
            assert text if texts == "options" else text["name"], key


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.parametrize("language", _RUNTIME_LANGUAGES)
@pytest.mark.parametrize(("fixture_name", "stream_account"), _RUNTIME_SETUPS)
async def test_language_runtime(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
    caplog: pytest.LogCaptureFixture,
    language: str,
) -> None:
    """Test the names of the entities of devices set up in a language.

    The main entity of a device takes the name of the device. Any other
    entity with a translation key is named from the translation file of the
    language, after the name of its device, and one without by its device
    class. No warning about a translation is logged.
    """
    hass.config.language = language
    await setup_integration(hass, mock_config_entry)

    names = TRANSLATIONS[language]["entity"]
    assert (
        entries := er.async_entries_for_config_entry(
            entity_registry, mock_config_entry.entry_id
        )
    )
    for entry in entries:
        assert (state := hass.states.get(entry.entity_id)) is not None
        assert entry.device_id is not None
        assert (device := device_registry.async_get(entry.device_id)) is not None
        assert (device_name := device.name_by_user or device.name)
        name = state.attributes[ATTR_FRIENDLY_NAME]
        if entry.original_name is None:
            assert name == device_name, entry.entity_id
        elif entry.translation_key is None:
            assert name.startswith(f"{device_name} "), entry.entity_id
            assert name.removeprefix(device_name).strip(), entry.entity_id
        else:
            assert re.fullmatch(
                f"{re.escape(device_name)} "
                f"{_pattern(names[entry.domain][entry.translation_key]['name'])}",
                name,
            ), (entry.entity_id, name)
    # The debug mode of asyncio reports a slow step of a task with the path of
    # this test file, which names translations without being about them.
    assert not [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
        and record.name != "asyncio"
        and "translation" in record.getMessage().lower()
    ]
