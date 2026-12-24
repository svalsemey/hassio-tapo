"""Clock synchronisation of a Tapo / Kasa config entry.

A device kept off the internet cannot reach a time server, and its clock
drifts away from the real time, which dates its recordings, its events and
the schedules it runs wrongly. With the time_sync option, the clock of the
device is set from the one of Home Assistant when the entry is set up, then
every hour.

A camera takes the time through ONVIF only, under the camera account: the
control channel of the camera vocabulary only sets the time zone. An entry
of a camera without the camera account therefore cannot have its clock set,
which is logged once. The time is sent in UTC and the time zone and daylight
saving flag of the device are left as they are.

A SMART hub takes the time through its own control channel, as Unix seconds
along with its offset from UTC and its time zone, which are sent back as the
hub last answered them: no other account is needed. A chime only reads the
time, so its clock is left alone.

The synchronisation runs as a background task of the config entry, started
by the entry setup, so that it ends when the entry is unloaded. A failure is
logged as a warning when the previous attempt succeeded, then at debug level
while it lasts. The clock button of the device sets the clock once, through
the same helpers, whatever the option says.
"""

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
import logging
from typing import Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .client import (
    TapoKasaDeviceInfo,
    TapoKasaDeviceKind,
    TapoKasaDialect,
    TapoKasaError,
    TapoKasaOnvifClient,
    TapoKasaRequest,
    TapoKasaSnapshot,
    as_object,
    catalog,
)
from .const import CONF_TIME_SYNC, DEFAULT_TIME_SYNC, DOMAIN
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator

_LOGGER = logging.getLogger(__name__)

# Seconds between two settings of the clock, short enough for the drift of a
# device clock to stay below a second or two.
_SYNC_INTERVAL: Final = 3600


async def async_set_clock(client: TapoKasaOnvifClient) -> None:
    """Set the clock of a device to the current time of Home Assistant."""
    await client.async_set_time(dt_util.utcnow())


def sets_own_clock(info: TapoKasaDeviceInfo) -> bool:
    """Tell whether a device takes the time through its control channel.

    Only a SMART hub with the time component does.
    """
    return (
        info.dialect is TapoKasaDialect.SMART
        and info.kind is TapoKasaDeviceKind.HUB
        and catalog.TIME_COMPONENT in info.components
    )


def clock_request(snapshot: TapoKasaSnapshot) -> TapoKasaRequest:
    """Return the request that sets the clock of a SMART hub from Home Assistant.

    The offset from UTC and the time zone go back as the latest read of the
    clock in the snapshot answered them, and are left out when it did not.
    """
    return catalog.set_clock(
        int(dt_util.utcnow().timestamp()), as_object(snapshot.get(catalog.SMART_TIME))
    )


async def async_set_hub_clock(coordinator: TapoKasaCoordinator) -> None:
    """Set the clock of the SMART hub of a coordinator to the time of Home Assistant."""
    request = clock_request(coordinator.data)
    await coordinator.device.async_call(request.method, request.params)


async def _async_keep_clock(
    entry: TapoKasaConfigEntry, set_clock: Callable[[], Awaitable[None]]
) -> None:
    """Set the clock of the device now, then every hour, until cancelled."""
    failing = False
    while True:
        try:
            await set_clock()
        except TapoKasaError as err:
            _LOGGER.log(
                logging.DEBUG if failing else logging.WARNING,
                "Clock of %s not set: %s",
                entry.title,
                err,
            )
            failing = True
        else:
            if failing:
                _LOGGER.info("Clock of %s is set again", entry.title)
            failing = False
        await asyncio.sleep(_SYNC_INTERVAL)


@callback
def async_start_clock(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Start keeping the clock of the device of an entry in step, if asked."""
    if not entry.options.get(CONF_TIME_SYNC, DEFAULT_TIME_SYNC):
        return
    runtime = entry.runtime_data
    if sets_own_clock(info := runtime.device.info):
        set_clock = partial(async_set_hub_clock, runtime.coordinators[info.device_id])
    elif (factory := runtime.onvif) is not None:
        set_clock = partial(async_set_clock, factory())
    else:
        _LOGGER.warning(
            "Clock of %s cannot be set: it needs the camera account of a mains"
            " powered camera or doorbell, or a hub that keeps a clock",
            entry.title,
        )
        return
    entry.async_create_background_task(
        hass, _async_keep_clock(entry, set_clock), f"{DOMAIN} clock of {entry.title}"
    )
