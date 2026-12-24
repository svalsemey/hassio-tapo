"""Tests of the download and the verification of the device dumps.

The archives are built in memory from hand-written members, so that no test
reaches the network: a downloader fake hands them to the script. The tests
cover the members kept and those refused, the size and member limits, the
rules of the two checksums and their order, the extraction into an empty
destination only and the command line, whose report and errors never hold
the content of a dump.
"""

from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import runpy
import sys
import tarfile
from typing import Final, Self
from unittest.mock import patch

from hypothesis import given, strategies as st
import pytest

from . import fetch
from .fetch import ARCHIVE_URL, MAX_ARCHIVE, FetchError

# Commit and top directory of the archives of the tests.
COMMIT: Final = "0123456789abcdef0123456789abcdef01234567"
TOP: Final = "python-kasa-0123456"

# Content of a dump of the archives, which no report may hold.
CANARY: Final = b'{"nickname": "canary-fetch-7Q2W"}'

# Regular files of the standard archive, by path below the dumps.
FILES: Final = {
    "smart/H100(EU)_1.0_1.5.5.json": CANARY,
    "smartcam/C100_4.0_1.3.14.json": b'{"getDeviceInfo": {}}',
    "smart/child/T310(EU)_1.0_1.5.0.json": b"{}",
}

# Checksums the verification tests compare, as hexadecimal SHA-256.
ARCHIVE_SUM: Final = "a" * 64
MANIFEST_SUM: Final = "b" * 64
OTHER_SUM: Final = "c" * 64

# Note the report adds to an archive checksum that is not the pinned one.
UPDATE_NOTE: Final = (
    " (differs from the pinned one, for the same files: update the pin)"
)

# Segment of a path below the dumps, for the property tests.
SEGMENTS: Final = st.text(
    alphabet=st.characters(categories=("L", "N"), include_characters="-_.()"),
    min_size=1,
    max_size=12,
).filter(lambda segment: segment not in {".", ".."})

# Member of an archive to build, with its content.
type Member = tuple[tarfile.TarInfo, bytes]


def _member(name: str, kind: bytes = tarfile.REGTYPE, data: bytes = b"") -> Member:
    """Return a member of an archive to build: a file, a directory or a link."""
    info = tarfile.TarInfo(name)
    info.type = kind
    info.size = len(data) if kind == tarfile.REGTYPE else 0
    info.linkname = "../../etc/passwd" if kind == tarfile.SYMTYPE else ""
    return info, data


def _archive(*members: Member) -> bytes:
    """Return a gzip-compressed archive of members, built in memory."""
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for info, data in members:
            archive.addfile(info, BytesIO(data) if info.isreg() else None)
    return buffer.getvalue()


def _standard() -> tuple[Member, ...]:
    """Return the members of an archive laid out like the one of the pinned commit."""
    return (
        _member(TOP, tarfile.DIRTYPE),
        _member(f"{TOP}/README.md", data=b"readme"),
        _member(f"{TOP}/tests/fixtures", tarfile.DIRTYPE),
        _member(f"{TOP}/tests/fixtures/smart", tarfile.DIRTYPE),
        _member(f"{TOP}/tests/fixturesx/other.json", data=b"{}"),
        _member(f"{TOP}/docs/link", tarfile.SYMTYPE),
        *(
            _member(f"{TOP}/tests/fixtures/{path}", data=data)
            for path, data in FILES.items()
        ),
    )


def _manifest_checksum(files: dict[str, bytes]) -> str:
    """Return the checksum of the manifest of files, written independently."""
    lines = "".join(
        f"{sha256(files[path]).hexdigest()}  {path}\n" for path in sorted(files)
    )
    return sha256(lines.encode()).hexdigest()


def _open(data: bytes) -> tarfile.TarFile:
    """Open an archive built in memory."""
    return tarfile.open(fileobj=BytesIO(data), mode="r:gz")


class Downloads:
    """Downloader fake that hands out one archive and logs what it is asked."""

    def __init__(self, data: bytes) -> None:
        """Take the archive to hand out."""
        self.data = data
        self.asked: list[tuple[str, int]] = []

    def __call__(self, url: str, limit: int) -> bytes:
        """Return the archive, logging the URL and the limit."""
        self.asked.append((url, limit))
        return self.data


class _Response:
    """Response fake of urlopen, which hands out a body."""

    def __init__(self, body: bytes) -> None:
        """Take the body."""
        self.body = body
        self.read_sizes: list[int] = []

    def __enter__(self) -> Self:
        """Return the response itself."""
        return self

    def __exit__(self, *_: object) -> None:
        """Close nothing, since nothing was opened."""

    def read(self, size: int) -> bytes:
        """Return at most a number of bytes of the body."""
        self.read_sizes.append(size)
        return self.body[:size]


def test_manifest_is_the_one_of_sha256sum() -> None:
    """Test that the manifest lists each file in the order of the paths, as sha256sum."""
    assert fetch.manifest(
        {PurePosixPath(path): data for path, data in FILES.items()}
    ) == "".join(
        f"{sha256(FILES[path]).hexdigest()}  {path}\n" for path in sorted(FILES)
    )
    assert not fetch.manifest({})


@given(
    st.dictionaries(
        st.lists(SEGMENTS, min_size=1, max_size=4).map(tuple),
        st.binary(max_size=64),
        max_size=6,
    )
)
def test_manifest_round_trips(found: dict[tuple[str, ...], bytes]) -> None:
    """Test that every file shows once in the manifest, with its own checksum."""
    files = {PurePosixPath(*path): data for path, data in found.items()}
    lines = fetch.manifest(files).splitlines()
    assert [line.split("  ", 1)[1] for line in lines] == sorted(map(str, files))
    assert all(
        digest == sha256(files[PurePosixPath(path)]).hexdigest()
        for digest, path in (line.split("  ", 1) for line in lines)
    )


@pytest.mark.parametrize(
    ("name", "relative"),
    [
        (f"{TOP}/tests/fixtures/smart/a.json", "smart/a.json"),
        (f"{TOP}/tests/fixtures/a.json", "a.json"),
        (f"{TOP}/tests/fixtures", None),
        (f"{TOP}/tests", None),
        (f"{TOP}/README.md", None),
        (f"{TOP}/tests/fixturesx/a.json", None),
        (f"{TOP}/kasa/tests/fixtures/a.json", None),
        ("tests/fixtures/a.json", None),
    ],
)
def test_relative(name: str, relative: str | None) -> None:
    """Test that only the members below the dumps of the top directory are kept."""
    assert fetch._relative(PurePosixPath(name)) == (
        None if relative is None else PurePosixPath(relative)
    )


@given(st.lists(SEGMENTS, min_size=1, max_size=5))
def test_relative_keeps_the_path_below_the_dumps(segments: list[str]) -> None:
    """Test that a member below the dumps keeps its path below them."""
    assert fetch._relative(
        PurePosixPath(TOP, *fetch.FIXTURES.parts, *segments)
    ) == PurePosixPath(*segments)


def test_fixtures_keeps_the_regular_files_below_the_dumps() -> None:
    """Test that directories, links and files outside the dumps are left out."""
    with _open(_archive(*_standard())) as archive:
        found = fetch.fixtures(archive)
    assert sorted(map(str, found.values())) == sorted(FILES)
    assert all(member.isreg() for member in found)


@pytest.mark.parametrize(
    ("member", "message"),
    [
        (_member("/etc/passwd", data=b"x"), "Unsafe archive member /etc/passwd"),
        (
            _member(f"{TOP}/../escape", data=b"x"),
            f"Unsafe archive member {TOP}/../escape",
        ),
        (
            _member(f"{TOP}/tests/fixtures/../../x", data=b"x"),
            f"Unsafe archive member {TOP}/tests/fixtures/../../x",
        ),
        (
            _member(f"{TOP}/tests/fixtures/smart/link.json", tarfile.SYMTYPE),
            "Unexpected archive member smart/link.json",
        ),
        (
            _member(f"{TOP}/tests/fixtures/smart/pipe", tarfile.FIFOTYPE),
            "Unexpected archive member smart/pipe",
        ),
    ],
)
def test_fixtures_refuses_unsafe_members(member: Member, message: str) -> None:
    """Test that a member that could escape the destination is refused."""
    with (
        _open(_archive(*_standard(), member)) as archive,
        pytest.raises(FetchError, match=f"^{re.escape(message)}$"),
    ):
        fetch.fixtures(archive)


def test_fixtures_refuses_a_large_dump() -> None:
    """Test that a dump above the limit of one file is refused, by its path."""
    with (
        patch.object(fetch, "MAX_FILE", len(CANARY) - 1),
        _open(_archive(*_standard())) as archive,
        pytest.raises(
            FetchError,
            match=re.escape(
                f"smart/H100(EU)_1.0_1.5.5.json is larger than {len(CANARY) - 1}"
            ),
        ),
    ):
        fetch.fixtures(archive)


def test_fixtures_reads_an_archive_at_the_limit_of_members() -> None:
    """Test that an archive holding as many members as the limit is read in full."""
    with (
        patch.object(fetch, "MAX_MEMBERS", len(_standard())),
        _open(_archive(*_standard())) as archive,
    ):
        assert sorted(map(str, fetch.fixtures(archive).values())) == sorted(FILES)


def test_fixtures_refuses_more_members_than_the_limit() -> None:
    """Test that an archive holding more members than the limit is refused.

    The members are read one after the other, and the reading stops at the
    first one past the limit: those after it are never read.
    """
    limit = len(_standard()) - 2
    with (
        patch.object(fetch, "MAX_MEMBERS", limit),
        _open(_archive(*_standard())) as archive,
        pytest.raises(
            FetchError, match=f"^The archive holds more than {limit} members$"
        ),
    ):
        fetch.fixtures(archive)
    assert len(archive.members) == limit + 1 < len(_standard())


def test_fixtures_refuses_large_dumps() -> None:
    """Test that dumps above the limit of their sum are refused."""
    with (
        patch.object(fetch, "MAX_TOTAL", sum(map(len, FILES.values())) - 1),
        _open(_archive(*_standard())) as archive,
        pytest.raises(FetchError, match="The fixtures are larger than"),
    ):
        fetch.fixtures(archive)


@pytest.mark.parametrize(
    ("pinned_archive", "pinned_manifest", "note"),
    [
        (ARCHIVE_SUM, MANIFEST_SUM, ""),
        (OTHER_SUM, MANIFEST_SUM, UPDATE_NOTE),
        ("", MANIFEST_SUM, UPDATE_NOTE),
        (ARCHIVE_SUM, "", ""),
    ],
)
def test_verify_accepts(pinned_archive: str, pinned_manifest: str, note: str) -> None:
    """Test that the manifest decides when it is pinned, the archive otherwise."""
    assert fetch.verify(ARCHIVE_SUM, MANIFEST_SUM, pinned_archive, pinned_manifest) == [
        f"- Archive SHA-256: `{ARCHIVE_SUM}`{note}",
        f"- Fixtures manifest SHA-256: `{MANIFEST_SUM}`",
    ]


@pytest.mark.parametrize(
    ("pinned_archive", "pinned_manifest", "message"),
    [
        ("", "", "No checksum to verify the download against"),
        (ARCHIVE_SUM, OTHER_SUM, f"Fixtures manifest SHA-256 {MANIFEST_SUM} is not"),
        (OTHER_SUM, "", f"Archive SHA-256 {ARCHIVE_SUM} is not the pinned one"),
    ],
)
def test_verify_refuses(
    pinned_archive: str, pinned_manifest: str, message: str
) -> None:
    """Test that a checksum that is not the pinned one is refused."""
    with pytest.raises(FetchError, match=message):
        fetch.verify(ARCHIVE_SUM, MANIFEST_SUM, pinned_archive, pinned_manifest)


@pytest.mark.parametrize("pin_archive", [True, False])
def test_fetch_extracts_the_dumps(tmp_path: Path, pin_archive: bool) -> None:
    """Test that the dumps are extracted below the destination and counted."""
    data = _archive(*_standard())
    downloads = Downloads(data)
    destination = tmp_path / "fixtures"
    report = fetch.fetch(
        COMMIT,
        sha256(data).hexdigest() if pin_archive else "",
        _manifest_checksum(FILES),
        destination,
        downloads,
    )
    assert downloads.asked == [(ARCHIVE_URL.format(commit=COMMIT), MAX_ARCHIVE)]
    assert sorted(
        str(path.relative_to(destination))
        for path in destination.rglob("*")
        if path.is_file()
    ) == sorted(FILES)
    assert all(
        (destination / path).read_bytes() == data for path, data in FILES.items()
    )
    assert report == [
        f"### python-kasa fixtures at `{COMMIT}`",
        f"- Archive SHA-256: `{sha256(data).hexdigest()}`"
        f"{'' if pin_archive else UPDATE_NOTE}",
        f"- Fixtures manifest SHA-256: `{_manifest_checksum(FILES)}`",
        f"- Fixture files: {len(FILES)}",
    ]


def test_fetch_into_an_empty_directory(tmp_path: Path) -> None:
    """Test that a destination that exists but holds nothing is accepted."""
    fetch.fetch(
        COMMIT,
        "",
        _manifest_checksum(FILES),
        tmp_path,
        Downloads(_archive(*_standard())),
    )
    assert (tmp_path / "smart" / "H100(EU)_1.0_1.5.5.json").read_bytes() == CANARY


@pytest.mark.parametrize("pinned_archive", ["", OTHER_SUM])
def test_fetch_checks_the_archive_before_opening_it(
    tmp_path: Path, pinned_archive: str
) -> None:
    """Test that an archive whose checksum decides is refused unopened when it differs.

    Without a pinned manifest, the archive checksum decides; with none at
    all, the download cannot be verified.
    """
    data = b"not an archive"
    with (
        patch.object(fetch.tarfile, "open") as opened,
        pytest.raises(
            FetchError,
            match=f"^Archive SHA-256 {sha256(data).hexdigest()} is not the pinned one$"
            if pinned_archive
            else "^No checksum to verify the download against$",
        ),
    ):
        fetch.fetch(COMMIT, pinned_archive, "", tmp_path / "out", Downloads(data))
    opened.assert_not_called()


def test_fetch_writes_nothing_on_a_mismatch(tmp_path: Path) -> None:
    """Test that nothing is written before the checksums are verified."""
    destination = tmp_path / "fixtures"
    with pytest.raises(FetchError, match="is not the pinned one"):
        fetch.fetch(
            COMMIT, "", OTHER_SUM, destination, Downloads(_archive(*_standard()))
        )
    assert not destination.exists()


@pytest.mark.parametrize(
    ("commit", "pinned_archive", "pinned_manifest", "message"),
    [
        (COMMIT, "g" * 64, "", "The pinned archive checksum is no SHA-256"),
        (COMMIT, "a" * 63, "", "The pinned archive checksum is no SHA-256"),
        (COMMIT, "", "A" * 64, "The pinned manifest checksum is no SHA-256"),
        (COMMIT, "", "a" * 65, "The pinned manifest checksum is no SHA-256"),
        ("../main", ARCHIVE_SUM, "", "The commit is no commit identifier"),
        ("", ARCHIVE_SUM, "", "The commit is no commit identifier"),
    ],
)
def test_fetch_refuses_bad_arguments(
    tmp_path: Path,
    commit: str,
    pinned_archive: str,
    pinned_manifest: str,
    message: str,
) -> None:
    """Test that bad pins and commits are refused before any download."""
    downloads = Downloads(b"")
    with pytest.raises(FetchError, match=message):
        fetch.fetch(commit, pinned_archive, pinned_manifest, tmp_path, downloads)
    assert not downloads.asked


def test_fetch_refuses_a_destination_with_files(tmp_path: Path) -> None:
    """Test that a destination that already holds files is refused."""
    (tmp_path / "left.json").write_text("{}")
    downloads = Downloads(b"")
    with pytest.raises(FetchError, match="The destination already holds files"):
        fetch.fetch(COMMIT, ARCHIVE_SUM, "", tmp_path, downloads)
    assert not downloads.asked


def test_download_reads_at_most_the_limit() -> None:
    """Test that a body within the limit is returned and a longer one refused."""
    response = _Response(b"12345")
    with patch.object(fetch, "urlopen", return_value=response) as opened:
        assert fetch.download("https://example.invalid/a", 5) == b"12345"
        with pytest.raises(FetchError, match="The archive is larger than 4 bytes"):
            fetch.download("https://example.invalid/a", 4)
    assert opened.call_args.kwargs == {"timeout": fetch.TIMEOUT}
    assert response.read_sizes == [6, 5]


def test_main_reports_the_dumps(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that the command line writes the report and takes pins in any case."""
    data = _archive(*_standard())
    status = fetch.main(
        [
            COMMIT,
            sha256(data).hexdigest().upper(),
            _manifest_checksum(FILES).upper(),
            str(tmp_path / "out"),
        ],
        Downloads(data),
    )
    out, err = capsys.readouterr()
    assert status == 0
    assert not err
    assert out.splitlines()[0] == f"### python-kasa fixtures at `{COMMIT}`"
    assert out.splitlines()[-1] == f"- Fixture files: {len(FILES)}"
    assert CANARY.decode() not in out


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (b"not an archive", "ReadError"),
        (_archive(*_standard(), _member("/abs", data=CANARY)), "FetchError"),
    ],
    # The gzip header of an archive holds the time it was built at, so the
    # test ids are named rather than derived from the bytes: every
    # pytest-xdist worker then collects the same ids.
    ids=["unreadable", "absolute_member"],
)
def test_main_reports_a_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], data: bytes, error: str
) -> None:
    """Test that a failure ends the command line with its class on the standard error.

    The manifest is pinned, so that the archive is opened and read.
    """
    status = fetch.main(
        [COMMIT, "", MANIFEST_SUM, str(tmp_path / "out")], Downloads(data)
    )
    out, err = capsys.readouterr()
    assert status == 1
    assert not out
    assert err.startswith(f"Fetch failed: {error}: ")
    assert CANARY.decode() not in err


def test_main_reports_a_network_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that a download that fails ends the command line with its class."""

    def unreachable(url: str, limit: int) -> bytes:
        """Fail as a network without route does."""
        raise OSError("Network is unreachable")

    assert (
        fetch.main([COMMIT, ARCHIVE_SUM, "", str(tmp_path / "out")], unreachable) == 1
    )
    assert capsys.readouterr().err == "Fetch failed: OSError: Network is unreachable\n"


@pytest.mark.parametrize(
    "arguments",
    [[], [COMMIT, ARCHIVE_SUM, ""], [COMMIT, ARCHIVE_SUM, "", "x", "y"]],
)
def test_main_usage(capsys: pytest.CaptureFixture[str], arguments: list[str]) -> None:
    """Test that a wrong number of arguments prints the usage."""
    downloads = Downloads(b"")
    assert fetch.main(arguments, downloads) == 1
    assert capsys.readouterr().err == (
        "Usage: fetch.py COMMIT TARBALL_SHA256 MANIFEST_SHA256 DESTINATION\n"
    )
    assert not downloads.asked


def test_script_runs_on_its_own(capsys: pytest.CaptureFixture[str]) -> None:
    """Test that the module runs as a script and exits with the status of main."""
    with (
        patch.object(sys, "argv", ["fetch.py"]),
        pytest.raises(SystemExit) as exited,
    ):
        runpy.run_path(fetch.__file__, run_name="__main__")
    assert exited.value.code == 1
    assert capsys.readouterr().err.startswith("Usage: fetch.py ")
