"""Tests of the conformance replay, on dumps written from our own fixtures.

Every fixture of ours, and every child of ours behind each hub of ours that
pairs it, must pass the replay the nightly job runs on the dumps of
python-kasa: the replay is the same, only the corpus differs. Hand-written
dumps of other families must be refused, and faults injected into the
replay must fail the check they stand for, by name and outcome class only.

The canary test fills a dump with values that must never leave the replay,
makes the replay fail, and looks for them in everything a run prints or
writes: the message of the failed test, the properties of the test report,
the summary and the table of failures of the report, the body of the issue,
the log records and the captured output.
"""

import asyncio
from collections.abc import Callable
from contextlib import suppress
from copy import deepcopy
from itertools import count
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final
from unittest.mock import AsyncMock, Mock, patch

from custom_components.tapo_kasa.client import (
    TapoKasaConnectionError,
    TapoKasaDevice,
    TapoKasaError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.const import DOMAIN
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from . import replay, report, synthetic, test_replay
from .convert import DISCOVERY, Corpus, Dump, Folder, Unit
from .expectations import Expected
from .replay import (
    MASKED,
    VARIANTS,
    Check,
    Harness,
    Outcome,
    Replay,
    _Replayer,
    async_replay,
    safe_name,
    safe_path,
)

from tests.fake_device import ALL_FIXTURES, READS, FakeDevice, fixture_content
from tests.wire_discovery import DiscoveryWire

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Hub of our fixtures the fault tests replay, with paired sensors.
HUB: Final = "hub_h100"

# Value that must never leave a replay, written into every value of the
# canary dump that could identify a device, a person or a place.
CANARY: Final = "canary-replay-5K9Z"

# Members of the canary dump the canary is written into.
CANARY_MEMBERS: Final = frozenset(
    {"nickname", "ssid", "mac", "ip", "latitude", "longitude", "region", "alias"}
)


def _corpus(root: Path, *names: str) -> Corpus:
    """Return a corpus of the dumps of fixtures of ours."""
    for name in names:
        synthetic.write(root, name)
    return Corpus(root)


def _units(corpus: Corpus) -> dict[str, Unit]:
    """Return the replays of a corpus by name."""
    return {str(unit): unit for unit in corpus.units()}


@pytest.fixture(name="harness")
def harness_fixture(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    discovery: DiscoveryWire,
) -> Harness:
    """Return the fixtures a replay runs in."""
    return Harness(hass, freezer, aioclient_mock, discovery)


@pytest.fixture(name="hub_corpus")
def hub_corpus_fixture(tmp_path: Path) -> Corpus:
    """Return the corpus of the dumps of the hub of the fault tests."""
    return _corpus(tmp_path, HUB)


async def _hub_replay(harness: Harness, corpus: Corpus) -> Replay:
    """Replay the hub of the fault tests."""
    return await async_replay(harness, corpus, _units(corpus)[f"smart/{HUB}"])


def _store(root: Path, dump: Dump, content: object) -> tuple[Corpus, Unit]:
    """Write a dump under the root of a corpus; return the corpus read anew and its replay."""
    synthetic.save(root, dump, content)
    corpus = Corpus(root)
    return corpus, _units(corpus)[dump.name]


def test_safe_name() -> None:
    """Test that only names that cannot identify anything leave a replay."""
    assert safe_name("get_device_info") == "get_device_info"
    assert safe_name("timeFormat") == "timeFormat"
    assert safe_name("02-00-00-00-00-01") == MASKED
    assert safe_name("0a:42") == MASKED
    assert safe_name("node0123abcd") == MASKED
    assert safe_name("value123456") == MASKED
    assert safe_name("192.0.2.1") == MASKED
    assert safe_name("canary-name") == MASKED
    assert safe_name("default_states") == "default_states"
    assert safe_name("Küche") == MASKED
    assert safe_name("") == MASKED
    assert safe_name("x" * 65) == MASKED
    assert safe_path(("get_list", "[]", "02-00-00-00-00-01")) == "get_list/[]/*"


def test_ours() -> None:
    """Test that a task is told apart by the file of the code it runs."""

    def task(code: object) -> Mock:
        """Return a task fake that runs a coroutine of some code."""
        return Mock(get_coro=Mock(return_value=SimpleNamespace(cr_code=code)))

    assert replay._ours(task(replay.async_probe.__code__))
    assert not replay._ours(task(test_ours.__code__))
    assert not replay._ours(Mock(get_coro=Mock(return_value=None)))


def test_replay_properties() -> None:
    """Test the properties and the message of a replay."""
    unit = Unit(Dump(Folder.SMART, "X"), None, "", None, Expected.SUPPORTED)
    found = Replay(unit, unknown_components=frozenset({"b", "a"}))
    found.fail(Check.SETUP, "SETUP_ERROR", VARIANTS[1])
    found.fail(Check.LOG, "a ERROR")
    assert not found.passed
    assert all(type(value) is str for _, value in found.properties())
    assert found.properties() == [
        ("expected", "supported"),
        ("family", ""),
        ("outcome", "set up"),
        ("failures", "setup (pages of 1): SETUP_ERROR; error logged: a ERROR"),
        ("unknown_components", "a b"),
        ("unknown_members", ""),
        ("devices", "0"),
        ("entities", "0"),
    ]
    assert found.message() == (
        "smart/X: supported family ?, set up\n"
        "setup (pages of 1): SETUP_ERROR\n"
        "error logged: a ERROR"
    )


async def test_every_dump_of_ours_passes(harness: Harness, tmp_path: Path) -> None:
    """Test that every fixture of ours, and every child behind each hub, passes."""
    corpus = _corpus(tmp_path, *ALL_FIXTURES)
    recorded: list[tuple[str, object]] = []
    units = corpus.units()
    assert len([unit for unit in units if unit.hub is not None]) >= 10
    for unit in units:
        recorded.clear()
        await test_replay.test_replay(
            harness.hass,
            harness.freezer,
            harness.aioclient_mock,
            harness.discovery,
            lambda name, value: recorded.append((name, value)),
            corpus,
            unit,
        )
        properties = dict(recorded)
        assert properties["outcome"] == Outcome.SET_UP, unit
        assert not properties["unknown_components"], unit
        assert not properties["unknown_members"], unit
        assert int(str(properties["entities"])) > 0, unit


async def test_failed_replay_fails_its_test(
    harness: Harness, hub_corpus: Corpus
) -> None:
    """Test that the test of a replay that did not pass fails with its message."""
    unit = _units(hub_corpus)[f"smart/{HUB}"]
    with (
        patch.object(Corpus, "convert", side_effect=RuntimeError("boom")),
        pytest.raises(pytest.fail.Exception, match=r"replay error: RuntimeError"),
    ):
        await test_replay.test_replay(
            harness.hass,
            harness.freezer,
            harness.aioclient_mock,
            harness.discovery,
            lambda name, value: None,
            hub_corpus,
            unit,
        )


def test_nightly_corpus() -> None:
    """Test that the nightly replay reads the directory its variable names."""
    assert test_replay.corpus_fixture.__wrapped__() is test_replay.CORPUS
    assert test_replay.CORPUS.root == Path(test_replay.DIRECTORY)


async def test_legacy_device_is_refused(harness: Harness, tmp_path: Path) -> None:
    """Test that a device of the first Kasa generation is refused at discovery."""
    corpus, unit = _store(
        tmp_path,
        Dump(Folder.LEGACY, "HS100(US)_1.0_1.2.5"),
        {
            "system": {
                "get_sysinfo": {"type": "IOT.SMARTPLUGSWITCH", "model": "HS100(US)"}
            }
        },
    )
    found = await async_replay(harness, corpus, unit)
    assert (found.outcome, found.failures, found.passed) == (Outcome.REFUSED, [], True)


async def test_silent_device(harness: Harness, tmp_path: Path) -> None:
    """Test that a dump that answers no discovery cannot be refused."""
    corpus, unit = _store(
        tmp_path, Dump(Folder.LEGACY, "KL50(US)_1.0_1.1.13"), {"x": 1}
    )
    found = await async_replay(harness, corpus, unit)
    assert (found.outcome, found.passed) == (Outcome.SILENT, False)


async def test_legacy_device_with_a_description_is_accepted(
    harness: Harness, tmp_path: Path
) -> None:
    """Test that a dump of the first generation that the probe accepts is told."""
    hub = synthetic.dump(fixture_content(HUB))
    corpus, unit = _store(
        tmp_path,
        Dump(Folder.LEGACY, "KP125M(US)_1.0_1.1.3"),
        {
            DISCOVERY: hub[DISCOVERY],
            "system": {"get_sysinfo": {"type": "IOT.SMARTPLUGSWITCH"}},
        },
    )
    found = await async_replay(harness, corpus, unit)
    assert (found.outcome, found.passed) == (Outcome.ACCEPTED, False)


@pytest.mark.parametrize("announced", ["SMART.TAPOPLUG", "SMART.TAPOCHIME"])
async def test_plug_is_refused(
    harness: Harness, tmp_path: Path, announced: str
) -> None:
    """Test that a plug is refused, at discovery or once its identity is read."""
    stored = synthetic.dump(fixture_content("chime_d100c"))
    stored["get_device_info"]["type"] = "SMART.TAPOPLUG"
    stored[DISCOVERY]["result"]["device_type"] = announced
    corpus, unit = _store(tmp_path, Dump(Folder.SMART, "P110(EU)_1.0_1.0.7"), stored)
    assert unit.expected is Expected.UNSUPPORTED
    found = await async_replay(harness, corpus, unit)
    assert (found.outcome, found.failures, found.passed) == (Outcome.REFUSED, [], True)


async def test_camera_of_an_unknown_family_is_accepted(
    harness: Harness, tmp_path: Path
) -> None:
    """Test that a camera of a family no expectation names is reported as accepted."""
    fixture = fixture_content("camera_c100")
    fixture["responses"]["getDeviceInfo"]["device_info"]["basic_info"][
        "device_type"
    ] = "SMART.NEWCAMERA"
    corpus, unit = _store(
        tmp_path, Dump(Folder.CAMERA, "C999_1.0_1.0.0"), synthetic.dump(fixture)
    )
    assert unit.expected is Expected.UNSUPPORTED
    found = await async_replay(harness, corpus, unit)
    assert (found.outcome, found.passed) == (Outcome.ACCEPTED, False)


async def test_broken_replay(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that an error of the replay itself is told by its class."""
    with patch.object(Corpus, "convert", side_effect=KeyError("secret")):
        found = await _hub_replay(harness, hub_corpus)
    assert found.outcome is Outcome.BROKEN
    assert found.failures == ["replay error: KeyError"]


async def test_device_without_discovery(harness: Harness, tmp_path: Path) -> None:
    """Test that a dump without an answer to discovery fails its identification."""
    corpus, unit = _store(
        tmp_path,
        Dump(Folder.SMART, HUB),
        synthetic.dump(fixture_content(HUB), discovered=False),
    )
    found = await async_replay(harness, corpus, unit)
    assert found.outcome is Outcome.SET_UP
    assert found.failures == ["identification: no answer to discovery"]


async def test_identification_mismatch(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that a discovery answer that differs from the identity is told."""
    dump = Dump(Folder.SMART, HUB)
    stored = hub_corpus.read(dump)
    stored[DISCOVERY]["result"]["device_model"] = "H999(EU)"
    found = await async_replay(harness, *_store(hub_corpus.root, dump, stored))
    assert found.failures == ["identification: model"]


async def test_identification_refused(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that a supported family the probe refuses ends the replay."""
    with patch.object(replay, "async_probe", side_effect=TapoKasaUnsupportedError):
        found = await _hub_replay(harness, hub_corpus)
    assert (found.outcome, found.failures, found.devices) == (Outcome.REFUSED, [], 0)


async def test_identification_error(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that an error of the probe is told by its class, the replay going on."""
    with patch.object(replay, "async_probe", side_effect=TapoKasaConnectionError):
        found = await _hub_replay(harness, hub_corpus)
    assert found.outcome is Outcome.SET_UP
    assert found.failures == ["identification: TapoKasaConnectionError"]


async def test_setup_failure(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that a device that does not set up ends the replay."""
    dump = Dump(Folder.SMART, HUB)
    stored = hub_corpus.read(dump)
    stored["get_device_info"] = -40401
    found = await async_replay(harness, *_store(hub_corpus.root, dump, stored))
    assert found.outcome is Outcome.NOT_SET_UP
    assert found.failures[0] == "identification: model"
    assert found.failures[1].startswith("setup (plain): SETUP_")


def _fault(
    check: Callable[[_Replayer, HomeAssistant, Any], None],
) -> Callable[..., Any]:
    """Return a device check that injects a fault before it runs."""
    original = _Replayer._check_devices

    def checked(self: _Replayer, entry: Any, device: Any, variant: Any) -> Any:
        """Inject the fault on the plain variant, then check the devices."""
        if variant is VARIANTS[0]:
            check(self, self.hass, entry)
        return original(self, entry, device, variant)

    return checked


async def test_device_checks(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that a bare device, a lost child and missing entities are told."""

    def damage(replayer: _Replayer, hass: HomeAssistant, entry: Any) -> None:
        """Add a bare device, drop a child, a firmware and a main entity."""
        devices, entities = dr.async_get(hass), er.async_get(hass)
        devices.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, "bare")}
        )
        children = [
            device
            for device in dr.async_entries_for_config_entry(devices, entry.entry_id)
            if device.via_device_id is not None
        ]
        devices.async_remove_device(children[0].id)
        devices.async_update_device(children[1].id, sw_version=None)
        for row in er.async_entries_for_device(entities, children[2].id):
            entities.async_remove(row.entity_id)

    with patch.object(_Replayer, "_check_devices", _fault(damage)):
        found = await _hub_replay(harness, hub_corpus)
    plain = [failure for failure in found.failures if "(plain)" in failure]
    assert "device without entity (plain): 2 of" in " ".join(plain)
    assert any(failure.startswith("child devices (plain): ") for failure in plain)
    assert any(failure.startswith("child firmware (plain): ") for failure in plain)
    assert any(failure.startswith("main entity (plain): ") for failure in plain)


async def test_child_checks(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that a merged child, a sub-GHz address and battery entities are told.

    A child that only tells a low battery and gets a battery level, and one
    that loses its low-battery sensor, both fail the battery check.
    """

    def damage(replayer: _Replayer, hass: HomeAssistant, entry: Any) -> None:
        """Merge a child away, address one and misplace battery entities."""
        devices, entities = dr.async_get(hass), er.async_get(hass)
        children = {
            device.model: device
            for device in dr.async_entries_for_config_entry(devices, entry.entry_id)
            if device.via_device_id is not None
        }
        devices.async_remove_device(children["S200D"].id)
        devices.async_update_device(
            children["T110"].id,
            new_connections={(dr.CONNECTION_NETWORK_MAC, "02:00:00:00:99:01")},
        )
        entities.async_get_or_create(
            Platform.SENSOR,
            DOMAIN,
            "extra_battery",
            config_entry=entry,
            device_id=children["T100"].id,
            original_device_class=SensorDeviceClass.BATTERY,
        )
        for row in er.async_entries_for_device(entities, children["T310"].id):
            if row.original_device_class == BinarySensorDeviceClass.BATTERY:
                entities.async_remove(row.entity_id)

    with patch.object(_Replayer, "_check_devices", _fault(damage)):
        found = await _hub_replay(harness, hub_corpus)
    plain = [failure for failure in found.failures if "(plain)" in failure]
    assert any(failure.startswith("child count (plain): ") for failure in plain)
    assert "child connection (plain): subg.trigger.contact-sensor" in plain
    assert sorted(
        failure for failure in plain if failure.startswith("battery level")
    ) == [
        "battery level without percentage (plain): subg.trigger.motion-sensor",
        "battery level without percentage (plain): subg.trigger.temp-hmdt-sensor",
    ]


@pytest.mark.parametrize(
    ("suffix", "one_day", "shown"),
    [
        pytest.param(
            "report_interval", replay.ONE_DAY, "sensor.report_interval", id="duration"
        ),
        pytest.param("current_temp", -1000, "sensor.temperature", id="beyond_a_day"),
    ],
)
async def test_remaining_time_check(
    harness: Harness, hub_corpus: Corpus, suffix: str, one_day: int, shown: str
) -> None:
    """Test that a remaining time shown as a duration, or beyond a day, is told."""
    with (
        patch.object(replay, "REMAIN_TIME", suffix),
        patch.object(replay, "ONE_DAY", one_day),
    ):
        found = await _hub_replay(harness, hub_corpus)
    assert any(
        failure.startswith("remaining time as a duration (plain): ")
        and shown in failure
        for failure in found.failures
    )


async def test_growth_check(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that a refresh that asks a hub for more than the one before is told."""
    original = TapoKasaDevice.async_refresh
    refreshes = count()

    async def leaking(device: TapoKasaDevice, *args: Any, **kwargs: Any) -> Any:
        """Refresh a device, asking a hub for one more method at each refresh."""
        if device.info.parent_id is None:
            for leak in range(next(refreshes)):
                with suppress(TapoKasaError):
                    await device.async_call(f"get_leak_{leak}")
        return await original(device, *args, **kwargs)

    with patch.object(TapoKasaDevice, "async_refresh", leaking):
        found = await _hub_replay(harness, hub_corpus)
    assert any(
        failure.startswith("requests grew (plain): 1 new methods, ")
        for failure in found.failures
    )


def test_garbled_batches() -> None:
    """Test that a garbled variant garbles the batches of a device and its children."""
    for garbling in replay.Garbling:
        device = FakeDevice.load(HUB)
        replay._garble(device, garbling)
        for member in (device, *device.children.values()):
            assert getattr(member, garbling) == (
                {*member.responses, *READS}
                if garbling is replay.Garbling.UNNAMED
                else True
            )


def test_variants_of_a_hub(hub_corpus: Corpus) -> None:
    """Test that a hub is replayed in every variant, garbled batches included."""
    content = hub_corpus.convert(_units(hub_corpus)[f"smart/{HUB}"])
    assert replay._variants(content) == VARIANTS


async def test_refresh_checks(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that entities lost, unavailable or showing a placeholder are told."""

    async def refresh(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
        """Lose an entity, make one unavailable and one show a placeholder."""
        states = sorted(
            state.entity_id
            for state in hass.states.async_all()
            if state.domain == "sensor"
        )
        hass.states.async_remove(states[0])
        hass.states.async_set(states[1], STATE_UNAVAILABLE)
        hass.states.async_set(states[2], "-1000")

    with patch.object(replay, "advance", refresh):
        found = await _hub_replay(harness, hub_corpus)
    plain = [failure for failure in found.failures if "(plain)" in failure]
    assert "refresh (plain): entities changed" in plain
    assert any(
        failure.startswith("refresh (plain): unavailable: sensor.") for failure in plain
    )
    assert any(
        failure.startswith("missing reading shown (plain): sensor.")
        for failure in plain
    )


async def test_after_setup_checks(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that diagnostics that fail, writes and an unload that fails are told."""
    task = asyncio.create_task(asyncio.Event().wait())
    with (
        patch.object(
            replay.diagnostics,
            "async_get_config_entry_diagnostics",
            side_effect=ValueError,
        ),
        patch.object(replay, "_writes", return_value={"set_device_info"}),
        patch.object(
            harness.hass.config_entries, "async_unload", AsyncMock(return_value=True)
        ),
        patch.object(replay, "_ours", side_effect=lambda found: found is task),
    ):
        found = await _hub_replay(harness, hub_corpus)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    plain = [failure for failure in found.failures if "(plain)" in failure]
    assert plain == [
        "diagnostics (plain): ValueError",
        "writes (plain): set_device_info",
        "unload (plain): LOADED",
        "unload (plain): device left open",
        "lingering task (plain): 1 tasks",
    ]


async def test_variants_differ(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that a variant with other entities than the plain one is told."""
    original = _Replayer._check_devices

    def checked(self: _Replayer, entry: Any, device: Any, variant: Any) -> Any:
        """Check the devices, the variants after the plain one with one entity more."""
        found = original(self, entry, device, variant)
        return found if variant is VARIANTS[0] else found | {("sensor", "extra")}

    with patch.object(_Replayer, "_check_devices", checked):
        found = await _hub_replay(harness, hub_corpus)
    assert "variants differ (pages of 1): 1 entities more, 0 fewer" in found.failures


async def test_log_and_loop_checks(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that an error logged and an exception the loop saw are told by name."""

    def fail(replayer: _Replayer, hass: HomeAssistant, entry: Any) -> None:
        """Log an error and leave an exception to the event loop."""
        logging.getLogger("custom_components.tapo_kasa.sensor").error("%s", CANARY)

        def explode() -> None:
            """Raise in a callback of the event loop."""
            raise RuntimeError(CANARY)

        hass.loop.call_soon(explode)

    with patch.object(_Replayer, "_check_devices", _fault(fail)):
        found = await _hub_replay(harness, hub_corpus)
    assert found.failures[-2:] == [
        "error logged: custom_components.tapo_kasa.sensor ERROR",
        "uncaught exception: RuntimeError",
    ]
    assert CANARY not in found.message()


async def test_unknown_names(harness: Harness, hub_corpus: Corpus) -> None:
    """Test that components and members the ledger does not know are reported, masked."""
    dump = Dump(Folder.SMART, HUB)
    stored = hub_corpus.read(dump)
    stored["component_nego"]["component_list"] += [
        {"id": "zz_made_up", "ver_code": 1},
        {"id": "02-00-00-00-00-01", "ver_code": 1},
    ]
    stored["get_zz_made_up"] = {
        "zz_member": 1,
        "02-00-00-00-00-01": 2,
        "list": [{"x": 1}],
    }
    found = await async_replay(harness, *_store(hub_corpus.root, dump, stored))
    assert found.passed
    assert found.unknown_components == {"zz_made_up", MASKED}
    assert found.unknown_members == {
        "get_zz_made_up/zz_member",
        f"get_zz_made_up/{MASKED}",
        "get_zz_made_up/list/[]/x",
    }


def _canary(value: object) -> object:
    """Return a value with the canary written into every identifying member."""
    if isinstance(value, dict):
        return {
            key: CANARY
            if key in CANARY_MEMBERS and isinstance(item, str)
            else _canary(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_canary(item) for item in value]
    return value


def _junit(
    path: Path, name: str, properties: list[tuple[str, object]], failed: bool
) -> Path:
    """Write the JUnit report of one replay test, as pytest writes it."""
    items = "".join(
        f'<property name="{key}" value="{value}" />' for key, value in properties
    )
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest">'
        f'<testcase classname="tests.conformance.test_replay" name="test_replay[{name}]">'
        f"<properties>{items}</properties>"
        f"{'<failure message="replay" />' if failed else ''}"
        "</testcase></testsuite></testsuites>",
        encoding="utf-8",
    )
    return path


async def test_canary_never_leaves_a_replay(
    harness: Harness,
    hub_corpus: Corpus,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Test that no value of a dump reaches anything a failed replay produces."""
    caplog.set_level(logging.DEBUG)
    dump = Dump(Folder.SMART, HUB)
    stored = _canary(hub_corpus.read(dump))
    assert isinstance(stored, dict)
    assert CANARY in str(stored)
    stored["get_zz_canary"] = {"zz_canary_member": CANARY, CANARY: CANARY}
    stored["component_nego"]["component_list"].append({"id": CANARY, "ver_code": 1})
    corpus, unit = _store(hub_corpus.root, dump, stored)
    recorded: list[tuple[str, object]] = []

    async def refresh(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
        """Make every entity unavailable and log the canary as an error."""
        logging.getLogger("custom_components.tapo_kasa").error("%s", CANARY)
        for state in hass.states.async_all():
            hass.states.async_set(state.entity_id, STATE_UNAVAILABLE)

    with (
        patch.object(replay, "advance", refresh),
        pytest.raises(pytest.fail.Exception) as failed,
    ):
        await test_replay.test_replay(
            harness.hass,
            harness.freezer,
            harness.aioclient_mock,
            harness.discovery,
            lambda name, value: recorded.append((name, value)),
            corpus,
            unit,
        )
    junit = _junit(hub_corpus.root / "report.xml", str(unit), recorded, True)
    runner = Mock(return_value="")
    issued = report.issue(
        report.Result.FAILURE, "\n".join(report.failures(report.rows(junit))), runner
    )
    captured = capsys.readouterr()
    produced = {
        "message": str(failed.value),
        "properties": repr(recorded),
        "summary": "\n".join(report.summary(report.rows(junit))),
        "failures": "\n".join(report.failures(report.rows(junit))),
        "issue": repr(runner.call_args_list) + issued,
        "logs": caplog.text,
        "output": captured.out + captured.err,
    }
    assert "refresh (plain): unavailable" in produced["failures"]
    assert "error logged" in produced["message"]
    assert all(CANARY not in text for text in produced.values()), [
        name for name, text in produced.items() if CANARY in text
    ]
    assert dict(recorded)["unknown_components"] == MASKED
    assert (
        dict(recorded)["unknown_members"]
        == f"get_zz_canary/{MASKED} get_zz_canary/zz_canary_member"
    )
    assert deepcopy(stored) == stored
