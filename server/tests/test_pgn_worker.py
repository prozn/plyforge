"""A real worker loop saving PGNs: what it uploads, and that uploads never hold it up.

fastchess is the fake replaying `six-pairs-pgn`, a real run recorded with `-pgnout`,
which writes the recorded games to the worker's PGN file as their events go out.
"""

import gzip
import re
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from fake_fastchess import SIX_PAIRS_PGN, Staging, recorded_args
from report_hook import ReportHook, lose

from plyforge_worker.games import GamesError

if TYPE_CHECKING:
    from pathlib import Path

    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker


def game_ids(pgn: bytes) -> list[int]:
    return [int(m) for m in re.findall(rb'(?m)^\[GameId "(\d+)"\]$', pgn)]


async def test_the_worker_uploads_only_the_games_of_the_pairs_it_reported(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=12, save_pgns=True)
    token = (await instance.new_worker_token())["token"]
    hook = ReportHook(instance.transport, lambda _n, _request: None, call="pgn")
    # Games 1-9 finish, out of the twelve: rounds 1-4 are pairs, round 5 has one game.
    staging = Staging(exit_after=9)

    async with start_worker(
        token, threads=2, transport=hook, staging=staging, stream=SIX_PAIRS_PGN
    ) as worker:
        with pytest.raises(GamesError):
            await worker.work_once()

    assert "-pgnout" in recorded_args(tmp_path)
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["results"]["games"] == 8  # noqa: PLR2004  # four whole pairs
    [upload] = hook.bodies
    assert game_ids(gzip.decompress(upload)) == [1, 2, 3, 4, 5, 6, 7, 8]
    download = await instance.client.get(f"/api/v1/tests/{test_id}/pgn.gz")
    assert download.status_code == HTTPStatus.OK
    assert download.content == upload
    assert test["pgns"] == {"games": 8, "bytes": len(upload), "deleted": False}


async def test_a_lost_upload_is_retried_in_the_background_while_the_next_batch_plays(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    first = await instance.create_stub_test(stub_engine, games=12, save_pgns=True)
    second = (await instance.create_test("stub", dev_ref="patch", base_ref="main", save_pgns=True))[
        "id"
    ]
    token = (await instance.new_worker_token())["token"]
    held = True

    def lose_while_held(_n: int, request: httpx2.Request) -> None:
        if held:
            lose(request)

    hook = ReportHook(instance.transport, lose_while_held, call="pgn")

    async with start_worker(token, threads=2, transport=hook, stream=SIX_PAIRS_PGN) as worker:
        assert await worker.work_once() is None
        assert await worker.work_once() is None
        tests = [(await instance.client.get(f"/api/v1/tests/{t}")).json() for t in (first, second)]
        # Both Batches played and reported while the first upload was still being lost.
        assert [test["state"] for test in tests] == ["finished", "finished"]
        assert hook.bodies == []
        assert hook.reports > 1
        held = False

    assert len(hook.bodies) == 2  # noqa: PLR2004  # one per Batch, once let through
    for test_id in (first, second):
        test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
        assert test["pgns"]["games"] == 12  # noqa: PLR2004  # six whole pairs
