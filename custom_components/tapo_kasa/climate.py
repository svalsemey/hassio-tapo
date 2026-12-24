"""Climate platform of the Tapo / Kasa integration.

A radiator valve paired with a hub, a KE100 or a KE110, is shown as a
thermostat named after the valve. Its state comes from the entry the hub
lists the valve with, which the hub reports at each of its frequent
refreshes: the measured and target temperatures, the bounds of the target,
the unit the valve is set to, whether frost protection is on and the states
the valve is in. Temperatures are shown in the unit of the valve, which Home
Assistant converts for display, and the target moves by the step the valve
takes: half degrees from the second version of its temperature control,
whole degrees before. A valve that measures humidity also shows it.

The valve heats or is off. Off is frost protection, in which the valve only
keeps the room from freezing, and so is summer mode, in which the valve
leaves the radiator alone until summer mode is turned off in the vendor app.
What the valve does right now comes from its states: it heats while it says
so, even to protect a room from frost, is off otherwise in the off mode, and
idle whatever else it lists, such as a calibration, a held target, an error
or a state unknown here, which is logged once. No state makes the
thermostat unavailable; a valve that does not tell its unit or the bounds of
its target does, since no target could be set right.

Setting the target leaves the mode as it is, unless the call names a mode
too, in which case both travel in one request. The target is brought to the
step of the valve and within its bounds before it is sent. Turning heating
on is refused while summer mode is on, since the valve would ignore it.

Nothing is assumed after a write: the hub is asked for its list again,
at once for a first write and once at the end of the cooldown of its
coordinator for the writes that follow it closely, such as the moves of a
slider, and the thermostat shows what the hub lists. A write reported as
failed may still have taken effect, as relayed writes sent in quick
succession are known to: the list is then read at once, and the failure is
only raised when the valve does not show every value written, or already
showed them all, which leaves nothing to tell that the write took effect. A
write is never sent twice.
"""

from dataclasses import dataclass
from typing import Any, Final, override

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityDescription,
    ClimateEntityFeature,
    ClimateServiceArgument,
    HVACAction,
    HVACMode,
)
from homeassistant.const import PRECISION_TENTHS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import (
    THERMOSTAT_KINDS,
    JsonObject,
    TapoKasaSnapshot,
    TapoKasaTrvState,
    as_object,
    catalog,
)
from .const import DOMAIN
from .coordinator import TapoKasaConfigEntry
from .entity import (
    TapoKasaEntity,
    TapoKasaEntityDescription,
    async_execute,
    async_track_entities,
    measurement,
    temperature_unit,
    valve_states,
)

# Writes are relayed by the hub of the valve, one at a time.
PARALLEL_UPDATES = 1

# Component of the temperature control of a valve, and the version from
# which the target moves by half degrees rather than whole ones.
_TEMP_CONTROL: Final = "temp_control"
_HALF_STEP_VERSION: Final = 2

# Steps by which the target of a valve moves, in its unit.
_WHOLE_STEP: Final = 1.0
_HALF_STEP: Final = 0.5

# Mode of the thermostat -> whether the valve heats in it.
_HEATS: Final = {HVACMode.HEAT: True, HVACMode.OFF: False}


def _entry(snapshot: TapoKasaSnapshot) -> JsonObject:
    """Return the entry the hub lists a valve with, empty without one."""
    return as_object(snapshot.get(catalog.CHILD_ENTRY))


def _states(entry: JsonObject) -> frozenset[TapoKasaTrvState] | None:
    """Return the known states a valve lists itself in, None when it lists none."""
    return valve_states(entry.get(catalog.VALVE_STATES))


def _summer_mode(entry: JsonObject) -> bool:
    """Tell whether a valve lists itself in summer mode."""
    return TapoKasaTrvState.SUMMER_MODE in (_states(entry) or ())


def valve_mode(entry: JsonObject) -> HVACMode | None:
    """Return the mode of a valve from the entry its hub lists it with.

    Frost protection and summer mode are off, and the valve heats
    otherwise; a valve that tells neither summer mode nor whether frost
    protection is on, as a boolean, is in an unknown mode.
    """
    frost_protection = entry.get(catalog.VALVE_FROST_PROTECTION)
    if frost_protection is True or _summer_mode(entry):
        return HVACMode.OFF
    return HVACMode.HEAT if frost_protection is False else None


def valve_action(entry: JsonObject) -> HVACAction | None:
    """Return what a valve does right now from the entry its hub lists it with.

    It heats while it lists itself heating, even in frost protection, which
    heats a room about to freeze. Otherwise it is off in the off mode, and
    idle whatever else it lists: a calibration, a held target and an error
    leave it idle, and its battery has an entity of its own. A valve that is
    not off and lists no states does something unknown.
    """
    states = _states(entry)
    if states is not None and TapoKasaTrvState.HEATING in states:
        return HVACAction.HEATING
    if valve_mode(entry) is HVACMode.OFF:
        return HVACAction.OFF
    return None if states is None else HVACAction.IDLE


def target_step(snapshot: TapoKasaSnapshot) -> float:
    """Return the step by which the target of a valve moves, in its unit."""
    return (
        _HALF_STEP
        if snapshot.info.components.get(_TEMP_CONTROL, 0) >= _HALF_STEP_VERSION
        else _WHOLE_STEP
    )


def setpoint(value: float, step: float, lowest: float, highest: float) -> float:
    """Return the target a valve takes for a value: on its step, within its bounds.

    The nearest step is taken, and a step beyond a bound gives the bound.
    """
    return min(max(round(value / step) * step, lowest), highest)


def _limits(snapshot: TapoKasaSnapshot) -> tuple[str, float, float] | None:
    """Return the unit and the target bounds of a valve, None while one is unknown."""
    entry = _entry(snapshot)
    if (
        (unit := temperature_unit(snapshot)) is None
        or (lowest := measurement(entry.get(catalog.VALVE_LOWEST_TARGET))) is None
        or (highest := measurement(entry.get(catalog.VALVE_HIGHEST_TARGET))) is None
    ):
        return None
    return unit, lowest, highest


def _settable(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a valve reports what a target is set in: its unit and bounds."""
    return _limits(snapshot) is not None


@dataclass(frozen=True, kw_only=True)
class TapoKasaClimateEntityDescription(
    TapoKasaEntityDescription, ClimateEntityDescription
):
    """Describe the thermostat of a radiator valve, whose value is its target."""


# Thermostat of a radiator valve, named after the valve.
CLIMATES: Final = (
    TapoKasaClimateEntityDescription(
        key="thermostat",
        name=None,
        query=catalog.CHILD_ENTRY,
        path=(catalog.VALVE_TARGET,),
        value_fn=measurement,
        kinds=THERMOSTAT_KINDS,
        component=_TEMP_CONTROL,
        exists_fn=_settable,
        available_fn=_settable,
    ),
)


class TapoKasaClimate(TapoKasaEntity, ClimateEntity):
    """Thermostat of a radiator valve, which heats or protects from frost."""

    entity_description: TapoKasaClimateEntityDescription

    _attr_hvac_modes = [HVACMode.HEAT, HVACMode.OFF]
    _attr_precision = PRECISION_TENTHS
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Show the state the hub lists the valve with.

        The unit and the bounds of the target stay as they were while the
        valve does not report them, which makes the thermostat unavailable.
        """
        entry = _entry(snapshot)
        if (limits := _limits(snapshot)) is not None:
            (
                self._attr_native_temperature_unit,
                self._attr_min_temp,
                self._attr_max_temp,
            ) = limits
        self._attr_target_temperature_step = target_step(snapshot)
        self._attr_native_current_temperature = measurement(
            entry.get(catalog.CURRENT_TEMPERATURE)
        )
        self._attr_native_target_temperature = self._value(snapshot)
        self._attr_current_humidity = (
            measurement(entry.get(catalog.CURRENT_HUMIDITY))
            if catalog.HUMIDITY_COMPONENT in snapshot.info.components
            else None
        )
        self._attr_hvac_mode = valve_mode(entry)
        self._attr_hvac_action = valve_action(entry)

    @override
    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the target of the valve, and its mode only when the call names one."""
        if (mode := kwargs.get(ClimateServiceArgument.HVAC_MODE)) is not None:
            self._valid_mode_or_raise("hvac", mode, self.hvac_modes)
        await self._async_control(
            target=setpoint(
                kwargs[ClimateServiceArgument.TEMPERATURE],
                target_step(self.coordinator.data),
                self.min_temp,
                self.max_temp,
            ),
            heating=None if mode is None else _HEATS[mode],
        )

    @override
    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Turn heating on, or off, which is frost protection."""
        await self._async_control(heating=_HEATS[hvac_mode])

    async def _async_control(
        self, *, target: float | None = None, heating: bool | None = None
    ) -> None:
        """Send a target and a mode to the valve in one request.

        Heating is refused while summer mode is on, since the valve would
        ignore it.
        """
        if heating and _summer_mode(_entry(self.coordinator.data)):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="summer_mode_active"
            )
        if not await async_execute(
            self.coordinator,
            self._async_checked(catalog.valve_settings(target=target, heating=heating)),
        ):
            await self._lister.async_request_refresh()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the thermostats of the radiator valves paired with a hub."""
    async_track_entities(entry, async_add_entities, TapoKasaClimate, CLIMATES)
