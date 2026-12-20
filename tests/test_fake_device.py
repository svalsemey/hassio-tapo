"""Tests for the device-side model the other tests are built on."""

from json import dumps
from pathlib import Path
from typing import Any, Final
from unittest.mock import patch

from custom_components.tapo_kasa.client import catalog
from custom_components.tapo_kasa.client.errors import TapoKasaTimeoutError
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
)
import pytest

from . import fake_device
from .fake_device import (
    BAD_REQUEST,
    FIXTURES,
    READS,
    UNKNOWN_METHOD,
    FakeCall,
    FakeDevice,
    FakeSelection,
    FakeTransport,
)

# Read of the simulated camera, and the children a hub lists.
LED_PARAMS: Final = {"led": {"name": ["config"]}}
LED_RESULT: Final = {"led": {"config": {"enabled": "on"}}}
CHILD_ID: Final = "CHILD0000000000000000000000000000000001"
CHILDREN: Final = [{"device_id": f"CHILD{index:04}"} for index in range(14)]


def batch(*requests: tuple[str, Any]) -> JsonObject:
    """Return a batch request for methods given with their parameters."""
    return {
        "method": "multipleRequest",
        "params": {
            "requests": [
                {"method": method} | ({"params": params} if params else {})
                for method, params in requests
            ]
        },
    }


def responses(answer: JsonObject) -> list[JsonObject]:
    """Return the sub-responses of a batch answer."""
    assert answer["error_code"] == 0
    items: list[JsonObject] = answer["result"]["responses"]
    return items


def test_camera_batch() -> None:
    """Test a batch: results, error codes, writes and unknown methods."""
    device = FakeDevice(
        responses={
            "getLedStatus": LED_RESULT,
            "setLedStatus": 0,
            "getPresetConfig": -40210,
        }
    )

    assert responses(
        device.handle(
            batch(
                ("getLedStatus", LED_PARAMS),
                ("setLedStatus", {"led": {"config": {"enabled": "off"}}}),
                ("getPresetConfig", None),
                ("getNothing", None),
            )
        )
    ) == [
        {"method": "getLedStatus", "result": LED_RESULT, "error_code": 0},
        {"method": "setLedStatus", "error_code": 0},
        {"method": "getPresetConfig", "error_code": -40210},
        {"method": "getNothing", "error_code": UNKNOWN_METHOD[TapoKasaDialect.CAMERA]},
    ]
    assert device.handle({"method": "multipleRequest"}) == {
        "result": {"responses": []},
        "error_code": 0,
    }


def test_smart_single() -> None:
    """Test un-batched methods of the SMART dialect."""
    device = FakeDevice(TapoKasaDialect.SMART, {"get_device_info": {"model": "D100C"}})

    assert device.handle({"method": "get_device_info"}) == {
        "result": {"model": "D100C"},
        "error_code": 0,
    }
    assert device.handle({"method": "get_device_usage"}) == {
        "error_code": UNKNOWN_METHOD[TapoKasaDialect.SMART]
    }
    # The native verbs exist in the camera dialect only.
    assert device.handle({"method": "get", "function": {}}) == {
        "error_code": UNKNOWN_METHOD[TapoKasaDialect.SMART]
    }


def test_callable_and_list_entries() -> None:
    """Test that callables see the parameters and lists are served in order."""
    device = FakeDevice(
        responses={
            "getEcho": lambda params: {"echo": params},
            "getSeries": [{"step": 1}, -40106, lambda params: {"step": 3}],
        }
    )

    assert device.handle(batch(("getEcho", {"value": 7})))["result"]["responses"] == [
        {"method": "getEcho", "result": {"echo": {"value": 7}}, "error_code": 0}
    ]
    assert [
        device.handle({"method": "getSeries"}).get("result", "failed") for _ in range(4)
    ] == [{"step": 1}, "failed", {"step": 3}, {"step": 3}]

    device.set("getSeries", [{"step": 10}, {"step": 11}])

    assert device.handle({"method": "getSeries"})["result"] == {"step": 10}

    device.set("getSeries", {"step": 20})

    assert device.handle({"method": "getSeries"})["result"] == {"step": 20}


def test_batch_refusal() -> None:
    """Test that an integer under the batch method refuses whole batches."""
    device = FakeDevice(
        responses={"getLedStatus": LED_RESULT, "multipleRequest": [-40401, 0]}
    )

    assert device.handle(batch(("getLedStatus", LED_PARAMS))) == {"error_code": -40401}
    assert not device.calls
    assert responses(device.handle(batch(("getLedStatus", LED_PARAMS)))) == [
        {"method": "getLedStatus", "result": LED_RESULT, "error_code": 0}
    ]


def test_native_verbs() -> None:
    """Test the get, set and do requests of the camera dialect."""
    device = FakeDevice(
        responses={
            "get": {"function": {"module_spec": {"ptz": "1"}}},
            "do": {"time_left": 3},
        }
    )

    assert device.handle(
        {"method": "get", "function": {"name": ["module_spec"]}, "cet": {}}
    ) == {"function": {"module_spec": {"ptz": "1"}}, "cet": {}, "error_code": 0}
    assert device.handle({"method": "do", "motor": {"move": {"x_coord": "10"}}}) == {
        "time_left": 3,
        "error_code": 0,
    }
    assert device.handle({"method": "set", "OSD": {"date": {"enabled": "on"}}}) == {
        "error_code": BAD_REQUEST[TapoKasaDialect.CAMERA]
    }

    device.set("set", 0)
    device.set("get", -40401)
    del device.responses["do"]

    assert device.handle({"method": "set", "OSD": {}}) == {"error_code": 0}
    assert device.handle({"method": "get", "function": {}}) == {"error_code": -40401}
    assert device.handle({"method": "do", "motor": {}}) == {
        "error_code": BAD_REQUEST[TapoKasaDialect.CAMERA]
    }

    del device.responses["get"]

    assert device.handle({"method": "get", "function": {}}) == {
        "function": {},
        "error_code": 0,
    }
    assert device.calls[0] == FakeCall(
        "get", {"function": {"name": ["module_spec"]}, "cet": {}}
    )


def test_camera_relay() -> None:
    """Test that a camera hub lets its child answer a relayed request."""
    child = FakeDevice(responses={"getLedStatus": LED_RESULT})
    hub = FakeDevice(children={CHILD_ID: child})
    inner = batch(("getLedStatus", LED_PARAMS))

    def relay(device_id: str, request: JsonObject) -> JsonObject:
        """Return the batch that relays a request to a child."""
        return batch(
            (
                "controlChild",
                {"childControl": {"device_id": device_id, "request_data": request}},
            )
        )

    assert responses(hub.handle(relay(CHILD_ID, inner))) == [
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
                    "error_code": 0,
                }
            },
            "error_code": 0,
        }
    ]
    assert responses(
        hub.handle(relay(CHILD_ID, {"method": "getLedStatus", "params": None}))
    )[0]["result"]["response_data"] == {"result": LED_RESULT, "error_code": 0}
    assert responses(hub.handle(relay("UNKNOWN", inner))) == [
        {"method": "controlChild", "error_code": BAD_REQUEST[TapoKasaDialect.CAMERA]}
    ]
    assert not hub.calls
    assert child.wire == [inner, {"method": "getLedStatus", "params": None}]
    assert child.calls == [
        FakeCall("getLedStatus", LED_PARAMS),
        FakeCall("getLedStatus", None),
    ]

    hub.set("controlChild", [-1, 0, LED_RESULT])

    assert responses(hub.handle(relay(CHILD_ID, inner))) == [
        {"method": "controlChild", "error_code": -1}
    ]
    assert len(child.wire) == 2
    assert responses(hub.handle(relay(CHILD_ID, inner)))[0]["error_code"] == 0
    assert responses(hub.handle(relay(CHILD_ID, inner)))[0]["error_code"] == 0
    assert len(child.wire) == 4
    # The relay method of the other dialect is unknown to the hub.
    assert hub.handle({"method": "control_child", "params": {}}) == {
        "error_code": UNKNOWN_METHOD[TapoKasaDialect.CAMERA]
    }


def test_smart_relay() -> None:
    """Test that a SMART hub lets its child answer a relayed request."""
    child = FakeDevice(TapoKasaDialect.SMART, {"get_device_info": {"model": "T315"}})
    hub = FakeDevice(TapoKasaDialect.SMART, children={CHILD_ID: child})

    assert hub.handle(
        {
            "method": "control_child",
            "params": {
                "device_id": CHILD_ID,
                "requestData": {"method": "get_device_info", "params": None},
            },
        }
    ) == {
        "result": {
            "responseData": {"result": {"model": "T315"}, "error_code": 0},
        },
        "error_code": 0,
    }
    assert hub.handle(
        {
            "method": "control_child",
            "params": {"device_id": "UNKNOWN", "requestData": {}},
        }
    ) == {"error_code": BAD_REQUEST[TapoKasaDialect.SMART]}
    assert hub.handle({"method": "control_child"}) == {
        "error_code": BAD_REQUEST[TapoKasaDialect.SMART]
    }


@pytest.mark.parametrize(
    ("dialect", "method", "params"),
    [
        (
            TapoKasaDialect.CAMERA,
            "getChildDeviceList",
            {"childControl": {"start_index": 10}},
        ),
        (TapoKasaDialect.SMART, "get_child_device_list", {"start_index": 10}),
    ],
)
def test_paging(dialect: TapoKasaDialect, method: str, params: JsonObject) -> None:
    """Test that a list result is served in pages from the index asked for."""
    device = FakeDevice(
        dialect, {method: {"child_device_list": CHILDREN, "start_index": 0}}
    )

    assert device.handle({"method": method})["result"] == {
        "child_device_list": CHILDREN,
        "start_index": 0,
        "sum": 14,
    }

    device.page_size = 10

    assert device.handle({"method": method})["result"] == {
        "child_device_list": CHILDREN[:10],
        "start_index": 0,
        "sum": 14,
    }
    assert device.handle({"method": method, "params": params})["result"] == {
        "child_device_list": CHILDREN[10:],
        "start_index": 10,
        "sum": 14,
    }

    device.set(method, {"child_device_list": CHILDREN, "start_index": 0, "sum": 20})

    assert device.handle({"method": method, "params": params})["result"]["sum"] == 20

    device.set(method, {"start_index": 0})

    assert device.handle({"method": method})["result"] == {"start_index": 0, "sum": 0}


def test_misbehaviour_in_batches() -> None:
    """Test the four ways a device can mistreat a batch."""
    device = FakeDevice(
        responses={"getA": {"a": 1}, "getB": -40106, "getC": {"c": 3}, "getD": {}}
    )
    request = batch(("getA", None), ("getB", None), ("getC", None), ("getD", None))

    device.reverse = True

    assert [item["method"] for item in responses(device.handle(request))] == [
        "getD",
        "getC",
        "getB",
        "getA",
    ]

    device.reverse = False
    device.drop = {"getA", "getC"}
    device.calls.clear()

    assert [item["method"] for item in responses(device.handle(request))] == [
        "getB",
        "getD",
    ]
    assert [call.method for call in device.calls] == ["getB", "getD"]
    assert device.handle({"method": "getA"}) == {"result": {"a": 1}, "error_code": 0}

    device.drop = set()
    device.unnamed = {"getA"}

    assert responses(device.handle(request))[0] == {"result": {"a": 1}, "error_code": 0}

    device.unnamed = set()
    device.halt = True

    assert responses(device.handle(request)) == [
        {"method": "getA", "result": {"a": 1}, "error_code": 0},
        {"method": "getB", "error_code": -40106},
    ]


def test_logs() -> None:
    """Test the two logs and the helpers that read the calls."""
    device = FakeDevice(
        responses={"getLedStatus": LED_RESULT, "setLedStatus": 0, "do": {}}
    )
    request = batch(("getLedStatus", LED_PARAMS), ("setLedStatus", {"led": {}}))

    device.handle(request)
    device.handle({"method": "do", "motor": {"stop": "null"}})

    assert device.wire == [request, {"method": "do", "motor": {"stop": "null"}}]
    assert device.requests() == [
        FakeCall("getLedStatus", LED_PARAMS),
        FakeCall("setLedStatus", {"led": {}}),
        FakeCall("do", {"motor": {"stop": "null"}}),
    ]
    assert device.requests("getLedStatus") == [FakeCall("getLedStatus", LED_PARAMS)]
    assert device.requests("getNothing") == []
    assert device.writes() == [
        FakeCall("setLedStatus", {"led": {}}),
        FakeCall("do", {"motor": {"stop": "null"}}),
    ]


def test_writes_are_told_from_the_catalogue_reads() -> None:
    """Test that a read is recognised by the catalogue, not by its name.

    The device has every method sent here, so that only the classification
    of the method decides.
    """
    linkage = catalog.LINKAGE_TARGETS
    device = FakeDevice(
        responses={
            linkage.method: {"dual_cam_linkage": {"people_enabled": "on"}},
            catalog.COMPONENTS.method: {"app_component": {}},
            "get": {},
            "getMotorBusyFlag": {},
            "modifyLinkageTargetSetting": 0,
            "set": 0,
        }
    )

    for method, params in (
        (linkage.method, linkage.params),
        (catalog.COMPONENTS.method, catalog.COMPONENTS.params),
        ("getMotorBusyFlag", None),
        ("modifyLinkageTargetSetting", {"dual_cam_linkage": {}}),
        ("setNothing", {"led": {}}),
    ):
        device.handle({"method": method, "params": params})
    device.handle({"method": "get", "cet": {"name": ["vhttpd"]}})
    device.handle({"method": "set", "cet": {}})

    assert [call.method for call in device.writes()] == [
        "getMotorBusyFlag",
        "modifyLinkageTargetSetting",
        "set",
    ]
    assert {
        linkage.method,
        catalog.CHIME_ALARMS.method,
        catalog.COMPONENTS.method,
        catalog.CHILD_COMPONENTS.method,
        "get",
    } <= READS
    assert READS.isdisjoint({"set", "do", "setLedStatus", "multipleRequest"})


def test_selection() -> None:
    """Test responses chosen by the parameters of each request."""
    device = FakeDevice(
        responses={
            "getLastAlarmInfo": FakeSelection(
                ({"system": {}}, {"system": {"last_alarm_info": {}}}),
                (
                    {"msg_alarm": {"name": ["chn1_msg_alarm_info", "capability"]}},
                    [{"step": 1}, -40210],
                ),
                ({"msg_alarm": {"name": ["chn1_msg_alarm_info"]}}, {"basic": 1}),
                (None, lambda params: {"echo": params}),
            )
        }
    )

    def answer(params: object) -> JsonObject:
        """Return the answer of the device to one request with parameters."""
        return device.handle({"method": "getLastAlarmInfo", "params": params})

    assert answer({"system": {"name": ["last_alarm_info"]}, "extra": 1}) == {
        "result": {"system": {"last_alarm_info": {}}},
        "error_code": 0,
    }
    full = {"msg_alarm": {"name": ["chn1_msg_alarm_info", "capability"], "table": []}}
    assert answer(full)["result"] == {"step": 1}
    assert answer({"msg_alarm": {"name": ["chn1_msg_alarm_info"]}})["result"] == {
        "basic": 1
    }
    assert answer(full) == {"error_code": -40210}
    assert answer(full) == {"error_code": -40210}
    assert answer(None)["result"] == {"echo": None}
    for unmatched in (
        {"msg_alarm": {"name": ["capability", "chn1_msg_alarm_info"]}},
        {"msg_alarm": "chn1_msg_alarm_info"},
        {"system_info": {}},
        {},
    ):
        assert answer(unmatched) == {
            "error_code": UNKNOWN_METHOD[TapoKasaDialect.CAMERA]
        }

    device.set("getLastAlarmInfo", FakeSelection(({}, {"any": 1})))

    assert answer({"system": {}})["result"] == {"any": 1}
    assert answer(None)["error_code"] == UNKNOWN_METHOD[TapoKasaDialect.CAMERA]


def test_selection_of_a_native_verb() -> None:
    """Test that a selection answers the native verbs like any other entry."""
    device = FakeDevice(
        responses={
            "do": FakeSelection(({"motor": {}}, {"time_left": 3})),
            "get": FakeSelection(({"cet": {}}, {"cet": {"vhttpd": {}}})),
        }
    )

    assert device.handle({"method": "do", "motor": {"stop": "null"}}) == {
        "time_left": 3,
        "error_code": 0,
    }
    assert device.handle({"method": "do", "preset": {}}) == {
        "error_code": BAD_REQUEST[TapoKasaDialect.CAMERA]
    }
    assert device.handle({"method": "get", "function": {}}) == {
        "function": {},
        "error_code": 0,
    }


def test_json_boundary() -> None:
    """Test that requests must be JSON and answers do not expose the table."""
    device = FakeDevice(responses={"getLedStatus": LED_RESULT})

    with pytest.raises(TypeError):
        device.handle({"method": "getLedStatus", "params": {"names": {"config"}}})

    device.handle({"method": "getLedStatus"})["result"]["led"]["config"].clear()

    assert device.responses["getLedStatus"] == {"led": {"config": {"enabled": "on"}}}


def test_load(tmp_path: Path) -> None:
    """Test that a fixture file gives a device with its children."""
    (tmp_path / "hub.json").write_text(
        dumps(
            {
                "responses": {"getDeviceInfo": {"device_info": {}}},
                "page_size": 10,
                "children": {
                    CHILD_ID: {
                        "dialect": "smart",
                        "responses": {"get_device_info": -1001},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    with patch.object(fake_device, "FIXTURES", tmp_path):
        device = FakeDevice.load("hub")

    assert device.dialect is TapoKasaDialect.CAMERA
    assert device.responses == {"getDeviceInfo": {"device_info": {}}}
    assert device.page_size == 10
    assert device.children[CHILD_ID].dialect is TapoKasaDialect.SMART
    assert device.children[CHILD_ID].responses == {"get_device_info": -1001}
    assert device.children[CHILD_ID].page_size is None
    assert not device.children[CHILD_ID].children


def test_load_selections(tmp_path: Path) -> None:
    """Test that a fixture writes responses chosen by the parameters."""
    (tmp_path / "chime.json").write_text(
        dumps(
            {
                "dialect": "smart",
                "responses": {
                    "get_chime_alarm_configure": {
                        "by_params": [
                            {"params": {"mac": "02-00-00-00-00-01"}, "response": -1},
                            {
                                "params": {"mac": "02-00-00-00-00-02"},
                                "response": [{"volume": "2"}, {"volume": "3"}],
                            },
                        ]
                    },
                    "get_pair_list": [
                        {"by_params": [{"params": None, "response": {"mac_list": []}}]},
                        -1008,
                    ],
                    "get_device_info": {"model": "D100C", "params": {"by_params": []}},
                },
            }
        ),
        encoding="utf-8",
    )

    with patch.object(fake_device, "FIXTURES", tmp_path):
        device = FakeDevice.load("chime")

    def answer(method: str, params: object = None) -> JsonObject:
        """Return the answer of the chime to one request."""
        return device.handle({"method": method, "params": params})

    assert answer("get_chime_alarm_configure", {"mac": "02-00-00-00-00-01"}) == {
        "error_code": -1
    }
    assert [
        answer("get_chime_alarm_configure", {"mac": "02-00-00-00-00-02"})["result"]
        for _ in range(3)
    ] == [{"volume": "2"}, {"volume": "3"}, {"volume": "3"}]
    assert answer("get_chime_alarm_configure", {"mac": "02-00-00-00-00-03"}) == {
        "error_code": UNKNOWN_METHOD[TapoKasaDialect.SMART]
    }
    assert answer("get_pair_list")["result"] == {"mac_list": []}
    assert answer("get_pair_list") == {"error_code": -1008}
    assert answer("get_device_info")["result"] == {
        "model": "D100C",
        "params": {"by_params": []},
    }


def test_load_refuses_a_selection_with_other_members(tmp_path: Path) -> None:
    """Test that a selection merged with a result fails instead of being lost."""
    (tmp_path / "camera.json").write_text(
        dumps({"responses": {"getAlertConfig": {"by_params": [], "msg_alarm": {}}}}),
        encoding="utf-8",
    )

    with (
        patch.object(fake_device, "FIXTURES", tmp_path),
        pytest.raises(ValueError, match="by_params"),
    ):
        FakeDevice.load("camera")


@pytest.mark.parametrize(
    "fixture_name", sorted(path.stem for path in FIXTURES.glob("*.json"))
)
def test_fixtures_answer_each_read_on_its_own(fixture_name: str) -> None:
    """Test that the reads sharing a method get their own part of a fixture.

    Every catalogue read of a selected method that a device answers is
    answered with exactly the modules and the sections its parameters name,
    by a device and by each of its children.
    """
    loaded = FakeDevice.load(fixture_name)
    queries = [
        query
        for query in (*catalog.CAMERA_QUERIES, *catalog.CHIME_QUERIES)
        if query.params
    ]
    for device in (loaded, *loaded.children.values()):
        for query in queries:
            if not isinstance(device.responses.get(query.method), FakeSelection):
                continue
            answer = device.handle({"method": query.method, "params": query.params})
            assert "result" not in answer or {
                module: set(sections) for module, sections in answer["result"].items()
            } == {
                module: {*selector.get("name", ()), *selector.get("table", ())}
                for module, selector in query.params.items()
            }, query.key


async def test_transport_delivers() -> None:
    """Test that the clear-text transport hands requests to the device."""
    device = FakeDevice(TapoKasaDialect.SMART, {"get_device_info": {"model": "D100C"}})
    transport = FakeTransport(device)

    assert transport._connection == TapoKasaConnection(
        host="192.0.2.1",
        port=443,
        encryption=TapoKasaEncryption.PASSTHROUGH,
        dialect=TapoKasaDialect.SMART,
        https=True,
    )
    assert transport.media_hash is None
    assert await transport.async_send({"method": "get_device_info"}) == {
        "result": {"model": "D100C"},
        "error_code": 0,
    }
    assert transport.sent == device.wire == [{"method": "get_device_info"}]

    transport.reset()
    await transport.async_close()

    assert (transport.resets, transport.closes) == (2, 1)

    connection = TapoKasaConnection(
        host="192.0.2.7",
        port=80,
        encryption=TapoKasaEncryption.KLAP,
        dialect=TapoKasaDialect.SMART,
        https=False,
    )
    credentials = TapoKasaCredentials(username="user@example.com", password="synthetic")
    transport = FakeTransport(device, connection, credentials)

    assert transport._connection is connection
    assert transport._credentials is credentials


async def test_transport_failures() -> None:
    """Test that queued failures replace the delivery, one per request."""
    device = FakeDevice(responses={"getLedStatus": LED_RESULT})
    transport = FakeTransport(device)
    request = batch(("getLedStatus", LED_PARAMS))
    raw = {"result": {"responses": "garbage"}}

    transport.fail(None, TapoKasaTimeoutError(), -40401, raw)

    assert (await transport.async_send(request))["error_code"] == 0
    with pytest.raises(TapoKasaTimeoutError):
        await transport.async_send(request)
    assert await transport.async_send(request) == {"error_code": -40401}
    assert await transport.async_send(request) == raw
    assert await transport.async_send(request) is not raw
    assert (await transport.async_send(request))["error_code"] == 0
    assert len(transport.sent) == 6
    assert len(device.wire) == 3
