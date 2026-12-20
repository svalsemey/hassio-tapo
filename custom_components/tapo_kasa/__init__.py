"""Tapo / Kasa integration for TP-Link cameras, doorbells, hubs and chimes.

The devices are driven on the local network only, through the client
package, a pure asyncio library without any Home Assistant import: it
identifies a device, logs in with the scheme the firmware asks for, reads
and writes its settings, and speaks the other services of a camera, its
media port, its ONVIF service and the ring announcements of the doorbells.
The HTTP session it uses is the shared one of Home Assistant, without
certificate verification since the devices sign their own certificates.

A config entry stands for one device reached directly. A hub shares its
connection with the cameras paired with it, so its entry covers the hub
together with these cameras. The connection parameters selected when the
device was identified are stored in the entry, so a setup logs in at once; a
device that announces another login scheme after a firmware update is
identified again, once, and the new parameters are stored, at a login
generation never lower than the one already known: the identification works
without credentials, so whatever answers in place of the device could
otherwise lower it to the login that sends a replayable form of the
password. The device reached directly must answer for the entry to be set
up; a paired camera that sleeps does not hold the setup back, and gets its
entities when it answers.

Each device has its own coordinator in the coordinator module, which
publishes a snapshot of the reads the device answers, at the pace its power
source allows, and turns the failures of the client into translated
exceptions. The runtime data of the entry holds these coordinators with the
resources the devices of the entry share: the media session of each device,
created on first use and left at unload, then refused, and, for a mains
powered camera or doorbell whose entry has the camera account, the ONVIF
access and the manager of its events.

A device that the TP-Link Smart Home integration of Home Assistant controls
as well is reported by a warning in the log: both integrations would share
the few sessions the device accepts.

The entry setup registers the devices before the platforms are set up, and
removes the ones the entry no longer reports. Once the entities listen, it
starts what runs beside the coordinators for the lifetime of the entry: the
subscription to the ONVIF events, held while at least one binary sensor
is enabled and feeding them, the synchronisation of the clock when the option asks for it, and the
registration with the ring listener, a single socket shared by every entry
and closed when Home Assistant stops, which feeds the event entities of the
doorbells. Each of them ends when the entry unloads.

The platforms describe their entities against the read catalogue of the
client and add them through the helper of the entity module, which creates
each entity when the device reports its value. The actions of the camera
entities are registered once, when the integration is set up, and the
recordings of the memory cards are offered by the media source, through an
authenticated view that keeps converted files in a cache. Removing an entry
deletes its part of that cache and its repair issue.
"""

from contextlib import suppress
import logging
from typing import Final

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .client import (
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDevice,
    TapoKasaError,
    TapoKasaUnsupportedError,
    async_connect,
    async_probe,
)
from .clock import async_start_clock
from .const import AUTOMATIC_PORTS, CONF_CONNECTION, DOMAIN
from .coordinator import (
    TapoKasaConfigEntry,
    TapoKasaCoordinator,
    TapoKasaRuntimeData,
    build_device_info,
    credentials_refused,
    device_identifier,
    error_translation,
    lockout_delay,
    renewed_connection,
)
from .events import TapoKasaEventManager, async_delete_issue, onvif_factory
from .media_view import async_remove_recordings
from .rings import async_start_rings
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

# Platforms forwarded for every device, each adding the entities that apply.
_PLATFORMS: Final = (
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SIREN,
    Platform.SWITCH,
    Platform.UPDATE,
)

# Domain of the TP-Link Smart Home integration of Home Assistant, which also
# discovers and controls cameras, hubs and doorbells of the Tapo range.
_TPLINK_DOMAIN: Final = "tplink"

# The integration is set up from config entries only.
CONFIG_SCHEMA: Final = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions of the integration."""
    async_setup_services(hass)
    return True


async def _async_connect(
    hass: HomeAssistant, entry: TapoKasaConfigEntry
) -> TapoKasaDevice:
    """Open the device of a config entry with its stored connection parameters.

    A device that announces another login scheme than the stored one is
    identified again, once, and the parameters found are stored in the entry
    before the device is opened with them. They keep the login generation
    known of the device when the identification announces a lower one.
    """
    session = async_get_clientsession(hass, verify_ssl=False)
    credentials = TapoKasaCredentials(
        username=entry.data[CONF_USERNAME], password=entry.data[CONF_PASSWORD]
    )
    connection = TapoKasaConnection.from_dict(
        {**entry.data[CONF_CONNECTION], CONF_HOST: (host := entry.data[CONF_HOST])}
    )
    try:
        return await async_connect(session, connection, credentials)
    except TapoKasaUnsupportedError as err:
        if err.scheme is None:
            raise
    _LOGGER.info("Identifying %s again because its login scheme changed", entry.title)
    connection = renewed_connection(
        connection,
        (
            await async_probe(
                session,
                host,
                port=None if connection.port in AUTOMATIC_PORTS else connection.port,
            )
        ).connection,
    )
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_CONNECTION: {
                key: value
                for key, value in connection.as_dict().items()
                if key != CONF_HOST
            },
        },
    )
    return await async_connect(session, connection, credentials)


@callback
def _async_register_devices(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Register the devices of a config entry and remove the ones it lost.

    The root device comes first, so that the cameras paired with it are
    linked to it. A device the entry lost is removed from the registry.
    """
    registry = dr.async_get(hass)
    device_ids: list[str] = []
    for coordinator in entry.runtime_data.coordinators.values():
        device_ids.append(
            registry.async_get_or_create_from_info(
                config_entry_id=entry.entry_id,
                device_info=build_device_info(
                    entry.entry_id,
                    coordinator.device.info,
                    via_device_id=next(iter(device_ids), None),
                ),
            ).id
        )
    for device_entry in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if device_entry.id not in device_ids:
            registry.async_remove_device(device_entry.id)


@callback
def _async_warn_shared_device(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Warn when the TP-Link Smart Home integration also controls the device.

    The device is recognised by its host or by its MAC address, the unique
    id both integrations give their entries.
    """
    if any(
        other.data.get(CONF_HOST) == entry.data[CONF_HOST]
        or (entry.unique_id is not None and other.unique_id == entry.unique_id)
        for other in hass.config_entries.async_entries(
            _TPLINK_DOMAIN, include_ignore=False, include_disabled=False
        )
    ):
        _LOGGER.warning(
            "%s is also set up in the TP-Link Smart Home integration, with which "
            "it shares the few sessions of the device",
            entry.title,
        )


async def async_setup_entry(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Set up the config entry of one device and of the cameras paired with it."""
    try:
        device = await _async_connect(hass, entry)
    except TapoKasaError as err:
        if credentials_refused(err):
            raise ConfigEntryAuthFailed(**error_translation(err)) from err
        raise ConfigEntryNotReady(
            **error_translation(err), retry_after=lockout_delay(err)
        ) from err
    entry.async_on_unload(device.async_close)
    _async_warn_shared_device(hass, entry)

    root = TapoKasaCoordinator(hass, entry, device)
    children = {
        child.info.device_id: TapoKasaCoordinator(hass, entry, child, hub=root)
        for child in device.children
    }
    await root.async_config_entry_first_refresh()
    # The refreshes follow one another since the children share the connection
    # of the hub. A camera that sleeps or is out of reach is read later.
    for coordinator in children.values():
        with suppress(ConfigEntryNotReady):
            await coordinator.async_config_entry_first_refresh()

    onvif = onvif_factory(hass, entry, device.info)
    entry.runtime_data = TapoKasaRuntimeData(
        device=device,
        coordinators={device.info.device_id: root} | children,
        onvif=onvif,
        events=None if onvif is None else TapoKasaEventManager(hass, entry, onvif),
    )
    # A media service requested after the unload is refused rather than
    # created, even when the entry never used one.
    entry.async_on_unload(entry.runtime_data.media.async_close)
    _async_register_devices(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)

    # What runs beside the coordinators starts once the entities listen to it,
    # as background tasks or registrations that end when the entry unloads.
    if (events := entry.runtime_data.events) is None:
        # A camera account the entry no longer has leaves no repair issue.
        async_delete_issue(hass, entry.entry_id)
    else:
        events.async_start()
    async_start_clock(hass, entry)
    await async_start_rings(hass, entry)


async def async_unload_entry(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Unload a config entry.

    The connection of the device, its media sessions and the registration
    with the ring listener are closed by the unload callbacks registered when
    they were opened, and the background tasks of the entry, the events and
    the clock, are cancelled with it.
    """
    await hass.config_entries.async_unload_platforms_or_raise(entry, _PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Delete the repair issue and the cached recordings of a removed config entry."""
    async_delete_issue(hass, entry.entry_id)
    await async_remove_recordings(hass, entry)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: TapoKasaConfigEntry, device_entry: dr.AnyDeviceEntry
) -> bool:
    """Allow the removal of a device the config entry does not report.

    An entry that is not loaded reports nothing: any of its devices can be
    removed, and comes back at the next setup if it still exists.
    """
    return (
        entry.state is not ConfigEntryState.LOADED
        or device_entry.identifiers.isdisjoint(
            (DOMAIN, device_identifier(entry.entry_id, coordinator.device.info))
            for coordinator in entry.runtime_data.coordinators.values()
        )
    )
