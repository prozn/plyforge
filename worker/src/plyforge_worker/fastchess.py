"""The pinned fastchess release: download it once, check its hash and cache it.

Each worker release pins one upstream static release of fastchess (at least
1.8.3, the first with `-events`), so no worker needs a C++ toolchain for it.
"""

import hashlib
import io
import platform
import sys
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import anyio

if TYPE_CHECKING:
    import httpx2

FASTCHESS_VERSION = "v1.8.3-alpha"
_DOWNLOADS = f"https://github.com/Disservin/fastchess/releases/download/{FASTCHESS_VERSION}"


@dataclass(frozen=True)
class Release:
    """One archive of a fastchess release and the binary inside it."""

    version: str
    url: str
    sha256: str
    # The binary's path inside the archive.
    member: str


def _release(asset: str, sha256: str, member: str) -> Release:
    return Release(FASTCHESS_VERSION, f"{_DOWNLOADS}/{asset}", sha256, member)


# Keyed by (sys.platform, platform.machine()). Hashes taken from the release assets.
RELEASES = {
    ("linux", "x86_64"): _release(
        "fastchess-linux-x86-64.tar",
        "7ab4879eda78de88f210d87c04c65f9ea274d20e18d4f1745c6a3ddd8ef35d7e",
        "fastchess-linux-x86-64/fastchess",
    ),
    ("linux", "aarch64"): _release(
        "fastchess-linux-arm64.tar",
        "93a3556493e50b63f8bdab1300135792eff71c0cebb45a1f086dfc57502601af",
        "fastchess-linux-arm64/fastchess",
    ),
    ("darwin", "x86_64"): _release(
        "fastchess-mac-x86-64.tar",
        "2a9553621333133536154d07efa9d143a46c211755e760296493ee8d4f2810af",
        "fastchess-mac-x86-64/fastchess",
    ),
    ("darwin", "arm64"): _release(
        "fastchess-mac-arm64.tar",
        "f7a812354d5c5944c0c8070c6fc492077589f98560412a977bb077cee4f441d8",
        "fastchess-mac-arm64/fastchess",
    ),
    ("win32", "AMD64"): _release(
        "fastchess-windows-x86-64.zip",
        "e4c66cceec4122d0638022da55e6841487a1dd9a4819685893749dbd7c645033",
        "fastchess-windows-x86-64/fastchess.exe",
    ),
    ("win32", "ARM64"): _release(
        "fastchess-windows-arm64.zip",
        "76d74706ac47808d3e4d2197434976e86e029f2def7265095c58ae7aa3845333",
        "fastchess-windows-arm64/fastchess.exe",
    ),
}


class FastchessError(Exception):
    """fastchess could not be downloaded, or the download was not the pinned release."""


def release_for_this_machine() -> Release:
    key = (sys.platform, platform.machine())
    try:
        return RELEASES[key]
    except KeyError:
        raise FastchessError(f"fastchess has no release for {key[0]} on {key[1]}") from None


def _extract(archive: bytes, member: str) -> bytes:
    """The binary from a release archive: a tar on Linux and macOS, a zip on Windows."""
    if zipfile.is_zipfile(io.BytesIO(archive)):
        with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
            return zipped.read(member)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        extracted = tar.extractfile(member)
        if extracted is None:
            raise FastchessError(f"{member} in the fastchess archive is not a file")
        return extracted.read()


async def ensure_fastchess(cache: Path, http: httpx2.AsyncClient, release: Release) -> Path:
    """The cached fastchess binary of `release`, downloading and checking it the first time."""
    binary = cache / "fastchess" / release.version / Path(release.member).name
    if binary.is_file():
        return binary
    response = await http.get(release.url, follow_redirects=True, timeout=300)
    if response.is_error:
        raise FastchessError(f"downloading {release.url} failed: HTTP {response.status_code}")
    archive = response.content
    if hashlib.sha256(archive).hexdigest() != release.sha256:
        raise FastchessError(f"{release.url} does not match the pinned SHA-256")
    try:
        content = _extract(archive, release.member)
    except (KeyError, tarfile.TarError, zipfile.BadZipFile) as error:
        raise FastchessError(f"no {release.member} in {release.url}") from error

    def install() -> None:
        binary.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=binary.parent, delete=False) as temporary:
            temporary.write(content)
        Path(temporary.name).chmod(0o755)
        Path(temporary.name).replace(binary)

    await anyio.to_thread.run_sync(install)
    return binary


class FastchessBinary:
    """The cached fastchess binary under `cache`, of `release` or else this machine's,
    downloaded once however many of the worker's Lanes ask for it at once."""

    def __init__(
        self, cache: Path, http: httpx2.AsyncClient, release: Release | None = None
    ) -> None:
        self._cache = cache
        self._http = http
        self._release = release
        self._lock = anyio.Lock()

    async def path(self) -> Path:
        """The binary, downloading and checking it the first time."""
        release = self._release or release_for_this_machine()
        async with self._lock:
            return await ensure_fastchess(self._cache, self._http, release)
