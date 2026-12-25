"""Tests for the ONVIF client of the Tapo / Kasa client.

The pure functions that build the envelopes and read the answers are tested
on their own, on documents written in the tests. The client runs against
OnvifWire, a camera simulated on the HTTP mock that parses every envelope,
checks the password digest against its own clock and keeps the pull-point
subscriptions. The local clock of the client is fixed hours behind the
device clock, so that a token dated by the local clock would be refused.
"""

import asyncio
from base64 import b64decode
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
import logging
import random
import string
from typing import Final
from unittest.mock import patch
from xml.etree.ElementTree import Element

from aiohttp import ClientConnectionError, ClientSession, ServerDisconnectedError
from custom_components.tapo_kasa.client import DEFAULT_TIMEOUT, onvif
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaResponseError,
    TapoKasaUnsupportedError,
)
from custom_components.tapo_kasa.client.models import TapoKasaCredentials
from custom_components.tapo_kasa.client.onvif import (
    ANY_ITEM,
    ONVIF_TOPICS,
    PULL_LIMIT,
    PULL_TIMEOUT,
    SUBSCRIPTION_LIFETIME,
    TapoKasaOnvifClient,
    TapoKasaOnvifDetection,
    TapoKasaOnvifEvent,
    TapoKasaOnvifSubscriptionError,
    addressing_headers,
    announced_port,
    build_envelope,
    detection,
    duration,
    is_auth_fault,
    item_state,
    normalize_topic,
    origin,
    parse_answer,
    parse_envelope,
    parse_events,
    parse_events_address,
    parse_lifetime,
    parse_subscription,
    parse_system_time,
    parse_time,
    password_digest,
    rebase_address,
    time_request,
    username_token,
    zulu,
)
from defusedxml.ElementTree import fromstring
from hypothesis import given, strategies as st
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from yarl import URL

from .wire_onvif import (
    ANNOUNCED_HOST,
    DEVICE_TIME,
    HOST,
    INVALID,
    NOT_AUTHORIZED,
    NOT_SUPPORTED,
    PASSWORD,
    TEV,
    UNKNOWN_SUBSCRIPTION,
    USERNAME,
    OnvifFault,
    OnvifWire,
    envelope,
    fault,
    notification,
)

# Local clock of the client, 2 h 34 min 56 s behind the device clock.
CLIENT_TIME: Final = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)

# Account of the simulated camera.
CREDENTIALS: Final = TapoKasaCredentials(username=USERNAME, password=PASSWORD)

# Known-answer vector of the password digest: nonce, creation time, the
# digest of the synthetic password and the nonce as written in the token.
VECTOR_NONCE: Final = bytes(range(16))
VECTOR_CREATED: Final = "2026-12-20T10:00:00Z"
VECTOR_DIGEST: Final = "CVoWuCnmW9iE613GD0nFti21Elg="
VECTOR_NONCE_TEXT: Final = "AAECAwQFBgcICQoLDA0ODw=="

# Topics of the plain motion detection and of the smart detections.
MOTION: Final = "tns1:RuleEngine/CellMotionDetector/Motion"
SMART: Final = "tns1:RuleEngine/TPSmartEventDetector/TPSmartEvent"

# Address of the event service and of the first subscription, as announced,
# and the path of that subscription.
EVENTS_ADDRESS: Final = f"http://{ANNOUNCED_HOST}:2020/onvif/service"
SUBSCRIPTION_PATH: Final = "/event-1024_1024"
SUBSCRIPTION_ADDRESS: Final = f"http://{ANNOUNCED_HOST}:1024{SUBSCRIPTION_PATH}"

# Operations of the camera that create a subscription, in order.
SUBSCRIBE: Final = [
    "GetSystemDateAndTime",
    "GetCapabilities",
    "CreatePullPointSubscription",
    "SetSynchronizationPoint",
]

# Logger of the ONVIF client.
ONVIF_LOGGER: Final = "custom_components.tapo_kasa.client.onvif"

# Topic of a detector that the topic table does not list, as a camera
# announces it.
INTRUSION_DETECTOR: Final = "tns1:RuleEngine/IntrusionDetector/Intrusion"

# Reference parameter a device may attach to a subscription.
REFERENCE: Final = (
    '<dn:SubscriptionId xmlns:dn="http://example.invalid/dn">7</dn:SubscriptionId>'
)


def _body(xml: str) -> Element:
    """Return the first body element of an envelope written by the device."""
    return parse_envelope(envelope(xml))


@pytest.fixture
def wire(aioclient_mock: AiohttpClientMocker) -> OnvifWire:
    """Return the simulated camera."""
    return OnvifWire(aioclient_mock)


@pytest.fixture
def client(session: ClientSession) -> TapoKasaOnvifClient:
    """Return a client whose local clock is fixed behind the device clock."""
    return TapoKasaOnvifClient(session, HOST, CREDENTIALS, clock=lambda: CLIENT_TIME)


def test_password_digest_vector() -> None:
    """Test the password digest and the token against the known answer."""
    assert password_digest(PASSWORD, VECTOR_NONCE, VECTOR_CREATED) == VECTOR_DIGEST
    token = username_token(
        TapoKasaCredentials(username="viewer<&>", password=PASSWORD),
        nonce=VECTOR_NONCE,
        created=datetime(
            2026, 12, 20, 11, 0, 0, 500, tzinfo=timezone(timedelta(hours=1))
        ),
    )
    assert f">{VECTOR_DIGEST}<" in token
    assert f">{VECTOR_NONCE_TEXT}<" in token
    assert f"<wsu:Created>{VECTOR_CREATED}</wsu:Created>" in token
    assert "<wsse:Username>viewer&lt;&amp;&gt;</wsse:Username>" in token
    assert PASSWORD not in token


def test_envelope() -> None:
    """Test that an envelope parses back, with its headers only when given."""
    bare = fromstring(build_envelope("<tds:GetSystemDateAndTime/>"))
    assert [child.tag for child in bare] == [
        "{http://www.w3.org/2003/05/soap-envelope}Body"
    ]
    headed = fromstring(
        build_envelope(
            "<wsnt:Unsubscribe/>",
            addressing_headers("urn:a&b", "http://x/?a=1&b=2", message_id="urn:uuid:1"),
            REFERENCE,
        )
    )
    header = headed[0]
    assert [child.text for child in header] == [
        "urn:a&b",
        "urn:uuid:1",
        "http://x/?a=1&b=2",
        "7",
    ]
    assert headed[1][0].tag == "{http://docs.oasis-open.org/wsn/b-2}Unsubscribe"


def test_time_request() -> None:
    """Test the body that sets the clock: manual mode, no time zone."""
    body = fromstring(
        build_envelope(
            time_request(
                datetime(2026, 3, 1, 2, 3, 4, tzinfo=timezone(timedelta(hours=2))),
                daylight_savings=True,
            )
        )
    )[0][0]
    assert [child.tag.rpartition("}")[2] for child in body] == [
        "DateTimeType",
        "DaylightSavings",
        "UTCDateTime",
    ]
    assert [child.text for child in body.iter() if child.text] == [
        "Manual",
        "true",
        "0",
        "3",
        "4",
        "2026",
        "3",
        "1",
    ]


@pytest.mark.parametrize(
    ("topic", "normalised"),
    [
        (MOTION, MOTION),
        (f" {MOTION}//.", MOTION),
        (f"{MOTION}/", MOTION),
        (
            "ns2:RuleEngine/CellMotionDetector/Motion.",
            "ns2:RuleEngine/CellMotionDetector/Motion",
        ),
        ("", ""),
    ],
)
def test_normalize_topic(topic: str, normalised: str) -> None:
    """Test that blanks and trailing separators go, the prefix stays."""
    assert normalize_topic(topic) == normalised


@pytest.mark.parametrize(
    ("topic", "item", "key"),
    [
        (MOTION, "IsMotion", TapoKasaOnvifDetection.MOTION),
        (MOTION, "State", TapoKasaOnvifDetection.MOTION),
        (SMART, "IsMotion", None),
        (
            "tns1:RuleEngine/TamperDetector/Tamper",
            "State",
            TapoKasaOnvifDetection.TAMPER,
        ),
        (SMART, "IsPet", TapoKasaOnvifDetection.PET),
        (SMART, "IsPackagePickup", TapoKasaOnvifDetection.PACKAGE_PICKUP),
        (
            "tns1:RuleEngine/CellMotionDetector/Intrusion",
            "IsIntrusion",
            TapoKasaOnvifDetection.INTRUSION,
        ),
        (
            "tns1:RuleEngine/LineCrossDetector/LineCross",
            "IsLineCross",
            TapoKasaOnvifDetection.LINE_CROSSING,
        ),
        (
            "tns1:RuleEngine/FieldDetector/ObjectsInside",
            "IsInside",
            TapoKasaOnvifDetection.INTRUSION,
        ),
        (
            "tns1:RuleEngine/MyRuleDetector/DogCatDetect",
            "State",
            TapoKasaOnvifDetection.PET,
        ),
        ("tns1:Device/Trigger/Relay", "LogicalState", None),
        (INTRUSION_DETECTOR, "IsIntrusion", TapoKasaOnvifDetection.INTRUSION),
        (INTRUSION_DETECTOR, "IsPeople", TapoKasaOnvifDetection.PERSON),
        (INTRUSION_DETECTOR, "State", None),
        (INTRUSION_DETECTOR, "IsMotion", None),
        (
            "tns1:RuleEngine/NewDetector/Thing",
            "IsVehicle",
            TapoKasaOnvifDetection.VEHICLE,
        ),
        ("tns1:RuleEngine/IntrusionDetector", "IsIntrusion", None),
        (f"{INTRUSION_DETECTOR}/Extra", "IsIntrusion", None),
        ("tns1:RuleEngine/Intrusion/Intrusion", "IsIntrusion", None),
        ("ns2:RuleEngine/IntrusionDetector/Intrusion", "IsIntrusion", None),
        ("tns1:VideoSource/IntrusionDetector/Intrusion", "IsIntrusion", None),
    ],
)
def test_detection(topic: str, item: str, key: TapoKasaOnvifDetection | None) -> None:
    """Test the lookup of a topic and a data item in the table.

    A detector topic of the rule engine the table does not list takes the
    vendor items of the smart detections, and nothing else.
    """
    assert detection(topic, item) is key


@pytest.mark.parametrize(
    ("name", "value", "state"),
    [
        ("IsMotion", "true", True),
        ("IsMotion", " FALSE ", False),
        ("IsMotion", "1", True),
        ("IsMotion", " 0 ", False),
        ("IsVehicle", "1", True),
        ("IsMotion", "2", None),
        ("IsMotion", "01", None),
        ("IsMotion", "yes", None),
        ("State", "true", True),
        ("State", "1", None),
        ("Count", "0", None),
        ("Isolated", "1", None),
        ("Is", "1", None),
        ("isMotion", "1", None),
        ("", "1", None),
    ],
)
def test_item_state(name: str, value: str, state: bool | None) -> None:
    """Test that 1 and 0 are only booleans for the data item of a detection."""
    assert item_state(name, value) is state


@given(st.text(max_size=12), st.text(max_size=8))
def test_item_state_spellings(name: str, value: str) -> None:
    """Test that only the spellings of xs:boolean read as a boolean.

    True and false are read for any item, 1 and 0 only for an item named Is
    followed by a capital letter.
    """
    detection_item = (
        len(name) > 2 and name[:2] == "Is" and name[2] in string.ascii_uppercase
    )
    expected = {"true": True, "false": False} | (
        {"1": True, "0": False} if detection_item else {}
    )
    assert item_state(name, value) is expected.get(value.strip().lower())


def test_topic_table() -> None:
    """Test that the table is normalised and covers every detection."""
    assert all(normalize_topic(topic) == topic for topic in ONVIF_TOPICS)
    assert {key for items in ONVIF_TOPICS.values() for key in items.values()} == set(
        TapoKasaOnvifDetection
    )
    assert all(
        item == ANY_ITEM or item.startswith("Is")
        for items in ONVIF_TOPICS.values()
        for item in items
    )


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ("2026-12-20T12:35:00Z", datetime(2026, 12, 20, 12, 35, tzinfo=UTC)),
        (
            "2026-12-20T13:35:00.250+01:00",
            datetime(2026, 12, 20, 12, 35, 0, 250000, tzinfo=UTC),
        ),
        (" 2026-12-20T12:35:00 ", datetime(2026, 12, 20, 12, 35, tzinfo=UTC)),
        ("0000-00-00T00:00:00Z", None),
        ("0001-01-01T00:00:00+01:00", None),
        ("9999-12-31T23:59:59-01:00", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_time(text: str | None, parsed: datetime | None) -> None:
    """Test that times end in UTC and invalid ones read as None."""
    assert parse_time(text) == parsed


def test_time_formats() -> None:
    """Test the absolute and relative times written by the client."""
    assert zulu(
        datetime(2026, 12, 20, 13, 0, 0, 999999, tzinfo=timezone(timedelta(hours=1)))
    ) == ("2026-12-20T12:00:00Z")
    assert zulu(datetime(2026, 12, 20, 12, 0)) == "2026-12-20T12:00:00Z"
    assert duration(600.9) == "PT600S"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not xml",
        b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY l "lol">]><l>&l;</l>',
        b'<!DOCTYPE x SYSTEM "http://example.invalid/x.dtd"><x/>',
        b"<Body><x/></Body>",
        b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"/>',
        b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body/></s:Envelope>',
    ],
)
def test_parse_envelope_refuses(data: bytes) -> None:
    """Test that malformed, typed or empty documents are refused."""
    with pytest.raises(TapoKasaResponseError):
        parse_envelope(data)


def test_parse_envelope_soap11() -> None:
    """Test that an envelope of SOAP 1.1 is read the same way."""
    assert (
        parse_envelope(
            b'<e:Envelope xmlns:e="http://schemas.xmlsoap.org/soap/envelope/">'
            b"<e:Header/><e:Body><Answer/></e:Body></e:Envelope>"
        ).tag
        == "Answer"
    )


@pytest.mark.parametrize(
    ("body", "auth"),
    [
        (NOT_AUTHORIZED, True),
        (fault("SOAP-ENV:Sender", "wsse:FailedAuthentication", "Denied"), True),
        (fault("SOAP-ENV:Sender", "wsse:InvalidSecurity", "Refused"), True),
        (fault("SOAP-ENV:Sender", "wsse:FailedCheck", "Refused"), True),
        (NOT_SUPPORTED, False),
        (fault("SOAP-ENV:Sender", "ter:InvalidArgVal", "error time"), False),
        (
            b'<e:Envelope xmlns:e="http://schemas.xmlsoap.org/soap/envelope/"><e:Body>'
            b"<e:Fault><faultcode>e:Client</faultcode>"
            b"<faultstring>Not Authorized</faultstring></e:Fault></e:Body></e:Envelope>",
            True,
        ),
    ],
)
def test_is_auth_fault(body: bytes, auth: bool) -> None:
    """Test that faults about credentials are told from the others."""
    assert is_auth_fault(parse_envelope(body)) is auth


@pytest.mark.parametrize(
    ("status", "body", "subscription", "error"),
    [
        (401, b"", False, TapoKasaAuthError),
        (400, NOT_AUTHORIZED, True, TapoKasaAuthError),
        (500, NOT_SUPPORTED, False, TapoKasaResponseError),
        (500, NOT_SUPPORTED, True, TapoKasaOnvifSubscriptionError),
        (200, NOT_SUPPORTED, False, TapoKasaResponseError),
        (500, b"<html/>", True, TapoKasaOnvifSubscriptionError),
        (500, b"oops", False, TapoKasaResponseError),
        (200, b"oops", True, TapoKasaResponseError),
        (404, envelope("<tds:GetFooResponse/>"), True, TapoKasaOnvifSubscriptionError),
        (200, envelope("<tds:GetBarResponse/>"), False, TapoKasaResponseError),
    ],
)
def test_parse_answer_failures(
    status: int, body: bytes, subscription: bool, error: type[Exception]
) -> None:
    """Test the failure an answer tells, by status, fault and element."""
    with pytest.raises(error) as raised:
        parse_answer(status, body, operation="GetFoo", subscription=subscription)
    assert type(raised.value) is error
    assert str(raised.value) in {
        "Credentials refused by the device",
        "Unexpected answer from the device",
        "Event subscription not served by the device",
    }


def test_parse_answer() -> None:
    """Test that the response element of the operation is returned."""
    assert parse_answer(
        200, envelope("<tds:GetFooResponse/>"), operation="GetFoo"
    ).tag == ("{http://www.onvif.org/ver10/device/wsdl}GetFooResponse")


def _clock(
    year: str = "2026", month: str = "1", hour: str = "<tt:Hour>1</tt:Hour>"
) -> str:
    """Return a clock answer with a UTC date and time made of the parts given."""
    return (
        "<tds:R><tds:SystemDateAndTime><tt:UTCDateTime><tt:Time>"
        f"{hour}<tt:Minute>2</tt:Minute><tt:Second>3</tt:Second></tt:Time><tt:Date>"
        f"<tt:Year>{year}</tt:Year><tt:Month>{month}</tt:Month><tt:Day>4</tt:Day>"
        "</tt:Date></tt:UTCDateTime></tds:SystemDateAndTime></tds:R>"
    )


def test_parse_system_time_refuses() -> None:
    """Test that an answer without the date and time block is refused."""
    with pytest.raises(TapoKasaResponseError):
        parse_system_time(_body("<tds:R/>"))


@pytest.mark.parametrize(
    "xml",
    [
        "<tds:R><tds:SystemDateAndTime/></tds:R>",
        "<tds:R><tds:SystemDateAndTime><tt:LocalDateTime/></tds:SystemDateAndTime>"
        "</tds:R>",
        "<tds:R><tds:SystemDateAndTime><tt:UTCDateTime><tt:Time><tt:Hour>1</tt:Hour>"
        "<tt:Minute>2</tt:Minute></tt:Time><tt:Date><tt:Year>2026</tt:Year>"
        "<tt:Month>1</tt:Month><tt:Day>1</tt:Day></tt:Date></tt:UTCDateTime>"
        "</tds:SystemDateAndTime></tds:R>",
        "<tds:R><tds:SystemDateAndTime><tt:UTCDateTime><tt:Time><tt:Hour>1</tt:Hour>"
        "<tt:Minute>2</tt:Minute><tt:Second>3</tt:Second></tt:Time><tt:Date>"
        "<tt:Year>2026</tt:Year><tt:Month>13</tt:Month><tt:Day>1</tt:Day></tt:Date>"
        "</tt:UTCDateTime></tds:SystemDateAndTime></tds:R>",
        "<tds:R><tds:SystemDateAndTime><tt:UTCDateTime><tt:Time><tt:Hour>x</tt:Hour>"
        "<tt:Minute>2</tt:Minute><tt:Second>3</tt:Second></tt:Time><tt:Date>"
        "<tt:Year>2026</tt:Year><tt:Month>1</tt:Month><tt:Day>1</tt:Day></tt:Date>"
        "</tt:UTCDateTime></tds:SystemDateAndTime></tds:R>",
        "<tds:R><tds:SystemDateAndTime><tt:UTCDateTime><tt:Time><tt:Hour/>"
        "<tt:Minute>2</tt:Minute><tt:Second>3</tt:Second></tt:Time><tt:Date>"
        "<tt:Year>2026</tt:Year><tt:Month>1</tt:Month><tt:Day>1</tt:Day></tt:Date>"
        "</tt:UTCDateTime></tds:SystemDateAndTime></tds:R>",
        _clock(year="99999999999999999999"),
        _clock(year="1"),
        _clock(year="1899"),
        _clock(year="3000"),
    ],
)
def test_parse_system_time_unusable(xml: str) -> None:
    """Test that a missing, invalid or implausible UTC clock reads as None."""
    assert parse_system_time(_body(xml)) == (None, False)


def test_parse_system_time() -> None:
    """Test the clock reading, the daylight saving flag defaulting to false."""
    assert parse_system_time(_body(_clock(year="1970"))) == (
        datetime(1970, 1, 4, 1, 2, 3, tzinfo=UTC),
        False,
    )
    clock = (
        "<tt:UTCDateTime><tt:Time><tt:Hour>1</tt:Hour><tt:Minute>2</tt:Minute>"
        "<tt:Second>3</tt:Second></tt:Time><tt:Date><tt:Year>2026</tt:Year>"
        "<tt:Month>1</tt:Month><tt:Day>4</tt:Day></tt:Date></tt:UTCDateTime>"
    )
    expected = datetime(2026, 1, 4, 1, 2, 3, tzinfo=UTC)
    assert parse_system_time(
        _body(f"<tds:R><tds:SystemDateAndTime>{clock}</tds:SystemDateAndTime></tds:R>")
    ) == (expected, False)
    assert parse_system_time(
        _body(
            "<tds:R><tds:SystemDateAndTime><tt:DaylightSavings> TRUE "
            f"</tt:DaylightSavings>{clock}</tds:SystemDateAndTime></tds:R>"
        )
    ) == (expected, True)


@pytest.mark.parametrize(
    ("xml", "address"),
    [
        (
            "<tds:GetCapabilitiesResponse><tds:Capabilities><tt:Events><tt:XAddr> "
            f"{EVENTS_ADDRESS} </tt:XAddr></tt:Events></tds:Capabilities>"
            "</tds:GetCapabilitiesResponse>",
            EVENTS_ADDRESS,
        ),
        (
            "<tds:GetCapabilitiesResponse><tds:Capabilities><tt:Events/>"
            "</tds:Capabilities></tds:GetCapabilitiesResponse>",
            None,
        ),
        (
            "<tds:GetServicesResponse><tds:Service><tds:Namespace>urn:other"
            "</tds:Namespace><tds:XAddr>http://x/other</tds:XAddr></tds:Service>"
            f"<tds:Service><tds:Namespace>{TEV}</tds:Namespace><tds:XAddr>"
            f"{EVENTS_ADDRESS}</tds:XAddr></tds:Service></tds:GetServicesResponse>",
            EVENTS_ADDRESS,
        ),
        (
            "<tds:GetServicesResponse><tds:Service><tds:Namespace>urn:other"
            "</tds:Namespace><tds:XAddr>http://x/other</tds:XAddr></tds:Service>"
            "</tds:GetServicesResponse>",
            None,
        ),
    ],
)
def test_parse_events_address(xml: str, address: str | None) -> None:
    """Test the event service address of capabilities and service lists."""
    assert parse_events_address(_body(xml)) == address


@pytest.mark.parametrize(
    ("address", "url"),
    [
        (EVENTS_ADDRESS, "http://192.0.2.40:2020/onvif/service"),
        (SUBSCRIPTION_ADDRESS, f"http://192.0.2.40:2020{SUBSCRIPTION_PATH}"),
        ("https://203.0.113.5/a%20b?x=1#frag", "http://192.0.2.40:2020/a%20b?x=1"),
        ("onvif/relative", "http://192.0.2.40:2020/onvif/relative"),
        ("", "http://192.0.2.40:2020/"),
        (
            "http://192.0.2.99:2020:2020/onvif/Subscription?Idx=43",
            "http://192.0.2.40:2020/onvif/Subscription?Idx=43",
        ),
        ("http://[::1", "http://192.0.2.40:2020/"),
        ("http://[::1]x@/", "http://192.0.2.40:2020/"),
        ("//[::1]:@/a", "http://192.0.2.40:2020/a"),
        ("//evil.invalid//@other.invalid/x", "http://192.0.2.40:2020/@other.invalid/x"),
    ],
)
def test_rebase_address(address: str, url: str) -> None:
    """Test that only the path and query of an announced address are kept."""
    assert rebase_address("http://192.0.2.40:2020", address) == url


@pytest.mark.parametrize(
    ("address", "port"),
    [
        (SUBSCRIPTION_ADDRESS, 1024),
        (EVENTS_ADDRESS, 2020),
        (" http://192.0.2.99:1028/x ", 1028),
        ("http://192.0.2.99:1024?x=1", 1024),
        ("//192.0.2.99:1027", 1027),
        ("http://user:secret@192.0.2.99:1025/x", 1025),
        ("http://[2001:db8::99]:1026/x", 1026),
        ("http://192.0.2.99:65535/x", 65535),
        ("http://[2001:db8::99]/x", None),
        ("http://192.0.2.99/event", None),
        ("http://192.0.2.99:/event", None),
        ("http://192.0.2.99:0/x", None),
        ("http://192.0.2.99:65536/x", None),
        ("http://192.0.2.99:123456/x", None),
        ("http://192.0.2.99:2020:2020/onvif/Subscription", None),
        ("http://[::1]x:1024/", None),
        ("http://192.0.2.99:10a4/", None),
        (SUBSCRIPTION_PATH, None),
        ("192.0.2.99:1024/x", None),
        ("", None),
    ],
)
def test_announced_port(address: str, port: int | None) -> None:
    """Test the port an announced address names, none for a malformed one."""
    assert announced_port(address) == port


def test_origin() -> None:
    """Test that an IPv6 address is written between brackets in an origin."""
    assert origin(HOST, 1024) == "http://192.0.2.40:1024"
    assert origin("2001:db8::40", 2020) == "http://[2001:db8::40]:2020"


@given(
    st.sampled_from(("", "http://", "//", "http://user@", "http://[::1]")),
    st.text(alphabet=string.printable + "[]@:%/\\#?", max_size=24),
)
def test_announced_port_stays_on_the_host(prefix: str, text: str) -> None:
    """Test that a pull point, however announced, stays on the host given."""
    address = prefix + text
    port = announced_port(address)
    assert port is None or 0 < port <= 65535
    url = URL(rebase_address(origin(HOST, port or 2020), address))
    assert (url.host, url.port, url.user) == (HOST, port or 2020, None)


def test_rebase_address_stays_on_the_origin() -> None:
    """Test that no address, however malformed, leaves the host and port given."""
    draw = random.Random(20005)
    alphabet = string.printable + "[]@:%/\\#?"
    for _ in range(20000):
        text = "".join(draw.choices(alphabet, k=draw.randint(0, 24)))
        for prefix in ("", "http://", "//"):
            url = URL(rebase_address("http://192.0.2.40:2020", prefix + text))
            assert (url.host, url.port, url.user) == ("192.0.2.40", 2020, None)


@pytest.mark.parametrize(
    "xml",
    [
        "<tev:R/>",
        "<tev:R><tev:SubscriptionReference/></tev:R>",
        "<tev:R><tev:SubscriptionReference><wsa5:Address> </wsa5:Address>"
        "</tev:SubscriptionReference></tev:R>",
    ],
)
def test_parse_subscription_refuses(xml: str) -> None:
    """Test that a subscription without an address is refused."""
    with pytest.raises(TapoKasaResponseError):
        parse_subscription(_body(xml))


@pytest.mark.parametrize(
    "parameters",
    [
        "<a>" * 9 + "</a>" * 9,
        "<a>" * 5000 + "</a>" * 5000,
        "<p/>" * 9,
        f"<p>{'x' * 5000}</p>",
    ],
)
def test_parse_subscription_bounds_parameters(parameters: str) -> None:
    """Test that reference parameters too many, too deep or too long are refused."""
    with pytest.raises(TapoKasaResponseError):
        parse_subscription(
            _body(
                "<tev:R><tev:SubscriptionReference><wsa5:Address>"
                f"{SUBSCRIPTION_ADDRESS}</wsa5:Address><wsa5:ReferenceParameters>"
                f"{parameters}</wsa5:ReferenceParameters></tev:SubscriptionReference>"
                "</tev:R>"
            )
        )


def test_parse_subscription() -> None:
    """Test the address and the reference parameters, marked for the echo."""
    address, parameters = parse_subscription(
        _body(
            "<tev:R><tev:SubscriptionReference><wsa5:Address>"
            f"{SUBSCRIPTION_ADDRESS}</wsa5:Address><wsa5:ReferenceParameters>"
            f"{REFERENCE}</wsa5:ReferenceParameters></tev:SubscriptionReference></tev:R>"
        )
    )
    assert address == SUBSCRIPTION_ADDRESS
    assert parse_subscription(
        _body(
            "<tev:R><tev:SubscriptionReference><wsa5:Address>"
            f"{SUBSCRIPTION_ADDRESS}</wsa5:Address><wsa5:ReferenceParameters>"
            f"{'<a>' * 8}{'</a>' * 8}{'<p/>' * 7}</wsa5:ReferenceParameters>"
            "</tev:SubscriptionReference></tev:R>"
        )
    )[1][0].startswith("<a ")
    (parameter,) = parameters
    echoed = fromstring(parameter)
    assert echoed.tag == "{http://example.invalid/dn}SubscriptionId"
    assert echoed.text == "7"
    assert (
        echoed.get("{http://www.w3.org/2005/08/addressing}IsReferenceParameter")
        == "true"
    )


@pytest.mark.parametrize(
    ("xml", "lifetime"),
    [
        (
            "<wsnt:CurrentTime>2026-12-20T12:00:00Z</wsnt:CurrentTime>"
            "<wsnt:TerminationTime>2026-12-20T12:10:00Z</wsnt:TerminationTime>",
            timedelta(minutes=10),
        ),
        (
            "<wsnt:CurrentTime>2026-12-20T12:00:00Z</wsnt:CurrentTime>"
            "<wsnt:TerminationTime>2026-12-20T12:00:00Z</wsnt:TerminationTime>",
            timedelta(),
        ),
        (
            "<wsnt:CurrentTime>2026-12-20T12:00:00Z</wsnt:CurrentTime>"
            "<wsnt:TerminationTime>2026-12-20T11:00:00Z</wsnt:TerminationTime>",
            timedelta(),
        ),
        (
            "<wsnt:CurrentTime>2026-12-20T12:00:00Z</wsnt:CurrentTime>"
            "<wsnt:TerminationTime>2026-12-21T12:00:00Z</wsnt:TerminationTime>",
            timedelta(days=1),
        ),
        (
            "<wsnt:CurrentTime>0001-01-01T00:00:00Z</wsnt:CurrentTime>"
            "<wsnt:TerminationTime>9999-12-31T00:00:00Z</wsnt:TerminationTime>",
            None,
        ),
        ("<wsnt:TerminationTime>2026-12-20T12:10:00Z</wsnt:TerminationTime>", None),
        ("<wsnt:CurrentTime>2026-12-20T12:00:00Z</wsnt:CurrentTime>", None),
        (
            "<wsnt:CurrentTime>never</wsnt:CurrentTime>"
            "<wsnt:TerminationTime>2026-12-20T12:10:00Z</wsnt:TerminationTime>",
            None,
        ),
    ],
)
def test_parse_lifetime(xml: str, lifetime: timedelta | None) -> None:
    """Test the time granted, unknown without both valid times."""
    assert parse_lifetime(_body(f"<wsnt:R>{xml}</wsnt:R>")) == lifetime


def test_parse_events() -> None:
    """Test that every data item of every message becomes an event."""
    events = parse_events(
        _body(
            "<tev:PullMessagesResponse>"
            "<tev:CurrentTime>2026-12-20T12:35:00Z</tev:CurrentTime>"
            + notification(
                f"{MOTION}//.",
                {"IsMotion": "true"},
                operation="Initialized",
                source={"VideoSourceConfigurationToken": "vsconf", "Rule": "MyMotion"},
            )
            + notification(
                SMART, {"IsPeople": "FALSE", "IsVehicle": "1", "Count": "0"}, time=None
            )
            + notification(
                "tns1:Device/Trigger/Relay", None, operation=None, time="bad"
            )
            + "</tev:PullMessagesResponse>"
        )
    )
    time = datetime(2026, 12, 20, 12, 35, tzinfo=UTC)
    assert events == [
        TapoKasaOnvifEvent(
            topic=MOTION,
            key=TapoKasaOnvifDetection.MOTION,
            name="IsMotion",
            value="true",
            state=True,
            operation="Initialized",
            time=time,
            source={"VideoSourceConfigurationToken": "vsconf", "Rule": "MyMotion"},
        ),
        TapoKasaOnvifEvent(
            topic=SMART,
            key=TapoKasaOnvifDetection.PERSON,
            name="IsPeople",
            value="FALSE",
            state=False,
            operation="Changed",
            time=None,
        ),
        TapoKasaOnvifEvent(
            topic=SMART,
            key=TapoKasaOnvifDetection.VEHICLE,
            name="IsVehicle",
            value="1",
            state=True,
            operation="Changed",
            time=None,
        ),
        TapoKasaOnvifEvent(
            topic=SMART,
            key=None,
            name="Count",
            value="0",
            state=None,
            operation="Changed",
            time=None,
        ),
        TapoKasaOnvifEvent(
            topic="tns1:Device/Trigger/Relay",
            key=None,
            name="",
            value="",
            state=None,
            operation=None,
            time=None,
        ),
    ]


@pytest.mark.parametrize(
    "xml",
    [
        "<wsnt:NotificationMessage><wsnt:Message><tt:Message/></wsnt:Message>"
        "</wsnt:NotificationMessage>",
        f"<wsnt:NotificationMessage><wsnt:Topic>{MOTION}</wsnt:Topic>"
        "<wsnt:Message/></wsnt:NotificationMessage>",
    ],
)
def test_parse_events_refuses(xml: str) -> None:
    """Test that a notification without a topic or a message is refused."""
    with pytest.raises(TapoKasaResponseError):
        parse_events(
            _body(f"<tev:PullMessagesResponse>{xml}</tev:PullMessagesResponse>")
        )


async def test_get_time_needs_no_credentials(
    session: ClientSession, wire: OnvifWire
) -> None:
    """Test that the clock is read without a token and its offset recorded."""
    client = TapoKasaOnvifClient(
        session,
        HOST,
        TapoKasaCredentials(username="", password=""),
        clock=lambda: CLIENT_TIME,
    )
    assert client.offset is None
    assert await client.async_get_time() == DEVICE_TIME
    assert client.offset == DEVICE_TIME - CLIENT_TIME
    (call,) = wire.calls
    assert call.operation == "GetSystemDateAndTime"
    assert call.path == "/onvif/device_service"
    assert call.headers == []
    assert call.status == 200


async def test_ipv6_host(
    session: ClientSession, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that an IPv6 address is written between brackets."""
    OnvifWire(aioclient_mock, host="2001:db8::40")
    client = TapoKasaOnvifClient(session, "2001:db8::40", CREDENTIALS)
    assert await client.async_get_time() == DEVICE_TIME
    assert str(aioclient_mock.mock_calls[-1][1]).startswith(
        "http://[2001:db8::40]:2020/"
    )


async def test_tokens_follow_the_device_clock(
    client: TapoKasaOnvifClient, wire: OnvifWire, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that the first token waits for the device clock and is dated by it."""
    await client.async_subscribe()
    assert wire.operations() == SUBSCRIBE
    token = wire.calls[1].token
    assert token["Username"] == USERNAME
    assert token["Created"] == zulu(DEVICE_TIME)
    assert token["Password"] == wire.digest(b64decode(token["Nonce"]), token["Created"])
    assert wire.calls[2].token["Nonce"] != token["Nonce"]
    assert all(PASSWORD.encode() not in call[2] for call in aioclient_mock.mock_calls)


async def test_token_out_of_time_is_refused(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that a device clock moved since the reading refuses the token."""
    await client.async_get_time()
    wire.now += timedelta(hours=1)
    with pytest.raises(TapoKasaAuthError) as raised:
        await client.async_subscribe()
    assert raised.value.method == "GetCapabilities"
    assert wire.operations() == ["GetSystemDateAndTime", "GetCapabilities"]


async def test_injected_nonce(session: ClientSession, wire: OnvifWire) -> None:
    """Test that the nonce source is used, and that the device refuses a reuse."""
    client = TapoKasaOnvifClient(
        session,
        HOST,
        CREDENTIALS,
        clock=lambda: CLIENT_TIME,
        nonce=lambda: VECTOR_NONCE,
    )
    with pytest.raises(TapoKasaAuthError) as raised:
        await client.async_subscribe()
    assert raised.value.method == "CreatePullPointSubscription"
    assert [call.status for call in wire.calls] == [200, 200, 400]
    assert wire.calls[1].token["Nonce"] == VECTOR_NONCE_TEXT
    assert not client.subscribed


async def test_set_time(client: TapoKasaOnvifClient, wire: OnvifWire) -> None:
    """Test that the clock is set manually, zone and daylight flag left alone."""
    wire.daylight_savings = True
    target = datetime(2026, 12, 20, 11, 0, 0, tzinfo=timezone(timedelta(hours=1)))
    await client.async_set_time(target)
    assert wire.operations() == ["GetSystemDateAndTime", "SetSystemDateAndTime"]
    assert wire.now == target
    assert wire.daylight_savings
    assert client.offset == target - CLIENT_TIME
    assert wire.calls[1].token["Created"] == zulu(DEVICE_TIME)
    # Tokens now follow the clock just set.
    await client.async_subscribe()
    assert wire.calls[-2].token["Created"] == zulu(target)


async def test_set_time_naive(client: TapoKasaOnvifClient, wire: OnvifWire) -> None:
    """Test that a naive time is set as UTC."""
    await client.async_set_time(datetime(2026, 12, 20, 9, 30))
    assert wire.now == datetime(2026, 12, 20, 9, 30, tzinfo=UTC)
    assert not wire.daylight_savings


@pytest.mark.parametrize(
    "answer",
    [
        (500, NOT_SUPPORTED),
        (400, fault("SOAP-ENV:Sender", "ter:InvalidArgVal", "error time")),
    ],
)
async def test_set_time_refused(
    client: TapoKasaOnvifClient, wire: OnvifWire, answer: tuple[int, bytes]
) -> None:
    """Test that a refused setting raises and keeps the offset of the reading."""
    wire.fail("SetSystemDateAndTime", answer)
    with pytest.raises(TapoKasaResponseError) as raised:
        await client.async_set_time(CLIENT_TIME)
    assert type(raised.value) is TapoKasaResponseError
    assert wire.now == DEVICE_TIME
    assert client.offset == DEVICE_TIME - CLIENT_TIME


@pytest.mark.parametrize(
    "credentials",
    [
        TapoKasaCredentials(username="", password=PASSWORD),
        TapoKasaCredentials(username=USERNAME, password=""),
    ],
)
async def test_empty_credentials(
    session: ClientSession, wire: OnvifWire, credentials: TapoKasaCredentials
) -> None:
    """Test that an incomplete account is refused without any traffic."""
    client = TapoKasaOnvifClient(session, HOST, credentials)
    with pytest.raises(TapoKasaAuthError) as raised:
        await client.async_subscribe()
    assert raised.value.method == "GetCapabilities"
    assert wire.calls == []


@pytest.mark.parametrize(
    ("password", "answer"),
    [("wrong-synthetic-password", None), (PASSWORD, 401)],
)
async def test_refused_credentials(
    session: ClientSession, wire: OnvifWire, password: str, answer: int | None
) -> None:
    """Test that a refused token stops the search for the event service."""
    if answer is not None:
        wire.fail("GetCapabilities", answer)
    client = TapoKasaOnvifClient(
        session, HOST, TapoKasaCredentials(username=USERNAME, password=password)
    )
    with pytest.raises(TapoKasaAuthError):
        await client.async_subscribe()
    assert wire.operations() == ["GetSystemDateAndTime", "GetCapabilities"]


@pytest.mark.parametrize(
    "setup",
    [
        lambda wire: setattr(wire, "capabilities", False),
        lambda wire: wire.fail(
            "GetCapabilities",
            envelope(
                "<tds:GetCapabilitiesResponse><tds:Capabilities/>"
                "</tds:GetCapabilitiesResponse>"
            ),
        ),
        lambda wire: wire.fail("GetCapabilities", b"<html/>"),
    ],
)
async def test_event_service_from_services(
    client: TapoKasaOnvifClient, wire: OnvifWire, setup: Callable[[OnvifWire], object]
) -> None:
    """Test that the service list is read when the capabilities do not help."""
    setup(wire)
    await client.async_subscribe()
    assert wire.operations() == [
        "GetSystemDateAndTime",
        "GetCapabilities",
        "GetServices",
        "CreatePullPointSubscription",
        "SetSynchronizationPoint",
    ]
    assert client.subscribed


async def test_no_event_service(client: TapoKasaOnvifClient, wire: OnvifWire) -> None:
    """Test that a device naming no event service is not supported."""
    wire.capabilities = False
    wire.fail(
        "GetServices",
        envelope("<tds:GetServicesResponse/>"),
    )
    with pytest.raises(TapoKasaUnsupportedError):
        await client.async_subscribe()
    wire.services = False
    with pytest.raises(TapoKasaUnsupportedError):
        await client.async_subscribe()
    assert not client.subscribed


async def test_subscription(
    client: TapoKasaOnvifClient, wire: OnvifWire, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test the subscription: addresses moved onto the host, lifetime, renewal.

    The event service is reached on the port of the client, the pull point
    on the port it announces, and the announced host is never contacted.
    """
    assert not client.subscribed
    assert client.expires is None
    assert client.synchronized is None
    await client.async_subscribe()
    assert client.subscribed
    assert client.announced_ports
    assert client.expires == CLIENT_TIME + timedelta(seconds=SUBSCRIPTION_LIFETIME)
    create = wire.calls[-2]
    assert (create.path, create.port) == ("/onvif/service", 2020)
    assert create.addressing["To"] == EVENTS_ADDRESS
    assert create.addressing["Action"] == (
        f"{TEV}/EventPortType/CreatePullPointSubscriptionRequest"
    )
    assert create.body[0].text == "PT600S"
    await client.async_renew(lifetime=120)
    renew = wire.calls[-1]
    assert (renew.path, renew.port, renew.status) == (SUBSCRIPTION_PATH, 1024, 200)
    assert renew.addressing["To"] == SUBSCRIPTION_ADDRESS
    assert renew.addressing["Action"] == (
        "http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/RenewRequest"
    )
    assert renew.body[0].text == "PT120S"
    assert client.expires == CLIENT_TIME + timedelta(seconds=120)
    assert wire.subscriptions == {
        SUBSCRIPTION_PATH: DEVICE_TIME + timedelta(seconds=120)
    }
    assert await client.async_pull() == []
    await client.async_unsubscribe()
    assert [(call.operation, call.port) for call in wire.calls[3:]] == [
        ("SetSynchronizationPoint", 1024),
        ("Renew", 1024),
        ("PullMessages", 1024),
        ("Unsubscribe", 1024),
    ]
    assert {call[1].host for call in aioclient_mock.mock_calls} == {HOST}


async def test_subscribe_again(client: TapoKasaOnvifClient, wire: OnvifWire) -> None:
    """Test that a new subscription cancels the previous one and reuses the service."""
    await client.async_subscribe()
    await client.async_subscribe(lifetime=300)
    assert wire.operations()[4:] == [
        "Unsubscribe",
        "CreatePullPointSubscription",
        "SetSynchronizationPoint",
    ]
    assert wire.subscriptions == {
        "/event-1025_1025": DEVICE_TIME + timedelta(seconds=300)
    }
    assert wire.calls[-1].port == 1025


async def test_relative_times_shortened(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test the switch to absolute times on a device that shortens relative ones."""
    wire.granted = 10
    await client.async_subscribe()
    assert wire.operations()[2:] == [
        "CreatePullPointSubscription",
        "Renew",
        "SetSynchronizationPoint",
    ]
    absolute = zulu(DEVICE_TIME + timedelta(seconds=SUBSCRIPTION_LIFETIME))
    assert wire.calls[-2].body[0].text == absolute
    assert client.expires == CLIENT_TIME + timedelta(seconds=SUBSCRIPTION_LIFETIME)
    await client.async_subscribe(lifetime=60)
    assert wire.operations()[5:] == [
        "Unsubscribe",
        "CreatePullPointSubscription",
        "SetSynchronizationPoint",
    ]
    assert wire.calls[-2].body[0].text == zulu(DEVICE_TIME + timedelta(seconds=60))
    assert client.expires == CLIENT_TIME + timedelta(seconds=60)


async def test_subscription_without_times(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that the lifetime asked is assumed when the answer has no times."""
    wire.fail(
        "CreatePullPointSubscription",
        envelope(
            "<tev:CreatePullPointSubscriptionResponse><tev:SubscriptionReference>"
            f"<wsa5:Address>{SUBSCRIPTION_ADDRESS}</wsa5:Address>"
            "</tev:SubscriptionReference></tev:CreatePullPointSubscriptionResponse>"
        ),
    )
    await client.async_subscribe(lifetime=90)
    assert client.expires == CLIENT_TIME + timedelta(seconds=90)
    assert client.synchronized == DEVICE_TIME
    assert wire.operations()[-2:] == [
        "CreatePullPointSubscription",
        "SetSynchronizationPoint",
    ]


async def test_subscription_without_address(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that a subscription answer without an address is refused."""
    wire.fail(
        "CreatePullPointSubscription",
        envelope(
            "<tev:CreatePullPointSubscriptionResponse><tev:SubscriptionReference/>"
            "</tev:CreatePullPointSubscriptionResponse>"
        ),
    )
    with pytest.raises(TapoKasaResponseError):
        await client.async_subscribe()
    assert not client.subscribed


async def test_pull(client: TapoKasaOnvifClient, wire: OnvifWire) -> None:
    """Test that pulls return typed events, within the limit asked."""
    await client.async_subscribe()
    wire.messages.extend(
        (
            notification(MOTION, {"IsMotion": "true"}, operation="Initialized"),
            notification(f"{SMART}/", {"IsPet": "true"}),
            notification("tns1:Device/Trigger/Relay", {"LogicalState": "active"}),
        )
    )
    with patch.object(onvif, "async_post", wraps=onvif.async_post) as post:
        events = await client.async_pull(timeout=5, limit=2)
    assert post.call_args.kwargs["timeout"] == DEFAULT_TIMEOUT + 5
    pull = wire.calls[-1]
    assert [child.text for child in pull.body] == ["PT5S", "2"]
    assert pull.addressing["Action"] == (
        "http://www.onvif.org/ver10/events/wsdl/PullPointSubscription/PullMessagesRequest"
    )
    assert [
        (event.topic, event.key, event.state, event.operation) for event in events
    ] == [
        (MOTION, TapoKasaOnvifDetection.MOTION, True, "Initialized"),
        (SMART, TapoKasaOnvifDetection.PET, True, "Changed"),
    ]
    (event,) = await client.async_pull()
    assert event.key is None
    assert event.value == "active"
    assert [child.text for child in wire.calls[-1].body] == ["PT20S", str(PULL_LIMIT)]
    assert post.call_args.kwargs["timeout"] == DEFAULT_TIMEOUT + 5
    assert duration(PULL_TIMEOUT) == "PT20S"
    assert await client.async_pull() == []


async def test_pull_closed_without_answer(
    client: TapoKasaOnvifClient, wire: OnvifWire, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a pull the device closes without answering keeps the subscription."""
    caplog.set_level(logging.DEBUG, logger=ONVIF_LOGGER)
    await client.async_subscribe()
    wire.fail("PullMessages", ServerDisconnectedError())
    assert await client.async_pull() is None
    assert client.subscribed
    assert "ONVIF pull closed by the device without an answer" in caplog.text
    wire.messages.append(notification(MOTION, {"IsMotion": "1"}))
    (event,) = await client.async_pull()
    assert event.state is True
    assert wire.operations()[-2:] == ["PullMessages", "PullMessages"]


async def test_synchronization_point(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that a new subscription asks the device to send its states again.

    The states the device sends again come with the next pull, and the
    device time of the request is recorded.
    """
    wire.parameters = REFERENCE
    wire.resend = [notification(MOTION, {"IsMotion": "false"}, operation="Initialized")]
    await client.async_subscribe()
    call = wire.calls[-1]
    assert (call.operation, call.path, call.port, call.status) == (
        "SetSynchronizationPoint",
        SUBSCRIPTION_PATH,
        1024,
        200,
    )
    assert call.addressing["To"] == SUBSCRIPTION_ADDRESS
    assert call.addressing["Action"] == (
        f"{TEV}/PullPointSubscription/SetSynchronizationPointRequest"
    )
    assert [block.text for block in call.headers][-1] == "7"
    assert client.synchronized == DEVICE_TIME
    (event,) = await client.async_pull()
    assert (event.state, event.operation) == (False, "Initialized")


@pytest.mark.parametrize(
    "answer",
    [
        (500, NOT_SUPPORTED),
        (400, INVALID),
        404,
        b"not xml",
        (400, UNKNOWN_SUBSCRIPTION),
        ClientConnectionError(),
        ServerDisconnectedError(),
        TimeoutError(),
    ],
    ids=[
        "not_supported",
        "invalid",
        "not_found",
        "not_xml",
        "unknown_subscription",
        "connection_failed",
        "disconnected",
        "timed_out",
    ],
)
async def test_synchronization_point_refused(
    client: TapoKasaOnvifClient,
    wire: OnvifWire,
    caplog: pytest.LogCaptureFixture,
    answer: OnvifFault,
) -> None:
    """Test that a synchronization point refused or unanswered keeps the subscription.

    The failure is logged, whether the device refuses the request or its
    answer does not arrive, and the device time of the subscription stays
    the one its creation answered, here behind the device time the clock
    offset tells. The subscription is neither cancelled nor created again.
    """
    caplog.set_level(logging.DEBUG, logger=ONVIF_LOGGER)
    await client.async_get_time()
    wire.now -= timedelta(seconds=3)
    wire.fail("SetSynchronizationPoint", answer)
    await client.async_subscribe()
    assert client.subscribed
    assert client.synchronized == DEVICE_TIME - timedelta(seconds=3)
    assert "ONVIF synchronization point not set" in caplog.text
    assert await client.async_pull() == []
    assert wire.calls[-1].status == 200
    assert wire.operations()[-3:] == [
        "CreatePullPointSubscription",
        "SetSynchronizationPoint",
        "PullMessages",
    ]


async def test_synchronization_point_needs_the_account(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that a synchronization point refusing the token fails the subscription."""
    wire.fail("SetSynchronizationPoint", (400, NOT_AUTHORIZED))
    with pytest.raises(TapoKasaAuthError):
        await client.async_subscribe()


@pytest.mark.parametrize(("shift", "synchronized"), [(3, 3), (-3, 0)])
async def test_synchronized_by_the_device_clock(
    client: TapoKasaOnvifClient, wire: OnvifWire, shift: int, synchronized: int
) -> None:
    """Test the device time of the synchronization of a subscription.

    It is the later of the time the creation answers and the device time
    the clock offset tells at the synchronization point. A renewal then
    records the time it answers.
    """
    await client.async_get_time()
    wire.now += timedelta(seconds=shift)
    await client.async_subscribe()
    assert client.synchronized == DEVICE_TIME + timedelta(seconds=synchronized)
    wire.now += timedelta(seconds=2)
    await client.async_renew()
    assert client.synchronized == wire.now


async def test_pull_point_on_the_device_port(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test a pull point the device announces on its own port."""
    wire.pull_port = None
    await client.async_subscribe()
    assert await client.async_pull() == []
    assert [(call.path, call.port, call.status) for call in wire.calls[-2:]] == [
        ("/event-1_2020", 2020, 200),
        ("/event-1_2020", 2020, 200),
    ]


async def test_pull_point_port_refused(
    client: TapoKasaOnvifClient,
    wire: OnvifWire,
    caplog: pytest.LogCaptureFixture,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test that a pull point refusing its port is reached on the port of the client.

    The request goes once more with a new token to the port of the client,
    which every request to the pull points uses from then on, the later
    subscriptions included. The change is logged once.
    """
    caplog.set_level(logging.DEBUG, logger=ONVIF_LOGGER)
    wire.refused = {1024, 1025}
    await client.async_subscribe()
    assert not client.announced_ports
    refused, answered = wire.calls[-2:]
    assert [
        (call.operation, call.port, call.status) for call in (refused, answered)
    ] == [
        ("SetSynchronizationPoint", 1024, 0),
        ("SetSynchronizationPoint", 2020, 200),
    ]
    assert answered.path == SUBSCRIPTION_PATH
    assert answered.addressing["To"] == SUBSCRIPTION_ADDRESS
    assert await client.async_pull() == []
    await client.async_renew()
    await client.async_subscribe()
    assert [(call.operation, call.port, call.status) for call in wire.calls[-5:]] == [
        ("PullMessages", 2020, 200),
        ("Renew", 2020, 200),
        ("Unsubscribe", 2020, 200),
        ("CreatePullPointSubscription", 2020, 200),
        ("SetSynchronizationPoint", 2020, 200),
    ]
    assert wire.calls[-1].path == "/event-1025_1025"
    assert (
        caplog.text.count(
            "ONVIF pull points refused on the ports the device announces, "
            "using port 2020"
        )
        == 1
    )
    assert {call[1].host for call in aioclient_mock.mock_calls} == {HOST}


async def test_client_without_announced_ports(
    session: ClientSession, wire: OnvifWire
) -> None:
    """Test a client told to reach the pull points on its own port."""
    client = TapoKasaOnvifClient(
        session, HOST, CREDENTIALS, clock=lambda: CLIENT_TIME, announced_ports=False
    )
    await client.async_subscribe()
    assert await client.async_pull() == []
    assert not client.announced_ports
    assert [(call.operation, call.port) for call in wire.calls[-2:]] == [
        ("SetSynchronizationPoint", 2020),
        ("PullMessages", 2020),
    ]


async def test_pull_point_unserved_on_the_device_port(
    client: TapoKasaOnvifClient, wire: OnvifWire, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a port of the client that does not serve the pull point is not kept.

    The subscription is then forgotten, and the next one tries the port the
    device announces again.
    """
    caplog.set_level(logging.DEBUG, logger=ONVIF_LOGGER)
    wire.refused = {1024}
    wire.shared_port = False
    await client.async_subscribe()
    assert client.subscribed
    assert "ONVIF synchronization point not set" in caplog.text
    with pytest.raises(TapoKasaOnvifSubscriptionError):
        await client.async_pull()
    assert not client.subscribed
    assert client.announced_ports
    await client.async_subscribe()
    assert [(call.operation, call.port, call.status) for call in wire.calls[-4:]] == [
        ("PullMessages", 1024, 0),
        ("PullMessages", 2020, 404),
        ("CreatePullPointSubscription", 2020, 200),
        ("SetSynchronizationPoint", 1025, 200),
    ]
    assert "ONVIF pull points refused" not in caplog.text


async def test_pull_point_unreachable(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that a pull point unreachable on both ports keeps the subscription."""
    await client.async_subscribe()
    wire.refused = {1024, 2020}
    with pytest.raises(TapoKasaConnectionError):
        await client.async_pull()
    assert client.subscribed
    assert client.announced_ports
    wire.refused = set()
    assert await client.async_pull() == []
    assert [(call.port, call.status) for call in wire.calls[-3:]] == [
        (1024, 0),
        (2020, 0),
        (1024, 200),
    ]


async def test_pull_point_refused_by_concurrent_requests(
    client: TapoKasaOnvifClient, wire: OnvifWire, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that requests refused at the same time switch the port once.

    A pull held on the port of the client while a renewal falls back as well
    leaves the subscription the renewal moved, and the change is logged once.
    """
    caplog.set_level(logging.DEBUG, logger=ONVIF_LOGGER)
    await client.async_subscribe()
    wire.refused = {1024}
    released = wire.hold("PullMessages")
    pull = asyncio.create_task(client.async_pull())
    while "PullMessages" not in wire.waiting:
        await asyncio.sleep(0)
    await client.async_renew()
    released.set()
    assert await pull == []
    assert not client.announced_ports
    assert caplog.text.count("ONVIF pull points refused") == 1
    await client.async_unsubscribe()
    assert [(call.operation, call.port, call.status) for call in wire.calls[-5:]] == [
        ("PullMessages", 1024, 0),
        ("Renew", 1024, 0),
        ("Renew", 2020, 200),
        ("PullMessages", 2020, 200),
        ("Unsubscribe", 2020, 200),
    ]


async def test_reference_parameters(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that the reference parameters of a subscription are echoed."""
    wire.parameters = REFERENCE
    await client.async_subscribe()
    assert await client.async_pull() == []
    assert wire.calls[-1].status == 200
    assert [block.text for block in wire.calls[-1].headers][-1] == "7"


async def test_operations_without_subscription(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that pulls and renewals need a subscription and send nothing."""
    with pytest.raises(TapoKasaOnvifSubscriptionError):
        await client.async_pull()
    with pytest.raises(TapoKasaOnvifSubscriptionError):
        await client.async_renew()
    await client.async_unsubscribe()
    assert wire.calls == []


@pytest.mark.parametrize("operation", ["PullMessages", "Renew"])
async def test_expired_subscription(
    client: TapoKasaOnvifClient, wire: OnvifWire, operation: str
) -> None:
    """Test that a subscription the device dropped is forgotten."""
    await client.async_subscribe()
    wire.expire()
    with pytest.raises(TapoKasaOnvifSubscriptionError):
        await (
            client.async_pull() if operation == "PullMessages" else client.async_renew()
        )
    assert not client.subscribed
    assert client.expires is None
    await client.async_subscribe()
    assert wire.operations()[-3:] == [
        operation,
        "CreatePullPointSubscription",
        "SetSynchronizationPoint",
    ]


@pytest.mark.parametrize(
    ("answer", "error", "kept"),
    [
        (b"not xml", TapoKasaResponseError, True),
        ((400, NOT_AUTHORIZED), TapoKasaAuthError, True),
        (ClientConnectionError(), TapoKasaConnectionError, True),
        ((500, b"<html/>"), TapoKasaOnvifSubscriptionError, False),
        (404, TapoKasaOnvifSubscriptionError, False),
        ((400, INVALID), TapoKasaOnvifSubscriptionError, False),
    ],
)
async def test_pull_failures(
    client: TapoKasaOnvifClient,
    wire: OnvifWire,
    answer: int | bytes | tuple[int, bytes] | Exception,
    error: type[Exception],
    kept: bool,
) -> None:
    """Test which failures of a pull keep the subscription."""
    await client.async_subscribe()
    wire.fail("PullMessages", answer)
    with pytest.raises(error) as raised:
        await client.async_pull()
    assert type(raised.value) is error
    assert client.subscribed is kept


async def test_subscription_replaced_during_pull(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that a pull failing late leaves a newer subscription alone."""
    await client.async_subscribe()
    wire.expire()
    released = wire.hold("PullMessages")
    pull = asyncio.create_task(client.async_pull())
    while "PullMessages" not in wire.waiting:
        await asyncio.sleep(0)
    await client.async_subscribe()
    released.set()
    with pytest.raises(TapoKasaOnvifSubscriptionError):
        await pull
    assert client.subscribed
    assert wire.operations()[-4:] == [
        "Unsubscribe",
        "CreatePullPointSubscription",
        "SetSynchronizationPoint",
        "PullMessages",
    ]


async def test_unsubscribe(client: TapoKasaOnvifClient, wire: OnvifWire) -> None:
    """Test that the subscription is cancelled once."""
    await client.async_subscribe()
    await client.async_unsubscribe()
    assert not client.subscribed
    assert client.expires is None
    assert wire.subscriptions == {}
    assert wire.calls[-1].addressing["To"] == SUBSCRIPTION_ADDRESS
    await client.async_unsubscribe()
    assert wire.operations()[-1] == "Unsubscribe"
    assert len(wire.calls) == 5


@pytest.mark.parametrize(
    "answer", [ClientConnectionError(), (400, UNKNOWN_SUBSCRIPTION), b"oops"]
)
async def test_unsubscribe_never_raises(
    client: TapoKasaOnvifClient,
    wire: OnvifWire,
    answer: tuple[int, bytes] | bytes | Exception,
) -> None:
    """Test that a failed cancellation is ignored and the subscription forgotten."""
    await client.async_subscribe()
    wire.fail("Unsubscribe", answer)
    await client.async_unsubscribe()
    assert not client.subscribed


async def test_connection_failure(client: TapoKasaOnvifClient, wire: OnvifWire) -> None:
    """Test that a transport failure is reported as such."""
    wire.fail("GetSystemDateAndTime", ClientConnectionError())
    with pytest.raises(TapoKasaConnectionError):
        await client.async_get_time()
    assert client.offset is None


async def test_relative_times_granted_nothing(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that a grant of nothing switches to absolute times at once."""
    wire.granted = 0
    await client.async_subscribe()
    assert wire.operations()[2:] == [
        "CreatePullPointSubscription",
        "Renew",
        "SetSynchronizationPoint",
    ]
    assert wire.calls[-2].body[0].text == zulu(
        DEVICE_TIME + timedelta(seconds=SUBSCRIPTION_LIFETIME)
    )
    assert client.expires == CLIENT_TIME + timedelta(seconds=SUBSCRIPTION_LIFETIME)


async def test_implausible_grant(client: TapoKasaOnvifClient, wire: OnvifWire) -> None:
    """Test that a grant spanning the years a datetime holds is not believed."""
    wire.fail(
        "CreatePullPointSubscription",
        envelope(
            "<tev:CreatePullPointSubscriptionResponse><tev:SubscriptionReference>"
            f"<wsa5:Address>{SUBSCRIPTION_ADDRESS}</wsa5:Address>"
            "</tev:SubscriptionReference>"
            "<wsnt:CurrentTime>0001-01-01T00:00:00Z</wsnt:CurrentTime>"
            "<wsnt:TerminationTime>9999-12-31T00:00:00Z</wsnt:TerminationTime>"
            "</tev:CreatePullPointSubscriptionResponse>"
        ),
    )
    await client.async_subscribe()
    assert client.expires == CLIENT_TIME + timedelta(seconds=SUBSCRIPTION_LIFETIME)


async def test_pull_out_of_range_time(
    client: TapoKasaOnvifClient, wire: OnvifWire
) -> None:
    """Test that a message time beyond the years a datetime holds reads as None."""
    await client.async_subscribe()
    wire.messages.append(
        notification(MOTION, {"IsMotion": "true"}, time="0001-01-01T00:00:00+01:00")
    )
    (event,) = await client.async_pull()
    assert event.time is None
    assert event.key is TapoKasaOnvifDetection.MOTION


# Clock answer of a device that only tells its local date and time.
LOCAL_CLOCK: Final = envelope(
    "<tds:GetSystemDateAndTimeResponse><tds:SystemDateAndTime>"
    "<tt:DateTimeType>NTP</tt:DateTimeType><tt:DaylightSavings>true"
    "</tt:DaylightSavings><tt:LocalDateTime><tt:Time><tt:Hour>13</tt:Hour>"
    "<tt:Minute>34</tt:Minute><tt:Second>56</tt:Second></tt:Time><tt:Date>"
    "<tt:Year>2026</tt:Year><tt:Month>12</tt:Month><tt:Day>20</tt:Day></tt:Date>"
    "</tt:LocalDateTime></tds:SystemDateAndTime></tds:GetSystemDateAndTimeResponse>"
)


async def test_clock_without_utc(session: ClientSession, wire: OnvifWire) -> None:
    """Test that a device without a UTC clock gets tokens dated by the local clock."""
    client = TapoKasaOnvifClient(session, HOST, CREDENTIALS, clock=lambda: DEVICE_TIME)
    wire.fail("GetSystemDateAndTime", LOCAL_CLOCK, LOCAL_CLOCK)
    with pytest.raises(TapoKasaResponseError):
        await client.async_get_time()
    assert client.offset == timedelta()
    await client.async_set_time(DEVICE_TIME + timedelta(seconds=2))
    assert wire.daylight_savings
    assert client.offset == timedelta(seconds=2)
    assert [call.status for call in wire.calls] == [200, 200, 200]


async def test_clock_unreadable(session: ClientSession, wire: OnvifWire) -> None:
    """Test that requests go on, dated locally, when the clock cannot be read."""
    client = TapoKasaOnvifClient(session, HOST, CREDENTIALS, clock=lambda: DEVICE_TIME)
    wire.fail("GetSystemDateAndTime", (500, NOT_SUPPORTED), b"not xml")
    await client.async_subscribe()
    assert client.offset == timedelta()
    assert wire.operations() == ["GetSystemDateAndTime", *SUBSCRIBE]
    assert wire.calls[0].token == {}
    assert wire.calls[1].token["Created"] == zulu(DEVICE_TIME)


@pytest.mark.parametrize(
    ("local", "statuses"), [(DEVICE_TIME, [400, 200]), (CLIENT_TIME, [400, 400])]
)
async def test_clock_needs_a_token(
    session: ClientSession, wire: OnvifWire, local: datetime, statuses: list[int]
) -> None:
    """Test that a clock reading refused without a token is asked with one.

    The token of the second reading is dated by the local clock, which the
    device refuses when that clock is far from its own.
    """
    wire.secure_clock = True
    client = TapoKasaOnvifClient(session, HOST, CREDENTIALS, clock=lambda: local)
    if statuses[-1] == 200:
        assert await client.async_get_time() == DEVICE_TIME
        assert client.offset == timedelta()
    else:
        with pytest.raises(TapoKasaAuthError) as raised:
            await client.async_get_time()
        assert raised.value.method == "GetSystemDateAndTime"
        assert client.offset is None
    assert [call.status for call in wire.calls] == statuses
    assert wire.calls[0].token == {}
    assert wire.calls[1].token["Created"] == zulu(local)


async def test_clock_needs_a_token_without_credentials(
    session: ClientSession, wire: OnvifWire
) -> None:
    """Test that a refused clock reading is not asked again without credentials."""
    wire.secure_clock = True
    client = TapoKasaOnvifClient(
        session, HOST, TapoKasaCredentials(username="", password="")
    )
    with pytest.raises(TapoKasaAuthError):
        await client.async_get_time()
    assert len(wire.calls) == 1
