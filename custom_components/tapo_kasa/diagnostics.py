"""Diagnostics of the Tapo / Kasa integration.

The diagnostics of a config entry hold the entry itself and one block per
device of the entry, the device reached directly first, then the cameras a
hub relays for. A block tells what the device is (model, kind, versions,
power source, negotiated components), how its coordinator fares (outcome and
interval of the refreshes) and what the device answered to the last refresh,
read by read, so that a value an entity shows can be traced back to the
answer it comes from.

Nothing that identifies the user, the network or the device leaves the
integration. The identity block is built from the fields that are safe to
share, and everything else goes through the key based masking of Home
Assistant: an answer keeps its shape, its settings, its capability flags and
its error codes, and loses its names, addresses, identifiers and location. A
device sometimes files settings under a hardware address; such member names
are replaced as well, since masking only looks at values.

The failure of a refresh is reported by the name of its exception type alone:
its text is written for the user, and the cause is in the log.
"""

from collections.abc import Mapping
import re
from typing import Any, Final

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .const import CONF_STREAM_PASSWORD, CONF_STREAM_USERNAME
from .coordinator import TapoKasaConfigEntry, TapoKasaCoordinator

# Members whose value is masked wherever they appear, in the config entry and
# in the answers of a device. The names are the ones the two dialects use, so
# several of them stand for the same thing.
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
        # Names given by the user to devices, lenses, presets and messages.
        "alias",
        "chn_alias",
        "chn_name",
        "device_alias",
        "device_name",
        "name",
        "nickname",
        # Identifiers of a device, of its hardware and firmware builds, and
        # the pairing codes printed on it.
        "barcode",
        "dev_id",
        "device_id",
        "fw_id",
        "hw_desc",
        "hw_id",
        "oem_id",
        "parent_device_id",
        "setup_code",
        "setup_payload",
        # Addresses on the local network and on the radio link of a hub.
        "ext_addr",
        "gateway",
        "ip",
        "ipaddr",
        "local_ip",
        "mac",
        "mac_list",
        "netmask",
        "short_addr",
        # Wi-Fi network the device is connected to.
        "bssid",
        "connect_ssid",
        "ssid",
        # Account the device is bound to and secrets of a session.
        "account",
        "cnonce",
        "email",
        "key",
        "nonce",
        "owner",
        "stok",
        "token",
        "user_id",
        # Location, and the time settings that reveal it: region, time zone,
        # offset from UTC, local time and daylight saving rule.
        "end",
        "latitude",
        "local_time",
        "longitude",
        "region",
        "start",
        "time_diff",
        "timezone",
        "zone_id",
    }
)

# Member name that is a hardware address or a device identifier: at least six
# bytes in hexadecimal, with or without separators.
_ADDRESS: Final = re.compile(r"(?:[0-9A-Fa-f]{2}[:-]?){6,}")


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


def _device_diagnostics(coordinator: TapoKasaCoordinator) -> dict[str, Any]:
    """Return the identity, the refresh state and the last answers of a device.

    Each answer is masked on its own, so that a read named like a masked
    member, such as the one of the time zone, keeps its other settings.
    """
    info = (device := coordinator.device).info
    return {
        "info": {
            "model": info.model,
            "kind": info.kind,
            "device_type": info.device_type,
            "hw_version": info.hw_version,
            "sw_version": info.sw_version,
            "battery_powered": info.battery_powered,
            "child": info.parent_id is not None,
            "online": device.online,
            "lenses": list(device.lenses),
            "components": dict(info.components),
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "last_exception": (error := coordinator.last_exception)
            and type(error).__name__,
            "update_interval": (interval := coordinator.update_interval)
            and interval.total_seconds(),
        },
        "snapshot": {
            key: async_redact_data(_mask_address_names(result), TO_REDACT)
            for key, result in coordinator.data.values.items()
        },
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TapoKasaConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of a config entry."""
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "devices": [
            _device_diagnostics(coordinator)
            for coordinator in entry.runtime_data.coordinators.values()
        ],
    }
