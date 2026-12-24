"""Tests of the report of a conformance replay.

The test reports are written by hand in the JUnit format pytest writes, with
the properties the replay test records. They cover the rows read from a
report, the Markdown summary and table of failures, and the issue of the
nightly failures, maintained through a runner fake of the GitHub command line
that logs each command and its standard input.
"""

from collections.abc import Sequence
from io import StringIO
from pathlib import Path
import runpy
import subprocess
import sys
from typing import Final
from unittest.mock import patch

import pytest

from . import report
from .report import ISSUE_TITLE, LABEL, NO_OUTCOME, Result, Row

# Test names the replay test gives, with the name of the replay in brackets.
PASSED: Final = "test_replay[smart/H100(EU)_1.0_1.5.5]"
FAILED: Final = "test_replay[smartcam/C100_4.0_1.3.14]"
BROKEN: Final = "test_replay[smart/child/T310(EU)_1.0_1.5.0 behind hub_h100]"

# Variables of a workflow run that name it.
RUN_ENVIRONMENT: Final = {
    "GITHUB_SERVER_URL": "https://github.com",
    "GITHUB_REPOSITORY": "owner/repository",
    "GITHUB_RUN_ID": "42",
}

# Command that lists the open issue of the nightly failures.
LIST: Final = (
    "gh",
    "issue",
    "list",
    "--label",
    LABEL,
    "--state",
    "open",
    "--json",
    "number",
    "--jq",
    ".[0].number // empty",
)


@pytest.fixture(autouse=True)
def outside_a_workflow_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run every test outside a workflow run, whatever runs the suite.

    A workflow run of the continuous integration sets the variables that name
    it; the tests that need them set them again.
    """
    for name in RUN_ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)


def _case(name: str, properties: dict[str, str], outcome: str = "") -> str:
    """Return a test case of a JUnit report, with its properties."""
    items = "".join(
        f'<property name="{key}" value="{value}" />'
        for key, value in properties.items()
    )
    return (
        f'<testcase classname="tests.conformance.test_replay" name="{name}" time="0.1">'
        f"<properties>{items}</properties>{outcome}</testcase>"
    )


def _write(path: Path, *cases: str) -> Path:
    """Write a JUnit report of test cases and return its path."""
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest">'
        f"{''.join(cases)}</testsuite></testsuites>",
        encoding="utf-8",
    )
    return path


def _properties(**overrides: str) -> dict[str, str]:
    """Return the properties of a replay, with some of them replaced."""
    return {
        "expected": "supported",
        "family": "SMART.TAPOHUB",
        "outcome": "set up",
        "failures": "",
        "unknown_components": "",
        "unknown_members": "",
        "devices": "3",
        "entities": "44",
    } | overrides


@pytest.fixture(name="junit")
def junit_fixture(tmp_path: Path) -> Path:
    """Return a JUnit report of a passed, a failed, a broken and a skipped replay."""
    return _write(
        tmp_path / "report.xml",
        _case(
            PASSED,
            _properties(
                unknown_components="timeFormat snapshot",
                unknown_members="get_a/b get_a/c",
            ),
        ),
        _case(
            FAILED,
            _properties(
                family="SMART.IPCAMERA",
                outcome="not set up",
                failures="setup (plain): SETUP_RETRY; error logged: a ERROR",
                unknown_components="snapshot",
                unknown_members="get_a/b",
                devices="0",
                entities="0",
            ),
            '<failure message="failed">replay</failure>',
        ),
        _case(BROKEN, {}, '<error message="error">setup</error>'),
        _case("test_replay[iot/HS100(US)_1.0_1.2.5]", {}, '<skipped message="skip" />'),
    )


class Runner:
    """Runner fake of the GitHub command line, with the open issue it lists."""

    def __init__(self, number: str = "") -> None:
        """Take the number of the open issue, empty without one."""
        self.number = number
        self.commands: list[tuple[tuple[str, ...], str | None]] = []

    def __call__(self, command: Sequence[str], data: str | None) -> str:
        """Log a command and return what the command line would print."""
        self.commands.append((tuple(command), data))
        return f"{self.number}\n" if tuple(command) == LIST else ""


def test_rows(junit: Path) -> None:
    """Test that every replay that ran is read, in the order of the names."""
    assert report.rows(junit) == [
        Row(
            name="smart/H100(EU)_1.0_1.5.5",
            family="SMART.TAPOHUB",
            expected="supported",
            outcome="set up",
            failures=(),
            components=("timeFormat", "snapshot"),
            members=("get_a/b", "get_a/c"),
            devices="3",
            entities="44",
            passed=True,
        ),
        Row(
            name="smart/child/T310(EU)_1.0_1.5.0 behind hub_h100",
            family="",
            expected="",
            outcome=NO_OUTCOME,
            failures=(),
            components=(),
            members=(),
            devices="",
            entities="",
            passed=False,
        ),
        Row(
            name="smartcam/C100_4.0_1.3.14",
            family="SMART.IPCAMERA",
            expected="supported",
            outcome="not set up",
            failures=("setup (plain): SETUP_RETRY", "error logged: a ERROR"),
            components=("snapshot",),
            members=("get_a/b",),
            devices="0",
            entities="0",
            passed=False,
        ),
    ]


@pytest.mark.parametrize(
    ("test", "name"),
    [
        ("test_replay[smart/a]", "smart/a"),
        ("test_replay[a[b]]", "a[b]"),
        ("test_replay", "test_replay"),
        ("test_replay]x[", "test_replay]x["),
    ],
)
def test_name(test: str, name: str) -> None:
    """Test that the name of a replay is the parameter of its test."""
    assert report._name(test) == name


def test_table_escapes_cells() -> None:
    """Test that a cell never breaks the table it is in."""
    assert report.table(("A", "B"), [("a|b", ""), ("x\ny", 3)]) == [
        "| A | B |",
        "|---|---|",
        "| a\\|b |   |",
        "| x y | 3 |",
    ]


def test_summary(junit: Path) -> None:
    """Test that the summary puts the failed replays first, then the unknown names."""
    assert report.summary(report.rows(junit)) == [
        "## Conformance replay of the python-kasa fixtures",
        "",
        "1 of 3 replays reached their expected outcome.",
        "",
        "| Dump | Family | Expected | Outcome | Failed checks | Unknown components "
        "| Unknown members | Devices | Entities |",
        "|---|---|---|---|---|---|---|---|---|",
        f"| smart/child/T310(EU)_1.0_1.5.0 behind hub_h100 |   |   | {NO_OUTCOME} "
        "|   |   | 0 |   |   |",
        "| smartcam/C100_4.0_1.3.14 | SMART.IPCAMERA | supported | not set up "
        "| setup (plain): SETUP_RETRY; error logged: a ERROR | snapshot | 1 | 0 | 0 |",
        "| smart/H100(EU)_1.0_1.5.5 | SMART.TAPOHUB | supported | set up "
        "|   | timeFormat snapshot | 2 | 3 | 44 |",
        "",
        "### Components the ledger does not know",
        "",
        "| Component | Replays |",
        "|---|---|",
        "| snapshot | 2 |",
        "| timeFormat | 1 |",
        "",
        "### Members the ledger does not know",
        "",
        "| Member | Replays |",
        "|---|---|",
        "| get_a/b | 2 |",
        "| get_a/c | 1 |",
    ]


def test_failures(junit: Path, tmp_path: Path) -> None:
    """Test that the table of failures holds the failed replays only."""
    assert report.failures(report.rows(junit)) == [
        "| Dump | Family | Expected | Outcome | Failed checks |",
        "|---|---|---|---|---|",
        f"| smart/child/T310(EU)_1.0_1.5.0 behind hub_h100 |   |   | {NO_OUTCOME} |   |",
        "| smartcam/C100_4.0_1.3.14 | SMART.IPCAMERA | supported | not set up "
        "| setup (plain): SETUP_RETRY; error logged: a ERROR |",
    ]
    assert (
        report.failures(
            report.rows(_write(tmp_path / "passed.xml", _case(PASSED, _properties())))
        )
        == []
    )


def test_issue_closed_after_a_success() -> None:
    """Test that a success closes the open issue."""
    runner = Runner("12")
    assert report.issue(Result.SUCCESS, "", runner) == "Closed issue 12"
    assert runner.commands == [
        (LIST, None),
        (
            (
                "gh",
                "issue",
                "close",
                "12",
                "--comment",
                "The nightly replay reaches every expected outcome again.",
            ),
            None,
        ),
    ]


def test_issue_left_alone_after_a_success() -> None:
    """Test that a success without an open issue does nothing more."""
    runner = Runner()
    assert report.issue(Result.SUCCESS, "", runner) == "No open issue to close"
    assert runner.commands == [(LIST, None)]


def test_issue_commented_after_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that a failure comments the table on the open issue, with the run."""
    for name, value in RUN_ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    runner = Runner("12")
    assert report.issue(Result.FAILURE, "| table |", runner) == "Commented on issue 12"
    assert runner.commands == [
        (LIST, None),
        (
            ("gh", "issue", "comment", "12", "--body-file", "-"),
            "The nightly replay failed.\n"
            "[Workflow run](https://github.com/owner/repository/actions/runs/42)\n"
            "\n| table |",
        ),
    ]


@pytest.mark.parametrize(
    "missing", ["GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"]
)
def test_issue_opened_after_a_failure(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    """Test that a failure without an open issue opens it, with its label."""
    for name, value in RUN_ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(missing)
    runner = Runner()
    assert report.issue(Result.FAILURE, "| table |", runner) == "Opened the issue"
    assert runner.commands == [
        (LIST, None),
        (
            (
                "gh",
                "label",
                "create",
                LABEL,
                "--color",
                report.LABEL_COLOR,
                "--description",
                report.LABEL_DESCRIPTION,
                "--force",
            ),
            None,
        ),
        (
            (
                "gh",
                "issue",
                "create",
                "--title",
                ISSUE_TITLE,
                "--label",
                LABEL,
                "--body-file",
                "-",
            ),
            "The nightly replay failed.\n\n| table |",
        ),
    ]


def test_run() -> None:
    """Test that a command gets its standard input and returns its standard output."""
    assert (
        report.run(
            (
                sys.executable,
                "-I",
                "-c",
                "import sys; sys.stdout.write(sys.stdin.read()[::-1])",
            ),
            "abc",
        )
        == "cba"
    )
    with pytest.raises(subprocess.CalledProcessError):
        report.run((sys.executable, "-I", "-c", "raise SystemExit(3)"), None)


@pytest.mark.parametrize("command", ["summary", "failures"])
def test_main_writes_a_table(
    junit: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    """Test that the command line writes the summary or the table of failures."""
    assert report.main([command, str(junit)]) == 0
    build = report.summary if command == "summary" else report.failures
    assert capsys.readouterr().out == "".join(
        f"{line}\n" for line in build(report.rows(junit))
    )


def test_main_without_a_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that a replay that did not run is told, without failing the step."""
    assert report.main(["summary", str(tmp_path / "missing.xml")]) == 0
    assert capsys.readouterr().out == "The replay did not run: no test report.\n"


@pytest.mark.parametrize("result", list(Result))
def test_main_maintains_the_issue(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], result: Result
) -> None:
    """Test that the command line hands the table of its standard input to the issue."""
    monkeypatch.setattr(sys, "stdin", StringIO("| table |"))
    runner = Runner("7")
    assert report.main(["issue", result.value], runner) == 0
    assert capsys.readouterr().out == (
        "Closed issue 7\n" if result is Result.SUCCESS else "Commented on issue 7\n"
    )
    assert runner.commands[-1][1] in (None, "The nightly replay failed.\n\n| table |")


@pytest.mark.parametrize(
    "arguments",
    [[], ["summary"], ["issue"], ["issue", "cancelled"], ["other", "x"]],
)
def test_main_usage(capsys: pytest.CaptureFixture[str], arguments: list[str]) -> None:
    """Test that unknown arguments print the usage."""
    runner = Runner()
    assert report.main(arguments, runner) == 1
    assert capsys.readouterr().err.startswith("Usage: report.py ")
    assert not runner.commands


def test_script_runs_on_its_own(
    junit: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that the module runs as a script and exits with the status of main."""
    with (
        patch.object(sys, "argv", ["report.py", "failures", str(junit)]),
        pytest.raises(SystemExit) as exited,
    ):
        runpy.run_path(report.__file__, run_name="__main__")
    assert exited.value.code == 0
    assert capsys.readouterr().out.startswith("| Dump | Family |")
