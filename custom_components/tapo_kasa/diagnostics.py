"""Diagnostics of the Tapo / Kasa integration.

The diagnostics of a config entry hold the entry itself and one block per
device of the entry, the device reached directly first, then the devices a
hub relays for. A block tells what the device is (model, kind, category,
versions, power source, negotiated components), how its coordinator fares
(availability, outcome, failures in a row and interval of the refreshes),
which reads the device refused and when they are sent again, and what the
device answered to the last refresh, read by read, so that a value an entity
shows can be traced back to the answer it comes from.

A hub adds the state of its child list (whether the last one was read in
full, the incomplete lists in a row, the devices missing from the latest
complete lists and not yet removed), the same state of the list of the
cameras a camera hub lists apart from its child list when it reads one, with
whether the hub refused that list for good, as a request it does not know,
rather than for a while, which the reads refused tell with their hold, the
category and model of the devices it lists that the integration leaves to
it, such as infrared remotes, the model and kind of each device it relays
for or would relay for, with whether another entry of the integration holds
that device, which then has no block of its own here, and the pace of the
poller of the trigger logs of its devices. What the hub alone knows of a
device another entry holds, such as the flags of a camera it lists apart,
stays in the answers of the hub. A device paired with a hub adds the entry
the hub lists it with, whether the hub lists it apart from its child list
and whether its trigger log is followed from a known entry. Nothing of a
trigger log itself is reported.

Nothing that identifies the user, the network or the device leaves the
integration. The identity block is built from the fields that are safe to
share, and everything else goes through the key based masking of Home
Assistant: an answer keeps its shape, its settings, its capability flags and
its error codes, and loses its names, addresses, identifiers, pairing secrets
and location. A device sometimes files settings under a hardware address;
such member names are replaced as well, since masking only looks at values.

The failure of a refresh is reported by the name of the type of the client
error behind it alone: its text is written for the user, and the cause is in
the log.
"""

from collections.abc import Mapping
from dataclasses import asdict
import re
from typing import Any, Final

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .client import TapoKasaError, catalog
from .const import CONF_STREAM_PASSWORD, CONF_STREAM_USERNAME
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator, TapoKasaTriggerPoller

# Members whose value is masked wherever they appear, in the config entry and
# in the answers of a device. The names are the ones the two dialects use, so
# several of them stand for the same thing. Masking matches names exactly:
# each spelling is listed.
TO_REDACT: Final = frozenset(
    {
        # Config entry: accounts, address, and the name and hardware address
        # of the device, kept as title, unique id and discovery keys.
        CONF_HOST,
        CONF_PASSWORD,
        CONF_STREAM_PASSWORD,
        CONF_STREAM_USERNAME,
        CONF_USERNAME,
        "discovery_keys",
        "title",
        "unique_id",
        # Names given by the user to devices, lenses, presets, messages and
        # the keys of an infrared remote.
        "alias",
        "chn_alias",
        "chn_name",
        "dev_name",
        "device_alias",
        "device_name",
        "display_name",
        "name",
        "nickname",
        # Identifiers of a device, which its config entry keeps as well, of
        # the sensor a valve follows, of the hub that leads the Matter
        # controllers of the home, of its hardware and firmware builds, of
        # the events it logs, and the Matter pairing codes printed on it.
        "barcode",
        "dev_id",
        "device_id",
        "eventId",
        "fw_id",
        "hw_desc",
        "hw_id",
        "matter_controller_leader_dev_id",
        "oem_id",
        "original_device_id",
        "parent_device_id",
        "setup_code",
        "setup_payload",
        "temp_sensor_device_id",
        # Addresses on the local network and on the radio link of a hub.
        "ext_addr",
        "gateway",
        "ip",
        "ipaddr",
        "local_ip",
        catalog.MAC_ADDRESS,
        catalog.PAIR_LIST_KEY,
        "netmask",
        "short_addr",
        "subg_phyid",
        # Wi-Fi network the device is connected to, and the backup network a
        # camera hub may keep for a camera.
        "backup_wifi",
        "bssid",
        "connect_ssid",
        "current_ssid",
        "ssid",
        # Account the device is bound to, secrets of a session and the key a
        # hub shares with its devices.
        "account",
        "cnonce",
        "email",
        "key",
        "master_key",
        "nonce",
        "owner",
        "stok",
        "token",
        "user_id",
        # Times a device was paired, which date the setup of the home.
        "lastOnboardingTimestamp",
        "onboarding_timestamp",
        # Location, and the time settings that reveal it: region, time zone,
        # offset from UTC, local time, daylight saving rule, and the night
        # period of the status LED of a hub, which the hub works out from the
        # sunset and sunrise of its place: the length of the period gives the
        # latitude and its middle the longitude. The rule of the LED and the
        # offsets the user sets on the period are kept.
        "end",
        "end_time",
        "latitude",
        "local_time",
        "location",
        "longitude",
        "region",
        "start",
        "start_time",
        "time_diff",
        "timezone",
        "zone_id",
    }
)

# Member name that is a hardware address or a device identifier: at least six
# bytes in hexadecimal, with or without separators.
_ADDRESS: Final = re.compile(r"(?:[0-9A-Fa-f]{2}[:-]?){6,}")

# Members of a child list entry that name what a device is, in either dialect.
_WHAT: Final = ("category", "model", "device_model")


def _mask_address_names(data: Any) -> Any:
    """Return a JSON value whose members named after an address are renamed.

    Such a member is named after its rank among its siblings, which keeps
    the members of an object apart.
    """
    if isinstance(data, Mapping):
        return {
            f"{REDACTED}_{rank}"
            if _ADDRESS.fullmatch(key)
            else key: _mask_address_names(value)
            for rank, (key, value) in enumerate(data.items(), 1)
        }
    if isinstance(data, list):
        return [_mask_address_names(item) for item in data]
    return data


def _masked(data: Any) -> Any:
    """Return a JSON value without what identifies the user, network or device."""
    return async_redact_data(_mask_address_names(data), TO_REDACT)


def _error_name(error: BaseException | None) -> str | None:
    """Return the type name of the client error behind a failure, None without one.

    A refresh that fails raises the error of Home Assistant that carries the
    client error as its cause, which is the one that tells what went wrong;
    a failure kept through holds the client error itself.
    """
    if error is None:
        return None
    cause = error.__cause__
    return type(
        cause
        if isinstance(error, HomeAssistantError) and isinstance(cause, TapoKasaError)
        else error
    ).__name__


def _skipped(coordinator: TapoKasaCoordinator) -> list[Any]:
    """Return what the devices a hub lists without the integration driving them are.

    These are the devices of a category or a family the integration leaves
    to the hub, such as infrared remotes, the entries without an identifier
    and those of the devices whose latest entry the client skipped as
    malformed: only their category and model are reported.
    """
    # A list rather than a set: the identifier of an entry may be any JSON
    # value, which a set could not look up.
    driven = [
        child.info.device_id
        for child in coordinator.device.children
        if not child.malformed
    ]
    return [
        _masked({name: entry[name] for name in _WHAT if name in entry})
        for query, path in catalog.LISTED_DEVICES
        if isinstance(entries := coordinator.data.get(query, *path), list)
        for entry in entries
        if isinstance(entry, dict) and entry.get("device_id") not in driven
    ]


def _hub_diagnostics(
    coordinator: TapoKasaCoordinator, triggers: TapoKasaTriggerPoller | None
) -> dict[str, Any] | None:
    """Return the state of the lists, the devices and the trigger poller of a hub.

    Each device the hub lists is told by its model and kind alone, with
    whether another entry holds it. Any other device has no list and gives
    None.
    """
    if (state := coordinator.device.list_state) is None:
        return None
    return {
        "child_list": asdict(state),
        "general_list": None
        if (general := coordinator.device.general_state) is None
        else asdict(general) | {"refused": coordinator.device.general_refused},
        "skipped": _skipped(coordinator),
        "paired": [
            {
                "model": child.info.model,
                "kind": child.info.kind,
                "general": child.general,
                "held": coordinator.held(child),
            }
            for child in coordinator.device.children
        ],
        "trigger_poller": None
        if triggers is None
        else {
            "delay": triggers.delay,
            "last_cycle": triggers.last_cycle,
            "batching": triggers.batching,
        },
    }


def _pairing_diagnostics(
    coordinator: TapoKasaCoordinator, triggers: TapoKasaTriggerPoller | None
) -> dict[str, Any] | None:
    """Return how the hub lists a device paired with it.

    A device reached directly has no hub and gives None.
    """
    if coordinator.hub is None:
        return None
    device = coordinator.device
    return {
        "entry": _masked(device.entry),
        "general": device.general,
        "armed": None if triggers is None else triggers.armed(device.info.device_id),
    }


def _device_diagnostics(
    coordinator: TapoKasaCoordinator, triggers: TapoKasaTriggerPoller | None
) -> dict[str, Any]:
    """Return the identity, the refresh state and the last answers of a device.

    Each answer is masked on its own, so that a read named like a masked
    member, such as the one of the time zone, keeps its other settings.
    """
    info = (device := coordinator.device).info
    return {
        "info": {
            "model": info.model,
            "kind": info.kind,
            "category": info.category,
            "device_type": info.device_type,
            "hw_version": info.hw_version,
            "sw_version": info.sw_version,
            "battery_powered": info.battery_powered,
            "child": info.parent_id is not None,
            "lenses": list(device.lenses),
            "components": dict(info.components),
        },
        "coordinator": {
            "online": coordinator.online,
            "last_update_success": coordinator.last_update_success,
            "last_exception": _error_name(coordinator.last_exception),
            "failures": coordinator.failures,
            "update_interval": (interval := coordinator.update_interval)
            and interval.total_seconds(),
        },
        "backoff": {
            key: {"failures": backoff.failures, "retry_in": round(backoff.retry_in)}
            for key, backoff in device.backoff.items()
        },
        "hub": _hub_diagnostics(coordinator, triggers),
        "pairing": _pairing_diagnostics(coordinator, triggers),
        "snapshot": {
            key: _masked(result) for key, result in coordinator.data.values.items()
        },
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TapoKasaConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of a config entry."""
    runtime = entry.runtime_data
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "devices": [
            _device_diagnostics(coordinator, runtime.triggers)
            for coordinator in runtime.coordinators.values()
        ],
    }
