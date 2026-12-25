"""Device side of ONVIF for the tests of the Tapo / Kasa client.

OnvifWire registers a camera on the HTTP mock: every POST to its host and
port is parsed as a SOAP envelope and answered the way the device services
of a Tapo camera answer. The WS-Security password digest is computed here a
second time, apart from the client, and checked against the account and the
clock of the device: a token whose creation time is more than a few seconds
away from the device clock, whose nonce was already used, or whose digest
does not match is refused with a NotAuthorized fault. A request to a service
the device announced must name it in its WS-Addressing headers.

The device keeps a clock of its own (now), which the time requests read and
set, and any number of pull-point subscriptions with their termination
times, each served up to its termination time included. Each pull point
gets a port of its own, from 1024 upward, and the path /event-<port>_<port>,
the way the cameras announce them; the pull point is served on that port
and on the port of the device as well. It writes its addresses with another
host than the one it is reached at, as cameras behind a translated address
do, so that the tests see the client keep its own host. Notification
messages queued in messages are served by the pulls, as many as each pull
allows, and the messages of resend are queued at each synchronization
point, as the current states the device sends again.

What can be changed: the account, the clock and its daylight saving flag,
whether GetCapabilities and GetServices are answered (capabilities,
services), whether the clock reading needs a token (secure_clock), how long
a relative termination time is honoured (granted, to imitate firmware that
mishandles relative times), the reference parameters attached to a
subscription (parameters), the port of the next pull point (pull_port, None
to announce the pull points on the port of the device, with the path
/event-<number>_<port>), whether the port of the device serves the pull
points (shared_port), the ports that refuse the connection (refused), and
expire() drops every subscription.

fail() queues faults for the next calls of one operation, one per call:

- an integer is answered as the HTTP status, with an empty body;
- bytes are answered as the body, with a success status;
- a tuple of a status and bytes is answered as they are;
- an exception is raised in place of the answer.

hold() makes the next call of an operation wait until the returned event is
set, so that a test can act while the request is pending; waiting names the
operations held at the moment. calls logs every call with what the client
sent.
"""

import asyncio
from base64 import b64decode, b64encode
from collections import defaultdict, deque
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
import hashlib
from http import HTTPStatus
import re
from typing import Final, NamedTuple
from xml.etree.ElementTree import Element

from aiohttp import ClientConnectorError
from aiohttp.client_reqrep import ConnectionKey
from custom_components.tapo_kasa.client import ONVIF_PORT
from defusedxml.ElementTree import fromstring
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

# Address the camera is reached at, and the one it writes in the addresses it
# announces.
HOST: Final = "192.0.2.40"
ANNOUNCED_HOST: Final = "192.0.2.99"

# Camera account of the simulated device, never the one of a real person. The
# password holds a character that an RTSP address must encode.
USERNAME: Final = "camera-viewer"
PASSWORD: Final = "synthetic@camera-password"

# Initial clock of the device.
DEVICE_TIME: Final = datetime(2026, 12, 20, 12, 34, 56, tzinfo=UTC)

# Paths of the device and event services.
DEVICE_PATH: Final = "/onvif/device_service"
EVENTS_PATH: Final = "/onvif/service"

# Port of the first pull point, each new one taking the next.
PULL_PORT: Final = 1024

# Largest difference in seconds between the creation time of a token and the
# device clock that the device accepts.
TOLERANCE: Final = 5

# Namespaces the device writes and reads.
SOAP: Final = "http://www.w3.org/2003/05/soap-envelope"
WSA: Final = "http://www.w3.org/2005/08/addressing"
TDS: Final = "http://www.onvif.org/ver10/device/wsdl"
TEV: Final = "http://www.onvif.org/ver10/events/wsdl"
TT: Final = "http://www.onvif.org/ver10/schema"
WSNT: Final = "http://docs.oasis-open.org/wsn/b-2"
TNS1: Final = "http://www.onvif.org/ver10/topics"
PASSWORD_DIGEST: Final = (
    "http://docs.oasis-open.org/wss/2004/01/"
    "oasis-200401-wss-username-token-profile-1.0#PasswordDigest"
)

# SOAP action expected with each operation.
ACTIONS: Final = {
    "GetSystemDateAndTime": f"{TDS}/GetSystemDateAndTime",
    "SetSystemDateAndTime": f"{TDS}/SetSystemDateAndTime",
    "GetCapabilities": f"{TDS}/GetCapabilities",
    "GetServices": f"{TDS}/GetServices",
    "CreatePullPointSubscription": (
        f"{TEV}/EventPortType/CreatePullPointSubscriptionRequest"
    ),
    "SetSynchronizationPoint": (
        f"{TEV}/PullPointSubscription/SetSynchronizationPointRequest"
    ),
    "PullMessages": f"{TEV}/PullPointSubscription/PullMessagesRequest",
    "Renew": "http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/RenewRequest",
    "Unsubscribe": (
        "http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/UnsubscribeRequest"
    ),
}

# Operations on a subscription, which echo its reference parameters.
SUBSCRIPTION_OPERATIONS: Final = frozenset(
    {"SetSynchronizationPoint", "PullMessages", "Renew", "Unsubscribe"}
)

# Operations on a service the device announced, which need the WS-Addressing
# headers.
ADDRESSED_OPERATIONS: Final = SUBSCRIPTION_OPERATIONS | {"CreatePullPointSubscription"}

# Relative duration in whole seconds, the only form the device reads.
_DURATION: Final = re.compile(r"^PT(\d+)S$")

# What happens to one call of an operation instead of its normal handling.
type OnvifFault = int | bytes | tuple[int, bytes] | Exception


class OnvifCall(NamedTuple):
    """One call the device received, with the status it answered.

    The operation is the local name of the body element, the port is the one
    the call was posted to, the token holds the UsernameToken children by
    local name (empty without a token) and the addressing headers are the
    WS-Addressing ones by local name. The status is 0 when an exception
    replaced the answer.
    """

    operation: str
    path: str
    port: int
    content_type: str | None
    token: dict[str, str]
    addressing: dict[str, str]
    headers: list[Element]
    body: Element
    status: int


def _local(tag: str) -> str:
    """Return the local name of a tag."""
    return tag.rpartition("}")[2]


def _elements(element: Element | None) -> list[Element]:
    """Return the children of an element, none for a missing one."""
    return [] if element is None else list(element)


def _child(element: Element | None, name: str) -> Element | None:
    """Return the first child of an element with a local name."""
    return next(
        (child for child in _elements(element) if _local(child.tag) == name), None
    )


def _text(element: Element | None, *path: str) -> str:
    """Return the text down a path of local names, empty when absent."""
    for name in path:
        element = _child(element, name)
    return "" if element is None else (element.text or "").strip()


def zulu(value: datetime) -> str:
    """Return a time in UTC with a Z suffix."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def envelope(body: str, header: str = "") -> bytes:
    """Return a SOAP 1.2 envelope as the device writes it."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<SOAP-ENV:Envelope xmlns:SOAP-ENV="{SOAP}" xmlns:wsa5="{WSA}"'
        f' xmlns:tds="{TDS}" xmlns:tev="{TEV}" xmlns:tt="{TT}"'
        f' xmlns:wsnt="{WSNT}" xmlns:tns1="{TNS1}">'
        f"{f'<SOAP-ENV:Header>{header}</SOAP-ENV:Header>' if header else ''}"
        f"<SOAP-ENV:Body>{body}</SOAP-ENV:Body></SOAP-ENV:Envelope>"
    ).encode()


def fault(code: str, subcode: str, reason: str) -> bytes:
    """Return a SOAP 1.2 fault as the device writes it."""
    return envelope(
        "<SOAP-ENV:Fault>"
        f"<SOAP-ENV:Code><SOAP-ENV:Value>{code}</SOAP-ENV:Value>"
        f"<SOAP-ENV:Subcode><SOAP-ENV:Value>{subcode}</SOAP-ENV:Value>"
        "</SOAP-ENV:Subcode></SOAP-ENV:Code>"
        f'<SOAP-ENV:Reason><SOAP-ENV:Text xml:lang="en">{reason}</SOAP-ENV:Text>'
        "</SOAP-ENV:Reason></SOAP-ENV:Fault>"
    )


# Faults of the device: refused token, unsupported action, unknown
# subscription and malformed request.
NOT_AUTHORIZED: Final = fault(
    "SOAP-ENV:Sender", "ter:NotAuthorized", "Sender not Authorized"
)
NOT_SUPPORTED: Final = fault(
    "SOAP-ENV:Receiver", "ter:ActionNotSupported", "Optional Action Not Implemented"
)
UNKNOWN_SUBSCRIPTION: Final = fault(
    "SOAP-ENV:Sender", "wsrf-rw:ResourceUnknownFault", "Subscription not found"
)
INVALID: Final = fault("SOAP-ENV:Sender", "ter:InvalidArgVal", "Invalid argument")


def notification(
    topic: str,
    data: Mapping[str, str] | None = None,
    *,
    operation: str | None = "Changed",
    time: str | None = "2026-12-20T12:35:00Z",
    source: Mapping[str, str] | None = None,
) -> str:
    """Return a notification message as a Tapo camera writes it."""
    items = "".join(
        f'<tt:SimpleItem Name="{name}" Value="{value}"/>'
        for name, value in (data or {}).items()
    )
    sources = "".join(
        f'<tt:SimpleItem Name="{name}" Value="{value}"/>'
        for name, value in (source or {}).items()
    )
    attributes = "".join(
        (
            f' UtcTime="{time}"' if time is not None else "",
            f' PropertyOperation="{operation}"' if operation is not None else "",
        )
    )
    return (
        "<wsnt:NotificationMessage>"
        '<wsnt:Topic Dialect="http://www.onvif.org/ver10/tev/topicExpression/'
        f'ConcreteSet">{topic}</wsnt:Topic>'
        f"<wsnt:Message><tt:Message{attributes}>"
        f"<tt:Source>{sources}</tt:Source>"
        f"{f'<tt:Data>{items}</tt:Data>' if data is not None else ''}"
        "</tt:Message></wsnt:Message></wsnt:NotificationMessage>"
    )


class OnvifWire:
    """Camera answering ONVIF on the HTTP mock."""

    def __init__(
        self,
        mock: AiohttpClientMocker,
        *,
        host: str = HOST,
        port: int = ONVIF_PORT,
        username: str = USERNAME,
        password: str = PASSWORD,
        now: datetime = DEVICE_TIME,
    ) -> None:
        """Register a camera with its account and its clock."""
        self.username = username
        self.password = password
        self.now = now
        self.daylight_savings = False
        self.capabilities = True
        self.services = True
        self.secure_clock = False
        self.granted: int | None = None
        self.parameters = ""
        self.pull_port: int | None = PULL_PORT
        self.shared_port = True
        self.refused: set[int] = set()
        self.messages: deque[str] = deque()
        self.resend: list[str] = []
        self.subscriptions: dict[str, datetime] = {}
        self.calls: list[OnvifCall] = []
        self.waiting: set[str] = set()
        self.port = port
        self.announced = f"http://{ANNOUNCED_HOST}:{port}"
        # Announced address of each service by path, and port of each pull
        # point by path.
        self.addresses = {EVENTS_PATH: f"{self.announced}{EVENTS_PATH}"}
        self._ports: dict[str, int] = {}
        self._mock = mock
        self._host = host
        self._nonces: set[str] = set()
        self._serial = 0
        self._faults: defaultdict[str, deque[OnvifFault]] = defaultdict(deque)
        self._holds: dict[str, asyncio.Event] = {}
        authority = f"[{host}]" if ":" in host else host
        self.origin = f"http://{authority}:{port}"
        # The port of the device and those of the pull points, which no other
        # service of the simulated devices uses.
        mock.post(
            re.compile(rf"^{re.escape(f'http://{authority}:')}(?:{port}|1\d{{3}})/"),
            side_effect=self._handle,
        )

    def fail(self, operation: str, *faults: OnvifFault) -> None:
        """Queue faults for the next calls of an operation, one per call."""
        self._faults[operation].extend(faults)

    def hold(self, operation: str) -> asyncio.Event:
        """Make the next call of an operation wait for the event returned."""
        self._holds[operation] = asyncio.Event()
        return self._holds[operation]

    def expire(self) -> None:
        """Drop every subscription, as after a restart of the device."""
        self.subscriptions.clear()

    def operations(self) -> list[str]:
        """Return the operations received, in order."""
        return [call.operation for call in self.calls]

    def digest(self, nonce: bytes, created: str) -> str:
        """Return the password digest the device expects for a token."""
        return b64encode(
            hashlib.sha1(
                nonce + created.encode() + self.password.encode(),
                usedforsecurity=False,
            ).digest()
        ).decode()

    async def _handle(
        self, method: str, url: URL, data: bytes | None
    ) -> AiohttpClientMockResponse:
        """Answer one call and log it.

        The headers of the call are read before anything is awaited: the last
        call the HTTP mock recorded may belong to another request afterwards.
        """
        content_type = (self._mock.mock_calls[-1][3] or {}).get("Content-Type")
        await asyncio.sleep(0)
        root = fromstring(data or b"", forbid_dtd=True)
        headers = _elements(_child(root, "Header"))
        body = _elements(_child(root, "Body"))[0]
        operation = _local(body.tag)
        port = url.port or 0
        if port in self.refused:
            self.calls.append(
                OnvifCall(
                    operation, url.path_qs, port, content_type, {}, {}, [], body, 0
                )
            )
            raise ClientConnectorError(
                ConnectionKey(self._host, port, False, True, None, None, None, None),
                ConnectionRefusedError(111, "Connection refused"),
            )
        if (event := self._holds.pop(operation, None)) is not None:
            self.waiting.add(operation)
            await event.wait()
            self.waiting.discard(operation)
        token = {
            _local(item.tag): (item.text or "").strip()
            for block in headers
            if _local(block.tag) == "Security"
            for item in _elements(_child(block, "UsernameToken"))
        }
        addressing = {
            _local(block.tag): (block.text or "").strip()
            for block in headers
            if block.tag.startswith(f"{{{WSA}}}")
        }
        call = partial(
            OnvifCall,
            operation,
            url.path_qs,
            port,
            content_type,
            token,
            addressing,
            headers,
            body,
        )
        planned = self._faults[operation].popleft() if self._faults[operation] else None
        if isinstance(planned, Exception):
            self.calls.append(call(0))
            raise planned
        if isinstance(planned, int):
            status, answer = planned, b""
        elif isinstance(planned, bytes):
            status, answer = HTTPStatus.OK, planned
        elif isinstance(planned, tuple):
            status, answer = planned
        else:
            status, answer = self._answer(call(0))
        self.calls.append(call(status))
        return AiohttpClientMockResponse(method, url, status=status, response=answer)

    def _answer(self, call: OnvifCall) -> tuple[int, bytes]:
        """Return the status and body the device answers to a call."""
        operation, path, port, content_type, token, _, _, body, _ = call
        if content_type != (
            f'application/soap+xml; charset=utf-8; action="{ACTIONS.get(operation)}"'
        ):
            return HTTPStatus.BAD_REQUEST, INVALID
        if (operation != "GetSystemDateAndTime" or self.secure_clock) and (
            not self._authorized(token)
        ):
            return HTTPStatus.BAD_REQUEST, NOT_AUTHORIZED
        if operation in ADDRESSED_OPERATIONS and not self._addressed(call):
            return HTTPStatus.BAD_REQUEST, INVALID
        if operation in SUBSCRIPTION_OPERATIONS:
            return self._subscription(call)
        if port != self.port:
            return HTTPStatus.NOT_FOUND, b""
        match operation, path:
            case "GetSystemDateAndTime", "/onvif/device_service":
                return HTTPStatus.OK, self._clock()
            case "SetSystemDateAndTime", "/onvif/device_service":
                return self._set_clock(body)
            case "GetCapabilities", "/onvif/device_service" if self.capabilities:
                return HTTPStatus.OK, envelope(
                    "<tds:GetCapabilitiesResponse><tds:Capabilities>"
                    f"<tt:Device><tt:XAddr>{self.announced}{DEVICE_PATH}</tt:XAddr>"
                    "</tt:Device>"
                    f"<tt:Events><tt:XAddr>{self.announced}{EVENTS_PATH}</tt:XAddr>"
                    "<tt:WSSubscriptionPolicySupport>true"
                    "</tt:WSSubscriptionPolicySupport>"
                    "<tt:WSPullPointSupport>true</tt:WSPullPointSupport>"
                    "</tt:Events></tds:Capabilities></tds:GetCapabilitiesResponse>"
                )
            case "GetServices", "/onvif/device_service" if self.services:
                return HTTPStatus.OK, envelope(
                    "<tds:GetServicesResponse>"
                    f"<tds:Service><tds:Namespace>{TDS}</tds:Namespace>"
                    f"<tds:XAddr>{self.announced}{DEVICE_PATH}</tds:XAddr></tds:Service>"
                    f"<tds:Service><tds:Namespace>{TEV}</tds:Namespace>"
                    f"<tds:XAddr>{self.announced}{EVENTS_PATH}</tds:XAddr></tds:Service>"
                    "</tds:GetServicesResponse>"
                )
            case "CreatePullPointSubscription", "/onvif/service":
                return self._subscribe(body)
        return HTTPStatus.INTERNAL_SERVER_ERROR, NOT_SUPPORTED

    def _authorized(self, token: dict[str, str]) -> bool:
        """Tell whether a token names the account, is fresh and matches."""
        try:
            created = datetime.fromisoformat(token["Created"])
            nonce = token["Nonce"]
            accepted = (
                token["Username"] == self.username
                and abs((created - self.now).total_seconds()) <= TOLERANCE
                and nonce not in self._nonces
                and token["Password"] == self.digest(b64decode(nonce), token["Created"])
            )
        except KeyError, ValueError:
            return False
        self._nonces.add(nonce)
        return accepted

    def _clock(self) -> bytes:
        """Return the answer to a clock reading."""
        return envelope(
            "<tds:GetSystemDateAndTimeResponse><tds:SystemDateAndTime>"
            "<tt:DateTimeType>Manual</tt:DateTimeType>"
            f"<tt:DaylightSavings>{str(self.daylight_savings).lower()}"
            "</tt:DaylightSavings>"
            "<tt:TimeZone><tt:TZ>CET-1CEST,M3.5.0,M10.5.0/3</tt:TZ></tt:TimeZone>"
            "<tt:UTCDateTime>"
            f"<tt:Time><tt:Hour>{self.now.hour}</tt:Hour>"
            f"<tt:Minute>{self.now.minute}</tt:Minute>"
            f"<tt:Second>{self.now.second}</tt:Second></tt:Time>"
            f"<tt:Date><tt:Year>{self.now.year}</tt:Year>"
            f"<tt:Month>{self.now.month}</tt:Month>"
            f"<tt:Day>{self.now.day}</tt:Day></tt:Date>"
            "</tt:UTCDateTime></tds:SystemDateAndTime>"
            "</tds:GetSystemDateAndTimeResponse>"
        )

    def _set_clock(self, body: Element) -> tuple[int, bytes]:
        """Set the clock manually, refusing a time zone or another mode."""
        utc = _child(body, "UTCDateTime")
        if (
            _text(body, "DateTimeType") != "Manual"
            or _child(body, "TimeZone") is not None
            or utc is None
        ):
            return HTTPStatus.BAD_REQUEST, INVALID
        self.daylight_savings = _text(body, "DaylightSavings") == "true"
        self.now = datetime(
            *(
                int(_text(utc, part, name))
                for part, name in (
                    ("Date", "Year"),
                    ("Date", "Month"),
                    ("Date", "Day"),
                    ("Time", "Hour"),
                    ("Time", "Minute"),
                    ("Time", "Second"),
                )
            ),
            tzinfo=UTC,
        )
        return HTTPStatus.OK, envelope("<tds:SetSystemDateAndTimeResponse/>")

    def _termination(self, text: str) -> datetime:
        """Return the termination time a request asks, by the device clock.

        A relative time is honoured for the seconds granted when the device
        imitates firmware that mishandles relative times.
        """
        if match := _DURATION.match(text):
            return self.now + timedelta(
                seconds=int(match[1]) if self.granted is None else self.granted
            )
        return datetime.fromisoformat(text)

    def _times(self, path: str) -> str:
        """Return the current and termination times of a subscription."""
        return (
            f"<wsnt:CurrentTime>{zulu(self.now)}</wsnt:CurrentTime>"
            f"<wsnt:TerminationTime>{zulu(self.subscriptions[path])}"
            "</wsnt:TerminationTime>"
        )

    def _subscribe(self, body: Element) -> tuple[int, bytes]:
        """Create a pull point on a port of its own, and announce its address."""
        self._serial += 1
        if self.pull_port is None:
            port, path = self.port, f"/event-{self._serial}_{self.port}"
        else:
            port, path = self.pull_port, f"/event-{self.pull_port}_{self.pull_port}"
            self.pull_port += 1
        self._ports[path] = port
        address = self.addresses[path] = f"http://{ANNOUNCED_HOST}:{port}{path}"
        self.subscriptions[path] = self._termination(
            _text(body, "InitialTerminationTime")
        )
        parameters = (
            f"<wsa5:ReferenceParameters>{self.parameters}</wsa5:ReferenceParameters>"
            if self.parameters
            else ""
        )
        return HTTPStatus.OK, envelope(
            "<tev:CreatePullPointSubscriptionResponse><tev:SubscriptionReference>"
            f"<wsa5:Address>{address}</wsa5:Address>{parameters}"
            f"</tev:SubscriptionReference>{self._times(path)}"
            "</tev:CreatePullPointSubscriptionResponse>"
        )

    def _addressed(self, call: OnvifCall) -> bool:
        """Tell whether a call to an announced service carries its headers.

        The headers must name the action, a message id and the announced
        address of the service the request is posted to; a request to a
        subscription echoes its reference parameters as well.
        """
        operation, path, _, _, _, addressing, headers, _, _ = call
        return (
            addressing.get("Action") == ACTIONS[operation]
            and addressing.get("MessageID", "").startswith("urn:uuid:")
            and addressing.get("To") == self.addresses.get(path)
            and (
                operation not in SUBSCRIPTION_OPERATIONS
                or not self.parameters
                or any(
                    block.get(f"{{{WSA}}}IsReferenceParameter") == "true"
                    for block in headers
                )
            )
        )

    def _subscription(self, call: OnvifCall) -> tuple[int, bytes]:
        """Answer an operation on a subscription the device still serves.

        A pull point answers on its own port, and on the port of the device
        when that port serves the pull points.
        """
        operation, path, port, _, _, _, _, body, _ = call
        if port not in {self._ports.get(path), self.port if self.shared_port else None}:
            return HTTPStatus.NOT_FOUND, b""
        if (end := self.subscriptions.get(path)) is None or end < self.now:
            self.subscriptions.pop(path, None)
            return HTTPStatus.BAD_REQUEST, UNKNOWN_SUBSCRIPTION
        match operation:
            case "SetSynchronizationPoint":
                self.messages.extend(self.resend)
                return HTTPStatus.OK, envelope("<tev:SetSynchronizationPointResponse/>")
            case "PullMessages":
                if not _DURATION.match(_text(body, "Timeout")):
                    return HTTPStatus.BAD_REQUEST, INVALID
                served = [
                    self.messages.popleft()
                    for _ in range(
                        min(int(_text(body, "MessageLimit")), len(self.messages))
                    )
                ]
                return HTTPStatus.OK, envelope(
                    f"<tev:PullMessagesResponse>{self._times(path)}"
                    f"{''.join(served)}</tev:PullMessagesResponse>"
                )
            case "Renew":
                self.subscriptions[path] = self._termination(
                    _text(body, "TerminationTime")
                )
                return HTTPStatus.OK, envelope(
                    f"<wsnt:RenewResponse>{self._times(path)}</wsnt:RenewResponse>"
                )
        del self.subscriptions[path]
        return HTTPStatus.OK, envelope("<wsnt:UnsubscribeResponse/>")
