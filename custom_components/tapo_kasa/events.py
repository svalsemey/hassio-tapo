"""ONVIF event manager of a Tapo / Kasa config entry.

A mains powered camera or doorbell sends its detections as ONVIF events, to
the camera account the user creates for the device in the Tapo app. An entry
with that account gets one manager, created by the entry setup, which holds a
pull-point subscription on the device through the ONVIF client and hands
each detection it pulls to the entities that listen for it.

The subscription is held while at least one detection sensor of the entry
listens, so that disabling every detection sensor of a device stops it. It
starts once the entry setup has added the entities, so that the state the
device sends when it subscribes reaches all of them, and stops when the
last listener goes. It runs as a background task of the config entry, so
that it also ends when the entry is unloaded or Home Assistant stops; the
subscription is then cancelled, the device having only a few of them to
offer. While it runs, the manager pulls the pending messages, renews the
subscription when half of its lifetime is spent, and creates a new one after
any failure, with a client whose clock offset is read again. The delay
before a new attempt grows with each failure in a row, up to ten minutes.

The device dates the tokens it accepts by its own clock, which moves when
Home Assistant or its own time server sets it: the tokens of a client that
read the clock before are then refused. The first refusal since the events
last flowed is therefore not reported, and a new client, which reads the
clock again, subscribes at once.

The detections are only known while the subscription works, which the
manager tells its listeners once a pull succeeded on it. The messages of
that pull are handed over first, so that the state the device resends at
each subscription reaches the entities before they become available again,
instead of looking like a new detection. A failure is logged as a warning
when the events were working, then at debug level while it lasts. When the
attempts keep failing, a repair issue tells the user why in plain words:
refused camera account, no event service, device out of reach, or anything
else the device answered. The issue is deleted as soon as a pull succeeds
again, when no detection sensor listens any more, when the entry no longer
has a camera account, and when the entry is removed.

Each detection is handed over as an update that names the property it
belongs to, the topic and the source items of the message, so that the
lenses and rules of one device stay apart, whether the device reports the
detection or its end, and whether the message only repeats the state the
device resends at each subscription and renewal.
"""

import asyncio
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
import logging
from typing import Any, Final, Never

from homeassistant.const import CONF_HOST
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from . import coordinator
from .client import (
    SUBSCRIPTION_LIFETIME,
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaCredentials,
    TapoKasaDeviceInfo,
    TapoKasaError,
    TapoKasaOnvifClient,
    TapoKasaOnvifDetection,
    TapoKasaOnvifEvent,
    TapoKasaUnsupportedError,
)
from .const import CONF_STREAM_PASSWORD, CONF_STREAM_USERNAME, DOMAIN

_LOGGER = logging.getLogger(__name__)

# Prefix of the identifier of the repair issue of an entry whose events keep
# failing, completed by the entry id.
_ISSUE_PREFIX: Final = "onvif_unavailable"

# Failed attempts in a row after which the repair issue is raised: a camera
# that restarts or drops off the network for a moment does not raise it.
_REPAIR_AFTER: Final = 5

# Seconds to wait before a new attempt, by number of failures in a row; the
# last delay repeats while the failures last.
_RETRY_DELAYS: Final = (10, 20, 40, 80, 160, 320, 600)

# Seconds left to a subscription under which it is renewed: half its
# lifetime, far more than the longest pull.
_RENEW_MARGIN: Final = SUBSCRIPTION_LIFETIME / 2

# Seconds to wait after a pull that brought nothing, so that a device that
# answers at once instead of holding the pull is not asked continuously.
_IDLE_PAUSE: Final = 1.0

# Seconds left to the device to cancel the subscription when the manager
# stops, so that neither the unload of the entry nor the stop of Home
# Assistant waits longer for a device that does not answer.
_STOP_TIMEOUT: Final = 3.0

# Topics whose events are reported as ignored, each once: the topics come
# from the device, so that their number is bounded here.
_IGNORED_LIMIT: Final = 32

# Property operations of a message: the state resent at each subscription
# and renewal, and a property the device no longer has.
_INITIALIZED: Final = "Initialized"
_DELETED: Final = "Deleted"


# Property of a detection: the topic of its messages and their source items,
# which tell apart the lenses and the rules of a device.
type TapoKasaDetectionSource = tuple[str, frozenset[tuple[str, str]]]


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaDetectionUpdate:
    """State of one detection property, as one message of the device tells it."""

    # Property the message is about.
    source: TapoKasaDetectionSource
    # Whether the property is detecting; a deleted property is not.
    detected: bool
    # Whether the message only repeats the state at a subscription or a
    # renewal, which is no new detection.
    initial: bool


# Function called with each update of the detection it listens for.
type TapoKasaDetectionListener = Callable[[TapoKasaDetectionUpdate], None]


def _issue_id(entry_id: str) -> str:
    """Return the identifier of the repair issue of an entry."""
    return f"{_ISSUE_PREFIX}_{entry_id}"


def _issue_key(err: TapoKasaError) -> str:
    """Return the translation key of the repair issue that explains a failure."""
    match err:
        case TapoKasaAuthError():
            return "onvif_auth"
        case TapoKasaUnsupportedError():
            return "onvif_unsupported"
        case TapoKasaConnectionError():
            return "onvif_unreachable"
    return "onvif_failed"


@callback
def async_delete_issue(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the repair issue of the events of an entry, if there is one."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry_id))


def stream_credentials(data: Mapping[str, Any]) -> TapoKasaCredentials | None:
    """Return the camera account of an entry, None without one.

    The account serves the RTSP streams and ONVIF, which take nothing else.
    """
    if not (username := data.get(CONF_STREAM_USERNAME)) or not (
        password := data.get(CONF_STREAM_PASSWORD)
    ):
        return None
    return TapoKasaCredentials(username=username, password=password)


def onvif_factory(
    hass: HomeAssistant,
    entry: coordinator.TapoKasaConfigEntry,
    info: TapoKasaDeviceInfo,
) -> Callable[[], TapoKasaOnvifClient] | None:
    """Return what creates an ONVIF client of the device reached by an entry.

    The result is None unless the device is a mains powered camera or
    doorbell and the entry has its camera account. Each call of the factory
    returns a new client.
    """
    if not info.streams or (account := stream_credentials(entry.data)) is None:
        return None
    return partial(
        TapoKasaOnvifClient,
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        account,
    )


class TapoKasaEventManager:
    """Keep the ONVIF subscription of an entry and dispatch its detections."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: coordinator.TapoKasaConfigEntry,
        client_factory: Callable[[], TapoKasaOnvifClient],
    ) -> None:
        """Prepare the manager of an entry; nothing is sent before it starts."""
        self.hass = hass
        self.entry = entry
        self._client_factory = client_factory
        # Whether the entry setup added the entities, after which the
        # subscription is held while a detection is listened for.
        self._started = False
        # Task that holds the subscription, None while none is held.
        self._task: asyncio.Task[None] | None = None
        # Whether a pull succeeded on the subscription, which stays so while a
        # refusal of the camera account is retried at once.
        self._available = False
        self._failures = 0
        # Whether a refusal of the camera account was retried at once since
        # the last pull that succeeded.
        self._retried = False
        self._listeners: dict[
            TapoKasaOnvifDetection, set[TapoKasaDetectionListener]
        ] = {}
        self._availability_listeners: set[CALLBACK_TYPE] = set()
        # Topics already reported as ignored, each reported once, up to a limit.
        self._ignored: set[str] = set()

    @property
    def available(self) -> bool:
        """Tell whether the subscription works, a pull having succeeded on it."""
        return self._available

    @callback
    def async_start(self) -> None:
        """Hold the subscription from now on, while a detection is listened for."""
        self._started = True
        self._async_update()

    @callback
    def async_listen(
        self, detection: TapoKasaOnvifDetection, listener: TapoKasaDetectionListener
    ) -> CALLBACK_TYPE:
        """Call a listener with each update of a detection; return its removal."""
        listeners = self._listeners.setdefault(detection, set())
        listeners.add(listener)
        self._async_update()

        @callback
        def async_remove() -> None:
            """Remove the listener, and the subscription with the last one."""
            listeners.discard(listener)
            self._async_update()

        return async_remove

    @callback
    def async_listen_availability(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call a listener when the subscription starts or stops working."""
        self._availability_listeners.add(listener)
        return partial(self._availability_listeners.discard, listener)

    @callback
    def _async_update(self) -> None:
        """Hold the subscription while a detection is listened for, and only then.

        Without any listener, the subscription is cancelled, and the failures
        it counted and the repair issue they raised are forgotten.
        """
        if any(self._listeners.values()):
            if self._started and self._task is None:
                self._task = self.entry.async_create_background_task(
                    self.hass,
                    self._async_run(),
                    f"{DOMAIN} events of {self.entry.title}",
                )
            return
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self._failures = 0
        self._retried = False
        async_delete_issue(self.hass, self.entry.entry_id)

    async def _async_run(self) -> None:
        """Keep a subscription and dispatch its events until cancelled.

        A failure leaves the subscription to a new client after the delay it
        calls for. The subscription held when the task ends is cancelled,
        within a short time limit.
        """
        client: TapoKasaOnvifClient | None = None
        try:
            while True:
                client = self._client_factory()
                try:
                    await self._async_serve(client)
                except TapoKasaError as err:
                    delay = self._async_handle_failure(err)
                    if isinstance(err, TapoKasaAuthError) and client.subscribed:
                        # The cancellation would carry a token dated by the
                        # same clock as the refused one: the clock is read
                        # again first.
                        with suppress(TapoKasaError):
                            await client.async_get_time()
                await client.async_unsubscribe()
                await asyncio.sleep(delay)
        finally:
            self._async_set_available(False)
            if client is not None:
                with suppress(TimeoutError):
                    async with asyncio.timeout(_STOP_TIMEOUT):
                        await client.async_unsubscribe()

    async def _async_serve(self, client: TapoKasaOnvifClient) -> Never:
        """Subscribe, then pull and renew until a failure raises.

        The messages of a pull are handed over before the events are told to
        work again.
        """
        await client.async_subscribe()
        while True:
            now = dt_util.utcnow()
            if ((client.expires or now) - now).total_seconds() <= _RENEW_MARGIN:
                await client.async_renew()
            events = await client.async_pull()
            self._retried = False
            self._async_dispatch(events)
            self._async_set_working()
            if not events:
                await asyncio.sleep(_IDLE_PAUSE)

    @callback
    def _async_dispatch(self, events: list[TapoKasaOnvifEvent]) -> None:
        """Hand each detection event to the listeners of its detection.

        An event of a topic or a data item the topic table does not know, or
        whose value is not a boolean, is ignored. The first topics ignored
        are each logged once.
        """
        for event in events:
            if event.key is None or event.state is None:
                if (
                    event.topic not in self._ignored
                    and len(self._ignored) < _IGNORED_LIMIT
                ):
                    self._ignored.add(event.topic)
                    _LOGGER.debug("Ignoring events of topic %s", event.topic)
                continue
            update = TapoKasaDetectionUpdate(
                source=(event.topic, frozenset(event.source.items())),
                detected=event.state and event.operation != _DELETED,
                initial=event.operation == _INITIALIZED,
            )
            for listener in tuple(self._listeners.get(event.key, ())):
                listener(update)

    @callback
    def _async_set_available(self, available: bool) -> None:
        """Record whether the subscription works and tell the listeners of a change."""
        if self._available is available:
            return
        self._available = available
        for listener in tuple(self._availability_listeners):
            listener()

    @callback
    def _async_set_working(self) -> None:
        """Clear what the previous failures left, once the events flow again."""
        if self._available:
            return
        if self._failures:
            _LOGGER.info("Events of %s are received again", self.entry.title)
        self._failures = 0
        async_delete_issue(self.hass, self.entry.entry_id)
        self._async_set_available(True)

    @callback
    def _async_handle_failure(self, err: TapoKasaError) -> float:
        """Report a failure of the subscription; return the delay before a new one.

        The first refusal of the camera account since the last pull that
        succeeded is retried at once without being reported, since it most
        often comes from a clock the device no longer has. Other failures
        are counted, and raise the repair issue when they last.
        """
        if isinstance(err, TapoKasaAuthError) and not self._retried:
            self._retried = True
            _LOGGER.debug(
                "Camera account refused by %s, subscribing again at once",
                self.entry.title,
            )
            return 0
        self._async_set_available(False)
        self._failures += 1
        _LOGGER.log(
            logging.WARNING if self._failures == 1 else logging.DEBUG,
            "Events of %s are not received: %s",
            self.entry.title,
            err,
        )
        if self._failures >= _REPAIR_AFTER:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                _issue_id(self.entry.entry_id),
                config_entry_id=self.entry.entry_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=_issue_key(err),
                translation_placeholders={"name": self.entry.title},
            )
        return _RETRY_DELAYS[min(self._failures, len(_RETRY_DELAYS)) - 1]
