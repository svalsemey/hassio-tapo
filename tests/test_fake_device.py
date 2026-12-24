"""Tests for the device-side model the other tests are built on.

FakeDevice is checked on small devices built in each test, one behaviour at a
time: the response table, batches and their misbehaviours, the relays of
both dialects with their refusals and their children out of reach, the lists
served in pages and their misbehaviours, the state the writes change, the
alarm, the pairing scan and the trigger logs, the time being moved by the
freezer. Property tests check the laws a client relies on over generated
lists, logs, categories and selection patterns, and every fixture of the
corpus is loaded and read.
"""

from json import dumps
from pathlib import Path
from typing import Any, Final
from unittest.mock import patch
from uuid import UUID

from custom_components.tapo_kasa.client import catalog
from custom_components.tapo_kasa.client.errors import TapoKasaTimeoutError
from custom_components.tapo_kasa.client.models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
)
from freezegun.api import FrozenDateTimeFactory
from hypothesis import given, strategies as st
import pytest

from . import fake_device
from .fake_device import (
    ALL_FIXTURES,
    BAD_REQUEST,
    CHILD_LIST,
    COMPONENT_LIST,
    HUB_FIXTURES,
    LOG_PAGE,
    PAIRING,
    READS,
    RELAYS,
    SCAN_WAIT,
    UNKNOWN_METHOD,
    FakeCall,
    FakeDevice,
    FakeSelection,
    FakeTransport,
    fixture_content,
    listed_entries,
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


def log_entries(*log_ids: int) -> list[JsonObject]:
    """Return the entries of a trigger log with ids, in the order given."""
    return [
        {"id": log_id, "timestamp": 1000 + log_id, "event": "singleClick"}
        for log_id in log_ids
    ]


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

    assert device.handle({"method": method, "params": params})["result"] == {
        "start_index": 0
    }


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
    unmatched: JsonObject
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


@pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
def test_fixtures_answer_each_read_on_its_own(fixture_name: str) -> None:
    """Test that the reads sharing a method get their own part of a fixture.

    Every catalogue read of a selected method that a device answers is
    answered with exactly the modules and the sections its parameters name,
    by a device and by each of its children.
    """
    loaded = FakeDevice.load(fixture_name)
    queries = [
        query
        for query in (*catalog.CAMERA_QUERIES, *catalog.SMART_QUERIES)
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

    answer = await transport.async_send(request)

    assert answer == raw
    assert answer is not raw
    assert (await transport.async_send(request))["error_code"] == 0
    assert len(transport.sent) == 5
    assert len(device.wire) == 2


# Identifiers of the simulated hubs and of the devices they pair.
HUB_ID: Final = "HUB00000000000000000000000000000000000001"
SENSOR_ID: Final = "SENSOR000000000000000000000000000000001"
BUTTON_ID: Final = "BUTTON000000000000000000000000000000001"

# Information of two devices waiting to be paired, and the components the
# first one negotiates.
SENSOR_INFO: Final = {
    "device_id": SENSOR_ID,
    "category": "subg.trigger.contact-sensor",
    "model": "T110",
    "nickname": "Door",
}
BUTTON_INFO: Final = {
    "device_id": BUTTON_ID,
    "category": "subg.trigger.button",
    "model": "S200B",
    "nickname": "Button",
}
SENSOR_COMPONENTS: Final = [{"id": "device", "ver_code": 2}]

# Trigger log of a child, newest first.
TRIGGER_LOGS: Final = log_entries(12, 9, 7, 4, 2, 1)

# Values a JSON document holds, for the patterns of a selection.
JSON_VALUES: Final = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=5),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.text(max_size=3), inner, max_size=3)
    ),
    max_leaves=10,
)


def relay(dialect: TapoKasaDialect, device_id: str, request: JsonObject) -> JsonObject:
    """Return the request that relays a request to a child, in a dialect."""
    method, request_key, _ = RELAYS[dialect]
    control = {"device_id": device_id, request_key: request}
    return {
        "method": method,
        "params": {"childControl": control}
        if dialect is TapoKasaDialect.CAMERA
        else control,
    }


def relayed(dialect: TapoKasaDialect, answer: JsonObject) -> JsonObject:
    """Return the answer of a child out of the answer of its hub."""
    inner: JsonObject = answer["result"][RELAYS[dialect][2]]
    return inner


def hub_info(dialect: TapoKasaDialect) -> JsonObject:
    """Return the response table of a hub that only names itself."""
    if dialect is TapoKasaDialect.SMART:
        return {"get_device_info": {"device_id": HUB_ID}}
    return {"getDeviceInfo": {"device_info": {"basic_info": {"dev_id": HUB_ID}}}}


def child_list(*entries: JsonObject) -> JsonObject:
    """Return the answer of a child list holding entries."""
    return {"child_device_list": list(entries), "start_index": 0, "sum": len(entries)}


def ask_list(hub: FakeDevice, start: int = 0) -> JsonObject:
    """Return the page of the child list of a hub that starts at an index."""
    params = {"start_index": start}
    result: JsonObject = hub.handle(
        {
            "method": CHILD_LIST[hub.dialect],
            "params": {"childControl": params}
            if hub.dialect is TapoKasaDialect.CAMERA
            else params,
        }
    )["result"]
    return result


def table(device: FakeDevice, method: str) -> JsonObject:
    """Return the object the response table of a device holds for a method."""
    result = device.responses[method]
    assert isinstance(result, dict)
    return result


def entries_of(hub: FakeDevice) -> list[JsonObject]:
    """Return the entries the child list of a hub holds."""
    return list(listed_entries(hub.responses, hub.dialect))


def smart_child(**responses: Any) -> FakeDevice:
    """Return a child of the SMART dialect that accepts every write it is sent."""
    return FakeDevice(TapoKasaDialect.SMART, responses)


def test_load_members(tmp_path: Path) -> None:
    """Test the members a fixture holds next to its responses."""
    discovery = {"result": {"device_type": "SMART.TAPOHUB"}, "secret": {}}
    (tmp_path / "hub.json").write_text(
        dumps(
            {
                "dialect": "smart",
                "encryption": "klap",
                "discovery": discovery,
                "login_version": 2,
                "responses": {"get_device_info": {"device_id": HUB_ID}},
                "children": {
                    CHILD_ID: {
                        "dialect": "smart",
                        "responses": {},
                        "trigger_logs": TRIGGER_LOGS,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    with patch.object(fake_device, "FIXTURES", tmp_path):
        device = FakeDevice.load("hub")

    assert (device.encryption, device.discovery, device.login_version) == (
        "klap",
        discovery,
        2,
    )
    assert device.trigger_logs is None
    assert device.device_id == HUB_ID
    assert device.children[CHILD_ID].trigger_logs == TRIGGER_LOGS
    assert device.children[CHILD_ID].parent is device
    assert device.children[CHILD_ID].encryption is None


@pytest.mark.parametrize(
    ("content", "unknown"),
    [
        ({"responses": {}, "trigger_logs": []}, "trigger_logs"),
        ({"responses": {}, "dialects": "smart", "child": {}}, "child, dialects"),
        (
            {"responses": {}, "children": {CHILD_ID: {"responses": {}, "pages": 1}}},
            "pages",
        ),
    ],
)
def test_load_refuses_unknown_members(content: JsonObject, unknown: str) -> None:
    """Test that a misspelt member of a fixture or of a child fails the load."""
    with pytest.raises(ValueError, match=f"^Unknown fixture members: {unknown}$"):
        FakeDevice.from_content(content)


def test_identity() -> None:
    """Test what a device answers about itself, in either dialect."""
    camera = FakeDevice(responses=hub_info(TapoKasaDialect.CAMERA))
    smart = FakeDevice(TapoKasaDialect.SMART, hub_info(TapoKasaDialect.SMART))

    assert camera.identity == {"dev_id": HUB_ID}
    assert smart.identity == {"device_id": HUB_ID}
    assert camera.device_id == smart.device_id == HUB_ID
    assert FakeDevice().identity == {}
    assert FakeDevice(TapoKasaDialect.SMART, {"get_device_info": -1}).device_id == ""


def test_uncoded_answers() -> None:
    """Test successful answers sent without their error code."""
    device = FakeDevice(responses={"getA": {"a": 1}, "setB": 0, "getC": -40106})
    device.uncoded = {"getA", "setB", "getC"}

    assert responses(
        device.handle(batch(("getA", None), ("setB", {"b": 2}), ("getC", None)))
    ) == [
        {"method": "getA", "result": {"a": 1}},
        {"method": "setB"},
        {"method": "getC", "error_code": -40106},
    ]
    assert device.handle({"method": "getA"}) == {"result": {"a": 1}}


def test_paging_misbehaviours() -> None:
    """Test the pages that repeat, restart or lose their list."""
    method = CHILD_LIST[TapoKasaDialect.SMART]
    device = FakeDevice(
        TapoKasaDialect.SMART,
        {method: {"child_device_list": CHILDREN, "start_index": 0}},
        page_size=10,
    )

    def page(start: int) -> JsonObject:
        """Return the page of the child list from an index."""
        result: JsonObject = device.handle(
            {"method": method, "params": {"start_index": start}}
        )["result"]
        return result

    device.duplicate = {method}

    assert page(0) == {"child_device_list": CHILDREN[:10], "start_index": 0, "sum": 14}
    assert page(10) == {"child_device_list": CHILDREN[9:], "start_index": 10, "sum": 14}

    device.duplicate = set()
    device.shifted = {method}

    assert page(10) == {"child_device_list": CHILDREN[:10], "start_index": 0, "sum": 14}

    device.shifted = set()
    device.missing = {method}

    assert page(0) == {"start_index": 0, "sum": 14}
    assert page(10) == {"start_index": 10, "sum": 14}


@pytest.mark.parametrize("dialect", list(TapoKasaDialect))
@pytest.mark.parametrize("total", [0, 3])
@pytest.mark.parametrize("start", [0, 10])
def test_counters_alone_answered_as_they_are(
    dialect: TapoKasaDialect, total: int, start: int
) -> None:
    """Test that a list answered with its counters alone is replayed unchanged.

    Whatever index is asked for, the hub answers what its table holds, as
    camera hubs answer both child reads.
    """
    stored = {"start_index": 0, "sum": total}
    hub = FakeDevice(dialect, {CHILD_LIST[dialect]: stored}, page_size=10)

    assert ask_list(hub, start) == stored
    assert table(hub, CHILD_LIST[dialect]) is stored


@pytest.mark.parametrize("dialect", list(TapoKasaDialect))
def test_unpairing_leaves_counters_alone(dialect: TapoKasaDialect) -> None:
    """Test that a device unpaired from a hub answering its counters alone is forgotten.

    The hub answers the removal with success and forgets the child, and its
    answers to both child reads, like its identity and the count of devices
    a camera hub announces there, stay as they are.
    """
    pairing = PAIRING[dialect]
    unlisted = {"start_index": 0, "sum": 0}
    hub = FakeDevice(
        dialect,
        hub_info(dialect)
        | {
            CHILD_LIST[dialect]: unlisted,
            COMPONENT_LIST[dialect]: unlisted,
            pairing.remove: 0,
        },
        children={CHILD_ID: smart_child()},
    )
    if dialect is TapoKasaDialect.CAMERA:
        hub.identity["child_num"] = 2
    identity = dict(hub.identity)
    items = {"child_device_list": [{"device_id": CHILD_ID}]}

    assert hub.handle(
        {
            "method": pairing.remove,
            "params": {"childControl": items}
            if dialect is TapoKasaDialect.CAMERA
            else items,
        }
    ) == {"error_code": 0}
    assert hub.children == {}
    assert table(hub, CHILD_LIST[dialect]) is unlisted
    assert table(hub, COMPONENT_LIST[dialect]) is unlisted
    assert hub.identity == identity
    assert ask_list(hub) == unlisted


@given(
    items=st.lists(st.integers(), max_size=40),
    page_size=st.integers(1, 12),
    dialect=st.sampled_from(TapoKasaDialect),
)
def test_pages_cover_the_list(
    items: list[int], page_size: int, dialect: TapoKasaDialect
) -> None:
    """Test that the pages of a list, read in turn, hold the list once."""
    method = CHILD_LIST[dialect]
    listed = [{"device_id": str(item)} for item in items]
    device = FakeDevice(
        dialect,
        {method: {"child_device_list": listed, "start_index": 0}},
        page_size=page_size,
    )
    collected: list[JsonObject] = []

    for start in range(0, max(len(items), 1), page_size):
        params = {"start_index": start}
        result = device.handle(
            {
                "method": method,
                "params": {"childControl": params}
                if dialect is TapoKasaDialect.CAMERA
                else params,
            }
        )["result"]
        assert (result["start_index"], result["sum"]) == (start, len(items))
        assert len(result["child_device_list"]) == min(page_size, len(items) - start)
        collected += result["child_device_list"]

    assert collected == listed


@pytest.mark.parametrize(
    ("dialect", "refused"),
    [
        (TapoKasaDialect.CAMERA, {"result": {"err_code": -50021}}),
        (TapoKasaDialect.SMART, {"error_code": -50021}),
    ],
)
def test_relay_refusals(dialect: TapoKasaDialect, refused: JsonObject) -> None:
    """Test a hub that refuses every relay to one child, in its own way."""
    child = smart_child(get_device_info={"model": "T110"})
    hub = FakeDevice(dialect, children={CHILD_ID: child})
    request = {"method": "get_device_info"}

    assert relayed(dialect, hub.handle(relay(dialect, CHILD_ID, request))) == {
        "result": {"model": "T110"},
        "error_code": 0,
    }

    hub.refusals[CHILD_ID] = -50021

    assert hub.handle(relay(dialect, CHILD_ID, request)) == refused
    assert len(child.wire) == 1


@pytest.mark.parametrize("dialect", list(TapoKasaDialect))
def test_relays_alone_and_in_batches(dialect: TapoKasaDialect) -> None:
    """Test that the relays a hub was sent are found alone and inside a batch.

    A relay to a device the hub does not pair is found as well, though no
    child runs it, and a batch without any relay adds none.
    """
    hub = FakeDevice(
        dialect,
        hub_info(dialect),
        children={CHILD_ID: smart_child(get_device_info={"model": "T110"})},
    )
    alone = relay(dialect, CHILD_ID, {"method": "get_device_info"})
    stranger = relay(dialect, "UNKNOWN", {"method": "get_device_info"})
    method = next(iter(hub.responses))

    hub.handle(alone)
    hub.handle(batch((method, None), (stranger["method"], stranger["params"])))
    hub.handle(batch((method, None)))

    assert hub.relays() == [alone, stranger]
    assert not hub.requests(alone["method"])


def test_camera_hub_refuses_a_batch_for_a_smart_child() -> None:
    """Test that a camera hub relays one bare request at a time to a SMART child."""
    dialect = TapoKasaDialect.CAMERA
    camera = FakeDevice(responses={"getLedStatus": LED_RESULT})
    sensor = smart_child(get_device_info={"model": "T315"})
    hub = FakeDevice(children={CHILD_ID: sensor, SENSOR_ID: camera})

    assert hub.handle(relay(dialect, CHILD_ID, batch(("get_device_info", None)))) == {
        "result": {"err_code": BAD_REQUEST[TapoKasaDialect.CAMERA]}
    }
    assert not sensor.wire
    assert relayed(
        dialect, hub.handle(relay(dialect, CHILD_ID, {"method": "get_device_info"}))
    ) == {"result": {"model": "T315"}, "error_code": 0}
    assert responses(
        relayed(
            dialect,
            hub.handle(relay(dialect, SENSOR_ID, batch(("getLedStatus", LED_PARAMS)))),
        )
    ) == [{"method": "getLedStatus", "result": LED_RESULT, "error_code": 0}]


@pytest.mark.parametrize(
    ("dialect", "entry", "offline", "online"),
    [
        (
            TapoKasaDialect.SMART,
            {"status": "online"},
            {"status": "offline"},
            {"status": "online"},
        ),
        (TapoKasaDialect.SMART, {}, {"status": "offline"}, {"status": "online"}),
        (TapoKasaDialect.CAMERA, {"online": True}, {"online": False}, {"online": True}),
    ],
)
def test_child_out_of_reach(
    dialect: TapoKasaDialect,
    entry: JsonObject,
    offline: JsonObject,
    online: JsonObject,
) -> None:
    """Test that a hub relays reads to a child out of reach but never writes."""
    child = smart_child(get_device_info={"model": "T110"}, set_device_info=0)
    listing = child_list({"device_id": CHILD_ID} | entry)
    hub = FakeDevice(
        dialect, {CHILD_LIST[dialect]: listing}, children={CHILD_ID: child}
    )
    write = {"method": "set_device_info", "params": {"nickname": "Hall"}}

    hub.offline(CHILD_ID)

    assert entries_of(hub) == [{"device_id": CHILD_ID} | offline]
    assert table(hub, CHILD_LIST[dialect])["sum"] == 1
    assert listing["child_device_list"] == [{"device_id": CHILD_ID} | entry]
    assert relayed(
        dialect, hub.handle(relay(dialect, CHILD_ID, {"method": "get_device_info"}))
    ) == {"result": {"model": "T110"}, "error_code": 0}
    with pytest.raises(TimeoutError, match=CHILD_ID):
        hub.handle(relay(dialect, CHILD_ID, write))
    assert [call.method for call in child.calls] == ["get_device_info"]

    hub.online(CHILD_ID)

    assert entries_of(hub) == [{"device_id": CHILD_ID} | online]
    assert relayed(dialect, hub.handle(relay(dialect, CHILD_ID, write))) == {
        "error_code": 0
    }


@pytest.mark.parametrize("dialect", list(TapoKasaDialect))
def test_child_out_of_reach_in_every_answer_of_a_list(
    dialect: TapoKasaDialect,
) -> None:
    """Test that a child list answered one object per call is changed in each.

    An object without the list and an answer that is no object stay as they
    are, the sum an object writes still counts its entries, and the next
    call is served the object it was due.
    """
    entry = {"device_id": CHILD_ID, "online": True}
    unlisted = {"start_index": 0, "sum": 0}
    hub = FakeDevice(
        dialect,
        {
            CHILD_LIST[dialect]: [
                child_list(entry),
                {"child_device_list": [entry], "start_index": 0},
                unlisted,
                -40210,
            ]
        },
        children={CHILD_ID: smart_child(get_device_info={}, set_device_info=0)},
    )
    write = {"method": "set_device_info", "params": {"nickname": "Hall"}}
    away = entry | {"online": False}
    assert ask_list(hub)["child_device_list"] == [entry]

    hub.offline(CHILD_ID)

    first, second, third, fourth = hub.responses[CHILD_LIST[dialect]]
    assert first == child_list(away)
    assert second == {"child_device_list": [away], "start_index": 0}
    assert third is unlisted
    assert fourth == -40210
    assert entry["online"] is True
    with pytest.raises(TimeoutError, match=CHILD_ID):
        hub.handle(relay(dialect, CHILD_ID, write))
    assert ask_list(hub)["child_device_list"] == [away]

    hub.online(CHILD_ID)

    assert entries_of(hub) == [entry, entry]
    assert ask_list(hub) == {"start_index": 0, "sum": 0}
    assert relayed(dialect, hub.handle(relay(dialect, CHILD_ID, write))) == {
        "error_code": 0
    }


@pytest.mark.parametrize("dialect", list(TapoKasaDialect))
def test_child_out_of_reach_without_a_list(dialect: TapoKasaDialect) -> None:
    """Test that a hub without a child list gets none from a change of reach."""
    hub = FakeDevice(dialect, {"getLedStatus": LED_RESULT})

    hub.offline(CHILD_ID)
    hub.online(CHILD_ID)

    assert hub.responses == {"getLedStatus": LED_RESULT}


@pytest.mark.parametrize("dialect", list(TapoKasaDialect))
def test_relist(dialect: TapoKasaDialect) -> None:
    """Test that a child is listed with changed members, those set to None removed.

    The entries of the other children, the sum and the table the hub was
    built from stay as they are.
    """
    entry = {"device_id": CHILD_ID, "online": True, "at_low_battery": False}
    other = {"device_id": "CHILD0000000000000000000000000000000002", "online": True}
    listing = child_list(entry, other)
    hub = FakeDevice(dialect, {CHILD_LIST[dialect]: listing})

    hub.relist(CHILD_ID, at_low_battery=True, online=None, nickname="SGFsbA==")

    assert entries_of(hub) == [
        {"device_id": CHILD_ID, "at_low_battery": True, "nickname": "SGFsbA=="},
        other,
    ]
    assert table(hub, CHILD_LIST[dialect])["sum"] == 2
    assert listing["child_device_list"] == [entry, other]


def test_fixture_content_is_a_copy(tmp_path: Path) -> None:
    """Test that the content of a fixture is read anew at each call.

    Each caller gets a copy of its own, read from the directory FIXTURES
    names at the time of the call.
    """
    content = fixture_content(HUB_FIXTURES[0])
    content["responses"].clear()

    assert fixture_content(HUB_FIXTURES[0])["responses"]
    (tmp_path / "hub.json").write_text(dumps({"responses": {}}), encoding="utf-8")
    with patch.object(fake_device, "FIXTURES", tmp_path):
        assert fixture_content("hub") == {"responses": {}}


def test_fixture_hub_listing_once_takes_a_child_out_of_reach() -> None:
    """Test the child of the hub that lists its children in full once only.

    The hub answers its list with the child at the first call and without
    any list after it: taking the child out of reach changes the first
    answer, and a write relayed to the child times out until it comes back.
    """
    hub = FakeDevice.load("hub_h500")
    dialect = hub.dialect
    (child_id,) = hub.children
    full, unlisted = hub.responses[CHILD_LIST[dialect]]
    write = {"method": "set_temperature_unit", "params": {"temp_unit": "fahrenheit"}}
    assert ask_list(hub)["sum"] == 1

    hub.offline(child_id)

    assert [entry["status"] for entry in entries_of(hub)] == ["offline"]
    assert hub.responses[CHILD_LIST[dialect]][1] is unlisted
    assert full["child_device_list"][0]["status"] == "online"
    with pytest.raises(TimeoutError, match=child_id):
        hub.handle(relay(dialect, child_id, write))
    assert ask_list(hub) == {"start_index": 0, "sum": 0}

    hub.online(child_id)

    assert [entry["status"] for entry in entries_of(hub)] == ["online"]
    assert relayed(dialect, hub.handle(relay(dialect, child_id, write))) == {
        "error_code": 0
    }


def test_batch_with_a_write_to_a_child_out_of_reach() -> None:
    """Test that one write in a relayed batch makes the whole batch time out."""
    dialect = TapoKasaDialect.SMART
    child = smart_child(get_device_info={}, set_device_info=0)
    hub = FakeDevice(
        dialect,
        {CHILD_LIST[dialect]: child_list({"device_id": CHILD_ID, "status": "offline"})},
        children={CHILD_ID: child},
    )

    assert responses(
        relayed(
            dialect,
            hub.handle(relay(dialect, CHILD_ID, batch(("get_device_info", None)))),
        )
    ) == [{"method": "get_device_info", "result": {}, "error_code": 0}]
    with pytest.raises(TimeoutError):
        hub.handle(
            relay(
                dialect,
                CHILD_ID,
                batch(("get_device_info", None), ("set_device_info", {"a": 1})),
            )
        )


async def test_transport_times_out_for_a_child_out_of_reach() -> None:
    """Test that the transport fails a write to a child out of reach in time."""
    dialect = TapoKasaDialect.SMART
    hub = FakeDevice(
        dialect,
        {CHILD_LIST[dialect]: child_list({"device_id": CHILD_ID, "status": "offline"})},
        children={CHILD_ID: smart_child(set_device_info=0)},
    )
    transport = FakeTransport(hub)

    with pytest.raises(TapoKasaTimeoutError):
        await transport.async_send(
            relay(dialect, CHILD_ID, {"method": "set_device_info", "params": {}})
        )
    assert len(transport.sent) == 1


def test_writes_change_the_information() -> None:
    """Test the writes merged into the information of a child and its entry."""
    dialect = TapoKasaDialect.SMART
    info = {
        "nickname": "Old",
        "avatar": "sensor",
        "led_off": 0,
        "temp_unit": "celsius",
        "child_protection": False,
    }
    entry = {"device_id": CHILD_ID, "nickname": "Old", "child_protection": False}
    child = smart_child(
        get_device_info=info,
        set_device_info=0,
        set_led_off=0,
        set_temperature_unit=0,
        set_child_protection={},
    )
    hub = FakeDevice(
        dialect, {CHILD_LIST[dialect]: child_list(entry)}, children={CHILD_ID: child}
    )

    for method, params in (
        ("set_device_info", {"nickname": "New", "avatar": "door"}),
        ("set_led_off", {"led_off": 1}),
        ("set_temperature_unit", {"temp_unit": "fahrenheit"}),
        ("set_child_protection", {"enable": True}),
    ):
        hub.handle(relay(dialect, CHILD_ID, {"method": method, "params": params}))

    assert table(child, "get_device_info") == {
        "nickname": "New",
        "avatar": "door",
        "led_off": 1,
        "temp_unit": "fahrenheit",
        "child_protection": True,
    }
    assert entries_of(hub) == [
        {"device_id": CHILD_ID, "nickname": "New", "child_protection": True}
    ]
    assert info["nickname"] == entry["nickname"] == "Old"
    assert [call.method for call in child.writes()] == [
        "set_device_info",
        "set_led_off",
        "set_temperature_unit",
        "set_child_protection",
    ]


def test_writes_without_information_or_listing() -> None:
    """Test writes to devices that have no information or no list entry to change."""
    dialect = TapoKasaDialect.SMART
    child = smart_child(set_device_info=0)
    listing = child_list({"device_id": SENSOR_ID, "nickname": "Old"})
    hub = FakeDevice(
        dialect,
        {CHILD_LIST[dialect]: [listing, {"sum": 1}]},
        children={CHILD_ID: child},
    )
    alone = smart_child(get_device_info={"nickname": "Old"}, set_device_info=0)

    hub.handle(
        relay(
            dialect,
            CHILD_ID,
            {"method": "set_device_info", "params": {"nickname": "New"}},
        )
    )
    alone.handle({"method": "set_device_info", "params": {"nickname": "New"}})

    assert "get_device_info" not in child.responses
    assert hub.responses[CHILD_LIST[dialect]] == [listing, {"sum": 1}]
    assert table(alone, "get_device_info") == {"nickname": "New"}


def test_writes_that_replace_a_read() -> None:
    """Test the writes whose parameters become the answer of a read."""
    device = smart_child(
        get_led_info={"led_rule": "always"},
        set_led_info=0,
        get_alarm_configure={"type": "Alarm 1", "volume": "high", "duration": 0},
        set_alarm_configure=0,
        get_auto_update_info={"enable": False},
        set_auto_update_info=0,
    )
    alarm = {"type": "Doorbell Ring 2", "volume": "low", "duration": 30}

    for method, params in (
        ("set_led_info", {"led_rule": "never"}),
        ("set_alarm_configure", alarm),
        ("set_auto_update_info", {"enable": True, "time": 180}),
    ):
        device.handle({"method": method, "params": params})
    device.calls[1].params["volume"] = "changed"

    assert device.handle({"method": "get_led_info"})["result"] == {"led_rule": "never"}
    assert device.handle({"method": "get_alarm_configure"})["result"] == alarm
    assert device.handle({"method": "get_auto_update_info"})["result"] == {
        "enable": True,
        "time": 180,
    }


def test_writes_that_fail() -> None:
    """Test that a failed write changes nothing unless the device applies it anyway."""
    device = smart_child(get_device_info={"nickname": "A"}, set_device_info=-1)
    rename = {"method": "set_device_info", "params": {"nickname": "B"}}

    assert device.handle(rename) == {"error_code": -1}
    assert device.handle({"method": "set_led_off", "params": {"led_off": 1}}) == {
        "error_code": UNKNOWN_METHOD[TapoKasaDialect.SMART]
    }
    assert table(device, "get_device_info") == {"nickname": "A"}
    assert [call.method for call in device.writes()] == ["set_device_info"]

    device.applies_on_error = {"set_device_info"}

    assert device.handle(rename) == {"error_code": -1}
    assert table(device, "get_device_info") == {"nickname": "B"}


def test_alarm(freezer: FrozenDateTimeFactory) -> None:
    """Test the alarm a hub plays for a time, until stopped, or once."""
    device = smart_child(
        get_device_info={"in_alarm": False, "in_alarm_source": ""},
        play_alarm=0,
        stop_alarm=0,
        get_led_info={"in_alarm": False},
    )

    def in_alarm() -> bool:
        """Return whether the hub reports its alarm on."""
        info = device.handle({"method": "get_device_info"})["result"]
        assert info["in_alarm_source"] == ""
        state: bool = info["in_alarm"]
        return state

    def play(**params: Any) -> None:
        """Play the alarm of the hub."""
        assert device.handle({"method": "play_alarm", "params": params}) == {
            "error_code": 0
        }

    assert not in_alarm()

    play(alarm_duration=0)

    assert not in_alarm()

    play(alarm_type="Alarm 1", alarm_duration=10)
    freezer.tick(9)

    assert in_alarm()

    freezer.tick(1)

    assert not in_alarm()

    play(alarm_volume="low")
    freezer.tick(86400)

    assert in_alarm()
    assert device.handle({"method": "get_led_info"})["result"] == {"in_alarm": False}

    device.handle({"method": "stop_alarm"})

    assert not in_alarm()


def test_alarm_without_state() -> None:
    """Test that a device without alarm state reports none after a play."""
    device = smart_child(get_device_info={"model": "H100"}, play_alarm=0)

    device.handle({"method": "play_alarm"})

    assert device.handle({"method": "get_device_info"})["result"] == {"model": "H100"}


@pytest.mark.parametrize(
    ("dialect", "scope"),
    [
        (
            TapoKasaDialect.SMART,
            lambda categories: {
                "scan_list": [{"category": category} for category in categories]
            },
        ),
        (
            TapoKasaDialect.CAMERA,
            lambda categories: {"childControl": {"category": categories}},
        ),
    ],
)
def test_pairing(
    freezer: FrozenDateTimeFactory,
    dialect: TapoKasaDialect,
    scope: Any,
) -> None:
    """Test a scan that finds the devices offered, then their pairing and removal."""
    pairing = PAIRING[dialect]
    hub = FakeDevice(
        dialect,
        hub_info(dialect)
        | {
            CHILD_LIST[dialect]: child_list(),
            COMPONENT_LIST[dialect]: {"child_component_list": [], "start_index": 0},
        }
        | dict.fromkeys((pairing.scan, pairing.add, pairing.remove), 0),
    )
    sensor = smart_child(
        get_device_info=SENSOR_INFO,
        component_nego={"component_list": SENSOR_COMPONENTS},
    )
    button = smart_child(get_device_info=BUTTON_INFO)

    def found(*categories: str) -> JsonObject:
        """Return what the scan found among categories, every one without any."""
        result: JsonObject = hub.handle(
            {"method": pairing.found, "params": scope(list(categories))}
        )["result"]
        return result

    def change(method: str, *device_ids: str) -> None:
        """Pair or unpair devices."""
        items = {"child_device_list": [{"device_id": item} for item in device_ids]}
        assert hub.handle(
            {
                "method": method,
                "params": {"childControl": items}
                if dialect is TapoKasaDialect.CAMERA
                else items,
            }
        ) == {"error_code": 0}

    hub.offer(sensor)
    hub.offer(button)

    assert found() == {
        "child_device_list": [],
        "scan_status": "idle",
        "scan_wait_time": SCAN_WAIT,
    }

    hub.handle({"method": pairing.scan})
    freezer.tick(SCAN_WAIT - 1)

    assert found() == {
        "child_device_list": [
            {
                "device_id": SENSOR_ID,
                "category": "subg.trigger.contact-sensor",
                "device_model": "T110",
                "name": "Door",
            },
            {
                "device_id": BUTTON_ID,
                "category": "subg.trigger.button",
                "device_model": "S200B",
                "name": "Button",
            },
        ],
        "scan_status": "scanning",
        "scan_wait_time": SCAN_WAIT,
    }
    assert [
        item["device_id"] for item in found("subg.trigger.button")["child_device_list"]
    ] == [BUTTON_ID]
    assert len(found("subg.trigger", "subg.trv")["child_device_list"]) == 2
    assert found("subg.trig")["child_device_list"] == []

    freezer.tick(1)

    assert found()["scan_status"] == "idle"
    assert len(found()["child_device_list"]) == 2

    change(pairing.add, SENSOR_ID, "UNKNOWN")

    assert hub.children == {SENSOR_ID: sensor}
    assert sensor.parent is hub
    assert list(hub.offered) == [BUTTON_ID]
    assert entries_of(hub) == [SENSOR_INFO | {"parent_device_id": HUB_ID}]
    assert table(hub, CHILD_LIST[dialect])["sum"] == 1
    assert table(hub, COMPONENT_LIST[dialect])["child_component_list"] == [
        {"device_id": SENSOR_ID, "component_list": SENSOR_COMPONENTS}
    ]
    assert relayed(
        dialect, hub.handle(relay(dialect, SENSOR_ID, {"method": "get_device_info"}))
    ) == {"result": SENSOR_INFO, "error_code": 0}

    change(pairing.add, BUTTON_ID)

    assert table(hub, COMPONENT_LIST[dialect])["child_component_list"][1] == {
        "device_id": BUTTON_ID,
        "component_list": [],
    }

    change(pairing.remove, SENSOR_ID, "UNKNOWN")

    assert list(hub.children) == [BUTTON_ID]
    assert [entry["device_id"] for entry in entries_of(hub)] == [BUTTON_ID]
    assert table(hub, CHILD_LIST[dialect])["sum"] == 1
    assert [
        item["device_id"]
        for item in table(hub, COMPONENT_LIST[dialect])["child_component_list"]
    ] == [BUTTON_ID]


def test_pairing_reads_the_table_first() -> None:
    """Test that a scan is computed only for a hub that has the scan method."""
    pairing = PAIRING[TapoKasaDialect.SMART]
    silent = FakeDevice(TapoKasaDialect.SMART)
    scripted = FakeDevice(
        TapoKasaDialect.SMART,
        {pairing.scan: 0, pairing.found: {"child_device_list": [], "scan_status": "x"}},
    )
    unlisted = FakeDevice(TapoKasaDialect.SMART, {pairing.add: 0})
    unlisted.offer(smart_child(get_device_info=SENSOR_INFO))

    assert silent.handle({"method": pairing.found}) == {
        "error_code": UNKNOWN_METHOD[TapoKasaDialect.SMART]
    }
    assert scripted.handle({"method": pairing.found})["result"]["scan_status"] == "x"

    unlisted.handle(
        {
            "method": pairing.add,
            "params": {"child_device_list": [{"device_id": SENSOR_ID}]},
        }
    )

    assert list(unlisted.children) == [SENSOR_ID]
    assert unlisted.responses == {pairing.add: 0}


def test_trigger_logs() -> None:
    """Test the pages of a trigger log, newest first."""
    device = FakeDevice(TapoKasaDialect.SMART, trigger_logs=TRIGGER_LOGS)

    def logs(**params: Any) -> JsonObject:
        """Return the answer to a read of the trigger log."""
        return device.handle({"method": "get_trigger_logs", "params": params})

    def ids(**params: Any) -> list[int]:
        """Return the ids of the entries a read of the trigger log answers."""
        return [entry["id"] for entry in logs(**params)["result"]["logs"]]

    assert logs()["result"] == {
        "logs": [
            entry | {"eventId": fake_device._event_id(entry["id"])}
            for entry in TRIGGER_LOGS[:LOG_PAGE]
        ],
        "start_id": 12,
        "sum": 6,
    }
    assert ids(start_id=0, page_size=2) == [12, 9]
    assert ids(start_id=7, page_size=2) == [7, 4]
    assert ids(start_id=8, page_size=10) == [7, 4, 2, 1]
    assert logs(start_id=1)["result"]["start_id"] == 1

    device.inclusive_logs = False

    assert ids(start_id=7, page_size=2) == [4, 2]
    assert logs(start_id=1)["result"] == {"logs": [], "start_id": 0, "sum": 6}

    device.log_page_limit = 3

    assert ids(page_size=3) == [12, 9, 7]
    assert logs(page_size=4) == {"error_code": BAD_REQUEST[TapoKasaDialect.SMART]}
    assert logs() == {"error_code": BAD_REQUEST[TapoKasaDialect.SMART]}

    device.set("get_trigger_logs", -1001)

    assert logs() == {"error_code": -1001}
    assert FakeDevice(TapoKasaDialect.SMART).handle({"method": "get_trigger_logs"}) == {
        "error_code": UNKNOWN_METHOD[TapoKasaDialect.SMART]
    }


def test_log_events(freezer: FrozenDateTimeFactory) -> None:
    """Test the events recorded under the ids a hub shares among its children."""
    freezer.move_to("2026-12-20 12:00:00+00:00")
    first = FakeDevice(TapoKasaDialect.SMART, trigger_logs=[TRIGGER_LOGS[0]])
    second = FakeDevice(TapoKasaDialect.SMART, trigger_logs=[])
    third = FakeDevice(TapoKasaDialect.SMART)
    hub = FakeDevice(
        TapoKasaDialect.SMART,
        children={CHILD_ID: first, SENSOR_ID: second, BUTTON_ID: third},
    )

    assert hub.log(SENSOR_ID, "open") == 13
    assert hub.log(BUTTON_ID, "rotation", {"rotate_deg": -30}) == 14

    hub.last_log_id = 40

    assert hub.log(CHILD_ID, "doubleClick") == 41
    assert second.trigger_logs == [{"id": 13, "timestamp": 1797768000, "event": "open"}]
    assert third.trigger_logs == [
        {
            "id": 14,
            "timestamp": 1797768000,
            "event": "rotation",
            "params": {"rotate_deg": -30},
        }
    ]
    assert first.trigger_logs is not None
    assert [entry["id"] for entry in first.trigger_logs] == [41, 12]
    assert (
        relayed(
            TapoKasaDialect.SMART,
            hub.handle(
                relay(
                    TapoKasaDialect.SMART,
                    CHILD_ID,
                    {"method": "get_trigger_logs", "params": {"start_id": 0}},
                )
            ),
        )["result"]["start_id"]
        == 41
    )


@given(
    ids=st.lists(st.integers(1, 10**6), unique=True, max_size=30),
    page_size=st.integers(1, 8),
)
def test_trigger_log_pages_cover_the_log(ids: list[int], page_size: int) -> None:
    """Test that reading on from below the last id read gives every entry once."""
    stored = [
        {"id": log_id, "timestamp": 0, "event": "open"}
        for log_id in sorted(ids, reverse=True)
    ]
    device = FakeDevice(TapoKasaDialect.SMART, trigger_logs=stored)
    device.inclusive_logs = False
    pages: list[list[int]] = []
    start = 0

    while not pages or len(pages[-1]) == page_size:
        result = device.handle(
            {
                "method": "get_trigger_logs",
                "params": {"start_id": start, "page_size": page_size},
            }
        )["result"]
        pages.append(page := [entry["id"] for entry in result["logs"]])
        assert result["sum"] == len(ids)
        assert result["start_id"] == (page[0] if page else 0)
        start = page[-1] if page else start

    assert [log_id for page in pages for log_id in page] == sorted(ids, reverse=True)
    assert len(pages) == len(ids) // page_size + 1


@given(log_ids=st.lists(st.integers(0, 2**63 - 1), unique=True, max_size=20))
def test_event_ids(log_ids: list[int]) -> None:
    """Test that every log id gets its own stable event identifier."""
    event_ids = [fake_device._event_id(log_id) for log_id in log_ids]

    assert len(set(event_ids)) == len(log_ids)
    assert event_ids == [fake_device._event_id(log_id) for log_id in log_ids]
    assert all(UUID(event_id).version == 4 for event_id in event_ids)


@given(
    parts=st.lists(
        st.text(alphabet="ab-", min_size=1, max_size=3), min_size=1, max_size=4
    ),
    cut=st.integers(1, 4),
)
def test_category_scopes(parts: list[str], cut: int) -> None:
    """Test that a category is within each scope made of its first parts only."""
    category = ".".join(parts)
    scope = ".".join(parts[:cut])

    assert fake_device._within(category, scope)
    assert not fake_device._within(category, f"{scope}c")
    assert not fake_device._within(category, f"{category}.c")
    assert not fake_device._within(None, scope)


@given(value=JSON_VALUES)
def test_selection_patterns(value: Any) -> None:
    """Test that a value contains itself and that only objects contain {}."""
    assert fake_device._contains(value, value)
    assert fake_device._contains(value, {}) is isinstance(value, dict)
    assert fake_device._contains({"key": value}, {"key": value})
    assert not fake_device._contains({}, {"key": value})


@pytest.mark.parametrize("fixture_name", HUB_FIXTURES)
def test_fixture_hubs_list_their_children(fixture_name: str) -> None:
    """Test that the child list of every hub fixture is read whole, page by page."""
    hub = FakeDevice.load(fixture_name)
    listed: list[JsonObject] = []
    start = 0

    while True:
        result = ask_list(hub, start)
        listed += result.get("child_device_list", [])
        if (start := start + (hub.page_size or 10)) >= result["sum"]:
            break

    assert [entry["device_id"] for entry in listed] == [
        entry["device_id"] for entry in entries_of(hub)
    ]
    assert all(
        hub.children[entry["device_id"]].parent is hub
        for entry in listed
        if entry["device_id"] in hub.children
    )


def test_fixture_trigger_log_out_of_order() -> None:
    """Test that the log of a hub fixture is served in the order it was stored."""
    hub = FakeDevice.load("hub_h100")
    button = next(
        entry["device_id"] for entry in entries_of(hub) if entry["model"] == "S200B"
    )

    assert [
        entry["id"]
        for entry in relayed(
            TapoKasaDialect.SMART,
            hub.handle(
                relay(
                    TapoKasaDialect.SMART,
                    button,
                    {"method": "get_trigger_logs", "params": {"start_id": 0}},
                )
            ),
        )["result"]["logs"]
    ] == [4205, 4160, 4163, 4156]
