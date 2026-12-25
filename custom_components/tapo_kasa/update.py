"""Update platform of the Tapo / Kasa integration.

Each device gets one firmware entity. The version installed is the one the
device reports about itself; the version offered is the one the vendor cloud
gave the device at its last check, which the device keeps and answers
without asking the cloud again.

Cameras, doorbells, camera hubs and the cameras paired with a hub speak the
camera dialect. While the entity is enabled, it makes the device check for a
new firmware once a day, a few minutes after Home Assistant starts and every
day after that, then reads the device again. This is the only request of the
integration that makes a device of this dialect contact the vendor cloud.

SMART hubs and the battery devices they pair are asked for their firmware
offer once a day, and for the state of its download every hour. The state
tells whether the device downloads the firmware and how far it went, holds
it downloaded, waits for its hub to transfer it, or failed and why. A chime
tells the same without offering an installation; it installs new firmware
by itself, so the state of its download is read at every refresh. The daily
read of the offer of a hub or a paired device is cut short so that it never
holds up the readings of the hub for long, whereas a hub may take longer to
look the offer up in the vendor cloud. A chime holds up nothing else and is
given as long as for any read.

The user can ask for a check at any time with the update_entity action of
Home Assistant, which the check for updates of its interface also calls. A
device of the camera dialect is then made to check as it is daily, and a
SMART device is asked for its offer ahead of every other request waiting
for the connection, with as long as a write to answer; the offer it gives
is kept. A check the user asks for fails with its reason when the device
cannot be asked, refuses it or does not answer in time, whereas a planned
check that fails leaves the offer as it is. A planned check runs as a
background task of the config entry, which its unload cancels, so that it
never reaches a device whose connection the unload closed.

The checks of the devices of one config entry, which share a connection,
take turns, planned or asked for. Home Assistant asks for the check of
every device at once, and the devices of a camera hub plan theirs at the
same time, whereas each check goes ahead of the reads of the connection and
may last as long as a write. Before a check starts, the cycle of the
trigger logs and the state poll of the hub waiting for the connection go
first: however many checks wait, they hold up the readings of the hub for
no longer than one check at a time.

A SMART device that holds a downloaded firmware installs it when it is told
to, or in its update window when it downloaded it for its automatic update,
which may be days later. It counts as installing the firmware while an
installation started from Home Assistant runs, and for as long as the
installation and the restart it reports take, plus a margin, from when it
is first seen holding it, in case something else told it to install the
firmware. After that it waits, and the firmware can be installed from Home
Assistant. A device a hub pairs that already runs the version offered is
done with it, whatever state the hub still reports for it.

The firmware is installed from Home Assistant on the devices that allow it.
The action waits for the end of the upgrade: it reads the device every few
seconds, keeps the entity available while the device restarts, and ends
when the device runs another firmware, when it came back from a restart or
reported a failure still running the same firmware, or when the upgrade
takes too long. Some cameras keep reporting an idle upgrade right after they
accepted the request, so a failure is only concluded after a grace period.
A battery device asleep gets its firmware from its hub when it wakes up,
which may be after the wait ends: the wait then ends without an error. A
device reached directly that runs another firmware, whoever installed it,
has its config entry reloaded by its coordinator, which reads the components
the new firmware brings; the firmware check that follows an installation is
then left to the entity of the reloaded entry. The reload ends the wait
without an error, even when a planned refresh reads the new firmware first
and the reload removes the entity before the wait reads the device again.

Firmware versions read as dotted numbers followed by a build date, such as
1.0.11 Build 231019 Rel.42741n, the date having six or eight digits. Two
versions of this form are compared by their numbers, then by their build
date when both have one; any other pair is compared the way Home Assistant
compares versions. An offer that is not newer than the installed firmware
is shown as the installed version, so that it cannot be installed. The
version offered is cut to the length the client keeps of the installed one,
so that the two compare alike and the offer cannot grow the state of the
entity.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import partial
import logging
import re
from time import monotonic
from typing import Any, Final, override

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityDescription,
    UpdateEntityFeature,
)
from homeassistant.const import EntityCategory
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_interval

from .client import (
    CHIME_KINDS,
    HUB_KINDS,
    SUB_GHZ_KINDS,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaPriority,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    as_label,
    as_text,
    catalog,
    log_unknown,
)
from .const import DOMAIN
from .coordinator import (
    TapoKasaConfigEntry,
    TapoKasaCoordinator,
    TapoKasaTranslation,
    translation,
)
from .entity import (
    TapoKasaEntity,
    TapoKasaEntityDescription,
    async_execute,
    async_track_entities,
    integer,
    whole_number,
)

_LOGGER = logging.getLogger(__name__)

# An install holds its action call for minutes, the client already
# serialises the traffic of a connection, and the firmware checks of a
# connection take turns of their own.
PARALLEL_UPDATES = 0

# Path of the firmware offer inside the read of the camera dialect.
_OFFER: Final = ("cloud_config", "upgrade_info")

# Path of the state of the upgrade machinery inside the read of the camera
# dialect.
_UPGRADE_STATUS: Final = ("cloud_config", "upgrade_status")

# State of the upgrade machinery of a camera that is not upgrading.
_IDLE_STATE: Final = "normal"

# States of the firmware download of a SMART device that is not idle, which
# reports 0: downloading, in two states, downloaded and held until the
# device installs it and restarts, and waiting for the hub to transfer the
# firmware to a device asleep. A state above the last one is unknown, a
# negative one a failure.
_SMART_DOWNLOADING: Final = frozenset({1, 2})
_SMART_DOWNLOADED: Final = 3
_SMART_AWAITING: Final = 4

# Time a SMART device seen holding a downloaded firmware is given, past the
# installation and restart times it reports, to come back running it before
# it counts as waiting to be told to install it.
_HELD_MARGIN: Final = timedelta(minutes=1)

# Failed state of the firmware download of a SMART device -> the key of its
# translation. Any other negative state is a failure with that code.
_SMART_FAILURES: Final = {
    -1001: "firmware_download_failed",
    -1002: "firmware_check_failed",
    -1003: "firmware_transfer_failed",
    -1004: "update_low_battery",
}

# Line break as devices write it in release notes: a backslash followed by
# the letter n.
_ESCAPED_NEWLINE: Final = "\\n"

# Characters of the release summary Home Assistant keeps, the last one being
# replaced by an ellipsis when the notes are longer.
_SUMMARY_LENGTH: Final = 255

# Firmware version: dotted numbers, then optionally the word Build and a date
# written yymmdd or yyyymmdd depending on the model, and sometimes both ways
# by the same device; anything after is ignored. Only ASCII digits, and few
# enough of them to keep int() below the length of text it refuses to
# convert.
_VERSION: Final = re.compile(
    r"([0-9]{1,9}(?:\.[0-9]{1,9})*)(?:\s+Build\s+([0-9]{1,18}))?", re.IGNORECASE
)

# Digits of a build date written yymmdd, which is read as a date of this
# century so that it compares with one written yyyymmdd.
_SHORT_BUILD: Final = 6

# Delay before the first firmware check, which keeps the start of Home
# Assistant free of cloud lookups.
_FIRST_CHECK_DELAY: Final = timedelta(minutes=5)

# Interval of the firmware checks: the vendor publishes firmware rarely.
_CHECK_INTERVAL: Final = timedelta(hours=24)

# Seconds between two reads of a device while it installs a firmware, which
# is also how often the progress shown is brought up to date.
_INSTALL_POLL: Final = 15

# Seconds after the device accepted an install before an idle upgrade
# machinery counts as a failure: some cameras report it idle at first.
_INSTALL_GRACE: Final = 60

# Longest wait for the end of an upgrade, download and restart included.
_INSTALL_TIMEOUT: Final = timedelta(minutes=30)

# Error code of a camera that refuses to upgrade on a low battery.
_CODE_LOW_ENERGY: Final = -90404


def _camera_latest(snapshot: TapoKasaSnapshot) -> str | None:
    """Return the firmware version offered to a device of the camera dialect."""
    return as_label(snapshot.get(catalog.FIRMWARE_LATEST, *_OFFER, "version"))


def _smart_newest(snapshot: TapoKasaSnapshot) -> str | None:
    """Return the latest firmware version a SMART device names, its own one included."""
    return as_label(snapshot.get(catalog.SMART_LATEST_FW, "fw_ver"))


def _smart_latest(snapshot: TapoKasaSnapshot) -> str | None:
    """Return the firmware version offered to a SMART device.

    A SMART device always names the latest firmware, its own one included,
    and tells apart whether it should be installed.
    """
    return (
        _smart_newest(snapshot)
        if snapshot.get(catalog.SMART_LATEST_FW, "need_to_upgrade") is True
        else None
    )


def _release_notes(
    latest_fn: Callable[[TapoKasaSnapshot], str | None],
    query: TapoKasaQuery,
    path: tuple[str, ...],
    snapshot: TapoKasaSnapshot,
) -> str | None:
    """Return the release notes of the firmware offered, None without notes or offer.

    Devices write the line breaks of the notes as escaped sequences.
    """
    return (
        as_text(notes.replace(_ESCAPED_NEWLINE, "\n").strip())
        if latest_fn(snapshot) and isinstance(notes := snapshot.get(query, *path), str)
        else None
    )


def _camera_progress(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device of the camera dialect reports an upgrade under way.

    The upgrade machinery of a camera reports a state other than idle, and a
    hub reports for each paired camera whether it is updating.
    """
    return snapshot.get(catalog.FIRMWARE_STATUS, *_UPGRADE_STATUS, "state") not in (
        None,
        _IDLE_STATE,
    ) or (
        snapshot.get(catalog.DEVICE_INFO, "device_info", "basic_info", "updating")
        is True
    )


def _camera_failure(snapshot: TapoKasaSnapshot) -> TapoKasaTranslation | None:
    """Return the failure of its last upgrade a device of the camera dialect reports."""
    return (
        translation("update_install_failed")
        if snapshot.get(
            catalog.FIRMWARE_STATUS, *_UPGRADE_STATUS, "lastUpgradingSuccess"
        )
        is False
        else None
    )


def _camera_auto_update(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device of the camera dialect installs new firmware by itself."""
    return bool(
        snapshot.get(catalog.AUTO_UPGRADE, "auto_upgrade", "common", "enabled") == "on"
    )


def _download(smart: object, chime: object) -> int | None:
    """Return a whole number of the firmware download state of a SMART device.

    Hubs and the devices they pair answer one read of that state, chimes
    another: the number is the one the device gives in either, the read of
    hubs first.
    """
    return integer(chime if smart is None else smart)


def _smart_status(snapshot: TapoKasaSnapshot) -> int | None:
    """Return the state of the firmware download of a SMART device, None if unknown."""
    return _download(
        snapshot.get(catalog.SMART_FW_DOWNLOAD, "status"),
        snapshot.get(catalog.CHIME_FW_DOWNLOAD, "status"),
    )


def _smart_progress(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a SMART device reports a firmware download under way.

    A device that holds the firmware downloaded, waits for its hub or
    failed is not downloading.
    """
    return _smart_status(snapshot) in _SMART_DOWNLOADING


def _smart_downloaded(snapshot: TapoKasaSnapshot) -> timedelta | None:
    """Return how long a SMART device takes to install the firmware it holds.

    None when it holds no downloaded firmware to install: a device that runs
    the version offered is done with it, whatever state it still reports, as
    a hub may for a device it pairs. The time is that of the installation
    and of the restart that follows, as the device reports them, bounded by
    the longest wait of an installation. A time the device does not report
    as a whole number of seconds counts as none, which is logged.
    """
    if (
        _smart_status(snapshot) != _SMART_DOWNLOADED
        or _smart_newest(snapshot) == snapshot.info.sw_version
    ):
        return None
    times = [
        whole_number(_download(smart, chime))
        for smart, chime in (
            (
                snapshot.get(catalog.SMART_FW_DOWNLOAD, "upgrade_time"),
                snapshot.get(catalog.CHIME_FW_DOWNLOAD, "upgrade_time"),
            ),
            (
                snapshot.get(catalog.SMART_FW_DOWNLOAD, "reboot_time"),
                snapshot.get(catalog.CHIME_FW_DOWNLOAD, "reboot_time"),
            ),
        )
    ]
    if None in times:
        log_unknown(
            _LOGGER,
            "%s holds a downloaded firmware without both of its installation and"
            " restart times, a time missing counts as none",
            snapshot.info.name,
        )
    return timedelta(
        seconds=min(sum(filter(None, times)), _INSTALL_TIMEOUT.total_seconds())
    )


def _smart_percentage(snapshot: TapoKasaSnapshot) -> int | None:
    """Return how far a SMART device downloaded a firmware, None outside a download.

    A download that has not started reports 0, which shows no percentage
    rather than an install at 0 %.
    """
    return (
        progress
        if _smart_status(snapshot) in _SMART_DOWNLOADING
        and (
            progress := _download(
                snapshot.get(catalog.SMART_FW_DOWNLOAD, "download_progress"),
                snapshot.get(catalog.CHIME_FW_DOWNLOAD, "download_progress"),
            )
        )
        is not None
        and 0 < progress <= 100
        else None
    )


def _smart_failure(snapshot: TapoKasaSnapshot) -> TapoKasaTranslation | None:
    """Return the failure a SMART device reports for its firmware download."""
    if (status := _smart_status(snapshot)) is None or status >= 0:
        return None
    if (key := _SMART_FAILURES.get(status)) is not None:
        return translation(key)
    return translation("firmware_failed", code=str(status))


def _smart_awaiting(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a SMART device waits for its hub to transfer the firmware."""
    return _smart_status(snapshot) == _SMART_AWAITING


def _smart_unknown(snapshot: TapoKasaSnapshot) -> int | None:
    """Return the state of a firmware download of a SMART device none of the known."""
    return (
        status
        if (status := _smart_status(snapshot)) is not None and status > _SMART_AWAITING
        else None
    )


def _smart_auto_update(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a SMART device installs new firmware by itself."""
    return snapshot.get(catalog.SMART_AUTO_UPDATE, "enable") is True


@dataclass(frozen=True, kw_only=True)
class TapoKasaUpdateEntityDescription(
    TapoKasaEntityDescription, UpdateEntityDescription
):
    """Describe the firmware entity of a dialect.

    latest_fn gives the version offered and notes_fn its release notes, both
    None when nothing is offered. progress_fn tells whether the device
    reports an upgrade under way, percentage_fn how far it went,
    downloaded_fn how long the device takes to install a firmware it holds
    downloaded, None when it holds none, failure_fn the failure it reports
    for its last upgrade, awaiting_fn whether it waits for its hub to
    transfer the firmware, unknown_fn a state of the upgrade it reports that
    none of these knows, and auto_update_fn whether it installs new firmware
    by itself. Without the last ones, the entity shows no percentage, sees
    no firmware held downloaded and no failure, never waits for a hub and
    reports no automatic update.

    check is what a firmware check sends: a request that makes the device
    ask the vendor cloud for new firmware, sent on a schedule and on demand,
    or the read of the offer, which the device makes daily on its own and
    the entity on demand only. install is the request that installs the
    firmware offered, a verb of the camera dialect with native; the entity
    offers no installation without it.
    """

    latest_fn: Callable[[TapoKasaSnapshot], str | None]
    notes_fn: Callable[[TapoKasaSnapshot], str | None]
    progress_fn: Callable[[TapoKasaSnapshot], bool]
    percentage_fn: Callable[[TapoKasaSnapshot], int | None] | None = None
    downloaded_fn: Callable[[TapoKasaSnapshot], timedelta | None] | None = None
    failure_fn: Callable[[TapoKasaSnapshot], TapoKasaTranslation | None] | None = None
    awaiting_fn: Callable[[TapoKasaSnapshot], bool] | None = None
    unknown_fn: Callable[[TapoKasaSnapshot], int | None] | None = None
    auto_update_fn: Callable[[TapoKasaSnapshot], bool] | None = None
    check: TapoKasaRequest | TapoKasaQuery
    install: TapoKasaRequest | None = None
    native: bool = False


# Firmware entity of the hubs of the SMART vocabulary and of the devices
# they pair.
_SMART_FIRMWARE: Final = TapoKasaUpdateEntityDescription(
    key="firmware",
    device_class=UpdateDeviceClass.FIRMWARE,
    entity_category=EntityCategory.CONFIG,
    query=catalog.SMART_LATEST_FW,
    kinds=HUB_KINDS | SUB_GHZ_KINDS,
    component=catalog.FIRMWARE_COMPONENT,
    latest_fn=_smart_latest,
    notes_fn=partial(
        _release_notes, _smart_latest, catalog.SMART_LATEST_FW, ("release_note",)
    ),
    progress_fn=_smart_progress,
    percentage_fn=_smart_percentage,
    downloaded_fn=_smart_downloaded,
    failure_fn=_smart_failure,
    awaiting_fn=_smart_awaiting,
    unknown_fn=_smart_unknown,
    auto_update_fn=_smart_auto_update,
    check=catalog.SMART_LATEST_FW,
    install=catalog.SMART_INSTALL,
)

# Firmware entities, one per dialect and one for chimes. No device answers
# the reads of two of them, hence the shared key.
UPDATES: Final = (
    TapoKasaUpdateEntityDescription(
        key="firmware",
        device_class=UpdateDeviceClass.FIRMWARE,
        entity_category=EntityCategory.CONFIG,
        query=catalog.FIRMWARE_LATEST,
        path=_OFFER,
        latest_fn=_camera_latest,
        notes_fn=partial(
            _release_notes,
            _camera_latest,
            catalog.FIRMWARE_LATEST,
            (*_OFFER, "release_log"),
        ),
        progress_fn=_camera_progress,
        failure_fn=_camera_failure,
        auto_update_fn=_camera_auto_update,
        # The devices expect the text null, not a JSON null.
        check=catalog.write_request(
            "checkFirmwareVersionByCloud",
            "cloud_config",
            "check_fw_version",
            value="null",
        ),
        install=TapoKasaRequest(
            method="do",
            params=catalog.nest("cloud_config", "fw_download", value="null"),
        ),
        native=True,
    ),
    _SMART_FIRMWARE,
    # Without an installation, Home Assistant files the entity of a chime
    # under diagnostics.
    replace(
        _SMART_FIRMWARE,
        entity_category=EntityCategory.DIAGNOSTIC,
        kinds=CHIME_KINDS,
        component=None,
        install=None,
    ),
)


def _version_key(text: str) -> tuple[tuple[int, ...], int | None] | None:
    """Return the numbers and the build of a firmware version, None if unreadable."""
    if (match := _VERSION.match(text)) is None:
        return None
    numbers, build = match.groups()
    return tuple(map(int, numbers.split("."))), None if build is None else int(
        f"20{build}" if len(build) == _SHORT_BUILD else build
    )


def _summary(notes: str | None) -> str | None:
    """Return release notes cut to the length of a release summary."""
    return (
        notes
        if notes is None or len(notes) <= _SUMMARY_LENGTH
        else f"{notes[: _SUMMARY_LENGTH - 1]}…"
    )


class TapoKasaUpdate(TapoKasaEntity, UpdateEntity):
    """Firmware of a device, with its installation when the dialect allows it."""

    entity_description: TapoKasaUpdateEntityDescription

    # Whether an installation started from this entity is running. It keeps
    # the entity available while the device restarts.
    _installing = False

    # Whether the entity was removed, by a reload of the entry for instance,
    # which ends the wait of an installation still running.
    _removed = False

    # Time a firmware the device holds downloaded counts as being installed,
    # from when the device is first seen holding it: zero once that time is
    # over, None while the device holds none.
    _held: timedelta | None = None

    # Cancels the end of that time once planned, None while none is planned.
    _held_end: CALLBACK_TYPE | None = None

    def __init__(
        self,
        coordinator: TapoKasaCoordinator,
        description: TapoKasaUpdateEntityDescription,
        member: str | None = None,
        *,
        checks: asyncio.Lock,
    ) -> None:
        """Initialize the entity with the lock the checks of its entry take turns at."""
        super().__init__(coordinator, description, member)
        self._checks = checks

    @property
    @override
    def available(self) -> bool:
        """Return True while an installation runs, otherwise as for any entity."""
        return self._installing or super().available

    @override
    def _apply(self, snapshot: TapoKasaSnapshot) -> None:
        """Read the versions, the release notes and the upgrade state."""
        description = self.entity_description
        notes = description.notes_fn(snapshot)
        self._attr_installed_version = installed = snapshot.info.sw_version
        self._attr_latest_version = description.latest_fn(snapshot) or installed
        # An offer that is not newer, such as the firmware the device has just
        # installed, is no update: Home Assistant would install it again.
        if not self.has_update:
            self._attr_latest_version = installed
        self._attr_release_summary = _summary(notes)
        self._attr_supported_features = (
            UpdateEntityFeature.PROGRESS
            | (
                UpdateEntityFeature.INSTALL
                if description.install
                else UpdateEntityFeature(0)
            )
            | (UpdateEntityFeature.RELEASE_NOTES if notes else UpdateEntityFeature(0))
        )
        if (held := self._downloaded(snapshot)) is None:
            self._held = None
        elif self._held is None:
            self._held = held + _HELD_MARGIN
        self._attr_in_progress = (
            self._installing or description.progress_fn(snapshot) or bool(self._held)
        )
        self._attr_update_percentage = (
            percentage_fn(snapshot)
            if (percentage_fn := description.percentage_fn)
            else None
        )
        self._attr_auto_update = (
            auto_update_fn := description.auto_update_fn
        ) is not None and auto_update_fn(snapshot)
        if (unknown_fn := description.unknown_fn) is not None and (
            unknown := unknown_fn(snapshot)
        ) is not None:
            log_unknown(
                _LOGGER,
                "Unknown firmware update state %s of %s",
                unknown,
                self.coordinator.device.info.name,
            )

    @override
    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """Tell whether the version offered is newer than the one installed.

        An offer with the numbers of the installed version and no build is the
        installed firmware itself.
        """
        if (latest := _version_key(latest_version)) is None or (
            installed := _version_key(installed_version)
        ) is None:
            return super().version_is_newer(latest_version, installed_version)
        (numbers, build), (installed_numbers, installed_build) = latest, installed
        return numbers > installed_numbers or (
            numbers == installed_numbers
            and build is not None
            and installed_build is not None
            and build > installed_build
        )

    @override
    async def async_release_notes(self) -> str | None:
        """Return the release notes of the firmware offered."""
        return self.entity_description.notes_fn(self.coordinator.data)

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Stop waiting for the end of an installation still running."""
        self._removed = True
        self._async_cancel_held_end()
        await super().async_will_remove_from_hass()

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Apply the latest snapshot, then plan the end of a firmware held."""
        super()._handle_coordinator_update()
        self._async_plan_held_end()

    @callback
    def _async_plan_held_end(self) -> None:
        """Plan when a firmware held downloaded stops counting as being installed.

        The end is planned once, after the device was first seen holding the
        firmware, and dropped once the device holds it no longer.
        """
        if self._held is None:
            self._async_cancel_held_end()
        elif self._held and self._held_end is None:
            self._held_end = async_call_later(
                self.hass,
                self._held,
                HassJob(self._async_held_over, cancel_on_shutdown=True),
            )

    @callback
    def _async_held_over(self, _now: datetime) -> None:
        """Show that a firmware held downloaded waits to be installed."""
        self._held_end = None
        self._held = timedelta()
        self._handle_coordinator_update()

    @callback
    def _async_cancel_held_end(self) -> None:
        """Cancel the planned end of the time a held firmware counts as installed."""
        if self._held_end is not None:
            self._held_end()
            self._held_end = None

    @override
    async def async_added_to_hass(self) -> None:
        """Plan the firmware checks of the device, while the entity exists.

        The end of the time a firmware the device was seen holding
        downloaded counts as being installed is planned as well. A check
        that reads the offer is not planned: the device reads it daily on
        its own, a hub and the devices it pairs within the time limit of
        slow reads, which keeps the checks of the many devices a hub pairs
        from holding it up all at once.
        """
        await super().async_added_to_hass()
        self._async_plan_held_end()
        if isinstance(self.entity_description.check, TapoKasaRequest):
            self.async_on_remove(
                async_call_later(
                    self.hass,
                    _FIRST_CHECK_DELAY,
                    HassJob(self._async_plan_check, cancel_on_shutdown=True),
                )
            )
            self.async_on_remove(
                async_track_time_interval(
                    self.hass,
                    self._async_plan_check,
                    _CHECK_INTERVAL,
                    cancel_on_shutdown=True,
                )
            )

    @callback
    def _async_plan_check(self, _now: datetime) -> None:
        """Start a planned firmware check as a background task of the entry.

        Home Assistant logs the name of a task that does not end in time, so
        the task is named after the name of the device, which the logs
        already show, rather than after its identifier, which stays out of
        them.
        """
        self.coordinator.config_entry.async_create_background_task(
            self.hass,
            self._async_check(),
            f"{DOMAIN} firmware check of {self.coordinator.name}",
        )

    @override
    async def async_update(self) -> None:
        """Make the device look for new firmware, at the request of the user.

        The check fails with its reason when the device cannot be asked,
        refuses it or does not answer in time. Home Assistant logs the error
        as the failure of the update of the entity, since its update_entity
        action returns none to its caller.
        """
        if (obstacle := self._check_obstacle()) is not None:
            raise HomeAssistantError(**obstacle)
        await async_execute(self.coordinator, self._async_send_check())
        await self.coordinator.async_request_refresh()

    async def _async_check(self) -> None:
        """Make the device look for new firmware as planned, then read its offer.

        The check is planned daily and sent again after an installation. A
        device kept off the internet refuses it, and a device may not answer
        in time, which is no error: the offer stays as it is. A device that
        cannot be asked is left alone, and so is a device whose entry is
        about to reload, as after an installation on the device reached
        directly: the reload reads every device again, and the entity it
        creates plans its own checks.
        """
        if self._check_obstacle() is not None or self.coordinator.reloading:
            return
        try:
            await self._async_send_check()
        except TapoKasaError:
            _LOGGER.debug(
                "Firmware check of %s refused", self.coordinator.device.info.name
            )
            return
        await self.coordinator.async_request_refresh()

    def _check_obstacle(self) -> TapoKasaTranslation | None:
        """Return why the device cannot be asked to check for firmware, None if it can.

        The device installs a firmware from this entity, its hub reports it
        out of reach, or its hub does not answer.
        """
        if self._installing:
            return translation("update_check_installing")
        if (coordinator := self.coordinator).online:
            return None
        return translation(
            "cannot_connect" if coordinator.device.online else "child_offline"
        )

    async def _async_send_check(self) -> None:
        """Send the firmware check of the dialect, after those of the entry before it.

        A request is sent as it is; a read of the offer goes ahead of the
        other requests and its answer is kept. Either goes before every read
        waiting for the connection and may last as long as a write, hence
        the checks of the entry take turns, and each lets the cycle of the
        trigger logs and the state poll that wait for the connection go
        first.
        """
        device, check = self.coordinator.device, self.entity_description.check
        async with self._checks:
            # The gate is taken in the class of the state poll and let go
            # without any request, once the reads ahead of it are done.
            async with device.protocol.gate.async_hold(TapoKasaPriority.STATE):
                pass
            await (
                device.async_read_now(check)
                if isinstance(check, TapoKasaQuery)
                else device.async_call(check.method, check.params)
            )

    @override
    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        """Install the firmware offered and wait for the end of the upgrade.

        The device is read until it runs another firmware. Once the grace
        period passed, a device that reports no upgrade under way, holds no
        downloaded firmware and still runs the same firmware failed to
        install it: when it reports a failure it did not report before, or
        else when it came back from a refresh that failed, such as a
        restart. A device that waits for its hub to transfer the firmware
        when the time limit comes is left to it. The firmware check is sent
        again after a success, so that the offer of the new firmware
        replaces the old one, unless the entry reloads for the new firmware,
        which reads the device again. The wait ends when the entity is
        removed, since the coordinator no longer reads the device:
        successfully when the device was last read with another firmware, as
        when its entry reloads for it, with an error otherwise. The entity
        that replaces it shows the outcome and checks for firmware on its
        own.
        """
        description = self.entity_description
        coordinator = self.coordinator
        start = coordinator.data.info.sw_version
        cleared = self._failure(coordinator.data) is None
        self._installing = self._attr_in_progress = True
        self.async_write_ha_state()
        try:
            await async_execute(coordinator, self._async_start())
            deadline = (accepted := monotonic()) + _INSTALL_TIMEOUT.total_seconds()
            went_down = False
            while True:
                await asyncio.sleep(_INSTALL_POLL)
                if self._removed:
                    # A planned refresh may see the new firmware first, and
                    # have the entry reloaded for it before this wait reads
                    # the device again: the version it read is the outcome.
                    if coordinator.data.info.sw_version != start:
                        return
                    raise HomeAssistantError(
                        **translation("update_install_interrupted")
                    )
                await coordinator.async_refresh()
                if coordinator.failures:
                    went_down = True
                elif (snapshot := coordinator.data).info.sw_version != start:
                    break
                else:
                    failure = self._failure(snapshot)
                    cleared = cleared or failure is None
                    if (
                        not description.progress_fn(snapshot)
                        and self._downloaded(snapshot) is None
                        and monotonic() - accepted >= _INSTALL_GRACE
                    ):
                        if cleared and failure is not None:
                            raise HomeAssistantError(**failure)
                        if went_down:
                            raise HomeAssistantError(
                                **translation("update_install_failed")
                            )
                if monotonic() >= deadline:
                    if not self._awaiting(coordinator.data):
                        raise HomeAssistantError(
                            **translation(
                                "update_install_timeout",
                                minutes=str(
                                    int(_INSTALL_TIMEOUT.total_seconds() // 60)
                                ),
                            )
                        )
                    _LOGGER.info(
                        "%s waits for its hub to send the new firmware, which the"
                        " hub does when the device wakes up",
                        coordinator.device.info.name,
                    )
                    break
        finally:
            self._installing = False
        await self._async_check()

    def _failure(self, snapshot: TapoKasaSnapshot) -> TapoKasaTranslation | None:
        """Return the failure of its last upgrade the device reports, None for none."""
        return (
            None
            if (failure_fn := self.entity_description.failure_fn) is None
            else failure_fn(snapshot)
        )

    def _downloaded(self, snapshot: TapoKasaSnapshot) -> timedelta | None:
        """Return how long the device takes to install a firmware it holds, if any."""
        return (
            None
            if (downloaded_fn := self.entity_description.downloaded_fn) is None
            else downloaded_fn(snapshot)
        )

    def _awaiting(self, snapshot: TapoKasaSnapshot) -> bool:
        """Tell whether the device waits for its hub to transfer the firmware."""
        return (
            awaiting_fn := self.entity_description.awaiting_fn
        ) is not None and awaiting_fn(snapshot)

    async def _async_start(self) -> None:
        """Ask the device to install the firmware offered.

        A camera that refuses because its battery is too low says so with a
        code of its own.
        """
        description, device = self.entity_description, self.coordinator.device
        assert description.install is not None
        install = description.install
        try:
            await (
                device.async_native(install.method, install.params or {})
                if description.native
                else device.async_call(install.method, install.params)
            )
        except TapoKasaDeviceError as err:
            if err.code == _CODE_LOW_ENERGY:
                raise HomeAssistantError(**translation("update_low_battery")) from err
            raise


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the firmware entities of a device and of the devices paired with it.

    The entities of the entry, those of devices paired later included, share
    one lock, at which their firmware checks take turns.
    """
    async_track_entities(
        entry,
        async_add_entities,
        partial(TapoKasaUpdate, checks=asyncio.Lock()),
        UPDATES,
    )
