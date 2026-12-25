"""Tests for the request layer of the Tapo / Kasa client.

The real layer always runs, on the clear-text transport and the fake device.
Faults are injected at the transport, one per request, or set up on the fake
device; the gate is driven by tasks that hold it until released, so that no
test waits for real time to pass. The properties of the parsers run under
Hypothesis, each example of a query on an event loop of its own. A state
machine plays random histories of the queries sharing one connection against
a model of the rules the layer documents, on an event loop of its own whose
clock moves only when the machine moves it.
"""

import asyncio
from collections import deque
from collections.abc import Sequence
from contextlib import nullcontext
from dataclasses import astuple, dataclass, replace
from enum import StrEnum
from functools import partial
from itertools import count
from json import dumps
import logging
import re
from typing import Any, Final, NamedTuple, override
from unittest.mock import patch

from custom_components.tapo_kasa.client import (
    protocol as protocol_module,
    transport as transport_module,
)
from custom_components.tapo_kasa.client.const import (
    AUTH_CODES,
    CODE_MISSING,
    CODE_NOT_QUERIED,
    CODE_PROTOCOL_FORMAT,
    CONNECTION_PAUSE,
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT,
    LOCKOUT_CODES,
    LOCKOUT_DELAY,
    MAX_CHILDREN,
    RATE_CODES,
    RETRY_PAUSE,
    RETRYABLE_CODES,
    SESSION_CODES,
    SLOW_READ_TIMEOUT,
    UNSUPPORTED_CODES,
)
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaChildFailureError,
    TapoKasaChildOfflineError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaDroppedError,
    TapoKasaError,
    TapoKasaInvalidParamsError,
    TapoKasaLockoutError,
    TapoKasaMethodError,
    TapoKasaRateError,
    TapoKasaRefusedError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaTimeoutError,
)
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaChildList,
    TapoKasaDialect,
    TapoKasaPriority,
    TapoKasaRequest,
)
from custom_components.tapo_kasa.client.protocol import TapoKasaGate, TapoKasaProtocol
from custom_components.tapo_kasa.client.transport import suspend, suspension
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given, settings, strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)
import pytest

from .conftest import logged, logged_messages
from .fake_device import (
    BAD_REQUEST,
    CHILD_LIST,
    UNKNOWN_METHOD,
    FakeCall,
    FakeDevice,
    FakeFailure,
    FakeResponse,
    FakeTransport,
)
from .strategies import DECODED_VALUES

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
# Pauses, in seconds, before the connections a device refused are opened again.
REFUSED_PAUSES: Final = (1.0, 2.0, 4.0)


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
    """Test a camera query: one stamped batch, one outcome per request.

    The write the query holds succeeds without any data, as a write may.
    """
    protocol, transport, device, pauses = bench()

    outcomes = await protocol.async_query(
        calls(
            ("getLedStatus", LED_PARAMS),
            ("getPresetConfig", {"preset": {"name": ["preset"]}}),
            ("setLedStatus", {"led": {"config": {"enabled": "off"}}}),
            ("getNothing", {}),
            ("getLensMaskConfig", MASK_PARAMS),
        ),
        write=True,
    )

    assert shapes(outcomes) == [
        LED_RESULT,
        (TapoKasaInvalidParamsError, -40210, "getPresetConfig"),
        {},
        (TapoKasaMethodError, UNKNOWN_METHOD[CAMERA], "getNothing"),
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
    assert await protocol.async_call("setLedStatus", {"led": {}}, write=True) == {}
    assert plain(transport.sent[0]) == batch(
        {"method": "getLedStatus", "params": LED_PARAMS}
    )

    with pytest.raises(TapoKasaInvalidParamsError) as raised:
        await protocol.async_call("getPresetConfig")

    assert (raised.value.code, raised.value.method) == (-40210, "getPresetConfig")
    # A method the device refuses says nothing against the session.
    assert (len(transport.sent), transport.resets, pauses) == (3, 0, [])


async def test_smart_call() -> None:
    """Test that one SMART method travels alone, parameters only when it has some."""
    protocol, transport, _, pauses = bench(SMART)

    assert await protocol.async_call("get_device_info") == {"model": "D100C"}
    assert await protocol.async_call("get_device_info", {}) == {"model": "D100C"}
    assert (
        await protocol.async_call("set_device_info", {"device_on": True}, write=True)
        == {}
    )
    assert [list(request) for request in transport.sent] == [
        ["method", "request_time_milis", "terminal_uuid"],
        ["method", "request_time_milis", "terminal_uuid"],
        ["method", "request_time_milis", "terminal_uuid", "params"],
    ]
    assert plain(transport.sent[2]) == {
        "method": "set_device_info",
        "params": {"device_on": True},
    }

    with pytest.raises(TapoKasaMethodError) as raised:
        await protocol.async_call("get_device_usage")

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
        (TapoKasaInvalidParamsError, -40210, "getPresetConfig"),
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
        )
    )

    assert shapes(outcomes) == [
        LED_RESULT,
        (TapoKasaInvalidParamsError, -40210, "getPresetConfig"),
        MASK_RESULT,
    ]
    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        "getLensMaskConfig",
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


@pytest.mark.parametrize("fault", ["drop", "unnamed"])
async def test_write_left_out_of_its_batch(fault: str) -> None:
    """Test that a write a batch leaves without an answer is not sent again.

    The device took the batch, so it may have run the write: the write fails
    as left unanswered rather than reach the device a second time.
    """
    protocol, transport, device, pauses = bench()
    setattr(device, fault, {"setLedStatus"})

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call(
            "setLedStatus", {"led": {}}, priority=TapoKasaPriority.WRITE
        )

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (
        CODE_NOT_QUERIED,
        "setLedStatus",
    )
    assert [request["method"] for request in transport.sent] == ["multipleRequest"]
    assert (transport.resets, pauses) == (0, [])


async def test_write_of_a_batch_failed_as_a_whole() -> None:
    """Test that a write whose batch the device failed to run is sent alone once."""
    protocol, transport, _, pauses = bench()
    transport.fail(1200)

    assert (
        await protocol.async_call(
            "setLedStatus", {"led": {}}, priority=TapoKasaPriority.WRITE
        )
        == {}
    )
    assert [plain(request)["method"] for request in transport.sent] == [
        "multipleRequest",
        "setLedStatus",
    ]
    assert (transport.resets, pauses) == (0, [])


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
        (TapoKasaMethodError, UNKNOWN_METHOD[CAMERA], "connectAp"),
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
    """Test that the parts of a batch answer that answer no method are ignored.

    A method answered without a result object has nothing to show, and a
    method left unanswered is sent again alone.
    """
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
                    {
                        "method": "getLensMaskConfig",
                        "result": MASK_RESULT,
                        "err_code": 0,
                    },
                ]
            }
        }
    )

    outcomes = await protocol.async_query(
        calls("getLedStatus", "getLensMaskConfig", "getPresetConfig")
    )

    assert shapes(outcomes) == [
        (TapoKasaDeviceError, CODE_NOT_QUERIED, "getLedStatus"),
        MASK_RESULT,
        (TapoKasaInvalidParamsError, -40210, "getPresetConfig"),
    ]
    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        "getPresetConfig",
    ]


@pytest.mark.parametrize(
    "element",
    [
        {"method": "getLedStatus", "result": LED_RESULT},
        {"method": "getLedStatus", "error_code": True},
        {"method": "getLedStatus", "error_code": "0"},
        {"method": "getLedStatus", "error_code": None, "err_code": 0},
    ],
    ids=["without code", "boolean code", "text code", "null code"],
)
async def test_batch_answer_without_code(element: JsonObject) -> None:
    """Test that a batch answer whose element carries no integer code fails the query.

    The device answered the method, but nothing tells whether it ran it: the
    query fails as unreadable, on a forgotten session, and nothing is sent
    again.
    """
    protocol, transport, _, pauses = bench()
    transport.fail({"result": {"responses": [element]}, "error_code": 0})

    with pytest.raises(TapoKasaResponseError):
        await protocol.async_call("getLedStatus", LED_PARAMS)

    assert (len(transport.sent), transport.resets, pauses) == (1, 1, [])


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
    error = TapoKasaInvalidParamsError if code == -40210 else TapoKasaDeviceError
    protocol, transport, _, pauses = bench(SMART)
    transport.fail(code)

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call("get_device_info")

    assert type(raised.value) is error
    assert (raised.value.code, raised.value.method) == (code, "get_device_info")
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])

    protocol, transport, _, pauses = bench()
    transport.fail(code)
    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_native("do", {"motor": {"stop": "null"}})

    assert type(raised.value) is error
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
    protocol, transport, _, pauses = bench(SMART, SMART_RESPONSES | {"get_usage": {}})
    protocol._batching.refused()
    transport.fail(code)
    query = calls("get_device_info", "get_usage", "get_other")

    if error is None:
        first, *others = shapes(await protocol.async_query(query))
        assert first == (
            {"model": "D100C"}
            if code in SESSION_CODES
            else (TapoKasaDeviceError, code, "get_device_info")
        )
        assert others == [{}, (TapoKasaMethodError, UNKNOWN_METHOD[SMART], "get_other")]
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
    """Test that a read is repeated once, without a last pause."""
    protocol, transport, _, pauses = bench()
    transport.fail(*[-40401] * (DEFAULT_RETRIES + 1))

    with (
        caplog.at_level(logging.DEBUG, protocol_module.__name__),
        pytest.raises(TapoKasaRetryableError) as raised,
    ):
        await protocol.async_query(calls("getLedStatus", "getLensMaskConfig"))

    assert (raised.value.code, raised.value.method) == (-40401, "multipleRequest")
    assert len(transport.sent) == transport.resets == DEFAULT_RETRIES + 1 == 2
    assert pauses == [RETRY_PAUSE] * DEFAULT_RETRIES
    assert logged_messages(caplog) == [
        "Query not completed by the device, 1 attempts left"
    ]

    # The connection is free again for the next query.
    assert await protocol.async_call("getLedStatus") == LED_RESULT


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (-40401, TapoKasaRetryableError),
        (TapoKasaRetryableError(), TapoKasaRetryableError),
        (TapoKasaTimeoutError(), TapoKasaTimeoutError),
    ],
    ids=["code", "transport", "timeout"],
)
async def test_lost_sessions_cost_one_session_per_query(
    failure: object, error: type[Exception]
) -> None:
    """Test that sessions lost over and over cost one new session per query at most.

    A session opened to repeat a read that is lost again is not opened anew,
    by this query or the next ones, until a query succeeds: each failing
    query then costs the session the transport opens for its single attempt.
    """
    protocol, transport, _, pauses = bench()
    transport.fail(failure, failure)

    with pytest.raises(error):
        await protocol.async_call("getLedStatus")

    assert (len(transport.sent), transport.resets, pauses) == (2, 2, [RETRY_PAUSE])

    for poll in range(1, 4):
        transport.fail(failure)
        with pytest.raises(error):
            await protocol.async_call("getLedStatus")
        assert (len(transport.sent), transport.resets, pauses) == (
            2 + poll,
            2 + poll,
            [RETRY_PAUSE],
        )

    # A query that succeeds lets the next lost session be replaced again.
    assert await protocol.async_call("getLedStatus") == LED_RESULT
    transport.fail(failure)
    assert await protocol.async_call("getLedStatus") == LED_RESULT
    assert (len(transport.sent), transport.resets, pauses) == (
        8,
        6,
        [RETRY_PAUSE] * 2,
    )


@pytest.mark.parametrize("code", [-1501, 1111, 1100, 1003, -1005, -40412])
@pytest.mark.parametrize("dialect", [CAMERA, SMART])
async def test_refused_credentials(dialect: TapoKasaDialect, code: int) -> None:
    """Test that a code refusing the credentials ends the query at once.

    The refusal reaches the transport, which then lets no login out.
    """
    protocol, transport, _, pauses = bench(dialect)
    transport.fail(code)
    method = "getLedStatus" if dialect is CAMERA else "get_device_info"

    with pytest.raises(TapoKasaAuthError) as raised:
        await protocol.async_call(method)

    assert raised.value.code == code
    assert raised.value.method == ("multipleRequest" if dialect is CAMERA else method)
    assert (len(transport.sent), transport.resets, pauses) == (1, 1, [])
    assert transport._refusal is raised.value


@pytest.mark.parametrize(
    ("answer", "seconds"),
    [
        ({"error_code": -40404, "data": {"sec_left": 120}}, 120),
        ({"error_code": -2101, "error_info": {"lockedMinute": 2}}, 120),
        ({"error_code": -40404}, LOCKOUT_DELAY),
    ],
    ids=["seconds", "minutes", "untold"],
)
@pytest.mark.parametrize("native", [False, True], ids=["method", "native"])
@pytest.mark.parametrize("dialect", [CAMERA, SMART])
async def test_suspended_logins(
    dialect: TapoKasaDialect,
    native: bool,
    answer: JsonObject,
    seconds: int,
) -> None:
    """Test an answer telling that the device suspended its logins.

    The query ends at once with the lockout, which the transport remembers
    for the device while it lasts, and no credential is put in question.
    The lockout raised tells the seconds the transport remembers, the delay
    the client assumes when the answer tells none.
    """
    protocol, transport, _, pauses = bench(dialect)
    transport.fail(answer)
    method = "getLedStatus" if dialect is CAMERA else "get_device_info"

    with (
        patch.object(transport_module, "monotonic", return_value=500.0),
        pytest.raises(TapoKasaLockoutError) as raised,
    ):
        await (
            protocol.async_native("do", {"motor": {"stop": "null"}})
            if native
            else protocol.async_call(method)
        )

    assert (raised.value.seconds, raised.value.code) == (seconds, answer["error_code"])
    assert raised.value.method == (
        "do" if native else "multipleRequest" if dialect is CAMERA else method
    )
    assert (len(transport.sent), transport.resets, pauses) == (1, 1, [])
    assert transport._refusal is None
    with patch.object(transport_module, "monotonic", return_value=500.0):
        lockout = suspension(transport._session, transport._origin)
    assert lockout is not None
    assert lockout.seconds == seconds


@pytest.mark.parametrize("dialect", [CAMERA, SMART])
async def test_suspension_of_unknown_length_during_another(
    dialect: TapoKasaDialect,
) -> None:
    """Test an answer telling a suspension without a duration while one is remembered.

    The request was on its way when another login of the device was told a
    lockout of five minutes, 20 seconds before the answer. The query ends
    with the lockout of the suspension remembered, its seconds left and its
    code, on the method of the request and raised from the lockout the
    answer tells, and the suspension stays as it is.
    """
    protocol, transport, _, pauses = bench(dialect)
    transport.fail({"error_code": -40404})
    method = "getLedStatus" if dialect is CAMERA else "get_device_info"

    with patch.object(transport_module, "monotonic", return_value=500.0) as clock:
        suspend(
            transport._session,
            transport._origin,
            TapoKasaLockoutError(seconds=300, code=-2101),
        )
        clock.return_value += 20
        with pytest.raises(TapoKasaLockoutError) as raised:
            await protocol.async_call(method)
        remembered = suspension(transport._session, transport._origin)

    assert (raised.value.seconds, raised.value.code, raised.value.method) == (
        280,
        -2101,
        "multipleRequest" if dialect is CAMERA else method,
    )
    assert isinstance(cause := raised.value.__cause__, TapoKasaLockoutError)
    assert (cause.seconds, cause.code) == (0, -40404)
    assert remembered is not None
    assert (remembered.seconds, remembered.code) == (280, -2101)
    assert (len(transport.sent), transport.resets, pauses) == (1, 1, [])
    assert transport._refusal is None


@pytest.mark.parametrize("dialect", [CAMERA, SMART])
async def test_batch_failed_as_a_whole(dialect: TapoKasaDialect) -> None:
    """Test that the methods of a batch the device failed to run go alone."""
    protocol, transport, device, pauses = bench(dialect)
    transport.fail(1200)
    query = (
        calls(("getLedStatus", LED_PARAMS), ("getLensMaskConfig", MASK_PARAMS))
        if dialect is CAMERA
        else calls("get_device_info", "get_device_time")
    )

    assert await protocol.async_query(query) == [
        device.responses[request.method] for request in query
    ]
    assert [plain(request)["method"] for request in transport.sent] == [
        "multipleRequest",
        *(request.method for request in query),
    ]
    assert (transport.resets, pauses) == (0, [])
    # Batches are kept: the next query sends one again. The failed batch
    # told nothing of them, so none counts as sent yet.
    assert protocol._batching.state is None
    await protocol.async_query(query)
    assert plain(transport.sent[-1])["method"] == "multipleRequest"
    assert protocol._batching.state is True


async def test_refused_batch() -> None:
    """Test that a camera batch refused as unreadable fails the query at once."""
    protocol, transport, _, pauses = bench()
    transport.fail(-1003)

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_query(calls("getLedStatus", "getLensMaskConfig"))

    assert type(raised.value) is TapoKasaDeviceError
    assert (raised.value.code, raised.value.method) == (-1003, "multipleRequest")
    assert (len(transport.sent), transport.resets, pauses) == (1, 1, [])


async def test_timeout() -> None:
    """Test that a timeout gets a new session, a pause and one more attempt."""
    protocol, transport, _, pauses = bench()
    transport.fail(TapoKasaTimeoutError())

    assert await protocol.async_call("getLedStatus") == LED_RESULT
    assert (len(transport.sent), transport.resets) == (2, 1)
    assert pauses == [RETRY_PAUSE]

    transport.fail(TapoKasaTimeoutError(), TapoKasaTimeoutError())

    with pytest.raises(TapoKasaTimeoutError):
        await protocol.async_call("getLedStatus")

    assert (len(transport.sent), transport.resets) == (4, 3)
    assert pauses == [RETRY_PAUSE] * 2


async def test_connection_error() -> None:
    """Test that a broken connection is tried again once, after a short pause.

    The session stays, and a write is never sent again.
    """
    protocol, transport, device, pauses = bench()
    transport.fail(TapoKasaConnectionError())

    assert await protocol.async_call("getLedStatus") == LED_RESULT
    assert (len(transport.sent), transport.resets) == (2, 0)
    assert pauses == [CONNECTION_PAUSE]

    transport.fail(TapoKasaConnectionError(), TapoKasaConnectionError())

    with pytest.raises(TapoKasaConnectionError):
        await protocol.async_call("getLedStatus")

    assert (len(transport.sent), transport.resets) == (4, 0)
    assert pauses == [CONNECTION_PAUSE] * 2

    # A broken connection and a lost session share the single retry.
    transport.fail(TapoKasaConnectionError(), -40401)

    with pytest.raises(TapoKasaRetryableError):
        await protocol.async_call("getLedStatus")

    assert (len(transport.sent), transport.resets) == (6, 1)
    assert pauses == [CONNECTION_PAUSE] * 3

    transport.fail(TapoKasaConnectionError())

    with pytest.raises(TapoKasaConnectionError):
        await protocol.async_call(
            "setLedStatus",
            {"led": {"config": {"enabled": "off"}}},
            priority=TapoKasaPriority.WRITE,
        )

    assert (len(transport.sent), transport.resets) == (7, 1)
    assert pauses == [CONNECTION_PAUSE] * 3
    assert not device.writes()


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
    ("failure", "resets", "pauses"),
    [
        (-1003, 0, []),
        (TapoKasaTimeoutError(), 1, [RETRY_PAUSE]),
    ],
    ids=["unreadable", "timeout"],
)
async def test_smart_batches_given_up(
    failure: Any, resets: int, pauses: list[float]
) -> None:
    """Test that a SMART device choking on a batch is asked method by method.

    A batch the device answers it cannot read leaves its methods to the same
    attempt, on the same session; only a batch left without an answer costs
    a new session, as the state of the session is then unknown.
    """
    protocol, transport, _, paused = bench(SMART)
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
    assert (transport.resets, paused) == (resets, pauses)

    transport.sent.clear()

    assert await protocol.async_query(requests) == results
    assert len(transport.sent) == 3


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"error_code": None},
        {"error_code": True},
        {"err_code": "0"},
        {"result": {"responses": []}},
    ],
    ids=["empty", "null code", "boolean code", "text code", "without code"],
)
async def test_smart_answer_without_code(answer: JsonObject) -> None:
    """Test that a SMART answer that carries no integer code cannot be read.

    The query fails at once on a forgotten session, as the state of the
    session is unknown, and gives no batch up: the answer tells nothing of
    what the device takes.
    """
    protocol, transport, _, pauses = bench(SMART)
    transport.fail(answer, answer)

    with pytest.raises(TapoKasaResponseError):
        await protocol.async_query(calls("get_device_info", "get_device_time"))

    assert (len(transport.sent), transport.resets, pauses) == (1, 1, [])
    assert protocol._batching.state is None

    with pytest.raises(TapoKasaResponseError):
        await protocol.async_call("get_device_info")


async def test_camera_answer_without_code() -> None:
    """Test that a camera reached directly may leave the code out of its whole answer.

    The H200 hub sends its successes that way. The answers a batch holds
    still carry their own code, or the answer cannot be read.
    """
    protocol, transport, _, _ = bench()
    transport.fail(
        {
            "result": {
                "responses": [
                    {"method": "getLedStatus", "result": LED_RESULT, "error_code": 0}
                ]
            }
        },
        {"result": {"ap_list": []}},
        {"result": {"responses": [{"method": "getLedStatus", "result": LED_RESULT}]}},
    )

    assert await protocol.async_call("getLedStatus", LED_PARAMS) == LED_RESULT
    assert await protocol.async_call("scanApList", {}) == {"ap_list": []}

    with pytest.raises(TapoKasaResponseError):
        await protocol.async_call("getLedStatus", LED_PARAMS)


@pytest.mark.parametrize("result", [None, "text", [], 0])
async def test_read_answered_without_result(result: object) -> None:
    """Test that a read answered without a result object fails, and a write does not.

    A read without its result has nothing to show and fails as left
    unanswered, never as an empty state, whether the device answers it
    alone, in a batch or through its hub. A write may succeed without any
    data.
    """
    (protocol, transport, _, _), _ = hub_bench(SMART)
    camera, camera_transport, _, _ = bench()
    answer = {"error_code": 0} | ({} if result is None else {"result": result})
    relayed = {"result": {"responseData": answer}, "error_code": 0}
    transport.fail(answer, answer, relayed, relayed)
    camera_transport.fail(
        *(
            {"result": {"responses": [{"method": method} | answer]}, "error_code": 0}
            for method in ("getLedStatus", "setLedStatus")
        )
    )

    for child_id in (None, CHILD_ID):
        with pytest.raises(TapoKasaDeviceError) as raised:
            await protocol.async_call("get_device_info", child_id=child_id)
        assert (type(raised.value), raised.value.code, raised.value.method) == (
            TapoKasaDeviceError,
            CODE_NOT_QUERIED,
            "get_device_info",
        )
        assert (
            await protocol.async_call(
                "set_device_info", {"device_on": True}, child_id=child_id, write=True
            )
            == {}
        )
    with pytest.raises(TapoKasaDeviceError) as raised:
        await camera.async_call("getLedStatus", LED_PARAMS)
    assert raised.value.code == CODE_NOT_QUERIED
    assert await camera.async_call("setLedStatus", {"led": {}}, write=True) == {}
    assert (len(transport.sent), len(camera_transport.sent)) == (4, 2)


async def test_smart_batch_unreadable_without_renewal() -> None:
    """Test that a batch the device cannot read spends no renewal of the session.

    A read whose renewal a session lost before already spent still
    succeeds on the session in use.
    """
    protocol, transport, device, pauses = bench(SMART)
    transport.fail(9999, 9999)

    with pytest.raises(TapoKasaRetryableError):
        await protocol.async_call("get_device_info")

    assert (transport.resets, pauses) == (2, [RETRY_PAUSE])
    device.set("multipleRequest", -1003)
    transport.sent.clear()

    assert await protocol.async_query(calls("get_device_info", "get_pair_list")) == [
        {"model": "D100C"},
        {"mac_list": []},
    ]
    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        "get_device_info",
        "get_pair_list",
    ]
    assert (transport.resets, pauses) == (2, [RETRY_PAUSE])


async def test_write_of_a_batch_the_device_cannot_read() -> None:
    """Test that the writes of a batch the device cannot read are sent alone once.

    The device ran nothing of the batch, so each write reaches it once.
    """
    protocol, transport, device, pauses = bench(
        SMART, SMART_RESPONSES | {"set_led_info": 0}
    )
    device.set("multipleRequest", -1003)

    assert await protocol.async_query(
        calls(("set_device_info", {"device_on": True}), ("set_led_info", {})),
        priority=TapoKasaPriority.WRITE,
    ) == [{}, {}]
    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        "set_device_info",
        "set_led_info",
    ]
    assert device.writes() == [
        FakeCall("set_device_info", {"device_on": True}),
        FakeCall("set_led_info", None),
    ]
    assert (transport.resets, pauses) == (0, [])


async def test_smart_batches_given_up_once_per_query(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a query of several batches gives batches up once.

    The first batch the device cannot read leaves the methods of the next
    ones to be sent alone too, so that the refusal counts once and batches
    are tried again after ten queries, not twenty.
    """
    protocol, transport, device, pauses = bench(
        SMART, {f"get_{index}": {"index": index} for index in range(7)}
    )
    device.set("multipleRequest", -1003)
    requests = calls(*(f"get_{index}" for index in range(7)))

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        assert await protocol.async_query(requests) == [
            {"index": index} for index in range(7)
        ]

    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        *(f"get_{index}" for index in range(7)),
    ]
    assert [
        (record.levelno, record.getMessage())
        for record in logged(caplog)
        if "refused" in record.getMessage()
    ] == [
        (
            logging.WARNING,
            "Batches refused by the device, given up for 10 queries or 3600 seconds",
        )
    ]
    assert (transport.resets, pauses) == (0, [])


async def test_smart_batches_kept_when_the_query_fails() -> None:
    """Test that a device silent on everything keeps its batches."""
    protocol, transport, _, _ = bench(SMART)
    transport.fail(TapoKasaTimeoutError(), TapoKasaTimeoutError())
    requests = calls("get_device_info", "get_device_time")

    with pytest.raises(TapoKasaTimeoutError):
        await protocol.async_query(requests)

    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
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
        (TapoKasaMethodError, UNKNOWN_METHOD[SMART], "get_other"),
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
        (TapoKasaInvalidParamsError, -40210, "getPresetConfig"),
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
        (TapoKasaInvalidParamsError, -40210, "getPresetConfig"),
    ]
    assert transport.sent[1:] == [
        camera_relay({"method": "getLedStatus", "params": LED_PARAMS}),
        camera_relay({"method": "getPresetConfig", "params": None}),
    ]


async def test_camera_child_write_left_unanswered() -> None:
    """Test that a write a child leaves unanswered in its batch is not relayed again."""
    (protocol, transport, _, _), child = hub_bench()
    child.drop = {"setLedStatus"}

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_call(
            "setLedStatus",
            {"led": {}},
            child_id=CHILD_ID,
            priority=TapoKasaPriority.WRITE,
        )

    assert (raised.value.code, raised.value.method) == (
        CODE_NOT_QUERIED,
        "setLedStatus",
    )
    assert transport.sent == [
        camera_relay(batch({"method": "setLedStatus", "params": {"led": {}}}))
    ]


@pytest.mark.parametrize(
    ("setup", "code", "error", "sent"),
    [
        ({"controlChild": -40404}, -40404, TapoKasaDeviceError, 1),
        ({"controlChild": -40401}, -40401, TapoKasaDeviceError, 1),
        ({"multipleRequest": 1200}, 1200, TapoKasaDeviceError, 1),
        ({"multipleRequest": -1001}, -1001, TapoKasaMethodError, 1),
        ({"multipleRequest": -40210}, -40210, TapoKasaMethodError, 3),
        ({}, BAD_REQUEST[CAMERA], TapoKasaMethodError, 3),
    ],
    ids=[
        "relay refused",
        "relay refused, ambiguous code",
        "batch refused",
        "batch refused, unspecific code",
        "batch refused, format code",
        "no child",
    ],
)
async def test_camera_relay_failure(
    setup: dict[str, int], code: int, error: type[TapoKasaDeviceError], sent: int
) -> None:
    """Test that a failure of the relay fails every method, not the query.

    The code by which the hub refuses to relay tells a method the child does
    not get, not parameters the camera refuses. At the top of the batch that
    carries the relay, the codes that would tell a lost session at the top of
    a batch of the hub's own methods are refusals of the relay as well. The
    format code, by which a camera hub turns down a batch it does not relay,
    has the methods of a read sent alone once, which the hub refuses too.
    """
    (protocol, transport, hub, pauses), child = hub_bench()
    hub.responses.update(setup)
    if not setup:
        hub.children.clear()

    outcomes = await protocol.async_query(
        calls("getLedStatus", "getLensMaskConfig"), child_id=CHILD_ID
    )

    assert shapes(outcomes) == [
        (error, code, "getLedStatus"),
        (error, code, "getLensMaskConfig"),
    ]
    assert not child.wire
    # The session of the hub is not in question.
    assert (len(transport.sent), transport.resets, pauses) == (sent, 0, [])


@pytest.mark.parametrize(
    "answer",
    [
        {"result": {"responses": [{"method": "controlChild", "error_code": 0}]}},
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


@pytest.mark.parametrize(
    "answer",
    [
        {"error_code": 0},
        {"result": {"responses": []}, "error_code": 0},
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
                        "result": {"response_data": {"OSD": {}}},
                        "error_code": 0,
                    }
                ]
            }
        },
    ],
    ids=["no element", "empty elements", "relay without code", "child without code"],
)
async def test_camera_relay_unreadable(answer: JsonObject) -> None:
    """Test that a camera hub whose answer brings no readable relay fails the query.

    Nothing tells what became of the relay, or what the child answered: the
    query fails as unreadable, on a forgotten session, rather than as a
    refusal of its methods.
    """
    (protocol, transport, _, _), child = hub_bench()
    transport.fail(answer, answer)

    with pytest.raises(TapoKasaResponseError):
        await protocol.async_query(
            calls("getLedStatus", "getLensMaskConfig"), child_id=CHILD_ID
        )
    with pytest.raises(TapoKasaResponseError):
        await protocol.async_native("set", {"OSD": {}}, child_id=CHILD_ID)

    assert (len(transport.sent), transport.resets) == (2, 2)
    assert not child.wire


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
                                        {
                                            "method": "getLedStatus",
                                            "result": LED_RESULT,
                                            "error_code": 0,
                                        }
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


def relay_refused(code: int) -> JsonObject:
    """Return the answer of a camera hub refusing the relay it was sent, under err_code."""
    return {
        "result": {
            "responses": [{"method": "controlChild", "result": {"err_code": code}}]
        },
        "error_code": 0,
    }


def relayed_camera_methods(transport: FakeTransport) -> list[str]:
    """Return the method each request sent asks a camera child, through a camera hub."""
    return [
        request["params"]["requests"][0]["params"]["childControl"]["request_data"][
            "method"
        ]
        for request in transport.sent
    ]


@pytest.mark.parametrize("code", [CODE_PROTOCOL_FORMAT, -CODE_PROTOCOL_FORMAT])
async def test_camera_child_batch_refused_by_the_hub(code: int) -> None:
    """Test a camera hub refusing to relay a batch to a camera: the reads go alone.

    The batches relayed to that camera are given up the way those of a SMART
    device are: they are tried again once ten queries succeeded without
    them.
    """
    (protocol, transport, _, pauses), child = hub_bench()
    transport.fail(relay_refused(code))
    requests = calls(("getLedStatus", LED_PARAMS), ("getLensMaskConfig", MASK_PARAMS))

    for _ in range(12):
        assert await protocol.async_query(requests, child_id=CHILD_ID) == [
            LED_RESULT,
            MASK_RESULT,
        ]

    assert relayed_camera_methods(transport) == [
        "multipleRequest",
        *["getLedStatus", "getLensMaskConfig"] * 11,
        "multipleRequest",
    ]
    assert len(child.wire) == 23
    assert (transport.resets, pauses) == (0, [])


async def test_camera_child_write_batch_refused_by_the_hub() -> None:
    """Test that a batch holding a write a camera hub refuses to relay is never sent again.

    Each method gets the refusal, so the write never reaches the camera a
    second time, whatever the hub ran. The batches relayed to the camera
    are given up all the same, and the next read goes method by method.
    """
    (protocol, transport, _, pauses), child = hub_bench()
    transport.fail(relay_refused(CODE_PROTOCOL_FORMAT))

    outcomes = await protocol.async_query(
        calls(("setLedStatus", {"led": {}}), ("getLedStatus", LED_PARAMS)),
        child_id=CHILD_ID,
        priority=TapoKasaPriority.WRITE,
    )

    assert shapes(outcomes) == [
        (TapoKasaMethodError, CODE_PROTOCOL_FORMAT, "setLedStatus"),
        (TapoKasaMethodError, CODE_PROTOCOL_FORMAT, "getLedStatus"),
    ]
    assert len(transport.sent) == 1
    assert not child.wire

    assert await protocol.async_query(
        calls(("getLedStatus", LED_PARAMS), ("getLensMaskConfig", MASK_PARAMS)),
        child_id=CHILD_ID,
    ) == [LED_RESULT, MASK_RESULT]
    assert relayed_camera_methods(transport) == [
        "multipleRequest",
        "getLedStatus",
        "getLensMaskConfig",
    ]
    assert (transport.resets, pauses) == (0, [])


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
        write=True,
    )

    assert shapes(outcomes) == [
        {"model": "D100C"},
        (TapoKasaMethodError, UNKNOWN_METHOD[SMART], "get_device_usage"),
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

    with pytest.raises(TapoKasaChildFailureError) as raised:
        await protocol.async_call("get_device_info", child_id=CHILD_ID)

    assert (raised.value.code, raised.value.method) == (-1301, "get_device_info")
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])

    assert await protocol.async_call("get_device_info", child_id=CHILD_ID) == {
        "model": "D100C"
    }
    assert (len(transport.sent), transport.resets, pauses) == (3, 1, [RETRY_PAUSE])
    assert len(child.wire) == 1


# Answers of a SMART hub relaying a batch that its child does not understand
# and answers with nothing, not even a code.
SILENT_BATCH_ANSWERS: Final = [
    {"result": {}, "error_code": 0},
    {"result": {"responseData": {}}, "error_code": 0},
    {"result": {"responseData": "text"}, "error_code": 0},
    {"result": {"responseData": {"result": {}}}, "error_code": 0},
]
# Labels of those answers.
SILENT_BATCH_IDS: Final = [
    "no child answer",
    "empty child answer",
    "child answer of the wrong type",
    "child answer without code",
]


@pytest.mark.parametrize("answer", SILENT_BATCH_ANSWERS, ids=SILENT_BATCH_IDS)
async def test_smart_child_answering_a_batch_with_nothing(
    answer: JsonObject, caplog: pytest.LogCaptureFixture
) -> None:
    """Test a SMART child that answers a batch with nothing, not even a code.

    It did not understand the batch: its methods are relayed again alone
    once, on the same session, and batches to the child are given up as for
    a batch it refused, so that the next query sends its methods alone too.
    """
    (protocol, transport, _, pauses), child = hub_bench(SMART)
    requests = calls("get_device_info", "get_device_time")
    results = [{"model": "D100C"}, {"timestamp": 1797638400}]
    transport.fail(answer)

    with caplog.at_level(logging.WARNING, protocol_module.__name__):
        assert await protocol.async_query(requests, child_id=CHILD_ID) == results
        assert await protocol.async_query(requests, child_id=CHILD_ID) == results

    assert relayed_methods(transport) == [
        "multipleRequest",
        *["get_device_info", "get_device_time"] * 2,
    ]
    assert protocol._inner[CHILD_ID].state is False
    assert logged_messages(caplog) == [
        "Batches relayed to a child refused by the device, "
        "given up for 10 queries or 3600 seconds"
    ]
    assert len(child.wire) == 4
    assert (transport.resets, pauses) == (0, [])


@pytest.mark.parametrize("answer", SILENT_BATCH_ANSWERS, ids=SILENT_BATCH_IDS)
async def test_smart_child_answering_a_write_batch_with_nothing(
    answer: JsonObject,
) -> None:
    """Test a SMART child that answers the batch of a write with nothing.

    Nothing tells that the child ran none of the methods: none is relayed
    again, each is left unanswered, and batches to the child are given up.
    """
    (protocol, transport, _, pauses), child = hub_bench(SMART)
    transport.fail(answer)

    outcomes = await protocol.async_query(
        calls(("set_device_info", {"device_on": True}), ("set_led_info", None)),
        child_id=CHILD_ID,
        priority=TapoKasaPriority.WRITE,
    )

    assert shapes(outcomes) == [
        (TapoKasaDeviceError, CODE_NOT_QUERIED, "set_device_info"),
        (TapoKasaDeviceError, CODE_NOT_QUERIED, "set_led_info"),
    ]
    assert relayed_methods(transport) == ["multipleRequest"]
    assert protocol._inner[CHILD_ID].state is False
    assert not child.wire
    assert (transport.resets, pauses) == (0, [])


async def test_smart_relayed_batch_timeout_keeps_batches() -> None:
    """Test that a child silent on a batch changes neither session nor batches.

    The hub was waiting for its child: the query fails at once, without a new
    session or another attempt, and the next queries still send batches.
    """
    (protocol, transport, hub, pauses), _ = hub_bench(SMART)
    hub.responses.update(SMART_RESPONSES)
    transport.fail(TapoKasaTimeoutError())
    requests = calls("get_device_info", "get_device_time")

    with pytest.raises(TapoKasaTimeoutError):
        await protocol.async_query(requests, child_id=CHILD_ID)

    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])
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
    """Test that a native answer of a camera reached directly may leave its code out.

    A code that is no integer cannot be read.
    """
    protocol, transport, _, _ = bench()
    transport.fail({}, {"function": {}}, {"error_code": "text"})

    assert await protocol.async_native("set", {"OSD": {}}) == {}

    with pytest.raises(TapoKasaDeviceError) as raised:
        await protocol.async_native("get", {"function": {}})

    assert raised.value.code == CODE_NOT_QUERIED

    with pytest.raises(TapoKasaResponseError):
        await protocol.async_native("set", {"OSD": {}})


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


def listed(
    entries: Sequence[JsonObject], *, complete: bool = True
) -> TapoKasaChildList:
    """Return the list a read of paired devices is expected to give."""
    return TapoKasaChildList(entries=tuple(entries), complete=complete)


def children(count: int) -> list[JsonObject]:
    """Return the entries of a list of synthetic paired devices."""
    return [{"device_id": f"CHILD{index:04}"} for index in range(count)]


def smart_page(entries: Sequence[object], **members: object) -> JsonObject:
    """Return the answer of a SMART device to the read of one page of a list."""
    return {"result": {"child_device_list": [*entries], **members}, "error_code": 0}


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
            "get_child_device_component_list",
            {"scope": "all"},
            [{"scope": "all", "start_index": 0}, {"scope": "all", "start_index": 10}],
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

    assert await protocol.async_list(method, params, "child_device_list") == listed(
        CHILDREN
    )
    assert device.calls == [FakeCall(method, page) for page in pages]
    assert len(transport.sent) == 2

    device.page_size = None
    transport.sent.clear()

    assert await protocol.async_list(method, params, "child_device_list") == listed(
        CHILDREN
    )
    assert len(transport.sent) == 1


async def test_list_read_in_three_pages() -> None:
    """Test a list of 22 devices served by ten: three requests, complete."""
    protocol, transport, _, _ = bench(
        SMART,
        {
            "get_child_device_list": {
                "child_device_list": children(22),
                "start_index": 0,
            }
        },
        page_size=10,
    )

    assert await protocol.async_list(
        "get_child_device_list", {}, "child_device_list"
    ) == listed(children(22))
    assert [plain(request)["params"] for request in transport.sent] == [
        {"start_index": start} for start in (0, 10, 20)
    ]


async def test_list_of_a_child() -> None:
    """Test that the pages of a list of a child go through the relay."""
    (protocol, transport, _, _), child = hub_bench()
    child.set("getPresetList", {"presets": CHILDREN, "start_index": 0})
    child.page_size = 5

    assert await protocol.async_list(
        "getPresetList", {"preset": {}}, "presets", child_id=CHILD_ID
    ) == listed(CHILDREN)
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


async def test_list_of_a_smart_child() -> None:
    """Test the pages of a list of a SMART child, from both kinds of hub."""
    (protocol, transport, _, _), child = hub_bench(SMART)
    child.set(
        "get_child_device_list", {"child_device_list": CHILDREN, "start_index": 0}
    )
    child.page_size = 10

    assert await protocol.async_list(
        "get_child_device_list", {}, "child_device_list", CHILD_ID
    ) == listed(CHILDREN)
    assert [plain(request) for request in transport.sent] == [
        smart_relay({"method": "get_child_device_list", "params": {"start_index": 0}}),
        smart_relay({"method": "get_child_device_list", "params": {"start_index": 10}}),
    ]

    protocol, transport, hub, _ = bench(CAMERA, {}, children={CHILD_ID: child})

    assert await protocol.async_list(
        "get_child_device_list",
        {},
        "child_device_list",
        CHILD_ID,
        child_dialect=SMART,
    ) == listed(CHILDREN)
    assert transport.sent == [
        batch(
            {
                "method": "controlChild",
                "params": {
                    "childControl": {
                        "device_id": CHILD_ID,
                        "request_data": {
                            "method": "get_child_device_list",
                            "params": {"start_index": start},
                        },
                    }
                },
            }
        )
        for start in (0, 10)
    ]
    assert not hub.calls


async def test_list_short_of_its_total(caplog: pytest.LogCaptureFixture) -> None:
    """Test that a list ending before the total it announces is incomplete."""
    protocol, transport, _, _ = bench(
        responses={
            "getChildDeviceList": {
                "child_device_list": CHILDREN,
                "start_index": 0,
                "sum": 20,
            }
        },
        page_size=10,
    )

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        assert await protocol.async_list(
            "getChildDeviceList", {"childControl": {}}, "child_device_list"
        ) == listed(CHILDREN, complete=False)

    # The short second page ends the list: no empty page is asked for.
    assert len(transport.sent) == 2
    assert logged_messages(caplog) == [
        "List of getChildDeviceList left incomplete by the device"
    ]


async def test_list_never_ending() -> None:
    """Test that a device always announcing more stops at the most pages read."""

    def page(params: JsonObject) -> JsonObject:
        """Return one new device per page, and a total never reached."""
        start = params["childControl"]["start_index"]
        return {"child_device_list": children(start + 1)[start:], "sum": 200}

    protocol, transport, _, _ = bench(responses={"getChildDeviceList": page})

    with patch.object(protocol_module, "_MAX_PAGES", 4):
        assert await protocol.async_list(
            "getChildDeviceList", {"childControl": {}}, "child_device_list"
        ) == listed(children(4), complete=False)

    assert len(transport.sent) == 4


@pytest.mark.parametrize(
    ("size", "total", "requests", "kept"),
    [(257, None, 1, 0), (10, 257, 1, 0), (100, None, 3, 200), (128, 256, 2, 256)],
    ids=["page beyond", "total beyond", "pages beyond", "as many as a hub pairs"],
)
async def test_list_longer_than_any_hub(
    size: int,
    total: int | None,
    requests: int,
    kept: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a list longer than any hub pairs is read no further.

    The page that takes the list, or the total it announces, beyond that
    number is left out and ends the list, incomplete, so that a host posing
    as a hub cannot make the client keep any number of entries. A list of
    as many devices as a hub may pair is read in full.
    """

    def page(params: JsonObject) -> JsonObject:
        """Return new devices from the index asked for, with the total if any."""
        start = params["start_index"]
        return {"child_device_list": children(start + size)[start:]} | (
            {} if total is None else {"sum": total}
        )

    protocol, transport, _, _ = bench(SMART, {"get_child_device_list": page})

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        assert await protocol.async_list(
            "get_child_device_list", {}, "child_device_list"
        ) == listed(children(kept), complete=total == kept)

    assert len(transport.sent) == requests
    assert logged_messages(caplog) == (
        []
        if total == kept
        else [
            "List of get_child_device_list longer than any hub pairs",
            "List of get_child_device_list left incomplete by the device",
        ]
    )


@pytest.mark.parametrize(
    ("extra", "padded", "requests", "kept"),
    [
        (0, MAX_CHILDREN - 1, 2, MAX_CHILDREN),
        (1, MAX_CHILDREN - 1, 2, MAX_CHILDREN // 2),
        (1, 0, 1, 0),
    ],
    ids=["as large as a hub sends", "pages beyond", "page beyond"],
)
async def test_list_larger_than_any_hub(
    extra: int,
    padded: int,
    requests: int,
    kept: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a list larger than any hub sends is read no further.

    One entry is padded so that the pages up to its own, each counted as its
    list in compact JSON, take the most bytes a list may take plus some
    extra. The page that takes the list beyond that size is left out and ends
    the list, incomplete, whatever the number of its entries, so that a host
    posing as a hub cannot make the client keep entries of any size. A list
    of exactly that size is read in full.
    """
    entries = children(MAX_CHILDREN)
    entries[padded]["nickname"] = ""
    pages = [
        entries[start : start + MAX_CHILDREN // 2]
        for start in range(0, MAX_CHILDREN, MAX_CHILDREN // 2)
    ]
    entries[padded]["nickname"] = "x" * (
        protocol_module._MAX_LIST_SIZE
        + extra
        - sum(
            len(dumps({"child_device_list": page}, separators=(",", ":")))
            for page in pages[: padded // len(pages[0]) + 1]
        )
    )

    def page(params: JsonObject) -> JsonObject:
        """Return the page from the index asked for, with the whole total."""
        start = params["start_index"]
        return {
            "child_device_list": entries[start : start + MAX_CHILDREN // 2],
            "sum": MAX_CHILDREN,
        }

    protocol, transport, _, _ = bench(SMART, {"get_child_device_list": page})

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        assert await protocol.async_list(
            "get_child_device_list", {}, "child_device_list"
        ) == listed(entries[:kept], complete=kept == MAX_CHILDREN)

    assert len(transport.sent) == requests
    assert logged_messages(caplog) == (
        []
        if kept == MAX_CHILDREN
        else [
            "List of get_child_device_list larger than any hub sends",
            "List of get_child_device_list left incomplete by the device",
        ]
    )


@pytest.mark.parametrize(
    ("second", "expected"),
    [
        (
            smart_page(children(22)[10:], start_index=10, sum=22),
            listed(children(22)),
        ),
        (
            smart_page(CHILDREN[10:], start_index=10, sum=14),
            listed(CHILDREN, complete=False),
        ),
        (
            smart_page(CHILDREN[10:12], start_index=10, sum=12),
            listed(CHILDREN[:12], complete=False),
        ),
        (
            smart_page(CHILDREN[10:], start_index=10, sum=12),
            listed(CHILDREN, complete=False),
        ),
        (
            smart_page(children(22)[10:], start_index=10, sum=30),
            listed(children(22), complete=False),
        ),
        (
            smart_page(CHILDREN[10:], start_index=10),
            listed(CHILDREN, complete=False),
        ),
        (smart_page(CHILDREN[10:], sum=22), listed(CHILDREN, complete=False)),
        (smart_page([], start_index=10, sum=22), listed(CHILDREN[:10], complete=False)),
        (
            smart_page(CHILDREN[10:], start_index=0, sum=22),
            listed(CHILDREN[:10], complete=False),
        ),
        (
            smart_page(CHILDREN[:10], start_index=10, sum=22),
            listed(CHILDREN[:10], complete=False),
        ),
        (
            {"result": {"start_index": 10, "sum": 22}, "error_code": 0},
            listed(CHILDREN[:10], complete=False),
        ),
    ],
    ids=[
        "total kept",
        "total shrinking to the entries served",
        "total shrinking to what was served",
        "total shrinking below what was served",
        "total growing",
        "total dropped",
        "short page before the total",
        "empty page before the total",
        "page starting elsewhere",
        "page served again",
        "page without its list",
    ],
)
async def test_second_page(second: JsonObject, expected: TapoKasaChildList) -> None:
    """Test what the second page of a list tells about its completeness.

    The first page announces 22 devices. A second page that announces
    another total, or none, tells that the list changed while it was read,
    so that a device may have moved from one page to another unread: its
    entries are kept, but the list is incomplete and read no further, even
    when the entries served reach the new total.
    """
    protocol, transport, _, _ = bench(SMART)
    transport.fail(smart_page(CHILDREN[:10], start_index=0, sum=22), second)

    assert (
        await protocol.async_list("get_child_device_list", {}, "child_device_list")
        == expected
    )
    assert len(transport.sent) == 2


@pytest.mark.parametrize(
    ("pages", "expected"),
    [
        ([CHILDREN[:3], CHILDREN[3:4]], listed(CHILDREN[:4])),
        ([CHILDREN[:3], []], listed(CHILDREN[:3])),
        ([[]], listed([])),
        ([CHILDREN[:3], CHILDREN[:1]], listed(CHILDREN[:3], complete=False)),
        ([CHILDREN[:3], CHILDREN[:3]], listed(CHILDREN[:3], complete=False)),
        ([CHILDREN[:3], CHILDREN[3:6], CHILDREN[6:7]], listed(CHILDREN[:7])),
    ],
    ids=[
        "shorter page",
        "empty page",
        "empty list",
        "shorter page served again",
        "page served again",
        "three pages",
    ],
)
async def test_list_without_total(
    pages: list[list[JsonObject]], expected: TapoKasaChildList
) -> None:
    """Test a list without total: it ends with a page shorter than the one before."""
    protocol, transport, _, _ = bench(SMART)
    transport.fail(*(smart_page(page) for page in pages))

    assert (
        await protocol.async_list("get_child_device_list", {}, "child_device_list")
        == expected
    )
    assert len(transport.sent) == len(pages)


async def test_list_total_announced_late() -> None:
    """Test that a total a later page announces, the first one not, ends the list.

    The list changed while it was read, so it is incomplete even when the
    entries served reach the total.
    """
    protocol, transport, _, _ = bench(SMART)
    transport.fail(smart_page(CHILDREN[:3]), smart_page(CHILDREN[3:4], sum=4))

    assert await protocol.async_list(
        "get_child_device_list", {}, "child_device_list"
    ) == listed(CHILDREN[:4], complete=False)
    assert len(transport.sent) == 2


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ({"child_device_list": CHILDREN[:3], "sum": "many"}, CHILDREN[:3]),
        ({"child_device_list": CHILDREN[:3], "sum": True}, CHILDREN[:3]),
        ({"child_device_list": CHILDREN[:3], "sum": -1}, CHILDREN[:3]),
        ({"child_device_list": [*CHILDREN[:2], "text", 5], "sum": 4}, CHILDREN[:2]),
        ({"child_device_list": [*CHILDREN[:2], CHILDREN[0]], "sum": 3}, CHILDREN[:2]),
        ({"child_device_list": [{"name": "x"}], "sum": 1}, [{"name": "x"}]),
        ({"child_device_list": [{"device_id": 7}], "sum": 1}, [{"device_id": 7}]),
        ({"child_device_list": "text", "sum": 4}, []),
        ({"child_device_list": [], "sum": 3}, []),
        ({"sum": 4}, []),
        ({"start_index": 0, "sum": 0}, []),
    ],
    ids=[
        "total not a number",
        "total a boolean",
        "total negative",
        "items not entries",
        "device listed twice",
        "entry without device",
        "entry with a device that is not text",
        "list not a list",
        "empty page before the total",
        "list missing",
        "list missing with an empty total",
    ],
)
async def test_list_of_unexpected_shape(
    result: JsonObject, expected: list[JsonObject]
) -> None:
    """Test that a first page which is not a proper page gives an incomplete list."""
    protocol, transport, _, _ = bench(responses={"getChildDeviceList": result})

    assert await protocol.async_list(
        "getChildDeviceList", {"childControl": {}}, "child_device_list"
    ) == listed(expected, complete=False)
    assert len(transport.sent) == 1


async def test_empty_list() -> None:
    """Test that a present, empty list with a total of 0 is a complete empty list."""
    protocol, transport, _, _ = bench(
        SMART, {"get_child_device_list": {"child_device_list": [], "start_index": 0}}
    )

    assert await protocol.async_list(
        "get_child_device_list", {}, "child_device_list"
    ) == listed([])
    assert len(transport.sent) == 1


@pytest.mark.parametrize(
    ("dialect", "method", "params", "key", "asked"),
    [
        (
            CAMERA,
            "getChildDeviceList",
            {"childControl": {"start_index": 0}},
            "child_device_list",
            {"childControl": {"start_index": 0}},
        ),
        (
            CAMERA,
            "getChildDeviceComponentList",
            {"childControl": {"start_index": 0}},
            "child_component_list",
            {"childControl": {"start_index": 0}},
        ),
        (
            SMART,
            "get_child_device_list",
            {},
            "child_device_list",
            {"start_index": 0},
        ),
        (
            SMART,
            "get_child_device_component_list",
            {},
            "child_component_list",
            {"start_index": 0},
        ),
    ],
)
@pytest.mark.parametrize("total", [0, 3])
@pytest.mark.parametrize("batches", [True, False])
async def test_list_answered_with_its_counters_alone(
    dialect: TapoKasaDialect,
    method: str,
    params: JsonObject,
    key: str,
    asked: JsonObject,
    total: int,
    batches: bool,
) -> None:
    """Test a list read answered with its index and total, without the list itself.

    Camera hubs answer both of their child reads that way, whether or not
    they pair devices. Whatever total the answer announces, the list is read
    with a single request, which no other page follows, and tells nothing:
    it is incomplete and holds no entry, with batches or without them.
    """
    protocol, transport, device, _ = bench(
        dialect, {method: {"start_index": 0, "sum": total}}, page_size=10
    )
    if not batches:
        protocol._batching.refused()

    assert await protocol.async_list(method, params, key) == listed([], complete=False)
    assert device.calls == [FakeCall(method, asked)]
    assert len(transport.sent) == 1


# Members a hub can answer a list read with when the list itself is missing:
# its index and its total in any form, and the member of the list holding
# anything but a list.
COUNTERS: Final = st.fixed_dictionaries(
    {
        "start_index": st.integers(-1, 30),
        "sum": st.one_of(
            st.integers(-1, 1000), st.none(), st.booleans(), st.text(max_size=3)
        ),
    },
    optional={
        "child_device_list": st.one_of(
            st.none(),
            st.integers(),
            st.text(max_size=3),
            st.dictionaries(st.text(max_size=3), st.integers(), max_size=2),
        )
    },
)


@given(COUNTERS, st.sampled_from(TapoKasaDialect))
def test_any_answer_without_its_list(
    answer: JsonObject, dialect: TapoKasaDialect
) -> None:
    """Test that any answer without its list is read once and tells nothing."""
    method = CHILD_LIST[dialect]
    protocol, transport, _, _ = bench(dialect, {method: answer}, page_size=10)

    assert asyncio.run(protocol.async_list(method, {}, "child_device_list")) == listed(
        [], complete=False
    )
    assert len(transport.sent) == 1


@pytest.mark.parametrize(
    ("fault", "expected"),
    [
        ("shifted", listed(CHILDREN[:10], complete=False)),
        ("duplicate", listed(CHILDREN, complete=False)),
        ("missing", listed([], complete=False)),
    ],
)
async def test_list_of_a_misbehaving_hub(
    fault: str, expected: TapoKasaChildList
) -> None:
    """Test the hubs seen ignoring the index, repeating an entry or lacking the list."""
    protocol, _, device, _ = bench(
        SMART,
        {"get_child_device_list": {"child_device_list": CHILDREN, "start_index": 0}},
        page_size=10,
    )
    setattr(device, fault, {"get_child_device_list"})

    assert (
        await protocol.async_list("get_child_device_list", {}, "child_device_list")
        == expected
    )


@pytest.mark.parametrize(
    "failure",
    [
        TapoKasaTimeoutError(),
        TapoKasaConnectionError(),
        TapoKasaResponseError(),
        -40401,
        -40210,
        smart_page(CHILDREN[10:], start_index=10, sum=14) | {"error_code": -1008},
    ],
    ids=[
        "timeout",
        "broken connection",
        "unusable answer",
        "session lost",
        "page refused",
        "page refused with a list",
    ],
)
async def test_list_failing_after_the_first_page(failure: object) -> None:
    """Test that a fault on a later page ends the list without failing the query.

    The later page gets a single attempt: the list is read again at the next
    poll, from its first page.
    """
    protocol, transport, device, pauses = bench(
        SMART,
        {"get_child_device_list": {"child_device_list": CHILDREN, "start_index": 0}},
        page_size=10,
    )
    transport.fail(None, failure)

    assert await protocol.async_list(
        "get_child_device_list", {}, "child_device_list"
    ) == listed(CHILDREN[:10], complete=False)
    assert len(transport.sent) == 2
    assert pauses == []

    assert await protocol.async_list(
        "get_child_device_list", {}, "child_device_list"
    ) == listed(CHILDREN)
    assert [call.params for call in device.calls[-2:]] == [
        {"start_index": 0},
        {"start_index": 10},
    ]


async def test_list_repeated_too_soon_on_a_later_page() -> None:
    """Test that a later page refused for coming too soon is asked again once."""
    protocol, transport, _, pauses = bench(
        SMART,
        {"get_child_device_list": {"child_device_list": CHILDREN, "start_index": 0}},
        page_size=10,
    )
    transport.fail(None, -40109)

    assert await protocol.async_list(
        "get_child_device_list", {}, "child_device_list"
    ) == listed(CHILDREN)
    assert (len(transport.sent), transport.resets, pauses) == (3, 0, [RETRY_PAUSE])


@pytest.mark.parametrize("code", [-1501, -40412])
async def test_list_credentials_refused_after_the_first_page(code: int) -> None:
    """Test that refused credentials on a later page still fail the query."""
    protocol, transport, _, _ = bench(
        SMART,
        {"get_child_device_list": {"child_device_list": CHILDREN, "start_index": 0}},
        page_size=10,
    )
    transport.fail(None, code)

    with pytest.raises(TapoKasaAuthError) as raised:
        await protocol.async_list("get_child_device_list", {}, "child_device_list")

    assert raised.value.code == code
    assert not protocol.gate.locked


async def test_list_failing_on_the_first_page() -> None:
    """Test that the first page is retried like any query, and fails the list."""
    protocol, transport, device, pauses = bench(
        responses={
            "getChildDeviceList": {"child_device_list": CHILDREN, "start_index": 0}
        },
        page_size=10,
    )
    params = {"childControl": {"start_index": 0}}
    transport.fail(TapoKasaTimeoutError())

    assert await protocol.async_list(
        "getChildDeviceList", params, "child_device_list"
    ) == listed(CHILDREN)
    assert [call.params["childControl"]["start_index"] for call in device.calls] == [
        0,
        10,
    ]
    assert (len(transport.sent), transport.resets, pauses) == (3, 1, [RETRY_PAUSE])

    device.set("getChildDeviceList", -40210)

    with pytest.raises(TapoKasaInvalidParamsError) as raised:
        await protocol.async_list("getChildDeviceList", params, "child_device_list")

    assert (raised.value.code, raised.value.method) == (-40210, "getChildDeviceList")
    assert (transport.resets, pauses) == (1, [RETRY_PAUSE])
    assert not protocol.gate.locked


async def test_list_alike_with_batches_given_up() -> None:
    """Test that a list is read the same way whether batches are in use or not."""
    protocol, transport, _, _ = bench(
        SMART,
        {"get_child_device_list": {"child_device_list": CHILDREN, "start_index": 0}},
        page_size=10,
    )

    first = await protocol.async_list("get_child_device_list", {}, "child_device_list")
    sent = [plain(request) for request in transport.sent]
    protocol._batching.refused()
    transport.sent.clear()

    assert (
        await protocol.async_list("get_child_device_list", {}, "child_device_list")
        == first
        == listed(CHILDREN)
    )
    assert [plain(request) for request in transport.sent] == sent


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

    # Without the gate the same queries do mix, which shows that the fake
    # transport lets them.
    transport.sent.clear()
    with patch.object(
        protocol.gate, "async_hold", lambda priority, owner: nullcontext()
    ):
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


async def settle() -> None:
    """Let every task that can run do so, without any time passing."""
    for _ in range(10):
        await asyncio.sleep(0)


async def occupy(
    gate: TapoKasaGate,
    priority: TapoKasaPriority,
    name: str,
    entered: list[str],
    release: asyncio.Event | None = None,
    *,
    owner: str | None = None,
) -> None:
    """Hold a gate once its turn comes, recording the turn, until released.

    With an owner, the query is a slow read of that device.
    """
    async with gate.async_hold(priority, owner):
        entered.append(name)
        if release is not None:
            await release.wait()


async def test_gate_serves_by_priority() -> None:
    """Test that waiting queries are served by priority, then in order of arrival.

    The query holding the gate keeps it to its end, whatever waits for it.
    """
    gate, entered, release = TapoKasaGate(), list[str](), asyncio.Event()
    holder = asyncio.create_task(
        occupy(gate, TapoKasaPriority.SLOW, "holder", entered, release)
    )
    await settle()
    waiters = [
        asyncio.create_task(occupy(gate, priority, name, entered))
        for name, priority in (
            ("slow", TapoKasaPriority.SLOW),
            ("state", TapoKasaPriority.STATE),
            ("event", TapoKasaPriority.EVENT),
            ("first write", TapoKasaPriority.WRITE),
            ("second write", TapoKasaPriority.WRITE),
        )
    ]
    await settle()

    assert gate.locked
    assert entered == ["holder"]

    release.set()
    await asyncio.gather(holder, *waiters)

    assert entered == [
        "holder",
        "first write",
        "second write",
        "event",
        "state",
        "slow",
    ]
    assert not gate.locked


async def test_gate_serves_slow_reads_in_turn() -> None:
    """Test that the slow reads of the devices sharing a connection take turns.

    The device whose latest turn is the oldest goes first, a device never
    served before any other, whatever the order in which they came; a slow
    read that names no device goes in order of arrival, as any query.
    """
    gate, entered, release = TapoKasaGate(), list[str](), asyncio.Event()
    await occupy(gate, TapoKasaPriority.SLOW, "first", entered, owner="first")
    await occupy(gate, TapoKasaPriority.SLOW, "second", entered, owner="second")
    holder = asyncio.create_task(
        occupy(gate, TapoKasaPriority.STATE, "holder", entered, release)
    )
    await settle()
    waiters = [
        asyncio.create_task(
            occupy(gate, TapoKasaPriority.SLOW, name, entered, owner=name)
        )
        for name in ("second", "first", "new")
    ]
    await settle()
    waiters.append(
        asyncio.create_task(occupy(gate, TapoKasaPriority.SLOW, "anonymous", entered))
    )
    waiters.append(
        asyncio.create_task(
            occupy(gate, TapoKasaPriority.SLOW, "later", entered, owner="later")
        )
    )
    await settle()

    release.set()
    await asyncio.gather(holder, *waiters)

    assert entered == [
        "first",
        "second",
        "holder",
        "new",
        "anonymous",
        "later",
        "first",
        "second",
    ]
    assert not gate.locked

    # A device the connection no longer serves starts over.
    gate.forget("second")
    gate.forget("second")
    release.clear()
    entered.clear()
    holder = asyncio.create_task(
        occupy(gate, TapoKasaPriority.STATE, "holder", entered, release)
    )
    await settle()
    waiters = [
        asyncio.create_task(
            occupy(gate, TapoKasaPriority.SLOW, name, entered, owner=name)
        )
        for name in ("first", "second")
    ]
    await settle()
    release.set()
    await asyncio.gather(holder, *waiters)

    assert entered == ["holder", "second", "first"]


async def test_gate_drops_a_slow_read_out_of_turn(
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a slow read whose turn does not come in time is dropped.

    It waits as long as one slow read may hold the connection, then leaves
    the queue without its turn, which the next slow read of its device still
    gets first. A slow read that names no device, like any other query,
    waits as long as it takes.
    """
    gate, entered, release = TapoKasaGate(), list[str](), asyncio.Event()
    await occupy(gate, TapoKasaPriority.SLOW, "served", entered, owner="served")
    holder = asyncio.create_task(
        occupy(gate, TapoKasaPriority.WRITE, "holder", entered, release)
    )
    await settle()
    dropped = asyncio.create_task(
        occupy(gate, TapoKasaPriority.SLOW, "dropped", entered, owner="dropped")
    )
    anonymous = asyncio.create_task(
        occupy(gate, TapoKasaPriority.SLOW, "anonymous", entered)
    )
    await settle()

    freezer.tick(SLOW_READ_TIMEOUT - 0.1)
    await settle()

    assert not dropped.done()

    freezer.tick(0.2)
    await settle()

    with pytest.raises(TapoKasaDroppedError):
        await dropped
    assert not anonymous.done()
    assert gate.locked

    release.set()
    await asyncio.gather(holder, anonymous)

    assert entered == ["served", "holder", "anonymous"]
    assert not gate.locked

    release.clear()
    holder = asyncio.create_task(
        occupy(gate, TapoKasaPriority.WRITE, "holder", entered, release)
    )
    await settle()
    waiters = [
        asyncio.create_task(
            occupy(gate, TapoKasaPriority.SLOW, name, entered, owner=name)
        )
        for name in ("served", "dropped")
    ]
    await settle()
    release.set()
    await asyncio.gather(holder, *waiters)

    assert entered[-2:] == ["dropped", "served"]


@pytest.mark.parametrize(
    "moment", ["while waiting", "with the release", "once given the gate"]
)
async def test_gate_waiter_cancelled(moment: str) -> None:
    """Test that a query cancelled around its turn never keeps the gate."""
    gate, entered, release = TapoKasaGate(), list[str](), asyncio.Event()
    holder = asyncio.create_task(
        occupy(gate, TapoKasaPriority.STATE, "holder", entered, release)
    )
    await settle()
    cancelled = asyncio.create_task(
        occupy(gate, TapoKasaPriority.WRITE, "cancelled", entered)
    )
    other = asyncio.create_task(occupy(gate, TapoKasaPriority.STATE, "other", entered))
    await settle()

    if moment == "while waiting":
        cancelled.cancel()
        await settle()
        release.set()
    elif moment == "with the release":
        release.set()
        cancelled.cancel()
    else:
        release.set()
        await asyncio.sleep(0)
        cancelled.cancel()
    await asyncio.gather(holder, other)
    await settle()

    assert cancelled.cancelled()
    assert entered == ["holder", "other"]
    assert not gate.locked


async def test_gate_free_after_a_cancelled_waiter_alone() -> None:
    """Test that a waiter cancelled once given the gate frees it when nobody waits."""
    gate, entered, release = TapoKasaGate(), list[str](), asyncio.Event()
    holder = asyncio.create_task(
        occupy(gate, TapoKasaPriority.STATE, "holder", entered, release)
    )
    await settle()
    cancelled = asyncio.create_task(
        occupy(gate, TapoKasaPriority.WRITE, "cancelled", entered)
    )
    await settle()

    release.set()
    await asyncio.sleep(0)
    cancelled.cancel()
    await holder
    await settle()

    assert cancelled.cancelled()
    assert not gate.locked


async def test_write_served_before_waiting_reads() -> None:
    """Test that a write queued during a query runs before the reads queued earlier."""
    device = FakeDevice(responses=CAMERA_RESPONSES)
    transport = FakeTransport(device)
    release = asyncio.Event()
    protocol = TapoKasaProtocol(transport, CAMERA, pause=lambda _: release.wait())
    transport.fail(-40401)

    poll = asyncio.create_task(protocol.async_call("getLedStatus", LED_PARAMS))
    await settle()
    slow = asyncio.create_task(
        protocol.async_call(
            "getLensMaskConfig", MASK_PARAMS, priority=TapoKasaPriority.SLOW
        )
    )
    state = asyncio.create_task(protocol.async_call("getPresetConfig"))
    write = asyncio.create_task(
        protocol.async_call(
            "setLedStatus", {"led": {}}, priority=TapoKasaPriority.WRITE
        )
    )
    await settle()

    assert len(transport.sent) == 1

    release.set()
    await asyncio.gather(poll, slow, state, write, return_exceptions=True)

    assert [methods(request) for request in transport.sent] == [
        ["getLedStatus"],
        ["getLedStatus"],
        ["setLedStatus"],
        ["getPresetConfig"],
        ["getLensMaskConfig"],
    ]
    assert not protocol.gate.locked


async def test_time_limit(freezer: FrozenDateTimeFactory) -> None:
    """Test that a query the device leaves unanswered fails at its limit.

    The limit runs on the clock the freezer moves, never on real time. The
    query fails once, without another attempt, and the session stays for
    the next query.
    """
    protocol, transport, device, pauses = bench(SMART)
    (gate := device.gate("get_device_time")).clear()
    query = asyncio.create_task(
        protocol.async_query(
            calls("get_device_info", "get_device_time"), timeout=DEFAULT_TIMEOUT
        )
    )
    await settle()

    freezer.tick(DEFAULT_TIMEOUT - 0.1)
    await settle()

    assert not query.done()

    freezer.tick(0.2)
    await settle()

    with pytest.raises(TapoKasaTimeoutError):
        await query
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])
    assert not protocol.gate.locked

    gate.set()

    assert await protocol.async_call("get_device_info", timeout=DEFAULT_TIMEOUT) == {
        "model": "D100C"
    }


async def test_time_limit_keeps_batches() -> None:
    """Test that a query out of time keeps the way batches were sent before it."""
    device = FakeDevice(SMART, SMART_RESPONSES)
    transport = FakeTransport(device)
    protocol = TapoKasaProtocol(transport, SMART)
    requests = calls("get_device_info", "get_device_time")

    async def silent(request: JsonObject) -> JsonObject:
        """Fail at once, like a device that let the time of the exchange pass."""
        raise TapoKasaTimeoutError

    # The batch times out, which gives batches up, then the pause before the
    # next attempt outlasts the time limit of the query.
    with (
        patch.object(transport, "async_send", silent),
        pytest.raises(TapoKasaTimeoutError),
    ):
        await protocol.async_query(requests, timeout=0)

    assert transport.resets == 1
    assert protocol._batching.state is None

    await protocol.async_query(requests)

    assert [request["method"] for request in transport.sent] == ["multipleRequest"]


async def test_cancelled_query_keeps_batches() -> None:
    """Test that a query cancelled after giving batches up takes them back."""
    device = FakeDevice(SMART, SMART_RESPONSES)
    transport = FakeTransport(device)
    paused = asyncio.Event()

    async def pause(seconds: float) -> None:
        """Wait until cancelled, once the pause before the next attempt starts."""
        paused.set()
        await asyncio.Event().wait()

    protocol = TapoKasaProtocol(transport, SMART, pause=pause)
    requests = calls("get_device_info", "get_device_time")
    transport.fail(TapoKasaTimeoutError())
    task = asyncio.create_task(protocol.async_query(requests))
    await paused.wait()

    # The batch timed out: the attempt to come goes without batches.
    assert protocol._batching.state is False

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert protocol._batching.state is None
    assert not protocol.gate.locked
    transport.sent.clear()

    await protocol.async_query(requests)

    assert [request["method"] for request in transport.sent] == ["multipleRequest"]


async def test_smart_batches_kept_while_out_of_reach(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a device out of reach neither loses its batches nor blames them.

    Each query times out on its batch, which gives batches up for its next
    attempt, then fails as a whole: batches stay in use and nothing is
    logged about them, however many queries fail in a row. A refusal is
    logged once, by the query that gave batches up and succeeded.
    """
    protocol, transport, _, _ = bench(SMART)
    requests = calls("get_device_info", "get_device_time")
    sent: list[str] = []

    async def silent(request: JsonObject) -> JsonObject:
        """Fail at once, like a device out of reach whose time limit passed."""
        sent.append(request["method"])
        raise TapoKasaTimeoutError

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        with patch.object(transport, "async_send", silent):
            for _ in range(3):
                with pytest.raises(TapoKasaTimeoutError):
                    await protocol.async_query(requests)

        # Only the first failure opens a new session to send the methods alone.
        assert sent == [
            "multipleRequest",
            "get_device_info",
            "multipleRequest",
            "multipleRequest",
        ]
        assert protocol._batching.state is None
        assert not [
            message for message in logged_messages(caplog) if "refused" in message
        ]

        assert len(await protocol.async_query(requests)) == 2
        assert [request["method"] for request in transport.sent] == ["multipleRequest"]
        assert not [
            message for message in logged_messages(caplog) if "refused" in message
        ]

        # A device back in reach that times out on a batch only.
        transport.fail(TapoKasaTimeoutError())
        assert len(await protocol.async_query(requests)) == 2

    assert protocol._batching.state is False
    assert [
        (record.levelno, record.getMessage())
        for record in logged(caplog)
        if "refused" in record.getMessage()
    ] == [
        (
            logging.WARNING,
            "Batches refused by the device, given up for 10 queries or 3600 seconds",
        )
    ]


@pytest.mark.parametrize("dialect", [CAMERA, SMART])
async def test_request_repeated_too_soon(dialect: TapoKasaDialect) -> None:
    """Test that a request refused for coming too soon is sent again once.

    The pause lets the second go by, and the session is not in question.
    """
    protocol, transport, device, pauses = bench(dialect)
    method = "getLedStatus" if dialect is CAMERA else "get_device_info"
    transport.fail(-40109)

    assert await protocol.async_call(method) == device.responses[method]
    assert (len(transport.sent), transport.resets, pauses) == (2, 0, [RETRY_PAUSE])

    transport.fail(-40109, -40109)

    with pytest.raises(TapoKasaRateError) as raised:
        await protocol.async_call(method)

    assert raised.value.code == -40109
    assert (len(transport.sent), transport.resets, pauses) == (
        4,
        0,
        [RETRY_PAUSE] * 2,
    )

    # The repeat does not count among the retries of a lost session.
    transport.fail(-40109, -40401)

    assert await protocol.async_call(method, retries=1) == device.responses[method]
    assert (len(transport.sent), transport.resets) == (7, 1)


@pytest.mark.parametrize(
    ("failure", "error", "resets"),
    [
        (TapoKasaRetryableError(), TapoKasaRetryableError, 1),
        (TapoKasaTimeoutError(), TapoKasaTimeoutError, 1),
        (TapoKasaConnectionError(), TapoKasaConnectionError, 0),
    ],
    ids=["ambiguous failure at the transport", "timeout", "broken"],
)
async def test_write_never_sent_again(
    failure: object, error: type[Exception], resets: int
) -> None:
    """Test that a write which may have reached the device is never sent again.

    Whatever the retries the caller allows, the failure is raised at once; a
    session the failure leaves in doubt is forgotten without a pause, and
    the next write opens a new one.
    """
    protocol, transport, device, pauses = bench()
    transport.fail(failure)

    with pytest.raises(error):
        await protocol.async_call(
            "setLedStatus", {"led": {}}, retries=3, priority=TapoKasaPriority.WRITE
        )

    assert (len(transport.sent), transport.resets, pauses) == (1, resets, [])
    assert not device.writes()

    assert (
        await protocol.async_call(
            "setLedStatus", {"led": {}}, priority=TapoKasaPriority.WRITE
        )
        == {}
    )
    assert len(transport.sent) == 2
    assert len(device.writes()) == 1


@pytest.mark.parametrize(
    ("failure", "error", "resets", "pause"),
    [
        (TapoKasaTimeoutError(), TapoKasaTimeoutError, 1, RETRY_PAUSE),
        (TapoKasaConnectionError(), TapoKasaConnectionError, 0, CONNECTION_PAUSE),
    ],
    ids=["timeout", "broken"],
)
async def test_urgent_read_sent_again(
    failure: object, error: type[Exception], resets: int, pause: float
) -> None:
    """Test that a read of the priority of writes is attempted again like any read.

    Its caller tells it reads: it goes first, and a time limit passed or a
    broken connection repeats it after the pause of a read, while the same
    query taken as a write by its priority is sent once.
    """
    protocol, transport, device, pauses = bench()
    transport.fail(failure)

    assert (
        await protocol.async_call(
            "getLedStatus", priority=TapoKasaPriority.WRITE, write=False
        )
        == device.responses["getLedStatus"]
    )
    assert (len(transport.sent), transport.resets, pauses) == (2, resets, [pause])

    transport.fail(failure)
    with pytest.raises(error):
        await protocol.async_call("getLedStatus", priority=TapoKasaPriority.WRITE)
    assert len(transport.sent) == 3


@pytest.mark.parametrize(
    "failure",
    [-40401, 9999, TapoKasaSessionLostError()],
    ids=["code of an expired session", "code of an unknown session", "transport"],
)
async def test_write_sent_again_for_a_lost_session(failure: object) -> None:
    """Test that a write the device turned down for a lost session is sent again once.

    The device ran nothing: whatever the retries the caller allows, the
    write goes again on a new session after the pause, and the device runs
    it once. A second refusal of the same kind is raised.
    """
    protocol, transport, device, pauses = bench()
    transport.fail(failure)

    assert (
        await protocol.async_call(
            "setLedStatus", {"led": {}}, retries=0, priority=TapoKasaPriority.WRITE
        )
        == {}
    )
    assert (len(transport.sent), transport.resets, pauses) == (2, 1, [RETRY_PAUSE])
    assert len(device.writes()) == 1

    transport.fail(failure, failure)

    with pytest.raises(TapoKasaSessionLostError):
        await protocol.async_call(
            "setLedStatus", {"led": {}}, retries=3, priority=TapoKasaPriority.WRITE
        )

    assert (len(transport.sent), transport.resets) == (4, 3)
    assert pauses == [RETRY_PAUSE] * 2
    assert len(device.writes()) == 1


async def test_write_kept_back_on_an_untried_session() -> None:
    """Test that a write lost with its session waits for a session that served.

    A read whose new session was lost as well leaves that session untried:
    the write that loses its session next is raised without another one,
    the way a poll waits for its next turn.
    """
    protocol, transport, device, pauses = bench()
    transport.fail(-40401, -40401, -40401)

    with pytest.raises(TapoKasaSessionLostError):
        await protocol.async_call("getLedStatus")
    with pytest.raises(TapoKasaSessionLostError):
        await protocol.async_call(
            "setLedStatus", {"led": {}}, priority=TapoKasaPriority.WRITE
        )

    assert (len(transport.sent), transport.resets, pauses) == (3, 3, [RETRY_PAUSE])
    assert not device.writes()


async def test_refused_connection_opened_again() -> None:
    """Test that a connection the device refused is opened again after growing pauses.

    Once a query succeeded on the connection, a read and a write alike are
    attempted again after each pause in turn, on the same session and apart
    from the retries, and the refusal is raised once the pauses are used up.
    """
    protocol, transport, device, pauses = bench()

    assert await protocol.async_call("getLedStatus") == LED_RESULT

    transport.fail(*(TapoKasaRefusedError() for _ in REFUSED_PAUSES))

    assert (
        await protocol.async_call(
            "setLedStatus", {"led": {}}, retries=0, priority=TapoKasaPriority.WRITE
        )
        == {}
    )
    assert (len(transport.sent), transport.resets) == (5, 0)
    assert pauses == list(REFUSED_PAUSES)
    assert len(device.writes()) == 1

    transport.fail(*(TapoKasaRefusedError() for _ in range(len(REFUSED_PAUSES) + 1)))

    with pytest.raises(TapoKasaRefusedError):
        await protocol.async_call("getLedStatus", retries=0)

    assert (len(transport.sent), transport.resets) == (9, 0)
    assert pauses == list(REFUSED_PAUSES) * 2


async def test_refused_connection_before_any_answer() -> None:
    """Test that a refusal fails the query at once until the device answered once.

    A device that refuses the connection before any query succeeded on it
    may be the wrong one, or not listen at all: nothing is attempted again,
    whatever the query and the retries.
    """
    protocol, transport, _, pauses = bench()
    transport.fail(
        TapoKasaTimeoutError(), TapoKasaTimeoutError(), TapoKasaRefusedError()
    )

    with pytest.raises(TapoKasaTimeoutError):
        await protocol.async_call("getLedStatus")
    with pytest.raises(TapoKasaRefusedError):
        await protocol.async_call("getLedStatus", retries=3)

    assert (len(transport.sent), transport.resets, pauses) == (3, 2, [RETRY_PAUSE])


def test_refused_connection_within_the_time_limit() -> None:
    """Test that a refused connection is opened again only within the time limit.

    A pause that would end past the time limit of the query is not taken:
    the refusal is raised, before the time limit runs out.
    """
    loop = ClockLoop()
    pauses: list[float] = []

    async def pause(seconds: float) -> None:
        """Record a pause and move the clock of the event loop past it."""
        pauses.append(seconds)
        loop.now += seconds

    transport = FakeTransport(FakeDevice(CAMERA, CAMERA_RESPONSES))
    protocol = TapoKasaProtocol(transport, CAMERA, pause=pause)
    try:
        assert loop.run_until_complete(protocol.async_call("getLedStatus")) == (
            LED_RESULT
        )

        transport.fail(*(TapoKasaRefusedError() for _ in REFUSED_PAUSES))

        with pytest.raises(TapoKasaRefusedError):
            loop.run_until_complete(protocol.async_call("getLedStatus", timeout=3.5))

        assert (len(transport.sent), pauses, loop.now) == (4, [1.0, 2.0], 3.0)
    finally:
        loop.close()


async def test_write_repeated_after_coming_too_soon() -> None:
    """Test that a write the device refused for coming too soon is sent again once.

    The device ran nothing, so the write goes again after the pause, on the
    same session; a second refusal is raised.
    """
    protocol, transport, device, pauses = bench()
    transport.fail(-40109)

    assert (
        await protocol.async_call(
            "setLedStatus", {"led": {}}, priority=TapoKasaPriority.WRITE
        )
        == {}
    )
    assert (len(transport.sent), transport.resets, pauses) == (2, 0, [RETRY_PAUSE])
    assert len(device.writes()) == 1

    transport.fail(-40109, -40109)

    with pytest.raises(TapoKasaRateError):
        await protocol.async_call(
            "setLedStatus", {"led": {}}, priority=TapoKasaPriority.WRITE
        )

    assert (len(transport.sent), transport.resets) == (4, 0)
    assert len(device.writes()) == 1


# Codes by which a hub refuses a relay, with the class each tells.
RELAY_REFUSALS: Final = [
    (-1001, TapoKasaMethodError),
    (-1002, TapoKasaMethodError),
    (-40106, TapoKasaMethodError),
    (-40210, TapoKasaMethodError),
    (40210, TapoKasaMethodError),
    (-50021, TapoKasaMethodError),
    (-1008, TapoKasaInvalidParamsError),
    (-40209, TapoKasaInvalidParamsError),
    (-1301, TapoKasaChildFailureError),
    (40108, TapoKasaChildFailureError),
    (-40404, TapoKasaDeviceError),
]


@pytest.mark.parametrize(("code", "error"), RELAY_REFUSALS)
@pytest.mark.parametrize("hub_dialect", [CAMERA, SMART])
async def test_relay_refused_by_the_hub(
    hub_dialect: TapoKasaDialect, code: int, error: type[TapoKasaDeviceError]
) -> None:
    """Test the class of each code by which a hub refuses to relay to a child.

    A camera hub puts it under err_code in the result of the relay, a SMART
    hub under error_code. Every method relayed fails with it, the query does
    not.
    """
    child = FakeDevice(SMART, SMART_RESPONSES)
    protocol, transport, hub, pauses = bench(
        hub_dialect, {}, children={CHILD_ID: child}
    )
    hub.refusals[CHILD_ID] = code

    outcomes = await protocol.async_query(
        calls("get_device_info", "get_device_time"),
        child_id=CHILD_ID,
        child_dialect=SMART,
    )

    assert shapes(outcomes) == [
        (error, code, "get_device_info"),
        (error, code, "get_device_time"),
    ]
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])
    assert not child.calls


@pytest.mark.parametrize("code", sorted(LOCKOUT_CODES))
async def test_suspension_code_at_the_top_of_a_relay(code: int) -> None:
    """Test a code of a suspension at the top of a relay, the verdict of the hub on it.

    Every method relayed fails with the code, the hub keeps its session and
    nothing is remembered against its logins.
    """
    child = FakeDevice(SMART, SMART_RESPONSES)
    protocol, transport, _, pauses = bench(SMART, {}, children={CHILD_ID: child})
    transport.fail({"error_code": code})

    outcomes = await protocol.async_query(
        calls("get_device_info", "get_device_time"),
        child_id=CHILD_ID,
        child_dialect=SMART,
    )

    assert shapes(outcomes) == [
        (TapoKasaDeviceError, code, "get_device_info"),
        (TapoKasaDeviceError, code, "get_device_time"),
    ]
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])
    assert suspension(transport._session, transport._origin) is None
    assert not child.calls


@pytest.mark.parametrize("code", sorted(LOCKOUT_CODES))
async def test_suspension_code_at_the_top_of_a_batch_of_relays(code: int) -> None:
    """Test a code of a suspension at the top of the batch of relays of a camera hub.

    It is the verdict of the hub on the relays, as at the top of one relay:
    each relay then goes alone, the hub keeps its session and nothing is
    remembered against its logins.
    """
    child = FakeDevice(SMART, SMART_RESPONSES)
    protocol, transport, _, pauses = bench(CAMERA, {}, children={CHILD_ID: child})
    transport.fail({"error_code": code})

    outcomes = await protocol.async_query(
        calls("get_device_info", "get_device_time"),
        child_id=CHILD_ID,
        child_dialect=SMART,
    )

    assert outcomes == [
        SMART_RESPONSES["get_device_info"],
        SMART_RESPONSES["get_device_time"],
    ]
    assert [len(methods(request)) for request in transport.sent] == [2, 1, 1]
    assert (transport.resets, pauses) == (0, [])
    assert suspension(transport._session, transport._origin) is None


@pytest.mark.parametrize(
    "asked",
    [("get_device_info",), ("get_device_info", "get_device_time")],
    ids=["one method", "two methods"],
)
@pytest.mark.parametrize("hub_dialect", [CAMERA, SMART])
async def test_relay_refused_for_coming_too_soon(
    hub_dialect: TapoKasaDialect, asked: tuple[str, ...]
) -> None:
    """Test a hub refusing every relay to a child for coming too soon.

    The hub ran nothing for the relay, so the query goes again once after the
    pause, on the same session; the second refusal fails it as a whole.
    """
    child = FakeDevice(SMART, SMART_RESPONSES)
    protocol, transport, hub, pauses = bench(
        hub_dialect, {}, children={CHILD_ID: child}
    )
    hub.refusals[CHILD_ID] = -40109

    with pytest.raises(TapoKasaRateError) as raised:
        await protocol.async_query(
            calls(*asked), child_id=CHILD_ID, child_dialect=SMART
        )

    assert (raised.value.code, raised.value.method) == (
        -40109,
        "controlChild" if hub_dialect is CAMERA else "control_child",
    )
    assert (len(transport.sent), transport.resets, pauses) == (2, 0, [RETRY_PAUSE])
    assert not child.calls


@pytest.mark.parametrize(
    ("code", "direct", "relayed"),
    [
        (-1001, TapoKasaDeviceError, TapoKasaMethodError),
        (-1002, TapoKasaMethodError, TapoKasaMethodError),
        (-1008, TapoKasaInvalidParamsError, TapoKasaInvalidParamsError),
        (-1301, TapoKasaChildFailureError, TapoKasaChildFailureError),
        (-40109, TapoKasaRateError, TapoKasaRateError),
        (-2, TapoKasaDeviceError, TapoKasaDeviceError),
    ],
)
async def test_codes_of_a_smart_method(
    code: int, direct: type[TapoKasaDeviceError], relayed: type[TapoKasaDeviceError]
) -> None:
    """Test the class of the code of a method, from a device and through a hub."""
    requests = calls("get_device_info", "get_device_time")
    protocol, _, device, _ = bench(SMART)
    device.set("get_device_time", code)

    assert shapes(await protocol.async_query(requests)) == [
        {"model": "D100C"},
        (direct, code, "get_device_time"),
    ]

    (protocol, _, _, _), child = hub_bench(SMART)
    child.set("get_device_time", code)

    assert shapes(await protocol.async_query(requests, child_id=CHILD_ID)) == [
        {"model": "D100C"},
        (relayed, code, "get_device_time"),
    ]


def camera_relays(*requests: JsonObject) -> JsonObject:
    """Return the batch of a camera hub relaying each request alone to the child."""
    return batch(
        *(
            {
                "method": "controlChild",
                "params": {
                    "childControl": {"device_id": CHILD_ID, "request_data": request}
                },
            }
            for request in requests
        )
    )


def relayed_answer(result: JsonObject) -> JsonObject:
    """Return the element of a camera hub that brings the answer of a SMART child."""
    return {
        "method": "controlChild",
        "result": {"response_data": {"result": result, "error_code": 0}},
        "error_code": 0,
    }


def camera_hub_of_smart_child() -> tuple[Bench, FakeDevice]:
    """Return a request layer on a camera hub with one SMART child, and that child."""
    child = FakeDevice(SMART, SMART_RESPONSES)
    return bench(CAMERA, {}, children={CHILD_ID: child}), child


async def test_smart_child_of_a_camera_hub() -> None:
    """Test a query to a SMART child of a camera hub: one relay per method.

    The relays travel in one batch of the hub, and their answers are paired
    with them by position.
    """
    (protocol, transport, hub, pauses), child = camera_hub_of_smart_child()

    outcomes = await protocol.async_query(
        calls(
            "get_device_info", ("set_device_info", {"device_on": True}), "get_nothing"
        ),
        child_id=CHILD_ID,
        child_dialect=SMART,
        write=True,
    )

    assert shapes(outcomes) == [
        {"model": "D100C"},
        {},
        (TapoKasaMethodError, UNKNOWN_METHOD[SMART], "get_nothing"),
    ]
    assert transport.sent == [
        camera_relays(
            {"method": "get_device_info", "params": None},
            {"method": "set_device_info", "params": {"device_on": True}},
            {"method": "get_nothing", "params": None},
        )
    ]
    assert child.writes() == [FakeCall("set_device_info", {"device_on": True})]
    assert not hub.calls

    # The child merged the write into its information.
    assert await protocol.async_call(
        "get_device_info", child_id=CHILD_ID, child_dialect=SMART
    ) == {"model": "D100C", "device_on": True}
    assert transport.sent[-1] == camera_relays(
        {"method": "get_device_info", "params": None}
    )
    assert (transport.resets, pauses) == (0, [])


@pytest.mark.parametrize(
    ("elements", "resent"),
    [
        ([], ["get_device_info", "get_device_time"]),
        (
            [relayed_answer({"model": "D100C"})],
            ["get_device_info", "get_device_time"],
        ),
        (
            [relayed_answer({"model": "D100C"}), {"method": "getOther", "result": {}}],
            ["get_device_info", "get_device_time"],
        ),
        (
            [relayed_answer({"model": "D100C"}), "text"],
            ["get_device_info", "get_device_time"],
        ),
        (
            [
                {"error_code": 0},
                {
                    "result": {
                        "err_code": 0,
                        "response_data": {
                            "result": {"timestamp": 1797638400},
                            "error_code": 0,
                        },
                    }
                },
            ],
            [],
        ),
    ],
    ids=[
        "no element",
        "elements missing",
        "element naming another method",
        "element not an object",
        "elements without method",
    ],
)
async def test_smart_child_of_a_camera_hub_answered_in_part(
    elements: list[object], resent: list[str]
) -> None:
    """Test that a relay the batch brings nothing back for is sent again alone.

    The elements are only paired with the relays when one element that can
    answer a relay comes back for each: otherwise none tells which relay it
    answers, and every relay is sent again alone.
    """
    (protocol, transport, _, _), _ = camera_hub_of_smart_child()
    transport.fail({"result": {"responses": elements}, "error_code": 0})

    outcomes = await protocol.async_query(
        calls("get_device_info", "get_device_time"),
        child_id=CHILD_ID,
        child_dialect=SMART,
    )

    if elements and not resent:
        assert shapes(outcomes) == [
            (TapoKasaDeviceError, CODE_MISSING, "get_device_info"),
            {"timestamp": 1797638400},
        ]
    else:
        assert outcomes == [{"model": "D100C"}, {"timestamp": 1797638400}]
    assert transport.sent[1:] == [
        camera_relays({"method": method, "params": None}) for method in resent
    ]


@pytest.mark.parametrize(
    "element",
    [
        {"method": "controlChild"},
        {"method": "controlChild", "result": {"response_data": {}}},
        {"result": {"err_code": "none", "response_data": {}}},
        {"result": {"response_data": {"result": {"timestamp": 1797638400}}}},
        relayed_answer({"timestamp": 1797638400})
        | {"result": {"response_data": {"result": {"timestamp": 1797638400}}}},
    ],
    ids=[
        "neither code nor result",
        "result without code",
        "text code",
        "child answer without relay code",
        "child answer without its own code",
    ],
)
async def test_smart_child_of_a_camera_hub_element_unreadable(
    element: JsonObject,
) -> None:
    """Test that an element of a camera hub that carries no code fails the query.

    The element is paired with its relay, but nothing tells whether the hub
    relayed it, or what the child answered: the query fails as unreadable
    and nothing is sent again.
    """
    (protocol, transport, _, _), _ = camera_hub_of_smart_child()
    transport.fail(
        {
            "result": {"responses": [relayed_answer({"model": "D100C"}), element]},
            "error_code": 0,
        }
    )

    with pytest.raises(TapoKasaResponseError):
        await protocol.async_query(
            calls("get_device_info", "get_device_time"),
            child_id=CHILD_ID,
            child_dialect=SMART,
        )

    assert len(transport.sent) == 1


@pytest.mark.parametrize(
    ("info", "reverse", "expected", "resent"),
    [
        (
            {"device_id": CHILD_ID, "model": "D100C"},
            False,
            [{"device_id": CHILD_ID, "model": "D100C"}, {"timestamp": 1797638400}],
            [],
        ),
        (
            {"device_id": CHILD_ID, "model": "D100C"},
            True,
            [{"device_id": CHILD_ID, "model": "D100C"}, {"timestamp": 1797638400}],
            ["get_device_info", "get_device_time"],
        ),
        (
            {"model": "D100C"},
            True,
            [{"timestamp": 1797638400}, {"model": "D100C"}],
            [],
        ),
    ],
    ids=["identity in place", "identity misplaced", "nothing named"],
)
async def test_smart_child_of_a_camera_hub_answered_in_reverse_order(
    info: JsonObject, reverse: bool, expected: list[JsonObject], resent: list[str]
) -> None:
    """Test the relays of one SMART child that its camera hub answers in any order.

    The answer of the identity read names the child: at the position of
    another read, it proves the answers out of order, so none is paired and
    each relay is sent again alone. Answers that name nothing cannot be told
    apart, so the reads get the answers at their positions, whatever their
    order.
    """
    (protocol, transport, hub, pauses), child = camera_hub_of_smart_child()
    child.set("get_device_info", info)
    hub.reverse = reverse

    outcomes = await protocol.async_query(
        calls("get_device_info", "get_device_time"),
        child_id=CHILD_ID,
        child_dialect=SMART,
    )

    assert outcomes == expected
    assert transport.sent == [
        camera_relays(
            {"method": "get_device_info", "params": None},
            {"method": "get_device_time", "params": None},
        ),
        *(camera_relays({"method": method, "params": None}) for method in resent),
    ]
    assert (transport.resets, pauses) == (0, [])


async def test_smart_child_of_a_camera_hub_refused_batch() -> None:
    """Test the codes at the top of the batch of a camera hub relaying to a child.

    A code the hub answers for the batch as a whole sends every relay again
    alone; a code telling the session is lost renews it.
    """
    (protocol, transport, _, pauses), _ = camera_hub_of_smart_child()
    requests = calls("get_device_info", "get_device_time")
    transport.fail(-40106)

    assert await protocol.async_query(
        requests, child_id=CHILD_ID, child_dialect=SMART
    ) == [{"model": "D100C"}, {"timestamp": 1797638400}]
    assert len(transport.sent) == 3

    transport.fail(-40401)

    assert await protocol.async_query(
        requests, child_id=CHILD_ID, child_dialect=SMART
    ) == [{"model": "D100C"}, {"timestamp": 1797638400}]
    assert (len(transport.sent), transport.resets, pauses) == (5, 1, [RETRY_PAUSE])


@pytest.mark.parametrize(
    ("refused", "expected", "resent"),
    [
        (
            False,
            [
                (TapoKasaDeviceError, CODE_NOT_QUERIED, "set_device_info"),
                (TapoKasaDeviceError, CODE_NOT_QUERIED, "get_device_info"),
            ],
            [],
        ),
        (
            True,
            [
                (TapoKasaMethodError, -40106, "set_device_info"),
                (TapoKasaMethodError, -40106, "get_device_info"),
            ],
            [],
        ),
    ],
    ids=["answers out of order", "batch refused"],
)
async def test_smart_child_of_a_camera_hub_write_left_unanswered(
    refused: bool, expected: list[object], resent: list[str]
) -> None:
    """Test that a write the camera hub of a SMART child may have run is not sent again.

    The hub took the batch and relayed the write, but its answers come back
    out of order, so none can be paired: each relay fails as left
    unanswered rather than reach the child a second time. A batch the hub
    refuses as a whole gives each relay its refusal: a write never goes in
    another request than its batch.
    """
    (protocol, transport, hub, pauses), child = camera_hub_of_smart_child()
    child.set("get_device_info", {"device_id": CHILD_ID, "model": "D100C"})
    hub.reverse = True
    if refused:
        transport.fail(-40106)

    outcomes = await protocol.async_query(
        calls(("set_device_info", {"device_on": True}), "get_device_info"),
        child_id=CHILD_ID,
        child_dialect=SMART,
        priority=TapoKasaPriority.WRITE,
    )

    assert shapes(outcomes) == expected
    assert child.writes() == (
        [] if refused else [FakeCall("set_device_info", {"device_on": True})]
    )
    assert transport.sent[1:] == [
        camera_relays(
            {"method": method, "params": {"device_on": True} if index == 0 else None}
        )
        for index, method in enumerate(resent)
    ]
    assert (transport.resets, pauses) == (0, [])


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (
            -40109,
            [
                (TapoKasaRateError, -40109, "set_device_info"),
                (TapoKasaRateError, -40109, "set_led_info"),
            ],
        ),
        (
            {
                "result": {
                    "responses": [
                        relayed_answer({}),
                        {
                            "method": "controlChild",
                            "result": {"err_code": -40109},
                            "error_code": 0,
                        },
                    ]
                },
                "error_code": 0,
            },
            [{}, (TapoKasaRateError, -40109, "set_led_info")],
        ),
        (
            {
                "result": {
                    "responses": [
                        relayed_answer({}),
                        {
                            "method": "controlChild",
                            "error_code": -40109,
                        },
                    ]
                },
                "error_code": 0,
            },
            [{}, (TapoKasaRateError, -40109, "set_led_info")],
        ),
    ],
    ids=["batch too soon", "relay too soon", "relay too soon at its top"],
)
async def test_smart_child_of_a_camera_hub_write_too_soon(
    answer: FakeResponse, expected: list[object]
) -> None:
    """Test that a write of several methods refused for coming too soon is not repeated.

    The batch of the hub carries every relay of the write, and any of them
    may have run: the refusal is the outcome of its method, and nothing is
    sent again, even after a pause.
    """
    (protocol, transport, _, pauses), child = camera_hub_of_smart_child()
    transport.fail(answer)

    outcomes = await protocol.async_query(
        calls(("set_device_info", {"device_on": True}), ("set_led_info", {})),
        child_id=CHILD_ID,
        child_dialect=SMART,
        priority=TapoKasaPriority.WRITE,
    )

    assert shapes(outcomes) == expected
    assert (len(transport.sent), transport.resets, pauses) == (1, 0, [])
    assert not child.wire


# Codes a camera hub can answer at the top of a batch or for one relay.
HUB_CODES: Final = st.sampled_from(
    [0, -40109, -40106, -40210, 40210, -1001, 1200, -40401, 9999, -1501]
)

# Elements a camera hub can answer a batch of relays with.
HUB_ELEMENTS: Final = st.lists(
    st.one_of(
        HUB_CODES.map(
            lambda code: {
                "method": "controlChild",
                "result": {"err_code": code},
                "error_code": 0,
            }
        ),
        HUB_CODES.map(lambda code: {"method": "controlChild", "error_code": code}),
        st.just(relayed_answer({})),
        st.just({"method": "controlChild"}),
        st.none() | st.integers() | st.text(max_size=3),
    ),
    max_size=3,
)


@given(HUB_CODES, HUB_ELEMENTS)
def test_relayed_write_of_several_methods_sent_once(
    code: int, elements: list[object]
) -> None:
    """Test that a write of several methods to a SMART child of a camera hub goes once.

    Whatever the hub answers, a refusal of the whole batch or of one relay,
    for coming too soon included, answers out of place or no answer the
    client can read, the batch that carries the write is the only request
    sent, and no pause precedes another attempt. A hub that turns the whole
    batch down for a lost session ran none of it: the batch goes again
    once, on a new session after the pause.
    """
    (protocol, transport, _, pauses), _ = camera_hub_of_smart_child()
    transport.fail({"result": {"responses": elements}, "error_code": code})
    query = protocol.async_query(
        calls(("set_device_info", {"device_on": True}), ("set_led_info", {})),
        child_id=CHILD_ID,
        child_dialect=SMART,
        priority=TapoKasaPriority.WRITE,
    )

    try:
        outcomes = asyncio.run(query)
    except TapoKasaError:
        pass
    else:
        assert len(outcomes) == 2

    assert (len(transport.sent), pauses) == (
        (2, [RETRY_PAUSE]) if code in SESSION_CODES else (1, [])
    )


async def test_relayed_write_refused_for_coming_too_soon() -> None:
    """Test a write the hub refused to relay for coming too soon: sent again once.

    The hub ran nothing for the relay, so the write goes again after the
    pause, on the same session, and the child runs it once.
    """
    (protocol, transport, _, pauses), child = camera_hub_of_smart_child()
    transport.fail(
        {
            "result": {
                "responses": [
                    {
                        "method": "controlChild",
                        "result": {"err_code": -40109},
                        "error_code": 0,
                    }
                ]
            },
            "error_code": 0,
        }
    )

    assert (
        await protocol.async_call(
            "set_device_info",
            {"device_on": True},
            child_id=CHILD_ID,
            child_dialect=SMART,
            priority=TapoKasaPriority.WRITE,
        )
        == {}
    )
    assert transport.sent[0] == transport.sent[1]
    assert (len(transport.sent), transport.resets, pauses) == (2, 0, [RETRY_PAUSE])
    assert child.writes() == [FakeCall("set_device_info", {"device_on": True})]


def relayed_methods(transport: FakeTransport) -> list[str]:
    """Return the method each request sent asks the child, through a SMART hub."""
    return [request["params"]["requestData"]["method"] for request in transport.sent]


async def test_smart_child_refusing_batches(caplog: pytest.LogCaptureFixture) -> None:
    """Test a SMART child that does not take batches: its methods go alone a while.

    Batches are tried again after ten queries, then after twenty once
    refused again, and the warning is only logged for the first refusal.
    """
    (protocol, transport, _, pauses), child = hub_bench(SMART)
    child.set("multipleRequest", UNKNOWN_METHOD[SMART])
    requests = calls("get_device_info", "get_device_time")
    results = [{"model": "D100C"}, {"timestamp": 1797638400}]
    alone = ["get_device_info", "get_device_time"]

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        assert await protocol.async_query(requests, child_id=CHILD_ID) == results
        assert relayed_methods(transport) == ["multipleRequest", *alone]
        transport.sent.clear()

        for _ in range(10):
            assert await protocol.async_query(requests, child_id=CHILD_ID) == results

        assert relayed_methods(transport) == alone * 10
        transport.sent.clear()

        assert await protocol.async_query(requests, child_id=CHILD_ID) == results
        assert relayed_methods(transport) == ["multipleRequest", *alone]

    assert [
        (record.levelno, record.getMessage())
        for record in logged(caplog)
        if "refused" in record.getMessage()
    ] == [
        (
            logging.WARNING,
            "Batches relayed to a child refused by the device, "
            "given up for 10 queries or 3600 seconds",
        ),
        (
            logging.DEBUG,
            "Batches relayed to a child refused by the device, "
            "given up for 20 queries or 7200 seconds",
        ),
    ]
    assert (transport.resets, pauses) == (0, [])

    # Once the child takes batches again, they stay in use.
    child.set("multipleRequest", 0)
    for _ in range(20):
        await protocol.async_query(requests, child_id=CHILD_ID)
    transport.sent.clear()

    assert await protocol.async_query(requests, child_id=CHILD_ID) == results
    assert await protocol.async_query(requests, child_id=CHILD_ID) == results
    assert relayed_methods(transport) == ["multipleRequest"] * 2


async def test_smart_child_batches_tried_again_in_time() -> None:
    """Test that batches given up for a child are tried again after an hour."""
    (protocol, transport, _, _), child = hub_bench(SMART)
    child.set("multipleRequest", [UNKNOWN_METHOD[SMART], 0])
    requests = calls("get_device_info", "get_device_time")

    with patch.object(protocol_module, "monotonic", return_value=1000.0) as clock:
        await protocol.async_query(requests, child_id=CHILD_ID)
        clock.return_value = 4599.0
        await protocol.async_query(requests, child_id=CHILD_ID)
        clock.return_value = 4600.0
        await protocol.async_query(requests, child_id=CHILD_ID)

    assert relayed_methods(transport) == [
        "multipleRequest",
        "get_device_info",
        "get_device_time",
        "get_device_info",
        "get_device_time",
        "multipleRequest",
    ]


async def test_smart_child_batches_kept_when_the_query_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a query of a child that fails keeps the batches relayed to it.

    The child answers the batch with nothing, not even a code, so that its
    methods then go alone, and the first of them runs out of time: the next
    query sends a batch again, and nothing is logged about the batches.
    """
    (protocol, transport, _, _), _ = hub_bench(SMART)
    requests = calls("get_device_info", "get_device_time")
    transport.fail(SILENT_BATCH_ANSWERS[0], TapoKasaTimeoutError())

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        with pytest.raises(TapoKasaTimeoutError):
            await protocol.async_query(requests, child_id=CHILD_ID)

        assert protocol._inner[CHILD_ID].state is None

        assert await protocol.async_query(requests, child_id=CHILD_ID) == [
            {"model": "D100C"},
            {"timestamp": 1797638400},
        ]

    assert relayed_methods(transport) == [
        "multipleRequest",
        "get_device_info",
        "multipleRequest",
    ]
    assert protocol._inner[CHILD_ID].state is True
    assert not [message for message in logged_messages(caplog) if "refused" in message]


async def test_camera_child_refusing_a_batch_keeps_batches() -> None:
    """Test that a camera child refusing one batch gets batches all the same.

    Its methods go alone this time, as cameras never give batches up.
    """
    (protocol, transport, _, _), child = hub_bench()
    child.set("multipleRequest", [UNKNOWN_METHOD[CAMERA], 0])
    requests = calls(("getLedStatus", LED_PARAMS), ("getLensMaskConfig", MASK_PARAMS))

    assert await protocol.async_query(requests, child_id=CHILD_ID) == [
        LED_RESULT,
        MASK_RESULT,
    ]
    assert await protocol.async_query(requests, child_id=CHILD_ID) == [
        LED_RESULT,
        MASK_RESULT,
    ]
    assert [
        request["params"]["requests"][0]["params"]["childControl"]["request_data"][
            "method"
        ]
        for request in transport.sent
    ] == [
        "multipleRequest",
        "getLedStatus",
        "getLensMaskConfig",
        "multipleRequest",
    ]


async def test_smart_batches_tried_again() -> None:
    """Test that batches given up for a device are tried again after ten queries."""
    protocol, transport, device, _ = bench(SMART)
    device.set("multipleRequest", [-1003, 0])
    requests = calls("get_device_info", "get_device_time")

    for _ in range(13):
        await protocol.async_query(requests)

    # The query that met the refusal sent a batch: it does not count among
    # the ten, as for a child.
    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        *["get_device_info", "get_device_time"] * 11,
        "multipleRequest",
        "multipleRequest",
    ]


def refusal_row(subject: str) -> list[tuple[int, str]]:
    """Return the records of a first refusal of batches and of the next in its row."""
    return [
        (
            level,
            f"{subject} refused by the device, "
            f"given up for {queries} queries or {queries * 360} seconds",
        )
        for level, queries in ((logging.WARNING, 10), (logging.DEBUG, 20))
    ]


def batch_records(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str]]:
    """Return the level and message of each record about batches given up or back."""
    return [
        (record.levelno, message)
        for record in logged(caplog)
        if (message := record.getMessage()).startswith("Batches")
    ]


async def test_smart_batch_failed_as_a_whole_when_tried_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a batch the device fails to run as a whole neither takes nor refuses.

    Batches given up after a refusal are tried again after ten queries. A
    batch the device then fails to run as a whole sends its methods alone
    and keeps the refusal counted before, and batches are tried again at
    the next query: its refusal is the second of the row, logged at debug
    level with the doubled wait.
    """
    protocol, transport, device, pauses = bench(SMART)
    device.set("multipleRequest", [-1003, 1200, -1003])
    requests = calls("get_device_info", "get_device_time")
    alone = ["get_device_info", "get_device_time"]

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        for _ in range(13):
            assert await protocol.async_query(requests) == [
                {"model": "D100C"},
                {"timestamp": 1797638400},
            ]

    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        *alone * 11,
        "multipleRequest",
        *alone,
        "multipleRequest",
        *alone,
    ]
    assert batch_records(caplog) == refusal_row("Batches")
    assert protocol._batching.state is False
    assert (transport.resets, pauses) == (0, [])


@pytest.mark.parametrize(
    ("answers", "refusal", "error", "code"),
    [
        (
            [UNKNOWN_METHOD[SMART]],
            {"error_code": -1301},
            TapoKasaChildFailureError,
            -1301,
        ),
        (
            [UNKNOWN_METHOD[SMART], -1008, UNKNOWN_METHOD[SMART]],
            None,
            TapoKasaInvalidParamsError,
            -1008,
        ),
    ],
    ids=["relay refused by the hub", "batch answered with a code by the child"],
)
async def test_smart_child_batch_failed_as_a_whole_when_tried_again(
    answers: list[FakeResponse],
    refusal: JsonObject | None,
    error: type[TapoKasaDeviceError],
    code: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a relayed batch failed as a whole neither takes nor refuses batches.

    Batches given up for a child that refused one are tried again after ten
    queries. A relay of the batch that the hub refuses, or a batch the child
    answers with a code alone, gives each method that refusal and keeps the
    refusal counted before: the next refusal of the child is the second of
    the row, logged at debug level with the doubled wait.
    """
    (protocol, transport, _, pauses), child = hub_bench(SMART)
    child.set("multipleRequest", answers)
    requests = calls("get_device_info", "get_device_time")
    alone = ["get_device_info", "get_device_time"]

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        for _ in range(11):
            await protocol.async_query(requests, child_id=CHILD_ID)
        if refusal is not None:
            transport.fail(refusal)
        outcomes = await protocol.async_query(requests, child_id=CHILD_ID)
        await protocol.async_query(requests, child_id=CHILD_ID)

    assert shapes(outcomes) == [
        (error, code, "get_device_info"),
        (error, code, "get_device_time"),
    ]
    assert relayed_methods(transport) == [
        "multipleRequest",
        *alone * 11,
        "multipleRequest",
        "multipleRequest",
        *alone,
    ]
    assert batch_records(caplog) == refusal_row("Batches relayed to a child")
    assert protocol._inner[CHILD_ID].state is False
    assert (transport.resets, pauses) == (0, [])


async def test_camera_child_batch_failed_as_a_whole_when_tried_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a camera child failing a batch as a whole neither takes nor refuses.

    Batches the hub refused to relay to the camera are tried again after
    ten queries. A batch the camera then fails to run as a whole sends its
    methods alone and keeps the refusal of the hub counted before: the next
    refusal of the hub is the second of the row, logged at debug level with
    the doubled wait.
    """
    (protocol, transport, _, pauses), child = hub_bench()
    child.set("multipleRequest", 1200)
    requests = calls(("getLedStatus", LED_PARAMS), ("getLensMaskConfig", MASK_PARAMS))
    alone = ["getLedStatus", "getLensMaskConfig"]

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        transport.fail(relay_refused(CODE_PROTOCOL_FORMAT))
        for _ in range(12):
            assert await protocol.async_query(requests, child_id=CHILD_ID) == [
                LED_RESULT,
                MASK_RESULT,
            ]
        transport.fail(relay_refused(CODE_PROTOCOL_FORMAT))
        assert await protocol.async_query(requests, child_id=CHILD_ID) == [
            LED_RESULT,
            MASK_RESULT,
        ]

    assert relayed_camera_methods(transport) == [
        "multipleRequest",
        *alone * 11,
        "multipleRequest",
        *alone,
        "multipleRequest",
        *alone,
    ]
    assert batch_records(caplog) == refusal_row("Batches relayed to a child")
    assert protocol._inner[CHILD_ID].state is False
    assert (transport.resets, pauses) == (0, [])


def test_batches_given_up_longer_each_refusal(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that each refusal in a row doubles how long batches are given up.

    The wait never goes beyond a day, and a batch the device takes starts
    over.
    """
    fallback = protocol_module._Fallback(subject="Batches")

    assert fallback.state is None

    with (
        patch.object(protocol_module, "monotonic", return_value=0.0),
        caplog.at_level(logging.DEBUG, protocol_module.__name__),
    ):
        for _ in range(7):
            before = replace(fallback)
            fallback.refused()
            fallback.announce(before)

    assert [(record.levelno, record.getMessage()) for record in logged(caplog)] == [
        (
            logging.WARNING if queries == 10 else logging.DEBUG,
            f"Batches refused by the device, given up for {queries} queries "
            f"or {queries * 360} seconds",
        )
        for queries in (10, 20, 40, 80, 160, 240, 240)
    ]

    for _ in range(239):
        fallback.succeeded()

    with patch.object(protocol_module, "monotonic", return_value=0.0):
        assert fallback.state is False
        assert not fallback.preferred()
        fallback.succeeded()
        assert fallback.state is True
        assert fallback.preferred()

    fallback.worked()

    assert (fallback.state, fallback.refusals, fallback.until) == (True, 0, None)

    # Queries without batches only count while batches are given up.
    fallback.succeeded()
    assert fallback.successes == 240


def smart_children(count: int) -> dict[str, FakeDevice]:
    """Return SMART children telling their position, by synthetic identifier."""
    return {
        f"CHILD{index:034}": FakeDevice(SMART, {"get_device_info": {"index": index}})
        for index in range(count)
    }


@pytest.mark.parametrize(
    ("dialect", "sizes"), [(SMART, [5, 2]), (CAMERA, [7])], ids=["smart", "camera"]
)
async def test_children_queried_together(
    dialect: TapoKasaDialect, sizes: list[int]
) -> None:
    """Test relays to several SMART children sharing batches of their hub."""
    kids = smart_children(7)
    protocol, transport, hub, pauses = bench(dialect, {}, children=kids)

    assert protocol.children_batching is None

    outcomes = await protocol.async_query_children(
        dict.fromkeys(kids, TapoKasaRequest(method="get_device_info")),
        priority=TapoKasaPriority.EVENT,
    )

    assert outcomes == {
        child_id: {"index": index} for index, child_id in enumerate(kids)
    }
    assert [len(methods(request)) for request in transport.sent] == sizes
    if dialect is SMART:
        assert [
            (item["method"], item["params"]["device_id"])
            for request in transport.sent
            for item in request["params"]["requests"]
        ] == [("control_child", child_id) for child_id in kids]
    else:
        assert transport.sent == [
            batch(
                *(
                    {
                        "method": "controlChild",
                        "params": {
                            "childControl": {
                                "device_id": child_id,
                                "request_data": {
                                    "method": "get_device_info",
                                    "params": None,
                                },
                            }
                        },
                    }
                    for child_id in kids
                )
            )
        ]
    assert protocol.children_batching is True
    assert (transport.resets, pauses) == (0, [])
    assert not hub.calls


async def test_one_child_queried() -> None:
    """Test that a single child gets its relay alone, and an empty query nothing."""
    kids = smart_children(1)
    protocol, transport, _, _ = bench(SMART, {}, children=kids)

    assert (
        await protocol.async_query_children({}, priority=TapoKasaPriority.EVENT) == {}
    )
    assert not transport.sent

    assert await protocol.async_query_children(
        dict.fromkeys(kids, TapoKasaRequest(method="get_device_info")),
        priority=TapoKasaPriority.EVENT,
    ) == {next(iter(kids)): {"index": 0}}
    assert [plain(request)["method"] for request in transport.sent] == ["control_child"]
    assert protocol.children_batching is None


async def test_children_refused_together(caplog: pytest.LogCaptureFixture) -> None:
    """Test a hub refusing relays to several children in one batch.

    Each child then gets a request of its own, until ten queries succeeded
    that way; a refusal by the hub of the relay itself is the outcome of the
    child.
    """
    kids = smart_children(3)
    protocol, transport, hub, _ = bench(SMART, {}, children=kids)
    hub.refusals[next(iter(kids))] = -1301
    requests = dict.fromkeys(kids, TapoKasaRequest(method="get_device_info"))
    expected = {
        child_id: {"index": index} for index, child_id in enumerate(kids) if index
    }
    transport.fail(UNKNOWN_METHOD[SMART])

    with caplog.at_level(logging.WARNING, protocol_module.__name__):
        outcomes = await protocol.async_query_children(
            requests, priority=TapoKasaPriority.EVENT
        )

    assert shapes([*outcomes.values()]) == [
        (TapoKasaChildFailureError, -1301, "get_device_info"),
        *expected.values(),
    ]
    assert [plain(request)["method"] for request in transport.sent] == [
        "multipleRequest",
        *["control_child"] * 3,
    ]
    assert protocol.children_batching is False
    assert logged_messages(caplog) == [
        "Batches of relays to several children refused by the device, "
        "given up for 10 queries or 3600 seconds"
    ]
    transport.sent.clear()

    for _ in range(10):
        assert protocol.children_batching is False
        await protocol.async_query_children(requests, priority=TapoKasaPriority.EVENT)

    assert [plain(request)["method"] for request in transport.sent] == [
        "control_child"
    ] * 30
    # The next query of several children is due to share a batch again.
    assert protocol.children_batching is True
    transport.sent.clear()

    outcomes = await protocol.async_query_children(
        requests, priority=TapoKasaPriority.EVENT
    )

    assert shapes([*outcomes.values()])[1:] == [*expected.values()]
    assert [plain(request)["method"] for request in transport.sent] == [
        "multipleRequest"
    ]
    assert protocol.children_batching is True


@pytest.mark.parametrize("code", sorted(LOCKOUT_CODES))
async def test_children_suspension_code_at_the_top(code: int) -> None:
    """Test a code of a suspension at the top of a batch of relays to several children.

    It is the verdict of the hub on the relays, as at the top of one relay:
    each child then gets a request of its own, the hub keeps its session
    and nothing is remembered against its logins.
    """
    kids = smart_children(3)
    protocol, transport, _, _ = bench(SMART, {}, children=kids)
    transport.fail({"error_code": code})

    outcomes = await protocol.async_query_children(
        dict.fromkeys(kids, TapoKasaRequest(method="get_device_info")),
        priority=TapoKasaPriority.EVENT,
    )

    assert outcomes == {
        child_id: {"index": index} for index, child_id in enumerate(kids)
    }
    assert [plain(request)["method"] for request in transport.sent] == [
        "multipleRequest",
        *["control_child"] * 3,
    ]
    assert transport.resets == 0
    assert suspension(transport._session, transport._origin) is None


async def test_children_batches_kept_when_the_query_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a query of several children that fails keeps their shared batch.

    The hub answers the shared batch without an element for each relay,
    which gives shared batches up for the relays then sent alone, and the
    first of them runs out of time: the query fails, its children share a
    batch again at the next query, and nothing is logged about the batches.
    """
    kids = smart_children(2)
    protocol, transport, _, _ = bench(SMART, {}, children=kids)
    requests = dict.fromkeys(kids, TapoKasaRequest(method="get_device_info"))
    transport.fail(
        {"result": {"responses": []}, "error_code": 0}, TapoKasaTimeoutError()
    )

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        with pytest.raises(TapoKasaTimeoutError):
            await protocol.async_query_children(
                requests, priority=TapoKasaPriority.EVENT
            )

        assert protocol.children_batching is None
        transport.sent.clear()

        assert await protocol.async_query_children(
            requests, priority=TapoKasaPriority.EVENT
        ) == {child_id: {"index": index} for index, child_id in enumerate(kids)}

    assert [plain(request)["method"] for request in transport.sent] == [
        "multipleRequest"
    ]
    assert protocol.children_batching is True
    assert not [message for message in logged_messages(caplog) if "refused" in message]


# Warning logged when a hub first refuses relays to several children in one
# batch.
CHILDREN_REFUSED_LOG: Final = (
    logging.WARNING,
    "Batches of relays to several children refused by the device, "
    "given up for 10 queries or 3600 seconds",
)


@pytest.mark.parametrize(
    "refusal",
    [
        UNKNOWN_METHOD[SMART],
        {
            "result": {
                "responses": [
                    {
                        "method": "control_child",
                        "result": {
                            "responseData": {"result": {"index": 0}, "error_code": 0}
                        },
                        "error_code": 0,
                    },
                    {"method": "control_child", "error_code": UNKNOWN_METHOD[SMART]},
                ]
            },
            "error_code": 0,
        },
    ],
    ids=["batch refused", "relay refused in the batch"],
)
async def test_children_refusal_kept_when_the_query_fails(
    refusal: int | JsonObject, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a shared batch the hub refused by a code stays given up.

    The relay then sent alone runs out of time, which fails the query: the
    hub answered the shared batch all the same, so its refusal is logged
    once and kept, and the next query sends one relay per child at once.
    """
    kids = smart_children(2)
    protocol, transport, _, pauses = bench(SMART, {}, children=kids)
    requests = dict.fromkeys(kids, TapoKasaRequest(method="get_device_info"))
    transport.fail(refusal, TapoKasaTimeoutError())

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        with pytest.raises(TapoKasaTimeoutError):
            await protocol.async_query_children(
                requests, priority=TapoKasaPriority.EVENT
            )

        assert protocol.children_batching is False
        transport.sent.clear()

        assert await protocol.async_query_children(
            requests, priority=TapoKasaPriority.EVENT
        ) == {child_id: {"index": index} for index, child_id in enumerate(kids)}

    assert [plain(request)["method"] for request in transport.sent] == [
        "control_child"
    ] * 2
    assert protocol.children_batching is False
    assert [
        (record.levelno, record.getMessage())
        for record in logged(caplog)
        if "refused" in record.getMessage()
    ] == [CHILDREN_REFUSED_LOG]
    assert (transport.resets, pauses) == (0, [])


async def test_children_refusal_kept_when_the_query_runs_out_of_time(
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a shared batch refused by the hub, whose relays sent alone outlast the limit.

    One relay per child takes longer than one batch: the query runs out of
    time once the refusal is known, and the next query of the children
    sends one relay per child at once, without the batch the hub refused.
    """
    kids = smart_children(3)
    protocol, transport, _, _ = bench(SMART, {}, children=kids)
    requests = dict.fromkeys(kids, TapoKasaRequest(method="get_device_info"))
    deliver, release, last = transport.async_send, asyncio.Event(), [*kids][-1]

    async def slow_relay(request: JsonObject) -> JsonObject:
        """Hold the relay sent alone to the last child until released."""
        if request["params"].get("device_id") == last:
            await release.wait()
        return await deliver(request)

    transport.fail(UNKNOWN_METHOD[SMART])
    with patch.object(transport, "async_send", slow_relay):
        query = asyncio.create_task(
            protocol.async_query_children(
                requests, priority=TapoKasaPriority.EVENT, timeout=SLOW_READ_TIMEOUT
            )
        )
        await settle()
        freezer.tick(SLOW_READ_TIMEOUT + 0.1)
        await settle()

        with pytest.raises(TapoKasaTimeoutError):
            await query

    assert protocol.children_batching is False

    assert await protocol.async_query_children(
        requests, priority=TapoKasaPriority.EVENT, timeout=SLOW_READ_TIMEOUT
    ) == {child_id: {"index": index} for index, child_id in enumerate(kids)}
    assert [relayed_children(request) for request in transport.sent] == [
        [*kids],
        *([child_id] for child_id in [*kids][:2]),
        *([child_id] for child_id in kids),
    ]
    assert not protocol.gate.locked


async def test_children_refused_in_the_first_of_several_batches() -> None:
    """Test that the first shared batch the hub refuses ends the shared batches.

    The relays to seven SMART children take two batches: the hub refuses
    the first, and every child then gets a relay of its own, without the
    second batch.
    """
    kids = smart_children(7)
    protocol, transport, _, _ = bench(SMART, {}, children=kids)
    transport.fail(UNKNOWN_METHOD[SMART])

    outcomes = await protocol.async_query_children(
        dict.fromkeys(kids, TapoKasaRequest(method="get_device_info")),
        priority=TapoKasaPriority.EVENT,
    )

    assert outcomes == {
        child_id: {"index": index} for index, child_id in enumerate(kids)
    }
    assert [relayed_children(request) for request in transport.sent] == [
        [*kids][:5],
        *([child_id] for child_id in kids),
    ]
    assert protocol.children_batching is False


async def test_children_batches_tried_again_after_queries_of_one_child() -> None:
    """Test that queries relayed to one child at a time bring shared batches back.

    A caller that relays to one child at a time while the hub refuses shared
    batches counts towards trying them again: after ten such queries, the
    next query of several children shares a batch of the hub again.
    """
    kids = smart_children(2)
    protocol, transport, _, _ = bench(SMART, {}, children=kids)
    request = TapoKasaRequest(method="get_device_info")
    expected = {child_id: {"index": index} for index, child_id in enumerate(kids)}
    transport.fail(UNKNOWN_METHOD[SMART])

    assert (
        await protocol.async_query_children(
            dict.fromkeys(kids, request), priority=TapoKasaPriority.EVENT
        )
        == expected
    )

    for index in range(10):
        assert protocol.children_batching is False
        child_id = [*kids][index % 2]
        assert await protocol.async_query_children(
            {child_id: request}, priority=TapoKasaPriority.EVENT
        ) == {child_id: expected[child_id]}

    assert protocol.children_batching is True
    transport.sent.clear()

    assert (
        await protocol.async_query_children(
            dict.fromkeys(kids, request), priority=TapoKasaPriority.EVENT
        )
        == expected
    )
    assert [plain(request)["method"] for request in transport.sent] == [
        "multipleRequest"
    ]
    assert protocol.children_batching is True


async def test_children_batches_not_tried_again_after_reads_of_one_child() -> None:
    """Test that the reads of one child leave shared batches given up.

    Only queries of children made without a shared batch count towards
    trying shared batches again, not the queries relayed to one child for
    its own reads.
    """
    kids = smart_children(2)
    protocol, transport, _, _ = bench(SMART, {}, children=kids)
    request = TapoKasaRequest(method="get_device_info")
    transport.fail(UNKNOWN_METHOD[SMART])

    await protocol.async_query_children(
        dict.fromkeys(kids, request), priority=TapoKasaPriority.EVENT
    )
    for index in range(20):
        assert await protocol.async_call(
            "get_device_info", child_id=[*kids][index % 2]
        ) == {"index": index % 2}

    assert protocol.children_batching is False


async def test_children_batches_due_again_in_time() -> None:
    """Test that shared batches given up are due again after an hour, without any query."""
    kids = smart_children(2)
    protocol, transport, _, _ = bench(SMART, {}, children=kids)
    requests = dict.fromkeys(kids, TapoKasaRequest(method="get_device_info"))
    transport.fail(UNKNOWN_METHOD[SMART])

    with patch.object(protocol_module, "monotonic", return_value=1000.0) as clock:
        await protocol.async_query_children(requests, priority=TapoKasaPriority.EVENT)
        clock.return_value = 4599.0
        assert protocol.children_batching is False
        clock.return_value = 4600.0
        assert protocol.children_batching is True
        transport.sent.clear()
        await protocol.async_query_children(requests, priority=TapoKasaPriority.EVENT)

    assert [plain(request)["method"] for request in transport.sent] == [
        "multipleRequest"
    ]
    assert protocol.children_batching is True


async def test_forgotten_child() -> None:
    """Test that a child that left its hub leaves nothing behind in the request layer.

    A child paired again under the same identifier is sent batches at once,
    whatever the batches it refused before.
    """
    (protocol, transport, _, _), child = hub_bench(SMART)
    child.set("multipleRequest", [UNKNOWN_METHOD[SMART], 0])
    requests = calls("get_device_info", "get_device_time")
    await protocol.async_query(requests, child_id=CHILD_ID)

    assert [*protocol._inner] == [CHILD_ID]

    protocol.forget(CHILD_ID)
    protocol.forget(CHILD_ID)

    assert not protocol._inner
    transport.sent.clear()
    assert await protocol.async_query(requests, child_id=CHILD_ID) == [
        {"model": "D100C"},
        {"timestamp": 1797638400},
    ]
    assert relayed_methods(transport) == ["multipleRequest"]


@pytest.mark.parametrize(
    "element",
    [
        {"method": "control_child", "error_code": -1002},
        {"method": "control_child", "error_code": -1003},
        {"method": "control_child", "result": {}, "error_code": 0},
    ],
    ids=["relay refused in a batch", "relay unreadable", "relay without answer"],
)
async def test_child_left_out_of_a_shared_batch(element: JsonObject) -> None:
    """Test that a relay the shared batch does not bring back is sent again alone."""
    kids = smart_children(2)
    protocol, transport, _, _ = bench(SMART, {}, children=kids)
    first = {
        "method": "control_child",
        "result": {"responseData": {"result": {"index": 0}, "error_code": 0}},
        "error_code": 0,
    }
    transport.fail({"result": {"responses": [first, element]}, "error_code": 0})

    outcomes = await protocol.async_query_children(
        dict.fromkeys(kids, TapoKasaRequest(method="get_device_info")),
        priority=TapoKasaPriority.EVENT,
    )

    if element.get("result") == {}:
        assert shapes([*outcomes.values()]) == [
            {"index": 0},
            (TapoKasaDeviceError, CODE_MISSING, "get_device_info"),
        ]
        assert len(transport.sent) == 1
        assert protocol.children_batching is True
    else:
        assert [*outcomes.values()] == [{"index": 0}, {"index": 1}]
        assert len(transport.sent) == 2
        assert protocol.children_batching is False


def relayed_children(request: JsonObject) -> list[str]:
    """Return the children a request to a hub relays to, in order."""
    return [
        item["params"].get("childControl", item["params"])["device_id"]
        for item in (
            request["params"]["requests"]
            if request["method"] == "multipleRequest"
            else [request]
        )
    ]


@pytest.mark.parametrize("dialect", [SMART, CAMERA], ids=["smart", "camera"])
async def test_children_answered_in_reverse_order(dialect: TapoKasaDialect) -> None:
    """Test that answers to several children naming the wrong one pair none of them.

    The identity read of each child names it, so answers the hub sends back
    in reverse order prove out of order: none is paired, each relay is sent
    again alone, and the hub gets one request per child for a while.
    """
    kids = {
        child_id: FakeDevice(
            SMART, {"get_device_info": {"device_id": child_id, "index": index}}
        )
        for index, child_id in enumerate(smart_children(3))
    }
    protocol, transport, hub, pauses = bench(dialect, {}, children=kids)
    hub.reverse = True

    outcomes = await protocol.async_query_children(
        dict.fromkeys(kids, TapoKasaRequest(method="get_device_info")),
        priority=TapoKasaPriority.EVENT,
    )

    assert outcomes == {
        child_id: {"device_id": child_id, "index": index}
        for index, child_id in enumerate(kids)
    }
    assert [relayed_children(request) for request in transport.sent] == [
        [*kids],
        *([child_id] for child_id in kids),
    ]
    assert protocol.children_batching is False
    assert (transport.resets, pauses) == (0, [])


@pytest.mark.parametrize("dialect", [SMART, CAMERA], ids=["smart", "camera"])
async def test_children_answers_naming_nothing_paired_by_position(
    dialect: TapoKasaDialect,
) -> None:
    """Test that answers to several children that name none are paired by position.

    Nothing in the answer of a read other than the identity read tells which
    child gives it, so answers the hub sends back in reverse order cannot be
    told from answers in order: each child gets the answer at its position.
    """
    kids = {
        f"CHILD{index:034}": FakeDevice(SMART, {"get_trigger_logs": {"index": index}})
        for index in range(3)
    }
    protocol, transport, hub, _ = bench(dialect, {}, children=kids)
    hub.reverse = True

    outcomes = await protocol.async_query_children(
        dict.fromkeys(kids, TapoKasaRequest(method="get_trigger_logs")),
        priority=TapoKasaPriority.EVENT,
    )

    assert outcomes == {
        child_id: {"index": len(kids) - 1 - index}
        for index, child_id in enumerate(kids)
    }
    assert [relayed_children(request) for request in transport.sent] == [[*kids]]
    assert protocol.children_batching is True


@pytest.mark.parametrize("code", sorted(RETRYABLE_CODES & UNSUPPORTED_CODES))
@pytest.mark.parametrize("dialect", [CAMERA, SMART])
async def test_children_refused_together_with_an_ambiguous_code(
    dialect: TapoKasaDialect, code: int
) -> None:
    """Test a shared batch refused at its top with a code that may tell a lost session.

    At the top of a batch of the hub's own methods such a code renews the
    session. A hub that does not take relays to several children in one
    batch refuses it with the same codes: each child then gets a request of
    its own, on the same session.
    """
    kids = smart_children(3)
    protocol, transport, _, pauses = bench(dialect, {}, children=kids)
    transport.fail(code)

    outcomes = await protocol.async_query_children(
        dict.fromkeys(kids, TapoKasaRequest(method="get_device_info")),
        priority=TapoKasaPriority.EVENT,
    )

    assert outcomes == {
        child_id: {"index": index} for index, child_id in enumerate(kids)
    }
    assert len(transport.sent) == 4
    assert (transport.resets, pauses) == (0, [])
    assert protocol.children_batching is False


@pytest.mark.parametrize(("dialect", "code"), [(CAMERA, -40401), (SMART, 9999)])
async def test_children_batch_with_a_lost_session(
    dialect: TapoKasaDialect, code: int
) -> None:
    """Test a shared batch refused at its top for a lost session.

    The session is renewed and the query sent again once, still in one batch.
    """
    kids = smart_children(3)
    protocol, transport, _, pauses = bench(dialect, {}, children=kids)
    transport.fail(code)

    outcomes = await protocol.async_query_children(
        dict.fromkeys(kids, TapoKasaRequest(method="get_device_info")),
        priority=TapoKasaPriority.EVENT,
    )

    assert outcomes == {
        child_id: {"index": index} for index, child_id in enumerate(kids)
    }
    assert [plain(request)["method"] for request in transport.sent] == [
        "multipleRequest"
    ] * 2
    assert (transport.resets, pauses) == (1, [RETRY_PAUSE])
    assert protocol.children_batching is True


@pytest.mark.parametrize("dialect", [CAMERA, SMART])
async def test_children_relay_refused_for_coming_too_soon(
    dialect: TapoKasaDialect,
) -> None:
    """Test a shared batch in which the hub refuses one relay for coming too soon.

    The query goes again once after the pause, still in one batch and on the
    same session, without any relay sent alone in between.
    """
    kids = smart_children(2)
    protocol, transport, _, pauses = bench(dialect, {}, children=kids)
    relay, member = (
        ("controlChild", "response_data")
        if dialect is CAMERA
        else ("control_child", "responseData")
    )
    transport.fail(
        {
            "result": {
                "responses": [
                    {
                        "method": relay,
                        "result": {member: {"result": {"index": 0}, "error_code": 0}},
                        "error_code": 0,
                    },
                    {"method": relay, "result": {"err_code": -40109}, "error_code": 0}
                    if dialect is CAMERA
                    else {"method": relay, "error_code": -40109},
                ]
            },
            "error_code": 0,
        }
    )

    outcomes = await protocol.async_query_children(
        dict.fromkeys(kids, TapoKasaRequest(method="get_device_info")),
        priority=TapoKasaPriority.EVENT,
    )

    assert outcomes == {
        child_id: {"index": index} for index, child_id in enumerate(kids)
    }
    assert [plain(request) for request in transport.sent] == [
        plain(transport.sent[0])
    ] * 2
    assert plain(transport.sent[0])["method"] == "multipleRequest"
    assert (transport.resets, pauses) == (0, [RETRY_PAUSE])
    assert protocol.children_batching is True


async def test_list_cancelled_between_pages() -> None:
    """Test that a list cancelled between two pages frees the gate and starts over."""
    protocol, transport, device, _ = bench(
        SMART,
        {"get_child_device_list": {"child_device_list": CHILDREN, "start_index": 0}},
        page_size=10,
    )
    deliver, release = transport.async_send, asyncio.Event()

    async def second_page_waits(request: JsonObject) -> JsonObject:
        """Hold the request of any page after the first until released."""
        if request["params"]["start_index"]:
            await release.wait()
        return await deliver(request)

    with patch.object(transport, "async_send", second_page_waits):
        task = asyncio.create_task(
            protocol.async_list("get_child_device_list", {}, "child_device_list")
        )
        await settle()

        assert protocol.gate.locked

        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

    assert not protocol.gate.locked
    assert await protocol.async_list(
        "get_child_device_list", {}, "child_device_list"
    ) == listed(CHILDREN)
    assert [call.params for call in device.calls] == [
        {"start_index": 0},
        {"start_index": 0},
        {"start_index": 10},
    ]


# Answers of a device, around the members the layer reads.
ANSWERS: Final = st.dictionaries(
    st.sampled_from(["error_code", "err_code", "result", "method", "other"]),
    DECODED_VALUES,
    max_size=4,
)


def _expected_code(answer: JsonObject, missing: object) -> object:
    """Return the code an answer carries where devices put it, or what stands for none."""
    return next(
        (answer[key] for key in ("error_code", "err_code") if key in answer), missing
    )


@given(ANSWERS, st.booleans())
def test_code_of_any_answer(answer: JsonObject, bare: bool) -> None:
    """Test that the code of any answer is the integer devices put, or unreadable.

    Only a bare answer may go without any code, which then tells a success.
    """
    if type(expected := _expected_code(answer, 0 if bare else None)) is int:
        assert protocol_module._code(answer, bare=bare) == expected
    else:
        with pytest.raises(TapoKasaResponseError):
            protocol_module._code(answer, bare=bare)


@given(ANSWERS, DECODED_VALUES)
def test_code_of_any_relay(element: JsonObject, refused: object) -> None:
    """Test that the code of any relay is a refusal under err_code in its result first.

    Next to such a member the relay may go without a code of its own, and
    a relay without either cannot be read.
    """
    if refused is not None:
        element = element | {"result": {"err_code": refused}}
    top = _expected_code(element, None if refused is None else 0)
    expected = top if refused is None or top != 0 else refused

    if type(top) is int and type(expected) is int:
        assert protocol_module._relay_code(element) == expected
    else:
        with pytest.raises(TapoKasaResponseError):
            protocol_module._relay_code(element)


@given(st.integers(0, 35), st.integers(1, 12))
def test_any_list_read_in_full(total: int, size: int) -> None:
    """Test that any list served in pages is read whole in the fewest requests."""
    protocol, transport, _, _ = bench(
        SMART,
        {
            "get_child_device_list": {
                "child_device_list": children(total),
                "start_index": 0,
            }
        },
        page_size=size,
    )

    assert asyncio.run(
        protocol.async_list("get_child_device_list", {}, "child_device_list")
    ) == listed(children(total))
    assert len(transport.sent) == max(1, -(-total // size))


@given(st.data())
def test_any_failing_page_leaves_the_list_incomplete(data: st.DataObject) -> None:
    """Test that a list losing any page after the first keeps the pages before."""
    total = data.draw(st.integers(2, 35))
    size = data.draw(st.integers(1, total - 1))
    failed = data.draw(st.integers(1, -(-total // size) - 1))
    failure = data.draw(
        st.sampled_from(["timeout", "session", "refusal", "empty answer"])
    )
    protocol, transport, _, _ = bench(
        SMART,
        {
            "get_child_device_list": {
                "child_device_list": children(total),
                "start_index": 0,
            }
        },
        page_size=size,
    )
    transport.fail(
        *[None] * failed,
        {
            "timeout": TapoKasaTimeoutError(),
            "session": -40401,
            "refusal": -1008,
            "empty answer": {"error_code": 0},
        }[failure],
    )

    assert asyncio.run(
        protocol.async_list("get_child_device_list", {}, "child_device_list")
    ) == listed(children(failed * size), complete=False)
    assert len(transport.sent) == failed + 1


@given(st.permutations(range(5)), st.integers(2, 5))
def test_batch_answers_in_any_order(order: list[int], count: int) -> None:
    """Test that the answers of a batch are paired by name, whatever their order."""
    names = [f"get_{index}" for index in range(count)]
    protocol, transport, _, _ = bench(SMART, {})
    transport.fail(
        {
            "result": {
                "responses": [
                    {
                        "method": names[index],
                        "result": {"index": index},
                        "error_code": 0,
                    }
                    for index in order
                    if index < count
                ]
            },
            "error_code": 0,
        }
    )

    assert asyncio.run(protocol.async_query(calls(*names))) == [
        {"index": index} for index in range(count)
    ]
    assert len(transport.sent) == 1


@given(st.integers(2, 5), st.sets(st.integers(0, 4)), st.booleans())
def test_relays_answered_in_part(count: int, lost: set[int], junk: bool) -> None:
    """Test that relays paired by position are never given another answer.

    Whichever elements the hub leaves out of its answer, and whatever it
    adds that answers no relay, each method gets its own answer: an answer
    that lacks an element pairs none of them, and every relay is sent again
    alone.
    """
    lost = {index for index in lost if index < count}
    child = FakeDevice(
        SMART, {f"get_{index}": {"index": index} for index in range(count)}
    )
    protocol, transport, _, _ = bench(CAMERA, {}, children={CHILD_ID: child})
    transport.fail(
        {
            "result": {
                "responses": [
                    *(
                        relayed_answer({"index": index})
                        for index in range(count)
                        if index not in lost
                    ),
                    *([{"method": "getOther", "result": {}}] if junk else []),
                ]
            },
            "error_code": 0,
        }
    )

    assert asyncio.run(
        protocol.async_query(
            calls(*(f"get_{index}" for index in range(count))),
            child_id=CHILD_ID,
            child_dialect=SMART,
        )
    ) == [{"index": index} for index in range(count)]
    assert len(transport.sent) == 1 + (count if lost else 0)


@given(
    st.lists(
        st.sampled_from(
            ["get_a", "get_b", "get_c", *sorted(protocol_module._UNBATCHED)]
        ),
        max_size=12,
    ),
    st.sampled_from([CAMERA, SMART]),
)
def test_batches_of_any_query(names: list[str], dialect: TapoKasaDialect) -> None:
    """Test that every batchable method goes to exactly one batch within the limit.

    A batch never holds a method twice, so that answers pair by name.
    """
    rules = protocol_module._RULES[dialect]

    batches = TapoKasaProtocol._batches(calls(*names), rules, True)

    assert sorted(index for found in batches for index in found.values()) == (
        [
            index
            for index, name in enumerate(names)
            if name not in protocol_module._UNBATCHED
        ]
        if len(names) > 1 or rules.batch_single
        else []
    )
    assert all(len(found) <= (rules.batch_size or 12) for found in batches)
    assert all(
        names[index] == name for found in batches for name, index in found.items()
    )
    assert TapoKasaProtocol._batches(calls(*names), rules, False) == []


class Fault(StrEnum):
    """What the device of the session machine makes of one request."""

    SESSION = "session lost"
    CREDENTIALS = "credentials refused"
    TOO_SOON = "repeated too soon"
    TIMEOUT = "time limit passed"
    CONNECTION = "connection broken"
    REFUSED = "connection refused"


@dataclass(frozen=True, slots=True, kw_only=True)
class Ask:
    """Query of the session machine, as its caller makes it."""

    # Class of the query at the gate.
    priority: TapoKasaPriority
    # Number of methods, the first ones of MACHINE_METHODS.
    methods: int
    # Whether the query is relayed to the child of the device.
    relayed: bool
    # Whether the query is a write, None for the default of its priority.
    write: bool | None
    # Device whose slow read the query is, None for any other query.
    owner: str | None
    # Whether the query has the time limit of a slow read.
    limited: bool


# What a query of the session machine is expected to end with: the outcomes
# of its methods, or the class of what it raises, CancelledError when it is
# cancelled.
type Verdict = list[JsonObject] | type[BaseException]

# Methods of the queries of the session machine.
MACHINE_METHODS: Final = ("getFirstItem", "getSecondItem", "getThirdItem")
# Devices whose slow reads take turns at the gate in the session machine.
MACHINE_OWNERS: Final = ("first device", "second device")
# Turns of the event loop after which every query a step of the session
# machine started must have ended: far more than the longest step takes.
MACHINE_TURNS: Final = 1000
# Seconds the session machine may run, beyond the time limit of a single
# test: the nightly profile plays thousands of histories.
MACHINE_TIMEOUT: Final = 600
# Member of the parameters of a method that names the query sending it, and
# the pattern that finds that name in a request.
TAG: Final = "tag"
TAGGED: Final = re.compile(rf'"{TAG}": "(\w+)"')
# Error each failure raises once the query it hits cannot be attempted again.
FAULT_ERRORS: Final = {
    Fault.SESSION: TapoKasaSessionLostError,
    Fault.CREDENTIALS: TapoKasaAuthError,
    Fault.TOO_SOON: TapoKasaRateError,
    Fault.TIMEOUT: TapoKasaTimeoutError,
    Fault.CONNECTION: TapoKasaConnectionError,
    Fault.REFUSED: TapoKasaRefusedError,
}
# Queries of the session machine.
ASKS: Final = st.builds(
    Ask,
    priority=st.sampled_from(TapoKasaPriority),
    methods=st.integers(min_value=1, max_value=len(MACHINE_METHODS)),
    relayed=st.booleans(),
    write=st.none() | st.booleans(),
    owner=st.none() | st.sampled_from(MACHINE_OWNERS),
    limited=st.booleans(),
)


def echo(method: str, params: JsonObject) -> JsonObject:
    """Return the result of a method of the session machine: its name and parameters."""
    return {"method": method, "params": params}


def tag(request: JsonObject) -> str:
    """Return the tag of the query a request on the wire belongs to."""
    (found,) = {*TAGGED.findall(dumps(request))}
    return found


class ClockLoop(asyncio.SelectorEventLoop):
    """Event loop whose clock moves only when a test moves it."""

    def __init__(self) -> None:
        """Start the clock at zero."""
        super().__init__()
        self.now = 0.0

    @override
    def time(self) -> float:
        """Return the time the test set."""
        return self.now


class WireTransport(FakeTransport):
    """Fake transport that counts the requests on the wire at the same time."""

    def __init__(self, device: FakeDevice) -> None:
        """Bind the transport to a device, with nothing on the wire yet."""
        super().__init__(device)
        self.on_wire = 0
        self.most_on_wire = 0

    @override
    async def async_send(self, request: JsonObject) -> JsonObject:
        """Send a request, counting it on the wire until it ends."""
        self.on_wire += 1
        self.most_on_wire = max(self.most_on_wire, self.on_wire)
        try:
            return await super().async_send(request)
        finally:
            self.on_wire -= 1


class SessionMachine(RuleBasedStateMachine):
    """Random histories of the queries sharing one connection.

    The device of a dialect, which relays to a child of the same dialect,
    answers the next requests with a lost session, refused credentials, a
    request repeated too soon, a time limit passed, a broken connection or
    a refused one, as the rules set it to. Queries of every priority, of one method or
    several, to the device or relayed to its child, writes or reads, slow
    reads of a device or not, with the time limit of a slow read or not, run
    alone, or queue behind a query whose first request is on the wire.
    Meanwhile the time a slow read may wait for its turn may pass, which
    also runs out the time limit of the query on the wire if it has one;
    waiting queries may be cancelled, and the query on the wire is answered
    or cancelled. Time passes between steps, and the connection is closed.

    The machine keeps a model of its own, written from the rules the layer
    documents: which query takes the gate next, which request each failure
    set up hits, and how each query ends, with the requests it sends, the
    sessions it drops and the pauses it takes. After every step the layer
    agrees with the model, new sessions never outnumber the requests, no
    two requests were ever on the wire at once, the gate is free with no
    query waiting for it, and nothing was sent since the connection closed.
    The attributes requests, pauses and resets hold what the model expects
    of the connection, and paused the pauses the layer took.

    A device of the SMART dialect reached directly only gets queries of one
    method: one of several goes in a batch that such a device gives up for
    a while when the batch runs out of time, which examples test apart.
    """

    def __init__(self) -> None:
        """Start an event loop of the machine and the model of a new connection."""
        super().__init__()
        self.loop = ClockLoop()
        self.paused: list[float] = []
        self.faults: deque[Fault] = deque()
        self.requests: list[str] = []
        self.pauses: list[float] = []
        self.resets = 0
        self.renewable = True
        self.answered = False
        self.turns: dict[str, int] = {}
        self.stamps = count()
        self.tags = count()
        self.closed: int | None = None

    @override
    def teardown(self) -> None:
        """Cancel what a failed step left running and close the event loop."""
        if pending := asyncio.all_tasks(self.loop):
            for task in pending:
                task.cancel()
            self.loop.run_until_complete(
                asyncio.gather(*pending, return_exceptions=True)
            )
        self.loop.close()

    @initialize(dialect=st.sampled_from(TapoKasaDialect))
    def connect(self, dialect: TapoKasaDialect) -> None:
        """Connect to a device of a dialect, with a child of the same dialect."""
        responses = {method: partial(echo, method) for method in MACHINE_METHODS}
        self.dialect = dialect
        self.device = FakeDevice(
            dialect, responses, children={CHILD_ID: FakeDevice(dialect, responses)}
        )
        self.transport = WireTransport(self.device)
        self.protocol = TapoKasaProtocol(self.transport, dialect, pause=self._pause)

    @rule(
        codes=st.lists(
            st.sampled_from(sorted(SESSION_CODES)),
            min_size=1,
            max_size=DEFAULT_RETRIES + 2,
        )
    )
    def lose_session(self, codes: list[int]) -> None:
        """Have the next requests answered with codes of a lost session."""
        self._fail(Fault.SESSION, *codes)

    @rule(code=st.sampled_from(sorted(AUTH_CODES)))
    def refuse_credentials(self, code: int) -> None:
        """Have the next request answered with a code of refused credentials."""
        self._fail(Fault.CREDENTIALS, code)

    @rule(code=st.sampled_from(sorted(RATE_CODES)))
    def repeat_too_soon(self, code: int) -> None:
        """Have the next request refused for coming too soon after the same one."""
        self._fail(Fault.TOO_SOON, code)

    @rule()
    def time_out(self) -> None:
        """Have the next request left unanswered past the time limit."""
        self._fail(Fault.TIMEOUT, TapoKasaTimeoutError())

    @rule()
    def break_connection(self) -> None:
        """Have the connection of the next request break."""
        self._fail(Fault.CONNECTION, TapoKasaConnectionError())

    @rule(times=st.integers(min_value=1, max_value=len(REFUSED_PAUSES) + 1))
    def refuse_connection(self, times: int) -> None:
        """Have the device refuse to open the connections of the next requests."""
        self._fail(Fault.REFUSED, *(TapoKasaRefusedError() for _ in range(times)))

    @precondition(lambda machine: machine.closed is None)
    @rule(ask=ASKS)
    def query(self, ask: Ask) -> None:
        """Run a query alone on the connection."""
        name = self._tag()
        task = self.loop.create_task(self._async_ask(ask, name))
        self._finish([task])
        self._take(ask)
        self._check(task, self._serve(ask, name))

    @precondition(lambda machine: machine.closed is None)
    @rule(
        holder=ASKS,
        waiters=st.lists(st.tuples(ASKS, st.booleans()), max_size=5),
        expiry=st.none() | st.integers(min_value=0, max_value=5),
        answered=st.booleans(),
    )
    def contend(
        self,
        holder: Ask,
        waiters: list[tuple[Ask, bool]],
        expiry: int | None,
        answered: bool,
    ) -> None:
        """Queue queries behind one whose first request is on the wire, then let it end.

        The waiting queries are queued one after the other. With an expiry,
        the time a slow read may wait passes once that many of them are
        queued, or all of them when they are fewer: the query on the wire
        runs out of time if it has the time limit of a slow read, and the
        queries waiting then take the gate in turn, those queued afterwards
        running alone. The waiting queries marked are then cancelled, and
        the query on the wire, if still there, is answered or cancelled, as
        answered says.
        """
        names = [self._tag() for _ in range(len(waiters) + 1)]
        release = self.device.gate(names[0])
        tasks = [self.loop.create_task(self._async_ask(holder, names[0]))]
        self._settle()
        self._take(holder)
        self.requests.append(names[0])
        waiting: dict[int, Ask] = {}
        verdicts: dict[int, Verdict] = {}
        moment = None if expiry is None else min(expiry, len(waiters))
        for index in range(len(waiters) + 1):
            if index == moment:
                self._expire(holder, waiting, verdicts)
                if 0 in verdicts:
                    self._finish(tasks)
                    self._drain(waiting, verdicts, names)
            if index < len(waiters):
                ask = waiters[index][0]
                tasks.append(
                    self.loop.create_task(self._async_ask(ask, names[index + 1]))
                )
                if 0 in verdicts:
                    self._finish(tasks)
                    self._take(ask)
                    verdicts[index + 1] = self._serve(ask, names[index + 1])
                else:
                    self._settle()
                    waiting[index + 1] = ask
        for index, (_, cancelled) in enumerate(waiters, start=1):
            if cancelled and index in waiting:
                tasks[index].cancel()
                del waiting[index]
                verdicts[index] = asyncio.CancelledError
        self._settle()
        if 0 not in verdicts:
            if answered:
                release.set()
                verdicts[0] = self._serve(holder, names[0], sent=True)
            else:
                tasks[0].cancel()
                verdicts[0] = asyncio.CancelledError
        self._drain(waiting, verdicts, names)
        self._finish(tasks)
        for index, task in enumerate(tasks):
            self._check(task, verdicts[index])

    @precondition(lambda machine: machine.closed is None)
    @rule()
    def close(self) -> None:
        """Close the connection, which forgets the session for good."""
        self.loop.run_until_complete(self.protocol.async_close())
        self.resets += 1
        self.closed = len(self.requests)

        assert self.transport.closes == 1

    @rule(seconds=st.integers(min_value=1, max_value=2 * round(SLOW_READ_TIMEOUT)))
    def wait(self, seconds: int) -> None:
        """Let time pass with no query running."""
        self.loop.now += seconds
        self._settle()

    @invariant()
    def agrees_with_the_model(self) -> None:
        """Check the requests sent, the sessions dropped and the pauses taken."""
        assert [tag(request) for request in self.transport.sent] == self.requests
        assert self.transport.resets == self.resets
        assert self.paused == self.pauses

    @invariant()
    def sessions_within_requests(self) -> None:
        """Check that every new session follows a request, or the close."""
        assert self.transport.resets <= len(self.transport.sent) + self.transport.closes

    @invariant()
    def one_request_at_a_time(self) -> None:
        """Check that no two requests were ever on the wire at once."""
        assert self.transport.most_on_wire <= 1

    @invariant()
    def gate_free(self) -> None:
        """Check that the gate is free, with no query waiting and nothing left to settle."""
        assert not self.protocol.gate.locked
        assert not self.protocol.gate._waiters
        assert not self.protocol._given_up

    @invariant()
    def nothing_after_close(self) -> None:
        """Check that nothing is sent once the connection is closed."""
        assert self.closed is None or len(self.transport.sent) == self.closed

    async def _pause(self, seconds: float) -> None:
        """Record a pause of the layer instead of waiting."""
        self.paused.append(seconds)

    def _tag(self) -> str:
        """Return a new tag, naming the next query."""
        return f"Q{next(self.tags)}"

    def _methods(self, ask: Ask) -> tuple[str, ...]:
        """Return the methods of a query, one for a SMART device reached directly."""
        return MACHINE_METHODS[
            : 1 if self.dialect is SMART and not ask.relayed else ask.methods
        ]

    async def _async_ask(
        self, ask: Ask, name: str
    ) -> list[JsonObject | TapoKasaDeviceError]:
        """Run a query through the layer, its methods carrying its tag."""
        return await self.protocol.async_query(
            [
                TapoKasaRequest(method=method, params={TAG: name})
                for method in self._methods(ask)
            ],
            child_id=CHILD_ID if ask.relayed else None,
            priority=ask.priority,
            timeout=SLOW_READ_TIMEOUT if ask.limited else None,
            write=ask.write,
            owner=ask.owner,
        )

    def _fail(self, fault: Fault, *failures: FakeFailure) -> None:
        """Have the next requests fail, one failure each, in the model and on the wire."""
        self.faults.extend([fault] * len(failures))
        self.transport.fail(*failures)

    def _settle(self) -> None:
        """Let every task of the machine run as far as it can, the clock still."""
        self.loop.run_until_complete(settle())

    def _finish(self, tasks: Sequence[asyncio.Task[Any]]) -> None:
        """Run the event loop until every task ends, failing a step that never ends."""

        async def wait() -> None:
            """Give the tasks their turns until they all ended, or too many passed."""
            for _ in range(MACHINE_TURNS):
                if all(task.done() for task in tasks):
                    return
                await asyncio.sleep(0)

        self.loop.run_until_complete(wait())

        assert all(task.done() for task in tasks)

    def _expire(
        self, holder: Ask, waiting: dict[int, Ask], verdicts: dict[int, Verdict]
    ) -> None:
        """Let the time a slow read may wait pass, with the holder on the wire.

        In the model, the waiting slow reads of a device are dropped, and the
        holder runs out of time when it has a time limit: neither takes a
        failure set up, nor drops the session.
        """
        self.loop.now += SLOW_READ_TIMEOUT
        self._settle()
        for index in [index for index, ask in waiting.items() if ask.owner is not None]:
            del waiting[index]
            verdicts[index] = TapoKasaDroppedError
        if holder.limited:
            verdicts[0] = TapoKasaTimeoutError

    def _drain(
        self,
        waiting: dict[int, Ask],
        verdicts: dict[int, Verdict],
        names: Sequence[str],
    ) -> None:
        """Serve the waiting queries in the model, in the order they take the gate."""
        while waiting:
            index = min(waiting, key=lambda index: self._rank(waiting[index], index))
            self._take(ask := waiting.pop(index))
            verdicts[index] = self._serve(ask, names[index])

    def _rank(self, ask: Ask, arrival: int) -> tuple[int, int, int]:
        """Return the rank of a waiting query in the model: the lowest goes first.

        Classes go in order, and inside a class the slow read of the device
        whose latest turn is the oldest, a device never served before any
        other, then the order of arrival.
        """
        return (
            ask.priority,
            -1 if ask.owner is None else self.turns.get(ask.owner, -1),
            arrival,
        )

    def _take(self, ask: Ask) -> None:
        """Give a query the gate in the model, which is the turn of its device."""
        if ask.owner is not None:
            self.turns[ask.owner] = next(self.stamps)

    def _serve(self, ask: Ask, name: str, *, sent: bool = False) -> Verdict:
        """Play a query in the model, from its first request to its end.

        Each request takes the next failure set up, if any. A request
        repeated too soon is sent again once, after a pause, whatever the
        query. A read is attempted once more after a broken connection, on
        the same session, or after a lost session or a time limit passed, on
        a new one, unless a new session already opened that way has not
        served a query yet; a relayed read that ran out of time keeps the
        session and is not attempted again. A write lost with its session is
        sent once more on a new session, under the same condition. Once a
        query succeeded on the connection, a refused connection is opened
        again after each pause in turn that ends within the time limit of
        the query, the clock still. Refused credentials drop the session and
        end the query. sent tells that the first request is already on the
        wire.
        """
        write = (
            ask.priority is TapoKasaPriority.WRITE if ask.write is None else ask.write
        )
        left, early, resend = 0 if write else DEFAULT_RETRIES, True, write
        refused = iter(REFUSED_PAUSES)
        while True:
            if not sent:
                self.requests.append(name)
            sent = False
            match self.faults.popleft() if self.faults else None:
                case None:
                    self.renewable = self.answered = True
                    return [echo(method, {TAG: name}) for method in self._methods(ask)]
                case Fault.TOO_SOON if early:
                    early = False
                    self.pauses.append(RETRY_PAUSE)
                    continue
                case Fault.REFUSED if (
                    self.answered
                    and (pause := next(refused, None)) is not None
                    and (not ask.limited or pause < SLOW_READ_TIMEOUT)
                ):
                    self.pauses.append(pause)
                    continue
                case Fault.CREDENTIALS:
                    self.resets += 1
                    return TapoKasaAuthError
                case Fault.CONNECTION if left > 0:
                    self.pauses.append(CONNECTION_PAUSE)
                case (Fault.SESSION | Fault.TIMEOUT) as fault if (
                    fault is Fault.SESSION or not ask.relayed
                ):
                    self.resets += 1
                    if fault is Fault.SESSION and resend:
                        left, resend = 1, False
                    if left <= 0 or not self.renewable:
                        return FAULT_ERRORS[fault]
                    self.renewable = False
                    self.pauses.append(RETRY_PAUSE)
                case fault:
                    return FAULT_ERRORS[fault]
            left -= 1

    @staticmethod
    def _check(task: asyncio.Task[Any], verdict: Verdict) -> None:
        """Check that a query ended as the model expects."""
        if verdict is asyncio.CancelledError:
            assert task.cancelled()
        elif isinstance(verdict, list):
            assert task.result() == verdict
        else:
            assert type(task.exception()) is verdict


@pytest.mark.hypothesis
@pytest.mark.timeout(MACHINE_TIMEOUT)
def test_random_histories_of_a_connection() -> None:
    """Test the request layer over random histories of queries sharing a connection."""
    run_state_machine_as_test(SessionMachine, settings=settings(stateful_step_count=30))


# Batches refused by a code stay given up whatever becomes of the query, for
# a device, a child and the children of a parent alike, while a query that
# fails for another reason leaves batches as they were.


def refusal_logs(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str]]:
    """Return the level and the text of the records that give batches up."""
    return [
        (record.levelno, record.getMessage())
        for record in logged(caplog)
        if "refused" in record.getMessage()
    ]


def batch_logs(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the texts of the records about batches."""
    return [
        message for message in logged_messages(caplog) if message.startswith("Batches")
    ]


async def test_device_refusal_kept_when_the_query_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a batch a SMART device refuses by a code stays given up.

    The device answers that it cannot read the batch, and the methods then
    sent alone lose the connection twice, which fails the query: the device
    answered the batch all the same, so the refusal is logged once and
    kept, and the next query sends its methods alone at once.
    """
    protocol, transport, _, pauses = bench(SMART)
    requests = calls("get_device_info", "get_device_time")
    transport.fail(-1003, TapoKasaConnectionError(), TapoKasaConnectionError())

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        with pytest.raises(TapoKasaConnectionError):
            await protocol.async_query(requests)
        assert protocol._batching.state is False

        assert await protocol.async_query(requests) == [
            {"model": "D100C"},
            {"timestamp": 1797638400},
        ]

    assert [request["method"] for request in transport.sent] == [
        "multipleRequest",
        "get_device_info",
        "get_device_info",
        "get_device_info",
        "get_device_time",
    ]
    assert refusal_logs(caplog) == [
        (
            logging.WARNING,
            "Batches refused by the device, given up for 10 queries or 3600 seconds",
        )
    ]
    assert protocol._batching.state is False
    assert pauses == [CONNECTION_PAUSE]


@pytest.mark.parametrize(
    ("dialect", "refusal"),
    [
        (SMART, UNKNOWN_METHOD[SMART]),
        (CAMERA, relay_refused(CODE_PROTOCOL_FORMAT)),
        (CAMERA, relay_refused(-CODE_PROTOCOL_FORMAT)),
    ],
    ids=["child", "parent", "parent negative"],
)
async def test_relayed_refusal_kept_when_the_query_fails(
    dialect: TapoKasaDialect,
    refusal: int | JsonObject,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a batch a child, or its parent for it, refuses by a code stays given up.

    The SMART child refuses the batch it does not have, or the camera hub
    refuses to relay a batch to its camera, and the first method then
    relayed alone runs out of time, which fails the query at once: the
    refusal is logged once and kept, and the next query relays each method
    alone at once.
    """
    (protocol, transport, _, pauses), child = hub_bench(dialect)
    if dialect is SMART:
        child.set("multipleRequest", refusal)
        transport.fail(None, TapoKasaTimeoutError())
        requests = calls("get_device_info", "get_device_time")
        methods = relayed_methods
    else:
        transport.fail(refusal, TapoKasaTimeoutError())
        requests = calls(
            ("getLedStatus", LED_PARAMS), ("getLensMaskConfig", MASK_PARAMS)
        )
        methods = relayed_camera_methods
    alone = [request.method for request in requests]

    with caplog.at_level(logging.DEBUG, protocol_module.__name__):
        with pytest.raises(TapoKasaTimeoutError):
            await protocol.async_query(requests, child_id=CHILD_ID)
        assert protocol._inner[CHILD_ID].state is False

        assert len(await protocol.async_query(requests, child_id=CHILD_ID)) == 2

    assert methods(transport) == ["multipleRequest", alone[0], *alone]
    assert refusal_logs(caplog) == [
        (
            logging.WARNING,
            "Batches relayed to a child refused by the device, "
            "given up for 10 queries or 3600 seconds",
        )
    ]
    assert (transport.resets, pauses) == (0, [])


# Ways a query that tries batches given up again fails for a reason of its
# own: the connection of a device reached directly breaks on each attempt, a
# child leaves its batch unanswered in time, and so do children sharing one.
QUERY_FAILURES: Final = ["device", "child", "children"]


@pytest.mark.parametrize("failing", QUERY_FAILURES)
async def test_failed_query_leaves_batches_due_as_they_were(
    failing: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a query failing on batches due again neither gives them up nor uses them.

    Batches refused by a code an hour ago are due again. The next query
    sends one, which fails for a reason of its own, and the query fails:
    what is known of the batches is what it was before that query, and
    nothing is logged about them. The next query sends a batch again, which
    the device takes, and only then are batches back in use.
    """
    kids = smart_children(2)
    protocol, transport, _, _ = (
        bench(SMART, {}, children=kids)
        if failing == "children"
        else hub_bench(SMART)[0]
        if failing == "child"
        else bench(SMART)
    )
    record = (
        protocol._spreading
        if failing == "children"
        else protocol._inner_fallback(CHILD_ID)
        if failing == "child"
        else protocol._batching
    )

    async def query() -> object:
        """Run the query of the case, which may send batches."""
        if failing == "children":
            return await protocol.async_query_children(
                dict.fromkeys(kids, TapoKasaRequest(method="get_device_info")),
                priority=TapoKasaPriority.EVENT,
            )
        return await protocol.async_query(
            calls("get_device_info", "get_device_time"),
            child_id=CHILD_ID if failing == "child" else None,
        )

    with (
        patch.object(protocol_module, "monotonic", return_value=1000.0) as clock,
        caplog.at_level(logging.DEBUG, protocol_module.__name__),
    ):
        transport.fail(
            {"result": {"responseData": {"error_code": UNKNOWN_METHOD[SMART]}}}
            | {"error_code": 0}
            if failing == "child"
            else UNKNOWN_METHOD[SMART]
            if failing == "children"
            else -1003
        )
        await query()
        clock.return_value = 4600.0
        before = astuple(record)
        assert record.state is True
        caplog.clear()

        transport.fail(
            *(
                [TapoKasaConnectionError()] * (DEFAULT_RETRIES + 1)
                if failing == "device"
                else [TapoKasaTimeoutError()]
            )
        )
        with pytest.raises(TapoKasaConnectionError):
            await query()

        assert astuple(record) == before
        assert not batch_logs(caplog)
        transport.sent.clear()

        await query()

    assert [
        plain(request)["params"].get("requestData", request)["method"]
        for request in transport.sent
    ] == ["multipleRequest"]
    assert (record.state, record.refusals, record.until) == (True, 0, None)
    assert batch_logs(caplog) == [f"{record.subject} taken by the device again"]


@given(
    refusals=st.integers(min_value=0, max_value=12),
    until=st.none() | st.floats(min_value=0, max_value=1e6),
    successes=st.integers(min_value=0, max_value=300),
    tried=st.booleans(),
    now=st.floats(min_value=0, max_value=1e6),
)
def test_batches_tried_again_without_changing(
    refusals: int, until: float | None, successes: int, tried: bool, now: float
) -> None:
    """Test that telling whether batches are sent never changes what is known of them.

    Batches are sent while in use, or once due again by the queries that
    succeeded without them or by the time passed; only a batch the device
    takes, or one it refuses, changes the record.
    """
    fallback = protocol_module._Fallback(
        subject="Batches",
        refusals=refusals,
        until=until,
        successes=successes,
        tried=tried,
    )
    before = astuple(fallback)
    factor = min(1 << max(refusals - 1, 0), 24)

    with patch.object(protocol_module, "monotonic", return_value=now):
        preferred = fallback.preferred()
        state = fallback.state

    assert preferred is (until is None or successes >= 10 * factor or now >= until)
    assert state is (preferred if tried else None)
    assert astuple(fallback) == before
