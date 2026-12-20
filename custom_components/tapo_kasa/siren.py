"""Siren platform of the Tapo / Kasa integration.

A siren sounds and stops the alarm of a device: the siren of a hub, or the
alarm a camera or a doorbell sounds on a detection, which can also be
triggered by hand. The sound, volume and duration of the alarm are settings
of the device, shown by the select and number platforms: turning the siren on
takes no parameter, since the device would store any of them as its new
setting.

A hub always reports whether its siren sounds. A camera reports its alarm
settings through one of several reads, depending on its firmware, and the
siren exists as soon as one of them answers. Only some cameras, and the
cameras paired with a hub, report whether their alarm sounds and accept it
being switched by its status; the others take a manual alarm order and
report nothing while it sounds, so their siren shows an unknown, assumed
state. A manual order the camera refuses is sent again as a status change.

A sounding siren stops by itself once its duration has passed: the device is
read again at that moment, so the siren does not show an alarm that has
already ended until the next refresh.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, override

from homeassistant.components.siren import (
    SirenEntity,
    SirenEntityDescription,
    SirenEntityFeature,
)
from homeassistant.core import HassJob, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .client import (
    JsonObject,
    TapoKasaDevice,
    TapoKasaDeviceError,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    catalog,
)
from .coordinator import TapoKasaConfigEntry
from .entity import (
    TapoKasaWriteEntity,
    TapoKasaWriteEntityDescription,
    async_execute,
    async_track_entities,
)

# Writes go through the single connection of a device, one at a time.
PARALLEL_UPDATES = 1

# Member of a siren status read that tells whether the siren sounds.
_STATUS: Final = "status"

# Value of the status of a siren while it is silent; any other means it sounds.
_SILENT: Final = "off"

# Member of a siren status read that holds the seconds the siren still sounds.
_TIME_LEFT: Final = "time_left"

# Method that switches a siren by its status.
_STATUS_METHOD: Final = "setSirenStatus"

# Native verb that starts or stops the alarm of a camera by hand.
_MANUAL_VERB: Final = "do"

# Path of the action, start or stop, inside the payload of the manual alarm.
_MANUAL_ALARM: Final = ("msg_alarm", "manual_msg_alarm", "action")

# Path of the switch of the alarm inside the reads of current and older camera
# firmware, which hold the same section of alarm settings.
_ALARM_ENABLED: Final = ("msg_alarm", "chn1_msg_alarm_info", "enabled")

# Seconds added to the time a siren still sounds before the device is read
# again, so that the read comes after the device stopped the siren.
_END_MARGIN: Final = 1


@dataclass(frozen=True, kw_only=True)
class TapoKasaSirenEntityDescription(
    TapoKasaWriteEntityDescription, SirenEntityDescription
):
    """Describe a siren, the reads that make it exist and the one of its status.

    The siren exists as soon as its query, or one of the fallbacks after it,
    reports a value; the first one that does is the value the siren follows
    for its availability. The status query tells whether the siren sounds and
    for how long still. The siren is switched by writing its status in the
    form encode_fn gives it.
    """

    fallbacks: tuple[tuple[TapoKasaQuery, tuple[str, ...]], ...] = ()
    status_query: TapoKasaQuery
    encode_fn: Callable[[Any], Any] | None = catalog.on_off

    @override
    def read(self, snapshot: TapoKasaSnapshot, member: str | None = None) -> Any:
        """Return the value of the first read that reports one, None if none does."""
        return next(
            (
                value
                for query, path in ((self.query, self.path), *self.fallbacks)
                if (value := snapshot.get(query, *path)) is not None
            ),
            None,
        )

    def sounding(self, snapshot: TapoKasaSnapshot) -> bool | None:
        """Tell whether the siren sounds, None when the device does not report it."""
        if (status := snapshot.get(self.status_query, _STATUS)) is None:
            return None
        return bool(status != _SILENT)

    def time_left(self, snapshot: TapoKasaSnapshot) -> int:
        """Return the seconds the siren still sounds, 0 when not reported."""
        seconds = snapshot.get(self.status_query, _TIME_LEFT)
        return seconds if type(seconds) is int and seconds > 0 else 0


def _manual_alarm(sound: bool) -> JsonObject:
    """Return the payload that starts or stops the alarm of a camera by hand."""
    return catalog.nest(*_MANUAL_ALARM, value="start" if sound else "stop")


async def _async_manual_alarm(
    device: TapoKasaDevice, sound: bool, fallback: TapoKasaRequest
) -> None:
    """Start or stop the alarm of a camera by hand, by its status if refused.

    Only a plain refusal of the manual order leads to the status request: a
    failure of the connection, of the credentials or of a hub that lost the
    camera would fail it just as well. When the status request is refused
    too, the refusal of the manual order is the one raised.
    """
    try:
        await device.async_native(_MANUAL_VERB, _manual_alarm(sound))
    except TapoKasaDeviceError as refusal:
        if type(refusal) is not TapoKasaDeviceError:
            raise
        try:
            await device.async_call(fallback.method, fallback.params)
        except TapoKasaDeviceError as err:
            if type(err) is not TapoKasaDeviceError:
                raise
            raise refusal from err


# Sirens of a device. No device answers the reads of both, hence the shared
# key.
SIRENS: Final = (
    TapoKasaSirenEntityDescription(
        key="siren",
        translation_key="siren",
        query=catalog.HUB_SIREN_STATUS,
        path=(_STATUS,),
        status_query=catalog.HUB_SIREN_STATUS,
        method=_STATUS_METHOD,
        write_path=("siren", _STATUS),
    ),
    # The alarm of a camera, from the flat read of battery powered cameras and
    # of those paired with a hub, then from the reads of current firmware,
    # with and without the ranges, then from the read of older firmware.
    TapoKasaSirenEntityDescription(
        key="siren",
        translation_key="siren",
        query=catalog.ALARM_CONFIG,
        path=("enabled",),
        fallbacks=(
            (catalog.ALERT_CONFIG, _ALARM_ENABLED),
            (catalog.ALERT_CONFIG_BASIC, _ALARM_ENABLED),
            (catalog.ALARM_INFO, _ALARM_ENABLED),
        ),
        status_query=catalog.SIREN_STATUS,
        method=_STATUS_METHOD,
        write_path=("msg_alarm", _STATUS),
    ),
)


class TapoKasaSiren(TapoKasaWriteEntity, SirenEntity):
    """Siren that sounds and stops the alarm of a device."""

    entity_description: TapoKasaSirenEntityDescription

    _attr_supported_features = SirenEntityFeature.TURN_ON | SirenEntityFeature.TURN_OFF

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read whether the siren sounds, assumed when the device does not tell."""
        self._attr_is_on = self.entity_description.sounding(snapshot)
        self._attr_assumed_state = self._attr_is_on is None

    @override
    async def async_added_to_hass(self) -> None:
        """Plan a read of the device for the end of an alarm already sounding."""
        await super().async_added_to_hass()
        self._async_plan_end()

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Apply the latest snapshot, then plan a read for the end of the alarm."""
        super()._handle_coordinator_update()
        self._async_plan_end()

    @callback
    def _async_plan_end(self) -> None:
        """Read the device again once a sounding siren is due to stop by itself.

        The latest snapshot decides: a new one replaces the read planned
        after the previous one. A failed refresh plans nothing, since the
        snapshot it leaves is the previous one.
        """
        self._async_cancel_refresh()
        description = self.entity_description
        if (
            self.coordinator.last_update_success
            and description.sounding(snapshot := self.coordinator.data)
            and (seconds := description.time_left(snapshot))
        ):
            self._refresh_later = async_call_later(
                self.hass,
                seconds + _END_MARGIN,
                HassJob(self._async_refresh_later, cancel_on_shutdown=True),
            )

    @override
    async def async_turn_on(self, **_kwargs: Any) -> None:
        """Sound the siren."""
        await self._async_sound(True)

    @override
    async def async_turn_off(self, **_kwargs: Any) -> None:
        """Stop the siren."""
        await self._async_sound(False)

    async def _async_sound(self, sound: bool) -> None:
        """Start or stop the siren, then read the device again.

        A device that reports whether its siren sounds, and a camera paired
        with a hub, which relays no manual order, are switched by the status
        of their siren; any other camera is given a manual order.
        """
        snapshot = self.coordinator.data
        if (
            self.entity_description.sounding(snapshot) is not None
            or snapshot.info.parent_id
        ):
            await self._async_set(sound)
            return
        await async_execute(
            self.coordinator,
            _async_manual_alarm(
                self.coordinator.device,
                sound,
                self.entity_description.request(sound),
            ),
        )
        await self.coordinator.async_refresh()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sirens of a device and of the cameras paired with it."""
    async_track_entities(entry, async_add_entities, TapoKasaSiren, SIRENS)
