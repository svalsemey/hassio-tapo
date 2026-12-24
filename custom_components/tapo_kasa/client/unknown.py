"""Logging of the values a device sends that the client and its users do not know.

Devices add states, categories and event names with their firmware, and a
faulty or hostile one can send a new value at every read. Each such value is
worth one line of the debug log, not one per read, and must neither fill the
memory nor stretch a log line without bound. A value that costs a device
its updates, as an entry of a hub list that cannot be read, is worth one
warning instead, under the same bounds.

The messages logged are remembered in one cache for the whole process, the
oldest forgotten first beyond a fixed number, and the values a message
carries are cut to a length a log line takes before they are remembered. A
value forgotten by the cache is logged again the next time it comes, which
keeps the memory bounded whatever the number of values a device invents.
"""

from functools import lru_cache
import logging
from typing import Final

# Messages remembered, so that each is logged once while it stays among the
# latest ones; the oldest is forgotten beyond this number.
_REMEMBERED: Final = 64

# Characters of a value a log line shows, enough to recognise a state, a
# category or an event name.
_SHOWN: Final = 40


@lru_cache(maxsize=_REMEMBERED)
def _log_once(logger: logging.Logger, level: int, message: str, *args: str) -> None:
    """Log a message at a level, which the cache keeps from being logged again."""
    logger.log(level, message, *args)


def log_unknown(
    logger: logging.Logger, message: str, *args: object, level: int = logging.DEBUG
) -> None:
    """Log once a message about values a device sent, at debug level by default.

    Each argument is cut to a length a log line takes: a text as it is, any
    other value as its representation. The same message with the same
    arguments at the same level is logged again only once the cache has
    forgotten it.
    """
    _log_once(
        logger,
        level,
        message,
        *((arg if isinstance(arg, str) else repr(arg))[:_SHOWN] for arg in args),
    )
