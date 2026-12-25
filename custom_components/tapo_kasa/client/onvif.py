"""ONVIF client of the Tapo / Kasa cameras: device clock and pull-point events.

Mains powered cameras and doorbells serve ONVIF on a port of their own, under
the camera account the user creates for the device in the Tapo app. This
module speaks the small part of ONVIF the integration needs: reading and
setting the clock of the device, and receiving its detections through a
pull-point subscription. Requests are SOAP 1.2 envelopes written here by hand
and sent through the HTTP helper of the client on the session handed in;
answers are parsed with defusedxml, with document type declarations refused,
because they come from the network.

Every request except the clock reading carries a WS-Security UsernameToken
with a password digest. The device refuses a token whose creation time is far
from its own clock, which on these cameras often drifts or sits in another
time zone. The client therefore reads the clock of the device first, which
needs no account, keeps the offset between that clock and the local one, and
dates every token by the clock of the device. A device that only tells its
clock to an authenticated request is asked again with a token dated by the
local clock, and one that does not tell a usable clock at all gets tokens
dated by the local clock.

Events follow the pull-point pattern: the address of the event service is
read from the capabilities of the device, or from its service list when the
capabilities do not name it, a subscription is created there, then messages
are pulled from the address it returns until the subscription expires or is
renewed. Right after its creation, the subscription is given a
synchronization point, which asks the device to send the current state of
every property again. Requests always go to the host the client was given,
so that an answer cannot send the credentials elsewhere. The event service
is reached on the port the client was given as well, while a pull point is
reached on the port the device announces for it: cameras open a port of
their own for each pull point. A pull point whose port refuses the
connection is reached on the port of the client instead, which the client
keeps for every pull point once the device answered there.

Each data item of a notification becomes one event. Topics are normalised
and looked up, with the name of the data item, in a static table that gives
each detection a Tapo camera announces a stable key; the vendor items of the
smart detections are also read under any detector topic of the rule engine
the table does not list. An event of a topic or an item the table does not
know is still returned, without a key, so that the caller decides what to do
with it. A value is a boolean when it is true or false, and for the items of
a detection, named Is followed by a capital letter, when it is 1 or 0 as
well, as xs:boolean allows.

Failures are reported with the exceptions of the client. Refused credentials
raise TapoKasaAuthError. A subscription the device no longer serves raises
TapoKasaOnvifSubscriptionError and is forgotten, so that a new one can be
created. Any other SOAP fault, and any answer that cannot be parsed or misses
a required element, raises TapoKasaResponseError. A pull the device closes
without answering, which some firmware does to a pull held for long, is
told apart from the other failures of the connection.

Envelope building and answer parsing are module-level pure functions; the
client adds the state, the time and the randomness, both of which can be
injected.
"""

from base64 import b64encode
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial
from http import HTTPStatus
import logging
import re
from secrets import token_bytes
from typing import Final, NamedTuple
from uuid import uuid4
from xml.etree.ElementTree import Element, ParseError, tostring
from xml.sax.saxutils import escape

from aiohttp import ClientConnectorError, ClientSession, ServerDisconnectedError, hdrs
from defusedxml.ElementTree import fromstring

from .const import DEFAULT_TIMEOUT, HIGHEST_PORT, ONVIF_PORT
from .crypto import digest
from .errors import (
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaError,
    TapoKasaResponseError,
    TapoKasaUnsupportedError,
)
from .http import async_post
from .models import TapoKasaCredentials

_LOGGER = logging.getLogger(__name__)

# Lifetime in seconds asked for a subscription. A short lifetime keeps the
# camera from piling up subscriptions that were never cancelled, since ONVIF
# offers no way to list them and a camera stops serving events once its few
# slots are taken.
SUBSCRIPTION_LIFETIME: Final = 600.0

# Longest wait in seconds of one pull for messages to arrive, and largest
# number of messages one pull may return. Some firmware closes a connection
# that carries nothing for about 25 seconds, so that a pull held longer ends
# without an answer.
PULL_TIMEOUT: Final = 20.0
PULL_LIMIT: Final = 100

# Name that stands for any data item in the topic table, for topics whose
# single data item is not named consistently between devices.
ANY_ITEM: Final = "*"

# Path of the device management service, the same on every camera.
_DEVICE_PATH: Final = "/onvif/device_service"

# Namespaces of the SOAP 1.2 envelope, of WS-Security, of WS-Addressing, of
# the ONVIF device, event and schema definitions, and of WS-BaseNotification.
_SOAP: Final = "http://www.w3.org/2003/05/soap-envelope"
_WSSE: Final = (
    "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
)
_WSU: Final = (
    "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
)
_WSA: Final = "http://www.w3.org/2005/08/addressing"
_TDS: Final = "http://www.onvif.org/ver10/device/wsdl"
_TEV: Final = "http://www.onvif.org/ver10/events/wsdl"
_TT: Final = "http://www.onvif.org/ver10/schema"
_WSNT: Final = "http://docs.oasis-open.org/wsn/b-2"

# Type of a password given as a digest, and encoding of the nonce, in a
# UsernameToken.
_PASSWORD_DIGEST: Final = (
    "http://docs.oasis-open.org/wss/2004/01/"
    "oasis-200401-wss-username-token-profile-1.0#PasswordDigest"
)
_BASE64_BINARY: Final = (
    "http://docs.oasis-open.org/wss/2004/01/"
    "oasis-200401-wss-soap-message-security-1.0#Base64Binary"
)

# Content type of a SOAP 1.2 request, completed by the action of the request.
_CONTENT_TYPE: Final = "application/soap+xml; charset=utf-8"

# Format of a time written in UTC with a Z suffix and whole seconds, the form
# every camera accepts in a token and in a termination time.
_ZULU: Final = "%Y-%m-%dT%H:%M:%SZ"

# Length in bytes of the nonce of a UsernameToken.
_NONCE_BYTES: Final = 16

# Range of the device clock taken as a reading. Cameras without a clock set
# report a time around 1970 or 2000, which is kept so that it can be
# corrected; a time outside the range is noise, and keeping it would push
# the dates computed from it beyond what a datetime can hold.
_CLOCK_RANGE: Final = (
    datetime(1900, 1, 1, tzinfo=UTC),
    datetime(3000, 1, 1, tzinfo=UTC),
)

# Longest time a subscription answer is believed to grant. A longer one is
# noise and stands for the lifetime asked.
_MAX_GRANT: Final = timedelta(days=1)

# Bounds of the reference parameters echoed with each request to a
# subscription: their number, how deeply they nest and the length of their
# text. A device needs one or two short ones; the bounds keep a crafted answer
# from making the serialisation recurse deeply or every request large.
_MAX_PARAMETERS: Final = 8
_MAX_PARAMETER_DEPTH: Final = 8
_MAX_PARAMETER_TEXT: Final = 4096

# Scheme and authority at the start of an address, neither of them validated,
# so that an authority the device writes wrongly, such as a port repeated
# twice, does not hide the path and the query that follow.
_SCHEME_AUTHORITY: Final = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:)?(?://[^/?#]*)?")

# Authority of an address that has one, captured without its slashes.
_AUTHORITY: Final = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]*:)?//([^/?#]*)")

# Authority that ends with a port: optional user information, then a host
# name or address, an IPv6 one between brackets, then the port. An authority
# written any other way, such as with its port repeated, tells no port.
_HOST_PORT: Final = re.compile(r"(?:[^@]*@)?(?:\[[^\]]*\]|[^:\[\]]*):(\d{1,5})")

# Detector topics of the rule engine. Cameras announce detectors beyond the
# ones of the topic table, such as an intrusion detector, which carry the
# vendor items of the smart detections the same way.
_DETECTOR_TOPIC: Final = re.compile(r"tns1:RuleEngine/[^/]+Detector/[^/]+")

# Name of the data item of a detection: Is followed by a capital letter.
_DETECTION_ITEM: Final = re.compile(r"Is[A-Z]")

# Fragments of the codes and texts of a SOAP fault, in lower case, that tell
# refused credentials: ter:NotAuthorized, wsse:FailedAuthentication,
# wsse:InvalidSecurity, wsse:InvalidSecurityToken and wsse:FailedCheck, and
# reasons such as "Sender not authorized".
_AUTH_MARKERS: Final = ("auth", "invalidsecurity", "failedcheck")

# Values of a boolean data item, in lower case, and the digits xs:boolean
# also accepts, which are only read so for the data item of a detection: the
# 1 or the 0 of another item may be a count.
_BOOLEANS: Final = {"true": True, "false": False}
_DIGITS: Final = {"1": True, "0": False}

# Parts of tt:DateTime, as paths below it, in the order a datetime takes them.
_DATE_PARTS: Final = (
    ("Date", "Year"),
    ("Date", "Month"),
    ("Date", "Day"),
    ("Time", "Hour"),
    ("Time", "Minute"),
    ("Time", "Second"),
)


class TapoKasaOnvifDetection(StrEnum):
    """Detection reported by an ONVIF event, valued by its stable key."""

    MOTION = "motion"
    PERSON = "person"
    VEHICLE = "vehicle"
    PET = "pet"
    LINE_CROSSING = "line_crossing"
    INTRUSION = "intrusion"
    TAMPER = "tamper"
    PACKAGE_DELIVERY = "package_delivery"
    PACKAGE_PICKUP = "package_pickup"


# Boolean data items of the smart detections of Tapo cameras. The ONVIF event
# parser Home Assistant uses accepts each of them under every vendor topic
# below and reads the first one it knows, so the whole set applies to each of
# those topics. IsPet covers dogs and cats alike.
_TAPO_ITEMS: Final = {
    "IsPeople": TapoKasaOnvifDetection.PERSON,
    "IsVehicle": TapoKasaOnvifDetection.VEHICLE,
    "IsPet": TapoKasaOnvifDetection.PET,
    "IsLineCross": TapoKasaOnvifDetection.LINE_CROSSING,
    "IsIntrusion": TapoKasaOnvifDetection.INTRUSION,
    "IsTamper": TapoKasaOnvifDetection.TAMPER,
    "IsPackageDeliver": TapoKasaOnvifDetection.PACKAGE_DELIVERY,
    "IsPackagePickup": TapoKasaOnvifDetection.PACKAGE_PICKUP,
}

# Detections by normalised topic and data item name. Evidence for each entry:
# - CellMotionDetector/Motion: the motion sensor of the former Tapo
#   integration came from this topic; IsMotion is the data item the ONVIF
#   analytics specification defines for it, and the parser Home Assistant
#   uses reads the first data item whatever its name, hence ANY_ITEM.
# - the eight vendor topics with _TAPO_ITEMS: the Tapo parser of the ONVIF
#   event parser package used by Home Assistant registers exactly these
#   topics, and the former integration built its person, vehicle, pet, line
#   crossing, intrusion, tamper and package sensors from them.
# - FieldDetector/ObjectsInside and TamperDetector/Tamper: standard ONVIF
#   rule engine topics with the data items IsInside and IsTamper, parsed by
#   Home Assistant as field (intrusion) and tamper detections from their
#   first data item whatever its name, hence ANY_ITEM as well.
# - MyRuleDetector and UserAlarm/IVA topics: detection topics the same parser
#   package registers for other cameras, reading their first data item
#   whatever its name; whether Tapo firmware sends them is not established.
ONVIF_TOPICS: Final = {
    "tns1:RuleEngine/CellMotionDetector/Motion": {
        "IsMotion": TapoKasaOnvifDetection.MOTION,
        ANY_ITEM: TapoKasaOnvifDetection.MOTION,
    },
    "tns1:RuleEngine/CellMotionDetector/Intrusion": _TAPO_ITEMS,
    "tns1:RuleEngine/CellMotionDetector/LineCross": _TAPO_ITEMS,
    "tns1:RuleEngine/CellMotionDetector/People": _TAPO_ITEMS,
    "tns1:RuleEngine/CellMotionDetector/Tamper": _TAPO_ITEMS,
    "tns1:RuleEngine/CellMotionDetector/TpSmartEvent": _TAPO_ITEMS,
    "tns1:RuleEngine/LineCrossDetector/LineCross": _TAPO_ITEMS,
    "tns1:RuleEngine/PeopleDetector/People": _TAPO_ITEMS,
    "tns1:RuleEngine/TPSmartEventDetector/TPSmartEvent": _TAPO_ITEMS,
    "tns1:RuleEngine/FieldDetector/ObjectsInside": {
        "IsInside": TapoKasaOnvifDetection.INTRUSION,
        ANY_ITEM: TapoKasaOnvifDetection.INTRUSION,
    },
    "tns1:RuleEngine/TamperDetector/Tamper": {
        "IsTamper": TapoKasaOnvifDetection.TAMPER,
        ANY_ITEM: TapoKasaOnvifDetection.TAMPER,
    },
    "tns1:RuleEngine/MyRuleDetector/PeopleDetect": {
        ANY_ITEM: TapoKasaOnvifDetection.PERSON
    },
    "tns1:RuleEngine/MyRuleDetector/VehicleDetect": {
        ANY_ITEM: TapoKasaOnvifDetection.VEHICLE
    },
    "tns1:RuleEngine/MyRuleDetector/DogCatDetect": {
        ANY_ITEM: TapoKasaOnvifDetection.PET
    },
    "tns1:UserAlarm/IVA/HumanShapeDetect": {ANY_ITEM: TapoKasaOnvifDetection.PERSON},
}


class TapoKasaOnvifSubscriptionError(TapoKasaResponseError):
    """Report a pull-point subscription the device does not serve.

    The device answered a pull or a renewal with a fault or an error status,
    which is what it does once the subscription expired or after a restart,
    or no subscription exists. The client has forgotten the subscription: a
    new one has to be created.
    """

    _text = "Event subscription not served by the device"


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaOnvifEvent:
    """One data item of an ONVIF notification."""

    # Normalised topic, e.g. tns1:RuleEngine/CellMotionDetector/Motion.
    topic: str
    # Detection of the topic and data item, None when the table has neither.
    key: TapoKasaOnvifDetection | None
    # Name and raw value of the data item, both empty for a message without
    # any data item.
    name: str
    value: str
    # Value as a boolean when it is "true" or "false", or "1" or "0" for the
    # data item of a detection, None otherwise.
    state: bool | None
    # PropertyOperation of the message: Initialized for a state the device
    # sends again, which some firmware also writes for a new state, Changed,
    # Deleted, or None.
    operation: str | None
    # UtcTime of the message, timezone aware, None when absent or invalid.
    time: datetime | None
    # Source items of the message by name, such as the video source token or
    # the rule, which tell apart the lenses and the rules of one device.
    source: Mapping[str, str] = field(default_factory=dict)


class _Operation(NamedTuple):
    """ONVIF operation: name of its request element and SOAP action."""

    name: str
    action: str


# Operations the client sends: clock reading and setting, event service
# lookup, then creation, synchronization point, pull, renewal and
# cancellation of a subscription.
_GET_TIME: Final = _Operation("GetSystemDateAndTime", f"{_TDS}/GetSystemDateAndTime")
_SET_TIME: Final = _Operation("SetSystemDateAndTime", f"{_TDS}/SetSystemDateAndTime")
_GET_CAPABILITIES: Final = _Operation("GetCapabilities", f"{_TDS}/GetCapabilities")
_GET_SERVICES: Final = _Operation("GetServices", f"{_TDS}/GetServices")
_CREATE: Final = _Operation(
    "CreatePullPointSubscription",
    f"{_TEV}/EventPortType/CreatePullPointSubscriptionRequest",
)
_SYNCHRONIZE: Final = _Operation(
    "SetSynchronizationPoint",
    f"{_TEV}/PullPointSubscription/SetSynchronizationPointRequest",
)
_PULL: Final = _Operation(
    "PullMessages", f"{_TEV}/PullPointSubscription/PullMessagesRequest"
)
_RENEW: Final = _Operation(
    "Renew", "http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/RenewRequest"
)
_UNSUBSCRIBE: Final = _Operation(
    "Unsubscribe",
    "http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/UnsubscribeRequest",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Endpoint:
    """Service the device announced: its event service or a pull point."""

    # Address as the device announced it, which goes into the To header.
    address: str
    # Same address moved onto the host of the client, where requests go.
    url: str
    # Reference parameters to echo as headers, serialised.
    parameters: tuple[str, ...] = ()
    # Same address on the port of the client, where requests go when the
    # port of the url refuses the connection; None when both are the same.
    fallback: str | None = None


class _DeviceClock(NamedTuple):
    """Clock reading of the device, with its offset to the local clock.

    The time is None when the device does not tell a usable UTC clock.
    """

    time: datetime | None
    daylight_savings: bool
    offset: timedelta


def _local(tag: str) -> str:
    """Return the local name of an element tag, without its namespace."""
    return tag.rpartition("}")[2]


def _children(element: Element, name: str) -> Iterator[Element]:
    """Yield the children of an element with a local name."""
    return (child for child in element if _local(child.tag) == name)


def _find(element: Element, *path: str) -> Element | None:
    """Return the first element down a path of local names, or None."""
    for name in path:
        if (found := next(_children(element, name), None)) is None:
            return None
        element = found
    return element


def _required(element: Element, *path: str) -> Element:
    """Return the first element down a path of local names.

    A missing element raises TapoKasaResponseError.
    """
    if (found := _find(element, *path)) is None:
        raise TapoKasaResponseError
    return found


def _text(element: Element, *path: str) -> str:
    """Return the stripped text of an element down a path, empty when absent."""
    return (
        "" if (found := _find(element, *path)) is None else (found.text or "").strip()
    )


def _as_utc(value: datetime) -> datetime:
    """Return a time in UTC, reading a naive time as UTC already."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def zulu(value: datetime) -> str:
    """Return a time in UTC with a Z suffix and whole seconds."""
    return _as_utc(value).strftime(_ZULU)


def duration(seconds: float) -> str:
    """Return a number of seconds as a relative xs:duration in whole seconds."""
    return f"PT{int(seconds)}S"


def parse_time(text: str | None) -> datetime | None:
    """Parse an xs:dateTime into a time in UTC, None when absent or invalid.

    A time without an offset is read as UTC, which is what the devices mean.
    One whose offset moves it out of the years a datetime holds is invalid.
    """
    try:
        return _as_utc(datetime.fromisoformat(text.strip())) if text else None
    except ValueError, OverflowError:
        return None


def normalize_topic(topic: str) -> str:
    """Return a topic without surrounding blanks and trailing separators.

    Cameras write the same topic with or without a trailing slash, sometimes
    followed by a dot; the namespace prefix is kept as written.
    """
    return topic.strip().rstrip("/.")


def detection(topic: str, item: str) -> TapoKasaOnvifDetection | None:
    """Return the detection of a normalised topic and a data item name, or None.

    A detector topic of the rule engine that the table does not list takes
    the vendor items of the smart detections, and no other item.
    """
    items = ONVIF_TOPICS.get(
        topic, _TAPO_ITEMS if _DETECTOR_TOPIC.fullmatch(topic) else {}
    )
    return items.get(item, items.get(ANY_ITEM))


def item_state(name: str, value: str) -> bool | None:
    """Return the value of a data item as a boolean, None when it is none.

    True and false are read whatever their case and surrounding blanks; 1
    and 0 only for the data item of a detection.
    """
    text = value.strip().lower()
    return _BOOLEANS.get(
        text, _DIGITS.get(text) if _DETECTION_ITEM.match(name) else None
    )


def password_digest(password: str, nonce: bytes, created: str) -> str:
    """Return the WS-Security password digest of a nonce and a creation time.

    The digest is the Base64 text of SHA-1 over the nonce, the creation time
    as written in the token and the password, as the UsernameToken profile
    defines it.
    """
    return b64encode(
        digest("sha1", nonce, created.encode(), password.encode())
    ).decode()


def username_token(
    credentials: TapoKasaCredentials, *, nonce: bytes, created: datetime
) -> str:
    """Return the WS-Security header that authenticates a request.

    The password itself never appears in the header, only its digest.
    """
    created_text = zulu(created)
    return (
        f'<wsse:Security xmlns:wsse="{_WSSE}" xmlns:wsu="{_WSU}">'
        "<wsse:UsernameToken>"
        f"<wsse:Username>{escape(credentials.username)}</wsse:Username>"
        f'<wsse:Password Type="{_PASSWORD_DIGEST}">'
        f"{password_digest(credentials.password, nonce, created_text)}"
        "</wsse:Password>"
        f'<wsse:Nonce EncodingType="{_BASE64_BINARY}">'
        f"{b64encode(nonce).decode()}</wsse:Nonce>"
        f"<wsu:Created>{created_text}</wsu:Created>"
        "</wsse:UsernameToken></wsse:Security>"
    )


def addressing_headers(
    action: str, to: str, *, message_id: str, parameters: Iterable[str] = ()
) -> str:
    """Return the WS-Addressing headers of a request to an announced service.

    The reference parameters the device attached to a subscription follow
    the three headers, as WS-Addressing requires.
    """
    return (
        f"<wsa:Action>{escape(action)}</wsa:Action>"
        f"<wsa:MessageID>{escape(message_id)}</wsa:MessageID>"
        f"<wsa:To>{escape(to)}</wsa:To>{''.join(parameters)}"
    )


def build_envelope(body: str, *headers: str) -> bytes:
    """Return a SOAP 1.2 envelope around a body and optional header blocks.

    The prefixes of every namespace the bodies use are declared once on the
    envelope.
    """
    return "".join(
        (
            '<?xml version="1.0" encoding="UTF-8"?>',
            f'<s:Envelope xmlns:s="{_SOAP}" xmlns:wsa="{_WSA}" xmlns:tds="{_TDS}"',
            f' xmlns:tev="{_TEV}" xmlns:tt="{_TT}" xmlns:wsnt="{_WSNT}">',
            f"<s:Header>{''.join(headers)}</s:Header>" if headers else "",
            f"<s:Body>{body}</s:Body></s:Envelope>",
        )
    ).encode()


def time_request(now: datetime, *, daylight_savings: bool) -> str:
    """Return the body that sets the device clock manually to a time.

    No time zone is sent, so the device keeps its own, and the daylight
    saving flag is sent back as the device reported it.
    """
    utc = _as_utc(now)
    return (
        "<tds:SetSystemDateAndTime>"
        "<tds:DateTimeType>Manual</tds:DateTimeType>"
        f"<tds:DaylightSavings>{str(daylight_savings).lower()}</tds:DaylightSavings>"
        "<tds:UTCDateTime>"
        f"<tt:Time><tt:Hour>{utc.hour}</tt:Hour><tt:Minute>{utc.minute}</tt:Minute>"
        f"<tt:Second>{utc.second}</tt:Second></tt:Time>"
        f"<tt:Date><tt:Year>{utc.year}</tt:Year><tt:Month>{utc.month}</tt:Month>"
        f"<tt:Day>{utc.day}</tt:Day></tt:Date>"
        "</tds:UTCDateTime></tds:SetSystemDateAndTime>"
    )


def parse_envelope(data: bytes) -> Element:
    """Return the first element of the body of a SOAP envelope.

    Text that is not well-formed XML, that declares a document type or an
    entity, or that is not an envelope with a non-empty body raises
    TapoKasaResponseError.
    """
    try:
        root = fromstring(data, forbid_dtd=True)
    except (ParseError, ValueError) as err:
        raise TapoKasaResponseError from err
    if (
        _local(root.tag) != "Envelope"
        or (element := next(iter(_required(root, "Body")), None)) is None
    ):
        raise TapoKasaResponseError
    return element


def is_auth_fault(fault: Element) -> bool:
    """Tell whether a SOAP fault reports refused credentials.

    Codes, subcodes and reasons are all read, under SOAP 1.2 and 1.1 alike,
    because cameras put the information in any of them.
    """
    return any(
        marker in (node.text or "").lower()
        for node in fault.iter()
        for marker in _AUTH_MARKERS
    )


def parse_answer(
    status: int, body: bytes, *, operation: str, subscription: bool = False
) -> Element:
    """Return the answer element of an operation, or raise the failure it tells.

    HTTP 401 and a fault about credentials raise TapoKasaAuthError. Another
    fault, or an error status, raises TapoKasaOnvifSubscriptionError for an
    operation on a subscription and TapoKasaResponseError otherwise, and so
    does an answer that is not an envelope when the status is an error. An
    answer that is not the response element of the operation raises
    TapoKasaResponseError.
    """
    if status == HTTPStatus.UNAUTHORIZED:
        raise TapoKasaAuthError(method=operation)
    failure = TapoKasaOnvifSubscriptionError if subscription else TapoKasaResponseError
    try:
        element = parse_envelope(body)
    except TapoKasaResponseError:
        if status == HTTPStatus.OK:
            raise
        raise failure from None
    if _local(element.tag) == "Fault":
        raise (
            TapoKasaAuthError(method=operation) if is_auth_fault(element) else failure()
        )
    if status != HTTPStatus.OK:
        raise failure
    if _local(element.tag) != f"{operation}Response":
        raise TapoKasaResponseError
    return element


def parse_system_time(element: Element) -> tuple[datetime | None, bool]:
    """Return the UTC clock and the daylight saving flag of a time answer.

    The UTC date and time are optional in ONVIF: a clock that is absent,
    incomplete, invalid or outside the plausible range reads as None. An
    answer without the date and time block raises TapoKasaResponseError; a
    missing daylight saving flag reads as false.
    """
    info = _required(element, "SystemDateAndTime")
    return _utc_clock(info), _BOOLEANS.get(
        _text(info, "DaylightSavings").lower(), False
    )


def _utc_clock(info: Element) -> datetime | None:
    """Return the plausible UTC clock of a date and time block, or None."""
    if (utc := _find(info, "UTCDateTime")) is None:
        return None
    try:
        year, month, day, hour, minute, second = (
            int(_required(utc, *path).text or "") for path in _DATE_PARTS
        )
        clock = datetime(year, month, day, hour, minute, second, tzinfo=UTC)
    except TapoKasaResponseError, ValueError, OverflowError:
        return None
    return clock if _CLOCK_RANGE[0] <= clock < _CLOCK_RANGE[1] else None


def parse_events_address(element: Element) -> str | None:
    """Return the event service address a capability or service list names.

    The capabilities name it under Events; the service list names it as the
    service of the event namespace. None when the answer names none.
    """
    if _local(element.tag) == "GetCapabilitiesResponse":
        address = _text(element, "Capabilities", "Events", "XAddr")
    else:
        address = next(
            (
                _text(service, "XAddr")
                for service in _children(element, "Service")
                if _text(service, "Namespace") == _TEV
            ),
            "",
        )
    return address or None


def origin(host: str, port: int) -> str:
    """Return the origin of a host and a port, an IPv6 address between brackets."""
    return f"http://{f'[{host}]' if ':' in host else host}:{port}"


def rebase_address(origin: str, address: str) -> str:
    """Return an address announced by the device, moved onto an origin.

    Only the path and the query of the address are kept; its scheme and its
    authority are dropped, so that one the device writes wrongly cannot make
    the address unusable nor point elsewhere.
    """
    path_query = _SCHEME_AUTHORITY.sub("", address.strip(), count=1).partition("#")[0]
    return f"{origin}/{path_query.lstrip('/')}"


def announced_port(address: str) -> int | None:
    """Return the port an address announced by the device names, or None.

    The port is the one that ends the authority of the address. An address
    without an authority, an authority without a port or written wrongly,
    and a port outside the range of TCP name none.
    """
    if (authority := _AUTHORITY.match(address.strip())) is None or (
        found := _HOST_PORT.fullmatch(authority[1])
    ) is None:
        return None
    return port if 0 < (port := int(found[1])) <= HIGHEST_PORT else None


def _shallow(element: Element) -> bool:
    """Tell whether an element nests no deeper than a reference parameter may.

    The levels are walked one after the other, without recursion.
    """
    level = [element]
    for _ in range(_MAX_PARAMETER_DEPTH):
        if not (level := [child for node in level for child in node]):
            return True
    return False


def parse_subscription(element: Element) -> tuple[str, tuple[str, ...]]:
    """Return the address and the reference parameters of a new subscription.

    Each reference parameter is serialised as a header block marked as such,
    ready to be echoed. A missing or empty address, and reference parameters
    beyond the bounds of their number, depth or length, raise
    TapoKasaResponseError.
    """
    reference = _required(element, "SubscriptionReference")
    if not (address := _text(reference, "Address")):
        raise TapoKasaResponseError
    parameters = (
        [] if (node := _find(reference, "ReferenceParameters")) is None else list(node)
    )
    if len(parameters) > _MAX_PARAMETERS or not all(map(_shallow, parameters)):
        raise TapoKasaResponseError
    for parameter in parameters:
        parameter.set(f"{{{_WSA}}}IsReferenceParameter", "true")
    texts = tuple(tostring(item, encoding="unicode") for item in parameters)
    if sum(map(len, texts)) > _MAX_PARAMETER_TEXT:
        raise TapoKasaResponseError
    return address, texts


def parse_lifetime(element: Element) -> timedelta | None:
    """Return the time a subscription answer grants, None without both times.

    A termination time before the current time grants nothing, and a grant
    beyond a day is not believed and reads as None as well.
    """
    if (
        (termination := parse_time(_text(element, "TerminationTime"))) is None
        or (current := parse_time(_text(element, "CurrentTime"))) is None
        or (granted := termination - current) > _MAX_GRANT
    ):
        return None
    return max(granted, timedelta())


def _items(message: Element, section: str) -> Iterator[tuple[str, str]]:
    """Yield the name and value of the simple items of a message section."""
    if (node := _find(message, section)) is not None:
        yield from (
            (item.get("Name", ""), item.get("Value", ""))
            for item in _children(node, "SimpleItem")
        )


def _message_events(notification: Element) -> Iterator[TapoKasaOnvifEvent]:
    """Yield one event per data item of a notification message.

    A message without any data item still yields one event, with an empty
    name and value, so that nothing the device sends is lost. A notification
    without a topic or a message raises TapoKasaResponseError.
    """
    topic = normalize_topic(_required(notification, "Topic").text or "")
    message = _required(notification, "Message", "Message")
    event = partial(
        TapoKasaOnvifEvent,
        topic=topic,
        operation=message.get("PropertyOperation"),
        time=parse_time(message.get("UtcTime")),
        source=dict(_items(message, "Source")),
    )
    for name, value in list(_items(message, "Data")) or [("", "")]:
        yield event(
            key=detection(topic, name),
            name=name,
            value=value,
            state=item_state(name, value),
        )


def parse_events(element: Element) -> list[TapoKasaOnvifEvent]:
    """Return the events of the notification messages of a pull answer."""
    return [
        event
        for notification in _children(element, "NotificationMessage")
        for event in _message_events(notification)
    ]


def _now() -> datetime:
    """Return the current time in UTC."""
    return datetime.now(UTC)


def _refused(err: TapoKasaConnectionError) -> bool:
    """Tell whether a failure is a connection the device refused to open."""
    return isinstance(err.__cause__, ClientConnectorError)


def _cut(err: TapoKasaConnectionError) -> bool:
    """Tell whether a failure is a request the device closed without answering."""
    return isinstance(err.__cause__, ServerDisconnectedError)


class TapoKasaOnvifClient:
    """ONVIF client of one camera: clock reading and setting, pull-point events.

    The client holds at most one subscription. Pulls and renewals may run at
    the same time, the way a long pull waits while the subscription is
    renewed.
    """

    def __init__(
        self,
        session: ClientSession,
        host: str,
        credentials: TapoKasaCredentials,
        *,
        port: int = ONVIF_PORT,
        timeout: float = DEFAULT_TIMEOUT,
        clock: Callable[[], datetime] = _now,
        nonce: Callable[[], bytes] = partial(token_bytes, _NONCE_BYTES),
        announced_ports: bool = True,
    ) -> None:
        """Prepare the client of a camera; nothing is sent before the first call.

        The clock returns the current local time, timezone aware, and the
        nonce source returns fresh random bytes for each token. Without
        announced ports, pull points are reached on the port given, as when
        the device was seen to refuse the ports it announces.
        """
        self._session = session
        self._credentials = credentials
        self._timeout = timeout
        self._clock = clock
        self._nonce = nonce
        self._host = host
        self._port = port
        self._origin = origin(host, port)
        self._announced_ports = announced_ports
        # Device clock minus local clock, None until the device clock is read,
        # zero when the device does not tell it.
        self._offset: timedelta | None = None
        # Event service, once found.
        self._events: _Endpoint | None = None
        self._subscription: _Endpoint | None = None
        # Local time at which the device drops the subscription.
        self._expires: datetime | None = None
        # Device time of the last creation, renewal or synchronization point
        # of the subscription.
        self._synchronized: datetime | None = None
        # Set once the device is seen to shorten relative termination times:
        # termination times are then sent as absolute times of its clock.
        self._absolute = False

    @property
    def subscribed(self) -> bool:
        """Tell whether the client holds a subscription."""
        return self._subscription is not None

    @property
    def announced_ports(self) -> bool:
        """Tell whether pull points are reached on the ports the device announces.

        It stops being so once a pull point refused the connection on its
        port and the device answered on the port of the client.
        """
        return self._announced_ports

    @property
    def synchronized(self) -> datetime | None:
        """Return the device time of the last creation, renewal or synchronization.

        A state the device sends again is dated no later than that, to within
        the second it is written to. None before the first subscription.
        """
        return self._synchronized

    @property
    def offset(self) -> timedelta | None:
        """Return the device clock minus the local clock, None before a reading.

        The offset is zero when the device does not tell its UTC clock.
        """
        return self._offset

    @property
    def expires(self) -> datetime | None:
        """Return the local time at which the subscription ends, None without one."""
        return self._expires

    async def async_get_time(self) -> datetime:
        """Read the device clock in UTC and record its offset to the local clock.

        The reading needs no credentials on most devices. A device that does
        not tell a usable UTC clock raises TapoKasaResponseError.
        """
        if (clock := (await self._async_read_clock()).time) is None:
            raise TapoKasaResponseError
        return clock

    async def async_set_time(self, now: datetime) -> None:
        """Set the device clock manually to a UTC time.

        The time zone of the device is left as it is, and so is its daylight
        saving flag, read just before. A naive time is read as UTC. The
        recorded offset then follows the new device clock.
        """
        utc = _as_utc(now)
        clock = await self._async_read_clock()
        offset = utc - self._clock()
        await self._async_call(
            f"{self._origin}{_DEVICE_PATH}",
            _SET_TIME,
            time_request(utc, daylight_savings=clock.daylight_savings),
        )
        self._offset = offset

    async def async_subscribe(self, *, lifetime: float = SUBSCRIPTION_LIFETIME) -> None:
        """Create a pull-point subscription for a lifetime in seconds.

        A subscription already held is cancelled first, so that the device
        does not keep it until it expires. The event service is located once.
        A device that grants less than half the lifetime asked in relative
        form is renewed at once with an absolute termination time, which it
        then gets for every renewal. The new subscription then gets its
        synchronization point.
        """
        await self.async_unsubscribe()
        element = await self._async_call(
            self._events or await self._async_events(),
            _CREATE,
            "<tev:CreatePullPointSubscription><tev:InitialTerminationTime>"
            f"{self._termination(lifetime)}"
            "</tev:InitialTerminationTime></tev:CreatePullPointSubscription>",
        )
        self._subscription = self._pull_point(*parse_subscription(element))
        granted = self._expire(element, lifetime)
        _LOGGER.debug("ONVIF subscription created for %s s", granted.total_seconds())
        if not self._absolute and granted < timedelta(seconds=lifetime / 2):
            _LOGGER.debug("ONVIF device shortens relative times, using absolute ones")
            self._absolute = True
            await self.async_renew(lifetime=lifetime)
        await self._async_synchronize()

    async def async_pull(
        self, *, timeout: float = PULL_TIMEOUT, limit: int = PULL_LIMIT
    ) -> list[TapoKasaOnvifEvent] | None:
        """Pull the pending messages, waiting up to a timeout in seconds for one.

        The HTTP exchange is given the pull timeout on top of the time limit
        of the client, since the device holds the answer until a message
        arrives or the timeout ends. None tells a pull the device closed
        without answering, which leaves the subscription as it was.
        """
        try:
            element = await self._async_call_subscription(
                _PULL,
                f"<tev:PullMessages><tev:Timeout>{duration(timeout)}</tev:Timeout>"
                f"<tev:MessageLimit>{limit}</tev:MessageLimit></tev:PullMessages>",
                timeout=self._timeout + timeout,
            )
        except TapoKasaConnectionError as err:
            if not _cut(err):
                raise
            _LOGGER.debug("ONVIF pull closed by the device without an answer")
            return None
        events = parse_events(element)
        _LOGGER.debug("ONVIF pull returned %s events", len(events))
        return events

    async def async_renew(self, *, lifetime: float = SUBSCRIPTION_LIFETIME) -> None:
        """Extend the subscription by a lifetime in seconds from now."""
        element = await self._async_call_subscription(
            _RENEW,
            "<wsnt:Renew><wsnt:TerminationTime>"
            f"{self._termination(lifetime)}"
            "</wsnt:TerminationTime></wsnt:Renew>",
        )
        _LOGGER.debug(
            "ONVIF subscription renewed for %s s",
            self._expire(element, lifetime).total_seconds(),
        )

    async def async_unsubscribe(self) -> None:
        """Cancel the subscription, if any, without ever raising a client error.

        The subscription is forgotten before the request is sent: a device
        that does not answer drops it anyway when it expires.
        """
        if (subscription := self._subscription) is None:
            return
        self._subscription = self._expires = None
        try:
            await self._async_call(
                subscription, _UNSUBSCRIBE, "<wsnt:Unsubscribe/>", subscription=True
            )
        except TapoKasaError as err:
            _LOGGER.debug("ONVIF unsubscription failed: %s", err)

    async def _async_synchronize(self) -> None:
        """Ask the device to send the current state of every property again.

        The request is optional: a device that refuses it, or whose answer
        does not arrive, as when the connection fails or times out, keeps
        the subscription just created, whose states then only arrive as they
        change. The failure is logged, and the pulls that follow find out
        whether the subscription still works. A refusal of the credentials
        is raised, as for any other request of the subscription.
        """
        try:
            await self._async_call_subscription(
                _SYNCHRONIZE, "<tev:SetSynchronizationPoint/>", kept=True
            )
        except (TapoKasaResponseError, TapoKasaConnectionError) as err:
            _LOGGER.debug("ONVIF synchronization point not set: %s", err)
            return
        now = self._device_now()
        self._synchronized = max(self._synchronized or now, now)

    def _pull_point(self, address: str, parameters: tuple[str, ...]) -> _Endpoint:
        """Return the pull point of a subscription, on the host of the client.

        The pull point keeps the port its address names, with the port of
        the client as a fallback, unless announced ports are not used or the
        address names no valid port.
        """
        url = rebase_address(self._origin, address)
        if not self._announced_ports or (port := announced_port(address)) in (
            None,
            self._port,
        ):
            return _Endpoint(address=address, url=url, parameters=parameters)
        return _Endpoint(
            address=address,
            url=rebase_address(origin(self._host, port), address),
            parameters=parameters,
            fallback=url,
        )

    def _device_now(self) -> datetime:
        """Return the current time by the device clock, as far as it is known.

        The offset is always known once an authenticated request preceded;
        an unknown one counts as none.
        """
        return self._clock() + (self._offset or timedelta())

    def _termination(self, lifetime: float) -> str:
        """Return the termination time of a lifetime, relative or absolute.

        An absolute time is written by the device clock.
        """
        return (
            zulu(self._device_now() + timedelta(seconds=lifetime))
            if self._absolute
            else duration(lifetime)
        )

    def _expire(self, element: Element, lifetime: float) -> timedelta:
        """Record when the subscription of an answer ends; return the time granted.

        Without both times in the answer, or with a grant that is not
        believed, the lifetime asked is assumed. A grant of nothing is kept as
        it is: it tells a device that mishandles relative times. The device
        time of the answer is recorded as well, estimated by the clock offset
        when the answer does not tell it.
        """
        if (granted := parse_lifetime(element)) is None:
            granted = timedelta(seconds=lifetime)
        self._expires = self._clock() + granted
        self._synchronized = (
            parse_time(_text(element, "CurrentTime")) or self._device_now()
        )
        return granted

    async def _async_read_clock(self) -> _DeviceClock:
        """Read the device clock and record its offset to the local clock.

        The reading is sent without a token. A device that refuses it is
        asked once more with a token dated by the local clock, when the
        client has credentials. A device that does not tell a usable UTC
        clock is given a zero offset.
        """
        read = partial(
            self._async_call,
            f"{self._origin}{_DEVICE_PATH}",
            _GET_TIME,
            "<tds:GetSystemDateAndTime/>",
        )
        try:
            element = await read(secure=False)
        except TapoKasaAuthError, TapoKasaResponseError:
            if not self._has_credentials:
                raise
            _LOGGER.debug("ONVIF clock reading refused, asking again with a token")
            element = await read(offset=timedelta())
        device, daylight_savings = parse_system_time(element)
        self._offset = timedelta() if device is None else device - self._clock()
        return _DeviceClock(device, daylight_savings, self._offset)

    async def _async_offset(self) -> timedelta:
        """Return the offset of the device clock, read first when unknown.

        A device whose clock cannot be read is given a zero offset, so that
        its requests are dated by the local clock instead of failing.
        """
        if self._offset is None:
            try:
                return (await self._async_read_clock()).offset
            except TapoKasaResponseError:
                _LOGGER.debug("ONVIF device clock unreadable, using the local clock")
                self._offset = timedelta()
        return self._offset

    @property
    def _has_credentials(self) -> bool:
        """Tell whether both the user name and the password are set."""
        return bool(self._credentials.username and self._credentials.password)

    async def _async_events(self) -> _Endpoint:
        """Locate the event service, from the capabilities or the service list.

        A device whose answers name no event service raises
        TapoKasaUnsupportedError.
        """
        for operation, body in (
            (
                _GET_CAPABILITIES,
                "<tds:GetCapabilities><tds:Category>Events</tds:Category>"
                "</tds:GetCapabilities>",
            ),
            (
                _GET_SERVICES,
                "<tds:GetServices><tds:IncludeCapability>false"
                "</tds:IncludeCapability></tds:GetServices>",
            ),
        ):
            try:
                element = await self._async_call(
                    f"{self._origin}{_DEVICE_PATH}", operation, body
                )
            except TapoKasaResponseError:
                continue
            if address := parse_events_address(element):
                self._events = _Endpoint(
                    address=address, url=rebase_address(self._origin, address)
                )
                return self._events
        raise TapoKasaUnsupportedError

    async def _async_call_subscription(
        self,
        operation: _Operation,
        body: str,
        *,
        timeout: float | None = None,
        kept: bool = False,
    ) -> Element:
        """Send an operation to the subscription and return its answer element.

        Without a subscription, TapoKasaOnvifSubscriptionError is raised
        without any traffic; when the device no longer serves it, the
        subscription is forgotten unless another one replaced it meanwhile.
        A fault or an error status of an operation the subscription is kept
        through raises TapoKasaResponseError instead.
        """
        if (subscription := self._subscription) is None:
            raise TapoKasaOnvifSubscriptionError
        try:
            return await self._async_call(
                subscription, operation, body, subscription=not kept, timeout=timeout
            )
        except TapoKasaOnvifSubscriptionError:
            if self._subscription is subscription:
                self._subscription = self._expires = None
            raise

    async def _async_call(
        self,
        target: str | _Endpoint,
        operation: _Operation,
        body: str,
        *,
        secure: bool = True,
        offset: timedelta | None = None,
        subscription: bool = False,
        timeout: float | None = None,
    ) -> Element:
        """Send an operation to an address or an announced service.

        A secure request carries a token dated by the device clock, read
        first when it is not known yet, unless an offset is given; empty
        credentials raise TapoKasaAuthError without any traffic. A request
        to an announced service carries the WS-Addressing headers the device
        routes it by. Failures of a request to a subscription are reported
        as such. A request to a pull point whose port refuses the connection
        is sent once more, with a new token, on the port of the client.
        """
        headers: list[str] = []
        if secure:
            if not self._has_credentials:
                raise TapoKasaAuthError(method=operation.name)
            if offset is None:
                offset = await self._async_offset()
            headers.append(
                username_token(
                    self._credentials,
                    nonce=self._nonce(),
                    created=self._clock() + offset,
                )
            )
        if isinstance(target, _Endpoint):
            headers.append(
                addressing_headers(
                    operation.action,
                    target.address,
                    message_id=f"urn:uuid:{uuid4()}",
                    parameters=target.parameters,
                )
            )
        try:
            response = await async_post(
                self._session,
                target.url if isinstance(target, _Endpoint) else target,
                data=build_envelope(body, *headers),
                headers={
                    hdrs.CONTENT_TYPE: f'{_CONTENT_TYPE}; action="{operation.action}"'
                },
                timeout=self._timeout if timeout is None else timeout,
            )
        except TapoKasaConnectionError as err:
            if not (
                isinstance(target, _Endpoint)
                and target.fallback is not None
                and _refused(err)
            ):
                raise
            fallback = replace(target, url=target.fallback, fallback=None)
            element = await self._async_call(
                fallback,
                operation,
                body,
                secure=secure,
                offset=offset,
                subscription=subscription,
                timeout=timeout,
            )
            self._settle(target, fallback)
            return element
        return parse_answer(
            response.status,
            response.body,
            operation=operation.name,
            subscription=subscription,
        )

    def _settle(self, target: _Endpoint, fallback: _Endpoint) -> None:
        """Keep the port of the client for the pull points, which answered there.

        The subscription the pull point belongs to moves onto that port, and
        so does every pull point created afterwards. The change is logged
        once.
        """
        if self._announced_ports:
            _LOGGER.debug(
                "ONVIF pull points refused on the ports the device announces, "
                "using port %s",
                self._port,
            )
            self._announced_ports = False
        if self._subscription is target:
            self._subscription = fallback
