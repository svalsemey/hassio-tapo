"""Fault plan of the Tapo / Kasa tests: record a clean run, then break each step.

A step is one HTTP exchange the client sends, whatever its transport: a login
step, a handshake or an encrypted request. FaultPlan counts them on the HTTP
mock of the test, and records what each one carried down to the methods the
simulated device received once the cipher was removed: every method, relays
and batches unwrapped, the methods at the top of the request, whether they
came as a batch and the children the request relays to. It also records the
form of each exchange, told by its address and its body: a login request
with or without credentials, a handshake of one of the transports, or a
request of a session in the securePassthrough envelope, as a signed KLAP
message, as a SPAKE2+ frame or in clear text. A clean run is recorded first;
a replay of the same scenario then arms one fault for one step.

A fault acts at one level of the exchange. At the HTTP level, the exchange
gets an exception or a reply of its own in place of the answer of the
device, which never sees the request, or which runs it first when the fault
stands for an answer lost or garbled on the way back. At the level of the
decoded request, the device answers an error code, or an answer of the fault,
in place of the whole answer, without running the request unless the fault
stands for a write applied despite the error; or it runs the request and its
answer is rewritten: one method of a batch, the shape of the batch, a page of
a list, the identity of the device or the envelope. Inside a relay, the hub
refuses to relay to the first child the request names, or that child answers
an error code without running its request. A fault of a lost session, of
refused credentials or of suspended logins also answers the login exchanges
of the forms it names, in the form of each: an error code for the requests
posted to the root of a camera or of a SPAKE2+ device, the discover request
among them for suspended logins, and for the key exchange and the login of
the AES transport, the key exchange aside for refused credentials since it
carries none, and a proof of another account for the first exchange of a
KLAP handshake.

Faults come in families, the families of the fault catalogue of the test
strategy. A family applies to the steps that carry what it breaks: an HTTP
fault to every step, or to the steps of the forms whose cipher it garbles, a
decoded fault to a step that carries a request of the device, a fault of a
lost session, of the credentials or of a lockout also to the login exchanges
of the forms it answers, a fault of the batch to a batch, one that reorders the answers only
to a batch whose methods differ, a fault of paging to a page of a list of
children, a fault of the identity to the request of the identity, a fault
of a relay to a request that relays. pr_selection picks, for each class of
step a run recorded and each family, one fault of that family and one step
of that class it applies to, rotating over both so that the steps of a
class and the faults of a family come up in turn, and every step gets one
fault at least. The rotation of the faults starts from a seed of the run:
runs of as many consecutive seeds as a family has faults, each recording a
step the family applies to, start it at each of them, so that every fault
comes up across runs, not only across the classes of one run.
exhaustive_selection takes every fault at every step it applies to, and
fault_named finds a fault of the catalogue by its name.

A fault is armed for the step of an index, and is injected once. A sticky
fault, such as a list that never ends, keeps acting on every later step it
applies to until the recording of the run ends. A fault armed without an
index acts on every step it applies to from then on, which is how a test
breaks a device for good.

The HTTP mock hands its matching method to a client session when the session
is created, so the plan is created before anything of the test asks for a
session, and lives as long as the test: the device it watches is replaced
for each replay.
"""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from http import HTTPStatus
from itertools import cycle, islice
from json import dumps, loads
from typing import Any, Final, NamedTuple
from unittest.mock import patch

from aiohttp import (
    ClientConnectionError,
    ClientError,
    ClientPayloadError,
    ClientResponseError,
    RequestInfo,
    ServerDisconnectedError,
)
from custom_components.tapo_kasa.client import JsonObject, catalog, http, protocol
from custom_components.tapo_kasa.client.const import (
    CODE_CHILD_FAILED,
    CODE_CHILD_UNSUPPORTED,
    CODE_DEVICE_BLOCKED,
    CODE_DEVICE_TIMEOUT,
    CODE_JSON_DECODE_FAILED,
    CODE_PROTOCOL_FORMAT,
    CODE_REPEATED_REQUEST,
    CODE_SESSION_EXPIRED,
    CODE_SESSION_TIMEOUT,
    CODE_UNKNOWN_METHOD,
    CODE_UNSPECIFIC,
)
from custom_components.tapo_kasa.client.crypto import aes_cbc_encrypt
from custom_components.tapo_kasa.client.models import as_object
from multidict import CIMultiDict, CIMultiDictProxy
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from .fake_device import (
    BAD_REQUEST,
    BATCH,
    CHILD_LIST,
    COMPONENT_LIST,
    READS,
    RELAYS,
    FakeDevice,
)

# Methods by which a device of either dialect describes itself, relays to a
# child, lists its children and their components, and reads a trigger log.
IDENTITY_METHODS: Final = frozenset({"getDeviceInfo", "get_device_info"})
RELAY_METHODS: Final = frozenset(relay for relay, *_ in RELAYS.values())
CHILD_LIST_METHODS: Final = frozenset(CHILD_LIST.values())
COMPONENT_METHODS: Final = frozenset(COMPONENT_LIST.values())
TRIGGER_LOG_METHODS: Final = frozenset({"get_trigger_logs", "getTriggerLogs"})

# Start of the name of the methods of either dialect that only read, and the
# native verb of the camera dialect that reads.
READ_PREFIXES: Final = ("get", "Get")

# Reads of the SMART dialect whose name tells no read: the negotiation of
# the components.
NAMED_READS: Final = frozenset({catalog.SMART_COMPONENTS.method})

# Page some firmware answers instead of a message it can build, which no
# transport decodes.
GARBLED_BODY: Final = b"<html><body><center>200 OK</center></body></html>"

# Answer of a device that grants what was asked and holds nothing, which the
# bodies beyond the limits of the client wrap: one larger than the largest
# answer the client reads, by trailing blanks, one nesting arrays one level
# deeper than the client walks, and one nesting them deeper than the JSON
# decoder of the platform goes.
_SUCCESS: Final = b'{"error_code":0,"result":{}}'
OVERSIZE_BODY: Final = _SUCCESS + b" " * http._MAX_BODY
DEEP_BODY: Final = (
    b'{"error_code":0,"result":{"nested":'
    + b"[" * http._MAX_DEPTH
    + b"]" * http._MAX_DEPTH
    + b"}}"
)
RECURSION_DEPTH: Final = 100_000
RECURSION_BODY: Final = b"[" * RECURSION_DEPTH + b"]" * RECURSION_DEPTH

# Bytes of a block of AES-128-CBC, by which the padding of the envelope is
# counted, and the answer of a device sealed in such an envelope under an
# all-zero key and vector, which no session holds.
CIPHER_BLOCK: Final = 16
FOREIGN_CIPHERTEXT: Final = aes_cbc_encrypt(
    bytes(CIPHER_BLOCK), bytes(CIPHER_BLOCK), _SUCCESS
)

# Answer to the first exchange of a KLAP handshake: a seed of the device and
# a proof that no account of any login version gives for it, which is how a
# device bound to another account answers.
KLAP_FOREIGN_PROOF: Final = bytes(range(48))

# Codes of refused credentials the login of the AES transport answers: that
# login takes the code of unknown credentials for a session to open again,
# its handshake having just gone through, and knows nothing of the codes by
# which a camera refuses a user name.
AES_REFUSALS: Final = frozenset({-1501, 1111, 1100, -1005, -40412, -2203})

# Member of the answer of a device that holds its error code, of the result
# of a batch that holds the answers of its methods, and of a page of a list
# that tells where the page starts and how long the whole list is.
ERROR_CODE: Final = "error_code"
RESPONSES: Final = "responses"
START_INDEX: Final = "start_index"
SUM: Final = "sum"

# Seconds of suspended logins a lockout fault announces: short enough for a
# replay to see the device accept logins again.
LOCKOUT_SECONDS: Final = 30

# Elements a page of a list announces beyond those it serves, so that the
# client keeps asking for pages that never come.
SUM_EXCESS: Final = 50

# Synthetic identity a device announces for one exchange when its identity
# drifts, in the forms of either dialect.
DRIFTED_MAC: Final = "02-00-00-00-FF-FE"
DRIFTED_MODEL: Final = "H999"
DRIFTED_ID: Final = "FFEEDDCCBBAA99887766554433221100FFEEDDCC"


# Entries a page of a list that never ends serves, a number small enough
# that the client reads as many pages as it reads at most before it holds
# more devices than a hub pairs, and the start of the identifier of the
# devices such a page makes up past the end of the list.
ENDLESS_PAGE: Final = 5
ENDLESS_PREFIX: Final = "E0D1E55"

# Pages of one list the client reads at most.
PAGE_LIMIT: Final = protocol._MAX_PAGES


def is_read(method: str) -> bool:
    """Tell whether a method of either dialect only reads."""
    return method in READS | NAMED_READS or method.startswith(READ_PREFIXES)


class Form(StrEnum):
    """What an exchange carries, told by its address and its body."""

    # A login request posted to the root of a device that carries
    # credentials: the login of a camera or a step of the SPAKE2+ login.
    LOGIN = "login"
    # The discover request posted to the root, which carries none.
    DISCOVER = "discover"
    # The key exchange of the AES transport, and its login.
    AES_HANDSHAKE = "aes_handshake"
    AES_LOGIN = "aes_login"
    # The two exchanges of a KLAP handshake.
    KLAP_HANDSHAKE = "klap_handshake"
    KLAP_CONFIRM = "klap_confirm"
    # A request of a session: in the securePassthrough envelope, as a signed
    # KLAP message, as a SPAKE2+ frame or as JSON text in clear.
    ENVELOPE = "envelope"
    KLAP = "klap"
    TPAP = "tpap"
    CLEAR = "clear"
    # Anything else, such as an ONVIF exchange.
    OTHER = "other"


# Forms of the exchanges of a login that count towards a lockout of the
# device: every exchange of a login but the discover request.
LOGIN_FORMS: Final = frozenset(
    {
        Form.LOGIN,
        Form.AES_HANDSHAKE,
        Form.AES_LOGIN,
        Form.KLAP_HANDSHAKE,
        Form.KLAP_CONFIRM,
    }
)

# Forms of the requests posted to the root of a device, whose answers tell a
# lockout.
ROOT_FORMS: Final = frozenset({Form.LOGIN, Form.DISCOVER})

# Forms of the exchanges of a login answered in JSON, an error code included:
# every exchange of a login but those of a KLAP handshake, whose answers are
# binary.
JSON_LOGIN_FORMS: Final = LOGIN_FORMS - {Form.KLAP_HANDSHAKE, Form.KLAP_CONFIRM}

# Last segment of the path of the exchanges of a KLAP session and of a
# SPAKE2+ frame, whose bodies are binary.
_BINARY_FORMS: Final = {
    "handshake1": Form.KLAP_HANDSHAKE,
    "handshake2": Form.KLAP_CONFIRM,
    "request": Form.KLAP,
    "ds": Form.TPAP,
}


def exchange_form(url: URL, data: object) -> Form:
    """Return the form of an exchange from its address and the body it posts.

    The login of the AES transport travels in the envelope of its requests,
    to the same path, without the token a request of a session names.
    """
    request: object = None
    if isinstance(data, bytes | str):
        with suppress(ValueError):
            request = loads(data)
    match request:
        case {"method": "login", "params": {"sub_method": "discover"}}:
            return Form.DISCOVER
        case {"method": "login"}:
            return Form.LOGIN
        case {"method": "handshake"}:
            return Form.AES_HANDSHAKE
        case {"method": "securePassthrough"}:
            return (
                Form.AES_LOGIN
                if url.path == "/app" and "token" not in url.query
                else Form.ENVELOPE
            )
        case dict():
            return Form.CLEAR
    return _BINARY_FORMS.get(url.path.rpartition("/")[2], Form.OTHER)


class StepKind(StrEnum):
    """What a step of a recorded run carried."""

    LOGIN = "login"
    IDENTITY = "identity"
    RELAY = "relay"
    CHILD_LIST = "child_list"
    CHILD_COMPONENTS = "child_components"
    TRIGGER_LOG = "trigger_log"
    WRITE = "write"
    REFRESH = "refresh"


class Step(NamedTuple):
    """One exchange of a recorded run, counted from the start of the recording.

    methods holds every method the device received during the exchange,
    relays and batches unwrapped, top those at the top of the request, batch
    whether they came in a batch and children the identifiers of the
    children the request relays to. All are empty for a login step. form
    tells what the exchange carried.
    """

    index: int
    kind: StepKind
    path: str
    methods: tuple[str, ...] = ()
    top: tuple[str, ...] = ()
    batch: bool = False
    children: tuple[str, ...] = ()
    form: Form = Form.OTHER

    @property
    def name(self) -> str:
        """Return the name of the step: its index, kind and first method or path."""
        return f"step{self.index}({self.kind}:{self.methods[0] if self.methods else self.path})"

    @property
    def writes(self) -> frozenset[str]:
        """Return the methods of the step that can change something."""
        return frozenset(
            method
            for method in self.methods
            if method not in RELAY_METHODS and not is_read(method)
        )


class Level(StrEnum):
    """Where in an exchange a fault acts."""

    HTTP = "http"
    ANSWER = "answer"
    EDIT = "edit"
    RELAY = "relay"
    CHILD = "child"


class Family(StrEnum):
    """Family of faults of the catalogue of the test strategy."""

    TRANSPORT = "transport"
    LOST = "lost"
    STATUS = "status"
    BODY = "body"
    ENVELOPE = "envelope"
    SESSION = "session"
    REFUSAL = "refusal"
    APPLIED = "applied"
    CREDENTIAL = "credential"
    LOCKOUT = "lockout"
    UNKNOWN = "unknown"
    METHOD = "method"
    SHAPE = "shape"
    PAGING = "paging"
    IDENTITY = "identity"
    RELAY = "relay"
    CHILD = "child"


# Rewrite of the answer of a device to one request, given the request and the
# answer: the answer to send instead, or None when the request carries
# nothing the rewrite applies to.
type Edit = Callable[[JsonObject, JsonObject], JsonObject | None]


@dataclass(frozen=True, slots=True, kw_only=True)
class Fault:
    """What one step gets instead of the answer of the device.

    An HTTP fault raises the exception its factory makes for the address of
    the request, or answers the status and body given, or the answer of the
    device garbled; the device sees the request only when the fault is
    delivered, an answer lost or garbled after the device ran the request.
    An answer fault has the device answer the error code, or the answer
    given, without running the request unless the fault is delivered. An
    edit fault has the device run the request and rewrites its answer, with
    the code it answers one method with, if any. A relay fault has the hub
    refuse to relay to the first child of the request with the code, and a
    child fault has that child answer the code instead of running its
    request. A reordering fault only applies to a batch whose methods all
    differ: the answers of relays that share their method are told apart by
    their position alone, which the client can only check where an answer
    names the device it comes from. The tests of the request layer cover
    both cases.

    forms names the forms of exchange the fault breaks in their own form: an
    HTTP fault that names some breaks those alone, and an answer fault
    answers a login exchange of those forms itself, with its code or its
    answer, the device never seeing the request. A sticky fault keeps
    acting on every later step it applies to once injected.
    """

    family: Family
    name: str
    level: Level
    exception: Callable[[URL], BaseException] | None = None
    status: int = HTTPStatus.OK
    body: bytes = b""
    garble: Callable[[bytes], bytes] | None = None
    code: int | None = None
    answer: JsonObject | None = None
    edit: Edit | None = None
    forms: frozenset[Form] = frozenset()
    delivered: bool = False
    reordering: bool = False
    sticky: bool = False

    @property
    def decoded(self) -> bool:
        """Tell whether the fault acts on the decoded request of the device."""
        return self.level is not Level.HTTP

    @property
    def ran(self) -> bool:
        """Tell whether the device runs the request of the step despite the fault."""
        return self.delivered or self.level is Level.EDIT

    @property
    def refused(self) -> JsonObject:
        """Return the answer of an answer fault in place of the one of the device."""
        return {ERROR_CODE: self.code} if self.answer is None else self.answer


def _answers(
    request: JsonObject, answer: JsonObject
) -> Iterator[tuple[str, JsonObject]]:
    """Yield each method at the top of a request with the answer the device gave it.

    The answers of a batch are named by their method; the answer of a single
    method is the whole answer.
    """
    if request.get("method") != BATCH:
        yield str(request.get("method", "")), answer
        return
    for element in as_object(answer.get("result")).get(RESPONSES, ()):
        if isinstance(element, dict):
            yield str(element.get("method", "")), element


def _results(
    request: JsonObject, answer: JsonObject, methods: frozenset[str]
) -> Iterator[JsonObject]:
    """Yield the results the device answered for the methods of a set."""
    for method, element in _answers(request, answer):
        if method in methods and isinstance(result := element.get("result"), dict):
            yield result


def _batch_edit(
    rewrite: Callable[[list[Any]], list[Any]],
) -> Edit:
    """Return an edit that rewrites the list of the answers of a batch."""

    def edit(request: JsonObject, answer: JsonObject) -> JsonObject | None:
        """Rewrite the answers of a batch, None for a request that is no batch."""
        if request.get("method") != BATCH or not isinstance(
            responses := as_object(answer.get("result")).get(RESPONSES), list
        ):
            return None
        return answer | {"result": answer["result"] | {RESPONSES: rewrite(responses)}}

    return edit


def _first_method(code: int) -> Edit:
    """Return an edit that answers the first method of a batch with an error code."""
    return _batch_edit(
        lambda responses: (
            [
                {"method": responses[0].get("method"), ERROR_CODE: code},
                *responses[1:],
            ]
            if responses
            else responses
        )
    )


def _renamed(element: JsonObject) -> JsonObject:
    """Return the answer of a method under its name in another case."""
    return element | {"method": str(element.get("method", "")).swapcase()}


def _first_page(rewrite: Callable[[JsonObject], JsonObject]) -> Edit:
    """Return an edit that rewrites the first page of a list of children it answers."""

    def edit(request: JsonObject, answer: JsonObject) -> JsonObject | None:
        """Rewrite the first page of the answer, None when it answers none."""
        page = next(
            (
                result
                for result in _results(
                    request, answer, CHILD_LIST_METHODS | COMPONENT_METHODS
                )
                if START_INDEX in result
            ),
            None,
        )
        if page is None:
            return None
        rewritten = rewrite(dict(page))
        page.clear()
        page.update(rewritten)
        return answer

    return edit


def _listed(page: JsonObject) -> str:
    """Return the member of a page of a list that holds its elements."""
    return next((key for key, value in page.items() if isinstance(value, list)), "")


def _repeated(page: JsonObject) -> JsonObject:
    """Return a page whose first element comes twice."""
    items = page.get(key := _listed(page), [])
    return page | {key: items[:1] + items}


def _endless(page: JsonObject) -> JsonObject:
    """Return a page of a list that never ends.

    The page serves ENDLESS_PAGE entries, those of the device first and
    devices made up past the end of its list, each under an identifier of
    its own, and announces one entry more than it served so far.
    """
    start = page.get(START_INDEX, 0)
    items = list(page.get(key := _listed(page), []))[:ENDLESS_PAGE]
    return page | {
        key: [
            *items,
            *(
                {"device_id": f"{ENDLESS_PREFIX}{index:033X}"}
                for index in range(start + len(items), start + ENDLESS_PAGE)
            ),
        ],
        SUM: start + ENDLESS_PAGE + 1,
    }


def _plain(kind: Callable[[], BaseException]) -> Callable[[URL], BaseException]:
    """Return the factory of an exception whose text tells nothing of the request."""
    return lambda url: kind()


def _response_error(url: URL) -> ClientResponseError:
    """Return the error of the HTTP library whose text quotes the address of a request.

    The address of a request of a session names its token.
    """
    return ClientResponseError(
        RequestInfo(url, "POST", CIMultiDictProxy(CIMultiDict()), url),
        (),
        status=HTTPStatus.INTERNAL_SERVER_ERROR,
        message="Synthetic failure",
    )


def _flipped(data: bytes, position: int) -> bytes:
    """Return bytes with the high bit of the byte at a position flipped."""
    flipped = bytearray(data)
    if flipped:
        flipped[position] ^= 0x80
    return bytes(flipped)


def _sealed(rewrite: Callable[[bytes], bytes]) -> Callable[[bytes], bytes]:
    """Return a garble of the ciphertext the envelope of an answer carries.

    An envelope that carries none gets the rewrite of an empty one.
    """

    def garble(body: bytes) -> bytes:
        """Rewrite the ciphertext of the envelope of an answer."""
        answer = as_object(loads(body))
        result = as_object(answer.get("result"))
        ciphertext = b""
        with suppress(Base64Error, TypeError, ValueError):
            ciphertext = b64decode(result.get("response"), validate=True)
        return dumps(
            answer
            | {"result": result | {"response": b64encode(rewrite(ciphertext)).decode()}}
        ).encode()

    return garble


def _bad_padding(ciphertext: bytes) -> bytes:
    """Return AES-128-CBC ciphertext whose padding no longer holds.

    Flipping the high bit of the last byte of the block before the last one
    flips it in the last byte of the plain text, the length of the padding,
    which then exceeds a block. A ciphertext of one block is garbled whole.
    """
    return _flipped(
        ciphertext, -1 - CIPHER_BLOCK if len(ciphertext) > CIPHER_BLOCK else -1
    )


def _identity(rewrite: Callable[[JsonObject], None]) -> Edit:
    """Return an edit that rewrites the identity a device answers about itself."""

    def edit(request: JsonObject, answer: JsonObject) -> JsonObject | None:
        """Rewrite the identity in the answer, None when it holds none."""
        identity = next(
            (
                as_object(as_object(result.get("device_info")).get("basic_info"))
                or result
                for result in _results(request, answer, IDENTITY_METHODS)
            ),
            None,
        )
        if identity is None:
            return None
        rewrite(identity)
        return answer

    return edit


def _drift(members: dict[str, str]) -> Callable[[JsonObject], None]:
    """Return a rewrite of an identity that replaces the members it has."""

    def rewrite(identity: JsonObject) -> None:
        """Replace the members of an identity that it has."""
        identity.update(
            {key: value for key, value in members.items() if key in identity}
        )

    return rewrite


def _envelope(rewrite: Callable[[JsonObject], JsonObject]) -> Edit:
    """Return an edit that rewrites the envelope of the whole answer."""
    return lambda request, answer: rewrite(answer)


# Faults of each family of the catalogue.
FAULTS: Final = (
    # A connection refused, reset or broken, a time limit reached, an answer
    # the HTTP library refuses with an error that quotes the address of the
    # request, a request it cannot write and its other failures, before the
    # device saw the request.
    *(
        Fault(
            family=Family.TRANSPORT,
            name=name,
            level=Level.HTTP,
            exception=exception,
        )
        for name, exception in (
            ("refused", _plain(ClientConnectionError)),
            ("reset", _plain(ServerDisconnectedError)),
            ("timeout", _plain(TimeoutError)),
            ("os", _plain(OSError)),
            ("payload", _plain(ClientPayloadError)),
            ("response-error", _response_error),
            ("value", _plain(ValueError)),
            ("client", _plain(ClientError)),
        )
    ),
    # The same failures once the device ran the request: its answer is lost.
    Fault(
        family=Family.LOST,
        name="timeout-after",
        level=Level.HTTP,
        exception=_plain(TimeoutError),
        delivered=True,
    ),
    Fault(
        family=Family.LOST,
        name="reset-after",
        level=Level.HTTP,
        exception=_plain(ServerDisconnectedError),
        delivered=True,
    ),
    Fault(
        family=Family.LOST,
        name="garbled-after",
        level=Level.HTTP,
        body=GARBLED_BODY,
        delivered=True,
    ),
    # The ciphertext of the answer of the device garbled on the way back, in
    # each form of session: cut short, with a padding that no longer holds,
    # replaced by an answer sealed under another key, and with a signature
    # or an authentication tag that no longer matches.
    *(
        Fault(
            family=Family.LOST,
            name=name,
            level=Level.HTTP,
            garble=garble,
            forms=frozenset({form}),
            delivered=True,
        )
        for name, form, garble in (
            ("envelope-cut", Form.ENVELOPE, _sealed(lambda data: data[:-1])),
            ("envelope-padding", Form.ENVELOPE, _sealed(_bad_padding)),
            (
                "envelope-foreign",
                Form.ENVELOPE,
                _sealed(lambda data: FOREIGN_CIPHERTEXT),
            ),
            ("klap-cut", Form.KLAP, lambda data: data[:-1]),
            ("klap-signature", Form.KLAP, partial(_flipped, position=0)),
            ("tpap-cut", Form.TPAP, lambda data: data[:-1]),
            ("tpap-tag", Form.TPAP, partial(_flipped, position=-1)),
        )
    ),
    # Statuses a device or what stands in its place answers, without a body.
    *(
        Fault(
            family=Family.STATUS,
            name=f"status{status}",
            level=Level.HTTP,
            status=status,
        )
        for status in (403, 500, 401, 404, 503, 204, 301, 400, 408, 429, 502, 504)
    ),
    # Bodies no transport decodes, and bodies beyond the limits of the
    # client.
    *(
        Fault(family=Family.BODY, name=name, level=Level.HTTP, body=body)
        for name, body in (
            ("garbled", GARBLED_BODY),
            ("empty", b""),
            ("not-json", b"{"),
            ("array", b"[]"),
            ("null", b"null"),
            ("number", b"7"),
            ("string", b'"ok"'),
            ("oversize", OVERSIZE_BODY),
            ("deep", DEEP_BODY),
            ("recursion", RECURSION_BODY),
        )
    ),
    # An envelope without its code, with its code as text, without its
    # result, with a result that is no object, and with members of its own.
    Fault(
        family=Family.ENVELOPE,
        name="code-missing",
        level=Level.EDIT,
        edit=_envelope(
            lambda answer: {
                key: value for key, value in answer.items() if key != ERROR_CODE
            }
        ),
    ),
    Fault(
        family=Family.ENVELOPE,
        name="code-text",
        level=Level.EDIT,
        edit=_envelope(
            lambda answer: answer | {ERROR_CODE: str(answer.get(ERROR_CODE, 0))}
        ),
    ),
    Fault(
        family=Family.ENVELOPE,
        name="result-missing",
        level=Level.EDIT,
        edit=_envelope(lambda answer: {ERROR_CODE: 0}),
    ),
    Fault(
        family=Family.ENVELOPE,
        name="result-list",
        level=Level.EDIT,
        edit=_envelope(lambda answer: {ERROR_CODE: 0, "result": []}),
    ),
    Fault(
        family=Family.ENVELOPE,
        name="extra-members",
        level=Level.EDIT,
        edit=_envelope(lambda answer: answer | {"unexpected": {"value": 1}}),
    ),
    # Codes of a lost session, at a request or at a login exchange.
    *(
        Fault(
            family=Family.SESSION,
            name=f"code{code}",
            level=Level.ANSWER,
            code=code,
            forms=JSON_LOGIN_FORMS,
        )
        for code in (
            CODE_SESSION_TIMEOUT,
            CODE_SESSION_EXPIRED,
            -40413,
            -1,
            -40421,
            1112,
            1002,
            -2402,
        )
    ),
    # Codes of a request the device does not run: a method it lacks, a
    # format or parameters it refuses, a batch it does not take, a request
    # sent again too soon, a device or child that ran out of time, a busy
    # motor and a missing parameter.
    *(
        Fault(family=Family.REFUSAL, name=f"code{code}", level=Level.ANSWER, code=code)
        for code in (
            CODE_UNSPECIFIC,
            CODE_UNKNOWN_METHOD,
            -40210,
            -1008,
            -40106,
            CODE_JSON_DECODE_FAILED,
            CODE_REPEATED_REQUEST,
            CODE_DEVICE_TIMEOUT,
            -64303,
            -40211,
            CODE_CHILD_FAILED,
        )
    ),
    # Codes answered once the device ran the request all the same. A code of
    # a lost session is not one of them: the device answers it in place of
    # the request, which the client sends again on a new session.
    *(
        Fault(
            family=Family.APPLIED,
            name=f"code{code}-applied",
            level=Level.ANSWER,
            code=code,
            delivered=True,
        )
        for code in (CODE_UNSPECIFIC, CODE_JSON_DECODE_FAILED)
    ),
    # Codes of credentials the device refuses, at a request or at a login
    # exchange that carries credentials, and the proof of another account a
    # KLAP device gives.
    *(
        Fault(
            family=Family.CREDENTIAL,
            name=f"code{code}",
            level=Level.ANSWER,
            code=code,
            forms=frozenset(
                {Form.LOGIN, *((Form.AES_LOGIN,) if code in AES_REFUSALS else ())}
            ),
        )
        for code in (-1501, 1111, 1100, 1003, -1005, -40412, -40411, -60502, -2203)
    ),
    Fault(
        family=Family.CREDENTIAL,
        name="foreign-proof",
        level=Level.HTTP,
        body=KLAP_FOREIGN_PROOF,
        forms=frozenset({Form.KLAP_HANDSHAKE}),
    ),
    # Logins suspended, for a while the answer tells or for a while it does
    # not tell, at a request, at a request posted to the root of the device
    # or at a login exchange.
    Fault(
        family=Family.LOCKOUT,
        name="locked",
        level=Level.ANSWER,
        answer={
            ERROR_CODE: CODE_DEVICE_BLOCKED,
            "result": {"data": {"sec_left": LOCKOUT_SECONDS}},
        },
        forms=ROOT_FORMS | JSON_LOGIN_FORMS,
    ),
    Fault(
        family=Family.LOCKOUT,
        name="attempts",
        level=Level.ANSWER,
        code=-2101,
        forms=ROOT_FORMS | JSON_LOGIN_FORMS,
    ),
    # Codes no table of the client names.
    *(
        Fault(family=Family.UNKNOWN, name=f"code{code}", level=Level.ANSWER, code=code)
        for code in (-99999, 1, 2147483647, -2147483648)
    ),
    # One method of a batch refused, its session lost, its parameters or
    # format refused.
    *(
        Fault(
            family=Family.METHOD,
            name=f"first-code{code}",
            level=Level.EDIT,
            code=code,
            edit=_first_method(code),
        )
        for code in (
            CODE_UNKNOWN_METHOD,
            CODE_UNSPECIFIC,
            CODE_SESSION_TIMEOUT,
            -40210,
            -1008,
        )
    ),
    # A batch answered out of shape.
    Fault(
        family=Family.SHAPE,
        name="drop-one",
        level=Level.EDIT,
        edit=_batch_edit(lambda responses: responses[1:]),
    ),
    Fault(
        family=Family.SHAPE,
        name="drop-all",
        level=Level.EDIT,
        edit=_batch_edit(lambda responses: []),
    ),
    Fault(
        family=Family.SHAPE,
        name="unnamed",
        level=Level.EDIT,
        edit=_batch_edit(
            lambda responses: [
                {key: value for key, value in element.items() if key != "method"}
                for element in responses
            ]
        ),
    ),
    Fault(
        family=Family.SHAPE,
        name="reverse",
        level=Level.EDIT,
        edit=_batch_edit(lambda responses: responses[::-1]),
        reordering=True,
    ),
    Fault(
        family=Family.SHAPE,
        name="halt",
        level=Level.EDIT,
        edit=_batch_edit(lambda responses: responses[:1]),
    ),
    Fault(
        family=Family.SHAPE,
        name="duplicate",
        level=Level.EDIT,
        edit=_batch_edit(lambda responses: responses[:1] + responses),
    ),
    Fault(
        family=Family.SHAPE,
        name="unasked",
        level=Level.EDIT,
        edit=_batch_edit(
            lambda responses: [
                *responses,
                {"method": "get_unasked_info", "result": {}, ERROR_CODE: 0},
            ]
        ),
    ),
    Fault(
        family=Family.SHAPE,
        name="case",
        level=Level.EDIT,
        edit=_batch_edit(
            lambda responses: (
                [_renamed(responses[0]), *responses[1:]] if responses else responses
            )
        ),
    ),
    # A page of a list of children announcing more than it serves, fewer
    # than it serves, serving nothing, telling another start, without its
    # list, and repeating a child.
    Fault(
        family=Family.PAGING,
        name="sum-larger",
        level=Level.EDIT,
        edit=_first_page(lambda page: page | {SUM: page.get(SUM, 0) + SUM_EXCESS}),
    ),
    Fault(
        family=Family.PAGING,
        name="sum-smaller",
        level=Level.EDIT,
        edit=_first_page(lambda page: page | {SUM: max(page.get(SUM, 0) - 1, 0)}),
    ),
    Fault(
        family=Family.PAGING,
        name="empty-page",
        level=Level.EDIT,
        edit=_first_page(lambda page: page | {_listed(page): []}),
    ),
    Fault(
        family=Family.PAGING,
        name="index-wrong",
        level=Level.EDIT,
        edit=_first_page(
            lambda page: page | {START_INDEX: page.get(START_INDEX, 0) + 1}
        ),
    ),
    Fault(
        family=Family.PAGING,
        name="list-missing",
        level=Level.EDIT,
        edit=_first_page(
            lambda page: {
                key: value for key, value in page.items() if not isinstance(value, list)
            }
        ),
    ),
    Fault(
        family=Family.PAGING,
        name="repeated",
        level=Level.EDIT,
        edit=_first_page(_repeated),
    ),
    # Every page from one on announcing more than it serves, and serving
    # made-up devices past the end of the list, so that the client reads
    # until its limit of pages.
    Fault(
        family=Family.PAGING,
        name="sum-endless",
        level=Level.EDIT,
        edit=_first_page(_endless),
        sticky=True,
    ),
    # The identity of the device changing for one answer.
    Fault(
        family=Family.IDENTITY,
        name="mac",
        level=Level.EDIT,
        edit=_identity(_drift({"mac": DRIFTED_MAC})),
    ),
    Fault(
        family=Family.IDENTITY,
        name="model",
        level=Level.EDIT,
        edit=_identity(_drift({"model": DRIFTED_MODEL, "device_model": DRIFTED_MODEL})),
    ),
    Fault(
        family=Family.IDENTITY,
        name="device-id",
        level=Level.EDIT,
        edit=_identity(_drift({"device_id": DRIFTED_ID, "dev_id": DRIFTED_ID})),
    ),
    # A relay refused by the hub: a child of a model it does not relay to,
    # a child it does not know in either dialect, a format the hub refuses
    # with the positive code a camera hub also answers, a child that failed
    # and a child that ran out of time.
    *(
        Fault(
            family=Family.RELAY, name=f"relay-code{code}", level=Level.RELAY, code=code
        )
        for code in (
            CODE_CHILD_UNSUPPORTED,
            *BAD_REQUEST.values(),
            -CODE_PROTOCOL_FORMAT,
            CODE_CHILD_FAILED,
            CODE_DEVICE_TIMEOUT,
        )
    ),
    # A child answering a code its hub relays: its method refused or
    # lacking, its session lost, its format refused and a code no table
    # names.
    *(
        Fault(
            family=Family.CHILD, name=f"child-code{code}", level=Level.CHILD, code=code
        )
        for code in (
            CODE_UNSPECIFIC,
            CODE_UNKNOWN_METHOD,
            CODE_SESSION_TIMEOUT,
            -40210,
            1,
        )
    ),
)

# Faults of each family, in the order of the catalogue.
FAMILIES: Final = {
    family: tuple(fault for fault in FAULTS if fault.family is family)
    for family in Family
}


def fault_named(name: str) -> Fault:
    """Return the fault of the catalogue of a name."""
    return next(fault for fault in FAULTS if fault.name == name)


def applies(fault: Fault, step: Step) -> bool:
    """Tell whether a step carries what a fault breaks.

    A fault breaks the exchanges of the forms it names in their own form.
    An HTTP fault that names none breaks every exchange, and an answer fault
    every exchange that carries a request of the device.
    """
    if step.form in fault.forms:
        return True
    match fault.family:
        case Family.TRANSPORT | Family.LOST | Family.STATUS | Family.BODY:
            return not fault.forms
        case Family.METHOD | Family.SHAPE:
            return step.batch and not (
                fault.reordering and len(frozenset(step.top)) < len(step.top)
            )
        case Family.PAGING:
            return bool(frozenset(step.top) & (CHILD_LIST_METHODS | COMPONENT_METHODS))
        case Family.IDENTITY:
            return bool(frozenset(step.top) & IDENTITY_METHODS)
        case Family.RELAY | Family.CHILD:
            return bool(step.children)
    return fault.decoded and bool(step.methods)


def exhaustive_selection(steps: Sequence[Step]) -> list[tuple[Step, Fault]]:
    """Return every fault at every step it applies to."""
    return [(step, fault) for step in steps for fault in FAULTS if applies(fault, step)]


def pr_selection(steps: Sequence[Step], seed: int = 0) -> list[tuple[Step, Fault]]:
    """Return one fault of each family for each class of step, and one for each step.

    For each class of step and each family, the faults of the family come in
    turn, from the one the seed names on, counted modulo the size of the
    family, and the steps of the class the fault applies to take it in turn.
    A fault that applies to no step of the class gives its turn to the next
    one, and a family none of whose faults applies leaves its turn where it
    was. Runs of consecutive seeds thus start each family at consecutive
    faults, so that as many runs as a family has faults start it at each of
    them. A step no family fell on then gets the next fault of the transport
    family, which applies to every step.
    """
    chosen: list[tuple[Step, Fault]] = []
    turns = {
        family: islice(cycle(faults), seed % len(faults), None)
        for family, faults in FAMILIES.items()
    }
    for kind in dict.fromkeys(step.kind for step in steps):
        members = [step for step in steps if step.kind is kind]
        for ordinal, (family, faults) in enumerate(FAMILIES.items()):
            if (
                drawn := next(
                    (
                        (candidates, fault)
                        for fault in islice(turns[family], len(faults))
                        if (
                            candidates := [
                                step for step in members if applies(fault, step)
                            ]
                        )
                    ),
                    None,
                )
            ) is not None:
                candidates, fault = drawn
                chosen.append((candidates[ordinal % len(candidates)], fault))
    covered = {step.index for step, _ in chosen}
    chosen.extend(
        (step, next(turns[Family.TRANSPORT]))
        for step in steps
        if step.index not in covered
    )
    return chosen


def methods_of(request: object) -> Iterator[str]:
    """Yield the methods a decoded request runs, relays and batches unwrapped."""
    if isinstance(request, dict):
        if isinstance(method := request.get("method"), str) and method != BATCH:
            yield method
        for value in request.values():
            yield from methods_of(value)
    elif isinstance(request, list):
        for value in request:
            yield from methods_of(value)


def _top(request: JsonObject) -> list[JsonObject]:
    """Return the requests at the top of a decoded request, a batch unwrapped."""
    if request.get("method") != BATCH:
        return [request]
    return [
        element
        for element in as_object(request.get("params")).get("requests", ())
        if isinstance(element, dict)
    ]


def relayed(request: JsonObject) -> Iterator[str]:
    """Yield the identifiers of the children a decoded request relays to."""
    for element in _top(request):
        if element.get("method") in RELAY_METHODS:
            params = as_object(element.get("params"))
            if isinstance(
                device_id := as_object(params.get("childControl", params)).get(
                    "device_id"
                ),
                str,
            ):
                yield device_id


def step_kind(methods: tuple[str, ...]) -> StepKind:
    """Return the kind of a step from the methods it carried."""
    names = frozenset(methods)
    return next(
        (
            kind
            for kind, found in (
                (StepKind.LOGIN, not names),
                (StepKind.IDENTITY, names & IDENTITY_METHODS),
                (StepKind.CHILD_LIST, names & CHILD_LIST_METHODS),
                (StepKind.CHILD_COMPONENTS, names & COMPONENT_METHODS),
                (StepKind.TRIGGER_LOG, names & TRIGGER_LOG_METHODS),
                (
                    StepKind.WRITE,
                    any(not is_read(name) for name in names - RELAY_METHODS),
                ),
                (StepKind.RELAY, names & RELAY_METHODS),
            )
            if found
        ),
        StepKind.REFRESH,
    )


class _Exchange:
    """What the device received during one exchange."""

    def __init__(self) -> None:
        """Start with nothing received."""
        self.methods: list[str] = []
        self.top: list[str] = []
        self.batch = False
        self.children: list[str] = []

    def note(self, request: JsonObject) -> None:
        """Note a decoded request the device received."""
        self.methods.extend(methods_of(request))
        self.top.extend(str(element.get("method", "")) for element in _top(request))
        self.batch = self.batch or request.get("method") == BATCH
        self.children.extend(relayed(request))


class FaultPlan:
    """Counter and breaker of the steps of the runs of one test.

    record() collects the steps of a run; inject() arms one fault for the
    step of an index counted from the call, or for every step from then on,
    and fired tells at which step the armed fault was first injected. device
    names the simulated device whose decoded requests are watched, replaced
    for each replay.
    """

    def __init__(self, aioclient_mock: AiohttpClientMocker, device: FakeDevice) -> None:
        """Watch the exchanges of the HTTP mock and the requests of a device."""
        self._mock = aioclient_mock
        self._genuine = aioclient_mock.match_request
        self._count = 0
        self._exchange = _Exchange()
        self._steps: list[Step] | None = None
        # The armed fault, with the index of the step it is aimed at, or None
        # for every step from now on.
        self._armed: tuple[int | None, Fault] | None = None
        self._injected = False
        self.fired: Step | None = None
        self.device = device
        aioclient_mock.match_request = self._async_match

    @property
    def device(self) -> FakeDevice:
        """Return the simulated device whose decoded requests are watched."""
        return self._device

    @device.setter
    def device(self, device: FakeDevice) -> None:
        """Watch the decoded requests of another simulated device."""
        self._device = device
        device.handle = partial(self._handle, device.handle)

    def _due(self, index: int) -> Fault | None:
        """Return the armed fault when the step of an index is its turn, None otherwise."""
        if (armed := self._armed) is None or armed[0] not in (None, index):
            return None
        return armed[1]

    def _handle(
        self, genuine: Callable[[JsonObject], JsonObject], request: JsonObject
    ) -> JsonObject:
        """Note the methods of a request, and break its answer when its turn comes."""
        self._exchange.note(request)
        if (fault := self._due(self._count - 1)) is None:
            return genuine(request)
        match fault.level:
            case Level.ANSWER:
                if fault.delivered:
                    genuine(request)
                self._take(fault)
                return fault.refused
            case Level.EDIT:
                assert fault.edit is not None
                if (edited := fault.edit(request, answer := genuine(request))) is None:
                    return answer
                self._take(fault)
                return edited
            case Level.RELAY | Level.CHILD:
                if (child := next(relayed(request), None)) is None:
                    return genuine(request)
                self._take(fault)
                return self._relay_fault(genuine, request, child, fault)
        return genuine(request)

    def _relay_fault(
        self,
        genuine: Callable[[JsonObject], JsonObject],
        request: JsonObject,
        child_id: str,
        fault: Fault,
    ) -> JsonObject:
        """Answer a request whose relay to a child is refused, or whose child fails.

        The hub refuses the relay, or the child answers the code of the
        fault without running its request, for this request only.
        """
        with (
            patch.dict(self._device.refusals, {child_id: fault.code})
            if fault.level is Level.RELAY
            else patch.object(
                self._device.children[child_id],
                "handle",
                return_value={ERROR_CODE: fault.code},
            )
        ):
            return genuine(request)

    def _take(self, fault: Fault) -> None:
        """Note that the armed fault was injected in the current exchange.

        A fault aimed at one step is spent, unless it is sticky: it then
        stays armed for every later step.
        """
        self._injected = True
        if (armed := self._armed) is not None and armed[0] is not None:
            self._armed = (None, fault) if fault.sticky else None

    @contextmanager
    def record(self) -> Iterator[list[Step]]:
        """Collect the steps of a run, counted from the start.

        A sticky fault stops acting when the recording ends.
        """
        self._count, self._steps = 0, []
        try:
            yield self._steps
        finally:
            self._steps = None
            if self._armed is not None and self._armed[1].sticky:
                self._armed = None

    def inject(self, index: int | None, fault: Fault) -> None:
        """Arm a fault for the step of an index, counted from now on.

        Without an index, the fault breaks every step it applies to from now
        on. A fault aimed at a step that carries nothing it breaks is never
        injected, and fired stays None.
        """
        self._count, self._armed, self.fired = 0, (index, fault), None

    def _note(self, method: str, url: URL, kwargs: dict[str, Any]) -> None:
        """Note an exchange the device never sees in the calls of the HTTP mock."""
        self._mock.mock_calls.append(
            (method, url, kwargs.get("data"), kwargs.get("headers"))
        )

    async def _async_break(
        self, fault: Fault, form: Form, method: str, url: URL, kwargs: dict[str, Any]
    ) -> AiohttpClientMockResponse | None:
        """Return what an exchange gets from a fault, None for the answer of the device.

        A fault of the decoded level answers here a login exchange of a form
        it names, which never reaches the device; any other exchange is left
        to the device, which the fault breaks once the request is decoded. An
        HTTP fault breaks the exchanges of the forms it names, or every
        exchange when it names none.
        """
        if fault.decoded:
            if form not in fault.forms:
                return None
            self._take(fault)
            self._note(method, url, kwargs)
            return AiohttpClientMockResponse(
                method, url, response=dumps(fault.refused).encode()
            )
        if fault.forms and form not in fault.forms:
            return None
        self._take(fault)
        answer: AiohttpClientMockResponse | None = None
        if fault.delivered:
            answer = await self._genuine(method, url, **kwargs)
        else:
            self._note(method, url, kwargs)
        if fault.exception is not None:
            raise fault.exception(url)
        if fault.garble is not None:
            assert answer is not None
            return AiohttpClientMockResponse(
                method,
                url,
                status=answer.status,
                response=fault.garble(answer.response),
                headers=answer.headers,
            )
        return AiohttpClientMockResponse(
            method, url, status=fault.status, response=fault.body
        )

    async def _async_match(self, method: str, url: Any, **kwargs: Any) -> Any:
        """Answer one exchange, with the armed fault when its turn comes."""
        index, self._count, self._exchange = self._count, self._count + 1, _Exchange()
        target, armed, self._injected = URL(url), self._armed, False
        form, fault = exchange_form(target, kwargs.get("data")), self._due(index)
        try:
            if (
                fault is not None
                and (
                    reply := await self._async_break(
                        fault, form, method, target, kwargs
                    )
                )
                is not None
            ):
                return reply
            return await self._genuine(method, url, **kwargs)
        finally:
            exchange = self._exchange
            step = Step(
                index,
                step_kind(methods := tuple(exchange.methods)),
                target.path,
                methods,
                tuple(exchange.top),
                exchange.batch,
                tuple(dict.fromkeys(exchange.children)),
                form,
            )
            if self._steps is not None:
                self._steps.append(step)
            if armed is not None and self._armed is armed and armed[0] == index:
                self._armed = None
            if fault is not None and self._injected and self.fired is None:
                self.fired = step
