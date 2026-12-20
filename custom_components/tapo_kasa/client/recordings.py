"""Recordings kept on the memory card of a camera.

A camera, a doorbell or a camera paired with a hub records on its memory card
and lists what it holds in two steps: the days that have recordings, then
the recordings of one day. TapoKasaRecordings asks both through the device
layer, which relays the requests of a paired camera through its hub, and
turns the answers into dates and frozen TapoKasaRecording objects.

The days are calendar days of the device. The start and end of a recording
are Unix times read on the clock of the device; they are given back as
datetimes in the time zone of the device, which the caller knows from the
device settings and hands in, so that a recording is shown at the wall-clock
time the device itself shows. The exact Unix times stay available for the
media session, which asks for a recording by them.

The search of one day takes the identifier the device gives to a playback
client, read once and kept: the device holds a few of them only, so asking
for a new one each time would use them up. A device that no longer accepts
the identifier kept is asked for a new one, once per search. A camera
reached directly searches a day by its date; a camera paired with a hub
only searches by Unix times, so its day runs from midnight to midnight in
the time zone handed in. Either search is paged, by windows of indexes, and
read to its end.

The search of a day also selects that day for the media session: a camera
sends nothing of a recording before the day that holds it was searched.
Everything read from the device is checked and bounded: an entry that is
not a date, or a recording whose times are not plausible, is left out.
"""

import asyncio
from calendar import monthrange
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from functools import partial
from operator import attrgetter
from typing import Any, Final

from .device import TapoKasaDevice
from .errors import TapoKasaDeviceError, TapoKasaResponseError, TapoKasaUnsupportedError
from .models import JsonObject, as_object

# Methods of the playback service: identifier of a playback client, days with
# recordings, recordings of a day by date and by Unix times.
_METHOD_USER_ID: Final = "getUserID"
_METHOD_DAYS: Final = "searchDateWithVideo"
_METHOD_DAY: Final = "searchVideoOfDay"
_METHOD_SPAN: Final = "searchVideoWithUTC"

# Module of the answers of the playback service.
_PLAYBACK: Final = "playback"

# Every playback client identifier of the device is in use, which a download
# in progress causes; another request usually gets one.
_CODE_USER_ID_FULL: Final = -71101

# Playback client identifier no longer accepted.
_CODE_USER_ID_INVALID: Final = -71103

# Search without result, which is also how a device answers a day without
# recordings or an identifier it dropped.
_CODE_SEARCH_FAILED: Final = -71105

# Codes after which a search is sent again with a new identifier.
_RENEW_CODES: Final = frozenset({_CODE_USER_ID_INVALID, _CODE_SEARCH_FAILED})

# Number of indexes asked for by one request of a day search, the end index
# being included in the window.
_PAGE_SIZE: Final = 1000

# Most pages read for one day, far beyond what a day of recordings fills;
# a device that keeps answering past it is not followed further.
_MAX_PAGES: Final = 20

# Range of the Unix times accepted for a recording, which also keeps the
# conversion to a datetime within the limits of the platform.
_MIN_EPOCH: Final = 1
_MAX_EPOCH: Final = 2**32 - 1

# Most digits of an integer written as text, which keeps the conversion of a
# device answer away from the limit Python puts on long numbers.
_MAX_DIGITS: Final = 20

# Names under which a recording reports the kind of its trigger.
_TYPE_KEYS: Final = ("vedio_type", "video_type")


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaRecording:
    """One recording on the memory card, between two instants of the device clock.

    video_type is the integer by which the device classes the recording, as
    it reports it, None when it reports none.
    """

    start: datetime
    end: datetime
    video_type: int | None = None

    @property
    def span(self) -> tuple[int, int]:
        """Return the Unix times of the start and the end, as the device names them."""
        return int(self.start.timestamp()), int(self.end.timestamp())


class TapoKasaRecordings:
    """Lists the days and the recordings held by the memory card of a device.

    time_zone is the time zone of the device; the caller replaces it when the
    device settings change.
    """

    def __init__(self, device: TapoKasaDevice, time_zone: tzinfo) -> None:
        """Bind the listing to a device and the time zone it is set to."""
        self.device = device
        self.time_zone = time_zone
        self._lock = asyncio.Lock()
        self._user_id: int | None = None

    async def async_user_id(self, *, refresh: bool = False) -> int:
        """Return the playback client identifier of the device, read once and kept.

        A refresh asks the device for a new one. A device whose identifiers
        are all in use is asked once more.
        """
        async with self._lock:
            if refresh or self._user_id is None:
                self._user_id = await self._async_read_user_id()
            return self._user_id

    async def async_days(self, first: date, last: date) -> tuple[date, ...]:
        """Return the days between two dates, both included, that have recordings."""
        if first > last:
            return ()
        result = await self.device.async_call(
            _METHOD_DAYS,
            {
                _PLAYBACK: {
                    "search_year_utility": {
                        "channel": [0],
                        "start_date": f"{first:%Y%m%d}",
                        "end_date": f"{last:%Y%m%d}",
                    }
                }
            },
        )
        return tuple(
            sorted(
                {
                    day
                    for entry in _entries(_listing(result, "search_results"))
                    if (day := _day(entry.get("date"))) is not None
                    and first <= day <= last
                }
            )
        )

    async def async_month_days(self, month: date) -> tuple[date, ...]:
        """Return the days of the month of a date that have recordings."""
        return await self.async_days(
            month.replace(day=1),
            month.replace(day=monthrange(month.year, month.month)[1]),
        )

    async def async_recordings(self, day: date) -> tuple[TapoKasaRecording, ...]:
        """Return the recordings of a day, in the order of their start.

        A day without recordings gives an empty tuple. The pages of the
        search are read until one comes short or brings nothing new.
        """
        found: dict[tuple[int, int], TapoKasaRecording] = {}
        for page in range(_MAX_PAGES):
            entries = await self._async_page(day, page * _PAGE_SIZE)
            fresh = {
                recording.span: recording
                for entry in _entries(entries)
                if (recording := self._recording(entry)) is not None
                and recording.span not in found
            }
            found |= fresh
            if len(entries) < _PAGE_SIZE or not fresh:
                break
        return tuple(sorted(found.values(), key=attrgetter("start", "end")))

    async def _async_read_user_id(self) -> int:
        """Ask the device for a playback client identifier, twice if all are in use."""
        call = partial(
            self.device.async_call, _METHOD_USER_ID, {"system": {"get_user_id": "null"}}
        )
        try:
            result = await call()
        except TapoKasaDeviceError as err:
            if err.code != _CODE_USER_ID_FULL:
                raise
            result = await call()
        if (user_id := _integer(result.get("user_id"))) is None:
            raise TapoKasaResponseError
        return user_id

    async def _async_page(self, day: date, start: int) -> list[Any]:
        """Return the entries of one window of the search of a day.

        A refused identifier is replaced once. A search without result means
        a day without recordings on the first window, once a new identifier
        did not change the answer, and the end of the list on a later one.
        """
        method, key, selector = self._search(day)
        refresh = False
        while True:
            window = selector | {
                "id": await self.async_user_id(refresh=refresh),
                "start_index": start,
                "end_index": start + _PAGE_SIZE - 1,
            }
            try:
                return _listing(
                    await self.device.async_call(method, {_PLAYBACK: {key: window}}),
                    "search_video_results",
                )
            except TapoKasaDeviceError as err:
                if err.code == _CODE_SEARCH_FAILED and (refresh or start):
                    return []
                if refresh or err.code not in _RENEW_CODES:
                    raise
            refresh = True

    def _search(self, day: date) -> tuple[str, str, JsonObject]:
        """Return the method, the selector name and the selection of a day search.

        A camera paired with a hub selects the day by the Unix times of its
        first and last second in the time zone of the device, which also
        holds on a day that daylight saving time makes shorter or longer.
        """
        if self.device.info.parent_id is None:
            return (
                _METHOD_DAY,
                "search_video_utility",
                {
                    "channel": 0,
                    "date": f"{day:%Y%m%d}",
                },
            )
        return (
            _METHOD_SPAN,
            "search_video_with_utc",
            {
                "channel": 0,
                "start_time": int(
                    datetime.combine(day, time(), self.time_zone).timestamp()
                ),
                "end_time": int(
                    datetime.combine(
                        day + timedelta(days=1), time(), self.time_zone
                    ).timestamp()
                )
                - 1,
            },
        )

    def _recording(self, entry: JsonObject) -> TapoKasaRecording | None:
        """Return the recording an entry describes, None when its times are not usable."""
        if (
            (start := _epoch(entry.get("startTime"))) is None
            or (end := _epoch(entry.get("endTime"))) is None
            or end < start
        ):
            return None
        return TapoKasaRecording(
            start=datetime.fromtimestamp(start, self.time_zone),
            end=datetime.fromtimestamp(end, self.time_zone),
            video_type=next(
                (
                    value
                    for key in _TYPE_KEYS
                    if (value := _integer(entry.get(key))) is not None
                ),
                None,
            ),
        )


def _listing(result: JsonObject, key: str) -> list[Any]:
    """Return the list under a key of the playback module of an answer.

    An answer without the playback module comes from a device without a
    playback service. A list that is absent is empty.
    """
    if not isinstance(playback := result.get(_PLAYBACK), dict):
        raise TapoKasaUnsupportedError
    return entries if isinstance(entries := playback.get(key), list) else []


def _entries(items: list[Any]) -> Iterator[JsonObject]:
    """Yield the objects of a listing, each wrapped or not in an object of one member."""
    for item in map(as_object, items):
        if any(key in item for key in ("date", "startTime")):
            yield item
        else:
            yield from (value for value in item.values() if isinstance(value, dict))


def _integer(value: object) -> int | None:
    """Return an integer given as a number or as decimal digits, None otherwise."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and len(value) <= _MAX_DIGITS and _digits(value):
        return int(value)
    return None


def _digits(value: str) -> bool:
    """Return whether a text is made of ASCII decimal digits only."""
    return value.isascii() and value.isdecimal()


def _epoch(value: object) -> int | None:
    """Return a plausible Unix time, None otherwise."""
    return (
        number
        if (number := _integer(value)) is not None
        and _MIN_EPOCH <= number <= _MAX_EPOCH
        else None
    )


def _day(value: object) -> date | None:
    """Return the date written as eight digits, year, month and day, None otherwise."""
    if not isinstance(value, str) or len(value) != 8 or not _digits(value):
        return None
    with suppress(ValueError):
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    return None
