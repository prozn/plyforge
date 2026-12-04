"""PGN storage: tests that save PGNs, their workers' uploads, the download and retention.

The protocol is driven call by call with a `RawWorker`; the real worker's uploads are in
`test_pgn_worker.py`.
"""

import base64
import gzip
import os
import shutil
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

from fake_fastchess import SIX_PAIRS_PGN
from sqlalchemy import text

from conftest import drawn_pairs, edit_instance_defaults, raw_worker
from plyforge_protocol.pgn import game_id, game_ids, games

if TYPE_CHECKING:
    import httpx2
    from sqlalchemy.ext.asyncio import AsyncConnection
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


def pgn_of(*wanted: int) -> bytes:
    """The recorded games `wanted`, by `GameId`, gzip-compressed as a worker uploads them."""
    recorded = games(RECORDED_PGN.read_text())
    return gzip.compress("".join(g for g in recorded if game_id(g) in wanted).encode())


async def saving_test(instance: Instance, stub_engine: StubEngineRepo, games: int = 12) -> int:
    return await instance.create_stub_test(stub_engine, games=games, save_pgns=True)


async def upload(worker: RawWorker, batch_id: int, body: bytes) -> httpx2.Response:
    return await worker.client.put(
        f"/worker/batch/{batch_id}/pgn",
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
        first = await upload(worker, batch["id"], pgn_of(1, 2))
        await worker.report(batch["id"], **drawn_pairs("0-1", 2))
        again = await upload(worker, batch["id"], body := pgn_of(1, 2, 3, 4))

    assert (first.status_code, again.status_code) == (HTTPStatus.NO_CONTENT,) * 2, again.text
    download = await instance.client.get(f"/api/v1/tests/{test_id}/pgn.gz")
    assert download.content == body
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["pgns"] == {"games": 4, "bytes": len(body), "deleted": False}


async def test_an_upload_is_refused_unless_it_holds_the_reported_pairs_of_the_workers_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """One refusal per kind of problem: a test that saves no PGNs, a Batch with no pairs
    reported yet, a body that isn't gzip, other than the reported pairs' games (here half
    a pair), and another worker's Batch."""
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
        saving = batches[False]
        not_saved = await upload(worker, batches[True], pgn_of(1))
        unreported = await upload(worker, saving, pgn_of(1, 2))
        await worker.report(saving, **drawn_pairs("0", 1))
        not_gzip = await upload(worker, saving, b'[Event "x"]\n')
        half_a_pair = await upload(worker, saving, pgn_of(1))
        not_theirs = await upload(other, saving, pgn_of(1, 2))

    refused = (not_saved, unreported, not_gzip, half_a_pair, not_theirs)
    problems = [(r.status_code, r.json()["type"]) for r in refused]
    assert problems == [
        (HTTPStatus.CONFLICT, "pgns-not-saved"),
        (HTTPStatus.CONFLICT, "pairs-not-reported"),
        (HTTPStatus.UNPROCESSABLE_CONTENT, "pgn-invalid"),
        (HTTPStatus.UNPROCESSABLE_CONTENT, "pgn-invalid"),
        (HTTPStatus.NOT_FOUND, "batch-not-found"),
    ]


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
        for worker, batch in ((first, early), (second, late)):
            await worker.report(batch["id"], **drawn_pairs(str(batch["pair_start"]), 1))
        # Uploaded out of order: the download still follows the Batches.
        await upload(second, late["id"], pgn_of(5, 6))
        await upload(first, early["id"], pgn_of(2, 1))
        download = await script.get(f"/api/v1/tests/{test_id}/pgn.gz")

    assert download.status_code == HTTPStatus.OK, download.text
    assert download.headers["content-type"] == "application/gzip"
    assert f'filename="plyforge-test-{test_id}.pgn.gz"' in download.headers["content-disposition"]
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "running"
    assert game_ids(gzip.decompress(download.content).decode()) == [1, 2, 5, 6]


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


def bulky_pgn(size: int) -> bytes:
    """A pair's recorded games, gzip-compressed to a little over `size` bytes by a
    comment of random text, which barely compresses."""
    pair = "".join(g for g in games(RECORDED_PGN.read_text()) if game_id(g) in {1, 2})
    comment = base64.b64encode(os.urandom(size)).decode()
    return gzip.compress(f"{pair}{{{comment}}}\n".encode())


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
    # Each file is a little over 0.38 MB.
    third = bulky_pgn(400_000)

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
        grown = await upload(worker, running_batch, bulky_pgn(1_200_000))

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


async def test_a_download_whose_files_went_meanwhile_says_they_were_deleted(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """As when retention or a delete removes them between listing and reading."""
    await instance.register_stub_engine(stub_engine)
    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads=1) as worker:
        test_id, _ = await played_test(instance, worker, pgn_of(1, 2), finish=False)
    shutil.rmtree(instance.data_dir / "pgns" / str(test_id))

    download = await instance.client.get(f"/api/v1/tests/{test_id}/pgn.gz")

    assert (download.status_code, download.json()["type"]) == (HTTPStatus.GONE, "pgns-deleted")


async def test_a_test_created_before_save_pgns_clones_as_saving_none(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=4)
    # As the upgrade leaves a test created before Save PGNs.
    await connection.execute(
        text("UPDATE tests SET setting_sources = setting_sources - 'save_pgns' WHERE id = :id"),
        {"id": test_id},
    )
    saved = await edit_instance_defaults(instance.client, "fixed_games", save_pgns=True)
    assert saved.is_success, saved.text

    clone = (await instance.client.get(f"/api/v1/tests/{test_id}/clone")).json()

    assert clone["original"]["save_pgns"] is False
    assert "save_pgns" in clone["changed"]
