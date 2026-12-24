"""Tests for the boundaries of the Tapo / Kasa client package."""

import ast
import importlib
from itertools import pairwise
from pathlib import Path
import subprocess
import sys
from typing import Final
from unittest.mock import MagicMock

from aiohttp import ClientSession
from custom_components.tapo_kasa import client
from custom_components.tapo_kasa.client import (
    TapoKasaAesTransport,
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

# Widest line of a module docstring of the integration, the width every
# module wraps its paragraphs at.
DOCSTRING_WIDTH: Final = 79

# Narrowest width a paragraph of a module docstring is filled to, the one
# PEP 8 sets for flowing text: a line that ends while the next word of its
# paragraph would still fit within it was broken early.
PARAGRAPH_WIDTH: Final = 72

# Widest line of a module of the integration, the line length the formatter
# of Home Assistant wraps code at.
LINE_LENGTH: Final = 88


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


def _module_docstrings() -> list[tuple[str, list[str]]]:
    """Return the lines of the docstring of every module of the integration."""
    package = Path(client.__file__).parents[1]
    return [
        (
            str(source.relative_to(package)),
            (
                ast.get_docstring(
                    ast.parse(source.read_text(encoding="utf-8")), clean=False
                )
                or ""
            ).splitlines(),
        )
        for source in sorted(package.rglob("*.py"))
    ]


def test_module_docstrings_wrap_alike() -> None:
    """Test that every module docstring of the integration wraps at the same width.

    The formatter leaves docstrings as they are and the linter checks no
    line length, so a paragraph wrapped wider than the others would go
    unnoticed.
    """
    assert [
        f"{name}:{number}"
        for name, lines in _module_docstrings()
        for number, line in enumerate(lines, 1)
        if len(line) > DOCSTRING_WIDTH
    ] == []


def test_module_docstrings_fill_their_lines() -> None:
    """Test that no paragraph of a module docstring breaks a line early.

    Every line of a paragraph but its last ends where the next word of the
    paragraph would not fit within the narrowest width, so that a sentence
    added or removed without wrapping its paragraph again leaves no ragged
    line. An item of a list starts a line of its own.
    """
    assert [
        f"{name}:{number}"
        for name, lines in _module_docstrings()
        for number, (line, following) in enumerate(pairwise(lines), 1)
        if line.strip()
        and (words := following.split())
        and words[0] != "-"
        and len(line) + len(words[0]) < PARAGRAPH_WIDTH
    ] == []


def test_lines_fit_the_line_length() -> None:
    """Test that no line of the integration is wider than the formatted code.

    The formatter leaves docstrings and comments as they are, and the linter
    of Home Assistant checks no line length, so a docstring summary or a
    comment wider than the code around it would go unnoticed.
    """
    package = Path(client.__file__).parents[1]

    assert [
        f"{source.relative_to(package)}:{number}"
        for source in sorted(package.rglob("*.py"))
        for number, line in enumerate(
            source.read_text(encoding="utf-8").splitlines(), 1
        )
        if len(line) > LINE_LENGTH
    ] == []


def _code(function: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Return what a function does: its parameters and its body without docstring."""
    body = function.body[ast.get_docstring(function) is not None :]
    return ast.dump(function.args) + "".join(map(ast.dump, body))


def test_helpers_are_defined_once() -> None:
    """Test that no two modules of the client define a function of the same code.

    Names and docstrings aside, a helper that several modules need is
    defined in one of them and imported by the others, so that a change to
    it reaches every caller.
    """
    definitions: dict[str, list[str]] = {}
    for source in sorted(Path(client.__file__).parent.rglob("*.py")):
        for node in ast.parse(source.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                definitions.setdefault(_code(node), []).append(
                    f"{source.name}:{node.name}"
                )

    assert [names for names in definitions.values() if len(names) > 1] == []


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
        (TapoKasaEncryption.AES, TapoKasaAesTransport),
    ],
)
async def test_every_scheme_has_its_transport(
    encryption: TapoKasaEncryption, transport: type
) -> None:
    """Test that importing the package alone registers the four transports."""
    assert len(TapoKasaEncryption) == 4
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
