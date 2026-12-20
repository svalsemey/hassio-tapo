"""Tests for the request layer of the Tapo / Kasa client.

The real layer always runs, on the clear-text transport and the fake device.
"""

import asyncio
from collections.abc import Sequence
from contextlib import nullcontext
import logging
from typing import Any, Final, NamedTuple
from unittest.mock import patch

from custom_components.tapo_kasa.client import protocol as protocol_module
from custom_components.tapo_kasa.client.const import (
    CODE_MISSING,
    CODE_NOT_QUERIED,
    DEFAULT_RETRIES,
    RETRY_PAUSE,
    RETRYABLE_CODES,
    SESSION_CODES,
    UNSUPPORTED_CODES,
)
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaChildOfflineError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaTimeoutError,
)
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaDialect,
    TapoKasaRequest,
)
from custom_components.tapo_kasa.client.protocol import TapoKasaProtocol
import pytest

from .fake_device import (
    BAD_REQUEST,
    UNKNOWN_METHOD,
    FakeCall,
    FakeDevice,
    FakeResponse,
    FakeTransport,
)

# Dialects of the simulated devices.
CAMERA: Final = TapoKasaDialect.CAMERA
SMART: Final = TapoKasaDialect.SMART
# Identifier of the child a parent device relays requests to.
CHILD_ID: Final = "CHILD0000000000000000000000000000000001"
# Reads of the simulated camera, with their parameters and results.
LED_PARAMS: Final = {"led": {"name": ["config"]}}
LED_RESULT: Final = {"led": {"config": {"enabled": "on"}}}
MASK_PARAMS: Final = {"lens_mask": {"name": ["lens_mask_info"]}}
MASK_RESULT: Final = {"lens_mask": {"lens_mask_info": {"enabled": "off"}}}
# Answers of the simulated devices by method: a result or an error code.
CAMERA_RESPONSES: Final = {
    "getLedStatus": LED_RESULT,
    "getLensMaskConfig": MASK_RESULT,
    "setLedStatus": 0,
    "getPresetConfig": -40210,
}
SMART_RESPONSES: Final = {
    "get_device_info": {"model": "D100C"},
    "get_device_time": {"timestamp": 1797638400},
    "get_pair_list": {"mac_list": []},
    "set_device_info": 0,
}
# Entries of a list too long for one page of ten.
CHILDREN: Final = [{"device_id": f"CHILD{index:04}"} for index in range(14)]


class Bench(NamedTuple):
    """Request layer under test with everything a test asserts on."""

    protocol: TapoKasaProtocol
    transport: FakeTransport
    device: FakeDevice
    pauses: list[float]


def bench(
    dialect: TapoKasaDialect = CAMERA,
    responses: dict[str, FakeResponse] | None = None,
    **device_options: Any,
) -> Bench:
    """Return a request layer on a fake device, with its pauses recorded."""
    device = FakeDevice(
        dialect,
        (CAMERA_RESPONSES if dialect is CAMERA else SMART_RESPONSES)
        if responses is None
        else responses,
        **device_options,
    )
    pauses: list[float] = []

    async def pause(seconds: float) -> None:
        """Record a pause instead of waiting."""
        pauses.append(seconds)

    return Bench(
        TapoKasaProtocol(transport := FakeTransport(device), dialect, pause=pause),
        transport,
        device,
        pauses,
    )


def hub_bench(dialect: TapoKasaDialect = CAMERA) -> tuple[Bench, FakeDevice]:
    """Return a request layer on a hub with one child, and that child."""
    child = FakeDevice(
        dialect, CAMERA_RESPONSES if dialect is CAMERA else SMART_RESPONSES
    )
    return bench(dialect, {}, children={CHILD_ID: child}), child


def calls(*methods: str | tuple[str, JsonObject | None]) -> list[TapoKasaRequest]:
    """Return requests for methods given alone or with their parameters."""
    return [
        TapoKasaRequest(method=method)
        if isinstance(method, str)
        else TapoKasaRequest(method=method[0], params=method[1])
        for method in methods
    ]


def plain(request: JsonObject) -> JsonObject:
    """Return a request without its time and client identifier."""
    return {
        key: value
        for key, value in request.items()
        if key not in {"request_time_milis", "terminal_uuid"}
    }


def batch(*requests: JsonObject) -> JsonObject:
    """Return a batch request of sub-requests."""
    return {"method": "multipleRequest", "params": {"requests": [*requests]}}


def camera_relay(request: JsonObject) -> JsonObject:
    """Return the request a camera hub receives to relay one to the child."""
    return batch(
        {
            "method": "controlChild",
            "params": {
                "childControl": {"device_id": CHILD_ID, "request_data": request}
            },
        }
    )


def smart_relay(request: JsonObject) -> JsonObject:
    """Return the request a SMART hub receives to relay one to the child."""
    return {
        "method": "control_child",
        "params": {"device_id": CHILD_ID, "requestData": request},
    }


def shapes(outcomes: Sequence[object]) -> list[object]:
    """Return outcomes with each error replaced by its class, code and method."""
    return [
        (type(outcome), outcome.code, outcome.method)
        if isinstance(outcome, TapoKasaDeviceError)
        else outcome
        for outcome in outcomes
    ]


def methods(request: JsonObject) -> list[str]:
    """Return the method names carried by a batch."""
    return [item["method"] for item in request["params"]["requests"]]


async def test_camera_query() -> None:
    """Test a camera query: one stamped batch, one outcome per request."""
    protocol, transport, device, pauses = bench()

    outcomes = await protocol.async_query(
        calls(
            ("getLedStatus", LED_PARAMS),
            ("getPresetConfig", {"preset": {"name": ["preset"]}}),
            ("setLedStatus", {"led": {"config": {"enabled": "off"}}}),
            ("getNothing", {}),
            ("getLensMaskConfig", MASK_PARAMS),
        )
    )

    assert shapes(outcomes) == [
        LED_RESULT,
        (TapoKasaDeviceError, -40210, "getPresetConfig"),
        {},
        (TapoKasaDeviceError, UNKNOWN_METHOD[CAMERA], "getNothing"),
        MASK_RESULT,
    ]
    assert str(outcomes[1]) == "getPresetConfig failed with code -40210"
    (request,) = transport.sent
    assert list(request) == ["method", "request_time_milis", "terminal_uuid", "params"]
    assert isinstance(request["request_time_milis"], int)
    assert len(request["terminal_uuid"]) == 24
    assert request["terminal_uuid"].endswith("==")
    assert plain(request) == batch(
        {"method": "getLedStatus", "params": LED_PARAMS},
        {"method": "getPresetConfig", "params": {"preset": {"name": ["preset"]}}},
        {"method": "setLedStatus", "params": {"led": {"config": {"enabled": "off"}}}},
        {"method": "getNothing"},
        {"method": "getLensMaskConfig", "params": MASK_PARAMS},
    )
    assert device.writes() == [
        FakeCall("setLedStatus", {"led": {"config": {"enabled": "off"}}})
    ]
    assert (transport.resets, pauses) == (0, [])


async def test_client_identifier() -> None:
    """Test that the identifier is kept by a client and differs between clients."""
    first, second = bench(), bench()

    await first.protocol.async_call("getLedStatus", LED_PARAMS)
    await first.protocol.async_call("getLedStatus", LED_PARAMS)
    await second.protocol.async_call("getLedStatus", LED_PARAMS)

    assert (
        first.transport.sent[0]["terminal_uuid"]
        == first.transport.sent[1]["terminal_uuid"]
        != second.transport.sent[0]["terminal_uuid"]
    )


async def test_empty_query() -> None:
    """Test that a query without request sends nothing."""
    protocol, transport, _, _ = bench()

    assert await protocol.async_query([]) == []
    assert not transport.sent


async def test_camera_call() -> None:
    """Test that one camera method travels in a batch of one."""
    protocol, transport, _, pauses = bench()

    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    assert await protocol.async_call("setLedStatus", {"led": {}}) == {}
    assert plain(transport.sent[0]) == batch(
        {"method": "getLedStatus", "params": LED_PARAMS}
    )

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call("getPresetConfig")

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (-40210, "getPresetConfig")
    # A method the device refuses says nothing against the session.
    assert (len(transport.sent), transport.resets, pauses) == (3, 0, [])


async def test_smart_call() -> None:
    """Test that one SMART method travels alone, parameters only when it has some."""
    protocol, transport, _, pauses = bench(SMART)

    assert await protocol.async_call("get_device_info") == {"model": "D100C"}
    assert await protocol.async_call("get_device_info", {}) == {"model": "D100C"}
    assert await protocol.async_call("set_device_info", {"device_on": True}) == {}
    assert [list(request) for request in transport.sent] == [
        ["method", "request_time_milis", "terminal_uuid"],
        ["method", "request_time_milis", "terminal_uuid"],
        ["method", "request_time_milis", "terminal_uuid", "params"],
    ]
    assert plain(transport.sent[2]) == {
        "method": "set_device_info",
        "params": {"device_on": True},
    }

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call("get_device_usage")

    assert type(raised.value) is TapoKasaDeviceError
    assert raised.value.code == UNKNOWN_METHOD[SMART]
    assert (transport.resets, pauses) == (0, [])


@pytest.mark.parametrize(
    ("dialect", "sizes"), [(SMART, [5, 5, 2]), (CAMERA, [12])], ids=["smart", "camera"]
)
async def test_batch_size(dialect: TapoKasaDialect, sizes: list[int]) -> None:
    """Test that SMART batches are limited and camera batches are not."""
    protocol, transport, _, _ = bench(
        dialect, {f"get_{index}": {"index": index} for index in range(12)}
    )

    outcomes = await protocol.async_query(
        calls(*(f"get_{index}" for index in range(12)))
    )

    assert outcomes == [{"index": index} for index in range(12)]
    assert [len(methods(request)) for request in transport.sent] == sizes


@pytest.mark.parametrize("dialect", [CAMERA, SMART])
async def test_duplicate_methods(dialect: TapoKasaDialect) -> None:
    """Test that a method asked twice is spread over batches and paired right."""
    protocol, transport, device, _ = bench(
        dialect, {"getA": lambda params: {"a": params}, "getB": {"b": 0}}
    )
    device.reverse = True

    outcomes = await protocol.async_query(
        calls(
            ("getA", {"variant": 1}),
            ("getA", {"variant": 2}),
            "getB",
            ("getA", {"variant": 3}),
        )
    )

    assert outcomes == [
        {"a": {"variant": 1}},
        {"a": {"variant": 2}},
        {"b": 0},
        {"a": {"variant": 3}},
    ]
    assert [methods(request) for request in transport.sent] == [
        ["getA", "getB"],
        ["getA"],
        ["getA"],
    ]


async def test_same_request_twice() -> None:
    """Test that one request object given twice gets two outcomes."""
    protocol, transport, _, _ = bench(
        responses={"getSeries": [{"step": 1}, {"step": 2}]}
    )
    (request,) = calls("getSeries")

    assert await protocol.async_query([request, request]) == [{"step": 1}, {"step": 2}]
    assert len(transport.sent) == 2


@pytest.mark.parametrize("dialect", [CAMERA, SMART])
async def test_reordered_answers(dialect: TapoKasaDialect) -> None:
    """Test that outcomes follow the requests whatever order the device uses."""
    protocol, transport, device, _ = bench(
        dialect, {f"get_{index}": {"index": index} for index in range(5)}
    )
    device.reverse = True

    assert await protocol.async_query(
        calls(*(f"get_{index}" for index in range(5)))
    ) == [{"index": index} for index in range(5)]
    assert len(transport.sent) == 1


@pytest.mark.parametrize("fault", ["drop", "unnamed"])
async def test_unanswered_methods_are_sent_alone(fault: str) -> None:
    """Test that methods a batch leaves without a usable answer are sent again."""
    protocol, transport, device, pauses = bench()
    setattr(device, fault, {"getLedStatus", "getPresetConfig"})

    outcomes = await protocol.async_query(
        calls(
            ("getLedStatus", LED_PARAMS),
            ("getLensMaskConfig", MASK_PARAMS),
            "getPresetConfig",
        )
    )

    assert shapes(outcomes) == [
        LED_RESULT,
        MASK_RESULT,
        (TapoKasaDeviceError, -40210, "getPresetConfig"),
    ]
    assert [plain(request) for request in transport.sent[1:]] == [
        {"method": "getLedStatus", "params": LED_PARAMS},
        {"method": "getPresetConfig"},
    ]
    assert all("terminal_uuid" in request for request in transport.sent)
    assert (transport.resets, pauses) == (0, [])


async def test_device_stopping_at_first_failure() -> None:
    """Test that methods after a failing one are sent again when left out."""
    protocol, transport, device, _ = bench()
    device.halt = True

    outcomes = await protocol.async_query(
        calls(
            ("getLedStatus", LED_PARAMS),
            "getPresetConfig",
            ("getLensMaskConfig", MASK_PARAMS),
            ("setLedStatus", {"led": {}}),
        )
    )

    assert shapes(outcomes) == [
        LED_RESULT,
        (TapoKasaDeviceError, -40210, "getPresetConfig"),
        MASK_RESULT,
        {},
    ]
    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        "getLensMaskConfig",
        "setLedStatus",
    ]


async def test_single_method_left_out_of_its_batch() -> None:
    """Test that the only method of a camera query is sent again alone."""
    protocol, transport, device, pauses = bench()
    device.drop = {"getLedStatus"}

    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        "getLedStatus",
    ]

    # The batch proved the session: a code that could mean a lost session
    # only fails the method sent alone after it.
    device.drop = {"getPresetConfig"}
    device.set("getPresetConfig", -40401)

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call("getPresetConfig")

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (-40401, "getPresetConfig")
    assert (len(transport.sent), transport.resets, pauses) == (4, 0, [])


async def test_methods_never_batched() -> None:
    """Test that the methods devices answer without a name travel alone."""
    scan: JsonObject = {"onboarding": {"scan": {}}}
    protocol, transport, _, _ = bench(
        responses=CAMERA_RESPONSES
        | {"scanApList": {"ap_list": []}, "getConnectStatus": {"status": 0}}
    )

    outcomes = await protocol.async_query(
        calls(
            ("scanApList", scan),
            ("getLedStatus", LED_PARAMS),
            "getConnectStatus",
            "connectAp",
        )
    )

    assert shapes(outcomes) == [
        {"ap_list": []},
        LED_RESULT,
        {"status": 0},
        (TapoKasaDeviceError, UNKNOWN_METHOD[CAMERA], "connectAp"),
    ]
    assert [plain(request) for request in transport.sent] == [
        batch({"method": "getLedStatus", "params": LED_PARAMS}),
        {"method": "scanApList", "params": scan},
        {"method": "getConnectStatus"},
        {"method": "connectAp"},
    ]

    transport.sent.clear()

    assert await protocol.async_call("scanApList", scan) == {"ap_list": []}
    assert [plain(request) for request in transport.sent] == [
        {"method": "scanApList", "params": scan}
    ]


async def test_malformed_batch_answers() -> None:
    """Test that unusable parts of a batch answer are ignored, not fatal."""
    protocol, transport, _, _ = bench()
    transport.fail(
        {
            "result": {
                "responses": [
                    None,
                    7,
                    {"method": ["getLedStatus"], "result": {}, "error_code": 0},
                    {"method": "getOther", "result": {}, "error_code": 0},
                    {"method": "getLedStatus", "result": "text", "error_code": 0},
                    {"method": "getLensMaskConfig", "result": MASK_RESULT},
                    {"method": "getA", "error_code": True},
                    {"method": "getB", "error_code": "0"},
                    {"method": "getC"},
                ]
            }
        }
    )

    outcomes = await protocol.async_query(
        calls(
            "getLedStatus",
            "getLensMaskConfig",
            "getA",
            "getB",
            "getC",
            "getPresetConfig",
        )
    )

    assert shapes(outcomes) == [
        {},
        MASK_RESULT,
        (TapoKasaDeviceError, CODE_MISSING, "getA"),
        (TapoKasaDeviceError, CODE_MISSING, "getB"),
        (TapoKasaDeviceError, CODE_MISSING, "getC"),
        (TapoKasaDeviceError, -40210, "getPresetConfig"),
    ]
    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        "getPresetConfig",
    ]


@pytest.mark.parametrize(
    "answer", [{"error_code": 0}, {"result": None}, {"result": {"responses": {}}}]
)
async def test_batch_answer_without_responses(answer: JsonObject) -> None:
    """Test that every method of a batch answered empty is sent again."""
    protocol, transport, _, _ = bench()
    transport.fail(answer)

    assert await protocol.async_query(
        calls(("getLedStatus", LED_PARAMS), ("getLensMaskConfig", MASK_PARAMS))
    ) == [LED_RESULT, MASK_RESULT]
    assert len(transport.sent) == 3


@pytest.mark.parametrize(
    ("dialect", "code"),
    [
        *((CAMERA, code) for code in sorted(RETRYABLE_CODES)),
        *((SMART, code) for code in sorted(SESSION_CODES)),
    ],
)
async def test_lost_session_is_renewed(dialect: TapoKasaDialect, code: int) -> None:
    """Test that a code telling the session is lost gets a new session and a retry.

    The only method of a camera query travels in a batch, at the top of which
    every retryable code counts.
    """
    protocol, transport, device, pauses = bench(dialect)
    transport.fail(code)
    method = "getLedStatus" if dialect is CAMERA else "get_device_info"

    assert await protocol.async_call(method) == device.responses[method]
    assert (len(transport.sent), transport.resets, pauses) == (2, 1, [RETRY_PAUSE])


@pytest.mark.parametrize("code", sorted(RETRYABLE_CODES & UNSUPPORTED_CODES))
async def test_ambiguous_code_of_a_method_sent_alone(code: int) -> None:
    """Test that a code devices also give for an unknown method costs no session."""
    assert code in {-1001, -40210}
    protocol, transport, _, pauses = bench(SMART)
    transport.fail(code)

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call("get_device_info")

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (code, "get_device_info")
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])

    protocol, transport, _, pauses = bench()
    transport.fail(code)
    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_native("do", {"motor": {"stop": "null"}})

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (code, "do")
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])


@pytest.mark.parametrize(
    ("code", "error", "sent", "resets", "pauses_made"),
    [
        (9999, None, 4, 1, [RETRY_PAUSE]),
        (-1501, TapoKasaAuthError, 1, 1, []),
        (-1001, None, 3, 0, []),
    ],
)
async def test_methods_sent_one_by_one_still_tell_a_lost_session(
    code: int,
    error: type[TapoKasaDeviceError] | None,
    sent: int,
    resets: int,
    pauses_made: list[float],
) -> None:
    """Test the first answer of a device that takes its methods one by one.

    No batch proves the session of such a device: a code that can only tell
    a lost session or refused credentials fails the query as a whole, while
    any other code is the outcome of its method.
    """
    protocol, transport, _, pauses = bench(SMART, SMART_RESPONSES | {"get_usage": 0})
    protocol._batch_size = 1
    transport.fail(code)
    query = calls("get_device_info", "get_usage", "get_other")

    if error is None:
        first, *others = shapes(await protocol.async_query(query))
        assert first == (
            {"model": "D100C"}
            if code in SESSION_CODES
            else (TapoKasaDeviceError, code, "get_device_info")
        )
        assert others == [{}, (TapoKasaDeviceError, UNKNOWN_METHOD[SMART], "get_other")]
    else:
        with pytest.raises(error) as raised:
            await protocol.async_query(query)
        assert (raised.value.code, raised.value.method) == (code, "get_device_info")

    assert (len(transport.sent), transport.resets, pauses) == (
        sent,
        resets,
        pauses_made,
    )


async def test_lost_session_never_renewed(caplog: pytest.LogCaptureFixture) -> None:
    """Test that the attempts stop after the retries, without a last pause."""
    protocol, transport, _, pauses = bench()
    transport.fail(*[-40401] * (DEFAULT_RETRIES + 1))

    with (
        caplog.at_level(logging.DEBUG, protocol_module.__name__),
        pytest.raises(TapoKasaRetryableError) as raised,
    ):
        await protocol.async_query(calls("getLedStatus", "getLensMaskConfig"))

    assert (raised.value.code, raised.value.method) == (-40401, "multipleRequest")
    assert len(transport.sent) == transport.resets == DEFAULT_RETRIES + 1 == 4
    assert pauses == [RETRY_PAUSE] * DEFAULT_RETRIES
    assert [record.getMessage() for record in caplog.records] == [
        f"Query not completed by the device, {left} attempts left" for left in (3, 2, 1)
    ]

    # The connection is free again for the next query.
    assert await protocol.async_call("getLedStatus") == LED_RESULT


@pytest.mark.parametrize("code", [-1501, 1111, 1100, 1003, -1005, -40412])
@pytest.mark.parametrize("dialect", [CAMERA, SMART])
async def test_refused_credentials(dialect: TapoKasaDialect, code: int) -> None:
    """Test that a code refusing the credentials ends the query at once."""
    protocol, transport, _, pauses = bench(dialect)
    transport.fail(code)
    method = "getLedStatus" if dialect is CAMERA else "get_device_info"

    with pytest.raises(TapoKasaAuthError) as raised:
        await protocol.async_call(method)

    assert raised.value.code == code
    assert raised.value.method == ("multipleRequest" if dialect is CAMERA else method)
    assert (len(transport.sent), transport.resets, pauses) == (1, 1, [])


async def test_refused_batch() -> None:
    """Test that a batch refused with any other code fails the query at once."""
    protocol, transport, _, pauses = bench()
    transport.fail(1200, -1003)

    for code in (1200, -1003):
        with pytest.raises(TapoKasaDeviceError) as raised:
            await protocol.async_query(calls("getLedStatus", "getLensMaskConfig"))

        assert type(raised.value) is TapoKasaDeviceError
        assert (raised.value.code, raised.value.method) == (code, "multipleRequest")

    assert (len(transport.sent), transport.resets, pauses) == (2, 2, [])


async def test_timeout() -> None:
    """Test that a timeout gets a new session, a pause and another attempt."""
    protocol, transport, _, pauses = bench()
    transport.fail(TapoKasaTimeoutError(), TapoKasaTimeoutError())

    assert await protocol.async_call("getLedStatus") == LED_RESULT
    assert (len(transport.sent), transport.resets) == (3, 2)
    assert pauses == [RETRY_PAUSE, RETRY_PAUSE]

    transport.fail(*(TapoKasaTimeoutError() for _ in range(4)))

    with pytest.raises(TapoKasaTimeoutError):
        await protocol.async_call("getLedStatus")

    assert (len(transport.sent), transport.resets) == (7, 6)
    assert pauses == [RETRY_PAUSE] * 5


async def test_connection_error() -> None:
    """Test that a broken connection is tried again at once on the same session."""
    protocol, transport, _, pauses = bench()
    transport.fail(TapoKasaConnectionError(), TapoKasaConnectionError())

    assert await protocol.async_call("getLedStatus") == LED_RESULT
    assert (len(transport.sent), transport.resets, pauses) == (3, 0, [])

    transport.fail(*(TapoKasaConnectionError() for _ in range(4)))

    with pytest.raises(TapoKasaConnectionError):
        await protocol.async_call("getLedStatus")

    assert (len(transport.sent), transport.resets, pauses) == (7, 0, [])


async def test_session_lost_at_the_transport() -> None:
    """Test that a session the transport reports lost is renewed like any other."""
    protocol, transport, _, pauses = bench()
    transport.fail(TapoKasaRetryableError())

    assert await protocol.async_call("getLedStatus") == LED_RESULT
    assert (len(transport.sent), transport.resets, pauses) == (2, 1, [RETRY_PAUSE])


@pytest.mark.parametrize(
    "error",
    [
        TapoKasaAuthError(),
        TapoKasaLockoutError(seconds=1799, code=-40404),
        TapoKasaDeviceError(code=-40404),
        TapoKasaChildOfflineError(),
    ],
)
async def test_failure_of_the_transport_envelope(error: TapoKasaDeviceError) -> None:
    """Test that the other failures of a transport end the query as they are."""
    protocol, transport, _, pauses = bench()
    transport.fail(error)

    with pytest.raises(type(error)) as raised:
        await protocol.async_query(calls("getLedStatus", "getLensMaskConfig"))

    assert raised.value is error
    assert (len(transport.sent), transport.resets, pauses) == (1, 1, [])


async def test_unusable_answer() -> None:
    """Test that an answer the transport cannot use ends the query at once."""
    protocol, transport, _, pauses = bench()
    transport.fail(TapoKasaResponseError())

    with pytest.raises(TapoKasaResponseError):
        await protocol.async_call("getLedStatus")

    assert (len(transport.sent), transport.resets, pauses) == (1, 1, [])


async def test_foreign_failure() -> None:
    """Test that a failure from outside the client passes through untouched."""
    protocol, transport, _, pauses = bench()
    transport.fail(ValueError("synthetic"))

    with pytest.raises(ValueError, match="synthetic"):
        await protocol.async_call("getLedStatus")

    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])
    assert await protocol.async_call("getLedStatus") == LED_RESULT


async def test_retries_argument() -> None:
    """Test that the caller chooses the number of retries of a query."""
    protocol, transport, _, pauses = bench()
    transport.fail(TapoKasaTimeoutError(), TapoKasaConnectionError(), -40401)

    with pytest.raises(TapoKasaTimeoutError):
        await protocol.async_call("rebootDevice", retries=0)
    with pytest.raises(TapoKasaConnectionError):
        await protocol.async_query(calls("rebootDevice"), retries=0)
    with pytest.raises(TapoKasaRetryableError):
        await protocol.async_native("do", {"system": {"reboot": "null"}}, retries=0)

    assert (len(transport.sent), transport.resets, pauses) == (3, 2, [])

    transport.fail(*[-40401] * 2)

    with pytest.raises(TapoKasaRetryableError):
        await protocol.async_call("getLedStatus", retries=1)

    assert (len(transport.sent), pauses) == (5, [RETRY_PAUSE])


async def test_default_pause_is_patchable() -> None:
    """Test that the pause is a real sleep of a module constant tests can shorten."""
    transport = FakeTransport(FakeDevice(responses=CAMERA_RESPONSES))
    protocol = TapoKasaProtocol(transport, CAMERA)
    transport.fail(-40401)

    assert protocol._pause is asyncio.sleep

    with patch.object(protocol_module, "RETRY_PAUSE", 0):
        assert (
            await asyncio.wait_for(protocol.async_call("getLedStatus"), RETRY_PAUSE / 2)
            == LED_RESULT
        )

    assert len(transport.sent) == 2


@pytest.mark.parametrize(
    "failure", [-1003, {}, {"error_code": None}, TapoKasaTimeoutError()]
)
async def test_smart_batches_given_up(failure: Any) -> None:
    """Test that a SMART device choking on a batch is asked method by method."""
    protocol, transport, _, pauses = bench(SMART)
    transport.fail(failure)
    requests = calls("get_device_info", "get_device_time", "get_pair_list")
    results = [{"model": "D100C"}, {"timestamp": 1797638400}, {"mac_list": []}]

    assert await protocol.async_query(requests) == results
    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        "get_device_info",
        "get_device_time",
        "get_pair_list",
    ]
    assert (transport.resets, pauses) == (1, [RETRY_PAUSE])

    transport.sent.clear()

    assert await protocol.async_query(requests) == results
    assert len(transport.sent) == 3


async def test_smart_batches_kept_when_the_query_fails() -> None:
    """Test that a device silent on everything keeps its batches."""
    protocol, transport, _, _ = bench(SMART)
    transport.fail(*(TapoKasaTimeoutError() for _ in range(4)))
    requests = calls("get_device_info", "get_device_time")

    with pytest.raises(TapoKasaTimeoutError):
        await protocol.async_query(requests)

    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        "get_device_info",
        "get_device_info",
        "get_device_info",
    ]

    transport.sent.clear()

    assert len(await protocol.async_query(requests)) == 2
    assert [request["method"] for request in transport.sent] == ["multipleRequest"]


async def test_camera_batches_never_given_up() -> None:
    """Test that a camera keeps its batches after a timeout."""
    protocol, transport, _, _ = bench()
    transport.fail(TapoKasaTimeoutError())

    assert await protocol.async_query(calls("getLedStatus", "getLensMaskConfig")) == [
        LED_RESULT,
        MASK_RESULT,
    ]
    assert [request["method"] for request in transport.sent] == ["multipleRequest"] * 2


async def test_code_of_a_method_sent_alone_in_a_larger_query() -> None:
    """Test that such a code fails its method only, whatever it could mean."""
    protocol, transport, device, pauses = bench(
        SMART, SMART_RESPONSES | {"get_usage": 9999, "get_energy": -1501}
    )
    device.drop = {"get_usage", "get_energy", "get_other"}

    outcomes = await protocol.async_query(
        calls("get_usage", "get_device_info", "get_energy", "get_other")
    )

    assert shapes(outcomes) == [
        (TapoKasaDeviceError, 9999, "get_usage"),
        {"model": "D100C"},
        (TapoKasaDeviceError, -1501, "get_energy"),
        (TapoKasaDeviceError, UNKNOWN_METHOD[SMART], "get_other"),
    ]
    assert (len(transport.sent), transport.resets, pauses) == (4, 0, [])


async def test_camera_child_query() -> None:
    """Test a query relayed by a camera hub: one relay carrying one batch."""
    (protocol, transport, hub, pauses), child = hub_bench()
    child.reverse = True

    outcomes = await protocol.async_query(
        calls(
            ("getLedStatus", LED_PARAMS),
            "getPresetConfig",
            ("getLensMaskConfig", MASK_PARAMS),
        ),
        child_id=CHILD_ID,
    )

    assert shapes(outcomes) == [
        LED_RESULT,
        (TapoKasaDeviceError, -40210, "getPresetConfig"),
        MASK_RESULT,
    ]
    assert transport.sent == [
        camera_relay(
            batch(
                {"method": "getLedStatus", "params": LED_PARAMS},
                {"method": "getPresetConfig"},
                {"method": "getLensMaskConfig", "params": MASK_PARAMS},
            )
        )
    ]
    assert not hub.calls
    assert (transport.resets, pauses) == (0, [])

    transport.sent.clear()

    assert await protocol.async_call("getLedStatus", LED_PARAMS, child_id=CHILD_ID) == (
        LED_RESULT
    )
    assert transport.sent == [
        camera_relay(batch({"method": "getLedStatus", "params": LED_PARAMS}))
    ]

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call("getPresetConfig", child_id=CHILD_ID)

    assert (raised.value.code, raised.value.method) == (-40210, "getPresetConfig")
    assert (transport.resets, pauses) == (0, [])


async def test_camera_child_unanswered_methods() -> None:
    """Test that methods a child leaves unanswered are relayed again alone."""
    (protocol, transport, _, _), child = hub_bench()
    child.drop = {"getLedStatus", "getPresetConfig"}

    outcomes = await protocol.async_query(
        calls(
            ("getLedStatus", LED_PARAMS),
            ("getLensMaskConfig", MASK_PARAMS),
            "getPresetConfig",
        ),
        child_id=CHILD_ID,
    )

    assert shapes(outcomes) == [
        LED_RESULT,
        MASK_RESULT,
        (TapoKasaDeviceError, -40210, "getPresetConfig"),
    ]
    assert transport.sent[1:] == [
        camera_relay({"method": "getLedStatus", "params": LED_PARAMS}),
        camera_relay({"method": "getPresetConfig", "params": None}),
    ]


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        ({"controlChild": -40404}, -40404),
        ({"controlChild": -40401}, -40401),
        ({"multipleRequest": 1200}, 1200),
        ({}, BAD_REQUEST[CAMERA]),
    ],
    ids=["relay refused", "relay refused, ambiguous code", "batch refused", "no child"],
)
async def test_camera_relay_failure(setup: dict[str, int], code: int) -> None:
    """Test that a failure of the relay fails every method, not the query."""
    (protocol, transport, hub, pauses), child = hub_bench()
    hub.responses.update(setup)
    if not setup:
        hub.children.clear()

    outcomes = await protocol.async_query(
        calls("getLedStatus", "getLensMaskConfig"), child_id=CHILD_ID
    )

    assert shapes(outcomes) == [
        (TapoKasaDeviceError, code, "getLedStatus"),
        (TapoKasaDeviceError, code, "getLensMaskConfig"),
    ]
    assert not child.wire
    # The session of the hub is not in question and nothing is sent again.
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])


@pytest.mark.parametrize(
    "answer",
    [
        {"error_code": 0},
        {"result": {"responses": []}, "error_code": 0},
        {"result": {"responses": [{"method": "controlChild", "error_code": 0}]}},
        {
            "result": {
                "responses": [
                    {"method": "controlChild", "result": {"response_data": "text"}}
                ]
            }
        },
        {
            "result": {
                "responses": [
                    {
                        "method": "controlChild",
                        "result": {"response_data": {}},
                        "error_code": 0,
                    }
                ]
            }
        },
    ],
)
async def test_camera_relay_without_child_answer(answer: JsonObject) -> None:
    """Test that a relay answered without the answer of the child is a failure."""
    (protocol, transport, _, _), _ = hub_bench()
    transport.fail(answer, answer)

    outcomes = await protocol.async_query(
        calls("getLedStatus", "getLensMaskConfig"), child_id=CHILD_ID
    )

    assert shapes(outcomes) == [
        (TapoKasaDeviceError, CODE_MISSING, "getLedStatus"),
        (TapoKasaDeviceError, CODE_MISSING, "getLensMaskConfig"),
    ]

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_native("set", {"OSD": {}}, child_id=CHILD_ID)

    assert (raised.value.code, raised.value.method) == (CODE_MISSING, "set")
    assert (len(transport.sent), transport.resets) == (2, 0)


async def test_camera_child_refusing_a_batch() -> None:
    """Test the code a child puts on a whole batch: every method fails with it."""
    (protocol, transport, _, pauses), child = hub_bench()
    child.set("multipleRequest", [-40401, 0])

    outcomes = await protocol.async_query(
        calls("getLedStatus", "getLensMaskConfig"), child_id=CHILD_ID
    )

    assert shapes(outcomes) == [
        (TapoKasaDeviceError, -40401, "getLedStatus"),
        (TapoKasaDeviceError, -40401, "getLensMaskConfig"),
    ]
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])

    # The code is ignored when the batch brings answers all the same.
    transport.fail(
        {
            "result": {
                "responses": [
                    {
                        "method": "controlChild",
                        "result": {
                            "response_data": {
                                "result": {
                                    "responses": [
                                        {"method": "getLedStatus", "result": LED_RESULT}
                                    ]
                                },
                                "error_code": -1,
                            }
                        },
                        "error_code": 0,
                    }
                ]
            },
            "error_code": 0,
        }
    )

    assert await protocol.async_query(
        calls("getLedStatus", "getLensMaskConfig"), child_id=CHILD_ID
    ) == [LED_RESULT, MASK_RESULT]


async def test_camera_hub_session_lost_during_a_relay() -> None:
    """Test that the hub losing its session repeats the relayed query."""
    (protocol, transport, _, pauses), _ = hub_bench()
    transport.fail(-40401)

    assert await protocol.async_call("getLedStatus", child_id=CHILD_ID) == LED_RESULT
    assert (len(transport.sent), transport.resets, pauses) == (2, 1, [RETRY_PAUSE])

    transport.fail(-40412)

    with pytest.raises(TapoKasaAuthError) as raised:
        await protocol.async_call("getLedStatus", child_id=CHILD_ID)

    assert (raised.value.code, raised.value.method) == (-40412, "multipleRequest")


async def test_smart_child_query() -> None:
    """Test queries relayed by a SMART hub, alone and in a batch."""
    (protocol, transport, hub, pauses), child = hub_bench(SMART)

    assert await protocol.async_call("get_device_info", child_id=CHILD_ID) == {
        "model": "D100C"
    }
    assert list(transport.sent[0]) == [
        "method",
        "request_time_milis",
        "terminal_uuid",
        "params",
    ]
    assert plain(transport.sent[0]) == smart_relay(
        {"method": "get_device_info", "params": None}
    )

    child.reverse = True
    outcomes = await protocol.async_query(
        calls(
            "get_device_info",
            "get_device_usage",
            ("set_device_info", {"device_on": True}),
        ),
        child_id=CHILD_ID,
    )

    assert shapes(outcomes) == [
        {"model": "D100C"},
        (TapoKasaDeviceError, UNKNOWN_METHOD[SMART], "get_device_usage"),
        {},
    ]
    assert plain(transport.sent[1]) == smart_relay(
        batch(
            {"method": "get_device_info"},
            {"method": "get_device_usage"},
            {"method": "set_device_info", "params": {"device_on": True}},
        )
    )
    assert not hub.calls

    # A code of the child that would mean a lost session at the top of an
    # answer of the hub only fails the method.
    child.set("get_device_info", 9999)

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call("get_device_info", child_id=CHILD_ID)

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (9999, "get_device_info")
    assert (len(transport.sent), transport.resets, pauses) == (3, 0, [])


async def test_smart_relay_failures() -> None:
    """Test the codes a SMART hub puts on the relay itself."""
    (protocol, transport, hub, pauses), child = hub_bench(SMART)
    hub.set("control_child", [-1301, 9999, 0])

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call("get_device_info", child_id=CHILD_ID)

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (-1301, "get_device_info")
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])

    assert await protocol.async_call("get_device_info", child_id=CHILD_ID) == {
        "model": "D100C"
    }
    assert (len(transport.sent), transport.resets, pauses) == (3, 1, [RETRY_PAUSE])

    transport.fail({"result": {}, "error_code": 0})

    assert shapes(
        await protocol.async_query(
            calls("get_device_info", "get_device_time"), child_id=CHILD_ID
        )
    ) == [
        (TapoKasaDeviceError, CODE_MISSING, "get_device_info"),
        (TapoKasaDeviceError, CODE_MISSING, "get_device_time"),
    ]
    assert len(child.wire) == 1


async def test_smart_relayed_batch_timeout_keeps_batches() -> None:
    """Test that a child silent on a batch does not change how the hub is asked."""
    (protocol, transport, hub, _), _ = hub_bench(SMART)
    hub.responses.update(SMART_RESPONSES)
    transport.fail(TapoKasaTimeoutError())
    requests = calls("get_device_info", "get_device_time")

    assert len(await protocol.async_query(requests, child_id=CHILD_ID)) == 2
    assert len(await protocol.async_query(requests)) == 2
    assert [
        plain(request)["params"].get("requestData", request)["method"]
        for request in transport.sent
    ] == ["multipleRequest"] * 3


async def test_native_requests() -> None:
    """Test the get, set and do requests of the camera dialect."""
    protocol, transport, device, pauses = bench(
        responses={
            "get": {"function": {"module_spec": {"ptz": "1"}}},
            "set": 0,
            "do": {"time_left": 3},
        }
    )

    assert await protocol.async_native(
        "get", {"function": {"name": ["module_spec"]}}
    ) == {"function": {"module_spec": {"ptz": "1"}}}
    assert (
        await protocol.async_native("set", {"OSD": {"date": {"enabled": "on"}}}) == {}
    )
    assert await protocol.async_native("do", {"motor": {"stop": "null"}}) == {
        "time_left": 3
    }
    assert transport.sent == [
        {"method": "get", "function": {"name": ["module_spec"]}},
        {"method": "set", "OSD": {"date": {"enabled": "on"}}},
        {"method": "do", "motor": {"stop": "null"}},
    ]

    payloads: list[JsonObject] = [{"cet": {}}, {"function": {}, "cet": {}}]
    for payload in payloads:
        with pytest.raises(TapoKasaDeviceError) as raised:
            await protocol.async_native("get", payload)

        assert type(raised.value) is TapoKasaDeviceError
        assert (raised.value.code, raised.value.method) == (CODE_NOT_QUERIED, "get")

    device.set("do", -64303)

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_native("do", {"motor": {"move": {}}})

    assert (raised.value.code, raised.value.method) == (-64303, "do")
    assert (transport.resets, pauses) == (0, [])


async def test_native_answer_without_code() -> None:
    """Test that a native answer may leave its error code out."""
    protocol, transport, _, _ = bench()
    transport.fail({}, {"function": {}}, {"error_code": "text"})

    assert await protocol.async_native("set", {"OSD": {}}) == {}

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_native("get", {"function": {}})

    assert raised.value.code == CODE_NOT_QUERIED

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_native("set", {"OSD": {}})

    assert raised.value.code == CODE_MISSING


async def test_native_session_codes() -> None:
    """Test that a native request renews a lost session and reports a refusal."""
    protocol, transport, _, pauses = bench(responses={"set": 0})
    transport.fail(-40401)

    assert await protocol.async_native("set", {"OSD": {}}) == {}
    assert (len(transport.sent), transport.resets, pauses) == (2, 1, [RETRY_PAUSE])

    transport.fail(-40412)

    with pytest.raises(TapoKasaAuthError) as raised:
        await protocol.async_native("set", {"OSD": {}})

    assert (raised.value.code, raised.value.method) == (-40412, "set")


async def test_native_requests_of_a_child() -> None:
    """Test that native requests are relayed as they are."""
    (protocol, transport, _, pauses), child = hub_bench()
    child.responses.update({"do": 0, "set": -40401})

    assert (
        await protocol.async_native(
            "do",
            {"msg_alarm": {"manual_msg_alarm": {"action": "start"}}},
            child_id=CHILD_ID,
        )
        == {}
    )
    assert transport.sent == [
        camera_relay(
            {"method": "do", "msg_alarm": {"manual_msg_alarm": {"action": "start"}}}
        )
    ]

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_native("set", {"OSD": {}}, child_id=CHILD_ID)

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (-40401, "set")
    assert (transport.resets, pauses) == (0, [])


@pytest.mark.parametrize(
    ("dialect", "method", "params", "pages"),
    [
        (
            CAMERA,
            "getChildDeviceList",
            {"childControl": {"start_index": 0}},
            [
                {"childControl": {"start_index": 0}},
                {"childControl": {"start_index": 10}},
            ],
        ),
        (
            CAMERA,
            "getChildDeviceList",
            {"childControl": {"category": "camera"}, "other": 1},
            [
                {"childControl": {"category": "camera", "start_index": 0}, "other": 1},
                {"childControl": {"category": "camera", "start_index": 10}, "other": 1},
            ],
        ),
        (
            SMART,
            "get_child_device_list",
            {},
            [{"start_index": 0}, {"start_index": 10}],
        ),
        (
            SMART,
            "get_schedule_rules",
            {"schedule_mode": "normal"},
            [
                {"schedule_mode": "normal", "start_index": 0},
                {"schedule_mode": "normal", "start_index": 10},
            ],
        ),
    ],
)
async def test_list(
    dialect: TapoKasaDialect, method: str, params: JsonObject, pages: list[JsonObject]
) -> None:
    """Test that a list is read page after page until its total is reached."""
    protocol, transport, device, _ = bench(
        dialect,
        {method: {"child_device_list": CHILDREN, "start_index": 0}},
        page_size=10,
    )

    assert await protocol.async_list(method, params, "child_device_list") == CHILDREN
    assert device.calls == [FakeCall(method, page) for page in pages]
    assert len(transport.sent) == 2

    device.page_size = None
    transport.sent.clear()

    assert await protocol.async_list(method, params, "child_device_list") == CHILDREN
    assert len(transport.sent) == 1


async def test_list_of_a_child() -> None:
    """Test that the pages of a list of a child go through the relay."""
    (protocol, transport, _, _), child = hub_bench()
    child.set("getPresetList", {"presets": CHILDREN, "start_index": 0})
    child.page_size = 5

    assert (
        await protocol.async_list(
            "getPresetList", {"preset": {}}, "presets", child_id=CHILD_ID
        )
        == CHILDREN
    )
    assert transport.sent == [
        camera_relay(
            batch(
                {
                    "method": "getPresetList",
                    "params": {"preset": {"start_index": start}},
                }
            )
        )
        for start in (0, 5, 10)
    ]


async def test_list_never_completed(caplog: pytest.LogCaptureFixture) -> None:
    """Test the guards against a device that never serves what it announces."""
    protocol, transport, device, _ = bench(
        responses={
            "getChildDeviceList": {
                "child_device_list": CHILDREN,
                "start_index": 0,
                "sum": 20,
            }
        },
        page_size=10,
    )
    params = {"childControl": {"start_index": 0}}

    assert (
        await protocol.async_list("getChildDeviceList", params, "child_device_list")
        == CHILDREN
    )
    assert len(transport.sent) == 3

    device.set(
        "getChildDeviceList",
        lambda params: {"child_device_list": CHILDREN[:1], "sum": 20},
    )
    transport.sent.clear()

    with (
        patch.object(protocol_module, "_MAX_PAGES", 4),
        caplog.at_level(logging.DEBUG, protocol_module.__name__),
    ):
        assert (
            await protocol.async_list("getChildDeviceList", params, "child_device_list")
            == CHILDREN[:1] * 4
        )

    assert len(transport.sent) == 4
    assert caplog.messages == [
        "List of getChildDeviceList left incomplete by the device"
    ]


async def test_list_of_a_device_that_ignores_the_index(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a page served again instead of the next one ends the list."""
    protocol, transport, _, _ = bench()
    transport.fail(
        *[
            {
                "result": {
                    "responses": [
                        {
                            "method": "getChildDeviceList",
                            "result": {
                                "child_device_list": CHILDREN[:2],
                                "start_index": 0,
                                "sum": len(CHILDREN),
                            },
                            "error_code": 0,
                        }
                    ]
                },
                "error_code": 0,
            }
        ]
        * 2
    )

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        assert (
            await protocol.async_list(
                "getChildDeviceList",
                {"childControl": {"start_index": 0}},
                "child_device_list",
            )
            == CHILDREN[:2]
        )

    assert len(transport.sent) == 2
    assert caplog.messages == [
        "List of getChildDeviceList left incomplete by the device"
    ]


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ({"child_device_list": CHILDREN[:3]}, CHILDREN[:3]),
        ({"child_device_list": CHILDREN[:3], "sum": "many"}, CHILDREN[:3]),
        ({"child_device_list": [*CHILDREN[:2], "text", 5], "sum": 2}, CHILDREN[:2]),
        ({"child_device_list": "text", "sum": 4}, []),
        ({"sum": 4}, []),
    ],
)
async def test_list_of_unexpected_shape(
    result: JsonObject, expected: list[JsonObject]
) -> None:
    """Test that a result which is not a proper page ends the list quietly."""
    protocol, transport, _, _ = bench(responses={"getChildDeviceList": result})

    assert (
        await protocol.async_list(
            "getChildDeviceList", {"childControl": {}}, "child_device_list"
        )
        == expected
    )
    assert len(transport.sent) <= 2


async def test_list_failures() -> None:
    """Test a list refused by the device and a list interrupted between pages."""
    protocol, transport, device, pauses = bench(
        responses={
            "getChildDeviceList": {"child_device_list": CHILDREN, "start_index": 0}
        },
        page_size=10,
    )
    params = {"childControl": {"start_index": 0}}
    transport.fail(None, TapoKasaTimeoutError())

    assert (
        await protocol.async_list("getChildDeviceList", params, "child_device_list")
        == CHILDREN
    )
    # The list is read again from its first page on the new session.
    assert [call.params["childControl"]["start_index"] for call in device.calls] == [
        0,
        0,
        10,
    ]
    assert (transport.resets, pauses) == (1, [RETRY_PAUSE])

    device.set(
        "getChildDeviceList",
        [{"child_device_list": CHILDREN[:10], "start_index": 0, "sum": 14}, -40210],
    )

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_list("getChildDeviceList", params, "child_device_list")

    assert (raised.value.code, raised.value.method) == (-40210, "getChildDeviceList")
    assert (transport.resets, pauses) == (1, [RETRY_PAUSE])


def tags(transport: FakeTransport) -> list[str]:
    """Return the query each request sent belongs to, told by its method names."""
    return [
        next(
            item["method"]
            for item in (
                request.get("params", {}).get("requests", [request])
                if request["method"] == "multipleRequest"
                else [request]
            )
        )[:4]
        for request in transport.sent
    ]


async def run_concurrently(protocol: TapoKasaProtocol) -> None:
    """Start four logical queries at once, each taking several requests."""
    await asyncio.gather(
        protocol.async_query(calls("getA1", "getA2", "getA3")),
        protocol.async_list("getBList", {"list": {}}, "items"),
        protocol.async_query(calls("getC1", "getC2"), child_id=CHILD_ID),
        protocol.async_native("do", {"motor": {"stop": "null"}}),
    )


async def test_queries_do_not_interleave() -> None:
    """Test that a logical query runs to its end before the next one starts."""
    child = FakeDevice(responses={"getC1": {}, "getC2": {}})
    child.drop = {"getC1", "getC2"}
    protocol, transport, device, _ = bench(
        responses={
            "getA1": {},
            "getA2": {},
            "getA3": {},
            "getBList": {"items": CHILDREN, "start_index": 0},
            "do": {},
        },
        children={CHILD_ID: child},
        page_size=5,
    )
    device.drop = {"getA1", "getA2", "getA3"}

    await run_concurrently(protocol)

    assert tags(transport) == [*["getA"] * 4, *["getB"] * 3, *["cont"] * 3, "do"]

    # Without the lock the same queries do mix, which shows that the fake
    # transport lets them.
    transport.sent.clear()
    with patch.object(protocol, "_lock", nullcontext()):
        await run_concurrently(protocol)

    assert sorted(tags(transport)) == sorted(
        [*["getA"] * 4, *["getB"] * 3, *["cont"] * 3, "do"]
    )
    assert tags(transport)[:4] == ["getA", "getB", "cont", "do"]


async def test_query_waits_for_the_pause_of_another() -> None:
    """Test that the pause between two attempts keeps the connection reserved."""
    device = FakeDevice(responses=CAMERA_RESPONSES)
    transport = FakeTransport(device)
    release = asyncio.Event()
    protocol = TapoKasaProtocol(transport, CAMERA, pause=lambda _: release.wait())
    transport.fail(-40401)

    first = asyncio.create_task(protocol.async_call("getLedStatus", LED_PARAMS))
    second = asyncio.create_task(protocol.async_call("getLensMaskConfig", MASK_PARAMS))
    for _ in range(5):
        await asyncio.sleep(0)

    assert len(transport.sent) == 1
    assert not first.done()
    assert not second.done()

    release.set()

    assert await first == LED_RESULT
    assert await second == MASK_RESULT
    assert [methods(request) for request in transport.sent] == [
        ["getLedStatus"],
        ["getLedStatus"],
        ["getLensMaskConfig"],
    ]


async def test_reset_and_close() -> None:
    """Test that the layer hands reset and close to its transport."""
    protocol, transport, _, _ = bench()

    assert protocol.transport is transport

    protocol.reset()

    assert (transport.resets, transport.closes) == (1, 0)

    await protocol.async_close()

    assert (transport.resets, transport.closes) == (2, 1)
