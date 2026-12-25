"""Tests for the recordings listing of the Tapo / Kasa client."""

from datetime import date, datetime, timedelta, timezone
import logging
import re
from typing import Any, Final
from uuid import UUID
from zoneinfo import ZoneInfo

from custom_components.tapo_kasa.client import (
    JsonObject,
    TapoKasaAuthError,
    TapoKasaConnection,
    TapoKasaDevice,
    TapoKasaDeviceError,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaProtocol,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.models import as_object
from custom_components.tapo_kasa.client.recordings import (
    TapoKasaRecording,
    TapoKasaRecordings,
)
import pytest

from .conftest import logged_text
from .fake_device import FakeCall, FakeDevice, FakeTransport

pytestmark = pytest.mark.usefixtures("no_retry_pause")

# Time zone the synthetic devices are set to, with daylight saving time.
PARIS: Final = ZoneInfo("Europe/Paris")

# Synthetic identifiers of a camera reached directly, of a hub and of the
# camera paired with it.
CAMERA_ID: Final = "SYNTHETICCAMERA0000000000000000000000001"
HUB_ID: Final = "SYNTHETICHUB000000000000000000000000002"
CHILD_ID: Final = "SYNTHETICCHILD00000000000000000000000003"

# Playback client identifier the synthetic devices hand out, chosen so that
# it cannot be mistaken for anything else in a log.
USER_ID: Final = 731905

# Day searched by most tests, its midnight and two recordings in it, as Unix
# times of 08:00, 08:01 and 08:05 in Paris.
DAY: Final = date(2026, 3, 10)
MIDNIGHT: Final = 1773097200
EIGHT: Final = 1773126000
EIGHT_ONE: Final = 1773126060
EIGHT_FIVE: Final = 1773126300

# Day that the end of daylight saving time makes 25 hours long in Paris, its
# first and last second as Unix times, and a recording at 23:01 that falls in
# its twenty-fifth hour.
LONG_DAY: Final = date(2026, 10, 25)
LONG_DAY_START: Final = 1792879200
LONG_DAY_END: Final = 1792969199
LATE_RECORDING: Final = LONG_DAY_START + 24 * 3600 + 60

# Identity of the client its media session carries, synthetic.
PLAYER: Final = UUID("00000000-0000-4000-8000-0000000000c1")

# Error codes of the playback service.
USER_ID_FULL: Final = -71101
USER_ID_INVALID: Final = -71103
SEARCH_FAILED: Final = -71105
NO_CARD: Final = -71114

# Key of the selection of a day search by Unix times.
SPAN: Final = "search_video_with_utc"

# Start of the debug message of a search by Unix times the device refused.
SPAN_REFUSED: Final = "Search of a day by Unix times refused"

# Indexes of one page of a day search, as the client asks for them.
PAGE: Final = 1000


def _info(device_id: str, parent_id: str | None = None) -> TapoKasaDeviceInfo:
    """Return the synthetic identity of a camera."""
    return TapoKasaDeviceInfo(
        device_id=device_id,
        mac="02:00:00:00:00:31",
        model="C225",
        name="Synthetic camera",
        device_type="SMART.IPCAMERA",
        kind=TapoKasaDeviceKind.CAMERA,
        dialect=TapoKasaDialect.CAMERA,
        hw_version="1.0",
        sw_version="1.0.0 Build 000000 Rel.00000n",
        parent_id=parent_id,
    )


def _device(
    fake: FakeDevice,
    info: TapoKasaDeviceInfo,
    transport: FakeTransport | None = None,
) -> TapoKasaDevice:
    """Return the device layer in front of a fake device, without a login.

    The transport defaults to a new one, for the tests that need none of
    their own to fail requests with.
    """
    return TapoKasaDevice(
        TapoKasaProtocol(transport or FakeTransport(fake), TapoKasaDialect.CAMERA),
        TapoKasaConnection(
            host="192.0.2.50",
            port=443,
            encryption=TapoKasaEncryption.PASSTHROUGH,
            dialect=TapoKasaDialect.CAMERA,
            https=True,
        ),
        info,
    )


def _video(start: object, end: object, **extra: object) -> JsonObject:
    """Return an entry of a day search, wrapped as the device does."""
    return {"video_0": {"startTime": start, "endTime": end, **extra}}


def _videos(*entries: JsonObject) -> JsonObject:
    """Return the answer of a day search."""
    return {"playback": {"search_video_results": list(entries)}}


def _window(params: Any, key: str = "search_video_utility") -> JsonObject:
    """Return the selection of a day search request."""
    selection: JsonObject = params["playback"][key]
    return selection


@pytest.fixture
def fake() -> FakeDevice:
    """Return a camera that hands out a playback client identifier."""
    return FakeDevice(responses={"getUserID": {"user_id": USER_ID}})


@pytest.fixture
def recordings(fake: FakeDevice) -> TapoKasaRecordings:
    """Return the listing of the recordings of the camera reached directly."""
    return TapoKasaRecordings(_device(fake, _info(CAMERA_ID)), PARIS, player=PLAYER)


def _identities(fake: FakeDevice, method: str = "searchVideoOfDay") -> list[object]:
    """Return how each day search of a method named the client, in order.

    A search names the client by the identifier of the device or by the
    identity of the client, never by both.
    """
    windows = [
        next(iter(as_object(call.params["playback"]).values()))
        for call in fake.requests(method)
    ]
    assert not any({"id", "player_id"} <= window.keys() for window in windows)
    return [window.get("id", window.get("player_id")) for window in windows]


async def test_days_of_a_range(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test that the days listed come back as sorted dates of the range only."""
    fake.set(
        "searchDateWithVideo",
        {
            "playback": {
                "search_results": [
                    {"search_results_1": {"date": "20260310"}},
                    {"search_results_2": {"date": "20260305"}},
                    {"search_results_3": {"date": "20260310"}},
                    {"date": "20260312"},
                    {"search_results_4": {"date": "20260401"}},
                    {"search_results_5": {"date": "2026031"}},
                    {"search_results_6": {"date": "20261340"}},
                    {"search_results_7": {"date": 20260311}},
                    {"search_results_8": {"date": "２０２６０３１３"}},
                    {"search_results_9": "20260314"},
                    "20260315",
                ]
            }
        },
    )

    assert await recordings.async_days(date(2026, 3, 1), date(2026, 3, 31)) == (
        date(2026, 3, 5),
        date(2026, 3, 10),
        date(2026, 3, 12),
    )
    assert fake.requests() == [
        FakeCall(
            "searchDateWithVideo",
            {
                "playback": {
                    "search_year_utility": {
                        "channel": [0],
                        "start_date": "20260301",
                        "end_date": "20260331",
                    }
                }
            },
        )
    ]


async def test_days_of_an_empty_range(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test that a range that ends before it starts costs no request."""
    assert await recordings.async_days(date(2026, 3, 2), date(2026, 3, 1)) == ()
    assert not fake.requests()


async def test_days_of_a_month(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test that a month runs from its first to its last day."""
    fake.set(
        "searchDateWithVideo",
        {"playback": {"search_results": [{"one": {"date": "20280229"}}]}},
    )

    assert await recordings.async_month_days(date(2028, 2, 17)) == (date(2028, 2, 29),)
    assert _window(fake.requests()[0].params, "search_year_utility") == {
        "channel": [0],
        "start_date": "20280201",
        "end_date": "20280229",
    }


@pytest.mark.parametrize(
    ("answer", "days"),
    [({"playback": {}}, ()), ({"playback": {"search_results": "none"}}, ())],
)
async def test_days_without_a_list(
    fake: FakeDevice,
    recordings: TapoKasaRecordings,
    answer: JsonObject,
    days: tuple[date, ...],
) -> None:
    """Test that an answer without a list of days lists none."""
    fake.set("searchDateWithVideo", answer)

    assert await recordings.async_days(DAY, DAY) == days


@pytest.mark.parametrize("answer", [{}, {"playback": "none"}])
async def test_device_without_playback(
    fake: FakeDevice, recordings: TapoKasaRecordings, answer: JsonObject
) -> None:
    """Test that an answer without the playback module reports no playback service."""
    fake.set("searchDateWithVideo", answer)
    fake.set("searchVideoOfDay", answer)

    with pytest.raises(TapoKasaUnsupportedError):
        await recordings.async_days(DAY, DAY)
    with pytest.raises(TapoKasaUnsupportedError):
        await recordings.async_recordings(DAY)


async def test_days_refused(fake: FakeDevice, recordings: TapoKasaRecordings) -> None:
    """Test that the error of the device is raised as it is."""
    fake.set("searchDateWithVideo", NO_CARD)

    with pytest.raises(TapoKasaDeviceError) as err:
        await recordings.async_days(DAY, DAY)

    assert (err.value.code, err.value.method) == (NO_CARD, "searchDateWithVideo")


async def test_recordings_of_a_day(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test the recordings of a day, their times, their type and their order."""
    fake.set(
        "searchVideoOfDay",
        _videos(
            _video(EIGHT_FIVE, EIGHT_FIVE + 30, video_type=1),
            _video(EIGHT, EIGHT_ONE, vedio_type=2),
            _video(str(EIGHT_ONE), str(EIGHT_ONE + 20), vedio_type="3"),
            _video(EIGHT, EIGHT_ONE, vedio_type=2),
            {"startTime": EIGHT, "endTime": EIGHT + 5, "vedio_type": True},
            _video(EIGHT_ONE, EIGHT),
            _video(0, EIGHT),
            _video(EIGHT, 2**32),
            _video(True, EIGHT),
            _video("-5", EIGHT),
            _video(EIGHT, None),
            {"video_0": "none"},
            "none",
        ),
    )

    listed = await recordings.async_recordings(DAY)

    assert listed == (
        TapoKasaRecording(
            start=datetime(2026, 3, 10, 8, 0, tzinfo=PARIS),
            end=datetime(2026, 3, 10, 8, 0, 5, tzinfo=PARIS),
        ),
        TapoKasaRecording(
            start=datetime(2026, 3, 10, 8, 0, tzinfo=PARIS),
            end=datetime(2026, 3, 10, 8, 1, tzinfo=PARIS),
            video_type=2,
        ),
        TapoKasaRecording(
            start=datetime(2026, 3, 10, 8, 1, tzinfo=PARIS),
            end=datetime(2026, 3, 10, 8, 1, 20, tzinfo=PARIS),
            video_type=3,
        ),
        TapoKasaRecording(
            start=datetime(2026, 3, 10, 8, 5, tzinfo=PARIS),
            end=datetime(2026, 3, 10, 8, 5, 30, tzinfo=PARIS),
            video_type=1,
        ),
    )
    assert all(item.start.tzinfo is PARIS for item in listed)
    assert listed[1].span == (EIGHT, EIGHT_ONE)
    assert listed[0].start.utcoffset() == timedelta(hours=1)
    assert fake.requests() == [
        FakeCall("getUserID", {"system": {"get_user_id": "null"}}),
        FakeCall(
            "searchVideoOfDay",
            {
                "playback": {
                    "search_video_utility": {
                        "channel": 0,
                        "date": "20260310",
                        "id": USER_ID,
                        "start_index": 0,
                        "end_index": PAGE - 1,
                    }
                }
            },
        ),
    ]


async def test_time_zone_of_the_device(fake: FakeDevice) -> None:
    """Test that the times are given in the time zone handed in, whatever it is."""
    fake.set("searchVideoOfDay", _videos(_video(EIGHT, EIGHT_ONE)))
    listing = TapoKasaRecordings(
        _device(fake, _info(CAMERA_ID)), timezone(timedelta(hours=-5))
    )

    (recording,) = await listing.async_recordings(DAY)

    assert recording.start.isoformat() == "2026-03-10T02:00:00-05:00"
    assert recording.span == (EIGHT, EIGHT_ONE)

    listing.time_zone = PARIS
    (recording,) = await listing.async_recordings(DAY)

    assert recording.start.isoformat() == "2026-03-10T08:00:00+01:00"


@pytest.mark.parametrize("answer", [{"playback": {}}, _videos()])
async def test_day_without_recordings(
    fake: FakeDevice, recordings: TapoKasaRecordings, answer: JsonObject
) -> None:
    """Test that a day with an empty or absent list has no recordings."""
    fake.set("searchVideoOfDay", answer)

    assert await recordings.async_recordings(DAY) == ()
    assert len(fake.requests("searchVideoOfDay")) == 1


async def test_user_id_kept(fake: FakeDevice, recordings: TapoKasaRecordings) -> None:
    """Test that the playback client identifier is asked for once only."""
    fake.set("searchVideoOfDay", _videos(_video(EIGHT, EIGHT_ONE)))

    await recordings.async_recordings(DAY)
    await recordings.async_recordings(DAY + timedelta(days=1))

    assert await recordings.async_user_id() == USER_ID
    assert len(fake.requests("getUserID")) == 1

    fake.set("getUserID", {"user_id": str(USER_ID + 1)})

    assert await recordings.async_user_id(refresh=True) == USER_ID + 1
    assert len(fake.requests("getUserID")) == 2


async def test_user_id_while_all_in_use(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test that a device whose identifiers are all in use is asked once more."""
    fake.set("getUserID", [USER_ID_FULL, {"user_id": USER_ID}])

    assert await recordings.async_user_id() == USER_ID
    assert len(fake.requests("getUserID")) == 2


@pytest.mark.parametrize(
    ("answers", "calls"),
    [([USER_ID_FULL, USER_ID_FULL], 2), ([NO_CARD], 1)],
)
async def test_user_id_refused(
    fake: FakeDevice,
    recordings: TapoKasaRecordings,
    answers: list[int],
    calls: int,
) -> None:
    """Test that an identifier refused for good raises the error of the device."""
    fake.set("getUserID", list(answers))

    with pytest.raises(TapoKasaDeviceError) as err:
        await recordings.async_user_id()

    assert err.value.code == answers[-1]
    assert len(fake.requests("getUserID")) == calls


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"user_id": "abc"},
        {"user_id": True},
        {"user_id": 1.5},
        {"user_id": "７"},
        {"user_id": "9" * 5000},
    ],
)
async def test_user_id_unusable(
    fake: FakeDevice, recordings: TapoKasaRecordings, answer: JsonObject
) -> None:
    """Test that an answer without an integer identifier cannot be used."""
    fake.set("getUserID", answer)

    with pytest.raises(TapoKasaResponseError):
        await recordings.async_recordings(DAY)


@pytest.mark.parametrize("code", [USER_ID_INVALID, SEARCH_FAILED])
async def test_identifier_renewed(
    fake: FakeDevice, recordings: TapoKasaRecordings, code: int
) -> None:
    """Test that a search refused for its identifier is sent again with a new one."""
    fake.set("getUserID", [{"user_id": USER_ID}, {"user_id": USER_ID + 1}])
    fake.set("searchVideoOfDay", [code, _videos(_video(EIGHT, EIGHT_ONE))])

    assert len(await recordings.async_recordings(DAY)) == 1
    assert len(await recordings.async_recordings(DAY)) == 1
    assert _identities(fake) == [USER_ID, USER_ID + 1, USER_ID + 1]


async def test_identifier_refused_twice(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test that the identity of the client refused after a new identifier raises."""
    fake.set("searchVideoOfDay", USER_ID_INVALID)

    with pytest.raises(TapoKasaDeviceError) as err:
        await recordings.async_recordings(DAY)

    assert err.value.code == USER_ID_INVALID
    assert _identities(fake) == [USER_ID, USER_ID, PLAYER.hex]
    assert len(fake.requests("getUserID")) == 2


async def test_identity_of_the_client(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test a device that refuses every identifier and takes the client identity.

    The identity is tried first from then on, and the identifier again when
    the device refuses it in turn.
    """
    found = _videos(_video(EIGHT, EIGHT_ONE))
    fake.set(
        "searchVideoOfDay",
        [USER_ID_INVALID, USER_ID_INVALID, found, found, USER_ID_INVALID, found, found],
    )

    for _ in range(4):
        assert len(await recordings.async_recordings(DAY)) == 1

    assert _identities(fake) == [
        USER_ID,
        USER_ID,
        PLAYER.hex,
        PLAYER.hex,
        PLAYER.hex,
        USER_ID,
        USER_ID,
    ]
    assert len(fake.requests("getUserID")) == 2


async def test_identity_of_the_client_drawn() -> None:
    """Test that a listing given no client identity draws one of 32 hex digits."""
    fake = FakeDevice(
        responses={
            "getUserID": {"user_id": USER_ID},
            "searchVideoOfDay": [USER_ID_INVALID, USER_ID_INVALID, _videos()],
        }
    )
    listing = TapoKasaRecordings(_device(fake, _info(CAMERA_ID)), PARIS)

    assert await listing.async_recordings(DAY) == ()
    assert re.fullmatch("[0-9a-f]{32}", str(_identities(fake)[-1]))


async def test_search_without_result(
    fake: FakeDevice,
    recordings: TapoKasaRecordings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a day without result by its date and by Unix times is empty."""
    fake.set("searchVideoOfDay", SEARCH_FAILED)
    fake.set("searchVideoWithUTC", SEARCH_FAILED)

    with caplog.at_level(logging.DEBUG):
        assert await recordings.async_recordings(DAY) == ()

    assert _identities(fake) == [USER_ID, USER_ID]
    assert [
        _window(call.params, SPAN) for call in fake.requests("searchVideoWithUTC")
    ] == [
        {
            "channel": 0,
            "start_time": MIDNIGHT,
            "end_time": MIDNIGHT + 24 * 3600 - 1,
            "id": USER_ID,
            "start_index": 0,
            "end_index": PAGE - 1,
        }
    ]
    assert SPAN_REFUSED not in caplog.text


async def test_longer_day_searched_by_unix_times(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test a day the date finds nothing for, listed by its 25 hours of Unix times."""
    fake.set("searchVideoOfDay", SEARCH_FAILED)
    fake.set(
        "searchVideoWithUTC",
        _videos(
            _video(LONG_DAY_START + 60, LONG_DAY_START + 90),
            _video(LATE_RECORDING, LATE_RECORDING + 30),
        ),
    )

    listed = await recordings.async_recordings(LONG_DAY)

    assert [recording.span for recording in listed] == [
        (LONG_DAY_START + 60, LONG_DAY_START + 90),
        (LATE_RECORDING, LATE_RECORDING + 30),
    ]
    assert listed[-1].start.isoformat() == "2026-10-25T23:01:00+01:00"
    assert [call.method for call in fake.requests()] == [
        "getUserID",
        "searchVideoOfDay",
        "getUserID",
        "searchVideoOfDay",
        "searchVideoWithUTC",
    ]
    window = _window(fake.requests("searchVideoWithUTC")[0].params, SPAN)
    assert (window["start_time"], window["end_time"]) == (LONG_DAY_START, LONG_DAY_END)
    assert window["end_time"] + 1 - window["start_time"] == 25 * 3600
    assert window["id"] == USER_ID


async def test_longer_day_read_by_pages(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test that the search of a day by Unix times again is read to its end."""
    every = [
        _video(LONG_DAY_START + 60 * index, LONG_DAY_START + 60 * index + 30)
        for index in range(PAGE + 500)
    ]
    fake.set("searchVideoOfDay", SEARCH_FAILED)
    fake.set(
        "searchVideoWithUTC",
        lambda params: _videos(
            *every[
                _window(params, SPAN)["start_index"] : _window(params, SPAN)[
                    "end_index"
                ]
                + 1
            ]
        ),
    )

    assert len(await recordings.async_recordings(LONG_DAY)) == PAGE + 500
    assert [
        _window(call.params, SPAN)["start_index"]
        for call in fake.requests("searchVideoWithUTC")
    ] == [0, PAGE]


async def test_longer_day_by_the_identity_of_the_client(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test that the day searched again names the client as the device took it."""
    fake.set("searchVideoOfDay", [USER_ID_INVALID, USER_ID_INVALID, SEARCH_FAILED])
    fake.set("searchVideoWithUTC", _videos(_video(LATE_RECORDING, LATE_RECORDING + 30)))

    assert len(await recordings.async_recordings(LONG_DAY)) == 1
    assert len(await recordings.async_recordings(LONG_DAY)) == 1

    assert _identities(fake) == [USER_ID, USER_ID, PLAYER.hex, PLAYER.hex]
    assert _identities(fake, "searchVideoWithUTC") == [PLAYER.hex, PLAYER.hex]


@pytest.mark.parametrize("code", [None, NO_CARD], ids=["unknown_method", "no_card"])
async def test_longer_day_search_refused(
    fake: FakeDevice,
    recordings: TapoKasaRecordings,
    caplog: pytest.LogCaptureFixture,
    code: int | None,
) -> None:
    """Test that a search by Unix times the device refuses gives an empty day."""
    fake.set("searchVideoOfDay", SEARCH_FAILED)
    if code is not None:
        fake.set("searchVideoWithUTC", code)

    with caplog.at_level(logging.DEBUG):
        assert await recordings.async_recordings(LONG_DAY) == ()

    assert len(fake.requests("searchVideoWithUTC")) == 1
    assert caplog.text.count(SPAN_REFUSED) == 1
    assert str(USER_ID) not in logged_text(caplog)


@pytest.mark.parametrize(
    "error",
    [TapoKasaAuthError(code=-1501), TapoKasaRetryableError(code=-40401)],
    ids=["credentials", "session"],
)
async def test_longer_day_search_failed(
    fake: FakeDevice, error: TapoKasaDeviceError
) -> None:
    """Test that refused credentials or a lost session on the search again are raised.

    The four requests before it read the identifier and search the day by
    its date twice; the search by Unix times then fails on every attempt,
    and the device never runs it.
    """
    fake.set("searchVideoOfDay", SEARCH_FAILED)
    fake.set("searchVideoWithUTC", _videos(_video(LATE_RECORDING, LATE_RECORDING + 30)))
    transport = FakeTransport(fake)
    transport.fail(None, None, None, None, error, error)
    listing = TapoKasaRecordings(
        _device(fake, _info(CAMERA_ID), transport), PARIS, player=PLAYER
    )

    with pytest.raises(type(error)):
        await listing.async_recordings(LONG_DAY)

    assert {
        request["method"]
        for sent in transport.sent[4:]
        for request in sent["params"]["requests"]
    } == {"searchVideoWithUTC"}
    assert not fake.requests("searchVideoWithUTC")


async def test_search_refused(fake: FakeDevice, recordings: TapoKasaRecordings) -> None:
    """Test that any other refusal is raised at once."""
    fake.set("searchVideoOfDay", NO_CARD)

    with pytest.raises(TapoKasaDeviceError) as err:
        await recordings.async_recordings(DAY)

    assert (err.value.code, err.value.method) == (NO_CARD, "searchVideoOfDay")
    assert len(fake.requests("searchVideoOfDay")) == 1


def _paged(total: int) -> Any:
    """Return a day search that serves a list of recordings by windows of indexes.

    The recordings start one per minute from 08:00, each lasting 30 seconds.
    """
    every = [
        _video(EIGHT + 60 * index, EIGHT + 60 * index + 30) for index in range(total)
    ]

    def _answer(params: Any) -> JsonObject:
        """Answer the window of recordings the request asks for."""
        window = _window(params)
        return _videos(*every[window["start_index"] : window["end_index"] + 1])

    return _answer


@pytest.mark.parametrize(("total", "pages"), [(2500, 3), (2000, 3), (999, 1)])
async def test_day_read_by_pages(
    fake: FakeDevice, recordings: TapoKasaRecordings, total: int, pages: int
) -> None:
    """Test that a long day is read window after window until one comes short."""
    fake.set("searchVideoOfDay", _paged(total))

    listed = await recordings.async_recordings(DAY)

    assert len(listed) == total
    assert listed[-1].span[0] == EIGHT + 60 * (total - 1)
    assert [
        (window["start_index"], window["end_index"])
        for window in map(
            _window, (call.params for call in fake.requests("searchVideoOfDay"))
        )
    ] == [(PAGE * page, PAGE * page + PAGE - 1) for page in range(pages)]


async def test_device_ignoring_the_window(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test that a device answering the same full list to every window is read twice."""
    fake.set(
        "searchVideoOfDay",
        _videos(
            *(
                _video(EIGHT + 60 * index, EIGHT + 60 * index + 30)
                for index in range(PAGE)
            )
        ),
    )

    assert len(await recordings.async_recordings(DAY)) == PAGE
    assert len(fake.requests("searchVideoOfDay")) == 2


async def test_end_of_list_reported_as_failure(
    fake: FakeDevice, recordings: TapoKasaRecordings
) -> None:
    """Test that a search without result past the first window ends the list."""
    full = _paged(PAGE)
    fake.set(
        "searchVideoOfDay",
        lambda params: (
            full(params) if not _window(params)["start_index"] else SEARCH_FAILED
        ),
    )

    assert len(await recordings.async_recordings(DAY)) == PAGE
    assert len(fake.requests("searchVideoOfDay")) == 2
    assert len(fake.requests("getUserID")) == 1


async def test_endless_device(fake: FakeDevice, recordings: TapoKasaRecordings) -> None:
    """Test that a device that never ends its list is not followed for ever."""
    fake.set("searchVideoOfDay", _paged(PAGE * 50))

    assert len(await recordings.async_recordings(DAY)) == PAGE * 20
    assert len(fake.requests("searchVideoOfDay")) == 20


@pytest.mark.parametrize(
    ("day", "start", "end"),
    [
        (DAY, MIDNIGHT, 1773183599),
        (date(2026, 3, 29), 1774738800, 1774821599),
    ],
)
async def test_recordings_of_a_paired_camera(day: date, start: int, end: int) -> None:
    """Test that a camera paired with a hub searches its day by Unix times.

    The second day is shortened by the change to daylight saving time.
    """
    child = FakeDevice(
        responses={
            "getUserID": {"user_id": USER_ID},
            "searchVideoWithUTC": _videos(_video(start + 60, start + 90, vedio_type=2)),
        }
    )
    hub = FakeDevice(children={CHILD_ID: child})
    listing = TapoKasaRecordings(_device(hub, _info(CHILD_ID, HUB_ID)), PARIS)

    (recording,) = await listing.async_recordings(day)

    assert recording.start == datetime.combine(
        day, datetime.min.time(), PARIS
    ) + timedelta(minutes=1)
    assert child.requests() == [
        FakeCall("getUserID", {"system": {"get_user_id": "null"}}),
        FakeCall(
            "searchVideoWithUTC",
            {
                "playback": {
                    "search_video_with_utc": {
                        "channel": 0,
                        "start_time": start,
                        "end_time": end,
                        "id": USER_ID,
                        "start_index": 0,
                        "end_index": PAGE - 1,
                    }
                }
            },
        ),
    ]
    assert not hub.requests("searchVideoWithUTC")


async def test_paired_camera_without_result() -> None:
    """Test that a camera paired with a hub is not searched once more for nothing."""
    child = FakeDevice(
        responses={
            "getUserID": {"user_id": USER_ID},
            "searchVideoWithUTC": SEARCH_FAILED,
        }
    )
    hub = FakeDevice(children={CHILD_ID: child})
    listing = TapoKasaRecordings(_device(hub, _info(CHILD_ID, HUB_ID)), PARIS)

    assert await listing.async_recordings(LONG_DAY) == ()
    assert [call.method for call in child.requests()] == [
        "getUserID",
        "searchVideoWithUTC",
        "getUserID",
        "searchVideoWithUTC",
    ]
    assert {
        (window["start_time"], window["end_time"])
        for window in (
            _window(call.params, SPAN) for call in child.requests("searchVideoWithUTC")
        )
    } == {(LONG_DAY_START, LONG_DAY_END)}


async def test_identifier_never_logged(
    fake: FakeDevice,
    recordings: TapoKasaRecordings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the playback client identifier does not reach the log."""
    fake.set("searchVideoOfDay", [USER_ID_INVALID, _videos(_video(EIGHT, EIGHT_ONE))])

    with caplog.at_level(logging.DEBUG):
        await recordings.async_recordings(DAY)

    assert str(USER_ID) not in logged_text(caplog)
