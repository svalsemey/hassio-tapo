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
life, takes its identifier into its unique id and its name into the
placeholders of its translated name, and is unavailable while the device no
longer lists it.

Entities are created on demand. A platform hands its descriptions to
async_track_entities, which builds, for each device of the config entry, the
entities whose value the device reports and whose capability tests agree,
and keeps watching for the others after every refresh: a battery powered
camera that sleeps through the setup gets its entities when it wakes up, and
a doorbell paired later gets its own, each of them once.

An entity is unavailable while its coordinator fails, while the device no
longer reports its value or its member, and, for a camera paired with a hub,
while the hub reports it out of reach or does not answer itself.
An entity whose description tells when the device can use its value is also
unavailable while the device cannot.

Some entities keep a parameter of the actions of other entities of their
device, such as the step of the moves of the pan and tilt motor, and send
nothing to the device: the coordinator of the device keeps the value for
the actions, while the entity exists.

The helpers that read a snapshot the same way for several platforms live
here too: whether the device is reached through a hub, whether privacy mode
masks the lens, whether a camera has a white lamp of its own, which lens the
settings of a multi-lens camera are written for, and how a whole number the
wire spells as digits is read. So does the read of one query on demand, for
a write that depends on the latest state of the device.

Nothing is assumed after a write: the request is sent, then the device is
read again and the entity shows what the device answers. A write is sent
the way the description of an entity tells, by a single helper whatever the
platform. A device that applies a setting late is read once more after a
delay, which an entity can also plan for itself, and a move of the pan and
tilt motor, which changes no setting, is not followed by a read. A
failure of the client becomes a translated error, refused credentials start
the reauthentication of the config entry, and a device that changed its login
scheme has its entry reloaded.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
import re
from typing import Any, Final, override

from homeassistant.core import CALLBACK_TYPE, HassJob, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .client import (
    JsonObject,
    TapoKasaError,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    catalog,
)
from .const import DOMAIN, TapoKasaParameter
from .coordinator import (
    TapoKasaConfigEntry,
    TapoKasaCoordinator,
    credentials_refused,
    device_identifier,
    error_translation,
)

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


def is_child(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device is a camera reached through a hub."""
    return snapshot.info.parent_id is not None


def is_root(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device is reached directly rather than through a hub."""
    return snapshot.info.parent_id is None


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
    pairs = snapshot.get(catalog.CHIME_PAIRS, "mac_list")
    return {
        mac: str(position)
        for position, mac in enumerate(pairs if isinstance(pairs, list) else alarms, 1)
        if isinstance(mac, str) and mac in alarms
    }


def _lens_name(entry: JsonObject, lens: int) -> str:
    """Return the name given to a lens, its number when it has none."""
    return next(
        (
            name
            for key in ("chn_alias", "chn_name")
            if isinstance(name := entry.get(key), str) and name
        ),
        str(lens),
    )


def secondary_lenses(snapshot: TapoKasaSnapshot) -> Mapping[str, str]:
    """Return the lenses of a multi-lens camera beyond its main lens.

    The settings of a multi-lens camera address its main lens, which stands
    for the device. Each other lens is identified by its number as text and
    named by the name given to it. A camera lists each lens either as it is
    or wrapped in an object of its own.
    """
    listed = snapshot.get(catalog.LENSES, "system", "chn_info")
    entries = [
        (lens, entry)
        for item in (listed if isinstance(listed, list) else ())
        if isinstance(item, dict)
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
        snapshot.get(catalog.PRESETS, "preset", "preset", field)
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

    Any failure of the client is raised as a translated error. Refused
    credentials also start the reauthentication of the config entry, and a
    device that changed its login scheme has its entry reloaded.
    """
    try:
        return await exchange
    except TapoKasaError as err:
        coordinator.async_handle_failure(err)
        if credentials_refused(err):
            coordinator.config_entry.async_start_reauth_if_available(coordinator.hass)
        raise HomeAssistantError(**error_translation(err)) from err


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

    The entity exists once the value is reported, the device has the
    component, when one is named, and exists_fn agrees, when given: these
    settle what the presence of the value does not, such as a field inside
    the answer or a kind of device.

    With members_fn, the entity exists once per member that function lists
    in a snapshot, as identifier -> name, and the path holds MEMBER where the
    identifier of the member goes.

    available_fn, when given, tells whether the device can use the value
    now, beyond reporting it: the entity is unavailable while it cannot.
    """

    query: TapoKasaQuery
    path: tuple[str, ...] = ()
    component: str | None = None
    exists_fn: Callable[[TapoKasaSnapshot], bool] | None = None
    value_fn: Callable[[Any], Any] | None = None
    members_fn: Callable[[TapoKasaSnapshot], Mapping[str, str]] | None = None
    available_fn: Callable[[TapoKasaSnapshot], bool] | None = None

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

    def applies(self, snapshot: TapoKasaSnapshot) -> bool:
        """Tell whether the capabilities of a device call for the entity."""
        return (
            self.component is None or self.component in snapshot.info.components
        ) and (self.exists_fn is None or self.exists_fn(snapshot))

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


class TapoKasaEntity(CoordinatorEntity[TapoKasaCoordinator]):
    """Entity bound to one value of the snapshots of a device.

    Subclasses copy the snapshot into entity attributes in _apply(), which
    runs when the entity is created and on every coordinator update that
    reports the value of the entity, and read their value with _value().
    """

    _attr_has_entity_name = True

    entity_description: TapoKasaEntityDescription

    def __init__(
        self,
        coordinator: TapoKasaCoordinator,
        description: TapoKasaEntityDescription,
        member: str | None = None,
    ) -> None:
        """Initialize the entity of a device, or of one member of the device."""
        super().__init__(coordinator)
        self.entity_description = description
        self.member = member
        identifier = device_identifier(
            coordinator.config_entry.entry_id, coordinator.device.info
        )
        self._attr_unique_id = "_".join(
            filter(None, (identifier, description.key, member))
        )
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, identifier)})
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

    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Copy the snapshot into entity attributes."""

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
    ) -> None:
        """Send a request to the device of the entity, then read the device again.

        With native, the method of the request is a get, set or do verb.
        Without refresh, the device is not read afterwards; with a delay, it
        is read once more when the delay has passed, the latest write of the
        entity deciding when.
        """
        device = self.coordinator.device
        await async_execute(
            self.coordinator,
            device.async_native(request.method, request.params or {})
            if native
            else device.async_call(request.method, request.params),
        )
        if not refresh:
            return
        await self.coordinator.async_refresh()
        if refresh_delay is not None:
            self._async_refresh_in(refresh_delay)

    async def _async_write(
        self,
        description: TapoKasaWriteEntityDescription,
        request: TapoKasaRequest,
        *,
        native: bool | None = None,
    ) -> None:
        """Send a request the way a write description tells, then read the device.

        The description tells whether the method is a native verb, unless
        native says so for a description that depends on the snapshot, and
        whether and when the device is read again.
        """
        await self._async_send(
            request,
            native=description.native if native is None else native,
            refresh=description.refresh,
            refresh_delay=description.refresh_delay,
        )

    async def _async_move(
        self, request: TapoKasaRequest, *, native: bool = False
    ) -> None:
        """Send a request that moves the pan and tilt motor.

        The device layer stops a running patrol and sends the request again
        when the motor is busy. A move changes no setting the device reports,
        so the device is not read afterwards.
        """
        await self._async_send(request, native=native, refresh=False)

    async def _async_refresh_later(self, _now: datetime) -> None:
        """Read the device again, once the delay planned after a write passed."""
        self._refresh_later = None
        await self.coordinator.async_refresh()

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
    created twice.
    """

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

    for coordinator in entry.runtime_data.coordinators.values():
        entry.async_on_unload(
            coordinator.async_add_listener(
                add_reported := partial(_async_add_reported, coordinator, set())
            )
        )
        add_reported()
