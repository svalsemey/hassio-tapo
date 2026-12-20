"""Config flow of the Tapo / Kasa integration.

Flows provided by this module:
 - user: ask for the address of a device, identify it while a progress
   screen is shown, ask for the account its login takes, then, for a mains
   powered camera or doorbell, for the optional camera account of its video
   streams.
 - dhcp: identify a device announced on the network, bring the host of a
   device that has an entry up to date, or offer an unknown device and go on
   as the user flow from the login.
 - reauth: ask for the account again once the device refused the stored one.
 - reconfigure: move an entry to another address of its device, or change,
   add or remove its camera account.
 - options: the transport of the video streams and the synchronisation of
   the clock, for the entries that have a camera account.

A device is identified without any credential, which tells how it logs in
and, on the local network, its MAC address. The MAC address is the unique id
of an entry: a device that has an entry is recognised by it, or by its address
when the identification could not reveal it, before anything is logged in to.

A device identified again for an entry, or that announces another login
scheme when it is logged in to, keeps the login generation already known of
it: what a device announces without credentials never lowers it.

Devices suspend logins after a few refused ones, so a submitted form logs in
exactly once, through the device layer, and the device is closed again at
once. What the user is told about a failure is an error key chosen here from
the kind of failure: nothing a device answered reaches a form.

The camera account is checked by opening the standard definition stream. It
is optional: an entry without it has no stream and no event.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import replace
import logging
from typing import Any, Final, override

import probatio

from homeassistant.components.stream import (
    StreamClientError,
    StreamOpenClientError,
    async_check_stream_client_error,
)
from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.util.network import is_host_valid

from .client import (
    TapoKasaAuthError,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDeviceInfo,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaStream,
    TapoKasaUnsupportedError,
    async_connect,
    async_probe,
    device_kind,
    rtsp_url,
)
from .const import (
    AUTOMATIC_PORTS,
    CONF_CONNECTION,
    CONF_RTSP_TRANSPORT,
    CONF_STREAM_PASSWORD,
    CONF_STREAM_USERNAME,
    CONF_TIME_SYNC,
    DEFAULT_RTSP_TRANSPORT,
    DEFAULT_TIME_SYNC,
    DOMAIN,
    TapoKasaRtspTransport,
)
from .coordinator import TapoKasaConfigEntry, error_translation, renewed_connection

_LOGGER = logging.getLogger(__name__)

# Name a device of the camera dialect logs in under, whatever the TP-Link
# account it belongs to: only the password of that account is asked for.
_ADMIN: Final = "admin"

# Sources of the flows that update an entry instead of creating one.
_UPDATE_SOURCES: Final = (SOURCE_REAUTH, SOURCE_RECONFIGURE)

# Failures to open a stream that mean the camera account was refused. Any
# other one means the stream could not be reached.
_STREAM_AUTH_ERRORS: Final = frozenset(
    {StreamClientError.Unauthorized, StreamClientError.Forbidden}
)

# Field of a password: masked while typed, and never filled in advance.
_PASSWORD_SELECTOR: Final = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD)
)

# Address of a device. A port left empty lets the identification find it.
_ADDRESS_SCHEMA: Final = probatio.Schema(
    {
        probatio.Required(CONF_HOST): probatio.All(
            str, probatio.Strip, probatio.Length(min=1)
        ),
        probatio.Optional(CONF_PORT): probatio.All(
            NumberSelector(
                NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX)
            ),
            probatio.Coerce(int),
        ),
    }
)

# Password of the TP-Link account, all a device of the camera dialect takes.
_CLOUD_PASSWORD_SCHEMA: Final = probatio.Schema(
    {probatio.Required(CONF_PASSWORD): _PASSWORD_SELECTOR}
)

# E-mail address and password of the TP-Link account, for a KLAP device.
_ACCOUNT_SCHEMA: Final = probatio.Schema(
    {
        probatio.Required(CONF_USERNAME): probatio.All(
            TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL)),
            probatio.Strip,
            probatio.Length(min=1),
        ),
        probatio.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
    }
)

# Form that asks for the account a device logs in with, by its dialect.
_LOGIN_SCHEMAS: Final = {
    TapoKasaDialect.CAMERA: _CLOUD_PASSWORD_SCHEMA,
    TapoKasaDialect.SMART: _ACCOUNT_SCHEMA,
}

# Camera account of the video streams. Both fields left empty do without it.
_STREAM_SCHEMA: Final = probatio.Schema(
    {
        probatio.Optional(CONF_STREAM_USERNAME): probatio.All(str, probatio.Strip),
        probatio.Optional(CONF_STREAM_PASSWORD): _PASSWORD_SELECTOR,
    }
)

# Options of an entry that has a camera account: how the video streams are
# carried, and whether the clock of the device, which only ONVIF sets under
# that account, follows the one of Home Assistant.
_OPTIONS_SCHEMA: Final = probatio.Schema(
    {
        probatio.Required(
            CONF_RTSP_TRANSPORT, default=DEFAULT_RTSP_TRANSPORT
        ): SelectSelector(
            SelectSelectorConfig(
                options=list(TapoKasaRtspTransport),
                mode=SelectSelectorMode.DROPDOWN,
                translation_key=CONF_RTSP_TRANSPORT,
            )
        ),
        probatio.Required(CONF_TIME_SYNC, default=DEFAULT_TIME_SYNC): BooleanSelector(),
    }
)


def _takes_camera_account(entry: TapoKasaConfigEntry) -> bool:
    """Tell whether the camera account of an entry can be reconfigured.

    An entry that has a camera account says so by itself. Without one the
    device tells, which takes an entry that is loaded: the account of a
    device that is out of reach could not be checked anyway.
    """
    return CONF_STREAM_USERNAME in entry.data or (
        entry.state is ConfigEntryState.LOADED
        and entry.runtime_data.device.info.streams
    )


def _announced_scheme(
    err: TapoKasaUnsupportedError, current: TapoKasaEncryption
) -> TapoKasaEncryption | None:
    """Return the scheme a device announced in place of the current one.

    The result is None when the device announced no scheme, the current one
    again, or one the client does not speak.
    """
    return next(
        (
            scheme
            for scheme in TapoKasaEncryption
            if scheme == err.scheme and scheme is not current
        ),
        None,
    )


class TapoKasaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the config flow for Tapo / Kasa."""

    VERSION = 1

    # Connection parameters of the device, set by its identification or read
    # from the entry the flow updates; every login step comes afterwards.
    _connection: TapoKasaConnection

    # Identity the device reported at login, which the steps after it use.
    _info: TapoKasaDeviceInfo

    def __init__(self) -> None:
        """Initialize the state collected across the steps."""
        self._host = ""
        # Port typed by the user, None to let the identification find it.
        self._port: int | None = None
        # MAC address and model the identification revealed, None over HTTP.
        self._mac: str | None = None
        self._model: str | None = None
        # Identification in progress behind the progress screen.
        self._probe_task: asyncio.Task[str | None] | None = None
        # Errors the next address form shows, and placeholders of the last
        # login error shown on a form.
        self._errors: dict[str, str] = {}
        self._error_placeholders: dict[str, str] = {}
        # Data of the entry being built, or of the entry being updated.
        self._data: dict[str, Any] = {}

    @staticmethod
    @callback
    @override
    def async_get_options_flow(
        config_entry: TapoKasaConfigEntry,
    ) -> TapoKasaOptionsFlow:
        """Return the options flow of an entry."""
        return TapoKasaOptionsFlow()

    @classmethod
    @callback
    @override
    def async_supports_options_flow(cls, config_entry: TapoKasaConfigEntry) -> bool:
        """Tell whether an entry has any option to offer.

        Both options need the camera account: the transport of the streams,
        and the clock, which only ONVIF sets. An ignored entry, which has no
        data, has none either.
        """
        return CONF_STREAM_USERNAME in config_entry.data

    @property
    def _address_step(self) -> str:
        """Return the step that asks for the address of the device."""
        return "reconfigure_host" if self.source == SOURCE_RECONFIGURE else "user"

    @property
    def _entry(self) -> TapoKasaConfigEntry:
        """Return the entry a reauthentication or a reconfiguration updates."""
        return (
            self._get_reauth_entry()
            if self.source == SOURCE_REAUTH
            else self._get_reconfigure_entry()
        )

    def _load_entry(self) -> TapoKasaConfigEntry:
        """Take over the data of the entry the flow updates; return the entry."""
        self._data = dict((entry := self._entry).data)
        self._host = self._data[CONF_HOST]
        self._connection = TapoKasaConnection.from_dict(
            {**self._data[CONF_CONNECTION], CONF_HOST: self._host}
        )
        self._port = (
            None if (port := self._connection.port) in AUTOMATIC_PORTS else port
        )
        return entry

    async def _async_bind(self, mac: str) -> None:
        """Take a MAC address as the unique id of the flow; abort on a wrong device.

        A flow that updates an entry only goes on with the device of that
        entry. A flow that adds a device stops at one that has an entry, whose
        host is brought up to date, and a discovery also stops when another
        flow is setting the device up.
        """
        await self.async_set_unique_id(
            format_mac(mac), raise_on_progress=self.source == SOURCE_DHCP
        )
        if self.source in _UPDATE_SOURCES:
            self._abort_if_unique_id_mismatch()
        else:
            self._abort_if_unique_id_configured(updates={CONF_HOST: self._host})

    async def _async_identify(self) -> str | None:
        """Identify the device at the address; return an error key on failure.

        A reconfiguration keeps the login generation known of the device of
        the entry when the identification announces a lower one.
        """
        try:
            probe = await async_probe(
                async_get_clientsession(self.hass, verify_ssl=False),
                self._host,
                port=self._port,
            )
            # A family the identification revealed is turned down before any
            # account is asked for when the client does not drive it.
            if probe.device_type is not None:
                device_kind(probe.device_type, probe.connection.dialect)
        except TapoKasaError as err:
            _LOGGER.debug("Identification of the device failed: %s", err)
            return (
                "unsupported_device"
                if isinstance(err, TapoKasaUnsupportedError)
                else "cannot_connect"
            )
        self._connection, self._mac, self._model = (
            renewed_connection(self._connection, probe.connection)
            if self.source == SOURCE_RECONFIGURE
            else probe.connection,
            probe.mac,
            probe.model,
        )
        return None

    async def _async_claim(self) -> None:
        """Abort unless the identified device is one the flow may log in to.

        The device is told by its MAC address when the identification
        revealed it. An identification over HTTP only gives its address:
        another entry at the same host and port then stands for the same
        device. A device told by its MAC address is not compared by address,
        since another device may have taken over the one of an entry.
        """
        if self._mac is not None:
            await self._async_bind(self._mac)
        elif any(
            entry.entry_id != self.context.get("entry_id")
            and entry.data[CONF_HOST] == self._host
            and entry.data[CONF_CONNECTION][CONF_PORT] == self._connection.port
            for entry in self._async_current_entries(include_ignore=False)
        ):
            raise AbortFlow("already_configured")

    def _login_error(self, err: TapoKasaError) -> str:
        """Return the error key of a failed login and set its placeholders.

        The minutes left of a suspension are the only detail that reaches
        the form.
        """
        match err:
            case TapoKasaLockoutError():
                self._error_placeholders = error_translation(err)[
                    "translation_placeholders"
                ]
                return "account_locked"
            case TapoKasaAuthError():
                return "invalid_auth"
            case TapoKasaUnsupportedError():
                return "unsupported_device"
        return "cannot_connect"

    async def _async_login(self, username: str, password: str) -> str | None:
        """Log in to the device once and close it; return an error key on failure.

        A device that turns the login down by announcing another scheme than the
        one it was identified with is tried once more with that scheme, which
        carries no further attempt on the account, at the login generation known
        of the device. The unique id is taken from the identity read at login
        when the identification could not reveal the MAC address.
        """
        self._error_placeholders = {}
        session = async_get_clientsession(self.hass, verify_ssl=False)
        credentials = TapoKasaCredentials(username=username, password=password)
        connection = self._connection
        try:
            try:
                device = await async_connect(
                    session, connection, credentials, retries=0
                )
            except TapoKasaUnsupportedError as err:
                if (scheme := _announced_scheme(err, connection.encryption)) is None:
                    raise
                connection = renewed_connection(
                    connection, replace(connection, encryption=scheme)
                )
                device = await async_connect(
                    session, connection, credentials, retries=0
                )
        except TapoKasaError as err:
            _LOGGER.debug("Login to the device failed: %s", err)
            return self._login_error(err)
        await device.async_close()
        if self._mac is None:
            # A device without a usable MAC address cannot be told apart.
            if not device.info.mac:
                return "unsupported_device"
            await self._async_bind(device.info.mac)
        self._connection, self._info = connection, device.info
        self._data |= {
            CONF_HOST: self._host,
            CONF_USERNAME: username,
            CONF_PASSWORD: password,
            CONF_CONNECTION: {
                key: value
                for key, value in connection.as_dict().items()
                if key != CONF_HOST
            },
        }
        return None

    async def _async_check_stream(
        self, account: dict[str, str]
    ) -> dict[str, str] | None:
        """Check a camera account; return the errors of the form on failure.

        An account left empty is accepted as it is, an account half filled
        is an error on the field left empty, and a complete one must open
        the standard definition stream.
        """
        if not any(account.values()):
            return None
        if (
            missing := next((key for key, value in account.items() if not value), None)
        ) is not None:
            return {missing: "incomplete_stream_account"}
        try:
            await async_check_stream_client_error(
                self.hass,
                rtsp_url(
                    self._host,
                    TapoKasaCredentials(
                        username=account[CONF_STREAM_USERNAME],
                        password=account[CONF_STREAM_PASSWORD],
                    ),
                    TapoKasaStream.SD,
                ),
            )
        except StreamOpenClientError as err:
            _LOGGER.debug("Video stream of the device not opened: %s", err.error_code)
            return {
                "base": "invalid_stream_auth"
                if err.error_code in _STREAM_AUTH_ERRORS
                else "cannot_connect_stream"
            }
        return None

    @callback
    def _async_finish(self) -> ConfigFlowResult:
        """Store what the flow collected, in the entry it updates or in a new one.

        An entry left without a camera account loses its options, which only
        apply with one.
        """
        if self.source in _UPDATE_SOURCES:
            return self.async_update_reload_and_abort(
                entry := self._entry,
                data=self._data,
                options=entry.options if CONF_STREAM_USERNAME in self._data else {},
            )
        return self.async_create_entry(
            title=self._info.name or self._host, data=self._data
        )

    async def _async_step_address(
        self, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Ask for the address of the device, then identify what is there.

        The form comes back with the error of an identification, or of the
        login of a reconfiguration, that failed.
        """
        errors, self._errors = self._errors, {}
        if user_input is not None:
            self._host, self._port = user_input[CONF_HOST], user_input.get(CONF_PORT)
            if is_host_valid(self._host):
                return await self.async_step_probe()
            errors = {CONF_HOST: "invalid_host"}
        return self.async_show_form(
            step_id=self._address_step,
            data_schema=self.add_suggested_values_to_schema(
                _ADDRESS_SCHEMA, {CONF_HOST: self._host, CONF_PORT: self._port}
            ),
            description_placeholders=self._error_placeholders,
            errors=errors,
        )

    async def _async_step_login(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Ask for the account the device logs in with, then log in with it.

        A device of the camera dialect takes the password of the TP-Link
        account under a fixed name, a KLAP device the e-mail address and the
        password. Once the device accepted the account, a flow that adds a
        mains powered camera or doorbell goes on with the camera account.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            if (
                error := await self._async_login(
                    user_input.get(CONF_USERNAME, _ADMIN), user_input[CONF_PASSWORD]
                )
            ) is None:
                return (
                    self._async_finish()
                    if self.source in _UPDATE_SOURCES or not self._info.streams
                    else await self.async_step_stream()
                )
            errors["base"] = error
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                _LOGIN_SCHEMAS[self._connection.dialect],
                {CONF_USERNAME: (user_input or self._data).get(CONF_USERNAME, "")},
            ),
            description_placeholders={"host": self._host} | self._error_placeholders,
            errors=errors,
        )

    async def _async_step_credentials(self) -> ConfigFlowResult:
        """Show the step that asks for the account the device logs in with."""
        return await (
            self.async_step_account()
            if self._connection.dialect is TapoKasaDialect.SMART
            else self.async_step_cloud_password()
        )

    async def _async_step_stream(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Ask for the camera account, check it and store what the flow collected.

        Only the name is suggested when the form comes back, never the
        password.
        """
        errors: dict[str, str] | None = None
        if user_input is not None:
            account = {
                CONF_STREAM_USERNAME: user_input.get(CONF_STREAM_USERNAME, ""),
                CONF_STREAM_PASSWORD: user_input.get(CONF_STREAM_PASSWORD, ""),
            }
            if (errors := await self._async_check_stream(account)) is None:
                self._data = {
                    key: value
                    for key, value in self._data.items()
                    if key not in account
                } | (account if account[CONF_STREAM_USERNAME] else {})
                return self._async_finish()
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                _STREAM_SCHEMA,
                {
                    CONF_STREAM_USERNAME: (user_input or self._data).get(
                        CONF_STREAM_USERNAME, ""
                    )
                },
            ),
            description_placeholders={"host": self._host},
            errors=errors,
        )

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the address of the device to add."""
        return await self._async_step_address(user_input)

    async def async_step_probe(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Identify the device while a progress screen is shown.

        A failure leads back to the address form, which shows it. An abort
        cannot come out of a progress screen, so what must stop the flow is
        left to the step that follows.
        """
        if self._probe_task is None:
            self._probe_task = self.hass.async_create_task(self._async_identify())
        if not self._probe_task.done():
            return self.async_show_progress(
                step_id="probe",
                progress_action="probe",
                description_placeholders={"host": self._host},
                progress_task=self._probe_task,
            )
        task, self._probe_task = self._probe_task, None
        if (error := task.result()) is None:
            return self.async_show_progress_done(next_step_id="identified")
        self._errors = {"base": error}
        return self.async_show_progress_done(next_step_id=self._address_step)

    async def async_step_identified(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Go on with the identified device, unless the flow must stop at it.

        A flow that adds a device asks for its account. A reconfiguration
        logs in with the stored one, to make sure that the device at the new
        address is the one of the entry, and comes back to the address form
        when the login fails.
        """
        await self._async_claim()
        if self.source != SOURCE_RECONFIGURE:
            return await self._async_step_credentials()
        if (
            error := await self._async_login(
                self._data[CONF_USERNAME], self._data[CONF_PASSWORD]
            )
        ) is None:
            return self._async_finish()
        self._errors = {"base": error}
        return await self._async_step_address(None)

    async def async_step_cloud_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password of the TP-Link account of a camera dialect device."""
        return await self._async_step_login("cloud_password", user_input)

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the TP-Link account of a KLAP device."""
        return await self._async_step_login("account", user_input)

    async def async_step_stream(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the optional camera account of a new device."""
        return await self._async_step_stream("stream", user_input)

    @override
    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle a device announced on the network.

        A device that has an entry is recognised by the MAC address it
        announced, before anything is sent to it, and its entry follows it to
        the address it announced. Any other device is identified and offered
        for setup, under the MAC address the identification revealed or,
        when it revealed none, the one announced.
        """
        self._host = discovery_info.ip
        await self._async_bind(discovery_info.macaddress)
        if (error := await self._async_identify()) is not None:
            return self.async_abort(reason=error)
        self._mac = self._mac or discovery_info.macaddress
        await self._async_claim()
        # The host name of a device is its model followed by the end of its
        # MAC address, of which only the model is shown.
        self.context["title_placeholders"] = {
            "name": self._model or discovery_info.hostname.partition("_")[0].upper(),
            "host": self._host,
        }
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask whether the discovered device is to be set up."""
        if user_input is not None:
            return await self._async_step_credentials()
        return self.async_show_form(
            step_id="discovery_confirm",
            description_placeholders=self.context["title_placeholders"],
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start the reauthentication of an entry whose device refused its account."""
        self.context["title_placeholders"] = {
            "name": self._load_entry().title,
            "host": self._host,
        }
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the account again and reload the entry once it is accepted."""
        return await self._async_step_login("reauth_confirm", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer what can be changed: the address, or the camera account.

        A device that takes no camera account only has its address to change.
        """
        if _takes_camera_account(self._load_entry()):
            return self.async_show_menu(
                step_id="reconfigure",
                menu_options=["reconfigure_host", "reconfigure_stream"],
            )
        return await self.async_step_reconfigure_host()

    async def async_step_reconfigure_host(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new address of the device of the entry."""
        return await self._async_step_address(user_input)

    async def async_step_reconfigure_stream(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the camera account of the entry, to change, add or remove it."""
        return await self._async_step_stream("reconfigure_stream", user_input)


class TapoKasaOptionsFlow(OptionsFlowWithReload):
    """Handle the options of an entry, which is reloaded when they change."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the options of the entry."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                _OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
