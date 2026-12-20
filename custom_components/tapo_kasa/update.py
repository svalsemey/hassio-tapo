"""Update platform of the Tapo / Kasa integration.

Each device gets one firmware entity. The version installed is the one the
device reports about itself; the version offered is the one the vendor cloud
gave the device at its last check, which the device keeps and answers
without asking the cloud again. While the entity is enabled, it makes the
device check for a new firmware once a day, a few minutes after Home
Assistant starts and every day after that, then reads the device again. This
is the only request of the integration that makes a device contact the
vendor cloud.

Cameras, doorbells, hubs and the cameras paired with a hub speak the camera
dialect: their firmware is installed from Home Assistant. The action waits
for the end of the upgrade: it reads the device every few seconds, keeps the
entity available while the device restarts, and ends when the device runs
another firmware, when it came back from a restart or reported a failed
upgrade still running the same firmware, or when the upgrade takes too long.
Some cameras keep reporting an idle upgrade right after they accepted the
request, so a failure is only concluded after a grace period.

A chime only tells which firmware is offered and how far its download went:
its entity shows them without offering an installation.

Firmware versions read as dotted numbers followed by a build date, such as
1.0.11 Build 231019 Rel.42741n, the date having six or eight digits. Two
versions of this form are compared by their numbers, then by their build
date when both have one; any other pair is compared the way Home Assistant
compares versions. An offer that is not newer than the installed firmware
is shown as the installed version, so that it cannot be installed.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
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
from homeassistant.core import HassJob, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_interval

from .client import (
    JsonObject,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaQuery,
    TapoKasaRequest,
    TapoKasaSnapshot,
    catalog,
)
from .const import DOMAIN
from .coordinator import TapoKasaConfigEntry
from .entity import (
    TapoKasaEntity,
    TapoKasaEntityDescription,
    async_execute,
    async_track_entities,
)

_LOGGER = logging.getLogger(__name__)

# An install holds its action call for minutes, and the client already
# serialises the traffic of a connection.
PARALLEL_UPDATES = 0

# Path of the firmware offer inside the read of the camera dialect.
_OFFER: Final = ("cloud_config", "upgrade_info")

# Path of the state of the upgrade machinery inside the read of the camera
# dialect.
_UPGRADE_STATUS: Final = ("cloud_config", "upgrade_status")

# State of the upgrade machinery of a camera that is not upgrading.
_IDLE_STATE: Final = "normal"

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


def _text(value: object) -> str | None:
    """Return a text that is not empty, None for anything else."""
    return value if isinstance(value, str) and value else None


def _camera_latest(snapshot: TapoKasaSnapshot) -> str | None:
    """Return the firmware version offered to a device of the camera dialect."""
    return _text(snapshot.get(catalog.FIRMWARE_LATEST, *_OFFER, "version"))


def _chime_latest(snapshot: TapoKasaSnapshot) -> str | None:
    """Return the firmware version offered to a chime.

    A chime always names the latest firmware, its own one included, and
    tells apart whether it should be installed.
    """
    return (
        _text(snapshot.get(catalog.CHIME_LATEST_FW, "fw_ver"))
        if snapshot.get(catalog.CHIME_LATEST_FW, "need_to_upgrade") is True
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
        _text(notes.replace(_ESCAPED_NEWLINE, "\n").strip())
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


def _camera_failed(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device of the camera dialect reports a failed last upgrade."""
    return (
        snapshot.get(catalog.FIRMWARE_STATUS, *_UPGRADE_STATUS, "lastUpgradingSuccess")
        is False
    )


def _camera_auto_update(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a device of the camera dialect installs new firmware by itself."""
    return bool(
        snapshot.get(catalog.AUTO_UPGRADE, "auto_upgrade", "common", "enabled") == "on"
    )


def _chime_download(snapshot: TapoKasaSnapshot) -> int | None:
    """Return the percentage of a firmware download a chime is busy with, if any.

    An idle chime reports a status of 0 and a progress of 0.
    """
    progress = snapshot.get(catalog.CHIME_FW_DOWNLOAD, "download_progress")
    progress = progress if type(progress) is int else 0
    return (
        progress
        if snapshot.get(catalog.CHIME_FW_DOWNLOAD, "status") not in (None, 0)
        or 0 < progress < 100
        else None
    )


def _chime_progress(snapshot: TapoKasaSnapshot) -> bool:
    """Tell whether a chime reports a firmware download or install under way."""
    return _chime_download(snapshot) is not None


@dataclass(frozen=True, kw_only=True)
class TapoKasaUpdateEntityDescription(
    TapoKasaEntityDescription, UpdateEntityDescription
):
    """Describe the firmware entity of a dialect.

    latest_fn gives the version offered and notes_fn its release notes, both
    None when nothing is offered. progress_fn tells whether the device
    reports an upgrade under way, percentage_fn how far it went, failed_fn
    whether its last upgrade failed and auto_update_fn whether it installs
    new firmware by itself. Without the last three, the entity shows no
    percentage, sees no failure and reports no automatic update.

    check is the request that makes the device ask the vendor cloud for new
    firmware, and install the payload of the do request that installs the
    firmware offered; the entity offers no installation without it.
    """

    latest_fn: Callable[[TapoKasaSnapshot], str | None]
    notes_fn: Callable[[TapoKasaSnapshot], str | None]
    progress_fn: Callable[[TapoKasaSnapshot], bool]
    percentage_fn: Callable[[TapoKasaSnapshot], int | None] | None = None
    failed_fn: Callable[[TapoKasaSnapshot], bool] | None = None
    auto_update_fn: Callable[[TapoKasaSnapshot], bool] | None = None
    check: TapoKasaRequest | None = None
    install: JsonObject = field(default_factory=dict)


# Firmware entities, one per dialect. No device answers both reads, hence
# the shared key.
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
        failed_fn=_camera_failed,
        auto_update_fn=_camera_auto_update,
        # The devices expect the text null, not a JSON null.
        check=catalog.write_request(
            "checkFirmwareVersionByCloud",
            "cloud_config",
            "check_fw_version",
            value="null",
        ),
        install=catalog.nest("cloud_config", "fw_download", value="null"),
    ),
    # Without an installation, Home Assistant files the entity of a chime
    # under diagnostics.
    TapoKasaUpdateEntityDescription(
        key="firmware",
        device_class=UpdateDeviceClass.FIRMWARE,
        entity_category=EntityCategory.DIAGNOSTIC,
        query=catalog.CHIME_LATEST_FW,
        latest_fn=_chime_latest,
        notes_fn=partial(
            _release_notes, _chime_latest, catalog.CHIME_LATEST_FW, ("release_note",)
        ),
        progress_fn=_chime_progress,
        percentage_fn=_chime_download,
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
        self._attr_in_progress = self._installing or description.progress_fn(snapshot)
        self._attr_update_percentage = (
            percentage_fn(snapshot)
            if (percentage_fn := description.percentage_fn)
            else None
        )
        self._attr_auto_update = (
            auto_update_fn := description.auto_update_fn
        ) is not None and auto_update_fn(snapshot)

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
        await super().async_will_remove_from_hass()

    @override
    async def async_added_to_hass(self) -> None:
        """Plan the firmware checks of the device, while the entity exists."""
        await super().async_added_to_hass()
        if self.entity_description.check is not None:
            self.async_on_remove(
                async_call_later(
                    self.hass,
                    _FIRST_CHECK_DELAY,
                    HassJob(self._async_check, cancel_on_shutdown=True),
                )
            )
            self.async_on_remove(
                async_track_time_interval(
                    self.hass,
                    self._async_check,
                    _CHECK_INTERVAL,
                    cancel_on_shutdown=True,
                )
            )

    async def _async_check(self, _now: datetime | None = None) -> None:
        """Make the device look for new firmware, then read the offer it got.

        A device kept off the internet refuses the check, which is not an
        error: the offer stays as it is. A device that cannot be reached, a
        paired device whose hub does not answer and a device that installs a
        firmware from this entity are not asked.
        """
        device = self.coordinator.device
        if (
            (check := self.entity_description.check) is None
            or self._installing
            or not self.coordinator.online
        ):
            return
        try:
            await device.async_call(check.method, check.params)
        except TapoKasaError:
            _LOGGER.debug("Firmware check of %s refused", device.info.name)
            return
        await self.coordinator.async_request_refresh()

    @override
    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        """Install the firmware offered and wait for the end of the upgrade.

        The device is read until it runs another firmware. A device that came
        back from a restart, or that reports a failed upgrade it did not
        report before, still running the same firmware once the grace period
        passed, failed to install it. The firmware check is sent again after
        a success, so that the offer of the new firmware replaces the old one.
        The wait ends when the entity is removed: the coordinator no longer
        reads the device, and the entity that replaces it shows the outcome.
        """
        description = self.entity_description
        coordinator = self.coordinator
        start = coordinator.data.info.sw_version
        failed_before = self._failed(coordinator.data)
        self._installing = self._attr_in_progress = True
        self.async_write_ha_state()
        try:
            await async_execute(coordinator, self._async_start())
            deadline = (accepted := monotonic()) + _INSTALL_TIMEOUT.total_seconds()
            went_down = False
            while True:
                await asyncio.sleep(_INSTALL_POLL)
                if self._removed:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="update_install_interrupted",
                    )
                await coordinator.async_refresh()
                if not coordinator.last_update_success:
                    went_down = True
                elif (snapshot := coordinator.data).info.sw_version != start:
                    break
                elif (
                    not description.progress_fn(snapshot)
                    and monotonic() - accepted >= _INSTALL_GRACE
                    and (went_down or (not failed_before and self._failed(snapshot)))
                ):
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="update_install_failed",
                    )
                if monotonic() >= deadline:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="update_install_timeout",
                        translation_placeholders={
                            "minutes": str(int(_INSTALL_TIMEOUT.total_seconds() // 60))
                        },
                    )
        finally:
            self._installing = False
        await self._async_check()

    def _failed(self, snapshot: TapoKasaSnapshot) -> bool:
        """Tell whether the device reports that its last upgrade failed."""
        return (
            failed_fn := self.entity_description.failed_fn
        ) is not None and failed_fn(snapshot)

    async def _async_start(self) -> None:
        """Ask the device to install the firmware offered.

        A camera that refuses because its battery is too low says so with a
        code of its own.
        """
        try:
            await self.coordinator.device.async_native(
                "do", self.entity_description.install
            )
        except TapoKasaDeviceError as err:
            if err.code == _CODE_LOW_ENERGY:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="update_low_battery"
                ) from err
            raise


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TapoKasaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the firmware entities of a device and of the cameras paired with it."""
    async_track_entities(entry, async_add_entities, TapoKasaUpdate, UPDATES)
