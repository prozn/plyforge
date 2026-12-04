"""PGN storage: tests that save PGNs, their workers' uploads, the download and retention.

The protocol is driven call by call with a `RawWorker`; the real worker's uploads are in
`test_pgn_worker.py`.
"""

import gzip
import os
import re
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

from fake_fastchess import SIX_PAIRS_PGN

from conftest import drawn_pairs, raw_worker

if TYPE_CHECKING:
    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance, RawWorker

# The real fastchess PGN behind the recorded stream, by `GameId`.
RECORDED_PGN = SIX_PAIRS_PGN.with_suffix(".pgn")


async def test_save_pgns_is_off_by_default_and_rides_on_the_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    plain = await instance.create_stub_test(stub_engine, games=4)
    saving = (await instance.create_test("stub", dev_ref="patch", base_ref="main", save_pgns=True))[
        "id"
    ]
    token = (await instance.new_worker_token())["token"]

    views = [(await instance.client.get(f"/api/v1/tests/{t}")).json() for t in (plain, saving)]
    async with raw_worker(instance, token, threads=1) as worker:
        batches = [await worker.request_batch(bench=False) for _ in range(2)]

    assert [view["save_pgns"] for view in views] == [False, True]
    assert [view["sources"]["save_pgns"] for view in views] == ["instance", "override"]
    assert {b["test_id"]: b["save_pgns"] for b in batches if b} == {plain: False, saving: True}


def pgn_of(*game_ids: int) -> bytes:
    """The recorded games of `game_ids`, gzip-compressed as a worker uploads them."""
    games = re.split(r"(?m)^(?=\[Event )", RECORDED_PGN.read_text())
    wanted = {f'[GameId "{game_id}"]' for game_id in game_ids}
    return gzip.compress("".join(g for g in games if wanted & set(g.splitlines())).encode())


async def saving_test(instance: Instance, stub_engine: StubEngineRepo, games: int = 12) -> int:
    return await instance.create_stub_test(stub_engine, games=games, save_pgns=True)


async def upload(worker: RawWorker, batch_id: int, body: bytes) -> httpx2.Response:
    return await worker.client.put(
        f"/worker/batches/{batch_id}/pgn",
        content=body,
        headers={"Content-Type": "application/gzip"},
    )


async def test_a_worker_uploads_a_batchs_pgn_and_sending_it_again_replaces_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await saving_test(instance, stub_engine)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await worker.report(batch["id"], **drawn_pairs("0", 1))
        first = await upload(worker, batch["id"], pgn_of(1))
        await worker.report(batch["id"], **drawn_pairs("0-1", 2))
        again = await upload(worker, batch["id"], body := pgn_of(1, 2, 3, 4))

    assert (first.status_code, again.status_code) == (HTTPStatus.NO_CONTENT,) * 2, again.text
    stored = instance.data_dir / "pgns" / str(test_id) / f"{batch['id']}.pgn.gz"
    assert stored.read_bytes() == body
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["pgns"] == {"games": 4, "bytes": len(body), "deleted": False}


async def test_an_upload_is_refused_for_a_test_without_pgns_another_workers_batch_or_no_gzip(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """One refusal per kind of problem."""
    plain = await instance.create_stub_test(stub_engine, games=4)
    await instance.create_test("stub", dev_ref="patch", base_ref="main", save_pgns=True)
    token = (await instance.new_worker_token())["token"]

    async with (
        raw_worker(instance, token, threads=1) as worker,
        raw_worker(instance, token, threads=1) as other,
    ):
        batches = {}
        for _ in range(2):
            batch = await worker.request_batch()
            assert batch is not None
            batches[batch["test_id"] == plain] = batch["id"]
        not_saved = await upload(worker, batches[True], pgn_of(1))
        not_gzip = await upload(worker, batches[False], b'[Event "x"]\n')
        not_theirs = await upload(other, batches[False], pgn_of(1))

    problems = [(r.status_code, r.json()["type"]) for r in (not_saved, not_gzip, not_theirs)]
    assert problems == [
        (HTTPStatus.CONFLICT, "pgns-not-saved"),
        (HTTPStatus.UNPROCESSABLE_CONTENT, "pgn-invalid"),
        (HTTPStatus.NOT_FOUND, "batch-not-found"),
    ]


def game_ids(pgn: bytes) -> list[int]:
    return [int(m) for m in re.findall(rb'(?m)^\[GameId "(\d+)"\]$', pgn)]


async def test_a_read_token_downloads_the_pgns_mid_test_as_one_gzip_in_batch_order(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await saving_test(instance, stub_engine, games=1000)
    token = (await instance.new_worker_token())["token"]
    created = await instance.client.post(
        "/api/v1/api-tokens", json={"label": "ci", "scope": "read"}
    )
    secret = created.json()["token"]
    script = await instance.browser()
    script.headers["Authorization"] = f"Bearer {secret}"

    async with (
        raw_worker(instance, token, threads=1) as first,
        raw_worker(instance, token, threads=1) as second,
    ):
        early, late = [await w.request_batch() for w in (first, second)]
        assert early is not None
        assert late is not None
        # Uploaded out of order: the download still follows the Batches.
        await upload(second, late["id"], pgn_of(5, 6))
        await upload(first, early["id"], pgn_of(2, 1))
        download = await script.get(f"/api/v1/tests/{test_id}/pgn.gz")

    assert download.status_code == HTTPStatus.OK, download.text
    assert download.headers["content-type"] == "application/gzip"
    assert f'filename="plyforge-test-{test_id}.pgn.gz"' in download.headers["content-disposition"]
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "running"
    assert game_ids(gzip.decompress(download.content)) == [1, 2, 5, 6]


async def test_a_test_with_no_pgns_has_nothing_to_download(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await saving_test(instance, stub_engine)

    download = await instance.client.get(f"/api/v1/tests/{test_id}/pgn.gz")

    assert download.status_code == HTTPStatus.NOT_FOUND
    assert download.json()["type"] == "no-pgns"


async def played_test(
    instance: Instance, worker: RawWorker, body: bytes, *, finish: bool
) -> tuple[int, int]:
    """A new test that saves PGNs, with one Batch whose PGN is `body`, finished if
    `finish` says so; returns the test and the Batch. Create them one at a time, so the
    worker's Batch is this test's."""
    test_id = (
        await instance.create_test("stub", dev_ref="patch", base_ref="main", save_pgns=True)
    )["id"]
    batch = await worker.request_batch()
    assert batch is not None
    assert batch["test_id"] == test_id
    await worker.report(batch["id"], **drawn_pairs("0", 1))
    uploaded = await upload(worker, batch["id"], body)
    assert uploaded.status_code == HTTPStatus.NO_CONTENT, uploaded.text
    if finish:
        finished = await instance.client.post(f"/api/v1/tests/{test_id}/finish")
        assert finished.status_code == HTTPStatus.OK, finished.text
    return test_id, batch["id"]


async def pgns_of(instance: Instance, test_id: int) -> dict:
    return (await instance.client.get(f"/api/v1/tests/{test_id}")).json()["pgns"]


async def test_pgns_are_deleted_once_their_test_finished_longer_ago_than_the_retention_age(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=1) as worker:
        old, old_batch = await played_test(instance, worker, pgn_of(1, 2), finish=True)
        instance.clock.advance(timedelta(days=20))
        recent, _ = await played_test(instance, worker, pgn_of(3, 4), finish=True)
        running, _ = await played_test(instance, worker, pgn_of(5, 6), finish=False)
        instance.clock.advance(timedelta(days=11))
        saved = await instance.client.patch(
            "/api/v1/instance/settings", json={"pgn_retention_days": 30}
        )
        late = await upload(worker, old_batch, pgn_of(1))

    assert saved.status_code == HTTPStatus.OK, saved.text
    assert saved.json()["pgn_retention_days"] == 30  # noqa: PLR2004  # as saved
    assert (await pgns_of(instance, old)) == {"games": 0, "bytes": 0, "deleted": True}
    assert not (instance.data_dir / "pgns" / str(old)).exists()
    assert [(await pgns_of(instance, t))["games"] for t in (recent, running)] == [2, 2]
    gone = await instance.client.get(f"/api/v1/tests/{old}/pgn.gz")
    assert (gone.status_code, gone.json()["type"]) == (HTTPStatus.GONE, "pgns-deleted")
    assert (late.status_code, late.json()["type"]) == (HTTPStatus.GONE, "pgns-deleted")
    history = (await instance.client.get(f"/api/v1/tests/{old}/audit")).json()["items"]
    assert "test.pgns_deleted" in [entry["action"] for entry in history]


async def test_the_size_cap_deletes_the_oldest_finished_tests_pgns_first_never_a_running_ones(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    token = (await instance.new_worker_token())["token"]
    # Random bytes don't compress: each file is a little over 0.38 MB.
    third = gzip.compress(os.urandom(400_000))

    async with raw_worker(instance, token, threads=1) as worker:
        # Created first, finished last.
        newer, _ = await played_test(instance, worker, third, finish=False)
        older, _ = await played_test(instance, worker, third, finish=True)
        instance.clock.advance(timedelta(hours=1))
        await instance.client.post(f"/api/v1/tests/{newer}/finish")
        running, running_batch = await played_test(instance, worker, third, finish=False)
        await instance.client.patch("/api/v1/instance/settings", json={"pgn_max_mb": 1})
        after_cap = [(await pgns_of(instance, t))["deleted"] for t in (older, newer, running)]
        # The running test's PGN grows past the cap on its own.
        grown = await upload(worker, running_batch, gzip.compress(os.urandom(1_200_000)))

    assert grown.status_code == HTTPStatus.NO_CONTENT, grown.text
    assert after_cap == [True, False, False]
    after_growth = [(await pgns_of(instance, t))["deleted"] for t in (older, newer, running)]
    assert after_growth == [True, True, False]
    assert (await pgns_of(instance, running))["bytes"] > 1024 * 1024


async def test_deleting_a_test_deletes_its_pgns(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads=1) as worker:
        test_id, _ = await played_test(instance, worker, pgn_of(1, 2), finish=False)

    deleted = await instance.client.delete(f"/api/v1/tests/{test_id}")

    assert deleted.status_code == HTTPStatus.NO_CONTENT, deleted.text
    assert not (instance.data_dir / "pgns" / str(test_id)).exists()
