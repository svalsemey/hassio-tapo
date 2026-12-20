"""Clock synchronisation of a Tapo / Kasa config entry.

A camera kept off the internet cannot reach a time server, and its clock
drifts away from the real time, which dates its recordings and its events
wrongly. With the time_sync option, the clock of the device is set from the
one of Home Assistant when the entry is set up, then every hour.

The clock is set through ONVIF, under the camera account, which is the only
channel on which these devices take a time: the control channel of the
camera vocabulary only sets the time zone, and the one of the chimes only
reads the time. An entry without the camera account therefore cannot have
its clock set, which is logged once. The time is sent in UTC and the time
zone and daylight saving flag of the device are left as they are.

The synchronisation runs as a background task of the config entry, started
by the entry setup, so that it ends when the entry is unloaded. A failure is
logged as a warning when the previous attempt succeeded, then at debug level
while it lasts. The clock button of the device sets the clock once, through
the same helper, whatever the option says.
"""

import asyncio
import logging
from typing import Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .client import TapoKasaError, TapoKasaOnvifClient
from .const import CONF_TIME_SYNC, DEFAULT_TIME_SYNC, DOMAIN
from .coordinator import TapoKasaConfigEntry

_LOGGER = logging.getLogger(__name__)

# Seconds between two settings of the clock, short enough for the drift of a
# camera clock to stay below a second or two.
_SYNC_INTERVAL: Final = 3600


async def async_set_clock(client: TapoKasaOnvifClient) -> None:
    """Set the clock of a device to the current time of Home Assistant."""
    await client.async_set_time(dt_util.utcnow())


async def _async_keep_clock(
    entry: TapoKasaConfigEntry, client: TapoKasaOnvifClient
) -> None:
    """Set the clock of the device now, then every hour, until cancelled."""
    failing = False
    while True:
        try:
            await async_set_clock(client)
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
    if (factory := entry.runtime_data.onvif) is None:
        _LOGGER.warning(
            "Clock of %s cannot be set: it needs the camera account of a mains"
            " powered camera or doorbell",
            entry.title,
        )
        return
    entry.async_create_background_task(
        hass, _async_keep_clock(entry, factory()), f"{DOMAIN} clock of {entry.title}"
    )
