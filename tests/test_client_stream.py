"""Tests for the RTSP addresses of the Tapo / Kasa client."""

import logging
from typing import Final

from custom_components.tapo_kasa.client import TapoKasaCredentials
from custom_components.tapo_kasa.client.stream import (
    RTSP_PORT,
    TapoKasaStream,
    rtsp_url,
)
import pytest
from yarl import URL

from .conftest import logged

# Synthetic address and camera account of the device the addresses are for.
HOST: Final = "192.0.2.10"
ACCOUNT: Final = TapoKasaCredentials(username="viewer", password="synthetic-secret")

# Camera account made of the characters that separate the parts of an
# address, none of which may reach it as it is.
AWKWARD: Final = TapoKasaCredentials(
    username="first last@home", password="p@ss:w/rd?#%+ é"
)


def test_streams_of_a_device() -> None:
    """Test the path of each stream, two per lens."""
    assert {stream.name: stream.value for stream in TapoKasaStream} == {
        "HD": "stream1",
        "SD": "stream2",
        "SECOND_HD": "stream6",
        "SECOND_SD": "stream7",
    }


@pytest.mark.parametrize("stream", list(TapoKasaStream))
def test_address_of_a_stream(stream: TapoKasaStream) -> None:
    """Test that an address names the account, the host, the port and the path."""
    assert RTSP_PORT == 554
    assert (
        rtsp_url(HOST, ACCOUNT, stream)
        == f"rtsp://viewer:synthetic-secret@192.0.2.10:554/{stream.value}"
    )


def test_account_is_percent_encoded() -> None:
    """Test that no character of the account is read as a separator."""
    url = rtsp_url(HOST, AWKWARD, TapoKasaStream.SD)

    assert url == (
        "rtsp://first%20last%40home:p%40ss%3Aw%2Frd%3F%23%25%2B%20%C3%A9"
        "@192.0.2.10:554/stream2"
    )
    assert ((parsed := URL(url)).user, parsed.password) == (
        AWKWARD.username,
        AWKWARD.password,
    )
    assert (parsed.host, parsed.port, parsed.path) == (HOST, RTSP_PORT, "/stream2")


@pytest.mark.parametrize(
    ("host", "authority"),
    [
        ("camera.example", "camera.example:554"),
        ("2001:db8::10", "[2001:db8::10]:554"),
    ],
)
def test_host_forms(host: str, authority: str) -> None:
    """Test a host given by name and an IPv6 host, written between brackets."""
    assert (
        rtsp_url(host, ACCOUNT, TapoKasaStream.HD)
        == f"rtsp://viewer:synthetic-secret@{authority}/stream1"
    )


def test_nothing_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Test that building an address leaves no trace in the log."""
    with caplog.at_level(logging.DEBUG):
        rtsp_url(HOST, AWKWARD, TapoKasaStream.SD)

    assert not logged(caplog)
