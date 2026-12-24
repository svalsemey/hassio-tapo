"""Repair issues of the Tapo / Kasa integration.

An issue tells the user about a problem of a device that the integration
cannot solve alone and that the user can act on: a device whose login
scheme the client cannot use, one that refuses the logins of local
applications until a setting of the Tapo app is turned on, a memory card
that needs attention, logins suspended after too many failed attempts, and a
device that stays unreachable for hours. None of them offers a fix flow:
each text gives the steps, and the issue disappears by itself once the
problem is gone.

Each issue is identified by its key followed by what identifies the device
it concerns within its config entry: the entry id for the device reached
directly, the entry id and the device identifier for a device paired with a
hub. Every issue is linked to its config entry, so that it is hidden while
the entry is disabled and Home Assistant deletes it with the entry.

The functions of this module are the only place that creates and deletes
these issues: the entry setup and the coordinators call them with the
device and the cause, and the issue registry is never written elsewhere for
them.
"""

from enum import StrEnum
from typing import Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN


class TapoKasaIssue(StrEnum):
    """Repair issue, named by its translation key."""

    LOGIN_SCHEME = "login_scheme"
    THIRD_PARTY_COMPATIBILITY = "third_party_compatibility"
    SD_CARD = "sd_card"
    DEVICE_LOCKED = "device_locked"
    DEVICE_UNREACHABLE = "device_unreachable"


# Issue -> its severity: an error while the integration cannot log in to the
# device at all, a warning while the device works but needs attention.
_SEVERITIES: Final = {
    TapoKasaIssue.LOGIN_SCHEME: ir.IssueSeverity.ERROR,
    TapoKasaIssue.THIRD_PARTY_COMPATIBILITY: ir.IssueSeverity.ERROR,
    TapoKasaIssue.SD_CARD: ir.IssueSeverity.WARNING,
    TapoKasaIssue.DEVICE_LOCKED: ir.IssueSeverity.ERROR,
    TapoKasaIssue.DEVICE_UNREACHABLE: ir.IssueSeverity.WARNING,
}

# Issue -> page that explains it further, for the issues whose steps happen
# in the Tapo app and depend on its version.
_LEARN_MORE: Final = {
    TapoKasaIssue.THIRD_PARTY_COMPATIBILITY: (
        "https://github.com/svalsemey/hassio-tapo-kasa#troubleshooting"
    ),
}


def issue_id(issue: TapoKasaIssue, identifier: str) -> str:
    """Return the id of an issue about the device of an identifier."""
    return f"{issue}_{identifier}"


@callback
def async_raise_issue(
    hass: HomeAssistant,
    issue: TapoKasaIssue,
    *,
    entry_id: str,
    identifier: str,
    name: str,
    **placeholders: str,
) -> None:
    """Create an issue about a device, or bring its placeholders up to date.

    The name is the one the text gives the device. An issue raised again
    replaces the previous one, so a placeholder that changed, such as the
    minutes of a suspension, shows its latest value.
    """
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id(issue, identifier),
        config_entry_id=entry_id,
        is_fixable=False,
        learn_more_url=_LEARN_MORE.get(issue),
        severity=_SEVERITIES[issue],
        translation_key=issue,
        translation_placeholders={"name": name, **placeholders},
    )


@callback
def async_clear_issue(
    hass: HomeAssistant, issue: TapoKasaIssue, identifier: str
) -> None:
    """Delete an issue about a device, if it exists."""
    ir.async_delete_issue(hass, DOMAIN, issue_id(issue, identifier))


@callback
def async_clear_device_issues(hass: HomeAssistant, identifier: str) -> None:
    """Delete every issue about a device, as it leaves its config entry."""
    for issue in TapoKasaIssue:
        async_clear_issue(hass, issue, identifier)
