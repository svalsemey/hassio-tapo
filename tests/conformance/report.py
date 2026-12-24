"""Report of a conformance replay: the job summary and the issue of nightly failures.

Usage:
    python -I report.py summary JUNIT_XML
    python -I report.py failures JUNIT_XML
    python -I report.py issue failure|success

summary writes the Markdown summary of a replay to the standard output: one
row per dump with its family, the outcome it had to reach and the one it
reached, the checks it failed and the counts of its devices, entities and
unknown members, then the components and members the ledger does not know,
with the number of dumps that hold each. failures writes the rows of the
dumps that did not pass only, which the job hands to the report job.

issue reads such a table from the standard input and maintains the one issue
of the nightly failures through the GitHub command line: after a failure it
comments the table on the open issue, or opens it; after a success it closes
the open issue.

Everything here comes from the properties the replay test records, which
replay.py builds from outcome classes, names and counts only: no content of
a dump reaches the summary or the issue. The script reads the test report
with defusedxml, which the test requirements install.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from enum import StrEnum
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Final, NamedTuple

from defusedxml.ElementTree import parse

# Title and label of the issue of the nightly failures.
ISSUE_TITLE: Final = "Nightly conformance replay"
LABEL: Final = "conformance"
LABEL_COLOR: Final = "d93f0b"
LABEL_DESCRIPTION: Final = "Failure of the nightly replay of the python-kasa fixtures"


class Result(StrEnum):
    """Result of the replay job a report job acts on."""

    FAILURE = "failure"
    SUCCESS = "success"


# Columns of the summary, and of the table of the failures.
COLUMNS: Final = (
    "Dump",
    "Family",
    "Expected",
    "Outcome",
    "Failed checks",
    "Unknown components",
    "Unknown members",
    "Devices",
    "Entities",
)
FAILURE_COLUMNS: Final = ("Dump", "Family", "Expected", "Outcome", "Failed checks")

# Outcome of a test that recorded no outcome, such as one that failed in its
# setup.
NO_OUTCOME: Final = "no outcome"

# Separator of the items of a property that holds several of them.
ITEM_SEPARATOR: Final = " "
FAILURE_SEPARATOR: Final = "; "

# Runs a command with an optional standard input; returns its standard output.
type Runner = Callable[[Sequence[str], str | None], str]


class Row(NamedTuple):
    """Replay of one dump, as the test report tells it."""

    name: str
    family: str
    expected: str
    outcome: str
    failures: tuple[str, ...]
    components: tuple[str, ...]
    members: tuple[str, ...]
    devices: str
    entities: str
    passed: bool


def _name(test: str) -> str:
    """Return the name of the replay a test ran, from the name of the test."""
    start, end = test.find("["), test.rfind("]")
    return test[start + 1 : end] if 0 <= start < end else test


def _items(value: str, separator: str) -> tuple[str, ...]:
    """Return the items of a property that holds several of them."""
    return tuple(item for item in value.split(separator) if item)


def rows(path: Path) -> list[Row]:
    """Return the replays a JUnit test report holds, in the order of their names."""
    found: list[Row] = []
    for case in parse(path).iter("testcase"):
        if case.find("skipped") is not None:
            continue
        properties = {
            item.get("name", ""): item.get("value", "")
            for item in case.iter("property")
        }
        found.append(
            Row(
                name=_name(case.get("name", "")),
                family=properties.get("family", ""),
                expected=properties.get("expected", ""),
                outcome=properties.get("outcome", NO_OUTCOME),
                failures=_items(properties.get("failures", ""), FAILURE_SEPARATOR),
                components=_items(
                    properties.get("unknown_components", ""), ITEM_SEPARATOR
                ),
                members=_items(properties.get("unknown_members", ""), ITEM_SEPARATOR),
                devices=properties.get("devices", ""),
                entities=properties.get("entities", ""),
                passed=case.find("failure") is None and case.find("error") is None,
            )
        )
    return sorted(found)


def _cell(value: Any) -> str:
    """Return a value as the cell of a Markdown table."""
    return str(value).replace("|", "\\|").replace("\n", " ") or " "


def table(columns: Sequence[str], lines: Iterable[Sequence[Any]]) -> list[str]:
    """Return the lines of a Markdown table."""
    return [
        f"| {' | '.join(columns)} |",
        f"|{'---|' * len(columns)}",
        *(f"| {' | '.join(map(_cell, line))} |" for line in lines),
    ]


def _counts(found: Iterable[Iterable[str]]) -> list[tuple[str, int]]:
    """Return how many replays hold each name, the most frequent first."""
    counts = Counter(name for names in found for name in set(names))
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


def summary(found: Sequence[Row]) -> list[str]:
    """Return the Markdown summary of a replay."""
    return [
        "## Conformance replay of the python-kasa fixtures",
        "",
        f"{sum(row.passed for row in found)} of {len(found)} replays reached "
        "their expected outcome.",
        "",
        *table(
            COLUMNS,
            (
                (
                    row.name,
                    row.family,
                    row.expected,
                    row.outcome,
                    FAILURE_SEPARATOR.join(row.failures),
                    ITEM_SEPARATOR.join(row.components),
                    len(row.members),
                    row.devices,
                    row.entities,
                )
                for row in sorted(found, key=lambda row: (row.passed, row.name))
            ),
        ),
        "",
        "### Components the ledger does not know",
        "",
        *table(("Component", "Replays"), _counts(row.components for row in found)),
        "",
        "### Members the ledger does not know",
        "",
        *table(("Member", "Replays"), _counts(row.members for row in found)),
    ]


def failures(found: Sequence[Row]) -> list[str]:
    """Return the Markdown table of the replays that did not pass, empty without one."""
    failed = [row for row in found if not row.passed]
    return (
        table(
            FAILURE_COLUMNS,
            (
                (
                    row.name,
                    row.family,
                    row.expected,
                    row.outcome,
                    FAILURE_SEPARATOR.join(row.failures),
                )
                for row in failed
            ),
        )
        if failed
        else []
    )


def run(command: Sequence[str], data: str | None) -> str:
    """Run a command with an optional standard input; return its standard output."""
    return subprocess.run(
        command, input=data, capture_output=True, text=True, check=True
    ).stdout


def _run_link() -> str:
    """Return the Markdown link to the workflow run, empty outside a workflow."""
    server = os.environ.get("GITHUB_SERVER_URL")
    repository = os.environ.get("GITHUB_REPOSITORY")
    run_id = os.environ.get("GITHUB_RUN_ID")
    return (
        f"[Workflow run]({server}/{repository}/actions/runs/{run_id})"
        if server and repository and run_id
        else ""
    )


def issue(result: Result, body: str, runner: Runner = run) -> str:
    """Maintain the issue of the nightly failures after a replay; return what was done."""
    number = runner(
        (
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
        ),
        None,
    ).strip()
    if result is Result.SUCCESS:
        if not number:
            return "No open issue to close"
        runner(
            (
                "gh",
                "issue",
                "close",
                number,
                "--comment",
                "The nightly replay reaches every expected outcome again.",
            ),
            None,
        )
        return f"Closed issue {number}"
    text = "\n".join(
        ("The nightly replay failed.", *filter(None, (_run_link(),)), "", body)
    )
    if number:
        runner(("gh", "issue", "comment", number, "--body-file", "-"), text)
        return f"Commented on issue {number}"
    runner(
        (
            "gh",
            "label",
            "create",
            LABEL,
            "--color",
            LABEL_COLOR,
            "--description",
            LABEL_DESCRIPTION,
            "--force",
        ),
        None,
    )
    runner(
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
        text,
    )
    return "Opened the issue"


def main(arguments: Sequence[str], runner: Runner = run) -> int:
    """Run the script with its arguments; return its exit status."""
    match arguments:
        case ["summary" | "failures" as command, report]:
            if not (path := Path(report)).is_file():
                sys.stdout.write("The replay did not run: no test report.\n")
                return 0
            build = summary if command == "summary" else failures
            sys.stdout.write("".join(f"{line}\n" for line in build(rows(path))))
            return 0
        case ["issue", result] if result in Result:
            sys.stdout.write(f"{issue(Result(result), sys.stdin.read(), runner)}\n")
            return 0
    sys.stderr.write(
        "Usage: report.py summary|failures JUNIT_XML, or report.py issue "
        "failure|success\n"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
