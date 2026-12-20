"""Tests of the diagnostics of the Tapo / Kasa integration.

Besides the snapshots, the diagnostics of every fixture are searched for
what the fixture itself holds that identifies a user, a network or a device.
These values are collected from the fixture file in two ways that do not
rely on the list the integration masks with: by the name of their member,
and by their look (hardware address, network address, identifier, e-mail
address), whatever the member they are found under.
"""

from base64 import b64decode
from binascii import Error as Base64Error
from collections.abc import Iterator
from contextlib import suppress
from json import loads
import re
from typing import Any, Final

from aiohttp import ClientConnectionError
from custom_components.tapo_kasa.const import (
    BATTERY_UPDATE_INTERVAL,
    CONF_STREAM_PASSWORD,
    CONF_STREAM_USERNAME,
    UPDATE_INTERVAL,
)
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator
from syrupy.assertion import SnapshotAssertion
from syrupy.filters import props

from homeassistant.components.diagnostics import REDACTED
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant

from .conftest import ACCOUNT, HUB_FIXTURE, advance
from .fake_device import FIXTURES
from .wire_passthrough import HOST, PASSWORD, PassthroughWire

# Every fixture file, one per device model.
ALL_FIXTURES: Final = sorted(path.stem for path in FIXTURES.glob("*.json"))

# Camera account given to the entry of a test, never the one of a real person.
STREAM_USERNAME: Final = "stream-account"
STREAM_PASSWORD: Final = "Sample-Stream-Passw0rd!"

# Members of a fixture whose value identifies the user, the network, the
# device or the place it is in.
SENSITIVE_MEMBERS: Final = frozenset(
    {
        "alias",
        "chn_alias",
        "chn_name",
        "dev_id",
        "device_alias",
        "device_id",
        "device_name",
        "end",
        "ext_addr",
        "fw_id",
        "gateway",
        "hw_desc",
        "hw_id",
        "ip",
        "ipaddr",
        "latitude",
        "local_ip",
        "local_time",
        "longitude",
        "mac",
        "mac_list",
        "name",
        "netmask",
        "nickname",
        "oem_id",
        "parent_device_id",
        "region",
        "short_addr",
        "ssid",
        "start",
        "time_diff",
        "timezone",
        "user_id",
        "zone_id",
    }
)

# Members of the entries whose name is a word of the firmware, which the
# diagnostics report on purpose: a component of a component list, and an
# alert event type, such as motion or people.
VOCABULARY_MEMBERS: Final = (
    frozenset({"name", "version"}),
    frozenset({"name", "enabled"}),
)

# Members of a case of a fixture answer chosen by the parameters of the
# request: the parameters are what the integration sends, not what the
# device answers.
CASE_MEMBERS: Final = frozenset({"params", "response"})

# Looks of a value that is sensitive whatever its member: hardware address,
# IPv4 address, hexadecimal identifier and e-mail address.
SENSITIVE_LOOKS: Final = re.compile(
    r"(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}"
    r"|(?:\d{1,3}\.){3}\d{1,3}"
    r"|[0-9A-Fa-f]{16,}"
    r"|[^@\s]+@[^@\s]+\.[^@\s]+"
)

# Shortest text searched for in the diagnostics: a shorter one, such as a two
# letter region, is also the harmless value of unrelated members.
MIN_LENGTH: Final = 4


def _texts(data: Any) -> Iterator[str]:
    """Yield every text of a JSON value, member names included."""
    if isinstance(data, dict):
        for key, value in data.items():
            yield key
            yield from _texts(value)
    elif isinstance(data, list):
        for item in data:
            yield from _texts(item)
    elif isinstance(data, str):
        yield data


def _sensitive_texts(data: Any, *, sensitive: bool = False) -> Iterator[str]:
    """Yield the texts of a fixture that must not leave the integration."""
    if isinstance(data, dict):
        if data.keys() in VOCABULARY_MEMBERS:
            return
        if data.keys() == CASE_MEMBERS:
            yield from _sensitive_texts(data["response"], sensitive=sensitive)
            return
        for key, value in data.items():
            if SENSITIVE_LOOKS.fullmatch(key):
                yield key
            yield from _sensitive_texts(
                value, sensitive=sensitive or key in SENSITIVE_MEMBERS
            )
    elif isinstance(data, list):
        for item in data:
            yield from _sensitive_texts(item, sensitive=sensitive)
    elif isinstance(data, str) and (sensitive or SENSITIVE_LOOKS.fullmatch(data)):
        yield data


def _forms(text: str) -> set[str]:
    """Return the forms under which a sensitive text could show up.

    A hardware address is written with either separator or none, and the
    names a device encodes in Base64 are also searched for decoded.
    """
    forms = {text, text.replace("-", ":"), text.replace(":", "-")}
    forms.add(re.sub("[:-]", "", text))
    with suppress(Base64Error, UnicodeDecodeError):
        forms.add(b64decode(text, validate=True).decode())
    return {form.lower() for form in forms if len(form) >= MIN_LENGTH}


def _sensitive_values(fixture_name: str) -> set[str]:
    """Return what a fixture holds that the diagnostics must not show."""
    fixture = loads((FIXTURES / f"{fixture_name}.json").read_text(encoding="utf-8"))
    return {form for text in _sensitive_texts(fixture) for form in _forms(text)}


def _holds(text: str, value: str) -> bool:
    """Tell whether a text holds a value as a whole, not inside a longer word."""
    return re.search(rf"(?<![a-z0-9]){re.escape(value)}(?![a-z0-9])", text) is not None


def _unmasked_members(data: Any) -> Iterator[str]:
    """Yield the sensitive members of a JSON value that kept their value."""
    if isinstance(data, dict):
        for key, value in data.items():
            if key in SENSITIVE_MEMBERS:
                if value not in (REDACTED, None, ""):
                    yield key
            else:
                yield from _unmasked_members(value)
    elif isinstance(data, list):
        for item in data:
            yield from _unmasked_members(item)


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to one platform: the diagnostics need none."""
    return [Platform.SWITCH]


@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
async def test_entry_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the diagnostics of the entry of each device model."""
    assert await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    ) == snapshot(exclude=props("created_at", "modified_at"))


@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
async def test_nothing_sensitive_survives(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
    fixture_name: str,
) -> None:
    """Test that no sensitive value of a fixture shows up in its diagnostics."""
    hass.config_entries.async_update_entry(
        init_integration,
        data={
            **init_integration.data,
            CONF_STREAM_USERNAME: STREAM_USERNAME,
            CONF_STREAM_PASSWORD: STREAM_PASSWORD,
        },
    )
    assert (sensitive := _sensitive_values(fixture_name))

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

    texts = {text.lower() for text in _texts(diagnostics)}
    assert not sorted(
        value
        for value in sensitive
        | {HOST, PASSWORD.lower(), ACCOUNT, STREAM_USERNAME, STREAM_PASSWORD.lower()}
        if any(_holds(text, value) for text in texts)
    )
    # The values that are not texts, such as coordinates, and the texts too
    # short to be searched for are checked where they are expected.
    assert not sorted(
        {
            member
            for device in diagnostics["devices"]
            for result in device["snapshot"].values()
            for member in _unmasked_members(result)
        }
    )
    assert diagnostics["entry"]["data"] | {"connection": None} == dict.fromkeys(
        (CONF_HOST, CONF_USERNAME, CONF_PASSWORD, CONF_STREAM_USERNAME),
        REDACTED,
    ) | {CONF_STREAM_PASSWORD: REDACTED, "connection": None}
    assert diagnostics["entry"]["title"] == REDACTED
    assert diagnostics["entry"]["unique_id"] == REDACTED


@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
async def test_diagnostics_stay_useful(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    """Test that identity, connection parameters and settings are kept."""
    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

    assert diagnostics["entry"]["data"]["connection"] == {
        key: value
        for key, value in init_integration.data["connection"].items()
        if key != CONF_HOST
    }
    for device, coordinator in zip(
        diagnostics["devices"],
        init_integration.runtime_data.coordinators.values(),
        strict=True,
    ):
        info = coordinator.device.info
        assert device["info"] | {"components": None} == {
            "model": info.model,
            "kind": info.kind,
            "device_type": info.device_type,
            "hw_version": info.hw_version,
            "sw_version": info.sw_version,
            "battery_powered": info.battery_powered,
            "child": info.parent_id is not None,
            "online": True,
            "lenses": list(coordinator.device.lenses),
            "components": None,
        }
        assert device["info"]["components"] == info.components
        assert device["coordinator"] == {
            "last_update_success": True,
            "last_exception": None,
            "update_interval": (
                BATTERY_UPDATE_INTERVAL if info.battery_powered else UPDATE_INTERVAL
            ).total_seconds(),
        }
        # Every read that answered is reported, with all of its members.
        assert device["snapshot"].keys() == coordinator.data.values.keys()
        assert all(
            len(device["snapshot"][key]) == len(result)
            for key, result in coordinator.data.values.items()
        )


@pytest.mark.parametrize("fixture_name", ["chime_d100c"])
async def test_settings_filed_under_an_address(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the settings of the paired doorbells lose the address they are filed under."""
    (coordinator,) = init_integration.runtime_data.coordinators.values()
    alarms = coordinator.data.values["chime_alarms"]

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

    assert diagnostics["devices"][0]["snapshot"]["chime_alarms"] == {
        f"{REDACTED}_{rank}": settings
        for rank, settings in enumerate(alarms.values(), 1)
    }


async def test_failed_refresh(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    camera_wire: PassthroughWire,
) -> None:
    """Test that a failed refresh is reported by the type of its exception."""
    camera_wire.fail(*[ClientConnectionError()] * 4)
    await advance(hass, freezer)

    (device,) = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]

    assert device["coordinator"] == {
        "last_update_success": False,
        "last_exception": "UpdateFailed",
        "update_interval": UPDATE_INTERVAL.total_seconds(),
    }
    # The answers of the last refresh that succeeded are still reported.
    assert device["snapshot"]["device_info"]


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
async def test_hub_reports_each_device(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a hub and the camera paired with it have a block each, the hub first."""
    hub, camera = (
        await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    )["devices"]

    assert (hub["info"]["kind"], hub["info"]["child"]) == ("hub", False)
    assert (camera["info"]["kind"], camera["info"]["child"]) == ("camera", True)
    assert camera["info"]["battery_powered"]
