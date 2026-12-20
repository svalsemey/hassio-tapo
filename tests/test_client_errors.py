"""Tests for the exceptions of the Tapo / Kasa client."""

from copy import copy

from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaChildOfflineError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
)
import pytest


@pytest.mark.parametrize(
    ("error", "parents"),
    [
        (TapoKasaError, (Exception,)),
        (TapoKasaConnectionError, (TapoKasaError,)),
        (TapoKasaTimeoutError, (TapoKasaConnectionError, TimeoutError)),
        (TapoKasaResponseError, (TapoKasaError,)),
        (TapoKasaDeviceError, (TapoKasaError,)),
        (TapoKasaRetryableError, (TapoKasaDeviceError,)),
        (TapoKasaAuthError, (TapoKasaDeviceError,)),
        (TapoKasaLockoutError, (TapoKasaAuthError,)),
        (TapoKasaChildOfflineError, (TapoKasaDeviceError,)),
        (TapoKasaUnsupportedError, (TapoKasaError,)),
    ],
)
def test_hierarchy(
    error: type[TapoKasaError], parents: tuple[type[Exception], ...]
) -> None:
    """Test that every exception derives from the documented parents."""
    assert error.__bases__ == parents


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (TapoKasaError(), "Request to the device failed"),
        (TapoKasaConnectionError(), "Connection to the device failed"),
        (TapoKasaTimeoutError(), "No answer from the device within the time limit"),
        (TapoKasaResponseError(), "Unexpected answer from the device"),
        (TapoKasaDeviceError(), "Request refused by the device"),
        (TapoKasaRetryableError(), "Session lost or refused by the device"),
        (TapoKasaAuthError(), "Credentials refused by the device"),
        (
            TapoKasaLockoutError(seconds=1799),
            "Logins temporarily suspended by the device",
        ),
        (TapoKasaChildOfflineError(method="setLensMaskConfig"), "Child device offline"),
        (TapoKasaUnsupportedError(scheme="FUTURE"), "Device not supported"),
        (
            TapoKasaDeviceError(code=-40106, method="getLensMaskConfig"),
            "getLensMaskConfig failed with code -40106",
        ),
        (TapoKasaDeviceError(code=40108), "Request failed with code 40108"),
        (
            TapoKasaRetryableError(code=-40401, method="getDeviceInfo"),
            "getDeviceInfo failed with code -40401",
        ),
        (
            TapoKasaAuthError(code=-40411, method="login"),
            "login failed with code -40411",
        ),
        (
            TapoKasaLockoutError(seconds=1685, code=-40404, method="login"),
            "login failed with code -40404",
        ),
    ],
)
def test_text(error: TapoKasaError, text: str) -> None:
    """Test that the text is fixed by the class, the method and the code."""
    assert str(error) == text


def test_timeout_is_a_generic_timeout() -> None:
    """Test that a handler of generic timeouts catches the client timeout."""
    with pytest.raises(TimeoutError):
        raise TapoKasaTimeoutError


def test_device_error_attributes() -> None:
    """Test the code and method carried by a device error, and their defaults."""
    error = TapoKasaDeviceError(code=-1008, method="setAlertConfig")

    assert (error.code, error.method) == (-1008, "setAlertConfig")
    assert (TapoKasaAuthError().code, TapoKasaAuthError().method) == (0, None)


def test_lockout_attributes() -> None:
    """Test the suspension carried by a lockout, unknown when not given."""
    error = TapoKasaLockoutError(seconds=1799, code=-40404, method="login")

    assert (error.seconds, error.code, error.method) == (1799, -40404, "login")
    assert TapoKasaLockoutError().seconds == 0


def test_unsupported_attributes() -> None:
    """Test the scheme carried by an unsupported device, absent by default."""
    assert TapoKasaUnsupportedError(scheme="FUTURE").scheme == "FUTURE"
    assert TapoKasaUnsupportedError().scheme is None


def test_copy_keeps_attributes() -> None:
    """Test that a copied exception keeps its attributes and its text."""
    error = copy(TapoKasaLockoutError(seconds=60, code=-40404, method="login"))

    assert (error.seconds, error.code, error.method) == (60, -40404, "login")
    assert str(error) == "login failed with code -40404"
