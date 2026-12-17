"""What the instance stores under `/data`, by kind of file, for admins."""

import gzip
import shutil
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, Literal

import pytest
from test_books import EPD, PGN
from test_books import upload as upload_book
from test_networks import WEIGHTS
from test_networks import upload as upload_network
from test_pgns import bulky_pgn, pgn_of, played_test
from test_pgns import upload as upload_pgn

from conftest import raw_worker

if TYPE_CHECKING:
    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance

pytestmark = pytest.mark.anyio

STORAGE = "/api/v1/instance/storage"


async def storage(client: httpx2.AsyncClient) -> dict[str, dict[str, int]]:
    response = await client.get(STORAGE)
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


# The kinds of file the instance stores, as the storage totals name them.
type Kind = Literal["books", "networks", "pgns"]


async def stored_bytes(client: httpx2.AsyncClient, kind: Kind) -> int:
    return (await storage(client))[kind]["bytes"]


async def test_a_new_instance_stores_nothing_of_any_kind(instance: Instance) -> None:
    await instance.create_first_admin()

    nothing = {"bytes": 0, "orphaned_files": 0, "orphaned_bytes": 0}
    stored = await storage(instance.client)
    assert {kind: stored[kind] for kind in ("books", "networks", "pgns")} == {
        "books": nothing,
        "networks": nothing,
        "pgns": nothing,
    }


async def test_the_disk_holding_data_shows_its_size_and_free_space(instance: Instance) -> None:
    """Before anything is stored, when `/data` may not exist yet, its disk is measured."""
    await instance.create_first_admin()

    disk = (await storage(instance.client))["disk"]

    # Free space moves as anything on the machine writes, so only its bounds are fixed.
    assert disk["total_bytes"] == shutil.disk_usage(instance.data_dir.parent).total
    assert 0 < disk["free_bytes"] <= disk["total_bytes"]


async def test_only_admins_see_what_the_instance_stores(instance: Instance) -> None:
    await instance.create_first_admin()
    approver = await instance.join("bea", role="approver")

    response = await approver.get(STORAGE)

    assert response.status_code == HTTPStatus.FORBIDDEN


async def test_books_count_their_plain_text_once_per_file_while_live_and_present(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    epd = (await upload_book(instance.client, EPD, name="Short")).json()
    # Stored as its plain text, whatever it was compressed with on the way.
    pgn = (await upload_book(instance.client, gzip.compress(PGN), name="Games")).json()
    added = await storage(instance.client)
    # The same plain text again is the same Book, with no second file.
    again = await upload_book(instance.client, gzip.compress(EPD), name="Again")
    duplicated = await storage(instance.client)

    deleted = await instance.client.delete(f"/api/v1/books/{epd['sha256']}")
    after_deletion = await storage(instance.client)
    # What is on disk counts, should it differ from what was recorded.
    instance.books_dir.joinpath(pgn["sha256"]).write_bytes(b"x")
    truncated = await storage(instance.client)
    instance.books_dir.joinpath(pgn["sha256"]).unlink()

    assert (again.status_code, again.json()["sha256"]) == (HTTPStatus.OK, epd["sha256"])
    assert deleted.status_code == HTTPStatus.OK, deleted.text
    assert added["books"]["bytes"] == duplicated["books"]["bytes"] == len(EPD) + len(PGN)
    assert after_deletion["books"]["bytes"] == len(PGN)
    assert truncated["books"]["bytes"] == 1
    assert await stored_bytes(instance.client, "books") == 0


async def test_networks_count_each_file_once_while_a_live_network_has_it_here(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await instance.register_engine(stub_engine.url, name="Other")
    other_weights = b"other weights"
    shared = (await upload_network(instance.client, WEIGHTS)).json()
    # The same file as another Engine's Network, sharing its file.
    await upload_network(instance.client, WEIGHTS, engine="other")
    own = (await upload_network(instance.client, other_weights, name="Small net")).json()
    added = await storage(instance.client)

    await instance.client.delete(f"/api/v1/engines/stub/networks/{shared['sha256']}")
    still_shared = await storage(instance.client)
    await instance.client.delete(f"/api/v1/engines/other/networks/{shared['sha256']}")
    unshared = await storage(instance.client)
    instance.networks_dir.joinpath(own["sha256"]).unlink()

    assert (
        added["networks"]["bytes"]
        == still_shared["networks"]["bytes"]
        == len(WEIGHTS) + len(other_weights)
    )
    assert unshared["networks"]["bytes"] == len(other_weights)
    assert await stored_bytes(instance.client, "networks") == 0


async def test_saved_pgns_count_their_compressed_bytes_while_their_files_are_here(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    token = (await instance.new_worker_token())["token"]
    first, second, replacement = pgn_of(1, 2), pgn_of(3, 4), bulky_pgn(1000)

    async with raw_worker(instance, token, threads=1) as worker:
        _, finished_batch = await played_test(instance, worker, first, finish=True)
        instance.clock.advance(timedelta(days=10))
        running, running_batch = await played_test(instance, worker, second, finish=False)
        both = await storage(instance.client)
        # Sending a Batch's PGN again replaces its file.
        replaced = await upload_pgn(worker, finished_batch, replacement)
        after_replacing = await storage(instance.client)
        retention = await instance.client.patch(
            "/api/v1/instance/settings", json={"pgn_retention_days": 5}
        )
    after_retention = await storage(instance.client)
    instance.data_dir.joinpath("pgns", str(running), f"{running_batch}.pgn.gz").unlink()

    assert (replaced.status_code, retention.status_code) == (HTTPStatus.NO_CONTENT, HTTPStatus.OK)
    assert both["pgns"]["bytes"] == len(first) + len(second)
    assert after_replacing["pgns"]["bytes"] == len(replacement) + len(second)
    assert after_retention["pgns"]["bytes"] == len(second)
    assert await stored_bytes(instance.client, "pgns") == 0


async def test_files_no_live_record_names_are_flagged_as_orphaned_apart_from_staging(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """A deleted Book's file that stayed behind stands for any file of a kind with
    records by hash; the stray files for files nothing ever recorded."""
    await instance.register_stub_engine(stub_engine)
    token = (await instance.new_worker_token())["token"]
    book = (await upload_book(instance.client, EPD)).json()
    await instance.client.delete(f"/api/v1/books/{book['sha256']}")
    instance.books_dir.joinpath(book["sha256"]).write_bytes(EPD)
    instance.networks_dir.mkdir(parents=True, exist_ok=True)
    instance.networks_dir.joinpath("stray.nnue").write_bytes(WEIGHTS)
    async with raw_worker(instance, token, threads=1) as worker:
        test_id, batch_id = await played_test(instance, worker, pgn_of(1, 2), finish=False)
    kept = pgn_of(1, 2)
    instance.data_dir.joinpath("pgns", str(test_id), f"{batch_id + 1}.pgn.gz").write_bytes(b"x")
    # Uploads in flight live in staging, which is no one's orphan.
    for root in (instance.books_dir, instance.networks_dir, instance.data_dir / "pgns"):
        root.joinpath(".staging").mkdir(exist_ok=True)
        root.joinpath(".staging", "raw-upload").write_bytes(b"in flight")

    found = await storage(instance.client)

    assert {kind: found[kind] for kind in ("books", "networks", "pgns")} == {
        "books": {"bytes": 0, "orphaned_files": 1, "orphaned_bytes": len(EPD)},
        "networks": {"bytes": 0, "orphaned_files": 1, "orphaned_bytes": len(WEIGHTS)},
        "pgns": {"bytes": len(kept), "orphaned_files": 1, "orphaned_bytes": 1},
    }
