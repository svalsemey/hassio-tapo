"""Tests for the exceptions of the Tapo / Kasa client.

Beside the hierarchy and the fixed texts, the classes a refused method is
reported with are pinned for every code of the tables, in each of the two
places a code is read from: the answer of the device itself and the answer
a hub relays from a paired device.
"""

from copy import copy
from typing import Final

from custom_components.tapo_kasa.client.const import (
    AUTH_CODES,
    CODE_ATTEMPTS_EXCEEDED,
    CODE_CHILD_FAILED,
    CODE_CHILD_UNSUPPORTED,
    CODE_COMMON_FAILED,
    CODE_DEVICE_BLOCKED,
    CODE_DEVICE_TIMEOUT,
    CODE_INVALID_ARGUMENTS,
    CODE_INVALID_PARAMS,
    CODE_METHOD_NOT_SUPPORTED,
    CODE_PROTOCOL_FORMAT,
    CODE_REPEATED_REQUEST,
    CODE_SESSION_EXPIRED,
    CODE_TPAP_CREDENTIALS,
    CODE_TPAP_SESSION,
    CODE_UNKNOWN_CREDENTIALS,
    CODE_UNKNOWN_METHOD,
    CODE_UNSPECIFIC,
    FAILURE_CODES,
    INVALID_PARAMS_CODES,
    LOCKOUT_CODES,
    METHOD_CODES,
    RATE_CODES,
    RELAY_INVALID_PARAMS_CODES,
    RELAY_METHOD_CODES,
    RETRYABLE_CODES,
    SESSION_CODES,
    UNSUPPORTED_CODES,
)
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaChildFailureError,
    TapoKasaChildOfflineError,
    TapoKasaCompatibilityError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaError,
    TapoKasaInvalidParamsError,
    TapoKasaLockoutError,
    TapoKasaMethodError,
    TapoKasaRateError,
    TapoKasaRefusedError,
    TapoKasaResponseError,
    TapoKasaRetryableError,
    TapoKasaSessionLostError,
    TapoKasaTimeoutError,
    TapoKasaUnsupportedError,
    refusal,
)
from hypothesis import given, strategies as st
import pytest

# Every code a refused method can carry with a class of its own, in either
# place.
REFUSAL_CODES: Final = (
    METHOD_CODES
    | INVALID_PARAMS_CODES
    | FAILURE_CODES
    | RATE_CODES
    | RELAY_METHOD_CODES
    | RELAY_INVALID_PARAMS_CODES
)


@pytest.mark.parametrize(
    ("error", "parents"),
    [
        (TapoKasaError, (Exception,)),
        (TapoKasaConnectionError, (TapoKasaError,)),
        (TapoKasaTimeoutError, (TapoKasaConnectionError, TimeoutError)),
        (TapoKasaRefusedError, (TapoKasaConnectionError,)),
        (TapoKasaResponseError, (TapoKasaError,)),
        (TapoKasaDeviceError, (TapoKasaError,)),
        (TapoKasaRetryableError, (TapoKasaDeviceError,)),
        (TapoKasaAuthError, (TapoKasaDeviceError,)),
        (TapoKasaLockoutError, (TapoKasaAuthError,)),
        (TapoKasaChildOfflineError, (TapoKasaDeviceError,)),
        (TapoKasaUnsupportedError, (TapoKasaError,)),
        (TapoKasaRateError, (TapoKasaRetryableError,)),
        (TapoKasaSessionLostError, (TapoKasaRetryableError,)),
        (TapoKasaMethodError, (TapoKasaDeviceError,)),
        (TapoKasaInvalidParamsError, (TapoKasaDeviceError,)),
        (TapoKasaChildFailureError, (TapoKasaDeviceError,)),
        (TapoKasaCompatibilityError, (TapoKasaError,)),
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
        (TapoKasaRefusedError(), "Connection refused by the device"),
        (TapoKasaResponseError(), "Unexpected answer from the device"),
        (TapoKasaDeviceError(), "Request refused by the device"),
        (TapoKasaRetryableError(), "Session lost or refused by the device"),
        (TapoKasaSessionLostError(), "Session no longer known by the device"),
        (TapoKasaAuthError(), "Credentials refused by the device"),
        (
            TapoKasaLockoutError(seconds=1799),
            "Logins temporarily suspended by the device",
        ),
        (TapoKasaChildOfflineError(method="setLensMaskConfig"), "Child device offline"),
        (TapoKasaUnsupportedError(scheme="FUTURE"), "Device not supported"),
        (TapoKasaRateError(), "Request repeated too soon"),
        (TapoKasaMethodError(), "Method not supported by the device"),
        (TapoKasaInvalidParamsError(), "Parameters refused by the device"),
        (TapoKasaChildFailureError(), "Request failed on the device"),
        (TapoKasaCompatibilityError(), "Handshake refused by the device"),
        (
            TapoKasaMethodError(code=-1002, method="get_trigger_logs"),
            "get_trigger_logs failed with code -1002",
        ),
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
            TapoKasaSessionLostError(code=-40401, method="setLensMaskConfig"),
            "setLensMaskConfig failed with code -40401",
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


def test_refused_settings_are_not_unsupported_devices() -> None:
    """Test that a method or parameters refused never read as a device not handled.

    A device that lacks one setting is still handled, so these errors must
    not reach the handlers of unsupported devices nor those of lost sessions.
    """
    for error in (
        TapoKasaMethodError,
        TapoKasaInvalidParamsError,
        TapoKasaChildFailureError,
    ):
        assert not issubclass(error, TapoKasaUnsupportedError | TapoKasaRetryableError)
    assert not issubclass(TapoKasaCompatibilityError, TapoKasaDeviceError)


@pytest.mark.parametrize(
    ("code", "direct", "relayed"),
    [
        (CODE_UNKNOWN_METHOD, TapoKasaMethodError, TapoKasaMethodError),
        (CODE_METHOD_NOT_SUPPORTED, TapoKasaMethodError, TapoKasaMethodError),
        (CODE_UNSPECIFIC, TapoKasaDeviceError, TapoKasaMethodError),
        (CODE_CHILD_UNSUPPORTED, TapoKasaDeviceError, TapoKasaMethodError),
        (CODE_PROTOCOL_FORMAT, TapoKasaInvalidParamsError, TapoKasaMethodError),
        (-CODE_PROTOCOL_FORMAT, TapoKasaDeviceError, TapoKasaMethodError),
        (CODE_INVALID_PARAMS, TapoKasaInvalidParamsError, TapoKasaInvalidParamsError),
        (
            CODE_INVALID_ARGUMENTS,
            TapoKasaInvalidParamsError,
            TapoKasaInvalidParamsError,
        ),
        (CODE_CHILD_FAILED, TapoKasaChildFailureError, TapoKasaChildFailureError),
        (CODE_DEVICE_TIMEOUT, TapoKasaChildFailureError, TapoKasaChildFailureError),
        (CODE_REPEATED_REQUEST, TapoKasaRateError, TapoKasaRateError),
        (CODE_SESSION_EXPIRED, TapoKasaDeviceError, TapoKasaDeviceError),
        (-64303, TapoKasaDeviceError, TapoKasaDeviceError),
        (0, TapoKasaDeviceError, TapoKasaDeviceError),
    ],
)
def test_refusal(
    code: int, direct: type[TapoKasaDeviceError], relayed: type[TapoKasaDeviceError]
) -> None:
    """Test the class of a refusal in each place its code is read from."""
    for error, expected in (
        (refusal(code, "get_device_info"), direct),
        (refusal(code, "get_device_info", relayed=True), relayed),
    ):
        assert type(error) is expected
        assert (error.code, error.method) == (code, "get_device_info")
    assert refusal(code).method is None


@given(st.integers())
def test_refusal_is_total(code: int) -> None:
    """Test that any code gives a device error, of a class of its own when listed."""
    for relayed, listed in (
        (False, METHOD_CODES | INVALID_PARAMS_CODES | FAILURE_CODES | RATE_CODES),
        (
            True,
            RELAY_METHOD_CODES
            | RELAY_INVALID_PARAMS_CODES
            | FAILURE_CODES
            | RATE_CODES,
        ),
    ):
        error = refusal(code, relayed=relayed)

        assert isinstance(error, TapoKasaDeviceError)
        assert error.code == code
        assert (type(error) is TapoKasaDeviceError) is (code not in listed)


def test_code_tables() -> None:
    """Test the relations between the tables of error codes.

    A code has one class in each place. A rate refusal is retried, never as a
    lost session. A refusal of a setting is retried once like a session
    loss only for the codes that mean either.
    """
    for tables in (
        (METHOD_CODES, INVALID_PARAMS_CODES, FAILURE_CODES, RATE_CODES),
        (RELAY_METHOD_CODES, RELAY_INVALID_PARAMS_CODES, FAILURE_CODES, RATE_CODES),
    ):
        assert sum(map(len, tables)) == len(frozenset().union(*tables))
    assert METHOD_CODES | INVALID_PARAMS_CODES | {CODE_UNSPECIFIC} == UNSUPPORTED_CODES
    assert {
        CODE_PROTOCOL_FORMAT,
        CODE_UNSPECIFIC,
    } == RETRYABLE_CODES & UNSUPPORTED_CODES
    assert SESSION_CODES == RETRYABLE_CODES - UNSUPPORTED_CODES
    assert {CODE_TPAP_SESSION, CODE_COMMON_FAILED} <= SESSION_CODES
    assert not RATE_CODES & RETRYABLE_CODES
    assert {CODE_TPAP_CREDENTIALS, CODE_UNKNOWN_CREDENTIALS} <= AUTH_CODES
    assert {CODE_DEVICE_BLOCKED, CODE_ATTEMPTS_EXCEEDED} == LOCKOUT_CODES
    assert not LOCKOUT_CODES & (AUTH_CODES | RETRYABLE_CODES | REFUSAL_CODES)
