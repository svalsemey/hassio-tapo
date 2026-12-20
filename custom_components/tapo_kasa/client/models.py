"""Data types of the Tapo / Kasa client.

The enumerations name the choices a device imposes: the encryption of its
control channel, the dialect of its requests and the kind of device it is.
Their values are stored in configuration data, so they never change.

The dataclasses are immutable values passed between the layers of the client:
the credentials and connection parameters needed to reach a device, its
identity, the requests and catalogue reads sent to it, and the snapshot a
refresh produces. Requests and reads compare by identity, which keeps them
usable as dictionary keys although they hold a parameter object.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from enum import StrEnum
from functools import reduce
from typing import Any, Final, Self

# JSON object exchanged with a device, decoded.
type JsonObject = dict[str, Any]


def as_object(value: object) -> JsonObject:
    """Return a JSON object as it is, and an empty one for anything else.

    Devices leave members out, or fill them with another type, depending on
    the firmware: reading through this function turns both into an object
    without members.
    """
    return value if isinstance(value, dict) else {}


class TapoKasaEncryption(StrEnum):
    """Scheme protecting the control channel of a device."""

    PASSTHROUGH = "passthrough"
    TPAP = "tpap"
    KLAP = "klap"


class TapoKasaDialect(StrEnum):
    """Vocabulary of the requests a device understands."""

    CAMERA = "camera"
    SMART = "smart"


class TapoKasaDeviceKind(StrEnum):
    """Kind of device, which decides what is read from it and offered for it."""

    CAMERA = "camera"
    DOORBELL = "doorbell"
    HUB = "hub"
    CHIME = "chime"


# Kinds of device that have a lens: the reads about image, sound, detection
# and recording, the video streams and the events only apply to them, not to
# a hub, which only relays for its cameras, nor to a chime.
LENSED_KINDS: Final = frozenset(
    {TapoKasaDeviceKind.CAMERA, TapoKasaDeviceKind.DOORBELL}
)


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
    hw_version: str | None
    sw_version: str | None
    # Identifier of the hub, for a child device.
    parent_id: str | None = None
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
    # Component the device must have negotiated; None sends the read anyway.
    component: str | None = None
    # Kinds of device the read applies to; None applies it to all of them.
    kinds: frozenset[TapoKasaDeviceKind] | None = None
    # Whether the read is sent to the children of a hub.
    children: bool = True
    # Whether the read is sent to devices reached directly.
    root: bool = True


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
