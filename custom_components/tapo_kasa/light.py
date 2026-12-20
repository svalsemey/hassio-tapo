"""Light platform of the Tapo / Kasa integration.

A light stands for one lamp of a camera or a doorbell: the white lamp lit on
demand or forced on by an image setting, the floodlight of a floodlight
camera and the night light of a baby monitor. A hub child camera gets the
lights its own reads report, like a camera reached directly.

The description of a light names the read that tells whether the lamp is
lit, how that value reads, and the request that switches the lamp. A lamp
with a brightness also names where its level is read, the range of the
level, which some models report in a capability read, and the request that
writes a level. The level is scaled to the brightness of Home Assistant and
back with the same helpers, so that a level read writes back unchanged.

The white lamp lit on demand has no absolute command: its only request
inverts the lamp, which also goes out by itself once its lighting time is
over. Its state is therefore read again just before switching, and the
request is sent only when the lamp reads in the other state.

Several requests of one call are sent in order, the device being read again
once, after the last one. Nothing is assumed in between: the light shows what
the device answers.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, override

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ColorMode,
    LightEntity,
    LightEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.color import brightness_to_value, value_to_brightness

from .client import (
    TapoKasaDevice,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    catalog,
)
from .coordinator import TapoKasaConfigEntry
from .entity import (
    TapoKasaEntity,
    TapoKasaEntityDescription,
    async_execute,
    async_track_entities,
    main_lens,
    whole_number,
)

# Writes go through the single connection of a device, one at a time.
PARALLEL_UPDATES = 1

# Range of the intensity of a night light, in percent. An intensity of 0 is
# reported but never written: Home Assistant switches a light off instead of
# giving it a brightness of 0.
_PERCENT_RANGE: Final = (1, 100)


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaLightLevel:
    """Describe the brightness level of a lamp.

    The level is read at a path inside a read, within an inclusive range
    range_fn gives, None when the device does not report a usable one, and
    written by the request request_fn builds.
    """

    query: TapoKasaQuery
    path: tuple[str, ...]
    range_fn: Callable[[TapoKasaSnapshot], tuple[int, int] | None]
    request_fn: Callable[[int], TapoKasaRequest]

    def read(self, snapshot: TapoKasaSnapshot) -> tuple[int, tuple[int, int]] | None:
        """Return the level of a snapshot with its range, None when not usable.

        A level beyond the top of its range is not taken for a level of the
        lamp.
        """
        if (
            (level := whole_number(snapshot.get(self.query, *self.path))) is None
            or (bounds := self.range_fn(snapshot)) is None
            or not 0 <= level <= bounds[1]
        ):
            return None
        return level, bounds


@dataclass(frozen=True, kw_only=True)
class TapoKasaLightEntityDescription(TapoKasaEntityDescription, LightEntityDescription):
    """Describe a lamp, how its state reads and how it is switched.

    value_fn tells whether the lamp is lit from the value read, None when the
    value says neither. switch_fn builds the request that lights the lamp or
    puts it out on a device; with toggle, that request inverts the lamp
    instead. level, when given, describes the brightness of the lamp.

    The light exists once the device reports a state value_fn understands
    and, for a lamp with a brightness, a usable level.
    """

    switch_fn: Callable[[TapoKasaDevice, bool], TapoKasaRequest]
    toggle: bool = False
    level: TapoKasaLightLevel | None = None

    @override
    def applies(self, snapshot: TapoKasaSnapshot) -> bool:
        """Tell whether the capabilities of a device call for the light."""
        return (
            super().applies(snapshot)
            and self.value(snapshot) is not None
            and (self.level is None or self.level.read(snapshot) is not None)
        )


def _lit_flag(value: Any) -> bool:
    """Tell whether a lamp status flag reads lit, as a number or as text."""
    return str(value) == "1"


def _on_off(value: Any) -> bool | None:
    """Tell whether an on/off setting reads on, None when it reads neither."""
    return value == "on" if value in ("on", "off") else None


def _has_white_lamp(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a camera has a white lamp of its own.

    Cameras without a white lamp answer its reads too, so only the component
    or the lamps listed by the night vision capability tell. A floodlight
    camera lists its floodlight there as a white lamp: that lamp is driven
    by the floodlight module, and gets the floodlight light only.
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


def _floodlight_range(snapshot: TapoKasaSnapshot) -> tuple[int, int] | None:
    """Return the range of the floodlight intensity, None unless it can be scaled."""
    low, high = (
        whole_number(
            snapshot.get(catalog.FLOODLIGHT_CAPABILITY, "floodlight", "capability", key)
        )
        for key in ("min_intensity", "intensity_level_max")
    )
    return None if low is None or high is None or high <= low else (low, high)


def _percent_range(_snapshot: TapoKasaSnapshot) -> tuple[int, int]:
    """Return the range of an intensity given in percent."""
    return _PERCENT_RANGE


def _reverse_white_lamp(_device: TapoKasaDevice, _on: bool) -> TapoKasaRequest:
    """Return the request that inverts the white lamp, whatever is wanted."""
    return catalog.write_request(
        "reverseWhitelampStatus", "image", "reverse_wtl_status", value=["null"]
    )


def _force_white_lamp(device: TapoKasaDevice, on: bool) -> TapoKasaRequest:
    """Return the request that forces the white lamp on or releases it.

    A multi-lens camera takes the setting for its main lens, named next to
    it.
    """
    setting = {"force_wtl_state": catalog.on_off(on)}
    return TapoKasaRequest(
        method="setLdc",
        params=catalog.nest("image", "switch", value=setting)
        if (lens := main_lens(device.lenses)) is None
        else catalog.lens_params("image", "switch", setting, lens),
    )


def _switch_floodlight(_device: TapoKasaDevice, on: bool) -> TapoKasaRequest:
    """Return the request that lights the floodlight or puts it out."""
    return catalog.write_request(
        "manualFloodlightOp",
        "floodlight",
        "manual_floodlight_op",
        "action",
        value="start" if on else "stop",
    )


def _floodlight_intensity(level: int) -> TapoKasaRequest:
    """Return the request that sets the floodlight intensity, written as digits."""
    return catalog.write_request(
        "setFloodlightConfig",
        "floodlight",
        "config",
        "intensity_level",
        value=str(level),
    )


def _switch_night_light(_device: TapoKasaDevice, on: bool) -> TapoKasaRequest:
    """Return the request that lights the night light or puts it out."""
    return catalog.write_request(
        "manualNightlightOp",
        "nightlight",
        "manual_nightlight_op",
        "state",
        value=catalog.on_off(on),
    )


def _night_light_intensity(level: int) -> TapoKasaRequest:
    """Return the request that sets the night light intensity, written as a number."""
    return catalog.write_request(
        "setNightlightConfig", "nightlight", "config", "intensity", value=level
    )


# Lights of a camera or a doorbell, each created when the device reports its
# lamp.
LIGHTS: Final = (
    # The white lamp lit on demand, which goes out by itself after its
    # lighting time.
    TapoKasaLightEntityDescription(
        key="spotlight",
        translation_key="spotlight",
        query=catalog.WHITE_LAMP_STATUS,
        path=("status",),
        exists_fn=_has_white_lamp,
        value_fn=_lit_flag,
        switch_fn=_reverse_white_lamp,
        toggle=True,
    ),
    # The image setting that keeps the white lamp lit. Cameras without a
    # white lamp report it too.
    TapoKasaLightEntityDescription(
        key="forced_spotlight",
        translation_key="forced_spotlight",
        query=catalog.IMAGE,
        path=("image", "switch", "force_wtl_state"),
        exists_fn=_has_white_lamp,
        value_fn=_on_off,
        switch_fn=_force_white_lamp,
    ),
    TapoKasaLightEntityDescription(
        key="floodlight",
        translation_key="floodlight",
        query=catalog.FLOODLIGHT_STATUS,
        path=("status",),
        value_fn=_lit_flag,
        switch_fn=_switch_floodlight,
        level=TapoKasaLightLevel(
            query=catalog.FLOODLIGHT_CONFIG,
            path=("floodlight", "config", "intensity_level"),
            range_fn=_floodlight_range,
            request_fn=_floodlight_intensity,
        ),
    ),
    TapoKasaLightEntityDescription(
        key="night_light",
        translation_key="night_light",
        query=catalog.NIGHT_LIGHT,
        path=("state",),
        value_fn=_on_off,
        switch_fn=_switch_night_light,
        level=TapoKasaLightLevel(
            query=catalog.NIGHT_LIGHT,
            path=("intensity",),
            range_fn=_percent_range,
            request_fn=_night_light_intensity,
        ),
    ),
)


class TapoKasaLight(TapoKasaEntity, LightEntity):
    """Light showing and switching one lamp of a device."""

    entity_description: TapoKasaLightEntityDescription

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read whether the lamp is lit, and its brightness."""
        level = self.entity_description.level
        mode = ColorMode.ONOFF if level is None else ColorMode.BRIGHTNESS
        self._attr_color_mode = mode
        self._attr_supported_color_modes = {mode}
        self._attr_is_on = self._value(snapshot)
        self._attr_brightness = (
            None
            if level is None or (reading := level.read(snapshot)) is None
            else value_to_brightness(reading[1], reading[0])
        )

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Light the lamp, at the brightness asked for when one is."""
        await self._async_switch(True, kwargs.get(ATTR_BRIGHTNESS))

    @override
    async def async_turn_off(self, **_kwargs: Any) -> None:
        """Put the lamp out."""
        await self._async_switch(False)

    async def _async_switch(self, on: bool, brightness: int | None = None) -> None:
        """Send what brings the lamp to a state, then read the device again.

        A new level goes first, then the switching request. A lamp with a
        brightness that is already lit is not switched on again, so that a
        change of brightness does not restart its lighting. A lamp switched
        by inverting it is read first and inverted only when it reads in the
        other state; otherwise the device is read again all the same, so
        that the light drops a state that went stale.
        """
        description = self.entity_description
        requests = self._level_requests(brightness)
        if (
            await self._async_inverts_to(on)
            if description.toggle
            else not (on and self.is_on and description.level is not None)
        ):
            requests.append(description.switch_fn(self.coordinator.device, on))
        if not requests:
            if description.toggle:
                await self.coordinator.async_refresh()
            return
        *first, last = requests
        for request in first:
            await async_execute(
                self.coordinator,
                self.coordinator.device.async_call(request.method, request.params),
            )
        await self._async_send(last)

    def _level_requests(self, brightness: int | None) -> list[TapoKasaRequest]:
        """Return the request that writes the level of a brightness, if it changes it."""
        if (
            brightness is None
            or (level := self.entity_description.level) is None
            or (reading := level.read(self.coordinator.data)) is None
        ):
            return []
        current, (low, high) = reading
        wanted = min(
            max(round(brightness_to_value((low, high), brightness)), low), high
        )
        return [] if wanted == current else [level.request_fn(wanted)]

    async def _async_inverts_to(self, on: bool) -> bool:
        """Read the lamp from the device, tell whether inverting it reaches a state.

        A lamp the device does not report as lit or out is not inverted:
        inverting it could do the opposite of what is asked.
        """
        query = self.entity_description.query
        return (
            lit := self._value(
                TapoKasaSnapshot(
                    info=self.coordinator.device.info,
                    values={
                        query.key: await async_execute(
                            self.coordinator,
                            self.coordinator.device.async_call(
                                query.method, query.params
                            ),
                        )
                    },
                )
            )
        ) is not None and lit is not on


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the lights of a device and of the cameras paired with it."""
    async_track_entities(entry, async_add_entities, TapoKasaLight, LIGHTS)
