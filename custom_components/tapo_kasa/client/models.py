"""Data types of the Tapo / Kasa client.

The enumerations name the choices a device imposes: the encryption of its
control channel, the dialect of its requests, the kind of device it is, the
volume levels of the siren of a hub, the temperature units of a sensor, the
states of a water leak sensor, the states of a working memory card or of an
empty slot, and the states a radiator valve lists itself in. Their values are
stored in configuration data or spelled as on the wire, so they never change.
The kind of a device a hub pairs over its sub-GHz radio follows from the
category the hub lists it under, through the table of this module. The reads
and the entities that only some kinds of device have are gated on the sets of
kinds this module declares, one per family of device, so that every layer names
a family the same way.

The dataclasses are immutable values passed between the layers of the client:
the credentials and connection parameters needed to reach a device, its
identity, the requests and catalogue reads sent to it, and the snapshot a
refresh produces. Requests and reads compare by identity, which keeps them
usable as dictionary keys although they hold a parameter object.

The other dataclasses carry what the hub layer reports: a list of paired
devices with whether it was read in full, the devices a refresh added and
removed, the entries of the trigger log of a paired device and what a
tracker of that log fires, and the state of the child list and of the
back-off of each read, as diagnostics show them. The priority classes order
the requests that share the connection of one hub.

Readers take a member of a decoded answer whatever the firmware filled it
with: one keeps an object, one the objects of an array, one a text that is
not empty, one such a text cut to a bounded length and one an integer within
bounds. Every layer reads through them, so that what counts as usable is
decided once. The entries of a list of devices a hub answers, its child list
or the list of the cameras it lists apart, are gathered by one function as
well, so that both lists keep the same entry of a device listed twice and
tell alike whether they hold every device they name.
"""

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, fields
from enum import IntEnum, StrEnum
from functools import reduce
from math import inf
from typing import Any, Final, Self

# JSON object exchanged with a device, decoded.
type JsonObject = dict[str, Any]

# Longest text kept of a name, a model, a family or a firmware version, in
# characters. Devices take names of up to 128 bytes of UTF-8, and a longer
# text a device, its hub or the vendor cloud behind them sends is cut, so
# that it can grow neither the device registry nor the state of an entity.
LABEL_LENGTH: Final = 128


def as_text(value: object) -> str | None:
    """Return a text that is not empty as it is, None for anything else.

    Devices leave members out, send them empty or fill them with another
    type, depending on the firmware: reading through this function turns
    all three into None.
    """
    return value if isinstance(value, str) and value else None


def as_label(value: object) -> str | None:
    """Return a text that is not empty cut to LABEL_LENGTH, None for anything else.

    Identifiers are read whole, through as_text, since a cut one would name
    another device.
    """
    return text[:LABEL_LENGTH] if (text := as_text(value)) else None


def as_integer(value: object, least: int, most: float = inf) -> int | None:
    """Return an integer from least to most as it is, None for anything else.

    A boolean is a JSON true or false, not a number, even though Python
    counts it as one, and a number written with a fraction is not an
    integer: both read as None, like an integer out of bounds.
    """
    return value if type(value) is int and least <= value <= most else None


def as_object(value: object) -> JsonObject:
    """Return a JSON object as it is, and an empty one for anything else.

    Devices leave members out, or fill them with another type, depending on
    the firmware: reading through this function turns both into an object
    without members.
    """
    return value if isinstance(value, dict) else {}


def as_objects(value: object) -> Iterator[JsonObject]:
    """Iterate over the JSON objects of a JSON array, nothing for anything else.

    An array a device sends can hold members of another type among its
    objects, depending on the firmware: they are skipped, like the members
    as_object reads as an object without members.
    """
    return (
        item
        for item in (value if isinstance(value, list) else ())
        if isinstance(item, dict)
    )


def collect_entries(
    items: Iterable[object], entries: list[JsonObject], ids: set[str]
) -> bool:
    """Add the entries of a list to those read, and tell whether they were sound.

    The identifiers of the devices the entries read name are in ids, which
    the entries added join. An entry naming a device already read is left
    out, so that the first entry of a device listed twice stands for it.
    Such an entry, an entry naming no device by a text and anything that is
    not an entry make the items unsound, since the list no longer tells
    every device it holds; an entry naming no device is added all the same,
    for the reader to tell it malformed.
    """
    sound = True
    for item in items:
        if not isinstance(device_id := as_object(item).get("device_id"), str):
            sound = False
        elif device_id in ids:
            sound = False
            continue
        else:
            ids.add(device_id)
        if isinstance(item, dict):
            entries.append(item)
    return sound


class TapoKasaEncryption(StrEnum):
    """Scheme protecting the control channel of a device.

    PASSTHROUGH is the secure passthrough of the camera dialect, over HTTPS.
    AES is the older passthrough of the SMART dialect, whose key is handed
    out by an RSA exchange over plain HTTP. KLAP and TPAP are the handshakes
    of current firmware of both dialects.
    """

    PASSTHROUGH = "passthrough"
    TPAP = "tpap"
    KLAP = "klap"
    AES = "aes"


class TapoKasaDialect(StrEnum):
    """Vocabulary of the requests a device understands."""

    CAMERA = "camera"
    SMART = "smart"


class TapoKasaDeviceKind(StrEnum):
    """Kind of device, which decides what is read from it and offered for it.

    The kinds after the chime are the battery devices a hub pairs over its
    sub-GHz radio. ACCESSORY stands for any of them whose category the
    client does not know, which only gets what every such device has.
    """

    CAMERA = "camera"
    DOORBELL = "doorbell"
    HUB = "hub"
    CHIME = "chime"
    MOTION_SENSOR = "motion_sensor"
    CONTACT_SENSOR = "contact_sensor"
    LEAK_SENSOR = "leak_sensor"
    CLIMATE_SENSOR = "climate_sensor"
    BUTTON = "button"
    SWITCH = "switch"
    THERMOSTAT = "thermostat"
    ACCESSORY = "accessory"


# Kinds of device that have a lens: the reads about image, sound, detection
# and recording, the video streams and the events only apply to them, not to
# a hub, which only relays for its cameras, nor to a chime.
LENSED_KINDS: Final = frozenset(
    {TapoKasaDeviceKind.CAMERA, TapoKasaDeviceKind.DOORBELL}
)

# Kinds of the hubs, the only devices that list the devices they pair, which
# alone get the reads and the entities of a hub, such as its alarm.
HUB_KINDS: Final = frozenset({TapoKasaDeviceKind.HUB})

# Kinds of the chimes, which alone get the reads of a chime, such as its
# sounds.
CHIME_KINDS: Final = frozenset({TapoKasaDeviceKind.CHIME})

# Kinds of the motion sensors a hub pairs, which alone get the detections of
# such a sensor.
MOTION_SENSOR_KINDS: Final = frozenset({TapoKasaDeviceKind.MOTION_SENSOR})

# Kinds of the contact sensors a hub pairs, which alone get the openings of
# such a sensor.
CONTACT_SENSOR_KINDS: Final = frozenset({TapoKasaDeviceKind.CONTACT_SENSOR})

# Kinds of the water leak sensors a hub pairs, which alone get the leaks of
# such a sensor.
LEAK_SENSOR_KINDS: Final = frozenset({TapoKasaDeviceKind.LEAK_SENSOR})

# Kinds of the temperature and humidity sensors a hub pairs, which alone get
# the comfort alerts and settings of such a sensor.
CLIMATE_SENSOR_KINDS: Final = frozenset({TapoKasaDeviceKind.CLIMATE_SENSOR})

# Kinds of the buttons and remote dimmers a hub pairs, which alone get the
# presses and turns of such a button.
BUTTON_KINDS: Final = frozenset({TapoKasaDeviceKind.BUTTON})

# Kinds of the battery light switches a hub pairs, which alone get the gangs
# and the presses of such a switch.
SWITCH_KINDS: Final = frozenset({TapoKasaDeviceKind.SWITCH})

# Kinds of the radiator valves a hub pairs, which alone get the climate
# entity, the settings and the states of a valve.
THERMOSTAT_KINDS: Final = frozenset({TapoKasaDeviceKind.THERMOSTAT})

# Kinds of the devices a hub pairs over its sub-GHz radio. They speak the
# SMART vocabulary whatever the dialect of their hub, answer only through
# it, and report most of their state in the entry the hub lists them with.
SUB_GHZ_KINDS: Final = (
    MOTION_SENSOR_KINDS
    | CONTACT_SENSOR_KINDS
    | LEAK_SENSOR_KINDS
    | CLIMATE_SENSOR_KINDS
    | BUTTON_KINDS
    | SWITCH_KINDS
    | THERMOSTAT_KINDS
    | {TapoKasaDeviceKind.ACCESSORY}
)

# Categories under which a hub lists, or searches for, cameras and doorbells.
# Their kind comes from their family, as for a device reached directly.
CAMERA_CATEGORIES: Final = frozenset({"camera", "ipcamera"})

# Start of the category of every device a hub pairs over its sub-GHz radio.
_SUB_GHZ_PREFIX: Final = "subg."

# Category of a sub-GHz device -> its kind. A sensor and a button share the
# trigger family, a battery light switch is a plug switch, a radiator valve
# is a thermostatic radiator valve.
_CATEGORY_KINDS: Final = {
    "subg.trigger.motion-sensor": TapoKasaDeviceKind.MOTION_SENSOR,
    "subg.trigger.contact-sensor": TapoKasaDeviceKind.CONTACT_SENSOR,
    "subg.trigger.water-leak-sensor": TapoKasaDeviceKind.LEAK_SENSOR,
    "subg.trigger.temp-hmdt-sensor": TapoKasaDeviceKind.CLIMATE_SENSOR,
    "subg.trigger.button": TapoKasaDeviceKind.BUTTON,
    "subg.plugswitch.switch": TapoKasaDeviceKind.SWITCH,
    "subg.trv": TapoKasaDeviceKind.THERMOSTAT,
}


def category_kind(category: str) -> TapoKasaDeviceKind | None:
    """Return the kind of a sub-GHz device from its category, None for any other.

    A sub-GHz category missing from the table, such as one of a model
    released later, gives ACCESSORY. Anything else gives None: a camera,
    whose kind comes from its family, and the devices the client does not
    drive, such as the infrared remotes of a hub, which are skipped.
    """
    return _CATEGORY_KINDS.get(category) or (
        TapoKasaDeviceKind.ACCESSORY if category.startswith(_SUB_GHZ_PREFIX) else None
    )


class TapoKasaAlarmVolume(StrEnum):
    """Volume of the siren of a SMART hub, as the hub names it."""

    MUTE = "mute"
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


class TapoKasaTemperatureUnit(StrEnum):
    """Unit in which a sensor or a valve reports and takes its temperatures."""

    CELSIUS = "celsius"
    FAHRENHEIT = "fahrenheit"


class TapoKasaLeakStatus(StrEnum):
    """State of a water leak sensor, as the sensor names it.

    A sensor that detected water reports it dried once the water is gone,
    until it is reset in the Tapo app.
    """

    NORMAL = "normal"
    WATER_LEAK = "water_leak"
    WATER_DRY = "water_dry"


class TapoKasaCardStatus(StrEnum):
    """State of a working memory card or of an empty slot, as the device names it.

    A card that is full, being formatted or recording works as expected all
    the same, and a device without a card describes its empty slot as
    offline. A card in trouble reports a state of its own, which is none of
    these.
    """

    NORMAL = "normal"
    FULL = "full"
    FORMATTING = "formatting"
    RECORDING = "recording"
    NO_CARD = "offline"


class TapoKasaTrvState(StrEnum):
    """State a radiator valve lists itself in, as the valve names it.

    A valve lists any number of them at once. Summer mode keeps it closed
    until summer mode is turned off in the Tapo app, and a hold keeps its
    target whether it heats or not.
    """

    HEATING = "heating"
    SUMMER_MODE = "shutdown"
    HOLD = "hold_on"
    CALIBRATING = "progress_calibration"
    ERROR = "device_error"
    LOW_BATTERY = "low_battery"


class TapoKasaPriority(IntEnum):
    """Class of a request waiting for the connection of a hub, lowest first.

    Writes and actions go first, then the cycle of the trigger logs, then the
    state poll, and last every other read, such as the slow reads relayed to
    the paired devices. The request on the wire is never interrupted.
    """

    WRITE = 0
    EVENT = 1
    STATE = 2
    SLOW = 3


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaCredentials:
    """Account presented to a device; the password stays out of its repr."""

    username: str
    password: str = field(repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaConnection:
    """Parameters needed to reach a device again without identifying it anew."""

    host: str
    port: int
    encryption: TapoKasaEncryption
    dialect: TapoKasaDialect
    https: bool
    login_version: int | None = None

    def as_dict(self) -> JsonObject:
        """Return the parameters as a JSON object, enumerations as their values."""
        return {
            item.name: value.value
            if isinstance(value := getattr(self, item.name), StrEnum)
            else value
            for item in fields(self)
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the parameters from their JSON object form.

        Keys that are not parameters are ignored, so the mapping may carry
        other settings. A missing required parameter raises KeyError and an
        unknown encryption or dialect raises ValueError.
        """
        return cls(
            host=data["host"],
            port=data["port"],
            encryption=TapoKasaEncryption(data["encryption"]),
            dialect=TapoKasaDialect(data["dialect"]),
            https=data["https"],
            login_version=data.get("login_version"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaDeviceInfo:
    """Identity of a device, as it reports it."""

    # Stable identifier; for a child, also the address its hub relays to.
    device_id: str
    # Lower case, colon separated.
    mac: str
    model: str
    # Name given to the device in the Tapo app.
    name: str
    # Family announced by the device, such as SMART.IPCAMERA.
    device_type: str
    kind: TapoKasaDeviceKind
    # Vocabulary of the device itself, which for a sub-GHz device paired with
    # a camera hub is not the one of its hub.
    dialect: TapoKasaDialect
    hw_version: str | None
    sw_version: str | None
    # Identifier of the hub, for a child device.
    parent_id: str | None = None
    # Category the hub lists a child under, such as subg.trigger.button;
    # None for a device reached directly.
    category: str | None = None
    # Whether the device runs on its battery, which a hybrid doorbell kept
    # awake on its wiring does not, whatever battery it reports.
    battery_powered: bool = False
    # Component name -> version negotiated with the device.
    components: Mapping[str, int] = field(default_factory=dict)

    @property
    def lensed(self) -> bool:
        """Tell whether the device has a lens, as cameras and doorbells do."""
        return self.kind in LENSED_KINDS

    @property
    def streams(self) -> bool:
        """Tell whether the device serves video streams and ONVIF.

        Only a camera or a doorbell on mains power does: a battery powered
        one sleeps between its detections.
        """
        return self.lensed and not self.battery_powered


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class TapoKasaRequest:
    """One method sent to a device, with its parameters."""

    method: str
    params: JsonObject | None = None


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class TapoKasaQuery:
    """One read of the catalogue, with the conditions under which it is sent."""

    # Unique name of the read, under which its result is stored in a snapshot.
    key: str
    method: str
    params: JsonObject | None = None
    # Second form of the parameters, which the device layer sends in place of
    # the first to a device that refused the form it was last sent or
    # answered it with nothing; None for a read of a single form.
    fallback_params: JsonObject | None = None
    # Component the device must have negotiated; None sends the read anyway.
    component: str | None = None
    # Other components, any one of which the device may have negotiated in
    # place of the first.
    alternatives: frozenset[str] = frozenset()
    # Kinds of device sent the read whatever components they negotiated,
    # since they answer it without listing a component for it.
    ungated: frozenset[TapoKasaDeviceKind] = frozenset()
    # Kinds of device the read applies to; None applies it to all of them.
    kinds: frozenset[TapoKasaDeviceKind] | None = None
    # Whether the read is sent to the children of a hub.
    children: bool = True
    # Whether the read is sent to devices reached directly.
    root: bool = True
    # Seconds between two reads of the query on one device; None reads it at
    # every refresh. A read that is not due keeps its last result in the
    # snapshot.
    interval: float | None = None

    def negotiated(self, info: TapoKasaDeviceInfo) -> bool:
        """Tell whether a device negotiated a component the read needs.

        A read without a component needs none, nor does a device of a kind
        sent the read whatever it negotiated. Any other device must list the
        component or one of its alternatives.
        """
        return (
            self.component is None
            or info.kind in self.ungated
            or not info.components.keys().isdisjoint(
                {self.component, *self.alternatives}
            )
        )


def _member(value: object, key: str) -> Any:
    """Return a member of a JSON object, None when absent or not in an object."""
    return value.get(key) if isinstance(value, Mapping) else None


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaSnapshot:
    """Result of one refresh of one device."""

    info: TapoKasaDeviceInfo
    # Key of a read -> its result; failed and unsupported reads are absent.
    values: Mapping[str, JsonObject]

    def get(self, query: TapoKasaQuery, *path: str) -> Any:
        """Return the value at a path inside the result of a read.

        The result is None as soon as the read or a step of the path is
        absent, or a step is reached on something that is not an object.
        """
        return reduce(_member, path, self.values.get(query.key))


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaChildList:
    """Entries of the list of the devices paired with a hub.

    The list is complete when every page answered, the entries add up to the
    count the hub announced and no device is listed twice. Only a complete
    list tells that a device is no longer paired; an incomplete one only
    updates the devices it holds.
    """

    entries: tuple[JsonObject, ...]
    complete: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaChildChanges[DeviceT]:
    """Devices a refresh of a hub found paired and no longer paired.

    The type of the added devices is a parameter, since the device layer
    builds on this module and not the other way round.
    """

    added: tuple[DeviceT, ...] = ()
    # Identifiers of the devices removed.
    removed: tuple[str, ...] = ()
    # Whether the refresh read the child list in full.
    complete: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaListState:
    """State of a list of the devices a hub pairs, as diagnostics show it.

    The list is the child list of a hub, or the list of the cameras a camera
    hub lists apart from its child list.
    """

    # Whether the last list read was complete.
    complete: bool
    # Incomplete lists read in a row.
    incomplete_in_row: int
    # Devices missing from the latest complete lists, not yet removed.
    pending_removal: int


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaBackoff:
    """Back-off of a read a device refused, as diagnostics show it."""

    # Refusals in a row.
    failures: int
    # Seconds before the read is sent again.
    retry_in: float


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaTriggerLog:
    """Entry of the trigger log of a paired device: a press, a detection, an alert."""

    # Identifier of the entry. A hub numbers the entries of all its devices
    # with one counter, so those of one device leave gaps.
    log_id: int
    # Name of the event as the device writes it, such as singleClick.
    event: str
    # Unix seconds of the event, by the clock of the hub.
    timestamp: int
    # Details of the event, such as the angle of a rotation.
    params: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaTriggerPage:
    """Page of the trigger log of a paired device, as the hub answered it."""

    # Entries, newest first.
    logs: tuple[TapoKasaTriggerLog, ...]
    # Identifier of the newest entry the hub holds for the device, 0 for none.
    newest: int
    # Entries the hub holds for the device.
    total: int


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaTriggerFeed:
    """What a tracker of a trigger log makes of a page."""

    # New entries to fire, oldest first.
    events: tuple[TapoKasaTriggerLog, ...] = ()
    # Identifier from which the next page further back is read, when every
    # entry of the page was new; None when nothing more is to be read.
    page_back_from: int | None = None
