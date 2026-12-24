"""Download and verify the device dumps of python-kasa at a pinned commit.

Usage: python -I fetch.py COMMIT TARBALL_SHA256 MANIFEST_SHA256 DESTINATION

The archive of the commit is downloaded from GitHub into memory, and only
the regular files under tests/fixtures of its top directory are kept. Their
content manifest is one line per file, the SHA-256 of the file, two spaces
and its path relative to tests/fixtures, in the order of the paths: the
format of sha256sum. When a manifest checksum is given it decides, since
GitHub may build the archive of a commit again with other bytes for the same
files, and a new archive checksum is then reported for the pin to be updated;
without one, the archive checksum decides, and is checked before the archive
is opened, so that an archive that is not the pinned one is never read. The
archive is read member by member, up to a number of members far above that
of the pinned commit. Nothing is written before the check passes, and the
files are then extracted with the data filter of tarfile, which refuses
links, absolute paths, parent references and special files, into
DESTINATION, which must not hold anything yet.

The report goes to the standard output, in Markdown for the summary of the
job: the checksums and the number of files, never a content. Errors go to
the standard error and end the script with status 1.

The script only uses the standard library and runs on its own, without the
test suite: the job runs it with python -I before any test.
"""

from collections.abc import Callable, Sequence
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import sys
import tarfile
from typing import Final
from urllib.request import urlopen

# Archive of a commit of python-kasa.
ARCHIVE_URL: Final = (
    "https://codeload.github.com/python-kasa/python-kasa/tar.gz/{commit}"
)

# Directory of the dumps in the repository, below the top directory of the
# archive.
FIXTURES: Final = PurePosixPath("tests/fixtures")

# Largest archive, largest dump and largest sum of the dumps accepted, far
# above those of the pinned commit (an archive of 763 024 bytes, no dump above
# 200 KiB), so that a damaged or hostile download cannot exhaust the memory of
# the job.
MAX_ARCHIVE: Final = 64 * 1024 * 1024
MAX_FILE: Final = 4 * 1024 * 1024
MAX_TOTAL: Final = 256 * 1024 * 1024

# Most members read from an archive, far above the 620 of the pinned commit
# (576 regular files and 44 directories), so that an archive of countless
# tiny members, which compress well beyond the largest archive accepted,
# cannot exhaust the memory or the time of the job while its members are
# listed.
MAX_MEMBERS: Final = 20_000

# Seconds the download may take.
TIMEOUT: Final = 120

# Length of a SHA-256 checksum written in hexadecimal.
CHECKSUM_DIGITS: Final = 64

# Arguments the script takes, after its name.
ARGUMENTS: Final = ("COMMIT", "TARBALL_SHA256", "MANIFEST_SHA256", "DESTINATION")

# Reads a URL and returns at most a number of bytes of its body.
type Downloader = Callable[[str, int], bytes]


class FetchError(Exception):
    """Failure of the download or of a check, with a message free of any content."""


def download(url: str, limit: int) -> bytes:
    """Return the body of a URL, refusing one longer than a limit."""
    with urlopen(url, timeout=TIMEOUT) as response:
        data: bytes = response.read(limit + 1)
    if len(data) > limit:
        raise FetchError(f"The archive is larger than {limit} bytes")
    return data


def checksum(data: bytes) -> str:
    """Return the SHA-256 of some bytes, in hexadecimal."""
    return sha256(data).hexdigest()


def manifest(files: dict[PurePosixPath, bytes]) -> str:
    """Return the content manifest of files, in the format of sha256sum."""
    return "".join(
        f"{checksum(files[path])}  {path}\n" for path in sorted(files, key=str)
    )


def _relative(path: PurePosixPath) -> PurePosixPath | None:
    """Return the path of an archive member below the dumps, None for any other.

    The first component of a member is the top directory of the archive.
    """
    parts = path.parts[1:]
    if parts[: len(FIXTURES.parts)] != FIXTURES.parts:
        return None
    relative = PurePosixPath(*parts[len(FIXTURES.parts) :])
    return relative if relative.parts else None


def fixtures(archive: tarfile.TarFile) -> dict[tarfile.TarInfo, PurePosixPath]:
    """Return the members of an archive below the dumps, with their relative path.

    Directories are left out. The members are read one after the other, and
    an archive holding more than the limit raises FetchError once the limit
    is passed. An absolute path or a parent reference anywhere in the
    archive, a link or a special file below the dumps, and dumps larger
    than the limits raise FetchError.
    """
    found: dict[tarfile.TarInfo, PurePosixPath] = {}
    for count, member in enumerate(archive, 1):
        if count > MAX_MEMBERS:
            raise FetchError(f"The archive holds more than {MAX_MEMBERS} members")
        if (path := PurePosixPath(member.name)).is_absolute() or ".." in path.parts:
            raise FetchError(f"Unsafe archive member {member.name}")
        if (relative := _relative(path)) is None or member.isdir():
            continue
        if not member.isreg():
            raise FetchError(f"Unexpected archive member {relative}")
        if member.size > MAX_FILE:
            raise FetchError(f"{relative} is larger than {MAX_FILE} bytes")
        found[member] = relative
    if sum(member.size for member in found) > MAX_TOTAL:
        raise FetchError(f"The fixtures are larger than {MAX_TOTAL} bytes")
    return found


def _contents(
    archive: tarfile.TarFile, members: dict[tarfile.TarInfo, PurePosixPath]
) -> dict[PurePosixPath, bytes]:
    """Return the content of every member below the dumps, by relative path."""
    contents: dict[PurePosixPath, bytes] = {}
    for member, relative in members.items():
        file = archive.extractfile(member)
        # A regular member always has a content.
        assert file is not None
        contents[relative] = file.read()
    return contents


def verify_archive(
    archive_checksum: str, pinned_archive: str, pinned_manifest: str
) -> None:
    """Check the checksum of a downloaded archive where it decides.

    It decides when no manifest checksum is pinned, and needs nothing but
    the bytes downloaded, so it is checked before the archive is opened. A
    download with no checksum to check against, or whose archive checksum
    decides and is not the pinned one, raises FetchError.
    """
    if not (pinned_archive or pinned_manifest):
        raise FetchError("No checksum to verify the download against")
    if not pinned_manifest and archive_checksum != pinned_archive:
        raise FetchError(f"Archive SHA-256 {archive_checksum} is not the pinned one")


def verify(
    archive_checksum: str,
    manifest_checksum: str,
    pinned_archive: str,
    pinned_manifest: str,
) -> list[str]:
    """Check the checksums of a download against the pinned ones.

    The manifest decides when one is pinned, the archive otherwise; a
    mismatch raises FetchError. Return the lines that report the check.
    """
    verify_archive(archive_checksum, pinned_archive, pinned_manifest)
    if pinned_manifest and manifest_checksum != pinned_manifest:
        raise FetchError(
            f"Fixtures manifest SHA-256 {manifest_checksum} is not the pinned one"
        )
    return [
        f"- Archive SHA-256: `{archive_checksum}`"
        + (
            ""
            if archive_checksum == pinned_archive
            else " (differs from the pinned one, for the same files: update the pin)"
        ),
        f"- Fixtures manifest SHA-256: `{manifest_checksum}`",
    ]


def fetch(
    commit: str,
    pinned_archive: str,
    pinned_manifest: str,
    destination: Path,
    downloader: Downloader = download,
) -> list[str]:
    """Download, verify and extract the dumps of a commit; return the report lines.

    The archive checksum, when it decides, is checked before the archive is
    opened; the manifest checksum once the dumps are read.
    """
    for name, pinned in (("archive", pinned_archive), ("manifest", pinned_manifest)):
        if pinned and (
            len(pinned) != CHECKSUM_DIGITS or pinned.strip("0123456789abcdef")
        ):
            raise FetchError(f"The pinned {name} checksum is no SHA-256")
    if not commit.isalnum():
        raise FetchError("The commit is no commit identifier")
    if destination.exists() and any(destination.iterdir()):
        raise FetchError("The destination already holds files")
    data = downloader(ARCHIVE_URL.format(commit=commit), MAX_ARCHIVE)
    verify_archive(archive_checksum := checksum(data), pinned_archive, pinned_manifest)
    with tarfile.open(fileobj=BytesIO(data), mode="r:gz") as archive:
        members = fixtures(archive)
        contents = _contents(archive, members)
        report = verify(
            archive_checksum,
            checksum(manifest(contents).encode()),
            pinned_archive,
            pinned_manifest,
        )
        destination.mkdir(parents=True, exist_ok=True)
        archive.extractall(
            destination,
            members=[
                member.replace(name=str(relative), deep=False)
                for member, relative in members.items()
            ],
            filter="data",
        )
    return [
        f"### python-kasa fixtures at `{commit}`",
        *report,
        f"- Fixture files: {len(contents)}",
    ]


def main(arguments: Sequence[str], downloader: Downloader = download) -> int:
    """Run the script with its arguments; return its exit status."""
    if len(arguments) != len(ARGUMENTS):
        sys.stderr.write(f"Usage: fetch.py {' '.join(ARGUMENTS)}\n")
        return 1
    commit, pinned_archive, pinned_manifest, destination = arguments
    try:
        report = fetch(
            commit,
            pinned_archive.lower(),
            pinned_manifest.lower(),
            Path(destination),
            downloader,
        )
    except (FetchError, OSError, tarfile.TarError) as err:
        sys.stderr.write(f"Fetch failed: {type(err).__name__}: {err}\n")
        return 1
    sys.stdout.write("".join(f"{line}\n" for line in report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
