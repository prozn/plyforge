"""Downloading and caching the pinned fastchess release, with the release host faked."""

import hashlib
import io
import os
import platform
import sys
import tarfile
from typing import TYPE_CHECKING

import anyio
import httpx2
import pytest

from plyforge_worker.fastchess import (
    FastchessBinary,
    FastchessError,
    Release,
    ensure_fastchess,
    release_for_this_machine,
)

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

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.downloads += 1
        if request.url != RELEASE.url:
            return httpx2.Response(404)
        return httpx2.Response(200, content=self.archive)


def fetch(cache: Path, host: ReleaseHost, release: Release = RELEASE) -> Path:
    async def go() -> Path:
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(host)) as http:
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


def test_the_release_asked_for_twice_at_once_is_downloaded_once(tmp_path: Path) -> None:
    """As two Lanes starting their first Batches do."""
    host = ReleaseHost(ARCHIVE)
    paths: list[Path] = []

    async def go() -> None:
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(host)) as http:
            fastchess = FastchessBinary(tmp_path, http, RELEASE)

            async def ask() -> None:
                paths.append(await fastchess.path())

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(ask)
                tasks.start_soon(ask)

    anyio.run(go)

    first, second = paths
    assert first == second
    assert host.downloads == 1


def test_a_download_that_does_not_match_the_pinned_hash_is_refused(tmp_path: Path) -> None:
    host = ReleaseHost(ARCHIVE + b"tampered")

    with pytest.raises(FastchessError, match="SHA-256"):
        fetch(tmp_path, host)

    assert not list(tmp_path.rglob("fastchess"))


@pytest.mark.parametrize(
    ("os_name", "machine", "asset"),
    [
        ("linux", "x86_64", "fastchess-linux-x86-64.tar"),
        ("linux", "aarch64", "fastchess-linux-arm64.tar"),
        ("darwin", "x86_64", "fastchess-mac-x86-64.tar"),
        ("darwin", "arm64", "fastchess-mac-arm64.tar"),
        ("win32", "AMD64", "fastchess-windows-x86-64.zip"),
        ("win32", "ARM64", "fastchess-windows-arm64.zip"),
    ],
)
def test_each_platform_gets_its_upstream_release_of_at_least_1_8_3(
    monkeypatch: pytest.MonkeyPatch, os_name: str, machine: str, asset: str
) -> None:
    """1.8.3 is the first release with the `-events` stream the worker reads."""
    monkeypatch.setattr(sys, "platform", os_name)
    monkeypatch.setattr(platform, "machine", lambda: machine)

    release = release_for_this_machine()

    assert release.url == (
        f"https://github.com/Disservin/fastchess/releases/download/{release.version}/{asset}"
    )
    version = tuple(int(n) for n in release.version.removeprefix("v").split("-")[0].split("."))
    assert version >= (1, 8, 3)


def test_a_platform_without_a_release_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "sunos5")

    with pytest.raises(FastchessError, match="no release"):
        release_for_this_machine()
