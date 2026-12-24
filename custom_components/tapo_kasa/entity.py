"""Base entity shared by the Tapo / Kasa platforms.

Every entity shows one value of the snapshot its coordinator publishes: the
description of the entity names the read of the catalogue that brings the
value, the path of the value inside the result of that read, and how a
derived value is computed from it. Entities copy their state into `_attr_*`
attributes when they are created and on every coordinator update, through
the single hook a platform overrides.

Most entities exist once per device. Some exist once per member of a
collection the device reports: the doorbells paired with a chime, the lenses
of a multi-lens camera beyond the first, the presets of a pan and tilt
camera. Their description names the function that lists the members, each
with the name it is shown with, and the path of their value holds the
MEMBER marker where the member goes. Such an entity keeps its member for
life, takes its identifier into its unique id, the MAC address of a doorbell
in the form Home Assistant identifies devices by, and its name into the
placeholders of its translated name, and is unavailable while the device no
longer lists it.

Entities are created on demand. A platform hands its descriptions to
async_track_entities, which builds, for each device of the config entry, the
entities whose value the device reports and whose capability tests agree,
and keeps watching for the others after every refresh: a battery powered
camera that sleeps through the setup gets its entities when it wakes up, and
a doorbell paired later gets its own, each of them once. A device paired
with a hub while the entry runs gets its entities once its coordinator
exists, which the coordinator of the hub announces by a dispatcher signal.
The capability tests of a description come in a fixed order: the kinds of
device it is meant for, the component the device must have, then its own
test.

Each entity listens to its coordinator with the read of its value as
context, so that the coordinator knows which reads its enabled entities
need. The unit of a value can come from the device, such as the temperature
unit a sensor is set to, through a function of the description. Event
entities fed by the trigger log of a paired device describe how the name of
each entry maps to an event type and which attributes the event carries.

An entity is unavailable while its coordinator fails, while the device no
longer reports its value or its member, and, for a device paired with a hub,
while the hub reports it out of reach or does not answer itself. An entity
whose description tells when the device can use its value is also
unavailable while the device cannot.

Some entities keep a parameter of the actions of other entities of their
device, such as the step of the moves of the pan and tilt motor, and send
nothing to the device: the coordinator of the device keeps the value for
the actions, while the entity exists.

The helpers that read a snapshot the same way for several platforms live
here too: whether the device is reached through a hub, whether privacy mode
masks the lens, whether a camera has a white lamp of its own, which lens the
settings of a multi-lens camera are written for, how a whole number the
wire spells as digits is read, which of them tells a time in Unix seconds,
which JSON numbers are measurements, and which states a radiator valve
lists, which every entity of the valve reads alike so that an unknown state
is logged once whichever entity reads it first. So does the read of one
query on demand, for a write that depends on the latest state of the device.
An entity that offers options from a list the device sends, such as sounds
or presets, offers a bounded number of them, each of a bounded length, since
Home Assistant stores the options and sends them with every state.

Nothing is assumed after a write: the request is sent, then the device is
read again and the entity shows what the device answers. A value of the
entry a hub lists a paired device with is read again by the refresh of the
hub, which alone reads that list. A write is sent the way the description
of an entity tells, by a single helper whatever the platform; a setting the
device takes back only within the whole object it belongs to is written
with that object, read again just before the write so that no member
changed meanwhile is set back. A device that applies a setting late is read
once more after a delay, which an entity can also plan for itself, and a
write that changes no setting, such as a move of the pan and tilt motor, is
not followed by a read. A write relayed to a device a hub pairs may be
reported as failed and be applied all the same, as relayed writes sent in
quick succession, or whose answer is lost on the way back, are known to be:
the device is then read at once, through the list of its hub for a value
the hub lists, and the failure is only raised when the read does not hold
every value written, or already did before the write, which leaves nothing
to tell that the write took effect. A write is never sent twice. A failure
of the client becomes a translated error, refused credentials start the
reauthentication of the config entry, and a device that changed its login
scheme has its entry reloaded. A read planned after a delay runs as a task
of the config entry, which its unload cancels. The writes of a whole object
to one device run one after the other, each from the read of the object to
the end of the write, so that two entities writing members of one object at
once do not set back each other's.
"""

from collections.abc import Awaitable, Callable, Collection, Mapping
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from itertools import islice
import logging
from math import isfinite
import re
from typing import Any, Final, override

from homeassistant.components.event import EventEntityDescription
from homeassistant.const import MAX_LENGTH_STATE_STATE, UnitOfTemperature
from homeassistant.core import CALLBACK_TYPE, HassJob, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .client import (
    JsonObject,
    TapoKasaDeviceKind,
    TapoKasaError,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    TapoKasaTemperatureUnit,
    TapoKasaTriggerLog,
    TapoKasaTrvState,
    as_object,
    as_objects,
    as_text,
    catalog,
    log_unknown,
)
from .const import DOMAIN, SIGNAL_NEW_DEVICE, TapoKasaParameter
from .coordinator import (
    TapoKasaConfigEntry,
    TapoKasaCoordinator,
    credentials_refused,
    mac_identifier,
)

_LOGGER = logging.getLogger(__name__)

# Marker of a path that stands for the identifier of the member an entity
# belongs to. No member of a device answer is spelled this way.
MEMBER: Final = "{member}"

# Placeholder of a translated entity name that receives the name of the
# member the entity belongs to.
MEMBER_PLACEHOLDER: Final = "member"

# Whole number as a text, which some firmware sends in place of a JSON
# integer. Only ASCII digits: int() would also take spaces, underscores and
# digits of other scripts. Eighteen digits hold any number a device reports
# and keep int() below the length of text it refuses to convert.
_INTEGER: Final = re.compile(r"[+-]?[0-9]{1,18}")

# Most options an entity offers from a list a device sends, and most
# characters of each. A device lists a score of sounds at most, and fewer
# presets, messages or music tracks, each named in a few words, while the
# options of an entity are sent with every state it writes, and those of a
# select are stored in the entity registry as well: only a faulty or a
# hostile device sends more, which is cut. An option longer than a state
# holds could never be shown as one.
_MOST_OPTIONS: Final = 64
_LONGEST_OPTION: Final = MAX_LENGTH_STATE_STATE

# Temperature unit a device is set to -> the unit Home Assistant shows.
_TEMPERATURE_UNITS: Final = {
    TapoKasaTemperatureUnit.CELSIUS: UnitOfTemperature.CELSIUS,
    TapoKasaTemperatureUnit.FAHRENHEIT: UnitOfTemperature.FAHRENHEIT,
}


def integer(value: Any) -> int | None:
    """Return a whole number sent as a JSON integer or as a text, None otherwise.

    A boolean is a JSON true or false, not a number, even though Python
    counts it as one.
    """
    if isinstance(value, str) and _INTEGER.fullmatch(value):
        return int(value)
    return value if type(value) is int else None


def whole_number(value: Any) -> int | None:
    """Return a whole number of zero or more, None for anything else.

    No setting a device keeps as a count, a level or a code goes below
    zero, so a negative number stands for none.
    """
    return None if (number := integer(value)) is None or number < 0 else number


def unix_seconds(value: Any) -> int | None:
    """Return a time a device reports in Unix seconds, None when it tells none.

    Devices report 0, or an empty text, while they know no time, and a time
    past the latest one a device is taken to report is corrupt: no date of
    Python holds it.
    """
    return (
        seconds
        if (seconds := integer(value)) is not None
        and 0 < seconds <= catalog.LATEST_TIMESTAMP
        else None
    )


def measurement(value: Any) -> float | None:
    """Return a measurement sent as a JSON number, None for anything else.

    A boolean is a JSON true or false, not a number, even though Python
    counts it as one. The JSON parser also takes NaN, the infinities and
    integers too large for a float, which no device measures and on which
    isfinite raises.
    """
    if type(value) is int or type(value) is float:
        with suppress(OverflowError):
            if isfinite(value):
                return value
    return None


def is_child(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device is reached through a hub."""
    return snapshot.info.parent_id is not None


def is_root(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device is reached directly rather than through a hub."""
    return snapshot.info.parent_id is None


def temperature_unit(snapshot: TapoKasaSnapshot) -> str | None:
    """Return the unit of the temperatures a paired device reports, None if unknown.

    A sensor or a valve reports its temperatures, and takes the ones it is
    set to, in the unit chosen for it, which the entry its hub lists it with
    tells. The unit is compared rather than looked up, since the device may
    answer any JSON value in its place, a list or an object included.
    """
    unit: object = snapshot.get(catalog.CHILD_ENTRY, catalog.TEMPERATURE_UNIT)
    return next(
        (shown for known, shown in _TEMPERATURE_UNITS.items() if known == unit), None
    )


def has_temperature_unit(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a paired device tells the unit of its temperatures."""
    return temperature_unit(snapshot) is not None


def valve_states(value: Any) -> frozenset[TapoKasaTrvState] | None:
    """Return the states a radiator valve lists itself in, None without a list.

    An item of the list that is no state known here is left out, and logged
    once at debug level, in a form that tells its type: a later firmware may
    list a state no earlier firmware knew. The thermostat, the state sensor
    and the binary sensors of a valve all read its states here, so that they
    know the same ones and log an unknown one with the same message, which
    the log of unknown values then holds once.
    """
    if not isinstance(value, list):
        return None
    for unknown in (state for state in value if state not in TapoKasaTrvState):
        log_unknown(_LOGGER, "Unknown valve state reported, ignored: %s", repr(unknown))
    return frozenset(
        TapoKasaTrvState(state) for state in value if state in TapoKasaTrvState
    )


def privacy_off(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether the lens of a camera is unmasked, which its motor needs.

    Privacy mode masks the lens and forbids every move of the motor.
    """
    enabled: object = snapshot.get(
        catalog.LENS_MASK, "lens_mask", "lens_mask_info", "enabled"
    )
    return enabled != "on"


def has_white_lamp(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a camera has a white lamp of its own.

    Cameras without a white lamp answer its reads too, so only the component
    or the lamps listed by the night vision capability tell: one model has
    the lamp without announcing the component. A floodlight camera lists its
    floodlight there as a white lamp, which is driven by the floodlight
    module, not by the white lamp settings.
    """
    components = snapshot.info.components
    lamps = snapshot.get(
        catalog.NIGHT_VISION_CAPABILITY,
        "image_capability",
        "supplement_lamp",
        "supplement_lamp_type",
    )
    return "whiteLamp" in components or (
        "floodlight" not in components
        and isinstance(lamps, list)
        and "white_lamp" in lamps
    )


def _main_of(lenses: tuple[int, ...]) -> int | None:
    """Return the lens that stands for a camera, None when it lists none.

    It is the lens whose settings the snapshot holds: the main lens of the
    catalogue when the camera lists it, otherwise the first lens listed.
    """
    return (
        catalog.MAIN_LENS if catalog.MAIN_LENS in lenses else next(iter(lenses), None)
    )


def main_lens(lenses: tuple[int, ...]) -> int | None:
    """Return the lens the settings of a multi-lens camera are written for.

    A camera with a single lens has its settings written without any lens,
    hence None.
    """
    return _main_of(lenses) if len(lenses) > 1 else None


def _resolve(path: tuple[str, ...], member: str | None) -> tuple[str, ...]:
    """Return a path with the member in place of its marker, if there is one."""
    return tuple(
        member if step == MEMBER and member is not None else step for step in path
    )


def chime_doorbells(snapshot: TapoKasaSnapshot) -> Mapping[str, str]:
    """Return the doorbells whose ringtone settings a chime reports.

    Each doorbell is identified by its MAC address as the chime writes it,
    which is the form the chime expects back, and named by its position in
    the pair list of the chime, starting at 1, since the chime knows no other
    name for it. The position does not depend on which doorbells answered.
    Without a pair list, the order of the settings stands in for it.
    """
    alarms = snapshot.get(catalog.CHIME_ALARMS) or {}
    pairs = snapshot.get(catalog.CHIME_PAIRS, catalog.PAIR_LIST_KEY)
    return {
        mac: str(position)
        for position, mac in enumerate(pairs if isinstance(pairs, list) else alarms, 1)
        if isinstance(mac, str) and mac in alarms
    }


# Functions that list the members of a device known by the MAC address of
# another device, which the unique ids of their entities take in the form
# Home Assistant identifies devices by.
_MAC_MEMBERS: Final = frozenset({chime_doorbells})


def _lens_name(entry: JsonObject, lens: int) -> str:
    """Return the name given to a lens, its number when it has none."""
    return (
        as_text(entry.get("chn_alias")) or as_text(entry.get("chn_name")) or str(lens)
    )


def secondary_lenses(snapshot: TapoKasaSnapshot) -> Mapping[str, str]:
    """Return the lenses of a multi-lens camera beyond its main lens.

    The settings of a multi-lens camera address its main lens, which stands
    for the device. Each other lens is identified by its number as text and
    named by the name given to it. A camera lists each lens either as it is
    or wrapped in an object of its own.
    """
    entries = [
        (lens, entry)
        for item in as_objects(snapshot.get(catalog.LENSES, "system", "chn_info"))
        for entry in (item, *item.values())
        if isinstance(entry, dict) and type(lens := entry.get(catalog.LENS_KEY)) is int
    ]
    main = _main_of(tuple(lens for lens, _ in entries))
    return {
        str(lens): _lens_name(entry, lens) for lens, entry in entries if lens != main
    }


def presets(snapshot: TapoKasaSnapshot) -> Mapping[str, str]:
    """Return the presets of a pan and tilt camera, by identifier, with their name.

    The camera answers its presets as parallel lists of identifiers and
    names.
    """
    identifiers, names = (
        snapshot.get(catalog.PRESETS, *catalog.PRESET_LIST, field)
        for field in ("id", "name")
    )
    return (
        {
            identifier: name
            for identifier, name in zip(identifiers, names, strict=False)
            if isinstance(identifier, str) and isinstance(name, str)
        }
        if isinstance(identifiers, list) and isinstance(names, list)
        else {}
    )


async def async_execute[ResultT](
    coordinator: TapoKasaCoordinator, exchange: Awaitable[ResultT]
) -> ResultT:
    """Await an exchange with a device and translate its failure.

    Any failure of the client is raised as a translated error, as the
    coordinator translates it for its device. Refused credentials also start
    the reauthentication of the config entry, and a device that changed its
    login scheme has its entry reloaded.
    """
    try:
        return await exchange
    except TapoKasaError as err:
        coordinator.async_handle_failure(err)
        if credentials_refused(err):
            coordinator.config_entry.async_start_reauth_if_available(coordinator.hass)
        raise HomeAssistantError(**coordinator.failure_translation(err)) from err


def _holds(read: object, written: object) -> bool:
    """Tell whether a value read holds a value written, every member of an object.

    An object holds the members written at every depth, whatever other
    members it has; any other value equals the value written.
    """
    if isinstance(written, dict):
        return isinstance(read, dict) and all(
            key in read and _holds(read[key], value) for key, value in written.items()
        )
    return read == written


async def async_read(
    coordinator: TapoKasaCoordinator, query: TapoKasaQuery
) -> TapoKasaSnapshot:
    """Read one query of the device of a coordinator now, as a snapshot.

    The snapshot holds that read alone, for a write that depends on the
    state of the device at the time of the write rather than on the latest
    refresh.
    """
    return TapoKasaSnapshot(
        info=coordinator.device.info,
        values={
            query.key: await async_execute(
                coordinator, coordinator.device.async_call(query.method, query.params)
            )
        },
    )


@dataclass(frozen=True, kw_only=True)
class TapoKasaEntityDescription(EntityDescription):
    """Describe an entity that shows one value of a snapshot.

    The query is the read of the catalogue that brings the value and the path
    leads to the value inside the result of that read; an empty path stands
    for the whole result. value_fn turns the value read into the one the
    entity shows, and is not called when the value is not reported.

    The entity exists once the value is reported, the device is of one of
    the kinds, when they are named, the device has the component, when one
    is named, and exists_fn agrees, when given: these settle what the
    presence of the value does not, such as a field inside the answer.

    With members_fn, the entity exists once per member that function lists
    in a snapshot, as identifier -> name, and the path holds MEMBER where the
    identifier of the member goes.

    available_fn, when given, tells whether the device can use the value
    now, beyond reporting it: the entity is unavailable while it cannot.

    unit_fn, when given, tells the unit of the value from the snapshot, for
    a device that reports its values in the unit it is set to.
    """

    query: TapoKasaQuery
    path: tuple[str, ...] = ()
    kinds: frozenset[TapoKasaDeviceKind] | None = None
    component: str | None = None
    exists_fn: Callable[[TapoKasaSnapshot], bool] | None = None
    value_fn: Callable[[Any], Any] | None = None
    members_fn: Callable[[TapoKasaSnapshot], Mapping[str, str]] | None = None
    available_fn: Callable[[TapoKasaSnapshot], bool] | None = None
    unit_fn: Callable[[TapoKasaSnapshot], str | None] | None = None

    def read(self, snapshot: TapoKasaSnapshot, member: str | None = None) -> Any:
        """Return the raw value of the entity in a snapshot, None when not reported."""
        return snapshot.get(self.query, *_resolve(self.path, member))

    def value(self, snapshot: TapoKasaSnapshot, member: str | None = None) -> Any:
        """Return the value the entity shows, None when not reported."""
        if (raw := self.read(snapshot, member)) is None or self.value_fn is None:
            return raw
        return self.value_fn(raw)

    def members(self, snapshot: TapoKasaSnapshot) -> tuple[str | None, ...]:
        """Return the members the entity exists for, a single None without members."""
        return (None,) if self.members_fn is None else (*self.members_fn(snapshot),)

    def member_id(self, member: str) -> str:
        """Return what a member gives the unique id of its entity.

        A member known by the MAC address of a device gives the address in
        the form Home Assistant identifies devices by, whichever form the
        device writes it in, which stays the member the device is read and
        written with. Any other member gives itself.
        """
        return mac_identifier(member) if self.members_fn in _MAC_MEMBERS else member

    def applies(self, snapshot: TapoKasaSnapshot) -> bool:
        """Tell whether the kind and capabilities of a device call for the entity."""
        return (
            (self.kinds is None or snapshot.info.kind in self.kinds)
            and (self.component is None or self.component in snapshot.info.components)
            and (self.exists_fn is None or self.exists_fn(snapshot))
        )

    def unit(self, snapshot: TapoKasaSnapshot) -> str | None:
        """Return the unit of the value the device tells, None when it tells none."""
        return None if self.unit_fn is None else self.unit_fn(snapshot)

    def reported(self, snapshot: TapoKasaSnapshot, member: str | None = None) -> bool:
        """Tell whether a snapshot reports the value of the entity for a member."""
        return self.read(snapshot, member) is not None and (
            member is None or member in self.members(snapshot)
        )


@dataclass(frozen=True, kw_only=True)
class TapoKasaWriteEntityDescription(TapoKasaEntityDescription):
    """Describe an entity that also writes its value to the device.

    The method writes the value under write_path or, without one, under the
    path it is read from, in the form encode_fn gives it; MEMBER in the path
    stands for the member of the entity, and member_key, when given, names
    the parameter that carries the member next to the value. With native,
    the method is a get, set or do verb of the camera dialect, whose
    parameters sit next to the verb. With per_lens, the path is a module, a
    section and a setting that a multi-lens camera keeps once per lens, and
    the setting of its main lens is written in the per-lens form; the
    parameters then hold that module and that section alone.

    With rewrite, the device takes the setting back only within the whole
    object its query answers: the query is sent again just before the
    write, and the object it answers is written with the members of the
    request in place of its own. Two such writes of one object of a device
    run one after the other, each from its read to the end of its write.

    The device is read again after the write, and once more after
    refresh_delay for a device that applies the setting late. Without
    refresh, it is not: for a write that changes nothing the device
    reports, such as a move of the pan and tilt motor or a reboot.
    """

    method: str
    write_path: tuple[str, ...] | None = None
    encode_fn: Callable[[Any], Any] | None = None
    member_key: str | None = None
    native: bool = False
    rewrite: bool = False
    refresh: bool = True
    refresh_delay: timedelta | None = None
    per_lens: bool = False

    def request(
        self, value: Any, member: str | None = None, lens: int | None = None
    ) -> TapoKasaRequest:
        """Return the request that writes a value for a member.

        The lens is the main lens of a multi-lens camera, None otherwise.
        """
        params = catalog.nest(
            *_resolve(self.write_path or self.path, member),
            value=value if self.encode_fn is None else self.encode_fn(value),
        )
        if self.per_lens and lens is not None:
            ((module, sections),) = params.items()
            ((section, values),) = sections.items()
            params = catalog.section_params(module, section, values, lens)
        return TapoKasaRequest(
            method=self.method,
            params=params
            if self.member_key is None or member is None
            else {self.member_key: member, **params},
        )


@dataclass(frozen=True, kw_only=True)
class TapoKasaEventEntityDescription(TapoKasaEntityDescription, EventEntityDescription):
    """Describe an event entity of a device.

    An entity fed by the trigger log of a paired device fires, for each new
    entry, the event type event_map gives for the name of the entry.
    event_fn, when given, comes first: it derives the type of an entry that
    depends on its parameters, such as the direction of a rotation, and
    returns None to leave the entry to event_map. An entry neither knows
    fires nothing. attributes_fn, when given, gives the attributes of the
    event from the entry.
    """

    event_map: Mapping[str, str] = field(default_factory=dict)
    event_fn: Callable[[TapoKasaTriggerLog], str | None] | None = None
    attributes_fn: Callable[[TapoKasaTriggerLog], Mapping[str, Any]] | None = None

    def event_type(self, log: TapoKasaTriggerLog) -> str | None:
        """Return the event type an entry of a trigger log fires, None for none."""
        if self.event_fn is not None and (event_type := self.event_fn(log)) is not None:
            return event_type
        return self.event_map.get(log.event)

    def attributes(self, log: TapoKasaTriggerLog) -> Mapping[str, Any]:
        """Return the attributes of the event an entry of a trigger log fires."""
        return {} if self.attributes_fn is None else self.attributes_fn(log)


class TapoKasaEntity(CoordinatorEntity[TapoKasaCoordinator]):
    """Entity bound to one value of the snapshots of a device.

    Subclasses copy the snapshot into entity attributes in _apply(), which
    runs when the entity is created and on every coordinator update that
    reports the value of the entity, and read their value with _value().
    The entity listens to its coordinator with the read of its value as
    context.
    """

    _attr_has_entity_name = True

    entity_description: TapoKasaEntityDescription

    # Most options the entity offers from a list the device sends, None for
    # options known here, which need no bound on their number.
    _most_options: int | None = _MOST_OPTIONS

    def __init__(
        self,
        coordinator: TapoKasaCoordinator,
        description: TapoKasaEntityDescription,
        member: str | None = None,
    ) -> None:
        """Initialize the entity of a device, or of one member of the device."""
        super().__init__(coordinator, context=description.query)
        self.entity_description = description
        self.member = member
        self._attr_unique_id = "_".join(
            filter(
                None,
                (
                    coordinator.identifier,
                    description.key,
                    None if member is None else description.member_id(member),
                ),
            )
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.identifier)}
        )
        if member is not None and description.members_fn is not None:
            self._attr_translation_placeholders = {
                MEMBER_PLACEHOLDER: description.members_fn(coordinator.data)[member]
            }
        self._refresh_later: CALLBACK_TYPE | None = None
        self._apply(coordinator.data)

    @property
    @override
    def available(self) -> bool:
        """Return False when the device, or the value of the entity, is out of reach."""
        return (
            super().available
            and self.coordinator.online
            and self.entity_description.reported(self.coordinator.data, self.member)
            and (
                (available_fn := self.entity_description.available_fn) is None
                or available_fn(self.coordinator.data)
            )
        )

    def _value(self, snapshot: TapoKasaSnapshot) -> Any:
        """Return the value of the entity in a snapshot, None when not reported."""
        return self.entity_description.value(snapshot, self.member)

    @property
    def _lister(self) -> TapoKasaCoordinator:
        """Return the coordinator whose refresh reads the value of the entity.

        The entry a hub lists a paired device with comes with the refresh of
        the hub, any other value with the refresh of the device.
        """
        if self.entity_description.query is catalog.CHILD_ENTRY:
            return self.coordinator.hub or self.coordinator
        return self.coordinator

    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Copy the snapshot into entity attributes."""

    def _offered(self, options: Collection[str]) -> list[str]:
        """Return the options the entity offers among those of a list, in its order.

        An option longer than a state holds is left out, and the first ones
        are kept, as many as the entity offers at most. A list cut either
        way is logged once at debug level: the device sends it again at
        every read. Each option is offered as a plain text, whichever text
        type names it.
        """
        offered = list(
            islice(
                (str(option) for option in options if len(option) <= _LONGEST_OPTION),
                self._most_options,
            )
        )
        if len(offered) < len(options):
            log_unknown(
                _LOGGER,
                "Options of %s of %s cut, the device sends too many or too long ones",
                self.entity_description.key,
                self.coordinator.device.info.name,
            )
        return offered

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Apply the latest snapshot and publish the state.

        A snapshot without the value of the entity leaves the attributes as
        they are: the entity is unavailable until the value comes back.
        """
        if self.entity_description.reported(
            snapshot := self.coordinator.data, self.member
        ):
            self._apply(snapshot)
        super()._handle_coordinator_update()

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Cancel a read of the device still planned after a write."""
        self._async_cancel_refresh()
        await super().async_will_remove_from_hass()

    async def _async_send(
        self,
        request: TapoKasaRequest,
        *,
        native: bool = False,
        refresh: bool = True,
        refresh_delay: timedelta | None = None,
        expected: JsonObject | None = None,
        query: TapoKasaQuery | None = None,
    ) -> None:
        """Send a request to the device of the entity, then read the device again.

        With native, the method of the request is a get, set or do verb.
        Without refresh, the device is not read afterwards; with a delay, it
        is read once more when the delay has passed, the latest write of the
        entity deciding when. A device read again to settle a failure is not
        read a second time. Expected holds the values the read of the entity,
        or the read given as query, shows once the request took effect, when
        the request sets them under other names.
        """
        read = await async_execute(
            self.coordinator,
            self._async_checked(request, native=native, expected=expected, query=query),
        )
        if not refresh:
            return
        if not read:
            await self._lister.async_refresh()
        if refresh_delay is not None:
            self._async_refresh_in(refresh_delay)

    async def _async_checked(
        self,
        request: TapoKasaRequest,
        *,
        native: bool = False,
        expected: JsonObject | None = None,
        query: TapoKasaQuery | None = None,
    ) -> bool:
        """Send a request to the device of the entity; tell whether it was read since.

        A request to a device a hub pairs that is reported as failed has the
        device read again at once: through the list of its hub for a value
        the hub lists, by its own refresh otherwise, in which a failed write
        makes the read of the same name due. Its failure is only raised when
        the value the read of the request shows then does not hold every
        value expected, or already did before the request, which proves
        nothing: the device is otherwise known to have applied the request.
        That read is the read of the entity, unless a query is given for a
        request that sets a value the entity does not read, as the camera
        does for the settings its switches write. The values expected are
        those the request sets, unless given for a request that sets them
        under other names than that read shows them with. The failure of a
        request to a device reached directly is raised as it is.
        """
        coordinator = self.coordinator
        device = coordinator.device
        query = self.entity_description.query if query is None else query
        expected = (request.params or {}) if expected is None else expected
        relayed = is_child(coordinator.data)
        shown = relayed and _holds(coordinator.data.get(query), expected)
        try:
            await (
                device.async_native(request.method, request.params or {})
                if native
                else device.async_call(request.method, request.params)
            )
        except TapoKasaError as err:
            if not relayed:
                raise
            await self._lister.async_refresh()
            if shown or not _holds(coordinator.data.get(query), expected):
                raise
            _LOGGER.debug(
                "%s took the values of %s despite the failure: %s",
                coordinator.name,
                request.method,
                err,
            )
            return True
        return False

    async def _async_write(
        self,
        description: TapoKasaWriteEntityDescription,
        request: TapoKasaRequest,
        *,
        native: bool | None = None,
        expected: JsonObject | None = None,
    ) -> None:
        """Send a request the way a write description tells, then read the device.

        The description tells whether the method is a native verb, unless
        native says so for a description that depends on the snapshot,
        whether the request carries the whole object its setting belongs to,
        which read shows the values the request sets, and whether and when
        the device is read again. Expected holds the values the read of the
        description shows once the request took effect, for a request that
        sets them under other names.

        A request that carries the whole object holds the lock of that object
        on the device from the read of the object to the end of the write:
        the connection serves a read waiting for it before a write asked for
        later, so another entity could otherwise read the object between the
        read and the write of this one, and set back the member it changed.
        """
        async with (
            self.coordinator.rewrites[description.query]
            if description.rewrite
            else nullcontext()
        ):
            if description.rewrite:
                current = await async_read(self.coordinator, description.query)
                request = catalog.rewrite(
                    request.method,
                    as_object(current.get(description.query)),
                    **(request.params or {}),
                )
            await self._async_send(
                request,
                native=description.native if native is None else native,
                refresh=description.refresh,
                refresh_delay=description.refresh_delay,
                expected=expected,
                query=description.query,
            )

    @callback
    def _async_refresh_later(self, _now: datetime) -> None:
        """Read the device again, once the delay planned after a write passed.

        The read runs as a background task of the config entry, which the
        unload of the entry cancels while the device has not answered yet.
        Home Assistant logs the name of a task that does not end in time, so
        the task is named after the name of the device, which the logs
        already show.
        """
        self._refresh_later = None
        self.coordinator.config_entry.async_create_background_task(
            self.hass,
            (lister := self._lister).async_refresh(),
            f"{DOMAIN} read after a write to {lister.name}",
        )

    @callback
    def _async_refresh_in(self, delay: timedelta | float) -> None:
        """Plan a read of the device after a delay, in place of any planned one.

        A delay given as a number is in seconds.
        """
        self._async_cancel_refresh()
        self._refresh_later = async_call_later(
            self.hass,
            delay,
            HassJob(self._async_refresh_later, cancel_on_shutdown=True),
        )

    @callback
    def _async_cancel_refresh(self) -> None:
        """Cancel the read of the device planned after a write, if any."""
        if self._refresh_later is not None:
            self._refresh_later()
            self._refresh_later = None


class TapoKasaParameterEntity(TapoKasaEntity):
    """Entity keeping a parameter of the actions of other entities of its device.

    The key of the description names the parameter. Nothing is sent to the
    device: the coordinator of the device keeps the value for the actions
    that read it, for as long as the entity exists, so that a parameter
    whose entity is disabled falls back on its default.
    """

    @callback
    def _async_keep(self, value: int | str | None) -> None:
        """Keep a value of the parameter, None leaving it unset."""
        parameter = TapoKasaParameter(self.entity_description.key)
        if value is None:
            self.coordinator.parameters.pop(parameter, None)
        else:
            self.coordinator.parameters[parameter] = value

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Leave the parameter unset once the entity that keeps it is gone."""
        self._async_keep(None)
        await super().async_will_remove_from_hass()


class TapoKasaWriteEntity(TapoKasaEntity):
    """Entity that writes its value the way its description tells."""

    entity_description: TapoKasaWriteEntityDescription

    async def _async_set(self, value: Any) -> None:
        """Write a value of the entity to the device, then read the device again."""
        await self._async_write(
            self.entity_description,
            self.entity_description.request(
                value, self.member, main_lens(self.coordinator.device.lenses)
            ),
        )


@callback
def async_track_entities[DescriptionT: TapoKasaEntityDescription](
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    entity_class: Callable[
        [TapoKasaCoordinator, DescriptionT, str | None], TapoKasaEntity
    ],
    descriptions: tuple[DescriptionT, ...],
) -> None:
    """Add the entities of a platform, now and when their value appears.

    Each description gives one entity per device, or per member of a device,
    that reports its value. The devices are looked at again after each of
    their refreshes, until the entry is unloaded, and an entity is never
    created twice. The devices of the entry are looked up again when the
    coordinator of a hub announces devices paired at run time: a new
    coordinator is watched from then on, and one the entry no longer holds
    is let go.
    """
    runtime = entry.runtime_data
    hass = runtime.coordinators[runtime.device.info.device_id].hass
    # Coordinator watched -> the removal of the listener that watches it.
    watched: dict[TapoKasaCoordinator, CALLBACK_TYPE] = {}

    @callback
    def _async_add_reported(
        coordinator: TapoKasaCoordinator, added: set[tuple[int, str | None]]
    ) -> None:
        """Add the entities a device calls for and that do not exist yet."""
        snapshot = coordinator.data
        if reported := [
            (index, description, member)
            for index, description in enumerate(descriptions)
            if description.applies(snapshot)
            for member in description.members(snapshot)
            if (index, member) not in added and description.reported(snapshot, member)
        ]:
            added.update((index, member) for index, _, member in reported)
            async_add_entities(
                entity_class(coordinator, description, member)
                for _, description, member in reported
            )

    @callback
    def _async_watch() -> None:
        """Watch the coordinators the entry holds, and only them."""
        current = set(runtime.coordinators.values())
        for coordinator in watched.keys() - current:
            watched.pop(coordinator)()
        for coordinator in runtime.coordinators.values():
            if coordinator not in watched:
                watched[coordinator] = coordinator.async_add_listener(
                    add_reported := partial(_async_add_reported, coordinator, set())
                )
                add_reported()

    @callback
    def _async_unwatch() -> None:
        """Stop watching every coordinator, as the entry unloads."""
        while watched:
            watched.popitem()[1]()

    _async_watch()
    entry.async_on_unload(_async_unwatch)
    entry.async_on_unload(
        async_dispatcher_connect(
            hass,
            SIGNAL_NEW_DEVICE.format(entry.entry_id),
            _async_watch,
        )
    )
