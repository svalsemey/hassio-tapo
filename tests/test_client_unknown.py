"""Tests for the logging of unknown values of the Tapo / Kasa client."""

import logging
from typing import Final

from custom_components.tapo_kasa.client import log_unknown, unknown
import pytest

# Logger the tests log through.
LOGGER: Final = logging.getLogger(__name__)


def _logged(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str]]:
    """Return the level and the text of each record of the test logger."""
    return [
        (record.levelno, record.getMessage())
        for record in caplog.records
        if record.name == LOGGER.name
    ]


def test_logged_once_cut_and_typed(caplog: pytest.LogCaptureFixture) -> None:
    """Test that a message is logged once at debug level, its values cut and typed.

    A text is shown as it is, any other value as its representation.
    """
    caplog.set_level(logging.DEBUG, logger=LOGGER.name)

    for value in ("plc", "plc", 7, "7", None, ["plc"], "x" * 100, "x" * 100):
        log_unknown(LOGGER, "Unknown %s of %s", value, "Hallway hub")

    assert _logged(caplog) == [
        (logging.DEBUG, f"Unknown {shown} of Hallway hub")
        for shown in ("plc", "7", "None", "['plc']", "x" * 40)
    ]


def test_memory_bounded(caplog: pytest.LogCaptureFixture) -> None:
    """Test that ever new values keep the memory bounded, the oldest logged again."""
    caplog.set_level(logging.DEBUG, logger=LOGGER.name)

    for index in range(100):
        log_unknown(LOGGER, "Unknown value %s", index)
    log_unknown(LOGGER, "Unknown value %s", 0)
    log_unknown(LOGGER, "Unknown value %s", 99)

    assert unknown._log_once.cache_info().currsize == unknown._REMEMBERED == 64
    assert _logged(caplog) == [
        (logging.DEBUG, f"Unknown value {index}") for index in (*range(100), 0)
    ]


def test_logged_once_at_the_level_told(caplog: pytest.LogCaptureFixture) -> None:
    """Test that a message told a level is logged once at it, apart from debug.

    The same message at debug level is another one, logged once as well.
    """
    caplog.set_level(logging.DEBUG, logger=LOGGER.name)

    for level in (logging.WARNING, logging.WARNING, logging.DEBUG, logging.WARNING):
        log_unknown(
            LOGGER, "Entry skipped, its member %s is malformed", "nickname", level=level
        )

    assert _logged(caplog) == [
        (level, "Entry skipped, its member nickname is malformed")
        for level in (logging.WARNING, logging.DEBUG)
    ]
