"""Workers play each Batch's pairs from its test's Book.

Pair n plays position n of the Book shuffled with the test's opening seed, wrapping
round at its end, and both games of a pair share the opening with colours swapped.
fastchess does the shuffling, so a worker's part is to hand it the verified local copy
of the Book, the seed and where the Batch starts in the shuffle: `start=` counts from
one, so a Batch starting at pair n passes `start=n+1`. A reissued Batch keeps its pair
range and so its openings.
"""

import hashlib
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from fake_fastchess import recorded_args
from test_books import EPD, EPD_POSITIONS, PGN, set_instance_book, upload

from conftest import raw_worker

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker

pytestmark = pytest.mark.anyio

LEASE = timedelta(minutes=5)
EPD_SHA = hashlib.sha256(EPD).hexdigest()
PGN_SHA = hashlib.sha256(PGN).hexdigest()


async def book_test(
    instance: Instance,
    stub_engine: StubEngineRepo,
    sha256: str | None,
    games: int,
    *,
    save_pgns: bool = False,
) -> int:
    """A Fixed-games test of the stub engine that plays from the Book `sha256`, by the
    instance's default, or from no Book, saving its games' PGN with `save_pgns`; returns
    its ID. Both Books are uploaded: an EPD and an FRC PGN that plays 8 plies of each
    game."""
    await instance.register_stub_engine(stub_engine)
    for response in (
        await upload(instance.client, EPD, name="Three moves"),
        await upload(
            instance.client, PGN, name="Sicilians", filename="b.pgn", variant="frc", plies=8
        ),
    ):
        assert response.status_code == HTTPStatus.CREATED, response.text
    saved = await set_instance_book(instance.client, sha256)
    assert saved.status_code == HTTPStatus.OK, saved.text
    test = await instance.create_test(
        "stub", dev_ref="patch", base_ref="main", games=games, save_pgns=save_pgns
    )
    return test["id"]


def flag_values(args: list[str], name: str) -> list[str]:
    """The values that follow `name`, up to the next flag."""
    values = args[args.index(name) + 1 :]
    end = next((i for i, value in enumerate(values) if value.startswith("-")), len(values))
    return values[:end]


async def test_a_batch_carries_its_tests_book(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await book_test(instance, stub_engine, PGN_SHA, games=2000)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch(bench=False)

    assert batch is not None
    assert batch["book"] == {"sha256": PGN_SHA, "format": "pgn", "variant": "frc", "plies": 8}


async def test_a_reissued_batch_keeps_its_start_and_the_next_starts_past_the_books_end(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    test_id = await book_test(instance, stub_engine, EPD_SHA, games=2000)
    token = (await instance.new_worker_token())["token"]
    book = tmp_path / "worker" / "files" / EPD_SHA

    async with raw_worker(instance, token, threads=1) as dies:
        lost = await dies.request_batch()
    assert lost is not None
    instance.clock.advance(LEASE)

    async with start_worker(token, threads=1) as worker:
        assert await worker.work_once() is None  # the lost Batch, reissued
        reissued = recorded_args(tmp_path)
        assert await worker.work_once() is None  # the Batch after it
        following = recorded_args(tmp_path)

    openings = f"file={book}", "format=epd", "order=random"
    # The next Batch starts past the Book's end. Its start stays its own pair number:
    # fastchess wraps it round the Book, so no worker must.
    assert lost["pair_count"] > EPD_POSITIONS
    assert flag_values(reissued, "-openings") == [*openings, "start=1"]
    assert flag_values(reissued, "-rounds") == [str(lost["pair_count"])]
    assert flag_values(following, "-openings") == [*openings, f"start={lost['pair_count'] + 1}"]
    for args in (reissued, following):
        assert flag_values(args, "-srand") == [str(lost["opening_seed"])]
        assert flag_values(args, "-variant") == ["standard"]
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["results"]["games"] > 0


async def test_an_frc_pgn_book_plays_its_plies_as_fischer_random(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    await book_test(instance, stub_engine, PGN_SHA, games=12)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=1) as worker:
        assert await worker.work_once() is None

    args = recorded_args(tmp_path)
    book = tmp_path / "worker" / "files" / PGN_SHA
    assert flag_values(args, "-openings") == [
        f"file={book}",
        "format=pgn",
        "order=random",
        "plies=8",
        "start=1",
    ]
    assert flag_values(args, "-variant") == ["fischerandom"]


async def test_a_test_with_no_book_plays_from_the_initial_position(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    test_id = await book_test(instance, stub_engine, None, games=12)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=1) as worker:
        assert await worker.work_once() is None

    args = recorded_args(tmp_path)
    assert "-openings" not in args
    assert "-srand" not in args
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
