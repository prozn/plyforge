"""The worker's file cache: files a Batch needs, fetched from the instance by SHA-256,
resumed where a transfer broke off, verified, and evicted least recently used first.

The instance is faked at the HTTP boundary: it serves files as `GET /worker/files/{sha256}`
does, gzip-encoded for a whole file and plain for a byte range.
"""

import gzip
import hashlib
import os
import re
import uuid
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2
import pytest

import plyforge_worker.files as file_cache
from plyforge_worker.config import WorkerConfig
from plyforge_worker.files import FileCache, FileError
from plyforge_worker.instance import InstanceClient, InstanceProblem

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from pathlib import Path

pytestmark = pytest.mark.anyio

BOOK = b"".join(
    b"rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 %d\n" % i for i in range(2000)
)
BOOK_SHA = hashlib.sha256(BOOK).hexdigest()
_RANGE = re.compile(r"^bytes=(\d+)-$")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def retry_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retry a broken transfer without waiting, unless a test says otherwise."""
    monkeypatch.setattr(file_cache, "RETRY_SECONDS", 0.0)


class _Broken(httpx2.AsyncByteStream):
    """A body that breaks off after `body`, as a dropped connection does."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._body
        raise httpx2.ReadError("the connection dropped")


class FakeInstance:
    """Serves `files` as the instance does. `answer(n)` may answer the n-th request,
    counting from 1, in the instance's place; `tamper(n, body)` may change its body, and
    `break_after(n)` how many bytes of it are sent before the connection drops, None for
    all of them."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.requests: list[httpx2.Request] = []
        self.answer: Callable[[int], httpx2.Response | None] = lambda _n: None
        self.tamper: Callable[[int, bytes], bytes] = lambda _n, body: body
        self.break_after: Callable[[int], int | None] = lambda _n: None

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        n = len(self.requests)
        if (answer := self.answer(n)) is not None:
            return answer
        sha = request.url.path.removeprefix("/worker/files/")
        content = self.files.get(sha)
        if content is None:
            return httpx2.Response(HTTPStatus.NOT_FOUND, json={"type": "file-not-found"})
        content = self.tamper(n, content)
        if match := _RANGE.match(request.headers.get("range", "")):
            start = int(match[1])
            if start >= len(content):
                return httpx2.Response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            status = HTTPStatus.PARTIAL_CONTENT
            body = content[start:]
            headers = {"Content-Range": f"bytes {start}-{len(content) - 1}/{len(content)}"}
        else:
            status, body = HTTPStatus.OK, gzip.compress(content)
            headers = {"Content-Encoding": "gzip"}
        cut = self.break_after(n)
        if cut is not None:
            return httpx2.Response(status, headers=headers, stream=_Broken(body[:cut]))
        return httpx2.Response(status, headers=headers, content=body)

    def ranges(self) -> list[str | None]:
        return [request.headers.get("range") for request in self.requests]


@pytest.fixture
def host() -> FakeInstance:
    return FakeInstance({BOOK_SHA: BOOK})


@pytest.fixture
async def instance(host: FakeInstance) -> AsyncIterator[InstanceClient]:
    token = "plfw_fake"  # noqa: S105  # the fake instance takes any token
    config = WorkerConfig(url="http://plyforge.test", token=token, worker_id=uuid.uuid4())
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(host.handle), base_url=config.url
    ) as http:
        yield InstanceClient(http, config)


def cached(root: Path) -> set[str]:
    """The files published in the cache, by name."""
    return {path.name for path in root.iterdir() if path.is_file()}


async def test_a_file_is_fetched_verified_and_then_served_from_the_cache(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    cache = FileCache(tmp_path / "files")

    first = await cache.fetch([BOOK_SHA], instance)
    again = await cache.fetch([BOOK_SHA], instance)

    assert first[BOOK_SHA].read_bytes() == BOOK
    assert again == first
    assert len(host.requests) == 1  # the second was a cache hit
    assert host.requests[0].headers["Accept-Encoding"].startswith("gzip")


async def test_an_interrupted_transfer_resumes_from_the_bytes_written(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    cache = FileCache(tmp_path / "files")
    # The gzip-encoded whole file breaks off part way; the retry asks for the rest of
    # the file's own bytes.
    host.break_after = lambda n: 3000 if n == 1 else None

    fetched = await cache.fetch([BOOK_SHA], instance)

    assert fetched[BOOK_SHA].read_bytes() == BOOK
    first, second = host.ranges()
    assert first is None
    assert second is not None
    start = int(second.removeprefix("bytes=").removesuffix("-"))
    assert 0 < start < len(BOOK)


async def test_a_partial_file_left_by_a_stopped_worker_resumes_next_time(
    tmp_path: Path,
    host: FakeInstance,
    instance: InstanceClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache = FileCache(tmp_path / "files")
    host.break_after = lambda n: 3000 if n == 1 else None
    monkeypatch.setattr(file_cache, "RETRY_SECONDS", 60.0)

    # The worker is told to stop while it waits to retry the broken transfer.
    with anyio.move_on_after(0.5):
        await cache.fetch([BOOK_SHA], instance)
    monkeypatch.setattr(file_cache, "RETRY_SECONDS", 0.0)
    fetched = await cache.fetch([BOOK_SHA], instance)

    assert fetched[BOOK_SHA].read_bytes() == BOOK
    first, second = host.ranges()
    assert first is None
    assert second is not None  # it carried on from the bytes it had


async def test_a_transfer_is_retried_for_as_long_as_it_keeps_breaking_off(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    cache = FileCache(tmp_path / "files")
    host.break_after = lambda n: 2000 * n if n <= 3 else None  # noqa: PLR2004  # three breaks

    fetched = await cache.fetch([BOOK_SHA], instance)

    assert fetched[BOOK_SHA].read_bytes() == BOOK
    first, *resumed = host.ranges()
    assert first is None
    assert len(resumed) == 3  # noqa: PLR2004  # each retry resumed
    assert all(r is not None for r in resumed)


async def test_an_instance_that_is_failing_or_busy_is_retried_until_it_serves(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    cache = FileCache(tmp_path / "files")
    statuses = {1: HTTPStatus.SERVICE_UNAVAILABLE, 2: HTTPStatus.TOO_MANY_REQUESTS}
    host.answer = lambda n: (
        httpx2.Response(statuses[n], json={"type": "about:blank"}) if n in statuses else None
    )
    host.break_after = lambda n: 0 if n == 3 else None  # noqa: PLR2004  # and a dropped connection

    fetched = await cache.fetch([BOOK_SHA], instance)

    assert fetched[BOOK_SHA].read_bytes() == BOOK
    assert len(host.requests) == 4  # noqa: PLR2004


async def test_an_instance_refusing_the_worker_is_no_file_failure(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    root = tmp_path / "files"
    host.answer = lambda _n: httpx2.Response(
        HTTPStatus.UPGRADE_REQUIRED, json={"type": "upgrade-required", "detail": "Upgrade."}
    )

    with pytest.raises(InstanceProblem) as refused:
        await FileCache(root).fetch([BOOK_SHA], instance)

    assert refused.value.type == "upgrade-required"
    assert len(host.requests) == 1
    assert not cached(root)


async def test_a_file_whose_hash_does_not_match_is_fetched_again_from_the_start(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    cache = FileCache(tmp_path / "files")
    host.tamper = lambda n, body: body.replace(b"KQkq", b"----") if n == 1 else body

    fetched = await cache.fetch([BOOK_SHA], instance)

    assert fetched[BOOK_SHA].read_bytes() == BOOK
    assert host.ranges() == [None, None]


async def test_a_bad_hash_twice_fails_and_leaves_nothing_in_the_cache(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    root = tmp_path / "files"
    cache = FileCache(root)
    host.tamper = lambda _n, body: body.replace(b"KQkq", b"----")

    with pytest.raises(FileError) as failed:
        await cache.fetch([BOOK_SHA], instance)

    assert failed.value.sha256 == BOOK_SHA
    assert "SHA-256" in str(failed.value)
    assert len(host.requests) == 2  # noqa: PLR2004  # one retry
    assert not cached(root)
    assert not [path for path in root.rglob("*") if path.is_file()]  # nor a partial file


async def test_a_file_the_instance_lacks_fails_after_one_retry(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    cache = FileCache(tmp_path / "files")
    missing = "0" * 64

    with pytest.raises(FileError) as failed:
        await cache.fetch([missing], instance)

    assert failed.value.sha256 == missing
    assert "404" in str(failed.value)
    assert len(host.requests) == 2  # noqa: PLR2004  # one retry


async def test_the_least_recently_used_files_are_evicted_past_the_limit(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    books = {name: BOOK.replace(b"0 ", name.encode() + b" ") for name in ("a", "b", "c")}
    shas = {name: hashlib.sha256(body).hexdigest() for name, body in books.items()}
    host.files = {shas[name]: body for name, body in books.items()}
    root = tmp_path / "files"
    # Room for two of the three.
    cache = FileCache(root, limit=2 * len(BOOK) + 100)

    await cache.fetch([shas["a"]], instance)
    await cache.fetch([shas["b"]], instance)
    a = root / shas["a"]
    os.utime(a, (a.stat().st_atime - 60, a.stat().st_mtime - 60))  # used a minute ago
    b = root / shas["b"]
    os.utime(b, (b.stat().st_atime - 120, b.stat().st_mtime - 120))
    await cache.fetch([shas["b"]], instance)  # a cache hit makes b the most recent
    await cache.fetch([shas["c"]], instance)

    assert cached(root) == {shas["b"], shas["c"]}


async def test_a_batchs_own_files_are_kept_even_past_the_limit(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    other = BOOK.replace(b"0 ", b"9 ")
    other_sha = hashlib.sha256(other).hexdigest()
    host.files[other_sha] = other
    root = tmp_path / "files"
    cache = FileCache(root, limit=len(BOOK))

    fetched = await cache.fetch([BOOK_SHA, other_sha], instance)

    assert cached(root) == {BOOK_SHA, other_sha}
    assert {path.read_bytes() for path in fetched.values()} == {BOOK, other}


async def test_clearing_the_cache_removes_files_and_partial_downloads(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    root = tmp_path / "files"
    cache = FileCache(root)
    await cache.fetch([BOOK_SHA], instance)

    cache.clear()

    assert not root.exists()


async def test_a_complete_leftover_partial_file_is_fetched_again_in_one_attempt(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    root = tmp_path / "files"
    leftover = root / ".partial" / BOOK_SHA
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(BOOK + b"extra")
    # The fresh fetch fails, so only one attempt is left for it after the refused range.
    host.tamper = lambda n, body: body if n <= 2 else body.replace(b"KQkq", b"----")  # noqa: PLR2004

    fetched = await FileCache(root).fetch([BOOK_SHA], instance)

    assert fetched[BOOK_SHA].read_bytes() == BOOK
    assert host.ranges() == [f"bytes={len(BOOK) + 5}-", None]


async def test_partial_downloads_count_toward_the_limit_and_are_evicted(
    tmp_path: Path, host: FakeInstance, instance: InstanceClient
) -> None:
    root = tmp_path / "files"
    stale = root / ".partial" / ("e" * 64)
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"x" * 1000)
    os.utime(stale, (stale.stat().st_atime - 60, stale.stat().st_mtime - 60))

    await FileCache(root, limit=len(BOOK) + 500).fetch([BOOK_SHA], instance)

    assert not stale.exists()
    assert cached(root) == {BOOK_SHA}
