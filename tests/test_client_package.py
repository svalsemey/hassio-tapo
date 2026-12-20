"""Tests for the boundaries of the Tapo / Kasa client package."""

import ast
import importlib
from pathlib import Path
import subprocess
import sys
from typing import Final
from unittest.mock import MagicMock

from aiohttp import ClientSession
from custom_components.tapo_kasa import client
from custom_components.tapo_kasa.client import (
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
    TapoKasaKlapTransport,
    TapoKasaPassthroughTransport,
    TapoKasaTpapTransport,
    create_transport,
)
import pytest

# Script that imports the package, forgets every module the import loaded and
# imports it again, the way a coverage tool looks for the file of a module
# before the tests import it for good.
IMPORT_TWICE: Final = """
import sys
loaded = set(sys.modules)
import custom_components.tapo_kasa.client
for name in set(sys.modules) - loaded:
    del sys.modules[name]
import custom_components.tapo_kasa.client
"""


def _imported_modules(node: ast.AST) -> list[str]:
    """Return the modules an import statement names, dots of relative ones kept."""
    match node:
        case ast.Import(names=names):
            return [alias.name for alias in names]
        case ast.ImportFrom(module=module, level=level):
            return ["." * level + (module or "")]
    return []


def test_client_is_independent_of_home_assistant() -> None:
    """Test that no module of the client imports Home Assistant.

    Imports that leave the package count as well, since the rest of the
    integration depends on Home Assistant.
    """
    sources = sorted(Path(client.__file__).parent.rglob("*.py"))

    assert {source.name for source in sources} >= {"__init__.py", "http.py"}
    assert not [
        f"{source.name}:{module}"
        for source in sources
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
        for module in _imported_modules(node)
        if module.startswith("..")
        or module.split(".")[0] in {"homeassistant", "custom_components"}
    ]


def test_exports() -> None:
    """Test that every exported name exists and that the list is kept sorted."""
    assert sorted(client.__all__) == sorted(set(client.__all__))
    assert client.__all__ == [
        *sorted(name for name in client.__all__ if name.isupper()),
        *sorted(
            name for name in client.__all__ if name[0].isupper() and not name.isupper()
        ),
        *sorted(name for name in client.__all__ if name[0].islower()),
    ]
    assert all(hasattr(client, name) for name in client.__all__)


@pytest.mark.parametrize(
    ("module", "names"),
    [
        ("media", ["TapoKasaMediaSession"]),
        (
            "mpegts",
            [
                "TALK_SAMPLE_RATE",
                "TapoKasaAudioChunk",
                "TapoKasaAudioCodec",
                "TapoKasaAudioExtractor",
            ],
        ),
        (
            "onvif",
            [
                "ONVIF_TOPICS",
                "PULL_TIMEOUT",
                "SUBSCRIPTION_LIFETIME",
                "TapoKasaOnvifClient",
                "TapoKasaOnvifDetection",
                "TapoKasaOnvifEvent",
                "TapoKasaOnvifSubscriptionError",
            ],
        ),
        ("recordings", ["TapoKasaRecording", "TapoKasaRecordings"]),
        ("ring", ["RING_PORT", "TapoKasaRingCallback", "TapoKasaRingListener"]),
        ("stream", ["RTSP_PORT", "TapoKasaStream", "rtsp_url"]),
    ],
)
def test_channel_exports(module: str, names: list[str]) -> None:
    """Test that the channels beside the control one are exported from the root.

    The root names are the objects of their modules, not copies.
    """
    source = importlib.import_module(f"{client.__name__}.{module}")
    assert set(names) <= set(client.__all__)
    assert all(getattr(client, name) is getattr(source, name) for name in names)


@pytest.mark.parametrize(
    ("encryption", "transport"),
    [
        (TapoKasaEncryption.PASSTHROUGH, TapoKasaPassthroughTransport),
        (TapoKasaEncryption.TPAP, TapoKasaTpapTransport),
        (TapoKasaEncryption.KLAP, TapoKasaKlapTransport),
    ],
)
async def test_every_scheme_has_its_transport(
    encryption: TapoKasaEncryption, transport: type
) -> None:
    """Test that importing the package alone registers the three transports."""
    assert len(TapoKasaEncryption) == 3
    assert (
        type(
            create_transport(
                MagicMock(spec=ClientSession),
                TapoKasaConnection(
                    host="192.0.2.10",
                    port=443,
                    encryption=encryption,
                    dialect=TapoKasaDialect.CAMERA,
                    https=True,
                ),
                TapoKasaCredentials(username="admin", password="synthetic-password"),
            )
        )
        is transport
    )


def test_package_can_be_imported_twice() -> None:
    """Test that importing the package runs nothing that only works once.

    A module that calls the cryptography backend while it is imported fails
    when it is imported again after its modules were forgotten, because the
    backend keeps the classes of the first import.
    """
    done = subprocess.run(
        [sys.executable, "-c", IMPORT_TWICE],
        cwd=Path(client.__file__).parents[3],
        capture_output=True,
        check=False,
        text=True,
        timeout=60,
    )

    assert (done.returncode, done.stderr) == (0, "")
