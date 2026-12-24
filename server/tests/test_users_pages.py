"""The Leaderboard and user pages: what each member contributes.

The Leaderboard lists every member who isn't awaiting approval, by games over the last 30
days, with deactivated members behind a switch. A user page shows a member's games per
day over that window, the positions their workers generated, their contribution per worker
token, their workers and the Engines they own. Datagen runs count towards CPU-hours and
positions, never games.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from stub_engine import DATAGEN_ARGS, DATAGEN_COMMAND
from test_datagen_runs import ONE_GAME, THREE_GAMES, create_run, lease, send_chunk

from conftest import PASSWORD, drawn_pairs, hello, raw_worker
from plyforge_protocol import WORKER_ID_HEADER

if TYPE_CHECKING:
    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance


async def leaderboard(instance: Instance, **params: str) -> dict:
    response = await instance.client.get("/api/v1/leaderboard", params=params)
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def new_token(browser: httpx2.AsyncClient, label: str) -> str:
    response = await browser.post("/api/v1/worker-tokens", json={"label": label})
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()["token"]


async def play(instance: Instance, token: str, count: int) -> int:
    """A worker with `token` plays the first `count` pairs of a Batch of the test for
    three minutes on two slots and reports them; returns the slots it played on."""
    async with raw_worker(instance, token, 2, hello_body=hello(2)) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        instance.clock.advance(timedelta(minutes=3))
        first = batch["pair_start"]
        pairs = f"{first}-{first + count - 1}" if count > 1 else str(first)
        response = await worker.report(batch["id"], **drawn_pairs(pairs, count))
        assert response.status_code == HTTPStatus.OK, response.text
        return batch["concurrency"]


async def test_the_leaderboard_ranks_members_by_games_over_30_days(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_stub_test(stub_engine, 2000)
    bob = await instance.join("bob")
    slots = await play(instance, await new_token(bob, "home lab"), 3)

    today = await leaderboard(instance)
    instance.clock.advance(timedelta(days=8))
    later = await leaderboard(instance)

    joined = today["items"][0]["joined_at"]
    assert today["items"] == [
        {
            "username": "bob",
            "role": "member",
            "status": "active",
            "active_workers": 1,
            "games": 6,
            "games_7d": 6,
            "games_30d": 6,
            # One thread per game on each slot, for three minutes.
            "cpu_hours": pytest.approx(slots * 3 / 60),
            "tests": 0,
            "engines": 0,
            "joined_at": joined,
        },
        {
            "username": "ada",
            "role": "admin",
            "status": "active",
            "active_workers": 0,
            "games": 0,
            "games_7d": 0,
            "games_30d": 0,
            "cpu_hours": 0.0,
            "tests": 1,
            "engines": 1,
            "joined_at": today["items"][1]["joined_at"],
        },
    ]
    assert (today["total"], today["deactivated"]) == (2, 0)
    bob_later = later["items"][0]
    assert bob_later["username"] == "bob"
    assert (bob_later["active_workers"], bob_later["games_7d"]) == (0, 0)
    assert bob_later["games_30d"] == 6  # the same three pairs


async def test_games_over_30_days_outrank_games_all_time(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_stub_test(stub_engine, 2000)
    bob = await instance.join("bob")
    carol = await instance.join("carol")
    carols = await new_token(carol, "laptop")
    await play(instance, await new_token(bob, "home lab"), 3)
    # In two steps, using the admin's session between them so it renews.
    instance.clock.advance(timedelta(days=20))
    await leaderboard(instance)
    instance.clock.advance(timedelta(days=11))
    await play(instance, carols, 1)

    board = await leaderboard(instance)

    assert [(u["username"], u["games_30d"], u["games"]) for u in board["items"]] == [
        ("carol", 2, 2),
        ("bob", 0, 6),
        ("ada", 0, 0),
    ]


async def test_deactivated_members_show_only_when_asked_and_pending_ones_never(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await instance.join("bob")
    await instance.open_registration()
    browser = await instance.browser()
    registered = await browser.post(
        "/auth/register", json={"username": "grace", "password": PASSWORD}
    )
    assert registered.status_code == HTTPStatus.CREATED, registered.text
    await instance.client.patch("/api/v1/users/bob", json={"status": "deactivated"})

    hidden = await leaderboard(instance)
    shown = await leaderboard(instance, deactivated="true")

    assert [u["username"] for u in hidden["items"]] == ["ada"]
    assert (hidden["total"], hidden["deactivated"]) == (1, 1)
    # Equal on games, by name.
    assert [(u["username"], u["status"]) for u in shown["items"]] == [
        ("ada", "active"),
        ("bob", "deactivated"),
    ]
    assert (shown["total"], shown["deactivated"]) == (2, 1)


async def user_page(instance: Instance, username: str) -> dict:
    response = await instance.client.get(f"/api/v1/users/{username}")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def test_a_user_page_shows_contribution_per_token_workers_and_owned_engines(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_stub_test(stub_engine, 2000)
    bob = await instance.join("bob")
    slots = await play(instance, await new_token(bob, "home lab"), 3)
    await new_token(bob, "laptop")
    unused = (await bob.post("/api/v1/worker-tokens", json={"label": "old"})).json()
    await bob.delete(f"/api/v1/worker-tokens/{unused['id']}")

    bobs = await user_page(instance, "BOB")
    adas = await user_page(instance, "ada")
    listed = (await bob.get("/api/v1/worker-tokens")).json()["items"]
    ids = {token["label"]: token["id"] for token in listed}

    assert (bobs["username"], bobs["role"], bobs["games"]) == ("bob", "member", 6)
    # Revoked tokens that never connected a worker are left out.
    assert bobs["tokens"] == [
        {
            "id": ids["home lab"],
            "label": "home lab",
            "workers": 1,
            "games": 6,
            "cpu_hours": pytest.approx(slots * 3 / 60),
        },
        {"id": ids["laptop"], "label": "laptop", "workers": 0, "games": 0, "cpu_hours": 0.0},
    ]
    assert [(w["owner"], w["token_label"], w["state"]) for w in bobs["workers"]] == [
        ("bob", "home lab", "playing")
    ]
    assert bobs["owned_engines"] == []
    assert adas["owned_engines"] == [{"slug": "stub", "name": "Stub", "archived": False}]
    assert (adas["tests"], adas["engines"], adas["workers"]) == (1, 1, [])


async def test_a_user_page_charts_games_per_day_over_all_their_workers(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_stub_test(stub_engine, 2000)
    bob = await instance.join("bob")
    laptop = await new_token(bob, "laptop")
    await play(instance, await new_token(bob, "home lab"), 3)
    instance.clock.advance(timedelta(days=2))
    await play(instance, laptop, 1)
    await play(instance, laptop, 1)

    today = await user_page(instance, "bob")
    adas = await user_page(instance, "ada")
    instance.clock.advance(timedelta(days=28))
    month_later = await user_page(instance, "bob")

    # Both of the last day's Batches count, and only bob's.
    assert today["games_per_day"] == [0] * 27 + [6, 0, 4]
    assert adas["games_per_day"] == [0] * 30
    # The first day has left the 30-day window.
    assert month_later["games_per_day"] == [0, 4] + [0] * 28


async def test_datagen_counts_towards_cpu_hours_and_positions_but_not_games(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_stub_test(stub_engine, 2000)
    bob = await instance.join("bob")
    bobs_token = await new_token(bob, "home lab")
    adas_token = await new_token(instance.client, "server")
    await play(instance, bobs_token, 3)
    tests_only = await leaderboard(instance)
    set_up = await instance.client.patch(
        "/api/v1/engines/stub",
        json={"datagen_command": DATAGEN_COMMAND, "datagen_extra_args": DATAGEN_ARGS},
    )
    assert set_up.status_code == HTTPStatus.OK, set_up.text
    await create_run(instance.client, games_per_chunk=3, priority=1)

    async with (
        raw_worker(instance, bobs_token, 2) as bobs,
        raw_worker(instance, adas_token, 1) as adas,
    ):
        batch, beside = await lease(bobs), await lease(adas)
        instance.clock.advance(timedelta(minutes=3))
        await send_chunk(bobs, batch, batch["chunks"][0]["index"], THREE_GAMES)
        await send_chunk(adas, beside, beside["chunks"][0]["index"], THREE_GAMES)
        instance.clock.advance(timedelta(minutes=3))
        await send_chunk(bobs, batch, batch["chunks"][1]["index"], ONE_GAME * 3)
        machine = await instance.client.get(
            f"/api/v1/workers/{bobs.client.headers[WORKER_ID_HEADER]}"
        )
        assert machine.status_code == HTTPStatus.OK, machine.text

    board = await leaderboard(instance)
    pages = [await user_page(instance, name) for name in ("bob", "ada")]
    games = ("username", "games", "games_7d", "games_30d")
    assert [[row[k] for k in games] for row in board["items"]] == [
        [row[k] for k in games] for row in tests_only["items"]
    ]
    assert sum(pages[0]["games_per_day"]) == 6
    # Bob's two threads spent six minutes on datagen, after two slots spent three on the
    # Test; ada's one thread spent three.
    assert [row["cpu_hours"] for row in board["items"]] == pytest.approx([0.3, 0.05])
    assert [page["cpu_hours"] for page in pages] == pytest.approx([0.3, 0.05])
    assert [page["tokens"][0]["cpu_hours"] for page in pages] == pytest.approx([0.3, 0.05])
    assert machine.json()["contribution"]["cpu_hours"] == pytest.approx(0.2)
    # The recordings hold 484 positions in three games and 137 in one.
    assert [page["positions"] for page in pages] == [484 + 3 * 137, 484]


async def test_unknown_and_pending_accounts_have_no_user_page(instance: Instance) -> None:
    """One case for both: the same lookup leaves out accounts awaiting approval."""
    await instance.create_first_admin()
    await instance.open_registration()
    browser = await instance.browser()
    await browser.post("/auth/register", json={"username": "grace", "password": PASSWORD})

    for username in ["nobody", "grace"]:
        response = await instance.client.get(f"/api/v1/users/{username}")
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert response.json()["type"] == "user-not-found"
