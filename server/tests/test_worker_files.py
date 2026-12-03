"""Workers fetch the files a Batch needs, such as its test's Book, from the instance.

A Batch lists the SHA-256 of each file its test's snapshot names. A worker downloads
each from `GET /worker/files/{sha256}`, gzip-encoded or by byte ranges of the file's
own bytes, checks the hash and keeps it in its file cache. A file it can't get after
one retry Blocks the worker from that test only.
"""

import gzip
import hashlib
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2
import pytest
from report_hook import ReportHook
from test_books import EPD, upload

import plyforge_worker.files as file_cache
import plyforge_worker.worker as worker_loop
from conftest import raw_worker, worker_client

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

THREADS = 2
EPD_SHA = hashlib.sha256(EPD).hexdigest()


class FileHook(httpx2.AsyncBaseTransport):
    """A worker's outgoing HTTP, with its file downloads under a test's control.

    Ahead of the n-th download, counting from 1, it awaits `before(n)`, and passes the
    instance's answer through `tamper(n, body)`, which may change the file's bytes.
    Requests reach the instance one at a time, as the harness's one database connection
    needs: reports go on beside a download."""

    def __init__(
        self,
        inner: httpx2.AsyncBaseTransport,
        before: Callable[[int], Awaitable[None]] | None = None,
        tamper: Callable[[int, bytes], bytes] | None = None,
    ) -> None:
        self._inner = inner
        self._before = before
        self._tamper = tamper
        self.downloads = 0
        self._one_at_a_time = anyio.Lock()

    async def _pass_on(self, request: httpx2.Request) -> httpx2.Response:
        async with self._one_at_a_time:
            response = await self._inner.handle_async_request(request)
            await response.aread()
            return response

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if not request.url.path.startswith("/worker/files/"):
            return await self._pass_on(request)
        self.downloads += 1
        n = self.downloads
        if self._before is not None:
            await self._before(n)
        response = await self._pass_on(request)
        if self._tamper is None or response.status_code != HTTPStatus.OK:
            return response
        body = await response.aread()  # decoded, if it came gzip-encoded
        return httpx2.Response(response.status_code, content=self._tamper(n, body))


def worker_files(tmp_path: Path) -> set[str]:
    """The files in the real worker's file cache, by name."""
    root = tmp_path / "worker" / "files"
    return {path.name for path in root.iterdir() if path.is_file()} if root.exists() else set()


async def workers_of(instance: Instance, test_id: int) -> list[dict]:
    response = await instance.client.get(f"/api/v1/tests/{test_id}/workers")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()["workers"]


async def book_test(instance: Instance, stub_engine: StubEngineRepo, games: int = 2000) -> int:
    """A Fixed-games test of the stub engine that plays from an EPD Book, by the
    instance's default; returns its ID."""
    await instance.register_stub_engine(stub_engine)
    response = await upload(instance.client, EPD, name="Three moves")
    assert response.status_code == HTTPStatus.CREATED, response.text
    path = "/api/v1/instance/defaults/fixed_games"
    shipped = (await instance.client.get(path)).json()
    saved = await instance.client.put(path, json={**shipped, "book": EPD_SHA})
    assert saved.status_code == HTTPStatus.OK, saved.text
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=games)
    return test["id"]


async def test_a_batch_lists_its_book_which_a_worker_downloads(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await book_test(instance, stub_engine)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        response = await worker.client.get(
            f"/worker/files/{EPD_SHA}", headers={"Accept-Encoding": "identity"}
        )

    assert batch is not None
    assert batch["files"] == [EPD_SHA]
    assert response.status_code == HTTPStatus.OK, response.text
    assert response.content == EPD
    assert response.headers["accept-ranges"] == "bytes"
    assert "content-encoding" not in response.headers


async def test_a_batch_of_a_test_with_no_book_lists_no_files(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_stub_test(stub_engine, games=2000)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)

    assert batch is not None
    assert batch["files"] == []


async def test_a_file_is_sent_gzip_encoded_to_a_worker_that_accepts_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await book_test(instance, stub_engine)
    token = (await instance.new_worker_token())["token"]

    async with (
        raw_worker(instance, token, threads=THREADS) as worker,
        worker.client.stream(
            "GET", f"/worker/files/{EPD_SHA}", headers={"Accept-Encoding": "gzip"}
        ) as response,
    ):
        raw = b"".join([chunk async for chunk in response.aiter_raw()])

    assert response.status_code == HTTPStatus.OK
    assert response.headers["content-encoding"] == "gzip"
    assert gzip.decompress(raw) == EPD


async def test_a_byte_range_is_of_the_files_own_bytes_never_gzip_encoded(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await book_test(instance, stub_engine)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=THREADS) as worker:
        response = await worker.client.get(
            f"/worker/files/{EPD_SHA}", headers={"Range": "bytes=10-", "Accept-Encoding": "gzip"}
        )
        beyond = await worker.client.get(
            f"/worker/files/{EPD_SHA}", headers={"Range": f"bytes={len(EPD)}-"}
        )

    assert response.status_code == HTTPStatus.PARTIAL_CONTENT, response.text
    assert response.content == EPD[10:]
    assert response.headers["content-range"] == f"bytes 10-{len(EPD) - 1}/{len(EPD)}"
    assert "content-encoding" not in response.headers
    assert beyond.status_code == HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE


async def test_only_an_authenticated_worker_may_download_a_file(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await book_test(instance, stub_engine)

    async with worker_client(instance, "plfw_not-a-token") as stranger:
        refused = await stranger.get(f"/worker/files/{EPD_SHA}")
    signed_in = await instance.client.get(f"/worker/files/{EPD_SHA}")

    assert refused.status_code == HTTPStatus.UNAUTHORIZED
    # A browser's session is no worker's credential.
    assert signed_in.is_client_error
    assert EPD not in signed_in.content


async def test_a_file_the_instance_does_not_hold_is_not_found(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await book_test(instance, stub_engine)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=THREADS) as worker:
        missing = await worker.client.get(f"/worker/files/{'0' * 64}")
        malformed = await worker.client.get("/worker/files/..%2Fsecrets")

    assert missing.status_code == HTTPStatus.NOT_FOUND
    assert missing.json()["type"] == "file-not-found"
    assert malformed.status_code in {HTTPStatus.NOT_FOUND, HTTPStatus.UNPROCESSABLE_CONTENT}


async def test_a_file_failure_blocks_the_worker_from_that_test_only(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await book_test(instance, stub_engine)
    other = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=2000)
    token = (await instance.new_worker_token())["token"]

    async with (
        raw_worker(instance, token, threads=THREADS) as broken,
        raw_worker(instance, token, threads=THREADS) as working,
    ):
        batch = await broken.request_batch(bench=False)
        assert batch is not None
        assert batch["test_id"] == test_id
        response = await broken.client.post(
            f"/worker/batch/{batch['id']}/failure",
            json={"file": EPD_SHA, "error": "SHA-256 mismatch"},
        )
        again = await broken.request_batch(bench=False)
        reissued = await working.request_batch(bench=False)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json() == {"action": "stop", "nps_factor": None}
    # Blocked from the Book's test, the worker is given the other test instead.
    assert again is not None
    assert again["test_id"] == other["id"]
    assert reissued is not None
    assert (reissued["test_id"], reissued["pair_start"]) == (test_id, batch["pair_start"])
    workers = (await instance.client.get(f"/api/v1/tests/{test_id}/workers")).json()["workers"]
    blocked = next(row for row in workers if row["status"] == "blocked")
    assert {k: blocked["block"][k] for k in ("reason", "side", "file", "detail")} == {
        "reason": "file_failed",
        "side": None,
        "file": EPD_SHA,
        "detail": "SHA-256 mismatch",
    }
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "running"


async def test_a_real_worker_fetches_a_book_once_and_plays_from_its_cache(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    first = await book_test(instance, stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]
    hook = FileHook(instance.transport)

    async with start_worker(token, threads=1, transport=hook) as worker:
        assert await worker.work_once() is None
        # Another test with the same default Book.
        second = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=12)
        assert await worker.work_once() is None

    assert hook.downloads == 1  # the second test's Batch found the Book in the cache
    assert worker_files(tmp_path) == {EPD_SHA}
    assert (tmp_path / "worker" / "files" / EPD_SHA).read_bytes() == EPD
    for test_id in (first, second["id"]):
        test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
        assert test["state"] == "finished"


async def test_a_book_whose_hash_never_matches_blocks_the_real_worker(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    test_id = await book_test(instance, stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]
    hook = FileHook(instance.transport, tamper=lambda _n, body: body.replace(b"w", b"b"))

    async with start_worker(token, threads=1, transport=hook) as worker:
        assert await worker.work_once() is None  # given a Batch, then Blocked
        retry_after = await worker.work_once()

    assert retry_after is not None  # Blocked from the only test
    assert hook.downloads == 2  # noqa: PLR2004  # tried once more, then gave up
    assert worker_files(tmp_path) == set()  # nothing unverified was kept
    [row] = await workers_of(instance, test_id)
    assert (row["block"]["reason"], row["block"]["file"]) == ("file_failed", EPD_SHA)
    assert "SHA-256" in row["block"]["detail"]
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "running"
    assert test["results"]["games"] == 0


async def test_a_worker_that_cannot_reach_the_instance_retries_and_is_not_blocked(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    test_id = await book_test(instance, stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]
    monkeypatch.setattr(file_cache, "RETRY_SECONDS", 0.0)

    async def instance_down(n: int) -> None:
        if n <= 2:  # noqa: PLR2004  # more than the one retry a bad file gets
            raise httpx2.ConnectError("the instance is down")

    hook = FileHook(instance.transport, before=instance_down)

    async with start_worker(token, threads=1, transport=hook) as worker:
        assert await worker.work_once() is None

    assert hook.downloads == 3  # noqa: PLR2004
    assert worker_files(tmp_path) == {EPD_SHA}
    [row] = await workers_of(instance, test_id)
    assert row["block"] is None
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"


async def test_empty_reports_keep_the_lease_alive_while_a_book_downloads(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_id = await book_test(instance, stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]
    monkeypatch.setattr(worker_loop, "REPORT_INTERVAL", 0.05)
    reports = ReportHook(instance.transport, lambda _n, _request: None)

    async def slow_download(_n: int) -> None:
        # Twice as long as a lease, a report arriving in each half.
        for _ in range(2):
            seen = len(reports.delivered)
            instance.clock.advance(timedelta(minutes=4))
            with anyio.fail_after(10):
                await reports.delivery_after(seen)

    hook = FileHook(reports, before=slow_download)

    async with start_worker(token, threads=1, transport=hook) as worker:
        assert await worker.work_once() is None

    assert reports.delivered[0]["finished"] == ""
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    assert test["results"]["games"] == 12  # noqa: PLR2004  # the Batch kept its lease


async def test_a_worker_stops_downloading_when_the_test_is_paused(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    test_id = await book_test(instance, stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]
    monkeypatch.setattr(worker_loop, "REPORT_INTERVAL", 0.05)

    async def paused_mid_download(_n: int) -> None:
        response = await instance.client.post(f"/api/v1/tests/{test_id}/pause")
        assert response.is_success, response.text
        await anyio.sleep(60)  # far longer than the test waits

    hook = FileHook(instance.transport, before=paused_mid_download)

    async with start_worker(token, threads=1, transport=hook) as worker:
        with anyio.fail_after(10):
            assert await worker.work_once() is None

    assert worker_files(tmp_path) == set()
    [row] = await workers_of(instance, test_id)
    assert row["block"] is None
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "paused"


async def test_a_file_failure_must_name_one_of_the_batchs_files(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await book_test(instance, stub_engine)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        response = await worker.client.post(
            f"/worker/batch/{batch['id']}/failure", json={"file": "f" * 64, "error": "gone"}
        )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, response.text
    assert response.json()["type"] == "report-invalid"
    [row] = await workers_of(instance, test_id)
    assert row["block"] is None


@pytest.mark.parametrize(
    ("accept", "encoding"),
    [("gzip;q=0.5, identity", "gzip"), ("deflate, gzip", "gzip"), ("gzip;q=0", None), ("br", None)],
)
async def test_a_whole_file_is_gzip_encoded_only_when_gzip_is_accepted(
    instance: Instance, stub_engine: StubEngineRepo, accept: str, encoding: str | None
) -> None:
    await book_test(instance, stub_engine)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=THREADS) as worker:
        response = await worker.client.get(
            f"/worker/files/{EPD_SHA}", headers={"Accept-Encoding": accept}
        )

    assert response.status_code == HTTPStatus.OK
    assert response.headers.get("content-encoding") == encoding
    assert response.content == EPD
