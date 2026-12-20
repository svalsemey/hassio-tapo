"""Device layer of the Tapo / Kasa client.

A device object stands for one camera, doorbell, hub or chime, or for one
camera paired with a hub. It is built by async_connect, which opens the
transport the connection parameters call for and negotiates with the device
in a single query: who it is, which components it has, how many lenses, and
which devices are paired with it. The answers decide once which reads of the
catalogue apply to the device.

A refresh is one query made of those reads and gives a snapshot: the identity
of the device and the result of every read that was answered. A read the
device refuses is left out of the snapshot, held back for a while that grows
with each consecutive refusal, and given up for good after enough of them, so
that a device is not asked for ever what it does not have. Only the identity
read is required: when it fails, the refresh fails.

Results are tidied before they are stored. Older firmware decorates its
sections with members whose name starts with a dot, which carry no state, and
a multi-lens camera answers some sections once per lens under another name:
both are reduced to the shape a current single-lens camera answers, with the
settings of the first lens.

The cameras paired with a hub are devices of their own that share the request
layer of the hub, which relays for them. The hub tells whether each of them
is reachable, and a write to one that is not is refused here, since the hub
would only refuse it after a long wait. Paired devices of any other category
are left to the hub.

A chime has its own vocabulary and its own reads. Its ringtone settings exist
once per paired doorbell and are read with one request per doorbell, each
answer being filed under the MAC address it belongs to.
"""

from base64 import b64decode
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping
from functools import partial, reduce
import logging
from string import hexdigits
from time import monotonic
from typing import Any, Final

from aiohttp import ClientSession

from .catalog import (
    CAMERA_QUERIES,
    CHILD_COMPONENTS,
    CHILD_DEVICES,
    CHILD_LIST_KEY,
    CHIME_ALARMS,
    CHIME_INFO,
    CHIME_PAIRS,
    CHIME_QUERIES,
    COMPONENTS,
    DEVICE_INFO,
    LENS_KEY,
    LENS_QUERIES,
    LENS_SUFFIX,
    LENSES,
)
from .const import CODE_MOTOR_BUSY, DEFAULT_RETRIES
from .errors import (
    TapoKasaChildOfflineError,
    TapoKasaDeviceError,
    TapoKasaResponseError,
    TapoKasaUnsupportedError,
)
from .models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    as_object,
)
from .protocol import TapoKasaProtocol
from .transport import create_transport

_LOGGER = logging.getLogger(__name__)

# Seconds a refused read is held back, multiplied by the number of refusals in
# a row.
_BACKOFF: Final = 30.0

# Refusals in a row after which a read is no longer sent to the device.
_MAX_FAILURES: Final = 10

# Category under which a hub lists the paired devices that are cameras or
# doorbells. Every other category belongs to another family of devices.
_CAMERA_CATEGORY: Final = "camera"

# Member of the component list of the children of a hub that holds the list
# itself.
_KEY_CHILD_COMPONENTS: Final = "child_component_list"

# Lens whose settings stand for the device in a snapshot.
_FIRST_LENS: Final = "1"

# Methods that move the pan and tilt motor, which the device refuses while a
# patrol is running.
_MOTOR_METHODS: Final = frozenset(
    {"motorMove", "motorMoveToPreset", "relativeMove", "cruiseMove", "manualCalibrate"}
)

# Module of a native request that moves the motor.
_MOTOR_MODULE: Final = "motor"

# Request that ends the patrol of the motor.
_STOP_PATROL: Final = TapoKasaRequest(
    method="cruiseStop", params={"motor": {"cruise_stop": {}}}
)

# For each dialect: the reads of a refresh, the read that carries the identity
# and the path of the identity inside its result.
_VOCABULARIES: Final[
    Mapping[
        TapoKasaDialect,
        tuple[tuple[TapoKasaQuery, ...], TapoKasaQuery, tuple[str, ...]],
    ]
] = {
    TapoKasaDialect.CAMERA: (
        CAMERA_QUERIES,
        DEVICE_INFO,
        ("device_info", "basic_info"),
    ),
    TapoKasaDialect.SMART: (CHIME_QUERIES, CHIME_INFO, ()),
}

# Reads of the negotiation, in the order they are sent, for each dialect. The
# child lists are asked to every device of the camera dialect: asking costs
# nothing more than a refusal, while waiting for the components to know
# whether to ask would take a second query.
_NEGOTIATIONS: Final[Mapping[TapoKasaDialect, tuple[TapoKasaQuery, ...]]] = {
    TapoKasaDialect.CAMERA: (
        DEVICE_INFO,
        COMPONENTS,
        LENSES,
        CHILD_DEVICES,
        CHILD_COMPONENTS,
    ),
    TapoKasaDialect.SMART: (CHIME_INFO, CHIME_PAIRS),
}

# Reads of the negotiation whose refusal fails the connection.
_REQUIRED: Final = frozenset({DEVICE_INFO, COMPONENTS, CHIME_INFO})


def _objects(value: object) -> Iterator[JsonObject]:
    """Iterate over the JSON objects of a JSON array, nothing for anything else."""
    return (
        (item for item in value if isinstance(item, dict))
        if isinstance(value, list)
        else iter(())
    )


def _member(value: JsonObject, key: str) -> JsonObject:
    """Return a member of a JSON object that is an object, empty otherwise."""
    return as_object(value.get(key))


def _text(data: JsonObject, *keys: str) -> str | None:
    """Return the first non-empty text found under one of several members."""
    return next(
        (value for key in keys if isinstance(value := data.get(key), str) and value),
        None,
    )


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
    them back. The default stands in when the list was not read.
    """
    return (
        tuple(mac for mac in macs if isinstance(mac, str))
        if isinstance(macs := values.get(CHIME_PAIRS.key, {}).get("mac_list"), list)
        else default
    )


def decode_text(text: str) -> str:
    """Return a text a device sends as Base64 of UTF-8, as it is when it is not.

    Chimes encode their name this way and cameras the name of their wireless
    network, while other answers carry the same members in clear.
    """
    try:
        return b64decode(text, validate=True).decode()
    except ValueError:
        return text


def _components(value: object) -> dict[str, int]:
    """Return the components of a list of components, as name -> version.

    Entries in the vocabulary of another family of devices have other members
    and are left out.
    """
    return {
        name: version
        for item in _objects(value)
        if isinstance(name := item.get("name"), str)
        and type(version := item.get("version")) is int
    }


def _lenses(result: JsonObject) -> tuple[int, ...]:
    """Return the lens numbers a camera lists, whether or not it wraps each lens."""
    return tuple(
        lens
        for item in _objects(_member(result, "system").get("chn_info"))
        for holder in (item, *item.values())
        if type(lens := as_object(holder).get(LENS_KEY)) is int
    )


def device_kind(device_type: str, dialect: TapoKasaDialect) -> TapoKasaDeviceKind:
    """Return the kind of device a family name stands for in a dialect.

    In the camera dialect anything that is neither a hub nor a doorbell is a
    camera. In the other dialect only the chime is handled: any other family
    raises TapoKasaUnsupportedError, so that a device the client does not
    drive can be turned down from its identification alone.
    """
    family = device_type.upper()
    if dialect is TapoKasaDialect.SMART:
        if "CHIME" not in family:
            raise TapoKasaUnsupportedError
        return TapoKasaDeviceKind.CHIME
    if family.endswith("HUB"):
        return TapoKasaDeviceKind.HUB
    return (
        TapoKasaDeviceKind.DOORBELL
        if "DOORBELL" in family
        else TapoKasaDeviceKind.CAMERA
    )


def _info(
    data: JsonObject,
    dialect: TapoKasaDialect,
    *,
    components: Mapping[str, int],
    known: TapoKasaDeviceInfo | None = None,
    parent_id: str | None = None,
) -> TapoKasaDeviceInfo:
    """Build the identity of a device from what it, or its hub, says about it.

    The same facts come under different member names from a camera, from the
    list of a hub and from a chime, and the name of a chime is encoded. The
    identifier, the kind and the parent of a device that is already known are
    kept, since they are what the device is addressed and set up by.
    """
    if (
        device_id := known.device_id if known else _text(data, "dev_id", "device_id")
    ) is None:
        raise TapoKasaResponseError
    model = _text(data, "device_model", "model") or ""
    device_type = _text(data, "device_type", "type") or ""
    return TapoKasaDeviceInfo(
        device_id=device_id,
        mac=_mac(data.get("mac")),
        model=model,
        name=_text(data, "device_alias", "alias")
        or decode_text(_text(data, "nickname") or "")
        or model,
        device_type=device_type,
        kind=known.kind if known else device_kind(device_type, dialect),
        hw_version=_text(data, "hw_version", "hw_ver"),
        sw_version=_text(data, "sw_version", "sw_ver", "fw_ver"),
        parent_id=known.parent_id if known else parent_id,
        battery_powered="battery" in components
        or "battery_percent" in data
        or str(data.get("power")).upper() == "BATTERY",
        components=components,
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
            item.get(_FIRST_LENS, next(iter(item.values()), {})) if per_lens else item
        )
        for key, item in value.items()
        if not key.startswith(".")
        for per_lens in (key.endswith(LENS_SUFFIX) and isinstance(item, dict),)
    }


def _applies(query: TapoKasaQuery, info: TapoKasaDeviceInfo) -> bool:
    """Tell whether a read of the catalogue is sent to a device."""
    return (
        (query.children if info.parent_id else query.root)
        and (query.kinds is None or info.kind in query.kinds)
        and (query.component is None or query.component in info.components)
    )


def _camera_children(
    entries: list[JsonObject],
    components: list[JsonObject] | None,
    known: Collection[str],
) -> tuple[list[JsonObject], list[JsonObject]]:
    """Return the cameras among the devices a hub lists, with their components.

    A paired device counts when it is listed as a camera and has an entry in
    the list of components. When the hub gave no list of components at all,
    which some do now and then, the cameras already known stand in for it, so
    that none appears or disappears on that account.
    """
    listed = (
        known
        if components is None
        else {entry.get("device_id") for entry in components}
    )
    children = [
        entry
        for entry in entries
        if entry.get("category") == _CAMERA_CATEGORY
        and isinstance(device_id := entry.get("device_id"), str)
        and device_id in listed
    ]
    ids = {entry["device_id"] for entry in children}
    return children, [
        entry for entry in components or () if entry.get("device_id") in ids
    ]


async def _async_whole_list(
    protocol: TapoKasaProtocol, query: TapoKasaQuery, page: JsonObject, key: str
) -> list[JsonObject]:
    """Return the whole list of which a query brought the first page.

    The list is only read again, page by page, when the device announces
    more elements than the first page holds.
    """
    items = [*_objects(page.get(key))]
    return (
        await protocol.async_list(query.method, query.params or {}, key)
        if isinstance(total := page.get("sum"), int) and len(items) < total
        else items
    )


async def _async_child_lists(
    protocol: TapoKasaProtocol, values: Mapping[str, JsonObject], known: Collection[str]
) -> tuple[list[JsonObject], list[JsonObject]] | None:
    """Return the cameras a hub lists and their components, None without a list."""
    if (page := values.get(CHILD_DEVICES.key)) is None:
        return None
    return _camera_children(
        await _async_whole_list(protocol, CHILD_DEVICES, page, CHILD_LIST_KEY),
        await _async_whole_list(
            protocol, CHILD_COMPONENTS, components, _KEY_CHILD_COMPONENTS
        )
        if _KEY_CHILD_COMPONENTS in (components := values.get(CHILD_COMPONENTS.key, {}))
        else None,
        known,
    )


class TapoKasaDevice:
    """One device, reached directly or through the hub it is paired with.

    The identity is replaced at every refresh. The children of a hub are set
    when the hub is connected and stay the same objects afterwards: a hub
    whose list of paired cameras changes has to be connected again.
    """

    def __init__(
        self,
        protocol: TapoKasaProtocol,
        connection: TapoKasaConnection,
        info: TapoKasaDeviceInfo,
        *,
        lenses: tuple[int, ...] = (),
        macs: tuple[str, ...] = (),
    ) -> None:
        """Bind the device to its request layer and select the reads it gets.

        The lenses are the lens numbers of a multi-lens camera and the MAC
        addresses are those of the doorbells paired with a chime.
        """
        self.protocol = protocol
        self.connection = connection
        self.info = info
        self.children: tuple[TapoKasaDevice, ...] = ()
        self.lenses = lenses
        # Whether the hub reports the device reachable; a device reached
        # directly always is, as far as this attribute goes.
        self.online = True
        self._macs = macs
        self._child_id = info.device_id if info.parent_id else None
        queries, self._identity, self._identity_path = _VOCABULARIES[connection.dialect]
        self._queries = [query for query in queries if _applies(query, info)]
        self._failures: Counter[TapoKasaQuery] = Counter()
        self._held: dict[TapoKasaQuery, float] = {}

    async def async_refresh(self) -> TapoKasaSnapshot:
        """Read the device once and return its identity and the answered reads.

        The reads go in one query, relayed by the hub for a child. A refused
        identity read raises the error of the device, and so does any failure
        of the query as a whole. A hub also brings its list of paired cameras
        up to date, which can take further requests when the list is long.
        """
        now = monotonic()
        sent = [
            (query, TapoKasaRequest(method=query.method, params=params))
            for query in self._queries
            if self._held.get(query, 0.0) <= now
            for params in self._variants(query)
        ]
        values: dict[str, JsonObject] = {}
        for (query, request), outcome in zip(
            sent,
            await self.protocol.async_query(
                [request for _, request in sent], child_id=self._child_id
            ),
            strict=True,
        ):
            if isinstance(outcome, TapoKasaDeviceError):
                if query is self._identity:
                    raise outcome
            elif query is CHIME_ALARMS:
                values.setdefault(query.key, {})[
                    self._alarm_owner(request, outcome)
                ] = _normalise(outcome)
            else:
                values[query.key] = _normalise(outcome)
        for query in dict.fromkeys(query for query, _ in sent):
            self._record(query, query.key in values, now)
        self.info = _info(
            reduce(_member, self._identity_path, values[self._identity.key]),
            self.connection.dialect,
            components=self.info.components,
            known=self.info,
        )
        self._macs = _paired(values, self._macs)
        if (
            lists := await _async_child_lists(
                self.protocol, values, {child.info.device_id for child in self.children}
            )
        ) is not None:
            entries, _ = lists
            # A list read over several pages comes as the device wrote it.
            values[CHILD_DEVICES.key] = {CHILD_LIST_KEY: _normalise(entries)}
            reachable = {
                entry["device_id"]: entry.get("online") is not False
                for entry in entries
            }
            for child in self.children:
                child.online = reachable.get(child.info.device_id, False)
        # The components of the children only serve to select them.
        values.pop(CHILD_COMPONENTS.key, None)
        return TapoKasaSnapshot(info=self.info, values=values)

    async def async_call(
        self, method: str, params: JsonObject | None = None
    ) -> JsonObject:
        """Run one method on the device and return its result.

        The error the device answers is raised. A move of the motor refused
        because a patrol is running is sent again once the patrol is stopped.
        """
        return await self._async_send(
            method,
            method in _MOTOR_METHODS,
            partial(self.protocol.async_call, method, params, child_id=self._child_id),
        )

    async def async_native(self, verb: str, payload: JsonObject) -> JsonObject:
        """Run a get, set or do request of the camera dialect on the device.

        The payload holds the modules that sit next to the verb. The same
        rule as for a method applies to a request that moves the motor.
        """
        return await self._async_send(
            verb,
            verb == "do" and _MOTOR_MODULE in payload,
            partial(self.protocol.async_native, verb, payload, child_id=self._child_id),
        )

    async def async_close(self) -> None:
        """Close the connection of a device reached directly.

        A child has none of its own: closing it leaves the connection of its
        hub alone.
        """
        if self._child_id is None:
            await self.protocol.async_close()

    def _variants(self, query: TapoKasaQuery) -> list[JsonObject | None]:
        """Return the parameters of each request a read takes in a refresh.

        The ringtone settings of a chime take one request per paired
        doorbell, and none without a doorbell. Any other read takes one
        request, which names the lenses when the camera has several and
        answers the read once per lens.
        """
        if query is CHIME_ALARMS:
            return [{"mac": mac} for mac in self._macs]
        if len(self.lenses) < 2 or query not in LENS_QUERIES or not query.params:
            return [query.params]
        return [
            {
                module: as_object(selector) | {LENS_KEY: [*self.lenses]}
                for module, selector in query.params.items()
            }
        ]

    def _alarm_owner(self, request: TapoKasaRequest, result: JsonObject) -> str:
        """Return the listed MAC address the ringtone settings of an answer belong to.

        An answer that names a paired doorbell belongs to that doorbell,
        however the address is written. Any other answer belongs to the
        doorbell the request was about.
        """
        asked: str = as_object(request.params)["mac"]
        return next(
            (
                mac
                for mac in self._macs
                if (named := _mac(result.get("mac"))) and _mac(mac) == named
            ),
            asked,
        )

    def _record(self, query: TapoKasaQuery, answered: bool, now: float) -> None:
        """Count the outcome of a read towards its hold and its removal.

        An answer clears the count. The identity read is not concerned: its
        refusal fails the refresh before anything is counted.
        """
        if answered:
            self._failures.pop(query, None)
            self._held.pop(query, None)
            return
        self._failures[query] += 1
        if (failures := self._failures[query]) < _MAX_FAILURES:
            self._held[query] = now + _BACKOFF * failures
            return
        self._queries.remove(query)
        _LOGGER.debug("Read of %s given up after %s refusals", query.key, failures)

    async def _async_send(
        self, method: str, motor: bool, send: Callable[[], Awaitable[JsonObject]]
    ) -> JsonObject:
        """Send a request, once more after stopping the patrol if the motor is busy.

        A request that is not a read is refused without any traffic when the
        hub reports the child unreachable.
        """
        if not self.online and not method.startswith("get"):
            raise TapoKasaChildOfflineError(method=method)
        try:
            return await send()
        except TapoKasaDeviceError as err:
            if not motor or err.code != CODE_MOTOR_BUSY:
                raise
        await self.protocol.async_call(
            _STOP_PATROL.method, _STOP_PATROL.params, child_id=self._child_id
        )
        return await send()


async def async_connect(
    session: ClientSession,
    connection: TapoKasaConnection,
    credentials: TapoKasaCredentials,
    *,
    retries: int = DEFAULT_RETRIES,
) -> TapoKasaDevice:
    """Open a device and return it with the cameras paired with it.

    The session with the device is opened by the first request, which is the
    negotiation: one query for the identity, the components, the lenses and
    the paired devices, of which a long list takes further requests. Refused
    credentials, an unreachable device, a refused identity or component read
    and a family that is not handled each raise their error of the client.

    The negotiation is attempted again up to retries times when it fails in
    a way another session can clear. Each attempt logs in again, so a caller
    that must present the credentials once passes 0.
    """
    dialect = connection.dialect
    protocol = TapoKasaProtocol(
        create_transport(session, connection, credentials), dialect
    )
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
            reduce(_member, path, values[identity.key]),
            dialect,
            components=_components(
                reduce(_member, (COMPONENTS.key, "app_component"), values).get(
                    "app_component_list"
                )
            ),
        ),
        lenses=_lenses(values.get(LENSES.key, {})),
        macs=_paired(values, ()),
    )
    if (
        device.info.kind is TapoKasaDeviceKind.HUB
        and (lists := await _async_child_lists(protocol, values, ())) is not None
    ):
        entries, components = lists
        maps = {
            entry["device_id"]: _components(entry.get("component_list"))
            for entry in components
        }
        device.children = tuple(
            TapoKasaDevice(
                protocol,
                connection,
                _info(
                    entry,
                    dialect,
                    components=maps[entry["device_id"]],
                    parent_id=device.info.device_id,
                ),
            )
            for entry in entries
        )
        for child, entry in zip(device.children, entries, strict=True):
            child.online = entry.get("online") is not False
    _LOGGER.debug(
        "Connected to a %s with %s paired cameras",
        device.info.kind,
        len(device.children),
    )
    return device
