"""Device layer of the Tapo / Kasa client.

A device object stands for one camera, doorbell, hub or chime reached
directly, or for one device paired with a hub: a camera, or a sensor,
button, switch or radiator valve the hub pairs over its sub-GHz radio. A
device reached directly is built by async_connect, which opens the transport
the connection parameters call for and negotiates with the device in one
query: who it is, which components it has and how many lenses. The answers
decide which reads of the catalogue apply to the device. A hub then reads the
list of the devices paired with it, and builds one device object for each of
those the client drives.

A refresh reads what is due and returns a snapshot: the identity of the
device and the latest result of every read it answered. Reads come in two
classes. Those without an interval go at every refresh, in one query whose
identity read is required: its refusal, like any failure of the query as a
whole, fails the refresh. Those with an interval are only due once it has
passed since their last answer; they travel in a query of their own, after
every other request waiting for the connection, under a short time limit
on the connection of a hub, and are left for a later refresh while another
slow read holds the connection or waits for it. A failure of that query
only counts against its reads. A read that waits for the vendor cloud
before it answers, such as the offer of a new firmware, can outlast that
limit: it travels alone, after the other slow reads, so that it never makes
them fail. A caller can also name the reads it wants: a read nobody wants
is no longer sent once it answered, unless the device layer needs it
itself. A read asked for at once, by a user or by a caller that cannot wait
for its interval, goes ahead of the others and within the time limit of
writes, and its answer is kept as one of a refresh.

A refused read keeps its previous result in the snapshot and is held back
for a while that grows with each refusal in a row. After enough of them the
read is given up: its result leaves the snapshot, and it is only tried again
after an hour, then after twice as long at each new refusal, up to a day,
whether or not it is wanted when it never answered. A read with a second
form of its parameters goes in the other form after each refusal, and an
answer with nothing in it counts as a refusal of such a read: the read keeps
the form the device last answered. A new firmware version or a new list of
components starts every read over, from its first form, since either can
bring back what the device refused or left out of an answer: each read is
sent again until it answers once, wanted or not.

Results are tidied before they are stored. Older firmware decorates its
sections with members whose name starts with a dot, which carry no state, and
a multi-lens camera answers some sections once per lens under another name:
both are reduced to the shape a current single-lens camera answers, with the
settings of the first lens. The name, model, family and versions of a
device, which end up in the device registry, are cut to a bounded length.

The devices paired with a hub share the request layer of the hub, which
relays for them. The hub lists each of them with its state: whether it is
within reach, and for a sub-GHz device every reading it reports, which its
device object publishes under the entry read of the catalogue. A camera
paired with a hub reads its own state, through the hub, at every refresh,
in the class of slow reads but within the time limit of any read, since the
hub may have to wake the camera before it answers. Once it answered, a
refresh leaves that read for the next one while another slow read holds the
connection or waits for it, unless its caller needs the state at once, as
to tell which doorbell rang. A sub-GHz device only sends the few reads it
answers itself, on their intervals, and none at its first refresh. Those
reads still go while the hub lists the device out of reach, since the hub
may have its answers all the same, but wait while the hub does not answer
its own state poll. A query of them the hub leaves unanswered, by a lost
connection, an answer that cannot be used or a lost session, counts
against none of them: they keep their results and their holds, and go
again at the next refresh. Writes to a device the hub lists out of reach
are refused here, since the hub would only refuse them after a long wait.

The child list is read in pages at every refresh of a hub, and the list of
the components of its children whenever a listed child has components not
yet known or a new firmware. A child the list of components leaves out is
asked for again, at once when it is new and otherwise once a hold that grows
with each list that left it out has passed. Only a list read in full changes
which children the hub has: a new device is added, and a device missing from
such lists several times in a row, or once after it was unpaired here, with
no list holding it in between, is removed. A list that is not read in
full only updates the children it holds, so that a page the hub loses never
removes nor hides a device, and so does a list longer than any hub pairs,
whose devices are never adopted. An answer without the list itself is no
list read in full, even from a hub that has nothing to list, since hubs
answer that way with paired devices as well, whatever count of devices
their identity announces; a list present and empty is read in full. While
the list of components a listed child waits for comes without the list
itself, no child is added or removed either. An entry whose identifier is
not hexadecimal digits of a bounded length is left out of any list, since
the client could neither address nor register its device. A hub can also
search for devices in pairing mode, pair those it found, forget a paired
device and hand out the pages of the trigger logs of its children, each of
which gets its own time limit once the hub takes one relay per child.

A camera hub may also list cameras and doorbells apart from its child list,
as an H500 lists all of them. That list is read after the child list, as a
slow read of the hub, and adds and removes devices by the same rules, but
for an answer whose section of these cameras leaves the list out, which is
an empty list read in full, as a hub that lists none of them answers. A hub
that refuses its read as a request it does not know, the method or its
parameters, before it answered the list since the connection was made or
since its firmware or components last changed, does not have it: it is not
asked again until a new connection or such a change, and the cameras the
client knows of it go out of reach meanwhile, none being added. The
components of a device reached directly are read at the connection alone,
so that on one connection only a new firmware its identity reports starts
that read over. A code of a lost session at the top of the answer of the
batch that carries the read is no refusal: the read is sent again at once
on a new session, and only a read that keeps getting it fails, as a lost
session. Such a failure, and any other, a refusal from a hub that answered
the list since included, is asked again once the hold of a refused read
has passed; meanwhile the list is not read, which adds and removes nothing.
A camera listed apart sends nothing, since the hub relays nothing to it: it
is known by the entry the hub lists it with alone, which its device object
publishes under the read of such entries. A device the child list drives is
never one of them, and one of them that a complete child list adopts is
replaced at once by the device relayed to: until then it stays one of
them, within reach as long as its own list holds it. What these entries
hold, and which firmware lists them, are unconfirmed.

A chime has reads of its own. Its ringtone settings exist once per paired
doorbell and are read with one request per doorbell, each answer being filed
under the MAC address it belongs to; a doorbell the chime lists for the
first time gets its request in the same refresh. The doorbells are taken
from the pair list of the chime, each once and up to a bound, so that a
list a faulty chime lengthens multiplies neither the requests nor the
entities.
"""

from asyncio import sleep
from base64 import b64decode
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AsyncExitStack, suppress
from dataclasses import replace
from functools import partial, reduce
from itertools import islice
import logging
import re
from string import hexdigits
from time import monotonic
from typing import Any, Final

from aiohttp import ClientSession

from .catalog import (
    BATTERY_PERCENT,
    BATTERY_PERCENTAGE,
    CAMERA_QUERIES,
    CHILD_CATEGORIES,
    CHILD_COMPONENTS,
    CHILD_DEVICES,
    CHILD_ENTRY,
    CHILD_LIST_KEY,
    CHIME_ALARMS,
    CHIME_PAIRS,
    COMPONENTS,
    DEVICE_INFO,
    GENERAL_CAMERAS,
    GENERAL_ENTRY,
    GENERAL_LIST_PATH,
    INTERNAL_QUERIES,
    LENS_KEY,
    LENS_QUERIES,
    LENS_SUFFIX,
    LENSES,
    LOW_BATTERY,
    MAC_ADDRESS,
    MAIN_LENS,
    PAIR_LIST_KEY,
    SCAN_CATEGORIES,
    SMART_CHILD_CATEGORIES,
    SMART_CHILD_COMPONENTS,
    SMART_CHILD_DEVICES,
    SMART_COMPONENTS,
    SMART_FW_DOWNLOAD,
    SMART_INFO,
    SMART_INSTALL,
    SMART_LATEST_FW,
    SMART_QUERIES,
    STOP_PATROL,
    general_list,
    nest,
    scan_add,
    scan_categories,
    scan_poll,
    scan_start,
    trigger_logs,
    trigger_page,
    unpair,
)
from .const import (
    CODE_MOTOR_BUSY,
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT,
    MAX_CHILDREN,
    SLOW_READ_TIMEOUT,
)
from .errors import (
    TapoKasaAuthError,
    TapoKasaChildOfflineError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaDroppedError,
    TapoKasaError,
    TapoKasaInvalidParamsError,
    TapoKasaMethodError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
)
from .models import (
    CAMERA_CATEGORIES,
    LABEL_LENGTH,
    LENSED_KINDS,
    SUB_GHZ_KINDS,
    JsonObject,
    TapoKasaBackoff,
    TapoKasaChildChanges,
    TapoKasaChildList,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaListState,
    TapoKasaPriority,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    TapoKasaTriggerPage,
    as_label,
    as_object,
    as_objects,
    as_text,
    category_kind,
)
from .protocol import TapoKasaProtocol, answered_list
from .transport import create_transport
from .unknown import log_unknown

_LOGGER = logging.getLogger(__name__)

# Seconds a refused read is held back, multiplied by the number of refusals in
# a row.
_BACKOFF: Final = 30.0

# Failures of a query as a whole by which a hub leaves a sub-GHz device it
# relays to unanswered: the connection failed, the answer could not be used
# or the session was lost. They tell nothing of the reads the query carried.
# A query that ran out of time is not among them, since the hub answered its
# latest state poll before the query was sent: it was waiting on the device
# or on the vendor cloud.
_UNANSWERED: Final = (
    TapoKasaConnectionError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
)

# Refusals in a row after which a read is given up: its result leaves the
# snapshot and it is only tried again after a long hold.
_MAX_FAILURES: Final = 10

# Seconds a read is held back after its last refusal once given up, doubled
# at each further refusal.
_GIVEN_UP_HOLD: Final = 3600.0

# Longest hold of a read, so that every read is tried again at least once a
# day.
_MAX_HOLD: Final = 86400.0

# Complete child lists in a row without a child after which the child is
# removed, unless the caller of async_connect sets another count.
_REMOVAL_LISTS: Final = 3

# Slow reads that wait for the vendor cloud before they answer, which can
# take longer than the time limit of slow reads. Each travels alone, after
# the other slow reads of its device, so that running out of time only fails
# that read.
_CLOUD_READS: Final = frozenset({SMART_LATEST_FW})

# Seconds after the request that installs a firmware on a device of the
# SMART vocabulary during which the progress of the installation is read at
# every refresh, whatever its interval.
_INSTALL_WINDOW: Final = 1800.0

# Start of the name of the methods that read a state or a setting, in both
# dialects and for the native verb, and of the methods that write what the
# read of the same name returns.
_READ_PREFIX: Final = "get"
_WRITE_PREFIX: Final = "set"

# Starts of the names of the methods that only read: the start above, the
# one of the reads a camera names otherwise, such as the setting of the
# devices linked to it, and the one of the searches of its recordings. Any
# other method may change something on the device.
_READ_PREFIXES: Final = (_READ_PREFIX, "read", "search")

# Seconds between two reads of the devices a pairing scan found.
_SCAN_POLL: Final = 3.0

# Seconds a pairing scan lasts when the hub does not tell, as hubs announce
# it, and the longest duration believed from a hub, so that a wrong answer
# cannot keep the scan going for ever.
_SCAN_WAIT: Final = 28
_MAX_SCAN_WAIT: Final = 120

# Seconds the scan is followed beyond the duration the hub announced, for a
# hub that reports the end late.
_SCAN_MARGIN: Final = 10.0

# Scan status of a hub that is no longer searching.
_SCAN_IDLE: Final = "idle"

# Categories a camera hub searches when it does not tell the ones it
# supports: those of the SMART hubs, and cameras under both their names.
_CAMERA_SCAN_CATEGORIES: Final = (*SCAN_CATEGORIES, *sorted(CAMERA_CATEGORIES))

# Status of a sub-GHz device out of reach of its hub. Cameras tell it in a
# boolean member instead.
_OFFLINE: Final = "offline"

# Statuses a hub lists its paired devices with that the client knows: those
# of a sub-GHz device within its reach and out of it, and the one of a paired
# camera. A tuple, so that a status of any type is compared without being
# hashed.
_STATUSES: Final = ("online", _OFFLINE, "configured")

# Form of the identifier of a device paired with a hub: hexadecimal digits,
# 40 on the hubs known, bounded so that an identifier a hub invents can
# neither grow the registries it ends up in nor hold the separator of the
# unique identifiers built from it.
_CHILD_ID: Final = re.compile(r"[0-9A-Fa-f]{1,64}")

# Members of the entry a hub lists a device with that tell what the device is
# and whether it is within reach, in either dialect, with the type of their
# value. Every hub known sends them as texts, but for the boolean reach of a
# camera; an entry holding one of them with a value of another type is
# malformed. A member left null counts as missing, as for every member read.
_ENTRY_TYPES: Final = {
    **dict.fromkeys(
        (
            "alias",
            "category",
            "device_alias",
            "device_model",
            "device_type",
            "fw_ver",
            "hw_ver",
            "hw_version",
            MAC_ADDRESS,
            "model",
            "nickname",
            "power",
            "status",
            "sw_ver",
            "sw_version",
            "type",
        ),
        str,
    ),
    "online": bool,
}

# Most doorbells kept from the pair list of a chime. A chime pairs a handful
# of them, and each one costs a request at every read of the ringtone
# settings and a set of entities, so that a longer list, which only a faulty
# or hostile device sends, cannot multiply either.
_MAX_DOORBELLS: Final = 32

# Longest text of a MAC address as devices write it: six pairs of digits
# with a separator between each pair.
_MAC_TEXT: Final = 17

# Member of the component list of the children of a hub that holds the list
# itself, and member of each of its entries that holds the components.
_KEY_CHILD_COMPONENTS: Final = "child_component_list"
_KEY_COMPONENT_LIST: Final = "component_list"

# Components and identity members that only a device with a battery has.
_BATTERY_COMPONENTS: Final = frozenset({"battery", "battery_detect"})
_BATTERY_MEMBERS: Final = frozenset({BATTERY_PERCENT, BATTERY_PERCENTAGE, LOW_BATTERY})

# Identity members that tell how a device is powered, the value of the first
# for a device that runs on its battery, and the word by which a hybrid
# doorbell kept awake on its wiring tells so in either of them, as in
# W-ALWAYS-ON or WIRED_ALWAYS_ON, whatever battery it reports.
_POWER: Final = "power"
_POWER_MODE: Final = "power_mode"
_ON_BATTERY: Final = "BATTERY"
_ALWAYS_ON: Final = "ALWAYS"

# Methods that move the pan and tilt motor, which the device refuses while a
# patrol is running.
_MOTOR_METHODS: Final = frozenset(
    {"motorMove", "motorMoveToPreset", "relativeMove", "cruiseMove", "manualCalibrate"}
)

# Module of a native request that moves the motor.
_MOTOR_MODULE: Final = "motor"

# Method of a page of the trigger log of a paired device, named by the error
# that replaces a page the client cannot use.
_TRIGGER_LOGS: Final = trigger_logs(0, 1).method

# For each dialect: the reads of a refresh, the read that carries the identity
# and the path of the identity inside its result.
_VOCABULARIES: Final = {
    TapoKasaDialect.CAMERA: (
        CAMERA_QUERIES,
        DEVICE_INFO,
        ("device_info", "basic_info"),
    ),
    TapoKasaDialect.SMART: (SMART_QUERIES, SMART_INFO, ()),
}

# Reads of the negotiation, in the order they are sent, for each dialect, and
# the path of the component list inside their answers. A hub of the SMART
# vocabulary refuses the read of the doorbells of a chime, which costs less
# than a second query to ask only a chime.
_NEGOTIATIONS: Final = {
    TapoKasaDialect.CAMERA: (DEVICE_INFO, COMPONENTS, LENSES),
    TapoKasaDialect.SMART: (SMART_INFO, SMART_COMPONENTS, CHIME_PAIRS),
}
_COMPONENT_PATHS: Final = {
    TapoKasaDialect.CAMERA: (COMPONENTS.key, "app_component", "app_component_list"),
    TapoKasaDialect.SMART: (SMART_COMPONENTS.key, _KEY_COMPONENT_LIST),
}

# Reads of the negotiation whose refusal fails the connection. A device of the
# SMART vocabulary that refuses its component list is driven with the reads
# that need no component.
_REQUIRED: Final = frozenset({DEVICE_INFO, COMPONENTS, SMART_INFO})

# For each dialect of a hub: the list of its children and the list of their
# components, each read in pages.
_CHILD_LISTS: Final = {
    TapoKasaDialect.CAMERA: (CHILD_DEVICES, CHILD_COMPONENTS),
    TapoKasaDialect.SMART: (SMART_CHILD_DEVICES, SMART_CHILD_COMPONENTS),
}

# Lists of a hub, which are read through requests of their own, never in the
# query of a refresh: those of its children and the one of the cameras a
# camera hub lists apart.
_LISTS: Final = frozenset(
    {GENERAL_CAMERAS, *(query for pair in _CHILD_LISTS.values() for query in pair)}
)

# Read of the categories a hub can pair, for each dialect of a hub.
_CATEGORY_READS: Final = {
    TapoKasaDialect.CAMERA: CHILD_CATEGORIES,
    TapoKasaDialect.SMART: SMART_CHILD_CATEGORIES,
}


def _step(value: object, key: str) -> object:
    """Return a member of a JSON object, None for anything else."""
    return as_object(value).get(key)


def _at(value: object, path: Iterable[str]) -> object:
    """Return what a path of members leads to, None when a step is missing."""
    return reduce(_step, path, value)


def _text(data: JsonObject, *keys: str) -> str | None:
    """Return the first non-empty text found under one of several members."""
    return next(filter(None, map(as_text, map(data.get, keys))), None)


def _label(data: JsonObject, *keys: str) -> str | None:
    """Return the first non-empty text of several members, cut to a bounded length.

    Identifiers are read whole, through _text, since a cut one would name
    another device.
    """
    return as_label(_text(data, *keys))


def _mac(value: object) -> str:
    """Return a MAC address in lower case with colons, empty when unusable.

    Devices write the address with dashes, with colons or without separator,
    depending on the answer it appears in.
    """
    digits = (
        "".join(filter(hexdigits.__contains__, value)).lower()
        if isinstance(value, str)
        else ""
    )
    return (
        ":".join(digits[index : index + 2] for index in range(0, 12, 2))
        if len(digits) == 12
        else ""
    )


def _paired(
    values: Mapping[str, JsonObject], default: tuple[str, ...]
) -> tuple[str, ...]:
    """Return the MAC addresses of the doorbells a chime lists as paired.

    The addresses are kept as the chime writes them, which is how it expects
    them back, each doorbell once, in the order of the list. An entry that is
    not the text of a MAC address is left out, and so is a doorbell listed
    again or beyond the most a chime is taken to pair, since every doorbell
    kept costs a request at each read of the ringtone settings and has
    entities of its own; a list cut this way is logged once. The default
    stands in when the list was never read.
    """
    if not isinstance(macs := values.get(CHIME_PAIRS.key, {}).get(PAIR_LIST_KEY), list):
        return default
    # A doorbell the list holds twice, in two forms of its address, keeps the
    # place of the first and the form of the last.
    paired = tuple(
        islice(
            {
                address: mac
                for mac in macs
                if isinstance(mac, str)
                and len(mac) <= _MAC_TEXT
                and (address := _mac(mac))
            }.values(),
            _MAX_DOORBELLS,
        )
    )
    if len(paired) < len(macs):
        log_unknown(
            _LOGGER,
            "Pair list of a chime of %s entries cut to %s doorbells",
            len(macs),
            len(paired),
        )
    return paired


def _firmware(entry: JsonObject) -> str | None:
    """Return the firmware version a device or its hub reports, cut to a bound."""
    return _label(entry, "sw_version", "sw_ver", "fw_ver")


def _reachable(entry: JsonObject) -> bool:
    """Tell whether a hub lists a paired device as within its reach.

    A camera says so in a boolean member, a sub-GHz device in its status, of
    which only offline counts as out of reach: a status the client does not
    know leaves the device reachable, since a hub is slow to change it, and
    is logged once, so that a state a new firmware brings can be noticed.
    """
    if isinstance(online := entry.get("online"), bool):
        return online
    if (status := entry.get("status")) not in _STATUSES:
        log_unknown(_LOGGER, "Unknown status %s of a paired device", status)
    return status != _OFFLINE


def _child_id(entry: JsonObject) -> str | None:
    """Return the identifier of a device a hub lists, None when it has none of its form.

    The entry of a device without such an identifier is left out of the
    list, as malformed, which is logged once at warning level without the
    identifier, as the other malformed entries of a list: the client could
    neither address the device nor register it.
    """
    if isinstance(device_id := entry.get("device_id"), str) and _CHILD_ID.fullmatch(
        device_id
    ):
        return device_id
    log_unknown(
        _LOGGER,
        "Device listed by a hub left out, its identifier is malformed",
        level=logging.WARNING,
    )
    return None


def _usable(entry: JsonObject) -> bool:
    """Tell whether the entry a hub lists a device with can be taken as it is.

    An entry is malformed when a member that tells what the device is or
    whether it is within reach holds a value of the wrong type. That is
    logged once at warning level, since the device then misses its updates,
    with the name of the member, never its value, which may hold an
    identifier.
    """
    if (
        member := next(
            (
                member
                for member, kind in _ENTRY_TYPES.items()
                if (value := entry.get(member)) is not None
                and not isinstance(value, kind)
            ),
            None,
        )
    ) is None:
        return True
    log_unknown(
        _LOGGER,
        "Entry of a paired device skipped, its member %s is malformed",
        member,
        level=logging.WARNING,
    )
    return False


def _hold(failures: int) -> float:
    """Return the seconds a read is held back after a number of refusals in a row.

    The hold grows by the same step at each refusal until the read is given
    up, then doubles from an hour at each further refusal, up to a day.
    """
    return (
        _BACKOFF * failures
        if failures < _MAX_FAILURES
        else min(_GIVEN_UP_HOLD * 2 ** (failures - _MAX_FAILURES), _MAX_HOLD)
    )


def _urgency(method: str) -> tuple[TapoKasaPriority, float | None]:
    """Return the class and the time limit of a request asked by a caller.

    A write or an action goes before anything else waiting for the
    connection, within the time limit of writes. A read on demand, a method
    whose name tells it only reads, takes its turn with the state poll and
    is attempted again like any read.
    """
    return (
        (TapoKasaPriority.STATE, None)
        if method.startswith(_READ_PREFIXES)
        else (TapoKasaPriority.WRITE, DEFAULT_TIMEOUT)
    )


def _trigger_outcome(
    outcome: JsonObject | TapoKasaDeviceError,
) -> TapoKasaTriggerPage | TapoKasaDeviceError:
    """Return the page of a trigger log a relayed read gave, or the error in its place.

    An answer the client cannot use as a page is an error of the device
    without a code.
    """
    if isinstance(outcome, TapoKasaDeviceError):
        return outcome
    return (
        page
        if (page := trigger_page(outcome)) is not None
        else TapoKasaDeviceError(method=_TRIGGER_LOGS)
    )


def decode_text(text: str) -> str:
    """Return a text a device sends as Base64 of UTF-8, as it is when it is not.

    Cameras encode the name of their wireless network this way, while other
    answers carry the same member in clear: a text that is not Base64 of
    UTF-8 is taken as clear text.
    """
    try:
        return b64decode(text, validate=True).decode()
    except ValueError:
        return text


def _decode_name(text: str) -> str:
    """Return the name a device of the SMART vocabulary sends in Base64 of UTF-8.

    Bytes that are not UTF-8, such as a character the app cut in the middle
    at the length limit of a name, are replaced, since the member is never
    sent in clear. A text that is not Base64 at all is kept as it is.
    """
    try:
        return b64decode(text, validate=True).decode(errors="replace")
    except ValueError:
        return text


def _components(value: object) -> dict[str, int]:
    """Return the components of a list of components, as name -> version.

    The camera dialect writes an entry as a name and a version, the SMART
    vocabulary as an identifier and a version code; a hub of the camera
    dialect lists both shapes for its children. An entry of neither shape is
    left out.
    """
    return {
        name: version
        for item in as_objects(value)
        for name, version in (
            (item.get("name"), item.get("version")),
            (item.get("id"), item.get("ver_code")),
        )
        if isinstance(name, str) and type(version) is int
    }


def _lenses(result: JsonObject) -> tuple[int, ...]:
    """Return the lens numbers a camera lists, whether or not it wraps each lens."""
    return tuple(
        lens
        for item in as_objects(_at(result, ("system", "chn_info")))
        for holder in (item, *item.values())
        if type(lens := as_object(holder).get(LENS_KEY)) is int
    )


def device_kind(device_type: str, dialect: TapoKasaDialect) -> TapoKasaDeviceKind:
    """Return the kind of device a family name stands for in a dialect.

    In the camera dialect anything that is neither a hub nor a doorbell is a
    camera. In the SMART vocabulary only hubs and chimes are reached
    directly: any other family raises TapoKasaUnsupportedError, so that a
    device the client does not drive can be turned down from its
    identification alone.
    """
    family = device_type.upper()
    if family.endswith("HUB"):
        return TapoKasaDeviceKind.HUB
    if dialect is TapoKasaDialect.SMART:
        if "CHIME" not in family:
            raise TapoKasaUnsupportedError
        return TapoKasaDeviceKind.CHIME
    return (
        TapoKasaDeviceKind.DOORBELL
        if "DOORBELL" in family
        else TapoKasaDeviceKind.CAMERA
    )


def _battery_powered(data: JsonObject, components: Mapping[str, int]) -> bool:
    """Tell whether a device runs on its battery, from its identity and components.

    A device with a battery component or a battery reading runs on it, and
    so does one whose power member says so, unless a power member tells
    that it is kept awake on its wiring: a hybrid doorbell wired that way
    streams and is read as often as a mains powered device, while it still
    reports the level of its battery.
    """
    powers = {
        member: (as_text(data.get(member)) or "").upper()
        for member in (_POWER, _POWER_MODE)
    }
    return not any(_ALWAYS_ON in power for power in powers.values()) and (
        not _BATTERY_COMPONENTS.isdisjoint(components)
        or not _BATTERY_MEMBERS.isdisjoint(data)
        or powers[_POWER] == _ON_BATTERY
    )


def _info(
    data: JsonObject,
    dialect: TapoKasaDialect,
    kind: TapoKasaDeviceKind | None = None,
    *,
    components: Mapping[str, int],
    device_id: str | None = None,
    parent_id: str | None = None,
    category: str | None = None,
) -> TapoKasaDeviceInfo:
    """Build the identity of a device from what it, or its hub, says about it.

    The same facts come under different member names from a camera, from the
    list of a hub and from a device of the SMART vocabulary, whose name is
    encoded. The kind follows from the family when it is not given, and the
    identifier from the data when it is not known yet. Every text but the
    identifier is cut to a bounded length, since it ends up in the device
    registry.
    """
    if (device_id := device_id or _text(data, "dev_id", "device_id")) is None:
        raise TapoKasaResponseError
    model = _label(data, "device_model", "model") or ""
    device_type = _label(data, "device_type", "type") or ""
    return TapoKasaDeviceInfo(
        device_id=device_id,
        mac=_mac(data.get(MAC_ADDRESS)),
        model=model,
        name=(
            _text(data, "device_alias", "alias")
            or _decode_name(_text(data, "nickname") or "")
            or model
        )[:LABEL_LENGTH],
        device_type=device_type,
        kind=kind or device_kind(device_type, dialect),
        dialect=dialect,
        hw_version=_label(data, "hw_version", "hw_ver"),
        sw_version=_firmware(data),
        parent_id=parent_id,
        category=category,
        battery_powered=_battery_powered(data, components),
        components=components,
    )


def _renewed(info: TapoKasaDeviceInfo, data: JsonObject) -> TapoKasaDeviceInfo:
    """Return an identity brought up to date with what the device says now.

    What the device is addressed and set up by stays: its identifier, kind,
    dialect, parent, category and components.
    """
    return _info(
        data,
        info.dialect,
        info.kind,
        components=info.components,
        device_id=info.device_id,
        parent_id=info.parent_id,
        category=info.category,
    )


def _normalise(value: Any) -> Any:
    """Return an answer without meta members and in the single-lens shape.

    Members whose name starts with a dot are dropped at every depth. A
    section answered once per lens takes the name it has on a single-lens
    camera and the content of the first lens, or of the only one answered.
    """
    if isinstance(value, list):
        return [_normalise(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {
        key.removesuffix(LENS_SUFFIX) if per_lens else key: _normalise(
            item.get(str(MAIN_LENS), next(iter(item.values()), {}))
            if per_lens
            else item
        )
        for key, item in value.items()
        if not key.startswith(".")
        for per_lens in (key.endswith(LENS_SUFFIX) and isinstance(item, dict),)
    }


def _hollow(value: object) -> bool:
    """Tell whether an answer holds nothing: an object of such objects, at any depth.

    A list, even empty, and any other value are something the device said.
    """
    return isinstance(value, dict) and all(map(_hollow, value.values()))


def _applies(query: TapoKasaQuery, info: TapoKasaDeviceInfo) -> bool:
    """Tell whether a read of the catalogue concerns a device."""
    return (
        (query.children if info.parent_id else query.root)
        and (query.kinds is None or info.kind in query.kinds)
        and query.negotiated(info)
    )


def _child_kind(
    entry: JsonObject, dialect: TapoKasaDialect
) -> TapoKasaDeviceKind | None:
    """Return the kind of a device a hub lists, None for one the client does not drive.

    A camera, which only a hub of the camera dialect pairs, has the kind its
    family tells. A sub-GHz device has the kind of its category. Any other
    device, such as an infrared remote, and an entry without a category have
    none.
    """
    if not isinstance(category := entry.get("category"), str):
        return None
    if category not in CAMERA_CATEGORIES:
        return category_kind(category)
    return (
        device_kind(_text(entry, "device_type", "type") or "", dialect)
        if dialect is TapoKasaDialect.CAMERA
        else None
    )


class TapoKasaDevice:
    """One device, reached directly or through the hub it is paired with.

    The children of a hub are replaced as the hub lists devices and stops
    listing them; a child keeps the same object as long as the hub lists it.
    changes tells which children the last read of the child list added and
    removed.
    """

    def __init__(
        self,
        protocol: TapoKasaProtocol,
        connection: TapoKasaConnection,
        info: TapoKasaDeviceInfo,
        *,
        lenses: tuple[int, ...] = (),
        macs: tuple[str, ...] = (),
        values: Mapping[str, JsonObject] | None = None,
        removal_lists: int = _REMOVAL_LISTS,
        general: bool = False,
    ) -> None:
        """Bind the device to its request layer and select the reads it gets.

        The lenses are the lens numbers of a multi-lens camera and the MAC
        addresses are those of the doorbells paired with a chime. The values
        are answers already read, such as those of the negotiation, which
        the snapshot holds until a refresh reads them again. A hub removes a
        child missing from removal_lists complete lists in a row. general
        tells a camera a hub lists apart from its child list.
        """
        self.protocol = protocol
        self.connection = connection
        self._info = info
        # Whether the device is a camera its hub lists apart from its child
        # list, which the hub relays nothing to.
        self.general = general
        self.children: tuple[TapoKasaDevice, ...] = ()
        self.changes: TapoKasaChildChanges[TapoKasaDevice] = TapoKasaChildChanges()
        self.lenses = lenses
        # Whether the hub lists the device within reach; a device reached
        # directly always is, as far as this attribute goes.
        self.online = True
        # Whether the hub that relays for the device answered its latest
        # state poll; a device reached directly always did, as far as this
        # attribute goes.
        self.hub_answers = True
        # Entry the hub lists the device with, tidied; None for a device
        # reached directly.
        self.entry: JsonObject | None = None
        # Lists in a row that gave the device a malformed entry, which the
        # client skipped; 0 for a device reached directly.
        self.malformed = 0
        self._macs = macs
        self._removal_lists = removal_lists
        self._child_id = info.device_id if info.parent_id else None
        self._child_dialect = info.dialect if info.parent_id else None
        self._vocabulary, self._identity, self._identity_path = _VOCABULARIES[
            info.dialect
        ]
        self._queries = self._applicable()
        self._values: dict[str, JsonObject] = {
            query.key: _normalise(values[query.key])
            for query in self._queries
            if values and query.key in values
        }
        self._answered: set[TapoKasaQuery] = set()
        self._failures: Counter[TapoKasaQuery] = Counter()
        self._due: dict[TapoKasaQuery, float] = {}
        # Reads with a second form of their parameters sent in that form.
        self._second_form: set[TapoKasaQuery] = set()
        # Hub only: the latest answer of a pairing search that held the list
        # of the devices found, without that list, which a SMART hub takes
        # back with the devices to pair.
        self._scan_answer: JsonObject = {}
        self._install_until = 0.0
        self._started = False
        # Hub only: components of each child; children the latest reads of
        # the component list left without components; whether the latest
        # read of the component list was answered without the list itself;
        # children missing from complete lists with the number of those
        # lists; children unpaired here that no list held since; the state
        # of the latest list read.
        self._components: dict[str, Mapping[str, int]] = {}
        self._uncomponented: set[str] = set()
        self._unlisted_components = False
        self._absent: Counter[str] = Counter()
        self._unpaired: set[str] = set()
        self._complete = False
        self._incomplete = 0
        # Camera hub only, for the cameras it lists apart from its child
        # list: those missing from complete lists with the number of those
        # lists, the state of the latest list read, and whether the hub
        # refused the list for good, as a request it does not know.
        self._general_absent: Counter[str] = Counter()
        self._general_complete = False
        self._general_incomplete = 0
        self._general_refused = False

    @property
    def info(self) -> TapoKasaDeviceInfo:
        """Return the identity of the device, as last reported."""
        return self._info

    @info.setter
    def info(self, info: TapoKasaDeviceInfo) -> None:
        """Replace the identity, starting the reads over when what selects them changed.

        New components select the reads again, dropping the results of those
        that no longer apply. A new firmware version or new components clear
        the refusals counted so far, forget which reads answered and in which
        form, and end the installation followed, since either can bring back
        a read the device refused or a member a read left out: every read is
        sent again, in its first form, until it answers once, whether or not
        it is wanted, the list of the cameras a hub lists apart from its
        child list included, even when the hub refused it for good.
        """
        previous, self._info = self._info, info
        if info.components != previous.components:
            dropped = set(self._queries)
            self._queries = self._applicable()
            for query in dropped.difference(self._queries):
                self._values.pop(query.key, None)
        if (info.sw_version, info.components) != (
            previous.sw_version,
            previous.components,
        ):
            for query in self._failures:
                self._due.pop(query, None)
            self._failures.clear()
            self._answered.clear()
            self._second_form.clear()
            self._install_until = 0.0
            self._general_refused = False

    @property
    def snapshot(self) -> TapoKasaSnapshot:
        """Return the identity and the latest results, without any traffic.

        A sub-GHz device holds the entry its hub lists it with under the
        entry read, and a camera its hub lists apart from its child list
        under the read of such entries, as fresh as the latest refresh of
        the hub.
        """
        return TapoKasaSnapshot(
            info=self.info,
            values=self._values
            | (
                {(GENERAL_ENTRY if self.general else CHILD_ENTRY).key: self.entry}
                if self.entry is not None
                and (self.general or _applies(CHILD_ENTRY, self.info))
                else {}
            ),
        )

    @property
    def backoff(self) -> Mapping[str, TapoKasaBackoff]:
        """Return the reads the device refused, by key, with their refusals and hold."""
        now = monotonic()
        return {
            query.key: TapoKasaBackoff(
                failures=failures, retry_in=max(0.0, self._due.get(query, now) - now)
            )
            for query, failures in self._failures.items()
        }

    @property
    def list_state(self) -> TapoKasaListState | None:
        """Return the state of the child list of a hub, None for any other device."""
        return (
            TapoKasaListState(
                complete=self._complete,
                incomplete_in_row=self._incomplete,
                pending_removal=len(self._absent),
            )
            if self.info.kind is TapoKasaDeviceKind.HUB
            else None
        )

    @property
    def general_state(self) -> TapoKasaListState | None:
        """Return the state of the list of the cameras a hub lists apart.

        The state is None for a device that does not read such a list: any
        device that is not a camera hub, and a camera hub without the
        component of the list. A hub whose read of the list fails has a list
        that is not read in full until it answers, and so has a hub that
        refused it for good, which general_refused tells.
        """
        return (
            TapoKasaListState(
                complete=self._general_complete,
                incomplete_in_row=self._general_incomplete,
                pending_removal=len(self._general_absent),
            )
            if _applies(GENERAL_CAMERAS, self.info)
            else None
        )

    @property
    def general_refused(self) -> bool:
        """Tell whether a camera hub refused the list of its cameras apart for good.

        The hub refused the read as a request it does not know, before it
        answered the list since the connection was made or since its
        firmware or components last changed, and is not asked for it again
        until either happens anew. The read is not held back meanwhile:
        backoff reports no hold of it.
        """
        return self._general_refused

    async def async_refresh(
        self, wanted: Collection[TapoKasaQuery] | None = None, *, wait: bool = False
    ) -> TapoKasaSnapshot:
        """Read what is due and return the identity and the latest results.

        A device reached directly, or a camera paired with a hub, sends the
        reads due at every refresh in one query, relayed by the hub for a
        camera: a refused identity read raises the error of the device, and
        so does any failure of the query as a whole. A hub tells its children
        whether it answered, then reads its child list. The reads with an
        interval follow, when due, in a query whose failure only counts
        against them. A sub-GHz device sends none at its first refresh, nor
        while its hub does not answer its own state poll. It sends them while
        its hub lists it out of reach: the hub relays reads to such a device,
        and its answers rather than the list tell whether they still come.

        The reads of a camera paired with a hub are slow reads of the hub:
        once the camera answered its identity read, they take their turn
        with the slow reads of the other devices of the hub, and a refresh
        whose turn does not come in time reads nothing and raises
        TapoKasaDroppedError, without any traffic, the reads staying due for
        the next refresh. Until then they wait as long as it takes, since
        they bring the identity and the entities of the camera, and so they
        do with wait, for a caller that needs the state of the camera at
        once, such as which doorbell of the hub rang or what a write changed.

        With wanted, a read that answered once is only sent again while it
        is among the reads wanted, or when the device layer needs it. A
        camera a hub lists apart from its child list sends nothing: its hub
        relays nothing to it, and its entry comes with the refresh of the
        hub.
        """
        if self.general:
            return self.snapshot
        now = monotonic()
        if _applies(CHILD_ENTRY, self.info):
            if self._started and self.hub_answers:
                await self._async_slow(now, wanted)
            self._started = True
            return self.snapshot
        try:
            await self._async_state(
                now,
                wanted,
                owner=self._child_id
                if not wait and self._identity in self._answered
                else None,
            )
        except TapoKasaError:
            self._tell_children(answered=False)
            raise
        self._tell_children(answered=True)
        if self.info.kind is TapoKasaDeviceKind.HUB:
            await self.async_read_children()
        await self._async_slow(now, wanted)
        return self.snapshot

    async def async_read_children(self) -> TapoKasaChildChanges[TapoKasaDevice]:
        """Read the child list of a hub and bring its children up to date with it.

        Every child the list holds takes its entry and whether it is within
        reach, unless the entry is malformed, and starts its count of lists
        without it over. The components of the children are read when a
        listed child has none known or a new firmware. Only a list read in
        full adds the new devices the client drives, none from a malformed
        entry, and counts the children it misses, which go out of reach,
        removed after enough lists without them or at once when unpaired
        here with no list read since holding them, a list whose read started
        before the request telling nothing of it; the list is then kept in
        the snapshot. A list longer than any hub pairs is never read in full,
        and an entry without a well-formed identifier is left out of the
        list. The changes are also kept under changes. A list whose first
        page fails, or that the hub answers without the list itself, tells
        nothing, not even that the hub has no children, whatever count of
        devices the hub announces; neither does a refresh whose list of the
        components a listed child waits for comes without the list itself.
        Refused credentials are raised.

        A camera hub with the component of the cameras it lists apart from
        its child list then reads that list, in the class of slow reads; one
        whose read of it fails is asked again once the hold of a failed read
        has passed, the list being not read meanwhile, which keeps the
        cameras it listed so as they are and adds none. One that refused it
        for good, as a request it does not know, is not asked again until a
        new connection or new firmware or components, which on a connection
        only a new firmware its identity reports brings: the cameras it
        listed so go out of reach without being counted missing, the latest
        list leaves the snapshot, and none is added. Such a camera follows
        the same rules within that list, which is read in full when every
        element of the answer names a device of its own, the first entry of
        a device listed twice standing for it as in the child list, and
        empty when the answer leaves the list out of its section. A device
        the child list drives is never one of them: a camera a hub lists
        twice is driven once, through the child list. A camera listed apart
        stays one of them, and follows that list alone, until a complete
        child list adopts it, which replaces it at once with the device
        relayed to: neither a child list cut short nor a list of components
        still waited for makes it go out of reach or leave.
        """
        devices, components = _CHILD_LISTS[self.info.dialect]
        # A list tells whether the hub kept a device unpaired here only when
        # it is read after the request: the devices unpaired while the lists
        # are read, which a list answered before may still hold, stay so.
        unpaired = frozenset(self._unpaired)
        read = await self._async_list(devices, CHILD_LIST_KEY)
        apart = await self._async_general_list()
        entries = () if read is None else read.entries
        listed = {
            device_id: entry
            for entry in entries
            if (device_id := _child_id(entry)) is not None
        }
        relayed = {
            child.info.device_id: child for child in self.children if not child.general
        }
        # An answer without the list itself tells nothing of the children,
        # not even that the hub has none: only a list read in full, empty or
        # not, adds or removes a child. The count of devices a camera hub
        # announces in its identity is no stand-in for the list, since it
        # leaves out the sub-GHz devices the list holds.
        complete = read is not None and read.complete
        self._unpaired.difference_update(unpaired.intersection(listed))
        for device_id, entry in listed.items():
            self._absent.pop(device_id, None)
            if (child := relayed.get(device_id)) is not None and self._relist(
                child, entry
            ):
                self._components.pop(device_id, None)
                self._uncomponented.discard(device_id)
        adopted = (
            dict(
                islice(
                    (
                        (device_id, kind)
                        for device_id, entry in listed.items()
                        if device_id not in relayed
                        and _usable(entry)
                        and (kind := self._kind(entry)) is not None
                    ),
                    MAX_CHILDREN - len(self.children),
                )
            )
            if complete
            else {}
        )
        complete = (
            await self._async_read_components(
                components, adopted.keys() | (listed.keys() & relayed.keys())
            )
            and complete
        )
        changes = (
            self._reconcile(listed, adopted)
            if complete
            else TapoKasaChildChanges(complete=False)
        )
        moved = self._follow_general(apart)
        self.changes = TapoKasaChildChanges(
            added=(*changes.added, *moved.added),
            removed=(*changes.removed, *moved.removed),
            complete=complete,
        )
        if complete:
            self._values[devices.key] = {CHILD_LIST_KEY: _normalise([*entries])}
        self._complete = complete
        self._incomplete = 0 if complete else self._incomplete + 1
        return self.changes

    async def async_call(
        self, method: str, params: JsonObject | None = None
    ) -> JsonObject:
        """Run one method on the device and return its result.

        A read on demand, a method whose name starts with get, read or
        search, takes its turn with the state poll, is attempted again like
        any read and still goes to a device the hub lists out of reach. Any
        other method goes first, and a write makes the read of the same name
        due at the next refresh unless that read is held back after a
        refusal. The error the device answers is raised. A move of the motor
        refused because a patrol is running is sent again once the patrol is
        stopped.
        """
        priority, timeout = _urgency(method)
        return await self._async_send(
            method,
            method in _MOTOR_METHODS,
            partial(
                self.protocol.async_call,
                method,
                params,
                child_id=self._child_id,
                child_dialect=self._child_dialect,
                priority=priority,
                timeout=timeout,
            ),
        )

    async def async_native(self, verb: str, payload: JsonObject) -> JsonObject:
        """Run a get, set or do request of the camera dialect on the device.

        The payload holds the modules that sit next to the verb. The same
        rules as for a method apply to a request that moves the motor.
        """
        priority, timeout = _urgency(verb)
        return await self._async_send(
            verb,
            verb == "do" and _MOTOR_MODULE in payload,
            partial(
                self.protocol.async_native,
                verb,
                payload,
                child_id=self._child_id,
                priority=priority,
                timeout=timeout,
            ),
        )

    async def async_read_now(self, query: TapoKasaQuery) -> None:
        """Read one query at once, ahead of its interval, and keep its answer.

        The read goes before anything else waiting for the connection, within
        the time limit of writes: the device may look its answer up in the
        vendor cloud, which can outlast the limit of slow reads. It is still
        a read, attempted again on a new session or a new connection when
        the first one was lost. The answer counts as one of a refresh, which
        sets when the read is due again. The error the device answers is
        raised and leaves the read as it was. A camera a hub lists apart from
        its child list is sent nothing, which raises TapoKasaMethodError.
        """
        if self.general:
            raise TapoKasaMethodError(method=query.method)
        request = TapoKasaRequest(method=query.method, params=self._params(query))
        result = await self.protocol.async_call(
            request.method,
            request.params,
            child_id=self._child_id,
            child_dialect=self._child_dialect,
            priority=TapoKasaPriority.WRITE,
            timeout=DEFAULT_TIMEOUT,
            write=False,
        )
        self._keep([(query, request)], [result], monotonic())

    async def async_trigger_logs(
        self, requests: Mapping[str, int], page_size: int
    ) -> dict[str, TapoKasaTriggerPage | TapoKasaDeviceError]:
        """Read a page of the trigger log of each of several children of a hub.

        The requests map a child to the identifier its page starts from, 0
        for the newest entries. The pages go after the writes waiting for the
        connection and within the time limit of slow reads. They travel in
        one query while the hub may take relays to several children in one
        batch. Each child gets a query of its own once the hub takes one
        relay per child, and when the query of all of them runs out of time,
        since one child slow to answer delays the whole batch: a child then
        only costs its own page, and the pages read are kept. A page refused,
        one the client cannot use and one not read in time while the hub
        answered for another child give the error of the device in its place.
        A hub that answers for none of them in time, and any other failure of
        a query as a whole, raise the error.
        """
        queries = {
            child_id: trigger_logs(start_id, page_size)
            for child_id, start_id in requests.items()
        }
        if len(queries) > 1 and self.protocol.children_batching is not False:
            with suppress(TapoKasaTimeoutError):
                return {
                    child_id: _trigger_outcome(outcome)
                    for child_id, outcome in (
                        await self._async_trigger_logs(queries)
                    ).items()
                }
            _LOGGER.debug("Trigger logs not read in time, read again one by one")
        outcomes = {
            child_id: await self._async_trigger_log(child_id, request)
            for child_id, request in queries.items()
        }
        if late := [
            outcome
            for outcome in outcomes.values()
            if isinstance(outcome, TapoKasaTimeoutError)
        ]:
            if len(late) == len(outcomes):
                raise late[0]
            _LOGGER.debug(
                "Trigger logs of %s paired devices not read in time", len(late)
            )
        return {
            child_id: TapoKasaDeviceError(method=_TRIGGER_LOGS)
            if isinstance(outcome, TapoKasaTimeoutError)
            else outcome
            for child_id, outcome in outcomes.items()
        }

    async def async_start_scan(self) -> tuple[str, ...]:
        """Make a hub search for devices in pairing mode and return what it searches.

        The hub searches the categories it says it can pair, or a default
        set when it does not tell; those categories are returned, for
        async_scan_children to follow the search.
        """
        categories = await self._async_scan_categories()
        self._scan_answer = {}
        await self._async_action(scan_start(self.info.dialect, categories))
        return categories

    async def async_scan_children(
        self, categories: Sequence[str]
    ) -> tuple[JsonObject, ...]:
        """Return the devices a hub found in the search async_start_scan started.

        The findings in the categories searched are read every few seconds
        until the hub reports the search over, or the duration it announced
        has passed with a margin. Each read is attempted again like any read
        when its session or its connection was lost, so that the devices
        found so far are not lost with it. Each device found is returned
        once, as the hub listed it last, which is how async_add_children
        sends it back, unless its identifier is malformed. Only the first
        devices found are kept, as many as a hub may pair, so that no answer
        can make the client keep or send back any number of them. The latest
        answer that holds the list is kept as well, without the list, for
        async_add_children to send back to a SMART hub.
        """
        dialect = self.info.dialect
        started = monotonic()
        wait = _SCAN_WAIT
        found: dict[str, JsonObject] = {}
        while True:
            await sleep(_SCAN_POLL)
            result = await self._async_action(scan_poll(dialect, categories))
            if isinstance(result.get(CHILD_LIST_KEY), list):
                self._scan_answer = {
                    key: value for key, value in result.items() if key != CHILD_LIST_KEY
                }
            found = dict(
                islice(
                    (
                        found
                        | {
                            device_id: entry
                            for entry in as_objects(result.get(CHILD_LIST_KEY))
                            if (device_id := _child_id(entry)) is not None
                        }
                    ).items(),
                    MAX_CHILDREN,
                )
            )
            if type(announced := result.get("scan_wait_time")) is int:
                wait = min(max(announced, 0), _MAX_SCAN_WAIT)
            if (
                result.get("scan_status") == _SCAN_IDLE
                or monotonic() - started >= wait + _SCAN_MARGIN
            ):
                return tuple(found.values())

    async def async_add_children(self, found: Sequence[JsonObject]) -> None:
        """Make a hub pair devices its search found, sending nothing for none.

        A SMART hub gets them back in the latest answer of the search that
        listed what it found, empty when no search here got one. The hub
        lists them once paired: the next read of the child list adds them.
        """
        if found:
            await self._async_action(
                scan_add(self.info.dialect, found, self._scan_answer)
            )

    async def async_remove_child(self, device_id: str) -> None:
        """Make a hub forget a paired device.

        The child is removed by the next read of the child list in full that
        no longer holds it, without waiting for further lists, unless a list
        read in between still held it: the hub then kept the device, as when
        it ignored the request or the device was paired again, and the child
        only leaves after enough lists without it, as any other. A list whose
        read started before the request, which the hub may have answered
        before it forgot the device, tells nothing of the request.
        """
        await self._async_action(unpair(self.info.dialect, device_id))
        self._unpaired.add(device_id)

    async def async_close(self) -> None:
        """Close the connection of a device reached directly.

        A child has none of its own: closing it leaves the connection of its
        hub alone.
        """
        if self._child_id is None:
            await self.protocol.async_close()

    @property
    def _identity_data(self) -> JsonObject:
        """Return the identity the device last answered, empty before any answer."""
        return as_object(_at(self._values.get(self._identity.key), self._identity_path))

    def _applicable(self) -> list[TapoKasaQuery]:
        """Return the reads of a refresh that concern the device.

        A camera a hub lists apart from its child list has none, since the
        hub relays nothing to it.
        """
        return [
            query
            for query in self._vocabulary
            if not self.general and query not in _LISTS and _applies(query, self.info)
        ]

    def _due_reads(
        self, now: float, wanted: Collection[TapoKasaQuery] | None, *, slow: bool
    ) -> list[TapoKasaQuery]:
        """Return the reads of a class a refresh sends now.

        A read is due once its interval or its hold has passed, and the
        progress of an installation started here at every refresh while it
        runs. It is sent while wanted, while the device layer needs it, or
        until it answered once: a read that never answered keeps being tried
        whenever its hold has passed, at least once a day, so that the
        entities waiting for its first answer still come once the device
        answers it.
        """
        return [
            query
            for query in self._queries
            if (query.interval is not None) == slow
            and (
                self._due.get(query, now) <= now
                or (query is SMART_FW_DOWNLOAD and now < self._install_until)
            )
            and (
                wanted is None
                or query in wanted
                or query in INTERNAL_QUERIES
                or query not in self._answered
            )
        ]

    def _requests(
        self, queries: Iterable[TapoKasaQuery]
    ) -> list[tuple[TapoKasaQuery, TapoKasaRequest]]:
        """Return the requests of some reads, each with its read."""
        return [
            (query, TapoKasaRequest(method=query.method, params=params))
            for query in queries
            for params in self._variants(query)
        ]

    async def _async_read(
        self,
        sent: Sequence[tuple[TapoKasaQuery, TapoKasaRequest]],
        priority: TapoKasaPriority,
        timeout: float | None = None,
        *,
        owner: str | None = None,
    ) -> list[JsonObject | TapoKasaDeviceError]:
        """Send the requests of some reads in one query and return their outcomes.

        With an owner, the query is a slow read of that device, which takes
        its turn with the slow reads of the other devices of the connection.
        """
        return await self.protocol.async_query(
            [request for _, request in sent],
            child_id=self._child_id,
            child_dialect=self._child_dialect,
            priority=priority,
            timeout=timeout,
            owner=owner,
        )

    async def _async_state(
        self,
        now: float,
        wanted: Collection[TapoKasaQuery] | None,
        *,
        owner: str | None = None,
    ) -> None:
        """Send the reads due at every refresh in one query and keep their answers.

        The identity read is always among them: its refusal is raised, and so
        is TapoKasaResponseError for an answer without the identity, which
        cannot be read as the state of any device. A camera paired with a hub
        waits behind the state poll and the events of the hub, in the class
        of slow reads, with an owner in turn with the other devices of the
        hub, but within the time limit of any read: the hub may have to wake
        a camera on battery before it answers, which takes longer than the
        limit of slow reads, and every entity of the camera hangs on that
        answer. A doorbell a chime lists for the first time gets the read of
        its ringtone settings right away, whose refusal leaves the doorbell
        without settings until the next read of all of them; the settings of
        a doorbell the chime no longer lists are dropped.
        """
        selected = self._due_reads(now, wanted, slow=False)
        asked = self._macs
        sent = self._requests(selected)
        outcomes = await self._async_read(
            sent,
            TapoKasaPriority.SLOW if self._child_id else TapoKasaPriority.STATE,
            owner=owner,
        )
        for (query, _), outcome in zip(sent, outcomes, strict=True):
            if query is not self._identity:
                continue
            if isinstance(outcome, TapoKasaDeviceError):
                raise outcome
            if not as_object(_at(outcome, self._identity_path)):
                raise TapoKasaResponseError
        self._keep(sent, outcomes, now)
        self.info = _renewed(self.info, self._identity_data)
        self._macs = _paired(self._values, self._macs)
        if CHIME_ALARMS in selected and (
            fresh := [
                (
                    CHIME_ALARMS,
                    TapoKasaRequest(
                        method=CHIME_ALARMS.method, params={MAC_ADDRESS: mac}
                    ),
                )
                for mac in self._macs
                if mac not in asked
            ]
        ):
            self._store(fresh, await self._async_read(fresh, TapoKasaPriority.STATE))
        if alarms := {
            mac: settings
            for mac, settings in self._values.pop(CHIME_ALARMS.key, {}).items()
            if mac in self._macs
        }:
            self._values[CHIME_ALARMS.key] = alarms

    async def _async_slow(
        self, now: float, wanted: Collection[TapoKasaQuery] | None
    ) -> None:
        """Send the due reads that have an interval and keep their answers.

        They wait behind every other request for the connection. On the
        connection of a hub, for the hub and for its children, they are cut
        short by the time limit of slow reads, which keeps the state poll of
        the hub on time, and they take their turn with the slow reads of the
        other devices of the hub; a chime polls nothing else and gives its
        slow reads the time limit of any read. The reads that wait for the
        vendor cloud each go in a query of their own, after the query of the
        others, so that running out of time only counts against them.
        Nothing more is sent once a query did not get its turn in time or
        failed as a whole: the reads left stay due for the next refresh.
        """
        due = self._due_reads(now, wanted, slow=True)
        for queries in (
            [query for query in due if query not in _CLOUD_READS],
            *([query] for query in due if query in _CLOUD_READS),
        ):
            if queries and not await self._async_slow_query(queries, now):
                return

    async def _async_slow_query(
        self, queries: Sequence[TapoKasaQuery], now: float
    ) -> bool:
        """Send reads with an interval in one query; tell whether it went through.

        A failure of the query as a whole counts as a refusal of each of its
        reads, unless the hub of a sub-GHz device left the query unanswered,
        which counts against none of them, or the credentials are refused,
        which is raised. A query that did not get its turn in time sent
        nothing and counts against none of them either.
        """
        sent = self._requests(queries)
        shared = self._child_id is not None or self.info.kind is TapoKasaDeviceKind.HUB
        try:
            outcomes = await self._async_read(
                sent,
                TapoKasaPriority.SLOW,
                SLOW_READ_TIMEOUT if shared else None,
                owner=self.info.device_id if shared else None,
            )
        except TapoKasaDroppedError:
            return False
        except TapoKasaAuthError:
            raise
        except (
            TapoKasaConnectionError,
            TapoKasaResponseError,
            TapoKasaDeviceError,
        ) as err:
            _LOGGER.debug("Slow reads failed as a whole: %s", err)
            if self._counts(err):
                for query in queries:
                    self._record(query, False, now)
            return False
        self._keep(sent, outcomes, now)
        return True

    def _counts(self, err: TapoKasaError) -> bool:
        """Tell whether the failure of a whole query of slow reads counts against them.

        A device that reads its own state answered it earlier in the same
        refresh, so any failure of its slow reads counts against them. A
        sub-GHz device has no such read: a failure by which its hub left it
        unanswered says nothing of its reads, which keep their results and
        their holds. A refusal with a code still counts against them, and so
        does a query that ran out of time.
        """
        return (
            not _applies(CHILD_ENTRY, self.info)
            or isinstance(err, TapoKasaTimeoutError)
            or not isinstance(err, _UNANSWERED)
        )

    def _tell_children(self, *, answered: bool) -> None:
        """Tell the children of a hub whether it answered its latest state poll."""
        for child in self.children:
            child.hub_answers = answered

    async def _async_trigger_logs(
        self, queries: Mapping[str, TapoKasaRequest]
    ) -> dict[str, JsonObject | TapoKasaDeviceError]:
        """Relay reads of trigger logs to their children in one query of the events."""
        return await self.protocol.async_query_children(
            queries, priority=TapoKasaPriority.EVENT, timeout=SLOW_READ_TIMEOUT
        )

    async def _async_trigger_log(
        self, child_id: str, request: TapoKasaRequest
    ) -> TapoKasaTriggerPage | TapoKasaDeviceError | TapoKasaTimeoutError:
        """Read the trigger log of one child in a query of its own.

        A read that runs out of time gives its error in place of the page,
        for the caller to tell whether the hub answered for another child.
        """
        try:
            (outcome,) = (await self._async_trigger_logs({child_id: request})).values()
        except TapoKasaTimeoutError as err:
            return err
        return _trigger_outcome(outcome)

    def _keep(
        self,
        sent: Sequence[tuple[TapoKasaQuery, TapoKasaRequest]],
        outcomes: Sequence[JsonObject | TapoKasaDeviceError],
        now: float,
    ) -> None:
        """Store the answers of reads and count each read towards its hold.

        A read answered for at least one of its requests counts as answered.
        A read with a second form of its parameters that is not answered
        goes in its other form next time.
        """
        answered = self._store(sent, outcomes)
        for query in dict.fromkeys(query for query, _ in sent):
            self._record(query, query in answered, now)
            if query.fallback_params is not None and query not in answered:
                self._second_form.symmetric_difference_update({query})

    def _store(
        self,
        sent: Sequence[tuple[TapoKasaQuery, TapoKasaRequest]],
        outcomes: Sequence[JsonObject | TapoKasaDeviceError],
    ) -> set[TapoKasaQuery]:
        """Store the answers of reads and return the reads answered at least once.

        The ringtone settings of a chime are filed by doorbell, those of a
        doorbell whose request was refused keeping their previous value. An
        answer with nothing in it, to a read with a second form of its
        parameters, is no answer: the read keeps its previous result.
        """
        answered: set[TapoKasaQuery] = set()
        for (query, request), outcome in zip(sent, outcomes, strict=True):
            if isinstance(outcome, TapoKasaDeviceError) or (
                query.fallback_params is not None and _hollow(outcome)
            ):
                continue
            answered.add(query)
            self._values[query.key] = (
                self._values.get(query.key, {})
                | {self._alarm_owner(request, outcome): _normalise(outcome)}
                if query is CHIME_ALARMS
                else _normalise(outcome)
            )
        return answered

    def _record(self, query: TapoKasaQuery, answered: bool, now: float) -> None:
        """Count the outcome of a read towards its hold and its interval.

        An answer clears the count and sets when the read is due again. A
        refusal holds the read back; once the read is given up, its result
        leaves the snapshot.
        """
        if answered:
            self._answered.add(query)
            self._failures.pop(query, None)
            if query.interval is None:
                self._due.pop(query, None)
            else:
                self._due[query] = now + query.interval
            return
        self._failures[query] += 1
        self._due[query] = now + _hold(failures := self._failures[query])
        if failures >= _MAX_FAILURES:
            self._values.pop(query.key, None)
        if failures == _MAX_FAILURES:
            _LOGGER.debug("Read of %s given up after %s refusals", query.key, failures)

    def _variants(self, query: TapoKasaQuery) -> list[JsonObject | None]:
        """Return the parameters of each request a read takes in a refresh.

        The ringtone settings of a chime take one request per paired
        doorbell, and none without a doorbell. Any other read takes one
        request, in the form the device takes, which names the lenses when
        the camera has several and answers the read once per lens.
        """
        if query is CHIME_ALARMS:
            return [{MAC_ADDRESS: mac} for mac in self._macs]
        params = self._params(query)
        if len(self.lenses) < 2 or query not in LENS_QUERIES or not params:
            return [params]
        return [
            {
                module: as_object(selector) | {LENS_KEY: [*self.lenses]}
                for module, selector in params.items()
            }
        ]

    def _params(self, query: TapoKasaQuery) -> JsonObject | None:
        """Return the parameters of a read in the form it is sent in now."""
        return query.fallback_params if query in self._second_form else query.params

    def _alarm_owner(self, request: TapoKasaRequest, result: JsonObject) -> str:
        """Return the listed MAC address the ringtone settings of an answer belong to.

        An answer that names a paired doorbell belongs to that doorbell,
        however the address is written. Any other answer belongs to the
        doorbell the request was about.
        """
        asked: str = as_object(request.params)[MAC_ADDRESS]
        return next(
            (
                mac
                for mac in self._macs
                if (named := _mac(result.get(MAC_ADDRESS))) and _mac(mac) == named
            ),
            asked,
        )

    async def _async_list(
        self, query: TapoKasaQuery, key: str
    ) -> TapoKasaChildList | None:
        """Read a list of a hub in pages, None when it cannot be read.

        A list the device does not have, or whose first page fails, tells
        nothing about the children. Refused credentials are raised.
        """
        if not _applies(query, self.info):
            return None
        try:
            return await self.protocol.async_list(
                query.method, query.params or {}, key, priority=TapoKasaPriority.STATE
            )
        except TapoKasaAuthError:
            raise
        except (
            TapoKasaConnectionError,
            TapoKasaResponseError,
            TapoKasaDeviceError,
        ) as err:
            _LOGGER.debug("List of %s not read: %s", query.key, err)
            return None

    async def _async_general_list(self) -> TapoKasaChildList | None:
        """Read the cameras a camera hub lists apart from its child list.

        A list that is not read gives None. The list is a slow read of the
        hub, cut short by the time limit of slow reads and in turn with the
        slow reads of its other devices, so that a hub slow to answer it
        never delays its state poll: a list whose turn did not come in time
        is not read and stays due. A hub without the component of the list
        is not asked, and neither is one that refused it for good.

        A refusal of the method or of its parameters, whatever the code it
        comes with, in the answer of the method or at the top of the answer
        of the batch that carries it, before the hub answered the list
        since the connection was made or since its firmware or components
        last changed, is the refusal for good of a hub that does not have
        the list: it clears the hold of the failures before it, so that
        none is reported, and is logged once, at debug level, since it
        tells nothing wrong with the hub. A code at the top of the answer
        of the batch that tells a lost session is no refusal: the transport
        sends the read again on a new session, and a read that keeps
        getting it fails as a lost session. Every other failure, such a
        refusal from a hub that answered the list since included, any other
        refusal, a lost session, an answer cut at the time limit, a lost
        connection or an answer that cannot be used, one without the
        section of these cameras or whose list member is no list, holds the
        read back as any failed slow read of a device that answered its
        state poll, and is logged at debug level: the hub is asked again
        once the hold passed, and the list is not read meanwhile. A list
        read but not in full is logged at debug level by the request layer,
        as the child list is. Refused credentials are raised.
        """
        now = monotonic()
        if (
            not _applies(GENERAL_CAMERAS, self.info)
            or self._general_refused
            or self._due.get(GENERAL_CAMERAS, now) > now
        ):
            return None
        outcome: JsonObject | TapoKasaError
        try:
            (outcome,) = await self.protocol.async_query(
                [
                    TapoKasaRequest(
                        method=GENERAL_CAMERAS.method, params=GENERAL_CAMERAS.params
                    )
                ],
                priority=TapoKasaPriority.SLOW,
                timeout=SLOW_READ_TIMEOUT,
                owner=self.info.device_id,
            )
        except TapoKasaDroppedError:
            return None
        except TapoKasaAuthError:
            raise
        except (
            TapoKasaConnectionError,
            TapoKasaResponseError,
            TapoKasaDeviceError,
        ) as err:
            outcome = err
        if not isinstance(outcome, TapoKasaError):
            if (listed := general_list(outcome)) is not None:
                self._record(GENERAL_CAMERAS, True, now)
                return answered_list(
                    GENERAL_CAMERAS.method, listed.entries, complete=listed.complete
                )
            outcome = TapoKasaResponseError()
        if (
            isinstance(outcome, TapoKasaMethodError | TapoKasaInvalidParamsError)
            and GENERAL_CAMERAS not in self._answered
        ):
            self._general_refused = True
            self._failures.pop(GENERAL_CAMERAS, None)
            self._due.pop(GENERAL_CAMERAS, None)
            _LOGGER.debug(
                "Cameras listed apart not read (%s): the hub does not have the "
                "list, asked again at the next connection",
                outcome,
            )
            return None
        self._record(GENERAL_CAMERAS, False, now)
        _LOGGER.debug(
            "Cameras listed apart not read (%s): asked again in %s seconds",
            outcome,
            _hold(self._failures[GENERAL_CAMERAS]),
        )
        return None

    async def _async_read_components(
        self, query: TapoKasaQuery, concerned: Collection[str]
    ) -> bool:
        """Read and hand out the components of the children of a hub that lack them.

        The list is read when a child concerned has no components known: at
        once when no read before left it without them, else once the hold of
        the read has passed. A child the list leaves out, or holds without a
        component list, stays without components and is asked for again;
        each read that leaves one out counts as a refusal towards the hold,
        and so does a read that fails. Only the components of the children
        concerned are kept, so that a hub cannot make the client store those
        of any number of devices.

        The result tells whether the children may be added and removed: not
        while a child concerned still lacks its components and the latest
        read of the list, this one or one before it within the hold, was
        answered without any list to read, an answer that tells nothing of
        the children. A read that fails, or a list that leaves a child out,
        lets the children change, the child coming without components.
        """
        now = monotonic()
        if not (pending := set(concerned).difference(self._components)):
            return True
        if not pending <= self._uncomponented or self._due.get(query, now) <= now:
            read = await self._async_list(query, _KEY_CHILD_COMPONENTS)
            self._unlisted_components = read is not None and not (
                read.complete or read.entries
            )
            found = {
                device_id: _components(components)
                for entry in (() if read is None else read.entries)
                if isinstance(device_id := entry.get("device_id"), str)
                and device_id in concerned
                and isinstance(components := entry.get(_KEY_COMPONENT_LIST), list)
            }
            pending.difference_update(found)
            self._components |= found
            self._uncomponented = self._uncomponented.difference(found) | pending
            self._record(query, not pending, now)
            for child in self.children:
                if (
                    components := found.get(child.info.device_id)
                ) is not None and components != child.info.components:
                    child.info = replace(child.info, components=components)
        if pending and self._unlisted_components:
            _LOGGER.debug(
                "Component list of the children answered without the list, so the "
                "children are kept as they are"
            )
            return False
        return True

    def _relist(self, child: TapoKasaDevice, entry: JsonObject) -> bool:
        """Give a child the entry the hub lists it with.

        Return whether the firmware of the child changed. A sub-GHz device
        takes its identity from the entry too, since it has no identity
        read of its own, and so does a camera the hub lists apart from its
        child list. Such a camera is within reach as long as the hub lists
        it, since its entry is taken to tell nothing of its reach, which is
        unconfirmed.

        A malformed entry is skipped for that list: the child keeps the
        entry, identity and reach it had, so that one faulty answer neither
        renames it nor changes its state. A device whose state comes from
        its entry alone, a sub-GHz device or a camera listed apart, goes out
        of reach once it got as many malformed entries in a row as the
        lists without it that remove a missing child, rather than show
        readings that no longer come; a well-formed entry brings it back.
        """
        if not _usable(entry):
            child.malformed += 1
            if child.malformed >= self._removal_lists and (
                child.general or child.info.kind in SUB_GHZ_KINDS
            ):
                child.online = False
            return False
        child.malformed = 0
        changed = child.entry is not None and _firmware(child.entry) != _firmware(entry)
        child.entry, child.online = (
            _normalise(entry),
            child.general or _reachable(entry),
        )
        if (child.general or child.info.kind in SUB_GHZ_KINDS) and (
            renewed := _renewed(child.info, entry)
        ) != child.info:
            child.info = renewed
        return changed

    def _kind(self, entry: JsonObject) -> TapoKasaDeviceKind | None:
        """Return the kind of a device the hub lists.

        A category not driven gives None and is logged once.
        """
        if (kind := _child_kind(entry, self.info.dialect)) is None:
            log_unknown(
                _LOGGER,
                "Paired device of category %s left to the hub",
                entry.get("category"),
            )
        return kind

    def _camera_kind(self, entry: JsonObject) -> TapoKasaDeviceKind | None:
        """Return the kind of a camera the hub lists apart.

        The kind follows the family of the entry, as for a camera reached
        directly, and only a camera or a doorbell is driven; any other
        family gives None and is logged once.
        """
        if (
            kind := device_kind(
                _text(entry, "device_type") or "", TapoKasaDialect.CAMERA
            )
        ) in LENSED_KINDS:
            return kind
        log_unknown(
            _LOGGER,
            "Device of family %s listed apart by a hub left to the hub",
            entry.get("device_type"),
        )
        return None

    def _reconcile(
        self,
        listed: Mapping[str, JsonObject],
        adopted: Mapping[str, TapoKasaDeviceKind],
        *,
        general: bool = False,
    ) -> TapoKasaChildChanges[TapoKasaDevice]:
        """Add and remove children from a list read in full.

        The list is the child list, or with general the list of the cameras
        the hub lists apart, and only the children it lists are concerned. A
        child the list misses goes out of reach, and is removed once missing
        from enough lists in a row, or at once when it was unpaired here and
        no list held it since. The request layer then forgets what it learned
        of the batches the child takes. A camera listed apart that the child
        list adopts is replaced at once by the device relayed to, so that it
        is driven once and never goes without a device between two lists.
        """
        absent = self._general_absent if general else self._absent
        added = tuple(
            self._adopt(device_id, listed[device_id], kind, general=general)
            for device_id, kind in adopted.items()
        )
        removed: list[str] = []
        for child in self.children:
            if (
                child.general is not general
                or (device_id := child.info.device_id) in listed
            ):
                continue
            child.online = False
            absent[device_id] += 1
            if device_id in self._unpaired or absent[device_id] >= self._removal_lists:
                removed.append(device_id)
        for device_id in removed:
            del absent[device_id]
            self._unpaired.discard(device_id)
            self._components.pop(device_id, None)
            self._uncomponented.discard(device_id)
            self.protocol.forget(device_id)
        # The only device a list adopts under the identifier of a child is a
        # camera listed apart that the child list adopts.
        replaced = [
            device_id
            for child in self.children
            if (device_id := child.info.device_id) in adopted
        ]
        for device_id in replaced:
            self._general_absent.pop(device_id, None)
        gone = (*removed, *replaced)
        if added or gone:
            _LOGGER.debug(
                "%s adds %s devices and removes %s",
                "List of the cameras listed apart" if general else "Child list",
                len(added),
                len(gone),
            )
        self.children = (
            *(child for child in self.children if child.info.device_id not in gone),
            *added,
        )
        return TapoKasaChildChanges(added=added, removed=gone, complete=True)

    def _follow_general(
        self, apart: TapoKasaChildList | None
    ) -> TapoKasaChildChanges[TapoKasaDevice]:
        """Bring the cameras a hub lists apart in line with the latest list of them.

        Only the cameras the child list does not drive are concerned. Every
        one the list holds takes its entry, unless the entry is malformed,
        and starts its count of lists without it over. Only a list read in
        full adds the new cameras the client drives, as many as the hub may
        still pair and none from a malformed entry, and counts those it
        misses; it is then kept in the snapshot. A list that is not read,
        held back after a refusal among others, changes nothing but its
        count of lists not read in full. A hub that refused the list for
        good also puts every such camera out of reach, without counting a
        list against it, and its latest list leaves the snapshot.
        """
        general = {
            child.info.device_id: child for child in self.children if child.general
        }
        if self._general_refused:
            # A hub that no longer has the list tells nothing more of the
            # cameras it held: they go out of reach rather than show what
            # it said of them before, and that list leaves the snapshot, so
            # that no device is taken for one the hub still lists.
            self._values.pop(GENERAL_CAMERAS.key, None)
            for camera in general.values():
                camera.online = False
        relayed = {child.info.device_id for child in self.children if not child.general}
        cameras = {
            device_id: entry
            for entry in (() if apart is None else apart.entries)
            if (device_id := _child_id(entry)) is not None and device_id not in relayed
        }
        for device_id, entry in cameras.items():
            self._general_absent.pop(device_id, None)
            if (child := general.get(device_id)) is not None:
                self._relist(child, entry)
        if apart is None or not apart.complete:
            self._general_complete = False
            self._general_incomplete += 1
            return TapoKasaChildChanges(complete=False)
        self._general_complete, self._general_incomplete = True, 0
        self._values[GENERAL_CAMERAS.key] = nest(
            *GENERAL_LIST_PATH, value=_normalise([*apart.entries])
        )
        return self._reconcile(
            cameras,
            dict(
                islice(
                    (
                        (device_id, kind)
                        for device_id, entry in cameras.items()
                        if device_id not in general
                        and _usable(entry)
                        and (kind := self._camera_kind(entry)) is not None
                    ),
                    MAX_CHILDREN - len(self.children),
                )
            ),
            general=True,
        )

    def _adopt(
        self,
        device_id: str,
        entry: JsonObject,
        kind: TapoKasaDeviceKind,
        *,
        general: bool = False,
    ) -> TapoKasaDevice:
        """Build the device object of a device the hub lists for the first time.

        With general, the device is a camera the hub lists apart from its
        child list.
        """
        child = TapoKasaDevice(
            self.protocol,
            self.connection,
            _info(
                entry,
                TapoKasaDialect.SMART if kind in SUB_GHZ_KINDS else self.info.dialect,
                kind,
                components=self._components.get(device_id, {}),
                device_id=device_id,
                parent_id=self.info.device_id,
                category=_text(entry, "category"),
            ),
            general=general,
        )
        self._relist(child, entry)
        return child

    async def _async_scan_categories(self) -> tuple[str, ...]:
        """Return the categories a hub can pair, as its search takes them.

        A hub that does not tell them gets the default set of its vocabulary.
        """
        if _applies(query := _CATEGORY_READS[self.info.dialect], self.info):
            try:
                if categories := scan_categories(
                    await self._async_action(
                        TapoKasaRequest(method=query.method, params=query.params)
                    ),
                    self.info.dialect,
                ):
                    return categories
            except TapoKasaAuthError:
                raise
            except TapoKasaDeviceError as err:
                _LOGGER.debug("Categories to pair not read: %s", err)
        return (
            SCAN_CATEGORIES
            if self.info.dialect is TapoKasaDialect.SMART
            else _CAMERA_SCAN_CATEGORIES
        )

    async def _async_action(self, request: TapoKasaRequest) -> JsonObject:
        """Run a request of a user action on the device itself and return its result.

        The request goes before anything else waiting for the connection,
        within the time limit of writes. A read the action makes, such as
        the categories a hub pairs or the devices its search found, is
        attempted again like any read; any other request is sent once.
        """
        return await self.protocol.async_call(
            request.method,
            request.params,
            priority=TapoKasaPriority.WRITE,
            timeout=DEFAULT_TIMEOUT,
            write=not request.method.startswith(_READ_PREFIXES),
        )

    async def _async_send(
        self, method: str, motor: bool, send: Callable[[], Awaitable[JsonObject]]
    ) -> JsonObject:
        """Send a request, once more after stopping the patrol if the motor is busy.

        A request that is not a read is refused without any traffic when the
        hub lists the device out of reach. A write makes the read of the same
        name due, whether it succeeded or failed, since a device may run a
        write whose answer is lost or reports a failure: the read shows what
        the device holds. That read is left as it is while it is held back
        after a refusal, so that an action never shortens a hold. The start
        of an installation has its progress read at every refresh for a while.
        A camera a hub lists apart from its child list is sent nothing: the
        hub relays nothing to it, which raises TapoKasaMethodError.
        """
        if self.general:
            raise TapoKasaMethodError(method=method)
        if not self.online and not method.startswith(_READ_PREFIXES):
            raise TapoKasaChildOfflineError(method=method)
        try:
            result = await send()
        except TapoKasaDeviceError as err:
            if not motor or err.code != CODE_MOTOR_BUSY:
                raise
            await self.protocol.async_call(
                STOP_PATROL.method,
                STOP_PATROL.params,
                child_id=self._child_id,
                child_dialect=self._child_dialect,
                priority=TapoKasaPriority.WRITE,
                timeout=DEFAULT_TIMEOUT,
            )
            result = await send()
        finally:
            if method.startswith(_WRITE_PREFIX):
                read = _READ_PREFIX + method.removeprefix(_WRITE_PREFIX)
                for query in self._queries:
                    if query.method == read and query not in self._failures:
                        self._due.pop(query, None)
        if method == SMART_INSTALL.method:
            self._install_until = monotonic() + _INSTALL_WINDOW
        return result


async def async_connect(
    session: ClientSession,
    connection: TapoKasaConnection,
    credentials: TapoKasaCredentials,
    *,
    retries: int = DEFAULT_RETRIES,
    removal_lists: int = _REMOVAL_LISTS,
) -> TapoKasaDevice:
    """Open a device and return it with the devices paired with it.

    The session with the device is opened by the first request, which is the
    negotiation: one query for the identity, the components and, for a
    camera, the lenses. A hub then reads its child list and the components of
    its children, in pages. Refused credentials, an unreachable device, a
    refused identity read, a component read refused by a camera and a family
    that is not handled each raise their error of the client; a child list
    that cannot be read leaves the hub without children until a later
    refresh reads it. A hub removes a child missing from removal_lists
    complete lists in a row.

    The negotiation is attempted again up to retries times when it fails in
    a way another session can clear. Each attempt logs in again, so a caller
    that must present the credentials once passes 0. A device that cannot be
    opened, whatever the reason, has its transport closed before the error
    is raised, so that a setup tried again opens a fresh one.
    """
    dialect = connection.dialect
    protocol = TapoKasaProtocol(
        create_transport(session, connection, credentials), dialect
    )
    async with AsyncExitStack() as opening:
        opening.push_async_callback(protocol.async_close)
        values: dict[str, JsonObject] = {}
        for query, outcome in zip(
            queries := _NEGOTIATIONS[dialect],
            await protocol.async_query(
                [
                    TapoKasaRequest(method=query.method, params=query.params)
                    for query in queries
                ],
                retries=retries,
            ),
            strict=True,
        ):
            if not isinstance(outcome, TapoKasaDeviceError):
                values[query.key] = outcome
            elif query in _REQUIRED:
                raise outcome
        _, identity, path = _VOCABULARIES[dialect]
        device = TapoKasaDevice(
            protocol,
            connection,
            _info(
                as_object(_at(values[identity.key], path)),
                dialect,
                components=_components(_at(values, _COMPONENT_PATHS[dialect])),
            ),
            lenses=_lenses(values.get(LENSES.key, {})),
            macs=_paired(values, ()),
            values=values,
            removal_lists=removal_lists,
        )
        if device.info.kind is TapoKasaDeviceKind.HUB:
            await device.async_read_children()
        opening.pop_all()
    _LOGGER.debug(
        "Connected to a %s with %s paired devices",
        device.info.kind,
        len(device.children),
    )
    return device
