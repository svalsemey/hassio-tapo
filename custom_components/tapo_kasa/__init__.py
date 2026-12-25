"""Tapo / Kasa integration for TP-Link cameras, doorbells, hubs and chimes.

The devices are driven on the local network only, through the client
package, a pure asyncio library without any Home Assistant import: it
identifies a device, logs in with the scheme the firmware asks for, reads
and writes its settings, and speaks the other services of a camera, its
media port, its ONVIF service and the ring announcements of the doorbells.
The HTTP session it uses is the shared one of Home Assistant, without
certificate verification since the devices sign their own certificates.

A config entry stands for one device reached directly. A hub shares its
connection with the devices paired with it, so its entry covers the hub
together with these devices, which it pairs and forgets while the entry
runs. A camera or a doorbell paired with a hub that has an entry of its own
is left to that entry, which reaches it directly with everything it offers,
whether the hub lists it with the MAC address of the entry or under the
identifier the device reported at the login of the flow that added the
entry, reauthenticated it or gave it a new address, which stores it with
the kind of the device: the hub relays for it while no enabled entry holds
it, and the coordinator of the hub follows the config entries Home Assistant
signals as they come, change and go, so that the device changes hands
without a reload.

The connection parameters selected when the device was identified are
stored in the entry, so a setup logs in at once; a device that announces
another login scheme after a firmware update, or refuses the stored one, is
identified again, once, and the new parameters are stored once the device
logged in with them, provided they are not weaker than the stored ones: the
identification works without credentials, so whatever answers in place of
the device could otherwise move the entry to a login scheme that hands it
the password, lower the login generation to the one that sends a
replayable form of it, or raise the stored scheme above the one the device
speaks, which every later setup would then refuse as weaker. Another
dialect or a weaker login scheme is refused, and a lower generation gives
way to the stored one. A device that still refuses the login after that, or
that only offers a weaker one, raises a repair issue with the steps that let
it in, at once when it turns the logins of local applications away, and
otherwise at the second such refusal since the last successful login, even
when other setup attempts failed in between, since a device that is starting
after a firmware update may not offer its new scheme yet. Its setup is tried
again later, without asking for credentials that are not known to be wrong.
The device reached directly must answer for the entry to be set up, and one
that stays unreachable for hours across the setup attempts raises the repair
issue of an unreachable device; a paired camera that sleeps does not hold
the setup back, and gets its entities when it answers, and a sub-GHz device
sends nothing during the setup, whatever their number.

Each device has its own coordinator in the coordinator module, which
publishes a snapshot of the reads the device answers, at the pace its power
source allows, and turns the failures of the client into translated
exceptions and repair issues. The coordinator of the device reached directly
reloads the entry once that device runs another firmware than the one its
setup read, since the components of a device are only read when it connects.
The runtime data of the entry holds these coordinators with the resources
the devices of the entry share: the media session of each device, created on
first use and left at unload, then refused, for a mains powered camera or
doorbell whose entry has the camera account, the ONVIF access and the
manager of its events, and for a hub, the poller of the trigger logs of its
children.

A device that the TP-Link Smart Home integration of Home Assistant controls
as well is reported by a warning in the log: both integrations would share
the few sessions the device accepts. That integration is recognised by its
config entries, through the host of the device or its MAC address, the
unique id both integrations give their entries, and by the registry devices
it registers under the identifier of the device, which is how it knows a
camera it reaches through a hub, registered there without a MAC address.

The entry setup registers the device reached directly before its first
refresh, which registers the devices paired with it, and the devices the
entry no longer reports leave the registry once enough complete child lists
say so. A paired device can be removed by hand, with its repair issues,
unless the latest read of its list on the hub got the list in full and the
list holds it, and comes back if a list read in full holds it again; the
device reached directly and a device the hub lists cannot, and the refusal
tells the user why and what to do instead. Once the entities listen, the
setup starts what runs beside the coordinators for the lifetime of the
entry: the subscription to the ONVIF events, held while at least one binary
sensor is enabled and feeding them, the poller of the trigger logs of a hub,
the synchronisation of the clock when the option asks for it, and the
registration with the ring listener, a single socket shared by every entry
and closed when Home Assistant stops, which feeds the event entities of the
doorbells. Each of them ends when the entry unloads.

The platforms describe their entities against the read catalogue of the
client and add them through the helper of the entity module, which creates
each entity when the device reports its value, including on the devices a
hub pairs later. The actions of the camera entities are registered once,
when the integration is set up, and the recordings of the memory cards are
offered by the media source, through an authenticated view that keeps
converted files in a cache. Removing an entry deletes its part of that
cache, and Home Assistant deletes its repair issues with it.
"""

from collections import Counter
from functools import partial
import logging
from typing import Final

from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.typing import ConfigType
from homeassistant.util.hass_dict import HassKey

from .client import (
    AUTOMATIC_PORTS,
    TapoKasaCompatibilityError,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDevice,
    TapoKasaDeviceKind,
    TapoKasaEncryption,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaUnsupportedError,
    async_connect,
    async_probe,
    async_probe_spake,
)
from .clock import async_start_clock
from .const import CHILD_REMOVAL_LISTS, CONF_CONNECTION, DOMAIN
from .coordinator import (
    TapoKasaConfigEntry,
    TapoKasaCoordinator,
    TapoKasaRuntimeData,
    async_follow_reachability,
    async_forget_children,
    async_raise_lockout_issue,
    credentials_refused,
    error_translation,
    lockout_delay,
    renewed_connection,
    shown_name,
    translation,
)
from .events import TapoKasaEventManager, async_delete_issue, onvif_factory
from .hub_events import TapoKasaHubEvents
from .issues import (
    TapoKasaIssue,
    async_clear_device_issues,
    async_clear_issue,
    async_raise_issue,
)
from .media_view import async_remove_recordings
from .rings import async_start_rings
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

# Platforms forwarded for every device, each adding the entities that apply.
_PLATFORMS: Final = (
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.CLIMATE,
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

# Repair issues of refused logins, which a successful login ends.
_LOGIN_ISSUES: Final = (
    TapoKasaIssue.LOGIN_SCHEME,
    TapoKasaIssue.THIRD_PARTY_COMPATIBILITY,
    TapoKasaIssue.DEVICE_LOCKED,
)

# Setup attempts since the last successful login whose identification ends
# with a login scheme the client cannot use, or a weaker one, before the
# repair issue of the login scheme is raised: a device that is starting after
# a firmware update may offer nothing usable at the first attempt and its new
# scheme at the next.
_SCHEME_FAILURES: Final = 2

# Key of the count of setup attempts since the last successful login whose
# identification failed so, by config entry id, in the data of Home
# Assistant, since an entry whose setup fails has no runtime data.
_SCHEME_REFUSALS: Final = HassKey[Counter[str]](f"{DOMAIN}_scheme_refusals")

# Seconds a setup waits at least before it logs in again to a device that
# refuses the logins of local applications, so that its handshakes are
# spaced while the user changes the setting. The wait of Home Assistant,
# which doubles at each failed setup up to ten minutes, takes over once it
# is longer.
_COMPATIBILITY_RETRY: Final = 30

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

    A device that announces another login scheme than the stored one, or
    refuses the stored one as it does while its Third-Party Compatibility
    setting is off, is identified again, and the device is opened with the
    parameters found, which are stored in the entry once it logged in with
    them: a transient or forged answer can give parameters that no login
    confirms, and the stored ones, against which the next identification is
    compared, stay those of the latest successful login. They keep the login
    generation known of the device when the identification announces a
    lower one, and are refused when they name another dialect or a weaker
    login scheme. A device that names the SPAKE2+ login, or turns the logins
    of local applications away, is asked for that login alone first, since
    its UDP announcement may still name the refused scheme; the full
    identification follows only when the device offers nothing or refuses
    that login as well, unless that login reports the setting, which
    settles the cause. A camera refuses its older login alike while the
    setting is not applied to it and once it only speaks the SPAKE2+ login,
    so the SPAKE2+ login is taken either way. While the setting is off, the
    camera takes the SPAKE2+ registration and refuses every proof as it
    refuses a wrong password, which starts the reauthentication, whose form
    names the setting: only a camera that refuses the registration itself
    reports the setting. A device that still refuses the login raises the
    repair issue of its cause: the setting of the Tapo app at once when the
    login reports it, and otherwise its login scheme, which covers
    parameters refused as weaker, once the identification failed so at an
    earlier setup attempt too, since the last successful login. A device of
    a family the client does not drive is not identified again.
    """
    session = async_get_clientsession(hass, verify_ssl=False)
    connect = partial(
        async_connect,
        session,
        credentials=TapoKasaCredentials(
            username=entry.data[CONF_USERNAME], password=entry.data[CONF_PASSWORD]
        ),
        removal_lists=CHILD_REMOVAL_LISTS,
    )
    known = TapoKasaConnection.from_dict(
        {**entry.data[CONF_CONNECTION], CONF_HOST: (host := entry.data[CONF_HOST])}
    )
    try:
        return await connect(known)
    except (TapoKasaUnsupportedError, TapoKasaCompatibilityError) as err:
        if isinstance(err, TapoKasaUnsupportedError) and err.scheme is None:
            raise
        spake = known.encryption is not TapoKasaEncryption.TPAP and (
            isinstance(err, TapoKasaCompatibilityError)
            or err.scheme == TapoKasaEncryption.TPAP
        )
    _LOGGER.info(
        "Identifying %s again because it refuses its stored login scheme",
        entry.title,
    )
    port = None if known.port in AUTOMATIC_PORTS else known.port

    async def async_renew(found: TapoKasaConnection) -> TapoKasaDevice:
        """Open the device with the parameters found, then store them."""
        device = await connect(connection := renewed_connection(known, found))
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
        return device

    try:
        if (
            spake
            and (found := await async_probe_spake(session, known, port=port))
            is not None
        ):
            try:
                return await async_renew(found)
            except TapoKasaUnsupportedError:
                _LOGGER.info(
                    "%s refuses the SPAKE2+ login it offers, identifying it in full",
                    entry.title,
                )
        return await async_renew(
            (await async_probe(session, host, port=port)).connection
        )
    except (TapoKasaUnsupportedError, TapoKasaCompatibilityError) as err:
        refusals = hass.data.setdefault(_SCHEME_REFUSALS, Counter())
        if not (compatibility := isinstance(err, TapoKasaCompatibilityError)):
            refusals[entry.entry_id] += 1
        if compatibility or refusals[entry.entry_id] >= _SCHEME_FAILURES:
            async_raise_issue(
                hass,
                TapoKasaIssue.THIRD_PARTY_COMPATIBILITY
                if compatibility
                else TapoKasaIssue.LOGIN_SCHEME,
                entry_id=entry.entry_id,
                identifier=entry.entry_id,
                name=entry.title,
            )
        raise


@callback
def _async_warn_shared_device(
    hass: HomeAssistant, entry: TapoKasaConfigEntry, device_id: str
) -> None:
    """Warn when the TP-Link Smart Home integration also controls the device.

    The device is recognised by its host or by its MAC address, the unique
    id both integrations give their entries, and by its identifier, under
    which that integration registers each device it controls, whichever of
    its entries owns it. A device paired with a hub of that integration is
    only known there by its identifier, since it is registered under the
    entry of the hub without a MAC address.
    """
    tplink = {
        other.entry_id: other
        for other in hass.config_entries.async_entries(
            _TPLINK_DOMAIN, include_ignore=False, include_disabled=False
        )
    }
    if any(
        other.data.get(CONF_HOST) == entry.data[CONF_HOST]
        or (entry.unique_id is not None and other.unique_id == entry.unique_id)
        for other in tplink.values()
    ) or any(
        device.config_entry_id in tplink
        for device in dr.async_get(hass).async_get_devices(
            identifiers={(_TPLINK_DOMAIN, device_id)}
        )
    ):
        _LOGGER.warning(
            "%s is also set up in the TP-Link Smart Home integration, with which "
            "it shares the few sessions of the device",
            entry.title,
        )


async def async_setup_entry(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Set up the config entry of one device and of the devices paired with it.

    A device that cannot be reached counts towards its outage, whose repair
    issue a device that keeps failing the setup for hours gets whatever its
    power source, which is not known before it answers: none of its
    entities works meanwhile.
    """
    try:
        device = await _async_connect(hass, entry)
    except TapoKasaError as err:
        async_follow_reachability(hass, entry, err)
        if isinstance(err, TapoKasaLockoutError):
            async_raise_lockout_issue(hass, entry, err)
        if credentials_refused(err):
            raise ConfigEntryAuthFailed(**error_translation(err)) from err
        raise ConfigEntryNotReady(
            **error_translation(err),
            retry_after=_COMPATIBILITY_RETRY
            if isinstance(err, TapoKasaCompatibilityError)
            else lockout_delay(err),
        ) from err
    entry.async_on_unload(device.async_close)
    async_follow_reachability(hass, entry, None)
    hass.data.setdefault(_SCHEME_REFUSALS, Counter()).pop(entry.entry_id, None)
    for issue in _LOGIN_ISSUES:
        async_clear_issue(hass, issue, entry.entry_id)
    _async_warn_shared_device(hass, entry, device.info.device_id)

    onvif = onvif_factory(hass, entry, device.info)
    root = TapoKasaCoordinator(hass, entry, device)
    runtime = entry.runtime_data = TapoKasaRuntimeData(
        device=device,
        coordinators=root.coordinators,
        media=root.media,
        onvif=onvif,
        events=None if onvif is None else TapoKasaEventManager(hass, entry, onvif),
        triggers=TapoKasaHubEvents(hass, entry, device)
        if device.info.kind is TapoKasaDeviceKind.HUB
        else None,
    )
    # A media service requested after the unload is refused rather than
    # created, even when the entry never used one.
    entry.async_on_unload(runtime.media.async_close)
    root.async_register_device()
    # The first refresh of the root adds the coordinators of the children.
    await root.async_config_entry_first_refresh()
    # Their refreshes follow one another since the children share the
    # connection of the hub. A camera that sleeps or is out of reach is read
    # later, and a sub-GHz device sends nothing before the setup returns.
    # The first refresh logs no failure and the later ones only log a change,
    # so a child that does not answer here is logged as unavailable once,
    # before the line Home Assistant logs when it answers again.
    for coordinator in [*runtime.coordinators.values()]:
        if coordinator is not root:
            try:
                await coordinator.async_config_entry_first_refresh()
            except ConfigEntryNotReady:
                _LOGGER.info(
                    "%s is unavailable: %s",
                    coordinator.name,
                    coordinator.last_exception,
                )

    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)

    # What runs beside the coordinators starts once the entities listen to it,
    # as background tasks or registrations that end when the entry unloads.
    # The devices a hub relays for follow the entries that hold some of them,
    # which its refreshes check as well.
    entry.async_on_unload(
        async_dispatcher_connect(
            hass, SIGNAL_CONFIG_ENTRY_CHANGED, root.async_follow_entries
        )
    )
    if (events := runtime.events) is None:
        # A camera account the entry no longer has leaves no repair issue.
        async_delete_issue(hass, entry.entry_id)
    else:
        events.async_start()
    if (triggers := runtime.triggers) is not None:
        triggers.async_start()
        entry.async_on_unload(triggers.async_stop)
    async_start_clock(hass, entry)
    await async_start_rings(hass, entry)


async def async_unload_entry(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Unload a config entry.

    The connection of the device, its media sessions and the registration
    with the ring listener are closed by the unload callbacks registered when
    they were opened, and the background tasks of the entry, the events,
    the trigger logs, the clock and the reads planned after writes, are
    cancelled with it.
    """
    await hass.config_entries.async_unload_platforms_or_raise(entry, _PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: TapoKasaConfigEntry) -> None:
    """Delete the cached recordings of a removed config entry and forget its failures.

    The failures forgotten are its outage and its failed identifications,
    together with when the devices paired with its hub were registered and
    the record of the cameras its hub lists apart from its child list.
    Its repair issues are linked to it, so Home Assistant deletes them.
    """
    async_follow_reachability(hass, entry, None)
    await async_forget_children(hass, entry)
    hass.data.setdefault(_SCHEME_REFUSALS, Counter()).pop(entry.entry_id, None)
    await async_remove_recordings(hass, entry)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: TapoKasaConfigEntry, device_entry: dr.AnyDeviceEntry
) -> bool:
    """Allow the removal of a device the config entry does not report.

    The device reached directly stands for the entry, which is removed in
    its place, so it is always refused. An entry that is not loaded reports
    nothing else: any other of its devices can be removed, and comes back at
    the next setup if it still exists. A device paired with a hub is only
    reported while the latest read of its list on the hub got the list in
    full and the list holds it: one the list read in full misses, even while
    the client waits for more lists before it lets the device go, and one
    the latest read did not get in full, refused by the hub among others,
    which tells nothing of it, can be removed. Its coordinator is let go
    with it, so that the device and its entities come back if a list read
    in full holds it again. A device the hub still lists is refused:
    unpairing it from the hub, which the button of a sub-GHz device does,
    removes it. A registry device that several devices of the entry share
    is refused while the hub lists any of them, and otherwise lets them all
    go. A device another entry holds has no coordinator here, and can be
    removed. The repair issues of every device removed are deleted, whether
    a coordinator stood for it or not.

    A refusal raises a translated HomeAssistantError that tells the reason
    and what to do, with the names of the device and of its hub, which Home
    Assistant shows as it is rather than a refusal without a reason.
    """
    if (DOMAIN, entry.entry_id) in device_entry.identifiers:
        raise HomeAssistantError(
            **translation(
                "remove_root_device", device=shown_name(device_entry, entry.title)
            )
        )
    if entry.state is ConfigEntryState.LOADED:
        coordinators = [
            coordinator
            for coordinator in entry.runtime_data.coordinators.values()
            if (DOMAIN, coordinator.identifier) in device_entry.identifiers
        ]
        hub = shown_name(
            dr.async_get(hass).async_get_device_by_identifier(
                (DOMAIN, entry.entry_id), entry.entry_id
            ),
            entry.title,
        )
        for coordinator in coordinators:
            if (
                refusal := coordinator.removal_refusal(
                    shown_name(device_entry, coordinator.name), hub
                )
            ) is not None:
                raise HomeAssistantError(**refusal)
        for coordinator in coordinators:
            await coordinator.async_forget()
    for _, identifier in device_entry.identifiers:
        async_clear_device_issues(hass, identifier)
    return True
