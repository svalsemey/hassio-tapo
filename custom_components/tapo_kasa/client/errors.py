"""Exceptions raised by the Tapo / Kasa client.

Every failure the client reports derives from TapoKasaError, so a caller can
catch the whole family at once or react to one branch: the device cannot be
reached, its answer cannot be used, it refused a request with an error code,
or it belongs to a family the client does not handle.

The text of an exception is fixed by its class and never contains anything
received from a device or typed by the user. What a caller needs to react is
carried by attributes instead: the error code and the method of a refused
request, the remaining seconds of a lockout, the name of an encryption scheme.
"""

from typing import ClassVar, override


class TapoKasaError(Exception):
    """Report a failure of the client; base of the whole hierarchy."""

    # Text rendered by str() for the class, free of any device data.
    _text: ClassVar[str] = "Request to the device failed"

    @override
    def __str__(self) -> str:
        """Return the fixed text of the class."""
        return self._text


class TapoKasaConnectionError(TapoKasaError):
    """Report a device that is unreachable, refuses or resets the connection."""

    _text = "Connection to the device failed"


class TapoKasaTimeoutError(TapoKasaConnectionError, TimeoutError):
    """Report a device that did not answer within the time limit.

    The class also derives from the built-in TimeoutError, so handlers written
    for generic timeouts catch it.
    """

    _text = "No answer from the device within the time limit"


class TapoKasaResponseError(TapoKasaError):
    """Report an unexpected HTTP status or an answer that cannot be decoded."""

    _text = "Unexpected answer from the device"


class TapoKasaDeviceError(TapoKasaError):
    """Report a request the device refused with an error code.

    The code is 0 when the failure comes without one, which happens for the
    subclasses raised on a lost session, a failed handshake proof or a
    request the client refuses to send.
    """

    _text = "Request refused by the device"

    def __init__(self, *, code: int = 0, method: str | None = None) -> None:
        """Store the error code and the name of the method that failed."""
        super().__init__()
        self.code = code
        self.method = method

    @override
    def __str__(self) -> str:
        """Name the method and the code, or return the fixed text without a code."""
        return (
            f"{self.method or 'Request'} failed with code {self.code}"
            if self.code
            else self._text
        )


class TapoKasaRetryableError(TapoKasaDeviceError):
    """Report a failure that a new session and another attempt can clear."""

    _text = "Session lost or refused by the device"


class TapoKasaAuthError(TapoKasaDeviceError):
    """Report credentials the device refused."""

    _text = "Credentials refused by the device"


class TapoKasaLockoutError(TapoKasaAuthError):
    """Report a device that suspended logins after too many failures.

    The seconds left before the device accepts a login again are 0 when it
    does not tell them.
    """

    _text = "Logins temporarily suspended by the device"

    def __init__(
        self, *, seconds: int = 0, code: int = 0, method: str | None = None
    ) -> None:
        """Store the seconds left of the suspension next to the code and method."""
        super().__init__(code=code, method=method)
        self.seconds = seconds


class TapoKasaChildOfflineError(TapoKasaDeviceError):
    """Report a write refused because the hub reports the child offline."""

    _text = "Child device offline"


class TapoKasaUnsupportedError(TapoKasaError):
    """Report a device family or an encryption scheme the client cannot handle."""

    _text = "Device not supported"

    def __init__(self, *, scheme: str | None = None) -> None:
        """Store the encryption scheme the device announced, when that is the cause."""
        super().__init__()
        self.scheme = scheme
