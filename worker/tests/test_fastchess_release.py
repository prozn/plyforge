"""Downloading and caching the pinned fastchess release, with the release host faked."""

import hashlib
import io
import os
import tarfile
from typing import TYPE_CHECKING

import anyio
import httpx
import pytest

from plyforge_worker.fastchess import RELEASES, FastchessError, Release, ensure_fastchess

if TYPE_CHECKING:
    from pathlib import Path

BINARY = b"#!/bin/sh\necho fastchess\n"


def release_archive() -> bytes:
    """A tar laid out like an upstream fastchess release."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        info = tarfile.TarInfo("fastchess-linux-x86-64/fastchess")
        info.size = len(BINARY)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(BINARY))
    return buffer.getvalue()


ARCHIVE = release_archive()
RELEASE = Release(
    version="v9.9.9",
    url="https://releases.invalid/fastchess-linux-x86-64.tar",
    sha256=hashlib.sha256(ARCHIVE).hexdigest(),
    member="fastchess-linux-x86-64/fastchess",
)


class ReleaseHost:
    """Serves one archive and counts downloads."""

    def __init__(self, archive: bytes) -> None:
        self.archive = archive
        self.downloads = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.downloads += 1
        if request.url != RELEASE.url:
            return httpx.Response(404)
        return httpx.Response(200, content=self.archive)


def fetch(cache: Path, host: ReleaseHost, release: Release = RELEASE) -> Path:
    async def go() -> Path:
        async with httpx.AsyncClient(transport=httpx.MockTransport(host)) as http:
            return await ensure_fastchess(cache, http, release)

    return anyio.run(go)


def test_the_release_is_downloaded_once_and_cached(tmp_path: Path) -> None:
    host = ReleaseHost(ARCHIVE)

    first = fetch(tmp_path, host)
    second = fetch(tmp_path, host)

    assert first == second
    assert first.read_bytes() == BINARY
    assert os.access(first, os.X_OK)
    assert host.downloads == 1


def test_a_download_that_does_not_match_the_pinned_hash_is_refused(tmp_path: Path) -> None:
    host = ReleaseHost(ARCHIVE + b"tampered")

    with pytest.raises(FastchessError, match="SHA-256"):
        fetch(tmp_path, host)

    assert not list(tmp_path.rglob("fastchess"))


def test_every_pinned_release_is_at_least_1_8_3() -> None:
    """1.8.3 is the first release with the `-events` stream the worker reads."""
    for release in RELEASES.values():
        numbers = tuple(int(n) for n in release.version.removeprefix("v").split("-")[0].split("."))
        assert numbers >= (1, 8, 3)
        assert release.url.startswith("https://github.com/Disservin/fastchess/releases/download/")
