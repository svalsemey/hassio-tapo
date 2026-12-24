"""What the conformance replay expects of each device family of the dumps.

The expectations are written in the vocabulary of the integration only:
device families as devices announce them, child categories as hubs list
them, platforms and the keys of entity descriptions. A dump of a family the
integration supports must set up and show its entities; a dump of any other
family must be refused as unsupported, the outcome a user meets when adding
it. A new dump of a known family is therefore checked without any change
here, and a family flips to supported in the same change that implements it.

A device paired with a hub is replayed behind the hubs of our own fixtures
that pair its category, besides the hub of the dumps that lists it, so that
every child dump meets every dialect of hub that can pair it.
"""

from enum import StrEnum
from typing import Final

from custom_components.tapo_kasa.client import TapoKasaDialect

from homeassistant.const import Platform


class Expected(StrEnum):
    """Outcome a dump of a family must reach."""

    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"


# Families the integration drives, with the dialect of the folder of their
# dumps: hubs of both dialects, the chime, cameras and doorbells. Every other
# family is unsupported: plugs, switches, bulbs, strips, robot vacuums and the
# first Kasa generation, until the integration implements them.
SUPPORTED_FAMILIES: Final = frozenset(
    {
        (TapoKasaDialect.SMART, "SMART.TAPOHUB"),
        (TapoKasaDialect.SMART, "SMART.KASAHUB"),
        (TapoKasaDialect.SMART, "SMART.TAPOCHIME"),
        (TapoKasaDialect.CAMERA, "SMART.TAPOHUB"),
        (TapoKasaDialect.CAMERA, "SMART.IPCAMERA"),
        (TapoKasaDialect.CAMERA, "SMART.TAPODOORBELL"),
    }
)

# Main entity of a device, by the family it announces or the category its hub
# lists it under: the platform and the key of the entity description, which
# ends the unique id of the entity. A listed child of one of these categories
# must get a device of its own, with this entity.
MAIN_ENTITIES: Final = {
    "SMART.IPCAMERA": (Platform.CAMERA, "camera"),
    "SMART.TAPODOORBELL": (Platform.CAMERA, "camera"),
    "camera": (Platform.CAMERA, "camera"),
    "ipcamera": (Platform.CAMERA, "camera"),
    "subg.trigger.motion-sensor": (Platform.BINARY_SENSOR, "motion"),
    "subg.trigger.contact-sensor": (Platform.BINARY_SENSOR, "contact"),
    "subg.trigger.water-leak-sensor": (Platform.BINARY_SENSOR, "moisture"),
    "subg.trigger.temp-hmdt-sensor": (Platform.SENSOR, "temperature"),
    "subg.trigger.button": (Platform.EVENT, "button"),
    "subg.plugswitch.switch": (Platform.SWITCH, "switch"),
    "subg.trv": (Platform.CLIMATE, "thermostat"),
}

# Fixtures of our hubs that pair the devices of a category or of a narrower
# one: sensors and buttons pair with hubs of both dialects, radiator valves
# and battery switches with the hubs of the SMART dialect only, cameras with
# the camera hubs only, each with the hub that lists their category.
SYNTHETIC_HUBS: Final = {
    "subg.trigger": ("hub_h100", "hub_h200"),
    "subg.trv": ("hub_h100",),
    "subg.plugswitch": ("hub_h100",),
    "camera": ("hub_h200",),
    "ipcamera": ("hub_h500",),
}

# Hub of our fixtures that pairs a device of a category no scope above names.
DEFAULT_SYNTHETIC_HUBS: Final = ("hub_h100",)


def expected(dialect: TapoKasaDialect | None, family: str) -> Expected:
    """Return the outcome a dump of a family must reach, in its dialect."""
    return (
        Expected.SUPPORTED
        if (dialect, family) in SUPPORTED_FAMILIES
        else Expected.UNSUPPORTED
    )


def within(category: str, scope: str) -> bool:
    """Tell whether a category is a scope or one of its narrower categories."""
    return category == scope or category.startswith(f"{scope}.")


def synthetic_hubs(category: str) -> tuple[str, ...]:
    """Return the fixtures of our hubs that pair a device of a category."""
    return next(
        (hubs for scope, hubs in SYNTHETIC_HUBS.items() if within(category, scope)),
        DEFAULT_SYNTHETIC_HUBS,
    )
