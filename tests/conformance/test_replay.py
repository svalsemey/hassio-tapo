"""Nightly replay of the device dumps of python-kasa.

The replay runs only when KASA_FIXTURES names the directory fetch.py filled,
which the conformance job does; otherwise every test of this module is
skipped, so the suite of a change never depends on the network. Each dump
is one test: a dump of a supported family must set up and pass every check
of replay.py, a dump of any other family must be refused. The test records
the replay in the properties of the test report, which report.py turns into
the summary of the job, and fails with a message made of names and outcome
classes only.
"""

from collections.abc import Callable
import os
from pathlib import Path
from typing import Final

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.core import HomeAssistant

from .convert import Corpus, Unit
from .replay import Harness, async_replay

from tests.wire_discovery import DiscoveryWire

# Directory of the dumps, empty when the replay is not asked for.
DIRECTORY: Final = os.environ.get("KASA_FIXTURES", "")

# Replays the dumps call for, none without dumps.
CORPUS: Final = Corpus(Path(DIRECTORY))
UNITS: Final = CORPUS.units() if DIRECTORY else ()


@pytest.fixture(name="corpus")
def corpus_fixture() -> Corpus:
    """Return the corpus of the dumps to replay."""
    return CORPUS


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.parametrize("unit", UNITS, ids=str)
async def test_replay(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    discovery: DiscoveryWire,
    record_property: Callable[[str, object], None],
    corpus: Corpus,
    unit: Unit,
) -> None:
    """Test that a dump reaches the outcome of its family and passes every check."""
    replay = await async_replay(
        Harness(hass, freezer, aioclient_mock, discovery), corpus, unit
    )
    for name, value in replay.properties():
        record_property(name, value)
    if not replay.passed:
        pytest.fail(replay.message(), pytrace=False)
